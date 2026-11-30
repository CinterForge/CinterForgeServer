/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIPlayerInventory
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
// CIPlayerInventory
// Ten-slot Minecraft-shaped hotbar presentation with source-controlled hotbar
// modes. CIFPlayerInput remains the only browser input owner; this module only
// consumes semantic action serials from CINTERFORGE_RPG_INPUT_STATE.
class CIPlayerInventory {
    static current=null;
    static modeOrder=Object.freeze(['inventory','combat']);
    static build=null;


    static BuildSnapshot(){const s=this.build;
        if (!s) {
            return null;
        }
        return {inventory:s.inventorySlots,hotbar:s.hotbarSlots,selected:s.selected};
        }
    static RestoreBuildSnapshot(data){const s=this.build;
        if (!s||!data) {
            return false;
        }
        if(Array.isArray(data.inventory))s.inventorySlots=Array.from({length:s.inventorySize},(_,i)=>data.inventory[i]||null);
        if(Array.isArray(data.hotbar))s.hotbarSlots=Array.from({length:s.hotbarSize},(_,i)=>data.hotbar[i]||null);
        s.selected=Math.max(0,Math.min(s.hotbarSize-1,Number(data.selected)||0));
        this.RenderBuild();
        return true;
        }
    static InstallBuild({host,palette=[],inventorySize=36,hotbarSize=9,saved=null}={}){
        this.DisposeBuild();
            host=host||document.getElementById('map-frame')||document.getElementById('map-browser')||document.getElementById('if_root');
            if (!host) {
                return null;
            }
        const s={host,inventorySize,hotbarSize,inventorySlots:Array(inventorySize).fill(null),hotbarSlots:Array(hotbarSize).fill(null),selected:0,panel:null,picker:null,palette:palette.slice(0,27)};
            this.build=s;
        const bar=document.createElement('div');
            bar.id='build-hotbar';
            s.hotbar=bar;
            for(let i=0;i<hotbarSize;i++){const slot=document.createElement('div');
            slot.className='build-slot';
            slot.dataset.buildSlot=String(i);
            slot.draggable=true;
            slot.addEventListener('dragstart',e=>this.BuildDragStart(e,'hotbar',i));
            slot.addEventListener('dragover',e=>e.preventDefault());
            slot.addEventListener('drop',e=>this.BuildDrop(e,'hotbar',i));
            bar.appendChild(slot);
            }host.appendChild(bar);
        if (saved) {
            this.RestoreBuildSnapshot(saved);
        }
        this.RenderBuild();
        return s;
    }

    static DisposeBuild(){const s=this.build;
        if (!s) {
            return;
        }
        try{s.hotbar?.remove();
        s.panel?.remove();
        s.picker?.remove();
        }catch(_){}this.build=null;
        }
    static ToggleBuildInventory(){const s=this.build;
        if (!s) {
            return false;
        }
        if(s.panel){s.panel.remove();
        s.panel=null;
        return true;
        }const p=document.createElement('div');
        p.id='build-inventory-panel';
        p.innerHTML='<header><strong>Build Inventory</strong><span>I</span></header><div class="build-inventory-grid"></div>';
        const grid=p.querySelector('.build-inventory-grid');
        for(let i=0;
        i<s.inventorySize;
        i++){const c=document.createElement('div');
        c.className='build-slot';
        c.dataset.inventorySlot=String(i);
        c.draggable=true;
        c.addEventListener('dragstart',e=>this.BuildDragStart(e,'inventory',i));
        c.addEventListener('dragover',e=>e.preventDefault());
        c.addEventListener('drop',e=>this.BuildDrop(e,'inventory',i));
        grid.appendChild(c);
        }s.host.appendChild(p);
        s.panel=p;
        this.RenderBuild();
        return true;
        }
    static ToggleBlockPicker(){const s=this.build;
        if (!s) {
            return false;
        }
        if(s.picker){s.picker.remove();
        s.picker=null;
        return true;
        }const p=document.createElement('div');
        p.id='build-block-picker';
        p.innerHTML='<header><strong>Creative Block Picker</strong><span>B</span></header><div class="build-picker-grid"></div>';
        const grid=p.querySelector('.build-picker-grid');
        s.palette.forEach((q,i)=>{const c=document.createElement('div');
        c.className='build-block-swatch';
        c.draggable=true;
        c.title=`Block ${i+1} \u00b7 rgb(${q.r}, ${q.g}, ${q.b})`;
        c.style.backgroundColor=`rgb(${q.r},${q.g},${q.b})`;
        c.addEventListener('dragstart',e=>{e.dataTransfer.setData('application/x-cinter-block',JSON.stringify({source:'picker',item:{type:'block',kind:`Block ${i+1}`,palette_index:Number(q.index??i),r:q.r|0,g:q.g|0,b:q.b|0,creative:true}}));
        });
        grid.appendChild(c);
        });
        s.host.appendChild(p);
        s.picker=p;
        return true;
        }
    static BuildDragStart(e,source,index){const s=this.build,item=(source==='hotbar'?s.hotbarSlots:s.inventorySlots)[index];
        if(!item){e.preventDefault();
        return;
        }e.dataTransfer.setData('application/x-cinter-block',JSON.stringify({source,index,item}));
        }
    static BuildDrop(e,target,index){e.preventDefault();
        const s=this.build;
        if (!s) {
            return;
        }
        let d;
        try{d=JSON.parse(e.dataTransfer.getData('application/x-cinter-block'));
        }catch(_){return;
        }if(!d?.item)return;
        const dst=target==='hotbar'?s.hotbarSlots:s.inventorySlots,old=dst[index]||null;
        dst[index]=d.item;
        if(d.source==='hotbar'||d.source==='inventory'){const src=d.source==='hotbar'?s.hotbarSlots:s.inventorySlots;
        src[d.index]=old;
        }this.RenderBuild();
        this.MarkBuildDirty();
        }
    static MarkBuildDirty(){try{window.CIFMapTerrain?.MarkAuthoredSettingsDirty?.();
    } catch (_) {
        }
    }

    static RenderBuild(){const s=this.build;
        if (!s) {
            return;
        }
        const paint=(node,item,selected)=>{node.classList.toggle('selected',!!selected);
        node.innerHTML='';
        if(item){const chip=document.createElement('span');
        chip.className='build-item-chip';
        chip.textContent=item.type==='block'?'':(item.kind||item.name||'');
        if(item.type==='block')chip.style.backgroundColor=`rgb(${item.r|0},${item.g|0},${item.b|0})`;
        node.appendChild(chip);
        }};
        [...s.hotbar.querySelectorAll('.build-slot')].forEach((n,i)=>paint(n,s.hotbarSlots[i],i===s.selected));
        if (s.panel) {
            [...s.panel.querySelectorAll('.build-slot')].forEach((n,i)=>paint(n,s.inventorySlots[i],false));
        }
        }
    static SelectBuild(index){const s=this.build;
        if (!s) {
            return false;
        }
        s.selected=Math.max(0,Math.min(s.hotbarSize-1,Number(index)||0));
        this.RenderBuild();
        this.MarkBuildDirty();
        return true;
        }
    static SelectedBuildItem(){const s=this.build;
    return s?s.hotbarSlots[s.selected]||null:null;
    }

    static Install({scene,world}={}) {
        this.current?.Dispose?.();
        if (!scene) {
            throw new Error('[ifplayer-rpg] inventory requires scene');
        }
        const host=document.getElementById('rpg-runtime')||document.getElementById('rpg-browser');
        if (!host) {
            throw new Error('[ifplayer-rpg] inventory requires RPG host');
        }
        const initialMode='inventory';
        const state={
            scene,world,selected:0,mode:initialMode,consumed:{},host,hotbar:null,modeLabel:null,inventoryPanel:null,offhand:null,
            inventorySlots:Array(10).fill(null),combatSlots:Array(10).fill(null)
        };
        const hotbar=document.createElement('div');
            hotbar.id='rpg-hotbar';
            state.hotbar=hotbar;
            host.appendChild(hotbar);
        const modeLabel=document.createElement('div');
            modeLabel.id='rpg-hotbar-mode';
            state.modeLabel=modeLabel;
            hotbar.appendChild(modeLabel);
        for(let i=0;i<10;i++){
            const slot=document.createElement('div');
             slot.className='rpg-hotbar-slot';
             slot.dataset.slot=String(i);
            const key=document.createElement('span');
                key.className='rpg-hotbar-key';
                key.textContent=i===9?'0':String(i+1);
            const item=document.createElement('span');
                item.className='rpg-hotbar-item';
                slot.append(key,item);
                hotbar.appendChild(slot);
        }
        const read=a=>Number(window.CINTERFORGE_RPG_INPUT_STATE?.actionSerials?.[a])||0;
        const consume=(a,fn)=>{const n=read(a);
        if (n<=(state.consumed[a]||0)) {
            return;
        }
        state.consumed[a]=n;
        fn?.();
        };
        const observer=scene.onBeforeRenderObservable.add(()=>{
            for(let i=0;i<10;i++) consume(`hotbar_${i===9?0:i+1}`,()=>this.Select(i));
            consume('cycle_hotbar',()=>this.CycleSelection(Number(window.CINTERFORGE_RPG_INPUT_STATE?.cycleHotbarDelta)||1));
            consume('drop',()=>this.DropSelected());
            consume('inventory',()=>this.ToggleInventory());
            consume('offhand',()=>this.SwapOffhand());
            consume('cycle_hotbar_mode',()=>this.CycleMode());
            consume('toggle_spell_builder',()=>window.CIFPlayerRPG?.ToggleSpellBuilder?.());
            this.Render();
        });
        state.observer=observer;
         this.current=state;
         window.CINTERFORGE_RPG_INVENTORY=state;
        this.RefreshCombatSlots();
         this.Render();
         return state;
    }

    static InventoryOpen(){return !!this.current?.inventoryPanel;
    }

    static CloseInventory(){const s=this.current;
        if (!s?.inventoryPanel) {
            return false;
        }
        try{s.inventoryPanel.remove();
        }catch(_){}s.inventoryPanel=null;
        return true;
        }
    static ToggleInventory(){
        const s=this.current;
        if (!s) {
            return false;
        }
        if (s.inventoryPanel) {
            return this.CloseInventory();
        }
        window.CIFPlayerInput?.ClearRPGHeldInput?.();
        window.CIFPlayerInput?.ExitRPGPointerLock?.();
        const panel=document.createElement('div');
        panel.id='rpg-inventory-panel';
        const slots=s.inventorySlots.map((item,i)=>`<div class="rpg-inventory-cell${i===s.selected?' selected':''}"><span>${i===9?'0':i+1}</span><strong>${item?.kind||item?.name||'Empty'}</strong></div>`).join('');
        panel.innerHTML=`<header><strong>Inventory</strong><span>Off hand: ${s.offhand?.kind||s.offhand?.name||'Empty'}</span></header><div class="rpg-inventory-grid">${slots}</div>`;
        s.host.appendChild(panel);
        s.inventoryPanel=panel;
        return true;
    }

    static SwapOffhand(){
        const s=this.current;
        if (!s||s.mode!=='inventory') {
            return false;
        }
        const held=s.inventorySlots[s.selected]||null;
        s.inventorySlots[s.selected]=s.offhand||null;
        s.offhand=held;
        this.Render();
        if(s.inventoryPanel){s.inventoryPanel.remove();
        s.inventoryPanel=null;
        this.ToggleInventory();
        }
        window.CIFPlayerRPG?.SetStatus?.(`Inventory \u00b7 off hand ${s.offhand?.kind||s.offhand?.name||'empty'}`);
        return true;
    }

    static CreativeActive() {
        return !!window.CINTERFORGE_RPG_INPUT_STATE?.flying;
    }

    static CreativeSlots() {
        const voxels = window.CINTERFORGE_RPG_STORY_WORLD?.creativeTerrain?.voxels || [];
        const slots = [];
        const seen = new Set();
        for (const voxel of voxels) {
            const r = voxel.r | 0;
            const g = voxel.g | 0;
            const b = voxel.b | 0;
            const key = `${r},${g},${b}`;
            if (seen.has(key)) {
                continue;
            }
            seen.add(key);
            slots.push({
                type: 'block',
                kind: '',
                name: `Block ${slots.length + 1}`,
                palette_index: Number(voxel.palette_index ?? slots.length),
                r,
                g,
                b,
                creative: true
            });
            if (slots.length >= 10) {
                break;
            }
        }
        while (slots.length < 10) {
            slots.push(null);
        }
        return slots;
    }

    static ActiveSlots(){
        const s=this.current;
        if (!s) {
            return [];
        }
        if (this.CreativeActive()) {
            return this.CreativeSlots();
        }
        return s.mode==='combat'?s.combatSlots:s.inventorySlots;
    }

    static HotbarMode(){
        if (this.CreativeActive()) {
            return 'creative';
        }
        return this.current?.mode||'inventory';
    }

    static SetMode(mode,{notify=true}={}){const s=this.current;
        if (!s) {
            return false;
        }
        const next=this.modeOrder.includes(mode)?mode:'inventory';
        s.mode=next;
        s.selected=0;
        this.RefreshCombatSlots();
        this.Render();
        if (notify) {
            window.CIFPlayerRPG?.OnHotbarModeChanged?.(next);
        }
        window.CIFPlayerRPG?.SetStatus?.(`Hotbar \u00b7 ${next}`);
        return true;
        }
    static CycleMode(){const s=this.current;
        if (!s) {
            return false;
        }
        const index=this.modeOrder.indexOf(s.mode);
        return this.SetMode(this.modeOrder[(index+1)%this.modeOrder.length]);
        }
    static RefreshCombatSlots(){
        const s=this.current;
        if (!s) {
            return;
        }
        const spells=window.CIFPlayerRPG?.GetSpellDescriptors?.()||[{id:'fireball',name:'Fireball',type:'spell',builtin:true}];
        const slots=Array(10).fill(null);
        slots[0]={id:'sword',kind:'Sword',name:'Sword',type:'weapon',builtin:true};
        let i=1;
            for(const spell of spells){if(i>=slots.length)break;
            slots[i++]={...spell,kind:spell.name||spell.kind||'Spell',type:'spell'};
            }
        s.combatSlots=slots;
    }

    static Render(){
        const s=this.current;
        if (!s?.hotbar) {
            return;
        }
        const slots=this.ActiveSlots();
        if(this.CreativeActive()) {
            s.modeLabel.textContent='CREATIVE · FLYING';
        } else if(s.mode==='combat') {
            const stats=window.CIFPlayerRPG?.CombatStats?.()||{};
            const hp=Number.isFinite(stats.health)&&Number.isFinite(stats.maxHealth)?` \u00b7 HP ${Math.max(0,Math.round(stats.health))}/${Math.max(0,Math.round(stats.maxHealth))}`:'';
            const atk=Number.isFinite(stats.attack)?` \u00b7 ATK ${stats.attack}`:'';
            const def=Number.isFinite(stats.defense)?` \u00b7 DEF ${stats.defense}`:'';
            const str=Number.isFinite(stats.strength)?` \u00b7 STR ${stats.strength}`:'';
            s.modeLabel.textContent=`COMBAT${hp}${atk}${def}${str}`;
        } else s.modeLabel.textContent='INVENTORY';
        s.hotbar.dataset.hotbarMode=this.HotbarMode();
        [...s.hotbar.querySelectorAll('.rpg-hotbar-slot')].forEach((node,i)=>{
            node.classList.toggle('selected',i===s.selected);
            const item=slots[i];
            node.classList.toggle('spell',item?.type==='spell');
            node.classList.toggle('weapon',item?.type==='weapon');
            node.classList.toggle('creative-block',item?.type==='block');
            const itemNode=node.querySelector('.rpg-hotbar-item');
            itemNode.textContent=item?.type==='block'?'':(item?.kind||item?.name||'');
            itemNode.style.backgroundColor=item?.type==='block'?`rgb(${item.r|0},${item.g|0},${item.b|0})`:'';
        });
    }

    static Select(index){const s=this.current;
        if (!s) {
            return false;
        }
        s.selected=Math.max(0,Math.min(9,Number(index)||0));
        this.Render();
        return true;
        }
    static CycleSelection(delta){const s=this.current;
        if (!s) {
            return false;
        }
        s.selected=(s.selected+(delta<0?-1:1)+10)%10;
        this.Render();
        return true;
        }
    static SelectedItem(){const s=this.current;
    return this.ActiveSlots()?.[s?.selected]||null;
    }

    static Pickup(item){
        const s=this.current;
        if (!s||!item) {
            return false;
        }
        let i=s.inventorySlots.findIndex(x=>!x);
         if (i<0) {
             i=s.selected;
         }
        if (s.inventorySlots[i]) {
            return false;
        }
        s.inventorySlots[i]={...item};
         this.Render();
         return true;
    }

    static ConsumeSelected(){
        const s=this.current;
        if (!s||s.mode!=='inventory') {
            return null;
        }
        const item=s.inventorySlots[s.selected];
            if (!item) {
                return null;
            }
            s.inventorySlots[s.selected]=null;
            this.Render();
            return item;
    }

    static DropSelected(){
        const s=this.current;
        if (!s||s.mode!=='inventory') {
            return false;
        }
        const item=this.ConsumeSelected();
        if (!item) {
            return false;
        }
        s.world?.SpawnDroppedItem?.(item);
        return true;
    }

    static Dispose(){this.current?.Dispose?.();
    }

    static _dispose(s){try{s.scene?.onBeforeRenderObservable?.remove(s.observer);
        }catch(_){}try{s.hotbar?.remove();
        }catch(_){}try{s.inventoryPanel?.remove();
        }catch(_){}if(this.current===s)this.current=null;
        }
}
const _inventoryInstall=CIPlayerInventory.Install.bind(CIPlayerInventory);
CIPlayerInventory.Install=function(opts){const r=_inventoryInstall(opts);
    r.Dispose=()=>CIPlayerInventory._dispose(r);
    return r;
    };
window.CIPlayerInventory=CIPlayerInventory;
