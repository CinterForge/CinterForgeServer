"""Install and stage the official Blockbench web app for IFPlayer.

Blockbench is an optional advanced editor inside IFPlayer, but the integration is
local-first: runtime never proxies web.blockbench.net.  Maintainer update-data
refreshes the upstream Git checkout and builds the web app.  IFPlayer startup
runs the same installer only when the staged web app is missing.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from ...engine.build_layout import blockbench_root, interactive_fiction_root
import re
import shutil
import subprocess
from typing import Any

from ...engine.process_launch import run_process

BLOCKBENCH_REPOSITORY = "https://github.com/JannisX11/blockbench"
BLOCKBENCH_REF = "master"
BLOCKBENCH_SCHEMA = "cinterforge.blockbench-web.v1"
_RUNTIME_DIRECTORIES = (
    "assets",
    "content",
    "css",
    "font",
    "icons",
    "keymaps",
    "lang",
    "lib",
    "themes",
    "dist",
)
_RUNTIME_FILES = (
    "index.html",
    "favicon.png",
    "icon.png",
    "icon_full.png",
    "icon_maskable.png",
    "manifest.webmanifest",
    "manifest-beta.webmanifest",
    "LICENSE.MD",
)


def _log(message: str) -> None:
    print(f"[blockbench] {message}", flush=True)


def _project_root() -> Path:
    # .../CinterForge/CinterForgeServer/cinter/ifserver/maintenance/install/blockbench_install.py
    return Path(__file__).resolve().parents[5]


def blockbench_build_root(repo_root: Path | None = None) -> Path:
    """Return the CinterForge build-owned Blockbench root.

    Source/developer runs use the external sibling Builds/InteractiveFiction/Blockbench.  Packaged/native
    hosts already expose their canonical mutable Builds-equivalent root through
    CINTERFORGE_STORAGE_ROOT, so keep generated third-party state there.
    """
    storage = str(os.environ.get("CINTERFORGE_STORAGE_ROOT") or "").strip()
    if storage:
        return Path(storage).expanduser().resolve() / "InteractiveFiction" / "Blockbench"
    repo = Path(repo_root).expanduser().resolve() if repo_root else _project_root()
    return blockbench_root(repo)


def blockbench_web_root(repo_root: Path | None = None) -> Path:
    return blockbench_build_root(repo_root) / "Web"


def blockbench_is_installed(repo_root: Path | None = None) -> bool:
    web = blockbench_web_root(repo_root)
    return (web / "index.html").is_file() and (web / "dist" / "bundle.js").is_file()


def _command_version(command: str) -> tuple[int, ...]:
    path = shutil.which(command)
    if not path:
        raise RuntimeError(f"Blockbench setup requires {command}; executable not found")
    completed = run_process([path, "--version"], capture_output=True, text=True, timeout=15)
    if completed.returncode != 0:
        raise RuntimeError(f"Blockbench setup could not run {command} --version: {completed.stderr.strip()}")
    match = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", completed.stdout or completed.stderr or "")
    if not match:
        return ()
    return tuple(int(value or 0) for value in match.groups())


def _run_checked(argv: list[str], *, cwd: Path | None = None, timeout: int = 1800) -> subprocess.CompletedProcess:
    _log("run: " + " ".join(argv))
    completed = run_process(argv, cwd=str(cwd) if cwd else None, text=True, timeout=timeout)
    if completed.returncode != 0:
        raise RuntimeError(f"Blockbench setup command failed ({completed.returncode}): {' '.join(argv)}")
    return completed


def _sync_checkout(source: Path, *, refresh: bool, ref: str) -> str:
    git = shutil.which("git")
    if not git:
        raise RuntimeError("Blockbench setup requires git")
    if not (source / ".git").is_dir():
        if source.exists():
            shutil.rmtree(source)
        source.parent.mkdir(parents=True, exist_ok=True)
        _run_checked([git, "clone", "--depth", "1", "--branch", ref, BLOCKBENCH_REPOSITORY, str(source)])
    elif refresh:
        _run_checked([git, "fetch", "origin", ref, "--depth", "1"], cwd=source)
        # Keep the third-party checkout deterministic and discard only generated/
        # upstream checkout changes. CinterForge never authors inside Source/.
        _run_checked([git, "checkout", "--detach", "FETCH_HEAD"], cwd=source)
        _run_checked([git, "reset", "--hard", "FETCH_HEAD"], cwd=source)
    completed = run_process([git, "rev-parse", "HEAD"], cwd=str(source), capture_output=True, text=True, timeout=15)
    if completed.returncode != 0:
        raise RuntimeError("Blockbench checkout has no readable git revision")
    return completed.stdout.strip()


def _install_web_dependencies(source: Path, *, npm_cache: Path | None = None,
                              native_cache: Path | None = None, offline: bool = False) -> str:
    """Acquire/install the existing lockfile closure, separately from compilation.

    Preserve the historical Linux offline-profile caller. Terminal's native
    Setup uses its own cache; dirty Build consumes that cache offline.
    """
    if npm_cache is not None and native_cache is not None:
        raise ValueError("Choose either the existing Linux profile or the native npm cache")
    if offline and native_cache is None:
        raise ValueError("Offline native installation requires its Setup cache")
    node_version = _command_version("node")
    if node_version and node_version[0] < 20:
        raise RuntimeError(f"Blockbench requires Node.js 20 or newer; found {'.'.join(map(str, node_version))}")
    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("Blockbench setup requires npm")
    package_json = source / "package.json"
    lock = source / "package-lock.json"
    if not package_json.is_file() or not lock.is_file():
        raise RuntimeError(f"Blockbench checkout is incomplete: {source}")
    package = json.loads(package_json.read_text(encoding="utf-8"))
    version = str(package.get("version") or "unknown")
    # npm ci makes the checked-in lockfile authoritative and removes stale
    # node_modules from a previous upstream revision before the web build.
    ci = [npm, "ci"]
    original_package = package_json.read_bytes()
    original_lock = lock.read_bytes()
    profile_package = profile_lock = None
    if npm_cache is not None:
        npm_cache = Path(npm_cache)
        if not npm_cache.is_dir():
            raise RuntimeError(f"Blockbench offline npm cache is missing: {npm_cache}")
        profile_dir = npm_cache.parent / "web-build-profile"
        profile_package = profile_dir / "package.json"
        profile_lock = profile_dir / "package-lock.json"
        if not profile_package.is_file() or not profile_lock.is_file():
            raise RuntimeError(f"Blockbench offline web-build profile is incomplete: {profile_dir}")
        package_json.write_bytes(profile_package.read_bytes())
        lock.write_bytes(profile_lock.read_bytes())
        ci.extend(["--offline", "--os=linux", "--cpu=x64", "--cache", str(npm_cache), "--no-audit", "--no-fund"])
    if native_cache is not None:
        native_cache = Path(native_cache)
        if offline and not native_cache.is_dir():
            raise RuntimeError(f"Native offline npm cache is missing: {native_cache}")
        ci.extend(["--cache", str(native_cache), "--no-audit", "--no-fund"])
        if offline:
            ci.append("--offline")
    try:
        _run_checked(ci, cwd=source)
    finally:
        if npm_cache is not None:
            package_json.write_bytes(original_package)
            lock.write_bytes(original_lock)
    return version


def _compile_web(source: Path, *, offline: bool = False, native_cache: Path | None = None) -> None:
    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("Blockbench Build requires npm")
    command = [npm]
    if offline:
        command.append("--offline")
    if native_cache is not None:
        command.extend(["--cache", str(native_cache)])
    # Do not let an old bundle satisfy the real compilation requirement.
    bundle = source / "dist" / "bundle.js"
    bundle.unlink(missing_ok=True)
    _run_checked(command + ["run", "build-web"], cwd=source)
    if not bundle.is_file() or bundle.stat().st_size <= 0:
        raise RuntimeError(f"Blockbench build did not produce {bundle}")


def _build_web(source: Path, *, npm_cache: Path | None = None) -> str:
    """Preserve the original callers while separating Setup and Build for Terminal."""
    version = _install_web_dependencies(source, npm_cache=npm_cache)
    _compile_web(source)
    return version


def _make_cinterforge_local_runtime(web: Path) -> None:
    """Make the staged Blockbench web build quiet and local-first.

    Upstream's web bundle reports anonymous install/plugin statistics to
    blckbn.ch.  That is appropriate on blockbench.net, but a packaged
    CinterForge runtime has a different origin and those calls become CORS
    errors.  Rewrite only the upstream telemetry API origin to an IFPlayer-local
    compatibility endpoint.  Also provide the service worker URL that upstream
    index.html registers; CinterForge serves local files already, so its worker
    only claims the local scope and performs no network caching.
    """
    bundle = web / "dist" / "bundle.js"
    if bundle.is_file():
        text = bundle.read_text(encoding="utf-8", errors="strict")
        text = text.replace("https://blckbn.ch/api/", "/blockbench/cinterforge/api/")
        bundle.write_text(text, encoding="utf-8")
    worker = web / "service_worker.js"
    worker.write_text(
        "self.addEventListener('install',event=>event.waitUntil(self.skipWaiting()));\n"
        "self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));\n",
        encoding="utf-8",
    )


def _install_cinterforge_bridge(web: Path, bridge_source: Path) -> None:
    """Install/update the CinterForge bridge without rebuilding upstream Blockbench."""
    index = web / "index.html"
    if not index.is_file():
        raise RuntimeError("Staged Blockbench web runtime has no index.html")
    bridge_dir = web / "cinterforge"
    bridge_dir.mkdir(parents=True, exist_ok=True)
    bridge_target = bridge_dir / "cinterforge_bridge.js"
    shutil.copy2(bridge_source, bridge_target)
    # Remove the pre-v2 mixed-case tag/file. Blockbench derives a plugin's base
    # filename from the executing script, so the filename must match the
    # Plugin.register('cinterforge_bridge', ...) ID exactly.
    legacy = bridge_dir / "CinterForgeBlockbenchBridge.js"
    if legacy.is_file():
        legacy.unlink()
    text = index.read_text(encoding="utf-8")
    text = text.replace('<script src="cinterforge/CinterForgeBlockbenchBridge.js"></script>\n', '')
    text = text.replace('<script src="cinterforge/CinterForgeBlockbenchBridge.js"></script>', '')
    tag = '<script src="cinterforge/cinterforge_bridge.js"></script>' 
    if tag not in text:
        if "</body>" not in text:
            raise RuntimeError("Blockbench index.html has no </body> injection point")
        text = text.replace("</body>", tag + "\n</body>")
    index.write_text(text, encoding="utf-8")
    _make_cinterforge_local_runtime(web)


def _stage_web(source: Path, web: Path, bridge_source: Path) -> None:
    staging = web.with_name(web.name + ".staging")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        for name in _RUNTIME_DIRECTORIES:
            src = source / name
            if src.is_dir():
                shutil.copytree(src, staging / name)
        for name in _RUNTIME_FILES:
            src = source / name
            if src.is_file():
                shutil.copy2(src, staging / name)
        index = staging / "index.html"
        bundle = staging / "dist" / "bundle.js"
        if not index.is_file() or not bundle.is_file():
            raise RuntimeError("Staged Blockbench web runtime is incomplete")
        _install_cinterforge_bridge(staging, bridge_source)
        # Source maps are maintainer diagnostics, not a browser runtime dependency.
        # The upstream map alone is ~19 MB and must never enter the vendored client library.
        for source_map in staging.rglob("*.map"):
            if source_map.is_file(): source_map.unlink()
        if web.exists():
            shutil.rmtree(web)
        staging.replace(web)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise



def _restore_offline_build_input(repo: Path, source: Path, *, ref: str) -> tuple[str, bool]:
    """Restore preflight-cached build inputs. Returns (commit, used_cache)."""
    cache = interactive_fiction_root(repo) / "OfflineCache" / "Blockbench" / "build-input"
    manifest_path = cache / 'manifest.json'
    cached_source = cache / 'Source'
    if not manifest_path.is_file() or not (cached_source / 'package.json').is_file():
        return '', False
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except Exception as exc:
        raise RuntimeError(f'Blockbench offline cache manifest is unreadable: {manifest_path}: {exc}') from exc
    if manifest.get('schema') != 'cinterforge.blockbench-offline-build-input.v4':
        raise RuntimeError(f'unsupported Blockbench offline cache schema: {manifest.get("schema")!r}')
    if manifest.get('target_os') != 'linux' or manifest.get('target_cpu') != 'x64':
        raise RuntimeError('Blockbench offline cache target must be linux-x64')
    cached_ref = str(manifest.get('ref') or '')
    commit = str(manifest.get('commit') or '')
    if not commit or cached_ref != ref:
        raise RuntimeError(f'Blockbench offline cache ref mismatch: requested {ref!r}, cached {cached_ref!r}')
    npm_cache = cache / 'npm-cache'
    if not npm_cache.is_dir():
        raise RuntimeError(f'Blockbench offline npm cache is missing: {npm_cache}')
    if (cached_source / 'node_modules').exists():
        raise RuntimeError(f'Blockbench offline source snapshot must not contain node_modules: {cached_source}')
    staging = source.with_name(source.name + '.offline-staging')
    shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(cached_source, staging, symlinks=True)
    shutil.rmtree(source, ignore_errors=True)
    staging.replace(source)
    _log(f'restored offline build input commit={commit[:12]} source={source}')
    return commit, True

def ensure_blockbench(
    repo_root: Path | None = None,
    *,
    refresh: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Ensure IFPlayer's local Blockbench web app exists and return its manifest.

    ``refresh=True`` is the maintainer update-data path: fetch current upstream
    Git ref, rebuild, and restage. ``refresh=False`` is consumer-only and never
    acquires source or invokes Git/Node/npm when the packaged Web/ tree is absent.
    """
    repo = Path(repo_root).expanduser().resolve() if repo_root else _project_root()
    build_root = blockbench_build_root(repo)
    web = build_root / "Web"
    manifest_path = build_root / "blockbench.json"
    # The authored bridge lives in the web app source, not under cinter/Authoring.
    # Resolve it from this installer's source checkout, independent of the mutable Builds root.
    bridge_source = (
        _project_root()
        / "CinterForgeServer"
        / "cf"
        / "ifserver"
        / "resources"
        / "Code"
        / "IFPlayer"
        / "Authoring"
        / "blockbench"
        / "cinterforge_bridge.js"
    )
    if not bridge_source.is_file():
        raise RuntimeError(f"CinterForge Blockbench bridge is missing: {bridge_source}")
    if blockbench_is_installed(repo) and not refresh and not force:
        _install_cinterforge_bridge(web, bridge_source)
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        except Exception:
            manifest = {}
        if isinstance(manifest, dict) and manifest:
            runtime_manifest = web / "cinterforge" / "install.json"
            runtime_manifest.parent.mkdir(parents=True, exist_ok=True)
            expected = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
            if not runtime_manifest.is_file() or runtime_manifest.read_text(encoding="utf-8", errors="replace") != expected:
                runtime_manifest.write_text(expected, encoding="utf-8")
        _log(f"ready web={web}")
        return manifest if isinstance(manifest, dict) else {}

    # Ordinary runtime is a consumer of the packaged Web runtime. Only the
    # maintainer update-data path (refresh=True) or an explicit maintainer force
    # may acquire/build upstream source. This boundary prevents a missing Web/
    # directory from silently turning a developer/customer machine into a
    # Git/Node/npm build machine.
    if not refresh and not force:
        raise RuntimeError(
            f"Packaged Blockbench web runtime is missing: {web}. "
            "Run normal CinterForge setup/product sync to install the published runtime."
        )

    ref = str(os.environ.get("CINTERFORGE_BLOCKBENCH_REF") or BLOCKBENCH_REF).strip() or BLOCKBENCH_REF
    source = build_root / "Source"
    build_root.mkdir(parents=True, exist_ok=True)
    _log(f"installing official Blockbench ref={ref} source={source} web={web}")
    commit, offline_build = _restore_offline_build_input(repo, source, ref=ref)
    if not offline_build:
        commit = _sync_checkout(source, refresh=(refresh or force), ref=ref)

    # update-data refreshes the upstream Git ref so we know whether anything
    # actually changed, but an unchanged commit must not trigger another
    # npm ci/build-web cycle. Besides wasting time, rebuilding an unchanged
    # upstream checkout repeatedly re-emits Blockbench's own dependency
    # deprecation/audit warnings. The staged Web runtime is deterministic for
    # a commit, so reuse it and refresh only the CinterForge bridge.
    existing_manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_manifest = loaded
        except Exception:
            existing_manifest = {}
    if (
        not force
        and blockbench_is_installed(repo)
        and str(existing_manifest.get("commit") or "") == commit
        and str(existing_manifest.get("ref") or "") == ref
    ):
        _install_cinterforge_bridge(web, bridge_source)
        runtime_manifest = web / "cinterforge" / "install.json"
        runtime_manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest_text = json.dumps(existing_manifest, indent=2, sort_keys=True) + "\n"
        if not runtime_manifest.is_file() or runtime_manifest.read_text(encoding="utf-8", errors="replace") != manifest_text:
            runtime_manifest.write_text(manifest_text, encoding="utf-8")
        _log(f"upstream unchanged commit={commit[:12]}; reused staged web runtime={web}")
        return existing_manifest

    offline_cache = interactive_fiction_root(repo) / "OfflineCache" / "Blockbench" / "build-input"
    version = _build_web(source, npm_cache=(offline_cache / "npm-cache") if offline_build else None)
    _stage_web(source, web, bridge_source)
    manifest = {
        "schema": BLOCKBENCH_SCHEMA,
        "repository": BLOCKBENCH_REPOSITORY,
        "ref": ref,
        "commit": commit,
        "version": version,
        "web": str(web),
    }
    manifest_text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    manifest_path.write_text(manifest_text, encoding="utf-8")
    runtime_manifest = web / "cinterforge" / "install.json"
    runtime_manifest.parent.mkdir(parents=True, exist_ok=True)
    runtime_manifest.write_text(manifest_text, encoding="utf-8")
    _log(f"installed Blockbench {version} commit={commit[:12]} web={web}")
    return manifest


def ensure_blockbench_for_runtime(repo_root: Path | None = None) -> dict[str, Any]:
    """Best-effort check of the packaged Blockbench runtime at IFPlayer startup.

    Ordinary runtime never acquires/builds Blockbench. WebApp Setup compiles
    it; consumers use the published WebApp package, not a checked-in bundle.
    """
    try:
        return ensure_blockbench(repo_root, refresh=False)
    except RuntimeError as exc:
        _log(f"unavailable during runtime startup: {exc}")
        _log("continuing without Blockbench; build with WebApp Setup or install the published runtime")
        return {}
