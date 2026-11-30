/*
 * CINTERFORGE MODULE PURPOSE
 * Central command dispatcher for IFPlayer Project commands.
 *
 * The Project File menu and the top toolbar are command surfaces only. They
 * dispatch here so Save/Sync/Build/Play/Quit (and menu-only commands) have one
 * implementation and cannot drift apart.
 */
class CIFCommands {
    static async Dispatch(command) {
        const name = String(command || '').trim();
        const handlers = {
            'new-story': () => this.NewStory(),
            'new-room': () => this.NewRoom(),
            'new-entity': () => this.NewEntity(),
            'import-asset': () => this.ImportAsset(),
            'pretty-print': () => this.PrettyPrint(),
            'load-story': () => this.OpenStory(),
            'push-assets': () => this.PushAssets(),
            'pull-assets': () => this.PullAssets(),
            'sync': () => this.Sync(),
            'solve': () => this.Solve(),
            'generate-cards': () => this.GenerateCards(),
            'save': () => this.Save(),
            'save-world': () => this.Save(),
            'build-story': () => this.Build(),
            'test': () => this.Test(),
            'play': () => this.Play(),
            'quit': () => this.Quit()
        };
        const handler = handlers[name];
        if (!handler) {
            console.warn('[CinterForge command] unknown command', name);
            return false;
        }
        try {
            await handler();
            return true;
        }
        catch (error) {
            console.error(`[CinterForge command] ${name} failed`, error);
            setLiveIndicator(`${name} failed: ${error.message || error}`);
            return false;
        }
    }

    static SendCodeCommand(type, payload = {}) {
        if (typeof BroadcastChannel !== 'function') {
            return false;
        }
        const channel = new BroadcastChannel('cinterforge-ifplayer-code-ui');
        channel.postMessage({ type, source: 'cinterforge-command-dispatch', ...(payload || {}) });
        channel.close();
        return true;
    }

    static NewStory() {
        if (!this.SendCodeCommand('new-story')) {
            setLiveIndicator('New Story requires the Project editor.');
        }
    }

    static NewRoom() {
        console.info('[CinterForge command] New Room handler not implemented yet');
        setLiveIndicator('New Room is not implemented yet.');
    }

    static NewEntity() {
        console.info('[CinterForge command] New Entity handler not implemented yet');
        setLiveIndicator('New Entity is not implemented yet.');
    }

    static ImportAsset() {
        console.info('[CinterForge command] Import Asset handler not implemented yet');
        setLiveIndicator('Import Asset is not implemented yet.');
    }

    static OpenStory() {
        CIFLobby.showProjectLoadScreen();
    }

    static PrettyPrint() {
        if (!this.SendCodeCommand('pretty-print')) {
            setLiveIndicator('Pretty Print requires the Project editor.');
        }
    }

    static async Save() {
        console.log('[IFPlayer] Save command -> repository save');
        setLiveIndicator('Saving World to repository\u2026');
        if (!window.CIFWorldRepository?.Save) {
            throw new Error('CIF World repository boundary unavailable');
        }
        await window.CIFWorldRepository.Save();
    }

    static async Sync() {
        await CIFAssetBrowser.SyncSavedAssets();
    }

    static async PushAssets() {
        // Push is an IFPlayer asset operation, not Setup. The Project terminal is
        // only its live output surface; it never launches Cinter or a shell command.
        const projectTab = ifGetElementById('code-tab');
        if (projectTab) {
            projectTab.click();
        }
        if (!this.SendCodeCommand('asset-task-terminal-open', { title: 'Push Assets' })) {
            throw new Error('Push Assets requires the Project terminal.');
        }
        setLiveIndicator('Push Assets started · see Project Terminal');
        const payload = await CIFRuntime.streamAssetCommand(
            { operation: 'asset-push' },
            row => {
                const text = String(row?.output || row?.message || '').trim();
                if (text) {
                    this.SendCodeCommand('asset-task-terminal-write', { title: 'Push Assets', text });
                }
            }
        );
        const upload = payload?.result?.upload || {};
        const files = Number(upload.files || 0);
        this.SendCodeCommand('asset-task-terminal-write', {
            title: 'Push Assets',
            text: files > 0 ? `Push Assets complete · ${files} files` : 'Push Assets complete'
        });
        setLiveIndicator(files > 0 ? `Push Assets complete · ${files} files` : 'Push Assets complete');
    }

    static async RefreshPulledWorldData() {
        // Pull replaces authored WorldData on disk while this browser remains alive.
        // Refresh the existing project surfaces in place so the Project terminal and
        // its streaming command connection remain attached. A document reload here
        // destroys the Code/terminal bridge and abandons the visible pull stream.
        const activeGame = String(activeGameKey?.() || '').trim();
        const previousStageMode = String(stageMode || 'graph');

        if (!window.CIFWorld?.LoadAuthoring) {
            throw new Error('Canonical CIFWorld authoring boundary unavailable after Pull');
        }

        // Force every story represented by this project back through the canonical
        // WorldData loader. LoadAuthoring(force=true) replaces CIFWorld's cached
        // authority and worldDataByGame with the newly pulled files.
        const storyEntries = typeof CIFWorldStore?.storyEntries === 'function'
            ? CIFWorldStore.storyEntries()
            : (activeGame ? [[activeGame, activeGame]] : []);
        for (const [game] of storyEntries) {
            await window.CIFWorld.LoadAuthoring(String(game), true);
        }

        // Spatial state has its own joined cache; rebuild it only after all story
        // WorldData authorities above have been replaced.
        if (window.CIFWorldSpatial?.Load) {
            await window.CIFWorldSpatial.Load(true);
        }

        // Re-read the visible World Browser panel from the new canonical cache.
        if (typeof renderPropertyPanel === 'function') {
            renderPropertyPanel();
        }

        // Graph is a browser-owned presentation. Refresh it in place rather than
        // reloading the document (which would destroy the Project terminal).
        if (typeof refreshMajorSurfaces === 'function') {
            await refreshMajorSurfaces(Number(window.CINTERFORGE_IF_LOCAL_WORLD_REVISION || 0), false);
        }

        // Map and Test share the one Babylon world. An explicit Pull is a project
        // replacement boundary, so rebuild that resident world once from the newly
        // loaded CIFWorld, then restore whichever presentation was active.
        if (typeof CIFPlayerMap !== 'undefined' && CIFPlayerMap?.reloadGltf) {
            await CIFPlayerMap.reloadGltf();
            if (previousStageMode === 'rpg') {
                await window.CIFPlayerRPG?.Activate?.();
                if (typeof CIFMapRuntime !== 'undefined') CIFMapRuntime.ApplyLiveWorldMode('test');
            } else {
                if (typeof CIFMapRuntime !== 'undefined') CIFMapRuntime.ApplyLiveWorldMode('map');
            }
        }

        console.info('[ifplayer pull] WorldData applied in place', {
            activeGame,
            stageMode: previousStageMode
        });
    }

    static async PullAssets() {
        // Pull is symmetrical with Push. The IFPlayer server owns the Cloudflare
        // operation; the Project terminal is the live progress surface and must
        // remain attached for the entire background job.
        const projectTab = ifGetElementById('code-tab');
        if (projectTab) {
            projectTab.click();
        }
        if (!this.SendCodeCommand('asset-task-terminal-open', { title: 'Pull Assets' })) {
            throw new Error('Pull Assets requires the Project terminal.');
        }
        setLiveIndicator('Pull Assets started · see Project Terminal');
        let worldDataRefreshPromise = null;
        const payload = await CIFRuntime.streamAssetCommand(
            { operation: 'asset-pull' },
            row => {
                const text = String(row?.output || row?.message || '').trim();
                if (text) {
                    this.SendCodeCommand('asset-task-terminal-write', { title: 'Pull Assets', text });
                }

                // WorldData arrives before the large shared-asset reconciliation.
                // Apply it to the live project immediately, but DO NOT reload the
                // browser document: doing so kills this terminal/stream connection.
                const worldDataReceived = Number(row?.world_data_received || 0);
                if (worldDataReceived > 0 && !worldDataRefreshPromise) {
                    const refreshMessage = `WorldData changed · refreshing Project UI, Map, and Test from local data`;
                    this.SendCodeCommand('asset-task-terminal-write', {
                        title: 'Pull Assets',
                        text: refreshMessage
                    });
                    setLiveIndicator(refreshMessage);
                    worldDataRefreshPromise = this.RefreshPulledWorldData().catch(error => {
                        console.error('[ifplayer pull] WorldData in-place refresh failed', error);
                        throw error;
                    });
                }
            }
        );

        // If WorldData refresh began while asset progress continued streaming, wait
        // for it before reporting the command complete. The terminal remains alive
        // throughout because the browser document was never replaced.
        if (worldDataRefreshPromise) {
            await worldDataRefreshPromise;
        }

        const result = payload?.result || {};
        const added = Number(result.added || 0);
        const changed = Number(result.changed || 0);
        const worldDataChanges = Array.isArray(result?.world_data?.changes)
            ? result.world_data.changes
            : [];
        const worldDataReceived = worldDataChanges.filter(
            row => String(row?.direction || '') === 'incoming'
        ).length;

        // Defensive fallback for command implementations that report WorldData only
        // in the final result rather than on the streaming completion row.
        if (worldDataReceived > 0 && !worldDataRefreshPromise) {
            await this.RefreshPulledWorldData();
        }

        const summary = `Pull Assets complete · ${added} added · ${changed} changed · ${worldDataReceived} WorldData received`;
        this.SendCodeCommand('asset-task-terminal-write', { title: 'Pull Assets', text: summary });
        setLiveIndicator(summary);
    }

    static async Solve() {
        await CIFAgents.setRunMode('play');
    }

    static async GenerateCards() {
        await CIFAgents.generateAllCards();
    }

    static RefreshBuildButton() {
        const projectWorldStillPreparing = typeof CIFLobby !== 'undefined'
            && !!CIFLobby.backgroundLiveWorldPreparationPromise;
        const worldReady = this.buildWorldReady === true
            && !projectWorldStillPreparing;
        const authoringOffline = document.documentElement.dataset.authoringServer === 'offline';
        const waitingTitle = 'Waiting for Map/Test scene to finish loading';

        // Test and Push require the resident authored world. Map and Pull do not:
        // Map is itself the entry point that loads/prepares CIFWorld for first view,
        // and Pull is the recovery operation that restores missing WorldData/assets.
        // Gating either operation on world readiness deadlocks a fresh consumer.
        const worldGatedButtons = [
            ifGetElementById('test-local'),
            ifGetElementById('asset-push-button')
        ];
        for (const button of worldGatedButtons) {
            if (!button) {
                continue;
            }
            button.disabled = authoringOffline || !worldReady;
            if (!worldReady) {
                button.title = waitingTitle;
            }
            else if (authoringOffline) {
                button.title = 'Requires the CinterForge authoring server';
            }
            else {
                button.removeAttribute('title');
            }
        }

        const recoveryButtons = [
            ifGetElementById('map-tab'),
            ifGetElementById('asset-pull-button')
        ];
        for (const button of recoveryButtons) {
            if (!button) {
                continue;
            }
            button.disabled = authoringOffline;
            if (authoringOffline) {
                button.title = 'Requires the CinterForge authoring server';
            }
            else {
                button.removeAttribute('title');
            }
        }

        const buildButton = ifGetElementById('build-story');
        if (!buildButton) {
            return;
        }

        const buildBusy = this.buildInProgress === true;
        // Build compiles Project Source and does not require the resident Map/Test
        // presentation to be ready.  Spatial commands remain world-gated above.
        buildButton.disabled = authoringOffline || buildBusy;
        if (buildBusy) {
            buildButton.setAttribute('aria-busy', 'true');
            buildButton.title = 'Build in progress';
            return;
        }

        buildButton.removeAttribute('aria-busy');
        if (authoringOffline) {
            buildButton.title = 'Requires the CinterForge authoring server';
            return;
        }
        buildButton.removeAttribute('title');
    }

    static SetBuildBusy(building) {
        this.buildInProgress = building === true;
        this.RefreshBuildButton();
    }

    static SetBuildWorldReady(ready) {
        this.buildWorldReady = ready === true;
        this.RefreshBuildButton();
    }

    static async Build() {
        if (this.buildInProgress === true) {
            return;
        }

        // Build is local-only. Push is the sole publication boundary, so Build
        // must never synchronize or publish assets before compiling the project.
        this.SetBuildBusy(true);
        let buildOwnedByProjectEditor = false;
        try {
            const codeTab = ifGetElementById('code-tab');
            if (codeTab) {
                codeTab.click();
            }
            const base = String(window.CINTERFORGE_IF_AUTHORING_BASE || window.CINTERFORGE_IF_HOST_BASE || '').replace(/\/$/, '');
            if (!base) {
                throw new Error('Build requires the CinterForge authoring host');
            }
            if (this.SendCodeCommand('build-story')) {
                // Code-OSS owns the asynchronous compiler/publisher from here.
                // Its build-story-state completion message re-enables the button.
                buildOwnedByProjectEditor = true;
                setLiveIndicator('Build requested · see Project Terminal');
                return;
            }
            const response = await fetch(`${base}/host/build-story`, { method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: '{}' });
            const payload = await response.json();
            if (!response.ok || payload.ok === false) {
                throw new Error(payload.error || `Build HTTP ${response.status}`);
            }
            setLiveIndicator(`Build started · ${payload.story || 'story'} · see Project Terminal`);
        }
        finally {
            if (!buildOwnedByProjectEditor) {
                this.SetBuildBusy(false);
            }
        }
    }

    static async Test() {
        // Local Test is an explicit execution authority. It must not inherit the
        // RPG controller's historical Build mode or a remembered Session stage.
        // Select the local-test authority before entering the RPG stage so the
        // first scene load consumes the live canonical CIFWorld.
        CIFPlayerRPG.mode = 'local-test';
        await CIFLobby.enterExecutionView('rpg');
        setLiveIndicator('Local Test reloaded');
    }

    static async Play() {
        const base = String(window.CINTERFORGE_IF_AUTHORING_BASE || window.CINTERFORGE_IF_HOST_BASE || '').replace(/\/$/, '');
        if (!base) {
            throw new Error('Play requires the CinterForge authoring host');
        }
        const response = await fetch(`${base}/host/play-built-player`, { method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.error || `Play HTTP ${response.status}`);
        }
        setLiveIndicator(`Opened local built Player · ${payload.story || 'story'}`);
    }

    static async ShutdownApplication() {
        const close = () => {
            if (typeof window.CinterForgeIFPlayerCloseWindow === 'function') window.CinterForgeIFPlayerCloseWindow();
            else window.close();
        };
        if (location.protocol === 'file:') {
            close();
            return;
        }
        try {
            const response = await fetch('/host/operator-shutdown', { method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: '{}' });
            if (!response.ok) {
                const payload = await response.json().catch(() => ({}));
                throw new Error(payload.error || `Shutdown HTTP ${response.status}`);
            }
            close();
        } catch (error) {
            console.error('[ifplayer] catalog Quit failed', error);
            throw error;
        }
    }

    static async Quit() {
        const quitButton = ifGetElementById('quit-ifplayer');
        const launchUrl = new URL(location.href);
        if (launchUrl.searchParams.get('catalog') === 'skip' || window.CINTERFORGE_IF_CATALOG_ACTIVE === false) {
            if (location.protocol === 'file:') {
                window.CINTERFORGE_IF_PROJECT_SWITCH_PENDING = false;
                if (window.CINTERFORGE_IF_PLAYER_SHELL === true) {
                    CIFLobby.stopPlayer();
                }
                else CIFLobby.setEditorStartup('offline', 'Loading Projects…');
                const shown = await CIFLobby.showProjectCatalog();
                if (!shown) {
                    if (window.CINTERFORGE_IF_PLAYER_SHELL === true) {
                        CIFLobby.setPlayerSplash('failed', 'Project catalog unavailable');
                    }
                    else CIFLobby.setEditorStartup('offline', 'Project catalog unavailable');
                }
                return;
            }
            launchUrl.searchParams.delete('catalog');
            launchUrl.searchParams.delete('autoplay');
            location.href = launchUrl.href;
            return;
        }
        if (window.CINTERFORGE_IF_PLAYER_SHELL === true) {
            CIFLobby.stopPlayer();
            return;
        }
        if (quitButton) {
            quitButton.disabled = true;
        }
        setLiveIndicator(uiString('quit_status', 'Shutting down IFPlayer\u2026'));
        try {
            if (window.CINTERFORGE_IF_EMBEDDED_HOST === true && typeof window.CinterForgeIFPlayerCloseWindow === 'function') {
                window.CinterForgeIFPlayerCloseWindow();
            }
            else {
                await CIFRuntime.shutdownBackend(true);
                if (typeof window.CinterForgeIFPlayerCloseWindow === 'function') {
                    window.CinterForgeIFPlayerCloseWindow();
                }
            }
        } catch (error) {
            if (quitButton) quitButton.disabled = false;
            throw error;
        }
    }
}
