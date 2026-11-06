from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]

def test_project_cinterforge_menu_is_first_and_exact():
    ui=(ROOT/'Authoring/codeoss_extension/workbench_ui.js').read_text(encoding='utf-8')
    block=ui[ui.index('var cinterForgeEntries = ['):ui.index('];',ui.index('var cinterForgeEntries = ['))+2]
    expected=[
        "['Save World','save-world',false]", "['Sync','sync',false]",
        "['Build','build-story',true]", "['Test','test',false]", "['Play','play',false]",
        "['Pretty Print','pretty-print',true]", "['Quit','quit',true]",
    ]
    cursor=0
    for item in expected:
        cursor=block.index(item,cursor)+len(item)
    assert "button.id = 'cinterforge-activity-menu'" in ui
    assert "var activity = document.querySelector('.part.activitybar .content')" in ui
    assert 'shapeFileMenu' not in ui


def test_toolbar_and_file_menu_share_one_command_dispatcher():
    lobby=(ROOT/'Runtime/Engine/UI/CIFLobby.js').read_text(encoding='utf-8')
    commands=(ROOT/'Runtime/Engine/Play/CIFCommands.js').read_text(encoding='utf-8')
    assert 'void CIFCommands.Dispatch(name);' in lobby
    assert 'void CIFCommands.Dispatch(command);' in lobby
    for action in ['new-story','new-room','new-entity','import-asset','pretty-print','load-story','sync','solve','generate-cards','save','save-world','build-story','test','play','quit']:
        assert f"'{action}':" in commands
    for method in ['Save','Sync','Build','Test','Play','Quit']:
        assert f"static async {method}()" in commands

def test_new_authoring_commands_are_explicit_placeholders_for_next_pass():
    commands=(ROOT/'Runtime/Engine/Play/CIFCommands.js').read_text(encoding='utf-8')
    assert "setLiveIndicator('New Room is not implemented yet.')" in commands
    assert "setLiveIndicator('New Entity is not implemented yet.')" in commands
    assert "setLiveIndicator('Import Asset is not implemented yet.')" in commands

def test_world_header_has_new_room_and_entity_dispatch_buttons():
    for name in ('ifeditor.html','ifplayer.html'):
        html=(ROOT/name).read_text(encoding='utf-8')
        assert 'data-cinterforge-command="new-room"' in html
        assert 'data-cinterforge-command="new-entity"' in html
        assert '>New Room</button>' in html
        assert '>New Entity</button>' in html
    lobby=(ROOT/'Runtime/Engine/UI/CIFLobby.js').read_text(encoding='utf-8')
    assert "document.querySelectorAll('[data-cinterforge-command]')" in lobby
    css=(ROOT/'Style/01-foundation.css').read_text(encoding='utf-8')
    assert '.world-title-actions' in css
    assert 'margin-left:auto' in css

def test_catalog_controls_and_priority_order_are_explicit():
    lobby=(ROOT/'Runtime/Engine/UI/CIFLobby.js').read_text(encoding='utf-8')
    commands=(ROOT/'Runtime/Engine/Play/CIFCommands.js').read_text(encoding='utf-8')
    editor=(ROOT/'ifeditor.html').read_text(encoding='utf-8')
    player=(ROOT/'ifplayer.html').read_text(encoding='utf-8')
    preferred=[
        'STORY-Dracula','STORY-Colossal-Cave-Adventure',
        'STORY-Zork-I-The-Great-Underground-Empire','STORY-Zork-II-The-Wizard-of-Frobozz',
        'STORY-Zork-III-The-Dungeon-Master','STORY-Frobozz',
    ]
    cursor=lobby.index('const preferred=[')
    for story in preferred:
        cursor=lobby.index(repr(story),cursor)+len(story)+2
    assert "rows.push({id:'__new_story__',title:'New Story'" in lobby
    assert "CIFCommands.Dispatch('new-story')" in lobby
    assert "document.querySelectorAll('[data-catalog-quit]')" in lobby
    assert "fetch('/host/operator-shutdown'" in commands
    assert 'data-catalog-quit' in editor and 'data-catalog-quit' in player


def test_catalog_grid_has_no_hover_translation_clip():
    css=(ROOT/'Style/ifplayer.css').read_text(encoding='utf-8')
    assert '.if-project-card[aria-selected="true"]{transform:none;' in css
    assert 'grid-template-rows:repeat(4,minmax(0,1fr))' in css
