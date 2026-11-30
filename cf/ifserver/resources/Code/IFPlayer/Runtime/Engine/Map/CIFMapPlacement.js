// =============================================================================
// CINTERFORGE IF FILE PURPOSE
// Map placement ownership: checker/grid targeting, placement preview, and authored room placement.
// =============================================================================
class CIFMapPlacement {
    static spatialPlacementHoverMesh = null;
    static spatialPlacementTargetAtClientPoint(clientX,clientY) {
        if (!babylonScene||!mapCanvas||!window.BABYLON) {
            return null;
        }
        const rect=mapCanvas.getBoundingClientRect();
        if (Number(clientX)<rect.left||Number(clientX)>rect.right||Number(clientY)<rect.top||Number(clientY)>rect.bottom) {
            return null;
        }
        /* Babylon's scene picking coordinates are canvas CSS-space coordinates.
                   Scaling them again to the Retina render-buffer size makes hover appear
                   plausible while click/select lands elsewhere on Safari. */ const x=Number(clientX)-rect.left;
        const y=Number(clientY)-rect.top;
        /* Picking must obey the same visibility contract as rendering.  Babylon can
                   still return meshes that are pickable but presentation-hidden (especially
                   checker floors whose enabled/visibility state changes with floor selection).
                   Those invisible checkerboards must never steal hover/click placement from the
                   checkerboard the user can actually see. */ const visiblePickTarget=mesh=> {
            if (!mesh||mesh.isPickable===false) {
                return false;
            }
            if (typeof mesh.isEnabled==='function'&&!mesh.isEnabled()) {
                return false;
            }
            if (mesh.isVisible===false||Number(mesh.visibility)<=0) {
                return false;
            }
            let owner=CIFMapRuntime.metadataOwner(mesh),md=gltfExtras(owner),type=String(md.type||'');
            if(type==='section_floor') {
                if (!mapCheckerboardsVisible||mapFloorScale<=.001) {
                    return false;
                }
                const layer=mapNodeLayer(md);
                if (mapLayerFilter!==null&&layer!==mapLayerFilter) {
                    return false;
                }
                if (mapViewMode==='agent'&&mapAgentSolidFloorVisible) {
                    return false;
                }
            }
            return true;
        };
        const hits=typeof babylonScene.multiPick==='function'?(babylonScene.multiPick(x,y,visiblePickTarget)||[]):[];
        if(!hits.length) {
            const one=babylonScene.pick(x,y,visiblePickTarget);
            if (one&&one.hit) {
                hits.push(one);
            }
        }
        let point=null,layer=null,renderedFloorY=null;
        /* In 3D Chess a ray can cross several translucent checker floors before it
                   reaches the room the user is actually pointing at.  A section_floor-first
                   pick therefore resolves a visually plausible square on the WRONG semantic
                   floor and roomAtPickedCheckerCell() quite correctly finds no room there.
                   Prefer a directly hit room to establish the checker cell/floor.  Only when
                   no room is under the pointer do we use the nearest checker plane so empty
                   squares remain hoverable/selectable targets. */ /* Resolve strictly by the nearest visible semantic surface along the ray.
                   Never let a checkerboard behind a wall steal hover/click from that wall, and
                   never let a farther room jump in front of a nearer visible checkerboard. */ const orderedHits=hits.filter(pick=>pick&&pick.hit&&pick.pickedPoint&&pick.pickedMesh) .sort((a,b)=>(Number.isFinite(Number(a.distance))?Number(a.distance):Infinity)-(Number.isFinite(Number(b.distance))?Number(b.distance):Infinity));
        let roomPick=null,floorPick=null;
        for(const pick of orderedHits) {
            const owner=CIFMapRuntime.metadataOwner(pick.pickedMesh),md=gltfExtras(owner),type=String(md.type||'');
            const isRoom=!!(String(md.room_id||md.canonical_room_id||'')||type==='room');
            const isFloor=type==='section_floor';
            if (!isRoom&&!isFloor) {
                continue;
            }
            if(isRoom)roomPick={
                pick,md
            };
            else floorPick={
                pick,md
            };
            break;
        }
        if(roomPick) {
            const {
                pick,md
            }
            =roomPick;
            point=pick.pickedPoint;
            const roomId=String(md.room_id||md.canonical_room_id||'');
            const spatialRooms=(unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
            };
            const spatialRoom=spatialRooms[roomId]||Object.values(spatialRooms).find(room=>room&&(String(room.id||'')===roomId||String(room.canonical_room_id||'')===roomId));
            const world=spatialRoom?spatialWorldXYZ(spatialRoom):null;
            layer=spatialRoom?Number(spatialRoom.floorY??(world&&world[1])):Number(mapNodeLayer(md));
            if(Number.isFinite(layer)) {
                const floorRec=babylonLayerNodes.find(rec=>String((rec&&rec.md|| {
                }).type||'')==='section_floor'&&Number(mapNodeLayer(rec.md))===Number(layer));
                renderedFloorY=Number(floorRec&&floorRec.node&&floorRec.node.position&&floorRec.node.position.y);
            }
        }else if(floorPick) {
            point=floorPick.pick.pickedPoint;
            layer=Number(floorPick.md.layer);
            renderedFloorY=Number(floorPick.pick.pickedPoint.y);
        }
        if (!point) {
            return null;
        }
        const spec=spatialGridSpec();
        const targetX=Math.round((Number(point.x)-spec.origin[0])/spec.cell);
        const targetZ=Math.round((Number(point.z)-spec.origin[1])/spec.cell);
        let targetY=1,best=Infinity;
        const pickedLayer=Number.isFinite(layer)?layer:null;
        if(pickedLayer!==null)spec.levels.forEach((level,index)=> {
            const d=Math.abs(Number(level)-pickedLayer);
             if(d<best) {
                best=d;
                 targetY=index+1;
            }
        });
        else {
            const renderedLevels=new Map();
            for(const rec of babylonLayerNodes) {
                const md=rec&&rec.md|| {
                };
                if (String(md.type||'')!=='section_floor'||!rec.node||!rec.node.position) {
                    continue;
                }
                const semantic=Number(mapNodeLayer(md)),rendered=Number(rec.node.position.y);
                if (Number.isFinite(semantic)&&Number.isFinite(rendered)) {
                    renderedLevels.set(semantic,rendered);
                }
            }
            for(let index=0; index<spec.levels.length; index++) {
                const semantic=Number(spec.levels[index]),rendered=renderedLevels.get(semantic);
                if (!Number.isFinite(rendered)) {
                    continue;
                }
                const d=Math.abs(rendered-Number(point.y));
                if(d<best) {
                    best=d;
                    targetY=index+1;
                }
            }
        }
        if(!Number.isFinite(renderedFloorY)) {
            const semantic=Number(spec.levels[targetY-1]);
            const floorRec=babylonLayerNodes.find(rec=>String((rec&&rec.md|| {
            }).type||'')==='section_floor'&&Number(mapNodeLayer(rec.md))===semantic);
            renderedFloorY=Number(floorRec&&floorRec.node&&floorRec.node.position&&floorRec.node.position.y);
        }
        if (!Number.isFinite(renderedFloorY)) {
            renderedFloorY=Number(point.y);
        }
        return {
            spec,targetX,targetY,targetZ,worldX:spec.origin[0]+targetX*spec.cell,worldY:renderedFloorY,worldZ:spec.origin[1]+targetZ*spec.cell
        };
    }
    /** While Click to Place is active, show the exact checker cell that will receive
         *  the selection anchor.  The marker is green when the full selection can move
         *  there and red when its floor span would exceed the available levels. */

    static previewSpatialPlacementAtClientPoint(clientX,clientY) {
        if(!CIFMapRuntime.currentSpatialSelectionRooms().length) {
            CIFMapRuntime.clearSpatialPlacementHover();
            return false;
        }
        const target=CIFMapRuntime.spatialPlacementTargetAtClientPoint(clientX,clientY);
        if(!target) {
            CIFMapRuntime.clearSpatialPlacementHover();
            return false;
        }
        const sceneRooms=(unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        };
        const selected=CIFMapRuntime.currentSpatialSelectionRooms();
        const anchor=sceneRooms[String(selectedSpatialRoomId||'')]||selected[selected.length-1];
        if(!anchor||!selected.length) {
            CIFMapRuntime.clearSpatialPlacementHover();
            return false;
        }
        const from=spatialGridXYZ(anchor),deltaY=target.targetY-from[1];
        const valid=!selected.some(room=> {
            const g=spatialGridXYZ(room);
             return g[1]+deltaY<1||g[1]+deltaY>target.spec.levels.length;
        });
        let mesh=CIFMapPlacement.spatialPlacementHoverMesh;
        if(!mesh||mesh.isDisposed?.()) {
            mesh=BABYLON.MeshBuilder.CreateBox('ifplayer-spatial-placement-hover',{
                size:1
            },babylonScene);
            mesh.isPickable=false;
            mesh.renderingGroupId=3;
            const mat=new BABYLON.StandardMaterial('ifplayer-spatial-placement-hover-material',babylonScene);
            mat.alpha=.34;
            mat.backFaceCulling=false;
            mat.disableLighting=false;
            mat.specularColor=BABYLON.Color3.Black();
            mesh.material=mat;
            mesh.enableEdgesRendering();
            mesh.edgesWidth=3;
            CIFMapPlacement.spatialPlacementHoverMesh=mesh;
        }
        const cell=target.spec.cell;
        mesh.scaling.copyFromFloats(cell*.94,.18,cell*.94);
        mesh.position.copyFromFloats(target.worldX,target.worldY+.05,target.worldZ);
        const c=valid?new BABYLON.Color3(.25,1,.25):new BABYLON.Color3(1,.15,.15);
        mesh.material.diffuseColor=c;
        mesh.material.emissiveColor=c.scale(.45);
        mesh.edgesColor=new BABYLON.Color4(c.r,c.g,c.b,.98);
        mesh.setEnabled(true);
        return valid;
    }
    /** Translate the entire current selection by the anchor-to-click delta.  Grid
         *  coordinates are used deliberately so multi-floor/group structure is preserved. */

    static placeCurrentSpatialSelectionAtClientPoint(clientX,clientY) {
        if (!babylonScene||!mapCanvas||!window.BABYLON) {
            return false;
        }
        const sceneRooms=(unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        };
        const selected=CIFMapRuntime.currentSpatialSelectionRooms();
        const anchor=sceneRooms[String(selectedSpatialRoomId||'')]||selected[selected.length-1];
        if (!anchor||!selected.length) {
            return false;
        }
        const target=CIFMapRuntime.spatialPlacementTargetAtClientPoint(clientX,clientY);
        if (!target) {
            return false;
        }
        const {
            spec,targetX,targetY,targetZ
        }
        =target;
        const from=spatialGridXYZ(anchor),delta=[targetX-from[0],targetY-from[1],targetZ-from[2]];
        const moves=selected.map(room=>({
            room,from:spatialGridXYZ(room)
        }));
        if(moves.some(move=>move.from[1]+delta[1]<1||move.from[1]+delta[1]>spec.levels.length)) {
            setLiveIndicator('Placement would move part of the selection beyond the available floors');
            return false;
        }
        if(typeof CIFWorldStore!=='undefined') CIFWorldStore.beginSpatialUndo(selected.length===1?`Move ${anchor.name||anchor.canonical_room_id||anchor.id}`:`Move ${selected.length} rooms`);
        for(const move of moves) {
            const room=move.room,g=move.from;
            for(let axis=0; axis<3; axis++)setRoomFromGridAxis(room,axis,g[axis]+delta[axis]);
            if (!window.CIFMapPlacement?.CommitRoom) {
                throw new Error('CIF Map placement boundary unavailable');
            }
            CIFMapPlacement.CommitRoom(room);
            applySpatialRoomToBabylon(room,false);
        }
        rebuildSpatialConnections();
        CIFMapRuntime.updateCurrentSelectionBounds();
        CIFMapRuntime.clearSpatialPlacementHover();
        setLiveIndicator(`Placed ${selected.length} room${selected.length===1?'':'s'} at X ${targetX}, Floor ${targetY}, Z ${targetZ}`);
        if (typeof renderRoomBrowser==='function') {
            renderRoomBrowser();
        }
        return true;
    }
    /** Draw a translucent red box to the full checker-square bounds of Current Selection. */

    static CommitRoom(room) {
        if (!window.CIFWorldSpatial?.UpdateRoom) {
            throw new Error('CIF World spatial boundary unavailable');
        }
        const updated = window.CIFWorldSpatial.UpdateRoom(room);
        // The Test room/corridor representation is baked once at project load, but
        // it is a live view of the same authored spatial records. Mutate that resident
        // representation immediately after every Map placement edit.
        window.CITestStoryWorld?.current?.SyncSpatialFromAuthoring?.();
        return updated;
    }

}

window.CIFMapPlacement=CIFMapPlacement;
console.info('[CIF Map] CIFMapPlacement loaded');
