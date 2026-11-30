/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder character subsystem: armor
 *
 * Purpose: Provides character-specific runtime behavior used by the OWB RPG scene and its retained editors.
 * Ownership boundary: Keep model/animation/health responsibilities local to the character subsystem and preserve IFPlayer as the physical-input owner.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

