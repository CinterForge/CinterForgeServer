/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder combat subsystem: SPELLS
 *
 * Purpose: Defines reusable spell/effect combat behavior consumed by the RPG runtime and specialized editors.
 * Ownership boundary: Combat modules act on supplied actors/scenes; orchestration remains in the OWB entry point and CIFPlayerRPG.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

import { Spell } from './spell.js';
import { Effect } from './effect.js';

import { SlashEffect } from './visual/SlashEffect.js';
// let heal = new Spell("Heal", [new Effect("heal", 15)], "healAnimation", "healVFX");

export var SPELLS = {
    fireball: new Spell("Fireball", [new Effect("damage", 8)], "fireballAnimation", "fireballVFX", 200),
    quickSwing: new Spell("Quick Swing", [new Effect("damage", 2)], "fireballAnimation", SlashEffect, 35),
    heavySwing: new Spell("Heavy Swing", [new Effect("damage", 10)], "fireballAnimation", SlashEffect, 45)
}


