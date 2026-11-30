/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder skill subsystem: BaseEffect
 *
 * Purpose: Defines or presents reusable combat-skill behavior for OWB gameplay and editors.
 * Ownership boundary: Skill definitions/effects remain reusable data/runtime components; scene and input ownership stay with IFPlayer/OWB orchestration.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

class BaseEffect {
    constructor(config) {
        this.type = config.type;
        this.value = config.value;
        this.duration = config.duration || 0;
        this.tickRate = config.tickRate || 1000;
        this.lastTickTime = 0;
    }

    async apply(caster, target) {
        // Base implementation
    }

    async tick(target) {
        // Base tick implementation for DoT/HoT effects
    }
}

export default BaseEffect; 