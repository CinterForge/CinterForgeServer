"""Creative Suite HTTP routes served by the existing Cinter aiohttp listener.

The installed Creative Suite package supplies the catalog and application logic.
No second HTTP server or Python child process is required.
"""
from __future__ import annotations

import importlib.util
import json
import mimetypes
import platform
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web

from cinter.io.CinterFileIO import cinterforgeInstallStorageRootPath

_module = None
_module_lock = threading.Lock()


def suite_root() -> Path:
    builds = Path(cinterforgeInstallStorageRootPath()).resolve()
    if builds.name.casefold() != "builds" and (builds / "Builds").is_dir():
        builds = builds / "Builds"
    return builds / "CreativeSuite"


def load_suite():
    global _module
    with _module_lock:
        if _module is not None:
            return _module
        root = suite_root()
        script = root / "server.py"
        if not script.is_file():
            raise FileNotFoundError(f"Creative Suite is not installed: {script}")
        spec = importlib.util.spec_from_file_location("cinter_installed_creative_suite", script)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Cannot load Creative Suite: {script}")
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(root))
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(str(root))
        for name in module.APPS:
            state = module.STORAGE / name / "state.json"
            if state.is_file():
                module.JOBS[name] = json.loads(state.read_text(encoding="utf-8"))
        _module = module
        return module


def status() -> dict:
    root = suite_root()
    ready = (root / "server.py").is_file()
    return {"ok": ready, "active": ready, "ready": ready,
            "url": "http://127.0.0.1:20380/creative-suite/"}


def _json(value, status_code=200):
    return web.json_response(value, status=status_code)


def _file(root: Path, relative: str):
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root.resolve()) or not candidate.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(candidate)


async def handle(request: web.Request) -> web.StreamResponse:
    # The encoder is part of the same local HTTP service as the Creative Suite.
    if request.match_info.get("tail", "").strip("/").startswith("media-encoder"):
        from cinter.creativeSuite.MediaEncoder import handle as media_encoder_handle
        tail = request.match_info["tail"].removeprefix("media-encoder").lstrip("/")
        return await media_encoder_handle(request, tail=tail)
    suite = load_suite()
    path = request.match_info.get("tail", "").strip("/")
    if request.method == "GET":
        if path == "api/apps":
            with suite.LOCK:
                states = {name: dict(suite.JOBS.get(name, {})) for name in suite.APPS}
            return _json({"apps": list(suite.APPS.values()), "states": states,
                          "platform": platform.system(), "architecture": platform.machine()})
        if path == "api/converter-formats":
            from cinter.creativeSuite.CreativeSuiteFormats import inventory
            return _json(await __import__("asyncio").to_thread(inventory))
        if path in ("formats", "formats.html"):
            return _file(suite.ROOT, "formats.html")
        if path == "api/database-status":
            return _json({"databases": {name: suite.database_state(suite_root().parent, name)
                                        for name in suite.DATABASES}})
        if path == "api/search":
            query = request.query.get("q", "").strip()
            provider = request.query.get("source", "").strip().lower()
            try:
                limit = max(1, min(50, int(request.query.get("limit", "12"))))
            except ValueError:
                return _json({"error": "Invalid limit"}, 400)
            if not query:
                return _json({"query": "", "sources": []})
            requested = (provider,) if provider else suite.search_backend.PROVIDERS
            if any(item not in suite.search_backend.PROVIDERS for item in requested):
                return _json({"error": "Unknown provider"}, 400)
            sources = []
            for item in requested:
                try:
                    sources.append(suite.search_backend.search_provider(suite_root().parent, item, query, limit))
                except Exception as error:
                    sources.append({"provider": item, "results": [], "error": str(error)})
            return _json({"query": query, "sources": sources})
        if path == "api/openclipart-svg":
            identifier = request.query.get("id", "").strip()
            if not identifier:
                return _json({"error": "Missing Openclipart id"}, 400)
            try:
                payload = suite.search_backend.read_openclipart_svg(suite_root().parent, identifier)
            except FileNotFoundError as error:
                return _json({"error": str(error)}, 404)
            return web.Response(body=payload, content_type="image/svg+xml")
        if path == "api/media":
            relative = request.query.get("path", "").strip()
            if not relative:
                return _json({"error": "Missing media path"}, 400)
            return _file(suite_root().parent, relative)
        if path in ("", "index.html"):
            return _file(suite.ROOT, "index.html")
        if path == "sources":
            return _file(suite.ROOT, "DataSources/index.html")
        if path == "data_sources.json":
            return _file(suite.ROOT, "DataSources/data_sources.json")
        if path in ("DataSources/index.html", "DataSources/data_sources.json") or path.startswith("assets/"):
            return _file(suite.ROOT, path)
        raise web.HTTPNotFound()

    if request.method != "POST":
        raise web.HTTPMethodNotAllowed(request.method, ["GET", "POST"])
    allowed = {"api/install", "api/launch", "api/remove", "api/generate-styles", "api/install-database"}
    if path not in allowed:
        raise web.HTTPNotFound()
    origin = request.headers.get("Origin")
    if origin:
        from urllib.parse import urlparse
        origin_url = urlparse(origin)
        if origin_url.hostname not in ("127.0.0.1", "localhost", "::1") or origin_url.port != 20380:
            return _json({"error": "Cross-origin writes are forbidden"}, 403)
    if request.content_length is not None and request.content_length > 4096:
        return _json({"error": "Invalid body size"}, 400)
    try:
        raw = await request.read()
        if len(raw) > 4096:
            return _json({"error": "Invalid body size"}, 400)
        body = json.loads(raw) if raw else {}
        if path == "api/install-database":
            provider = str(body.get("provider") or "").strip().lower()
            if provider not in suite.DATABASES:
                return _json({"error": "Unknown database provider"}, 400)
            server = SimpleNamespace(builds=suite_root().parent, repo_root=suite_root().parent.parent,
                                     cloudflare_config=Path.home() / "cfdev" / "config.json")
            return _json({"ok": True, "database": await __import__("asyncio").to_thread(suite.install_database, server, provider)})
        if path == "api/generate-styles":
            from CFStyleGenerator.generate_cf_styles import generate, validate
            style = json.loads((suite.ROOT / "CFStyleGenerator" / "CFStyle.json").read_text())
            validate(style)
            return _json({"report": await __import__("asyncio").to_thread(generate, style, suite.STYLES)})
        name = body.get("name")
        if name not in suite.APPS:
            return _json({"error": "Unknown application"}, 400)
        if path == "api/install":
            with suite.LOCK:
                if suite.JOBS.get(name, {}).get("phase") in ("queued", "downloading", "installing", "awaiting-browser-download"):
                    return _json({"error": "Installation already running"}, 409)
                suite.JOBS[name] = {"phase": "queued"}
            threading.Thread(target=suite.run_install, args=(name,), daemon=True).start()
            return _json({"ok": True, "name": name}, 202)
        if path == "api/remove":
            with suite.LOCK:
                state = dict(suite.JOBS.get(name, {}))
                if state.get("phase") in ("queued", "downloading", "installing", "awaiting-browser-download"):
                    return _json({"error": "Installation in progress"}, 409)
                installed_text = state.get("installedPath")
                if not installed_text:
                    return _json({"error": "No verified installation"}, 409)
                installed = Path(installed_text).resolve()
                app_folder = (suite.STORAGE / name).resolve()
                if not installed.is_relative_to(app_folder) or installed == app_folder:
                    return _json({"error": "Invalid installation path"}, 400)
                if installed.is_dir():
                    suite.shutil.rmtree(installed)
                elif installed.exists():
                    installed.unlink()
                suite.JOBS[name] = {"phase": "not installed", "message": "Application removed."}
                snapshot = dict(suite.JOBS[name])
                (app_folder / "state.json").write_text(json.dumps(snapshot, indent=2) + "\n")
            return _json({"ok": True, "name": name, "state": snapshot})
        await __import__("asyncio").to_thread(suite.launch, name)
        return _json({"ok": True, "name": name})
    except Exception as error:
        return _json({"error": str(error)}, 400)
