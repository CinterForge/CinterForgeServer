"""Run IFPlayer's existing HTTP handlers inside Cinter's 20380 process.

There is no IFPlayer listening socket, reverse proxy, or child process. The
in-memory socket pair is a request/response adapter for the existing handler;
project staging and Code/Assets services remain owned by IFPlayer.
"""
from __future__ import annotations

import asyncio
import http.client
import json
import socket
import threading
from pathlib import Path
from urllib.parse import unquote

from aiohttp import web

from . import ifplayer

_ACTIVE = None
_LOCK = threading.RLock()
_PUBLIC_PREFIX = "/Code/IFPlayer"


def _catalog():
    return ifplayer._launch_catalog(ifplayer._repo_root())


def _select(requested: str) -> dict:
    global _ACTIVE
    catalog = _catalog()
    selected = next((story for story in catalog.values() if requested.casefold() in
                     {story.alias.casefold(), story.story_id.casefold()}), None)
    is_frobozz = requested.casefold() in {"frobozz", "story-frobozz"}
    if selected is None and not is_frobozz:
        raise ValueError(f"Unknown IFPlayer project: {requested}")
    selected_alias = "frobozz" if is_frobozz else selected.alias
    selected_story_id = "STORY-Frobozz" if is_frobozz else selected.story_id
    with _LOCK:
        if _ACTIVE is not None and _ACTIVE.ifplayer_project_alias == selected_alias:
            return {"ok": True, "story": selected_story_id, "alias": selected_alias, "reload": False}
        # play() stages the canonical Project/Runtime/Session exactly as the
        # standalone launcher does. embedded=True returns its handler host
        # without binding or serving any network socket.
        host = ifplayer.play_frobozz(embedded=True) if is_frobozz else ifplayer.play(selected_alias, embedded=True)
        previous = _ACTIVE
        _ACTIVE = host
        if previous is not None:
            previous.server_close()
        return {"ok": True, "story": selected_story_id, "alias": selected_alias, "reload": True}


def _forward(method: str, target: str, body: bytes, headers: dict) -> tuple[int, dict, bytes]:
    with _LOCK:
        host = _ACTIVE
    if host is None:
        raise RuntimeError("Select an IFPlayer project before accessing its editor services")
    client, worker = socket.socketpair()
    try:
        request_headers = {
            "Host": "127.0.0.1:20380",
            "Connection": "close",
            "Content-Length": str(len(body)),
        }
        # Preserve the original browser request semantics.  Code-OSS webviews,
        # service workers and workspace endpoints depend on headers that the
        # standalone IFPlayer server receives directly (not just Accept/Range).
        # Hop-by-hop headers must not be forwarded across the socket adapter.
        excluded = {
            "host", "connection", "content-length", "transfer-encoding",
            "keep-alive", "proxy-connection", "proxy-authenticate",
            "proxy-authorization", "te", "trailer", "upgrade",
        }
        for name, value in headers.items():
            if name.lower() not in excluded and value:
                request_headers[name] = value
        head = f"{method} {target} HTTP/1.0\r\n" + "".join(
            f"{key}: {value}\r\n" for key, value in request_headers.items()
        ) + "\r\n"
        # Handler execution and response consumption must be concurrent:
        # large assets cannot fit inside a socketpair's kernel buffer.
        errors = []

        def serve_request():
            try:
                host.RequestHandlerClass(worker, ("127.0.0.1", 0), host)
            except Exception as exc:
                errors.append(exc)
            finally:
                worker.close()

        handler_thread = threading.Thread(target=serve_request, daemon=True)
        handler_thread.start()
        client.sendall(head.encode("iso-8859-1") + body)
        response = http.client.HTTPResponse(client)
        response.begin()
        result = (response.status, dict(response.getheaders()), response.read())
        response.close()
        handler_thread.join(timeout=1)
        if errors:
            raise errors[0]
        return result
    finally:
        client.close()
        worker.close()

async def handle(request: web.Request) -> web.StreamResponse:
    path = request.path
    if path == "/ifplayer/api/projects":
        projects = [
            {"story_id": story.story_id, "title": story.title, "alias": story.alias}
            for story in _catalog().values()
        ]
        projects.sort(key=lambda item: item["title"].casefold())
        return web.json_response({"projects": projects})

    if path in {"/ifplayer/host/select-project", "/host/select-project"}:
        try:
            payload = await request.json()
            result = await asyncio.to_thread(_select, str(payload.get("story") or "").strip())
            return web.json_response(result)
        except (ValueError, KeyError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    if path in {"/ifplayer/host/story-list", "/host/story-list"}:
        with _LOCK:
            current = _ACTIVE.ifplayer_project_alias if _ACTIVE is not None else "catalog"
        return web.json_response({
            "ok": True,
            "current": current,
            "stories": [
                {"story": item.story_id, "alias": item.alias, "title": item.title}
                for item in _catalog().values()
            ],
        })

    # Before a project is selected, serve the actual checked-in catalog UI.
    # It can select a project through the same Cinter dispatcher, without
    # launching a listener or staging an arbitrary story at startup.
    if path.startswith(_PUBLIC_PREFIX + "/") and _ACTIVE is None and request.method in {"GET", "HEAD"}:
        source_root = ifplayer._editor_source_root()
        relative = unquote(path[len(_PUBLIC_PREFIX) + 1:])
        candidate = (source_root / relative).resolve()
        if candidate.is_relative_to(source_root) and candidate.is_file():
            return web.FileResponse(candidate)

    # Browser-facing IFPlayer files live under /Code/IFPlayer. IFPlayer's
    # existing root-absolute /host, /code, /assets and /rpg contracts also
    # reach this same dispatcher; the request handler sees its original path.
    target = request.rel_url.raw_path
    if target.startswith(_PUBLIC_PREFIX + "/"):
        target = target[len(_PUBLIC_PREFIX):]
    if request.rel_url.raw_query_string:
        target += "?" + request.rel_url.raw_query_string
    body = await request.read()
    try:
        status, response_headers, content = await asyncio.to_thread(
            _forward, request.method, target, body, dict(request.headers)
        )
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=503)

    headers = {
        key: value for key, value in response_headers.items()
        if key.lower() not in {"content-length", "transfer-encoding", "connection", "server", "date"}
    }
    location = headers.get("Location")
    if location and location.startswith("/") and not location.startswith("//"):
        headers["Location"] = _PUBLIC_PREFIX + location
    return web.Response(status=status, body=content, headers=headers)
