from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]

def test_frobozz_launch_is_browser_owned_and_has_no_child_control_bootstrap():
    source=(ROOT/'Server/engine/ifplayer.py').read_text(encoding='utf-8')
    body=source[source.index('def play_frobozz('):source.index('\ndef main(', source.index('def play_frobozz('))]
    assert 'launch_python_module(' not in body
    assert '_bootstrap_port(' not in body
    assert 'CINTERFORGE_IF_CONTROL_PORTS = null' in body
    assert 'CINTERFORGE_IF_BROWSER_STORIES' in body
    assert 'story_url' in body and 'program_url' in body

def test_browser_runtime_keeps_one_vm_session_per_frobozz_story():
    runtime=(ROOT/'Runtime/Engine/Session/CinterZMachineRuntime.js').read_text(encoding='utf-8')
    host=(ROOT/'Runtime/Engine/Play/CIFBrowserHost.js').read_text(encoding='utf-8')
    assert 'const cinterZMachineWorlds = new Map()' in runtime
    assert 'window.cinterZMachineWorldSession' in runtime
    assert 'window.CINTERFORGE_IF_BROWSER_STORIES' in host
    assert 'browserStory.story_url' in host
    assert 'browserStory.program_url' in host







def test_frobozz_graph_uses_active_story_logical_svg_not_unified_spatial_map():
    graph=(ROOT/'Runtime/Engine/Graph/CIFGraph.js').read_text(encoding='utf-8')
    refresh=graph[graph.index('static async refreshMajorSurfaces'):graph.index('static async refreshMajorSurfaces')+5000]
    assert "CIFRuntime.storyResourceUrl(activeGameKey(), 'logical_graph.svg')" in refresh
    assert 'frobozz_map.json' not in refresh


def test_graph_uses_frozen_update_data_graphviz_geometry_and_live_overlay():
    graph=(ROOT/'Runtime/Engine/Graph/CIFGraph.js').read_text(encoding='utf-8')
    assert "storyResourceUrl(activeGameKey(), 'logical_graph.svg')" in graph
    assert "runtimeAssetUrl('world_svg.svg')" in graph
    assert "renderer:'frozen-graphviz-svg'" in graph
    assert 'renderSVGElement' not in graph
    assert 'applyUiTheme();' in graph
    assert 'updatePlayer(lastLiveState)' in graph

def test_lead_captures_its_world_across_async_roster_rebinds():
    runtime = (ROOT / 'Runtime' / 'Engine' / 'Session' / 'CinterZMachineRuntime.js').read_text(encoding='utf-8')
    assert 'const leadWorld = cinterZMachineWorld(leadGame);' in runtime
    assert 'const leadHost = leadWorld.runtime && leadWorld.runtime.host;' in runtime
    assert "console.info('[if-lead-world]'" in runtime
    assert "console.error('[if-lead-world-mismatch]'" in runtime
    assert 'await leadHost.loadProgramData()' in runtime
    assert 'cinterZMachineCommands(leadWorld.session)' in runtime
    assert 'session.recordTurn(value, output' in runtime
    assert "console.info('[if-lead-program]'" in runtime
    assert 'game:leadGame, commandIndex:index + 1, commandTotal:commands.length' in runtime
    assert "console.debug(`[if-interpreter] ${commandIndex" in runtime
    assert "console.error('[if-lead-failed]'" in runtime
    assert "console.info('[if-lead-complete]'" in runtime




def test_browser_lead_uses_verified_seed_and_chains_frobozz_titles():
    runtime = (ROOT / 'Runtime' / 'Engine' / 'Session' / 'CinterZMachineRuntime.js').read_text(encoding='utf-8')
    presentation = (ROOT / 'Runtime' / 'Engine' / 'Play' / 'CIFRuntime.js').read_text(encoding='utf-8')
    launcher = (ROOT / 'Server' / 'engine' / 'ifplayer.py').read_text(encoding='utf-8')
    assert "this.machine.executor.setRandomSeed(this.randomSeed)" in runtime
    assert "mode:verifiedFlow.length?'verified-literal':'baseline'" in runtime
    assert 'random_seed' in launcher and 't.random_seed' in launcher
    assert "console.info('[if-lead-transition]'" in presentation
    assert 'result = await window.cinterZMachineLeadStart();' in presentation
    assert 'CIFRuntime.transitionToGame(String(row.to)' in presentation

def test_interpreter_trace_is_complete_but_debug_level():
    runtime = (ROOT / 'Runtime' / 'Engine' / 'Session' / 'CinterZMachineRuntime.js').read_text(encoding='utf-8')
    assert "${responseSummary}`);" in runtime
    assert "console.error(`[if-interpreter-error]" in runtime


def test_browser_host_preserves_verified_random_seed_from_program_data():
    host=(ROOT/'Runtime/Engine/Play/CIFBrowserHost.js').read_text(encoding='utf-8')
    assert 'random_seed:Math.max(1, Number(payload.random_seed || 1) | 0)' in host


def test_browser_zmachine_transcript_excludes_upper_status_window_text():
    runtime = (ROOT / 'Runtime' / 'Engine' / 'Session' / 'CinterZMachineRuntime.js').read_text(encoding='utf-8')
    assert "if(this.currentWindow===0) this.output.push(v)" in runtime
    assert "setWindow(v){this.currentWindow=v;}" in runtime

def test_frobozz_shared_program_accepts_runnable_story_without_verified_replay():
    launcher=(ROOT/'Server/engine/ifplayer.py').read_text(encoding='utf-8')
    helper=launcher[launcher.index('def _stage_static_browser_runtime('):launcher.index('\ndef ', launcher.index('def _stage_static_browser_runtime(') + 4)]
    body=launcher[launcher.index('def play_frobozz('):launcher.index('\ndef main(', launcher.index('def play_frobozz('))]
    assert 'verified_replay_override: Path | None = None' in helper
    assert 'verified_replay_override.resolve() if verified_replay_override is not None' in helper
    assert 'first_verified_replay = _frobozz_verified_replay(repo, story_id, graph_dir)' in body
    assert 'replay = _frobozz_verified_replay(repo, story_id, graph_dir)' in body
    assert '_frobozz_graph_resource(graph_dir, "world_svg.svg", "SVG/canonical_graph_base.svg")' in body
    assert 'verified_replay_override=first_verified_replay' in body
    assert 'if not isinstance(shared_commands, list):' in body
    assert 'if not isinstance(shared_commands, list) or not shared_commands:' not in body
    assert 'def _frobozz_verified_replay(repo: Path, story_id: str, graph_dir: Path) -> Path | None:' in launcher
    assert 'return None' in launcher[launcher.index('def _frobozz_verified_replay('):launcher.index('\ndef ', launcher.index('def _frobozz_verified_replay(') + 4)]
    assert 'shared_program_payload != start_program_payload' in body
    assert 'shutil.copyfile(start_program, unified / "SVG" / "program.json")' not in body

def test_frobozz_shared_program_is_exact_start_story_program():
    body=(ROOT/'Server/engine/ifplayer.py').read_text(encoding='utf-8')
    assert 'start_program = unified / "Story" / "stories" / start_alias / "program.json"' in body
    assert 'viewer=unified/"ifeditor.html"' in body
    assert 'bootstrap=unified/"Runtime"/"Engine"/"Play"/"CIFPlayBootstrap.js"' in body
    assert 'viewer=unified/"SVG"/"ifplayer.html"' not in body
    assert 'shutil.copy2(start_program, shared_program)' in body
    assert 'shared_program_payload != start_program_payload' in body


def test_frobozz_editor_bootstrap_advertises_fixed_authoring_host():
    launcher=(ROOT/'Server/engine/ifplayer.py').read_text(encoding='utf-8')
    body=launcher[launcher.index('def play_frobozz('):launcher.index('\ndef main(', launcher.index('def play_frobozz('))]
    assert 'window.CINTERFORGE_IF_HOST_BASE = window.location.origin;' in body
    assert 'window.CINTERFORGE_IF_AUTHORING_BASE = window.location.origin;' in body
    assert 'window.CINTERFORGE_IF_ASSETS_PUBLIC_BASE_URL' in body


def test_frobozz_command_line_launches_editor_without_forced_autoplay():
    launcher=(ROOT/'Server/engine/ifplayer.py').read_text(encoding='utf-8')
    body=launcher[launcher.index('def play_frobozz('):launcher.index('\ndef main(', launcher.index('def play_frobozz('))]
    assert 'viewer=unified/"ifeditor.html"' in body
    assert 'url=_viewer_url(port,unified,viewer)' in body
    assert '?autoplay=1' not in body
    assert 'window.CINTERFORGE_IF_AUTO_PLAY = false;' in body
