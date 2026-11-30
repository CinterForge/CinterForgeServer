/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder skill subsystem: HealEffect
 *
 * Purpose: Defines or presents reusable combat-skill behavior for OWB gameplay and editors.
 * Ownership boundary: Skill definitions/effects remain reusable data/runtime components; scene and input ownership stay with IFPlayer/OWB orchestration.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

import BaseEffect from './BaseEffect.js';

class HealEffect extends BaseEffect {
    constructor(healAmount) {
        super({
            type: 'heal',
            value: healAmount
        });
    }

    async apply(caster, target) {
        target.health.heal(this.value);
        
        // Create heal popup in green
        if (DMGPOP && DMGPOP.createDamagePopup) {
            DMGPOP.createDamagePopup(target.parent, this.value, "#00ff00");
        }
    }
}

export default HealEffect; 