/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIPlayerMovement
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

// CinterForge IFPlayer RPG movement/camera consumer.
// CIFPlayerInput is the sole browser input owner. This class consumes the one
// semantic CINTERFORGE_RPG_INPUT_STATE and performs the sole RPG locomotion
// velocity write plus first-person camera/viewmodel presentation.
class CIPlayerMovement {
    static Install({scene, character, camera, hero, anim, engine, dummyAggregate, playerVisualNodes=[], actions={}}={}) {
        const BABYLON = window.CINTERFORGE_RPG_BABYLON;
        if (!BABYLON) {
            throw new Error('[ifplayer-rpg] shared Babylon 9.26.1 runtime is not ready');
        }

    const CINTERFORGE_RPG_SINGLE_INPUT_V1 = true;
    window.CINTERFORGE_RPG_INPUT_STATE = window.CINTERFORGE_RPG_INPUT_STATE || {
        forward:false, backward:false, left:false, right:false,
        jump:false, sprint:false, sneak:false, flying:false, firstPerson:false,
        roll:false, attack:false, comboAttack:false, heavyAttack:false,
        pointerLocked:false, lookYaw:0, lookPitch:0, jumpPressSerial:0, flightToggleSerial:0
    };
    window.CINTERFORGE_RPG_CONSUMED_JUMP_SERIAL = Number(window.CINTERFORGE_RPG_INPUT_STATE.jumpPressSerial) || 0;
    window.CINTERFORGE_RPG_PREVIOUS_INPUT_STATE = {...window.CINTERFORGE_RPG_INPUT_STATE};

    // First person deliberately reuses OpenRPG's existing camera. Creating a
    // second UniversalCamera dropped camera-specific rendering/postprocess state
    // and made the world much darker. CIFPlayerInput remains the only input
    // owner; this camera has no stock keyboard/mouse controls attached.
    const cinterFirstPersonCamera = camera;
    window.CINTERFORGE_RPG_FIRST_PERSON_CAMERA = cinterFirstPersonCamera;

    // First-person viewmodel is a separate camera-space render hierarchy, like
    // Minecraft's hand/held-item layer. It never participates in world physics
    // or lighting, and world/player meshes are never repurposed as the overlay.
    const viewModelRoot = new BABYLON.TransformNode('cinterforge-rpg-viewmodel-root', scene);
    viewModelRoot.parent = cinterFirstPersonCamera;
    viewModelRoot.position.copyFromFloats(0.46, -0.38, 1.45);
    viewModelRoot.rotation.copyFromFloats(-0.22, -0.28, -0.06);
    const handMesh = BABYLON.MeshBuilder.CreateBox('cinterforge-rpg-viewmodel-hand', {width:0.16,height:0.42,depth:0.16}, scene);
    handMesh.parent = viewModelRoot;
    handMesh.position.copyFromFloats(0.0, -0.08, 0.0);
    handMesh.rotation.z = -0.18;
    handMesh.isPickable = false;
    handMesh.renderingGroupId = 3;
    handMesh.alwaysSelectAsActiveMesh = true;
    const handMaterial = new BABYLON.StandardMaterial('cinterforge-rpg-viewmodel-hand-material', scene);
    handMaterial.disableLighting = true;
    handMaterial.disableDepthWrite = true;
    handMaterial.diffuseColor = new BABYLON.Color3(0.72, 0.55, 0.42);
    handMaterial.emissiveColor = handMaterial.diffuseColor.clone();
    handMesh.material = handMaterial;
    // Abe is intentionally invisible in first person; do not substitute a generic
    // box hand. Combat presents only the real Sword2 viewmodel.
    handMesh.setEnabled(false);
    viewModelRoot.setEnabled(false);
    try { scene.setRenderingAutoClearDepthStencil?.(3, true, true, true);
     } catch (_) {
     }
    window.CINTERFORGE_RPG_VIEWMODEL_ROOT = viewModelRoot;
    window.CINTERFORGE_RPG_SET_HELD_VIEWMODEL = mesh => {
        if (!mesh || mesh === handMesh) {
            return false;
        }
        try {
            mesh.parent = viewModelRoot;
            mesh.isPickable = false;
            mesh.renderingGroupId = 3;
            mesh.alwaysSelectAsActiveMesh = true;
            return true;
        } catch (_) { return false;
         }
    };

    // Scene replacement must also replace the cached avatar visibility state.
    // The previous scene may have been disposed while first person was active;
    // carrying that cache into the new scene makes view toggles operate on dead
    // meshes instead of Abe. Capture this scene's player hierarchy immediately.
    const visualNodes=[];
    // Capture the authoritative ImportMeshAsync result, not an inferred child-mesh
    // traversal. Mixamo GLBs can expose render/skinning transform nodes outside the
    // root mesh's getChildMeshes() result; those leftovers are what left the first-
    // person camera inside Abe's head. Never include the physics capsule itself.
    try { for (const node of (playerVisualNodes || [])) if (node && node !== character && !visualNodes.includes(node)) visualNodes.push(node);
        } catch (_) {
        }
    try { if (hero && hero !== character && !visualNodes.includes(hero)) visualNodes.push(hero);
     } catch (_) {
     }
    try { for (const mesh of (hero?.getChildMeshes?.(false) || [])) if (mesh && mesh !== character && !visualNodes.includes(mesh)) visualNodes.push(mesh);
        } catch (_) {
        }
    try { const skels=new Set((playerVisualNodes||[]).map(n=>n?.skeleton).filter(Boolean));
        for(const mesh of (scene?.meshes||[])) if(mesh && mesh!==character && mesh.skeleton && skels.has(mesh.skeleton) && !visualNodes.includes(mesh)) visualNodes.push(mesh);
        } catch (_) {
        }
    window.CINTERFORGE_RPG_PLAYER_VISUAL_STATE=visualNodes.map(node=>({
        node,
        enabled:typeof node?.isEnabled==='function'?!!node.isEnabled():true,
        isVisible:node?.isVisible,
        visibility:node?.visibility
    }));
    window.CINTERFORGE_RPG_HERO_HIDDEN=false;
    viewModelRoot.setEnabled(false);

    const context = {
        scene, character, sourceCamera: camera, firstPersonCamera: cinterFirstPersonCamera,
        hero, anim, engine, dummyAggregate, actions: actions || {},
        playerSkeletons:new Set((playerVisualNodes||[]).map(n=>n?.skeleton).filter(Boolean)),
        playerVisualNodes:[...(playerVisualNodes||[])],
        heroBaseRotation: hero?.rotationQuaternion?.clone?.() || BABYLON.Quaternion.FromEulerAngles(
            Number(hero?.rotation?.x)||0, Number(hero?.rotation?.y)||0, Number(hero?.rotation?.z)||0
        )
    };
    const observer = scene.onBeforeRenderObservable.add(() => this.Update(context));
    context.observer = observer;
    window.CINTERFORGE_RPG_MOVEMENT_CONTEXT = context;
    try {
        scene.onDisposeObservable?.addOnce?.(() => {
            if (window.CINTERFORGE_RPG_MOVEMENT_CONTEXT === context) {
                window.CINTERFORGE_RPG_MOVEMENT_CONTEXT = null;
            }
        });
    } catch (_) {
    }
    return context;
    }

    static Update(context) {
        if (!context) {
            return;
        }
        const BABYLON = window.CINTERFORGE_RPG_BABYLON;
        if (!BABYLON) {
            return;
        }
        const {character, sourceCamera, firstPersonCamera, hero, anim, engine, dummyAggregate} = context;
        const inputState = window.CINTERFORGE_RPG_INPUT_STATE;

    if (!inputState || !dummyAggregate?.body) {
        return;
    }

    // Physics remains initialized in every project view, but gameplay simulation
    // is parked while Map owns the controls.  Do not uninstall Havok or the player
    // body; hold the body still and leave the live world intact for instant Test
    // activation.
    if (window.CINTERFORGE_RPG_SIMULATION_PAUSED === true) {
        const pausedBody = dummyAggregate.body;
        pausedBody.setLinearVelocity?.(BABYLON.Vector3.Zero());
        pausedBody.setAngularVelocity?.(BABYLON.Vector3.Zero());
        return;
    }

    const previous = window.CINTERFORGE_RPG_PREVIOUS_INPUT_STATE || {};
    const rising = key => !!inputState[key] && !previous[key];
    if (previous.flying === true && inputState.flying === false) {
        context.groundDiagnosticCount = 0;
        globalThis.CINTERFORGE_RPG_TRACE?.('info', 'RPG ground diagnostic started: flight disabled');
    }
    const jumpSerial = Number(inputState.jumpPressSerial) || 0;
    const consumedJumpSerial = Number(window.CINTERFORGE_RPG_CONSUMED_JUMP_SERIAL) || 0;
    const jumpPressed = jumpSerial > consumedJumpSerial;
    const jumpConsumedByFlightToggle = jumpPressed && jumpSerial === (Number(inputState.flightToggleSerial) || 0);
    const groundedJumpPressed = jumpPressed && !jumpConsumedByFlightToggle;
    const body = dummyAggregate.body;
    const currentVelocity = body.getLinearVelocity?.() || BABYLON.Vector3.Zero();

    // The OWB bootstrap scene intentionally has no floor. Do not run locomotion,
    // gravity integration, or write any velocity until the selected world has
    // finished loading and explicitly releases this body. ANIMATED Havok bodies
    // still obey explicit velocity writes, which is why the player was already
    // hundreds of units below the world before Testing Grounds finished loading.
    if (dummyAggregate.worldPhysicsReady !== true) {
        body.setLinearVelocity?.(BABYLON.Vector3.Zero());
        body.setAngularVelocity?.(BABYLON.Vector3.Zero());
        return;
    }

    const firstPerson = inputState.firstPerson===true;
    const camera = firstPerson ? firstPersonCamera : sourceCamera;

    // Player/camera placement is intentionally isolated from locomotion.
    // First-person near-plane policy is applied by CIPlayerCameraRig (`sourceCamera.minZ = 0.05`)
    // so the movement controller never becomes a second camera writer.
    // CIPlayerCameraRig owns the first-/third-person camera relationship to the
    // authoritative physics player; this movement class only consumes the resulting
    // camera when calculating camera-relative movement.
    if (!window.CIPlayerCameraRig?.Update)
        throw new Error('[ifplayer-rpg] CIPlayerCameraRig is required by CIPlayerMovement');
    window.CIPlayerCameraRig.Update(context, inputState);

    // Camera-relative horizontal basis. Every movement key contributes to one
    // vector and is normalized together, so all chords are equivalent.
    let forward = camera.getFrontPosition(1).subtract(camera.position);
    forward.y = 0;
    if (forward.lengthSquared() > 0.000001) {
        forward.normalize();
    }
    const right = new BABYLON.Vector3(forward.z, 0, -forward.x);
    const axisForward = (inputState.forward ? 1 : 0) - (inputState.backward ? 1 : 0);
    const axisRight = (inputState.right ? 1 : 0) - (inputState.left ? 1 : 0);
    const horizontal = forward.scale(axisForward).add(right.scale(axisRight));
    if (horizontal.lengthSquared() > 1.0) {
        horizontal.normalize();
    }

    // Testing Grounds and the player now share a meter-scale world.  The old OWB
    // locomotion value (80 world-units/sec) belonged to the legacy giant-scale
    // scene and is wildly too fast here. Keep the values in one live settings
    // object so gameplay/UI code can tune them without creating another movement
    // writer. Minecraft survival walk speed is a useful human-scale default.
    const locomotionSettings = window.CINTERFORGE_RPG_LOCOMOTION_SETTINGS ||= {
        // Human-scale Testing Grounds default.  This is deliberately runtime-
        // adjustable instead of being baked into the movement math.
        walkSpeed: 2.0,
        sprintMultiplier: 1.5,
        sneakMultiplier: 0.30,
        climbMultiplier: 0.72,
        flightVerticalSpeed: 3.0
    };
    window.CINTERFORGE_RPG_SET_WALK_SPEED ||= (metersPerSecond) => {
        const value = Number(metersPerSecond);
        if (!Number.isFinite(value) || value < 0.1 || value > 20.0)
            throw new Error('walk speed must be between 0.1 and 20.0 meters/second');
        window.CINTERFORGE_RPG_LOCOMOTION_SETTINGS.walkSpeed = value;
        return value;
    };
    window.CINTERFORGE_RPG_GET_WALK_SPEED ||= () => Number(window.CINTERFORGE_RPG_LOCOMOTION_SETTINGS.walkSpeed);
    const playerWorldScale = Math.max(0.01, Number(dummyAggregate?.playerWorldScale) || 1.0);
    const normalSpeed = Math.max(0.1, Number(locomotionSettings.walkSpeed) || 2.0) * playerWorldScale;
    const sprintMultiplier = Math.max(1.0, Number(locomotionSettings.sprintMultiplier) || 1.5);
    horizontal.scaleInPlace(normalSpeed * (inputState.sprint ? sprintMultiplier : 1.0));

    // Minecraft vertical motion in the same meter-scale world.
    // Minecraft's jump starts at 0.42 blocks/tick and gravity is 0.08
    // blocks/tick^2 at 20 ticks/sec. Creative vertical flight is
    // flyingSpeed(0.05) * 3 blocks/tick.
    //
    // We integrate Y here and disable body gravity so there is exactly one
    // vertical model and one final body-velocity write. Collision resolution
    // still belongs to Havok and is observed on the next frame.
    const worldUnitsPerBlock = playerWorldScale;
    const minecraftJumpVelocity = Math.max(0.1, Number(locomotionSettings.jumpVelocity) || (0.42 * 20.0)) * playerWorldScale;
    const minecraftGravity = 0.08 * 20.0 * 20.0 * worldUnitsPerBlock;
    const minecraftFlightVerticalSpeed = Math.max(0.1, Number(locomotionSettings.flightVerticalSpeed) || 3.0) * playerWorldScale;
    const dt = Math.min(0.05, Math.max(0.001, (Number(engine?.getDeltaTime?.()) || 16.6667) / 1000.0));

    let vertical = Number(currentVelocity.y) || 0;
    try { if (body.setGravityFactor) body.setGravityFactor(0);
     } catch (_) {
     }

    const nowMs = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
    if (!Number.isFinite(context.noGroundBeforeMs)) {
        context.noGroundBeforeMs = 0;
    }
    if (typeof context.airborne !== 'boolean') {
        context.airborne = false;
    }

    const playerPosition = dummyAggregate?.transformNode?.getAbsolutePosition?.() || dummyAggregate?.transformNode?.position || null;
    // Player support must use the physics capsule, never hierarchy/visual bounds.
    // Abe and camera/visual children can make transform-node bounds arbitrarily large.
    const playerHalfHeight=Number(dummyAggregate?.physicsHalfHeight)||0.9;
    const storyWorld=window.CINTERFORGE_RPG_STORY_WORLD;
    const regressionWorld=window.CINTERFORGE_RPG_REGRESSION_WORLD;
    // Support is a contact/step-clearance test, not a broad proximity test.
    // The old 2 m minimum made a player leaving flight become "grounded" while
    // their feet were still as much as two metres above the floor, zeroing the
    // falling velocity and leaving them suspended. Keep the probe close enough
    // for Havok contact/normal step clearance while still covering one frame of
    // ordinary downward motion.
    const groundProbeGap=Math.max(0.12 * playerWorldScale,Math.min(0.35 * playerWorldScale,normalSpeed*dt*0.8));
    const downwardTravelThisFrame=Math.max(0,-vertical*dt);
    const groundPenetrationAllowance=Math.max(0.30 * playerWorldScale,downwardTravelThisFrame + groundProbeGap);
    const groundSupport=(!inputState.flying && playerPosition && playerHalfHeight>0)
        ? (storyWorld?.GetGroundSupport?.(playerPosition,playerHalfHeight,groundProbeGap,groundPenetrationAllowance)
            || regressionWorld?.GetGroundSupport?.(playerPosition,playerHalfHeight,groundProbeGap)
            || null)
        : null;
    const rawClimbState = !inputState.flying ? regressionWorld?.GetClimbState?.(playerPosition) : null;
    if (typeof context.ladderDetached!=='boolean') {
        context.ladderDetached=false;
    }
    let climbState=rawClimbState;
    if(context.ladderDetached){
        if (!rawClimbState?.active) {
            context.ladderDetached=false;
        }
        else if(axisForward>0.15) context.ladderDetached=false;
        else climbState=null;
    }
    if(climbState?.active && axisForward<-.15 && Number(playerPosition?.y)<=Number(climbState.bottomDetachY??climbState.minY)){
        context.ladderDetached=true;
        climbState=null;
    }

    // Ground adhesion is an intentional downward command, not evidence that the
    // player walked off a ledge. Havok will resolve it back toward zero while a
    // floor/step is underneath us. If the previous adhesion command remains
    // substantially negative on the next frame, there was no supporting floor
    // and we transition to normal falling.
    const previousGroundStick = !!context.groundStickApplied;
    context.groundStickApplied = false;
    if (!inputState.flying && !climbState?.active && groundSupport) {
        // Regression Build has authoritative collidable geometry, so determine
        // grounding from a real support ray instead of inferring it from the
        // previous vertical velocity. The old heuristic continuously drove a
        // supposedly grounded capsule downward and could send the player through
        // the floor before Havok established its first contact.
        if (groundSupport.supported && nowMs >= context.noGroundBeforeMs) {
            context.airborne = false;
            if (vertical < 0) {
                vertical = 0;
            }
            // A Terrain voxel top is an authored, exact support plane. If Havok's
            // one-sided mesh contact lets the capsule enter that plane during the
            // landing frame, put the capsule feet back on the known top surface.
            // Limit correction to the support probe's small penetration window; this
            // is landing resolution, not a broad ground-height teleport.
            if (groundSupport.source === 'story-terrain-voxel-top' && groundSupport.gap < -0.001 && playerPosition) {
                playerPosition.y = Number(groundSupport.y) + playerHalfHeight;
            }
        } else if (!groundSupport.supported && nowMs >= context.noGroundBeforeMs) {
            context.airborne = true;
        }
    } else {
        if (!inputState.flying && !climbState?.active && vertical < -2.0) {
            if (!previousGroundStick || vertical < -18.0) {
                context.airborne = true;
            }
        }
        if (!inputState.flying && !climbState?.active && context.airborne && nowMs >= context.noGroundBeforeMs && Math.abs(vertical) < 2.0) {
            context.airborne = false;
        }
    }
    let grounded = !inputState.flying && !context.airborne && !climbState?.active;

    // Grounded U is sneak/crouch. It is the same semantic action used for
    // flight descent, but on the ground it slows locomotion and lowers the
    // first-person eye position rather than introducing another controller.
    if (grounded && inputState.sneak && horizontal.lengthSquared() > 0)
        horizontal.scaleInPlace(Math.max(0.05, Math.min(1.0, Number(locomotionSettings.sneakMultiplier) || 0.30)));

    if (climbState?.active) {
        context.airborne = false;
        grounded = false;
        // The regression ladder is a real movement mode: W climbs, S descends,
        // A/D traverse the rungs. Keep the body gently attached to the ladder
        // plane without installing any second input or physics writer.
        const climbSpeed = normalSpeed * Math.max(0.1, Number(locomotionSettings.climbMultiplier) || 0.72);
        vertical = axisForward * climbSpeed;
        const lateral = axisRight * normalSpeed * 0.45;
        const lateralAxis=climbState.lateralAxis||{x:1,z:0};
        const normalAxis=climbState.normalAxis||{x:0,z:1};
        const normalCorrection=Math.max(-18,Math.min(18,-Number(climbState.normalDistance||0)*5));
        horizontal.x = lateral*Number(lateralAxis.x||0) + normalCorrection*Number(normalAxis.x||0);
        horizontal.z = lateral*Number(lateralAxis.z||0) + normalCorrection*Number(normalAxis.z||0);

        // At the top of a ladder, continuing to press forward must carry the
        // capsule over the lip instead of pinning its center to the ladder plane.
        // Move inward across the attached structure while preserving the upward
        // climb velocity; normal collision then places the capsule on the roof.
        const ladderTopApproach = Number(playerPosition?.y) >= Number(climbState.maxY) - playerHalfHeight * 0.55;
        if (axisForward > 0.15 && ladderTopApproach) {
            const mantleSpeed = Math.max(normalSpeed * 0.9, climbSpeed);
            horizontal.x -= Number(normalAxis.x || 0) * mantleSpeed;
            horizontal.z -= Number(normalAxis.z || 0) * mantleSpeed;
            vertical = Math.max(vertical, minecraftJumpVelocity * 0.55);
            context.ladderDetached = true;
            context.airborne = true;
            context.noGroundBeforeMs = nowMs + 250;
        }
    } else if (inputState.flying) {
        context.airborne = true;
        const verticalAxis = (inputState.jump ? 1 : 0) - (inputState.sneak ? 1 : 0);
        vertical = verticalAxis * minecraftFlightVerticalSpeed;
    } else {
        const leavingFlight = !!previous.flying && !inputState.flying;
        if (leavingFlight) {
            context.airborne = true;
            context.noGroundBeforeMs = nowMs + 100;
            vertical = -minecraftGravity * dt;
        } else if (groundedJumpPressed && grounded) {
            vertical = minecraftJumpVelocity;
            context.airborne = true;
            // Minecraft's full up/down arc is about half a second. This guard
            // exists only to prevent the zero-velocity apex from being mistaken
            // for ground; Havok collision still determines the actual landing.
            context.noGroundBeforeMs = nowMs + 350;
        } else if (context.airborne) {
            vertical -= minecraftGravity * dt;
        } else {
            if (groundSupport) {
                // A real support hit means the body is standing on authored
                // collision. Do not inject a downward velocity; Havok only needs
                // to resolve horizontal motion while the support probe determines
                // when we have actually walked off an edge.
                vertical = 0;
            } else {
                // Generic/non-regression worlds retain the historical adhesion
                // behavior until they expose the same explicit ground contract.
                vertical = -normalSpeed * 0.72;
                context.groundStickApplied = true;
            }
        }
    }

    // Environmental forces are world semantics, not another movement/input
    // controller. The single CIPlayerMovement velocity calculation folds them in
    // before its one body velocity write.
    const environmentState = window.CINTERFORGE_RPG_REGRESSION_WORLD?.GetEnvironmentState?.(playerPosition) || null;
    const environmentCurrent = environmentState?.current;
    if(environmentCurrent){
        horizontal.x += Number(environmentCurrent.x)||0;
        horizontal.z += Number(environmentCurrent.z)||0;
    }
    window.CINTERFORGE_RPG_ENVIRONMENT = environmentState;
    window.CINTERFORGE_RPG_GROUNDED = grounded;
    window.CINTERFORGE_RPG_CLIMBING = !!climbState?.active;
    const velocity = new BABYLON.Vector3(horizontal.x, vertical, horizontal.z);
    body.setLinearVelocity(velocity); // the only live RPG locomotion velocity write
    if ((storyWorld || regressionWorld) && Number(context.groundDiagnosticCount) >= 0) {
        context.groundDiagnosticCount = Number(context.groundDiagnosticCount || 0) + 1;
        if ([1, 5, 10, 20, 30, 45, 60].includes(context.groundDiagnosticCount)) {
            globalThis.CINTERFORGE_RPG_TRACE?.('info', 'RPG ground-support frame', {
                frame: context.groundDiagnosticCount,
                player: playerPosition ? { x: Number(playerPosition.x), y: Number(playerPosition.y), z: Number(playerPosition.z) } : null,
                feetY: playerPosition ? Number(playerPosition.y) - playerHalfHeight : null,
                halfHeight: playerHalfHeight,
                flying: !!inputState.flying,
                grounded,
                airborne: !!context.airborne,
                support: groundSupport,
                terrainProbe: storyWorld?.lastTerrainGroundProbe || null,
                terrainCoordinates: storyWorld?.lastTerrainCoordinateDiagnostics || null,
                velocity: { x: Number(velocity.x), y: Number(velocity.y), z: Number(velocity.z) }
            });
        }
        if (context.groundDiagnosticCount >= 60) {
            context.groundDiagnosticCount = -1;
        }
    }

    // FIRST-PERSON PRESENTATION CONTRACT
    // ----------------------------------
    // Do not render Abe's world-space body in first person. Keeping his skeleton
    // and animation groups running is still important: combat/gameplay animation
    // state continues normally, but none of Abe's head/torso can intersect the
    // eye camera. A separate camera-space sword is shown only while Combat mode
    // has a weapon equipped; it has its own swing animation below. Third person
    // restores every captured mesh visibility value exactly.
    try {
        const equipped=window.CINTERFORGE_RPG_WEAPON_EQUIPPED===true;
        for (const state of (window.CINTERFORGE_RPG_PLAYER_VISUAL_STATE || [])) {
            const node=state?.node;
            if (!node || node===character || node===window.CINTERFORGE_RPG_HELD_WORLD_MESH) {
                continue;
            }
            // visibility=0 suppresses rendering without disabling the node, so
            // Babylon continues evaluating the skeleton/animation hierarchy.
            if (typeof node.visibility==='number') {
                node.visibility=firstPerson ? 0 : (typeof state.visibility==='number' ? state.visibility : 1);
            }
            if ('isVisible' in node) {
                node.isVisible=firstPerson ? false : (state.isVisible !== undefined ? state.isVisible : true);
            }
        }
        // World sword belongs with the third-person avatar. First person uses the
        // cloned camera-space sword so Abe can remain completely invisible while
        // attacks are still visible to the player.
        window.CINTERFORGE_RPG_HELD_WORLD_MESH?.setEnabled?.(equipped&&!firstPerson);
        window.CINTERFORGE_RPG_VIEWMODEL_ROOT?.setEnabled?.(equipped&&firstPerson);
        window.CINTERFORGE_RPG_HELD_VIEWMODEL_MESH?.setEnabled?.(equipped&&firstPerson);
    } catch (error) {
        globalThis.CINTERFORGE_RPG_TRACE?.('error','RPG perspective visibility swap failed',{message:String(error?.message||error)});
    }

    if (firstPerson !== !!window.CINTERFORGE_RPG_HERO_HIDDEN) {
        window.CINTERFORGE_RPG_HERO_HIDDEN = firstPerson;
        globalThis.CINTERFORGE_RPG_TRACE?.('info','RPG perspective avatar visibility swapped',{firstPerson});
    }

    // Face the actual chord direction, including diagonals, without destroying
    // the imported character's upright basis. The previous code injected a PI
    // pitch on every movement frame, which laid Abe face-down in gameplay even
    // though the same GLB is upright in Character Editor. Apply yaw only on top
    // of the model's captured authored/imported orientation.
    if (horizontal.lengthSquared() > 0.0001 && hero) {
        const angle = Math.atan2(horizontal.x, horizontal.z);
        // Keep the gameplay/physics carrier upright. Apply heading only to Abe's
        // visual root, composed with the exact imported upright basis captured at load.
        const base = context.heroBaseRotation?.clone?.() || BABYLON.Quaternion.Identity();
        const yaw = BABYLON.Quaternion.RotationYawPitchRoll(angle, 0, 0);
        // Abe's authored forward axis already matches the normalized player-forward contract.
        // Do NOT add the historical PI reversal used by the old OWB placeholder character:
        // that made Abe visually face opposite the velocity vector and therefore run backward.
        // Heading is a WORLD-Y rotation composed before the imported model basis.
        // Composing it after the basis rotates around Abe's authored/local axis; for
        // models whose GLTF import basis contains an X-axis correction that turns
        // ordinary yaw into pitch/roll and lays the character on his face.
        hero.rotationQuaternion = yaw.multiply(base);
    }

    const moving = horizontal.lengthSquared() > 0.0001;
    if (moving) {
        try { anim.BreathingIdle?.stop?.();
         } catch (_) {
         }
        if (!anim.Roll?.isPlaying && !anim.Attack?.isPlaying && !anim.Combo?.isPlaying) {
            try { anim.Running?.start?.(true, inputState.sprint ? 1.5 : 1.1, anim.Running.from, anim.Running.to, false);
                } catch (_) {
                }
        }
    } else {
        try { anim.Running?.stop?.();
         } catch (_) {
         }
        if (!anim.Roll?.isPlaying && !anim.SelfCast?.isPlaying && !anim.Attack?.isPlaying && !anim.Combo?.isPlaying) {
            try { anim.BreathingIdle?.play?.(true);
             } catch (_) {
             }
        }
    }

    if (groundedJumpPressed && !inputState.flying) {
        try { anim.Jump?.start?.(false, 1.0, anim.Jump.from + 30, anim.Jump.to - 40, false);
         } catch (_) {
         }
    }
    if (rising('roll')) {
        try { anim.BreathingIdle?.stop?.();
            anim.Running?.stop?.();
            anim.Roll?.start?.(false, 2.0, anim.Roll.from, anim.Roll.to, true);
            } catch (_) {
            }
    }
    if (rising('slide')) {
        try { dummyAggregate?.startSlide?.();
         } catch (_) {
         }
    }
    // First-person weapon presentation exists only while the sword is equipped
    // (Battle/Combat mode). Swing that camera-space sword on the primary action;
    // gameplay damage remains governed by the combat action path below.
    if (rising('attack') && firstPerson && window.CINTERFORGE_RPG_WEAPON_EQUIPPED===true) {
        try {
            const root=window.CINTERFORGE_RPG_VIEWMODEL_ROOT;
            if(root) {
                // A first-person sword swing is a short camera-space arc, not a
                // rotation of Abe's arm animation around the camera. Animate the
                // viewmodel root through wind-up -> strike -> recovery so the blade
                // remains readable and returns to the exact resting pose.
                const restX=-0.22, restZ=-0.06;
                const xAnim=new BABYLON.Animation('cinterforge-rpg-viewmodel-sword-swing-x','rotation.x',60,BABYLON.Animation.ANIMATIONTYPE_FLOAT,BABYLON.Animation.ANIMATIONLOOPMODE_CONSTANT);
                xAnim.setKeys([{frame:0,value:restX},{frame:4,value:0.12},{frame:10,value:-0.82},{frame:18,value:restX}]);
                const zAnim=new BABYLON.Animation('cinterforge-rpg-viewmodel-sword-swing-z','rotation.z',60,BABYLON.Animation.ANIMATIONTYPE_FLOAT,BABYLON.Animation.ANIMATIONLOOPMODE_CONSTANT);
                zAnim.setKeys([{frame:0,value:restZ},{frame:4,value:0.22},{frame:10,value:-0.72},{frame:18,value:restZ}]);
                root.animations=[xAnim,zAnim];
                root.getScene()?.beginAnimation?.(root,0,18,false,1.0,()=>{root.rotation.x=restX;
                    root.rotation.z=restZ;
                    });
            }
        } catch (_) {
        }
    }
    if (rising('attack') && window.CIPlayerInventory?.HotbarMode?.()==='combat') {
        try {
            const selected=window.CIPlayerInventory?.SelectedItem?.();
            if(selected?.type==='weapon') {
                anim.BreathingIdle?.stop?.();
                 anim.Running?.stop?.();
                anim.Attack?.start?.(false, 1.0, anim.Attack.from, Math.min(anim.Attack.to, anim.Attack.from + 80), true);
            } else if(selected?.type==='spell') {
                anim.BreathingIdle?.stop?.();
                 anim.Running?.stop?.();
                anim.SelfCast?.start?.(false, 1.0, anim.SelfCast.from, anim.SelfCast.to - 50, true);
            }
            window.CIFPlayerRPG?.PrimaryCombatAction?.();
        } catch (_) {
        }
    }
    if (rising('comboAttack') && window.CIPlayerInventory?.HotbarMode?.()==='combat') {
        try {
            const selected=window.CIPlayerInventory?.SelectedItem?.();
            if(selected?.type==='weapon') {
                anim.BreathingIdle?.stop?.();
                 anim.Running?.stop?.();
                anim.Combo?.start?.(false, 1.6, anim.Combo.from, Math.min(anim.Combo.to, anim.Combo.from + 110), true);
                window.CIFPlayerRPG?.ComboCombatAction?.();
            }
        } catch (_) {
        }
    }
    if (rising('heavyAttack') && window.CIPlayerInventory?.HotbarMode?.()==='combat') {
        try {
            const selected=window.CIPlayerInventory?.SelectedItem?.();
            if(selected?.type==='weapon') {
                anim.BreathingIdle?.stop?.();
                 anim.Running?.stop?.();
                anim.Attack?.start?.(false, 1.3, anim.Attack.from, anim.Attack.to - 20, true);
                window.CIFPlayerRPG?.HeavyCombatAction?.();
            }
        } catch (_) {
        }
    }
    if (jumpPressed) {
        window.CINTERFORGE_RPG_CONSUMED_JUMP_SERIAL = jumpSerial;
    }
    window.CINTERFORGE_RPG_PREVIOUS_INPUT_STATE = {...inputState};
    }
}

window.CIPlayerMovement = CIPlayerMovement;
