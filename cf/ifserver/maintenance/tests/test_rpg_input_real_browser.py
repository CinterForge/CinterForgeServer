from __future__ import annotations

from pathlib import Path
import json

from playwright.sync_api import sync_playwright


IFPLAYER = Path(__file__).resolve().parents[3]
INPUT_JS = IFPLAYER / "Runtime" / "Engine" / "Player" / "CIFPlayerInput.js"
RPG_JS = IFPLAYER / "Runtime" / "Engine" / "Player" / "CIFPlayerRPG.js"


HTML = """<!doctype html><html><body>
<div id="rpg-runtime" style="position:relative;width:800px;height:600px">
  <canvas id="ifplayer-rpg-canvas" width="800" height="600" style="width:800px;height:600px"></canvas>
</div>
<div id="rpg-browser"></div><div id="rpg-status"></div><div id="bottom-explorer-status"></div>
<div id="input-profile-panels"></div>
</body></html>"""


SETTINGS_JSON = (IFPLAYER / 'Runtime' / 'Engine' / 'Settings' / 'ifplayer_settings.json').read_text(encoding='utf-8')

BOOTSTRAP = r"""
window.ifGetElementById=id=>document.getElementById(id);
window.ifQuerySelector=s=>document.querySelector(s);
window.ifQuerySelectorAll=s=>document.querySelectorAll(s);
window.uiString=(k,f)=>f;
window.ifplayerSettings=__IFPLAYER_SETTINGS__;
window.stageMode='rpg';
window.__calls=[];
window.CIFPlayerRPG={
  mode:'combat', manager:{scenes:[]},
  IsChatInputTarget:()=>false, GameplayOverlayOpen:()=>false,
  CloseTopOverlay:()=>false,
  SetStatus:s=>window.__calls.push(['status',s]),
  ModeLabel:()=> 'Combat',
  OpenChat:o=>window.__calls.push(['chat',String(o.mode||'chat')]),
  ToggleSkillTree:()=>window.__calls.push(['skills']),
  ToggleBuilderTools:()=>window.__calls.push(['builder']),
  OpenEditorTool:name=>window.__calls.push(['editor',name])
};
window.CIPlayerInteraction={GameplayLabel:()=>''};
let locked=null;
Object.defineProperty(document,'pointerLockElement',{configurable:true,get:()=>locked});
HTMLCanvasElement.prototype.requestPointerLock=function(){locked=this;document.dispatchEvent(new Event('pointerlockchange'));};
document.exitPointerLock=function(){locked=null;document.dispatchEvent(new Event('pointerlockchange'));};
"""


def _page(load_rpg: bool = False):
    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True, executable_path="/usr/bin/chromium", args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1000, "height": 800})
    page.set_content(HTML)
    page.add_script_tag(content=BOOTSTRAP.replace('__IFPLAYER_SETTINGS__', SETTINGS_JSON))
    if load_rpg:
        # Replace the minimal input-time RPG stub with the actual class. Its
        # initialization only needs the DOM helpers above for these overlay tests.
        page.add_script_tag(path=str(RPG_JS))
    else:
        page.add_script_tag(path=str(INPUT_JS))
        page.evaluate('CIFPlayerInput.load()')
    return pw, browser, page


def test_single_input_controller_drives_agreed_keyboard_and_mouse_actions():
    pw, browser, page = _page()
    try:
        page.evaluate("CIFPlayerInput.InstallRPGController(window,'walk')")

        # U is the sole Sneak/Descend key and is continuous while held.
        page.keyboard.down("u")
        page.wait_for_timeout(40)
        assert page.evaluate("CINTERFORGE_RPG_INPUT_STATE.sneak") is True
        page.keyboard.up("u")
        page.wait_for_timeout(40)
        assert page.evaluate("CINTERFORGE_RPG_INPUT_STATE.sneak") is False

        # T, / and I are utility actions routed by the same controller.
        page.keyboard.press("t")
        page.keyboard.press("/")
        page.keyboard.press("i")
        page.keyboard.press("n")
        page.keyboard.press("F7")
        page.wait_for_timeout(60)
        assert page.evaluate("window.__calls.filter(x=>x[0]==='chat').map(x=>x[1])") == ['chat', 'command', 'if']
        assert page.evaluate("window.__calls.some(x=>x[0]==='skills')") is True
        assert page.evaluate("window.__calls.some(x=>x[0]==='builder')") is True

        # Ctrl+1..Ctrl+7 are reserved editor shortcuts and must not fall through
        # to the bare-number hotbar actions.
        page.keyboard.press("Control+1")
        page.keyboard.press("Control+7")
        page.wait_for_timeout(40)
        assert page.evaluate("window.__calls.filter(x=>x[0]==='editor')") == [['editor','character'],['editor','vfx']]

        # Shift and G are separate bindings but enter the same semantic action
        # stream consumed by CIPlayerInteraction.
        page.keyboard.press("Shift")
        page.keyboard.press("g")
        page.wait_for_timeout(60)
        serials = page.evaluate("({...CINTERFORGE_RPG_INPUT_STATE.actionSerials})")
        assert serials.get("use", 0) >= 1
        assert serials.get("interact", 0) >= 1

        # Dedicated combat mechanics no longer steal hotbar slots.
        page.keyboard.press("c")
        page.keyboard.press("h")
        page.keyboard.press("v")
        page.wait_for_timeout(60)
        serials = page.evaluate("({...CINTERFORGE_RPG_INPUT_STATE.actionSerials})")
        assert serials.get("attack_combo", 0) >= 1
        assert serials.get("heavy_attack", 0) >= 1
        assert serials.get("pick", 0) >= 1

        canvas = page.locator("#ifplayer-rpg-canvas")
        box = canvas.bounding_box()
        assert box
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

        # First pointer gesture acquires lock; subsequent clicks are gameplay.
        page.mouse.click(x, y)
        page.wait_for_timeout(40)
        page.mouse.click(x, y, button="left")
        page.mouse.click(x, y, button="right")
        page.mouse.click(x, y, button="middle")
        page.wait_for_timeout(60)
        serials = page.evaluate("({...CINTERFORGE_RPG_INPUT_STATE.actionSerials})")
        assert serials.get("primary_action", 0) >= 1
        assert serials.get("secondary_action", 0) >= 1
        # V and physical middle-click are deliberately the same semantic target action.
        assert serials.get("pick", 0) >= 2

        page.mouse.wheel(0, 120)
        page.wait_for_timeout(40)
        serials = page.evaluate("({...CINTERFORGE_RPG_INPUT_STATE.actionSerials})")
        assert serials.get("cycle_hotbar", 0) >= 1
        assert page.evaluate("CINTERFORGE_RPG_INPUT_STATE.cycleHotbarDelta") == 1
    finally:
        browser.close()
        pw.stop()


def test_minecraft_style_chat_overlay_separates_chat_engine_and_if_channels():
    pw, browser, page = _page(load_rpg=True)
    try:
        page.evaluate("""() => {
            window.CIFPlayerInput={ClearRPGHeldInput(){},ExitRPGPointerLock(){}};
            window.__sent=[];
            window.CIFPanels={sendHumanMessage:async command=>{
                window.__sent.push(command);
                lastLiveState.player_session.events.push({kind:'command',command});
                lastLiveState.player_session.events.push({kind:'response',text:'Interpreter says: '+command+'\\nEOT'});
            }};
            window.lastLiveState={player_session:{events:[
                {kind:'command',command:'look'},
                {kind:'response',text:'Castle entrance\\n>\\nEOT'}
            ]}};
            window.addEventListener('CINTERFORGE_RPG_COMMAND',event=>{
                if(event.detail.command==='test'){ event.detail.handled=true; event.detail.response='Engine test ok'; }
            });
        }""")

        assert page.evaluate("CIFPlayerRPG.OpenChat({mode:'chat'})") is True
        assert page.locator("#rpg-chat-input").input_value() == ""
        page.locator("#rpg-chat-input").fill("hello world")
        page.evaluate("CIFPlayerRPG.SubmitChat()")
        page.wait_for_timeout(20)
        assert page.evaluate("window.__sent") == []
        assert "CHAT hello world" in page.locator("#rpg-chat-history").inner_text()

        assert page.evaluate("CIFPlayerRPG.OpenChat({mode:'command'})") is True
        assert page.locator("#rpg-chat-input").input_value() == "/"
        page.locator("#rpg-chat-input").fill("/test")
        page.evaluate("CIFPlayerRPG.SubmitChat()")
        page.wait_for_timeout(20)
        assert page.evaluate("window.__sent") == []
        history=page.locator("#rpg-chat-history").inner_text()
        assert "CMD /test" in history
        assert "SYS Engine test ok" in history

        page.locator("#rpg-chat-input").fill("/look")
        page.evaluate("CIFPlayerRPG.SubmitChat()")
        page.wait_for_timeout(20)
        assert page.evaluate("window.__sent") == []
        assert "Unknown command: /look" in page.locator("#rpg-chat-history").inner_text()

        assert page.evaluate("CIFPlayerRPG.OpenChat({mode:'if'})") is True
        assert page.locator("#rpg-chat-input").input_value() == "i/"
        page.locator("#rpg-chat-input").fill("i/inventory")
        page.evaluate("CIFPlayerRPG.SubmitChat()")
        page.wait_for_timeout(20)
        assert page.evaluate("window.__sent") == ["inventory"]
        history=page.locator("#rpg-chat-history").inner_text()
        assert "IF > inventory" in history
        assert "Interpreter says: inventory" in history
        assert "EOT" not in history
    finally:
        browser.close()
        pw.stop()


def test_settings_json_defines_the_complete_phase_one_rpg_control_map():
    pw, browser, page = _page()
    try:
        expected = {
            'forward': {'key':'KeyW','mouse':'none'}, 'backward': {'key':'KeyS','mouse':'none'},
            'left': {'key':'KeyA','mouse':'none'}, 'right': {'key':'KeyD','mouse':'none'},
            'jump': {'key':'Space','mouse':'none'}, 'sprint': {'key':'ControlLeft','mouse':'none'},
            'sneak': {'key':'KeyU','mouse':'none'}, 'attack_combo': {'key':'KeyC','mouse':'none'}, 'heavy_attack': {'key':'KeyH','mouse':'none'}, 'look_left': {'key':'ArrowLeft','mouse':'none'},
            'look_right': {'key':'ArrowRight','mouse':'none'}, 'look_up': {'key':'ArrowUp','mouse':'none'},
            'look_down': {'key':'ArrowDown','mouse':'none'}, 'primary_action': {'key':'','mouse':'left'},
            'secondary_action': {'key':'','mouse':'right'}, 'use': {'key':'ShiftLeft','mouse':'none'},
            'pick': {'key':'KeyV','mouse':'middle'}, 'interact': {'key':'KeyG','mouse':'none'},
            'roll': {'key':'KeyR','mouse':'none'}, 'drop': {'key':'KeyQ','mouse':'none'},
            'inventory': {'key':'KeyE','mouse':'none'}, 'offhand': {'key':'KeyF','mouse':'none'},
            'cycle_hotbar': {'key':'','mouse':'wheel'}, 'cycle_hotbar_mode': {'key':'Backquote','mouse':'none'},
            'toggle_spell_builder': {'key':'KeyM','mouse':'none'}, 'toggle_skill_tree': {'key':'KeyN','mouse':'none'},
            'chat': {'key':'KeyT','mouse':'none'}, 'command': {'key':'Slash','mouse':'none'},
            'if_command': {'key':'KeyI','mouse':'none'},
            'place_structure': {'key':'KeyP','mouse':'none'}, 'time_back_hour': {'key':'BracketLeft','mouse':'none'},
            'time_forward_hour': {'key':'BracketRight','mouse':'none'}, 'toggle_hud': {'key':'F1','mouse':'none'},
            'screenshot': {'key':'F2','mouse':'none'}, 'debug': {'key':'F3','mouse':'none'},
            'toggle_builder_tools': {'key':'F7','mouse':'none'}, 'fullscreen': {'key':'F11','mouse':'none'},
        }
        for i in range(1,10): expected[f'hotbar_{i}']={'key':f'Digit{i}','mouse':'none'}
        expected['hotbar_0']={'key':'Digit0','mouse':'none'}
        actual = page.evaluate("""() => Object.fromEntries(Object.keys(CIFPlayerInput.settings.modes.walk).map(k=>[k,CIFPlayerInput.binding('walk',k)]))""")
        for action, binding in expected.items():
            assert actual[action] == binding, (action, actual[action], binding)
    finally:
        browser.close()
        pw.stop()


def test_rpg_controller_defers_until_settings_arrive_then_installs_i_t_slash_bindings():
    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True, executable_path='/usr/bin/chromium', args=['--no-sandbox'])
    page = browser.new_page(viewport={'width': 1000, 'height': 700})
    try:
        page.set_content('''<!doctype html><html><body><div id="rpg-runtime"><canvas id="ifplayer-rpg-canvas"></canvas></div><div id="input-profile-panels"></div></body></html>''')
        page.add_script_tag(content='''
          window.ifGetElementById=id=>document.getElementById(id);
          window.ifQuerySelectorAll=s=>document.querySelectorAll(s);
          window.uiString=(k,f)=>f;
          window.CIFPlayerRPG={OpenChat({mode}){(window.__modes ||= []).push(mode);},GameplayOverlayOpen(){return false;}};
        ''')
        page.add_script_tag(path=str(INPUT_JS))
        # No ifplayerSettings yet: startup must defer, not throw.
        assert page.evaluate("CIFPlayerInput.InstallRPGController(document.getElementById('rpg-runtime'),'walk')") is False
        page.evaluate('''() => { window.ifplayerSettings={input:{default_map_mode:'orbit',default_rpg_mode:'walk',modes:{orbit:{},walk:{}}}};
          for(const [mode,defs] of Object.entries(CIFPlayerInput.definitions())) for(const def of defs){
            ifplayerSettings.input.modes[mode][def.id]={key:'',mouse:'none'};
          }
          Object.assign(ifplayerSettings.input.modes.walk,{chat:{key:'KeyT',mouse:'none'},command:{key:'Slash',mouse:'none'},if_command:{key:'KeyI',mouse:'none'}});
          CIFPlayerInput.load();
          CIFPlayerInput.InstallRPGController(document.getElementById('rpg-runtime'),'walk');
        }''')
        page.keyboard.press('t'); page.keyboard.press('/'); page.keyboard.press('i');
        page.wait_for_timeout(80)
        assert page.evaluate('window.__modes') == ['chat','command','if']
    finally:
        browser.close(); pw.stop()
