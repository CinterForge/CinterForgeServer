from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]

def test_asset_failure_diagnostic_is_mirrored_and_server_probed():
    runtime=(ROOT/'Runtime/Engine/Play/CIFRuntime.js').read_text()
    loader=(ROOT/'Runtime/Engine/Asset/CIFAssetLoader.js').read_text()
    saved=(ROOT/'Runtime/Engine/Asset/CIFAssetBrowser.js').read_text()
    server=(ROOT/'Server/engine/ifplayer.py').read_text()
    assert "[asset-cors-diagnostic]" in runtime
    assert "method:'GET'" in runtime
    assert "Range:'bytes=0-0'" in runtime
    assert "[asset-cors-diagnostic] start" in runtime
    assert "if(base){" in runtime
    assert "CINTERFORGE_DIAGNOSE_ASSET_FAILURE" in loader
    assert "diagnoseAssetFailure(characterUrl,error)" in saved
    assert 'path == "/host/asset-cors-diagnostic"' in server
    assert '"Range": "bytes=0-0"' in server
    assert '"Origin": origin' in server
    assert '"cf-ray"' in server
    assert '"access-control-allow-origin"' in server
