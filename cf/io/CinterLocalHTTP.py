"""Loopback HTTP access policy and supervised asyncio listener lifecycle.

The managed native listener also requires a private process credential.
Neither mode authenticates a hosted account.
"""
from __future__ import annotations

import asyncio
import json
from http.server import SimpleHTTPRequestHandler
import os
from pathlib import Path
from http.client import HTTPException
from concurrent.futures import Future
from dataclasses import dataclass
import threading
import re
import secrets
from typing import BinaryIO, TextIO
from urllib.parse import urlsplit

from aiohttp import web

from cf.io.CinterLog import print_log


LOOPBACK_HOST = "127.0.0.1"
NATIVE_TOKEN_HEADER = "X-CPH-Token"
_NATIVE_TOKEN = web.AppKey("native_http_token", str)


class RangeStaticHandler(SimpleHTTPRequestHandler):
    """Serve bounded single-byte ranges from the existing static path resolver."""
    def end_headers(self):
        self.send_header('Accept-Ranges', 'bytes')
        super().end_headers()

    def send_head(self):
        self._range_count = None
        requested = self.headers.get('Range') if self.command == 'GET' and not self.headers.get('If-Range') else None
        path = self.translate_path(self.path)
        if requested is None or not os.path.isfile(path):
            return super().send_head()
        try:
            stream = open(path, 'rb')
        except OSError:
            self.send_error(404, 'File not found')
            return None
        try:
            info = os.fstat(stream.fileno())
            size = info.st_size
            match = re.fullmatch(r'bytes=([0-9]*)-([0-9]*)', requested)
            start, end = size, size - 1
            if match and any(match.groups()):
                first, last = match.groups()
                try:
                    start = int(first) if first else max(0, size - int(last))
                    end = min(size - 1, int(last)) if first and last else size - 1
                except ValueError:
                    start = size
            if start >= size or end < start:
                stream.close()
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return None
            stream.seek(start)
            self._range_count = end - start + 1
            self.send_response(206)
            self.send_header('Content-Type', self.guess_type(path))
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.send_header('Content-Length', str(self._range_count))
            self.send_header('Last-Modified', self.date_time_string(info.st_mtime))
            self.end_headers()
            return stream
        except BaseException:
            stream.close()
            raise

    def copyfile(self, source, outputfile):
        remaining = self._range_count
        if remaining is None:
            return super().copyfile(source, outputfile)
        while remaining:
            data = source.read(min(remaining, 65536))
            if not data:
                raise OSError('Static file truncated during range response')
            outputfile.write(data)
            remaining -= len(data)


def validate_native_token(token: str) -> str:
    """Match Terminal's 36-byte URL-safe token format without logging it."""
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{48}", token):
        raise ValueError("Invalid desktop native session credential")
    return token


def read_native_token(stream: TextIO | BinaryIO) -> str:
    """Read one credential from a private launcher pipe, never argv or settings."""
    if stream.isatty():
        raise ValueError("Desktop native session requires a private launch pipe")
    line = stream.readline(50)
    if isinstance(line, bytes):
        try:
            line = line.decode("ascii")
        except UnicodeDecodeError:
            raise ValueError("Invalid desktop native session credential") from None
    if not line.endswith("\n"):
        raise ValueError("Missing or invalid desktop native session credential")
    return validate_native_token(line[:-1])


def watch_native_owner(pipe_fd: int, stop_event: threading.Event) -> Future:
    """The launcher owns the service for as long as its private pipe is open.

    The token line has already been consumed from an unbuffered pipe. No
    further input is valid. Use a raw OS read so an independent service exit
    cannot leave a daemon thread holding Python's buffered stdin lock.
    """
    result = Future()

    def watch():
        try:
            if os.read(pipe_fd, 1):
                raise ValueError("Unexpected input on desktop native owner pipe")
        except BaseException as error:
            result.set_exception(error)
        else:
            result.set_result(None)
        finally:
            stop_event.set()

    threading.Thread(target=watch, name="CinterNativeOwner", daemon=True).start()
    return result


def native_ready_line(port: int) -> str:
    """Private launcher stdout protocol, never includes the credential."""
    if not 1 <= port <= 65535:
        raise ValueError(f"Invalid desktop HTTP port: {port}")
    return f"CINTER_NATIVE_READY http://{LOOPBACK_HOST}:{port}/"


def configure_native_authorization(app: web.Application, token: str | None) -> None:
    """Set once before binding. None is the explicit standalone service mode."""
    if token is not None:
        app[_NATIVE_TOKEN] = validate_native_token(token)


def native_request_authorized(request: web.Request) -> bool:
    expected = request.app.get(_NATIVE_TOKEN)
    if expected is None:
        return True
    presented = request.headers.getall(NATIVE_TOKEN_HEADER, [])
    if len(presented) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{48}", presented[0]):
        return False
    return secrets.compare_digest(presented[0], expected)


def local_request_rejection(request: web.Request, *, federation_browser=False) -> str | None:
    """Reject foreign Host/Origin and cross-origin browser requests before routing."""
    if request.transport is None:
        return "missing local transport"
    socket_address = request.transport.get_extra_info("sockname")
    if not socket_address or socket_address[0] != LOOPBACK_HOST:
        return "untrusted local transport"
    port = socket_address[1]
    allowed_hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
    if len(request.headers.getall("Host", [])) != 1:
        return "invalid Host"
    host = request.headers.get("Host", "").lower()
    if host not in allowed_hosts:
        return "untrusted Host"
    expected_origin = f"http://{host}"
    if len(request.headers.getall("Origin", [])) > 1:
        return "invalid Origin"
    origin = request.headers.get("Origin")
    if origin is not None and origin != expected_origin:
        return "untrusted Origin"
    fetch_site = request.headers.get("Sec-Fetch-Site")
    if not federation_browser and fetch_site is not None and fetch_site not in {"same-origin", "none"}:
        return "cross-origin browser request"
    referer = request.headers.get("Referer")
    if referer and not federation_browser:
        try:
            parsed = urlsplit(referer)
        except ValueError:
            return "invalid Referer"
        if f"{parsed.scheme}://{parsed.netloc}" != expected_origin:
            return "untrusted Referer"
    return None


def is_native_federation_browser(request):
    # Only the existing developer Card service on the registered browser
    # callback origin has this narrowly scoped public browser ingress. All
    # other native routes still require the original private transport token.
    return (request.app.get(_NATIVE_TOKEN) is not None
        and os.environ.get('CINTERFORGE_BUILD_MODE') == 'Debug'
        and bool(os.environ.get('CINTERFORGE_DESKTOP_APP_ROOT'))
        and request.method == 'GET' and request.host == 'localhost:20380'
        and (request.path == '/api/v1/auth/native/launch' or
             re.fullmatch(r'/api/v1/auth/callback/[a-z]+',request.path) is not None)
        and request.headers.get('Sec-Fetch-Mode','navigate') == 'navigate'
        and request.headers.get('Sec-Fetch-Dest','document') == 'document')


async def native_federation_browser(request):
    from cf.hosted import cloudflare_runtime as owner
    from cf.hosted.cloudflare_account import NATIVE_FLOW_COOKIE
    headers = {'Cache-Control':'no-store','Referrer-Policy':'no-referrer',
               'Content-Security-Policy':"default-src 'none'; frame-ancestors 'none'",
               'X-Content-Type-Options':'nosniff'}
    # No generic account proxy: only these two fixed GET routes, no supplied
    # grant, origin marker, session cookie, authorization or other headers.
    proof = request.cookies.get(NATIVE_FLOW_COOKIE,'')
    outgoing = {'X-Cinter-Native-Federation':'browser'}
    if re.fullmatch('[A-Za-z0-9_-]{64}',proof):
        outgoing['Cookie'] = NATIVE_FLOW_COOKIE+'='+proof
    try:
        builds = Path(os.environ.get('CINTERFORGE_STORAGE_ROOT','')).resolve(strict=True)
        if builds.name != 'Builds' or len(request.rel_url.raw_query_string)>16384:
            raise ValueError('Invalid local browser ingress')
        def forward():
            with owner.owner_lock(builds):
                token = owner.active_owner(builds)
            if token is None:
                raise RuntimeError('Local account owner is not running')
            return owner.account_request('GET',request.rel_url.raw_path_qs,token,headers=outgoing,
                port=owner.ACCOUNT_PORT,response_headers=True)
        status, payload, upstream = await asyncio.to_thread(forward)
        # The authenticated Worker is the only producer of the provider URL.
        if status==303 and request.path=='/api/v1/auth/native/launch':
            location = next((v for k,v in upstream if k.lower()=='location'),'')
            destination = urlsplit(location)
            if destination.scheme!='https' or not destination.hostname or destination.username or destination.password or '\r' in location or '\n' in location:
                raise ValueError('Invalid provider redirect')
            response = web.Response(status=303,headers={**headers,'Location':location})
        else:
            message = ('Authorization completed. Return to CinterForge Terminal.' if status==200 else
                       'Authorization was not completed. Return to CinterForge Terminal to retry.')
            response = web.Response(status=status,text=message,headers=headers)
        for key,value in upstream:
            if key.lower()=='set-cookie' and value.startswith(NATIVE_FLOW_COOKIE+'=') and '\r' not in value and '\n' not in value:
                response.headers.add('Set-Cookie',value)
        return response
    except (OSError,RuntimeError,ValueError,HTTPException):
        return web.Response(status=503,text='Local CinterForge authorization is unavailable. Return to Terminal.',headers=headers)


async def native_steam_profiles(request):
    # Only the private native CardService transport can reach this operation.
    # It receives the already-linked Steam IDs, never account credentials.
    if (request.app.get(_NATIVE_TOKEN) is None or request.method != 'POST'
            or request.query_string or request.content_type != 'application/json'):
        return web.json_response({'error': 'Private native Steam profile request required'}, status=403)
    try:
        raw = await request.content.readexactly(request.content_length) if (
            request.content_length is not None and 0 < request.content_length <= 4096) else b''
        subjects = json.loads(raw)['subjects']
        if (not isinstance(subjects, list) or len(subjects) > 32
                or any(not isinstance(value, str) or not re.fullmatch(r'[0-9]{17}', value) for value in subjects)
                or len(set(subjects)) != len(subjects)):
            raise ValueError('Invalid Steam IDs')
    except (ValueError, KeyError, TypeError, asyncio.IncompleteReadError):
        return web.json_response({'error': 'Invalid Steam profile request'}, status=400)
    from cf.io.CinterSteam import resolve_linked_steam_profiles
    snapshot = {'connected_identities': [{'provider': 'steam', 'reference': subject, 'name': ''}
                                         for subject in subjects]}
    await resolve_linked_steam_profiles(snapshot)
    return web.json_response({'profiles': {identity['reference']: {key: identity[key] for key in
        ('name', 'name_source', 'name_status') if key in identity} for identity in snapshot['connected_identities']}},
        headers={'Cache-Control': 'no-store'})


@web.middleware
async def local_http_middleware(request: web.Request, handler):
    federation_browser = is_native_federation_browser(request)
    rejection = local_request_rejection(request, federation_browser=federation_browser)
    if rejection:
        print_log(f"[UI-HTTP] rejected request: {rejection}")
        return web.Response(status=403, text=rejection, headers={"Cache-Control": "no-store"})
    if federation_browser:
        return await native_federation_browser(request)
    if not native_request_authorized(request):
        print_log("[UI-HTTP] rejected request: native session authorization required")
        return web.Response(status=401, text="native session authorization required",
                            headers={"Cache-Control": "no-store"})
    # Consume the transport credential at the boundary. Legacy handlers can
    # log headers or forward requests to the embedded IFPlayer adapter; they
    # must never see the native credential in either headers representation.
    if NATIVE_TOKEN_HEADER in request.headers:
        request = request.clone(headers=[
            (name, value) for name, value in request.headers.items()
            if name.lower() != NATIVE_TOKEN_HEADER.lower()
        ])
    if request.path == "/api/v1/native/steam/profiles":
        return await native_steam_profiles(request)
    resp = await handler(request)

    if request.path in ("/", "/index.html"):
        print_log(
            f"[UI-HTTP] {request.method} {request.path} "
            f"status={resp.status} content_type={resp.content_type} "
            f"content_length={resp.content_length}"
        )
        if resp.status != 200 or resp.content_type != "text/html":
            print_log("[UI-HTTP][ERROR] UI entrypoint did not return successful HTML")

    # Desktop assets and routes are same-origin. Do not grant CORS access.
    # No-cache
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@dataclass
class LocalHTTPHandle:
    runner: web.AppRunner
    site: web.TCPSite
    host: str
    port: int

    async def stop(self):
        await self.site.stop()
        await self.runner.cleanup()


async def start_local_listener(app: web.Application, host: str, port: int) -> LocalHTTPHandle:
    """Bind the real listener; close the runner if binding fails."""
    if host != LOOPBACK_HOST:
        raise ValueError("Desktop CinterHTTP requires an IPv4 loopback listener")
    runner = web.AppRunner(app, access_log=None)
    try:
        await runner.setup()
        site = web.TCPSite(runner, host, port)
        await site.start()
    except BaseException:
        await runner.cleanup()
        raise
    actual_port = runner.addresses[0][1]
    print_log(f"Server started http://{host}:{actual_port}")
    return LocalHTTPHandle(runner=runner, site=site, host=host, port=actual_port)


class LocalHTTPThread(threading.Thread):
    """Own one event loop and server handle; return only after a successful bind."""

    def __init__(self, name, start_server):
        super().__init__(name=name, daemon=True)
        self._start_server = start_server
        self._ready = Future()
        self._finished = Future()
        self._stop_requested = Future()
        self._stop_lock = threading.Lock()

    async def _serve(self):
        handle = await self._start_server()
        self._ready.set_result(None)
        try:
            await asyncio.wrap_future(self._stop_requested)
        finally:
            await handle.stop()

    def run(self):
        try:
            asyncio.run(self._serve())
        except BaseException as error:
            if not self._ready.done():
                self._ready.set_exception(error)
            self._finished.set_exception(error)
        else:
            self._finished.set_result(None)

    def start_and_wait(self):
        self.start()
        try:
            self._ready.result()
        except BaseException:
            self._request_stop()
            self.join()
            raise
        return self

    def check_running(self):
        if self._finished.done():
            self._finished.result()
            raise RuntimeError(f"{self.name} stopped unexpectedly")

    def _request_stop(self):
        with self._stop_lock:
            if not self._stop_requested.done():
                self._stop_requested.set_result(None)

    def stop(self):
        self._request_stop()
        self.join()
        self._finished.result()
