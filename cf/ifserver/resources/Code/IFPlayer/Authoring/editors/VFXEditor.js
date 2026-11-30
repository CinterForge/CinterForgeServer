/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder VFXEditor editor
 *
 * Purpose: Implements the specialized authoring UI and preview behavior for this editor.
 * Ownership boundary: The editor consumes the shared OWB runtime; it must not become a second owner of IFPlayer navigation or application input.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// VFX Editor preset helpers. Orb/shader authoring is retained as the first VFX
// authoring surface rather than exposed as a separate "Ball Editor".
export function serializeVFXPreset(preset) {
    const versionedPreset = {
        version: 1,
        ...preset
    };

    return JSON.stringify(
        versionedPreset,
        null,
        2
    );
}

export function downloadVFXPreset(
    preset,
    filename = 'vfx-preset.json'
) {
    const serializedPreset = serializeVFXPreset(preset);

    const blob = new Blob(
        [serializedPreset],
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