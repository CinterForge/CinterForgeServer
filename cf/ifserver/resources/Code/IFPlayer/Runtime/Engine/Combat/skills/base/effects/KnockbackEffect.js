/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder skill subsystem: KnockbackEffect
 *
 * Purpose: Defines or presents reusable combat-skill behavior for OWB gameplay and editors.
 * Ownership boundary: Skill definitions/effects remain reusable data/runtime components; scene and input ownership stay with IFPlayer/OWB orchestration.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

import BaseEffect from './BaseEffect.js';

class KnockbackEffect extends BaseEffect {
    constructor(force) {
        super({
            type: 'knockback',
            value: force
        });
    }

    async apply(caster, target) {
        if (!target.parent || !caster.parent) return;

        const direction = target.parent.position.subtract(caster.parent.position);
        direction.normalize();
        direction.scaleInPlace(this.value);

        // Apply impulse using physics
        if (target.parent.physicsImpostor) {
            target.parent.physicsImpostor.applyImpulse(
                direction,
                target.parent.getAbsolutePosition()
            );
        }
    }
}

export default KnockbackEffect; 