from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[6]




def test_cloudflare_subtree_is_readonly_but_testinggrounds_is_writable(tmp_path):
    from cinter.ifserver.engine.code_bridge import CodeBridge
    workspace=tmp_path/'workspace'; workspace.mkdir()
    cloud=workspace/'Assets'/'Cloudflare'; cloud.mkdir(parents=True)
    local=workspace/'Assets'/'TestingGrounds'; local.mkdir(parents=True)
    (cloud/'shared.glb').write_bytes(b'x')
    (local/'testing_grounds.gltf').write_text('{}')
    bridge=CodeBridge(workspace, readonly_prefixes=('Assets/Cloudflare',))
    with pytest.raises(PermissionError):
        bridge.execute({'operation':'write-file','path':'/Assets/Cloudflare/shared.glb','data':'eQ=='})
    result=bridge.execute({'operation':'write-file','path':'/Assets/TestingGrounds/testing_grounds.gltf','data':'eyJvayI6dHJ1ZX0='})
    assert result['ok'] is True
    assert (local/'testing_grounds.gltf').read_text()=='{"ok":true}'






def test_terminal_long_poll_disconnect_is_not_reported_as_server_failure():
    source=(ROOT/'CinterForgeServer/cinter/ifserver/engine/ifplayer.py').read_text()
    terminal=source[source.index('if request_path == "/host/terminal-command"'):source.index('from cinter.ifserver.engine.http_paths', source.index('if request_path == "/host/terminal-command"'))]
    assert 'except (BrokenPipeError, ConnectionResetError)' in terminal
