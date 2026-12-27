/*
 * CINTERFORGE SOURCE HEADER — cf/ifserver/resources/Code/IFPlayer/Authoring/codeoss_extension/editor/ThemeManager.js
 * PURPOSE: Provides the ThemeManager integration within the existing Code-OSS extension and authenticated Terminal host bridge.
 * OWNERSHIP: Server owns this shared extension; native Terminal, WebApp and IFPlayer consume it.
 * STARTUP: Called or loaded by the existing lifecycle/entry point; no
 *          hidden dependency provisioning or alternate VM is allowed.
 * SHUTDOWN: Release only resources explicitly owned by this component.
 * CALLERS: Preserve existing APIs, filenames, CLI flags and data formats.
 * KEY CLASSES / METHODS:
 *   applyIFPlayerTheme: Handle apply ifplayer theme through this component's established interfaces.
 * MAINTENANCE: Keep generated outputs in sibling Builds or the actual
 * Steam library; do not change Lagomorph timings, user assets or guest
 * readiness without tracing their real callers and failure boundaries.
*/
/* CinterForge Code - OSS classic front-end script. ASCII source only. */
(function (C) {
    'use strict';

    // Applies the host-owned IFPlayer light/dark state to Code-OSS. This helper only
    // changes Code's configured color theme; synchronization, startup handshakes, and
    // BroadcastChannel lifetime remain owned by activation so there is one authority.
    const vscode = C.vscode;

    // Translate IFPlayer's boolean theme state into Code-OSS's concrete built-in theme.
    // Avoid writing configuration when it already matches to prevent unnecessary
    // workbench theme churn and configuration events.
    async function applyIFPlayerTheme(dark, preferredId) {
        const config = vscode.workspace.getConfiguration('workbench');
        const current = String(config.get('colorTheme') || '');
        const themes = vscode.extensions.all.flatMap(extension =>
            (extension.packageJSON?.contributes?.themes || []).map(theme => ({...theme,
                extensionId: extension.id, settingsId: theme.id || theme.label})));
        const mode = theme => dark ? ['vs-dark','hc-black'].includes(theme.uiTheme) : ['vs','hc-light'].includes(theme.uiTheme);
        const selected = themes.find(theme => theme.settingsId === current);
        const kind = vscode.window.activeColorTheme.kind;
        const actualDark = kind === vscode.ColorThemeKind.Dark || kind === vscode.ColorThemeKind.HighContrast;
        // Preserve a real user-selected theme, including the existing Inform theme.
        if (selected && mode(selected) && actualDark === dark) return;
        const inform = theme => /inform/i.test(String(theme.extensionId)+' '+String(theme.settingsId));
        const preferred = themes.find(theme => theme.settingsId === preferredId && mode(theme)) ||
            (selected && inform(selected) ? themes.find(theme => inform(theme) && mode(theme)) : null);
        const suffix = dark ? '/dark_modern.json' : '/light_modern.json';
        const stock = themes.find(theme => theme.extensionId === 'vscode.theme-defaults' && String(theme.path || '').endsWith(suffix));
        const desired = preferred || (selected && mode(selected) ? selected : stock) || themes.find(theme => mode(theme));
        if (!desired?.settingsId || String(desired.settingsId).startsWith('%')) throw new Error('No registered '+(dark?'dark':'light')+' Code-OSS theme');
        if (current !== desired.settingsId || actualDark !== dark) {
            await config.update('colorTheme', desired.settingsId, vscode.ConfigurationTarget.Global);
        }
    }

    C.applyIFPlayerTheme = applyIFPlayerTheme;
})(globalThis.CinterForgeCode);
