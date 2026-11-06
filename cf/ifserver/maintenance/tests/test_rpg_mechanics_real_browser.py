from __future__ import annotations

from pathlib import Path
from playwright.sync_api import sync_playwright

IFPLAYER = Path(__file__).resolve().parents[3]
RPG_JS = IFPLAYER / 'Runtime' / 'Engine' / 'Player' / 'CIFPlayerRPG.js'
INVENTORY_JS = IFPLAYER / 'Runtime' / 'Engine' / 'Player' / 'CIPlayerInventory.js'
INTERACTION_JS = IFPLAYER / 'Runtime' / 'Engine' / 'Player' / 'CIPlayerInteraction.js'
MOVEMENT_JS = IFPLAYER / 'Runtime' / 'Engine' / 'Player' / 'CIPlayerMovement.js'
CAMERA_RIG_JS = IFPLAYER / 'Runtime' / 'Engine' / 'Player' / 'CIPlayerCameraRig.js'
COMBAT_JS = IFPLAYER / 'Runtime' / 'Engine' / 'Player' / 'CIPlayerCombatController.js'

HTML = '''<!doctype html><html><body>
<div id="rpg-runtime" style="position:relative;width:800px;height:600px"></div>
<div id="rpg-browser"></div><div id="rpg-status"></div><div id="bottom-explorer-status"></div>
</body></html>'''

BOOTSTRAP = r'''
window.ifGetElementById=id=>document.getElementById(id);
window.ifQuerySelector=s=>document.querySelector(s);
window.ifQuerySelectorAll=s=>document.querySelectorAll(s);
window.uiString=(k,f)=>f;
window.__status=[];
window.__worldCalls=[];
window.__spellCalls=[];
window.CIFPlayerInput={ClearRPGHeldInput(){},ExitRPGPointerLock(){}};
window.CINTERFORGE_RPG_BABYLON={};
window.CINTERFORGE_RPG_INPUT_STATE={actionSerials:{},cycleHotbarDelta:0};
window.__observers=[];
window.__scene={
  activeCamera:{getForwardRay:()=>({})},
  onBeforeRenderObservable:{add(fn){window.__observers.push(fn);return fn;},remove(fn){window.__observers=window.__observers.filter(x=>x!==fn);}},
  pickWithRay(ray,predicate){ const m=window.__targetMesh; return m&&predicate(m)?{hit:true,pickedMesh:m,distance:2}:null; }
};
window.__tick=()=>window.__observers.slice().forEach(fn=>fn());
window.__targetMesh={name:'Test Door',isPickable:true,isVisible:true,visibility:1,metadata:{regressionDoor:true,regressionLabel:'Door'}};
window.__world={
  UseTarget(){window.__worldCalls.push('use');return true;},
  ToggleDoor(){window.__worldCalls.push('door');return true;},
  AttackTarget(){window.__worldCalls.push('attack');return true;},
  SpawnDroppedItem(item){window.__worldCalls.push('drop:'+String(item?.kind||item?.name||''));return true;},
  PlaceItem(item){window.__worldCalls.push('place:'+String(item?.kind||item?.name||''));return true;},
  ThrowItem(item){window.__worldCalls.push('throw:'+String(item?.kind||item?.name||''));return true;}
};
'''


def _page():
    pw=sync_playwright().start()
    browser=pw.chromium.launch(headless=True,executable_path='/usr/bin/chromium',args=['--no-sandbox'])
    page=browser.new_page(viewport={'width':1000,'height':800})
    page.set_content(HTML)
    page.add_script_tag(content=BOOTSTRAP)
    page.add_script_tag(path=str(RPG_JS))
    page.add_script_tag(path=str(COMBAT_JS))
    page.add_script_tag(path=str(INVENTORY_JS))
    page.add_script_tag(path=str(INTERACTION_JS))
    page.add_script_tag(path=str(CAMERA_RIG_JS))
    page.add_script_tag(path=str(MOVEMENT_JS))
    page.evaluate('''() => {
      CIFPlayerRPG.SetStatus=(text)=>{window.__status.push(String(text));const el=document.getElementById('rpg-status');if(el)el.textContent=String(text);};
      CIFPlayerRPG.manager={activeScene:window.__scene,scenes:[window.__scene]};
      CIFPlayerRPG.mode='build';
      CIPlayerInventory.Install({scene:window.__scene,world:window.__world});
      CIPlayerInteraction.Install({scene:window.__scene,world:window.__world});
    }''')
    return pw,browser,page


def _serial(page, action: str, delta: int = 1):
    page.evaluate('''([action,delta])=>{
      const s=CINTERFORGE_RPG_INPUT_STATE.actionSerials||(CINTERFORGE_RPG_INPUT_STATE.actionSerials={});
      s[action]=(Number(s[action])||0)+delta;
      if(action==='cycle_hotbar') CINTERFORGE_RPG_INPUT_STATE.cycleHotbarDelta=delta;
      window.__tick();
    }''',[action,delta])


def test_inventory_hotbar_drop_offhand_and_spell_builder_consumers():
    pw,browser,page=_page()
    try:
        page.evaluate('''() => {
          CIPlayerInventory.current.inventorySlots[0]={kind:'Torch',name:'Torch'};
          CIPlayerInventory.current.offhand={kind:'Apple',name:'Apple'};
          CIFPlayerRPG.ToggleSpellBuilder=()=>{window.__spellCalls.push('toggle');return true;};
          CIPlayerInventory.Render();
        }''')
        _serial(page,'inventory')
        assert page.locator('#rpg-inventory-panel').count()==1
        _serial(page,'inventory')
        assert page.locator('#rpg-inventory-panel').count()==0

        _serial(page,'offhand')
        assert page.evaluate("CIPlayerInventory.current.offhand.kind")=='Torch'
        assert page.evaluate("CIPlayerInventory.current.inventorySlots[0].kind")=='Apple'

        _serial(page,'drop')
        assert 'drop:Apple' in page.evaluate('window.__worldCalls')
        assert page.evaluate('CIPlayerInventory.current.inventorySlots[0]') is None

        assert page.evaluate("CIPlayerInventory.HotbarMode()")=='inventory'
        _serial(page,'cycle_hotbar_mode')
        assert page.evaluate("CIPlayerInventory.HotbarMode()")=='combat'
        assert page.evaluate("CIPlayerInventory.SelectedItem().type")=='weapon'

        _serial(page,'hotbar_2')
        assert page.evaluate("CIPlayerInventory.current.selected")==1
        _serial(page,'cycle_hotbar',1)
        assert page.evaluate("CIPlayerInventory.current.selected")==2

        _serial(page,'toggle_spell_builder')
        assert page.evaluate('window.__spellCalls')==['toggle']
    finally:
        browser.close();pw.stop()


def test_use_interact_secondary_and_trackpad_pick_share_world_interaction():
    pw,browser,page=_page()
    try:
        # inventory must not turn an interaction into item placement for this test
        page.evaluate("CIPlayerInventory.current.inventorySlots=Array(10).fill(null);CIPlayerInventory.Render();")
        _serial(page,'use')
        _serial(page,'interact')
        _serial(page,'secondary_action')
        calls=page.evaluate('window.__worldCalls')
        assert calls.count('use')==3

        # V and middle-click both publish 'pick'; the interaction consumer resolves
        # the same center-screen target and reports it through the same path.
        _serial(page,'pick')
        assert any('Target Door' in s for s in page.evaluate('window.__status'))

        page.evaluate("CIPlayerInventory.SetMode('combat',{notify:false});")
        page.evaluate('''() => {
          window.__combat={name:'Training Enemy',health:{health:20,maxHealth:20}};
          window.__targetMesh={name:'Enemy Mesh',isPickable:true,isVisible:true,visibility:1,health:window.__combat.health};
          CIFPlayerRPG.SetCombatTarget=(record)=>{window.__pickedCombat=record;};
        }''')
        _serial(page,'pick')
        assert page.evaluate("window.__pickedCombat && window.__pickedCombat.name")=='Enemy Mesh'
    finally:
        browser.close();pw.stop()


def test_skill_tree_is_local_overlay_and_combat_actions_use_one_target():
    pw,browser,page=_page()
    try:
        page.evaluate('''() => {
          CIFPlayerRPG.combatRuntime={
            SKILLS:{dash:{id:'dash',name:'Dash',description:'Move quickly',cooldown:500,range:10}},
            SPELLS:{
              quickSwing:{range:35,effects:[{apply:(health)=>{health.health-=3;}}]},
              heavySwing:{range:35,effects:[{apply:(health)=>{health.health-=7;}}]},
              fireball:{cast:(source,target)=>{target.health-=8;}}
            },
            Effect:function(type,value){this.type=type;this.value=value;},
            Spell:function(name,effects,animation,vfx,range){this.cast=(source,target)=>{target.health-=Number(effects?.[0]?.value)||1;};}
          };
          CIFPlayerRPG.EnsureCombatRuntime=async()=>CIFPlayerRPG.combatRuntime;
          window.__player={health:{health:100,maxHealth:100,isAlive:true},target:{name:'Training Enemy',position:{x:0,y:0,z:2},health:{health:50,maxHealth:50,isAlive:true}}};
          CIFPlayerRPG.OpenRPGPlayer=()=>window.__player;
          CIPlayerInventory.SetMode('combat',{notify:false});
          CIPlayerInventory.Select(0);
        }''')

        assert page.evaluate('CIFPlayerRPG.ToggleSkillTree()') is True
        assert page.locator('#rpg-skill-tree').count()==1
        assert 'Dash' in page.locator('#rpg-skill-tree').inner_text()
        page.evaluate('CIFPlayerRPG.ToggleSkillTree()')
        assert page.locator('#rpg-skill-tree').count()==0

        assert page.evaluate('CIFPlayerRPG.AttackSword()') is not None
        page.wait_for_timeout(220)
        assert page.evaluate('window.__player.target.health.health')==47
        page.evaluate('CIFPlayerRPG.ComboCombatAction()');page.wait_for_timeout(220)
        assert page.evaluate('window.__player.target.health.health')==44
        page.evaluate('CIFPlayerRPG.HeavyCombatAction()');page.wait_for_timeout(220)
        assert page.evaluate('window.__player.target.health.health')==37

        # Slot 2 is the built-in Fireball. The same selected-item/target path casts it.
        page.evaluate('CIPlayerInventory.Select(1);CIFPlayerRPG.PrimaryCombatAction()')
        page.wait_for_timeout(10)
        assert page.evaluate('window.__player.target.health.health')==29
    finally:
        browser.close();pw.stop()


def test_movement_consumer_sneak_descent_roll_combo_and_heavy():
    pw,browser,page=_page()
    try:
        script = r'''() => {
          class V3 {
            constructor(x=0,y=0,z=0){this.x=x;this.y=y;this.z=z;}
            static Zero(){return new V3(0,0,0);}
            add(v){return new V3(this.x+v.x,this.y+v.y,this.z+v.z);}
            subtract(v){return new V3(this.x-v.x,this.y-v.y,this.z-v.z);}
            scale(n){return new V3(this.x*n,this.y*n,this.z*n);}
            scaleInPlace(n){this.x*=n;this.y*=n;this.z*=n;return this;}
            lengthSquared(){return this.x*this.x+this.y*this.y+this.z*this.z;}
            normalize(){const l=Math.sqrt(this.lengthSquared())||1;this.x/=l;this.y/=l;this.z/=l;return this;}
          }
          window.CINTERFORGE_RPG_BABYLON={Vector3:V3,Quaternion:{RotationYawPitchRoll:()=>({multiply:()=>({})})}};
          const calls=[];
          const animNode=name=>({isPlaying:false,from:0,to:200,start(){calls.push(name);this.isPlaying=true;},stop(){this.isPlaying=false;},play(){calls.push(name+':idle');}});
          const anim={BreathingIdle:animNode('idle'),Running:animNode('run'),Roll:animNode('roll'),Attack:animNode('attack'),Combo:animNode('combo'),SelfCast:animNode('cast'),Jump:animNode('jump')};
          const body={v:new V3(),getLinearVelocity(){return this.v;},setLinearVelocity(v){this.v=v;},setGravityFactor(){}};
          const camera={position:new V3(0,0,0),getFrontPosition(){return new V3(0,0,1);},getScene(){return window.__scene;},setTarget(){},setPosition(v){this.position=v;},getViewMatrix(){}};
          const context={character:null,sourceCamera:camera,firstPersonCamera:camera,hero:null,anim,engine:{getDeltaTime:()=>16.667},dummyAggregate:{body,transformNode:{position:new V3(0,0,0)}}};
          window.CINTERFORGE_RPG_REGRESSION_WORLD=null;
          window.CIPlayerInventory={HotbarMode:()=> 'combat',SelectedItem:()=>({type:'weapon'})};
          window.__combatCalls=[];
          window.CIFPlayerRPG.PrimaryCombatAction=()=>__combatCalls.push('primary');
          window.CIFPlayerRPG.ComboCombatAction=()=>__combatCalls.push('combo');
          window.CIFPlayerRPG.HeavyCombatAction=()=>__combatCalls.push('heavy');
          const base={forward:false,backward:false,left:false,right:false,jump:false,sprint:false,sneak:false,flying:false,roll:false,attack:false,comboAttack:false,heavyAttack:false,pointerLocked:false,lookYaw:0,lookPitch:0,jumpPressSerial:0,flightToggleSerial:0};
          const run=state=>{window.CINTERFORGE_RPG_INPUT_STATE={...base,...state};window.CINTERFORGE_RPG_PREVIOUS_INPUT_STATE={...base};body.v=new V3();context.airborne=false;context.groundStickApplied=false;CIPlayerMovement.Update(context);return {x:body.v.x,y:body.v.y,z:body.v.z};};
          const sneak=run({forward:true,sneak:true});
          const descend=run({flying:true,sneak:true});
          run({roll:true}); anim.Roll.isPlaying=false;
          run({attack:true}); anim.Attack.isPlaying=false;
          run({comboAttack:true}); anim.Combo.isPlaying=false;
          run({heavyAttack:true});
          return {sneak,descend,calls,combatCalls:window.__combatCalls.slice()};
        }'''
        result=page.evaluate(script)
        assert 23.5 < result['sneak']['z'] < 24.5
        assert result['descend']['y'] < -50
        assert 'roll' in result['calls']
        assert result['combatCalls']==['primary','combo','heavy']
        assert 'combo' in result['calls'] and result['calls'].count('attack')>=2
    finally:
        browser.close();pw.stop()
