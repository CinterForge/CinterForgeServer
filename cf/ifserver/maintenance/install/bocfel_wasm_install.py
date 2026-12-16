"""Acquire and stage the browser-native Bocfel Z-machine runtime used by IFPlayer.

Server Setup and maintainer ``--update-data`` own the upstream checkout.  Consumer/runtime code
uses only the finished files under ``Builds/InteractiveFiction/Bocfel/Web``; Git and upstream
source are never required on an end-user machine.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from ...engine.build_layout import bocfel_root
import shutil
import subprocess
from typing import Any

from ...engine.process_launch import run_process

BOCFEL_WASM_REPOSITORY = "https://github.com/Randozart/eidolon"
BOCFEL_WASM_REF = "master"
BOCFEL_WASM_SCHEMA = "cinterforge.bocfel-wasm-web.v1"
_RUNTIME_FILES = ("asyncglk.js", "bocfel.js", "bocfel.wasm")
_LICENSE_FILES = ("LICENSE", "NOTICE")


def _log(message: str) -> None:
    print(f"[bocfel-wasm] {message}", flush=True)


def _project_root() -> Path:
    return Path(__file__).resolve().parents[6]


def bocfel_wasm_build_root(repo_root: Path | None = None) -> Path:
    storage = str(os.environ.get("CINTERFORGE_STORAGE_ROOT") or "").strip()
    if storage:
        return Path(storage).expanduser().resolve() / "InteractiveFiction" / "Bocfel"
    repo = Path(repo_root).expanduser().resolve() if repo_root else _project_root()
    return bocfel_root(repo)


def bocfel_wasm_web_root(repo_root: Path | None = None) -> Path:
    return bocfel_wasm_build_root(repo_root) / "Web"


def bocfel_wasm_is_installed(repo_root: Path | None = None) -> bool:
    web = bocfel_wasm_web_root(repo_root)
    return all((web / name).is_file() and (web / name).stat().st_size > 0 for name in _RUNTIME_FILES)


def _run_checked(argv: list[str], *, cwd: Path | None = None, timeout: int = 600) -> subprocess.CompletedProcess:
    _log("run: " + " ".join(argv))
    completed = run_process(argv, cwd=str(cwd) if cwd else None, text=True, timeout=timeout)
    if completed.returncode != 0:
        raise RuntimeError(f"Bocfel WASM setup command failed ({completed.returncode}): {' '.join(argv)}")
    return completed


def _sync_checkout(source: Path, *, refresh: bool, ref: str) -> str:
    git = shutil.which("git")
    if not git:
        raise RuntimeError("Bocfel WASM setup requires git")
    if not (source / ".git").is_dir():
        if source.exists():
            shutil.rmtree(source)
        source.parent.mkdir(parents=True, exist_ok=True)
        _run_checked([git, "clone", "--depth", "1", "--branch", ref, BOCFEL_WASM_REPOSITORY, str(source)])
    elif refresh:
        _run_checked([git, "fetch", "origin", ref, "--depth", "1"], cwd=source)
        _run_checked([git, "checkout", "--detach", "FETCH_HEAD"], cwd=source)
        _run_checked([git, "reset", "--hard", "FETCH_HEAD"], cwd=source)
    completed = run_process([git, "rev-parse", "HEAD"], cwd=str(source), capture_output=True, text=True, timeout=15)
    if completed.returncode != 0:
        raise RuntimeError("Bocfel WASM checkout has no readable git revision")
    return completed.stdout.strip()


def _stage_web(source: Path, web: Path) -> None:
    public = source / "public"
    missing = [name for name in _RUNTIME_FILES if not (public / name).is_file()]
    missing += [name for name in _LICENSE_FILES if not (source / name).is_file()]
    if missing:
        raise RuntimeError("Eidolon checkout is missing Bocfel WASM distribution files: " + ", ".join(missing))
    staging = web.with_name(web.name + ".staging")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        for name in _RUNTIME_FILES:
            shutil.copy2(public / name, staging / name)
        for name in _LICENSE_FILES:
            shutil.copy2(source / name, staging / name)
        if web.exists():
            shutil.rmtree(web)
        staging.replace(web)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def ensure_bocfel_wasm(
    repo_root: Path | None = None,
    *,
    refresh: bool = False,
    force: bool = False,
    acquire_missing: bool = False,
) -> dict[str, Any]:
    """Stage the finished runtime; only an explicit producer may acquire it."""
    repo = Path(repo_root).expanduser().resolve() if repo_root else _project_root()
    root = bocfel_wasm_build_root(repo)
    web = root / "Web"
    manifest_path = root / "bocfel_wasm.json"
    if not refresh and not force:
        if web.exists() or manifest_path.exists():
            missing = [name for name in (*_RUNTIME_FILES, *_LICENSE_FILES)
                       if not (web / name).is_file() or not (web / name).stat().st_size]
            if missing:
                raise RuntimeError(f"Incomplete Bocfel runtime at {web}: {', '.join(missing)}")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict) or manifest.get("schema") != BOCFEL_WASM_SCHEMA or not manifest.get("commit"):
                raise RuntimeError(f"Invalid Bocfel runtime manifest: {manifest_path}")
            _log(f"ready web={web}")
            return manifest
        if not acquire_missing:
            raise RuntimeError(
                f"Bocfel WASM browser runtime is not installed at {web}; run maintainer --update-data or install the packaged third-party web tools"
            )

    source = root / "Source"
    commit = _sync_checkout(source, refresh=refresh or force, ref=BOCFEL_WASM_REF)
    previous: dict[str, Any] = {}
    try:
        previous = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    except Exception:
        previous = {}
    if (
        not force
        and bocfel_wasm_is_installed(repo)
        and all((web / name).is_file() and (web / name).stat().st_size for name in _LICENSE_FILES)
        and str(previous.get("schema") or "") == BOCFEL_WASM_SCHEMA
        and str(previous.get("commit") or "") == commit
    ):
        _log(f"upstream unchanged commit={commit[:12]}; reused staged web runtime={web}")
        return previous

    _stage_web(source, web)
    manifest: dict[str, Any] = {
        "schema": BOCFEL_WASM_SCHEMA,
        "repository": BOCFEL_WASM_REPOSITORY,
        "ref": BOCFEL_WASM_REF,
        "commit": commit,
        "runtime": "Bocfel Z-machine WASM via Emglken/AsyncGlk",
        "web": str(web),
    }
    root.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _log(f"staged commit={commit[:12]} web={web}")
    return manifest
