// =============================================================================
// CINTERFORGE IF FILE PURPOSE
// Map transform/floor-authoring ownership: floor transforms, spacing, scale, and authored floor controls.
// =============================================================================
class CIFMapTransformCage {
    static semanticFloorForSpatialRoom(room) {
        if (!room) {
            return NaN;
        }
        const explicit=Number(room.floorY);
        if (Number.isFinite(explicit)) {
            return explicit;
        }
        const remembered=Number(room.__semanticFloor);
        if (Number.isFinite(remembered)) {
            return remembered;
        }
        const world=typeof spatialWorldXYZ==='function'?spatialWorldXYZ(room):null;
        const authoredY=Number(world&&world[1]);
        if (!Number.isFinite(authoredY)) {
            return NaN;
        }
        const levels=[...mapLayerOriginalCenters.keys()].map(Number).filter(Number.isFinite);
        if (!levels.length) {
            return authoredY;
        }
        return levels.reduce((best,v)=>Math.abs(v-authoredY)<Math.abs(best-authoredY)?v:best,levels[0]);
    }

    static mapLayerOffset(layer, factor) {
        const center=mapLayerOriginalCenters.get(Number(layer));
        if (!Number.isFinite(center)) {
            return 0;
        }
        /* Floor Spacing is deliberately simple: one GLOBAL Y scale about the lowest
                   authored floor.  1% means every authored inter-floor distance is 1% of its
                   source value;
                    100% is source spacing;
                    500% is five times source spacing.
                   Per-floor \u0394Y is added only AFTER that global scale. */ const authored=[...mapLayerOriginalCenters.values()].map(Number).filter(Number.isFinite);
        const anchorY=authored.length?Math.min(...authored):center;
        const spacing=Math.max(.01,Math.min(5,Number(factor)||1));
        const scaledCenter=anchorY+(center-anchorY)*spacing;
        return (scaledCenter-center)+CIFMapRuntime.floorOffset(Number(layer));
    }
    /** Resolve a rendered node back to the active story's authoritative semantic floor.
         * Imported glTF layer metadata may predate story overrides, so it is fallback only. */

    static authoritativeLayerForRecord(rec) {
        const md=(rec&&rec.md)|| {
        };
        const active=String(activeGameKey()||'');
        const ids=[md.canonical_room_id,md.room_id,md.id].map(v=>String(v||'').trim()).filter(Boolean);
        const rooms=(unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        };
        for(const [key,room] of Object.entries(rooms)) {
            if (!room) {
                continue;
            }
            const game=String(room.game||'');
            if (!ifplayerFrobozzMode()&&active&&game&&game!==active) {
                continue;
            }
            const roomIds=[String(key),String(room.id||''),String(room.canonical_room_id||'')];
            if(ids.some(id=>roomIds.includes(id)||roomIds.includes(`${active}:${id}`))) {
                const semantic=Number(room.floorY);
                if (Number.isFinite(semantic)) {
                    return semantic;
                }
            }
        }
        return mapNodeLayer(md);
    }
    /** Per-floor \u0394Y is deliberately LOCAL to one floor.
         *
         * Global Floor Spacing establishes the complete vertical stack first.  A floor's
         * authored \u0394Y is then added only to that floor.  It never cascades into floors
         * above or below it.  This keeps the two authoring operations orthogonal:
         *   - Floor Spacing = GLOBAL Y scale for the whole stack.
         *   - Floor \u0394Y      = ONE floor's adjustment after that scale.
         */

    static floorOffset(layer) {
        return Number(mapFloorRelativeOffsets.get(Number(layer)) || 0);
    }
    /* Backward-compatible method name for older callers/tests.  Its semantics are no
           longer cumulative;
               there is intentionally only one per-floor offset model. */

    static cumulativeFloorOffset(layer) {
        return CIFMapRuntime.floorOffset(layer);
    }
    /** Stable authored floor labels are presentation metadata keyed by semantic floor id. */

    static floorDisplayName(layer, ordinal=null) {
        const authored=String(mapFloorNames.get(Number(layer))||'').trim();
        if (authored) {
            return authored;
        }
        const derivedIndex=mapLayerLevels.findIndex(v=>Math.abs(Number(v)-Number(layer))<1e-6);
        const requested=ordinal===null?derivedIndex:Number(ordinal)-1;
        const i=requested>=0?requested:derivedIndex;
        return `Floor ${Math.max(1,i+1)}`;
    }

    static floorMeshesByDisplayName(displayName) {
        const requestedName=String(displayName||'').trim();
        if (!requestedName) {
            return [];
        }
        const matches=[];
        const seen=new Set();
        for (const record of (babylonLayerNodes||[])) {
            const metadata=record?.md||record?.node?.metadata||{};
            if (String(metadata.type||'')!=='section_floor') {
                continue;
            }
            const semanticLayer=Number(metadata.layer);
            if (!Number.isFinite(semanticLayer)) {
                continue;
            }
            if (String(this.floorDisplayName(semanticLayer)||'').trim()!==requestedName) {
                continue;
            }
            const node=record?.node||record;
            if (!node || seen.has(node)) {
                continue;
            }
            seen.add(node);
            matches.push(node);
        }
        return matches;
    }

    static groundFloorMeshes() {
        const explicitlyNamedGround=this.floorMeshesByDisplayName('Ground');
        if (explicitlyNamedGround.length>0) {
            // A shared authored world can contain more than one story-local Ground.
            // World/Test use the first authored Ground as the shared attachment floor.
            return [explicitlyNamedGround[0]];
        }

        // Older authored worlds may predate the explicit Ground name. During that
        // migration window, use the lowest semantic floor without renaming or saving it.
        const semanticFloors=[];
        const seen=new Set();
        for (const record of (babylonLayerNodes||[])) {
            const metadata=record?.md||record?.node?.metadata||{};
            if (String(metadata.type||'')!=='section_floor') {
                continue;
            }
            const semanticLayer=Number(metadata.layer);
            const node=record?.node||record;
            if (!Number.isFinite(semanticLayer) || !node || seen.has(node)) {
                continue;
            }
            seen.add(node);
            semanticFloors.push({semanticLayer,node});
        }
        semanticFloors.sort((left,right)=>left.semanticLayer-right.semanticLayer);
        return semanticFloors.length>0?[semanticFloors[0].node]:[];
    }

    static syncFloorAuthoringControls() {
        const active=mapViewMode==='floor'&&mapLayerFilter!==null;
        if (mapFloorAuthoringControl) {
            mapFloorAuthoringControl.hidden=!active;
        }
        if (!active) {
            return;
        }
        if(mapFloorSelector) {
            const current=String(Number(mapLayerFilter));
            mapFloorSelector.replaceChildren();
            mapLayerLevels.forEach((layer,index)=> {
                const o=document.createElement('option');
                    o.value=String(Number(layer));
                    o.textContent=CIFMapRuntime.floorDisplayName(layer,index+1);
                    mapFloorSelector.appendChild(o);
            });
            mapFloorSelector.value=current;
        }
        if (mapFloorNameInput&&document.activeElement!==mapFloorNameInput) {
            mapFloorNameInput.value=CIFMapRuntime.floorDisplayName(mapLayerFilter,mapLayerLevels.indexOf(Number(mapLayerFilter))+1);
        }
    }

    static setSelectedFloorName(value, explicitLayer=null) {
        const layer=Number(explicitLayer===null?mapLayerFilter:explicitLayer);
        if (!Number.isFinite(layer)) {
            return;
        }
        const name=String(value||'').trim();
        if (name) {
            mapFloorNames.set(layer,name);
        }
        else mapFloorNames.delete(layer);
        CIFMapRuntime.rebuildMapSectionControls();
        CIFMapRuntime.syncFloorAuthoringControls();
        if (typeof renderRoomBrowser==='function') {
            renderRoomBrowser();
        }
        if (window.CIFMapTerrain&&CIFMapTerrain.StoreSettings) {
            CIFMapTerrain.StoreSettings();
        }
        if (typeof markSpatialDirty==='function') {
            markSpatialDirty();
        }
    }

    static floorRoomRecords(layer) {
        return Object.values((unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        }).filter(r=> {
            const semantic=Number(r&&r.floorY);
             return Number.isFinite(semantic)&&Math.abs(semantic-Number(layer))<1e-6;
        });
    }

    static addFloorAboveSelected() {
        /*
         * Floor authoring belongs to the authored floor model, not to the current
         * presentation mode.  The + button used to silently do nothing unless the
         * map happened to be in floor-isolation mode.  That made a valid selected
         * floor impossible to extend after other UI actions changed mapViewMode.
         */
        const selected = Number(mapLayerFilter);
        if (!Number.isFinite(selected)) {
            console.warn('[IFPlayer Floors] cannot add floor: no authored floor is selected');
            return;
        }

        const levels = [...mapLayerLevels]
            .map(Number)
            .filter(Number.isFinite)
            .sort((left, right) => left - right);

        const gaps = [];
        for (let index = 1; index < levels.length; index += 1) {
            const gap = levels[index] - levels[index - 1];
            if (gap > 1e-6) {
                gaps.push(gap);
            }
        }
        gaps.sort((left, right) => left - right);

        const semanticGap = gaps.length
            ? gaps[Math.floor(gaps.length / 2)]
            : 1;

        let layer = selected + semanticGap;
        while (mapLayerLevels.some(value => Math.abs(Number(value) - layer) < 1e-6)) {
            layer += semanticGap;
        }

        /*
         * New floors are authored in the immutable source Y frame, never from the
         * currently spaced/rendered checker. Otherwise presentation spacing would
         * become permanently baked into the authored floor record.
         */
        const selectedAuthoredY = Number(mapLayerOriginalCenters.get(selected));
        const selectedWorldY = Number.isFinite(selectedAuthoredY)
            ? selectedAuthoredY
            : selected;
        const worldY = selectedWorldY + semanticGap;

        mapAuthoredFloors.set(layer, {
            world_y: worldY
        });
        mapFloorNames.set(layer, `Floor ${mapLayerLevels.length + 1}`);

        mapLayerLevels.push(layer);
        mapLayerLevels.sort((left, right) => right - left);

        if (unifiedSpatialScene) {
            unifiedSpatialScene.coordinateSystem = unifiedSpatialScene.coordinateSystem || {};
            unifiedSpatialScene.coordinateSystem.sharedFloorLevels = [...mapLayerLevels];
        }

        CIFMapRuntime.captureMapLayerCenters();
        CIFMapRuntime.rebuildFloorSceneryAfterAuthoring();
        CIFMapRuntime.isolateMapLayerOrdinal(mapLayerLevels.indexOf(layer) + 1);

        if (typeof renderRoomBrowser === 'function') {
            renderRoomBrowser();
        }
        if (window.CIFMapTerrain && CIFMapTerrain.StoreSettings) {
            CIFMapTerrain.StoreSettings();
        }
        if (typeof markSpatialDirty === 'function') {
            markSpatialDirty();
        }

        console.info('[IFPlayer Floors] added authored floor', {
            selectedFloor: selected,
            newFloor: layer,
            worldY
        });
    }

    static removeSelectedFloor() {
        if (mapViewMode!=='floor'||mapLayerFilter===null||mapLayerLevels.length<=1) {
            return;
        }
        const layer=Number(mapLayerFilter),rooms=CIFMapRuntime.floorRoomRecords(layer),ordered=[...mapLayerLevels],index=ordered.indexOf(layer);
        /* Removing an occupied semantic floor must never silently rewrite room coordinates. */ if(rooms.length) {
            window.alert(`${CIFMapRuntime.floorDisplayName(layer,index+1)} contains ${rooms.length} room${rooms.length===1?'':'s'}. Move those rooms to another floor before removing it.`);
            return;
        }
        mapLayerLevels=ordered.filter(v=>Number(v)!==layer);
        if (unifiedSpatialScene) {
            unifiedSpatialScene.coordinateSystem = unifiedSpatialScene.coordinateSystem || {};
            unifiedSpatialScene.coordinateSystem.sharedFloorLevels = [...mapLayerLevels];
        }
        mapAuthoredFloors.delete(layer);
        mapFloorNames.delete(layer);
        mapFloorRelativeOffsets.delete(layer);
        mapFloorRelativeScales.delete(layer);
        CIFMapRuntime.captureMapLayerCenters();
        CIFMapRuntime.rebuildFloorSceneryAfterAuthoring();
        CIFMapRuntime.isolateMapLayerOrdinal(Math.max(1,Math.min(mapLayerLevels.length,index+1)));
        if (typeof renderRoomBrowser==='function') {
            renderRoomBrowser();
        }
        if (window.CIFMapTerrain&&CIFMapTerrain.StoreSettings) {
            CIFMapTerrain.StoreSettings();
        }
        if (typeof markSpatialDirty==='function') {
            markSpatialDirty();
        }
    }

    static rebuildFloorSceneryAfterAuthoring() {
        for(const rec of [...babylonLayerNodes])if(String(rec?.md?.type||'')==='section_floor') {
            try {
                rec.node?.material?.diffuseTexture?.dispose();
                rec.node?.material?.dispose();
                rec.node?.dispose(false,true);
            }catch(_) {
            }
            const i=babylonLayerNodes.indexOf(rec);
            if (i>=0) {
                babylonLayerNodes.splice(i,1);
            }
        }
        CIFMapRuntime.rebuildMapSectionControls();
        CIFMapRuntime.createSectionScenery();
        CIFMapRuntime.captureMapLayerCenters();
        CIFMapRuntime.applyMapLayerSpacingFrame(mapLayerSpacingFactor);
        CIFMapRuntime.applyMapVisibility();
    }

    static syncSelectedFloorOffsetControl() {
        const active = mapViewMode === 'floor' && mapLayerFilter !== null;
        if (mapFloorOffsetControl) {
            mapFloorOffsetControl.hidden = !active;
        }
        if (!active) {
            return;
        }
        const value = Number(mapFloorRelativeOffsets.get(Number(mapLayerFilter)) || 0);
        if (mapFloorOffsetLabel) {
            mapFloorOffsetLabel.textContent = `Floor \u0394Y`;
        }
        if (mapFloorOffsetSlider && document.activeElement !== mapFloorOffsetSlider) {
            mapFloorOffsetSlider.value = String(value);
        }
        if (mapFloorOffsetInput && document.activeElement !== mapFloorOffsetInput) {
            mapFloorOffsetInput.value = value.toFixed(2);
        }
    }

    static setSelectedFloorOffset(value, explicitLayer=null) {
        const layer = Number(explicitLayer===null?mapLayerFilter:explicitLayer);
        if (!Number.isFinite(layer)) {
            return;
        }
        const next = Number(value) || 0;
        if (Math.abs(next) < 1e-9) {
            mapFloorRelativeOffsets.delete(layer);
        }
        else mapFloorRelativeOffsets.set(layer, next);
        CIFMapRuntime.applyMapLayerSpacingFrame(mapLayerSpacingFactor);
        CIFMapRuntime.syncSelectedFloorOffsetControl();
        if (window.CIFMapTerrain && CIFMapTerrain.StoreSettings) {
            CIFMapTerrain.StoreSettings();
        }
        if (typeof markSpatialDirty === 'function') {
            markSpatialDirty();
        }
    }
    /** Shared checkerboard footprint in WHOLE CELLS. X/Z are not scale factors.
         * Every semantic floor uses this same regular lattice footprint. */

    static floorGridCellCounts() {
        const rooms=Object.values((unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        });
        const active=String(activeGameKey()||'');
        let minX=Infinity,maxX=-Infinity,minZ=Infinity,maxZ=-Infinity;
        for(const room of rooms) {
            if (!room) {
                continue;
            }
            if (!ifplayerFrobozzMode()&&active&&room.game&&String(room.game)!==active) {
                continue;
            }
            const g=typeof spatialGridXYZ==='function'?spatialGridXYZ(room):null;
            if (!g) {
                continue;
            }
            const x=Number(g[0]),z=Number(g[2]);
            if (!Number.isFinite(x)||!Number.isFinite(z)) {
                continue;
            }
            minX=Math.min(minX,x);
            maxX=Math.max(maxX,x);
            minZ=Math.min(minZ,z);
            maxZ=Math.max(maxZ,z);
        }
        const defaults={
            x:Number.isFinite(minX)?Math.max(1,Math.round(maxX-minX+3)):4,z:Number.isFinite(minZ)?Math.max(1,Math.round(maxZ-minZ+3)):4
        };
        /* Checkerboard X/Z extent is WORLD state, never floor state.  Every semantic
                   floor shares one footprint and one phase-aligned lattice. */ if(!mapCheckerboardCellCounts||typeof mapCheckerboardCellCounts!=='object')mapCheckerboardCellCounts={
            ...defaults
        };
        return {
            x:Math.max(1,Math.round(Number(mapCheckerboardCellCounts.x)||defaults.x)),z:Math.max(1,Math.round(Number(mapCheckerboardCellCounts.z)||defaults.z))
        };
    }

    static floorXZScale(layer) {
        return CIFMapRuntime.floorGridCellCounts();
    }

    static syncSelectedFloorXZControls() {
        const active=mapViewMode==='floor'&&mapLayerFilter!==null;
        if (mapFloorScaleXControl) {
            mapFloorScaleXControl.hidden=!active;
        }
        if (mapFloorScaleZControl) {
            mapFloorScaleZControl.hidden=!active;
        }
        if (!active) {
            return;
        }
        const v=CIFMapRuntime.floorGridCellCounts();
        if (mapFloorScaleXInput&&document.activeElement!==mapFloorScaleXInput) {
            mapFloorScaleXInput.value=String(v.x);
        }
        if (mapFloorScaleZInput&&document.activeElement!==mapFloorScaleZInput) {
            mapFloorScaleZInput.value=String(v.z);
        }
    }

    static setSelectedFloorXZScale(axis,value) {
        const cells=CIFMapRuntime.floorGridCellCounts();
        cells[axis]=Math.max(1,Math.round(Number(value)||1));
        mapCheckerboardCellCounts={
            x:cells.x,z:cells.z
        };
        CIFMapRuntime.rebuildFloorSceneryAfterAuthoring();
        CIFMapRuntime.syncSelectedFloorXZControls();
        if (window.CIFMapTerrain&&CIFMapTerrain.StoreSettings) {
            CIFMapTerrain.StoreSettings();
        }
        if (typeof markSpatialDirty==='function') {
            markSpatialDirty();
        }
    }

    static applyFloorXZTransforms() {
        /* Grid X/Z authoring changes CHECKER EXTENT ONLY.

                   IMPORTANT: this function must never write room/object X or Z.  The old
                   implementation restored every non-checker node to registerMapLayerNode()'s
                   imported GLTF baseX/baseZ on every Floor Spacing frame.  UnifiedScene had
                   already moved the room roots to their authoritative WorldData X/Z, so that
                   restore split the presentation into two coordinate frames: checkerboards
                   stayed on the UnifiedScene lattice while rooms/castle snapped back toward
                   stale generated-GLTF coordinates.  It also explains why the regression was
                   introduced by otherwise-Y-only spacing work.

                   There is intentionally nothing to transform here.  setSelectedFloorXZScale()
                   rebuilds section_floor geometry at the requested whole-cell extent around
                   the shared spatialGridSpec() lattice;
                    room X/Z is owned only by WorldData. */
    }

    static registerMapLayerNode(node, md) {
        const layer = mapNodeLayer(md);
        /* Registration happens against authored/imported geometry. Never subtract the
                   current spacing setting here: doing so bakes the previous presentation into
                   baseY and creates the non-linear reload/spacing feedback loop. */ let baseY = Number(node && node.position && node.position.y);
        /* Y-spacing is a WORLD-space presentation transform. Room geometry may be
                   parented under imported glTF transforms, so local node.position.y is not a
                   common coordinate system. Capture the authored absolute Y once and always
                   derive spacing/\u0394Y from that immutable value. X/Z are never touched here. */ let baseWorldY = NaN;
        if (node && node.getAbsolutePosition) {
            try {
                node.computeWorldMatrix && node.computeWorldMatrix(true);
                baseWorldY = Number(node.getAbsolutePosition().y);
            } catch (_) {
            }
        }
        if (!Number.isFinite(baseWorldY)) {
            baseWorldY = baseY;
        }
        const baseScaling = node && node.scaling && node.scaling.clone ? node.scaling.clone() : null;
        const baseX = Number(node && node.position && node.position.x);
        const baseZ = Number(node && node.position && node.position.z);
        const authoredFloorCenter = Number(mapLayerOriginalCenters.get(Number(layer)));
        const relativeFloorY = Number.isFinite(authoredFloorCenter) && Number.isFinite(baseWorldY) ? baseWorldY - authoredFloorCenter : NaN;
        return {
            node, md, baseY, baseWorldY, baseX, baseZ, baseScaling, authoredFloorCenter, relativeFloorY
        };
    }

    static captureMapLayerCenters() {
        /* Immutable floor-spacing baseline comes from authored spatial data, never from already-spaced Babylon nodes. */ const samples=new Map(), active=String(activeGameKey()||'');
        for(const room of Object.values((unifiedSpatialScene&&unifiedSpatialScene.rooms)|| {
        })) {
            if (!room) {
                continue;
            }
            if (!ifplayerFrobozzMode()&&active&&room.game&&String(room.game)!==active) {
                continue;
            }
            const semantic=Number(room.floorY), world=typeof spatialWorldXYZ==='function'?spatialWorldXYZ(room):null, y=Number(world&&world[1]);
            const layer=Number.isFinite(semantic)?semantic:y;
            if (!Number.isFinite(layer)||!Number.isFinite(y)) {
                continue;
            }
            if (!samples.has(layer)) {
                samples.set(layer,[]);
            }
            samples.get(layer).push(y);
        }
        mapLayerOriginalCenters=new Map();
        for(const [layer,ys] of samples) {
            const sorted=[...ys].sort((a,b)=>a-b);
            mapLayerOriginalCenters.set(Number(layer),sorted[Math.floor(sorted.length/2)]);
        }
        for(const [layer,meta] of mapAuthoredFloors.entries()) {
            const y=Number(meta&&meta.world_y);
            if (Number.isFinite(y)&&!mapLayerOriginalCenters.has(Number(layer))) {
                mapLayerOriginalCenters.set(Number(layer),y);
            }
        }
        const vals=[...mapLayerOriginalCenters.values()].filter(Number.isFinite);
        mapLayerCenterY=vals.length?Math.min(...vals):0;
        /* Re-baseline EVERY rendered floor member after authoritative room data has
                   been applied.  A floor member owns only its authored offset from that floor's
                   authored Y.  Global Floor Spacing then moves the entire floor as a rigid Y
                   group;
                    individual Floor dY is added afterward.  This is the single vertical
                   model for rooms, checkerboards, labels (which follow rooms), and floor props. */ for(const rec of babylonLayerNodes) {
            if (!rec||!rec.node) {
                continue;
            }
            const layer=CIFMapRuntime.authoritativeLayerForRecord(rec);
            const floorY=Number(mapLayerOriginalCenters.get(Number(layer)));
            if (!Number.isFinite(floorY)) {
                continue;
            }
            try {
                rec.node.computeWorldMatrix&&rec.node.computeWorldMatrix(true);
            }catch(_err) {
            }
            const p=rec.node.getAbsolutePosition?rec.node.getAbsolutePosition():rec.node.position;
            const y=Number(p&&p.y);
            if (!Number.isFinite(y)) {
                continue;
            }
            rec.baseWorldY=y;
            rec.authoredFloorCenter=floorY;
            rec.relativeFloorY=y-floorY;
        }
    }

    static applyMapLayerSpacingFrame(factor) {
        mapLayerSpacingFactor = Math.max(.01, Math.min(5, Number(factor) || 1));
        /* GLOBAL FLOOR SPACING HAS ONE SOURCE OF TRUTH.

                   Rooms are not moved indirectly through whatever Babylon layer records happen
                   to exist.  Every authoritative room in the active story is resolved directly,
                   then placed from its authored world Y plus the presentation offset for its
                   floor.  This makes the operation genuinely global: every room on every floor
                   participates on every frame.

                   Checkerboards use the exact same floor center + offset.  X and Z are never
                   written anywhere in this method.  Per-floor dY is already part of
                   mapLayerOffset(), after the global scale. */ const active = String(activeGameKey() || '');
        const rooms = (unifiedSpatialScene && unifiedSpatialScene.rooms) || {
        };
        const movedNodes = new Set();
        for (const [sceneKey, room] of Object.entries(rooms)) {
            if (!room) {
                continue;
            }
            const game = String(room.game || '');
            if (!ifplayerFrobozzMode() && active && game && game !== active) {
                continue;
            }
            const candidates = [ spatialRoomBabylonKey(room), String(sceneKey || ''), String(room.id || ''), String(room.canonical_room_id || ''), game && room.id ? `${game}:${room.id}` : '', game && room.canonical_room_id ? `${game}:${room.canonical_room_id}` : '' ].filter(Boolean);
            let node = null;
            for (const key of candidates) {
                node = babylonRoomNodes.get(String(key)) || null;
                if (node) {
                    break;
                }
            }
            if (!node || movedNodes.has(node)) {
                continue;
            }
            const authored = spatialWorldXYZ(room);
            const authoredY = Number(authored && authored[1]);
            if (!Number.isFinite(authoredY)) {
                continue;
            }
            /* Most generated single-story rooms (including Dracula) do NOT carry an
                           explicit floorY. Their authored local/world Y is the floor identity.
                           Requiring room.floorY silently excluded those rooms from GLOBAL spacing
                           and was the reason only the handful of overridden rooms moved. Resolve
                           every room onto the authoritative floor lattice instead. */ const layer = CIFMapRuntime.semanticFloorForSpatialRoom(room);
            if (!Number.isFinite(layer)) {
                continue;
            }
            node.computeWorldMatrix && node.computeWorldMatrix(true);
            const before = node.getAbsolutePosition ? node.getAbsolutePosition().clone() : node.position.clone();
            const visualLift = Number(node.metadata && node.metadata.visual_lift) || 0;
            const targetY = authoredY + CIFMapRuntime.mapLayerOffset(layer, mapLayerSpacingFactor) + visualLift;
            const target = before.clone();
            target.y = targetY;
            if (node.setAbsolutePosition) {
                node.setAbsolutePosition(target);
            }
            else node.position.y = targetY;
            node.computeWorldMatrix && node.computeWorldMatrix(true);
            /* Some imported room contents are not children of the procedural room root.
                           Move those by the same WORLD-Y delta so a floor remains a rigid unit. */ const dy = targetY - Number(before.y);
            if (Math.abs(dy) > 1e-9) {
                const owned = babylonUnifiedRoomContents.get(String(sceneKey)) || babylonUnifiedRoomContents.get(String(room.id || '')) || [];
                if (owned.length) {
                    translateSpatialNodes(owned, new BABYLON.Vector3(0, dy, 0));
                }
            }
            movedNodes.add(node);
        }
        /* Checkerboards are the floor itself for editor presentation.  Their Y comes
                   from the same authoritative floor baseline and the same mapLayerOffset(). */ for (const rec of babylonLayerNodes) {
            const md = rec && rec.md || {
            };
            if (String(md.type || '') !== 'section_floor' || !rec.node) {
                continue;
            }
            const layer = Number(mapNodeLayer(md));
            const floorY = Number(mapLayerOriginalCenters.get(layer));
            if (!Number.isFinite(layer) || !Number.isFinite(floorY)) {
                continue;
            }
            rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
            const p = rec.node.getAbsolutePosition ? rec.node.getAbsolutePosition().clone() : rec.node.position.clone();
            p.y = floorY + CIFMapRuntime.mapLayerOffset(layer, mapLayerSpacingFactor) - .05;
            if (rec.node.setAbsolutePosition) {
                rec.node.setAbsolutePosition(p);
            }
            else rec.node.position.y = p.y;
            md.rendered_floor_y = p.y + .05;
        }
        /* Non-room/non-checker floor presentation records still follow their explicit
                   semantic floor, but they cannot become an alternate authority for rooms. */ for (const rec of babylonLayerNodes) {
            const md = rec && rec.md || {
            };
            const type = String(md.type || '');
            if (!rec.node || movedNodes.has(rec.node) || type === 'section_floor' || type === 'connection' || ['agent_floor', 'agent_wall', 'agent_ceiling'].includes(type)) {
                continue;
            }
            const layer = CIFMapRuntime.authoritativeLayerForRecord(rec);
            const floorY = Number(mapLayerOriginalCenters.get(Number(layer)));
            if (!Number.isFinite(Number(layer)) || !Number.isFinite(floorY)) {
                continue;
            }
            let relativeY = Number(rec.relativeFloorY);
            if (!Number.isFinite(relativeY)) {
                relativeY = 0;
            }
            rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
            const p = rec.node.getAbsolutePosition ? rec.node.getAbsolutePosition().clone() : rec.node.position.clone();
            p.y = floorY + CIFMapRuntime.mapLayerOffset(Number(layer), mapLayerSpacingFactor) + relativeY;
            if (rec.node.setAbsolutePosition) {
                rec.node.setAbsolutePosition(p);
            }
            else rec.node.position.y = p.y;
        }
        CIFMapRuntime.applyFloorXZTransforms();
        CIFMapRuntime.syncRoomLabelsToRenderedRooms();
        rebuildSpatialConnections();
        syncCurrentAgentEnclosureToRuntime();
        CIFMapRuntime.updateCurrentSelectionBounds();
    }
    /** Lock each checker plane to the final rendered Y of the rooms on that
         * semantic floor.  Spatial floor identity remains authoritative; Babylon room
         * transforms are authoritative for presentation-space height. */

    static syncSectionFloorsToRenderedRooms() {
        if (!babylonScene || !window.BABYLON || !unifiedSpatialScene || !unifiedSpatialScene.rooms) {
            return;
        }
        /* Floor identity comes from the authoritative spatial room, while physical Y
                   comes from the room node after every Babylon presentation transform.  Do not
                   use imported glTF `layer` metadata as the join key: a generated glTF can carry
                   stale/pre-override layer values even though UnifiedScene has the correct final
                   four-floor layout.  Join each rendered room back to UnifiedScene by canonical
                   room id, then pair that spatial floor with the node's actual rendered Y. */ const activeGame = String(activeGameKey() || '');
        const spatialByCanonical = new Map();
        for (const [key, room] of Object.entries(unifiedSpatialScene.rooms || {
        })) {
            if (!room) {
                continue;
            }
            const game = String(room.game || '');
            if (activeGame && game && game !== activeGame) {
                continue;
            }
            const canonical = String(room.canonical_room_id || '').trim();
            const id = String(room.id || '').trim();
            if (canonical) {
                spatialByCanonical.set(canonical, room);
            }
            if (id) {
                spatialByCanonical.set(id, room);
            }
            spatialByCanonical.set(String(key), room);
            if (activeGame && String(key).startsWith(`${activeGame}:`)) spatialByCanonical.set(String(key).slice(activeGame.length + 1), room);
        }
        const ysByLayer = new Map();
        const sampleCounts = {};
        for (const [roomKey, node] of babylonRoomNodes.entries()) {
            if (!node) {
                continue;
            }
            const md = gltfExtras(node) || {
            };
            const canonical = String(md.canonical_room_id || md.room_id || roomKey || '').trim();
            const candidates = [ canonical, String(roomKey || ''), activeGame && canonical ? `${activeGame}:${canonical}` : '', activeGame && roomKey ? `${activeGame}:${roomKey}` : '' ].filter(Boolean);
            let spatialRoom = null;
            for (const key of candidates) {
                spatialRoom = spatialByCanonical.get(key) || unifiedSpatialScene.rooms[key] || null;
                if (spatialRoom) {
                    break;
                }
            }
            if (!spatialRoom) {
                continue;
            }
            const world = spatialWorldXYZ(spatialRoom);
            const explicitFloor = Number(spatialRoom.floorY);
            const semantic = Number.isFinite(explicitFloor) ? explicitFloor : Number(world && world[1]);
            if (!Number.isFinite(semantic)) {
                continue;
            }
            try {
                node.computeWorldMatrix && node.computeWorldMatrix(true);
                const p = node.getAbsolutePosition ? node.getAbsolutePosition() : node.position;
                const y = Number(p && p.y);
                if (!Number.isFinite(y)) {
                    continue;
                }
                if (!ysByLayer.has(semantic)) {
                    ysByLayer.set(semantic, []);
                }
                ysByLayer.get(semantic).push(y);
            } catch (_err) {
            }
        }
        const resolved = {};
        for (const rec of babylonLayerNodes) {
            const md = rec && rec.md || {
            };
            if (String(md.type || '') !== 'section_floor' || !rec.node || !rec.node.position) {
                continue;
            }
            const layer = Number(mapNodeLayer(md));
            const ys = [...(ysByLayer.get(layer) || [])].sort((a, b) => a - b);
            sampleCounts[String(layer)] = ys.length;
            if (!ys.length) {
                continue;
            }
            /* Median room-root Y makes the plane insensitive to one room with a local
                           visual lift while still following the final presentation-space floor. */ const roomY = ys[Math.floor(ys.length / 2)];
            const y = roomY - .05;
            rec.node.position.y = y;
            md.rendered_floor_y = roomY;
            resolved[String(layer)] = y;
        }
        /* This function runs repeatedly while the map settles. Log only when the
                   resolved checker geometry actually changes;
                    identical diagnostics were
                   flooding every IFPlayer launch without adding information. */ const diagnostic = JSON.stringify({
            resolved, sampleCounts
        });
        if (diagnostic !== CIFMapRuntime.syncSectionFloorsToRenderedRooms._lastDiagnostic) {
            CIFMapRuntime.syncSectionFloorsToRenderedRooms._lastDiagnostic = diagnostic;
            console.info('[if-checker-rendered-y]',{
                resolved, sampleCounts
            });
        }
    }

    static setMapLayerSpacingFactor(target,{
        animate = true, refit = true
    }
    ={
    }) {
        target = Math.max(.01, Math.min(5, Number(target) || 1));
        if (!babylonScene) {
            mapLayerSpacingFactor = target;
            return;
        }
        const start = Number(mapLayerSpacingFactor) || 1;
        if (Math.abs(start - target) < .001) {
            /* IMPORTANT: equality does NOT mean the presentation has already been
                           transformed.  On reload RestoreSettings intentionally restores the
                           saved factor before the Babylon floor nodes exist.  The later call then
                           arrives here with start===target.  The old early-return left every room
                           at 100% authored spacing, which is why a saved 1% looked almost normal.
                           Always apply one authoritative frame, then refresh connections. */ applyMapLayerSpacingFrame(target);
            rebuildSpatialConnections();
            applyMapVisibility();
            syncCurrentAgentEnclosureToRuntime();
            return;
        }
        const token = ++mapLayerSpacingAnimationToken, started = performance.now(), duration = 620;
        /**
                 * Local helper for frame within the enclosing viewer operation.
                 */ const frame = (now) => {
            if (token !== mapLayerSpacingAnimationToken) {
                return;
            }
            const raw = animate ? Math.min(1, (now - started) / duration) : 1, t = easeMapMode(raw);
            applyMapLayerSpacingFrame(start + (target - start) * t);
            if (raw < 1) {
                requestAnimationFrame(frame);
                return;
            }
            /* Arc geometry has already been deformed continuously with the rooms.  Rebuild once at the end so planks/cylinders and all cached movement paths match the final layout too. Floor spacing is geometry-only: it must never alter camera framing or orbit target. */ rebuildSpatialConnections();
            applyMapVisibility();
        };
        requestAnimationFrame(frame);
    }

    static applyMapFloorScaleFrame(scale) {
        mapFloorScale = Math.max(0, Math.min(1, Number(scale) || 0));
        for (const rec of babylonLayerNodes) {
            if (String((rec.md || {
            }).type || '') !== 'section_floor' || !rec.node || !rec.node.scaling) continue;
            const base = rec.baseScaling || new BABYLON.Vector3(1, 1, 1);
            /* The checker lattice is spatial truth, not transition geometry.  Scaling
                           X/Z around the floor center moves every visible checker center away from
                           the fixed room lattice whenever mapFloorScale is between 0 and 1.  Keep
                           checker dimensions/phase invariant and use enabled state for the reveal. */ rec.node.scaling.set(base.x, base.y, base.z);
            if (mapFloorScale > .001) {
                rec.node.setEnabled && rec.node.setEnabled(mapLayerFilter === null || mapNodeLayer(rec.md) === mapLayerFilter);
            }
        }
        if (mapFloorScale <= .001) {
            applyMapVisibility();
        }
    }

    static setMapFloorScale(target,{
        animate = true
    }
    ={
    }) {
        target = Math.max(0, Math.min(1, Number(target) || 0));
        if (!babylonScene) {
            mapFloorScale = target;
            return;
        }
        const start = Number(mapFloorScale);
        if (Math.abs(start - target) < .001) {
            applyMapFloorScaleFrame(target);
            return;
        }
        const token = ++mapFloorAnimationToken, started = performance.now(), duration = 520;
        if (target > 0) {
            mapFloorScale = Math.max(mapFloorScale, .002);
            applyMapVisibility();
        }
        /**
                 * Local helper for frame within the enclosing viewer operation.
                 */ const frame = now => {
            if (token !== mapFloorAnimationToken) {
                return;
            }
            const raw = animate ? Math.min(1, (now - started) / duration) : 1, t = easeMapMode(raw);
            applyMapFloorScaleFrame(start + (target - start) * t);
            if (raw < 1) {
                requestAnimationFrame(frame);
            }
            else applyMapVisibility();
        };
        requestAnimationFrame(frame);
    }

    static syncMapFloorSpacingControl() {
        if (mapFloorSpacingLabel) {
            mapFloorSpacingLabel.textContent = uiString('map_floor_spacing_label','Floor Spacing %');
        }
        if (mapFloorSpacingControl) {
            mapFloorSpacingControl.title = uiString('map_floor_spacing_title','Scale vertical spacing upward between floors');
        }
        const committed = String(Math.round(Math.max(.01, Math.min(5, Number(mapLayerSpacingSetting || 1))) * 100));
        if (mapFloorSpacingSlider && document.activeElement !== mapFloorSpacingSlider) {
            mapFloorSpacingSlider.value = committed;
        }
        /* Numeric text inputs have meaningful intermediate edit states (`2.`,
                   `1.2`, selected text, etc.).  Never let background synchronization
                   overwrite the focused editor;
                       blur/Enter is the commit boundary. */ if (mapFloorSpacingInput && document.activeElement !== mapFloorSpacingInput) mapFloorSpacingInput.value = committed;
    }

    static setMapFloorSpacingSetting(value,{
        animate = true
    }
    ={
    }) {
        const next = Math.max(.01, Math.min(5, (Number(value) || 100) / 100));
        const changed = Math.abs(next - Number(mapLayerSpacingSetting || 1)) > 0.0001;
        mapLayerSpacingSetting = next;
        syncMapFloorSpacingControl();
        if (changed && window.CIFMapTerrain && CIFMapTerrain.IsDracula && CIFMapTerrain.IsDracula()) {
            CIFMapTerrain.MarkAuthoredSettingsDirty();
        }
        if (changed && mapViewMode !== 'agent') setMapLayerSpacingFactor(mapLayerSpacingSetting,{
            animate, refit: true
        });
    }

    static previewMapFloorSpacingCheckerboards(value) {
        if (!babylonScene) {
            return;
        }
        const factor=Math.max(.01,Math.min(5,(Number(value)||100)/100));
        /* Preview and commit MUST execute the same GLOBAL transform.  The old preview
                   moved checkerboards only, which made the slider look correct while dragging
                   and then explode on release when rooms finally took a different path. */ CIFMapRuntime.applyMapLayerSpacingFrame(factor);
        if (mapFloorSpacingInput) {
            mapFloorSpacingInput.value=String(Math.round(factor*100));
        }
    }

}

window.CIFMapTransformCage=CIFMapTransformCage;
console.info('[CIF Map] CIFMapTransformCage loaded');
