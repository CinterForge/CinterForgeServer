from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

def test_cinterforge_logo_menu_is_activity_bar_owned():
    ui=(ROOT/'Authoring/codeoss_extension/workbench_ui.js').read_text(encoding='utf-8')
    assert "button.id = 'cinterforge-activity-menu'" in ui
    assert "var activity = document.querySelector('.part.activitybar .content')" in ui
    assert "img.src = cinterForgeLogoData" in ui
    assert "openCinterForgeMenu(button)" in ui
    assert "cinterforge-top-menu" not in ui

def test_activity_menu_keeps_required_commands():
    ui=(ROOT/'Authoring/codeoss_extension/workbench_ui.js').read_text(encoding='utf-8')
    for action in ['save-world','sync','build-story','test','play','pretty-print','quit']:
        assert action in ui

def test_activity_menu_css_is_in_host():
    host=(ROOT/'Server/engine/ifplayer.py').read_text(encoding='utf-8')
    assert '#cinterforge-activity-menu{' in host
    assert '#cinterforge-activity-menu img{' in host


def test_activity_menu_has_theme_fallbacks_for_injected_workbench_css():
    host=(ROOT/'Server/engine/ifplayer.py').read_text(encoding='utf-8')
    assert 'var(--vscode-menu-background,#1f1f1f)' in host
    assert 'var(--vscode-menu-selectionBackground,#04395e)' in host
    assert 'var(--vscode-menu-selectionForeground,#fff)' in host
    assert 'var(--vscode-toolbar-hoverBackground,rgba(127,127,127,.18))' in host
    assert '#cinterforge-activity-menu:hover,#cinterforge-activity-menu[aria-expanded="true"]' in host
