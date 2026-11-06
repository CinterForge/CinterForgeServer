from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

def test_codeoss_menu_dispatches_only_stable_repo_action():
    ui=(ROOT/'Authoring/codeoss_extension/workbench_ui.js').read_text()
    assert "post('menu-action',{action:action})" in ui
    assert "['New Game','game-new',false]" in ui
    assert "['Load Game','game-load',false]" in ui
    assert "['Delete Save','game-delete',false]" in ui
    assert "['Build','build-story',true]" in ui


def test_load_story_screen_has_explicit_cancel():
    html=(ROOT/'ifeditor.html').read_text()
    assert 'id="editor-startup-pack-list"' in html
    assert 'id="editor-choose-project"' in html
    assert 'id="editor-cancel-project"' in html


def test_cinterforge_activity_logo_owns_custom_menu_dom():
    ui = (ROOT / 'Authoring' / 'codeoss_extension' / 'workbench_ui.js').read_text(encoding='utf-8')
    assert "button.id = 'cinterforge-activity-menu'" in ui
    assert "menu.id = 'cinterforge-file-menu'" in ui
    assert "['Pretty Print','pretty-print',true]" in ui
    assert "cinterforge-top-menu" not in ui

def test_source_project_does_not_require_derived_world_and_uses_release_story_bytes():
    root = Path(__file__).resolve().parents[3]
    lobby = (root / 'Runtime' / 'Engine' / 'UI' / 'CIFLobby.js').read_text(encoding='utf-8')
    assert "const sourceProject=" in lobby
    assert "const hasFrozenWorld=paths.has('Story/world_data.json') && paths.has('Story/world_svg.svg')" in lobby
    assert "if(hasFrozenWorld)" in lobby
    assert "source Project opened without derived world presentation" in lobby
    assert "Opening a Project is the state" in lobby
    assert "await setStageMode('code', { persist: false });" in lobby
    assert "window.CINTERFORGE_IF_STORY_BYTES=new Uint8Array(await zStory[1].arrayBuffer())" in lobby

def test_file_menu_does_not_mutate_async_monaco_popup():
    ui = (ROOT / 'Authoring' / 'codeoss_extension' / 'workbench_ui.js').read_text(encoding='utf-8')
    assert 'MutationObserver' not in ui
    assert 'shapeVisibleFileMenu' not in ui
    assert 'shapeFileMenu' not in ui
