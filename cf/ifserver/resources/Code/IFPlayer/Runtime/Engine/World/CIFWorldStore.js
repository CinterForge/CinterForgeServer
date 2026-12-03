/*
 * CINTERFORGE MODULE PURPOSE
 * WorldData loading/saving, dirty-state persistence, hosted-game state, and unified spatial-scene loading.
 *
 * Extracted from CIFWorldStore without changing method bodies. This split is
 * ownership-only: spatial mechanics, world persistence/data, and room-browser
 * presentation now have separate class owners.
 */

class CIFWorldStore {


    /**
     * ifplayerFrobozzMode()
     *
     * Implements ifplayer frobozz mode for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static ifplayerFrobozzMode() {
        if (window.CINTERFORGE_IF_MODE === 'single') {
            return false;
        }
        if (window.CINTERFORGE_IF_MODE === 'frobozz' || window.CINTERFORGE_IF_MODE === 'all') {
            return true;
        }
        const ports=window.CINTERFORGE_IF_CONTROL_PORTS;
        return !!(ports && typeof ports==='object' && Object.keys(ports).length>1);
    }

    /**
     * activeGameKey()
     *
     * Implements active game key for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static activeGameKey() {
        // Selected Story is presentation/editor identity.  ACTIVE_GAME remains a
        // compatibility mirror for older UI helpers; CINTER_GAME is runtime/Lead
        // identity and must never choose which Story Map/Test is presenting.
        const selected = String(window.CINTERFORGE_IF_SELECTED_STORY || window.CINTERFORGE_IF_ACTIVE_GAME || CIFRuntime.gameOrder()[0] || '').trim();
        if (selected && !window.CINTERFORGE_IF_SELECTED_STORY) {
            window.CINTERFORGE_IF_SELECTED_STORY = selected;
        }
        return selected;
        }

    /**
     * activeGameStory()
     *
     * Implements active game story for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @param {*} game Input used by this operation; see method logic for accepted shape/semantics.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static activeGameStory(game=activeGameKey()) {
        const key=String(game||'').trim();
        const spatialMeta=unifiedSpatialScene&&unifiedSpatialScene.games&&unifiedSpatialScene.games[key];
        const spatialTitle=String(spatialMeta&&spatialMeta.title||'').trim();
        if (spatialTitle) {
            return spatialTitle;
        }
        const liveTitle=String(lastLiveState&&lastLiveState.player_session&&lastLiveState.player_session.story_title||'').trim();
        if (key===activeGameKey()&&liveTitle) {
            return liveTitle;
        }
        return key || 'Story';
    }

    /** Return the stories the current presentation is actually hosting. */
    static storyEntries() {
        if (!ifplayerFrobozzMode()) {
            return [[activeGameKey(), activeGameStory()]];
        }
        return CIFRuntime.gameOrder().map(key=>[String(key), activeGameStory(key)]);
    }

    static refreshSaveWorldButton() { if(saveWorldButton){saveWorldButton.disabled=false;
        saveWorldButton.title='';
        saveWorldButton.textContent=uiString('save_world_button','Save')+((spatialDirty||worldDataDirty)?' *':'');
        } }
    static markSpatialDirty() {
        return window.CIFWorldSpatial.MarkDirty();
    }

    /** Serialize spatial saves so rapid edits cannot write stale snapshots out of order. */
    static queueSpatialSave(promoteRepo=false) {
        return window.CIFWorldSpatial.Save(promoteRepo);
    }

    /** Persist the current Frobozz spatial state through the canonical Save endpoint. */
    static queueSpatialRepoSave() {
        return window.CIFWorldSpatial.SaveRepositoryMap();
    }

    static markWorldDataDirty() { worldDataDirty=true;
     refreshSaveWorldButton();
     }
    static async loadWorldDataForGame(game, force=false) {
        game=String(game||activeGameKey());
        const authoringBase=String(window.CINTERFORGE_IF_AUTHORING_BASE||'').trim();

        // In desktop authoring, worldDataByGame is populated near the beginning of
        // CIFWorld.LoadAuthoring(), before topology/spatial reconciliation has
        // finished and before CIFWorld.Current(game) is committed.  Treating that
        // partial dataset as a completed load lets concurrent Frobozz preparation
        // run ahead of the canonical World loader (most visibly on the last hosted
        // Story) and report that the authored World is missing while it is still
        // being assembled.  The canonical CIFWorld is the readiness boundary.
        if (worldDataByGame[game]&&!force) {
            const usesCanonicalAuthoringWorld =
                Boolean(authoringBase) ||
                window.CINTERFORGE_IF_RESOURCE_ONLY !== true;
            if (!usesCanonicalAuthoringWorld || window.CIFWorld?.Current?.(game)?.rooms) {
                return worldDataByGame[game];
            }
        }
        if (window.CINTERFORGE_IF_RESOURCE_ONLY && !authoringBase) {
            // A genuinely resource-only Player has no authoring command plane, so
            // its packaged WorldData snapshot is the only available authority.
            const base=runtimeBaseForGame(game);
            if (!base) return null;
            const response=await fetch(`${base}/world_data.json?t=${Date.now()}`,{cache:'no-store'});
            const payload=await response.json().catch(()=>({}));
            if (!response.ok||payload.ok===false) throw new Error(payload.error||`HTTP ${response.status}`);
            worldDataByGame[game]=payload.world_data||{};
            return worldDataByGame[game];
        }
        // Desktop authoring also runs from resource-only Story presentation files,
        // but AUTHORING_BASE means the mutable Story WorldData is authoritative.
        // Loading the packaged snapshot here made category popup edits appear to
        // save and then snap back on the next refresh.
        if (!window.CIFWorld?.LoadAuthoring) {
            throw new Error('Canonical CIFWorld authoring boundary unavailable');
        }
        const world=await window.CIFWorld.LoadAuthoring(game,force);
        worldDataByGame[game]=world.worldData;
        return world.worldData;
    }

    static worldDataset(game,kind){return ((worldDataByGame[String(game||activeGameKey())]||{})[kind]||null);
    }

    static async physicsSettings(game='', force=false) {
        game=String(game||activeGameKey());
        // The launcher catalog is intentionally presentation-only. It has no
        // Project WorldData and must not probe Project authoring endpoints.
        if (game === 'catalog' || window.CINTERFORGE_IF_CATALOG_ACTIVE === true) {
            return {};
        }
        if (window.CINTERFORGE_IF_STANDALONE_GAME === true) {
            const data = await this.loadWorldDataForGame(game, force);
            return {...(data?.physics?.settings || {})};
        }
        if (!window.CIFRuntime?.authoringFetch) {
            throw new Error('Physics WorldData authoring bridge unavailable');
        }
        const response=await CIFRuntime.authoringFetch(`/host/physics-settings?game=${encodeURIComponent(game)}&t=${Date.now()}`,{cache:'no-store'});
        const payload=await response.json().catch(()=>({}));
        if (!response.ok||payload.ok===false) {
            throw new Error(payload.error||`HTTP ${response.status}`);
        }
        const settings={...(payload.settings||{})};
        const data=worldDataByGame[game]||{};
            data.physics={...(data.physics||{}),settings:{...settings}};
            worldDataByGame[game]=data;
        console.info('[ifplayer-physics] loaded authored settings',{game,force,settings});
        return settings;
    }

    static async savePhysicsSettings(values,game='') {
        game=String(game||activeGameKey());
        if (!window.CIFRuntime?.authoringFetch) {
            throw new Error('Physics WorldData authoring bridge unavailable');
        }
        const response=await CIFRuntime.authoringFetch('/host/physics-settings',{
            method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({game,settings:{...(values||{})}})
        });
        const payload=await response.json().catch(()=>({}));
        if (!response.ok||payload.ok===false) {
            throw new Error(payload.error||`HTTP ${response.status}`);
        }
        const persisted={...(payload.settings||{})};
        const data=worldDataByGame[game]||{};
            data.physics={...(data.physics||{}),settings:{...persisted}};
            worldDataByGame[game]=data;
        console.info('[ifplayer-physics] save verified',{game,persisted,written:payload.written||''});
        worldDataDirty=true;
         refreshSaveWorldButton();
        return persisted;
    }

    /**
     * worldRecord()
     *
     * Implements world record for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @param {*} game Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} kind Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} id Input used by this operation; see method logic for accepted shape/semantics.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static worldRecord(game,kind,id){const ds=worldDataset(game,kind);
        return ds&&ds.records&&ds.records[String(id||'')];
        }

    static async updateAssetAssignment(game, kind, nodeId, asset, remove = false) {
        const gameKey = String(game || '').trim();
        const datasetKind = String(kind || '').trim().toLowerCase();
        const recordId = String(nodeId || '').trim();
        const assetUCI = String(asset?.uci || '').trim();
        const assetKind = String(asset?.kind || 'asset').trim().toLowerCase() || 'asset';

        if (!gameKey || !recordId || !assetUCI) {
            throw new Error('game, node id, and asset UCI are required for assignment');
        }
        if (!['objects', 'rooms', 'characters'].includes(datasetKind)) {
            throw new Error(`Unsupported assignment dataset: ${datasetKind}`);
        }

        await CIFWorldStore.loadWorldDataForGame(gameKey);
        const record = CIFWorldStore.worldRecord(gameKey, datasetKind, recordId);
        if (!record) {
            throw new Error(`Unknown ${datasetKind.slice(0, -1)} ${recordId} for ${gameKey}`);
        }

        const assignments = Array.isArray(record.assets)
            ? record.assets.filter(row => row && typeof row === 'object').map(row => ({...row}))
            : [];
        const matchesAsset = row => String(row.uci || '') === assetUCI
            && String(row.kind || '').toLowerCase() === assetKind;
        const modelKinds = new Set(['3d', 'object', 'model', 'character', 'animated', 'animated3d']);
        const imageKinds = new Set(['image', 'thumbnail']);

        if (remove) {
            record.assets = assignments.filter(row => !matchesAsset(row));
            if (String(record.asset3d_uci || '') === assetUCI) {
                const replacement = record.assets.find(row => modelKinds.has(String(row.kind || '').toLowerCase()) && row.primary)
                    || record.assets.find(row => modelKinds.has(String(row.kind || '').toLowerCase()));
                record.asset3d_uci = String(replacement?.uci || '');
                for (const row of record.assets) {
                    if (modelKinds.has(String(row.kind || '').toLowerCase())) {
                        row.primary = String(row.uci || '') === record.asset3d_uci;
                    }
                }
            }
            if (String(record.image_uci || '') === assetUCI) {
                const replacement = record.assets.find(row => imageKinds.has(String(row.kind || '').toLowerCase()) && row.primary);
                record.image_uci = String(replacement?.uci || '');
            }
        } else {
            let assignment = assignments.find(matchesAsset);
            if (!assignment) {
                assignment = {kind: assetKind, uci: assetUCI, label: String(asset?.label || '').trim()};
                assignments.push(assignment);
            } else if (asset?.label) {
                assignment.label = String(asset.label).trim();
            }

            const makePrimary = Boolean(asset?.primary) || (modelKinds.has(assetKind) && !String(record.asset3d_uci || '').trim());
            if (modelKinds.has(assetKind)) {
                if (makePrimary) {
                    for (const row of assignments) {
                        if (modelKinds.has(String(row.kind || '').toLowerCase())) {
                            row.primary = row === assignment;
                        }
                    }
                    record.asset3d_uci = assetUCI;
                } else {
                    assignment.primary = String(record.asset3d_uci || '') === assetUCI;
                }
            } else {
                assignment.primary = Boolean(asset?.primary);
                if (assignment.primary) {
                    for (const row of assignments) {
                        if (row !== assignment && String(row.kind || '').toLowerCase() === assetKind) {
                            row.primary = false;
                        }
                    }
                }
            }
            record.assets = assignments;
            if (imageKinds.has(assetKind) && (Boolean(asset?.primary) || !String(record.image_uci || '').trim())) {
                record.image_uci = assetUCI;
            }
        }

        // Path fields were the old identity model. Once a record is edited through
        // the UCI assignment boundary, do not persist parallel filename identities.
        delete record.asset3d;
        delete record.image;
        for (const row of record.assets) {
            delete row.path;
        }

        CIFWorldStore.markWorldDataDirty();
        return {...record};
    }

    /**
     * worldCategorySelect()
     *
     * Implements world category select for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @param {*} game Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} kind Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} id Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} current Input used by this operation; see method logic for accepted shape/semantics.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static worldCategorySelect(game,kind,id,current){
        const ds=worldDataset(game,kind);
         if (!ds||!Array.isArray(ds.categories)||!id) {
             return null;
         }
        const select=document.createElement('select');
            select.className='world-category-select';
            select.title=uiString('world_category_title','Category');
        for(const row of ds.categories){const o=document.createElement('option');
            o.value=String(row.id||'');
            o.textContent=String(row.name||row.id||'');
            o.selected=o.value===String(current||'');
            select.appendChild(o);
            }
        select.addEventListener('change',()=>{const rec=ds.records&&ds.records[String(id)];
            if(rec){rec.category=select.value;
            markWorldDataDirty();
            }});
            return select;
    }

    static async saveWorld() {
        // Compatibility delegate. World Save ownership now lives in CIFWorldRepository.
        if (!window.CIFWorldRepository?.Save) {
            throw new Error('CIF World repository boundary unavailable');
        }
        return window.CIFWorldRepository.Save();
    }

    static async loadUnifiedSpatialScene(force=false) {
        return window.CIFWorldSpatial.Load(force);
    }

    /**
     * switchUnifiedGame()
     *
     * Switches unified game while preserving the separation between view selection and runtime game state.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @param {*} alias Input used by this operation; see method logic for accepted shape/semantics.
     *
    * @returns {Promise<*>} Resolves when the asynchronous operation completes; value is method-specific.
     */
    static async switchUnifiedGame(alias) {
        if (!ifplayerFrobozzMode()) {
            return;
        }
        const ports=window.CINTERFORGE_IF_CONTROL_PORTS||{};
        const browserStories=window.CINTERFORGE_IF_BROWSER_STORIES||{};
        if (window.CINTERFORGE_IF_RESOURCE_ONLY) { if (!browserStories[alias]) {
            return;
        }
         }
        else if (!ports[alias]) return;
        window.CINTERFORGE_IF_SELECTED_STORY=alias;
        window.CINTERFORGE_IF_ACTIVE_GAME=alias; // compatibility mirror: selected Story only
        window.CINTERFORGE_IF_CONTROL_PORT=window.CINTERFORGE_IF_RESOURCE_ONLY?0:Number(ports[alias]||0);
        selectedSpatialRoomId='';
            selectedSpatialGroupId='';
            currentSpatialSelectionIds.clear();
            lastLiveState=null;
            lastTopologyRevision=null;
            sessionEvents=[];
            sessionLastEventId=0;
            panelData={};
        presentationConfigurationLoading=null;
        try {
            await loadPresentationConfiguration();
            await refreshMajorSurfaces(0,true);
            if (window.CINTERFORGE_IF_RESOURCE_ONLY) {
                // Viewing a Frobozz title is presentation-only.  Never call the
                // single-world session accessor here: it initializes the JavaScript Z-machine for a
                // dormant title.  That made clicking/viewing specialist worlds wake
                // CCA/Zork I/Zork II/Zork III together.  Only the authoritative
                // Lead transition may initialize the next interpreter.
                const sessions = typeof window.cinterZMachineWorldSessions === 'function'
                    ? (window.cinterZMachineWorldSessions() || {}) : {};
                const session = sessions[String(alias || '')];
                if(session&&session.player_session) window.dispatchEvent(new CustomEvent('cinterforge-zmachine-session-state',{detail:{player_session:session.player_session,game:alias}}));
            } else await loadLiveState();
            refreshAgentThumbnailSources();
        } catch(e) { console.error(e);
         setLiveIndicator(`View switch failed: ${e.message||e}`);
         }
    }
}

// Preserve the historical CIFWorldStore spatial API for existing IFPlayer callers.
// Implementations live in CIFWorldEditorSpatial; these are compatibility aliases only.
if (typeof CIF_PLAYER_SPATIAL_COMPATIBILITY_METHODS !== 'undefined') {
    for (const [methodName, method] of Object.entries(CIF_PLAYER_SPATIAL_COMPATIBILITY_METHODS)) {
        if (typeof CIFWorldStore[methodName] !== 'function') {
            CIFWorldStore[methodName] = method;
        }
    }
}


const ifplayerFrobozzMode = CIFWorldStore.ifplayerFrobozzMode.bind(CIFWorldStore);
const activeGameKey = CIFWorldStore.activeGameKey.bind(CIFWorldStore);
const activeGameStory = CIFWorldStore.activeGameStory.bind(CIFWorldStore);
const ifplayerStoryEntries = CIFWorldStore.storyEntries.bind(CIFWorldStore);
const refreshSaveWorldButton = CIFWorldStore.refreshSaveWorldButton.bind(CIFWorldStore);
const markSpatialDirty = CIFWorldStore.markSpatialDirty.bind(CIFWorldStore);
const markWorldDataDirty = CIFWorldStore.markWorldDataDirty.bind(CIFWorldStore);
const loadWorldDataForGame = CIFWorldStore.loadWorldDataForGame.bind(CIFWorldStore);
const worldDataset = CIFWorldStore.worldDataset.bind(CIFWorldStore);
const worldRecord = CIFWorldStore.worldRecord.bind(CIFWorldStore);
const worldCategorySelect = CIFWorldStore.worldCategorySelect.bind(CIFWorldStore);
const saveWorld = CIFWorldStore.saveWorld.bind(CIFWorldStore);
const loadUnifiedSpatialScene = CIFWorldStore.loadUnifiedSpatialScene.bind(CIFWorldStore);
const switchUnifiedGame = CIFWorldStore.switchUnifiedGame.bind(CIFWorldStore);

// Publish the canonical WorldData editor API for sibling CIF subsystems.
window.CIFWorldStore = CIFWorldStore;
