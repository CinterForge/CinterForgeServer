/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder ProjectileEditor editor
 *
 * Purpose: Implements the specialized authoring UI and preview behavior for this editor.
 * Ownership boundary: The editor consumes the shared OWB runtime; it must not become a second owner of IFPlayer navigation or application input.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// Shared Projectile Editor export helpers.
export function downloadProjectilePreset(
    preset,
    filename = 'projectile-preset.json'
) {
    const presetJson = JSON.stringify(preset, null, 2);

    const blob = new Blob(
        [presetJson],
        {
            type: 'application/json'
        }
    );

    const url = URL.createObjectURL(blob);

    const downloadLink = document.createElement('a');
    downloadLink.href = url;
    downloadLink.download = filename;
    downloadLink.click();

    setTimeout(() => {
        URL.revokeObjectURL(url);
    }, 0);
}