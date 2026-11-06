#========= Copyright 2025+, CinterForge, Inc. All rights reserved. ============
"""Objaverse search/download service used by IFPlayer's F4 asset browser.

The searchable SQLite index is a build product. Runtime search is entirely local;
only an explicit preview/download asks the Objaverse client to fetch model bytes.
All paths are resolved from CinterForge storage/resources so the same code works
from a source checkout, a macOS app bundle, and a Windows install.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

THUMBNAIL_POLICY_VERSION = 2

STRICT_COMMERCIAL_LICENSES = {"by", "cc0"}
_TASK_LOCK = threading.RLock()
_TASKS: dict[str, dict[str, Any]] = {}
_MODEL_CACHE: dict[str, str] = {}


def _storage_roots() -> list[Path]:
    roots: list[Path] = []
    for env_name in ("CINTERFORGE_INSTALL_STORAGE_ROOT", "CINTERFORGE_STORAGE_ROOT"):
        raw = str(os.environ.get(env_name) or "").strip()
        if raw:
            roots.append(Path(raw).expanduser())
    try:
        from cinter.io.HopeFileIO import cinterforgeInstallStorageRootPath
        raw = str(cinterforgeInstallStorageRootPath() or "").strip()
        if raw:
            roots.append(Path(raw).expanduser())
    except Exception:
        pass
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root.resolve())
        if key not in seen:
            seen.add(key); unique.append(root)
    return unique


def _module_candidates() -> list[Path]:
    candidates: list[Path] = []
    raw = str(os.environ.get("CINTERFORGE_OBJAVERSE_INDEX") or "").strip()
    if raw:
        candidates.append(Path(raw).expanduser())
    for root in _storage_roots():
        builds = root if root.name.casefold() == "builds" else root / "Builds"
        candidates.append(builds / "Media" / "ObjaverseSearch" / "objaverse_index.db")
    from cinter.io.HopeFileIO import cinterforgeBuildsRootPath

    candidates.append(
        cinterforgeBuildsRootPath() / "Media" / "ObjaverseSearch" / "objaverse_index.db"
    )
    return candidates


def index_path() -> Path:
    for candidate in _module_candidates():
        if candidate.is_file():
            return candidate.resolve()
    from cinter.io.HopeFileIO import cinterforgeBuildsRootPath

    return (
        cinterforgeBuildsRootPath() / "Media" / "ObjaverseSearch" / "objaverse_index.db"
    ).resolve()


def output_dir() -> Path:
    for root in _storage_roots():
        builds = root if root.name.casefold() == "builds" else root / "Builds"
        path = builds / "Media" / "ObjaverseSearch"
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()
    db = index_path()
    path = db.parent
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".cinterforge-write-test"
        probe.write_bytes(b"")
        probe.unlink(missing_ok=True)
        return path.resolve()
    except Exception:
        local = str(os.environ.get("LOCALAPPDATA") or "").strip()
        if local:
            path = Path(local) / "CinterForge" / "Builds" / "Media" / "ObjaverseSearch"
        elif sys.platform == "darwin":
            path = Path.home() / "Library" / "Application Support" / "CinterForge" / "Builds" / "Media" / "ObjaverseSearch"
        else:
            path = Path.home() / ".cinterforge" / "Builds" / "Media" / "ObjaverseSearch"
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()


def _connect() -> sqlite3.Connection:
    db = index_path()
    if not db.is_file():
        raise FileNotFoundError(f"Objaverse index is not installed: {db}")
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    return con


def _fts_query(text: str) -> str:
    words = re.findall(r"[A-Za-z0-9_]+", str(text or "").lower())
    return " OR ".join(f'"{word}"' for word in words)


def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    raw: dict[str, Any] = {}
    try:
        parsed = json.loads(result.pop("raw_json", "") or "{}")
        raw = parsed if isinstance(parsed, dict) else {}
    except Exception:
        raw = {}
    lic = raw.get("license") if isinstance(raw.get("license"), dict) else {}
    provider_thumbnail_url = str(result.get("thumbnail_url") or "").strip()
    result["provider_thumbnail_url"] = provider_thumbnail_url
    if result.get("uid"):
        result["thumbnail_url"] = f"/objaverse/thumb/{result['uid']}"
    result.update({
        "is_downloadable": raw.get("isDownloadable") is not False,
        "is_protected": raw.get("isProtected") is True,
        "texture_count": raw.get("textureCount"),
        "material_count": raw.get("materialCount"),
        "download_count": raw.get("downloadCount"),
        "license_name": lic.get("fullName") or lic.get("label") or result.get("license") or "",
        "license_requirements": lic.get("requirements") or "",
    })
    return result


def search(query: str, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    fq = _fts_query(query)
    if not fq:
        return {"query": str(query or ""), "results": [], "index": str(index_path())}
    limit = max(1, min(int(limit or 50), 500))
    offset = max(0, int(offset or 0))
    con = _connect()
    try:
        total = int(con.execute(
            "SELECT COUNT(*) FROM assets_fts JOIN assets a ON a.uid=assets_fts.uid WHERE assets_fts MATCH ? AND a.commercial_ok=1",
            (fq,),
        ).fetchone()[0])
        rows = con.execute(
            """
            SELECT a.uid,a.name,a.description,a.tags,a.categories,a.license,a.creator,
                   a.viewer_url,a.source_uri,a.thumbnail_url,a.face_count,a.vertex_count,
                   a.animation_count,a.like_count,a.view_count,a.raw_json,
                   bm25(assets_fts) AS rank
            FROM assets_fts JOIN assets a ON a.uid=assets_fts.uid
            WHERE assets_fts MATCH ? AND a.commercial_ok=1
            ORDER BY rank ASC, COALESCE(a.like_count,0) DESC, COALESCE(a.view_count,0) DESC
            LIMIT ? OFFSET ?
            """, (fq, limit, offset)
        ).fetchall()
    finally:
        con.close()
    return {"query": query, "results": [_row_dict(row) for row in rows], "index": str(index_path()), "total": total, "offset": offset, "limit": limit}


def _asset(uid: str) -> sqlite3.Row | None:
    con = _connect()
    try:
        return con.execute("SELECT uid,name,description,tags,categories,license,creator,viewer_url,source_uri,thumbnail_url,face_count,vertex_count,animation_count,like_count,view_count,raw_json FROM assets WHERE uid=?", (uid,)).fetchone()
    finally:
        con.close()


def _raw(asset: sqlite3.Row | None) -> dict[str, Any]:
    if asset is None:
        return {}
    try:
        value = json.loads(asset["raw_json"] or "{}")
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _license_slug(asset: sqlite3.Row | None, raw: dict[str, Any]) -> str:
    lic = raw.get("license")
    value = (lic.get("slug") or lic.get("label") or "") if isinstance(lic, dict) else (lic or (asset["license"] if asset else "") or "")
    value = str(value).strip().lower()
    if value in {"cc attribution", "creative commons attribution", "cc-by", "cc by"}: return "by"
    if value in {"public domain", "creative commons zero", "cc-0"}: return "cc0"
    return value


def _validate(asset: sqlite3.Row | None) -> tuple[bool, str]:
    if asset is None: return False, "Asset not found."
    raw = _raw(asset)
    slug = _license_slug(asset, raw)
    if slug not in STRICT_COMMERCIAL_LICENSES: return False, f"License is not allowed: {slug or 'unknown'}"
    if raw.get("isDownloadable") is False: return False, "Metadata says this model is not downloadable."
    if raw.get("isProtected") is True: return False, "Metadata says this model is protected."
    return True, ""


def _state(uid: str) -> dict[str, Any]:
    return {"uid": uid, "stage": "idle", "message": "Ready", "error": "", "started_at": None, "elapsed_seconds": 0.0, "permanent_requested": False, "cached_path": "", "saved_path": "", "size_bytes": 0, "complete": False, "model_ready": False}


def status(uid: str) -> dict[str, Any]:
    with _TASK_LOCK:
        state = _TASKS.setdefault(uid, _state(uid))
        if state.get("started_at"):
            state["elapsed_seconds"] = max(0.0, time.time() - float(state["started_at"]))
        return dict(state)


def _update(uid: str, **changes: Any) -> dict[str, Any]:
    with _TASK_LOCK:
        state = _TASKS.setdefault(uid, _state(uid)); state.update(changes)
        if state.get("started_at"): state["elapsed_seconds"] = max(0.0, time.time() - float(state["started_at"]))
        return dict(state)


def model_path(uid: str) -> Path | None:
    raw = _MODEL_CACHE.get(uid) or status(uid).get("cached_path") or ""
    path = Path(raw) if raw else None
    return path if path and path.is_file() else None


def _safe_filename(text: str) -> str:
    return (re.sub(r"[^A-Za-z0-9._-]+", "_", str(text or "").strip())[:90] or "asset")


def _thumbnail_candidates(asset: sqlite3.Row | None) -> list[str]:
    """Return provider thumbnail URLs in preference order, without duplicates."""
    if asset is None:
        return []
    candidates: list[str] = []
    primary = str(asset["thumbnail_url"] or "").strip()
    if primary:
        candidates.append(primary)
    raw = _raw(asset)
    thumbs = raw.get("thumbnails")
    images = thumbs.get("images") if isinstance(thumbs, dict) else None
    if isinstance(images, list):
        rows = [row for row in images if isinstance(row, dict) and str(row.get("url") or "").strip()]
        rows.sort(key=lambda row: abs(int(row.get("width", 512) or 512) - 512))
        candidates.extend(str(row.get("url") or "").strip() for row in rows)
    unique: list[str] = []
    seen: set[str] = set()
    for url in candidates:
        if url and url not in seen:
            seen.add(url)
            unique.append(url)
    return unique


def _current_sketchfab_thumbnails(uid: str) -> list[str]:
    """Resolve current image renditions from the model's canonical provider API.

    The Objaverse index contains a snapshot of Sketchfab image URLs. Those
    renditions can expire or become inaccessible independently of the model.
    Refresh only on failure rather than making a network request per result.
    """
    model_id = str(uid or "").strip()
    if not re.fullmatch(r"[a-fA-F0-9]{32}", model_id):
        return []

    endpoint = f"https://api.sketchfab.com/v3/models/{model_id}"
    request = urllib.request.Request(
        endpoint,
        headers={"Accept": "application/json", "User-Agent": "CinterForge/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            metadata = json.load(response)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError) as exc:
        _thumbnail_log(f"objaverse-thumbnail-metadata-unavailable uid={model_id} error={type(exc).__name__}")
        return []

    images = metadata.get("thumbnails", {}).get("images", []) if isinstance(metadata, dict) else []
    if not isinstance(images, list):
        return []
    valid = [row for row in images if isinstance(row, dict) and isinstance(row.get("url"), str)]
    valid.sort(key=lambda row: abs(int(row.get("width") or 512) - 512))
    return [row["url"].strip() for row in valid if row["url"].strip()]


def _thumbnail_log(message: str) -> None:
    try:
        from .asset_management import log
        log(message)
    except ImportError:
        pass


def thumbnail_path(uid: str) -> Path | None:
    """Return a locally cached thumbnail for an indexed Objaverse asset."""
    asset = _asset(str(uid or "").strip())
    if asset is None:
        return None
    return _download_thumbnail(str(uid), _thumbnail_candidates(asset), refresh_provider=True)


def _download_thumbnail(
    uid: str,
    thumbnail_url: str | list[str] | tuple[str, ...],
    refresh_provider: bool = False,
) -> Path | None:
    """Cache an Objaverse search thumbnail so Saved Assets stays local/offline."""
    urls = [thumbnail_url] if isinstance(thumbnail_url, str) else list(thumbnail_url or [])
    urls = [str(value or "").strip() for value in urls if str(value or "").strip()]
    if not urls:
        return None
    cache_dir = output_dir() / "thumbnails"
    cache_dir.mkdir(parents=True, exist_ok=True)
    # Use a stable .jpg cache filename independent of which provider candidate wins.
    destination = cache_dir / f"{_safe_filename(uid)}.jpg"
    if destination.is_file() and destination.stat().st_size > 0:
        return destination
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Safari/605.1.15",
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        "Referer": "https://sketchfab.com/",
    }
    max_attempts = 4
    failures: list[str] = []
    # The first pass uses the locally indexed metadata. If every rendition is
    # rejected, ask the canonical provider for fresh URLs exactly once.
    tried: set[str] = set()
    for url in urls:
        tried.add(url)
        for attempt in range(1, max_attempts + 1):
            try:
                request = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(request, timeout=20) as response:
                    data = response.read(12 * 1024 * 1024 + 1)
                if not data or len(data) > 12 * 1024 * 1024:
                    raise RuntimeError(f"thumbnail response size invalid: {len(data)}")
                temp = destination.with_name(destination.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
                try:
                    temp.write_bytes(data)
                    temp.replace(destination)
                finally:
                    temp.unlink(missing_ok=True)
                return destination
            except urllib.error.HTTPError as exc:
                failures.append(f"HTTP {exc.code}")
                # Permanent client errors (notably Sketchfab 403/404 thumbnail
                # renditions) will not improve by hammering the same URL. Move
                # immediately to the next provider candidate. 429 and 5xx are
                # transient and retain the bounded retry policy.
                retryable = exc.code == 429 or 500 <= exc.code <= 599
                if not retryable:
                    break
                if attempt < max_attempts:
                    time.sleep(0.15 * (2 ** (attempt - 1)))
            except Exception as exc:
                failures.append(type(exc).__name__)
                if attempt < max_attempts:
                    time.sleep(0.15 * (2 ** (attempt - 1)))
        # A provider may expire or reject one thumbnail rendition. Continue
        # through annotation-provided alternatives without per-attempt log spam.
    if refresh_provider:
        fresh_urls = [url for url in _current_sketchfab_thumbnails(uid) if url not in tried]
        if fresh_urls:
            # Never recursively refresh: one provider metadata lookup per miss.
            refreshed = _download_thumbnail(uid, fresh_urls, refresh_provider=False)
            if refreshed is not None:
                return refreshed

    summary = ",".join(dict.fromkeys(failures)) or "unknown"
    _thumbnail_log(
        f"objaverse-thumbnail-download-failed uid={uid} "
        f"candidates={len(urls)} errors={summary} refreshed={refresh_provider}"
    )
    return None



def save_rendered_thumbnail(uid: str, data_url: str) -> Path:
    """Persist a browser-rendered fallback thumbnail for an Objaverse asset."""
    import base64, io
    value = str(data_url or "").strip()
    if ',' not in value or not value.casefold().startswith('data:image/'):
        raise ValueError("Objaverse thumbnail must be an image data URL")
    header, encoded = value.split(',', 1)
    if ';base64' not in header.casefold():
        raise ValueError("Objaverse thumbnail must be base64 encoded")
    raw = base64.b64decode(encoded, validate=True)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("Objaverse thumbnail is too large")
    from PIL import Image
    cache_dir = output_dir() / "thumbnails"
    cache_dir.mkdir(parents=True, exist_ok=True)
    destination = cache_dir / f"{_safe_filename(uid)}.jpg"
    with Image.open(io.BytesIO(raw)) as opened:
        image = opened.convert('RGB')
        image.thumbnail((512, 512))
        temp = destination.with_name(destination.name + '.tmp.jpg')
        image.save(temp, 'JPEG', quality=82, optimize=True)
        temp.replace(destination)
    return destination

def _save(asset: sqlite3.Row, raw: dict[str, Any], uid: str, query: str, src: Path) -> Path:
    from .asset_management import assets_root, search_name
    metadata=dict(raw)
    for key in ("uid","name","description","tags","categories","license","creator","viewer_url","source_uri","thumbnail_url","face_count","vertex_count","animation_count","like_count","view_count"):
        try: metadata.setdefault(key,asset[key])
        except Exception: pass
    name=search_name(query,fallback=str(metadata.get("name") or uid).split()[0]); safe=_safe_filename(name)
    rel=f"Objects/{safe}/{safe}{src.suffix or '.glb'}"
    files={rel:Path(src)}; row={"path":rel,"name":Path(rel).name,"size":Path(src).stat().st_size,"kind":"3d"}
    thumbnail=_download_thumbnail(uid,str(metadata.get("thumbnail_url") or ""))
    if thumbnail and Path(thumbnail).is_file():
        thumb_rel=f"Objects/{safe}/{safe}.thumb.jpg"; files[thumb_rel]=Path(thumbnail); row["thumbnail_path"]=thumb_rel
    root = assets_root().resolve()
    for relative_path, source_path in files.items():
        destination = (root / relative_path).resolve()
        if root not in destination.parents:
            raise ValueError(f"Objaverse download path escapes Assets: {relative_path}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, destination)
    return Path(rel)

def _import_objaverse_runtime():
    """Import Objaverse from the exact CinterForge packaged Python layout.

    IFPlayer is launched with the packaged app/hopeenv interpreter.  Third-party
    packages are staged in both that venv and, on macOS, the shared embedded
    Python site-packages directory.  Older staged app bundles can have a current
    shared package tree but a stale app/hopeenv copy; search the declared/runtime
    package roots explicitly before reporting a missing module.
    """
    try:
        import objaverse as module
        return module
    except ModuleNotFoundError as first_error:
        import importlib
        import sys

        candidates = []
        declared = str(os.environ.get("CINTERFORGE_SITE_PACKAGES") or "").strip()
        if declared:
            candidates.append(Path(declared))

        here = Path(__file__).resolve()
        try:
            python_root = here.parents[3]
            candidates.append(python_root / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages")
        except IndexError:
            pass

        seen = set()
        attempted = []
        for candidate in candidates:
            try:
                resolved = candidate.expanduser().resolve()
            except OSError:
                continue
            key = str(resolved)
            if key in seen:
                continue
            seen.add(key)
            attempted.append(key)
            if resolved.is_dir() and key not in sys.path:
                sys.path.insert(0, key)

        importlib.invalidate_caches()
        try:
            import objaverse as module
            return module
        except ModuleNotFoundError as final_error:
            detail = ", ".join(attempted) or "<none>"
            raise ModuleNotFoundError(
                f"Objaverse runtime module is not staged for IFPlayer. searched={detail}; "
                f"python={sys.executable}"
            ) from final_error

def _worker(uid: str, query: str) -> None:
    try:
        asset = _asset(uid); ok, reason = _validate(asset)
        if not ok: _update(uid, stage="error", message=reason, error=reason, complete=True); return
        raw = _raw(asset)
        cached = model_path(uid)
        if cached is None:
            _update(uid, stage="downloading", message="Downloading model from Objaverse\u2026", complete=False)
            objaverse = _import_objaverse_runtime()
            result = objaverse.load_objects(uids=[uid], download_processes=1)
            returned = result.get(uid)
            if not returned: raise RuntimeError("Objaverse did not return a model path.")
            cached = Path(returned)
            if not cached.is_file(): raise RuntimeError(f"Objaverse model path does not exist: {cached}")
            _MODEL_CACHE[uid] = str(cached)
        size = cached.stat().st_size
        _update(uid, cached_path=str(cached), size_bytes=size, model_ready=True, stage="preview_ready", message=f"3D model ready ({size / 1048576:.1f} MB)")
        with _TASK_LOCK: permanent = bool(_TASKS[uid].get("permanent_requested"))
        if permanent:
            saved = _save(asset, raw, uid, query, cached)
            _update(uid, saved_path=str(saved), stage="downloaded", message=f"Download complete \u2014 {size / 1048576:.1f} MB", complete=True, model_ready=True)
        else:
            _update(uid, stage="preview_ready", message=f"Interactive 3D preview ready \u2014 {size / 1048576:.1f} MB", complete=True, model_ready=True)
    except Exception as exc:
        text = f"{type(exc).__name__}: {exc}"
        _update(uid, stage="error", message=text, error=text, complete=True)


def start(uid: str, query: str = "", permanent: bool = False) -> dict[str, Any]:
    asset = _asset(uid); ok, reason = _validate(asset)
    if not ok: return _update(uid, stage="error", message=reason, error=reason, complete=True)
    with _TASK_LOCK:
        state = _TASKS.setdefault(uid, _state(uid))
        if permanent: state["permanent_requested"] = True
        cached = model_path(uid)
        if cached and not permanent:
            return _update(uid, cached_path=str(cached), size_bytes=cached.stat().st_size, model_ready=True, complete=True, stage="preview_ready", message="Interactive 3D preview ready")
        if permanent and state.get("saved_path") and Path(str(state["saved_path"])).is_file():
            return _update(uid, complete=True, model_ready=True, stage="downloaded", message="Already downloaded.")
        if state.get("stage") in {"starting", "downloading", "saving"}: return dict(state)
        state.update({"stage": "starting", "message": "Starting\u2026", "error": "", "complete": False, "started_at": time.time()})
        threading.Thread(target=_worker, args=(uid, query), daemon=True, name=f"objaverse-{uid[:8]}").start()
        return dict(state)
