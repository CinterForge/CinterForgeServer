#!/usr/bin/env python3
"""Upload CinterForge app and/or DLC depots to Steam from provider config.

This is the unified SteamPipe uploader for local CinterForge dev builds.  It
reads the Steam provider's env block from config.json, resolves relative paths
against the CinterForge repository root, generates Steam VDFs, and uploads either the main app
build, DLC depots, or both.

Important path rule:
    Provider config paths are relative to the CinterForge root unless absolute.

DLC mapping still comes from steam_publish_config.json because that file owns the
Steam DLC AppID/DepotID registry.  The uploaded content is the already-finalized
Builds/Packs/Built tree; this script never regenerates card/model assets.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


APP_BUNDLE_NAME = "CinterForge.app"
DEFAULT_BRANCH = "nosetlive"


# App staging must never copy generated SteamPipe/DLC payloads back into the
# main application depot.  The app upload stages only the runnable app shell;
# DLC content is uploaded through its own depots and installed into the runtime
# DLC tree.  These ignore rules also drop high-volume cache/test folders that
# make app staging slow without changing the product payload.
APP_STAGE_IGNORED_DIR_NAMES = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
    "app_content",
    # Do not globally ignore DLC: the mac app intentionally bundles
    # Contents/Resources/CinterForge/DLC/Packs catalog thumbnails.  Root-level
    # generated DLC payloads are filtered path-aware in _ignore_app_stage_noise.
    "generated",
    "Intermediates",
    "node_modules",
    "output",
    "SteamPipe",
    "test",
    "tests",
}

APP_STAGE_IGNORED_FILE_SUFFIXES = (
    ".bak",
    ".log",
    ".pyc",
    ".pyo",
    ".tmp",
)


def _is_bundled_dlc_catalog_root(current: Path, name: str) -> bool:
    """Return True only for the lightweight in-app DLC/Packs catalog folder.

    The main app depot must not upload the separately managed root DLC depots,
    but the app does need the small card/catalog pack snapshot used before a DLC
    is installed.  The snapshot has existed in both of these layouts:

        CinterForge.app/Contents/Resources/DLC/Packs
        CinterForge.app/Contents/Resources/CinterForge/DLC/Packs

    Windows staging can also expose the same catalog under a top-level
    Resources folder.  Preserve only a DLC folder that contains Packs below an
    app resource root; keep filtering every other DLC folder out of the app depot.
    """

    if name.lower() != "dlc":
        return False

    parts_lower = [part.lower() for part in current.parts]
    current_name = current.name.lower()
    under_mac_resources = "contents" in parts_lower and current_name == "resources"
    under_mac_cinterforge_resources = (
        "contents" in parts_lower
        and "resources" in parts_lower
        and current_name == "cinterforge"
    )
    under_windows_resources = current_name == "resources"

    if not (under_mac_resources or under_mac_cinterforge_resources or under_windows_resources):
        return False

    return (current / name / "Packs").is_dir()


def _ignore_app_stage_noise(dir_path: str, names: list[str]) -> set[str]:
    """Return files/folders that must not be copied into app staging.

    shutil.copytree calls this once per directory.  Keep the filter name-based
    and conservative so it is stable across macOS and Windows paths, while still
    preventing generated SteamPipe output and separately-uploaded DLC depots
    from being copied into the base app depot.
    """

    ignored: set[str] = set()
    current = Path(dir_path)

    for name in names:
        if name == ".DS_Store" or name.startswith("._"):
            ignored.add(name)
            continue

        if name in APP_STAGE_IGNORED_DIR_NAMES:
            ignored.add(name)
            continue

        # Exclude separately-uploaded root/generated DLC folders, but preserve
        # the app-bundled lightweight catalog snapshot under Resources/DLC/Packs
        # or Resources/CinterForge/DLC/Packs.
        if name in {"DLC", "dlc"}:
            if not _is_bundled_dlc_catalog_root(current, name):
                ignored.add(name)
            continue

        lower = name.lower()
        if lower.endswith(APP_STAGE_IGNORED_FILE_SUFFIXES):
            ignored.add(name)
            continue

        # Python's embedded standard library ships test data that is not needed
        # at runtime and can be surprisingly expensive to restage/upload.
        if name == "test" and "python" in {part.lower() for part in current.parts}:
            ignored.add(name)
            continue

    return ignored


@dataclass(frozen=True)
class BuildItem:
    name: str
    app_id: str
    depot_id: str
    content_root: Path
    depot_path: str
    app_vdf: Path
    depot_vdf: Path


def _bool_config(value: object, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on", "separate", "separately"}:
        return True
    if text in {"0", "false", "no", "off", "base", "base-app", "base_app"}:
        return False
    return default


def _log(message: str) -> None:
    print(f"[steam-upload] {message}", flush=True)


def _quote_vdf(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _is_cinter_root(path: Path) -> bool:
    """Compatibility name: resolve the public CinterForge repository root."""
    return (path / "CinterForgeServer" / "cinter" / "build_cinterforge").is_dir()


def _find_cinter_root(start: Path) -> Path:
    for raw in (start, Path(__file__).resolve()):
        for candidate in (raw.resolve(), *raw.resolve().parents):
            if _is_cinter_root(candidate):
                return candidate
    raise SystemExit("CinterForge repository root not found")


def _resolve_cinter_path(cinter_root: Path, value: str | os.PathLike[str] | None) -> Path | None:
    if value is None or str(value).strip() == "":
        return None
    path = Path(str(value)).expanduser()
    if path.is_absolute():
        return path.resolve()
    return (cinter_root / path).resolve()


def _load_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SystemExit(f"Could not read JSON config {path}: {exc}") from exc


def _provider_candidates(data: dict[str, Any]) -> Iterable[dict[str, Any]]:
    providers = data.get("providers")
    if isinstance(providers, dict):
        for key in ("steam", "steam_dev", "steam_release"):
            value = providers.get(key)
            if isinstance(value, dict):
                yield value
        for value in providers.values():
            if isinstance(value, dict) and value.get("kind") == "steam":
                yield value
    value = data.get("steam")
    if isinstance(value, dict):
        yield value
    if data.get("kind") == "steam":
        yield data


def _find_provider_config(cinter_root: Path, explicit: str | None) -> tuple[Path | None, dict[str, str]]:
    """Return (config path, steam env block). Missing config is allowed."""
    candidates: list[Path] = []
    for env_name in ("CINTERFORGE_CONFIG_JSON", "CINTERFORGE_KEYMASTER_CONFIG", "CINTERFORGE_PROVIDER_CONFIG"):
        value = os.environ.get(env_name, "").strip()
        if value:
            resolved = _resolve_cinter_path(cinter_root, value)
            if resolved:
                candidates.append(resolved)
    if explicit:
        resolved = _resolve_cinter_path(cinter_root, explicit)
        if resolved:
            candidates.insert(0, resolved)

    # Machine-local provider configs are intentionally outside the repo because
    # they contain credentials.  Check both current CinterForge locations before
    # falling back to repo-relative product config files so direct invocations of
    # this uploader behave the same way setup/product asset sync does.
    for local in (
        Path.home() / "dev" / "config.json",
    ):
        candidates.append(local.expanduser().resolve())

    # Local/dev config names next, then product config locations.  These are
    # relative to CinterForge root and are safe for checked-in non-secret defaults.
    for rel in (
        "config.json",
        "cfdev.json",
        "CinterForge/config.json",
        "CinterForge/CinterForgeServer/config.json",
        "CinterForge/CinterForgeServer/cf/config.json",
        "CinterForge/CinterForgeServer/cf/cfdev.json",
    ):
        candidates.append((cinter_root / rel).resolve())

    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        if not path.is_file():
            continue
        data = _load_json(path)
        for provider in _provider_candidates(data):
            env = provider.get("env", {})
            if isinstance(env, dict):
                return path, {str(k): str(v) for k, v in env.items()}
    return None, {}


def _config_env(config_env: dict[str, str], *names: str, default: str = "") -> str:
    """Return process env override, then provider-config env, then default."""
    for name in names:
        value = os.environ.get(name)
        if value is not None and str(value).strip() != "":
            return str(value).strip()
    for name in names:
        value = config_env.get(name)
        if value is not None and str(value).strip() != "":
            return str(value).strip()
    return default


def _find_python() -> str:
    return sys.executable or "python3"


def _steam_publish_config(cinter_root: Path, config_env: dict[str, str], explicit: str | None) -> Path:
    value = explicit or _config_env(config_env, "CINTERFORGE_STEAM_PUBLISH_CONFIG")
    if value:
        path = _resolve_cinter_path(cinter_root, value)
        if path and path.is_file():
            return path
        raise SystemExit(f"Steam publish config not found: {path}")
    path = cinter_root / "CinterForgeServer" / "cinter" / "build_cinterforge" / "publishing" / "steam" / "steam_publish_config.json"
    if path.is_file():
        return path.resolve()
    raise SystemExit(f"Steam publish config not found: {path}")


def _vdf_root(cinter_root: Path, publish_config: dict[str, Any], config_env: dict[str, str]) -> Path:
    value = _config_env(config_env, "CINTERFORGE_STEAM_VDF_ROOT")
    if value:
        path = _resolve_cinter_path(cinter_root, value)
        assert path is not None
        return path
    generated = publish_config.get("generated_dir", "Builds/Steam/SteamPipe")
    path = _resolve_cinter_path(cinter_root, str(generated))
    assert path is not None
    return path


def _branch(config_env: dict[str, str], explicit: str | None) -> str:
    if explicit:
        return explicit
    return _config_env(config_env, "CINTERFORGE_STEAM_BRANCH", "STEAM_SET_LIVE", default=DEFAULT_BRANCH)


def _timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _target_build_desc(kind: str, label: str, config_env: dict[str, str]) -> str:
    """Return a Steam build description scoped to the app or DLC target.

    Steam shows the AppBuild ``Desc`` as the build name, so the app build must
    not inherit a DLC-oriented description from a generic environment value.
    Use target-specific override keys when a custom name is needed; otherwise
    generate a deterministic app-vs-DLC label.
    """

    normalized_kind = kind.strip().lower()
    if normalized_kind == "app":
        custom = _config_env(
            config_env,
            "CINTERFORGE_STEAM_APP_BUILDDESC",
            "CINTERFORGE_STEAM_APP_BUILD_DESC",
            default="",
        ).strip()
        return custom or f"CinterForge App Upload ({label}) {_timestamp()}"

    if normalized_kind == "dlc":
        custom = _config_env(
            config_env,
            "CINTERFORGE_STEAM_DLC_BUILDDESC",
            "CINTERFORGE_STEAM_DLC_BUILD_DESC",
            default="",
        ).strip()
        return custom or f"CinterForge DLC Upload ({label}) {_timestamp()}"

    return f"CinterForge {kind} Upload ({label}) {_timestamp()}"


def _has_uploadable_content(path: Path) -> bool:
    if path.is_file():
        return True
    if not path.is_dir():
        return False
    for child in path.rglob("*"):
        if child.is_file() and child.name != ".DS_Store" and not child.name.endswith((".tmp", ".bak")):
            return True
    return False


def _depot_vdf(depot_id: str, content_root: Path, depot_path: str) -> str:
    return f'''"DepotBuildConfig"
{{
    "DepotID" "{_quote_vdf(depot_id)}"

    "ContentRoot" "{_quote_vdf(content_root.resolve())}"

    "FileMapping"
    {{
        "LocalPath" "*"
        "DepotPath" "{_quote_vdf(depot_path)}"
        "recursive" "1"
    }}

    "FileExclusion" "*.tmp"
    "FileExclusion" "*.bak"
    "FileExclusion" ".DS_Store"
}}
'''


def _app_vdf_multi(
    app_id: str,
    depots: list[tuple[str, Path]],
    description: str,
    branch: str,
    build_output: Path,
) -> str:
    """Return an AppBuild VDF for one Steam app and one or more depots.

    SteamPipe app builds are grouped by the Steam app that owns the depots.
    CinterForge can run DLC in two Steamworks modes:

    - base-managed DLC: one base-app AppBuild includes many DLC depots.
    - separately managed DLC: each DLC AppID uploads its own matching depot.

    The caller decides which AppID owns this AppBuild before writing the VDF.
    """
    set_live = ""
    if branch and branch.lower() not in {"none", "skip", "nosetlive"}:
        set_live = f'    "SetLive" "{_quote_vdf(branch)}"\n'

    depot_lines = []
    for depot_id, depot_vdf_path in depots:
        depot_lines.append(
            f'        "{_quote_vdf(depot_id)}" "{_quote_vdf(depot_vdf_path.resolve().as_posix())}"'
        )
    depots_block = "\n".join(depot_lines)

    return f'''"AppBuild"
{{
    "AppID" "{_quote_vdf(app_id)}"
    "Desc" "{_quote_vdf(description)}"
    "BuildOutput" "{_quote_vdf(build_output.resolve())}"
    "ContentRoot" "."
{set_live}    "Depots"
    {{
{depots_block}
    }}
}}
'''


def _app_vdf(app_id: str, depot_id: str, depot_vdf_path: Path, description: str, branch: str, build_output: Path) -> str:
    return _app_vdf_multi(app_id, [(depot_id, depot_vdf_path)], description, branch, build_output)


def _safe_name(value: str) -> str:
    safe = []
    for ch in value.lower():
        if ch.isalnum():
            safe.append(ch)
        elif ch in {" ", "_", "-", "."}:
            safe.append("_")
    text = "".join(safe).strip("_")
    while "__" in text:
        text = text.replace("__", "_")
    return text or "item"


def _resolve_dlc_content_root(cinter_root: Path, repo_root: Path, config_env: dict[str, str], name: str, info: dict[str, Any]) -> Path:
    raw = str(info.get("content_root", "")).strip()
    candidates: list[Path] = []
    if raw:
        raw_path = Path(raw).expanduser()
        if raw_path.is_absolute():
            candidates.append(raw_path)
        else:
            candidates.append(repo_root / raw_path)
            candidates.append(cinter_root / raw_path)

    base = _config_env(config_env, "CINTERFORGE_STEAM_CONTENT_ROOT")
    if base:
        base_path = _resolve_cinter_path(cinter_root, base)
        if base_path:
            candidates.append(base_path / name)

    for candidate in candidates:
        if candidate.is_dir():
            return candidate.resolve()
    # Return the best expected path for a clear error.
    return candidates[0].resolve() if candidates else (repo_root / raw).resolve()


def _generate_dlc_items(
    cinter_root: Path,
    repo_root: Path,
    publish_config: dict[str, Any],
    config_env: dict[str, str],
    vdf_root: Path,
    branch: str,
    selected_dlc: str | None,
) -> list[BuildItem]:
    dlcs = publish_config.get("dlcs")
    if not isinstance(dlcs, dict) or not dlcs:
        raise SystemExit("steam_publish_config.json has no dlcs block")

    if selected_dlc:
        if selected_dlc not in dlcs:
            print("Unknown DLC:", selected_dlc)
            print("Available DLCs:")
            for name in dlcs:
                print(" -", name)
            raise SystemExit(1)
        selected = {selected_dlc: dlcs[selected_dlc]}
    else:
        selected = dlcs

    generated_dir = vdf_root / "dlc"
    build_output = vdf_root / "output"
    manifest: list[dict[str, str]] = []
    items: list[BuildItem] = []
    app_groups: dict[str, list[tuple[str, Path]]] = {}
    app_group_names: dict[str, list[str]] = {}

    # Steamworks has two valid DLC layouts.  In the old/base-managed layout the
    # base app owns one AppBuild that includes all DLC depots.  In CinterForge's
    # current separate-DLC layout, each DLC AppID owns and uploads its matching
    # DLC depot, so AppBuild AppID == DLC AppID == DepotID.  Keep this explicit
    # instead of hiding it in an environment-only override; otherwise a valid
    # SteamCMD login fails with server-side Access Denied on the first depot.
    separate_dlc_appbuilds = _bool_config(
        os.environ.get("CINTERFORGE_STEAM_MANAGE_DLC_DEPOTS_SEPARATELY"),
        _bool_config(publish_config.get("manage_dlc_depots_separately"), True),
    )
    base_upload_app_id = _config_env(
        config_env,
        "CINTERFORGE_STEAM_DLC_UPLOAD_APP_ID",
        "CINTERFORGE_STEAM_APP_ID",
        default=str(publish_config.get("steam_app_id", "")),
    )

    for name, raw_info in selected.items():
        if not isinstance(raw_info, dict):
            raise SystemExit(f"Invalid DLC config for {name}")
        dlc_app_id = str(raw_info.get("app_id", "")).strip()
        depot_id = str(raw_info.get("depot_id", "")).strip()
        if not dlc_app_id or not depot_id:
            raise SystemExit(f"DLC {name} is missing app_id/depot_id")

        content_root = _resolve_dlc_content_root(cinter_root, repo_root, config_env, name, raw_info)
        if not content_root.is_dir():
            raise SystemExit(f"Missing Steam DLC content root for {name}: {content_root}")
        if not _has_uploadable_content(content_root):
            raise SystemExit(f"Steam DLC content root is empty for {name}: {content_root}")

        depot_path = str(raw_info.get("depot_path") or f"CinterForge/Models/{name}")
        safe = _safe_name(name)
        depot_vdf = generated_dir / f"depot_{depot_id}_{safe}.vdf"
        _write_text(depot_vdf, _depot_vdf(depot_id, content_root, depot_path))

        upload_app_id = dlc_app_id if separate_dlc_appbuilds else base_upload_app_id
        app_groups.setdefault(upload_app_id, []).append((depot_id, depot_vdf))
        app_group_names.setdefault(upload_app_id, []).append(name)

        manifest.append({
            "name": name,
            "kind": str(raw_info.get("kind", "content")),
            "separate_dlc_appbuilds": str(separate_dlc_appbuilds).lower(),
            "upload_app_id": upload_app_id,
            "dlc_app_id": dlc_app_id,
            "depot_id": depot_id,
            "content_root": str(content_root),
            "depot_path": depot_path,
            "depot_vdf": str(depot_vdf),
        })

    if not app_groups:
        raise SystemExit("No DLC depots selected")

    app_vdfs_by_app: dict[str, Path] = {}
    for upload_app_id, depot_refs in app_groups.items():
        if separate_dlc_appbuilds and len(depot_refs) == 1:
            selected_label = _safe_name(app_group_names.get(upload_app_id, [upload_app_id])[0])
        else:
            selected_label = _safe_name(selected_dlc) if selected_dlc else "all_dlc_depots"
        app_vdf = generated_dir / f"app_{upload_app_id}_{selected_label}.vdf"
        desc = _target_build_desc("dlc", selected_label, config_env)
        _write_text(app_vdf, _app_vdf_multi(upload_app_id, depot_refs, desc, branch, build_output))
        app_vdfs_by_app[upload_app_id] = app_vdf

    for row in manifest:
        app_vdf = app_vdfs_by_app[row["upload_app_id"]]
        row["app_vdf"] = str(app_vdf)
        item = BuildItem(
            row["name"],
            row["upload_app_id"],
            row["depot_id"],
            Path(row["content_root"]),
            row["depot_path"],
            app_vdf,
            Path(row["depot_vdf"]),
        )
        items.append(item)

    _write_text(generated_dir / "steam_dlc_vdf_manifest.json", json.dumps(manifest, indent=2))
    return items


def _detect_platform(requested: str) -> str:
    if requested != "auto":
        return requested
    system = platform.system().lower()
    if system == "darwin":
        return "mac"
    if system == "windows":
        return "win"
    raise SystemExit("Could not auto-detect app platform. Pass --platform mac or --platform win.")


def _require_path_for_app_stage(root: Path, rel: str) -> None:
    path = root / rel
    if not path.exists():
        raise SystemExit(f"Staged app is missing required resource: {path}")


def _require_one_path_for_app_stage(root: Path, rels: Iterable[str], label: str) -> Path:
    checked: list[Path] = []
    for rel in rels:
        path = root / rel
        checked.append(path)
        if path.exists():
            return path
    joined = "\n  - ".join(str(path) for path in checked)
    raise SystemExit(f"Staged app is missing required resource {label}. Checked:\n  - {joined}")


def _count_catalog_files(path: Path) -> int:
    if not path.is_dir():
        return 0
    return sum(
        1
        for child in path.rglob("*")
        if child.is_file() and child.name != ".DS_Store" and not child.name.startswith("._")
    )


def _validate_staged_app_source(staged_content_root: Path, source: Path, target_platform: str) -> None:
    """Fail before Steam upload when the staging copy dropped required assets."""

    if target_platform == "mac":
        staged_app = staged_content_root / source.name
        _require_path_for_app_stage(staged_app, "Contents/Resources/websites")
        _require_path_for_app_stage(staged_app, "Contents/Resources/python/app/cinter")
        _require_path_for_app_stage(staged_app, "Contents/Resources/python/app/CinterCore.py")
        packs_dir = _require_one_path_for_app_stage(
            staged_app,
            (
                "Contents/Resources/DLC/Packs",
                "Contents/Resources/CinterForge/DLC/Packs",
            ),
            "bundled DLC/Packs catalog",
        )
        _log(f"Validated bundled DLC/Packs catalog for upload: {packs_dir} files={_count_catalog_files(packs_dir)}")
        return

    packs_dir = _require_one_path_for_app_stage(
        staged_content_root,
        (
            "Resources/DLC/Packs",
            "Resources/CinterForge/DLC/Packs",
            "CinterForge/DLC/Packs",
        ),
        "bundled DLC/Packs catalog",
    )
    _log(f"Validated bundled DLC/Packs catalog for upload: {packs_dir} files={_count_catalog_files(packs_dir)}")


def _copy_app_source(source: Path, stage_root: Path, target_platform: str) -> Path:
    if not source.exists():
        raise SystemExit(f"App build content root not found: {source}")
    if not _has_uploadable_content(source):
        raise SystemExit(f"App build content root is empty: {source}")

    stage_root.mkdir(parents=True, exist_ok=True)
    if target_platform == "mac":
        # Keep the .app bundle folder at depot root.
        dest = stage_root / source.name
        if dest.exists():
            shutil.rmtree(dest)
        _log(f"Staging mac app bundle: {source} -> {dest}")
        shutil.copytree(source, dest, symlinks=False, ignore=_ignore_app_stage_noise)
        _validate_staged_app_source(stage_root, source, target_platform)
        return stage_root

    # Windows content roots are usually directories containing the exe/resources.
    # Stage the contents of that directory into a clean depot root.
    if stage_root.exists():
        shutil.rmtree(stage_root)
    stage_root.mkdir(parents=True, exist_ok=True)
    if source.is_file():
        shutil.copy2(source, stage_root / source.name)
    else:
        for child in source.iterdir():
            dest = stage_root / child.name
            if child.name in _ignore_app_stage_noise(str(source), [child.name]):
                _log(f"Skipping app staging item: {child}")
                continue
            if child.is_dir():
                _log(f"Staging app directory: {child} -> {dest}")
                shutil.copytree(child, dest, symlinks=False, ignore=_ignore_app_stage_noise)
            elif child.is_file():
                shutil.copy2(child, dest)
    _validate_staged_app_source(stage_root, source, target_platform)
    return stage_root


def _default_app_source(cinter_root: Path, target_platform: str) -> Path:
    """Resolve the current Release app output, with legacy layouts as fallbacks.

    CinterForge now centralizes generated build products below
    CinterForge/Builds/DerivedData/Release on both platforms. Older source trees
    placed Xcode and Visual Studio outputs in tool-specific folders, so retain
    those locations only as compatibility candidates.
    """
    release_root = cinter_root / "Builds" / "DerivedData" / "Release"

    if target_platform == "mac":
        candidates = [
            release_root / APP_BUNDLE_NAME,
            cinter_root
            / "Builds"
            / "DerivedData"
            / "CinterForge"
            / "Build"
            / "Products"
            / "Release"
            / APP_BUNDLE_NAME,
        ]
    else:
        candidates = [
            release_root,
        ]

    for candidate in candidates:
        if candidate.exists():
            return candidate

    # Return the current canonical location so the eventual error names the path
    # the build is expected to produce, rather than an obsolete legacy layout.
    return candidates[0]


def _generate_app_item(
    cinter_root: Path,
    publish_config: dict[str, Any],
    config_env: dict[str, str],
    vdf_root: Path,
    branch: str,
    target_platform: str,
) -> BuildItem:
    app_id = _config_env(config_env, "CINTERFORGE_STEAM_APP_ID", default=str(publish_config.get("steam_app_id", "")))
    if target_platform == "mac":
        depot_id = _config_env(
            config_env,
            "CINTERFORGE_STEAM_MAC_DEPOT_ID",
            "CINTERFORGE_STEAM_MAIN_MAC_DEPOT_ID",
            default=str(publish_config.get("main_mac_depot_id", "")),
        )
        raw_source = _config_env(
            config_env,
            "CINTERFORGE_STEAM_MAC_APP_ROOT",
            "CINTERFORGE_STEAM_APP_MAC_ROOT",
            "CINTERFORGE_STEAM_APP_ROOT",
            default="",
        )
    else:
        depot_id = _config_env(
            config_env,
            "CINTERFORGE_STEAM_WIN_DEPOT_ID",
            "CINTERFORGE_STEAM_MAIN_WIN_DEPOT_ID",
            default=str(publish_config.get("main_depot_id", "")),
        )
        raw_source = _config_env(
            config_env,
            "CINTERFORGE_STEAM_WIN_APP_ROOT",
            "CINTERFORGE_STEAM_APP_WIN_ROOT",
            "CINTERFORGE_STEAM_APP_ROOT",
            default="",
        )

    if not app_id.strip() or not depot_id.strip():
        raise SystemExit(
            "Steam app publishing requires your own app and platform depot IDs "
            "in --steam-publish-config or providers.steam.env."
        )

    source = _resolve_cinter_path(cinter_root, raw_source) if raw_source else _default_app_source(cinter_root, target_platform)
    assert source is not None

    app_stage_base_raw = _config_env(config_env, "CINTERFORGE_STEAM_APP_STAGE_ROOT", default="")
    app_stage_base = _resolve_cinter_path(cinter_root, app_stage_base_raw) if app_stage_base_raw else (vdf_root / "app_content")
    assert app_stage_base is not None
    stage_root = app_stage_base / target_platform
    staged_content_root = _copy_app_source(source.resolve(), stage_root, target_platform)

    app_dir = vdf_root / "app"
    build_output = vdf_root / "output"
    name = f"CinterForge app ({target_platform})"
    depot_vdf = app_dir / f"depot_{depot_id}_cinterforge_app_{target_platform}.vdf"
    app_vdf = app_dir / f"app_{app_id}_cinterforge_app_{target_platform}.vdf"
    desc = _target_build_desc("app", target_platform, config_env)
    _write_text(depot_vdf, _depot_vdf(depot_id, staged_content_root, "."))
    _write_text(app_vdf, _app_vdf(app_id, depot_id, depot_vdf, desc, branch, build_output))

    manifest = [{
        "name": name,
        "kind": "app",
        "platform": target_platform,
        "app_id": app_id,
        "depot_id": depot_id,
        "source_root": str(source),
        "content_root": str(staged_content_root),
        "depot_path": ".",
        "build_desc": desc,
        "app_vdf": str(app_vdf),
        "depot_vdf": str(depot_vdf),
    }]
    _write_text(app_dir / f"steam_app_vdf_manifest_{target_platform}.json", json.dumps(manifest, indent=2))
    return BuildItem(name, app_id, depot_id, staged_content_root, ".", app_vdf, depot_vdf)


def _find_steamcmd(cinter_root: Path, config_env: dict[str, str], target_platform: str) -> Path:
    raw = _config_env(config_env, "CINTERFORGE_STEAMCMD_PATH", "STEAMCMD_PATH", "STEAMCMD", default="")
    if raw:
        path = _resolve_cinter_path(cinter_root, raw)
        if path and path.exists():
            return path
        raise SystemExit(f"SteamCMD not found at configured path: {path}")

    raise SystemExit(
        "SteamCMD is not configured. Set CINTERFORGE_STEAMCMD_PATH "
        "in ~/dev/config.json under providers.steam.env."
    )


def _quote_steamcmd(value: str) -> str:
    return '"' + value.replace('"', '\\"') + '"'


def _run_steamcmd(steamcmd: Path, config_env: dict[str, str], items: list[BuildItem], dry_run: bool, target_platform: str) -> None:
    _log("Steam build upload plan:")
    for item in items:
        _log(f"- {item.name} | App {item.app_id} | Depot {item.depot_id} | {item.content_root} -> {item.depot_path}")
        _log(f"  App VDF: {item.app_vdf}")

    if dry_run:
        _log("Dry run complete. No SteamCMD upload was started.")
        return

    account = _config_env(config_env, "CINTERFORGE_STEAM_ACCOUNT", "STEAM_ACCOUNT", "STEAM_USER")
    password = _config_env(config_env, "CINTERFORGE_STEAM_PASSWORD", "STEAM_PASSWORD", "STEAM_PASS")
    guard = _config_env(config_env, "CINTERFORGE_STEAM_GUARD_CODE", "STEAM_GUARD_CODE", default="")
    guard_enabled = _config_env(
        config_env,
        "CINTERFORGE_STEAM_USE_GUARD_CODE",
        "STEAM_USE_GUARD_CODE",
        default="",
    ).strip().lower() in {"1", "true", "yes", "on"}

    if not account or not password:
        raise SystemExit("Steam Publish requires CINTERFORGE_STEAM_ACCOUNT and CINTERFORGE_STEAM_PASSWORD in ~/dev/config.json providers.steam.env")

    if target_platform == "mac" and steamcmd.name.endswith(".sh"):
        try:
            steamcmd.chmod(steamcmd.stat().st_mode | 0o111)
        except OSError:
            pass

    lines = ["@NoPromptForPassword 1", "@ShutdownOnFailedCommand 1", ""]
    login = f"login {_quote_steamcmd(account)} {_quote_steamcmd(password)}"
    if guard and guard_enabled:
        # Steam mobile approvals are not numeric Steam Guard codes.  By default
        # leave the login command as username/password only so SteamCMD can wait
        # for the normal phone approval flow instead of interpreting a config
        # value as a stale two-factor code and failing immediately.
        login += f" {_quote_steamcmd(guard)}"
    elif guard and not guard_enabled:
        _log(
            "Steam Guard code value present but ignored; "
            "approve the Steam login on the phone, or set "
            "CINTERFORGE_STEAM_USE_GUARD_CODE=1 to pass a numeric code."
        )
    lines.append(login)
    lines.append("")
    app_vdfs: list[Path] = []
    seen_app_vdfs: set[Path] = set()
    for item in items:
        app_vdf = item.app_vdf.resolve()
        if app_vdf in seen_app_vdfs:
            continue
        seen_app_vdfs.add(app_vdf)
        app_vdfs.append(app_vdf)

    _log(f"Running {len(app_vdfs)} unique AppBuild VDF(s) for {len(items)} planned depot item(s).")

    for app_vdf in app_vdfs:
        lines.append(f"run_app_build {_quote_steamcmd(str(app_vdf))}")
    lines.extend(["", "quit", ""])

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as handle:
        handle.write("\n".join(lines))
        script_path = Path(handle.name)
    try:
        _log("Uploading to Steam with ONE SteamCMD login session...")
        subprocess.run([str(steamcmd), "+runscript", str(script_path)], check=True)
    finally:
        try:
            script_path.unlink()
        except OSError:
            pass
    _log("Steam upload completed successfully.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Upload CinterForge app and/or DLC depots to Steam from providers.steam.env config.")
    parser.add_argument("--target", choices=("dlc", "app", "all"), default="all", help="What to upload. Default: all.")
    parser.add_argument("--platform", choices=("auto", "mac", "win"), default="auto", help="App platform when --target includes app. Default: auto.")
    parser.add_argument("--dlc", default=None, help="Upload one configured DLC by exact name. Only valid with --target dlc/all.")
    parser.add_argument("--branch", default=None, help="Steam SetLive branch. Default comes from config or nosetlive.")
    parser.add_argument("--config-json", default=None, help="Provider config.json containing providers.steam.env. Paths inside are relative to CinterForge root.")
    parser.add_argument("--steam-publish-config", default=None, help="DLC AppID/DepotID registry JSON. Relative to CinterForge root when not absolute.")
    parser.add_argument("--dry-run", action="store_true", help="Generate/validate VDFs and print the plan without running SteamCMD.")
    args = parser.parse_args()
    if not args.dry_run:
        sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
        from cf.hosted.federation_publish import require_live
        require_live()

    cinter_root = _find_cinter_root(Path.cwd())
    repo_root = cinter_root

    provider_config_path, config_env = _find_provider_config(cinter_root, args.config_json)
    if provider_config_path:
        _log(f"Provider config: {provider_config_path}")
    else:
        _log("Provider config not found; using process environment and script defaults.")

    publish_config_path = _steam_publish_config(cinter_root, config_env, args.steam_publish_config)
    publish_config = _load_json(publish_config_path)
    vdf_root = _vdf_root(cinter_root, publish_config, config_env)
    branch = _branch(config_env, args.branch)
    target_platform = _detect_platform(args.platform)

    _log(f"CinterForge root: {cinter_root}")
    _log(f"CinterForge repo: {repo_root}")
    _log(f"Steam publish config: {publish_config_path}")
    _log(f"VDF root: {vdf_root}")
    _log(f"Branch: {branch}")
    _log(f"Target: {args.target}")

    items: list[BuildItem] = []
    if args.target in {"dlc", "all"}:
        items.extend(_generate_dlc_items(cinter_root, repo_root, publish_config, config_env, vdf_root, branch, args.dlc))
    if args.target in {"app", "all"}:
        items.append(_generate_app_item(cinter_root, publish_config, config_env, vdf_root, branch, target_platform))

    if not items:
        raise SystemExit("No Steam build items selected")

    steamcmd = _find_steamcmd(cinter_root, config_env, target_platform) if not args.dry_run else Path("steamcmd-not-required-for-dry-run")
    _log(f"SteamCMD: {steamcmd}")
    _run_steamcmd(steamcmd, config_env, items, args.dry_run, target_platform)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
