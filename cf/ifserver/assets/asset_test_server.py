from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
import importlib.util
from collections import deque
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from cinter.io.HopeFileIO import cinterforgeBuildsRootPath

_ASSET_TEST_SERVER_LOCK = threading.RLock()
_ASSET_TEST_SERVER_PROCESS: subprocess.Popen | None = None
_ASSET_TEST_SERVER_OUTPUT: deque[str] = deque(maxlen=20000)
_ASSET_TEST_SERVER_OUTPUT_SEQUENCE = 0

def _record_asset_test_server_output(line: str) -> None:
    global _ASSET_TEST_SERVER_OUTPUT_SEQUENCE
    text = str(line or "")
    with _ASSET_TEST_SERVER_LOCK:
        _ASSET_TEST_SERVER_OUTPUT_SEQUENCE += 1
        _ASSET_TEST_SERVER_OUTPUT.append(f"{_ASSET_TEST_SERVER_OUTPUT_SEQUENCE}\t{text}")


def _read_asset_test_server_output(process: subprocess.Popen) -> None:
    stream = process.stdout
    if stream is None:
        return
    for line in iter(stream.readline, ""):
        _record_asset_test_server_output(line.rstrip("\r\n"))
    return_code = process.poll()
    _record_asset_test_server_output(f"[CinterForge] Minecraft Asset Test server exited ({return_code}).")


def _asset_test_server_output(cursor: int = 0) -> dict[str, Any]:
    with _ASSET_TEST_SERVER_LOCK:
        rows = []
        newest = int(cursor or 0)
        for entry in _ASSET_TEST_SERVER_OUTPUT:
            sequence_text, text = entry.split("\t", 1)
            sequence = int(sequence_text)
            if sequence > cursor:
                rows.append({"sequence": sequence, "text": text})
                newest = max(newest, sequence)
        return {**_asset_test_server_status(), "rows": rows, "cursor": newest}


def _asset_test_server_input(data: str) -> dict[str, Any]:
    with _ASSET_TEST_SERVER_LOCK:
        process = _ASSET_TEST_SERVER_PROCESS
        if process is None or process.poll() is not None or process.stdin is None:
            raise RuntimeError("Minecraft Asset Test server is not running.")
        process.stdin.write(str(data or ""))
        process.stdin.flush()
        return {"ok": True, "running": True, "pid": process.pid}

def _asset_test_server_root() -> Path:
    return (cinterforgeBuildsRootPath() / "CraftMaster" / "Server").resolve()


def _craftmaster_maps_root() -> Path:
    return (cinterforgeBuildsRootPath() / "CraftMaster" / "Maps").resolve()


def _mcworld_level_name(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            if "levelname.txt" in names:
                name = archive.read("levelname.txt").decode("utf-8", errors="replace").strip()
                if name:
                    return name
    except Exception as exc:
        raise RuntimeError(f"Cannot read Minecraft world {path}: {exc}") from exc
    return path.stem


def _minecraft_windows_world_roots() -> list[Path]:
    """Return supported local Bedrock world roots on Windows, newest layout first."""
    if os.name != "nt":
        return []
    roots: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        users_root = Path(appdata) / "Minecraft Bedrock" / "users"
        if users_root.is_dir():
            for user_root in sorted(users_root.iterdir(), key=lambda item: item.name.casefold()):
                candidate = user_root / "games" / "com.mojang" / "minecraftWorlds"
                if candidate.is_dir():
                    roots.append(candidate.resolve())
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        packages = Path(local_appdata) / "Packages"
        for package_name in ("Microsoft.MinecraftUWP_8wekyb3d8bbwe", "Microsoft.MinecraftWindowsBeta_8wekyb3d8bbwe"):
            candidate = packages / package_name / "LocalState" / "games" / "com.mojang" / "minecraftWorlds"
            if candidate.is_dir():
                roots.append(candidate.resolve())
    # Preserve order while eliminating aliases/duplicates.
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = os.path.normcase(str(root))
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def _minecraft_world_directory_name(path: Path) -> str:
    level_name = path / "levelname.txt"
    if level_name.is_file():
        name = level_name.read_text(encoding="utf-8", errors="replace").strip()
        if name:
            return name
    return path.name


def _asset_test_worlds() -> dict[str, Any]:
    maps_root = _craftmaster_maps_root()
    worlds = []
    if maps_root.is_dir():
        for path in sorted(maps_root.rglob("*.mcworld"), key=lambda item: str(item).casefold()):
            worlds.append({
                "name": _mcworld_level_name(path),
                "path": str(path),
                "relative_path": str(path.relative_to(maps_root)),
                "source": "CraftMaster",
                "kind": "mcworld",
            })
    for root in _minecraft_windows_world_roots():
        for path in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
            if not path.is_dir() or not (path / "level.dat").is_file() or not (path / "db").is_dir():
                continue
            worlds.append({
                "name": _minecraft_world_directory_name(path),
                "path": str(path),
                "relative_path": path.name,
                "source": "Minecraft",
                "kind": "directory",
            })
    return {"ok": True, "root": str(maps_root), "worlds": worlds}


def _resolve_asset_test_world(requested: str) -> tuple[Path, str]:
    requested_path = Path(str(requested or "")).expanduser().resolve()
    maps_root = _craftmaster_maps_root()
    try:
        requested_path.relative_to(maps_root)
        if requested_path.suffix.lower() != ".mcworld" or not requested_path.is_file():
            raise RuntimeError(f"Minecraft world is missing: {requested_path}")
        return requested_path, "mcworld"
    except ValueError:
        pass

    for root in _minecraft_windows_world_roots():
        try:
            requested_path.relative_to(root)
        except ValueError:
            continue
        if not requested_path.is_dir() or not (requested_path / "level.dat").is_file() or not (requested_path / "db").is_dir():
            raise RuntimeError(f"Minecraft local world is invalid or missing: {requested_path}")
        return requested_path, "directory"
    raise RuntimeError(f"Minecraft world is outside the supported CraftMaster/Minecraft world roots: {requested_path}")


MINECRAFT_BDS_DOWNLOAD_PAGE = "https://www.minecraft.net/en-us/download/server/bedrock"
MINECRAFT_EULA_URL = "https://www.minecraft.net/eula"
MINECRAFT_PRIVACY_URL = "https://go.microsoft.com/fwlink/?LinkId=521839"


class _MinecraftEulaTextParser(HTMLParser):
    """Extract visible text from Minecraft's official EULA page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignored_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript", "svg"}:
            self._ignored_depth += 1
            return
        if self._ignored_depth == 0 and tag in {"p", "div", "section", "article", "li", "h1", "h2", "h3", "h4", "br"}:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript", "svg"}:
            self._ignored_depth = max(0, self._ignored_depth - 1)
            return
        if self._ignored_depth == 0 and tag in {"p", "div", "section", "article", "li", "h1", "h2", "h3", "h4"}:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignored_depth == 0:
            text = str(data or "").strip()
            if text:
                self._parts.append(text + " ")

    def text(self) -> str:
        value = "".join(self._parts)
        value = html.unescape(value)
        value = re.sub(r"[ \t]+", " ", value)
        value = re.sub(r" *\n *", "\n", value)
        value = re.sub(r"\n{3,}", "\n\n", value)
        return value.strip()


def _minecraft_eula_text() -> dict[str, Any]:
    """Fetch the current official EULA so acceptance is based on displayed terms."""
    request = urllib.request.Request(
        MINECRAFT_EULA_URL,
        headers={"User-Agent": "CinterForge/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read().decode(response.headers.get_content_charset() or "utf-8", errors="replace")
    except Exception as exc:
        raise RuntimeError(f"Could not retrieve the current Minecraft EULA: {exc}") from exc

    parser = _MinecraftEulaTextParser()
    parser.feed(raw)
    text = parser.text()
    marker = "Minecraft End(er)-User License Agreement"
    marker_index = text.find(marker)
    if marker_index >= 0:
        text = text[marker_index:]
    if len(text) < 1000 or "EULA" not in text:
        raise RuntimeError("Minecraft returned an EULA page that CinterForge could not read. Acceptance was not recorded.")
    return {
        "ok": True,
        "title": "Minecraft End User License Agreement",
        "text": text,
        "source": MINECRAFT_EULA_URL,
        "privacy": MINECRAFT_PRIVACY_URL,
    }


def _asset_test_server_executable() -> Path:
    server_root = _asset_test_server_root()
    if sys.platform == "darwin":
        return server_root / "Linux" / "Server" / "bedrock_server"
    if os.name == "nt":
        return server_root / "Windows" / "Server" / "bedrock_server.exe"
    return server_root / "Linux" / "Server" / "bedrock_server"


def _asset_test_server_acceptance_path() -> Path:
    return _asset_test_server_root() / ".cinter" / "minecraft-bds-terms.json"


def _asset_test_server_terms_accepted() -> bool:
    marker = _asset_test_server_acceptance_path()
    if not marker.is_file():
        return False
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
    except Exception:
        return False
    return bool(payload.get("accepted"))


def _load_craftmaster_server_builder():
    from cinter.ifserver.assets.asset_management import project_root

    module_path = project_root() / "CinterForgeServer" / "cinter" / "build_cinterforge" / "craftmaster" / "build_craftmaster_server.py"
    if not module_path.is_file():
        raise RuntimeError(f"CraftMaster server builder is missing: {module_path}")
    spec = importlib.util.spec_from_file_location("cinterforge_build_craftmaster_server", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load CraftMaster server builder: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_asset_test_server(accepted: bool) -> dict[str, Any]:
    if not accepted:
        raise RuntimeError("Minecraft Bedrock Dedicated Server terms were not accepted; nothing was downloaded or installed.")

    server_root = _asset_test_server_root()
    server_root.mkdir(parents=True, exist_ok=True)
    marker = _asset_test_server_acceptance_path()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        json.dumps(
            {
                "accepted": True,
                "accepted_at": datetime.now(timezone.utc).isoformat(),
                "download_page": MINECRAFT_BDS_DOWNLOAD_PAGE,
                "eula": MINECRAFT_EULA_URL,
                "privacy": MINECRAFT_PRIVACY_URL,
            },
            indent=2,
            sort_keys=True,
        ) + "\n",
        encoding="utf-8",
    )

    executable = _asset_test_server_executable()
    if executable.is_file():
        _record_asset_test_server_output("[CinterForge] Minecraft terms accepted. Existing Bedrock Dedicated Server installation retained.")
        return {
            **_asset_test_server_status(),
            "installed": True,
            "terms_accepted": True,
            "message": "Minecraft terms accepted.",
        }

    kind = "win" if os.name == "nt" else "linux"
    _record_asset_test_server_output("[CinterForge] Minecraft Bedrock Dedicated Server is not installed.")
    _record_asset_test_server_output(f"[CinterForge] Terms accepted. Downloading official {kind} BDS from Minecraft...")
    builder = _load_craftmaster_server_builder()
    try:
        _, extracted, source_url, archive = builder.acquire(server_root, kind)
    except Exception:
        marker.unlink(missing_ok=True)
        raise
    _record_asset_test_server_output(f"[CinterForge] Downloaded: {source_url}")
    _record_asset_test_server_output(f"[CinterForge] Installed: {extracted}")
    _record_asset_test_server_output(f"[CinterForge] Archive: {archive}")
    return {**_asset_test_server_status(), "installed": True, "message": "Minecraft Bedrock Dedicated Server installed."}


def _asset_test_server_status() -> dict[str, Any]:
    global _ASSET_TEST_SERVER_PROCESS
    with _ASSET_TEST_SERVER_LOCK:
        process = _ASSET_TEST_SERVER_PROCESS
        if process is not None and process.poll() is not None:
            _ASSET_TEST_SERVER_PROCESS = None
            process = None
        running = process is not None
        executable = _asset_test_server_executable()
        return {
            "ok": True,
            "running": running,
            "pid": int(process.pid) if process is not None else 0,
            "detail": str(_asset_test_server_root()),
            "installed": executable.is_file(),
            "terms_accepted": _asset_test_server_terms_accepted(),
            "download_page": MINECRAFT_BDS_DOWNLOAD_PAGE,
            "eula": MINECRAFT_EULA_URL,
            "privacy": MINECRAFT_PRIVACY_URL,
        }


def _start_asset_test_server(world_path: str, addon_paths: list[str] | None = None, pack_name: str = "") -> dict[str, Any]:
    global _ASSET_TEST_SERVER_PROCESS
    with _ASSET_TEST_SERVER_LOCK:
        current = _asset_test_server_status()
        if current["running"]:
            return {**current, "message": "Minecraft Asset Test server is already running."}

        server = _asset_test_server_root()
        executable = _asset_test_server_executable()
        if not executable.is_file():
            raise RuntimeError("Minecraft Bedrock Dedicated Server is not installed. Accept the Minecraft terms to download and install it.")

        selected_world, selected_world_kind = _resolve_asset_test_world(world_path)
        builder = _load_craftmaster_server_builder()
        serve_module_path = builder.__file__ and Path(builder.__file__).with_name("craftmaster_serve.py")
        if not serve_module_path or not serve_module_path.is_file():
            raise RuntimeError(f"CraftMaster world server helper is missing: {serve_module_path}")
        spec = importlib.util.spec_from_file_location("cinterforge_craftmaster_serve", serve_module_path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Cannot load CraftMaster world server helper: {serve_module_path}")
        serve_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(serve_module)
        if selected_world_kind == "directory":
            level_name = serve_module.prepare_world_directory(selected_world, executable.parent)
        else:
            level_name = serve_module.prepare_world(selected_world, executable.parent)
        _record_asset_test_server_output(f"[CinterForge] Installed Minecraft world: {level_name} <- {selected_world}")

        # Test add-ons are explicit portable asset references supplied by the authoring UI.
        # Resolve them beneath the canonical Assets root, then install into the deployed
        # BDS copy of the selected world. Never mutate the source .mcworld/local save.
        from cinter.ifserver.assets.asset_management import assets_root, project_root
        canonical_assets = assets_root().resolve()
        requested_pack = str(pack_name or "").strip()
        if requested_pack:
            packs_root = (cinterforgeBuildsRootPath() / "InteractiveFiction" / "Assets" / "MCAddons").resolve()
            pack_folder = (packs_root / requested_pack).resolve()
            if packs_root not in pack_folder.parents:
                raise RuntimeError(f"Minecraft pack selection is invalid: {requested_pack}")
            consolidated = pack_folder / f"{requested_pack}.mcaddon"
            if not consolidated.is_file():
                raise RuntimeError(
                    f"Minecraft themed pack has not been built: {requested_pack}. "
                    "Run Blockify All successfully before starting the server."
                )
            installed = serve_module.install_mcaddon(consolidated, executable.parent, level_name)
            _record_asset_test_server_output(
                f"[CinterForge] Installed Minecraft themed pack: {requested_pack} -> {level_name} "
                f"({len(installed.get('behavior_packs') or [])} behavior, {len(installed.get('resource_packs') or [])} resource)"
            )
        else:
            # Preserve the explicit per-asset test path for non-migration authoring.
            for requested_addon in list(addon_paths or []):
                relative = str(requested_addon or "").strip().replace("\\", "/").lstrip("/")
                if not relative:
                    continue
                addon = (canonical_assets / relative).resolve()
                if canonical_assets not in addon.parents or addon.suffix.casefold() != ".mcaddon" or not addon.is_file():
                    raise RuntimeError(f"Minecraft test Add-On is invalid or missing: {relative}")
                installed = serve_module.install_mcaddon(addon, executable.parent, level_name)
                _record_asset_test_server_output(
                    f"[CinterForge] Installed Minecraft Add-On: {addon.name} -> {level_name} "
                    f"({len(installed.get('behavior_packs') or [])} behavior, {len(installed.get('resource_packs') or [])} resource)"
                )

        utility = serve_module.install_cinter_utility_pack(executable.parent, level_name)
        _record_asset_test_server_output(
            f"[CinterForge] Cinter utility command ready: {utility['command']} "
            f"({len(utility.get('items') or [])} items)"
        )

        if sys.platform == "darwin":
            bootstrap = server / "MacBootstrap"
            runner = bootstrap / "run-mac-bds.sh"
            if not runner.is_file():
                raise RuntimeError(
                    f"CraftMaster MacBootstrap is missing: {runner}. Run ./Cinter setup --preflight first."
                )
            command = [str(runner), str(executable.parent)]
            cwd = executable.parent
        else:
            command = [str(executable)]
            cwd = executable.parent

        _ASSET_TEST_SERVER_OUTPUT.clear()
        process = subprocess.Popen(
            command,
            cwd=str(cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=(os.name != "nt"),
        )
        _ASSET_TEST_SERVER_PROCESS = process
        _record_asset_test_server_output(f"[CinterForge] Starting Minecraft Asset Test server: {' '.join(command)}")
        threading.Thread(
            target=_read_asset_test_server_output,
            args=(process,),
            name="CinterForgeMinecraftAssetTestOutput",
            daemon=True,
        ).start()
        _log("asset-test-server-start", pid=process.pid, command=command)
        return {
            "ok": True,
            "running": True,
            "pid": process.pid,
            "detail": str(server),
            "message": "Minecraft Asset Test server started.",
        }


def _stop_asset_test_server() -> dict[str, Any]:
    global _ASSET_TEST_SERVER_PROCESS
    with _ASSET_TEST_SERVER_LOCK:
        process = _ASSET_TEST_SERVER_PROCESS
        if process is None or process.poll() is not None:
            _ASSET_TEST_SERVER_PROCESS = None
            return {"ok": True, "running": False, "pid": 0, "message": "Minecraft Asset Test server is already stopped."}
        if process.stdin is None:
            raise RuntimeError("Minecraft Asset Test server has no console input; refusing to kill it silently.")
        process.stdin.write("stop\n")
        process.stdin.flush()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Minecraft Asset Test server did not stop cleanly within 20 seconds (pid={process.pid})."
            ) from exc
        return_code = process.returncode
        _ASSET_TEST_SERVER_PROCESS = None
        _log("asset-test-server-stop", pid=process.pid, return_code=return_code)
        if return_code not in (0, None):
            raise RuntimeError(f"Minecraft Asset Test server exited with code {return_code}.")
        return {"ok": True, "running": False, "pid": 0, "message": "Minecraft Asset Test server stopped."}


