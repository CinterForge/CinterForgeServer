from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]




def test_normal_single_story_launch_does_not_start_python_graph_or_traversal_pipeline():
    launcher = (ROOT / "Server" / "engine" / "ifplayer.py").read_text(encoding="utf-8")
    play = launcher.split("def play(", 1)[1].split("def _stage_browser_presentation", 1)[0]
    assert "build_canonical_if_graph(" not in play
    assert "prepare_canonical_if_graph(runtime, runtime_output_dir" not in play
    assert "_stage_browser_presentation(" in play
    assert "_start_browser_resource_server(" in play

def test_player_controls_do_not_depend_on_optional_backend_presence():
    agents = (ROOT / "Runtime/Engine/Graph/CIFAgents.js").read_text(encoding="utf-8")
    panels = (ROOT / "Runtime/Engine/UI/CIFPanels.js").read_text(encoding="utf-8")
    runtime = (ROOT / "Runtime/Engine/Play/CIFRuntime.js").read_text(encoding="utf-8")
    assert "const browserPlay = mode === 'play' && CIFRuntime.browserOwnsSession();" in agents
    assert "CIFRuntime.setBrowserLead(paused)" in agents
    assert "runtimeFetch('/player/saves')" not in panels
    assert "runtimeFetch('/player/save'" not in panels
    assert "runtimeFetch(`/player/${action}`" not in panels
    assert "window.CINTERFORGE_IF_HOST_BASE || window.CINTERFORGE_IF_AUTHORING_BASE" not in runtime









def test_browser_lead_yields_for_presentation_and_shared_session_drives_selected_actor():
    root = Path(__file__).resolve().parents[3]
    runtime = (root / 'Runtime/Engine/Session/CinterZMachineRuntime.js').read_text()
    panels = (root / 'Runtime/Engine/UI/CIFPanels.js').read_text()
    agents = (root / 'Runtime/Engine/Graph/CIFAgents.js').read_text()
    assert "requestAnimationFrame(() => setTimeout(resolve, 0))" in runtime
    assert "filter(row => String(row.agent || 'Player') === activeSessionAgent)" in panels
    assert "if (!browserSession && ifplayerFrobozzMode()" in panels
    assert "requestAnimationFrame(() => {" in agents


def test_player_follow_session_shows_shared_browser_transcript():
    root = Path(__file__).resolve().parents[3]
    panels = (root / 'Runtime/Engine/UI/CIFPanels.js').read_text()
    assert "const playerEvents = activeSessionAgent === 'Player'" in panels
    assert 'CINTERFORGE_IF_PLAYER_FOLLOW_TRANSCRIPT' in panels
    assert 'Follow is continuous across CCA/Zork boundaries' in panels
    assert "allBrowserEvents.filter(row => String(row.agent || 'Player') === activeSessionAgent)" in panels


def test_every_browser_lead_agent_drags_player_location():
    root = Path(__file__).resolve().parents[3]
    session = (root / 'Runtime/Engine/Session/CinterIFSession.js').read_text()
    assert "if (owner !== 'Player') this.state.agent_locations.Player={room_id:room, room_name:room};" in session
    assert "owner === 'Agatha'" not in session


def test_browser_lead_serializes_interpreter_producers():
    root = Path(__file__).resolve().parents[3]
    runtime = (root / 'Runtime/Engine/Session/CinterZMachineRuntime.js').read_text()
    assert "const previousTask = cinterZMachineLeadTask" in runtime
    assert "try { await previousTask; } catch (_) {}" in runtime
    assert "token !== cinterZMachineLeadToken" in runtime
    assert "superseded:true" in runtime


def test_unified_presentation_does_not_initialize_dormant_browser_interpreters():
    root = Path(__file__).resolve().parents[3]
    runtime = (root / 'Runtime/Engine/Play/CIFRuntime.js').read_text()
    start = runtime.index('static async loadUnifiedWorldStates')
    end = runtime.index('static unifiedActorRoom', start)
    body = runtime[start:end]
    assert 'cinterZMachineWorldSessions' in body
    assert 'cinterZMachineWorldSession(game)' not in body


def test_new_unified_game_initializes_only_starting_browser_interpreter():
    root = Path(__file__).resolve().parents[3]
    runtime = (root / 'Runtime/Engine/Play/CIFRuntime.js').read_text()
    bocfel = (root / 'Runtime/Engine/Session/CinterZMachineRuntime.js').read_text()
    start = runtime.index('static async newUnifiedGame')
    end = runtime.index('static async', start + 20)
    body = runtime[start:end]
    assert 'games.map(game => window.cinterZMachinePlayerNew(game))' not in body
    assert 'games.map(game => window.cinterZMachineResetWorld(game))' in body
    assert 'await window.cinterZMachinePlayerNew(startGame)' in body
    assert "window.cinterZMachineResetWorld = function" in bocfel
    assert "[if-single-interpreter]" in body






def test_world_selection_is_passive_and_only_lead_transition_initializes_destination():
    root = Path(__file__).resolve().parents[3]
    runtime = (root / 'Runtime/Engine/Play/CIFRuntime.js').read_text()
    set_world = runtime[runtime.index('static async setCinterWorld(game)'):]
    set_world = set_world[:set_world.index('static async setRunModeForGame') if 'static async setRunModeForGame' in set_world else set_world.index('\n    }\n', 1000) + 7]
    assert 'cinterZMachineWorldSession(game)' not in set_world
    transition = runtime[runtime.index('static async transitionToGame(game'):runtime.index('static async advanceCompletedStory', runtime.index('static async transitionToGame(game'))]
    assert "await window.cinterZMachinePlayerSession(game);" in transition
    assert "[if-lead-runtime-transition]" in transition


def test_browser_lead_publishes_single_producer_identity_and_projects_each_turn_once():
    root = Path(__file__).resolve().parents[3]
    runtime = (root / 'Runtime/Engine/Session/CinterZMachineRuntime.js').read_text()
    agents = (root / 'Runtime/Engine/Graph/CIFAgents.js').read_text()
    assert "window.CINTERFORGE_IF_ACTIVE_LEAD_GAME = leadGame" in runtime
    assert "activeLeadGame === String(game)" in agents
    assert "cinterforge-zmachine-session-state" in agents
    lead_listener = agents.split("window.addEventListener('cinterforge-zmachine-lead-step'", 1)[1].split('});', 1)[0]
    assert 'applyBrowserSessionState' not in lead_listener

def test_owned_terminal_prompt_is_transport_not_python_gameplay_authority():
    root = Path(__file__).resolve().parents[3]
    runtime = (root / 'Runtime/Engine/Play/CIFRuntime.js').read_text()
    server = (root / 'Server' / 'engine' / 'ifplayer.py').read_text()
    assert '/host/terminal-command' in runtime
    assert 'CIFRuntime.playerCommand(command)' in runtime
    assert 'cinterZMachineLeadStop' in runtime
    assert 'server.terminal_commands.put(command)' in server
    assert 'input("IFPlayer> ")' in server
