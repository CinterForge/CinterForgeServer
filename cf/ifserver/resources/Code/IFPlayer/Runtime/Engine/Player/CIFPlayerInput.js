/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIFPlayerInput
 *
 * Purpose: implements one focused browser-side IFPlayer presentation/runtime concern.
 * Ownership boundary: IFPlayer presentation coordinates UI and runtime services; the
 * Open World Builder remains a supplied RPG/gameplay subsystem and CIFPlayerInput
 * remains the sole owner of physical browser input.
 *
 * Maintenance rule: preserve current behavior while refactoring. Prefer descriptive
 * CIFPlayer/CIPlayer class names, explicit ownership, and compatibility shims over
 * broad globals or duplicated application state.
 */

//========= Copyright 2025+, CinterForge, Inc. All rights reserved. ============
//
// CIFPlayerInput
// ---------------------------------------------------------------------------
// IFPlayer-owned physical-input/action layer. IFPlayer is the sole RPG input
// owner: browser events update one physical state, and OpenRPGTools consumes the
// derived state without installing its own keyboard gameplay listeners.
//=============================================================================
class CIFPlayerInput {
    static storageKey = 'cinterforge.if.input.v13';
    static initialized = false;
    static settings = null;
    static mapMode = 'orbit';
    static rpgMode = 'walk';
    static mapController = null;
    static rpgController = null;
    // A restored Test-world flight state can arrive before InstallRPGController.
    // Keep it here until the new controller exists instead of dropping it.
    static pendingRPGFlying = null;
    // Camera perspective is gameplay state, not pointer-lock state. A restored
    // Test view may request first person before the RPG controller exists.
    static pendingRPGFirstPerson = null;
    // Saved Test view direction must survive the same pre-controller startup gap.
    // Store explicit gameplay look angles instead of relying on camera initialization,
    // which is rebuilt several times while the Test world finishes loading.
    static pendingRPGLook = null;
    // Minecraft Java 26.2 controller profile.  Values below are taken from the
    // deobfuscated 26.2 client classes (Options, LocalPlayer, Abilities).
    static minecraftProfile = Object.freeze({
        ticksPerSecond:20, sprintWindowTicks:7, flightToggleWindowTicks:7,
        walkingSpeed:0.1, flyingSpeed:0.05, flyingVerticalMultiplier:3.0
    });
    static captureCleanup = null;

    static text(key, fallback) {
        return typeof uiString === 'function' ? uiString(key, fallback) : fallback;
    }

    static definitions() {
        return {
            walk: [
                // Minecraft-shaped defaults. These are semantic IFPlayer actions;
                // the RPG adapter decides what they mean in Build/Combat/Play.
                {
                    id:'forward',
                    label:'Move Forward',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'backward',
                    label:'Move Backward',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'left',
                    label:'Strafe Left',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'right',
                    label:'Strafe Right',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'jump',
                    label:'Jump / Ascend',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'sprint',
                    label:'Sprint',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'use',
                    label:'Use / Place / Operate',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'sneak',
                    label:'Sneak / Descend',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'look_left',
                    label:'Look Left',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'look_right',
                    label:'Look Right',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'look_up',
                    label:'Look Up',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'look_down',
                    label:'Look Down',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'primary_action',
                    label:'Attack / Destroy',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'secondary_action',
                    label:'Secondary Action / Use / Place',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'pick',
                    label:'Pick Block / Target',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'hotbar_1',
                    label:'Hotbar 1',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'hotbar_2',
                    label:'Hotbar 2',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'hotbar_3',
                    label:'Hotbar 3',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'hotbar_4',
                    label:'Hotbar 4',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'hotbar_5',
                    label:'Hotbar 5',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'hotbar_6',
                    label:'Hotbar 6',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'hotbar_7',
                    label:'Hotbar 7',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'hotbar_8',
                    label:'Hotbar 8',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'hotbar_9',
                    label:'Hotbar 9',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'hotbar_0',
                    label:'Hotbar 0 / Slot 10',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'cycle_hotbar',
                    label:'Cycle Hotbar',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'cycle_hotbar_mode',
                    label:'Cycle Hotbar Mode',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'inventory',
                    label:'Inventory',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'time_back_hour',
                    label:'World Time \u22121 Hour',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'time_forward_hour',
                    label:'World Time +1 Hour',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'drop',
                    label:'Drop Item',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'offhand',
                    label:'Swap Main / Off Hand',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                // Existing RPG mechanics remain first-class alongside Minecraft controls.
                {
                    id:'roll',
                    label:'Roll / Dodge',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'slide',
                    label:'Slide',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'toggle_view',
                    label:'First / Third Person',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'toggle_runtime_ui',
                    label:'Hide / Show RPG UI',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'jump_to_inspected',
                    label:'Jump to Inspected Object',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'navmesh_debug',
                    label:'Navmesh Debug',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'reset_spawn',
                    label:'Reset to Spawn',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'jump_origin',
                    label:'Jump to World Origin',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'attack_combo',
                    label:'Attack / Combo',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'heavy_attack',
                    label:'Heavy Attack',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'toggle_spell_builder',
                    label:'Spell Builder',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'toggle_skill_tree',
                    label:'Skill Tree',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'interact',
                    label:'Interact / Use',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'place_structure',
                    label:'Construct / Remove Structure',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'chat',
                    label:'Chat',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'command',
                    label:'Command',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'if_command',
                    label:'IF Command',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'toggle_hud',
                    label:'Toggle HUD',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'toggle_builder_tools',
                    label:'Builder Tools',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'screenshot',
                    label:'Screenshot',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'debug',
                    label:'Debug Overlay',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'fullscreen',
                    label:'Fullscreen',
                    key:'',
                    mouse:'none',
                    rpg:''
                },
                {
                    id:'look',
                    label:'Look',
                    key:'',
                    mouse:'none',
                    rpg:''
                }
            ]
        };
    }

    static defaults() {
        const cfg=(typeof ifplayerSettings==='object' && ifplayerSettings?.input && typeof ifplayerSettings.input==='object') ? ifplayerSettings.input : {};
        const configuredModes=(cfg.modes && typeof cfg.modes==='object') ? cfg.modes : {};
        const modes={};
        for (const [mode,defs] of Object.entries(this.definitions())) {
            modes[mode]={};
            for (const def of defs) {
                const configured=configuredModes?.[mode]?.[def.id];
                if (!configured || typeof configured!=='object') {
                    throw new Error(`IFPlayer settings missing input.modes.${mode}.${def.id}`);
                }
                modes[mode][def.id]={
                    key:typeof configured.key==='string'?configured.key:'',
                    mouse:typeof configured.mouse==='string'?configured.mouse:'none'
                };
            }
        }
        return {
            map_mode:String(cfg.default_map_mode||'orbit'),
            rpg_mode:String(cfg.default_rpg_mode||'walk'),
            modes
        };
    }

    static load() {
        const defaults = this.defaults();
        let saved = null;
        try {
            saved = JSON.parse(localStorage.getItem(this.storageKey) || 'null');
         } catch (_) {
         }
        const result = typeof structuredClone === 'function' ? structuredClone(defaults) : JSON.parse(JSON.stringify(defaults));
        if (saved && typeof saved === 'object') {
            for (const mode of ['walk']) {
                const incoming=saved.modes && saved.modes[mode];
                if (!incoming || typeof incoming !== 'object') {
                    continue;
                }
                for (const def of this.definitions()[mode]) {
                    const binding=incoming[def.id];
                    if (!binding || typeof binding !== 'object') {
                        continue;
                    }
                    if (typeof binding.key === 'string') {
                        result.modes[mode][def.id].key=binding.key;
                    }
                    if (typeof binding.mouse === 'string') {
                        result.modes[mode][def.id].mouse=binding.mouse;
                    }
                }
            }
        }
        this.settings=result;
        this.mapMode=result.map_mode;
        this.rpgMode=result.rpg_mode;
        return result;
    }

    static save() {
        if (!this.settings) {
            return;
        }
        this.settings.map_mode=this.mapMode;
        this.settings.rpg_mode=this.rpgMode;
        try {
            localStorage.setItem(this.storageKey, JSON.stringify(this.settings));
         } catch (_) {
         }
    }

    static binding(mode, action) {
        // RPG can become visible before the async presentation settings request
        // completes. Never synthesize bindings or throw during that window: the
        // controller is installed once authoritative settings arrive.
        if (!this.settings) {
            if (typeof ifplayerSettings !== 'object' || !ifplayerSettings?.input?.modes)
                return {key:'',mouse:'none'};
            this.load();
        }
        return this.settings?.modes?.[mode]?.[action] || {key:'',mouse:'none'};
    }

    static codeFromEvent(event) {
        if (!event) {
            return '';
        }
        // Gameplay bindings are physical-key bindings.  event.code is therefore
        // authoritative (KeyW, Space, ControlLeft, ArrowLeft, ...).  This also
        // avoids Safari's Space/event.key text/default-behaviour path and keeps
        // chords independent of keyboard layout.  event.key is fallback only.
        const code=String(event.code||'');
        if (code) {
            return code;
        }
        const key=String(event.key||'');
        if (/^[a-z]$/i.test(key)) {
            return `Key${key.toUpperCase()}`;
        }
        if (/^[0-9]$/.test(key)) {
            return `Digit${key}`;
        }
        if (key===' ' || key==='Spacebar' || key==='Space') {
            return 'Space';
        }
        if (key==='Shift') {
            return event.location===2 ? 'ShiftRight' : 'ShiftLeft';
        }
        if (key==='Control') {
            return event.location===2 ? 'ControlRight' : 'ControlLeft';
        }
        if (key==='Alt') {
            return event.location===2 ? 'AltRight' : 'AltLeft';
        }
        if (key==='Meta') {
            return event.location===2 ? 'MetaRight' : 'MetaLeft';
        }
        if (['ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Home','End','PageUp','PageDown','Escape','Tab','Enter','Backspace','Delete'].includes(key)) {
            return key;
        }
        if (/^F(?:[1-9]|1[0-2])$/.test(key)) {
            return key;
        }
        return '';
    }

    static actionForCode(mode, code) {
        if (!code) {
            return '';
        }
        for (const def of this.definitions()[mode] || []) {
            if (this.binding(mode, def.id).key === code) {
                return def.id;
            }
        }
        return '';
    }

    static actionForMouse(mode, token) {
        for (const def of this.definitions()[mode] || []) {
            if (this.binding(mode, def.id).mouse === token) {
                return def.id;
            }
        }
        return '';
    }

    static mouseToken(event, drag=false) {
        const base = event.button === 0 ? 'left' : event.button === 1 ? 'middle' : event.button === 2 ? 'right' : 'none';
        return drag && base !== 'none' ? `drag-${base}` : base;
    }

    static prettyKey(code) {
        if (!code) {
            return this.text('input_unbound','Unbound');
        }
        return String(code).replace(/^Key/,'').replace(/^Digit/,'').replace('Arrow','').replace('Left',' Left').replace('Right',' Right').trim();
    }

    static prettyMouse(token) {
        const labels={
            none:this.text('input_mouse_none','None'),
            left:this.text('input_mouse_left','Left Click'), middle:this.text('input_mouse_middle','Middle Click'), right:this.text('input_mouse_right','Right Click'),
            'drag-left':this.text('input_mouse_drag_left','Left Drag'), 'drag-middle':this.text('input_mouse_drag_middle','Middle Drag'), 'drag-right':this.text('input_mouse_drag_right','Right Drag'),
            wheel:this.text('input_mouse_wheel','Wheel'), move:this.text('input_mouse_move','Mouse Move')
        };
        return labels[token] || token;
    }

    static Initialize() {
        if (this.initialized) {
            return true;
        }
        if (typeof ifplayerSettings !== 'object' || !ifplayerSettings?.input?.modes) {
            return false;
        }
        this.load();
        this.initialized=true;
        this.RefreshLabels();
        ifQuerySelectorAll('[data-input-view-mode]').forEach(button => {
            button.addEventListener('click',()=>this.SetViewMode(button.dataset.inputView, button.dataset.inputViewMode));
        });
        ifGetElementById('input-reset-all')?.addEventListener('click',()=>this.ResetAll());
        this.Render();
        this.SyncModeButtons();
        return true;
    }

    static RefreshLabels() {
        const tab=ifGetElementById('input-tab');
         if (tab) {
             tab.textContent=this.text('input_tab','Input \u00b7 F6');
         }
        const title=ifGetElementById('input-title');
         if (title) {
             title.textContent=this.text('input_title','Input');
         }
        const subtitle=ifGetElementById('input-subtitle');
            if (subtitle) {
                subtitle.textContent=this.text('input_subtitle','Configure IFPlayer keyboard and mouse actions. Changes are saved locally.');
            }
        const resetAll=ifGetElementById('input-reset-all');
            if (resetAll) {
                resetAll.textContent=this.text('input_reset_all','Reset All');
            }
        ifQuerySelectorAll('.input-mode-label').forEach(el=>el.textContent=this.text('input_navigation','Navigation'));
        ifQuerySelectorAll('[data-input-view-mode]').forEach(button=>button.textContent=this.text(`input_mode_${button.dataset.inputViewMode}`,button.dataset.inputViewMode));
    }

    static SyncModeButtons() {
        ifQuerySelectorAll('[data-input-view-mode]').forEach(button => {
            const view=button.dataset.inputView;
            const active=view==='rpg' ? this.rpgMode : this.mapMode;
            button.classList.toggle('active', button.dataset.inputViewMode===active);
        });
    }

    static async SetViewMode(view, mode) {
        if (view === 'map') {
            if (!['orbit', 'fly'].includes(mode)) {
                return;
            }
        } else if (mode !== 'walk') {
            return;
        }
        if (view==='rpg') {
            this.rpgMode=mode;
        }
         else this.mapMode=mode;
        this.save();
        this.SyncModeButtons();
        if (view==='map' && typeof CIFMapRuntime !== 'undefined' && CIFMapRuntime.ApplyInputMode) {
            // Map Fly must use the same fully-resolved authored Physics settings as
            // Test.  Wait for WorldData physics before installing the controller;
            // otherwise the first Fly frames run on the hard defaults and can remain
            // there for the lifetime of that controller.
            if (mode === 'fly' && typeof CIFPlayerRPG !== 'undefined' && CIFPlayerRPG.LoadPhysicsSettings) {
                await CIFPlayerRPG.LoadPhysicsSettings(true);
            }
            // SetViewMode has already updated mapMode above.  ApplyInputMode normally
            // treats an identical mapMode as an already-installed controller and returns.
            // A user-requested mode change must replace the controller even though the
            // persisted setting now contains the requested value.
            CIFMapRuntime.ApplyInputMode(mode, { force: true });
        }
        if (view==='rpg' && typeof CIFPlayerRPG !== 'undefined' && CIFPlayerRPG.ApplyInputMode) {
            CIFPlayerRPG.ApplyInputMode(mode);
        }
        this.Render();
    }

    static ActivateInputStage() {
        this.Render();
        const first=ifQuerySelector('#input-browser .input-binding-key');
        first?.focus({preventScroll:true});
    }

    static Render() {
        const host=ifGetElementById('input-profile-panels');
        if (!host || !this.settings) {
            return;
        }
        host.replaceChildren();
        for (const mode of ['walk']) {
            const section=document.createElement('section');
                section.className='input-profile';
                section.dataset.inputProfile=mode;
            const head=document.createElement('header');
             head.className='input-profile-head';
            const h=document.createElement('strong');
                h.textContent=this.text(`input_mode_${mode}`, mode[0].toUpperCase()+mode.slice(1));
            const desc=document.createElement('span');
                desc.textContent=this.text(`input_mode_${mode}_desc`,'Minecraft Survival-style walking + RPG actions');
            const reset=document.createElement('button');
                reset.type='button';
                reset.className='input-reset-mode';
                reset.textContent=this.text('input_reset_mode','Reset');
                reset.addEventListener('click',()=>this.ResetMode(mode));
            head.append(h,desc,reset);
             section.appendChild(head);
            const table=document.createElement('table');
             table.className='input-binding-table';
            const thead=document.createElement('thead');
                thead.innerHTML=`<tr><th>${this.text('input_action','Action')}</th><th>${this.text('input_keyboard','Keyboard')}</th><th>${this.text('input_mouse','Mouse')}</th></tr>`;
                table.appendChild(thead);
            const body=document.createElement('tbody');
            for (const def of this.definitions()[mode]) {
                const binding=this.binding(mode,def.id), tr=document.createElement('tr');
                const action=document.createElement('td');
                    action.textContent=this.text(`input_action_${def.id}`,def.label);
                const keyTd=document.createElement('td'), keyBtn=document.createElement('button');
                    keyBtn.type='button';
                    keyBtn.className='input-binding-key';
                    keyBtn.textContent=this.prettyKey(binding.key);
                    keyBtn.addEventListener('click',()=>this.CaptureKey(mode,def.id,keyBtn));
                    keyTd.appendChild(keyBtn);
                const mouseTd=document.createElement('td'), select=document.createElement('select');
                    select.className='input-binding-mouse';
                ['none','left','middle','right','drag-left','drag-middle','drag-right','wheel','move'].forEach(token=>{const option=document.createElement('option');
                    option.value=token;
                    option.textContent=this.prettyMouse(token);
                    option.selected=binding.mouse===token;
                    select.appendChild(option);
                    });
                select.addEventListener('change',()=>{binding.mouse=select.value;
                    this.save();
                    this.ReapplyControllers();
                    });
                    mouseTd.appendChild(select);
                tr.append(action,keyTd,mouseTd);
                 body.appendChild(tr);
            }
            table.appendChild(body);
             section.appendChild(table);
             host.appendChild(section);
        }
    }

    static CaptureKey(mode, action, button) {
        this.captureCleanup?.();
        const prior=button.textContent;
            button.textContent=this.text('input_press_key','Press a key\u2026');
            button.classList.add('capturing');
        const handler=event=>{
            event.preventDefault();
             event.stopImmediatePropagation();
            if (event.key==='Escape') {
                this.binding(mode,action).key='';
            }
                else this.binding(mode,action).key=this.codeFromEvent(event);
            cleanup();
             this.save();
             this.Render();
             this.ReapplyControllers();
        };
        const cleanup=()=>{window.removeEventListener('keydown',handler,true);
            button.classList.remove('capturing');
            if (button.isConnected) {
                button.textContent=prior;
            }
            this.captureCleanup=null;
            };
        this.captureCleanup=cleanup;
         window.addEventListener('keydown',handler,true);
    }

    static ResetMode(mode) {
        const fresh=this.defaults().modes[mode];
            this.settings.modes[mode]=fresh;
            this.save();
            this.Render();
            this.ReapplyControllers();
    }

    static ResetAll() {
        this.settings=this.defaults();
            this.mapMode=this.settings.map_mode;
            this.rpgMode=this.settings.rpg_mode;
            this.save();
            this.Render();
            this.SyncModeButtons();
            this.ReapplyControllers();
    }

    static ReapplyControllers() {
        if (typeof CIFMapRuntime !== 'undefined' && CIFMapRuntime.ApplyInputMode && typeof stageMode !== 'undefined' && stageMode==='map') CIFMapRuntime.ApplyInputMode(this.mapMode,{force:true});
        if (typeof CIFPlayerRPG !== 'undefined' && CIFPlayerRPG.ApplyInputMode && typeof stageMode !== 'undefined' && stageMode==='rpg') CIFPlayerRPG.ApplyInputMode(this.rpgMode,{force:true});
    }

    // ---------------- Map controller ---------------------------------------
    static InstallMapCheckerSelection(canvas, listeners) {
        if (!canvas || typeof CIFMapRuntime === 'undefined') {
            return;
        }
        const state={down:false,pointerId:null,x:0,y:0,moved:false};
        const add=(el,type,fn,opts)=>{el.addEventListener(type,fn,opts);
            listeners.push(()=>el.removeEventListener(type,fn,opts));
            };
        const clear=()=>CIFMapRuntime.clearSpatialMapTargetHover?.();
        const hover=e=>{
            if (typeof stageMode!=='undefined'&&stageMode!=='map') {
                return null;
            }
            return CIFMapRuntime.previewSpatialMapTargetAtClientPoint?.(e.clientX,e.clientY)||null;
        };
        add(canvas,'pointerdown',e=>{
            if (e.button!==0) {
                return;
            }
            state.down=true;
            state.pointerId=e.pointerId;
            state.x=e.clientX;
            state.y=e.clientY;
            state.moved=false;
        },true);
        add(canvas,'pointermove',e=>{
            if (state.down&&state.pointerId===e.pointerId){
                if (Math.hypot(e.clientX-state.x,e.clientY-state.y)>5) {
                    state.moved=true;
                }
                if (state.moved){clear();
                return;
                }
            }
            if (e.buttons===0) {
                hover(e);
            }
        },true);
        add(canvas,'pointerup',e=>{
            if (e.button!==0||!state.down||state.pointerId!==e.pointerId) {
                return;
            }
            const click=!state.moved&&Math.hypot(e.clientX-state.x,e.clientY-state.y)<=5;
            state.down=false;
            state.pointerId=null;
            if (click){
                /* Hover is checker-cell based and can legitimately resolve no room when
                   authored floor offsets/scales move presentation geometry away from the
                   canonical lattice.  A click must first select the Babylon room mesh
                   actually under the pointer;
                    that routine falls back to checker cells
                   only when the user clicked empty floor. */
                const selected=!!CIFMapRuntime.pickSpatialRoomAtClientPoint?.(e.clientX,e.clientY,{additive:!!e.shiftKey});
                const target=hover(e);
                console.info('[if-map-select]',{
                    roomId:String(target?.roomId||''),
                    additive:!!e.shiftKey,
                    selected,
                    cell:target?[target.targetX,target.targetY,target.targetZ]:null
                });
            }
            hover(e);
        },true);
        add(canvas,'pointercancel',()=>{state.down=false;state.pointerId=null;clear();},true);
        add(canvas,'pointerleave',clear,true);
    }

    static InstallMapController(scene, sourceCamera, canvas, mode) {
        this.RemoveMapController();
        if (!scene || !sourceCamera || !canvas || !window.BABYLON) {
            return sourceCamera;
        }
        // Map Orbit is a presentation camera, not an RPG/input profile. Keep the
        // Babylon ArcRotateCamera and its native controls intact instead of
        // manufacturing an `orbit` binding table in CIFPlayerInput.
        if (mode === 'orbit') {
            scene.activeCamera=sourceCamera;
            try {
                sourceCamera.attachControl?.(canvas, true);
             } catch (_) {
             }
            const listeners=[];
            this.InstallMapCheckerSelection(canvas,listeners);
            // Build normally uses the borrowed ArcRotate/orbit camera.  The walk
            // controller below already owns Shift voxel editing, but the borrowed
            // orbit branch previously returned before installing those handlers.
            // Own the same physical edit keys here so Build editing is independent
            // of the Lobby bubble listener (which embedded CinterForge may not see).
            const orbitBuildKeyDown=e=>{
                if (typeof stageMode!=='undefined'&&stageMode!=='map') {
                    return;
                }
                const t=e.target,tag=String(t?.tagName||'').toLowerCase();
                    if (t&&(t.isContentEditable||tag==='input'||tag==='textarea'||tag==='select')) {
                        return;
                    }
                const code=this.codeFromEvent(e);
                if (code === 'KeyG') {
                    // G is owned by the active Map input controller so it works in
                    // Orbit even when the Lobby never receives the captured key.
                    e.preventDefault();
                    e.stopPropagation();
                    window.CIFMapShell?.toggleMapCheckerboards?.();
                    return;
                }
                if (code === 'KeyB') {
                    // B belongs to the active Map controller just like G/F.
                    // Captured Map input (especially pointer lock) must not depend
                    // on the outer Lobby bubble listener to open the block palette.
                    e.preventDefault();
                    e.stopPropagation();
                    window.CIPlayerInventory?.ToggleBlockPicker?.();
                    return;
                }
                if (code === 'KeyF') {
                    // F is the Map navigation toggle.  Handle it in the controller
                    // that actually owns Map keyboard input rather than relying on a
                    // separate camera listener that may not be installed yet.
                    e.preventDefault();
                    e.stopPropagation();
                    void this.SetViewMode('map', 'fly');
                    return;
                }
                if (code==='ShiftLeft'||code==='ShiftRight') {
                    console.info('[shift-trace:ifplayer]',{
                        branch:'orbit',
                        type:e.type,
                        key:e.key,
                        code,
                        location:e.location,
                        shiftKey:e.shiftKey,
                        repeat:e.repeat,
                        defaultPrevented:e.defaultPrevented,
                        stageMode:typeof stageMode==='undefined'?null:stageMode,
                        target:e.target&&(e.target.id||e.target.tagName||e.target.className||'')
                    });
                }
                if (code==='ShiftLeft'){e.preventDefault();
                    e.stopPropagation();
                    const result=window.CIFMapTerrain?.EditAtHover?.(true,window.CIPlayerInventory?.SelectedBuildItem?.());
                    console.info('[shift-trace:edit]',{
                        branch:'orbit',
                        action:'place',
                        result:result===true,
                        hasHover:!!window.CIFMapTerrain?.hoverHit,
                        hasItem:!!window.CIPlayerInventory?.SelectedBuildItem?.()
                    });
                    }
                else if (code==='ShiftRight'){e.preventDefault();
                    e.stopPropagation();
                    const result=window.CIFMapTerrain?.EditAtHover?.(false,null);
                    console.info('[shift-trace:edit]',{
                        branch:'orbit',
                        action:'remove',
                        result:result===true,
                        hasHover:!!window.CIFMapTerrain?.hoverHit
                    });
                    }
            };
            window.addEventListener('keydown',orbitBuildKeyDown,true);
            listeners.push(()=>window.removeEventListener('keydown',orbitBuildKeyDown,true));
            this.mapController={
                camera:sourceCamera,
                scene,
                observer:null,
                listeners,
                held:new Set(),
                sourceCamera,
                borrowed:true
            };
            this.mapMode='orbit';
            canvas.focus({preventScroll:true});
            return sourceCamera;
        }
        try {
            sourceCamera.detachControl?.(canvas);
         } catch (_) {
         }
        const BABYLON=window.BABYLON;
        const camera=new BABYLON.UniversalCamera(`if-input-${mode}-camera`, sourceCamera.position?.clone?.() || BABYLON.Vector3.Zero(), scene);
        let target=null;
        try {
            target=sourceCamera.getTarget?.();
         } catch (_) {
         }
        if (!target) { try { target=camera.position.add(sourceCamera.getForwardRay(1).direction);
         } catch (_) {
             }
         }
        if (target) {
            camera.setTarget(target);
        }
        camera.minZ=.05;
         scene.activeCamera=camera;
        const held = new Set();
        const listeners = [];
        const state = {
            drag: false,
            lastX: 0,
            lastY: 0,
            sprintTriggerTicks: 0,
            sprintTriggerAction: '',
            sprinting: false,
            sprintAction: '',
            jumpTriggerTicks: 0,
            falling: false,
            verticalVelocity: 0,
            lastTickTime: performance.now()
        };
        this.InstallMapCheckerSelection(canvas,listeners);
        const add=(el,type,fn,opts)=>{el.addEventListener(type,fn,opts);
            listeners.push(()=>el.removeEventListener(type,fn,opts));
            };
        const keyDown=e=>{
            if (typeof stageMode!=='undefined'&&stageMode!=='map') {
                return;
            }
            const t=e.target,tag=String(t?.tagName||'').toLowerCase();
                if (t&&(t.isContentEditable||tag==='input'||tag==='textarea'||tag==='select')) {
                    return;
                }
            const code=this.codeFromEvent(e);
            if (code === 'KeyG') {
                // Fly/pointer-lock input is captured here; do not depend on the
                // outer Lobby listener for the Map grid visibility shortcut.
                e.preventDefault();
                e.stopPropagation();
                window.CIFMapShell?.toggleMapCheckerboards?.();
                return;
            }
            if (code === 'KeyB') {
                // Fly/pointer-lock input is captured here; open the same creative
                // block picker as the Map Blocks button without relying on Lobby.
                e.preventDefault();
                e.stopPropagation();
                window.CIPlayerInventory?.ToggleBlockPicker?.();
                return;
            }
            if (code === 'KeyF') {
                e.preventDefault();
                e.stopPropagation();
                void this.SetViewMode('map', mode === 'fly' ? 'orbit' : 'fly');
                return;
            }
            if (mode === 'fly' && code === 'KeyR') {
                e.preventDefault();
                e.stopImmediatePropagation();
                CIFMapRuntime?.restoreMapEntryView?.();
                return;
            }
            if (code==='ShiftLeft'||code==='ShiftRight') {
                console.info('[shift-trace:ifplayer]',{
                    branch:'walk',
                    type:e.type,
                    key:e.key,
                    code,
                    location:e.location,
                    shiftKey:e.shiftKey,
                    repeat:e.repeat,
                    defaultPrevented:e.defaultPrevented,
                    stageMode:typeof stageMode==='undefined'?null:stageMode,
                    target:e.target&&(e.target.id||e.target.tagName||e.target.className||'')
                });
            }
            // CIFPlayerInput is the sole physical-input owner. Build voxel edits
            // therefore belong here, not in the Lobby's later bubble listener.
            // This also makes Shift editing independent of other map controller
            // bindings that may consume/stop the same key event first.
            if (code==='ShiftLeft'){
                e.preventDefault();
                e.stopPropagation();
                const result=window.CIFMapTerrain?.EditAtHover?.(true,window.CIPlayerInventory?.SelectedBuildItem?.());
                console.info('[shift-trace:edit]',{
                    branch:'walk',
                    action:'place',
                    result:result===true,
                    hasHover:!!window.CIFMapTerrain?.hoverHit,
                    hasItem:!!window.CIPlayerInventory?.SelectedBuildItem?.()
                });
                return;
            }
            if (code==='ShiftRight'){
                e.preventDefault();
                e.stopPropagation();
                const result=window.CIFMapTerrain?.EditAtHover?.(false,null);
                console.info('[shift-trace:edit]',{
                    branch:'walk',
                    action:'remove',
                    result:result===true,
                    hasHover:!!window.CIFMapTerrain?.hoverHit
                });
                return;
            }
            const arrowAction = mode === 'fly' ? ({
                ArrowLeft:'look_left', ArrowRight:'look_right',
                ArrowUp:'look_up', ArrowDown:'look_down'
            })[code] : '';
            const action = arrowAction || this.actionForCode('walk', code);
            if (!action) {
                return;
            }
            if (mode === 'fly' && ['forward', 'backward', 'left', 'right'].includes(action) && !e.repeat) {
                if (state.sprintTriggerTicks > 0 && state.sprintTriggerAction === action) {
                    state.sprinting = true;
                    state.sprintAction = action;
                    state.sprintTriggerTicks = 0;
                    state.sprintTriggerAction = '';
                } else {
                    state.sprintTriggerTicks = this.minecraftProfile.sprintWindowTicks;
                    state.sprintTriggerAction = action;
                }
            }
            if (mode === 'fly' && action === 'jump' && !e.repeat) {
                if (state.jumpTriggerTicks > 0) {
                    state.falling = !state.falling;
                    state.verticalVelocity = 0;
                    state.jumpTriggerTicks = 0;
                } else {
                    state.jumpTriggerTicks = this.minecraftProfile.flightToggleWindowTicks;
                }
            }
            held.add(action);
            e.preventDefault();
            e.stopPropagation();
        };
        const keyUp = e => {
            const code = this.codeFromEvent(e);
            const arrowAction = mode === 'fly' ? ({
                ArrowLeft:'look_left', ArrowRight:'look_right',
                ArrowUp:'look_up', ArrowDown:'look_down'
            })[code] : '';
            const action = arrowAction || this.actionForCode('walk', code);
            if (!action) {
                return;
            }
            held.delete(action);
            if (mode === 'fly' && action === state.sprintAction) {
                state.sprinting = false;
                state.sprintAction = '';
            }
            e.preventDefault();
            e.stopPropagation();
        };
        const down=e=>{
            if (mode === 'fly' && e.button === 0) {
                try { canvas.requestPointerLock?.(); } catch (_) { }
                canvas.focus({preventScroll:true});
                e.preventDefault();
                return;
            }
            if (this.actionForMouse('walk',this.mouseToken(e,true))!=='look')return;
            state.drag=true;
            state.lastX=e.clientX;
            state.lastY=e.clientY;
            e.preventDefault();
            };
        const move=e=>{
            const locked = mode === 'fly' && document.pointerLockElement === canvas;
            if (!locked && !state.drag)return;
            const dx = locked ? Number(e.movementX || 0) : e.clientX-state.lastX;
            const dy = locked ? Number(e.movementY || 0) : e.clientY-state.lastY;
            state.lastX=e.clientX;
            state.lastY=e.clientY;
            camera.rotation.y+=dx*.003;
            camera.rotation.x=Math.max(-1.5,Math.min(1.5,camera.rotation.x-dy*.003));
            window.CIFMapTerrain?.QueueLocalBuildViewSave?.();
            e.preventDefault();
            };
        const up=()=>{state.drag=false;
        };
        add(window,'keydown',keyDown,true);
            add(window,'keyup',keyUp,true);
            add(canvas,'pointerdown',down,true);
            add(window,'pointermove',move,true);
            add(window,'pointerup',up,true);
            add(canvas,'contextmenu',e=>e.preventDefault());
        const observer = scene.onBeforeRenderObservable.add(() => {
            const now = performance.now();
            const elapsedSeconds = Math.min(0.05, Math.max(0, (now - state.lastTickTime) / 1000));
            state.lastTickTime = now;

            if (state.sprintTriggerTicks > 0) {
                state.sprintTriggerTicks -= elapsedSeconds * this.minecraftProfile.ticksPerSecond;
                if (state.sprintTriggerTicks <= 0) {
                    state.sprintTriggerTicks = 0;
                    state.sprintTriggerAction = '';
                }
            }
            if (state.jumpTriggerTicks > 0) {
                state.jumpTriggerTicks -= elapsedSeconds * this.minecraftProfile.ticksPerSecond;
            }

            const lookSpeed = 1.65 * elapsedSeconds;
            if (held.has('look_left')) camera.rotation.y -= lookSpeed;
            if (held.has('look_right')) camera.rotation.y += lookSpeed;
            if (held.has('look_up')) camera.rotation.x = Math.max(-1.5, camera.rotation.x - lookSpeed);
            if (held.has('look_down')) camera.rotation.x = Math.min(1.5, camera.rotation.x + lookSpeed);

            const locomotion = window.CINTERFORGE_RPG_LOCOMOTION_SETTINGS || {};
            const walkSpeed = Number.isFinite(Number(locomotion.walkSpeed)) ? Number(locomotion.walkSpeed) : 2.0;
            const flySpeed = Number.isFinite(Number(locomotion.flightVerticalSpeed)) ? Number(locomotion.flightVerticalSpeed) : 3.0;
            const sprintMultiplier = Number.isFinite(Number(locomotion.sprintMultiplier)) ? Number(locomotion.sprintMultiplier) : 1.5;
            const horizontalSpeed = walkSpeed * (state.sprinting && held.has(state.sprintAction) ? sprintMultiplier : 1.0);

            if (!state.loggedLocomotionSettings) {
                state.loggedLocomotionSettings = true;
                console.info('[CIF Map Fly] authored locomotion settings', { walkSpeed, flySpeed, sprintMultiplier });
            }

            let forward = camera.getForwardRay(1).direction.clone();
            forward.y = 0;
            if (forward.lengthSquared() > 0.0001) {
                forward.normalize();
            }
            const right = new BABYLON.Vector3(forward.z, 0, -forward.x);
            const horizontalDelta = BABYLON.Vector3.Zero();
            if (held.has('forward')) horizontalDelta.addInPlace(forward);
            if (held.has('backward')) horizontalDelta.subtractInPlace(forward);
            if (held.has('left')) horizontalDelta.subtractInPlace(right);
            if (held.has('right')) horizontalDelta.addInPlace(right);
            if (horizontalDelta.lengthSquared() > 0) {
                horizontalDelta.normalize().scaleInPlace(horizontalSpeed * elapsedSeconds);
                camera.position.addInPlace(horizontalDelta);
            }

            if (mode === 'fly') {
                if (state.falling) {
                    // Map has no player rigid body, but Creative navigation still
                    // needs the useful Minecraft gesture: double-Space releases
                    // flight and gravity carries the camera down onto authored
                    // geometry. A short downward ray supplies the minimum collision
                    // needed to stop at a surface without creating Test physics.
                    const gravity = 22.0;
                    state.verticalVelocity -= gravity * elapsedSeconds;
                    const fallDistance = Math.max(0, -state.verticalVelocity * elapsedSeconds);
                    const ray = new BABYLON.Ray(camera.position.clone(), BABYLON.Vector3.Down(), fallDistance + 1.7);
                    const hit = scene.pickWithRay?.(ray, mesh => mesh?.isEnabled?.() !== false && mesh?.isVisible !== false && mesh?.isPickable !== false && mesh !== camera);
                    if (hit?.hit && Number.isFinite(hit.distance) && hit.distance <= fallDistance + 1.65) {
                        camera.position.y -= Math.max(0, hit.distance - 1.65);
                        state.verticalVelocity = 0;
                        state.falling = false;
                    } else {
                        camera.position.y -= fallDistance;
                    }
                } else {
                    if (held.has('jump')) camera.position.y += flySpeed * elapsedSeconds;
                    if (held.has('sneak')) camera.position.y -= flySpeed * elapsedSeconds;
                }
                window.CIFMapTerrain?.QueueLocalBuildViewSave?.();
            }
        });
        this.mapController={camera,scene,observer,listeners,held,sourceCamera};
        canvas.focus({preventScroll:true});
        return camera;
    }

    static RemoveMapController() {
        const c=this.mapController;
        if (!c) {
            return;
        }
        this.mapController=null;
        c.listeners?.forEach(fn=>{try{fn();
            } catch (_){}});
            try{c.scene?.onBeforeRenderObservable?.remove(c.observer);
            } catch (_){};
        try {
            if (c.scene&&c.sourceCamera) {
                c.scene.activeCamera=c.sourceCamera;
            }
            if (c.borrowed) {
                c.camera?.detachControl?.(c.scene?.getEngine?.().getRenderingCanvas?.());
            }
            else { c.camera?.detachControl?.();
             c.camera?.dispose?.();
             }
        } catch (_) {
        }
    }

    // ---------------- RPG wrapper override --------------------------------
    // IFPlayer owns one RPG gameplay input state. Browser events only maintain
    // physical-key state; the served RPG movement loop reads the same semantic
    // state object and performs the sole locomotion velocity write.
    static InstallRPGController(frame, mode) {
        // Do not install a dead controller while settings are still loading.
        // CIFLobby re-applies the active mode immediately after settings
        // are loaded, which installs the authoritative bindings (including I/T//).
        if (!this.settings && (typeof ifplayerSettings !== 'object' || !ifplayerSettings?.input?.modes)) {
            return false;
        }
        if (!this.settings) {
            this.load();
        }
        this.RemoveRPGController();
        if (!frame) {
            return;
        }
        const win=window, doc=document;
        const listeners=[], physicalHeld=new Set(), physicalPressed=new Set(), physicalReleased=new Set();
        const creativePointer = { x: null, y: null };
        const state={scene:null,camera:null,drag:false,moved:false,pointerButton:-1,startX:0,startY:0,lastX:0,lastY:0,placement:false,lastPlaced:[],hotbar:1,tick:0,sprintTriggerTicks:0,sprintTriggerAction:'',doubleSprint:false,sprintAction:'',jumpTriggerTicks:0,flying:false,firstPerson:false,pointerLocked:false,ignoreNextLockedMove:false,lockingGesture:false,pendingLookX:0,pendingLookY:0,lookYaw:0,lookPitch:0,lookInitialized:false,lastTickTime:performance.now(),pulse:{attack:0,comboAttack:0,heavyAttack:0,slide:0}};
        const add=(el,type,fn,opts)=>{el.addEventListener(type,fn,opts);
            listeners.push(()=>el.removeEventListener(type,fn,opts));
            };
        const hostKey=e=>['Tab','F4','F5','F6'].includes(String(e.key||''));
        const editingTarget=e=>{
            const target=e?.target;
            return !!target && (target.matches?.('input,textarea,select,[contenteditable="true"]') || target.closest?.('input,textarea,select,[contenteditable="true"]'));
        };
        const sceneNow=()=>{
            const manager=window.CIFPlayerRPG?.manager;
            return (manager?.scenes||[]).find(candidate=>{
                if (!candidate) {
                    return false;
                }
                const disposed=(typeof candidate.isDisposed==='function') ? candidate.isDisposed() : !!candidate.isDisposed;
                return !disposed;
            })
                || window.CIFPlayerRPG?.rpgBabylon?.EngineStore?.LastCreatedScene
                || window.CINTERFORGE_RPG_BABYLON?.EngineStore?.LastCreatedScene;
        };
        const gameplayState=window.CINTERFORGE_RPG_INPUT_STATE || (window.CINTERFORGE_RPG_INPUT_STATE={
            forward:false,backward:false,left:false,right:false,jump:false,sprint:false,sneak:false,flying:false,
            roll:false,slide:false,attack:false,comboAttack:false,heavyAttack:false,firstPerson:false,pointerLocked:false,lookYaw:0,lookPitch:0,jumpPressSerial:0,flightToggleSerial:0,cycleHotbarDelta:0,actionSerials:{}
        });
        // Installing a controller is a view/controller transition, not a gameplay
        // reset. Preserve durable perspective/flight/look state while clearing only
        // transient held buttons. The old blanket boolean reset changed a restored
        // first-person Test session back to third-person immediately after the camera
        // rig had entered first person, so the next canvas click could never request
        // pointer lock.
        const durableInputState = {
            firstPerson: gameplayState.firstPerson === true,
            flying: gameplayState.flying === true,
            lookYaw: Number(gameplayState.lookYaw) || 0,
            lookPitch: Number(gameplayState.lookPitch) || 0,
            lookInitialized: gameplayState.lookInitialized === true
        };
        for (const key of Object.keys(gameplayState)) {
            if (key==='actionSerials' || key==='firstPerson' || key==='flying' || key==='lookYaw' || key==='lookPitch' || key==='lookInitialized') {
                continue;
            }
            if (typeof gameplayState[key] === 'boolean') gameplayState[key]=false;
        }
        gameplayState.firstPerson=durableInputState.firstPerson;
        gameplayState.flying=durableInputState.flying;
        gameplayState.lookYaw=durableInputState.lookYaw;
        gameplayState.lookPitch=durableInputState.lookPitch;
        gameplayState.lookInitialized=durableInputState.lookInitialized;
        gameplayState.jumpPressSerial=0;
         gameplayState.flightToggleSerial=0;
         gameplayState.actionSerials={};
        state.firstPerson=durableInputState.firstPerson;
        state.flying=durableInputState.flying;
        state.lookYaw=durableInputState.lookYaw;
        state.lookPitch=durableInputState.lookPitch;
        state.lookInitialized=durableInputState.lookInitialized;
        window.CINTERFORGE_RPG_CONSUMED_JUMP_SERIAL=0;
        window.CINTERFORGE_RPG_PREVIOUS_INPUT_STATE={...gameplayState};
        const clearHeldInput=()=>{
            physicalHeld.clear();
            physicalPressed.clear();
            physicalReleased.clear();
            state.doubleSprint=false;
            state.sprintAction='';
            state.sprintTriggerTicks=0;
            state.sprintTriggerAction='';
            state.jumpTriggerTicks=0;
            state.pulse.attack=state.pulse.comboAttack=state.pulse.heavyAttack=state.pulse.slide=0;
            for (const key of Object.keys(gameplayState)) {
                if (key==='jumpPressSerial'||key==='flightToggleSerial') {
                    continue;
                }
                gameplayState[key]=false;
            }
        };
        const pulseAction=action=>{
            if (action==='primary_action') {
                state.pulse.attack=2;
            }
            else if (action==='attack_combo') state.pulse.comboAttack=2;
            else if (action==='heavy_attack') state.pulse.heavyAttack=2;
            else if (action==='slide') state.pulse.slide=2;
        };
        const processJumpEdge=()=>{
            // Minecraft Creative flight is toggled by two distinct jump presses
            // inside the seven-tick jump window. Horizontal movement does not
            // participate in this decision: W+Space is still a normal jump, and
            // W may remain held during the double-Space gesture.
            if (state.jumpTriggerTicks>0){
                state.flying=!state.flying;
                gameplayState.flying=state.flying;
                gameplayState.flightToggleSerial=Number(gameplayState.jumpPressSerial)||0;
                state.jumpTriggerTicks=0;

                // Flight is durable Test-session state. Publish the state change at
                // the exact authoritative toggle instead of asking teardown code to
                // reconstruct it later from a controller that may already be gone.
                this.pendingRPGFlying=state.flying;

                // Creative flight in Test uses the same free-cursor interaction contract
                // as Map: pointer position owns hover and left-click owns selection. Never
                // leave the RPG mouse captured when Creative becomes active.
                if (state.flying) {
                    exitPointerLock();
                }

                window.dispatchEvent(new CustomEvent('cinterforge-rpg-flight-changed',{
                    detail:{flying:state.flying}
                }));
                setStatus(state.flying?'Flight on':'Flight off');
            } else {
                state.jumpTriggerTicks=this.minecraftProfile.flightToggleWindowTicks;
            }
        };
        const setStatus=message=>window.CIFPlayerRPG?.SetStatus?.(`${window.CIFPlayerRPG?.ModeLabel?.(window.CIFPlayerRPG?.mode)||'RPG'} \u00b7 ${message}`);
        const initializeLookFromCamera=()=>{
            if (state.lookInitialized) {
                return;
            }
            const scene=sceneNow(), cam=scene?.activeCamera;
            if (!cam) {
                return;
            }
            try {
                const direction=cam.getForwardRay?.(1)?.direction;
                if (direction){
                    const x=Number(direction.x)||0, y=Number(direction.y)||0, z=Number(direction.z)||0;
                    state.lookYaw=Math.atan2(x,z);
                    state.lookPitch=Math.atan2(y,Math.max(1e-8,Math.hypot(x,z)));
                } else if (cam.rotation){
                    state.lookYaw=Number(cam.rotation.y)||0;
                    state.lookPitch=Number(cam.rotation.x)||0;
                }
            } catch (_) {
                if (cam.rotation){ state.lookYaw=Number(cam.rotation.y)||0;
                 state.lookPitch=Number(cam.rotation.x)||0;
                 }
            }
            state.lookPitch=Math.max(-1.52,Math.min(1.52,state.lookPitch));
            state.lookInitialized=true;
        };
        const queueLookDelta=(yawDelta,pitchDelta)=>{
            state.pendingLookX+=Number(yawDelta)||0;
            state.pendingLookY+=Number(pitchDelta)||0;
        };
        const utilityAction=(action,e)=>{
            if (/^hotbar_[0-9]$/.test(action)){
                state.hotbar=action==='hotbar_0'?10:Number(action.slice(-1));
                setStatus(`Hotbar ${state.hotbar}`);
                 return true;
            }
            if (action==='toggle_hud'){
                const browser=doc.getElementById('rpg-browser');
                    browser?.classList.toggle('rpg-hud-hidden');
                    return true;
            }
            if (action==='debug'){ window.CIFPlayerRPG?.ToggleDebug?.();
             return true;
             }
            if (action==='fullscreen'){
                const runtime=doc.getElementById('rpg-runtime');
                if (doc.fullscreenElement) {
                    doc.exitFullscreen?.();
                }
                 else runtime?.requestFullscreen?.();
                return true;
            }
            if (action==='screenshot'){
                const canvas=(window.CIFMapRuntime?.GetLiveBabylonWorld?.()?.canvas || doc.getElementById('map-canvas') || doc.getElementById('ifplayer-rpg-canvas'));
                try {
                    const a=doc.createElement('a');
                    a.download=`cinterforge-rpg-${Date.now()}.png`;
                    a.href=canvas.toDataURL('image/png');
                    a.click();
                    }
                catch (error){ setStatus(`Screenshot unavailable: ${error?.message||error}`);
                 }
                return true;
            }
            if (action==='chat'){ window.CIFPlayerRPG?.OpenChat?.({mode:'chat'});
             return true;
             }
            if (action==='command'){ window.CIFPlayerRPG?.OpenChat?.({mode:'command'});
             return true;
             }
            if (action==='if_command'){ window.CIFPlayerRPG?.OpenChat?.({mode:'if'});
             return true;
             }
            if (action==='toggle_skill_tree'){ window.CIFPlayerRPG?.ToggleSkillTree?.();
             return true;
             }
            if (action==='toggle_builder_tools'){ window.CIFPlayerRPG?.ToggleBuilderTools?.();
             return true;
             }
            if (action==='toggle_view'){ window.CIFPlayerRPG?.ToggleView?.();
             return true;
             }
            if (action==='toggle_runtime_ui'){ window.CIFPlayerRPG?.ToggleRuntimeUI?.();
             return true;
             }
            if (action==='jump_to_inspected'){ window.CIFPlayerRPG?.JumpToInspected?.();
             return true;
             }
            if (action==='navmesh_debug'){ window.CIFPlayerRPG?.ToggleNavmeshDebug?.();
             return true;
             }
            if (action==='reset_spawn'){ window.CIFPlayerRPG?.ResetToSpawn?.();
             return true;
             }
            if (action==='jump_origin'){ window.CIFPlayerRPG?.JumpToOrigin?.();
             return true;
             }
            return false;
        };
        const placementToggle=()=>{
            if (state.placement || window.CIFPlayerRPG?.mode!=='build') {
                return;
            }
            const scene=sceneNow(), canvas=(window.CIFMapRuntime?.GetLiveBabylonWorld?.()?.canvas || doc.getElementById('map-canvas') || doc.getElementById('ifplayer-rpg-canvas'));
            if (!scene||!canvas) {
                return;
            }
            if (state.lastPlaced.length){
                state.lastPlaced.splice(0).forEach(mesh=>{try{if (mesh){const disposed=(typeof mesh.isDisposed==='function')?mesh.isDisposed():!!mesh.isDisposed;
                    if (!disposed) {
                        mesh.dispose?.();
                    }
                    }} catch (_){}});
                return;
            }
            const before=new Set(scene.meshes||[]), rect=canvas.getBoundingClientRect();
            state.placement=true;
            try{
                // Preserve the last known-working OpenRPGTools builder gesture.
                // The direct center-pointer experiment stopped placement entirely
                // in both Safari and the CinterForge app.  Keep P as the only
                // placement gesture, but feed the builder the same mouse sequence
                // that successfully placed structures before that experiment.
                const x=rect.left+rect.width/2, y=rect.top+rect.height/2;
                for (const [type,buttons] of [['mousedown',1],['mouseup',0],['click',0]])
                    canvas.dispatchEvent(new win.MouseEvent(type,{
                        bubbles:true,
                        cancelable:true,
                        button:0,
                        buttons,
                        clientX:x,
                        clientY:y
                    }));
            } finally {
                win.setTimeout(()=>{
                    state.lastPlaced=(scene.meshes||[]).filter(mesh=>!before.has(mesh));
                    state.placement=false;
                },100);
            }
        };
        // Physical keys are authoritative. DOM keyboard listeners only mutate
        // this set; they never invoke gameplay. The 20-Hz RPG input tick derives
        // the complete action chord and detects action edges from the polled state.
        // That makes W+Space, W+D+Ctrl+Space, modifiers and look keys independent
        // of Safari/OS key-repeat ordering.
        const heldActions=()=>{
            const actions=new Set();
            for (const code of physicalHeld){
                const action=this.actionForCode('walk',code);
                if (action) {
                    actions.add(action);
                }
            }
            return actions;
        };
        const down=e=>{
            if (!e.isTrusted) {
                return;
            }
            if (window.CIFPlayerRPG?.IsChatInputTarget?.(e.target)){
                if (e.key==='Escape'){ e.preventDefault();
                    e.stopImmediatePropagation();
                    window.CIFPlayerRPG.CloseChat?.();
                    }
                else if (e.key==='Enter' && !e.shiftKey){ e.preventDefault();
                    e.stopImmediatePropagation();
                    void window.CIFPlayerRPG.SubmitChat?.();
                    }
                return;
            }
            if (hostKey(e)) {
                return;
            }
            // N owns camera perspective. It is deliberately independent of pointer
            // lock and flight so Esc can free the cursor without changing the saved view.
            if (e.code==='KeyN' && !e.ctrlKey && !e.metaKey && !e.altKey){
                e.preventDefault();
                e.stopImmediatePropagation();
                const firstPerson=state.firstPerson!==true;
                state.firstPerson=firstPerson;
                gameplayState.firstPerson=firstPerson;
                CIFPlayerInput.pendingRPGFirstPerson=firstPerson;
                if (firstPerson) {
                    requestPointerLock();
                } else {
                    exitPointerLock();
                }
                setStatus(firstPerson ? 'First person' : 'Third person');
                return;
            }
            // H owns visibility of the large Character/Physics/NPC/Skill/etc. editor row.
            if (e.code==='KeyH' && !e.ctrlKey && !e.metaKey && !e.altKey){
                e.preventDefault();
                e.stopImmediatePropagation();
                window.CIFPlayerRPG?.ToggleBuilderTools?.();
                return;
            }
            // F7 is a reserved RPG presentation key. Handle it before the
            // configurable gameplay table so no other RPG subsystem sees it.
            if (e.code==='F7' || e.key==='F7'){
                e.preventDefault();
                e.stopImmediatePropagation();
                window.CIFPlayerRPG?.ToggleBuilderTools?.();
                return;
            }
            // Ctrl+1..Ctrl+7 are the cross-platform in-game editor shortcuts.
            // Handle them before bare Digit1..Digit7 reach the hotbar bindings.
            if (e.ctrlKey && !e.metaKey && !e.altKey && /^Digit[1-7]$/.test(String(e.code||''))){
                const editorByDigit={
                    Digit1:'character', Digit2:'animations', Digit3:'npc-dialog', Digit4:'skill',
                    Digit5:'projectile', Digit6:'effect', Digit7:'vfx'
                };
                e.preventDefault();
                e.stopImmediatePropagation();
                const editor=editorByDigit[e.code];
                if (editor) {
                    void window.CIFPlayerRPG?.OpenEditorTool?.(editor);
                }
                return;
            }
            if (e.key==='Escape'){ window.CIFPlayerRPG?.CloseTopOverlay?.();
             return;
             }
            const code=this.codeFromEvent(e);
            const creativeAssetDriveCodes = new Set(['KeyP', 'Semicolon', 'KeyL', 'Period', 'BracketLeft', 'BracketRight']);
            if (state.flying && !editingTarget(e) && creativeAssetDriveCodes.has(code) && (window.CINTERFORGE_RPG_STORY_WORLD?.HasCreativeAssetSelection?.() || window.CINTERFORGE_RPG_REGRESSION_WORLD?.HasCreativeAssetSelection?.())) {
                e.preventDefault();
                e.stopImmediatePropagation();
                if (!physicalHeld.has(code)) {
                    physicalPressed.add(code);
                }
                physicalHeld.add(code);
                return;
            }
            if (state.flying && code === 'KeyB' && !editingTarget(e)) {
                e.preventDefault();
                e.stopImmediatePropagation();
                window.CIPlayerInventory?.ToggleBlockPicker?.();
                return;
            }
            // Flying Test mode reuses Build mode's physical edit keys. The mouse
            // only chooses the hovered voxel; it never mutates terrain.
            if (state.flying && (code === 'ShiftLeft' || code === 'ShiftRight') && !editingTarget(e)) {
                e.preventDefault();
                e.stopImmediatePropagation();
                const storyWorld = window.CINTERFORGE_RPG_STORY_WORLD;
                if (code === 'ShiftLeft') {
                    storyWorld?.EditCreativeHover?.(true, window.CIPlayerInventory?.SelectedItem?.());
                } else {
                    storyWorld?.EditCreativeHover?.(false, null);
                }
                return;
            }
            const action=this.actionForCode('walk',code);
            if (!action || editingTarget(e)) {
                return;
            }
            if (window.CIFPlayerRPG?.GameplayOverlayOpen?.() && !['inventory','toggle_skill_tree','toggle_spell_builder','chat','command','if_command'].includes(action)){
                e.preventDefault();
                e.stopImmediatePropagation();
                return;
            }
            // Safari must never get a chance to treat Space as page scroll/text
            // insertion while the RPG owns it. Capture + non-passive listeners
            // below make preventDefault authoritative.
            e.preventDefault();
            e.stopImmediatePropagation();
            if (!physicalHeld.has(code)) {
                physicalPressed.add(code);
            }
            physicalHeld.add(code);
        };
        const up=e=>{
            if (!e.isTrusted||hostKey(e)||window.CIFPlayerRPG?.IsChatInputTarget?.(e.target)) {
                return;
            }
            const code=this.codeFromEvent(e);
            const creativeAssetDriveCodes = new Set(['KeyP', 'Semicolon', 'KeyL', 'Period', 'BracketLeft', 'BracketRight']);
            if (creativeAssetDriveCodes.has(code)) {
                if (physicalHeld.has(code)) {
                    physicalReleased.add(code);
                }
                physicalHeld.delete(code);
                if (state.flying && !editingTarget(e) && (window.CINTERFORGE_RPG_STORY_WORLD?.HasCreativeAssetSelection?.() || window.CINTERFORGE_RPG_REGRESSION_WORLD?.HasCreativeAssetSelection?.())) {
                    e.preventDefault();
                    e.stopImmediatePropagation();
                }
                return;
            }
            const action=this.actionForCode('walk',code);
            if (!action || editingTarget(e)) {
                return;
            }
            e.preventDefault();
            e.stopImmediatePropagation();
            if (physicalHeld.has(code)) {
                physicalReleased.add(code);
            }
            physicalHeld.delete(code);
        };
        const isRpgPointerTarget = event => {
            const canvas = canvasNow();
            if (!canvas || !event) {
                return false;
            }

            // Test/Map can place presentation overlays above the Babylon canvas.
            // Those overlays are siblings of the canvas, so checking event.target
            // alone makes a visible click inside the game viewport look as though
            // it happened outside the game and prevents first-person pointer lock.
            // The canvas rectangle is the authoritative gameplay viewport.
            const canvasBounds = canvas.getBoundingClientRect?.();
            const pointerX = Number(event.clientX);
            const pointerY = Number(event.clientY);
            const pointerIsInsideCanvas = canvasBounds
                && Number.isFinite(pointerX)
                && Number.isFinite(pointerY)
                && pointerX >= canvasBounds.left
                && pointerX <= canvasBounds.right
                && pointerY >= canvasBounds.top
                && pointerY <= canvasBounds.bottom;

            if (!pointerIsInsideCanvas) {
                return false;
            }

            // Controls layered over the viewport still own their clicks. Only the
            // non-interactive presentation surface should acquire mouse capture.
            const interactiveTarget = event.target?.closest?.(
                'button, input, select, textarea, a, [role=button], [contenteditable=true]'
            );
            return !interactiveTarget;
        };
        const pointerAction=(action,e)=>{
            if (!action) {
                return;
            }
            // Mouse and keyboard equivalents publish the same semantic action.
            // Target resolution belongs to CIPlayerInteraction so a trackpad
            // user pressing V and a mouse user pressing middle-click behave identically.
            gameplayState.actionSerials=gameplayState.actionSerials||{};
            gameplayState.actionSerials[action]=(Number(gameplayState.actionSerials[action])||0)+1;
            pulseAction(action);
        };
        const canvasNow=()=>(window.CIFMapRuntime?.GetLiveBabylonWorld?.()?.canvas || doc.getElementById('map-canvas') || doc.getElementById('ifplayer-rpg-canvas'));
        const pointerLockElement=()=>doc.pointerLockElement||doc.mozPointerLockElement||doc.webkitPointerLockElement||null;
        const requestPointerLock=()=>{
            // Test Creative is an editor interaction mode. Its hover/select contract
            // requires an absolute screen-space cursor, so gameplay pointer capture is
            // disabled while flying.
            if (state.flying) {
                return false;
            }
            const canvas=canvasNow();
            if (!canvas||pointerLockElement()===canvas) {
                return true;
            }
            const request=canvas.requestPointerLock||canvas.mozRequestPointerLock||canvas.webkitRequestPointerLock;
            if (typeof request!=='function') {
                return false;
            }
            try {
                const result=request.call(canvas);
                if (result?.catch) {
                    result.catch (error=>console.warn('[ifplayer-rpg] pointer lock failed',error));
                }
                return true;
            } catch (error) { console.warn('[ifplayer-rpg] pointer lock failed',error);
             return false;
             }
        };
        const exitPointerLock=()=>{
            const exit=doc.exitPointerLock||doc.mozExitPointerLock||doc.webkitExitPointerLock;
            if (typeof exit==='function'&&pointerLockElement()) { try { exit.call(doc);
             } catch (_) {
                 }
             }
        };
        const pointerLockChanged=()=>{
            const canvas=canvasNow();
            state.pointerLocked=!!canvas&&pointerLockElement()===canvas;
            state.ignoreNextLockedMove=state.pointerLocked;
            state.drag=false;
             state.pointerButton=-1;
             state.lockingGesture=false;
            state.pendingLookX=0;
             state.pendingLookY=0;
            if (state.pointerLocked){
                // Perspective is explicit gameplay state. Pointer lock only captures
                // the mouse; acquiring or releasing it must never change first/third person.
                state.lookInitialized=false;
                initializeLookFromCamera();
            }
            window.CINTERFORGE_RPG_POINTER_LOCKED=state.pointerLocked;
            if (state.pointerLocked) {
                setStatus('First person \u00b7 pointer locked');
            }
        };
        const beginLook=e=>{
            if (!e.isTrusted||state.placement||!isRpgPointerTarget(e)) {
                return;
            }

            // Creative flight owns its pointer on the Babylon canvas, just like Map.
            // Do not let the RPG look/capture path see the same event.
            if (state.flying) {
                return;
            }

            if (!state.pointerLocked){
                // A deliberate click in the gameplay viewport is the direct mouse-capture
                // gesture. Enter first person before requesting pointer lock so capture and
                // perspective cannot get stranded in separate states. N still explicitly
                // toggles perspective, and Escape can release the cursor without changing it.
                state.firstPerson=true;
                gameplayState.firstPerson=true;
                CIFPlayerInput.pendingRPGFirstPerson=true;
                state.lockingGesture=true;
                const pointerLockRequested=requestPointerLock();
                globalThis.CINTERFORGE_RPG_TRACE?.('info','RPG gameplay click requested first-person pointer lock',{
                    pointerLockRequested,
                    firstPerson:state.firstPerson,
                    pointerLocked:state.pointerLocked,
                    target:e.target?.id||e.target?.tagName||null
                });
                e.preventDefault();
                e.stopImmediatePropagation();
                return;
            }
            state.pointerButton=e.button;
             state.moved=false;
            e.preventDefault();
            e.stopImmediatePropagation();
        };
        const look=e=>{
            // Creative flight has a dedicated canvas pointer layer below. RPG look
            // owns pointer movement only outside Creative.
            if (state.flying) {
                return;
            }
            if (!state.pointerLocked) {
                return;
            }
            if (state.ignoreNextLockedMove){ state.ignoreNextLockedMove=false;
             return;
             }
            const dx=Number(e.movementX||e.mozMovementX||e.webkitMovementX)||0;
            const dy=Number(e.movementY||e.mozMovementY||e.webkitMovementY)||0;
            if (!dx&&!dy) {
                return;
            }
            // DOM events never mutate the camera. They only accumulate raw
            // pointer-lock deltas for the single RPG frame-state consumer.
            queueLookDelta(dx*.0025,-dy*.0025);
            state.moved=true;
            e.preventDefault();
            e.stopImmediatePropagation();
        };
        const updateCreativeHover = e => {
            if (!state.flying || state.pointerLocked || state.placement) {
                return;
            }

            creativePointer.x = e.clientX;
            creativePointer.y = e.clientY;
            window.CINTERFORGE_RPG_STORY_WORLD?.UpdateCreativeHover?.(
                e.clientX,
                e.clientY,
                { blockEditing: e.shiftKey === true }
            );
            window.CINTERFORGE_RPG_REGRESSION_WORLD?.UpdateCreativeAssetHover?.(
                e.clientX,
                e.clientY
            );
        };

        const selectCreativeAsset = e => {
            if (
                !state.flying
                || state.pointerLocked
                || state.placement
                || e.button !== 0
            ) {
                return;
            }

            updateCreativeHover(e);

            const selectedStoryAsset =
                window.CINTERFORGE_RPG_STORY_WORLD?.SelectCreativeAsset?.(
                    e.clientX,
                    e.clientY
                ) === true;

            if (selectedStoryAsset) {
                window.CINTERFORGE_RPG_REGRESSION_WORLD?.ClearCreativeAssetSelection?.();
            }

            const selectedRegressionAsset =
                !selectedStoryAsset
                && window.CINTERFORGE_RPG_REGRESSION_WORLD?.SelectCreativeAsset?.(
                    e.clientX,
                    e.clientY
                ) === true;

            if (selectedRegressionAsset) {
                window.CINTERFORGE_RPG_STORY_WORLD?.ClearCreativeAssetSelection?.();
            }

            if (selectedStoryAsset || selectedRegressionAsset) {
                e.preventDefault();
                e.stopImmediatePropagation();
            }
        };

        const endLook=e=>{
            if (state.lockingGesture){ state.lockingGesture=false;
                e?.preventDefault?.();
                e?.stopImmediatePropagation?.();
                return;
                }
            if (!state.pointerLocked||state.pointerButton<0) {
                return;
            }
            const button=state.pointerButton;
             state.pointerButton=-1;
            if (state.flying && (button === 0 || button === 2)) {
                // Mouse buttons intentionally do nothing in flying Creative mode.
                // The pointer remains available solely for hover targeting.
                setStatus('Creative · Left Shift place · Right Shift remove');
            } else {
                const token=button===0?'left':button===1?'middle':button===2?'right':'none';
                pointerAction(this.actionForMouse('walk',token),e);
            }
            e?.preventDefault?.();
            e?.stopImmediatePropagation?.();
        };
        const suppressPointer=e=>{
            if (state.placement||!isRpgPointerTarget(e)) {
                return;
            }
            e.preventDefault();
            e.stopImmediatePropagation();
        };
        const wheel=e=>{
            if (!isRpgPointerTarget(e)) {
                return;
            }
            const action=this.actionForMouse('walk','wheel');
            if (action==='cycle_hotbar'){
                const delta=e.deltaY>0?1:-1;
                state.hotbar=((state.hotbar-1+delta+10)%10)+1;
                gameplayState.cycleHotbarDelta=delta;
                gameplayState.actionSerials=gameplayState.actionSerials||{};
                gameplayState.actionSerials.cycle_hotbar=(Number(gameplayState.actionSerials.cycle_hotbar)||0)+1;
                setStatus(`Hotbar ${state.hotbar}`);
                 e.preventDefault();
                e.stopImmediatePropagation();
            }
        };
        // Browser events only update physical state.  The animation-frame loop
        // below is the sole gameplay consumer. Minecraft timing windows remain
        // fixed at 20 Hz via an accumulator, while held chords are applied every
        // rendered frame for responsive Safari/SteamHTMLSurface input.
        const minecraftTickMs=1000/this.minecraftProfile.ticksPerSecond;
        let lastFrameTime=performance.now(), tickAccumulator=0, animationFrame=0;
        const inputFrame=now=>{
            const frameMs=Math.min(250,Math.max(0,now-lastFrameTime));
            lastFrameTime=now;
            tickAccumulator+=frameMs;
            while (tickAccumulator>=minecraftTickMs){
                state.tick++;
                if (state.sprintTriggerTicks>0) {
                    state.sprintTriggerTicks--;
                }
                if (state.jumpTriggerTicks>0) {
                    state.jumpTriggerTicks--;
                }
                tickAccumulator-=minecraftTickMs;
            }

            const actions=heldActions();
            if (state.flying && (window.CINTERFORGE_RPG_STORY_WORLD?.HasCreativeAssetSelection?.() || window.CINTERFORGE_RPG_REGRESSION_WORLD?.HasCreativeAssetSelection?.())) {
                const authority = window.CINTERFORGE_RPG_STORY_WORLD?.HasCreativeAssetSelection?.() ? window.CINTERFORGE_RPG_STORY_WORLD : window.CINTERFORGE_RPG_REGRESSION_WORLD;
                authority?.DriveCreativeAsset?.(frameMs / 1000, physicalHeld);
            }
            const rising=new Set(), falling=new Set();
            for (const code of physicalPressed){
                const action=this.actionForCode('walk',code);
                if (action) {
                    rising.add(action);
                }
            }
            for (const code of physicalReleased){
                const action=this.actionForCode('walk',code);
                if (action) {
                    falling.add(action);
                }
            }
            physicalPressed.clear();
            physicalReleased.clear();

            // Edge actions and continuous actions come from the same physical
            // state. DOM listeners never invoke gameplay directly.
            for (const action of rising){
                gameplayState.actionSerials=gameplayState.actionSerials||{};
                gameplayState.actionSerials[action]=(Number(gameplayState.actionSerials[action])||0)+1;
                if (action==='place_structure'){ placementToggle();
                 continue;
                 }
                if (utilityAction(action,null)) {
                    continue;
                }
                // Test uses the same directional double-tap sprint contract as Map:
                // double W/S/A/D sprints in that direction until that key is released.
                if (['forward', 'backward', 'left', 'right'].includes(action)) {
                    if (state.sprintTriggerTicks > 0 && state.sprintTriggerAction === action) {
                        state.doubleSprint = true;
                        state.sprintAction = action;
                        state.sprintTriggerTicks = 0;
                        state.sprintTriggerAction = '';
                    } else {
                        state.sprintTriggerTicks = this.minecraftProfile.sprintWindowTicks;
                        state.sprintTriggerAction = action;
                    }
                }
                if (action==='jump'){ gameplayState.jumpPressSerial=(Number(gameplayState.jumpPressSerial)||0)+1;
                    processJumpEdge();
                    }
                else pulseAction(action);
            }
            for (const action of falling){
                if (action === state.sprintAction && state.doubleSprint) {
                    state.doubleSprint = false;
                    state.sprintAction = '';
                }
            }

            // One authoritative RPG gameplay input state. The served OpenRPG
            // movement loop consumes this object and owns the only body-velocity
            // write. No parallel upstream keyboard listener or jump writer exists.
            // This object is the single live RPG gameplay input state. Browser
            // listeners mutate only physicalHeld/edge queues; this frame poll writes
            // the semantic state that the movement loop reads directly.
            gameplayState.forward=actions.has('forward');
            gameplayState.backward=actions.has('backward');
            gameplayState.left=actions.has('left');
            gameplayState.right=actions.has('right');
            gameplayState.jump=actions.has('jump') || rising.has('jump');
            gameplayState.sprint=state.doubleSprint;
            gameplayState.sneak=actions.has('sneak');
            gameplayState.flying=state.flying;
            gameplayState.firstPerson=state.firstPerson;
            const storyWorld = window.CINTERFORGE_RPG_STORY_WORLD;
            // Creative targeting has two authoritative cursors. With a free mouse,
            // pointermove owns the exact screen position. With pointer lock there is
            // no meaningful clientX/clientY, so the first-person crosshair (screen
            // center) owns hover and must be refreshed as the camera moves. Shift
            // place/remove consumes this same hover target.
            if (!state.flying) {
                storyWorld?.ClearCreativeHover?.();
            } else if (state.pointerLocked) {
                storyWorld?.UpdateCreativeHover?.();
            }
            gameplayState.roll=actions.has('roll');
            gameplayState.attack=state.pulse.attack>0;
            gameplayState.comboAttack=state.pulse.comboAttack>0;
            gameplayState.heavyAttack=state.pulse.heavyAttack>0;
            if (state.pulse.attack>0) {
                state.pulse.attack--;
            }
            if (state.pulse.comboAttack>0) {
                state.pulse.comboAttack--;
            }
            if (state.pulse.heavyAttack>0) {
                state.pulse.heavyAttack--;
            }
            if (state.pulse.slide>0) {
                state.pulse.slide--;
            }

            initializeLookFromCamera();
            const yaw=(actions.has('look_right')?1:0)-(actions.has('look_left')?1:0);
            const pitch=(actions.has('look_up')?1:0)-(actions.has('look_down')?1:0);
            const dt=Math.min(.1,frameMs/1000), lookRate=1.8;
            state.lookYaw += state.pendingLookX + yaw*lookRate*dt;
            state.lookPitch = Math.max(-1.52,Math.min(1.52,state.lookPitch + state.pendingLookY + pitch*lookRate*dt));
            state.pendingLookX=0;
             state.pendingLookY=0;
            gameplayState.pointerLocked=state.pointerLocked;
            gameplayState.lookInitialized=state.lookInitialized===true;
            gameplayState.lookYaw=state.lookYaw;
            gameplayState.lookPitch=state.lookPitch;
            state.lastTickTime=now;
            animationFrame=win.requestAnimationFrame(inputFrame);
        };
        animationFrame=win.requestAnimationFrame(inputFrame);
        // Window capture is deliberate: it runs before document/canvas input
        // handlers in both Safari and SteamHTMLSurface.
        add(win,'keydown',down,{capture:true,passive:false});
        add(win,'keyup',up,{capture:true,passive:false});
        add(win,'blur',clearHeldInput,true);
        add(win,'pagehide',clearHeldInput,true);
        add(doc,'visibilitychange',()=>{if (doc.hidden) clearHeldInput();},true);
        const creativeCanvas = canvasNow();
        if (creativeCanvas) {
            // Match Map's ownership model: Creative hover/select belongs directly
            // to the Babylon canvas. The RPG window-level look/capture handler is
            // deliberately bypassed while flying.
            add(creativeCanvas, 'pointermove', updateCreativeHover, true);
            add(creativeCanvas, 'pointerdown', selectCreativeAsset, true);
        }

        add(win,'pointerdown',beginLook,true);
        add(win,'pointermove',look,{capture:true,passive:false});
        add(win,'pointerup',endLook,true);
            add(win,'pointercancel',e=>{endLook(e);
            clearHeldInput();
            },true);
        add(doc,'pointerlockchange',pointerLockChanged,true);
            add(doc,'mozpointerlockchange',pointerLockChanged,true);
            add(doc,'webkitpointerlockchange',pointerLockChanged,true);
        add(win,'mousedown',suppressPointer,true);
            add(win,'mouseup',suppressPointer,true);
            add(win,'click',suppressPointer,true);
            add(win,'wheel',wheel,{capture:true,passive:false});
        add(win,'contextmenu',e=>{if (isRpgPointerTarget(e)){e.preventDefault();e.stopImmediatePropagation();}},true);
        this.rpgController={frame,win,doc,listeners,physicalHeld,gameplayState,state,requestPointerLock,exitPointerLock,clearHeldInput,clearTimer(){if (animationFrame)win.cancelAnimationFrame(animationFrame);
            }};

        // Regression-world restoration happens while the world is constructed,
        // before this input controller is installed. Apply that requested state
        // now so a saved flying session really resumes in Creative flight.
        if (this.pendingRPGFlying !== null) {
            const restoreFlying=this.pendingRPGFlying===true;
            state.flying=restoreFlying;
            gameplayState.flying=restoreFlying;
            // Keep the same authoritative value available across subsequent
            // lifecycle boundaries. It is not a one-shot message.
            this.pendingRPGFlying=restoreFlying;
            if (restoreFlying) {
                exitPointerLock();
            }
            console.info('[ifplayer-rpg] RPG flight state applied', {
                flying: restoreFlying,
                controllerFlying: state.flying,
                pendingFlying: this.pendingRPGFlying
            });
        }
        if (this.pendingRPGFirstPerson !== null) {
            const restoreFirstPerson=this.pendingRPGFirstPerson===true;
            this.pendingRPGFirstPerson=null;
            state.firstPerson=restoreFirstPerson;
            gameplayState.firstPerson=restoreFirstPerson;
            // Browsers require a user gesture before pointer lock. The camera can
            // still restore first-person immediately; the next canvas click captures
            // the mouse so looking resumes without changing perspective.
        }
        if (this.pendingRPGLook) {
            const restoreYaw=Number(this.pendingRPGLook.yaw);
            const restorePitch=Number(this.pendingRPGLook.pitch);
            if (Number.isFinite(restoreYaw)&&Number.isFinite(restorePitch)) {
                state.lookYaw=restoreYaw;
                state.lookPitch=Math.max(-1.52,Math.min(1.52,restorePitch));
                state.lookInitialized=true;
                gameplayState.lookYaw=state.lookYaw;
                gameplayState.lookPitch=state.lookPitch;
                gameplayState.lookInitialized=true;
            }
        }
    }

    static ClearRPGHeldInput() { this.rpgController?.clearHeldInput?.();
     }

    static RequestRPGPointerLock() {
        return !!this.rpgController?.requestPointerLock?.();
    }

    static ExitRPGPointerLock() {
        this.rpgController?.exitPointerLock?.();
    }

    static SetRPGFlying(flying) {
        const enabled=flying===true;
        // World restoration can precede InstallRPGController. Preserve the
        // requested state across that lifecycle boundary. CIPlayerMovement can
        // already be running at that point, so publish the restored value to
        // the shared gameplay input state immediately as well. This prevents
        // gravity from consuming an airborne saved pose while the controller
        // is still being installed.
        this.pendingRPGFlying=enabled;
        const sharedInputState=window.CINTERFORGE_RPG_INPUT_STATE;
        if (sharedInputState) {
            sharedInputState.flying=enabled;
        }
        const controller=this.rpgController;
        if (!controller?.state||!controller?.gameplayState) {
            return false;
        }
        controller.state.flying=enabled;
        controller.gameplayState.flying=enabled;
        return true;
    }

    static SetRPGFirstPerson(firstPerson) {
        const enabled=firstPerson===true;
        // Perspective restoration can happen before InstallRPGController, exactly
        // like flight restoration. CIPlayerMovement is already consuming the shared
        // gameplay state at that point, so publish the requested perspective there
        // immediately. Otherwise movement/camera rig runs its default third-person
        // state until the controller appears and visibly stomps the restored view.
        this.pendingRPGFirstPerson=enabled;
        const sharedInputState=window.CINTERFORGE_RPG_INPUT_STATE;
        if (sharedInputState) {
            sharedInputState.firstPerson=enabled;
        }
        const controller=this.rpgController;
        if (!controller?.state||!controller?.gameplayState) {
            return false;
        }
        controller.state.firstPerson=enabled;
        controller.gameplayState.firstPerson=enabled;
        return true;
    }

    static SetRPGLookDirection(yaw,pitch) {
        const restoredYaw=Number(yaw);
        const restoredPitch=Math.max(-1.52,Math.min(1.52,Number(pitch)));
        if (!Number.isFinite(restoredYaw)||!Number.isFinite(restoredPitch)) {
            return false;
        }
        this.pendingRPGLook={yaw:restoredYaw,pitch:restoredPitch};
        const sharedInputState=window.CINTERFORGE_RPG_INPUT_STATE;
        if (sharedInputState) {
            sharedInputState.lookYaw=restoredYaw;
            sharedInputState.lookPitch=restoredPitch;
            sharedInputState.lookInitialized=true;
        }
        const controller=this.rpgController;
        if (!controller?.state||!controller?.gameplayState) {
            return false;
        }
        controller.state.lookYaw=restoredYaw;
        controller.state.lookPitch=restoredPitch;
        controller.state.lookInitialized=true;
        controller.gameplayState.lookYaw=restoredYaw;
        controller.gameplayState.lookPitch=restoredPitch;
        controller.gameplayState.lookInitialized=true;
        return true;
    }

    static IsRPGFirstPerson() {
        const controller=this.rpgController;
        if (controller?.state) {
            return controller.state.firstPerson===true;
        }
        return this.pendingRPGFirstPerson===true;
    }

    static IsRPGFlying() {
        const controller=this.rpgController;
        if (controller?.state) {
            return controller.state.flying===true;
        }
        return this.pendingRPGFlying===true;
    }

    static codeForRpgKey(key) {
        if (key===' ') {
            return 'Space';
        }
            if (/^[a-z]$/i.test(key)) {
                return `Key${key.toUpperCase()}`;
            }
            if (/^[0-9]$/.test(key)) {
                return `Digit${key}`;
            }
            return key;
    }

    static RemoveRPGController() {
        const c=this.rpgController;
            if (!c) {
                return;
            }
            // Preserve durable gameplay state before the controller is destroyed.
            // RegressionWorld persists the Test view during its own teardown, which
            // can happen after this controller has already been removed.
            this.pendingRPGFlying=c.state?.flying===true;
            this.pendingRPGFirstPerson=c.state?.firstPerson===true;
            this.rpgController=null;
            c.exitPointerLock?.();
            c.clearTimer?.();
            c.listeners?.forEach(fn=>{try{fn();
            } catch (_){}});
        try{if (c.gameplayState)for (const key of Object.keys(c.gameplayState))c.gameplayState[key]=false;
            window.CINTERFORGE_RPG_PREVIOUS_INPUT_STATE={...(c.gameplayState||{})};
            } catch (_) {
            }
        const s=c.state;
            try{if (s?.scene&&s.observer){s.scene.onBeforeRenderObservable?.remove(s.observer);
            s.scene.onAfterRenderObservable?.remove(s.observer);
            }} catch (_){}
        // Do not reattach Babylon camera controls here. IFPlayer owns physical RPG
        // input for the lifetime of the RPG surface; resurrecting attachControl() on
        // teardown would recreate a second keyboard/mouse system behind our back.
        try{if (s?.scene&&s.sourceCamera){if (s.camera&&s.camera!==s.sourceCamera)s.camera.dispose?.();
            s.scene.activeCamera=s.sourceCamera;
            }} catch (_){}
    }
}
window.CIFPlayerInput=CIFPlayerInput;
if (document.readyState==='loading')document.addEventListener('DOMContentLoaded',()=>CIFPlayerInput.Initialize(),{once:true});
    else CIFPlayerInput.Initialize();
