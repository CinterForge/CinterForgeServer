// =============================================================================
// CINTERFORGE IF FILE PURPOSE
// Map scene/presentation ownership: geometry, labels, connections, environment, agents, and live map rendering.
// =============================================================================
class CIFMap {
    static mapAgentRecord(name, st) {
        const key = String(name || '').toLowerCase();
        const player = (st && st.player_session) || {
        }, locations=player.agent_locations|| {
        };
        if (key === 'player') {
            const loc=locations.Player|| {
            };
            return {
                name: 'Player', room_id: loc.room_id||player.current_room, room_name: loc.room_name||player.current_location, inventory: player.inventory || []
            };
        }
        if (key === 'agatha') {
            const loc=locations.Agatha|| {
            };
            return {
                name: 'Agatha', room_id: loc.room_id||'', room_name: loc.room_name||''
            };
        }
        return ((st && st.specialists) || []).find(w => String((w && w.name) || '').toLowerCase() === key) || null;
    }
    static agentEyePosition(name, st) {
        const agent = mapAgentRecord(name, st);
        const room = resolveMapAgentRoom(agent, st);
        if (!agent || !room) {
            return null;
        }
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        const p = room.getAbsolutePosition();
        const top = platformTopWorld(room);
        return {
            agent, room, eye: new BABYLON.Vector3(p.x, top + 1.35, p.z)
        };
    }
    static agentAnimatedAnchor(name, st) {
        const key = String(name || '').toLowerCase();
        if (key === 'agatha' && babylonPlayer) {
            const p = babylonPlayer.getAbsolutePosition().clone();
            return {
                position: p, heading: agathaTravelHeading && agathaTravelHeading.clone ? agathaTravelHeading.clone() : null
            };
        }
        for (const [workerName, rec] of babylonSpecialists.entries()) {
            if (String(workerName).toLowerCase() !== key || !rec.mesh) {
                continue;
            }
            return {
                position: rec.mesh.getAbsolutePosition().clone(), heading: rec.heading && rec.heading.clone ? rec.heading.clone() : null
            };
        }
        const fallback = agentEyePosition(name, st);
        return fallback ? {
            position: fallback.eye.clone(), heading: null
        }
        : null;
    }
    static ensureCurrentAgentEnclosure() {
        if (!babylonScene || !window.BABYLON || mapViewMode !== 'agent' || !mapAgentSolidFloorVisible || !mapAgentViewName || !lastLiveState) {
            return null;
        }
        const followed = mapAgentRecord(mapAgentViewName, lastLiveState);
        const room = resolveMapAgentRoom(followed, lastLiveState);
        if (!room) {
            return null;
        }
        const md = gltfExtras(room);
        const layer = mapNodeLayer(md);
        const roomId = String(md.room_id || (followed && followed.room_id) || '');
        if (layer === null) {
            return null;
        }
        let hasFloor = false;
        let hasWalls = 0;
        let hasCeiling = false;
        for (const rec of babylonLayerNodes) {
            const rmd = rec.md || {
            };
            if (mapNodeLayer(rmd) !== layer) {
                continue;
            }
            const t = String(rmd.type || '');
            if (t === 'agent_floor') {
                hasFloor = true;
            } else if (t === 'agent_wall') hasWalls++;
            else if (t === 'agent_ceiling') hasCeiling = true;
        }
        if (mapAgentEnclosureLayer !== layer || !hasFloor || hasWalls !== 4 || !hasCeiling) {
            console.info('[if-agent-enclosure] rebuild', {
                agent: mapAgentViewName, fromLayer: mapAgentEnclosureLayer, toLayer: layer, room: roomId, hasFloor, hasWalls, hasCeiling
            });
            createAgentSolidFloors(layer);
            mapAgentEnclosureLayer = layer;
        }
        mapAgentEnclosureRoomId = roomId;
        return {
            followed, room, md, layer, roomId
        };
    }
    static syncCurrentAgentEnclosureToRuntime() {
        const active = ensureCurrentAgentEnclosure();
        if (!active || !mapAgentEnclosureRoot) {
            return false;
        }
        const {
            room, md: roomMd, layer
        }
        = active;
        /* v461: the enclosure is ONE rigid transform.  Floors, walls and ceiling are
                           children and are never independently translated after construction.  The
                           followed room supplies only the active level's final world-space Y. */
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        const walkY = platformTopWorld(room);
        if (!Number.isFinite(Number(walkY))) {
            return false;
        }
        const cell = Math.max(1, Number(roomMd.grid_cell_size || roomMd.grid_cell_width || roomMd.grid_cell_depth || 8));
        const plankBelowWalk = Math.max(.055, cell * .008);
        const surfaceGap = .035;
        const targetFloorTop = Number(walkY) - plankBelowWalk - surfaceGap;
        let floorRec = null;
        let actualFloorTop = null;
        for (const rec of babylonLayerNodes) {
            const md = rec.md || {
            };
            if (md.type !== 'agent_floor' || mapNodeLayer(md) !== layer || !rec.node) {
                continue;
            }
            try {
                rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
                const b = rec.node.getHierarchyBoundingVectors && rec.node.getHierarchyBoundingVectors(true);
                if (b && Number.isFinite(Number(b.max.y))) {
                    floorRec = rec;
                    actualFloorTop = Number(b.max.y);
                    break;
                }
            } catch (_err) {
            }
        }
        if (!floorRec || !Number.isFinite(actualFloorTop)) {
            return false;
        }
        const dy = targetFloorTop - actualFloorTop;
        if (Math.abs(dy) < 1e-4) {
            return false;
        }
        try {
            mapAgentEnclosureRoot.computeWorldMatrix && mapAgentEnclosureRoot.computeWorldMatrix(true);
            const p = mapAgentEnclosureRoot.getAbsolutePosition().clone();
            p.y += dy;
            mapAgentEnclosureRoot.setAbsolutePosition(p);
            mapAgentEnclosureRoot.computeWorldMatrix && mapAgentEnclosureRoot.computeWorldMatrix(true);
        } catch (_err) {
            return false;
        }
        return true;
    }
    static lockAgentEnclosureToFloor(layer) {
        /* Compatibility name retained for callers, but v461 deliberately performs no
                           corrective geometry.  The enclosure is rigidly parented.  This function is
                           now an invariant checker so a future regression is visible instead of being
                           hidden by another per-frame repair. */
        if (!babylonScene || !window.BABYLON) return false;
        let floorBounds = null;
        let maxVerticalGap = 0;
        let maxSideGap = 0;
        let walls = 0;
        for (const rec of babylonLayerNodes) {
            const md = rec.md || {
            };
            if (md.type !== 'agent_floor' || mapNodeLayer(md) !== Number(layer) || !rec.node) {
                continue;
            }
            try {
                rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
                floorBounds = rec.node.getHierarchyBoundingVectors && rec.node.getHierarchyBoundingVectors(true);
            } catch (_err) {
            }
            if (floorBounds) {
                break;
            }
        }
        if (!floorBounds) {
            return false;
        }
        const top = Number(floorBounds.max.y);
        const minX = Number(floorBounds.min.x);
        const maxX = Number(floorBounds.max.x);
        const minZ = Number(floorBounds.min.z);
        const maxZ = Number(floorBounds.max.z);
        for (const rec of babylonLayerNodes) {
            const md = rec.md || {
            };
            if (md.type !== 'agent_wall' || mapNodeLayer(md) !== Number(layer) || !rec.node) {
                continue;
            }
            try {
                rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
                const b = rec.node.getHierarchyBoundingVectors && rec.node.getHierarchyBoundingVectors(true);
                if (!b) {
                    continue;
                }
                walls++;
                maxVerticalGap = Math.max(maxVerticalGap, Math.abs(Number(b.min.y) - top));
                const side = String(md.side || '');
                if (side === 'north') {
                    maxSideGap = Math.max(maxSideGap, Math.abs(Number(b.min.z) - minZ));
                } else if (side === 'south') maxSideGap = Math.max(maxSideGap, Math.abs(Number(b.max.z) - maxZ));
                else if (side === 'west') maxSideGap = Math.max(maxSideGap, Math.abs(Number(b.min.x) - minX));
                else if (side === 'east') maxSideGap = Math.max(maxSideGap, Math.abs(Number(b.max.x) - maxX));
            } catch (_err) {
            }
        }
        if (maxVerticalGap > .02 || maxSideGap > .06) console.warn('[if-agent-enclosure] rigid invariant mismatch', {
            layer, walls, maxVerticalGap, maxSideGap
        });
        return walls === 4;
    }
    static agentEnclosureBounds(name, st) {
        if (!mapAgentSolidFloorVisible || !babylonScene) {
            return null;
        }
        const followed = mapAgentRecord(name, st || {
        }), room = resolveMapAgentRoom(followed, st || {
        });
        if (!room) {
            return null;
        }
        const layer = mapNodeLayer(gltfExtras(room));
        if (layer === null) {
            return null;
        }
        let floorTop = null;
        let floorBottom = null;
        let floorMinX = null;
        let floorMaxX = null;
        let floorMinZ = null;
        let floorMaxZ = null;
        let ceilingBottom = null;
        let ceilingTop = null;
        let wallTop = null;
        for (const rec of babylonLayerNodes) {
            const md = rec.md || {
            };
            if (mapNodeLayer(md) !== layer || !rec.node) {
                continue;
            }
            if (md.type === 'agent_floor') {
                try {
                    rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
                    const b = rec.node.getHierarchyBoundingVectors ? rec.node.getHierarchyBoundingVectors(true) : null;
                    if (b && Number.isFinite(b.max.y)) {
                        floorTop = b.max.y;
                        floorBottom = Number.isFinite(b.min.y) ? b.min.y : b.max.y;
                        floorMinX = Number.isFinite(b.min.x) ? b.min.x : floorMinX;
                        floorMaxX = Number.isFinite(b.max.x) ? b.max.x : floorMaxX;
                        floorMinZ = Number.isFinite(b.min.z) ? b.min.z : floorMinZ;
                        floorMaxZ = Number.isFinite(b.max.z) ? b.max.z : floorMaxZ;
                    }
                } catch (_err) {
                }
            }
            if (md.type === 'agent_wall') {
                try {
                    rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
                    const b = rec.node.getHierarchyBoundingVectors ? rec.node.getHierarchyBoundingVectors(true) : null;
                    if (b && Number.isFinite(b.max.y)) {
                        wallTop = wallTop === null ? b.max.y : Math.max(wallTop, b.max.y);
                    }
                } catch (_err) {
                }
            }
            if (md.type === 'agent_ceiling') {
                try {
                    rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
                    const b = rec.node.getHierarchyBoundingVectors ? rec.node.getHierarchyBoundingVectors(true) : null;
                    if (b && Number.isFinite(b.min.y)) {
                        ceilingBottom = b.min.y;
                        ceilingTop = Number.isFinite(b.max.y) ? b.max.y : b.min.y;
                    }
                } catch (_err) {
                }
            }
        }
        /* Prefer the explicit current-level ceiling.  The next higher solid slab is only a backward-compatible fallback. If this is the top mapped level, use the wall top as a closed virtual ceiling so orbit controls still cannot leave the room volume. */
        if (ceilingBottom === null) for (const rec of babylonLayerNodes) {
            const md = rec.md || {
            };
            if (md.type !== 'agent_floor' || !rec.node || mapNodeLayer(md) === layer) {
                continue;
            }
            try {
                rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
                const b = rec.node.getHierarchyBoundingVectors ? rec.node.getHierarchyBoundingVectors(true) : null;
                if (!b || !Number.isFinite(b.min.y) || floorTop === null || b.min.y <= floorTop) {
                    continue;
                }
                if (ceilingBottom === null || b.min.y < ceilingBottom) {
                    ceilingBottom = b.min.y;
                    ceilingTop = Number.isFinite(b.max.y) ? b.max.y : b.min.y;
                }
            } catch (_err) {
            }
        }
        if (ceilingBottom === null) {
            ceilingBottom = wallTop;
            ceilingTop = wallTop;
        }
        if (floorTop === null || ceilingBottom === null || ceilingBottom <= floorTop + .8) {
            return null;
        }
        return {
            layer, floorTop, floorBottom: floorBottom === null ? floorTop : floorBottom, floorMinX, floorMaxX, floorMinZ, floorMaxZ, ceilingBottom, ceilingTop: ceilingTop === null ? ceilingBottom : ceilingTop
        };
    }
    static constrainDronePoseToEnclosure(name, st, pose) {
        if (!pose) {
            return pose;
        }
        const bounds = agentEnclosureBounds(name, st);
        if (!bounds) {
            return pose;
        }
        const clearance = .55;
        const lo = bounds.floorTop + clearance;
        const hi = Math.max(lo + .2, bounds.ceilingBottom - clearance);
        pose.position.y = Math.max(lo, Math.min(hi, pose.position.y));
        /* Keep the drone physically inside the perimeter walls as well as between floor/ceiling.  Preserve the requested orbit bearing by shortening the eye-to-target vector before it reaches a wall instead of simply pinning X/Z onto the wall surface. */
        if ([bounds.floorMinX, bounds.floorMaxX, bounds.floorMinZ, bounds.floorMaxZ].every(Number.isFinite)) {
            const margin = .8;
            const minX = bounds.floorMinX + margin;
            const maxX = bounds.floorMaxX - margin;
            const minZ = bounds.floorMinZ + margin;
            const maxZ = bounds.floorMaxZ - margin;
            const dx = pose.position.x - pose.target.x;
            const dz = pose.position.z - pose.target.z;
            let scale = 1;
            if (dx > 0 && pose.target.x + dx > maxX) {
                scale = Math.min(scale, (maxX - pose.target.x) / dx);
            } else if (dx < 0 && pose.target.x + dx < minX) scale = Math.min(scale, (minX - pose.target.x) / dx);
            if (dz > 0 && pose.target.z + dz > maxZ) {
                scale = Math.min(scale, (maxZ - pose.target.z) / dz);
            } else if (dz < 0 && pose.target.z + dz < minZ) scale = Math.min(scale, (minZ - pose.target.z) / dz);
            scale = Math.max(.08, Math.min(1, Number.isFinite(scale) ? scale : 1));
            pose.position.x = pose.target.x + dx * scale;
            pose.position.z = pose.target.z + dz * scale;
        }
        return pose;
    }
    static droneDesiredPose(name, st) {
        const rec = agentAnimatedAnchor(name, st);
        if (!rec) {
            return null;
        }
        /* Aim at the avatar itself, not a point above its head.  The default drone sits clearly above and behind the direction of travel, while mapDroneOrbitYaw is a persistent user-controlled offset around that moving frame. */
        const target = rec.position.add(new BABYLON.Vector3(0, .12, 0));
        const heading = rec.heading && rec.heading.lengthSquared && rec.heading.lengthSquared() > .0001 ? Math.atan2(rec.heading.x, rec.heading.z) : 0;
        const azimuth = heading + Math.PI + mapDroneOrbitYaw;
        const h = Math.cos(mapDroneElevation) * mapDroneRadius;
        const y = Math.sin(mapDroneElevation) * mapDroneRadius;
        const position = target.add(new BABYLON.Vector3(Math.sin(azimuth) * h, y, Math.cos(azimuth) * h));
        return constrainDronePoseToEnclosure(name, st, {
            position, target
        });
    }
    static bindDronePointerControls() {
        if (mapDronePointerBound || !mapCanvas) {
            return;
        }
        mapDronePointerBound = true;
        mapCanvas.addEventListener('pointerdown', e => {
            if (mapViewMode !== 'agent' || e.button !== 0) {
                return;
            }
            e.preventDefault(); e.stopPropagation(); mapDroneDragging = true; mapDroneLastX = e.clientX; mapDroneLastY = e.clientY; try {
                mapCanvas.setPointerCapture(e.pointerId);
            } catch (_err) {
            }
        });
        mapCanvas.addEventListener('pointermove', e => {
            if (!mapDroneDragging || mapViewMode !== 'agent' || !babylonPovCamera) {
                return;
            }
            e.preventDefault(); const dx = e.clientX - mapDroneLastX, dy = e.clientY - mapDroneLastY; mapDroneLastX = e.clientX; mapDroneLastY = e.clientY; if (e.shiftKey) {
                /* Shift+drag moves the drone around the tracked avatar. */
                mapDroneOrbitYaw -= dx * .008; mapDroneElevation = Math.max(.22, Math.min(1.32, mapDroneElevation - dy * .006)); mapDroneFreeLook = false;
            } else {
                /* Plain drag changes only the viewing direction; the drone keeps following from its current orbit position. */
                babylonPovCamera.rotation.y += dx * .0045;
                /* Preserve full downward visibility in free-look. Babylon's pitch convention uses positive X rotation to look downward here; clamp just short of vertical to avoid a singular flip. */
                babylonPovCamera.rotation.x = Math.max(-1.54, Math.min(1.54, babylonPovCamera.rotation.x + dy * .0045)); mapDroneFreeLook = true;
            }
        });
        /**
                         * Local helper for stop within the enclosing viewer operation.
                         */
        const stop = e => {
            if (!mapDroneDragging) {
                return;
            }
            mapDroneDragging = false;
            try {
                mapCanvas.releasePointerCapture(e.pointerId);
            } catch (_err) {
            }
        };
        mapCanvas.addEventListener('pointerup', stop);
        mapCanvas.addEventListener('pointercancel', stop);
        mapCanvas.addEventListener('wheel', e => {
            if (mapViewMode !== 'agent') {
                return;
            }
            /* Wheel always changes orbit radius, Shift or no Shift. */
            /* Wheel always changes orbit radius, Shift or no Shift. */
            e.preventDefault(); e.stopPropagation(); mapDroneRadius = Math.max(2.5, Math.min(40, mapDroneRadius * Math.exp(e.deltaY * .0015))); mapDroneFreeLook = false;
        }, {
            passive: false
        });
    }
    static gltfExtras(n) {
        return (n && n.metadata && n.metadata.gltf && n.metadata.gltf.extras) || ((n && n.metadata) || {
        });
    }
    static metadataOwner(n) {
        let cur = n;
        let best = null;
        while (cur) {
            const md = gltfExtras(cur);
            if (md && md.type) {
                best = cur;
            }
            cur = cur.parent;
        }
        return best || n;
    }
    static platformTopWorld(room) {
        try {
            const bounds = room.getHierarchyBoundingVectors(true);
            if (bounds && Number.isFinite(bounds.max.y)) {
                return bounds.max.y;
            }
        } catch (_err) {
        }
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        return room.getAbsolutePosition().y + Number(gltfExtras(room).platform_top_y || 0);
    }
    static ensureAgathaRoomIndicator() {
        if (!babylonScene || !window.BABYLON) {
            return;
        }
        if (!babylonAgathaLabel) {
            const plane = BABYLON.MeshBuilder.CreatePlane('agent-label:Agatha', {
                width: 5.6, height: 1.05, sideOrientation: BABYLON.Mesh.FRONTSIDE
            }, babylonScene);
            plane.billboardMode = BABYLON.Mesh.BILLBOARDMODE_ALL;
            plane.renderingGroupId = 3;
            plane.isPickable = false;
            plane.alwaysSelectAsActiveMesh = true;
            plane.visibility = 1;
            const tex = new BABYLON.DynamicTexture('agent-label-texture:Agatha', {
                width: 768, height: 144
            }, babylonScene, false);
            tex.hasAlpha = true;
            const ctx = tex.getContext();
            ctx.clearRect(0, 0, 768, 144);
            ctx.fillStyle = 'rgba(255,255,255,0.97)';
            ctx.fillRect(6, 6, 756, 132);
            ctx.strokeStyle = '#1677ff';
            ctx.lineWidth = 8;
            ctx.strokeRect(6, 6, 756, 132);
            ctx.font = 'bold 68px Arial, sans-serif';
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillStyle = '#1677ff';
            ctx.fillText('Agatha', 384, 74);
            tex.update();
            const mat = new BABYLON.StandardMaterial('agent-label-material:Agatha', babylonScene);
            mat.diffuseTexture = tex;
            mat.opacityTexture = tex;
            mat.emissiveColor = new BABYLON.Color3(1, 1, 1);
            mat.disableLighting = true;
            mat.backFaceCulling = false;
            plane.material = mat;
            plane.metadata = {
                type: 'player_room_label'
            };
            babylonAgathaLabel = plane;
        }
    }
    static updateAgathaRoomIndicator(room) {
        if (!room) {
            return;
        }
        ensureAgathaRoomIndicator();
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        const p = room.getAbsolutePosition();
        const top = platformTopWorld(room);
        babylonAgathaLabel.setAbsolutePosition(new BABYLON.Vector3(p.x, top + 1.78, p.z));
    }
    static mapSectionColor(layer) {
        const ordinal = Math.max(0, mapLayerLevels.indexOf(Number(layer)));
        if (!Array.isArray(mapSectionPalette) || !mapSectionPalette.length) {
            if (window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE!==true) {
                console.warn('[if-map] map_section_palette unavailable; using neutral presentation color until viewer data reloads');
            }
            return '#6f7782';
        }
        return mapSectionPalette[ordinal % mapSectionPalette.length];
    }
    static layerWalkPlaneY(layer) {
        const ys = [];
        for (const room of babylonRoomNodes.values()) {
            const md = gltfExtras(room);
            if (mapNodeLayer(md) !== Number(layer)) {
                continue;
            }
            const y = platformTopWorld(room);
            if (Number.isFinite(Number(y))) {
                ys.push(Number(y));
            }
        }
        if (!ys.length) {
            return null;
        }
        ys.sort((a, b) => a - b);
        return ys[Math.floor(ys.length / 2)];
    }
    static createUnifiedAxisWidget(centerX, topY, centerZ, size) {
        if (!ifplayerFrobozzMode() || !babylonScene || !window.BABYLON) {
            return;
        }
        if (babylonUnifiedAxisWidget && babylonUnifiedAxisWidget.dispose) {
            try {
                babylonUnifiedAxisWidget.dispose(false, true);
            } catch (_) {
            }
        }
        const root = new BABYLON.TransformNode('if-world-axis-widget', babylonScene);
        root.position = new BABYLON.Vector3(centerX, topY + .7, centerZ);
        root.metadata = {
            type:'axis_widget', center_x:centerX, center_z:centerZ, size:Number(size)||16
        };
        babylonUnifiedAxisWidget = root;
        const length=Math.max(4,Number(size)||16);
        const head=length*.22;
        const wing=head*.45;
        const colors= {
            X:new BABYLON.Color3(1,.25,.25),Y:new BABYLON.Color3(.25,1,.35),Z:new BABYLON.Color3(.3,.55,1)
        };
        const makeAxis=(name,end,wingA,wingB)=> {
            const shaft=BABYLON.MeshBuilder.CreateLines(`axis-${name}-shaft`, {
                points:[BABYLON.Vector3.Zero(),end]
            },babylonScene);
            shaft.color=colors[name];
            shaft.parent=root;
            shaft.isPickable=false;
            shaft.renderingGroupId=3;
            const h1=BABYLON.MeshBuilder.CreateLines(`axis-${name}-head-a`, {
                points:[wingA,end,wingB]
            },babylonScene);
            h1.color=colors[name];
            h1.parent=root;
            h1.isPickable=false;
            h1.renderingGroupId=3;
            const tex=new BABYLON.DynamicTexture(`axis-${name}-label-tex`, {
                width:128,height:128
            },babylonScene,false);
            tex.hasAlpha=true;
            const ctx=tex.getContext();
            ctx.clearRect(0,0,128,128);
            ctx.font='bold 74px sans-serif';
            ctx.textAlign='center';
            ctx.textBaseline='middle';
            ctx.fillStyle='white';
            ctx.fillText(`+${name}`,64,64);
            tex.update(false);
            /* map.json and the unified Babylon scene are both right-handed.  Dynamic
                                       texture V orientation on these billboard planes is inverted in that
                                       presentation, so correct the label texture only;
                                        never reflect map XYZ. */
            tex.vScale=-1;
            const mat=new BABYLON.StandardMaterial(`axis-${name}-label-mat`,babylonScene);
            mat.diffuseTexture=tex;
            mat.opacityTexture=tex;
            mat.emissiveColor=colors[name];
            mat.disableLighting=true;
            mat.backFaceCulling=false;
            const label=BABYLON.MeshBuilder.CreatePlane(`axis-${name}-label`, {
                size:length*.34
            },babylonScene);
            label.position=end.scale(1.08);
            label.billboardMode=BABYLON.Mesh.BILLBOARDMODE_ALL;
            label.material=mat;
            label.parent=root;
            label.isPickable=false;
            label.renderingGroupId=3;
        };
        makeAxis('X',new BABYLON.Vector3(length,0,0),new BABYLON.Vector3(length-head,wing,0),new BABYLON.Vector3(length-head,-wing,0));
        makeAxis('Y',new BABYLON.Vector3(0,length,0),new BABYLON.Vector3(wing,length-head,0),new BABYLON.Vector3(-wing,length-head,0));
        makeAxis('Z',new BABYLON.Vector3(0,0,length),new BABYLON.Vector3(wing,0,length-head),new BABYLON.Vector3(-wing,0,length-head));
    }
    static updateUnifiedAxisWidget() {
        if (!babylonUnifiedAxisWidget || !ifplayerFrobozzMode()) {
            return;
        }
        let targetLayer = null;
        if (mapViewMode === 'floor' && mapLayerFilter !== null) {
            targetLayer = Number(mapLayerFilter);
        } else {
            const visibleLayers = babylonLayerNodes.filter(rec => (rec.md|| {
            }).type === 'section_floor' && (!rec.node.isEnabled || rec.node.isEnabled())).map(rec => Number((rec.md|| {
            }).layer)).filter(Number.isFinite);
            if (visibleLayers.length) {
                targetLayer = Math.max(...visibleLayers);
            } else {
                const levels = mapLayerLevels.map(Number).filter(Number.isFinite);
                if (levels.length) {
                    targetLayer = Math.max(...levels);
                }
            }
        }
        if (!Number.isFinite(targetLayer)) {
            return;
        }
        const floorRec = babylonLayerNodes.find(rec => (rec.md|| {
        }).type === 'section_floor' && Number((rec.md|| {
        }).layer) === Number(targetLayer));
        const centerX = floorRec && floorRec.node && floorRec.node.position ? Number(floorRec.node.position.x) : Number((babylonUnifiedAxisWidget.metadata|| {
        }).center_x)||0;
        const centerZ = floorRec && floorRec.node && floorRec.node.position ? Number(floorRec.node.position.z) : Number((babylonUnifiedAxisWidget.metadata|| {
        }).center_z)||0;
        babylonUnifiedAxisWidget.position.copyFromFloats(centerX, Number(targetLayer)+.7, centerZ);
        babylonUnifiedAxisWidget.setEnabled && babylonUnifiedAxisWidget.setEnabled(mapViewMode !== 'agent');
    }
    static createUnifiedGameLabels(topY, cellSize) {
        if (!ifplayerFrobozzMode() || !babylonScene || !window.BABYLON || !unifiedSpatialScene) {
            return;
        }
        for (const old of babylonScene.meshes.filter(m => String(m.name||'').startsWith('if-game-label:'))) {
            try {
                old.dispose(false,true);
            } catch (_) {
            }
        }
        const rooms=Object.values(unifiedSpatialScene.rooms|| {
        });
        const labels=Object.fromEntries(CIFWorldStore.storyEntries().map(([game,title])=>[String(game),String(title||game)]));
        for(const [game,text] of Object.entries(labels)) {
            const rs=rooms.filter(r=>String(r.game||'')===game);
            if (!rs.length) {
                continue;
            }
            const pts=rs.map(r=>spatialWorldXYZ(r));
            const minX=Math.min(...pts.map(p=>p[0]));
            const maxX=Math.max(...pts.map(p=>p[0]));
            const minZ=Math.min(...pts.map(p=>p[2]));
            const maxZ=Math.max(...pts.map(p=>p[2]));
            const cx=(minX+maxX)/2;
            const cz=(minZ+maxZ)/2;
            const width=Math.max(cellSize*5,Math.min((maxX-minX)+cellSize*2,cellSize*16));
            const height=Math.max(cellSize*1.35,width*.16);
            const plane=BABYLON.MeshBuilder.CreatePlane(`if-game-label:${game}`, {
                width,height,sideOrientation:BABYLON.Mesh.DOUBLESIDE
            },babylonScene);
            plane.position=new BABYLON.Vector3(cx,Number(topY)+.35,cz);
            plane.rotation.x=Math.PI/2;
            plane.renderingGroupId=3;
            plane.isPickable=false;
            const tex=new BABYLON.DynamicTexture(`if-game-label-tex:${game}`, {
                width:1536,height:256
            },babylonScene,false);
            tex.hasAlpha=true;
            const ctx=tex.getContext();
            ctx.clearRect(0,0,1536,256);
            ctx.fillStyle='rgba(255,255,255,.92)';
            ctx.fillRect(8,8,1520,240);
            ctx.strokeStyle='rgba(0,0,0,.95)';
            ctx.lineWidth=18;
            ctx.strokeRect(9,9,1518,238);
            ctx.font='bold 168px Arial, sans-serif';
            ctx.textAlign='center';
            ctx.textBaseline='middle';
            ctx.lineJoin='round';
            ctx.strokeStyle='rgba(255,255,255,1)';
            ctx.lineWidth=24;
            ctx.strokeText(text,768,132);
            ctx.fillStyle='#05070a';
            ctx.fillText(text,768,132);
            tex.update(false);
            const mat=new BABYLON.StandardMaterial(`if-game-label-mat:${game}`,babylonScene);
            mat.diffuseTexture=tex;
            mat.opacityTexture=tex;
            mat.emissiveColor=BABYLON.Color3.White();
            mat.disableLighting=true;
            mat.backFaceCulling=false;
            plane.material=mat;
            plane.metadata= {
                type:'game_label',game
            };
        }
    }
    static createSectionScenery() {
        if (!babylonScene || !window.BABYLON) {
            return;
        }
        /* Use the same authoritative lattice that the World editor uses for room
                           coordinates.  UnifiedScene does not promise a presentation-specific
                           `coordinateSystem.checkerCellSize`;
                            falling back to 16 created a second,
                           incompatible grid (Dracula's generated dungeon lattice is 9 units).  That
                           made the checker planes drift away from room centers and made spacing edits
                           visually amplify the error. */
        const gridSpec = spatialGridSpec();
        const cellSize = Math.max(1, Number(gridSpec && gridSpec.cell) || 1);
        const origin = Array.isArray(gridSpec && gridSpec.origin) ? gridSpec.origin.map(Number) : [0, 0];
        /* Checkerboard X/Z MUST be derived from the same active-story room set as
                           the World editor.  babylonRoomNodes can contain hosted/hidden rooms from
                           other stories (notably Frobozz while Dracula is active);
                            using all of them
                           recenters the checkerboard somewhere unrelated to the visible castle. */
        const roomSamples = [];
        const activeGameForGrid = String(activeGameKey() || '');
        const activeSpatialRooms = Object.values((unifiedSpatialScene && unifiedSpatialScene.rooms) || {
        }).filter(room => {
            if (!room) {
                return false;
            }
            if (ifplayerFrobozzMode()) {
                return true;
            }
            const game = String(room.game || ''); return !activeGameForGrid || !game || game === activeGameForGrid;
        });
        const seenGridNodes = new Set();
        for (const spatialRoom of activeSpatialRooms) {
            const keys = [ spatialRoomBabylonKey(spatialRoom), String(spatialRoom.canonical_room_id || ''), String(spatialRoom.id || '') ].filter(Boolean);
            let room = null;
            for (const key of keys) {
                room = babylonRoomNodes.get(key) || null;
                if (room) {
                    break;
                }
            }
            if (!room || seenGridNodes.has(room)) {
                continue;
            }
            seenGridNodes.add(room);
            room.computeWorldMatrix && room.computeWorldMatrix(true);
            const p = room.getAbsolutePosition();
            if (Number.isFinite(p.x) && Number.isFinite(p.z)) roomSamples.push( {
                room,p,spatialRoom
            });
        }
        if (!roomSamples.length) {
            return;
        }
        /* One global checker footprint for EVERY semantic floor.  map.json places every
                           room center on this one lattice;
                            therefore all games share checker phase and
                           each room center is exactly the center of a checker square. */
        let minIx=Infinity;
        let maxIx=-Infinity;
        let minIz=Infinity;
        let maxIz=-Infinity;
        let maxResidual=0;
        for(const sample of roomSamples) {
            const ix=Math.round((sample.p.x-origin[0])/cellSize);
            const iz=Math.round((sample.p.z-origin[1])/cellSize);
            minIx=Math.min(minIx,ix);
            maxIx=Math.max(maxIx,ix);
            minIz=Math.min(minIz,iz);
            maxIz=Math.max(maxIz,iz);
            maxResidual=Math.max(maxResidual,Math.abs(sample.p.x-(origin[0]+ix*cellSize)),Math.abs(sample.p.z-(origin[1]+iz*cellSize)));
        }
        const marginCells=1;
        minIx-=marginCells;
        maxIx+=marginCells;
        minIz-=marginCells;
        maxIz+=marginCells;
        const cols=maxIx-minIx+1;
        const rows=maxIz-minIz+1;
        const floorW=cols*cellSize;
        const floorD=rows*cellSize;
        /* ONE shared world-grid origin.  Rooms, checkerboards and picking all use
                           spatialGridSpec().origin.  Checker cell-count edits may change extent but
                           must never translate that origin. */
        /* The shared lattice ORIGIN is the phase anchor, not necessarily the visual
                           center of this story.  Center the checker footprint on the authored room
                           footprint IN LATTICE INDEX SPACE, while keeping every checker cell center
                           on origin + integer*cellSize.  This recenters Dracula without inventing a
                           second X/Z coordinate frame. */
        const authoredCenterIx=(minIx+maxIx)*.5;
        const authoredCenterIz=(minIz+maxIz)*.5;
        /* There is ONE grid origin. Checker extent is symmetric around that origin;
                           room positions and picking already use origin + integer*cellSize.  Never
                           recenter checker geometry from room bounds: that creates a second frame. */
        /* The lattice ORIGIN is the phase anchor;
                            it is not required to be the
                           visual center of the authored story.  Center the BOARD EXTENT on the
                           active story's authored room footprint while keeping every cell center on
                           origin + integer*cellSize.  This changes extent only;
                            it never creates a
                           second coordinate frame or moves a room. */
        const checkerCenterIx=authoredCenterIx;
        const checkerCenterIz=authoredCenterIz;
        const centerX=origin[0]+checkerCenterIx*cellSize;
        const centerZ=origin[1]+checkerCenterIz*cellSize;
        const height=.42;
        const hexRgb = hex => {
            const h=String(hex).replace('#','');
            const n=parseInt(h,16);
            return[(n>>16)&255,(n>>8)&255,n&255];
        };
        /* Floor enumeration and physical Y come from the authoritative spatial scene,
                           never from imported glTF layer metadata or whatever checker planes happened
                           to exist previously.  A single-story scene may be one member of the larger
                           unified scene.  Single-story mode uses only the active game;
                            Frobozz uses
                           every hosted game so switching the active agent/game cannot collapse the
                           shared Frobozz floor list.  This guarantees one checker for every authored semantic floor even when a
                           glTF room is missing/stale or its generated metadata uses a different scale. */
        const activeGame=String(activeGameKey()||'');
        const hostedGames=ifplayerFrobozzMode()?new Set(CIFWorldStore.storyEntries().map(([game])=>String(game))):null;
        const spatialRooms=Object.values((unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        }).filter(room=> {
            if (!room) {
                return false;
            }
            const game=String(room.game||''); if (ifplayerFrobozzMode()) {
                return !hostedGames.size || !game || hostedGames.has(game);
            }
            return !activeGame || !game || game===activeGame;
        });
        const authoritativeFloorSamples=new Map();
        for(const room of spatialRooms) {
            const world=spatialWorldXYZ(room);
            const worldY=Number(world&&world[1]);
            const semantic=Number(room.floorY);
            const layer=Number.isFinite(semantic)?semantic:worldY;
            if (!Number.isFinite(layer)||!Number.isFinite(worldY)) {
                continue;
            }
            if (!authoritativeFloorSamples.has(layer)) {
                authoritativeFloorSamples.set(layer,[]);
            }
            authoritativeFloorSamples.get(layer).push(worldY);
        }
        for(const [layer,meta] of mapAuthoredFloors.entries()) {
            const y=Number(meta&&meta.world_y);
            if (Number.isFinite(Number(layer))&&Number.isFinite(y)&&!authoritativeFloorSamples.has(Number(layer))) {
                authoritativeFloorSamples.set(Number(layer),[y]);
            }
        }
        const authoritativeLevels=[...authoritativeFloorSamples.keys()].sort((a,b)=>b-a);
        if(authoritativeLevels.length) {
            const same=authoritativeLevels.length===mapLayerLevels.length && authoritativeLevels.every((v,i)=>Number(mapLayerLevels[i])===v);
            mapLayerLevels=authoritativeLevels;
            if(!same) {
                rebuildMapSectionControls();
                renderMapCategories();
            }
        }
        if (!mapLayerLevels.length) {
            return;
        }
        const renderedFloorY=new Map();
        for(const layer of mapLayerLevels) {
            const ys=[...(authoritativeFloorSamples.get(Number(layer))||[])].sort((a,b)=>a-b);
            if (ys.length) {
                renderedFloorY.set(Number(layer),ys[Math.floor(ys.length/2)]);
            }
        }
        let builtFloors=0;
        for(const layer of mapLayerLevels) {
            const semanticY=Number(layer);
            const levelY=renderedFloorY.get(semanticY);
            if (!Number.isFinite(levelY)) {
                continue;
            }
            /* Per-floor X/Z sizing adds whole checker cells around the same center.
                                       Cell dimensions never change, so room boxes and checker cells stay on
                                       one regular lattice. */
            const floorExtent=CIFMapRuntime.floorGridCellCounts();
            const layerCols=Math.max(1,Math.round(floorExtent.x));
            const layerRows=Math.max(1,Math.round(floorExtent.z));
            const layerFloorW=layerCols*cellSize;
            const layerFloorD=layerRows*cellSize;
            /* Checker size is authored in whole cells, but its PHASE remains locked to
                                       the room lattice. Anchoring the first checker cell to an integer lattice
                                       coordinate prevents odd/even board sizes from shifting room centers onto
                                       checker lines when Grid X/Z cell counts change. */
            /* Cell-count edits grow around the SAME lattice center instead of
                                       extending only toward +X/+Z.  The geometric center must honor cell
                                       parity: an odd-sized checker is centered on a lattice cell center;
                                        an
                                       even-sized checker is centered between two lattice cell centers.  By
                                       deriving integer min/max indices first, room centers always remain at
                                       checker CELL CENTERS (never grid lines) while added rows/columns are
                                       distributed across the negative and positive sides. */
            /* Keep the checker in the SAME X/Z frame as the room lattice. The stable
                                       center is derived once from the authored room-grid footprint above.
                                       Cell-count edits grow equally toward -/+ X and -/+ Z around that center;
                                       they never translate the grid to world zero. */
            const desiredCenterIx=checkerCenterIx;
            const desiredCenterIz=checkerCenterIz;
            const layerMinIx=Math.floor(desiredCenterIx-layerCols*.5);
            const layerMaxIx=layerMinIx+layerCols-1;
            const layerMinIz=Math.floor(desiredCenterIz-layerRows*.5);
            const layerMaxIz=layerMinIz+layerRows-1;
            /* Geometry center comes from the ACTUAL integer cell-center extents.
                                       This may differ from the desired visual center by half a cell when the
                                       requested cell-count parity requires it.  That half-cell choice is what
                                       preserves the single room/checker/picking lattice phase. */
            const layerCenterX=origin[0]+((layerMinIx+layerMaxIx)*.5)*cellSize;
            const layerCenterZ=origin[1]+((layerMinIz+layerMaxIz)*.5)*cellSize;
            const hex=mapSectionColor(layer);
            const [rr,gg,bb]=hexRgb(hex);
            /* Use one texel density for both axes.  Independent width/height caps can
                                       make the source checker cells rectangular even though the world ground is
                                       square.  One pixels-per-cell value keeps the texture and world lattice in
                                       the same 1:1 square aspect. */
            /* One texture texel == one authored checker cell. NEAREST sampling scales
                                       that exact logical checker to the ground plane, so a 100x100 world grid
                                       stays a 100x100 checker without allocating a fragile 2000x2000 dynamic
                                       texture (notably problematic in Safari/WebKit). */
            const checkerPixelsPerCell=Math.max(4,Math.min(20,Math.floor(2000/Math.max(layerCols,layerRows))));
            const texW=layerCols*checkerPixelsPerCell;
            const texH=layerRows*checkerPixelsPerCell;
            const tex=new BABYLON.DynamicTexture(`section-grid-texture:${layer}`, {
                width:texW,height:texH
            },babylonScene,false,BABYLON.Texture.NEAREST_SAMPLINGMODE),ctx=tex.getContext(),tw=checkerPixelsPerCell,th=checkerPixelsPerCell;
            ctx.clearRect(0,0,texW,texH);
            for(let z=0; z<layerRows; z++)for(let x=0; x<layerCols; x++) {
                const alpha=((x+z)&1)?0.56:0.68;
                ctx.fillStyle=`rgba(${rr},${gg},${bb},${alpha})`;
                ctx.fillRect(x*tw,z*th,Math.ceil(tw)+1,Math.ceil(th)+1);
            }
            tex.hasAlpha=true;
            tex.update(false);
            const selectedTex=new BABYLON.DynamicTexture(`section-grid-selected-texture:${layer}`, {
                width:texW,height:texH
            },babylonScene,false,BABYLON.Texture.NEAREST_SAMPLINGMODE),selectedCtx=selectedTex.getContext();
            selectedCtx.clearRect(0,0,texW,texH);
            for(let z=0; z<layerRows; z++)for(let x=0; x<layerCols; x++) {
                const k=((x+z)&1)?0.70:1.00;
                const cr=Math.max(0,Math.min(255,Math.round(rr*k)));
                const cg=Math.max(0,Math.min(255,Math.round(gg*k)));
                const cb=Math.max(0,Math.min(255,Math.round(bb*k)));
                selectedCtx.fillStyle=`rgb(${cr},${cg},${cb})`;
                selectedCtx.fillRect(x*tw,z*th,Math.ceil(tw)+1,Math.ceil(th)+1);
            }
            selectedTex.hasAlpha=false;
            selectedTex.update(false);
            const mat=new BABYLON.StandardMaterial(`section-floor-material:${layer}`,babylonScene);
            mat.diffuseTexture=tex;
            mat.opacityTexture=tex;
            mat.useAlphaFromDiffuseTexture=true;
            mat.diffuseColor=BABYLON.Color3.White();
            mat.emissiveColor=BABYLON.Color3.FromHexString(hex).scale(.04);
            mat.specularColor=BABYLON.Color3.Black();
            mat.specularPower=1;
            mat.backFaceCulling=false;
            /* These are overlapping translucent navigation planes.  They must not write
                                       their alpha-blended fragments into the depth buffer: an upper floor spans
                                       the same X/Z footprint as every floor below it, so depth-writing the upper
                                       checker prevents intermediate checkerboards from ever reaching the color
                                       buffer at ordinary oblique camera angles.  Let Babylon sort/blend the
                                       transparent floors back-to-front while opaque room geometry still supplies
                                       normal depth occlusion. */
            mat.disableDepthWrite=true;
            mat.needDepthPrePass=false;
            mat.transparencyMode=BABYLON.Material.MATERIAL_ALPHABLEND;
            /* IMPORTANT: the checker itself is a ground plane, not the top face of a box.
                                       A box face may use face-UV packing which makes the visible checker phase/aspect
                                       depend on box UVs rather than the world lattice.  A ground maps [0,1]x[0,1]
                                       directly across floorW x floorD, so cols x rows texture cells are guaranteed to
                                       be cellSize x cellSize in world space.  Its extents are centered on the same
                                       lattice used by room roots, so room centers land at checker centers exactly. */
            const floor=BABYLON.MeshBuilder.CreateGround(`section-floor:${layer}`, {
                width:layerFloorW,height:layerFloorD,subdivisions:1,sideOrientation:BABYLON.Mesh.DOUBLESIDE
            },babylonScene);
            floor.position=new BABYLON.Vector3(layerCenterX,levelY-.05,layerCenterZ);
            floor.material=mat;
            floor.renderingGroupId=0;
            floor.isPickable=true;
            floor.metadata= {
                type:'section_floor',layer,rendered_floor_y:levelY,section_floor_texture:tex,section_floor_selected_texture:selectedTex,floor_width:layerFloorW,floor_depth:layerFloorD,grid_columns:layerCols,grid_rows:layerRows,grid_cell_width:cellSize,grid_cell_depth:cellSize,grid_cell_size:cellSize,grid_aspect:'square',grid_ratio:1.0,margin_cells:marginCells,lattice_anchor_x:origin[0],lattice_anchor_z:origin[1],lattice_min_x:layerMinIx,lattice_max_x:layerMaxIx,lattice_min_z:layerMinIz,lattice_max_z:layerMaxIz,lattice_residual:maxResidual,checker_phase_shift:0,visual_lift:0,unified_all_games:true
            };
            /* This floor is created at AUTHORITATIVE, unspaced world Y.  registerMapLayerNode()
                                       normally assumes a node already contains the current presentation spacing and
                                       subtracts that offset to recover its base Y.  That assumption is correct for
                                       nodes created/recreated while a spaced presentation is live, but wrong here:
                                       createSectionScenery() runs before applyMapLayerSpacingFrame() during reload.
                                       With scene-relative spacing (e.g. Dracula 48-unit authored floors normalized
                                       to its 9-unit lattice), subtracting the offset here made the later spacing pass
                                       add it straight back, leaving checker floors at raw authored Y while rooms were
                                       compacted.  Intermediate boards therefore appeared to be missing.
                                       Record the exact authoritative creation Y as the base so the checker receives
                                       the SAME mapLayerOffset() as every room on its semantic floor. */
            const floorRec=registerMapLayerNode(floor,floor.metadata);
            floorRec.baseY=Number(floor.position.y);
            floorRec.baseWorldY=Number(floor.getAbsolutePosition ? floor.getAbsolutePosition().y : floor.position.y);
            babylonLayerNodes.push(floorRec);
            builtFloors++;
        }
        /* Creation uses authoritative source-space Y.  Immediately snap the newly
                           created boards to the room nodes' current rendered presentation Y so every
                           floor exists at the same level the user is actually seeing. */
        /* Newly-created floor planes join the same absolute GLOBAL-Y transform as
                           rooms immediately.  There is no separate checkerboard Y reconciliation. */
        CIFMapRuntime.applyMapLayerSpacingFrame(mapLayerSpacingFactor);
        const topPlaneY=Math.max(...mapLayerLevels.map(Number).filter(Number.isFinite));
        if(Number.isFinite(topPlaneY)) {
            createUnifiedAxisWidget(centerX,topPlaneY,centerZ,cellSize);
        }
        console.info('[if-floor-lattice]', {
            builtFloors,levels:[...mapLayerLevels],renderedFloorY:Object.fromEntries(renderedFloorY),cellSize,origin,cols,rows,centerX,centerZ,maxResidual
        });
    }
    static createAgentSolidFloors(onlyLayer = null) {
        if (!babylonScene || !window.BABYLON) {
            return;
        }
        /* Agent/drone mode is a real enclosed volume, independent of the transparent
                           checkerboard navigation floors.  Each level gets an opaque slab plus four
                           opaque perimeter walls.  Blue inter-floor tubes punch circular openings
                           through every slab that they cross.  Wall color is a vertical gradient
                           derived from the exact checkerboard color for that level. */
        const enclosureTypes = new Set(['agent_floor', 'agent_wall', 'agent_ceiling']);
        const old = [];
        for (const rec of babylonLayerNodes) {
            if (enclosureTypes.has(String((rec.md || {
            }).type || ''))) old.push(rec.node);
        }
        for (const node of old) {
            try {
                node && node.dispose && node.dispose(false, true);
            } catch (_err) {
            }
        }
        babylonLayerNodes = babylonLayerNodes.filter(rec => !enclosureTypes.has(String((rec.md || {
        }).type || '')));
        if (mapAgentEnclosureRoot) {
            try {
                mapAgentEnclosureRoot.dispose && mapAgentEnclosureRoot.dispose(false);
            } catch (_err) {
            }
            mapAgentEnclosureRoot = null;
        }
        mapAgentEnclosureLayer = null;
        mapAgentEnclosureRoomId = '';
        const requestedLayer = onlyLayer === null ? null : Number(onlyLayer);
        /* v458: Build the ACTIVE enclosure directly from the FINAL WORLD-SPACE room
                           lattice for the followed semantic level.  Do not use section_floor as an
                           intermediate authority: that mesh has its own creation-time centering and
                           layer-spacing history and was the reason some levels (yellow/green) rebuilt
                           differently from others (red/purple).
                           The room meshes are the source of truth.  We read their absolute positions
                           *after* the current layer transform, solve a square whole-cell lattice, and
                           create floor/walls/ceiling from that one snapshot. */
        const targetLayers = requestedLayer === null ? [...mapLayerLevels] : [requestedLayer];
        const tubeSegments = [];
        for (const raw of babylonConnectionNodes) {
            const md = gltfExtras(raw);
            const fromLayer = Number(md.from_layer);
            const toLayer = Number(md.to_layer);
            if (!Number.isFinite(fromLayer) || !Number.isFinite(toLayer) || fromLayer === toLayer) {
                continue;
            }
            const aRoom = babylonRoomNodes.get(String(md.from || ''));
            const bRoom = babylonRoomNodes.get(String(md.to || ''));
            if (!aRoom || !bRoom) {
                continue;
            }
            const a = roomCenterAndTop(aRoom).center;
            const b = roomCenterAndTop(bRoom).center;
            const cell = Math.max(1, Number(gltfExtras(aRoom).grid_cell_size || gltfExtras(aRoom).grid_cell_width || gltfExtras(bRoom).grid_cell_size || gltfExtras(bRoom).grid_cell_width || 8));
            tubeSegments.push( {
                a, b, radius: Math.max(.9, cell * .14)
            });
        }
        const floorRecords = [];
        for (const layer of targetLayers) {
            const rooms = [...babylonRoomNodes.values()].filter(room => mapNodeLayer(gltfExtras(room)) === Number(layer));
            if (!rooms.length) {
                console.warn('[if-agent-enclosure] no rooms for layer', {
                    layer
                });
                continue;
            }
            const samples = [];
            for (const room of rooms) {
                try {
                    room.computeWorldMatrix && room.computeWorldMatrix(true);
                    const p = room.getAbsolutePosition();
                    if (!p || ![p.x, p.y, p.z].every(Number.isFinite)) {
                        continue;
                    }
                    const rmd = gltfExtras(room);
                    const cell = Math.max(1, Number(rmd.grid_cell_size || rmd.grid_cell_width || rmd.grid_cell_depth || 8));
                    samples.push( {
                        room, p: p.clone(), md: rmd, cell
                    });
                } catch (_err) {
                }
            }
            if (!samples.length) {
                continue;
            }
            const cells = samples.map(v => v.cell).sort((a, b) => a - b);
            const cellSize = Math.max(1, cells[Math.floor(cells.length / 2)] || 8);
            const anchor = samples[0].p;
            const coords = [];
            let maxResidual = 0;
            for (const sample of samples) {
                const ix = Math.round((sample.p.x - anchor.x) / cellSize);
                const iz = Math.round((sample.p.z - anchor.z) / cellSize);
                const ex = anchor.x + ix * cellSize;
                const ez = anchor.z + iz * cellSize;
                maxResidual = Math.max(maxResidual, Math.abs(sample.p.x - ex), Math.abs(sample.p.z - ez));
                coords.push( {
                    ix, iz
                });
            }
            let minIx = Math.min(...coords.map(c => c.ix));
            let maxIx = Math.max(...coords.map(c => c.ix));
            let minIz = Math.min(...coords.map(c => c.iz));
            let maxIz = Math.max(...coords.map(c => c.iz));
            const marginCells = 1;
            minIx -= marginCells;
            maxIx += marginCells;
            minIz -= marginCells;
            maxIz += marginCells;
            const nx = maxIx - minIx + 1;
            const nz = maxIz - minIz + 1;
            const sideCells = Math.max(3, nx, nz);
            let extra = sideCells - nx;
            minIx -= Math.floor(extra / 2);
            maxIx += Math.ceil(extra / 2);
            extra = sideCells - nz;
            minIz -= Math.floor(extra / 2);
            maxIz += Math.ceil(extra / 2);
            const centerX = anchor.x + ((minIx + maxIx) * .5) * cellSize;
            const centerZ = anchor.z + ((minIz + maxIz) * .5) * cellSize;
            const width = sideCells * cellSize;
            const depth = width;
            const walkValues = samples.map(v => platformTopWorld(v.room)).filter(Number.isFinite);
            const walkPlaneY = walkValues.length ? walkValues.reduce((a, b) => a + b, 0) / walkValues.length : anchor.y;
            const height = Math.max(.32, Math.min(.72, cellSize * .06));
            const plankBelowWalk = Math.max(.055, cellSize * .008);
            const surfaceGap = .035;
            const plankReferenceY = walkPlaneY - plankBelowWalk;
            const desiredFloorTop = plankReferenceY - surfaceGap;
            const desiredFloorCenterY = desiredFloorTop - height * .5;
            const md = {
                type: 'agent_floor_source', layer, floor_width: width, floor_depth: depth, grid_columns: sideCells, grid_rows: sideCells, grid_cell_width: cellSize, grid_cell_depth: cellSize, grid_cell_size: cellSize, margin_cells: marginCells, lattice_anchor_x: anchor.x, lattice_anchor_z: anchor.z, lattice_min_x: minIx, lattice_max_x: maxIx, lattice_min_z: minIz, lattice_max_z: maxIz, lattice_residual: maxResidual
            };
            const center = new BABYLON.Vector3(centerX, desiredFloorCenterY, centerZ);
            floorRecords.push( {
                rec: null, src: null, md, layer, center, width, depth, height, walkPlaneY, plankBelowWalk, plankReferenceY, surfaceGap, desiredFloorTop, desiredFloorCenterY
            });
            const boardMinX = centerX - width * .5;
            const boardMinZ = centerZ - depth * .5;
            let phaseResidual = 0;
            for (const sample of samples) {
                const fx = (sample.p.x - boardMinX) / cellSize - .5;
                const fz = (sample.p.z - boardMinZ) / cellSize - .5;
                phaseResidual = Math.max(phaseResidual, Math.abs(fx - Math.round(fx)), Math.abs(fz - Math.round(fz)));
            }
            console.info('[if-agent-enclosure] direct room lattice', {
                layer, rooms: samples.length, cellSize, centerX, centerZ, sideCells, maxResidual, phaseResidual, width, depth
            });
        }
        /**
                         * Local helper for hex rgb within the enclosing viewer operation.
                         */
        const hexRgb = (hex) => {
            let h = String(hex || '#64748b').replace('#', '');
            if (h.length === 3) {
                h = h.split('').map(c => c + c).join('');
            }
            const n = parseInt(h, 16) || 0x64748b;
            return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
        };
        /* The enclosed agent floor uses an OPAQUE checker texture on the slab's own
                           material.  There is no second checker mesh in agent mode, so this cannot
                           reintroduce the coplanar floor/checker Z fighting that the old presentation
                           had.  Use the same grid dimensions and level color as the navigation board. */
        /**
                         * Local helper for opaque floor checker texture within the enclosing viewer operation.
                         */
        const opaqueFloorCheckerTexture = (layer, md, hex) => {
            const cols = Math.max(1, Number(md.grid_columns || 1)), rows = Math.max(1, Number(md.grid_rows || cols)), [r, g, b] = hexRgb(hex), texW = Math.min(2048, Math.max(128, cols * 72)), texH = Math.min(2048, Math.max(128, rows * 72)), tex = new BABYLON.DynamicTexture(`agent-floor-checker:${layer}`, {
                width: texW, height: texH
            }, babylonScene, false), ctx = tex.getContext(), tw = texW / cols, th = texH / rows;
            ctx.clearRect(0, 0, texW, texH);
            for (let z = 0; z < rows; z++) for (let x = 0; x < cols; x++) {
                const k = ((x + z) & 1) ? 0.72 : 1.02;
                const rr = Math.max(0, Math.min(255, Math.round(r * k)));
                const gg = Math.max(0, Math.min(255, Math.round(g * k)));
                const bb = Math.max(0, Math.min(255, Math.round(b * k)));
                ctx.fillStyle = `rgb(${rr},${gg},${bb})`;
                ctx.fillRect(x * tw, z * th, Math.ceil(tw) + 1, Math.ceil(th) + 1);
            }
            tex.hasAlpha = false;
            tex.update(false);
            return tex;
        };
        /**
                         * Local helper for wall material within the enclosing viewer operation.
                         */
        const wallMaterial = (layer, hex) => {
            const [r, g, b] = hexRgb(hex), tex = new BABYLON.DynamicTexture(`agent-wall-gradient:${layer}`, {
                width: 64, height: 512
            }, babylonScene, false), ctx = tex.getContext(), grad = ctx.createLinearGradient(0, 0, 0, 512);
            /* Keep the wall visibly within its level-color family from ceiling to floor.  The old bottom stop was only 46% brightness and StandardMaterial lighting darkened it a second time, producing the apparent black lower half. */
            /* Keep the wall visibly within its level-color family from ceiling to floor.  The old bottom stop was only 46% brightness and StandardMaterial lighting darkened it a second time, producing the apparent black lower half. */
            grad.addColorStop(0, `rgb(${Math.min(255, Math.round(r * 1.20 + 14))},${Math.min(255, Math.round(g * 1.20 + 14))},${Math.min(255, Math.round(b * 1.20 + 14))})`);
            grad.addColorStop(.50, `rgb(${r},${g},${b})`);
            grad.addColorStop(1, `rgb(${Math.round(r * .72)},${Math.round(g * .72)},${Math.round(b * .72)})`);
            ctx.fillStyle = grad;
            ctx.fillRect(0, 0, 64, 512);
            tex.hasAlpha = false;
            tex.update(false);
            const mat = new BABYLON.StandardMaterial(`agent-wall-material:${layer}`, babylonScene);
            mat.diffuseTexture = tex;
            /* Use the same texture as a modest emissive contribution so interior wall readability does not depend on whether a two-sided face normal points toward the hemispheric light.  Diffuse lighting still supplies shape; emissive texture preserves the gradient/color instead of letting the lower half collapse to black. */
            /* Use the same texture as a modest emissive contribution so interior wall readability does not depend on whether a two-sided face normal points toward the hemispheric light.  Diffuse lighting still supplies shape; emissive texture preserves the gradient/color instead of letting the lower half collapse to black. */
            mat.emissiveTexture = tex;
            mat.emissiveColor = new BABYLON.Color3(.34, .34, .34);
            mat.specularColor = new BABYLON.Color3(.04, .04, .04);
            mat.backFaceCulling = false;
            mat.twoSidedLighting = true;
            mat.disableDepthWrite = false;
            mat.forceDepthWrite = true;
            mat.alpha = 1;
            mat.transparencyMode = BABYLON.Material.MATERIAL_OPAQUE;
            return mat;
        };
        for (const info of floorRecords) {
            const {
                layer, center, width, depth, height, surfaceGap, desiredFloorCenterY
            }
            = info;
            /* One transform owns the complete active enclosure.  Children are authored
                                       in world space once, parented while preserving that world transform, and
                                       thereafter move only through this root. */
            const enclosureRoot = new BABYLON.TransformNode(`agent-enclosure-root:${layer}`, babylonScene);
            enclosureRoot.position.copyFrom(center);
            enclosureRoot.metadata = {
                type: 'agent_enclosure_root', layer
            };
            mapAgentEnclosureRoot = enclosureRoot;
            /* Horizontal depth order in agent mode is explicit:
                                         opaque checker floor top < small air gap < navigation plank.
                                       The enclosure moves to the rendered navigation plane;
                                        canonical gameplay
                                       room/object/agent coordinates remain untouched. */
            const surfaceSeparation = surfaceGap;
            const floorCenter = center.clone();
            floorCenter.y = desiredFloorCenterY;
            const base = BABYLON.MeshBuilder.CreateBox(`agent-solid-floor-base:${layer}`, {
                width, height, depth
            }, babylonScene);
            base.position.copyFrom(floorCenter);
            base.computeWorldMatrix(true);
            let mesh = base;
            let usedCsg = false;
            if (BABYLON.CSG && tubeSegments.length) {
                try {
                    let csg = BABYLON.CSG.FromMesh(base);
                    for (const seg of tubeSegments) {
                        const dy = seg.b.y - seg.a.y;
                        if (Math.abs(dy) < 1e-5) {
                            continue;
                        }
                        /* Cut the opening COAXIALLY with the rendered blue inter-floor tube.
                                                                           The old code punched a vertical cylinder through the slab at the
                                                                           tube's slab-center intersection.  For a slanted tube that means
                                                                           the visible beam enters/exits the slab at different X/Z positions,
                                                                           so the hole could visibly miss after the enclosure was shifted.
                                                                           Intersect the actual tube centerline with both slab faces, extend
                                                                           the bore slightly beyond them, and orient the CSG cutter along that
                                                                           exact segment.  Radius comes from the same cell-derived value as
                                                                           the authored GLTF connector geometry, so beam and opening share one source
                                                                           of geometric truth. */
                        const floorBottom = floorCenter.y - height * .5;
                        const floorTop = floorCenter.y + height * .5;
                        let t0 = (floorBottom - seg.a.y) / dy;
                        let t1 = (floorTop - seg.a.y) / dy;
                        if (Math.max(t0, t1) < -.02 || Math.min(t0, t1) > 1.02) {
                            continue;
                        }
                        t0 = Math.max(-.04, Math.min(1.04, t0));
                        t1 = Math.max(-.04, Math.min(1.04, t1));
                        /**
                                                                         * Local helper for point at within the enclosing viewer operation.
                                                                         */
                        const pointAt = t => new BABYLON.Vector3(seg.a.x + (seg.b.x - seg.a.x) * t, seg.a.y + dy * t, seg.a.z + (seg.b.z - seg.a.z) * t);
                        const p0 = pointAt(t0);
                        const p1 = pointAt(t1);
                        const mid = p0.add(p1).scale(.5);
                        if (Math.abs(mid.x - center.x) > width * .5 || Math.abs(mid.z - center.z) > depth * .5) {
                            continue;
                        }
                        const axis = p1.subtract(p0);
                        const axisLen = axis.length();
                        if (axisLen < 1e-5) {
                            continue;
                        }
                        const dir = axis.scale(1 / axisLen);
                        const overshoot = Math.max(.20, seg.radius * .22);
                        const ca = p0.subtract(dir.scale(overshoot));
                        const cb = p1.add(dir.scale(overshoot));
                        const delta = cb.subtract(ca);
                        const cutLen = delta.length();
                        const cutter = BABYLON.MeshBuilder.CreateCylinder(`agent-floor-hole:${layer}`, {
                            height: cutLen, diameter: (seg.radius + .34) * 2, tessellation: 24
                        }, babylonScene);
                        cutter.position = ca.add(cb).scale(.5);
                        const cdir = delta.scale(1 / cutLen);
                        const up = BABYLON.Axis.Y;
                        const dot = Math.max(-1, Math.min(1, BABYLON.Vector3.Dot(up, cdir)));
                        const rotAxis = BABYLON.Vector3.Cross(up, cdir);
                        if (rotAxis.lengthSquared() < 1e-8) {
                            cutter.rotationQuaternion = dot >= 0 ? BABYLON.Quaternion.Identity() : BABYLON.Quaternion.RotationAxis(BABYLON.Axis.X, Math.PI);
                        } else {
                            rotAxis.normalize();
                            cutter.rotationQuaternion = BABYLON.Quaternion.RotationAxis(rotAxis, Math.acos(dot));
                        }
                        cutter.computeWorldMatrix(true);
                        csg = csg.subtract(BABYLON.CSG.FromMesh(cutter));
                        cutter.dispose(false, true);
                        usedCsg = true;
                    }
                    if (usedCsg) {
                        mesh = csg.toMesh(`agent-solid-floor:${layer}`, null, babylonScene, false);
                        mesh.bakeTransformIntoVertices(BABYLON.Matrix.Translation(-floorCenter.x, -floorCenter.y, -floorCenter.z));
                        mesh.position.copyFrom(floorCenter);
                        base.dispose(false, true);
                    } else {
                        base.name = `agent-solid-floor:${layer}`;
                    }
                } catch (err) {
                    console.warn('agent solid floor CSG fallback', layer, err);
                    mesh = base;
                    mesh.name = `agent-solid-floor:${layer}`;
                }
            } else base.name = `agent-solid-floor:${layer}`;
            const floorHex = mapSectionColor(layer);
            const mat = new BABYLON.StandardMaterial(`agent-solid-floor-material:${layer}`, babylonScene);
            mat.diffuseTexture = opaqueFloorCheckerTexture(layer, info.md, floorHex);
            mat.diffuseColor = BABYLON.Color3.White();
            mat.emissiveColor = BABYLON.Color3.FromHexString(floorHex).scale(.08);
            mat.specularColor = new BABYLON.Color3(.05, .05, .05);
            /* One authoritative opaque checkerboard floor surface: the checker lives in this material, not in a second coplanar mesh. */
            mat.backFaceCulling = false;
            mat.twoSidedLighting = true;
            mat.disableDepthWrite = false;
            mat.forceDepthWrite = true;
            mat.alpha = 1;
            mat.transparencyMode = BABYLON.Material.MATERIAL_OPAQUE;
            mesh.material = mat;
            mesh.renderingGroupId = 0;
            mesh.isPickable = false;
            mesh.metadata = {
                type: 'agent_floor', layer, floor_width: width, floor_depth: depth, floor_height: height, intended_center_x: center.x, intended_center_z: center.z, solid: true, tube_holes: true, depth_write: true, surface_separation: surfaceSeparation
            };
            mesh.setParent && mesh.setParent(enclosureRoot);
            babylonLayerNodes.push(registerMapLayerNode(mesh, mesh.metadata));
            mesh.setEnabled && mesh.setEnabled(mapViewMode === 'agent' && mapAgentSolidFloorVisible);
            /* Agent/drone mode is a rigid LOCAL enclosure.  Measure the actual world-space
                                       presentation already rendered on THIS layer and put the ceiling above it.
                                       Do not infer enclosure height from semantic floor spacing and do not use
                                       player_height as a proxy for the whole room presentation. */
            const currentFloorTop = floorCenter.y + height * .5;
            const cellSize = Math.max(1, Number(info.md.grid_cell_size || info.md.grid_cell_width || 8));
            let contentTop = currentFloorTop;
            for (const rec2 of babylonLayerNodes) {
                const md2 = rec2.md || {
                }, type2 = String(md2.type || '');
                if (mapNodeLayer(md2) !== layer || !rec2.node || !['room', 'object', 'room_label'].includes(type2)) {
                    continue;
                }
                try {
                    rec2.node.computeWorldMatrix && rec2.node.computeWorldMatrix(true);
                    const bv = rec2.node.getHierarchyBoundingVectors && rec2.node.getHierarchyBoundingVectors(true);
                    if (bv && Number.isFinite(Number(bv.max.y))) {
                        contentTop = Math.max(contentTop, Number(bv.max.y));
                    } else {
                        const ap = rec2.node.getAbsolutePosition && rec2.node.getAbsolutePosition();
                        if (ap && Number.isFinite(Number(ap.y))) {
                            contentTop = Math.max(contentTop, Number(ap.y));
                        }
                    }
                } catch (_err) {
                }
            }
            const topMargin = Math.max(1.2, cellSize * .18);
            const minimumHeight = Math.max(6.0, cellSize * 1.10);
            const wallTop = Math.max(contentTop + topMargin, currentFloorTop + minimumHeight);
            const wallHeight = wallTop - currentFloorTop;
            const wallThickness = Math.max(.24, Math.min(1.0, Math.min(width, depth) * .012));
            const wallY = currentFloorTop + wallHeight * .5;
            const wallMat = wallMaterial(layer, floorHex);
            const defs = [ ['north', width, wallThickness, floorCenter.x, floorCenter.z - depth * .5 + wallThickness * .5], ['south', width, wallThickness, floorCenter.x, floorCenter.z + depth * .5 - wallThickness * .5], ['west', wallThickness, Math.max(.1, depth - wallThickness * 2), floorCenter.x - width * .5 + wallThickness * .5, floorCenter.z], ['east', wallThickness, Math.max(.1, depth - wallThickness * 2), floorCenter.x + width * .5 - wallThickness * .5, floorCenter.z], ];
            for (const [side, w, d, x, z] of defs) {
                const wall = BABYLON.MeshBuilder.CreateBox(`agent-wall:${layer}:${side}`, {
                    width: w, height: wallHeight, depth: d
                }, babylonScene);
                wall.position = new BABYLON.Vector3(x, wallY, z);
                wall.material = wallMat;
                wall.renderingGroupId = 0;
                wall.isPickable = false;
                wall.metadata = {
                    type: 'agent_wall', layer, side, solid: true, gradient: true, depth_write: true, wall_height_base: wallHeight, wall_thickness: wallThickness, wall_base_width: w, wall_base_depth: d
                };
                wall.setParent && wall.setParent(enclosureRoot);
                babylonLayerNodes.push(registerMapLayerNode(wall, wall.metadata));
                wall.setEnabled && wall.setEnabled(mapViewMode === 'agent' && mapAgentSolidFloorVisible);
            }
            /* Explicit LOCAL ceiling: strict current-level isolation hides neighboring floors, and first-person headroom must not inherit the large exploded-map floor_distance.  Its underside sits exactly on this compact wall top. */
            const ceilingThickness = Math.max(.24, Math.min(.60, height)), ceilingY = currentFloorTop + wallHeight + ceilingThickness * .5, ceiling = BABYLON.MeshBuilder.CreateBox(`agent-ceiling:${layer}`, {
                width, height: ceilingThickness, depth
            }, babylonScene), ceilingMat = new BABYLON.StandardMaterial(`agent-ceiling-material:${layer}`, babylonScene);
            ceiling.position = new BABYLON.Vector3(floorCenter.x, ceilingY, floorCenter.z);
            ceilingMat.diffuseColor = BABYLON.Color3.FromHexString(floorHex);
            ceilingMat.emissiveColor = BABYLON.Color3.FromHexString(floorHex).scale(.08);
            ceilingMat.specularColor = new BABYLON.Color3(.05, .05, .05);
            ceilingMat.backFaceCulling = false;
            ceilingMat.twoSidedLighting = true;
            ceilingMat.disableDepthWrite = false;
            ceilingMat.forceDepthWrite = true;
            ceilingMat.alpha = 1;
            ceilingMat.transparencyMode = BABYLON.Material.MATERIAL_OPAQUE;
            ceiling.material = ceilingMat;
            ceiling.renderingGroupId = 0;
            ceiling.isPickable = false;
            ceiling.metadata = {
                type: 'agent_ceiling', layer, solid: true, depth_write: true, wall_height_base: wallHeight, ceiling_thickness: ceilingThickness, ceiling_base_width: width, ceiling_base_depth: depth
            };
            ceiling.setParent && ceiling.setParent(enclosureRoot);
            babylonLayerNodes.push(registerMapLayerNode(ceiling, ceiling.metadata));
            ceiling.setEnabled && ceiling.setEnabled(mapViewMode === 'agent' && mapAgentSolidFloorVisible);
            lockAgentEnclosureToFloor(layer);
        }
    }
    static createRoomLabels() {
        if (!babylonScene || !window.BABYLON) {
            return;
        }
        /**
                         * Local helper for rgba within the enclosing viewer operation.
                         */
        const rgba = (hex, a) => {
            let h = String(hex || '#94a3b8').trim().replace(/^#/, '');
            if (h.length === 3) {
                h = h.split('').map(c => c + c).join('');
            }
            const n = /^[0-9a-fA-F]{6}$/.test(h) ? parseInt(h, 16) : 0x94a3b8;
            return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
        };
        const shade = (hex, factor = .24) => {
            let h = String(hex || '#94a3b8').trim().replace(/^#/, '');
            if (h.length === 3) {
                h = h.split('').map(c => c + c).join('');
            }
            const n = /^[0-9a-fA-F]{6}$/.test(h) ? parseInt(h, 16) : 0x94a3b8;
            return `rgb(${Math.round(((n >> 16) & 255) * factor)},${Math.round(((n >> 8) & 255) * factor)},${Math.round((n & 255) * factor)})`;
        };
        for (const [rid, room] of babylonRoomNodes.entries()) {
            const md = gltfExtras(room);
            const label = String(md.label || rid || '').trim();
            if (!label) {
                continue;
            }
            room.computeWorldMatrix && room.computeWorldMatrix(true);
            /* Frobozz labels belong to the saved WorldData coordinate, not to the
                                       imported GLTF room root.  The GLTF root can have its own authored offset;
                                       worlddata_xyz is the exact semantic position edited/saved by the Room panel. */
            const worldDataXYZ=Array.isArray(md.worlddata_xyz)&&md.worlddata_xyz.length>=3?md.worlddata_xyz:null;
            const renderedRoot=room.getAbsolutePosition();
            const p=worldDataXYZ?new BABYLON.Vector3(Number(worldDataXYZ[0])||0,Number(worldDataXYZ[1])||0,Number(worldDataXYZ[2])||0):renderedRoot;
            const cellSize = Math.max(1, Number(md.grid_cell_size || md.grid_cell_width || 8));
            const playerHeight = Math.max(1, Number(md.player_height || 3));
            const walkY = Number(p.y) + Number(md.platform_top_y || 0);
            const panelWidth = Math.max(3.2, cellSize * .94);
            const panelHeight = panelWidth / 4.5;
            const nodeColor = String(md.map_color || '#94a3b8');
            const labelNorthOffset = cellSize * .39;
            const labelClearance = Math.max(.18, Math.min(cellSize * .08, playerHeight * .22));
            const plane = BABYLON.MeshBuilder.CreatePlane(`room-label:${rid}`, {
                width: panelWidth, height: panelHeight, sideOrientation: BABYLON.Mesh.DOUBLESIDE
            }, babylonScene);
            plane.position = new BABYLON.Vector3(p.x, walkY + labelClearance + panelHeight * .5, p.z - labelNorthOffset);
            plane.billboardMode = BABYLON.Mesh.BILLBOARDMODE_ALL;
            plane.renderingGroupId = 2;
            plane.isPickable = true;
            plane.metadata = {
                type: 'room_label', room_id: rid, layer: md.layer, label, map_color: nodeColor, cell_size: cellSize, max_cell_fraction: .94, label_anchor: 'north_cell_edge', label_clearance: labelClearance, panel_height: panelHeight, platform_top_y: Number(md.platform_top_y || 0)
            };
            const tex = new BABYLON.DynamicTexture(`room-label-texture:${rid}`, {
                width: 1024, height: 256
            }, babylonScene, false);
            tex.hasAlpha = true;
            const ctx = tex.getContext();
            const selected = window.currentSpatialSelectionIds && window.currentSpatialSelectionIds.has(String(rid));
            ctx.clearRect(0, 0, 1024, 256);
            ctx.fillStyle = selected ? rgba(nodeColor, .58) : shade(nodeColor);
            ctx.fillRect(10, 10, 1004, 236);
            ctx.strokeStyle = selected ? nodeColor : rgba(nodeColor, .95);
            ctx.lineWidth = selected ? 12 : 7;
            ctx.strokeRect(10, 10, 1004, 236);
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            let fontPx = selected ? 116 : 106;
            for (; fontPx >= 34; fontPx -= 2) {
                ctx.font = `600 ${fontPx}px Arial, sans-serif`;
                if (ctx.measureText(label).width <= 820) {
                    break;
                }
            }
            ctx.font = `600 ${fontPx}px Arial, sans-serif`;
            let shown = label;
            if (ctx.measureText(shown).width > 820) {
                while (shown.length > 3 && ctx.measureText(shown + '\u2026').width > 820) shown = shown.slice(0, -1);
                shown += '\u2026';
            }
            ctx.lineJoin = 'round';
            ctx.strokeStyle = selected ? '#000000' : 'rgba(0,0,0,0.88)';
            ctx.lineWidth = selected ? 0 : 8;
            if (!selected && darkUi) {
                ctx.strokeText(shown, 512, 132);
            }
            ctx.fillStyle = selected ? '#000000' : '#ffffff';
            ctx.fillText(shown, 512, 132);
            tex.update();
            const mat = new BABYLON.StandardMaterial(`room-label-material:${rid}`, babylonScene);
            mat.diffuseTexture = tex;
            mat.opacityTexture = tex;
            mat.emissiveColor = new BABYLON.Color3(1, 1, 1);
            mat.disableLighting = true;
            mat.backFaceCulling = false;
            plane.material = mat;
            babylonLayerNodes.push(registerMapLayerNode(plane, plane.metadata));
        }
    }
    /** Repaint existing room-label textures when persistent Map selection changes. */
    static syncRoomLabelsToRenderedRooms() {
        if (!babylonScene || !window.BABYLON) {
            return;
        }
        for (const rec of babylonLayerNodes) {
            const md = rec && rec.md || {
            }, labelNode = rec && rec.node;
            if (String(md.type || '') !== 'room_label' || !labelNode || !labelNode.position) {
                continue;
            }
            const rid = String(md.room_id || '');
            let room = babylonRoomNodes.get(rid) || null;
            if (!room) {
                for (const candidate of babylonRoomNodes.values()) {
                    const rmd = gltfExtras(candidate);
                    if (String(rmd.room_id || rmd.canonical_room_id || '') === rid) {
                        room = candidate;
                        break;
                    }
                }
            }
            if (!room) {
                continue;
            }
            room.computeWorldMatrix && room.computeWorldMatrix(true);
            const rmd = gltfExtras(room);
            const worldDataXYZ=Array.isArray(rmd.worlddata_xyz)&&rmd.worlddata_xyz.length>=3?rmd.worlddata_xyz:null;
            const renderedRoot=room.getAbsolutePosition();
            const p=worldDataXYZ?new BABYLON.Vector3(Number(worldDataXYZ[0])||0,Number(worldDataXYZ[1])||0,Number(worldDataXYZ[2])||0):renderedRoot;
            const cell = Math.max(1, Number(md.cell_size || rmd.grid_cell_size || rmd.grid_cell_width || 8));
            const panelHeight = Math.max(.01, Number(md.panel_height || cell * .14));
            const clearance = Math.max(.12, Number(md.label_clearance || Math.min(cell * .08, 1.0)));
            const northOffset = cell * .39;
            const walkY = Number(p.y) + Number(rmd.platform_top_y || md.platform_top_y || 0);
            labelNode.position.copyFromFloats(Number(p.x), walkY + clearance + panelHeight * .5, Number(p.z) - northOffset);
        }
    }
    static connectionKey(a, b) {
        return `${String(a || '')}|${String(b || '')}`;
    }
    static roomCenterAndTop(room) {
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        const md=gltfExtras(room);
        const renderedRoot=room.getAbsolutePosition();
        const worldDataXYZ=Array.isArray(md.worlddata_xyz)&&md.worlddata_xyz.length>=3?md.worlddata_xyz:null;
        const p=worldDataXYZ?new BABYLON.Vector3(Number(worldDataXYZ[0])||0,Number(worldDataXYZ[1])||0,Number(worldDataXYZ[2])||0):renderedRoot;
        return {
            center: new BABYLON.Vector3(p.x, worldDataXYZ ? p.y + Number(md.platform_top_y || 0) : platformTopWorld(room), p.z), md
        };
    }
    static roomFootprintSupport(room, ux, uz) {
        /* Return the horizontal distance from the room center to its actual world-space
                           platform boundary in the requested direction.  Using the projected AABB
                           support keeps adjacent walkway quads out of room floors for rectangles,
                           Portal platforms, and diagonal connections without changing room positions. */
        try {
            room.computeWorldMatrix && room.computeWorldMatrix(true);
            const bounds = room.getHierarchyBoundingVectors(true);
            if (bounds && Number.isFinite(bounds.min.x) && Number.isFinite(bounds.max.x) && Number.isFinite(bounds.min.z) && Number.isFinite(bounds.max.z)) {
                const hx = Math.max(.01, (bounds.max.x - bounds.min.x) * .5);
                const hz = Math.max(.01, (bounds.max.z - bounds.min.z) * .5);
                return Math.abs(ux) * hx + Math.abs(uz) * hz;
            }
        } catch (_err) {
        }
        return 1.0;
    }
    static unifiedGameColor(game) {
        const palette=['#78d64b','#5aa9ff','#ffb347','#d783ff','#f472b6','#22d3ee','#facc15','#a3e635'];
        const key=String(game||'').toLowerCase();
        const order=CIFRuntime.gameOrder();
        const index=Math.max(0,order.findIndex(item=>String(item).toLowerCase()===key));
        return palette[index%palette.length]||'#9aa7b8';
    }
    /** Apply a temporary tint to existing connectors touching the persistent Map selection. */
    static sampleConnectionPath(path, t) {
        if (!path || path.length < 2) {
            return null;
        }
        const scaled = Math.max(0, Math.min(1, t)) * (path.length - 1);
        const i = Math.min(path.length - 2, Math.floor(scaled));
        const f = scaled - i;
        return BABYLON.Vector3.Lerp(path[i], path[i + 1], f);
    }
    static agathaIndicatorPose(room) {
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        let min = null;
        let max = null;
        try {
            const b = room.getHierarchyBoundingVectors(true);
            if (b && Number.isFinite(b.min.x) && Number.isFinite(b.max.x)) {
                min = b.min;
                max = b.max;
            }
        } catch (_err) {
        }
        if (!min || !max) {
            const p = room.getAbsolutePosition();
            min = p.subtract(new BABYLON.Vector3(1, 0.1, 1));
            max = p.add(new BABYLON.Vector3(1, 0.1, 1));
        }
        const md = gltfExtras(room);
        const center = min.add(max).scale(.5);
        const cellSize = Math.max(1, Number(md.grid_cell_size || md.grid_cell_width || md.grid_cell_depth || 8));
        const radius = cellSize * .5;
        return {
            center, radius
        };
    }
    static settleAgathaOnRoom(room) {
        if (!room || !babylonPlayer) {
            return;
        }
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        const p = room.getAbsolutePosition();
        const top = platformTopWorld(room);
        babylonPlayer.scaling.setAll(1);
        babylonPlayer.setAbsolutePosition(new BABYLON.Vector3(p.x, top + .525, p.z));
        updateAgathaRoomIndicator(room);
    }
    static animateAgathaBetweenRooms(fromRoom, toRoom, fromId, toId, onDone, {
        duration = 500
    }
    = {
    }) {
        if (!fromRoom || !toRoom || !babylonPlayer) {
            settleAgathaOnRoom(toRoom);
            if (onDone) {
                onDone();
            }
            return;
        }
        ensureAgathaRoomIndicator();
        const token = ++agathaAnimationToken;
        const path = babylonConnectionPaths.get(connectionKey(fromId, toId));
        const startPlayer = babylonPlayer.getAbsolutePosition().clone();
        const targetPos = new BABYLON.Vector3(toRoom.getAbsolutePosition().x, platformTopWorld(toRoom) + .525, toRoom.getAbsolutePosition().z);
        const delta = targetPos.subtract(startPlayer);
        agathaTravelHeading = delta.lengthSquared() > .0001 ? delta.normalize() : agathaTravelHeading;
        const started = performance.now();
        /**
                         * Local helper for frame within the enclosing viewer operation.
                         */
        const frame = (now) => {
            if (token !== agathaAnimationToken) {
                return;
            }
            const raw = Math.min(1, (now - started) / duration);
            const t = raw < .5 ? 2 * raw * raw : 1 - Math.pow(-2 * raw + 2, 2) / 2;
            let travel = sampleConnectionPath(path, t);
            if (!travel) {
                travel = BABYLON.Vector3.Lerp(startPlayer, targetPos, t);
            } else travel = new BABYLON.Vector3(travel.x, travel.y + .525, travel.z);
            babylonPlayer.setAbsolutePosition(travel);
            babylonAgathaLabel.setAbsolutePosition(new BABYLON.Vector3(travel.x, travel.y + 1.255, travel.z));
            if (raw < 1) {
                requestAnimationFrame(frame);
            } else {
                settleAgathaOnRoom(toRoom);
                applyMapVisibility();
                if (onDone) {
                    onDone();
                }
            }
        };
        requestAnimationFrame(frame);
    }
    static disposeMapEnvironment() {
        /* Build and Play share CIPlayerTime.  The former holodeck enclosure,
                           projector, and sweep-ray presentation no longer owns the Build background. */
        const worldTime=window.CIPlayerTime?.current;
        if(worldTime?.scene===babylonScene) {
            try {
                worldTime.Dispose?.();
            } catch (_err) {
            }
        }
        if (babylonEnvironmentRoot) {
            try {
                babylonEnvironmentRoot.dispose(false, true);
            } catch (_err) {
            }
            babylonEnvironmentRoot = null;
        }
        babylonEnvironmentMeshes = [];
        babylonHoloBeams = [];
        babylonHoloProjectorOrigin = null;
    }
    /**
             * mapEnvironmentReady()
             *
             * A non-null root is not sufficient evidence that the environment finished
             * constructing.  If creation is interrupted after the root TransformNode is
             * allocated but before the six textured faces are built, the old Map-entry
             * guard would permanently accept that empty shell and Babylon would never
             * instantiate/request the six face textures.
             */
    static mapEnvironmentReady() {
        return !!(babylonScene && window.CIPlayerTime?.current?.scene===babylonScene);
    }
    static mapEnvironmentBounds() {
        if (!babylonScene || !window.BABYLON) {
            return null;
        }
        let min = null;
        let max = null;
        /**
                         * Local helper for consider within the enclosing viewer operation.
                         */
        const consider = node => {
            if (!node) {
                return;
            }
            let bounded = false;
            if (node.getHierarchyBoundingVectors) {
                try {
                    const b = node.getHierarchyBoundingVectors(true);
                    if (b?.min && b?.max && [b.min.x,b.min.y,b.min.z,b.max.x,b.max.y,b.max.z].every(Number.isFinite)) {
                        if (!min) {
                            min = b.min.clone();
                            max = b.max.clone();
                        } else {
                            min = BABYLON.Vector3.Minimize(min, b.min);
                            max = BABYLON.Vector3.Maximize(max, b.max);
                        }
                        bounded = true;
                    }
                } catch (_err) {
                }
            }
            // Procedural/checker/TransformNode-backed room records do not always
            // expose hierarchy bounds. Their live world position is still enough
            // to establish a valid enclosure extent; do not silently skip the
            // entire environment (and therefore never request its six textures).
            if (!bounded) {
                try {
                    node.computeWorldMatrix?.(true);
                    const p = node.getAbsolutePosition?.() || node.absolutePosition || node.position;
                    if (p && [p.x,p.y,p.z].every(Number.isFinite)) {
                        const q = new BABYLON.Vector3(Number(p.x),Number(p.y),Number(p.z));
                        if (!min) {
                            min=q.clone();
                            max=q.clone();
                        } else {
                            min=BABYLON.Vector3.Minimize(min,q);
                            max=BABYLON.Vector3.Maximize(max,q);
                        }
                    }
                } catch (_err) {
                }
            }
        };
        for (const rec of babylonLayerNodes) {
            const md = rec && rec.md || {
            };
            if (md.type === 'section_floor' || md.type === 'room') {
                consider(rec.node);
            }
        }
        if (!min || !max) {
            for (const room of babylonRoomNodes.values()) consider(room);
        }
        /* Do not let presentation scenery disappear because one particular map-node
                           collection failed to expose hierarchy bounds.  The live Babylon scene is
                           already populated before the environment is constructed, so use ordinary
                           non-environment scene geometry as a second authoritative presentation
                           fallback. */
        if (!min || !max) {
            for (const mesh of (babylonScene.meshes || [])) {
                const md = mesh && mesh.metadata || {
                };
                if (String(md.type || '') === 'viewer_environment') {
                    continue;
                }
                consider(mesh);
            }
        }
        const cellSamples = babylonLayerNodes.filter(r => String((r.md || {
        }).type || '') === 'section_floor').map(r => Number((r.md || {
        }).grid_cell_size || 0)).filter(v => Number.isFinite(v) && v > 0), cell = cellSamples.length ? cellSamples.sort((a, b) => a - b)[Math.floor(cellSamples.length / 2)] : 4;
        /* Last-resort presentation fallback: a valid Map scene must never collapse to
                           a black clearColor merely because bounds metadata is incomplete.  Center a
                           conservative enclosure on the current camera target.  This does not alter
                           room/world state;
                            it only guarantees that the six background faces and their
                           textures are instantiated. */
        if (!min || !max) {
            const center = (babylonCamera && babylonCamera.target && babylonCamera.target.clone) ? babylonCamera.target.clone() : BABYLON.Vector3.Zero();
            const radius = Math.max(40, Number(babylonCamera && babylonCamera.radius) || 40, cell * 12);
            const extent = new BABYLON.Vector3(radius, radius, radius);
            min = center.subtract(extent);
            max = center.add(extent);
            console.warn('[if-environment] using camera-centered fallback bounds', {
                center: [center.x, center.y, center.z], radius
            });
        }
        /* v501: preserve the v499 room FLOOR as an invariant.  The Chess stack,
                           projector, beam origin, and all projection targets stay in their existing
                           world coordinates.  First reconstruct the v499 fitted enclosure exactly;
                           then enlarge the room only in X/Z and upward in +Y.  Never enlarge -Y. */
        const baseMapPad = Math.max(4, cell * 2.25);
        const cameraPad = Math.max(3, cell * 1.15);
        const mapCenter = min.add(max).scale(.5);
        let baseMin = min.subtract(new BABYLON.Vector3(baseMapPad, baseMapPad, baseMapPad));
        let baseMax = max.add(new BABYLON.Vector3(baseMapPad, baseMapPad, baseMapPad));
        if (babylonCamera) {
            try {
                babylonCamera.computeWorldMatrix && babylonCamera.computeWorldMatrix(true);
            } catch (_err) {
            }
            const cp = (babylonCamera.globalPosition && babylonCamera.globalPosition.clone) ? babylonCamera.globalPosition.clone() : (babylonCamera.position && babylonCamera.position.clone ? babylonCamera.position.clone() : null);
            if (cp && Number.isFinite(cp.x) && Number.isFinite(cp.y) && Number.isFinite(cp.z)) {
                const pad = new BABYLON.Vector3(cameraPad, cameraPad, cameraPad);
                baseMin = BABYLON.Vector3.Minimize(baseMin, cp.subtract(pad));
                baseMax = BABYLON.Vector3.Maximize(baseMax, cp.add(pad));
            }
        }
        const baseCenter = baseMin.add(baseMax).scale(.5);
        const baseSize = baseMax.subtract(baseMin);
        const minSpan = Math.max(18, cell * 5);
        if (baseSize.x < minSpan) {
            baseMin.x = baseCenter.x - minSpan * .5;
            baseMax.x = baseCenter.x + minSpan * .5;
        }
        if (baseSize.y < minSpan) {
            baseMin.y = baseCenter.y - minSpan * .5;
            baseMax.y = baseCenter.y + minSpan * .5;
        }
        if (baseSize.z < minSpan) {
            baseMin.z = baseCenter.z - minSpan * .5;
            baseMax.z = baseCenter.z + minSpan * .5;
        }
        const orbitCenter = (babylonCamera && babylonCamera.target && babylonCamera.target.clone) ? babylonCamera.target.clone() : mapCenter;
        const structureW=Math.max(cell,max.x-min.x);
        const structureH=Math.max(cell,max.y-min.y);
        const structureD=Math.max(cell,max.z-min.z);
        const structureSpan=Math.max(structureW,structureH,structureD,cell*2);
        const currentRadius=Math.max(1,Number(babylonCamera&&babylonCamera.radius)||structureSpan);
        const orbitHalfSpan=Math.max(structureSpan*1.35,currentRadius*1.35)+Math.max(cell*2,structureSpan*.15);
        const roomMin = baseMin.clone();
        const roomMax = baseMax.clone();
        roomMin.x = Math.min(roomMin.x, orbitCenter.x - orbitHalfSpan);
        roomMax.x = Math.max(roomMax.x, orbitCenter.x + orbitHalfSpan);
        roomMin.z = Math.min(roomMin.z, orbitCenter.z - orbitHalfSpan);
        roomMax.z = Math.max(roomMax.z, orbitCenter.z + orbitHalfSpan);
        /* v503 viewer-enclosure contract: the textured environment is a backdrop, not
                           a camera cage.  Size its side walls from the COMPLETE authored structure,
                           with generous fixed breathing room, rather than relying on the transient
                           ArcRotate radius at the instant the environment happens to be created.
                           The camera may subsequently pan/zoom/orbit by a very large amount;
                            a compact
                           radius-derived enclosure made those normal camera moves run into/out through
                           the walls.  Keep the map itself untouched and push only the environment out. */
        /* The holodeck is background scenery, not a room-sized cage.  Derive its
                           dimensions from the actual scene and the camera's permitted orbit radius,
                           then add a large scene-relative safety factor.  This keeps small stories and
                           very large universes equally far from the backdrop without a baked-in world
                           size. */
        const orbitLimit = Math.max(currentRadius, Number(babylonCamera && babylonCamera.upperRadiusLimit) || 0);
        const environmentReach = Math.max(structureSpan * 6, orbitLimit * 2.5, cell * 24);
        const environmentSideMargin = environmentReach;
        roomMin.x = Math.min(roomMin.x, mapCenter.x - environmentReach, min.x - environmentSideMargin);
        roomMax.x = Math.max(roomMax.x, mapCenter.x + environmentReach, max.x + environmentSideMargin);
        roomMin.z = Math.min(roomMin.z, mapCenter.z - environmentReach, min.z - environmentSideMargin);
        roomMax.z = Math.max(roomMax.z, mapCenter.z + environmentReach, max.z + environmentSideMargin);
        /* Keep the projection in its authored world coordinates while giving the camera
                           equally generous vertical headroom.  The environment floor is deliberately
                           far below the projection;
                            the hologram projector is anchored separately to
                           the projection stack below. */
        const projectionBottom = min.y;
        const projectionTop = max.y;
        roomMax.y = Math.max(baseMax.y, projectionTop + environmentReach, orbitCenter.y + environmentReach);
        roomMin.y = Math.min(baseMin.y, projectionBottom - environmentReach, orbitCenter.y - environmentReach);
        const desiredBottomFraction = (projectionBottom - roomMin.y) / Math.max(.001, roomMax.y - roomMin.y);
        return {
            minX: roomMin.x, maxX: roomMax.x, minY: roomMin.y, maxY: roomMax.y, minZ: roomMin.z, maxZ: roomMax.z, cell, projectionBottom, projectionTop, bottomFraction: desiredBottomFraction
        };
    }
    static mapEnvironmentMaterial(face, {
        emissive = .07, specular = .18
    }
    = {
    }) {
        const mat = new BABYLON.StandardMaterial(`if-environment-material:${face}`, babylonScene);
        const textureUrl = presentationAssetUrl(`media/environment/if_environment_${face}.png?t=${pageMajorRevision}`);
        /* Keep the untextured fallback DARK.  A full-white emissiveColor makes a wall
                           render as a giant white card whenever the texture is still uploading or is not
                           sampled by the material, which is exactly what the live Safari capture showed.
                           Bind the same PNG through diffuse + emissive paths and make the surface two-sided
                           so texture visibility no longer depends on winding/culling while we are inside
                           the enclosure. */
        mat.diffuseColor = new BABYLON.Color3(.16, .18, .20);
        mat.emissiveColor = new BABYLON.Color3(.10, .11, .12);
        mat.specularColor = BABYLON.Color3.Black();
        mat.ambientColor = new BABYLON.Color3(.08, .09, .10);
        mat.disableLighting = false;
        mat.backFaceCulling = false;
        mat.twoSidedLighting = true;
        mat.disableDepthWrite = false;
        let tex = null;
        tex = new BABYLON.Texture(textureUrl, babylonScene, true, false, BABYLON.Texture.TRILINEAR_SAMPLINGMODE, () => {
            /* Once the PNG is genuinely ready, let the texture dominate while retaining
                                       a modest neutral emission so dark panels stay readable in every camera view. */
            mat.diffuseColor = BABYLON.Color3.White(); mat.emissiveColor = new BABYLON.Color3(.55, .55, .55); console.info('[if-environment] texture loaded', {
                face, url: textureUrl, width: tex && tex.getSize ? tex.getSize().width : 0, height: tex && tex.getSize ? tex.getSize().height : 0, twoSided: true
            });
        }, (message, exception) => console.error('[if-environment] texture failed', {
            face, url: textureUrl, message, exception
        }));
        tex.wrapU = BABYLON.Texture.CLAMP_ADDRESSMODE;
        tex.wrapV = BABYLON.Texture.CLAMP_ADDRESSMODE;
        mat.diffuseTexture = tex;
        mat.emissiveTexture = tex;
        return mat;
    }
    static hexToColor3(hex, fallback = '#2aa8ff') {
        let h = String(hex || fallback).replace('#', '');
        if (h.length === 3) {
            h = h.split('').map(c => c + c).join('');
        }
        const n = /^[0-9a-fA-F]{6}$/.test(h) ? parseInt(h, 16) : parseInt(fallback.replace('#', ''), 16);
        return new BABYLON.Color3(((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255);
    }
    static createHoloBeam(name, color, {
        radius = .07, player = false, phase = 0
    }
    = {
    }) {
        const c = hexToColor3(color);
        const mat = new BABYLON.StandardMaterial(`holo-sweep-mat:${name}`, babylonScene);
        mat.disableLighting = true;
        mat.backFaceCulling = false;
        mat.diffuseColor = c;
        mat.emissiveColor = c.scale(1.35);
        mat.specularColor = BABYLON.Color3.White();
        mat.specularPower = 96;
        mat.alpha = player ? .92 : .78;
        mat.alphaMode = BABYLON.Engine.ALPHA_ADD;
        mat.disableDepthWrite = true;
        const path = [BABYLON.Vector3.Zero(), BABYLON.Vector3.Up()];
        const beam = BABYLON.MeshBuilder.CreateTube(`holo-sweep:${name}`, {
            path, radius: Math.max(.055, radius), tessellation: 8, cap: BABYLON.Mesh.CAP_ALL, updatable: true
        }, babylonScene);
        beam.parent = babylonEnvironmentRoot;
        beam.material = mat;
        beam.isPickable = false;
        beam.renderingGroupId = 1;
        beam.alwaysSelectAsActiveMesh = true;
        babylonEnvironmentMeshes.push(beam);
        const sweepMat = new BABYLON.StandardMaterial(`holo-sweep-head-mat:${name}`, babylonScene);
        sweepMat.disableLighting = true;
        sweepMat.backFaceCulling = false;
        sweepMat.diffuseColor = c;
        sweepMat.emissiveColor = c.scale(2.2);
        sweepMat.specularColor = BABYLON.Color3.White();
        sweepMat.specularPower = 128;
        sweepMat.alpha = .98;
        sweepMat.alphaMode = BABYLON.Engine.ALPHA_ADD;
        sweepMat.disableDepthWrite = true;
        const sweep = BABYLON.MeshBuilder.CreateSphere(`holo-sweep-head:${name}`, {
            diameter: Math.max(.42, radius * (player ? 9 : 7)), segments: 12
        }, babylonScene);
        sweep.parent = babylonEnvironmentRoot;
        sweep.material = sweepMat;
        sweep.isPickable = false;
        sweep.renderingGroupId = 1;
        sweep.alwaysSelectAsActiveMesh = true;
        babylonEnvironmentMeshes.push(sweep);
        return {
            name, color, beam, sweep, mat, sweepMat, radius, player, phase, a: null, b: null, target: null
        };
    }
    static setHoloBeamEndpoints(rec, a, b) {
        if (!rec || !a || !b) {
            return;
        }
        rec.a = a.clone();
        rec.b = b.clone();
        BABYLON.MeshBuilder.CreateTube(rec.beam.name, {
            path: [a, b], instance: rec.beam
        });
    }
    static environmentFloorCornerTargets() {
        const out = [];
        for (const rec of babylonLayerNodes) {
            const md = rec && rec.md || {
            };
            if (String(md.type || '') !== 'section_floor' || !rec.node) {
                continue;
            }
            try {
                const b = rec.node.getHierarchyBoundingVectors(true);
                if (!b || !b.min || !b.max) {
                    continue;
                }
                const y = b.max.y + .12;
                const layer = mapNodeLayer(md);
                const color = mapSectionColor(layer);
                out.push( {
                    key: `${layer}:nw`, layer, color, p: new BABYLON.Vector3(b.min.x, y, b.min.z)
                }, {
                    key: `${layer}:ne`, layer, color, p: new BABYLON.Vector3(b.max.x, y, b.min.z)
                }, {
                    key: `${layer}:sw`, layer, color, p: new BABYLON.Vector3(b.min.x, y, b.max.z)
                }, {
                    key: `${layer}:se`, layer, color, p: new BABYLON.Vector3(b.max.x, y, b.max.z)
                });
            } catch (_err) {
            }
        }
        return out;
    }
    static environmentPlayerTargets() {
        const out = [];
        if (babylonPlayer) out.push( {
            key: 'Agatha', color: '#1677ff', mesh: babylonPlayer
        });
        for (const [name, rec] of babylonSpecialists.entries()) if (rec && rec.mesh) out.push( {
            key: String(name), color: String(rec.color || '#7dd3fc'), mesh: rec.mesh
        });
        return out;
    }
    static rebuildHoloBeams() {
        // The Holo Projector is the Test-world anchor, not a Map visualization
        // emitter.  Older Map presentation code drew animated tubes from the
        // projector to floor corners and live characters.  Those tubes appeared
        // as floating white lines through the authored world and had no semantic
        // Map meaning, so the Map presentation owns no projector beams.
        for (const record of babylonHoloBeams) {
            for (const mesh of [record.beam, record.sweep]) {
                try {
                    mesh?.dispose?.(false, true);
                } catch (_err) {
                }
            }
        }
        babylonHoloBeams = [];
    }

    static clipHoloBeamToFirstSurface(a, b, rec) {
        if (!a || !b || !babylonScene || !window.BABYLON) {
            return b;
        }
        const delta = b.subtract(a);
        const distance = delta.length();
        if (distance <= .001) {
            return b;
        }
        const dir = delta.scale(1 / distance);
        const ray = new BABYLON.Ray(a.add(dir.scale(.08)), dir, Math.max(.001, distance - .08));
        let nearest = null;
        let nearestDistance = distance;
        const blockers = [];
        for (const floorRec of babylonLayerNodes) {
            const md = floorRec && floorRec.md || {
            }, node = floorRec && floorRec.node;
            if (!node || !node.isEnabled || !node.isEnabled()) {
                continue;
            }
            const type = String(md.type || '');
            if (type === 'section_floor' || type === 'room') {
                blockers.push(node);
            }
        }
        for (const node of babylonEnvironmentMeshes) {
            const md = node && node.metadata || {
            };
            if (node && String(md.type || '') === 'viewer_environment' && node.isEnabled && node.isEnabled()) {
                blockers.push(node);
            }
        }
        for (const mesh of blockers) {
            if (mesh === rec.beam || mesh === rec.sweep) {
                continue;
            }
            let hit = null;
            try {
                hit = ray.intersectsMesh(mesh, false);
            } catch (_err) {
            }
            if (!hit || !hit.hit || !Number.isFinite(hit.distance) || hit.distance < .04 || hit.distance >= nearestDistance - .025) {
                continue;
            }
            nearestDistance = hit.distance;
            nearest = hit.pickedPoint && hit.pickedPoint.clone ? hit.pickedPoint.clone() : a.add(dir.scale(hit.distance));
        }
        if (!nearest) {
            return b;
        }
        /* Stop just in front of the blocking surface so the tube cap never z-fights or
                           appears on the far side. */
        return nearest.subtract(dir.scale(Math.min(.06, Math.max(.015, rec.radius * .35))));
    }
    static updateHoloEnvironmentEffects() {
        if (!babylonHoloProjectorOrigin || !babylonHoloBeams.length) {
            return;
        }
        const now = performance.now() * .001;
        for (const rec of babylonHoloBeams) {
            if (rec.active === false) {
                continue;
            }
            let target = rec.target && rec.target.kind === 'mesh' && rec.target.mesh ? rec.target.mesh.getAbsolutePosition().clone() : rec.target && rec.target.point ? rec.target.point.clone() : rec.b;
            if (!target) {
                continue;
            }
            if (rec.target && rec.target.kind === 'mesh') {
                target.y += .18;
            }
            const b = clipHoloBeamToFirstSurface(babylonHoloProjectorOrigin, target, rec);
            setHoloBeamEndpoints(rec, babylonHoloProjectorOrigin, b);
            const travel = (now * (rec.player ? .90 : .72) + rec.phase) % 1;
            rec.sweep.position.copyFrom(BABYLON.Vector3.Lerp(babylonHoloProjectorOrigin, b, travel));
            const wave = .55 + .45 * Math.sin((travel * Math.PI * 2) + (now * 4));
            rec.mat.alpha = (rec.player ? .58 : .42) + wave * .24;
            rec.sweepMat.alpha = .70 + wave * .28;
            const scale = 1 + wave * (rec.player ? .75 : .5);
            rec.sweep.scaling.setAll(scale);
        }
    }
    static createMapEnvironment() {
        if (!babylonScene || !window.BABYLON) {
            return;
        }
        /* Build deliberately uses the exact same sky/sun/moon/time implementation
                           as Play.  Do not construct a separate editor enclosure or projection rig. */
        if (!window.CIPlayerTime?.Install) throw new Error('IFPlayer Build requires shared CIPlayerTime.js');
        const current=window.CIPlayerTime.current;
        if(current?.scene!==babylonScene) {
            current?.Dispose?.();
            window.CIPlayerTime.Install( {
                scene:babylonScene,babylon:window.BABYLON
            });
        }
        babylonEnvironmentRoot = null;
        babylonEnvironmentMeshes = [];
        babylonHoloBeams = [];
        babylonHoloProjectorOrigin = null;
        /* Build has one Minecraft-style environment ground, anchored to the authored
                           floor whose semantic name is exactly "Ground".  It is scenery only: never
                           pickable and never part of checker/floor editing.  Match that floor's X/Z
                           footprint so the editor world has a useful horizon without resurrecting the
                           old holodeck/projector enclosure. */
        const groundLayer=[...mapFloorNames.entries()].find(([,name])=>String(name||'').trim().toLowerCase()==='ground')?.[0];
        if(Number.isFinite(Number(groundLayer))) {
            const checker=babylonLayerNodes.map(rec=>rec?.node||rec).find(node=>node?.metadata?.type==='section_floor'&&Math.abs(Number(node.metadata.layer)-Number(groundLayer))<1e-6);
            if(checker) {
                const width=Math.max(1,Number(checker.metadata?.floor_width)||1);
                const depth=Math.max(1,Number(checker.metadata?.floor_depth)||1);
                const ground=BABYLON.MeshBuilder.CreateGround('cinterforge-build-ground', {
                    width,height:depth,subdivisions:1,sideOrientation:BABYLON.Mesh.DOUBLESIDE
                },babylonScene);
                /* Put the environment ground exactly one authored block below the
                                                   Ground-floor checkerboard.  This leaves one full block layer visible
                                                   between checker and ground while keeping the ground out of picking. */
                const cell=Math.max(.001,Number(checker.metadata?.grid_cell_size)||1);
                ground.position.set(Number(checker.position.x)||0,(Number(checker.position.y)||0)-cell,Number(checker.position.z)||0);
                const gm=new BABYLON.StandardMaterial('cinterforge-build-ground-material',babylonScene);
                gm.disableLighting=true;
                gm.diffuseColor=new BABYLON.Color3(.24,.56,.18);
                gm.emissiveColor=gm.diffuseColor;
                gm.specularColor=BABYLON.Color3.Black();
                gm.backFaceCulling=false;
                ground.material=gm;
                ground.isPickable=false;
                ground.renderingGroupId=0;
                ground.metadata= {
                    type:'environment_ground',floor_layer:Number(groundLayer)
                };
                babylonEnvironmentMeshes.push(ground);
            }
        }
        console.info('[if-environment] Build using shared Play sky/sun/world-time environment');
    }
    static createUnifiedChessBoard(spatial) {
        if (!babylonScene || !window.BABYLON || !babylonRoomNodes.size) {
            return;
        }
        let minX=Infinity;
        let maxX=-Infinity;
        let minZ=Infinity;
        let maxZ=-Infinity;
        for (const room of babylonRoomNodes.values()) {
            try {
                room.computeWorldMatrix && room.computeWorldMatrix(true);
                const p=room.getAbsolutePosition ? room.getAbsolutePosition() : room.position;
                if (!p) {
                    continue;
                }
                minX=Math.min(minX,p.x);
                maxX=Math.max(maxX,p.x);
                minZ=Math.min(minZ,p.z);
                maxZ=Math.max(maxZ,p.z);
            } catch (_) {
            }
        }
        if (![minX,maxX,minZ,maxZ].every(Number.isFinite)) {
            return;
        }
        const groundY=Math.round(Number((spatial.coordinateSystem|| {
        }).sharedGroundY)||0);
        const cell=20;
        const pad=cell*1.5;
        minX-=pad;
        maxX+=pad;
        minZ-=pad;
        maxZ+=pad;
        const width=Math.max(cell*4,maxX-minX);
        const depth=Math.max(cell*4,maxZ-minZ);
        const cols=Math.max(4,Math.ceil(width/cell));
        const rows=Math.max(4,Math.ceil(depth/cell));
        const boardW=cols*cell;
        const boardD=rows*cell;
        const texW=Math.min(2048,Math.max(256,cols*40));
        const texH=Math.min(2048,Math.max(256,rows*40));
        const tex=new BABYLON.DynamicTexture('unified-chess-texture', {
            width:texW,height:texH
        },babylonScene,false);
        const ctx=tex.getContext();
        const cw=texW/cols;
        const ch=texH/rows;
        for(let z=0; z<rows; z++) for(let x=0; x<cols; x++) {
            const light=((x+z)&1)===0;
            ctx.fillStyle=light?'rgba(210,220,235,0.50)':'rgba(45,58,78,0.50)';
            ctx.fillRect(x*cw,z*ch,Math.ceil(cw)+1,Math.ceil(ch)+1);
        }
        tex.hasAlpha=true;
        tex.update(false);
        const mat=new BABYLON.StandardMaterial('unified-chess-material',babylonScene);
        mat.diffuseTexture=tex;
        mat.opacityTexture=tex;
        mat.useAlphaFromDiffuseTexture=true;
        mat.diffuseColor=BABYLON.Color3.White();
        mat.emissiveColor=new BABYLON.Color3(.06,.07,.09);
        mat.specularColor=BABYLON.Color3.Black();
        mat.backFaceCulling=false;
        mat.disableDepthWrite=false;
        const floor=BABYLON.MeshBuilder.CreateBox('unified-chess-board', {
            width:boardW,height:1.5,depth:boardD
        },babylonScene);
        floor.position.set((minX+maxX)/2,groundY-1.25,(minZ+maxZ)/2);
        floor.material=mat;
        floor.isPickable=false;
        floor.renderingGroupId=0;
        floor.metadata= {
            type:'section_floor',layer:groundY,grid_cell_size:cell,grid_cell_width:cell,grid_cell_depth:cell,floor_width:boardW,floor_depth:boardD,unified:true
        };
        babylonLayerNodes.push(registerMapLayerNode(floor,floor.metadata));
    }
    static async installMapPlayerModel() {
        if (!babylonScene||!babylonPlayer||!window.BABYLON||!BABYLON.SceneLoader) {
            return;
        }
        try {
            if (!window.CIFPlayerRPG?.ImportRPGAsset) {
                throw new Error('Map player Blockify resolver is unavailable');
            }
            const asset=await window.CIFPlayerRPG.ImportRPGAsset(babylonScene,'defaultCharacter', {
                blockifyOnly:true
            });
            const result=asset.imported;
            const roots=(result.meshes||[]).filter(m=>!m.parent);
            if (!roots.length) {
                return;
            }
            const root=new BABYLON.TransformNode('agent-model:Agatha',babylonScene);
            for(const n of roots)n.parent=root;
            let minY=Infinity;
            let maxY=-Infinity;
            let minX=Infinity;
            let maxX=-Infinity;
            let minZ=Infinity;
            let maxZ=-Infinity;
            for(const m of result.meshes||[]) {
                if (!m.getBoundingInfo) {
                    continue;
                }
                m.computeWorldMatrix&&m.computeWorldMatrix(true);
                const b=m.getBoundingInfo().boundingBox;
                minY=Math.min(minY,b.minimumWorld.y);
                maxY=Math.max(maxY,b.maximumWorld.y);
                minX=Math.min(minX,b.minimumWorld.x);
                maxX=Math.max(maxX,b.maximumWorld.x);
                minZ=Math.min(minZ,b.minimumWorld.z);
                maxZ=Math.max(maxZ,b.maximumWorld.z);
            }
            const scale=1.7/Math.max(.001,maxY-minY);
            root.scaling.setAll(scale);
            root.parent=babylonPlayer;
            root.position.set(-(minX+maxX)*.5*scale,-minY*scale,-(minZ+maxZ)*.5*scale);
            root.rotationQuaternion=BABYLON.Quaternion.Identity();
            if (babylonPlayer.material) {
                babylonPlayer.material.alpha=0;
            }
        } catch (err) {
            console.warn('[ifplayer-map] Blockify player model unavailable; keeping map carrier',err);
        }
    }
    static runNextAgathaMovement() {
        if (agathaMovementBusy || !babylonScene || !babylonPlayer || !agathaMovementQueue.length) {
            return;
        }
        const evt = agathaMovementQueue.shift();
        const fromId = String(evt.from_room || '');
        const toId = String(evt.to_room || '');
        const fromRoom = babylonRoomNodes.get(fromId);
        const toRoom = babylonRoomNodes.get(toId);
        if (!toRoom) {
            runNextAgathaMovement();
            return;
        }
        agathaMovementBusy = true;
        /**
                         * Local helper for done within the enclosing viewer operation.
                         */
        const done = () => {
            agathaMovementBusy = false;
            babylonLastPlayerRoomId = toId;
            runNextAgathaMovement();
        };
        if (fromRoom && fromId !== toId) animateAgathaBetweenRooms(fromRoom, toRoom, fromId, toId, done, {
            duration: agathaMovementQueue.length >= 3 ? 180 : agathaMovementQueue.length ? 300 : 500
        });
        else {
            settleAgathaOnRoom(toRoom);
            done();
        }
    }
    static teleportAgathaToMovement(evt) {
        if (!evt) {
            return false;
        }
        const toId = String(evt.to_room || '');
        const room = babylonRoomNodes.get(toId);
        if (!room) {
            return false;
        }
        agathaAnimationToken++;
        agathaMovementQueue = [];
        agathaMovementBusy = false;
        settleAgathaOnRoom(room);
        babylonLastPlayerRoomId = toId;
        applyMapVisibility();
        return true;
    }
    static consumeMovementEvents(st) {
        const events = Array.isArray(st.movement_events) ? st.movement_events : [];
        if (!events.length) {
            if (lastMovementSequence === null) {
                lastMovementSequence = 0;
            }
            return false;
        }
        const ordered = [...events].filter(e => e && Number.isFinite(Number(e.sequence))).sort((a, b) => Number(a.sequence) - Number(b.sequence));
        if (!ordered.length) {
            return false;
        }
        const newestEvent = ordered[ordered.length - 1];
        const newest = Number(newestEvent.sequence);
        if (lastMovementSequence === null) {
            lastMovementSequence = newest;
            teleportAgathaToMovement(newestEvent);
            return false;
        }
        const fresh = ordered.filter(evt => Number(evt.sequence) > lastMovementSequence);
        if (!fresh.length) {
            return agathaMovementBusy || agathaMovementQueue.length > 0;
        }
        const firstFresh = Number(fresh[0].sequence);
        const sequenceGap = firstFresh > lastMovementSequence + 1;
        // Animation is presentation, not truth. At 0.5 s per hop, more than three
        // queued moves means the renderer is already >1.5 s behind traversal. A gap
        // in the bounded event feed likewise means intermediate moves were missed.
        // In either case, cancel obsolete animation and snap to the newest exact room.
        if (sequenceGap) {
            // A missing sequence usually means resume/reload or that the bounded feed
            // dropped history. Truth wins: fast-forward through a known map route when
            // possible; otherwise perform one honest discontinuity snap.
            agathaAnimationToken++;
            agathaMovementQueue = [];
            agathaMovementBusy = false;
            lastMovementSequence = newest;
            const currentId = String(babylonLastPlayerRoomId || '');
            const targetId = String(newestEvent.to_room || '');
            const route = knownVisualRoomRoute(currentId, targetId, 12);
            if (route.length > 1) {
                for (let i = 0; i < route.length - 1; i++) agathaMovementQueue.push( {
                    from_room: route[i], to_room: route[i + 1], sequence: newest
                });
                runNextAgathaMovement();
                return true;
            }
            teleportAgathaToMovement(newestEvent);
            return false;
        }
        if (agathaMovementQueue.length + fresh.length > 8) {
            agathaMovementQueue.splice(0, Math.max(0, agathaMovementQueue.length - 2));
        }
        for (const evt of fresh) agathaMovementQueue.push(evt);
        lastMovementSequence = newest;
        runNextAgathaMovement();
        return agathaMovementBusy || agathaMovementQueue.length > 0;
    }
    static ensureMapCharacterLabel(obj, md) {
        if (!obj || !babylonScene) {
            return null;
        }
        const oid = String(md.object_id || md.object_name || obj.uniqueId);
        const existing = babylonCharacterLabels.get(oid);
        if (existing) {
            return existing;
        }
        const name = String(md.object_name || 'Character');
        const plane = BABYLON.MeshBuilder.CreatePlane(`character-label:${oid}`, {
            width: 2.8, height: .52, sideOrientation: BABYLON.Mesh.DOUBLESIDE
        }, babylonScene);
        plane.billboardMode = BABYLON.Mesh.BILLBOARDMODE_ALL;
        plane.renderingGroupId = 3;
        plane.isPickable = false;
        const tex = new BABYLON.DynamicTexture(`character-label-texture:${oid}`, {
            width: 560, height: 104
        }, babylonScene, false);
        tex.hasAlpha = true;
        const ctx = tex.getContext();
        ctx.clearRect(0, 0, 560, 104);
        ctx.fillStyle = darkUi ? 'rgba(15,23,42,0.92)' : 'rgba(255,255,255,0.92)';
        ctx.fillRect(3, 3, 554, 98);
        ctx.strokeStyle = 'rgba(225,29,72,0.72)';
        ctx.lineWidth = 4;
        ctx.strokeRect(3, 3, 554, 98);
        ctx.font = 'bold 42px Arial, sans-serif';
        ctx.fillStyle = darkUi ? '#ffffff' : '#111111';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(name, 280, 53);
        tex.update();
        const mat = new BABYLON.StandardMaterial(`character-label-material:${oid}`, babylonScene);
        mat.diffuseTexture = tex;
        mat.opacityTexture = tex;
        mat.emissiveColor = new BABYLON.Color3(1, 1, 1);
        mat.disableLighting = true;
        mat.backFaceCulling = false;
        plane.material = mat;
        plane.metadata = {
            type: 'character_label', object_id: oid
        };
        babylonCharacterLabels.set(oid, plane);
        return plane;
    }
    static specialistColor3(raw) {
        try {
            return BABYLON.Color3.FromHexString(String(raw || '#64748b'));
        } catch (_err) {
            return BABYLON.Color3.FromHexString('#64748b');
        }
    }
    static disposeMapSpecialist(name) {
        const rec = babylonSpecialists.get(name);
        if (!rec) {
            return;
        }
        for (const node of [rec.mesh, rec.label, ...(rec.cargo || [])]) {
            try {
                node && node.dispose && node.dispose(false, true);
            } catch (_err) {
            }
        }
        babylonSpecialists.delete(name);
    }
    static ensureMapSpecialist(w) {
        const name = String(w.name || 'Worker');
        const color = String(w.color || '#64748b');
        const displayKind = String(w.deployed ? (w.kind || 'search') : 'waiting');
        let rec = babylonSpecialists.get(name);
        if (rec && rec.color === color && rec.displayKind === displayKind) {
            return rec;
        }
        if (rec) {
            disposeMapSpecialist(name);
        }
        const mesh = BABYLON.MeshBuilder.CreateSphere(`specialist:${name}`, {
            diameter: 1.05, segments: 16
        }, babylonScene);
        const mat = new BABYLON.StandardMaterial(`specialist-material:${name}`, babylonScene);
        mat.diffuseColor = specialistColor3(color);
        mat.emissiveColor = specialistColor3(color).scale(.28);
        mat.specularColor = BABYLON.Color3.Black();
        mat.disableDepthWrite = true;
        mesh.material = mat;
        mesh.renderingGroupId = 3;
        mesh.isPickable = false;
        mesh.alwaysSelectAsActiveMesh = true;
        mesh.metadata = {
            type: 'specialist', name
        };
        const label = BABYLON.MeshBuilder.CreatePlane(`specialist-label:${name}`, {
            width: 5.6, height: 1.05, sideOrientation: BABYLON.Mesh.DOUBLESIDE
        }, babylonScene);
        label.billboardMode = BABYLON.Mesh.BILLBOARDMODE_ALL;
        label.renderingGroupId = 3;
        label.isPickable = false;
        label.alwaysSelectAsActiveMesh = true;
        label.visibility = 1;
        const tex = new BABYLON.DynamicTexture(`specialist-label-texture:${name}`, {
            width: 768, height: 144
        }, babylonScene, false);
        tex.hasAlpha = true;
        const ctx = tex.getContext();
        ctx.clearRect(0, 0, 768, 144);
        ctx.fillStyle = 'rgba(255,255,255,0.97)';
        ctx.fillRect(6, 6, 756, 132);
        ctx.strokeStyle = color;
        ctx.lineWidth = 8;
        ctx.strokeRect(6, 6, 756, 132);
        ctx.font = 'bold 68px Arial, sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillStyle = color;
        const text = name;
        ctx.fillText(text, 384, 74);
        tex.update();
        const lmat = new BABYLON.StandardMaterial(`specialist-label-material:${name}`, babylonScene);
        lmat.diffuseTexture = tex;
        lmat.opacityTexture = tex;
        lmat.emissiveColor = new BABYLON.Color3(1, 1, 1);
        lmat.disableLighting = true;
        lmat.backFaceCulling = false;
        label.material = lmat;
        rec = {
            mesh, label, cargo: [], color, displayKind, heading: null, animationToken: 0, lastDiscontinuity: false
        };
        babylonSpecialists.set(name, rec);
        return rec;
    }
    static knownVisualRoomRoute(fromId, toId, maxHops = 16) {
        fromId = String(fromId || '');
        toId = String(toId || '');
        if (!fromId || !toId || fromId === toId) {
            return fromId && toId ? [fromId] : [];
        }
        const adj = new Map();
        for (const key of babylonConnectionPaths.keys()) {
            const split = String(key).split('|');
            if (split.length !== 2) {
                continue;
            }
            const [a, b] = split;
            if (!babylonRoomNodes.has(a) || !babylonRoomNodes.has(b)) {
                continue;
            }
            const arr = adj.get(a) || [];
            if (!arr.includes(b)) {
                arr.push(b);
            }
            adj.set(a, arr);
        }
        const q = [[fromId, [fromId]]];
        const seen = new Set([fromId]);
        while (q.length) {
            const [cur, path] = q.shift();
            if (path.length - 1 >= maxHops) {
                continue;
            }
            for (const next of adj.get(cur) || []) {
                if (seen.has(next)) {
                    continue;
                }
                const np = [...path, next];
                if (next === toId) {
                    return np;
                }
                seen.add(next);
                q.push([next, np]);
            }
        }
        return [];
    }
    static specialistTravelPolyline(fromId, toId, startPos, targetPos) {
        const route = knownVisualRoomRoute(fromId, toId);
        const points = [startPos.clone()];
        if (route.length > 1) {
            for (let i = 0; i < route.length - 1; i++) {
                const seg = babylonConnectionPaths.get(connectionKey(route[i], route[i + 1]));
                if (seg && seg.length > 1) {
                    for (const p of seg.slice(1)) points.push(new BABYLON.Vector3(p.x, p.y + .525, p.z));
                    continue;
                }
                const room = babylonRoomNodes.get(route[i + 1]);
                if (room) {
                    points.push(new BABYLON.Vector3(room.getAbsolutePosition().x, platformTopWorld(room) + .525, room.getAbsolutePosition().z));
                }
            }
        }
        if (points.length === 1 || BABYLON.Vector3.DistanceSquared(points[points.length - 1], targetPos) > .02) {
            points.push(targetPos.clone());
        }
        return {
            points, hops: Math.max(1, route.length - 1), routable: route.length > 1
        };
    }
    static samplePolyline(points, t) {
        if (!points || points.length < 2) {
            return points && points[0] ? points[0].clone() : null;
        }
        const lengths = [];
        let total = 0;
        for (let i = 0; i < points.length - 1; i++) {
            const d = BABYLON.Vector3.Distance(points[i], points[i + 1]);
            lengths.push(d);
            total += d;
        }
        if (total <= .0001) {
            return points[points.length - 1].clone();
        }
        let remain = Math.max(0, Math.min(1, t)) * total;
        for (let i = 0; i < lengths.length; i++) {
            if (remain <= lengths[i] || i === lengths.length - 1) {
                return BABYLON.Vector3.Lerp(points[i], points[i + 1], lengths[i] > .0001 ? remain / lengths[i] : 1);
            }
            remain -= lengths[i];
        }
        return points[points.length - 1].clone();
    }
    static animateSpecialistToRoom(rec, name, fromId, toId, nextMesh, nextLabel) {
        if (!rec || !rec.mesh) {
            return;
        }
        const start = rec.mesh.getAbsolutePosition().clone();
        const travel = specialistTravelPolyline(fromId, toId, start, nextMesh);
        if (!travel.routable && fromId && toId) {
            rec.animationToken = (rec.animationToken || 0) + 1;
            rec.mesh.setAbsolutePosition(nextMesh);
            rec.label.setAbsolutePosition(nextLabel);
            rec.lastDiscontinuity = true;
            return;
        }
        const delta = nextMesh.subtract(start);
        if (delta.lengthSquared() > .0001) {
            rec.heading = delta.normalize();
        }
        const token = (rec.animationToken || 0) + 1;
        rec.animationToken = token;
        const started = performance.now();
        const duration = Math.max(220, Math.min(850, travel.hops * 260));
        const labelLift = nextLabel.y - nextMesh.y;
        /**
                         * Local helper for frame within the enclosing viewer operation.
                         */
        const frame = now => {
            if (rec.animationToken !== token) {
                return;
            }
            const raw = Math.min(1, (now - started) / duration);
            const t = easeMapMode(raw);
            const p = samplePolyline(travel.points, t) || BABYLON.Vector3.Lerp(start, nextMesh, t);
            rec.mesh.setAbsolutePosition(p);
            rec.label.setAbsolutePosition(new BABYLON.Vector3(p.x, p.y + labelLift, p.z));
            if (raw < 1) {
                requestAnimationFrame(frame);
            } else {
                rec.mesh.setAbsolutePosition(nextMesh);
                rec.label.setAbsolutePosition(nextLabel);
            }
        };
        requestAnimationFrame(frame);
    }
    static updateAgentCargo(mesh, holder, count, color) {
        if (!mesh || !babylonScene) {
            return;
        }
        holder = holder || [];
        const wanted = Math.max(0, Math.min(8, Number(count) || 0));
        while (holder.length > wanted) {
            const node = holder.pop();
            try {
                node.dispose(false, true);
            } catch (_err) {
            }
        }
        while (holder.length < wanted) {
            const i = holder.length, pip = BABYLON.MeshBuilder.CreateSphere(`inventory-cargo:${mesh.name}:${i}`, {
                diameter: .24, segments: 8
            }, babylonScene), mat = new BABYLON.StandardMaterial(`inventory-cargo-material:${mesh.name}:${i}`, babylonScene);
            mat.diffuseColor = specialistColor3(color);
            mat.emissiveColor = specialistColor3(color).scale(.5);
            mat.specularColor = BABYLON.Color3.Black();
            mat.disableDepthWrite = false;
            pip.material = mat;
            pip.parent = mesh;
            pip.isPickable = false;
            pip.renderingGroupId = 3;
            holder.push(pip);
        }
        for (let i = 0; i < holder.length; i++) {
            const a = (i / Math.max(1, holder.length)) * Math.PI * 2;
            const r = .72;
            holder[i].position = new BABYLON.Vector3(Math.cos(a) * r, -.15 + ((i % 2) * .18), Math.sin(a) * r);
            holder[i].setEnabled && holder[i].setEnabled(true);
        }
    }
    static updateMapSpecialists(st) {
        if (!babylonScene) {
            return;
        }
        const active = new Set(), player = (st && st.player_session) || {
        };
        const locations=player.agent_locations|| {
        }, playerLoc=locations.Player|| {
        }, agathaLoc=locations.Agatha|| {
        };
        const primaryName=ifplayerFrobozzMode()?primaryAgentForGame(activeGameKey()):'Agatha';
        const primaryLoc=locations[primaryName]||agathaLoc|| {
        };
        const primaryColor= {
            Agatha:'#1677ff',Holmes:'#8b5cf6',Perot:'#ff8a00',Watson:'#16a34a'
        }
        [primaryName]||'#1677ff';
        const workers = [ ...((playerLoc.room_id||playerLoc.room_name||player.current_room) ? [ {
            name:'Player', color:'#00a7ff', kind:'human', deployed:true, room_id:playerLoc.room_id||player.current_room, room_name:playerLoc.room_name||player.current_location, inventory:player.inventory || []
        }] : []), ...((primaryLoc.room_id||primaryLoc.room_name) ? [ {
            name:primaryName,color:primaryColor,kind:'authoritative',deployed:true,room_id:primaryLoc.room_id||'',room_name:primaryLoc.room_name||''
        }] : []), ...((st && st.specialists) || []).filter(row=>String(row&&row.name||'')!==primaryName) ];
        let ordinal = 0;
        for (const w of workers) {
            if (!w) {
                continue;
            }
            const room = resolveMapAgentRoom(w, st);
            if (!room) {
                continue;
            }
            const name = String(w.name || 'Worker');
            active.add(name);
            const rec = ensureMapSpecialist(w);
            room.computeWorldMatrix && room.computeWorldMatrix(true);
            const p = room.getAbsolutePosition();
            const md = gltfExtras(room);
            const roomId = String(md.room_id || w.room_id || '');
            const cell = Math.max(1, Number(md.grid_cell_size || md.grid_cell_width || 8));
            const top = platformTopWorld(room);
            const angle = (ordinal++ % 6) * (Math.PI / 3);
            const radius = Math.min(cell * .22, 2.2);
            const x = p.x + Math.cos(angle) * radius;
            const z = p.z + Math.sin(angle) * radius;
            const nextMesh = new BABYLON.Vector3(x, top + .525, z);
            const nextLabel = new BABYLON.Vector3(x, top + 1.78, z);
            rec.mesh.scaling.setAll(1);
            rec.roomLayer = mapNodeLayer(md);
            rec.label.scaling.setAll(1);
            rec.mesh.visibility = 1;
            rec.label.visibility = 1;
            const roomChanged = !!rec.lastRoomId && !!roomId && rec.lastRoomId !== roomId;
            if (roomChanged) {
                animateSpecialistToRoom(rec, name, rec.lastRoomId, roomId, nextMesh, nextLabel);
            } else if (!rec.animationToken) {
                rec.mesh.setAbsolutePosition(nextMesh);
                rec.label.setAbsolutePosition(nextLabel);
            }
            rec.lastRoomId = roomId || rec.lastRoomId || '';
            const visible = mapLayerFilter === null || rec.roomLayer === null || rec.roomLayer === mapLayerFilter;
            updateAgentCargo(rec.mesh, rec.cargo, (Array.isArray(w.inventory) ? w.inventory : []).length, String(w.color || '#64748b'));
            rec.mesh.setEnabled && rec.mesh.setEnabled(visible);
            rec.label.setEnabled && rec.label.setEnabled(visible);
            for (const pip of rec.cargo || []) pip.setEnabled && pip.setEnabled(visible);
        }
        for (const name of [...babylonSpecialists.keys()]) if (!active.has(name)) disposeMapSpecialist(name);
    }
    static updateMapLive(liveState) {
        if (!babylonScene) {
            return;
        }
        const agatha=mapAgentRecord('Agatha',liveState)|| {
        }, roomId=String(agatha.room_id||''), room=resolveMapAgentRoom(agatha,liveState), resolvedRoomId=room?String(gltfExtras(room).room_id||roomId):roomId, movementActive=consumeMovementEvents(liveState);
        if (room && babylonPlayer && !movementActive) {
            const previousId = babylonLastPlayerRoomId;
            const previousRoom = previousId ? babylonRoomNodes.get(previousId) : null;
            if (previousRoom && previousId !== resolvedRoomId) {
                animateAgathaBetweenRooms(previousRoom, room, previousId, resolvedRoomId);
            } else settleAgathaOnRoom(room);
            babylonLastPlayerRoomId = resolvedRoomId;
        }
        const inventoryByName = new Map(((liveState && liveState.character_inventories) || []).map(row => [String(row && row.name || ''), row || {
        }])), agathaInv = inventoryByName.get('Agatha') || {
        }, agathaCount = (Array.isArray(agathaInv.inventory) ? agathaInv.inventory : []).length;
        updateAgentCargo(babylonPlayer, babylonAgathaCargo, agathaCount, '#1677ff');
        const locs = liveState.object_locations || {
        }, states = liveState.object_states || {
        };
        for (const obj of babylonObjectNodes) {
            const md = gltfExtras(obj);
            const oid = String(md.object_id || '');
            const oname = String(md.object_name || md.label || '').trim().toLowerCase();
            const state = states[oid] || states[oname] || null;
            const liveRoom = state ? String(state.location_room_id || '') : String(locs[oid] || locs[oname] || '');
            const status = state ? String(state.status || '').toLowerCase() : '';
            const rid = liveRoom || (!state ? String(md.room_id || '') : '');
            if (state && ['inventory', 'contained', 'consumed', 'destroyed'].includes(status)) {
                obj.setEnabled && obj.setEnabled(false);
                const label = babylonCharacterLabels.get(String(md.object_id || md.object_name || obj.uniqueId));
                label && label.setEnabled && label.setEnabled(false);
                continue;
            }
            const target = babylonRoomNodes.get(rid);
            if (target) {
                target.computeWorldMatrix && target.computeWorldMatrix(true);
                const p = target.getAbsolutePosition();
                const top = platformTopWorld(target);
                obj.setAbsolutePosition(new BABYLON.Vector3(p.x + Number(md.local_x || 0), top + Number(md.local_y || .35), p.z + Number(md.local_z || 0)));
                obj.setEnabled && obj.setEnabled(true);
                if (String(md.role || '') === 'character') {
                    obj.scaling.setAll(Math.max(1.35, obj.scaling.x || 1));
                    const label = ensureMapCharacterLabel(obj, md);
                    if (label) {
                        const op = obj.getAbsolutePosition();
                        label.setAbsolutePosition(new BABYLON.Vector3(op.x, top + 1.75, op.z));
                        label.setEnabled && label.setEnabled(window.CIFMapRuntime?.liveWorldMode !== 'test');
                    }
                }
            } else if (state) {
                obj.setEnabled && obj.setEnabled(false);
                const label = babylonCharacterLabels.get(String(md.object_id || md.object_name || obj.uniqueId));
                label && label.setEnabled && label.setEnabled(false);
            }
        }
        updateMapSpecialists(liveState);
        if (babylonEnvironmentRoot) {
            const expectedPlayers = environmentPlayerTargets().length;
            const currentPlayers = babylonHoloBeams.filter(r => r.player).length;
            if (expectedPlayers !== currentPlayers) {
                rebuildHoloBeams();
            }
        }
        /* Live state can move the followed room/agent without changing layer spacing.  Re-lock the enclosure immediately, not only on the next render frame. */
        syncCurrentAgentEnclosureToRuntime();
        updateAgentPovCamera(liveState);
        applyMapVisibility();
    }
    /**
             * ApplyInputMode()
             *
             * Applies IFPlayer's shared Orbit/Fly/Walk physical-input profile to the
             * visible map without changing canonical world/runtime state.
             */
}
window.CIFMap=CIFMap;
console.info('[CIF Map] CIFMap loaded');
