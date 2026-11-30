/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIPlayerInteraction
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
// CIPlayerInteraction
// Center-screen targeting and world actions. No DOM input listeners live here.
class CIPlayerInteraction {
    static current=null;
    static Install({scene,world}={}){
        this.current?.Dispose?.();
        if (!scene) {
            throw new Error('[ifplayer-rpg] interaction requires scene');
        }
        const BABYLON=window.CINTERFORGE_RPG_BABYLON;
            if (!BABYLON) {
                throw new Error('[ifplayer-rpg] interaction requires shared Babylon 9.26.1');
            }
        const host=document.getElementById('rpg-runtime')||document.getElementById('rpg-browser');
        const label=document.createElement('div');
            label.id='rpg-target-label';
            label.textContent='';
            host?.appendChild(label);
        const s={scene,world,label,consumed:{},target:null};
        const read=a=>Number(window.CINTERFORGE_RPG_INPUT_STATE?.actionSerials?.[a])||0;
        const consume=(a,fn)=>{const n=read(a);
        if (n<=(s.consumed[a]||0)) {
            return;
        }
        s.consumed[a]=n;
        fn?.();
        };
        const observer=scene.onBeforeRenderObservable.add(()=>{
            s.target=this.Target(scene);
             this.RenderTarget(s);
            if(window.CIPlayerInventory?.HotbarMode?.()==='combat') {
                const record=this.CombatRecord(s.target?.pickedMesh);
                if (record) {
                    window.CIFPlayerRPG?.SetCombatTarget?.(record);
                }
                else window.CIFPlayerRPG?.ClearCombatTarget?.();
            }
            consume('pick',()=>this.Pick(s));
            consume('use',()=>this.Use(s));
            consume('secondary_action',()=>this.Use(s));
            consume('interact',()=>this.Use(s));
            consume('primary_action',()=>this.Attack(s));
        });
        s.observer=observer;
            s.Dispose=()=>{try{scene.onBeforeRenderObservable.remove(observer);
            }catch(_){}try{label.remove();
            }catch(_){}if(this.current===s)this.current=null;
            };
        this.current=s;
        window.CINTERFORGE_RPG_WORLD_INTERACTION=s;
        return s;
    }

    static IsGameplayTarget(mesh){
        if (!mesh?.isPickable || mesh.isVisible===false || Number(mesh.visibility)===0) {
            return false;
        }
        const name=String(mesh.name||'').toLowerCase();
        if (name.startsWith('cinterforge-rpg-viewmodel')) {
            return false;
        }
        if (name.includes('dummyphysicsroot')||name.includes('physicsroot')||name.includes('collider')||name.includes('helper')) {
            return false;
        }
        const player=window.CINTERFORGE_RPG_MOVEMENT_CONTEXT?.player||window.CINTERFORGE_RPG_MOVEMENT_CONTEXT?.character||null;
        for(let node=mesh;node;node=node.parent){if(node===player)return false;
        }
        return true;
    }

    static Target(scene){
        const camera=scene.activeCamera;
        if (!camera) {
            return null;
        }
        try{
            const ray=camera.getForwardRay?.(115)||null;
            if (!ray) {
                return null;
            }
            const hit=scene.pickWithRay?.(ray,m=>this.IsGameplayTarget(m));
            // Doors in the regression house are deliberately inset into the same
            // wall plane as the facade. Babylon can therefore report the wall a
            // few world units before the door even with the crosshair visibly on
            // the doorway. Give an interactable door a very small depth tolerance
            // without allowing interaction through arbitrary walls.
            const doorHit=scene.pickWithRay?.(ray,m=>this.IsGameplayTarget(m)&&!!m.metadata?.regressionDoor);
            if (doorHit?.hit && (!hit?.hit || Number(doorHit.distance)<=Number(hit.distance)+8)) {
                return doorHit;
            }
            return hit?.hit?hit:null;
        }catch(_){return null;
        }
    }

    static CombatRecord(mesh){
        for(let node=mesh;node;node=node.parent){
            if (node?.health) {
                return node;
            }
        }
        return null;
    }

    static GameplayLabel(mesh){
        if (!mesh) {
            return '';
        }
        const combat=this.CombatRecord(mesh);
         if (combat?.name) {
             return String(combat.name);
         }
        if (mesh.metadata?.regressionDoor) {
            return 'Door';
        }
        if (mesh.metadata?.pickupKind) {
            return String(mesh.metadata.pickupKind);
        }
        if (mesh.metadata?.regressionLabel) {
            return String(mesh.metadata.regressionLabel);
        }
        if (mesh.metadata?.displayName) {
            return String(mesh.metadata.displayName);
        }
        return '';
    }

    static RenderTarget(s){
        const m=s.target?.pickedMesh,label=this.GameplayLabel(m);
        s.label.textContent=label?(m?.metadata?.regressionDoor?`${label} \u00b7 Right-click / Shift / G`:label):'';
    }

    static Pick(s){
        const mesh=s.target?.pickedMesh||null,label=this.GameplayLabel(mesh);
        const combat=this.CombatRecord(mesh);
        if (combat) {
            window.CIFPlayerRPG?.SetCombatTarget?.(combat);
        }
        else if(window.CIPlayerInventory?.HotbarMode?.()==='combat') window.CIFPlayerRPG?.ClearCombatTarget?.();
        window.CIFPlayerRPG?.SetStatus?.(mesh?(label?`Target ${label}`:'Target'):'No target');
        return !!mesh;
    }

    static Use(s){
        const item=window.CIPlayerInventory?.SelectedItem?.();
        if(item){
            if(s.target?.hit && s.world?.PlaceItem?.(item,s.target)){window.CIPlayerInventory?.ConsumeSelected?.();
                return true;
                }
            if(!s.target?.hit && s.world?.ThrowItem?.(item)){window.CIPlayerInventory?.ConsumeSelected?.();
            return true;
            }
            return false;
        }
        const mesh=s.target?.pickedMesh;
        const used=!!s.world?.UseTarget?.(s.target);
        if (used) {
            return true;
        }
        if (mesh?.metadata?.regressionDoor) {
            return !!s.world?.ToggleDoor?.(mesh);
        }
        return false;
    }

    static Attack(s){
        if (window.CIPlayerInventory?.HotbarMode?.()==='combat') {
            return true;
        }
        const mesh=s.target?.pickedMesh,label=this.GameplayLabel(mesh);
        s.world?.AttackTarget?.(s.target);
        window.CIFPlayerRPG?.SetStatus?.(mesh?(label?`Build \u00b7 attack ${label}`:'Build \u00b7 attack target'):'Build \u00b7 attack');
    }
}
window.CIPlayerInteraction=CIPlayerInteraction;
