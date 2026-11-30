/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder NPC subsystem: CustomNPCData
 *
 * Purpose: Provides NPC data, behavior, interaction, pooling, quests, or runtime support.
 * Ownership boundary: This module is consumed by the OWB scene and editors; it does not own the IFPlayer application lifecycle.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// Move this to a new file
// Custom NPCS that override default npc settings
export const CUSTOM_NPC_CONFIGS = {
  elite_guard_captain: {
    baseType: "guard",
    name: "Captain Johnson",
    baseXP: 50,
    baseHealth: 200,
    combatLines: ["You dare challenge the captain?!", "Guards, to arms!"],
    // Only need to specify what's different from base type
  },
};
