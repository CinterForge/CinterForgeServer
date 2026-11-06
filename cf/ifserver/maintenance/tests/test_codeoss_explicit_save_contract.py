from pathlib import Path
import base64, hashlib, importlib.util, sys

ROOT=Path(__file__).resolve().parents[3]


def _code_bridge_class():
    path=ROOT/'Server/engine/code_bridge.py'
    spec=importlib.util.spec_from_file_location('ifplayer_code_bridge_test',path)
    module=importlib.util.module_from_spec(spec); sys.modules[spec.name]=module; spec.loader.exec_module(module)
    return module.CodeBridge




def test_write_file_reports_exact_physical_target_and_digest(tmp_path):
    CodeBridge=_code_bridge_class()
    central=tmp_path/'Builds'/'InteractiveFiction'/'Assets'/'TestingGrounds'
    central.mkdir(parents=True)
    workspace=tmp_path/'workspace'; workspace.mkdir()
    assets=workspace/'Assets'; assets.mkdir()
    (assets/'TestingGrounds').symlink_to(central,target_is_directory=True)
    bridge=CodeBridge(workspace)
    data=b'{"edited":true}\n'
    result=bridge.execute({'operation':'write-file','path':'/Assets/TestingGrounds/testing_grounds.gltf','data':base64.b64encode(data).decode()})
    target=central/'testing_grounds.gltf'
    assert target.read_bytes()==data
    assert Path(result['physical_path'])==target.resolve()
    assert result['size']==len(data)
    assert result['sha256']==hashlib.sha256(data).hexdigest()


def test_host_logs_codeoss_save_target_hash_and_size():
    source=(ROOT/'Server/engine/ifplayer.py').read_text()
    assert '[ifplayer code] SAVED virtual=' in source
    assert "payload.get('physical_path')" in source
    assert "payload.get('sha256')" in source
