//========= Copyright 2025+, CinterForge, Inc. All rights reserved. ============
//
// IFPlayer presentation shared state / compatibility bootstrap
// ---------------------------------------------------------------------------
// This file is intentionally small after the presentation refactor.  It defines
// the shared DOM references and page-scoped state used by the CIFPlayer* classes.
// Behavioral methods belong in presentation/js/, one subsystem class per file.
//
// The globals retained here are compatibility state for the existing generated
// ifplayer.html and for method aliases exposed by the class files.  New
// behavior should not be added here; place it on the owning CIFPlayer class.
// Static presentation tables belong in presentation/data/viewer.json rather than
// being reintroduced as JavaScript constants.
//
//=============================================================================
const ifRootElement = document.querySelector('#if_root');
function ifGetElementById(id) {
    if (!ifRootElement) return null;
    if (id === 'if_root') return ifRootElement;
    return ifRootElement.querySelector(`#${id}`);
}
function ifQuerySelectorAll(selector) {
    return ifRootElement ? ifRootElement.querySelectorAll(selector) : [];
}
function ifQuerySelector(selector) {
    return ifRootElement ? ifRootElement.querySelector(selector) : null;
}

let IFPLAYER_ACTOR_GAMES = {};
let IFPLAYER_GAME_STORY_PREFIX = {};
let unifiedWorldStates = window.CINTERFORGE_IF_STARTUP_STATES || {};
let unifiedWorldStatesPrimed = Object.keys(unifiedWorldStates).length > 0;
let babylonUnifiedActors = new Map();
let babylonUnifiedRoomContents = new Map();
const roomBrowserVisibilityState = new Map();
let propertyTabCountRefreshToken = 0;
let lastInventoryRenderSignature = "";
const viewport = ifGetElementById('viewport');
const playerMarker = ifGetElementById('player-marker');
const specialistOverlay = ifGetElementById('specialist-overlay');
const sessionConsole = ifGetElementById('session-console');
const sessionHistory = ifGetElementById('session-history');
const sessionQuestions = ifGetElementById('session-questions');
const sessionForm = ifGetElementById('session-form');
const sessionInput = ifGetElementById('session-input');
const sessionSend = ifGetElementById('session-send');

const sessionConnection = ifGetElementById('session-connection');
const sessionTitle = ifGetElementById('session-title');
const sessionAgentTabs = [...ifQuerySelectorAll('.session-agent-tab')];
const specialistSessionToggles = [...ifQuerySelectorAll('.specialist-session-toggle')];
const specialistSessionControls = ifGetElementById('specialist-session-controls');
const inventoryAgentTabs = [...ifQuerySelectorAll('#inventory-tabs .inventory-tab')];
const playerSaveControls = ifGetElementById('player-save-controls');
const playerSaveSelect = ifGetElementById('player-save-select');
const playerNewGame = ifGetElementById('player-new-game');
const playerSaveCreate = ifGetElementById('player-save-create');
const playerSaveRestore = ifGetElementById('player-save-restore');
const playerSaveDelete = ifGetElementById('player-save-delete');
const liveIndicator = ifGetElementById('live-indicator');
const traversalPauseButton = ifGetElementById('traversal-pause');
const runModePlayButton = ifGetElementById('run-mode-play');
// Solve UI is intentionally absent. The runtime/solver implementation remains available for future use.
const runModeSolveButton = ifGetElementById('run-mode-solve');
const sessionLeadStatus = ifGetElementById('session-lead-status');
const generateCardsButton = ifGetElementById('generate-cards');
const saveWorldButton = ifGetElementById('save-world');
const undoSpatialButton = ifGetElementById('undo-spatial');
const topObjectsProgress = ifGetElementById('top-objects-progress');
const topWorldProgressLabel = ifGetElementById('top-world-progress-label');
const topPlayerObjectsProgress = ifGetElementById('top-player-objects-progress');
const topPlayerRoomsProgress = ifGetElementById('top-player-rooms-progress');
const topPlayerScoreProgress = ifGetElementById('top-player-score-progress');
const worldOwnerTabs = [...ifQuerySelectorAll('.world-owner-tab')];
let activeWorldOwner = 'Player';
const topRoomsProgress = ifGetElementById('top-rooms-progress');
const topScoreProgress = ifGetElementById('top-score-progress');
const topRunTimeProgress = ifGetElementById('top-run-time-progress');
const bottomExplorerStatus = ifGetElementById('bottom-explorer-status');
const bottomResponse = ifGetElementById('bottom-response');
const inventoryPanel = ifGetElementById('inventory-panel');
const inventoryFrame = ifGetElementById('inventory-frame');
const inventoryLegend = ifGetElementById('inventory-legend');
const inventoryKeyhint = ifGetElementById('inventory-keyhint');
const propertyPanel = ifGetElementById('property-panel');
const propertyFrame = ifGetElementById('property-frame');
const propertyLegend = ifGetElementById('property-legend');
const propertySubtabs = ifGetElementById('property-subtabs');
let graphSvg = viewport.querySelector('svg');
let sessionEvents = [];
let sessionLastEventId = 0;
let sessionPendingQuestions = [];
let sessionLoading = false;
let playerCommandInFlight = false;
// Player commands are transactional. Once the POST publishes a completed VM
// snapshot, an older heartbeat that was already in flight must not roll the
// Session presentation back to the pre-command restore state.
let playerSessionCommandFloor = 0;
let activeSessionAgent = 'Player';
let vocabularyGroups = [];
let vocabularyLoading = false;
let vocabularyFilter = '';
let selectedVocabularyWorldId = '';
let learningRows = [];
let learningSources = [];
let learningsLoading = false;
let learningSource = 'All';
const panelKeys = ['status', 'rooms', 'objects', 'saves', 'puzzles', 'grammar', 'vocabulary', 'learnings'];
let activePanel = 'status';
let activeSubtype = {};
let panelData = {};
let panelDataByGame = {};
let worldDataByGame = {};
let worldDataDirty = false;
let lastLiveState = null;
let lastAcknowledgedPlaySequence = 0;
let lastExplorationStatus = '';
let lastTopologyRevision = null;
let pageMajorRevision = 0;
let majorRefreshPromise = null;
let gameMode = false;
let ifplayerSettings = (window.CINTERFORGE_IFPLAYER_SETTINGS && typeof window.CINTERFORGE_IFPLAYER_SETTINGS === 'object')
    ? window.CINTERFORGE_IFPLAYER_SETTINGS
    : {};
let runtimePresentation = {};
let activeMapCategory = '3d';
let presentationConfigurationLoaded = false;
let presentationConfigurationLoading = null;
let unifiedSpatialScene = null;
let selectedSpatialRoomId = '';
let selectedSpatialGroupId = '';
let selectedSpatialFloorKey = ''; // game:semantic-layer; floor label selection is independent of disclosure state
/* Current Selection is the permanent map-edit selection. It is never intentionally empty. */
window.currentSpatialSelectionIds = window.currentSpatialSelectionIds instanceof Set ? window.currentSpatialSelectionIds : new Set();
let babylonCurrentSelectionBounds = null;
let spatialFineTune = false;
let spatialDirty = false;
let loadedSpatialRoomDefaults = new Map();
let loadedSpatialGroupDefaults = new Map();
const ALL_SPATIAL_GROUP_PREFIX = '__all__:';
let objectTypeLabels = {};
let objectTypeColors = {};
let objectTypeOrder = [];
let mapStateLegend = [];
let activeInventoryCharacter = 'Player';
const selectedInventoryObjectByAgent = new Map();
let base = graphSvg.viewBox && graphSvg.viewBox.baseVal ? { x: graphSvg.viewBox.baseVal.x, y: graphSvg.viewBox.baseVal.y, w: graphSvg.viewBox.baseVal.width, h: graphSvg.viewBox.baseVal.height } : { x: 0, y: 0, w: 1200, h: 800 }, view = { ...base }, drag = false, lx = 0, ly = 0;
const roomBrowserUiStateKey = 'cinterforge.if.worldBrowserOpenState.v1';
const loadRoomBrowserUiState = () => { try { const raw=JSON.parse(localStorage.getItem(roomBrowserUiStateKey)||'{}'); return {details:new Map(Object.entries(raw.details||{})),groups:new Map(Object.entries(raw.groups||{}))}; } catch(_) { return {details:new Map(),groups:new Map()}; } };
const persistRoomBrowserUiState = () => { try { localStorage.setItem(roomBrowserUiStateKey,JSON.stringify({details:Object.fromEntries(roomBrowserOpenState),groups:Object.fromEntries(roomBrowserGroupOpenState)})); } catch(_) {} };
const _roomBrowserUiState=loadRoomBrowserUiState();
const roomBrowserOpenState = _roomBrowserUiState.details;
const roomBrowserGroupOpenState = _roomBrowserUiState.groups;
const roomBrowserScrollState = { listTop: 0, detailTop: 0 };
let roomBrowserRenderToken = 0;
const stageModeStorageKey = 'cinterforge.if.stageMode'; let stageMode = 'session', babylonReady = false, babylonLoading = null, babylonNamespace = null, babylonEngine = null, babylonRenderLoop = null, babylonScene = null, babylonCamera = null, babylonPlayer = null, babylonPlayerSphere = null, babylonAgathaLabel = null, babylonRoomNodes = new Map(), babylonRoomNames = new Map(), babylonObjectNodes = [], babylonCharacterLabels = new Map(), babylonLayerNodes = [], babylonConnectionNodes = [], babylonConnectionPaths = new Map(), babylonDynamicConnectionNodes = [], babylonSpecialists = new Map(), babylonAgathaCargo = [], babylonLastPlayerRoomId = null, agathaAnimationToken = 0, agathaMovementQueue = [], agathaMovementBusy = false, lastMovementSequence = null, mapLayerLevels = [], mapLayerFilter = null, mapConnectionsVisible = true, mapRoomLabelsVisible = true, mapCharacterLabelsVisible = true, mapAgentSolidFloorVisible = true, mapCheckerboardsVisible = true, mapViewMode = 'chess', mapAgentViewName = '', mapAgentEnclosureLayer = null, mapAgentEnclosureRoomId = '', mapAgentEnclosureRoot = null, mapLayerSpacingFactor = 1, mapLayerSpacingSetting = 1, mapFloorRelativeOffsets = new Map(), mapFloorRelativeScales = new Map(), mapCheckerboardCellCounts = null, mapFloorNames = new Map(), mapAuthoredFloors = new Map(), mapFloorScale = 1, mapLayerOriginalCenters = new Map(), mapLayerCenterY = 0, mapLayerSpacingAnimationToken = 0, mapFloorAnimationToken = 0, mapCameraAnimationToken = 0, babylonPovCamera = null, mapDroneFollowName = '', mapDroneOrbitYaw = 0, mapDroneElevation = .78, mapDroneRadius = 9, mapDroneFreeLook = false, mapDronePointerBound = false, mapDroneDragging = false, mapDroneLastX = 0, mapDroneLastY = 0, mapDroneLastFollowTime = 0, agathaTravelHeading = null, mapAgentClipBounds = null, babylonEnvironmentRoot = null, babylonEnvironmentMeshes = [], babylonHoloBeams = [], babylonHoloProjectorOrigin = null, mapHiddenPlayerVisual = null, babylonUnifiedAxisWidget = null;
let darkUi = true, themedObjectUrls = new WeakMap(), themeSvgOriginals = new WeakMap();
let mapSectionPalette = [];
const mapCanvas = ifGetElementById('map-canvas'), graphTab = ifGetElementById('graph-tab'), mapTab = ifGetElementById('map-tab'), codeTab = ifGetElementById('code-tab'), sessionTab = ifGetElementById('session-tab'), objaverseTab = ifGetElementById('objaverse-tab'), mapConnectionsButton = ifGetElementById('map-connections'), mapRoomLabelsButton = ifGetElementById('map-room-labels'), mapCharacterLabelsButton = ifGetElementById('map-character-labels'), mapAgentFloorButton = ifGetElementById('map-agent-floor'), mapCheckerboardsButton = ifGetElementById('map-checkerboards'), mapModeChessButton = ifGetElementById('map-mode-chess'), mapModeDiagramButton = ifGetElementById('map-mode-diagram'), mapModePlayerButton = ifGetElementById('map-mode-player'), mapModeAgathaButton = ifGetElementById('map-mode-agatha'), mapModePerotButton = ifGetElementById('map-mode-perot'), mapModeHolmesButton = ifGetElementById('map-mode-holmes'), mapModeWatsonButton = ifGetElementById('map-mode-watson'), mapSectionButtonHost = ifGetElementById('map-section-buttons'), mapFloorSpacingControl = ifGetElementById('map-floor-spacing-control'), mapFloorSpacingSlider = ifGetElementById('map-floor-spacing-slider'), mapFloorSpacingInput = ifGetElementById('map-floor-spacing'), mapFloorSpacingLabel = ifGetElementById('map-floor-spacing-label'), mapFloorAuthoringControl = ifGetElementById('map-floor-authoring-control'), mapFloorOffsetControl = ifGetElementById('map-floor-offset-control'), mapFloorOffsetSlider = ifGetElementById('map-floor-offset-slider'), mapFloorOffsetInput = ifGetElementById('map-floor-offset'), mapFloorOffsetLabel = ifGetElementById('map-floor-offset-label'), mapFloorScaleXControl = ifGetElementById('map-floor-scale-x-control'), mapFloorScaleXSlider = ifGetElementById('map-floor-scale-x-slider'), mapFloorScaleXInput = ifGetElementById('map-floor-scale-x'), mapFloorScaleZControl = ifGetElementById('map-floor-scale-z-control'), mapFloorScaleZSlider = ifGetElementById('map-floor-scale-z-slider'), mapFloorScaleZInput = ifGetElementById('map-floor-scale-z'), mapFloorSelector = ifGetElementById('map-floor-selector'), mapFloorNameInput = ifGetElementById('map-floor-name'), mapFloorAddButton = ifGetElementById('map-floor-add'), mapFloorRemoveButton = ifGetElementById('map-floor-remove'), mapControls = ifGetElementById('map-controls'); let mapSectionButtons = [];
