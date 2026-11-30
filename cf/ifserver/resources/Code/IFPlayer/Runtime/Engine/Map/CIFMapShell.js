// =============================================================================
// CINTERFORGE IF FILE PURPOSE
// Map shell ownership: categories, controls, visibility, floor presentation, and section UI coordination.
// =============================================================================
class CIFMapShell {
    static mapNodeLayer(md) {
        /* UnifiedScene owns semantic floor identity. Imported glTF metadata can keep
                   a stale layer after story overrides, which made Floor \u0394Y move the wrong
                   presentation layer. Resolve the active story room first. */ if (md && unifiedSpatialScene && unifiedSpatialScene.rooms) {
            const active = String(activeGameKey() || '');
            const canonical = String(md.canonical_room_id || md.room_id || '').trim();
            const candidates = [active && canonical ? `${active}:${canonical}` : '', canonical].filter(Boolean);
            for (const key of candidates) {
                const room = unifiedSpatialScene.rooms[key];
                if (!room) {
                    continue;
                }
                if (active && room.game && String(room.game) !== active) {
                    continue;
                }
                const floor = Number(room.floorY);
                if (Number.isFinite(floor)) {
                    return floor;
                }
            }
            if (canonical) for (const room of Object.values(unifiedSpatialScene.rooms)) {
                if (!room) {
                    continue;
                }
                if (active && room.game && String(room.game) !== active) {
                    continue;
                }
                const id = String(room.canonical_room_id || room.id || '').trim();
                if (id !== canonical) {
                    continue;
                }
                const floor = Number(room.floorY);
                if (Number.isFinite(floor)) {
                    return floor;
                }
            }
        }
        const n = Number(md && md.layer);
        return Number.isFinite(n) ? n : null;
    }

    static mapCategoryConfig() {
        return Array.isArray(ifplayerSettings.map_categories) ? ifplayerSettings.map_categories : [];
    }

    static renderMapCategories() {
        const host = ifGetElementById('map-category-tabs');
        if (!host) {
            return;
        }
        host.replaceChildren();
        for (const item of mapCategoryConfig()) {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'map-category-tab' + (String(item.key) === activeMapCategory ? ' active' : '');
            b.textContent = String(item.key) === 'floors' ? `${String(item.label || 'Floors')} (${mapLayerLevels.length})` : String(item.label || item.key || '');
            b.addEventListener('click', () => {
                activeMapCategory = String(item.key || '3d');
                    /* 3D is not merely a toolbar category: it is the explicit exit from
                                   Floor isolation. Restore every semantic floor/room/checker while
                                   preserving the user's authored castle section and camera. */ if(activeMapCategory==='3d') {
                    mapViewMode='chess';
                        mapLayerFilter=null;
                        mapCheckerboardsVisible=true;
                        if (window.CIFMapTerrain&&CIFMapTerrain.RestoreAuthoredSectionFor3D) {
                            CIFMapTerrain.RestoreAuthoredSectionFor3D();
                        }
                        applyMapVisibility();
                        CIFMapRuntime.syncFloorAuthoringControls();
                        CIFMapRuntime.syncSelectedFloorOffsetControl();
                        CIFMapRuntime.syncSelectedFloorXZControls();
                }
                renderMapCategories();
                 renderMapContextControls();
            });
            host.appendChild(b);
        }
    }

    static renderMapContextControls() {
        const host = ifGetElementById('map-context-tabs'), terrainHost=ifGetElementById('map-terrain-tabs'), bank = ifGetElementById('map-control-bank');
        if (!host || !terrainHost || !bank) {
            return;
        }
        while (host.firstChild) bank.appendChild(host.firstChild);
        while (terrainHost.firstChild) bank.appendChild(terrainHost.firstChild);
        const configured = (ifplayerSettings.map_context_controls || {
        })[activeMapCategory] || [];
        /* Build has three deliberate toolbar rows: category, context, authoring.
                   Floors uses the lower row for floor-specific authoring and never shows the
                   Terrain transform overlay.  3D keeps general view controls on row two and
                   puts Terrain section + transform controls on row three. */ let primary=configured.slice(), secondary=[];
        if(activeMapCategory==='floors') {
            primary=configured.filter(id=>['map-section-buttons','map-floor-authoring-control'].includes(id));
            secondary=configured.filter(id=>['map-floor-offset-control','map-floor-scale-x-control','map-floor-scale-z-control'].includes(id));
        }else if(activeMapCategory==='3d') {
            primary=configured.filter(id=>id==='map-floor-spacing-control');
            secondary=configured.filter(id=>id!=='map-floor-spacing-control');
        }
        for (const id of primary) {
            const el=ifGetElementById(String(id));
            if (el) {
                host.appendChild(el);
            }
        }
        for (const id of secondary) {
            const el=ifGetElementById(String(id));
            if (el) {
                terrainHost.appendChild(el);
            }
        }
        host.dataset.category = activeMapCategory;
        terrainHost.dataset.category=activeMapCategory;
        terrainHost.hidden=!secondary.length;
        const cage=window.CIFMapTerrainTransformCage;
        if(cage?.panel) {
            if(activeMapCategory==='3d'&&cage.target) {
                /* The coordinate editor is the primary Terrain transform UI.  It existed
                 * before the toolbar regression and must remain visible independently of
                 * the optional direct-manipulation cage (T). */
                terrainHost.appendChild(cage.panel);
                cage.panel.hidden=false;
                cage.SyncPanel?.();
            } else cage.panel.hidden=true;
        }
        if (activeMapCategory==='floors'&&cage?.enabled) {
            cage.SetEnabled(false);
        }
        const transformButton=ifGetElementById('map-terrain-transform');
        if(transformButton){
            transformButton.disabled=!(window.CIFMapTerrain?.selected||window.CIFMapTerrain?.instances?.length);
            transformButton.classList.toggle('active',!!cage?.enabled);
            transformButton.onclick=()=>{
                const enabled=window.CIFMapTerrain?.ToggleTransformCage?.();
                transformButton.classList.toggle('active',!!enabled);
                if(cage?.panel){terrainHost.appendChild(cage.panel);
                cage.panel.hidden=false;
                cage.SyncPanel?.();
                }
            };
        }
        const blocksButton=ifGetElementById('map-build-blocks');
        if (blocksButton) {
            blocksButton.onclick=()=>window.CIPlayerInventory?.ToggleBlockPicker?.();
        }
        const inventoryButton=ifGetElementById('map-build-inventory');
        if (inventoryButton) {
            inventoryButton.onclick=()=>window.CIPlayerInventory?.ToggleBuildInventory?.();
        }
        syncMapControls();
        // Terrain controls are moved between the hidden control bank and the
        // active context row. Re-sync after the move so HTML's initial `hidden`
        // attributes cannot strand the cross-section controls offscreen.
        if (window.CIFMapTerrain?.SyncControls) {
            CIFMapTerrain.SyncControls();
        }
    }

    static fitMapControlsSingleRow() {
        if (!mapControls) {
            return;
        }
        mapControls.classList.remove('two-row');
    }

    static rebuildMapSectionControls() {
        if (!mapSectionButtonHost) {
            return;
        }
        mapSectionButtonHost.replaceChildren();
        mapSectionButtons = [];
        mapLayerLevels.forEach((layer, index) => {
            const ordinal = index + 1, btn = document.createElement('button');
                btn.className = 'map-control map-section-control';
                btn.type = 'button';
                btn.dataset.mapSection = String(ordinal);
                btn.textContent = CIFMapRuntime.floorDisplayName(layer,ordinal);
                btn.title = `Top-down floor ${ordinal} (level ${layer})`;
                btn.addEventListener('click', () => {
                if (stageMode !== 'map') {
                    return;
                }
                 isolateMapLayerOrdinal(ordinal);
            });
             mapSectionButtonHost.appendChild(btn);
             mapSectionButtons.push(btn);
        });
        syncMapControls();
        if (activeMapCategory === 'floors') {
            renderMapContextControls();
        }
        requestAnimationFrame(fitMapControlsSingleRow);
    }

    static resolveMapAgentRoom(agent, st) {
        if (!agent) {
            return null;
        }
        const roomId = String(agent.room_id || ''), roomName = String(agent.room_name || '').trim().toLowerCase();
        const uniqueId = ifplayerFrobozzMode() && roomId ? `${activeGameStory()}:${roomId}` : roomId;
        const uniqueName = ifplayerFrobozzMode() && roomName ? `${activeGameKey()}:${roomName}` : roomName;
        /* Frobozz room identity must never fall back to display names. Hosted
         * Z-machines have stable object IDs, while names can repeat within one story
         * and across stories. */
        const exact = ifplayerFrobozzMode()
            ? (babylonRoomNodes.get(uniqueId) || babylonRoomNodes.get(`${activeGameKey()}:${roomId}`) || null)
            : (babylonRoomNodes.get(roomId) || babylonRoomNames.get(roomName) || null);
        if (exact) {
            return exact;
        }
        /* Never make an unresolved human Player inherit Agatha's solver room.
                   That fallback made a zero-command Player appear to move whenever Agatha
                   moved.  Only callers asking for the implicit solver actor may fall back
                   to the top-level live-state room. */ const explicitName = String(agent.name || '').trim().toLowerCase();
        if (explicitName === 'player' || explicitName === 'agatha' || roomId || roomName) {
            return null;
        }
        const fallbackId = String((st && st.current_room) || ''), fallbackName = String((st && st.current_location) || '').trim().toLowerCase();
        return babylonRoomNodes.get(fallbackId) || babylonRoomNames.get(fallbackName) || null;
    }

    static mapSectionAgentByLayer(st) {
        const out = new Map(), player = (st && st.player_session) || {
        }, locations=player.agent_locations|| {
        }, playerLoc=locations.Player|| {
        }, agathaLoc=locations.Agatha|| {
        }, team = [{
            name: 'Player', color: '#00a7ff', room_id: playerLoc.room_id||player.current_room, room_name: playerLoc.room_name||player.current_location
        },{
            name: 'Agatha', color: '#1677ff', room_id: agathaLoc.room_id||'', room_name: agathaLoc.room_name||''
        }, ...((st && st.specialists) || []) ];
        for (const agent of team) {
            const room = resolveMapAgentRoom(agent, st);
            if (!room) {
                continue;
            }
            const layer = mapNodeLayer(gltfExtras(room));
            if (layer === null || out.has(layer)) {
                continue;
            }
            out.set(layer,{
                name: String(agent.name || 'Worker'), color: String(agent.color || '#64748b')
            });
        }
        return out;
    }

    static syncMapControls() {
        syncMapFloorSpacingControl();
        const agathaRoom = lastLiveState ? resolveMapAgentRoom({
            name: 'Agatha', room_id: lastLiveState.current_room, room_name: lastLiveState.current_location
        }, lastLiveState) : null, agathaLayer = agathaRoom ? mapNodeLayer(gltfExtras(agathaRoom)) : null, agents = mapSectionAgentByLayer(lastLiveState || {
        });
        for (const btn of mapSectionButtons) {
            const ordinal = Number(btn.dataset.mapSection || 0), layer = mapLayerLevels[ordinal - 1], agent = agents.get(layer);
            btn.classList.toggle('active', mapViewMode === 'floor' && layer !== undefined && mapLayerFilter === layer);
            btn.classList.toggle('player-section', layer !== undefined && agathaLayer !== null && layer === agathaLayer);
            btn.classList.toggle('agent-section', !!agent);
            if (agent) {
                btn.style.setProperty('--section-agent-color', agent.color);
                btn.style.setProperty('--section-agent-bg', hexAlpha(agent.color, darkUi ? 0.24 : 0.14));
                btn.dataset.agentName = agent.name;
            } else {
                btn.style.removeProperty('--section-agent-color');
                btn.style.removeProperty('--section-agent-bg');
                delete btn.dataset.agentName;
            }
            btn.title = (agent ? `${agent.name} is here \u00b7 ` : '') + `Top-down floor ${ordinal} (level ${layer})`;
            btn.disabled = layer === undefined;
        }
        const modeButtons ={
            chess: mapModeChessButton, diagram: mapModeDiagramButton, Player: mapModePlayerButton, Agatha: mapModeAgathaButton, Perot: mapModePerotButton, Holmes: mapModeHolmesButton, Watson: mapModeWatsonButton
        };
        for (const [key, btn] of Object.entries(modeButtons)) {
            if (!btn) {
                continue;
            }
            const active = key === 'chess' ? mapViewMode === 'chess' && !mapAgentViewName : key === 'diagram' ? mapViewMode === 'diagram' : mapViewMode === 'chess' && mapAgentViewName === key;
            btn.classList.toggle('active', active);
        }
        if (mapConnectionsButton) {
            mapConnectionsButton.classList.toggle('active', mapConnectionsVisible);
            mapConnectionsButton.classList.toggle('connection-off', !mapConnectionsVisible);
            mapConnectionsButton.textContent = `Connections ${mapConnectionsVisible ? 'On' : 'Off'}`;
        }
        if (mapRoomLabelsButton) {
            mapRoomLabelsButton.classList.toggle('active', mapRoomLabelsVisible);
            mapRoomLabelsButton.textContent = `Room Labels ${mapRoomLabelsVisible ? 'On' : 'Off'}`;
        }
        if (mapCharacterLabelsButton) {
            mapCharacterLabelsButton.classList.toggle('active', mapCharacterLabelsVisible);
            mapCharacterLabelsButton.textContent = `Character Labels ${mapCharacterLabelsVisible ? 'On' : 'Off'}`;
        }
        if (mapAgentFloorButton) {
            const castleVisible = !!(window.CIFMapTerrain && CIFMapTerrain.root && CIFMapTerrain.visible);
            mapAgentFloorButton.classList.toggle('active', castleVisible);
            mapAgentFloorButton.textContent = `Castle ${castleVisible ? 'On' : 'Off'}`;
        }
        if (mapCheckerboardsButton) {
            mapCheckerboardsButton.classList.toggle('active', mapCheckerboardsVisible);
            mapCheckerboardsButton.textContent = `Checkerboard ${mapCheckerboardsVisible ? 'On' : 'Off'}`;
        }
    }

    static restoreInterFloorTubePresentation(node, md) {
        if (!node || !md || !md.tube_full_position || !md.tube_full_scaling) {
            return;
        }
        const p = md.tube_full_position, s = md.tube_full_scaling;
        node.position && node.position.set(Number(p[0]), Number(p[1]), Number(p[2]));
        node.scaling && node.scaling.set(Number(s[0]), Number(s[1]), Number(s[2]));
    }

    static clearAgentClipVolume() {
        mapAgentClipBounds = null;
        if (!babylonScene) {
            return;
        }
        babylonScene.clipPlane = null;
        babylonScene.clipPlane2 = null;
    }

    static SetAuthoringClipPresentationEnabled(enabled) {
        if (!babylonScene) {
            return;
        }

        if (enabled !== true) {
            // Scene clip planes belong exclusively to Map authoring presentation.
            // They affect every material in the shared Babylon scene, including
            // persistent TestOnly content such as Testing Grounds.  Test therefore
            // must remove them before its presentation hierarchy is revealed.
            mapAgentClipBounds = null;
            babylonScene.clipPlane = null;
            babylonScene.clipPlane2 = null;
            console.info('[live-world] Map cross-section scene clipping disabled for Test');
            return;
        }

        // Re-entering Map restores the clip volume from the existing authored Map
        // state.  No Test geometry or visibility state participates in this decision.
        this.updateAgentClipVolume();
    }

    static updateAgentClipVolume() {
        if (!babylonScene || !window.BABYLON || mapViewMode !== 'agent' || !mapAgentSolidFloorVisible || !mapAgentViewName || !lastLiveState) {
            clearAgentClipVolume();
            return null;
        }
        /* Runtime authority: first align the complete enclosure to the followed room's FINAL world-space walk surface, then derive clip planes from the moved geometry. */ syncCurrentAgentEnclosureToRuntime();
        const bounds = agentEnclosureBounds(mapAgentViewName, lastLiveState);
        if (!bounds) {
            clearAgentClipVolume();
            return null;
        }
        /* Leave a tiny skin outside each physical surface so the floor top and ceiling underside themselves remain rasterized while all geometry from neighboring levels is rejected. */ const skin = .02, lo = Number(bounds.floorBottom) - skin, hi = Number(bounds.ceilingTop) + skin;
        if (!Number.isFinite(lo) || !Number.isFinite(hi) || hi <= lo) {
            clearAgentClipVolume();
            return null;
        }
        babylonScene.clipPlane = new BABYLON.Plane(0, -1, 0, lo);
        babylonScene.clipPlane2 = new BABYLON.Plane(0, 1, 0, -hi);
        mapAgentClipBounds ={
            layer: bounds.layer, lo, hi
        };
        return mapAgentClipBounds;
    }

    static updateSectionFloorPresentation() {
        if (!babylonScene) {
            return;
        }
        const isolated = mapViewMode === 'floor' && mapLayerFilter !== null;
        for (const rec of babylonLayerNodes) {
            const md = rec && rec.md || {
            };
            if (String(md.type || '') !== 'section_floor' || !rec.node || !rec.node.material) {
                continue;
            }
            const mat = rec.node.material, layer = mapNodeLayer(md), selected = isolated && layer === mapLayerFilter;
            /* Normal 3D Chess uses the translucent checker texture.  An isolated floor
                           uses a SECOND checker texture whose alternating squares are encoded in RGB,
                           not alpha.  That lets the whole board sit at 90% material opacity while the
                           checker pattern remains visible instead of collapsing to a flat solid color. */ const normalTex = md.section_floor_texture || mat.diffuseTexture || null;
            if (normalTex && !md.section_floor_texture) {
                md.section_floor_texture = normalTex;
            }
            const selectedTex = md.section_floor_selected_texture || normalTex;
            mat.diffuseTexture = selected ? selectedTex : normalTex;
            mat.opacityTexture = selected ? null : normalTex;
            mat.useAlphaFromDiffuseTexture = !selected;
            mat.alpha = selected ? .90 : 1;
            /* Isolated-floor mode should read like a matte illuminated game board, not a
                           glossy/emissive panel.  Keep the RGB checker texture and 90% opacity, but
                           suppress specular highlights and reduce both diffuse and emissive energy so
                           room markers, labels, and routes remain readable against the board.

                           IMPORTANT: every render-state override made here must be explicitly undone
                           when selected becomes false.  Babylon materials are mutable objects shared
                           across mode switches;
                               changing only the texture is not a reset. */ mat.diffuseColor = selected ? new BABYLON.Color3(.72, .72, .72) : BABYLON.Color3.White();
            mat.emissiveColor = BABYLON.Color3.FromHexString(mapSectionColor(layer)).scale(selected ? .008 : .04);
            mat.specularColor = BABYLON.Color3.Black();
            mat.specularPower = 1;
            if (selected) {
                mat.transparencyMode = BABYLON.Material.MATERIAL_ALPHABLEND;
                mat.needDepthPrePass = true;
            } else {
                /* Restore the exact normal 3D Chess checker render contract from
                                   createSectionScenery(): texture-alpha transparency, no forced material
                                   transparency mode, and no level-mode depth prepass. */ mat.transparencyMode = BABYLON.Material.MATERIAL_ALPHABLEND;
                mat.needDepthPrePass = false;
                mat.disableDepthWrite = true;
            }
            mat.markDirty && mat.markDirty(BABYLON.Material.TextureDirtyFlag | BABYLON.Material.MiscDirtyFlag);
        }
    }

    static applySelectedFloorEmphasis() {
        if (!babylonScene) {
            return;
        }
        const parts = String(typeof selectedSpatialFloorKey !== 'undefined' ? selectedSpatialFloorKey : '').split(':');
        const selectedLayer = parts.length > 1 ? Number(parts.slice(1).join(':')) : NaN;
        /* Browser-floor selection is deliberately different from toolbar isolation.
                   In normal 3D all floors remain enabled;
                    the selected floor stays solid and
                   the other semantic floors become translucent.  `visibility` is used rather
                   than rewriting materials so clearing the selection restores the exact
                   authored/material presentation with no accumulated alpha state. */ const emphasize = mapViewMode === 'chess' && mapLayerFilter === null && Number.isFinite(selectedLayer);
        const touched = new Set();
        for (const rec of babylonLayerNodes) {
            const node = rec && rec.node, md = rec && rec.md || {
            };
            if (!node || touched.has(node)) {
                continue;
            }
            const layer = mapNodeLayer(md);
            if (layer === null || !Number.isFinite(Number(layer))) {
                continue;
            }
            const type = String(md.type || '');
            if (type === 'connection' || type === 'room_label') {
                continue;
            }
            node.visibility = emphasize ? (Number(layer) === selectedLayer ? 1 : .18) : 1;
            touched.add(node);
        }
        for (const room of babylonRoomNodes.values()) {
            if (!room || touched.has(room)) {
                continue;
            }
            const layer = mapNodeLayer(gltfExtras(room));
            if (layer === null || !Number.isFinite(Number(layer))) {
                continue;
            }
            room.visibility = emphasize ? (Number(layer) === selectedLayer ? 1 : .18) : 1;
            touched.add(room);
        }
    }

    static syncHoloBeamVisibility() {
        if (!babylonHoloBeams.length) {
            return;
        }
        const isolated = mapViewMode === 'floor' && mapLayerFilter !== null;
        for (const rec of babylonHoloBeams) {
            const active = !isolated || (rec.target && rec.target.kind === 'fixed' && Number(rec.target.layer) === Number(mapLayerFilter));
            rec.active = !!active;
            rec.beam && rec.beam.setEnabled && rec.beam.setEnabled(!!active);
            rec.sweep && rec.sweep.setEnabled && rec.sweep.setEnabled(!!active);
        }
    }

    static applyMapVisibility() {
        if (!babylonScene) {
            syncMapControls();
            return;
        }
        /* Enclosed drone mode has a strict current-level visibility contract in addition to the shader clip volume.  The clip planes trim legitimate geometry at the enclosure boundaries; the level mask prevents rooms/walls/routes from neighboring floors that geometrically overlap this slice from participating at all. */ const clip = updateAgentClipVolume(), droneLayer = clip ? clip.layer : null;
        for (const rec of babylonLayerNodes) {
            const md = rec.md || {
            }, layer = mapNodeLayer(md);
            let visible = mapLayerFilter === null || layer === mapLayerFilter;
            if (md.type === 'connection') {
                restoreInterFloorTubePresentation(rec.node, md);
                const fl = Number(md.from_layer), tl = Number(md.to_layer), inter = Number.isFinite(fl) && Number.isFinite(tl) && fl !== tl;
                if (droneLayer !== null) {
                    /* Same-floor planks/arcs must belong entirely to our floor.  A vertical blue tube is allowed only when this floor is one of its endpoints; the shader clip volume then keeps only the segment inside this enclosure. */ visible = mapConnectionsVisible && (inter ? (fl === droneLayer || tl === droneLayer) : (fl === droneLayer && tl === droneLayer));
                } else visible = mapConnectionsVisible && (mapLayerFilter === null || (fl === mapLayerFilter && tl === mapLayerFilter));
            } else if (droneLayer !== null && md.type !== 'player') {
                /* Imported rooms, objects, fixtures, labels and enclosure surfaces are current-floor-only. */ if (layer !== null) visible = layer === droneLayer;
            }
            if (md.type === 'section_floor') {
                visible = visible && mapCheckerboardsVisible && mapFloorScale > .001 && !(mapViewMode === 'agent' && mapAgentSolidFloorVisible);
            }
            if (md.type === 'room_label') {
                visible = visible && mapRoomLabelsVisible;
            }
            if (md.type === 'agent_floor' || md.type === 'agent_wall' || md.type === 'agent_ceiling') {
                visible = visible && mapViewMode === 'agent' && mapAgentSolidFloorVisible && (droneLayer === null || layer === droneLayer);
            }
            rec.node.setEnabled && rec.node.setEnabled(!!visible);
        }
        const playerRoom = lastLiveState ? resolveMapAgentRoom({
            room_id: lastLiveState.current_room, room_name: lastLiveState.current_location
        }, lastLiveState) : null;
        const playerLayer = playerRoom ? mapNodeLayer(gltfExtras(playerRoom)) : null;
        /* Drone mode is third-person: always keep the followed vehicle/cylinder visible, but hide only its own floating name label so the label cannot obscure the vehicle from the elevated camera. */ const playerVisible = droneLayer !== null ? playerLayer === droneLayer : (mapLayerFilter === null || playerLayer === mapLayerFilter), agathaSelected = mapViewMode === 'agent' && mapAgentViewName === 'Agatha';
        babylonPlayer && babylonPlayer.setEnabled && babylonPlayer.setEnabled(playerVisible);
        babylonAgathaLabel && babylonAgathaLabel.setEnabled && babylonAgathaLabel.setEnabled(playerVisible);
        for (const [name, rec] of babylonSpecialists.entries()) {
            const visible = droneLayer !== null ? rec.roomLayer === droneLayer : (mapLayerFilter === null || rec.roomLayer === null || rec.roomLayer === mapLayerFilter);
            rec.mesh && rec.mesh.setEnabled && rec.mesh.setEnabled(visible);
            rec.label && rec.label.setEnabled && rec.label.setEnabled(visible);
        }
        for (const label of babylonCharacterLabels.values()) {
            const md = label && label.metadata || {
            }, obj = babylonObjectNodes.find(n => String(gltfExtras(n).object_id || gltfExtras(n).object_name || n.uniqueId) === String(md.object_id || '')), omd = obj ? gltfExtras(obj) :{
            }, layer = mapNodeLayer(omd);
            let visible = mapCharacterLabelsVisible;
            if (droneLayer !== null && layer !== null) {
                visible = visible && layer === droneLayer;
            }
            else if (mapLayerFilter !== null && layer !== null) visible = visible && layer === mapLayerFilter;
            if (obj && obj.isEnabled && !obj.isEnabled()) {
                visible = false;
            }
            label.setEnabled && label.setEnabled(!!visible);
        }
        updateSectionFloorPresentation();
        syncHoloBeamVisibility();
        CIFMapRuntime.applySelectedFloorEmphasis();
        updateUnifiedAxisWidget();
        if (ifplayerFrobozzMode()) {
            applyRoomBrowserVisibility();
        }
        syncMapControls();
    }

    static resetAllMapView({
        showConnections = false
    }
    ={
    }) {
        setMapViewMode('chess',{
            showConnections
        });
        setLiveIndicator('Map: 3D Chess \u00b7 view reset');
    }

    static showAllMapSections({
        resetView = false, showConnections = false
    }
    ={
    }) {
        setMapViewMode('chess',{
            showConnections
        });
        if (resetView) {
            setLiveIndicator('Map: 3D Chess \u00b7 view reset');
        }
    }

    static isolateMapLayerOrdinal(ordinal) {
        activeMapCategory = 'floors';
        renderMapCategories();
        renderMapContextControls();
        if (ordinal === 0) {
            setMapViewMode('chess');
            return;
        }
        const layer = mapLayerLevels[ordinal - 1];
        if (layer === undefined) {
            setLiveIndicator(`Map: floor ${ordinal} unavailable`);
            syncMapControls();
            return;
        }
        mapViewMode = 'floor';
        mapAgentViewName = '';
        mapLayerFilter = layer;
        mapCheckerboardsVisible = true;
        CIFMapRuntime.syncFloorAuthoringControls();
        CIFMapRuntime.syncSelectedFloorOffsetControl();
        CIFMapRuntime.syncSelectedFloorXZControls();
        /* Floor selection changes VISIBILITY/EDITING CONTEXT ONLY.  It must never
                   move the camera or mutate the authored cross-section/cut plane.  Camera
                   framing and shell sectioning are explicit user operations, independent of
                   selecting a floor button/folder. */ setMapLayerSpacingFactor(mapLayerSpacingSetting,{
            animate: false, refit: false
        });
        setMapFloorScale(1,{
            animate: false
        });
        applyMapVisibility();
        /* Toolbar floor buttons change floor visibility/editing context only.
                   Preserve the user's current orbit target, radius and angles exactly;
                   selecting any floor must never navigate or reframe the camera. */ setLiveIndicator(`Map: floor ${ordinal} (level ${layer})`);
    }

    static toggleMapConnections() {
        mapConnectionsVisible = !mapConnectionsVisible;
        applyMapVisibility();
        setLiveIndicator(`Map connections: ${mapConnectionsVisible ? 'shown' : 'hidden'}`);
    }

    static toggleMapAgentSolidFloor() {
        if (!window.CIFMapTerrain || !CIFMapTerrain.root) {
            return;
        }
        const visible = CIFMapTerrain.ToggleVisible();
        syncMapControls();
        setLiveIndicator(`Castle: ${visible ? 'shown' : 'hidden'}`);
    }
    /** Toggle the map checkerboard complication without changing room geometry. */

    static toggleMapCheckerboards() {
        mapCheckerboardsVisible = !mapCheckerboardsVisible;
        applyMapVisibility();
        setLiveIndicator(`Checkerboard: ${mapCheckerboardsVisible ? 'shown' : 'hidden'}`);
    }

    static toggleMapRoomLabels() {
        mapRoomLabelsVisible = !mapRoomLabelsVisible;
        applyMapVisibility();
        setLiveIndicator(`Room labels: ${mapRoomLabelsVisible ? 'shown' : 'hidden'}`);
    }

    static toggleMapCharacterLabels() {
        mapCharacterLabelsVisible = !mapCharacterLabelsVisible;
        applyMapVisibility();
        setLiveIndicator(`Character labels: ${mapCharacterLabelsVisible ? 'shown' : 'hidden'}`);
    }

    static hexAlpha(hex, alpha) {
        let h = String(hex || '#64748b').trim().replace(/^#/, '');
        if (h.length === 3) {
            h = h.split('').map(c => c + c).join('');
        }
        const n = /^[0-9a-fA-F]{6}$/.test(h) ? parseInt(h, 16) : 0x64748b;
        return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${Number(alpha).toFixed(3)})`;
    }

}

window.CIFMapShell=CIFMapShell;
console.info('[CIF Map] CIFMapShell loaded');
