/*
 * CINTERFORGE MODULE PURPOSE
 * Rooms-panel presentation, visibility controls, property counts, and room-browser rendering.
 *
 * Extracted from CIFWorldStore without changing method bodies. This split is
 * ownership-only: spatial mechanics, world persistence/data, and room-browser
 * presentation now have separate class owners.
 */

class CIFRoomBrowser {


    /**
     * spatialNumberInput()
     *
     * Implements spatial number input for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @param {*} value Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} onChange Input used by this operation; see method logic for accepted shape/semantics.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static spatialNumberInput(value, onChange) {
        const input = document.createElement('input');
        input.type = 'number';
        input.step = '1';
        input.value = String(Math.round(Number(value || 0)));
        input.className = 'spatial-coordinate';
        input.addEventListener('change', async()=>{ try { const v=Math.round(Number(input.value)||0);
                input.value = String(v);
                await onChange(v);
            } catch(err) { setLiveIndicator(`${uiString('spatial_edit_failed','Spatial edit failed')}: ${err.message||err}`);
            } });
        return input;
    }

    /**
     * roomBrowserVisibilityKey()
     *
     * Implements room browser visibility key for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @param {*} kind Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} id Input used by this operation; see method logic for accepted shape/semantics.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static roomBrowserVisibilityKey(kind, id) { return `${String(kind)}:${String(id)}`;
    }

    /**
     * roomBrowserItemVisible()
     *
     * Implements room browser item visible for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @param {*} kind Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} id Input used by this operation; see method logic for accepted shape/semantics.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static roomBrowserItemVisible(kind, id) { return roomBrowserVisibilityState.get(roomBrowserVisibilityKey(kind,id)) !== false;
    }
    static roomBrowserSetVisible(kind, id, visible) {
        roomBrowserVisibilityState.set(roomBrowserVisibilityKey(kind, id), !!visible);
        applyRoomBrowserVisibility();
    }

    /**
     * roomBrowserEyeButton()
     *
     * Implements room browser eye button for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @param {*} kind Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} id Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} label Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} visible Input used by this operation; see method logic for accepted shape/semantics.
    * @param {*} id Input used by this operation; see method logic for accepted shape/semantics.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static roomBrowserEyeButton(kind, id, label, visible = roomBrowserItemVisible(kind, id)) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'room-browser-eye' + (visible ? '' : ' hidden-item');
        b.textContent = '';
        b.title = `${visible ? 'Hide' : 'Show'} ${label || kind}`;
        b.setAttribute('aria-label', b.title);
        b.addEventListener('click',e=>{e.preventDefault();
            e.stopPropagation();
            roomBrowserSetVisible(kind, id, !roomBrowserItemVisible(kind, id));
            renderRoomBrowser();
        });
        return b;
    }

    /**
     * spatialRoomPassesBrowserVisibility()
     *
     * Implements spatial room passes browser visibility for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @param {*} room Input used by this operation; see method logic for accepted shape/semantics.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static spatialRoomPassesBrowserVisibility(room) {
        if (!room) {
            return true;
        }
        const game=String(room.game||''), floor=spatialGridXYZ(room)[1];
        if (!roomBrowserItemVisible('game', game) || !roomBrowserItemVisible('floor', `${game}:${floor}`) || !roomBrowserItemVisible('room', room.id)) {
            return false;
        }
        for(const gid of (room.groups||[])) if(!roomBrowserItemVisible('group',gid)) return false;
        const allId = allSpatialGroupId(game);
        if (allId && !roomBrowserItemVisible('group', allId)) {
            return false;
        }
        return true;
    }

    /**
     * applyRoomBrowserVisibility()
     *
     * Applies room browser visibility to editable world and spatial data while preserving authoritative runtime data.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static applyRoomBrowserVisibility() {
        if (!ifplayerFrobozzMode() || !unifiedSpatialScene || !babylonScene) {
            return;
        }
        /* Browser visibility is an additional mask, never a replacement for the map
           presentation mask.  In particular, Floor mode must remain authoritative:
           the old code re-enabled every browser-visible room immediately after
           applyMapVisibility() had correctly hidden the other floors. */
        const visibleRooms = new Set();
        for (const room of Object.values(unifiedSpatialScene.rooms || {})) {
            const roomId = String(room.id || '');
            const node = babylonRoomNodes.get(roomId);
            const layer = node ? mapNodeLayer(gltfExtras(node)) : Number(room.__semanticFloor ?? room.floorY);
            const onActiveFloor = mapLayerFilter === null || (Number.isFinite(Number(layer)) && Number(layer) === Number(mapLayerFilter));
            const visible = spatialRoomPassesBrowserVisibility(room) && onActiveFloor;
            if (visible) {
                visibleRooms.add(roomId);
            }
            if (node && node.setEnabled) {
                node.setEnabled(visible);
            }
            for(const content of (babylonUnifiedRoomContents.get(roomId)||[])) content&&content.setEnabled&&content.setEnabled(visible);
        }
        for (const rec of babylonLayerNodes) {
            const md = rec.md || {};
            if (md.type === 'room_label' && md.room_id) {
                const layer=mapNodeLayer(md), onActiveFloor=mapLayerFilter===null || (layer!==null && Number(layer)===Number(mapLayerFilter));
                rec.node && rec.node.setEnabled && rec.node.setEnabled(mapRoomLabelsVisible && onActiveFloor && visibleRooms.has(String(md.room_id)));
            }
        }
        for (const rec of babylonDynamicConnectionNodes) {
            const md=(rec&&rec.metadata)||(rec&&rec.md)||{}, from=String(md.from||md.from_room||''), to=String(md.to||md.to_room||'');
            const fromLayer=Number(md.from_layer), toLayer=Number(md.to_layer);
            const onActiveFloor = mapLayerFilter === null || (Number.isFinite(fromLayer) && Number.isFinite(toLayer) && fromLayer === Number(mapLayerFilter) && toLayer === Number(mapLayerFilter));
            const visible = mapConnectionsVisible && onActiveFloor && visibleRooms.has(from) && visibleRooms.has(to);
            if (rec && rec.setEnabled && from && to) {
                rec.setEnabled(visible);
            }
            else if(rec&&rec.node&&rec.node.setEnabled&&from&&to) rec.node.setEnabled(visible);
            }
        }

    /**
     * panelGroupRowCount()
     *
     * Implements panel group row count for editable world and spatial data; this method is part of the class-owned presentation contract.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @param {*} groups Input used by this operation; see method logic for accepted shape/semantics.
     *
    * @returns {*} The resolved/derived value for this presentation operation.
     */
    static panelGroupRowCount(groups) { return (Array.isArray(groups)?groups:[]).reduce((n,g)=>n+(Array.isArray(g&&g.rows)?g.rows.length:0),0);
    }
    static async refreshPropertyTabCounts() {
        const token=++propertyTabCountRefreshToken, games=ifplayerFrobozzMode()?Object.keys(window.CINTERFORGE_IF_BROWSER_STORIES||{}):[activeGameKey()];
        const totals = { rooms: 0, objects: 0, saves: 0, puzzles: 0, grammar: 0, vocabulary: 0, learnings: 0 };
        try {
            const scene = await loadUnifiedSpatialScene();
            if (scene && scene.rooms) {
                totals.rooms=Object.values(scene.rooms).filter(r=>games.includes(String(r.game||''))).length;
            }
            await Promise.all(games.map(async game=>{
                const base = ifplayerFrobozzMode() ? runtimeBaseForGame(game) : runtimeAssetBase();
                if (!base) {
                    return;
                }
                try {
                    const r = await fetch(window.CINTERFORGE_IF_RESOURCE_ONLY ? `${storyResourceUrl(game, 'ifplayer_panels.json')}?t=${Date.now()}` : `${base}/ui/${encodeURIComponent('ifplayer_panels.json')}?t=${Date.now()}`, { cache: 'no-store' });
                    if (r.ok) {
                        const data = await r.json();
                        for(const key of ['objects','puzzles','grammar']) totals[key]+=panelGroupRowCount(data&&data[key]);
                        const saveGroups = Array.isArray(data && data.saves) ? data.saves : [];
                        const allGroup=saveGroups.find(g=>String(g&&g.key||'')==='all');
                        if (allGroup) {
                            totals.saves += Array.isArray(allGroup.rows) ? allGroup.rows.length : 0;
                        }
                        else {
                            const ids = new Set();
                            for(const g of saveGroups) for(const row of (g&&g.rows)||[]) ids.add(String(row.save_id||row.id||`${row.primary||''}|${row.secondary||''}`));
                            totals.saves += ids.size;
                        }
                    }
                } catch (_) {
                }
                try {
                    const data = window.CINTERFORGE_IF_RESOURCE_ONLY
                        ? await storyResourceJson(game, 'vocabulary.json', { groups: [] })
                        : await (await fetch(`${base}/vocabulary`, { cache: 'no-store' })).json();
                    totals.vocabulary+=(Array.isArray(data.groups)?data.groups:[]).reduce((n,g)=>n+Number(g&&g.count||((g&&g.items)||[]).length||0),0);
                } catch (_) {
                }
                try {
                    const data = window.CINTERFORGE_IF_RESOURCE_ONLY
                        ? await storyResourceJson(game, 'learnings.json', { learnings: [] })
                        : await (await fetch(`${base}/learnings`, { cache: 'no-store' })).json();
                    totals.learnings += Array.isArray(data.rows) ? data.rows.length : Array.isArray(data.learnings) ? data.learnings.length : 0;
                } catch (_) {
                }
            }));
        } catch (_) {
        }
        if (token !== propertyTabCountRefreshToken) {
            return;
        }
        ifQuerySelectorAll('#properties-tabs .property-tab').forEach(button => {
            const key=String(button.dataset.panel||''), base=String(button.dataset.baseLabel||button.textContent||key).replace(/\s*\(\d+\)\s*$/,'').trim();
            button.dataset.baseLabel = base;
            if (key === 'status') {
                button.textContent = base;
            }
            else if(Object.prototype.hasOwnProperty.call(totals,key)) button.textContent=`${base} (${totals[key]})`;
        });
    }

    /**
     * renderRoomBrowser()
     *
     * Renders room browser into the current browser presentation without changing canonical game state.
     *
     * Side effects: Primarily derives world/spatial values from loaded editor data.
     *
    * @returns {Promise<*>} Resolves when the asynchronous operation completes; value is method-specific.
     */
    static async renderRoomBrowser() {
        const renderToken = ++roomBrowserRenderToken;
        const previousList = propertyPanel.querySelector('.room-browser-list');
        const previousDetail = propertyPanel.querySelector('.room-browser-detail');
        if (previousList) {
            roomBrowserScrollState.listTop = previousList.scrollTop;
        }
        if (previousDetail) {
            roomBrowserScrollState.detailTop = previousDetail.scrollTop;
        }
        if (!previousList) {
            propertyPanel.innerHTML = `<div class="panel-heading">${escapeHtml(uiString('room_browser_loading', 'Rooms'))}</div>`;
        }
        const scene = await loadUnifiedSpatialScene();
        if (renderToken !== roomBrowserRenderToken) {
            return;
        }
        if (!scene || !scene.rooms) {
            propertyPanel.innerHTML = `<div class="panel-row-secondary">${escapeHtml(uiString('room_browser_unavailable', 'Unified spatial map unavailable'))}</div>`;
            return;
        }
        const roomSortKey = r => {
            return String(r.name || r.canonical_room_id || '').trim();
        };
        const roomNameCompare = (a, b) => {
            const an = roomSortKey(a);
            const bn = roomSortKey(b);
            const as = /^[A-Za-z0-9]/.test(an) ? 0 : 1;
            const bs = /^[A-Za-z0-9]/.test(bn) ? 0 : 1;
            return as - bs || an.localeCompare(bn, undefined, { numeric: true, sensitivity: 'base' });
        };
        const sceneRooms = Object.values(scene.rooms);
        const allRooms = (ifplayerFrobozzMode() ? sceneRooms : sceneRooms.filter(r => {
            return String(r.game || '') === activeGameKey();
        })).sort((a, b) => {
            return String(a.story || a.game || '').localeCompare(String(b.story || b.game || '')) || roomNameCompare(a, b);
        });
        if (!allRooms.length) {
            return;
        }
        if (selectedSpatialGroupId && !(scene.groups || {})[selectedSpatialGroupId]) {
            selectedSpatialGroupId = '';
        }
        if (!selectedSpatialGroupId && (!selectedSpatialRoomId || !scene.rooms[selectedSpatialRoomId])) {
            const first = allRooms.find(r => {
                return String(r.game || '') === activeGameKey();
            }) || allRooms[0];
            selectedSpatialRoomId = first.id;
        }
        if (!currentSpatialSelectionIds.size && selectedSpatialRoomId) {
            currentSpatialSelectionIds.add(selectedSpatialRoomId);
        }
        for (const id of [...currentSpatialSelectionIds]) {
            if (!scene.rooms[id]) {
                currentSpatialSelectionIds.delete(id);
            }
        }
        if (!currentSpatialSelectionIds.size && selectedSpatialRoomId) {
            currentSpatialSelectionIds.add(selectedSpatialRoomId);
        }
        const room = selectedSpatialRoomId ? scene.rooms[selectedSpatialRoomId] : null;
        if (room && room.game) {
            try {
                await loadWorldDataForGame(room.game);
            }
            catch (_err) {
            }
        }
        if (renderToken !== roomBrowserRenderToken) {
            return;
        }
        propertyPanel.innerHTML = '';
        const layout = document.createElement('div');
        layout.className = 'room-browser-layout';
        const list = document.createElement('div');
        list.className = 'room-browser-list';
        const visibleGames = [...new Set(allRooms.map(r => {
                return String(r.game || '');
            }).filter(Boolean))];
        const storyOrder = visibleGames.map(game => {
            return [game, String(scene.games && scene.games[game] && scene.games[game].title || activeGameStory(game) || game)];
        });
        // Rooms is a browser over an already-loaded world. Do not re-derive the
        // complete grid for every room/collision comparison. The previous path
        // called spatialGridSpec() inside spatialGridXYZ() from an N-by-N collision
        // scan, which made opening Rooms approach O(N^3) for large/all scenes.
        // Derive the grid once for this render and index occupancy in one pass.
        const roomGridSpec = spatialGridSpec();
        const roomGridById = new Map();
        const roomGridOccupancy = new Map();
        for (const r of allRooms) {
            const grid = spatialGridXYZ(r, roomGridSpec);
            roomGridById.set(String(r.id), grid);
            const key = grid.join(':');
            if (!roomGridOccupancy.has(key)) {
                roomGridOccupancy.set(key, []);
            }
            roomGridOccupancy.get(key).push(r);
        }
        const roomGrid = r => {
            return roomGridById.get(String(r && r.id || '')) || spatialGridXYZ(r, roomGridSpec);
        };
        const roomCollisions = r => {
            return (roomGridOccupancy.get(roomGrid(r).join(':')) || []).filter(other => {
                return String(other.id) !== String(r.id);
            });
        };
        const collisionIds = new Set();
        for (const bucket of roomGridOccupancy.values()) {
            if (bucket.length > 1) {
                for (const r of bucket) {
                    collisionIds.add(String(r.id));
                }
            }
        }
        const spatialGroupIdAtClientPoint = (x, y) => {
            const px = Number(x);
            const py = Number(y);
            if (!Number.isFinite(px) || !Number.isFinite(py) || px < 0 || py < 0) {
                return '';
            }
            const node = document.elementFromPoint(px, py);
            const target = node && typeof node.closest === 'function' ? node.closest('[data-spatial-user-group-id]') : null;
            return target ? String(target.dataset.spatialUserGroupId || '') : '';
        };
        const bindSpatialDrag = (element, payloadFactory) => {
            if (!element) {
                return;
            }
            element.draggable = true;
            element.classList.add('spatial-drag-source');
            element.addEventListener('dragstart', e => {
                const payload = typeof payloadFactory === 'function' ? payloadFactory() : payloadFactory;
                if (!payload || !Array.isArray(payload.roomIds) || !payload.roomIds.length) {
                    e.preventDefault();
                    return;
                }
                window.CINTERFORGE_IF_SPATIAL_DRAG_HANDLED = false;
                window.CINTERFORGE_IF_SPATIAL_DRAG_TARGET_ID = '';
                window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_VALID_TARGET_ID = '';
                window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_X = Number(e.clientX) || 0;
                window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_Y = Number(e.clientY) || 0;
                CIFWorldEditorSpatial.setSpatialDragPayload(e, payload);
                console.error('[IFPlayer DnD] dragstart', payload);
                element.classList.add('spatial-dragging');
                e.stopPropagation();
            });
            // Safari reliably emits drag motion even in cases where it later omits
            // drop. Track the physical pointer and resolve the target ourselves.
            element.addEventListener('drag', e => {
                if (Number.isFinite(e.clientX) && Number.isFinite(e.clientY) && (e.clientX !== 0 || e.clientY !== 0)) {
                    window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_X = e.clientX;
                    window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_Y = e.clientY;
                    const hit = spatialGroupIdAtClientPoint(e.clientX, e.clientY);
                    if (hit) {
                        window.CINTERFORGE_IF_SPATIAL_DRAG_TARGET_ID = hit;
                        window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_VALID_TARGET_ID = hit;
                    }
                }
            });
            element.addEventListener('dragend', () => { element.classList.remove('spatial-dragging'); });
        };
        const bindUserGroupDrop = (element, group) => {
            if (!element || !CIFWorldEditorSpatial.isUserSpatialGroup(group)) {
                return;
            }
            element.classList.add('spatial-drop-target');
            element.dataset.spatialUserGroupId = String(group.id || '');
            const accept = e => {
                const payload = CIFWorldEditorSpatial.spatialDragPayload(e);
                if (!payload) {
                    return;
                }
                const id = String(group.id || '');
                window.CINTERFORGE_IF_SPATIAL_DRAG_TARGET_ID = id;
                window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_VALID_TARGET_ID = id;
                if (Number.isFinite(e.clientX) && Number.isFinite(e.clientY)) {
                    window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_X = e.clientX;
                    window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_Y = e.clientY;
                }
                e.preventDefault();
                e.stopPropagation();
                element.classList.add('spatial-drag-over');
                if (e.dataTransfer) {
                    e.dataTransfer.dropEffect = (String(payload.kind || '') === 'user-group' && String(payload.groupId || '') !== id) ? 'move' : 'copy';
                }
                console.error(`[IFPlayer DnD] accepted dragover target=${id} targetName=${String(group.name || '')} effect=${String(e.dataTransfer && e.dataTransfer.dropEffect || '')} rooms=${JSON.stringify(payload.roomIds || [])} kind=${String(payload.kind || '')} sourceGroup=${String(payload.groupId || '')}`);
            };
            element.addEventListener('dragenter', accept, true);
            element.addEventListener('dragover', accept, true);
            element.addEventListener('dragleave', e => {
                const related = e.relatedTarget;
                if (!related || !element.contains(related)) {
                    element.classList.remove('spatial-drag-over');
                }
            }, true);
            element.addEventListener('drop', e => {
                const payload = CIFWorldEditorSpatial.spatialDragPayload(e);
                if (!payload) {
                    return;
                }
                e.preventDefault();
                e.stopPropagation();
                element.classList.remove('spatial-drag-over');
                console.error('[IFPlayer DnD] native drop', { targetGroupId: String(group.id || ''), roomIds: payload.roomIds });
                CIFWorldEditorSpatial.commitSpatialGroupDrop(String(group.id || ''), e);
            }, true);
        };
        if (!window.CINTERFORGE_IF_SPATIAL_DROP_BRIDGE) {
            const targetForEvent = e => {
                const node = e && e.target;
                return node && typeof node.closest === 'function' ? node.closest('[data-spatial-user-group-id]') : null;
            };
            document.addEventListener('dragover', e => {
                const target = targetForEvent(e);
                const payload = CIFWorldEditorSpatial.spatialDragPayload(e);
                document.querySelectorAll('.spatial-drop-target.spatial-drag-over').forEach(el => {
                    return el.classList.remove('spatial-drag-over');
                });
                if (!target || !payload) {
                    window.CINTERFORGE_IF_SPATIAL_DRAG_TARGET_ID = '';
                    return;
                }
                const groupId = String(target.dataset.spatialUserGroupId || '');
                const group = unifiedSpatialScene && unifiedSpatialScene.groups && unifiedSpatialScene.groups[groupId];
                if (!CIFWorldEditorSpatial.isUserSpatialGroup(group)) {
                    window.CINTERFORGE_IF_SPATIAL_DRAG_TARGET_ID = '';
                    return;
                }
                window.CINTERFORGE_IF_SPATIAL_DRAG_TARGET_ID = groupId;
                window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_VALID_TARGET_ID = groupId;
                e.preventDefault();
                e.stopPropagation();
                if (e.dataTransfer) {
                    e.dataTransfer.dropEffect = (String(payload.kind || '') === 'user-group' && String(payload.groupId || '') !== groupId) ? 'move' : 'copy';
                }
                target.classList.add('spatial-drag-over');
            }, true);
            document.addEventListener('drop', e => {
                const target = targetForEvent(e);
                const groupId = target ? String(target.dataset.spatialUserGroupId || '') : String(window.CINTERFORGE_IF_SPATIAL_DRAG_TARGET_ID || '');
                if (!groupId || !CIFWorldEditorSpatial.spatialDragPayload(e)) {
                    return;
                }
                e.preventDefault();
                e.stopPropagation();
                document.querySelectorAll('.spatial-drop-target.spatial-drag-over').forEach(el => {
                    return el.classList.remove('spatial-drag-over');
                });
                CIFWorldEditorSpatial.commitSpatialGroupDrop(groupId, e);
            }, true);
            // Safari can show the native '+' copy cursor (dragover accepted) and
            // still omit drop. Once a user-group has been accepted, native
            // dragend is the mouse-button release we care about. Commit the last
            // accepted target there if no drop handler already committed it.
            document.addEventListener('dragend', e => {
                const targetId = String(window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_VALID_TARGET_ID || window.CINTERFORGE_IF_SPATIAL_DRAG_TARGET_ID || '');
                console.error(`[IFPlayer DnD] dragend target=${targetId} handled=${!!window.CINTERFORGE_IF_SPATIAL_DRAG_HANDLED} payload=${JSON.stringify(window.CINTERFORGE_IF_SPATIAL_DRAG || null)}`);
                if (!window.CINTERFORGE_IF_SPATIAL_DRAG_HANDLED && targetId && window.CINTERFORGE_IF_SPATIAL_DRAG) {
                    console.error('[IFPlayer DnD] dragend fallback commit', { targetGroupId: targetId });
                    CIFWorldEditorSpatial.commitSpatialGroupDrop(targetId, e);
                }
                document.querySelectorAll('.spatial-drop-target.spatial-drag-over').forEach(el => {
                    return el.classList.remove('spatial-drag-over');
                });
                window.CINTERFORGE_IF_SPATIAL_DRAG = null;
                window.CINTERFORGE_IF_SPATIAL_DRAG_TARGET_ID = '';
                window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_VALID_TARGET_ID = '';
                window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_X = 0;
                window.CINTERFORGE_IF_SPATIAL_DRAG_LAST_Y = 0;
            }, true);
            window.CINTERFORGE_IF_SPATIAL_DROP_BRIDGE = true;
        }
        const makeRoomButton = (r, dragSource = { kind: 'room' }) => {
            /* A room object can survive an async WorldData refresh while scene.rooms is
             * replaced/reconciled underneath the browser.  Never use the mutable room.id
             * from that captured object as the browser identity: Inform object numbers can
             * be reassigned by a fresh compile, and a stale object can then select whichever
             * current room happens to own that number.  Capture the authoritative scene-map
             * key for this exact row instead. */
            const roomSceneEntry = Object.entries(scene.rooms || {}).find(([, candidate]) => candidate === r);
            const roomSceneId = String(roomSceneEntry?.[0] || r.id || '');
            const row = document.createElement('div');
            row.className = 'room-browser-tree-row room-browser-room-row';
            row.appendChild(roomBrowserEyeButton('room', roomSceneId, r.name || r.canonical_room_id));
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'room-browser-room' + (roomSceneId === selectedSpatialRoomId && !selectedSpatialGroupId ? ' active' : '') + (currentSpatialSelectionIds.has(roomSceneId) ? ' current-selection' : '') + (collisionIds.has(roomSceneId) ? ' spatial-collision' : '');
            b.textContent = r.name || r.canonical_room_id;
            b.title = r.canonical_room_id || '';
            b.addEventListener('click', async (e) => {
                selectedSpatialGroupId = '';
                selectedSpatialFloorKey = '';
                const clickedRoomId = roomSceneId;

                if (typeof CIFMapRuntime !== 'undefined') {
                    CIFMapRuntime.setCurrentSpatialSelection(clickedRoomId, { additive: !!e.shiftKey });
                }
                else {
                    if (!e.shiftKey) {
                        currentSpatialSelectionIds.clear();
                    }
                    currentSpatialSelectionIds.add(clickedRoomId);
                }

                /* The room row itself owns the property-panel anchor.  Current Selection
                 * may contain several rooms, but clicking a specific row must always make
                 * that exact canonical room the editor/property target.  Previously the
                 * anchor could remain on the prior room (for example West Gallery) while
                 * the newly clicked room was visibly highlighted in the browser. */
                selectedSpatialRoomId = clickedRoomId;

                if (ifplayerFrobozzMode() && r.game !== activeGameKey()) {
                    await switchUnifiedGame(r.game);
                    selectedSpatialRoomId = clickedRoomId;
                }

                renderRoomBrowser();
            });
            row.appendChild(b);
            bindSpatialDrag(row, () => {
                return ({ kind: String(dragSource.kind || 'room'), groupId: String(dragSource.groupId || ''), roomIds: [roomSceneId] });
            });
            return row;
        };
        const makeSelectionAffordance = (rooms, label = 'Select all rooms') => {
            const ids = (rooms || []).map(r => {
                return String(r && r.id || r);
            }).filter(Boolean);
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'room-browser-selection-target';
            b.textContent = '+';
            b.setAttribute('aria-label', label);
            b.title = `${label}; Shift-click to add to the current selection.`;
            b.addEventListener('click', async (e) => {
                e.preventDefault();
                e.stopPropagation();
                if (!ids.length) {
                    return;
                }
                if (typeof CIFMapRuntime !== 'undefined' && CIFMapRuntime.setCurrentSpatialSelectionIds) {
                    CIFMapRuntime.setCurrentSpatialSelectionIds(ids, { additive: !!e.shiftKey });
                }
                else {
                    if (!e.shiftKey) {
                        currentSpatialSelectionIds.clear();
                    }
                    ids.forEach(id => {
                        return currentSpatialSelectionIds.add(id);
                    });
                    if (!selectedSpatialRoomId || !currentSpatialSelectionIds.has(selectedSpatialRoomId)) {
                        selectedSpatialRoomId = ids[ids.length - 1];
                    }
                    selectedSpatialGroupId = '';
                }
                const first = scene.rooms[ids[0]];
                if (ifplayerFrobozzMode() && first && first.game !== activeGameKey()) {
                    await switchUnifiedGame(first.game);
                }
                renderRoomBrowser();
            });
            return b;
        };
        const selectionBox = document.createElement('div');
        selectionBox.className = 'room-browser-group-index current-selection-group';
        const selectionRow = document.createElement('div');
        selectionRow.className = 'room-browser-group-row';
        const selectionDisclosure = document.createElement('button');
        selectionDisclosure.type = 'button';
        selectionDisclosure.className = 'room-browser-group-disclosure';
        selectionDisclosure.textContent = '\u25be';
        selectionDisclosure.title = 'Expand/collapse Current Selection';
        const selectionLabel = document.createElement('button');
        selectionLabel.type = 'button';
        selectionLabel.className = 'room-browser-group-select active';
        selectionLabel.textContent = `Current Selection (${currentSpatialSelectionIds.size})`;
        selectionLabel.title = 'Permanent selection; Shift-click rooms in the map or list to add/remove.';
        const selectionMembers = document.createElement('div');
        selectionMembers.className = 'room-browser-subgroup-list room-browser-group-members';
        let currentSelectionOpen = true;
        selectionDisclosure.addEventListener('click', e => {
            e.preventDefault();
            e.stopPropagation();
            currentSelectionOpen = !currentSelectionOpen;
            selectionMembers.classList.toggle('collapsed', !currentSelectionOpen);
            selectionDisclosure.textContent = currentSelectionOpen ? '\u25be' : '\u25b8';
        });
        for (const r of allRooms.filter(r => {
            return currentSpatialSelectionIds.has(r.id);
        }).sort(roomNameCompare)) {
            selectionMembers.appendChild(makeRoomButton(r));
        }
        selectionRow.append(selectionDisclosure, selectionLabel);
        selectionBox.append(selectionRow, selectionMembers);
        bindSpatialDrag(selectionRow, () => {
            return ({ kind: 'selection', roomIds: [...currentSpatialSelectionIds].map(String) });
        });
        list.appendChild(selectionBox);
        for (const [game, label] of storyOrder) {
            const rows = allRooms.filter(r => {
                return r.game === game;
            }).sort(roomNameCompare);
            const details = roomBrowserBindDetails(document.createElement('details'), `game:${game}`, true);
            details.className = 'room-browser-game';
            const summary = document.createElement('summary');
            summary.style.setProperty('--room-browser-game-color', unifiedGameColor(game));
            summary.append(roomBrowserEyeButton('game', game, label), document.createTextNode(`${label} (${rows.length})`));
            details.appendChild(summary);
            const body = document.createElement('div');
            body.className = 'room-browser-game-list';
            const floors = roomBrowserBindDetails(document.createElement('details'), `floors:${game}`, false);
            floors.className = 'room-browser-subgroup room-browser-floors';
            /* Floor browser, toolbar and checkerboards MUST use the same semantic
               floor identity.  roomGrid(r)[1] is only a 1-based EDITOR GRID ORDINAL;
               mapLayerLevels contains authored semantic floor keys/world-Y values.
               Mixing those two domains produced duplicate empty floors (1..4 plus
               0/-48/-96/-144 in Dracula) and made a single floor appear twice. */
            const floorMap = new Map();
            for (const r of rows) {
                let f = (typeof CIFMapRuntime !== 'undefined' && CIFMapRuntime.semanticFloorForSpatialRoom) ? CIFMapRuntime.semanticFloorForSpatialRoom(r) : Number(r && r.__semanticFloor);
                if (!Number.isFinite(Number(f))) {
                    const world = spatialWorldXYZ(r);
                    f = Number(world && world[1]);
                }
                f = Number(f);
                if (!Number.isFinite(f)) {
                    continue;
                }
                if (!floorMap.has(f)) {
                    floorMap.set(f, []);
                }
                floorMap.get(f).push(r);
            }
            /* Floor is a first-class world record, not a by-product of having rooms.
               In a single-story editor the map's authored floor list is the same floor
               model used by the toolbar, checkerboards and browser.  Seed empty floors
               here so New Floor appears immediately even before a room is assigned. */
            if (!ifplayerFrobozzMode() && String(game) === String(activeGameKey()) && typeof mapLayerLevels !== 'undefined') {
                for (const layer of mapLayerLevels) {
                    const f = Number(layer);
                    if (Number.isFinite(f) && !floorMap.has(f)) {
                        floorMap.set(f, []);
                    }
                }
            }
            const fs = document.createElement('summary');
            fs.append(document.createTextNode(`${uiString('floors_label', 'Floors')} (${floorMap.size})`));
            floors.appendChild(fs);
            for (const [floorNumber, frooms] of [...floorMap.entries()].sort((a, b) => {
                return a[0] - b[0];
            })) {
                /* A floor behaves exactly like a Group: disclosure and selection are
                   separate controls.  Native <details>/<summary> made the whole summary
                   a disclosure target in Safari even when the label button stopped
                   propagation, so floors use an explicit row/body instead. */
                const floorContainer = document.createElement('div');
                floorContainer.className = 'room-browser-floor room-browser-group-index';
                const floorRow = document.createElement('div');
                floorRow.className = 'room-browser-group-row';
                const floorOpenKey = `floor-members:${game}:${floorNumber}`;
                let floorOpen = !!roomBrowserGroupOpenState.get(floorOpenKey);
                const floorDisclosure = document.createElement('button');
                floorDisclosure.type = 'button';
                floorDisclosure.className = 'room-browser-group-disclosure';
                floorDisclosure.textContent = floorOpen ? '\u25be' : '\u25b8';
                floorDisclosure.title = `Expand/collapse Floor ${floorNumber}`;
                const semanticLayer = Number(floorNumber);
                const floorKey = `${game}:${semanticLayer}`;
                const floorLabel = document.createElement('button');
                floorLabel.type = 'button';
                floorLabel.className = 'room-browser-group-select';
                if (selectedSpatialFloorKey === floorKey) {
                    floorLabel.classList.add('active');
                }

                const floorIndex = mapLayerLevels.findIndex((level) => {
                    return Math.abs(Number(level) - Number(semanticLayer)) < 1e-6;
                });
                const displayedFloorNumber = floorIndex + 1;

                let floorName = `Floor ${floorNumber}`;
                if (typeof CIFMapRuntime !== 'undefined' && CIFMapRuntime.floorDisplayName) {
                    floorName = CIFMapRuntime.floorDisplayName(
                        semanticLayer,
                        displayedFloorNumber
                    );
                }

                floorLabel.textContent = `${floorName} (${frooms.length})`;
                floorLabel.title = `Select this floor; only the arrow expands/collapses its rooms.`;
                floorLabel.addEventListener('click', async (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    /* A Floor is an authored world construct, not shorthand for a
                       multi-room selection. Selecting its label must not flood Current
                       Selection or make the room editor operate on every member. */
                    const clearingFloorSelection = selectedSpatialFloorKey === floorKey;
                    selectedSpatialGroupId = '';
                    selectedSpatialFloorKey = clearingFloorSelection ? '' : floorKey;
                    if (window.currentSpatialSelectionIds) {
                        window.currentSpatialSelectionIds.clear();
                    }
                    selectedSpatialRoomId = '';
                    if (typeof CIFMapRuntime !== 'undefined') {
                        CIFMapRuntime.refreshRoomLabelSelectionStates?.();
                        CIFMapRuntime.refreshMapConnectionSelectionStates?.();
                        CIFMapRuntime.updateCurrentSelectionBounds?.();
                    }
                    if (ifplayerFrobozzMode() && game !== activeGameKey()) {
                        await switchUnifiedGame(game);
                    }
                    if (typeof CIFMapRuntime !== 'undefined') {
                        /* World-browser Floor labels are SELECTION, not navigation.
                           Keep the complete 3D world present, preserve camera and cut
                           plane, and let map presentation emphasize this floor while
                           leaving every other floor visible/translucent. */
                        mapViewMode = 'chess';
                        mapLayerFilter = null;
                        mapCheckerboardsVisible = true;
                        CIFMapRuntime.applyMapVisibility?.();
                        CIFMapRuntime.updateCurrentSelectionBounds?.();
                        CIFMapRuntime.syncFloorAuthoringControls?.();
                        CIFMapRuntime.syncSelectedFloorOffsetControl?.();
                        CIFMapRuntime.syncSelectedFloorXZControls?.();
                    }
                    renderRoomBrowser();
                });
                const floorMembers = document.createElement('div');
                floorMembers.className = 'room-browser-subgroup-list room-browser-group-members';
                floorMembers.classList.toggle('collapsed', !floorOpen);
                for (const r of frooms.sort(roomNameCompare)) {
                    floorMembers.appendChild(makeRoomButton(r, { kind: 'floor' }));
                }
                floorDisclosure.addEventListener('click', e => {
                    e.preventDefault();
                    e.stopPropagation();
                    floorOpen = !floorOpen;
                    roomBrowserGroupOpenState.set(floorOpenKey, floorOpen);
                    if (typeof persistRoomBrowserUiState === 'function') {
                        persistRoomBrowserUiState();
                    }
                    floorMembers.classList.toggle('collapsed', !floorOpen);
                    floorDisclosure.textContent = floorOpen ? '\u25be' : '\u25b8';
                });
                floorRow.append(roomBrowserEyeButton('floor', `${game}:${floorNumber}`, `Floor ${floorNumber}`), floorDisclosure, floorLabel);
                bindSpatialDrag(floorRow, () => {
                    return ({ kind: 'floor', game, floor: floorNumber, roomIds: frooms.map(r => {
                            return String(r.id);
                        }) });
                });
                floorContainer.append(floorRow, floorMembers);
                floors.appendChild(floorContainer);
            }
            const allId = allSpatialGroupId(game);
            const gameGroups = Object.values(scene.groups || {}).filter(g => {
                return String(g.game || '') === game;
            }).sort((a, b) => {
                return (a.id === allId ? -1 : b.id === allId ? 1 : 0) || String(a.name || '').localeCompare(String(b.name || ''), undefined, { numeric: true, sensitivity: 'base' });
            });
            const groupsDetails = roomBrowserBindDetails(document.createElement('details'), `groups:${game}`, false);
            groupsDetails.className = 'room-browser-subgroup room-browser-groups';
            const groupsSummary = document.createElement('summary');
            groupsSummary.textContent = `${uiString('groups_label', 'Groups')} (${gameGroups.length})`;
            groupsDetails.appendChild(groupsSummary);
            const groupsBody = document.createElement('div');
            groupsBody.className = 'room-browser-groups-index-body';
            const addGroup = document.createElement('button');
            addGroup.type = 'button';
            addGroup.className = 'room-browser-add-group';
            addGroup.textContent = uiString('new_group_button', '+ Group');
            addGroup.addEventListener('click', async (e) => {
                e.preventDefault();
                e.stopPropagation();
                const selectedIds = [...currentSpatialSelectionIds].map(String).filter(id => {
                    return scene.rooms[id] && String(scene.rooms[id].game || '') === game;
                });
                const request = await CIFWorldEditorSpatial.requestSpatialGroupCreation(selectedIds.length);
                if (!request) {
                    return;
                }
                try {
                    CIFWorldEditorSpatial.beginSpatialUndo(`Create group ${request.name}`);
                    const group = await createSpatialGroup(request.name, game);
                    scene.groups = scene.groups || {};
                    scene.groups[group.id] = group;
                    if (request.includeSelection) {
                        for (const id of selectedIds) {
                            const room = scene.rooms[id];
                            room.groups = Array.isArray(room.groups) ? room.groups : [];
                            if (!room.groups.includes(group.id)) {
                                room.groups.push(group.id);
                            }
                        }
                    }
                    selectedSpatialGroupId = group.id;
                    selectedSpatialFloorKey = '';
                    selectedSpatialRoomId = '';
                    markSpatialDirty();
                    renderRoomBrowser();
                }
                catch (err) {
                    setLiveIndicator(`${uiString('spatial_edit_failed', 'Spatial edit failed')}: ${err.message || err}`);
                }
            });
            groupsBody.appendChild(addGroup);
            for (const group of gameGroups) {
                const members = (isAllSpatialGroup(group) ? rows : rows.filter(r => {
                    return (r.groups || []).includes(group.id);
                })).sort(roomNameCompare);
                const gbox = document.createElement('div');
                gbox.className = 'room-browser-group-index';
                const grow = document.createElement('div');
                grow.className = 'room-browser-group-row';
                const eye = roomBrowserEyeButton('group', group.id, group.name || group.id);
                const disclosure = document.createElement('button');
                disclosure.type = 'button';
                disclosure.className = 'room-browser-group-disclosure';
                disclosure.textContent = '\u25b8';
                disclosure.title = uiString('expand_group_title', 'Expand/collapse group rooms');
                const gb = document.createElement('button');
                gb.type = 'button';
                gb.className = 'room-browser-group-select' + (selectedSpatialGroupId === group.id ? ' active' : '');
                gb.textContent = `${group.name || group.id} (${members.length})`;
                gb.addEventListener('click', async () => {
                    selectedSpatialGroupId = group.id;
                    if (ifplayerFrobozzMode() && group.game && group.game !== activeGameKey()) {
                        await switchUnifiedGame(group.game);
                    }
                    selectedSpatialGroupId = group.id;
                    renderRoomBrowser();
                });
                const selectGroup = makeSelectionAffordance(members, `Select ${group.name || group.id}`);
                const sourceKind = CIFWorldEditorSpatial.isUserSpatialGroup(group) ? 'user-group' : 'group';
                const gl = document.createElement('div');
                gl.className = 'room-browser-subgroup-list room-browser-group-members';
                const groupOpenKey = `group-members:${game}:${group.id}`;
                let groupMembersOpen = !!roomBrowserGroupOpenState.get(groupOpenKey);
                gl.classList.toggle('collapsed', !groupMembersOpen);
                disclosure.textContent = groupMembersOpen ? '\u25be' : '\u25b8';
                for (const r of members) {
                    gl.appendChild(makeRoomButton(r, { kind: sourceKind, groupId: group.id }));
                }
                bindSpatialDrag(grow, () => {
                    return ({ kind: sourceKind, groupId: String(group.id), roomIds: members.map(r => {
                            return String(r.id);
                        }) });
                });
                bindUserGroupDrop(gbox, group);
                bindUserGroupDrop(grow, group);
                bindUserGroupDrop(gl, group);
                disclosure.addEventListener('click', e => {
                    e.preventDefault();
                    e.stopPropagation();
                    groupMembersOpen = !groupMembersOpen;
                    roomBrowserGroupOpenState.set(groupOpenKey, groupMembersOpen);
                    if (typeof persistRoomBrowserUiState === 'function') {
                        persistRoomBrowserUiState();
                    }
                    gl.classList.toggle('collapsed', !groupMembersOpen);
                    disclosure.textContent = groupMembersOpen ? '\u25be' : '\u25b8';
                });
                grow.append(eye, selectGroup, disclosure, gb);
                gbox.append(grow, gl);
                groupsBody.appendChild(gbox);
            }
            groupsDetails.appendChild(groupsBody);
            body.appendChild(groupsDetails);
            body.appendChild(floors);
            details.appendChild(body);
            list.appendChild(details);
        }
        layout.appendChild(list);
        const detail = document.createElement('div');
        detail.className = 'room-browser-detail';
        const selectedGroup = selectedSpatialGroupId ? (scene.groups || {})[selectedSpatialGroupId] : null;
        const selectedFloorParts = String(selectedSpatialFloorKey || '').split(':');
        const selectedFloorGame = selectedFloorParts.length > 1 ? selectedFloorParts[0] : '';
        const selectedFloorLayer = selectedFloorParts.length > 1 ? Number(selectedFloorParts.slice(1).join(':')) : NaN;
        if (selectedSpatialFloorKey && Number.isFinite(selectedFloorLayer)) {
            const layer = selectedFloorLayer;
            const ordinal = mapLayerLevels.indexOf(layer) + 1;
            const editor = document.createElement('div');
            editor.className = 'spatial-coordinate-editor';
            const title = document.createElement('div');
            title.className = 'spatial-editor-title';
            title.textContent = 'Editable Floor';
            editor.appendChild(title);
            const nameLabel = document.createElement('label');
            nameLabel.textContent = 'Name ';
            const name = document.createElement('input');
            name.type = 'text';
            name.value = CIFMapRuntime.floorDisplayName(layer, ordinal);
            const commitFloorName = () => {
                CIFMapRuntime.setSelectedFloorName(name.value, layer);
                renderRoomBrowser();
            };
            name.addEventListener('change', commitFloorName);
            name.addEventListener('keydown', e => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    commitFloorName();
                    name.blur();
                }
            });
            nameLabel.appendChild(name);
            editor.appendChild(nameLabel);
            const coords = document.createElement('div');
            coords.className = 'spatial-grid spatial-grid-xyz';
            const off = Number(mapFloorRelativeOffsets.get(layer) || 0);
            const extent = CIFMapRuntime.floorXZScale(layer);
            const addField = (label, value, fn, step = '1') => {
                const l = document.createElement('label');
                l.textContent = label;
                const i = document.createElement('input');
                i.type = 'number';
                i.step = step;
                i.value = String(value);
                i.addEventListener('change', () => {
                    fn(i.value);
                    renderRoomBrowser();
                });
                l.appendChild(i);
                coords.appendChild(l);
            };
            addField('\u0394Y', off, v => {
                return CIFMapRuntime.setSelectedFloorOffset(v, layer);
            }, '.1');
            addField('Grid X cells', extent.x, v => {
                return CIFMapRuntime.setSelectedFloorXZScale('x', v);
            }, '1');
            addField('Grid Z cells', extent.z, v => {
                return CIFMapRuntime.setSelectedFloorXZScale('z', v);
            }, '1');
            editor.appendChild(coords);
            detail.appendChild(editor);
            const members = allRooms.filter(r => {
                return String(r.game || '') === String(selectedFloorGame) && Math.abs(Number(r.floorY) - layer) < 1e-6;
            });
            const info = document.createElement('article');
            info.className = 'room-browser-card room-browser-info';
            info.innerHTML = `<div class="room-browser-card-title">${escapeHtml(CIFMapRuntime.floorDisplayName(layer, ordinal))}</div><div class="panel-row-secondary">Floor: ${ordinal}</div><div class="panel-row-secondary">Rooms: ${members.length}</div><div class="panel-row-secondary">X/Z checker size is shared by every floor; cells remain square. Y offset applies only to this floor after global Floor Spacing.</div>`;
            detail.appendChild(info);
            if (spatialDirty || worldDataDirty) {
                const state = document.createElement('div');
                state.className = 'spatial-save-state';
                state.textContent = uiString('save_world_dirty', 'Unsaved world changes');
                detail.appendChild(state);
            }
            layout.appendChild(detail);
            propertyPanel.appendChild(layout);
            return;
        }
        if (selectedGroup) {
            const applyGroupAxisEdit = (axis, value) => {
                CIFWorldEditorSpatial.beginSpatialUndo(`Move group ${selectedGroup.name || selectedGroup.id}`);
                if (spatialFineTune) {
                    setGroupFromWorldAxis(selectedGroup, axis, value);
                }
                else {
                    setGroupFromGridAxis(selectedGroup, axis, value);
                }
                markSpatialDirty();
                applySpatialGroupToBabylon(selectedGroup.id);
                renderRoomBrowser();
            };
            const editor = document.createElement('div');
            editor.className = 'spatial-coordinate-editor';
            const editorTitle = document.createElement('div');
            editorTitle.className = 'spatial-editor-title';
            editorTitle.textContent = spatialFineTune ? uiString('editable_world_label', 'Editable World') : uiString('editable_grid_label', 'Editable Grid');
            editor.appendChild(editorTitle);
            const coords = document.createElement('div');
            coords.className = 'spatial-grid spatial-grid-xyz';
            const values = spatialFineTune ? spatialGroupWorldXYZ(selectedGroup) : spatialGroupGridXYZ(selectedGroup);
            ['X', 'Y', 'Z'].forEach((axis, i) => {
                const label = document.createElement('label');
                label.textContent = axis;
                label.appendChild(spatialNumberInput(values[i], v => {
                    return applyGroupAxisEdit(i, v);
                }));
                coords.appendChild(label);
            });
            editor.appendChild(coords);
            detail.appendChild(editor);
            if (!spatialFineTune) {
                const now = spatialGroupGridXYZ(selectedGroup);
                const mover = document.createElement('div');
                mover.className = 'spatial-grid-mover';
                const step = (axis, delta, label) => {
                    const b = document.createElement('button');
                    b.type = 'button';
                    b.textContent = label;
                    b.addEventListener('click', () => {
                        return applyGroupAxisEdit(axis, spatialGroupGridXYZ(selectedGroup)[axis] + delta);
                    });
                    return b;
                };
                const zMinusButton = step(2, -1, 'Z \u2212');
                const zPlusButton = step(2, 1, 'Z +');
                const xMinusButton = step(0, -1, 'X \u2212');
                const xPlusButton = step(0, 1, 'X +');
                const floorUpButton = step(1, 1, uiString('grid_floor_y_up', 'Floor (Y) \u2191'));
                const floorDownButton = step(1, -1, uiString('grid_floor_y_down', 'Floor (Y) \u2193'));
                const center = document.createElement('div');
                center.className = 'spatial-grid-position';
                center.innerHTML = `<strong>X,Z</strong><span>${now[0]}, ${now[2]}</span>`;
                zMinusButton.classList.add('move-z-minus');
                zPlusButton.classList.add('move-z-plus');
                xMinusButton.classList.add('move-x-minus');
                xPlusButton.classList.add('move-x-plus');
                floorUpButton.classList.add('move-floor-up');
                floorDownButton.classList.add('move-floor-down');
                center.classList.add('move-center');
                mover.append(zMinusButton, floorUpButton, zPlusButton, xMinusButton, center, xPlusButton, floorDownButton);
                detail.appendChild(mover);
            }
            const info = document.createElement('article');
            info.className = 'room-browser-card room-browser-info';
            const members = isAllSpatialGroup(selectedGroup) ? allRooms.filter(r => {
                return String(r.game || '') === String(selectedGroup.game || '');
            }) : allRooms.filter(r => {
                return (r.groups || []).includes(selectedGroup.id);
            });
            const world = spatialGroupWorldXYZ(selectedGroup);
            const grid = spatialGroupGridXYZ(selectedGroup);
            const coordinateInfo = spatialFineTune ? `${uiString('grid_xyz_label', 'Grid')}: ${grid.join(', ')}` : `${uiString('world_xyz_label', 'World')}: ${world.join(', ')}`;
            info.innerHTML = `<div class="room-browser-card-title">${escapeHtml(isAllSpatialGroup(selectedGroup) ? uiString('all_group_name', 'ALL') : (selectedGroup.name || selectedGroup.id))}</div><div class="panel-row-secondary">${escapeHtml(uiString('group_label', 'Group'))}: ${escapeHtml(selectedGroup.id || '')}</div><div class="panel-row-secondary">${escapeHtml(uiString('game_label', 'Game'))}: ${escapeHtml(selectedGroup.game || 'All')}</div><div class="panel-row-secondary">${escapeHtml(uiString('rooms_label', 'Rooms'))}: ${members.length}</div><div class="panel-row-secondary spatial-coordinate-info">${escapeHtml(coordinateInfo)}</div>`;
            detail.appendChild(info);
            const actions = document.createElement('div');
            actions.className = 'spatial-room-action-row';
            const canonical = document.createElement('button');
            canonical.type = 'button';
            canonical.textContent = uiString('canonical_button', 'Canonical');
            canonical.addEventListener('click', () => {
                resetSpatialGroupPosition(selectedGroup, 'canonical');
                renderRoomBrowser();
            });
            const reset = document.createElement('button');
            reset.type = 'button';
            reset.textContent = uiString('reset_button', 'Reset');
            reset.disabled = !loadedSpatialGroupDefaults.has(String(selectedGroup.id));
            reset.addEventListener('click', () => {
                resetSpatialGroupPosition(selectedGroup, 'loaded');
                renderRoomBrowser();
            });
            const snap = document.createElement('button');
            snap.type = 'button';
            snap.textContent = uiString('snap_button', 'Snap');
            snap.className = spatialFineTune ? '' : 'active';
            snap.addEventListener('click', () => {
                CIFWorldEditorSpatial.beginSpatialUndo(`Snap group ${selectedGroup.name || selectedGroup.id}`);
                const g = spatialGroupGridXYZ(selectedGroup);
                spatialFineTune = false;
                [0, 1, 2].forEach(i => {
                    return setGroupFromGridAxis(selectedGroup, i, g[i]);
                });
                markSpatialDirty();
                applySpatialGroupToBabylon(selectedGroup.id);
                renderRoomBrowser();
            });
            const tune = document.createElement('button');
            tune.type = 'button';
            tune.textContent = uiString('tune_button', 'Tune');
            tune.className = spatialFineTune ? 'active' : '';
            tune.addEventListener('click', () => {
                spatialFineTune = true;
                renderRoomBrowser();
            });
            actions.append(canonical, reset, snap, tune);
            detail.appendChild(actions);
            if (!isAllSpatialGroup(selectedGroup)) {
                const del = document.createElement('button');
                del.type = 'button';
                del.className = 'spatial-delete-group';
                del.textContent = uiString('delete_group_button', 'Delete Group');
                del.addEventListener('click', () => {
                    if (!window.confirm(uiString('delete_group_confirm', 'Delete this group? Rooms and their contents will be kept.'))) {
                        return;
                    }
                    if (deleteSpatialGroupDefinition(selectedGroup)) {
                        setLiveIndicator(uiString('delete_group_status', 'Group deleted; rooms and contents kept.'));
                        renderRoomBrowser();
                    }
                });
                detail.appendChild(del);
            }
            const membership = document.createElement('details');
            membership.className = 'spatial-groups-section';
            membership.open = true;
            const ms = document.createElement('summary');
            ms.textContent = `${uiString('rooms_label', 'Rooms')} (${members.length})`;
            membership.appendChild(ms);
            const mb = document.createElement('div');
            mb.className = 'spatial-groups-body';
            for (const r of allRooms.filter(r => {
                return !selectedGroup.game || r.game === selectedGroup.game;
            }).sort(roomNameCompare)) {
                const lab = document.createElement('label');
                lab.className = 'spatial-group-membership';
                if (!isAllSpatialGroup(selectedGroup)) {
                    const cb = document.createElement('input');
                    cb.type = 'checkbox';
                    cb.checked = (r.groups || []).includes(selectedGroup.id);
                    cb.addEventListener('change', () => {
                        CIFWorldEditorSpatial.beginSpatialUndo(`${cb.checked ? 'Add' : 'Remove'} ${r.name || r.canonical_room_id || r.id} ${cb.checked ? 'to' : 'from'} ${selectedGroup.name || selectedGroup.id}`);
                        r.groups = (r.groups || []).filter(x => {
                            return x !== selectedGroup.id;
                        });
                        if (cb.checked) {
                            r.groups.push(selectedGroup.id);
                        }
                        markSpatialDirty();
                        applySpatialRoomToBabylon(r);
                        renderRoomBrowser();
                    });
                    lab.appendChild(cb);
                }
                lab.append(document.createTextNode(` ${r.name || r.canonical_room_id}`));
                mb.appendChild(lab);
            }
            membership.appendChild(mb);
            detail.appendChild(membership);
            if (spatialDirty || worldDataDirty) {
                const state = document.createElement('div');
                state.className = 'spatial-save-state';
                state.textContent = uiString('save_world_dirty', 'Unsaved world changes');
                detail.appendChild(state);
            }
            layout.appendChild(detail);
            propertyPanel.appendChild(layout);
            requestAnimationFrame(() => {
                const listNode = propertyPanel.querySelector('.room-browser-list');
                const detailNode = propertyPanel.querySelector('.room-browser-detail');
                if (listNode) {
                    listNode.scrollTop = roomBrowserScrollState.listTop;
                }
                if (detailNode) {
                    detailNode.scrollTop = roomBrowserScrollState.detailTop;
                }
            });
            return;
        }
        const live = unifiedWorldStates[String(room.game || '')] || {};
        const cards = [];
        for (const a of (live.agents || [])) {
            if (a && a.room_card) {
                cards.push(a.room_card);
            }
        }
        if (live.player && live.player.room_card) {
            cards.push(live.player.room_card);
        }
        const rc = (live.room_cards && live.room_cards[room.canonical_room_id]) || cards.find(c => {
            return String(c.room_id || '') === String(room.canonical_room_id || '');
        });
        // Prefer the game's own descriptive room name, then the spatial atlas label.
        // The full observed Z-machine prose belongs with that title at the very top of
        // the inspector; structural/object IDs stay in the metadata card below.
        const roomWorldRecord = worldRecord(room.game, 'rooms', room.canonical_room_id || room.id) || {};
        const internalSpatialName = String(room.name || '').trim();
        const cardName = String(roomWorldRecord.name || (rc && rc.name) || '').trim();
        const descriptiveName = (/^\([^)]*maze[^)]*\)$/i.test(internalSpatialName) || /^\([^)]*maze[^)]*\)$/i.test(cardName))
            ? 'Maze'
            : String(cardName || internalSpatialName || '').trim();
        // Prefer the clean authored room-description prose. A captured observation
        // is only a fallback because it can contain the title, prompts, score/status,
        // or transient object text in addition to the room's actual description.
        const structuralDescription = String(roomWorldRecord.description || (rc && rc.description) || room.description || room.long_description || '').trim();
        const observedText = String((rc && rc.game_text) || room.game_text || '').replace(/\r\n?/g, '\n').trim();
        const descriptionFromObservation = (() => {
            if (!observedText) {
                return '';
            }
            const lines = observedText.split('\n');
            const wanted = String(descriptiveName || cardName || internalSpatialName || '').replace(/\s+/g, ' ').trim().toLowerCase();
            let titleIndex = -1;
            for (let i = 0; i < lines.length; i++) {
                const line = String(lines[i] || '').replace(/\s+/g, ' ').trim().toLowerCase();
                if (line === wanted || (wanted === 'maze' && line === 'maze')) {
                    titleIndex = i;
                }
            }
            if (titleIndex < 0) {
                return '';
            }
            const paras = [];
            let current = [];
            for (const raw of lines.slice(titleIndex + 1)) {
                const line = String(raw || '').trim();
                if (!line) {
                    if (current.length) {
                        paras.push(current.join(' '));
                        current = [];
                    }
                    continue;
                }
                if (/^>/.test(line)) {
                    if (current.length) {
                        paras.push(current.join(' '));
                    }
                    break;
                }
                if (/^(score|moves|time)\s*:/i.test(line)) {
                    continue;
                }
                current.push(line);
            }
            if (current.length) {
                paras.push(current.join(' '));
            }
            return paras.map(x => {
                return x.replace(/\s+/g, ' ').trim();
            }).filter(Boolean).sort((a, b) => {
                return b.length - a.length;
            })[0] || '';
        })();
        // Runtime observation is the authoritative rendered game prose.  Prefer it
        // whenever it is fuller than the structural packed-string fallback; Inform
        // description routines can expose only a prefix to the structural decoder.
        const description = (descriptionFromObservation.length > structuralDescription.length ? descriptionFromObservation : structuralDescription) || descriptionFromObservation;
        const roomHeader = document.createElement('section');
        roomHeader.className = 'room-browser-room-header';
        const roomText = document.createElement('div');
        roomText.className = 'room-browser-room-text';
        const roomTitle = document.createElement('div');
        roomTitle.className = 'room-browser-selected-name';
        roomTitle.textContent = descriptiveName || uiString('unknown_room_label', 'Unknown room');
        roomText.appendChild(roomTitle);
        if (description) {
            const d = document.createElement('div');
            d.className = 'room-browser-description room-browser-description-top';
            d.textContent = description;
            roomText.appendChild(d);
        }
        const roomCategory = worldCategorySelect(room.game, 'rooms', room.canonical_room_id || room.id, roomWorldRecord && roomWorldRecord.category);
        if (roomCategory) {
            const row = document.createElement('label');
            row.className = 'world-category-editor';
            row.append(document.createTextNode(uiString('world_category_label', 'Category') + ' '), roomCategory);
            roomText.appendChild(row);
        }
        roomHeader.appendChild(roomText);
        const roomThumb = runtimeThumbnailUrl(roomWorldRecord.image || (rc && rc.thumbnail) || room.thumbnail || '', room.game);
        if (roomThumb) {
            const img = document.createElement('img');
            img.className = 'room-browser-room-thumbnail';
            img.alt = '';
            img.src = roomThumb;
            roomHeader.appendChild(img);
        }
        detail.appendChild(roomHeader);
        const applyRoomAxisEdit = (axis, value) => {
            const selectedRooms = allRooms.filter(r => {
                return currentSpatialSelectionIds.has(r.id);
            });
            const movers = selectedRooms.length ? selectedRooms : [room];
            const before = spatialFineTune ? spatialWorldXYZ(room) : spatialGridXYZ(room);
            const delta = (Number(value) || 0) - Number(before[axis] || 0);
            CIFWorldEditorSpatial.beginSpatialUndo(movers.length === 1 ? `Move ${room.name || room.canonical_room_id || room.id}` : `Move ${movers.length} rooms`);
            for (const r of movers) {
                const pos = spatialFineTune ? spatialWorldXYZ(r) : spatialGridXYZ(r);
                if (spatialFineTune) {
                    setRoomFromWorldAxis(r, axis, Number(pos[axis]) + delta);
                }
                else {
                    setRoomFromGridAxis(r, axis, Number(pos[axis]) + delta);
                }
                if (!window.CIFMapPlacement?.CommitRoom) {
                    throw new Error('CIF Map placement boundary unavailable');
                }
                CIFMapPlacement.CommitRoom(r);
                applySpatialRoomToBabylon(r, false);
            }
            rebuildSpatialConnections();
            if (typeof CIFMapRuntime !== 'undefined') {
                CIFMapRuntime.updateCurrentSelectionBounds();
            }
            renderRoomBrowser();
        };
        // Editable coordinates follow the descriptive game text. Grid is the normal
        // editor coordinate system; Tune swaps these fields to raw world-space XYZ.
        const editor = document.createElement('div');
        editor.className = 'spatial-coordinate-editor';
        const editorTitle = document.createElement('div');
        editorTitle.className = 'spatial-editor-title';
        editorTitle.textContent = spatialFineTune ? uiString('editable_world_label', 'Editable World') : uiString('editable_grid_label', 'Editable Grid');
        editor.appendChild(editorTitle);
        const coords = document.createElement('div');
        coords.className = 'spatial-grid spatial-grid-xyz';
        const values = spatialFineTune ? spatialWorldXYZ(room) : spatialGridXYZ(room);
        ['X', 'Y', 'Z'].forEach((axis, i) => {
            const label = document.createElement('label');
            label.textContent = axis;
            label.appendChild(spatialNumberInput(values[i], async (v) => {
                return applyRoomAxisEdit(i, v);
            }));
            coords.appendChild(label);
        });
        editor.appendChild(coords);
        detail.appendChild(editor);
        // Spatial movement controller. The center is deliberately only X,Z; Y belongs
        // to the vertical Floor (Y) control.
        if (!spatialFineTune) {
            const gridNow = spatialGridXYZ(room);
            const mover = document.createElement('div');
            mover.className = 'spatial-grid-mover';
            const step = (axis, delta, label, title) => {
                const b = document.createElement('button');
                b.type = 'button';
                b.textContent = label;
                b.title = title;
                b.addEventListener('click', () => {
                    return applyRoomAxisEdit(axis, spatialGridXYZ(room)[axis] + delta);
                });
                return b;
            };
            const zMinus = step(2, -1, 'Z \u2212', uiString('grid_z_minus_title', 'Move one checker square in negative Z'));
            const zPlus = step(2, 1, 'Z +', uiString('grid_z_plus_title', 'Move one checker square in positive Z'));
            const xMinus = step(0, -1, 'X \u2212', uiString('grid_x_minus_title', 'Move one checker square in negative X'));
            const xPlus = step(0, 1, 'X +', uiString('grid_x_plus_title', 'Move one checker square in positive X'));
            const authoredFloorGrid = spatialGridSpec();
            const currentSemanticFloor = (typeof CIFMapRuntime !== 'undefined' && CIFMapRuntime.semanticFloorForSpatialRoom)
                ? Number(CIFMapRuntime.semanticFloorForSpatialRoom(room))
                : Number(room.floorY ?? room.__semanticFloor ?? spatialWorldXYZ(room)[1]);
            const currentFloorIndex = authoredFloorGrid.levels.findIndex(level =>
                Math.abs(Number(level) - currentSemanticFloor) < 1e-6
            );
            const floorUp = step(1, -1, uiString('grid_floor_y_up', 'Floor (Y) \u2191'), uiString('grid_floor_up_title', 'Move up one shared floor'));
            const floorDown = step(1, 1, uiString('grid_floor_y_down', 'Floor (Y) \u2193'), uiString('grid_floor_down_title', 'Move down one shared floor'));
            /* Floor navigation follows authored floor membership/order, not the room's
               raw Y or a generated ordinal.  Empty authored floors (for example a new
               Attic) therefore remain valid move targets. */
            floorUp.disabled = currentFloorIndex < 0 || currentFloorIndex === 0;
            floorDown.disabled = currentFloorIndex < 0 || currentFloorIndex >= authoredFloorGrid.levels.length - 1;
            const center = document.createElement('div');
            center.className = 'spatial-grid-position';
            center.innerHTML = `<strong>X,Z</strong><span>${gridNow[0]}, ${gridNow[2]}</span>`;
            zMinus.classList.add('move-z-minus');
            zPlus.classList.add('move-z-plus');
            xMinus.classList.add('move-x-minus');
            xPlus.classList.add('move-x-plus');
            floorUp.classList.add('move-floor-up');
            floorDown.classList.add('move-floor-down');
            center.classList.add('move-center');
            mover.append(zMinus, floorUp, zPlus, xMinus, center, xPlus, floorDown);
            detail.appendChild(mover);
        }
        // One-word action strip directly under the controller/editor.
        const actions = document.createElement('div');
        actions.className = 'spatial-room-action-row';
        const canonical = document.createElement('button');
        canonical.type = 'button';
        canonical.textContent = uiString('canonical_button', 'Canonical');
        canonical.disabled = !Array.isArray(room.baseXYZ);
        canonical.title = uiString('reset_room_canonical_title', 'Restore canonical position while preserving group offsets.');
        canonical.addEventListener('click', () => {
            if (resetSpatialRoomPosition(room, 'canonical')) {
                setLiveIndicator(uiString('reset_room_canonical_status', 'Room reset to canonical position'));
                renderRoomBrowser();
            }
        });
        const reset = document.createElement('button');
        reset.type = 'button';
        reset.textContent = uiString('reset_button', 'Reset');
        reset.disabled = !loadedSpatialRoomDefaults.has(String(room.id));
        reset.title = uiString('reset_room_loaded_title', 'Restore loaded position while preserving group offsets.');
        reset.addEventListener('click', () => {
            if (resetSpatialRoomPosition(room, 'loaded')) {
                setLiveIndicator(uiString('reset_room_loaded_status', 'Room reset to loaded position'));
                renderRoomBrowser();
            }
        });
        const snap = document.createElement('button');
        snap.type = 'button';
        snap.textContent = uiString('snap_button', 'Snap');
        snap.className = spatialFineTune ? '' : 'active';
        snap.title = uiString('snap_room_title', 'Snap this room to the nearest checker grid box.');
        snap.addEventListener('click', () => {
            CIFWorldEditorSpatial.beginSpatialUndo(`Snap ${room.name || room.canonical_room_id || room.id}`);
            const g = spatialGridXYZ(room);
            spatialFineTune = false;
            [0, 1, 2].forEach(i => {
                return setRoomFromGridAxis(room, i, g[i]);
            });
            if (!window.CIFMapPlacement?.CommitRoom) {
                throw new Error('CIF Map placement boundary unavailable');
            }
            CIFMapPlacement.CommitRoom(room);
            applySpatialRoomToBabylon(room);
            renderRoomBrowser();
        });
        const tune = document.createElement('button');
        tune.type = 'button';
        tune.textContent = uiString('tune_button', 'Tune');
        tune.className = spatialFineTune ? 'active' : '';
        tune.title = uiString('tune_room_title', 'Edit raw world-space coordinates.');
        tune.addEventListener('click', () => {
            spatialFineTune = true;
            renderRoomBrowser();
        });
        actions.append(canonical, reset, snap, tune);
        detail.appendChild(actions);
        const collisions = roomCollisions(room);
        if (collisions.length) {
            const warn = document.createElement('div');
            warn.className = 'spatial-problem';
            warn.textContent = `${uiString('spatial_collision', 'Grid box occupied by')}: ${collisions.map(r => {
                return r.name || r.canonical_room_id;
            }).join(', ')}`;
            detail.appendChild(warn);
        }
        // Info follows the controls. In Grid mode show World coordinates; in Tune mode
        // swap that line to Grid coordinates so both coordinate systems are always visible.
        const info = document.createElement('article');
        info.className = 'room-browser-card room-browser-info';
        const world = spatialWorldXYZ(room);
        const gridNow = spatialGridXYZ(room);
        const coordinateInfo = spatialFineTune ? `${uiString('grid_xyz_label', 'Grid')}: ${gridNow.join(', ')}` : `${uiString('world_xyz_label', 'World')}: ${world.join(', ')}`;
        info.innerHTML = `<div class="panel-row-secondary">${escapeHtml(uiString('canonical_room_id', 'Canonical room ID'))}: ${escapeHtml(room.canonical_room_id || room.id || '')}</div><div class="panel-row-secondary">${escapeHtml(uiString('game_label', 'Game'))}: ${escapeHtml(room.story || room.game || '')}</div><div class="panel-row-secondary">${escapeHtml(room.zone || room.region || '')}</div><div class="panel-row-secondary spatial-coordinate-info">${escapeHtml(coordinateInfo)}</div>`;
        const cameraButton = document.createElement('button');
        cameraButton.type = 'button';
        cameraButton.className = 'room-browser-camera';
        cameraButton.textContent = uiString('room_camera_button', 'Camera');
        cameraButton.addEventListener('click', async () => {
            try {
                await setStageMode('map');
                await focusCameraOnSpatialRoom(room);
            }
            catch (err) {
                console.error(err);
                setLiveIndicator(`${uiString('room_camera_failed', 'Room camera unavailable')}: ${err.message || err}`);
            }
        });
        info.appendChild(cameraButton);
        detail.appendChild(info);
        if (spatialDirty) {
            const state = document.createElement('div');
            state.className = 'spatial-save-state';
            state.textContent = uiString('save_world_dirty', 'Unsaved world changes');
            detail.appendChild(state);
        }
        layout.appendChild(detail);
        propertyPanel.appendChild(layout);
        requestAnimationFrame(() => {
            const listNode = propertyPanel.querySelector('.room-browser-list');
            const detailNode = propertyPanel.querySelector('.room-browser-detail');
            if (listNode) {
                listNode.scrollTop = roomBrowserScrollState.listTop;
            }
            if (detailNode) {
                detailNode.scrollTop = roomBrowserScrollState.detailTop;
            }
        });
    }
}
// Preserve the historical CIFWorldStore room-browser API for existing callers.
// CIFRoomBrowser owns these implementations after the split.
CIFWorldStore.spatialNumberInput = CIFRoomBrowser.spatialNumberInput.bind(CIFRoomBrowser);
CIFWorldStore.roomBrowserVisibilityKey = CIFRoomBrowser.roomBrowserVisibilityKey.bind(CIFRoomBrowser);
CIFWorldStore.roomBrowserItemVisible = CIFRoomBrowser.roomBrowserItemVisible.bind(CIFRoomBrowser);
CIFWorldStore.roomBrowserSetVisible = CIFRoomBrowser.roomBrowserSetVisible.bind(CIFRoomBrowser);
CIFWorldStore.roomBrowserEyeButton = CIFRoomBrowser.roomBrowserEyeButton.bind(CIFRoomBrowser);
CIFWorldStore.spatialRoomPassesBrowserVisibility = CIFRoomBrowser.spatialRoomPassesBrowserVisibility.bind(CIFRoomBrowser);
CIFWorldStore.applyRoomBrowserVisibility = CIFRoomBrowser.applyRoomBrowserVisibility.bind(CIFRoomBrowser);
CIFWorldStore.panelGroupRowCount = CIFRoomBrowser.panelGroupRowCount.bind(CIFRoomBrowser);
CIFWorldStore.refreshPropertyTabCounts = CIFRoomBrowser.refreshPropertyTabCounts.bind(CIFRoomBrowser);
CIFWorldStore.renderRoomBrowser = CIFRoomBrowser.renderRoomBrowser.bind(CIFRoomBrowser);
const spatialNumberInput = CIFRoomBrowser.spatialNumberInput.bind(CIFRoomBrowser);
const roomBrowserVisibilityKey = CIFRoomBrowser.roomBrowserVisibilityKey.bind(CIFRoomBrowser);
const roomBrowserItemVisible = CIFRoomBrowser.roomBrowserItemVisible.bind(CIFRoomBrowser);
const roomBrowserSetVisible = CIFRoomBrowser.roomBrowserSetVisible.bind(CIFRoomBrowser);
const roomBrowserEyeButton = CIFRoomBrowser.roomBrowserEyeButton.bind(CIFRoomBrowser);
const spatialRoomPassesBrowserVisibility = CIFRoomBrowser.spatialRoomPassesBrowserVisibility.bind(CIFRoomBrowser);
const applyRoomBrowserVisibility = CIFRoomBrowser.applyRoomBrowserVisibility.bind(CIFRoomBrowser);
const panelGroupRowCount = CIFRoomBrowser.panelGroupRowCount.bind(CIFRoomBrowser);
const refreshPropertyTabCounts = CIFRoomBrowser.refreshPropertyTabCounts.bind(CIFRoomBrowser);
const renderRoomBrowser = CIFRoomBrowser.renderRoomBrowser.bind(CIFRoomBrowser);
