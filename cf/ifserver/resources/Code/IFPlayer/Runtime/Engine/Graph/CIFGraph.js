/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIFGraph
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
// CIFGraph
// ---------------------------------------------------------------------------
// Owns the lightweight 2D graph viewport behavior used by IFPlayer presentation.
// It manages the SVG view box, reset/fit behavior, refreshes major graph surfaces,
// and binds room-browser detail interactions that belong to graph navigation.
//
// The graph is a visualization of authoritative structural topology; zooming,
// panning, selecting, or refreshing it must not change the underlying game map.
// Babylon-specific 3D behavior is intentionally kept in CIFMapRuntime.
//
//=============================================================================
class CIFGraph {
    /**
     * normalizeEmbeddedSvgPresentation()
     *
     * The embedded CinterForge Lobby shares a document/CSS cascade with IFPlayer.
     * Stamp the few SVG properties that must be identical to standalone as inline
     * !important declarations so generic host svg/path/filter rules cannot alter
     * graph geometry, connector legibility, or color compositing.
     */
    static applyLogicalGraphTheme(root, dark=darkUi) {
        if (!root) {
            return;
        }
        // Graphviz's DOT source uses a deliberate dark baseline. The generic SVG
        // theme helper only swaps literal black/white, so those semantic grays
        // otherwise survive when IFPlayer switches to Light mode. Theme only the
        // untouched Graphviz baseline values; live room/agent colors are left alone.
        const setIfBaseline = (el, attr, darkValue, lightValue) => {
            if (!el) {
                return;
            }
            const value=String(el.getAttribute(attr)||'').trim().toLowerCase();
            const baselines=new Set([String(darkValue).toLowerCase(),String(lightValue).toLowerCase()]);
            if (baselines.has(value)) {
                el.setAttribute(attr, dark ? darkValue : lightValue);
            }
        };
        for (const node of root.querySelectorAll('g.node')) {
            // Untouched Graphviz cells are presentation chrome, not authored/live
            // room-state colors.  Stamp their contrast explicitly because Graphviz
            // may serialize the same colors as names, hex, rgb(), or `none`; trying
            // to recognize only two literal baseline strings caused invisible text
            // and cells in Safari.  Once live room presentation has claimed a node,
            // leave its fill/text alone so visited/frontier/completed colors survive.
            const hasLiveRoomPresentation = !!node.dataset.mapState;
            if (!hasLiveRoomPresentation) {
                const cell=node.querySelector('polygon, path, ellipse');
                if (cell) {
                    cell.setAttribute('fill', dark ? '#ffffff' : '#000000');
                    cell.setAttribute('fill-opacity', '1');
                    cell.setAttribute('stroke', dark ? '#aab2bd' : '#66717d');
                }
                for (const text of node.querySelectorAll('text'))
                    text.setAttribute('fill', dark ? '#000000' : '#ffffff');
            }
        }
        // Graphviz's default connector presentation is black. The IF graph canvas
        // is black in Dark mode, so preserve the frozen edge geometry but own its
        // contrast explicitly in the shared theme path (editor and embedded alike).
        for (const edge of root.querySelectorAll('g.edge path, g.edge polyline')) {
            edge.setAttribute('stroke', dark ? '#7f8a96' : '#65707c');
            edge.setAttribute('fill', 'none');
            edge.style.setProperty('stroke', dark ? '#7f8a96' : '#65707c', 'important');
            edge.style.setProperty('fill', 'none', 'important');
            edge.style.setProperty('vector-effect', 'non-scaling-stroke', 'important');
        }
        for (const arrow of root.querySelectorAll('g.edge polygon')) {
            arrow.setAttribute('stroke', dark ? '#7f8a96' : '#65707c');
            arrow.setAttribute('fill', dark ? '#7f8a96' : '#65707c');
            arrow.style.setProperty('stroke', dark ? '#7f8a96' : '#65707c', 'important');
            arrow.style.setProperty('fill', dark ? '#7f8a96' : '#65707c', 'important');
        }
        root.style.setProperty('background-color', dark ? '#000000' : '#ffffff', 'important');
        const viewport=document.getElementById('viewport');
        if (viewport) {
            viewport.style.setProperty('background', dark ? '#000000' : '#ffffff', 'important');
        }
    }

    static normalizeEmbeddedSvgPresentation(root, dark=darkUi) {
        if (!root || !window.CINTERFORGE_IFPLAYER_EMBEDDED) {
            return;
        }
        root.style.setProperty('filter', 'none', 'important');
        root.style.setProperty('mix-blend-mode', 'normal', 'important');
        root.style.setProperty('forced-color-adjust', 'none', 'important');
        root.style.setProperty('background-color', dark ? '#000000' : '#ffffff', 'important');
        // Graphviz emits a full-canvas polygon as the first child of g.graph.
        // In embedded CinterForge that presentation attribute participates in the
        // host document's SVG cascade and was being painted with the opposite
        // Light/Dark backdrop from standalone Safari.  Pin only the graph canvas
        // itself after theme conversion; node/edge colors still come from the
        // normal shared IFPlayer theme code.
        const graphBackdrop = root.querySelector('g.graph > polygon:first-child');
        if (graphBackdrop) {
            graphBackdrop.setAttribute('fill', dark ? 'black' : 'white');
            graphBackdrop.style.setProperty('fill', dark ? '#000000' : '#ffffff', 'important');
            graphBackdrop.style.setProperty('forced-color-adjust', 'none', 'important');
        }
        for (const el of root.querySelectorAll('*')) {
            el.style.setProperty('filter', 'none', 'important');
            el.style.setProperty('mix-blend-mode', 'normal', 'important');
        }
        // CinterForge's host stylesheet shares this document and contains generic
        // SVG presentation rules. SVG presentation attributes lose to those CSS
        // declarations, which is why the exact same graph code looked correct in
        // standalone legacy standalone but reverted to dark cells/text in the embedded Lobby.
        // Preserve the shared theme result by pinning ONLY the already-resolved
        // Graphviz node chrome as inline !important CSS at the embed boundary.
        // Live room-state nodes remain owned by their runtime presentation.
        for (const node of root.querySelectorAll('g.node')) {
            if (node.dataset.mapState) {
                continue;
            }
            const cell=node.querySelector('polygon, path, ellipse');
            if (cell) {
                cell.style.setProperty('fill', dark ? '#ffffff' : '#000000', 'important');
                cell.style.setProperty('fill-opacity', '1', 'important');
                cell.style.setProperty('stroke', dark ? '#aab2bd' : '#66717d', 'important');
            }
            for (const text of node.querySelectorAll('text'))
                text.style.setProperty('fill', dark ? '#000000' : '#ffffff', 'important');
        }
        // Graphviz's default edge stroke/arrowhead is black. The embedded IF
        // graph uses a black canvas, so relying on the SVG presentation defaults
        // makes otherwise-valid connectors disappear black-on-black. Pin only
        // connector presentation here; topology and Graphviz geometry stay frozen.
        for (const edge of root.querySelectorAll('g.edge path, g.edge polyline')) {
            edge.style.setProperty('vector-effect', 'non-scaling-stroke', 'important');
            edge.style.setProperty('stroke-width', '1.6px', 'important');
            edge.style.setProperty('stroke', dark ? '#7f8a96' : '#65707c', 'important');
        }
        for (const arrow of root.querySelectorAll('g.edge polygon')) {
            arrow.style.setProperty('stroke', dark ? '#7f8a96' : '#65707c', 'important');
            arrow.style.setProperty('fill', dark ? '#7f8a96' : '#65707c', 'important');
        }
    }

    static setView(v) {
        view = { x: v.x, y: v.y, w: Math.max(base.w / 200, v.w), h: Math.max(base.h / 200, v.h) };
        graphSvg.setAttribute('viewBox', `${view.x} ${view.y} ${view.w} ${view.h}`);
        if (lastLiveState)
            requestAnimationFrame(() => updatePlayer(lastLiveState));
    }

    static reset() {
        setView(base);
    }

    static async _loadFrozenGraphSvg(url) {
        const response=await fetch(`${url}?t=${Date.now()}`, {cache:'no-store'});
        if (!response.ok) {
            throw new Error(`frozen Graphviz SVG HTTP ${response.status}`);
        }
        const text=await response.text();
        const doc=new DOMParser().parseFromString(text,'image/svg+xml');
        const svg=doc.documentElement;
        if(!svg || String(svg.nodeName||'').toLowerCase()!=='svg' || doc.querySelector('parsererror'))
            throw new Error('frozen Graphviz SVG is invalid');
        return document.importNode(svg,true);
    }

    static async _buildSourceProjectGraphSvg() {
        let data=null;
        const localFiles=window.CINTERFORGE_IF_LOCAL_WORLD_FILES;
        if(localFiles instanceof Map && localFiles.has('Story/dungeon_map.json')){
            data=JSON.parse(await localFiles.get('Story/dungeon_map.json').text());
        }else{
            const response=await fetch('./Story/dungeon_map.json',{cache:'no-store'});
            if (!response.ok) {
                throw new Error(`source Project dungeon_map HTTP ${response.status}`);
            }
            data=await response.json();
        }
        const rooms=Array.isArray(data.rooms)?data.rooms:[], connections=Array.isArray(data.connections)?data.connections:[];
        if (!rooms.length) {
            throw new Error('source Project dungeon_map has no rooms');
        }
        let authored={};
            const mapFile=localFiles instanceof Map?localFiles.get('Data/map.json'):null;
            if(mapFile)try{authored=JSON.parse(await mapFile.text());
            } catch (_) {
            }
        const overrides=authored?.rooms&&typeof authored.rooms==='object'?authored.rooms:{};
        const layout=rooms.map(r=>{const ov=overrides[String(r.id)]||{},raw=Array.isArray(r.position)?r.position:[0,0,0],p=Array.isArray(ov.localXYZ)?ov.localXYZ:[Number(raw[0]||0)*9,Number(raw[1]||0)*48,Number(raw[2]||0)*9];
            return {room:r,x:Number(p[0]||0),floor:Number(p[1]||0),z:Number(p[2]||0)};
            });
        const floors=[...new Set(layout.map(v=>v.floor))].sort((a,b)=>a-b),floorIndex=new Map(floors.map((v,i)=>[v,i]));
        const minX=Math.min(...layout.map(v=>v.x)),maxX=Math.max(...layout.map(v=>v.x)),minZ=Math.min(...layout.map(v=>v.z)),maxZ=Math.max(...layout.map(v=>v.z));
        const spanX=Math.max(1,maxX-minX),spanZ=Math.max(1,maxZ-minZ),scale=14,pad=90,floorGap=Math.max(260,spanX*scale+220);
        const xy=v=>[pad+(v.x-minX)*scale+floorIndex.get(v.floor)*floorGap,pad+(v.z-minZ)*scale];
        const byId=new Map(layout.map(v=>[String(v.room.id),v])),ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
        svg.setAttribute('viewBox',`0 0 ${Math.max(500,pad*2+spanX*scale+(floors.length-1)*floorGap)} ${Math.max(350,pad*2+spanZ*scale)}`);
        const edges=document.createElementNS(ns,'g');
        edges.setAttribute('class','edges');
        for(const c of connections){const a=byId.get(String(c.from)),b=byId.get(String(c.to));
            if (!a||!b) {
                continue;
            }
            const [x1,y1]=xy(a),[x2,y2]=xy(b),line=document.createElementNS(ns,'line');
            for(const [k,v] of Object.entries({x1,y1,x2,y2}))line.setAttribute(k,String(v));
            line.setAttribute('stroke','currentColor');
            line.setAttribute('stroke-opacity','.45');
            line.setAttribute('stroke-width','2');
            edges.appendChild(line);
            }svg.appendChild(edges);
        const nodes=document.createElementNS(ns,'g');
        nodes.setAttribute('class','nodes');
        for(const v of layout){const r=v.room,[x,y]=xy(v),g=document.createElementNS(ns,'g'),circle=document.createElementNS(ns,'circle'),text=document.createElementNS(ns,'text');
            circle.setAttribute('cx',x);
            circle.setAttribute('cy',y);
            circle.setAttribute('r','22');
            circle.setAttribute('fill',String(r.map_color||'#94a3b8'));
            circle.setAttribute('stroke','currentColor');
            circle.setAttribute('stroke-width','2');
            text.setAttribute('x',x);
            text.setAttribute('y',y+38);
            text.setAttribute('text-anchor','middle');
            text.setAttribute('fill','currentColor');
            text.setAttribute('font-size','13');
            text.textContent=String(r.name||r.id||'Room');
            g.append(circle,text);
            nodes.appendChild(g);
            }svg.appendChild(nodes);
        for(const floor of floors){const label=document.createElementNS(ns,'text');
            label.setAttribute('x',String(pad+floorIndex.get(floor)*floorGap));
            label.setAttribute('y','28');
            label.setAttribute('fill','currentColor');
            label.setAttribute('font-size','16');
            label.setAttribute('font-weight','700');
            label.textContent=`Floor ${floor}`;
            svg.appendChild(label);
            }
        return svg;
    }

    static async refreshMajorSurfaces(revision, resetView = false) {
        if (majorRefreshPromise) {
            return majorRefreshPromise;
        }
        majorRefreshPromise = (async () => {
            try {
                const oldBase={...base}, preserved={...view};
                const nx=oldBase.w>0?(preserved.x-oldBase.x)/oldBase.w:0, ny=oldBase.h>0?(preserved.y-oldBase.y)/oldBase.h:0;
                const nw=oldBase.w>0?preserved.w/oldBase.w:1, nh=oldBase.h>0?preserved.h/oldBase.h:1;
                // Graphviz layout is an immutable --update-data product. Runtime
                // consumes that exact geometry; it must not rebuild a different
                // topology/layout in Safari. Frobozz stages one canonical SVG per
                // story; single-story launch stages the same artifact as world_svg.
                const localSourceProject=window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE===true && window.CINTERFORGE_IF_LOCAL_HAS_DERIVED_WORLD!==true;
                const graphUrl = localSourceProject ? 'Story/dungeon_map.json' : (ifplayerFrobozzMode()
                    ? CIFRuntime.storyResourceUrl(activeGameKey(), 'logical_graph.svg')
                    : runtimeAssetUrl('world_svg.svg'));
                const imported=localSourceProject ? await CIFGraph._buildSourceProjectGraphSvg() : await CIFGraph._loadFrozenGraphSvg(graphUrl);
                // The frozen Graphviz document replaces the placeholder node. Keep
                // the viewer-owned identity and sizing contract rather than the
                // Graphviz export's physical pt dimensions; stage visibility CSS
                // and the responsive viewport both intentionally target this id.
                imported.id='graph-placeholder';
                // Safari's SVGAnimatedLength reports an absent width/height as an
                // invalid empty value. Keep the frozen Graphviz viewBox as the
                // authoritative graph coordinate system, but give the embedded SVG
                // explicit viewport-relative dimensions so #viewport owns its size.
                imported.setAttribute('width', '100%');
                imported.setAttribute('height', '100%');
                imported.setAttribute('preserveAspectRatio', 'xMidYMid meet');
                console.info('[if-graph-source]', {game:activeGameKey(), url:graphUrl, renderer:'frozen-graphviz-svg'});
                graphSvg.replaceWith(imported);
                 graphSvg=imported;
                // Theme the newly installed DOM through the same authoritative path
                // used by L/light-dark switching, then re-project current live state
                // so room colors and the player/agent marker survive graph changes.
                applyUiTheme();
                base=graphSvg.viewBox&&graphSvg.viewBox.baseVal?{x:graphSvg.viewBox.baseVal.x,y:graphSvg.viewBox.baseVal.y,w:graphSvg.viewBox.baseVal.width,h:graphSvg.viewBox.baseVal.height}:{x:0,y:0,w:1200,h:800};
                if(resetView){view={...base};
                    setView(base);
                    }else{const mapped={x:base.x+nx*base.w,y:base.y+ny*base.h,w:Math.max(base.w/200,nw*base.w),h:Math.max(base.h/200,nh*base.h)};
                    view=mapped;
                    setView(mapped);
                    }
                pageMajorRevision=Number(revision||0);
                loadPanelData(()=>{renderInventory(lastLiveState||{});renderPropertyPanel();});
                if(lastLiveState)requestAnimationFrame(()=>{updatePlayer(lastLiveState);updateMapLive(lastLiveState);});
                // Graph refresh owns Graph only. Map authoring is rebuilt explicitly
                // by CIFMapRuntime from CIFWorld; refreshing Graph must never mutate
                // or reload the Babylon authoring world as a side effect.
            } catch(err) {
                if(window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE===true){
                    console.info('[if-graph] local graph unavailable',String(err?.message||err));
                    const host=ifGetElementById('viewport');
                    if (host) {
                        host.innerHTML='<div class="if-local-capability-message"><strong>Graph unavailable for this Project.</strong><br>The selected Project does not contain a usable dungeon map.</div>';
                    }
                    setLiveIndicator('Local Project graph unavailable');
                }else{console.error('major surface refresh failed',err);
                setLiveIndicator('Graph refresh failed');
                }
            } finally { majorRefreshPromise=null;
             }
        })();
        return majorRefreshPromise;
    }

    static roomBrowserBindDetails(node,key,defaultOpen=false){ const k=String(key);
        node.open=roomBrowserOpenState.has(k)?!!roomBrowserOpenState.get(k):!!defaultOpen;
        node.addEventListener('toggle',()=>{roomBrowserOpenState.set(k,!!node.open);
        if (typeof persistRoomBrowserUiState==='function') {
            persistRoomBrowserUiState();
        }
        });
        return node;
        }
}

const setView = CIFGraph.setView.bind(CIFGraph);
const reset = CIFGraph.reset.bind(CIFGraph);
const refreshMajorSurfaces = CIFGraph.refreshMajorSurfaces.bind(CIFGraph);
const roomBrowserBindDetails = CIFGraph.roomBrowserBindDetails.bind(CIFGraph);
