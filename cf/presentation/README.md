# Interactive Fiction Presentation

This directory is the static browser presentation layer for the Interactive Fiction runtime. It intentionally contains no Python. The engine owns solver/game state and publishes compact JSON, SVG, and glTF artifacts; the files here decide how those artifacts are displayed and interacted with.

## Source files

- `current_state.html` is the static viewer shell staged under the STORY `SVG/` directory.
- `current_state_root.html` is the root compatibility launcher that points at the staged viewer with relative paths.
- `viewer.js` owns browser behavior: Graph/Map/Session stage switching, panel rendering, Map camera/view controls, Agent selection, Session interaction, live-state polling, and reconnect behavior.
- `current_state.css` owns layout, Photoshop-inspired panel tabs/tool rail, CR80 card presentation, and light/dark semantic color variables.
- `current_state_config.json` owns human-editable presentation organization such as Agent order and the Map category/context tab hierarchy.

## Runtime data boundary

The browser never treats presentation state as canonical game knowledge. Runtime feeds are generated beside the staged viewer and include `current_state_runtime.json`, `current_state_panels.json`, `current_state_live.json`, `current_movement.json`, `current_state.svg`, and `current_gltf.gltf`.

The viewer is normally opened as a `file://` artifact. Browsers do not allow ordinary `fetch()` of sibling local JSON, so runtime feeds are exposed through the traversal loopback control server's `/ui/` namespace. The only generated bootstrap value needed by the static viewer is the ephemeral control port. The configuration loader is deliberately retryable: the file shell can open before the server is listening, and the first successful heartbeat must also recover `current_state_config.json` so Map tabs are never left empty after connectivity returns.

All persistent/source asset references remain relative. Do not introduce machine-specific paths into HTML, JSON, CSS, JavaScript, canonical graph data, or session data.

## Map controls

Map controls use two Photoshop-style tab rows. The top categories are `Floors`, `3D`, `Agents`, and `Complications`. The second row is contextual and is populated from `current_state_config.json`: floor selectors, Chess/Diagram, Agatha/Perot/Holmes/Watson, or complication toggles respectively.

## Agent artwork

`../media/agents/agatha.png`, `perot.png`, `holmes.png`, and `watson.png` are the authoritative Agent portraits. Thumbnail initialization extracts the bulk atlas first and then synchronizes these four portraits over any Agent atlas cells. The UI references the staged `Thumbnails/Agents/*.png` paths so the toolbox, Agent card, and exported cards use the same identity artwork.

## Theme and accessibility

Light and dark mode use semantic CSS custom properties rather than assuming a color readable on both backgrounds. Room accents, Agent/object accents, Session speaker names, muted metadata, progress labels, tabs, and card-title foregrounds must use theme variables. When adding a new semantic color, define both light and dark values unless one value has demonstrably sufficient contrast in both modes.

## Card geometry

Agent, Room, and Current Object cards are CR80 landscape cards. Preserve the exact CSS aspect ratio `85.60 / 53.98`; resize uniformly only and never stretch cards to consume panel space.

## Source formatting conventions

The presentation sources are intentionally maintained as ordinary, human-readable files rather than generated strings. `viewer.js` uses descriptive state/DOM names, section comments, and a JSDoc block for every named function or local named function expression. `current_state.css` keeps one declaration per line and groups behavior by visible UI responsibility. The HTML shell is expanded and indented so the DOM contract can be inspected without first running a generator.

`current_state_config.json` is strict JSON, so it cannot contain JavaScript-style comments. Its top-level `documentation` object carries human-editable field guidance while remaining valid JSON. Unknown configuration fields are ignored by the viewer.
