/*
 * CINTERFORGE SOURCE HEADER — cf/ifserver/resources/Code/IFPlayer/Authoring/codeoss_extension/editor/StoryEditor.js
 * PURPOSE: Provides the StoryEditor integration within the existing Code-OSS extension and authenticated Terminal host bridge.
 * OWNERSHIP: Server owns this shared extension; native Terminal, WebApp and IFPlayer consume it.
 * STARTUP: Called or loaded by the existing lifecycle/entry point; no
 *          hidden dependency provisioning or alternate VM is allowed.
 * SHUTDOWN: Release only resources explicitly owned by this component.
 * CALLERS: Preserve existing APIs, filenames, CLI flags and data formats.
 * KEY CLASSES / METHODS:
 *   findStorySource: Locate find story source for this module.
 * MAINTENANCE: Keep generated outputs in sibling Builds or the actual
 * Steam library; do not change Lagomorph timings, user assets or guest
 * readiness without tracing their real callers and failure boundaries.
*/
/* CinterForge Code - OSS classic front-end script. ASCII source only. */
(function (C) {
    'use strict';

    const vscode = C.vscode;
    const missing = error => error?.code === 'FileNotFound';

    async function statIfPresent(fileSystem, uri) {
        try { return await fileSystem.stat(uri); }
        catch (error) { if (missing(error)) return null; throw error; }
    }

    // Breadth-first discovery through the active filesystem, not a guessed disk path.
    async function findStorySource(fileSystem, rootPath) {
        const root = vscode.Uri.parse(`cinterforge:${rootPath}`);
        const info = await statIfPresent(fileSystem, root);
        if (!info || info.type !== vscode.FileType.Directory) return null;
        const queue = [root];
        while (queue.length) {
            const directory = queue.shift();
            let entries;
            try { entries = await fileSystem.readDirectory(directory); }
            catch (error) { if (missing(error)) continue; throw error; }
            for (const [name, type] of [...entries].sort((a,b) => a[0].localeCompare(b[0]))) {
                const child = vscode.Uri.joinPath(directory, name);
                if (type === vscode.FileType.Directory) queue.push(child);
                else if (type === vscode.FileType.File && /\.(?:ni|zil|inf)$/i.test(name)) return child;
            }
        }
        return null;
    }

    // Used by the actual extension startup and project switch. Never close a
    // dirty document, and never interpret an unavailable server as a missing file.
    async function restoreStoryEditor(fileSystem, {candidates, roots}) {
        const editor = vscode.window.activeTextEditor;
        if (editor?.document?.uri?.scheme === 'cinterforge' && !editor.document.isDirty) {
            const uri = editor.document.uri;
            if (!await statIfPresent(fileSystem, uri) && vscode.window.activeTextEditor === editor && !editor.document.isDirty) {
                await vscode.commands.executeCommand('workbench.action.closeActiveEditor');
            }
        }
        let storyUri = null;
        for (const candidate of candidates) {
            const uri = vscode.Uri.parse(`cinterforge:${candidate}`);
            const info = await statIfPresent(fileSystem, uri);
            if (info?.type === vscode.FileType.File) { storyUri = uri; break; }
        }
        if (!storyUri) {
            for (const root of roots) {
                storyUri = await findStorySource(fileSystem, root);
                if (storyUri) break;
            }
        }
        if (!storyUri) throw new Error('Project contains no active Inform or ZIL source file');
        const document = await vscode.workspace.openTextDocument(storyUri);
        await vscode.window.showTextDocument(document, {preview:false, preserveFocus:false});
        return storyUri;
    }

    C.findStorySource = findStorySource;
    C.restoreStoryEditor = restoreStoryEditor;
})(globalThis.CinterForgeCode);
