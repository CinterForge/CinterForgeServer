import base64
import importlib.util
import sys
from pathlib import Path


def _bridge_module():
    path = Path(__file__).resolve().parents[2] / "engine" / "code_bridge.py"
    spec = importlib.util.spec_from_file_location("cinterforge_code_bridge_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_cloudflare_project_tree_is_virtual_and_readonly(tmp_path):
    module = _bridge_module()
    (tmp_path / "Assets" / "TestingGrounds").mkdir(parents=True)
    rows = [
        {"path": "Objects/book/book.glb", "size": 123, "kind": "3d"},
        {"path": "Images/cover.png", "size": 45, "kind": "image"},
    ]
    bridge = module.CodeBridge(
        tmp_path,
        readonly_prefixes=("Assets/Cloudflare",),
        virtual_tree_provider=lambda: rows,
        virtual_file_reader=lambda rel: ("R2:" + rel).encode(),
    )
    assets = bridge.execute({"operation": "read-directory", "path": "/Assets"})
    assert assets["entries"] == [
        {"name": "Cloudflare", "type": "directory"},
        {"name": "TestingGrounds", "type": "directory"},
    ]
    root = bridge.execute({"operation": "read-directory", "path": "/Assets/Cloudflare"})
    assert root["entries"] == [
        {"name": "Images", "type": "directory"},
        {"name": "Objects", "type": "directory"},
    ]
    book = bridge.execute({"operation": "read-directory", "path": "/Assets/Cloudflare/Objects/book"})
    assert book["entries"] == [{"name": "book.glb", "type": "file"}]
    read = bridge.execute({"operation": "read-file", "path": "/Assets/Cloudflare/Objects/book/book.glb"})
    assert base64.b64decode(read["data"]) == b"R2:Objects/book/book.glb"
    try:
        bridge.execute({"operation": "write-file", "path": "/Assets/Cloudflare/Objects/book/book.glb", "data": "eA=="})
    except PermissionError:
        pass
    else:
        raise AssertionError("Cloudflare virtual tree must be read-only")
    assert not (tmp_path / "Assets" / "Cloudflare").exists()
