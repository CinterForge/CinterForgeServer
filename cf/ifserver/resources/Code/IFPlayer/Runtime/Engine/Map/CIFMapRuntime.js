/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIFMapRuntime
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
// CIFMapRuntime
// ---------------------------------------------------------------------------
// Babylon.js 3D presentation and world-editor controller for IFPlayer.  This is
// the largest presentation subsystem because it owns scene loading, cameras,
// room/group meshes, connectors, labels, actor markers, floor/checkerboard
// planes, visibility layers, player/agent view modes, selection/highlighting,
// spatial-editor interaction, and theme/material overlays.
//
// CIFMapRuntime renders and edits spatial presentation data only.  Canonical room
// connectivity and interpreter state remain owned by the Z-machine/runtime.  Any
// room/group movement updates editable spatial coordinates and rebuilds affected
// presentation geometry; it must not rewrite canonical game topology.
//
// Camera/material operations are kept reversible so switching among Player, agent,
// Diagram, and 3D Chess views does not permanently mutate shared scene materials
// or geometry.  WorldData/grid calculations are delegated to CIFWorldStore where
// practical, while this class owns the Babylon objects produced from that data.
//
//=============================================================================
class CIFMapRuntime {
    static IsMapActive() { return stageMode === 'map'; }
    static mapWalkStartPose = null;
    static applyInlineSvgTheme(root, dark) {
        if (!root) {
            return;
        }
        const white = new Set(['white', '#fff', '#ffffff', 'rgb(255,255,255)']), black = new Set(['black', '#000', '#000000', 'rgb(0,0,0)']);
        for (const el of root.querySelectorAll('*')) {
            let originals = themeSvgOriginals.get(el);
            if (!originals) {
                originals = {};
                for (const attr of ['fill', 'stroke', 'color']) {
                    if (el.hasAttribute(attr)) {
                        originals[attr] = el.getAttribute(attr);
                    }
                }
                themeSvgOriginals.set(el, originals);
            }
            for (const attr of ['fill', 'stroke', 'color']) {
                if (!(attr in originals)) {
                    continue;
                }
                const original = String(originals[attr] || ''), raw = original.trim().toLowerCase();
                let themed = original;
                if (dark && white.has(raw)) {
                    themed = 'black';
                }
                else if (dark && black.has(raw)) themed = 'white';
                el.setAttribute(attr, themed);
                // Embedded IFPlayer shares CinterForge's document cascade.  A
                // host-level SVG rule can otherwise beat an SVG presentation
                // attribute and make Light/Dark appear reversed.  Stamp exactly
                // the value standalone Safari uses at the inline-important layer;
                // toggling theme rewrites this value from the preserved original.
                if (window.CINTERFORGE_IFPLAYER_EMBEDDED) {
                    el.style.setProperty(attr, themed, 'important');
                }
            }
        }
        if (window.CINTERFORGE_IFPLAYER_EMBEDDED) {
            root.style.setProperty('background-color', dark ? '#000000' : '#ffffff', 'important');
            root.style.setProperty('forced-color-adjust', 'none', 'important');
        }
    }

    static refreshBabylonHtmlTheme() {
        if (!babylonScene || !window.BABYLON) {
            return;
        }
        /* Theme changes are HTML/runtime presentation only.  Never rewrite or regenerate current_gltf.gltf: dispose and rebuild only the Babylon label planes created by this page. */ const survivors = [];
        for (const entry of babylonLayerNodes) {
            const node = entry && entry.node, md = entry && entry.md || {
            };
            if (md.type === 'room_label') {
                try {
                    node && node.dispose && node.dispose(false, true);
                } catch (_err) {
                }
                continue;
            }
            survivors.push(entry);
        }
        babylonLayerNodes = survivors;
        if (babylonAgathaLabel) {
            try {
                babylonAgathaLabel.dispose(false, true);
            } catch (_err) {
            }
            babylonAgathaLabel = null;
        }
        createRoomLabels();
        if (lastLiveState) {
            const room = resolveMapAgentRoom({
                room_id: lastLiveState.current_room, room_name: lastLiveState.current_location
            }, lastLiveState);
            if (room) {
                updateAgathaRoomIndicator(room);
            }
        }
        applyMapVisibility();
    }

    static applyUiTheme() {
        ifGetElementById('if_root')?.classList.toggle('if_dark-ui', darkUi);
        /* The canonical SVG/GLTF files stay byte-for-byte untouched.  SVG inversion below affects only the DOM/blob displayed by this HTML page. */ // IFPlayer owns theme state. Publish it directly to the Code web-extension
        // worker; do not round-trip through Python, which can be a different bridge
        // instance from the resource-only/Frobozz host.
        if (typeof BroadcastChannel === 'function') {
            if (!window.__cinterforgeCodeThemeChannel) {
                const channel=new BroadcastChannel('cinterforge-ifplayer-theme');
                channel.onmessage=event=> {
                    if (event?.data?.type==='request-theme') channel.postMessage({
                        type:'theme',dark:!!darkUi
                    });
                };
                window.__cinterforgeCodeThemeChannel=channel;
            }
            window.__cinterforgeCodeThemeChannel.postMessage({
                type:'theme',dark:!!darkUi
            });
        }
        // Also publish the current theme through the owned host so Code's web
        // extension worker receives it even when BroadcastChannel cannot cross
        // the workbench/worker boundary on a particular browser.
        const themeHostBase=String(window.CINTERFORGE_IF_HOST_BASE || '').trim().replace(/\/$/, '');
        if (themeHostBase) {
            fetch(`${themeHostBase}/host/theme`,{
                method:'POST', cache:'no-store', headers:{
                    'Content-Type':'application/json'
                }, body:JSON.stringify({
                    dark:!!darkUi
                })
            }).catch(()=> {
            });
        }
        // Logical Graphviz has its own theme contract: canvas follows the UI,
        // authored node-cell fills stay untouched, and contrast text/lines follow
        // the UI.  Do not run the generic SVG black/white fill inverter here.
        CIFGraph.applyLogicalGraphTheme(graphSvg, darkUi);
        CIFGraph.normalizeEmbeddedSvgPresentation(graphSvg, darkUi);
        if (babylonScene) {
            babylonScene.clearColor = darkUi ? new BABYLON.Color4(0, 0, 0, 1) : new BABYLON.Color4(1, 1, 1, 1);
        }
        renderInventory(lastLiveState || {
        });
        renderPropertyPanel();
        refreshBabylonHtmlTheme();
    }

    static toggleUiTheme() {
        darkUi = !darkUi;
        applyUiTheme();
        setLiveIndicator(`UI: ${darkUi ? 'dark' : 'light'}`);
    }

    static enterFlyFromCurrentView() {
        if (!babylonScene || !babylonCamera || babylonScene.activeCamera !== babylonCamera) {
            return false;
        }
        this.ApplyInputMode('fly',{
            force:true, resetCamera:false
        });
        return true;
    }
    static captureMapEntryView() {
        const camera = babylonScene?.activeCamera || babylonCamera;
        if (!camera?.position) {
            this.mapEntryView = null;
            return false;
        }
        let target = null;
        try {
            target = camera.getTarget?.()?.clone?.();
        } catch (_) {
        }
        if (!target) {
            const forward = camera.getForwardRay?.(1)?.direction?.clone?.();
            if (forward) {
                target = camera.position.add(forward);
            }
        }
        if (!target) {
            return false;
        }
        this.mapEntryView = {
            position: camera.position.clone(),
            target,
            fov: Number(camera.fov)
        };
        return true;
    }

    /** R in Fly is "return to where Map began". Escape remains available to release pointer lock. */
    static restoreMapEntryView() {
        const camera = babylonScene?.activeCamera;
        const entry = this.mapEntryView;
        if (!camera?.position || !entry?.position || !entry?.target) {
            return false;
        }
        camera.position.copyFrom(entry.position);
        camera.setTarget?.(entry.target);
        if (Number.isFinite(entry.fov)) {
            camera.fov = entry.fov;
        }
        window.CIFMapTerrain?.QueueLocalBuildViewSave?.();
        mapCanvas?.focus?.({preventScroll:true});
        return true;
    }
    /**
         * recenterOrbitOnVisibleStructure()
         *
         * Moves only the orbit pivot to the current visible structure center.  It never
         * changes alpha, beta, or radius, so changing layer spacing cannot break orbit.
         */
    static setMapViewMode(mode,{
        showConnections = false, animate = true
    }
    ={
    }) {
        if (showConnections) {
            mapConnectionsVisible = true;
        }
        if (mode === 'chess') {
            mapAgentViewName = '';
            mapDroneFollowName = '';
            mapViewMode = 'chess';
            mapLayerFilter = null;
            mapCheckerboardsVisible = true;
            activateOrbitCamera();
            setMapLayerSpacingFactor(mapLayerSpacingSetting,{
                animate, refit: false
            });
            setMapFloorScale(1,{
                animate
            });
            /* View changes never overwrite the authored Terrain cross-section.
                           The selected X/Y/Z cut is independent of camera/map presentation. */ if (window.CIFMapTerrain && CIFMapTerrain.RestoreAuthoredSectionFor3D) CIFMapTerrain.RestoreAuthoredSectionFor3D();
            applyMapVisibility();
            const preset = cameraPresetForVisibleRooms({
                allLevels: true
            });
            preset && animateOrbitCamera(preset,{
                duration: animate ? 620 : 1
            });
            setLiveIndicator('Map: 3D Chess');
        } else if (mode === 'diagram') {
            mapAgentViewName = '';
            mapDroneFollowName = '';
            mapViewMode = 'diagram';
            mapLayerFilter = null;
            mapCheckerboardsVisible = false;
            activateOrbitCamera();
            setMapLayerSpacingFactor(mapLayerSpacingSetting,{
                animate, refit: false
            });
            setMapFloorScale(0,{
                animate
            });
            applyMapVisibility();
            const preset = cameraPresetForVisibleRooms({
                allLevels: true
            });
            preset && animateOrbitCamera(preset,{
                duration: animate ? 620 : 1
            });
            setLiveIndicator('Map: 3D Diagram');
        } else if (mode === 'floor') {
            return;
        } else {
            /* Selected-player buttons are camera-only.  They do not change the current map mode or call any geometry/material/visibility/spacing code. */ enterPlayerCameraOverlay(mode,{
                animate
            });
        }
        syncMapControls();
    }

    static loadExternalScript(src) {
        return new Promise((resolve, reject) => {
            const existing = [...document.scripts].find(x => x.src === src);
             if (existing) {
                if (window.BABYLON) {
                    resolve();
                }
                 else existing.addEventListener('load', resolve,{
                    once: true
                });
                 return;
            }
            const el = document.createElement('script');
                el.src = src;
                el.onload = resolve;
                el.onerror = reject;
                document.head.appendChild(el);
        });
    }

    static GetLiveBabylonWorld() {
        if (!babylonReady || !babylonEngine || !babylonScene || !mapCanvas) {
            return null;
        }
        return {
            engine: babylonEngine,
            scene: babylonScene,
            canvas: mapCanvas,
            mapCamera: babylonCamera
        };
    }

    // One Babylon Scene is the persistent CIFWorld superset. Mode changes never
    // classify ordinary world geometry. They only toggle explicit overlay layers:
    //
    //   Map  = CIFWorld + authoring overlays - Test overlays
    //   Test = CIFWorld - authoring overlays + TestOnly + Test overlays
    //
    // `authoringOverlayMeshes` contains editor complications only (room volumes,
    // layer/checkerboard/connector helpers, selection/editing presentation).
    static authoringOverlayMeshes = new Set();
    static testOnlyMeshes = new Set();
    static testOnlyMeshState = new Map();
    static testOnlyVisualState = new Map();
    // Testing Grounds has one persistent presentation root.  Mode ownership is
    // applied to that root only, so assets loaded beneath it while Map is active
    // cannot accidentally have their hidden Map state captured as their Test state.
    static testingGroundsPresentationRoot = null;
    static presentationOwnershipFrozen = false;

    static supersetPreparationPromise = null;
    static supersetReady = false;

    static AddHierarchyToSet(node, destination) {
        if (!node || !destination) return;
        // Presentation ownership applies to complete Babylon hierarchies, not only
        // leaf Meshes. Rooms and connectors are rooted in TransformNodes; leaving
        // those roots outside the overlay set allowed a disabled parent to keep an
        // otherwise-enabled child invisible after a Map/Test transition.
        destination.add(node);
        for (const descendant of (node.getDescendants?.(false) || [])) {
            if (descendant?.setEnabled) destination.add(descendant);
        }
    }

    static async EnsureLiveSupersetPrepared() {
        if (this.supersetReady) return;
        if (this.supersetPreparationPromise) {
            console.info('[live-world] joining existing superset preparation');
            return await this.supersetPreparationPromise;
        }

        // A new preparation cycle is authoritative immediately.  Do not leave a
        // stale `true` from a previous project/session visible while this project
        // is still constructing its resident Map/Test presentations.
        this.supersetReady = false;
        if (typeof CIFCommands !== 'undefined') CIFCommands.SetBuildWorldReady(false);

        // Freeze the story identity for this entire asynchronous preparation.
        // Frobozz can change the selected child while Map/Test is still preparing;
        // every adapter in this cycle must continue to target the world that actually
        // owns the resident Babylon scene.
        const preparationGame = String(typeof activeGameKey === 'function' ? activeGameKey() : '').trim();

        this.supersetPreparationPromise = (async () => {
            // A Frobozz scene hosts several stories. The story selector can advance
            // while Map initializes, but Test's shared adapter requires *every*
            // hosted CIFWorld to be resident before it attaches RPG components.
            // Load from the canonical authoring boundary rather than treating the
            // currently selected child as the complete multi-story world.
            if (typeof ifplayerFrobozzMode === 'function' && ifplayerFrobozzMode()) {
                if (!window.CIFWorldStore?.storyEntries || !window.CIFWorldStore?.loadWorldDataForGame) {
                    throw new Error('Frobozz shared Test preparation requires CIFWorldStore');
                }
                const hostedStories = window.CIFWorldStore.storyEntries();
                if (!hostedStories.length) {
                    throw new Error('Frobozz shared Test preparation has no hosted stories');
                }
                for (const [storyAlias] of hostedStories) {
                    const alias = String(storyAlias || '').trim();
                    if (!alias) {
                        throw new Error('Frobozz hosted story has no alias');
                    }
                    if (!window.CIFWorld?.Current?.(alias)?.rooms) {
                        await window.CIFWorldStore.loadWorldDataForGame(alias);
                    }
                    if (!window.CIFWorld?.Current?.(alias)?.rooms) {
                        throw new Error(`Frobozz failed to prepare authored world for ${alias}`);
                    }
                }
                console.info('[live-world] Frobozz hosted authored worlds ready', {
                    stories: hostedStories.map(([alias]) => String(alias))
                });
            }
            console.info('[live-world] shared core preparation begin', { game: preparationGame });
            this.UpdateLoadingShield('Loading authored world…');
            this.CaptureAuthoringOverlays();

            const parkedMapCamera = babylonCamera;
            const parkedMapPosition = babylonCamera?.position?.clone?.() || null;
            const parkedMapTarget = babylonCamera?.getTarget?.()?.clone?.() || null;

            // Build both ROOM PRESENTATIONS once from the canonical authored
            // WorldData while the project is loading. Map keeps its editable
            // translucent room/connector placeholders; Test keeps the historical
            // solid generated rooms/connectors. Neither view loads or realizes a
            // second world when the user switches modes.
            this.UpdateLoadingShield('Preparing Test room geometry…');
            if (!window.CITestStoryWorld?.Install) {
                throw new Error('CITestStoryWorld room presentation builder is unavailable during shared-world bootstrap');
            }
            if (!window.CIFPlayerRPG?.LiveAuthoredWorldAdapter) {
                throw new Error('CIFPlayerRPG authored-world adapter is unavailable during shared-world bootstrap');
            }

            // Test room geometry is collidable geometry.  The shared Babylon scene
            // therefore needs its gameplay/physics components before the room builder
            // creates PhysicsAggregate objects.  This attaches Havok and the reusable
            // RPG services to the EXISTING Map scene only; it does not realize, reload,
            // replace, or tear down the authored world.
            this.UpdateLoadingShield('Preparing shared Test physics…');
            // Everything created by RPG/Test preparation after this point is Test-owned.
            // Snapshot the already-realized authored Map scene first.  Ownership by
            // creation delta is authoritative and does not depend on names, metadata,
            // or parentage (all three proved insufficient for Testing Grounds assets).
            const authoredSceneNodes = new Set([
                ...(babylonScene.meshes || []),
                ...(babylonScene.transformNodes || [])
            ]);

            await window.CIFPlayerRPG.AttachLiveWorld(preparationGame);
            this.CaptureTestOwnedSceneDelta(authoredSceneNodes);
            if (!babylonScene.getPhysicsEngine?.()) {
                throw new Error('Shared-world bootstrap could not initialize the Test physics engine');
            }

            // Testing Grounds is also a Test presentation, not a replacement
            // world. Build it once during the same project-open preparation and
            // keep it resident/hidden while Map is active. F4/F5 then only changes
            // presentation visibility; it never loads Testing Grounds on demand.
            this.UpdateLoadingShield('Preparing Testing Grounds…');
            if (!window.CITestRegressionWorld?.Install) {
                throw new Error('Testing Grounds builder is unavailable during shared-world bootstrap');
            }
            let testingGrounds;
            try {
                testingGrounds = await window.CITestRegressionWorld.Install({
                    scene: babylonScene,
                    manager: window.CIFPlayerRPG.manager,
                    additive: true,
                    managePlayerPhysics: false
                });
            } catch (error) {
                // A failed Test asset load must not leave the RPG avatar, debug
                // geometry, or half-built Testing Grounds visible in authored Map.
                // The shared scene remains resident; only Test-owned additions
                // are parked while the original failure is reported unchanged.
                this.CaptureTestOwnedSceneDelta(authoredSceneNodes, {
                    parkImmediately: true
                });
                window.CIFPlayerRPG.SetSimulationActive?.(false);
                this.SetTestOverlayDOMEnabled(false);
                console.error('[live-world] Testing Grounds preparation failed; Map presentation preserved', error);
                throw error;
            }
            if (!testingGrounds?.root || testingGrounds.root.isDisposed?.()) {
                throw new Error('Testing Grounds bootstrap produced no resident presentation');
            }
            this.RegisterTestOnlyHierarchy(testingGrounds.root);
            this.CaptureTestOwnedSceneDelta(authoredSceneNodes);

            const authoredWorld = window.CIFPlayerRPG.LiveAuthoredWorldAdapter(
                preparationGame,
                babylonScene
            );
            if (!authoredWorld?.map?.rooms?.length) {
                throw new Error('Shared-world bootstrap has no canonical authored rooms');
            }

            const storyWorlds = authoredWorld.hostedStories instanceof Map
                ? [...authoredWorld.hostedStories.values()]
                : [authoredWorld];
            const testPresentations = [];

            for (const storyWorld of storyWorlds) {
                const presentation = await window.CITestStoryWorld.Install({
                    scene: babylonScene,
                    regressionWorld: testingGrounds,
                    canonicalWorld: storyWorld,
                    standalone: true,
                    roomsOnly: true
                });
                if (!presentation?.authoredRooms?.length) {
                    const storyName = String(storyWorld?.game || storyWorld?.storyId || 'unknown');
                    throw new Error(`Test room presentation produced no rooms for ${storyName}`);
                }
                testPresentations.push(presentation);
            }

            window.CIFPlayerRPG.testSpatialPresentations = testPresentations;

            let generatedTestRoomCount = 0;
            for (const presentation of testPresentations) {
                generatedTestRoomCount += presentation?.authoredRooms?.length || 0;
                this.RegisterTestSpatialPresentation(presentation);
            }
            this.CaptureTestOwnedSceneDelta(authoredSceneNodes);

            const canonicalRoomCount = window.CIFPlayerRPG
                .LiveAuthoredWorldAdapter?.(preparationGame, babylonScene)
                ?.map?.rooms?.length || 0;
            if (canonicalRoomCount && generatedTestRoomCount !== canonicalRoomCount) {
                throw new Error(
                    `Test room presentation is incomplete: generated=${generatedTestRoomCount} canonical=${canonicalRoomCount}`
                );
            }

            if (!window.CIFPlayerRPG?.PrepareLiveWorld) {
                throw new Error('RPG shared-world preparation is unavailable during bootstrap');
            }
            await window.CIFPlayerRPG.PrepareLiveWorld({ testPresentations });

            // PrepareLiveWorld creates additional Test-owned nodes after the earlier
            // ownership captures: notably the RPG player/avatar and runtime helper
            // geometry.  The previous snapshot therefore could never hide those
            // objects in Map.  Close the ownership window only AFTER all RPG setup
            // has completed, then park that complete late-created delta immediately.
            this.CaptureTestOwnedSceneDelta(authoredSceneNodes, { parkImmediately: true });
            window.CIFPlayerRPG.SetSimulationActive?.(false);
            this.SetTestOverlayDOMEnabled(false);

            console.info('[live-world] room presentations prepared from canonical WorldData', {
                mapRooms: new Set([...babylonRoomNodes.values()]).size,
                testRooms: generatedTestRoomCount,
                canonicalRooms: canonicalRoomCount,
                presentations: testPresentations.length
            });

            this.presentationOwnershipFrozen = true;

            if (parkedMapCamera) {
                babylonScene.activeCamera = parkedMapCamera;
                if (parkedMapTarget) parkedMapCamera.setTarget?.(parkedMapTarget);
                if (parkedMapPosition) parkedMapCamera.setPosition?.(parkedMapPosition);
            }

            this.supersetReady = true;
            console.info('[live-world] shared core preparation complete', {
                authoringOverlays: this.authoringOverlayMeshes.size,
                testOnlyMeshes: this.testOnlyMeshes.size,
                totalSceneMeshes: babylonScene?.meshes?.length || 0
            });
        })();

        try {
            return await this.supersetPreparationPromise;
        } catch (error) {
            this.supersetReady = false;
            throw error;
        } finally {
            this.supersetPreparationPromise = null;
        }
    }

    static CaptureAuthoringOverlays() {
        if (this.presentationOwnershipFrozen) {
            throw new Error('Live-world overlay ownership is immutable after project bootstrap');
        }
        if (!babylonScene) return;

        this.authoringOverlayMeshes.clear();
        for (const node of (babylonLayerNodes || [])) {
            this.AddHierarchyToSet(node?.node || node, this.authoringOverlayMeshes);
        }
        for (const node of (babylonRoomNodes?.values?.() || [])) {
            this.AddHierarchyToSet(node, this.authoringOverlayMeshes);
        }
        for (const node of (babylonConnectionNodes || [])) this.AddHierarchyToSet(node?.node || node, this.authoringOverlayMeshes);
        for (const node of (babylonDynamicConnectionNodes || [])) this.AddHierarchyToSet(node?.node || node, this.authoringOverlayMeshes);

        console.info('[live-world] captured authoring overlays', {
            authoringOverlays: this.authoringOverlayMeshes.size,
            totalSceneMeshes: babylonScene.meshes?.length || 0
        });
    }

    static CaptureTestOwnedSceneDelta(authoredSceneNodes, { parkImmediately = false } = {}) {
        if (!babylonScene || !(authoredSceneNodes instanceof Set)) {
            return;
        }

        const currentNodes = [
            ...(babylonScene.meshes || []),
            ...(babylonScene.transformNodes || [])
        ];

        let captured = 0;
        for (const node of currentNodes) {
            if (!node || authoredSceneNodes.has(node) || node.isDisposed?.()) {
                continue;
            }

            if (!this.testOnlyMeshState.has(node)) {
                this.testOnlyMeshState.set(node, node.isEnabled?.(false) !== false);
            }
            if (!this.testOnlyVisualState.has(node)) {
                this.testOnlyVisualState.set(
                    node,
                    typeof node.visibility === 'number' ? node.visibility : 1
                );
            }

            node.metadata = {
                ...(node.metadata || {}),
                cinterforgeTestOnlyPresentation: true
            };
            this.testOnlyMeshes.add(node);

            // The final bootstrap capture happens after RPG preparation, while Map
            // is still the active presentation.  Nodes created that late include the
            // RPG player/avatar, labels, navigation/debug helpers, combat helpers and
            // other runtime-owned presentation that did not exist at the earlier
            // Testing Grounds snapshot.  Park those nodes immediately so there is no
            // frame where late-created Test content can leak into Map.
            if (parkImmediately) {
                node.setEnabled?.(false);
                if (typeof node.visibility === 'number') {
                    node.visibility = 0;
                }
                if ('isPickable' in node) {
                    node.isPickable = false;
                }
            }

            captured++;
        }

        console.info('[live-world] captured Test-owned scene delta', {
            captured,
            testOnlyNodes: this.testOnlyMeshes.size
        });
    }

    static RegisterTestSpatialPresentation(presentation) {
        if (!presentation) return;

        // The generated Test rooms/connectors have one presentation root.  Gate
        // that root as the primary ownership boundary, just as Testing Grounds is
        // gated by its root.  Classifying leaf meshes alone is insufficient: new
        // descendants, TransformNodes, labels, and physics helper nodes can escape
        // the leaf-name filter and remain visible in Map.
        if (presentation.root) {
            this.testOnlyMeshes.add(presentation.root);
            this.testOnlyMeshState.set(presentation.root, true);
            this.testOnlyVisualState.set(
                presentation.root,
                typeof presentation.root.visibility === 'number' ? presentation.root.visibility : 1
            );
            // Bootstrap happens before the first explicit Map/Test mode application.
            // Test-owned presentation must therefore be born parked, not briefly
            // visible until a later F4 transition happens to hide it.
            presentation.root.setEnabled?.(false);
        }

        const roomIds = new Set((presentation.authoredRooms || presentation.map?.rooms || [])
            .map(room => String(room?.id || ''))
            .filter(Boolean));
        let registered = 0;
        for (const mesh of (presentation.meshes || [])) {
            if (!mesh) continue;
            const name = String(mesh.name || '');
            const md = mesh.metadata || {};
            const isRoomBake = name.startsWith('story-room-') ||
                [...roomIds].some(roomId => name.startsWith(`story-${roomId}-`));
            const isConnectorBake = name.startsWith('story-corridor-') || name.startsWith('story-vertical-');
            const isStoryLabel = md.storyLabel === true;
            const isAssignedGameplayContent = md.storyAssignedContent === true || md.testOnly === true;
            if (!isRoomBake && !isConnectorBake && !isStoryLabel && !isAssignedGameplayContent) continue;
            this.testOnlyMeshes.add(mesh);
            // Baked rooms/connectors are an explicit Test presentation. Their
            // bootstrap enabled state is not semantic state: bootstrap happens
            // while Map is active, so remembering `false` here can permanently
            // hide the Test geometry while its collision bodies remain active.
            // Capture and park every generated Test node individually.  Do not
            // rely on the presentation root as the only visibility boundary: some
            // Babylon/physics setup paths can detach or independently enable a child.
            // Individual ownership makes Map exclusion invariant to hierarchy changes.
            this.testOnlyMeshState.set(mesh, mesh.isEnabled?.(false) !== false);
            this.testOnlyVisualState.set(
                mesh,
                typeof mesh.visibility === 'number' ? mesh.visibility : 1
            );
            mesh.metadata = { ...(mesh.metadata || {}), cinterforgeTestOnlyPresentation: true };
            mesh.setEnabled?.(false);
            if (typeof mesh.visibility === 'number') mesh.visibility = 0;
            if ('isPickable' in mesh) mesh.isPickable = false;
            registered++;
        }
        console.info('[live-world] registered baked Test spatial presentation', {
            rooms: roomIds.size,
            meshes: registered
        });
    }

    static RegisterTestOnlyHierarchy(root) {
        if (!root) return;

        // Testing Grounds is one Test-only presentation hierarchy.  Do NOT capture
        // every descendant's current visibility here: project bootstrap happens in
        // Map mode, and doing so makes load-time Map hiding become the remembered
        // Test state.  The root is the sole Map/Test gate.  Authored child state
        // (including intentionally hidden collision proxies) is left untouched.
        this.testingGroundsPresentationRoot = root;

        // Capture the complete Testing Grounds hierarchy while it is still in its
        // authored Test state, then park EVERY node.  Root-only gating proved too
        // weak because replacement/physics setup can leave independently enabled
        // descendants in the shared scene.  Remembering each node's local enabled
        // and visibility state also preserves intentionally hidden collision proxies.
        const testingGroundsNodes = [root, ...(root.getDescendants?.(false) || [])]
            .filter(node => node?.setEnabled);
        for (const node of testingGroundsNodes) {
            this.testOnlyMeshes.add(node);
            this.testOnlyMeshState.set(node, node.isEnabled?.(false) !== false);
            this.testOnlyVisualState.set(
                node,
                typeof node.visibility === 'number' ? node.visibility : 1
            );
            node.metadata = { ...(node.metadata || {}), cinterforgeTestOnlyPresentation: true };
            node.setEnabled?.(false);
            if (typeof node.visibility === 'number') node.visibility = 0;
            if ('isPickable' in node) node.isPickable = false;
        }

        const diagnosticNodes = testingGroundsNodes
            .filter(mesh => mesh && (
                mesh.metadata?.testingGrounds === true ||
                String(mesh.name || '').includes('::')
            ))
            .slice(0, 8)
            .map(mesh => {
                mesh.computeWorldMatrix?.(true);
                const bounds = mesh.getHierarchyBoundingVectors?.(true);
                const worldPosition = mesh.getAbsolutePosition?.() || mesh.absolutePosition || mesh.position;
                return {
                    name: String(mesh.name || ''),
                    enabledLocal: mesh.isEnabled?.(false),
                    enabledEffective: mesh.isEnabled?.(),
                    rememberedTestEnabled: this.testOnlyMeshState.get(mesh),
                    visibility: Number.isFinite(mesh.visibility) ? mesh.visibility : null,
                    parent: String(mesh.parent?.name || ''),
                    parentEnabledEffective: mesh.parent?.isEnabled?.(),
                    worldPosition: worldPosition ? [worldPosition.x, worldPosition.y, worldPosition.z] : null,
                    bounds: bounds ? {
                        min: [bounds.min.x, bounds.min.y, bounds.min.z],
                        max: [bounds.max.x, bounds.max.y, bounds.max.z]
                    } : null
                };
            });
        console.info('[live-world] registered explicit Test-only content', {
            testOnlyMeshes: this.testOnlyMeshes.size
        });
        console.info('[live-world] Testing Grounds presentation diagnostic at Test-only registration', {
            samples: diagnosticNodes
        });
    }

    static UnregisterTestOnlyHierarchy(root) {
        if (!root) return;
        this.testOnlyMeshes.delete(root);
        this.testOnlyMeshState.delete(root);
        this.testOnlyVisualState.delete(root);
        if (this.testingGroundsPresentationRoot === root) {
            this.testingGroundsPresentationRoot = null;
        }
    }

    static SetTestOverlayDOMEnabled(enabled) {
        // Test UI is an overlay layer, not CIFWorld geometry. Preserve each
        // overlay's own open/closed state; the stage root gates whether it can be
        // presented at all. This covers inventory, placement/editor, chat, combat
        // HUD and future Test overlays without making them Map-world objects.
        const root = ifGetElementById('if_root');
        root?.classList.toggle('if-test-overlays-enabled', enabled === true);

        // RPG UI is created dynamically after the stylesheet and can live under
        // the RPG host rather than an authoring panel.  Gate the actual runtime
        // nodes as well as the CSS class so Map can never inherit Test HUD state.
        const testOverlaySelectors = [
            '#rpg-hotbar',
            '#rpg-tool-palette',
            '#rpg-chat-overlay',
            '#rpg-skill-tree',
            '#build-inventory-panel',
            '#build-block-picker',
            '#rpg-creative-asset-selection',
            '#rpg-combat-hud'
        ];
        for (const selector of testOverlaySelectors) {
            const node = document.querySelector(selector);
            if (!node) {
                continue;
            }
            if (enabled) {
                node.style.removeProperty('display');
            } else {
                node.style.setProperty('display', 'none', 'important');
            }
        }
    }

    static ApplyLiveWorldMode(mode) {
        if (!babylonScene) return;
        const mapVisible = mode === 'map';
        const testVisible = mode === 'test';

        // Map/Test owns the RPG simulation lifecycle. Prepared RPG resources stay
        // resident, but Map must not execute AI, movement, gameplay observers, or
        // dynamic RPG physics. Park/resume the subsystem itself instead of merely
        // hiding its meshes.
        if (window.CIFPlayerRPG?.SetSimulationActive) {
            window.CIFPlayerRPG.SetSimulationActive(testVisible);
        } else {
            window.CINTERFORGE_RPG_SIMULATION_PAUSED = !testVisible;
        }

        // Restore the original Test presentation transform contract.  Map owns the
        // authored large-scale World coordinates.  Test does NOT use those raw Map
        // coordinates: the complete Story presentation (generated rooms, connectors
        // and the resident Blockified Terrain/castle) is uniformly scaled and moved
        // as one hierarchy so its semantic Ground lands one block in front of the
        // Testing Grounds Holo projector.  Returning to Map restores the exact
        // authored parents/transforms; nothing is reloaded or rebuilt.
        const testPresentations = Array.isArray(window.CIFPlayerRPG?.testSpatialPresentations)
            ? window.CIFPlayerRPG.testSpatialPresentations.filter(Boolean)
            : [];
        if (testVisible) {
            const regressionWorld = window.CITestRegressionWorld?.current || null;
            if (!regressionWorld?.loadedWorldAttachmentAnchor || !regressionWorld?.loadedWorldGroundAnchor) {
                throw new Error('Test presentation requires the Testing Grounds Holo/World anchors');
            }
            if (!window.CITestRuntime?.PlaceStoryCastleAndRooms) {
                throw new Error('Test Story placement transform is unavailable');
            }
            for (const presentation of testPresentations) {
                window.CITestRuntime.PlaceStoryCastleAndRooms({
                    storyWorld: presentation,
                    regressionWorld,
                    host: window.CIFPlayerRPG
                });
            }
        } else if (mapVisible) {
            if (!window.CITestRuntime?.RestoreStoryMapTransform) {
                throw new Error('Map Story transform restore is unavailable');
            }
            for (const presentation of testPresentations) {
                window.CITestRuntime.RestoreStoryMapTransform(presentation);
            }
        }

        // Map cross-section clipping is scene-global Babylon state.  Clear it
        // before revealing any Test presentation; otherwise the Map section survives
        // the mode switch and clips Testing Grounds even though those meshes are
        // enabled and visible.  Map reconstructs its clip volume from authored state
        // when Map presentation becomes active again.
        if (testVisible) {
            window.CIFMapShell?.SetAuthoringClipPresentationEnabled?.(false);
        }

        // Map debug/authoring presentation can be created after the bootstrap
        // ownership snapshot. Reconcile from the Map subsystem's authoritative
        // ownership collections on every mode switch. This hides only Map-owned
        // overlays in Test; generated playable Story geometry and assigned assets
        // are not members of these collections and remain untouched.
        const liveAuthoringOverlays = new Set(this.authoringOverlayMeshes);
        for (const record of (babylonLayerNodes || [])) {
            this.AddHierarchyToSet(record?.node || record, liveAuthoringOverlays);
        }
        for (const node of (babylonRoomNodes?.values?.() || [])) {
            this.AddHierarchyToSet(node, liveAuthoringOverlays);
        }
        for (const record of (babylonConnectionNodes || [])) this.AddHierarchyToSet(record?.node || record, liveAuthoringOverlays);
        for (const record of (babylonDynamicConnectionNodes || [])) this.AddHierarchyToSet(record?.node || record, liveAuthoringOverlays);
        for (const label of (babylonCharacterLabels?.values?.() || [])) {
            this.AddHierarchyToSet(label, liveAuthoringOverlays);
        }

        for (const mesh of liveAuthoringOverlays) {
            if (!mesh || mesh.isDisposed?.()) continue;
            mesh.setEnabled?.(mapVisible);
            if (!mapVisible && 'isPickable' in mesh) mesh.isPickable = false;
        }

        // section_floor is a Map authoring/presentation plane, not Test geometry.
        // Test may read its semantic Ground bounds while installing, but once Test
        // is visible the giant checker/green plane must neither render nor collide.
        for (const mesh of (babylonScene.meshes || [])) {
            if (!mesh || mesh.isDisposed?.()) continue;
            if (String(mesh.metadata?.type || '') !== 'section_floor') continue;
            mesh.setEnabled?.(mapVisible);
            mesh.isPickable = mapVisible;
        }

        // The large green horizon created by CIFMap.createMapEnvironment is Map
        // presentation only. It is deliberately not part of CIFWorld, Testing
        // Grounds, gameplay physics, or the semantic Ground floor. Keeping it
        // enabled in Test makes it look like an extra world-sized ground plane.
        for (const mesh of (babylonScene.meshes || [])) {
            if (!mesh || mesh.isDisposed?.()) continue;
            if (String(mesh.metadata?.type || '') !== 'environment_ground') continue;
            mesh.setEnabled?.(mapVisible);
            mesh.isPickable = false;
        }

        // Testing Grounds is loaded once and remains resident.  Its single root is
        // the presentation gate: Map hides the complete hierarchy; Test shows it.
        // Child visibility is never rewritten by the mode switch, so replacement
        // meshes loaded during Map bootstrap retain their authored Test visibility
        // while collision proxies that the loader intentionally hid stay hidden.
        const testingGroundsRoot = this.testingGroundsPresentationRoot;

        // Other Test-only presentation (Testing Grounds plus generated solid rooms
        // connectors) is not parented under the Testing Grounds root.  Gate the
        // Babylon nodes themselves, not merely their material visibility.  The old
        // visibility-only switch left generated Test geometry enabled in Map; those
        // room/collider presentation meshes were still present in the scene even
        // though Map is supposed to show only its translucent authoring geometry.
        //
        // Physics bodies remain resident for the project lifetime.  Map pauses RPG
        // simulation above; Test re-enables these presentation nodes without loading
        // or rebuilding the world.
        for (const node of this.testOnlyMeshes) {
            if (!node || node.isDisposed?.()) continue;

            const authoredEnabled = this.testOnlyMeshState.has(node)
                ? this.testOnlyMeshState.get(node)
                : true;
            node.setEnabled?.(testVisible && authoredEnabled);

            if (typeof node.visibility === 'number') {
                const authoredVisibility = this.testOnlyVisualState.has(node)
                    ? this.testOnlyVisualState.get(node)
                    : 1;
                node.visibility = testVisible ? authoredVisibility : 0;
            }

            if ('isPickable' in node) {
                node.isPickable = testVisible && authoredEnabled;
            }
        }

        if (testVisible) {
            const diagnosticSource = testingGroundsRoot
                ? [testingGroundsRoot, ...(testingGroundsRoot.getDescendants?.(false) || [])]
                : [...this.testOnlyMeshes];
            const diagnosticNodes = diagnosticSource
                .filter(mesh => mesh && !mesh.isDisposed?.() && (
                    mesh.metadata?.testingGrounds === true ||
                    String(mesh.name || '').includes('::')
                ))
                .slice(0, 8)
                .map(mesh => {
                    mesh.computeWorldMatrix?.(true);
                    const bounds = mesh.getHierarchyBoundingVectors?.(true);
                    const worldPosition = mesh.getAbsolutePosition?.() || mesh.absolutePosition || mesh.position;
                    return {
                        name: String(mesh.name || ''),
                        enabledLocal: mesh.isEnabled?.(false),
                        enabledEffective: mesh.isEnabled?.(),
                        rememberedTestEnabled: this.testOnlyMeshState.get(mesh),
                        visibility: Number.isFinite(mesh.visibility) ? mesh.visibility : null,
                        parent: String(mesh.parent?.name || ''),
                        parentEnabledEffective: mesh.parent?.isEnabled?.(),
                        worldPosition: worldPosition ? [worldPosition.x, worldPosition.y, worldPosition.z] : null,
                        bounds: bounds ? {
                            min: [bounds.min.x, bounds.min.y, bounds.min.z],
                            max: [bounds.max.x, bounds.max.y, bounds.max.z]
                        } : null
                    };
                });
            console.info('[live-world] Testing Grounds presentation diagnostic after Test mode apply', {
                samples: diagnosticNodes
            });

            // Diagnostic only: compare the live Test player/camera pose with the
            // complete Testing Grounds hierarchy after RPG activation and durable
            // Test-view restoration. This answers whether the world is correctly
            // present but simply far from (or behind) the saved Test view.
            try {
                const regressionRoot = window.CITestRegressionWorld?.current?.root || null;
                regressionRoot?.computeWorldMatrix?.(true);
                const worldBounds = regressionRoot?.getHierarchyBoundingVectors?.(true) || null;
                const worldCenter = worldBounds
                    ? worldBounds.min.add(worldBounds.max).scale(0.5)
                    : null;
                const worldSize = worldBounds
                    ? worldBounds.max.subtract(worldBounds.min)
                    : null;

                const movementContext = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT || null;
                const playerNode = movementContext?.dummyAggregate?.transformNode || movementContext?.character || null;
                const playerPosition = playerNode?.getAbsolutePosition?.() || playerNode?.absolutePosition || playerNode?.position || null;
                const camera = babylonScene.activeCamera || null;
                const cameraPosition = camera?.globalPosition || camera?.getAbsolutePosition?.() || camera?.position || null;
                const cameraTarget = camera?.getTarget?.() || null;
                const cameraForward = camera?.getForwardRay?.(1)?.direction || null;
                const vector = value => value ? [value.x, value.y, value.z] : null;
                const distance = (a, b) => a && b ? BABYLON.Vector3.Distance(a, b) : null;

                console.info('[live-world] Testing Grounds Test pose vs world diagnostic', {
                    activeCamera: String(camera?.name || ''),
                    playerPosition: vector(playerPosition),
                    cameraPosition: vector(cameraPosition),
                    cameraTarget: vector(cameraTarget),
                    cameraForward: vector(cameraForward),
                    testingGroundsBounds: worldBounds ? {
                        min: vector(worldBounds.min),
                        max: vector(worldBounds.max),
                        center: vector(worldCenter),
                        size: vector(worldSize)
                    } : null,
                    playerDistanceToWorldCenter: distance(playerPosition, worldCenter),
                    cameraDistanceToWorldCenter: distance(cameraPosition, worldCenter),
                    cameraTargetDistanceToWorldCenter: distance(cameraTarget, worldCenter)
                });
            } catch (error) {
                console.warn('[live-world] Testing Grounds Test pose vs world diagnostic failed', error);
            }
        }

        if (mapVisible) {
            try { applyMapVisibility(); } catch (_) {}
            window.CIFMapShell?.SetAuthoringClipPresentationEnabled?.(true);
            window.CIFMapTerrain?.SetAuthoringPresentationEnabled?.(true);
            if (babylonCamera) babylonScene.activeCamera = babylonCamera;

            // Map visibility owns authoring nodes and may legitimately re-enable
            // members of babylonLayerNodes. Some Testing Grounds fixtures are also
            // registered in those collections for editor diagnostics. Therefore the
            // Test ownership boundary MUST be the final authority in Map mode.
            // Re-park every explicit Test-owned node after all Map visibility work.
            for (const node of this.testOnlyMeshes) {
                if (!node || node.isDisposed?.()) {
                    continue;
                }
                node.setEnabled?.(false);
                if (typeof node.visibility === 'number') {
                    node.visibility = 0;
                }
                if ('isPickable' in node) {
                    node.isPickable = false;
                }
            }
        } else if (testVisible) {
            window.CIFMapTerrain?.SetAuthoringPresentationEnabled?.(false);
        }
        // Simulation was already changed at the START of this mode transition.
        // Do not call SetSimulationActive again here.  That second call used to run
        // after the Map ownership pass, allowing RPG/regression-world resume/park
        // bookkeeping to touch presentation state after Map had hidden Test nodes.
        //
        // DOM gating is deliberately LAST.  RPG inventory/status code can update
        // the hotbar while SetSimulationActive is changing state, so Map must be
        // the final authority over Test-only UI just as it is over Test-only scene
        // nodes.
        this.SetTestOverlayDOMEnabled(testVisible);

        console.info('[live-world] presentation profile applied', {
            mode,
            cifWorldMeshesUntouched: Math.max(0, (babylonScene.meshes?.length || 0) - this.authoringOverlayMeshes.size - this.testOnlyMeshes.size),
            authoringOverlays: this.authoringOverlayMeshes.size,
            testOnlyMeshes: this.testOnlyMeshes.size,
            totalSceneMeshes: babylonScene.meshes?.length || 0
        });
    }

    static SetMapPresentationEnabled(enabled) {
        this.ApplyLiveWorldMode(enabled === true ? 'map' : 'test');
    }

    static async ensureBabylon() {
        console.info('[if-map-runtime-source] v510-map-view-restore-authority');
        // RPG intentionally loads its own Babylon namespace and then restores the
        // host global.  Preserve IFPlayer's Babylon namespace independently so an
        // already-ready Map runtime can restore it for Assets/Blockify instead of
        // returning with window.BABYLON absent.
        if (babylonReady) {
            if (!window.BABYLON && babylonNamespace) {
                window.BABYLON = babylonNamespace;
            }
            if (!window.BABYLON) {
                throw new Error('IFPlayer Babylon runtime is ready but its namespace is unavailable.');
            }
            return window.BABYLON;
        }
        if (babylonLoading) {
            await babylonLoading;
            if (!window.BABYLON && babylonNamespace) {
                window.BABYLON = babylonNamespace;
            }
            return window.BABYLON;
        }
        babylonLoading = (async () => {
            setLiveIndicator('Loading 3D map\u2026');
                babylonNamespace=window.BABYLON;
                const babylonVersion=String(BABYLON?.Engine?.Version||BABYLON?.Engine?.version||'');
                if (babylonVersion!=='9.26.1') {
                    throw new Error(`IFPlayer requires shared Babylon 9.26.1; loaded ${babylonVersion||'none'}`);
                }
                babylonEngine = new BABYLON.Engine(mapCanvas, true,{
                preserveDrawingBuffer: true, stencil: true
            });
                babylonScene = new BABYLON.Scene(babylonEngine);
                if (ifplayerFrobozzMode()) {
                    babylonScene.useRightHandedSystem = true;
                }
                babylonScene.clearColor = darkUi ? new BABYLON.Color4(0, 0, 0, 1) : new BABYLON.Color4(1, 1, 1, 1);
                /* Preserve group-0 enclosure depth for structural/translucent groups. Babylon rendering groups may clear depth between groups; doing so lets tubes/arcs/labels draw straight through an opaque floor or wall. Groups 1 and 2 must therefore inherit the depth buffer written by rooms/enclosure geometry. Group 3 remains an intentional agent/vehicle overlay. */ /* Preserve group-0 enclosure depth for structural/translucent groups. Babylon rendering groups may clear depth between groups; doing so lets tubes/arcs/labels draw straight through an opaque floor or wall. Groups 1 and 2 must therefore inherit the depth buffer written by rooms/enclosure geometry. Group 3 remains an intentional agent/vehicle overlay. */ babylonScene.setRenderingAutoClearDepthStencil(1, false, false, false);
                babylonScene.setRenderingAutoClearDepthStencil(2, false, false, false);
                babylonCamera = new BABYLON.ArcRotateCamera('camera', -Math.PI / 2, Math.PI / 3, 80, BABYLON.Vector3.Zero(), babylonScene);
                babylonScene.activeCamera = babylonCamera;
                babylonCamera.attachControl(mapCanvas, true);
                babylonCamera.wheelPrecision = 4;
                babylonCamera.panningSensibility = 125;
                const mapLight = new BABYLON.HemisphericLight('light', new BABYLON.Vector3(0, 1, 0), babylonScene);
                /* Interior enclosures expose downward/inward-facing normals. Babylon's default hemispheric groundColor is black, which made ceiling undersides and lower-facing floor geometry render black even though the meshes were valid and two-sided. Give the lower hemisphere real neutral illumination instead of changing geometry normals. */ /* Interior enclosures expose downward/inward-facing normals. Babylon's default hemispheric groundColor is black, which made ceiling undersides and lower-facing floor geometry render black even though the meshes were valid and two-sided. Give the lower hemisphere real neutral illumination instead of changing geometry normals. */ mapLight.diffuse = new BABYLON.Color3(1, 1, 1);
                mapLight.groundColor = new BABYLON.Color3(.62, .62, .62);
                mapLight.intensity = .92;
                babylonScene.ambientColor = new BABYLON.Color3(.12, .12, .12);
                babylonScene.setRenderingAutoClearDepthStencil(3, true, true, true);
                babylonRenderLoop = () => {
                /* Presentation helpers follow the FINAL rendered room transforms. */ syncCurrentAgentEnclosureToRuntime(); CIFMapRuntime.syncRoomLabelsToRenderedRooms(); updateAgentClipVolume(); updateDroneCameraFollow(); updateHoloEnvironmentEffects(); if(window.CIFMapTerrain?.UpdateStrokeForCamera)CIFMapTerrain.UpdateStrokeForCamera(); babylonScene.render();
            };
                babylonEngine.runRenderLoop(babylonRenderLoop);
                window.addEventListener('resize', () => babylonEngine && babylonEngine.resize());
                if(window.ResizeObserver && mapCanvas) {
                const mapCanvasResizeObserver=new ResizeObserver(()=> {
                    try {
                        babylonEngine?.resize();
                    }catch(_) {
                    }
                });
                 mapCanvasResizeObserver.observe(mapCanvas);
            }
            await reloadGltf();
                CIFMapRuntime.configureOrbitCameraControls();
                CIFMapRuntime.bindMapPickingControls();
                CIFMapRuntime.updateCurrentSelectionBounds();
                babylonReady = true;
                setLiveIndicator('Connected');
        })().catch(err => {
            console.error('3D map load failed', err);
                setLiveIndicator('3D map unavailable');
                babylonLoading = null;
                throw err;
        });
        return babylonLoading;
    }



    static async reloadGltf() {
        // Preserve the authored Map renderer below.  Do not replace it with the
        // later CIFWorld/Test procedural projection: the original Map path imports
        // the authored world GLTF and applies WorldData spatial edits to that geometry.
        if (!window.BABYLON || !babylonScene) {
            return;
        }
        restorePlayerCameraSelf();
        disposeMapEnvironment();
        for (const name of [...babylonSpecialists.keys()]) disposeMapSpecialist(name);
        babylonSpecialists.clear();
        babylonAgathaCargo = [];
        const old = babylonScene.meshes.filter(m => m.name !== '');
        old.forEach(m => {
            if (m !== babylonCamera) {
                m.dispose(false, true);
            }
        });
        babylonRoomNodes.clear();
        babylonRoomNames.clear();
        babylonObjectNodes = [];
        for (const label of babylonCharacterLabels.values()) {
            try {
                label.dispose(false, true);
            } catch (_) {
            }
        }
        babylonCharacterLabels.clear();
        babylonLayerNodes = [];
        babylonConnectionNodes = [];
        babylonDynamicConnectionNodes = [];
        babylonConnectionPaths.clear();
        babylonLastPlayerRoomId = null;
        agathaAnimationToken++;
        agathaMovementQueue = [];
        agathaMovementBusy = false;
        lastMovementSequence = null;
        babylonPlayer = null;
        babylonPlayerSphere = null;
        babylonAgathaLabel = null;
        babylonPovCamera = null;
        mapAgentEnclosureLayer = null;
        mapAgentEnclosureRoomId = '';
        mapAgentEnclosureRoot = null;
        mapLayerSpacingFactor = 1;
        mapFloorScale = 1;
        /* Single-story Map and World must consume the same spatial authority before
                   any room/floor presentation is derived.  Previously the glTF loaded first
                   and createSectionScenery() ran while unifiedSpatialScene was still null;
                   spatialGridSpec() therefore fell back to a synthetic 16-unit lattice even
                   when the story map used a different grid.  Load the generated UnifiedScene
                   first, then apply its room coordinates to the imported glTF. */ const spatial = await loadUnifiedSpatialScene(true);
        if (!spatial || !spatial.rooms) {
            throw new Error('Unified spatial scene unavailable');
        }
        // Frobozz is one authored world shared by its child games.  Its map shell
        // is staged once at Story/frobozz_map.glb; the active child (CCA/Zork)
        // must never redirect Map to that child's generated world_gltf.gltf.
        const isFrobozzWorld = window.CINTERFORGE_IF_MODE === 'frobozz';
        const worldGeometryName = isFrobozzWorld ? 'frobozz_map.glb' : 'world_gltf.gltf';
        const worldGeometryExtension = isFrobozzWorld ? '.glb' : '.gltf';
        const worldGltfUrl = runtimeAssetUrl(worldGeometryName);
        const cacheSafeWorldGltfUrl = /^(?:blob:|data:)/i.test(worldGltfUrl)
            ? worldGltfUrl
            : `${worldGltfUrl}?t=${Date.now()}`;
        const result = await BABYLON.SceneLoader.ImportMeshAsync(
            '',
            '',
            cacheSafeWorldGltfUrl,
            babylonScene,
            undefined,
            worldGeometryExtension
        );
        const candidates = [...(result.transformNodes || []), ...(result.meshes || [])];
        const seen = new Set();
        const levels = new Set();

        /*
         * Frobozz's authored composite map is a plain GLB. Its stable identity is
         * encoded in node names while Project map.json owns the semantic records and
         * editable transforms. Generated single-story GLTFs carry equivalent identity
         * in glTF extras, so treating extras as mandatory silently discarded every
         * Frobozz room and connector.
         */
        const frobozzRooms = isFrobozzWorld && spatial?.rooms && typeof spatial.rooms === 'object'
            ? spatial.rooms
            : null;
        const frobozzConnectors = new Map();
        if (isFrobozzWorld && Array.isArray(spatial?.connectors)) {
            for (const connector of spatial.connectors) {
                const connectorId = String(connector?.id || '').trim();
                if (connectorId) {
                    frobozzConnectors.set(connectorId, connector);
                }
            }
        }
        const frobozzMetadataForNode = owner => {
            if (!isFrobozzWorld || !owner) {
                return null;
            }
            const nodeName = String(owner.name || '').trim();
            if (nodeName.startsWith('room:')) {
                const roomId = nodeName.slice('room:'.length);
                const room = frobozzRooms?.[roomId];
                if (!room) {
                    return null;
                }
                return {
                    ...room,
                    type: 'room',
                    room_id: roomId,
                    label: String(room.name || roomId)
                };
            }
            if (nodeName.startsWith('connector:')) {
                const connectorId = nodeName.slice('connector:'.length);
                const connector = frobozzConnectors.get(connectorId);
                if (!connector) {
                    return null;
                }
                return {
                    ...connector,
                    type: 'connection'
                };
            }
            return null;
        };
        const frobozzIdentityOwner = node => {
            if (!isFrobozzWorld) {
                return null;
            }
            let current = node;
            while (current) {
                const name = String(current.name || '').trim();
                if (name.startsWith('room:') || name.startsWith('connector:')) {
                    return current;
                }
                current = current.parent || null;
            }
            return null;
        };

        /* Frobozz is a composite authored map. Story identity is part of its visual
         * language, not just metadata: each hosted story keeps one stable color for
         * rooms and links. The baked atlas can share glTF materials between stories,
         * so clone before tinting or one story would recolor all of the others. */
        const frobozzStoryColor = game => BABYLON.Color3.FromHexString(
            unifiedGameColor(String(game || '').trim())
        );
        const frobozzRoomGame = roomId => String(frobozzRooms?.[String(roomId || '')]?.game || '').trim();

        /* Frobozz identity is structural. Z-machine object IDs are stable and unique
         * inside a hosted story; display names are not (CCA in particular has repeated
         * room names). Build one qualified object-ID index and use it for every link.
         * Never use a human-readable room name to resolve Frobozz topology. */
        const frobozzRoomByObjectId = new Map();
        for (const [mapRoomId, room] of Object.entries(frobozzRooms || {})) {
            const game = String(room?.game || '').trim();
            const objectId = String(room?.canonical_room_id || '').trim();
            if (game && objectId) {
                frobozzRoomByObjectId.set(`${game}:${objectId}`, mapRoomId);
            }
        }
        const frobozzStableRoomId = endpoint => {
            const raw = String(endpoint || '').trim();
            if (!raw) return '';
            if (frobozzRooms?.[raw]) return raw;
            const directRoom = Object.entries(frobozzRooms || {}).find(([, room]) =>
                `${String(room?.game || '').trim()}:${String(room?.canonical_room_id || '').trim()}` === raw
            );
            return directRoom ? directRoom[0] : '';
        };
        const frobozzConnectorGame = connector => {
            const explicitGame = String(connector?.game || '').trim();
            if (explicitGame) {
                return explicitGame;
            }
            return frobozzRoomGame(connector?.from) || frobozzRoomGame(connector?.to);
        };
        const tintFrobozzHierarchy = (root, game) => {
            if (!root || !game) {
                return;
            }
            const color = frobozzStoryColor(game);
            const meshes = [];
            if (root.material) {
                meshes.push(root);
            }
            for (const mesh of root.getChildMeshes?.(false) || []) {
                if (mesh?.material) {
                    meshes.push(mesh);
                }
            }
            for (const mesh of meshes) {
                const originalMaterial = mesh.material;
                const material = originalMaterial?.clone?.(
                    `${originalMaterial.name || 'frobozz-material'}:${game}:${mesh.uniqueId}`
                ) || originalMaterial;
                if (!material) {
                    continue;
                }
                if ('diffuseColor' in material) {
                    material.diffuseColor = color.clone();
                }
                if ('albedoColor' in material) {
                    material.albedoColor = color.clone();
                }
                if ('emissiveColor' in material) {
                    material.emissiveColor = color.scale(0.08);
                }
                mesh.material = material;
            }
        };

        for (const n of candidates) {
            /* The Frobozz GLB encodes semantic identity in the actual named node.
             * Babylon can put the imported mesh below that node, while metadataOwner()
             * deliberately searches only glTF extras.  Resolve the named GLB owner first
             * so room:CCA:object:29 cannot collapse to an anonymous mesh/root. */
            const namedFrobozzOwner = frobozzIdentityOwner(n);
            const owner = namedFrobozzOwner || metadataOwner(n);
            let md = gltfExtras(owner);
            if (owner && !md.type) {
                const frobozzMetadata = frobozzMetadataForNode(owner);
                if (frobozzMetadata) {
                    owner.metadata = frobozzMetadata;
                    md = owner.metadata;
                }
            }
            if (!owner || seen.has(owner.uniqueId) || !md.type) {
                continue;
            }
            seen.add(owner.uniqueId);
            let presentationOwner = owner;
            if (md.type === 'room' && md.room_id) {
                const roomId = String(md.room_id);
                let roomNode = owner;

                /* Frobozz map.glb is a baked atlas, not a generated IFPlayer room GLTF.
                 * Its room mesh vertices are already expressed at gltfXYZ in world space;
                 * the named room node itself is at the origin.  Treating that node like a
                 * normal centered room and assigning map.json XYZ adds the old atlas
                 * coordinates a second time.  That was the source of the giant exploded
                 * map: every room was displaced by both coordinate systems.
                 *
                 * Wrap the baked mesh in a semantic room anchor.  The child translation
                 * removes the immutable atlas origin, while the anchor owns the editable
                 * map.json position.  From this point on the normal spatial editor contract
                 * is true again: roomNode absolute position IS the room center. */
                if (isFrobozzWorld) {
                    const gltfXYZ = Array.isArray(md.gltfXYZ) ? md.gltfXYZ.map(Number) : [];
                    if (gltfXYZ.length === 3 && gltfXYZ.every(Number.isFinite)) {
                        const originalParent = owner.parent || null;
                        const anchor = new BABYLON.TransformNode(`frobozz-room-anchor:${roomId}`, babylonScene);
                        anchor.parent = originalParent;
                        anchor.position.copyFromFloats(gltfXYZ[0], gltfXYZ[1], gltfXYZ[2]);
                        anchor.metadata = { ...md, frobozzBakedAtlasAnchor: true };

                        owner.parent = anchor;
                        owner.position.copyFromFloats(-gltfXYZ[0], -gltfXYZ[1], -gltfXYZ[2]);
                        owner.computeWorldMatrix?.(true);
                        roomNode = anchor;
                        presentationOwner = anchor;
                    }
                }

                babylonRoomNodes.set(roomId, roomNode);
                /* Keep the literal GLB identity as an alias too.  Spatial editing uses
                 * map.json IDs, while picking/debugging can hand us the room:... name. */
                const ownerName = String(owner.name || '').trim();
                if (ownerName.startsWith('room:')) {
                    babylonRoomNodes.set(ownerName, roomNode);
                    babylonRoomNodes.set(ownerName.slice('room:'.length), roomNode);
                }
                const canonicalRoomId = String(md.canonical_room_id || '').trim();
                const roomGame = String(md.game || '').trim();
                if (canonicalRoomId) {
                    /* An unqualified object:NN alias is unsafe in Frobozz because every
                     * hosted Z-machine has its own object table. Keep it for ordinary
                     * single-story maps only; Frobozz always qualifies by story/game. */
                    if (!isFrobozzWorld) {
                        babylonRoomNodes.set(canonicalRoomId, roomNode);
                    }
                    if (roomGame) {
                        babylonRoomNodes.set(`${roomGame}:${canonicalRoomId}`, roomNode);
                        babylonRoomNodes.set(`${roomGame.toUpperCase()}:${canonicalRoomId}`, roomNode);
                    }
                }
                const label = String(md.label || '').trim().toLowerCase();
                if (!isFrobozzWorld && label && !babylonRoomNames.has(label)) {
                    babylonRoomNames.set(label, roomNode);
                }
                if (isFrobozzWorld) {
                    tintFrobozzHierarchy(owner, String(md.game || frobozzRoomGame(roomId)).trim());
                }
            }
            if (md.type === 'object') {
                babylonObjectNodes.push(owner);
                if (String(md.role || '') === 'character') {
                    ensureMapCharacterLabel(owner, md);
                }
            }
            if (md.type === 'connection') {
                if (isFrobozzWorld) {
                    /* Frobozz connectors are also baked atlas geometry: their vertices
                     * already contain the complete original route in world coordinates.
                     * rebuildSpatialConnections() expects a centered UNIT-X primitive and
                     * scales it to the edited endpoint distance.  Reusing the baked mesh
                     * therefore multiplied an already-long connector by the new length,
                     * producing the enormous line/star field around the map.
                     *
                     * Keep the immutable baked connector hidden and give the normal
                     * connection rebuilder a clean unit primitive instead. */
                    owner.setEnabled?.(false);
                    if (typeof owner.visibility === 'number') {
                        owner.visibility = 0;
                    }
                    if ('isPickable' in owner) {
                        owner.isPickable = false;
                    }

                    const connectorId = String(md.id || md.connector_id || owner.name || 'connector');
                    const connectorGame = frobozzConnectorGame(md);
                    const stableFrom = frobozzStableRoomId(md.from);
                    const stableTo = frobozzStableRoomId(md.to);
                    if (!stableFrom || !stableTo) {
                        console.error('[terrain] Frobozz connector has unresolved object-ID endpoints', {
                            connector: connectorId,
                            from: md.from,
                            to: md.to
                        });
                        continue;
                    }
                    const interFloor = Boolean(md.inter_floor) || Number(md.from_layer) !== Number(md.to_layer);
                    const portal = Boolean(md.portal);
                    const connectorThickness = interFloor
                        ? (portal ? 1.90 : 1.65)
                        : (portal ? 0.22 : 0.14);
                    const connectorNode = BABYLON.MeshBuilder.CreateBox(
                        `frobozz-connector:${connectorId}`,
                        { width: 1, height: 1, depth: 1 },
                        babylonScene
                    );
                    const connectorColor = frobozzStoryColor(connectorGame);
                    const connectorMaterial = new BABYLON.StandardMaterial(
                        `frobozz-connector-material:${connectorId}`,
                        babylonScene
                    );
                    connectorMaterial.diffuseColor = connectorColor.clone();
                    connectorMaterial.emissiveColor = connectorColor.scale(0.08);
                    connectorMaterial.specularColor = BABYLON.Color3.Black();
                    connectorMaterial.alpha = interFloor ? 0.25 : 1.0;
                    connectorNode.material = connectorMaterial;
                    connectorNode.scaling.y = connectorThickness;
                    connectorNode.scaling.z = connectorThickness;
                    connectorNode.metadata = {
                        ...md,
                        from: stableFrom,
                        to: stableTo,
                        game: connectorGame,
                        connector_color: unifiedGameColor(connectorGame),
                        connector_alpha: connectorMaterial.alpha,
                        connector_thickness: connectorThickness,
                        frobozzDynamicConnector: true
                    };
                    connectorNode.isPickable = false;
                    babylonConnectionNodes.push(connectorNode);
                    babylonDynamicConnectionNodes.push(connectorNode);
                    presentationOwner = connectorNode;
                } else {
                    babylonConnectionNodes.push(owner);
                }
            }
            if (md.type === 'player') {
                try {
                    owner.setEnabled && owner.setEnabled(false);
                } catch (_err) {
                }
            }
            if (md.type !== 'player') {
                babylonLayerNodes.push(registerMapLayerNode(presentationOwner, md));
            }
        }
        // The generated world glTF can contain character placement captured when it
        // was built. Canonical topology owns which room a story character belongs to.
        // Rebind imported character nodes to that room before Map becomes visible so
        // stale generated placement (for example Jonathan Harker near Mountain Road)
        // cannot survive an updated Story start/location.
        const canonicalMapWorld = window.CIFWorld?.Current?.(activeGameKey());
        const canonicalTopologyRooms = Array.isArray(canonicalMapWorld?.topology?.rooms)
            ? canonicalMapWorld.topology.rooms
            : [];
        const characterRoomByName = new Map();
        for (const topologyRoom of canonicalTopologyRooms) {
            const canonicalRoomId = String(topologyRoom?.id || '').trim();
            for (const topologyObject of topologyRoom?.objects || []) {
                if (String(topologyObject?.role || '').toLowerCase() !== 'character') {
                    continue;
                }
                const characterName = String(topologyObject?.name || '').trim().toLowerCase();
                if (characterName && canonicalRoomId) {
                    characterRoomByName.set(characterName, canonicalRoomId);
                }
            }
        }
        for (const objectNode of babylonObjectNodes) {
            const metadata = gltfExtras(objectNode);
            if (String(metadata.role || '').toLowerCase() !== 'character') {
                continue;
            }
            const characterName = String(metadata.object_name || metadata.label || '').trim().toLowerCase();
            const canonicalRoomId = characterRoomByName.get(characterName);
            if (!canonicalRoomId) {
                continue;
            }
            metadata.room_id = canonicalRoomId;
        }

        /* map.json/unified_scene.json is the editor authority for room XYZ/floors.
                   The imported glTF may still carry the pre-override generated layer metadata.
                   Apply the final editable spatial positions before deriving floor controls so
                   empty/stale floors cannot appear and camera fitting/orbit uses the actual scene. */ if (unifiedSpatialScene && unifiedSpatialScene.rooms) {
            for (const room of Object.values(unifiedSpatialScene.rooms)) {
                if (!room) {
                    continue;
                }
                /* Frobozz is one composite Project map. All child worlds must be
                 * placed from shared map.json before connectors/camera are rebuilt. */
                if (!isFrobozzWorld && String(room.game || '') !== activeGameKey()) {
                    continue;
                }
                applySpatialRoomToBabylon(room, false);
            }
        }
        // Apply canonical room ownership immediately, even before interpreter live
        // state exists. This is the initial Map placement path for authored characters.
        for (const objectNode of babylonObjectNodes) {
            const metadata = gltfExtras(objectNode);
            if (String(metadata.role || '').toLowerCase() !== 'character') {
                continue;
            }
            const roomId = String(metadata.room_id || '').trim();
            const roomNode = babylonRoomNodes.get(roomId);
            if (!roomNode) {
                continue;
            }
            roomNode.computeWorldMatrix?.(true);
            const roomPosition = roomNode.getAbsolutePosition();
            const roomTop = platformTopWorld(roomNode);
            objectNode.setAbsolutePosition(new BABYLON.Vector3(
                roomPosition.x + Number(metadata.local_x || 0),
                roomTop + Number(metadata.local_y || 0.35),
                roomPosition.z + Number(metadata.local_z || 0)
            ));
            const label = ensureMapCharacterLabel(objectNode, metadata);
            if (label) {
                const objectPosition = objectNode.getAbsolutePosition();
                label.setAbsolutePosition(new BABYLON.Vector3(
                    objectPosition.x,
                    roomTop + 1.75,
                    objectPosition.z
                ));
            }
        }

        /* The spatial scene is the floor authority.  Imported glTF metadata is a
                   presentation artifact and may be incomplete/stale for newly generated games. */ const activeGame=String(activeGameKey()||'');
        for (const room of Object.values((unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        })) {
            if (!room) {
                continue;
            }
            const game=String(room.game||'');
            if (activeGame && game && game!==activeGame) {
                continue;
            }
            const worldY=Number(spatialWorldXYZ(room)[1]);
            const semantic=Number(room.floorY);
            const layer=Number.isFinite(semantic)?semantic:worldY;
            if (Number.isFinite(layer)) {
                levels.add(layer);
            }
        }
        mapLayerLevels = [...levels].sort((a, b) => b - a);
        captureMapLayerCenters();
        rebuildMapSectionControls();
        createSectionScenery();
        createRoomLabels();
        babylonPlayer = BABYLON.MeshBuilder.CreateSphere('agent:Agatha',{
            diameter: 1.05, segments: 16
        }, babylonScene);
        const mat = new BABYLON.StandardMaterial('agent-material:Agatha', babylonScene);
        mat.diffuseColor = new BABYLON.Color3(0.086, 0.467, 1);
        mat.emissiveColor = new BABYLON.Color3(0.086, 0.467, 1).scale(.28);
        mat.specularColor = BABYLON.Color3.Black();
        mat.disableDepthWrite = true;
        babylonPlayer.material = mat;
        babylonPlayer.renderingGroupId = 3;
        babylonPlayer.isPickable = false;
        babylonPlayer.alwaysSelectAsActiveMesh = true;
        // This mesh is Agatha, not the human Player.  Keeping `type: player` here
        // made downstream map presentation treat the solver actor as the human.
        babylonPlayer.metadata ={
            type: 'agent', agent_name: 'Agatha'
        };
        await CIFMapRuntime.installMapPlayerModel();
        applyMapLayerSpacingFrame(mapViewMode === 'diagram' ? Number(mapLayerSpacingSetting || 1) * 0.5 : Number(mapLayerSpacingSetting || 1));
        applyMapFloorScaleFrame((mapViewMode === 'diagram' || mapViewMode === 'agent') ? 0 : 1);
        rebuildSpatialConnections();
        fitMapCamera();
        if (lastLiveState) {
            updateMapLive(lastLiveState);
        }
        createMapEnvironment();
        if (window.CIFMapTerrain) {
            await CIFMapTerrain.Install();
        }
        /* Room + projector + sweep beams are ordinary 3D Chess presentation. Build after live actors so beam targets exist. */ applyMapVisibility();
        /* Story-owned floor offsets/settings can finish restoring after the imported
                   scene has been created. Connections must therefore be rebuilt from FINAL
                   rendered room transforms, not the pre-restore GLTF positions. Changing
                   Floor Spacing used to accidentally perform this missing refresh. */ requestAnimationFrame(()=>requestAnimationFrame(()=> {
            CIFMapRuntime.applyMapLayerSpacingFrame(mapLayerSpacingFactor);
                if (typeof rebuildSpatialConnections==='function') {
                    rebuildSpatialConnections();
                }
                CIFMapRuntime.updateCurrentSelectionBounds();
        }));
    }
    /** Install the standardized humanoid on the existing authoritative map-agent carrier. */
    static resetInputCameraForMode(mode) {
        if (!babylonScene || !babylonCamera || !window.BABYLON) {
            return;
        }
        if (mode === 'orbit') {
            this.activateOrbitCamera();
            const preset = this.cameraPresetForVisibleRooms({
                allLevels: mapLayerFilter === null
            });
            if (preset) {
                babylonCamera.setTarget(preset.target);
                babylonCamera.alpha = preset.alpha;
                babylonCamera.beta = preset.beta;
                babylonCamera.radius = preset.radius;
                resetMapCameraInertia();
            }
            return;
        }
        if (mode === 'walk') {
            // Capture the map's initial Player room once. Switching back to Walk
            // always returns to this start-room eye/heading instead of preserving
            // a prior Walk/Orbit camera position.
            if (!this.mapWalkStartPose) {
                const anchor = this.playerCameraAnchor('Player', lastLiveState || {
                }) || this.playerCameraAnchor('Agatha', lastLiveState || {
                });
                if (anchor?.eye && anchor?.target) {
                    this.mapWalkStartPose ={
                        eye: anchor.eye.clone(), target: anchor.target.clone()
                    };
                } else {
                    const preset = this.cameraPresetForVisibleRooms({
                        allLevels: mapLayerFilter === null
                    });
                    if (preset) {
                        const eye = preset.target.add(new BABYLON.Vector3(0, 1.7, Math.max(2, preset.radius * .15)));
                        this.mapWalkStartPose ={
                            eye, target: preset.target.clone()
                        };
                    }
                }
            }
            if (this.mapWalkStartPose) {
                babylonCamera.position.copyFrom(this.mapWalkStartPose.eye);
                babylonCamera.setTarget(this.mapWalkStartPose.target);
            }
        }
    }

    static ApplyInputMode(mode,{
        force = false, resetCamera = true
    }
    ={
    }) {
        if (!babylonScene || !mapCanvas || !window.CIFPlayerInput) {
            return;
        }
        const selected = ['orbit','fly','walk'].includes(mode) ? mode : 'orbit';
        if (!force && CIFPlayerInput.mapController && CIFPlayerInput.mapMode === selected) {
            return;
        }
        // A Fly controller owns a temporary UniversalCamera. Persist the view
        // through that active camera BEFORE removing the controller; removal
        // restores/disposes the temporary camera and would otherwise throw away
        // the position reached while navigating Map.
        if (CIFPlayerInput.mapController && CIFPlayerInput.mapMode === 'fly') {
            window.CIFMapTerrain?.QueueLocalBuildViewSave?.();
        }
        CIFPlayerInput.mapMode = selected;
        CIFPlayerInput.save();
        CIFPlayerInput.RemoveMapController();
        if (resetCamera) {
            this.resetInputCameraForMode(selected);
        }
        if (selected === 'orbit') {
            this.activateOrbitCamera();
            CIFPlayerInput.InstallMapController(babylonScene, babylonCamera, mapCanvas, 'orbit');
        } else {
            const source = babylonScene.activeCamera || babylonCamera;
            CIFPlayerInput.InstallMapController(babylonScene, source, mapCanvas, selected);
        }
        CIFPlayerInput.SyncModeButtons();
    }

    static async WaitForLiveCanvasLayout() {
        if (!mapCanvas) {
            throw new Error('Live Babylon canvas is missing');
        }
        // WebKit does not guarantee layout in the same turn that the RPG host is
        // revealed/reparented. Test must not initialize against a 0x0 CSS surface.
        for (let attempt = 0; attempt < 4; attempt += 1) {
            await new Promise(resolve => requestAnimationFrame(() => resolve()));
            const rect = mapCanvas.getBoundingClientRect?.();
            if ((rect?.width || mapCanvas.clientWidth) > 0 && (rect?.height || mapCanvas.clientHeight) > 0) {
                babylonEngine?.resize?.();
                console.info('[live-world] live canvas laid out', {
                    width: rect?.width || mapCanvas.clientWidth,
                    height: rect?.height || mapCanvas.clientHeight,
                    parent: mapCanvas.parentElement?.id || ''
                });
                return true;
            }
        }
        throw new Error(`Live Babylon canvas has no layout in ${stageMode} mode`);
    }

    // Stage changes are serialized for the lifetime of the page. The live world
    // is one mutable Babylon scene, so Map initialization and Test activation may
    // never run concurrently. Previously a Test click could enter while the
    // initial Map -> RPG superset preparation was still awaiting world work. The
    // second transition then captured a half-built Test world as Map and started a
    // second Testing Grounds installation into the same scene.
    static stageTransitionTail = Promise.resolve();
    static stageTransitionSerial = 0;
    static loadingShield = null;
    static loadingKeyBlocker = null;

    // Test view is presentation state owned by Test, not Map. Keep an exact
    // in-memory snapshot across Map/Test view switches so Map activity can never
    // overwrite the player's Test position/look direction. Game Save still uses
    // CIGameState as its durable authority; this snapshot only bridges views.
    static parkedTestPlayerView = null;
    static viewAutosaveTimer = null;
    static viewAutosaveIntervalMilliseconds = 5000;
    static viewAutosaveLifecycleBound = false;

    static TestViewStorageKey() {
        // v5 is the authored-world coordinate frame. v4 was written while Test
        // still used a separate scaled Story presentation; restoring those values
        // into the shared Map world can place the player hundreds of world units
        // away from the actual entry room. Do not migrate that incompatible view.
        const gameKey = typeof activeGameKey === 'function' ? activeGameKey() : 'story';
        return `cinterforge.ifplayer.test-view.v5:${String(gameKey)}`;
    }

    static SaveTestPlayerViewMirror(player = this.parkedTestPlayerView) {
        if (!player) return false;
        try {
            localStorage.setItem(this.TestViewStorageKey(), JSON.stringify(player));
            return true;
        } catch (error) {
            console.error('[test-view] local mirror save failed', error);
            return false;
        }
    }

    static LoadTestPlayerViewMirror() {
        try {
            return JSON.parse(localStorage.getItem(this.TestViewStorageKey()) || 'null');
        } catch (error) {
            console.error('[test-view] durable Test view load failed', error);
            return null;
        }
    }

    static CaptureTestPlayerView({ persist = true, reason = 'checkpoint' } = {}) {
        const movement = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT;
        const player = window.CIGameState?.CapturePlayer?.({ movement });
        if (!player) return false;
        this.parkedTestPlayerView = structuredClone(player);
        if (persist) this.SaveTestPlayerViewMirror(this.parkedTestPlayerView);
        console.info('[test-view] captured', {
            reason,
            persisted: persist,
            position: this.parkedTestPlayerView.position,
            cameraPosition: this.parkedTestPlayerView.cameraPosition,
            cameraTarget: this.parkedTestPlayerView.cameraTarget
        });
        return true;
    }

    static EnsureViewAutosave() {
        if (!this.viewAutosaveTimer) {
            this.viewAutosaveTimer = window.setInterval(() => {
                if (stageMode === 'map') {
                    void window.CIFMapTerrain?.SaveLocalBuildView?.();
                } else if (stageMode === 'rpg') {
                    this.CaptureTestPlayerView({ persist: true, reason: 'interval' });
                }
            }, this.viewAutosaveIntervalMilliseconds);
        }
        if (!this.viewAutosaveLifecycleBound) {
            this.viewAutosaveLifecycleBound = true;
            const saveActiveView = () => {
                if (stageMode === 'map') {
                    const view = window.CIFMapTerrain?.CaptureLocalBuildView?.();
                    if (view?.camera) window.CIFMapTerrain?.SaveLocalBuildViewMirror?.(view);
                } else if (stageMode === 'rpg') {
                    this.CaptureTestPlayerView({ persist: true, reason: 'page-exit' });
                }
            };
            window.addEventListener('pagehide', saveActiveView);
            window.addEventListener('beforeunload', saveActiveView);
        }
    }

    static RestoreTestPlayerView() {
        if (!this.parkedTestPlayerView) {
            const persisted = this.LoadTestPlayerViewMirror();
            if (persisted) {
                this.parkedTestPlayerView = structuredClone(persisted);
                console.info('[test-view] loaded persisted Test view', {
                    key: this.TestViewStorageKey(),
                    position: this.parkedTestPlayerView.position,
                    cameraPosition: this.parkedTestPlayerView.cameraPosition,
                    cameraTarget: this.parkedTestPlayerView.cameraTarget
                });
            }
        }
        if (!this.parkedTestPlayerView) return false;
        const session = window.CIGameState?.Session?.();
        if (!session) return false;
        session.player = structuredClone(this.parkedTestPlayerView);
        const restored = window.CIGameState?.RestorePlayer?.({
            movement: window.CINTERFORGE_RPG_MOVEMENT_CONTEXT
        }) === true;
        console.info('[test-view] restored after entering Test', {
            restored,
            position: this.parkedTestPlayerView.position,
            cameraPosition: this.parkedTestPlayerView.cameraPosition,
            cameraTarget: this.parkedTestPlayerView.cameraTarget
        });
        return restored;
    }

    static ShowLoadingShield(message = 'Loading world…') {
        const viewport = document.getElementById('viewport');
        if (!viewport) {
            console.error('[live-world] cannot show Map/Test loading barrier: #viewport is missing');
            return;
        }

        let shield = this.loadingShield;
        if (!shield || !shield.isConnected || shield.parentElement !== viewport) {
            shield?.remove?.();
            shield = document.createElement('div');
            shield.id = 'cif-live-world-loading-shield';
            Object.assign(shield.style, {
                position: 'absolute',
                inset: '0',
                zIndex: '2147483646',
                background: 'rgba(0, 0, 0, 0.72)',
                color: '#fff',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                textAlign: 'center',
                fontFamily: 'system-ui, sans-serif',
                fontSize: '16px',
                fontWeight: '600',
                letterSpacing: '0.01em',
                pointerEvents: 'auto',
                cursor: 'wait'
            });
            const messageNode = document.createElement('div');
            messageNode.dataset.role = 'message';
            Object.assign(messageNode.style, {
                padding: '10px 14px',
                borderRadius: '6px',
                background: 'rgba(0, 0, 0, 0.72)'
            });
            shield.appendChild(messageNode);
            viewport.appendChild(shield);
            this.loadingShield = shield;
        }
        const messageNode = shield.querySelector('[data-role="message"]');
        if (messageNode) {
            messageNode.textContent = String(message || 'Loading world…');
            messageNode.style.whiteSpace = 'normal';
        }
        shield.hidden = false;
        shield.style.display = 'flex';
        console.info('[live-world] Map/Test loading barrier', { message: String(message || '') });
    }

    static UpdateLoadingShield(message) {
        if (!this.loadingShield || this.loadingShield.hidden) return;
        const messageNode = this.loadingShield.querySelector('[data-role="message"]');
        if (messageNode) messageNode.textContent = String(message || 'Loading world…');
    }

    static HideLoadingShield() {
        document.documentElement.classList.remove('if-project-bootstrapping');
        if (this.loadingShield) {
            this.loadingShield.hidden = true;
            this.loadingShield.style.display = 'none';
        }
        console.info('[live-world] Map/Test loading barrier cleared');
    }

    static FailLoadingShield(error) {
        const message = `World failed to load\n${String(error?.message || error || 'Unknown error')}`;
        this.ShowLoadingShield(message);
        const messageNode = this.loadingShield?.querySelector('[data-role="message"]');
        if (messageNode) messageNode.style.whiteSpace = 'pre-line';
        console.error('[live-world] Map/Test loading barrier failed', error);
    }

    static async setStageMode(mode, options = {}) {
        const serial = ++this.stageTransitionSerial;
        const requestedMode = String(mode || '');
        const previous = this.stageTransitionTail.catch(() => {});
        const transition = previous.then(async () => {
            console.info('[live-world] stage transition begin', { serial, mode: requestedMode });
            const needsWorldBarrier = requestedMode === 'map'
                ? !babylonScene
                : requestedMode === 'rpg'
                    ? (!babylonScene || window.CIFPlayerRPG?.liveWorldReady !== true)
                    : false;
            if (requestedMode !== 'map' && requestedMode !== 'rpg') {
                this.HideLoadingShield();
            }
            if (needsWorldBarrier) {
                this.ShowLoadingShield(requestedMode === 'rpg'
                    ? 'Loading Test world…'
                    : 'Loading world and physics…');
            }
            try {
                const result = await this._setStageModeUnlocked(mode, options);
                if (needsWorldBarrier) this.HideLoadingShield();
                return result;
            } catch (error) {
                if (needsWorldBarrier) this.FailLoadingShield(error);
                throw error;
            } finally {
                console.info('[live-world] stage transition complete', { serial, mode: requestedMode });
            }
        });
        this.stageTransitionTail = transition;
        return await transition;
    }

    static async _setStageModeUnlocked(mode,{
        persist = true
    }
    ={
    }) {
        const requestedMode = ['map', 'session', 'objaverse', 'rpg', 'input', 'code'].includes(mode) ? mode : 'graph';
        const previousStageMode = stageMode;

        // The Map camera belongs exclusively to the editor view. Capture it before
        // ANY Test presentation/camera mutation, then detach its autosave observer.
        // Otherwise the shared ArcRotateCamera receives RPG targets and those Test
        // coordinates get persisted as the user's Map view.
        if (previousStageMode === 'map' && requestedMode !== 'map') {
            try {
                await window.CIFMapTerrain?.SaveLocalBuildView?.();
                window.CIFMapTerrain?.SuspendLocalBuildCameraAutosave?.();
            } catch (error) {
                console.error('[build-view] final save before leaving Map failed', error);
            }
        }

        // Session is an overlay/view of the live Test session, not a gameplay
        // lifecycle stage.  Opening the interpreter while Test is active must not
        // dispose Babylon, Player services, physics, inventory, or CIGameState.
        // Keep RPG authoritative underneath and only reveal the Session view.
        if (previousStageMode === 'rpg' && requestedMode === 'session') {
            CIFLobby?.setSessionOverlayVisible?.(true);
            return;
        }

        // Map and Test are views over one live project lifetime. Leaving Test must
        // not destroy/reload its world. Park rendering/input only; the authored
        // CIFWorld, gameplay state, meshes, player and camera remain alive until the
        // project itself changes or an explicit reload boundary is requested.
        if (previousStageMode === 'rpg' && requestedMode !== 'rpg') {
            CIFMapRuntime.CaptureTestPlayerView({ persist: true, reason: 'leave-test' });
            window.CIFPlayerInput?.RemoveRPGController?.();
            // Both room presentations stay resident. Leaving Test parks only the
            // RPG controller/UI; ApplyLiveWorldMode swaps the Map placeholders and
            // Test solid room presentation without destroying either one.
            window.CIFPlayerRPG?.RemoveTestContent?.();
            console.info('[live-world] Test parked; resident room presentations retained');
        }

        // Local project authoring still resolves all normal assets from Cloudflare.
        stageMode = requestedMode;
        if (['session','rpg'].includes(stageMode) && typeof CIFLobby !== 'undefined') {
            CIFLobby.rememberExecutionStage(stageMode);
        }
        if (persist) {
            try {
                localStorage.setItem(stageModeStorageKey, stageMode);
            } catch (_) {
            }
        }
        ifGetElementById('if_root')?.classList.toggle('if_map-mode', stageMode === 'map');
        ifGetElementById('if_root')?.classList.toggle('if_session-mode', stageMode === 'session');
        ifGetElementById('if_root')?.classList.toggle('if_objaverse-mode', stageMode === 'objaverse');
        ifGetElementById('if_root')?.classList.toggle('if_rpg-mode', stageMode === 'rpg');
        ifGetElementById('if_root')?.classList.toggle('if_input-mode', stageMode === 'input');
        ifGetElementById('if_root')?.classList.toggle('if_code-mode', stageMode === 'code');
        CIFLobby?.syncCodeSessionView?.();
        if (stageMode === 'map') {
            const viewport = ifGetElementById('viewport');
            if (viewport && mapCanvas?.parentElement !== viewport) {
                viewport.appendChild(mapCanvas);
            }
            CIFMapRuntime.SetMapPresentationEnabled(true);
            babylonEngine?.resize?.();
        } else if (stageMode === 'rpg') {
            // Commit the CSS mode first (above), then move the one live canvas into
            // the now-visible Test host.  This preserves a non-zero render surface
            // throughout world population and avoids a fake scene reload/black frame.
            const rpgRuntime = ifGetElementById('rpg-runtime');
            if (rpgRuntime && mapCanvas?.parentElement !== rpgRuntime) {
                rpgRuntime.prepend(mapCanvas);
            }
            mapCanvas?.classList.add('visible');
            CIFMapRuntime.SetMapPresentationEnabled(false);
            await CIFMapRuntime.WaitForLiveCanvasLayout();
        }
        /* Stage changes can reveal #right-column after it was not laid out (notably
                   returning from Player/Test surfaces).  The World panel is absolutely
                   positioned, so a stale top=0 lets #property-frame paint over the World
                   title and property tabs even though the tabs still exist in the DOM.
                   Recompute from the actual visible chrome now and once more after WebKit's
                   next layout pass.  This restores the existing World Browser;
                    it does not
                   recreate or replace any of its tabs. */ if (typeof layoutFrames === 'function') {
            layoutFrames();
            requestAnimationFrame(() => layoutFrames());
        }
        // A loaded Code-OSS iframe remains alive when its stage is hidden. Its
        // asynchronous workbench/terminal startup can otherwise reclaim keyboard
        // focus after Build has focused the canvas. Make the hidden iframe inert so
        // physical Build input remains owned by IFPlayer; re-enable it only on Code.
        const codeWorkbenchFrame=ifGetElementById('code-workbench');
        if(codeWorkbenchFrame) {
            // Keep the Code-OSS browsing context fully mounted and non-inert.
            // CSS owns visibility/pointer routing; toggling iframe inert can cause
            // WebKit to suspend/recreate terminal/output surfaces.
            codeWorkbenchFrame.inert = false;
            if(stageMode !== 'code') {
                // `iframe.blur()` only blurs the iframe DOM element.  Code-OSS keeps
                // focus inside its own browsing context, so keyboard events never
                // reach IFPlayer Build even though the hidden iframe is inert.  Blur
                // that browsing context explicitly before returning focus to Build.
                try {
                    codeWorkbenchFrame.contentWindow?.blur?.();
                } catch (_) {
                }
                try {
                    codeWorkbenchFrame.blur();
                } catch (_) {
                }
                try {
                    window.focus();
                } catch (_) {
                }
            }
        }
        graphTab.classList.toggle('active', stageMode === 'graph');
        mapTab.classList.toggle('active', stageMode === 'map');
        codeTab && codeTab.classList.toggle('active', stageMode === 'code');
        sessionTab && sessionTab.classList.toggle('active', stageMode === 'session');
        objaverseTab && objaverseTab.classList.toggle('active', stageMode === 'objaverse');
        const rpgTab=ifGetElementById('rpg-tab');
        rpgTab && rpgTab.classList.toggle('active', stageMode === 'rpg' || stageMode === 'session');
        const inputTab=ifGetElementById('input-tab');
        inputTab && inputTab.classList.toggle('active', stageMode === 'input');
        if (stageMode !== 'map') {
            window.CIFPlayerInput?.RemoveMapController?.();
            window.CIPlayerInventory?.DisposeBuild?.();
        }
        if (stageMode !== 'rpg') {
            window.CIFPlayerInput?.RemoveRPGController?.();
        }
        // One Babylon engine renders the live superset world for both Map and
        // Test. Stage changes switch cameras/controllers/presentation layers only;
        // they must never stop the shared render loop.
        if (stageMode !== 'objaverse' && window.CIFAssetBrowser?.SuspendRendering) {
            CIFAssetBrowser.SuspendRendering();
        }
        if (stageMode === 'graph') {
            if (window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE===true) {
                await refreshMajorSurfaces(Number(window.CINTERFORGE_IF_LOCAL_WORLD_REVISION||0), false);
            }
        } else if (stageMode === 'map') {
            // Map/F4 is a view over the already-live authored CIFWorld. Do not
            // reload WorldData merely because the user changed views. Disk/cloud
            // replacement is an explicit project/open/Pull/reload boundary; normal
            // Map <-> Test transitions preserve the same in-memory world authority.
            const liveGame = String(activeGameKey?.() || '').trim();
            const currentWorld = liveGame ? window.CIFWorld?.Current?.(liveGame) : null;
            if (!currentWorld) {
                for (const [game] of CIFWorldStore.storyEntries()) {
                    await CIFWorldStore.loadWorldDataForGame(game, true);
                }
                console.info('[live-world] authored CIFWorld loaded for first view', { game: liveGame });
            } else {
                console.info('[live-world] reusing authored CIFWorld', { game: liveGame });
            }
            const mapRuntimeWasReady = babylonReady;
            await ensureBabylon();
            // Graph refresh is deliberately presentation-local and cannot rebuild
            // Map. The Babylon authoring world is projected exactly once below (or
            // by first-time ensureBabylon(), which enters through reloadGltf()).
            await refreshMajorSurfaces(0, true);
            // Map/Test is now one live world. A mode switch must never reconstruct
            // Terrain or re-project CIFWorld from disk. ReloadCanonicalAssets() and
            // (Open/Pull/reload), not presentation transitions. Re-entering Map keeps
            // the exact resident Terrain, rooms, generated runtime meshes and edits.
            // The shared render loop likewise remains running continuously.
            if (!mapRuntimeWasReady) {
                console.info('[live-world] initial Map world ready; subsequent Map/Test switches are presentation-only');
            } else {
                console.info('[live-world] Map resumed without world reload', {
                    terrainInstances: window.CIFMapTerrain?.instances?.length || 0,
                    sceneMeshes: babylonScene?.meshes?.length || 0
                });
            }
            babylonEngine && babylonEngine.resize();
            if (lastLiveState) {
                updateMapLive(lastLiveState);
            }
            /* Map activation owns the background-environment contract. Rebuild it
                           only AFTER CIFWorld has been projected. Environment is scenery: it
                           never creates, joins, positions, or counts authoring rooms. */
            const canonicalRenderedRooms = new Set();
            for (const node of babylonRoomNodes.values()) {
                if (node) canonicalRenderedRooms.add(node.uniqueId ?? node.name);
            }
            console.info('[if-environment] map entry presentation resume',{
                hadRoot: !!babylonEnvironmentRoot,
                priorMeshCount: babylonEnvironmentMeshes.length,
                canonicalRoomCount: window.CIFWorld?.Current?.(activeGameKey())?.rooms?.size ?? 0,
                renderedRoomCount: canonicalRenderedRooms.size,
                layerCount: babylonLayerNodes.length
            });
            // The Map environment is part of the live superset scene. Re-entering
            // Map must not dispose/recreate it. Build it only on first entry; later
            // mode switches merely reapply Map visibility/presentation state.
            const sharedEnvironmentReady = CIFMapRuntime.mapEnvironmentReady();
            if (!sharedEnvironmentReady) {
                createMapEnvironment();
            }
            applyMapVisibility();
            /* Terrain must already exist when Map first becomes interactive. A startup
                           race can leave the base map ready while Terrain Install returned before
                           its rows were available;
                            clicking the 3D toolbar later happened to run
                           enough map work to make the Castle appear. Retry the canonical Terrain
                           install here only when there is no live Terrain instance in this scene. */ if(window.CIFMapTerrain) {
                const liveTerrain=Array.isArray(CIFMapTerrain.instances)&&CIFMapTerrain.instances.some(i=>i?.mesh?.getScene?.()===babylonScene&&!i.mesh.isDisposed?.());
                if (!liveTerrain) {
                    await CIFMapTerrain.Install();
                }
                /* Build authoring remains available while the browser-owned IF session is live.
                                   Session authority owns interpreter state;
                                       it must not turn the editor read-only. */ for(const i of (CIFMapTerrain.instances||[]))if(i?.mesh)i.mesh.isPickable=true;
                ifGetElementById('if_root')?.classList.remove('if-build-readonly');
                /* Initial Map entry restores the authored cross-section directly.
                                   Do not transiently switch Terrain to Whole: section presentation and
                                   section-aware picking must work in the same authored state. */ CIFMapTerrain.RestoreAuthoredSectionFor3D?.();
            }
            const environmentReady = CIFMapRuntime.mapEnvironmentReady();
            console.info('[if-environment] map entry rebuild complete',{
                created: !!babylonEnvironmentRoot, ready: environmentReady, meshCount: babylonEnvironmentMeshes.length
            });
            if (!environmentReady) {
                throw new Error('IFPlayer Map shared sky/world-time environment failed to initialize.');
            }
            loadMovementEvents();
            /* Installing the Orbit input controller must not itself reframe Build.
                           The World camera was restored by CIFMapTerrain.Install();
                            resetting
                           here used to overwrite that saved view every time Build activated. */ this.ApplyInputMode('orbit',{
                force:true, resetCamera:false
            });
            /* Build activation never invokes View Reset. CIFMapTerrain.Install()
                           frames a never-authored World once, while an authored build_camera is
                           restored below. Re-entering Build therefore preserves the user's view. */ if (!this._initialOverviewAppliedThisSession) this._initialOverviewAppliedThisSession = true;
            const buildHost=mapCanvas?.parentElement||ifGetElementById('if_root');
            window.CIPlayerInventory?.InstallBuild?.({
                host:buildHost,palette:window.CIFMapTerrain?.Palette?.()||[],inventorySize:36,hotbarSize:9,saved:window.CIFMapTerrain?.persistedSettings?.build_inventory||null
            });
            /* Restore the World-authored camera LAST. CIFMapTerrain.Install() occurs
                           before Build activation finishes, so restoring there allowed later
                           activation/controller setup to override the saved view. This is the
                           final camera mutation performed by automatic Map entry. */ /* Personal Build view is machine-local editor state, not World state.
                           Restore it after every automatic camera mutation.  If no local view has
                           ever been saved for this story, fall back to the authored camera/default. */ let restoredLocalBuildView = false;
            /* Reconciliation changes World geometry, not the user's personal camera.
               Always try the machine-local Map view first.  The previous branch
               framed reconciled Terrain before attempting RestoreBuildCamera(), so
               every fresh process launch skipped restore and immediately persisted
               the framed overview over the user's last view. */
            restoredLocalBuildView = await window.CIFMapTerrain?.RestoreBuildCamera?.();
            if (!restoredLocalBuildView && window.CIFMapTerrain?.persistedSettings?.build_camera) {
                restoredLocalBuildView = !!window.CIFMapTerrain.RestorePersistedBuildCamera?.();
            }
            if (mapRuntimeWasReady && restoredLocalBuildView) {
                console.info('[build-view] restored parked Map camera after Test');
            }
            if (!restoredLocalBuildView) {
                const preset = CIFMapRuntime.cameraPresetForVisibleRooms({
                    sectionView: false,
                    allLevels: true
                });
                if (preset) {
                    babylonCamera.setTarget(preset.target);
                    babylonCamera.alpha = preset.alpha;
                    babylonCamera.beta = preset.beta;
                    babylonCamera.radius = preset.radius;
                    babylonCamera.lowerRadiusLimit = preset.lowerRadiusLimit;
                    babylonCamera.upperRadiusLimit = preset.upperRadiusLimit;
                    CIFMapRuntime.resetMapCameraInertia();
                    console.info('[build-view] no compatible saved view; framed current spatial presentation');
                } else if (window.CIFMapTerrain?.buildPlacementReconciled) {
                    window.CIFMapTerrain.FrameAll?.();
                    console.info('[build-view] no compatible saved view; framed reconciled Terrain');
                }
            }
            if (window.CIFMapTerrain) {
                window.CIFMapTerrain.buildPlacementReconciled = false;
            }
            window.CIFMapTerrain?.BindLocalBuildCameraAutosave?.();
            CIFMapRuntime.EnsureViewAutosave();
            // Build remains gated until both resident room presentations are prepared.
            // Mode switching after this point is visibility/controller state only.
            this.ApplyInputMode('orbit', { force: true, resetCamera: false });
            CIFMapRuntime.ApplyLiveWorldMode('map');
            // This is the navigation home for this Map visit. R while Fly
            // returns here without changing input mode.
            this.captureMapEntryView();
            mapCanvas.focus({
                preventScroll:true
            });
            // Code-OSS may finish an asynchronous focus operation in the same turn
            // that Build becomes visible. Reassert Build focus on the next frame,
            // after the hidden Code iframe has been made inert.
            requestAnimationFrame(()=> {
                if(stageMode==='map') {
                    try {
                        mapCanvas.focus({
                            preventScroll:true
                        });
                    } catch (_) {
                    }
                }
            });
        } else if (stageMode === 'session') {
            await loadHumanSession();
            renderSession();
            if (activeSessionAgent === 'Player') {
                await ensureInitialPlayerSave();
            }
            sessionInput && sessionInput.focus();
        } else if (stageMode === 'objaverse') {
            await CIFAssetBrowser.Activate();
            const input = ifGetElementById('objaverse-search-input');
            input && input.focus();
        } else if (stageMode === 'code') {
            const frame = ifGetElementById('code-workbench');
            if (frame && (!frame.dataset.loaded || frame.src === 'about:blank')) {
                let workbenchUrl='';
                if (window.location.protocol === 'file:') {
                    // file:// has no /codeoss HTTP publication root.  Even when the
                    // staged bootstrap says Code-OSS is available, resolve the same
                    // packaged Web product directly from Builds instead of turning
                    // `/codeoss/...` into the invalid filesystem root `file:///codeoss/...`.
                    workbenchUrl=new URL('../../../Builds/InteractiveFiction/CodeOSS/Web/out/vs/code/browser/workbench/workbench.html?folder=cinterforge%3A%2F', window.location.href).href;
                } else if (window.CINTERFORGE_IF_CODEOSS_AVAILABLE === true) {
                    workbenchUrl=CIFRuntime.presentationAssetUrl('/codeoss/out/vs/code/browser/workbench/workbench.html?folder=cinterforge%3A%2F');
                }
                if(workbenchUrl) {
                    frame.hidden=false;
                    frame.src=workbenchUrl;
                    frame.dataset.loaded='true';
                    const offlineProject=ifGetElementById('code-offline');
                    if (offlineProject) {
                        offlineProject.hidden=true;
                    }
                } else {
                    frame.src='about:blank';
                    frame.dataset.loaded='missing';
                    console.error('[ifplayer-code] Code-OSS packaged Web runtime is missing');
                }
            }
            try {
                frame?.focus({
                    preventScroll:true
                });
            } catch (_) {
                try {
                    frame?.focus();
                } catch (_) {
                }
            }
        } else if (stageMode === 'input') {
            window.CIFPlayerInput?.ActivateInputStage?.();
        } else if (stageMode === 'rpg') {
            // A real Test entry starts with the interpreter view hidden. Session
            // visibility is presentation state and can be toggled after Test is
            // alive without changing stageMode or rebuilding the scene.
            CIFLobby?.setSessionOverlayVisible?.(false);
            // Test/F5 is strictly remote. CIFPlayerRPG.Activate() forces a fresh
            // scene, and the Regression/Story world resolvers load TestingGrounds and
            // managed assets from Cloudflare. Test never performs an implicit Pull or
            // Push; Save writes its live edits to local disk for a later explicit Push.
            await CIFMapRuntime.ensureBabylon();

            // Test may be the first 3D view entered for a project.  Presentation
            // ownership must therefore be established here as well as on Map entry.
            // Snapshot the already-realized CIFWorld BEFORE RPG attaches anything;
            // then snapshot only what RPG adds.  This makes first-entry Test and
            // Map->Test use the exact same superset classification.
            // Map-first and Test-first share one world-construction transaction.
            // Test is not allowed to independently snapshot or attach anything.
            CIFMapRuntime.EnsureViewAutosave();
            CIFMapRuntime.UpdateLoadingShield('Attaching RPG services to authored world…');
            await CIFPlayerRPG.Activate();
            // Local Test uses the already-prepared solid room/connector presentation
            // derived from the same canonical WorldData as Map. No room geometry is
            // rebuilt here and no alternate world is loaded.
            // Activate() may rebind the Test camera/controller, but a view switch is
            // not a New Game. Restore the exact live CIGameState pose/camera captured
            // when Test was parked so F5 resumes where the player was looking.
            // Restore the exact Test view captured when Test was parked. This is
            // intentionally separate from Map camera persistence and happens only
            // after Activate() has rebound the RPG controller/camera.
            if (!CIFMapRuntime.RestoreTestPlayerView()) {
                window.CIGameState?.RestorePlayer?.({
                    movement: window.CINTERFORGE_RPG_MOVEMENT_CONTEXT
                });
            }
            // Presentation ownership was captured and frozen during project-open
            // bootstrap. A mode switch is forbidden from reclassifying scene meshes.
            CIFMapRuntime.UpdateLoadingShield('Activating Test view…');
            CIFMapRuntime.ApplyLiveWorldMode('test');
            // F5 is a same-document runtime. Keep keyboard focus on the RPG
            // canvas so the shared IFPlayer action layer owns navigation.
            const canvas = mapCanvas;
            if (canvas) {
                if (!canvas.hasAttribute('tabindex')) {
                    canvas.setAttribute('tabindex', '0');
                }
                try {
                    canvas.focus({
                        preventScroll:true
                    });
                } catch (_) {
                    try {
                        canvas.focus();
                    } catch (_) {
                    }
                }
            }
        } else {
            if (lastLiveState) {
                updatePlayer(lastLiveState);
            }
            viewport.focus?.();
        }
    }
}
// External runtime consumers (notably CIFPlayerRPG) need the same live-world
// authority. Expose the actual compatibility facade class rather than creating a
// second scene bridge or copying Babylon ownership into another subsystem.
window.CIFMapRuntime = CIFMapRuntime;

// Map implementation ownership lives in Runtime/Engine/Map. Keep the historical
// CIFMapRuntime API as a compatibility facade for callers outside the Map subsystem.
const cifMapImplementationOwners = {
    activateOrbitCamera: window.CIFMapCamera,
    addFloorAboveSelected: window.CIFMapTransformCage,
    agathaIndicatorPose: window.CIFMap,
    agentAnimatedAnchor: window.CIFMap,
    agentEnclosureBounds: window.CIFMap,
    agentEyePosition: window.CIFMap,
    agentOwnVisual: window.CIFMapCamera,
    animateAgathaBetweenRooms: window.CIFMap,
    animateOrbitCamera: window.CIFMapCamera,
    animateSpecialistToRoom: window.CIFMap,
    applyFloorXZTransforms: window.CIFMapTransformCage,
    applyMapFloorScaleFrame: window.CIFMapTransformCage,
    applyMapLayerSpacingFrame: window.CIFMapTransformCage,
    applyMapVisibility: window.CIFMapShell,
    applySelectedFloorEmphasis: window.CIFMapShell,
    authoritativeLayerForRecord: window.CIFMapTransformCage,
    bindDronePointerControls: window.CIFMap,
    bindMapPickingControls: window.CIFMapSelection,
    bindOrbitPlanePanControls: window.CIFMapCamera,
    cameraPresetForVisibleRooms: window.CIFMapCamera,
    cancelOrbitCameraAnimation: window.CIFMapCamera,
    captureMapLayerCenters: window.CIFMapTransformCage,
    chessboardCenterForRoom: window.CIFMapCamera,
    clearAgentClipVolume: window.CIFMapShell,
    clearSpatialMapTargetHover: window.CIFMapSelection,
    clipHoloBeamToFirstSurface: window.CIFMap,
    configureOrbitCameraControls: window.CIFMapCamera,
    connectionKey: window.CIFMap,
    constrainDronePoseToEnclosure: window.CIFMap,
    consumeMovementEvents: window.CIFMap,
    createAgentSolidFloors: window.CIFMap,
    createHoloBeam: window.CIFMap,
    createMapEnvironment: window.CIFMap,
    createRoomLabels: window.CIFMap,
    createSectionScenery: window.CIFMap,
    createUnifiedAxisWidget: window.CIFMap,
    createUnifiedChessBoard: window.CIFMap,
    createUnifiedGameLabels: window.CIFMap,
    cumulativeFloorOffset: window.CIFMapTransformCage,
    currentSpatialSelectionRooms: window.CIFMapSelection,
    disposeMapEnvironment: window.CIFMap,
    disposeMapSpecialist: window.CIFMap,
    droneDesiredPose: window.CIFMap,
    easeMapMode: window.CIFMapCamera,
    ensureAgathaRoomIndicator: window.CIFMap,
    ensureCurrentAgentEnclosure: window.CIFMap,
    ensureMapCharacterLabel: window.CIFMap,
    ensureMapSpecialist: window.CIFMap,
    ensurePovCamera: window.CIFMapCamera,
    enterAgentPov: window.CIFMapCamera,
    enterPlayerCameraOverlay: window.CIFMapCamera,
    environmentFloorCornerTargets: window.CIFMap,
    environmentPlayerTargets: window.CIFMap,
    fitMapCamera: window.CIFMapCamera,
    fitMapControlsSingleRow: window.CIFMapShell,
    floorDisplayName: window.CIFMapTransformCage,
    floorMeshesByDisplayName: window.CIFMapTransformCage,
    groundFloorMeshes: window.CIFMapTransformCage,
    floorGridCellCounts: window.CIFMapTransformCage,
    floorOffset: window.CIFMapTransformCage,
    floorRoomRecords: window.CIFMapTransformCage,
    floorXZScale: window.CIFMapTransformCage,
    focusCameraOnSpatialRoom: window.CIFMapCamera,
    frameSelectedMapSection: window.CIFMapCamera,
    gltfExtras: window.CIFMap,
    hexAlpha: window.CIFMapShell,
    hexToColor3: window.CIFMap,
    hidePlayerCameraSelf: window.CIFMapCamera,
    horizonTargetFromRoom: window.CIFMapCamera,
    installMapPlayerModel: window.CIFMap,
    isolateMapLayerOrdinal: window.CIFMapShell,
    knownVisualRoomRoute: window.CIFMap,
    layerWalkPlaneY: window.CIFMap,
    lockAgentEnclosureToFloor: window.CIFMap,
    mapAgentRecord: window.CIFMap,
    mapCategoryConfig: window.CIFMapShell,
    mapEnvironmentBounds: window.CIFMap,
    mapEnvironmentMaterial: window.CIFMap,
    mapEnvironmentReady: window.CIFMap,
    mapLayerOffset: window.CIFMapTransformCage,
    mapNodeLayer: window.CIFMapShell,
    mapSectionAgentByLayer: window.CIFMapShell,
    mapSectionColor: window.CIFMap,
    metadataOwner: window.CIFMap,
    pickSpatialRoomAtClientPoint: window.CIFMapSelection,
    placeCurrentSpatialSelectionAtClientPoint: window.CIFMapPlacement,
    platformTopWorld: window.CIFMap,
    playerCameraAnchor: window.CIFMapCamera,
    previewMapFloorSpacingCheckerboards: window.CIFMapTransformCage,
    previewSpatialMapTargetAtClientPoint: window.CIFMapSelection,
    previewSpatialPlacementAtClientPoint: window.CIFMapPlacement,
    rebuildFloorSceneryAfterAuthoring: window.CIFMapTransformCage,
    rebuildHoloBeams: window.CIFMap,
    rebuildMapSectionControls: window.CIFMapShell,
    recenterOrbitOnVisibleStructure: window.CIFMapCamera,
    refreshMapConnectionSelectionStates: window.CIFMapSelection,
    refreshRoomLabelSelectionStates: window.CIFMapSelection,
    registerMapLayerNode: window.CIFMapTransformCage,
    removeSelectedFloor: window.CIFMapTransformCage,
    renderMapCategories: window.CIFMapShell,
    renderMapContextControls: window.CIFMapShell,
    resetAllMapView: window.CIFMapShell,
    resetMapCameraInertia: window.CIFMapCamera,
    resetMapCameraOrientation: window.CIFMapCamera,
    resolveMapAgentRoom: window.CIFMapShell,
    restoreInterFloorTubePresentation: window.CIFMapShell,
    restorePlayerCameraSelf: window.CIFMapCamera,
    roomAtPickedCheckerCell: window.CIFMapSelection,
    roomCameraPose: window.CIFMapCamera,
    roomCenterAndTop: window.CIFMap,
    roomFootprintSupport: window.CIFMap,
    runNextAgathaMovement: window.CIFMap,
    sampleConnectionPath: window.CIFMap,
    samplePolyline: window.CIFMap,
    selectSpatialRoomFromMap: window.CIFMapSelection,
    semanticFloorForSpatialRoom: window.CIFMapTransformCage,
    setCurrentSpatialSelection: window.CIFMapSelection,
    setCurrentSpatialSelectionIds: window.CIFMapSelection,
    setHoloBeamEndpoints: window.CIFMap,
    setMapFloorScale: window.CIFMapTransformCage,
    setMapFloorSpacingSetting: window.CIFMapTransformCage,
    setMapLayerSpacingFactor: window.CIFMapTransformCage,
    setSelectedFloorName: window.CIFMapTransformCage,
    setSelectedFloorOffset: window.CIFMapTransformCage,
    setSelectedFloorXZScale: window.CIFMapTransformCage,
    settleAgathaOnRoom: window.CIFMap,
    showAllMapSections: window.CIFMapShell,
    spatialPlacementTargetAtClientPoint: window.CIFMapPlacement,
    specialistColor3: window.CIFMap,
    specialistTravelPolyline: window.CIFMap,
    syncCurrentAgentEnclosureToRuntime: window.CIFMap,
    syncFloorAuthoringControls: window.CIFMapTransformCage,
    syncHoloBeamVisibility: window.CIFMapShell,
    syncMapControls: window.CIFMapShell,
    syncMapFloorSpacingControl: window.CIFMapTransformCage,
    syncRoomLabelsToRenderedRooms: window.CIFMap,
    syncSectionFloorsToRenderedRooms: window.CIFMapTransformCage,
    syncSelectedFloorOffsetControl: window.CIFMapTransformCage,
    syncSelectedFloorXZControls: window.CIFMapTransformCage,
    teleportAgathaToMovement: window.CIFMap,
    toggleMapAgentSolidFloor: window.CIFMapShell,
    toggleMapCharacterLabels: window.CIFMapShell,
    toggleMapCheckerboards: window.CIFMapShell,
    toggleMapConnections: window.CIFMapShell,
    toggleMapRoomLabels: window.CIFMapShell,
    unifiedGameColor: window.CIFMap,
    updateAgathaRoomIndicator: window.CIFMap,
    updateAgentCargo: window.CIFMap,
    updateAgentClipVolume: window.CIFMapShell,
    updateAgentPovCamera: window.CIFMapCamera,
    updateCurrentSelectionBounds: window.CIFMapSelection,
    updateDroneCameraFollow: window.CIFMapCamera,
    updateHoloEnvironmentEffects: window.CIFMap,
    updateMapLive: window.CIFMap,
    updateMapSpecialists: window.CIFMap,
    updateSectionFloorPresentation: window.CIFMapShell,
    updateUnifiedAxisWidget: window.CIFMap,
};
for (const [methodName, implementationOwner] of Object.entries(cifMapImplementationOwners)) {
    CIFMapRuntime[methodName] = implementationOwner[methodName].bind(implementationOwner);
}

const applyInlineSvgTheme = CIFMapRuntime.applyInlineSvgTheme.bind(CIFMapRuntime);
const refreshBabylonHtmlTheme = CIFMapRuntime.refreshBabylonHtmlTheme.bind(CIFMapRuntime);
const applyUiTheme = CIFMapRuntime.applyUiTheme.bind(CIFMapRuntime);
const toggleUiTheme = CIFMapRuntime.toggleUiTheme.bind(CIFMapRuntime);
const mapNodeLayer = CIFMapRuntime.mapNodeLayer.bind(CIFMapRuntime);
const mapCategoryConfig = CIFMapRuntime.mapCategoryConfig.bind(CIFMapRuntime);
const renderMapCategories = CIFMapRuntime.renderMapCategories.bind(CIFMapRuntime);
const renderMapContextControls = CIFMapRuntime.renderMapContextControls.bind(CIFMapRuntime);
const fitMapControlsSingleRow = CIFMapRuntime.fitMapControlsSingleRow.bind(CIFMapRuntime);
const rebuildMapSectionControls = CIFMapRuntime.rebuildMapSectionControls.bind(CIFMapRuntime);
const resolveMapAgentRoom = CIFMapRuntime.resolveMapAgentRoom.bind(CIFMapRuntime);
const mapSectionAgentByLayer = CIFMapRuntime.mapSectionAgentByLayer.bind(CIFMapRuntime);
const syncMapControls = CIFMapRuntime.syncMapControls.bind(CIFMapRuntime);
const restoreInterFloorTubePresentation = CIFMapRuntime.restoreInterFloorTubePresentation.bind(CIFMapRuntime);
const clearAgentClipVolume = CIFMapRuntime.clearAgentClipVolume.bind(CIFMapRuntime);
const updateAgentClipVolume = CIFMapRuntime.updateAgentClipVolume.bind(CIFMapRuntime);
const updateSectionFloorPresentation = CIFMapRuntime.updateSectionFloorPresentation.bind(CIFMapRuntime);
const syncHoloBeamVisibility = CIFMapRuntime.syncHoloBeamVisibility.bind(CIFMapRuntime);
const applyMapVisibility = CIFMapRuntime.applyMapVisibility.bind(CIFMapRuntime);
const easeMapMode = CIFMapRuntime.easeMapMode.bind(CIFMapRuntime);
const resetMapCameraInertia = CIFMapRuntime.resetMapCameraInertia.bind(CIFMapRuntime);
const resetMapCameraOrientation = CIFMapRuntime.resetMapCameraOrientation.bind(CIFMapRuntime);
const cameraPresetForVisibleRooms = CIFMapRuntime.cameraPresetForVisibleRooms.bind(CIFMapRuntime);
const agentOwnVisual = CIFMapRuntime.agentOwnVisual.bind(CIFMapRuntime);
const restorePlayerCameraSelf = CIFMapRuntime.restorePlayerCameraSelf.bind(CIFMapRuntime);
const hidePlayerCameraSelf = CIFMapRuntime.hidePlayerCameraSelf.bind(CIFMapRuntime);
const activateOrbitCamera = CIFMapRuntime.activateOrbitCamera.bind(CIFMapRuntime);
const animateOrbitCamera = CIFMapRuntime.animateOrbitCamera.bind(CIFMapRuntime);
const frameSelectedMapSection = CIFMapRuntime.frameSelectedMapSection.bind(CIFMapRuntime);
const resetAllMapView = CIFMapRuntime.resetAllMapView.bind(CIFMapRuntime);
const showAllMapSections = CIFMapRuntime.showAllMapSections.bind(CIFMapRuntime);
const isolateMapLayerOrdinal = CIFMapRuntime.isolateMapLayerOrdinal.bind(CIFMapRuntime);
const toggleMapConnections = CIFMapRuntime.toggleMapConnections.bind(CIFMapRuntime);
const toggleMapAgentSolidFloor = CIFMapRuntime.toggleMapAgentSolidFloor.bind(CIFMapRuntime);
const toggleMapCheckerboards = CIFMapRuntime.toggleMapCheckerboards.bind(CIFMapRuntime);
const toggleMapRoomLabels = CIFMapRuntime.toggleMapRoomLabels.bind(CIFMapRuntime);
const toggleMapCharacterLabels = CIFMapRuntime.toggleMapCharacterLabels.bind(CIFMapRuntime);
const hexAlpha = CIFMapRuntime.hexAlpha.bind(CIFMapRuntime);
const mapLayerOffset = CIFMapRuntime.mapLayerOffset.bind(CIFMapRuntime);
const registerMapLayerNode = CIFMapRuntime.registerMapLayerNode.bind(CIFMapRuntime);
const captureMapLayerCenters = CIFMapRuntime.captureMapLayerCenters.bind(CIFMapRuntime);
const applyMapLayerSpacingFrame = CIFMapRuntime.applyMapLayerSpacingFrame.bind(CIFMapRuntime);
const setMapLayerSpacingFactor = CIFMapRuntime.setMapLayerSpacingFactor.bind(CIFMapRuntime);
const applyMapFloorScaleFrame = CIFMapRuntime.applyMapFloorScaleFrame.bind(CIFMapRuntime);
const setMapFloorScale = CIFMapRuntime.setMapFloorScale.bind(CIFMapRuntime);
const mapAgentRecord = CIFMapRuntime.mapAgentRecord.bind(CIFMapRuntime);
const agentEyePosition = CIFMapRuntime.agentEyePosition.bind(CIFMapRuntime);
const agentAnimatedAnchor = CIFMapRuntime.agentAnimatedAnchor.bind(CIFMapRuntime);
const ensureCurrentAgentEnclosure = CIFMapRuntime.ensureCurrentAgentEnclosure.bind(CIFMapRuntime);
const syncCurrentAgentEnclosureToRuntime = CIFMapRuntime.syncCurrentAgentEnclosureToRuntime.bind(CIFMapRuntime);
const lockAgentEnclosureToFloor = CIFMapRuntime.lockAgentEnclosureToFloor.bind(CIFMapRuntime);
const agentEnclosureBounds = CIFMapRuntime.agentEnclosureBounds.bind(CIFMapRuntime);
const constrainDronePoseToEnclosure = CIFMapRuntime.constrainDronePoseToEnclosure.bind(CIFMapRuntime);
const droneDesiredPose = CIFMapRuntime.droneDesiredPose.bind(CIFMapRuntime);
const bindDronePointerControls = CIFMapRuntime.bindDronePointerControls.bind(CIFMapRuntime);
const ensurePovCamera = CIFMapRuntime.ensurePovCamera.bind(CIFMapRuntime);
const enterAgentPov = CIFMapRuntime.enterAgentPov.bind(CIFMapRuntime);
const chessboardCenterForRoom = CIFMapRuntime.chessboardCenterForRoom.bind(CIFMapRuntime);
const horizonTargetFromRoom = CIFMapRuntime.horizonTargetFromRoom.bind(CIFMapRuntime);
const roomCameraPose = CIFMapRuntime.roomCameraPose.bind(CIFMapRuntime);
const focusCameraOnSpatialRoom = CIFMapRuntime.focusCameraOnSpatialRoom.bind(CIFMapRuntime);
const playerCameraAnchor = CIFMapRuntime.playerCameraAnchor.bind(CIFMapRuntime);
const enterPlayerCameraOverlay = CIFMapRuntime.enterPlayerCameraOverlay.bind(CIFMapRuntime);
const updateDroneCameraFollow = CIFMapRuntime.updateDroneCameraFollow.bind(CIFMapRuntime);
const updateAgentPovCamera = CIFMapRuntime.updateAgentPovCamera.bind(CIFMapRuntime);
const setMapViewMode = CIFMapRuntime.setMapViewMode.bind(CIFMapRuntime);
const gltfExtras = CIFMapRuntime.gltfExtras.bind(CIFMapRuntime);
const metadataOwner = CIFMapRuntime.metadataOwner.bind(CIFMapRuntime);
const platformTopWorld = CIFMapRuntime.platformTopWorld.bind(CIFMapRuntime);
const ensureAgathaRoomIndicator = CIFMapRuntime.ensureAgathaRoomIndicator.bind(CIFMapRuntime);
const updateAgathaRoomIndicator = CIFMapRuntime.updateAgathaRoomIndicator.bind(CIFMapRuntime);
const mapSectionColor = CIFMapRuntime.mapSectionColor.bind(CIFMapRuntime);
const layerWalkPlaneY = CIFMapRuntime.layerWalkPlaneY.bind(CIFMapRuntime);
const setSelectedFloorOffset = CIFMapRuntime.setSelectedFloorOffset.bind(CIFMapRuntime);
const syncSelectedFloorOffsetControl = CIFMapRuntime.syncSelectedFloorOffsetControl.bind(CIFMapRuntime);
const createUnifiedAxisWidget = CIFMapRuntime.createUnifiedAxisWidget.bind(CIFMapRuntime);
const updateUnifiedAxisWidget = CIFMapRuntime.updateUnifiedAxisWidget.bind(CIFMapRuntime);
const createUnifiedGameLabels = CIFMapRuntime.createUnifiedGameLabels.bind(CIFMapRuntime);
const createSectionScenery = CIFMapRuntime.createSectionScenery.bind(CIFMapRuntime);
const createAgentSolidFloors = CIFMapRuntime.createAgentSolidFloors.bind(CIFMapRuntime);
const createRoomLabels = CIFMapRuntime.createRoomLabels.bind(CIFMapRuntime);
const connectionKey = CIFMapRuntime.connectionKey.bind(CIFMapRuntime);
const roomCenterAndTop = CIFMapRuntime.roomCenterAndTop.bind(CIFMapRuntime);
const roomFootprintSupport = CIFMapRuntime.roomFootprintSupport.bind(CIFMapRuntime);
const unifiedGameColor = CIFMapRuntime.unifiedGameColor.bind(CIFMapRuntime);
const sampleConnectionPath = CIFMapRuntime.sampleConnectionPath.bind(CIFMapRuntime);
const agathaIndicatorPose = CIFMapRuntime.agathaIndicatorPose.bind(CIFMapRuntime);
const settleAgathaOnRoom = CIFMapRuntime.settleAgathaOnRoom.bind(CIFMapRuntime);
const animateAgathaBetweenRooms = CIFMapRuntime.animateAgathaBetweenRooms.bind(CIFMapRuntime);
const syncMapFloorSpacingControl = CIFMapRuntime.syncMapFloorSpacingControl.bind(CIFMapRuntime);
const setMapFloorSpacingSetting = CIFMapRuntime.setMapFloorSpacingSetting.bind(CIFMapRuntime);
const previewMapFloorSpacingCheckerboards = CIFMapRuntime.previewMapFloorSpacingCheckerboards.bind(CIFMapRuntime);
const loadExternalScript = CIFMapRuntime.loadExternalScript.bind(CIFMapRuntime);
const disposeMapEnvironment = CIFMapRuntime.disposeMapEnvironment.bind(CIFMapRuntime);
const mapEnvironmentBounds = CIFMapRuntime.mapEnvironmentBounds.bind(CIFMapRuntime);
const mapEnvironmentMaterial = CIFMapRuntime.mapEnvironmentMaterial.bind(CIFMapRuntime);
const hexToColor3 = CIFMapRuntime.hexToColor3.bind(CIFMapRuntime);
const createHoloBeam = CIFMapRuntime.createHoloBeam.bind(CIFMapRuntime);
const setHoloBeamEndpoints = CIFMapRuntime.setHoloBeamEndpoints.bind(CIFMapRuntime);
const environmentFloorCornerTargets = CIFMapRuntime.environmentFloorCornerTargets.bind(CIFMapRuntime);
const environmentPlayerTargets = CIFMapRuntime.environmentPlayerTargets.bind(CIFMapRuntime);
const rebuildHoloBeams = CIFMapRuntime.rebuildHoloBeams.bind(CIFMapRuntime);
const clipHoloBeamToFirstSurface = CIFMapRuntime.clipHoloBeamToFirstSurface.bind(CIFMapRuntime);
const updateHoloEnvironmentEffects = CIFMapRuntime.updateHoloEnvironmentEffects.bind(CIFMapRuntime);
const createMapEnvironment = CIFMapRuntime.createMapEnvironment.bind(CIFMapRuntime);
const ensureBabylon = CIFMapRuntime.ensureBabylon.bind(CIFMapRuntime);
const createUnifiedChessBoard = CIFMapRuntime.createUnifiedChessBoard.bind(CIFMapRuntime);
const reloadGltf = CIFMapRuntime.reloadGltf.bind(CIFMapRuntime);
const fitMapCamera = CIFMapRuntime.fitMapCamera.bind(CIFMapRuntime);
const runNextAgathaMovement = CIFMapRuntime.runNextAgathaMovement.bind(CIFMapRuntime);
const teleportAgathaToMovement = CIFMapRuntime.teleportAgathaToMovement.bind(CIFMapRuntime);
const consumeMovementEvents = CIFMapRuntime.consumeMovementEvents.bind(CIFMapRuntime);
const ensureMapCharacterLabel = CIFMapRuntime.ensureMapCharacterLabel.bind(CIFMapRuntime);
const specialistColor3 = CIFMapRuntime.specialistColor3.bind(CIFMapRuntime);
const disposeMapSpecialist = CIFMapRuntime.disposeMapSpecialist.bind(CIFMapRuntime);
const ensureMapSpecialist = CIFMapRuntime.ensureMapSpecialist.bind(CIFMapRuntime);
const knownVisualRoomRoute = CIFMapRuntime.knownVisualRoomRoute.bind(CIFMapRuntime);
const specialistTravelPolyline = CIFMapRuntime.specialistTravelPolyline.bind(CIFMapRuntime);
const samplePolyline = CIFMapRuntime.samplePolyline.bind(CIFMapRuntime);
const animateSpecialistToRoom = CIFMapRuntime.animateSpecialistToRoom.bind(CIFMapRuntime);
const updateAgentCargo = CIFMapRuntime.updateAgentCargo.bind(CIFMapRuntime);
const updateMapSpecialists = CIFMapRuntime.updateMapSpecialists.bind(CIFMapRuntime);
const updateMapLive = CIFMapRuntime.updateMapLive.bind(CIFMapRuntime);
const setStageMode = CIFMapRuntime.setStageMode.bind(CIFMapRuntime);
