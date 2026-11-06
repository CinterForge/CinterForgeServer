#========= Copyright 2025+, CinterForge, Inc. All rights reserved. ============
"""Cloudflare visual asset catalog operations.

This module owns discovery and parsing of the Cloudflare browser catalog.  It
intentionally does not own local saved-asset persistence, Blockify, or Story
binding.  ``asset_management`` remains the compatibility facade for callers.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_MODEL_SUFFIXES = {".glb", ".gltf"}
_CATALOG_FILENAME = ".cinterforge_catalog.json"


def build_visual_catalog(root: Path, *, sha256_file: Callable[[Path], str]) -> dict[str, Any]:
    """Build the portable browser catalog published with Cloudflare Assets."""
    root = Path(root).resolve()
    all_paths = [path for path in root.rglob("*") if path.is_file() and path.name != _CATALOG_FILENAME]
    by_relative_path = {
        path.relative_to(root).as_posix().casefold(): path
        for path in all_paths
    }
    paired_thumbnails: set[str] = set()
    thumbnail_for_model: dict[str, str] = {}

    for path in all_paths:
        if path.suffix.casefold() not in _MODEL_SUFFIXES:
            continue
        relative_path = path.relative_to(root).as_posix()
        base_path = relative_path.rsplit(".", 1)[0]
        for suffix in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            candidate = f"{base_path}.thumb{suffix}"
            if candidate.casefold() in by_relative_path:
                thumbnail_for_model[relative_path.casefold()] = candidate
                paired_thumbnails.add(candidate.casefold())
                break

    files: list[dict[str, Any]] = []
    for path in sorted(all_paths, key=lambda item: item.relative_to(root).as_posix().casefold()):
        relative_path = path.relative_to(root).as_posix()
        if relative_path.startswith(".cinterforge_") or "/.cinterforge_" in relative_path:
            continue
        suffix = path.suffix.casefold()
        if suffix in _MODEL_SUFFIXES:
            kind = "3d"
        elif suffix in _IMAGE_SUFFIXES:
            if relative_path.casefold() in paired_thumbnails:
                continue
            kind = "image"
        else:
            continue
        row: dict[str, Any] = {
            "path": relative_path,
            "name": path.name,
            "size": path.stat().st_size,
            "sha256": sha256_file(path),
            "kind": kind,
        }
        thumbnail_path = thumbnail_for_model.get(relative_path.casefold())
        if kind == "3d" and thumbnail_path:
            row["thumbnail_path"] = thumbnail_path
        files.append(row)

    return {
        "schema": "cinterforge.cloudflare-visual-catalog.v1",
        "root": "Assets",
        "authority": "cloudflare",
        "files": files,
    }


def visual_catalog_url(public_asset_base_url: str) -> str:
    base_url = str(public_asset_base_url or "").rstrip("/")
    if not base_url:
        raise RuntimeError("CinterForge public Assets base URL is unavailable")
    return base_url + "/" + _CATALOG_FILENAME


def authenticated_asset_keys(*, prefix: str, log_message: Callable[[str], None]) -> list[str]:
    """Enumerate the canonical Assets prefix through authenticated R2."""
    from cinter.ifserver.assets.collaboration_sync import _r2_config

    r2, config = _r2_config()
    try:
        remote = r2._list_remote(config, prefix)
    except Exception as exc:
        raise RuntimeError(f"Cloudflare Assets R2 listing failed for {prefix}: {exc}") from exc
    if not isinstance(remote, dict):
        raise RuntimeError(f"Cloudflare Assets R2 listing returned invalid inventory for {prefix}")

    keys: list[str] = []
    for raw_key in remote.keys():
        relative_path = str(raw_key or "").replace("\\", "/").lstrip("/")
        if relative_path and not relative_path.endswith("/") and ".." not in Path(relative_path).parts:
            keys.append(relative_path)
    log_message(f"cloudflare-r2-list prefix={prefix!r} objects={len(keys)}")
    return sorted(set(keys), key=str.casefold)


def visual_catalog_from_keys(keys: list[str]) -> dict[str, Any]:
    """Create the legacy visual-catalog shape from an authenticated R2 inventory."""
    normalized = sorted(
        {str(key).replace("\\", "/").lstrip("/") for key in keys if str(key).strip()},
        key=str.casefold,
    )
    lookup = {key.casefold(): key for key in normalized}
    paired_thumbnails: set[str] = set()
    thumbnail_for_model: dict[str, str] = {}

    for relative_path in normalized:
        if Path(relative_path).suffix.casefold() not in _MODEL_SUFFIXES:
            continue
        base_path = relative_path.rsplit(".", 1)[0]
        for suffix in _IMAGE_SUFFIXES:
            candidate = f"{base_path}.thumb{suffix}"
            actual = lookup.get(candidate.casefold())
            if actual:
                thumbnail_for_model[relative_path.casefold()] = actual
                paired_thumbnails.add(actual.casefold())
                break

    files: list[dict[str, Any]] = []
    for relative_path in normalized:
        if relative_path.startswith(".cinterforge_") or "/.cinterforge_" in relative_path:
            continue
        suffix = Path(relative_path).suffix.casefold()
        if suffix in _MODEL_SUFFIXES:
            kind = "3d"
        elif suffix in _IMAGE_SUFFIXES:
            if relative_path.casefold() in paired_thumbnails:
                continue
            kind = "image"
        else:
            continue
        row: dict[str, Any] = {
            "path": relative_path,
            "name": Path(relative_path).name,
            "size": 0,
            "kind": kind,
        }
        thumbnail_path = thumbnail_for_model.get(relative_path.casefold())
        if kind == "3d" and thumbnail_path:
            row["thumbnail_path"] = thumbnail_path
        files.append(row)

    return {
        "schema": "cinterforge.cloudflare-visual-catalog.v1",
        "root": "Assets",
        "authority": "cloudflare-r2-list",
        "files": files,
    }


def load_visual_catalog(
    *,
    prefix: str,
    list_asset_keys: Callable[[], list[str]],
    catalog_from_keys: Callable[[list[str]], dict[str, Any]],
) -> dict[str, Any]:
    """Load the visual catalog through authenticated R2, with inventory fallback."""
    from cinter.ifserver.assets.collaboration_sync import _r2_config, _r2_key

    r2, config = _r2_config()
    key = _r2_key(prefix, _CATALOG_FILENAME)
    try:
        _status, _headers, body = r2._request(config, "GET", key=key)
    except RuntimeError as exc:
        if "HTTP 404" in str(exc) or "NoSuchKey" in str(exc):
            return catalog_from_keys(list_asset_keys())
        raise RuntimeError(f"Cloudflare visual asset catalog read failed for {key}: {exc}") from exc

    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Cloudflare visual asset catalog is invalid JSON: {key}: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("files"), list):
        raise RuntimeError(f"Cloudflare visual asset catalog is invalid: {key}")
    return payload
