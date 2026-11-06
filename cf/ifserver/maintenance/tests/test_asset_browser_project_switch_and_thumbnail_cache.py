from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
JS = ROOT / "Runtime" / "Engine" / "Asset" / "CIFAssetBrowser.js"


def source():
    return JS.read_text(encoding="utf-8")








def test_mixamo_thumbnail_generation_restarts_after_idle_catalog_finishes_loading():
    text = source()
    block = text[text.index("static async LoadAnimationOptions") : text.index("static async LoadCharacters")]
    assert "this.selectedDefaultAnimationId" in block
    assert "this.mode==='mixamo' && this.mixamoSearchKind==='character'" in block
    assert "this.SetupCharacterThumbnailGeneration();" in block


