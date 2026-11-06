from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RUNTIME = (ROOT / "Runtime/Engine/Play/CIFRuntime.js").read_text(encoding="utf-8")
BROWSER = (ROOT / "Runtime/Engine/Asset/CIFAssetBrowser.js").read_text(encoding="utf-8")
MANAGEMENT = (ROOT / "Server/assets/asset_management.py").read_text(encoding="utf-8")

def test_all_stage_results_stay_on_presentation_origin():
    block = RUNTIME[RUNTIME.index("static async stagedAssetUrl"):RUNTIME.index("static cinterGameKey")]
    assert "return CIFRuntime.presentationAssetUrl(`SVG/${url.replace" in block
    assert "return CIFRuntime.assetUrl(url);" not in block


