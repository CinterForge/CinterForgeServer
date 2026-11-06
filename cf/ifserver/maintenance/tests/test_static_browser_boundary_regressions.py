from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]

def test_resource_only_rpg_never_posts_client_log():
    text=(ROOT/'Runtime/Engine/Player/CIFPlayerRPG.js').read_text()
    block=text[text.index('static Log('):text.index('static RuntimeBase(')]
    assert '/client-log' not in block





def test_project_startup_publishes_theme_before_codeoss_navigation():
    text=(ROOT/'Runtime/Engine/UI/CIFLobby.js').read_text()
    authoring=text[text.index('} else {', text.index('if (playerShell)')):text.index('await loadLiveState()')]
    assert authoring.index('applyUiTheme();') < authoring.index("await setStageMode('code'")

def test_code_tab_uses_static_capability_without_readiness_fetch():
    root = Path(__file__).resolve().parents[3]
    js = (root / "Runtime/Engine/Map/CIFMapRuntime.js").read_text()
    py = (root / "Server" / "engine" / "ifplayer.py").read_text()
    assert "fetch('/codeoss_ready.json'" not in js
    assert "CINTERFORGE_IF_CODEOSS_AVAILABLE" in js
    assert "CINTERFORGE_IF_CODEOSS_AVAILABLE" in py

def test_owned_host_can_mirror_browser_console_to_terminal():
    root = Path(__file__).resolve().parents[3]
    runtime = (root / "Runtime/Engine/Play/CIFRuntime.js").read_text()
    server = (root / "Server" / "engine" / "ifplayer.py").read_text()
    assert "/host/console" in runtime
    assert 'path == "/host/console"' in server
    assert "CINTERFORGE_IF_HOST_BASE" in runtime


def test_frobozz_codeoss_capability_reuses_validated_static_staging_result():
    root = Path(__file__).resolve().parents[3]
    py = (root / 'Server' / 'engine' / 'ifplayer.py').read_text()
    assert 'codeoss_available = "window.CINTERFORGE_IF_CODEOSS_AVAILABLE = true;" in staged_bootstrap_text' in py
    assert '("true" if (unified / "codeoss/out/vs/code/browser/workbench/workbench.html").is_file() else "false")' not in py






def test_frobozz_static_host_live_serves_cinterforge_code_extension():
    py = (ROOT / "Server" / "engine" / "ifplayer.py").read_text(encoding="utf-8")
    resolver = (ROOT / "Server" / "engine" / "http_paths.py").read_text(encoding="utf-8")
    assert 'from cinter.ifserver.engine.http_paths import resolve_ifplayer_http_path' in py
    assert 'if path.startswith("/codeoss/extensions/cinterforge-if/")' in resolver
    assert 'extension_root = (Path(__file__).resolve().parents[2] / "Authoring" / "codeoss_extension").resolve()' in resolver
    assert 'return candidate' in resolver




def test_ifplayer_serves_packaged_codeoss_without_runtime_tree_copy():
    py = (ROOT / "Server" / "engine" / "ifplayer.py").read_text(encoding="utf-8")
    resolver = (ROOT / "Server" / "engine" / "http_paths.py").read_text(encoding="utf-8")
    assert 'from cinter.ifserver.engine.http_paths import resolve_ifplayer_http_path' in py
    assert 'if path.startswith("/codeoss/")' in resolver
    assert 'from cinter.ifserver.maintenance.install.codeoss_install import codeoss_web_root' in resolver
    assert 'candidate = _safe_child(Path(codeoss_web_root())' in resolver
    assert 'shutil.copytree(codeoss_source, codeoss_target)' not in py






def test_embedded_graph_edges_are_visible_on_dark_canvas():
    graph = (ROOT / "Runtime" / "Engine" / "Graph" / "CIFGraph.js").read_text(encoding="utf-8")
    assert "edge.style.setProperty('stroke', dark ? '#7f8a96' : '#65707c', 'important')" in graph
    assert "arrow.style.setProperty('fill', dark ? '#7f8a96' : '#65707c', 'important')" in graph
    assert "root.querySelectorAll('g.edge polygon')" in graph

def test_story_product_rejects_disconnected_svg_when_canonical_has_structural_edges():
    stage=(ROOT.parent/'build_cinterforge'/'interactiveFiction'/'stage_if_story_products.py').read_text(encoding='utf-8')
    assert "edge.get('type') in {'structural_exit', 'structural_procedural_bridge'}" in stage
    assert 'verified graph SVG contains no Graphviz edge geometry' in stage


