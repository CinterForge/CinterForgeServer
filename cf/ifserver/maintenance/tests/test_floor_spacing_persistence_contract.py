from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SHELL = ROOT / "Runtime" / "Engine" / "Map" / "CIFMapTerrain.js"


def test_floor_spacing_is_saved_and_restored_before_floor_layout():
    source = SHELL.read_text(encoding="utf-8")
    assert "floor_spacing:(typeof mapLayerSpacingSetting" in source
    assert "const savedSpacing=Number(this.persistedSettings?.floor_spacing);" in source
    assert "mapLayerSpacingSetting=Number.isFinite(savedSpacing)?Math.max(.01,Math.min(5,savedSpacing)):1;" in source
    assert "mapLayerSpacingFactor=mapLayerSpacingSetting" in source
