from pathlib import Path
import json
import sys
import threading
import urllib.request

from playwright.sync_api import sync_playwright

IFPLAYER = Path(__file__).resolve().parents[3]
AGENTS_JS = IFPLAYER / "Runtime/Engine/Graph/CIFAgents.js"
RUNTIME_JS = IFPLAYER / "Runtime/Engine/Play/CIFRuntime.js"


def test_real_browser_lead_then_follow_starts_and_stops_browser_loop():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path="/usr/bin/chromium", args=["--no-sandbox"])
        page = browser.new_page()
        page.set_content('<button id="run"></button><div id="status"></div>')
        page.add_script_tag(content="""
            window.CINTERFORGE_IF_RESOURCE_ONLY=true;
            window.CINTERFORGE_IF_GLOBAL_RUN_MODE='idle';
            window.CINTERFORGE_IF_GLOBAL_RUN_PAUSED=false;
            window.lastLiveState={run_mode:'idle',paused:false};
            window.runModePlayButton=document.getElementById('run');
            window.runModeSolveButton=null; window.sessionLeadStatus=document.getElementById('status');
            window.sessionAgentTabs=[]; window.specialistSessionControls=null; window.specialistSessionToggles=[]; window.inventoryAgentTabs=[]; window.worldOwnerTabs=[];
            window.sessionHistory=null; window.liveIndicator={textContent:''};
            window.uiString=(k,f)=>f; window.primaryAgentForGame=()=> 'Agatha'; window.cinterGameKey=()=> 'dracula';
            window.ifplayerFrobozzMode=()=>false; window.renderSession=()=>{}; window.ifGetElementById=id=>document.getElementById(id);
            window.renderInventory=()=>{}; window.updatePlayer=()=>{}; window.updateMapLive=()=>{}; window.stageMode='session'; window.activeSessionAgent='Player'; window.activeInventoryCharacter='Player'; window.activeWorldOwner='Player';
            window.__leadStarts=0; window.__leadStops=0;
            window.CIFRuntime={ensureBrowserZMachine:async()=>{}, runtimeAssetBase:()=>'', browserOwnsSession:()=>true, browserLeadState:()=>({mode:window.CINTERFORGE_IF_GLOBAL_RUN_MODE||'idle',paused:!!window.CINTERFORGE_IF_GLOBAL_RUN_PAUSED}), setBrowserLead:async enabled=>{ if(enabled){window.__leadStarts++; window.CINTERFORGE_IF_GLOBAL_RUN_MODE='play'; window.CINTERFORGE_IF_GLOBAL_RUN_PAUSED=false; return {ok:true,mode:'play',paused:false,task:Promise.resolve({ok:true,player_session:{}})};} window.__leadStops++; window.CINTERFORGE_IF_GLOBAL_RUN_MODE='play'; window.CINTERFORGE_IF_GLOBAL_RUN_PAUSED=true; return {ok:true,mode:'play',paused:true};}};
        """)
        page.add_script_tag(path=str(AGENTS_JS))
        page.evaluate("CIFAgents.updateRunRosterVisibility=()=>{}; CIFAgents.updateRunModeControls(window.lastLiveState)")
        assert page.locator('#run').inner_text() == 'Lead'
        page.evaluate("CIFAgents.setRunMode('play')")
        page.wait_for_function("window.__leadStarts === 1")
        assert page.locator('#run').inner_text() == 'Follow'
        assert page.locator('#status').inner_text() == 'Agatha leads; Player follows.'
        page.evaluate("CIFAgents.setRunMode('play')")
        page.wait_for_function("window.__leadStops === 1")
        assert page.locator('#run').inner_text() == 'Lead'
        assert page.locator('#status').inner_text() == 'Player leads; Agatha follows.'
        browser.close()


def test_standalone_host_quit_returns_to_catalog_without_stopping_server(tmp_path, monkeypatch):
    # Exercise the real HTTP handler/lifecycle without staging the full publication.
    server_root = str(IFPLAYER.parents[1])
    if server_root not in sys.path: sys.path.insert(0, server_root)
    from cinter.ifserver.engine import ifplayer as module
    monkeypatch.setattr(module, "_stage_static_browser_runtime", lambda root, runtime, **kwargs: (root / "SVG").mkdir(parents=True, exist_ok=True))
    root = tmp_path / "runtime"; root.mkdir(); (root / "Runtime" / "Engine" / "Play").mkdir(parents=True); (root / "Runtime" / "Engine" / "Play" / "CIFPlayBootstrap.js").write_text("", encoding="utf-8")
    runtime = tmp_path / "story.z8"; runtime.write_bytes(b"\\x08fixture")
    server = module._start_browser_resource_server(root, runtime, alias="dracula", title="Dracula", primary_agent="Agatha")
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}/host/quit",
        data=json.dumps({"intent":"operator-quit"}).encode(),
        headers={"Content-Type":"application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=2) as response:
        assert response.status == 200
        assert json.loads(response.read()) == {"ok": True, "catalog": True}
    assert thread.is_alive()
    shutdown = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}/host/operator-shutdown",
        data=b"{}", headers={"Content-Type":"application/json"}, method="POST")
    with urllib.request.urlopen(shutdown, timeout=2) as response:
        assert response.status == 200
        assert json.loads(response.read()) == {"ok": True, "shutdown": True}
    thread.join(timeout=2)
    assert not thread.is_alive()
    server.server_close()



def test_real_chromium_viewing_frobozz_worlds_never_initializes_dormant_interpreters():
    """Presentation-only world switching must not wake Bocfel VMs."""
    world_js = (IFPLAYER / "Runtime/Engine/World/CIFWorldStore.js").read_text(encoding="utf-8")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path="/usr/bin/chromium", args=["--no-sandbox"])
        page = browser.new_page()
        page.set_content("<div></div>")
        page.add_script_tag(content="""
            window.CINTERFORGE_IF_MODE='frobozz';
            window.CINTERFORGE_IF_RESOURCE_ONLY=true;
            window.CINTERFORGE_IF_BROWSER_STORIES={cca:{},zork1:{},zork2:{},zork3:{}};
            window.CINTERFORGE_IF_CONTROL_PORTS={};
            window.__initCalls=0; window.__snapshotCalls=0;
            window.cinterZMachineWorldSession=async()=>{ window.__initCalls++; return {player_session:{}}; };
            window.cinterZMachineWorldSessions=()=>{ window.__snapshotCalls++; return {cca:{player_session:{current_location:'start'}}}; };
            window.ifplayerFrobozzMode=()=>true;
            window.loadPresentationConfiguration=async()=>{};
            window.refreshMajorSurfaces=async()=>{};
            window.refreshAgentThumbnailSources=()=>{};
            window.loadLiveState=async()=>{};
            window.setLiveIndicator=()=>{};
            window.selectedSpatialRoomId=''; window.selectedSpatialGroupId='';
            window.currentSpatialSelectionIds=new Set(); window.lastLiveState=null;
            window.lastTopologyRevision=null; window.sessionEvents=[];
            window.sessionLastEventId=0; window.panelData={};
            window.presentationConfigurationLoading=null;
        """)
        page.add_script_tag(content=world_js)
        result = page.evaluate("""async()=>{
            for (const game of ['cca','zork1','zork2','zork3']) await switchUnifiedGame(game);
            return {initCalls:window.__initCalls,snapshotCalls:window.__snapshotCalls,active:window.CINTERFORGE_IF_ACTIVE_GAME};
        }""")
        assert result == {"initCalls": 0, "snapshotCalls": 4, "active": "zork3"}
        browser.close()



def test_second_server_reclaims_legacy_ifplayer_without_identity(tmp_path, monkeypatch):
    """A stale pre-identity IFPlayer on stable port is recognized by its shell and quit."""
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    server_root = str(IFPLAYER.parents[1])
    if server_root not in sys.path: sys.path.insert(0, server_root)
    from cinter.ifserver.engine import ifplayer as module
    monkeypatch.setenv("CINTERFORGE_IFPLAYER_PORT", "18086")
    monkeypatch.setattr(module, "_stage_static_browser_runtime", lambda root, runtime, **kwargs: (root / "SVG").mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(module, "_prepare_code_story_workspace", lambda root, runtime, **kwargs: root / ".workspace")

    legacy_root = tmp_path / "legacy"; (legacy_root / "SVG").mkdir(parents=True)
    (legacy_root / "SVG" / "ifplayer.html").write_text(
        '<meta name="cinterforge-if-pipeline"><div>CinterForge Interactive Fiction</div><canvas id="ifplayer-rpg-canvas"></canvas>',
        encoding="utf-8")
    class LegacyHandler(SimpleHTTPRequestHandler):
        def log_message(self, *_args): pass
        def do_POST(self):
            if self.path != "/host/quit": self.send_error(404); return
            self.send_response(200); self.send_header("Content-Length", "11"); self.end_headers(); self.wfile.write(b'{"ok":true}')
            threading.Thread(target=self.server.shutdown, daemon=True).start()
    class LegacyServer(ThreadingHTTPServer):
        allow_reuse_address = True
    legacy = LegacyServer(("127.0.0.1", 18086), partial(LegacyHandler, directory=str(legacy_root)))
    def _serve_legacy():
        try: legacy.serve_forever(poll_interval=0.01)
        finally: legacy.server_close()
    thread = threading.Thread(target=_serve_legacy, daemon=True); thread.start()

    runtime = tmp_path / "story.z8"; runtime.write_bytes(b"\x08fixture")
    root = tmp_path / "new"; root.mkdir()
    replacement = module._start_browser_resource_server(root, runtime, alias="dracula", title="Dracula", primary_agent="Agatha")
    try:
        assert replacement.server_address[1] == 18086
        thread.join(timeout=2)
        assert not thread.is_alive()
    finally:
        replacement.server_close(); legacy.server_close()

def test_second_owned_server_reclaims_fixed_port_and_closes_old_socket(tmp_path, monkeypatch):
    """Regression for Mac/Windows restart: administrative shutdown must release the socket while gameplay Quit does not."""
    server_root = str(IFPLAYER.parents[1])
    if server_root not in sys.path: sys.path.insert(0, server_root)
    from cinter.ifserver.engine import ifplayer as module
    monkeypatch.setenv("CINTERFORGE_IFPLAYER_PORT", "18085")
    monkeypatch.setattr(module, "_stage_static_browser_runtime", lambda root, runtime, **kwargs: (root / "SVG").mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(module, "_prepare_code_story_workspace", lambda root, runtime, **kwargs: root / ".workspace")
    runtime = tmp_path / "story.z8"; runtime.write_bytes(b"\\x08fixture")
    first_root = tmp_path / "first"; first_root.mkdir(); (first_root / "Runtime" / "Engine" / "Play").mkdir(parents=True); (first_root / "Runtime" / "Engine" / "Play" / "CIFPlayBootstrap.js").write_text("", encoding="utf-8")
    second_root = tmp_path / "second"; second_root.mkdir(); (second_root / "Runtime" / "Engine" / "Play").mkdir(parents=True); (second_root / "Runtime" / "Engine" / "Play" / "CIFPlayBootstrap.js").write_text("", encoding="utf-8")
    first = module._start_browser_resource_server(first_root, runtime, alias="first", title="First", primary_agent="Agatha")
    thread = threading.Thread(target=first.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    second = module._start_browser_resource_server(second_root, runtime, alias="second", title="Second", primary_agent="Agatha")
    try:
        assert second.server_address[1] == 18085
        thread.join(timeout=2)
        assert not thread.is_alive()
    finally:
        second.server_close()


def test_project_switch_keeps_backend_process_and_launcher_loop():
    """Selecting another Project must recycle only the story session, never exec/exit the backend."""
    source = (IFPLAYER / "Server/engine/ifplayer.py").read_text(encoding="utf-8")
    assert "os.execve(" not in source
    assert "def _exec_requested_story_switch" not in source
    assert "switching project in existing backend process" in source
    main_body = source[source.index("def main("):]
    assert "while True:" in main_body
    assert "requested = result.strip()" in main_body


def test_select_project_shutdown_is_listener_only():
    """The select endpoint may stop serve_forever so it can rebind legacy standalone, but must not terminate/replace Python."""
    source = (IFPLAYER / "Server/engine/ifplayer.py").read_text(encoding="utf-8")
    start = source.index('if path == "/host/select-project":')
    end = source.index('if path == "/host/play-built-player":', start)
    body = source[start:end]
    assert "self.server.ifplayer_switch_alias = selected_alias" in body
    assert "self.server.shutdown()" in body
    assert "os.exec" not in body
    assert "sys.exit" not in body


def test_project_switch_forces_unique_browser_navigation_after_new_server_ready():
    source = (IFPLAYER / "Runtime/Engine/UI/CIFLobby.js").read_text(encoding="utf-8")
    start = source.index("static async selectCatalogProject")
    end = source.index("static async showProjectCatalog", start)
    body = source[start:end]
    assert "state.current" in body
    assert "project_switch" in body
    assert "Date.now()" in body
    assert "location.replace(target.href)" in body
    assert body.index("if(!ready)") < body.index("project_switch") < body.index("location.replace(target.href)")



def test_project_catalog_selection_is_single_flight_and_all_successes_force_replacement_navigation():
    """One Load click owns the transaction; same-project selections cannot rely on a weaker Safari navigation path."""
    source = (IFPLAYER / "Runtime/Engine/UI/CIFLobby.js").read_text(encoding="utf-8")
    start = source.index("static async selectCatalogProject")
    end = source.index("static async showProjectCatalog", start)
    body = source[start:end]
    assert "window.CINTERFORGE_IF_PROJECT_SWITCH_PENDING===true" in body
    assert "window.CINTERFORGE_IF_PROJECT_SWITCH_PENDING=true" in body
    assert "cards.forEach(card=>card.disabled=true)" in body
    assert "if(list)list.hidden=true" in body
    assert "restoreSwitch(error)" in body
    assert body.count("location.replace(target.href)") == 2
    assert "else location.href=target.href" not in body
    assert body.count("target.searchParams.set('project_switch'") == 2

def test_project_reload_authoring_host_does_not_wait_for_per_game_runtime_identity():
    """A switched multi-runtime project must bootstrap from fixed legacy standalone even while a game runtime is still starting."""
    source = (IFPLAYER / "Runtime/Engine/UI/CIFLobby.js").read_text(encoding="utf-8")
    start = source.index("static async Initialize()")
    body = source[start:]
    assert "const runtimeApiInit=CIFRuntime.InitializeAPI();" in body
    assert "if (window.CINTERFORGE_IF_HOST_API_READY !== true)\n            await runtimeApiInit;" in body
    assert "&& window.CINTERFORGE_IF_HOST_API_READY !== true" in body
    assert body.index("await window.CINTERFORGE_IF_HOST_API_INIT") < body.index("if (window.CINTERFORGE_IF_HOST_API_READY !== true)")
    assert body.index("if (window.CINTERFORGE_IF_HOST_API_READY !== true)") < body.index("CIFAssetBrowser.StartAutomaticSync()")

def test_fixed_authoring_host_bootstraps_project_without_waiting_for_asset_sync():
    source = (IFPLAYER / "Runtime/Engine/UI/CIFLobby.js").read_text(encoding="utf-8")
    init = source[source.index("static async Initialize()") : source.index("const loadPresentationConfiguration", source.index("static async Initialize()"))]
    assert "const fixedAuthoringHostReady = window.CINTERFORGE_IF_HOST_API_READY === true" in init
    assert "launchSyncPromise=CIFAssetBrowser.StartAutomaticSync()" in init
    assert "if (!fixedAuthoringHostReady) launchSync=await launchSyncPromise" in init
    # A replacement Project whose fixed legacy standalone host is already authoritative must
    # dismiss the catalog before viewer bootstrap; the later ready call remains
    # for ordinary/non-switch startup completion.
    early_ready = init.index("replacement Project host ready; dismissing startup overlay")
    sync = init.index("launchSyncPromise=CIFAssetBrowser.StartAutomaticSync()")
    bootstrap = init.index("await this.bootstrapViewer()")
    assert early_ready < sync < bootstrap


def test_bootstrap_treats_fixed_authoring_host_as_online():
    source = (IFPLAYER / "Runtime/Engine/UI/CIFLobby.js").read_text(encoding="utf-8")
    start = source.index("static async bootstrapViewer()")
    end = source.index("static applySessionDisplayProfile", start)
    body = source[start:end]
    assert "window.CINTERFORGE_IF_HOST_API_READY !== true" in body
    assert "window.CINTERFORGE_IF_API_READY !== true" in body


def test_replacement_project_dismisses_startup_overlay_when_fixed_host_is_ready():
    source = (IFPLAYER / "Runtime/Engine/UI/CIFLobby.js").read_text(encoding="utf-8")
    start = source.index("static async Initialize()")
    end = source.index("const loadPresentationConfiguration", start) if "const loadPresentationConfiguration" in source[start:] else len(source)
    body = source[start:end]
    skip = body.index("const skipCatalog=")
    dismiss = body.index("replacement Project host ready; dismissing startup overlay")
    bootstrap = body.index("await this.bootstrapViewer()")
    assert skip < dismiss < bootstrap
    dismiss_block = body[dismiss-800:dismiss+300]
    assert "window.CINTERFORGE_IF_HOST_API_READY === true" in dismiss_block
    assert "this.setEditorStartup('ready')" in dismiss_block
    # Once the replacement host is authoritative, background launch sync must not
    # reopen the chooser/startup DOM with Looking/Synchronizing status.
    assert "const replacementProjectReady = skipCatalog" in body
    assert "&& !replacementProjectReady)\n            this.setEditorStartup('looking','Looking for server…')" in body
    assert "&& !replacementProjectReady)\n                this.setEditorStartup('looking','Synchronizing assets…')" in body


def test_internal_project_switch_does_not_reopen_bare_browser_url():
    """Only the initial standalone launch opens a browser; switched Projects reuse the catalog document."""
    source = (IFPLAYER / "Server/engine/ifplayer.py").read_text(encoding="utf-8")
    main_body = source[source.index("def main("):]
    assert "first_project = True" in main_body
    assert "project_serve_only = args.serve_only or not first_project" in main_body
    assert "serve_only=project_serve_only" in main_body
    assert main_body.index("project_serve_only = args.serve_only or not first_project") < main_body.index("first_project = False")


def test_frobozz_project_identity_is_not_cca_lead_identity():
    """Frobozz's CCA Lead must not make selecting Frobozz look like cca -> frobozz forever."""
    source = (IFPLAYER / "Server/engine/ifplayer.py").read_text(encoding="utf-8")
    assert 'server.ifplayer_project_alias = "frobozz"' in source
    story_list = source[source.index('if request_path == "/host/story-list":'):]
    assert 'getattr(self.server, "ifplayer_project_alias", alias)' in story_list
    select = source[source.index('if path == "/host/select-project":'):source.index('if path == "/host/play-built-player":')]
    assert 'getattr(self.server, "ifplayer_project_alias", alias)' in select
    assert "selected_alias.casefold()==current_project.casefold()" in select


def test_play_opens_local_built_product_without_cloud_publication():
    source = (IFPLAYER / "Server/engine/ifplayer.py").read_text(encoding="utf-8")
    start = source.index('if path == "/host/play-built-player":')
    end = source.index('if path == "/host/build-story-start":', start)
    body = source[start:end]
    assert "product_staging_root(repo) / 'Products' / story.story_id / 'ifplayer.html'" in body
    assert 'url = f"http://{browser_host}:{port}/BuiltPlayer/{story.story_id}/ifplayer.html"' in body
    assert 'webbrowser.open(url)' in body
    assert '_published_story_player_url' not in body
    assert 'Build first' in body
