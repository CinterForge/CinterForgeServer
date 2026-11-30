/*
 * CINTERFORGE MODULE: CITestStoryWorld
 *
 * Builds the playable story castle in its AUTHORING coordinate system.
 *
 * Data ownership
 * --------------
 * dungeon_map.json   : story identity, room topology and connections
 * unified_scene/map  : authored room positions and spatial group offsets
 * map_shell.json     : authored castle/MapShell transform
 * terrain/blockify   : canonical voxel castle backing
 *
 * Responsibilities
 * ----------------
 * - Join dungeon rooms to their authored spatial records.
 * - Apply the same room/group/floor coordinate semantics used by Build.
 * - Install canonical Terrain through CIFMapTerrain.InstallIntoPlay().
 * - Procedurally build floors, walls, corridors, ramps and labels.
 * - Keep every generated part beneath ONE story-world root.
 * - Create collision for the generated playable geometry.
 *
 * Placement boundary
 * ------------------
 * This module owns INTERNAL castle coordinates; it does not own the final
 * Testing Grounds layout. CIFPlayerRPG places the completed story-world root
 * relative to the Testing Grounds authored floor. Never independently translate
 * canonical Terrain and generated rooms after they have been assembled here.
 */
class CITestStoryWorld {
    static currentByStory = new Map();
    static roomPresentationByStory = new Map();
    static current = null;
    static async _json(url, label, { required = true } = {}) {
        const response = await fetch(url, {
            cache: 'no-store'
        });
        if (!response.ok) {
            if (!required && response.status === 404) {
                return null;
            }
            throw new Error(`[ifplayer-rpg] ${label} unavailable: HTTP ${response.status}`);
        }
        return response.json();
    }
    // Read the same authored products consumed by Build, without installing the
    // Build editor.  dungeon_map owns topology; Data/map.json owns moved room
    // coordinates; map_shell owns the Terrain transform; the canonical UCI asset owns
    // the Blockify voxel backing used by Map/Test.
    static async LoadStoryCastleAndRoomPlan({ mapUrl = null, storyId = null, canonicalWorld = null } = {}) {
        const dungeonUrl = mapUrl || (storyId
            ? new URL(`data/${storyId}/dungeon_map.json`, document.baseURI).toString()
            : new URL('Story/dungeon_map.json', document.baseURI).toString());
        const map = canonicalWorld?.topology || await this._json(dungeonUrl, 'dungeon map');
        const mapStoryId = String(map?.story_id || '').trim();
        if (!mapStoryId) {
            throw new Error('[ifplayer-rpg] story map identity is missing');
        }
        if (storyId && mapStoryId !== storyId) {
            throw new Error(`[ifplayer-rpg] story map identity mismatch: expected ${storyId}, got ${mapStoryId}`);
        }
        if (!Array.isArray(map.rooms) || !map.rooms.length) {
            throw new Error(`[ifplayer-rpg] ${mapStoryId} has no rooms`);
        }
        let authoredMap = {};
        let shellSettings = {};
        if (canonicalWorld) {
            // LiveAuthoredWorldAdapter is a presentation adapter around the actual
            // CIFWorld record.  Spatial authority remains the underlying CIFWorld;
            // never fall back to dungeon-grid coordinates merely because Test was
            // handed the adapter rather than CIFWorld directly.
            const spatialAuthorityWorld = canonicalWorld.canonicalWorld || canonicalWorld;

            // Supplying canonicalWorld is an explicit Local Test authority contract.
            // Do not gate it on ambient shell/local-world flags and do not fall back
            // to staged Story documents. Once this argument is present, topology and
            // authored spatial state must come from this exact CIFWorld.
            // File snapshot for authored room/group state: those File objects were
            // captured when the project opened and can be older than the edits Map
            // just saved. Topology and spatial authoring therefore come directly
            // from canonicalWorld; local files remain appropriate for immutable
            // shell/castle products that are not owned by CIFWorld.
            const files = window.CINTERFORGE_IF_LOCAL_WORLD_FILES instanceof Map
                ? window.CINTERFORGE_IF_LOCAL_WORLD_FILES
                : null;
            const shellFile = files?.get('Data/map_shell.json') || files?.get('Story/map_shell.json');
            // canonicalWorld is the explicit Story authority for this realization.
            // In Frobozz, activeGameKey() is the UI-selected Story (often CCA) while
            // the shared live world deliberately realizes CCA, Zork I, Zork II and
            // Zork III together. Comparing every hosted CIFWorld to activeGameKey()
            // rejects the second Story before the composite can be built. Identity
            // is already validated above by the topology's story_id; here we only
            // require the supplied canonical world to identify itself.
            const canonicalGame = String(spatialAuthorityWorld.game || canonicalWorld.game || '').trim();
            if (!canonicalGame) {
                throw new Error('[ifplayer-rpg] Local Test canonical CIFWorld identity is missing');
            }

            // Frobozz room placement comes from the shared spatial map written by
            // Save. Per-Story WorldData still owns assignments/content, but it is not
            // the coordinate authority for the combined authored world.
            authoredMap = spatialAuthorityWorld.sharedSpatial || spatialAuthorityWorld.worldData?.map || {};

            // Local Test consumes the exact Map placement authority.  Map does not
            // place Terrain from the captured local File snapshot; it loads the
            // current Story-owned WorldData map_shell into CIFMapTerrain and then
            // resolves each Terrain row through that state.  Do the same here so
            // Terrain and Levels begin in one authoring coordinate system.
            if (!window.CIFMapTerrain?.LoadPersistedSettings ||
                !window.CIFMapTerrain?.AuthoredTransformForRow) {
                throw new Error('[ifplayer-rpg] Local Test Map transform authority is unavailable');
            }
            await window.CIFMapTerrain.LoadPersistedSettings();
            shellSettings = window.CIFMapTerrain.persistedSettings || {};

            // Local Test must use the same Terrain authority as Map. TerrainRows()
            // resolves the project's current local terrain identity; the voxel payload
            // is then loaded explicitly from local disk. Do not use an embedded/staged
            // Blockify snapshot and do not fall back to Cloudflare.
            if (!window.CIFMapTerrain?.TerrainRows) {
                throw new Error('[ifplayer-rpg] Local Test Terrain authority is unavailable');
            }
            const terrainRows = await window.CIFMapTerrain.TerrainRows();
            const primaryTerrainRow = terrainRows[0] || null;
            if (!primaryTerrainRow) {
                console.info('[ifplayer-rpg] Local Test has no Terrain objects');
            }
            // TerrainRows is the same authority Map renders. It resolves the canonical UCI
            // Terrain asset and its Blockify payload. Test consumes that exact row so
            // Map and Test share one Terrain identity and one local Blockify backing.
            const terrainAsset3D = String(primaryTerrainRow?.asset3d || '').trim();
            const primaryTerrainBlockify = primaryTerrainRow?.blockify || null;
            const mapTerrainTransform = primaryTerrainRow
                ? window.CIFMapTerrain.AuthoredTransformForRow(primaryTerrainRow, 0)
                : null;
            if (mapTerrainTransform) {
                shellSettings = {...shellSettings,position:mapTerrainTransform.position,rotation_y:mapTerrainTransform.rotation_y,scale:mapTerrainTransform.scale};
            }
            console.info('[ifplayer-rpg] Local Test Terrain authority ready', {
                asset3d: terrainAsset3D,
                terrainId: String(primaryTerrainRow?.id || ''),
                voxelBacking: Array.isArray(primaryTerrainBlockify?.voxels) ? primaryTerrainBlockify.voxels.length : 0,
                transform: mapTerrainTransform
            });
        }
        else {
            // Staged Build/Test must use the exact static authorities consumed by
            // CIFMapRuntime + CIFMapTerrain.  Data/map.json and Data/map_shell.json
            // are source-project paths and deliberately do not exist in Session.
            if (typeof runtimeAssetUrl !== 'function') {
                throw new Error('[ifplayer-rpg] runtime spatial resolver is unavailable');
            }
            // Test supplies an explicit Cloudflare Story/dungeon_map.json URL. When
            // that URL is present, every story-owned presentation document must come
            // from the same published Story/ closure. Mixing cloud TestingGrounds with
            // local Session WorldData made Test only half-remote and allowed Map state
            // to leak into F5.
            const explicitStoryBase = mapUrl ? new URL('./', mapUrl).toString() : '';
            const game = typeof activeGameKey === 'function' ? activeGameKey() : mapStoryId;
            if (explicitStoryBase) {
                authoredMap = await this._json(new URL(`unified_scene.json?t=${Date.now()}`, explicitStoryBase).toString(), 'authored spatial scene');
                shellSettings = await this._json(new URL(`map_shell.json?t=${Date.now()}`, explicitStoryBase).toString(), 'map shell', false) || {};
                const terrainPayload = await this._json(new URL(`terrain.json?t=${Date.now()}`, explicitStoryBase).toString(), 'terrain', false) || {ok:true, terrain:[]};
                var terrain = Array.isArray(terrainPayload?.terrain) ? terrainPayload.terrain : [];
            } else {
                authoredMap = await this._json(`${runtimeAssetUrl('unified_scene.json')}?t=${Date.now()}`, 'authored spatial scene');
                if (!window.CIFRuntime?.storyResourceJson) {
                    throw new Error('[ifplayer-rpg] story resource resolver is unavailable');
                }
                shellSettings = await CIFRuntime.storyResourceJson(game, 'map_shell.json', {});
                const terrainPayload = await CIFRuntime.storyResourceJson(game, 'terrain.json', {ok:true, terrain:[]});
                var terrain = Array.isArray(terrainPayload?.terrain) ? terrainPayload.terrain : [];
            }
            const primaryTerrainRow = terrain.find(row => Array.isArray(row?.blockify?.voxels) && row.blockify.voxels.length) || null;

            // Published Test consumes the Terrain snapshot shipped with the same
            // Story closure as its WorldData. Push is the publication boundary; Test
            // must not reconstruct Terrain identity from a machine-specific path.
            const primaryTerrainBlockify = primaryTerrainRow?.blockify || null;
            if (primaryTerrainRow) {
                console.info('[ifplayer-rpg] published Terrain loaded', {
                    terrainId: String(primaryTerrainRow.id || ''),
                    uci: String(primaryTerrainRow.uci || ''),
                    voxels: Array.isArray(primaryTerrainBlockify?.voxels) ? primaryTerrainBlockify.voxels.length : 0
                });
            }

        }
        if (!authoredMap || typeof authoredMap !== 'object') {
            authoredMap = {};
        }
        if (!shellSettings || typeof shellSettings !== 'object') {
            shellSettings = {};
        }
        // Terrain objects are ordinary 3D assets. Their Blockify representation is
        // owned by CIFMapTerrain; Test does not retain a parallel castle payload.
        return {
            map,
            storyId: mapStoryId,
            authoredMap,
            shellSettings
        };
    }
    static _authoredRooms(plan) {
        const { map, authoredMap, shellSettings } = plan;
        const authoredRoomOverrides = authoredMap?.rooms && typeof authoredMap.rooms === 'object'
            ? authoredMap.rooms
            : {};
        const spatialGroups = authoredMap?.groups && typeof authoredMap.groups === 'object'
            ? authoredMap.groups
            : {};
        const coordinateSystem = map.coordinate_system || {};
        const cellSize = Math.max(1, Number(coordinateSystem.cell_size || coordinateSystem.cell || 16));
        const floorHeight = Math.max(cellSize * 2, Number(coordinateSystem.floor_spacing || cellSize * 5.333333));
        // unified_scene.json keys rooms by canonical scene identity (for example
        // "dracula:west-wing"), while dungeon_map.json uses the story-local room
        // id ("west-wing"). Build joins those representations before applying
        // spatialWorldXYZ(). F5 must make the same join or authored room moves and
        // story-group offsets are lost.
        const activeGame = String(typeof activeGameKey === 'function' ? activeGameKey() : '').trim();
        const authoredRoomById = new Map();
        for (const [sceneKey, authoredRoom] of Object.entries(authoredRoomOverrides)) {
            if (!authoredRoom || typeof authoredRoom !== 'object') {
                continue;
            }
            const roomGame = String(authoredRoom.game || '').trim();
            if (activeGame && roomGame && roomGame !== activeGame) {
                continue;
            }
            const candidateIds = [
                sceneKey,
                authoredRoom.id,
                authoredRoom.canonical_room_id
            ];
            for (const candidateId of candidateIds) {
                const roomId = String(candidateId || '').trim();
                if (!roomId) {
                    continue;
                }
                authoredRoomById.set(roomId, authoredRoom);
                // Also index the story-local portion of a canonical id such as
                // "dracula:west-wing" -> "west-wing".
                const colonIndex = roomId.indexOf(':');
                if (colonIndex >= 0 && colonIndex < roomId.length - 1) {
                    authoredRoomById.set(roomId.slice(colonIndex + 1), authoredRoom);
                }
            }
        }
        const rooms = map.rooms.map(sourceRoom => {
            const sourceRoomId = String(sourceRoom.id || '').trim();
            const sourceCanonicalRoomId = String(sourceRoom.canonical_room_id || '').trim();
            const authoredRoom = authoredRoomById.get(sourceCanonicalRoomId) ||
                authoredRoomById.get(sourceRoomId) ||
                authoredRoomOverrides[sourceCanonicalRoomId] ||
                authoredRoomOverrides[sourceRoomId] ||
                {};
            // A freshly built structural room is allowed to have no authored
            // spatial record yet.  Structural existence comes from Build; Project
            // Data only overrides placement once the author has edited it.  Use
            // the generated dungeon-map position until that authored record exists.
            const rawPosition = Array.isArray(sourceRoom.position)
                ? sourceRoom.position
                : [0, 0, 0];
            let localXYZ;
            if (Array.isArray(authoredRoom.localXYZ) &&
                authoredRoom.localXYZ.length >= 3) {
                // Use the position explicitly authored in Build.
                localXYZ = authoredRoom.localXYZ.map(value => Number(value) || 0);
            }
            else {
                // No authored override exists. Convert the dungeon-map grid
                // position into the same world units used by Build.
                localXYZ = [
                    Number(rawPosition[0] || 0) * cellSize,
                    Number(sourceRoom.layer ?? rawPosition[1] ?? 0) * floorHeight,
                    Number(rawPosition[2] || 0) * cellSize
                ];
            }
            // This is the same spatialWorldXYZ() contract used by Build:
            // localXYZ plus every explicit room group and the game's implicit
            // all-room group.
            const worldXYZ = [...localXYZ];
            const groupIds = new Set(Array.isArray(authoredRoom.groups) ? authoredRoom.groups : []);
            const roomGame = String(authoredRoom.game || activeGame || '').trim();
            const allRoomsGroupId = roomGame
                ? (typeof allSpatialGroupId === 'function' ? allSpatialGroupId(roomGame) : `__all__:${roomGame.toLowerCase()}`)
                : '';
            if (allRoomsGroupId && spatialGroups[allRoomsGroupId]) {
                groupIds.add(allRoomsGroupId);
            }
            for (const groupId of groupIds) {
                const groupOffset = spatialGroups[groupId]?.offset;
                if (!Array.isArray(groupOffset)) {
                    continue;
                }
                worldXYZ[0] += Number(groupOffset[0]) || 0;
                worldXYZ[1] += Number(groupOffset[1]) || 0;
                worldXYZ[2] += Number(groupOffset[2]) || 0;
            }
            return {
                ...sourceRoom,
                ...authoredRoom,
                // Structural identity belongs to the freshly built Story.
                // Authored WorldData may carry an object:N/canonical id from an
                // older Inform compile; never let that stale identity overwrite
                // the current room after it has supplied spatial state.
                id: sourceRoomId,
                canonical_room_id: sourceCanonicalRoomId || sourceRoomId,
                name: String(sourceRoom.name || sourceCanonicalRoomId || sourceRoomId),
                localXYZ: worldXYZ,
                floorY: Number(authoredRoom.floorY ?? worldXYZ[1])
            };
        });
        // Reproduce CIFMapRuntime.mapLayerOffset(): apply global floor spacing
        // around the lowest authored floor, then each floor's independent dY.
        const roomYValuesByFloor = new Map();
        for (const room of rooms) {
            const floor = Number(room.floorY);
            const roomY = Number(room.localXYZ?.[1]);
            if (!Number.isFinite(floor) || !Number.isFinite(roomY)) {
                continue;
            }
            if (!roomYValuesByFloor.has(floor)) {
                roomYValuesByFloor.set(floor, []);
            }
            roomYValuesByFloor.get(floor).push(roomY);
        }
        const floorCenters = new Map();
        for (const [floor, yValues] of roomYValuesByFloor) {
            yValues.sort((a, b) => a - b);
            floorCenters.set(floor, yValues[Math.floor(yValues.length / 2)]);
        }
        const authoredFloors = shellSettings?.authored_floors;
        if (authoredFloors && typeof authoredFloors === 'object') {
            for (const [floorKey, floorSettings] of Object.entries(authoredFloors)) {
                const floor = Number(floorKey);
                const worldY = Number(floorSettings?.world_y);
                if (Number.isFinite(floor) &&
                    Number.isFinite(worldY) &&
                    !floorCenters.has(floor)) {
                    floorCenters.set(floor, worldY);
                }
            }
        }
        const authoredFloorCenters = [...floorCenters.values()].filter(Number.isFinite);
        const floorAnchor = authoredFloorCenters.length
            ? Math.min(...authoredFloorCenters)
            : 0;
        const floorSpacing = Math.max(0.01, Math.min(5, Number(shellSettings?.floor_spacing) || 1));
        const floorOffsets = shellSettings?.floor_offsets || {};
        for (const room of rooms) {
            const floor = Number(room.floorY);
            const floorCenter = floorCenters.get(floor);
            if (!Number.isFinite(floorCenter)) {
                continue;
            }
            const roomOffsetWithinFloor = Number(room.localXYZ[1]) - floorCenter;
            const authoredFloorOffset = Number(floorOffsets[String(floor)] ??
                floorOffsets[floor] ??
                0) || 0;
            room.finalXYZ = [
                Number(room.localXYZ[0]) || 0,
                floorAnchor +
                (floorCenter - floorAnchor) * floorSpacing +
                authoredFloorOffset +
                roomOffsetWithinFloor,
                Number(room.localXYZ[2]) || 0
            ];
        }
        return rooms;
    }
    static _terrainLocalBounds(terrainInstances) {
        let minX = Infinity;
        let minY = Infinity;
        let minZ = Infinity;
        let maxX = -Infinity;
        let maxY = -Infinity;
        let maxZ = -Infinity;
        for (const instance of terrainInstances || []) {
            for (const mesh of (instance?.meshes || [instance?.mesh]).filter(Boolean)) {
                mesh.computeWorldMatrix?.(true);
                const box = mesh.getBoundingInfo?.().boundingBox;
                if (!box) continue;
                minX = Math.min(minX, box.minimumWorld.x);
                minY = Math.min(minY, box.minimumWorld.y);
                minZ = Math.min(minZ, box.minimumWorld.z);
                maxX = Math.max(maxX, box.maximumWorld.x);
                maxY = Math.max(maxY, box.maximumWorld.y);
                maxZ = Math.max(maxZ, box.maximumWorld.z);
            }
        }
        if (!Number.isFinite(minX)) {
            return {minX:0,minY:0,minZ:0,maxX:0,maxY:0,maxZ:0};
        }
        return {minX,minY,minZ,maxX,maxY,maxZ};
    }
    static async InstallAssignedContent({ scene, root, canonicalWorld, authoredRooms, roomSize, meshes }) {
        if (!canonicalWorld?.worldData) {
            return {requested: 0, installed: 0};
        }
        if (!window.CIFRuntime?.assetCommand) {
            throw new Error('[ifplayer-rpg] Local Test assigned-content loader requires assetCommand');
        }

        const modelKinds = new Set(['3d', 'object', 'model', 'character', 'animated', 'animated3d']);
        const assignments = [];
        for (const datasetName of ['rooms', 'objects', 'characters']) {
            const records = canonicalWorld.worldData?.[datasetName]?.records;
            if (!records || typeof records !== 'object' || Array.isArray(records)) continue;
            for (const [recordId, record] of Object.entries(records)) {
                if (!record || typeof record !== 'object' || Array.isArray(record)) continue;
                let assetUCI = String(record.asset3d_uci || '').trim();
                if (!assetUCI && Array.isArray(record.assets)) {
                    const primary = record.assets.find(row => row && modelKinds.has(String(row.kind || '').toLowerCase()) && row.primary)
                        || record.assets.find(row => row && modelKinds.has(String(row.kind || '').toLowerCase()));
                    assetUCI = String(primary?.uci || '').trim();
                }
                if (!assetUCI) continue;

                const category = String(record.category || '').trim().toLowerCase();
                const terrainSource = String(record.terrain_source || '').trim();
                if (category === 'terrain' || terrainSource) continue;
                // Non-Terrain world assets are gameplay content. Their authored
                // location is a Story room, never a free-standing Map coordinate.
                // Resolve that room from explicit WorldData first, then from the
                // immutable topology's exact object membership. Do not guess.
                const explicitRoomId = String(
                    record.start_room_id || record.initial_room_id ||
                    record.location_room_id || record.room_id || ''
                ).trim();
                let startRoomId = explicitRoomId;
                if (!startRoomId) {
                    for (const room of (canonicalWorld?.topology?.rooms || [])) {
                        const members = Array.isArray(room?.objects) ? room.objects : [];
                        const exact = members.some(member => {
                            if (!member || typeof member !== 'object') return false;
                            return String(member.id || '').trim() === String(recordId) ||
                                (String(member.name || '').trim().toLowerCase() === String(record.name || '').trim().toLowerCase());
                        });
                        if (exact) {
                            startRoomId = String(room.id || '').trim();
                            break;
                        }
                    }
                }
                assignments.push({datasetName, recordId, record, assetUCI, startRoomId});
            }
        }

        let installed = 0;
        const unavailable = [];
        for (const assignment of assignments) {
            let resolved = null;
            try {
                resolved = await window.CIFRuntime.assetCommand({
                    operation: 'local-asset-resolve',
                    uci: assignment.assetUCI
                });
            } catch (error) {
                const message = String(error?.message || error || 'unknown local UCI resolution error');
                unavailable.push({dataset: assignment.datasetName, recordId: assignment.recordId, uci: assignment.assetUCI, error: message});
                console.error('[ifplayer-rpg] Local Test UCI asset unavailable', {
                    dataset: assignment.datasetName, recordId: assignment.recordId, uci: assignment.assetUCI, error: message
                });
                continue;
            }

            const modelPath = String(resolved?.block_model || '').trim();
            if (!modelPath) {
                unavailable.push({dataset: assignment.datasetName, recordId: assignment.recordId, uci: assignment.assetUCI, error: 'canonical Blockify representation is missing'});
                continue;
            }

            try {
                const modelUrl = await window.CIFRuntime.stagedAssetUrl('saved-file', {path: modelPath});
                const externalAssetLoader = window.CIFGltf21ExternalAssets;
                if (!externalAssetLoader?.SourceWithoutPunctualLights || !externalAssetLoader?.RunWithoutImportedPresentationRig) {
                    throw new Error('[ifplayer-rpg] shared glTF presentation-rig sanitizer is unavailable');
                }
                const sanitizedModelUrl = await externalAssetLoader.SourceWithoutPunctualLights(modelUrl);
                const imported = await externalAssetLoader.RunWithoutImportedPresentationRig(
                    scene,
                    modelUrl,
                    () => BABYLON.SceneLoader.ImportMeshAsync('', '', sanitizedModelUrl, scene, undefined, '.gltf')
                );
                const placement = new BABYLON.TransformNode(`story-assigned-${assignment.datasetName}-${assignment.recordId}`, scene);
                placement.parent = root;
                placement.metadata = {storyAssignedContent: true, dataset: assignment.datasetName, recordId: assignment.recordId, uci: assignment.assetUCI, authoredRecord: assignment.record};
                for (const importedMesh of imported.meshes || []) {
                    if (importedMesh === placement) continue;
                    if (!importedMesh.parent) importedMesh.parent = placement;
                    importedMesh.isPickable = true;
                    importedMesh.metadata = {...(importedMesh.metadata || {}), storyAssignedContent: true, dataset: assignment.datasetName, recordId: assignment.recordId, uci: assignment.assetUCI, storyPlacementRoot: placement};
                    meshes.push(importedMesh);
                }
                const room = (authoredRooms || []).find(candidate => {
                    const wanted = window.CIFWorld?.CanonicalRoomId
                        ? window.CIFWorld.CanonicalRoomId(canonicalWorld.game, assignment.startRoomId)
                        : String(assignment.startRoomId || '');
                    return String(candidate?.id || '') === wanted ||
                        String(candidate?.canonical_room_id || '') === wanted;
                });
                if (!room) {
                    placement.dispose?.();
                    for (const importedMesh of imported.meshes || []) importedMesh?.dispose?.();
                    throw new Error(`non-Terrain asset has no canonical start room: ${assignment.recordId}`);
                }

                // Gameplay objects are room contents, not architectural Map geometry.
                // Uniformly fit them to a small fraction of one room so a newly
                // assigned model cannot fill the castle before the author sizes it.
                let min = new BABYLON.Vector3(Infinity, Infinity, Infinity);
                let max = new BABYLON.Vector3(-Infinity, -Infinity, -Infinity);
                for (const importedMesh of imported.meshes || []) {
                    if (!importedMesh?.getBoundingInfo) continue;
                    importedMesh.computeWorldMatrix?.(true);
                    const box = importedMesh.getBoundingInfo().boundingBox;
                    if (!box) continue;
                    min = BABYLON.Vector3.Minimize(min, box.minimumWorld);
                    max = BABYLON.Vector3.Maximize(max, box.maximumWorld);
                }
                const extent = max.subtract(min);
                const largest = Math.max(extent.x, extent.y, extent.z, 0.0001);
                const targetExtent = Math.max(0.05, Number(roomSize || 1) * 0.18);
                const uniformScale = Math.min(1, targetExtent / largest);
                const authoredAssetTransform = assignment.record?.asset_transform;
                if (authoredAssetTransform && Array.isArray(authoredAssetTransform.scale)) {
                    placement.scaling.set(
                        Number(authoredAssetTransform.scale[0]) || uniformScale,
                        Number(authoredAssetTransform.scale[1]) || uniformScale,
                        Number(authoredAssetTransform.scale[2]) || uniformScale
                    );
                } else {
                    placement.scaling.setAll(uniformScale);
                }

                const xyz = room.finalXYZ || room.localXYZ || [0, 0, 0];
                const lift = Math.max(0.05, targetExtent * 0.5);
                const defaultPosition = [Number(xyz?.[0]) || 0, (Number(xyz?.[1]) || 0) + lift, Number(xyz?.[2]) || 0];
                const authoredPosition = Array.isArray(authoredAssetTransform?.position) ? authoredAssetTransform.position : defaultPosition;
                placement.position.set(Number(authoredPosition[0]) || 0, Number(authoredPosition[1]) || 0, Number(authoredPosition[2]) || 0);
                if (Array.isArray(authoredAssetTransform?.rotation)) {
                    placement.rotationQuaternion = new BABYLON.Quaternion(
                        Number(authoredAssetTransform.rotation[0]) || 0,
                        Number(authoredAssetTransform.rotation[1]) || 0,
                        Number(authoredAssetTransform.rotation[2]) || 0,
                        Number(authoredAssetTransform.rotation[3]) || 1
                    ).normalize();
                }
                placement.metadata = {
                    ...(placement.metadata || {}),
                    testOnly: true,
                    startRoomId: String(assignment.startRoomId || ''),
                    uniformScale
                };
                for (const importedMesh of imported.meshes || []) {
                    importedMesh.metadata = {
                        ...(importedMesh.metadata || {}),
                        testOnly: true,
                        startRoomId: String(assignment.startRoomId || '')
                    };
                }
                meshes.push(placement);
                installed += 1;
            } catch (error) {
                const message = String(error?.message || error || 'local Blockify model load failed');
                unavailable.push({dataset: assignment.datasetName, recordId: assignment.recordId, uci: assignment.assetUCI, error: message});
                console.error('[ifplayer-rpg] Local Test Blockify representation failed', {
                    dataset: assignment.datasetName, recordId: assignment.recordId, uci: assignment.assetUCI, modelPath, error: message
                });
            }
        }

        console.info('[ifplayer-rpg] Local Test assigned Blockify content installed', {
            requested: assignments.length,
            installed,
            unavailable: unavailable.length
        });
        return {requested: assignments.length, installed, unavailable};
    }

    static async Install({ scene, regressionWorld = null, storyId = null, mapUrl = null, canonicalWorld = null, standalone = false, roomsOnly = false } = {}) {
        if (!scene) {
            throw new Error('[ifplayer-rpg] story world requires a scene');
        }
        if (!standalone && !roomsOnly && !regressionWorld?.root) {
            throw new Error('[ifplayer-rpg] story world requires installed regression world');
        }
        const hostWorld = regressionWorld || {
            spec: {
                blockSize: 18.53
            },
            structuralMeshes: [], physics: []
        };
        const requestedStoryKey = String(canonicalWorld?.game || storyId || '').trim();
        const presentationCache = roomsOnly
            ? this.roomPresentationByStory
            : this.currentByStory;
        const existingStoryWorld = requestedStoryKey
            ? presentationCache.get(requestedStoryKey)
            : null;
        if (existingStoryWorld?.scene === scene && !existingStoryWorld.root?.isDisposed?.()) {
            return existingStoryWorld;
        }

        // A roomsOnly presentation is a parallel Test visualization of the same
        // canonical WorldData.  It must never dispose the authored Map world or a
        // full Play/Build presentation.
        if (!roomsOnly && !(typeof ifplayerFrobozzMode === 'function' && ifplayerFrobozzMode())) {
            this.current?.Dispose?.();
        }
        const BABYLON = window.CINTERFORGE_RPG_BABYLON || window.BABYLON;
        if (!BABYLON) {
            throw new Error('[ifplayer-rpg] story world requires shared Babylon runtime');
        }
        const plan = await this.LoadStoryCastleAndRoomPlan({
            mapUrl, storyId, canonicalWorld
        });
        const map = plan.map;
        storyId = plan.storyId;
        const authoredRooms = this._authoredRooms(plan);
        const coordinateSystem = map.coordinate_system || {};
        const cellSize = Math.max(1, Number(
            coordinateSystem.cell_size ||
            coordinateSystem.cell ||
            canonicalWorld?.coordinateSystem?.gridCell ||
            16
        ));
        if (!window.CIFWorld?.RoomPresentationMetrics) {
            throw new Error('[ifplayer-rpg] CIFWorld.RoomPresentationMetrics is unavailable');
        }
        const ordinaryPresentation = window.CIFWorld.RoomPresentationMetrics(cellSize);
        const roomSize = ordinaryPresentation.roomWidth;
        const B = roomSize / 2.55;
        const wallThickness = B * .16;
        const wallHeight = B * 1.45;
        const doorWidth = B * 1.30;
        const slabHeight = B * .14;
        const root = new BABYLON.TransformNode(`cinterforge-story-world-${storyId}`, scene);
        const physics = [];
        const meshes = [];
        const labels = [];
        const makeMaterial = (name, color) => {
            const m = new BABYLON.StandardMaterial(`story-${storyId}-${name}`, scene);
            m.diffuseColor = new BABYLON.Color3(...color);
            m.specularColor = new BABYLON.Color3(.05, .05, .05);
            return m;
        };
        const mats = {
            stone: makeMaterial('stone', [.24, .25, .28]),
            floor: makeMaterial('floor', [.18, .18, .20]),
            roof: makeMaterial('roof', [.12, .08, .09]),
            path: makeMaterial('path', [.28, .25, .22]),
            terrain: makeMaterial('terrain', [.20, .28, .18]),
            accent: makeMaterial('accent', [.34, .10, .11])
        };
        const aggregate = mesh => {
            mesh.metadata = {
                ...(mesh.metadata || {}), regression: true, regressionCollidable: true, storyWorld: storyId
            };
            if (BABYLON.PhysicsAggregate && BABYLON.PhysicsShapeType) {
                const a = new BABYLON.PhysicsAggregate(mesh, BABYLON.PhysicsShapeType.BOX, {
                    mass: 0, friction: .9, restitution: 0
                }, scene);
                physics.push(a);
            }
            return mesh;
        };
        const box = (name, pos, size, material, { collide = true, parent = root } = {}) => {
            const mesh = BABYLON.MeshBuilder.CreateBox(name, {
                width: size[0], height: size[1], depth: size[2]
            }, scene);
            mesh.parent = parent;
            mesh.position.set(pos[0], pos[1], pos[2]);
            mesh.material = material;
            meshes.push(mesh);
            if (collide) {
                aggregate(mesh);
            }
            return mesh;
        };
        const roomLabel = (room, center) => {
            const width = B * 2.35;
            const height = B * .42;
            const plane = BABYLON.MeshBuilder.CreatePlane(`story-room-${room.id}-label`, {
                width, height
            }, scene);
            plane.parent = root;
            plane.position.set(center.x, center.y + wallHeight * .72, center.z);
            plane.billboardMode = BABYLON.Mesh.BILLBOARDMODE_ALL;
            plane.isPickable = false;
            const texture = new BABYLON.DynamicTexture(`story-room-${room.id}-label-text`, {
                width: 768, height: 138
            }, scene, true);
            texture.hasAlpha = true;
            const ctx = texture.getContext();
            ctx.clearRect(0, 0, 768, 138);
            ctx.fillStyle = 'rgba(10,10,14,.78)';
            ctx.fillRect(0, 0, 768, 138);
            ctx.font = 'bold 48px sans-serif';
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillStyle = '#f4f4f5';
            ctx.fillText(String(room.name || room.id).toUpperCase(), 384, 69, 730);
            texture.update();
            const mat = new BABYLON.StandardMaterial(`story-room-${room.id}-label-material`, scene);
            mat.diffuseTexture = texture;
            mat.opacityTexture = texture;
            mat.emissiveColor = new BABYLON.Color3(.9, .9, .9);
            mat.disableLighting = true;
            plane.material = mat;
            plane.metadata = {
                storyWorld: storyId, storyRoomId: room.id, storyRoomName: room.name, storyLabel: true
            };
            labels.push(plane);
            meshes.push(plane);
            return plane;
        };
        let existingMinX = Infinity;
        let existingMaxX = -Infinity;
        let existingMinZ = Infinity;
        let existingMaxZ = -Infinity;
        for (const mesh of hostWorld.structuralMeshes || []) {
            try {
                mesh.computeWorldMatrix?.(true);
                const b = mesh.getBoundingInfo?.()?.boundingBox;
                if (!b) {
                    continue;
                }
                existingMinX = Math.min(existingMinX, b.minimumWorld.x);
                existingMaxX = Math.max(existingMaxX, b.maximumWorld.x);
                existingMinZ = Math.min(existingMinZ, b.minimumWorld.z);
                existingMaxZ = Math.max(existingMaxZ, b.maximumWorld.z);
            }
            catch (_) {
            }
        }
        if (!Number.isFinite(existingMinX)) {
            existingMinX = -B * 24;
        }
        if (!Number.isFinite(existingMaxX)) {
            existingMaxX = B * 24;
        }
        if (!Number.isFinite(existingMinZ)) {
            existingMinZ = -B * 24;
        }
        if (!Number.isFinite(existingMaxZ)) {
            existingMaxZ = B * 24;
        }
        const xs = authoredRooms.map(r => Number(r.finalXYZ?.[0]) || 0);
        const layers = authoredRooms.map(r => Number(r.finalXYZ?.[1]) || 0);
        const zs = authoredRooms.map(r => Number(r.finalXYZ?.[2]) || 0);
        const minX = Math.min(...xs);
        const maxX = Math.max(...xs);
        const minLayer = Math.min(...layers);
        const maxLayer = Math.max(...layers);
        const minZ = Math.min(...zs);
        const maxZ = Math.max(...zs);
        const topology = canonicalWorld?.topology || {};
        const canonicalEntryRoomId = String(
            topology.entry_room_id ||
            topology.entryRoomId ||
            topology.start_room_id ||
            topology.startRoomId ||
            topology.start_room ||
            topology.startRoom ||
            ''
        ).trim();
        const entryRoom = authoredRooms.find(room =>
            String(room.id || '').trim() === canonicalEntryRoomId ||
            String(room.sourceRoomId || '').trim() === canonicalEntryRoomId
        );
        if (!entryRoom) {
            throw new Error(
                `[ifplayer-rpg] canonical story entry room is unavailable: ${canonicalEntryRoomId || '<none>'}`
            );
        }
        const groundLayer = Number(entryRoom.finalXYZ?.[1]) || 0;
        const terrainInstances = !roomsOnly && canonicalWorld && window.CIFMapTerrain?.InstallIntoPlay
            ? await window.CIFMapTerrain.InstallIntoPlay(scene, {
                parentRoot: root,
                excludeIds: []
            })
            : [];

        const createWorldSpaceMeshCollider = (sourceMesh, colliderName) => {
            if (!BABYLON.PhysicsAggregate || !BABYLON.PhysicsShapeType) {
                throw new Error('[ifplayer-rpg] Havok mesh collision is unavailable');
            }
            sourceMesh.computeWorldMatrix?.(true);
            const sourcePositions = sourceMesh.getVerticesData?.(BABYLON.VertexBuffer.PositionKind);
            const sourceIndices = sourceMesh.getIndices?.();
            const worldMatrix = sourceMesh.getWorldMatrix?.();
            if (!sourcePositions?.length || !sourceIndices?.length || !worldMatrix) {
                throw new Error(`[ifplayer-rpg] ${colliderName} has no collision geometry`);
            }

            // Havok mesh shapes must own the same coordinates the player sees.
            // Terrain is a child of an authored transform root (including the large
            // Blockify scale). Giving Havok that child mesh directly leaves the
            // physics shape dependent on parent-transform handling. Bake the final
            // world-space vertices into an identity mesh instead, so render and
            // collision cannot disagree about scale, rotation, or placement.
            const worldPositions = [];
            for (let vertexOffset = 0; vertexOffset < sourcePositions.length; vertexOffset += 3) {
                const sourceVertex = new BABYLON.Vector3(
                    sourcePositions[vertexOffset],
                    sourcePositions[vertexOffset + 1],
                    sourcePositions[vertexOffset + 2]
                );
                const worldVertex = BABYLON.Vector3.TransformCoordinates(sourceVertex, worldMatrix);
                worldPositions.push(worldVertex.x, worldVertex.y, worldVertex.z);
            }

            const collisionMesh = new BABYLON.Mesh(colliderName, scene);
            const collisionVertexData = new BABYLON.VertexData();
            collisionVertexData.positions = worldPositions;
            // Babylon rendering and Havok do not consume triangle sidedness the same
            // way in this right-handed scene. The canonical render buffer is intentionally
            // left untouched, but its geometric triangle normals point opposite the explicit
            // voxel normals (for example, the +Y face triangles geometrically face -Y).
            // Havok's static mesh collision is one-sided, so give physics the opposite
            // winding. This makes the collidable side match the visible/outward voxel face
            // without changing the now-correct render winding.
            const collisionIndices = Array.from(sourceIndices);
            for (let triangleOffset = 0; triangleOffset < collisionIndices.length; triangleOffset += 3) {
                const secondVertexIndex = collisionIndices[triangleOffset + 1];
                collisionIndices[triangleOffset + 1] = collisionIndices[triangleOffset + 2];
                collisionIndices[triangleOffset + 2] = secondVertexIndex;
            }
            collisionVertexData.indices = collisionIndices;
            collisionVertexData.applyToMesh(collisionMesh, false);
            collisionMesh.isVisible = false;
            collisionMesh.visibility = 0;
            collisionMesh.isPickable = false;
            collisionMesh.metadata = {
                storyWorld: storyId,
                storyTerrainCollider: true,
                regressionCollidable: true,
                // This carrier contains the exact baked Terrain triangle mesh.
                // PlaceStoryCastleAndRooms rebuilds physics after applying the
                // common Story presentation transform; preserve MESH here so
                // that rebuild cannot replace the castle with one giant BOX.
                storyPhysicsShape: 'mesh'
            };
            collisionMesh.computeWorldMatrix?.(true);

            const collisionAggregate = new BABYLON.PhysicsAggregate(
                collisionMesh,
                BABYLON.PhysicsShapeType.MESH,
                { mass: 0, friction: 0.9, restitution: 0 },
                scene
            );
            meshes.push(collisionMesh);
            physics.push(collisionAggregate);
            return {
                aggregate: collisionAggregate,
                mesh: collisionMesh
            };
        };

        for (const terrainInstance of terrainInstances) {
            for (const terrainMesh of (terrainInstance.meshes || [terrainInstance.mesh]).filter(Boolean)) {
                meshes.push(terrainMesh);
                if (terrainMesh.getTotalVertices?.() <= 0 || terrainMesh.metadata?.cinterforgeTerrainPhysicsAggregate) {
                    continue;
                }
                const terrainCollider = createWorldSpaceMeshCollider(
                    terrainMesh,
                    `story-terrain-collider-${String(terrainInstance.id || terrainMesh.name || 'terrain')}`
                );
                terrainMesh.metadata = {
                    ...(terrainMesh.metadata || {}),
                    cinterforgeTerrainPhysicsAggregate: terrainCollider?.aggregate || null,
                    cinterforgeTerrainCollisionMesh: terrainCollider?.mesh || null
                };
            }
        }
        // Rooms own their coordinate system. Terrain is an independent collection of
        // placed world objects and must never expand, translate, or otherwise define
        // the room/grid assembly. Map and Test therefore derive room presentation
        // bounds exclusively from the persisted room transforms.
        const terrainLocalBounds = this._terrainLocalBounds(terrainInstances);
        const authoredMinX = minX - roomSize / 2;
        const authoredMaxX = maxX + roomSize / 2;
        const authoredMinZ = minZ - roomSize / 2;
        const authoredMaxZ = maxZ + roomSize / 2;
        const castleWidth = authoredMaxX - authoredMinX;
        const castleDepth = authoredMaxZ - authoredMinZ;
        const castleZSize = castleDepth;
        // These bounds are used only by standalone presentation geometry below.
        // Testing Grounds placement is intentionally handled by CIFPlayerRPG.
        const groundMinX = existingMinX;
        const groundMaxX = existingMaxX;
        const groundMinZ = existingMinZ;
        const groundMaxZ = existingMaxZ;
        // StoryWorld owns the castle's internal authored coordinate system only.
        // Final placement into Testing Grounds is owned by CIFPlayerRPG. Keep the
        // common root at the authored origin so the voxel backing, generated rooms,
        // and Kevin's authored spatial groups all share one unchanged coordinate space.
        // root.position.set(0, 0, authoredMinZ);
        root.computeWorldMatrix?.(true);
        const worldPosition = room => {
            const p = room.finalXYZ || room.localXYZ || [0, 0, 0];
            return new BABYLON.Vector3(
                Number(p[0]) || 0,
                Number(p[1]) || 0,
                Number(p[2]) || 0);
        };
        const castleCenterX = (authoredMinX + authoredMaxX) / 2;
        const castleCenterZ = (authoredMinZ + authoredMaxZ) / 2;
        // Terrain is installed exclusively through CIFMapTerrain.InstallIntoPlay().
        // There is deliberately no Test-owned castle/backing representation: render,
        // picking, voxel editing, transforms and collision all originate from the same
        // canonical Terrain instances used by Map.
        // In Testing Grounds the authored ground is authoritative and remains
        // exactly where it is. Standalone story mode still needs its own platform.
        const terrainSeam = B * .002;
        let extensionMinX = groundMinX;
        let extensionMaxX = groundMaxX;
        let extensionMinZ = groundMinZ;
        let extensionMaxZ = groundMaxZ;
        if (standalone && !roomsOnly) {
            extensionMinX =
                castleCenterX
                - (castleWidth / 2)
                - (B * 2);

            extensionMaxX =
                castleCenterX
                + (castleWidth / 2)
                + (B * 2);

            extensionMinZ =
                castleCenterZ
                - (castleDepth / 2)
                - (B * 2);

            extensionMaxZ =
                castleCenterZ
                + (castleDepth / 2)
                + (B * 2);

            const platformCenter = [
                (extensionMinX + extensionMaxX) / 2,
                -B * 0.18,
                (extensionMinZ + extensionMaxZ) / 2
            ];

            const platformSize = [
                extensionMaxX - extensionMinX,
                B * 0.36,
                extensionMaxZ - extensionMinZ
            ];

            box(
                'story-world-expanded-platform',
                platformCenter,
                platformSize,
                mats.terrain
            );
        }
        const movedBoundaryWalls = [];
        const exitsByRoom = new Map();
        for (const room of authoredRooms) {
            exitsByRoom.set(room.id, new Set());
        }
        for (const edge of map.connections || []) {
            exitsByRoom.get(edge.from)?.add(String(edge.direction || '').toLowerCase());
        }
        // Room openings come only from canonical story connections. Test presentation
        // must not invent a special Mountain Road interface or any other synthetic exit.
        const wallWithDoor = (room, center, dir) => {
            const exits = exitsByRoom.get(room.id) || new Set();
            const hasDoor = exits.has(dir);
            const along = roomSize;
            const segment = hasDoor ? (along - doorWidth) / 2 : along;
            const y = center.y + wallHeight / 2 + slabHeight / 2;
            if (dir === 'north' || dir === 'south') {
                const z = center.z + (dir === 'north' ? -roomSize / 2 : roomSize / 2);
                if (hasDoor) {
                    box(`story-${room.id}-${dir}-a`, [center.x - (doorWidth + segment) / 2, y, z], [segment, wallHeight, wallThickness], mats.stone);
                    box(`story-${room.id}-${dir}-b`, [center.x + (doorWidth + segment) / 2, y, z], [segment, wallHeight, wallThickness], mats.stone);
                }
                else {
                    box(`story-${room.id}-${dir}`, [center.x, y, z], [roomSize, wallHeight, wallThickness], mats.stone);
                }
            }
            else {
                const x = center.x + (dir === 'west' ? -roomSize / 2 : roomSize / 2);
                if (hasDoor) {
                    box(`story-${room.id}-${dir}-a`, [x, y, center.z - (doorWidth + segment) / 2], [wallThickness, wallHeight, segment], mats.stone);
                    box(`story-${room.id}-${dir}-b`, [x, y, center.z + (doorWidth + segment) / 2], [wallThickness, wallHeight, segment], mats.stone);
                }
                else {
                    box(`story-${room.id}-${dir}`, [x, y, center.z], [wallThickness, wallHeight, roomSize], mats.stone);
                }
            }
        };
        const roomCenters = new Map();
        for (const room of authoredRooms) {
            const c = worldPosition(room);
            roomCenters.set(room.id, c);
            box(`story-room-${room.id}-floor`, [c.x, c.y, c.z], [roomSize, slabHeight, roomSize], mats.floor);
            for (const dir of ['north', 'south', 'east', 'west']) {
                wallWithDoor(room, c, dir);
            }
            // Roof slabs make the multi-storey mass read as a castle from outside;
            // top-level rooms remain open so the regression camera can inspect them.
            if (Number(room.finalXYZ?.[1]) < maxLayer) {
                box(`story-room-${room.id}-ceiling`, [c.x, c.y + wallHeight + slabHeight, c.z], [roomSize, slabHeight, roomSize], mats.roof);
            }
            const marker = box(`story-room-${room.id}-marker`, [c.x, c.y + B * .16, c.z], [B * .28, B * .28, B * .28], room.room_role === 'progression' ? mats.accent : mats.path, {
                collide: false
            });
            marker.metadata = {
                ...(marker.metadata || {}), storyRoomId: room.id, storyRoomName: room.name, storyId
            };
            roomLabel(room, c);
        }
        // Build each undirected connection once. Same-level links receive a
        // walkable stone corridor. Vertical links receive a broad sloped ramp;
        // these are topology proof geometry, not final staircase art.
        const seenEdges = new Set();
        for (const edge of map.connections || []) {
            const key = [edge.from, edge.to].sort().join('|');
            if (seenEdges.has(key)) {
                continue;
            }
            seenEdges.add(key);
            const a = roomCenters.get(edge.from);
            const b = roomCenters.get(edge.to);
            if (!a || !b) {
                continue;
            }
            const delta = b.subtract(a);
            const distance = Math.sqrt(delta.x * delta.x + delta.z * delta.z);
            if (Math.abs(delta.y) < B * .1) {
                if (distance < 1) {
                    continue;
                }
                const mid = a.add(b).scale(.5);
                const corridor = box(`story-corridor-${seenEdges.size}`, [mid.x, mid.y + B * .02, mid.z], [B * .82, slabHeight * .8, Math.max(B * .82, distance - roomSize + B * .55)], mats.path, {
                    collide: false
                });
                corridor.rotation.y = Math.atan2(delta.x, delta.z);
                corridor.metadata = {
                    ...(corridor.metadata || {}),
                    storyConnectionFrom: edge.from,
                    storyConnectionTo: edge.to,
                    storyConnectionKind: 'horizontal',
                    storyConnectionBaseDepth: Math.max(B * .82, distance - roomSize + B * .55)
                };
                corridor.computeWorldMatrix?.(true);
                aggregate(corridor);
            }
            else {
                const horizontal = Math.max(B * 1.2, distance || B * 1.2);
                const length = Math.sqrt(horizontal * horizontal + delta.y * delta.y);
                const mid = a.add(b).scale(.5);
                const ramp = box(`story-vertical-${seenEdges.size}`, [mid.x, mid.y + B * .15, mid.z], [B * .85, B * .16, length], mats.path, {
                    collide: false
                });
                ramp.rotation.y = Math.atan2(delta.x, delta.z);
                ramp.rotation.x = -Math.atan2(delta.y, horizontal);
                ramp.metadata = {
                    ...(ramp.metadata || {}),
                    storyConnectionFrom: edge.from,
                    storyConnectionTo: edge.to,
                    storyConnectionKind: 'vertical',
                    storyConnectionBaseDepth: length
                };
                ramp.computeWorldMatrix?.(true);
                aggregate(ramp);
            }
        }
        // No Terrain-derived approach is generated here. Connections and any
        // in-between geometry belong to the Rooms layer and are derived solely from
        // persisted room/connection data. Terrain placement never moves the room grid.
        // Bounds are intentionally story-local. CIFPlayerRPG applies the final world
        // translation and updates these bounds after placing the complete assembly.
        const castleBounds = {
            min: {
                x: authoredMinX,
                y: minLayer,
                z: authoredMinZ
            },
            max: {
                x: authoredMaxX,
                y: maxLayer + wallHeight,
                z: authoredMaxZ
            }
        };

        const assignedContent = !roomsOnly && canonicalWorld
            ? await this.InstallAssignedContent({scene, root, canonicalWorld, authoredRooms, roomSize, meshes})
            : {requested: 0, installed: 0};

        const creativeTerrain = terrainInstances[0] || null;
        if (!roomsOnly && window.CIFMapTerrain) {
            CIFMapTerrain.playInstances = terrainInstances.slice();
        }

        const world = {
            scene,
            storyId,
            game: String(canonicalWorld?.game || plan?.game || '').trim(),
            map,
            authoredMap: plan.authoredMap,
            authoredRooms,
            root,
            creativeTerrain,
            creativeTerrains: terrainInstances,
            assignedContent,
            roomsOnly,
            creativeHover: null,
            creativeHoverBox: null,
            castlePhysics: null,
            castleLocalBounds: terrainLocalBounds,
            meshes,
            physics,
            roomCenters,
            castleBounds,
            platformExtension: {
                minX: extensionMinX,
                maxX: extensionMaxX,
                minZ: extensionMinZ,
                maxZ: extensionMaxZ
            },
            groundWorldY: groundLayer + slabHeight / 2,
            castleDepth,
            castleZSize,
            entryRoomId: entryRoom.id,
            groundFloorName: 'Ground',
            // Floor identity belongs to canonical WorldData/topology. Do not infer a
            // canonical floor by comparing transformed/rendered Y coordinates with
            // shell floor-name keys: those coordinate spaces are not interchangeable.
            // Test room content resolves its exact canonical start room directly.
            groundFloorLayer: null,
            GetGroundSupport(position, halfHeight, maxGap = 0.35, maxPenetration = 0.30) {
                if (!position) return null;
                const feetY = Number(position.y) - Math.max(0.01, Number(halfHeight) || 0.9);
                const gapLimit = Math.max(0.05, Number(maxGap) || 0.35);
                const penetrationLimit = Math.max(0.30, Number(maxPenetration) || 0.30);
                let best = null;
                let nearestTerrainProbe = null;
                const terrainCoordinateDiagnostics = [];

                // Terrain support comes from the exact live Terrain instances shared by
                // Map and Test. Convert the player's feet into each Terrain's local voxel
                // coordinates, then test the authored cube top directly. This avoids
                // triangle winding/sidedness entirely and keeps gameplay support tied to
                // the same transform and voxel data that produced the visible blocks.
                for (const terrainInstance of this.creativeTerrains || []) {
                    if (!terrainInstance?.voxelTerrain || !Array.isArray(terrainInstance.voxels) || !terrainInstance.root) continue;
                    terrainInstance.root.computeWorldMatrix?.(true);
                    const terrainWorldMatrix = terrainInstance.root.getWorldMatrix?.();
                    if (!terrainWorldMatrix) continue;
                    const inverseTerrainWorldMatrix = terrainWorldMatrix.clone();
                    inverseTerrainWorldMatrix.invert();
                    const localPlayerPosition = BABYLON.Vector3.TransformCoordinates(position, inverseTerrainWorldMatrix);
                    let nearestVoxelXZ = null;
                    let nearestVoxelXZDistanceSquared = Number.POSITIVE_INFINITY;

                    for (const voxel of terrainInstance.voxels) {
                        const diagnosticVoxelX = Number(voxel?.x) || 0;
                        const diagnosticVoxelY = Number(voxel?.y) || 0;
                        const diagnosticVoxelZ = Number(voxel?.z) || 0;
                        const deltaX = localPlayerPosition.x - diagnosticVoxelX;
                        const deltaZ = localPlayerPosition.z - diagnosticVoxelZ;
                        const horizontalDistanceSquared = deltaX * deltaX + deltaZ * deltaZ;
                        if (horizontalDistanceSquared < nearestVoxelXZDistanceSquared) {
                            nearestVoxelXZDistanceSquared = horizontalDistanceSquared;
                            nearestVoxelXZ = {
                                x: diagnosticVoxelX,
                                y: diagnosticVoxelY,
                                z: diagnosticVoxelZ,
                                deltaX,
                                deltaZ,
                                horizontalDistance: Math.sqrt(horizontalDistanceSquared)
                            };
                        }
                    }

                    const worldOrigin = BABYLON.Vector3.TransformCoordinates(BABYLON.Vector3.Zero(), terrainWorldMatrix);
                    const worldLocalUp = BABYLON.Vector3.TransformCoordinates(new BABYLON.Vector3(0, 1, 0), terrainWorldMatrix).subtract(worldOrigin);
                    terrainCoordinateDiagnostics.push({
                        terrain: String(terrainInstance.id || terrainInstance.root?.name || ''),
                        voxelCount: terrainInstance.voxels.length,
                        playerWorld: { x: Number(position.x), y: Number(position.y), z: Number(position.z) },
                        playerLocal: { x: Number(localPlayerPosition.x), y: Number(localPlayerPosition.y), z: Number(localPlayerPosition.z) },
                        localUpInWorld: { x: Number(worldLocalUp.x), y: Number(worldLocalUp.y), z: Number(worldLocalUp.z) },
                        nearestVoxelXZ
                    });

                    for (const voxel of terrainInstance.voxels) {
                        const voxelX = Number(voxel?.x) || 0;
                        const voxelY = Number(voxel?.y) || 0;
                        const voxelZ = Number(voxel?.z) || 0;
                        if (Math.abs(localPlayerPosition.x - voxelX) > 0.5) continue;
                        if (Math.abs(localPlayerPosition.z - voxelZ) > 0.5) continue;

                        // Resolve the support surface from the voxel's actual final
                        // world-space cube bounds. Do not assume local +Y remains world
                        // up: imported/parented Terrain may change basis. The visible
                        // block's highest final-world corner is the landing surface.
                        const voxelWorldCorners = [];
                        for (const cornerX of [-0.5, 0.5]) {
                            for (const cornerY of [-0.5, 0.5]) {
                                for (const cornerZ of [-0.5, 0.5]) {
                                    voxelWorldCorners.push(BABYLON.Vector3.TransformCoordinates(
                                        new BABYLON.Vector3(voxelX + cornerX, voxelY + cornerY, voxelZ + cornerZ),
                                        terrainWorldMatrix
                                    ));
                                }
                            }
                        }
                        const voxelWorldMinimumX = Math.min(...voxelWorldCorners.map(corner => corner.x));
                        const voxelWorldMaximumX = Math.max(...voxelWorldCorners.map(corner => corner.x));
                        const voxelWorldMinimumZ = Math.min(...voxelWorldCorners.map(corner => corner.z));
                        const voxelWorldMaximumZ = Math.max(...voxelWorldCorners.map(corner => corner.z));
                        if (Number(position.x) < voxelWorldMinimumX || Number(position.x) > voxelWorldMaximumX) continue;
                        if (Number(position.z) < voxelWorldMinimumZ || Number(position.z) > voxelWorldMaximumZ) continue;
                        const voxelWorldTopY = Math.max(...voxelWorldCorners.map(corner => corner.y));
                        const worldTopCenter = new BABYLON.Vector3(
                            (voxelWorldMinimumX + voxelWorldMaximumX) * 0.5,
                            voxelWorldTopY,
                            (voxelWorldMinimumZ + voxelWorldMaximumZ) * 0.5
                        );
                        const gap = feetY - voxelWorldTopY;
                        if (!nearestTerrainProbe || Math.abs(gap) < Math.abs(nearestTerrainProbe.gap)) {
                            nearestTerrainProbe = {
                                terrain: String(terrainInstance.id || terrainInstance.root?.name || ''),
                                playerWorld: { x: Number(position.x), y: Number(position.y), z: Number(position.z) },
                                feetY,
                                playerLocal: { x: Number(localPlayerPosition.x), y: Number(localPlayerPosition.y), z: Number(localPlayerPosition.z) },
                                voxel: { x: voxelX, y: voxelY, z: voxelZ },
                                voxelTopWorld: { x: Number(worldTopCenter.x), y: Number(worldTopCenter.y), z: Number(worldTopCenter.z) },
                                localUpInWorld: { x: Number(worldLocalUp.x), y: Number(worldLocalUp.y), z: Number(worldLocalUp.z) },
                                gap,
                                accepted: gap >= -penetrationLimit && gap <= gapLimit
                            };
                        }
                        if (gap < -penetrationLimit || gap > gapLimit) continue;
                        if (!best || worldTopCenter.y > best.y) {
                            best = {
                                supported: true,
                                y: worldTopCenter.y,
                                gap,
                                source: 'story-terrain-voxel-top'
                            };
                        }
                    }
                }

                this.lastTerrainGroundProbe = nearestTerrainProbe;
                this.lastTerrainCoordinateDiagnostics = terrainCoordinateDiagnostics;

                for (const center of this.roomCenters?.values?.() || []) {
                    if (Math.abs(Number(position.x) - Number(center.x)) > roomSize / 2) continue;
                    if (Math.abs(Number(position.z) - Number(center.z)) > roomSize / 2) continue;
                    const floorY = Number(center.y) + slabHeight / 2;
                    const gap = feetY - floorY;
                    if (gap < -penetrationLimit || gap > gapLimit) continue;
                    if (!best || floorY > best.y) {
                        best = { supported: true, y: floorY, gap, source: 'story-room-floor' };
                    }
                }
                return best;
            },
            SyncSpatialFromAuthoring() {
                // Map owns the editable room/connector placeholders. Test owns a baked
                // presentation of the same authored spatial records. Keep that baked
                // presentation resident and mutate it in place whenever Map placement
                // changes; a spatial edit must never require rebuilding the Test world.
                const refreshedRooms = CITestStoryWorld._authoredRooms(plan);
                const refreshedById = new Map(refreshedRooms.map(room => [String(room.id), room]));

                for (const [roomId, oldCenter] of this.roomCenters) {
                    const refreshedRoom = refreshedById.get(String(roomId));
                    if (!refreshedRoom) continue;
                    const nextCenter = worldPosition(refreshedRoom);
                    const delta = nextCenter.subtract(oldCenter);
                    if (delta.lengthSquared() > 1e-10) {
                        const prefix = `story-room-${roomId}-`;
                        for (const mesh of (this.scene.meshes || [])) {
                            if (!String(mesh?.name || '').startsWith(prefix)) continue;
                            mesh.position.addInPlace(delta);
                            mesh.computeWorldMatrix?.(true);
                            const body = mesh.physicsBody;
                            body?.setTargetTransform?.(mesh.getAbsolutePosition?.() || mesh.position, mesh.absoluteRotationQuaternion || mesh.rotationQuaternion);
                        }
                    }
                    oldCenter.copyFrom(nextCenter);
                }

                // Connector meshes are the baked counterpart of Map connector
                // placeholders. Reposition/rotate/resize the resident mesh from the
                // newly-authored endpoint centers; do not recreate the scene or loader.
                for (const mesh of (this.scene.meshes || [])) {
                    const md = mesh?.metadata || {};
                    const from = this.roomCenters.get(String(md.storyConnectionFrom || ''));
                    const to = this.roomCenters.get(String(md.storyConnectionTo || ''));
                    if (!from || !to) continue;
                    const delta = to.subtract(from);
                    const horizontal = Math.sqrt(delta.x * delta.x + delta.z * delta.z);
                    const mid = from.add(to).scale(.5);
                    const isVertical = Math.abs(delta.y) >= B * .1;
                    const length = isVertical
                        ? Math.sqrt(Math.max(B * 1.2, horizontal || B * 1.2) ** 2 + delta.y * delta.y)
                        : Math.max(B * .82, horizontal - roomSize + B * .55);
                    const baseDepth = Math.max(1e-6, Number(md.storyConnectionBaseDepth) || length);
                    mesh.position.set(mid.x, mid.y + (isVertical ? B * .15 : B * .02), mid.z);
                    mesh.rotation.y = Math.atan2(delta.x, delta.z);
                    mesh.rotation.x = isVertical ? -Math.atan2(delta.y, Math.max(B * 1.2, horizontal || B * 1.2)) : 0;
                    mesh.scaling.z = length / baseDepth;
                    mesh.computeWorldMatrix?.(true);
                    const body = mesh.physicsBody;
                    body?.setTargetTransform?.(mesh.getAbsolutePosition?.() || mesh.position, mesh.absoluteRotationQuaternion || mesh.rotationQuaternion);
                }

                this.authoredRooms.splice(0, this.authoredRooms.length, ...refreshedRooms);
                window.CIFPlayerRPG?.Log?.('info', 'Resident Test spatial presentation synchronized from Map', {
                    rooms: refreshedRooms.length,
                    connections: (this.map.connections || []).length
                });
            },
            CreativePlacementForMesh(mesh) {
                let node = mesh || null;
                while (node) {
                    if (node.metadata?.storyPlacementRoot) return node.metadata.storyPlacementRoot;
                    if (node.metadata?.storyAssignedContent === true && node.metadata?.authoredRecord) return node;
                    const terrain = (this.creativeTerrains || []).find(candidate => candidate?.root === node || candidate?.mesh === node);
                    if (terrain) return terrain.root;
                    node = node.parent || null;
                }
                return null;
            },
            CreativeSelectionData(placement = this.creativeAssetSelectionPlacement) {
                if (!placement) return null;
                placement.computeWorldMatrix?.(true);
                const scale = new BABYLON.Vector3(), rotation = new BABYLON.Quaternion(), position = new BABYLON.Vector3();
                placement.getWorldMatrix().decompose(scale, rotation, position);
                const euler = rotation.toEulerAngles();
                return {
                    name: String(placement.metadata?.recordId || placement.metadata?.terrainId || placement.name || 'Story asset'),
                    path: String(placement.metadata?.uci || placement.metadata?.cinterforgeAssetUCI || ''),
                    game: String(this.game || this.alias || ''),
                    dataset: String(placement.metadata?.dataset || (placement.metadata?.terrainId ? 'objects' : '')),
                    recordId: String(placement.metadata?.recordId || placement.metadata?.terrainId || ''),
                    position: {x:position.x,y:position.y,z:position.z},
                    rotationDegrees: {x:BABYLON.Tools.ToDegrees(euler.x),y:BABYLON.Tools.ToDegrees(euler.y),z:BABYLON.Tools.ToDegrees(euler.z)},
                    scale: {x:scale.x,y:scale.y,z:scale.z}
                };
            },
            CreativeAssetDataForRecord(recordId) {
                const wanted = String(recordId || '');
                if (!wanted) return null;
                for (const node of this.scene?.transformNodes || []) {
                    const placement = node?.metadata?.storyPlacementRoot || node;
                    if (String(placement?.metadata?.recordId || placement?.metadata?.terrainId || '') === wanted) {
                        return this.CreativeSelectionData(placement);
                    }
                }
                for (const terrain of this.creativeTerrains || []) {
                    const placement = terrain?.root;
                    if (String(placement?.metadata?.recordId || placement?.metadata?.terrainId || '') === wanted) {
                        return this.CreativeSelectionData(placement);
                    }
                }
                return null;
            },
            SelectCreativeAssetRecord(recordId) {
                const wanted = String(recordId || '');
                if (!wanted) return false;
                let found = null;
                for (const node of this.scene?.transformNodes || []) {
                    const placement = node?.metadata?.storyPlacementRoot || node;
                    if (String(placement?.metadata?.recordId || placement?.metadata?.terrainId || '') === wanted) { found = placement; break; }
                }
                if (!found) {
                    for (const terrain of this.creativeTerrains || []) {
                        const placement = terrain?.root;
                        if (String(placement?.metadata?.recordId || placement?.metadata?.terrainId || '') === wanted) { found = placement; break; }
                    }
                }
                if (!found) return false;
                this.creativeAssetSelectionPlacement = found;
                this.RefreshCreativeAssetSelection();
                return true;
            },
            RefreshCreativeAssetSelection() {
                const data = this.CreativeSelectionData();
                window.CIFPlayerRPG?.ShowCreativeAssetSelection?.(data);
                return data;
            },
            SelectCreativeAsset(clientX, clientY) {
                // Pointer-move already resolved the visible asset. Reuse that exact
                // placement on click instead of performing a second scene pick that can
                // disagree after hover/bounds state changes.
                if (this.creativeAssetHoverPlacement) {
                    this.creativeAssetSelectionPlacement = this.creativeAssetHoverPlacement;
                    this.RefreshCreativeAssetSelection();
                    console.info('[ifplayer-rpg] Story asset selected', this.CreativeSelectionData());
                    return true;
                }
                const canvas=this.scene?.getEngine?.()?.getRenderingCanvas?.(), camera=this.scene?.activeCamera, rect=canvas?.getBoundingClientRect?.();
                if(!canvas||!camera||!rect) return false;
                // Pick only meshes that resolve to an authored Story asset. Rooms,
                // floor/checker geometry, labels, and other world presentation may be
                // visually in front of an asset, but they do not own asset selection.
                // Terrain resolves through the same per-asset authority, so selecting a
                // Terrain asset never depends on the room/world pick order.
                const pick=this.scene.pick(
                    Number(clientX)-rect.left,
                    Number(clientY)-rect.top,
                    mesh=>mesh?.isPickable!==false&&mesh?.visibility!==0&&!!this.CreativePlacementForMesh(mesh),
                    false,
                    camera
                );
                const placement=pick?.hit?this.CreativePlacementForMesh(pick.pickedMesh):null;
                if(!placement){this.ClearCreativeAssetSelection();return false;}
                this.creativeAssetSelectionPlacement=placement;
                this.RefreshCreativeAssetSelection();
                return true;
            },
            ClearCreativeAssetSelection() {
                this.creativeAssetSelectionPlacement=null;
                window.CIFPlayerRPG?.ShowCreativeAssetSelection?.(null);
            },
            HasCreativeAssetSelection() { return !!this.creativeAssetSelectionPlacement; },
            MarkCreativeAssetTransformDirty(placement) {
                const terrain=(this.creativeTerrains||[]).find(candidate=>candidate?.root===placement);
                if(terrain){
                    window.CITestRuntime?.CommitPresentedNodeToAuthoredRestore?.(placement);
                    window.CIFMapTerrain?.StoreSettings?.();
                    window.CIFWorldStore?.markWorldDataDirty?.();
                    return;
                }
                const record=placement?.metadata?.authoredRecord;
                if(!record) return;
                const rotation=placement.rotationQuaternion || BABYLON.Quaternion.FromEulerVector(placement.rotation||BABYLON.Vector3.Zero());
                record.asset_transform={
                    position:[placement.position.x,placement.position.y,placement.position.z],
                    rotation:[rotation.x,rotation.y,rotation.z,rotation.w],
                    scale:[placement.scaling.x,placement.scaling.y,placement.scaling.z]
                };
                window.CIFWorldStore?.markWorldDataDirty?.();
            },
            ApplyCreativeAssetInspectorTransform(values) {
                const placement=this.creativeAssetSelectionPlacement;
                if(!placement||!values)return false;
                const worldPosition=new BABYLON.Vector3(Number(values.position?.x),Number(values.position?.y),Number(values.position?.z));
                const worldScale=new BABYLON.Vector3(Number(values.scale?.x),Number(values.scale?.y),Number(values.scale?.z));
                const worldRotation=BABYLON.Quaternion.FromEulerAngles(BABYLON.Tools.ToRadians(Number(values.rotationDegrees?.x)),BABYLON.Tools.ToRadians(Number(values.rotationDegrees?.y)),BABYLON.Tools.ToRadians(Number(values.rotationDegrees?.z)));
                if(![worldPosition.x,worldPosition.y,worldPosition.z,worldScale.x,worldScale.y,worldScale.z].every(Number.isFinite))return false;
                const parent=placement.parent;
                if(parent?.getWorldMatrix){
                    const inverse=parent.getWorldMatrix().clone();inverse.invert();
                    placement.position.copyFrom(BABYLON.Vector3.TransformCoordinates(worldPosition,inverse));
                    const ps=new BABYLON.Vector3(),pr=new BABYLON.Quaternion(),pp=new BABYLON.Vector3();parent.getWorldMatrix().decompose(ps,pr,pp);
                    placement.scaling.set(worldScale.x/(ps.x||1),worldScale.y/(ps.y||1),worldScale.z/(ps.z||1));
                    placement.rotationQuaternion=pr.conjugate().multiply(worldRotation).normalize();
                } else {placement.position.copyFrom(worldPosition);placement.scaling.copyFrom(worldScale);placement.rotationQuaternion=worldRotation;}
                placement.computeWorldMatrix?.(true);
                this.MarkCreativeAssetTransformDirty(placement);this.RefreshCreativeAssetSelection();return true;
            },
            DriveCreativeAsset(deltaSeconds, heldCodes) {
                const placement=this.creativeAssetSelectionPlacement;if(!placement||!(heldCodes instanceof Set))return false;
                const moveSpeed=4,turnSpeed=BABYLON.Tools.ToRadians(90),dt=Math.max(0,Number(deltaSeconds)||0);let changed=false;
                const movement=new BABYLON.Vector3((heldCodes.has('KeyL')?1:0)-(heldCodes.has('Period')?1:0),0,(heldCodes.has('KeyP')?1:0)-(heldCodes.has('Semicolon')?1:0));
                if(movement.lengthSquared()>0){movement.normalize().scaleInPlace(moveSpeed*dt);const parent=placement.parent;if(parent?.getWorldMatrix){const inv=parent.getWorldMatrix().clone();inv.invert();placement.position.addInPlace(BABYLON.Vector3.TransformNormal(movement,inv));}else placement.position.addInPlace(movement);changed=true;}
                const turn=(heldCodes.has('BracketRight')?1:0)-(heldCodes.has('BracketLeft')?1:0);if(turn){if(!placement.rotationQuaternion)placement.rotationQuaternion=BABYLON.Quaternion.FromEulerVector(placement.rotation||BABYLON.Vector3.Zero());placement.rotationQuaternion=BABYLON.Quaternion.RotationAxis(BABYLON.Axis.Y,turn*turnSpeed*dt).multiply(placement.rotationQuaternion).normalize();changed=true;}
                if(changed){placement.computeWorldMatrix?.(true);this.MarkCreativeAssetTransformDirty(placement);this.RefreshCreativeAssetSelection();}return changed;
            },
            ClearCreativeAssetHover() {
                const placement = this.creativeAssetHoverPlacement;
                if (placement && placement !== this.creativeAssetSelectionPlacement) {
                    for (const child of placement.getChildMeshes?.(false) || []) child.showBoundingBox = false;
                }
                this.creativeAssetHoverPlacement = null;
            },
            ClearCreativeHover() {
                this.creativeHover = null;
                if (this.creativeHoverBox) {
                    this.creativeHoverBox.setEnabled(false);
                }
                // Clearing a voxel/block hover must never change whether the Terrain
                // asset itself can be picked. Whole-asset selection and block editing
                // are separate interaction layers; Shift chooses the block layer.
            },
            UpdateCreativeHover(clientX = null, clientY = null, { blockEditing = false } = {}) {
                const canvas = this.scene?.getEngine?.()?.getRenderingCanvas?.();
                const camera = this.scene?.activeCamera;
                const rect = canvas?.getBoundingClientRect?.();
                if (!canvas || !camera || !rect) {
                    this.ClearCreativeHover();
                    this.ClearCreativeAssetHover?.();
                    return null;
                }

                const x = Number(clientX) - rect.left;
                const y = Number(clientY) - rect.top;

                // Asset hover and Terrain-block hover are parallel presentation layers.
                // Plain click still selects the whole asset; Shift still performs the block
                // edit. Showing the voxel target does not transfer ownership of the click.
                const assetPick = this.scene.pick(
                    x,
                    y,
                    mesh => mesh?.isPickable !== false && mesh?.visibility !== 0 && !!this.CreativePlacementForMesh(mesh),
                    false,
                    camera
                );
                const assetPlacement = assetPick?.hit ? this.CreativePlacementForMesh(assetPick.pickedMesh) : null;
                if (assetPlacement !== this.creativeAssetHoverPlacement) {
                    this.ClearCreativeAssetHover?.();
                    this.creativeAssetHoverPlacement = assetPlacement;
                    if (assetPlacement) {
                        for (const child of assetPlacement.getChildMeshes?.(false) || []) {
                            if (child.visibility !== 0) child.showBoundingBox = true;
                        }
                    }
                }

                const editableTerrains = (this.creativeTerrains || []).filter(terrain =>
                    terrain?.voxelTerrain && terrain?.mesh && Array.isArray(terrain.voxels)
                );
                if (!editableTerrains.length || !window.CIFMapTerrain?.PickBlock) {
                    this.ClearCreativeHover();
                    return assetPlacement;
                }

                const canvasRect = canvas.getBoundingClientRect?.();
                const hasPointerPosition = Number.isFinite(Number(clientX)) && Number.isFinite(Number(clientY));
                const pointerClientX = hasPointerPosition
                    ? Number(clientX)
                    : Number(canvasRect?.left || 0) + Number(canvasRect?.width || canvas.clientWidth || 1) / 2;
                const pointerClientY = hasPointerPosition
                    ? Number(clientY)
                    : Number(canvasRect?.top || 0) + Number(canvasRect?.height || canvas.clientHeight || 1) / 2;

                const hit = window.CIFMapTerrain.PickBlock(pointerClientX, pointerClientY, {
                    scene: this.scene,
                    canvas,
                    camera,
                    instances: editableTerrains,
                    ignoreSectionVisibility: true
                });
                if (!hit?.inst || !hit?.voxel) {
                    this.creativeHover = null;
                    this.creativeHoverBox?.setEnabled(false);
                    return assetPlacement;
                }

                this.creativeHover = {
                    terrain: hit.inst,
                    voxel: hit.voxel,
                    voxelIndex: hit.index,
                    direction: hit.dir || [0, 1, 0]
                };

                if (!this.creativeHoverBox) {
                    const BABYLON = window.CINTERFORGE_RPG_BABYLON || window.BABYLON;
                    this.creativeHoverBox = BABYLON.MeshBuilder.CreateBox(
                        `story-creative-hover-${this.storyId}`,
                        { size: 1.025 },
                        this.scene
                    );
                    const material = new BABYLON.StandardMaterial(
                        `story-creative-hover-material-${this.storyId}`,
                        this.scene
                    );
                    material.wireframe = true;
                    material.emissiveColor = new BABYLON.Color3(1, 1, 1);
                    material.disableLighting = true;
                    this.creativeHoverBox.material = material;
                    this.creativeHoverBox.isPickable = false;
                }

                this.creativeHoverBox.parent = hit.inst.root;
                this.creativeHoverBox.position.set(
                    Number(hit.voxel.x) || 0,
                    Number(hit.voxel.y) || 0,
                    Number(hit.voxel.z) || 0
                );
                this.creativeHoverBox.setEnabled(true);
                return blockEditing ? this.creativeHover : (assetPlacement || this.creativeHover);
            },

            RebuildTerrainPhysics(terrain) {
                // Creative edits must update collision without replacing, reparenting,
                // disabling, or otherwise mutating the visible Terrain mesh.  The Map/Test
                // picker owns that live mesh.  Physics instead gets its own invisible carrier
                // rebuilt from the Terrain's CURRENT world-space triangles.
                if (!terrain?.mesh) return;
                if (this.creativePhysicsRebuildTimer) {
                    clearTimeout(this.creativePhysicsRebuildTimer);
                }
                this.creativePhysicsRebuildTimer = setTimeout(() => {
                    this.creativePhysicsRebuildTimer = null;
                    const BABYLON = window.CINTERFORGE_RPG_BABYLON || window.BABYLON;
                    const terrainMesh = terrain.mesh;
                    if (!terrainMesh || !BABYLON?.PhysicsAggregate || !BABYLON?.PhysicsShapeType) return;

                    // A Terrain can already have collision from the shared-world physics
                    // bootstrap. Creative editing changes the canonical voxel mesh in place,
                    // so every collider that was built from the old triangles must be removed
                    // before a new carrier is created. Do not leave a stale Havok body on the
                    // visible Terrain mesh: that is exactly what makes a removed block remain
                    // physically solid.
                    const terrainRenderMeshes = new Set([
                        terrainMesh,
                        ...((terrain.meshes || []).filter(Boolean))
                    ]);

                    for (const renderMesh of terrainRenderMeshes) {
                        const previousAggregate = renderMesh.metadata?.cinterforgeTerrainPhysicsAggregate ||
                            renderMesh.metadata?.cinterforgeSharedPhysicsAggregate ||
                            null;
                        const previousCollisionMesh = renderMesh.metadata?.cinterforgeTerrainCollisionMesh || null;

                        if (previousAggregate) {
                            const physicsIndex = this.physics.indexOf(previousAggregate);
                            if (physicsIndex >= 0) {
                                this.physics.splice(physicsIndex, 1);
                            }
                            previousAggregate.dispose?.();
                        }

                        // Some shared-world collision was historically attached directly
                        // to the render mesh without retaining its PhysicsAggregate. Dispose
                        // that body as well so Creative edits cannot leave old triangles in
                        // Havok merely because the aggregate wrapper was not recorded.
                        if (renderMesh.physicsBody) {
                            renderMesh.physicsBody.dispose?.();
                        }

                        if (previousCollisionMesh) {
                            const meshIndex = this.meshes.indexOf(previousCollisionMesh);
                            if (meshIndex >= 0) {
                                this.meshes.splice(meshIndex, 1);
                            }
                            previousCollisionMesh.dispose?.(false, true);
                        }

                        if (renderMesh.metadata) {
                            renderMesh.metadata.cinterforgeTerrainPhysicsAggregate = null;
                            renderMesh.metadata.cinterforgeSharedPhysicsAggregate = null;
                            renderMesh.metadata.cinterforgeTerrainCollisionMesh = null;
                        }
                    }

                    terrainMesh.computeWorldMatrix?.(true);
                    const worldMatrix = terrainMesh.getWorldMatrix();
                    const sourcePositions = terrainMesh.getVerticesData(BABYLON.VertexBuffer.PositionKind) || [];
                    const sourceIndices = terrainMesh.getIndices?.() || [];
                    if (!sourcePositions.length || !sourceIndices.length) return;

                    const worldPositions = [];
                    for (let vertexOffset = 0; vertexOffset < sourcePositions.length; vertexOffset += 3) {
                        const localVertex = new BABYLON.Vector3(
                            sourcePositions[vertexOffset],
                            sourcePositions[vertexOffset + 1],
                            sourcePositions[vertexOffset + 2]
                        );
                        const worldVertex = BABYLON.Vector3.TransformCoordinates(localVertex, worldMatrix);
                        worldPositions.push(worldVertex.x, worldVertex.y, worldVertex.z);
                    }

                    const collisionIndices = Array.from(sourceIndices);
                    for (let triangleOffset = 0; triangleOffset < collisionIndices.length; triangleOffset += 3) {
                        const secondVertexIndex = collisionIndices[triangleOffset + 1];
                        collisionIndices[triangleOffset + 1] = collisionIndices[triangleOffset + 2];
                        collisionIndices[triangleOffset + 2] = secondVertexIndex;
                    }

                    const collisionMesh = new BABYLON.Mesh(
                        `story-terrain-live-collider-${String(terrain.id || terrainMesh.name || 'terrain')}`,
                        this.scene
                    );
                    const collisionVertexData = new BABYLON.VertexData();
                    collisionVertexData.positions = worldPositions;
                    collisionVertexData.indices = collisionIndices;
                    collisionVertexData.applyToMesh(collisionMesh, false);
                    collisionMesh.isVisible = false;
                    collisionMesh.visibility = 0;
                    collisionMesh.isPickable = false;
                    collisionMesh.metadata = {
                        storyWorld: this.storyId,
                        storyTerrainCollider: true,
                        regressionCollidable: true,
                        storyPhysicsShape: 'mesh'
                    };
                    collisionMesh.computeWorldMatrix?.(true);

                    const aggregate = new BABYLON.PhysicsAggregate(
                        collisionMesh,
                        BABYLON.PhysicsShapeType.MESH,
                        { mass: 0, friction: 0.9, restitution: 0 },
                        this.scene
                    );
                    this.meshes.push(collisionMesh);
                    this.physics.push(aggregate);
                    terrainMesh.metadata = {
                        ...(terrainMesh.metadata || {}),
                        cinterforgeTerrainPhysicsAggregate: aggregate,
                        cinterforgeTerrainCollisionMesh: collisionMesh
                    };
                    if (terrain === this.creativeTerrain) this.castlePhysics = aggregate;
                    console.info('[ifplayer-rpg] Terrain collision carrier rebuilt after Blockify edit', {
                        terrainId: String(terrain.id || terrain.uci || terrainMesh.name || ''),
                        vertices: terrainMesh.getTotalVertices?.() || 0
                    });
                }, 75);
            },
            EditCreativeHover(place, item) {
                const hit = this.creativeHover || this.UpdateCreativeHover();
                if (!hit) {
                    return false;
                }
                if (place && (!item || item.type !== 'block')) {
                    return false;
                }

                const terrain = hit.terrain;
                if (!terrain?.voxelTerrain || !Array.isArray(terrain.voxels)) {
                    return false;
                }
                const key = voxel => `${voxel.x | 0},${voxel.y | 0},${voxel.z | 0}`;
                if (place) {
                    const [dx, dy, dz] = hit.direction;
                    const voxel = {
                        x: (hit.voxel.x | 0) + dx,
                        y: (hit.voxel.y | 0) + dy,
                        z: (hit.voxel.z | 0) + dz,
                        r: item.r | 0,
                        g: item.g | 0,
                        b: item.b | 0,
                        palette_index: item.palette_index | 0,
                        samples: 1
                    };
                    if (terrain.voxels.some(existing => key(existing) === key(voxel))) {
                        return false;
                    }
                    terrain.voxels.push(voxel);
                } else {
                    const removeKey = key(hit.voxel);
                    const removeIndex = terrain.voxels.findIndex(voxel => key(voxel) === removeKey);
                    if (removeIndex < 0) {
                        return false;
                    }
                    terrain.voxels.splice(removeIndex, 1);
                }

                this.creativeHover = null;
                this.creativeHoverBox?.setEnabled(false);
                window.CIFMapTerrain?._geometry?.(terrain.mesh, terrain.voxels);
                window.CIFMapTerrain?._saveAsset?.(terrain)
                    .then(() => {
                        console.info('[ifplayer-rpg] canonical Terrain Blockify saved', {
                            terrainId: String(terrain.id || terrain.uci || terrain.mesh?.name || ''),
                            voxels: terrain.voxels.length
                        });
                    })
                    .catch(error => console.error('[ifplayer-rpg] creative terrain save failed', error));
                // A Creative terrain edit is an authored World change, even though
                // the Blockify bytes are published asynchronously to their canonical
                // Cloudflare asset. Mark the World dirty immediately so Save World is
                // visibly required and becomes the collaboration commit point.
                if (!window.CIFWorldStore?.markWorldDataDirty) {
                    throw new Error('[ifplayer-rpg] CIFWorldStore.markWorldDataDirty is unavailable');
                }
                window.CIFWorldStore.markWorldDataDirty();
                this.RebuildTerrainPhysics(terrain);
                return true;
            },
            Dispose() {
                if (this.creativePhysicsRebuildTimer) {
                    clearTimeout(this.creativePhysicsRebuildTimer);
                    this.creativePhysicsRebuildTimer = null;
                }
                for (const p of physics) {
                    try {
                        p.dispose?.();
                    }
                    catch (_) {
                    }
                }
                try {
                    root.dispose(false, true);
                }
                catch (_) {
                }
                if (window.CIFMapTerrain?.playInstances) {
                    CIFMapTerrain.playInstances = [];
                }
                if (CITestStoryWorld.current === world) {
                    CITestStoryWorld.current = null;
                }
                const storyKey = String(world.game || world.storyId || '').trim();
                if (storyKey && CITestStoryWorld.currentByStory.get(storyKey) === world) {
                    CITestStoryWorld.currentByStory.delete(storyKey);
                }
                if (storyKey && CITestStoryWorld.roomPresentationByStory.get(storyKey) === world) {
                    CITestStoryWorld.roomPresentationByStory.delete(storyKey);
                }
            }
        };
        const installedStoryKey = String(world.game || world.storyId || '').trim();
        if (roomsOnly) {
            if (installedStoryKey) {
                this.roomPresentationByStory.set(installedStoryKey, world);
            }
        } else {
            this.current = world;
            if (installedStoryKey) {
                this.currentByStory.set(installedStoryKey, world);
            }
            window.CINTERFORGE_RPG_STORY_WORLD = world;
        }
        window.CIFPlayerRPG?.Log?.('info', 'Data-driven story world installed', {
            storyId, rooms: map.rooms.length, connections: (map.connections || []).length, layers: maxLayer - minLayer + 1, groundLayer, entryRoom: entryRoom.name, movedBoundaryWalls, castleBounds, platformExtension: {
                minX: extensionMinX, maxX: extensionMaxX, minZ: extensionMinZ, maxZ: extensionMaxZ
            }
        });
        return world;
    }
}
window.CITestStoryWorld = CITestStoryWorld;
