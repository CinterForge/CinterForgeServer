from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
def test_assignment_minecraft_double_click_has_true_full_view_path():
    js=(ROOT/'Runtime/Engine/Asset/CIFAssetBrowser.js').read_text()
    assert 'ToggleAssignmentMinecraftFullView' in js and "card.classList.contains('blockified-preview-active')" in js

def test_floor_dy_is_restored_independently_of_global_spacing():
    terrain = (ROOT / "Runtime/Engine/Map/CIFMapTerrain.js").read_text(encoding="utf-8")
    assert "mapFloorRelativeOffsets.clear()" in terrain
    assert "this.persistedSettings?.floor_offsets" in terrain
    assert "mapFloorRelativeOffsets.set(k,v)" in terrain




def test_single_story_object_browser_refreshes_authoritative_world_data():
    panels = (ROOT / "Runtime/Engine/UI/CIFPanels.js").read_text(encoding="utf-8")
    assert "await loadWorldDataForGame(game,true)" in panels

def test_build_uses_same_default_cull_convention_as_correct_minecraft_preview():
    text=(ROOT/'Runtime/Engine/Map/CIFMapTerrain.js').read_text()
    assert 'm.backFaceCulling=true' in text
    assert 'm.sideOrientation=' not in text


def test_runtime_terrain_rows_feed_world_panel():
    shell=(ROOT/'Runtime/Engine/Map/CIFMapTerrain.js').read_text()
    panels=(ROOT/'Runtime/Engine/UI/CIFPanels.js').read_text()
    assert 'CIFPLAYER_TERRAIN_ROWS_BY_GAME' in shell
    assert 'runtimeTerrain' in panels and 'CIFPLAYER_TERRAIN_ROWS_BY_GAME' in panels




def test_world_browser_forces_terrain_world_before_rendering_single_story():
    panels=(ROOT/'Runtime/Engine/UI/CIFPanels.js').read_text()
    refresh=panels.index("await CIFMapTerrain.TerrainRows()")
    render=panels.index("host.appendChild(objectBrowserGameDetails(game,activeGameStory(),panelData))")
    assert refresh < render









def test_build_launch_never_calls_view_reset_and_view_reset_preserves_section():
    text=(ROOT/'Runtime/Engine/Map/CIFMapRuntime.js').read_text(encoding='utf-8')
    stage_start=text.index('static async setStageMode(')
    stage_end=text.index("else if (stageMode === 'session')", stage_start)
    map_activation=text[stage_start:stage_end]
    assert 'this.resetAllMapView();' not in map_activation
    chess_start=text.index("if (mode === 'chess')")
    chess_end=text.index("else if (mode === 'diagram')", chess_start)
    chess=text[chess_start:chess_end]
    assert 'RestoreAuthoredSectionFor3D' in chess
    assert 'ShowWholeFor3D' not in chess


def test_build_view_is_machine_local_autosaved_and_restored_without_save_world():
    root = Path(__file__).resolve().parents[3]
    shell = (root / "Runtime/Engine/Map/CIFMapTerrain.js").read_text(encoding="utf-8")
    player_map = (root / "Runtime/Engine/Map/CIFMapRuntime.js").read_text(encoding="utf-8")
    server = (root / "Server/engine/traversal/presentation.py").read_text(encoding="utf-8")
    assert "CaptureLocalBuildView" in shell
    assert "QueueLocalBuildViewSave" in shell
    assert "this.QueueLocalBuildViewSave();" in shell
    assert "RestoreBuildCamera?.()" in player_map
    assert "BindLocalBuildCameraAutosave?.()" in player_map
    assert 'body.get("view")' in server
    assert '"section":' not in server  # server stores the opaque local view; UI owns its schema
