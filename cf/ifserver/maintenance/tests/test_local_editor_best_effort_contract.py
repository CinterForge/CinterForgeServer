from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]

def read(rel): return (ROOT/rel).read_text(encoding='utf-8')


def test_local_missing_optional_build_state_is_not_fetched():
    shell=read('Runtime/Engine/Map/CIFMapTerrain.js')
    assert "get('Data/map_shell.json')" in shell
    assert 'map_shell:shell?JSON.parse(await shell.text()):null' in shell









def test_frobozz_terrain_reads_shared_map_shell_from_spatial_authority():
    terrain = (ROOT / "Runtime" / "Engine" / "Map" / "CIFMapTerrain.js").read_text(encoding="utf-8")
    assert "ifplayerFrobozzMode" in terrain
    assert "'/host/spatial-map'" in terrain
    assert "spatialMap?.map_shell_transform" in terrain
    assert "[terrain] Frobozz map shell loaded" in terrain
