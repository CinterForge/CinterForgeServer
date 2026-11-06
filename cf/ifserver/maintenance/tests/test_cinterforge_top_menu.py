from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]

def test_cinterforge_menu_is_activity_logo_not_native_menubar_peer():
    ui=(ROOT/'Authoring/codeoss_extension/workbench_ui.js').read_text(encoding='utf-8')
    assert "button.id = 'cinterforge-activity-menu'" in ui
    assert "cinterforge-top-menu" not in ui
    assert "openCinterForgeMenu(button)" in ui
