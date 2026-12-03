/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIFPlayerRPG
 *
 * Purpose: implements one focused browser-side IFPlayer presentation/runtime concern.
 * Ownership boundary: IFPlayer presentation coordinates UI and runtime services; the
 * Open World Builder remains a supplied RPG/gameplay subsystem and CIFPlayerInput
 * remains the sole owner of physical browser input.
 *
 * Maintenance rule: preserve current behavior while refactoring. Prefer descriptive
 * CIFPlayer/CIPlayer class names, explicit ownership, and compatibility shims over
 * broad globals or duplicated application state.
 */

//========= Copyright 2025+, CinterForge, Inc. All rights reserved. ============
//
// CIFPlayerRPG
// ---------------------------------------------------------------------------
// Same-document OpenRPGTools host. OpenRPGTools is now an IFPlayer-owned source
// subtree: IFPlayer removes competing browser input and loads the runtime into a shared Babylon 9.26.1 namespace
// and imports the upstream scene manager directly into the F5 DOM surface.
//=============================================================================
class CIFPlayerRPG {
    static mode = 'local-test';
    static initialized = false;
    static runtimeReady = false;
    // runtimeReady means the Babylon/OWB libraries are validated.  It must not be
    // used as proof that the live CIFWorld + RPG component attachment is complete.
    static liveWorldReady = false;
    static librariesPromise = null;
    static globalsPromise = null;
    static manager = null;
    static liveWorldAttachPromise = null;
    static rpgBabylon = null;
    static loadGeneration = 0;
    static combatRuntimePromise = null;
    static combatRuntime = null;
    static customSpells = null;
    static spellBuilder = null;
    static stockSpellBuilder = null;
    static effectEditor = null;
    static standaloneEditor = null;
    static npcDialogEditor = null;
    static skillTree = null;
    static interactionMode = 'build';
    static loadedSceneMode = null;
    static combatTarget = null;
    static combatSword = null;
    static chatEvents = [];
    static chatSequence = 0;
    static text(key, fallback, values = {
    }) {
        let value = typeof uiString === 'function' ? uiString(key, fallback) : fallback;
        for (const [name, replacement] of Object.entries(values || {
        })) value = String(value).replaceAll(`{${name}}`, String(replacement));
        return value;
    }

    static Initialize() {
        if (this.initialized) {
            return;
        }
        this.initialized = true;
        const tab = ifGetElementById('rpg-tab');
        if (tab) {
            tab.textContent = window.CINTERFORGE_IF_PLAYER_SHELL === true ? this.text('play_tab', 'Play \u00b7 F5') : this.text('test_tab', 'Test \u00b7 F5');
        }
        ifQuerySelectorAll('[data-rpg-mode-switch]').forEach(button => {
            button.addEventListener('click', () => this.SetInteractionMode(button.dataset.rpgModeSwitch));
        });
        ifQuerySelectorAll('[data-rpg-editor]').forEach(button => {
            button.addEventListener('click', () => void this.OpenEditorTool(button.dataset.rpgEditor));
        });
        const canvas = (window.CIFMapRuntime?.GetLiveBabylonWorld?.()?.canvas || ifGetElementById('map-canvas') || ifGetElementById('ifplayer-rpg-canvas'));
        if (canvas && !canvas.hasAttribute('tabindex')) {
            canvas.setAttribute('tabindex', '0');
        }
        const browser = ifGetElementById('rpg-browser');
        // Editor Test exposes authoring tools; the shipped Player must retain the
        // same game input/interaction contract without editor buttons/overlays.
        if (browser) {
            if (window.CINTERFORGE_IF_PLAYER_SHELL === true) {
                browser.classList.remove('rpg-tools-visible');
            }
            else browser.classList.add('rpg-tools-visible');
        }
        if (window.CINTERFORGE_IF_PLAYER_SHELL === true) {
            this.mode = 'play';
            this.interactionMode = 'build';
        }
        this.UpdateModeButtons();
        // Physics belongs to the active Test scene, not the editor's initial
        // document load. LoadScene waits for host identity before reading it.
        // This avoids a premature authoring request during project startup.

    }

    static ShowSceneLoadingScreen() {
        const host = ifGetElementById('rpg-runtime');
        if (!host) {
            return null;
        }

        let overlay = ifGetElementById('rpg-scene-loading-screen');
        if (!overlay) {
            overlay = document.createElement('div');
            overlay.id = 'rpg-scene-loading-screen';
            overlay.setAttribute('role', 'status');
            overlay.setAttribute('aria-live', 'polite');
            overlay.style.cssText = [
                'position:absolute',
                'inset:0',
                'z-index:1000',
                'display:flex',
                'align-items:center',
                'justify-content:center',
                'background:#000',
                'color:#fff',
                'font:600 15px system-ui,sans-serif',
                'letter-spacing:.02em',
                'pointer-events:auto'
            ].join(';');
            overlay.textContent = 'Loading world\u2026';
            host.appendChild(overlay);
        }
        overlay.hidden = false;
        return overlay;
    }

    static UpdateSceneLoadingScreen(message) {
        const overlay = this.ShowSceneLoadingScreen();
        if (!overlay) {
            return;
        }
        overlay.textContent = String(message || 'Loading world\u2026');
    }

    static HideSceneLoadingScreen() {
        const overlay = ifGetElementById('rpg-scene-loading-screen');
        if (!overlay) {
            return;
        }

        // This overlay owns an inline display:flex declaration. Relying on the
        // HTML hidden attribute leaves Safari free to keep that author-level
        // display value visible. The loading screen is disposable startup UI,
        // so remove it from the DOM completely when the final view is ready.
        overlay.remove();
    }

    static async RevealSceneAfterFinalView(scene, generation) {
        if (!scene || generation !== this.loadGeneration) {
            return;
        }

        // The movement/camera rig applies restored perspective and look direction
        // from an onBeforeRender observer. Force one final scene render while the
        // loading screen is still opaque, then release on the next browser frame.
        // Waiting for a future onAfterRender event here could deadlock when scene
        // loading temporarily leaves the manager between render-loop frames.
        this.UpdateSceneLoadingScreen('Setting your last view\u2026');
        try {
            scene.render?.();
        } catch (error) {
            this.Log('warn', 'RPG final covered render failed; releasing loading screen', {
                generation,
                error: String(error?.message || error)
            });
        }

        // scene.render() is synchronous: when it returns, Babylon has already
        // completed the restored camera frame behind the opaque overlay. Do not
        // wait for requestAnimationFrame here. Safari can stop scheduling that
        // callback while this editor viewport is covered/inactive, which leaves
        // the loading screen permanently stuck on "Setting your last view…".
        if (generation !== this.loadGeneration) {
            return;
        }
        this.HideSceneLoadingScreen();
        this.Log('info', 'RPG loading screen released after final restored view rendered', {
            generation,
            firstPerson: window.CIFPlayerInput?.IsRPGFirstPerson?.() === true,
            flying: window.CIFPlayerInput?.IsRPGFlying?.() === true
        });
    }

    static ShowCreativeAssetSelection(asset) {
        // World > Objects is the one transform inspector.  A floating editor above
        // the canvas duplicated selection state and leaked interaction into the
        // gameplay input layer.
        window.CIFPanels?.SetSelectedWorldObject?.(asset || null);
        if (asset) {
            window.CIFPanels?.ShowWorldObjectInspector?.(asset);
            return true;
        }
        return false;
    }

    static ToggleBuilderTools() {
        const browser = ifGetElementById('rpg-browser');
        if (!browser) {
            return false;
        }
        const visible = browser.classList.toggle('rpg-tools-visible');
        this.SetStatus(`${this.ModeLabel(this.interactionMode)} \u00b7 Editor tools ${visible ? 'shown' : 'hidden'}`);
        return true;
    }

    static EnsureChatOverlay() {
        const host = ifGetElementById('rpg-runtime');
        if (!host) {
            return null;
        }
        let overlay = ifGetElementById('rpg-chat-overlay');
        if (overlay) {
            return overlay;
        }
        overlay = document.createElement('div');
        overlay.id = 'rpg-chat-overlay';
        overlay.innerHTML = `<div id="rpg-chat-history" role="log" aria-live="polite"></div><div id="rpg-chat-entry"><span id="rpg-chat-prompt">&gt;</span><input id="rpg-chat-input" type="text" autocomplete="off" spellcheck="false" aria-label="Game chat"></div>`;
        host.appendChild(overlay);
        return overlay;
    }

    static IsChatInputTarget(target) {
        return !!target && target === ifGetElementById('rpg-chat-input');
    }

    static ChatOpen() {
        return !!ifGetElementById('rpg-chat-overlay')?.classList.contains('open');
    }

    static GameplayOverlayOpen() {
        return this.ChatOpen() || !!this.npcDialogEditor || !!this.skillTree || !!this.stockSpellBuilder || !!this.spellBuilder || !!this.effectEditor || !!window.CIPlayerInventory?.InventoryOpen?.();
    }

    static ChatModeSpec(mode = 'chat') {
        const normalized = String(mode || 'chat').toLowerCase();
        if (normalized === 'command') return {
            mode: 'command', prefix: '/', prompt: '/', label: 'CinterForge command'
        };
        if (normalized === 'if') return {
            mode: 'if', prefix: 'i/', prompt: 'i/', label: 'IF command'
        };
        return {
            mode: 'chat', prefix: '', prompt: '>', label: 'Chat'
        };
    }

    static OpenChat({
        mode = 'chat', command = false, ifCommand = false
    }
        = {
        }) {
        // command/ifCommand are accepted only as compatibility shims for callers
        // while the single input system transitions to explicit modes.
        if (ifCommand) {
            mode = 'if';
        }
        else if (command) mode = 'command';
        const spec = this.ChatModeSpec(mode);
        const overlay = this.EnsureChatOverlay();
        const input = ifGetElementById('rpg-chat-input');
        const prompt = ifGetElementById('rpg-chat-prompt');
        if (!overlay || !input) {
            return false;
        }
        window.CIFPlayerInput?.ClearRPGHeldInput?.();
        window.CIFPlayerInput?.ExitRPGPointerLock?.();
        overlay.classList.add('open');
        overlay.dataset.mode = spec.mode;
        input.value = spec.prefix;
        input.setAttribute('aria-label', spec.label);
        if (prompt) {
            prompt.textContent = spec.prompt;
        }
        this.RenderChatTranscript({
            forceBottom: true
        });
        try {
            input.focus({
                preventScroll: true
            });
        } catch (_) {
            input.focus?.();
        }
        try {
            input.setSelectionRange?.(input.value.length, input.value.length);
        } catch (_) {
        }
        return true;
    }

    static CloseChat() {
        const overlay = ifGetElementById('rpg-chat-overlay');
        if (!overlay) {
            return false;
        }
        overlay.classList.remove('open');
        try {
            ifGetElementById('rpg-chat-input')?.blur?.();
        } catch (_) {
        }
        return true;
    }

    static CloseTopOverlay() {
        if (this.ChatOpen()) {
            return this.CloseChat();
        }
        if (this.npcDialogEditor) {
            this.HideNPCDialogEditor();
            return true;
        }
        if (this.skillTree) {
            this.HideSkillTree();
            return true;
        }
        if (this.effectEditor) {
            this.HideEffectEditor();
            return true;
        }
        if (this.standaloneEditor) {
            this.HideStandaloneEditor();
            return true;
        }
        if (this.stockSpellBuilder) {
            this.HideSkillEditor();
            return true;
        }
        if (this.spellBuilder) {
            this.HideSpellBuilder();
            return true;
        }
        if (window.CIPlayerInventory?.InventoryOpen?.()) {
            window.CIPlayerInventory.CloseInventory?.();
            return true;
        }
        return false;
    }

    static AppendChatEvent(kind, text, {
        speaker = '', command = ''
    }
        = {
        }) {
        const value = String(text || '').trim();
        if (!value) {
            return null;
        }
        const event = {
            id: `local-${++this.chatSequence}`, sequence: this.chatSequence, kind: String(kind || 'chat'), text: value, speaker: String(speaker || ''), command: String(command || '')
        };
        this.chatEvents.push(event);
        if (this.chatEvents.length > 500) {
            this.chatEvents.splice(0, this.chatEvents.length - 500);
        }
        return event;
    }

    static async DispatchEngineCommand(command) {
        const raw = String(command || '').trim();
        if (!raw) {
            return false;
        }
        const event = new CustomEvent('CINTERFORGE_RPG_COMMAND', {
            cancelable: true, detail: {
                command: raw, handled: false, response: ''
            }
        });
        window.dispatchEvent(event);
        const detail = event.detail || {
        };
        if (detail.handled) {
            if (detail.response) this.AppendChatEvent('system', detail.response, {
                speaker: 'CinterForge', command: raw
            });
            return true;
        }
        // The command namespace is deliberately separate from IF. Unknown engine
        // commands stay local and must never leak into the Z-machine session.
        this.AppendChatEvent('system', `Unknown command: /${raw}`, {
            speaker: 'CinterForge', command: raw
        });
        return false;
    }

    static async SubmitIFCommand(command) {
        const normalizedCommand = String(command || '').trim();
        if (!normalizedCommand) {
            return false;
        }

        // This is the single live-interpreter command path used by both the
        // in-game I command overlay and the Session/Z-machine presentation.
        // Keeping one path prevents the two views from drifting into separate
        // interpreter/session lifecycles.
        if (window.CIFPanels?.sendHumanMessage) {
            await window.CIFPanels.sendHumanMessage(normalizedCommand);
            return true;
        }
        if (typeof sendHumanMessage === 'function') {
            await sendHumanMessage(normalizedCommand);
            return true;
        }
        throw new Error('Interactive Fiction command handler is unavailable');
    }

    static async SubmitChat() {
        const input = ifGetElementById('rpg-chat-input');
        if (!input) {
            return false;
        }
        const entered = String(input.value || '').trim();
        if (!entered) {
            return false;
        }
        input.value = '';
        if (/^i\//i.test(entered)) {
            const command = entered.slice(2).trim();
            if (!command) {
                input.value = 'i/';
                return false;
            }
            await this.SubmitIFCommand(command);
        } else if (entered.startsWith('/')) {
            const command = entered.slice(1).trim();
            if (!command) {
                input.value = '/';
                return false;
            }
            this.AppendChatEvent('engine-command', `/${command}`, {
                speaker: 'You', command
            });
            await this.DispatchEngineCommand(command);
        } else {
            // Normal chat is not an interpreter command. It remains a local game
            // transcript event until multiplayer/Cinter chat owns this channel.
            this.AppendChatEvent('chat', entered, {
                speaker: 'You'
            });
        }
        this.RenderChatTranscript({
            forceBottom: true
        });
        return true;
    }

    static PlayerTranscriptEvents() {
        const player = (typeof lastLiveState === 'object' && lastLiveState?.player_session) || {
        };
        return Array.isArray(player.events) ? player.events : [];
    }

    static RenderChatTranscript({
        forceBottom = false
    }
        = {
        }) {
        const overlay = this.EnsureChatOverlay(), history = ifGetElementById('rpg-chat-history');
        if (!overlay || !history) {
            return false;
        }
        const playerRows = this.PlayerTranscriptEvents().map((row, index) => ({
            ...row, __source: 'if', __order: index
        }));
        const localRows = this.chatEvents.map((row, index) => ({
            ...row, __source: 'local', __order: index
        }));
        // Player session history is authoritative IF history; local chat/engine
        // events are appended after the latest received IF snapshot. New IF output
        // appears on the next render without being duplicated locally.
        const rows = [...playerRows, ...localRows];
        const wasNearBottom = history.scrollHeight - history.scrollTop - history.clientHeight < 80;
        const escape = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
        }
        [ch]));
        const clean = value => String(value || '').replace(/\r\n?/g, '\n').replace(/\\n/g, '\n').split('\n').filter(line => !['>', 'EOT'].includes(line.trim())).join('\n').trim();
        history.innerHTML = rows.map(row => {
            const kind = String(row.kind || '').toLowerCase();
            if (row.__source === 'if') {
                if (kind === 'command') {
                    const text = clean(row.command || row.text);
                    return text ? `<div class="rpg-chat-line if-command"><span class="rpg-chat-tag">IF</span> &gt; ${escape(text)}</div>` : '';
                }
                const text = clean(row.text || row.response);
                return text ? `<div class="rpg-chat-line if-response"><span class="rpg-chat-tag">IF</span> ${escape(text).replace(/\n/g, '<br>')}</div>` : '';
            }
            const text = clean(row.text);
            if (!text) {
                return '';
            }
            if (kind === 'engine-command') {
                return `<div class="rpg-chat-line engine-command"><span class="rpg-chat-tag">CMD</span> ${escape(text)}</div>`;
            }
            if (kind === 'system') {
                return `<div class="rpg-chat-line system"><span class="rpg-chat-tag">SYS</span> ${escape(text).replace(/\n/g, '<br>')}</div>`;
            }
            return `<div class="rpg-chat-line chat"><span class="rpg-chat-tag">CHAT</span> ${escape(text)}</div>`;
        }).join('');
        if (forceBottom || wasNearBottom) {
            history.scrollTop = history.scrollHeight;
        }
        return true;
    }

    static ToggleSkillTree() {
        if (this.skillTree) {
            this.HideSkillTree();
            return true;
        }
        window.CIFPlayerInput?.ClearRPGHeldInput?.();
        window.CIFPlayerInput?.ExitRPGPointerLock?.();
        const canvas = window.CIFMapRuntime?.GetLiveBabylonWorld?.()?.canvas || ifGetElementById('map-canvas') || ifGetElementById('ifplayer-rpg-canvas');
        const host = ifGetElementById('rpg-runtime') || canvas?.parentElement || document.body;
        if (!host) {
            return false;
        }
        if (host !== document.body && getComputedStyle(host).position === 'static') {
            host.style.position = 'relative';
        }
        const overlay = document.createElement('div');
        overlay.id = 'rpg-skill-tree';
        const runtime = this.combatRuntime;
        const skills = runtime?.SKILLS || {
        };
        const rows = Object.values(skills).map(skill => `<article class="rpg-skill-card"><strong>${String(skill?.name || skill?.id || 'Skill')}</strong><span>${String(skill?.description || '')}</span><small>${Number.isFinite(Number(skill?.cooldown)) ? `Cooldown $ {
            Number(skill.cooldown)
        }
        ms`: ''}${Number.isFinite(Number(skill?.range)) ? ` \u00b7 Range $ {
            Number(skill.range)
        }
        `: ''}</small></article>`).join('');
        overlay.innerHTML = `<header><strong>Skills</strong><button type="button" data-close aria-label="Close">\u00d7</button></header><div class="rpg-skill-grid">${rows || '<div class="rpg-skill-empty">Combat skills load with the RPG combat runtime.</div>'}</div>`;
        host.appendChild(overlay);
        overlay.querySelector('[data-close]')?.addEventListener('click', () => this.HideSkillTree(), {
            once: true
        });
        this.skillTree = {
            overlay
        };
        if (!runtime) void this.EnsureCombatRuntime().then(() => {
            if (this.skillTree) {
                this.HideSkillTree();
                this.ToggleSkillTree();
            }
        }).catch(error => this.SetStatus(`Skill Tree failed: ${error?.message || error}`));
        this.SetStatus(`${this.ModeLabel(this.mode)} \u00b7 Skill Tree`);
        return true;
    }

    static HideSkillTree() {
        try {
            this.skillTree?.overlay?.remove?.();
        } catch (_) {
        }
        this.skillTree = null;
        return true;
    }

    static ModeLabel(mode) {
        return {
            'local-test': this.text('rpg_mode_local_test', 'Local Test'), build: this.text('rpg_mode_build', 'Build'), combat: this.text('rpg_mode_combat', 'Combat'), play: this.text('rpg_mode_play', 'Play')
        }
        [mode] || mode;
    }

    static SetStatus(text) {
        const value = String(text || '');
        const status = ifGetElementById('rpg-status');
        if (status) {
            status.textContent = value;
            status.title = value;
        }
        const bottom = ifGetElementById('bottom-explorer-status');
        if (bottom) {
            bottom.textContent = value;
            bottom.title = value;
        }
    }

    static Log(level, message, detail = null) {
        const method = level === 'error' ? 'error' : (level === 'warn' ? 'warn' : 'info');
        try {
            console[method](`[ifplayer-rpg] ${message}`, detail ?? '');
        } catch (_) {
        }
        // Browser diagnostics are browser-owned.  Never POST diagnostics to the
        // IFPlayer host: generic static publication has no host logging endpoint,
        // and logging must not create a hidden Python/runtime dependency.
        return;
    }

    static RuntimeBase() {
        // RPG code/assets are presentation resources and therefore belong to the
        // document origin.  Interpreter control may move between child runtimes
        // in Frobozz, but that must never move the browser's /rpg or /Assets
        // namespace to another port.
        // CIFRuntime is a top-level class in the presentation scripts.  In
        // embedded CinterForge those scripts are concatenated and executed inside
        // one Function, so the class is available lexically but is intentionally
        // not a property of window.  Gating on a window property for that class therefore
        // skipped the shared presentation-origin resolver and fell through to the
        // outer CinterForge document origin (20380).  Use the shared lexical class
        // directly; standalone script execution has the same lexical binding.
        if (typeof CIFRuntime !== 'undefined' && typeof CIFRuntime.presentationOrigin === 'function') {
            return CIFRuntime.presentationOrigin();
        }
        const origin = String(window.location?.origin || '');
        if (/^https?:\/\//i.test(origin)) {
            return origin.replace(/\/$/, '');
        }
        if (String(window.location?.protocol || '') === 'file:') {
            return new URL('./', window.location.href).href.replace(/\/$/, '');
        }
        return '';
    }

    static assetUrl(path) {
        // CIFRuntime is lexical in the embedded IFPlayer presentation; it is
        // intentionally not exported on window.  Match RuntimeBase() above and use
        // the shared lexical runtime so Build/Test/Play all resolve managed assets
        // through the same Cloudflare requestAsset() boundary.
        if (typeof CIFRuntime === 'undefined' || typeof CIFRuntime.requestAsset !== 'function') {
            throw new Error('CIFRuntime.requestAsset is unavailable.');
        }
        return CIFRuntime.requestAsset(path);
    }

    static RPGAssetUCIs = Object.freeze({
        defaultCharacter: 'CINTERASST20260927150819#DEFAULTCen',
        slime: 'CINTERASST20260927151354#SLIME1en',
        sword: 'CINTERASST20260927151407#SWORD2en',
        healthBar: 'CINTERASST20260927151433#HPBARen'
    });

    static async ResolveRPGAsset(role, _options = {}) {
        const uci = String(this.RPGAssetUCIs?.[role] || '').trim();
        if (!uci) {
            throw new Error(`Unknown RPG asset role: ${role}`);
        }
        if (typeof CIFRuntime === 'undefined' || typeof CIFRuntime.assetCommand !== 'function') {
            throw new Error(`RPG UCI resolver unavailable for ${role}: ${uci}`);
        }
        const resolved = await CIFRuntime.assetCommand({
            operation: 'local-asset-resolve',
            uci
        });
        const modelPath = String(resolved?.block_model || '').trim();
        if (!modelPath) {
            throw new Error(`RPG ${role} Blockify representation is unavailable: ${uci}`);
        }
        const modelUrl = await CIFRuntime.stagedAssetUrl('saved-file', { path: modelPath });
        return { role, uci, modelPath, modelUrl, resolved };
    }

    static async ImportRPGAsset(scene, role, _options = {}) {
        const asset = await this.ResolveRPGAsset(role);
        const extension = /\.gltf(?:$|[?#])/i.test(asset.modelUrl) ? '.gltf' : '.glb';
        const imported = await BABYLON.SceneLoader.ImportMeshAsync('', '', asset.modelUrl, scene, undefined, extension);
        const root = (imported.meshes || [])[0] || (imported.transformNodes || [])[0] || null;
        if (!root) {
            throw new Error(`RPG ${role} UCI loaded no scene node: ${asset.uci}`);
        }
        root.metadata = {
            ...(root.metadata || {}),
            cinterforgeRPGAsset: true,
            rpgAssetRole: role,
            uci: asset.uci,
            representation: 'block'
        };
        return { ...asset, imported, root };
    }

    static sceneName(_mode) {
        return 'ifplayer';
    }

    static async loadClassic(src) {
        await new Promise((resolve, reject) => {
            const script = document.createElement('script');
            script.src = src;
            script.async = false;
            script.onload = () => resolve();
            script.onerror = () => {
                script.remove();
                reject(new Error(`Unable to load ${src}`));
            };
            document.head.appendChild(script);
        });
    }

    static async EnsureLibraries() {
        if (this.runtimeReady && this.rpgBabylon) {
            return;
        }
        this.Log('info', 'RPG shared runtime validation start', {
            origin: String(window.location?.origin || ''), hasBabylon: !!window.BABYLON, hasHavok: typeof window.HavokPhysics === 'function'
        });
        if (this.librariesPromise) {
            return this.librariesPromise;
        }
        this.librariesPromise = (async () => {
            const base = this.RuntimeBase();
            if (!base) {
                throw new Error('RPG service unavailable');
            }
            const resolveRPGRelativeUrl = (url) => {
                if (typeof url !== 'string') {
                    return url;
                }
                const value = url.trim();
                if (!value || /^(?:[a-z][a-z0-9+.-]*:|\/\/|#|data:|blob:)/i.test(value)) {
                    return url;
                }
                const clean = value.replace(/\\/g, '/');
                const mappedAsset = clean.match(/^\/Assets\/(.*)$/);
                if (mappedAsset) {
                    return this.assetUrl(mappedAsset[1]);
                }
                const mappedRPG = clean.match(/^\/rpg\/(.*)$/);
                if (mappedRPG) {
                    return `${base}/Runtime/Engine/${mappedRPG[1]}`;
                }
                return url;
            };
            if (!window.__CINTERFORGE_RPG_IMAGE_URL_PATCHED && window.HTMLImageElement) {
                const proto = window.HTMLImageElement.prototype;
                const descriptor = Object.getOwnPropertyDescriptor(proto, 'src');
                if (descriptor?.get && descriptor?.set) {
                    Object.defineProperty(proto, 'src', {
                        configurable: descriptor.configurable, enumerable: descriptor.enumerable, get: descriptor.get, set(value) {
                            descriptor.set.call(this, resolveRPGRelativeUrl(value));
                        }
                    });
                }
                const originalSetAttribute = proto.setAttribute;
                proto.setAttribute = function (name, value) {
                    if (String(name || '').toLowerCase() === 'src') {
                        value = resolveRPGRelativeUrl(value);
                    }
                    return originalSetAttribute.call(this, name, value);
                };
                window.__CINTERFORGE_RPG_IMAGE_URL_PATCHED = true;
            }
            const BABYLON = window.BABYLON;
            const version = String(BABYLON?.Engine?.Version || BABYLON?.Engine?.version || '');
            if (version !== '9.26.1') {
                throw new Error(`CinterForge requires shared Babylon 9.26.1; loaded ${version || 'none'}`);
            }
            const required = [['GUI', BABYLON.GUI?.AdvancedDynamicTexture], ['glTF loader', BABYLON.SceneLoader], ['materials', BABYLON.CustomMaterial], ['serializer', BABYLON.GLTF2Export], ['inspector', BABYLON.DebugLayer], ['Havok', window.HavokPhysics], ['PEP', window.PointerEvent], ['Vue', window.Vue]];
            const missing = required.filter(([, value]) => !value).map(([name]) => name);
            if (missing.length) {
                throw new Error(`Shared Babylon 9.26.1 bundle is incomplete: ${missing.join(', ')}`);
            }
            // OWB compatibility alias intentionally references the SAME host object.
            this.rpgBabylon = BABYLON;
            window.CINTERFORGE_RPG_BABYLON = BABYLON;
            if (BABYLON.Tools) {
                BABYLON.Tools.BaseUrl = '';
                BABYLON.Tools.PreprocessUrl = (url) => resolveRPGRelativeUrl(url);
            }
            this.runtimeReady = true;
            this.Log('info', 'RPG shared runtime validation complete', {
                babylonVersion: version, extensions: required.map(([name]) => name)
            });
        })().catch(error => {
            this.librariesPromise = null;
            throw error;
        });
        return this.librariesPromise;
    }

    static async DisposeScene() {
        this.Log('info', 'RPG dispose begin', {
            hadManager: !!this.manager, loadedSceneMode: this.loadedSceneMode
        });
        try {
            window.CITestRuntime?.Dispose?.();
        } catch (_) {
        }
        if (window.CIFPlayerInput) {
            CIFPlayerInput.RemoveRPGController?.();
        }
        try {
            window.CIPlayerInteraction?.current?.Dispose?.();
        } catch (_) {
        }
        try {
            window.CIPlayerInventory?.Dispose?.();
        } catch (_) {
        }
        this.HideSkillEditor?.();
        this.HideSpellBuilder?.();
        this.HideEffectEditor?.();
        this.HideStandaloneEditor?.();
        this.HideSkillTree?.();
        this.CloseChat?.();
        this.combatSword = null;
        const manager = this.manager;
        this.manager = null;
        if (!manager) {
            return;
        }
        if (manager.ownsEngine !== false) {
            try {
                manager.engine?.stopRenderLoop?.();
            } catch (_) {
            }
            try {
                manager.scenes?.forEach(scene => scene?.dispose?.());
            } catch (_) {
            }
            try {
                manager.engine?.dispose?.();
            } catch (_) {
            }
        }
        const toolbar = ifGetElementById('toolBar');
        if (toolbar) {
            toolbar.replaceChildren();
        }
        this.Log('info', 'RPG dispose complete');
    }

    static async LoadScene(mode) {
        const generation = ++this.loadGeneration;
        const startedAt = performance.now();
        this.Log('info', 'RPG LoadScene begin', {
            mode, generation
        });
        this.ShowSceneLoadingScreen();
        this.UpdateSceneLoadingScreen('Loading engine\u2026');
        await this.EnsureLibraries();

        // Host identity is asynchronous. A function existing on CIFRuntime does
        // not mean its authoring transport has completed initialization.
        if (window.CINTERFORGE_IF_HOST_API_INIT) {
            await window.CINTERFORGE_IF_HOST_API_INIT;
        }
        if (window.CINTERFORGE_IF_STANDALONE_GAME !== true && (window.CINTERFORGE_IF_HOST_API_READY !== true ||
            !String(window.CINTERFORGE_IF_AUTHORING_BASE || '').trim())) {
            throw new Error('Cannot load Test physics: IFPlayer authoring bridge is not ready');
        }
        await this.LoadPhysicsSettings(true);

        if (generation !== this.loadGeneration) {
            return;
        }
        await this.DisposeScene();
        // Resolve the OWB entrypoint from this Player document, not from URL origin.
        // A file:// document has the opaque origin "null"; origin/root based
        // construction collapses to file:///Runtime/Engine/... and escapes the Pack.
        // document.baseURI preserves the exact Pack directory for file:// while
        // resolving identically under the authoring HTTP host.
        const moduleUrl = new URL('Runtime/Engine/Play/CIFRPGRuntime.js?cinterforge_live_world=20260930_1', document.baseURI).href;
        this.Log('info', 'RPG importing OWB entrypoint', {
            moduleUrl
        });
        this.UpdateSceneLoadingScreen('Loading world runtime\u2026');
        const {
            default: SceneManager
        }
            = await (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl);
        this.Log('info', 'RPG imported OWB entrypoint', {
            sceneManagerType: typeof SceneManager
        });
        if (generation !== this.loadGeneration) {
            return;
        }
        const sharedWorld = window.CIFMapRuntime?.GetLiveBabylonWorld?.();
        if (!sharedWorld?.engine || !sharedWorld?.scene || !sharedWorld?.canvas) {
            throw new Error('RPG requires the live Map Babylon world');
        }
        const canvas = sharedWorld.canvas;
        // The live canvas stays in its currently visible Map host while Test is
        // populated.  #rpg-runtime is hidden until setStageMode() commits rpg mode;
        // reparenting here gave the shared canvas a 0x0 client rect and produced a
        // black first Test frame.  Stage activation reparents the SAME canvas only
        // after the RPG host is visible.
        canvas.classList.remove('visible');
        const mapSceneBeforeRPG = sharedWorld.scene;
        const mapEngineBeforeRPG = sharedWorld.engine;
        const manager = new SceneManager('map-canvas', sharedWorld);
        if (manager.engine !== mapEngineBeforeRPG) {
            throw new Error('RPG attempted to replace the live Map Babylon engine');
        }
        this.Log('info', 'RPG SceneManager constructed on live world', {
            canvasClientWidth: canvas.clientWidth, canvasClientHeight: canvas.clientHeight, canvasWidth: canvas.width, canvasHeight: canvas.height, engineRenderWidth: manager.engine?.getRenderWidth?.(), engineRenderHeight: manager.engine?.getRenderHeight?.()
        });
        this.manager = manager;
        // CIFRPGRuntime.js owns shared OWB state as globalThis properties.
        // Keep the canonical manager property pointed at the live IFPlayer scene manager.
        window.SCENE_MANAGER = manager;
        const sceneName = this.sceneName(mode);
        this.Log('info', 'scene load start', {
            mode, sceneName, canvasId: 'ifplayer-rpg-canvas'
        });
        try {
            window.eval('ON_MOBILE = false; CANVASES = [document.getElementById("ifplayer-rpg-canvas")].filter(Boolean);');
        } catch (_) {
        }
        const creator = manager.sceneCreators?.[sceneName];
        if (!creator) {
            throw new Error(`RPG scene unavailable: ${sceneName}`);
        }
        try {
            window.eval('DEBUG = false');
        } catch (_) {
        }
        this.UpdateSceneLoadingScreen('Loading character and animations\u2026');
        globalThis.CINTERFORGE_RPG_BLOCKIFY_ONLY = mode === 'local-test' || mode === 'build';
        await manager.loadScene(creator);
        if (manager.scenes?.[0] !== mapSceneBeforeRPG) {
            throw new Error('RPG attempted to create a second Babylon scene');
        }
        this.Log('info', 'scene creator complete on live world', {
            mode, sceneName, sceneCount: manager.scenes?.length || 0
        });
        if (generation !== this.loadGeneration) {
            await this.DisposeScene();
            return;
        }
        await manager.switchToScene(0);
        this.Log('info', 'RPG scene activated', {
            activeCamera: String(manager.activeScene?.activeCamera?.name || ''), meshCount: manager.activeScene?.meshes?.length || 0, sceneReady: !!manager.activeScene?.isReady?.()
        });
        // Execution authority owns world selection and installation. Player supplies
        // the live scene manager and gameplay services, then consumes the result.
        // Test and Play are intentionally separate authorities: Test may restore its
        // saved inspection view; Play starts the built story at its canonical entry.
        if (mode === 'play') {
            if (!window.CIPlayRuntime?.Install) {
                throw new Error('CIPlayRuntime.js is not loaded');
            }
            await window.CIPlayRuntime.Install({ manager, host: this });
        } else {
            if (!window.CITestRuntime?.InstallForMode) {
                throw new Error('CITestRuntime.js is not loaded');
            }
            await window.CITestRuntime.InstallForMode({
                mode,
                manager,
                host: this
            });
        }
        // Navigation/input is core Player behavior, not an editor/combat-module
        // side effect. Install the exact CIFPlayerInput/CIPlayerMovement controller
        // used by Test as soon as the playable scene exists. This keeps keyboard,
        // mouse and interaction live even if a later optional gameplay module has
        // its own asset/import failure.
        if (window.CINTERFORGE_IF_PLAYER_SHELL === true) {
            canvas.classList.add('visible');
            try {
                manager.engine?.resize?.();
            } catch (_) {
            }
            try {
                canvas.focus({
                    preventScroll: true
                });
            } catch (_) {
                try {
                    canvas.focus();
                } catch (_) {
                }
            }
            this.ApplyInputMode(window.CIFPlayerInput ? CIFPlayerInput.rpgMode : 'walk', {
                force: true
            });
            this.Log('info', 'Standalone Player input installed', {
                mode: 'walk', source: 'CIFPlayerInput+CIPlayerMovement'
            });
        }
        this.UpdateSceneLoadingScreen('Spawning critters and gameplay assets\u2026');
        this.Log('info', 'RPG combat/editor runtime import start');
        await this.EnsureCombatRuntime();
        this.Log('info', 'RPG combat/editor runtime import complete');
        if (mode === 'local-test' || mode === 'build' || mode === 'combat' || mode === 'play') {
            const scene = manager.activeScene || (manager.scenes || [])[0];
            this.Log('info', 'RPG combat scene assets install start');
            await this.EnsureCombatSceneAssets(scene, manager, {
                blockifyOnly: mode === 'local-test' || mode === 'build'
            });
            this.Log('info', 'RPG combat scene assets install complete', {
                sword: !!this.combatSword
            });
        }
        this.loadedSceneMode = sceneName;
        if (mode === 'local-test' || mode === 'build') {
            this.SetInteractionMode(this.interactionMode === 'combat' ? 'combat' : 'build');
        }
        else window.CIPlayerInventory?.SetMode?.('inventory', {
            notify: false
        });
        // IFPlayer controls whether the entire RPG browser is visible. The canvas
        // itself must remain composited at full opacity; the old standalone OWB
        // fade-in class caused Safari to render a healthy WebGL scene behind an
        // effectively transparent canvas. Keep the class only as a compatibility
        // marker for retained OWB code; CSS no longer gates visibility on it.
        canvas.classList.add('visible');
        try {
            manager.engine?.resize?.();
        } catch (_) {
        }
        try {
            const style = window.getComputedStyle?.(canvas);
            const rect = canvas.getBoundingClientRect?.();
            this.Log('info', 'RPG canvas compositing ready', {
                className: String(canvas.className || ''), display: String(style?.display || ''), visibility: String(style?.visibility || ''), opacity: String(style?.opacity || ''), filter: String(style?.filter || ''), rect: rect ? {
                    x: rect.x, y: rect.y, width: rect.width, height: rect.height
                }
                    : null, backing: {
                        width: Number(canvas.width || 0), height: Number(canvas.height || 0)
                    },
            });
        } catch (_) {
        }
        try {
            canvas.focus({
                preventScroll: true
            });
        } catch (_) {
            try {
                canvas.focus();
            } catch (_) {
            }
        }
        this.UpdateSceneLoadingScreen('Restoring position and controls\u2026');
        this.ApplyInputMode(window.CIFPlayerInput ? CIFPlayerInput.rpgMode : 'walk', {
            force: true
        });

        // Do not expose the WebGL viewport until the restored pose, perspective,
        // and yaw/pitch have passed through the live camera rig and produced a
        // completed frame. The user's first visible frame is therefore the exact
        // remembered Test view, never an intermediate bootstrap orientation.
        await this.RevealSceneAfterFinalView(manager.activeScene, generation);

        this.SetStatus(this.text('rpg_status_ready', '{mode} ready', {
            mode: this.ModeLabel(mode)
        }));
        const scene = manager.activeScene;
        const cam = scene?.activeCamera;
        this.Log('info', 'RPG LoadScene ready', {
            mode, generation, elapsedMs: Number((performance.now() - startedAt).toFixed(1)), canvas: {
                clientWidth: canvas.clientWidth, clientHeight: canvas.clientHeight, width: canvas.width, height: canvas.height
            }, engine: {
                renderWidth: manager.engine?.getRenderWidth?.(), renderHeight: manager.engine?.getRenderHeight?.(), fps: Number(manager.engine?.getFps?.() || 0)
            }, scene: {
                meshCount: scene?.meshes?.length || 0, activeCamera: String(cam?.name || ''), cameraPosition: cam?.position ? {
                    x: cam.position.x, y: cam.position.y, z: cam.position.z
                }
                    : null, cameraTarget: cam?.getTarget?.() ? {
                        x: cam.getTarget().x, y: cam.getTarget().y, z: cam.getTarget().z
                    }
                        : null, renderId: Number(scene?.getRenderId?.() || 0)
            }
        });
    }

    static async EnsureCombatRuntime() {
        if (this.combatRuntime) {
            return this.combatRuntime;
        }
        if (this.combatRuntimePromise) {
            return this.combatRuntimePromise;
        }
        this.combatRuntimePromise = (async () => {
            // These modules are part of the Player package, so resolve them from
            // this document exactly as the OWB entrypoint above does.  RuntimeBase
            // is an HTTP-origin abstraction; under file:// it can collapse dynamic
            // imports to file:///Runtime/Engine/... and escape the Pack entirely.
            const moduleUrl = (relative) => new URL(relative, document.baseURI).href;
            const [{
                SPELLS
            }, {
                Spell
            }, {
                Effect
            }, {
                Health
            }, {
                setSceneManager
            }, {
                default: addSword
            }, {
                setupEnemies
            }, {
                loadModels
            }, {
                addFireball
            }, {
                SKILLS
            }, {
                NPC
            }] = await Promise.all([(window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/Combat/SPELLS.js?cinterforge_combat=3')), (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/Combat/spell.js?cinterforge_combat=3')), (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/Combat/effect.js?cinterforge_combat=3')), (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/Character/health.js?cinterforge_combat=3')), (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/Character/damagePopup.js')), (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/Character/equips/held.js?cinterforge_combat=3')), (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/Character/enemy.js?cinterforge_combat=3')), (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/Asset/CIFAssetLoader.js?cinterforge_combat=3')), (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/Combat/visual/VFX.js?cinterforge_combat=4')), (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/Combat/skills/SkillData.js?cinterforge_combat=3')), (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl('Runtime/Engine/NPC/npc.js?cinterforge_combat=3'))]);
            if (typeof addFireball !== 'function') {
                throw new Error('RPG fireball VFX unavailable');
            }
            this.combatRuntime = {
                SPELLS, Spell, Effect, Health, NPC, setSceneManager, addSword, setupEnemies, loadModels, addFireball, SKILLS
            };
            return this.combatRuntime;
        })().catch(error => {
            this.combatRuntimePromise = null;
            throw error;
        });
        return this.combatRuntimePromise;
    }

    static async EnsureCombatSceneAssets(scene = this.manager?.activeScene, manager = this.manager, options = {}) {
        if (!scene) {
            throw new Error('Combat scene unavailable');
        }
        const runtime = await this.EnsureCombatRuntime();
        runtime.setSceneManager?.(manager);
        if (scene.__cinterforgeCombatAssetsReady) {
            return true;
        }
        const player = this.OpenRPGPlayer();
        if (!player?.health) {
            throw new Error('OpenRPG PLAYER health unavailable in Build scene');
        }

        // Map/Test use the SAME RPG asset identities as Play, but resolve the
        // canonical Blockify representation for each UCI. Asset identity is never
        // a legacy pathname. Missing Blockify data is a visible unbound asset, not
        // permission to fall back to the heavyweight original.
        if (options.blockifyOnly === true) {
            const importedByRole = {};
            for (const role of ['slime', 'sword', 'healthBar']) {
                try {
                    importedByRole[role] = await this.ImportRPGAsset(scene, role, { blockifyOnly: true });
                } catch (error) {
                    console.warn('[ifplayer-rpg] RPG Blockify asset remains unbound', {
                        role,
                        uci: this.RPGAssetUCIs?.[role] || '',
                        error: String(error?.message || error)
                    });
                }
            }

            const slimeRoot = importedByRole.slime?.root || null;
            if (slimeRoot) {
                slimeRoot.position.copyFromFloats?.(0, -10000, 0);
                slimeRoot.isPickable = false;
            }
            scene.__cinterforgeOpenRPGEnemyPrefab = slimeRoot;
            scene.__cinterforgeOpenRPGEnemies = [];

            // The Blockify sword/health bar are canonical presentation resources.
            // Keep their imported source nodes parked until the gameplay presenter
            // binds them; never substitute the old Weapons/ or HitPoints/ files.
            for (const role of ['sword', 'healthBar']) {
                const node = importedByRole[role]?.root;
                if (!node) continue;
                node.position.copyFromFloats?.(0, -10000, 0);
                node.isPickable = false;
                node.setEnabled?.(false);
            }
            this.combatSword = null;
            window.CINTERFORGE_RPG_HELD_WORLD_MESH = null;
            window.CINTERFORGE_RPG_HELD_VIEWMODEL_MESH = null;

            if (slimeRoot && window.CINTERFORGE_IF_PLAYER_SHELL !== true) {
                this.SpawnCombatWave(5, scene, runtime, player);
            }
            scene.__cinterforgeCombatAssetsReady = true;
            window.CIPlayerCombatController?.EnsureHUD?.();
            console.info('[ifplayer-rpg] Map/Test RPG assets resolved by UCI to Blockify representations', {
                slime: this.RPGAssetUCIs.slime,
                sword: this.RPGAssetUCIs.sword,
                healthBar: this.RPGAssetUCIs.healthBar,
                enemyPrefab: !!slimeRoot
            });
            return true;
        }

        // Use the OpenRPG-authored combat assets and systems directly.  Do not
        // substitute CinterForge proxy targets, health bars, projectiles or VFX.
        const [slimeAsset, swordAsset, healthBarAsset] = await Promise.all([
            this.ImportRPGAsset(scene, 'slime', { blockifyOnly: false }),
            this.ImportRPGAsset(scene, 'sword', { blockifyOnly: false }),
            this.ImportRPGAsset(scene, 'healthBar', { blockifyOnly: false })
        ]);
        const models = {
            Slime1: slimeAsset.root,
            Sword2: swordAsset.root,
            HPBar: healthBarAsset.root
        };
        window.__CINTERFORGE_OPENRPG_HPBAR = models.HPBar;
        try {
            window.eval('HPBAR = window.__CINTERFORGE_OPENRPG_HPBAR');
        } finally {
            try {
                delete window.__CINTERFORGE_OPENRPG_HPBAR;
            } catch (_) {
            }
        }
        models.HPBar.setEnabled?.(false);
        const nativeFireball = runtime.addFireball(scene, manager.engine);
        if (!nativeFireball) {
            throw new Error('OpenRPG fireball VFX failed to initialize');
        }
        nativeFireball.position.copyFromFloats(0, -10000, 0);
        nativeFireball.isPickable = false;
        window.__CINTERFORGE_OPENRPG_FIREBALL = nativeFireball;
        try {
            window.eval("VFX['fireBall'] = window.__CINTERFORGE_OPENRPG_FIREBALL");
        } finally {
            try {
                delete window.__CINTERFORGE_OPENRPG_FIREBALL;
            } catch (_) {
            }
        }
        this.combatSword = runtime.addSword?.(scene, models.Sword2) || null;
        if (!this.combatSword) {
            throw new Error('OpenRPG sword attachment failed');
        }
        // The equipped sword is a player presentation asset, not a combat-mode
        // indicator. Keep the world sword present whenever third person is active;
        // CIPlayerMovement swaps it for the camera-space viewmodel in first person.
        const swordEquipped = this.interactionMode === 'combat';
        const firstPerson = !!window.CINTERFORGE_RPG_INPUT_STATE?.pointerLocked;
        this.combatSword.setEnabled?.(swordEquipped && !firstPerson);
        this.combatSword.isPickable = false;
        window.CINTERFORGE_RPG_HELD_WORLD_MESH = this.combatSword;
        window.CINTERFORGE_RPG_WEAPON_EQUIPPED = swordEquipped;
        try {
            const viewSword = this.combatSword.clone?.('cinterforge-rpg-viewmodel-sword', null, true) || null;
            if (viewSword) {
                // The world sword is attached to Abe's RightHand bone at a ~500x
                // model-space scale.  Cloning that attached mesh and then parenting
                // it directly to the camera preserved the bone/world transform and
                // produced the giant purple/blue surface that filled first person.
                // A viewmodel is a separate camera-space object: detach it from the
                // skeleton, reset inherited transforms, normalize its raw geometry
                // to a camera-space sword length, and only then parent it.
                try {
                    viewSword.detachFromBone?.();
                } catch (_) {
                }
                viewSword.parent = null;
                viewSword.position.copyFromFloats?.(0, 0, 0);
                viewSword.scaling.copyFromFloats?.(1, 1, 1);
                viewSword.rotationQuaternion = BABYLON.Quaternion.Identity();
                viewSword.computeWorldMatrix?.(true);
                const box = viewSword.getBoundingInfo?.()?.boundingBox;
                const rawSize = box?.maximum?.subtract?.(box?.minimum);
                const rawLength = rawSize ? Math.max(Number(rawSize.x) || 0, Number(rawSize.y) || 0, Number(rawSize.z) || 0) : 0;
                const viewScale = rawLength > 1e-6 ? (0.35 / rawLength) : 1;
                viewSword.scaling.copyFromFloats?.(viewScale, viewScale, viewScale);
                if (window.CINTERFORGE_RPG_SET_HELD_VIEWMODEL?.(viewSword)) {
                    viewSword.position.copyFromFloats?.(0.10, -0.13, 0.24);
                    // Sword2's imported local blade axis differs from the old demo weapon.
                    // Keep the proven first-person grip POSITION and SIZE; only normalize
                    // its basis so the blade rises/extends forward from the grip instead
                    // of lying sideways across the viewport.
                    viewSword.rotationQuaternion = BABYLON.Quaternion.FromEulerAngles(-1.42, 0.10, 0.28);
                    viewSword.setEnabled?.(false);
                    window.CINTERFORGE_RPG_HELD_VIEWMODEL_MESH = viewSword;
                    globalThis.CINTERFORGE_RPG_TRACE?.('info', 'RPG first-person sword viewmodel normalized', {
                        rawLength, viewScale
                    });
                }
            }
        } catch (error) {
            console.warn('[ifplayer-rpg] first-person sword viewmodel unavailable', error);
        }
        // OpenRPG's retained enemy module owns enemy Health, linked HP bars,
        // target outline selection and enemy behavior. It is now independent of
        // the deleted OWB world-builder/editor system.
        // Keep the authored Slime prefab on the scene so CIPlayerCombatController can
        // create subsequent waves without reloading assets or inventing a second enemy type.
        // Slime1 is a prefab, not a world enemy. Keep the source mesh far below
        // the scene; setupEnemies gives each clone its own world position.
        models.Slime1.position.copyFromFloats(0,-10000,0);
        models.Slime1.isPickable=false;
        scene.__cinterforgeOpenRPGEnemyPrefab = models.Slime1;
        scene.__cinterforgeOpenRPGEnemies = [];
        // The standalone story Player carries the Slime prefab so combat can use
        // the retained OpenRPG enemy implementation, but normal Play must not
        // manufacture a test wave. Regression/editor scenes keep their existing
        // combat fixture; story-authored enemies can be added independently.
        if (window.CINTERFORGE_IF_PLAYER_SHELL !== true) {
            this.SpawnCombatWave(5, scene, runtime, player);
        }
        scene.__cinterforgeCombatAssetsReady = true;
        window.CIPlayerCombatController?.EnsureHUD?.();
        const installedEnemyCount = scene.__cinterforgeOpenRPGEnemies.length;
        console.info('[ifplayer-rpg] OpenRPG native combat installed: ' + installedEnemyCount + ' enemies; native health/targeting; combat HUD ready');
        return true;
    }
    /**
         * Spawn one combat wave using the retained OpenRPG enemy factory.
         *
         * IFPlayer owns wave orchestration only. Enemy movement, Health and damage/death
         * remain the OpenRPG implementations. Spawn points are randomized around the
         * player so each cleared five-enemy wave repopulates the current scene.
         */
    static SpawnCombatWave(count = 5, scene = this.manager?.activeScene, runtime = this.combatRuntime, player = this.OpenRPGPlayer()) {
        const prefab = scene?.__cinterforgeOpenRPGEnemyPrefab;
        if (!scene || !runtime?.setupEnemies || !player || !prefab) {
            return [];
        }
        const enemies = runtime.setupEnemies(scene, player, Math.max(1, Number(count) || 5), prefab) || [];
        const origin = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT?.dummyAggregate?.transformNode?.position || player?.rangeCheck?.position || new BABYLON.Vector3(0, 0, 0);
        const arenaBounds=scene.__cinterforgeCombatArenaBounds;
        const worldSpaceAdapter=scene.__cinterforgeWorldSpaceAdapter;
        if (!worldSpaceAdapter) {
            throw new Error('[ifplayer-rpg] Combat wave requires the Testing Grounds WorldSpaceAdapter');
        }
        const runtimeFixtureScale=worldSpaceAdapter.uniformScale;
        const runtimeGroundY=worldSpaceAdapter.baseWorldY;
        // OpenRPG Slime1 is authored with its transform origin 2 source units above
        // the arena floor. Preserve that authored locomotion contract in world space.
        // Do not derive Y from animated mesh bounds: the Slime animation deforms those
        // bounds, which makes a bounds-based ground lock move the root vertically.
        const slimeRootWorldY=worldSpaceAdapter.authoredPointToWorld(
            0,
            worldSpaceAdapter.authoredBaseY+2,
            0
        ).y;
        enemies.forEach((enemy, index) => {
            // OpenRPG's Slime prefab is authored in the same nominal source-unit
            // scale as the Testing Grounds runtime fixtures. Test presents the
            // authored world at its final source->CIFWorld scale, so apply that
            // scale to the spawned prefab and convert its historical source-space
            // Y=2 spawn height onto the final world ground.
            if (runtimeFixtureScale!==1 && enemy?.scaling) {
                enemy.scaling.scaleInPlace(runtimeFixtureScale);
            }
            // Spawn X/Z first, then align the actual scaled prefab bounds to
            // the authored world ground. The OpenRPG prefab origin is not a feet
            // origin, so a fixed Y offset makes scaled Slimes float.
            const enemySpawnY=slimeRootWorldY;
            if (arenaBounds) {
                // Keep the entire scaled Slime inside the authored arena, not just
                // its transform origin. Havok can pin an enemy against a wall when
                // any part of its body starts/interpolates through that wall.
                enemy.position.copyFromFloats(0,enemySpawnY,0);
                enemy.computeWorldMatrix?.(true);
                const enemyMeshes=[enemy,...(enemy.getChildMeshes?.(false)||[])].filter(mesh=>mesh?.getBoundingInfo?.());
                let enemyMinimumY=Number.POSITIVE_INFINITY;
                let enemyMinimumX=Number.POSITIVE_INFINITY;
                let enemyMaximumX=Number.NEGATIVE_INFINITY;
                let enemyMinimumZ=Number.POSITIVE_INFINITY;
                let enemyMaximumZ=Number.NEGATIVE_INFINITY;
                for(const enemyMesh of enemyMeshes){
                    enemyMesh.computeWorldMatrix?.(true);
                    const enemyBounds=enemyMesh.getBoundingInfo().boundingBox;
                    enemyMinimumY=Math.min(enemyMinimumY,enemyBounds.minimumWorld.y);
                    enemyMinimumX=Math.min(enemyMinimumX,enemyBounds.minimumWorld.x);
                    enemyMaximumX=Math.max(enemyMaximumX,enemyBounds.maximumWorld.x);
                    enemyMinimumZ=Math.min(enemyMinimumZ,enemyBounds.minimumWorld.z);
                    enemyMaximumZ=Math.max(enemyMaximumZ,enemyBounds.maximumWorld.z);
                }
                const enemyHalfWidth=Number.isFinite(enemyMinimumX)&&Number.isFinite(enemyMaximumX)
                    ? Math.max(0,(enemyMaximumX-enemyMinimumX)*.5)
                    : runtimeFixtureScale;
                const enemyHalfDepth=Number.isFinite(enemyMinimumZ)&&Number.isFinite(enemyMaximumZ)
                    ? Math.max(0,(enemyMaximumZ-enemyMinimumZ)*.5)
                    : runtimeFixtureScale;
                const wallClearance=worldSpaceAdapter.authoredDistanceToWorld(.20);
                const safeArenaBounds=worldSpaceAdapter.insetXZBounds(arenaBounds,enemyHalfWidth,enemyHalfDepth,wallClearance);
                const {minX,maxX,minZ,maxZ}=safeArenaBounds;
                const column=index%3;
                const row=Math.floor(index/3);
                enemy.position.x=minX+(maxX-minX)*((column+1)/4);
                enemy.position.z=minZ+(maxZ-minZ)*((row+1)/3);
                enemy.computeWorldMatrix?.(true);
                // Keep OpenRPG's authored Slime root height. The animation changes
                // child-mesh bounds, so grounding from minimumWorld every frame feeds
                // animation deformation back into locomotion and launches the Slime.
                enemy.position.y=slimeRootWorldY;
                enemy.computeWorldMatrix?.(true);
                enemy.resetRandomMovementTarget?.();
                console.info('[ifplayer-rpg] Slime final arena spawn', {
                    index,
                    position: { x: enemy.position.x, y: enemy.position.y, z: enemy.position.z },
                    safeBounds: { minX, maxX, minZ, maxZ },
                    halfWidth: enemyHalfWidth,
                    halfDepth: enemyHalfDepth
                });
                enemy.__cinterforgeArenaObserver=scene.onBeforeRenderObservable.add(()=>{
                    if (window.CINTERFORGE_RPG_SIMULATION_PAUSED === true) {
                        return;
                    }
                    if (!enemy || enemy.isDisposed?.()) {
                        try {
                            scene.onBeforeRenderObservable.remove(enemy.__cinterforgeArenaObserver);
                        } catch (_) {
                        }
                        enemy.__cinterforgeArenaObserver=null;
                        return;
                    }
                    const clampedX=Math.max(minX,Math.min(maxX,enemy.position.x));
                    const clampedZ=Math.max(minZ,Math.min(maxZ,enemy.position.z));
                    if (clampedX!==enemy.position.x || clampedZ!==enemy.position.z) {
                        enemy.position.x=clampedX;
                        enemy.position.z=clampedZ;
                    }
                    // Random movement is horizontal. Preserve the authored root Y;
                    // never recompute locomotion height from animated visual bounds.
                    enemy.position.y=slimeRootWorldY;
                });
            } else {
                const angle = Math.random() * Math.PI * 2;
                const radius = 28 + Math.random() * 34;
                enemy.position.copyFromFloats(origin.x + Math.cos(angle) * radius, enemySpawnY, origin.z + Math.sin(angle) * radius);
            }
            enemy.metadata = {
                ...(enemy.metadata || {
                }), displayName: `Mob ${index + 1}`, openRPGCombat: true, combatWave: true
            };
        });
        scene.__cinterforgeOpenRPGEnemies = enemies;
        window.CIPlayerCombatController?.OnWaveSpawned?.(enemies);
        this.Log?.('info', 'Combat wave spawned', {
            count: enemies.length
        });
        return enemies;
    }

    static OpenRPGPlayer() {
        try {
            return window.eval('(typeof PLAYER !== "undefined") ? PLAYER : null');
        } catch (_) {
            return null;
        }
    }

    static SetCombatTarget(target) {
        const record = target?.metadata?.combatTarget || target?.combatTarget || (target?.health ? target : null);
        const player = this.OpenRPGPlayer();
        if (!player || !record?.health) {
            return false;
        }
        if (player.target === record && this.combatTarget === record) {
            return true;
        }
        player.target = record;
        this.combatTarget = record;
        const hp = Math.max(0, Math.round(Number(record.health.health) || 0));
        const max = Math.max(0, Math.round(Number(record.health.maxHealth) || 0));
        this.SetStatus(`Combat \u00b7 ${record.name || 'Target'} \u00b7 HP ${hp}/${max}`);
        return true;
    }

    static ClearCombatTarget() {
        const player = this.OpenRPGPlayer();
        if (player && player.target === this.combatTarget) {
            player.target = null;
        }
        this.combatTarget = null;
        return true;
    }

    static EditorURL(path) {
        const base = this.RuntimeBase();
        return base ? `${base}/Authoring/${String(path || '').replace(/^\/+/, '')}` : '';
    }

    static SyncEditorOverlayBoundary() {
        const host = ifGetElementById('rpg-runtime');
        const palette = ifGetElementById('rpg-tool-palette');
        if (!host || !palette) {
            return 154;
        }
        const hostRect = host.getBoundingClientRect();
        const paletteRect = palette.getBoundingClientRect();
        const top = Math.max(0, Math.ceil(paletteRect.bottom - hostRect.top + 8));
        host.style.setProperty('--rpg-editor-overlay-top', `${top}px`);
        return top;
    }

    static OpenStandaloneEditor(path, label, {
        url = null
    }
        = {
        }) {
        const editorUrl = url || this.EditorURL(path);
        if (!editorUrl) {
            this.SetStatus(`${label} unavailable: RPG service unavailable`);
            return false;
        }
        const host = ifGetElementById('rpg-runtime');
        if (!host) {
            this.SetStatus(`${label} unavailable: RPG runtime host unavailable`);
            return false;
        }
        this.HideStandaloneEditor();
        this.SyncEditorOverlayBoundary();
        window.CIFPlayerInput?.ClearRPGHeldInput?.();
        window.CIFPlayerInput?.ExitRPGPointerLock?.();
        // Retained standalone editors are isolated documents, but they belong to
        // the IFPlayer workspace. Embed them as an object-backed overlay instead
        // of spawning a browser window. This preserves the zero-iframe RPG
        // architecture while we progressively convert editor implementations to
        // direct same-scene modules.
        const overlay = document.createElement('section');
        overlay.className = 'rpg-editor-overlay rpg-document-editor-overlay';
        overlay.setAttribute('aria-label', label);
        const header = document.createElement('header');
        header.className = 'rpg-document-editor-header';
        const title = document.createElement('strong');
        title.textContent = label;
        const close = document.createElement('button');
        close.type = 'button';
        close.textContent = '\u00d7';
        close.setAttribute('aria-label', `Close ${label}`);
        header.append(title, close);
        const object = document.createElement('object');
        object.className = 'rpg-document-editor-object';
        object.type = 'text/html';
        object.data = editorUrl;
        object.setAttribute('aria-label', label);
        overlay.append(header, object);
        close.addEventListener('click', () => this.HideStandaloneEditor());
        object.addEventListener('error', () => this.SetStatus(`${label} failed to load`));
        // Standalone editor documents keep their own focus. Keyboard events inside
        // <object> do not bubble into IFPlayer, so forward the reserved editor
        // shortcuts explicitly. This makes Ctrl+1..Ctrl+7 true toggles even while
        // the Character/Animation/Projectile/VFX document itself has focus.
        object.addEventListener('load', () => {
            try {
                const childWindow = object.contentWindow;
                if (!childWindow || childWindow.__CINTERFORGE_EDITOR_SHORTCUT_FORWARDING) {
                    return;
                }
                childWindow.__CINTERFORGE_EDITOR_SHORTCUT_FORWARDING = true;
                childWindow.addEventListener('keydown', event => {
                    const code = String(event?.code || '');
                    if (event?.ctrlKey && !event?.metaKey && !event?.altKey && /^Digit[1-7]$/.test(code)) {
                        const editorByDigit = {
                            Digit1: 'character', Digit2: 'physics', Digit3: 'npc-dialog', Digit4: 'skill', Digit5: 'projectile', Digit6: 'effect', Digit7: 'vfx'
                        };
                        event.preventDefault?.();
                        event.stopImmediatePropagation?.();
                        const editor = editorByDigit[code];
                        if (editor) {
                            void this.OpenEditorTool(editor);
                        }
                    }
                }, true);
            } catch (error) {
                console.warn('[ifplayer-rpg] editor shortcut forwarding unavailable', error);
            }
        });
        host.appendChild(overlay);
        this.standaloneEditor = {
            overlay, object, label, url: editorUrl
        };
        this.SetStatus(`${this.ModeLabel(this.interactionMode)} \u00b7 ${label}`);
        return true;
    }

    static HideStandaloneEditor() {
        try {
            this.standaloneEditor?.overlay?.remove?.();
        } catch (_) {
        }
        this.standaloneEditor = null;
        return true;
    }

    static async OpenNPCEditor() {
        const runtime = this.manager?.activeScene;
        if (!runtime) {
            this.SetStatus('Build \u00b7 NPC Editor unavailable until the scene is ready');
            return false;
        }
        const base = this.RuntimeBase();
        const mod = await import(`${base}/Runtime/Engine/NPC/npc.js?cinterforge_editor=1`);
        const target = window.CIPlayerInteraction?.current?.target;
        const mesh = target?.pickedMesh || target?.mesh || target;
        const npc = mesh?.metadata?.npc || mesh?.metadata?.npcInstance || mesh?.npc || target?.npc || null;
        const menu = document.getElementById('npc-menu') || mod.createNPCMenu?.();
        if (!npc || !menu?.show) {
            this.SetStatus('Build \u00b7 NPC Editor \u00b7 target an NPC with V, then press J');
            return false;
        }
        window.CIFPlayerInput?.ClearRPGHeldInput?.();
        window.CIFPlayerInput?.ExitRPGPointerLock?.();
        menu.show(npc, 18, 72);
        this.SetStatus(`Build \u00b7 NPC Editor \u00b7 ${npc.name || 'NPC'}`);
        return true;
    }

    static async OpenNPCDialogEditor() {
        if (this.npcDialogEditor) {
            this.HideNPCDialogEditor();
            return true;
        }
        const scene = this.manager?.activeScene;
        const host = ifGetElementById('rpg-runtime');
        const base = this.RuntimeBase();
        if (!scene || !host || !base) {
            throw new Error('NPC Dialog Editor unavailable until the RPG scene is ready');
        }
        const target = window.CIPlayerInteraction?.current?.target;
        const targetMesh = target?.pickedMesh || target?.mesh || target;
        const targetNPC = targetMesh?.metadata?.npc || targetMesh?.metadata?.npcInstance || targetMesh?.npc || target?.npc || null;
        const npcs = [];
        for (const mesh of scene.meshes || []) {
            const npc = mesh?.metadata?.npc || mesh?.metadata?.npcInstance || mesh?.npc || null;
            if (npc && !npcs.includes(npc)) {
                npcs.push(npc);
            }
        }
        if (targetNPC && !npcs.includes(targetNPC)) {
            npcs.unshift(targetNPC);
        }
        const mod = await import(`${base}/Authoring/editors/NPCDialogEditor.js?cinterforge_editor=1`);
        this.SyncEditorOverlayBoundary();
        window.CIFPlayerInput?.ClearRPGHeldInput?.();
        window.CIFPlayerInput?.ExitRPGPointerLock?.();
        this.npcDialogEditor = mod.createNPCDialogEditor({
            host, npcs, selectedNPC: targetNPC || npcs[0] || null, ifConnections: [], onChange: npc => {
                try {
                    npc.dialogRevision = (Number(npc.dialogRevision) || 0) + 1;
                } catch (_) {
                }
            }, onClose: () => {
                this.npcDialogEditor = null;
            }
        });
        this.SetStatus(`Build \u00b7 NPC Dialog Editor${targetNPC?.name ? ` \u00b7 $ {
            targetNPC.name
        }
        `: ''}`);
        return true;
    }

    static HideNPCDialogEditor() {
        const editor = this.npcDialogEditor;
        this.npcDialogEditor = null;
        try {
            editor?.root?.remove?.();
        } catch (_) {
        }
        return true;
    }

    static async DefaultRegressionCharacterURL(_options = {}) {
        const asset = await this.ResolveRPGAsset('defaultCharacter');
        return asset.modelUrl;
    }

    static RegressionAnimationManifestURL() {
        return this.assetUrl('Animations/Default/humanoid_animation_manifest.json');
    }

    static async ResolveCharacterCreatorCharacter() {
        const selectedId = String(window.CIFAssetBrowser?.selectedCharacterId || document.querySelector('#asset-character-picker')?.value || '').trim();
        if (selectedId) return {
            id: selectedId, label: 'selected Mixamo character', modelUrl: ''
        };
        // Prefer the user's local Abe entry when it is available, but the repo now
        // owns the permanent DefaultCharacter.glb so Character
        // Creator/VAT remain usable even before the local Mixamo library is loaded.
        if (window.CIFRuntime?.assetCommand) {
            try {
                const payload = await CIFRuntime.assetCommand({
                    operation: 'search', provider: 'library', kind: '3d', q: 'Abe', limit: 120
                });
                const rows = Array.isArray(payload?.results) ? payload.results : [];
                const abe = rows.find(row => String(row?.name || row?.title || '').trim().toLowerCase() === 'abe');
                const id = String(abe?.id || '').trim();
                if (id) {
                    if (window.CIFAssetBrowser) {
                        CIFAssetBrowser.selectedCharacterId = id;
                    }
                    const picker = document.querySelector('#asset-character-picker');
                    if (picker && [...picker.options].some(option => String(option.value) === id)) {
                        picker.value = id;
                    }
                    return {
                        id, label: 'Abe', modelUrl: ''
                    };
                }
            } catch (error) {
                console.warn('[ifplayer-rpg] Abe library lookup failed; using shared DefaultCharacter', error);
            }
        }
        const modelUrl = await this.DefaultRegressionCharacterURL({ blockifyOnly: false });
        if (!modelUrl) {
            throw new Error('Shared DefaultCharacter is unavailable because the RPG runtime is not active');
        }
        return {
            id: 'DefaultCharacter', label: 'Abe \u00b7 DefaultCharacter', modelUrl
        };
    }

    static async OpenCharacterEditor({
        characterId = '', characterLabel = ''
    }
        = {
        }) {
        const explicitId = String(characterId || '').trim();
        const character = explicitId ? {
            id: explicitId, label: String(characterLabel || explicitId)
        }
            : await this.ResolveCharacterCreatorCharacter();
        if (window.CIFAssetBrowser && character.id !== 'DefaultCharacter') {
            CIFAssetBrowser.selectedCharacterId = character.id;
        }
        const picker = document.querySelector('#asset-character-picker');
        if (picker && [...picker.options].some(option => String(option.value) === character.id)) {
            picker.value = character.id;
        }
        const directModel = String(character.modelUrl || '').trim();
        if (!directModel && !window.CIFRuntime?.stagedAssetUrl) {
            throw new Error('Character Editor asset staging is unavailable for the selected library character');
        }
        const staged = directModel || await CIFRuntime.stagedAssetUrl('preview-model', {
            kind: '3d', id: character.id
        });
        const animations = this.RegressionAnimationManifestURL();
        if (!animations) {
            throw new Error('Character Editor animation contract is unavailable');
        }
        const url = this.EditorURL(`editors/CharacterEditor.html?model=${encodeURIComponent(staged)}&animations=${encodeURIComponent(animations)}&character=${encodeURIComponent(character.id)}&label=${encodeURIComponent(character.label)}`);
        if (!url) {
            return false;
        }
        const opened = this.OpenStandaloneEditor('', `Character Editor \u00b7 ${character.label}`, {
            url
        });
        if (opened) this.SetStatus(`Build \u00b7 Character Editor \u00b7 ${character.label}`);
        return opened;
    }

    static OpenCharacterCreator(options = {
    }) {
        return this.OpenCharacterEditor(options);
    }

    static async OpenCharacterAnimations() {
        const character = await this.ResolveCharacterCreatorCharacter();
        const directModel = String(character.modelUrl || '').trim();
        if (!directModel && !window.CIFRuntime?.stagedAssetUrl) {
            throw new Error('Character Animations asset staging is unavailable for the selected library character');
        }
        const staged = directModel || await CIFRuntime.stagedAssetUrl('preview-model', {
            kind: '3d', id: character.id
        });
        const animations = this.RegressionAnimationManifestURL();
        if (!animations) {
            throw new Error('Character Animations animation contract is unavailable');
        }
        const url = this.EditorURL(`editors/CharacterAnimations.html?model=${encodeURIComponent(staged)}&animations=${encodeURIComponent(animations)}&character=${encodeURIComponent(character.id)}&label=${encodeURIComponent(character.label)}`);
        if (!url) {
            return false;
        }
        const opened = this.OpenStandaloneEditor('', `Character Animations \u00b7 ${character.label}`, {
            url
        });
        if (opened) this.SetStatus(`Build \u00b7 Character Animations \u00b7 ${character.label}`);
        return opened;
    }

    static OpenPhysicsEditor() {
        return this.OpenStandaloneEditor('editors/PhysicsEditor.html', 'Physics Editor');
    }

    static async LoadPhysicsSettings(force = false) {
        const defaults = { walkSpeed: 2.0, sprintMultiplier: 1.5, groundAcceleration: 18.0, groundDeceleration: 24.0, airControl: 0.35, jumpVelocity: 8.4, flightVerticalSpeed: 3.0, lookSpeed: 1.0, animationSpeed: 1.0 };
        const authored = await CIFWorldStore.physicsSettings('', force);
        const settings = { ...defaults, ...authored };
        window.CINTERFORGE_RPG_LOCOMOTION_SETTINGS = { ...(window.CINTERFORGE_RPG_LOCOMOTION_SETTINGS || {}), ...settings };
        return { ...settings };
    }

    static async ApplyPhysicsSettings(values, persist = false) {
        const settings = window.CINTERFORGE_RPG_LOCOMOTION_SETTINGS ||= {};
        for (const [key, value] of Object.entries(values || {})) {
            const n = Number(value);
            if (Number.isFinite(n)) {
                settings[key] = n;
            }
        }
        if (persist) {
            const persisted = await CIFWorldStore.savePhysicsSettings(settings);
            Object.assign(settings, persisted);
        }
        return { ...settings };
    }

    static OpenVATEditor() {
        return this.OpenPhysicsEditor();
    }

    static OpenOrbEditor() {
        return this.OpenVFXEditor();
    }

    static OpenProjectileEditor() {
        return this.OpenStandaloneEditor('editors/ProjectileEditor.html', 'Projectile Editor');
    }

    static OpenVFXEditor() {
        return this.OpenStandaloneEditor('editors/VFXEditor.html', 'VFX Editor');
    }

    static async ToggleEffectEditor() {
        if (this.effectEditor) {
            this.HideEffectEditor();
            return true;
        }
        const runtime = await this.EnsureCombatRuntime();
        const scene = this.manager?.activeScene;
        const host = ifGetElementById('rpg-runtime');
        if (!scene || !host) {
            throw new Error('Effect Editor unavailable');
        }
        const {
            createEffectEditor
        }
            = await import(`${this.RuntimeBase()}/Authoring/editors/EffectEditor.js?cinterforge_editor=1`);
        if (typeof createEffectEditor !== 'function') {
            throw new Error('Effect Editor unavailable');
        }
        window.CIFPlayerInput?.ClearRPGHeldInput?.();
        window.CIFPlayerInput?.ExitRPGPointerLock?.();
        this.SyncEditorOverlayBoundary();
        const overlay = document.createElement('div');
        overlay.id = 'cinterforge-rpg-effect-editor';
        overlay.className = 'rpg-editor-overlay';
        const mount = document.createElement('div');
        mount.id = 'effect-editor-container';
        overlay.appendChild(mount);
        host.appendChild(overlay);
        try {
            const app = createEffectEditor('effect-editor', scene);
            const instance = app.mount('#effect-editor-container');
            instance?.show?.();
            this.effectEditor = {
                app, instance, overlay
            };
        } catch (error) {
            overlay.remove();
            throw error;
        }
        this.SetStatus('Combat \u00b7 Effect Editor');
        return true;
    }

    static HideEffectEditor() {
        const editor = this.effectEditor;
        if (editor) {
            try {
                editor.instance?.hide?.();
            } catch (_) {
            }
            try {
                editor.app?.unmount?.();
            } catch (_) {
            }
            try {
                editor.overlay?.remove?.();
            } catch (_) {
            }
        }
        this.effectEditor = null;
        return true;
    }

    static ToggleSpellBuilder() {
        if (this.spellBuilder) {
            this.HideSpellBuilder();
            return true;
        }
        const canvas = window.CIFMapRuntime?.GetLiveBabylonWorld?.()?.canvas || ifGetElementById('map-canvas') || ifGetElementById('ifplayer-rpg-canvas');
        const host = ifGetElementById('rpg-runtime') || canvas?.parentElement || document.body;
        if (!host) {
            return false;
        }
        if (host !== document.body && getComputedStyle(host).position === 'static') {
            host.style.position = 'relative';
        }
        window.CIFPlayerInput?.ClearRPGHeldInput?.();
        window.CIFPlayerInput?.ExitRPGPointerLock?.();
        const overlay = document.createElement('div');
        overlay.id = 'rpg-spell-builder';
        overlay.innerHTML = `<header><strong>Spell Builder</strong><button type="button" data-close aria-label="Close">\u00d7</button></header>
                  <div class="rpg-spell-builder-note">Create a combat spell for the Combat hotbar.</div>
                  <label><span>Name</span><input data-name value="Custom Spell"></label>
                  <label><span>Damage</span><input data-damage type="number" min="1" step="1" value="10"></label>
                  <label><span>Range</span><input data-range type="number" min="1" step="1" value="200"></label>
                  <button type="button" data-save>Save Spell</button><div class="rpg-spell-list" data-list></div>`;
        host.appendChild(overlay);
        const render = () => {
            const list = overlay.querySelector('[data-list]');
            if (!list) {
                return;
            }
            const rows = this.LoadCustomSpells();
            list.innerHTML = rows.map((row, index) => `<div><strong>${String(row.name || 'Spell')}</strong><small>${Number(row.damage) || 1} dmg \u00b7 ${Number(row.range) || 200} range</small><button type="button" data-delete="${index}">Delete</button></div>`).join('') || '<div><small>No custom spells yet.</small></div>';
            list.querySelectorAll('[data-delete]').forEach(button => button.addEventListener('click', () => {
                rows.splice(Number(button.dataset.delete), 1);
                this.SaveCustomSpells();
                render();
            }));
        };
        overlay.querySelector('[data-close]')?.addEventListener('click', () => this.HideSpellBuilder());
        overlay.querySelector('[data-save]')?.addEventListener('click', () => {
            const name = String(overlay.querySelector('[data-name]')?.value || 'Custom Spell').trim() || 'Custom Spell';
            const damage = Math.max(1, Number(overlay.querySelector('[data-damage]')?.value) || 1);
            const range = Math.max(1, Number(overlay.querySelector('[data-range]')?.value) || 200);
            const rows = this.LoadCustomSpells();
            rows.push({
                id: `custom-${Date.now()}`, name, kind: name, damage, range, builtin: false
            });
            this.SaveCustomSpells();
            render();
            this.SetStatus(`Combat \u00b7 Spell saved \u00b7 ${name}`);
        });
        render();
        this.spellBuilder = {
            overlay
        };
        this.SetStatus('Combat \u00b7 Spell Builder');
        return true;
    }

    static HideSpellBuilder() {
        try {
            this.spellBuilder?.overlay?.remove?.();
        } catch (_) {
        }
        this.spellBuilder = null;
        return true;
    }

    static CanonicalEditorTool(tool) {
        const name = String(tool || '').toLowerCase();
        if (name === 'vat') {
            return 'physics';
        }
        if (name === 'npc') {
            return 'npc-dialog';
        }
        if (name === 'orb') {
            return 'vfx';
        }
        return name;
    }

    static ActiveEditorTool() {
        if (this.npcDialogEditor) {
            return 'npc-dialog';
        }
        if (this.stockSpellBuilder) {
            return 'skill';
        }
        if (this.effectEditor) {
            return 'effect';
        }
        const standalone = String(this.standaloneEditor?.tool || '');
        if (standalone) {
            return standalone;
        }
        return '';
    }

    static CloseEditorTools() {
        this.HideNPCDialogEditor();
        this.HideSkillEditor();
        this.HideEffectEditor();
        this.HideStandaloneEditor();
        // Blockbench is also an in-game authoring surface. If it is active, a
        // seven-tool editor selection takes ownership of the editing surface.
        try {
            window.CIFAssetBrowser?.CloseBlockbench?.(true);
        } catch (_) {
        }
        return true;
    }

    static async OpenEditorTool(tool) {
        const name = this.CanonicalEditorTool(tool);
        const current = this.ActiveEditorTool();
        try {
            // Every button/shortcut is a true toggle. Selecting the current tool
            // closes it; selecting a different tool closes the current surface
            // first so there is never more than one RPG editor open at a time.
            if (current === name) {
                this.CloseEditorTools();
                this.SetStatus(`${this.ModeLabel(this.interactionMode)} \u00b7 ${name} editor closed`);
                return true;
            }
            this.CloseEditorTools();
            let opened = false;
            if (name === 'character') {
                opened = await this.OpenCharacterEditor();
            }
            else if (name === 'physics') opened = this.OpenPhysicsEditor();
            else if (name === 'npc-dialog') opened = await this.OpenNPCDialogEditor();
            else if (name === 'skill') opened = await this.ToggleSkillEditor();
            else if (name === 'projectile') opened = this.OpenProjectileEditor();
            else if (name === 'effect') opened = await this.ToggleEffectEditor();
            else if (name === 'vfx') opened = this.OpenVFXEditor();
            if (opened && this.standaloneEditor) {
                this.standaloneEditor.tool = name;
            }
            return opened;
        } catch (error) {
            this.SetStatus(`${name || 'Editor'} failed: ${error?.message || error}`);
            console.error(error);
        }
        return false;
    }

    static FindStockSpellBuilder() {
        const candidates = ['toggleSpellBuilder', 'showSpellBuilder', 'openSpellBuilder', 'createSpellBuilder', 'spellBuilder'];
        for (const name of candidates) {
            const value = window[name];
            if (typeof value === 'function') return {
                kind: 'function', name, value
            };
            if (value?.show && typeof value.show === 'function') return {
                kind: 'object', name, value
            };
        }
        // Some OpenRPG revisions expose the spell authoring screen as DOM UI.
        const node = document.querySelector('[data-spell-builder],#spell-builder,#spellBuilder,.spell-builder,.spellBuilder,[data-magic-builder],#magic-builder,#magicBuilder');
        if (node) return {
            kind: 'node', name: 'dom', value: node
        };
        // Other revisions build the screen entirely with Babylon GUI.  Those
        // controls never appear in document.querySelector(), so inspect only the
        // active OpenRPG GUI tree and locate an explicit spell/magic builder
        // container.  We do not synthesize input here; M is still owned by
        // CIFPlayerInput and this method only shows/hides already-authored UI.
        try {
            const gui = this.manager?.activeGUI || this.manager?.guiTextures?.get?.(this.manager?.activeScene);
            const root = gui?.rootContainer;
            const controls = root?.getDescendants?.(false) || root?.children || [];
            const normalize = v => String(v || '').trim().toLowerCase();
            const explicit = controls.find(control => {
                const name = normalize(control?.name);
                const text = normalize(control?.text);
                const tag = normalize(control?.metadata?.role || control?.metadata?.type || control?.metadata?.id);
                const value = `${name} ${text} ${tag}`;
                return value.includes('spell builder') || value.includes('spellbuilder') || value.includes('magic builder') || value.includes('magicbuilder');
            });
            if (explicit) return {
                kind: 'gui', name: explicit.name || 'babylon-gui', value: explicit
            };
        } catch (_) {
        }
        // A local OpenRPG fork may publish its builder through scene metadata.
        try {
            const metadata = this.manager?.activeScene?.metadata || {
            };
            for (const key of ['spellBuilder', 'spellbuilder', 'magicBuilder', 'magicbuilder']) {
                const value = metadata[key];
                if (value?.show && typeof value.show === 'function') return {
                    kind: 'object', name: key, value
                };
                if (value && ('isVisible' in value || 'isEnabled' in value)) return {
                    kind: 'gui', name: key, value
                };
            }
        } catch (_) {
        }
        return null;
    }

    static LoadCustomSpells() {
        if (Array.isArray(this.customSpells)) {
            return this.customSpells;
        }
        try {
            this.customSpells = JSON.parse(localStorage.getItem('cinterforge.if.rpg.spells.v1') || '[]');
        } catch (_) {
            this.customSpells = [];
        }
        if (!Array.isArray(this.customSpells)) {
            this.customSpells = [];
        }
        return this.customSpells;
    }

    static SaveCustomSpells() {
        try {
            localStorage.setItem('cinterforge.if.rpg.spells.v1', JSON.stringify(this.LoadCustomSpells()));
        } catch (_) {
        }
        window.CIPlayerInventory?.RefreshCombatSlots?.();
        window.CIPlayerInventory?.Render?.();
    }

    static GetSpellDescriptors() {
        return [{
            id: 'fireball', name: 'Fireball', kind: 'Fireball', type: 'spell', builtin: true, damage: 8, range: 200
        }, ...this.LoadCustomSpells().map(row => ({
            ...row, type: 'spell', builtin: false
        }))];
    }

    static CombatStats() {
        const player = this.OpenRPGPlayer();
        const source = player?.stats || player || {
        };
        const finite = value => Number.isFinite(Number(value)) ? Number(value) : null;
        return {
            health: finite(player?.health?.health), maxHealth: finite(player?.health?.maxHealth), attack: finite(source.attack ?? source.attackPower), defense: finite(source.defense ?? source.defence), strength: finite(source.strength)
        };
    }
    // Combat targeting belongs to the playable scene, not to an editor-only
    // selection side effect.  The retained OWB enemy helper can set PLAYER.target,
    // but first-person combat must also work when no outline/selection callback has
    // fired. Acquire the closest live native enemy in front of the active camera.
    static AcquireCombatTarget(maxRange = 45) {
        const player = this.OpenRPGPlayer();
        const scene = this.manager?.activeScene;
        const B = window.CINTERFORGE_RPG_BABYLON || window.BABYLON;
        if (!player || !scene || !B) {
            return null;
        }
        const carrier = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT?.dummyAggregate?.transformNode;
        const origin = carrier?.getAbsolutePosition?.() || carrier?.position || player?.getAbsolutePosition?.() || player?.position;
        const camera = scene.activeCamera;
        if (!origin || !camera) {
            return null;
        }
        let forward;
        try {
            forward = camera.getForwardRay?.(1)?.direction?.clone?.();
        } catch (_) {
        }
        if (!forward) try {
            forward = camera.getFrontPosition(1).subtract(camera.position).normalize();
        } catch (_) {
        }
        if (!forward) {
            return null;
        }
        forward.y = 0;
        if (forward.lengthSquared?.() > 1e-8) {
            forward.normalize();
        }
        let best = null, bestDistance = Infinity;
        for (const enemy of (scene.__cinterforgeOpenRPGEnemies || [])) {
            if (!enemy?.health?.isAlive) {
                continue;
            }
            const p = enemy.getAbsolutePosition?.() || enemy.position;
            if (!p) {
                continue;
            }
            const delta = p.subtract(origin), distance = delta.length();
            if (distance > maxRange || distance < 1e-6) {
                continue;
            }
            const flat = new B.Vector3(delta.x, 0, delta.z);
            if (flat.lengthSquared() <= 1e-8) {
                continue;
            }
            flat.normalize();
            if (B.Vector3.Dot(forward, flat) < 0.20) {
                continue;
            }
            if (distance < bestDistance) {
                best = enemy;
                bestDistance = distance;
            }
        }
        if (best) {
            player.target = best;
            this.combatTarget = best;
        }
        return best;
    }

    static async RunWeaponCombatAction(spellKey, label = 'Sword') {
        return window.CIPlayerCombatController?.Attack?.(spellKey, label) ?? false;
    }

    static AttackSword() {
        return this.RunWeaponCombatAction('quickSwing', 'Sword');
    }

    static ComboCombatAction() {
        return this.RunWeaponCombatAction('quickSwing', 'Combo');
    }

    static HeavyCombatAction() {
        return this.RunWeaponCombatAction('heavySwing', 'Heavy Attack');
    }

    static PrimaryCombatAction() {
        if (window.CIPlayerInventory?.HotbarMode?.() !== 'combat') {
            return false;
        }
        const item = window.CIPlayerInventory?.SelectedItem?.();
        if (item?.type === 'weapon') {
            void this.AttackSword();
            return true;
        }
        if (item?.type === 'spell') {
            void this.CastSpellDescriptor(item);
            return true;
        }
        return false;
    }

    static async CastSpellDescriptor(item) {
        if (!item || item.type !== 'spell') {
            return false;
        }
        const runtime = await this.EnsureCombatRuntime();
        const player = this.OpenRPGPlayer();
        if (!player?.health) {
            this.SetStatus('Combat \u00b7 player health unavailable');
            return false;
        }
        if (!player?.target?.health) {
            this.SetStatus(`Combat \u00b7 ${item.name || 'spell'} \u00b7 no target`);
            return false;
        }
        const target = player.target;
        const before = Number(target.health.health);
        if (item.builtin && item.id === 'fireball') {
            runtime.SPELLS.fireball.cast(player.health, target.health);
        }
        else {
            const damage = Math.max(1, Number(item.damage) || 1), range = Math.max(1, Number(item.range) || 200);
            const spell = new runtime.Spell(String(item.name || 'Spell'), [new runtime.Effect('damage', damage)], 'fireballAnimation', 'fireballVFX', range);
            spell.cast(player.health, target.health);
        }
        const after = Number(target.health.health);
        if (Number.isFinite(before) && Number.isFinite(after) && after < before) {
            this.SetStatus(`Combat \u00b7 ${item.name || item.kind || 'spell'} hit \u00b7 ${target.name || 'Enemy'} HP ${Math.max(0, Math.round(after))}/${Math.round(Number(target.health.maxHealth) || before)}`);
            return true;
        }
        this.SetStatus(`Combat \u00b7 ${item.name || item.kind || 'spell'} missed/out of range \u00b7 ${target.name || 'Enemy'}`);
        return false;
    }

    static UseSelectedCombatItem() {
        if (window.CIPlayerInventory?.HotbarMode?.() !== 'combat') {
            return false;
        }
        const item = window.CIPlayerInventory?.SelectedItem?.();
        if (item?.type === 'spell') {
            void this.CastSpellDescriptor(item);
            return true;
        }
        if (item?.type === 'weapon') {
            this.SetStatus('Combat \u00b7 Sword \u00b7 left click to attack');
            return true;
        }
        return false;
    }

    static async ToggleSkillEditor() {
        if (this.stockSpellBuilder) {
            this.HideSkillEditor();
            this.SetStatus(`${this.ModeLabel(this.mode)} \u00b7 Skill Maker closed`);
            return true;
        }
        const runtime = await this.EnsureCombatRuntime();
        const scene = this.manager?.activeScene;
        if (!scene) {
            throw new Error('RPG scene unavailable');
        }
        const {
            createSkillEditor
        }
            = await import(`${this.RuntimeBase()}/Authoring/editors/SkillEditor.js?cinterforge_editor=1`);
        if (typeof createSkillEditor !== 'function') {
            throw new Error('Skill Editor unavailable');
        }
        window.CIFPlayerInput?.ClearRPGHeldInput?.();
        window.CIFPlayerInput?.ExitRPGPointerLock?.();
        const host = ifGetElementById('rpg-runtime');
        if (!host) {
            throw new Error('RPG runtime host unavailable');
        }
        const overlay = document.createElement('div');
        overlay.id = 'cinterforge-rpg-skill-maker';
        this.SyncEditorOverlayBoundary();
        overlay.style.cssText = 'position:absolute;left:0;right:0;top:var(--rpg-editor-overlay-top,154px);bottom:0;z-index:40;pointer-events:none;overflow:hidden;padding:14px;box-sizing:border-box;';
        const mount = document.createElement('div');
        mount.id = 'skill-editor-container';
        mount.style.cssText = 'position:relative;width:100%;height:100%;pointer-events:auto;overflow:hidden;border:1px solid rgba(224,176,87,.65);border-radius:12px;background:rgba(8,7,6,.94);box-shadow:0 18px 48px rgba(0,0,0,.55),inset 0 0 0 1px rgba(255,223,162,.08);';
        const close = document.createElement('button');
        close.type = 'button';
        close.className = 'rpg-skill-editor-close';
        close.textContent = '\u00d7';
        close.setAttribute('aria-label', 'Close Skill Editor');
        close.style.cssText = 'position:absolute;top:20px;right:20px;z-index:3;width:32px;height:32px;border-radius:7px;border:1px solid rgba(224,176,87,.65);background:rgba(20,15,10,.94);color:#f2d7a2;font:24px/28px system-ui,sans-serif;cursor:pointer;pointer-events:auto;';
        close.addEventListener('click', () => this.HideSkillEditor());
        overlay.append(mount, close);
        host.appendChild(overlay);
        try {
            const app = createSkillEditor('skill-editor', scene);
            const instance = app.mount('#skill-editor-container');
            instance?.show?.();
            this.stockSpellBuilder = {
                kind: 'cinterforge-skill-editor', app, instance, overlay
            };
        } catch (error) {
            overlay.remove();
            throw error;
        }
        this.SetStatus('Combat \u00b7 Skill Editor');
        return true;
    }

    static HideSkillEditor() {
        const editor = this.stockSpellBuilder;
        if (editor) {
            try {
                editor.instance?.hide?.();
            } catch (_) {
            }
            try {
                editor.app?.unmount?.();
            } catch (_) {
            }
            try {
                editor.overlay?.remove?.();
            } catch (_) {
            }
        }
        this.stockSpellBuilder = null;
        return true;
    }

    static ToggleDebug() {
        const scene = this.manager?.activeScene || (this.manager?.scenes || [])[0];
        if (!scene?.debugLayer) {
            this.SetStatus(`${this.ModeLabel(this.mode)} \u00b7 debug unavailable`);
            return;
        }
        try {
            if (scene.debugLayer.isVisible?.()) {
                scene.debugLayer.hide();
                this.SetStatus(`${this.ModeLabel(this.mode)} \u00b7 debug off`);
            } else {
                scene.debugLayer.show({
                    overlay: true
                });
                this.SetStatus(`${this.ModeLabel(this.mode)} \u00b7 debug on`);
            }
        } catch (error) {
            this.SetStatus(`${this.ModeLabel(this.mode)} \u00b7 debug failed: ${error?.message || error}`);
        }
    }

    static Resize() {
        this.SyncEditorOverlayBoundary();
        const manager = this.manager;
        const canvas = (window.CIFMapRuntime?.GetLiveBabylonWorld?.()?.canvas || ifGetElementById('map-canvas') || ifGetElementById('ifplayer-rpg-canvas'));
        if (!manager?.engine || !canvas) {
            return;
        }
        // The Tab game-mode transition changes the CSS size of the direct RPG
        // canvas. Babylon must resize its render buffer to the new client size;
        // otherwise the browser stretches the old buffer to fit the new layout.
        try {
            manager.engine.resize();
        } catch (_) {
        }
    }

    static OnHotbarModeChanged(mode) {
        if (mode === 'combat') {
            this.interactionMode = 'combat';
        }
        else if (this.loadedSceneMode === 'ifplayer') this.interactionMode = 'build';
        const equipped = this.interactionMode === 'combat';
        window.CINTERFORGE_RPG_WEAPON_EQUIPPED = equipped;
        const firstPerson = !!window.CINTERFORGE_RPG_INPUT_STATE?.pointerLocked;
        try {
            this.combatSword?.setEnabled?.(equipped && !firstPerson);
        } catch (_) {
        }
        try {
            window.CINTERFORGE_RPG_VIEWMODEL_ROOT?.setEnabled?.(equipped && firstPerson);
        } catch (_) {
        }
        try {
            window.CINTERFORGE_RPG_HELD_VIEWMODEL_MESH?.setEnabled?.(equipped && firstPerson);
        } catch (_) {
        }
        this.UpdateModeButtons();
    }

    static UpdateModeButtons() {
        const browser = ifGetElementById('rpg-browser');
        if (browser) {
            browser.dataset.rpgSceneMode = this.mode;
            browser.dataset.rpgInteractionMode = this.interactionMode;
        }
        ifQuerySelectorAll('[data-rpg-mode-switch]').forEach(button => {
            const active = String(button.dataset.rpgModeSwitch || '') === this.interactionMode;
            button.classList.toggle('active', active);
            button.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
    }

    static ToggleView() {
        const doc = document, canvas = (window.CIFMapRuntime?.GetLiveBabylonWorld?.()?.canvas || ifGetElementById('map-canvas') || ifGetElementById('ifplayer-rpg-canvas'));
        if (!canvas) {
            return false;
        }
        if (doc.pointerLockElement === canvas) {
            doc.exitPointerLock?.();
            return true;
        }
        try {
            canvas.requestPointerLock?.();
            return true;
        } catch (_) {
            return false;
        }
    }

    static ToggleRuntimeUI() {
        this.runtimeUIHidden = !this.runtimeUIHidden;
        const hidden = !!this.runtimeUIHidden;
        const menu = ifGetElementById('mainMenu');
        if (menu) {
            menu.style.display = hidden ? 'none' : '';
        }
        const scene = this.manager?.activeScene;
        for (const name of ['mesh', 'base']) {
            try {
                const m = scene?.getMeshByName?.(name);
                if (m) {
                    m.isVisible = !hidden;
                }
            } catch (_) {
            }
        }
        this.SetStatus(`RPG UI ${hidden ? 'hidden' : 'visible'}`);
        return true;
    }

    static JumpToInspected() {
        const movement = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT;
        const target = window.PICKED_MESH || window.CIPlayerInteraction?.current?.target?.mesh || window.CIPlayerInteraction?.current?.target;
        const p = target?.getAbsolutePosition?.() || target?.position;
        if (!movement?.dummyAggregate?.jumpToPosition || !p) {
            this.SetStatus('No inspected object');
            return false;
        }
        movement.dummyAggregate.jumpToPosition(Number(p.x) || 0, Number(p.y) || 0, Number(p.z) || 0);
        return true;
    }

    static ToggleNavmeshDebug() {
        const mesh = this.manager?.activeScene?.getMeshByName?.('navmeshdebug');
        if (!mesh) {
            this.SetStatus('Navmesh debug unavailable');
            return false;
        }
        mesh.isVisible = !mesh.isVisible;
        return true;
    }

    static ResetToSpawn() {
        const d = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT?.dummyAggregate;
        d?.resetToSpawn?.();
        return !!d;
    }

    static JumpToOrigin() {
        const d = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT?.dummyAggregate;
        d?.jumpToSpawn?.();
        return !!d;
    }

    static SetInteractionMode(mode) {
        const next = mode === 'combat' ? 'combat' : 'build';
        this.interactionMode = next;
        window.CIPlayerInventory?.SetMode?.(next === 'combat' ? 'combat' : 'inventory', {
            notify: false
        });
        const equipped = next === 'combat';
        window.CINTERFORGE_RPG_WEAPON_EQUIPPED = equipped;
        const firstPerson = !!window.CINTERFORGE_RPG_INPUT_STATE?.pointerLocked;
        try {
            this.combatSword?.setEnabled?.(equipped && !firstPerson);
        } catch (_) {
        }
        try {
            window.CINTERFORGE_RPG_VIEWMODEL_ROOT?.setEnabled?.(equipped && firstPerson);
        } catch (_) {
        }
        try {
            window.CINTERFORGE_RPG_HELD_VIEWMODEL_MESH?.setEnabled?.(equipped && firstPerson);
        } catch (_) {
        }
        this.UpdateModeButtons();
        this.SetStatus(`${this.ModeLabel(next)} interaction \u00b7 ${next === 'combat' ? 'Sword / spells' : 'Inventory / build'}`);
        return true;
    }

    static ApplyInputMode(mode, {
        force = false
    }
        = {
        }) {
        const selected = mode === 'walk' ? mode : 'walk';
        if (!window.CIFPlayerInput) {
            return;
        }
        CIFPlayerInput.rpgMode = selected;
        CIFPlayerInput.save();
        CIFPlayerInput.SyncModeButtons();
        const runtime = ifGetElementById('rpg-runtime');
        if (runtime && this.manager && (force || this.runtimeReady)) {
            CIFPlayerInput.InstallRPGController(runtime, selected);
        }
    }


    static LiveAuthoredWorldAdapter(game, scene) {
        if (!scene || !window.CIFWorld) {
            throw new Error('Test requires the resident authored CIFWorld');
        }

        const BABYLON = window.CINTERFORGE_RPG_BABYLON || window.BABYLON;
        if (!BABYLON?.TransformNode || !BABYLON?.Vector3) {
            throw new Error('Test requires the shared Babylon runtime');
        }

        const makeStoryAdapter = storyAlias => {
            const canonicalWorld = window.CIFWorld.Current?.(storyAlias);
            if (!canonicalWorld?.rooms) {
                throw new Error(`Test has no resident authored CIFWorld for ${storyAlias}`);
            }

            const roomCenters = new Map();
            for (const room of canonicalWorld.rooms.values()) {
                const roomId = String(room?.canonical_room_id || room?.id || '').trim();
                if (!roomId) {
                    continue;
                }
                const worldXYZ = window.CIFWorld.WorldXYZ(storyAlias, room);
                roomCenters.set(roomId, new BABYLON.Vector3(
                    Number(worldXYZ[0]) || 0,
                    Number(worldXYZ[1]) || 0,
                    Number(worldXYZ[2]) || 0
                ));
            }

            const topology = canonicalWorld.topology || {};
            const topologyRooms = Array.isArray(topology.rooms) ? topology.rooms : [];
            const firstTopologyRoomId = String(
                topologyRooms[0]?.id || topologyRooms[0]?.room_id || ''
            ).trim();
            const entryRoomId = String(
                topology.entry_room_id ||
                topology.entryRoomId ||
                topology.start_room_id ||
                topology.startRoomId ||
                topology.start_room ||
                topology.startRoom ||
                firstTopologyRoomId
            ).trim();

            // This root is an identity coordinate adapter only. No authored Babylon
            // node is parented to it and no geometry is created beneath it.
            const root = new BABYLON.TransformNode(
                `cinterforge-live-authored-world-adapter-${storyAlias}`,
                scene
            );
            root.metadata = {
                ...(root.metadata || {}),
                cinterforgeLiveAuthoredWorldAdapter: true,
                game: storyAlias
            };

            return {
                scene,
                root,
                storyId: String(topology.story_id || topology.storyId || `STORY-${storyAlias}`),
                game: storyAlias,
                entryRoomId,
                roomCenters,
                // Preserve the immutable Story topology and authored datasets on the
                // adapter. Test presentation must not fall back to the first room merely
                // because it was handed this lightweight adapter instead of CIFWorld.
                topology: canonicalWorld.topology,
                worldData: canonicalWorld.worldData,
                coordinateSystem: canonicalWorld.coordinateSystem,
                map: { rooms: [...canonicalWorld.rooms.values()], connections: canonicalWorld.connections || [] },
                meshes: [],
                physics: [],
                creativeTerrains: [],
                canonicalWorld,
                authoredWorldAdapter: true
            };
        };

        const frobozz = typeof ifplayerFrobozzMode === 'function' && ifplayerFrobozzMode();
        if (!frobozz) {
            return makeStoryAdapter(game);
        }

        const hostedStories = new Map();
        for (const [storyAlias] of (window.CIFWorldStore?.storyEntries?.() || [])) {
            const alias = String(storyAlias || '').trim();
            if (!alias) {
                continue;
            }
            hostedStories.set(alias, makeStoryAdapter(alias));
        }
        if (!hostedStories.size) {
            throw new Error('Frobozz Test has no resident hosted authored Worlds');
        }

        const activeStory = String(
            window.CINTERFORGE_IF_SELECTED_STORY ||
            window.CINTERFORGE_IF_ACTIVE_GAME ||
            game ||
            ''
        ).trim();
        const activeAdapter = hostedStories.get(activeStory) || hostedStories.values().next().value;
        return {
            ...activeAdapter,
            storyId: 'STORY-Frobozz',
            game: 'frobozz',
            hostedStories,
            map: {
                rooms: [...hostedStories.values()].flatMap(story => story.map.rooms),
                connections: [...hostedStories.values()].flatMap(story => story.map.connections)
            },
            authoredWorldAdapter: true
        };
    }

    static async AttachLiveWorld(gameOverride = '') {
        this.Initialize();

        // Capture the resident world's identity before any asynchronous work starts.
        // Frobozz advances its selected child while project-open preparation is still
        // attaching shared RPG components. Re-reading activeGameKey() at the end of
        // that work can therefore ask a CCA scene to become Zork I. The attachment
        // belongs to the scene that existed when this operation began.
        const attachmentGame = String(
            gameOverride || (typeof activeGameKey === 'function' ? activeGameKey() : '')
        ).trim();

        if (this.manager?.componentsAttached && this.liveWorldReady) {
            return this.manager;
        }
        if (this.liveWorldAttachPromise) {
            return await this.liveWorldAttachPromise;
        }

        this.liveWorldAttachPromise = (async () => {
            await this.EnsureLibraries();
            await this.LoadPhysicsSettings(true);
            const sharedWorld = window.CIFMapRuntime?.GetLiveBabylonWorld?.();
            if (!sharedWorld?.engine || !sharedWorld?.scene || !sharedWorld?.canvas) {
                throw new Error('RPG component attachment requires the live CIFWorld Babylon context');
            }

            let manager = this.manager;
            if (!manager || manager.sharedWorld?.scene !== sharedWorld.scene) {
                const moduleUrl = new URL('Runtime/Engine/Play/CIFRPGRuntime.js?component-attach-20260930-2', document.baseURI).href;
                const { default: SceneManager } = await (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(moduleUrl);
                manager = new SceneManager('map-canvas', sharedWorld);
                this.manager = manager;
                window.SCENE_MANAGER = manager;
            }

            // Gameplay services attach FIRST. Physics is a component of the live
            // CIFWorld scene and must exist before CIFWorld realizes collidable room
            // geometry. The previous order started the expensive world realization
            // after constructing SceneManager but before attachComponents(), leaving
            // Test able to observe a manager with no Havok engine at all.
            await manager.attachComponents();
            if (!sharedWorld.scene.getPhysicsEngine?.()) {
                throw new Error('RPG component attachment completed without a Physics Engine');
            }

            // Map already owns the complete authored Babylon world. Test must attach
            // gameplay to that exact resident world; entering Test is never allowed to
            // call CIFWorld.EnsureLivePresentation() or CITestStoryWorld.Install().
            // Those APIs realize another Story presentation and were the reason F5
            // rebuilt hundreds of rooms/connectors instead of simply enabling RPG.
            // Map/Test preparation may outlive a Frobozz child selection change.
            // When the caller supplies the identity of the resident scene, keep that
            // identity authoritative instead of re-reading the mutable selector.
            const game = attachmentGame;
            const world = this.LiveAuthoredWorldAdapter(game, sharedWorld.scene);

            // Component attachment does not choose Test room geometry. Project
            // bootstrap prepares Test's generated room presentation immediately
            // after this step, then binds gameplay to that presentation.
            this.loadedSceneMode = 'ifplayer';
            this.mode = 'local-test';
            this.interactionMode = 'build';
            this.liveWorldReady = true;
            this.Log('info', 'RPG component system attached to CIFWorld', {
                game,
                meshCount: sharedWorld.scene.meshes?.length || 0,
                worldRooms: world.map?.rooms?.length || 0,
                physicsEngine: String(sharedWorld.scene.getPhysicsEngine?.()?.getPhysicsPluginName?.() || '')
            });
            return manager;
        })();

        try {
            return await this.liveWorldAttachPromise;
        } finally {
            this.liveWorldAttachPromise = null;
        }
    }

    static async PrepareLiveWorld({ testPresentations = null } = {}) {
        const liveWorld = window.CIFMapRuntime?.GetLiveBabylonWorld?.();
        if (!liveWorld?.scene || !liveWorld?.engine || !liveWorld?.canvas) {
            throw new Error('Cannot attach RPG before CIFWorld Babylon context exists');
        }

        const presentations = Array.isArray(testPresentations)
            ? testPresentations.filter(Boolean)
            : (Array.isArray(this.testSpatialPresentations) ? this.testSpatialPresentations.filter(Boolean) : []);
        if (!presentations.length) {
            throw new Error('Cannot prepare RPG services before Test room presentations exist');
        }

        this.testSpatialPresentations = presentations;
        const mapCamera = liveWorld.scene.activeCamera;
        await this.AttachLiveWorld();

        const activeStory = String(
            typeof activeGameKey === 'function' ? activeGameKey() : ''
        ).trim();
        const activePresentation = presentations.find(presentation =>
            String(presentation?.game || '').trim() === activeStory
        ) || presentations[0];
        if (!activePresentation?.authoredRooms?.length) {
            throw new Error('Active Test room presentation is missing generated rooms');
        }

        // Creative editing operates on the resident Blockified Terrain that Map
        // already loaded. Test adds its generated solid rooms/connectors, but never
        // reloads or duplicates Terrain.
        const residentCreativeTerrains = Array.from(
            window.CIFMapTerrain?.instances || window.CIFMapTerrain?.playInstances || []
        ).filter(terrain => terrain?.mesh && Array.isArray(terrain?.voxels));
        activePresentation.creativeTerrains = residentCreativeTerrains;
        activePresentation.creativeTerrain = residentCreativeTerrains[0] || null;
        if (window.CIFMapTerrain) {
            window.CIFMapTerrain.playInstances = residentCreativeTerrains.slice();
        }

        window.CINTERFORGE_RPG_STORY_WORLD = activePresentation;

        if (!activePresentation.creativeTerrain) {
            this.Log('warn', 'Test has no resident Blockify Terrain available for Creative editing', {
                activeStory,
                residentTerrainCount: residentCreativeTerrains.length
            });
        }

        await window.CITestRuntime?.AttachToLiveWorld?.({
            scene: liveWorld.scene,
            host: this,
            world: activePresentation
        });

        window.CIFPlayerInput?.RemoveRPGController?.();
        if (mapCamera) {
            liveWorld.scene.activeCamera = mapCamera;
        }
        liveWorld.engine.resize?.();

        this.Log('info', 'Shared RPG services attached to precomputed Test room presentation', {
            presentations: presentations.length,
            rooms: presentations.reduce((count, presentation) =>
                count + (presentation?.authoredRooms?.length || 0), 0),
            meshCount: liveWorld.scene.meshes?.length || 0,
            activeCamera: String(liveWorld.scene.activeCamera?.name || ''),
            physicsEngine: String(liveWorld.scene.getPhysicsEngine?.()?.getPhysicsPluginName?.() || '')
        });
    }

    static regressionWorldReady = false;
    static regressionWorldPromise = null;


    static SetSimulationActive(active) {
        const enabled = active === true;
        window.CINTERFORGE_RPG_SIMULATION_PAUSED = !enabled;

        const scene = this.manager?.activeScene || this.manager?.sharedWorld?.scene || null;
        const BABYLON = window.CINTERFORGE_RPG_BABYLON || window.BABYLON;
        const playerContext = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT || null;
        const playerBody = playerContext?.dummyAggregate?.body || null;

        if (playerBody && BABYLON?.PhysicsMotionType) {
            if (!enabled) {
                playerBody.setLinearVelocity?.(BABYLON.Vector3.Zero());
                playerBody.setAngularVelocity?.(BABYLON.Vector3.Zero());
                playerBody.setMotionType?.(BABYLON.PhysicsMotionType.STATIC);
            } else if (playerContext?.dummyAggregate?.worldPhysicsReady === true) {
                playerBody.setMotionType?.(BABYLON.PhysicsMotionType.DYNAMIC);
            }
        }

        // Combat actors are RPG-owned runtime objects.  They must be inert in Map,
        // not merely hidden by a presentation pass that their own update code can
        // undo on the next frame.  Preserve their Test enabled state once, then
        // restore it only when Test resumes.
        const enemies = Array.isArray(scene?.__cinterforgeOpenRPGEnemies)
            ? scene.__cinterforgeOpenRPGEnemies
            : [];
        for (const enemy of enemies) {
            if (!enemy || enemy.isDisposed?.()) {
                continue;
            }
            if (enemy.__cinterforgeTestEnabled === undefined) {
                enemy.__cinterforgeTestEnabled = enemy.isEnabled?.(false) !== false;
            }
            enemy.setEnabled?.(enabled && enemy.__cinterforgeTestEnabled);
            const enemyBody = enemy.physicsBody || enemy.aggregate?.body || enemy.metadata?.physicsBody || null;
            if (enemyBody && BABYLON?.PhysicsMotionType) {
                if (!enabled) {
                    enemyBody.setLinearVelocity?.(BABYLON.Vector3.Zero());
                    enemyBody.setAngularVelocity?.(BABYLON.Vector3.Zero());
                    enemyBody.setMotionType?.(BABYLON.PhysicsMotionType.STATIC);
                } else {
                    enemyBody.setMotionType?.(BABYLON.PhysicsMotionType.DYNAMIC);
                }
            }
        }

        const regressionWorld = window.CITestRegressionWorld?.current || null;
        regressionWorld?.SetSimulationActive?.(enabled);

        this.Log('info', enabled ? 'RPG simulation resumed for Test' : 'RPG simulation parked for Map', {
            enemies: enemies.length,
            playerBody: !!playerBody,
            regressionWorld: !!regressionWorld
        });
    }

    static RemoveTestContent() {
        // Map/Test switching is presentation-only. Keep prepared resources resident,
        // but Map must not run gameplay. Park AI, gameplay observers and dynamic
        // bodies before Map presentation becomes authoritative.
        this.SetSimulationActive(false);
        this.Log('info', 'RPG Test simulation parked; resident Test resources retained');
    }

    static async Activate() {
        this.Initialize();

        // Test is a view over the live project lifetime, not a scene-load command.
        // Construct the gameplay presentation once. Subsequent Map/Test switches
        // resume the existing engine/scene/player/CIGameState instead of disposing
        // and reconstructing the world.
        if (!this.manager?.componentsAttached || !this.liveWorldReady) {
            await this.AttachLiveWorld();
        } else {
            const manager = this.manager;
            if (!manager.activeScene && manager.scenes?.length) {
                await manager.switchToScene(0);
            } else if (manager.activeScene) {
                // Shared Map/Test Babylon engine owns one persistent render loop.
            }
            manager.engine?.resize?.();
            this.Log('info', 'RPG resumed existing live world', {
                mode: this.mode,
                loadedSceneMode: this.loadedSceneMode,
                meshCount: manager.activeScene?.meshes?.length || 0
            });
        }

        // Nothing in the authored world is installed, cloned, scaled, translated,
        // or re-parented here. Test activation is now strictly an RPG-services
        // transition over the resident Map world. Testing Grounds and the old baked
        // CITestStoryWorld presentation are Build/Combat fixtures, not Local Test.

        this.SetSimulationActive(true);
        if (this.manager) this.ApplyInputMode(window.CIFPlayerInput ? CIFPlayerInput.rpgMode : 'walk', {
            force: true
        });
    }

    static async SetMode(mode, {
        force = true
    }
        = {
        }) {
        const requested = ['local-test', 'build', 'combat', 'play'].includes(mode) ? mode : 'local-test';
        if (!this.RuntimeBase()) {
            this.SetStatus(this.text('rpg_status_service_unavailable', 'RPG service unavailable'));
            return;
        }
        if (requested === 'local-test') {
            this.mode = 'local-test';
            this.interactionMode = 'build';
            this.UpdateModeButtons();
            await this.AttachLiveWorld();
            this.SetInteractionMode('build');
            return;
        }
        if (requested === 'combat') {
            if (this.manager && this.loadedSceneMode === 'ifplayer') {
                this.SetInteractionMode('combat');
                return;
            }
            this.mode = 'build';
            this.interactionMode = 'combat';
            this.UpdateModeButtons();
            this.SetStatus(this.text('rpg_status_loading_scene', 'Loading {mode} scene\u2026', {
                mode: this.ModeLabel('build')
            }));
            try {
                await this.LoadScene('build');
                this.SetInteractionMode('combat');
            } catch (error) {
            this.HideSceneLoadingScreen();
                if (window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE === true) {
                    this.Log('info', 'local Build capability unavailable', {
                        reason: String(error?.message || error)
                    });
                    this.SetStatus(`This Build feature needs assets available in the CinterForge Desktop app · ${error?.message || error}`);
                } else if (window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE === true) {
                    this.Log('info', 'local Test runtime unavailable', {
                        mode: 'build', error: String(error?.message || error)
                    });
                    this.SetStatus('This Test feature is available in the CinterForge Desktop app.');
                } else {
                    this.Log('error', 'direct runtime load failed', {
                        mode: 'build', error: String(error?.stack || error?.message || error)
                    });
                    this.SetStatus(`Build failed: ${error?.message || error}`);
                }
            }
            return;
        }
        if (requested === 'build') {
            if (!force && this.manager && this.loadedSceneMode === 'ifplayer') {
                this.mode = requested;
                this.SetInteractionMode('build');
                return;
            }
            this.mode = requested;
            this.interactionMode = 'build';
        } else {
            this.mode = 'play';
        }
        this.UpdateModeButtons();
        if (!force && this.manager) {
            return;
        }
        this.SetStatus(this.text('rpg_status_loading_scene', 'Loading {mode} scene\u2026', {
            mode: this.ModeLabel(this.mode)
        }));
        try {
            await this.LoadScene(this.mode);
        } catch (error) {
            this.HideSceneLoadingScreen();
            if (window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE === true) {
                this.Log('info', 'local runtime capability unavailable', {
                    mode: this.mode, reason: String(error?.message || error)
                });
                this.SetStatus(`This ${this.ModeLabel(this.mode)} feature needs assets available in the CinterForge Desktop app · ${error?.message || error}`);
            } else if (window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE === true) {
                this.Log('info', 'local Test runtime unavailable', {
                    mode: this.mode, error: String(error?.message || error)
                });
                this.SetStatus('This Test feature is available in the CinterForge Desktop app.');
            } else {
                this.Log('error', 'direct runtime load failed', {
                    mode: this.mode, error: String(error?.stack || error?.message || error)
                });
                this.SetStatus(`${this.ModeLabel(this.mode)} failed: ${error?.message || error}`);
            }
        }
    }
}
window.CIFPlayerRPG = CIFPlayerRPG;
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => CIFPlayerRPG.Initialize(), {
    once: true
});
else CIFPlayerRPG.Initialize();
