from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

def test_local_build_view_uses_authoring_bridge_not_gameplay_runtime():
    shell=(ROOT / "Runtime/Engine/Map/CIFMapTerrain.js").read_text()
    runtime=(ROOT / "Runtime/Engine/Play/CIFRuntime.js").read_text()
    assert "CIFRuntime.authoringFetch('/world/local-camera'" in shell
    assert "runtimeFetch('/world/local-camera'" not in shell
    assert "static async authoringFetch(path, options = {})" in runtime
    assert "CINTERFORGE_IF_AUTHORING_BASE" in runtime[runtime.index("static async authoringFetch"):runtime.index("static async runtimeFetch")]
