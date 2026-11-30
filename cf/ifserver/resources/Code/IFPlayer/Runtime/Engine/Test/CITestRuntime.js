// Test runtime orchestration owns Test authority selection and world installation.
// Player supplies the live scene manager and Player services; it does not choose
// Local/Cloud world authority or construct Test worlds.

class CITestRuntime {
    static ActiveHostedStory(storyWorld) {
        if (!(storyWorld?.hostedStories instanceof Map)) {
            return storyWorld;
        }
        const activeStory = String(
            typeof activeGameKey === 'function'
                ? activeGameKey()
                : (window.CINTERFORGE_IF_SELECTED_STORY || window.CINTERFORGE_IF_ACTIVE_GAME || '')
        ).trim();
        if (!activeStory) {
            throw new Error('Local Test Frobozz player entry requires an active hosted Story');
        }
        const hostedStory = storyWorld.hostedStories.get(activeStory);
        if (!hostedStory) {
            throw new Error(`Local Test Frobozz has no hosted Story presentation: ${activeStory}`);
        }
        return hostedStory;
    }

    static Dispose() {
        // Dispose whichever Test world is active before Player destroys the Babylon
        // scene and input context. Local Test owns CITestStoryWorld directly, and
        // its Dispose wrapper persists the current authored-world Test view. Build
        // and combat modes continue to own CITestRegressionWorld.
        window.CIGameState?.CapturePlayer?.();
        window.CITestStoryWorld?.current?.Dispose?.();
        window.CITestRegressionWorld?.current?.Dispose?.();
    }

    static async InstallStoryCastleAndRooms({ scene, regressionWorld = null, mapUrl = null, canonicalWorld = null, standalone = false } = {}) {
        if (!scene) {
            throw new Error('InstallStoryCastleAndRooms requires a scene');
        }
        if (!window.CITestStoryWorld?.Install) {
            throw new Error('CITestStoryWorld.js is not loaded');
        }
        const storyWorld = await window.CITestStoryWorld.Install({ scene, regressionWorld, mapUrl, canonicalWorld, standalone });
        if (!storyWorld?.root || !storyWorld.storyId) {
            throw new Error('Story castle and rooms failed to install');
        }
        return storyWorld;
    }

    static PlaceStoryCastleAndRooms({ storyWorld, regressionWorld, host }) {
        const BABYLON = window.CINTERFORGE_RPG_BABYLON;
        const root = storyWorld?.root;

        // Map/Test keeps both presentations resident.  Applying the Test placement
        // more than once would nest another 1/16 presentation transform around the
        // same Story and progressively destroy its scale/position.  A live
        // presentationRoot means this Story is already attached to the Holo anchor.
        if (storyWorld?.presentationRoot && !storyWorld.presentationRoot.isDisposed?.()) {
            return storyWorld.presentationRoot;
        }

        if (!BABYLON) {
            throw new Error('Story castle placement requires the shared Babylon runtime');
        }
        if (!root) {
            throw new Error('Story castle root is unavailable');
        }

        /*
         * TEST PRESENTATION WORLD TRANSFORM
         * ---------------------------------
         * The authored story uses the large Map authoring unit system. Testing
         * Grounds/gameplay uses the historical RPG presentation scale. Apply that
         * conversion to the ENTIRE loaded story assembly as one rigid world-space
         * operation: generated rooms, canonical Terrain/castle roots, assigned
         * content, and the baked Terrain collision carriers. The semantic Ground
         * attachment point is the pivot, so the already-resolved seam with Testing
         * Grounds does not move. Never scale only Terrain/Blockify geometry.
         */
        // Placement owns the Story-to-gameplay unit conversion. Preserve every
        // authored transform INSIDE the Story exactly as authored (including Terrain
        // scale, room placement, and content offsets), then scale that complete Story
        // hierarchy once as a unit when it is attached to Testing Grounds. Do not
        // compensate for an individual Terrain scale here; doing so changes the Story
        // coordinate contract instead of scaling the placed Story as a whole.
        const presentationScale = 1 / 16;
        const destinationAnchor = regressionWorld?.loadedWorldAttachmentAnchor?.clone?.();
        if (!destinationAnchor) {
            throw new Error('Story placement requires the Testing Grounds Holo front destination anchor');
        }

        // CITestRegressionWorld already resolved the loaded Story Ground before
        // Testing Grounds was attached. Preserve that established semantic placement
        // contract; do not rediscover Floor overlays or invent another anchor here.
        const storySourceAnchor = regressionWorld?.loadedWorldGroundAnchor?.clone?.();
        if (!storySourceAnchor) {
            throw new Error('Story placement requires the already-resolved loaded World Ground anchor');
        }

        /*
         * Put every independent Story branch under ONE presentation transform before
         * applying scale. This is deliberately above both generated rooms and the
         * live Map Terrain roots. Scaling sibling roots independently is the wrong
         * transform-stack level: it can preserve their individual pivots while
         * changing their relationship to one another. The presentation root is the
         * single Story-world unit conversion. Testing Grounds is not parented here.
         */
        const presentationRoot = new BABYLON.TransformNode(
            `cinterforge-story-presentation-${storyWorld.storyId}`,
            storyWorld.scene
        );
        presentationRoot.position.copyFrom(destinationAnchor);
        presentationRoot.metadata = {
            ...(presentationRoot.metadata || {}),
            cinterforgeStoryPresentation: true,
            authoredSourceAnchor: {
                x: storySourceAnchor.x,
                y: storySourceAnchor.y,
                z: storySourceAnchor.z
            }
        };

        // The placement transform sits OUTSIDE the complete Story realization.
        // Do not discover scene nodes and do not scale Story children individually.
        // CITestStoryWorld already tells us exactly what belongs to this Story:
        // its generated Story root, its exact Terrain instances, and its baked
        // Terrain collision carriers. Parent those authoritative top-level pieces
        // under one outer placement node, preserve their authored world transforms,
        // then scale only that outer node.
        const storyBranches = [];
        const addStoryBranch = node => {
            if (!node || node === presentationRoot || storyBranches.includes(node)) {
                return;
            }
            storyBranches.push(node);
        };

        addStoryBranch(root);

        const liveTerrainInstances = (storyWorld.creativeTerrains || []).filter(terrainInstance => {
            const terrainMesh = terrainInstance?.mesh || terrainInstance?.meshes?.[0];
            return terrainMesh?.getScene?.() === storyWorld.scene;
        });
        for (const terrainInstance of liveTerrainInstances) {
            addStoryBranch(terrainInstance.root || terrainInstance.mesh?.parent || terrainInstance.mesh);
        }

        for (const mesh of storyWorld.meshes || []) {
            if (mesh?.metadata?.storyTerrainCollider === true && !mesh.parent) {
                addStoryBranch(mesh);
            }
        }

        // A Story-owned branch may already be beneath another Story-owned branch.
        // Only parent the outermost branches so the common placement transform is
        // inherited exactly once.
        const topLevelStoryBranches = storyBranches.filter(candidate => {
            let ancestor = candidate.parent;
            while (ancestor) {
                if (storyBranches.includes(ancestor)) {
                    return false;
                }
                ancestor = ancestor.parent;
            }
            return true;
        });

        const terrainScaleBeforePlacement=liveTerrainInstances.map(terrainInstance=>{
            terrainInstance.root?.computeWorldMatrix?.(true);
            const worldMatrix=terrainInstance.root?.getWorldMatrix?.();
            const origin=worldMatrix ? BABYLON.Vector3.TransformCoordinates(BABYLON.Vector3.Zero(),worldMatrix) : null;
            const unitX=worldMatrix ? BABYLON.Vector3.TransformCoordinates(new BABYLON.Vector3(1,0,0),worldMatrix) : null;
            return {
                id:String(terrainInstance.id||''),
                worldUnitX:origin&&unitX?BABYLON.Vector3.Distance(origin,unitX):null
            };
        });

        const presentationRestoreEntries = [];
        for (const storyBranch of topLevelStoryBranches) {
            storyBranch.computeWorldMatrix?.(true);
            const branchWorldPosition = storyBranch.getAbsolutePosition?.().clone?.() || storyBranch.position.clone();
            const branchWorldScaling = storyBranch.absoluteScaling?.clone?.() || storyBranch.scaling.clone();
            const branchWorldRotation = storyBranch.absoluteRotationQuaternion?.clone?.();

            const presentationRestoreEntry = {
                node: storyBranch,
                parent: storyBranch.parent || null,
                position: storyBranch.position.clone(),
                scaling: storyBranch.scaling.clone(),
                rotation: storyBranch.rotation?.clone?.() || null,
                rotationQuaternion: storyBranch.rotationQuaternion?.clone?.() || null
            };
            presentationRestoreEntries.push(presentationRestoreEntry);

            // The restore entry belongs to the presented node itself. Persistence can
            // run while another hosted Story is current, so looking it up through the
            // global current Story is not a stable ownership relationship. Keep the
            // exact pre-presentation transform on the runtime node that owns it.
            storyBranch.metadata = storyBranch.metadata || {};
            storyBranch.metadata.cinterforgeAuthoredRestoreEntry = presentationRestoreEntry;

            // Parent assignment is followed by explicit restoration of the branch's
            // pre-parent world transform relative to the anchor. This keeps the exact
            // authored castle/room relationship before the one common scale is applied.
            storyBranch.parent = presentationRoot;
            storyBranch.position.copyFrom(branchWorldPosition.subtract(storySourceAnchor));
            storyBranch.scaling.copyFrom(branchWorldScaling);
            if (branchWorldRotation && storyBranch.rotationQuaternion) {
                storyBranch.rotationQuaternion.copyFrom(branchWorldRotation);
            }
            storyBranch.computeWorldMatrix?.(true);
        }

        presentationRoot.scaling.setAll(presentationScale);

        presentationRoot.computeWorldMatrix?.(true);
        for (const storyBranch of topLevelStoryBranches) {
            storyBranch.computeWorldMatrix?.(true);
            for (const node of storyBranch.getDescendants?.(false) || []) {
                node.computeWorldMatrix?.(true);
                node.refreshBoundingInfo?.();
            }
        }

        // Fail loudly if the live Map-shader Terrain did not actually inherit the
        // Story placement scale.  The shader uses worldViewProjection, so a Terrain
        // whose world-unit size is unchanged is not under the transform we intended.
        const terrainScaleAfterPlacement=liveTerrainInstances.map(terrainInstance=>{
            terrainInstance.root?.computeWorldMatrix?.(true);
            const worldMatrix=terrainInstance.root?.getWorldMatrix?.();
            const origin=worldMatrix ? BABYLON.Vector3.TransformCoordinates(BABYLON.Vector3.Zero(),worldMatrix) : null;
            const unitX=worldMatrix ? BABYLON.Vector3.TransformCoordinates(new BABYLON.Vector3(1,0,0),worldMatrix) : null;
            return {
                id:String(terrainInstance.id||''),
                worldUnitX:origin&&unitX?BABYLON.Vector3.Distance(origin,unitX):null
            };
        });
        for (let terrainIndex=0;terrainIndex<terrainScaleBeforePlacement.length;terrainIndex+=1) {
            const before=terrainScaleBeforePlacement[terrainIndex];
            const after=terrainScaleAfterPlacement.find(value=>value.id===before.id);
            if (!Number.isFinite(before.worldUnitX)||!Number.isFinite(after?.worldUnitX)) {
                continue;
            }
            // Terrain is part of the authored Story world. Test applies the same
            // Story-to-gameplay presentation scale to Terrain that it applies to
            // rooms and every other authored branch. The Terrain's local authored
            // scale (for Dracula, 9) remains intact on the Terrain node; its world
            // scale therefore changes by presentationScale (for Dracula, 1/16).
            const expected=before.worldUnitX*presentationScale;
            const tolerance=Math.max(1e-6,Math.abs(expected)*1e-4);
            if (Math.abs(after.worldUnitX-expected)>tolerance) {
                throw new Error(`Story placement failed to preserve live Terrain scale ${before.id}: before=${before.worldUnitX} after=${after.worldUnitX} expected=${expected}`);
            }
        }

        // The source anchor is a point in the pre-placement Story coordinate system,
        // not a render node that should be reparented into Test. The common Story
        // placement root maps that point to its origin and then positions that origin
        // at the Holo front, so verify the transform contract mathematically instead
        // of expecting the Map Floor overlay itself to move.
        const placedGroundAnchor = presentationRoot.position.clone();
        const placementError = BABYLON.Vector3.Distance(placedGroundAnchor, destinationAnchor);
        if (placementError > 0.000001) {
            throw new Error(`Story placement transform did not preserve the Holo destination: distance=${placementError}`);
        }

        storyWorld.presentationRoot = presentationRoot;
        storyWorld.presentationRestoreEntries = presentationRestoreEntries;

        host?.Log?.('info', 'Story world presentation transform applied', {
            scale: presentationScale,
            sourceAnchor: storySourceAnchor.asArray?.() || [storySourceAnchor.x, storySourceAnchor.y, storySourceAnchor.z],
            destinationAnchor: destinationAnchor.asArray?.() || [destinationAnchor.x, destinationAnchor.y, destinationAnchor.z],
            presentationRoot: presentationRoot.name,
            transformedRoots: topLevelStoryBranches.map(node => String(node?.name || '')),
            terrainScaleBeforePlacement,
            terrainScaleAfterPlacement,
            placedGroundAnchor: placedGroundAnchor.asArray?.() || [placedGroundAnchor.x,placedGroundAnchor.y,placedGroundAnchor.z]
        });

        // Physics is runtime state.  The Story has just moved from authored Map
        // coordinates into the scaled Holo presentation, so any Terrain collider
        // baked before this transform is now in the wrong coordinate system.  Drop
        // those pre-placement Terrain carriers; below we rebuild Terrain collision
        // from the FINAL rendered Blockify triangles in Test world space.
        for (const terrainInstance of liveTerrainInstances) {
            for (const terrainMesh of (terrainInstance.meshes || [terrainInstance.mesh]).filter(Boolean)) {
                const oldAggregate = terrainMesh.metadata?.cinterforgeTerrainPhysicsAggregate ||
                    terrainMesh.metadata?.cinterforgeSharedPhysicsAggregate || null;
                const oldCollisionMesh = terrainMesh.metadata?.cinterforgeTerrainCollisionMesh || null;
                try { oldAggregate?.dispose?.(); } catch (_) {}
                try { terrainMesh.physicsBody?.dispose?.(); } catch (_) {}
                try { oldCollisionMesh?.dispose?.(false, true); } catch (_) {}
                if (terrainMesh.metadata) {
                    terrainMesh.metadata.cinterforgeTerrainPhysicsAggregate = null;
                    terrainMesh.metadata.cinterforgeSharedPhysicsAggregate = null;
                    terrainMesh.metadata.cinterforgeTerrainCollisionMesh = null;
                }
            }
        }

        for (const aggregate of storyWorld.physics || []) {
            try {
                aggregate.dispose?.();
            } catch (_) {
            }
        }
        storyWorld.physics.length = 0;

        if (BABYLON.PhysicsAggregate && BABYLON.PhysicsShapeType) {
            // Generated Test rooms/connectors already live under the final Story
            // presentation hierarchy and can rebuild their normal static bodies.
            // Pre-placement Terrain carriers are intentionally excluded here.
            for (const mesh of storyWorld.meshes || []) {
                if (mesh?.metadata?.regressionCollidable !== true || mesh?.metadata?.storyTerrainCollider === true) {
                    continue;
                }
                let physicsShapeType = BABYLON.PhysicsShapeType.BOX;
                if (mesh.metadata?.storyPhysicsShape === 'mesh') {
                    physicsShapeType = BABYLON.PhysicsShapeType.MESH;
                }
                const aggregate = new BABYLON.PhysicsAggregate(
                    mesh,
                    physicsShapeType,
                    { mass: 0, friction: 0.9, restitution: 0 },
                    storyWorld.scene
                );
                storyWorld.physics.push(aggregate);
            }

            // Havok mesh shapes must not depend on a scaled/reparented render mesh.
            // Bake each resident Blockified Terrain mesh through its FINAL Test world
            // matrix into an identity collision carrier.  This makes the castle's
            // visible Holo placement and its collision triangles exactly identical.
            for (const terrainInstance of liveTerrainInstances) {
                for (const terrainMesh of (terrainInstance.meshes || [terrainInstance.mesh]).filter(Boolean)) {
                    if (terrainMesh.getTotalVertices?.() <= 0) continue;
                    terrainMesh.computeWorldMatrix?.(true);
                    const worldMatrix = terrainMesh.getWorldMatrix?.();
                    const sourcePositions = terrainMesh.getVerticesData?.(BABYLON.VertexBuffer.PositionKind) || [];
                    const sourceIndices = terrainMesh.getIndices?.() || [];
                    if (!worldMatrix || !sourcePositions.length || !sourceIndices.length) continue;

                    const worldPositions = [];
                    for (let offset = 0; offset < sourcePositions.length; offset += 3) {
                        const localVertex = new BABYLON.Vector3(
                            sourcePositions[offset],
                            sourcePositions[offset + 1],
                            sourcePositions[offset + 2]
                        );
                        const worldVertex = BABYLON.Vector3.TransformCoordinates(localVertex, worldMatrix);
                        worldPositions.push(worldVertex.x, worldVertex.y, worldVertex.z);
                    }
                    const collisionIndices = Array.from(sourceIndices);
                    for (let offset = 0; offset < collisionIndices.length; offset += 3) {
                        const swap = collisionIndices[offset + 1];
                        collisionIndices[offset + 1] = collisionIndices[offset + 2];
                        collisionIndices[offset + 2] = swap;
                    }

                    const collisionMesh = new BABYLON.Mesh(
                        `story-terrain-test-collider-${String(terrainInstance.id || terrainMesh.name || 'terrain')}`,
                        storyWorld.scene
                    );
                    const vertexData = new BABYLON.VertexData();
                    vertexData.positions = worldPositions;
                    vertexData.indices = collisionIndices;
                    vertexData.applyToMesh(collisionMesh, false);
                    collisionMesh.isVisible = false;
                    collisionMesh.visibility = 0;
                    collisionMesh.isPickable = false;
                    collisionMesh.metadata = {
                        storyWorld: storyWorld.storyId,
                        storyTerrainCollider: true,
                        regressionCollidable: true,
                        storyPhysicsShape: 'mesh',
                        testWorldSpaceCollider: true
                    };
                    collisionMesh.computeWorldMatrix?.(true);

                    const aggregate = new BABYLON.PhysicsAggregate(
                        collisionMesh,
                        BABYLON.PhysicsShapeType.MESH,
                        { mass: 0, friction: 0.9, restitution: 0 },
                        storyWorld.scene
                    );
                    storyWorld.meshes.push(collisionMesh);
                    storyWorld.physics.push(aggregate);
                    terrainMesh.metadata = {
                        ...(terrainMesh.metadata || {}),
                        cinterforgeTerrainPhysicsAggregate: aggregate,
                        cinterforgeTerrainCollisionMesh: collisionMesh
                    };
                    if (terrainInstance === storyWorld.creativeTerrain) {
                        storyWorld.castlePhysics = aggregate;
                    }
                }
            }
        }

        const entryStoryWorld = this.ActiveHostedStory(storyWorld);
        const entryRoomId = String(entryStoryWorld?.entryRoomId || '').trim();
        const entryFloor = (entryStoryWorld?.meshes || []).find(mesh =>
            mesh?.name === `story-room-${entryRoomId}-floor`
        );
        entryFloor?.computeWorldMatrix?.(true);
        entryFloor?.refreshBoundingInfo?.();
        const entryBounds = entryFloor?.getBoundingInfo?.()?.boundingBox;

        host?.Log?.('info', 'Story world retained exact authored Map transforms', {
            coordinateContract: 'one resident world; Map keeps authored XYZ; Test applies reversible whole-Story Holo presentation transform',
            entryRoomId,
            rootPosition: root.position.asArray?.() || [root.position.x, root.position.y, root.position.z],
            rootScale: root.scaling.asArray?.() || [root.scaling.x, root.scaling.y, root.scaling.z],
            entryFloor: entryBounds ? {
                min: entryBounds.minimumWorld.asArray(),
                max: entryBounds.maximumWorld.asArray()
            } : null,
            regressionWorldPresent: !!regressionWorld
        });
    }


    static PlacePlayerAtStoryEntry({ storyWorld, movement, host } = {}) {
        const BABYLON = window.CINTERFORGE_RPG_BABYLON;
        const aggregate = movement?.dummyAggregate;
        const carrier = aggregate?.transformNode;
        const entryStoryWorld = this.ActiveHostedStory(storyWorld);
        const entryRoomId = String(entryStoryWorld?.entryRoomId || '').trim();
        const entryCenter = entryRoomId ? entryStoryWorld?.roomCenters?.get?.(entryRoomId) : null;

        if (!BABYLON || !aggregate?.body || !carrier) {
            throw new Error('Local Test entry placement requires the unified Player runtime');
        }
        if (!entryCenter) {
            throw new Error(`Local Test has no canonical entry-room position: ${entryRoomId || '<none>'}`);
        }

        entryStoryWorld.root?.computeWorldMatrix?.(true);
        const entryPosition = BABYLON.Vector3.TransformCoordinates(
            entryCenter,
            entryStoryWorld.root.getWorldMatrix()
        );

        // The room center is authored on the room floor plane. Put the capsule far
        // enough above it to begin clear of room geometry, then let normal movement
        // physics settle the player onto the floor.
        const playerHalfHeight = Math.max(0.1, Number(aggregate.playerHalfHeight) || 0.9);
        entryPosition.y += playerHalfHeight + 0.1;

        aggregate.fallRecoveryEnabled = false;
        aggregate.jumpToPosition?.(entryPosition.x, entryPosition.y, entryPosition.z);
        carrier.position.copyFrom(entryPosition);
        carrier.rotationQuaternion = BABYLON.Quaternion.Identity();
        carrier.rotation?.copyFromFloats?.(0, 0, 0);
        carrier.computeWorldMatrix?.(true);
        aggregate.body.setTargetTransform?.(entryPosition, BABYLON.Quaternion.Identity());
        aggregate.body.setLinearVelocity?.(BABYLON.Vector3.Zero());
        aggregate.body.setAngularVelocity?.(BABYLON.Vector3.Zero());

        movement.airborne = false;
        movement.groundStickApplied = false;
        movement.noGroundBeforeMs = 0;
        movement.ladderDetached = false;

        aggregate.resetToSpawn = () => {
            this.PlacePlayerAtStoryEntry({ storyWorld, movement, host });
        };

        host?.Log?.('info', 'Local Test player placed at canonical story entry', {
            projectStoryId: storyWorld.storyId,
            storyId: entryStoryWorld.storyId,
            game: entryStoryWorld.game,
            entryRoomId,
            position: entryPosition.asArray()
        });
    }

    static RestoreSavedTestView({ storyWorld, movement, host } = {}) {
        const BABYLON = window.CINTERFORGE_RPG_BABYLON;
        const playerBody = movement?.dummyAggregate;
        const carrier = playerBody?.transformNode;
        const camera = movement?.sourceCamera;
        const gameKey = String(typeof activeGameKey === 'function' ? activeGameKey() : (window.CINTERFORGE_IF_SELECTED_STORY || window.CINTERFORGE_IF_ACTIVE_GAME || 'world')).trim() || 'world';
        const storageKey = `cinterforge.ifplayer.test-view.v3:${gameKey}`;
        const legacyStorageKey = `cinterforge.ifplayer.test-view.v2:${gameKey}`;

        if (!BABYLON || !playerBody?.body || !carrier) {
            throw new Error('Local Test saved-view restore requires the unified Player runtime');
        }

        let savedView = null;
        try {
            let value = JSON.parse(localStorage.getItem(storageKey) || 'null');
            if (!value) {
                value = JSON.parse(localStorage.getItem(legacyStorageKey) || 'null');
            }
            const finiteVector = vector => Array.isArray(vector) && vector.length === 3 && vector.every(Number.isFinite);
            if (finiteVector(value?.playerPosition) && finiteVector(value?.cameraPosition) && finiteVector(value?.cameraTarget)) {
                const isCurrentFrame = value?.coordinateFrame === 'authored-world-v1';
                const centers = Array.from(storyWorld?.roomCenters?.values?.() || []);
                const position = value.playerPosition;
                const nearAuthoredRooms = centers.some(center => {
                    const dx = Number(position[0]) - Number(center?.x);
                    const dz = Number(position[2]) - Number(center?.z);
                    return Number.isFinite(dx) && Number.isFinite(dz) && Math.hypot(dx, dz) <= 250;
                });
                if (isCurrentFrame || nearAuthoredRooms) savedView = value;
            }
        } catch (_) {
        }

        if (!savedView) {
            host?.Log?.('info', 'Local Test has no saved Test view; preserving existing Test position', { storageKey });
            return false;
        }

        const playerPosition = new BABYLON.Vector3(...savedView.playerPosition);
        playerBody.fallRecoveryEnabled = false;
        playerBody.jumpToPosition?.(playerPosition.x, playerPosition.y, playerPosition.z);
        carrier.position.copyFrom(playerPosition);
        carrier.computeWorldMatrix?.(true);
        playerBody.body.setTargetTransform?.(playerPosition, carrier.rotationQuaternion || BABYLON.Quaternion.Identity());
        playerBody.body.setLinearVelocity?.(BABYLON.Vector3.Zero());
        playerBody.body.setAngularVelocity?.(BABYLON.Vector3.Zero());
        movement.airborne = false;
        movement.groundStickApplied = false;
        movement.noGroundBeforeMs = 0;

        if (camera) {
            const cameraPosition = new BABYLON.Vector3(...savedView.cameraPosition);
            const cameraTarget = new BABYLON.Vector3(...savedView.cameraTarget);
            camera.upVector?.copyFromFloats?.(0, 1, 0);
            camera.setTarget?.(cameraTarget);
            if (typeof camera.setPosition === 'function') {
                camera.setPosition(cameraPosition);
            } else {
                camera.position?.copyFrom?.(cameraPosition);
            }
            camera.getViewMatrix?.(true);

            const savedLook = cameraTarget.subtract(cameraPosition);
            if (savedLook.lengthSquared() > 1e-8) {
                savedLook.normalize();
                const restoredYaw = Math.atan2(savedLook.x, savedLook.z);
                const restoredPitch = Math.atan2(savedLook.y, Math.max(1e-8, Math.hypot(savedLook.x, savedLook.z)));
                window.CIFPlayerInput?.SetRPGLookDirection?.(restoredYaw, restoredPitch);
            }
        }

        window.CIFPlayerInput?.SetRPGFlying?.(savedView.flying === true);
        window.CIFPlayerInput?.SetRPGFirstPerson?.(savedView.firstPerson !== false);
        playerBody.fallRecoveryEnabled = true;

        host?.Log?.('info', 'Local Test restored saved Test view', {
            storageKey,
            playerPosition: savedView.playerPosition,
            cameraPosition: savedView.cameraPosition,
            cameraTarget: savedView.cameraTarget,
            flying: savedView.flying === true,
            firstPerson: savedView.firstPerson !== false
        });
        return true;
    }


    static InstallLocalTestViewPersistence({ storyWorld, movement, host } = {}) {
        const gameKey = String(typeof activeGameKey === 'function' ? activeGameKey() : (window.CINTERFORGE_IF_SELECTED_STORY || window.CINTERFORGE_IF_ACTIVE_GAME || 'world')).trim() || 'world';
        const storageKey = `cinterforge.ifplayer.test-view.v3:${gameKey}`;
        const save = () => {
            const player = movement?.dummyAggregate?.transformNode?.position;
            const camera = movement?.sourceCamera;
            const target = camera?.getTarget?.();
            if (!player || !camera?.position || !target) return;
            const values = [player.x, player.y, player.z, camera.position.x, camera.position.y, camera.position.z, target.x, target.y, target.z];
            if (!values.every(Number.isFinite)) return;
            const view = {
                coordinateFrame: 'authored-world-v1',
                playerPosition: [player.x, player.y, player.z],
                cameraPosition: [camera.position.x, camera.position.y, camera.position.z],
                cameraTarget: [target.x, target.y, target.z],
                flying: window.CIFPlayerInput?.IsRPGFlying?.() === true,
                firstPerson: window.CIFPlayerInput?.IsRPGFirstPerson?.() === true
            };
            try { localStorage.setItem(storageKey, JSON.stringify(view)); } catch (_) {}
        };
        let lastSignature = '';
        const timer = window.setInterval(() => {
            const player = movement?.dummyAggregate?.transformNode?.position;
            const camera = movement?.sourceCamera;
            const target = camera?.getTarget?.();
            if (!player || !camera?.position || !target) return;
            const signature = JSON.stringify([
                player.x, player.y, player.z,
                camera.position.x, camera.position.y, camera.position.z,
                target.x, target.y, target.z,
                window.CIFPlayerInput?.IsRPGFlying?.() === true,
                window.CIFPlayerInput?.IsRPGFirstPerson?.() === true
            ]);
            if (signature === lastSignature) return;
            lastSignature = signature;
            save();
        }, 500);
        const originalDispose = storyWorld?.Dispose?.bind(storyWorld);
        if (storyWorld && originalDispose) {
            storyWorld.Dispose = () => {
                window.clearInterval(timer);
                save();
                originalDispose();
            };
        }
        host?.Log?.('info', 'Local Test view persistence installed', { storageKey });
    }


    static EnsureAuthoredWorldPhysics({ scene, world, host } = {}) {
        if (!scene || !world) {
            throw new Error('Authored-world physics requires the live Babylon scene and World adapter');
        }
        if (world.__authoredPhysicsInstalled === true) {
            return world.physics || [];
        }

        const BABYLON = window.CINTERFORGE_RPG_BABYLON || window.BABYLON;
        if (!BABYLON?.PhysicsAggregate || !BABYLON?.PhysicsShapeType) {
            throw new Error('Authored-world physics requires Babylon PhysicsAggregate support');
        }
        if (!scene.getPhysicsEngine?.()) {
            throw new Error('Authored-world physics requires the shared Havok engine');
        }

        const collisionMeshes = new Set();

        // Room geometry already exists in Map. Test adds physics bodies to those
        // exact resident meshes; it never creates a second room presentation.
        for (const room of world.map?.rooms || []) {
            const roomId = String(room?.canonical_room_id || room?.id || '').trim();
            if (!roomId) {
                continue;
            }
            const roomNode = window.babylonRoomNodes?.get?.(roomId) ||
                (typeof babylonRoomNodes !== 'undefined' ? babylonRoomNodes.get(roomId) : null);
            if (!roomNode) {
                continue;
            }
            for (const node of roomNode.getDescendants?.(false) || []) {
                if (node?.getTotalVertices?.() > 0) {
                    collisionMeshes.add(node);
                }
            }
        }

        // Terrain is also shared authored geometry. Attach static mesh collision to
        // the already-loaded Blockify representation instead of loading another one.
        for (const instance of window.CIFMapTerrain?.instances || []) {
            for (const mesh of instance?.meshes || []) {
                if (mesh?.getScene?.() === scene && mesh.getTotalVertices?.() > 0) {
                    collisionMeshes.add(mesh);
                }
            }
        }

        if (!collisionMeshes.size) {
            throw new Error('Test found no resident authored Map geometry to make collidable');
        }

        const physics = [];
        for (const mesh of collisionMeshes) {
            const aggregate = new BABYLON.PhysicsAggregate(
                mesh,
                BABYLON.PhysicsShapeType.MESH,
                { mass: 0, friction: 0.9, restitution: 0 },
                scene
            );
            mesh.metadata = {
                ...(mesh.metadata || {}),
                cinterforgeSharedPhysicsAggregate: aggregate
            };
            physics.push(aggregate);
        }

        world.physics = physics;
        world.meshes = [...collisionMeshes];
        world.__authoredPhysicsInstalled = true;
        host?.Log?.('info', 'Test physics attached to resident authored Map geometry', {
            collisionMeshes: collisionMeshes.size,
            roomCount: world.map?.rooms?.length || 0,
            terrainCount: window.CIFMapTerrain?.instances?.length || 0
        });
        return physics;
    }


    static async AttachToLiveWorld({ scene, host, world } = {}) {
        if (!scene || !host || !world?.root) {
            throw new Error('CITestRuntime.AttachToLiveWorld requires the realized CIFWorld');
        }
        const movement = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT;
        if (!movement?.dummyAggregate?.transformNode || movement.scene !== scene) {
            throw new Error('RPG components are not attached to the live CIFWorld scene');
        }
        if (!window.CIPlayerInventory?.Install || !window.CIPlayerInteraction?.Install) {
            throw new Error('RPG gameplay component modules are unavailable');
        }
        window.CIPlayerInventory.Install({ scene, world });
        window.CIPlayerInteraction.Install({ scene, world });
        window.CIPlayerTime?.Install?.({ scene, world });

        // Historical Test room geometry owns its own static PhysicsAggregates.
        // Do not manufacture collision from Map's translucent authoring placeholders
        // when the precomputed Test room presentation is available.
        if (world.roomsOnly !== true) {
            this.EnsureAuthoredWorldPhysics({ scene, world, host });
        }

        const restored = window.CIGameState?.RestorePlayer?.({ movement }) === true;
        const resetToStoryEntry = () => this.PlacePlayerAtStoryEntry({ storyWorld: world, movement, host });
        if (!restored) {
            resetToStoryEntry();
            window.CIFPlayerInput?.SetRPGFirstPerson?.(true);
            window.CIGameState?.CapturePlayer?.({ movement });
        }
        // Fall/death recovery belongs to the active Story, not the additive
        // Testing Grounds fixture layer that was attached earlier.
        if (movement.dummyAggregate) {
            movement.dummyAggregate.resetToSpawn = resetToStoryEntry;
        }
        movement.dummyAggregate?.activateWorldPhysics?.();
        movement.dummyAggregate.fallRecoveryEnabled = true;
        host.Log?.('info', 'RPG components attached to CIFWorld', {
            storyId: world.storyId,
            rooms: world.map?.rooms?.length || 0,
            meshes: world.meshes?.length || 0,
            restoredGameState: restored
        });
        return world;
    }


    static AuthoredTransformForPresentedNode(node) {
        const presentationRoot = node?.parent;
        if (presentationRoot?.metadata?.cinterforgeStoryPresentation !== true) {
            return null;
        }

        /*
         * Test presentation coordinates are never authored coordinates.  The exact
         * authored transform was captured before the Story branch was parented under
         * the Test presentation root, so persistence must use that captured transform
         * verbatim.  Do not reconstruct authored coordinates by adding/subtracting the
         * Test anchor: that makes presentation math capable of corrupting WorldData.
         *
         * An intentional Terrain edit in Test calls CommitPresentedNodeToAuthoredRestore,
         * which updates this restore entry first.  Therefore the restore entry remains
         * the single authored transform for both passive Test presentation and edits.
         */
        const restoreEntry = node?.metadata?.cinterforgeAuthoredRestoreEntry || null;
        if (!restoreEntry || restoreEntry.node !== node) {
            throw new Error('Presented Story node has no authored restore entry');
        }

        const rotation = restoreEntry.rotationQuaternion
            ? restoreEntry.rotationQuaternion.toEulerAngles()
            : restoreEntry.rotation;
        return {
            position: [
                Number(restoreEntry.position?.x || 0),
                Number(restoreEntry.position?.y || 0),
                Number(restoreEntry.position?.z || 0)
            ],
            rotation_y: Number(rotation?.y || 0),
            scale: Number(restoreEntry.scaling?.x || 1)
        };
    }

    static CommitPresentedNodeToAuthoredRestore(node) {
        const presentationRoot = node?.parent;
        const presentationMetadata = presentationRoot?.metadata;
        if (presentationMetadata?.cinterforgeStoryPresentation !== true) {
            return null;
        }
        const sourceAnchor = presentationMetadata.authoredSourceAnchor;
        if (!sourceAnchor) {
            throw new Error('Presented Story node is missing its authored source anchor');
        }

        const restoreEntry = node?.metadata?.cinterforgeAuthoredRestoreEntry || null;
        if (!restoreEntry || restoreEntry.node !== node) {
            throw new Error('Presented Story node has no authored restore entry');
        }

        // This conversion is permitted only for an explicit authored edit.  Passive
        // Test presentation never calls it; generic persistence reads restoreEntry.
        const rotation = node.rotationQuaternion
            ? node.rotationQuaternion.toEulerAngles()
            : node.rotation;
        const authoredTransform = {
            position: [
                node.position.x + Number(sourceAnchor.x || 0),
                node.position.y + Number(sourceAnchor.y || 0),
                node.position.z + Number(sourceAnchor.z || 0)
            ],
            rotation_y: Number(rotation?.y || 0),
            scale: Number(node.scaling?.x || 1)
        };

        restoreEntry.position.set(
            authoredTransform.position[0],
            authoredTransform.position[1],
            authoredTransform.position[2]
        );
        restoreEntry.scaling.setAll(authoredTransform.scale);
        if (restoreEntry.rotationQuaternion) {
            const BABYLON = window.CINTERFORGE_RPG_BABYLON;
            restoreEntry.rotationQuaternion.copyFrom(
                BABYLON.Quaternion.FromEulerAngles(0, authoredTransform.rotation_y, 0)
            );
        } else if (restoreEntry.rotation) {
            restoreEntry.rotation.y = authoredTransform.rotation_y;
        }
        return authoredTransform;
    }

    static RestoreStoryMapTransform(storyWorld) {
        if (!storyWorld?.presentationRoot) {
            return false;
        }
        for (const entry of storyWorld.presentationRestoreEntries || []) {
            const node = entry?.node;
            if (!node || node.isDisposed?.()) {
                continue;
            }
            node.parent = entry.parent || null;
            node.position.copyFrom(entry.position);
            node.scaling.copyFrom(entry.scaling);
            if (entry.rotationQuaternion) {
                if (!node.rotationQuaternion) {
                    node.rotationQuaternion = entry.rotationQuaternion.clone();
                } else {
                    node.rotationQuaternion.copyFrom(entry.rotationQuaternion);
                }
            } else {
                node.rotationQuaternion = null;
                if (entry.rotation) {
                    node.rotation.copyFrom(entry.rotation);
                }
            }
            if (node.metadata?.cinterforgeAuthoredRestoreEntry === entry) {
                delete node.metadata.cinterforgeAuthoredRestoreEntry;
            }
            node.computeWorldMatrix?.(true);
            for (const descendant of node.getDescendants?.(false) || []) {
                descendant.computeWorldMatrix?.(true);
                descendant.refreshBoundingInfo?.();
            }
        }
        storyWorld.presentationRoot.dispose?.();
        storyWorld.presentationRoot = null;
        storyWorld.presentationRestoreEntries = [];
        return true;
    }

    static async InstallForMode({ mode, manager, host } = {}) {
        if (!manager) {
            throw new Error('CITestRuntime requires a scene manager');
        }
        if (!host) {
            throw new Error('CITestRuntime requires the Player host services');
        }
        if (mode === 'local-test' || mode === 'build' || mode === 'combat') {
            const scene = manager.activeScene || (manager.scenes || [])[0];
            const movement = window.CINTERFORGE_RPG_MOVEMENT_CONTEXT;
            if (!movement?.dummyAggregate?.transformNode || movement.scene !== scene) {
                throw new Error('Build navigation was not installed through CIPlayerMovement');
            }
            if (!window.CITestStoryWorld?.Install) {
                throw new Error('CITestStoryWorld.js is not loaded');
            }
            if (mode === 'local-test') {
                // Local Test uses the canonical authoring World for project state,
                // but the Test presentation is still the complete Testing Grounds
                // regression environment. The story is additive to that environment;
                // only the story data authority differs from Build/Cloud Test.
                const testGame = String(typeof activeGameKey === 'function' ? activeGameKey() : '').trim();
                if (!testGame) {
                    throw new Error('Local Test requires an active Story');
                }
                if (!window.CIFWorld?.LoadAuthoring) {
                    throw new Error('Local Test canonical CIFWorld boundary is unavailable');
                }
                const canonicalWorld = await window.CIFWorld.LoadAuthoring(testGame, false);
                if (!canonicalWorld || canonicalWorld.game !== testGame) {
                    throw new Error(`Local Test canonical World is unavailable for ${testGame}`);
                }
                host.Log('info', 'Local Test canonical World resolved', {
                    game: testGame,
                    rooms: canonicalWorld.rooms?.size || 0
                });

                // Local Test is the live authored World itself. Do not install the
                // Testing Grounds regression scene underneath it and do not create a
                // second coordinate frame. Terrain, Rooms, Items and Characters all
                // consume the same persisted World coordinates used by Map.
                host.UpdateSceneLoadingScreen('Loading local authored World…');
                const storyWorld = await this.InstallStoryCastleAndRooms({
                    scene,
                    canonicalWorld,
                    standalone: true
                });
                if (!storyWorld?.root) {
                    throw new Error('Local canonical story world failed to install');
                }

                // Local Test is a complete gameplay session, not only a World
                // presentation. Install the same Player-owned inventory/interaction
                // services after the authored World exists and before restoring the
                // saved Test view. Camera/view restoration must never decide whether
                // the hotbar, held item, block editing, or combat tools exist.
                if (!window.CIPlayerInventory?.Install) {
                    throw new Error('RPG hotbar module is not loaded');
                }
                if (!window.CIPlayerInteraction?.Install) {
                    throw new Error('RPG interaction module is not loaded');
                }
                window.CIPlayerInventory.Install({ scene, world: storyWorld });
                window.CIPlayerInteraction.Install({ scene, world: storyWorld });
                if (window.CIPlayerTime?.Install) {
                    window.CIPlayerTime.Install({ scene, world: storyWorld });
                }
                host.Log('info', 'Local Test gameplay services installed', {
                    inventory: true,
                    interaction: true,
                    time: !!window.CIPlayerTime?.current
                });

                // Player attaches Testing Grounds additively before Local Test enters
                // this branch. Place the complete authored Story against that already-
                // resolved Ground/Holo anchor now. This is the same whole-assembly
                // presentation transform used by Build/Combat: rooms, Terrain/castle,
                // assigned content, and collision carriers move and scale together.
                // Do not reset the Story root to identity here; doing so bypasses the
                // presentation transform and leaves Local Test at raw Map scale.
                const regressionWorld = window.CITestRegressionWorld?.current;
                if (!regressionWorld?.loadedWorldAttachmentAnchor) {
                    throw new Error('Local Test requires the attached Testing Grounds World anchor');
                }
                this.PlaceStoryCastleAndRooms({
                    storyWorld,
                    regressionWorld,
                    host
                });

                // CIGameState owns the live session.  Ask it for an existing
                // Player state before performing any spawn mutation.  Spawn is only
                // the New Game/no-state fallback; changing views must never briefly
                // reset the live Player to the authored entry room.
                const restoredGameState = window.CIGameState?.RestorePlayer?.({ movement }) === true;
                if (!restoredGameState) {
                    this.PlacePlayerAtStoryEntry({
                        storyWorld,
                        movement,
                        host
                    });
                    window.CIFPlayerInput?.SetRPGFirstPerson?.(true);
                    window.CIGameState?.CapturePlayer?.({ movement });
                }
                host.Log('info', restoredGameState
                    ? 'Local Test attached to existing live CIGameState'
                    : 'Local Test initialized new CIGameState at story entry');
                // A live superset scene is intentionally never a transactional
                // "loading scene".  Map/editor/runtime assets may continue preparing
                // independently, so scene.whenReadyAsync() is not a valid Test-entry
                // barrier and can wait forever.  The authored story world and its
                // colliders are complete at this point; activate player physics now.
                movement.dummyAggregate?.activateWorldPhysics?.();
                movement.dummyAggregate.fallRecoveryEnabled = true;
                host.Log('info', 'Local Test player physics activated in authored World');
                host.Log('info', 'Local Test unified authored World installed', {
                    storyId: storyWorld.storyId,
                    rooms: storyWorld.map?.rooms?.length || 0,
                    storyMeshes: storyWorld.meshes?.length || 0,
                    coordinateContract: 'Map/Test shared persisted World coordinates'
                });
            } else {
                // Build/combat retain the staged Testing Grounds installation.
                // local-test is handled above and is intentionally unable to reach
                // this branch.
                if (!window.CITestRegressionWorld?.Install) {
                    throw new Error('Build regression world module is not loaded');
                }
                host.Log('info', 'Testing Grounds runtime install start', {
                    sceneMeshes: scene?.meshes?.length || 0
                });
                // Test entry already completed the shared authenticated R2 Assets
                // synchronization. TestingGrounds is app/build content in that shared
                // tree; do not maintain a second F5-only Cloudflare download path.
                host.UpdateSceneLoadingScreen('Loading world assets and collision\u2026');
                const regressionWorld = await window.CITestRegressionWorld.Install({
                    scene, manager
                });
                if (!regressionWorld?.root || regressionWorld.scene !== scene || regressionWorld.spec?.id !== 'cinterforge-rpg-regression-v1') {
                    throw new Error('CinterForge Build test world failed to install');
                }
                // STORY WORLDS ARE ADDITIVE in the editor/test harness only. The staged
                // session publishes the selected story's authoritative map at Story/. Do not
                // route through the old presentation/data/<story>/ namespace or hard-code a
                // particular story identity here. CITestStoryWorld validates and adopts the
                // story_id carried by the map itself.
                const mapUrl = new URL('Story/dungeon_map.json', document.baseURI).toString();
                // Keep the player physics held until the additive story world is fully
                // installed and placed. A remembered Test pose may be standing on the
                // story castle itself; releasing gravity before those colliders exist
                // makes an exact restored ledge position fall through empty space.
                if (!regressionWorld?.ActivatePhysics) {
                    throw new Error('Testing Grounds physics activation contract is missing');
                }

                const storyWorld = await this.InstallStoryCastleAndRooms({
                    scene, regressionWorld, mapUrl
                });

                this.PlaceStoryCastleAndRooms({
                    storyWorld,
                    regressionWorld,
                    host
                });
                if (!storyWorld?.root || !storyWorld.storyId) {
                    throw new Error('Staged story world failed to install');
                }

                // The complete collision world now exists. Activate physics only now;
                // ActivatePhysics reapplies the remembered pose with zero velocity, so
                // the first dynamic frame starts from the exact persisted position.
                await scene.whenReadyAsync?.();
                regressionWorld.ActivatePhysics();
                host.Log('info', 'Testing Grounds player physics released after additive story install');
                host.Log('info', 'Staged story world added to Testing Grounds environment', {
                    storyId: storyWorld.storyId, rooms: storyWorld.map?.rooms?.length || 0, castleBounds: storyWorld.castleBounds
                });
                host.Log('info', 'CinterForge Build test world loaded', {
                    id: regressionWorld.spec?.id, source: 'TestingGrounds/testing_grounds.gltf', navigation: 'CIFPlayerInput+CIPlayerMovement', removedStockMeshes: Number(window.CINTERFORGE_RPG_STOCK_BUILD_WORLD_REMOVED?.meshCount) || 0, pickups: regressionWorld.pickups?.length || 0, doors: regressionWorld.doors?.length || 0, combatTargets: regressionWorld.combatTargets?.length || 0
                });
            }
        } else {
            const scene = manager.activeScene || (manager.scenes || [])[0];
            if (!window.CIPlayerInventory?.Install) {
                throw new Error('RPG hotbar module is not loaded');
            }
            if (!window.CIPlayerInteraction?.Install) {
                throw new Error('RPG interaction module is not loaded');
            }
            window.CIPlayerInventory.Install({
                scene, world: null
            });
            window.CIPlayerInteraction.Install({
                scene, world: null
            });
        }
    }
}

window.CITestRuntime = CITestRuntime;
