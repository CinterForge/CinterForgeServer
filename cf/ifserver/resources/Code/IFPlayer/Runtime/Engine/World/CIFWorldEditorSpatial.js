/*
 * CINTERFORGE MODULE PURPOSE
 * Spatial editing, grid/world transforms, groups, collisions, undo, and Babylon spatial synchronization.
 *
 * Extracted from CIFWorldStore without changing method bodies. This split is
 * ownership-only: spatial mechanics, world persistence/data, and room-browser
 * presentation now have separate class owners.
 */
class CIFWorldGridAuthority {
    static activeRooms() {
        const hostedGames = new Set(CIFWorldStore.storyEntries().map(([game]) => String(game)));
        const activeGame = String(activeGameKey() || '');
        return Object.values((unifiedSpatialScene && unifiedSpatialScene.rooms) || {}).filter(room => {
        if (!room) {
        return false;
        }
        const game = String(room.game || '');
        if (ifplayerFrobozzMode()) {
        return !hostedGames.size || !game || hostedGames.has(game);
        }
        return !activeGame || !game || game === activeGame;
        });
    }
    static deriveCellSize(worldPositions) {
        const deltas = [];
        for (const axis of [0, 2]) {
            const values = [...new Set(worldPositions.map(position => Number(position[axis])).filter(Number.isFinite))]
            .sort((left, right) => left - right);
            for (let index = 1; index < values.length; index++) {
                const delta = Math.abs(values[index] - values[index - 1]);
                if (delta > 0.001) {
                    deltas.push(delta);
                }
            }
        }
        return deltas.length ? Math.max(1, Math.round(Math.min(...deltas))) : 16;
    }
    static maximumResidual(worldPositions, cellSize, originXZ) {
        let maximum = 0;
        for (const position of worldPositions) {
            const gridX = Math.round((Number(position[0]) - originXZ[0]) / cellSize);
            const gridZ = Math.round((Number(position[2]) - originXZ[1]) / cellSize);
            maximum = Math.max(
            maximum,
            Math.abs(Number(position[0]) - (originXZ[0] + gridX * cellSize)),
            Math.abs(Number(position[2]) - (originXZ[1] + gridZ * cellSize))
            );
        }
        return maximum;
    }
    static terrainLattice() {
        if (!window.CIFMapTerrain || !Array.isArray(CIFMapTerrain.instances)) {
            return null;
        }

        const terrain = CIFMapTerrain.instances.find(instance =>
            instance &&
            instance.voxelTerrain &&
            instance.root &&
            Array.isArray(instance.voxels) &&
            instance.voxels.length
        );
        if (!terrain || !window.BABYLON) {
            return null;
        }

        terrain.root.computeWorldMatrix?.(true);
        const matrix = terrain.root.getWorldMatrix?.();
        if (!matrix) {
            return null;
        }

        const blockCenter = BABYLON.Vector3.TransformCoordinates(
            BABYLON.Vector3.Zero(),
            matrix
        );
        const localX = BABYLON.Vector3.TransformCoordinates(
            new BABYLON.Vector3(1, 0, 0),
            matrix
        ).subtract(blockCenter);
        const localZ = BABYLON.Vector3.TransformCoordinates(
            new BABYLON.Vector3(0, 0, 1),
            matrix
        ).subtract(blockCenter);

        const xStep = Math.hypot(localX.x, localX.z);
        const zStep = Math.hypot(localZ.x, localZ.z);
        if (!(xStep > 0.0001) || !(zStep > 0.0001)) {
            return null;
        }

        const cellSize = (xStep + zStep) * 0.5;
        const uniformResidual = Math.abs(xStep - zStep);
        if (uniformResidual > cellSize * 0.001) {
            console.error('[if-block-lattice] Terrain blocks are not uniformly scaled', {
                terrain: terrain.id,
                xStep,
                zStep
            });
            return null;
        }

        /*
         * The current Map grid is axis-aligned in world X/Z. A voxel Terrain may be
         * rotated by any multiple of 90 degrees and still shares that lattice; an
         * arbitrary yaw does not. Never pretend those coordinate systems match.
         */
        const axisTolerance = 0.001;
        const xAxisAligned =
            Math.abs(localX.x) <= cellSize * axisTolerance ||
            Math.abs(localX.z) <= cellSize * axisTolerance;
        const zAxisAligned =
            Math.abs(localZ.x) <= cellSize * axisTolerance ||
            Math.abs(localZ.z) <= cellSize * axisTolerance;
        if (!xAxisAligned || !zAxisAligned) {
            console.error('[if-block-lattice] Terrain block lattice is not axis-aligned', {
                terrain: terrain.id,
                localX: [localX.x, localX.z],
                localZ: [localZ.x, localZ.z]
            });
            return null;
        }

        return {
            cell: cellSize,
            origin: [blockCenter.x, blockCenter.z],
            terrainId: String(terrain.id || '')
        };
    }

    static resolve() {
        const scene = unifiedSpatialScene || {};
        const coordinateSystem = scene.coordinateSystem || {};
        const rooms = CIFWorldGridAuthority.activeRooms();
        const worldPositions = rooms.map(room => {
        const xyz = Array.isArray(room && room.localXYZ)
        ? room.localXYZ.map(value => Math.round(Number(value) || 0))
        : [0, 0, 0];
        for (const groupId of CIFWorldEditorSpatial.spatialApplicableGroupIds(room)) {
        const group = unifiedSpatialScene && unifiedSpatialScene.groups && unifiedSpatialScene.groups[groupId];
        const offset = group && Array.isArray(group.offset)
        ? group.offset.map(value => Math.round(Number(value) || 0))
        : [0, 0, 0];
        xyz[0] += offset[0];
        xyz[1] += offset[1];
        xyz[2] += offset[2];
        }
        return xyz.map(value => Math.round(value));
        });
        const configuredCellSize = Number(coordinateSystem.checkerCellSize);
        const configuredOrigin = Array.isArray(coordinateSystem.checkerCellCenterOriginXZ) && coordinateSystem.checkerCellCenterOriginXZ.length >= 2
            ? coordinateSystem.checkerCellCenterOriginXZ.map(Number)
            : null;
        const derivedCellSize = CIFWorldGridAuthority.deriveCellSize(worldPositions);
        const firstPosition = worldPositions[0] || [derivedCellSize / 2, 0, derivedCellSize / 2];
        const terrainLattice = CIFWorldGridAuthority.terrainLattice();

        let cellSize = terrainLattice
            ? terrainLattice.cell
            : (Number.isFinite(configuredCellSize) && configuredCellSize > 0
                ? configuredCellSize
                : derivedCellSize);
        let originXZ = terrainLattice
            ? terrainLattice.origin
            : (configuredOrigin || [Number(firstPosition[0]) || 0, Number(firstPosition[2]) || 0]);

        const configuredResidual = worldPositions.length
            ? CIFWorldGridAuthority.maximumResidual(worldPositions, cellSize, originXZ)
            : 0;
        if (!terrainLattice && worldPositions.length && configuredResidual > cellSize * 0.1) {
            cellSize = derivedCellSize;
            originXZ = [Number(firstPosition[0]) || 0, Number(firstPosition[2]) || 0];
        }
        const configuredLevels = Array.isArray(coordinateSystem.sharedFloorLevels)
            ? coordinateSystem.sharedFloorLevels.map(Number).filter(Number.isFinite)
            : [];
        const authoredMapLevels = (!ifplayerFrobozzMode()
            && typeof mapLayerLevels !== 'undefined'
            && Array.isArray(mapLayerLevels))
            ? mapLayerLevels.map(Number).filter(Number.isFinite)
            : [];
        const derivedLevels = [...new Set(worldPositions.map(position => Number(position[1])).filter(Number.isFinite))]
            .sort((left, right) => right - left);

        /* The authored Map floor model is authoritative while editing one story.
           sharedFloorLevels is persisted coordinate metadata and can legitimately lag
           immediately after the user adds/removes a floor.  Using the stale copy here
           made the World Browser report the old floor ordinals and disabled Floor (Y)
           up even though an authored floor existed above the selected room. */
        const levels = authoredMapLevels.length
            ? [...authoredMapLevels]
            : (configuredLevels.length ? configuredLevels : (derivedLevels.length ? derivedLevels : [0]));
        if (unifiedSpatialScene) {
            unifiedSpatialScene.coordinateSystem = unifiedSpatialScene.coordinateSystem || {};
            const stable = unifiedSpatialScene.coordinateSystem;
            stable.checkerCellSize = Math.max(1, Math.round(cellSize));
            stable.checkerCellCenterOriginXZ = [Number(originXZ[0]) || 0, Number(originXZ[1]) || 0];
            if (authoredMapLevels.length) {
                stable.sharedFloorLevels = [...levels];
            }
            else if (!(Array.isArray(stable.sharedFloorLevels) && stable.sharedFloorLevels.length)) {
                stable.sharedFloorLevels = [...levels];
            }
        }
        return {
            cell: Math.max(1, Math.round(cellSize)),
            origin: [Number(originXZ[0]) || 0, Number(originXZ[1]) || 0],
            levels: [...levels]
        }
        ;
    }
    static nearestFloorIndex(worldY, spec = null) {
        const grid = spec || CIFWorldGridAuthority.resolve();
        let nearestIndex = 0;
        let nearestDistance = Infinity;
        grid.levels.forEach((floorY, index) => {
        const distance = Math.abs(Number(worldY) - Number(floorY));
        if (distance < nearestDistance) {
        nearestDistance = distance;
        nearestIndex = index;
        }
        });
        return nearestIndex;
    }
    static worldToGrid(worldXYZ, spec = null) {
        const grid = spec || CIFWorldGridAuthority.resolve();
        const world = Array.isArray(worldXYZ) ? worldXYZ : [0, 0, 0];
        return [
        Math.round((Number(world[0]) - grid.origin[0]) / grid.cell),
        CIFWorldGridAuthority.nearestFloorIndex(world[1], grid) + 1,
        Math.round((Number(world[2]) - grid.origin[1]) / grid.cell)
        ];
    }
    static gridToWorld(gridXYZ, spec = null) {
        const grid = spec || CIFWorldGridAuthority.resolve();
        const position = Array.isArray(gridXYZ) ? gridXYZ : [0, 1, 0];
        const floorIndex = Math.max(0, Math.min(grid.levels.length - 1, Math.round(Number(position[1]) || 1) - 1));
        return [
        grid.origin[0] + Math.round(Number(position[0]) || 0) * grid.cell,
        grid.levels[floorIndex],
        grid.origin[1] + Math.round(Number(position[2]) || 0) * grid.cell
        ];
    }
    static worldXZToGrid(worldX, worldZ, spec = null) {
        const grid = spec || CIFWorldGridAuthority.resolve();
        return [
        Math.round((Number(worldX) - grid.origin[0]) / grid.cell),
        Math.round((Number(worldZ) - grid.origin[1]) / grid.cell)
        ];
    }
    static gridXZToWorld(gridX, gridZ, spec = null) {
        const grid = spec || CIFWorldGridAuthority.resolve();
        return [
        grid.origin[0] + Math.round(Number(gridX) || 0) * grid.cell,
        grid.origin[1] + Math.round(Number(gridZ) || 0) * grid.cell
        ];
    }
    static gridXZCenterToWorld(gridX, gridZ, spec = null) {
        const grid = spec || CIFWorldGridAuthority.resolve();
        return [
        grid.origin[0] + (Number(gridX) || 0) * grid.cell,
        grid.origin[1] + (Number(gridZ) || 0) * grid.cell
        ];
    }
}
class CIFWorldEditorSpatial {
    static allSpatialGroupId(game) {
        return `${ALL_SPATIAL_GROUP_PREFIX}${String(game||'').toLowerCase()}`;
    }
    static isAllSpatialGroup(groupOrId) {
        const id = typeof groupOrId === 'string'
            ? groupOrId
            : String((groupOrId && groupOrId.id) || '');
        return id.startsWith(ALL_SPATIAL_GROUP_PREFIX);
    }
    /** Return true only for groups created by the user in the Rooms editor. */
    static isUserSpatialGroup(group) {
        if (!group || isAllSpatialGroup(group)) {
            return false;
        }
        if (group.userDefined === true || String(group.system || '') === 'user') {
            return true;
        }
        if (group.system) {
            return false;
        }
        // Backward compatibility for user groups created before they carried an
        // explicit marker. The checked-in authored groups are the per-game
        // above/below groups; any other unmarked group is editor-created.
        const id = String(group.id || '');
        const authoredGame = String(group.game || '').trim();
        if (authoredGame && (id === `${authoredGame}-above` || id === `${authoredGame}-below`)) {
            return false;
        }
        return !/-(above|below)$/.test(id);
    }
    /** Serialize a Rooms-panel drag payload in a Safari-compatible form. */
    static setSpatialDragPayload(event, payload) {
        if (!event || !event.dataTransfer) {
            return;
        }
        const body = payload || {};
        const text = JSON.stringify(body);
        window.CINTERFORGE_IF_SPATIAL_DRAG = body;
        try {
            event.dataTransfer.setData('application/x-cinterforge-spatial-rooms', text);
        }
        catch (_err) {
        }
        try {
            event.dataTransfer.setData('text/plain', text);
        }
        catch (_err) {
        }
        event.dataTransfer.effectAllowed='copyMove';
    }
    /** Read a Rooms-panel drag payload. */
    static spatialDragPayload(event) {
        let text = '';
        if (event && event.dataTransfer) {
            try {
                text = event.dataTransfer.getData('application/x-cinterforge-spatial-rooms')
                    || event.dataTransfer.getData('text/plain')
                    || '';
            }
            catch (_err) {
            }
            try {
                const body = JSON.parse(text);
                if (body && Array.isArray(body.roomIds)) {
                    return body;
                }
            }
            catch (_err) {
            }
        }
        // Safari may expose an empty DataTransfer payload during dragover/drop.
        // Keep the in-process payload authoritative until the drop completes.
        const fallback = window.CINTERFORGE_IF_SPATIAL_DRAG;
        return fallback && Array.isArray(fallback.roomIds) ? fallback : null;
    }
    /** Resolve the currently hovered user-group drop target. */
    static spatialDropTargetGroup(event) {
        const direct = event && event.target && typeof event.target.closest === 'function'
        ? event.target.closest('[data-spatial-user-group-id]')
        : null;
        const id = direct ? String(direct.dataset.spatialUserGroupId || '') : '';
        return id && unifiedSpatialScene && unifiedSpatialScene.groups ? unifiedSpatialScene.groups[id] : null;
    }
    /** Commit the active drag to a user group by id. Returns true only when membership changed. */
    static commitSpatialGroupDrop(groupId, event) {
        const id = String(groupId || '');
        const group = id && unifiedSpatialScene && unifiedSpatialScene.groups
            ? unifiedSpatialScene.groups[id]
            : null;
        const payload = CIFWorldEditorSpatial.spatialDragPayload(event);
        console.error('[IFPlayer DnD] commit', {
            targetGroupId: id,
            kind: String((payload && payload.kind) || ''),
            sourceGroupId: String((payload && payload.groupId) || ''),
            roomIds: (payload && payload.roomIds) || [],
            eventType: String((event && event.type) || '')
        });
        if(!CIFWorldEditorSpatial.isUserSpatialGroup(group)||!payload) {
            console.error('[IFPlayer DnD] commit rejected', {targetGroupId:id, userGroup:CIFWorldEditorSpatial.isUserSpatialGroup(group), hasPayload:!!payload});
            return false;
        }
        const changed = CIFWorldEditorSpatial.applySpatialGroupDrop(group, payload);
        console.error('[IFPlayer DnD] commit result', {targetGroupId:id, changed});
        window.CINTERFORGE_IF_SPATIAL_DRAG_HANDLED=true;
        window.CINTERFORGE_IF_SPATIAL_DRAG_TARGET_ID='';
        window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_VALID_TARGET_ID='';
        window.CINTERFORGE_IF_SPATIAL_DRAG=null;
        if (changed) {
            CIFRoomBrowser.renderRoomBrowser();
        }
        return changed;
    }
    /** Drop rooms onto a user-defined group. All sources copy membership except user-group -> user-group, which moves it. */
    static applySpatialGroupDrop(targetGroup, payload) {
        if (!CIFWorldEditorSpatial.isUserSpatialGroup(targetGroup) || !payload || !unifiedSpatialScene) {
            return false;
        }
        const rooms = unifiedSpatialScene.rooms || {};
        const groups = unifiedSpatialScene.groups || {};
        const requestedRoomIds = [...new Set((payload.roomIds || []).map(String))];
        const targetGame = String(targetGroup.game || '');
        const ids = requestedRoomIds.filter(roomId => {
            const room = rooms[roomId];
            if (!room) {
                return false;
            }
            return !targetGame || String(room.game || '') === targetGame;
        });
        if (!ids.length) {
            console.error('[IFPlayer DnD] no eligible rooms for target', {targetGroupId:String(targetGroup.id||''), payload});
            return false;
        }
        const sourceGroup = payload.groupId
            ? groups[String(payload.groupId)]
            : null;
        const moveFromUser = String(payload.kind || '') === 'user-group'
            && CIFWorldEditorSpatial.isUserSpatialGroup(sourceGroup)
            && String(sourceGroup.id) !== String(targetGroup.id);
        const roomNounSuffix = ids.length === 1 ? '' : 's';
        const targetName = targetGroup.name || targetGroup.id;
        const undoLabel = moveFromUser
            ? `Move ${ids.length} room${roomNounSuffix} to ${targetName}`
            : `Add ${ids.length} room${roomNounSuffix} to ${targetName}`;
        CIFWorldEditorSpatial.beginSpatialUndo(undoLabel);
        let changed = false;
        for(const id of ids) {
            const room = rooms[id];
            const memberships = [...new Set((room.groups || []).map(String))];
            const worldBefore=spatialWorldXYZ(room);
            let next = memberships;
            if (moveFromUser) {
                next = next.filter(groupId => groupId !== String(sourceGroup.id));
            }
            if (!next.includes(String(targetGroup.id))) {
                next.push(String(targetGroup.id));
            }
            if(next.length!==memberships.length || next.some((gid,i)=>gid!==memberships[i])) {
                room.groups = next;
                // Grouping is organizational. Do not make a room jump merely
                // because it was copied/moved between groups with nonzero offsets.
                const accumulated = [0, 0, 0];
                for(const gid of spatialApplicableGroupIds(room)) {
                    const group = groups[gid];
                    const offset = group && Array.isArray(group.offset)
                        ? group.offset
                        : [0, 0, 0];
                    for (let axis = 0; axis < 3; axis++) {
                        accumulated[axis] += Math.round(Number(offset[axis]) || 0);
                    }
                }
                room.localXYZ = worldBefore.map((value, axis) =>
                    Math.round(Number(value) || 0) - accumulated[axis]
                );
                refreshSpatialRoomGridMetadata(room);
                changed = true;
                applySpatialRoomToBabylon(room,false);
            }
        }
        if(!changed) {
            console.error('[IFPlayer DnD] membership unchanged', {
                targetGroupId: String(targetGroup.id || ''),
                targetName: String(targetGroup.name || ''),
                roomIds: ids,
                memberships: ids.map(roomId => ({
                    id: roomId,
                    groups: (rooms[roomId] && rooms[roomId].groups) || []
                })),
                moveFromUser
            });
            return false;
        }
        console.error('[IFPlayer DnD] membership changed', {
            targetGroupId: String(targetGroup.id || ''),
            targetName: String(targetGroup.name || ''),
            roomIds: ids,
            memberships: ids.map(roomId => ({
                id: roomId,
                groups: (rooms[roomId] && rooms[roomId].groups) || []
            })),
            moveFromUser
        });
        rebuildSpatialConnections();
        markSpatialDirty();
        const actionVerb = moveFromUser ? 'Moved' : 'Added';
        setLiveIndicator(`${actionVerb} ${ids.length} room${roomNounSuffix} to ${targetName}`);
        return true;
    }
    static spatialApplicableGroupIds(room) {
        const ids = new Set((room && room.groups) || []);
        const allId = CIFWorldEditorSpatial.allSpatialGroupId(room && room.game);
        if (unifiedSpatialScene && unifiedSpatialScene.groups && unifiedSpatialScene.groups[allId]) {
            ids.add(allId);
        }
        return [...ids];
    }
    static spatialWorldXYZ(room) {
        const game = String(room?.game || room?.story || activeGameKey() || '').trim();
        if (!ifplayerFrobozzMode()) {
            const canonical = window.CIFWorld?.Room?.(game, room?.canonical_room_id || room?.id);
            if (canonical && window.CIFWorld?.WorldXYZ) {
                return window.CIFWorld.WorldXYZ(game, canonical).map(value =>
                    Number(value) || 0
                );
            }
        }
        const xyz = Array.isArray(room && room.localXYZ)
            ? room.localXYZ.map(value => Number(value) || 0)
            : [0, 0, 0];
        for (const gid of spatialApplicableGroupIds(room)) {
            const group = unifiedSpatialScene && unifiedSpatialScene.groups && unifiedSpatialScene.groups[gid];
            const off = group && Array.isArray(group.offset) ? group.offset.map(v => Number(v) || 0) : [0,0,0];
            xyz[0] += off[0];
            xyz[1] += off[1];
            xyz[2] += off[2];
        }
        return xyz.map(value => Number(value) || 0);
    }
    static alignRoomsToTerrainBlockLattice() {
        const terrainLattice = CIFWorldGridAuthority.terrainLattice();
        if (!terrainLattice) {
            return false;
        }

        const spec = CIFWorldGridAuthority.resolve();
        const rooms = CIFWorldGridAuthority.activeRooms();
        let changed = 0;

        for (const room of rooms) {
            const worldBefore = CIFWorldEditorSpatial.spatialWorldXYZ(room);
            const gridX = Math.round((worldBefore[0] - spec.origin[0]) / spec.cell);
            const gridZ = Math.round((worldBefore[2] - spec.origin[1]) / spec.cell);
            const snappedX = spec.origin[0] + gridX * spec.cell;
            const snappedZ = spec.origin[1] + gridZ * spec.cell;

            if (
                Math.abs(snappedX - worldBefore[0]) < 0.0001 &&
                Math.abs(snappedZ - worldBefore[2]) < 0.0001
            ) {
                CIFWorldEditorSpatial.refreshSpatialRoomGridMetadata(room);
                continue;
            }

            const groupOffset = CIFWorldEditorSpatial.spatialGroupOffsetXYZ(room);
            room.localXYZ[0] = snappedX - groupOffset[0];
            room.localXYZ[2] = snappedZ - groupOffset[2];

            const game = String(room.game || room.story || activeGameKey() || '').trim();
            const canonical = window.CIFWorld?.Room?.(
                game,
                room.canonical_room_id || room.id
            );
            if (canonical && canonical !== room) {
                canonical.localXYZ = Array.isArray(canonical.localXYZ)
                    ? canonical.localXYZ
                    : [0, 0, 0];
                canonical.localXYZ[0] = room.localXYZ[0];
                canonical.localXYZ[2] = room.localXYZ[2];
            }

            CIFWorldEditorSpatial.refreshSpatialRoomGridMetadata(room);
            CIFWorldEditorSpatial.applySpatialRoomToBabylon(room, false);
            changed++;
        }

        /*
         * The authored room coordinate and the rendered Babylon room root must end
         * on the SAME Terrain lattice.  A room can be parented beneath presentation
         * transforms, so validating only room.localXYZ is insufficient: a perfectly
         * quantized authored value can still render between block/checker cells.
         *
         * Verify the final absolute X/Z after the authored update and, when needed,
         * make that rendered lattice position authoritative for the room's authored
         * X/Z as well.  This keeps all three representations coincident:
         * Terrain blocks, checker cells, and room anchors.
         */
        let renderedCorrections = 0;
        for (const room of rooms) {
            const game = String(room.game || room.story || activeGameKey() || '').trim();
            const roomKey = CIFWorldEditorSpatial.spatialRoomBabylonKey(room);
            const canonicalRoomId = String(room.canonical_room_id || room.id || '');
            const candidates = [
                roomKey,
                canonicalRoomId,
                game && roomKey ? `${game}:${roomKey}` : '',
                game && canonicalRoomId ? `${game}:${canonicalRoomId}` : ''
            ].filter(Boolean);

            let node = null;
            for (const key of candidates) {
                node = babylonRoomNodes.get(String(key)) || null;
                if (node) {
                    break;
                }
            }
            if (!node) {
                continue;
            }

            node.computeWorldMatrix && node.computeWorldMatrix(true);
            const rendered = node.getAbsolutePosition
                ? node.getAbsolutePosition().clone()
                : node.position.clone();
            const renderedGridX = Math.round((rendered.x - spec.origin[0]) / spec.cell);
            const renderedGridZ = Math.round((rendered.z - spec.origin[1]) / spec.cell);
            const renderedSnappedX = spec.origin[0] + renderedGridX * spec.cell;
            const renderedSnappedZ = spec.origin[1] + renderedGridZ * spec.cell;

            if (
                Math.abs(renderedSnappedX - rendered.x) < 0.0001 &&
                Math.abs(renderedSnappedZ - rendered.z) < 0.0001
            ) {
                continue;
            }

            const snappedRendered = rendered.clone();
            snappedRendered.x = renderedSnappedX;
            snappedRendered.z = renderedSnappedZ;
            if (node.setAbsolutePosition) {
                node.setAbsolutePosition(snappedRendered);
            }
            else {
                node.position.x = renderedSnappedX;
                node.position.z = renderedSnappedZ;
            }
            node.computeWorldMatrix && node.computeWorldMatrix(true);

            const groupOffset = CIFWorldEditorSpatial.spatialGroupOffsetXYZ(room);
            room.localXYZ = Array.isArray(room.localXYZ) ? room.localXYZ : [0, 0, 0];
            room.localXYZ[0] = renderedSnappedX - groupOffset[0];
            room.localXYZ[2] = renderedSnappedZ - groupOffset[2];

            const canonical = window.CIFWorld?.Room?.(game, canonicalRoomId);
            if (canonical && canonical !== room) {
                canonical.localXYZ = Array.isArray(canonical.localXYZ)
                    ? canonical.localXYZ
                    : [0, 0, 0];
                canonical.localXYZ[0] = room.localXYZ[0];
                canonical.localXYZ[2] = room.localXYZ[2];
            }

            CIFWorldEditorSpatial.refreshSpatialRoomGridMetadata(room);
            renderedCorrections++;
        }

        if (renderedCorrections) {
            CIFWorldEditorSpatial.rebuildSpatialConnections();
        }

        console.info('[if-block-lattice] aligned Map grid and rooms to Terrain blocks', {
            terrain: terrainLattice.terrainId,
            cell: spec.cell,
            origin: spec.origin,
            rooms: rooms.length,
            snappedRooms: changed,
            renderedCorrections
        });
        return true;
    }

    static spatialGridSpec() {
        return CIFWorldGridAuthority.resolve();
    }
    static spatialWorldToGridXYZ(worldXYZ, spec = null) {
        return CIFWorldGridAuthority.worldToGrid(worldXYZ, spec);
    }
    static spatialGridToWorldXYZ(gridXYZ, spec = null) {
        return CIFWorldGridAuthority.gridToWorld(gridXYZ, spec);
    }
    static spatialWorldXZToGrid(worldX, worldZ, spec = null) {
        return CIFWorldGridAuthority.worldXZToGrid(worldX, worldZ, spec);
    }
    static spatialGridXZToWorld(gridX, gridZ, spec = null) {
        return CIFWorldGridAuthority.gridXZToWorld(gridX, gridZ, spec);
    }
    static spatialGridXZCenterToWorld(gridX, gridZ, spec = null) {
        return CIFWorldGridAuthority.gridXZCenterToWorld(gridX, gridZ, spec);
    }
    static spatialGridXYZ(room, spec = null) {
        return CIFWorldGridAuthority.worldToGrid(CIFWorldEditorSpatial.spatialWorldXYZ(room), spec);
    }
    static spatialGroupOffsetXYZ(room) {
        const out = [0, 0, 0];
        for(const gid of spatialApplicableGroupIds(room)) {
            const group = unifiedSpatialScene
                && unifiedSpatialScene.groups
                && unifiedSpatialScene.groups[gid];
            const offset = group && Array.isArray(group.offset) ? group.offset : [0, 0, 0];
            for (let axis = 0; axis < 3; axis++) {
                out[axis] += Math.round(Number(offset[axis]) || 0);
            }
        }
        return out;
    }
    static setRoomFromGridAxis(room, axis, value) {
        if (![0, 1, 2].includes(axis)) {
            throw new Error(`Unsupported spatial grid axis: ${axis}`);
        }
        const spec = CIFWorldGridAuthority.resolve();
        const groupOffset = CIFWorldEditorSpatial.spatialGroupOffsetXYZ(room);
        const currentWorld = CIFWorldEditorSpatial.spatialWorldXYZ(room).slice();
        const currentGrid = CIFWorldGridAuthority.worldToGrid(currentWorld, spec);
        const requestedGridValue = Math.round(Number(value) || 0);
        room.__spatialWorldBeforeEdit = currentWorld.slice();
        if (axis === 1) {
            currentGrid[1] = requestedGridValue;
            const targetWorld = CIFWorldGridAuthority.gridToWorld(currentGrid, spec);
            room.localXYZ[1] = Math.round(targetWorld[1] - groupOffset[1]);
            room.floorIndex = Math.max(0, Math.min(spec.levels.length - 1, currentGrid[1] - 1));
            room.floorY = spec.levels[room.floorIndex];
        }
        else {
            currentGrid[axis] = requestedGridValue;
            const targetWorld = CIFWorldGridAuthority.gridToWorld(currentGrid, spec);
            room.localXYZ[axis] = targetWorld[axis] - groupOffset[axis];
        }
        const resultingGrid = CIFWorldGridAuthority.worldToGrid(CIFWorldEditorSpatial.spatialWorldXYZ(room), spec);
        room.checkerCell = [resultingGrid[0], resultingGrid[2]];
    }
    static setRoomFromWorldAxis(room, axis, value) {
        const groupOffset = CIFWorldEditorSpatial.spatialGroupOffsetXYZ(room);
        room.localXYZ[axis] = Math.round(Number(value) || 0) - groupOffset[axis];
    }
    static spatialGroupGridXYZ(group) {
        const spec = CIFWorldEditorSpatial.spatialGridSpec();
        const offset = Array.isArray(group && group.offset) ? group.offset : [0, 0, 0];
        const firstFloor = spec.levels[0] ?? 0;
        const secondFloor = spec.levels[1] ?? firstFloor;
        const floorStep = Math.abs(secondFloor - firstFloor) || 28;
        return [
            Math.round((Number(offset[0]) || 0) / spec.cell),
            Math.round((Number(offset[1]) || 0) / floorStep),
            Math.round((Number(offset[2]) || 0) / spec.cell)
        ];
    }
    static spatialGroupWorldXYZ(group) {
        const offset = Array.isArray(group && group.offset) ? group.offset : [0, 0, 0];
        return offset.map(value => Math.round(Number(value) || 0));
    }
    static setGroupFromGridAxis(group,axis,value) {
        const spec = CIFWorldEditorSpatial.spatialGridSpec();
        const firstFloor = spec.levels[0] ?? 0;
        const secondFloor = spec.levels[1] ?? firstFloor;
        const floorStep = Math.abs(secondFloor - firstFloor) || 28;
        const grid = CIFWorldEditorSpatial.spatialGroupGridXYZ(group);
        grid[axis] = Math.round(Number(value) || 0);
        group.offset = group.offset || [0, 0, 0];
        const axisStep = axis === 1 ? floorStep : spec.cell;
        group.offset[axis] = grid[axis] * axisStep;
    }
    static setGroupFromWorldAxis(group,axis,value) {
        group.offset = group.offset || [0, 0, 0];
        group.offset[axis] = Math.round(Number(value) || 0);
    }
    static resetSpatialGroupPosition(group,source) {
        if (!group) {
            return false;
        }
        let xyz = null;
        if (source==='loaded') {
            xyz = loadedSpatialGroupDefaults.get(String(group.id));
        }
        else if (source === 'canonical') {
            xyz = [0, 0, 0];
        }
        if (!Array.isArray(xyz)) {
            return false;
        }
        CIFWorldEditorSpatial.beginSpatialUndo(`Reset group ${group.name||group.id}`);
        group.offset = xyz.map(value => Math.round(Number(value) || 0));
        markSpatialDirty();
        applySpatialGroupToBabylon(group.id);
        return true;
    }
    static spatialCollisionRows(room) {
        if (!unifiedSpatialScene||!unifiedSpatialScene.rooms) {
            return[];
        }
        const key = CIFWorldEditorSpatial.spatialGridXYZ(room).join(':');
        return Object.values(unifiedSpatialScene.rooms).filter(otherRoom => {
            if (otherRoom.id === room.id) {
                return false;
            }
            return CIFWorldEditorSpatial.spatialGridXYZ(otherRoom).join(':') === key;
        });
    }
    static refreshSpatialRoomGridMetadata(room) {
        if (!room) {
            return;
        }
        const world = CIFWorldEditorSpatial.spatialWorldXYZ(room);
        const spec = CIFWorldGridAuthority.resolve();
        const grid = CIFWorldGridAuthority.worldToGrid(world, spec);
        room.checkerCell = [grid[0], grid[2]];
        room.floorIndex = grid[1] - 1;
        room.floorY = spec.levels[room.floorIndex];
    }
    static resetSpatialRoomPosition(room, source) {
        if (!room) {
            return false;
        }
        let xyz = null;
        if (source==='loaded') {
            xyz = loadedSpatialRoomDefaults.get(String(room.id));
        }
        else if (source === 'canonical' && Array.isArray(room.baseXYZ)) {
            xyz = room.baseXYZ;
        }
        if (!Array.isArray(xyz) || xyz.length!==3) {
            return false;
        }
        CIFWorldEditorSpatial.beginSpatialUndo(`Reset ${room.name||room.canonical_room_id||room.id}`);
        room.localXYZ = xyz.map(value => Math.round(Number(value) || 0));
        refreshSpatialRoomGridMetadata(room);
        if (!window.CIFMapPlacement?.CommitRoom) {
            throw new Error('CIF Map placement boundary unavailable');
        }
        CIFMapPlacement.CommitRoom(room);
        applySpatialRoomToBabylon(room);
        return true;
    }
    /** Capture one reversible spatial edit. Undo restores live state; explicit Save persists it. */
    static beginSpatialUndo(label) {
        if (!ifplayerFrobozzMode() || !unifiedSpatialScene) {
            return false;
        }
        const snapshot = JSON.stringify({
            rooms: unifiedSpatialScene.rooms || {},
            groups: unifiedSpatialScene.groups || {},
            map_shell_transform: unifiedSpatialScene.map_shell_transform || null
        });
        window.CINTERFORGE_IF_SPATIAL_UNDO= {
            label:String(label||'Spatial edit'),snapshot
        }
        ;
        CIFWorldEditorSpatial.refreshSpatialUndoButton();
        return true;
    }
    static refreshSpatialUndoButton() {
        if (typeof undoSpatialButton==='undefined' || !undoSpatialButton) {
            return;
        }
        const state = window.CINTERFORGE_IF_SPATIAL_UNDO || null;
        undoSpatialButton.disabled = !state;
        undoSpatialButton.textContent = state ? `Undo: ${state.label}` : 'Undo';
        undoSpatialButton.title = state ? `Undo ${state.label}` : 'Nothing to undo';
    }
    /** Restore the single saved spatial snapshot in memory. Explicit Save persists it. */
    static async undoSpatialEdit() {
        const state = window.CINTERFORGE_IF_SPATIAL_UNDO || null;
        if (!state || !unifiedSpatialScene) {
            return false;
        }
        let restored;
        try {
            restored = JSON.parse(state.snapshot);
        }
        catch(err) {
            console.error('Spatial undo snapshot is invalid',err);
            return false;
        }
        if (!restored || typeof restored.rooms!=='object' || typeof restored.groups!=='object') {
            return false;
        }
        const current = JSON.stringify({
            rooms: unifiedSpatialScene.rooms || {},
            groups: unifiedSpatialScene.groups || {},
            map_shell_transform: unifiedSpatialScene.map_shell_transform || null
        });
        if(current===state.snapshot) {
            window.CINTERFORGE_IF_SPATIAL_UNDO=null;
            CIFWorldEditorSpatial.refreshSpatialUndoButton();
            return false;
        }
        window.CINTERFORGE_IF_SPATIAL_UNDO=null;
        unifiedSpatialScene.rooms=restored.rooms;
        unifiedSpatialScene.groups=restored.groups;
        unifiedSpatialScene.map_shell_transform=restored.map_shell_transform||null;
        const validIds = new Set(Object.keys(unifiedSpatialScene.rooms || {}));
        for (const id of [...currentSpatialSelectionIds]) {
            if (!validIds.has(String(id))) {
                currentSpatialSelectionIds.delete(id);
            }
        }
        if (selectedSpatialRoomId && !validIds.has(String(selectedSpatialRoomId))) {
            selectedSpatialRoomId='';
        }
        if(selectedSpatialGroupId && !(unifiedSpatialScene.groups||{})[selectedSpatialGroupId]) selectedSpatialGroupId='';
        for(const group of Object.values(unifiedSpatialScene.groups||{})) applySpatialGroupToBabylon(group.id);
        for(const room of Object.values(unifiedSpatialScene.rooms||{})) applySpatialRoomToBabylon(room,false);
        rebuildSpatialConnections();
        if (typeof CIFMapRuntime!=='undefined') {
            CIFMapRuntime.updateCurrentSelectionBounds();
        }
        spatialDirty=true;
        refreshSaveWorldButton();
        CIFWorldEditorSpatial.refreshSpatialUndoButton();
        if (typeof renderRoomBrowser==='function') {
            renderRoomBrowser();
        }
        setLiveIndicator(`Undid ${state.label}`);
        return true;
    }
    static spatialRoomBabylonKey(room) {
        return String((room && (room.id || room.canonical_room_id)) || '');
    }
    static spatialNodeMetadata(node) {
        try {
            return gltfExtras(node);
        }
        catch (_) {
            return (node && node.metadata) || {};
        }
    }
    static collectSpatialRoomContents(room, roomNode) {
        if (!babylonScene || !roomNode) {
            return [];
        }
        let bounds = null;
        try {
            roomNode.computeWorldMatrix && roomNode.computeWorldMatrix(true);
            bounds = roomNode.getHierarchyBoundingVectors(true);
        }
        catch (_) {
        }
        const roomKey = CIFWorldEditorSpatial.spatialRoomBabylonKey(room);
        const canonicalRoomId = String(room.canonical_room_id || '');
        const game = String(room.game || '');
        const seen = new Set();
        const result = [];
        const candidates=[...(babylonScene.transformNodes||[]), ...(babylonScene.meshes||[])];
        for (const node of candidates) {
            if (!node || node===roomNode || seen.has(node.uniqueId)) {
                continue;
            }
            seen.add(node.uniqueId);
            if (node.isDescendantOf && node.isDescendantOf(roomNode)) {
                continue;
            }
            const metadata = CIFWorldEditorSpatial.spatialNodeMetadata(node);
            const type = String(metadata.type || '').toLowerCase();
            const name = String(node.name || '');
            if (type==='room' || type==='connection' || name.startsWith('room:') || name.startsWith('connector:') || name.startsWith('map-')) {
                continue;
            }
            const ownerRoomId = String(
                metadata.room_id || metadata.location_room_id || metadata.parent_room_id || ''
            );
            const ownerGame = String(metadata.game || '');
            let belongs = ownerRoomId
                && (ownerRoomId === roomKey || ownerRoomId === canonicalRoomId)
                && (!ownerGame || ownerGame === game);
            if (!belongs && bounds && node.getAbsolutePosition) {
                try {
                    const position = node.getAbsolutePosition();
                    belongs = position.x >= bounds.min.x
                        && position.x <= bounds.max.x
                        && position.y >= bounds.min.y
                        && position.y <= bounds.max.y
                        && position.z >= bounds.min.z
                        && position.z <= bounds.max.z;
                }
                catch (_) {
                }
            }
            if (belongs) {
                result.push(node);
            }
        }
        return result;
    }
    static translateSpatialNodes(nodes, delta) {
        for (const node of nodes || []) {
            if (!node || !node.position) {
                continue;
            }
            node.position.x += delta.x;
            node.position.y += delta.y;
            node.position.z += delta.z;
        }
    }
    static rebuildSpatialConnections() {
        if (!babylonScene || !window.BABYLON) {
            return;
        }

        /* The authored world GLTF owns Map connector geometry and materials.
           Spatial editing is allowed to move that existing geometry, but must not
           replace it with a second procedural connector renderer. */
        babylonConnectionPaths.clear();

        for (const connectorNode of babylonConnectionNodes || []) {
            const metadata = CIFWorldEditorSpatial.spatialNodeMetadata(connectorNode);
            const fromRoom = babylonRoomNodes.get(String(metadata.from || ''));
            const toRoom = babylonRoomNodes.get(String(metadata.to || ''));
            if (!fromRoom || !toRoom) {
                continue;
            }

            fromRoom.computeWorldMatrix?.(true);
            toRoom.computeWorldMatrix?.(true);

            const fromPosition = fromRoom.getAbsolutePosition().clone();
            const toPosition = toRoom.getAbsolutePosition().clone();
            const delta = toPosition.subtract(fromPosition);
            const length = delta.length();
            if (!Number.isFinite(length) || length < 0.001) {
                connectorNode.setEnabled?.(false);
                continue;
            }

            const midpoint = fromPosition.add(toPosition).scale(0.5);
            /* Room roots sit on the visible room/platform plane. A connector centered
               on that same plane can be depth-hidden by authored terrain or the castle
               shell after WorldData placement. The generated GLTF records the route-deck
               clearance; older products get the same conservative default. Apply the
               clearance in world Y after solving the endpoint midpoint so horizontal and
               inter-floor connectors remain in the same authored coordinate system. */
            const connectorDeckLift = Number.isFinite(Number(metadata.connector_deck_lift))
                ? Number(metadata.connector_deck_lift)
                : 0.09;
            midpoint.y += connectorDeckLift;
            const direction = delta.scale(1 / length);
            const xAxis = BABYLON.Axis.X;
            const dot = Math.max(-1, Math.min(1, BABYLON.Vector3.Dot(xAxis, direction)));
            const rotationAxis = BABYLON.Vector3.Cross(xAxis, direction);

            let rotation;
            if (rotationAxis.lengthSquared() < 1e-8) {
                rotation = dot >= 0
                    ? BABYLON.Quaternion.Identity()
                    : BABYLON.Quaternion.RotationAxis(BABYLON.Axis.Y, Math.PI);
            } else {
                rotationAxis.normalize();
                rotation = BABYLON.Quaternion.RotationAxis(rotationAxis, Math.acos(dot));
            }

            connectorNode.parent = null;
            connectorNode.position.copyFrom(midpoint);
            connectorNode.rotationQuaternion = rotation;
            connectorNode.rotation?.copyFromFloats?.(0, 0, 0);
            connectorNode.scaling.x = length;
            if (metadata.frobozzDynamicConnector) {
                const connectorThickness = Number(metadata.connector_thickness);
                if (Number.isFinite(connectorThickness) && connectorThickness > 0) {
                    connectorNode.scaling.y = connectorThickness;
                    connectorNode.scaling.z = connectorThickness;
                }
            }
            connectorNode.computeWorldMatrix?.(true);
            connectorNode.setEnabled?.(true);

            metadata.from_layer = Math.round(fromPosition.y);
            metadata.to_layer = Math.round(toPosition.y);
            connectorNode.metadata = metadata;

            const fromId = String(metadata.from || '');
            const toId = String(metadata.to || '');
            const path = [fromPosition, toPosition];
            babylonConnectionPaths.set(connectionKey(fromId, toId), path);
            babylonConnectionPaths.set(connectionKey(toId, fromId), [...path].reverse());
        }

        applyMapVisibility();
    }
    static applySpatialRoomToBabylon(room, rebuild=true, capturedContents=null) {
        if (!room || !babylonRoomNodes || !window.BABYLON) {
            return;
        }
        const roomKey = CIFWorldEditorSpatial.spatialRoomBabylonKey(room);
        const game = String(room.game || '');
        const canonicalRoomId = String(room.canonical_room_id || '');
        const candidates = [
            roomKey,
            roomKey ? `room:${roomKey}` : '',
            canonicalRoomId,
            game && roomKey ? `${game}:${roomKey}` : '',
            game && canonicalRoomId ? `${game}:${canonicalRoomId}` : '',
            game && canonicalRoomId ? `${game.toUpperCase()}:${canonicalRoomId}` : '',
            game && canonicalRoomId ? `room:${game.toUpperCase()}:${canonicalRoomId}` : ''
        ].filter(Boolean);
        let node = null;
        for(const key of candidates) {
            node = babylonRoomNodes.get(String(key)) || null;
            if (node) {
                break;
            }
        }
        if(!node) {
            console.error('[if-spatial-edit] rendered room node not found', {
                room: roomKey,
                game,
                canonicalRoomId,
                candidates
            });
            return;
        }
        const contents = capturedContents || collectSpatialRoomContents(room, node);
        const target = CIFWorldEditorSpatial.spatialWorldXYZ(room);
        const authoredBefore = Array.isArray(room.__spatialWorldBeforeEdit)
            ? room.__spatialWorldBeforeEdit.map(Number)
            : null;
        try {
            delete room.__spatialWorldBeforeEdit;
        }
        catch (_err) {
        }
        /* Room nodes may now be parented beneath a per-floor presentation transform
           (independent X/Z floor scale + cumulative Y offset).  `node.position` is
           therefore LOCAL and cannot be assigned world-grid coordinates.  World
           authoring always edits absolute room coordinates;
            Babylon converts that
           target back through the current floor parent transform for us. */
        node.computeWorldMatrix && node.computeWorldMatrix(true);
        const before = node.getAbsolutePosition ? node.getAbsolutePosition().clone() : (node.position ? node.position.clone() : BABYLON.Vector3.Zero());
        /* map.json owns the semantic room/floor coordinate.  Single-game room
           geometry has a small visual lift above that walk plane;
            preserve that
           exact lift during every direct/group edit instead of letting an edit
           change the renderer's geometry contract. */
        const visualLift = Number(node.metadata && node.metadata.visual_lift) || 0;
        /* Grid edits are authored in the unspaced story lattice, but the visible map
           may currently be at 1..500% floor spacing plus cumulative floor offsets.
           Keep X/Z EXACTLY on their authored checker-cell centers and apply only the
           presentation Y translation here.  This is what makes X +/- mean precisely
           one checker cell even while the vertical presentation is compressed. */
        const semanticFloor = typeof CIFMapRuntime !== 'undefined'
            && CIFMapRuntime.semanticFloorForSpatialRoom
            ? CIFMapRuntime.semanticFloorForSpatialRoom(room)
            : Number(room.floorY);
        const presentationYOffset = typeof CIFMapRuntime !== 'undefined'
            && CIFMapRuntime.mapLayerOffset
            && Number.isFinite(semanticFloor)
            ? CIFMapRuntime.mapLayerOffset(semanticFloor, Number(mapLayerSpacingFactor) || 1)
            : 0;
        const renderedTargetY = target[1] + presentationYOffset + visualLift;
        const deltaX = authoredBefore && Number.isFinite(authoredBefore[0])
            ? target[0] - authoredBefore[0]
            : 0;
        const deltaZ = authoredBefore && Number.isFinite(authoredBefore[2])
            ? target[2] - authoredBefore[2]
            : 0;
        const absoluteTarget = authoredBefore
            ? new BABYLON.Vector3(before.x + deltaX, renderedTargetY, before.z + deltaZ)
            : new BABYLON.Vector3(target[0], renderedTargetY, target[2]);
        if (node.setAbsolutePosition) {
            node.setAbsolutePosition(absoluteTarget);
        }
        else if (node.position) node.position.copyFrom(absoluteTarget);
        node.computeWorldMatrix && node.computeWorldMatrix(true);
        if (node.metadata) {
            node.metadata.layer = Math.round(target[1]);
        }
        const delta = absoluteTarget.subtract(before);
        if (delta.lengthSquared() > 0) {
            translateSpatialNodes(contents, delta);
        }
        if(typeof CIFMapRuntime!=='undefined') {
            CIFMapRuntime.syncSectionFloorsToRenderedRooms();
            CIFMapRuntime.syncRoomLabelsToRenderedRooms();
            CIFMapRuntime.updateCurrentSelectionBounds();
        }
        if (rebuild) {
            rebuildSpatialConnections();
        }
    }
    static applySpatialGroupToBabylon(groupId) {
        if (!unifiedSpatialScene || !unifiedSpatialScene.rooms) {
            return;
        }
        const group = unifiedSpatialScene.groups && unifiedSpatialScene.groups[groupId];
        const allRooms = Object.values(unifiedSpatialScene.rooms);
        const editingWholeStory = CIFWorldEditorSpatial.isAllSpatialGroup(groupId);
        const groupGame = String((group && group.game) || '');

        const affectedRooms = allRooms.filter(room => {
            if (editingWholeStory) {
                return String(room.game || '') === groupGame;
            }

            const roomGroups = room.groups || [];
            return roomGroups.includes(groupId);
        });
        /* Capture contents before ANY room moves, and claim every content node once.
           This makes a group edit an atomic room/content/connector transform even when
           neighboring room bounds overlap. */
        const capturedContentsByRoom = new Map();
        const claimedContentIds = new Set();

        for (const room of affectedRooms) {
            const roomKey = CIFWorldEditorSpatial.spatialRoomBabylonKey(room);
            const roomNode = babylonRoomNodes.get(roomKey);
            const ownedContents = [];

            for (const contentNode of CIFWorldEditorSpatial.collectSpatialRoomContents(room, roomNode)) {
                const contentId = contentNode && contentNode.uniqueId;
                if (contentId !== undefined && claimedContentIds.has(contentId)) {
                    continue;
                }

                if (contentId !== undefined) {
                    claimedContentIds.add(contentId);
                }

                ownedContents.push(contentNode);
            }

            capturedContentsByRoom.set(room.id, ownedContents);
        }

        for (const room of affectedRooms) {
            CIFWorldEditorSpatial.applySpatialRoomToBabylon(
                room,
                false,
                capturedContentsByRoom.get(room.id)
            );
        }
        /* Rebuild every inbound/outbound connector from its authoritative room endpoints. */
        rebuildSpatialConnections();
    }
    static async createSpatialGroup(name, game) {
        const groups = (unifiedSpatialScene.groups = unifiedSpatialScene.groups || {});
        const baseId = String(name || 'group')
            .toLowerCase()
            .replace(/[^a-z0-9]+/g, '-')
            .replace(/^-|-$/g, '') || 'group';
        let id = baseId;
        let suffix = 2;
        while (groups[id]) {
            id = `${baseId}-${suffix++}`;
        }
        return {
            id,
            name,
            game,
            offset: [0, 0, 0],
            system: 'user',
            userDefined: true
        }
        ;
    }
    /** Open the Rooms editor's create-group dialog and return the requested action. */
    static requestSpatialGroupCreation(selectionCount) {
        return new Promise(resolve => {
        const count = Math.max(0, Number(selectionCount) || 0);
        const noun = count === 1 ? 'room' : 'rooms';
        const dialog = document.createElement('dialog');
        dialog.className = 'spatial-create-group-dialog';
        const selectionText = count
            ? uiString('group_selection_count', 'Current selection: {count} {noun} selected')
                .replace('{count}', String(count))
                .replace('{noun}', noun)
            : uiString('group_selection_none', 'No rooms currently selected');
        dialog.innerHTML = `
            <form method="dialog">
                <div class="spatial-create-group-title">
                    ${escapeHtml(uiString('create_group_title', 'Create Group'))}
                </div>
                <label class="spatial-create-group-name">
                    ${escapeHtml(uiString('group_name_label', 'Group Name'))}
                    <input name="group-name" type="text" autocomplete="off" required>
                </label>
                <div class="spatial-create-group-selection">${escapeHtml(selectionText)}</div>
                <div class="spatial-create-group-actions">
                    <button value="cancel" type="submit">
                        ${escapeHtml(uiString('cancel_button', 'Cancel'))}
                    </button>
                    <button value="create" type="submit">
                        ${escapeHtml(uiString('create_group_empty_button', 'Create Group'))}
                    </button>
                    <button
                        class="spatial-create-group-primary"
                        value="create-selected"
                        type="submit"
                        ${count ? '' : 'disabled'}
                    >
                        ${escapeHtml(uiString('create_group_selected_button', 'Create Group with Selected'))}
                    </button>
                </div>
            </form>
        `;
        const host = ifGetElementById('if_root') || document.body;
        host.appendChild(dialog);
        const form = dialog.querySelector('form');
        const nameInput = dialog.querySelector('input[name="group-name"]');
        const finish = action => {
        const name = String(nameInput && nameInput.value || '').trim();
        dialog.close();
        dialog.remove();
        resolve(action === 'cancel' || !name ? null : {name, includeSelection: action === 'create-selected'});
        };
        form.addEventListener('submit', event => {
        event.preventDefault();
        finish(String(event.submitter && event.submitter.value || 'cancel'));
        });
        dialog.addEventListener('cancel', event => { event.preventDefault(); finish('cancel'); }, {once:true});
        dialog.addEventListener('close', () => { if (document.body.contains(dialog)) { dialog.remove();
        resolve(null);
        } }, {once:true});
        dialog.showModal();
        requestAnimationFrame(() => nameInput && nameInput.focus());
        });
    }
    static deleteSpatialGroupDefinition(group) {
        if (!group || isAllSpatialGroup(group) || !unifiedSpatialScene) {
            return false;
        }
        CIFWorldEditorSpatial.beginSpatialUndo(`Delete group ${group.name||group.id}`);
        const groupOffset = (Array.isArray(group.offset) ? group.offset : [0, 0, 0])
            .map(value => Math.round(Number(value) || 0));
        const affectedRooms = Object.values(unifiedSpatialScene.rooms || {}).filter(room =>
            (room.groups || []).includes(group.id)
        );
        // Bake the group's current offset into each member before removing the
        // membership so deleting a grouping definition never moves/deletes content.
        for (const room of affectedRooms) {
            const localPosition = Array.isArray(room.localXYZ) ? room.localXYZ : [0, 0, 0];
            room.localXYZ = localPosition.map((value, axis) =>
                Math.round(Number(value) || 0) + groupOffset[axis]
            );
            room.groups = (room.groups || []).filter(groupId => groupId !== group.id);
            refreshSpatialRoomGridMetadata(room);
        }
        delete unifiedSpatialScene.groups[group.id];
        loadedSpatialGroupDefaults.delete(String(group.id));
        selectedSpatialGroupId='';
        markSpatialDirty();
        for (const room of affectedRooms) {
            CIFWorldEditorSpatial.applySpatialRoomToBabylon(room, false);
        }
        rebuildSpatialConnections();
        return true;
    }
}
// CIFWorldStore loads after this file. Export the moved spatial API as a table so
// World can install compatibility aliases without changing script load order.
const CIF_PLAYER_SPATIAL_COMPATIBILITY_METHODS = Object.freeze({
allSpatialGroupId: CIFWorldEditorSpatial.allSpatialGroupId.bind(CIFWorldEditorSpatial),
isAllSpatialGroup: CIFWorldEditorSpatial.isAllSpatialGroup.bind(CIFWorldEditorSpatial),
isUserSpatialGroup: CIFWorldEditorSpatial.isUserSpatialGroup.bind(CIFWorldEditorSpatial),
setSpatialDragPayload: CIFWorldEditorSpatial.setSpatialDragPayload.bind(CIFWorldEditorSpatial),
spatialDragPayload: CIFWorldEditorSpatial.spatialDragPayload.bind(CIFWorldEditorSpatial),
spatialDropTargetGroup: CIFWorldEditorSpatial.spatialDropTargetGroup.bind(CIFWorldEditorSpatial),
commitSpatialGroupDrop: CIFWorldEditorSpatial.commitSpatialGroupDrop.bind(CIFWorldEditorSpatial),
applySpatialGroupDrop: CIFWorldEditorSpatial.applySpatialGroupDrop.bind(CIFWorldEditorSpatial),
spatialApplicableGroupIds: CIFWorldEditorSpatial.spatialApplicableGroupIds.bind(CIFWorldEditorSpatial),
spatialWorldXYZ: CIFWorldEditorSpatial.spatialWorldXYZ.bind(CIFWorldEditorSpatial),
spatialGridSpec: CIFWorldEditorSpatial.spatialGridSpec.bind(CIFWorldEditorSpatial),
spatialGridXYZ: CIFWorldEditorSpatial.spatialGridXYZ.bind(CIFWorldEditorSpatial),
spatialWorldToGridXYZ: CIFWorldEditorSpatial.spatialWorldToGridXYZ.bind(CIFWorldEditorSpatial),
spatialGridToWorldXYZ: CIFWorldEditorSpatial.spatialGridToWorldXYZ.bind(CIFWorldEditorSpatial),
spatialWorldXZToGrid: CIFWorldEditorSpatial.spatialWorldXZToGrid.bind(CIFWorldEditorSpatial),
spatialGridXZToWorld: CIFWorldEditorSpatial.spatialGridXZToWorld.bind(CIFWorldEditorSpatial),
spatialGridXZCenterToWorld: CIFWorldEditorSpatial.spatialGridXZCenterToWorld.bind(CIFWorldEditorSpatial),
spatialGroupOffsetXYZ: CIFWorldEditorSpatial.spatialGroupOffsetXYZ.bind(CIFWorldEditorSpatial),
setRoomFromGridAxis: CIFWorldEditorSpatial.setRoomFromGridAxis.bind(CIFWorldEditorSpatial),
setRoomFromWorldAxis: CIFWorldEditorSpatial.setRoomFromWorldAxis.bind(CIFWorldEditorSpatial),
spatialGroupGridXYZ: CIFWorldEditorSpatial.spatialGroupGridXYZ.bind(CIFWorldEditorSpatial),
spatialGroupWorldXYZ: CIFWorldEditorSpatial.spatialGroupWorldXYZ.bind(CIFWorldEditorSpatial),
setGroupFromGridAxis: CIFWorldEditorSpatial.setGroupFromGridAxis.bind(CIFWorldEditorSpatial),
setGroupFromWorldAxis: CIFWorldEditorSpatial.setGroupFromWorldAxis.bind(CIFWorldEditorSpatial),
resetSpatialGroupPosition: CIFWorldEditorSpatial.resetSpatialGroupPosition.bind(CIFWorldEditorSpatial),
spatialCollisionRows: CIFWorldEditorSpatial.spatialCollisionRows.bind(CIFWorldEditorSpatial),
refreshSpatialRoomGridMetadata: CIFWorldEditorSpatial.refreshSpatialRoomGridMetadata.bind(CIFWorldEditorSpatial),
resetSpatialRoomPosition: CIFWorldEditorSpatial.resetSpatialRoomPosition.bind(CIFWorldEditorSpatial),
beginSpatialUndo: CIFWorldEditorSpatial.beginSpatialUndo.bind(CIFWorldEditorSpatial),
refreshSpatialUndoButton: CIFWorldEditorSpatial.refreshSpatialUndoButton.bind(CIFWorldEditorSpatial),
undoSpatialEdit: CIFWorldEditorSpatial.undoSpatialEdit.bind(CIFWorldEditorSpatial),
spatialRoomBabylonKey: CIFWorldEditorSpatial.spatialRoomBabylonKey.bind(CIFWorldEditorSpatial),
spatialNodeMetadata: CIFWorldEditorSpatial.spatialNodeMetadata.bind(CIFWorldEditorSpatial),
collectSpatialRoomContents: CIFWorldEditorSpatial.collectSpatialRoomContents.bind(CIFWorldEditorSpatial),
translateSpatialNodes: CIFWorldEditorSpatial.translateSpatialNodes.bind(CIFWorldEditorSpatial),
rebuildSpatialConnections: CIFWorldEditorSpatial.rebuildSpatialConnections.bind(CIFWorldEditorSpatial),
applySpatialRoomToBabylon: CIFWorldEditorSpatial.applySpatialRoomToBabylon.bind(CIFWorldEditorSpatial),
applySpatialGroupToBabylon: CIFWorldEditorSpatial.applySpatialGroupToBabylon.bind(CIFWorldEditorSpatial),
createSpatialGroup: CIFWorldEditorSpatial.createSpatialGroup.bind(CIFWorldEditorSpatial),
requestSpatialGroupCreation: CIFWorldEditorSpatial.requestSpatialGroupCreation.bind(CIFWorldEditorSpatial),
deleteSpatialGroupDefinition: CIFWorldEditorSpatial.deleteSpatialGroupDefinition.bind(CIFWorldEditorSpatial),
});
const allSpatialGroupId = CIFWorldEditorSpatial.allSpatialGroupId.bind(CIFWorldEditorSpatial);
const isAllSpatialGroup = CIFWorldEditorSpatial.isAllSpatialGroup.bind(CIFWorldEditorSpatial);
const spatialApplicableGroupIds = CIFWorldEditorSpatial.spatialApplicableGroupIds.bind(CIFWorldEditorSpatial);
const spatialWorldXYZ = CIFWorldEditorSpatial.spatialWorldXYZ.bind(CIFWorldEditorSpatial);
const spatialGridSpec = CIFWorldEditorSpatial.spatialGridSpec.bind(CIFWorldEditorSpatial);
const spatialGridXYZ = CIFWorldEditorSpatial.spatialGridXYZ.bind(CIFWorldEditorSpatial);
const spatialWorldToGridXYZ = CIFWorldEditorSpatial.spatialWorldToGridXYZ.bind(CIFWorldEditorSpatial);
const spatialGridToWorldXYZ = CIFWorldEditorSpatial.spatialGridToWorldXYZ.bind(CIFWorldEditorSpatial);
const spatialWorldXZToGrid = CIFWorldEditorSpatial.spatialWorldXZToGrid.bind(CIFWorldEditorSpatial);
const spatialGridXZToWorld = CIFWorldEditorSpatial.spatialGridXZToWorld.bind(CIFWorldEditorSpatial);
const spatialGridXZCenterToWorld = CIFWorldEditorSpatial.spatialGridXZCenterToWorld.bind(CIFWorldEditorSpatial);
const spatialGroupOffsetXYZ = CIFWorldEditorSpatial.spatialGroupOffsetXYZ.bind(CIFWorldEditorSpatial);
const setRoomFromGridAxis = CIFWorldEditorSpatial.setRoomFromGridAxis.bind(CIFWorldEditorSpatial);
const setRoomFromWorldAxis = CIFWorldEditorSpatial.setRoomFromWorldAxis.bind(CIFWorldEditorSpatial);
const spatialGroupGridXYZ = CIFWorldEditorSpatial.spatialGroupGridXYZ.bind(CIFWorldEditorSpatial);
const spatialGroupWorldXYZ = CIFWorldEditorSpatial.spatialGroupWorldXYZ.bind(CIFWorldEditorSpatial);
const setGroupFromGridAxis = CIFWorldEditorSpatial.setGroupFromGridAxis.bind(CIFWorldEditorSpatial);
const setGroupFromWorldAxis = CIFWorldEditorSpatial.setGroupFromWorldAxis.bind(CIFWorldEditorSpatial);
const resetSpatialGroupPosition = CIFWorldEditorSpatial.resetSpatialGroupPosition.bind(CIFWorldEditorSpatial);
const spatialCollisionRows = CIFWorldEditorSpatial.spatialCollisionRows.bind(CIFWorldEditorSpatial);
const refreshSpatialRoomGridMetadata = CIFWorldEditorSpatial.refreshSpatialRoomGridMetadata.bind(CIFWorldEditorSpatial);
const resetSpatialRoomPosition = CIFWorldEditorSpatial.resetSpatialRoomPosition.bind(CIFWorldEditorSpatial);
const spatialRoomBabylonKey = CIFWorldEditorSpatial.spatialRoomBabylonKey.bind(CIFWorldEditorSpatial);
const spatialNodeMetadata = CIFWorldEditorSpatial.spatialNodeMetadata.bind(CIFWorldEditorSpatial);
const collectSpatialRoomContents = CIFWorldEditorSpatial.collectSpatialRoomContents.bind(CIFWorldEditorSpatial);
const translateSpatialNodes = CIFWorldEditorSpatial.translateSpatialNodes.bind(CIFWorldEditorSpatial);
const rebuildSpatialConnections = CIFWorldEditorSpatial.rebuildSpatialConnections.bind(CIFWorldEditorSpatial);
const applySpatialRoomToBabylon = CIFWorldEditorSpatial.applySpatialRoomToBabylon.bind(CIFWorldEditorSpatial);
const applySpatialGroupToBabylon = CIFWorldEditorSpatial.applySpatialGroupToBabylon.bind(CIFWorldEditorSpatial);
const beginSpatialUndo = CIFWorldEditorSpatial.beginSpatialUndo.bind(CIFWorldEditorSpatial);
const undoSpatialEdit = CIFWorldEditorSpatial.undoSpatialEdit.bind(CIFWorldEditorSpatial);
const createSpatialGroup = CIFWorldEditorSpatial.createSpatialGroup.bind(CIFWorldEditorSpatial);
const deleteSpatialGroupDefinition = CIFWorldEditorSpatial.deleteSpatialGroupDefinition.bind(CIFWorldEditorSpatial);
