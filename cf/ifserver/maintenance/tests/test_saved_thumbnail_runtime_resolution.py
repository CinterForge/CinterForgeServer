from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / 'Runtime' / 'Engine' / 'Play' / 'CIFRuntime.js'
MANAGEMENT = ROOT / 'Server' / 'assets' / 'asset_management.py'


def test_saved_thumb_resolves_manifest_before_resource_only_model_path():
    text = RUNTIME.read_text(encoding='utf-8')
    manifest_resolution = "if (authoring && kind==='saved-thumb')"
    resource_only = 'if (window.CINTERFORGE_IF_RESOURCE_ONLY)'
    assert manifest_resolution in text
    start = text.index('static async stagedAssetUrl')
    end = text.index('static async', start + 20)
    method = text[start:end]
    assert method.index(manifest_resolution) < method.index(resource_only)
    block = method[method.index(manifest_resolution):method.index(resource_only)]
    assert "operation:'stage',resource:kind" in block
    assert 'presentationAssetUrl(`SVG/${relative}`)' in block


