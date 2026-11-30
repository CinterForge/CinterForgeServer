// =============================================================================
// CINTERFORGE IF FILE PURPOSE
// Canonical live authoring World.
//
// CIFWorld owns the mutable authoring representation shared by Map and the
// World Browser. Story/dungeon_map.json supplies immutable Story topology;
// CIFWorldData supplies editable authored state. Map consumes this joined model
// and must not perform a second topology/WorldData join of its own.
// =============================================================================
class CIFWorld {
    // -------------------------------------------------------------------------
    // Canonical authoring state and live Test presentation state
    // -------------------------------------------------------------------------

    static currentByGame = new Map();
    static livePresentationByGame = new Map();

    // -------------------------------------------------------------------------
    // Story / room identity
    // -------------------------------------------------------------------------

    static CanonicalRoomId(game, value) {
        const storyAlias = String(game || '').trim();
        let roomId = String(value || '').trim();

        if (storyAlias && roomId.startsWith(`${storyAlias}:`)) {
            roomId = roomId.slice(storyAlias.length + 1);
        }

        return roomId;
    }

    // -------------------------------------------------------------------------
    // Canonical authored World loading
    // -------------------------------------------------------------------------

    static async LoadAuthoring(game, force = false) {
        const storyAlias = String(game || '').trim();

        if (!storyAlias) {
            throw new Error('CIFWorld.LoadAuthoring requires a Story alias');
        }

        const cachedWorld = this.currentByGame.get(storyAlias);
        if (!force && cachedWorld) {
            return cachedWorld;
        }

        if (!window.CIFWorldData?.Load) {
            throw new Error('CIFWorldData is unavailable');
        }

        // WorldData owns the editable authored state for this Story.
        const worldData = await window.CIFWorldData.Load(storyAlias);
        worldDataByGame[storyAlias] = worldData;

        // Topology is immutable Story data. During local-world authoring it comes
        // from the selected local files; otherwise it comes from the staged Story.
        const localWorldFiles = window.CINTERFORGE_IF_LOCAL_WORLD_FILES;
        let topology = null;

        if (
            window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE === true &&
            localWorldFiles instanceof Map
        ) {
            const topologyFile = localWorldFiles.get('Story/dungeon_map.json');

            if (!topologyFile) {
                throw new Error(
                    `Story ${storyAlias} has no Story/dungeon_map.json topology`
                );
            }

            topology = JSON.parse(await topologyFile.text());
        } else {
            const isFrobozzProject =
                typeof ifplayerFrobozzMode === 'function' &&
                ifplayerFrobozzMode();

            const topologyUrl = isFrobozzProject
                ? `./Story/stories/${encodeURIComponent(storyAlias)}/dungeon_map.json`
                : './Story/dungeon_map.json';

            const topologyResponse = await fetch(topologyUrl, {
                cache: 'no-store'
            });

            if (!topologyResponse.ok) {
                throw new Error(
                    `Story ${storyAlias} topology HTTP ` +
                    `${topologyResponse.status}: ${topologyUrl}`
                );
            }

            topology = await topologyResponse.json();

            // In Frobozz, each hosted Story must still identify itself correctly.
            const topologyStoryId = String(topology?.story_id || '').trim();
            if (isFrobozzProject && topologyStoryId) {
                const browserStory =
                    window.CINTERFORGE_IF_BROWSER_STORIES?.[storyAlias] || {};
                const registeredStoryId = String(
                    browserStory.story_id || ''
                ).trim();

                const matchesAlias = topologyStoryId === storyAlias;
                const matchesRegisteredStory =
                    topologyStoryId === registeredStoryId;

                if (!matchesAlias && !matchesRegisteredStory) {
                    throw new Error(
                        `Story ${storyAlias} topology identity mismatch: ` +
                        topologyStoryId
                    );
                }
            }
        }

        // Convert topology grid coordinates into authored local coordinates.
        // Authored localXYZ always wins when it exists.
        const coordinateSystem = topology?.coordinate_system || {};
        const gridCellSize = Math.max(
            1,
            Number(
                coordinateSystem.cell_size ||
                coordinateSystem.cell ||
                16
            )
        );
        const sharedFloorSpacing = Math.max(
            gridCellSize * 2,
            Number(
                coordinateSystem.floor_spacing ||
                gridCellSize * 5.333333
            )
        );

        const authoredMap =
            worldData?.map && typeof worldData.map === 'object'
                ? worldData.map
                : {};
        const authoredRooms =
            authoredMap.rooms && typeof authoredMap.rooms === 'object'
                ? authoredMap.rooms
                : {};
        const canonicalRooms = new Map();
        const rawTopologyRooms = Array.isArray(topology?.rooms)
            ? topology.rooms
            : [];

        // Story/dungeon_map.json is the structural authority.  In dungeon-map v3,
        // `layers[].rooms` is produced directly from semantic nodes whose type is
        // `room`; presentation code may append room-like cards to `rooms`, but it
        // does not change the structural layer roster.  Use that roster to decide
        // existence, then use the matching room entry only for Story presentation
        // data.  Project WorldData remains spatial metadata only.
        const structuralRoomIds = new Set();
        const topologyLayers = Array.isArray(topology?.layers)
            ? topology.layers
            : [];

        for (const layer of topologyLayers) {
            const layerRooms = Array.isArray(layer?.rooms)
                ? layer.rooms
                : [];

            for (const roomValue of layerRooms) {
                const roomId = this.CanonicalRoomId(storyAlias, roomValue);
                if (roomId) {
                    structuralRoomIds.add(roomId);
                }
            }
        }

        if (!structuralRoomIds.size) {
            throw new Error(
                `Story ${storyAlias} dungeon_map.json has no structural layer room roster`
            );
        }

        const topologyRoomById = new Map();

        for (const topologyRoom of rawTopologyRooms) {
            if (!topologyRoom || typeof topologyRoom !== 'object') {
                continue;
            }

            const topologyId = this.CanonicalRoomId(storyAlias, topologyRoom.id);

            if (!structuralRoomIds.has(topologyId)) {
                console.info('[CIF World] rejected non-room presentation node', {
                    game: storyAlias,
                    id: topologyId,
                    name: topologyRoom.name || topologyRoom.label || ''
                });
                continue;
            }

            if (topologyRoomById.has(topologyId)) {
                console.info('[CIF World] rejected duplicate room presentation node', {
                    game: storyAlias,
                    id: topologyId,
                    name: topologyRoom.name || topologyRoom.label || ''
                });
                continue;
            }

            topologyRoomById.set(topologyId, topologyRoom);
        }

        const missingStructuralRoomIds = Array.from(structuralRoomIds)
            .filter(roomId => !topologyRoomById.has(roomId));

        if (missingStructuralRoomIds.length) {
            throw new Error(
                `Story ${storyAlias} is missing ${missingStructuralRoomIds.length} ` +
                `structural room presentation record(s): ` +
                missingStructuralRoomIds.join(', ')
            );
        }

        const topologyRooms = Array.from(structuralRoomIds)
            .map(roomId => topologyRoomById.get(roomId));

        console.info('[CIF World] structural room roster', {
            game: storyAlias,
            rooms: topologyRooms.length,
            source: 'Story/dungeon_map.json layers'
        });

        // Project Data owns the authored vertical coordinate system.  A freshly
        // compiled Story may contain rooms that have no saved spatial record yet,
        // but their generated topology layer is presentation data and must never
        // manufacture a new floor in an existing authored Map.
        const authoredFloorLevels = Array.from(
            new Set(
                Object.values(authoredRooms)
                    .filter(room =>
                        room &&
                        typeof room === 'object' &&
                        Array.isArray(room.localXYZ) &&
                        room.localXYZ.length >= 3 &&
                        Number.isFinite(Number(room.localXYZ[1]))
                    )
                    .map(room => Number(room.localXYZ[1]))
            )
        ).sort((left, right) => left - right);

        // Compiler/runtime room IDs can legitimately change after a fresh Inform
        // build.  Project Data is durable authoring state, so bridge an old authored
        // room to the new structural room by exact, unique normalized printed name
        // when canonical ID no longer matches.  This is deliberately the same
        // deterministic identity rule used by the server-side Session bootstrap:
        // no fuzzy matching and no guess when either side is ambiguous.
        const normalizeRoomName = value =>
            String(value || '')
                .normalize('NFKC')
                .toLocaleLowerCase()
                .replace(/[^\p{L}\p{N}]+/gu, '');

        const authoredRoomsByName = new Map();
        for (const authoredRoom of Object.values(authoredRooms)) {
            if (!authoredRoom || typeof authoredRoom !== 'object') {
                continue;
            }
            const nameKey = normalizeRoomName(
                authoredRoom.name || authoredRoom.title
            );
            if (!nameKey) {
                continue;
            }
            const rows = authoredRoomsByName.get(nameKey) || [];
            rows.push(authoredRoom);
            authoredRoomsByName.set(nameKey, rows);
        }

        const topologyNameCounts = new Map();
        for (const topologyRoom of topologyRooms) {
            const nameKey = normalizeRoomName(topologyRoom?.name);
            if (!nameKey) {
                continue;
            }
            topologyNameCounts.set(
                nameKey,
                (topologyNameCounts.get(nameKey) || 0) + 1
            );
        }

        for (const topologyRoom of topologyRooms) {
            const canonicalRoomId = this.CanonicalRoomId(
                storyAlias,
                topologyRoom?.id
            );

            if (!canonicalRoomId) {
                continue;
            }

            const qualifiedRoomId = `${storyAlias}:${canonicalRoomId}`;
            const compilerObjectIdentity = /^object:\d+$/i.test(canonicalRoomId);
            let authoredRoom = compilerObjectIdentity
                ? null
                : (
                    authoredRooms[canonicalRoomId] ||
                    authoredRooms[qualifiedRoomId] ||
                    null
                );

            // object:<number> is emitted by the current Inform compilation and can
            // be reassigned to a different room on the next compile.  Never let a
            // coincidentally reused object number beat the durable exact-name join.
            if (!authoredRoom) {
                const nameKey = normalizeRoomName(topologyRoom?.name);
                const candidates = nameKey
                    ? (authoredRoomsByName.get(nameKey) || [])
                    : [];
                if (
                    nameKey &&
                    topologyNameCounts.get(nameKey) === 1 &&
                    candidates.length === 1
                ) {
                    authoredRoom = candidates[0];
                }
            }

            authoredRoom = authoredRoom || {};

            const topologyPosition = Array.isArray(topologyRoom.position)
                ? topologyRoom.position
                : [0, 0, 0];

            let localXYZ;
            if (
                Array.isArray(authoredRoom.localXYZ) &&
                authoredRoom.localXYZ.length >= 3
            ) {
                localXYZ = authoredRoom.localXYZ.map(
                    value => Number(value) || 0
                );
            } else {
                const generatedY = Number(
                    topologyRoom.layer ??
                    topologyPosition[1] ??
                    0
                ) * sharedFloorSpacing;

                // This room is new to the Story and has no authored placement.
                // Preserve generated X/Z as an initial location, but keep it on the
                // nearest existing authored floor.  Vertical Story topology is not
                // permission to rewrite the Project's saved floor stack; creating a
                // new authored floor is an explicit Map edit.
                const initialY = authoredFloorLevels.length
                    ? authoredFloorLevels.reduce(
                        (nearest, candidate) =>
                            Math.abs(candidate - generatedY) <
                            Math.abs(nearest - generatedY)
                                ? candidate
                                : nearest,
                        authoredFloorLevels[0]
                    )
                    : generatedY;

                localXYZ = [
                    Number(topologyPosition[0] || 0) * gridCellSize,
                    initialY,
                    Number(topologyPosition[2] || 0) * gridCellSize
                ];

                console.info('[CIF World] new room placed on authored floor', {
                    game: storyAlias,
                    room: topologyRoom?.name || canonicalRoomId,
                    generatedY,
                    authoredY: initialY
                });
            }

            // Authored WorldData owns spatial/editable state, but it does not own
            // structural identity or the current Story room label. In particular,
            // legacy WorldData may still contain lower-case parser names or an old
            // compiler object id. Never allow those fields to overwrite the exact
            // room selected from the current structural roster.
            const canonicalRoom = {
                ...topologyRoom,
                ...authoredRoom,
                id: qualifiedRoomId,
                canonical_room_id: canonicalRoomId,
                name: String(topologyRoom?.name || canonicalRoomId),
                game: storyAlias,
                story: storyAlias,
                localXYZ,
                __semanticFloor: Number(localXYZ[1] || 0),
                floorY: Number(localXYZ[1] || 0)
            };

            canonicalRooms.set(canonicalRoomId, canonicalRoom);
        }

        const canonicalWorld = {
            game: storyAlias,
            topology,
            worldData,
            coordinateSystem: {
                gridCell: gridCellSize,
                sharedFloorSpacing
            },
            rooms: canonicalRooms,
            groups:
                authoredMap.groups && typeof authoredMap.groups === 'object'
                    ? authoredMap.groups
                    : {},
            connections: Array.isArray(topology?.connections)
                ? topology.connections
                : []
        };

        // Frobozz has one saved spatial authority shared by all hosted Stories.
        // Per-Story WorldData still owns Story objects/characters/assets, but
        // room placement and group/global offsets come from the exact shared
        // spatial map written by Save.
        const isFrobozzProject =
            typeof ifplayerFrobozzMode === 'function' &&
            ifplayerFrobozzMode();

        if (isFrobozzProject && window.CIFWorldSpatial?.Load) {
            const sharedSpatialWorld = await window.CIFWorldSpatial.Load(false);

            if (!sharedSpatialWorld?.rooms) {
                throw new Error(
                    'Frobozz shared spatial WorldData is unavailable while ' +
                    `loading ${storyAlias}`
                );
            }

            const sharedGroups =
                sharedSpatialWorld.groups &&
                typeof sharedSpatialWorld.groups === 'object'
                    ? sharedSpatialWorld.groups
                    : {};
            const sharedRooms = Object.values(sharedSpatialWorld.rooms);

            for (const canonicalRoom of canonicalRooms.values()) {
                const canonicalRoomId = this.CanonicalRoomId(
                    storyAlias,
                    canonicalRoom.canonical_room_id || canonicalRoom.id
                );

                const sharedRoom = sharedRooms.find(candidateRoom => {
                    if (!candidateRoom) {
                        return false;
                    }

                    const candidateStoryAlias = String(
                        candidateRoom.game || ''
                    ).trim();
                    if (candidateStoryAlias !== storyAlias) {
                        return false;
                    }

                    const candidateRoomId = this.CanonicalRoomId(
                        storyAlias,
                        candidateRoom.canonical_room_id || candidateRoom.id
                    );

                    return candidateRoomId === canonicalRoomId;
                });

                if (!sharedRoom) {
                    continue;
                }

                const sharedLocalXYZ = Array.isArray(sharedRoom.localXYZ)
                    ? sharedRoom.localXYZ.map(value => Number(value) || 0)
                    : canonicalRoom.localXYZ;

                Object.assign(canonicalRoom, sharedRoom, {
                    id: `${storyAlias}:${canonicalRoomId}`,
                    canonical_room_id: canonicalRoomId,
                    game: storyAlias,
                    story: storyAlias,
                    localXYZ: sharedLocalXYZ
                });

                canonicalRoom.__semanticFloor = Number(
                    canonicalRoom.floorY ??
                    canonicalRoom.localXYZ?.[1] ??
                    0
                );
            }

            canonicalWorld.groups = sharedGroups;
            canonicalWorld.sharedSpatial = sharedSpatialWorld;
        }

        this.currentByGame.set(storyAlias, canonicalWorld);

        // Keep one representative room in the log so Save/Load spatial authority
        // can be diagnosed without dumping the entire World.
        const traceRoom =
            canonicalRooms.get('object:77') ||
            canonicalRooms.values().next().value ||
            null;

        if (traceRoom) {
            console.info('[CIF World] spatial authority trace', {
                game: storyAlias,
                id: traceRoom.canonical_room_id,
                localXYZ: Array.isArray(traceRoom.localXYZ)
                    ? traceRoom.localXYZ.slice()
                    : null,
                groups: Array.isArray(traceRoom.groups)
                    ? traceRoom.groups.slice()
                    : [],
                worldXYZ: this.WorldXYZ(storyAlias, traceRoom)
            });
        }

        window.dispatchEvent(new CustomEvent('ifplayer:world-loaded', {
            detail: { game: storyAlias, rooms: canonicalRooms.size, connections: canonicalWorld.connections.length }
        }));

        console.info('[CIF World] authoring World loaded', {
            game: storyAlias,
            rooms: canonicalRooms.size,
            connections: canonicalWorld.connections.length
        });

        return canonicalWorld;
    }

    // -------------------------------------------------------------------------
    // Test-scoped live Babylon presentation
    // -------------------------------------------------------------------------

    static async EnsureLivePresentation(game, scene) {
        const storyAlias = String(game || '').trim();

        if (!storyAlias || !scene) {
            throw new Error(
                'CIFWorld.EnsureLivePresentation requires Story and live ' +
                'Babylon scene'
            );
        }

        const isFrobozzProject =
            typeof ifplayerFrobozzMode === 'function' &&
            ifplayerFrobozzMode();
        const presentationCacheKey = isFrobozzProject
            ? '__frobozz__'
            : storyAlias;
        const cachedPresentation =
            this.livePresentationByGame.get(presentationCacheKey);

        const cachedPresentationIsUsable =
            cachedPresentation?.scene === scene &&
            cachedPresentation?.root &&
            !cachedPresentation.root.isDisposed?.();

        if (cachedPresentationIsUsable) {
            return cachedPresentation;
        }

        if (!window.CITestStoryWorld?.Install) {
            throw new Error(
                'CIFWorld live realization requires CITestStoryWorld'
            );
        }

        if (isFrobozzProject) {
            const hostedStoryEntries =
                window.CIFWorldStore?.storyEntries?.() || [];

            if (!hostedStoryEntries.length) {
                throw new Error(
                    'Frobozz live realization has no hosted Stories'
                );
            }

            const BABYLON =
                window.CINTERFORGE_RPG_BABYLON ||
                window.BABYLON;

            if (!BABYLON?.TransformNode) {
                throw new Error(
                    'Frobozz live realization requires Babylon TransformNode'
                );
            }

            // Frobozz owns one Babylon root. Each hosted Story retains its own
            // Test presentation beneath that root so Story-local room IDs and
            // runtime state never become project-level identity.
            const frobozzRoot = new BABYLON.TransformNode(
                'cinterforge-story-world-STORY-Frobozz',
                scene
            );
            const hostedStoryPresentations = [];

            for (const [hostedStoryAlias] of hostedStoryEntries) {
                const childWorld = await this.LoadAuthoring(
                    String(hostedStoryAlias),
                    false
                );
                const childPresentation =
                    await window.CITestStoryWorld.Install({
                        scene,
                        canonicalWorld: childWorld,
                        standalone: true
                    });

                if (!childPresentation?.root) {
                    throw new Error(
                        'Frobozz failed to realize hosted Story ' +
                        hostedStoryAlias
                    );
                }

                childPresentation.root.parent = frobozzRoot;
                hostedStoryPresentations.push(childPresentation);
            }

            const hostedStories = new Map();
            for (const childPresentation of hostedStoryPresentations) {
                const childStoryAlias = String(
                    childPresentation?.game || ''
                ).trim();

                if (!childStoryAlias) {
                    throw new Error(
                        'Frobozz hosted Story presentation has no Story identity'
                    );
                }

                if (hostedStories.has(childStoryAlias)) {
                    throw new Error(
                        'Frobozz has duplicate hosted Story presentation: ' +
                        childStoryAlias
                    );
                }

                hostedStories.set(childStoryAlias, childPresentation);
            }

            const frobozzPresentation = {
                scene,
                storyId: 'STORY-Frobozz',
                game: 'frobozz',
                root: frobozzRoot,
                children: hostedStoryPresentations,
                map: {
                    rooms: hostedStoryPresentations.flatMap(
                        child => child.map?.rooms || []
                    ),
                    connections: hostedStoryPresentations.flatMap(
                        child => child.map?.connections || []
                    )
                },
                meshes: hostedStoryPresentations.flatMap(
                    child => child.meshes || []
                ),
                physics: hostedStoryPresentations.flatMap(
                    child => child.physics || []
                ),
                creativeTerrains: hostedStoryPresentations.flatMap(
                    child => child.creativeTerrains || []
                ),
                hostedStories,
                Dispose() {
                    for (const childPresentation of hostedStoryPresentations) {
                        childPresentation.Dispose?.();
                    }

                    try {
                        frobozzRoot.dispose(false, true);
                    } catch (_) {
                        // Disposal is best-effort because child presentation
                        // teardown may already have disposed the shared root.
                    }
                }
            };

            this.livePresentationByGame.set(
                presentationCacheKey,
                frobozzPresentation
            );

            for (const [hostedStoryAlias] of hostedStoryEntries) {
                this.livePresentationByGame.set(
                    String(hostedStoryAlias),
                    frobozzPresentation
                );
            }

            window.CINTERFORGE_RPG_STORY_WORLD = frobozzPresentation;

            console.info(
                '[CIF World] complete Frobozz live Babylon realization installed',
                {
                    stories: hostedStoryPresentations.map(
                        child => child.game
                    ),
                    rooms: frobozzPresentation.map.rooms.length,
                    meshes: frobozzPresentation.meshes.length
                }
            );

            return frobozzPresentation;
        }

        const canonicalWorld = await this.LoadAuthoring(storyAlias, false);
        const storyPresentation = await window.CITestStoryWorld.Install({
            scene,
            canonicalWorld,
            standalone: true
        });

        if (!storyPresentation?.root || storyPresentation.scene !== scene) {
            throw new Error(
                `CIFWorld failed to realize live Story ${storyAlias}`
            );
        }

        storyPresentation.root.position.set(0, 0, 0);
        storyPresentation.root.scaling.setAll(1);
        storyPresentation.root.computeWorldMatrix?.(true);

        this.livePresentationByGame.set(storyAlias, storyPresentation);
        window.CINTERFORGE_RPG_STORY_WORLD = storyPresentation;

        console.info('[CIF World] live Babylon realization installed', {
            game: storyAlias,
            rooms: storyPresentation.map?.rooms?.length || 0,
            meshes: storyPresentation.meshes?.length || 0
        });

        return storyPresentation;
    }

    static DisposeLivePresentation(game) {
        const storyAlias = String(game || '').trim();
        const presentation = this.livePresentationByGame.get(storyAlias);

        if (!presentation) {
            return;
        }

        presentation.Dispose?.();

        // Frobozz stores the same composite presentation under the project cache
        // key and each hosted Story alias. Remove every reference to that exact
        // presentation together.
        for (const [cacheKey, cachedPresentation] of [
            ...this.livePresentationByGame.entries()
        ]) {
            if (cachedPresentation === presentation) {
                this.livePresentationByGame.delete(cacheKey);
            }
        }

        if (window.CINTERFORGE_RPG_STORY_WORLD === presentation) {
            window.CINTERFORGE_RPG_STORY_WORLD = null;
        }

        console.info(
            '[CIF World] disposed Test-scoped live presentation',
            {game: storyAlias}
        );
    }

    // -------------------------------------------------------------------------
    // Canonical World lookup
    // -------------------------------------------------------------------------

    static LivePresentation(game) {
        const storyAlias = String(game || '').trim();
        return this.livePresentationByGame.get(storyAlias) || null;
    }

    static Current(game) {
        const storyAlias = String(game || '').trim();
        return this.currentByGame.get(storyAlias) || null;
    }

    static Room(game, roomId) {
        const storyAlias = String(game || '').trim();
        const canonicalWorld = this.Current(storyAlias);
        const canonicalRoomId = this.CanonicalRoomId(storyAlias, roomId);

        return canonicalWorld?.rooms.get(canonicalRoomId) || null;
    }

    // -------------------------------------------------------------------------
    // Spatial transforms
    // -------------------------------------------------------------------------

    static ApplicableGroupIds(game, room) {
        const storyAlias = String(game || '').trim();
        const canonicalWorld = this.Current(storyAlias);
        const explicitRoomGroups = Array.isArray(room?.groups)
            ? room.groups
                .map(value => String(value || '').trim())
                .filter(Boolean)
            : [];
        const applicableGroupIds = new Set(explicitRoomGroups);

        // system="all" groups apply to every room in their Story even when the
        // room does not explicitly list the group.
        if (canonicalWorld) {
            for (const [groupId, group] of Object.entries(
                canonicalWorld.groups || {}
            )) {
                const groupStoryAlias = String(
                    group?.game || storyAlias
                ).trim();
                const appliesToEntireStory = group?.system === 'all';

                if (
                    appliesToEntireStory &&
                    groupStoryAlias === storyAlias
                ) {
                    applicableGroupIds.add(String(groupId));
                }
            }
        }

        return [...applicableGroupIds];
    }

    static WorldXYZ(game, roomOrId) {
        const storyAlias = String(game || '').trim();
        const canonicalWorld = this.Current(storyAlias);
        const canonicalRoom =
            typeof roomOrId === 'object' && roomOrId
                ? roomOrId
                : this.Room(storyAlias, roomOrId);

        if (!canonicalWorld || !canonicalRoom) {
            return [0, 0, 0];
        }

        // Save/Load spatial contract:
        // world position = room-local position + every applicable group offset.
        const worldXYZ = Array.isArray(canonicalRoom.localXYZ)
            ? canonicalRoom.localXYZ.map(value => Number(value) || 0)
            : [0, 0, 0];

        for (const groupId of this.ApplicableGroupIds(
            storyAlias,
            canonicalRoom
        )) {
            const group = canonicalWorld.groups?.[groupId];
            const groupOffset = Array.isArray(group?.offset)
                ? group.offset
                : [0, 0, 0];

            worldXYZ[0] += Number(groupOffset[0]) || 0;
            worldXYZ[1] += Number(groupOffset[1]) || 0;
            worldXYZ[2] += Number(groupOffset[2]) || 0;
        }

        return worldXYZ;
    }

    // -------------------------------------------------------------------------
    // Room presentation measurements
    // -------------------------------------------------------------------------

    static RoomPresentationMetrics(cellSize, room = null) {
        const gridCellSize = Math.max(1, Number(cellSize) || 1);
        const ordinaryRoomWidth = gridCellSize / (1.5 * 1.30);
        const isPortalRoom = String(room?.map_state || '') === 'portal';
        const roomWidth = ordinaryRoomWidth * (isPortalRoom ? 1.30 : 1.0);

        return {
            cell: gridCellSize,
            ordinaryWidth: ordinaryRoomWidth,
            roomWidth,
            playerHeight: (gridCellSize / 1.5) * 0.5,
            visualLift: Math.max(0.10, roomWidth * 0.025)
        };
    }

    // -------------------------------------------------------------------------
    // Authored spatial editing
    // -------------------------------------------------------------------------

    static UpdateRoomSpatial(game, room) {
        const storyAlias = String(game || '').trim();
        const canonicalWorld = this.Current(storyAlias);

        if (!canonicalWorld) {
            throw new Error(
                `CIFWorld is not loaded for Story ${storyAlias}`
            );
        }

        const canonicalRoomId = this.CanonicalRoomId(
            storyAlias,
            room?.canonical_room_id || room?.id
        );
        const liveRoom = canonicalWorld.rooms.get(canonicalRoomId);

        if (!liveRoom) {
            throw new Error(
                `Unknown canonical room ${canonicalRoomId} for Story ` +
                storyAlias
            );
        }

        Object.assign(liveRoom, room, {
            id: `${storyAlias}:${canonicalRoomId}`,
            canonical_room_id: canonicalRoomId,
            game: storyAlias,
            story: storyAlias
        });

        const authoredMap =
            canonicalWorld.worldData.map &&
            typeof canonicalWorld.worldData.map === 'object'
                ? canonicalWorld.worldData.map
                : {};
        const authoredRooms =
            authoredMap.rooms && typeof authoredMap.rooms === 'object'
                ? authoredMap.rooms
                : {};

        authoredRooms[canonicalRoomId] = liveRoom;
        canonicalWorld.worldData.map = {
            ...authoredMap,
            rooms: authoredRooms
        };
        worldDataByGame[storyAlias] = canonicalWorld.worldData;

        return liveRoom;
    }
}

window.CIFWorld = CIFWorld;
console.info('[CIF World] canonical authoring World boundary loaded');
