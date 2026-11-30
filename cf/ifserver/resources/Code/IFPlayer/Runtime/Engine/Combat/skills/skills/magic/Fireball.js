/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder skill subsystem: Fireball
 *
 * Purpose: Defines or presents reusable combat-skill behavior for OWB gameplay and editors.
 * Ownership boundary: Skill definitions/effects remain reusable data/runtime components; scene and input ownership stay with IFPlayer/OWB orchestration.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

import Skill from '../../base/Skill.js';
import DamageEffect from '../../base/effects/DamageEffect.js';
import BurnEffect from '../../base/effects/BurnEffect.js';

class Fireball extends Skill {
    constructor() {
        super({
            id: 'fireball',
            name: 'Fireball',
            type: 'magic',
            effects: [
                new DamageEffect(20),
                new BurnEffect(5, 3) // 5 damage per tick for 3 ticks
            ],
            cooldown: 1000,
            range: 200,
            animation: 'castFireball',
            vfx: 'fireballVFX',
            requirements: {
                mana: 25
            }
        });
    }

    // Override VFX method for custom projectile behavior
    async playVFX(caster, target) {
        const projectile = VFX['fireBall'].clone();
        // Custom projectile logic here
    }
}

export default Fireball; 