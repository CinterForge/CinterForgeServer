# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Resolves the product-owned Interactive Fiction native runtime tools.
# Runtime execution must prefer the CinterForge-local tool bundle so Steam/Finder
# launches never depend on Homebrew, Winget, a login shell PATH, or machine-global
# Graphviz/Frotz installations. Developer PATH probing remains a final convenience.
# =============================================================================

"""Resolve CinterForge-owned IF runtime executables and their private environment."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from .process_launch import platform_process_kwargs, run_process, launch_process

_BUNDLE_SCHEMA = "cinterforge.if.runtime-tools.v1"


def _platform_key() -> str:
    system = platform.system().casefold()
    machine = platform.machine().casefold()
    if system == "darwin":
        system = "macos"
    if machine in {"aarch64", "arm64"}:
        machine = "arm64"
    elif machine in {"amd64", "x86_64", "x64"}:
        machine = "x86_64"
    return f"{system}-{machine}"


def _candidate_storage_roots() -> list[Path]:
    roots: list[Path] = []
    for env_name in ("CINTERFORGE_INSTALL_STORAGE_ROOT", "CINTERFORGE_STORAGE_ROOT"):
        raw = str(os.environ.get(env_name, "") or "").strip()
        if raw:
            roots.append(Path(raw).expanduser())

    # Source/standalone execution: find the CinterForge repository containing
    # CinterForgeServer and use its normal mutable Builds tree.
    module = Path(__file__).resolve()
    for parent in module.parents:
        if (parent / "CinterForgeServer").is_dir():
            roots.append(parent / "Builds")
            break

    result: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root.resolve(strict=False))
        if key not in seen:
            seen.add(key)
            result.append(root)
    return result


def _bundle_roots() -> list[Path]:
    explicit = str(os.environ.get("CINTERFORGE_IF_RUNTIME_ROOT", "") or "").strip()
    roots: list[Path] = [Path(explicit).expanduser()] if explicit else []
    roots.extend(root / "InteractiveFiction" / "Tools" for root in _candidate_storage_roots())
    roots.extend(root / "Tools" / "InteractiveFiction" for root in _candidate_storage_roots())
    return roots


def _manifest_is_compatible(bundle_root: Path) -> bool:
    manifest_path = bundle_root / "manifest.json"
    if not manifest_path.is_file():
        return False
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if str(payload.get("schema") or "") != _BUNDLE_SCHEMA:
        return False
    declared = str(payload.get("platform") or "").strip().casefold()
    return not declared or declared == _platform_key().casefold()


def _executable(bundle_root: Path, stem: str) -> Path:
    """Resolve a tool path declared by the bundle manifest, with legacy fallback."""
    suffix = ".exe" if os.name == "nt" else ""
    fallback = Path("bin") / f"{stem}{suffix}"
    manifest_path = bundle_root / "manifest.json"
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        declared_value = (payload.get("tools") or {}).get(stem)
        # Runtime bundle manifests exist in two compatible forms:
        #   Windows:  "dfrotz": "bin/dfrotz.exe"
        #   macOS:    "dfrotz": {"path": "bin/dfrotz", ...metadata...}
        # Accept both.  Treating the metadata object as str() produced a bogus
        # path and was why app-bundle Mac launches could not find dfrotz even
        # though standalone ./Cinter could (the shell had explicit tool env vars).
        if isinstance(declared_value, dict):
            declared_value = declared_value.get("path")
        declared = str(declared_value or "").strip()
        if declared:
            relative = Path(declared.replace("\\", "/"))
            if not relative.is_absolute() and ".." not in relative.parts:
                return bundle_root / relative
    except (OSError, ValueError, TypeError):
        pass
    return bundle_root / fallback


def _looks_like_libfizmo_wrapper(path: Path) -> bool:
    try:
        return b"Interpreter: libfizmo" in path.read_bytes()
    except OSError:
        return False


def _usable_executable(path: Path) -> bool:
    return path.is_file() and (os.name == "nt" or os.access(path, os.X_OK))


def _display_path(path: Path) -> str:
    """Prefer a portable CinterForge-relative diagnostic path."""
    resolved = path.resolve(strict=False)
    for storage in _candidate_storage_roots():
        try:
            return resolved.relative_to(storage.resolve(strict=False)).as_posix()
        except ValueError:
            pass
    return path.name if path.is_absolute() else path.as_posix()


def _announce(tool: str, path: Path, source: str) -> None:
    print(f"[ifplayer tools] {tool} source={source} path={_display_path(path)}", flush=True)


@lru_cache(maxsize=1)
def resolve_zmachine_tester() -> str:
    """Removed: IFPlayer no longer provides or resolves a native Z-machine interpreter."""
    raise RuntimeError(
        "Native Frotz/dfrotz support has been removed from CinterForge. "
        "This caller must be migrated to the Bocfel WASM execution backend."
    )


@lru_cache(maxsize=1)
def resolve_graphviz_dot(*, required: bool = True) -> str | None:
    """Return Graphviz dot, preferring the product-owned runtime bundle."""
    configured = str(os.environ.get("CINTERFORGE_GRAPHVIZ_DOT", "") or "").strip()
    if configured:
        candidate = Path(shutil.which(configured) or configured).expanduser()
        if _usable_executable(candidate):
            _announce("dot", candidate, "environment")
            return str(candidate)

    for bundle_root in _bundle_roots():
        candidate = _executable(bundle_root, "dot")
        if _manifest_is_compatible(bundle_root) and _usable_executable(candidate):
            _announce("dot", candidate, "cinterforge-runtime-bundle")
            return str(candidate)

    resolved = shutil.which("dot")
    if resolved:
        _announce("dot", Path(resolved), "developer-path")
        return resolved

    if required:
        raise RuntimeError(
            "Interactive Fiction runtime is incomplete: Graphviz 'dot' was not found in the "
            "CinterForge runtime bundle. Run normal CinterForge setup."
        )
    return None


@lru_cache(maxsize=1)
def resolve_graphviz_neato(*, required: bool = False) -> str | None:
    """Return bundled Graphviz neato when fixed-position SVG rendering needs it."""
    configured = str(os.environ.get("CINTERFORGE_GRAPHVIZ_NEATO", "") or "").strip()
    if configured:
        candidate = Path(shutil.which(configured) or configured).expanduser()
        if _usable_executable(candidate):
            _announce("neato", candidate, "environment")
            return str(candidate)

    for bundle_root in _bundle_roots():
        candidate = _executable(bundle_root, "neato")
        if _manifest_is_compatible(bundle_root) and _usable_executable(candidate):
            _announce("neato", candidate, "cinterforge-runtime-bundle")
            return str(candidate)

    resolved = shutil.which("neato")
    if resolved:
        _announce("neato", Path(resolved), "developer-path")
        return resolved
    if required:
        raise RuntimeError(
            "Interactive Fiction runtime is incomplete: Graphviz 'neato' was not found in the "
            "CinterForge runtime bundle. Run normal CinterForge setup."
        )
    return None



def hidden_subprocess_kwargs() -> dict[str, object]:
    """Compatibility alias for the centralized IFPlayer process contract."""
    return platform_process_kwargs(hide_window=True)

def runtime_tool_environment(executable: str | Path) -> dict[str, str]:
    """Return environment additions for a relocatable CinterForge native tool.

    The bundle builder places private dylibs/DLLs under ``lib`` and Graphviz
    plugins under ``lib/graphviz``.  These additions are process-local; setup
    never mutates the user's global PATH or loader configuration.
    """
    env = os.environ.copy()
    path = Path(executable).resolve(strict=False)

    # Only CinterForge-owned relocatable tools have a sibling private ``lib``
    # directory that belongs on the loader path. A developer/system executable
    # such as /usr/bin/dot must inherit the host loader environment unchanged.
    # Treating /usr/bin/dot as <bundle>/bin/dot makes <bundle> resolve to /usr
    # and prepends /usr/lib to LD_LIBRARY_PATH; on Linux that can force Graphviz
    # to load an incompatible libc and fail before IFPlayer reaches Frotz.
    owned_bundle_root = None
    for candidate in _bundle_roots():
        candidate_resolved = candidate.expanduser().resolve(strict=False)
        try:
            path.relative_to(candidate_resolved)
        except ValueError:
            continue
        owned_bundle_root = candidate_resolved
        break

    if owned_bundle_root is None:
        return env

    bundle_root = owned_bundle_root
    bin_dir = bundle_root / "bin"
    lib_dir = bundle_root / "lib"
    env["PATH"] = str(bin_dir) + os.pathsep + str(env.get("PATH", ""))
    if os.name == "nt":
        env["PATH"] = str(lib_dir) + os.pathsep + env["PATH"]
    elif platform.system() == "Darwin":
        previous = str(env.get("DYLD_LIBRARY_PATH", "") or "")
        env["DYLD_LIBRARY_PATH"] = str(lib_dir) + (os.pathsep + previous if previous else "")
    else:
        previous = str(env.get("LD_LIBRARY_PATH", "") or "")
        env["LD_LIBRARY_PATH"] = str(lib_dir) + (os.pathsep + previous if previous else "")
    graphviz_plugins = lib_dir / "graphviz"
    if graphviz_plugins.is_dir():
        env["GVBINDIR"] = str(graphviz_plugins)
    return env
