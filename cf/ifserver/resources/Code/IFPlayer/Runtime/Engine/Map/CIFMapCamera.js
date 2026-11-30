// =============================================================================
// CINTERFORGE IF FILE PURPOSE
// Map camera ownership: orbit, framing, POV, agent/player camera modes, and camera interaction.
// =============================================================================
class CIFMapCamera {
    static easeMapMode(t) {
        return t < .5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
    }

    static resetMapCameraInertia() {
        if (!babylonCamera) {
            return;
        }
        for (const key of ['inertialAlphaOffset', 'inertialBetaOffset', 'inertialRadiusOffset', 'inertialPanningX', 'inertialPanningY']) if (key in babylonCamera) babylonCamera[key] = 0;
    }
    /** Stop any presentation camera tween before direct user orbit input. */

    static cancelOrbitCameraAnimation() {
        mapCameraAnimationToken += 1;
        CIFMapRuntime.resetMapCameraInertia();
        if (!babylonCamera) {
            return;
        }
        babylonCamera.lowerBetaLimit = .03;
        babylonCamera.upperBetaLimit = Math.PI - .03;
    }

    static resetMapCameraOrientation(sectionView = false) {
        if (!babylonCamera) {
            return;
        }
        resetMapCameraInertia();
        if (sectionView) {
            babylonCamera.alpha = -Math.PI / 2;
            babylonCamera.beta = 0.01;
        } else {
            babylonCamera.alpha = -Math.PI / 2;
            babylonCamera.beta = 1.18;
        }
    }

    static cameraPresetForVisibleRooms({
        sectionView = false, allLevels = false
    }
    ={
    }) {
        if (!babylonScene || !babylonCamera) {
            return null;
        }
        const rooms = [...babylonRoomNodes.values()].filter(room => {
            const md = gltfExtras(room), layer = mapNodeLayer(md);
                return (mapLayerFilter === null || layer === mapLayerFilter) && (!room.isEnabled || room.isEnabled());
        });
        if (!rooms.length) {
            return null;
        }
        let min = new BABYLON.Vector3(Infinity, Infinity, Infinity), max = new BABYLON.Vector3(-Infinity, -Infinity, -Infinity);
        for (const room of rooms) {
            room.computeWorldMatrix && room.computeWorldMatrix(true);
            try {
                const b = room.getHierarchyBoundingVectors(true);
                if (b && Number.isFinite(b.min.x) && Number.isFinite(b.max.x)) {
                    min = BABYLON.Vector3.Minimize(min, b.min);
                    max = BABYLON.Vector3.Maximize(max, b.max);
                    continue;
                }
            } catch (_err) {
            }
            const p = room.getAbsolutePosition();
            min = BABYLON.Vector3.Minimize(min, p);
            max = BABYLON.Vector3.Maximize(max, p);
        }
        /* A floor view is a floor plan: frame the selected room/node footprint, not
                   the entire reference castle. Including the shell bounds here made upper
                   floors tiny because the camera backed away to fit the whole building. */ if (!sectionView && window.CIFMapTerrain && CIFMapTerrain.WorldBounds) {
            const b=CIFMapTerrain.WorldBounds();
            if(b&&b.min&&b.max) {
                min=BABYLON.Vector3.Minimize(min,b.min);
                max=BABYLON.Vector3.Maximize(max,b.max);
            }
        }
        const extent = max.subtract(min), center = min.add(max).scale(.5);
        /* Default Build framing is centered on the actual visible model bounds.
                   Environment ground is not part of these bounds, so it must not pull the
                   castle upward in the viewport.  Navigation after this initial/reset fit is
                   unchanged. */ const canvasW=Math.max(1,mapCanvas&&mapCanvas.clientWidth||1),canvasH=Math.max(1,mapCanvas&&mapCanvas.clientHeight||1),aspect=Math.max(.1,canvasW/canvasH),fov=Math.max(.25,Number(babylonCamera.fov)||.8);
        const halfX=Math.max(.5,extent.x*.5),halfY=Math.max(.5,extent.y*.5),halfZ=Math.max(.5,extent.z*.5);
        const projectedHalfHeight=sectionView?Math.max(halfZ,halfX/aspect):Math.max(halfY,halfZ,halfX/aspect);
        const radius=Math.max(2,((projectedHalfHeight/Math.tan(fov*.5))+Math.max(2,Math.max(extent.x,extent.y,extent.z)*.18))*1.22);
        const lowerRadiusLimit=Math.max(.05,radius*.01);
        const upperRadiusLimit=Math.max(radius*6,radius+10);
        return {
            target: center, alpha: -Math.PI / 2, beta: sectionView ? 0.01 : 1.18, radius, lowerRadiusLimit, upperRadiusLimit
        };
    }

    static agentOwnVisual(name) {
        const key = String(name || '').toLowerCase();
        if (key === 'agatha') return {
            mesh: babylonPlayer, label: babylonAgathaLabel
        };
        for (const [workerName, rec] of babylonSpecialists.entries()) if (String(workerName).toLowerCase() === key) return {
            mesh: rec && rec.mesh, label: rec && rec.label
        };
        return {
            mesh: null, label: null
        };
    }

    static restorePlayerCameraSelf() {
        const saved = mapHiddenPlayerVisual;
        mapHiddenPlayerVisual = null;
        if (!saved) {
            return;
        }
        for (const key of ['mesh', 'label']) {
            const node = saved[key], enabled = saved[key + 'Enabled'];
            try {
                if (node && (!node.isDisposed || !node.isDisposed()) && node.setEnabled) {
                    node.setEnabled(!!enabled);
                }
            } catch (_err) {
            }
        }
    }

    static hidePlayerCameraSelf(name) {
        if (!name) {
            return;
        }
        const visual = agentOwnVisual(name), same = mapHiddenPlayerVisual && String(mapHiddenPlayerVisual.name || '').toLowerCase() === String(name).toLowerCase() && mapHiddenPlayerVisual.mesh === visual.mesh && mapHiddenPlayerVisual.label === visual.label;
        if (!same) {
            restorePlayerCameraSelf();
            mapHiddenPlayerVisual ={
                name, mesh: visual.mesh, label: visual.label, meshEnabled: visual.mesh && visual.mesh.isEnabled ? visual.mesh.isEnabled() : true, labelEnabled: visual.label && visual.label.isEnabled ? visual.label.isEnabled() : true
            };
        }
        const saved = mapHiddenPlayerVisual;
        if (!saved) {
            return;
        }
        try {
            saved.mesh && saved.mesh.setEnabled && saved.mesh.setEnabled(false);
        } catch (_err) {
        }
        try {
            saved.label && saved.label.setEnabled && saved.label.setEnabled(false);
        } catch (_err) {
        }
    }

    static activateOrbitCamera() {
        if (!babylonScene || !babylonCamera) {
            return;
        }
        restorePlayerCameraSelf();
        if (babylonPovCamera && babylonScene.activeCamera === babylonPovCamera) {
            const pos = babylonPovCamera.position.clone(), forward = babylonPovCamera.getForwardRay(1).direction;
            babylonPovCamera.detachControl(mapCanvas);
            babylonScene.activeCamera = babylonCamera;
            babylonCamera.setTarget(pos.add(forward));
            babylonCamera.radius = 1;
            babylonCamera.setPosition(pos);
        }
        babylonScene.activeCamera = babylonCamera;
        /* ArcRotateCamera itself is the one orbit implementation in every map mode.
                   CIFPlayerInput configures its physical bindings but does not implement a
                   second alpha/beta controller.  Keeping Babylon attached here avoids mode-
                   transition states where the active camera exists but has no live pointer
                   input (the intermittent Safari "stuck" state). */ try {
            babylonCamera.attachControl(mapCanvas, true);
        } catch (_err) {
        }
        CIFMapRuntime.configureOrbitCameraControls();
    }
    /**
         * configureOrbitCameraControls()
         *
         * Keeps the orbit camera usable at every map scale.  Left drag remains orbit;
         * right drag is handled separately as camera-plane pan; wheel changes radius.
         */

    static configureOrbitCameraControls() {
        if (!babylonCamera || !mapCanvas || !window.BABYLON) {
            return;
        }
        const radius=Math.max(.25,Number(babylonCamera.radius)||1);
        babylonCamera.lowerRadiusLimit = Math.max(.05,radius*.01);
        /* Orbit azimuth is deliberately unbounded.  Imported/restored ArcRotateCamera
                   state may carry alpha limits;
                    those create a hard left/right stop even though
                   the map controller itself applies no such restriction. */ babylonCamera.lowerAlphaLimit = null;
        babylonCamera.upperAlphaLimit = null;
        /* Radius limits belong to the loaded scene, not to a legacy Frobozz world size.
                   fitMapCamera/camera presets establish a scene-relative upper limit. */ if(!Number.isFinite(Number(babylonCamera.upperRadiusLimit))||Number(babylonCamera.upperRadiusLimit)<=radius) babylonCamera.upperRadiusLimit=Math.max(radius*6,radius+10);
        /* Build editing can span very large authored floor stacks.  Keep the far
                   clip plane comfortably beyond the orbit envelope;
                    this affects clipping
                   only, not navigation or framing. */ babylonCamera.maxZ=10000000;
        /* Percentage-based wheel zoom intentionally scales with orbit radius, but 1% can
                   become effectively motionless on Safari/trackpads after zooming into a small
                   radius.  Keep proportional zoom while giving each wheel gesture useful travel. */ babylonCamera.wheelDeltaPercentage = .025;
        const pointers = babylonCamera.inputs && babylonCamera.inputs.attached && babylonCamera.inputs.attached.pointers;
        if (pointers) {
            pointers.buttons = [0, 2];
            pointers.panningMouseButton = 2;
            pointers.angularSensibilityX = Math.max(160, Number(mapCanvas.clientWidth) || 800);
            pointers.angularSensibilityY = Math.max(160, Number(mapCanvas.clientHeight) || 600);
        }
        const h=Math.max(1,Number(mapCanvas.clientHeight)||1),fov=Math.max(.01,Math.min(Math.PI-.01,Number(babylonCamera.fov)||.8)),worldPerPixel=(2*Math.max(Number.EPSILON,Number(babylonCamera.radius)||1)*Math.tan(fov*.5))/h;
        babylonCamera.panningSensibility = 1/Math.max(Number.EPSILON,worldPerPixel);
    }
    /**
         * bindOrbitPlanePanControls()
         *
         * Right-button drag pans exactly in the active camera image plane, like dragging
         * a 2D image.  The ArcRotate target moves while alpha/beta/radius are preserved.
         */

    static bindOrbitPlanePanControls() {
        if (!mapCanvas || mapCanvas.__ifplayerOrbitPlanePanBound) {
            return;
        }
        mapCanvas.__ifplayerOrbitPlanePanBound = true;
        const state ={
            active: false, pointerId: null, x: 0, y: 0, moved: false
        };
        const stop = e => {
            if (!state.active || (state.pointerId !== null && e.pointerId !== state.pointerId)) {
                return;
            }
            state.active = false;
            const didMove = state.moved;
            state.moved = false;
            try {
                mapCanvas.releasePointerCapture && mapCanvas.releasePointerCapture(e.pointerId);
            } catch (_err) {
            }
            state.pointerId = null;
            if (didMove) {
                CIFMapRuntime.enterFlyFromCurrentView();
            }
            e.preventDefault();
            e.stopImmediatePropagation();
        };
        mapCanvas.addEventListener('contextmenu', e => e.preventDefault());
        /* In Orbit, the first navigation key is an explicit transition into Fly.
                   Seed the newly-created controller with that same key so the initiating
                   press is not lost during the controller swap. */ window.addEventListener('keydown', e => {
            if (!babylonScene || babylonScene.activeCamera !== babylonCamera || typeof stageMode !== 'undefined' && stageMode !== 'map') {
                return;
            }
                const t=e.target,tag=String(t?.tagName||'').toLowerCase();
                if (t&&(t.isContentEditable||tag==='input'||tag==='textarea'||tag==='select')) {
                    return;
                }
                const code = String(e.code || '');
                if (code === 'KeyF') {
                    const nextMode = CIFPlayerInput?.mapMode === 'fly' ? 'orbit' : 'fly';
                    CIFPlayerInput?.SetViewMode?.('map', nextMode);
                    e.preventDefault();
                    e.stopImmediatePropagation();
                    return;
                }
                const action=({
                KeyW:'forward',KeyS:'backward',KeyA:'left',KeyD:'right',ArrowLeft:'look_left',ArrowRight:'look_right',ArrowUp:'look_up',ArrowDown:'look_down'
            })[code];
             if (!action) {
                 return;
             }
             if(CIFPlayerInput?.mapMode!=='fly') {
                CIFMapRuntime.enterFlyFromCurrentView();
                    CIFPlayerInput?.mapController?.held?.add(action);
                    e.preventDefault();
                    e.stopImmediatePropagation();
            }
        }, true);
        mapCanvas.addEventListener('pointerdown', e => {
            if (e.button !== 2 || !babylonCamera || !babylonScene || babylonScene.activeCamera !== babylonCamera) {
                return;
            }
                state.active = true;
                state.pointerId = e.pointerId;
                state.x = e.clientX;
                state.y = e.clientY;
                state.moved = false;
                try {
                mapCanvas.setPointerCapture && mapCanvas.setPointerCapture(e.pointerId);
            } catch (_err) {
            }
            resetMapCameraInertia();
             e.preventDefault();
             e.stopImmediatePropagation();
        }, true);
        mapCanvas.addEventListener('pointermove', e => {
            if (!state.active || state.pointerId !== e.pointerId || !babylonCamera || babylonScene.activeCamera !== babylonCamera) {
                return;
            }
                const dx = e.clientX - state.x, dy = e.clientY - state.y;
                if (Math.abs(dx) + Math.abs(dy) > .01) {
                    state.moved = true;
                }
                state.x = e.clientX;
                state.y = e.clientY;
                const h = Math.max(1, Number(mapCanvas.clientHeight) || 1);
                const radius = Math.max(.25, Number(babylonCamera.radius) || 1);
                const fov = Math.max(.1, Math.min(Math.PI - .1, Number(babylonCamera.fov) || .8));
                const worldPerPixel = (2 * radius * Math.tan(fov * .5)) / h;
                /* A mathematically exact image-plane pan grows linearly with orbit radius.
                           That is useful for a 2D image viewer but becomes too aggressive when an
                           IF world is viewed from far away.  Keep near-field panning unchanged and
                           make the distance response sub-linear beyond a modest orbit radius. */ const distanceAttenuation = Math.pow(Math.max(1, radius / 24), -0.28);
                               /* Right-drag is an editing/navigation gesture, so keep it deliberately
                           calmer than a literal grab-the-image pan.  The distance attenuation
                           above still controls scaling at large radii;
                            this fixed gain reduces
                           sensitivity uniformly without changing orbit, wheel zoom, or picking. */ const panPerPixel = worldPerPixel * distanceAttenuation * 0.70;
                               const right = babylonCamera.getDirection(BABYLON.Axis.X).normalize();
                               const up = babylonCamera.getDirection(BABYLON.Axis.Y).normalize();
                               const delta = right.scale(-dx * panPerPixel).add(up.scale(dy * panPerPixel));
                               babylonCamera.setTarget(babylonCamera.target.add(delta));
                               e.preventDefault();
                               e.stopImmediatePropagation();
        }, true);
        mapCanvas.addEventListener('pointerup', stop, true);
        mapCanvas.addEventListener('pointercancel', stop, true);
    }
    /** Switch Build navigation from Orbit to free Fly without changing the current view. */

    static recenterOrbitOnVisibleStructure({
        animate = false, duration = 220
    }
    ={
    }) {
        if (!babylonCamera || !babylonScene || babylonScene.activeCamera !== babylonCamera) {
            return;
        }
        const preset = cameraPresetForVisibleRooms({
            sectionView: mapViewMode === 'floor', allLevels: mapLayerFilter === null
        });
        if (!preset || !preset.target) {
            return;
        }
        CIFMapRuntime.configureOrbitCameraControls();
        resetMapCameraInertia();
        if (!animate) {
            babylonCamera.setTarget(preset.target);
            return;
        }
        const token = ++mapCameraAnimationToken, start = babylonCamera.target.clone(), started = performance.now();
        const frame = now => {
            if (token !== mapCameraAnimationToken || !babylonCamera || babylonScene.activeCamera !== babylonCamera) {
                return;
            }
            const raw = Math.min(1, (now - started) / Math.max(1, duration)), t = easeMapMode(raw);
            babylonCamera.setTarget(BABYLON.Vector3.Lerp(start, preset.target, t));
            if (raw < 1) {
                requestAnimationFrame(frame);
            }
        };
        requestAnimationFrame(frame);
    }
    /** Ensure Current Selection has at least one valid room and return its rooms. */

    static animateOrbitCamera(preset,{
        duration = 620
    }
    ={
    }) {
        if (!preset || !babylonCamera) {
            return;
        }
        activateOrbitCamera();
        resetMapCameraInertia();
        /* A spacing/floor refit can require a much larger orbit radius than the
                   previously fitted board.  Expand the ArcRotate limits BEFORE the
                   radius animation so Babylon does not clamp the camera against stale
                   compact-layout limits and make orbit input appear stuck. */ if (Number.isFinite(Number(preset.lowerRadiusLimit))) babylonCamera.lowerRadiusLimit = Number(preset.lowerRadiusLimit);
        if (Number.isFinite(Number(preset.upperRadiusLimit))) {
            babylonCamera.upperRadiusLimit = Math.max(Number(preset.upperRadiusLimit), Number(preset.radius) || 0);
        }
        const token = ++mapCameraAnimationToken, startTarget = babylonCamera.target.clone(), startAlpha = Number(babylonCamera.alpha), startBeta = Number(babylonCamera.beta), startRadius = Number(babylonCamera.radius), started = performance.now();
        /**
                 * Local helper for frame within the enclosing viewer operation.
                 */ const frame = now => {
            if (token !== mapCameraAnimationToken) {
                return;
            }
            const raw = Math.min(1, (now - started) / duration), t = easeMapMode(raw);
            babylonCamera.setTarget(BABYLON.Vector3.Lerp(startTarget, preset.target, t));
            babylonCamera.alpha = startAlpha + (preset.alpha - startAlpha) * t;
            babylonCamera.beta = startBeta + (preset.beta - startBeta) * t;
            babylonCamera.radius = startRadius + (preset.radius - startRadius) * t;
            if (raw < 1) {
                requestAnimationFrame(frame);
            }
        };
        requestAnimationFrame(frame);
    }

    static frameSelectedMapSection({
        animate = true
    }
    ={
    }) {
        const preset = cameraPresetForVisibleRooms({
            sectionView: true
        });
        if (animate) {
            animateOrbitCamera(preset);
        }
        else if (preset) {
            activateOrbitCamera();
            babylonCamera.setTarget(preset.target);
            babylonCamera.alpha = preset.alpha;
            babylonCamera.beta = preset.beta;
            babylonCamera.radius = preset.radius;
        }
    }

    static ensurePovCamera() {
        if (babylonPovCamera || !babylonScene) {
            return babylonPovCamera;
        }
        /* Camera-only player overlay: keep Babylon's normal mouse/touch look inputs.  Translation speed is zero because world position is supplied by the selected agent every frame. */ babylonPovCamera = new BABYLON.UniversalCamera('player-follow-camera', BABYLON.Vector3.Zero(), babylonScene);
        babylonPovCamera.minZ = .05;
        babylonPovCamera.speed = 0;
        babylonPovCamera.angularSensibility = 1800;
        return babylonPovCamera;
    }

    static enterAgentPov(name,{
        animate = true
    }
    ={
    }) {
        mapDroneOrbitYaw = 0;
        mapDroneElevation = .78;
        mapDroneRadius = Math.max(6, Math.min(14, mapDroneRadius || 9));
        const pose = droneDesiredPose(name, lastLiveState || {
        });
        if (!pose) {
            setLiveIndicator(`Map drone: ${name} position unavailable`);
            return;
        }
        mapViewMode = 'agent';
        mapAgentViewName = name;
        mapDroneFollowName = name;
        mapAgentEnclosureLayer = null;
        mapAgentEnclosureRoomId = '';
        mapDroneFreeLook = false;
        mapLayerFilter = null;
        mapCheckerboardsVisible = false;
        /* Agent view keeps the canonical layer spacing.  The earlier 0.5 correction belonged to checker-cell PHASE, not semantic-layer Y spacing; shrinking the layer transform moved the wrong coordinate system. */ setMapLayerSpacingFactor(1,{
            animate, refit: false
        });
        setMapFloorScale(0,{
            animate
        });
        ensureCurrentAgentEnclosure();
        syncCurrentAgentEnclosureToRuntime();
        applyMapVisibility();
        const pov = ensurePovCamera(), sourceCamera = babylonScene.activeCamera || babylonCamera, startPos = sourceCamera && sourceCamera.position ? sourceCamera.position.clone() : pose.position.clone(), startTarget = sourceCamera && sourceCamera.getTarget ? sourceCamera.getTarget().clone() : pose.target.clone();
        try {
            sourceCamera && sourceCamera.detachControl && sourceCamera.detachControl(mapCanvas);
        } catch (_err) {
        }
        pov.position.copyFrom(startPos);
        pov.setTarget(startTarget);
        babylonScene.activeCamera = pov;
        const token = ++mapCameraAnimationToken, started = performance.now(), duration = animate ? 700 : 1;
        /**
                 * Local helper for frame within the enclosing viewer operation.
                 */ const frame = now => {
            if (token !== mapCameraAnimationToken || mapViewMode !== 'agent' || mapAgentViewName !== name) {
                return;
            }
            const livePose = droneDesiredPose(name, lastLiveState || {
            }) || pose, raw = Math.min(1, (now - started) / duration), t = easeMapMode(raw);
            pov.position.copyFrom(BABYLON.Vector3.Lerp(startPos, livePose.position, t));
            pov.setTarget(BABYLON.Vector3.Lerp(startTarget, livePose.target, t));
            if (raw < 1) {
                requestAnimationFrame(frame);
            }
            else {
                mapDroneLastFollowTime = performance.now();
                syncMapControls();
            }
        };
        requestAnimationFrame(frame);
        setLiveIndicator(`Map drone: ${name} \u00b7 drag=look \u00b7 Shift+drag=orbit \u00b7 wheel=radius`);
    }

    static chessboardCenterForRoom(room) {
        if (!room || !window.BABYLON) {
            return null;
        }
        const layer = Number(mapNodeLayer(gltfExtras(room)));
        if (!Number.isFinite(layer)) {
            return null;
        }
        for (const node of babylonLayerNodes || []) {
            const md = gltfExtras(node);
            if (String(md.type || '') !== 'section_floor' || Number(md.layer) !== layer) {
                continue;
            }
            try {
                node.computeWorldMatrix && node.computeWorldMatrix(true);
                const p = node.getAbsolutePosition ? node.getAbsolutePosition() : node.position;
                if (p && Number.isFinite(p.x) && Number.isFinite(p.z)) {
                    return new BABYLON.Vector3(p.x, layer, p.z);
                }
            } catch (_err) {
            }
        }
        const rooms = [...babylonRoomNodes.values()].filter(candidate => Number(mapNodeLayer(gltfExtras(candidate))) === layer);
        const points=[];
        for(const candidate of rooms) {
            try {
                candidate.computeWorldMatrix&&candidate.computeWorldMatrix(true);
                const p=candidate.getAbsolutePosition();
                if (p&&Number.isFinite(p.x)&&Number.isFinite(p.z)) {
                    points.push(p);
                }
            }catch(_err) {
            }
        }
        if (!points.length) {
            return null;
        }
        const minX=Math.min(...points.map(p=>p.x)),maxX=Math.max(...points.map(p=>p.x)),minZ=Math.min(...points.map(p=>p.z)),maxZ=Math.max(...points.map(p=>p.z));
        return new BABYLON.Vector3((minX+maxX)*.5,layer,(minZ+maxZ)*.5);
    }

    static horizonTargetFromRoom(room, eye) {
        if (!room || !eye || !window.BABYLON) {
            return null;
        }
        const center = chessboardCenterForRoom(room);
        if (!center) {
            return eye.add(new BABYLON.Vector3(0, 0, 1));
        }
        let dx=center.x-eye.x,dz=center.z-eye.z;
        if(Math.abs(dx)+Math.abs(dz)<.0001) {
            dx=0;
            dz=1;
        }
        return new BABYLON.Vector3(eye.x+dx,eye.y,eye.z+dz);
    }

    static roomCameraPose(room) {
        if (!room || !window.BABYLON) {
            return null;
        }
        const info=roomCenterAndTop(room),md=gltfExtras(room),eyeLift=Math.max(.75,Number(md.player_height||3)*.72);
        const eye=new BABYLON.Vector3(info.center.x,info.center.y+eyeLift,info.center.z);
        return {
            eye,target:horizonTargetFromRoom(room,eye)
        };
    }

    static async focusCameraOnSpatialRoom(spatialRoom) {
        if (!spatialRoom) {
            return;
        }
        await ensureBabylon();
        const key=spatialRoomBabylonKey(spatialRoom), room=babylonRoomNodes.get(key) || babylonRoomNodes.get(String(spatialRoom.canonical_room_id||''));
        if(!room) {
            setLiveIndicator(`${uiString('room_camera_failed','Room camera unavailable')}: ${spatialRoom.name||spatialRoom.canonical_room_id||key}`);
            return;
        }
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        const info=roomCenterAndTop(room), md=gltfExtras(room), cell=Math.max(1,Number(md.grid_cell_size||md.grid_cell_width||16));
        const target=new BABYLON.Vector3(info.center.x,info.center.y,info.center.z);
        mapAgentViewName='';
        mapDroneFollowName='';
        restorePlayerCameraSelf();
        activateOrbitCamera();
        resetMapCameraInertia();
        CIFMapRuntime.configureOrbitCameraControls();
        const radius=Math.max(cell*1.35,Number(md.player_height||3)*3.25,8);
        const preset={
            target,alpha:Number(babylonCamera.alpha),beta:Number(babylonCamera.beta),radius,lowerRadiusLimit:Math.max(.05,radius*.01),upperRadiusLimit:Math.max(radius*6,radius+10)
        };
        animateOrbitCamera(preset,{
            duration:450
        });
        setLiveIndicator(`${uiString('room_camera_status','Room camera')}: ${spatialRoom.name||spatialRoom.canonical_room_id||key}`);
    }

    static playerCameraAnchor(name, st) {
        const rec = agentAnimatedAnchor(name, st);
        if (!rec || !rec.position) {
            return null;
        }
        const agent = mapAgentRecord(name, st) || {
        }, room = resolveMapAgentRoom(agent, st), md = room ? gltfExtras(room) :{
        }, eyeLift = Math.max(.75, Number(md.player_height || 3) * .72), eye=rec.position.add(new BABYLON.Vector3(0, eyeLift, 0));
        return {
            eye, room, target: room ? horizonTargetFromRoom(room, eye) : eye.add(new BABYLON.Vector3(0,0,1))
        };
    }

    static enterPlayerCameraOverlay(name,{
        animate = true
    }
    ={
    }) {
        if (!babylonScene || !babylonCamera || !window.BABYLON) {
            return;
        }
        const rec=agentAnimatedAnchor(name,lastLiveState|| {
        });
        if(!rec||!rec.position) {
            setLiveIndicator(`Agent orbit: ${name} position unavailable`);
            return;
        }
        restorePlayerCameraSelf();
        mapAgentViewName=name;
        mapDroneFollowName='';
        activateOrbitCamera();
        const target=rec.position.add(new BABYLON.Vector3(0,1.05,0));
        const heading=rec.heading&&rec.heading.lengthSquared&&rec.heading.lengthSquared()>.0001?Math.atan2(rec.heading.x,rec.heading.z):0;
        animateOrbitCamera({
            target,alpha:heading+Math.PI,beta:.92,radius:8.5,lowerRadiusLimit:.35,upperRadiusLimit:80
        },{
            duration:animate?420:1
        });
        setLiveIndicator(`Agent orbit: ${name} \u00b7 orbit / pan / zoom`);
        syncMapControls();
    }

    static updateDroneCameraFollow() {
        if (!babylonPovCamera || !babylonScene || babylonScene.activeCamera !== babylonPovCamera || !mapAgentViewName) {
            return;
        }
        hidePlayerCameraSelf(mapAgentViewName);
        const anchor = playerCameraAnchor(mapAgentViewName, lastLiveState || {
        });
        if (anchor) {
            babylonPovCamera.position.copyFrom(anchor.eye);
            babylonPovCamera.setTarget(anchor.target || anchor.eye.add(new BABYLON.Vector3(0,0,1)));
        }
    }

    static updateAgentPovCamera(st) {
    }

    static fitMapCamera({
        sectionView = false, allLevels = false
    }
    ={
    }) {
        if (!babylonScene || !babylonCamera) {
            return;
        }
        const rooms = [...babylonRoomNodes.values()].filter(room => {
            const md = gltfExtras(room), layer = mapNodeLayer(md);
                return (mapLayerFilter === null || layer === mapLayerFilter) && (!room.isEnabled || room.isEnabled());
        });
        if (!rooms.length) {
            return;
        }
        let min = new BABYLON.Vector3(Infinity, Infinity, Infinity), max = new BABYLON.Vector3(-Infinity, -Infinity, -Infinity);
        for (const room of rooms) {
            room.computeWorldMatrix && room.computeWorldMatrix(true);
            try {
                const b = room.getHierarchyBoundingVectors(true);
                if (b && Number.isFinite(b.min.x) && Number.isFinite(b.max.x)) {
                    min = BABYLON.Vector3.Minimize(min, b.min);
                    max = BABYLON.Vector3.Maximize(max, b.max);
                    continue;
                }
            } catch (_err) {
            }
            const p = room.getAbsolutePosition();
            min = BABYLON.Vector3.Minimize(min, p);
            max = BABYLON.Vector3.Maximize(max, p);
        }
        const extent = max.subtract(min), center = min.add(max).scale(.5);
        /* Default Build framing is centered on the actual visible model bounds.
                   Environment ground is not part of these bounds, so it must not pull the
                   castle upward in the viewport.  Navigation after this initial/reset fit is
                   unchanged. */ babylonCamera.setTarget(center);
        const canvasW=Math.max(1,mapCanvas&&mapCanvas.clientWidth||1),canvasH=Math.max(1,mapCanvas&&mapCanvas.clientHeight||1),aspect=Math.max(.1,canvasW/canvasH),fov=Math.max(.25,Number(babylonCamera.fov)||.8);
        const halfX=Math.max(.5,extent.x*.5),halfY=Math.max(.5,extent.y*.5),halfZ=Math.max(.5,extent.z*.5);
        const projectedHalfHeight=sectionView?Math.max(halfZ,halfX/aspect):Math.max(halfY,halfZ,halfX/aspect);
        const radius=Math.max(2,((projectedHalfHeight/Math.tan(fov*.5))+Math.max(2,Math.max(extent.x,extent.y,extent.z)*.18))*.82);
        babylonCamera.radius = radius;
        babylonCamera.lowerRadiusLimit = Math.max(.05, radius * .01);
        babylonCamera.upperRadiusLimit = Math.max(radius * 6, radius + 10);
        babylonCamera.lowerBetaLimit = .03;
        babylonCamera.upperBetaLimit = Math.PI - .03;
    }

}

window.CIFMapCamera=CIFMapCamera;
console.info('[CIF Map] CIFMapCamera loaded');
