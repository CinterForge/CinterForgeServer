/*
 * CinterForge Interactive Fiction viewer
 * ======================================
 *
 * This file is the browser-side presentation/application layer. It renders
 * solver state published as JSON/SVG/glTF; it does not own game knowledge.
 * Presentation configuration lives in current_state_config.json, while theme
 * appearance lives in current_state.css. All asset references are relative to
 * the staged viewer or its relative /ui/ runtime namespace.
 *
 * Important startup rule: the viewer is commonly opened from file:// before
 * the traversal loopback server is fully listening. Runtime/config fetches must
 * therefore remain reconnect-safe and may not assume the first request succeeds.
 */


// -----------------------------------------------------------------------------
// Runtime asset transport
// -----------------------------------------------------------------------------
// The viewer is intentionally launchable from a file:// URL because CinterForge
// publishes the story viewer as a local artifact. Browsers prohibit fetch() from
// file:// pages, so runtime JSON/SVG/glTF is fetched through the traversal's
// loopback HTTP server. current_state_bootstrap.js contains only that ephemeral
// server address; all presentation/model state remains in JSON.
/**
 * Return runtime control port information used by the local runtime transport.
 */
function runtimeControlPort() {
    const ports = window.CINTERFORGE_IF_CONTROL_PORTS || null;
    if (ports) {
        const active = String(window.CINTERFORGE_IF_ACTIVE_GAME || 'cca');
        const selected = Number(ports[active] || 0);
        if (Number.isInteger(selected) && selected > 0) return selected;
    }
    const port = Number(window.CINTERFORGE_IF_CONTROL_PORT || 0);
    return Number.isInteger(port) && port > 0 ? port : 0;
}
/**
 * Return runtime asset base information used by the local runtime transport.
 */
function runtimeAssetBase() {
    const port = runtimeControlPort();
    return port ? `http://127.0.0.1:${port}` : '';
}
/**
 * Return runtime asset url information used by the local runtime transport.
 */
function runtimeAssetUrl(name) {
    const base = runtimeAssetBase();
    const relativeName = encodeURIComponent(String(name || ''));
    return base ? `${base}/ui/${relativeName}` : String(name || '');
}
/** Fetch a traversal-control endpoint, refreshing a stale bootstrap port once. */
async function runtimeFetch(path, options = {}) {
    const cleanPath = `/${String(path || '').replace(/^\/+/, '')}`;
    let base = runtimeAssetBase();
    if (!base) {
        await reloadRuntimeBootstrap();
        base = runtimeAssetBase();
    }
    if (!base) throw new Error('Traversal control unavailable');
    try {
        return await fetch(`${base}${cleanPath}`, {cache:'no-store', ...options});
    } catch (firstError) {
        const oldPort = runtimeControlPort();
        await reloadRuntimeBootstrap();
        const newBase = runtimeAssetBase();
        if (!newBase || runtimeControlPort() === oldPort) throw firstError;
        return fetch(`${newBase}${cleanPath}`, {cache:'no-store', ...options});
    }
}
/**
 * Handle reload runtime bootstrap for this part of the Interactive Fiction viewer.
 */
function reloadRuntimeBootstrap() {
    return new Promise(resolve => {
        const old = document.getElementById('if-runtime-bootstrap-refresh');
        if (old)
            old.remove();
        const script = document.createElement('script');
        script.id = 'if-runtime-bootstrap-refresh';
        script.src = `current_state_bootstrap.js?t=${Date.now()}`;
        script.onload = () => resolve(runtimeAssetBase());
        script.onerror = () => resolve('');
        document.head.appendChild(script);
    });
}


// Static HTML element references.
const viewport = document.getElementById('viewport');
const playerMarker = document.getElementById('player-marker');
const specialistOverlay = document.getElementById('specialist-overlay');
const sessionConsole = document.getElementById('session-console');
const sessionHistory = document.getElementById('session-history');
const sessionQuestions = document.getElementById('session-questions');
const sessionForm = document.getElementById('session-form');
const sessionInput = document.getElementById('session-input');
const sessionSend = document.getElementById('session-send');
const sessionConnection = document.getElementById('session-connection');
const sessionTitle = document.getElementById('session-title');
const sessionAgentTabs = [...document.querySelectorAll('.session-agent-tab')];
const specialistSessionToggles = [...document.querySelectorAll('.specialist-session-toggle')];
const specialistSessionControls = document.getElementById('specialist-session-controls');
const inventoryAgentTabs = [...document.querySelectorAll('#inventory-tabs .inventory-tab')];
const playerSaveControls = document.getElementById('player-save-controls');
const playerSaveSelect = document.getElementById('player-save-select');
const playerSaveCreate = document.getElementById('player-save-create');
const playerSaveRestore = document.getElementById('player-save-restore');
const playerSaveDelete = document.getElementById('player-save-delete');
const liveIndicator = document.getElementById('live-indicator');
const traversalPauseButton = document.getElementById('traversal-pause');
const runModePlayButton = document.getElementById('run-mode-play');
const runModeSolveButton = document.getElementById('run-mode-solve');
const generateCardsButton = document.getElementById('generate-cards');
const topObjectsProgress = document.getElementById('top-objects-progress');
const topPlayerObjectsProgress = document.getElementById('top-player-objects-progress');
const topPlayerRoomsProgress = document.getElementById('top-player-rooms-progress');
const topPlayerScoreProgress = document.getElementById('top-player-score-progress');
const worldOwnerTabs = [...document.querySelectorAll('.world-owner-tab')];
let activeWorldOwner = 'Player';
const topRoomsProgress = document.getElementById('top-rooms-progress');
const topScoreProgress = document.getElementById('top-score-progress');
const topRunTimeProgress = document.getElementById('top-run-time-progress');
const bottomExplorerStatus = document.getElementById('bottom-explorer-status');
const bottomResponse = document.getElementById('bottom-response');
const inventoryPanel = document.getElementById('inventory-panel');
const inventoryFrame = document.getElementById('inventory-frame');
const inventoryLegend = document.getElementById('inventory-legend');
const inventoryKeyhint = document.getElementById('inventory-keyhint');
const propertyPanel = document.getElementById('property-panel');
const propertyFrame = document.getElementById('property-frame');
const propertyLegend = document.getElementById('property-legend');
const propertySubtabs = document.getElementById('property-subtabs');
let graphSvg = viewport.querySelector('svg');
// Session, vocabulary, and learning-panel state.
let sessionEvents = [];
let sessionLastEventId = 0;
let sessionPendingQuestions = [];
let sessionLoading = false;
let activeSessionAgent = 'Player';
let vocabularyGroups = [];
let vocabularyLoading = false;
let vocabularyFilter = '';
let learningRows = [];
let learningSources = [];
let learningsLoading = false;
let learningSource = 'All';

// World-panel and major-surface state.
const panelKeys = ['status', 'rooms', 'objects', 'saves', 'puzzles', 'solutions', 'grammar', 'vocabulary', 'learnings'];
let activePanel = 'status';
let activeSubtype = {};
let panelData = {};
let lastLiveState = null;
let lastAcknowledgedPlaySequence = 0;
let lastExplorationStatus = '';
let lastTopologyRevision = null;
let pageMajorRevision = 0;
let majorRefreshPromise = null;
let gameMode = false;
let presentationConfig = {};
let runtimePresentation = {};
let activeMapCategory = '3d';
let presentationConfigurationLoaded = false;
let presentationConfigurationLoading = null;
let unifiedSpatialScene = null;
let selectedSpatialRoomId = '';

function activeGameKey() { return String(window.CINTERFORGE_IF_ACTIVE_GAME || 'cca'); }
function spatialWorldXYZ(room) {
    const xyz = Array.isArray(room && room.localXYZ) ? room.localXYZ.map(Number) : [0,0,0];
    for (const gid of (room && room.groups) || []) {
        const group = unifiedSpatialScene && unifiedSpatialScene.groups && unifiedSpatialScene.groups[gid];
        const off = group && Array.isArray(group.offset) ? group.offset.map(Number) : [0,0,0];
        xyz[0] += off[0] || 0; xyz[1] += off[1] || 0; xyz[2] += off[2] || 0;
    }
    return xyz;
}
async function loadUnifiedSpatialScene(force=false) {
    if (unifiedSpatialScene && !force) return unifiedSpatialScene;
    try {
        const r = await fetch(`${runtimeAssetUrl('unified_scene.json')}?t=${Date.now()}`, {cache:'no-store'});
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        unifiedSpatialScene = await r.json();
    } catch (_err) { unifiedSpatialScene = null; }
    return unifiedSpatialScene;
}
function applySpatialRoomToBabylon(room) {
    if (!room || !babylonRoomNodes) return;
    const node = babylonRoomNodes.get(String(room.canonical_room_id || ''));
    if (!node) return;
    const xyz = spatialWorldXYZ(room);
    if (node.position) { node.position.x = xyz[0]; node.position.y = xyz[1]; node.position.z = xyz[2]; }
}
async function saveSpatialRoom(room) {
    const r = await runtimeFetch('/spatial/room', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:room.id, localXYZ:room.localXYZ, groups:room.groups})});
    const body = await r.json().catch(()=>({})); if (!r.ok || body.ok === false) throw new Error(body.error || `HTTP ${r.status}`);
}
async function saveSpatialGroup(group) {
    const r = await runtimeFetch('/spatial/group', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:group.id, offset:group.offset})});
    const body = await r.json().catch(()=>({})); if (!r.ok || body.ok === false) throw new Error(body.error || `HTTP ${r.status}`);
}
function spatialNumberInput(value, onChange) {
    const input=document.createElement('input'); input.type='number'; input.step='1'; input.value=String(Number(value||0)); input.className='spatial-coordinate';
    input.addEventListener('change', async()=>{ try { await onChange(Number(input.value)); } catch(err) { setLiveIndicator(`${uiString('spatial_edit_failed','Spatial edit failed')}: ${err.message||err}`); } }); return input;
}
async function renderRoomBrowser() {
    propertyPanel.innerHTML = `<div class="panel-heading">${escapeHtml(uiString('room_browser_loading','Rooms'))}</div>`;
    const scene = await loadUnifiedSpatialScene();
    if (!scene || !scene.rooms) { propertyPanel.innerHTML=`<div class="panel-row-secondary">${escapeHtml(uiString('room_browser_unavailable','Unified spatial scene unavailable'))}</div>`; return; }
    const rooms=Object.values(scene.rooms).filter(r=>String(r.game||'')===activeGameKey()).sort((a,b)=>String(a.name||'').localeCompare(String(b.name||'')));
    if (!rooms.length) return;
    if (!selectedSpatialRoomId || !scene.rooms[selectedSpatialRoomId] || scene.rooms[selectedSpatialRoomId].game!==activeGameKey()) selectedSpatialRoomId=rooms[0].id;
    const room=scene.rooms[selectedSpatialRoomId];
    propertyPanel.innerHTML='';
    const heading=document.createElement('div'); heading.className='panel-heading'; heading.textContent=uiString('room_browser_title','Room Browser'); propertyPanel.appendChild(heading);
    const select=document.createElement('select'); select.className='room-browser-select'; rooms.forEach(r=>{const o=document.createElement('option');o.value=r.id;o.textContent=r.name||r.canonical_room_id;o.selected=r.id===room.id;select.appendChild(o)});
    select.addEventListener('change',()=>{selectedSpatialRoomId=select.value;renderRoomBrowser();}); propertyPanel.appendChild(select);
    const card=document.createElement('article'); card.className='room-browser-card'; card.innerHTML=`<div class="room-browser-card-title">${escapeHtml(room.name||'')}</div><div>${escapeHtml(room.description||'')}</div><div class="panel-row-secondary">${escapeHtml(uiString('canonical_room_id','Canonical room ID'))}: ${escapeHtml(room.canonical_room_id||'')}</div><div class="panel-row-secondary">${escapeHtml(uiString('game_label','Game'))}: ${escapeHtml(room.game||'')}</div>`; propertyPanel.appendChild(card);
    const coords=document.createElement('div'); coords.className='spatial-grid'; ['X','Y','Z'].forEach((axis,i)=>{const label=document.createElement('label');label.textContent=axis;label.appendChild(spatialNumberInput(room.localXYZ[i],async v=>{room.localXYZ[i]=v;applySpatialRoomToBabylon(room);await saveSpatialRoom(room);renderRoomBrowser();}));coords.appendChild(label)}); propertyPanel.appendChild(coords);
    const world=spatialWorldXYZ(room); const worldRow=document.createElement('div');worldRow.className='panel-row-secondary';worldRow.textContent=`${uiString('world_xyz_label','World XYZ')}: ${world.map(v=>Number(v).toFixed(2)).join(', ')}`;propertyPanel.appendChild(worldRow);
    for (const gid of room.groups||[]) { const group=scene.groups&&scene.groups[gid]; if(!group) continue; const box=document.createElement('div');box.className='spatial-group'; const gt=document.createElement('div');gt.className='panel-row-primary';gt.textContent=`${uiString('group_label','Group')}: ${group.name||gid}`;box.appendChild(gt); const grid=document.createElement('div');grid.className='spatial-grid'; ['X','Y','Z'].forEach((axis,i)=>{const label=document.createElement('label');label.textContent=axis;label.appendChild(spatialNumberInput(group.offset[i],async v=>{group.offset[i]=v;Object.values(scene.rooms).filter(r=>(r.groups||[]).includes(gid)).forEach(applySpatialRoomToBabylon);await saveSpatialGroup(group);renderRoomBrowser();}));grid.appendChild(label)});box.appendChild(grid);propertyPanel.appendChild(box); }
}

/** Return one viewer-owned UI string from the presentation dictionary. */
function uiString(key, fallback = '') {
    const strings = presentationConfig && typeof presentationConfig.strings === 'object'
        ? presentationConfig.strings : {};
    const value = String(strings[key] || '').trim();
    return value || String(fallback || '');
}
/**
 * Set game mode and synchronize dependent presentation controls.
 */
function setGameMode(enabled) {
    gameMode = !!enabled;
    document.body.classList.toggle('game-mode', gameMode);
    requestAnimationFrame(() => {
        if (babylonEngine)
            babylonEngine.resize(); if (stageMode === 'graph' && graphSvg) {
                const vb = graphSvg.getAttribute('viewBox');
                if (vb)
                    graphSvg.setAttribute('viewBox', vb);
            }
    });
}
/**
 * Toggle game mode and refresh the affected view.
 */
function toggleGameMode() {
    setGameMode(!gameMode);
}
/**
 * Escape a value for safe insertion into generated HTML.
 */
function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
/**
 * Capitalize the first character of a display value.
 */
function capitalizeFirst(value) {
    const text = String(value ?? '');
    if (!text)
        return text;
    return text.charAt(0).toUpperCase() + text.slice(1);
}
/**
 * Handle panel rows html for this part of the Interactive Fiction viewer.
 */
function panelRowsHtml(group) {
    const rows = (group && group.rows) || [];
    if (!rows.length)
        return '<div class="panel-row-secondary">— none —</div>';
    return `<ul class="panel-list">${rows.map(r => `<li${group.monospace ? ' class="panel-command"' : ''}><div class="panel-row-primary" style="color:${escapeHtml(group.color || 'var(--ink)')}">${escapeHtml(r.primary || '')}</div>${r.secondary ? `<div class="panel-row-secondary">${escapeHtml(r.secondary)}</div>` : ''}${r.state ? `<div class="panel-row-state">${escapeHtml(r.state)}</div>` : ''}</li>`).join('')}</ul>`;
}

/** Render human-readable executable solution chains. */
function solutionRowsHtml(group) {
    const rows = (group && group.rows) || [];
    if (!rows.length) return `<div class="panel-row-secondary">${escapeHtml(uiString('solution_empty', ''))}</div>`;
    const atLabel = uiString('solution_at_label', '');
    const whenLabel = uiString('solution_when_label', '');
    const requiresLabel = uiString('solution_requires_label', '');
    const doLabel = uiString('solution_do_label', '');
    return `<div class="solution-chain-list">${rows.map(row => `<article class="solution-chain"><div class="panel-row-primary">${escapeHtml(row.primary || '')}</div>${(row.steps || []).length ? `<ol class="solution-steps">${row.steps.map(step => {
        const marker = step.status === 'complete' ? '✓' : (step.status === 'current' ? '▶' : '○');
        const at = step.at ? `<div class="panel-row-secondary">${escapeHtml(atLabel)}: ${escapeHtml(step.at)}</div>` : '';
        const when = step.when ? `<div class="panel-row-secondary">${escapeHtml(whenLabel)}: ${escapeHtml(step.when)}</div>` : '';
        const requires = (step.requires || []).length ? `<div class="panel-row-secondary">${escapeHtml(requiresLabel)}: ${escapeHtml(step.requires.join(', '))}</div>` : '';
        return `<li><b>${marker} ${escapeHtml(step.id || '')}</b>${at}${when}${requires}<div class="panel-row-secondary">${escapeHtml(doLabel)}: <span class="panel-command">${escapeHtml(step.do || '')}</span></div></li>`;
    }).join('')}</ol>` : ''}</article>`).join('')}</div>`;
}

/**
 * Handle current subtype group for this part of the Interactive Fiction viewer.
 */
function currentSubtypeGroup(panel) {
    const groups = panelData[panel] || [];
    if (!groups.length)
        return null;
    let subtypeIndex = Number(activeSubtype[panel] || 0);
    if (subtypeIndex < 0 || subtypeIndex >= groups.length)
        subtypeIndex = 0;
    activeSubtype[panel] = subtypeIndex;
    return groups[subtypeIndex];
}
/**
 * Render subtabs from current presentation state.
 */
function renderSubtabs() {
    const subtypes = (activePanel === 'vocabulary' || activePanel === 'learnings') ? [] : (panelData[activePanel] || []);
    propertySubtabs.innerHTML = '';
    propertySubtabs.style.display = subtypes.length ? 'flex' : 'none';
    subtypes.forEach((subtype, subtypeIndex) => { const button = document.createElement('button'); button.className = 'subtype-tab' + (subtypeIndex === Number(activeSubtype[activePanel] || 0) ? ' active' : ''); button.textContent = subtype.label; button.dataset.index = String(subtypeIndex); button.addEventListener('click', () => switchSubtype(subtypeIndex)); propertySubtabs.appendChild(button); });
    layoutFrames();
}
/**
 * Handle switch subtype for this part of the Interactive Fiction viewer.
 */
function switchSubtype(subtypeIndex) {
    const subtypes = panelData[activePanel] || [];
    if (!subtypes.length || subtypeIndex < 0 || subtypeIndex >= subtypes.length)
        return;
    activeSubtype[activePanel] = subtypeIndex;
    renderSubtabs();
    renderPropertyPanel();
}
/**
 * Handle switch panel for this part of the Interactive Fiction viewer.
 */
function switchPanel(panelKey) {
    if (!panelKeys.includes(panelKey))
        return;
    activePanel = panelKey;
    document.querySelectorAll('#properties-tabs .property-tab').forEach(button => button.classList.toggle('active', button.dataset.panel === panelKey));
    renderSubtabs();
    renderPropertyPanel();
}

document.querySelectorAll('#properties-tabs .property-tab').forEach(b => b.addEventListener('click', () => switchPanel(b.dataset.panel)));
/**
 * Handle layout frames for this part of the Interactive Fiction viewer.
 */
function layoutFrames() {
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
    const propertiesTabs = document.getElementById('properties-tabs');
    const subtypesVisible = propertySubtabs
        && propertySubtabs.style.display !== 'none'
        && propertySubtabs.offsetHeight > 0;
    const finalChromeRow = subtypesVisible ? propertySubtabs : propertiesTabs;
    if (!finalChromeRow)
        return;
    propertyFrame.style.top = `${finalChromeRow.offsetTop + finalChromeRow.offsetHeight}px`;
}
const objectTypeLabels = { character: 'Character', plant: 'Plant', liquid: 'Liquid', currency: 'Currency', container: 'Container', vehicle: 'Vehicle', portal: 'Portal', device: 'Device', food: 'Food', light: 'Light', readable: 'Readable', tool: 'Tool', weapon: 'Weapon', wearable: 'Wearable', treasure: 'Treasure', fixture: 'Fixture', supporter: 'Supporter', object: 'Object' };
const objectTypeColors = { character: '#e11d48', plant: '#65a30d', liquid: '#0891b2', currency: '#d97706', container: '#9333ea', vehicle: '#0f766e', portal: '#16a34a', device: '#2563eb', food: '#ea580c', light: '#f59e0b', tool: '#475569', weapon: '#b91c1c', wearable: '#c026d3', treasure: '#ca8a04', fixture: '#64748b', supporter: '#4f46e5', object: '#334155' };
const objectTypeOrder = ['character', 'plant', 'liquid', 'currency', 'container', 'vehicle', 'portal', 'device', 'food', 'light', 'readable', 'tool', 'weapon', 'wearable', 'treasure', 'fixture', 'supporter', 'object'];
const mapStateLegend = [['edge', 'Blocked puzzle boundary', '#be185d'], ['frontier', 'Puzzle / discovery frontier', '#2563eb'], ['visited', 'Visited', '#7e22ce'], ['unvisited', 'Unvisited', '#94a3b8'], ['completed', 'Completed', '#16a34a'], ['portal', 'Portal border', '#16a34a'], ['maze', 'Maze border', '#d97706'], ['orphaned', 'Orphaned border', '#64748b']];
/**
 * Handle legend html for this part of the Interactive Fiction viewer.
 */
function legendHtml(title, rows) {
    return `<div class="column-legend"><div class="column-legend-title">${escapeHtml(title)}</div><div class="column-legend-rows">${rows.map(([label, color]) => `<div class="column-legend-row"><span class="column-legend-swatch" style="background:${escapeHtml(color)}"></span><span style="color:${escapeHtml(color)}">${escapeHtml(label)}</span></div>`).join('')}</div></div>`;
}
/**
 * Set pinned legend and synchronize dependent presentation controls.
 */
function setPinnedLegend(host, frame, title, rows) {
    if (!host || !frame)
        return;
    /**
     * Local helper for sync within the enclosing viewer operation.
     */
    const sync = () => { frame.style.bottom = `${host.offsetHeight || 0}px`; };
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
let activeInventoryCharacter = 'Player';
const selectedInventoryObjectByAgent = new Map();
/**
 * Handle layout inventory frame for this part of the Interactive Fiction viewer.
 */
function layoutInventoryFrame() {
    const title = document.querySelector('#left-column>.column-title');
    inventoryFrame.style.top = `${title ? title.offsetHeight : 0}px`;
}
/**
 * Handle object role label for this part of the Interactive Fiction viewer.
 */
function objectRoleLabel(role) {
    const key = String(role || 'object');
    return objectTypeLabels[key] || key.replaceAll('_', ' ');
}
/**
 * Handle card title case for this part of the Interactive Fiction viewer.
 */
function cardTitleCase(value) {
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
/**
 * Fit card text to the available presentation bounds.
 */
function fitCardText(root) {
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
/**
 * Handle object art html for this part of the Interactive Fiction viewer.
 */
function objectArtHtml(item) {
    const name = String((item && item.name) || 'Object').trim() || 'Object', thumb = String((item && item.thumbnail) || '').trim();
    return thumb ? `<img src="${escapeHtml(thumb)}" alt="${escapeHtml(cardTitleCase(name))}">` : `<div class="room-card-image-empty">?</div>`;
}
/**
 * Render inventory from current presentation state.
 */
function renderInventory(liveState) {
    const published = new Map(((liveState && liveState.character_inventories) || []).map(row => [String(row && row.name || ''), row || {}]));
    const team = ['Player', 'Agatha', 'Perot', 'Holmes', 'Watson'].map(name => published.get(name) || { name, room_id: '', room_card: { name: 'Unknown', contents: 0, exits: 0, puzzles: 0 }, inventory: [], inventory_items: [], inventory_revision: 0, inventory_delta: {}, thumbnail: '', driver: { state: 'Waiting', mission: 'Awaiting assignment', focus: 'Awaiting useful mission' } });
    if (!team.some(row => String(row.name) === activeInventoryCharacter))
        activeInventoryCharacter = 'Player';
    const selected = team.find(row => String(row.name) === activeInventoryCharacter) || team[0];
    const items = Array.isArray(selected.inventory_items) ? selected.inventory_items : [], fallbackNames = Array.isArray(selected.inventory) ? selected.inventory : [], delta = selected.inventory_delta || {}, revision = Number(selected.inventory_revision || 0);
    document.querySelectorAll('#inventory-tabs .inventory-tab').forEach(btn => {
        const name = String(btn.dataset.inventoryCharacter || ''), row = team.find(r => String(r.name) === name) || {}, count = (Array.isArray(row.inventory) ? row.inventory : []).length; btn.classList.toggle('active', name === activeInventoryCharacter); const countNode = btn.querySelector('span'); if (countNode)
            countNode.textContent = String(count);
    });
    if (inventoryKeyhint)
        inventoryKeyhint.textContent = `${activeInventoryCharacter} · ${fallbackNames.length} carried · rev ${revision}`;
    const sourceItems = (items.length ? items : fallbackNames.map(name => ({ name, role: 'object', state: 'current' }))).map(raw => {
        if (raw && typeof raw === 'object')
            return { ...raw, name: String(raw.name || '').trim() }; return { name: String(raw || '').trim(), role: 'object', state: 'current' };
    }).filter(row => row.name);
    const names = sourceItems.map(row => row.name), wanted = String(selectedInventoryObjectByAgent.get(activeInventoryCharacter) || '');
    let currentObject = sourceItems.find(row => row.name === wanted) || null;
    if (!currentObject && sourceItems.length) {
        currentObject = sourceItems[0];
        selectedInventoryObjectByAgent.set(activeInventoryCharacter, currentObject.name);
    }
    if (!sourceItems.length)
        selectedInventoryObjectByAgent.delete(activeInventoryCharacter);
    const driver = (selected && selected.driver && typeof selected.driver === 'object') ? selected.driver : {}, driverState = String(driver.state || 'Waiting'), driverMission = String(driver.mission || 'Awaiting assignment'), driverFocus = String(driver.focus || 'Awaiting useful mission'), portraitName = String(activeInventoryCharacter || 'agatha').toLowerCase(), thumb = String(selected.thumbnail || `../Thumbnails/Agents/${portraitName}.png?t=${pageMajorRevision}`).trim(), roomCard = (selected && selected.room_card && typeof selected.room_card === 'object') ? selected.room_card : {}, roomName = cardTitleCase(String(roomCard.name || driver.location || 'Unknown')), roomContents = Number(roomCard.contents || 0), roomExits = Number(roomCard.exits || 0), roomPuzzles = Number(roomCard.puzzles || 0), roomThumb = String(roomCard.thumbnail || '').trim();
    const agentCard = `<article class="portrait-cr80-card agent-portrait-card"><div class="portrait-card-image"><img src="${escapeHtml(thumb)}" alt="${escapeHtml(cardTitleCase(activeInventoryCharacter))}"></div><div class="portrait-card-copy"><div class="portrait-card-name">${escapeHtml(cardTitleCase(activeInventoryCharacter))}</div><div class="portrait-card-detail"><b>State</b><span>${escapeHtml(cardTitleCase(driverState))}</span></div><div class="portrait-card-detail"><b>Mission</b><span>${escapeHtml(cardTitleCase(driverMission))}</span></div><div class="portrait-card-detail"><b>Focus</b><span>${escapeHtml(cardTitleCase(driverFocus))}</span></div></div></article>`;
    const roomCardHtml = `<article class="portrait-cr80-card room-portrait-card"><div class="portrait-card-image">${roomThumb ? `<img src="${escapeHtml(roomThumb)}" alt="${escapeHtml(roomName)}">` : '<div class="room-card-image-empty">?</div>'}</div><div class="portrait-card-copy"><div class="portrait-card-name">${escapeHtml(roomName)}</div><div class="portrait-card-detail"><b>Contents</b><span>${roomContents}</span></div><div class="portrait-card-detail"><b>Exits</b><span>${roomExits}</span></div><div class="portrait-card-detail"><b>Puzzles</b><span>${roomPuzzles}</span></div></div></article>`;
    const inventoryRows = sourceItems.length ? sourceItems.map((row, i) => `<button type="button" class="inventory-select-item${currentObject && row.name === currentObject.name ? ' active' : ''}" data-object-name="${escapeHtml(row.name)}"><span class="inventory-select-index">${i + 1}</span><span class="inventory-select-name">${escapeHtml(cardTitleCase(row.name))}</span><span class="inventory-select-role">${escapeHtml(cardTitleCase(objectRoleLabel(row.role)))}</span></button>`).join('') : '<div class="inventory-empty">— nothing carried —</div>';
    let objectCard = '<article class="portrait-cr80-card current-object-portrait-card empty"><div class="portrait-card-image"><div class="room-card-image-empty">—</div></div><div class="portrait-card-copy"><div class="portrait-card-name">No Object</div><div class="portrait-card-detail"><b>Status</b><span>Inventory Empty</span></div></div></article>';
    if (currentObject) {
        const role = String(currentObject.role || 'object'), state = String(currentObject.state || 'current'), change = ((delta.added || []).includes(currentObject.name) ? 'New' : (delta.removed || []).includes(currentObject.name) ? 'Removed' : 'Carried');
        objectCard = `<article class="portrait-cr80-card current-object-portrait-card"><div class="portrait-card-image">${objectArtHtml(currentObject)}</div><div class="portrait-card-copy"><div class="portrait-card-name">${escapeHtml(cardTitleCase(currentObject.name))}</div><div class="portrait-card-detail"><b>Type</b><span>${escapeHtml(cardTitleCase(objectRoleLabel(role)))}</span></div><div class="portrait-card-detail"><b>Status</b><span>${escapeHtml(cardTitleCase(state))}</span></div><div class="portrait-card-detail"><b>Change</b><span>${escapeHtml(cardTitleCase(change))}</span></div></div></article>`;
    }
    inventoryPanel.innerHTML = `<div class="agent-panel-shell"><div class="agent-card-pair">${agentCard}${roomCardHtml}</div><section class="agent-inventory-middle"><div class="agent-inventory-bar"><strong>Inventory</strong><span>${sourceItems.length} carried</span></div><div class="agent-inventory-scroll">${inventoryRows}</div></section><section class="current-object-zone"><div class="current-object-title">Current Object</div>${objectCard}</section></div>`;
    inventoryPanel.querySelectorAll('.inventory-select-item').forEach(btn => btn.addEventListener('click', () => {
        const name = String(btn.dataset.objectName || ''); if (name) {
            selectedInventoryObjectByAgent.set(activeInventoryCharacter, name);
            renderInventory(lastLiveState || {});
        }
    }));
    requestAnimationFrame(() => fitCardText(inventoryPanel));
    setPinnedLegend(inventoryLegend, inventoryFrame, '', []);
    layoutInventoryFrame();
}
document.querySelectorAll('#inventory-tabs .inventory-tab').forEach(btn => btn.addEventListener('click', () => { activeInventoryCharacter = String(btn.dataset.inventoryCharacter || 'Player'); renderInventory(lastLiveState || {}) ;}));
/**
 * Render status from current presentation state.
 */
function renderStatus(liveState) {
    liveState = liveState || {};
    if (activeWorldOwner === 'Player' && liveState.player_session) {
        const player = liveState.player_session;
        liveState = {...liveState, current_location:player.current_location||'Unknown', current_room_role:'player',
            current_room_flags:[], room_contents:player.room_contents||[], known_exits:player.known_exits||[],
            known_puzzles:player.known_puzzles||[], last_command:player.last_command||'', last_response:player.last_response||'',
            status:{...(liveState.status||{}), command_activity:'player', current_command:player.last_command||'',
                commands_issued:player.commands_issued||0, commands_completed:player.commands_issued||0,
                traversed_rooms:player.rooms_found||'0 / 0'}};
    }
    const status = liveState.status || {}, locationName = liveState.current_location || 'Unknown', role = String(liveState.current_room_role || 'ordinary'), flags = liveState.current_room_flags || [], phase = String(status.command_activity || 'idle').toLowerCase(), activePhase = ['planning', 'trying', 'waiting'].includes(phase), activityText = status.current_command ? `${phase.toUpperCase()}: ${status.current_command}` : phase.toUpperCase(), metrics = [['Current Location', locationName], ['Map State', role], ['Room Flags', flags.join(', ') || '—'], [uiString('solutions_loaded_label'), status.story_solution_count || 0], ['Commands issued', status.commands_issued || 0], ['Commands completed', status.commands_completed || 0], ['Commands / min', status.commands_per_minute || 0], ['Planning cycles', status.planning_cycles || 0], ['Command activity', activityText], ['Unique state/actions', status.attempted_actions || 0], ['Traversal states', status.state_count || 0], ['Transitions', status.transition_count || 0], ['Traversed rooms', status.traversed_rooms || '0 / 0'], ['Frontier', status.frontier || 0], ['Fallback', status.fallback || 0], ['Attempts since new room', status.attempts_since_room || 0], ['Max depth', status.max_depth || 0]];
    let body = '<div class="panel-heading">Status</div><div class="panel-kv">' + metrics.map(([k, v]) => `<div class="panel-key">${escapeHtml(k)}</div><div class="panel-value${k === 'Command activity' && activePhase ? ' command-activity-live' : ''}">${escapeHtml(v)}</div>`).join('') + '</div>';
    for (const [title, vals] of [['Current Room Contents', liveState.room_contents || []], ['Current Room Known Exits', liveState.known_exits || []], ['Current Room Known Puzzles', liveState.known_puzzles || []]])
        body += `<div class="panel-section-heading">${title}</div><ul class="panel-bullet-list">${(vals.length ? vals : ['— none known —']).map(v => `<li>${escapeHtml(v)}</li>`).join('')}</ul>`;
    body += `<div class="panel-section-heading">Last Command</div><div class="panel-command">${escapeHtml(liveState.last_command || '—')}</div><div class="panel-section-heading">Last Response</div><div>${escapeHtml(liveState.last_response || '—')}</div>`;
    propertyPanel.innerHTML = `<div class="panel-main">${body}</div>`;
    setPinnedLegend(propertyLegend, propertyFrame, 'Map State / Flags', mapStateLegend.map(([_key, label, color]) => [label, color]));
}
/**
 * Handle hitl base for this part of the Interactive Fiction viewer.
 */
function hitlBase() {
    return runtimeAssetBase();
}
/**
 * Handle session event html for this part of the Interactive Fiction viewer.
 */
function sessionEventHtml(row) {
    const kind = String(row.kind || '').toLowerCase();
    const sessionLineHtml = value => escapeHtml(String(value || '').replace(/\r\n?/g, '\n').replace(/\\n/g, '\n')).replace(/\n/g, '<br>');
    if (kind === 'command') {
        const command = sessionLineHtml(row.command || row.text);
        return command ? `<div class="session-event session-kind-command"><div class="session-event-command">&gt; ${command}</div></div>` : '';
    }
    const response = sessionLineHtml(row.text || row.response);
    return response ? `<div class="session-event session-game session-kind-response"><div class="session-event-text">${response}</div></div>` : '';
}
/**
 * Render session from current presentation state.
 */
function renderSession() {
    if (activeSessionAgent === 'Player' && lastLiveState && lastLiveState.player_session) {
        const player = lastLiveState.player_session;
        const playerEvents = Array.isArray(player.events) ? player.events : [];
        const story = String(player.story_title || 'Interactive Fiction');
        const welcomeTemplate = uiString('player_welcome', '');
        const welcomeText = welcomeTemplate ? welcomeTemplate.replace('{story}', story) : '';
        const welcomeEvent = welcomeText ? [{agent:'Player', speaker:'System', kind:'welcome', text:welcomeText, timestamp:''}] : [];
        sessionEvents = [...sessionEvents.filter(row => String(row.agent || '') !== 'Player'), ...welcomeEvent, ...playerEvents];
    }

    if (!sessionHistory || !sessionQuestions || stageMode !== 'session')
        return;
    const wasNearBottom = sessionHistory.scrollHeight - sessionHistory.scrollTop - sessionHistory.clientHeight < 80;
    const allAgentRows = sessionEvents.filter(row => String(row.agent || 'Agatha') === activeSessionAgent);
    let currentStart = -1;
    for (let i = allAgentRows.length - 1; i >= 0; --i) {
        if (String(allAgentRows[i].kind || '').toLowerCase() === 'session_start') { currentStart = i; break; }
    }
    const currentAgentRows = currentStart >= 0 ? allAgentRows.slice(currentStart + 1) : allAgentRows;
    const agentRows = currentAgentRows.filter(row => {
        const kind = String(row.kind || '').toLowerCase();
        return kind === 'command' || kind === 'response' || kind === 'game';
    });
    const agentQuestions = sessionPendingQuestions.filter(q => String(q.agent || q.speaker || 'Agatha') === activeSessionAgent);
    sessionAgentTabs.forEach(btn => { const name = String(btn.dataset.sessionAgent || 'Player'), pending = sessionPendingQuestions.some(q => String(q.agent || q.speaker || 'Agatha') === name); btn.classList.toggle('active', name === activeSessionAgent); btn.textContent = `${name}${pending ? ' (?)' : ''}`; });
    if (sessionTitle)
        sessionTitle.textContent = `${activeSessionAgent} Session`;
    if (sessionInput)
        sessionInput.placeholder = activeSessionAgent === 'Player' ? 'Enter a game command…' : `Talk to ${activeSessionAgent}…${activeSessionAgent === 'Agatha' ? '  /vocab add GROUP word or phrase' : ''}`;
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
        sessionConnection.textContent = hitlBase() ? `${pending} question${pending === 1 ? '' : 's'} pending · sessions saved` : 'Traversal control unavailable';
    }
}
/**
 * Load human session from its runtime or persisted presentation source.
 */
async function loadHumanSession() {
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
/** Refresh Player's named manual save slots. Player also autosaves after every command. */
async function loadPlayerSaves() {
    if (!playerSaveSelect) return;
    try {
        const response = await runtimeFetch('/player/saves');
        const body = await response.json();
        if (!response.ok || body.ok === false) throw new Error(body.error || `HTTP ${response.status}`);
        const previous = playerSaveSelect.value;
        const saves = Array.isArray(body.saves) ? body.saves : [];
        playerSaveSelect.innerHTML = saves.length
            ? saves.map(row => `<option value="${escapeHtml(row.id || '')}">${escapeHtml(row.label || row.id || '')} · ${escapeHtml(row.location || 'Unknown')}</option>`).join('')
            : '<option value="">— no manual saves —</option>';
        if (saves.some(row => String(row.id || '') === previous)) playerSaveSelect.value = previous;
        playerSaveRestore.disabled = !saves.length;
        playerSaveDelete.disabled = !saves.length;
    } catch (error) {
        playerSaveSelect.innerHTML = '<option value="">— saves unavailable —</option>';
        if (playerSaveRestore) playerSaveRestore.disabled = true;
        if (playerSaveDelete) playerSaveDelete.disabled = true;
    }
}

/** Create, restore, or delete a Player manual save slot. */
async function playerSaveAction(action) {
    try {
        let body = {};
        if (action !== 'save') {
            const id = String(playerSaveSelect && playerSaveSelect.value || '');
            if (!id) return;
            body.id = id;
        }
        const response = await runtimeFetch(`/player/${action}`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
        const result = await response.json();
        if (!response.ok || result.ok === false) throw new Error(result.error || `HTTP ${response.status}`);
        if (result.player_session && lastLiveState) lastLiveState.player_session = result.player_session;
        await loadPlayerSaves();
        renderSession();
        renderInventory(lastLiveState || {});
        renderPropertyPanel();
        setLiveIndicator(action === 'save' ? 'Player save created' : action === 'restore' ? 'Player save restored' : 'Player save deleted');
    } catch (error) {
        setLiveIndicator(`Player save ${action} failed: ${error.message || error}`);
    }
}

/** Update the Perot/Holmes/Watson on/off controls from runtime state. */
function updateSpecialistSessionControls(liveState) {
    const paused = new Set((liveState && liveState.paused_specialists) || []);
    specialistSessionToggles.forEach(button => {
        const name = String(button.dataset.specialist || '');
        const enabled = !paused.has(name);
        button.dataset.enabled = enabled ? 'true' : 'false';
        button.classList.toggle('active', enabled);
        button.textContent = `${name} · ${enabled ? 'On' : 'Paused'}`;
        button.title = enabled ? `Pause ${name}'s private session` : `Resume ${name}'s private session`;
    });
}

/** Pause or resume one specialist without stopping Player, Agatha, or the other specialists. */
async function toggleSpecialistSession(name) {
    const button = specialistSessionToggles.find(row => String(row.dataset.specialist || '') === String(name || ''));
    if (!button) return;
    const enabled = button.dataset.enabled !== 'false';
    button.disabled = true;
    try {
        const path = enabled ? '/specialist/pause' : '/specialist/resume';
        const response = await runtimeFetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({agent:name})});
        const body = await response.json();
        if (!response.ok || body.ok === false) throw new Error(body.error || `HTTP ${response.status}`);
        if (lastLiveState) lastLiveState.paused_specialists = body.paused_specialists || [];
        updateSpecialistSessionControls(lastLiveState || {});
    } catch (error) {
        setLiveIndicator(`Specialist control failed: ${error.message || error}`);
    } finally {
        button.disabled = false;
    }
}

/**
 * Handle send human message for this part of the Interactive Fiction viewer.
 */
async function sendHumanMessage(text) {
    if (activeSessionAgent === 'Player') {
        const command = String(text || '').trim();
        if (!command) return;
        if (sessionInput) sessionInput.value = '';
        try {
            await runtimeFetch('/player/command', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({command})});
            await refreshMajorSurface();
        } catch (error) { console.error('Player interpreter command failed', error); }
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
/**
 * Handle answer human question for this part of the Interactive Fiction viewer.
 */
async function answerHumanQuestion(questionId, answer) {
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
/**
 * Render vocabulary from current presentation state.
 */
function renderVocabulary() {
    if (activePanel !== 'vocabulary')
        return;
    setPinnedLegend(propertyLegend, propertyFrame, '', []);
    const filter = String(vocabularyFilter || '').trim().toLowerCase(), groups = vocabularyGroups.filter(g => !filter || String(g.name || '').toLowerCase().includes(filter) || (g.items || []).some(v => String(v).toLowerCase().includes(filter)));
    propertyPanel.innerHTML = `<div class="panel-main vocabulary-browser"><div class="panel-heading">Vocabulary <span class="vocabulary-count">${groups.length}/${vocabularyGroups.length} groups</span></div><input id="vocabulary-filter" class="vocabulary-filter" type="search" placeholder="Filter groups, words, phrases…" value="${escapeHtml(vocabularyFilter)}"><div class="vocabulary-groups">${groups.map(g => `<details class="vocabulary-group" ${filter ? 'open' : ''}><summary><span>${escapeHtml(g.name || '')}</span><small>${Number(g.count || 0)} · ${escapeHtml(g.kind || '')}${g.editable ? ' · editable' : ''}</small></summary><div class="vocabulary-items">${(g.items || []).map(v => `<span class="vocabulary-item">${escapeHtml(v)}</span>`).join('')}</div>${g.editable ? `<form class="vocabulary-add" data-group="${escapeHtml(g.name || '')}"><input type="text" placeholder="Add word or phrase"><button type="submit">Add</button></form>` : '<div class="vocabulary-readonly">Derived/read-only; edit its source group.</div>'}</details>`).join('')}</div></div>`;
    const filterInput = propertyPanel.querySelector('#vocabulary-filter');
    filterInput && filterInput.addEventListener('input', e => {
        vocabularyFilter = String(e.target.value || ''); renderVocabulary(); requestAnimationFrame(() => {
            const next = propertyPanel.querySelector('#vocabulary-filter'); if (next) {
                next.focus();
                next.setSelectionRange(next.value.length, next.value.length);
            }
        });
    });
    propertyPanel.querySelectorAll('form.vocabulary-add').forEach(form => form.addEventListener('submit', async (e) => {
        e.preventDefault(); const input = form.querySelector('input'), term = String(input && input.value || '').trim(); if (!term)
            return; await addVocabularyTerm(String(form.dataset.group || ''), term);
    }));
}
/**
 * Load vocabulary from its runtime or persisted presentation source.
 */
async function loadVocabulary(force = false) {
    const base = hitlBase();
    if (!base || vocabularyLoading || (!force && vocabularyGroups.length))
        return;
    vocabularyLoading = true;
    try {
        const r = await fetch(`${base}/vocabulary`, { cache: 'no-store' }), body = await r.json();
        if (!r.ok || body.ok === false)
            throw new Error(body.error || `HTTP ${r.status}`);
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
/**
 * Handle add vocabulary term for this part of the Interactive Fiction viewer.
 */
async function addVocabularyTerm(group, term) {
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
        setLiveIndicator(`${body.result && body.result.added ? 'Added' : 'Already knew'} ${term} → ${group}`);
    }
    catch (err) {
        setLiveIndicator(`Vocabulary add failed: ${err.message || err}`);
    }
}
/**
 * Handle learning kind label for this part of the Interactive Fiction viewer.
 */
function learningKindLabel(row) {
    const category = String(row.category || '').trim();
    if (category)
        return category;
    const kind = String(row.kind || 'learning').replace(/^specialist_/, '').replaceAll('_', ' ');
    return kind.split(' ').map(word => word ? word[0].toUpperCase() + word.slice(1) : word).join(' ');
}
/**
 * Render learnings from current presentation state.
 */
function renderLearnings() {
    if (activePanel !== 'learnings')
        return;
    setPinnedLegend(propertyLegend, propertyFrame, '', []);
    const sources = ['All', ...learningSources], rows = learningRows.filter(r => learningSource === 'All' || String(r.source || 'Unknown') === learningSource);
    propertyPanel.innerHTML = `<div class="panel-main learnings-browser"><div class="panel-heading">Learnings <span class="vocabulary-count">${rows.length}/${learningRows.length}</span></div><nav class="learning-source-tabs">${sources.map(src => `<button type="button" class="learning-source-tab ${src === learningSource ? 'active' : ''}" data-source="${escapeHtml(src)}">${escapeHtml(src)}</button>`).join('')}</nav><div class="learning-list">${rows.length ? rows.map(r => `<article class="learning-row ${r.deleted ? 'learning-retracted' : ''}"><button type="button" class="learning-delete" data-learning-id="${escapeHtml(r.id || '')}" title="Retract this learning but keep its history">×</button><div class="learning-meta"><b>${escapeHtml(r.source || 'Unknown')}</b>${String(r.source || '') === 'Agatha' ? ' learned' : ' taught Agatha'} · ${escapeHtml(learningKindLabel(r))} · ${escapeHtml(r.status || 'active')}${Number(r.count || 0) > 1 ? ` · confirmed ${Number(r.count)} times` : ''}</div><div class="learning-statement">${escapeHtml(r.statement || '')}</div>${r.why ? `<div class="learning-why"><b>Why it matters:</b> ${escapeHtml(r.why)}</div>` : ''}${r.deleted ? `<div class="learning-retracted-label">RETRACTED${r.retracted_by ? ` by ${escapeHtml(r.retracted_by)}` : ''}</div>` : ''}</article>`).join('') : '<div class="session-empty">No learnings recorded yet.</div>'}</div></div>`;
    propertyPanel.querySelectorAll('.learning-source-tab').forEach(btn => btn.addEventListener('click', () => { learningSource = String(btn.dataset.source || 'All'); renderLearnings(); }));
    propertyPanel.querySelectorAll('.learning-delete').forEach(btn => btn.addEventListener('click', () => retractLearning(String(btn.dataset.learningId || ''))));
}
/**
 * Load learnings from its runtime or persisted presentation source.
 */
async function loadLearnings(force = false) {
    const base = hitlBase();
    if (!base || learningsLoading || (!force && learningRows.length))
        return;
    learningsLoading = true;
    try {
        const r = await fetch(`${base}/learnings`, { cache: 'no-store' }), body = await r.json();
        if (!r.ok || body.ok === false)
            throw new Error(body.error || `HTTP ${r.status}`);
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
/**
 * Handle retract learning for this part of the Interactive Fiction viewer.
 */
async function retractLearning(learningId) {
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
/**
 * Render property panel from current presentation state.
 */
function renderPropertyPanel() {
    if (activePanel === 'status') {
        renderStatus(lastLiveState || {});
        return;
    }
    if (activePanel === 'rooms') {
        renderRoomBrowser();
        return;
    }
    if (activePanel === 'vocabulary') {
        loadVocabulary();
        renderVocabulary();
        return;
    }
    if (activePanel === 'learnings') {
        loadLearnings();
        renderLearnings();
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
            liveRows.push({ primary: String(c.text || ''), secondary: detail.join(' · '), state: String(c.source_kind || 'clue') });
        }
        const merged = [...liveRows, ...baseRows.filter(r => !liveRows.some(x => x.primary === r.primary && x.secondary === r.secondary))];
        group = { ...(group || { label: 'Live', color: '#0ea5e9' }), rows: merged };
    }
    const rowsHtml = activePanel === 'solutions' ? solutionRowsHtml(group) : panelRowsHtml(group);
    propertyPanel.innerHTML = `<div class="panel-heading">${escapeHtml(document.querySelector('.property-tab.active')?.textContent || activePanel)}${group ? ` · ${escapeHtml(group.label || '')}` : ''}</div>${rowsHtml}`;
}
/**
 * Load panel data from its runtime or persisted presentation source.
 */
async function loadPanelData(done) {
    try {
        const r = await fetch(`${runtimeAssetUrl('current_state_panels.json')}?t=${Date.now()}`, { cache: 'no-store' });
        if (!r.ok)
            throw new Error(`HTTP ${r.status}`);
        panelData = await r.json();
    }
    catch (_err) {
        panelData = {};
    }
    renderSubtabs();
    renderPropertyPanel();
    if (done)
        done();
}
/**
 * Set live indicator and synchronize dependent presentation controls.
 */
function setLiveIndicator(t) {
    liveIndicator.textContent = t;
}
/**
 * Handle find room group for this part of the Interactive Fiction viewer.
 */
function findRoomGroup(id) {
    for (const g of graphSvg.querySelectorAll('g.node')) {
        const t = g.querySelector(':scope > title');
        if (t && String(t.textContent || '').trim() === String(id || ''))
            return g;
    }
    return null;
}
/**
 * Convert an SVG room node's geometric center into coordinates inside the HTML
 * specialist overlay.
 *
 * The graph is routinely panned, zoomed, resized, and letterboxed by the SVG
 * viewBox.  CSS rectangles alone are not a reliable coordinate bridge for an
 * HTML overlay because they describe the rendered bounding box rather than the
 * SVG user-space transform.  getScreenCTM() is the browser's authoritative
 * mapping from SVG user coordinates to screen/client coordinates, so use that
 * matrix and only then translate into the overlay's local coordinate system.
 */
function svgRoomCenterInSpecialistOverlay(roomGroup) {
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

/**
 * Update Agatha and specialist HTML markers from the latest solver state.
 *
 * Markers are HTML so their labels stay crisp, but their anchors belong to the
 * SVG graph.  Always project the room center through the live SVG transform;
 * this keeps labels attached to their rooms through zoom, pan, resize, and
 * preserveAspectRatio letterboxing.
 */
function specialistMapPosition(agent) {
    const exactRoomId = String(agent.map_room_id || agent.room_id || '');
    if (exactRoomId && !exactRoomId.startsWith('private-state:') && !exactRoomId.startsWith('maze-belief:')) {
        const group = findRoomGroup(exactRoomId);
        const center = group ? svgRoomCenterInSpecialistOverlay(group) : null;
        if (center) return { ...center, uncertain: false };
    }

    const candidateIds = Array.isArray(agent.map_room_candidates) ? agent.map_room_candidates : [];
    const points = [];
    for (const candidateId of candidateIds) {
        const group = findRoomGroup(String(candidateId || ''));
        const center = group ? svgRoomCenterInSpecialistOverlay(group) : null;
        if (center) points.push(center);
    }
    if (!points.length) return null;
    return {
        x: points.reduce((sum, point) => sum + point.x, 0) / points.length,
        y: points.reduce((sum, point) => sum + point.y, 0) / points.length,
        uncertain: true,
    };
}

function updateSpecialists(liveState) {
    if (!specialistOverlay)
        return;

    specialistOverlay.innerHTML = '';

    const playerSession = liveState.player_session || {};
    const runMode = String(liveState.run_mode || (liveState.solve_mode ? 'solve' : 'idle')).toLowerCase();
    const specialistRows = new Map((liveState.specialists || []).map(row => [String(row.name || ''), row]));
    const dormantSpecialist = (name, color) => ({name, color, kind:'specialist', deployed:false, status:'dormant'});

    // Agatha owns the dedicated Graph marker.  Do not route her through the
    // specialist overlay: that overlay is rebuilt on every heartbeat and a
    // prior refactor accidentally hid #player-marker unconditionally, leaving
    // Play/Solve with no authoritative Graph position indicator even when the
    // server published an exact structural room id.  Project the canonical room
    // through the same SVG transform used by specialists, but keep Agatha's
    // long-lived marker element so it remains the one authoritative indicator.
    const agatha = {
        name: 'Agatha',
        color: '#1677ff',
        kind: 'authoritative',
        deployed: runMode === 'play' || runMode === 'solve',
        room_id: liveState.current_room,
        room_name: liveState.current_location,
    };
    const agathaPosition = specialistMapPosition(agatha);
    if (playerMarker && agathaPosition) {
        playerMarker.style.left = `${agathaPosition.x}px`;
        playerMarker.style.top = `${agathaPosition.y}px`;
        playerMarker.style.display = 'block';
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

    for (const agent of agentTeam) {
        // Every marker must come from that actor's own published room.  In
        // particular, an unplayed human Player has no room yet and must not
        // inherit Agatha's authoritative solver location.
        const roomId = String(agent.map_room_id || agent.room_id || '');
        const mapPosition = specialistMapPosition(agent);
        if (!roomId || !mapPosition)
            continue;
        roomOccupantCounts.set(roomId, (roomOccupantCounts.get(roomId) || 0) + 1);
    }

    for (const agent of agentTeam) {
        const roomId = String(agent.map_room_id || agent.room_id || '');
        if (!roomId)
            continue;
        const roomCenter = specialistMapPosition(agent);
        if (!roomCenter)
            continue;

        const ordinal = roomOrdinals.get(roomId) || 0;
        roomOrdinals.set(roomId, ordinal + 1);

        const occupantCount = roomOccupantCounts.get(roomId) || 1;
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
/**
 * Update room presentation from the latest published solver state.
 */
function updateRoomPresentation(liveState) {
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
/**
 * Update player from the latest published solver state.
 */
function updatePlayer(liveState) {
    updateRoomPresentation(liveState);
    updateSpecialists(liveState);
}
/**
 * Keep the complete actor roster present at all times.  Run mode changes what
 * an actor is doing, never whether that actor exists in the UI.  Disappearing
 * tabs/controls make the workspace jump and falsely imply that the actor was
 * deleted.  Specialists are simply dormant outside Solve.
 */
function updateRunRosterVisibility(runMode) {
    const mode = String(runMode || 'idle').toLowerCase();
    const specialistsActive = mode === 'solve';

    sessionAgentTabs.forEach(button => {
        const name = String(button.dataset.sessionAgent || '');
        const specialist = ['Perot', 'Holmes', 'Watson'].includes(name);
        button.hidden = false;
        button.classList.toggle('dormant', specialist && !specialistsActive);
        button.setAttribute('aria-disabled', specialist && !specialistsActive ? 'true' : 'false');
    });
    if (specialistSessionControls) {
        specialistSessionControls.hidden = false;
        specialistSessionControls.classList.toggle('dormant', !specialistsActive);
    }
    specialistSessionToggles.forEach(button => {
        button.hidden = false;
        button.disabled = !specialistsActive;
        button.classList.toggle('dormant', !specialistsActive);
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

    if (mode === 'play') {
        activeSessionAgent = 'Agatha';
        activeInventoryCharacter = 'Agatha';
        activeWorldOwner = 'Agatha';
    }
}

/** Synchronize deterministic Play / autonomous Solve controls. */
function updateRunModeControls(liveState) {
    const mode = String((liveState && liveState.run_mode) || 'idle').toLowerCase();
    const paused = !!(liveState && liveState.paused);
    const running = mode !== 'idle' && !paused;
    updateRunRosterVisibility(mode);
    if (runModePlayButton) { runModePlayButton.textContent = uiString(mode === 'play' && running ? 'run_mode_pause' : 'run_mode_play', mode === 'play' && running ? 'Pause' : 'Play'); runModePlayButton.title = uiString('run_mode_play_title', 'Play the verified solution from the beginning'); runModePlayButton.disabled = running && mode !== 'play'; runModePlayButton.classList.toggle('active', mode === 'play'); }
    if (runModeSolveButton) { runModeSolveButton.textContent = uiString(mode === 'solve' && running ? 'run_mode_pause' : 'run_mode_solve', mode === 'solve' && running ? 'Pause' : 'Solve'); runModeSolveButton.title = uiString('run_mode_solve_title', 'Let Agatha and the specialists solve autonomously'); runModeSolveButton.disabled = running && mode !== 'solve'; runModeSolveButton.classList.toggle('active', mode === 'solve'); }
}

function runtimeControlBases(all = false) {
    const ports = window.CINTERFORGE_IF_CONTROL_PORTS || null;
    if (all && ports) return Object.values(ports).map(p => `http://127.0.0.1:${Number(p)}`).filter(Boolean);
    const base = runtimeAssetBase(); return base ? [base] : [];
}
async function broadcastRuntimePost(path, body) {
    const bases = runtimeControlBases(true);
    const responses = await Promise.all(bases.map(base => fetch(`${base}${path}`, {method:'POST', mode:'cors', cache:'no-store', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body || {})})));
    const selected = responses[0];
    const payloads = await Promise.all(responses.map(r => r.json().catch(() => ({}))));
    const bad = responses.findIndex(r => !r.ok); if (bad >= 0) throw new Error(payloads[bad].error || `HTTP ${responses[bad].status}`);
    return payloads[0] || {};
}
async function setRunMode(mode) {
    mode = String(mode || '').toLowerCase(); const base = runtimeAssetBase(); if (!base) return;
    const currentMode = String((lastLiveState && lastLiveState.run_mode) || 'idle').toLowerCase(); const paused = !!(lastLiveState && lastLiveState.paused);
    const action = currentMode === mode && !paused ? 'pause' : (currentMode === mode && paused ? 'resume' : 'start');
    try {
        const payload = await broadcastRuntimePost('/run-mode', {mode, action});
        if (lastLiveState) { lastLiveState.run_mode = payload.mode; lastLiveState.paused = !!payload.paused; lastLiveState.solve_mode = payload.mode === 'solve'; }
        activeSessionAgent = 'Agatha'; sessionHistory && (sessionHistory.dataset.initialized = ''); updateRunModeControls(lastLiveState || {}); renderSession();
        setLiveIndicator(uiString(payload.mode === 'solve' ? 'run_mode_solve_status' : 'run_mode_play_status', payload.mode === 'solve' ? 'SOLVE' : 'PLAY'));
    } catch (err) { setLiveIndicator(`Control failed: ${err.message || err}`); updateRunModeControls(lastLiveState || {}); }
}

/**
 * Update pause control from the latest published solver state.
 */
function updatePauseControl(liveState) {
    if (!traversalPauseButton)
        return;
    const state = String((liveState.status || {}).exploration_status || '').toLowerCase(), paused = !!liveState.paused || state === 'paused', controllable = !!runtimeControlPort() && (state === 'running' || state === 'paused' || state === '');
    traversalPauseButton.disabled = !controllable;
    traversalPauseButton.dataset.paused = paused ? 'true' : 'false';
    traversalPauseButton.textContent = paused ? 'Resume' : 'Pause';
    traversalPauseButton.title = controllable ? (paused ? 'Resume Interactive Fiction traversal' : 'Pause Interactive Fiction traversal') : 'Traversal control unavailable';
    updateRunModeControls(liveState);
    if (generateCardsButton) {
        generateCardsButton.disabled = !(controllable && paused);
        generateCardsButton.title = paused ? 'Generate 1024×645 cards for all known Agents, Rooms, and Objects' : 'Pause traversal to generate cards';
    }
}/**
 * Handle generate all cards for this part of the Interactive Fiction viewer.
 */
async function generateAllCards() {
    if (!generateCardsButton || generateCardsButton.disabled || !lastLiveState)
        return;
    const base = runtimeAssetBase();
    if (!base)
        return;
    generateCardsButton.disabled = true;
    const old = generateCardsButton.textContent;
    generateCardsButton.textContent = 'Generating…';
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
        generateCardsButton.textContent = old;
        updatePauseControl(lastLiveState);
    }
}/**
 * Toggle traversal pause and refresh the affected view.
 */
async function toggleTraversalPause() {
    if (!traversalPauseButton || traversalPauseButton.disabled || !lastLiveState)
        return;
    const base = runtimeAssetBase();
    if (!base)
        return;
    const paused = traversalPauseButton.dataset.paused === 'true', action = paused ? 'resume' : 'pause';
    traversalPauseButton.disabled = true;
    try {
        const r = await fetch(`${base}/${action}`, { method: 'POST', mode: 'cors', cache: 'no-store' });
        if (!r.ok)
            throw new Error(`HTTP ${r.status}`);
        const nextPaused = !paused;
        lastLiveState.paused = nextPaused;
        lastLiveState.status = lastLiveState.status || {};
        lastLiveState.status.exploration_status = nextPaused ? 'paused' : 'running';
        updatePauseControl(lastLiveState);
        bottomExplorerStatus.textContent = `${nextPaused ? 'PAUSED' : 'RUNNING'} / ${String(lastLiveState.status.stagnation || 'normal').toUpperCase()} - Commands: ${Number(lastLiveState.status.commands_issued || 0)} (${Number(lastLiveState.status.commands_per_minute || 0).toFixed(1)}/min) · Unique: ${Number(lastLiveState.status.attempted_actions || 0)}`;
        setLiveIndicator(nextPaused ? 'Paused' : 'Resuming…');
    }
    catch (err) {
        console.error('traversal control failed', err);
        setLiveIndicator(`Control failed: ${err.message || err}`);
        updatePauseControl(lastLiveState);
    }
}/**
 * Update chrome from the latest published solver state.
 */
function updateChrome(liveState) {
    const status = liveState.status || {};
    updateSpecialistSessionControls(liveState);
    updatePauseControl(liveState);
    topObjectsProgress.textContent = `Objects: ${String(status.objects_found || '0 / 0').replace(/\s+/g, '')}`;
    topRoomsProgress.textContent = `Rooms: ${String(status.traversed_rooms || '0 / 0').replace(/\s+/g, '')}`;
    if (topScoreProgress)
        topScoreProgress.textContent = `Score: ${String(status.score || '? / ?').replace(/\s+/g, '')}`;
    if (topRunTimeProgress) {
        const total = Math.max(0, Math.floor(Number(status.active_run_seconds || 0)));
        const hours = Math.floor(total / 3600);
        const minutes = Math.floor((total % 3600) / 60);
        const seconds = total % 60;
        const label = uiString('run_time_label');
        topRunTimeProgress.textContent = `${label}: ${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
    }
    const player = liveState.player_session || {};
    if (topPlayerObjectsProgress) topPlayerObjectsProgress.textContent = `Objects: ${String(player.objects_found || '0 / 0').replace(/\s+/g, '')}`;
    if (topPlayerRoomsProgress) topPlayerRoomsProgress.textContent = `Rooms: ${String(player.rooms_found || '0 / 0').replace(/\s+/g, '')}`;
    if (topPlayerScoreProgress) topPlayerScoreProgress.textContent = `Score: ${String(player.score || '? / ?').replace(/\s+/g, '')}`;
    const commandPhase = String(status.command_activity || 'idle').toLowerCase(), commandActive = ['planning', 'trying', 'waiting'].includes(commandPhase);
    bottomExplorerStatus.textContent = `${String(status.exploration_status || 'running').toUpperCase()} / ${String(status.stagnation || 'normal').toUpperCase()} - Commands: ${Number(status.commands_issued || 0)} (${Number(status.commands_per_minute || 0).toFixed(1)}/min) · Unique: ${Number(status.attempted_actions || 0)}`;
    bottomExplorerStatus.classList.toggle('command-active', commandActive);
    bottomExplorerStatus.title = `Agatha: ${commandPhase}${status.current_command ? ` · ${status.current_command}` : ''}`;
    const command = String(liveState.last_command || '').replace(/\s+/g, ' ').trim(), response = String(liveState.last_response || '').replace(/\s+/g, ' ').trim();
    bottomResponse.textContent = command && response ? `${command} > ${response}` : (command || response);
}
let base = graphSvg.viewBox && graphSvg.viewBox.baseVal ? { x: graphSvg.viewBox.baseVal.x, y: graphSvg.viewBox.baseVal.y, w: graphSvg.viewBox.baseVal.width, h: graphSvg.viewBox.baseVal.height } : { x: 0, y: 0, w: 1200, h: 800 }, view = { ...base }, drag = false, lx = 0, ly = 0;
/**
 * Set view and synchronize dependent presentation controls.
 */
function setView(v) {
    view = { x: v.x, y: v.y, w: Math.max(base.w / 200, v.w), h: Math.max(base.h / 200, v.h) };
    graphSvg.setAttribute('viewBox', `${view.x} ${view.y} ${view.w} ${view.h}`);
    if (lastLiveState)
        requestAnimationFrame(() => updatePlayer(lastLiveState));
}/**
 * Reset reset to its default presentation state.
 */
function reset() {
    setView(base);
}
/**
 * Handle refresh major surfaces for this part of the Interactive Fiction viewer.
 */
async function refreshMajorSurfaces(revision, resetView = false) {
    if (majorRefreshPromise)
        return majorRefreshPromise;
    majorRefreshPromise = (async () => {
        try {
            const oldBase = { ...base }, preserved = { ...view };
            const nx = oldBase.w > 0 ? (preserved.x - oldBase.x) / oldBase.w : 0, ny = oldBase.h > 0 ? (preserved.y - oldBase.y) / oldBase.h : 0, nw = oldBase.w > 0 ? preserved.w / oldBase.w : 1, nh = oldBase.h > 0 ? preserved.h / oldBase.h : 1;
            const r = await fetch(`${runtimeAssetUrl('world_svg.svg')}?t=${Date.now()}`, { cache: 'no-store' });
            if (!r.ok)
                throw new Error(`graph HTTP ${r.status}`);
            const text = await r.text(), doc = new DOMParser().parseFromString(text, 'image/svg+xml'), fresh = doc.documentElement;
            if (!fresh || fresh.nodeName.toLowerCase() !== 'svg')
                throw new Error('invalid graph SVG');
            const imported = document.importNode(fresh, true);
            graphSvg.replaceWith(imported);
            graphSvg = imported;
            applyInlineSvgTheme(graphSvg, darkUi);
            base = graphSvg.viewBox && graphSvg.viewBox.baseVal ? { x: graphSvg.viewBox.baseVal.x, y: graphSvg.viewBox.baseVal.y, w: graphSvg.viewBox.baseVal.width, h: graphSvg.viewBox.baseVal.height } : { x: 0, y: 0, w: 1200, h: 800 };
            if (resetView) {
                view = { ...base };
                setView(base);
            }
            else {
                const mapped = { x: base.x + nx * base.w, y: base.y + ny * base.h, w: Math.max(base.w / 200, nw * base.w), h: Math.max(base.h / 200, nh * base.h) };
                view = mapped;
                setView(mapped);
            }
            pageMajorRevision = Number(revision || 0);
            loadPanelData(() => { renderInventory(lastLiveState || {}); renderPropertyPanel(); });
            if (lastLiveState)
                requestAnimationFrame(() => { updatePlayer(lastLiveState); updateMapLive(lastLiveState); });
            if (babylonReady)
                reloadGltf();
        }
        catch (err) {
            console.error('major surface refresh failed', err);
            setLiveIndicator('Graph refresh failed');
        }
        finally {
            majorRefreshPromise = null;
        }
    })();
    return majorRefreshPromise;
}
/**
 * Apply live state without mutating authoritative solver data.
 */
function applyLiveState(liveState) {
    if (!liveState || typeof liveState !== 'object')
        return;
    const nextExplorationStatus = String((liveState.status || {}).exploration_status || 'running').toLowerCase();
    const resumedFromInterrupted = lastExplorationStatus === 'interrupted' && nextExplorationStatus !== 'interrupted';
    const topologyRevision = Number(liveState.topology_revision || 0);
    const topologyChanged = lastTopologyRevision !== null && topologyRevision !== lastTopologyRevision;
    lastTopologyRevision = topologyRevision;
    lastExplorationStatus = nextExplorationStatus;
    lastLiveState = liveState;
    updateChrome(liveState);
    const revision = Number(liveState.major_revision || 0), shouldReset = topologyChanged || resumedFromInterrupted;
    if (revision !== Number(pageMajorRevision || 0)) {
        refreshMajorSurfaces(revision, shouldReset).then(() => {
            if (stageMode === 'map')
                updateMapLive(liveState);
            else if (stageMode === 'graph')
                updatePlayer(liveState);
        });
    }
    else {
        if (shouldReset && stageMode === 'graph')
            reset();
        if (stageMode === 'map')
            updateMapLive(liveState);
        else if (stageMode === 'graph')
            updatePlayer(liveState);
    }
    if (sessionTab) {
        const n = Number((liveState.human_loop || {}).pending_questions || 0);
        sessionTab.textContent = `Session${n ? ` (${n})` : ''} · F3`;
    }
    // During Play, loadLiveState owns Session refresh and awaits it before
    // acknowledging the frame. Solve keeps the established fire-and-forget
    // Session refresh behavior.
    if (String(liveState.run_mode || '').toLowerCase() !== 'play')
        loadHumanSession();
    loadPlayerSaves();
    renderInventory(liveState);
    if (activePanel === 'status')
        renderStatus(liveState);
    setLiveIndicator(String(liveState.last_command || '').trim() ? `Connected > ${liveState.last_command}` : 'Connected');
} if (traversalPauseButton) traversalPauseButton.addEventListener('click', toggleTraversalPause);/**
 * Load live state from its runtime or persisted presentation source.
 */
async function acknowledgePlayFrame(live) {
    const mode = String((live && live.run_mode) || '').toLowerCase();
    const sequence = Number((live && live.play_ui_sequence) || 0);
    if (mode !== 'play' || !sequence || sequence <= lastAcknowledgedPlaySequence) return;
    try {
        const response = await runtimeFetch('/play/ack', {
            method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({sequence})
        });
        if (response.ok) lastAcknowledgedPlaySequence = sequence;
    } catch (_err) { }
}

async function loadLiveState() {
    try {
        if (!runtimeAssetBase())
            await reloadRuntimeBootstrap();
        const r = await fetch(`${runtimeAssetUrl('current_state_live.json')}?t=${Date.now()}`, { cache: 'no-store' });
        if (!r.ok)
            throw new Error(`HTTP ${r.status}`);
        const live = await r.json();
        /* The loopback server can become reachable after the file:// shell has
           already loaded. Presentation configuration is runtime-served too, so
           retry it on the first successful heartbeat instead of leaving the Map
           category/context tab rows empty for the entire browser session. */
        if (!presentationConfigurationLoaded)
            await loadPresentationConfiguration();
        applyLiveState(live);
        if (String((live && live.run_mode) || '').toLowerCase() === 'play') {
            // A Play frame is not acknowledged merely because JSON arrived.
            // First fetch/render the complete Agatha Session command+raw Game
            // response, then yield through two animation frames so graph marker,
            // status chrome, and transcript have actually painted. Only then may
            // the backend submit the next deterministic command.
            await loadHumanSession();
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        }
        await acknowledgePlayFrame(live);
    }
    catch (_err) {
        setLiveIndicator('Heartbeat unavailable');
    }
}
/**
 * Load movement events from its runtime or persisted presentation source.
 */
async function loadMovementEvents() {
    if (stageMode !== 'map')
        return;
    try {
        const r = await fetch(`${runtimeAssetUrl('current_movement.json')}?t=${Date.now()}`, { cache: 'no-store' });
        if (r.ok)
            consumeMovementEvents({ movement_events: await r.json() });
    }
    catch (_err) { }
}

const stageModeStorageKey = 'cinterforge.if.stageMode'; let stageMode = 'session', babylonReady = false, babylonLoading = null, babylonEngine = null, babylonScene = null, babylonCamera = null, babylonPlayer = null, babylonPlayerSphere = null, babylonAgathaLabel = null, babylonRoomNodes = new Map(), babylonRoomNames = new Map(), babylonObjectNodes = [], babylonCharacterLabels = new Map(), babylonLayerNodes = [], babylonConnectionNodes = [], babylonConnectionPaths = new Map(), babylonDynamicConnectionNodes = [], babylonSpecialists = new Map(), babylonAgathaCargo = [], babylonLastPlayerRoomId = null, agathaAnimationToken = 0, agathaMovementQueue = [], agathaMovementBusy = false, lastMovementSequence = null, mapLayerLevels = [], mapLayerFilter = null, mapConnectionsVisible = true, mapRoomLabelsVisible = true, mapCharacterLabelsVisible = true, mapAgentSolidFloorVisible = true, mapCheckerboardsVisible = true, mapViewMode = 'chess', mapAgentViewName = '', mapAgentEnclosureLayer = null, mapAgentEnclosureRoomId = '', mapAgentEnclosureRoot = null, mapLayerSpacingFactor = 1, mapFloorScale = 1, mapLayerOriginalCenters = new Map(), mapLayerCenterY = 0, mapLayerSpacingAnimationToken = 0, mapFloorAnimationToken = 0, mapCameraAnimationToken = 0, babylonPovCamera = null, mapDroneFollowName = '', mapDroneOrbitYaw = 0, mapDroneElevation = .78, mapDroneRadius = 9, mapDroneFreeLook = false, mapDronePointerBound = false, mapDroneDragging = false, mapDroneLastX = 0, mapDroneLastY = 0, mapDroneLastFollowTime = 0, agathaTravelHeading = null, mapAgentClipBounds = null, babylonEnvironmentRoot = null, babylonEnvironmentMeshes = [], babylonHoloBeams = [], babylonHoloProjectorOrigin = null, mapHiddenPlayerVisual = null;
let darkUi = true, themedObjectUrls = new WeakMap(), themeSvgOriginals = new WeakMap();
/**
 * Apply inline svg theme without mutating authoritative solver data.
 */
function applyInlineSvgTheme(root, dark) {
    if (!root)
        return;
    const white = new Set(['white', '#fff', '#ffffff', 'rgb(255,255,255)']), black = new Set(['black', '#000', '#000000', 'rgb(0,0,0)']);
    for (const el of root.querySelectorAll('*')) {
        let originals = themeSvgOriginals.get(el);
        if (!originals) {
            originals = {};
            for (const attr of ['fill', 'stroke', 'color']) {
                if (el.hasAttribute(attr))
                    originals[attr] = el.getAttribute(attr);
            }
            themeSvgOriginals.set(el, originals);
        }
        for (const attr of ['fill', 'stroke', 'color']) {
            if (!(attr in originals))
                continue;
            const original = String(originals[attr] || ''), raw = original.trim().toLowerCase();
            if (dark && white.has(raw))
                el.setAttribute(attr, 'black');
            else if (dark && black.has(raw))
                el.setAttribute(attr, 'white');
            else
                el.setAttribute(attr, original);
        }
    }
}
/**
 * Handle refresh babylon html theme for this part of the Interactive Fiction viewer.
 */
function refreshBabylonHtmlTheme() {
    if (!babylonScene || !window.BABYLON)
        return; /* Theme changes are HTML/runtime presentation only.  Never rewrite or regenerate current_gltf.gltf: dispose and rebuild only the Babylon label planes created by this page. */
    const survivors = [];
    for (const entry of babylonLayerNodes) {
        const node = entry && entry.node, md = entry && entry.md || {};
        if (md.type === 'room_label') {
            try {
                node && node.dispose && node.dispose(false, true);
            }
            catch (_err) { }
            continue;
        }
        survivors.push(entry);
    }
    babylonLayerNodes = survivors;
    if (babylonAgathaLabel) {
        try {
            babylonAgathaLabel.dispose(false, true);
        }
        catch (_err) { }
        babylonAgathaLabel = null;
    }
    createRoomLabels();
    if (lastLiveState) {
        const room = resolveMapAgentRoom({ room_id: lastLiveState.current_room, room_name: lastLiveState.current_location }, lastLiveState);
        if (room)
            updateAgathaRoomIndicator(room);
    }
    applyMapVisibility();
}
/**
 * Apply ui theme without mutating authoritative solver data.
 */
function applyUiTheme() {
    document.body.classList.toggle('dark-ui', darkUi); /* The canonical SVG/GLTF files stay byte-for-byte untouched.  SVG inversion below affects only the DOM/blob displayed by this HTML page. */
    applyInlineSvgTheme(graphSvg, darkUi);
    if (babylonScene)
        babylonScene.clearColor = darkUi ? new BABYLON.Color4(0, 0, 0, 1) : new BABYLON.Color4(1, 1, 1, 1);
    renderInventory(lastLiveState || {});
    renderPropertyPanel();
    refreshBabylonHtmlTheme();
}
/**
 * Toggle ui theme and refresh the affected view.
 */
function toggleUiTheme() {
    darkUi = !darkUi;
    applyUiTheme();
    setLiveIndicator(`UI: ${darkUi ? 'dark' : 'light'}`);
}
/**
 * Handle map node layer for this part of the Interactive Fiction viewer.
 */
function mapNodeLayer(md) {
    const n = Number(md && md.layer);
    return Number.isFinite(n) ? n : null;
}
/**
 * Handle map category config for this part of the Interactive Fiction viewer.
 */
function mapCategoryConfig() {
    return Array.isArray(presentationConfig.map_categories) ? presentationConfig.map_categories : [];
}
/**
 * Render map categories from current presentation state.
 */
function renderMapCategories() {
    const host = document.getElementById('map-category-tabs');
    if (!host)
        return;
    host.replaceChildren();
    for (const item of mapCategoryConfig()) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'map-category-tab' + (String(item.key) === activeMapCategory ? ' active' : '');
        b.textContent = String(item.key) === 'floors' ? `${String(item.label || 'Floors')} (${mapLayerLevels.length})` : String(item.label || item.key || '');
        b.addEventListener('click', () => { activeMapCategory = String(item.key || '3d'); renderMapCategories(); renderMapContextControls(); });
        host.appendChild(b);
    }
}
/**
 * Render map context controls from current presentation state.
 */
function renderMapContextControls() {
    const host = document.getElementById('map-context-tabs'), bank = document.getElementById('map-control-bank');
    if (!host || !bank)
        return;
    while (host.firstChild)
        bank.appendChild(host.firstChild);
    const ids = (presentationConfig.map_context_controls || {})[activeMapCategory] || [];
    for (const id of ids) {
        const el = document.getElementById(String(id));
        if (el)
            host.appendChild(el);
    }
    host.dataset.category = activeMapCategory;
    syncMapControls();
}
/**
 * Fit map controls single row to the available presentation bounds.
 */
function fitMapControlsSingleRow() {
    if (!mapControls)
        return;
    mapControls.classList.remove('two-row');
}
/**
 * Handle rebuild map section controls for this part of the Interactive Fiction viewer.
 */
function rebuildMapSectionControls() {
    if (!mapSectionButtonHost)
        return;
    mapSectionButtonHost.replaceChildren();
    mapSectionButtons = [];
    mapLayerLevels.forEach((layer, index) => {
        const ordinal = index + 1, btn = document.createElement('button'); btn.className = 'map-control map-section-control'; btn.type = 'button'; btn.dataset.mapSection = String(ordinal); btn.textContent = `Floor ${ordinal}`; btn.title = `Top-down floor ${ordinal} (level ${layer})`; btn.addEventListener('click', () => {
            if (stageMode !== 'map')
                return; isolateMapLayerOrdinal(ordinal);
        }); mapSectionButtonHost.appendChild(btn); mapSectionButtons.push(btn);
    });
    syncMapControls();
    if (activeMapCategory === 'floors')
        renderMapContextControls();
    requestAnimationFrame(fitMapControlsSingleRow);
}
/**
 * Resolve map agent room from current map or runtime state.
 */
function resolveMapAgentRoom(agent, st) {
    if (!agent)
        return null;
    const roomId = String(agent.room_id || ''), roomName = String(agent.room_name || '').trim().toLowerCase();
    const exact = babylonRoomNodes.get(roomId) || babylonRoomNames.get(roomName) || null;
    if (exact)
        return exact;
    /* Never make an unresolved human Player inherit Agatha's solver room.
       That fallback made a zero-command Player appear to move whenever Agatha
       moved.  Only callers asking for the implicit solver actor may fall back
       to the top-level live-state room. */
    const explicitName = String(agent.name || '').trim().toLowerCase();
    if (explicitName === 'player' || explicitName === 'agatha' || roomId || roomName)
        return null;
    const fallbackId = String((st && st.current_room) || ''), fallbackName = String((st && st.current_location) || '').trim().toLowerCase();
    return babylonRoomNodes.get(fallbackId) || babylonRoomNames.get(fallbackName) || null;
}
/**
 * Handle map section agent by layer for this part of the Interactive Fiction viewer.
 */
function mapSectionAgentByLayer(st) {
    const out = new Map(), player = (st && st.player_session) || {}, team = [
        { name: 'Player', color: '#00a7ff', room_id: player.current_room, room_name: player.current_location },
        { name: 'Agatha', color: '#1677ff', room_id: st && st.current_room, room_name: st && st.current_location },
        ...((st && st.specialists) || [])
    ];
    for (const agent of team) {
        const room = resolveMapAgentRoom(agent, st);
        if (!room)
            continue;
        const layer = mapNodeLayer(gltfExtras(room));
        if (layer === null || out.has(layer))
            continue;
        out.set(layer, { name: String(agent.name || 'Worker'), color: String(agent.color || '#64748b') });
    }
    return out;
}
/**
 * Synchronize map controls with current UI/runtime state.
 */
function syncMapControls() {
    const agathaRoom = lastLiveState ? resolveMapAgentRoom({ name: 'Agatha', room_id: lastLiveState.current_room, room_name: lastLiveState.current_location }, lastLiveState) : null, agathaLayer = agathaRoom ? mapNodeLayer(gltfExtras(agathaRoom)) : null, agents = mapSectionAgentByLayer(lastLiveState || {});
    for (const btn of mapSectionButtons) {
        const ordinal = Number(btn.dataset.mapSection || 0), layer = mapLayerLevels[ordinal - 1], agent = agents.get(layer);
        btn.classList.toggle('active', mapViewMode === 'floor' && layer !== undefined && mapLayerFilter === layer);
        btn.classList.toggle('player-section', layer !== undefined && agathaLayer !== null && layer === agathaLayer);
        btn.classList.toggle('agent-section', !!agent);
        if (agent) {
            btn.style.setProperty('--section-agent-color', agent.color);
            btn.style.setProperty('--section-agent-bg', hexAlpha(agent.color, darkUi ? 0.24 : 0.14));
            btn.dataset.agentName = agent.name;
        }
        else {
            btn.style.removeProperty('--section-agent-color');
            btn.style.removeProperty('--section-agent-bg');
            delete btn.dataset.agentName;
        }
        btn.title = (agent ? `${agent.name} is here · ` : '') + `Top-down floor ${ordinal} (level ${layer})`;
        btn.disabled = layer === undefined;
    }
    const modeButtons = { chess: mapModeChessButton, diagram: mapModeDiagramButton, Player: mapModePlayerButton, Agatha: mapModeAgathaButton, Perot: mapModePerotButton, Holmes: mapModeHolmesButton, Watson: mapModeWatsonButton };
    for (const [key, btn] of Object.entries(modeButtons)) {
        if (!btn)
            continue;
        const active = key === 'chess' ? mapViewMode === 'chess' && !mapAgentViewName : key === 'diagram' ? mapViewMode === 'diagram' : mapViewMode === 'chess' && mapAgentViewName === key;
        btn.classList.toggle('active', active);
    }
    if (mapConnectionsButton) {
        mapConnectionsButton.classList.toggle('active', mapConnectionsVisible);
        mapConnectionsButton.classList.toggle('connection-off', !mapConnectionsVisible);
        mapConnectionsButton.textContent = `Connections ${mapConnectionsVisible ? 'On' : 'Off'}`;
    }
    if (mapRoomLabelsButton) {
        mapRoomLabelsButton.classList.toggle('active', mapRoomLabelsVisible);
        mapRoomLabelsButton.textContent = `Room Labels ${mapRoomLabelsVisible ? 'On' : 'Off'}`;
    }
    if (mapCharacterLabelsButton) {
        mapCharacterLabelsButton.classList.toggle('active', mapCharacterLabelsVisible);
        mapCharacterLabelsButton.textContent = `Character Labels ${mapCharacterLabelsVisible ? 'On' : 'Off'}`;
    }
    if (mapAgentFloorButton) {
        mapAgentFloorButton.classList.toggle('active', mapAgentSolidFloorVisible);
        mapAgentFloorButton.textContent = `Enclosure ${mapAgentSolidFloorVisible ? 'On' : 'Off'}`;
    }
}
/**
 * Handle restore inter floor tube presentation for this part of the Interactive Fiction viewer.
 */
function restoreInterFloorTubePresentation(node, md) {
    if (!node || !md || !md.tube_full_position || !md.tube_full_scaling)
        return;
    const p = md.tube_full_position, s = md.tube_full_scaling;
    node.position && node.position.set(Number(p[0]), Number(p[1]), Number(p[2]));
    node.scaling && node.scaling.set(Number(s[0]), Number(s[1]), Number(s[2]));
}
/**
 * Handle clear agent clip volume for this part of the Interactive Fiction viewer.
 */
function clearAgentClipVolume() {
    mapAgentClipBounds = null;
    if (!babylonScene)
        return;
    babylonScene.clipPlane = null;
    babylonScene.clipPlane2 = null;
}
/**
 * Update agent clip volume from the latest published solver state.
 */
function updateAgentClipVolume() {
    if (!babylonScene || !window.BABYLON || mapViewMode !== 'agent' || !mapAgentSolidFloorVisible || !mapAgentViewName || !lastLiveState) {
        clearAgentClipVolume();
        return null;
    } /* Runtime authority: first align the complete enclosure to the followed room's FINAL world-space walk surface, then derive clip planes from the moved geometry. */
    syncCurrentAgentEnclosureToRuntime();
    const bounds = agentEnclosureBounds(mapAgentViewName, lastLiveState);
    if (!bounds) {
        clearAgentClipVolume();
        return null;
    } /* Leave a tiny skin outside each physical surface so the floor top and ceiling underside themselves remain rasterized while all geometry from neighboring levels is rejected. */
    const skin = .02, lo = Number(bounds.floorBottom) - skin, hi = Number(bounds.ceilingTop) + skin;
    if (!Number.isFinite(lo) || !Number.isFinite(hi) || hi <= lo) {
        clearAgentClipVolume();
        return null;
    }
    babylonScene.clipPlane = new BABYLON.Plane(0, -1, 0, lo);
    babylonScene.clipPlane2 = new BABYLON.Plane(0, 1, 0, -hi);
    mapAgentClipBounds = { layer: bounds.layer, lo, hi };
    return mapAgentClipBounds;
}
/**
 * Update section floor presentation from the latest published solver state.
 */
function updateSectionFloorPresentation() {
    if (!babylonScene)
        return;
    const isolated = mapViewMode === 'floor' && mapLayerFilter !== null;
    for (const rec of babylonLayerNodes) {
        const md = rec && rec.md || {};
        if (String(md.type || '') !== 'section_floor' || !rec.node || !rec.node.material)
            continue;
        const mat = rec.node.material, layer = mapNodeLayer(md), selected = isolated && layer === mapLayerFilter;
        /* Normal 3D Chess uses the translucent checker texture.  An isolated floor
           uses a SECOND checker texture whose alternating squares are encoded in RGB,
           not alpha.  That lets the whole board sit at 90% material opacity while the
           checker pattern remains visible instead of collapsing to a flat solid color. */
        const normalTex = md.section_floor_texture || mat.diffuseTexture || null;
        if (normalTex && !md.section_floor_texture)
            md.section_floor_texture = normalTex;
        const selectedTex = md.section_floor_selected_texture || normalTex;
        mat.diffuseTexture = selected ? selectedTex : normalTex;
        mat.opacityTexture = selected ? null : normalTex;
        mat.useAlphaFromDiffuseTexture = !selected;
        mat.alpha = selected ? .90 : 1;
        /* Isolated-floor mode should read like a matte illuminated game board, not a
           glossy/emissive panel.  Keep the RGB checker texture and 90% opacity, but
           suppress specular highlights and reduce both diffuse and emissive energy so
           room markers, labels, and routes remain readable against the board.
    
           IMPORTANT: every render-state override made here must be explicitly undone
           when selected becomes false.  Babylon materials are mutable objects shared
           across mode switches; changing only the texture is not a reset. */
        mat.diffuseColor = selected ? new BABYLON.Color3(.72, .72, .72) : BABYLON.Color3.White();
        mat.emissiveColor = BABYLON.Color3.FromHexString(mapSectionColor(layer)).scale(selected ? .008 : .04);
        mat.specularColor = BABYLON.Color3.Black();
        mat.specularPower = 1;
        if (selected) {
            mat.transparencyMode = BABYLON.Material.MATERIAL_ALPHABLEND;
            mat.needDepthPrePass = true;
        }
        else {
            /* Restore the exact normal 3D Chess checker render contract from
               createSectionScenery(): texture-alpha transparency, no forced material
               transparency mode, and no level-mode depth prepass. */
            mat.transparencyMode = null;
            mat.needDepthPrePass = false;
        }
        mat.markDirty && mat.markDirty(BABYLON.Material.TextureDirtyFlag | BABYLON.Material.MiscDirtyFlag);
    }
}
/**
 * Synchronize holo beam visibility with current UI/runtime state.
 */
function syncHoloBeamVisibility() {
    if (!babylonHoloBeams.length)
        return;
    const isolated = mapViewMode === 'floor' && mapLayerFilter !== null;
    for (const rec of babylonHoloBeams) {
        const active = !isolated || (rec.target && rec.target.kind === 'fixed' && Number(rec.target.layer) === Number(mapLayerFilter));
        rec.active = !!active;
        rec.beam && rec.beam.setEnabled && rec.beam.setEnabled(!!active);
        rec.sweep && rec.sweep.setEnabled && rec.sweep.setEnabled(!!active);
    }
}
/**
 * Apply map visibility without mutating authoritative solver data.
 */
function applyMapVisibility() {
    if (!babylonScene) {
        syncMapControls();
        return;
    } /* Enclosed drone mode has a strict current-level visibility contract in addition to the shader clip volume.  The clip planes trim legitimate geometry at the enclosure boundaries; the level mask prevents rooms/walls/routes from neighboring floors that geometrically overlap this slice from participating at all. */
    const clip = updateAgentClipVolume(), droneLayer = clip ? clip.layer : null;
    for (const rec of babylonLayerNodes) {
        const md = rec.md || {}, layer = mapNodeLayer(md);
        let visible = mapLayerFilter === null || layer === mapLayerFilter;
        if (md.type === 'connection') {
            restoreInterFloorTubePresentation(rec.node, md);
            const fl = Number(md.from_layer), tl = Number(md.to_layer), inter = Number.isFinite(fl) && Number.isFinite(tl) && fl !== tl;
            if (droneLayer !== null) { /* Same-floor planks/arcs must belong entirely to our floor.  A vertical blue tube is allowed only when this floor is one of its endpoints; the shader clip volume then keeps only the segment inside this enclosure. */
                visible = mapConnectionsVisible && (inter ? (fl === droneLayer || tl === droneLayer) : (fl === droneLayer && tl === droneLayer));
            }
            else
                visible = mapConnectionsVisible && (mapLayerFilter === null || (fl === mapLayerFilter && tl === mapLayerFilter));
        }
        else if (droneLayer !== null && md.type !== 'player') { /* Imported rooms, objects, fixtures, labels and enclosure surfaces are current-floor-only. */
            if (layer !== null)
                visible = layer === droneLayer;
        }
        if (md.type === 'section_floor')
            visible = visible && mapFloorScale > .001 && !(mapViewMode === 'agent' && mapAgentSolidFloorVisible);
        if (md.type === 'room_label')
            visible = visible && mapRoomLabelsVisible;
        if (md.type === 'agent_floor' || md.type === 'agent_wall' || md.type === 'agent_ceiling')
            visible = visible && mapViewMode === 'agent' && mapAgentSolidFloorVisible && (droneLayer === null || layer === droneLayer);
        rec.node.setEnabled && rec.node.setEnabled(!!visible);
    }
    const playerRoom = lastLiveState ? resolveMapAgentRoom({ room_id: lastLiveState.current_room, room_name: lastLiveState.current_location }, lastLiveState) : null;
    const playerLayer = playerRoom ? mapNodeLayer(gltfExtras(playerRoom)) : null; /* Drone mode is third-person: always keep the followed vehicle/cylinder visible, but hide only its own floating name label so the label cannot obscure the vehicle from the elevated camera. */
    const playerVisible = droneLayer !== null ? playerLayer === droneLayer : (mapLayerFilter === null || playerLayer === mapLayerFilter), agathaSelected = mapViewMode === 'agent' && mapAgentViewName === 'Agatha';
    babylonPlayer && babylonPlayer.setEnabled && babylonPlayer.setEnabled(playerVisible);
    babylonAgathaLabel && babylonAgathaLabel.setEnabled && babylonAgathaLabel.setEnabled(playerVisible);
    for (const [name, rec] of babylonSpecialists.entries()) {
        const visible = droneLayer !== null ? rec.roomLayer === droneLayer : (mapLayerFilter === null || rec.roomLayer === null || rec.roomLayer === mapLayerFilter);
        rec.mesh && rec.mesh.setEnabled && rec.mesh.setEnabled(visible);
        rec.label && rec.label.setEnabled && rec.label.setEnabled(visible);
    }
    for (const label of babylonCharacterLabels.values()) {
        const md = label && label.metadata || {}, obj = babylonObjectNodes.find(n => String(gltfExtras(n).object_id || gltfExtras(n).object_name || n.uniqueId) === String(md.object_id || '')), omd = obj ? gltfExtras(obj) : {}, layer = mapNodeLayer(omd);
        let visible = mapCharacterLabelsVisible;
        if (droneLayer !== null && layer !== null)
            visible = visible && layer === droneLayer;
        else if (mapLayerFilter !== null && layer !== null)
            visible = visible && layer === mapLayerFilter;
        if (obj && obj.isEnabled && !obj.isEnabled())
            visible = false;
        label.setEnabled && label.setEnabled(!!visible);
    }
    updateSectionFloorPresentation();
    syncHoloBeamVisibility();
    syncMapControls();
}
/**
 * Handle ease map mode for this part of the Interactive Fiction viewer.
 */
function easeMapMode(t) {
    return t < .5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
}
/**
 * Reset map camera inertia to its default presentation state.
 */
function resetMapCameraInertia() {
    if (!babylonCamera)
        return;
    for (const key of ['inertialAlphaOffset', 'inertialBetaOffset', 'inertialRadiusOffset', 'inertialPanningX', 'inertialPanningY'])
        if (key in babylonCamera)
            babylonCamera[key] = 0;
}
/**
 * Reset map camera orientation to its default presentation state.
 */
function resetMapCameraOrientation(sectionView = false) {
    if (!babylonCamera)
        return;
    resetMapCameraInertia();
    if (sectionView) {
        babylonCamera.alpha = -Math.PI / 2;
        babylonCamera.beta = 0.01;
    }
    else {
        babylonCamera.alpha = -Math.PI / 2;
        babylonCamera.beta = 1.18;
    }
}
/**
 * Handle camera preset for visible rooms for this part of the Interactive Fiction viewer.
 */
function cameraPresetForVisibleRooms({ sectionView = false, allLevels = false } = {}) {
    if (!babylonScene || !babylonCamera)
        return null;
    const rooms = [...babylonRoomNodes.values()].filter(room => { const md = gltfExtras(room), layer = mapNodeLayer(md); return (mapLayerFilter === null || layer === mapLayerFilter) && (!room.isEnabled || room.isEnabled()); });
    if (!rooms.length)
        return null;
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
        }
        catch (_err) { }
        const p = room.getAbsolutePosition();
        min = BABYLON.Vector3.Minimize(min, p);
        max = BABYLON.Vector3.Maximize(max, p);
    }
    const extent = max.subtract(min), center = min.add(max).scale(.5);
    let radius;
    if (sectionView) {
        const canvasW = Math.max(1, mapCanvas && mapCanvas.clientWidth || 1), canvasH = Math.max(1, mapCanvas && mapCanvas.clientHeight || 1), aspect = canvasW / canvasH, halfW = Math.max(5, extent.x * .5 + 3), halfD = Math.max(5, extent.z * .5 + 3), halfVertical = Math.max(halfD, halfW / Math.max(.35, aspect)), fov = Math.max(.35, Number(babylonCamera.fov) || .8);
        radius = Math.max(14, (halfVertical / Math.tan(fov * .5)) * 1.40);
    }
    else {
        const span = Math.max(20, extent.length() + 12), baseRadius = Math.max(20, span * .75);
        radius = baseRadius * (allLevels || mapLayerFilter === null ? 1.72 : 1);
    }
    return { target: center, alpha: -Math.PI / 2, beta: sectionView ? 0.01 : 1.18, radius };
}
/**
 * Handle agent own visual for this part of the Interactive Fiction viewer.
 */
function agentOwnVisual(name) {
    const key = String(name || '').toLowerCase();
    if (key === 'agatha')
        return { mesh: babylonPlayer, label: babylonAgathaLabel };
    for (const [workerName, rec] of babylonSpecialists.entries())
        if (String(workerName).toLowerCase() === key)
            return { mesh: rec && rec.mesh, label: rec && rec.label };
    return { mesh: null, label: null };
}
/**
 * Handle restore player camera self for this part of the Interactive Fiction viewer.
 */
function restorePlayerCameraSelf() {
    const saved = mapHiddenPlayerVisual;
    mapHiddenPlayerVisual = null;
    if (!saved)
        return;
    for (const key of ['mesh', 'label']) {
        const node = saved[key], enabled = saved[key + 'Enabled'];
        try {
            if (node && (!node.isDisposed || !node.isDisposed()) && node.setEnabled)
                node.setEnabled(!!enabled);
        }
        catch (_err) { }
    }
}
/**
 * Handle hide player camera self for this part of the Interactive Fiction viewer.
 */
function hidePlayerCameraSelf(name) {
    if (!name)
        return;
    const visual = agentOwnVisual(name), same = mapHiddenPlayerVisual && String(mapHiddenPlayerVisual.name || '').toLowerCase() === String(name).toLowerCase() && mapHiddenPlayerVisual.mesh === visual.mesh && mapHiddenPlayerVisual.label === visual.label;
    if (!same) {
        restorePlayerCameraSelf();
        mapHiddenPlayerVisual = { name, mesh: visual.mesh, label: visual.label, meshEnabled: visual.mesh && visual.mesh.isEnabled ? visual.mesh.isEnabled() : true, labelEnabled: visual.label && visual.label.isEnabled ? visual.label.isEnabled() : true };
    }
    const saved = mapHiddenPlayerVisual;
    if (!saved)
        return;
    try {
        saved.mesh && saved.mesh.setEnabled && saved.mesh.setEnabled(false);
    }
    catch (_err) { }
    try {
        saved.label && saved.label.setEnabled && saved.label.setEnabled(false);
    }
    catch (_err) { }
}
/**
 * Handle activate orbit camera for this part of the Interactive Fiction viewer.
 */
function activateOrbitCamera() {
    if (!babylonScene || !babylonCamera)
        return;
    restorePlayerCameraSelf();
    if (babylonPovCamera && babylonScene.activeCamera === babylonPovCamera) {
        const pos = babylonPovCamera.position.clone(), forward = babylonPovCamera.getForwardRay(1).direction;
        babylonPovCamera.detachControl(mapCanvas);
        babylonScene.activeCamera = babylonCamera;
        babylonCamera.setTarget(pos.add(forward));
        babylonCamera.radius = 1;
        babylonCamera.setPosition(pos);
    }
    babylonCamera.attachControl(mapCanvas, true);
    babylonScene.activeCamera = babylonCamera;
}
/**
 * Handle animate orbit camera for this part of the Interactive Fiction viewer.
 */
function animateOrbitCamera(preset, { duration = 620 } = {}) {
    if (!preset || !babylonCamera)
        return;
    activateOrbitCamera();
    resetMapCameraInertia();
    const token = ++mapCameraAnimationToken, startTarget = babylonCamera.target.clone(), startAlpha = Number(babylonCamera.alpha), startBeta = Number(babylonCamera.beta), startRadius = Number(babylonCamera.radius), started = performance.now();
    /**
     * Local helper for frame within the enclosing viewer operation.
     */
    const frame = now => {
        if (token !== mapCameraAnimationToken)
            return; const raw = Math.min(1, (now - started) / duration), t = easeMapMode(raw); babylonCamera.setTarget(BABYLON.Vector3.Lerp(startTarget, preset.target, t)); babylonCamera.alpha = startAlpha + (preset.alpha - startAlpha) * t; babylonCamera.beta = startBeta + (preset.beta - startBeta) * t; babylonCamera.radius = startRadius + (preset.radius - startRadius) * t; if (raw < 1)
            requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
}
/**
 * Handle frame selected map section for this part of the Interactive Fiction viewer.
 */
function frameSelectedMapSection({ animate = true } = {}) {
    const preset = cameraPresetForVisibleRooms({ sectionView: true });
    if (animate)
        animateOrbitCamera(preset);
    else if (preset) {
        activateOrbitCamera();
        babylonCamera.setTarget(preset.target);
        babylonCamera.alpha = preset.alpha;
        babylonCamera.beta = preset.beta;
        babylonCamera.radius = preset.radius;
    }
}
/**
 * Reset all map view to its default presentation state.
 */
function resetAllMapView({ showConnections = false } = {}) {
    setMapViewMode('chess', { showConnections });
    setLiveIndicator('Map: 3D Chess · view reset');
}
/**
 * Handle show all map sections for this part of the Interactive Fiction viewer.
 */
function showAllMapSections({ resetView = false, showConnections = false } = {}) {
    setMapViewMode('chess', { showConnections });
    if (resetView)
        setLiveIndicator('Map: 3D Chess · view reset');
}
/**
 * Handle isolate map layer ordinal for this part of the Interactive Fiction viewer.
 */
function isolateMapLayerOrdinal(ordinal) {
    activeMapCategory = 'floors';
    renderMapCategories();
    renderMapContextControls();
    if (ordinal === 0) {
        setMapViewMode('chess');
        return;
    }
    const layer = mapLayerLevels[ordinal - 1];
    if (layer === undefined) {
        setLiveIndicator(`Map: floor ${ordinal} unavailable`);
        syncMapControls();
        return;
    }
    restorePlayerCameraSelf();
    mapViewMode = 'floor';
    mapAgentViewName = '';
    mapLayerFilter = layer;
    mapCheckerboardsVisible = true;
    setMapLayerSpacingFactor(1, { animate: true, refit: false });
    setMapFloorScale(1, { animate: true });
    applyMapVisibility();
    frameSelectedMapSection({ animate: true });
    setLiveIndicator(`Map: floor ${ordinal} (level ${layer})`);
}
/**
 * Toggle map connections and refresh the affected view.
 */
function toggleMapConnections() {
    mapConnectionsVisible = !mapConnectionsVisible;
    applyMapVisibility();
    setLiveIndicator(`Map connections: ${mapConnectionsVisible ? 'shown' : 'hidden'}`);
}
/**
 * Toggle map agent solid floor and refresh the affected view.
 */
function toggleMapAgentSolidFloor() {
    mapAgentSolidFloorVisible = !mapAgentSolidFloorVisible;
    applyMapVisibility();
    setLiveIndicator(`Map enclosure: ${mapAgentSolidFloorVisible ? 'shown' : 'hidden'}`);
}
/**
 * Toggle map room labels and refresh the affected view.
 */
function toggleMapRoomLabels() {
    mapRoomLabelsVisible = !mapRoomLabelsVisible;
    applyMapVisibility();
    setLiveIndicator(`Room labels: ${mapRoomLabelsVisible ? 'shown' : 'hidden'}`);
}
/**
 * Toggle map character labels and refresh the affected view.
 */
function toggleMapCharacterLabels() {
    mapCharacterLabelsVisible = !mapCharacterLabelsVisible;
    applyMapVisibility();
    setLiveIndicator(`Character labels: ${mapCharacterLabelsVisible ? 'shown' : 'hidden'}`);
}
/**
 * Handle hex alpha for this part of the Interactive Fiction viewer.
 */
function hexAlpha(hex, alpha) {
    let h = String(hex || '#64748b').trim().replace(/^#/, '');
    if (h.length === 3)
        h = h.split('').map(c => c + c).join('');
    const n = /^[0-9a-fA-F]{6}$/.test(h) ? parseInt(h, 16) : 0x64748b;
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${Number(alpha).toFixed(3)})`;
}
/**
 * Handle map layer offset for this part of the Interactive Fiction viewer.
 */
function mapLayerOffset(layer, factor) {
    const center = mapLayerOriginalCenters.get(Number(layer));
    return Number.isFinite(center) ? (center - mapLayerCenterY) * (Number(factor) - 1) : 0;
}
/**
 * Handle register map layer node for this part of the Interactive Fiction viewer.
 */
function registerMapLayerNode(node, md) {
    const layer = mapNodeLayer(md);
    let baseY = Number(node && node.position && node.position.y);
    if (layer !== null && Number.isFinite(baseY))
        baseY -= mapLayerOffset(layer, mapLayerSpacingFactor);
    const baseScaling = node && node.scaling && node.scaling.clone ? node.scaling.clone() : null;
    return { node, md, baseY, baseScaling };
}
/**
 * Handle capture map layer centers for this part of the Interactive Fiction viewer.
 */
function captureMapLayerCenters() {
    const sums = new Map(), counts = new Map();
    for (const room of babylonRoomNodes.values()) {
        const layer = mapNodeLayer(gltfExtras(room));
        if (layer === null)
            continue;
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        const y = Number(room.position && room.position.y);
        if (!Number.isFinite(y))
            continue;
        sums.set(layer, (sums.get(layer) || 0) + y);
        counts.set(layer, (counts.get(layer) || 0) + 1);
    }
    mapLayerOriginalCenters = new Map([...sums.entries()].map(([layer, total]) => [layer, total / Math.max(1, counts.get(layer) || 1)]));
    const vals = [...mapLayerOriginalCenters.values()];
    mapLayerCenterY = vals.length ? (Math.min(...vals) + Math.max(...vals)) * .5 : 0;
}
/**
 * Dispose dynamic map connections and release its presentation resources.
 */
function disposeDynamicMapConnections() {
    for (const node of babylonDynamicConnectionNodes) {
        try {
            node && node.dispose && node.dispose(false, true);
        }
        catch (_err) { }
    }
    babylonDynamicConnectionNodes = [];
    babylonLayerNodes = babylonLayerNodes.filter(rec => String((rec.md || {}).type || '') !== 'connection');
    babylonConnectionPaths.clear();
}
/**
 * Handle position map agents for spacing for this part of the Interactive Fiction viewer.
 */
function positionMapAgentsForSpacing() {
    if (!lastLiveState)
        return;
    const room = resolveMapAgentRoom({ room_id: lastLiveState.current_room, room_name: lastLiveState.current_location }, lastLiveState);
    if (room && babylonPlayer)
        settleAgathaOnRoom(room);
    updateMapSpecialists(lastLiveState);
}
/**
 * Handle refresh animated map arc connections for this part of the Interactive Fiction viewer.
 */
function refreshAnimatedMapArcConnections() {
    if (!babylonScene || !window.BABYLON)
        return;
    for (const node of babylonDynamicConnectionNodes) {
        const md = node && node.metadata || {};
        if (String(md.presentation || '') !== 'arc_tube')
            continue;
        const from = String(md.from || ''), to = String(md.to || ''), aRoom = babylonRoomNodes.get(from), bRoom = babylonRoomNodes.get(to);
        if (!aRoom || !bRoom)
            continue;
        const aInfo = roomCenterAndTop(aRoom), bInfo = roomCenterAndTop(bRoom), a = aInfo.center, b = bInfo.center, floorDistance = Math.max(1, Number(aInfo.md.floor_distance || bInfo.md.floor_distance || 48)), segments = 16, apex = Math.max(a.y, b.y) + floorDistance * .75, mid = a.add(b).scale(.5), control = new BABYLON.Vector3(mid.x, apex, mid.z), path = [];
        for (let i = 0; i <= segments; i++) {
            const t = i / segments, u = 1 - t;
            path.push(a.scale(u * u).add(control.scale(2 * u * t)).add(b.scale(t * t)));
        } /* Arc connections are shaded tube geometry rather than screen-thin lines, so they remain readable against the enclosure walls.  Babylon updates the existing updatable tube in-place while floor spacing animates. */
        BABYLON.MeshBuilder.CreateTube(node.name, { path, instance: node, radius: Math.max(.08, Number(md.arc_radius) || .35), tessellation: 10, cap: BABYLON.Mesh.CAP_ALL }, babylonScene);
        babylonConnectionPaths.set(connectionKey(from, to), path);
        babylonConnectionPaths.set(connectionKey(to, from), [...path].reverse());
    }
}
/**
 * Apply map layer spacing frame without mutating authoritative solver data.
 */
function applyMapLayerSpacingFrame(factor) {
    mapLayerSpacingFactor = Number(factor);
    for (const rec of babylonLayerNodes) {
        const md = rec.md || {};
        if (md.type === 'connection' || ['agent_floor', 'agent_wall', 'agent_ceiling'].includes(String(md.type || '')))
            continue;
        const layer = mapNodeLayer(md);
        if (layer === null || !rec.node || !rec.node.position)
            continue;
        if (!Number.isFinite(Number(rec.baseY)))
            rec.baseY = Number(rec.node.position.y) - mapLayerOffset(layer, mapLayerSpacingFactor); /* Layer spacing is a TRANSLATION between semantic floors.  An agent enclosure is local room geometry and must move rigidly with its floor; stretching wall height here made the first-person box grow/shrink in the wrong coordinate system. */
        rec.node.position.y = Number(rec.baseY) + mapLayerOffset(layer, mapLayerSpacingFactor);
    }
    positionMapAgentsForSpacing();
    refreshAnimatedMapArcConnections(); /* Imported room nodes and generated enclosure meshes do not necessarily share the same Babylon parent/local coordinate frame.  Re-anchor the followed enclosure AFTER every runtime spacing transform from the final rendered room platform, then move floor+walls+ceiling together in absolute world space. */
    syncCurrentAgentEnclosureToRuntime();
}
/**
 * Set map layer spacing factor and synchronize dependent presentation controls.
 */
function setMapLayerSpacingFactor(target, { animate = true, refit = true } = {}) {
    target = Math.max(.25, Math.min(1, Number(target) || 1));
    if (!babylonScene) {
        mapLayerSpacingFactor = target;
        return;
    }
    const start = Number(mapLayerSpacingFactor) || 1;
    if (Math.abs(start - target) < .001) { /* Even when spacing is unchanged, imported GLTF rooms may have moved since enclosure creation.  Runtime enclosure sync is not optional. */
        syncCurrentAgentEnclosureToRuntime();
        applyMapVisibility();
        return;
    }
    const token = ++mapLayerSpacingAnimationToken, started = performance.now(), duration = 620;
    /**
     * Local helper for frame within the enclosing viewer operation.
     */
    const frame = (now) => {
        if (token !== mapLayerSpacingAnimationToken)
            return; const raw = animate ? Math.min(1, (now - started) / duration) : 1, t = easeMapMode(raw); applyMapLayerSpacingFrame(start + (target - start) * t); if (raw < 1) {
                requestAnimationFrame(frame);
                return;
            } /* Arc geometry has already been deformed continuously with the rooms.  Rebuild once at the end so planks/cylinders and all cached movement paths match the final layout too. */ /* Arc geometry has already been deformed continuously with the rooms.  Rebuild once at the end so planks/cylinders and all cached movement paths match the final layout too. */ disposeDynamicMapConnections(); createMapConnectionScenery(); applyMapVisibility(); if (refit && mapViewMode !== 'agent') {
                const preset = cameraPresetForVisibleRooms({ sectionView: mapViewMode === 'floor', allLevels: mapLayerFilter === null });
                preset && animateOrbitCamera(preset, { duration: 320 });
            }
    };
    requestAnimationFrame(frame);
}
/**
 * Apply map floor scale frame without mutating authoritative solver data.
 */
function applyMapFloorScaleFrame(scale) {
    mapFloorScale = Math.max(0, Math.min(1, Number(scale) || 0));
    for (const rec of babylonLayerNodes) {
        if (String((rec.md || {}).type || '') !== 'section_floor' || !rec.node || !rec.node.scaling)
            continue;
        const base = rec.baseScaling || new BABYLON.Vector3(1, 1, 1);
        rec.node.scaling.set(base.x * mapFloorScale, base.y * mapFloorScale, base.z * mapFloorScale);
        if (mapFloorScale > .001)
            rec.node.setEnabled && rec.node.setEnabled(mapLayerFilter === null || mapNodeLayer(rec.md) === mapLayerFilter);
    }
    if (mapFloorScale <= .001)
        applyMapVisibility();
}
/**
 * Set map floor scale and synchronize dependent presentation controls.
 */
function setMapFloorScale(target, { animate = true } = {}) {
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
     */
    const frame = now => {
        if (token !== mapFloorAnimationToken)
            return; const raw = animate ? Math.min(1, (now - started) / duration) : 1, t = easeMapMode(raw); applyMapFloorScaleFrame(start + (target - start) * t); if (raw < 1)
            requestAnimationFrame(frame);
        else
            applyMapVisibility();
    };
    requestAnimationFrame(frame);
}
/**
 * Handle map agent record for this part of the Interactive Fiction viewer.
 */
function mapAgentRecord(name, st) {
    const key = String(name || '').toLowerCase();
    if (key === 'player') {
        const player = (st && st.player_session) || {};
        return { name: 'Player', room_id: player.current_room, room_name: player.current_location, inventory: player.inventory || [] };
    }
    if (key === 'agatha')
        return { name: 'Agatha', room_id: st && st.current_room, room_name: st && st.current_location };
    return ((st && st.specialists) || []).find(w => String((w && w.name) || '').toLowerCase() === key) || null;
}
/**
 * Handle agent eye position for this part of the Interactive Fiction viewer.
 */
function agentEyePosition(name, st) {
    const agent = mapAgentRecord(name, st), room = resolveMapAgentRoom(agent, st);
    if (!agent || !room)
        return null;
    room.computeWorldMatrix && room.computeWorldMatrix(true);
    const p = room.getAbsolutePosition(), top = platformTopWorld(room);
    return { agent, room, eye: new BABYLON.Vector3(p.x, top + 1.35, p.z) };
}
/**
 * Handle agent animated anchor for this part of the Interactive Fiction viewer.
 */
function agentAnimatedAnchor(name, st) {
    const key = String(name || '').toLowerCase();
    if (key === 'agatha' && babylonPlayer) {
        const p = babylonPlayer.getAbsolutePosition().clone();
        return { position: p, heading: agathaTravelHeading && agathaTravelHeading.clone ? agathaTravelHeading.clone() : null };
    }
    for (const [workerName, rec] of babylonSpecialists.entries()) {
        if (String(workerName).toLowerCase() !== key || !rec.mesh)
            continue;
        return { position: rec.mesh.getAbsolutePosition().clone(), heading: rec.heading && rec.heading.clone ? rec.heading.clone() : null };
    }
    const fallback = agentEyePosition(name, st);
    return fallback ? { position: fallback.eye.clone(), heading: null } : null;
}
/**
 * Ensure current agent enclosure exists and matches current runtime state.
 */
function ensureCurrentAgentEnclosure() {
    if (!babylonScene || !window.BABYLON || mapViewMode !== 'agent' || !mapAgentSolidFloorVisible || !mapAgentViewName || !lastLiveState)
        return null;
    const followed = mapAgentRecord(mapAgentViewName, lastLiveState), room = resolveMapAgentRoom(followed, lastLiveState);
    if (!room)
        return null;
    const md = gltfExtras(room), layer = mapNodeLayer(md), roomId = String(md.room_id || (followed && followed.room_id) || '');
    if (layer === null)
        return null;
    let hasFloor = false, hasWalls = 0, hasCeiling = false;
    for (const rec of babylonLayerNodes) {
        const rmd = rec.md || {};
        if (mapNodeLayer(rmd) !== layer)
            continue;
        const t = String(rmd.type || '');
        if (t === 'agent_floor')
            hasFloor = true;
        else if (t === 'agent_wall')
            hasWalls++;
        else if (t === 'agent_ceiling')
            hasCeiling = true;
    }
    if (mapAgentEnclosureLayer !== layer || !hasFloor || hasWalls !== 4 || !hasCeiling) {
        console.info('[if-agent-enclosure] rebuild', { agent: mapAgentViewName, fromLayer: mapAgentEnclosureLayer, toLayer: layer, room: roomId, hasFloor, hasWalls, hasCeiling });
        createAgentSolidFloors(layer);
        mapAgentEnclosureLayer = layer;
    }
    mapAgentEnclosureRoomId = roomId;
    return { followed, room, md, layer, roomId };
}
/**
 * Synchronize current agent enclosure to runtime with current UI/runtime state.
 */
function syncCurrentAgentEnclosureToRuntime() {
    const active = ensureCurrentAgentEnclosure();
    if (!active || !mapAgentEnclosureRoot)
        return false;
    const { room, md: roomMd, layer } = active;
    /* v461: the enclosure is ONE rigid transform.  Floors, walls and ceiling are
       children and are never independently translated after construction.  The
       followed room supplies only the active level's final world-space Y. */
    room.computeWorldMatrix && room.computeWorldMatrix(true);
    const walkY = platformTopWorld(room);
    if (!Number.isFinite(Number(walkY)))
        return false;
    const cell = Math.max(1, Number(roomMd.grid_cell_size || roomMd.grid_cell_width || roomMd.grid_cell_depth || 8)), plankBelowWalk = Math.max(.055, cell * .008), surfaceGap = .035, targetFloorTop = Number(walkY) - plankBelowWalk - surfaceGap;
    let floorRec = null, actualFloorTop = null;
    for (const rec of babylonLayerNodes) {
        const md = rec.md || {};
        if (md.type !== 'agent_floor' || mapNodeLayer(md) !== layer || !rec.node)
            continue;
        try {
            rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
            const b = rec.node.getHierarchyBoundingVectors && rec.node.getHierarchyBoundingVectors(true);
            if (b && Number.isFinite(Number(b.max.y))) {
                floorRec = rec;
                actualFloorTop = Number(b.max.y);
                break;
            }
        }
        catch (_err) { }
    }
    if (!floorRec || !Number.isFinite(actualFloorTop))
        return false;
    const dy = targetFloorTop - actualFloorTop;
    if (Math.abs(dy) < 1e-4)
        return false;
    try {
        mapAgentEnclosureRoot.computeWorldMatrix && mapAgentEnclosureRoot.computeWorldMatrix(true);
        const p = mapAgentEnclosureRoot.getAbsolutePosition().clone();
        p.y += dy;
        mapAgentEnclosureRoot.setAbsolutePosition(p);
        mapAgentEnclosureRoot.computeWorldMatrix && mapAgentEnclosureRoot.computeWorldMatrix(true);
    }
    catch (_err) {
        return false;
    }
    return true;
}
/**
 * Handle lock agent enclosure to floor for this part of the Interactive Fiction viewer.
 */
function lockAgentEnclosureToFloor(layer) {
    /* Compatibility name retained for callers, but v461 deliberately performs no
       corrective geometry.  The enclosure is rigidly parented.  This function is
       now an invariant checker so a future regression is visible instead of being
       hidden by another per-frame repair. */
    if (!babylonScene || !window.BABYLON)
        return false;
    let floorBounds = null, maxVerticalGap = 0, maxSideGap = 0, walls = 0;
    for (const rec of babylonLayerNodes) {
        const md = rec.md || {};
        if (md.type !== 'agent_floor' || mapNodeLayer(md) !== Number(layer) || !rec.node)
            continue;
        try {
            rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
            floorBounds = rec.node.getHierarchyBoundingVectors && rec.node.getHierarchyBoundingVectors(true);
        }
        catch (_err) { }
        if (floorBounds)
            break;
    }
    if (!floorBounds)
        return false;
    const top = Number(floorBounds.max.y), minX = Number(floorBounds.min.x), maxX = Number(floorBounds.max.x), minZ = Number(floorBounds.min.z), maxZ = Number(floorBounds.max.z);
    for (const rec of babylonLayerNodes) {
        const md = rec.md || {};
        if (md.type !== 'agent_wall' || mapNodeLayer(md) !== Number(layer) || !rec.node)
            continue;
        try {
            rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
            const b = rec.node.getHierarchyBoundingVectors && rec.node.getHierarchyBoundingVectors(true);
            if (!b)
                continue;
            walls++;
            maxVerticalGap = Math.max(maxVerticalGap, Math.abs(Number(b.min.y) - top));
            const side = String(md.side || '');
            if (side === 'north')
                maxSideGap = Math.max(maxSideGap, Math.abs(Number(b.min.z) - minZ));
            else if (side === 'south')
                maxSideGap = Math.max(maxSideGap, Math.abs(Number(b.max.z) - maxZ));
            else if (side === 'west')
                maxSideGap = Math.max(maxSideGap, Math.abs(Number(b.min.x) - minX));
            else if (side === 'east')
                maxSideGap = Math.max(maxSideGap, Math.abs(Number(b.max.x) - maxX));
        }
        catch (_err) { }
    }
    if (maxVerticalGap > .02 || maxSideGap > .06)
        console.warn('[if-agent-enclosure] rigid invariant mismatch', { layer, walls, maxVerticalGap, maxSideGap });
    return walls === 4;
}
/**
 * Handle agent enclosure bounds for this part of the Interactive Fiction viewer.
 */
function agentEnclosureBounds(name, st) {
    if (!mapAgentSolidFloorVisible || !babylonScene)
        return null;
    const followed = mapAgentRecord(name, st || {}), room = resolveMapAgentRoom(followed, st || {});
    if (!room)
        return null;
    const layer = mapNodeLayer(gltfExtras(room));
    if (layer === null)
        return null;
    let floorTop = null, floorBottom = null, floorMinX = null, floorMaxX = null, floorMinZ = null, floorMaxZ = null, ceilingBottom = null, ceilingTop = null, wallTop = null;
    for (const rec of babylonLayerNodes) {
        const md = rec.md || {};
        if (mapNodeLayer(md) !== layer || !rec.node)
            continue;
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
            }
            catch (_err) { }
        }
        if (md.type === 'agent_wall') {
            try {
                rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
                const b = rec.node.getHierarchyBoundingVectors ? rec.node.getHierarchyBoundingVectors(true) : null;
                if (b && Number.isFinite(b.max.y))
                    wallTop = wallTop === null ? b.max.y : Math.max(wallTop, b.max.y);
            }
            catch (_err) { }
        }
        if (md.type === 'agent_ceiling') {
            try {
                rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
                const b = rec.node.getHierarchyBoundingVectors ? rec.node.getHierarchyBoundingVectors(true) : null;
                if (b && Number.isFinite(b.min.y)) {
                    ceilingBottom = b.min.y;
                    ceilingTop = Number.isFinite(b.max.y) ? b.max.y : b.min.y;
                }
            }
            catch (_err) { }
        }
    } /* Prefer the explicit current-level ceiling.  The next higher solid slab is only a backward-compatible fallback. If this is the top mapped level, use the wall top as a closed virtual ceiling so orbit controls still cannot leave the room volume. */
    if (ceilingBottom === null)
        for (const rec of babylonLayerNodes) {
            const md = rec.md || {};
            if (md.type !== 'agent_floor' || !rec.node || mapNodeLayer(md) === layer)
                continue;
            try {
                rec.node.computeWorldMatrix && rec.node.computeWorldMatrix(true);
                const b = rec.node.getHierarchyBoundingVectors ? rec.node.getHierarchyBoundingVectors(true) : null;
                if (!b || !Number.isFinite(b.min.y) || floorTop === null || b.min.y <= floorTop)
                    continue;
                if (ceilingBottom === null || b.min.y < ceilingBottom) {
                    ceilingBottom = b.min.y;
                    ceilingTop = Number.isFinite(b.max.y) ? b.max.y : b.min.y;
                }
            }
            catch (_err) { }
        }
    if (ceilingBottom === null) {
        ceilingBottom = wallTop;
        ceilingTop = wallTop;
    }
    if (floorTop === null || ceilingBottom === null || ceilingBottom <= floorTop + .8)
        return null;
    return { layer, floorTop, floorBottom: floorBottom === null ? floorTop : floorBottom, floorMinX, floorMaxX, floorMinZ, floorMaxZ, ceilingBottom, ceilingTop: ceilingTop === null ? ceilingBottom : ceilingTop };
}
/**
 * Handle constrain drone pose to enclosure for this part of the Interactive Fiction viewer.
 */
function constrainDronePoseToEnclosure(name, st, pose) {
    if (!pose)
        return pose;
    const bounds = agentEnclosureBounds(name, st);
    if (!bounds)
        return pose;
    const clearance = .55, lo = bounds.floorTop + clearance, hi = Math.max(lo + .2, bounds.ceilingBottom - clearance);
    pose.position.y = Math.max(lo, Math.min(hi, pose.position.y)); /* Keep the drone physically inside the perimeter walls as well as between floor/ceiling.  Preserve the requested orbit bearing by shortening the eye-to-target vector before it reaches a wall instead of simply pinning X/Z onto the wall surface. */
    if ([bounds.floorMinX, bounds.floorMaxX, bounds.floorMinZ, bounds.floorMaxZ].every(Number.isFinite)) {
        const margin = .8, minX = bounds.floorMinX + margin, maxX = bounds.floorMaxX - margin, minZ = bounds.floorMinZ + margin, maxZ = bounds.floorMaxZ - margin, dx = pose.position.x - pose.target.x, dz = pose.position.z - pose.target.z;
        let scale = 1;
        if (dx > 0 && pose.target.x + dx > maxX)
            scale = Math.min(scale, (maxX - pose.target.x) / dx);
        else if (dx < 0 && pose.target.x + dx < minX)
            scale = Math.min(scale, (minX - pose.target.x) / dx);
        if (dz > 0 && pose.target.z + dz > maxZ)
            scale = Math.min(scale, (maxZ - pose.target.z) / dz);
        else if (dz < 0 && pose.target.z + dz < minZ)
            scale = Math.min(scale, (minZ - pose.target.z) / dz);
        scale = Math.max(.08, Math.min(1, Number.isFinite(scale) ? scale : 1));
        pose.position.x = pose.target.x + dx * scale;
        pose.position.z = pose.target.z + dz * scale;
    }
    return pose;
}
/**
 * Handle drone desired pose for this part of the Interactive Fiction viewer.
 */
function droneDesiredPose(name, st) {
    const rec = agentAnimatedAnchor(name, st);
    if (!rec)
        return null; /* Aim at the avatar itself, not a point above its head.  The default drone sits clearly above and behind the direction of travel, while mapDroneOrbitYaw is a persistent user-controlled offset around that moving frame. */
    const target = rec.position.add(new BABYLON.Vector3(0, .12, 0)), heading = rec.heading && rec.heading.lengthSquared && rec.heading.lengthSquared() > .0001 ? Math.atan2(rec.heading.x, rec.heading.z) : 0, azimuth = heading + Math.PI + mapDroneOrbitYaw, h = Math.cos(mapDroneElevation) * mapDroneRadius, y = Math.sin(mapDroneElevation) * mapDroneRadius, position = target.add(new BABYLON.Vector3(Math.sin(azimuth) * h, y, Math.cos(azimuth) * h));
    return constrainDronePoseToEnclosure(name, st, { position, target });
}
/**
 * Handle bind drone pointer controls for this part of the Interactive Fiction viewer.
 */
function bindDronePointerControls() {
    if (mapDronePointerBound || !mapCanvas)
        return;
    mapDronePointerBound = true;
    mapCanvas.addEventListener('pointerdown', e => {
        if (mapViewMode !== 'agent' || e.button !== 0)
            return; e.preventDefault(); e.stopPropagation(); mapDroneDragging = true; mapDroneLastX = e.clientX; mapDroneLastY = e.clientY; try {
                mapCanvas.setPointerCapture(e.pointerId);
            }
        catch (_err) { }
    });
    mapCanvas.addEventListener('pointermove', e => {
        if (!mapDroneDragging || mapViewMode !== 'agent' || !babylonPovCamera)
            return; e.preventDefault(); const dx = e.clientX - mapDroneLastX, dy = e.clientY - mapDroneLastY; mapDroneLastX = e.clientX; mapDroneLastY = e.clientY; if (e.shiftKey) { /* Shift+drag moves the drone around the tracked avatar. */
                mapDroneOrbitYaw -= dx * .008;
                mapDroneElevation = Math.max(.22, Math.min(1.32, mapDroneElevation - dy * .006));
                mapDroneFreeLook = false;
            }
        else { /* Plain drag changes only the viewing direction; the drone keeps following from its current orbit position. */
            babylonPovCamera.rotation.y += dx * .0045; /* Preserve full downward visibility in free-look. Babylon's pitch convention uses positive X rotation to look downward here; clamp just short of vertical to avoid a singular flip. */
            babylonPovCamera.rotation.x = Math.max(-1.54, Math.min(1.54, babylonPovCamera.rotation.x + dy * .0045));
            mapDroneFreeLook = true;
        }
    });
    /**
     * Local helper for stop within the enclosing viewer operation.
     */
    const stop = e => {
        if (!mapDroneDragging)
            return; mapDroneDragging = false; try {
                mapCanvas.releasePointerCapture(e.pointerId);
            }
        catch (_err) { }
    };
    mapCanvas.addEventListener('pointerup', stop);
    mapCanvas.addEventListener('pointercancel', stop);
    mapCanvas.addEventListener('wheel', e => {
        if (mapViewMode !== 'agent')
            return; /* Wheel always changes orbit radius, Shift or no Shift. */ /* Wheel always changes orbit radius, Shift or no Shift. */ e.preventDefault(); e.stopPropagation(); mapDroneRadius = Math.max(2.5, Math.min(40, mapDroneRadius * Math.exp(e.deltaY * .0015))); mapDroneFreeLook = false;
    }, { passive: false });
}
/**
 * Ensure pov camera exists and matches current runtime state.
 */
function ensurePovCamera() {
    if (babylonPovCamera || !babylonScene)
        return babylonPovCamera; /* Camera-only player overlay: keep Babylon's normal mouse/touch look inputs.  Translation speed is zero because world position is supplied by the selected agent every frame. */
    babylonPovCamera = new BABYLON.UniversalCamera('player-follow-camera', BABYLON.Vector3.Zero(), babylonScene);
    babylonPovCamera.minZ = .05;
    babylonPovCamera.speed = 0;
    babylonPovCamera.angularSensibility = 1800;
    return babylonPovCamera;
}
/**
 * Handle enter agent pov for this part of the Interactive Fiction viewer.
 */
function enterAgentPov(name, { animate = true } = {}) {
    mapDroneOrbitYaw = 0;
    mapDroneElevation = .78;
    mapDroneRadius = Math.max(6, Math.min(14, mapDroneRadius || 9));
    const pose = droneDesiredPose(name, lastLiveState || {});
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
    mapCheckerboardsVisible = false; /* Agent view keeps the canonical layer spacing.  The earlier 0.5 correction belonged to checker-cell PHASE, not semantic-layer Y spacing; shrinking the layer transform moved the wrong coordinate system. */
    setMapLayerSpacingFactor(1, { animate, refit: false });
    setMapFloorScale(0, { animate });
    ensureCurrentAgentEnclosure();
    syncCurrentAgentEnclosureToRuntime();
    applyMapVisibility();
    const pov = ensurePovCamera(), sourceCamera = babylonScene.activeCamera || babylonCamera, startPos = sourceCamera && sourceCamera.position ? sourceCamera.position.clone() : pose.position.clone(), startTarget = sourceCamera && sourceCamera.getTarget ? sourceCamera.getTarget().clone() : pose.target.clone();
    try {
        sourceCamera && sourceCamera.detachControl && sourceCamera.detachControl(mapCanvas);
    }
    catch (_err) { }
    pov.position.copyFrom(startPos);
    pov.setTarget(startTarget);
    babylonScene.activeCamera = pov;
    const token = ++mapCameraAnimationToken, started = performance.now(), duration = animate ? 700 : 1;
    /**
     * Local helper for frame within the enclosing viewer operation.
     */
    const frame = now => {
        if (token !== mapCameraAnimationToken || mapViewMode !== 'agent' || mapAgentViewName !== name)
            return; const livePose = droneDesiredPose(name, lastLiveState || {}) || pose, raw = Math.min(1, (now - started) / duration), t = easeMapMode(raw); pov.position.copyFrom(BABYLON.Vector3.Lerp(startPos, livePose.position, t)); pov.setTarget(BABYLON.Vector3.Lerp(startTarget, livePose.target, t)); if (raw < 1)
            requestAnimationFrame(frame);
        else {
            mapDroneLastFollowTime = performance.now();
            syncMapControls();
        }
    };
    requestAnimationFrame(frame);
    setLiveIndicator(`Map drone: ${name} · drag=look · Shift+drag=orbit · wheel=radius`);
}
/**
 * Handle player camera anchor for this part of the Interactive Fiction viewer.
 */
function playerCameraAnchor(name, st) {
    const rec = agentAnimatedAnchor(name, st);
    if (!rec || !rec.position)
        return null;
    const agent = mapAgentRecord(name, st) || {}, room = resolveMapAgentRoom(agent, st), md = room ? gltfExtras(room) : {}, eyeLift = Math.max(.75, Number(md.player_height || 3) * .72);
    return { eye: rec.position.add(new BABYLON.Vector3(0, eyeLift, 0)), heading: rec.heading && rec.heading.clone ? rec.heading.clone() : null };
}
/**
 * Handle enter player camera overlay for this part of the Interactive Fiction viewer.
 */
function enterPlayerCameraOverlay(name, { animate = true } = {}) {
    if (!babylonScene || !window.BABYLON)
        return;
    const anchor = playerCameraAnchor(name, lastLiveState || {});
    if (!anchor) {
        setLiveIndicator(`Player camera: ${name} position unavailable`);
        return;
    }
    mapAgentViewName = name;
    mapDroneFollowName = name;
    hidePlayerCameraSelf(name);
    const pov = ensurePovCamera(), source = babylonScene.activeCamera || babylonCamera, startPos = source && source.position ? source.position.clone() : anchor.eye.clone();
    try {
        source && source.detachControl && source.detachControl(mapCanvas);
    }
    catch (_err) { }
    pov.position.copyFrom(startPos);
    if (anchor.heading && anchor.heading.lengthSquared() > .0001)
        pov.setTarget(anchor.eye.add(anchor.heading));
    else if (source && source.getTarget)
        pov.setTarget(source.getTarget().clone());
    else
        pov.setTarget(anchor.eye.add(new BABYLON.Vector3(0, 0, 1)));
    babylonScene.activeCamera = pov;
    try {
        pov.attachControl && pov.attachControl(mapCanvas, true);
    }
    catch (_err) { }
    const token = ++mapCameraAnimationToken, started = performance.now(), duration = animate ? 450 : 1;
    /**
     * Local helper for frame within the enclosing viewer operation.
     */
    const frame = now => {
        if (token !== mapCameraAnimationToken || mapAgentViewName !== name || babylonScene.activeCamera !== pov)
            return; const live = playerCameraAnchor(name, lastLiveState || {}) || anchor, raw = Math.min(1, (now - started) / duration), t = easeMapMode(raw); pov.position.copyFrom(BABYLON.Vector3.Lerp(startPos, live.eye, t)); if (raw < 1)
            requestAnimationFrame(frame);
        else
            syncMapControls();
    };
    requestAnimationFrame(frame);
    setLiveIndicator(`Player camera: ${name} · drag to look while moving`);
}
/**
 * Update drone camera follow from the latest published solver state.
 */
function updateDroneCameraFollow() {
    if (!babylonPovCamera || !babylonScene || babylonScene.activeCamera !== babylonPovCamera || !mapAgentViewName)
        return;
    hidePlayerCameraSelf(mapAgentViewName);
    const anchor = playerCameraAnchor(mapAgentViewName, lastLiveState || {});
    if (anchor)
        babylonPovCamera.position.copyFrom(anchor.eye);
}
/**
 * Update agent pov camera from the latest published solver state.
 */
function updateAgentPovCamera(st) {
}
/**
 * Set map view mode and synchronize dependent presentation controls.
 */
function setMapViewMode(mode, { showConnections = false, animate = true } = {}) {
    if (showConnections)
        mapConnectionsVisible = true;
    if (mode === 'chess') {
        mapAgentViewName = '';
        mapDroneFollowName = '';
        mapViewMode = 'chess';
        mapLayerFilter = null;
        mapCheckerboardsVisible = true;
        activateOrbitCamera();
        setMapLayerSpacingFactor(1, { animate, refit: false });
        setMapFloorScale(1, { animate });
        applyMapVisibility();
        const preset = cameraPresetForVisibleRooms({ allLevels: true });
        preset && animateOrbitCamera(preset, { duration: animate ? 620 : 1 });
        setLiveIndicator('Map: 3D Chess');
    }
    else if (mode === 'diagram') {
        mapAgentViewName = '';
        mapDroneFollowName = '';
        mapViewMode = 'diagram';
        mapLayerFilter = null;
        mapCheckerboardsVisible = false;
        activateOrbitCamera();
        setMapLayerSpacingFactor(1, { animate, refit: false });
        setMapFloorScale(0, { animate });
        applyMapVisibility();
        const preset = cameraPresetForVisibleRooms({ allLevels: true });
        preset && animateOrbitCamera(preset, { duration: animate ? 620 : 1 });
        setLiveIndicator('Map: 3D Diagram');
    }
    else if (mode === 'floor') {
        return;
    }
    else { /* Selected-player buttons are camera-only.  They do not change the current map mode or call any geometry/material/visibility/spacing code. */
        enterPlayerCameraOverlay(mode, { animate });
    }
    syncMapControls();
}

/**
 * Handle gltf extras for this part of the Interactive Fiction viewer.
 */
function gltfExtras(n) {
    return (n && n.metadata && n.metadata.gltf && n.metadata.gltf.extras) || ((n && n.metadata) || {});
}
/**
 * Handle metadata owner for this part of the Interactive Fiction viewer.
 */
function metadataOwner(n) {
    let cur = n, best = null;
    while (cur) {
        const md = gltfExtras(cur);
        if (md && md.type)
            best = cur;
        cur = cur.parent;
    }
    return best || n;
}
/**
 * Handle platform top world for this part of the Interactive Fiction viewer.
 */
function platformTopWorld(room) {
    try {
        const bounds = room.getHierarchyBoundingVectors(true);
        if (bounds && Number.isFinite(bounds.max.y))
            return bounds.max.y;
    }
    catch (_err) { }
    room.computeWorldMatrix && room.computeWorldMatrix(true);
    return room.getAbsolutePosition().y + Number(gltfExtras(room).platform_top_y || 0);
}
/**
 * Ensure agatha room indicator exists and matches current runtime state.
 */
function ensureAgathaRoomIndicator() {
    if (!babylonScene || !window.BABYLON)
        return;
    if (!babylonAgathaLabel) {
        const plane = BABYLON.MeshBuilder.CreatePlane('agent-label:Agatha', { width: 5.6, height: 1.05, sideOrientation: BABYLON.Mesh.FRONTSIDE }, babylonScene);
        plane.billboardMode = BABYLON.Mesh.BILLBOARDMODE_ALL;
        plane.renderingGroupId = 3;
        plane.isPickable = false;
        plane.alwaysSelectAsActiveMesh = true;
        plane.visibility = 1;
        const tex = new BABYLON.DynamicTexture('agent-label-texture:Agatha', { width: 768, height: 144 }, babylonScene, false);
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
        plane.metadata = { type: 'player_room_label' };
        babylonAgathaLabel = plane;
    }
}
/**
 * Update agatha room indicator from the latest published solver state.
 */
function updateAgathaRoomIndicator(room) {
    if (!room)
        return;
    ensureAgathaRoomIndicator();
    room.computeWorldMatrix && room.computeWorldMatrix(true);
    const p = room.getAbsolutePosition(), top = platformTopWorld(room);
    babylonAgathaLabel.setAbsolutePosition(new BABYLON.Vector3(p.x, top + 1.78, p.z));
}


const mapSectionPalette = ['#2563eb', '#7c3aed', '#d97706', '#16a34a', '#dc2626', '#0891b2', '#db2777', '#4f46e5', '#65a30d'];
/**
 * Handle map section color for this part of the Interactive Fiction viewer.
 */
function mapSectionColor(layer) {
    const ordinal = Math.max(0, mapLayerLevels.indexOf(Number(layer)));
    return mapSectionPalette[ordinal % mapSectionPalette.length];
}
/* One authoritative walk-plane reference per semantic floor.  The imported room
   platform itself is the gameplay/presentation surface that agents stand on;
   do not derive enclosure height from section-floor transforms or from connector
   meshes that may intentionally carry their own visual offsets. */
/**
 * Handle layer walk plane y for this part of the Interactive Fiction viewer.
 */
function layerWalkPlaneY(layer) {
    const ys = [];
    for (const room of babylonRoomNodes.values()) {
        const md = gltfExtras(room);
        if (mapNodeLayer(md) !== Number(layer))
            continue;
        const y = platformTopWorld(room);
        if (Number.isFinite(Number(y)))
            ys.push(Number(y));
    }
    if (!ys.length)
        return null;
    ys.sort((a, b) => a - b);
    return ys[Math.floor(ys.length / 2)];
}
/**
 * Create section scenery for the current 3D presentation.
 */
function createSectionScenery() {
    if (!babylonScene || !window.BABYLON || !mapLayerLevels.length)
        return;
    const levelRooms = new Map();
    for (const room of babylonRoomNodes.values()) {
        const md = gltfExtras(room), layer = mapNodeLayer(md);
        if (layer === null)
            continue;
        const arr = levelRooms.get(layer) || [];
        arr.push(room);
        levelRooms.set(layer, arr);
    }
    const height = .42;
    /**
     * Local helper for hex rgb within the enclosing viewer operation.
     */
    const hexRgb = (hex) => { const h = String(hex).replace('#', ''); const n = parseInt(h, 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; };
    /* Build every semantic level from the ROOM-CENTER lattice, not from room AABB
       midpoints.  An AABB can produce an attractive square while shifting checker
       phase by half a cell, which puts room/tube centers on checker boundaries.
    
       Pick a real room center as the origin, quantize every room to integer lattice
       coordinates, then choose whole-cell integer bounds around those coordinates.
       Therefore every room center -- and every inter-floor tube endpoint derived
       from that room center -- is mathematically at the center of one checker cell.
       Each layer is solved independently, so a sparse green/orange/purple level
       cannot inherit the red level's footprint or phase. */
    let builtFloors = 0;
    for (const layer of mapLayerLevels) {
        const rooms = levelRooms.get(layer) || [];
        if (!rooms.length)
            continue;
        const samples = [];
        let levelY = 0, yCount = 0;
        for (const room of rooms) {
            room.computeWorldMatrix && room.computeWorldMatrix(true);
            const p = room.getAbsolutePosition(), md = gltfExtras(room);
            const cw = Math.max(1, Number(md.grid_cell_size || md.grid_cell_width || md.grid_cell_depth || 8));
            if (Number.isFinite(p.x) && Number.isFinite(p.z))
                samples.push({ room, p, cw });
            if (Number.isFinite(p.y)) {
                levelY += p.y;
                yCount++;
            }
        }
        if (!samples.length || !yCount)
            continue;
        levelY /= yCount;
        /* Metadata is generated from the same layout that placed room centers.  Use
           the median per-room cell size so one malformed room cannot resize a layer. */
        const cellCandidates = samples.map(v => v.cw).sort((a, b) => a - b), cellSize = Math.max(1, cellCandidates[Math.floor(cellCandidates.length / 2)] || 8);
        const anchor = samples[0].p, coords = [];
        let maxResidual = 0;
        for (const sample of samples) {
            const ix = Math.round((sample.p.x - anchor.x) / cellSize), iz = Math.round((sample.p.z - anchor.z) / cellSize);
            const expectedX = anchor.x + ix * cellSize, expectedZ = anchor.z + iz * cellSize;
            maxResidual = Math.max(maxResidual, Math.abs(sample.p.x - expectedX), Math.abs(sample.p.z - expectedZ));
            coords.push({ ix, iz });
        }
        let minIx = Math.min(...coords.map(c => c.ix)), maxIx = Math.max(...coords.map(c => c.ix)), minIz = Math.min(...coords.map(c => c.iz)), maxIz = Math.max(...coords.map(c => c.iz));
        const marginCells = 1;
        minIx -= marginCells;
        maxIx += marginCells;
        minIz -= marginCells;
        maxIz += marginCells;
        const nx = maxIx - minIx + 1, nz = maxIz - minIz + 1, sideCells = Math.max(3, nx, nz);
        /* Expand the shorter axis only by WHOLE cells.  Even cell counts are fine:
           the board center may lie between cells, but all integer lattice locations
           remain cell centers because its edges stay at index +/- 1/2. */
        let extra = sideCells - nx;
        minIx -= Math.floor(extra / 2);
        maxIx += Math.ceil(extra / 2);
        extra = sideCells - nz;
        minIz -= Math.floor(extra / 2);
        maxIz += Math.ceil(extra / 2);
        /* minIx/maxIx are ROOM-CENTER indices.  Because sideCells=max-min+1,
           center = midpoint(min,max) makes the board edges land at index +/- 1/2.
           Therefore the room lattice is already at checker CELL CENTERS.  Do NOT
           add another half-cell translation here: that moves every room/tube onto
           a checker boundary. */
        const checkerPhaseShift = 0, centerX = anchor.x + ((minIx + maxIx) * .5) * cellSize, centerZ = anchor.z + ((minIz + maxIz) * .5) * cellSize;
        const cols = sideCells, rows = sideCells, floorW = sideCells * cellSize, floorD = floorW;
        const hex = mapSectionColor(layer), [rr, gg, bb] = hexRgb(hex);
        const texW = Math.min(2048, Math.max(128, cols * 72)), texH = Math.min(2048, Math.max(128, rows * 72));
        const tex = new BABYLON.DynamicTexture(`section-grid-texture:${layer}`, { width: texW, height: texH }, babylonScene, false);
        const ctx = tex.getContext(), tw = texW / cols, th = texH / rows;
        ctx.clearRect(0, 0, texW, texH);
        for (let z = 0; z < rows; z++)
            for (let x = 0; x < cols; x++) {
                const alpha = ((x + z) & 1) ? 0.56 : 0.68;
                ctx.fillStyle = `rgba(${rr},${gg},${bb},${alpha})`;
                ctx.fillRect(x * tw, z * th, Math.ceil(tw) + 1, Math.ceil(th) + 1);
            }
        tex.hasAlpha = true;
        tex.update(false);
        /* Level-mode checker: preserve the same cell phase but encode the checker in
           RGB brightness rather than transparency.  The presentation switch can then
           make the entire selected board 90% opaque without erasing the checker. */
        const selectedTex = new BABYLON.DynamicTexture(`section-grid-selected-texture:${layer}`, { width: texW, height: texH }, babylonScene, false), selectedCtx = selectedTex.getContext();
        selectedCtx.clearRect(0, 0, texW, texH);
        for (let z = 0; z < rows; z++)
            for (let x = 0; x < cols; x++) {
                const k = ((x + z) & 1) ? 0.70 : 1.00, cr = Math.max(0, Math.min(255, Math.round(rr * k))), cg = Math.max(0, Math.min(255, Math.round(gg * k))), cb = Math.max(0, Math.min(255, Math.round(bb * k)));
                selectedCtx.fillStyle = `rgb(${cr},${cg},${cb})`;
                selectedCtx.fillRect(x * tw, z * th, Math.ceil(tw) + 1, Math.ceil(th) + 1);
            }
        selectedTex.hasAlpha = false;
        selectedTex.update(false);
        const mat = new BABYLON.StandardMaterial(`section-floor-material:${layer}`, babylonScene);
        mat.diffuseTexture = tex;
        mat.opacityTexture = tex;
        mat.useAlphaFromDiffuseTexture = true;
        mat.diffuseColor = BABYLON.Color3.White();
        mat.emissiveColor = BABYLON.Color3.FromHexString(hex).scale(.04);
        mat.specularColor = BABYLON.Color3.Black();
        mat.specularPower = 1;
        mat.backFaceCulling = false;
        mat.disableDepthWrite = false;
        const visualLift = rooms.reduce((m, r) => Math.max(m, Number(gltfExtras(r).visual_lift || 0)), 0);
        const floor = BABYLON.MeshBuilder.CreateBox(`section-floor:${layer}`, { width: floorW, height, depth: floorD }, babylonScene);
        floor.position = new BABYLON.Vector3(centerX, levelY - visualLift - height * .62, centerZ);
        floor.material = mat;
        floor.renderingGroupId = 0;
        floor.isPickable = false;
        floor.metadata = { type: 'section_floor', layer, section_floor_texture: tex, section_floor_selected_texture: selectedTex, floor_width: floorW, floor_depth: floorD, grid_columns: cols, grid_rows: rows, grid_cell_width: cellSize, grid_cell_depth: cellSize, grid_cell_size: cellSize, grid_aspect: 'square', grid_ratio: 1.0, margin_cells: marginCells, lattice_anchor_x: anchor.x, lattice_anchor_z: anchor.z, lattice_min_x: minIx, lattice_max_x: maxIx, lattice_min_z: minIz, lattice_max_z: maxIz, lattice_residual: maxResidual, checker_phase_shift: checkerPhaseShift, visual_lift: visualLift };
        babylonLayerNodes.push(registerMapLayerNode(floor, floor.metadata));
        builtFloors++;
        /* Diagnostic invariant: room centers must resolve to n+0.5 cells from the
           board's minimum edge.  phaseResidual ~= 0 means exact cell-center phase. */
        const boardMinX = centerX - floorW * .5, boardMinZ = centerZ - floorD * .5;
        let phaseResidual = 0;
        for (const sample of samples) {
            const fx = (sample.p.x - boardMinX) / cellSize - .5, fz = (sample.p.z - boardMinZ) / cellSize - .5;
            phaseResidual = Math.max(phaseResidual, Math.abs(fx - Math.round(fx)), Math.abs(fz - Math.round(fz)));
        }
        console.info('[if-floor-lattice]', { layer, rooms: samples.length, cellSize, checkerPhaseShift, centerX, centerZ, sideCells, maxResidual, phaseResidual });
    }
    if (builtFloors !== levelRooms.size)
        console.warn('[if-floor-lattice] floor count mismatch', { builtFloors, semanticLevels: levelRooms.size, mapLayerLevels: [...mapLayerLevels] });
}

/**
 * Create agent solid floors for the current 3D presentation.
 */
function createAgentSolidFloors(onlyLayer = null) {
    if (!babylonScene || !window.BABYLON)
        return;
    /* Agent/drone mode is a real enclosed volume, independent of the transparent
       checkerboard navigation floors.  Each level gets an opaque slab plus four
       opaque perimeter walls.  Blue inter-floor tubes punch circular openings
       through every slab that they cross.  Wall color is a vertical gradient
       derived from the exact checkerboard color for that level. */
    const enclosureTypes = new Set(['agent_floor', 'agent_wall', 'agent_ceiling']), old = [];
    for (const rec of babylonLayerNodes) {
        if (enclosureTypes.has(String((rec.md || {}).type || '')))
            old.push(rec.node);
    }
    for (const node of old) {
        try {
            node && node.dispose && node.dispose(false, true);
        }
        catch (_err) { }
    }
    babylonLayerNodes = babylonLayerNodes.filter(rec => !enclosureTypes.has(String((rec.md || {}).type || '')));
    if (mapAgentEnclosureRoot) {
        try {
            mapAgentEnclosureRoot.dispose && mapAgentEnclosureRoot.dispose(false);
        }
        catch (_err) { }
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
        const md = gltfExtras(raw), fromLayer = Number(md.from_layer), toLayer = Number(md.to_layer);
        if (!Number.isFinite(fromLayer) || !Number.isFinite(toLayer) || fromLayer === toLayer)
            continue;
        const aRoom = babylonRoomNodes.get(String(md.from || '')), bRoom = babylonRoomNodes.get(String(md.to || ''));
        if (!aRoom || !bRoom)
            continue;
        const a = roomCenterAndTop(aRoom).center, b = roomCenterAndTop(bRoom).center, cell = Math.max(1, Number(gltfExtras(aRoom).grid_cell_size || gltfExtras(aRoom).grid_cell_width || gltfExtras(bRoom).grid_cell_size || gltfExtras(bRoom).grid_cell_width || 8));
        tubeSegments.push({ a, b, radius: Math.max(.9, cell * .14) });
    }
    const floorRecords = [];
    for (const layer of targetLayers) {
        const rooms = [...babylonRoomNodes.values()].filter(room => mapNodeLayer(gltfExtras(room)) === Number(layer));
        if (!rooms.length) {
            console.warn('[if-agent-enclosure] no rooms for layer', { layer });
            continue;
        }
        const samples = [];
        for (const room of rooms) {
            try {
                room.computeWorldMatrix && room.computeWorldMatrix(true);
                const p = room.getAbsolutePosition();
                if (!p || ![p.x, p.y, p.z].every(Number.isFinite))
                    continue;
                const rmd = gltfExtras(room), cell = Math.max(1, Number(rmd.grid_cell_size || rmd.grid_cell_width || rmd.grid_cell_depth || 8));
                samples.push({ room, p: p.clone(), md: rmd, cell });
            }
            catch (_err) { }
        }
        if (!samples.length)
            continue;
        const cells = samples.map(v => v.cell).sort((a, b) => a - b), cellSize = Math.max(1, cells[Math.floor(cells.length / 2)] || 8), anchor = samples[0].p;
        const coords = [];
        let maxResidual = 0;
        for (const sample of samples) {
            const ix = Math.round((sample.p.x - anchor.x) / cellSize), iz = Math.round((sample.p.z - anchor.z) / cellSize), ex = anchor.x + ix * cellSize, ez = anchor.z + iz * cellSize;
            maxResidual = Math.max(maxResidual, Math.abs(sample.p.x - ex), Math.abs(sample.p.z - ez));
            coords.push({ ix, iz });
        }
        let minIx = Math.min(...coords.map(c => c.ix)), maxIx = Math.max(...coords.map(c => c.ix)), minIz = Math.min(...coords.map(c => c.iz)), maxIz = Math.max(...coords.map(c => c.iz));
        const marginCells = 1;
        minIx -= marginCells;
        maxIx += marginCells;
        minIz -= marginCells;
        maxIz += marginCells;
        const nx = maxIx - minIx + 1, nz = maxIz - minIz + 1, sideCells = Math.max(3, nx, nz);
        let extra = sideCells - nx;
        minIx -= Math.floor(extra / 2);
        maxIx += Math.ceil(extra / 2);
        extra = sideCells - nz;
        minIz -= Math.floor(extra / 2);
        maxIz += Math.ceil(extra / 2);
        const centerX = anchor.x + ((minIx + maxIx) * .5) * cellSize, centerZ = anchor.z + ((minIz + maxIz) * .5) * cellSize, width = sideCells * cellSize, depth = width;
        const walkValues = samples.map(v => platformTopWorld(v.room)).filter(Number.isFinite), walkPlaneY = walkValues.length ? walkValues.reduce((a, b) => a + b, 0) / walkValues.length : anchor.y;
        const height = Math.max(.32, Math.min(.72, cellSize * .06)), plankBelowWalk = Math.max(.055, cellSize * .008), surfaceGap = .035, plankReferenceY = walkPlaneY - plankBelowWalk, desiredFloorTop = plankReferenceY - surfaceGap, desiredFloorCenterY = desiredFloorTop - height * .5;
        const md = { type: 'agent_floor_source', layer, floor_width: width, floor_depth: depth, grid_columns: sideCells, grid_rows: sideCells, grid_cell_width: cellSize, grid_cell_depth: cellSize, grid_cell_size: cellSize, margin_cells: marginCells, lattice_anchor_x: anchor.x, lattice_anchor_z: anchor.z, lattice_min_x: minIx, lattice_max_x: maxIx, lattice_min_z: minIz, lattice_max_z: maxIz, lattice_residual: maxResidual };
        const center = new BABYLON.Vector3(centerX, desiredFloorCenterY, centerZ);
        floorRecords.push({ rec: null, src: null, md, layer, center, width, depth, height, walkPlaneY, plankBelowWalk, plankReferenceY, surfaceGap, desiredFloorTop, desiredFloorCenterY });
        const boardMinX = centerX - width * .5, boardMinZ = centerZ - depth * .5;
        let phaseResidual = 0;
        for (const sample of samples) {
            const fx = (sample.p.x - boardMinX) / cellSize - .5, fz = (sample.p.z - boardMinZ) / cellSize - .5;
            phaseResidual = Math.max(phaseResidual, Math.abs(fx - Math.round(fx)), Math.abs(fz - Math.round(fz)));
        }
        console.info('[if-agent-enclosure] direct room lattice', { layer, rooms: samples.length, cellSize, centerX, centerZ, sideCells, maxResidual, phaseResidual, width, depth });
    }
    /**
     * Local helper for hex rgb within the enclosing viewer operation.
     */
    const hexRgb = (hex) => {
        let h = String(hex || '#64748b').replace('#', ''); if (h.length === 3)
            h = h.split('').map(c => c + c).join(''); const n = parseInt(h, 16) || 0x64748b; return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
    };
    /* The enclosed agent floor uses an OPAQUE checker texture on the slab's own
       material.  There is no second checker mesh in agent mode, so this cannot
       reintroduce the coplanar floor/checker Z fighting that the old presentation
       had.  Use the same grid dimensions and level color as the navigation board. */
    /**
     * Local helper for opaque floor checker texture within the enclosing viewer operation.
     */
    const opaqueFloorCheckerTexture = (layer, md, hex) => {
        const cols = Math.max(1, Number(md.grid_columns || 1)), rows = Math.max(1, Number(md.grid_rows || cols)), [r, g, b] = hexRgb(hex), texW = Math.min(2048, Math.max(128, cols * 72)), texH = Math.min(2048, Math.max(128, rows * 72)), tex = new BABYLON.DynamicTexture(`agent-floor-checker:${layer}`, { width: texW, height: texH }, babylonScene, false), ctx = tex.getContext(), tw = texW / cols, th = texH / rows; ctx.clearRect(0, 0, texW, texH); for (let z = 0; z < rows; z++)
            for (let x = 0; x < cols; x++) {
                const k = ((x + z) & 1) ? 0.72 : 1.02, rr = Math.max(0, Math.min(255, Math.round(r * k))), gg = Math.max(0, Math.min(255, Math.round(g * k))), bb = Math.max(0, Math.min(255, Math.round(b * k)));
                ctx.fillStyle = `rgb(${rr},${gg},${bb})`;
                ctx.fillRect(x * tw, z * th, Math.ceil(tw) + 1, Math.ceil(th) + 1);
            } tex.hasAlpha = false; tex.update(false); return tex;
    };
    /**
     * Local helper for wall material within the enclosing viewer operation.
     */
    const wallMaterial = (layer, hex) => { const [r, g, b] = hexRgb(hex), tex = new BABYLON.DynamicTexture(`agent-wall-gradient:${layer}`, { width: 64, height: 512 }, babylonScene, false), ctx = tex.getContext(), grad = ctx.createLinearGradient(0, 0, 0, 512); /* Keep the wall visibly within its level-color family from ceiling to floor.  The old bottom stop was only 46% brightness and StandardMaterial lighting darkened it a second time, producing the apparent black lower half. */ /* Keep the wall visibly within its level-color family from ceiling to floor.  The old bottom stop was only 46% brightness and StandardMaterial lighting darkened it a second time, producing the apparent black lower half. */ grad.addColorStop(0, `rgb(${Math.min(255, Math.round(r * 1.20 + 14))},${Math.min(255, Math.round(g * 1.20 + 14))},${Math.min(255, Math.round(b * 1.20 + 14))})`); grad.addColorStop(.50, `rgb(${r},${g},${b})`); grad.addColorStop(1, `rgb(${Math.round(r * .72)},${Math.round(g * .72)},${Math.round(b * .72)})`); ctx.fillStyle = grad; ctx.fillRect(0, 0, 64, 512); tex.hasAlpha = false; tex.update(false); const mat = new BABYLON.StandardMaterial(`agent-wall-material:${layer}`, babylonScene); mat.diffuseTexture = tex; /* Use the same texture as a modest emissive contribution so interior wall readability does not depend on whether a two-sided face normal points toward the hemispheric light.  Diffuse lighting still supplies shape; emissive texture preserves the gradient/color instead of letting the lower half collapse to black. */ /* Use the same texture as a modest emissive contribution so interior wall readability does not depend on whether a two-sided face normal points toward the hemispheric light.  Diffuse lighting still supplies shape; emissive texture preserves the gradient/color instead of letting the lower half collapse to black. */ mat.emissiveTexture = tex; mat.emissiveColor = new BABYLON.Color3(.34, .34, .34); mat.specularColor = new BABYLON.Color3(.04, .04, .04); mat.backFaceCulling = false; mat.twoSidedLighting = true; mat.disableDepthWrite = false; mat.forceDepthWrite = true; mat.alpha = 1; mat.transparencyMode = BABYLON.Material.MATERIAL_OPAQUE; return mat; };
    for (const info of floorRecords) {
        const { layer, center, width, depth, height, surfaceGap, desiredFloorCenterY } = info;
        /* One transform owns the complete active enclosure.  Children are authored
           in world space once, parented while preserving that world transform, and
           thereafter move only through this root. */
        const enclosureRoot = new BABYLON.TransformNode(`agent-enclosure-root:${layer}`, babylonScene);
        enclosureRoot.position.copyFrom(center);
        enclosureRoot.metadata = { type: 'agent_enclosure_root', layer };
        mapAgentEnclosureRoot = enclosureRoot;
        /* Horizontal depth order in agent mode is explicit:
             opaque checker floor top < small air gap < navigation plank.
           The enclosure moves to the rendered navigation plane; canonical gameplay
           room/object/agent coordinates remain untouched. */
        const surfaceSeparation = surfaceGap, floorCenter = center.clone();
        floorCenter.y = desiredFloorCenterY;
        const base = BABYLON.MeshBuilder.CreateBox(`agent-solid-floor-base:${layer}`, { width, height, depth }, babylonScene);
        base.position.copyFrom(floorCenter);
        base.computeWorldMatrix(true);
        let mesh = base, usedCsg = false;
        if (BABYLON.CSG && tubeSegments.length) {
            try {
                let csg = BABYLON.CSG.FromMesh(base);
                for (const seg of tubeSegments) {
                    const dy = seg.b.y - seg.a.y;
                    if (Math.abs(dy) < 1e-5)
                        continue;
                    /* Cut the opening COAXIALLY with the rendered blue inter-floor tube.
                       The old code punched a vertical cylinder through the slab at the
                       tube's slab-center intersection.  For a slanted tube that means
                       the visible beam enters/exits the slab at different X/Z positions,
                       so the hole could visibly miss after the enclosure was shifted.
                       Intersect the actual tube centerline with both slab faces, extend
                       the bore slightly beyond them, and orient the CSG cutter along that
                       exact segment.  Radius comes from the same cell-derived value as
                       createMapConnectionScenery(), so beam and opening share one source
                       of geometric truth. */
                    const floorBottom = floorCenter.y - height * .5, floorTop = floorCenter.y + height * .5;
                    let t0 = (floorBottom - seg.a.y) / dy, t1 = (floorTop - seg.a.y) / dy;
                    if (Math.max(t0, t1) < -.02 || Math.min(t0, t1) > 1.02)
                        continue;
                    t0 = Math.max(-.04, Math.min(1.04, t0));
                    t1 = Math.max(-.04, Math.min(1.04, t1));
                    /**
                     * Local helper for point at within the enclosing viewer operation.
                     */
                    const pointAt = t => new BABYLON.Vector3(seg.a.x + (seg.b.x - seg.a.x) * t, seg.a.y + dy * t, seg.a.z + (seg.b.z - seg.a.z) * t), p0 = pointAt(t0), p1 = pointAt(t1), mid = p0.add(p1).scale(.5);
                    if (Math.abs(mid.x - center.x) > width * .5 || Math.abs(mid.z - center.z) > depth * .5)
                        continue;
                    const axis = p1.subtract(p0), axisLen = axis.length();
                    if (axisLen < 1e-5)
                        continue;
                    const dir = axis.scale(1 / axisLen), overshoot = Math.max(.20, seg.radius * .22), ca = p0.subtract(dir.scale(overshoot)), cb = p1.add(dir.scale(overshoot)), delta = cb.subtract(ca), cutLen = delta.length();
                    const cutter = BABYLON.MeshBuilder.CreateCylinder(`agent-floor-hole:${layer}`, { height: cutLen, diameter: (seg.radius + .34) * 2, tessellation: 24 }, babylonScene);
                    cutter.position = ca.add(cb).scale(.5);
                    const cdir = delta.scale(1 / cutLen), up = BABYLON.Axis.Y, dot = Math.max(-1, Math.min(1, BABYLON.Vector3.Dot(up, cdir))), rotAxis = BABYLON.Vector3.Cross(up, cdir);
                    if (rotAxis.lengthSquared() < 1e-8)
                        cutter.rotationQuaternion = dot >= 0 ? BABYLON.Quaternion.Identity() : BABYLON.Quaternion.RotationAxis(BABYLON.Axis.X, Math.PI);
                    else {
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
                }
                else {
                    base.name = `agent-solid-floor:${layer}`;
                }
            }
            catch (err) {
                console.warn('agent solid floor CSG fallback', layer, err);
                mesh = base;
                mesh.name = `agent-solid-floor:${layer}`;
            }
        }
        else
            base.name = `agent-solid-floor:${layer}`;
        const floorHex = mapSectionColor(layer), mat = new BABYLON.StandardMaterial(`agent-solid-floor-material:${layer}`, babylonScene);
        mat.diffuseTexture = opaqueFloorCheckerTexture(layer, info.md, floorHex);
        mat.diffuseColor = BABYLON.Color3.White();
        mat.emissiveColor = BABYLON.Color3.FromHexString(floorHex).scale(.08);
        mat.specularColor = new BABYLON.Color3(.05, .05, .05); /* One authoritative opaque checkerboard floor surface: the checker lives in this material, not in a second coplanar mesh. */
        mat.backFaceCulling = false;
        mat.twoSidedLighting = true;
        mat.disableDepthWrite = false;
        mat.forceDepthWrite = true;
        mat.alpha = 1;
        mat.transparencyMode = BABYLON.Material.MATERIAL_OPAQUE;
        mesh.material = mat;
        mesh.renderingGroupId = 0;
        mesh.isPickable = false;
        mesh.metadata = { type: 'agent_floor', layer, floor_width: width, floor_depth: depth, floor_height: height, intended_center_x: center.x, intended_center_z: center.z, solid: true, tube_holes: true, depth_write: true, surface_separation: surfaceSeparation };
        mesh.setParent && mesh.setParent(enclosureRoot);
        babylonLayerNodes.push(registerMapLayerNode(mesh, mesh.metadata));
        mesh.setEnabled && mesh.setEnabled(mapViewMode === 'agent' && mapAgentSolidFloorVisible);
        /* Agent/drone mode is a rigid LOCAL enclosure.  Measure the actual world-space
           presentation already rendered on THIS layer and put the ceiling above it.
           Do not infer enclosure height from semantic floor spacing and do not use
           player_height as a proxy for the whole room presentation. */
        const currentFloorTop = floorCenter.y + height * .5, cellSize = Math.max(1, Number(info.md.grid_cell_size || info.md.grid_cell_width || 8));
        let contentTop = currentFloorTop;
        for (const rec2 of babylonLayerNodes) {
            const md2 = rec2.md || {}, type2 = String(md2.type || '');
            if (mapNodeLayer(md2) !== layer || !rec2.node || !['room', 'object', 'room_label'].includes(type2))
                continue;
            try {
                rec2.node.computeWorldMatrix && rec2.node.computeWorldMatrix(true);
                const bv = rec2.node.getHierarchyBoundingVectors && rec2.node.getHierarchyBoundingVectors(true);
                if (bv && Number.isFinite(Number(bv.max.y)))
                    contentTop = Math.max(contentTop, Number(bv.max.y));
                else {
                    const ap = rec2.node.getAbsolutePosition && rec2.node.getAbsolutePosition();
                    if (ap && Number.isFinite(Number(ap.y)))
                        contentTop = Math.max(contentTop, Number(ap.y));
                }
            }
            catch (_err) { }
        }
        const topMargin = Math.max(1.2, cellSize * .18), minimumHeight = Math.max(6.0, cellSize * 1.10), wallTop = Math.max(contentTop + topMargin, currentFloorTop + minimumHeight), wallHeight = wallTop - currentFloorTop, wallThickness = Math.max(.24, Math.min(1.0, Math.min(width, depth) * .012)), wallY = currentFloorTop + wallHeight * .5, wallMat = wallMaterial(layer, floorHex);
        const defs = [
            ['north', width, wallThickness, floorCenter.x, floorCenter.z - depth * .5 + wallThickness * .5],
            ['south', width, wallThickness, floorCenter.x, floorCenter.z + depth * .5 - wallThickness * .5],
            ['west', wallThickness, Math.max(.1, depth - wallThickness * 2), floorCenter.x - width * .5 + wallThickness * .5, floorCenter.z],
            ['east', wallThickness, Math.max(.1, depth - wallThickness * 2), floorCenter.x + width * .5 - wallThickness * .5, floorCenter.z],
        ];
        for (const [side, w, d, x, z] of defs) {
            const wall = BABYLON.MeshBuilder.CreateBox(`agent-wall:${layer}:${side}`, { width: w, height: wallHeight, depth: d }, babylonScene);
            wall.position = new BABYLON.Vector3(x, wallY, z);
            wall.material = wallMat;
            wall.renderingGroupId = 0;
            wall.isPickable = false;
            wall.metadata = { type: 'agent_wall', layer, side, solid: true, gradient: true, depth_write: true, wall_height_base: wallHeight, wall_thickness: wallThickness, wall_base_width: w, wall_base_depth: d };
            wall.setParent && wall.setParent(enclosureRoot);
            babylonLayerNodes.push(registerMapLayerNode(wall, wall.metadata));
            wall.setEnabled && wall.setEnabled(mapViewMode === 'agent' && mapAgentSolidFloorVisible);
        }
        /* Explicit LOCAL ceiling: strict current-level isolation hides neighboring floors, and first-person headroom must not inherit the large exploded-map floor_distance.  Its underside sits exactly on this compact wall top. */ const ceilingThickness = Math.max(.24, Math.min(.60, height)), ceilingY = currentFloorTop + wallHeight + ceilingThickness * .5, ceiling = BABYLON.MeshBuilder.CreateBox(`agent-ceiling:${layer}`, { width, height: ceilingThickness, depth }, babylonScene), ceilingMat = new BABYLON.StandardMaterial(`agent-ceiling-material:${layer}`, babylonScene);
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
        ceiling.metadata = { type: 'agent_ceiling', layer, solid: true, depth_write: true, wall_height_base: wallHeight, ceiling_thickness: ceilingThickness, ceiling_base_width: width, ceiling_base_depth: depth };
        ceiling.setParent && ceiling.setParent(enclosureRoot);
        babylonLayerNodes.push(registerMapLayerNode(ceiling, ceiling.metadata));
        ceiling.setEnabled && ceiling.setEnabled(mapViewMode === 'agent' && mapAgentSolidFloorVisible);
        lockAgentEnclosureToFloor(layer);
    }
}
/**
 * Create room labels for the current 3D presentation.
 */
function createRoomLabels() {
    if (!babylonScene || !window.BABYLON)
        return;
    /**
     * Local helper for rgba within the enclosing viewer operation.
     */
    const rgba = (hex, a) => {
        let h = String(hex || '#94a3b8').trim().replace(/^#/, ''); if (h.length === 3)
            h = h.split('').map(c => c + c).join(''); const n = /^[0-9a-fA-F]{6}$/.test(h) ? parseInt(h, 16) : 0x94a3b8; return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
    };
    for (const [rid, room] of babylonRoomNodes.entries()) {
        const md = gltfExtras(room), label = String(md.label || rid || '').trim();
        if (!label)
            continue;
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        const p = room.getAbsolutePosition(), top = platformTopWorld(room), playerHeight = Math.max(1, Number(md.player_height || 3)), cellSize = Math.max(1, Number(md.grid_cell_size || md.grid_cell_width || 8)), panelHeight = Math.min(cellSize * .28, Math.max(1.0, playerHeight * .46)), panelWidth = Math.max(3.2, cellSize * .94), nodeColor = String(md.map_color || '#94a3b8'), labelNorthOffset = cellSize * .39;
        const plane = BABYLON.MeshBuilder.CreatePlane(`room-label:${rid}`, { width: panelWidth, height: panelHeight, sideOrientation: BABYLON.Mesh.DOUBLESIDE }, babylonScene);
        plane.position = new BABYLON.Vector3(p.x, top + playerHeight + panelHeight * .55, p.z - labelNorthOffset);
        plane.billboardMode = BABYLON.Mesh.BILLBOARDMODE_ALL;
        plane.renderingGroupId = 2;
        plane.metadata = { type: 'room_label', room_id: rid, layer: md.layer, label, map_color: nodeColor, cell_size: cellSize, max_cell_fraction: .94, label_anchor: 'north_cell_edge' };
        const tex = new BABYLON.DynamicTexture(`room-label-texture:${rid}`, { width: 1024, height: 256 }, babylonScene, false);
        tex.hasAlpha = true;
        const ctx = tex.getContext();
        ctx.clearRect(0, 0, 1024, 256);
        ctx.fillStyle = rgba(nodeColor, .18);
        ctx.fillRect(0, 0, 1024, 256);
        ctx.strokeStyle = 'rgba(15,23,42,0.30)';
        ctx.lineWidth = 8;
        ctx.strokeRect(4, 4, 1016, 248);
        ctx.fillStyle = darkUi ? '#ffffff' : '#000000';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        let fontPx = 152;
        for (; fontPx >= 28; fontPx -= 2) {
            ctx.font = `bold ${fontPx}px Arial, sans-serif`;
            if (ctx.measureText(label).width <= 930)
                break;
        }
        ctx.font = `bold ${fontPx}px Arial, sans-serif`;
        let shown = label;
        if (ctx.measureText(shown).width > 930) {
            while (shown.length > 3 && ctx.measureText(shown + '…').width > 930)
                shown = shown.slice(0, -1);
            shown += '…';
        }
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

/**
 * Handle connection key for this part of the Interactive Fiction viewer.
 */
function connectionKey(a, b) {
    return `${String(a || '')}|${String(b || '')}`;
}
/**
 * Handle room center and top for this part of the Interactive Fiction viewer.
 */
function roomCenterAndTop(room) {
    room.computeWorldMatrix && room.computeWorldMatrix(true);
    const p = room.getAbsolutePosition();
    return { center: new BABYLON.Vector3(p.x, platformTopWorld(room), p.z), md: gltfExtras(room) };
}
/**
 * Handle room footprint support for this part of the Interactive Fiction viewer.
 */
function roomFootprintSupport(room, ux, uz) {
    /* Return the horizontal distance from the room center to its actual world-space
       platform boundary in the requested direction.  Using the projected AABB
       support keeps adjacent walkway quads out of room floors for rectangles,
       Portal platforms, and diagonal connections without changing room positions. */
    try {
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        const bounds = room.getHierarchyBoundingVectors(true);
        if (bounds && Number.isFinite(bounds.min.x) && Number.isFinite(bounds.max.x) && Number.isFinite(bounds.min.z) && Number.isFinite(bounds.max.z)) {
            const hx = Math.max(.01, (bounds.max.x - bounds.min.x) * .5), hz = Math.max(.01, (bounds.max.z - bounds.min.z) * .5);
            return Math.abs(ux) * hx + Math.abs(uz) * hz;
        }
    }
    catch (_err) { }
    return 1.0;
}
/**
 * Handle make connection material for this part of the Interactive Fiction viewer.
 */
function makeConnectionMaterial(name, color, alpha) {
    const mat = new BABYLON.StandardMaterial(name, babylonScene);
    mat.diffuseColor = BABYLON.Color3.FromHexString(color);
    mat.emissiveColor = BABYLON.Color3.Black();
    mat.specularColor = BABYLON.Color3.Black();
    mat.specularPower = 1;
    mat.alpha = alpha;
    mat.backFaceCulling = false;
    return mat;
}
/**
 * Handle cylinder between points for this part of the Interactive Fiction viewer.
 */
function cylinderBetweenPoints(name, a, b, diameter, material, metadata) {
    const delta = b.subtract(a), length = delta.length();
    if (!Number.isFinite(length) || length < .001)
        return null;
    const mesh = BABYLON.MeshBuilder.CreateCylinder(name, { height: length, diameter: Math.max(.08, diameter), tessellation: 12 }, babylonScene);
    mesh.position = a.add(b).scale(.5);
    const dir = delta.scale(1 / length), up = BABYLON.Axis.Y, dot = Math.max(-1, Math.min(1, BABYLON.Vector3.Dot(up, dir))), axis = BABYLON.Vector3.Cross(up, dir);
    if (axis.lengthSquared() < 1e-8)
        mesh.rotationQuaternion = dot >= 0 ? BABYLON.Quaternion.Identity() : BABYLON.Quaternion.RotationAxis(BABYLON.Axis.X, Math.PI);
    else {
        axis.normalize();
        mesh.rotationQuaternion = BABYLON.Quaternion.RotationAxis(axis, Math.acos(dot));
    }
    mesh.material = material;
    mesh.renderingGroupId = 1;
    mesh.isPickable = false;
    mesh.metadata = metadata || {};
    return mesh;
}
/**
 * Create map connection scenery for the current 3D presentation.
 */
function createMapConnectionScenery() {
    if (!babylonScene || !window.BABYLON)
        return;
    if (babylonDynamicConnectionNodes.length)
        disposeDynamicMapConnections();
    babylonConnectionPaths.clear();
    const imported = [...babylonConnectionNodes];
    for (const raw of imported) {
        raw.setEnabled && raw.setEnabled(false);
    }
    babylonLayerNodes = babylonLayerNodes.filter(rec => String((rec.md || {}).type || '') !== 'connection');
    for (const raw of imported) {
        const md = gltfExtras(raw), from = String(md.from || ''), to = String(md.to || '');
        if (!from || !to)
            continue;
        const aRoom = babylonRoomNodes.get(from), bRoom = babylonRoomNodes.get(to);
        if (!aRoom || !bRoom)
            continue;
        const aInfo = roomCenterAndTop(aRoom), bInfo = roomCenterAndTop(bRoom), a = aInfo.center, b = bInfo.center, fromLayer = Number(md.from_layer), toLayer = Number(md.to_layer), interFloor = Number.isFinite(fromLayer) && Number.isFinite(toLayer) && fromLayer !== toLayer;
        const cell = Math.max(1, Number(aInfo.md.grid_cell_size || aInfo.md.grid_cell_width || bInfo.md.grid_cell_size || bInfo.md.grid_cell_width || 8)), floorDistance = Math.max(1, Number(aInfo.md.floor_distance || bInfo.md.floor_distance || 48)), dx = b.x - a.x, dz = b.z - a.z, gridSteps = Math.max(Math.abs(dx) / cell, Math.abs(dz) / cell), adjacent = !interFloor && gridSteps <= 1.15;
        const recMd = { type: 'connection', from, to, from_layer: fromLayer, to_layer: toLayer, inter_floor: interFloor, adjacent, presentation: adjacent ? 'quad' : interFloor ? 'cylinder' : 'arc_tube' };
        let node = null, path = [];
        if (adjacent) {
            const centerDistance = Math.max(.001, Math.sqrt(dx * dx + dz * dz)), ux = dx / centerDistance, uz = dz / centerDistance;
            const sourceInset = roomFootprintSupport(aRoom, ux, uz), destInset = roomFootprintSupport(bRoom, -ux, -uz), underlap = Math.max(.55, cell * .18);
            /* Deliberately extend the walkway well UNDER both endpoint platforms.  The
               semantic room platform is the clipping mask; this also covers compact and
               irregular shapes where a small underlap could leave a visible gap. */
            const start = new BABYLON.Vector3(a.x + ux * Math.max(0, sourceInset - underlap), a.y, a.z + uz * Math.max(0, sourceInset - underlap));
            const end = new BABYLON.Vector3(b.x - ux * Math.max(0, destInset - underlap), b.y, b.z - uz * Math.max(0, destInset - underlap));
            const edx = end.x - start.x, edz = end.z - start.z, length = Math.max(.08, Math.sqrt(edx * edx + edz * edz)), mid = start.add(end).scale(.5);
            const plankWidth = Math.max(.22, cell * .065), sectionColor = mapSectionColor(fromLayer), plankBelowWalk = Math.max(.055, cell * .008);
            const quad = BABYLON.MeshBuilder.CreateGround(`map-plank:${from}->${to}`, { width: length, height: plankWidth, subdivisions: 1 }, babylonScene);
            /* Keep the plank in the SAME rendering group as room geometry so the depth
               buffer—not rendering-group ordering—decides visibility.  Its surface is
               placed decisively below the room top, so endpoint rooms always occlude it. */
            const plankY = Math.min(a.y, b.y) - plankBelowWalk; /* Keep the connector immediately beneath the room/platform walk plane.  The opaque agent floor is placed another .035 below this same reference, so the visible first-person stack stays tight without coplanar fighting. */
            quad.position = new BABYLON.Vector3(mid.x, plankY, mid.z);
            quad.rotation.y = -Math.atan2(edz, edx);
            quad.material = makeConnectionMaterial(`map-plank-material:${from}->${to}`, sectionColor, .50);
            quad.renderingGroupId = 0;
            quad.isPickable = false;
            quad.metadata = recMd;
            node = quad;
            /* Player animation still follows room-center to room-center so Agatha starts
               and settles exactly on each node while visually traversing the trimmed plank. */
            path = [a.clone(), b.clone()];
        }
        else if (interFloor) {
            const diameter = Math.max(1.8, cell * .28), mat = makeConnectionMaterial(`map-floor-cylinder-material:${from}->${to}`, '#2563eb', .125);
            node = cylinderBetweenPoints(`map-floor-cylinder:${from}->${to}`, a, b, diameter, mat, recMd);
            if (node) {
                recMd.tube_a = [a.x, a.y, a.z];
                recMd.tube_b = [b.x, b.y, b.z];
                recMd.tube_full_length = BABYLON.Vector3.Distance(a, b);
                recMd.tube_full_position = [node.position.x, node.position.y, node.position.z];
                recMd.tube_full_scaling = [node.scaling.x, node.scaling.y, node.scaling.z];
            }
            path = [a.clone(), b.clone()];
        }
        else {
            const segments = 16, apex = Math.max(a.y, b.y) + floorDistance * .75, mid = a.add(b).scale(.5), control = new BABYLON.Vector3(mid.x, apex, mid.z), arcRadius = Math.max(.24, cell * .055);
            for (let i = 0; i <= segments; i++) {
                const t = i / segments, u = 1 - t;
                path.push(a.scale(u * u).add(control.scale(2 * u * t)).add(b.scale(t * t)));
            } /* Long/jump connections use actual shaded tube geometry.  The blue translucent material family matches vertical transitions but uses a little more opacity so arcs stay legible against colored enclosure walls. */
            recMd.arc_radius = arcRadius;
            const arcMat = makeConnectionMaterial(`map-arc-tube-material:${from}->${to}`, '#2563eb', .30);
            arcMat.specularColor = new BABYLON.Color3(.22, .28, .38);
            arcMat.specularPower = 24;
            arcMat.emissiveColor = BABYLON.Color3.FromHexString('#2563eb').scale(.05);
            const tube = BABYLON.MeshBuilder.CreateTube(`map-arc-tube:${from}->${to}`, { path, radius: arcRadius, tessellation: 10, cap: BABYLON.Mesh.CAP_ALL, updatable: true }, babylonScene);
            tube.material = arcMat;
            tube.renderingGroupId = 1;
            tube.isPickable = false;
            tube.metadata = recMd;
            node = tube;
        }
        if (!node)
            continue;
        node.metadata = recMd;
        babylonDynamicConnectionNodes.push(node);
        babylonLayerNodes.push({ node, md: recMd });
        babylonConnectionPaths.set(connectionKey(from, to), path);
        babylonConnectionPaths.set(connectionKey(to, from), [...path].reverse());
    }
}
/**
 * Handle sample connection path for this part of the Interactive Fiction viewer.
 */
function sampleConnectionPath(path, t) {
    if (!path || path.length < 2)
        return null;
    const scaled = Math.max(0, Math.min(1, t)) * (path.length - 1), i = Math.min(path.length - 2, Math.floor(scaled)), f = scaled - i;
    return BABYLON.Vector3.Lerp(path[i], path[i + 1], f);
}
/**
 * Handle agatha indicator pose for this part of the Interactive Fiction viewer.
 */
function agathaIndicatorPose(room) {
    room.computeWorldMatrix && room.computeWorldMatrix(true);
    let min = null, max = null;
    try {
        const b = room.getHierarchyBoundingVectors(true);
        if (b && Number.isFinite(b.min.x) && Number.isFinite(b.max.x)) {
            min = b.min;
            max = b.max;
        }
    }
    catch (_err) { }
    if (!min || !max) {
        const p = room.getAbsolutePosition();
        min = p.subtract(new BABYLON.Vector3(1, 0.1, 1));
        max = p.add(new BABYLON.Vector3(1, 0.1, 1));
    }
    const md = gltfExtras(room), center = min.add(max).scale(.5), cellSize = Math.max(1, Number(md.grid_cell_size || md.grid_cell_width || md.grid_cell_depth || 8)), radius = cellSize * .5;
    return { center, radius };
}
/**
 * Set settle agatha on room and synchronize dependent presentation controls.
 */
function settleAgathaOnRoom(room) {
    if (!room || !babylonPlayer)
        return;
    room.computeWorldMatrix && room.computeWorldMatrix(true);
    const p = room.getAbsolutePosition(), top = platformTopWorld(room);
    babylonPlayer.scaling.setAll(1);
    babylonPlayer.setAbsolutePosition(new BABYLON.Vector3(p.x, top + .525, p.z));
    updateAgathaRoomIndicator(room);
}
/**
 * Handle animate agatha between rooms for this part of the Interactive Fiction viewer.
 */
function animateAgathaBetweenRooms(fromRoom, toRoom, fromId, toId, onDone, { duration = 500 } = {}) {
    if (!fromRoom || !toRoom || !babylonPlayer) {
        settleAgathaOnRoom(toRoom);
        if (onDone)
            onDone();
        return;
    }
    ensureAgathaRoomIndicator();
    const token = ++agathaAnimationToken, path = babylonConnectionPaths.get(connectionKey(fromId, toId)), startPlayer = babylonPlayer.getAbsolutePosition().clone(), targetPos = new BABYLON.Vector3(toRoom.getAbsolutePosition().x, platformTopWorld(toRoom) + .525, toRoom.getAbsolutePosition().z), delta = targetPos.subtract(startPlayer);
    agathaTravelHeading = delta.lengthSquared() > .0001 ? delta.normalize() : agathaTravelHeading;
    const started = performance.now();
    /**
     * Local helper for frame within the enclosing viewer operation.
     */
    const frame = (now) => {
        if (token !== agathaAnimationToken)
            return; const raw = Math.min(1, (now - started) / duration), t = raw < .5 ? 2 * raw * raw : 1 - Math.pow(-2 * raw + 2, 2) / 2; let travel = sampleConnectionPath(path, t); if (!travel)
            travel = BABYLON.Vector3.Lerp(startPlayer, targetPos, t);
        else
            travel = new BABYLON.Vector3(travel.x, travel.y + .525, travel.z); babylonPlayer.setAbsolutePosition(travel); babylonAgathaLabel.setAbsolutePosition(new BABYLON.Vector3(travel.x, travel.y + 1.255, travel.z)); if (raw < 1)
            requestAnimationFrame(frame);
        else {
            settleAgathaOnRoom(toRoom);
            applyMapVisibility();
            if (onDone)
                onDone();
        }
    };
    requestAnimationFrame(frame);
}
const mapCanvas = document.getElementById('map-canvas'), graphTab = document.getElementById('graph-tab'), mapTab = document.getElementById('map-tab'), sessionTab = document.getElementById('session-tab'), mapConnectionsButton = document.getElementById('map-connections'), mapRoomLabelsButton = document.getElementById('map-room-labels'), mapCharacterLabelsButton = document.getElementById('map-character-labels'), mapAgentFloorButton = document.getElementById('map-agent-floor'), mapModeChessButton = document.getElementById('map-mode-chess'), mapModeDiagramButton = document.getElementById('map-mode-diagram'), mapModePlayerButton = document.getElementById('map-mode-player'), mapModeAgathaButton = document.getElementById('map-mode-agatha'), mapModePerotButton = document.getElementById('map-mode-perot'), mapModeHolmesButton = document.getElementById('map-mode-holmes'), mapModeWatsonButton = document.getElementById('map-mode-watson'), mapSectionButtonHost = document.getElementById('map-section-buttons'), mapControls = document.getElementById('map-controls'); let mapSectionButtons = [];
/**
 * Load external script from its runtime or persisted presentation source.
 */
function loadExternalScript(src) {
    return new Promise((resolve, reject) => {
        const existing = [...document.scripts].find(x => x.src === src); if (existing) {
            if (window.BABYLON)
                resolve();
            else
                existing.addEventListener('load', resolve, { once: true });
            return;
        } const el = document.createElement('script'); el.src = src; el.onload = resolve; el.onerror = reject; document.head.appendChild(el);
    });
}
/**
 * Dispose map environment and release its presentation resources.
 */
function disposeMapEnvironment() {
    if (babylonEnvironmentRoot) {
        try {
            babylonEnvironmentRoot.dispose(false, true);
        }
        catch (_err) { }
        babylonEnvironmentRoot = null;
    }
    babylonEnvironmentMeshes = [];
    babylonHoloBeams = [];
    babylonHoloProjectorOrigin = null;
}
/**
 * Handle map environment bounds for this part of the Interactive Fiction viewer.
 */
function mapEnvironmentBounds() {
    if (!babylonScene || !window.BABYLON)
        return null;
    let min = null, max = null;
    /**
     * Local helper for consider within the enclosing viewer operation.
     */
    const consider = node => {
        if (!node || !node.getHierarchyBoundingVectors)
            return; try {
                const b = node.getHierarchyBoundingVectors(true);
                if (!b || !b.min || !b.max)
                    return;
                if (!min) {
                    min = b.min.clone();
                    max = b.max.clone();
                }
                else {
                    min = BABYLON.Vector3.Minimize(min, b.min);
                    max = BABYLON.Vector3.Maximize(max, b.max);
                }
            }
        catch (_err) { }
    };
    for (const rec of babylonLayerNodes) {
        const md = rec && rec.md || {};
        if (md.type === 'section_floor' || md.type === 'room')
            consider(rec.node);
    }
    if (!min || !max) {
        for (const room of babylonRoomNodes.values())
            consider(room);
    }
    if (!min || !max)
        return null;
    const cellSamples = babylonLayerNodes.filter(r => String((r.md || {}).type || '') === 'section_floor').map(r => Number((r.md || {}).grid_cell_size || 0)).filter(v => Number.isFinite(v) && v > 0), cell = cellSamples.length ? cellSamples.sort((a, b) => a - b)[Math.floor(cellSamples.length / 2)] : 4;
    /* v501: preserve the v499 room FLOOR as an invariant.  The Chess stack,
       projector, beam origin, and all projection targets stay in their existing
       world coordinates.  First reconstruct the v499 fitted enclosure exactly;
       then enlarge the room only in X/Z and upward in +Y.  Never enlarge -Y. */
    const baseMapPad = Math.max(4, cell * 2.25), cameraPad = Math.max(3, cell * 1.15), mapCenter = min.add(max).scale(.5);
    let baseMin = min.subtract(new BABYLON.Vector3(baseMapPad, baseMapPad, baseMapPad));
    let baseMax = max.add(new BABYLON.Vector3(baseMapPad, baseMapPad, baseMapPad));
    if (babylonCamera) {
        try {
            babylonCamera.computeWorldMatrix && babylonCamera.computeWorldMatrix(true);
        }
        catch (_err) { }
        const cp = (babylonCamera.globalPosition && babylonCamera.globalPosition.clone) ? babylonCamera.globalPosition.clone() : (babylonCamera.position && babylonCamera.position.clone ? babylonCamera.position.clone() : null);
        if (cp && Number.isFinite(cp.x) && Number.isFinite(cp.y) && Number.isFinite(cp.z)) {
            const pad = new BABYLON.Vector3(cameraPad, cameraPad, cameraPad);
            baseMin = BABYLON.Vector3.Minimize(baseMin, cp.subtract(pad));
            baseMax = BABYLON.Vector3.Maximize(baseMax, cp.add(pad));
        }
    }
    const baseCenter = baseMin.add(baseMax).scale(.5), baseSize = baseMax.subtract(baseMin), minSpan = Math.max(18, cell * 5);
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
    const currentRadius = Math.max(1, Number(babylonCamera && babylonCamera.radius) || 1), configuredOrbit = Math.max(currentRadius, Number(babylonCamera && babylonCamera.upperRadiusLimit) || 0), orbitLimit = Math.max(configuredOrbit, currentRadius * 2.35), orbitPadding = Math.max(cell * 2, orbitLimit * .12), orbitHalfSpan = orbitLimit + orbitPadding;
    const roomMin = baseMin.clone(), roomMax = baseMax.clone();
    roomMin.x = Math.min(roomMin.x, orbitCenter.x - orbitHalfSpan);
    roomMax.x = Math.max(roomMax.x, orbitCenter.x + orbitHalfSpan);
    roomMin.z = Math.min(roomMin.z, orbitCenter.z - orbitHalfSpan);
    roomMax.z = Math.max(roomMax.z, orbitCenter.z + orbitHalfSpan);
    /* v502 vertical contract: NEVER move the Chess/projection stack to center it in
       the enclosure.  The stack stays in world space.  Instead size the room around
       it asymmetrically so the lowest projected floor sits about 20% of the way up
       the room and roughly 80% of the vertical breathing room is above that floor. */
    const projectionBottom = min.y, projectionTop = max.y;
    roomMax.y = Math.max(baseMax.y, orbitCenter.y + orbitHalfSpan, projectionTop + Math.max(cell * 3, (projectionTop - projectionBottom) * .35));
    const desiredBottomFraction = .20;
    const floorForBottomFraction = (projectionBottom - desiredBottomFraction * roomMax.y) / (1 - desiredBottomFraction);
    roomMin.y = Math.min(baseMin.y, floorForBottomFraction);
    return { minX: roomMin.x, maxX: roomMax.x, minY: roomMin.y, maxY: roomMax.y, minZ: roomMin.z, maxZ: roomMax.z, cell, projectionBottom, projectionTop, bottomFraction: desiredBottomFraction };
}
/**
 * Handle map environment material for this part of the Interactive Fiction viewer.
 */
function mapEnvironmentMaterial(face, { emissive = .07, specular = .18 } = {}) {
    const mat = new BABYLON.StandardMaterial(`if-environment-material:${face}`, babylonScene);
    const textureUrl = `environment_textures/if_environment_${face}.png?t=${pageMajorRevision}`;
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
        mat.diffuseColor = BABYLON.Color3.White();
        mat.emissiveColor = new BABYLON.Color3(.55, .55, .55);
        console.info('[if-environment] texture loaded', { face, url: textureUrl, width: tex && tex.getSize ? tex.getSize().width : 0, height: tex && tex.getSize ? tex.getSize().height : 0, twoSided: true });
    }, (message, exception) => console.error('[if-environment] texture failed', { face, url: textureUrl, message, exception }));
    tex.wrapU = BABYLON.Texture.CLAMP_ADDRESSMODE;
    tex.wrapV = BABYLON.Texture.CLAMP_ADDRESSMODE;
    mat.diffuseTexture = tex;
    mat.emissiveTexture = tex;
    return mat;
}
/**
 * Handle hex to color3 for this part of the Interactive Fiction viewer.
 */
function hexToColor3(hex, fallback = '#2aa8ff') {
    let h = String(hex || fallback).replace('#', '');
    if (h.length === 3)
        h = h.split('').map(c => c + c).join('');
    const n = /^[0-9a-fA-F]{6}$/.test(h) ? parseInt(h, 16) : parseInt(fallback.replace('#', ''), 16);
    return new BABYLON.Color3(((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255);
}
/**
 * Create holo beam for the current 3D presentation.
 */
function createHoloBeam(name, color, { radius = .07, player = false, phase = 0 } = {}) {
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
    const beam = BABYLON.MeshBuilder.CreateTube(`holo-sweep:${name}`, { path, radius: Math.max(.055, radius), tessellation: 8, cap: BABYLON.Mesh.CAP_ALL, updatable: true }, babylonScene);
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
    const sweep = BABYLON.MeshBuilder.CreateSphere(`holo-sweep-head:${name}`, { diameter: Math.max(.42, radius * (player ? 9 : 7)), segments: 12 }, babylonScene);
    sweep.parent = babylonEnvironmentRoot;
    sweep.material = sweepMat;
    sweep.isPickable = false;
    sweep.renderingGroupId = 1;
    sweep.alwaysSelectAsActiveMesh = true;
    babylonEnvironmentMeshes.push(sweep);
    return { name, color, beam, sweep, mat, sweepMat, radius, player, phase, a: null, b: null, target: null };
}
/**
 * Set holo beam endpoints and synchronize dependent presentation controls.
 */
function setHoloBeamEndpoints(rec, a, b) {
    if (!rec || !a || !b)
        return;
    rec.a = a.clone();
    rec.b = b.clone();
    BABYLON.MeshBuilder.CreateTube(rec.beam.name, { path: [a, b], instance: rec.beam });
}
/* Hologram targets: projector center -> four corners of every section floor. */
/**
 * Handle environment floor corner targets for this part of the Interactive Fiction viewer.
 */
function environmentFloorCornerTargets() {
    const out = [];
    for (const rec of babylonLayerNodes) {
        const md = rec && rec.md || {};
        if (String(md.type || '') !== 'section_floor' || !rec.node)
            continue;
        try {
            const b = rec.node.getHierarchyBoundingVectors(true);
            if (!b || !b.min || !b.max)
                continue;
            const y = b.max.y + .12, layer = mapNodeLayer(md), color = mapSectionColor(layer);
            out.push({ key: `${layer}:nw`, layer, color, p: new BABYLON.Vector3(b.min.x, y, b.min.z) }, { key: `${layer}:ne`, layer, color, p: new BABYLON.Vector3(b.max.x, y, b.min.z) }, { key: `${layer}:sw`, layer, color, p: new BABYLON.Vector3(b.min.x, y, b.max.z) }, { key: `${layer}:se`, layer, color, p: new BABYLON.Vector3(b.max.x, y, b.max.z) });
        }
        catch (_err) { }
    }
    return out;
}
/* Player beams terminate at live player meshes only. */
/**
 * Handle environment player targets for this part of the Interactive Fiction viewer.
 */
function environmentPlayerTargets() {
    const out = [];
    if (babylonPlayer)
        out.push({ key: 'Agatha', color: '#1677ff', mesh: babylonPlayer });
    for (const [name, rec] of babylonSpecialists.entries())
        if (rec && rec.mesh)
            out.push({ key: String(name), color: String(rec.color || '#7dd3fc'), mesh: rec.mesh });
    return out;
}
/**
 * Handle rebuild holo beams for this part of the Interactive Fiction viewer.
 */
function rebuildHoloBeams() {
    for (const rec of babylonHoloBeams) {
        for (const m of [rec.beam, rec.sweep])
            try {
                m && m.dispose(false, true);
            }
            catch (_err) { }
    }
    babylonHoloBeams = [];
    if (!babylonEnvironmentRoot || !babylonHoloProjectorOrigin)
        return;
    let phase = 0;
    for (const target of environmentFloorCornerTargets()) {
        const beam = createHoloBeam(`floor-corner:${target.key}`, target.color, { radius: .16, phase: phase * .17 });
        beam.target = { kind: 'fixed', point: target.p, layer: target.layer };
        setHoloBeamEndpoints(beam, babylonHoloProjectorOrigin, target.p);
        babylonHoloBeams.push(beam);
        phase++;
    }
    for (const target of environmentPlayerTargets()) {
        const beam = createHoloBeam(`player:${target.key}`, target.color, { radius: .18, player: true, phase: phase * .19 });
        beam.target = { kind: 'mesh', mesh: target.mesh, key: target.key };
        setHoloBeamEndpoints(beam, babylonHoloProjectorOrigin, target.mesh.getAbsolutePosition());
        babylonHoloBeams.push(beam);
        phase++;
    }
    syncHoloBeamVisibility();
    console.info('[if-hologram] sweep beams rebuilt', { floorCornerBeams: environmentFloorCornerTargets().length, playerBeams: environmentPlayerTargets().length, total: babylonHoloBeams.length });
}
/* Moriy-inspired beam sweep only: a bright head repeatedly travels projector -> target.
   No RTT/depth scanner, gizmos, particles, global glow, or label effects. */
/**
 * Handle clip holo beam to first surface for this part of the Interactive Fiction viewer.
 */
function clipHoloBeamToFirstSurface(a, b, rec) {
    if (!a || !b || !babylonScene || !window.BABYLON)
        return b;
    const delta = b.subtract(a), distance = delta.length();
    if (distance <= .001)
        return b;
    const dir = delta.scale(1 / distance), ray = new BABYLON.Ray(a.add(dir.scale(.08)), dir, Math.max(.001, distance - .08));
    let nearest = null, nearestDistance = distance;
    const blockers = [];
    for (const floorRec of babylonLayerNodes) {
        const md = floorRec && floorRec.md || {}, node = floorRec && floorRec.node;
        if (!node || !node.isEnabled || !node.isEnabled())
            continue;
        const type = String(md.type || '');
        if (type === 'section_floor' || type === 'room')
            blockers.push(node);
    }
    for (const node of babylonEnvironmentMeshes) {
        const md = node && node.metadata || {};
        if (node && String(md.type || '') === 'viewer_environment' && node.isEnabled && node.isEnabled())
            blockers.push(node);
    }
    for (const mesh of blockers) {
        if (mesh === rec.beam || mesh === rec.sweep)
            continue;
        let hit = null;
        try {
            hit = ray.intersectsMesh(mesh, false);
        }
        catch (_err) { }
        if (!hit || !hit.hit || !Number.isFinite(hit.distance) || hit.distance < .04 || hit.distance >= nearestDistance - .025)
            continue;
        nearestDistance = hit.distance;
        nearest = hit.pickedPoint && hit.pickedPoint.clone ? hit.pickedPoint.clone() : a.add(dir.scale(hit.distance));
    }
    if (!nearest)
        return b;
    /* Stop just in front of the blocking surface so the tube cap never z-fights or
       appears on the far side. */
    return nearest.subtract(dir.scale(Math.min(.06, Math.max(.015, rec.radius * .35))));
}
/**
 * Update holo environment effects from the latest published solver state.
 */
function updateHoloEnvironmentEffects() {
    if (!babylonHoloProjectorOrigin || !babylonHoloBeams.length)
        return;
    const now = performance.now() * .001;
    for (const rec of babylonHoloBeams) {
        if (rec.active === false)
            continue;
        let target = rec.target && rec.target.kind === 'mesh' && rec.target.mesh ? rec.target.mesh.getAbsolutePosition().clone() : rec.target && rec.target.point ? rec.target.point.clone() : rec.b;
        if (!target)
            continue;
        if (rec.target && rec.target.kind === 'mesh')
            target.y += .18;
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
/**
 * Create map environment for the current 3D presentation.
 */
function createMapEnvironment() {
    disposeMapEnvironment();
    if (!babylonScene || !window.BABYLON)
        return;
    const b = mapEnvironmentBounds();
    if (!b)
        return;
    const root = new BABYLON.TransformNode('if-environment-root', babylonScene);
    root.metadata = { type: 'viewer_environment' };
    babylonEnvironmentRoot = root;
    const cx = (b.minX + b.maxX) / 2, cy = (b.minY + b.maxY) / 2, cz = (b.minZ + b.maxZ) / 2, w = b.maxX - b.minX, h = b.maxY - b.minY, d = b.maxZ - b.minZ;
    /* Keep the normal ArcRotate camera above the unchanged box floor.  This changes
       only the lower-side orbit angle; it does not move the target, radius, map,
       projector, or projection.  Use upperRadiusLimit because that is the worst-case
       vertical excursion for a beta angle below the target. */
    if (babylonCamera && babylonCamera.target) {
        const floorClearance = Math.max(.35, b.cell * .10), limitRadius = Math.max(1, Number(babylonCamera.upperRadiusLimit) || Number(babylonCamera.radius) || 1), targetY = Number(babylonCamera.target.y) || 0, ratio = Math.max(-.999, Math.min(.999, (b.minY + floorClearance - targetY) / limitRadius));
        babylonCamera.upperBetaLimit = Math.max(.03, Math.min(Math.PI - .03, Math.acos(ratio)));
    }
    /**
     * Local helper for add plane within the enclosing viewer operation.
     */
    const addPlane = (name, width, height, pos, rot, face) => { const m = BABYLON.MeshBuilder.CreatePlane(`if-environment:${name}`, { width, height, sideOrientation: BABYLON.Mesh.DOUBLESIDE }, babylonScene); m.parent = root; m.position.copyFrom(pos); m.rotation.copyFrom(rot); m.material = mapEnvironmentMaterial(face, { emissive: face === 'ceiling' ? .11 : .055, specular: face === 'floor' ? .5 : .16 }); m.isPickable = false; m.renderingGroupId = 0; m.metadata = { type: 'viewer_environment', face }; babylonEnvironmentMeshes.push(m); return m; };
    /* Babylon CreatePlane's FRONT face points along local -Z. Rotate each plane so
       that front normal points INTO the room: maxZ -> -Z, minZ -> +Z,
       minX -> +X, maxX -> -X, floor -> +Y, ceiling -> -Y. This is deliberate
       inward winding; no double-sided geometry or disabled culling is required. */
    addPlane('back', w, h, new BABYLON.Vector3(cx, cy, b.maxZ), BABYLON.Vector3.Zero(), 'back');
    addPlane('front', w, h, new BABYLON.Vector3(cx, cy, b.minZ), new BABYLON.Vector3(0, Math.PI, 0), 'front');
    addPlane('left', d, h, new BABYLON.Vector3(b.minX, cy, cz), new BABYLON.Vector3(0, -Math.PI / 2, 0), 'left');
    addPlane('right', d, h, new BABYLON.Vector3(b.maxX, cy, cz), new BABYLON.Vector3(0, Math.PI / 2, 0), 'right');
    addPlane('floor', w, d, new BABYLON.Vector3(cx, b.minY, cz), new BABYLON.Vector3(Math.PI / 2, 0, 0), 'floor');
    addPlane('ceiling', w, d, new BABYLON.Vector3(cx, b.maxY, cz), new BABYLON.Vector3(-Math.PI / 2, 0, 0), 'ceiling');
    /* Perimeter luminaires are presentation-only.  Hologram beams are created separately below strictly from projector center -> level corners / players. */
    const lightMat = new BABYLON.StandardMaterial('if-environment-light-material', babylonScene);
    lightMat.diffuseColor = new BABYLON.Color3(.82, .93, 1);
    lightMat.emissiveColor = new BABYLON.Color3(.82, .93, 1);
    lightMat.disableLighting = true;
    lightMat.specularColor = BABYLON.Color3.Black();
    const strip = .12, drop = .08;
    /**
     * Local helper for add strip within the enclosing viewer operation.
     */
    const addStrip = (name, width, depth, x, z) => { const m = BABYLON.MeshBuilder.CreateBox(`if-environment-light:${name}`, { width, height: strip, depth }, babylonScene); m.parent = root; m.position.set(x, b.maxY - drop, z); m.material = lightMat; m.isPickable = false; m.renderingGroupId = 1; babylonEnvironmentMeshes.push(m); };
    addStrip('north', w * .96, strip * 2, cx, b.maxZ - d * .02);
    addStrip('south', w * .96, strip * 2, cx, b.minZ + d * .02);
    addStrip('west', strip * 2, d * .92, b.minX + w * .02, cz);
    addStrip('east', strip * 2, d * .92, b.maxX - w * .02, cz);
    /* Central hologram projector.  The projector belongs to the ENVIRONMENT FLOOR,
       not to the lowest projected Chess layer.  Keep its X/Z directly beneath the
       projection so only Y changes with enclosure sizing.  This restores the original
       visual contract: beams rise from the room floor into the fixed projection. */
    let projectionFootprint = null, projectionFloorTop = Infinity;
    for (const rec of babylonLayerNodes) {
        const md = rec && rec.md || {};
        if (String(md.type || '') !== 'section_floor' || !rec.node)
            continue;
        try {
            const fb = rec.node.getHierarchyBoundingVectors(true);
            if (!fb || !fb.min || !fb.max)
                continue;
            const top = Number(fb.max.y);
            if (Number.isFinite(top) && top < projectionFloorTop) {
                projectionFloorTop = top;
                projectionFootprint = fb;
            }
        }
        catch (_err) { }
    }
    const projectorFloorCenter = projectionFootprint ? new BABYLON.Vector3((projectionFootprint.min.x + projectionFootprint.max.x) / 2, b.minY, (projectionFootprint.min.z + projectionFootprint.max.z) / 2) : new BABYLON.Vector3(cx, b.minY, cz);
    const projectorFloorSpan = projectionFootprint ? Math.max(1, Math.min(Math.abs(projectionFootprint.max.x - projectionFootprint.min.x), Math.abs(projectionFootprint.max.z - projectionFootprint.min.z))) : Math.max(1, b.cell * 6);
    const projectorRadius = Math.max(b.cell * .48, Math.min(projectorFloorSpan * .09, b.cell * 1.15)), projectorHeight = Math.max(.65, b.cell * .18);
    babylonHoloProjectorOrigin = projectorFloorCenter.add(new BABYLON.Vector3(0, projectorHeight + .12, 0));
    const projectorMat = new BABYLON.StandardMaterial('if-holo-projector-material', babylonScene);
    projectorMat.disableLighting = true;
    projectorMat.backFaceCulling = false;
    projectorMat.diffuseColor = new BABYLON.Color3(.16, .72, 1);
    projectorMat.emissiveColor = new BABYLON.Color3(.12, 1.0, 1.35);
    projectorMat.specularColor = BABYLON.Color3.White();
    projectorMat.specularPower = 128;
    projectorMat.alphaMode = BABYLON.Engine.ALPHA_ADD;
    projectorMat.disableDepthWrite = true;
    const pedestal = BABYLON.MeshBuilder.CreateCylinder('if-holo-projector-pedestal', { height: projectorHeight, diameter: projectorRadius * 1.35, tessellation: 32 }, babylonScene);
    pedestal.parent = root;
    pedestal.position.copyFrom(projectorFloorCenter);
    pedestal.position.y += projectorHeight * .5 + .04;
    pedestal.material = projectorMat;
    pedestal.isPickable = false;
    pedestal.renderingGroupId = 3;
    babylonEnvironmentMeshes.push(pedestal);
    for (const [ri, factor] of [[0, .70], [1, 1.0], [2, 1.34]]) {
        const rr = projectorRadius * factor, ring = BABYLON.MeshBuilder.CreateTorus(`if-holo-projector-ring:${ri}`, { diameter: rr * 2, thickness: Math.max(.05, projectorRadius * .055), tessellation: 48 }, babylonScene);
        ring.parent = root;
        ring.position.copyFrom(babylonHoloProjectorOrigin);
        ring.position.y += ri * .055;
        ring.material = projectorMat;
        ring.isPickable = false;
        ring.renderingGroupId = 3;
        babylonEnvironmentMeshes.push(ring);
    }
    const aperture = BABYLON.MeshBuilder.CreateCylinder('if-holo-projector-aperture', { height: Math.max(.14, projectorHeight * .16), diameter: projectorRadius * .72, tessellation: 32 }, babylonScene);
    aperture.parent = root;
    aperture.position.copyFrom(babylonHoloProjectorOrigin);
    aperture.material = projectorMat;
    aperture.isPickable = false;
    aperture.renderingGroupId = 3;
    babylonEnvironmentMeshes.push(aperture);
    rebuildHoloBeams();
    console.info('[if-environment] created', { width: w, height: h, depth: d, orbitRadius: Number(babylonCamera && babylonCamera.radius) || 0, orbitLimit: Number(babylonCamera && babylonCamera.upperRadiusLimit) || 0, textures: 6, relativeTextureUrls: true, inwardFrontFaces: true, twoSided: true, holoBeams: babylonHoloBeams.length, projector: [babylonHoloProjectorOrigin.x, babylonHoloProjectorOrigin.y, babylonHoloProjectorOrigin.z], cameraInside: true });
}
/**
 * Ensure babylon exists and matches current runtime state.
 */
async function ensureBabylon() {
    console.info('[if-viewer-source] v508-tab-full-window-game-mode');
    if (babylonReady)
        return;
    if (babylonLoading)
        return babylonLoading;
    babylonLoading = (async () => { setLiveIndicator('Loading 3D map…'); await loadExternalScript('https://cdn.babylonjs.com/babylon.js'); await loadExternalScript('https://cdn.babylonjs.com/loaders/babylonjs.loaders.min.js'); babylonEngine = new BABYLON.Engine(mapCanvas, true, { preserveDrawingBuffer: true, stencil: true }); babylonScene = new BABYLON.Scene(babylonEngine); babylonScene.clearColor = darkUi ? new BABYLON.Color4(0, 0, 0, 1) : new BABYLON.Color4(1, 1, 1, 1); /* Preserve group-0 enclosure depth for structural/translucent groups. Babylon rendering groups may clear depth between groups; doing so lets tubes/arcs/labels draw straight through an opaque floor or wall. Groups 1 and 2 must therefore inherit the depth buffer written by rooms/enclosure geometry. Group 3 remains an intentional agent/vehicle overlay. */ /* Preserve group-0 enclosure depth for structural/translucent groups. Babylon rendering groups may clear depth between groups; doing so lets tubes/arcs/labels draw straight through an opaque floor or wall. Groups 1 and 2 must therefore inherit the depth buffer written by rooms/enclosure geometry. Group 3 remains an intentional agent/vehicle overlay. */ babylonScene.setRenderingAutoClearDepthStencil(1, false, false, false); babylonScene.setRenderingAutoClearDepthStencil(2, false, false, false); babylonCamera = new BABYLON.ArcRotateCamera('camera', -Math.PI / 2, Math.PI / 3, 80, BABYLON.Vector3.Zero(), babylonScene); babylonScene.activeCamera = babylonCamera; babylonCamera.attachControl(mapCanvas, true); babylonCamera.wheelPrecision = 4; babylonCamera.panningSensibility = 125; const mapLight = new BABYLON.HemisphericLight('light', new BABYLON.Vector3(0, 1, 0), babylonScene); /* Interior enclosures expose downward/inward-facing normals. Babylon's default hemispheric groundColor is black, which made ceiling undersides and lower-facing floor geometry render black even though the meshes were valid and two-sided. Give the lower hemisphere real neutral illumination instead of changing geometry normals. */ /* Interior enclosures expose downward/inward-facing normals. Babylon's default hemispheric groundColor is black, which made ceiling undersides and lower-facing floor geometry render black even though the meshes were valid and two-sided. Give the lower hemisphere real neutral illumination instead of changing geometry normals. */ mapLight.diffuse = new BABYLON.Color3(1, 1, 1); mapLight.groundColor = new BABYLON.Color3(.62, .62, .62); mapLight.intensity = .92; babylonScene.ambientColor = new BABYLON.Color3(.12, .12, .12); babylonScene.setRenderingAutoClearDepthStencil(3, true, true, true); babylonEngine.runRenderLoop(() => { /* The enclosure follows the FINAL rendered room/platform transform.  Run this every frame before clipping/camera/render so no later GLTF/layer/live transform can leave walls or ceiling behind. */ syncCurrentAgentEnclosureToRuntime(); updateAgentClipVolume(); updateDroneCameraFollow(); updateHoloEnvironmentEffects(); babylonScene.render(); }); window.addEventListener('resize', () => babylonEngine && babylonEngine.resize()); await reloadGltf(); babylonReady = true; setLiveIndicator('Connected'); })().catch(err => { console.error('3D map load failed', err); setLiveIndicator('3D map unavailable'); babylonLoading = null; throw err; });
    return babylonLoading;
}
/**
 * Handle reload gltf for this part of the Interactive Fiction viewer.
 */
async function reloadGltf() {
    if (!window.BABYLON || !babylonScene)
        return;
    restorePlayerCameraSelf();
    disposeMapEnvironment();
    for (const name of [...babylonSpecialists.keys()])
        disposeMapSpecialist(name);
    babylonSpecialists.clear();
    babylonAgathaCargo = [];
    const old = babylonScene.meshes.filter(m => m.name !== '');
    old.forEach(m => {
        if (m !== babylonCamera)
            m.dispose(false, true);
    });
    babylonRoomNodes.clear();
    babylonRoomNames.clear();
    babylonObjectNodes = [];
    for (const label of babylonCharacterLabels.values()) {
        try {
            label.dispose(false, true);
        }
        catch (_) { }
    }
    babylonCharacterLabels.clear();
    babylonLayerNodes = [];
    babylonConnectionNodes = [];
    babylonDynamicConnectionNodes = [];
    babylonConnectionPaths.clear();
    babylonLastPlayerRoomId = null;
    agathaAnimationToken++;
    agathaMovementQueue = [];
    agathaMovementBusy = false;
    lastMovementSequence = null;
    babylonPlayer = null;
    babylonPlayerSphere = null;
    babylonAgathaLabel = null;
    babylonPovCamera = null;
    mapAgentEnclosureLayer = null;
    mapAgentEnclosureRoomId = '';
    mapAgentEnclosureRoot = null;
    mapLayerSpacingFactor = 1;
    mapFloorScale = 1;
    const result = await BABYLON.SceneLoader.ImportMeshAsync('', '', `${runtimeAssetUrl('world_gltf.gltf')}?t=${Date.now()}`, babylonScene);
    const candidates = [...(result.transformNodes || []), ...(result.meshes || [])];
    const seen = new Set();
    const levels = new Set();
    for (const n of candidates) {
        const owner = metadataOwner(n), md = gltfExtras(owner);
        if (!owner || seen.has(owner.uniqueId) || !md.type)
            continue;
        seen.add(owner.uniqueId);
        if (md.type === 'room' && md.room_id) {
            babylonRoomNodes.set(String(md.room_id), owner);
            const label = String(md.label || '').trim().toLowerCase();
            if (label && !babylonRoomNames.has(label))
                babylonRoomNames.set(label, owner);
        }
        if (md.type === 'object') {
            babylonObjectNodes.push(owner);
            if (String(md.role || '') === 'character')
                ensureMapCharacterLabel(owner, md);
        }
        if (md.type === 'connection')
            babylonConnectionNodes.push(owner);
        if (md.type === 'player') {
            try {
                owner.setEnabled && owner.setEnabled(false);
            }
            catch (_err) { }
        }
        if (md.type !== 'player') {
            babylonLayerNodes.push(registerMapLayerNode(owner, md));
            const layer = mapNodeLayer(md);
            if (layer !== null)
                levels.add(layer);
        }
    }
    mapLayerLevels = [...levels].sort((a, b) => b - a);
    captureMapLayerCenters();
    rebuildMapSectionControls();
    createSectionScenery();
    createRoomLabels();
    babylonPlayer = BABYLON.MeshBuilder.CreateSphere('agent:Agatha', { diameter: 1.05, segments: 16 }, babylonScene);
    const mat = new BABYLON.StandardMaterial('agent-material:Agatha', babylonScene);
    mat.diffuseColor = new BABYLON.Color3(0.086, 0.467, 1);
    mat.emissiveColor = new BABYLON.Color3(0.086, 0.467, 1).scale(.28);
    mat.specularColor = BABYLON.Color3.Black();
    mat.disableDepthWrite = true;
    babylonPlayer.material = mat;
    babylonPlayer.renderingGroupId = 3;
    babylonPlayer.isPickable = false;
    babylonPlayer.alwaysSelectAsActiveMesh = true;
    // This mesh is Agatha, not the human Player.  Keeping `type: player` here
    // made downstream map presentation treat the solver actor as the human.
    babylonPlayer.metadata = { type: 'agent', agent_name: 'Agatha' };
    applyMapLayerSpacingFrame(mapViewMode === 'diagram' ? 0.5 : 1);
    applyMapFloorScaleFrame((mapViewMode === 'diagram' || mapViewMode === 'agent') ? 0 : 1);
    createMapConnectionScenery();
    fitMapCamera();
    if (lastLiveState)
        updateMapLive(lastLiveState);
    createMapEnvironment(); /* Room + projector + sweep beams are ordinary 3D Chess presentation. Build after live actors so beam targets exist. */
    applyMapVisibility();
}
/**
 * Fit map camera to the available presentation bounds.
 */
function fitMapCamera({ sectionView = false, allLevels = false } = {}) {
    if (!babylonScene || !babylonCamera)
        return;
    const rooms = [...babylonRoomNodes.values()].filter(room => { const md = gltfExtras(room), layer = mapNodeLayer(md); return (mapLayerFilter === null || layer === mapLayerFilter) && (!room.isEnabled || room.isEnabled()); });
    if (!rooms.length)
        return;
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
        }
        catch (_err) { }
        const p = room.getAbsolutePosition();
        min = BABYLON.Vector3.Minimize(min, p);
        max = BABYLON.Vector3.Maximize(max, p);
    }
    const extent = max.subtract(min), center = min.add(max).scale(.5);
    babylonCamera.setTarget(center);
    let radius;
    if (sectionView) { /* Fit the isolated floor as tightly as practical in the current viewport.  The horizontal X/Z footprint drives the dollhouse framing; a modest label margin keeps billboards readable. */
        const canvasW = Math.max(1, mapCanvas && mapCanvas.clientWidth || 1), canvasH = Math.max(1, mapCanvas && mapCanvas.clientHeight || 1), aspect = canvasW / canvasH, halfW = Math.max(5, extent.x * .5 + 3), halfD = Math.max(5, extent.z * .5 + 3), halfVertical = Math.max(halfD, halfW / Math.max(.35, aspect)), fov = Math.max(.35, Number(babylonCamera.fov) || .8);
        radius = Math.max(14, (halfVertical / Math.tan(fov * .5)) * 1.40);
    }
    else {
        const span = Math.max(20, extent.length() + 12), baseRadius = Math.max(20, span * .75); /* Keep the established side composition but back farther away so the full stacked board remains centered with breathing room. */
        radius = baseRadius * (allLevels || mapLayerFilter === null ? 1.72 : 1);
    }
    babylonCamera.radius = radius;
    babylonCamera.lowerRadiusLimit = Math.max(2, radius * .02);
    babylonCamera.upperRadiusLimit = Math.max(radius * 2.35, 80);
    babylonCamera.lowerBetaLimit = .03;
    babylonCamera.upperBetaLimit = Math.PI - .03;
}
/**
 * Handle run next agatha movement for this part of the Interactive Fiction viewer.
 */
function runNextAgathaMovement() {
    if (agathaMovementBusy || !babylonScene || !babylonPlayer || !agathaMovementQueue.length)
        return;
    const evt = agathaMovementQueue.shift(), fromId = String(evt.from_room || ''), toId = String(evt.to_room || ''), fromRoom = babylonRoomNodes.get(fromId), toRoom = babylonRoomNodes.get(toId);
    if (!toRoom) {
        runNextAgathaMovement();
        return;
    }
    agathaMovementBusy = true;
    /**
     * Local helper for done within the enclosing viewer operation.
     */
    const done = () => { agathaMovementBusy = false; babylonLastPlayerRoomId = toId; runNextAgathaMovement(); };
    if (fromRoom && fromId !== toId)
        animateAgathaBetweenRooms(fromRoom, toRoom, fromId, toId, done, { duration: agathaMovementQueue.length >= 3 ? 180 : agathaMovementQueue.length ? 300 : 500 });
    else {
        settleAgathaOnRoom(toRoom);
        done();
    }
}
/**
 * Handle teleport agatha to movement for this part of the Interactive Fiction viewer.
 */
function teleportAgathaToMovement(evt) {
    if (!evt)
        return false;
    const toId = String(evt.to_room || ''), room = babylonRoomNodes.get(toId);
    if (!room)
        return false;
    agathaAnimationToken++;
    agathaMovementQueue = [];
    agathaMovementBusy = false;
    settleAgathaOnRoom(room);
    babylonLastPlayerRoomId = toId;
    applyMapVisibility();
    return true;
}
/**
 * Handle consume movement events for this part of the Interactive Fiction viewer.
 */
function consumeMovementEvents(st) {
    const events = Array.isArray(st.movement_events) ? st.movement_events : [];
    if (!events.length) {
        if (lastMovementSequence === null)
            lastMovementSequence = 0;
        return false;
    }
    const ordered = [...events].filter(e => e && Number.isFinite(Number(e.sequence))).sort((a, b) => Number(a.sequence) - Number(b.sequence));
    if (!ordered.length)
        return false;
    const newestEvent = ordered[ordered.length - 1], newest = Number(newestEvent.sequence);
    if (lastMovementSequence === null) {
        lastMovementSequence = newest;
        teleportAgathaToMovement(newestEvent);
        return false;
    }
    const fresh = ordered.filter(evt => Number(evt.sequence) > lastMovementSequence);
    if (!fresh.length)
        return agathaMovementBusy || agathaMovementQueue.length > 0;
    const firstFresh = Number(fresh[0].sequence), sequenceGap = firstFresh > lastMovementSequence + 1;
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
        const currentId = String(babylonLastPlayerRoomId || ''), targetId = String(newestEvent.to_room || ''), route = knownVisualRoomRoute(currentId, targetId, 12);
        if (route.length > 1) {
            for (let i = 0; i < route.length - 1; i++)
                agathaMovementQueue.push({ from_room: route[i], to_room: route[i + 1], sequence: newest });
            runNextAgathaMovement();
            return true;
        }
        teleportAgathaToMovement(newestEvent);
        return false;
    }
    if (agathaMovementQueue.length + fresh.length > 8)
        agathaMovementQueue.splice(0, Math.max(0, agathaMovementQueue.length - 2));
    for (const evt of fresh)
        agathaMovementQueue.push(evt);
    lastMovementSequence = newest;
    runNextAgathaMovement();
    return agathaMovementBusy || agathaMovementQueue.length > 0;
}
/**
 * Ensure map character label exists and matches current runtime state.
 */
function ensureMapCharacterLabel(obj, md) {
    if (!obj || !babylonScene)
        return null;
    const oid = String(md.object_id || md.object_name || obj.uniqueId), existing = babylonCharacterLabels.get(oid);
    if (existing)
        return existing;
    const name = String(md.object_name || 'Character');
    const plane = BABYLON.MeshBuilder.CreatePlane(`character-label:${oid}`, { width: 2.8, height: .52, sideOrientation: BABYLON.Mesh.DOUBLESIDE }, babylonScene);
    plane.billboardMode = BABYLON.Mesh.BILLBOARDMODE_ALL;
    plane.renderingGroupId = 3;
    plane.isPickable = false;
    const tex = new BABYLON.DynamicTexture(`character-label-texture:${oid}`, { width: 560, height: 104 }, babylonScene, false);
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
    plane.metadata = { type: 'character_label', object_id: oid };
    babylonCharacterLabels.set(oid, plane);
    return plane;
}
/**
 * Handle specialist color3 for this part of the Interactive Fiction viewer.
 */
function specialistColor3(raw) {
    try {
        return BABYLON.Color3.FromHexString(String(raw || '#64748b'));
    }
    catch (_err) {
        return BABYLON.Color3.FromHexString('#64748b');
    }
}
/**
 * Dispose map specialist and release its presentation resources.
 */
function disposeMapSpecialist(name) {
    const rec = babylonSpecialists.get(name);
    if (!rec)
        return;
    for (const node of [rec.mesh, rec.label, ...(rec.cargo || [])]) {
        try {
            node && node.dispose && node.dispose(false, true);
        }
        catch (_err) { }
    }
    babylonSpecialists.delete(name);
}
/**
 * Ensure map specialist exists and matches current runtime state.
 */
function ensureMapSpecialist(w) {
    const name = String(w.name || 'Worker'), color = String(w.color || '#64748b'), displayKind = String(w.deployed ? (w.kind || 'search') : 'waiting');
    let rec = babylonSpecialists.get(name);
    if (rec && rec.color === color && rec.displayKind === displayKind)
        return rec;
    if (rec)
        disposeMapSpecialist(name);
    const mesh = BABYLON.MeshBuilder.CreateSphere(`specialist:${name}`, { diameter: 1.05, segments: 16 }, babylonScene);
    const mat = new BABYLON.StandardMaterial(`specialist-material:${name}`, babylonScene);
    mat.diffuseColor = specialistColor3(color);
    mat.emissiveColor = specialistColor3(color).scale(.28);
    mat.specularColor = BABYLON.Color3.Black();
    mat.disableDepthWrite = true;
    mesh.material = mat;
    mesh.renderingGroupId = 3;
    mesh.isPickable = false;
    mesh.alwaysSelectAsActiveMesh = true;
    mesh.metadata = { type: 'specialist', name };
    const label = BABYLON.MeshBuilder.CreatePlane(`specialist-label:${name}`, { width: 5.6, height: 1.05, sideOrientation: BABYLON.Mesh.DOUBLESIDE }, babylonScene);
    label.billboardMode = BABYLON.Mesh.BILLBOARDMODE_ALL;
    label.renderingGroupId = 3;
    label.isPickable = false;
    label.alwaysSelectAsActiveMesh = true;
    label.visibility = 1;
    const tex = new BABYLON.DynamicTexture(`specialist-label-texture:${name}`, { width: 768, height: 144 }, babylonScene, false);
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
    rec = { mesh, label, cargo: [], color, displayKind, heading: null, animationToken: 0, lastDiscontinuity: false };
    babylonSpecialists.set(name, rec);
    return rec;
}
/**
 * Handle known visual room route for this part of the Interactive Fiction viewer.
 */
function knownVisualRoomRoute(fromId, toId, maxHops = 16) {
    fromId = String(fromId || '');
    toId = String(toId || '');
    if (!fromId || !toId || fromId === toId)
        return fromId && toId ? [fromId] : [];
    const adj = new Map();
    for (const key of babylonConnectionPaths.keys()) {
        const split = String(key).split('|');
        if (split.length !== 2)
            continue;
        const [a, b] = split;
        if (!babylonRoomNodes.has(a) || !babylonRoomNodes.has(b))
            continue;
        const arr = adj.get(a) || [];
        if (!arr.includes(b))
            arr.push(b);
        adj.set(a, arr);
    }
    const q = [[fromId, [fromId]]], seen = new Set([fromId]);
    while (q.length) {
        const [cur, path] = q.shift();
        if (path.length - 1 >= maxHops)
            continue;
        for (const next of adj.get(cur) || []) {
            if (seen.has(next))
                continue;
            const np = [...path, next];
            if (next === toId)
                return np;
            seen.add(next);
            q.push([next, np]);
        }
    }
    return [];
}
/**
 * Handle specialist travel polyline for this part of the Interactive Fiction viewer.
 */
function specialistTravelPolyline(fromId, toId, startPos, targetPos) {
    const route = knownVisualRoomRoute(fromId, toId), points = [startPos.clone()];
    if (route.length > 1) {
        for (let i = 0; i < route.length - 1; i++) {
            const seg = babylonConnectionPaths.get(connectionKey(route[i], route[i + 1]));
            if (seg && seg.length > 1) {
                for (const p of seg.slice(1))
                    points.push(new BABYLON.Vector3(p.x, p.y + .525, p.z));
                continue;
            }
            const room = babylonRoomNodes.get(route[i + 1]);
            if (room)
                points.push(new BABYLON.Vector3(room.getAbsolutePosition().x, platformTopWorld(room) + .525, room.getAbsolutePosition().z));
        }
    }
    if (points.length === 1 || BABYLON.Vector3.DistanceSquared(points[points.length - 1], targetPos) > .02)
        points.push(targetPos.clone());
    return { points, hops: Math.max(1, route.length - 1), routable: route.length > 1 };
}
/**
 * Handle sample polyline for this part of the Interactive Fiction viewer.
 */
function samplePolyline(points, t) {
    if (!points || points.length < 2)
        return points && points[0] ? points[0].clone() : null;
    const lengths = [];
    let total = 0;
    for (let i = 0; i < points.length - 1; i++) {
        const d = BABYLON.Vector3.Distance(points[i], points[i + 1]);
        lengths.push(d);
        total += d;
    }
    if (total <= .0001)
        return points[points.length - 1].clone();
    let remain = Math.max(0, Math.min(1, t)) * total;
    for (let i = 0; i < lengths.length; i++) {
        if (remain <= lengths[i] || i === lengths.length - 1)
            return BABYLON.Vector3.Lerp(points[i], points[i + 1], lengths[i] > .0001 ? remain / lengths[i] : 1);
        remain -= lengths[i];
    }
    return points[points.length - 1].clone();
}
/**
 * Handle animate specialist to room for this part of the Interactive Fiction viewer.
 */
function animateSpecialistToRoom(rec, name, fromId, toId, nextMesh, nextLabel) {
    if (!rec || !rec.mesh)
        return;
    const start = rec.mesh.getAbsolutePosition().clone(), travel = specialistTravelPolyline(fromId, toId, start, nextMesh);
    if (!travel.routable && fromId && toId) {
        rec.animationToken = (rec.animationToken || 0) + 1;
        rec.mesh.setAbsolutePosition(nextMesh);
        rec.label.setAbsolutePosition(nextLabel);
        rec.lastDiscontinuity = true;
        return;
    }
    const delta = nextMesh.subtract(start);
    if (delta.lengthSquared() > .0001)
        rec.heading = delta.normalize();
    const token = (rec.animationToken || 0) + 1;
    rec.animationToken = token;
    const started = performance.now(), duration = Math.max(220, Math.min(850, travel.hops * 260)), labelLift = nextLabel.y - nextMesh.y;
    /**
     * Local helper for frame within the enclosing viewer operation.
     */
    const frame = now => {
        if (rec.animationToken !== token)
            return; const raw = Math.min(1, (now - started) / duration), t = easeMapMode(raw), p = samplePolyline(travel.points, t) || BABYLON.Vector3.Lerp(start, nextMesh, t); rec.mesh.setAbsolutePosition(p); rec.label.setAbsolutePosition(new BABYLON.Vector3(p.x, p.y + labelLift, p.z)); if (raw < 1)
            requestAnimationFrame(frame);
        else {
            rec.mesh.setAbsolutePosition(nextMesh);
            rec.label.setAbsolutePosition(nextLabel);
        }
    };
    requestAnimationFrame(frame);
}
/**
 * Update agent cargo from the latest published solver state.
 */
function updateAgentCargo(mesh, holder, count, color) {
    if (!mesh || !babylonScene)
        return;
    holder = holder || [];
    const wanted = Math.max(0, Math.min(8, Number(count) || 0));
    while (holder.length > wanted) {
        const node = holder.pop();
        try {
            node.dispose(false, true);
        }
        catch (_err) { }
    }
    while (holder.length < wanted) {
        const i = holder.length, pip = BABYLON.MeshBuilder.CreateSphere(`inventory-cargo:${mesh.name}:${i}`, { diameter: .24, segments: 8 }, babylonScene), mat = new BABYLON.StandardMaterial(`inventory-cargo-material:${mesh.name}:${i}`, babylonScene);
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
        const a = (i / Math.max(1, holder.length)) * Math.PI * 2, r = .72;
        holder[i].position = new BABYLON.Vector3(Math.cos(a) * r, -.15 + ((i % 2) * .18), Math.sin(a) * r);
        holder[i].setEnabled && holder[i].setEnabled(true);
    }
}
/**
 * Update map specialists from the latest published solver state.
 */
function updateMapSpecialists(st) {
    if (!babylonScene)
        return;
    const active = new Set(), player = (st && st.player_session) || {};
    const workers = [
        ...(player.current_room ? [{name:'Player', color:'#00a7ff', kind:'human', deployed:true,
            room_id:player.current_room, room_name:player.current_location, inventory:player.inventory || []}] : []),
        ...((st && st.specialists) || [])
    ];
    let ordinal = 0;
    for (const w of workers) {
        if (!w)
            continue;
        const room = resolveMapAgentRoom(w, st);
        if (!room)
            continue;
        const name = String(w.name || 'Worker');
        active.add(name);
        const rec = ensureMapSpecialist(w);
        room.computeWorldMatrix && room.computeWorldMatrix(true);
        const p = room.getAbsolutePosition(), md = gltfExtras(room), roomId = String(md.room_id || w.room_id || ''), cell = Math.max(1, Number(md.grid_cell_size || md.grid_cell_width || 8)), top = platformTopWorld(room), angle = (ordinal++ % 6) * (Math.PI / 3), radius = Math.min(cell * .22, 2.2), x = p.x + Math.cos(angle) * radius, z = p.z + Math.sin(angle) * radius, nextMesh = new BABYLON.Vector3(x, top + .525, z), nextLabel = new BABYLON.Vector3(x, top + 1.78, z);
        rec.mesh.scaling.setAll(1);
        rec.roomLayer = mapNodeLayer(md);
        rec.label.scaling.setAll(1);
        rec.mesh.visibility = 1;
        rec.label.visibility = 1;
        const roomChanged = !!rec.lastRoomId && !!roomId && rec.lastRoomId !== roomId;
        if (roomChanged) {
            animateSpecialistToRoom(rec, name, rec.lastRoomId, roomId, nextMesh, nextLabel);
        }
        else if (!rec.animationToken) {
            rec.mesh.setAbsolutePosition(nextMesh);
            rec.label.setAbsolutePosition(nextLabel);
        }
        rec.lastRoomId = roomId || rec.lastRoomId || '';
        const visible = mapLayerFilter === null || rec.roomLayer === null || rec.roomLayer === mapLayerFilter;
        updateAgentCargo(rec.mesh, rec.cargo, (Array.isArray(w.inventory) ? w.inventory : []).length, String(w.color || '#64748b'));
        rec.mesh.setEnabled && rec.mesh.setEnabled(visible);
        rec.label.setEnabled && rec.label.setEnabled(visible);
        for (const pip of rec.cargo || [])
            pip.setEnabled && pip.setEnabled(visible);
    }
    for (const name of [...babylonSpecialists.keys()])
        if (!active.has(name))
            disposeMapSpecialist(name);
}
/**
 * Update map live from the latest published solver state.
 */
function updateMapLive(liveState) {
    if (!babylonScene)
        return;
    const roomId = String(liveState.current_room || ''), room = resolveMapAgentRoom({ room_id: roomId, room_name: liveState.current_location }, liveState), resolvedRoomId = room ? String(gltfExtras(room).room_id || roomId) : roomId, movementActive = consumeMovementEvents(liveState);
    if (room && babylonPlayer && !movementActive) {
        const previousId = babylonLastPlayerRoomId, previousRoom = previousId ? babylonRoomNodes.get(previousId) : null;
        if (previousRoom && previousId !== resolvedRoomId)
            animateAgathaBetweenRooms(previousRoom, room, previousId, resolvedRoomId);
        else
            settleAgathaOnRoom(room);
        babylonLastPlayerRoomId = resolvedRoomId;
    }
    const inventoryByName = new Map(((liveState && liveState.character_inventories) || []).map(row => [String(row && row.name || ''), row || {}])), agathaInv = inventoryByName.get('Agatha') || {}, agathaCount = (Array.isArray(agathaInv.inventory) ? agathaInv.inventory : []).length;
    updateAgentCargo(babylonPlayer, babylonAgathaCargo, agathaCount, '#1677ff');
    const locs = liveState.object_locations || {}, states = liveState.object_states || {};
    for (const obj of babylonObjectNodes) {
        const md = gltfExtras(obj), oid = String(md.object_id || ''), oname = String(md.object_name || md.label || '').trim().toLowerCase(), state = states[oid] || states[oname] || null, liveRoom = state ? String(state.location_room_id || '') : String(locs[oid] || locs[oname] || ''), status = state ? String(state.status || '').toLowerCase() : '', rid = liveRoom || (!state ? String(md.room_id || '') : '');
        if (state && ['inventory', 'contained', 'consumed', 'destroyed'].includes(status)) {
            obj.setEnabled && obj.setEnabled(false);
            const label = babylonCharacterLabels.get(String(md.object_id || md.object_name || obj.uniqueId));
            label && label.setEnabled && label.setEnabled(false);
            continue;
        }
        const target = babylonRoomNodes.get(rid);
        if (target) {
            target.computeWorldMatrix && target.computeWorldMatrix(true);
            const p = target.getAbsolutePosition(), top = platformTopWorld(target);
            obj.setAbsolutePosition(new BABYLON.Vector3(p.x + Number(md.local_x || 0), top + Number(md.local_y || .35), p.z + Number(md.local_z || 0)));
            obj.setEnabled && obj.setEnabled(true);
            if (String(md.role || '') === 'character') {
                obj.scaling.setAll(Math.max(1.35, obj.scaling.x || 1));
                const label = ensureMapCharacterLabel(obj, md);
                if (label) {
                    const op = obj.getAbsolutePosition();
                    label.setAbsolutePosition(new BABYLON.Vector3(op.x, top + 1.75, op.z));
                    label.setEnabled && label.setEnabled(true);
                }
            }
        }
        else if (state) {
            obj.setEnabled && obj.setEnabled(false);
            const label = babylonCharacterLabels.get(String(md.object_id || md.object_name || obj.uniqueId));
            label && label.setEnabled && label.setEnabled(false);
        }
    }
    updateMapSpecialists(liveState);
    if (babylonEnvironmentRoot) {
        const expectedPlayers = environmentPlayerTargets().length, currentPlayers = babylonHoloBeams.filter(r => r.player).length;
        if (expectedPlayers !== currentPlayers)
            rebuildHoloBeams();
    } /* Live state can move the followed room/agent without changing layer spacing.  Re-lock the enclosure immediately, not only on the next render frame. */
    syncCurrentAgentEnclosureToRuntime();
    updateAgentPovCamera(liveState);
    applyMapVisibility();
}

/**
 * Set stage mode and synchronize dependent presentation controls.
 */
async function setStageMode(mode, { persist = true } = {}) {
    stageMode = mode === 'map' || mode === 'session' ? mode : 'graph';
    if (persist) {
        try {
            localStorage.setItem(stageModeStorageKey, stageMode);
        }
        catch (_) { }
    }
    document.body.classList.toggle('map-mode', stageMode === 'map');
    document.body.classList.toggle('session-mode', stageMode === 'session');
    graphTab.classList.toggle('active', stageMode === 'graph');
    mapTab.classList.toggle('active', stageMode === 'map');
    sessionTab && sessionTab.classList.toggle('active', stageMode === 'session');
    if (stageMode === 'map') {
        await ensureBabylon();
        babylonEngine && babylonEngine.resize();
        if (lastLiveState)
            updateMapLive(lastLiveState);
        loadMovementEvents();
        mapCanvas.focus();
    }
    else if (stageMode === 'session') {
        await loadHumanSession();
        renderSession();
        sessionInput && sessionInput.focus();
    }
    else {
        if (lastLiveState)
            updatePlayer(lastLiveState);
        viewport.focus?.();
    }
}
graphTab.addEventListener('click', () => setStageMode('graph')); mapTab.addEventListener('click', () => setStageMode('map')); sessionTab && sessionTab.addEventListener('click', () => setStageMode('session')); mapConnectionsButton && mapConnectionsButton.addEventListener('click', () => { if (stageMode !== 'map') return; toggleMapConnections() ;}); mapRoomLabelsButton && mapRoomLabelsButton.addEventListener('click', () => { if (stageMode !== 'map') return; toggleMapRoomLabels() ;}); mapCharacterLabelsButton && mapCharacterLabelsButton.addEventListener('click', () => { if (stageMode !== 'map') return; toggleMapCharacterLabels() ;}); mapAgentFloorButton && mapAgentFloorButton.addEventListener('click', () => { if (stageMode !== 'map') return; toggleMapAgentSolidFloor() ;}); mapModeChessButton && mapModeChessButton.addEventListener('click', () => { if (stageMode === 'map') setMapViewMode('chess') ;}); mapModeDiagramButton && mapModeDiagramButton.addEventListener('click', () => { if (stageMode === 'map') setMapViewMode('diagram') ;}); mapModePlayerButton && mapModePlayerButton.addEventListener('click', () => { if (stageMode === 'map') setMapViewMode('Player') ;}); mapModeAgathaButton && mapModeAgathaButton.addEventListener('click', () => { if (stageMode === 'map') setMapViewMode('Agatha') ;}); mapModePerotButton && mapModePerotButton.addEventListener('click', () => { if (stageMode === 'map') setMapViewMode('Perot') ;}); mapModeHolmesButton && mapModeHolmesButton.addEventListener('click', () => { if (stageMode === 'map') setMapViewMode('Holmes') ;}); mapModeWatsonButton && mapModeWatsonButton.addEventListener('click', () => { if (stageMode === 'map') setMapViewMode('Watson') ;});

sessionAgentTabs.forEach(btn => btn.addEventListener('click', () => { activeSessionAgent = String(btn.dataset.sessionAgent || 'Player'); sessionHistory.dataset.initialized = ''; renderSession(); if (activeSessionAgent === 'Player') loadPlayerSaves(); sessionInput && sessionInput.focus() ;})); specialistSessionToggles.forEach(btn => btn.addEventListener('click', () => toggleSpecialistSession(String(btn.dataset.specialist || '')))); playerSaveCreate && playerSaveCreate.addEventListener('click', () => playerSaveAction('save')); playerSaveRestore && playerSaveRestore.addEventListener('click', () => playerSaveAction('restore')); playerSaveDelete && playerSaveDelete.addEventListener('click', () => playerSaveAction('delete')); sessionForm && sessionForm.addEventListener('submit', e => { e.preventDefault(); sendHumanMessage(sessionInput && sessionInput.value) ;});
viewport.addEventListener('wheel', e => { if (stageMode !== 'graph') return; e.preventDefault(); const r = viewport.getBoundingClientRect(), px = (e.clientX - r.left) / r.width, py = (e.clientY - r.top) / r.height, f = Math.exp(e.deltaY * .0015), nw = Math.min(base.w * 5, Math.max(base.w / 200, view.w * f)), nh = nw * (view.h / view.w), wx = view.x + px * view.w, wy = view.y + py * view.h; setView({ x: wx - px * nw, y: wy - py * nh, w: nw, h: nh }) ;}, { passive: false }); viewport.addEventListener('mousedown', e => { if (stageMode !== 'graph' || e.button !== 0) return; drag = true; lx = e.clientX; ly = e.clientY; viewport.classList.add('dragging') ;}); window.addEventListener('mousemove', e => { if (stageMode !== 'graph' || !drag) return; const r = viewport.getBoundingClientRect(), dx = (e.clientX - lx) * view.w / r.width, dy = (e.clientY - ly) * view.h / r.height; lx = e.clientX; ly = e.clientY; setView({ x: view.x - dx, y: view.y - dy, w: view.w, h: view.h }) ;}); window.addEventListener('mouseup', () => { drag = false; viewport.classList.remove('dragging') ;}); viewport.addEventListener('dblclick', e => { if (stageMode !== 'graph') return; e.preventDefault(); reset() ;});
runModePlayButton && runModePlayButton.addEventListener('click', () => { activeSessionAgent = 'Agatha'; sessionHistory && (sessionHistory.dataset.initialized = ''); renderSession(); setRunMode('play'); }); runModeSolveButton && runModeSolveButton.addEventListener('click', () => setRunMode('solve'));
generateCardsButton && generateCardsButton.addEventListener('click', generateAllCards);
window.addEventListener('keydown', e => { const target = e.target, tag = String(target && target.tagName || '').toLowerCase(), editing = !!(target && (target.isContentEditable || tag === 'input' || tag === 'textarea' || tag === 'select')); if (editing) return; const k = String(e.key || '').toLowerCase(); if (k === 'tab' && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); toggleGameMode(); return ;} if (k === 'l' && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); toggleUiTheme(); return ;} if (k === 'f1') { e.preventDefault(); setStageMode('graph'); return ;} if (k === 'f2') { e.preventDefault(); setStageMode('map'); return ;} if (k === 'f3') { e.preventDefault(); setStageMode('session'); return ;} const digitMatch = /^Digit([0-9])$/.exec(String(e.code || '')); if (stageMode === 'map') { if (e.ctrlKey && digitMatch && Number(digitMatch[1]) <= 9) { e.preventDefault(); isolateMapLayerOrdinal(Number(digitMatch[1])); return ;} if (k === 'c' && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); toggleMapConnections(); return ;} if (k === 'escape') { e.preventDefault(); resetAllMapView(); return ;} return ;} if (k === 'escape') { e.preventDefault(); reset(); return ;} if (e.ctrlKey || e.metaKey || e.altKey) return; if (e.shiftKey && digitMatch) { const idx = Number(digitMatch[1]); const subs = panelData[activePanel] || []; if (idx < subs.length) { e.preventDefault(); switchSubtype(idx); return ;} } if (!e.shiftKey && /^[0-8]$/.test(k)) { e.preventDefault(); switchPanel(panelKeys[Number(k)]); return ;} const sx = view.w * .08, sy = view.h * .08; let dx = 0, dy = 0; if (k === 'a' || k === 'arrowleft') dx = -sx; else if (k === 'd' || k === 'arrowright') dx = sx; else if (k === 'w' || k === 'arrowup') dy = -sy; else if (k === 's' || k === 'arrowdown') dy = sy; else if (k === '+' || k === '=') { const f = .8, cx = view.x + view.w / 2, cy = view.y + view.h / 2, nw = view.w * f, nh = view.h * f; setView({ x: cx - nw / 2, y: cy - nh / 2, w: nw, h: nh }); e.preventDefault(); return ;} else if (k === '-' || k === '_') { const f = 1.25, cx = view.x + view.w / 2, cy = view.y + view.h / 2, nw = view.w * f, nh = view.h * f; setView({ x: cx - nw / 2, y: cy - nh / 2, w: nw, h: nh }); e.preventDefault(); return ;} else return; e.preventDefault(); setView({ x: view.x + dx, y: view.y + dy, w: view.w, h: view.h }) ;}); window.addEventListener('resize', () => { fitMapControlsSingleRow(); layoutFrames(); if (lastLiveState) updatePlayer(lastLiveState) ;});/**
 * Load presentation configuration from its runtime or persisted presentation source.
 */
async function loadPresentationConfiguration() {
    if (presentationConfigurationLoading)
        return presentationConfigurationLoading;
    presentationConfigurationLoading = (async () => {
        if (!runtimeAssetBase())
            await reloadRuntimeBootstrap();
        let configOk = false, runtimeOk = false;
        try {
            const [cfgRes, runRes] = await Promise.all([
                fetch(`${runtimeAssetUrl('current_state_config.json')}?t=${Date.now()}`, { cache: 'no-store' }),
                fetch(`${runtimeAssetUrl('current_state_runtime.json')}?t=${Date.now()}`, { cache: 'no-store' })
            ]);
            if (cfgRes.ok) {
                presentationConfig = await cfgRes.json();
                configOk = true;
            }
            if (runRes.ok) {
                runtimePresentation = await runRes.json();
                runtimeOk = true;
            }
        }
        catch (_err) {
            /* file:// commonly wins the startup race against the traversal server.
               Keep this retryable; loadLiveState() retries as soon as heartbeat works. */
        }
        const title = document.getElementById('story-title');
        if (title && runtimePresentation.story_title)
            title.textContent = runtimePresentation.story_title;
        if (runtimeOk)
            pageMajorRevision = Number(runtimePresentation.major_revision || 0);
        const pipeline = String(runtimePresentation.pipeline_revision || '');
        if (pipeline) {
            document.body.dataset.ifPipelineRevision = pipeline;
            const meta = document.querySelector('meta[name="cinterforge-if-pipeline"]');
            if (meta)
                meta.content = pipeline;
        }
        if (configOk) {
            activeMapCategory = String(presentationConfig.default_map_category || '3d');
            presentationConfigurationLoaded = true;
            const solutionTab = document.getElementById('solutions-panel-tab');
            if (solutionTab) solutionTab.textContent = uiString('solution_panel_label');
            updateRunModeControls(lastLiveState || {});
        }
        renderMapCategories();
        renderMapContextControls();
        return presentationConfigurationLoaded;
    })();
    try {
        return await presentationConfigurationLoading;
    }
    finally {
        presentationConfigurationLoading = null;
    }
}
/**
 * Handle bootstrap viewer for this part of the Interactive Fiction viewer.
 */
async function bootstrapViewer() {
    await loadPresentationConfiguration();
    await refreshMajorSurfaces(pageMajorRevision, true);
    applyInlineSvgTheme(graphSvg, darkUi);
    renderInventory({ character_inventories: [] });
    loadPanelData(() => switchPanel(activePanel));
    layoutFrames();
    setStageMode(stageMode, { persist: false });
    loadLiveState();
    loadMovementEvents();
    // Solve keeps the established one-second browser heartbeat. Play is a
    // deterministic visual replay, so poll its command publication quickly enough
    // to display every completed turn instead of skipping intermediate rooms.
    const scheduleLiveStatePoll = () => {
        const mode = String((lastLiveState && lastLiveState.run_mode) || 'idle').toLowerCase();
        const delay = mode === 'play' ? 100 : 1000;
        setTimeout(async () => {
            await loadLiveState();
            scheduleLiveStatePoll();
        }, delay);
    };
    scheduleLiveStatePoll();
    // Solve retains its one-second Session cadence. Play Session refresh is
    // command-synchronous in loadLiveState so no command/output pair can be
    // skipped between timer ticks.
    setInterval(() => {
        const mode = String((lastLiveState && lastLiveState.run_mode) || 'idle').toLowerCase();
        if (mode !== 'play') loadHumanSession();
    }, 1000);
    setInterval(loadMovementEvents, 100);
}
bootstrapViewer();

/** Switch World between Player's private game knowledge and Agatha's solver knowledge. */
worldOwnerTabs.forEach(button => button.addEventListener('click', () => {
    activeWorldOwner = String(button.dataset.worldOwner || 'Player');
    worldOwnerTabs.forEach(candidate => candidate.classList.toggle('active', candidate === button));
    renderPropertyPanel(lastLiveState || {});
}));


(function initializeUnifiedGameSelector(){
    const ports = window.CINTERFORGE_IF_CONTROL_PORTS || null; if (!ports || document.getElementById('ifplayer-game-select')) return;
    const labels={cca:uiString('game_cca_agent','CCA — Agatha'),zork1:uiString('game_zork1_agent','Zork I — Holmes'),zork2:uiString('game_zork2_agent','Zork II — Perot'),zork3:uiString('game_zork3_agent','Zork III — Watson')};
    const wrap=document.createElement('label'); wrap.id='ifplayer-game-switcher'; wrap.style.cssText='position:fixed;top:6px;left:50%;transform:translateX(-50%);z-index:10000';
    const select=document.createElement('select'); select.id='ifplayer-game-select'; select.title=uiString('active_game_title','Active IF game');
    Object.keys(ports).forEach(k=>{const o=document.createElement('option');o.value=k;o.textContent=labels[k]||k;select.appendChild(o);}); select.value=String(window.CINTERFORGE_IF_ACTIVE_GAME||'cca');
    select.addEventListener('change', async()=>{ window.CINTERFORGE_IF_ACTIVE_GAME=select.value; window.CINTERFORGE_IF_CONTROL_PORT=Number(ports[select.value]||0); selectedSpatialRoomId=''; unifiedSpatialScene=null; lastLiveState=null; lastTopologyRevision=null; sessionEvents=[]; sessionLastEventId=0; panelData={}; setLiveIndicator(`${uiString('active_game_status','Active')}: ${labels[select.value]||select.value}`); try { await refreshMajorPresentation(true); } catch(e) { console.error(e); } });
    wrap.appendChild(select); document.body.appendChild(wrap);
})();
