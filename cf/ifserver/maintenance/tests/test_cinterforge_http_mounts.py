from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SERVER_ROOT = ROOT.parent
HOPE_FILE_IO = SERVER_ROOT / "io" / "HopeFileIO.py"
HOPE_HTTP = SERVER_ROOT / "io" / "HopeHTTP.py"
DISPATCHER = SERVER_ROOT / "CinterDispatcher.py"
CORE = SERVER_ROOT.parent / "CinterCore.py"
IFPLAYER = ROOT / "Server" / "engine" / "ifplayer.py"


def test_cinterforge_assets_namespace_is_not_intercepted_by_ifplayer():
    resolver = HOPE_FILE_IO.read_text(encoding="utf-8")
    http = HOPE_HTTP.read_text(encoding="utf-8")

    assert "def cinterforgeBrowserMountPath(" not in resolver
    assert "cinterforgeBrowserMountPath(request.path" not in http
    assert "static_resp = _try_serve_any_static_like_legacy(gHope, request)" in http


def test_cinterforge_does_not_start_a_second_http_server_for_ifplayer():
    http = HOPE_HTTP.read_text(encoding="utf-8")
    core = CORE.read_text(encoding="utf-8")

    assert "start_ifplayer_http_in_thread" not in http
    assert "start_ifplayer_http_in_thread" not in core
    assert "HopeHTTPIFPlayer" not in http




def test_ifplayer_fixed_port_has_no_random_fallback():
    ifplayer = IFPLAYER.read_text(encoding="utf-8")
    assert 'A random fallback is intentionally forbidden because it would orphan browser saves.' in ifplayer
    assert 'CINTERFORGE_IFPLAYER_PORT explicitly' in ifplayer










def test_embedded_ifplayer_bootstrap_is_sibling_of_viewer_not_nested_svg():
    dispatcher = DISPATCHER.read_text(encoding="utf-8")
    assert 'return _ifplayer_unified_viewer().parent / "ifplayer_bootstrap.js"' in dispatcher
    assert 'return _ifplayer_unified_viewer().parent / "SVG" / "ifplayer_bootstrap.js"' not in dispatcher
