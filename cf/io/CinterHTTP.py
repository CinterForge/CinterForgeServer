"""
Asyncio port of your BaseHTTPRequestHandler server using aiohttp.web.

Key changes vs. old code:
- No asyncio.run() inside request handlers.
- Handlers are async and can `await gCinter.HandleCinterCommand(...)` directly.
- Multipart form parsing uses aiohttp's multipart reader.
- Loopback Host/Origin policy and no-cache headers applied via middleware.

Usage:
- If you already have an asyncio loop:
    await start_http(gCinter)
    await start_http_progress(gCinter)
    await start_http_files(gCinter)

- If the rest of the app is sync (start in background threads):
    start_http_in_thread(gCinter)
    start_http_progress_in_thread(gCinter)
    start_http_files_in_thread(gCinter)
"""

from __future__ import annotations

import asyncio
import os
import json
import hashlib
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, quote

from aiohttp import web

import requests  # kept for download_uri (sync) as in original
import zipfile
import mimetypes
import io

from cf.io.CinterUCI import writeEXIF
from cf.io.CinterFileIO import (
    cinterforgeDocumentsPath,
    cinterforgeScansPath,
    cinterforgeControlCardsPath,
    cinterforgeCraftMasterCardsPath,
    cinterforgeCardsPathForTemplate,
    cinterforgeCardsPathForSave,
    cinterforgeCardSectionAndFolderForTemplate,
    cinterforgeProgressImagesPath,
    resource_path,
    allocate_next_control_card_uci,
    peek_next_control_card_uci,
    cinterforgeTemplatesPath,
    cinterforgeSteamWorkshopCardsPath,
    cinterforge_parse_v1_card_uci,
    cinterforgeCardStoragePathForUCI,
    cinterforge_load_source_card_index,
    cinterforge_save_source_card_index,
    cinterforge_mime_family_to_type_code,
    cinterforge_source_family_for_type_code,
    cinterforge_source_category_for_type_code,
    cinterforgeRegistryArtworkCachePathForUCI,
    cinterforgeRuntimeAssetPath,
    handle_runtime_file_request,
    remember_last_loaded_card
)
from cf.io.CinterLog import print_log
from cf.io.CinterLocalHTTP import (
    LOOPBACK_HOST,
    LocalHTTPHandle,
    LocalHTTPThread,
    local_http_middleware,
    configure_native_authorization,
    start_local_listener,
)




# -----------------------------------------------------------------------------
# Global Cinter handle (mirrors your original "global gCinter")
# -----------------------------------------------------------------------------
gCinter = None


def clear_progress_images_for_new_image_job(reason: str = "image-job") -> int:
    """Remove stale Progress/Images outputs before the client starts polling.

    The frontend polls fixed names such as step_0000.jpg and current_image.jpg.
    If those files survive from a previous run, the first poll can render stale
    art before the new worker has written anything.  Keep this cleanup scoped to
    Progress/Images so job queue/status files under Progress/jobs are untouched.
    """
    removed = 0
    try:
        root = cinterforgeProgressImagesPath()
        os.makedirs(root, exist_ok=True)
        for name in os.listdir(root):
            path = os.path.join(root, name)
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
                removed += 1
            except FileNotFoundError:
                pass
            except Exception as exc:
                print_log(f"[progress-cleanup] failed removing {path}: {exc!r}")
        print_log(f"[progress-cleanup] cleared Progress/Images before {reason}: removed={removed}")
    except Exception as exc:
        print_log(f"[progress-cleanup] failed before {reason}: {exc!r}")
    return removed

class CinterRequestView:
    """
    I am not letting concurrent requests smash each other's state.
    This is a per-request overlay on top of the shared gCinter object.
    """
    def __init__(self, base):
        object.__setattr__(self, "_base", base)

    def __getattr__(self, name):
        return getattr(self._base, name)

    def __setattr__(self, name, value):
        # store request-local fields locally, not on base
        if name in ("httpRequest", "commandString", "form", "files", "discord_command"):
            self.__dict__[name] = value
        else:
            setattr(self._base, name, value)

# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------
def loadHTMLTemplate(cinter):
    html = "<HTML>Oops!</HTML>"
    with open(cinter.commandString, "r", encoding="utf-8") as f:
        html = str(f.read())

    html = html.replace(cinter.defaultPrompt, cinter.prompt)
    html = html.replace(cinter.defaultResponse, cinter.responseText)

    new_url = "http://localhost:20380/" + cinter.audioPath
    html = html.replace("http://localhost:20380/Assets/Audio/Hello.mp3", new_url)
    return html


def app_root() -> str:
    # Dev run
    return os.path.dirname(os.path.abspath(__file__))

def _try_serve_any_static_like_legacy(cinter, request: web.Request) -> Optional[web.StreamResponse]:
    API_PREFIXES = (
        "chat?",
        "title?",
        "image?",
        "ai?",
        "aistep?",
        "gallery?",
    )

    path = request.path.lstrip("/")          # "user" or "Assets/..."
    qs   = request.query_string              # "%2FTemplates%2FPlace%2FPlace.json"

    # Reconstruct the legacy command string for API detection, but keep static
    # file lookup deterministic: static paths are file paths, query strings are
    # cache-busters/parameters and never part of the on-disk filename.
    if path == "user" and qs:
        raw = "user?" + unquote(qs)          # "user?/Templates/Place/Place.json"
        static_raw = raw
    else:
        raw = unquote(request.path_qs.lstrip("/"))
        static_raw = unquote(path)

    # Let Cinter handle real API commands.  API commands intentionally use the
    # query string; static files intentionally do not.
    if raw.startswith(API_PREFIXES) or (path == "Code/Workspaces/app_mode.json" and "mode" in request.query):
        return None

    full_path = resource_path(static_raw)
    p = Path(full_path)
    if p.exists() and p.is_dir():
        p = p / "index.html"

    if p.exists() and p.is_file():
        if request.path in ("/", "/index.html"):
            file_size = p.stat().st_size
            print_log(f"[UI-HTTP] entrypoint path={p} bytes={file_size} content_type=text/html")
            if file_size == 0:
                print_log(f"[UI-HTTP][ERROR] Empty HTML entrypoint: {p}")
                return web.Response(status=500, text=f"Empty HTML entrypoint: {p}")
        return web.FileResponse(path=str(p))

    # If a static template asset is requested but missing on disk, try to serve it from the template zip
    try:
        raw_str = raw
        # Locate "/Templates/<template>/<asset>" in the raw command
        if "/Templates/" in raw_str:
            rest = raw_str.split("/Templates/", 1)[1]
            parts = rest.split('/', 1)
            template_name = parts[0]
            asset_path = parts[1] if len(parts) > 1 else ''
            if template_name:
                zip_path = os.path.join(cinterforgeTemplatesPath(), template_name + '.zip')
                if os.path.isfile(zip_path):
                    try:
                        with zipfile.ZipFile(zip_path, 'r') as zf:
                            # Find a member that endswith the requested asset path
                            member = None
                            for name in zf.namelist():
                                if not asset_path:
                                    continue
                                if name == asset_path or name.endswith('/' + asset_path) or name.endswith(asset_path):
                                    member = name
                                    break
                            if member:
                                data = zf.read(member)
                                mime_type = mimetypes.guess_type(asset_path)[0] or 'application/octet-stream'
                                headers = {'Content-Type': mime_type}
                                return web.Response(body=data, headers=headers)
                    except Exception as e:
                        print_log(f"_try_serve_any_static_like_legacy zip fallback failed: {e}")
                # If zip not present on disk, try reading embedded payload from any template card JPG
                try:
                    templates_dir = cinterforgeTemplatesPath()
                    if os.path.isdir(templates_dir):
                        for entry in os.listdir(templates_dir):
                            if not entry.lower().endswith('.jpg'):
                                continue
                            card_path = os.path.join(templates_dir, entry)
                            try:
                                from cf.io.CinterUCI import get_embedded_asset_from_card
                                result = get_embedded_asset_from_card(card_path, asset_path)
                                if result:
                                    data_bytes, mime_type = result
                                    headers = {'Content-Type': mime_type}
                                    return web.Response(body=data_bytes, headers=headers)
                            except Exception as e:
                                # keep trying other cards
                                continue
                except Exception:
                    pass
    except Exception:
        pass

    # print_log("_try_serve_any_static_like_legacy failed: " + full_path)
    return None



def is_cinter_command(cinter) -> bool:
    """
    Port of IsCinterCommand(). Sets cinter.commandString for prompt_text form submissions.
    """
    form = getattr(cinter, "form", None)
    if form is not None:
        api_string = "Code/API/"
        cmd = getattr(cinter, "commandString", "") or ""
        if api_string in cmd and ".json" not in cmd:
            return True

        # aiohttp -> dict[str,str]
        if isinstance(form, dict) and "prompt_text" in form:
            cinter.commandString = "image?" + cinter.machineName + " " + form["prompt_text"]
            return True

    return False


def handle_form_command_sync(cinter, request: web.Request):
    """
    Sync wrapper for the old HandleFormCommand behavior.
    Runs in a worker thread (so the aiohttp loop stays alive for streaming).

    If it is a Cinter command: runs cinter.HandleCinterCommand(cinter) (async) using asyncio.run().
    Otherwise: writes a report to cinter.httpRequest.wfile (streamed back to the client).
    """
    if is_cinter_command(cinter):
        asyncio.run(cinter.HandleCinterCommand(cinter))
        return

    # Not a command -> echo back report (legacy behavior)
    http_req = cinter.httpRequest
    form = cinter.form or {}

    http_req.send_response(200)
    http_req.send_header("Content-Type", "text/plain; charset=utf-8")
    http_req.end_headers()

    def _w(s: str):
        http_req.wfile.write(s.encode("utf-8"))

    _w(f"Client: {request.remote}\n")
    _w(f"User-agent: {request.headers.get('User-Agent','')}\n")
    _w(f"Path: {request.path_qs}\n")
    _w("Form data:\n")

    if isinstance(form, dict):
        for k, v in form.items():
            if k == "_files":
                for f in v:
                    _w(f'\tUploaded {f["field"]} as "{f["filename"]}" ({f["size"]} bytes)\n')
            else:
                _w(f"{k},{v}\n")


# -----------------------------------------------------------------------------
# Minimal adapter so legacy code that does:
#   cinter.httpRequest.send_response(...)
#   cinter.httpRequest.send_header(...)
#   cinter.httpRequest.end_headers()
#   cinter.httpRequest.wfile.write(...)
# still works, and can stream.
# -----------------------------------------------------------------------------
class CinterHttpRequestAdapter:
    def __init__(self, request: web.Request, loop: asyncio.AbstractEventLoop | None = None):
        self.request = request
        self._status = 200
        self._headers: dict[str, str] = {}
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._done = False

        # capture the aiohttp loop (pass in explicitly when you already have it)
        self._loop = loop or asyncio.get_running_loop()

        self.wfile = _WFile(self)
        ...


    # Legacy-ish API
    def send_response(self, code: int):
        self._status = int(code)

    def send_header(self, k: str, v: str):
        self._headers[str(k)] = str(v)

    def end_headers(self):
        pass

    # Streaming / response
    def _enqueue_from_any_thread(self, b: bytes):
        # Called from event loop thread OR worker thread.
        # Must be thread-safe.
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._queue.put_nowait, b)
        else:
            # Fallback for weird init timing
            try:
                self._queue.put_nowait(b)
            except Exception:
                pass

    def to_aiohttp_response(self) -> web.Response:
        # Build an in-memory response from queued chunks (GET code paths).
        chunks: list[bytes] = []
        while True:
            try:
                chunks.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break

        body = b"".join(chunks)
        headers = dict(self._headers)
        return web.Response(status=self._status, body=body, headers=headers)

    async def stream_response(self) -> web.StreamResponse:
        # Default to HTML chunks (your client assumes text/html)
        self._headers.setdefault("Content-Type", "text/plain; charset=utf-8")
        resp = web.StreamResponse(status=self._status, headers=self._headers)
        await resp.prepare(self.request)

        # Keep sending until _done and queue drained
        while True:
            try:
                chunk = await asyncio.wait_for(self._queue.get(), timeout=1.0)
                await resp.write(chunk)
            except asyncio.TimeoutError:
                # keepalive
                await resp.write(b"<!-- . -->\n")

            if self._done and self._queue.empty():
                break

        await resp.write_eof()
        return resp


class _WFile:
    def __init__(self, adapter: "CinterHttpRequestAdapter"):
        self._a = adapter

    def write(self, b: bytes):
        if not b:
            return
        data = bytes(b)

        # If we're on the event loop thread, push directly.
        if self._a._loop and self._a._loop.is_running():
            try:
                running = asyncio.get_running_loop()
                if running is self._a._loop:
                    self._a._queue.put_nowait(data)
                    return
            except RuntimeError:
                pass

            # If we're on a worker thread, schedule safely onto the loop.
            self._a._loop.call_soon_threadsafe(self._a._queue.put_nowait, data)
            return

        # Fallback (shouldn't happen)
        self._a._queue.put_nowait(data)

    def flush(self):
        return



# -----------------------------------------------------------------------------
# Request handlers
# -----------------------------------------------------------------------------
# NOTE: Virtual-folder routes are wired here to match the current CinterHTTP
# dispatcher style and keep this slice out of deeper server architecture. The
# cleaner long-term shape is a first-class Collection provider/router module
# that registers its own virtual-folder, catalog, and aggregate routes with the
# HTTP app during startup. That would make ownership clearer and keep CinterHTTP
# from growing more feature-specific branches, but it is a broader core change
# than this first persistence slice needs. This note can be removed once that
# direction has been read and either accepted or replaced.
async def handle_virtual_folder_get(request: web.Request) -> web.StreamResponse:
    """Handle Collection virtual-folder manifest reads."""
    try:
        from cf.io.CinterVirtualFolders import (
            get_virtual_folder,
            get_virtual_folder_storage_path,
            list_virtual_folders,
        )

        if request.path == "/api/v1/virtual-folders":
            ids = list_virtual_folders()
            return web.json_response({
                "ok": True,
                "ids": ids,
                "storage_root": str(get_virtual_folder_storage_path()),
            })

        manifest_id = unquote(request.path[len("/api/v1/virtual-folders/"):].strip("/"))
        manifest = get_virtual_folder(manifest_id)
        if manifest is None:
            return web.json_response({"ok": False, "error": "manifest not found", "id": manifest_id}, status=404)
        return web.json_response({"ok": True, "id": manifest_id, "manifest": manifest})
    except Exception as e:
        print_log(f"[VirtualFolder] GET route failed path={request.path!r}: {e!r}")
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def handle_virtual_folder_post(request: web.Request, path: str) -> web.StreamResponse:
    """Handle Collection virtual-folder manifest writes."""
    try:
        from cf.io.CinterVirtualFolders import (
            add_card_to_manifest,
            get_virtual_folder,
            save_virtual_folder,
            update_card_metadata_in_manifest,
        )

        payload = await request.json()
        if not isinstance(payload, dict):
            return web.json_response({"ok": False, "error": "Expected JSON object body"}, status=400)

        if path == "api/v1/virtual-folders":
            manifest_id = str(payload.get("id") or "").strip()
            manifest = payload.get("manifest") if isinstance(payload.get("manifest"), dict) else payload
            if not manifest_id:
                manifest_id = str(manifest.get("id") or "").strip()
            if not manifest_id:
                return web.json_response({"ok": False, "error": "manifest id is required"}, status=400)
            saved = save_virtual_folder(manifest_id, manifest)
            return web.json_response({"ok": bool(saved), "id": manifest_id, "manifest": saved})

        if path.startswith("api/v1/virtual-folders/") and path.endswith("/metadata"):
            manifest_id = unquote(path[len("api/v1/virtual-folders/"):-len("/metadata")].strip("/"))
            result = update_card_metadata_in_manifest(manifest_id, payload.get("updates"))
            if result is None:
                return web.json_response({"ok": False, "error": "metadata update failed", "id": manifest_id}, status=500)
            return web.json_response({"ok": True, "id": manifest_id, "updated": result["updated"], "manifest": result["manifest"]})

        manifest_id = unquote(path[len("api/v1/virtual-folders/"):-len("/cards")].strip("/"))
        card_ref = payload.get("card") if isinstance(payload.get("card"), dict) else payload
        card = add_card_to_manifest(manifest_id, card_ref)
        manifest = get_virtual_folder(manifest_id)
        return web.json_response({"ok": bool(card), "id": manifest_id, "card": card, "manifest": manifest})
    except Exception as e:
        print_log(f"[VirtualFolder] POST route failed path={path!r}: {e!r}")
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def handle_scryfall_metadata_post(request: web.Request) -> web.StreamResponse:
    """Resolve one virtual Magic card through the cached Scryfall provider."""
    try:
        from cf.io.CinterScryfallProvider import enrich_card, enrich_cards
        payload = await request.json()
        if not isinstance(payload, dict):
            return web.json_response({"ok": False, "error": "Expected JSON object body"}, status=400)
        if isinstance(payload.get("cards"), list):
            results = enrich_cards(payload.get("cards"))
            return web.json_response({"ok": True, "results": results})
        result = enrich_card(payload.get("set_code"), payload.get("collector_number"), payload)
        return web.json_response(result, status=200 if result.get("ok") else 502)
    except Exception as error:
        print_log(f"[ScryfallProvider] HTTP route failed: {error!r}")
        return web.json_response({"ok": False, "error": str(error)}, status=500)


async def handle_virtual_folder_delete(request: web.Request) -> web.StreamResponse:
    """Handle Collection virtual-folder manifest deletes."""
    try:
        from cf.io.CinterVirtualFolders import delete_virtual_folder

        manifest_id = unquote(request.path[len("/api/v1/virtual-folders/"):].strip("/"))
        if not manifest_id:
            return web.json_response({"ok": False, "error": "manifest id is required"}, status=400)
        deleted = delete_virtual_folder(manifest_id)
        if not deleted:
            return web.json_response({"ok": False, "error": "manifest not found", "id": manifest_id}, status=404)
        return web.json_response({"ok": True, "id": manifest_id})
    except Exception as e:
        print_log(f"[VirtualFolder] DELETE route failed path={request.path!r}: {e!r}")
        return web.json_response({"ok": False, "error": str(e)}, status=500)


_forge_model_jobs: dict[str, dict] = {}


def _forge_model_native_root():
    from cf.io.CinterIO import application_root
    return application_root(os.environ["CINTERFORGE_DESKTOP_USER_DATA_ROOT"])


async def _acquire_forge_model(model_id: str, root: Path, job: dict):
    import sys
    from cf.io.CinterPluginCatalog import desktop_forge_model_status
    script = Path(__file__).resolve().parents[2] / 'PluginsModelAcquisition/pipeline/build/models/model_pipeline.py'
    try:
        if not script.is_file():
            raise FileNotFoundError(f'Missing staged Plugins model acquisition: {script}')
        env = dict(os.environ, HF_HUB_OFFLINE='0', TRANSFORMERS_OFFLINE='0', HF_HUB_DISABLE_IMPLICIT_TOKEN='1')
        process = await asyncio.create_subprocess_exec(
            sys.executable, '-u', '-B', str(script), 'install-forge', '--model', model_id,
            '--application-root', str(root), env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            while line := await process.stdout.readline():
                text = line.decode('utf-8', errors='replace').strip()
                if text:
                    if text.startswith('[ForgeModelProgress] '):
                        progress = json.loads(text[len('[ForgeModelProgress] '):])
                        done, total = progress['downloaded_bytes'], progress['total_bytes']
                        if type(done) is not int or type(total) is not int or not 0 <= done <= total or total <= 0:
                            raise RuntimeError('Invalid native model progress receipt')
                        job.update(downloaded_bytes=done, total_bytes=total,
                                   message=f'Downloading {progress["member"]}')
                    else:
                        job['message'] = text[-600:]
                        print_log(f'[Forge.ModelAcquisition] {text}')
            status = await process.wait()
        except BaseException:
            if process.returncode is None:
                process.terminate()
                await process.wait()
            raise
        if status:
            raise RuntimeError(f'Acquisition exit={status}: {job.get("message", "")}')
        row = next(item for item in desktop_forge_model_status(root) if item['id'] == model_id)
        if not row['installed']:
            raise RuntimeError('Downloaded model is not a complete supported Diffusers layout')
        job.update(state='complete', message='Downloaded and layout verified; inference not yet tested')
    except asyncio.CancelledError:
        job.update(state='failed', message='Acquisition cancelled')
        raise
    except Exception as exc:
        print_log(f'[Forge.ModelAcquisition] {exc!r}')
        job.update(state='failed', message=str(exc))


async def handle_forge_models(request: web.Request) -> web.StreamResponse:
    if not os.environ.get('CINTERFORGE_DESKTOP_APP_ROOT') or not os.environ.get('CINTERFORGE_DESKTOP_USER_DATA_ROOT'):
        return web.json_response({'ok': False, 'error': 'Native Desktop only'}, status=403)
    try:
        from cf.io.CinterPluginCatalog import desktop_forge_model_status
        root = _forge_model_native_root()
        rows = desktop_forge_model_status(root)
        if request.method == 'POST':
            body = await request.json()
            model_id = body.get('model_id') if isinstance(body, dict) else None
            row = next((item for item in rows if item['id'] == model_id), None)
            if row is None:
                return web.json_response({'ok': False, 'error': 'Unknown Forge generation model'}, status=400)
            # First Forge entry and explicit retry use the same idempotent operation.
            if not row['installed'] and _forge_model_jobs.get(model_id, {}).get('state') != 'running':
                job = {'state': 'running', 'message': 'Resolving pinned model revision'}
                _forge_model_jobs[model_id] = job
                task = asyncio.create_task(_acquire_forge_model(model_id, root, job))
                job['_task'] = task
        return web.json_response({'ok': True, 'models': [dict(row, job={k: v for k, v in _forge_model_jobs.get(row['id'], {}).items() if k != '_task'}) for row in rows]})
    except Exception as exc:
        print_log(f'[Forge.ModelAcquisition] {exc!r}')
        return web.json_response({'ok': False, 'error': str(exc)}, status=500)


_forge_generation_job: dict = {}


def _native_generation_form(body, root):
    from cf.io.CinterPluginCatalog import desktop_forge_generation_models, native_generation_model
    if not isinstance(body, dict):
        raise ValueError('Expected a generation request object')
    row = next((row for row in desktop_forge_generation_models() if row['id'] == body.get('model_id')), None)
    model = native_generation_model(root / 'Models', row) if row else None
    if not model:
        raise ValueError('Select an installed native generation model')
    for field in ('source_image_uri', 'model_lora_path', 'model_lora_model_id', 'workflow_path', 'workflow', 'style_lora_id'):
        if body.get(field) not in (None, '', 'none'):
            raise ValueError('Native Mitsua currently supports prompt-to-image without source images, LoRAs or workflows')
    if body.get('model_loras_json') not in (None, '', '[]'):
        raise ValueError('Native Mitsua currently supports prompt-to-image without LoRAs')
    prompt = body.get('prompt_text') or body.get('prompt')
    negative = body.get('avoid_text') or ''
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8192 or not isinstance(negative, str) or len(negative) > 8192:
        raise ValueError('Invalid image prompt')
    steps = int(body.get('steps_amount') or 20)
    seed = int(body.get('seed_value') or 0)
    width, height = int(body.get('width') or 512), int(body.get('height') or 512)
    match = float(body.get('match_amount') or 100)
    if not (1 <= steps <= 100 and 0 <= seed <= 2**32-1 and 64 <= width <= 1024 and 64 <= height <= 1024 and not width % 8 and not height % 8 and 0 <= match <= 100):
        raise ValueError('Invalid image generation parameters')
    # Paths always come from the verified local catalog, never from the client.
    return dict(prompt_text=prompt, avoid_text=negative, steps_amount=str(steps), seed_value=str(seed), width=str(width), height=str(height), match_amount=str(match), model_id=model['id'], model_name=model['name'], model_runtime=model['model_runtime'], model_family=model['model_family'], model_path=model['model_path'], model_baked_diffusers_dir=model['model_baked_diffusers_dir'])


async def _run_native_forge_generation(form, job):
    from types import SimpleNamespace
    try:
        from cf.ai.CinterDraw import generate_image
        def run():
            return asyncio.run(generate_image(SimpleNamespace(form=form, generation_cancel_event=job['_cancel'], generation_step=lambda step: job.update(step=step, message='Diffusion'), generation_phase=lambda phase: job.update(message=phase))))
        result = await asyncio.to_thread(run)
        if job['_cancel'].is_set():
            job.update(state='cancelled', message='Generation cancelled')
        elif not Path(result).is_file() or Path(result).stat().st_size == 0:
            raise RuntimeError('Image engine did not produce a save-ready JPEG')
        else:
            job.update(state='complete', message='Generation complete')
    except Exception as exc:
        print_log(f'[Native Forge generation] {exc!r}')
        job.update(state='cancelled' if job['_cancel'].is_set() else 'failed', message=str(exc))


async def handle_native_forge_generation(request):
    import threading
    import uuid
    if not os.environ.get('CINTERFORGE_DESKTOP_APP_ROOT') or not os.environ.get('CINTERFORGE_DESKTOP_USER_DATA_ROOT'):
        return web.json_response({'ok': False, 'error': 'Native Desktop only'}, status=403)
    try:
        if request.method == 'POST':
            body = await request.json()
            if isinstance(body, dict) and body.get('action') == 'cancel':
                if _forge_generation_job.get('state') != 'running' or body.get('job_id') != _forge_generation_job.get('id'):
                    return web.json_response({'ok': False, 'error': 'No matching active generation'}, status=409)
                _forge_generation_job['_cancel'].set()
                _forge_generation_job['message'] = 'Cancellation requested'
            else:
                if _forge_generation_job.get('state') == 'running':
                    return web.json_response({'ok': False, 'error': 'Generation already running'}, status=409)
                form = _native_generation_form(body, _forge_model_native_root())
                from cf.io.CinterFileIO import cinterforgeDLCAssetPath
                upscaler = Path(cinterforgeDLCAssetPath('Downloaded/realesrgan-x4plus/RealESRGAN_x4plus.pth'))
                if not upscaler.is_file():
                    raise ValueError(f'Required RealESRGAN upscaler model not found: {upscaler}')
                _forge_generation_job.clear()
                _forge_generation_job.update(id=uuid.uuid4().hex, state='running', step=0, steps=int(form['steps_amount']), message='Loading model', _cancel=threading.Event())
                _forge_generation_job['_task'] = asyncio.create_task(_run_native_forge_generation(form, _forge_generation_job))
        return web.json_response({'ok': True, 'job': {k: v for k, v in _forge_generation_job.items() if not k.startswith('_')}})
    except (ValueError, TypeError, OverflowError) as exc:
        return web.json_response({'ok': False, 'error': str(exc)}, status=400)
    except Exception as exc:
        print_log(f'[Native Forge generation] {exc!r}')
        return web.json_response({'ok': False, 'error': str(exc)}, status=500)


async def handle_native_forge_image(request):
    if not os.environ.get('CINTERFORGE_DESKTOP_APP_ROOT') or not os.environ.get('CINTERFORGE_DESKTOP_USER_DATA_ROOT'):
        return web.json_response({'error': 'Native Desktop only'}, status=403)
    names = {'current_image': 'current_image.jpg', 'current_image_depth_uint16.png': 'current_image_depth_uint16.png', 'current_image_depth_preview.jpg': 'current_image_depth_preview.jpg'}
    key = request.query_string.split('&', 1)[0]
    if key == 'preview':
        if request.query.get('job_id') != _forge_generation_job.get('id') or _forge_generation_job.get('state') != 'running':
            return web.json_response({'error': 'No matching active generation'}, status=404)
        step = int(_forge_generation_job.get('step') or 0)
        if step < 1:
            return web.json_response({'error': 'Preview not ready'}, status=404)
        # Preview is produced every second callback, with zero-based filenames.
        path = Path(cinterforgeProgressImagesPath()) / f'step_{((step - 1) // 2) * 2:04d}.jpg'
        if path.is_symlink() or not path.is_file():
            return web.json_response({'error': 'Preview not ready'}, status=404)
        return web.FileResponse(path, headers={'Cache-Control': 'no-store'})
    if key not in names:
        return web.json_response({'error': 'Unknown native Forge image'}, status=400)
    if _forge_generation_job.get('state') != 'complete':
        return web.json_response({'error': 'No completed native Forge image'}, status=404)
    path = Path(cinterforgeProgressImagesPath()) / names[key]
    if path.is_symlink() or not path.is_file():
        return web.json_response({'error': 'Image not found'}, status=404)
    return web.FileResponse(path)


async def handle_get(request: web.Request) -> web.StreamResponse:
    global gCinter
    cmd = unquote(request.path_qs.lstrip("/"))
    if request.path == "/nextControlCardUCI":
        try:
            category = request.query.get("category", "Control")
            template_name = request.query.get("template", "") or request.query.get("template_name", "") or ""
            source_registry_publisher = (
                request.query.get("source_registry_publisher", "")
                or request.query.get("sourcePublisher", "")
                or request.query.get("registry_publisher", "")
                or request.query.get("registry_uci", "")
                or request.query.get("source_registry_uci", "")
                or ""
            )
            payload = allocate_next_control_card_uci(gCinter, category=category, template_name=template_name, source_registry_publisher=source_registry_publisher)
            return web.json_response({"ok": True, **payload})
        except Exception as e:
            print_log(f"nextControlCardUCI failed: {e}")
            return web.json_response({"ok": False, "error": str(e)}, status=500)
    if request.path == "/api/v1/virtual-folders" or request.path.startswith("/api/v1/virtual-folders/"):
        return await handle_virtual_folder_get(request)
    if cmd.startswith("image?") or cmd.startswith("image%3F") or cmd.startswith("image?{"):
        # In Cinter mode, reject HTTP path to avoid duplicate job.
        return web.json_response({"ok": False, "error": "Use cinter.command for /image"}, status=409)

    if request.path == "/identifire/registry":
        from cf.io.CinterIdentifire import developer_registry_archive
        try:
            path = developer_registry_archive(request.query.get("publisher", ""))
        except PermissionError as error:
            return web.json_response({"ok": False, "error": str(error)}, status=403)
        except FileNotFoundError as error:
            return web.json_response({"ok": False, "error": str(error)}, status=404)
        except (ValueError, OSError, zipfile.BadZipFile) as error:
            return web.json_response({"ok": False, "error": str(error)}, status=400)
        return web.FileResponse(path, headers={"Content-Type": "application/zip", "Cache-Control": "no-store"})

    if request.path == "/identifire/image":
        import re
        name = request.query.get("name", "")
        if not os.environ.get("CINTERFORGE_DESKTOP_APP_ROOT") or not re.fullmatch(r"step_identifire_native_[a-f0-9]{32}\.png", name):
            return web.json_response({"ok": False, "error": "Invalid native scan image"}, status=403)
        path = Path(cinterforgeProgressImagesPath()) / name
        if path.is_symlink() or not path.is_file():
            return web.json_response({"ok": False, "error": "Scan image missing"}, status=404)
        return web.FileResponse(path)

    if request.path == "/native/forge-generation":
        return await handle_native_forge_generation(request)
    if request.path == "/native/forge-image":
        return await handle_native_forge_image(request)

    if request.path == "/native/forge-models":
        return await handle_forge_models(request)

    if request.path == "/native/feature-inventory":
        if not os.environ.get("CINTERFORGE_DESKTOP_APP_ROOT"):
            return web.json_response({"ok": False, "error": "Native Desktop only"}, status=403)
        try:
            from cf.ai.CinterBrain import desktop_feature_inventory
            return web.json_response(desktop_feature_inventory())
        except Exception as exc:
            print_log(f"[Native inventory] {exc!r}")
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    if request.path == "/automation/installed-plugins":
        try:
            import json as _json
            from pathlib import Path as _Path
            from cf.io.CinterFileIO import (
                cinterforgeInstallStorageRootPath,
                cinterforgeSyncPluginTemplatesFromInstalledDLCModels,
            )
            force_rebuild = str(request.query.get("force", "")).strip().lower() in ("1", "true", "yes", "on")
            if force_rebuild:
                cinterforgeSyncPluginTemplatesFromInstalledDLCModels(force=True)
            root = _Path(cinterforgeInstallStorageRootPath())
            if os.environ.get("CINTERFORGE_DESKTOP_USER_DATA_ROOT"):
                from cf.io.CinterIO import application_root
                root = application_root(os.environ["CINTERFORGE_DESKTOP_USER_DATA_ROOT"])
            manifest_path = root / "PlugIns" / "cinterforge_installed_plugins.json"
            if not manifest_path.is_file():
                return web.json_response({"ok": True, "entries": [], "manifest_path": str(manifest_path), "missing": True})
            data = _json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data["ok"] = True
                data["manifest_path"] = str(manifest_path)
                return web.json_response(data)
            return web.json_response({"ok": False, "error": "installed plugin manifest is not an object"}, status=500)
        except Exception as e:
            print_log(f"[CinterForgeAutomation] installed-plugins route failed: {e!r}")
            return web.json_response({"ok": False, "error": str(e)}, status=500)

    if request.path == "/automation/dlc-status":
        try:
            try:
                from cf.CinterForgeAutomation import handle_dlc_status_request
            except ModuleNotFoundError:
                import importlib.util
                automation_path = Path(__file__).resolve().parents[1] / "CinterForgeAutomation.py"
                if not automation_path.is_file():
                    raise
                spec = importlib.util.spec_from_file_location("CinterForgeAutomation", automation_path)
                if spec is None or spec.loader is None:
                    raise RuntimeError(f"Unable to load automation module from {automation_path}")
                module = importlib.util.module_from_spec(spec)
                import sys
                sys.modules[spec.name] = module
                spec.loader.exec_module(module)
                handle_dlc_status_request = module.handle_dlc_status_request
            return await handle_dlc_status_request(request)
        except Exception as e:
            print_log(f"[CinterForgeAutomation] dlc-status route failed: {e!r}")
            return web.json_response({"ok": False, "error": str(e)}, status=500)

    if request.path.startswith("/cinter/runtime/"):
        # Path-preserving runtime content route.  Embedded applications such as
        # IFPlayer are complete HTML trees whose CSS/JS/images use relative
        # sibling paths.  Serving the document through the older query-string
        # /cinter/file gateway would destroy that directory base.  Keep the
        # browser on CinterForge's existing HTTP origin while resolving the
        # relative runtime path internally through CinterFileIO.
        try:
            runtime_ref = unquote(request.path[len("/cinter/runtime/"):]).lstrip("/")
            if not runtime_ref:
                return web.Response(status=400, text="Missing runtime path", content_type="text/plain")
            resolved = cinterforgeRuntimeAssetPath(runtime_ref, must_exist=True)
            if not resolved or not os.path.isfile(resolved):
                print_log(f"[CinterHTTP.Runtime] missing ref={runtime_ref!r}")
                return web.Response(status=404, text="Runtime file not found", content_type="text/plain")
            content_type = mimetypes.guess_type(resolved)[0] or "application/octet-stream"
            print_log(f"[CinterHTTP.Runtime] served ref={runtime_ref!r}")
            return web.FileResponse(
                resolved,
                headers={
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                    "Content-Type": content_type,
                },
            )
        except Exception as e:
            print_log(f"[CinterHTTP.Runtime] route failed: {e!r}")
            return web.json_response({"ok": False, "error": str(e)}, status=500)

    if request.path == "/cinter/plugin-script":
        # Serve only a uniquely named, installed/staged plugin script.
        # Debug and Release share the same staged filesystem contract.
        import re
        from cf.io.CinterFileIO import cinterforgeInstallStorageRootPath

        template = str(request.query.get("template", "") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", template):
            return web.Response(status=400, text="Invalid plugin template name")

        if os.environ.get("CINTERFORGE_DESKTOP_APP_ROOT"):
            from cf.io.CinterPluginScripts import resolve_host_script
            try:
                script = resolve_host_script(Path(__file__).resolve().parents[2] / "PluginCode", template)
            except (ValueError, FileNotFoundError) as error:
                print_log(f"[CinterHTTP.Plugin] {error}")
                return web.Response(status=404, text=str(error))
            print_log(f"[CinterHTTP.Plugin] loading {template} from {script}")
            return web.FileResponse(script, headers={"Content-Type": "text/javascript", "Cache-Control": "no-store"})

        builds_root = Path(cinterforgeInstallStorageRootPath()).resolve()
        roots = [builds_root / "Assistants", builds_root / "DLC" / "Assistants"]
        candidates = []
        for root in roots:
            if not root.is_dir():
                continue
            for candidate in root.glob("*/PluginCode/" + template + ".js"):
                resolved = candidate.resolve()
                if resolved.is_file() and resolved.is_relative_to(root.resolve()):
                    candidates.append(resolved)

        candidates = sorted(set(candidates))
        if len(candidates) != 1:
            message = f"Expected one staged plugin for {template}; found {len(candidates)}: {candidates}"
            print_log("[CinterHTTP.Plugin] " + message)
            return web.Response(status=404 if not candidates else 409, text=message)

        print_log(f"[CinterHTTP.Plugin] loading {template} from {candidates[0]}")
        return web.Response(
            body=candidates[0].read_bytes(),
            content_type="text/javascript",
            headers={"Cache-Control": "no-store"},
        )

    if request.path == "/cinter/file":
        # Ordinary runtime Pack/Template/registry reads are owned by
        # CinterHTTP + CinterFileIO.  This route never imports automation.
        try:
            return await handle_runtime_file_request(request)
        except Exception as e:
            print_log(f"[CinterHTTP.File] route failed: {e!r}")
            return web.json_response({"ok": False, "error": str(e)}, status=500)

    if request.path == "/automation/file":
        # Preserve the automation file gateway exactly for generated plans,
        # staged template assets, documents:, build_cinterforge:, and cwd: refs.
        try:
            try:
                from cf.CinterForgeAutomation import handle_automation_file_request
            except ModuleNotFoundError:
                import importlib.util
                automation_path = Path(__file__).resolve().parents[1] / "CinterForgeAutomation.py"
                if not automation_path.is_file():
                    raise
                spec = importlib.util.spec_from_file_location("CinterForgeAutomation", automation_path)
                if spec is None or spec.loader is None:
                    raise RuntimeError(f"Unable to load automation module from {automation_path}")
                module = importlib.util.module_from_spec(spec)
                import sys
                sys.modules[spec.name] = module
                spec.loader.exec_module(module)
                handle_automation_file_request = module.handle_automation_file_request
            return await handle_automation_file_request(request)
        except Exception as e:
            print_log(f"[CinterForgeAutomation] file route failed: {e!r}")
            return web.json_response({"ok": False, "error": str(e)}, status=500)

    # static fast path
    static_resp = _try_serve_any_static_like_legacy(gCinter, request)
    if static_resp is not None:
        return static_resp

    cmd = unquote(request.path_qs.lstrip("/"))
    # print_log(f"GET: {cmd}")

    cinter = CinterRequestView(gCinter)
    cinter.commandString = cmd
    cinter.discord_command = False

    adapter = CinterHttpRequestAdapter(request)
    cinter.httpRequest = adapter

    try:
        await cinter.HandleCinterCommand(cinter)
    except Exception as error:
        # Only the authenticated native initialization request receives the
        # exception text. Preserve the real traceback in the service log.
        if (os.environ.get("CINTERFORGE_DESKTOP_APP_ROOT", "").strip()
                and request.path == "/Code/Workspaces/app_mode.json"
                and request.query.get("mode") == "Desktop"):
            import traceback
            print_log("[Desktop initialization] " + traceback.format_exc())
            return web.json_response({"ok": False, "error": f"{type(error).__name__}: {error}"}, status=500)
        raise

    # if legacy code wrote to cinter.httpRequest.wfile, return it
    return adapter.to_aiohttp_response()



async def handle_put(request: web.Request) -> web.StreamResponse:
    global gCinter

    filename = request.headers.get("filename", "")
    if not filename:
        return web.Response(status=400, text="Missing 'filename' header", content_type="text/plain")

    file_path = os.path.join(Path.home(), "Documents", "Uploads", filename)
    os.makedirs(os.path.dirname(file_path), exist_ok=True)

    data = await request.read()
    with open(file_path, "wb") as dst:
        dst.write(data)

    return web.Response(text="OK", content_type="text/plain")

def _run_async(coro):
    # I am in a worker thread here, so I need my own loop.
    return asyncio.run(coro)
from urllib.parse import unquote, quote, parse_qs

async def handle_post_multipart(request: web.Request) -> web.StreamResponse:
    global gCinter

    form_dict: dict[str, str] = {}
    files_dict: dict[str, object] = {}

    reader = await request.multipart()
    async for part in reader:
        name = part.name
        if not name:
            continue

        if part.filename:
            body = await part.read(decode=False)
            files_dict[name] = type(
                "Upload",
                (),
                {
                    "filename": part.filename,
                    "content_type": part.headers.get("Content-Type", ""),
                    "body": body,
                },
            )()
        else:
            form_dict[name] = await part.text()

    cinter = CinterRequestView(gCinter)
    cinter.commandString = unquote(request.path_qs.lstrip("/"))
    cinter.form = form_dict
    cinter.files = files_dict if files_dict else None
    cinter.discord_command = False

    adapter = CinterHttpRequestAdapter(request)
    cinter.httpRequest = adapter

    adapter.send_response(200)
    adapter.send_header("Content-Type", "text/html; charset=utf-8")
    adapter.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
    adapter.send_header("Pragma", "no-cache")
    adapter.send_header("Expires", "0")
    adapter.end_headers()
    adapter.wfile.write(b"<!-- ok -->\n")

    async def _run_plugin():
        try:
            await asyncio.to_thread(_run_async, cinter.HandleCinterCommand(cinter))
        except Exception as e:
            try:
                adapter.wfile.write(f"\n<!-- ERROR: {e} -->\n".encode("utf-8"))
            except Exception:
                pass
        finally:
            adapter._done = True

    asyncio.create_task(_run_plugin())
    return await adapter.stream_response()


def _single_qs_value(request: web.Request) -> str:
    """
    Supports both:
      /saveCard?<value>
      /saveExport?<value>
    and:
      /saveExport?name=<value>
    """
    qs = request.query_string or ""
    if not qs:
        return ""

    # If query_string is "name=foo.jpg" use that
    parsed = parse_qs(qs, keep_blank_values=True)
    if "name" in parsed and parsed["name"]:
        return unquote(parsed["name"][0])
    

    # If query_string is "name=foo.jpg" use that
    parsed = parse_qs(qs, keep_blank_values=True)
    if "metadata" in parsed and parsed["metadata"]:
        return unquote(parsed["metadata"][0])

    # Otherwise treat the whole query string as the value (legacy style)
    return unquote(qs)


def parse_json_string(json_data):
    import json
    try:
        data = json.loads(json_data)
        print(f"Successfully parsed data: {data}")
        return data
    except json.JSONDecodeError as e:
        print(f"Error decoding JSON: {e}")
        # Optionally, you can print the position of the error
        print(f"Error occurred at position: {e.pos}, line: {e.lineno}, column: {e.colno}")
        return None

async def handle_save_card(request: web.Request) -> web.StreamResponse:
    import os
    import json
    import asyncio
    import tempfile
    import traceback
    from pathlib import Path
    from aiohttp import web
    from PIL import Image

    # --- helpers ---
    def safe_join(base_dir: str, rel: str) -> str:
        """
        Join base_dir + rel, preventing rel from escaping base_dir via ../
        """
        base = Path(base_dir).resolve()
        target = (base / rel).resolve()
        if base != target and base not in target.parents:
            raise ValueError(f"Unsafe path: {rel}")
        return str(target)

    try:
        reader = await request.multipart()
    except Exception as e:
        print_log(f"handle_save_card failed to read multipart: {e!r}")
        return web.Response(status=400, text="Expected multipart/form-data", content_type="text/plain")

    print_log("handle_save_card parsing form data")
    form: dict[str, str] = {}
    image_data: bytes | None = None
    art_original_data: bytes | None = None
    source_image_data: bytes | None = None
    source_image_filename: str = ""
    asset_file_data: dict[str, dict[str, object]] = {}
    temp_paths: list[str] = []

    while True:
        part = await reader.next()
        if part is None:
            break

        if part.name == "card":
            image_data = await part.read()
        elif part.name == "art_original":
            art_original_data = await part.read()
        elif part.name == "source_image":
            source_image_data = await part.read()
            source_image_filename = str(part.filename or "").strip()
        elif part.name and str(part.name).startswith("card_asset_"):
            asset_file_data[str(part.name)] = {
                "filename": str(part.filename or "").strip(),
                "content_type": str(part.headers.get("Content-Type", "") or "").strip(),
                "data": await part.read()
            }
        else:
            try:
                form[part.name] = (await part.text()).strip()
            except Exception:
                # If a non-text field slips in, still avoid crashing the whole request.
                form[part.name] = ""

    print_log("handle_save_card parsed")

    if not image_data:
        print_log("Missing form field: card")
        return web.Response(status=400, text="Missing form field: card", content_type="text/plain")

    # v1 productized card storage requires a generated-card UCI before save.
    # No date repair and no legacy fallback: the UCI is the storage contract.
    folder_name = str(form.get("date") or "").strip()
    uci = str(form.get("uci") or "").strip()

    if not uci:
        print_log(f"[CinterForgeCardStorage][FATAL] handle_save_card missing required generated UCI. form={form}")
        return web.Response(status=400, text="metadata missing required generated UCI", content_type="text/plain")

    try:
        parsed_uci = cinterforge_parse_v1_card_uci(uci)
    except Exception as e:
        print_log(f"[CinterForgeCardStorage][FATAL] handle_save_card invalid generated UCI {uci!r}: {e!r}")
        return web.Response(status=400, text=f"invalid generated UCI: {e}", content_type="text/plain")

    if folder_name:
        normalized_form_date = folder_name.replace("-", "")
        if normalized_form_date != parsed_uci["date"]:
            print_log(f"[CinterForgeCardStorage][FATAL] form date {folder_name!r} does not match generated UCI date {parsed_uci['date']!r} for {uci!r}")
            return web.Response(status=400, text="form date does not match generated UCI date", content_type="text/plain")
    folder_name = parsed_uci["date"]
    form["date"] = folder_name
    form["uci_type_code"] = parsed_uci["type_code"]
    form["uci_publisher"] = parsed_uci["publisher"]
    form["uci_identifier"] = parsed_uci["identifier"]
    form["card_format_version"] = "3"
    form["storage_layout_version"] = "1.0"

    # Optional but referenced in your code; validate if you depend on it
    source_image_uri = form.get("source_image_uri", "").strip()

    # Build output folder
    template_name = str(form.get("template_name") or form.get("template") or form.get("template_id") or form.get("templateId") or "").strip()
    card_category = str(form.get("card_category", "") or form.get("cardCategory", "") or "").strip()

    category_key = card_category.lower().replace("_", "-").replace(" ", "-")
    if parsed_uci.get("type_code") == "VLTI" or category_key in ("vault-item", "vault", "vlti", "registry", "registry-card", "identified", "identified-card"):
        # Identified registry cards are saved as local Vault Items.
        # Physical storage is Cards/<user>/VLTI/<date>/; the source family
        # SCRY/PTCG/YGDB remains metadata, not the generated UCI type.
        card_section = "VLTI"
        card_folder = "VLTI"
        card_category = "vault-item"
    elif category_key in ("workshop", "workshops", "steam-workshop", "steam-workshops"):
        # Product v1.0: Workshop cards are generated cards with type WRKS.
        # The physical path is derived only from the UCI.
        card_section = "WRKS"
        card_folder = parsed_uci["date"]
        card_category = "steam_workshop"
    else:
        card_section, card_folder = cinterforgeCardSectionAndFolderForTemplate(template_name)
        if not card_category:
            card_category = card_section

    try:
        jpeg_base_path = cinterforgeCardsPathForSave(template_name, uci, folder_name, card_category)
    except Exception as e:
        print_log(f"[CinterForgeCardStorage][FATAL] save contract rejected uci={uci!r} template={template_name!r} category={card_category!r}: {e}")
        return web.Response(status=400, text=str(e), content_type="text/plain")

    form["card_section"] = card_section
    form["cardSection"] = card_section
    form["card_folder"] = card_folder
    form["cardFolder"] = card_folder
    form["card_category"] = card_category
    form["cardCategory"] = card_category

    print_log(f"handle_save_card route template={template_name!r} card_section={card_section!r} card_folder={card_folder!r} category={card_category!r} base={jpeg_base_path}")

    jpeg_folder_path = Path(jpeg_base_path)
    jpeg_folder_path.mkdir(parents=True, exist_ok=True)

    jpeg_path = str(jpeg_folder_path / f"{uci}.jpg")

    # Resolve source path safely (if provided)
    source_image_path = ""
    if source_image_uri:
        try:
            source_image_path = os.path.join(cinterforgeScansPath(), source_image_uri)
        except Exception as e:
            print_log(f"Invalid source_image_uri: {source_image_uri!r} error={e!r}")
            return web.Response(status=400, text="Invalid source_image_uri", content_type="text/plain")

    # art_original is optional. Some card types, such as CraftMaster Character,
    # intentionally save only the rendered card face plus non-artwork assets
    # (card thumbs and skins). In that case do not wait for the legacy
    # Progress/Images/current_image_original.jpg side file and do not pass a
    # stale artwork path into writeEXIF.
    artwork_path_for_exif = ""

    if art_original_data:
        suffix = ".jpg"
        fd, artwork_temp_path = tempfile.mkstemp(prefix="cinter_art_original_", suffix=suffix)
        os.close(fd)
        with open(artwork_temp_path, "wb") as temp_file:
            temp_file.write(art_original_data)
        artwork_path_for_exif = artwork_temp_path
        temp_paths.append(artwork_temp_path)

    try:
        # The client exports an upright Card face, independent of the GPU
        # texture coordinate system. Preserve JPEG pixels through EXIF packing;
        # do not apply a second vertical flip or a lossy JPEG re-encode.
        print_log(f"handle_save_card saving card to {jpeg_path}")
        with Image.open(io.BytesIO(image_data)) as img:
            img.load()
            if img.format != "JPEG":
                converted = io.BytesIO()
                img.convert("RGB").save(converted, format="JPEG", quality=95, subsampling=0)
                image_data = converted.getvalue()
        with open(jpeg_path, "wb") as f:
            f.write(image_data)
            f.flush()

        if artwork_path_for_exif:
            if not os.path.exists(artwork_path_for_exif):
                # Wait for explicitly supplied artwork temp file only. Missing
                # artwork is valid when the request omitted art_original.
                print_log(f"handle_save_card waiting for artwork at {artwork_path_for_exif}")
                for _ in range(120):  # up to ~12s at 0.1s
                    if os.path.exists(artwork_path_for_exif):
                        break
                    await asyncio.sleep(0.1)
                else:
                    return web.Response(status=500, text="Artwork not found in time", content_type="text/plain")

                # Small extra delay if something else is still writing the file
                await asyncio.sleep(0.2)
        else:
            print_log("handle_save_card no art_original supplied; saving card without bundled artwork")

        if source_image_data:
            source_suffix = Path(source_image_filename or source_image_uri or "source.bin").suffix or ".bin"
            fd, source_temp_path = tempfile.mkstemp(prefix="cinter_source_image_", suffix=source_suffix)
            os.close(fd)
            with open(source_temp_path, "wb") as temp_file:
                temp_file.write(source_image_data)
            source_image_path = source_temp_path
            temp_paths.append(source_temp_path)


        # Convert generic multipart card assets into embedded JSON blobs for writeEXIF.
        # The frontend sends a generic asset_manifest plus card_asset_N file parts.
        asset_list = []
        asset_manifest_raw = form.get("asset_manifest", "").strip()
        if asset_manifest_raw:
            try:
                asset_manifest = json.loads(asset_manifest_raw)
            except Exception as e:
                print_log(f"Invalid asset_manifest: {e!r}")
                asset_manifest = []

            if isinstance(asset_manifest, list):
                for index, asset in enumerate(asset_manifest):
                    if not isinstance(asset, dict):
                        continue

                    field_name = str(asset.get("field") or f"card_asset_{index}")
                    file_info = asset_file_data.get(field_name)
                    if not file_info:
                        continue

                    asset_bytes = file_info.get("data") or b""
                    if not asset_bytes:
                        continue

                    asset_path = str(asset.get("path") or asset.get("id") or file_info.get("filename") or f"assets/asset_{index}.bin").replace("\\", "/").lstrip("/")
                    asset_name = str(asset.get("name") or Path(asset_path).name or file_info.get("filename") or f"asset_{index}.bin")
                    mime_type = str(asset.get("mime") or file_info.get("content_type") or mimetypes.guess_type(asset_path)[0] or "application/octet-stream")
                    data_url = "data:" + mime_type + ";base64," + __import__("base64").b64encode(asset_bytes).decode("ascii")

                    asset_kind = str(asset.get("kind") or asset.get("type") or ("image" if mime_type.startswith("image/") else "file"))
                    asset_type = str(asset.get("type") or asset.get("kind") or asset_kind)
                    asset_role = str(asset.get("role") or "")

                    asset_list.append({
                        "id": str(asset.get("id") or asset_path),
                        "path": asset_path,
                        "name": asset_name,
                        "mime": mime_type,
                        "kind": asset_kind,
                        "type": asset_type,
                        "role": asset_role,
                        "encoding": "data-url",
                        "size": len(asset_bytes),
                        "dataUrl": data_url,
                        "metadata": asset.get("metadata") if isinstance(asset.get("metadata"), dict) else {}
                    })

        if asset_list:
            manifest_roles = {role: [item["path"] for item in asset_list if item.get("role") == role] for role in sorted(set(item.get("role", "") for item in asset_list if item.get("role")))}
            manifest_entrypoints = {}
            for item in asset_list:
                role = str(item.get("role") or "").lower()
                typ = str(item.get("type") or item.get("kind") or "").lower()
                if role in ("properties-json", "properties_json") or typ == "properties_json":
                    manifest_entrypoints["properties_json"] = item.get("path")
                    break

            package_manifest = {
                "format": "cinterforge.package_manifest",
                "version": "0.1",
                "package_id": uci,
                "entrypoints": manifest_entrypoints,
                "roles": manifest_roles
            }

            # Keep the asset index visible in both places.  Older/mobile readers
            # look at the main card JSON first, while newer readers can consume
            # the separate embedded JSON blobs that writeEXIF converts to
            # payload blocks.  Do not duplicate dataUrl bytes in the main card
            # JSON; it is only a lightweight index for discovery/UI.
            form["asset_list"] = [
                {k: v for k, v in item.items() if k not in ("dataUrl", "data_url", "bytes", "data")}
                for item in asset_list
            ]
            form["package_manifest"] = package_manifest
            form["__extra_json_blobs"] = json.dumps([
                {"name": "asset_list", "data": asset_list},
                {"name": "package_manifest", "data": package_manifest}
            ], ensure_ascii=False)
            form["asset_count"] = str(len(asset_list))

        # Normalize the core editable-card aliases before embedding.  Loaders and
        # templates across the project use both legacy and CinterUI names; keeping
        # them all in the card JSON restores old-card round-tripping behavior.
        if form.get("prompt_text") and not form.get("prompt"):
            form["prompt"] = form.get("prompt_text", "")
        if form.get("prompt") and not form.get("prompt_text"):
            form["prompt_text"] = form.get("prompt", "")
        if form.get("card_title") and not form.get("title"):
            form["title"] = form.get("card_title", "")
        if form.get("title") and not form.get("card_title"):
            form["card_title"] = form.get("title", "")
        if form.get("template_name"):
            form.setdefault("template", form.get("template_name", ""))
            form.setdefault("template_id", form.get("template_name", ""))
            form.setdefault("templateId", form.get("template_name", ""))
        if form.get("style_description") and not form.get("style_desc"):
            form["style_desc"] = form.get("style_description", "")

        # Write EXIF
        json_string = json.dumps(form, ensure_ascii=False)
        print_log(f"handle_save_card writing EXIF (len={len(json_string)})")
        try:
            writeEXIF(jpeg_path, json_string, artwork_path_for_exif, source_image_path)
        except Exception as e:
            print_log("writeEXIF FAILED: " + repr(e))
            print_log(traceback.format_exc())
            raise

        # Source-card indexing lives here because source cards now use the same
        # client-rendered /saveCard path as every other card.  Do not render or
        # compose a Source Card on the server; only record the saved card identity
        # and the original-source payload metadata after the normal save succeeds.
        try:
            normalized_category = str(form.get("card_category") or form.get("cardCategory") or "").strip().lower()
            is_source_card = (
                str(form.get("cardKind") or form.get("card_kind") or "").strip().lower() == "source-card"
                or str(form.get("card_type") or "").strip().lower() == "source-card"
                or normalized_category.startswith("source-")
                or str(form.get("uciType") or form.get("uci_type") or "").strip().upper().startswith("SRC")
            )
            if is_source_card and asset_list:
                source_item = None
                for item in asset_list:
                    role = str(item.get("role") or "").strip().lower()
                    if role in ("original-source", "original_source", "source-original"):
                        source_item = item
                        break
                if source_item:
                    meta = source_item.get("metadata") if isinstance(source_item.get("metadata"), dict) else {}
                    sha256 = str(form.get("sha256") or form.get("checksum") or meta.get("sha256") or meta.get("checksum") or "").strip().lower()
                    type_code = str(form.get("uciType") or form.get("uci_type") or meta.get("uciType") or meta.get("uci_type") or "").strip().upper()
                    if type_code not in {"SRC3", "SRCA", "SRCF", "SRCI", "SRCT", "SRCV"}:
                        type_code = cinterforge_mime_family_to_type_code(str(source_item.get("mime") or form.get("mimeType") or form.get("mime_type") or ""), str(source_item.get("name") or form.get("originalFilename") or form.get("original_filename") or ""))
                    family = cinterforge_source_family_for_type_code(type_code)
                    category = cinterforge_source_category_for_type_code(type_code)
                    record = {
                        "uci": uci,
                        "type_code": type_code,
                        "source_family": family,
                        "category": category,
                        "sha256": sha256,
                        "original_filename": str(form.get("originalFilename") or form.get("original_filename") or meta.get("originalFilename") or meta.get("original_filename") or source_item.get("name") or "source.bin"),
                        "mime_type": str(form.get("mimeType") or form.get("mime_type") or source_item.get("mime") or "application/octet-stream"),
                        "byte_size": int(meta.get("byteSize") or meta.get("byte_size") or source_item.get("size") or 0),
                        "card_path": jpeg_path,
                        "created": datetime.utcnow().isoformat() + "Z"
                    }
                    index = cinterforge_load_source_card_index()
                    if sha256:
                        index.setdefault("by_sha256", {})[sha256] = record
                    index.setdefault("by_uci", {})[uci] = record
                    cinterforge_save_source_card_index(index)
                    print_log(f"[SourceImport] indexed source card uci={uci} type={type_code} sha256={sha256}")
        except Exception as e:
            # The card save already succeeded.  Indexing should never make /saveCard
            # fail, but it should be visible in logs.
            print_log(f"[SourceImport] source-card indexing failed after save: {e!r}")

        return web.Response(text=jpeg_path, content_type="text/plain")

    except web.HTTPException:
        raise
    except Exception as e:
        print_log(f"handle_save_card failed: {e!r}")
        print_log(traceback.format_exc())
        return web.Response(status=500, text=str(e), content_type="text/plain")
    finally:
        for temp_path in temp_paths:
            try:
                if temp_path and os.path.exists(temp_path):
                    os.remove(temp_path)
            except Exception:
                pass


async def handle_source_card_import(request: web.Request) -> web.StreamResponse:
    """Legacy route disabled by design.

    Source cards render SOURCE-Timestamp on the client and then use the normal
    /saveCard endpoint.  CinterHTTP only packages embedded assets and updates the
    SourceCardIndex from the original-source payload manifest; it must not
    compose or render Source Card artwork server-side.
    """
    return web.json_response({
        "ok": False,
        "error": "sourceCardImport is deprecated. Source cards must be rendered client-side from SOURCE-Timestamp and saved through /saveCard."
    }, status=410)


async def handle_save_export(request: web.Request) -> web.StreamResponse:
    data = await request.read()

    name = _single_qs_value(request)
    if not name:
        return web.Response(status=400, text="Missing query string (name)", content_type="text/plain")

    # sanitize a bit
    name = name.replace("\\", "/").split("/")[-1]
    if not name.lower().endswith((".jpg", ".jpeg")):
        name += ".jpg"

    export_dir = os.path.join(cinterforgeDocumentsPath(), "Exports")
    os.makedirs(export_dir, exist_ok=True)

    export_path = os.path.join(export_dir, name)
    with open(export_path, "wb") as f:
        f.write(data)

    return web.Response(text=export_path, content_type="text/plain")


async def handle_post_command(request: web.Request) -> web.StreamResponse:
    """HTTP equivalent of native CinterBridge.request("cinter.command", {command}).

    Important: native Desktop does NOT route cinter.command through the
    aiohttp/HandleCinterCommand URL path. C++ calls:

        cinter.CinterDispatcher.HandleCinterCommandFromCpp(commandString, formJson)

    Browser mode has to provide that same second path. Sending /image?... back
    through CinterHTTP GET/POST commandString parsing strips/reshapes the payload
    and can fail before any worker job is queued.
    """
    try:
        payload = await request.json()
    except Exception as e:
        return web.json_response({"ok": False, "error": f"Expected JSON body: {e}"}, status=400)

    if not isinstance(payload, dict):
        return web.json_response({"ok": False, "error": "Expected JSON object body"}, status=400)

    command = str(payload.get("command") or payload.get("cmd") or "").strip()
    if not command:
        return web.json_response({"ok": False, "error": "Missing command"}, status=400)

    # Match the native bridge path: preserve the command exactly as JS sent it,
    # except for URL-decoding transport escaping. Do not lstrip('/'), do not set
    # cinter.commandString, and do not call HandleCinterCommand here.
    decoded_command = unquote(command)

    # IFPlayer Lobby launch/status are request/response control operations, not
    # fire-and-forget jobs. Return the dispatcher result on this HTTP path so
    # the Lobby receives the real viewerUrl/readiness result without depending
    # on the native bridge's accepted->done completion callback.
    # Normalize once to the command verb.  These IF operations are synchronous
    # request/response controls: they must never fall through to the generic
    # accepted->background-worker path, because startup needs the returned
    # story inventory immediately.
    normalized_command = decoded_command.strip().lstrip("/").casefold()
    command_verb = normalized_command.split("?", 1)[0].split(None, 1)[0] if normalized_command else ""
    synchronous_if_verbs = {
        "ifplayer/start",
        "ifplayer/status",
        "interactive-fiction/list",
        "interactive-fiction/status",
    }
    if command_verb in synchronous_if_verbs:
        try:
            from cf.CinterDispatcher import HandleCinterCommandFromCpp
            print_log(f"[cinter.command] synchronous IF dispatch verb={command_verb!r}")
            result = await asyncio.to_thread(HandleCinterCommandFromCpp, decoded_command, "")
            try:
                parsed = json.loads(str(result))
            except Exception:
                parsed = {"ok": False, "error": "IFPlayer dispatcher returned invalid JSON"}
            return web.json_response(parsed)
        except Exception as e:
            print_log(f"[cinter.command] synchronous IFPlayer dispatch failed: {e!r}")
            return web.json_response({"ok": False, "error": str(e)}, status=500)

    if decoded_command.lstrip().startswith("/image?") or decoded_command.lstrip().startswith("image?"):
        clear_progress_images_for_new_image_job("cinter.command /image")

    async def _run_cinter_dispatcher(command_string: str) -> None:
        try:
            from cf.CinterDispatcher import HandleCinterCommandFromCpp
        except Exception as e:
            print_log(f"[cinter.command] import HandleCinterCommandFromCpp failed: {e!r}")
            return

        try:
            print_log(f"[cinter.command] dispatch via CinterDispatcher command_prefix={command_string[:80]!r}")
            result = await asyncio.to_thread(HandleCinterCommandFromCpp, command_string, "")
            result_text = str(result)
            print_log(f"[cinter.command] dispatcher returned prefix={result_text[:160]!r}")
        except Exception as e:
            print_log(f"[cinter.command] dispatcher failed: {e!r}")
            try:
                import traceback
                print_log(traceback.format_exc())
            except Exception:
                pass

    try:
        asyncio.create_task(_run_cinter_dispatcher(decoded_command))
    except RuntimeError:
        # Defensive fallback for unusual loop contexts. This should not normally
        # run under aiohttp, but keeps the command path usable if called from a
        # non-running-loop test harness.
        await _run_cinter_dispatcher(decoded_command)

    # Native cinter.command sends an immediate accepted response while Python
    # queues/executes the command asynchronously. Mirror that behavior so Forge
    # can start progress polling immediately.
    return web.json_response({"ok": True, "phase": "accepted", "t": "cinter.command"})



async def handle_registry_artwork_cache(request: web.Request) -> web.StreamResponse:
    import os
    import traceback
    try:
        reader = await request.multipart()
    except Exception as e:
        print_log(f"[RegistryCache] failed to read multipart: {e!r}")
        return web.Response(status=400, text="Expected multipart/form-data", content_type="text/plain")

    form: dict[str, str] = {}
    image_data: bytes | None = None

    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name == "image" or part.name == "artwork" or part.name == "file":
            image_data = await part.read()
        else:
            try:
                form[part.name] = (await part.text()).strip()
            except Exception:
                form[part.name] = ""

    uci = str(form.get("uci") or form.get("registry_uci") or "").strip()
    if not uci:
        return web.Response(status=400, text="registry cache missing uci", content_type="text/plain")

    image_url = str(form.get("image_url") or form.get("artwork_url") or "").strip()
    if not image_data and image_url:
        if not image_url.lower().startswith(("http://", "https://")):
            return web.Response(status=400, text="registry cache image_url must be http(s)", content_type="text/plain")
        try:
            if os.environ.get("CINTERFORGE_DESKTOP_APP_ROOT"):
                # Desktop is an authenticated local service, not an arbitrary URL proxy.
                from urllib.parse import urlsplit
                parts = urlsplit(image_url)
                allowed_hosts = {"images.ygoprodeck.com", "images.scryfall.io", "cards.scryfall.io", "images.pokemontcg.io"}
                if (parts.scheme != "https" or parts.hostname not in allowed_hosts or parts.username
                        or parts.password or parts.port not in (None, 443)):
                    raise ValueError("Unsupported registry artwork origin")
                with requests.get(image_url, timeout=20, allow_redirects=False, stream=True) as response:
                    if response.status_code != 200:
                        raise ValueError(f"Registry artwork HTTP {response.status_code}")
                    chunks = bytearray()
                    for chunk in response.iter_content(65536):
                        chunks.extend(chunk)
                        if len(chunks) > 16 * 1024 * 1024:
                            raise ValueError("Registry artwork exceeds size limit")
                    image_data = bytes(chunks)
            else:
                response = requests.get(image_url, timeout=20)
                response.raise_for_status()
                image_data = response.content
            print_log(f"[RegistryCache] downloaded artwork uci={uci} url={image_url} bytes={len(image_data or b'')}")
        except Exception as e:
            print_log(f"[RegistryCache][FATAL] failed downloading artwork uci={uci!r} url={image_url!r}: {e!r}")
            return web.Response(status=400, text=f"registry cache image_url download failed: {e}", content_type="text/plain")

    if not image_data:
        return web.Response(status=400, text="registry cache missing image", content_type="text/plain")

    try:
        if os.environ.get("CINTERFORGE_DESKTOP_APP_ROOT"):
            import io
            from PIL import Image
            if len(image_data) > 16 * 1024 * 1024:
                raise ValueError("Registry artwork exceeds size limit")
            with Image.open(io.BytesIO(image_data)) as artwork:
                if artwork.width * artwork.height > 32_000_000:
                    raise ValueError("Registry artwork exceeds pixel limit")
                encoded = io.BytesIO()
                artwork.convert("RGB").save(encoded, format="JPEG", quality=95)
                image_data = encoded.getvalue()
        cache_path = cinterforgeRegistryArtworkCachePathForUCI(uci)
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        tmp_path = cache_path + ".tmp"
        with open(tmp_path, "wb") as f:
            f.write(image_data)
            f.flush()
        os.replace(tmp_path, cache_path)

        # Static serving maps /user?/Registry/... through resource_path().
        # Encode the path after user?/ because source-registry UCIs contain '#';
        # unencoded fragments are stripped by the browser before the request reaches
        # the server, which turns a valid cached file into a 404.
        root = os.path.realpath(os.path.join(os.path.dirname(cache_path), "../../../"))
        rel_path = os.path.relpath(cache_path, root).replace(os.sep, "/")
        rel_url = "/user?/" + quote("Registry/" + rel_path, safe="/")
        print_log(f"[RegistryCache] cached artwork uci={uci} path={cache_path}")
        return web.json_response({"ok": True, "uci": uci, "path": cache_path, "relative_path": "Registry/" + rel_path, "url": rel_url})
    except Exception as e:
        print_log(f"[RegistryCache][FATAL] failed caching artwork uci={uci!r}: {e}\n{traceback.format_exc()}")
        return web.Response(status=400, text=str(e), content_type="text/plain")




async def handle_cinter_json_action(request: web.Request) -> web.StreamResponse:
    """JSON endpoints for first-class Cinter CONV cards and local RAG discovery."""
    route = request.path.lstrip("/").strip()
    action = route
    if route.startswith("cinter.conversation."):
        action = route[len("cinter.conversation."):]
    elif route.startswith("cinter.feedback."):
        action = "feedback." + route[len("cinter.feedback."):]
    elif route == "cinter.models.list":
        action = "models.list"
    elif route in ("rag.pack.list", "rag.retrieve", "rag.status"):
        action = route
    try:
        payload = await request.json() if request.can_read_body else {}
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        return web.json_response({"ok": False, "error": "Expected JSON object body"}, status=400)
    try:
        from cf.ai.CinterBrain import handle_json_action
        result = handle_json_action(action, payload)
        status = 200 if result.get("ok", True) else 400
        return web.json_response(result, status=status)
    except Exception as e:
        print_log(f"[CinterBrain] JSON action failed route={route!r}: {e!r}")
        try:
            import traceback
            print_log(traceback.format_exc())
        except Exception:
            pass
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def handle_cinter_chat(request: web.Request) -> web.StreamResponse:
    """Streaming Cinter chat endpoint.

    Cinter uses this instead of the old /Code/API/Chat/chat.py plugin path.
    The response format remains line-oriented @@HOPE@@ JSON events so the current
    front-end stream renderer can consume it without broad UI changes.
    """
    global gCinter
    print_log(f"[CinterHTTP] chat request begin method={request.method} path={request.path} content_type={request.headers.get('Content-Type', '')!r}")
    form: dict[str, str] = {}
    files: dict[str, object] = {}

    try:
        if "multipart/form-data" in request.headers.get("Content-Type", ""):
            reader = await request.multipart()
            async for part in reader:
                if not part.name:
                    continue
                if part.filename:
                    body = await part.read(decode=False)
                    files[part.name] = type("Upload", (), {
                        "filename": part.filename,
                        "content_type": part.headers.get("Content-Type", ""),
                        "body": body,
                    })()
                else:
                    form[part.name] = await part.text()
        else:
            payload = await request.json()
            if isinstance(payload, dict):
                form = {str(k): json.dumps(v) if isinstance(v, (dict, list)) else str(v) for k, v in payload.items()}
    except Exception as e:
        print_log(f"[CinterHTTP][ERROR] chat request parse failed: {e!r}")
        return web.Response(status=400, text=f"Invalid Cinter chat request: {e}", content_type="text/plain")

    print_log(
        "[CinterHTTP] chat request parsed "
        f"conv_type={form.get('conv_type', '')!r} prompt_chars={len(form.get('prompt', ''))} "
        f"messages_chars={len(form.get('messages', ''))} model_id={form.get('llm_model_id', '')!r} "
        f"conversation_uci={form.get('conversation_uci', '')!r} files={list(files.keys())}"
    )

    response = web.StreamResponse(status=200, headers={
        "Content-Type": "text/plain; charset=utf-8",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
    })
    await response.prepare(request)

    async def write_event(evt: dict):
        try:
            line = "@@HOPE@@" + json.dumps(evt, ensure_ascii=False) + "\n"
            await response.write(line.encode("utf-8"))
        except Exception as e:
            print_log(f"[CinterBrain] stream write failed: {e!r}")

    cinter = CinterRequestView(gCinter)
    cinter.commandString = "cinter.chat?"
    cinter.form = form
    cinter.files = files if files else None
    cinter.discord_command = False
    cinter.httpRequest = None

    try:
        from cf.ai.CinterBrain import handle_chat_stream
        await handle_chat_stream(cinter, form, write_event)
    except Exception as e:
        print_log(f"[CinterBrain] chat failed: {e!r}")
        try:
            import traceback
            print_log(traceback.format_exc())
        except Exception:
            pass
        await write_event({"type": "error", "text": str(e)})
    finally:
        await response.write_eof()
        print_log(f"[CinterHTTP] chat request complete conv_type={form.get('conv_type', '')!r} conversation_uci={form.get('conversation_uci', '')!r}")
    return response

async def handle_identifire_native_cache(request: web.Request) -> web.StreamResponse:
    """Stage one Desktop Identifire RGBA frame for the shared native normalizer.

    This is transport only.  The pixels are streamed directly to disk so Automation
    does not accumulate multi-megabyte RGBA buffers in Python memory.  C++ resolves
    the returned ref relative to CraftMasterDirectory's Progress root.
    """
    try:
        width = int(request.query.get("width", "0"))
        height = int(request.query.get("height", "0"))
    except (TypeError, ValueError):
        width = 0
        height = 0

    if width < 64 or height < 64 or width > 4096 or height > 4096:
        print_log(f"[CinterForgeNativeIdentifire] input cache reject dimensions width={width} height={height}")
        return web.json_response({"ok": False, "error": "invalid native image dimensions"}, status=400)

    expected_bytes = width * height * 4
    progress_root = Path(cinterforgeProgressImagesPath()).parent
    cache_dir = progress_root / "IdentifireNative"
    cache_dir.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(prefix="identifire_native_", suffix=".rgba", dir=str(cache_dir))
    os.close(fd)
    tmp_path = Path(tmp_name)
    written = 0

    try:
        with tmp_path.open("wb") as output:
            async for chunk in request.content.iter_chunked(1024 * 1024):
                if not chunk:
                    continue
                written += len(chunk)
                if written > expected_bytes:
                    raise ValueError(f"RGBA byte count exceeded expected size: got>{expected_bytes}")
                output.write(chunk)

        if written != expected_bytes:
            raise ValueError(f"RGBA byte count mismatch: got={written} expected={expected_bytes}")

        ref = f"Progress/IdentifireNative/{tmp_path.name}"
        print_log(
            f"[CinterForgeNativeIdentifire] input cache wrote ref={ref!r} "
            f"path={str(tmp_path)!r} width={width} height={height} bytes={written}"
        )
        return web.json_response({"ok": True, "ref": ref, "width": width, "height": height, "bytes": written})
    except Exception as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        print_log(
            f"[CinterForgeNativeIdentifire] input cache failed path={str(tmp_path)!r} "
            f"width={width} height={height} bytes={written} error={exc!r}"
        )
        return web.json_response({"ok": False, "error": str(exc)}, status=400)


async def handle_post(request: web.Request) -> web.StreamResponse:
    content_type = request.headers.get("Content-Type", "")
    path = request.path.lstrip("/")  # "saveCard" / "saveExport" / etc.
    print_log(f"handle_post path={path!r} Content-Type={content_type}")
    # Dispatch by route before generic multipart handling.

    if path == "native/forge-generation":
        return await handle_native_forge_generation(request)

    if path == "native/forge-models":
        return await handle_forge_models(request)

    if path == "identifire/native-operation":
        if not os.environ.get("CINTERFORGE_DESKTOP_APP_ROOT"):
            return web.json_response({"ok": False, "error": "Native Desktop only"}, status=403)
        try:
            from cf.io.CinterIdentifire import execute
            return web.json_response(await asyncio.to_thread(execute, await request.json()))
        except Exception as exc:
            print_log(f"[Identifire] {exc!r}")
            return web.json_response({"ok": False, "error": str(exc)}, status=400 if isinstance(exc, ValueError) else 500)

    if path == "identifire/native-cache":
        return await handle_identifire_native_cache(request)

    if path == "lastLoadedCard":
        try:
            payload = await request.json()
            uci = str(payload.get("uci") or "").strip() if isinstance(payload, dict) else ""
            if not uci:
                return web.json_response({"ok": False, "error": "uci is required"}, status=400)
            if not remember_last_loaded_card(uci):
                return web.json_response({"ok": False, "error": "card is not a valid generated saved card"}, status=400)
            return web.json_response({"ok": True, "uci": uci})
        except Exception as exc:
            print_log(f"lastLoadedCard failed: {exc}")
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    if path == "api/v1/virtual-folders" or (path.startswith("api/v1/virtual-folders/") and (path.endswith("/cards") or path.endswith("/metadata"))):
        return await handle_virtual_folder_post(request, path)

    if path == "api/v1/metadata/scryfall/card":
        return await handle_scryfall_metadata_post(request)

    if path == "saveCard":
        return await handle_save_card(request)
    
    if path == "saveExport":
        return await handle_save_export(request)

    if path == "registryCache" or path == "cacheRegistryArtwork":
        return await handle_registry_artwork_cache(request)

    if path == "sourceCardImport":
        return web.json_response({
            "ok": False,
            "error": "sourceCardImport is deprecated. Source cards must be rendered client-side from SOURCE-Timestamp and saved through /saveCard."
        }, status=410)

    if path == "cinter.command":
        return await handle_post_command(request)

    if path in {"automation/plan", "cinter.automation.plan", "automation/replace-card", "automation/finalize-assets", "automation/stage-template-assets", "automation/cinter/results", "automation/identifire/next", "automation/identifire/results", "automation/identifire/failure"}:
        try:
            try:
                from cf.CinterForgeAutomation import (
                    handle_automation_plan_request,
                    handle_automation_replace_card_request,
                    handle_automation_finalize_assets_request,
                    handle_automation_stage_template_assets_request,
                    handle_cinter_automation_results_request,
                    handle_identifire_automation_next_request,
                    handle_identifire_automation_results_request,
                    handle_identifire_automation_failure_request,
                )
            except ModuleNotFoundError:
                # Embedded/debug launches may put cinter/io directly on sys.path.
                # Load the sibling cf/CinterForgeAutomation.py source file
                # instead of assuming a nested cinter.automation package.
                import importlib.util
                automation_path = Path(__file__).resolve().parents[1] / "CinterForgeAutomation.py"
                if not automation_path.is_file():
                    raise
                spec = importlib.util.spec_from_file_location("CinterForgeAutomation", automation_path)
                if spec is None or spec.loader is None:
                    raise RuntimeError(f"Unable to load automation module from {automation_path}")
                module = importlib.util.module_from_spec(spec)
                import sys
                sys.modules[spec.name] = module
                spec.loader.exec_module(module)
                handle_automation_plan_request = module.handle_automation_plan_request
                handle_automation_replace_card_request = module.handle_automation_replace_card_request
                handle_automation_finalize_assets_request = module.handle_automation_finalize_assets_request
                handle_automation_stage_template_assets_request = module.handle_automation_stage_template_assets_request
                handle_cinter_automation_results_request = module.handle_cinter_automation_results_request
                handle_identifire_automation_next_request = module.handle_identifire_automation_next_request
                handle_identifire_automation_results_request = module.handle_identifire_automation_results_request
                handle_identifire_automation_failure_request = module.handle_identifire_automation_failure_request
            if path == "automation/replace-card":
                return await handle_automation_replace_card_request(request)
            if path == "automation/finalize-assets":
                return await handle_automation_finalize_assets_request(request)
            if path == "automation/stage-template-assets":
                return await handle_automation_stage_template_assets_request(request)
            if path == "automation/identifire/next":
                return await handle_identifire_automation_next_request(request)
            if path == "automation/cinter/results":
                return await handle_cinter_automation_results_request(request)
            if path == "automation/identifire/results":
                return await handle_identifire_automation_results_request(request)
            if path == "automation/identifire/failure":
                return await handle_identifire_automation_failure_request(request)
            return await handle_automation_plan_request(request)
        except Exception as e:
            print_log(f"[CinterForgeAutomation] route failed: {e!r}")
            return web.json_response({"ok": False, "error": str(e)}, status=500)

    if path == "cinter.chat":
        return await handle_cinter_chat(request)

    if path.startswith("cinter.conversation.") or path.startswith("cinter.feedback.") or path in {"cinter.models.list", "rag.pack.list", "rag.retrieve", "rag.status"}:
        return await handle_cinter_json_action(request)
    
    if "multipart/form-data" in content_type:
        return await handle_post_multipart(request)



    return web.Response(status=404, text=f"Unknown POST route: {path}", content_type="text/plain")

# -----------------------------------------------------------------------------
# App / server startup
# -----------------------------------------------------------------------------
def _validate_cinter_startup() -> None:
    """Import and inspect the real Cinter backend during server startup.

    CinterBrain used to be imported only on the first UI request, allowing the
    application to report a healthy launch even when every Cinter route was
    already guaranteed to fail. Keep the HTTP server available, but make the
    Cinter failure explicit and complete in the launch log.
    """
    try:
        from cf.ai import CinterBrain as brain

        conv_types = sorted(str(key) for key in getattr(brain, "CONV_TYPES", {}).keys())
        catalog_path = getattr(brain, "_ASSISTANT_CATALOG_PATH", None)
        catalog_error = str(getattr(brain, "_ASSISTANT_CATALOG_ERROR", "") or "")
        print_log(
            f"[CinterStartup] backend import ok conversations={len(conv_types)} "
            f"types={','.join(conv_types)}"
        )
        if catalog_path:
            print_log(f"[CinterStartup] Assistant catalog ok path={catalog_path}")
        else:
            print_log(
                f"[CinterStartup][ERROR] Assistant catalog unavailable: "
                f"{catalog_error or 'no staged catalog path'}"
            )

        model_result = brain.model_manifest_response("CONV-CINTER")
        llm_models = model_result.get("llm_models") if isinstance(model_result, dict) else []
        defaults = model_result.get("defaults") if isinstance(model_result, dict) else {}
        print_log(
            f"[CinterStartup] model inventory ok llm_models={len(llm_models or [])} "
            f"default={json.dumps(defaults or {}, ensure_ascii=False, sort_keys=True)} "
            f"source={model_result.get('source', '') if isinstance(model_result, dict) else ''}"
        )

        rag_result = brain.rag_status_response("CONV-CINTER")
        print_log(
            f"[CinterStartup] RAG status state={rag_result.get('state', '')} "
            f"records={rag_result.get('records', 0)} packs={rag_result.get('packs', [])} "
            f"discovered={rag_result.get('discovered', [])}"
        )
        print_log("[CinterStartup] routes ready: cinter.chat, cinter.conversation.*, cinter.models.list, rag.*")
    except Exception as exc:
        print_log(f"[CinterStartup][FATAL] backend validation failed: {exc!r}")
        try:
            import traceback
            print_log(traceback.format_exc())
        except Exception:
            pass


async def handle_ifplayer_projects(request: web.Request) -> web.Response:
    """Expose the IFPlayer launch catalog without starting another HTTP server."""
    from cf.ifserver.engine.ifplayer import _launch_catalog, _repo_root

    # Use IFPlayer's own catalog authority; do not independently scan directories.
    catalog = _launch_catalog(_repo_root())
    projects = [
        {"story_id": story.story_id, "title": story.title, "alias": story.alias}
        for story in catalog.values()
    ]
    projects.sort(key=lambda project: project["title"].casefold())
    return web.json_response({"projects": projects})


async def creative_suite_handle(request: web.Request) -> web.Response:
    """Load the existing optional Suite owner only for an actual Suite request."""
    from cf.io.CreativeSuiteRoutes import handle

    return await handle(request)


def _make_app(native_token: str | None = None) -> web.Application:
    app = web.Application(middlewares=[local_http_middleware])
    configure_native_authorization(app, native_token)
    # The native Terminal owns IF execution, project selection and authoring
    # routes on its own HTTP origin. Its private CinterCore child is the Card
    # service, not a second IFPlayer host. Importing embedded_http here would
    # execute the maintainer's project migration and load source-only Series
    # metadata before a packaged Card service can even bind its listener.
    desktop_card_service = bool(os.environ.get("CINTERFORGE_DESKTOP_APP_ROOT", "").strip())
    if desktop_card_service:
        if native_token is None:
            raise RuntimeError("Desktop Card service requires a native session credential")
    else:
        # Preserve the standalone IFPlayer service for its existing callers.
        app.router.add_get("/ifplayer/api/projects", handle_ifplayer_projects)
        from cf.ifserver.engine.embedded_http import handle as handle_embedded_ifplayer
        for prefix in ("/ifplayer/host", "/Code/IFPlayer", "/host", "/code", "/codeoss", "/assets", "/rpg"):
            app.router.add_route("*", prefix + "/{tail:.*}", handle_embedded_ifplayer)
        app.router.add_get("/runtime-identity", handle_embedded_ifplayer)
    app.router.add_route("GET", "/creative-suite/{tail:.*}", creative_suite_handle)
    app.router.add_route("POST", "/creative-suite/{tail:.*}", creative_suite_handle)
    app.router.add_route("HEAD", "/cinter/file", handle_get)
    app.router.add_route("HEAD", "/identifire/image", handle_get)
    app.router.add_route("HEAD", "/identifire/registry", handle_get)
    app.router.add_route("GET", "/{tail:.*}", handle_get)
    app.router.add_route("POST", "/{tail:.*}", handle_post)
    app.router.add_route("PUT", "/{tail:.*}", handle_put)
    app.router.add_route("DELETE", "/api/v1/virtual-folders/{tail:.*}", handle_virtual_folder_delete)
    app.router.add_route("OPTIONS", "/{tail:.*}", lambda r: web.Response(text="OK", content_type="text/plain"))
    return app


async def _start_one(cinter, host: str, port: int, *, native_token: str | None = None) -> LocalHTTPHandle:
    if host != LOOPBACK_HOST:
        raise ValueError("Desktop CinterHTTP requires an IPv4 loopback listener")
    global gCinter
    gCinter = cinter

    _validate_cinter_startup()
    app = _make_app(native_token)
    return await start_local_listener(app, host, port)



async def start_http(cinter, *, native_token: str | None = None) -> LocalHTTPHandle:
    return await _start_one(cinter, LOOPBACK_HOST, cinter.serverPort, native_token=native_token)


async def start_http_progress(cinter, *, native_token: str | None = None) -> LocalHTTPHandle:
    return await _start_one(cinter, LOOPBACK_HOST, cinter.progressPort, native_token=native_token)


async def start_http_files(cinter, *, native_token: str | None = None) -> LocalHTTPHandle:
    return await _start_one(cinter, LOOPBACK_HOST, cinter.fileBrowserPort, native_token=native_token)


# -----------------------------------------------------------------------------
# "Start in background from sync code" helpers
# -----------------------------------------------------------------------------
def _run_app_in_thread(name: str, port: int, cinter, *, native_token: str | None = None) -> LocalHTTPThread:
    return LocalHTTPThread(
        name, lambda: _start_one(cinter, LOOPBACK_HOST, port, native_token=native_token)
    ).start_and_wait()


def start_http_in_thread(cinter, *, native_token: str | None = None) -> LocalHTTPThread:
    return _run_app_in_thread("CinterHTTP", cinter.serverPort, cinter, native_token=native_token)


def start_http_progress_in_thread(cinter, *, native_token: str | None = None) -> LocalHTTPThread:
    return _run_app_in_thread("CinterHTTPProgress", cinter.progressPort, cinter, native_token=native_token)


def start_http_files_in_thread(cinter, *, native_token: str | None = None) -> LocalHTTPThread:
    return _run_app_in_thread("CinterHTTPFiles", cinter.fileBrowserPort, cinter, native_token=native_token)


# -----------------------------------------------------------------------------
# download_uri port (kept synchronous, same behavior)
# -----------------------------------------------------------------------------
def download_uri(uri, path, replaceIfExists):
    print_log(f"download_uri {uri} to {path}")
    if os.path.exists(path) and replaceIfExists:
        os.remove(path)

    try:
        if not os.path.exists(path):
            download_data = None
            if uri.startswith("file://"):
                local_path = uri.split("://", 1)[1]
                if not os.path.exists(local_path):
                    print_log("Missing " + local_path)
                    return False
                with open(local_path, "rb") as f:
                    download_data = f.read()
            else:
                download_data = requests.get(uri).content

            with open(path, "wb") as handler:
                handler.write(download_data)
    except Exception as e:
        print_log(f"An unexpected error occurred: {e}")
        return False
    finally:
        return True
