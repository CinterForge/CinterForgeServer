/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder combat subsystem: EFFECTS
 *
 * Purpose: Defines reusable spell/effect combat behavior consumed by the RPG runtime and specialized editors.
 * Ownership boundary: Combat modules act on supplied actors/scenes; orchestration remains in the OWB entry point and CIFPlayerRPG.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */



// apply dot to enemy
// apply dot to self
// apply slow
// apply speed boost