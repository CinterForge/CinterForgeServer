// =============================================================================
// CINTERFORGE IF FILE PURPOSE
// Authored spatial World state: dirty tracking, canonical spatial persistence,
// and unified spatial-scene loading.
//
// Player keeps compatibility delegates while callers migrate to this owner.
// =============================================================================
class CIFWorldSpatial {
    // -------------------------------------------------------------------------
    // Story ownership and identity
    // -------------------------------------------------------------------------


    static StoryAliasForSpatialRecord(record) {
        const entries = window.CIFWorldStore?.storyEntries?.() || [];
        const declaredStoryOwner = String(record?.game || record?.story || '').trim();
        if (!declaredStoryOwner) {
            return entries.length === 1 ? String(entries[0][0] || '').trim() : '';
        }
        const normalizeStoryIdentity = value => String(value || '').trim().toLocaleLowerCase();
        const normalizedOwner = normalizeStoryIdentity(declaredStoryOwner);
        for (const [alias, title] of entries) {
            if (normalizeStoryIdentity(alias) === normalizedOwner || normalizeStoryIdentity(title) === normalizedOwner) {
                return String(alias || '').trim();
            }
        }
        return '';
    }
    // -------------------------------------------------------------------------
    // Dirty tracking and canonical World updates
    // -------------------------------------------------------------------------


    static MarkDirty() {
        spatialDirty = true;
        refreshSaveWorldButton();
        // Spatial edits remain in memory until explicit Save.
    }

    static UpdateRoom(room) {
        if (!room || typeof room !== 'object') {
            throw new Error('Spatial room update requires a room record');
        }
        const storyAlias = CIFWorldSpatial.StoryAliasForSpatialRecord(room);
        if (!storyAlias) {
            throw new Error(`Spatial room has no Story owner: ${String(room.id || room.canonical_room_id || 'unknown')}`);
        }
        if (!window.CIFWorld?.UpdateRoomSpatial) {
            throw new Error('Canonical CIFWorld authoring boundary unavailable');
        }
        const updatedRoom = window.CIFWorld.UpdateRoomSpatial(storyAlias, room);
        CIFWorldSpatial.MarkDirty();
        console.info('[CIF World Spatial] room updated in canonical World', {
            game: storyAlias,
            id: updatedRoom.canonical_room_id,
            localXYZ: Array.isArray(updatedRoom.localXYZ) ? updatedRoom.localXYZ.slice() : null,
            floorY: updatedRoom.floorY
        });

        return updatedRoom;
    }
    // -------------------------------------------------------------------------
    // Commit the unified spatial scene back into per-Story WorldData
    // -------------------------------------------------------------------------


    static CommitToWorldData() {
        if (!unifiedSpatialScene) {
            return;
        }
        const storyEntries = window.CIFWorldStore?.storyEntries?.() || [];
        for (const [game] of storyEntries) {
            const key = String(game || '').trim();
            const worldData = worldDataByGame[key];
            if (!key || !worldData) {
                continue;
            }
            const existingMap = worldData.map && typeof worldData.map === 'object' ? worldData.map : {};
            const rooms = {};
            for (const [sceneId, room] of Object.entries(unifiedSpatialScene.rooms || {})) {
                if (!room || CIFWorldSpatial.StoryAliasForSpatialRecord(room) !== key) {
                    continue;
                }
                let id = String(room.canonical_room_id || room.id || sceneId || '').trim();
                if (id.startsWith(`${key}:`)) {
                    id = id.slice(key.length + 1);
                }
                if (!id) {
                    continue;
                }
                rooms[id] = { ...room, id, canonical_room_id: id, game: key };
            }
            const groups = {};
            for (const [id, group] of Object.entries(unifiedSpatialScene.groups || {})) {
                if (!group || CIFWorldSpatial.StoryAliasForSpatialRecord(group) !== key) {
                    continue;
                }
                groups[id] = { ...group, game: key };
            }
            worldData.map = { ...existingMap, rooms, groups };
        }
        // Committing room/group placement must never synthesize or replace the
        // Project-owned Map shell.  In particular this function runs before Terrain
        // has loaded map_shell.json during Map startup.  Calling StoreSettings here
        // used to replace the saved castle transform and authored floor model with
        // empty/default runtime state before CIFMapTerrain could read it.
        // Terrain/floor edits persist their shell through their own explicit save path.
    }
    // -------------------------------------------------------------------------
    // Explicit spatial persistence
    // -------------------------------------------------------------------------


    static Save(promoteRepo = false) {
        if (!ifplayerFrobozzMode() || !unifiedSpatialScene) {
            return Promise.resolve({ ok: true, skipped: true });
        }
        const snapshot = JSON.stringify({
            rooms: unifiedSpatialScene.rooms,
            groups: unifiedSpatialScene.groups,
            map_shell_transform: unifiedSpatialScene.map_shell_transform || null,
            promote_repo: !!promoteRepo
        });
        const run = async () => {
            const response = await CIFRuntime.authoringFetch('/host/spatial-save', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: snapshot
            });
            const body = await response.json().catch(() => ({}));

            if (!response.ok || body.ok === false) {
                throw new Error(body.error || `HTTP ${response.status}`);
            }
            return body;
        };
        const prior = window.CINTERFORGE_IF_SPATIAL_SAVE_TAIL || Promise.resolve();
        const next = prior.catch(() => { }).then(run);
        window.CINTERFORGE_IF_SPATIAL_SAVE_TAIL = next;
        return next;
    }

    static SaveRepositoryMap() {
        if (!ifplayerFrobozzMode() || !unifiedSpatialScene) {
            return Promise.resolve({ ok: true, skipped: true });
        }
        const run = async () => {
            // Save World commits the live Frobozz state to its canonical
            // Authoring/WorldData/STORY-Frobozz/map.json file.
            const shell = (window.CIFMapTerrain && CIFMapTerrain.StoreSettings) ? (CIFMapTerrain.StoreSettings(), unifiedSpatialScene.map_shell_transform || null) : (unifiedSpatialScene.map_shell_transform || null);
            const r = await CIFRuntime.authoringFetch('/host/spatial-save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ map_shell_transform: shell }), cache: 'no-store' });
            const body = await r.json().catch(() => ({}));
            if (!r.ok || body.ok === false) {
                throw new Error(body.error || `HTTP ${r.status}`);
            }
            console.log('[IFPlayer] Save World repository map saved', body.repo_saved || '');
            return body;
        };
        const prior = window.CINTERFORGE_IF_SPATIAL_SAVE_TAIL || Promise.resolve();
        const next = prior.catch(() => { }).then(run);
        window.CINTERFORGE_IF_SPATIAL_SAVE_TAIL = next;
        return next;
    }
    // -------------------------------------------------------------------------
    // Canonical spatial-scene loading
    // -------------------------------------------------------------------------


    static async Load(force = false) {
        if (unifiedSpatialScene && !force) {
            return unifiedSpatialScene;
        }
        if (window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE === true && window.CINTERFORGE_IF_LOCAL_WORLD_FILES instanceof Map) {
            try {
                const files = window.CINTERFORGE_IF_LOCAL_WORLD_FILES, mapFile = files.get('Data/map.json'), dungeonFile = files.get('Story/dungeon_map.json');
                const authored = mapFile ? JSON.parse(await mapFile.text()) : {}, dungeon = dungeonFile ? JSON.parse(await dungeonFile.text()) : {};
                const overrides = authored?.rooms && typeof authored.rooms === 'object' ? authored.rooms : {}, rooms = {};
                const normalizedName = value => String(value || '').toLowerCase().replace(/[^a-z0-9]/g, '');
                const authoredByName = new Map();
                for (const authoredRoom of Object.values(overrides)) {
                    if (!authoredRoom || typeof authoredRoom !== 'object') continue;
                    const key = normalizedName(authoredRoom.name || authoredRoom.title);
                    if (!key) continue;
                    const existing = authoredByName.get(key) || [];
                    existing.push(authoredRoom);
                    authoredByName.set(key, existing);
                }
                const topologyNameCounts = new Map();
                for (const row of (Array.isArray(dungeon.rooms) ? dungeon.rooms : [])) {
                    const key = normalizedName(row?.name);
                    if (key) topologyNameCounts.set(key, (topologyNameCounts.get(key) || 0) + 1);
                }
                for (const row of (Array.isArray(dungeon.rooms) ? dungeon.rooms : [])) {
                    const id = String(row.id || '');
                    let ov = overrides[id] || null;
                    if (!ov) {
                        const key = normalizedName(row?.name);
                        const candidates = key ? (authoredByName.get(key) || []) : [];
                        if (key && topologyNameCounts.get(key) === 1 && candidates.length === 1) ov = candidates[0];
                    }
                    ov = ov || {};
                    const p = Array.isArray(ov.localXYZ) ? ov.localXYZ : (Array.isArray(row.position) ? row.position : [0, 0, 0]);
                    rooms[id] = { ...row, ...ov, id, game: String(game || activeGameKey()), localXYZ: p.map(v => Number(v) || 0), floorY: Number(Array.isArray(p) ? p[1] : 0) || 0, groups: Array.isArray(ov.groups) ? ov.groups : [`game:${String(game || activeGameKey())}`] };
                }
                // The browser directory picker is only the topology/presentation seed.
                // Pull writes fresh WorldData through the authoring host, but the File
                // objects captured when the Project was opened are immutable snapshots.
                // Overlay the freshly reloaded canonical WorldData here so Pull can update
                // the live Map without requiring the user to relaunch/reselect the Project.
                const activeStory = String(game || activeGameKey()).trim();
                const currentWorldData = worldDataByGame[activeStory];
                const currentAuthoredMap = currentWorldData?.map;
                if (currentAuthoredMap && typeof currentAuthoredMap === 'object') {
                    for (const [savedId, savedRoom] of Object.entries(currentAuthoredMap.rooms || {})) {
                        if (!savedRoom || typeof savedRoom !== 'object') {
                            continue;
                        }

                        let canonicalRoomId = String(
                            savedRoom.canonical_room_id || savedRoom.id || savedId || ''
                        ).trim();
                        if (canonicalRoomId.startsWith(`${activeStory}:`)) {
                            canonicalRoomId = canonicalRoomId.slice(activeStory.length + 1);
                        }

                        const runtimeRoom = Object.values(rooms).find(room => {
                            const candidates = [
                                room?.id,
                                room?.canonical_room_id
                            ].map(value => String(value || '').trim());
                            return candidates.some(candidate =>
                                candidate === canonicalRoomId ||
                                candidate === `${activeStory}:${canonicalRoomId}`
                            );
                        });
                        if (!runtimeRoom) {
                            continue;
                        }

                        Object.assign(runtimeRoom, savedRoom, {
                            id: String(runtimeRoom.id || savedId),
                            canonical_room_id: canonicalRoomId,
                            game: activeStory
                        });
                    }

                    for (const [groupId, savedGroup] of Object.entries(currentAuthoredMap.groups || {})) {
                        if (!savedGroup || typeof savedGroup !== 'object') {
                            continue;
                        }
                        const existingGroup = authored?.groups?.[groupId] || {};
                        authored.groups = authored.groups || {};
                        authored.groups[groupId] = {
                            ...existingGroup,
                            ...savedGroup,
                            game: activeStory
                        };
                    }
                }

                unifiedSpatialScene = { schema: 'cinterforge.local-source-spatial.v1', rooms, groups: (authored?.groups && typeof authored.groups === 'object') ? authored.groups : {}, connectors: Array.isArray(dungeon.connections) ? dungeon.connections.map((c, i) => ({ ...c, id: String(c.id || `local:${i}`) })) : [] };
                loadedSpatialRoomDefaults = new Map(Object.values(rooms).map(room => [String(room.id), room.localXYZ.map(v => Number(v) || 0)]));
                loadedSpatialGroupDefaults = new Map();
                return unifiedSpatialScene;
            }
            catch (_err) {
                unifiedSpatialScene = null;
                loadedSpatialRoomDefaults = new Map();
                loadedSpatialGroupDefaults = new Map();
                return null;
            }
        }
        const frobozz = ifplayerFrobozzMode();
        const asset = frobozz ? 'frobozz_map.json' : 'unified_scene.json';
        try {
            // Frobozz Save and Load must cross the exact same persistence boundary.
            // /host/spatial-save writes CINTERFORGE_IF_FROBOZZ_MAP_JSON; the GET
            // endpoint reads that same file. Do not load a staged/session copy here,
            // because a copy can diverge from the file the Room panel actually saved.
            const r = frobozz
                ? await CIFRuntime.authoringFetch(`/host/spatial-map?t=${Date.now()}`, { cache: 'no-store' })
                : await fetch(`${runtimeAssetUrl(asset)}?t=${Date.now()}`, { cache: 'no-store' });
            if (!r.ok) {
                throw new Error(`HTTP ${r.status}`);
            }
            unifiedSpatialScene = await r.json();

            /* A single-story Map and World Browser must consume the exact same
             * canonical room roster.  The staged unified_scene is presentation
             * material and can still contain legacy room-like records from an older
             * compiler identity (doors, things, or superseded room aliases).  CIFWorld
             * has already joined structural room existence to Project-authored spatial
             * state, so replace ONLY the room collection here with that canonical join.
             * Keep the staged scene shell/coordinate data intact; those own terrain,
             * floor presentation and other authored Map state. */
            if (!frobozz && window.CIFWorld?.LoadAuthoring) {
                const storyAlias = String(activeGameKey() || '').trim();
                const canonicalWorld = storyAlias
                    ? await CIFWorld.LoadAuthoring(storyAlias, force)
                    : null;
                if (canonicalWorld?.rooms instanceof Map) {
                    const canonicalSceneRooms = {};
                    for (const canonicalRoom of canonicalWorld.rooms.values()) {
                        if (!canonicalRoom || typeof canonicalRoom !== 'object') {
                            continue;
                        }
                        const sceneId = String(canonicalRoom.id || '').trim();
                        if (!sceneId) {
                            continue;
                        }
                        canonicalSceneRooms[sceneId] = canonicalRoom;
                    }
                    unifiedSpatialScene.rooms = canonicalSceneRooms;
                    if (canonicalWorld.groups && typeof canonicalWorld.groups === 'object') {
                        unifiedSpatialScene.groups = canonicalWorld.groups;
                    }
                    console.info('[CIF World Spatial] installed canonical room roster', {
                        game: storyAlias,
                        rooms: Object.keys(canonicalSceneRooms).length
                    });
                }
            }

            if (frobozz) {
                console.info('[CIF World Spatial] loaded exact Frobozz saved WorldData', {
                    source: r.headers.get('X-CinterForge-Spatial-Source') || 'authoring WorldData',
                    rooms: Object.keys(unifiedSpatialScene?.rooms || {}).length,
                    groups: Object.keys(unifiedSpatialScene?.groups || {}).length
                });
            }
            unifiedSpatialScene.groups = unifiedSpatialScene.groups || {};
            // Authoring WorldData is the editable spatial authority. The runtime
            // scene supplies topology/presentation defaults; saved Map placement
            // overlays those defaults by stable room/group identity.
            /* Frobozz has one shared authored WorldData map.  frobozz_map.json is
             * already that authority, including the combined CCA/Zork placement and
             * checker-grid coordinate system.  Do not overlay each hosted story's
             * private WorldData onto it: those localXYZ values live in the individual
             * story coordinate frames and overwrite the shared shell positions, which
             * expands the lattice and destroys the authored Frobozz presentation. */
            const overlayStoryWorldData = !ifplayerFrobozzMode() && !window.CIFWorld?.LoadAuthoring;
            for (const [game] of (overlayStoryWorldData ? CIFWorldStore.storyEntries() : [])) {
                const key = String(game || '').trim();
                let worldData = worldDataByGame[key];
                if (!worldData && window.CIFWorldStore?.loadWorldDataForGame) {
                    worldData = await CIFWorldStore.loadWorldDataForGame(key);
                }
                const authoredMap = worldData?.map;
                if (!authoredMap || typeof authoredMap !== 'object') {
                    continue;
                }
                const runtimeRooms = Object.entries(unifiedSpatialScene.rooms || {});
                for (const [savedId, savedRoom] of Object.entries(authoredMap.rooms || {})) {
                    if (!savedRoom || typeof savedRoom !== 'object') {
                        continue;
                    }
                    let canonical = String(savedRoom.canonical_room_id || savedRoom.id || savedId || '').trim();
                    if (canonical.startsWith(`${key}:`)) {
                        canonical = canonical.slice(key.length + 1);
                    }
                    const compilerObjectIdentity = /^object:\d+$/i.test(canonical);
                    let match = compilerObjectIdentity ? null : runtimeRooms.find(([sceneId, room]) => {
                        if (!room || typeof room !== 'object') {
                            return false;
                        }
                        if (CIFWorldSpatial.StoryAliasForSpatialRecord(room) !== key) {
                            return false;
                        }
                        const candidates = [sceneId, room.id, room.canonical_room_id].map(value => String(value || '').trim());
                        return candidates.some(candidate => candidate === canonical || candidate === `${key}:${canonical}`);
                    });

                    // Inform compiler object numbers are runtime identities, not
                    // persistent authoring identities.  A fresh compile can renumber
                    // every room while the authored Project Map is still the authority
                    // for placement.  If the canonical id no longer joins, bridge only
                    // by an exact normalized room name that is unique on BOTH sides.
                    // This is deliberately not fuzzy matching.
                    if (!match) {
                        const normalizeName = value => String(value || '')
                            .normalize('NFKC')
                            .trim()
                            .toLowerCase();
                        const savedName = normalizeName(savedRoom.name || savedRoom.title);
                        if (savedName) {
                            const savedNameCount = Object.values(authoredMap.rooms || {}).filter(candidate =>
                                candidate && typeof candidate === 'object' &&
                                normalizeName(candidate.name || candidate.title) === savedName
                            ).length;
                            const runtimeNameMatches = runtimeRooms.filter(([, candidate]) =>
                                candidate && typeof candidate === 'object' &&
                                CIFWorldSpatial.StoryAliasForSpatialRecord(candidate) === key &&
                                normalizeName(candidate.name || candidate.title) === savedName
                            );
                            if (savedNameCount === 1 && runtimeNameMatches.length === 1) {
                                match = runtimeNameMatches[0];
                            }
                        }
                    }
                    if (!match) {
                        continue;
                    }
                    const [sceneId, room] = match;
                    Object.assign(room, savedRoom, { id: String(room.id || sceneId), canonical_room_id: canonical, game: key });
                }
                for (const [id, savedGroup] of Object.entries(authoredMap.groups || {})) {
                    if (!savedGroup || typeof savedGroup !== 'object') {
                        continue;
                    }
                    unifiedSpatialScene.groups[id] = { ...(unifiedSpatialScene.groups[id] || {}), ...savedGroup, game: key };
                }
            }
            // Migrate away the earlier single global ALL group.  ALL is now one
            // system spatial group per game so moving CCA ALL cannot move Zork.
            if (unifiedSpatialScene.groups.__all__ && unifiedSpatialScene.groups.__all__.system === 'all') {
                delete unifiedSpatialScene.groups.__all__;
            }
            for (const [game] of CIFWorldStore.storyEntries()) {
                const id = allSpatialGroupId(game);
                if (!unifiedSpatialScene.groups[id])
                    unifiedSpatialScene.groups[id] = { id, name: 'ALL', game, offset: [0, 0, 0], system: 'all' };
            }
            loadedSpatialRoomDefaults = new Map();
            loadedSpatialGroupDefaults = new Map();
            for (const room of Object.values((unifiedSpatialScene && unifiedSpatialScene.rooms) || {})) {
                if (!room || !room.id || !Array.isArray(room.localXYZ)) {
                    continue;
                }
                loadedSpatialRoomDefaults.set(String(room.id), room.localXYZ.map(v => Math.round(Number(v) || 0)));
            }
            for (const group of Object.values((unifiedSpatialScene && unifiedSpatialScene.groups) || {})) {
                if (!group || !group.id) {
                    continue;
                }
                loadedSpatialGroupDefaults.set(String(group.id), (Array.isArray(group.offset) ? group.offset : [0, 0, 0]).map(v => Math.round(Number(v) || 0)));
            }
        }
        catch (_err) {
            unifiedSpatialScene = null;
            loadedSpatialRoomDefaults = new Map();
            loadedSpatialGroupDefaults = new Map();
        }
        return unifiedSpatialScene;
    }
}
window.CIFWorldSpatial = CIFWorldSpatial;
console.info('[CIF World] CIFWorldSpatial boundary loaded');
