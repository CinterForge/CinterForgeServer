/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIFPanels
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

//========= Copyright 2025+, CinterForge, Inc. All rights reserved. ============
//
// CIFPanels
// ---------------------------------------------------------------------------
// Owns the HTML panel presentation for IFPlayer: World/property tabs, status,
// Rooms/Objects/Puzzles/Grammar/Vocabulary/Learnings, inventory, Session, save
// controls, legends, card-like object rows, and the panel layout mechanics.
//
// This class converts authoritative/runtime data into DOM presentation.  It may
// maintain UI selection state, but it does not own interpreter state.  Commands
// that change runtime or editable world state are routed through the appropriate
// Runtime/World functions rather than being implemented as panel-specific game
// logic.  User-visible strings continue to flow through the presentation string
// dictionary via uiString().
//
// The class is kept separate from CIFMapRuntime so ordinary DOM/property updates
// do not become entangled with Babylon rendering and camera state.
//
//=============================================================================
class CIFPanels {
    static uiString(key, fallback = '') {
        const strings = ifplayerSettings && typeof ifplayerSettings.strings === 'object'
            ? ifplayerSettings.strings : {};
        const value = String(strings[key] || '').trim();
        return value || String(fallback || '');
    }

    static setGameMode(enabled) {
        gameMode = !!enabled;

        // Tab changes the geometry/visibility of the element that may currently
        // own keyboard focus.  Safari and SteamHTMLSurface can both leave focus
        // on that disappearing element, so deliberately release it before the
        // class change and then hand focus back to the active gameplay surface.
        try {
            const active = document.activeElement;
            if (active && active !== document.body && typeof active.blur === 'function') {
                active.blur();
            }
        } catch (_) {
        }

        ifGetElementById('if_root')?.classList.toggle('if_game-mode', gameMode);

        // Pointer Lock requires a live user gesture in Safari. setGameMode() is
        // called synchronously from the Tab key handler, so acquire/release here
        // rather than deferring through RAF. A canvas click remains the fallback
        // if the browser rejects automatic reacquisition.
        if (stageMode === 'rpg') {
            try {
                if (gameMode) {
                    window.CIFPlayerInput?.RequestRPGPointerLock?.();
                }
                else window.CIFPlayerInput?.ExitRPGPointerLock?.();
            } catch (_) {
            }
        }

        const restoreGameplayFocus = () => {
            try { window.focus();
             } catch (_) {
             }
            if (stageMode === 'rpg') {
                const canvas = ifGetElementById('ifplayer-rpg-canvas');
                if (!canvas) {
                    return;
                }
                if (!canvas.hasAttribute('tabindex')) {
                    canvas.setAttribute('tabindex', '0');
                }
                try { canvas.focus({ preventScroll: true });
                 } catch (_) { try { canvas.focus();
                 } catch (_) {
                     }
                 }
                return;
            }
            if (stageMode === 'map') {
                const canvas = ifGetElementById('map-canvas');
                if (canvas) {
                    try { canvas.focus({ preventScroll: true });
                     } catch (_) { try { canvas.focus();
                     } catch (_) {
                         }
                     }
                }
                return;
            }
            if (stageMode === 'session' && sessionInput) {
                try { sessionInput.focus({ preventScroll: true });
                    } catch (_) { try { sessionInput.focus();
                    } catch (_) {
                        }
                    }
            }
        };

        requestAnimationFrame(() => {
            if (babylonEngine) {
                babylonEngine.resize();
            }
            if (stageMode === 'rpg') {
                try { window.CIFPlayerRPG?.Resize?.();
                 } catch (_) {
                 }
            }
            if (stageMode === 'graph' && graphSvg) {
                const vb = graphSvg.getAttribute('viewBox');
                if (vb) {
                    graphSvg.setAttribute('viewBox', vb);
                }
            }
            // One frame for the game-mode CSS to settle, then restore focus.
            requestAnimationFrame(restoreGameplayFocus);
        });

        // Some engines commit the viewport resize after RAF.  Reassert focus
        // once after that commit too; this is browser-level, not native input.
        setTimeout(() => {
            if (stageMode === 'rpg') {
                try { window.CIFPlayerRPG?.Resize?.();
                 } catch (_) {
                 }
            }
            restoreGameplayFocus();
        }, 80);
    }

    static toggleGameMode() {
        setGameMode(!gameMode);
    }

    static escapeHtml(value) {
        return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    }

    static capitalizeFirst(value) {
        const text = String(value ?? '');
        if (!text)
            return text;
        return text.charAt(0).toUpperCase() + text.slice(1);
    }

    static panelRowsHtml(group) {
        const rows=(group&&group.rows)||[];
            if (!rows.length) {
                return '<div class="panel-row-secondary">\u2014 none \u2014</div>';
            }
        const kind=activePanel==='objects'?'objects':activePanel==='puzzles'?'puzzles':activePanel==='grammar'?'grammar':'';
        const html=`<ul class="panel-list">${rows.map((r,i)=>`<li data-world-row="${i}"${group.monospace?' class="panel-command"':''}><div class="panel-row-primary" style="color:${escapeHtml(group.color||'var(--ink)')}">${escapeHtml(r.primary||'')}</div>${r.secondary?`<div class="panel-row-secondary">${escapeHtml(r.secondary)}</div>`:''}${r.state?`<div class="panel-row-state">${escapeHtml(r.state)}</div>`:''}${kind&&r.id?'<div class="world-category-slot"></div>':''}</li>`).join('')}</ul>`;
        queueMicrotask(()=>{if(!kind)return;
            propertyPanel.querySelectorAll('li[data-world-row]').forEach(li=>{const r=rows[Number(li.dataset.worldRow||0)];
            if (!r||!r.id) {
                return;
            }
            const rec=worldRecord(activeGameKey(),kind,r.id);
            const sel=worldCategorySelect(activeGameKey(),kind,r.id,(rec&&rec.category)||r.category||group.key);
            const slot=li.querySelector('.world-category-slot');
            if (sel&&slot) {
                slot.appendChild(sel);
            }
            });
            });
        return html;
    }

    static solutionRowsHtml(group) {
        const rows = (group && group.rows) || [];
        if (!rows.length) {
            return `<div class="panel-row-secondary">${escapeHtml(uiString('solution_empty', ''))}</div>`;
        }
        const atLabel = uiString('solution_at_label', '');
        const whenLabel = uiString('solution_when_label', '');
        const requiresLabel = uiString('solution_requires_label', '');
        const doLabel = uiString('solution_do_label', '');
        return `<div class="solution-chain-list">${rows.map(row => `<article class="solution-chain"><div class="panel-row-primary">${escapeHtml(row.primary || '')}</div>${(row.steps || []).length ? `<ol class="solution-steps">${row.steps.map(step => {
            const marker = step.status === 'complete' ? '\u2713' : (step.status === 'current' ? '\u25b6' : '\u25cb');
            const at = step.at ? `<div class="panel-row-secondary">${escapeHtml(atLabel)}: ${escapeHtml(step.at)}</div>` : '';
            const when = step.when ? `<div class="panel-row-secondary">${escapeHtml(whenLabel)}: ${escapeHtml(step.when)}</div>` : '';
            const requires = (step.requires || []).length ? `<div class="panel-row-secondary">${escapeHtml(requiresLabel)}: ${escapeHtml(step.requires.join(', '))}</div>` : '';
            return `<li><b>${marker} ${escapeHtml(step.id || '')}</b>${at}${when}${requires}<div class="panel-row-secondary">${escapeHtml(doLabel)}: <span class="panel-command">${escapeHtml(step.do || '')}</span></div></li>`;
        }).join('')}</ol>` : ''}</article>`).join('')}</div>`;
    }

    static currentSubtypeGroup(panel) {
        const groups = panelData[panel] || [];
        if (!groups.length)
            return null;
        let subtypeIndex = Number(activeSubtype[panel] || 0);
        if (subtypeIndex < 0 || subtypeIndex >= groups.length)
            subtypeIndex = 0;
        activeSubtype[panel] = subtypeIndex;
        return groups[subtypeIndex];
    }

    static propertySubtypeCount(subtype) {
        if (!subtype || typeof subtype !== 'object') {
            return 0;
        }
        if (Number.isFinite(Number(subtype.count))) {
            return Number(subtype.count);
        }
        return Array.isArray(subtype.rows) ? subtype.rows.length : 0;
    }

    static renderSubtabs() {
        const subtypes = (['rooms','objects','saves','puzzles','grammar','vocabulary','learnings'].includes(activePanel)) ? [] : (panelData[activePanel] || []);
        propertySubtabs.innerHTML = '';
        propertySubtabs.style.display = subtypes.length ? 'flex' : 'none';
        subtypes.forEach((subtype, subtypeIndex) => {
            const button = document.createElement('button');
            button.className = 'subtype-tab' + (subtypeIndex === Number(activeSubtype[activePanel] || 0) ? ' active' : '');
            const label = String(subtype.label || '');
            button.textContent = (activePanel === 'objects' || activePanel === 'grammar')
                ? `${label} (${propertySubtypeCount(subtype)})`
                : label;
            button.dataset.index = String(subtypeIndex);
            button.addEventListener('click', () => switchSubtype(subtypeIndex));
            propertySubtabs.appendChild(button);
        });
        layoutFrames();
    }

    static switchSubtype(subtypeIndex) {
        const subtypes = panelData[activePanel] || [];
        if (!subtypes.length || subtypeIndex < 0 || subtypeIndex >= subtypes.length)
            return;
        activeSubtype[activePanel] = subtypeIndex;
        renderSubtabs();
        renderPropertyPanel();
    }

    static switchPanel(panelKey) {
        if (!panelKeys.includes(panelKey))
            return;
        activePanel = panelKey;
        ifQuerySelectorAll('#properties-tabs .property-tab').forEach(button => button.classList.toggle('active', button.dataset.panel === panelKey));
        renderSubtabs();
        renderPropertyPanel();
    }

    static layoutFrames() {
        /*
         * Anchor the scrolling World panel below the final *visible* chrome row.
         *
         * Do not reconstruct this offset by adding assumed header/tab heights.  The
         * World header has gained independent rows over time (owner tabs, property
         * tabs, optional property subtabs), and a summed-height calculation silently
         * overlaps the panel whenever another row is inserted between them.  All of
         * these controls are direct children of #right-column, so offsetTop plus
         * offsetHeight gives the real bottom edge in the column's coordinate space.
         *
         * Prefer the optional subtype row when it is actually laid out; otherwise
         * anchor to the main property tabs.  This keeps the panel correct for both
         * zero-subtype Status views and multi-subtype Rooms/Objects/Puzzles views,
         * and automatically includes the Player/Agatha owner row above them.
         */
        const propertiesTabs = ifGetElementById('properties-tabs');
        const subtypesVisible = propertySubtabs
            && propertySubtabs.style.display !== 'none'
            && propertySubtabs.offsetHeight > 0;
        const finalChromeRow = subtypesVisible ? propertySubtabs : propertiesTabs;
        if (!finalChromeRow || !propertyFrame)
            return;
        /* offsetTop is unreliable when #right-column has just transitioned from a
           hidden stage in WebKit: it can transiently report zero and park the
           scrolling frame over the World chrome.  Measure both elements in the
           same viewport coordinate space instead, and never replace a valid frame
           position with an unlaid-out zero-height measurement. */
        const rightColumn = ifGetElementById('right-column');
        const columnRect = rightColumn?.getBoundingClientRect?.();
        const chromeRect = finalChromeRow.getBoundingClientRect?.();
        if (!columnRect || !chromeRect || chromeRect.height <= 0)
            return;
        const chromeBottom = chromeRect.bottom - columnRect.top;
        if (Number.isFinite(chromeBottom) && chromeBottom > 0)
            propertyFrame.style.top = `${chromeBottom}px`;
    }

    static legendHtml(title, rows) {
        return `<div class="column-legend"><div class="column-legend-title">${escapeHtml(title)}</div><div class="column-legend-rows">${rows.map(([label, color]) => `<div class="column-legend-row"><span class="column-legend-swatch" style="background:${escapeHtml(color)}"></span><span style="color:${escapeHtml(color)}">${escapeHtml(label)}</span></div>`).join('')}</div></div>`;
    }

    static setPinnedLegend(host, frame, title, rows) {
        if (!host || !frame)
            return;
        /**
         * Local helper for sync within the enclosing viewer operation.
         */
        const sync = () => { frame.style.bottom = `${host.offsetHeight || 0}px`;
         };
        if (!rows || !rows.length) {
            host.innerHTML = '';
            sync();
            return;
        }
        host.innerHTML = legendHtml(title, rows);
        requestAnimationFrame(sync);
        if (!host._legendResizeObserver && window.ResizeObserver) {
            host._legendResizeObserver = new ResizeObserver(sync);
            host._legendResizeObserver.observe(host);
        }
    }

    static layoutInventoryFrame() {
        const title = ifQuerySelector('#left-column>.column-title');
        inventoryFrame.style.top = `${title ? title.offsetHeight : 0}px`;
    }

    static objectRoleLabel(role) {
        const key = String(role || 'object');
        return objectTypeLabels[key] || key.replaceAll('_', ' ');
    }

    static cardTitleCase(value) {
        const text = String(value == null ? '' : value).trim();
        if (!text)
            return '';
        const minor = new Set(['a', 'an', 'and', 'as', 'at', 'but', 'by', 'for', 'from', 'in', 'into', 'nor', 'of', 'on', 'or', 'over', 'per', 'the', 'to', 'up', 'via', 'with']);
        const parts = text.split(/(\s+)/), wordIndexes = [];
        parts.forEach((p, i) => {
            if (!/^\s+$/.test(p) && p)
                wordIndexes.push(i);
        });
        const first = wordIndexes[0], last = wordIndexes[wordIndexes.length - 1];
        return parts.map((part, i) => {
            if (/^\s+$/.test(part) || !part)
                return part;
            if (/[A-Z].*[A-Z]/.test(part) || part.includes('/') || part.includes('\\'))
                return part;
            const lead = (part.match(/^[^A-Za-z0-9]*/) || [''])[0], trail = (part.match(/[^A-Za-z0-9]*$/) || [''])[0], core = part.slice(lead.length, part.length - trail.length);
            if (!core)
                return part;
            const low = core.toLowerCase();
            if (i !== first && i !== last && minor.has(low))
                return lead + low + trail;
            return lead + low.charAt(0).toUpperCase() + low.slice(1) + trail;
        }).join('');
    }

    static fitCardText(root) {
        if (!root)
            return;
        /**
         * Local helper for fit one within the enclosing viewer operation.
         */
        const fitOne = (el, minPx) => {
            if (!el)
                return;
            const declared = parseFloat(getComputedStyle(el).fontSize) || 14;
            el.style.fontSize = '';
            let size = parseFloat(getComputedStyle(el).fontSize) || declared;
            while (size > minPx && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1)) {
                size = Math.max(minPx, size - .25);
                el.style.fontSize = `${size}px`;
            }
        };
        root.querySelectorAll('.portrait-card-name').forEach(el => fitOne(el, 8));
        root.querySelectorAll('.portrait-card-detail span').forEach(el => fitOne(el, 7));
    }

    static objectArtHtml(item) {
        const name = String((item && item.name) || 'Object').trim() || 'Object', thumb = runtimeThumbnailUrl(item && item.thumbnail, viewedGameForActor(activeInventoryCharacter));
        return thumb ? `<img src="${escapeHtml(thumb)}" alt="${escapeHtml(cardTitleCase(name))}">` : `<div class="room-card-image-empty">?</div>`;
    }

    static renderInventory(liveState) {
        const published = new Map(((liveState && liveState.character_inventories) || []).map(row => [String(row && row.name || ''), row || {}]));
        const team = ['Player', 'Agatha', 'Perot', 'Holmes', 'Watson'].map(name => published.get(name) || { name, room_id: '', room_card: { name: 'Unknown', contents: 0, exits: 0, puzzles: 0 }, inventory: [], inventory_items: [], inventory_revision: 0, inventory_delta: {}, thumbnail: '', driver: { state: 'Waiting', mission: 'Awaiting assignment', focus: 'Awaiting useful mission' } });
        if (!team.some(row => String(row.name) === activeInventoryCharacter))
            activeInventoryCharacter = 'Player';
        const selected = team.find(row => String(row.name) === activeInventoryCharacter) || team[0];
        const items = Array.isArray(selected.inventory_items) ? selected.inventory_items : [], fallbackNames = Array.isArray(selected.inventory) ? selected.inventory : [], delta = selected.inventory_delta || {}, revision = Number(selected.inventory_revision || 0);
        ifQuerySelectorAll('#inventory-tabs .inventory-tab').forEach(btn => {
            const name = String(btn.dataset.inventoryCharacter || ''), row = team.find(r => String(r.name) === name) || {}, count = (Array.isArray(row.inventory) ? row.inventory : []).length;
                btn.classList.toggle('active', name === activeInventoryCharacter);
                const countNode = btn.querySelector('span');
                if (countNode)
                countNode.textContent = String(count);
        });
        if (inventoryKeyhint)
            inventoryKeyhint.textContent = `${activeInventoryCharacter} \u00b7 ${fallbackNames.length} carried \u00b7 rev ${revision}`;
        const sourceItems = (items.length ? items : fallbackNames.map(name => ({ name, role: 'object', state: 'current' }))).map(raw => {
            if (raw && typeof raw === 'object')
                return { ...raw, name: String(raw.name || '').trim() };
                    return { name: String(raw || '').trim(), role: 'object', state: 'current' };
        }).filter(row => row.name);
        const names = sourceItems.map(row => row.name), wanted = String(selectedInventoryObjectByAgent.get(activeInventoryCharacter) || '');
        let currentObject = sourceItems.find(row => row.name === wanted) || null;
        if (!currentObject && sourceItems.length) {
            currentObject = sourceItems[0];
            selectedInventoryObjectByAgent.set(activeInventoryCharacter, currentObject.name);
        }
        if (!sourceItems.length)
            selectedInventoryObjectByAgent.delete(activeInventoryCharacter);
        const driver = (selected && selected.driver && typeof selected.driver === 'object') ? selected.driver : {}, driverState = String(driver.state || 'Waiting'), driverMission = String(driver.mission || 'Awaiting assignment'), driverFocus = String(driver.focus || 'Awaiting useful mission'), portraitName = String(activeInventoryCharacter || 'agatha').toLowerCase(), thumb = String(agentThumbnailUrl(portraitName)).trim(), roomCard = (selected && selected.room_card && typeof selected.room_card === 'object') ? selected.room_card : {}, roomName = cardTitleCase(String(roomCard.name || driver.location || 'Unknown')), roomContents = Number(roomCard.contents || 0), roomExits = Number(roomCard.exits || 0), roomPuzzles = Number(roomCard.puzzles || 0), roomThumb = runtimeThumbnailUrl(roomCard.thumbnail, viewedGameForActor(activeInventoryCharacter));
        const inventoryRenderSignature = JSON.stringify({
            actor: activeInventoryCharacter, revision, names, selectedObject: currentObject && currentObject.name || '',
            driverState, driverMission, driverFocus, roomName, roomContents, roomExits, roomPuzzles, roomThumb, thumb,
            deltaAdded: delta.added || [], deltaRemoved: delta.removed || []
        });
        if (inventoryRenderSignature === lastInventoryRenderSignature) {
            return;
        }
        lastInventoryRenderSignature = inventoryRenderSignature;
        const agentCard = `<article class="portrait-cr80-card agent-portrait-card"><div class="portrait-card-image"><img src="${escapeHtml(thumb)}" alt="${escapeHtml(cardTitleCase(activeInventoryCharacter))}"></div><div class="portrait-card-copy"><div class="portrait-card-name">${escapeHtml(cardTitleCase(activeInventoryCharacter))}</div><div class="portrait-card-detail"><b>State</b><span>${escapeHtml(cardTitleCase(driverState))}</span></div><div class="portrait-card-detail"><b>Mission</b><span>${escapeHtml(cardTitleCase(driverMission))}</span></div><div class="portrait-card-detail"><b>Focus</b><span>${escapeHtml(cardTitleCase(driverFocus))}</span></div></div></article>`;
        const roomCardHtml = `<article class="portrait-cr80-card room-portrait-card"><div class="portrait-card-image">${roomThumb ? `<img src="${escapeHtml(roomThumb)}" alt="${escapeHtml(roomName)}">` : '<div class="room-card-image-empty">?</div>'}</div><div class="portrait-card-copy"><div class="portrait-card-name">${escapeHtml(roomName)}</div><div class="portrait-card-detail"><b>Contents</b><span>${roomContents}</span></div><div class="portrait-card-detail"><b>Exits</b><span>${roomExits}</span></div><div class="portrait-card-detail"><b>Puzzles</b><span>${roomPuzzles}</span></div></div></article>`;
        const inventoryRows = sourceItems.length ? sourceItems.map((row, i) => `<button type="button" class="inventory-select-item${currentObject && row.name === currentObject.name ? ' active' : ''}" data-object-name="${escapeHtml(row.name)}"><span class="inventory-select-index">${i + 1}</span><span class="inventory-select-name">${escapeHtml(cardTitleCase(row.name))}</span><span class="inventory-select-role">${escapeHtml(cardTitleCase(objectRoleLabel(row.role)))}</span></button>`).join('') : '<div class="inventory-empty">\u2014 nothing carried \u2014</div>';
        let objectCard = '<article class="portrait-cr80-card current-object-portrait-card empty"><div class="portrait-card-image"><div class="room-card-image-empty">\u2014</div></div><div class="portrait-card-copy"><div class="portrait-card-name">No Object</div><div class="portrait-card-detail"><b>Status</b><span>Inventory Empty</span></div></div></article>';
        if (currentObject) {
            const role = String(currentObject.role || 'object'), state = String(currentObject.state || 'current'), change = ((delta.added || []).includes(currentObject.name) ? 'New' : (delta.removed || []).includes(currentObject.name) ? 'Removed' : 'Carried');
            objectCard = `<article class="portrait-cr80-card current-object-portrait-card"><div class="portrait-card-image">${objectArtHtml(currentObject)}</div><div class="portrait-card-copy"><div class="portrait-card-name">${escapeHtml(cardTitleCase(currentObject.name))}</div><div class="portrait-card-detail"><b>Type</b><span>${escapeHtml(cardTitleCase(objectRoleLabel(role)))}</span></div><div class="portrait-card-detail"><b>Status</b><span>${escapeHtml(cardTitleCase(state))}</span></div><div class="portrait-card-detail"><b>Change</b><span>${escapeHtml(cardTitleCase(change))}</span></div></div></article>`;
        }
        inventoryPanel.innerHTML = `<div class="agent-panel-shell"><div class="agent-card-pair">${agentCard}${roomCardHtml}</div><section class="agent-inventory-middle"><div class="agent-inventory-bar"><strong>Inventory</strong><span>${sourceItems.length} carried</span></div><div class="agent-inventory-scroll">${inventoryRows}</div></section><section class="current-object-zone"><div class="current-object-title">Current Object</div>${objectCard}</section></div>`;
        inventoryPanel.querySelectorAll('.inventory-select-item').forEach(btn => btn.addEventListener('click', () => {
            const name = String(btn.dataset.objectName || '');
             if (name) {
                selectedInventoryObjectByAgent.set(activeInventoryCharacter, name);
                renderInventory(lastLiveState || {});
            }
        }));
        requestAnimationFrame(() => fitCardText(inventoryPanel));
        setPinnedLegend(inventoryLegend, inventoryFrame, '', []);
        layoutInventoryFrame();
    }

    static refreshAgentThumbnailSources() {
        ifQuerySelectorAll('#inventory-tabs .inventory-tab').forEach(btn=>{
            const img=btn.querySelector('img');
            if (img) {
                img.src=agentThumbnailUrl(String(btn.dataset.inventoryCharacter||'Player'));
            }
        });
    }

    static renderStatus(liveState) {
        liveState = liveState || {};
        if (CIFRuntime.browserOwnsSession() && liveState.player_session) {
            const player = liveState.player_session;
            liveState = {...liveState, current_location:player.current_location||'Unknown', current_room_role:'player',
                current_room_flags:[], room_contents:player.room_contents||[], known_exits:player.known_exits||[],
                known_puzzles:player.known_puzzles||[], last_command:player.last_command||'', last_response:player.last_response||'',
                status:{...(liveState.status||{}), command_activity:'player', current_command:player.last_command||'',
                    commands_issued:player.commands_issued||0, commands_completed:player.commands_issued||0,
                    traversed_rooms:player.rooms_found||'0 / 0'}};
        }
        const status = liveState.status || {}, locationName = liveState.current_location || 'Unknown', role = String(liveState.current_room_role || 'ordinary'), flags = liveState.current_room_flags || [], phase = String(status.command_activity || 'idle').toLowerCase(), activePhase = ['planning', 'trying', 'waiting'].includes(phase), activityText = status.current_command ? `${phase.toUpperCase()}: ${status.current_command}` : phase.toUpperCase(), metrics = [['Current Location', locationName], ['Map State', role], ['Room Flags', flags.join(', ') || '\u2014'], [uiString('solutions_loaded_label'), status.story_solution_count || 0], ['Commands issued', status.commands_issued || 0], ['Commands completed', status.commands_completed || 0], ['Commands / min', status.commands_per_minute || 0], ['Planning cycles', status.planning_cycles || 0], ['Command activity', activityText], ['Unique state/actions', status.attempted_actions || 0], ['Traversal states', status.state_count || 0], ['Transitions', status.transition_count || 0], ['Traversed rooms', status.traversed_rooms || '0 / 0'], ['Frontier', status.frontier || 0], ['Fallback', status.fallback || 0], ['Attempts since new room', status.attempts_since_room || 0], ['Max depth', status.max_depth || 0]];
        let body = '<div class="panel-heading">Status</div><div class="panel-kv">' + metrics.map(([k, v]) => `<div class="panel-key">${escapeHtml(k)}</div><div class="panel-value${k === 'Command activity' && activePhase ? ' command-activity-live' : ''}">${escapeHtml(v)}</div>`).join('') + '</div>';
        for (const [title, vals] of [['Current Room Contents', liveState.room_contents || []], ['Current Room Known Exits', liveState.known_exits || []], ['Current Room Known Puzzles', liveState.known_puzzles || []]])
            body += `<div class="panel-section-heading">${title}</div><ul class="panel-bullet-list">${(vals.length ? vals : ['\u2014 none known \u2014']).map(v => `<li>${escapeHtml(v)}</li>`).join('')}</ul>`;
        body += `<div class="panel-section-heading">Last Command</div><div class="panel-command">${escapeHtml(liveState.last_command || '\u2014')}</div><div class="panel-section-heading">Last Response</div><div>${escapeHtml(liveState.last_response || '\u2014')}</div>`;
        propertyPanel.innerHTML = `<div class="panel-main">${body}</div>`;
        setPinnedLegend(propertyLegend, propertyFrame, 'Map State / Flags', mapStateLegend.map(([_key, label, color]) => [label, color]));
    }

    static hitlBase() {
        return runtimeAssetBase();
    }

    static sessionEventHtml(row) {
        const kind = String(row.kind || '').toLowerCase();
        const sessionLineHtml = (value, { filterProtocolNoise = false } = {}) => {
            let text = String(value || '').replace(/\r\n?/g, '\n').replace(/\\n/g, '\n');
            if (filterProtocolNoise) {
                // Interpreter prompt/framing markers are transport protocol, not
                // story transcript. Filter only the presentation copy; the
                // persisted event/transcript remains byte-for-byte authoritative.
                text = text.split('\n').filter(line => {
                    const marker = line.trim();
                    return marker !== '>' && marker !== 'EOT';
                }).join('\n');
            }
            return escapeHtml(text).replace(/\n/g, '<br>');
        };
        if (kind === 'command') {
            const command = sessionLineHtml(row.command || row.text);
            return command ? `<div class="session-event session-kind-command"><div class="session-event-command">&gt; ${command}</div></div>` : '';
        }
        const response = sessionLineHtml(row.text || row.response, { filterProtocolNoise: true });
        return response ? `<div class="session-event session-game session-kind-response"><div class="session-event-text">${response}</div></div>` : '';
    }

    static renderSession() {
        const selectedGameState = ifplayerFrobozzMode() ? (unifiedWorldStates[activeGameKey()] || {}) : {};
        const selectedPrimaryCached = (selectedGameState.primary_session && typeof selectedGameState.primary_session === 'object') ? selectedGameState.primary_session : {};
        const selectedPrimaryLive = (lastLiveState && lastLiveState.primary_session && typeof lastLiveState.primary_session === 'object') ? lastLiveState.primary_session : {};
        const selectedPrimarySession = { ...selectedPrimaryCached, ...selectedPrimaryLive };
        // Empty live fields are not newer facts.  Preserve the startup/resume seed
        // captured before an inactive world was spun down.
        for (const key of ['current_room','current_location','last_command','last_response']) {
            if (!String(selectedPrimarySession[key] || '').trim() && String(selectedPrimaryCached[key] || '').trim()) {
                selectedPrimarySession[key] = selectedPrimaryCached[key];
            }
        }
        if ((!Array.isArray(selectedPrimarySession.events) || !selectedPrimarySession.events.length) && Array.isArray(selectedPrimaryCached.events)) {
            selectedPrimarySession.events = selectedPrimaryCached.events;
        }
        if (activeSessionAgent !== 'Player' && Object.keys(selectedPrimarySession).length) {
            const primarySession = selectedPrimarySession;
            const primaryName = String(primarySession.agent || (lastLiveState&&lastLiveState.primary_agent) || selectedGameState.primary_agent || primaryAgentForGame(activeGameKey()));
            if (primaryName === activeSessionAgent) {
                const seedEvents = Array.isArray(primarySession.events) ? primarySession.events : [];
                if (seedEvents.length) {
                    sessionEvents = [
                        ...sessionEvents.filter(row => String(row.agent || '') !== activeSessionAgent || Number(row.id || 0) > 0),
                        ...seedEvents.filter(seed => !sessionEvents.some(row =>
                            String(row.agent || '') === activeSessionAgent &&
                            String(row.kind || '') === String(seed.kind || '') &&
                            String(row.command || row.text || '') === String(seed.command || seed.text || '') &&
                            String(row.response || row.text || '') === String(seed.response || seed.text || '')
                        )),
                    ];
                }
            }
        }
        // Browser JavaScript Z-machine owns one shared VM/session. Its event stream records the
        // actor for every turn, so Session consumes it for whichever actor is
        // selected instead of reading stale Python-era primary_session state.
        const browserSession = (CIFRuntime.browserOwnsSession() && lastLiveState && lastLiveState.player_session)
            ? lastLiveState.player_session : null;
        if (browserSession) {
            const player = browserSession;
            const allBrowserEvents = Array.isArray(player.events) ? player.events : [];
            // Player is the follower of the shared protagonist VM. While a
            // specialist leads, selecting Player must show the same live story
            // transcript rather than freezing at the pre-Lead greeting. Agent
            // tabs remain filtered so they still show their own authored turns.
            const playerEvents = activeSessionAgent === 'Player'
                // Follow is continuous across CCA/Zork boundaries. Render the
                // browser presentation accumulator rather than only the current
                // world's session snapshot, which resets at each story transition.
                ? ((window.CINTERFORGE_IF_PLAYER_FOLLOW_TRANSCRIPT || {}).events || allBrowserEvents.map(row => ({...row, lead_agent:String(row.agent || row.speaker || 'Player'), agent:'Player'})))
                : allBrowserEvents.filter(row => String(row.agent || 'Player') === activeSessionAgent);
            const story = String(player.story_title || 'Interactive Fiction');
            const welcomeTemplate = uiString('player_welcome', '');
            const welcomeText = welcomeTemplate ? welcomeTemplate.replace('{story}', story) : '';
            // The real interpreter greeting is persisted as Player history on a new
            // game. Only use the generic presentation welcome when no durable Player
            // transcript exists (legacy/incomplete state), never in front of it.
            const welcomeEvent = (activeSessionAgent === 'Player' && !playerEvents.length && welcomeText) ? [{agent:'Player', speaker:'System', kind:'game', text:welcomeText, timestamp:''}] : [];
            sessionEvents = [...sessionEvents.filter(row => String(row.agent || '') !== activeSessionAgent), ...welcomeEvent, ...playerEvents];
        }

        if (stageMode === 'rpg') {
            window.CIFPlayerRPG?.RenderChatTranscript?.();
        }
        // Session is a presentation of the one live game session.  It may be
        // the dedicated Session stage or an overlay over Test/RPG.  Never gate
        // transcript/save rendering on stageMode: doing so created a second,
        // visually empty "session" whenever Z opened over the live game.
        const sessionOverlayVisible = ifGetElementById('if_root')?.classList.contains('if_session-overlay') === true;
        if (!sessionHistory || !sessionQuestions || (stageMode !== 'session' && !sessionOverlayVisible))
            return;
        // A Player command is executed against the durable VM state before the
        // authoritative child snapshot is published.  Heartbeats can continue
        // during that transaction; do not let an intermediate restore/startup
        // observation replace the already-visible Player transcript.  The POST
        // response below carries the completed Player state and renders it once.
        if (activeSessionAgent === 'Player' && playerCommandInFlight)
            return;
        const wasNearBottom = sessionHistory.scrollHeight - sessionHistory.scrollTop - sessionHistory.clientHeight < 80;
        let allAgentRows = sessionEvents.filter(row => String(row.agent || 'Agatha') === activeSessionAgent);
        /* In unified all-mode the interpreter launch/restore prose is the startup
           transcript.  Do not replay traversal bootstrap diagnostics (LOOK,
           INVENTORY, QUIT, confirmation answers) from older HumanLoop history into
           the actor's Session.  The primary_session seed is captured without parser
           commands and leaves the runnable VM state untouched.  Once gameplay emits
           a newer primary_session, that same authoritative channel replaces this
           seed naturally. */
        if (!browserSession && ifplayerFrobozzMode() && activeSessionAgent !== 'Player' && Object.keys(selectedPrimarySession).length) {
            const primaryName = String(selectedPrimarySession.agent || primaryAgentForGame(activeGameKey()));
            const seedEvents = Array.isArray(selectedPrimarySession.events) ? selectedPrimarySession.events : [];
            if (primaryName === activeSessionAgent && seedEvents.length) {
                allAgentRows = seedEvents.slice();
            }
        }
        /* A freshly initialized/resumed all-mode specialist must never present an
           empty Session panel.  The authoritative traversal state carries the
           disposable startup LOOK response even if an older checkpoint predates
           HumanLoop JSONL persistence, so expose that exact response as history. */
        if (ifplayerFrobozzMode() && activeSessionAgent !== 'Player' && activeSessionAgent === primaryAgentForGame(activeGameKey()) && !allAgentRows.length && lastLiveState) {
            const probe=(lastLiveState.startup_probe&&typeof lastLiveState.startup_probe==='object')?lastLiveState.startup_probe:{};
            const command=String(probe.command||lastLiveState.last_command||'').trim();
            const response=String(probe.response||lastLiveState.last_response||'').trim();
            if(command||response){
                allAgentRows=[];
                if(command)allAgentRows.push({id:-2,agent:activeSessionAgent,kind:'command',command,text:command});
                if(response)allAgentRows.push({id:-1,agent:activeSessionAgent,kind:'response',command,text:response,response});
            }
        }
        let currentStart = -1;
        for (let i = allAgentRows.length - 1; i >= 0; --i) {
            if (String(allAgentRows[i].kind || '').toLowerCase() === 'session_start') { currentStart = i;
             break;
             }
        }
        const currentAgentRows = currentStart >= 0 ? allAgentRows.slice(currentStart + 1) : allAgentRows;
        let agentRows = currentAgentRows.filter(row => {
            const kind = String(row.kind || '').toLowerCase();
            return kind === 'command' || kind === 'response' || kind === 'game';
        });
        /* HumanLoop may contain a session_start row with no persisted command rows
           yet (especially on legacy/resumed saves).  Do not let that delimiter erase
           the authoritative startup/resume observation supplied by primary_session;
           that was the visible "Agatha flashes, then clears" regression. */
        if (!agentRows.length && activeSessionAgent !== 'Player' && Object.keys(selectedPrimarySession).length) {
            const primarySession = selectedPrimarySession;
            const primaryName = String(primarySession.agent || (lastLiveState&&lastLiveState.primary_agent) || selectedGameState.primary_agent || primaryAgentForGame(activeGameKey()));
            if (primaryName === activeSessionAgent) {
                agentRows = (Array.isArray(primarySession.events) ? primarySession.events : []).filter(row => {
                    const kind = String(row.kind || '').toLowerCase();
                    return kind === 'command' || kind === 'response' || kind === 'game';
                });
            }
        }
        const agentQuestions = sessionPendingQuestions.filter(q => String(q.agent || q.speaker || 'Agatha') === activeSessionAgent);
        sessionAgentTabs.forEach(btn => { const name = String(btn.dataset.sessionAgent || 'Player'), pending = sessionPendingQuestions.some(q => String(q.agent || q.speaker || 'Agatha') === name);
            btn.classList.toggle('active', name === activeSessionAgent);
            btn.textContent = `${name}${pending ? ' (?)' : ''}`;
            });
        if (sessionTitle)
            sessionTitle.textContent = `${activeSessionAgent} Session`;
        if (sessionInput)
            sessionInput.placeholder = activeSessionAgent === 'Player' ? 'Enter a game command\u2026' : `Talk to ${activeSessionAgent}\u2026${activeSessionAgent === 'Agatha' ? '  /vocab add GROUP word or phrase' : ''}`;
        if (playerSaveControls)
            playerSaveControls.style.display = activeSessionAgent === 'Player' ? 'flex' : 'none';
        sessionHistory.innerHTML = agentRows.length ? agentRows.map(sessionEventHtml).join('') : `<div class="session-empty">No ${escapeHtml(activeSessionAgent)} session history yet.</div>`;
        sessionQuestions.innerHTML = agentQuestions.map(q => `<article class="session-question"><div class="session-question-title"><b>${escapeHtml(activeSessionAgent)}:</b> ${escapeHtml(q.text || 'I have a question')}</div><div class="session-question-choices">${(q.choices || []).map(c => `<button type="button" data-question-id="${escapeHtml(q.question_id || '')}" data-answer="${escapeHtml(c.key || '')}"><b>${escapeHtml(String(c.key || '').toUpperCase())}</b> ${escapeHtml(c.label || '')}</button>`).join('')}</div></article>`).join('');
        sessionQuestions.querySelectorAll('button[data-question-id]').forEach(btn => btn.addEventListener('click', () => answerHumanQuestion(btn.dataset.questionId, btn.dataset.answer)));
        if (wasNearBottom || !sessionHistory.dataset.initialized) {
            sessionHistory.scrollTop = sessionHistory.scrollHeight;
            sessionHistory.dataset.initialized = '1';
        }
        if (sessionConnection) {
            const pending = sessionPendingQuestions.length;
            const connected = !!hitlBase() || !!window.CINTERFORGE_IF_RESOURCE_ONLY;
            // Normal connected state needs no status chrome.  Only surface a
            // real pending human question or a control-plane error.
            sessionConnection.textContent = !connected
                ? 'Traversal control unavailable'
                : (pending > 0 ? `${pending} question${pending === 1 ? '' : 's'} pending` : '');
            sessionConnection.hidden = connected && pending === 0;
        }
    }

    static async loadHumanSession() {
        // Session history is browser-owned with the Bocfel VM.  Pull the shared
        // Player/Lead transcript directly; the optional authoring backend must
        // never be required for Follow or Lead presentation.
        if (CIFRuntime.browserOwnsSession()) {
            if (sessionLoading) {
                return;
            }
            sessionLoading = true;
            try {
                const body = await CIFRuntime.playerSession();
                if (!lastLiveState || typeof lastLiveState !== 'object') lastLiveState = {};
                if (body.player_session) {
                    lastLiveState.player_session = body.player_session;
                }
                const events = Array.isArray(body.player_session && body.player_session.events) ? body.player_session.events : [];
                sessionEvents = events.map(row => ({...row}));
                sessionLastEventId = events.reduce((value, row) => Math.max(value, Number(row.id || 0)), 0);
                sessionPendingQuestions = [];
                renderSession();
            } finally { sessionLoading = false;
             }
            return;
        }
        const base = hitlBase();
        if (!base || sessionLoading)
            return;
        sessionLoading = true;
        try {
            let cursor = sessionLastEventId, latest = cursor, pages = 0;
            const known = new Set(sessionEvents.map(row => Number(row.id || 0)));
            do {
                const r = await fetch(`${base}/history?after=${cursor}&limit=5000`, { cache: 'no-store' }), body = await r.json();
                if (!r.ok || body.ok === false)
                    throw new Error(body.error || `HTTP ${r.status}`);
                const incoming = Array.isArray(body.events) ? body.events : [];
                for (const row of incoming) {
                    const id = Number(row.id || 0);
                    if (!known.has(id)) {
                        known.add(id);
                        sessionEvents.push(row);
                    }
                }
                cursor = Math.max(cursor, Number(body.last_event_id || cursor));
                latest = Math.max(cursor, Number(body.latest_event_id || cursor));
                sessionPendingQuestions = Array.isArray(body.pending_questions) ? body.pending_questions : [];
                pages += 1;
            } while (cursor < latest && pages < 20);
            sessionLastEventId = cursor;
            renderSession();
            if (activePanel === 'learnings')
                loadLearnings(true);
        }
        catch (err) {
            if (sessionConnection)
                sessionConnection.textContent = `Session reconnecting: ${err.message || err}`;
            const before = runtimeControlPort();
            await reloadRuntimeBootstrap();
            const after = runtimeControlPort();
            if (after && after !== before)
                setTimeout(() => loadHumanSession(), 0);
            else if (sessionConnection)
                sessionConnection.textContent = `Session unavailable: ${err.message || err}`;
        }
        finally {
            sessionLoading = false;
        }
    }

    static async loadPlayerSaves() {
        if (!playerSaveSelect) {
            return;
        }
        try {
            const body = await CIFRuntime.playerSaves();
            const previous = playerSaveSelect.value;
            const saves = Array.isArray(body.saves) ? body.saves : [];
            playerSaveSelect.innerHTML = saves.length
                ? saves.map(row => `<option value="${escapeHtml(row.id || '')}">${escapeHtml(row.label || row.id || '')} \u00b7 ${escapeHtml(row.location || 'Unknown')}</option>`).join('')
                : '<option value="">\u2014 no manual saves \u2014</option>';
            if (saves.some(row => String(row.id || '') === previous)) {
                playerSaveSelect.value = previous;
            }
            playerSaveRestore.disabled = !saves.length;
            playerSaveDelete.disabled = !saves.length;
        } catch (error) {
            playerSaveSelect.innerHTML = '<option value="">\u2014 saves unavailable \u2014</option>';
            if (playerSaveRestore) {
                playerSaveRestore.disabled = true;
            }
            if (playerSaveDelete) {
                playerSaveDelete.disabled = true;
            }
        }
    }

    static async ensureInitialPlayerSave() {
        if (!playerSaveSelect || activeSessionAgent !== 'Player') {
            return;
        }
        try {
            const body = await CIFRuntime.playerSaves();
            const saves = Array.isArray(body.saves) ? body.saves : [];
            if (!saves.length) {
                await CIFRuntime.playerSave();
            }
            await loadPlayerSaves();
        } catch (error) {
            setLiveIndicator(`${uiString('player_autosave_unavailable')}: ${error.message || error}`);
        }
    }

    static async playerSaveAction(action) {
        try {
            let body = {};
            if (action !== 'save' && action !== 'new') {
                const id = String(playerSaveSelect && playerSaveSelect.value || '');
                if (!id) {
                    return;
                }
                body.id = id;
            }
            let result;
            if (action === 'new' && ifplayerFrobozzMode()) {
                await newUnifiedGame();
                result = {ok:true, player_session:(lastLiveState || {}).player_session || {}};
            } else {
                if (action === 'new') {
                    result = await CIFRuntime.playerNew();
                }
                else if (action === 'save') result = await CIFRuntime.playerSave();
                else if (action === 'restore') result = await CIFRuntime.playerRestore(body.id);
                else if (action === 'delete') result = await CIFRuntime.playerDelete(body.id);
                else throw new Error(`Unsupported browser Player save action: ${action}`);
            }
            if (result.player_session && lastLiveState) {
                lastLiveState.player_session = result.player_session;
            }
            if (action === 'new' && window.CIFAgents) {
                CIFAgents.resetRunTimer();
            }
            await loadPlayerSaves();
            if (action === 'restore' || action === 'new') {
                // Session/Play is browser-owned.  Do not overwrite a freshly
                // restored Bocfel session with the frozen ifplayer_live.json (or
                // revive a legacy Python heartbeat) after New/Restore.  The browser
                // VM result above is the authoritative state for this operation.
                if (!lastLiveState || typeof lastLiveState !== 'object') lastLiveState = {};
                if (result.player_session) {
                    lastLiveState.player_session = result.player_session;
                }
                CIFAgents._lastPlayerSessionPresentationSignature = '';
                renderSession();
                renderInventory(lastLiveState || {});
                renderPropertyPanel();
            } else {
                CIFAgents._lastPlayerSessionPresentationSignature = '';
                renderSession();
                renderInventory(lastLiveState || {});
                renderPropertyPanel();
            }
            setLiveIndicator(action === 'save' ? 'Player save created' : action === 'restore' ? 'Player save restored' : action === 'new' ? uiString(ifplayerFrobozzMode() ? 'all_mode_new_game_status' : 'player_new_game_status', ifplayerFrobozzMode() ? 'New unified game started; all four Player/agent sessions reset and synchronized.' : 'New Player game started') : 'Player save deleted');
        } catch (error) {
            setLiveIndicator(`${action === 'new' ? uiString(ifplayerFrobozzMode() ? 'all_mode_new_game_failed' : 'player_new_game_failed', ifplayerFrobozzMode() ? 'New unified game failed' : 'New Player game failed') : `Player save ${action} failed`}: ${error.message || error}`);
        }
    }

    static updateSpecialistSessionControls(_liveState) {
        const signature = String(activeSessionAgent || '');
        if (signature === CIFPanels._lastSpecialistControlSignature) {
            return;
        }
        CIFPanels._lastSpecialistControlSignature = signature;
        specialistSessionToggles.forEach(button => {
            const name = String(button.dataset.sessionAgent || '');
            const active = name === activeSessionAgent;
            if (button.classList.contains('active') !== active) {
                button.classList.toggle('active', active);
            }
            const pressed = active ? 'true' : 'false';
            if (button.getAttribute('aria-pressed') !== pressed) {
                button.setAttribute('aria-pressed', pressed);
            }
            if (button.textContent !== name) {
                button.textContent = name;
            }
            const title = `${name} Session`;
            if (button.title !== title) {
                button.title = title;
            }
            if (button.disabled) {
                button.disabled = false;
            }
        });
    }

    /**
     * selectSessionAgent()
     *
     * Selects which persistent agent session is presented. This is presentation
     * only: session selectors never start, stop, pause, or resume any runtime.
     * The master Play/Solve controls remain the sole execution authority.
     *
     * @param {*} name Agent session to present.
     * @returns {Promise<void>} Resolves after the selected session is rendered.
     */
    static async selectSessionAgent(name) {
        const target = String(name || 'Player');
        activeSessionAgent = target;
        if (sessionHistory) {
            sessionHistory.dataset.initialized = '';
        }

        if (ifplayerFrobozzMode()) {
            const game = viewedGameForActor(target);
            if (game && game !== activeGameKey()) {
                await switchUnifiedGame(game);
                const states = await loadUnifiedWorldStates([game]);
                if (states && states[game]) {
                    lastLiveState = states[game];
                }
            }
        }

        await loadHumanSession();
        renderSession();
        updateSpecialistSessionControls(lastLiveState || {});
        if (target === 'Player') {
            await loadPlayerSaves();
        }
        if (sessionInput) {
            try { sessionInput.focus({preventScroll:true});
             } catch (_) { try { sessionInput.focus();
             } catch (_) {
                 }
             }
        }
    }

    static async sendHumanMessage(text) {
        if (activeSessionAgent === 'Player') {
            const command = String(text || '').trim();
            if (!command || playerCommandInFlight) {
                return;
            }
            if (sessionInput) {
                sessionInput.value = '';
            }
            const currentPlayerSession = (lastLiveState || {}).player_session || {};
            const backward = backwardTransitionForCommand(command, currentPlayerSession);
            const forward = forwardTransitionForCommand(command, currentPlayerSession);
            if (backward) {
                playerCommandInFlight = true;
                if (sessionSend) {
                    sessionSend.disabled = true;
                }
                try { await CIFRuntime.transitionToGame(backward.to, {backward:true});
                 }
                finally {
                    playerCommandInFlight = false;
                    if (sessionSend) {
                        sessionSend.disabled = false;
                    }
                    renderSession();
                    if (sessionInput) { try { sessionInput.focus({preventScroll:true});
                     } catch (_) {
                         }
                     }
                }
                return;
            }
            playerCommandInFlight = true;
            if (sessionSend) {
                sessionSend.disabled = true;
            }
            try {
                const payload = await CIFRuntime.playerCommand(command);
                if (payload.ok === false) {
                    const detail = payload.error || 'Browser JavaScript Z-machine command failed';
                    console.error('[ifplayer session] Player command rejected', {command, detail, payload});
                    setLiveIndicator(`Player command failed: ${detail}`);
                    throw new Error(detail);
                }
                console.info('[ifplayer session] Browser JavaScript Z-machine command accepted', {command});

                // /player/command already returns the authoritative completed
                // Player state.  Consume it directly instead of rebuilding the
                // SVG, reparsing the full graph, and refetching panel data for
                // every typed command.  The topology is static here; marker,
                // inventory, property and Session presentation can update from
                // the returned state immediately.
                if (payload.player_session) {
                    if (!lastLiveState || typeof lastLiveState !== 'object') lastLiveState = {};
                    lastLiveState.player_session = payload.player_session;
                    playerSessionCommandFloor = Math.max(playerSessionCommandFloor, Number(payload.player_session.commands_issued || 0));
                    if (ifplayerFrobozzMode() && forward) {
                        await CIFRuntime.transitionToGame(forward.to, {backward:false});
                    } else if (ifplayerFrobozzMode() && payload.player_session.story_complete) {
                        // Score completion remains a conservative fallback for a
                        // title whose verified ending metadata predates the
                        // explicit configured boundary. Normal Frobozz crossings
                        // use the precise command/location pair above.
                        await advanceCompletedStory(lastLiveState || {});
                    }
                }
            } catch (error) {
                console.error('Player interpreter command failed', {command, error});
            } finally {
                playerCommandInFlight = false;
                if (sessionSend) {
                    sessionSend.disabled = false;
                }
                renderSession();
                renderInventory(lastLiveState || {});
                renderPropertyPanel(lastLiveState || {});
                if (stageMode === 'graph') updatePlayer(lastLiveState || {});
                if (stageMode === 'map') updateMapLive(lastLiveState || {});
                if (sessionInput) {
                    try { sessionInput.focus({preventScroll:true});
                        } catch (_) { try { sessionInput.focus();
                        } catch (_) {
                            }
                        }
                }
            }
            return;
        }

        const base = hitlBase(), clean = String(text || '').trim();
        if (!base || !clean)
            return;
        sessionSend.disabled = true;
        try {
            const r = await fetch(`${base}/message`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: clean, agent: activeSessionAgent }), cache: 'no-store' }), body = await r.json().catch(() => ({}));
            if (!r.ok || body.ok === false)
                throw new Error(body.error || `HTTP ${r.status}`);
            sessionInput.value = '';
            await loadHumanSession();
            if (body.kind === 'vocabulary' && activePanel === 'vocabulary')
                await loadVocabulary(true);
        }
        catch (err) {
            setLiveIndicator(`Human input failed: ${err.message || err}`);
        }
        finally {
            sessionSend.disabled = false;
            sessionInput.focus();
        }
    }

    static async answerHumanQuestion(questionId, answer) {
        const base = hitlBase();
        if (!base)
            return;
        try {
            const r = await fetch(`${base}/answer`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question_id: questionId, answer }), cache: 'no-store' }), body = await r.json().catch(() => ({}));
            if (!r.ok || body.ok === false)
                throw new Error(body.error || `HTTP ${r.status}`);
            await loadHumanSession();
        }
        catch (err) {
            setLiveIndicator(`Answer failed: ${err.message || err}`);
        }
    }

    static renderVocabulary() {
        if (activePanel !== 'vocabulary')
            return;
        setPinnedLegend(propertyLegend, propertyFrame, '', []);
        const filter = String(vocabularyFilter || '').trim().toLowerCase(), groups = vocabularyGroups.filter(g => !filter || String(g.name || '').toLowerCase().includes(filter) || (g.items || []).some(v => String(v).toLowerCase().includes(filter)));
        const vds=worldDataset(activeGameKey(),'vocabulary');
        const byName=new Map(Object.entries((vds&&vds.records)||{}).map(([id,r])=>[String((r&&r.name)||'').casefold?String((r&&r.name)||'').casefold():String((r&&r.name)||'').toLowerCase(),{id,rec:r}]));
        const selectedV=(vds&&vds.records&&vds.records[selectedVocabularyWorldId])||null;
        const categoryEditor=selectedV?`<div class="vocabulary-world-editor"><b>${escapeHtml(selectedV.name||'')}</b><span id="vocabulary-category-slot"></span></div>`:'';
        propertyPanel.innerHTML = `<div class="panel-main vocabulary-browser"><div class="panel-heading">Vocabulary <span class="vocabulary-count">${groups.length}/${vocabularyGroups.length} groups</span></div>${categoryEditor}<input id="vocabulary-filter" class="vocabulary-filter" type="search" placeholder="Filter groups, words, phrases\u2026" value="${escapeHtml(vocabularyFilter)}"><div class="vocabulary-groups">${groups.map(g => `<details class="vocabulary-group" ${filter ? 'open' : ''}><summary><span>${escapeHtml(g.name || '')}</span><small>${Number(g.count || 0)} \u00b7 ${escapeHtml(g.kind || '')}${g.editable ? ' \u00b7 editable' : ''}</small></summary><div class="vocabulary-items">${(g.items || []).map(v => {const hit=byName.get(String(v).toLowerCase());
            return `<button type="button" class="vocabulary-item vocabulary-world-item" data-world-id="${escapeHtml(hit?hit.id:'')}">${escapeHtml(v)}</button>`;
            }).join('')}</div>${g.editable ? `<form class="vocabulary-add" data-group="${escapeHtml(g.name || '')}"><input type="text" placeholder="Add word or phrase"><button type="submit">Add</button></form>` : '<div class="vocabulary-readonly">Derived/read-only; edit its source group.</div>'}</details>`).join('')}</div></div>`;
        if(selectedV){const slot=propertyPanel.querySelector('#vocabulary-category-slot');
            const sel=worldCategorySelect(activeGameKey(),'vocabulary',selectedVocabularyWorldId,selectedV.category);
            if (slot&&sel) {
                slot.appendChild(sel);
            }
            }
        propertyPanel.querySelectorAll('.vocabulary-world-item[data-world-id]').forEach(btn=>btn.addEventListener('click',()=>{if(!btn.dataset.worldId)return;
            selectedVocabularyWorldId=btn.dataset.worldId;
            renderVocabulary();
            }));
        const filterInput = propertyPanel.querySelector('#vocabulary-filter');
        filterInput && filterInput.addEventListener('input', e => {
            vocabularyFilter = String(e.target.value || '');
             renderVocabulary();
             requestAnimationFrame(() => {
                const next = propertyPanel.querySelector('#vocabulary-filter');
                 if (next) {
                    next.focus();
                    next.setSelectionRange(next.value.length, next.value.length);
                }
            });
        });
        propertyPanel.querySelectorAll('form.vocabulary-add').forEach(form => form.addEventListener('submit', async (e) => {
            e.preventDefault();
                const input = form.querySelector('input'), term = String(input && input.value || '').trim();
                if (!term)
                return;
                 await addVocabularyTerm(String(form.dataset.group || ''), term);
        }));
    }

    static async loadVocabulary(force = false) {
        const base = hitlBase();
        if (vocabularyLoading || (!force && vocabularyGroups.length))
            return;
        if (!window.CINTERFORGE_IF_RESOURCE_ONLY && !base)
            return;
        vocabularyLoading = true;
        try {
            let body;
            if (window.CINTERFORGE_IF_RESOURCE_ONLY) {
                body = await storyResourceJson(activeGameKey(), 'vocabulary.json', {ok:true, groups:[]});
            } else {
                const r = await fetch(`${base}/vocabulary`, { cache: 'no-store' });
                body = await r.json();
                if (!r.ok || body.ok === false)
                    throw new Error(body.error || `HTTP ${r.status}`);
            }
            vocabularyGroups = Array.isArray(body.groups) ? body.groups : [];
            renderVocabulary();
        }
        catch (err) {
            propertyPanel.innerHTML = `<div class="panel-heading">Vocabulary</div><div class="panel-row-secondary">${escapeHtml(err.message || err)}</div>`;
        }
        finally {
            vocabularyLoading = false;
        }
    }

    static async addVocabularyTerm(group, term) {
        const base = hitlBase();
        if (!base)
            return;
        try {
            const r = await fetch(`${base}/vocabulary/add`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ group, term }), cache: 'no-store' }), body = await r.json().catch(() => ({}));
            if (!r.ok || body.ok === false)
                throw new Error(body.error || `HTTP ${r.status}`);
            vocabularyGroups = [];
            await loadVocabulary(true);
            await loadHumanSession();
            setLiveIndicator(`${body.result && body.result.added ? 'Added' : 'Already knew'} ${term} \u2192 ${group}`);
        }
        catch (err) {
            setLiveIndicator(`Vocabulary add failed: ${err.message || err}`);
        }
    }

    static learningKindLabel(row) {
        const category = String(row.category || '').trim();
        if (category)
            return category;
        const kind = String(row.kind || 'learning').replace(/^specialist_/, '').replaceAll('_', ' ');
        return kind.split(' ').map(word => word ? word[0].toUpperCase() + word.slice(1) : word).join(' ');
    }

    static renderLearnings() {
        if (activePanel !== 'learnings')
            return;
        setPinnedLegend(propertyLegend, propertyFrame, '', []);
        const sources = ['All', ...learningSources], rows = learningRows.filter(r => learningSource === 'All' || String(r.source || 'Unknown') === learningSource);
        propertyPanel.innerHTML = `<div class="panel-main learnings-browser"><div class="panel-heading">Learnings <span class="vocabulary-count">${rows.length}/${learningRows.length}</span></div><nav class="learning-source-tabs">${sources.map(src => `<button type="button" class="learning-source-tab ${src === learningSource ? 'active' : ''}" data-source="${escapeHtml(src)}">${escapeHtml(src)}</button>`).join('')}</nav><div class="learning-list">${rows.length ? rows.map(r => `<article class="learning-row ${r.deleted ? 'learning-retracted' : ''}"><button type="button" class="learning-delete" data-learning-id="${escapeHtml(r.id || '')}" title="Retract this learning but keep its history">\u00d7</button><div class="learning-meta"><b>${escapeHtml(r.source || 'Unknown')}</b>${String(r.source || '') === 'Agatha' ? ' learned' : ' taught Agatha'} \u00b7 ${escapeHtml(learningKindLabel(r))} \u00b7 ${escapeHtml(r.status || 'active')}${Number(r.count || 0) > 1 ? ` \u00b7 confirmed ${Number(r.count)} times` : ''}</div><div class="learning-statement">${escapeHtml(r.statement || '')}</div>${r.why ? `<div class="learning-why"><b>Why it matters:</b> ${escapeHtml(r.why)}</div>` : ''}${r.deleted ? `<div class="learning-retracted-label">RETRACTED${r.retracted_by ? ` by ${escapeHtml(r.retracted_by)}` : ''}</div>` : ''}</article>`).join('') : '<div class="session-empty">No learnings recorded yet.</div>'}</div></div>`;
        propertyPanel.querySelectorAll('.learning-source-tab').forEach(btn => btn.addEventListener('click', () => { learningSource = String(btn.dataset.source || 'All');
            renderLearnings();
            }));
        propertyPanel.querySelectorAll('.learning-delete').forEach(btn => btn.addEventListener('click', () => retractLearning(String(btn.dataset.learningId || ''))));
    }

    static async loadLearnings(force = false) {
        const base = hitlBase();
        if (learningsLoading || (!force && learningRows.length))
            return;
        if (!window.CINTERFORGE_IF_RESOURCE_ONLY && !base)
            return;
        learningsLoading = true;
        try {
            let body;
            if (window.CINTERFORGE_IF_RESOURCE_ONLY) {
                body = await storyResourceJson(activeGameKey(), 'learnings.json', {ok:true, learnings:[], sources:[]});
            } else {
                const r = await fetch(`${base}/learnings`, { cache: 'no-store' });
                body = await r.json();
                if (!r.ok || body.ok === false)
                    throw new Error(body.error || `HTTP ${r.status}`);
            }
            learningRows = Array.isArray(body.learnings) ? body.learnings : [];
            learningSources = Array.isArray(body.sources) ? body.sources : [];
            renderLearnings();
        }
        catch (err) {
            propertyPanel.innerHTML = `<div class="panel-heading">Learnings</div><div class="panel-row-secondary">Load failed: ${escapeHtml(err.message || err)}</div>`;
        }
        finally {
            learningsLoading = false;
        }
    }

    static async retractLearning(learningId) {
        const base = hitlBase();
        if (!base || !learningId)
            return;
        try {
            const r = await fetch(`${base}/learnings/retract`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ learning_id: learningId }), cache: 'no-store' }), body = await r.json().catch(() => ({}));
            if (!r.ok || body.ok === false)
                throw new Error(body.error || `HTTP ${r.status}`);
            learningRows = [];
            await loadLearnings(true);
            await loadHumanSession();
            setLiveIndicator('Learning retracted; historical record retained');
        }
        catch (err) {
            setLiveIndicator(`Learning retract failed: ${err.message || err}`);
        }
    }

    static SetSelectedWorldObject(selection) {
        window.CINTERFORGE_SELECTED_WORLD_OBJECT = selection || null;
        const selectedId = String(selection?.recordId || '');
        const selectedGame = String(selection?.game || '');
        const selectedName = String(selection?.name || '');
        document.querySelectorAll('.object-browser-row').forEach(row => {
            const rowId = String(row.dataset.worldObjectId || '');
            const rowGame = String(row.dataset.worldObjectGame || '');
            const storyMatch = !!selectedId && rowId === selectedId && (!selectedGame || rowGame === selectedGame);
            const testingMatch = !selectedId && !!selectedName && String(row.querySelector('.object-browser-name')?.textContent || '') === selectedName;
            const isSelected = storyMatch || testingMatch;
            row.classList.toggle('selected', isSelected);
            let label = row.querySelector('.world-object-selected-label');
            if (isSelected && !label) {
                label = document.createElement('strong');
                label.className = 'world-object-selected-label';
                label.style.color = '#fff';
                label.textContent = 'SELECTED';
                row.querySelector('.object-browser-copy')?.insertBefore(label, row.querySelector('.world-object-transform-editor'));
            } else if (!isSelected) {
                label?.remove?.();
            }
            if (!isSelected || !selection) return;
            const editor = row.querySelector('.world-object-transform-editor');
            if (!editor) return;
            const write = (group, axis, value) => {
                const input = editor.querySelector(`[data-world-transform="${group}.${axis}"]`);
                if (input && document.activeElement !== input && Number.isFinite(Number(value))) input.value = Number(value).toFixed(2);
            };
            for (const axis of ['x','y','z']) {
                write('position', axis, selection.position?.[axis]);
                write('rotation', axis, selection.rotationDegrees?.[axis]);
                write('scale', axis, selection.scale?.[axis]);
            }
        });
    }

    static ShowWorldObjectInspector(selection) {
        if (!selection) return;
        // Selecting a 3D asset should reveal the one authoritative inspector.
        // Reusing the World > Objects panel avoids a second floating editor and
        // keeps mouse/keyboard input outside the gameplay canvas.
        if (activePanel !== 'objects') {
            CIFPanels.switchPanel('objects');
            return;
        }
        const selectedId = String(selection.recordId || '');
        const selectedName = String(selection.name || '');
        const hasRow = [...propertyPanel.querySelectorAll('.object-browser-row')].some(row => {
            if (selectedId) return String(row.dataset.worldObjectId || '') === selectedId;
            return selectedName && String(row.querySelector('.object-browser-name')?.textContent || '') === selectedName;
        });
        if (!hasRow) {
            Promise.resolve(CIFPanels.renderObjectBrowser()).catch(error => console.error('[World Objects] inspector refresh failed', error));
        }
    }

    static transformEditorHtml(transform, attributes = '') {
        const value = number => Number.isFinite(Number(number)) ? Number(number).toFixed(2) : '';
        // These are Photoshop-style scrubby fields, not browser number steppers.
        // Drag the X/Y/Z label horizontally for coarse authoring, or type an exact
        // value into the text field.  Text inputs intentionally have no spinner UI.
        const field = (group, axis, number) => `<label data-world-scrub="${group}.${axis}" title="Drag left/right to scrub · Shift = 10×" style="display:flex;align-items:center;gap:3px;cursor:ew-resize"><span style="width:10px;text-transform:uppercase">${axis}</span><input type="text" inputmode="decimal" data-world-transform="${group}.${axis}" value="${value(number)}" style="width:52px;background:#111923;color:#fff;border:1px solid #607080;padding:2px;cursor:text"></label>`;
        return `<div class="world-object-transform-editor" ${attributes} style="margin-top:6px;padding:6px;border:1px solid rgba(255,255,255,.18);border-radius:4px;background:rgba(255,255,255,.04);font:10px/1.35 ui-monospace,SFMono-Regular,Menlo,monospace">
            <div style="display:flex;gap:5px;align-items:center;margin:2px 0"><span style="width:46px">POS</span>${field('position','x',transform?.position?.x)}${field('position','y',transform?.position?.y)}${field('position','z',transform?.position?.z)}</div>
            <div style="display:flex;gap:5px;align-items:center;margin:2px 0"><span style="width:46px">ROT</span>${field('rotation','x',transform?.rotationDegrees?.x)}${field('rotation','y',transform?.rotationDegrees?.y)}${field('rotation','z',transform?.rotationDegrees?.z)}</div>
            <div style="display:flex;gap:5px;align-items:center;margin:2px 0"><span style="width:46px">SCALE</span>${field('scale','x',transform?.scale?.x)}${field('scale','y',transform?.scale?.y)}${field('scale','z',transform?.scale?.z)}</div>
        </div>`;
    }

    static readTransformEditor(editor) {
        const read = (group, axis) => Number(editor.querySelector(`[data-world-transform="${group}.${axis}"]`)?.value);
        return {
            position: {x:read('position','x'), y:read('position','y'), z:read('position','z')},
            rotationDegrees: {x:read('rotation','x'), y:read('rotation','y'), z:read('rotation','z')},
            scale: {x:read('scale','x'), y:read('scale','y'), z:read('scale','z')}
        };
    }

    static bindTransformEditor(editor, apply) {
        if (!editor) return;
        // Inputs are editor chrome. Never allow their pointer/key events to become
        // gameplay gestures or viewport selection.
        for (const type of ['pointerdown','pointerup','click','dblclick','contextmenu','wheel']) {
            editor.addEventListener(type, event => event.stopPropagation());
        }
        editor.addEventListener('keydown', event => event.stopPropagation());
        const commit = () => apply(CIFPanels.readTransformEditor(editor));
        editor.querySelectorAll('[data-world-transform]').forEach(input => {
            input.addEventListener('change', commit);
            input.addEventListener('input', commit);
        });
        for (const label of editor.querySelectorAll('[data-world-scrub]')) {
            label.addEventListener('pointerdown', event => {
                if (event.target?.tagName === 'INPUT') return;
                event.preventDefault();
                event.stopPropagation();
                const key=String(label.dataset.worldScrub||'');
                const input=editor.querySelector(`[data-world-transform="${key}"]`);
                if (!input) return;
                const startX=event.clientX;
                const startValue=Number(input.value)||0;
                const group=key.split('.')[0];
                const baseStep=group==='rotation'?.5:(group==='scale'?.005:.05);
                const move=moveEvent=>{
                    moveEvent.preventDefault();
                    moveEvent.stopPropagation();
                    const multiplier=moveEvent.shiftKey?10:1;
                    input.value=String(startValue+(moveEvent.clientX-startX)*baseStep*multiplier);
                    commit();
                };
                const up=upEvent=>{
                    upEvent?.preventDefault?.();
                    upEvent?.stopPropagation?.();
                    window.removeEventListener('pointermove',move,true);
                    window.removeEventListener('pointerup',up,true);
                };
                window.addEventListener('pointermove',move,true);
                window.addEventListener('pointerup',up,true);
            });
        }
    }

    static objectBrowserThumbnail(game, row, rec) {
        const source = String((rec && (rec.image || rec.thumbnail)) || row.thumbnail || row.image || '').trim();
        if (!source) {
            return '<div class="object-browser-thumb object-browser-thumb-empty">\u2014</div>';
        }
        return `<img class="object-browser-thumb" src="${escapeHtml(runtimeThumbnailUrl(source, game))}" alt="">`;
    }

    static objectBrowserGameDetails(game, label, data) {
        // Runtime panel manifests predate editable WorldData and can be stale after
        // a Terrain migration. WorldData is authoritative for category membership,
        // so rebuild the Terrain group from it and remove those rows from their old
        // generated groups. This makes promoted castle/landform objects visible
        // immediately without requiring the story runtime to regenerate panels.
        const sourceGroups=Array.isArray(data&&data.objects)?data.objects:[];
        const ds=worldDataset(game,'objects');
        const terrainRecords=ds&&ds.records?Object.entries(ds.records).filter(([,r])=>r&&String(r.category||'').toLowerCase()==='terrain'):[];
        const sourceTerrain=sourceGroups.find(g=>String(g.key||g.label||'').toLowerCase()==='terrain');
        const runtimeTerrain=(window.CIFPLAYER_TERRAIN_ROWS_BY_GAME&&window.CIFPLAYER_TERRAIN_ROWS_BY_GAME[String(game)])||[];
        const terrainById=new Map();
        for(const row of (sourceTerrain?.rows||[]))terrainById.set(String(row.id||row.primary||''),{...row,category:'terrain'});
        for(const row of runtimeTerrain)terrainById.set(String(row.id||row.name||''),{id:String(row.id||row.name||''),primary:String(row.name||row.id||'Terrain'),secondary:'',state:row.asset3d?'3D asset assigned':'No 3D asset',category:'terrain',thumbnail:''});
        for(const [id,r] of terrainRecords)terrainById.set(String(id),{id,primary:String(r.name||id),secondary:String(r.description||''),state:r.asset3d?'3D asset assigned':'No 3D asset',category:'terrain',thumbnail:r.image||r.thumbnail||''});
        const terrainRows=[...terrainById.values()];
        const terrainIds=new Set(terrainRows.map(r=>String(r.id||'')));
        const groups=sourceGroups.map(g=>({...g,rows:(g.rows||[]).filter(r=>!terrainIds.has(String(r.id||'')))})).filter(g=>String(g.key||g.label||'').toLowerCase()!=='terrain');
        groups.unshift({key:'terrain',label:'Terrain',color:'#8b9a72',rows:terrainRows,count:terrainRows.length});
        const total=groups.reduce((n,g)=>n+propertySubtypeCount(g),0);
        const details=roomBrowserBindDetails(document.createElement('details'),`objects-game:${game}`,false);
        details.className='room-browser-game object-browser-game';
        const summary=document.createElement('summary');
        summary.style.setProperty('--room-browser-game-color',unifiedGameColor(game));
        summary.textContent=`${label} (${total})`;
        details.appendChild(summary);
        const body=document.createElement('div');
         body.className='room-browser-game-list';
        groups.forEach((group,groupIndex)=>{
            const cat=roomBrowserBindDetails(document.createElement('details'),`objects-category:${game}:${String(group.key||group.label||groupIndex)}`,false);
            cat.className='object-browser-category';
            const cs=document.createElement('summary');
                cs.textContent=`${String(group.label||group.key||'Object')} (${propertySubtypeCount(group)})`;
                cat.appendChild(cs);
            const rows=document.createElement('div');
             rows.className='object-browser-rows';
            for(const row of (group.rows||[])){
                const rec=row.id?worldRecord(game,'objects',row.id):null;
                const item=document.createElement('div');
                const selected=window.CINTERFORGE_SELECTED_WORLD_OBJECT;
                const isSelected=!!selected && String(selected.game||'')===String(game||'') && String(selected.recordId||'')===String(row.id||'');
                item.className=`object-browser-row${isSelected?' selected':''}`;
                item.dataset.worldObjectId=String(row.id||'');
                item.dataset.worldObjectGame=String(game||'');
                const liveStoryWorld = window.CINTERFORGE_RPG_STORY_WORLD;
                const liveTransform = String(game || '') === String(liveStoryWorld?.game || liveStoryWorld?.alias || '')
                    ? liveStoryWorld?.CreativeAssetDataForRecord?.(row.id)
                    : null;
                const authoredTransform = rec?.asset_transform ? {
                    position: {x:rec.asset_transform.position?.[0], y:rec.asset_transform.position?.[1], z:rec.asset_transform.position?.[2]},
                    rotationDegrees: null,
                    scale: {x:rec.asset_transform.scale?.[0], y:rec.asset_transform.scale?.[1], z:rec.asset_transform.scale?.[2]}
                } : null;
                const transform=isSelected?selected:(liveTransform || authoredTransform);
                const transformHtml=transform?`${isSelected?'<strong class="world-object-selected-label" style="color:#fff">SELECTED</strong>':''}${CIFPanels.transformEditorHtml(transform, `data-story-record="${escapeHtml(row.id||'')}"`)}`:'<div class="panel-row-secondary">No live asset placement</div>';
                item.innerHTML=`${objectBrowserThumbnail(game,row,rec)}<div class="object-browser-copy"><div class="object-browser-name">${escapeHtml(row.primary||(rec&&rec.name)||row.id||'')}</div>${row.secondary?`<div class="panel-row-secondary">${escapeHtml(row.secondary)}</div>`:''}${row.state?`<div class="panel-row-state">${escapeHtml(row.state)}</div>`:''}${transformHtml}<div class="world-category-slot"></div></div>`;
                item.addEventListener('click', event => {
                    if (event.target.closest('input,select,button')) return;
                    window.CINTERFORGE_RPG_STORY_WORLD?.SelectCreativeAssetRecord?.(row.id);
                });
                const transformEditor=item.querySelector('.world-object-transform-editor');
                CIFPanels.bindTransformEditor(transformEditor, values => {
                    const storyWorld=window.CINTERFORGE_RPG_STORY_WORLD;
                    if (!storyWorld?.SelectCreativeAssetRecord?.(row.id)) return;
                    storyWorld.ApplyCreativeAssetInspectorTransform?.(values);
                });
                if(row.id){const sel=worldCategorySelect(game,'objects',row.id,(rec&&rec.category)||row.category||group.key);
                    const slot=item.querySelector('.world-category-slot');
                    if (sel&&slot) {
                        slot.appendChild(sel);
                    }
                    }
                rows.appendChild(item);
            }
            cat.appendChild(rows);
             body.appendChild(cat);
        });
        details.appendChild(body);
         return details;
    }

    static async renderObjectBrowser() {
        if (activePanel !== 'objects') {
            return;
        }
        propertyPanel.innerHTML=`<div class="object-browser"><div class="object-browser-categories"></div></div>`;
        const host=propertyPanel.querySelector('.object-browser-categories');
        const stories=ifplayerStoryEntries();
        if(ifplayerFrobozzMode()){
            for(const [game,label] of stories){
                try{await loadWorldDataForGame(game);
                } catch (_) {
                }
                let data=panelDataByGame[game];
                if(!data){
                    try{const base=runtimeBaseForGame(game),r=await fetch(`${storyResourceUrl(game,'ifplayer_panels.json')}?t=${Date.now()}`,{cache:'no-store'});
                        if (r.ok) {
                            data=await r.json();
                        }
                        } catch (_) {
                        }
                    panelDataByGame[game]=data||{};
                }
                host.appendChild(objectBrowserGameDetails(game,label,data||{}));
            }
        } else {
            /* WorldData is authoritative for editable categories.  Terrain promotion can
               happen after the initial panel snapshot (for example when the managed
               castle asset is first created), so never render the single-story Objects
               browser from a stale cache. */
            const game=activeGameKey();
            /* Build's terrain-world endpoint is the authoritative migration boundary.
               Refresh it BEFORE drawing World > Objects so a Castle already loaded by
               Build cannot be rendered as Terrain (0) from an older WorldData snapshot. */
            try{if(typeof CIFMapTerrain!=='undefined'&&CIFMapTerrain.TerrainRows)await CIFMapTerrain.TerrainRows();
                }catch(error){console.error('[terrain] World browser refresh failed',error);
                }
            try{await loadWorldDataForGame(game,true);
            } catch (_) {
            }
            host.appendChild(objectBrowserGameDetails(game,activeGameStory(),panelData));
        }
        CIFPanels.appendTestingGroundsObjectInspector(host);
    }

    static appendTestingGroundsObjectInspector(host) {
        const regressionWorld=window.CINTERFORGE_RPG_REGRESSION_WORLD;
        const rows=regressionWorld?.CreativeAssetInspectorRows?.() || [];
        if (!host || !rows.length) return;
        const details=document.createElement('details');
        details.className='room-browser-game object-browser-game testing-grounds-object-browser';
        details.open=true;
        const summary=document.createElement('summary');
        summary.textContent=`Testing Grounds (${rows.length})`;
        details.appendChild(summary);
        const body=document.createElement('div');
        body.className='object-browser-rows';
        const selected=window.CINTERFORGE_SELECTED_WORLD_OBJECT;
        for (const row of rows) {
            const item=document.createElement('div');
            const isSelected=!!selected && !selected.recordId && String(selected.name||'')===String(row.name||'');
            item.className=`object-browser-row${isSelected?' selected':''}`;
            item.dataset.testingGroundsAssetKey=String(row.key||'');
            item.innerHTML=`<div class="object-browser-copy"><div class="object-browser-name">${escapeHtml(row.name||'Asset')}</div>${isSelected?'<strong class="world-object-selected-label" style="color:#fff">SELECTED</strong>':''}${CIFPanels.transformEditorHtml(row, `data-testing-grounds-key="${escapeHtml(row.key||'')}"`)}</div>`;
            item.addEventListener('click', event => {
                if (event.target.closest('input,select,button')) return;
                regressionWorld.SelectCreativeAssetByKey?.(row.key);
            });
            CIFPanels.bindTransformEditor(item.querySelector('.world-object-transform-editor'), values => {
                if (!regressionWorld.SelectCreativeAssetByKey?.(row.key)) return;
                regressionWorld.ApplyCreativeAssetInspectorTransform?.(values);
            });
            body.appendChild(item);
        }
        details.appendChild(body);
        host.appendChild(details);
    }

    static async panelDataForGame(game, force=false) {
        game=String(game||activeGameKey());
        if (!force && panelDataByGame[game]) {
            return panelDataByGame[game];
        }
        const base=runtimeBaseForGame(game);
         if (!base) {
             return {};
         }
        try {
            const panelUrl=window.CINTERFORGE_IF_RESOURCE_ONLY?storyResourceUrl(game,'ifplayer_panels.json'):`${base}/ui/${encodeURIComponent('ifplayer_panels.json')}`;
            const r=await fetch(`${panelUrl}?t=${Date.now()}`,{cache:'no-store'});
            if (!r.ok) {
                throw new Error(`HTTP ${r.status}`);
            }
            const data=await r.json();
             panelDataByGame[game]=data||{};
             return panelDataByGame[game];
        } catch(_) { return panelDataByGame[game]||{};
         }
    }

    static worldPanelGameDetails(game,label,kind,groups) {
        const details=roomBrowserBindDetails(document.createElement('details'),`${kind}-game:${game}`,false);
        details.className='room-browser-game world-data-game';
        const total=panelGroupRowCount(groups);
        const summary=document.createElement('summary');
            summary.style.setProperty('--room-browser-game-color',unifiedGameColor(game));
            summary.textContent=`${label} (${total})`;
            details.appendChild(summary);
        const body=document.createElement('div');
         body.className='room-browser-game-list';
        for(const [idx,group] of (Array.isArray(groups)?groups:[]).entries()){
            const cat=roomBrowserBindDetails(document.createElement('details'),`${kind}-category:${game}:${String(group.key||group.label||idx)}`,false);
            cat.className='object-browser-category';
            const cs=document.createElement('summary');
                cs.textContent=`${String(group.label||group.key||kind)} (${propertySubtypeCount(group)})`;
                cat.appendChild(cs);
            const rows=document.createElement('div');
             rows.className='object-browser-rows world-data-rows';
            for(const row of (group.rows||[])){
                const item=document.createElement('div');
                 item.className='world-data-row';
                item.innerHTML=`<div class="panel-row-primary" style="color:${escapeHtml(group.color||'var(--ink)')}">${escapeHtml(row.primary||row.name||row.id||'')}</div>${row.secondary?`<div class="panel-row-secondary">${escapeHtml(row.secondary)}</div>`:''}${row.state?`<div class="panel-row-state">${escapeHtml(row.state)}</div>`:''}<div class="world-category-slot"></div>`;
                if(row.id){const rec=worldRecord(game,kind,row.id);
                    const sel=worldCategorySelect(game,kind,row.id,(rec&&rec.category)||row.category||group.key);
                    const slot=item.querySelector('.world-category-slot');
                    if (sel&&slot) {
                        slot.appendChild(sel);
                    }
                    }
                rows.appendChild(item);
            }
            cat.appendChild(rows);
             body.appendChild(cat);
        }
        details.appendChild(body);
         return details;
    }

    static async renderWorldPanelBrowser(kind) {
        if (activePanel!==kind) {
            return;
        }
        setPinnedLegend(propertyLegend,propertyFrame,'',[]);
        propertyPanel.innerHTML='<div class="object-browser"><div class="object-browser-categories"></div></div>';
        const host=propertyPanel.querySelector('.object-browser-categories');
        const stories=ifplayerStoryEntries();
        for(const [game,label] of stories){
            try{await loadWorldDataForGame(game);
            } catch (_) {
            }
            const data=await panelDataForGame(game);
            host.appendChild(worldPanelGameDetails(game,label,kind,(data&&data[kind])||[]));
        }
    }

    static async renderVocabularyWorldBrowser() {
        if (activePanel!=='vocabulary') {
            return;
        }
        setPinnedLegend(propertyLegend,propertyFrame,'',[]);
        propertyPanel.innerHTML='<div class="object-browser"><div class="object-browser-categories"></div></div>';
        const host=propertyPanel.querySelector('.object-browser-categories');
        const stories=ifplayerStoryEntries();
        for(const [game,label] of stories){
            try{await loadWorldDataForGame(game);
            } catch (_) {
            }
            let groups=[];
             const base=runtimeBaseForGame(game);
            try{if(window.CINTERFORGE_IF_RESOURCE_ONLY){const body=await storyResourceJson(game,'vocabulary.json',{});
                groups=Array.isArray(body.groups)?body.groups:[];
                }else{const r=await fetch(`${base}/vocabulary?t=${Date.now()}`,{cache:'no-store'}),body=await r.json();
                if (r.ok&&body.ok!==false) {
                    groups=Array.isArray(body.groups)?body.groups:[];
                }
                }}catch(_){}
            const total=groups.reduce((n,g)=>n+Number(g&&g.count||((g&&g.items)||[]).length||0),0);
            const details=roomBrowserBindDetails(document.createElement('details'),`vocabulary-game:${game}`,false);
                details.className='room-browser-game world-data-game';
            const summary=document.createElement('summary');
                summary.style.setProperty('--room-browser-game-color',unifiedGameColor(game));
                summary.textContent=`${label} (${total})`;
                details.appendChild(summary);
            const body=document.createElement('div');
            body.className='room-browser-game-list';
            const ds=worldDataset(game,'vocabulary');
                const byName=new Map(Object.entries((ds&&ds.records)||{}).map(([id,r])=>[String((r&&r.name)||'').toLowerCase(),{id,rec:r}]));
            for(const [idx,g] of groups.entries()){
                const cat=roomBrowserBindDetails(document.createElement('details'),`vocabulary-category:${game}:${String(g.name||idx)}`,false);
                    cat.className='object-browser-category';
                const cs=document.createElement('summary');
                    cs.textContent=`${String(g.name||'Vocabulary')} (${Number(g.count||((g.items)||[]).length||0)})`;
                    cat.appendChild(cs);
                const rows=document.createElement('div');
                rows.className='object-browser-rows world-data-rows';
                for(const term of (g.items||[])){
                    const hit=byName.get(String(term).toLowerCase());
                        const item=document.createElement('div');
                        item.className='world-data-row';
                        item.innerHTML=`<div class="panel-row-primary">${escapeHtml(term)}</div><div class="world-category-slot"></div>`;
                    if(hit){const sel=worldCategorySelect(game,'vocabulary',hit.id,(hit.rec&&hit.rec.category)||'');
                        const slot=item.querySelector('.world-category-slot');
                        if (sel&&slot) {
                            slot.appendChild(sel);
                        }
                        } rows.appendChild(item);
                }
                cat.appendChild(rows);
                body.appendChild(cat);
            }
            details.appendChild(body);
            host.appendChild(details);
        }
    }

    static async renderLearningsWorldBrowser() {
        if (activePanel!=='learnings') {
            return;
        }
        setPinnedLegend(propertyLegend,propertyFrame,'',[]);
        propertyPanel.innerHTML='<div class="object-browser"><div class="object-browser-categories"></div></div>';
        const host=propertyPanel.querySelector('.object-browser-categories');
        const stories=ifplayerStoryEntries();
        for(const [game,label] of stories){
            const base=runtimeBaseForGame(game);
            let rows=[];
            try{if(window.CINTERFORGE_IF_RESOURCE_ONLY){const body=await storyResourceJson(game,'learnings.json',{learnings:[]});
                rows=Array.isArray(body.learnings)?body.learnings:[];
                }else{const r=await fetch(`${base}/learnings?t=${Date.now()}`,{cache:'no-store'}),body=await r.json();
                if (r.ok&&body.ok!==false) {
                    rows=Array.isArray(body.learnings)?body.learnings:[];
                }
                }}catch(_){}
            const details=roomBrowserBindDetails(document.createElement('details'),`learnings-game:${game}`,false);
                details.className='room-browser-game world-data-game';
            const summary=document.createElement('summary');
                summary.style.setProperty('--room-browser-game-color',unifiedGameColor(game));
                summary.textContent=`${label} (${rows.length})`;
                details.appendChild(summary);
            const byCategory=new Map();
                for(const row of rows){const key=learningKindLabel(row)||'Learning';
                if (!byCategory.has(key)) {
                    byCategory.set(key,[]);
                }
                byCategory.get(key).push(row);
                }
            const body=document.createElement('div');
            body.className='room-browser-game-list';
            for(const [category,crows] of [...byCategory.entries()].sort((a,b)=>a[0].localeCompare(b[0]))){
                const cat=roomBrowserBindDetails(document.createElement('details'),`learnings-category:${game}:${category}`,false);
                    cat.className='object-browser-category';
                    const cs=document.createElement('summary');
                    cs.textContent=`${category} (${crows.length})`;
                    cat.appendChild(cs);
                const list=document.createElement('div');
                list.className='learning-list';
                for(const r of crows){const item=document.createElement('article');
                    item.className=`learning-row ${r.deleted?'learning-retracted':''}`;
                    item.innerHTML=`<button type="button" class="learning-delete" title="Retract this learning but keep its history">\u00d7</button><div class="learning-meta"><b>${escapeHtml(r.source||'Unknown')}</b> \u00b7 ${escapeHtml(r.status||'active')}</div><div class="learning-statement">${escapeHtml(r.statement||'')}</div>${r.why?`<div class="learning-why"><b>Why it matters:</b> ${escapeHtml(r.why)}</div>`:''}`;
                    item.querySelector('.learning-delete').disabled=!!window.CINTERFORGE_IF_RESOURCE_ONLY;
                    item.querySelector('.learning-delete').addEventListener('click',async()=>{if(window.CINTERFORGE_IF_RESOURCE_ONLY)return;
                    try{const rr=await fetch(`${base}/learnings/retract`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({learning_id:r.id}),cache:'no-store'});
                    const bb=await rr.json().catch(()=>({}));
                    if (!rr.ok||bb.ok===false) {
                        throw new Error(bb.error||`HTTP ${rr.status}`);
                    }
                    renderLearningsWorldBrowser();
                    }catch(err){setLiveIndicator(`Learning retract failed: ${err.message||err}`);
                    }});
                    list.appendChild(item);
                    }
                cat.appendChild(list);
                body.appendChild(cat);
            }
            details.appendChild(body);
            host.appendChild(details);
        }
    }

    static uniqueGameSaveRows(groups) {
        const all=(Array.isArray(groups)?groups:[]).find(g=>String(g&&g.key||'')==='all');
            if (all&&Array.isArray(all.rows)) {
                return all.rows;
            }
        const out=[],seen=new Set();
            for(const g of (groups||[]))for(const row of (g&&g.rows)||[]){const id=String(row.save_id||row.id||`${row.primary||''}|${row.secondary||''}`);
            if (seen.has(id)) {
                continue;
            }
            seen.add(id);
            out.push(row);
            }return out;
    }

    static async deleteAgathaGameSave(game,saveId) {
        if (!saveId) {
            return;
        }
        if (!window.confirm('Delete this game save?')) {
            return;
        }
        const base=runtimeBaseForGame(game);
        try{const r=await fetch(`${base}/agatha/save/delete`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:saveId}),cache:'no-store'}),body=await r.json().catch(()=>({}));
            if (!r.ok||body.ok===false) {
                throw new Error(body.error||`HTTP ${r.status}`);
            }
            panelDataByGame[game]=null;
            await renderGameSavesBrowser();
            refreshPropertyTabCounts();
            setLiveIndicator('Game save deleted');
            }catch(err){setLiveIndicator(`Game save delete failed: ${err.message||err}`);
            }
    }

    static async renderGameSavesBrowser() {
        if (activePanel!=='saves') {
            return;
        }
        setPinnedLegend(propertyLegend,propertyFrame,'',[]);
        propertyPanel.innerHTML='<div class="object-browser"><div class="object-browser-categories"></div></div>';
        const host=propertyPanel.querySelector('.object-browser-categories');
        const stories=ifplayerStoryEntries();
        for(const [game,label] of stories){const data=await panelDataForGame(game,true),rows=uniqueGameSaveRows((data&&data.saves)||[]);
            const details=roomBrowserBindDetails(document.createElement('details'),`saves-game:${game}`,false);
            details.className='room-browser-game world-data-game';
            const summary=document.createElement('summary');
            summary.style.setProperty('--room-browser-game-color',unifiedGameColor(game));
            summary.textContent=`${label} (${rows.length})`;
            details.appendChild(summary);
            const body=document.createElement('div');
            body.className='game-save-list';
            for(const row of rows){const item=document.createElement('div');
            item.className='game-save-row';
            item.innerHTML=`<div class="game-save-copy"><div class="panel-row-primary">${escapeHtml(row.primary||'Save')}</div>${row.secondary?`<div class="panel-row-secondary">${escapeHtml(row.secondary)}</div>`:''}${row.state?`<div class="panel-row-state">${escapeHtml(row.state)}</div>`:''}</div><button type="button" class="game-save-delete">Delete</button>`;
            item.querySelector('.game-save-delete').addEventListener('click',()=>deleteAgathaGameSave(game,String(row.save_id||row.id||'')));
            body.appendChild(item);
            }if(!rows.length)body.innerHTML='<div class="panel-row-secondary">\u2014 no game saves \u2014</div>';
            details.appendChild(body);
            host.appendChild(details);
            }
    }

    static renderPropertyPanel() {
        if (activePanel === 'status') {
            renderStatus(lastLiveState || {});
            return;
        }
        if (activePanel === 'rooms') {
            loadWorldDataForGame(activeGameKey()).then(()=>renderRoomBrowser()).catch(()=>renderRoomBrowser());
            return;
        }
        if (activePanel === 'objects') {
            loadWorldDataForGame(activeGameKey()).then(()=>renderObjectBrowser()).catch(()=>renderObjectBrowser());
            return;
        }
        if (activePanel === 'saves') { renderGameSavesBrowser();
         return;
         }
        if (activePanel === 'puzzles' || activePanel === 'grammar') { renderWorldPanelBrowser(activePanel);
         return;
         }
        if (activePanel === 'vocabulary') { renderVocabularyWorldBrowser();
         return;
         }
        if (activePanel === 'learnings') { renderLearningsWorldBrowser();
         return;
         }
        setPinnedLegend(propertyLegend, propertyFrame, 'Map State / Flags', mapStateLegend.map(([_key, label, color]) => [label, color]));
        let group = currentSubtypeGroup(activePanel);
        if (activePanel === 'clues') {
            const live = (lastLiveState && Array.isArray(lastLiveState.clues)) ? lastLiveState.clues : [], baseRows = (group && group.rows) || [], seen = new Set(), liveRows = [];
            for (const c of live) {
                const key = String(c.id || c.text || '');
                if (key && seen.has(key))
                    continue;
                if (key)
                    seen.add(key);
                const detail = [];
                if (c.room)
                    detail.push(String(c.room));
                if (c.action && c.action !== '<room-observation>')
                    detail.push(`via ${c.action}`);
                if ((c.verbs || []).length)
                    detail.push(`verbs: ${(c.verbs || []).join(', ')}`);
                if ((c.nouns || []).length)
                    detail.push(`nouns: ${(c.nouns || []).join(', ')}`);
                if ((c.phrases || []).length)
                    detail.push(`say: ${(c.phrases || []).join(' | ')}`);
                if ((c.puzzles || []).length)
                    detail.push(`relates to: ${(c.puzzles || []).join('; ')}`);
                liveRows.push({ primary: String(c.text || ''), secondary: detail.join(' \u00b7 '), state: String(c.source_kind || 'clue') });
            }
            const merged = [...liveRows, ...baseRows.filter(r => !liveRows.some(x => x.primary === r.primary && x.secondary === r.secondary))];
            group = { ...(group || { label: 'Live', color: '#0ea5e9' }), rows: merged };
        }
        const rowsHtml = activePanel === 'solutions' ? solutionRowsHtml(group) : panelRowsHtml(group);
        let panelHeading = String(ifQuerySelector('.property-tab.active')?.textContent || activePanel);
        if (group && (activePanel === 'objects' || activePanel === 'grammar')) {
            panelHeading = `${String(group.label || activePanel)} (${propertySubtypeCount(group)})`;
        } else if (group) {
            panelHeading += ` \u00b7 ${String(group.label || '')}`;
        }
        propertyPanel.innerHTML = `<div class="panel-heading">${escapeHtml(panelHeading)}</div>${rowsHtml}`;
    }

    static async loadPanelData(done) {
        try { await loadWorldDataForGame(activeGameKey());
         } catch (_err) {
         }
        if(window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE===true){
            panelData={};
            panelDataByGame[activeGameKey()]=panelData;
        }else try {
            const r = await fetch(`${runtimeAssetUrl('ifplayer_panels.json')}?t=${Date.now()}`, { cache: 'no-store' });
            if (!r.ok) {
                throw new Error(`HTTP ${r.status}`);
            }
            panelData = await r.json();
            panelDataByGame[activeGameKey()] = panelData;
        } catch (_err) { panelData = {};
         }
        renderSubtabs();
        renderPropertyPanel();
        refreshPropertyTabCounts();
        if (done)
            done();
    }
}

const uiString = CIFPanels.uiString.bind(CIFPanels);
const setGameMode = CIFPanels.setGameMode.bind(CIFPanels);
const toggleGameMode = CIFPanels.toggleGameMode.bind(CIFPanels);
const escapeHtml = CIFPanels.escapeHtml.bind(CIFPanels);
const capitalizeFirst = CIFPanels.capitalizeFirst.bind(CIFPanels);
const panelRowsHtml = CIFPanels.panelRowsHtml.bind(CIFPanels);
const solutionRowsHtml = CIFPanels.solutionRowsHtml.bind(CIFPanels);
const currentSubtypeGroup = CIFPanels.currentSubtypeGroup.bind(CIFPanels);
const propertySubtypeCount = CIFPanels.propertySubtypeCount.bind(CIFPanels);
const renderSubtabs = CIFPanels.renderSubtabs.bind(CIFPanels);
const switchSubtype = CIFPanels.switchSubtype.bind(CIFPanels);
const switchPanel = CIFPanels.switchPanel.bind(CIFPanels);
const layoutFrames = CIFPanels.layoutFrames.bind(CIFPanels);
const legendHtml = CIFPanels.legendHtml.bind(CIFPanels);
const setPinnedLegend = CIFPanels.setPinnedLegend.bind(CIFPanels);
const layoutInventoryFrame = CIFPanels.layoutInventoryFrame.bind(CIFPanels);
const objectRoleLabel = CIFPanels.objectRoleLabel.bind(CIFPanels);
const cardTitleCase = CIFPanels.cardTitleCase.bind(CIFPanels);
const fitCardText = CIFPanels.fitCardText.bind(CIFPanels);
const objectArtHtml = CIFPanels.objectArtHtml.bind(CIFPanels);
const renderInventory = CIFPanels.renderInventory.bind(CIFPanels);
const refreshAgentThumbnailSources = CIFPanels.refreshAgentThumbnailSources.bind(CIFPanels);
const renderStatus = CIFPanels.renderStatus.bind(CIFPanels);
const hitlBase = CIFPanels.hitlBase.bind(CIFPanels);
const sessionEventHtml = CIFPanels.sessionEventHtml.bind(CIFPanels);
const renderSession = CIFPanels.renderSession.bind(CIFPanels);
const loadHumanSession = CIFPanels.loadHumanSession.bind(CIFPanels);
const loadPlayerSaves = CIFPanels.loadPlayerSaves.bind(CIFPanels);
const ensureInitialPlayerSave = CIFPanels.ensureInitialPlayerSave.bind(CIFPanels);
const playerSaveAction = CIFPanels.playerSaveAction.bind(CIFPanels);
const updateSpecialistSessionControls = CIFPanels.updateSpecialistSessionControls.bind(CIFPanels);
const selectSessionAgent = CIFPanels.selectSessionAgent.bind(CIFPanels);
const sendHumanMessage = CIFPanels.sendHumanMessage.bind(CIFPanels);
const answerHumanQuestion = CIFPanels.answerHumanQuestion.bind(CIFPanels);
const renderVocabulary = CIFPanels.renderVocabulary.bind(CIFPanels);
const loadVocabulary = CIFPanels.loadVocabulary.bind(CIFPanels);
const addVocabularyTerm = CIFPanels.addVocabularyTerm.bind(CIFPanels);
const learningKindLabel = CIFPanels.learningKindLabel.bind(CIFPanels);
const renderLearnings = CIFPanels.renderLearnings.bind(CIFPanels);
const loadLearnings = CIFPanels.loadLearnings.bind(CIFPanels);
const retractLearning = CIFPanels.retractLearning.bind(CIFPanels);
const objectBrowserThumbnail = CIFPanels.objectBrowserThumbnail.bind(CIFPanels);
const objectBrowserGameDetails = CIFPanels.objectBrowserGameDetails.bind(CIFPanels);
const renderObjectBrowser = CIFPanels.renderObjectBrowser.bind(CIFPanels);
const panelDataForGame = CIFPanels.panelDataForGame.bind(CIFPanels);
const worldPanelGameDetails = CIFPanels.worldPanelGameDetails.bind(CIFPanels);
const renderWorldPanelBrowser = CIFPanels.renderWorldPanelBrowser.bind(CIFPanels);
const renderVocabularyWorldBrowser = CIFPanels.renderVocabularyWorldBrowser.bind(CIFPanels);
const renderLearningsWorldBrowser = CIFPanels.renderLearningsWorldBrowser.bind(CIFPanels);
const uniqueGameSaveRows = CIFPanels.uniqueGameSaveRows.bind(CIFPanels);
const deleteAgathaGameSave = CIFPanels.deleteAgathaGameSave.bind(CIFPanels);
const renderGameSavesBrowser = CIFPanels.renderGameSavesBrowser.bind(CIFPanels);
const renderPropertyPanel = CIFPanels.renderPropertyPanel.bind(CIFPanels);
const loadPanelData = CIFPanels.loadPanelData.bind(CIFPanels);
