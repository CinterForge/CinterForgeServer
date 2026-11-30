/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIFAgents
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
// CIFAgents
// ---------------------------------------------------------------------------
// Presentation controller for live IFPlayer actors and run state.  It consumes
// heartbeat/live-state data, updates Agatha/Cinter/specialist UI, tracks visible
// room and movement presentation, controls Play/Solve/Pause requests, and keeps
// the browser synchronized with the independent game runtimes in all-mode.
//
// The runtime remains authoritative for agent decisions and interpreter state.
// This class is responsible for reflecting that state faithfully and issuing
// explicit control requests; selecting or viewing an actor must not teleport or
// otherwise mutate Cinter's private interpreter session.
//
// Reactive mechanics and solver behavior live below the presentation layer; this
// class only exposes their resulting state/activity to the user.
//
//=============================================================================
const ifPlayerRunTimer = {
    accumulatedSeconds: 0,
    segmentStartedMilliseconds: null,
    running: false,
};
class CIFAgents {
    // -------------------------------------------------------------------------
    // Graph lookup and coordinate projection
    // -------------------------------------------------------------------------
    /** Update the compact connection/activity message shown by IFPlayer. */
    static setLiveIndicator(t) {
        liveIndicator.textContent = t;
    }
    /** Find the Graphviz SVG node whose <title> carries the requested structural room id. */
    static findRoomGroup(id) {
        for (const g of graphSvg.querySelectorAll('g.node')) {
            const t = g.querySelector(':scope > title');
            if (t && String(t.textContent || '').trim() === String(id || ''))
                return g;
        }
        return null;
    }
    /** Convert a rendered Graphviz room node into specialist-overlay pixel coordinates. */
    static svgRoomCenterInSpecialistOverlay(roomGroup) {
        if (!roomGroup || !specialistOverlay || typeof roomGroup.getBoundingClientRect !== 'function')
            return null;
        /*
         * The marker is an HTML overlay over the rendered SVG, so derive its
         * anchor from rendered client geometry too.  This avoids a fragile bridge
         * through getBBox()/getScreenCTM() that can legitimately be unavailable or
         * stale while an imported SVG is being replaced during a live refresh.
         * Prefer the node's actual shape over the whole <g>; Graphviz groups also
         * contain labels whose bounds can pull the group center away from the room.
         */
        const shape = roomGroup.querySelector(':scope > ellipse,:scope > polygon,:scope > path') || roomGroup;
        const roomRectangle = shape.getBoundingClientRect();
        const overlayRectangle = specialistOverlay.getBoundingClientRect();
        if (!roomRectangle || !overlayRectangle || roomRectangle.width <= 0 || roomRectangle.height <= 0)
            return null;
        return {
            x: roomRectangle.left + roomRectangle.width / 2 - overlayRectangle.left,
            y: roomRectangle.top + roomRectangle.height / 2 - overlayRectangle.top,
        };
    }
    /** Resolve an actor to a drawable graph position, using exact room identity before presentation fallbacks. */
    static specialistMapPosition(agent) {
        const exactRoomId = String(agent.map_room_id || agent.room_id || '');
        if (exactRoomId && !exactRoomId.startsWith('private-state:') && !exactRoomId.startsWith('maze-belief:')) {
            const group = findRoomGroup(exactRoomId);
            const center = group ? svgRoomCenterInSpecialistOverlay(group) : null;
            if (center) {
                return { ...center, uncertain: false };
            }
        }
        // Resumed checkpoints from older map builds can carry a valid structural
        // room whose SVG title changed representation.  Fall back to the visible
        // room label only for presentation placement; state identity remains the
        // structural room ID everywhere else.
        const normalizeRoomLabel = value => String(value || '').replace(/\s+/g, ' ').trim().toLocaleLowerCase();
        const roomName = normalizeRoomLabel(agent.room_name || agent.current_location || '');
        if (roomName && graphSvg) {
            for (const g of graphSvg.querySelectorAll('g.node')) {
                const labels = [...g.querySelectorAll('text')].map(node => normalizeRoomLabel(node.textContent)).filter(Boolean);
                const combined = normalizeRoomLabel([...g.querySelectorAll('text')].map(node => node.textContent || '').join(' '));
                // Use the same normalized/fuzzy room-name bridge as live room
                // coloring. Graphviz labels can include an object/id suffix, so
                // exact-only matching made colors move while actor markers stayed
                // permanently hidden.
                if (labels.some(label => label === roomName || label.includes(roomName) || roomName.includes(label)) ||
                    combined === roomName || combined.includes(roomName) || roomName.includes(combined)) {
                    const center = svgRoomCenterInSpecialistOverlay(g);
                    if (center) {
                        return { ...center, uncertain: false };
                    }
                }
            }
        }
        const candidateIds = Array.isArray(agent.map_room_candidates) ? agent.map_room_candidates : [];
        const points = [];
        for (const candidateId of candidateIds) {
            const group = findRoomGroup(String(candidateId || ''));
            const center = group ? svgRoomCenterInSpecialistOverlay(group) : null;
            if (center) {
                points.push(center);
            }
        }
        if (!points.length) {
            return null;
        }
        return {
            x: points.reduce((sum, point) => sum + point.x, 0) / points.length,
            y: points.reduce((sum, point) => sum + point.y, 0) / points.length,
            uncertain: true,
        };
    }
    // -------------------------------------------------------------------------
    // Actor and room presentation
    // -------------------------------------------------------------------------

    /** Rebuild graph actor markers from the authoritative live/session state for the currently viewed world. */
    static updateSpecialists(liveState) {
        if (!specialistOverlay)
            return;
        specialistOverlay.innerHTML = '';
        const playerSession = liveState.player_session || {};
        const runMode = String(liveState.run_mode || (liveState.solve_mode ? 'solve' : 'idle')).toLowerCase();
        const specialistRows = new Map((liveState.specialists || []).map(row => [String(row.name || ''), row]));
        if (ifplayerFrobozzMode() && CIFRuntime.browserOwnsSession() && liveState.player_session) {
            const game = activeGameKey(), primary = primaryAgentForGame(game), colors = { Agatha: '#1677ff', Holmes: '#8b5cf6', Perot: '#ff8a00', Watson: '#16a34a', Player: '#00a7ff' };
            const activeLeadGame = String(window.CINTERFORGE_IF_ACTIVE_LEAD_GAME || '');
            // A cached session proves that a world has existed; it does not mean
            // that world's interpreter is currently running. Only the producer
            // identity published after the Lead serialization barrier may wear
            // the active leader marker.
            const leaderIsActive = activeLeadGame === String(game);
            const locations = playerSession.agent_locations || {};
            const primaryLoc = locations[primary] || ((String(playerSession.last_agent || '') === primary) ? { room_id: playerSession.current_room, room_name: playerSession.current_location } : {});
            const primaryPos = specialistMapPosition({ name: primary, deployed: true, room_id: primaryLoc.room_id || '', room_name: primaryLoc.room_name || '' });
            if (playerMarker) {
                if (primaryPos && leaderIsActive) {
                    window.CINTERFORGE_IF_LAST_MARKER_MISS = '';
                    playerMarker.style.left = `${primaryPos.x}px`;
                    playerMarker.style.top = `${primaryPos.y}px`;
                    playerMarker.style.display = 'block';
                    playerMarker.dataset.actor = primary;
                    playerMarker.style.setProperty('--agent-color', colors[primary] || '#1677ff');
                    const label = playerMarker.querySelector('#player-marker-label');
                    if (label)
                        label.textContent = `▶ ${primary.toUpperCase()}`;
                }
                else {
                    playerMarker.style.display = 'none';
                    const missingRoom = String(primaryLoc.room_name || primaryLoc.room_id || '').trim();
                    const diagnosticKey = `${game}:${primary}`;
                    // A sequence may legitimately visit rooms that are absent
                    // from the rendered logical graph. Report one unresolved
                    // streak, not one warning for every interpreter turn/room.
                    if (missingRoom && window.CINTERFORGE_IF_LAST_MARKER_MISS !== diagnosticKey) {
                        window.CINTERFORGE_IF_LAST_MARKER_MISS = diagnosticKey;
                        if (window.CINTERFORGE_IF_VERBOSE_DIAGNOSTICS === true)
                            console.debug('[if-graph-marker-miss]', { game, actor: primary, room: missingRoom });
                    }
                }
            }
            const playerLoc = locations.Player || {};
            const playerPos = (String(game) === String(cinterGameKey())) ? specialistMapPosition({ name: 'Player', deployed: true, room_id: playerLoc.room_id || '', room_name: playerLoc.room_name || '' }) : null;
            if (playerPos) {
                const marker = document.createElement('div');
                marker.className = 'specialist-marker';
                marker.dataset.agent = 'Player';
                marker.style.left = `${playerPos.x + (primaryPos && Math.hypot(primaryPos.x - playerPos.x, primaryPos.y - playerPos.y) < 2 ? 10 : 0)}px`;
                marker.style.top = `${playerPos.y}px`;
                marker.style.setProperty('--agent-color', colors.Player);
                marker.title = 'Player';
                marker.innerHTML = '<div class="specialist-marker-label">Player</div><div class="specialist-marker-dot"></div>';
                specialistOverlay.appendChild(marker);
            }
            return;
        }
        if (ifplayerFrobozzMode()) {
            // In unified mode the graph belongs to the game being viewed, not to
            // Agatha.  Always show that world's primary actor using that world's
            // own live state.  If this is also Cinter's current world, show Cinter
            // from the private Player session as a second occupant.  Merely viewing
            // another graph never moves Cinter or wakes that world.
            const game = activeGameKey();
            const primary = primaryAgentForGame(game);
            const colors = { Agatha: '#1677ff', Holmes: '#8b5cf6', Perot: '#ff8a00', Watson: '#16a34a', Player: '#00a7ff' };
            const cachedWorldLive = unifiedWorldStates[game] || {};
            /* The graph currently on screen belongs to the child selected by
               switchUnifiedGame(), so its freshly fetched liveState is authoritative.
               Bootstrap/unifiedWorldStates is intentionally only a frozen fallback
               for worlds that are not being viewed.  Preferring a non-empty cached
               startup room here allowed a pre-primary_session bootstrap object to
               mask the newer child heartbeat forever. */
            // Merge the selected child's latest state with its startup snapshot.
            // A paused child may publish a lightweight heartbeat after initialization;
            // that must not erase the durable startup room/session used for Graph.
            const liveObject = (liveState && typeof liveState === 'object') ? liveState : {};
            const cachedPrimary = (cachedWorldLive.primary_session && typeof cachedWorldLive.primary_session === 'object') ? cachedWorldLive.primary_session : {};
            const livePrimary = (liveObject.primary_session && typeof liveObject.primary_session === 'object') ? liveObject.primary_session : {};
            const primarySession = { ...cachedPrimary, ...livePrimary };
            if (!String(primarySession.current_room || '').trim()) {
                primarySession.current_room = String(cachedPrimary.current_room || '');
            }
            if (!String(primarySession.current_location || '').trim()) {
                primarySession.current_location = String(cachedPrimary.current_location || '');
            }
            const worldLive = { ...cachedWorldLive, ...liveObject, primary_session: primarySession };
            const primaryInventory = Array.isArray(worldLive.character_inventories)
                ? worldLive.character_inventories.find(row => String(row.name || '') === primary)
                : null;
            const primaryActor = {
                name: primary, color: colors[primary] || '#64748b', deployed: true,
                room_id: String(primarySession.current_room || worldLive.current_room || (primaryInventory && primaryInventory.room_id) || ''),
                room_name: String(primarySession.current_location || worldLive.current_location || ((primaryInventory && primaryInventory.room_card) || {}).name || ''),
            };
            let primaryPos = specialistMapPosition(primaryActor);
            CIFAgents._lastUnifiedMarkerPositions = CIFAgents._lastUnifiedMarkerPositions || new Map();
            if (primaryPos)
                CIFAgents._lastUnifiedMarkerPositions.set(`${game}:${primary}`, primaryPos);
            else
                primaryPos = CIFAgents._lastUnifiedMarkerPositions.get(`${game}:${primary}`) || null;
            const labelNode = playerMarker ? playerMarker.querySelector('#player-marker-label') : null;
            // Follow intentionally puts Player and the title's primary agent in the
            // same structural room.  Render co-location as a small visual pair
            // rather than allowing the later Player marker to cover the agent and
            // make synchronization look broken.
            let cinterPosForPair = null;
            if (game === cinterGameKey()) {
                const pairWorld = unifiedWorldStates[cinterGameKey()] || worldLive || {};
                const pairSession = pairWorld.player_session || playerSession || {};
                cinterPosForPair = specialistMapPosition({
                    name: 'Player', deployed: true,
                    room_id: String(pairSession.current_room || ''),
                    room_name: String(pairSession.current_location || ''),
                });
            }
            const paired = !!(primaryPos && cinterPosForPair && Math.hypot(primaryPos.x - cinterPosForPair.x, primaryPos.y - cinterPosForPair.y) < 2);
            if (playerMarker) {
                if (primaryPos) {
                    playerMarker.style.left = `${primaryPos.x + (paired ? -10 : 0)}px`;
                    playerMarker.style.top = `${primaryPos.y}px`;
                    playerMarker.style.display = 'block';
                    playerMarker.dataset.actor = primary;
                    playerMarker.style.setProperty('--agent-color', colors[primary] || '#1677ff');
                    playerMarker.title = primary;
                    if (labelNode)
                        labelNode.textContent = `\u25b6 ${primary.toUpperCase()}`;
                }
                // A transient heartbeat can arrive while the replacement SVG is
                // being attached. Preserve the last drawable primary marker rather
                // than flashing/disappearing an actor whose runtime is still live.
            }
            if (game === cinterGameKey()) {
                const cinterWorldLive = unifiedWorldStates[cinterGameKey()] || worldLive || {};
                const cachedCinterSession = cinterWorldLive.player_session || {};
                const cinterSession = String(cachedCinterSession.current_room || '').trim()
                    ? cachedCinterSession : (playerSession || cachedCinterSession);
                const cinterActor = {
                    name: 'Player', color: colors.Player, deployed: true,
                    room_id: cinterSession.current_room, room_name: cinterSession.current_location,
                };
                const cinterSyncStatus = String(cinterSession.follow_sync_status || 'synced').toLowerCase();
                let cinterPos = specialistMapPosition(cinterActor);
                if (cinterPos)
                    CIFAgents._lastUnifiedMarkerPositions.set(`${game}:Player`, cinterPos);
                else
                    cinterPos = CIFAgents._lastUnifiedMarkerPositions.get(`${game}:Player`) || null;
                if (cinterPos) {
                    const marker = document.createElement('div');
                    marker.className = 'specialist-marker';
                    marker.dataset.agent = 'Player';
                    if (cinterSyncStatus === 'reattaching' || cinterSyncStatus === 'catching_up')
                        marker.classList.add('syncing');
                    const overlapsPrimary = !!(primaryPos && Math.hypot(primaryPos.x - cinterPos.x, primaryPos.y - cinterPos.y) < 2);
                    marker.style.left = `${cinterPos.x + (overlapsPrimary ? 10 : 0)}px`;
                    marker.style.top = `${cinterPos.y}px`;
                    marker.style.setProperty('--agent-color', colors.Player);
                    const syncStatusLabel = cinterSyncStatus === 'reattaching'
                        ? uiString('player_sync_reattaching', 'Reattaching')
                        : cinterSyncStatus === 'catching_up'
                            ? uiString('player_sync_catching_up', 'Catching Up')
                            : uiString('player_sync_synced', 'Synced');
                    marker.title = uiString('player_sync_title', 'Cinter \u00b7 {status}').replace('{status}', syncStatusLabel);
                    const syncSuffix = cinterSyncStatus === 'synced' ? '' : ` \u00b7 ${syncStatusLabel.toUpperCase()}`;
                    marker.innerHTML = `<div class="specialist-marker-label">Cinter${syncSuffix}</div><div class="specialist-marker-dot"></div>`;
                    specialistOverlay.appendChild(marker);
                }
            }
            return;
        }
        const dormantSpecialist = (name, color) => ({ name, color, kind: 'specialist', deployed: false, status: 'dormant' });
        // Agatha owns the dedicated Graph marker.  Do not route her through the
        // specialist overlay: that overlay is rebuilt on every heartbeat and a
        // prior refactor accidentally hid #player-marker unconditionally, leaving
        // Play/Solve with no authoritative Graph position indicator even when the
        // server published an exact structural room id.  Project the canonical room
        // through the same SVG transform used by specialists, but keep Agatha's
        // long-lived marker element so it remains the one authoritative indicator.
        const playerHasRoom = !!String(playerSession.current_room || playerSession.current_location || '').trim();
        const followingPlayer = runMode === 'idle' && playerHasRoom;
        const agatha = {
            name: 'Agatha',
            color: '#1677ff',
            kind: 'authoritative',
            // In Follow, Player owns the interpreter and Agatha follows that
            // exact published Player room.  Keep both identities visible on the
            // graph instead of leaving Agatha at the last autonomous-run room.
            deployed: runMode === 'play' || runMode === 'solve' || followingPlayer,
            room_id: followingPlayer ? playerSession.current_room : liveState.current_room,
            room_name: followingPlayer ? playerSession.current_location : liveState.current_location,
        };
        const agathaPosition = specialistMapPosition(agatha);
        if (playerMarker && agathaPosition) {
            playerMarker.style.left = `${agathaPosition.x}px`;
            playerMarker.style.top = `${agathaPosition.y}px`;
            playerMarker.style.display = 'block';
            playerMarker.style.setProperty('--agent-color', '#1677ff');
            const labelNode = playerMarker.querySelector('#player-marker-label');
            if (labelNode) {
                labelNode.textContent = '\u25b6 AGATHA';
            }
        }
        // If this heartbeat cannot resolve a fresh SVG position, preserve the last
        // drawable Agatha marker rather than making her disappear.  The server does
        // the same for structural room identity during transient unresolved turns.
        const agentTeam = [
            {
                name: 'Player',
                color: '#00a7ff',
                kind: 'human',
                deployed: true,
                room_id: playerSession.current_room,
                room_name: playerSession.current_location,
            },
            specialistRows.get('Perot') || dormantSpecialist('Perot', '#ff8a00'),
            specialistRows.get('Holmes') || dormantSpecialist('Holmes', '#8b5cf6'),
            specialistRows.get('Watson') || dormantSpecialist('Watson', '#16a34a'),
        ];
        const roomOccupantCounts = new Map();
        const roomOrdinals = new Map();
        const markerRoomKey = agent => String(agent.map_room_id || agent.room_id || agent.map_room_name || agent.room_name || '').trim();
        for (const agent of agentTeam) {
            // A runtime is allowed to publish a canonical room name before/without
            // a structural room id. specialistMapPosition() already resolves both;
            // do not throw away a valid resolved position merely because room_id is
            // empty. That was hiding Player at rest/Follow even though the session
            // carried current_location.
            const roomKey = markerRoomKey(agent);
            const mapPosition = specialistMapPosition(agent);
            if (!roomKey || !mapPosition)
                continue;
            roomOccupantCounts.set(roomKey, (roomOccupantCounts.get(roomKey) || 0) + 1);
        }
        for (const agent of agentTeam) {
            const roomKey = markerRoomKey(agent);
            if (!roomKey)
                continue;
            const roomCenter = specialistMapPosition(agent);
            if (!roomCenter)
                continue;
            const ordinal = roomOrdinals.get(roomKey) || 0;
            roomOrdinals.set(roomKey, ordinal + 1);
            const occupantCount = roomOccupantCounts.get(roomKey) || 1;
            const angle = occupantCount <= 1
                ? -Math.PI / 2
                : ordinal * (Math.PI * 2 / occupantCount) - Math.PI / 2;
            const markerRadius = occupantCount <= 1 ? 20 : 28;
            const marker = document.createElement('div');
            marker.className = 'specialist-marker';
            if (!agent.deployed)
                marker.classList.add('waiting');
            if (roomCenter.uncertain)
                marker.classList.add('uncertain');
            marker.style.left = `${roomCenter.x + Math.cos(angle) * markerRadius}px`;
            marker.style.top = `${roomCenter.y + Math.sin(angle) * markerRadius}px`;
            marker.style.setProperty('--specialist-color', String(agent.color || '#64748b'));
            /* Graph people labels are intentionally name-only. Inventory belongs in
               the Inventory panel, not on the map marker. */
            const markerName = `${agent.name || 'Worker'}${roomCenter.uncertain ? ' ?' : ''}`;
            marker.innerHTML = `<div class="specialist-marker-label">${escapeHtml(markerName)}</div><div class="specialist-marker-dot"></div>`;
            specialistOverlay.appendChild(marker);
        }
    }
    /** Apply server-published discovery/role styling to the rendered Graphviz room nodes. */
    static updateRoomPresentation(liveState) {
        const rooms = (liveState && liveState.room_presentation) || {};
        for (const [roomId, p] of Object.entries(rooms)) {
            const g = findRoomGroup(roomId);
            if (!g || !p)
                continue;
            g.dataset.roomRole = String(p.role || 'ordinary');
            g.dataset.mapState = String(p.map_state || 'unvisited');
            g.dataset.roomMaze = p.maze ? 'true' : 'false';
            g.dataset.roomOrphaned = p.orphaned ? 'true' : 'false';
            g.dataset.roomPortal = p.portal ? 'true' : 'false';
            g.dataset.roomDiscovered = p.discovered ? 'true' : 'false';
            const shapes = g.querySelectorAll(':scope > ellipse,:scope > polygon,:scope > path');
            for (const shape of shapes) {
                shape.setAttribute('fill', String(p.fill || '#94a3b8'));
                shape.setAttribute('fill-opacity', '1');
                shape.setAttribute('stroke', String(p.stroke || p.fill || '#94a3b8'));
                shape.setAttribute('stroke-width', String(p.stroke_width || '1.8'));
                const dash = String(p.stroke_dasharray || '');
                if (dash)
                    shape.setAttribute('stroke-dasharray', dash);
                else
                    shape.removeAttribute('stroke-dasharray');
                const originals = themeSvgOriginals.get(shape) || {};
                themeSvgOriginals.set(shape, { ...originals, fill: String(p.fill || '#94a3b8'), stroke: String(p.stroke || p.fill || '#94a3b8') });
            }
            const titleText = g.querySelector(':scope > text');
            if (titleText) {
                titleText.setAttribute('fill', String(p.text || '#475569'));
                const originals = themeSvgOriginals.get(titleText) || {};
                themeSvgOriginals.set(titleText, { ...originals, fill: String(p.text || '#475569') });
            }
        }
    }
    /** Refresh every graph-facing actor and room presentation surface for one live-state update. */
    static updatePlayer(liveState) {
        updateRoomPresentation(liveState);
        updateSpecialists(liveState);
        updateGraphActorIndicators(liveState);
    }
    // -------------------------------------------------------------------------
    // Run-mode controls
    // -------------------------------------------------------------------------

    /** Keep actor selectors consistent with unified mode and the current Lead/Solve/idle state. */
    static updateRunRosterVisibility(runMode) {
        const mode = String(runMode || 'idle').toLowerCase();
        const allMode = ifplayerFrobozzMode();
        const specialistsActive = allMode || mode === 'solve';
        /* In unified mode the left Agents rail is the one and only actor selector.
           A second row of Player/Agatha/Holmes/Perot/Watson tabs inside Session is
           redundant and, worse, can make the Session owner disagree with the rest
           of the workspace.  Keep those tabs exactly as before in single-game mode. */
        const sessionTabsHost = ifGetElementById('session-agent-tabs');
        if (sessionTabsHost) {
            sessionTabsHost.hidden = allMode;
        }
        sessionAgentTabs.forEach(button => {
            const name = String(button.dataset.sessionAgent || '');
            const specialist = ['Perot', 'Holmes', 'Watson'].includes(name);
            button.hidden = allMode;
            button.classList.toggle('dormant', specialist && !specialistsActive);
            button.setAttribute('aria-disabled', specialist && !specialistsActive ? 'true' : 'false');
        });
        if (specialistSessionControls) {
            specialistSessionControls.hidden = false;
            specialistSessionControls.classList.toggle('dormant', !specialistsActive);
        }
        specialistSessionToggles.forEach(button => {
            // These are presentation selectors, not run controls. They remain
            // available regardless of Play/Solve/idle state so any saved session
            // can be inspected without changing runtime execution.
            button.hidden = false;
            button.disabled = false;
            button.classList.remove('dormant');
        });
        inventoryAgentTabs.forEach(button => {
            const name = String(button.dataset.inventoryCharacter || '');
            const specialist = ['Perot', 'Holmes', 'Watson'].includes(name);
            button.hidden = false;
            button.classList.toggle('dormant', specialist && !specialistsActive);
        });
        worldOwnerTabs.forEach(button => {
            const name = String(button.dataset.worldOwner || '');
            const specialist = ['Perot', 'Holmes', 'Watson'].includes(name);
            button.hidden = false;
            button.classList.toggle('dormant', specialist && !specialistsActive);
        });
        if (mode === 'play' && !ifplayerFrobozzMode()) {
            activeSessionAgent = 'Agatha';
            activeInventoryCharacter = 'Agatha';
            activeWorldOwner = 'Agatha';
        }
    }
    /** Paint Lead/Follow/Solve controls from authoritative run state without changing that state. */
    static updateRunModeControls(liveState) {
        const mode = String((liveState && liveState.run_mode) || 'idle').toLowerCase();
        const paused = !!(liveState && liveState.paused);
        const running = mode !== 'idle' && !paused;
        updateRunRosterVisibility(mode);
        // Player-facing authority is intentionally binary for now.  Follow means
        // the human Player owns the game and the world's primary agent mirrors it;
        // Lead means deterministic Play owns the turn stream and mirrors Agatha's
        // commands into the Player session. Solve remains implemented server-side
        // but intentionally has no UI entry point here.
        if (runModePlayButton) {
            const leading = mode === 'play' && running;
            const primaryAgent = primaryAgentForGame(cinterGameKey());
            const fillAgent = value => String(value || '').replace('{agent}', primaryAgent);
            // The control label is the action the click will perform, not the
            // current state.  The previous state-label behavior was backwards:
            // a button saying Follow actually started Lead, and a button saying
            // Lead actually stopped it.
            runModePlayButton.textContent = uiString(leading ? 'run_mode_follow' : 'run_mode_lead', leading ? 'Follow' : 'Lead');
            runModePlayButton.title = fillAgent(leading
                ? uiString('run_mode_lead_title', '{agent} is leading; click to return control to Player')
                : uiString('run_mode_follow_title', 'Player leads; click to let {agent} lead'));
            runModePlayButton.disabled = running && mode !== 'play';
            runModePlayButton.classList.toggle('active', leading);
            if (sessionLeadStatus)
                sessionLeadStatus.textContent = fillAgent(uiString(leading ? 'run_mode_lead_status' : 'run_mode_follow_status', leading ? '{agent} leads; Player follows.' : 'Player leads; {agent} follows.'));
        }
        if (runModeSolveButton) {
            // Solve is a second entry point to the exact same Lead/Follow hand-off
            // as #run-mode-play. While that hand-off is active, present the
            // operation the button will perform rather than a second solver mode.
            const following = mode === 'play' && running;
            runModeSolveButton.textContent = following ? 'Stop' : uiString('run_mode_solve', 'Solve');
            runModeSolveButton.disabled = running && mode !== 'play';
            runModeSolveButton.classList.toggle('active', following);
        }
    }
    /** Return the fixed IFPlayer runtime authority used for browser control requests. */
    static runtimeControlBases(all = false) {
        // Never fan browser requests out to legacy per-story ports.  The fixed
        // IFPlayer host is the sole local HTTP authority.
        const base = runtimeAssetBase();
        return base ? [base] : [];
    }
    /** POST an administrative control request to the runtime authority and surface HTTP/runtime failures. */
    static async broadcastRuntimePost(path, body) {
        // Kept for true administrative fan-out only. Gameplay controls in ``all``
        // mode intentionally do NOT use this; viewing another specialist must never
        // wake that world.
        const bases = runtimeControlBases(true);
        const responses = await Promise.all(bases.map(base => fetch(`${base}${path}`, { method: 'POST', mode: 'cors', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) })));
        const payloads = await Promise.all(responses.map(r => r.json().catch(() => ({}))));
        const bad = responses.findIndex(r => !r.ok);
        if (bad >= 0) {
            throw new Error(payloads[bad].error || `HTTP ${responses[bad].status}`);
        }
        return payloads[0] || {};
    }
    /** Start, pause, or resume Lead/Solve execution while respecting browser-owned sessions. */
    static async setRunMode(mode) {
        mode = String(mode || '').toLowerCase();
        const browserPlay = mode === 'play' && CIFRuntime.browserOwnsSession();
        const state = browserPlay ? CIFRuntime.browserLeadState() : {
            mode: String((lastLiveState && lastLiveState.run_mode) || window.CINTERFORGE_IF_GLOBAL_RUN_MODE || 'idle').toLowerCase(),
            paused: !!(lastLiveState && lastLiveState.operator_paused !== undefined ? lastLiveState.operator_paused : lastLiveState && lastLiveState.paused),
        };
        const action = state.mode === mode && !state.paused ? 'pause' : (state.mode === mode && state.paused ? 'resume' : 'start');
        try {
            let payload;
            if (browserPlay) {
                payload = await CIFRuntime.setBrowserLead(action !== 'pause');
                if (payload.task)
                    payload.task.then(result => {
                        if (!lastLiveState || typeof lastLiveState !== 'object')
                            lastLiveState = {};
                        if (result && result.player_session) {
                            applyBrowserSessionState(result.player_session, cinterGameKey());
                        }
                        // The browser producer owns run completion; there is no Python
                        // heartbeat that will later repaint these controls.  Commit the
                        // completed/stopped state immediately so Solve returns from Stop
                        // and Graph markers are redrawn from the final Player session.
                        lastLiveState.run_mode = String((result && result.mode) || 'play');
                        lastLiveState.paused = result ? !!result.paused : true;
                        lastLiveState.operator_paused = lastLiveState.paused;
                        window.CINTERFORGE_IF_GLOBAL_RUN_MODE = lastLiveState.run_mode;
                        window.CINTERFORGE_IF_GLOBAL_RUN_PAUSED = lastLiveState.paused;
                        updateRunModeControls(lastLiveState);
                        renderSession();
                        if (stageMode === 'graph') {
                            updatePlayer(lastLiveState);
                        }
                    }).catch(err => {
                        console.error('[ifplayer lead] Browser JavaScript Z-machine Lead failed', err);
                        setLiveIndicator(`Lead failed: ${err.message || err}`);
                    });
            }
            else if (ifplayerFrobozzMode()) {
                const game = cinterGameKey();
                await Promise.all(Object.keys(window.CINTERFORGE_IF_CONTROL_PORTS || {}).map(alias => postRuntimeForGame(alias, 'world-active', { active: alias === game })));
                payload = await postRuntimeForGame(game, '/run-mode', { mode, action });
            }
            else {
                const r = await runtimeFetch('/run-mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode, action }) });
                payload = await r.json().catch(() => ({}));
                if (!r.ok || payload.ok === false) {
                    throw new Error(payload.error || `HTTP ${r.status}`);
                }
            }
            window.CINTERFORGE_IF_GLOBAL_RUN_MODE = String(payload.mode || mode);
            window.CINTERFORGE_IF_GLOBAL_RUN_PAUSED = !!payload.paused;
            if (lastLiveState) {
                lastLiveState.run_mode = payload.mode;
                lastLiveState.paused = !!payload.paused;
                lastLiveState.operator_paused = !!payload.paused;
                lastLiveState.solve_mode = payload.mode === 'solve';
            }
            sessionHistory && (sessionHistory.dataset.initialized = '');
            updateRunModeControls(lastLiveState || {});
            renderSession();
            setLiveIndicator(uiString(payload.mode === 'solve' ? 'run_mode_solve_status' : 'run_mode_play_status', payload.mode === 'solve' ? 'SOLVE' : 'PLAY'));
        }
        catch (err) {
            setLiveIndicator(`Control failed: ${err.message || err}`);
            updateRunModeControls(lastLiveState || {});
        }
    }
    /** Synchronize Pause/Resume and card-generation controls with traversal authority and state. */
    static updatePauseControl(liveState) {
        if (!traversalPauseButton)
            return;
        const state = String((liveState.status || {}).exploration_status || '').toLowerCase(), paused = !!liveState.paused || state === 'paused', controllable = CIFRuntime.browserOwnsSession() || (!!runtimeControlPort() && (state === 'running' || state === 'paused' || state === ''));
        traversalPauseButton.disabled = !controllable;
        traversalPauseButton.dataset.paused = paused ? 'true' : 'false';
        traversalPauseButton.textContent = paused ? 'Resume' : 'Pause';
        traversalPauseButton.title = controllable ? (paused ? 'Resume Interactive Fiction traversal' : 'Pause Interactive Fiction traversal') : 'Traversal control unavailable';
        updateRunModeControls(liveState);
        if (generateCardsButton) {
            generateCardsButton.disabled = !(controllable && paused);
            generateCardsButton.title = paused ? 'Generate 1024\u00d7645 cards for all known Agents, Rooms, and Objects' : 'Pause traversal to generate cards';
        }
    }
    /** Request card generation for known actors, rooms, and objects while traversal is paused. */
    static async generateAllCards() {
        if (!lastLiveState)
            return;
        const state = String((lastLiveState.status || {}).exploration_status || '').toLowerCase();
        const paused = !!lastLiveState.paused || state === 'paused';
        const controllable = CIFRuntime.browserOwnsSession() || (!!runtimeControlPort() && (state === 'running' || state === 'paused' || state === ''));
        if (!controllable || !paused) {
            setLiveIndicator('Pause traversal to generate cards');
            return;
        }
        const base = runtimeAssetBase();
        if (!base)
            return;
        const old = generateCardsButton ? generateCardsButton.textContent : '';
        if (generateCardsButton) {
            generateCardsButton.disabled = true;
            generateCardsButton.textContent = 'Generating\u2026';
        }
        try {
            const theme = darkUi ? 'dark' : 'light', r = await fetch(`${base}/generate_cards?theme=${theme}`, { method: 'POST', mode: 'cors', cache: 'no-store' }), body = await r.json().catch(() => ({}));
            if (!r.ok || body.ok === false)
                throw new Error(body.error || `HTTP ${r.status}`);
            const c = body.counts || {};
            setLiveIndicator(`Cards generated: ${Number(c.agents || 0)} agents, ${Number(c.rooms || 0)} rooms, ${Number(c.objects || 0)} objects`);
        }
        catch (err) {
            console.error('card generation failed', err);
            setLiveIndicator(`Card generation failed: ${err.message || err}`);
        }
        finally {
            if (generateCardsButton) {
                generateCardsButton.textContent = old;
            }
            updatePauseControl(lastLiveState);
        }
    }
    /** Toggle traversal pause through the browser-owned session or runtime HTTP authority. */
    static async toggleTraversalPause() {
        if (!traversalPauseButton || traversalPauseButton.disabled || !lastLiveState) {
            return;
        }
        const paused = traversalPauseButton.dataset.paused === 'true';
        traversalPauseButton.disabled = true;
        try {
            if (CIFRuntime.browserOwnsSession()) {
                const payload = await CIFRuntime.setBrowserLead(paused);
                const nextPaused = !!payload.paused;
                lastLiveState.run_mode = 'play';
                lastLiveState.paused = nextPaused;
                lastLiveState.operator_paused = nextPaused;
                lastLiveState.status = lastLiveState.status || {};
                lastLiveState.status.exploration_status = nextPaused ? 'paused' : 'running';
                if (payload.task)
                    payload.task.catch(err => setLiveIndicator(`Lead failed: ${err.message || err}`));
                updatePauseControl(lastLiveState);
                setLiveIndicator(nextPaused ? 'Paused' : 'Resuming…');
                return;
            }
            const base = runtimeAssetBase();
            if (!base) {
                throw new Error('Traversal control unavailable');
            }
            const action = paused ? 'resume' : 'pause';
            const r = await fetch(`${base}/${action}`, { method: 'POST', mode: 'cors', cache: 'no-store' });
            if (!r.ok) {
                throw new Error(`HTTP ${r.status}`);
            }
            const nextPaused = !paused;
            lastLiveState.paused = nextPaused;
            lastLiveState.status = lastLiveState.status || {};
            lastLiveState.status.exploration_status = nextPaused ? 'paused' : 'running';
            updatePauseControl(lastLiveState);
            setLiveIndicator(nextPaused ? 'Paused' : 'Resuming…');
        }
        catch (err) {
            console.error('traversal control failed', err);
            setLiveIndicator(`Control failed: ${err.message || err}`);
            updatePauseControl(lastLiveState);
        }
    }
    // -------------------------------------------------------------------------
    // Run clock and status chrome
    // -------------------------------------------------------------------------

    /** Keep the visible run clock moving while deterministic Lead is active. */
    static updateRunTimer(liveState) {
        const mode = String((liveState && liveState.run_mode) || 'idle').toLowerCase();
        const paused = !!(liveState && (liveState.operator_paused !== undefined ? liveState.operator_paused : liveState.paused));
        const followingLead = mode === 'play' && !paused;
        const now = performance.now();
        const serverSeconds = Math.max(0, Number(((liveState || {}).status || {}).active_run_seconds || 0));
        if (serverSeconds > ifPlayerRunTimer.accumulatedSeconds && !ifPlayerRunTimer.running)
            ifPlayerRunTimer.accumulatedSeconds = serverSeconds;
        if (followingLead && !ifPlayerRunTimer.running) {
            ifPlayerRunTimer.segmentStartedMilliseconds = now;
            ifPlayerRunTimer.running = true;
        }
        else if (!followingLead && ifPlayerRunTimer.running) {
            ifPlayerRunTimer.accumulatedSeconds += Math.max(0, (now - Number(ifPlayerRunTimer.segmentStartedMilliseconds || now)) / 1000);
            ifPlayerRunTimer.segmentStartedMilliseconds = null;
            ifPlayerRunTimer.running = false;
        }
        CIFAgents.renderRunTimer();
    }
    /** Reset the visible run clock when the user explicitly starts a New Game. */
    static resetRunTimer() {
        ifPlayerRunTimer.accumulatedSeconds = 0;
        ifPlayerRunTimer.segmentStartedMilliseconds = ifPlayerRunTimer.running ? performance.now() : null;
        CIFAgents.renderRunTimer();
    }
    /** Render the browser-side run clock independently of gameplay heartbeats. */
    static renderRunTimer() {
        if (!topRunTimeProgress) {
            return;
        }
        if (window.CIPlayerTime?.IsActive?.()) {
            topRunTimeProgress.textContent = `Time: ${window.CIPlayerTime.FormatClock()}`;
            return;
        }
        let totalSeconds = ifPlayerRunTimer.accumulatedSeconds;
        if (ifPlayerRunTimer.running && ifPlayerRunTimer.segmentStartedMilliseconds !== null)
            totalSeconds += Math.max(0, (performance.now() - ifPlayerRunTimer.segmentStartedMilliseconds) / 1000);
        const total = Math.max(0, Math.floor(totalSeconds));
        const hours = Math.floor(total / 3600);
        const minutes = Math.floor((total % 3600) / 60);
        const seconds = total % 60;
        topRunTimeProgress.textContent = `${uiString('run_time_label')}: ${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
    }
    /** Update status chrome, progress counters, command activity, and the visible response summary. */
    static updateChrome(liveState) {
        const status = liveState.status || {};
        CIFAgents.updateRunTimer(liveState);
        const setText = (node, value) => {
            if (node && node.textContent !== value) {
                node.textContent = value;
            }
        };
        if (window.CIFLobby) {
            CIFLobby.updateHeaderPresentation(liveState);
        }
        updateSpecialistSessionControls(liveState);
        updatePauseControl(liveState);
        const unifiedTotals = ifplayerFrobozzMode() ? (liveState.unified_player_totals || unifiedPlayerTotals()) : null;
        if (topWorldProgressLabel) {
            setText(topWorldProgressLabel, unifiedTotals ? uiString('all_mode_total_label', 'All Games') : primaryAgentForGame(cinterGameKey()));
        }
        setText(topObjectsProgress, `${uiString('all_mode_total_objects_label', 'Objects')}: ${String(unifiedTotals ? unifiedTotals.objects : (status.objects_found || '0 / 0')).replace(/\s+/g, '')}`);
        setText(topRoomsProgress, `${uiString('all_mode_total_rooms_label', 'Rooms')}: ${String(unifiedTotals ? unifiedTotals.rooms : (status.traversed_rooms || '0 / 0')).replace(/\s+/g, '')}`);
        if (topScoreProgress)
            setText(topScoreProgress, `${uiString('all_mode_total_score_label', 'Score')}: ${String(unifiedTotals ? unifiedTotals.score : (status.score || '? / ?')).replace(/\s+/g, '')}`);
        CIFAgents.renderRunTimer();
        const player = liveState.player_session || {};
        if (topPlayerObjectsProgress)
            setText(topPlayerObjectsProgress, `Objects: ${String(player.objects_found || '0 / 0').replace(/\s+/g, '')}`);
        if (topPlayerRoomsProgress)
            setText(topPlayerRoomsProgress, `Rooms: ${String(player.rooms_found || '0 / 0').replace(/\s+/g, '')}`);
        if (topPlayerScoreProgress)
            setText(topPlayerScoreProgress, `Score: ${String(player.score || '? / ?').replace(/\s+/g, '')}`);
        const commandPhase = String(status.command_activity || 'idle').toLowerCase();
        const commandActive = ['planning', 'trying', 'waiting'].includes(commandPhase);
        setText(bottomExplorerStatus, `${String(status.exploration_status || 'running').toUpperCase()} / ${String(status.stagnation || 'normal').toUpperCase()} - Commands: ${Number(status.commands_issued || 0)} (${Number(status.commands_per_minute || 0).toFixed(1)}/min) \u00b7 Unique: ${Number(status.attempted_actions || 0)}`);
        if (bottomExplorerStatus.classList.contains('command-active') !== commandActive) {
            bottomExplorerStatus.classList.toggle('command-active', commandActive);
        }
        const explorerTitle = `Agatha: ${commandPhase}${status.current_command ? ` \u00b7 ${status.current_command}` : ''}`;
        if (bottomExplorerStatus.title !== explorerTitle) {
            bottomExplorerStatus.title = explorerTitle;
        }
        const command = String(liveState.last_command || '').replace(/\s+/g, ' ').trim();
        const presentedResponse = String(liveState.last_response || '').split('\n').filter(line => {
            const marker = line.trim();
            return marker !== '>' && marker !== 'EOT';
        }).join(' ').replace(/\s+/g, ' ').trim();
        setText(bottomResponse, command && presentedResponse ? `${command} > ${presentedResponse}` : (command || presentedResponse));
    }
    // -------------------------------------------------------------------------
    // Authoritative live-state application and transport
    // -------------------------------------------------------------------------

    /** Accept one authoritative live-state snapshot and refresh only presentation surfaces whose data changed. */
    static applyLiveState(liveState) {
        if (!liveState || typeof liveState !== 'object')
            return;
        const nextExplorationStatus = String((liveState.status || {}).exploration_status || 'running').toLowerCase();
        const resumedFromInterrupted = lastExplorationStatus === 'interrupted' && nextExplorationStatus !== 'interrupted';
        const topologyRevision = Number(liveState.topology_revision || 0);
        const topologyChanged = lastTopologyRevision !== null && topologyRevision !== lastTopologyRevision;
        lastTopologyRevision = topologyRevision;
        lastExplorationStatus = nextExplorationStatus;
        // /player/command is the publication point for a completed human Player
        // turn.  The runtime may publish transient restore/startup observations
        // for that same command generation while Frotz is reconstructed.  Equal
        // generations are therefore not newer state.  Once a completed POST has
        // established a floor, only a strictly newer generation may replace it.
        if (liveState.player_session && lastLiveState && lastLiveState.player_session && playerSessionCommandFloor > 0) {
            const incomingPlayerCommands = Number(liveState.player_session.commands_issued || 0);
            if (incomingPlayerCommands <= playerSessionCommandFloor) {
                liveState = { ...liveState, player_session: lastLiveState.player_session };
            }
            else {
                playerSessionCommandFloor = incomingPlayerCommands;
            }
        }
        lastLiveState = liveState;
        updateChrome(liveState);
        const revision = Number(liveState.major_revision || 0), shouldReset = topologyChanged || resumedFromInterrupted;
        /* Heartbeats are authoritative transport, not render commands.  Build a
           compact signature for the parts of live state that can actually move or
           restyle Babylon content.  This prevents a 100-500 ms heartbeat from
           walking every room/object mesh when only timers/counters changed. */
        const mapSignature = JSON.stringify({
            room: liveState.current_room || '',
            location: liveState.current_location || '',
            movement: liveState.movement_events || [],
            object_locations: liveState.object_locations || {},
            object_states: liveState.object_states || {},
            inventories: liveState.character_inventories || [],
            specialists: liveState.specialists || [],
        });
        const mapPresentationChanged = shouldReset || mapSignature !== CIFAgents._lastMapPresentationSignature;
        CIFAgents._lastMapPresentationSignature = mapSignature;
        if (revision !== Number(pageMajorRevision || 0)) {
            refreshMajorSurfaces(revision, shouldReset).then(() => {
                if (stageMode === 'map' && mapPresentationChanged)
                    updateMapLive(liveState);
                else if (stageMode === 'graph')
                    updatePlayer(liveState);
            });
        }
        else {
            if (shouldReset && stageMode === 'graph')
                reset();
            if (stageMode === 'map' && mapPresentationChanged)
                updateMapLive(liveState);
            else if (stageMode === 'graph')
                updatePlayer(liveState);
        }
        if (sessionTab) {
            const n = Number((liveState.human_loop || {}).pending_questions || 0);
            const label = `Session${n ? ` (${n})` : ''} \u00b7 F1`;
            if (sessionTab.textContent !== label) {
                sessionTab.textContent = label;
            }
        }
        // During Play, loadLiveState owns Session refresh and awaits it before
        // acknowledging the frame. Solve keeps the established fire-and-forget
        // Session refresh behavior.
        if (stageMode === 'session' && activeSessionAgent !== 'Player' && String(liveState.run_mode || '').toLowerCase() !== 'play')
            loadHumanSession();
        // Session UI is driven directly by authoritative player_session state.
        // There is no heartbeat anymore, so render it when that visible payload
        // actually changes (including the initial bootstrap load) rather than
        // waiting for the user to type a command.
        if (stageMode === 'session' && activeSessionAgent === 'Player') {
            const playerSessionSignature = JSON.stringify(liveState.player_session || {});
            if (playerSessionSignature !== CIFAgents._lastPlayerSessionPresentationSignature) {
                CIFAgents._lastPlayerSessionPresentationSignature = playerSessionSignature;
                renderSession();
            }
        }
        // Saves change only through explicit Player save/restore/delete actions.
        // Do not refetch and rebuild the Saves control on every heartbeat.
        const inventorySignature = JSON.stringify(liveState.character_inventories || []);
        if (inventorySignature !== CIFAgents._lastInventoryPresentationSignature) {
            CIFAgents._lastInventoryPresentationSignature = inventorySignature;
            renderInventory(liveState);
        }
        if (activePanel === 'status') {
            const statusSignature = JSON.stringify({ status: liveState.status || {}, room: liveState.current_room || '', location: liveState.current_location || '', last_command: liveState.last_command || '', last_response: liveState.last_response || '' });
            if (statusSignature !== CIFAgents._lastStatusPresentationSignature) {
                CIFAgents._lastStatusPresentationSignature = statusSignature;
                renderStatus(liveState);
            }
        }
        setLiveIndicator(String(liveState.last_command || '').trim() ? `Connected > ${liveState.last_command}` : 'Connected');
    }
    /** Acknowledge a deterministic Play frame after the browser has painted the corresponding state. */
    static async acknowledgePlayFrame(live) {
        const mode = String((live && live.run_mode) || '').toLowerCase();
        const sequence = Number((live && live.play_ui_sequence) || 0);
        if (mode !== 'play' || !sequence || sequence <= lastAcknowledgedPlaySequence) {
            return;
        }
        try {
            const response = await runtimeFetch('/play/ack', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sequence })
            });
            if (response.ok) {
                lastAcknowledgedPlaySequence = sequence;
            }
        }
        catch (_err) {
        }
    }
    /**
     * watchRuntimeChanges()
     *
     * Hold one runtime request open until authoritative presentation data changes.
     * This is event-driven transport: no timer reloads live state or movement.
     */
    static async watchRuntimeChanges() {
        if (CIFAgents._changeWatchRunning) {
            return;
        }
        CIFAgents._changeWatchRunning = true;
        let watchedBase = '';
        let liveRevision = -1;
        let movementRevision = -1;
        let reconnectFailures = 0;
        while (CIFAgents._changeWatchRunning) {
            try {
                if (!runtimeAssetBase()) {
                    await reloadRuntimeBootstrap();
                }
                const base = runtimeAssetBase();
                if (!base) {
                    throw new Error('IFPlayer runtime is unavailable');
                }
                if (base !== watchedBase) {
                    watchedBase = base;
                    liveRevision = -1;
                    movementRevision = -1;
                }
                const response = await fetch(`${base}/changes?live=${encodeURIComponent(liveRevision)}&movement=${encodeURIComponent(movementRevision)}`, { cache: 'no-store' });
                if (!response.ok) {
                    throw new Error(`HTTP ${response.status}`);
                }
                const change = await response.json();
                // The first response only primes revision counters.  Initial state
                // was loaded explicitly by bootstrap/switchUnifiedGame already.
                const priming = liveRevision < 0 || movementRevision < 0;
                const nextLiveRevision = Number(change.live_revision || 0);
                const nextMovementRevision = Number(change.movement_revision || 0);
                liveRevision = nextLiveRevision;
                movementRevision = nextMovementRevision;
                reconnectFailures = 0;
                if (priming) {
                    continue;
                }
                if (change.live_changed) {
                    await loadLiveState();
                }
                if (change.movement_changed && stageMode === 'map') {
                    await loadMovementEvents();
                }
            }
            catch (_err) {
                reconnectFailures += 1;
                setLiveIndicator('Runtime connection unavailable');
                const failedBase = runtimeAssetBase();
                const delayMs = Math.min(5000, 250 * (2 ** Math.min(reconnectFailures - 1, 5)));
                await new Promise(resolve => setTimeout(resolve, delayMs));
                // Under the unified single-server design, presentation bootstrap and
                // /changes normally share one origin. Reloading bootstrap from that
                // same dead origin cannot recover anything and only floods Safari's
                // console. Only attempt bootstrap recovery when a persistent outer
                // presentation host is explicitly different from the failed runtime.
                const presentationBase = String(window.CINTERFORGE_IFPLAYER_PRESENTATION_BASE || '').trim();
                let mayRefreshBootstrap = false;
                try {
                    mayRefreshBootstrap = !!presentationBase && new URL(presentationBase, window.location.href).origin !== new URL(failedBase || window.location.href, window.location.href).origin;
                }
                catch (_) {
                }
                if (mayRefreshBootstrap && (reconnectFailures === 1 || reconnectFailures % 4 === 0))
                    await reloadRuntimeBootstrap();
                const recoveredBase = runtimeAssetBase();
                watchedBase = '';
                liveRevision = -1;
                movementRevision = -1;
                if (recoveredBase && recoveredBase !== failedBase) {
                    console.info('[ifplayer runtime] reconnected after bootstrap refresh', { from: failedBase, to: recoveredBase });
                    reconnectFailures = 0;
                    await loadLiveState();
                    if (stageMode === 'map') {
                        await loadMovementEvents();
                    }
                }
            }
        }
    }
    /** Load the latest runtime state, merge unified-world context, paint it, and acknowledge deterministic Play. */
    static async loadLiveState() {
        // Resource-only Session/Play is browser-owned. There is no Python heartbeat
        // file to poll; browser VM/session events update the presentation directly.
        if (window.CINTERFORGE_IF_RESOURCE_ONLY) {
            return;
        }
        try {
            if (!runtimeAssetBase())
                await reloadRuntimeBootstrap();
            const r = await fetch(`${runtimeAssetUrl('ifplayer_live.json')}?t=${Date.now()}`, { cache: 'no-store' });
            if (!r.ok)
                throw new Error(`HTTP ${r.status}`);
            const live = await r.json();
            if (ifplayerFrobozzMode()) {
                unifiedWorldStates = { ...unifiedWorldStates, [cinterGameKey()]: live };
                await loadUnifiedWorldStates();
                live.unified_player_totals = unifiedPlayerTotals(unifiedWorldStates);
            }
            /* The loopback server can become reachable after the file:// shell has
               already loaded. Presentation configuration is runtime-served too, so
               retry it on the first successful heartbeat instead of leaving the Map
               category/context tab rows empty for the entire browser session. */
            if (!presentationConfigurationLoaded)
                await loadPresentationConfiguration();
            applyLiveState(live);
            if (ifplayerFrobozzMode() && babylonReady && stageMode === 'map')
                refreshUnifiedActorPositions().catch(() => { });
            if (String((live && live.run_mode) || '').toLowerCase() === 'play') {
                // Only fetch/render Session when Session is actually visible.  The
                // deterministic frame still waits for the currently visible surface
                // to paint before acknowledging the next VM turn.
                if (stageMode === 'session') {
                    await loadHumanSession();
                }
                await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            }
            await acknowledgePlayFrame(live);
            if (ifplayerFrobozzMode()) {
                await advanceCompletedStory(live);
            }
        }
        catch (_err) {
            setLiveIndicator('Heartbeat unavailable');
        }
    }
    /** Fetch and consume map movement events only when the Map surface is visible. */
    static async loadMovementEvents() {
        if (window.CINTERFORGE_IF_RESOURCE_ONLY) {
            return;
        }
        if (stageMode !== 'map')
            return;
        try {
            const r = await fetch(`${runtimeAssetUrl('current_movement.json')}?t=${Date.now()}`, { cache: 'no-store' });
            if (r.ok) {
                const body = await r.text();
                if (body !== CIFAgents._lastMovementPayload) {
                    CIFAgents._lastMovementPayload = body;
                    consumeMovementEvents({ movement_events: JSON.parse(body || '[]') });
                }
            }
        }
        catch (_err) { }
    }
}
// -----------------------------------------------------------------------------
// Compatibility aliases
//
// The surrounding IFPlayer presentation code historically calls these helpers as
// module-level functions. Keep the aliases explicit while CIFAgents owns the
// implementation so this readability pass does not alter call sites or behavior.
// -----------------------------------------------------------------------------

const setLiveIndicator = CIFAgents.setLiveIndicator.bind(CIFAgents);
const findRoomGroup = CIFAgents.findRoomGroup.bind(CIFAgents);
const svgRoomCenterInSpecialistOverlay = CIFAgents.svgRoomCenterInSpecialistOverlay.bind(CIFAgents);
const specialistMapPosition = CIFAgents.specialistMapPosition.bind(CIFAgents);
const updateSpecialists = CIFAgents.updateSpecialists.bind(CIFAgents);
const updateRoomPresentation = CIFAgents.updateRoomPresentation.bind(CIFAgents);
const updatePlayer = CIFAgents.updatePlayer.bind(CIFAgents);
const updateRunRosterVisibility = CIFAgents.updateRunRosterVisibility.bind(CIFAgents);
const updateRunModeControls = CIFAgents.updateRunModeControls.bind(CIFAgents);
const runtimeControlBases = CIFAgents.runtimeControlBases.bind(CIFAgents);
const broadcastRuntimePost = CIFAgents.broadcastRuntimePost.bind(CIFAgents);
// -----------------------------------------------------------------------------
// Graph/session compatibility helpers
// -----------------------------------------------------------------------------

/** Infer a presentation room from interpreter output when a structural room is not already available. */
function inferGraphRoomFromInterpreter(player) {
    const current = String((player && (player.current_location || player.current_room)) || '').trim();
    if (current && current !== 'Game Start') {
        return current;
    }
    const transcript = String((player && player.last_response) || '');
    if (!transcript || !graphSvg) {
        return '';
    }
    const normalize = value => String(value || '').replace(/\s+/g, ' ').trim().toLocaleLowerCase();
    // Compare interpreter lines directly with frozen Graphviz room labels. The
    // last exact room-heading line in a turn is the authoritative presentation
    // room; prompt/status text and prose cannot accidentally match it.
    const graphRooms = new Map();
    for (const g of graphSvg.querySelectorAll('g.node')) {
        for (const node of g.querySelectorAll(':scope > text')) {
            const label = String(node.textContent || '').replace(/\s+/g, ' ').trim();
            const key = normalize(label);
            if (!key || /^id\s*:/i.test(label)) {
                continue;
            }
            graphRooms.set(key, label);
        }
    }
    let best = '';
    for (const line of transcript.replace(/\r\n?/g, '\n').split('\n')) {
        const match = graphRooms.get(normalize(line));
        if (match) {
            best = match;
        }
    }
    return best;
}
/** Resolve an actor to its Graphviz room group using structural identity first and room-name matching second. */
function graphRoomGroupForActor(actor) {
    if (!graphSvg || !actor) {
        return null;
    }
    const exactId = String(actor.room_id || actor.map_room_id || '').trim();
    if (exactId && !exactId.startsWith('private-state:') && !exactId.startsWith('maze-belief:')) {
        const exact = findRoomGroup(exactId);
        if (exact) {
            return exact;
        }
    }
    const normalize = value => String(value || '').replace(/\s+/g, ' ').trim().toLocaleLowerCase();
    const roomName = normalize(actor.room_name || actor.current_location || '');
    if (!roomName) {
        return null;
    }
    for (const g of graphSvg.querySelectorAll('g.node')) {
        const labels = [...g.querySelectorAll(':scope > text')]
            .map(node => normalize(node.textContent)).filter(label => label && !label.startsWith('id:'));
        if (labels.some(label => label === roomName || label.includes(roomName) || roomName.includes(label))) {
            return g;
        }
    }
    return null;
}
/** Draw lightweight Player/Agatha indicators directly inside the Graphviz SVG. */
function updateGraphActorIndicators(liveState) {
    if (!graphSvg) {
        return;
    }
    graphSvg.querySelectorAll('.cif-live-actor-indicator').forEach(node => node.remove());
    const state = (liveState && typeof liveState === 'object') ? liveState : {};
    const player = (state.player_session && typeof state.player_session === 'object') ? state.player_session : {};
    const locations = (player.agent_locations && typeof player.agent_locations === 'object') ? player.agent_locations : {};
    const playerLoc = locations.Player || {};
    const agathaLoc = locations.Agatha || {};
    const actors = [
        {
            name: 'Player', color: '#00a7ff',
            room_id: playerLoc.room_id || player.current_room || state.current_room || '',
            room_name: playerLoc.room_name || player.current_location || state.current_location || '',
        },
        {
            name: 'Agatha', color: '#1677ff',
            room_id: agathaLoc.room_id || state.current_room || player.current_room || '',
            room_name: agathaLoc.room_name || state.current_location || player.current_location || '',
        },
    ];
    const placements = new Map();
    for (const actor of actors) {
        const roomGroup = graphRoomGroupForActor(actor);
        if (!roomGroup || typeof roomGroup.getBBox !== 'function') {
            continue;
        }
        let box;
        try {
            box = roomGroup.getBBox();
        }
        catch (_) {
            continue;
        }
        if (!box || !Number.isFinite(box.x) || !Number.isFinite(box.y)) {
            continue;
        }
        const roomKey = String(roomGroup.querySelector(':scope > title')?.textContent || actor.room_name || '');
        const ordinal = placements.get(roomKey) || 0;
        placements.set(roomKey, ordinal + 1);
        // Keep the live indicator in the room node's own SVG coordinate system.
        // Graphviz room groups may carry transforms; appending a root-level marker
        // using a child group's local getBBox() coordinates leaves the marker off
        // screen even though room recoloring works.  A child marker inherits the
        // exact same transform as the room it annotates.
        const ns = 'http://www.w3.org/2000/svg';
        const marker = document.createElementNS(ns, 'g');
        marker.setAttribute('class', 'cif-live-actor-indicator');
        marker.setAttribute('data-actor', actor.name);
        marker.setAttribute('pointer-events', 'none');
        const x = box.x + box.width / 2 + (ordinal ? 13 : -13);
        const y = box.y + box.height / 2;
        const circle = document.createElementNS(ns, 'circle');
        circle.setAttribute('cx', String(x));
        circle.setAttribute('cy', String(y));
        circle.setAttribute('r', '8');
        circle.setAttribute('fill', actor.color);
        circle.setAttribute('stroke', '#ffffff');
        circle.setAttribute('stroke-width', '2');
        const text = document.createElementNS(ns, 'text');
        text.setAttribute('x', String(x));
        text.setAttribute('y', String(y - 12));
        text.setAttribute('text-anchor', 'middle');
        text.setAttribute('font-size', '11');
        text.setAttribute('font-weight', '800');
        text.setAttribute('fill', actor.color);
        text.setAttribute('stroke', '#ffffff');
        text.setAttribute('stroke-width', '3');
        text.setAttribute('paint-order', 'stroke');
        text.textContent = actor.name;
        marker.appendChild(circle);
        marker.appendChild(text);
        roomGroup.appendChild(marker);
    }
}
/** Publish browser-owned Player session state into the shared IFPlayer presentation model. */
function applyBrowserSessionState(player, game = '') {
    if (!player) {
        return;
    }
    const eventGame = String(game || activeGameKey() || '');
    window.CINTERFORGE_IF_BROWSER_SESSION_CACHE = window.CINTERFORGE_IF_BROWSER_SESSION_CACHE || {};
    const previous = eventGame ? (window.CINTERFORGE_IF_BROWSER_SESSION_CACHE[eventGame] || {}) : {};
    const inferredRoom = inferGraphRoomFromInterpreter(player);
    const publishedRoom = String(player.current_location || player.current_room || '').trim();
    const priorRoom = String(previous.current_location || previous.current_room || '').trim();
    // Browser Z-machine observations do not currently publish a structural room
    // for every turn. Movement responses usually contain a room heading, while
    // TAKE/OPEN/terminal responses do not. Preserve the last presentation room
    // across those turns instead of snapping back to Game Start and deleting the
    // Graph indicators.
    const presentationRoom = inferredRoom || ((publishedRoom && publishedRoom !== 'Game Start') ? publishedRoom : ((priorRoom && priorRoom !== 'Game Start') ? priorRoom : ''));
    if (presentationRoom) {
        const owner = String(player.last_agent || 'Player');
        const visited = Array.isArray(player.visited_rooms) ? [...player.visited_rooms] : [];
        if (!visited.some(value => String(value || '').trim().toLocaleLowerCase() === presentationRoom.toLocaleLowerCase())) {
            visited.push(presentationRoom);
        }
        player = { ...player, current_location: presentationRoom, current_room: presentationRoom, visited_rooms: visited };
        player.agent_locations = { ...(player.agent_locations || {}), [owner]: { room_id: presentationRoom, room_name: presentationRoom } };
        if (owner !== 'Player')
            player.agent_locations.Player = { room_id: presentationRoom, room_name: presentationRoom };
    }
    if (eventGame) {
        window.CINTERFORGE_IF_BROWSER_SESSION_CACHE[eventGame] = player;
    }
    // Player/Follow is one continuous browser-owned journey even when Frobozz
    // crosses story boundaries. Keep a presentation-only transcript accumulator
    // keyed by game + durable event id; this never owns interpreter state.
    const follow = window.CINTERFORGE_IF_PLAYER_FOLLOW_TRANSCRIPT || (window.CINTERFORGE_IF_PLAYER_FOLLOW_TRANSCRIPT = { events: [], seen: new Set() });
    for (const row of (Array.isArray(player.events) ? player.events : [])) {
        const key = `${eventGame}:${Number(row.id || 0)}`;
        if (follow.seen.has(key)) {
            continue;
        }
        follow.seen.add(key);
        follow.events.push({ ...row, game: eventGame, lead_agent: String(row.agent || row.speaker || 'Player'), agent: 'Player' });
    }
    if (follow.events.length > 4000) {
        follow.events.splice(0, follow.events.length - 4000);
    }
    // Off-screen interpreter turns are state, not presentation. A CCA turn must
    // never repaint a Zork graph/session merely because that title is inspected.
    if (ifplayerFrobozzMode() && eventGame && eventGame !== String(activeGameKey() || '')) {
        return;
    }
    if (!lastLiveState || typeof lastLiveState !== 'object')
        lastLiveState = {};
    lastLiveState.player_session = player;
    // Browser Session is the live-game authority. Project its state onto the
    // legacy world-shaped presentation object so Status, map markers, chrome
    // and every agent view consume the same VM turn instead of stale Python
    // traversal counters.
    lastLiveState.current_location = player.current_location || 'Game Start';
    lastLiveState.current_room = player.current_room || '';
    lastLiveState.last_command = player.last_command || '';
    lastLiveState.last_response = player.last_response || '';
    lastLiveState.room_contents = player.room_contents || [];
    lastLiveState.known_exits = player.known_exits || [];
    lastLiveState.known_puzzles = player.known_puzzles || [];
    // The frozen SVG supplies geometry only. Live map-state colors belong to
    // the browser Session authority, so derive a presentation overlay directly
    // from the rooms the shared JavaScript Z-machine VM has actually visited. This keeps the
    // graph live without resurrecting Python traversal/room-presentation state.
    const normalizeRoomName = value => String(value || '').trim().toLocaleLowerCase().replace(/\s+/g, ' ');
    const visitedNames = new Set((player.visited_rooms || []).map(normalizeRoomName).filter(Boolean));
    const currentName = normalizeRoomName(player.current_location);
    const roomPresentation = {};
    if (graphSvg) {
        for (const g of graphSvg.querySelectorAll('g.node')) {
            const title = g.querySelector(':scope > title');
            const roomId = String(title && title.textContent || '').trim();
            if (!roomId) {
                continue;
            }
            // Graphviz room labels are the authoritative human-readable bridge
            // from browser Session room observations to frozen graph node ids.
            const labels = [...g.querySelectorAll(':scope > text')]
                .map(node => normalizeRoomName(node.textContent)).filter(Boolean);
            const matchedName = [...visitedNames].find(name => labels.some(label => label === name || label.includes(name) || name.includes(label)));
            if (!matchedName) {
                continue;
            }
            const isCurrent = currentName && matchedName === currentName;
            const mapState = isCurrent && player.story_complete ? 'completed' : isCurrent ? 'frontier' : 'visited';
            const fill = mapState === 'completed' ? '#16a34a' : mapState === 'frontier' ? '#2563eb' : '#7e22ce';
            roomPresentation[roomId] = {
                map_state: mapState, role: 'ordinary', discovered: true, maze: false, orphaned: false, portal: false,
                fill, stroke: fill, stroke_width: '1.8', stroke_dasharray: '', text: '#ffffff'
            };
        }
    }
    lastLiveState.room_presentation = roomPresentation;
    lastLiveState.status = {
        ...(lastLiveState.status || {}),
        command_activity: String(player.last_speaker || player.last_agent || 'Player'),
        current_command: player.last_command || '',
        commands_issued: Number(player.commands_issued || 0),
        commands_completed: Number(player.commands_completed || player.commands_issued || 0),
        commands_per_minute: Number(player.commands_per_minute || 0),
        attempted_actions: Number(player.attempted_actions || 0),
        state_count: Number(player.state_count || 0),
        transition_count: Number(player.transition_count || 0),
        traversed_rooms: `${Number(player.rooms_found || 0)} / ${Number((lastLiveState.rooms || []).length || 0)}`,
        exploration_status: player.story_complete ? 'complete' : 'running',
    };
    playerSessionCommandFloor = Math.max(playerSessionCommandFloor, Number(player.commands_issued || 0));
    // Commit lightweight panels synchronously, then update graph/map geometry
    // on the next frame. Graphviz layout is not part of this per-turn path.
    renderSession();
    renderInventory(lastLiveState);
    if (activePanel === 'status') {
        renderStatus(lastLiveState);
    }
    updateChrome(lastLiveState);
    requestAnimationFrame(() => {
        if (stageMode === 'graph') {
            updatePlayer(lastLiveState);
        }
        if (stageMode === 'map') {
            updateMapLive(lastLiveState);
        }
    });
}
window.addEventListener('cinterforge-zmachine-session-state', event => {
    const detail = (event && event.detail) || {};
    applyBrowserSessionState(detail.player_session, detail.game);
});
window.addEventListener('cinterforge-zmachine-lead-step', event => {
    // Compatibility/progress notification only. cinterforge-zmachine-session-state
    // is the single live-state projection per interpreter turn; applying both
    // events doubled Session/Graph work and made one producer look like two.
});
const setRunMode = CIFAgents.setRunMode.bind(CIFAgents);
const updatePauseControl = CIFAgents.updatePauseControl.bind(CIFAgents);
const generateAllCards = CIFAgents.generateAllCards.bind(CIFAgents);
const toggleTraversalPause = CIFAgents.toggleTraversalPause.bind(CIFAgents);
const resetRunTimer = CIFAgents.resetRunTimer.bind(CIFAgents);
const updateChrome = CIFAgents.updateChrome.bind(CIFAgents);
const applyLiveState = CIFAgents.applyLiveState.bind(CIFAgents);
const acknowledgePlayFrame = CIFAgents.acknowledgePlayFrame.bind(CIFAgents);
const watchRuntimeChanges = CIFAgents.watchRuntimeChanges.bind(CIFAgents);
const loadLiveState = CIFAgents.loadLiveState.bind(CIFAgents);
const loadMovementEvents = CIFAgents.loadMovementEvents.bind(CIFAgents);
CIFAgents._runTimerInterval = window.setInterval(() => CIFAgents.renderRunTimer(), 250);
