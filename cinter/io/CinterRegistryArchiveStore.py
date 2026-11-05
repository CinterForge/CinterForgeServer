# -*- coding: utf-8 -*-
"""
CinterRegistryArchiveStore.py
---------------------------
Generic Desktop registry archive staging for Identifire plugins.

This mirrors the iOS registry archive model: a plugin supplies a publisher zip
(WIZCST.zip, POKEMN.zip, KONAMI.zip, etc.).  The runtime validates/stages it
once and normalizes any accepted archive layout to:

    <storage_root>/RegistryCache/<sha256>/Registry/<PUBLISHER_CODE>/...

Accepted input layouts:
    CardRecognitionIndex.jsonl                    (files at zip root)
    POKEMN/CardRecognitionIndex.jsonl             (publisher folder at zip root)
    Registry/POKEMN/CardRecognitionIndex.jsonl    (already normalized)
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path
from typing import Dict, Optional

try:
    from cinter.io.CinterLog import print_log
except Exception:  # pragma: no cover
    def print_log(message):
        print(message)


REQUIRED_REGISTRY_FILES = (
    "Cards.csv",
    "Sets.csv",
    "CardRecognitionIndex.jsonl",
)


def sha256_file(path: str | os.PathLike, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _safe_publisher_code(value: str) -> str:
    code = str(value or "").strip().upper()
    if not code or len(code) > 12 or any((not ch.isalnum()) for ch in code):
        raise ValueError(f"invalid registry publisher code: {value!r}")
    return code


def _safe_extract_zip(zip_path: Path, incoming_dir: Path) -> None:
    incoming_dir.mkdir(parents=True, exist_ok=True)
    root = incoming_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if not name or name.startswith("/") or ".." in Path(name).parts:
                raise ValueError(f"unsafe registry zip member path: {info.filename!r}")
            target = (incoming_dir / name).resolve()
            try:
                target.relative_to(root)
            except ValueError as exc:
                raise ValueError(f"registry zip member escapes destination: {info.filename!r}") from exc
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)


def _copy_tree_contents(src: Path, dst: Path) -> int:
    count = 0
    dst.mkdir(parents=True, exist_ok=True)
    for child in src.iterdir():
        target = dst / child.name
        if child.is_dir():
            count += _copy_tree_contents(child, target)
        elif child.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(child, target)
            count += 1
    return count


def _find_payload_root(incoming_dir: Path, publisher_code: str) -> Path:
    publisher = _safe_publisher_code(publisher_code)
    candidates = [
        incoming_dir / "Registry" / publisher,
        incoming_dir / publisher,
        incoming_dir,
    ]
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        if any((candidate / name).is_file() for name in REQUIRED_REGISTRY_FILES):
            return candidate
    # Be permissive for price-only archives or future plugin registries, but log it.
    for candidate in candidates:
        if candidate.is_dir() and any(child.is_file() for child in candidate.iterdir()):
            print_log(f"[CinterRegistryArchiveStore] payload root lacks standard files, using {candidate}")
            return candidate
    raise FileNotFoundError(f"no registry payload folder found for publisher {publisher} in {incoming_dir}")


def default_registry_cache_root() -> Path:
    try:
        from cinter.io.CinterFileIO import cinterforgeInstallStorageRootPath
        return Path(cinterforgeInstallStorageRootPath()) / "RegistryCache"
    except Exception:
        from cinter.io.CinterIO import cinterforgeBuildsRootPath
        return cinterforgeBuildsRootPath() / "Intermediates" / "Cache" / "Registry"


def prepare_registry_archive(
    archive_path: str | os.PathLike,
    publisher_code: str,
    expected_sha256: str | None = None,
    expected_size: int | None = None,
    cache_root: str | os.PathLike | None = None,
) -> Dict[str, object]:
    archive = Path(archive_path).expanduser().resolve()
    publisher = _safe_publisher_code(publisher_code)
    if not archive.is_file():
        raise FileNotFoundError(f"registry archive not found: {archive}")

    actual_size = archive.stat().st_size
    if expected_size is not None and int(expected_size) > 0 and actual_size != int(expected_size):
        raise ValueError(f"registry archive size mismatch for {archive}: expected {expected_size}, got {actual_size}")

    actual_sha = sha256_file(archive)
    if expected_sha256 and str(expected_sha256).strip().lower() != actual_sha.lower():
        raise ValueError(f"registry archive sha256 mismatch for {archive}: expected {expected_sha256}, got {actual_sha}")

    root = Path(cache_root).expanduser().resolve() if cache_root else default_registry_cache_root().resolve()
    cache_dir = root / actual_sha
    registry_root = cache_dir / "Registry"
    publisher_dir = registry_root / publisher
    marker = cache_dir / ".registry_ready.json"

    if marker.is_file() and publisher_dir.is_dir():
        try:
            ready = json.loads(marker.read_text(encoding="utf-8"))
            if ready.get("sha256") == actual_sha and ready.get("publisher_code") == publisher:
                print_log(f"[CinterRegistryArchiveStore] using cached registry {publisher}: {publisher_dir}")
                return {
                    "ok": True,
                    "cached": True,
                    "publisher_code": publisher,
                    "sha256": actual_sha,
                    "archive_size": actual_size,
                    "registry_root": str(registry_root),
                    "publisher_dir": str(publisher_dir),
                    "cache_dir": str(cache_dir),
                }
        except Exception:
            pass

    tmp = cache_dir / "incoming.tmp"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    if publisher_dir.exists():
        shutil.rmtree(publisher_dir, ignore_errors=True)
    registry_root.mkdir(parents=True, exist_ok=True)

    print_log(f"[CinterRegistryArchiveStore] staging registry archive {archive} publisher={publisher}")
    _safe_extract_zip(archive, tmp)
    payload_root = _find_payload_root(tmp, publisher)
    copied = _copy_tree_contents(payload_root, publisher_dir)
    shutil.rmtree(tmp, ignore_errors=True)

    marker.write_text(json.dumps({
        "ok": True,
        "publisher_code": publisher,
        "sha256": actual_sha,
        "archive_size": actual_size,
        "copied_files": copied,
        "registry_root": str(registry_root),
        "publisher_dir": str(publisher_dir),
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    print_log(f"[CinterRegistryArchiveStore] staged registry {publisher}: files={copied} dir={publisher_dir}")
    return {
        "ok": True,
        "cached": False,
        "publisher_code": publisher,
        "sha256": actual_sha,
        "archive_size": actual_size,
        "copied_files": copied,
        "registry_root": str(registry_root),
        "publisher_dir": str(publisher_dir),
        "cache_dir": str(cache_dir),
    }
