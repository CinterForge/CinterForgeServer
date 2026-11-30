/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer player-combat controller, combat HUD, and wave debugger.
 *
 * Purpose
 * -------
 * Makes combat readable and observable. It owns player attack transactions,
 * target acquisition, the combat-only HUD, removal of dead mobs, and requesting
 * a replacement five-mob wave when the current wave has been cleared.
 *
 * Ownership boundary
 * ------------------
 * OpenRPG Health/Effect classes remain authoritative for HP, damage and death.
 * CIFPlayerRPG owns creation of OpenRPG enemies. This controller observes those
 * systems and presents their state; it does not create a parallel damage model.
 *
 * HUD contract
 * ------------
 * Combat mode shows player HP at upper-left and every living mob's HP at
 * upper-right. Health is represented as a progress bar with a light numeric HP
 * value. Editor buttons are hidden by CIFPlayerRPG/CSS while combat is active.
 */
class CIPlayerCombatController {
    static hud=null;
    static lastResult='READY';
    static lastAttack=null;
    static waveRespawnPending=false;

    static Player(){ return window.CIFPlayerRPG?.OpenRPGPlayer?.() || null;
     }
    static Scene(){ return window.CIFPlayerRPG?.manager?.activeScene || null;
     }
    static Enemies(){ return this.Scene()?.__cinterforgeOpenRPGEnemies || [];
     }
    static IsCombatMode(){ return window.CIPlayerInventory?.HotbarMode?.()==='combat';
     }
    static HealthValues(health){ const max=Math.max(1,Number(health?.maxHealth)||1);
        return {hp:Math.max(0,Number(health?.health)||0),max};
        }
    static ActorPosition(actor){ return actor?.getAbsolutePosition?.() || actor?.position || actor?.parent?.getAbsolutePosition?.() || actor?.parent?.position || null;
        }
    static PlayerOrigin(){ const carrier=window.CINTERFORGE_RPG_MOVEMENT_CONTEXT?.dummyAggregate?.transformNode;
        return carrier?.getAbsolutePosition?.() || carrier?.position || this.ActorPosition(this.Player());
        }
    static DistanceTo(target){ const a=this.PlayerOrigin(),b=this.ActorPosition(target);
        return a&&b ? BABYLON.Vector3.Distance(a,b) : NaN;
        }

    static EnsureHUD(){
        if (this.hud?.isConnected) {
            return this.hud;
        }
        // Keep combat instrumentation inside the RPG viewport.  A document-body
        // overlay covers CinterForge's Agents/World/inventory chrome and was both ugly
        // and misleading during debugging.  #rpg-runtime is the owned render surface.
        const host=document.getElementById('rpg-runtime');
         if (!host) {
             return null;
         }
        const hud=document.createElement('div');
         hud.id='ifplayer-combat-hud';
        hud.innerHTML='<section class="ifplayer-combat-player" data-combat-player></section><section class="ifplayer-combat-mobs" data-combat-mobs></section><div class="ifplayer-combat-result" data-combat-result></div>';
        host.appendChild(hud);
         this.hud=hud;
        if (!this._timer) {
            this._timer=setInterval(()=>this.UpdateHUD(),100);
        }
        return hud;
    }

    static BarHTML(name,health,kind='mob'){
        const {hp,max}=this.HealthValues(health),pct=Math.max(0,Math.min(100,hp/max*100));
        return `<div class="ifplayer-health ${kind}"><div class="ifplayer-health-name">${String(name||'Mob')}</div><div class="ifplayer-health-track"><div class="ifplayer-health-fill" style="width:${pct.toFixed(2)}%"></div><span>${Math.round(hp)}</span></div></div>`;
    }

    static RemoveDeadMobs(){
        const scene=this.Scene();
         if (!scene) {
             return;
         }
        const current=this.Enemies(),living=[];
        for(const enemy of current){
            if(enemy?.health?.isAlive && Number(enemy.health.health)>0){ living.push(enemy);
             continue;
             }
            if (enemy?.__cinterforgeRemovedAfterDeath) {
                continue;
            }
            enemy.__cinterforgeRemovedAfterDeath=true;
            try { clearInterval(enemy.interval);
             } catch (_) {
             }
            try { enemy.health?.healthBar?.dispose?.();
             } catch (_) {
             }
            try { enemy.setEnabled?.(false);
             enemy.dispose?.();
             } catch (_) {
             }
        }
        scene.__cinterforgeOpenRPGEnemies=living;
        if(current.length>0 && living.length===0 && !this.waveRespawnPending){
            this.waveRespawnPending=true;
            this.SetResult('WAVE CLEARED');
            setTimeout(()=>{
                this.waveRespawnPending=false;
                if (!this.Scene()||!this.IsCombatMode()) {
                    return;
                }
                window.CIFPlayerRPG?.SpawnCombatWave?.(5);
            },700);
        }
    }

    static OnWaveSpawned(enemies){ this.waveRespawnPending=false;
        this.SetResult(`WAVE \u00b7 ${enemies?.length||0} mobs`);
        this.UpdateHUD();
        }

    static UpdateHUD(){
        const hud=this.EnsureHUD();
         if (!hud) {
             return;
         }
        const active=this.IsCombatMode();
         hud.style.display=active?'block':'none';
         if (!active) {
             return;
         }
        this.RemoveDeadMobs();
        const player=this.Player(),enemies=this.Enemies().filter(e=>e?.health?.isAlive);
        hud.querySelector('[data-combat-player]').innerHTML=this.BarHTML('PLAYER',player?.health,'player');
        hud.querySelector('[data-combat-mobs]').innerHTML=enemies.map((enemy,i)=>this.BarHTML(enemy.metadata?.displayName||`Mob ${i+1}`,enemy.health,'mob')).join('');
        hud.querySelector('[data-combat-result]').textContent=this.lastResult;
    }

    static SetResult(text,detail=null){
        this.lastResult=String(text||'');
         this.UpdateHUD();
        window.CIFPlayerRPG?.SetStatus?.(`Combat \u00b7 ${this.lastResult}`);
        window.CIFPlayerRPG?.Log?.('info','Combat transaction',{result:this.lastResult,...(detail||{})});
    }

    static AcquireTarget(maxRange=35,minFacingDot=.55){
        const scene=this.Scene(),player=this.Player(),B=window.CINTERFORGE_RPG_BABYLON||window.BABYLON;
        const origin=this.PlayerOrigin(),camera=scene?.activeCamera;
            if (!scene||!player||!B||!origin||!camera) {
                return null;
            }
        let forward=camera.getForwardRay?.(1)?.direction?.clone?.();
         if (!forward) {
             return null;
         }
        forward.y=0;
         if (forward.lengthSquared()<=1e-8) {
             return null;
         }
         forward.normalize();
        let best=null,bestDistance=Infinity;
        for(const enemy of this.Enemies()){
            if (!enemy?.health?.isAlive) {
                continue;
            }
            const p=this.ActorPosition(enemy);
             if (!p) {
                 continue;
             }
            const delta=p.subtract(origin),distance=delta.length();
             if (distance>maxRange||distance<1e-6) {
                 continue;
             }
            const flat=new B.Vector3(delta.x,0,delta.z);
             if (flat.lengthSquared()<=1e-8) {
                 continue;
             }
             flat.normalize();
            if (B.Vector3.Dot(forward,flat)<minFacingDot) {
                continue;
            }
            if(distance<bestDistance){best=enemy;
            bestDistance=distance;
            }
        }
        if(best){ player.target=best;
         window.CIFPlayerRPG.combatTarget=best;
         }
        return best;
    }

    static async Attack(spellKey='quickSwing',label='Sword'){
        this.EnsureHUD();
        if(!this.IsCombatMode()){ this.SetResult('BLOCKED \u00b7 not in combat mode');
         return false;
         }
        const item=window.CIPlayerInventory?.SelectedItem?.();
            if(item?.type!=='weapon'){ this.SetResult(`BLOCKED \u00b7 ${label} requires weapon selected`);
            return false;
            }
        const runtime=await window.CIFPlayerRPG?.EnsureCombatRuntime?.(),player=this.Player();
        if(!runtime||!player?.health){ this.SetResult('BLOCKED \u00b7 combat runtime/player health unavailable');
            return false;
            }
        const action=runtime.SPELLS?.[spellKey];
            if(!action){ this.SetResult(`BLOCKED \u00b7 ${label} action unavailable`);
            return false;
            }
        const range=Math.max(1,Number(action.range)||35);
        let target=player.target?.health?.isAlive ? player.target : null;
        if (target && this.DistanceTo(target)>range) {
            target=null;
        }
        if (!target) {
            target=this.AcquireTarget(range,Math.max(.55,Number(action.facingThreshold)||0));
        }
        if(!target?.health){ this.SetResult(`MISS \u00b7 ${label} \u00b7 no target within ${range}`);
         return false;
         }
        const distance=this.DistanceTo(target),before=Number(target.health.health),max=Number(target.health.maxHealth)||before;
        this.lastAttack={label,target,before,max,distance,startedAt:performance.now()};
            this.SetResult(`ATTACK \u00b7 ${label} \u2192 ${target.metadata?.displayName||target.name||'Mob'}`,{label,distance,range,hpBefore:before});
        try { action.playVFX?.(player.health,target.health);
         } catch (_) {
         }
        for(const effect of (action.effects||[])) effect?.apply?.(target.health);
        setTimeout(()=>{ const after=Number(target.health.health),damage=Math.max(0,before-after);
            if(damage>0) this.SetResult(`HIT \u00b7 -${Math.round(damage)} HP`,{label,damage,hpBefore:before,hpAfter:after,distance,range});
            else this.SetResult('NO DAMAGE',{label,hpBefore:before,hpAfter:after,distance,range});
            this.UpdateHUD();
            },180);
        return true;
    }
}
window.CIPlayerCombatController=CIPlayerCombatController;
