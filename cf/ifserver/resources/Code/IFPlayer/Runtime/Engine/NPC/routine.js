/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder NPC subsystem: routine
 *
 * Purpose: Provides NPC data, behavior, interaction, pooling, quests, or runtime support.
 * Ownership boundary: This module is consumed by the OWB scene and editors; it does not own the IFPlayer application lifecycle.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// specifiy paths to travel, and time for da
// [time, position]

// specify what to do when the enemy sees the player
// voice line, talk(conversation), or attack
export const onPlayerSpotted = {
  hostile: { action: "attack", voiceLine: "Found you!" },
  neutral: { action: "talk", conversation: "greeting" },
  friendly: { action: "talk", conversation: "friendly" },
};


