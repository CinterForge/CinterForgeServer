from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
PLAYER=ROOT/'Runtime/Engine/Player'
PLAY=ROOT/'Runtime/Engine/Play'
UI=ROOT/'Runtime/Engine/UI'
MAP=ROOT/'Runtime/Engine/Map'
WORLD=ROOT/'Runtime/Engine/World'
ASSET=ROOT/'Runtime/Engine/Asset'




def test_local_asset_assignments_are_read_from_project_data():
    runtime=(PLAY/'CIFRuntime.js').read_text()
    assert "operation==='assignment-list'" in runtime
    assert "files.get(`Data/${kind}.json`)" in runtime
    assert "rooms:rr,objects:oo,characters:cc" in runtime


def test_local_saved_glb_preview_declares_plugin_for_blob_urls():
    source=(ASSET/'CIFAssetBrowser.js').read_text()
    assert "ImportMeshAsync('','',characterUrl,scene,undefined,'.glb')" in source




def test_local_build_palette_can_be_derived_from_legacy_voxel_colors():
    shell=(MAP/'CIFMapTerrain.js').read_text()
    assert "(inst.meta.palette||[]).length?inst.meta.palette:inst.voxels||[]" in shell



def test_assignment_endpoint_scopes_to_active_story_alias():
    source=(ROOT/'Server/assets/asset_command.py').read_text(encoding='utf-8')
    assert 'CINTERFORGE_IF_STORY_ALIAS' in source
    assert 'available_assignment_datasets(active_alias or None)' in source
