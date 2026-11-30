/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder rendering subsystem: materials
 *
 * Purpose: Configures a focused Babylon rendering concern for the OWB RPG runtime.
 * Ownership boundary: Rendering helpers configure supplied scenes/cameras and do not own IFPlayer application state or physical input.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// in charge of loading materials, and serving them from map "materialName"

// shared preview/runtime material helpers belong here.

let MATERIALS = {};

export function getMaterial(materialName) {
  return MATERIALS[materialName];
}
