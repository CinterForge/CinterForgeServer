// =============================================================================
// CINTERFORGE IF FILE PURPOSE
// Map selection ownership: picking, selected-room state, hover targets, and selection presentation.
// =============================================================================
class CIFMapSelection {
    static spatialMapTargetHoverMesh = null;
    static currentSpatialSelectionRooms(preferredId = '') {
        const sceneRooms=(unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        };
        for(const id of [...window.currentSpatialSelectionIds])if(!sceneRooms[id])window.currentSpatialSelectionIds.delete(id);
        let preferred=String(preferredId||selectedSpatialRoomId||'');
        if(!preferred||!sceneRooms[preferred]) {
            const first=Object.values(sceneRooms).find(r=>String(r.game||'')===String(activeGameKey()))||Object.values(sceneRooms)[0];
            preferred=first?String(first.id||''):'';
        }
        if(!window.currentSpatialSelectionIds.size&&preferred) {
            window.currentSpatialSelectionIds.add(preferred);
            selectedSpatialRoomId=preferred;
        }
        if (preferred&&sceneRooms[preferred]&&!window.currentSpatialSelectionIds.has(preferred)) {
            selectedSpatialRoomId=String([...window.currentSpatialSelectionIds][0]||preferred);
        }
        return [...window.currentSpatialSelectionIds].map(id=>sceneRooms[id]).filter(Boolean);
    }
    /** Update the permanent Current Selection, never allowing it to become empty. */

    static setCurrentSpatialSelection(roomId,{
        additive=false
    }
    ={
    }) {
        const id=String(roomId||'');
        const rooms=(unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        };
        if (!id||!rooms[id]) {
            return false;
        }
        if(!additive) {
            window.currentSpatialSelectionIds.clear();
            window.currentSpatialSelectionIds.add(id);
            selectedSpatialRoomId=id;
        } else {
            window.currentSpatialSelectionIds.add(id);
            selectedSpatialRoomId=id;
        }
        CIFMapRuntime.refreshRoomLabelSelectionStates();
        CIFMapRuntime.refreshMapConnectionSelectionStates();
        CIFMapRuntime.updateCurrentSelectionBounds();
        return true;
    }
    /** Replace or extend the persistent room selection with a room collection.
         *  The most recently selected room remains the movement/placement anchor when
         *  it is still part of the resulting selection. */

    static setCurrentSpatialSelectionIds(roomIds,{
        additive=false,anchorId=''
    }
    ={
    }) {
        const rooms=(unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        };
        const ids=[...new Set((roomIds||[]).map(String))].filter(id=>rooms[id]);
        if (!ids.length) {
            return false;
        }
        const previousAnchor=String(selectedSpatialRoomId||'');
        if (!additive) {
            window.currentSpatialSelectionIds.clear();
        }
        for(const id of ids)window.currentSpatialSelectionIds.add(id);
        const requested=String(anchorId||'');
        if (requested&&window.currentSpatialSelectionIds.has(requested)) {
            selectedSpatialRoomId=requested;
        }
        else if(previousAnchor&&window.currentSpatialSelectionIds.has(previousAnchor))selectedSpatialRoomId=previousAnchor;
        else selectedSpatialRoomId=ids[ids.length-1];
        selectedSpatialGroupId='';
        CIFMapRuntime.refreshRoomLabelSelectionStates();
        CIFMapRuntime.refreshMapConnectionSelectionStates();
        CIFMapRuntime.updateCurrentSelectionBounds();
        return true;
    }
    /** Resolve a map pointer to the snapped checker cell used by Click to Place. */

    static updateCurrentSelectionBounds() {
        if (!babylonScene||!window.BABYLON) {
            return;
        }
        const selected=CIFMapRuntime.currentSpatialSelectionRooms();
        if(!selected.length) {
            if (babylonCurrentSelectionBounds) {
                babylonCurrentSelectionBounds.setEnabled(false);
            }
            return;
        }
        const points=[];
        for(const room of selected) {
            const node=babylonRoomNodes.get(spatialRoomBabylonKey(room));
            if (!node) {
                continue;
            }
            node.computeWorldMatrix&&node.computeWorldMatrix(true);
            points.push(node.getAbsolutePosition().clone());
        }
        if(!points.length) {
            if (babylonCurrentSelectionBounds) {
                babylonCurrentSelectionBounds.setEnabled(false);
            }
            return;
        }
        const spec=spatialGridSpec(),cell=Math.max(1,Number(spec&&spec.cell)||1),half=cell*.5;
        const minX=Math.min(...points.map(p=>p.x))-half,maxX=Math.max(...points.map(p=>p.x))+half,minZ=Math.min(...points.map(p=>p.z))-half,maxZ=Math.max(...points.map(p=>p.z))+half;
        const minY=Math.min(...points.map(p=>p.y))-.65,maxY=Math.max(...points.map(p=>p.y))+.65;
        if(!babylonCurrentSelectionBounds) {
            const mesh=BABYLON.MeshBuilder.CreateBox('ifplayer-current-selection-bounds',{
                size:1
            },babylonScene);
            mesh.isPickable=false;
            mesh.renderingGroupId=2;
            const mat=new BABYLON.StandardMaterial('ifplayer-current-selection-bounds-material',babylonScene);
            /* Previous selection colors: diffuse red (1,0,0), emissive (.35,0,0), edges (1,0,0,.95). */ mat.diffuseColor=new BABYLON.Color3(.92,.96,1);
            mat.emissiveColor=new BABYLON.Color3(.36,.42,.50);
            mat.alpha=.18;
            mat.backFaceCulling=false;
            mat.disableLighting=false;
            mesh.material=mat;
            mesh.enableEdgesRendering();
            mesh.edgesColor=new BABYLON.Color4(1,1,1,1);
            mesh.edgesWidth=3.5;
            babylonCurrentSelectionBounds=mesh;
        }
        babylonCurrentSelectionBounds.scaling.copyFromFloats(Math.max(.01,maxX-minX),Math.max(.2,maxY-minY),Math.max(.01,maxZ-minZ));
        babylonCurrentSelectionBounds.position.copyFromFloats((minX+maxX)*.5,(minY+maxY)*.5,(minZ+maxZ)*.5);
        babylonCurrentSelectionBounds.setEnabled(true);
    }
    /** Select a spatial room from a map pick and expose it in World -> Rooms. */

    static async selectSpatialRoomFromMap(roomId,{
        additive=false
    }
    ={
    }) {
        const id = String(roomId || '');
        const rooms = Object.values((unifiedSpatialScene && unifiedSpatialScene.rooms) || {
        });
        const activeGame=String(activeGameKey()||'');
        const scopedRooms=ifplayerFrobozzMode()?rooms:rooms.filter(r=>!activeGame||!String(r&&r.game||'')||String(r.game)===activeGame);
        /* Canonical room IDs repeat across independent stories.  In single-story mode
                   selection must resolve inside that story, never against Frobozz/another
                   story merely because it appeared first in UnifiedScene. */ const room = scopedRooms.find(r => String(r.id || '') === id || String(r.canonical_room_id || '') === id);
        if (!room) {
            return false;
        }
        selectedSpatialGroupId = '';
        if (typeof selectedSpatialFloorKey!=='undefined') {
            selectedSpatialFloorKey='';
        }
        const resolvedId=String(room.id||id);
        CIFMapRuntime.setCurrentSpatialSelection(resolvedId,{
            additive
        });
        if (ifplayerFrobozzMode() && room.game && String(room.game) !== String(activeGameKey())) {
            await switchUnifiedGame(room.game);
        }
        selectedSpatialGroupId = '';
        if (!window.currentSpatialSelectionIds.has(selectedSpatialRoomId)) {
            selectedSpatialRoomId=resolvedId;
        }
        CIFMapRuntime.updateCurrentSelectionBounds();
        switchPanel('rooms');
        renderRoomBrowser();
        requestAnimationFrame(() => {
            const selected = ifQuerySelector('.room-browser-room.active');
                selected && selected.scrollIntoView && selected.scrollIntoView({
                block: 'nearest'
            });
        });
        return true;
    }
    /** Return the room occupying a picked checker cell on a semantic floor. */

    static roomAtPickedCheckerCell(point, layer) {
        if (!point || !window.BABYLON) {
            return null;
        }
        const spec = spatialGridSpec();
        const cell = Math.max(1, Number(spec && spec.cell) || 1);
        const origin = Array.isArray(spec && spec.origin) ? spec.origin.map(Number) : [0, 0];
        const ix = Math.round((Number(point.x) - origin[0]) / cell), iz = Math.round((Number(point.z) - origin[1]) / cell);
        /* Checker clicks are the one interaction that intentionally start from a grid
                   coordinate.  Resolve that cell against authoritative UnifiedScene data, not
                   imported/rendered mesh layer metadata: upper-floor room meshes may have been
                   transformed or may carry stale pre-override glTF layer values. */ for (const room of Object.values((unifiedSpatialScene && unifiedSpatialScene.rooms) || {
        })) {
            if (!room) {
                continue;
            }
            if (!ifplayerFrobozzMode()&&String(activeGameKey()||'')&&String(room.game||'')&&String(room.game)!==String(activeGameKey())) {
                continue;
            }
            const world = spatialWorldXYZ(room);
            const semantic = Number(room.floorY ?? (world && world[1]));
            if (!Number.isFinite(semantic) || Number(semantic) !== Number(layer)) {
                continue;
            }
            const rix = Math.round((Number(world[0]) - origin[0]) / cell), riz = Math.round((Number(world[2]) - origin[1]) / cell);
            if (rix === ix && riz === iz) {
                return String(room.id || room.canonical_room_id || '');
            }
        }
        return null;
    }
    /** Resolve and select a room at an exact canvas client coordinate.
         *  Mouse click-vs-drag hysteresis is owned by CIFPlayerInput; this method
         *  performs only the pick after the controller has classified a gesture as a click. */

    static pickSpatialRoomAtClientPoint(clientX, clientY,{
        additive = false
    }
    ={
    }) {
        if (!babylonScene || !mapCanvas || !window.BABYLON) {
            return false;
        }
        const rect = mapCanvas.getBoundingClientRect();
        /* Scene.pick/multiPick use canvas-local CSS coordinates; Babylon applies its
                   own hardware scaling. Multiplying by renderWidth/rect.width double-scaled
                   Retina/Safari clicks: hover (ray helper) looked right while click selected
                   nothing or a different mesh. */ const x = Number(clientX) - rect.left;
        const y = Number(clientY) - rect.top;
        const hits = typeof babylonScene.multiPick === 'function' ? (babylonScene.multiPick(x, y) || []) : [];
        if (!hits.length) {
            const one = babylonScene.pick(x, y);
            if (one && one.hit) {
                hits.push(one);
            }
        }
        /* First prefer the rendered room geometry Babylon actually hit.  Room identity
                   belongs to the picked mesh hierarchy, so do not convert its world point back
                   through authored coordinates merely to rediscover the room. */ for (const pick of hits) {
            if (!pick || !pick.hit || !pick.pickedMesh) {
                continue;
            }
            let owner=pick.pickedMesh, roomId='', roomGame='';
            while(owner) {
                const md=gltfExtras(owner);
                roomId=String(md.room_id||md.canonical_room_id||'');
                roomGame=String(md.game||'');
                if (roomId) {
                    break;
                }
                owner=owner.parent;
            }
            if (!roomId) {
                continue;
            }
            /* Independent stories are peers.  A Dracula click must never resolve a
                           same-named/canonical room carried in Frobozz or another story. */ if(!ifplayerFrobozzMode()&&roomGame&&String(activeGameKey()||'')&&roomGame!==String(activeGameKey()))continue;
            CIFMapRuntime.selectSpatialRoomFromMap(roomId,{
                additive: !!additive
            }).catch(err => console.error('Map room pick failed', err));
            return true;
        }
        /* Empty checker cells have no room mesh to identify.  Only then fall back to the
                   checker's semantic floor + lattice cell, resolved against UnifiedScene. */ for (const pick of hits) {
            if (!pick || !pick.hit || !pick.pickedMesh || !pick.pickedPoint) {
                continue;
            }
            const owner = CIFMapRuntime.metadataOwner(pick.pickedMesh), md = gltfExtras(owner), type = String(md.type || '');
            if (type !== 'section_floor') {
                continue;
            }
            const roomId = CIFMapRuntime.roomAtPickedCheckerCell(pick.pickedPoint, md.layer) || '';
            if (!roomId) {
                continue;
            }
            CIFMapRuntime.selectSpatialRoomFromMap(roomId,{
                additive: !!additive
            }).catch(err => console.error('Map room pick failed', err));
            return true;
        }
        return false;
    }
    /** Clear the checkerboard target hover used by map selection. */

    static clearSpatialMapTargetHover() {
        const mesh=CIFMapSelection.spatialMapTargetHoverMesh;
        if (mesh&&!mesh.isDisposed?.()) {
            mesh.setEnabled(false);
        }
        if (mapCanvas) {
            mapCanvas.style.cursor='';
        }
    }
    /** Highlight the exact checkerboard square under the pointer.  Room geometry is
         *  deliberately not the hover target: selection is always checker-cell first. */

    static previewSpatialMapTargetAtClientPoint(clientX,clientY) {
        if (!babylonScene||!mapCanvas||!window.BABYLON) {
            return null;
        }
        const target=CIFMapRuntime.spatialPlacementTargetAtClientPoint(clientX,clientY);
        if(!target) {
            CIFMapRuntime.clearSpatialMapTargetHover();
            return null;
        }
        let mesh=CIFMapSelection.spatialMapTargetHoverMesh;
        if(!mesh||mesh.isDisposed?.()) {
            mesh=BABYLON.MeshBuilder.CreateBox('ifplayer-spatial-map-target-hover',{
                size:1
            },babylonScene);
            mesh.isPickable=false;
            mesh.renderingGroupId=3;
            const mat=new BABYLON.StandardMaterial('ifplayer-spatial-map-target-hover-material',babylonScene);
            /* Previous hover colors: diffuse (1,.72,.08), emissive (.4,.22,0), edges (1,.78,.12,.98). */ mat.diffuseColor=new BABYLON.Color3(.72,.76,.82);
            mat.emissiveColor=new BABYLON.Color3(.16,.18,.22);
            mat.alpha=.28;
            mat.backFaceCulling=false;
            mat.disableLighting=false;
            mat.specularColor=BABYLON.Color3.Black();
            mesh.material=mat;
            mesh.enableEdgesRendering();
            mesh.edgesColor=new BABYLON.Color4(.92,.95,1,1);
            mesh.edgesWidth=3;
            CIFMapSelection.spatialMapTargetHoverMesh=mesh;
        }
        const cell=Math.max(1,Number(target.spec?.cell)||1);
        mesh.scaling.copyFromFloats(cell*.96,.16,cell*.96);
        mesh.position.copyFromFloats(target.worldX,target.worldY+.06,target.worldZ);
        mesh.setEnabled(true);
        mapCanvas.style.cursor='crosshair';
        const semanticLayer=Number(target.spec?.levels?.[Math.max(0,Number(target.targetY)-1)]);
        const roomId=Number.isFinite(semanticLayer)?(CIFMapRuntime.roomAtPickedCheckerCell({
            x:target.worldX,z:target.worldZ
        },semanticLayer)||''):'';
        return {
            ...target,semanticLayer,roomId
        };
    }
    /** Picking/hover event ownership belongs to CIFPlayerInput.  Keeping this method
         *  as a marker prevents duplicate canvas listeners from competing with Orbit/Walk. */

    static bindMapPickingControls() {
        if (babylonScene) {
            babylonScene.__ifplayerRoomPickingBound = true;
        }
    }

    static refreshRoomLabelSelectionStates() {
        if (!babylonScene || !window.BABYLON) {
            return;
        }
        const selectedIds = window.currentSpatialSelectionIds || new Set();
        for (const rec of babylonLayerNodes) {
            const node = rec && rec.node, md = rec && rec.md || {
            }, tex = node && node.material && node.material.diffuseTexture;
            if (String(md.type || '') !== 'room_label' || !tex || !tex.getContext) {
                continue;
            }
            const ctx = tex.getContext(), selected = selectedIds.has(String(md.room_id || '')), color = String(md.map_color || '#94a3b8');
            const rgba = (hex, a) => {
                let h = hex.replace(/^#/, '');
                if (h.length === 3) {
                    h = h.split('').map(c => c + c).join('');
                }
                const n = /^[0-9a-fA-F]{6}$/.test(h) ? parseInt(h, 16) : 0x94a3b8;
                return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
            };
            const shade = (hex, factor = .24) => {
                let h = hex.replace(/^#/, '');
                if (h.length === 3) {
                    h = h.split('').map(c => c + c).join('');
                }
                const n = /^[0-9a-fA-F]{6}$/.test(h) ? parseInt(h, 16) : 0x94a3b8;
                return `rgb(${Math.round(((n >> 16) & 255) * factor)},${Math.round(((n >> 8) & 255) * factor)},${Math.round((n & 255) * factor)})`;
            };
            ctx.clearRect(0, 0, 1024, 256);
            ctx.fillStyle = selected ? rgba(color, .58) : shade(color);
            ctx.fillRect(10, 10, 1004, 236);
            ctx.strokeStyle = selected ? color : rgba(color, .95);
            ctx.lineWidth = selected ? 12 : 7;
            ctx.strokeRect(10, 10, 1004, 236);
            const rawLabel = String(md.label || '');
            let shown = rawLabel;
            ctx.font = `600 ${selected ? 116 : 106}px Arial, sans-serif`;
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.lineJoin = 'round';
            while (shown.length > 3 && ctx.measureText(shown).width > 820) shown = shown.slice(0, -1);
            if (shown !== rawLabel) shown = `${shown}\u2026`;
            ctx.strokeStyle = selected ? '#000000' : 'rgba(0,0,0,0.88)';
            ctx.lineWidth = selected ? 0 : 8;
            if (!selected && darkUi) {
                ctx.strokeText(shown, 512, 132);
            }
            ctx.fillStyle = selected ? '#000000' : '#ffffff';
            ctx.fillText(shown, 512, 132);
            tex.update();
        }
    }
    /** Keep room labels locked to the final rendered room transforms.
         * Floor-spacing, spatial overrides, and imported glTF transforms can all move a
         * room after label creation; labels should never maintain an independent Y model. */

    static refreshMapConnectionSelectionStates() {
        if (!babylonScene || !window.BABYLON) {
            return;
        }
        const selected = window.currentSpatialSelectionIds || new Set();
        for (const rec of babylonLayerNodes) {
            const md = rec && rec.md || {
            }, node = rec && rec.node;
            if (String(md.type || '') !== 'connection' || !node || !node.material || !md.connector_color) {
                continue;
            }
            const material = node.material, base = BABYLON.Color3.FromHexString(md.connector_color), connected = selected.has(String(md.from || '')) || selected.has(String(md.to || ''));
            material.diffuseColor = connected ? BABYLON.Color3.Lerp(base, BABYLON.Color3.White(), .62) : base;
            material.alpha = connected ? Math.min(1, Number(md.connector_alpha || .38) + .18) : Number(md.connector_alpha || .38);
        }
    }

}

window.CIFMapSelection=CIFMapSelection;
console.info('[CIF Map] CIFMapSelection loaded');
