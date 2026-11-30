/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder skill subsystem: BurnEffect
 *
 * Purpose: Defines or presents reusable combat-skill behavior for OWB gameplay and editors.
 * Ownership boundary: Skill definitions/effects remain reusable data/runtime components; scene and input ownership stay with IFPlayer/OWB orchestration.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

import BaseEffect from './BaseEffect.js';

class BurnEffect extends BaseEffect {
    constructor(damagePerTick, duration) {
        super({
            type: 'burn',
            value: damagePerTick,
            duration: duration * 1000, // Convert to milliseconds
            tickRate: 1000
        });
    }

    async apply(caster, target) {
        // Apply initial burn
        const burnEffect = {
            damage: this.value,
            remainingDuration: this.duration,
            lastTickTime: Date.now(),
            tickRate: this.tickRate
        };

        // Store burn effect on target
        if (!target.activeEffects) target.activeEffects = [];
        target.activeEffects.push(burnEffect);

        // Start burn tick
        this.startBurnTick(target, burnEffect);
    }

    startBurnTick(target, burnEffect) {
        const tickInterval = setInterval(() => {
            const now = Date.now();
            burnEffect.remainingDuration -= (now - burnEffect.lastTickTime);
            
            if (burnEffect.remainingDuration <= 0) {
                clearInterval(tickInterval);
                target.activeEffects = target.activeEffects.filter(e => e !== burnEffect);
                return;
            }

            target.health.takeDamage(burnEffect.damage);
            if (DMGPOP && DMGPOP.createDamagePopup) {
                DMGPOP.createDamagePopup(target.parent, burnEffect.damage, "#ff4400");
            }

            burnEffect.lastTickTime = now;
        }, burnEffect.tickRate);
    }
}

export default BurnEffect; 