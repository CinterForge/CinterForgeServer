from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]


def test_authoring_server_does_not_proxy_managed_asset_bytes():
    text=(ROOT/'Server/engine/traversal/presentation.py').read_text(encoding='utf-8')
    assert 'parsed.path.startswith("/Assets/")' not in text
    assert '[ifplayer assets proxy]' not in text

def test_saved_preview_resolves_directly_through_central_cloud_boundary():
    text=(ROOT/'Runtime/Engine/Play/CIFRuntime.js').read_text(encoding='utf-8')
    block=text[text.index('static async stagedAssetUrl'):text.index('static cinterGameKey', text.index('static async stagedAssetUrl'))]
    assert 'return CIFRuntime.requestAsset(managedPath);' in block
    assert ('recover' + '-world-asset') not in block
