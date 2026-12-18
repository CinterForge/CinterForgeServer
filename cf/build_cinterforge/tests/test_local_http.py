"""Real socket tests for the desktop HTTP transport boundary.

Use the production listener and middleware, not the heavyweight Card/AI router.
The installed runtime and native session authentication have separate gates.
"""
from http.client import HTTPConnection
from io import BytesIO, StringIO
import os
import threading
from subprocess import Popen, PIPE
import secrets
from pathlib import Path
import socket
import sys

from aiohttp import web
import pytest


SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from cf.io.CinterLocalHTTP import (
    LOOPBACK_HOST,
    LocalHTTPThread,
    local_http_middleware,
    configure_native_authorization,
    read_native_token,
    watch_native_owner,
    native_ready_line,
    start_local_listener,
)


def make_listener(port=0, host=LOOPBACK_HOST, native_token=None):
    state = {"calls": [], "cleanup": []}

    async def route(request):
        state["calls"].append(request.method)
        state["headers"] = list(request.headers.items())
        state["raw_headers"] = request.raw_headers
        state["body"] = await request.read()
        return web.json_response({"ok": True})

    async def cleanup(app):
        state["cleanup"].append(True)

    async def start():
        app = web.Application(middlewares=[local_http_middleware])
        configure_native_authorization(app, native_token)
        app.router.add_route("*", "/api/test", route)
        app.on_cleanup.append(cleanup)
        handle = await start_local_listener(app, host, port)
        state["host"] = handle.host
        state["port"] = handle.port
        return handle

    return LocalHTTPThread("CinterHTTPTest", start), state


@pytest.fixture
def listener():
    thread, state = make_listener()
    thread.start_and_wait()
    try:
        yield thread, state
    finally:
        thread.stop()


def request(state, method="GET", headers=None):
    connection = HTTPConnection(LOOPBACK_HOST, state["port"], timeout=3)
    try:
        connection.request(method, "/api/test", headers=headers or {})
        response = connection.getresponse()
        response.read()
        return response.status, dict(response.getheaders())
    finally:
        connection.close()


def test_listener_returns_only_after_real_bind_and_releases_socket():
    thread, state = make_listener()
    thread.start_and_wait()
    try:
        assert state["host"] == LOOPBACK_HOST
        thread.check_running()
        assert request(state)[0] == 200
    finally:
        thread.stop()
    assert not thread.is_alive()
    assert state["cleanup"] == [True]
    with socket.socket() as connection:
        connection.settimeout(1)
        assert connection.connect_ex((LOOPBACK_HOST, state["port"])) != 0
    with pytest.raises(RuntimeError, match="stopped unexpectedly"):
        thread.check_running()


def test_bind_collision_propagates_actual_os_error_and_cleans_runner():
    owner, state = make_listener()
    owner.start_and_wait()
    try:
        contender, contender_state = make_listener(port=state["port"])
        with pytest.raises(OSError) as failure:
            contender.start_and_wait()
        assert failure.value.errno is not None
        assert not contender.is_alive()
        assert contender_state["cleanup"] == [True]
        assert request(state)[0] == 200
    finally:
        owner.stop()


def test_non_loopback_bind_is_refused():
    thread, state = make_listener(host="0.0.0.0")
    with pytest.raises(ValueError, match="requires an IPv4 loopback listener"):
        thread.start_and_wait()
    assert not thread.is_alive()
    assert "port" not in state


def test_startup_exception_is_not_masked():
    failure = RuntimeError("actual startup failure")

    async def start():
        raise failure

    thread = LocalHTTPThread("CinterStartupFailureTest", start)
    with pytest.raises(RuntimeError) as caught:
        thread.start_and_wait()
    assert caught.value is failure
    assert not thread.is_alive()


def test_same_origin_and_loopback_clients_remain_supported(listener):
    _, state = listener
    for host in ("127.0.0.1", "localhost"):
        authority = f"{host}:{state['port']}"
        origin = f"http://{authority}"
        status, headers = request(state, "POST", {
            "Host": authority,
            "Origin": origin,
            "Sec-Fetch-Site": "same-origin",
            "Referer": f"{origin}/index.html",
        })
        assert status == 200
        assert "Access-Control-Allow-Origin" not in headers
        assert "no-store" in headers["Cache-Control"]
    assert request(state)[0] == 200
    assert state["calls"] == ["POST", "POST", "GET"]


@pytest.mark.parametrize("method, headers", [
    ("GET", {"Host": "example.invalid"}),
    ("GET", {"Host": "localhost:1"}),
    ("POST", {"Origin": "https://example.invalid"}),
    ("POST", {"Origin": "null"}),
    ("POST", {"Origin": "http://127.0.0.1:20300"}),
    ("OPTIONS", {"Origin": "https://example.invalid", "Access-Control-Request-Method": "POST"}),
    ("GET", {"Sec-Fetch-Site": "cross-site"}),
    ("GET", {"Sec-Fetch-Site": "same-site"}),
    ("GET", {"Referer": "https://example.invalid/page"}),
])
def test_foreign_requests_are_rejected_before_dispatch(listener, method, headers):
    _, state = listener
    status, response_headers = request(state, method, headers)
    assert status == 403
    assert "Access-Control-Allow-Origin" not in response_headers
    assert state["calls"] == []


@pytest.fixture
def native_listener():
    token = secrets.token_urlsafe(36)
    thread, state = make_listener(native_token=token)
    thread.start_and_wait()
    try:
        yield state, token
    finally:
        thread.stop()


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "DELETE", "OPTIONS"])
def test_managed_listener_requires_native_credential(native_listener, method):
    state, token = native_listener
    status, headers = request(state, method)
    assert status == 401
    assert "no-store" in headers["Cache-Control"]
    assert state["calls"] == []
    assert request(state, method, {"X-CPH-Token": token})[0] == 200
    assert state["calls"] == [method]


def test_wrong_token_and_foreign_origin_cannot_dispatch(native_listener):
    state, token = native_listener
    assert request(state, headers={"X-CPH-Token": secrets.token_urlsafe(36)})[0] == 401
    assert request(state, headers={"X-CPH-Token": "short"})[0] == 401
    assert request(state, headers={"X-CPH-Token": token, "Origin": "https://example.invalid"})[0] == 403
    assert request(state, headers={"X-CPH-Token": token, "Sec-Fetch-Site": "cross-site"})[0] == 403
    assert state["calls"] == []


def test_duplicate_token_headers_rejected(native_listener):
    state, token = native_listener
    connection = HTTPConnection(LOOPBACK_HOST, state["port"], timeout=3)
    try:
        connection.putrequest("GET", "/api/test")
        connection.putheader("X-CPH-Token", token)
        connection.putheader("X-CPH-Token", token)
        connection.endheaders()
        response = connection.getresponse()
        assert response.status == 401
        response.read()
    finally:
        connection.close()
    assert state["calls"] == []


def test_native_token_read_from_private_pipe():
    token = secrets.token_urlsafe(36)
    assert read_native_token(StringIO(token + "\n")) == token
    assert read_native_token(BytesIO((token + "\n").encode("ascii"))) == token


@pytest.mark.parametrize("value", ["", "\n", "invalid\n", "x" * 48, "x" * 49 + "\n", "é" * 48 + "\n"])
def test_native_token_invalid_pipe_input_is_rejected(value):
    with pytest.raises(ValueError, match="desktop native session credential"):
        read_native_token(StringIO(value))


def test_native_token_does_not_prompt_interactively():
    class InteractiveInput(StringIO):
        def isatty(self):
            return True

    with pytest.raises(ValueError, match="private launch pipe"):
        read_native_token(InteractiveInput())


def test_invalid_managed_configuration_stops_before_binding():
    thread, state = make_listener(native_token="invalid")
    with pytest.raises(ValueError, match="desktop native session credential"):
        thread.start_and_wait()
    assert not thread.is_alive()
    assert "port" not in state


def test_native_credential_consumed_without_changing_request_body(native_listener):
    state, token = native_listener
    connection = HTTPConnection(LOOPBACK_HOST, state["port"], timeout=3)
    try:
        connection.request("POST", "/api/test", body=b"actual request body", headers={
            "x-cph-token": token,
            "Content-Type": "application/octet-stream",
        })
        response = connection.getresponse()
        assert response.status == 200
        response.read()
    finally:
        connection.close()
    assert state["body"] == b"actual request body"
    assert ("Content-Type", "application/octet-stream") in state["headers"]
    assert all(name.lower() != "x-cph-token" for name, _ in state["headers"])
    assert all(name.lower() != b"x-cph-token" for name, _ in state["raw_headers"])
    assert all(value != token for _, value in state["headers"])
    assert all(value != token.encode("ascii") for _, value in state["raw_headers"])


_NATIVE_CHILD_SCRIPT = """
import os, sys, threading
from cf.io.CinterLocalHTTP import (
    read_native_token, watch_native_owner, native_ready_line,
    LocalHTTPThread, start_local_listener, local_http_middleware,
    configure_native_authorization,
)
from aiohttp import web
with os.fdopen(os.dup(sys.stdin.fileno()), 'rb', buffering=0) as pipe:
    token = read_native_token(pipe)
stop = threading.Event()
owner = watch_native_owner(sys.stdin.fileno(), stop)
state = {}
async def start():
    app = web.Application(middlewares=[local_http_middleware])
    configure_native_authorization(app, token)
    async def route(request):
        return web.Response(text='ready')
    app.router.add_get('/api/test', route)
    handle = await start_local_listener(app, '127.0.0.1', 0)
    state['port'] = handle.port
    return handle
listener = LocalHTTPThread('native-test', start).start_and_wait()
try:
    print(native_ready_line(state['port']), flush=True)
    stop.wait()
    owner.result()
finally:
    listener.stop()
"""


def test_native_owner_pipe_closure_stops_child_listener():
    # Independent real child, private stdin and stdout; the production pipe
    # and HTTP listener helpers are the same ones used by CinterCore.main.
    script = _NATIVE_CHILD_SCRIPT
    child = Popen([sys.executable, '-u', '-c', script], cwd=SERVER_ROOT,
                  stdin=PIPE, stdout=PIPE, stderr=PIPE, text=True)
    token = secrets.token_urlsafe(36)
    try:
        child.stdin.write(token + '\n')
        child.stdin.flush()
        # Read in a bounded worker so a failed child cannot hang the suite.
        from concurrent.futures import Future
        ready = Future()

        def read_ready():
            try:
                for line in child.stdout:
                    if line.startswith('CINTER_NATIVE_READY '):
                        ready.set_result(line.strip())
                        return
                raise RuntimeError('Child exited before native readiness')
            except BaseException as error:
                ready.set_exception(error)

        threading.Thread(target=read_ready, daemon=True).start()
        line = ready.result(timeout=10)
        assert token not in line
        port = int(line.split(':')[-1].rstrip('/'))
        assert line == native_ready_line(port)
        state = {'port': port}
        assert request(state)[0] == 401
        assert request(state, headers={'X-CPH-Token': token})[0] == 200
        child.stdin.close()
        assert child.wait(timeout=10) == 0
        with socket.socket() as connection:
            connection.settimeout(1)
            assert connection.connect_ex((LOOPBACK_HOST, port)) != 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        for stream in (child.stdin, child.stdout, child.stderr):
            stream.close()


def test_native_owner_rejects_extra_input():
    read_fd, write_fd = os.pipe()
    stopped = threading.Event()
    try:
        result = watch_native_owner(read_fd, stopped)
        os.write(write_fd, b'x')
        assert stopped.wait(2)
        with pytest.raises(ValueError, match='Unexpected input'):
            result.result()
    finally:
        os.close(write_fd)
        os.close(read_fd)


def test_native_ready_line_rejects_invalid_port():
    with pytest.raises(ValueError, match='Invalid desktop HTTP port'):
        native_ready_line(0)


@pytest.mark.parametrize("value", [b"", b"x" * 48, b"\xff" * 48 + b"\n", b"x" * 49 + b"\n"])
def test_native_token_rejects_invalid_binary_pipe_input(value):
    with pytest.raises(ValueError, match="desktop native session credential"):
        read_native_token(BytesIO(value))


def test_terminal_card_service_owns_real_server_transport():
    # The actual Terminal launcher supervises the production Server transport
    # helpers in a child. No full CinterCore or installed-product claim.
    import importlib.util
    module_path = (SERVER_ROOT.parent / 'CinterForgeTerminal/webapp/runtime/'
                   'CinterForgeCardService.py')
    spec = importlib.util.spec_from_file_location('card_service_contract', module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with socket.socket() as reservation:
        reservation.bind((LOOPBACK_HOST, 0))
        port = reservation.getsockname()[1]
    script = _NATIVE_CHILD_SCRIPT.replace(
        "start_local_listener(app, '127.0.0.1', 0)",
        f"start_local_listener(app, '127.0.0.1', {port})")
    service = module.CinterForgeCardService(
        [sys.executable, '-u', '-c', script], cwd=SERVER_ROOT,
        env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}, port=port, startup_timeout=10)
    try:
        service.check_running()
        assert request({'port': port})[0] == 401
        assert service.request('GET', '/api/test') == (200, 'text/plain; charset=utf-8', b'ready')
        for path in ('http://example.org/', '//example.org/', '/bad\r\nHeader: value'):
            with pytest.raises(ValueError, match='local request path'):
                service.request('GET', path)
    finally:
        service.stop()
    with socket.socket() as connection:
        connection.settimeout(1)
        assert connection.connect_ex((LOOPBACK_HOST, port)) != 0
    with pytest.raises(RuntimeError, match='exited unexpectedly'):
        service.check_running()


def test_terminal_card_service_rejects_child_failure_before_readiness():
    import importlib.util
    module_path = (SERVER_ROOT.parent / 'CinterForgeTerminal/webapp/runtime/'
                   'CinterForgeCardService.py')
    spec = importlib.util.spec_from_file_location('card_service_contract', module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(RuntimeError, match='exited before readiness'):
        module.CinterForgeCardService(
            [sys.executable, '-u', '-c', 'import sys; sys.stdin.readline(); sys.exit(7)'],
            cwd=SERVER_ROOT, env=os.environ.copy(), startup_timeout=5)


def test_static_handler_range_transport(tmp_path):
    from functools import partial
    from http.server import ThreadingHTTPServer
    from cf.io.CinterLocalHTTP import RangeStaticHandler

    (tmp_path / 'card.jpg').write_bytes(b'0123456789')
    with ThreadingHTTPServer(('127.0.0.1', 0), partial(RangeStaticHandler, directory=str(tmp_path))) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            for method, value, status, content_range, body in (
                ('GET', 'bytes=2-4', 206, 'bytes 2-4/10', b'234'),
                ('GET', 'bytes=-3', 206, 'bytes 7-9/10', b'789'),
                ('GET', 'bytes=8-99', 206, 'bytes 8-9/10', b'89'),
                ('GET', 'bytes=10-', 416, 'bytes */10', b''),
                ('GET', 'bytes=-0', 416, 'bytes */10', b''),
                ('HEAD', 'bytes=2-4', 200, None, b''),
                ('GET', None, 200, None, b'0123456789'),
            ):
                from contextlib import closing
                with closing(HTTPConnection('127.0.0.1', server.server_port, timeout=5)) as connection:
                    connection.request(method, '/card.jpg', headers={'Range': value} if value else {})
                    response = connection.getresponse()
                    assert response.status == status
                    assert response.getheader('Accept-Ranges') == 'bytes'
                    assert response.getheader('Content-Range') == content_range
                    assert int(response.getheader('Content-Length')) == (10 if method == 'HEAD' else len(body))
                    assert response.read() == body
        finally:
            server.shutdown()
            worker.join(timeout=5)


def test_native_progress_paths_are_independent_of_builds(tmp_path, monkeypatch):
    import ast
    from cf.io.CinterIO import native_progress_root
    native = tmp_path / "CinterForge"
    builds = tmp_path / "Builds"
    builds.mkdir()
    monkeypatch.setenv("CINTERFORGE_ROOT", str(native))
    monkeypatch.setenv("CINTERFORGE_STORAGE_ROOT", str(builds))
    monkeypatch.setenv("CINTERFORGE_INSTALL_STORAGE_ROOT", str(builds))
    monkeypatch.delenv("CINTERFORGE_DESKTOP_USER_DATA_ROOT", raising=False)
    assert native_progress_root() == native / "Progress"
    assert not native.exists()
    for source in (SERVER_ROOT / "cf/io/CinterFileIO.py", SERVER_ROOT.parent / "CinterForgeWebApp/runtime/CinterRuntime.py"):
        tree = ast.parse(source.read_text())
        funcs = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in ("cinterforgeProgressPath", "cinterforgeProgressImagesPath")]
        assert len(funcs) == 2
        ns = {"os": os}
        exec(compile(ast.Module(body=funcs, type_ignores=[]), str(source), "exec"), ns)
        assert Path(ns["cinterforgeProgressImagesPath"]()) == native / "Progress/Images"
        assert (native / "Progress").is_dir()
    assert not (builds / "Progress").exists()
    monkeypatch.setenv("CINTERFORGE_DESKTOP_USER_DATA_ROOT", str(tmp_path / "DesktopUser"))
    assert native_progress_root(create=True) == tmp_path / "DesktopUser/Progress"
    (native / "Progress").rmdir()
    (native / "Progress").symlink_to(builds, target_is_directory=True)
    monkeypatch.delenv("CINTERFORGE_DESKTOP_USER_DATA_ROOT")
    with pytest.raises(ValueError, match="Unsafe CinterForge Progress"):
        native_progress_root(create=True)
