from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]

def test_editor_tabs_are_reshuffled_without_recreating_session_or_input_views():
    html=(ROOT/'ifeditor.html').read_text(encoding='utf-8')
    assert 'id="session-tab"' not in html
    assert 'id="input-tab"' not in html
    assert 'Project &middot; F1' in html
    assert 'id="run-mode-solve"' not in html
    assert 'id="generate-cards"' not in html
    assert 'id="play-built-player"' in html
    assert 'id="session-console"' in html
    assert 'id="input-browser"' in html


def test_execution_keyboard_and_persistence_contract():
    lobby=(ROOT/'Runtime/Engine/UI/CIFLobby.js').read_text(encoding='utf-8')
    mapping=(ROOT/'Runtime/Engine/Map/CIFMapRuntime.js').read_text(encoding='utf-8')
    assert "key === 'z'" in lobby and "stageMode==='session'?'rpg':'session'" in lobby
    assert "key === 'o'" in lobby and 'toggleInputOverlay' in lobby
    assert 'playerExecutionView' in lobby and 'editorTestView' in lobby
    assert "stageMode === 'rpg' || stageMode === 'session'" in mapping


def test_player_play_scene_is_not_hidden_by_player_shell_and_input_is_overlayed():
    session_css=(ROOT/'Style/04-session.css').read_text(encoding='utf-8')
    css=(ROOT/'Style/ifplayer.css').read_text(encoding='utf-8')
    player_hide=session_css[session_css.index('/* Shipped Player presentation.'):]
    assert '#if_root.if_player-shell #rpg-browser,' not in player_hide
    assert '#if_root.if_player-shell #input-browser,' in player_hide
    assert '#if_root.if_input-overlay #input-browser' in css
    assert 'display:flex !important' in css

def test_editor_starts_in_project_with_surrounding_if_ui_hidden():
    lobby=(ROOT/'Runtime/Engine/UI/CIFLobby.js').read_text(encoding='utf-8')
    assert "await setStageMode('code', { persist: false });" in lobby
    assert "setGameMode(true);" in lobby
    css=(ROOT/'Style/03-cards-agents.css').read_text(encoding='utf-8')
    hidden_rule=css[css.index('#if_root.if_game-mode #left-column'):css.index('#if_root.if_game-mode #top-status-bar')]
    assert '#stage-tabs' not in hidden_rule
    assert 'calc(var(--top-status-height) + var(--stage-tabs-height))' in css



def test_player_play_transition_is_immediate_after_readiness():
    lobby=(ROOT/'Runtime/Engine/UI/CIFLobby.js').read_text(encoding='utf-8')
    block=lobby[lobby.index('static async startPlayer()'):lobby.index('static stopPlayer()', lobby.index('static async startPlayer()'))]
    assert block.index("this.setPlayerSplash('playing');") < block.index('await this.enterExecutionView();')

def test_player_start_button_has_explicit_enabled_presentation():
    css=(ROOT/'Style/ifplayer.css').read_text(encoding='utf-8')
    assert '#if_root #player-start-button:not(:disabled){cursor:pointer;background:var(--blue);color:#fff' in css



def test_standalone_owb_import_is_document_relative_not_origin_rooted():
    source=(ROOT/'Runtime/Engine/Player/CIFPlayerRPG.js').read_text(encoding='utf-8')
    load=source[source.index('static async LoadScene(mode)'):source.index('static async loadClassic', source.index('static async LoadScene(mode)')) if 'static async loadClassic' in source[source.index('static async LoadScene(mode)'):] else len(source)]
    assert "new URL('Runtime/Engine/Play/CIFRPGRuntime.js?cinterforge_direct=1', document.baseURI).href" in load
    assert '`${base}/Runtime/Engine/Play/CIFRPGRuntime.js' not in load


def test_frozen_graph_replacement_preserves_viewer_identity_and_responsive_size():
    graph=(ROOT/'Runtime/Engine/Graph/CIFGraph.js').read_text(encoding='utf-8')
    assert "imported.id='graph-placeholder'" in graph
    assert "imported.setAttribute('width', '100%')" in graph
    assert "imported.setAttribute('height', '100%')" in graph
    assert "imported.setAttribute('preserveAspectRatio', 'xMidYMid meet')" in graph




def test_graph_markers_accept_published_room_name_without_room_id():
    agents=(ROOT/'Runtime/Engine/Graph/CIFAgents.js').read_text(encoding='utf-8')
    assert "agent.map_room_id || agent.room_id || agent.map_room_name || agent.room_name" in agents
    assert "const roomKey = markerRoomKey(agent);" in agents
    assert "if (!roomKey || !mapPosition)" in agents
    assert "room_id: playerSession.current_room" in agents
    assert "room_name: playerSession.current_location" in agents
