/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder NPC subsystem: NPCData
 *
 * Purpose: Provides NPC data, behavior, interaction, pooling, quests, or runtime support.
 * Ownership boundary: This module is consumed by the OWB scene and editors; it does not own the IFPlayer application lifecycle.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

import { SKILL_ICONS } from "../Combat/skills/SkillIcons.js";

// Top Level NPC Type Defaults
export const NPC_DATA = {
  guard: {
    id: "guard",
    name: "Guard",
    icon: SKILL_ICONS.guard,
    description: "A vigilant guard patrolling the area.",
    baseXP: 10,
    baseHealth: 30,
    combatLines: ["Stop right there!", "You've committed crimes against the realm!", "Time to face justice!"],
    greetingLines: ["Greetings citizen.", "Keep moving along.", "Everything in order?"],
    followerLines: ["I'll watch your back.", "Lead the way.", "Keeping an eye out."],
  },
  wolf: {
    id: "wolf",
    name: "Wolf",
    icon: SKILL_ICONS.wolf,
    description: "A fierce wolf that hunts in packs. Watch out for its powerful bite attacks.",
  },
};
