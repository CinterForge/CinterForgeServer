"""CinterForge portable runtime and published Registry API.

Deploy this single Python handler on the Registry API host, separate from
the Hugo static/ directory published to Cloudflare. The WSGI host invokes ``application(environ, start_response)`` (WSGI), or executes
this file as CGI. CGI requests use ``CinterRuntime.py?route=/api/packs``.
Registry WSGI mount: ``/api?resource=packs`` (callable ``application``).
``/api?resource=application`` redirects the browser to the CDN website root.
For local testing run ``python3 CinterRuntime.py``. Its main() serves the
actual Builds/websites/dev staging tree and catalogued Builds assets through
the same WSGI application function, not a second backend implementation.

Public manifests are read from Cloudflare over HTTPS when configured. The
checked-in *metadata-only* pack catalog is the offline fallback. This file
never runs an AI model, mounts a local drive, installs DLC, or accepts writes.
"""

from __future__ import annotations

import argparse
from functools import lru_cache
from http import HTTPStatus
import json
import mimetypes
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlparse
from urllib.request import Request, urlopen

# Deployment configuration. No credentials are required or accepted.
MANIFEST_URL = os.environ.get("CINTERFORGE_PUBLIC_MANIFEST_URL", "").strip()
ASSET_BASE_URL = os.environ.get("CINTERFORGE_PUBLIC_ASSET_BASE_URL", "").strip()
DOWNLOAD_URL = os.environ.get("CINTERFORGE_DOWNLOAD_URL", "").strip()
# Same default origin as config/production/hugo.toml. Registry deployments
# can override this without modifying any generated Hugo output.
APPLICATION_URL = os.environ.get("CINTERFORGE_APPLICATION_URL", "https://cinterforge.ucreg.io/websites/dev/index.html").strip()
# Authored fallback metadata is optional: the staged runtime must operate
# entirely from Builds and published catalogs without depending on source files.
CATALOG_FILE = (Path(__file__).resolve().parents[3] / "CinterForgeWebApp/static/Code/Workspaces/Collection/cinterforge_packs.json"
                if Path(__file__).resolve().parent.name == "csRuntime" else Path("/nonexistent/cinterforge_packs.json"))
MAX_MANIFEST_BYTES = 8 * 1024 * 1024

# In development only, serve the SAME catalog consumed by Cinter Publish.
# Namecheap runs application() with no local Builds access and a published URL.
# Local main() explicitly chooses the sibling Builds root and staged website.
_LOCAL_BUILDS: Path | None = None
_LOCAL_SITE: Path | None = None
_BUILDS_CATALOG = Path("Intermediates/Reports/Builds/BUILDS_CATALOG.json")
_LOCAL_ASSET_PREFIX = "/_builds-assets/"
_PUBLIC_BUILD_KINDS = frozenset({"pack-card", "pack-install-card", "pack-master", "template"})
_PUBLIC_FILE_SUFFIXES = frozenset({
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".json",
    ".glb", ".gltf", ".bin", ".obj", ".mtl", ".stl", ".usdz",
    ".mp3", ".ogg", ".wav", ".mp4", ".webm", ".txt",
})

# Only explicit, published URLs are exposed. Never return local/Builds paths,
# source machine names, install recipes, or Cloudflare private object keys.
PUBLIC_PACK_FIELDS = (
    "pack_name", "pack_title", "Title", "Description", "pack_kind", "pack_section",
    "pack_type", "steam_app_id", "steam_app_name", "pack_group", "Number",
    "Publish Date", "built_in", "template_id", "pack_card_template", "schema",
    "payload_policy", "pack_size_bytes", "size_bytes", "category", "tags",
)
PUBLIC_ASSET_FIELDS = ("public_url", "publicUrl", "asset_url", "assetUrl", "thumbnail_url", "thumbnailUrl", "card_url", "cardUrl", "preview_url", "previewUrl", "image_url", "imageUrl")
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


def _https_url(value: object, *, allowed_base: str = "") -> str:
    """Permit only published HTTPS assets, optionally restricted to CDN origin."""
    if not isinstance(value, str) or not value.strip():
        return ""
    value = value.strip()
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return ""
    if parsed.port not in (None, 443) or parsed.fragment:
        return ""
    if allowed_base:
        root = urlparse(allowed_base)
        if root.scheme != "https" or parsed.netloc.lower() != root.netloc.lower():
            return ""
        prefix = root.path.rstrip("/")
        if prefix and not (parsed.path == prefix or parsed.path.startswith(prefix + "/")):
            return ""
    return value


def _json_response(status: int, payload: dict | list):
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return status, [("Content-Type", "application/json; charset=utf-8"),
                    ("Cache-Control", "public, max-age=60" if status == 200 else "no-store"),
                    ("X-Content-Type-Options", "nosniff")], body


def _builds_root() -> Path | None:
    """Local test mode is opt-in. Hosted handlers never scan the host filesystem."""
    value = os.environ.get("CINTERFORGE_LOCAL_BUILDS", "").strip()
    return _LOCAL_BUILDS or (Path(value).expanduser().resolve() if value else None)


def _public_build_records(builds: Path) -> tuple[dict, dict[str, dict]]:
    """Read the existing generated Builds inventory, not an invented web catalog.

    Keep the mapping from published object keys to local files private. Never
    include internal, unclassified, or runtime files in the returned manifest.
    """
    path = builds / _BUILDS_CATALOG
    stat = path.stat()
    return _cached_build_records(str(path), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=4)
def _cached_build_records(path: str, mtime_ns: int, size: int) -> tuple[dict, dict[str, dict]]:
    with Path(path).open(encoding="utf-8") as source:
        catalog = json.load(source)
    if catalog.get("schema") != "cinterforge.builds.catalog.v1":
        raise ValueError("Unsupported Builds catalog schema")
    allowed: dict[str, dict] = {}
    for record in catalog.get("files", []):
        if not isinstance(record, dict):
            continue
        if record.get("classification") not in ("production", "development"):
            continue
        if record.get("kind") not in _PUBLIC_BUILD_KINDS:
            continue
        key, relative = record.get("object_key"), record.get("path")
        if not isinstance(key, str) or not isinstance(relative, str):
            continue
        # No absolute paths, hidden filenames, empty components, or traversal.
        if any(not part or part in (".", "..") or part.startswith(".")
               for part in key.split("/") + relative.split("/")):
            continue
        if Path(relative).suffix.lower() not in _PUBLIC_FILE_SUFFIXES:
            continue
        allowed[key] = record
    return catalog, allowed


def _builds_manifest(builds: Path) -> dict:
    """Derive local preview from discovered Assistants and staged Builds files.

    The resulting JSON follows the same schema as the Cloudflare manifest and
    contains request paths, never machine-specific filesystem paths.
    """
    catalog, allowed = _public_build_records(builds)
    packs: list[dict] = []
    by_name: dict[str, dict] = {}
    for plugin in catalog.get("assistant_packs", []):
        if not isinstance(plugin, dict) or not isinstance(plugin.get("id"), str):
            continue
        ident = plugin["id"]
        slug = ident.removeprefix("PACK-")
        if not ID_PATTERN.fullmatch(ident):
            continue
        pack = {"id": ident, "pack_name": slug,
                "pack_title": slug.replace("-", " "),
                "cards": [], "templates": [], "minecraft_cards": []}
        packs.append(pack)
        by_name[slug.casefold()] = pack
    standalone_templates = []
    for key, record in sorted(allowed.items()):
        path = record["path"]
        parts = path.split("/")
        kind = record["kind"]
        url = _LOCAL_ASSET_PREFIX + quote(key, safe="/-_.~")
        card = {"id": Path(path).stem, "name": Path(path).stem,
                "format": Path(path).suffix.lstrip(".").lower(), "image_url": url}
        if kind == "pack-card" and len(parts) >= 4:
            pack = by_name.get(parts[1].casefold())
            if pack is not None:
                pack["cards"].append(card)
                if "MINECRAFT" in card["id"].upper() or card["id"].upper().startswith("MC-"):
                    pack["minecraft_cards"].append(card)
        elif kind in ("pack-master", "pack-install-card"):
            stem = Path(path).stem.casefold()
            for slug, pack in by_name.items():
                if stem in (slug, "pack-" + slug):
                    pack.setdefault("thumbnail_url", url)
                    break
        elif kind == "template":
            standalone_templates.append(card)
            for slug, pack in by_name.items():
                if slug in card["id"].casefold():
                    pack["templates"].append(card)
                    break
    return {"schema": "cinterforge.public.catalog.v1", "packs": packs,
            "templates": standalone_templates, "count": len(packs)}


def _safe_catalog_file(builds: Path, key: str) -> Path | None:
    """Only individually catalogued public-preview assets can be downloaded."""
    _, records = _public_build_records(builds)
    record = records.get(key)
    if record is None:
        return None
    root = builds.resolve()
    file = root / record["path"]
    if file.is_symlink() or not file.is_file() or not file.resolve().is_relative_to(root):
        return None
    if file.stat().st_size != record.get("bytes"):
        # Require inventory refresh after edits; avoid serving stale/misclassified data.
        return None
    return file


def _load_manifest() -> dict:
    builds = _builds_root()
    if builds is not None:
        result = _builds_manifest(builds)
    elif MANIFEST_URL:
        url = _https_url(MANIFEST_URL)
        if not url:
            raise ValueError("CINTERFORGE_PUBLIC_MANIFEST_URL must be HTTPS")
        req = Request(url, headers={"Accept": "application/json", "User-Agent": "CinterForgeWebAPI/1"})
        with urlopen(req, timeout=8) as response:
            if response.status != 200:
                raise ValueError("Cloudflare manifest returned HTTP " + str(response.status))
            raw = response.read(MAX_MANIFEST_BYTES + 1)
            if len(raw) > MAX_MANIFEST_BYTES:
                raise ValueError("Cloudflare manifest exceeds maximum size")
        result = json.loads(raw)
    elif CATALOG_FILE.is_file():
        result = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
    else:
        result = {"packs": [], "source": "unconfigured"}
    if not isinstance(result, dict) or not isinstance(result.get("packs"), list):
        raise ValueError("Published catalog must contain a packs array")
    return result


def _published_url(value: object) -> str:
    """Allow direct public CDN URLs or catalog-approved local preview URLs.

    Only main() explicitly enables local Builds; hosted requests never expose
    local paths. A local asset still requires a matching public catalog entry
    when the browser requests its bytes.
    """
    remote = _https_url(value, allowed_base=ASSET_BASE_URL)
    if remote:
        return remote
    if _builds_root() is None or not isinstance(value, str):
        return ""
    if not value.startswith(_LOCAL_ASSET_PREFIX):
        return ""
    key = unquote(value[len(_LOCAL_ASSET_PREFIX):])
    if quote(key, safe="/-_.~") != value[len(_LOCAL_ASSET_PREFIX):]:
        return ""
    try:
        if _safe_catalog_file(_builds_root(), key) is not None:
            return value
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return ""


def _public_pack(raw: dict, index: int) -> dict:
    pack = {key: raw[key] for key in PUBLIC_PACK_FIELDS if key in raw and isinstance(raw[key], (str, int, float, bool, list))}
    ident = str(raw.get("id") or raw.get("steam_app_id") or raw.get("pack_name") or index)
    pack["id"] = ident if ID_PATTERN.fullmatch(ident) else str(index)
    pack["pack_title"] = str(raw.get("pack_title") or raw.get("Title") or raw.get("pack_name") or pack["id"])
    for field in PUBLIC_ASSET_FIELDS:
        url = _published_url(raw.get(field))
        if url:
            pack[field] = url
    # Only externally published card/template URLs, never filesystem paths.
    for field in ("cards", "templates", "minecraft_cards"):
        items = raw.get(field)
        if isinstance(items, list):
            pack[field] = [_public_item(item, i) for i, item in enumerate(items[:2000]) if isinstance(item, dict)]
    pack["payload_installed"] = False
    pack["requires_desktop"] = True
    return pack


def _public_item(raw: dict, index: int) -> dict:
    item = {key: raw[key] for key in ("id", "uci", "name", "title", "description", "type", "format", "category")
            if isinstance(raw.get(key), str)}
    item.setdefault("id", str(index))
    for field in PUBLIC_ASSET_FIELDS:
        url = _published_url(raw.get(field))
        if url:
            item[field] = url
    return item


def _catalog() -> dict:
    source = _load_manifest()
    packs = [_public_pack(p, i) for i, p in enumerate(source["packs"]) if isinstance(p, dict)]
    return {"ok": True, "schema": "cinterforge.public.catalog.v1", "count": len(packs),
            "source": "builds" if _builds_root() is not None else ("cloudflare" if MANIFEST_URL else "bundled_metadata"),
            "packs": packs,
            "templates": [_public_item(item, i) for i, item in enumerate(source.get("templates", [])) if isinstance(item, dict)]}


def _application_url() -> str:
    """Resolve one application root, never a guessed Cloudflare bucket path.

    The Registry returns the site at its canonical Builds-relative path.
    Hugo and frontend resource URLs resolve under that same website prefix.
    """
    if _builds_root() is not None:
        return "/websites/dev/index.html"
    configured = _https_url(APPLICATION_URL)
    if configured:
        return configured
    base = _https_url(ASSET_BASE_URL)
    if base:
        return base.rstrip("/") + "/websites/dev/index.html"
    return ""



def _web_initialization_config() -> dict:
    """Read the authored app-mode document, locally or from the published site.

    The portable runtime is a single staged Python file, so its hosted copy
    must not depend on a second backend install or a source checkout.
    """
    config = {
        "app_mode": "Web", "default_workspace": "Collection",
        "workspace_buttons": True, "status_bar": True,
        "help_button": False, "cinter_button": True,
    }
    if _LOCAL_SITE is not None:
        candidate = _LOCAL_SITE / "Code/Workspaces/app_mode.json"
        try:
            if candidate.is_file():
                authored = json.loads(candidate.read_text(encoding="utf-8"))
            else:
                authored = {}
        except (OSError, ValueError, UnicodeError):
            authored = {}
    else:
        authored = {}
        # The authoring contract is the Hugo static source. The hosted runtime
        # can read its published copy without distributing Python source files.
        published_root = _https_url(APPLICATION_URL)
        if published_root:
            from urllib.parse import urljoin
            address = urljoin(published_root, "Code/Workspaces/app_mode.json")
            try:
                with urlopen(Request(address, headers={"Accept": "application/json"}), timeout=3) as response:
                    raw = response.read(65537)
                if len(raw) <= 65536:
                    authored = json.loads(raw)
            except (OSError, ValueError, HTTPError, URLError, UnicodeError):
                pass
    if isinstance(authored, dict):
        for key in ("workspace_buttons", "status_bar", "help_button", "cinter_button", "helper_overlay"):
            if key in authored and isinstance(authored[key], (bool, dict)):
                config[key] = authored[key]
    # The website always starts through the existing splash -> Collection path.
    # Native Desktop/Photoshop/Mobile initialization is unchanged.
    return config


def _web_initialization() -> dict:
    """Match the existing initializeServer/app_mode.json response contract.

    Identity and installed-content fields are deliberately inert on the web;
    only published catalog records may appear as templates.
    """
    config = _web_initialization_config()
    templates = []
    try:
        catalog = _catalog()
        for item in catalog.get("templates", []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("id") or "")
            if not name:
                continue
            uri = next((item[key] for key in PUBLIC_ASSET_FIELDS if isinstance(item.get(key), str)), "")
            templates.append({
                "id": str(item.get("id") or name), "name": name,
                "title": str(item.get("title") or name),
                "uci": item.get("uci"),
                "source_image_uri": uri, "template_card_uri": uri,
                "pluginType": item.get("pluginType"), "cardType": item.get("cardType"),
                "kind": item.get("kind"), "workspaceRoles": item.get("workspaceRoles"),
                "aliases": item.get("aliases"),
            })
    except (OSError, ValueError, HTTPError, URLError, json.JSONDecodeError):
        # A temporarily unavailable asset catalog must not prevent the shell
        # from loading; the existing registry preflight reports that failure.
        pass
    config.update({
        "build_mode": "Debug" if _builds_root() is not None else "Release",
        "machine_name": "CinterForge Web",
        "steam_user": "", "steam_display_name": "", "steam_name": "",
        "steam_id_64": 0, "steam_id": 0, "steam_id_hashed": "",
        "platform": "Web", "current_number": 0, "next_number": 0,
        "next_control_card_uci": "", "last_loaded_card": "",
        "last_control_card": "", "templates": templates,
    })
    return config

def _download_required(operation: str) -> dict:
    return {"ok": False, "requires_desktop": True, "code": "requires_desktop",
            "operation": operation, "message": "Download CinterForge to use this feature.",
            "download_url": _https_url(DOWNLOAD_URL)}


def dispatch(path: str, method: str = "GET", query: dict | None = None, body: bytes = b""):
    """Pure request dispatcher returning (HTTP status, headers, bytes)."""
    query = query or {}
    path = "/" + path.strip("/")
    if method not in ("GET", "HEAD", "POST"):
        return _json_response(405, {"ok": False, "error": "Method not allowed"})
    if path in ("/api/application", "/cinterforge", "/cinterforge/index.html") and method in ("GET", "HEAD"):
        target = _application_url()
        if not target:
            return _json_response(503, {"ok": False, "error": "CinterForge application URL not configured"})
        return 302, [("Location", target), ("Cache-Control", "no-store")], b""
    if path == "/api/initialize" and method in ("GET", "HEAD"):
        return _json_response(200, _web_initialization())
    if path in ("/api/health", "/api/capabilities") and method in ("GET", "HEAD"):
        return _json_response(200, {"ok": True, "mode": "web", "workspaces": ["Collection", "Cinter", "Forge"],
                                    "capabilities": {"browseRemoteCards": True, "inspectCards": True,
                                    "previewTemplates": True, "installPacks": False,
                                    "generateAI": False, "generateMinecraftWorld": False,
                                    "startServer": False, "saveLocally": False},
                                    "download_url": _https_url(DOWNLOAD_URL)})
    if path in ("/api/packs", "/api/cards", "/api/templates", "/api/minecraft", "/api/gallery") and method in ("GET", "HEAD") or (path.startswith("/api/packs/") and method in ("GET", "HEAD")):
        try:
            catalog = _catalog()
        except (OSError, ValueError, HTTPError, URLError, json.JSONDecodeError) as error:
            return _json_response(503, {"ok": False, "error": "Public catalog unavailable", "detail": str(error)[:200]})
        packs = catalog["packs"]
        if path == "/api/packs":
            return _json_response(200, catalog)
        if path.startswith("/api/packs/"):
            ident = path.split("/", 3)[-1]
            found = next((pack for pack in packs if pack["id"] == ident), None)
            return _json_response(200 if found else 404, {"ok": bool(found), "pack": found} if found else {"ok": False, "error": "Unknown pack"})
        if path == "/api/gallery":
            return _json_response(200, {"ok": True, "folders": [], "items": packs, "scope": "packs"})
        kind = {"/api/cards": "cards", "/api/templates": "templates", "/api/minecraft": "minecraft_cards"}[path]
        items = [item for pack in packs for item in pack.get(kind, [])]
        if kind == "templates":
            items.extend(catalog.get("templates", []))
            # A template may be both a globally browsable template and attached
            # to an Assistant pack. Return one viewer entry for that asset.
            unique = {}
            for item in items:
                asset = next((item[key] for key in PUBLIC_ASSET_FIELDS if key in item), "")
                unique.setdefault(asset or item.get("id"), item)
            items = list(unique.values())
        return _json_response(200, {"ok": True, "count": len(items), "items": items, "source": catalog["source"]})
    if path.startswith("/api/assets/") and method in ("GET", "HEAD"):
        # Asset ids resolve ONLY against the approved public manifest.
        ident = path[len("/api/assets/"):]
        if not ID_PATTERN.fullmatch(ident):
            return _json_response(400, {"ok": False, "error": "Invalid asset id"})
        try:
            packs = _catalog()["packs"]
        except (OSError, ValueError, HTTPError, URLError, json.JSONDecodeError):
            return _json_response(503, {"ok": False, "error": "Public catalog unavailable"})
        for pack in packs:
            if pack["id"] == ident:
                url = next((pack[f] for f in PUBLIC_ASSET_FIELDS if f in pack), "")
                if url:
                    return 302, [("Location", url), ("Cache-Control", "public, max-age=120")], b""
                break
        return _json_response(404, {"ok": False, "error": "No published asset for id"})
    if path == "/api/cinter" and method == "POST":
        try:
            prompt = str(json.loads(body[:8192]).get("message", "")).strip().lower()
        except (ValueError, UnicodeError, AttributeError):
            return _json_response(400, {"ok": False, "error": "Invalid JSON message"})
        if "minecraft" in prompt or "world" in prompt:
            message = "You can explore published Minecraft cards in Forge. World generation and servers require CinterForge on your computer."
        elif "card" in prompt or "pack" in prompt or "collection" in prompt:
            message = "Collection lets you browse published cards and packs. Download CinterForge to install and create your own."
        elif "forge" in prompt or "template" in prompt:
            message = "Forge previews published cards and templates. Editing and generation require the CinterForge desktop application."
        else:
            message = "This website offers a guided preview of Cinter. Download CinterForge to talk to the full local assistant."
        return _json_response(200, {"ok": True, "mode": "guided_preview", "message": message, "download_url": _https_url(DOWNLOAD_URL)})
    if path in ("/api/command", "/cinter.command") and method == "POST":
        try:
            command = str(json.loads(body[:8192]).get("command", ""))
        except (ValueError, UnicodeError, AttributeError):
            command = ""
        return _json_response(200, _download_required(command))
    return _json_response(404, {"ok": False, "error": "Unknown public API endpoint"})


def _stream_file(environ, start_response, root: Path, relative: str, *, private: bool):
    """Stream a static website or catalog-approved Builds asset over WSGI."""
    method = environ.get("REQUEST_METHOD", "GET").upper()
    if method not in ("GET", "HEAD"):
        status, headers, payload = _json_response(405, {"ok": False, "error": "Method not allowed"})
        return _respond(environ, start_response, status, headers, payload)
    path = root / relative
    try:
        resolved_root = root.resolve(strict=True)
        resolved_path = path.resolve(strict=True)
        if (not resolved_path.is_relative_to(resolved_root) or not resolved_path.is_file()
                or any(part.startswith(".") for part in relative.split("/"))):
            raise FileNotFoundError(relative)
        size = resolved_path.stat().st_size
        mime, _ = mimetypes.guess_type(resolved_path.name)
        headers = [("Content-Type", mime or "application/octet-stream"),
                   ("Content-Length", str(size)), ("X-Content-Type-Options", "nosniff"),
                   ("Cache-Control", "no-store" if private else "public, max-age=60")]
        if private:
            # The catalog already restricts local assets to publishable files;
            # Hugo on another loopback port must be able to load their bytes.
            headers.append(("Access-Control-Allow-Origin", "*"))
        start_response("200 OK", headers)
        if method == "HEAD":
            return [b""]
        from wsgiref.util import FileWrapper
        return FileWrapper(resolved_path.open("rb"), 1024 * 1024)
    except (OSError, ValueError):
        status, headers, payload = _json_response(404, {"ok": False, "error": "File not found"})
        return _respond(environ, start_response, status, headers, payload)


def _respond(environ, start_response, status: int, headers: list, payload: bytes):
    method = environ.get("REQUEST_METHOD", "GET").upper()
    start_response(f"{status} {HTTPStatus(status).phrase}",
                   headers + [("Content-Length", str(len(payload)))])
    return [b"" if method == "HEAD" else payload]


def _requested_route(environ: dict, params: dict[str, list[str]]) -> str:
    """Resolve the same public API under Namecheap's single /api WSGI mount.

    The Registry may expose the script with SCRIPT_NAME=/api and an empty
    PATH_INFO. Local development exposes the same mount via wsgiref. The
    resource form requires no web-server rewrites or additional WSGI apps.
    Legacy route= and /api/packs requests remain supported.
    """
    explicit = params.get("route", [""])[0].strip()
    if explicit:
        return explicit
    resource = params.get("resource", [""])[0].strip().lower()
    simple = frozenset({
        "health", "capabilities", "initialize", "application", "packs", "cards", "templates",
        "minecraft", "gallery", "cinter", "command",
    })
    if resource in simple:
        return "/api/" + resource
    if resource in ("pack", "asset"):
        ident = params.get("id", [""])[0].strip()
        if ID_PATTERN.fullmatch(ident):
            return "/api/" + ("packs" if resource == "pack" else "assets") + "/" + ident
        return "/api/invalid-id"
    path = environ.get("PATH_INFO", "") or "/"
    if path.rstrip("/") == "/api" or path == "/":
        return "/api/health"
    return path


def application(environ, start_response):
    """Registry WSGI entry point, also used by local mini HTTP server."""
    params = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
    route = _requested_route(environ, params)
    method = environ.get("REQUEST_METHOD", "GET").upper()
    try:
        length = min(max(int(environ.get("CONTENT_LENGTH") or "0"), 0), 8192)
    except ValueError:
        length = 0
    data = environ.get("wsgi.input").read(length) if length and environ.get("wsgi.input") else b""
    # Local asset requests are restricted to the preclassified generated catalog.
    builds = _builds_root()
    if builds is not None and route.startswith(_LOCAL_ASSET_PREFIX):
        key = unquote(route[len(_LOCAL_ASSET_PREFIX):])
        try:
            path = _safe_catalog_file(builds, key)
        except (OSError, ValueError, json.JSONDecodeError):
            path = None
        if path is not None:
            return _stream_file(environ, start_response, builds, path.relative_to(builds).as_posix(), private=True)
        return _respond(environ, start_response, *_json_response(404, {"ok": False, "error": "Asset not published in Builds catalog"}))
    if method == "OPTIONS" and route.startswith("/api/"):
        return _respond(environ, start_response, 204, [
            ("Access-Control-Allow-Origin", "*"),
            ("Access-Control-Allow-Methods", "GET, HEAD, POST, OPTIONS"),
            ("Access-Control-Allow-Headers", "Content-Type"),
            ("Access-Control-Max-Age", "600"),
        ], b"")
    status, headers, payload = dispatch(route, method, params, data)
    if route.startswith("/api/"):
        # The API only exposes published metadata and guided, stateless replies.
        # The browser app is hosted on a different origin (the R2 CDN).
        headers.append(("Access-Control-Allow-Origin", "*"))
    return _respond(environ, start_response, status, headers, payload)


def cgi_main():
    """CGI entry point for hosts that invoke scripts rather than WSGI."""
    from io import BytesIO
    status_lines = []
    environ = dict(os.environ)
    environ["wsgi.input"] = BytesIO(sys.stdin.buffer.read(min(int(environ.get("CONTENT_LENGTH") or 0), 8192)))
    response = application(environ, lambda status, headers: status_lines.append((status, headers)))
    status, headers = status_lines[0]
    sys.stdout.write("Status: " + status + "\r\n")
    for key, value in headers:
        sys.stdout.write(key + ": " + value + "\r\n")
    sys.stdout.write("\r\n")
    sys.stdout.flush()
    sys.stdout.buffer.write(b"".join(response))


def _guess_builds_root() -> Path:
    """Derive the sibling Builds path from the checkout or deployed staging tree."""
    source = Path(__file__).resolve()
    # Standalone installed copy: <workspace>/Builds/Server/CinterRuntime.py.
    if source.parent.name == "Server" and source.parent.parent.name == "Builds":
        return source.parent.parent
    # Authored source: always defer to the central IO resolver.
    if source.parent.name == "csRuntime":
        # Direct execution from authored source must be equivalent to importing
        # the package from the embedded app. Resolve through CinterIO either way.
        package_parent = source.parents[2]
        if str(package_parent) not in sys.path:
            sys.path.insert(0, str(package_parent))
        from cinter.io.CinterIO import cinterforgeBuildsRootPath
        return cinterforgeBuildsRootPath()
    raise FileNotFoundError("Specify --builds with the shared sibling Builds directory")


def _local_application(environ, start_response):
    """Serve the *staged* website and API from the same local HTTP origin."""
    path = environ.get("PATH_INFO", "/")
    if path in ("/Code/Workspaces/app_mode.json", "/websites/dev/Code/Workspaces/app_mode.json"):
        # Existing native initialization URL, served by the portable runtime
        # when previewing Hugo without the desktop dispatcher.
        mapped = dict(environ, PATH_INFO="/api/initialize")
        return application(mapped, start_response)
    if path == "/api" or path.startswith(("/api/", "/_builds-assets/")) or path == "/CinterRuntime.py":
        return application(environ, start_response)
    # The CDN URL is /websites/dev/... while the local site root is already
    # Builds/websites/dev. Support that canonical prefix and the legacy local
    # root paths used by the desktop on port 20380.
    if path in ("", "/"):
        return _respond(environ, start_response, 302,
                        [("Location", "/websites/dev/index.html"), ("Cache-Control", "no-store")], b"")
    prefix = "/websites/dev/"
    if path.startswith(prefix):
        path = "/" + path[len(prefix):]
    elif path in ("/websites/dev", "/websites/dev/"):
        path = "/index.html"
    # Static URL paths are constrained to the staged site's document root.
    relative = unquote(path).lstrip("/")
    if not relative or path.endswith("/"):
        relative = (relative.rstrip("/") + "/index.html").lstrip("/")
    if ".." in relative.split("/") or "\\" in relative:
        return _respond(environ, start_response, *_json_response(404, {"ok": False, "error": "File not found"}))
    # Hugo clean URLs can omit a trailing slash; treat a real directory as an
    # index page without introducing a redirect to another server.
    if (_LOCAL_SITE / relative).is_dir():
        relative = relative.rstrip("/") + "/index.html"
    return _stream_file(environ, start_response, _LOCAL_SITE, relative, private=False)


def main(argv: list[str] | None = None) -> int:
    """Launch a mini HTTP server; the Registry host calls application(), not main()."""
    global _LOCAL_BUILDS, _LOCAL_SITE
    parser = argparse.ArgumentParser(description="Test CinterForge's real website API against local Builds")
    parser.add_argument("--builds", type=Path, help="Shared Builds directory (defaults to sibling Builds)")
    parser.add_argument("--site-root", type=Path, help="Staged website root (default Builds/websites/dev)")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address, default loopback only")
    parser.add_argument("--port", type=int, default=20380)
    args = parser.parse_args(argv)
    _LOCAL_BUILDS = (args.builds or _guess_builds_root()).expanduser().resolve()
    _LOCAL_SITE = (args.site_root or (_LOCAL_BUILDS / "websites/dev")).expanduser().resolve()
    if not (_LOCAL_BUILDS / _BUILDS_CATALOG).is_file():
        parser.error(f"Builds catalog missing: {_LOCAL_BUILDS / _BUILDS_CATALOG}; run existing Builds inventory first")
    if not _LOCAL_SITE.is_dir():
        parser.error(f"Staged website missing: {_LOCAL_SITE}")
    from wsgiref.simple_server import make_server
    with make_server(args.host, args.port, _local_application) as server:
        print(f"[CinterRuntime] staged website: {_LOCAL_SITE}", flush=True)
        print(f"[CinterRuntime] catalog: {_LOCAL_BUILDS / _BUILDS_CATALOG}", flush=True)
        print(f"[CinterRuntime] browser: http://{args.host}:{server.server_port}/", flush=True)
        print("[CinterRuntime] WSGI entry point for Registry: application", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\n[CinterRuntime] stopped", flush=True)
    return 0

# ---- Desktop IO and runtime storage helpers (formerly CinterFileIO.py) ----

import os    
import gc
import time, shutil,urllib
import mimetypes
import platform
import re

import json
import email.utils
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs

#pip install openpyxl 
import csv

# Desktop-only functionality is loaded on demand; serving a website must not
# import imaging, Steam, CUDA, spreadsheet or application runtime dependencies.
def UCI(*args, **kwargs):
    from cinter.io.CinterUCI import UCI as implementation
    return implementation(*args, **kwargs)

def writeEXIF(*args, **kwargs):
    from cinter.io.CinterUCI import writeEXIF as implementation
    return implementation(*args, **kwargs)

def get_current_steam_id(*args, **kwargs):
    from cinter.io.CinterSteam import get_current_steam_id as implementation
    return implementation(*args, **kwargs)

def print_log(message):
    try:
        from cinter.io.CinterLog import print_log as implementation
    except ImportError:
        print(message)
    else:
        implementation(message)

def save_cinter(*args, **kwargs):
    from cinter.io.CinterSession import save_cinter as implementation
    return implementation(*args, **kwargs)

def psd_to_json(*args, **kwargs):
    from cinter.imaging.cinter_psd import psd_to_json as implementation
    return implementation(*args, **kwargs)

global ps_plugin_path
ps_plugin_path = ""

_CINTERFORGE_STORAGE_LOGGED_MESSAGES = set()

_CINTERFORGE_TEMPLATE_TOKEN_TYPE_CODES = (
  ("EXPC", "EXPC"),
  ("AICTRL", "CRTL"),
  ("WRKS", "WRKS"),
  ("CONV", "CONV"),
  ("MAKR", "MAKR"),
)

_CINTERFORGE_TEMPLATE_PREFIX_TYPE_CODES = (
  (("SOURCE-TIMESTAMP", "SOURCE-IMAGE", "IMPORT-"), "SRCI"),
  (("UCREG-SCRY", "SCRY-", "SCRY_", "UCREG-PTCG", "PTCG-", "PTCG_", "UCREG-YGDB", "YGDB-", "YGDB_"), "VLTI"),
  (("WORKSHOP-",), "WRKS"),
  (("AICTRL-",), "CRTL"),
  (("CRAFTMASTER-SKIN",), "SKIN"),
  (("CRAFTMASTER-",), "CRFT"),
)

_CINTERFORGE_CATEGORY_TYPE_CODES = {
  "SRC3": frozenset({"source-3d", "src3", "3d", "model", "models", "mesh", "meshes"}),
  "SRCA": frozenset({"source-audio", "srca", "audio", "sound", "sounds"}),
  "SRCI": frozenset({"source-image", "srci", "image", "images", "picture", "pictures", "photo", "photos", "import", "scan", "scans"}),
  "SRCT": frozenset({"source-text", "srct", "text", "txt", "json", "html", "csv", "markdown", "md"}),
  "SRCV": frozenset({"source-video", "srcv", "video", "videos", "movie", "movies"}),
  "SRCF": frozenset({"source-file", "srcf", "file", "files", "document", "documents", "binary", "unknown-binary", "source", "sources"}),
  "PLGN": frozenset({"plugin", "template", "plgn"}),
  "VLTI": frozenset({
    "scry", "scryfall", "magic", "wizcst", "scryfall-card", "scryfall-cards",
    "ygdb", "yugioh", "yu-gi-oh", "konami", "yugioh-card", "yugioh-cards",
    "ptcg", "pokemon", "pokemon-tcg", "pokemon-card", "pokemon-cards",
    "vault-item", "vault", "vlti",
  }),
  "CRTL": frozenset({"control", "ai", "aictrl", "aictrl-full", "ctrl", "crtl"}),
  "CONV": frozenset({"conversation", "conv"}),
  "MAKR": frozenset({"maker", "makr"}),
  "SKIN": frozenset({"craftmaster-skin", "craftmaster-player", "skin", "player", "skins", "skin-card", "skin-cards"}),
  "CRFT": frozenset({"craftmaster", "craft-master", "craftmaster-world", "map", "world", "crft"}),
  "GAME": frozenset({"game", "game-card"}),
  "UNIV": frozenset({"universe", "univ"}),
  "EXPC": frozenset({"experience", "expc"}),
  "WRKS": frozenset({"workshop", "workshops", "steam-workshop", "steam-workshops", "wrks"}),
}

_CINTERFORGE_GENERIC_REGISTRY_CATEGORIES = frozenset({
  "ucreg", "uc-reg", "registry", "registry-card", "registry-cards", "universal-card-registry"
})

_CINTERFORGE_SOURCE_CARD_TYPES = {
  "SRC3": {"family": "3d", "category": "source-3d"},
  "SRCA": {"family": "audio", "category": "source-audio"},
  "SRCI": {"family": "image", "category": "source-image"},
  "SRCT": {"family": "text", "category": "source-text"},
  "SRCV": {"family": "video", "category": "source-video"},
  "SRCF": {"family": "file", "category": "source-file"},
}

_CINTERFORGE_SOURCE_EXTENSIONS = {
  "SRC3": frozenset({"usdz", "usd", "usda", "usdc", "glb", "gltf", "obj", "fbx", "dae", "stl"}),
  "SRCA": frozenset({"wav", "mp3", "m4a", "aac", "ogg", "flac", "aiff", "aif"}),
  "SRCI": frozenset({"png", "jpg", "jpeg", "gif", "webp", "bmp", "tif", "tiff", "heic", "heif"}),
  "SRCT": frozenset({"txt", "json", "html", "htm", "css", "js", "csv", "md", "xml", "yaml", "yml", "ini", "log"}),
  "SRCV": frozenset({"mp4", "mov", "webm", "m4v", "avi", "mkv"}),
}

def cinterforge_log_once(message):
    """Storage-path diagnostics are opt-in.

    These helpers run from hot paths; even once-per-module logging is too noisy
    when the embedded server reloads/imports modules.  Set
    CINTERFORGE_STORAGE_DEBUG=1 when debugging path resolution.
    """
    try:
        if os.environ.get("CINTERFORGE_STORAGE_DEBUG", "").lower() not in ("1", "true", "yes", "on"):
            return
        text = str(message or "")
        if not text or text in _CINTERFORGE_STORAGE_LOGGED_MESSAGES:
            return
        _CINTERFORGE_STORAGE_LOGGED_MESSAGES.add(text)
        print_log(text)
    except Exception:
        pass
#Default data location - external hard drive
my_data_folder =  os.path.expanduser("~/CIIData/")

# External Drive
my_registry_folder = my_data_folder + "Registry"


import subprocess
import sys

def run_nvidia_smi_hidden():
    if sys.platform.startswith("win"):
        CREATE_NO_WINDOW = 0x08000000

        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE

        return subprocess.run(
            ["nvidia-smi"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            startupinfo=si,
            creationflags=CREATE_NO_WINDOW,
        )
    elif not sys.platform == 'darwin':
        return subprocess.run(
            ["nvidia-smi"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    return None
def has_nvidia_gpu():
    if shutil.which("nvidia-smi"):  # Checks if nvidia-smi executable is in PATH
        try:
            # Run nvidia-smi and check for successful execution
            result = run_nvidia_smi_hidden()
            if result == None:
               return False
            return result.returncode == 0 and "NVIDIA" in result.stdout
        except Exception:
            return False
    return False


def has_amd_ryzen_cpu():
  """Return True when local CPU/GPU diagnostics identify an AMD Ryzen platform.

  This is a generic hardware capability helper used by model selection.  It
  does not encode Pack, DLC, or plugin names; callers decide what Ryzen means
  for their own model runtimes.
  """
  try:
    env = (os.environ.get("PROCESSOR_IDENTIFIER", "") + " " + os.environ.get("PROCESSOR_ARCHITECTURE", "")).lower()
    if "ryzen" in env or ("amd" in env and "ryzen" in env):
      return True
  except Exception:
    pass
  try:
    if sys.platform.startswith("win"):
      out = subprocess.check_output(["wmic", "cpu", "get", "name"], stderr=subprocess.DEVNULL, timeout=2)
      return "ryzen" in out.decode(errors="ignore").lower()
  except Exception:
    pass
  try:
    if sys.platform == "darwin":
      out = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], stderr=subprocess.DEVNULL, timeout=2)
      return "ryzen" in out.decode(errors="ignore").lower()
  except Exception:
    pass
  try:
    out = subprocess.check_output(["lscpu"], stderr=subprocess.DEVNULL, timeout=2)
    return "ryzen" in out.decode(errors="ignore").lower()
  except Exception:
    return False

def try_import(name):
  try:
      __import__(name)
      # print(name, "OK")
      return True
  except Exception as e:
      # print(name, "FAILED:", e)
      return False


  # return False

def combine_tabs_to_single_csv(excel_filename, csv_filename, stop_sheet_name="WIP"):
    """
    Combines rows from all tabs of an Excel file into a single CSV file.
    Stops processing when a tab with the name 'WIP' is encountered.

    Args:
        excel_filename (str): The path to the input Excel file.
        csv_filename (str): The path for the output CSV file.
        stop_sheet_name (str): The name of the tab to stop at.
    """
    try:
        # Load the workbook
        from openpyxl import load_workbook
        wb = load_workbook(excel_filename, read_only=True) # read_only=True for memory efficiency

        # Open the CSV file in write mode
        with open(csv_filename, mode='w', newline='', encoding='utf-8') as csvfile:
            csv_writer = csv.writer(csvfile)

            # Iterate through all worksheets
            for sheet in wb.worksheets:
                if sheet.title == stop_sheet_name:
                    print_log(f"\n--- Stopping processing. Reached tab: {stop_sheet_name} ---")
                    break  # Exit the loop if the "WIP" tab is found

                print_log(f"Processing tab: {sheet.title}")

                # Iterate through all rows in the current worksheet
                for row in sheet.iter_rows(values_only=True):
                    # Write the row (which is a tuple of values) to the CSV file
                    csv_writer.writerow(row)

        print_log(f"\nSuccessfully combined data into '{csv_filename}'")

    except FileNotFoundError:
        print_log(f"Error: The file '{excel_filename}' was not found.")
    except Exception as e:
        print_log(f"An error occurred: {e}")

# # Example usage:
# # Ensure you have an Excel file named 'your_excel_file.xlsx'
# # The output CSV file will be named 'combined_data.csv'
# excel_file = 'your_excel_file.xlsx' 
# csv_file = 'combined_data.csv'
# combine_tabs_to_single_csv(excel_file, csv_file)

#For any HTML request, see if there are ekyqwords that need to be replaced
def loadHTMLTemplate(cinter):
  html = "<HTML>Oops!</HTML>"
  with open(cinter.commandString, 'r') as file:
    html = str(file.read())
  # print_log(cinter.commandString)
  # Settings.responseText)
  html = html.replace(cinter.defaultPrompt,cinter.prompt)
  html = html.replace(cinter.defaultResponse,cinter.responseText)
  # print_log(html)
  newURL = 'http://localhost:20380/' + cinter.audioPath
  html = html.replace('http://localhost:20380/audio/welcome.mp3',newURL)

  return html

def handleUCIImageRequestDemo(cinter):
  print_log("handleUCIImageRequestDemo")
  import urllib
  offset = len("d?")
  params = urllib.parse.unquote(cinter.commandString[offset:])
  param_array = params.split(".")
  jpg_file_name = param_array[0] + ".jpg"
  uci = UCI(jpg_file_name)
  jpeg_path = os.path.join(os.path.expanduser("~/CIIData/RawImages"),uci.publisher,"Full",str(uci.year),jpg_file_name)
  print_log(f"UCI Image: {jpeg_path}")
  if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", content_type)
    cinter.httpRequest.end_headers()
    
    in_file = open(jpeg_path, "rb") # opening for [r]eading as [b]inary
    data = in_file.read() 
    in_file.close()
    cinter.httpRequest.wfile.write(bytes(data))

#Load the language model command
def initializePhotoshopPlugin(cinter):
  global ps_plugin_path
  print_log("initializePhotoshopPlugin")
  import urllib
  offset = len("ps_plugin?")
  ps_plugin_path = urllib.parse.unquote(cinter.commandString[offset:])
  if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "text/plain")
    cinter.httpRequest.end_headers()
    data = bytes("Success", 'utf-8')
    cinter.httpRequest.wfile.write(bytes(ps_plugin_path,'utf-8'))
  return ps_plugin_path
  

def handleAIStepRequest(cinter):
  # print_log("handleAIStepRequest")
  import urllib
  import base64, time
  offset = len("aistep?")

  passed_value = urllib.parse.unquote(cinter.commandString[offset:]).split("&", 1)[0]
  passed_value = passed_value.strip()

  # Accept all caller forms:
  #   /aistep?0002
  #   /aistep?step_0002
  #   /aistep?step_0002.jpg
  #   /aistep?current_image
  #   /aistep?current_image.jpg
  #   /aistep?current_image_depth_uint16.png
  #   /aistep?current_image_depth_preview.jpg
  content_type = "image/jpeg"
  if passed_value in ("current_image_depth_uint16", "current_image_depth_uint16.png"):
    jpg_file_name = "current_image_depth_uint16.png"
    content_type = "image/png"
  elif passed_value in ("current_image_depth_preview", "current_image_depth_preview.jpg"):
    jpg_file_name = "current_image_depth_preview.jpg"
  elif passed_value in ("current_image.png",):
    jpg_file_name = "current_image.png"
    content_type = "image/png"
  elif passed_value in ("current_image", "current_image.jpg"):
    # Rembg publishes current_image.png with alpha. Prefer the PNG for the
    # extensionless current_image endpoint, but keep current_image.jpg working
    # for normal generation and flattened previews.
    png_candidate = os.path.join(cinterforgeProgressImagesPath(), "current_image.png")
    if passed_value == "current_image" and os.path.isfile(png_candidate):
      jpg_file_name = "current_image.png"
      content_type = "image/png"
    else:
      jpg_file_name = "current_image.jpg"
  else:
    step_value = passed_value
    if step_value.endswith(".png"):
      content_type = "image/png"
      step_value = step_value[:-4]
    elif step_value.endswith(".jpg"):
      step_value = step_value[:-4]
    if step_value.startswith("step_"):
      jpg_file_name = step_value + (".png" if content_type == "image/png" else ".jpg")
    else:
      jpg_file_name = "step_" + step_value + (".png" if content_type == "image/png" else ".jpg")

  jpeg_path = os.path.join(cinterforgeProgressImagesPath(), jpg_file_name)

  data = None
  try:
    in_file = open(jpeg_path, "rb")
    data = in_file.read()
    in_file.close()
  except Exception:
    print_log("progress waiting on: " + jpeg_path)

  if data != None:
    print_log("jpeg_loaded: " + jpeg_path)
    if hasattr(cinter, "bridge"):
        cinter.bridge.update({
            "ok": True,
            "mime": content_type,
            "b64": base64.b64encode(data).decode("ascii")
        })
    if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
      cinter.httpRequest.send_response(200)
      cinter.httpRequest.send_header("Content-type", content_type)
      cinter.httpRequest.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
      cinter.httpRequest.send_header("Pragma", "no-cache")
      try:
        cinter.httpRequest.send_header("Last-Modified", email.utils.formatdate(os.path.getmtime(jpeg_path), usegmt=True))
      except Exception:
        pass
      cinter.httpRequest.end_headers()
      cinter.httpRequest.wfile.write(bytes(data))
      # Native Identifire normalization uses the existing Progress image endpoint
      # as a one-shot disk handoff.  Once JS has the bytes, remove that transient
      # file so long Automation runs cannot accumulate thousands of corrected scans.
      if jpg_file_name.startswith("step_identifire_normalized_"):
        try:
          os.remove(jpeg_path)
          print_log("identifire normalized cache consumed: " + jpeg_path)
        except FileNotFoundError:
          pass
        except Exception as exc:
          print_log("identifire normalized cache cleanup failed: " + jpeg_path + " error=" + repr(exc))
  else:
    print_log("jpeg_not_loaded: " + jpeg_path)
    if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
      cinter.httpRequest.send_response(200)
      cinter.httpRequest.send_header("Content-type", "text/plain")
      cinter.httpRequest.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
      cinter.httpRequest.send_header("Pragma", "no-cache")
      cinter.httpRequest.end_headers()
      data = bytes(cinter.commandString, 'utf-8')
      cinter.httpRequest.wfile.write(data)
    if hasattr(cinter, "bridge"):
        cinter.bridge.update({"ok": True, "mime": "text/plain", "text": "missing"})

  return jpeg_path


def handleDLProgressRequest(cinter):
  print_log("handleDLProgressRequest")
  import urllib
  dl_progress_path = os.path.join(cinterforgeProgressImagesPath(),"dl_progress.txt")
  path2 = os.path.join(cinterforgeProgressImagesPath(),"dl_progress_semaphore.txt")
  # count = 0
  
  data = bytes("0/0\n", 'utf-8')

  try:
    in_file = open(dl_progress_path, "rb")
    data = in_file.read() 
    in_file.close()
  except Exception:
    time.sleep(0.1)
    print_log(f"loading progress failed: {dl_progress_path}")

  print_log(f"handleDLProgressRequest {data}")
  if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "text/plain")
    cinter.httpRequest.end_headers()
    cinter.httpRequest.wfile.write(data)
  if hasattr(cinter, "bridge"):
        cinter.bridge.update({
            "ok": True,
            "mime": "text/plain",
            "text": data.decode("utf-8", errors="replace")
        })
  return data

def _gather_folder_summary(path, extensions):
  try:
    stats = os.stat(path)

    item_count = 0
    newest_time = stats.st_mtime

    for root, dirs, files in os.walk(path):
      for entry in files:
        base, ext = os.path.splitext(entry)
        ext = ext.lower()
        if ext not in extensions:
          continue
        if base.endswith("_original"):
          continue
        item_count += 1
        try:
          file_time = os.stat(os.path.join(root, entry)).st_mtime
          if file_time > newest_time:
            newest_time = file_time
        except Exception:
          pass

    return {
      "name": os.path.basename(path),
      "itemCount": item_count,
      "created": datetime.fromtimestamp(newest_time, timezone.utc).isoformat()
    }
  except FileNotFoundError:
    return None

def _within_directory(path, root):
  path_obj = Path(path).resolve()
  root_obj = Path(root).resolve()
  try:
    path_obj.relative_to(root_obj)
    return True
  except ValueError:
    return False

def handleGalleryRequest(cinter):
  """Browse physical card storage using exact, caller-supplied UCI filters.

  Product/UI taxonomy is owned by CinterSteam. This storage endpoint knows only
  physical roots and strict UCI fields: type code and source family. A source
  family is read structurally from the parsed UCI: publisher for source-registry
  cards, identifier for generated cards. No labels, aliases, or filename-token
  searches are accepted here.
  """
  import urllib

  query = ""
  if "gallery?" in cinter.commandString:
    query = urllib.parse.unquote(cinter.commandString.split("gallery?", 1)[1])
  params = parse_qs(query, keep_blank_values=True)

  scope = str(params.get("scope", ["cards"])[0] or "cards").strip().lower()
  parent = params.get("parent", [""])[0] or ""
  folder = params.get("folder", [""])[0] or ""
  empty = str(params.get("empty", ["0"])[0] or "0").strip().lower() in ("1", "true", "yes")
  try:
    limit = max(0, int(params.get("limit", ["0"])[0] or "0"))
  except ValueError:
    limit = 0

  def _parse_exact_csv(name, width):
    values = set()
    raw = params.get(name, [""])[0] or ""
    for token in str(raw).split(","):
      value = token.strip().upper()
      if not value:
        continue
      if len(value) != width or not value.isalnum():
        raise ValueError(f"invalid {name} value: {value!r}")
      values.add(value)
    return values

  response = {
    "scope": scope,
    "basePath": "",
    "folder": folder,
    "folders": [],
    "items": [],
    "parent": parent
  }

  def _send_json_response(status=200):
    payload = json.dumps(response)
    if hasattr(cinter, "httpRequest") and cinter.httpRequest is not None:
      cinter.httpRequest.send_response(status)
      cinter.httpRequest.send_header("Content-type", "application/json")
      cinter.httpRequest.end_headers()
      cinter.httpRequest.wfile.write(payload.encode("utf-8"))
    else:
      if not hasattr(cinter, "bridge") or cinter.bridge is None:
        cinter.bridge = {}
      cinter.bridge.update({"ok": status < 400, "mime": "application/json", "text": payload})
    return payload

  try:
    type_filter = _parse_exact_csv("types", 4)
    family_filter = _parse_exact_csv("families", 6)
  except ValueError as exc:
    response["error"] = str(exc)
    return _send_json_response(400)

  physical_roots = {
    "cards": cinterforgeCardsPath,
    "templates": cinterforgeTemplatesPath,
    "vault": cinterforgeVaultPath,
    "scans": cinterforgeScansPath,
  }
  root_factory = physical_roots.get(scope)
  if root_factory is None:
    response["error"] = "invalid_scope"
    return _send_json_response(400)

  base_path = os.path.realpath(root_factory())
  response["basePath"] = base_path
  if empty or not os.path.isdir(base_path):
    return _send_json_response(200)

  target_path = base_path
  if folder:
    resolved = os.path.realpath(os.path.join(base_path, folder))
    if not _within_directory(resolved, base_path) or not os.path.isdir(resolved):
      response["error"] = "invalid_folder"
      return _send_json_response(400)
    target_path = resolved

  extensions = {".jpg", ".jpeg"}

  def _relative(path):
    rel = os.path.relpath(path, base_path).replace("\\", "/")
    return "" if rel == "." else rel

  def _parse_card(name):
    stem, ext = os.path.splitext(name)
    if ext.lower() not in extensions or stem.endswith("_original"):
      return None
    try:
      return cinterforge_parse_v1_card_uci(stem)
    except Exception as exc:
      print_log(f"[CinterForgeCardStorage][FATAL] invalid gallery card UCI: {name} error={exc}")
      return None

  def _matches(parsed):
    if parsed is None:
      return False
    if type_filter and str(parsed.get("type_code") or "").upper() not in type_filter:
      return False
    if family_filter:
      family = (parsed.get("publisher") if parsed.get("is_source_registry") else parsed.get("identifier")) or ""
      if str(family).upper() not in family_filter:
        return False
    return True

  folders_by_path = {}
  items = []
  try:
    for current_root, dirnames, filenames in os.walk(target_path):
      dirnames.sort(reverse=True)
      matching_here = 0
      newest_here = 0.0
      rel_root = _relative(current_root)
      for name in sorted(filenames, reverse=True):
        parsed = _parse_card(name)
        if not _matches(parsed):
          continue
        full = os.path.join(current_root, name)
        try:
          st = os.stat(full)
        except OSError as exc:
          print_log(f"[CinterForgeCardStorage][FATAL] gallery stat failed: {full} error={exc}")
          continue
        matching_here += 1
        newest_here = max(newest_here, st.st_mtime)
        items.append({
          "folder": rel_root,
          "name": name,
          "ext": os.path.splitext(name)[1].lower(),
          "size": st.st_size,
          "created": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
          "uci": parsed.get("uci", ""),
          "publisher": parsed.get("publisher", ""),
          "typeCode": parsed.get("type_code", ""),
          "sourceFamily": (parsed.get("publisher") if parsed.get("is_source_registry") else parsed.get("identifier")) or ""
        })
      if matching_here:
        folders_by_path[rel_root] = {
          "name": os.path.basename(current_root),
          "path": rel_root,
          "parent": _relative(os.path.dirname(current_root)) if current_root != base_path else "",
          "leaf": os.path.basename(current_root),
          "displayName": os.path.basename(current_root),
          "itemCount": matching_here,
          "created": datetime.fromtimestamp(newest_here, timezone.utc).isoformat() if newest_here else ""
        }
  except Exception as exc:
    response["error"] = str(exc)
    return _send_json_response(500)

  # Expose immediate child folders of the requested target, with recursive
  # matching counts. This preserves the browser's existing folder contract.
  folder_summaries = []
  for child_name in sorted(os.listdir(target_path), reverse=True):
    child_path = os.path.join(target_path, child_name)
    if not os.path.isdir(child_path):
      continue
    child_rel = _relative(child_path)
    descendants = [v for k, v in folders_by_path.items() if k == child_rel or k.startswith(child_rel + "/")]
    count = sum(int(v.get("itemCount", 0) or 0) for v in descendants)
    if count <= 0:
      continue
    newest = max((v.get("created", "") for v in descendants), default="")
    folder_summaries.append({
      "name": child_name,
      "path": child_rel,
      "parent": _relative(target_path),
      "leaf": child_name,
      "displayName": child_name,
      "itemCount": count,
      "created": newest
    })

  items.sort(key=lambda item: item.get("created", ""), reverse=True)
  if limit > 0:
    folder_summaries = folder_summaries[:limit]
    items = items[:limit]
  response["folders"] = folder_summaries
  response["items"] = items
  return _send_json_response(200)

#Load the language model command
def handleUCIImageRequest(cinter):
  print_log("handleUCIImageRequest")
  import urllib
  offset = len("c?")
  params = urllib.parse.unquote(cinter.commandString[offset:])
  param_array = params.split("/")
  offset = int(param_array[0])
  length = int(param_array[1])
  jpg_file_name = param_array[2]
  pathComponents = jpg_file_name.split('.')
  bin_name = pathComponents[0] + '.' + pathComponents[1] + '.' + pathComponents[2]  + '.' + pathComponents[3]  + '.bin'
  bin_path = os.path.join(os.path.expanduser("~/CIIData/Registry"),pathComponents[0],pathComponents[1],pathComponents[2],pathComponents[3],bin_name)
  # ~/Registry/MAGI/1993/WIZC/MNCEI/MAGI.1993.WIZC.MNCEI.gltf
  if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "image/jpeg")
    cinter.httpRequest.end_headers()
    # cinter.httpRequest.wfile.write(bytes("UCI Requested: " + jpg_file_name,"utf-8"))
    in_file = open(bin_path, "rb") # opening for [r]eading as [b]inary
    in_file.seek(offset)
    data = in_file.read(length) # if you only wanted to read 512 bytes, do .read(512)
    # print_log(len(data))
    in_file.close()
    cinter.httpRequest.wfile.write(bytes(data))
  return cinter

#Load the language model command
def handleUCI3DRequest(cinter):
  import urllib
  print_log("handleUCI3DRequest")
  offset = len("g?")
  gltf_file_name = urllib.parse.unquote(cinter.commandString[offset:])
  pathComponents = gltf_file_name.split('.')
  uci = UCI(pathComponents[0])
  gltf_path = os.path.join("~/Registry",pathComponents[0],pathComponents[1],pathComponents[2],pathComponents[3],gltf_file_name)
  # ~/Registry/MAGI/1993/WIZC/MNCEI/MAGI.1993.WIZC.MNCEI.gltf
  if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "model/gltf")
    cinter.httpRequest.end_headers()
    # cinter.httpRequest.wfile.write(bytes("UCI Requested: " + jpg_file_name,"utf-8"))
    in_file = open(gltf_path, "rb") # opening for [r]eading as [b]inary
    data = in_file.read() # if you only wanted to read 512 bytes, do .read(512)
    # print_log(len(data))
    in_file.close()
    cinter.httpRequest.wfile.write(bytes(data))
  return cinter


def app_root() -> str:
    # Dev run
    return os.path.dirname(os.path.abspath(__file__))

def resource_path_parts(*parts: str) -> str:
    # Your copied folders: www/, Models/, Templates/ live next to exe (not in _internal)
    return os.path.join(app_root(), *parts)


def resource_path(relative_path):
  #PyInstaller
  # print_log("resource_path " + relative_path)
  if "user?" in relative_path:
    offset = relative_path.find("user?") + 5
    relative_path_user = urllib.parse.unquote(relative_path[offset:])

    # Strip leading slash
    if relative_path_user.startswith("/"):
        relative_path_user = relative_path_user[1:]

    # Strip browser cache-buster/query from file path
    if "?" in relative_path_user:
        relative_path_user = relative_path_user.split("?", 1)[0]
    if "&" in relative_path_user:
        relative_path_user = relative_path_user.split("&", 1)[0]
    if "Templates" in relative_path_user:
        return os.path.join(cinterforgeTemplatesPath(), relative_path_user.split("Templates", 1)[1].lstrip("/\\"))

    normalized_user_rel = relative_path_user.replace("\\", "/").lstrip("/")
    if normalized_user_rel.lower().startswith("registry/"):
        registry_rel = normalized_user_rel.split("/", 1)[1] if "/" in normalized_user_rel else ""
        # Public URLs:
        #   /user?/Registry/WIZCST.zip
        #   /user?/Registry/zips/WIZCST.zip
        # both map to the canonical relative runtime root:
        #   <source-or-app-root>/Builds/Registry/WIZCST.zip
        # or, in packaged Windows, <install-root>/Registry/WIZCST.zip.
        if registry_rel.lower().startswith("zips/"):
            registry_rel = registry_rel.split("/", 1)[1]
        return os.path.join(cinterforgeInstallStorageRootPath(), "Registry", registry_rel)

    if normalized_user_rel.lower().startswith("cards/"):
        # Cards are shared user content, not Debug/Release build output.
        # Every build serves /user?/Cards/... from the single Steam-app-level
        # library: <steamapps>/common/CinterForge/Cards.  Do this here, once,
        # so Python HTTP serving matches the C++ user? resolver and generated
        # card URLs never drift back to Builds/Cards.
        cards_rel = normalized_user_rel.split("/", 1)[1] if "/" in normalized_user_rel else ""
        return os.path.join(cinterforgeCardsPath(), cards_rel)

    # User assets normally live under the persistent CinterForge documents root:
    #   macOS: ~/Library/Application Support/CinterForge
    #
    # CraftMaster is in the middle of the storage-root migration.  The C++ side
    # may still write generated Worlds.json / Players.json / map thumbnails beside
    # the install-side Builds/CraftMaster folder in some debug builds, while the
    # browser asks for those files through user?/CraftMaster/....  Prefer the
    # persistent user copy, but fall back to the install-side copy when that is the
    # only one that exists.  This keeps skin/world menus alive during the migration
    # and prevents user?/CraftMaster/Worlds.json from failing just because the
    # producer and consumer are temporarily using different roots.
    cinterforge_path = cinterforgeDocumentsPath()
    user_candidate = os.path.join(cinterforge_path, relative_path_user)

    # Generated-card URLs must use the visible Steam folder name at the Cards root:
    #   user?/Cards/CinterAI (1gyTCE)/VLTI/20260617/<uci>.jpg
    # Do not scan for or fall back to legacy Cards/<publisher> folders here.  If a
    # caller still sends Cards/1gyTCE, that caller is using the wrong contract and
    # should fail loudly as a missing file instead of hiding the bug.

    if normalized_user_rel.startswith("CraftMaster/") and not os.path.exists(user_candidate):
        def _craftmaster_map_alias(path_value):
            normalized = path_value.replace("\\", "/")
            parts = normalized.split("/")
            # CraftMaster map files have had both prefixed and unprefixed forms during
            # the storage-root migration:
            #   Maps/<World>/<Dimension>/<World> Color Contours.png
            #   Maps/<World>/<Dimension>/Color Contours.png
            # Resolve only this exact map-artifact shape and log the remap so missing
            # producer/consumer contracts remain visible in diagnostics.
            if len(parts) < 5 or parts[0] != "CraftMaster" or parts[1] != "Maps":
                return None
            world_name = urllib.parse.unquote(parts[2])
            filename = urllib.parse.unquote(parts[-1])
            folder = os.path.dirname(path_value)
            if filename.startswith(world_name + " "):
                alt_name = filename[len(world_name) + 1:]
            else:
                alt_name = world_name + " " + filename
            if not alt_name or alt_name == filename:
                return None
            return os.path.join(cinterforge_path, folder, alt_name)

        alias_candidate = _craftmaster_map_alias(normalized_user_rel)
        if alias_candidate and os.path.exists(alias_candidate):
            print_log("[CinterFileIO] CraftMaster map path compatibility remap: " + user_candidate + " -> " + alias_candidate)
            return alias_candidate

        install_candidate = os.path.join(cinterforgeAppRootPath(), normalized_user_rel)
        if os.path.exists(install_candidate):
            return install_candidate

        if alias_candidate:
            install_alias = os.path.join(cinterforgeAppRootPath(), os.path.relpath(alias_candidate, cinterforge_path))
            if os.path.exists(install_alias):
                print_log("[CinterFileIO] CraftMaster map install path compatibility remap: " + install_candidate + " -> " + install_alias)
                return install_alias

    return user_candidate
  
  if "data?" in relative_path:
    offset = len("data?/")
    relative_path_user = urllib.parse.unquote(relative_path[offset:])
    # print_log("relative_path_data: " + relative_path_user)
    asset_path = os.path.join(my_data_folder,relative_path_user)
    # print_log("asset_path_data: " + asset_path)
    return asset_path
  
  if "automation?" in relative_path:
    offset = len("automation?/")
    automation_scope = urllib.parse.unquote(relative_path[offset:])
    print_log("automation scope: " + automation_scope)
    automation_xlsx_path = resource_path("Code/Workspaces/Generate/ControlCardAutomation.xlsx")
    automation_csv_path = resource_path("Code/Workspaces/Generate/ControlCardAutomation.csv")
    if os.path.exists(automation_csv_path):
      os.remove(automation_csv_path)
    combine_tabs_to_single_csv(automation_xlsx_path, automation_csv_path)
    print_log("automation_csv_path: " + automation_csv_path)
    return automation_csv_path
  
  # #Dev build
  site_path = os.path.join(cinterforgeWebsiteRootPath())
  # print_log("site_path: " + site_path)
  full_path = os.path.realpath(os.path.join(site_path,str(relative_path)))
  # print_log(full_path)
  return full_path
#Request was for a file, return it
import os

def last_loaded_card_state_path():
  return os.path.join(cinterforgeCardsPath(), "LastLoadedCard.json")

def remember_last_loaded_card(uci):
  """Persist the last card the user explicitly loaded/selected, regardless of type."""
  value = str(uci or "").strip()
  if not value:
    return False
  try:
    # Validate generated-card identity before persisting startup state.
    parsed = cinterforge_parse_v1_card_uci(value)
    if not parsed.get("is_generated"):
      return False
    path = last_loaded_card_state_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
      json.dump({"schema": "cinterforge.last-loaded-card.v1", "uci": parsed["uci"]}, f, indent=2, sort_keys=True)
    os.replace(tmp_path, path)
    return True
  except Exception as e:
    print_log(f"[CinterForgeCardStorage] remember_last_loaded_card failed uci={value!r}: {e}")
    return False

def get_last_loaded_card():
  """Return the persisted last explicitly loaded card if it still exists."""
  path = last_loaded_card_state_path()
  try:
    if not os.path.isfile(path):
      return ""
    with open(path, "r", encoding="utf-8") as f:
      data = json.load(f)
    value = str(data.get("uci") or "").strip() if isinstance(data, dict) else ""
    if not value:
      return ""
    parsed = cinterforge_parse_v1_card_uci(value)
    if not parsed.get("is_generated"):
      return ""
    card_dir = cinterforgeCardStoragePathForUCI(parsed["uci"])
    card_exists = any(
      os.path.isfile(os.path.join(card_dir, parsed["uci"] + extension))
      for extension in (".jpg", ".jpeg")
    )
    if not card_exists:
      print_log(f"[CinterForgeCardStorage] last loaded card no longer exists: {value}")
      return ""
    return parsed["uci"]
  except Exception as e:
    print_log(f"[CinterForgeCardStorage] get_last_loaded_card failed: {e}")
    return ""

# Compatibility name for older callers. Startup semantics are now type-agnostic.
def get_last_control_card():
  return get_last_loaded_card()

def cinterforge_fail(message):
  text = "[CinterForgeCardStorage][FATAL] " + str(message)
  print_log(text)
  raise ValueError(text)

def ensure_six_characters(text):
  value = str(text or "").strip()
  if len(value) != 6:
    cinterforge_fail(f"publisher id must be exactly 6 characters, got {value!r}")
  if any((not ch.isalnum()) for ch in value):
    cinterforge_fail(f"publisher id must be alphanumeric, got {value!r}")
  return value

def strip_dot_local_machine_name(text):
  value = str(text or "").strip()
  if value.lower().endswith(".local"):
    value = value[:-6]
  return value

def cinterforge_safe_uci_identifier(text, max_length=8):
  value = strip_dot_local_machine_name(text)
  out = []
  for ch in value:
    if ch.isalnum() or ch in ("-", "_"):
      out.append(ch)
  value = "".join(out)
  if not value:
    cinterforge_fail("generated UCI identifier is empty")
  if len(value) > max_length:
    value = value[:max_length]
  return value

def cinterforge_is_explicit_generated_type_code(value):
  code = str(value or "").strip().upper()
  if len(code) != 4 or any((not ch.isalnum()) for ch in code):
    return False
  # These are source-registry types, not generated saved-card categories.
  if code in ("SCRY", "YGDB", "PTCG"):
    return False
  # These placeholders are intentionally not v1 generated saved-card folders.
  if code in ("TCG", "TBLT"):
    return False
  return True


def cinterforge_template_type_code_hint(template_name=""):
  """Return a deterministic generated-card type hint from template naming."""
  template = str(template_name or "").strip().upper()
  if not template:
    return ""

  tokens = [token for token in re.split(r"[^A-Z0-9]+", template) if token]
  token_set = set(tokens)

  # Compound product contracts win before arbitrary four-character tokens.
  if "CRAFTMASTER" in token_set and "SKIN" in token_set:
    return "SKIN"
  if "CRAFTMASTER" in token_set and "WORLD" in token_set:
    return "CRFT"

  for token, type_code in _CINTERFORGE_TEMPLATE_TOKEN_TYPE_CODES:
    if token in token_set:
      return type_code

  for token in tokens:
    if cinterforge_is_explicit_generated_type_code(token):
      return token

  return ""


def cinterforge_card_type_code_for_category(category="", template_name=""):
  raw_category = str(category or "").strip()
  category_key = raw_category.lower().replace("_", "-").replace(" ", "-")
  template = str(template_name or "").strip().upper()

  # Template-owned save contracts are authoritative over stale UI categories.
  for prefixes, type_code in _CINTERFORGE_TEMPLATE_PREFIX_TYPE_CODES:
    if template.startswith(prefixes):
      return type_code

  explicit_category_code = raw_category.upper()
  if cinterforge_is_explicit_generated_type_code(explicit_category_code):
    return explicit_category_code

  if category_key in _CINTERFORGE_GENERIC_REGISTRY_CATEGORIES or template.startswith("UCREG-"):
    cinterforge_fail("generic UCRG registry type is disabled; use SCRY, YGDB, or PTCG")

  for type_code, category_names in _CINTERFORGE_CATEGORY_TYPE_CODES.items():
    if category_key in category_names:
      return type_code

  template_type_hint = cinterforge_template_type_code_hint(template)
  if template_type_hint:
    return template_type_hint

  cinterforge_fail(
    f"unknown card category/template for UCI type code: "
    f"category={category!r} template={template_name!r}"
  )

def cinterforge_source_subfolder_for_category(category, template_name=""):
  value = str(category or "").strip().lower().replace("_", "-").replace(" ", "-")
  template = str(template_name or "").strip().upper()

  if value in ("source-3d", "src3", "3d", "model", "models", "mesh", "meshes"):
    return "3D"

  if value in ("source-audio", "srca", "audio", "sound", "sounds"):
    return "Audio"

  if (
    value in (
      "source-image", "srci", "image", "images",
      "picture", "pictures", "photo", "photos",
      "import", "scan", "scans"
    )
    or template.startswith("IMPORT-")
    or template.startswith("SOURCE-IMAGE")
    or template.startswith("SOURCE-TIMESTAMP")
  ):
    return "Images"

  if value in (
    "source-text", "srct", "text", "txt", "json",
    "html", "csv", "markdown", "md"
  ):
    return "Text"

  if value in ("source-video", "srcv", "video", "videos", "movie", "movies"):
    return "Video"

  if value in (
    "source-file", "srcf", "file", "files",
    "document", "documents", "binary", "unknown-binary", "source", "sources"
  ):
    return "Files"

  cinterforge_fail(
    "source card category must identify one of "
    f"3D, Audio, Images, Text, Video, Files. "
    f"Got category={category!r} template={template_name!r}"
  )


def cinterforge_validate_type_code(type_code):
  code = str(type_code or "").strip().upper()
  if len(code) != 4 or any((not ch.isalnum()) for ch in code):
    cinterforge_fail(f"type code must be exactly 4 alphanumeric characters, got {type_code!r}")
  return code

def cinterforge_safe_uci_card_number(number, max_length=None):
  value = str(number or "").strip()
  out = []
  for ch in value:
    if ch.isalnum() or ch in ("-", "_"):
      out.append(ch)
  value = "".join(out)
  if not value:
    cinterforge_fail("generated UCI card number is empty")
  if max_length is not None and len(value) > max_length:
    cinterforge_fail(f"generated UCI card number exceeds {max_length} safe characters: {number!r}")
  return value

def cinterforge_build_generated_card_uci(publisher, type_code, current_dt, identifier, number, language="en"):
  pub = ensure_six_characters(publisher)
  code = cinterforge_validate_type_code(type_code)
  date_part = (current_dt or datetime.now()).strftime("%Y%m%d")
  ident = cinterforge_safe_uci_identifier(identifier, 8)
  card_number = cinterforge_safe_uci_card_number(number)
  lang = str(language or "").strip().lower()
  if len(lang) != 2 or not lang.isalpha():
    cinterforge_fail(f"language must be exactly 2 letters, got {language!r}")
  return f"{pub}{code}{date_part}{ident}#{card_number}{lang}"

def cinterforge_parse_generated_card_uci(uci):
  value = str(uci or "").strip()
  if value.lower().endswith(".jpg") or value.lower().endswith(".jpeg"):
    value = value.rsplit(".", 1)[0]
  if "#" not in value:
    cinterforge_fail(f"generated card UCI missing '#': {uci!r}")
  head, tail = value.rsplit("#", 1)
  if len(head) < 19 or len(head) > 26:
    cinterforge_fail(f"generated card UCI head length must be 19..26, got {len(head)} for {uci!r}")
  publisher = ensure_six_characters(head[0:6])
  type_code = cinterforge_validate_type_code(head[6:10])
  date_part = head[10:18]
  identifier = head[18:]
  if len(identifier) < 1 or len(identifier) > 8:
    cinterforge_fail(f"generated card UCI identifier length must be 1..8 for {uci!r}")
  if not date_part.isdigit():
    cinterforge_fail(f"generated card UCI date must be YYYYMMDD for {uci!r}")
  try:
    datetime.strptime(date_part, "%Y%m%d")
  except Exception:
    cinterforge_fail(f"generated card UCI date is invalid for {uci!r}")
  if len(tail) < 3:
    cinterforge_fail(f"generated card UCI tail must be card-number+language(2), got {tail!r}")
  language = tail[-2:]
  number = tail[:-2]
  if not number or any((not (ch.isalnum() or ch in ("-", "_"))) for ch in number):
    cinterforge_fail(f"generated card UCI card number must be safe string chars for {uci!r}")
  if len(language) != 2 or not language.isalpha():
    cinterforge_fail(f"generated card UCI language must be two letters for {uci!r}")
  number_int = int(number) if number.isdigit() else None
  return {
    "publisher": publisher,
    "type_code": type_code,
    "date": date_part,
    "identifier": identifier,
    "number": number,
    "number_int": number_int,
    "language": language.lower(),
    "uci": f"{publisher}{type_code}{date_part}{identifier}#{number}{language.lower()}",
  }

def parse_control_card_number_from_name(card_name):
  parsed = cinterforge_parse_generated_card_uci(card_name)
  return parsed.get("number_int")

_control_card_counter_lock = threading.Lock()

_cinterforge_session_publisher_id = ""
_cinterforge_session_publisher_display_name = ""

def cinterforge_set_session_publisher_id(value):
  """Remember the current six-character Steam publisher id for this server session."""
  global _cinterforge_session_publisher_id
  _cinterforge_session_publisher_id = ensure_six_characters(value)
  return _cinterforge_session_publisher_id

def cinterforge_set_session_publisher_display_name(value):
  """Remember the current user-facing folder label for generated-card storage."""
  global _cinterforge_session_publisher_display_name
  _cinterforge_session_publisher_display_name = cinterforgeSafeSteamDisplayFolderLabel(value)
  return _cinterforge_session_publisher_display_name

def cinterforgeSafeSteamDisplayFolderLabel(display_name):
  """Sanitize the visible Steam persona for the Cards user folder.

  This is intentionally not cinterforgeSafeCardFolderName(): visible Steam names
  may contain spaces, and the product folder convention is:
    Cards/<Steam Visible Name> (<Publisher6>)/<TYPE>/<YYYYMMDD>/<UCI>.jpg
  The UCI remains publisher-hash based; only the human-visible disk folder gains
  the Steam persona.
  """
  value = str(display_name or "").strip()
  value = value.replace("\\", "_").replace("/", "_").replace(":", "_")
  value = re.sub(r"[\x00-\x1f\x7f]+", "_", value)
  value = re.sub(r"\s+", " ", value).strip(" ._")
  return value or "Unknown"

def cinterforge_user_display_folder_name(display_name, publisher_id):
  """Return the physical user folder name: Steam Visible Name (Steam_Hashed_ID).

  The six-character Steam hash remains the generated UCI publisher prefix.  The
  disk folder adds the readable Steam persona name around that hash so users can
  see ownership in Finder/File Explorer without changing the UCI contract.
  """
  publisher = ensure_six_characters(publisher_id)
  label = cinterforgeSafeSteamDisplayFolderLabel(display_name)
  if label.lower() == publisher.lower():
    cinterforge_fail(f"missing Steam visible display name for generated-card storage folder publisher={publisher}")
  return f"{label} ({publisher})"

def cinterforge_generated_publisher_storage_folder_from_cinter(cinter=None, publisher_id=""):
  publisher = ensure_six_characters(publisher_id or cinterforge_generated_publisher_from_cinter(cinter))
  candidates = []
  if cinter is not None:
    candidates.extend([
      getattr(cinter, "steam_display_name", ""),
      getattr(cinter, "steamDisplayName", ""),
      getattr(cinter, "steam_name", ""),
      getattr(cinter, "steamName", ""),
      getattr(cinter, "steam_user", ""),
      getattr(cinter, "steamUser", ""),
      getattr(cinter, "steam_user_name", ""),
      getattr(cinter, "machineName", ""),
    ])
  candidates.append(_cinterforge_session_publisher_display_name)
  for candidate in candidates:
    value = str(candidate or "").strip()
    if value:
      return cinterforge_user_display_folder_name(value, publisher)
  cinterforge_fail(f"missing Steam visible display name for generated-card storage folder publisher={publisher}")


def control_card_counter_state_path():
  return os.path.join(cinterforgeCardsPath(), "ControlCardCounter.json")

def load_control_card_counter_state():
  path = control_card_counter_state_path()
  try:
    if os.path.isfile(path):
      with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
        if isinstance(data, dict):
          return data
  except Exception as e:
    print_log(f"load_control_card_counter_state failed: {e}")
  return {}

def save_control_card_counter_state(state):
  path = control_card_counter_state_path()
  try:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
      json.dump(state or {}, f, indent=2, sort_keys=True)
    os.replace(tmp_path, path)
    return True
  except Exception as e:
    print_log(f"save_control_card_counter_state failed: {e}")
  return False

def get_max_control_card_number_for_date(folder_name, root_path=None):
  """Return the highest card number already saved for YYYY-MM-DD anywhere under Cards.

  CinterForge saves generated cards into template/color folders such as
  Cards/<SteamVisibleName> (<Publisher6>)/<Type>/<YYYYMMDD>. The daily counter scans the whole Cards tree for matching date folders so UCI allocation is global for that day.
  """
  date_folder = str(folder_name or "").strip()
  if not date_folder:
    return 0

  root = root_path or cinterforgeCardsPath()
  max_number = 0
  if os.path.exists(root) == False:
    return max_number

  try:
    for current_root, dirnames, filenames in os.walk(root):
      if os.path.basename(current_root) != date_folder:
        continue
      for filename in filenames:
        if not filename or str(filename).startswith("."):
          continue
        parsed_number = parse_control_card_number_from_name(filename)
        if parsed_number is not None and parsed_number > max_number:
          max_number = parsed_number
  except Exception as e:
    print_log(f"get_max_control_card_number_for_date failed for {date_folder}: {e}")

  return max_number

def get_next_control_card_number(folder_name, category="Control"):
  # Keep the public helper name, but make it global-per-day instead of
  # category-folder scoped.  This prevents duplicate #1/#2 UCIs when generated
  # cards are saved under template/color folders.
  return get_max_control_card_number_for_date(folder_name) + 1

def cinterforge_generated_publisher_from_cinter(cinter):
  """Return the six-character generated-card publisher id from Steam state.

  Generated saved-card UCIs must use the six-character hashed Steam id as the
  publisher.  Machine names such as HOPE-DEV / HOPE-AI are identifiers inside
  the generated UCI body, never publishers.

  The primary source is the live Cinter state populated during initializeServer.
  The module-level session value is set at the same time so asynchronous HTTP
  handlers still have the initialized publisher even if they are holding an
  older/minimal Cinter object reference.
  """
  candidates = []
  if cinter is not None:
    candidates.extend([
      getattr(cinter, "steam_id_hashed", ""),
      getattr(cinter, "steamIdHashed", ""),
      getattr(cinter, "steam_id_hash", ""),
      getattr(cinter, "gMachineNameHashed", ""),
    ])
  candidates.append(_cinterforge_session_publisher_id)
  for candidate in candidates:
    value = str(candidate or "").strip()
    if len(value) == 6 and value.isalnum():
      return value
  attrs = []
  try:
    attrs = sorted([k for k in vars(cinter).keys() if 'steam' in k.lower() or 'hash' in k.lower()])
  except Exception:
    attrs = []
  cinterforge_fail(f"missing six-character hashed Steam publisher id on Cinter state/session candidates={ [str(v) for v in candidates if str(v or '').strip()] } attrs={attrs}")


def cinterforge_registry_publisher_identifier(value):
  """Return the six-character source-card publisher for generated VLTI UCIs.

  VLTI filenames identify the recognized registry family in the generated UCI
  identity segment: <userPub>VLTI<date><sourcePub>#<n>en.  That keeps
  Vault filters deterministic from the filename alone, without reading payload
  metadata or scanning legacy folders.
  """
  raw = str(value or "").strip()
  if not raw:
    return ""
  if "#" in raw and len(raw) >= 6:
    raw = raw[:6]
  raw = raw.upper()
  if len(raw) != 6 or not raw.isalnum():
    cinterforge_fail(f"source registry publisher id must be six alphanumeric characters, got {value!r}")
  return raw


def allocate_next_control_card_uci(cinter, now=None, category="Control", template_name="", consume=True, source_registry_publisher=""):
  current_dt = now or datetime.now()
  folder_name = current_dt.strftime("%Y%m%d")
  machine_name = strip_dot_local_machine_name(getattr(cinter, "machineName", "") or "")

  publisher = cinterforge_generated_publisher_from_cinter(cinter)

  type_code = cinterforge_card_type_code_for_category(category, template_name)
  if type_code.startswith("SRC"):
    identifier = cinterforge_source_subfolder_for_category(category, template_name)
  elif type_code == "VLTI":
    identifier = cinterforge_registry_publisher_identifier(source_registry_publisher)
    if not identifier:
      cinterforge_fail("VLTI generated UCI requires source_registry_publisher; do not use machine name for identified-card filenames")
  else:
    identifier = machine_name

  with _control_card_counter_lock:
    state = load_control_card_counter_state()
    state_date = str(state.get("date") or "")

    # Counter remains global per day, seeded from disk.  The on-disk scan is
    # recursive under the new Cards/<SteamVisibleName> (<Publisher6>)/<type>/<YYYYMMDD> layout.
    disk_next_number = get_next_control_card_number(folder_name, category)
    if state_date != folder_name:
      next_number = disk_next_number
    else:
      try:
        state_next_number = int(state.get("next_number") or 1)
      except Exception:
        state_next_number = 1
      next_number = max(state_next_number, disk_next_number)

    uci_string = cinterforge_build_generated_card_uci(
      publisher,
      type_code,
      current_dt,
      identifier,
      next_number,
      "en"
    )

    next_available_number = next_number + 1
    if consume:
      state.update({
        "date": folder_name,
        "next_number": next_available_number,
        "last_number": next_number,
        "last_uci": uci_string,
        "publisher": publisher,
        "type_code": type_code,
        "identifier": cinterforge_safe_uci_identifier(identifier, 8),
        "updated_at": current_dt.isoformat()
      })
      save_control_card_counter_state(state)
      cinter.current_number = next_available_number
      print_log(f"[CinterForgeUCI] allocated generated UCI {uci_string} next_number={next_available_number} category={category!r} template={template_name!r}")
    else:
      cinter.current_number = next_number
      print_log(f"[CinterForgeUCI] peeked generated UCI {uci_string} current_number={next_number} category={category!r} template={template_name!r}")

  return {
    "uci": uci_string,
    "folder_name": folder_name,
    "current_number": next_number,
    "next_number": next_available_number,
    "type_code": type_code,
    "publisher": publisher,
  }


def peek_next_control_card_uci(cinter, now=None, category="Control", template_name=""):
  """Return the next generated saved-card UCI without consuming the counter."""
  return allocate_next_control_card_uci(
    cinter,
    now=now,
    category=category,
    template_name=template_name,
    consume=False,
  )

def infer_template_workspace_roles(template_name, kind=""):
  roles = ["template", "collection"]
  upper_name = str(template_name or "").upper()
  kind_value = str(kind or "").lower()

  if kind_value == "registry" or upper_name.startswith(("UCREG-")):
    roles.append("identifire-registry")
    return roles

  if kind_value == "conversation" or upper_name.startswith(("CONV-")):
    roles.extend(["forge", "cinter"])
    return roles

  roles.append("forge")
  return roles

def infer_template_plugin_metadata(template_name, index=0, kind=""):
  normalized_name = str(template_name or "").strip()
  upper_name = normalized_name.upper()
  kind_value = str(kind or "").strip().lower()
  aliases = [normalized_name]
  description = ""
  plugin_type = "template-card"
  card_type = "template"
  priority = index

  if upper_name.startswith("UCREG-"):
    plugin_type = "template-card"
    card_type = "source-registry-card"
    kind_value = "registry"
    description = "Registry card template used by Identifire for source registry browsing and assignment."
    priority = min(priority, 20)
  elif upper_name.startswith("CRAFTMASTER-WORLD"):
    plugin_type = "template-card"
    card_type = "craftmaster-world-template"
    kind_value = "craftmaster-world"
    description = "CraftMaster world template used by Forge and Collection for Minecraft world cards."
    priority = min(priority, 6)
  elif upper_name.startswith("CRAFTMASTER-SKIN") or upper_name.startswith("CRAFTMASTER_SKIN"):
    plugin_type = "template-card"
    card_type = "craftmaster-skin-template"
    kind_value = "craftmaster-skin"
    description = "CraftMaster skin template used by Forge and Collection for Minecraft player/skin cards."
    priority = min(priority, 7)
  elif upper_name.startswith("CONV-"):
    plugin_type = "template-card"
    card_type = "conversation-card"
    kind_value = "conversation"
    description = "Conversation card template used by Cinter for saved CONV conversation cards."
    priority = min(priority, 4)
  elif upper_name.startswith("AICTRL-"):
    plugin_type = "template-card"
    card_type = "control-card"
    kind_value = "control"
    description = "Control card template used by Forge and Collection for editable control-card containers."
    priority = min(priority, 5)
  elif upper_name.startswith("SOURCE-"):
    plugin_type = "template-card"
    card_type = "source-card"
    kind_value = "source"
    description = "Source card template used by Forge and Collection for editable source card containers."
    priority = min(priority, 5)
  elif upper_name.startswith("EXPERIENCE-"):
    plugin_type = "template-card"
    card_type = "experience-card"
    kind_value = "experience"
    description = "Experience card template used by Forge and Collection for editable experience card containers."
    priority = min(priority, 5)
  elif upper_name.startswith("INSTALL-"):
    plugin_type = "template-card"
    card_type = "install-card"
    kind_value = "install"
    description = "Install card template used by Forge and Collection for editable install card containers."
    priority = min(priority, 5)
  elif upper_name.startswith("PACK-"):
    plugin_type = "template-card"
    card_type = "pack-card"
    kind_value = "pack"
    description = "Pack card template used by Forge and Collection for editable pack card containers."
    priority = min(priority, 5)

  deduped_aliases = []
  seen_aliases = set()
  for alias in aliases:
    alias_string = str(alias or "").strip()
    alias_key = alias_string.lower()
    if alias_string == "" or alias_key in seen_aliases:
      continue
    seen_aliases.add(alias_key)
    deduped_aliases.append(alias_string)

  return {
    "id": normalized_name,
    "templateName": normalized_name,
    "name": normalized_name,
    "label": normalized_name,
    "description": description,
    "kind": kind_value,
    "pluginType": plugin_type,
    "cardType": card_type,
    "workspaceRoles": infer_template_workspace_roles(normalized_name, kind_value),
    "aliases": deduped_aliases,
    "priority": priority
  }

def load_template_plugin_descriptor(template_folder_path, template_name, index):
  descriptor = infer_template_plugin_metadata(template_name, index, "")

  template_json_path = os.path.join(template_folder_path, template_name + ".json")
  if not os.path.isfile(template_json_path):
    return descriptor

  try:
    with open(template_json_path, "r", encoding="utf-8") as in_file:
      template_json = json.load(in_file)

    metadata = {}
    if isinstance(template_json, dict):
      metadata = template_json.get("templatePlugin") or template_json.get("plugin") or template_json.get("template_plugin") or {}
      if not isinstance(metadata, dict):
        metadata = {}

      inferred_metadata = infer_template_plugin_metadata(
        template_name,
        index,
        metadata.get("kind") or template_json.get("kind") or descriptor.get("kind") or ""
      )
      descriptor.update(inferred_metadata)

      descriptor["name"] = str(
        metadata.get("name") or
        template_json.get("title") or
        template_json.get("name") or
        descriptor["name"]
      )
      descriptor["label"] = str(
        metadata.get("label") or
        metadata.get("name") or
        template_json.get("title") or
        descriptor["name"]
      )
      descriptor["description"] = str(
        metadata.get("description") or
        template_json.get("description") or
        template_json.get("summary") or
        ""
      )
      descriptor["id"] = str(
        metadata.get("id") or
        template_json.get("id") or
        template_name
      )
      descriptor["kind"] = str(
        metadata.get("kind") or
        template_json.get("kind") or
        descriptor["kind"]
      )
      descriptor["pluginType"] = str(
        metadata.get("pluginType") or
        template_json.get("pluginType") or
        descriptor.get("pluginType") or
        "template-card"
      )
      descriptor["cardType"] = str(
        metadata.get("cardType") or
        template_json.get("cardType") or
        descriptor.get("cardType") or
        "template"
      )

      priority_value = metadata.get("priority")
      if priority_value is None:
        priority_value = template_json.get("priority")
      try:
        descriptor["priority"] = int(priority_value)
      except Exception:
        descriptor["priority"] = index

      workspace_roles = metadata.get("workspaceRoles")
      if workspace_roles is None:
        workspace_roles = metadata.get("roles")
      if workspace_roles is None:
        workspace_roles = template_json.get("workspaceRoles")
      if workspace_roles is None:
        workspace_roles = template_json.get("roles")

      if isinstance(workspace_roles, list) and len(workspace_roles) > 0:
        descriptor["workspaceRoles"] = [str(item) for item in workspace_roles if str(item).strip() != ""]
      else:
        descriptor["workspaceRoles"] = infer_template_workspace_roles(template_name, descriptor["kind"])

      aliases = metadata.get("aliases")
      if aliases is None:
        aliases = template_json.get("aliases")
      if isinstance(aliases, list) and len(aliases) > 0:
        descriptor["aliases"] = [str(item) for item in aliases if str(item).strip() != ""]
  except Exception as e:
    print_log(f"load_template_plugin_descriptor failed for {template_name}: {e}")

  return descriptor

def hydrate_template_json_metadata(json_path, template_name, index, extra_fields=None):
  if not os.path.isfile(json_path):
    return None

  # Load original JSON safely
  try:
    with open(json_path, 'r', encoding='utf-8') as in_file:
      orig_json = json.load(in_file)
  except Exception:
    return None

  if not isinstance(orig_json, dict):
    return None

  # Work on a copy so we can detect changes
  template_json = dict(orig_json)

  template_plugin = infer_template_plugin_metadata(
    template_name,
    index,
    template_json.get("kind") or ""
  )
  template_json["templatePlugin"] = template_plugin
  template_json["pluginType"] = template_plugin["pluginType"]
  template_json["cardType"] = template_plugin["cardType"]
  template_json["kind"] = template_plugin["kind"]
  template_json["workspaceRoles"] = template_plugin["workspaceRoles"]
  template_json["aliases"] = template_plugin["aliases"]

  if isinstance(extra_fields, dict):
    # Merge cinterui specially to avoid clobbering existing cinterui sections
    cinterui_extra = extra_fields.get('cinterui')
    if isinstance(cinterui_extra, dict):
      existing_cinterui = template_json.get('cinterui') if isinstance(template_json.get('cinterui'), dict) else {}
      merged_cinterui = dict(existing_cinterui)
      for hkey, hval in cinterui_extra.items():
        if hkey in merged_cinterui and isinstance(merged_cinterui[hkey], list) and isinstance(hval, list):
          # Append non-duplicate items preserving order
          merged_cinterui[hkey] = merged_cinterui[hkey] + [item for item in hval if item not in merged_cinterui[hkey]]
        elif hkey in merged_cinterui and isinstance(merged_cinterui[hkey], dict) and isinstance(hval, dict):
          # shallow merge dicts
          merged_cinterui[hkey] = dict(merged_cinterui[hkey])
          merged_cinterui[hkey].update(hval)
        else:
          merged_cinterui[hkey] = hval
      template_json['cinterui'] = merged_cinterui

    for key, value in extra_fields.items():
      if key == 'cinterui':
        continue
      # Preserve existing UCI if present to avoid creating duplicate card files
      if key == "uci" and template_json.get("uci"):
        continue
      template_json[key] = value

  # Serialize canonical forms to compare without being tripped by formatting
  try:
    new_text = json.dumps(template_json, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
  except Exception:
    # Fallback: always write if serialization fails
    with open(json_path, 'w', encoding='utf-8') as out_file:
      json.dump(template_json, out_file)
    return template_json

  try:
    with open(json_path, 'r', encoding='utf-8') as in_file:
      old_text_raw = in_file.read()
    try:
      old_parsed = json.loads(old_text_raw)
      old_text = json.dumps(old_parsed, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    except Exception:
      old_text = old_text_raw.strip()
  except Exception:
    old_text = ''

  if new_text != old_text:
    with open(json_path, 'w', encoding='utf-8') as out_file:
      out_file.write(new_text)

  return template_json

def _safe_mtime(path):
  try:
    return os.path.getmtime(path)
  except Exception:
    return 0.0

def _copy_if_newer(src_path, dest_path):
  if os.path.isfile(src_path) == False:
    return False

  src_mtime = _safe_mtime(src_path)
  dest_mtime = _safe_mtime(dest_path)
  if os.path.isfile(dest_path) and dest_mtime >= src_mtime:
    return False

  os.makedirs(os.path.dirname(dest_path), exist_ok=True)
  shutil.copy2(src_path, dest_path)
  return True

def _template_runtime_asset_paths(src_folder_path, template_name):
  """Return visible template runtime assets as (relative_path, full_path) pairs.

  Template cards are the installed runtime authority for plugins, model
  manifests, and CONV RAG packs.  Source folders are build inputs only, so the
  packager must preserve nested assets such as RAG/manifest.json and
  RAG/strategy_chunks.jsonl inside the generated template-card payload.  The
  generated PSD layer JSON remains protected: a source-side root
  <template>.json is metadata/config and must not replace the compositor JSON.
  """
  asset_pairs = []
  if os.path.isdir(src_folder_path) == False:
    return asset_pairs

  template_json_name = str(template_name or "").lower() + ".json"
  for dirpath, dirnames, filenames in os.walk(src_folder_path):
    dirnames[:] = [d for d in dirnames if not d.startswith(".") and d != "__pycache__"]
    for entry in filenames:
      if entry.startswith(".") or entry.endswith(".pyc"):
        continue
      if entry == "generative_models.json":
        # Model inventory is app-owned. Template/plugin payloads may request a
        # role or default, but must not carry stale private model manifests.
        continue
      src_asset_path = os.path.join(dirpath, entry)
      if os.path.isfile(src_asset_path) == False:
        continue
      rel_path = os.path.relpath(src_asset_path, src_folder_path).replace(os.sep, "/")

      # Keep the compositor-produced root layer JSON.  Other JSON files,
      # including <template>.template.json and nested RAG/*.json, are packaged.
      if "/" not in rel_path and rel_path.lower() == template_json_name:
        continue

      asset_pairs.append((rel_path, src_asset_path))

  asset_pairs.sort(key=lambda item: item[0].lower())
  return asset_pairs

def _should_regenerate_template_json(psd_path, json_path):
  if os.path.isfile(psd_path) == False:
    return False
  if os.path.isfile(json_path) == False:
    return True
  return _safe_mtime(psd_path) > _safe_mtime(json_path)

def _should_rebuild_template_zip(zip_path, watched_paths):
  if os.path.isfile(zip_path) == False:
    return True

  zip_mtime = _safe_mtime(zip_path)
  for watched_path in watched_paths:
    if _safe_mtime(watched_path) > zip_mtime:
      return True
  return False

def removeHidden(in_list):
  out_list = []
  for entry in in_list:
    if entry[0] == '.':
      continue
    out_list.append(entry)
  
  return out_list


def getDirectoryListing(cinter):
  print_log("getDirectoryListing")
  
  import urllib
  
  offset = len("dir?")
  params = urllib.parse.unquote(cinter.commandString[offset:])
  full_path = resource_path(params)

  print_log("getDirectoryListing" + full_path)
  
  filtered = []
  
  if os.path.exists(full_path) == True:
    try:
      import json
      print_log("getDirectoryListing exists")
      entries = removeHidden(os.listdir(full_path))
      for entry in entries:
        path = os.path.join(full_path,entry)
        if entries[0] == '.':
          continue
        
        if os.path.isdir(path) and len(removeHidden(os.listdir(path))) > 0:
          filtered.append(entry)
        elif os.path.isfile(path):
          filtered.append(entry)

      if(len(filtered) > 0):
        dir_contents = json.dumps(filtered)
        data = bytes(dir_contents, 'utf-8')

        if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
          cinter.httpRequest.send_response(200)
          cinter.httpRequest.send_header("Content-type", "text/json")
          cinter.httpRequest.end_headers()
          cinter.httpRequest.wfile.write(bytes(data))
      else:
        if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
          print_log("getDirectoryListing missing")
          cinter.httpRequest.send_response(200)
          cinter.httpRequest.send_header("Content-type", "text/plain")
          cinter.httpRequest.end_headers()
          data = bytes(cinter.commandString  + "not found", 'utf-8')
          cinter.httpRequest.wfile.write(data)
    except Exception:
      print_log("getDirectoryListing threw")

      if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
        cinter.httpRequest.send_response(200)
        cinter.httpRequest.send_header("Content-type", "text/plain")
        cinter.httpRequest.end_headers()
        data = bytes("0/0\n", 'utf-8')
        cinter.httpRequest.wfile.write(data)

def fast_read_all(path: str | Path) -> bytearray:
    """
    Fast full read of a binary file into memory using a preallocated buffer.
    """
    path = Path(path)
    size = path.stat().st_size
    buf = bytearray(size)
    read_total = 0
    while read_total < size:
      try:
        with path.open("rb") as f:
            mv = memoryview(buf)
            read_total = 0
            while read_total < size:
                n = f.readinto(mv[read_total:])
                if not n:
                    f.close()
                    break
                read_total += n
            f.close()
            continue
        break
      except:
        print_log("Trying again")
        read_total = 0

    return buf

# Example:
# data = fast_read_all("big.bin")


async def handleFileRequest(cinter):
  # print_log("handleFileRequest")

  import mimetypes
  import pathlib
  from mimetypes import MimeTypes
  import urllib 
  import socket
  

  global loadHTMLTemplate
  

  # print_log("file requested = '" + cinter.commandString + "'" )
  # This is a file
  # mime = mimetypes.guess_type(cinter.commandString, strict=True)
  mimeType = "audio/mpeg"
  if cinter.commandString == "":
      cinter.commandString = "index.html"

  try:
    import os

    # print_log(dir_path)
    file_path = resource_path(cinter.commandString)
    if "?" in file_path:
       file_path = file_path.split("?")[0]
    print_log(file_path)
    if os.path.exists(file_path) == False:

      if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
        cinter.httpRequest.send_response(404)
        cinter.httpRequest.send_header("Content-type", "text/plain")
        cinter.httpRequest.end_headers()
        data = bytes(cinter.commandString, 'utf-8')
        cinter.httpRequest.wfile.write(data)
      return cinter

    file_extension = pathlib.Path(file_path).suffix
    # print_log("File Extension: ", file_extension)
    mime = mimetypes.MimeTypes()
    # print_log("mime: ", mime)
    # print_log("cinter.commandString: ", cinter.commandString)
    # url = urllib.pathname2url(pathlib.Path(cinter.commandString))
    # print_log("URL: ", url)
    # print_log("Mime Type: ", mimeType[0])
      
    if file_extension == ".glb":
      mimeType = "model/gltf-binary"
    elif file_extension == ".css":
      mimeType = "text/css"
    elif file_extension == ".ttf":
      mimeType = "font/ttf"
    elif file_extension == ".eot":
      mimeType = "font/eot"
    elif file_extension == ".otf":
      mimeType = "font/otf"
    elif file_extension == ".woff":
      mimeType = "font/woff"
    elif file_extension == ".woff2":
      mimeType = "text/woff2"
    elif file_extension == ".gltf":
      mimeType = "model/gltf"
    elif file_extension == ".pff":
      mimeType = "image/zoom"
    elif file_extension == ".webmanifest":
      mimeType = "application/manifest+json"
    elif file_extension == ".zip":
      mimeType = "application/x-zip"

    else:
      mime_guesses = mime.guess_type(file_path, strict=False)
      if len(mime_guesses) == 0:
        mimeType = 'application/octet-stream'
      else:
        mimeType = mime_guesses[0]
    
    range_header = cinter.httpRequest.headers.get('Range')
    file_size = os.path.getsize(file_path)

    if range_header:
        try:
            # Parse the Range header (e.g., 'bytes=0-100')
            # print_log("Sending file + " + file_path + " , '" + mimeType + "' , " + range_header)
            range_spec = range_header.split('=')[1]
            start_str, end_str = range_spec.split('-')
            start = int(start_str)
            requested_end = int(end_str) if end_str else file_size - 1
            print_log(f"Byte range: {range_header}")

            if start < 0 or requested_end < start or start >= file_size:
                cinter.httpRequest.send_response(416)
                cinter.httpRequest.send_header('Content-Range', f'bytes */{file_size}')
                cinter.httpRequest.end_headers()
                return

            # HTTP byte ranges may legally request beyond EOF. Serve the
            # available suffix instead of rejecting small cards whose initial
            # read requests the standard 512 KB window.
            end = min(requested_end, file_size - 1)

            if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
              cinter.httpRequest.send_response(206)
              cinter.httpRequest.send_header('Content-Type', mimeType) # Adjust content type
              cinter.httpRequest.send_header('Accept-Ranges', 'bytes')
              cinter.httpRequest.send_header('Content-Range', f'bytes {start}-{end}/{file_size}')
              cinter.httpRequest.send_header('Content-Length', str(end - start + 1))
              cinter.httpRequest.end_headers()

              with open(file_path, 'rb') as f:
                  f.seek(start)
                  cinter.httpRequest.wfile.write(f.read(end - start + 1))

        except ValueError:
            cinter.httpRequest.send_error(400, "Invalid Range header")
            return
    else:
      # try to reduce weird pauses
      try:
           cinter.httpRequest.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
      except OSError:
          pass
      
      # print_log("Sending file + " + file_path + " , '" + mimeType + "'")

      if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
        cinter.httpRequest.send_response(200)
        cinter.httpRequest.send_header("Content-type", mimeType)
        cinter.httpRequest.send_header("Content-Length", str(file_size))
        cinter.httpRequest.send_header('Accept-Ranges', 'bytes')
        # cinter.httpRequest.send_header("Content-Disposition", f'attachment; filename="{os.path.basename(file_path)}"')
        cinter.httpRequest.send_header("Cache-Control", "no-cache")       # or adjust as needed
        # cinter.httpRequest.send_header("Connection", "keep-alive")
        cinter.httpRequest.end_headers()
        # Stream the file out in chunks
        CHUNK_SIZE = 65536
        try:
            with Path(file_path).open("rb") as f:
                while True:
                    chunk = f.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    try:
                        # print_log("Writing file + " + file_path + " , '" + mimeType + "'")
                        cinter.httpRequest.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        # Browser bailed out mid-download; just stop sending
                        print_log("FAILED Writing file + " + file_path + " , '" + mimeType + "'")
                        break
                    # optional: flush for interactive clients; usually not needed
                f.close()
        except BrokenPipeError:
            # Client disconnected mid-transfer; just ignore
            print_log("BROKEN PIPE Writing file + " + file_path + " , '" + mimeType + "'")
            pass
        except ConnectionResetError:
            # Also common when client aborts
            print_log("CLIENT ABORT Writing file + " + file_path + " , '" + mimeType + "'")
            pass
        # cinter.httpRequest.wfile.write(data)
        
        cinter.httpRequest.wfile.flush()
        # print_log("Sent file + " + file_path + " , '" + mimeType + "'")

  except Exception:

    if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
      cinter.httpRequest.send_response(404)
      cinter.httpRequest.send_header("Content-type", "text/plain")
      cinter.httpRequest.end_headers()
      data = bytes(cinter.commandString, 'utf-8')
      cinter.httpRequest.wfile.write(data)
      cinter.httpRequest.wfile.flush()
  return cinter
  


async def openFolder(cinter):
  try:
    import os
    
    folder = cinter.commandString.split("?")[1]
    if folder == "Models":
      folder = os.path.join("AI",folder)

    folder_path = os.path.realpath(os.path.join(cinterforgeDocumentsPath(),folder))
    print_log(folder_path)
    # os.startfile(folder_path)
    os.system(f"open '{folder_path}'")
    # print_log("Sending file + " + file_path + " , '" + mimeType + "'")

    if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
      cinter.httpRequest.send_response(200)
      cinter.httpRequest.send_header("Content-type", "text/plain")
      cinter.httpRequest.end_headers()
      cinter.httpRequest.wfile.write(bytes(data))

  except Exception:

    if hasattr(cinter,"httpRequest")  and cinter.httpRequest is not None:
      cinter.httpRequest.send_response(404)
      cinter.httpRequest.send_header("Content-type", "text/plain")
      cinter.httpRequest.end_headers()
      data = bytes(cinter.commandString, 'utf-8')
      cinter.httpRequest.wfile.write(data)
  return cinter


async def initializeServer(cinter):
  import json
  from pathlib import Path
  from datetime import datetime
  import shutil
  import socket
  global gCinter
  gCinter = cinter
  app_host = "Unknown"
  if "app_mode.json?" in cinter.commandString:
    offset = cinter.commandString.find("?") + 1 + len("mode=")
    app_host = urllib.parse.unquote(cinter.commandString[offset:])

  print_log("initializeServer Host = " + app_host)
  separator = "/"
  if sys.platform.startswith("win"):
    separator = "\\"
    
  # models_src_path = os.path.realpath(resource_path("../../Models/"))
  source_checkout_root = _cinterforgeSourceCheckoutRootPath(os.path.dirname(os.path.realpath(__file__)), cinterforgeAppRootPath(), os.getcwd())
  production_packaged_build = not bool(source_checkout_root)
  if _cinterforgeIsDebugStorageMode():
    psd_src_path = cinterforgeTemplateSourcePath() + separator
    print_log("psd_src_path = " + psd_src_path)
  else:
    print_log("[CinterForgeStorage] Release/Production startup skips editable template-source lookup")
  placeholder_image_path = os.path.realpath(resource_path("Assets/Images/ArtworkPlaceHolder.png"))
  templates_dest_path = os.path.realpath(cinterforgeTemplatesPath()) + separator
  print_log("templates_dest_path = " + templates_dest_path)
  if production_packaged_build:
    cinterforge_log_once("[CinterForgeStorage] production templates are bundled immutable resources; startup will not generate/prune Templates")
  # models_dest_path = os.path.realpath(cinterforgeDLCInstallPath()) + "/"
  src_json_dir_contents = []
  # src_models_dir_contents = []
  psd_dir_contents = []

  # Template/plugin cards are generated at build time by
  # cinter/build_cinterforge/assets/generate_build_assets.py. Startup must not export
  # PSDs, rewrite Builds/Templates, or prune generated template cards; doing that
  # here makes production/debug behavior depend on first-launch timing and hides
  # missing build assets until runtime.
  if try_import("cintermsg") or "CinterForgeServer" in str(Path(__file__)):
    # Build asset metadata is generated with the DLC runtime/depot content so
    # setup/build validation reads the same tree that Steam DLC packaging uses.
    # Source builds write this during setup/build. Production builds may also
    # receive it from the base app depot or a Steam DLC depot, but production
    # must not try to regenerate it from missing PSD/source inputs at startup.
    manifest_path = os.path.join(cinterforgeInstallStorageRootPath(), "DLC", "Manifests", "build_asset_manifest.json")
    if os.path.isfile(manifest_path):
      print_log(f"[CinterForgeBuildAssets] build-time asset manifest available: {manifest_path}")
    elif production_packaged_build:
      print_log(f"[CinterForgeBuildAssets] build-time asset manifest not installed: {manifest_path}. Production will rely on installed Steam DLC folders until a depot supplies this manifest.")
    else:
      print_log(f"[CinterForgeBuildAssets] build-time asset manifest missing: {manifest_path}. Run build_cinterforge/assets/generate_build_assets.py or ./Cinter build.")

  app_mode_src_path = resource_path("Code/Workspaces/app_mode.json")

  print(f"app_mode_src_path: {app_mode_src_path}")
  in_file = open(app_mode_src_path, "rb")
  data = in_file.read()
  in_file.close()
  parsed_data = json.loads(data)
  # Expose the native storage/build configuration to the web UI.  Internal is
  # an app mode, not a build configuration; Debug-only UI must key from this.
  parsed_data["build_mode"] = _cinterforgeBuildMode()

  #If we are in Photoshop or Desktop, lock down UI
  if app_host == "Mobile":
    parsed_data["app_mode"] = "Mobile"
    parsed_data["default_workspace"] = "ViewAR"
    parsed_data["workspace_buttons"] = False
    parsed_data["status_bar"] = True
    parsed_data["help_button"] = False
  elif try_import("cintermsg"):
    parsed_data["app_mode"] = "Internal"
    parsed_data["default_workspace"] = "Collection"
    parsed_data["workspace_buttons"] = True
    parsed_data["status_bar"] = True
    parsed_data["help_button"] = True
  elif app_host == "Photoshop":
    parsed_data["app_mode"] = "Photoshop"
    parsed_data["default_workspace"] = "Plugin"
    parsed_data["workspace_buttons"] = False
    parsed_data["status_bar"] = False
    parsed_data["help_button"] = False
  elif app_host == "Desktop":
    parsed_data["app_mode"] = "Desktop"
    parsed_data["default_workspace"] = "Collection"
    parsed_data["workspace_buttons"] = True
    parsed_data["status_bar"] = True
    parsed_data["help_button"] = False
  
  # Add current user info to return data
  parsed_data["machine_name"] = strip_dot_local_machine_name(socket.gethostname())
  print(f"cinter.machineName: {parsed_data['machine_name']}")
  cinter.machineName = parsed_data["machine_name"]
  try:
    (persona_name, steam_id_64, steam_id_short, stead_id_hashed) = get_current_steam_id()
    print(f"Steam User: {persona_name}")
    parsed_data["steam_user"] = persona_name
    parsed_data["steam_display_name"] = persona_name
    parsed_data["steam_name"] = persona_name
    parsed_data["steam_id_64"] = steam_id_64
    parsed_data["steam_id"] = steam_id_short
    parsed_data["steam_id_hashed"] = stead_id_hashed
  except Exception as e:
    parsed_data["steam_user"] = socket.gethostname()
    parsed_data["steam_display_name"] = parsed_data["steam_user"]
    parsed_data["steam_name"] = parsed_data["steam_user"]
    parsed_data["steam_id_64"] = 0
    parsed_data["steam_id"] = 0
    parsed_data["steam_id_hashed"] = ensure_six_characters(parsed_data["machine_name"])
    print(f"Steam Error: {e}")
  cinter.steam_user = parsed_data.get("steam_user", "")
  cinter.steamUser = parsed_data.get("steam_user", "")
  cinter.steam_user_name = parsed_data.get("steam_user", "")
  cinter.steam_display_name = parsed_data.get("steam_display_name", parsed_data.get("steam_user", ""))
  cinter.steamDisplayName = parsed_data.get("steam_display_name", parsed_data.get("steam_user", ""))
  cinter.steam_name = parsed_data.get("steam_name", parsed_data.get("steam_display_name", parsed_data.get("steam_user", "")))
  cinter.steamName = parsed_data.get("steam_name", parsed_data.get("steam_display_name", parsed_data.get("steam_user", "")))
  cinter.steam_id_hashed = parsed_data["steam_id_hashed"]
  cinter.steamIdHashed = parsed_data["steam_id_hashed"]
  cinter.steam_id_hash = parsed_data["steam_id_hashed"]
  cinter.gMachineNameHashed = parsed_data["steam_id_hashed"]
  cinterforge_set_session_publisher_id(parsed_data["steam_id_hashed"])
  cinterforge_set_session_publisher_display_name(parsed_data.get("steam_display_name") or parsed_data.get("steam_name") or parsed_data.get("steam_user") or parsed_data.get("machine_name") or "User")


  try:
    print(f"save_cinter: {cinterforgeDocumentsPath()}")
    save_cinter(cinter, cinterforgeDocumentsPath())

    last_uci = get_last_loaded_card()
    parsed_data['last_loaded_card'] = last_uci
    # Compatibility during the browser transition; both fields carry the same type-agnostic UCI.
    parsed_data['last_control_card'] = last_uci
    print(f"last_loaded_card: {parsed_data['last_loaded_card']}")


    now = datetime.now()
    folder_name = now.strftime("%Y%m%d")
    todays_folder_path = os.path.join(cinterforgeControlCardsPath(),folder_name)
    todays_folder_exists = os.path.exists(todays_folder_path)
    next_control_card = peek_next_control_card_uci(cinter, now)

    print(f"todays_folder_exists : {todays_folder_exists}")

    parsed_data["current_number"] = next_control_card["current_number"]
    parsed_data["next_number"] = next_control_card["next_number"]
    parsed_data["next_control_card_uci"] = next_control_card["uci"]
    print(f"current_number : {parsed_data['current_number']}")
    try:
      save_cinter(cinter, cinterforgeDocumentsPath())
    except Exception as save_error:
      print_log(f"save_cinter after UCI allocation failed: {save_error}")

  except Exception as e:
    print_log(f"Error with card folder scale {e}")
    
  if platform.system() == "Darwin":
    (mac_ver, mac_build, mac_name) = platform.mac_ver()
    parsed_data["platform"] = "macOS " + mac_name + " " + mac_ver
  elif has_nvidia_gpu():
    print(f"has_nvidia_gpu: {platform.system()}")
    parsed_data["platform"] = platform.system() + " NVidia"
  else:
    parsed_data["platform"] = platform.system()
  print(f"platform: {parsed_data['platform']}")
  
  template_dir = os.path.realpath(cinterforgeTemplatesPath())
  current_templates = []
  if os.path.isdir(template_dir):
    # Prefer reading descriptors from embedded card JPGs (zero on-disk template folders)
    jpg_names = [item for item in os.listdir(template_dir) if not item.startswith('.') and item.lower().endswith('.jpg')]
    jpg_names.sort()
    index = 0
    for jpg in jpg_names:
      try:
        card_path = os.path.join(template_dir, jpg)
        # Parse embedded JSON blobs from the card (card_json, template_json, asset_list, ...)
        try:
          from cinter.io.CinterUCI import get_cached_embedded_json_blobs as _parse_embedded_json_blobs_from_card
          blobs = _parse_embedded_json_blobs_from_card(card_path)
        except Exception:
          blobs = {}
        if _cinterforge_is_pack_or_mod_listing_card(card_path, blobs):
          print_log(f"[CinterForgeStorage] skipped non-template card from runtime Templates: {card_path}")
          continue
        template_json = blobs.get('template_json') or blobs.get('template') or {}
        # Derive template name
        template_name = Path(jpg).stem
        if isinstance(template_json, dict):
          embedded_template_name = template_json.get('template_name') or template_json.get('template_id') or template_json.get('templateId') or template_json.get('id')
          if embedded_template_name:
            template_name = str(embedded_template_name)

        # Build a minimal descriptor using existing infer logic
        try:
          plugin_meta = infer_template_plugin_metadata(template_name, index, (template_json.get('kind') if isinstance(template_json, dict) else ''))
        except Exception:
          plugin_meta = infer_template_plugin_metadata(template_name, index, '')

        descriptor = {
          'id': str((template_json.get('id') if isinstance(template_json, dict) else template_name) or template_name),
          'name': template_name,
          'title': (template_json.get('title') if isinstance(template_json, dict) else template_name) or template_name,
          'uci': (template_json.get('uci') if isinstance(template_json, dict) else None),
          'source_image_uri': (template_json.get('source_image_uri') if isinstance(template_json, dict) else jpg) or jpg,
          'template_card_uri': (template_json.get('template_card_uri') if isinstance(template_json, dict) else jpg) or jpg,
          'pluginType': plugin_meta.get('pluginType'),
          'cardType': plugin_meta.get('cardType'),
          'kind': plugin_meta.get('kind'),
          'workspaceRoles': plugin_meta.get('workspaceRoles'),
          'aliases': plugin_meta.get('aliases')
        }
        current_templates.append(descriptor)
        index += 1
      except Exception as e:
        print_log(f"Failed to load template descriptor from card {jpg}: {e}")
        continue
  parsed_data["templates"] = current_templates

  json_string = json.dumps(parsed_data)
  template_count = len(current_templates)
  print(f"Server Initialized: app_mode={parsed_data.get('app_mode', '')} templates={template_count}")
  if hasattr(cinter,"httpRequest") and cinter.httpRequest is not None:
    print(f"Server Responding via http: templates={template_count}")
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "text/json")
    cinter.httpRequest.end_headers()
    cinter.httpRequest.wfile.write(bytes(json_string, "utf-8"))

  if hasattr(cinter, "bridge"):
    print(f"Server Responding via bridge: templates={template_count}")
    cinter.bridge.update({"ok": True, "mime": "text/json", "text": json_string})
  print(f"Server Initializion complete!")
  return json_string



def download(url, path, dtype):
    # os.makedirs(os.path.dirname(path), exist_ok=True)
    # r = requests.get(url)
    # with open(path, "wb") as f:
    #     f.write(r.content)
    print_log("download: " + url + path)


# Create a class that inherits from tqdm and uses the Streamlit progress bar
def cinterforgeDocumentsPath():
    # CinterForge runtime state lives in the product storage root.
    # Debug/OpenSource: <Cinter>/../Builds
    # Steam production: folder beside the application.
    # Do not write runtime state to ~/Library/Application Support/CinterForge.
    return cinterforgeInstallStorageRootPath()



   
def cinterforgeBuildsRootPath(repo_root=None):
  from cinter.io.CinterIO import cinterforgeBuildsRootPath as resolve
  return resolve(repo_root)


def cinterforgeSourceRootPath(repo_root=None):
  from cinter.io.CinterIO import cinterforgeSourceRootPath as resolve
  return resolve(repo_root)


def cinterforgeSiblingRepoPath(name, repo_root=None):
  from cinter.io.CinterIO import cinterforgeSiblingRepoPath as resolve
  return resolve(name, repo_root)


def cinterforgeWebsiteRootPath():
  """Resolve the website independently of mutable Steam installation data.

  Debug serves Hugo's live output in the sibling Builds directory. Release
  serves only the copy packaged inside the application resources.
  """
  if _cinterforgeBuildMode() == "Debug":
    builds_root = _cinterforge_env_path("CINTERFORGE_STORAGE_ROOT", "CINTERFORGE_INSTALL_STORAGE_ROOT")
    if not builds_root:
      raise RuntimeError("Debug website root requires CINTERFORGE_STORAGE_ROOT from the native host")
    return os.path.join(builds_root, "websites", "dev")

  return os.path.join(cinterforgeAppRootPath(), "websites", "dev")


def cinterforgeAppRootPath():
  """Locate immutable application resources, never Steam mutable storage."""
  folder_path = os.path.dirname(os.path.realpath(__file__))

  if _cinterforgeBuildMode() == "Debug":
    builds_root = _cinterforge_env_path("CINTERFORGE_STORAGE_ROOT", "CINTERFORGE_INSTALL_STORAGE_ROOT")
    if not builds_root:
      raise RuntimeError("Debug application root requires CINTERFORGE_STORAGE_ROOT from the native host")
    return builds_root

  # Release Python is packaged under Contents/Resources/python/... on macOS.
  # Locate the bundled site rather than deriving it from the Steam data root.
  runtime_path = Path(folder_path)
  for candidate in [runtime_path] + list(runtime_path.parents):
    if (candidate / "websites" / "dev" / "index.html").is_file():
      return os.path.realpath(str(candidate))

  raise RuntimeError(
    "Release website missing from application resources: "
    "expected websites/dev/index.html under packaged runtime "
    f"starting at {folder_path}"
  )


def _cinterforgeFindRepoRootFromRuntimePath(runtime_path, marker_name):
  """Return the nearest parent that contains marker_name, or None.

  This is intentionally used only for developer layouts.  It lets local Debug
  and local staged Release resolve the repo root without hardcoding how many
  directory levels exist between python/app/cinter/io and the checkout root.
  """
  try:
    p = Path(os.path.realpath(runtime_path))
    for parent in [p] + list(p.parents):
      if (parent / marker_name).exists():
        return str(parent)
  except Exception:
    pass
  return None


def _cinterforgeSourceCheckoutRootPath(*starts):
  """Return the source checkout's CinterForge folder, or "".

  This only locates the checkout.  It no longer decides Release storage.
  Debug uses this root for <Cinter>/../Builds.  Release/Production uses
  the Steam API-derived install storage root even when launched from Xcode
  inside the source tree.
  """
  candidates = []
  for start in starts:
    if start:
      candidates.append(start)
  candidates.extend([
    os.path.realpath(os.path.dirname(__file__)),
    os.path.realpath(cinterforgeAppRootPath()) if 'cinterforgeAppRootPath' in globals() else "",
    os.getcwd(),
  ])

  seen = set()
  for start in candidates:
    if not start:
      continue
    try:
      p = Path(os.path.realpath(str(start)))
      if p.is_file():
        p = p.parent
      for parent in [p] + list(p.parents):
        key = os.path.normcase(str(parent))
        if key in seen:
          continue
        seen.add(key)

        # Direct CinterForge checkout root.
        if (parent / "CinterForgePlugins" / "Templates").is_dir():
          return str(parent)

        # Top-level Cinter checkout root.
        cf = parent / "CinterForge"
        if (cf / "CinterForgePlugins" / "Templates").is_dir():
          return str(cf)

        # CinterSteam sibling under top-level Cinter checkout.
        if parent.name == "CinterSteam":
          cf = parent.parent / "CinterForge"
          if (cf / "CinterForgePlugins" / "Templates").is_dir():
            return str(cf)

        # Useful even when template sources have not been checked out/copied yet.
        if parent.name == "Cinter" and (parent / "CinterSteam").exists() and (parent / "CinterForge").exists():
          return str(parent / "CinterForge")
    except Exception:
      continue

  return ""


def _cinterforgeBundledResourceRootPath():
  """Return the app resource root for bundled immutable resources.

  macOS app:    CinterForge.app/Contents/Resources
  Windows app:  folder beside the executable / staged resources
  """
  return os.path.realpath(cinterforgeAppRootPath())


def _unique_existing_ordered_paths(paths):
  out = []
  seen = set()
  for path in paths:
    if not path:
      continue
    try:
      real = os.path.realpath(str(path))
    except Exception:
      continue
    key = os.path.normcase(real)
    if key in seen:
      continue
    seen.add(key)
    out.append(real)
  return out


def _cinterforgeBuildMode() -> str:
  """Return the native build behavior requested by the host app.

  CinterForge now has only two storage behaviors:
    Debug   -> external sibling Builds/
    Release -> Production/Steam install storage

  The C++ launcher sets CINTERFORGE_BUILD_MODE before Python starts.  Keep a
  conservative environment fallback for scripts/tests, but do not infer Release
  from the presence of a source checkout.  Local Xcode Release builds can still
  sit under the Cinter checkout while they use the real Steam DLC installation.
  """
  raw = (
    os.environ.get("CINTERFORGE_BUILD_MODE")
    or os.environ.get("CINTERFORGE_CONFIGURATION")
    or os.environ.get("CONFIGURATION")
    or ""
  ).strip().lower()
  if raw in ("debug", "development", "dev", "opensource", "open_source"):
    return "Debug"
  if raw in ("release", "production", "prod", "shipping"):
    return "Release"

  # Standalone source scripts normally run from CinterForgeServer/cinter and do
  # not have the native launcher environment.  Treat only those direct source
  # runs as Debug.  A packaged app without an explicit mode is Release.
  runtime = os.path.realpath(os.path.dirname(__file__)).replace("\\", "/")
  if "/CinterForgeServer/cinter/" in runtime or runtime.endswith("/CinterForgeServer/cinter/io"):
    return "Debug"
  return "Release"


def _cinterforgeIsDebugStorageMode() -> bool:
  return _cinterforgeBuildMode() == "Debug"


def _cinterforge_env_path(*names: str) -> str:
  for name in names:
    value = os.environ.get(name, "").strip()
    if value:
      return os.path.realpath(os.path.expanduser(value))
  return ""


def _cinterforgeProductionStorageRootFromAppLayout(app_root: str) -> str:
  """Fallback production storage root when the native host did not set one.

  Release/Production should normally be driven by SteamApps()->GetAppInstallDir
  in C++ and passed to Python through CINTERFORGE_INSTALL_STORAGE_ROOT.  This
  fallback exists for installed-app diagnostics only; it refuses DerivedData so a
  local Release build cannot silently use Xcode build output as storage.
  """
  real_app_root = os.path.realpath(str(app_root or ""))
  lowered = real_app_root.replace("\\", "/").lower()
  if "deriveddata" in lowered or "/build/products/" in lowered:
    return ""

  if sys.platform == "darwin":
    install_root = _cinterforgeMacOSBundleInstallRoot(real_app_root)
    if install_root:
      return os.path.realpath(os.path.join(install_root, "CinterForge"))
  if sys.platform.startswith("win"):
    return os.path.realpath(os.path.join(real_app_root, "CinterForge"))
  return ""


def _cinterforgeLogStorageRoots(storage_root: str, source_root: str = "") -> None:
  try:
    mode = _cinterforgeBuildMode()
    resource_root = _cinterforgeBundledResourceRootPath()
    cinterforge_log_once(f"[CinterForgeStorage] build mode: {mode}")
    cinterforge_log_once(f"[CinterForgeStorage] app bundle resources root: {resource_root}")
    if source_root:
      cinterforge_log_once(f"[CinterForgeStorage] source checkout root: {source_root}")
    cinterforge_log_once(f"[CinterForgeStorage] active storage root: {storage_root}")
    cinterforge_log_once(f"[CinterForgeStorage] DLC Models root: {os.path.join(storage_root, 'DLC', 'Models')}")
    cinterforge_log_once(f"[CinterForgeStorage] DLC PlugIns root: {os.path.join(storage_root, 'DLC', 'PlugIns')}")
    cinterforge_log_once(f"[CinterForgeStorage] DLC Packs root: {os.path.join(storage_root, 'DLC', 'PlugIns', 'Packs')}")
    cinterforge_log_once(f"[CinterForgeStorage] DLC Templates root: {os.path.join(storage_root, 'DLC', 'PlugIns', 'Templates')}")
  except Exception:
    pass


def _add_template_source_candidates(candidates, base_path):
  if not base_path:
    return
  try:
    base = os.path.realpath(str(base_path))
  except Exception:
    return

  candidates.extend([
    os.path.join(base, "CinterForgePlugins", "Templates"),
    os.path.join(base, "CinterSteam", "CinterForgePlugins", "Templates"),
    os.path.join(base, "CinterForge", "CinterForgePlugins", "Templates"),
  ])


def cinterforgeTemplateSourcePath():
  """Return editable template source folder for Debug/source builds only.

  Release is Production now.  Even when the Release app is launched from Xcode
  inside the source tree, templates used by the runtime must come from the
  installed DLC/PlugIns materialization, not from CinterForgePlugins/Templates.
  """
  if _cinterforgeIsDebugStorageMode():
    source_root = _cinterforgeSourceCheckoutRootPath(os.path.dirname(os.path.realpath(__file__)), cinterforgeAppRootPath(), os.getcwd())
    if source_root:
      path = os.path.realpath(os.path.join(source_root, "CinterForgePlugins", "Templates"))
      cinterforge_log_once("[CinterForgeStorage] template source root: " + path)
      return path

  fallback = os.path.realpath(os.path.join(cinterforgeInstallStorageRootPath(), "__NO_TEMPLATE_SOURCES_IN_RELEASE__"))
  cinterforge_log_once("[CinterForgeStorage] release/production build has no template source root: " + fallback)
  return fallback

def _cinterforgeMacOSBundleInstallRoot(app_root):
  """Return the folder beside CinterForge.app for macOS packaged app layouts.

  In Steam/packaged macOS builds, cinterforgeAppRootPath() resolves to:
    <install>/CinterForge.app/Contents/Resources

  The DLC/model folders are not inside Contents/Resources.  They live beside
  the .app bundle in the Steam install folder:
    <install>/SDXL Base/...

  Keep this explicit and local to CinterRuntime.  Runtime code should call
  cinterforgeDLCAssetPath() and should not guess alternate roots.
  """
  try:
    p = Path(os.path.realpath(str(app_root)))
    for parent in [p] + list(p.parents):
      if parent.name.endswith('.app'):
        return os.path.realpath(str(parent.parent))
  except Exception:
    pass
  return ""


def _cinterforgePreferDLCsFolder(parent_path):
  dlcs = os.path.realpath(os.path.join(parent_path, "DLCs"))
  if os.path.isdir(dlcs):
    return dlcs
  return os.path.realpath(os.path.join(parent_path, "DLC"))

def cinterforgeDLCInstallPath():
  # Model DLCs live under the canonical DLC/Models folder.
  #   Source:     <Cinter>/../Builds/DLC/Models/<DLC>/...
  #   Production: <install>/DLC/Models/<DLC>/...
  # Packs and PlugIns are sibling DLC roots and are not model DLCs.
  return os.path.realpath(os.path.join(cinterforgeInstallStorageRootPath(), "DLC", "Models"))


def cinterforgeInstallStorageRootPath():
  """Return the mutable product storage root.

  Debug:
    <Cinter>/../Builds

  Release/Production:
    <SteamAppInstallDir>/CinterForge

  The Release/Production root is supplied by the native host after asking the
  Steam API for the active app install directory.  This lets local Xcode/Visual
  Studio Release builds exercise the same DLC install/uninstall paths as the
  installed Steam app.
  """
  runtime_path = os.path.dirname(os.path.realpath(__file__))
  app_root = cinterforgeAppRootPath()
  mode = _cinterforgeBuildMode()

  explicit_root = _cinterforge_env_path("CINTERFORGE_INSTALL_STORAGE_ROOT", "CINTERFORGE_STORAGE_ROOT")
  if explicit_root:
    _cinterforgeLogStorageRoots(explicit_root)
    cinterforge_log_once("[CinterForgeStorage] storage root supplied by native host/env: " + explicit_root)
    return explicit_root

  source_root = _cinterforgeSourceCheckoutRootPath(runtime_path, app_root, os.getcwd())
  if mode == "Debug":
    if source_root:
      storage_root = os.path.realpath(os.path.join(source_root, "..", "..", "Builds"))
      _cinterforgeLogStorageRoots(storage_root, source_root)
      cinterforge_log_once("[CinterForgeStorage] Debug source checkout storage root: " + storage_root)
      return storage_root
    cinterforge_fail("Debug build could not locate external <Cinter>/../Builds storage root")

  # Release always uses the Steam-derived inner CinterForge storage root.
  # No bundle-layout inference and no fallback into Debug Builds.
  cinterforge_fail(
    "Release/Production storage root missing. The native host must set "
    "CINTERFORGE_INSTALL_STORAGE_ROOT from SteamApps()->GetAppInstallDir(appid) + '/CinterForge'. "
    f"app_root={app_root}"
  )

def cinterforgeDLCAssetPath(relative_path):
  raw = str(relative_path or "").strip()
  if not raw:
    return ""

  p = Path(raw).expanduser()
  if p.is_absolute():
    resolved = os.path.realpath(str(p))
    models_root = os.path.realpath(cinterforgeDLCInstallPath())
    try:
      common = os.path.commonpath([models_root, resolved])
    except Exception:
      common = ""
    if common != models_root:
      cinterforge_fail(f"absolute model/DLC path is outside canonical Models root: {resolved}")
    return resolved

  normalized = raw.replace("\\", "/").lstrip("/")
  parts = [part for part in normalized.split("/") if part]
  if not parts:
    return cinterforgeDLCInstallPath()
  return os.path.realpath(os.path.join(cinterforgeDLCInstallPath(), *parts))


def cinterforgeRuntimeAssetPath(relative_path, must_exist=False):
  """Resolve a runtime asset/card reference through the canonical CinterForge roots.

  This is the single Python-side resolver for browser-visible runtime content.
  Browser clients request files through CinterHTTP's /cinter/file endpoint,
  which delegates all path decisions here instead of duplicating
  Debug/Release storage rules.

  Accepted refs are runtime-shaped strings such as:
    Builds/DLC/PlugIns/Packs/<card>.jpg
    Builds/DLC/Packs/MODS/<card>.jpg
    DLC/PlugIns/Packs/<card>.jpg
    DLC/Packs/MODS/<card>.jpg

  Debug resolves Builds/... under the external sibling Builds root.
  Release resolves mutable DLC content under the Steam install storage root and
  immutable bundled card art under the app Resources root.
  """
  raw = str(relative_path or "").strip()
  if not raw:
    return ""

  # Runtime reads accept repo: and documents: refs.  Automation-only
  # build_cinterforge: and cwd: refs must stay on /automation/file so staged
  # automation assets keep their existing resolver and allow-list behavior.
  lowered = raw.lower()
  ref_prefix = ""
  for prefix in ("repo:", "documents:", "build_cinterforge:", "cwd:"):
    if lowered.startswith(prefix):
      ref_prefix = prefix[:-1]
      raw = raw[len(prefix):]
      break
  if ref_prefix in ("build_cinterforge", "cwd"):
    return ""

  p = Path(raw).expanduser()
  if p.is_absolute():
    resolved = os.path.realpath(str(p))
    allowed_roots = _unique_existing_ordered_paths([
      cinterforgeInstallStorageRootPath(),
      _cinterforgeBundledResourceRootPath(),
      _cinterforgeSourceCheckoutRootPath(os.path.dirname(os.path.realpath(__file__)), cinterforgeAppRootPath(), os.getcwd()),
    ])
    for root in allowed_roots:
      try:
        if os.path.commonpath([root, resolved]) == root:
          if (not must_exist) or os.path.exists(resolved):
            return resolved
      except Exception:
        continue
    if must_exist:
      return ""
    cinterforge_fail(f"runtime asset path is outside CinterForge runtime roots: {resolved}")

  normalized = raw.replace("\\", "/").lstrip("/")
  while normalized.startswith("./"):
    normalized = normalized[2:]
  if not normalized:
    return ""

  # A documents: ref is resolved only inside the canonical Documents root.
  # It must never fall through to Builds, app resources, or the source tree.
  if ref_prefix == "documents":
    documents_root = os.path.realpath(cinterforgeDocumentsPath())
    candidate = os.path.realpath(os.path.join(documents_root, *[part for part in normalized.split("/") if part]))
    try:
      if os.path.commonpath([documents_root, candidate]) != documents_root:
        return ""
    except Exception:
      return ""
    if must_exist and not os.path.exists(candidate):
      return ""
    return candidate

  # Convert repo-era Build refs to product runtime refs.  The storage root is
  # already <...>/Builds in Debug and <Steam>/CinterForge in Release, so only
  # the content below Builds is appended there.
  storage_rel = normalized
  if storage_rel.lower().startswith("builds/"):
    storage_rel = storage_rel[len("Builds/"):]

  candidates = []
  storage_root = os.path.realpath(cinterforgeInstallStorageRootPath())
  resources_root = os.path.realpath(_cinterforgeBundledResourceRootPath())
  source_root = _cinterforgeSourceCheckoutRootPath(os.path.dirname(os.path.realpath(__file__)), cinterforgeAppRootPath(), os.getcwd())

  if storage_rel:
    candidates.append(os.path.realpath(os.path.join(storage_root, *[part for part in storage_rel.split("/") if part])))

  # Immutable resource cards may be bundled beside websites/dev as DLC/..., not
  # copied into the mutable Steam storage tree.  This is the Release location for
  # MOD card faces consumed by Hugo/app packaging.
  resource_rel = storage_rel
  if resource_rel.lower().startswith("cinterforge/"):
    resource_rel = resource_rel[len("CinterForge/"):]
  if resource_rel:
    resource_parts = [part for part in resource_rel.split("/") if part]
    candidates.append(os.path.realpath(os.path.join(resources_root, *resource_parts)))
    # Some bundle steps copy the authored immutable resources under an explicit
    # CinterForge/ prefix while Debug and the source tree keep them at the
    # resource root.  Treat both as the same runtime ref so MOD card faces do
    # not fall through to model showcase/hero images in Release.
    candidates.append(os.path.realpath(os.path.join(resources_root, "CinterForge", *resource_parts)))

  # Developer/source fallback for tools that run without native env.  This is
  # last so Release cannot accidentally prefer source Builds over Steam storage.
  if source_root:
    source_rel = normalized
    candidates.append(os.path.realpath(os.path.join(source_root, *[part for part in source_rel.split("/") if part])))
    # AppBundleResources_CinterForge is the source-side package input for
    # immutable bundled cards such as DLC/Packs/MODS/*.jpg.  Runtime refs should
    # still be written as Builds/DLC/... or DLC/...; this fallback only lets the
    # central resolver find the authored card when running tools from a checkout.
    if resource_rel:
      candidates.append(os.path.realpath(os.path.join(source_root, "AppBundleResources_CinterForge", *resource_parts)))

  candidates = _unique_existing_ordered_paths(candidates)
  allowed_roots = _unique_existing_ordered_paths([storage_root, resources_root, source_root])
  safe_candidates = []
  for candidate in candidates:
    allowed = False
    for root in allowed_roots:
      try:
        if os.path.commonpath([root, candidate]) == root:
          allowed = True
          break
      except Exception:
        continue
    if allowed:
      safe_candidates.append(candidate)

  for candidate in safe_candidates:
    if os.path.exists(candidate):
      return candidate

  return "" if must_exist else (safe_candidates[0] if safe_candidates else "")


async def handle_runtime_file_request(request):
  """Serve a local runtime asset through CinterHTTP using CinterFileIO resolution.

  This is the generic browser file gateway.  It is intentionally owned by
  CinterHTTP/CinterFileIO rather than CinterForgeAutomation because reading Pack,
  Template, registry, and other runtime files is normal application I/O.
  """
  from aiohttp import web

  remote_url = str(request.query.get("url", "") or "").strip()
  if remote_url:
    if not remote_url.lower().startswith(("http://", "https://")):
      return web.Response(status=400, text="Unsupported remote URL", content_type="text/plain")
    try:
      import urllib.parse
      import urllib.request
      split = urllib.parse.urlsplit(remote_url)
      safe_remote_url = urllib.parse.urlunsplit((
        split.scheme,
        split.netloc,
        urllib.parse.quote(split.path, safe="/%:@!$&'()*+,;=-._~"),
        urllib.parse.quote(split.query, safe="=&%:@/?!$'()*+,;=-._~"),
        urllib.parse.quote(split.fragment, safe="/%:@?&=!$'()*+,;=-._~"),
      ))
      req = urllib.request.Request(safe_remote_url, headers={"User-Agent": "CinterForge/1.0"})
      with urllib.request.urlopen(req, timeout=30) as resp:  # nosec - user-selected runtime asset URL
        data = resp.read()
        content_type = resp.headers.get("Content-Type") or "application/octet-stream"
      if not data:
        return web.Response(status=404, text="Remote file was empty", content_type="text/plain")
      print_log(f"[CinterHTTP.File] remote file served url={safe_remote_url}")
      return web.Response(
        body=data,
        content_type=content_type.split(";")[0],
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
      )
    except Exception as exc:
      print_log(f"[CinterHTTP.File] remote fetch failed url={remote_url}: {exc!r}")
      return web.Response(status=502, text=f"Remote fetch failed: {exc}", content_type="text/plain")

  ref = str(request.query.get("ref", "") or "").strip()
  raw_path = str(request.query.get("path", "") or "").strip()
  requested = ref or raw_path
  if not requested:
    return web.Response(status=400, text="Missing ref", content_type="text/plain")

  resolved = cinterforgeRuntimeAssetPath(requested, must_exist=True)
  if not resolved or not os.path.isfile(resolved):
    print_log(f"[CinterHTTP.File] file missing ref={requested!r} resolved={resolved!r}")
    return web.Response(status=404, text="File not found", content_type="text/plain")

  content_type = mimetypes.guess_type(resolved)[0] or "application/octet-stream"
  print_log(f"[CinterHTTP.File] file served ref={requested!r} path={resolved}")
  return web.FileResponse(
    resolved,
    headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Content-Type": content_type},
  )


_CINTERFORGE_PLUGIN_TEMPLATE_SYNC_DONE = False

def _cinterforge_clean_runtime_file_stem(value, fallback="Plugin"):
  """Return a readable, filesystem-safe stem for runtime PlugIns files."""
  raw = str(value or "").strip()
  if not raw:
    raw = str(fallback or "Plugin")
  cleaned = []
  last_dash = False
  for ch in raw:
    if ch.isalnum():
      cleaned.append(ch)
      last_dash = False
    elif ch in ("-", "_", "."):
      cleaned.append(ch)
      last_dash = False
    elif ch.isspace() or ch in (":", "/", "\\", "|", "&", "+"):
      if not last_dash:
        cleaned.append("-")
        last_dash = True
    else:
      if not last_dash:
        cleaned.append("-")
        last_dash = True
  stem = "".join(cleaned).strip("-._")
  return stem or str(fallback or "Plugin")

def _cinterforge_pack_display_name(source_path, blobs):
  """Return the Pack's product/display name from embedded payload metadata."""
  card_json = blobs.get("card_json") if isinstance(blobs, dict) else None
  if isinstance(card_json, dict):
    for key in (
      "pack_title", "Title", "title", "pack_name", "name",
      "steam_app_name", "display_name", "artifact_name"
    ):
      value = str(card_json.get(key) or "").strip()
      if value:
        return value
  try:
    rel = Path(source_path).relative_to(Path(cinterforgeDLCInstallPath()))
    if rel.parts:
      return rel.parts[0]
  except Exception:
    pass
  return Path(source_path).stem

def _cinterforge_pack_metadata_from_blobs(source_path, blobs):
  """Extract canonical Pack/DLC identity from an installed payload card.

  The browser should not guess AppIDs or filesystem paths.  Launch sync owns the
  card payload, so this manifest record carries the Pack's Steam AppID, installed
  DLC folder, and stable runtime card ref forward to Collection.
  """
  if not isinstance(blobs, dict):
    blobs = {}
  sources = []
  for key in ("card_json", "package_manifest", "template_json"):
    value = blobs.get(key)
    if isinstance(value, dict):
      sources.append(value)
  metadata = {}

  def first_value(*names):
    for source in sources:
      for name in names:
        value = source.get(name)
        if value is not None and str(value).strip():
          return str(value).strip()
    return ""

  metadata["steam_app_id"] = first_value("steam_app_id", "app_id", "appid", "steamAppId", "AppID")
  metadata["app_id"] = metadata["steam_app_id"]
  metadata["appid"] = metadata["steam_app_id"]
  metadata["steam_app_name"] = first_value("steam_app_name", "steam_name", "dlc_name")
  metadata["pack_models_folder"] = first_value("pack_models_folder", "models_folder_name", "models_folder", "expected_install_path", "expectedInstallPath")
  metadata["models_folder_name"] = metadata["pack_models_folder"]
  metadata["pack_section"] = first_value("pack_section", "steam_section", "pack_type", "pack_kind", "Type")
  metadata["pack_name"] = first_value("pack_name", "name", "artifact_name")
  metadata["pack_title"] = first_value("pack_title", "Title", "title", "display_name")

  try:
    rel = Path(source_path).relative_to(Path(cinterforgeDLCInstallPath()))
    if rel.parts:
      folder_name = rel.parts[0]
      if not metadata["steam_app_name"]:
        metadata["steam_app_name"] = folder_name
      if not metadata["pack_models_folder"]:
        metadata["pack_models_folder"] = folder_name
        metadata["models_folder_name"] = folder_name
  except Exception:
    pass

  # Drop empty fields so old cards that genuinely lack identity fail loudly in
  # Collection instead of masquerading as valid install rows.
  return {k: v for k, v in metadata.items() if str(v or "").strip()}

def _cinterforge_safe_plugin_filename(source_path, blobs=None):
  """Return the stable runtime filename for a mirrored Pack payload card.

  Installed Pack payload cards live under DLC/Models/<Pack>/Cards/<card>.jpg.
  Runtime callers, generated manifests, and older Collection builds all refer to
  the Pack by that card artifact filename (for example Cinter-Smollm2Pack.jpg).
  The first PlugIns/Packs mirror used the Pack display title instead, which made
  runtime requests for DLC/PlugIns/Packs/<artifact>.jpg fail on machines that had
  installed DLC but had not run build-time automation.  Keep the user-visible
  title in the manifest, but mirror the file using the original artifact name.
  """
  source_name = Path(source_path).name
  suffix = Path(source_name).suffix or ".jpg"
  stem = Path(source_name).stem
  return _cinterforge_clean_runtime_file_stem(stem, "Pack") + suffix

def _cinterforge_unique_child_path(folder, filename, desired_names):
  """Return a non-colliding child path, considering names planned this pass."""
  base = _cinterforge_clean_runtime_file_stem(Path(filename).stem, "Plugin")
  suffix = Path(filename).suffix or ".jpg"
  candidate = base + suffix
  index = 2
  while candidate in desired_names:
    candidate = f"{base}-{index}{suffix}"
    index += 1
  desired_names.add(candidate)
  return folder / candidate

def _cinterforge_safe_template_asset_filename(asset_path, pack_card_path):
  """Return a safe extracted Templates/* destination file name.

  Pack archives are expected to place renderable template card JPEGs below
  Templates/.  Keep the leaf names for normal template cards so existing UI code
  sees AICTRL-Full-Gold.jpg, CONV-CRFT.jpg, etc.  If a Pack includes nested or
  duplicate names, prefix with the Pack card stem to avoid collisions.
  """
  normalized = str(asset_path or "").replace("\\", "/").lstrip("/")
  leaf = Path(normalized).name
  if not leaf:
    leaf = Path(pack_card_path).stem + "_template"
  cleaned = []
  for ch in leaf:
    cleaned.append(ch if (ch.isalnum() or ch in ("-", "_", ".")) else "_")
  name = ("".join(cleaned).strip("._") or (Path(pack_card_path).stem + "_template"))
  if "/" in normalized[len("Templates/"):]:
    name = Path(pack_card_path).stem + "__" + name
  return name

def _cinterforge_installed_pack_payload_reason(card_path, blobs):
  """Return the detection reason for an installed Pack payload card.

  The preferred contract is explicit card metadata written by
  generate_build_assets.py, but first-launch must also survive older published
  payload cards whose JSON sidecar did not expose the newer schema fields.  In
  that case, the embedded asset manifest is still authoritative: a Pack payload
  card installed below DLC/Models/<Pack>/Cards with Templates/*.jpg assets is a
  valid source for the runtime PlugIns mirror.
  """
  if not isinstance(blobs, dict):
    blobs = {}
  card_json = blobs.get("card_json") if isinstance(blobs.get("card_json"), dict) else {}
  package_manifest = blobs.get("package_manifest") if isinstance(blobs.get("package_manifest"), dict) else {}
  asset_list = blobs.get("asset_list") if isinstance(blobs.get("asset_list"), list) else []

  schema = str(card_json.get("schema") or package_manifest.get("schema") or "").lower()
  role = str(card_json.get("payload_card_role") or package_manifest.get("payload_card_role") or "").lower()
  card_type = str(card_json.get("card_type") or card_json.get("cardType") or package_manifest.get("card_type") or package_manifest.get("cardType") or "").upper()
  payload_policy = str(card_json.get("payload_policy") or package_manifest.get("payload_policy") or "").lower()

  if schema == "cinterforge.pack.payload.v1":
    return "schema=cinterforge.pack.payload.v1"
  if role == "steam_pack_dlc_payload_card":
    return "payload_card_role=steam_pack_dlc_payload_card"
  if card_type.endswith("-PACK") and payload_policy == "embedded_pack_payload":
    return "card_type/payload_policy embedded Pack"
  if card_json.get("contains_payload") is True and str(card_json.get("pack_archive") or ""):
    return "contains_payload with pack_archive"

  has_pack_metadata = False
  for source in (card_json, package_manifest):
    if not isinstance(source, dict):
      continue
    for key in ("pack_title", "pack_name", "pack_archive", "pack_models_folder", "payload_card_image", "steam_app_name"):
      if str(source.get(key) or "").strip():
        has_pack_metadata = True
        break
    if has_pack_metadata:
      break

  has_template_asset = False
  has_pack_archive_asset = False
  for asset in asset_list:
    if not isinstance(asset, dict):
      continue
    asset_path = str(asset.get("path") or asset.get("id") or asset.get("key") or "").replace("\\", "/").lstrip("/")
    lower = asset_path.lower()
    if lower.startswith("templates/") and lower.endswith((".jpg", ".jpeg")):
      has_template_asset = True
    if lower.endswith(".zip") or "/packs/" in lower or "pack" in lower:
      has_pack_archive_asset = True

  try:
    under_installed_models = Path(card_path).parent.name.lower() == "cards"
  except Exception:
    under_installed_models = False

  if under_installed_models and has_template_asset:
    return "installed Cards payload with embedded Templates assets"
  if under_installed_models and has_pack_metadata and has_pack_archive_asset:
    return "installed Cards payload with Pack metadata/assets"
  return ""

def _cinterforge_is_installed_pack_payload_card(card_path, blobs):
  return bool(_cinterforge_installed_pack_payload_reason(card_path, blobs))

def _cinterforge_is_pack_or_mod_listing_card(card_path, blobs):
  """Return true for Pack/MOD listing cards that must not become templates.

  DLC/PlugIns/Templates is a runtime template-card folder.  Installed Pack
  payload cards may contain Pack thumbnails and MOD cards alongside real
  Templates/*.jpg assets.  If those cards leak into Templates, Forge treats
  products like Cinter-Smollm2Pack or Forge-SDXL as render templates and mode
  selection becomes corrupted.
  """
  if _cinterforge_is_installed_pack_payload_card(card_path, blobs):
    return True
  card_json = blobs.get("card_json") if isinstance(blobs, dict) else None
  template_json = blobs.get("template_json") if isinstance(blobs, dict) else None
  values = []
  for data in (card_json, template_json):
    if isinstance(data, dict):
      for key in (
        "schema", "payload_card_role", "payload_policy", "pack_archive",
        "pack_card_image", "pack_card_template", "pack_models_folder",
        "pack_kind", "pack_type", "pack_section", "steam_section",
        "steam_app_name", "artifact_name", "card_type", "cardType",
        "category", "card_category", "Type"
      ):
        value = data.get(key)
        if value is not None:
          values.append(str(value).lower())
  joined = " ".join(values)
  if "pack" in joined and ("steam" in joined or "dlc" in joined or "payload" in joined or "models" in joined):
    return True
  if "embedded_pack_payload" in joined or "steam_pack_dlc_payload_card" in joined:
    return True
  if "mod" in joined and ("download" in joined or "dlc" in joined or "install" in joined):
    return True
  return False

def _cinterforge_extract_pack_templates(pack_card_path, plugins_templates):
  """Extract Templates/* assets embedded in one Pack payload card.

  Pack payload cards are JPEG cards with the Pack archive embedded by writeEXIF.
  Their asset manifest exposes child assets under Templates/.  Copy only those
  packaged template/card assets into DLC/PlugIns/Templates.  Do not copy Pack
  thumbnails themselves into Templates.
  """
  extracted = []
  try:
    from cinter.io.CinterUCI import get_cached_embedded_json_blobs, get_embedded_asset_from_card
    blobs = get_cached_embedded_json_blobs(str(pack_card_path)) or {}
    asset_list = blobs.get("asset_list") if isinstance(blobs.get("asset_list"), list) else []
    for asset in asset_list:
      if not isinstance(asset, dict):
        continue
      asset_path = str(asset.get("path") or asset.get("id") or asset.get("key") or "").replace("\\", "/").lstrip("/")
      if not asset_path.startswith("Templates/"):
        continue
      if asset_path.endswith("/"):
        continue
      leaf_lower = Path(asset_path).name.lower()
      # Runtime template discovery is card-driven.  The extracted Templates
      # folder must contain only renderable template cards; any JSON/template
      # metadata stays embedded inside those cards.  Dumping JSON sidecars into
      # this runtime folder makes launch state look like build/source state and
      # re-pollutes the installed template list.
      if not leaf_lower.endswith((".jpg", ".jpeg")):
        continue
      result = get_embedded_asset_from_card(str(pack_card_path), asset_path)
      if not result:
        print_log(f"[CinterForgeStorage] WARNING: Pack template asset missing: {pack_card_path} :: {asset_path}")
        continue
      data, _mime = result
      dest_name = _cinterforge_safe_template_asset_filename(asset_path, pack_card_path)
      dest = plugins_templates / dest_name
      plugins_templates.mkdir(parents=True, exist_ok=True)
      if (not dest.is_file()) or dest.read_bytes() != data:
        dest.write_bytes(data)
        cinterforge_log_once(f"[CinterForgeStorage] extracted Pack template asset: {dest}")

      # The Pack archive may include product-facing Pack/MOD cards under a
      # Templates/ path for packaging convenience.  Those are not renderable
      # runtime templates.  Remove them immediately so startup discovery cannot
      # register Pack products as Forge template plugins.
      try:
        from cinter.io.CinterUCI import get_cached_embedded_json_blobs as _read_written_template_blobs
        written_blobs = _read_written_template_blobs(str(dest)) or {}
        if _cinterforge_is_pack_or_mod_listing_card(dest, written_blobs):
          try:
            dest.unlink()
          except Exception:
            pass
          print_log(f"[CinterForgeStorage] skipped non-template Pack/MOD card embedded under Templates/: {pack_card_path} :: {asset_path}")
          continue
      except Exception as inspect_exc:
        print_log(f"[CinterForgeStorage] WARNING: could not validate extracted template card {dest}: {inspect_exc}")
      extracted.append(dest.name)
  except Exception as exc:
    print_log(f"[CinterForgeStorage] WARNING: failed to extract Pack templates from {pack_card_path}: {exc}")
  return extracted

def _cinterforge_load_catalog_metadata_cache(catalog_root):
  cache_path = Path(catalog_root) / ".cinterforge_catalog_metadata.json"
  try:
    if cache_path.is_file():
      payload = json.loads(cache_path.read_text(encoding="utf-8"))
      if isinstance(payload, dict) and isinstance(payload.get("entries"), dict):
        return cache_path, payload
  except Exception as exc:
    print_log(f"[CinterForgeStorage] WARNING: could not read catalog metadata cache {cache_path}: {exc}")
  return cache_path, {
    "schema": "cinterforge.catalog.metadata.v1",
    "entries": {},
  }


def _cinterforge_save_catalog_metadata_cache(cache_path, cache_payload):
  cache_path = Path(cache_path)
  cache_path.parent.mkdir(parents=True, exist_ok=True)
  temp_path = cache_path.with_name(cache_path.name + f".next.{os.getpid()}")
  temp_path.write_text(json.dumps(cache_payload, indent=2, sort_keys=True), encoding="utf-8")
  os.replace(str(temp_path), str(cache_path))


def _cinterforge_copy_catalog_cards(
  source_root,
  destination_root,
  label,
  metadata_entries=None,
  cache_namespace="",
):
  """Overlay JPEG cards using source metadata only.

  The fast path never opens either card.  A source is unchanged when its cached
  absolute path, modification time, and file size are unchanged and the
  destination still exists.  Content hashing and byte comparisons are
  intentionally avoided because Pack/template cards can be hundreds of MB.
  """
  copied = 0
  source_root = Path(source_root)
  destination_root = Path(destination_root)
  if not source_root.is_dir():
    return copied
  destination_root.mkdir(parents=True, exist_ok=True)
  if metadata_entries is None:
    metadata_entries = {}

  for source in sorted(source_root.rglob("*"), key=lambda item: str(item).lower()):
    if not source.is_file() or source.name.startswith("."):
      continue
    if source.suffix.lower() not in (".jpg", ".jpeg"):
      continue

    destination = destination_root / source.name
    cache_key = f"{cache_namespace}:{destination.name}" if cache_namespace else destination.name
    try:
      source_stat = source.stat()
      source_path = str(source.resolve())
      cached = metadata_entries.get(cache_key)

      if (
        destination.is_file()
        and isinstance(cached, dict)
        and cached.get("source_path") == source_path
        and cached.get("source_mtime_ns") == source_stat.st_mtime_ns
        and cached.get("source_size") == source_stat.st_size
      ):
        continue

      shutil.copy2(str(source), str(destination))
      metadata_entries[cache_key] = {
        "source_path": source_path,
        "source_mtime_ns": source_stat.st_mtime_ns,
        "source_size": source_stat.st_size,
        "destination_path": str(destination),
      }
      copied += 1
    except Exception as exc:
      raise RuntimeError(f"failed to refresh persistent {label} catalog card {source}: {exc}") from exc
  return copied


def _cinterforge_refresh_persistent_plugin_catalog(storage_root, plugins_root, catalog_root):
  """Refresh the durable Pack/template catalog using cached source metadata.

  Every source refresh uses only cached source mtime_ns + file size.  Existing
  catalog cards are replaced when either source value changes.  No hashing or
  byte comparison is performed.
  """
  storage_root = Path(storage_root)
  plugins_root = Path(plugins_root)
  catalog_root = Path(catalog_root)
  catalog_packs = catalog_root / "Packs"
  catalog_templates = catalog_root / "Templates"
  catalog_packs.mkdir(parents=True, exist_ok=True)
  catalog_templates.mkdir(parents=True, exist_ok=True)

  cache_path, cache_payload = _cinterforge_load_catalog_metadata_cache(catalog_root)
  metadata_entries = cache_payload.setdefault("entries", {})

  # Bootstrap the durable catalog from the current live tree only when the
  # corresponding catalog surface is empty.  The live PlugIns tree is generated
  # output: Pack templates extracted during a rebuild receive fresh mtimes.
  # Re-importing that generated output into Catalog on every launch changes the
  # catalog fingerprint, which forces another PlugIns.next rebuild forever.
  # Once Catalog has content, only authoritative generated/source surfaces may
  # update it.
  catalog_has_packs = any(
    item.is_file() and item.suffix.lower() in (".jpg", ".jpeg")
    for item in catalog_packs.iterdir()
  )
  catalog_has_templates = any(
    item.is_file() and item.suffix.lower() in (".jpg", ".jpeg")
    for item in catalog_templates.iterdir()
  )

  seeded_packs = 0
  seeded_templates = 0
  if not catalog_has_packs:
    seeded_packs = _cinterforge_copy_catalog_cards(
      plugins_root / "Packs",
      catalog_packs,
      "Pack",
      metadata_entries,
      "seed-packs",
    )
  if not catalog_has_templates:
    seeded_templates = _cinterforge_copy_catalog_cards(
      plugins_root / "Templates",
      catalog_templates,
      "template",
      metadata_entries,
      "seed-templates",
    )

  generated_packs = _cinterforge_copy_catalog_cards(
    storage_root / "Intermediates" / "DLC" / "PackMasters",
    catalog_packs,
    "Pack",
    metadata_entries,
    "generated-packs",
  )
  generated_templates = _cinterforge_copy_catalog_cards(
    storage_root / "Templates",
    catalog_templates,
    "template",
    metadata_entries,
    "generated-templates",
  )

  cache_payload["updated_ns"] = time.time_ns()
  _cinterforge_save_catalog_metadata_cache(cache_path, cache_payload)

  print_log(
    f"[CinterForgeStorage] persistent PlugIns catalog refreshed "
    f"seeded_packs={seeded_packs} seeded_templates={seeded_templates} "
    f"generated_packs={generated_packs} generated_templates={generated_templates} "
    f"metadata_cache={cache_path}"
  )
  return catalog_packs, catalog_templates



def _cinterforge_plugins_sync_fingerprint(catalog_packs, catalog_templates, models_root):
  """Return metadata-only fingerprints for all PlugIns rebuild inputs."""
  entries = {}
  roots = (
    ("catalog-pack", Path(catalog_packs), "**/*"),
    ("catalog-template", Path(catalog_templates), "**/*"),
    ("installed-payload", Path(models_root), "*/Cards/*.jpg"),
  )
  for kind, root, pattern in roots:
    if not root.is_dir():
      continue
    for item in sorted(root.glob(pattern), key=lambda value: str(value).lower()):
      if not item.is_file() or item.name.startswith("."):
        continue
      if item.suffix.lower() not in (".jpg", ".jpeg"):
        continue
      stat = item.stat()
      key = f"{kind}:{os.path.realpath(str(item))}"
      entries[key] = {
        "mtime_ns": int(stat.st_mtime_ns),
        "size": int(stat.st_size),
      }
  return entries


def _cinterforge_plugins_sync_state_path(catalog_root):
  return Path(catalog_root) / ".cinterforge_plugins_sync_metadata.json"


def _cinterforge_load_plugins_sync_state(catalog_root):
  state_path = _cinterforge_plugins_sync_state_path(catalog_root)
  try:
    if state_path.is_file():
      payload = json.loads(state_path.read_text(encoding="utf-8"))
      if isinstance(payload, dict) and isinstance(payload.get("inputs"), dict):
        return state_path, payload
  except Exception as exc:
    print_log(f"[CinterForgeStorage] WARNING: could not read PlugIns sync metadata {state_path}: {exc}")
  return state_path, {}


def _cinterforge_save_plugins_sync_state(state_path, inputs):
  state_path = Path(state_path)
  state_path.parent.mkdir(parents=True, exist_ok=True)
  temporary_path = state_path.with_name(state_path.name + f".next.{os.getpid()}")
  temporary_path.write_text(json.dumps({
    "schema": "cinterforge.plugins.sync.metadata.v1",
    "updated_ns": time.time_ns(),
    "inputs": inputs,
  }, indent=2, sort_keys=True), encoding="utf-8")
  os.replace(str(temporary_path), str(state_path))


def _cinterforge_live_plugins_tree_is_usable(plugins_root, expected_inputs):
  plugins_root = Path(plugins_root)
  packs_root = plugins_root / "Packs"
  templates_root = plugins_root / "Templates"
  manifest_path = plugins_root / ".cinterforge_installed_plugins.json"
  if not packs_root.is_dir() or not templates_root.is_dir() or not manifest_path.is_file():
    return False, "live PlugIns folders or manifest missing"
  try:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
  except Exception as exc:
    return False, f"live manifest unreadable: {exc}"
  pack_count = sum(1 for item in packs_root.iterdir() if item.is_file() and item.suffix.lower() in (".jpg", ".jpeg"))
  template_count = sum(1 for item in templates_root.iterdir() if item.is_file() and item.suffix.lower() in (".jpg", ".jpeg"))
  if pack_count <= 0 or template_count <= 0:
    return False, f"live tree empty packs={pack_count} templates={template_count}"
  if int(manifest.get("catalog_pack_count", -1)) != pack_count:
    return False, f"live Pack count mismatch manifest={manifest.get('catalog_pack_count')} actual={pack_count}"
  if int(manifest.get("catalog_template_count", -1)) != template_count:
    return False, f"live template count mismatch manifest={manifest.get('catalog_template_count')} actual={template_count}"
  expected_payloads = sum(1 for key in expected_inputs if key.startswith("installed-payload:"))
  if int(manifest.get("candidate_card_count", -1)) != expected_payloads:
    return False, f"installed payload count mismatch manifest={manifest.get('candidate_card_count')} actual={expected_payloads}"
  return True, f"packs={pack_count} templates={template_count} payloads={expected_payloads}"



def _cinterforge_atomic_copy_file(source, destination):
  source = Path(source)
  destination = Path(destination)
  destination.parent.mkdir(parents=True, exist_ok=True)
  temporary = destination.with_name(destination.name + f".next.{os.getpid()}")
  try:
    shutil.copy2(str(source), str(temporary))
    os.replace(str(temporary), str(destination))
  finally:
    if temporary.exists():
      try:
        temporary.unlink()
      except Exception:
        pass


def _cinterforge_cleanup_abandoned_plugin_staging(plugins_root):
  """Remove staging/backup trees left by interrupted older rebuilds."""
  plugins_root = Path(plugins_root)
  parent = plugins_root.parent
  if not parent.is_dir():
    return
  removed = 0
  for pattern in (plugins_root.name + ".next.*", plugins_root.name + ".previous.*"):
    for candidate in parent.glob(pattern):
      if not candidate.exists():
        continue
      try:
        if candidate.is_dir():
          shutil.rmtree(str(candidate))
        else:
          candidate.unlink()
        removed += 1
      except Exception as exc:
        print_log(f"[CinterForgeStorage] WARNING: could not remove abandoned PlugIns staging {candidate}: {exc}")
  if removed:
    print_log(f"[CinterForgeStorage] removed abandoned PlugIns staging trees count={removed}")


def _cinterforge_sync_input_changes(cached_inputs, current_inputs):
  cached_inputs = cached_inputs if isinstance(cached_inputs, dict) else {}
  changed = {
    key for key, value in current_inputs.items()
    if cached_inputs.get(key) != value
  }
  removed = set(cached_inputs.keys()) - set(current_inputs.keys())
  return changed, removed


def _cinterforge_input_path(key):
  try:
    return Path(key.split(":", 1)[1])
  except Exception:
    return Path("")


def _cinterforge_restore_or_remove_runtime_file(destination, catalog_source=None):
  destination = Path(destination)
  catalog_source = Path(catalog_source) if catalog_source else None
  if catalog_source is not None and catalog_source.is_file():
    _cinterforge_atomic_copy_file(catalog_source, destination)
    return
  try:
    if destination.is_file():
      destination.unlink()
  except FileNotFoundError:
    pass


def _cinterforge_incremental_plugins_sync(
  plugins_root,
  catalog_packs,
  catalog_templates,
  models_root,
  live_manifest,
  changed_inputs,
  removed_inputs,
):
  """Apply only changed catalog cards or installed Pack payloads.

  Unchanged Pack cards are never opened.  Source mtime_ns + size, already held
  in the sync fingerprint, decide which individual files need work.
  """
  plugins_root = Path(plugins_root)
  packs_root = plugins_root / "Packs"
  templates_root = plugins_root / "Templates"
  manifest_path = plugins_root / ".cinterforge_installed_plugins.json"
  packs_root.mkdir(parents=True, exist_ok=True)
  templates_root.mkdir(parents=True, exist_ok=True)

  entries = [entry for entry in (live_manifest.get("entries") or []) if isinstance(entry, dict)]
  by_source = {
    os.path.realpath(str(entry.get("source_payload_absolute_debug") or "")): entry
    for entry in entries
    if entry.get("source_payload_absolute_debug")
  }

  payload_changed = {
    os.path.realpath(str(_cinterforge_input_path(key)))
    for key in changed_inputs if key.startswith("installed-payload:")
  }
  payload_removed = {
    os.path.realpath(str(_cinterforge_input_path(key)))
    for key in removed_inputs if key.startswith("installed-payload:")
  }

  # Remove old manifest records first.  Their obsolete outputs are cleaned after
  # replacement entries are known, so shared templates remain intact.
  replaced_old_entries = []
  kept_entries = []
  for entry in entries:
    source_path = os.path.realpath(str(entry.get("source_payload_absolute_debug") or ""))
    if source_path in payload_changed or source_path in payload_removed:
      replaced_old_entries.append(entry)
    else:
      kept_entries.append(entry)
  entries = kept_entries

  try:
    from cinter.io.CinterUCI import get_cached_embedded_json_blobs
  except Exception as exc:
    raise RuntimeError(f"cannot inspect changed Pack payloads: {exc}") from exc

  updated_payloads = 0
  rejected_payloads = 0
  rejected_samples = []
  for source_path in sorted(payload_changed):
    card = Path(source_path)
    if not card.is_file():
      continue
    try:
      blobs = get_cached_embedded_json_blobs(str(card)) or {}
      payload_reason = _cinterforge_installed_pack_payload_reason(card, blobs)
      if not payload_reason:
        raise RuntimeError("no Pack payload markers")
      pack_name = _cinterforge_safe_plugin_filename(card, blobs)
      pack_dest = packs_root / pack_name
      _cinterforge_atomic_copy_file(card, pack_dest)
      template_dests = _cinterforge_extract_pack_templates(card, templates_root)
      runtime_pack_ref = "Builds/DLC/PlugIns/Packs/" + pack_dest.name
      entry = {
        "source": runtime_pack_ref,
        "source_card_name": card.name,
        "pack_title": _cinterforge_pack_display_name(card, blobs),
        "pack_dest": pack_dest.name,
        "pack_runtime_ref": runtime_pack_ref,
        "template_dests": template_dests,
        "size": card.stat().st_size,
        "payload_installed": True,
        "source_payload_absolute_debug": str(card),
      }
      entry.update(_cinterforge_pack_metadata_from_blobs(card, blobs))
      entries.append(entry)
      updated_payloads += 1
      print_log(f"[CinterForgeStorage] incrementally updated Pack payload: {card} ({payload_reason})")
    except Exception as exc:
      rejected_payloads += 1
      if len(rejected_samples) < 8:
        rejected_samples.append(f"{card.name}: {exc}")
      raise RuntimeError(f"failed to update changed Pack payload {card}: {exc}") from exc

  active_pack_names = {str(entry.get("pack_dest") or "") for entry in entries}
  active_template_names = {
    str(name)
    for entry in entries
    for name in (entry.get("template_dests") or [])
    if name
  }

  # Clean outputs no longer supplied by a removed/replaced Pack.  Restore the
  # catalog version when one exists; otherwise remove only that individual file.
  for old in replaced_old_entries:
    old_pack = str(old.get("pack_dest") or "")
    if old_pack and old_pack not in active_pack_names:
      _cinterforge_restore_or_remove_runtime_file(
        packs_root / old_pack,
        Path(catalog_packs) / old_pack,
      )
    for old_template in (old.get("template_dests") or []):
      old_template = str(old_template or "")
      if old_template and old_template not in active_template_names:
        _cinterforge_restore_or_remove_runtime_file(
          templates_root / old_template,
          Path(catalog_templates) / old_template,
        )

  # Catalog changes are also applied one file at a time.  Installed Pack
  # overlays continue to win when they own the same destination name.
  for key in sorted(changed_inputs):
    if key.startswith("catalog-pack:"):
      source = _cinterforge_input_path(key)
      if source.name not in active_pack_names and source.is_file():
        _cinterforge_atomic_copy_file(source, packs_root / source.name)
    elif key.startswith("catalog-template:"):
      source = _cinterforge_input_path(key)
      if source.name not in active_template_names and source.is_file():
        _cinterforge_atomic_copy_file(source, templates_root / source.name)
  for key in sorted(removed_inputs):
    if key.startswith("catalog-pack:"):
      source = _cinterforge_input_path(key)
      if source.name not in active_pack_names:
        _cinterforge_restore_or_remove_runtime_file(packs_root / source.name)
    elif key.startswith("catalog-template:"):
      source = _cinterforge_input_path(key)
      if source.name not in active_template_names:
        _cinterforge_restore_or_remove_runtime_file(templates_root / source.name)

  pack_count = sum(1 for item in packs_root.iterdir() if item.is_file() and item.suffix.lower() in (".jpg", ".jpeg"))
  template_count = sum(1 for item in templates_root.iterdir() if item.is_file() and item.suffix.lower() in (".jpg", ".jpeg"))
  candidate_count = sum(
    1 for item in Path(models_root).glob("*/Cards/*.jpg")
    if item.is_file() and not item.name.startswith(".")
  ) if Path(models_root).is_dir() else 0
  if pack_count <= 0 or template_count <= 0:
    raise RuntimeError(f"incremental PlugIns update produced unusable tree packs={pack_count} templates={template_count}")

  payload = dict(live_manifest)
  payload.update({
    "schema": "cinterforge.installed_plugins.v2",
    "generation": time.time_ns(),
    "packs_root": str(packs_root),
    "templates_root": str(templates_root),
    "catalog_pack_count": pack_count,
    "catalog_template_count": template_count,
    "installed_payload_count": len(entries),
    "candidate_card_count": candidate_count,
    "rejected_card_count": rejected_payloads,
    "entries": sorted(entries, key=lambda entry: str(entry.get("pack_dest") or "").lower()),
  })
  temporary_manifest = manifest_path.with_name(manifest_path.name + f".next.{os.getpid()}")
  temporary_manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
  os.replace(str(temporary_manifest), str(manifest_path))
  for sample in rejected_samples:
    print_log(f"[CinterForgeStorage] rejected changed Pack payload: {sample}")
  return updated_payloads, len(changed_inputs), len(removed_inputs)


def _cinterforge_atomic_replace_plugins_root(staging_root, plugins_root):
  """Atomically replace the complete runtime PlugIns tree with rollback."""
  staging_root = Path(staging_root)
  plugins_root = Path(plugins_root)
  backup_root = plugins_root.with_name(plugins_root.name + f".previous.{os.getpid()}")
  if backup_root.exists():
    shutil.rmtree(str(backup_root), ignore_errors=True)
  had_live = plugins_root.exists()
  try:
    if had_live:
      os.replace(str(plugins_root), str(backup_root))
    os.replace(str(staging_root), str(plugins_root))
    if backup_root.exists():
      shutil.rmtree(str(backup_root), ignore_errors=True)
  except Exception:
    if plugins_root.exists():
      shutil.rmtree(str(plugins_root), ignore_errors=True)
    if backup_root.exists():
      os.replace(str(backup_root), str(plugins_root))
    raise


# PlugIns synchronization is a required startup operation.  There is no
# deferred/forced background refresh: callers wait for the metadata fast path
# or for the complete atomic rebuild to finish.


def cinterforgeSyncPluginTemplatesFromInstalledDLCModels(force=False):
  """Regenerate DLC/PlugIns from durable catalog plus installed payloads.

  The runtime PlugIns folder is disposable.  Every rebuild starts with the
  persistent DLC/Catalog product surfaces, overlays currently installed Pack
  payload cards/templates from DLC/Models, validates the complete staged tree,
  and atomically replaces the live folder.  Debug and Release share this path;
  only their providers for populating DLC/Models differ.
  """
  global _CINTERFORGE_PLUGIN_TEMPLATE_SYNC_DONE
  if _CINTERFORGE_PLUGIN_TEMPLATE_SYNC_DONE and not force:
    return

  storage_root = Path(cinterforgeInstallStorageRootPath())
  models_root = Path(cinterforgeDLCInstallPath())
  plugins_root = storage_root / "DLC" / "PlugIns"
  catalog_root = storage_root / "DLC" / "Catalog"
  staging_root = plugins_root.with_name(plugins_root.name + f".next.{os.getpid()}")
  staging_packs = staging_root / "Packs"
  staging_templates = staging_root / "Templates"
  staging_manifest = staging_root / ".cinterforge_installed_plugins.json"

  _cinterforge_cleanup_abandoned_plugin_staging(plugins_root)

  # Synchronization is a required operation.  Callers wait until discovery,
  # validation, and any necessary atomic rebuild have completed.  There is no
  # elapsed-time fallback to a stale live tree; only an actual error aborts it.

  try:
    print_log(f"[CinterForgeStorage] PlugIns sync begin storage={storage_root} models={models_root} live={plugins_root}")
    catalog_packs, catalog_templates = _cinterforge_refresh_persistent_plugin_catalog(
      storage_root, plugins_root, catalog_root
    )
    print_log(f"[CinterForgeStorage] PlugIns sync catalog refresh complete packs={catalog_packs} templates={catalog_templates}")

    sync_state_path, sync_state = _cinterforge_load_plugins_sync_state(catalog_root)
    current_inputs = _cinterforge_plugins_sync_fingerprint(catalog_packs, catalog_templates, models_root)
    live_usable, live_reason = _cinterforge_live_plugins_tree_is_usable(plugins_root, current_inputs)
    cached_inputs = sync_state.get("inputs") if isinstance(sync_state, dict) else None
    if not force and live_usable and isinstance(cached_inputs, dict) and cached_inputs == current_inputs:
      _CINTERFORGE_PLUGIN_TEMPLATE_SYNC_DONE = True
      print_log(f"[CinterForgeStorage] PlugIns sync skipped; metadata unchanged {live_reason} state={sync_state_path}")
      return
    if not force and live_usable and not isinstance(cached_inputs, dict):
      _cinterforge_save_plugins_sync_state(sync_state_path, current_inputs)
      _CINTERFORGE_PLUGIN_TEMPLATE_SYNC_DONE = True
      print_log(f"[CinterForgeStorage] PlugIns sync metadata bootstrapped from valid live tree; rebuild skipped {live_reason} state={sync_state_path}")
      return
    if live_usable and isinstance(cached_inputs, dict):
      changed_inputs, removed_inputs = _cinterforge_sync_input_changes(cached_inputs, current_inputs)
      try:
        live_manifest = json.loads((plugins_root / ".cinterforge_installed_plugins.json").read_text(encoding="utf-8"))
        updated_payloads, changed_count, removed_count = _cinterforge_incremental_plugins_sync(
          plugins_root,
          catalog_packs,
          catalog_templates,
          models_root,
          live_manifest,
          changed_inputs,
          removed_inputs,
        )
        _cinterforge_save_plugins_sync_state(sync_state_path, current_inputs)
        _CINTERFORGE_PLUGIN_TEMPLATE_SYNC_DONE = True
        print_log(
          f"[CinterForgeStorage] PlugIns incremental sync complete "
          f"changed_inputs={changed_count} removed_inputs={removed_count} "
          f"updated_pack_payloads={updated_payloads} state={sync_state_path}"
        )
        return
      except Exception as incremental_exc:
        print_log(
          f"[CinterForgeStorage] ERROR: incremental PlugIns sync failed; "
          f"live tree preserved without creating a complete PlugIns.next tree: {incremental_exc}"
        )
        raise
    print_log(
      f"[CinterForgeStorage] PlugIns sync rebuild required force={force} "
      f"live_usable={live_usable} reason={live_reason} "
      f"cached_inputs={len(cached_inputs) if isinstance(cached_inputs, dict) else 0} current_inputs={len(current_inputs)}"
    )

    if staging_root.exists():
      shutil.rmtree(str(staging_root), ignore_errors=True)
    staging_packs.mkdir(parents=True, exist_ok=True)
    staging_templates.mkdir(parents=True, exist_ok=True)

    _cinterforge_copy_catalog_cards(catalog_packs, staging_packs, "staged Pack")
    _cinterforge_copy_catalog_cards(catalog_templates, staging_templates, "staged template")

    entries = []
    planned_pack_names = {p.name for p in staging_packs.iterdir() if p.is_file()}
    candidate_cards_seen = 0
    rejected_cards_seen = 0
    rejected_samples = []

    try:
      from cinter.io.CinterUCI import get_cached_embedded_json_blobs
    except Exception as exc:
      raise RuntimeError(f"cannot inspect installed Pack payloads: {exc}") from exc

    print_log(
      f"[CinterForgeStorage] rebuilding complete runtime PlugIns from catalog={catalog_root} "
      f"installed_payloads={models_root} staging={staging_root}"
    )

    if models_root.is_dir():
      for card in sorted(models_root.glob("*/Cards/*.jpg"), key=lambda item: str(item).lower()):
        if not card.is_file() or card.name.startswith("."):
          continue
        candidate_cards_seen += 1
        try:
          blobs = get_cached_embedded_json_blobs(str(card)) or {}
        except Exception as exc:
          rejected_cards_seen += 1
          if len(rejected_samples) < 8:
            rejected_samples.append(f"{card.name}: payload read failed: {exc}")
          continue
        payload_reason = _cinterforge_installed_pack_payload_reason(card, blobs)
        if not payload_reason:
          rejected_cards_seen += 1
          if len(rejected_samples) < 8:
            rejected_samples.append(f"{card.name}: no Pack payload markers")
          continue

        pack_name = _cinterforge_safe_plugin_filename(card, blobs)
        pack_dest = staging_packs / pack_name
        shutil.copy2(str(card), str(pack_dest))
        planned_pack_names.add(pack_name)
        template_dests = _cinterforge_extract_pack_templates(card, staging_templates)
        runtime_pack_ref = "Builds/DLC/PlugIns/Packs/" + pack_dest.name
        entry = {
          "source": runtime_pack_ref,
          "source_card_name": card.name,
          "pack_title": _cinterforge_pack_display_name(card, blobs),
          "pack_dest": pack_dest.name,
          "pack_runtime_ref": runtime_pack_ref,
          "template_dests": template_dests,
          "size": card.stat().st_size,
          "payload_installed": True,
          "source_payload_absolute_debug": str(card),
        }
        entry.update(_cinterforge_pack_metadata_from_blobs(card, blobs))
        entries.append(entry)
        print_log(f"[CinterForgeStorage] installed Pack payload overlaid: {card} ({payload_reason})")

    pack_count = sum(1 for p in staging_packs.iterdir() if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg"))
    template_count = sum(1 for p in staging_templates.iterdir() if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg"))
    if pack_count <= 0:
      raise RuntimeError(f"persistent Pack catalog produced no runtime Pack cards: {catalog_packs}")
    if template_count <= 0:
      raise RuntimeError(f"persistent template catalog produced no runtime template cards: {catalog_templates}")

    staging_manifest.write_text(json.dumps({
      "schema": "cinterforge.installed_plugins.v2",
      "generation": time.time_ns(),
      "storage_root": str(storage_root),
      "catalog_root": str(catalog_root),
      "models_root": str(models_root),
      "packs_root": str(plugins_root / "Packs"),
      "templates_root": str(plugins_root / "Templates"),
      "catalog_pack_count": pack_count,
      "catalog_template_count": template_count,
      "installed_payload_count": len(entries),
      "candidate_card_count": candidate_cards_seen,
      "rejected_card_count": rejected_cards_seen,
      "entries": entries,
    }, indent=2), encoding="utf-8")

    print_log(f"[CinterForgeStorage] PlugIns sync atomic commit begin staging={staging_root} live={plugins_root}")
    _cinterforge_atomic_replace_plugins_root(staging_root, plugins_root)
    _cinterforge_save_plugins_sync_state(sync_state_path, current_inputs)
    _CINTERFORGE_PLUGIN_TEMPLATE_SYNC_DONE = True
    print_log(f"[CinterForgeStorage] PlugIns sync atomic commit complete state={sync_state_path}")
    print_log(
      f"[CinterForgeStorage] deterministic PlugIns rebuild committed "
      f"packs={pack_count} templates={template_count} installed_payloads={len(entries)} "
      f"candidates={candidate_cards_seen} rejected={rejected_cards_seen}"
    )
    for sample in rejected_samples:
      print_log(f"[CinterForgeStorage] rejected Pack payload sample: {sample}")
  except Exception as exc:
    _CINTERFORGE_PLUGIN_TEMPLATE_SYNC_DONE = False
    if staging_root.exists():
      shutil.rmtree(str(staging_root), ignore_errors=True)
    print_log(f"[CinterForgeStorage] ERROR: deterministic PlugIns rebuild failed; live tree preserved: {exc}")
    raise

def cinterforgeTemplatesPath():
    """Return runtime template-card folder from the installed PlugIns DLC.

    Template runtime cards are no longer base-app resources and are no longer
    generated by setup/build. They are installed into the product storage root by
    DLC/Pack installation and are resolved from:
      Debug:              <Cinter>/../Builds/DLC/PlugIns/Templates
      Release/Production: <SteamAppInstallDir>/CinterForge/DLC/PlugIns/Templates

    This keeps the app bundle small and prevents setup/build staging from
    overwriting app-rendered card artwork.
    """
    path = os.path.realpath(os.path.join(cinterforgeInstallStorageRootPath(), "DLC", "PlugIns", "Templates"))
    print_log(f"[CinterForgeStorage] cinterforgeTemplatesPath sync enter path={path}")
    cinterforgeSyncPluginTemplatesFromInstalledDLCModels()
    print_log(f"[CinterForgeStorage] cinterforgeTemplatesPath sync complete path={path}")
    cinterforge_log_once("[CinterForgeStorage] DLC PlugIns template runtime root: " + path)
    return path


def cinterforgeProgressImagesPath():
    path = os.path.join(cinterforgeProgressPath(),"Images")
    return path

def cinterforgeProgressPath():
    path = os.path.join(cinterforgeDocumentsPath(),"Progress")
    return path

def cinterforgeSteamAppInstallRootPath():
    """Resolve the shared Steam install directory, never the Debug Builds root.

    The native host supplies this when Steam can resolve the application. On
    macOS developer builds, Steam's default library remains usable even while
    the production app is uninstalled. Non-default libraries require the host
    to provide CINTERFORGE_STEAM_APP_INSTALL_DIR explicitly.
    """
    explicit = _cinterforge_env_path("CINTERFORGE_STEAM_APP_INSTALL_DIR")
    if explicit:
        return explicit

    if _cinterforgeBuildMode() == "Debug" and sys.platform == "darwin":
        steam_common = Path.home() / "Library" / "Application Support" / "Steam" / "steamapps" / "common"
        if steam_common.is_dir():
            return os.path.realpath(str(steam_common / "CinterForge"))

    cinterforge_fail(
        "Shared Cards root unavailable: native host must supply "
        "CINTERFORGE_STEAM_APP_INSTALL_DIR (Steam app install directory). "
        "Refusing to write cards into Builds or the Release runtime folder."
    )


def cinterforgeCardsPath():
    """One card library for both builds: <SteamAppInstallDir>/Cards."""
    return cinterforgePersistentUserDataPath("Cards")


def cinterforgePersistentUserDataPath(category):
    """Return a user-owned folder beneath the OUTER Steam CinterForge root.

    The inner CinterForge directory is disposable application runtime storage.
    Never resolve user content relative to cinterforgeInstallStorageRootPath().
    """
    allowed = {"Cards", "CraftMaster", "InteractiveFiction", "Models"}
    if category not in allowed:
        raise ValueError(f"Unsupported persistent user-data category: {category!r}")
    root = Path(cinterforgeSteamAppInstallRootPath()).resolve()
    path = root / category
    if path.is_symlink():
        raise RuntimeError(f"Persistent user-data directory cannot be a symlink: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return str(path.resolve())


def cinterforgeUserCraftMasterPath():
    return cinterforgePersistentUserDataPath("CraftMaster")


def cinterforgeUserInteractiveFictionPath():
    """Persistent saved-game sessions; not generated IF story/runtime assets."""
    return cinterforgePersistentUserDataPath("InteractiveFiction")


def cinterforgeUserModelsPath():
    """UI-installed runtime models; distinct from producer Builds/Models."""
    return cinterforgePersistentUserDataPath("Models")


def cinterforgePacksPath():
    """Return installed Pack plugin cards mirrored from DLC/Models.

    Pack thumbnails/cards used by the UI are no longer copied by setup/build and
    are not app-bundled resources.  Launch sync mirrors installed Pack payload
    cards into DLC/PlugIns/Packs beside the extracted Templates folder.
    """
    cinterforgeSyncPluginTemplatesFromInstalledDLCModels()
    return os.path.realpath(os.path.join(cinterforgeInstallStorageRootPath(), "DLC", "PlugIns", "Packs"))

def cinterforgeCraftMasterRuntimePath():
    return os.path.realpath(os.path.join(cinterforgeInstallStorageRootPath(), "CraftMaster"))


def cinterforge_parse_v1_card_uci(uci):
    text = str(uci or "").strip()
    if text.lower().endswith((".jpg", ".jpeg")):
        text = os.path.splitext(text)[0]
    if not text:
        cinterforge_fail("empty UCI")
    if text.count("#") != 1:
        cinterforge_fail(f"UCI must contain exactly one '#': {text}")
    head, tail = text.split("#", 1)
    if len(head) < 11 or len(tail) < 3:
        cinterforge_fail(f"UCI is too short for v1 parsing: {text}")

    publisher = head[:6]
    type_code = head[6:10].upper()
    rest = head[10:]
    number = tail[:-2]
    language = tail[-2:].lower()
    safe_re = re.compile(r"^[A-Za-z0-9_.-]+$")

    if not re.match(r"^[A-Za-z0-9]{6}$", publisher):
        cinterforge_fail(f"invalid UCI publisher: {text}")
    if not re.match(r"^[A-Za-z0-9]{4}$", type_code):
        cinterforge_fail(f"invalid UCI type code: {text}")
    if not rest or not safe_re.match(rest):
        cinterforge_fail(f"invalid UCI identity segment: {text}")
    if not number or not safe_re.match(number):
        cinterforge_fail(f"invalid UCI card number: {text}")
    if not re.match(r"^[a-z]{2}$", language):
        cinterforge_fail(f"invalid UCI language: {text}")

    if type_code in ("SCRY", "PTCG", "YGDB"):
        return {
            "uci": text,
            "publisher": publisher,
            "type_code": type_code,
            "set_code": rest,
            "number": number,
            "language": language,
            "is_source_registry": True,
            "is_generated": False,
        }

    if type_code in ("TCG", "TBLT"):
        cinterforge_fail(f"inactive/non-v1 saved-card type is not allowed: {type_code} in {text}")

    if len(rest) < 9 or len(rest) > 16:
        cinterforge_fail(f"generated UCI rest must be YYYYMMDD+identifier(1..8): {text}")
    date = rest[:8]
    identifier = rest[8:]
    if not re.match(r"^\d{8}$", date):
        cinterforge_fail(f"generated UCI date must be YYYYMMDD: {text}")
    if not re.match(r"^[A-Za-z0-9_-]{1,8}$", identifier):
        cinterforge_fail(f"generated UCI identifier must be 1..8 safe chars: {text}")

    return {
        "uci": text,
        "publisher": publisher,
        "type_code": type_code,
        "date": date,
        "identifier": identifier,
        "number": number,
        "language": language,
        "is_source_registry": False,
        "is_generated": True,
    }

def cinterforgeCardStoragePathForUCI(uci, fallback_type_code=""):
    parsed = cinterforge_parse_v1_card_uci(uci)
    if parsed.get("is_source_registry"):
        return os.path.join(
            cinterforgeCardsPath(),
            cinterforge_generated_publisher_storage_folder_from_cinter(None, parsed["publisher"]),
            cinterforgeSafeCardFolderName(parsed["type_code"]),
            cinterforgeSafeCardFolderName(parsed["set_code"])
        )
    if parsed.get("type_code") == "VLTI":
        return os.path.join(
            cinterforgeCardsPath(),
            cinterforge_generated_publisher_storage_folder_from_cinter(None, parsed["publisher"]),
            "VLTI",
            cinterforgeSafeCardFolderName(parsed["date"])
        )
    return os.path.join(
        cinterforgeCardsPath(),
        cinterforge_generated_publisher_storage_folder_from_cinter(None, parsed["publisher"]),
        cinterforgeSafeCardFolderName(parsed["type_code"]),
        cinterforgeSafeCardFolderName(parsed["date"])
    )


def cinterforgeRegistryArtworkCachePathForUCI(uci):
    """
    Cache source-registry artwork under:
      <InstallStorageRoot>/Registry/<publisher>/<year>/<set_code>/<uci>.jpg

    Source registry UCI shape:
      Publisher(6) + Type(SCRY|YGDB|PTCG) + Year(YYYY) + SetCode + # + Number + Language(2)
    """
    text = str(uci or "").strip()
    if text.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
        text = os.path.splitext(text)[0]
    m = re.match(r"^([A-Za-z0-9]{6})(SCRY|YGDB|PTCG)(\d{4})([A-Za-z0-9_.-]+)#([A-Za-z0-9_.-]+)([A-Za-z]{2})$", text, re.I)
    if not m:
        cinterforge_fail(f"registry artwork cache requires SCRY/YGDB/PTCG source registry UCI, got {uci!r}")
    publisher = cinterforgeSafeCardFolderName(m.group(1).upper())
    year = cinterforgeSafeCardFolderName(m.group(3))
    set_code = cinterforgeSafeCardFolderName(m.group(4).upper())
    filename = re.sub(r"[^A-Za-z0-9_.#-]+", "_", text) + ".jpg"
    return os.path.join(cinterforgeInstallStorageRootPath(), "Registry", publisher, year, set_code, filename)

def cinterforgeControlCardsPath():
    return cinterforgeCardsPath()
def cinterforgeSteamCardsPath():
    return cinterforgeCardsPath()
def cinterforgeSteamDLCsCardsPath():
    return cinterforgeCardsPath()
def cinterforgeSteamWorkshopCardsPath():
    return cinterforgeCardsPath()
def cinterforgeSteamTradingCardsPath():
    return cinterforgeCardsPath()
def cinterforgeSteamWorkshopDateCardsPath(now=None):
    current = now or datetime.now()
    return os.path.join(cinterforgeSteamWorkshopCardsPath(), current.strftime("%Y%m%d"))
def cinterforgeCraftMasterCardsPath():
    return cinterforgeCardsPath()
def cinterforgeTCGCardsPath():
    return cinterforgeCardsPath()
def cinterforgeRegistryCardsPath():
    return cinterforgeCardsPath()
def cinterforgeSourceCardsPath():
    return cinterforgeCardsPath()

def cinterforgeSafeCardFolderName(folder_name):
    value = str(folder_name or "").strip()
    value = value.replace("\\", "/").split("/")[-1]
    out = []
    for ch in value:
        if ch.isalnum() or ch in "._-":
            out.append(ch)
        else:
            out.append("_")
    value = "".join(out).strip("._ ")
    return value or "Unknown"

def cinterforgeSteamSubfolderName(folder_name):
    value = str(folder_name or "").replace("\\", "/").split("/")[-1].strip()
    key = value.lower().replace("_", " ").replace("-", " ")
    key = " ".join(key.split())
    if key == "dlc" or key == "dlcs":
        return "DLCs"
    if key == "workshop" or key == "workshops":
        return "Workshop"
    if key == "trading" or key == "trading card" or key == "trading cards":
        return "Trading Cards"
    return cinterforgeSafeCardFolderName(value)

def cinterforgeCardSectionAndFolderForTemplate(template_name):
    name = str(template_name or "").strip()
    parts = [part for part in name.split("-") if part]
    upper_name = name.upper()

    if upper_name.startswith("AICTRL-"):
        folder = parts[2] if len(parts) >= 3 else (parts[1] if len(parts) >= 2 else "Control")
        return "Control", cinterforgeSafeCardFolderName(folder)

    if upper_name.startswith("CRAFTMASTER-SKIN"):
        return "Skin", "SKIN"

    if upper_name.startswith("CRAFTMASTER-WORLD"):
        return "CraftMaster", "CRFT"

    if upper_name.startswith("CRAFTMASTER-"):
        folder = parts[1] if len(parts) >= 2 else "World"
        return "CraftMaster", cinterforgeSafeCardFolderName(folder)

    if upper_name.startswith(("SCRY-", "SCRY_", "UCREG-SCRY")):
        return "Registry", "SCRY"

    if upper_name.startswith(("PTCG-", "PTCG_", "UCREG-PTCG")):
        return "Registry", "PTCG"

    if upper_name.startswith(("YGDB-", "YGDB_", "UCREG-YGDB")):
        return "Registry", "YGDB"

    template_type_hint = cinterforge_template_type_code_hint(upper_name)
    if template_type_hint == "EXPC":
        return "TCG", "EXPC"
    if template_type_hint:
        return template_type_hint, template_type_hint
    # TCG/TBLT is not active in v1. Keep placeholder UI separate from saved-card storage.

    return "Control", cinterforgeSafeCardFolderName(parts[-1] if parts else "Control")

def cinterforgeCardFolderNameForTemplate(template_name):
    return cinterforgeCardSectionAndFolderForTemplate(template_name)[1]

def cinterforgeCardsPathForFolderName(folder_name):
    # v1 storage folders are UCI-derived, not template/color-derived.
    return os.path.join(cinterforgeCardsPath(), str(folder_name or "").strip("/\\"))

def cinterforgeCardsPathForTemplate(template_name):
    # Template name no longer determines storage location. Save/load paths must
    # be resolved from the generated UCI.
    return cinterforgeCardsPath()

def cinterforgeCardsPathForSave(template_name, uci, folder_name="", category=""):
    parsed = cinterforge_parse_generated_card_uci(uci)
    try:
        expected_type = cinterforge_card_type_code_for_category(category, template_name)
    except Exception as e:
        # The generated UCI is already the storage authority.  Unknown UI
        # categories/templates should not block newly introduced plugin card
        # types once a valid generated UCI has been allocated.
        print_log(f"[CinterForgeCardStorage] save path using generated UCI type {parsed['type_code']!r}; category/template lookup failed category={category!r} template={template_name!r} error={e}")
        expected_type = parsed["type_code"]
    if parsed["type_code"] != expected_type:
        cinterforge_fail(f"UCI type code {parsed['type_code']!r} does not match save category/template expected {expected_type!r}; uci={uci!r} template={template_name!r} category={category!r}")
    if folder_name:
        requested = str(folder_name).replace("-", "")
        if requested != parsed["date"]:
            cinterforge_fail(f"form date {folder_name!r} does not match UCI date {parsed['date']!r} for {uci!r}")
    return cinterforgeCardStoragePathForUCI(uci)

def cinterforgeCardsPathForCategory(category):
    # v1 card storage has exactly one physical layout:
    #   Cards/<SteamVisibleName> (<Publisher6>)/<Type>/<YYYYMMDD>/<UCI>.jpg
    # Category filtering is metadata/UI-level; path resolution is UCI-level.
    return cinterforgeCardsPath()



def cinterforge_source_card_index_path():
    return os.path.join(cinterforgeCardsPath(), "SourceCardIndex.json")

def cinterforge_load_source_card_index():
    path = cinterforge_source_card_index_path()
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("by_sha256", {})
                    return data
    except Exception as e:
        print_log(f"[SourceImport] failed loading source index: {e}")
    return {"version": 1, "by_sha256": {}}

def cinterforge_save_source_card_index(index):
    path = cinterforge_source_card_index_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(index or {"version": 1, "by_sha256": {}}, f, indent=2, sort_keys=True)
    os.replace(tmp, path)


_CINTERFORGE_SOURCE_CARD_TYPES = {
  "SRC3": {"family": "3d", "category": "source-3d"},
  "SRCA": {"family": "audio", "category": "source-audio"},
  "SRCI": {"family": "image", "category": "source-image"},
  "SRCT": {"family": "text", "category": "source-text"},
  "SRCV": {"family": "video", "category": "source-video"},
  "SRCF": {"family": "file", "category": "source-file"},
}

_CINTERFORGE_SOURCE_EXTENSIONS = {
  "SRC3": frozenset({"usdz", "usd", "usda", "usdc", "glb", "gltf", "obj", "fbx", "dae", "stl"}),
  "SRCA": frozenset({"wav", "mp3", "m4a", "aac", "ogg", "flac", "aiff", "aif"}),
  "SRCI": frozenset({"png", "jpg", "jpeg", "gif", "webp", "bmp", "tif", "tiff", "heic", "heif"}),
  "SRCT": frozenset({"txt", "json", "html", "htm", "css", "js", "csv", "md", "xml", "yaml", "yml", "ini", "log"}),
  "SRCV": frozenset({"mp4", "mov", "webm", "m4v", "avi", "mkv"}),
}


def cinterforge_source_type_definition(type_code):
  code = str(type_code or "").strip().upper()
  definition = _CINTERFORGE_SOURCE_CARD_TYPES.get(code)
  if definition is None:
    cinterforge_fail(f"unknown source card type code: {type_code!r}")
  return definition


def cinterforge_source_family_for_type_code(type_code):
  return cinterforge_source_type_definition(type_code)["family"]


def cinterforge_source_category_for_type_code(type_code):
  return cinterforge_source_type_definition(type_code)["category"]


def cinterforge_mime_family_to_type_code(mime, filename=""):
  mime_type = str(mime or "").split(";", 1)[0].strip().lower()
  leaf = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
  extension = leaf.rsplit(".", 1)[-1] if "." in leaf else ""

  if mime_type.startswith("image/"):
    return "SRCI"
  if mime_type.startswith("audio/"):
    return "SRCA"
  if mime_type.startswith("video/"):
    return "SRCV"
  if mime_type.startswith("model/"):
    return "SRC3"
  if mime_type.startswith("text/") or mime_type.endswith("+json") or mime_type.endswith("+xml"):
    return "SRCT"
  if mime_type in {"application/json", "application/xml"}:
    return "SRCT"

  for type_code, extensions in _CINTERFORGE_SOURCE_EXTENSIONS.items():
    if extension in extensions:
      return type_code

  return "SRCF"

def cinterforgeVaultPath():
    return cinterforgeCardsPath()
def cinterforgeScansPath():
    path = os.path.join(cinterforgeDocumentsPath(),"Scans")
    return path

if __name__ == "__main__":
    if os.environ.get("GATEWAY_INTERFACE", "").upper().startswith("CGI/"):
        cgi_main()
    else:
        raise SystemExit(main())
