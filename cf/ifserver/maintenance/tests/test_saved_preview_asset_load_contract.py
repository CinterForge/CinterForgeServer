from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]

def test_saved_preview_deduplicates_browser_fetch_before_babylon_import():
    src=(ROOT/'Runtime/Engine/Asset/CIFAssetBrowser.js').read_text()
    assert 'static savedPreviewAssetLoads = new Map();' in src
    assert "fetch(key,{cache:'no-store',mode:'cors'})" in src
    assert 'URL.createObjectURL(blob)' in src
    assert "ImportMeshAsync('','',previewLoadUrl,scene,undefined,'.glb')" in src
