/*
 * CINTERFORGE SOURCE HEADER — cf/ifserver/resources/Code/IFPlayer/Authoring/codeoss_extension/workbench_ui.js
 * PURPOSE: Connects Code-OSS workbench menus and UI actions to the established Terminal service.
 * OWNERSHIP: Server owns this shared extension; native Terminal, WebApp and IFPlayer consume it.
 * STARTUP: Called or loaded by the existing lifecycle/entry point; no
 *          hidden dependency provisioning or alternate VM is allowed.
 * SHUTDOWN: Release only resources explicitly owned by this component.
 * CALLERS: Preserve existing APIs, filenames, CLI flags and data formats.
 * KEY CLASSES / METHODS:
 *   normalize: Handle normalize through this component's established interfaces.
 *   cleanMenuLabel: Handle clean menu label through this component's established interfaces.
 *   post: Handle post through this component's established interfaces.
 *   requestGameMenu: Request request game menu for this module.
 *   saveLabel: Save save label for this module.
 *   showGameSaveMenu: Show show game save menu for this module.
 *   closeCinterForgeMenu: Close close cinter forge menu for this module.
 *   openCinterForgeMenu: Open open cinter forge menu for this module.
 *   isTerminalWrapperHost: Handle is terminal wrapper host through this component's established interfaces.
 *   installCinterForgeMenu: Install install cinter forge menu for this module.
 *   ...and 10 additional internal entry points; see their local documentation.
 * MAINTENANCE: Keep generated outputs in sibling Builds or the actual
 * Steam library; do not change Lagomorph timings, user assets or guest
 * readiness without tracing their real callers and failure boundaries.
*/
/* CinterForge-owned Code-OSS workbench UI. Current source; no generated copy. */
(function () {
    'use strict';

    var channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('cinterforge-ifplayer-code-ui') : null;
    var controlChannel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('cinterforge-ifplayer-control') : null;
    if (controlChannel) controlChannel.onmessage = async function (event) {
        if (!event || !event.data || event.data.type !== 'request') return;
        var request = event.data, id = String(request.id || '');
        try {
            var base = String(parent && parent.CINTERFORGE_IF_HOST_BASE || '').replace(/\/$/, '');
            if (!base) throw new Error('CinterForge authoring host is unavailable');
            var options = {method:String(request.method || 'POST'), cache:'no-store', headers:{'Content-Type':'application/json'}};
            if (options.method !== 'GET') options.body = JSON.stringify(request.body || {});
            var response = await fetch(base + String(request.path || ''), options);
            var payload = await response.json().catch(function () { return {}; });
            controlChannel.postMessage({type:'response',id:id,ok:response.ok && payload.ok !== false,payload:payload,error:payload.error || (response.ok ? '' : 'HTTP ' + response.status),error_code:payload.error_code || ''});
        } catch (error) {
            controlChannel.postMessage({type:'response',id:id,ok:false,payload:{},error:String(error && error.message || error),error_code:'local_control_bridge'});
        }
    };
    var terminalNames = [];
    var activeTerminal = '';

    function normalize(value) { return String(value || '').replace(/\s+/g, ' ').trim(); }
    function cleanMenuLabel(value) {
        return normalize(value)
            .replace(/[\t ]+[⇧⌘⌃⌥].*$/, '')
            .replace(/[\t ]+(?:Ctrl|Cmd|Alt|Shift|⌘|⌥|⌃|⇧)[+\-A-Za-z0-9 ].*$/, '')
            .trim();
    }
    function post(type, extra) {
        if (!channel) return;
        var payload = {type: type};
        if (extra) Object.keys(extra).forEach(function (key) { payload[key] = extra[key]; });
        channel.postMessage(payload);
    }

    // Terminal's native Build/Debug buttons must receive an acknowledgement
    // from the extension worker, or report activation failure visibly.
    var buildRequestSerial = 0;
    var pendingBuildRequests = new Map();
    var canBuildTerminalStory = false;
    function refreshBuildCapability() {
        if (!isTerminalWrapperHost()) return;
        document.querySelectorAll('[data-cinterforge-build-bound="1"]').forEach(node => {
            node.setAttribute('aria-disabled', String(!canBuildTerminalStory));
            node.classList.toggle('disabled', !canBuildTerminalStory);
        });
        var row = document.querySelector('#cinterforge-file-menu [data-story-build]');
        if (row) row.disabled = !canBuildTerminalStory;
    }
    window.addEventListener('message', function(event) {
        if (event.source !== window.parent || event.origin !== window.location.origin ||
            event.data?.type !== 'cinterforge-story-build-capability') return;
        canBuildTerminalStory = Boolean(event.data.canBuild);
        refreshBuildCapability();
    });
    function requestTerminalBuild(debug) {
        if (isTerminalWrapperHost() && !canBuildTerminalStory) return;
        if (!channel) { window.alert('CinterForge extension channel unavailable'); return; }
        var requestId = 'build-' + Date.now() + '-' + (++buildRequestSerial);
        var timer = setTimeout(function () {
            pendingBuildRequests.delete(requestId);
            window.alert('CinterForge Build received no response from the editor extension. Open the Extension Host log.');
        }, 8000);
        pendingBuildRequests.set(requestId, timer);
        post(debug ? 'debug-story' : 'build-story', {requestId:requestId});
    }
    if (channel) channel.addEventListener('message', function (event) {
        var data = event.data || {};
        if (data.type !== 'build-story-state' || !pendingBuildRequests.has(data.requestId)) return;
        clearTimeout(pendingBuildRequests.get(data.requestId));
        pendingBuildRequests.delete(data.requestId);
    });

    // Each normal editor pane owns its own renderer and resource lifecycle.
    const previewSessions = new WeakMap();
    const previewPending = new Map();
    let previewSerial = 0, babylonLoad = null, pdfLoad = null;
    const previewNonce = document.currentScript?.nonce || 'cinterforge';
    const previewBase = new URL('.',document.currentScript.src);
    function disposePreview(body) {
        const session=previewSessions.get(body);
        if(!session)return;
        session.closed=true;previewSessions.delete(body);
        for(const [id,pending] of previewPending){
            if(pending.session===session){clearTimeout(pending.timer);previewPending.delete(id);pending.reject(new Error('Preview closed'));}
        }
        for(const cleanup of session.cleanups.reverse()){try{cleanup();}catch(error){console.warn('Preview cleanup:',error);}}
    }
    window.__cinterForgeDisposePreview=disposePreview;
    function previewBytes(value) {
        const binary = atob(value), bytes = new Uint8Array(binary.length);
        for (let i=0; i<binary.length; i++) bytes[i]=binary.charCodeAt(i);
        return bytes;
    }
    function previewText(value) { return new TextDecoder().decode(previewBytes(value)); }
    function previewData(mime,data) { return 'data:'+mime+';base64,'+data; }
    function previewResource(session,path) {
        if (/^data:/i.test(path)) return Promise.resolve({url:path});
        if(session.closed)return Promise.reject(new Error('Preview closed'));
        const requestId='preview-res-'+(++previewSerial);
        return new Promise((resolve,reject)=>{
            const timer=setTimeout(()=>{previewPending.delete(requestId);reject(new Error('Resource timed out: '+path));},15000);
            previewPending.set(requestId,{resolve,reject,timer,session});
            post('preview-resource',{id:session.id,requestId,path});
        });
    }
    function loadPreviewBabylon() {
        if (babylonLoad) return babylonLoad;
        const load = path => new Promise((resolve,reject)=>{
            const script=document.createElement('script');script.src=path;script.nonce=previewNonce;
            script.onload=resolve;script.onerror=()=>{script.remove();reject(new Error('Local Babylon resource unavailable: '+path));};
            document.head.appendChild(script);
        });
        babylonLoad=(async()=>{
            if (!globalThis.BABYLON?.Engine) await load(new URL('vendor/babylon/babylon.js',previewBase).href);
            if (!globalThis.BABYLON?.Engine) throw new Error('Local Babylon core did not initialize');
            if (!globalThis.BABYLON.SceneLoader.IsPluginForExtensionAvailable('.gltf')) await load(new URL('vendor/babylon/babylonjs.loaders.min.js',previewBase).href);
            if (!globalThis.BABYLON.SceneLoader.IsPluginForExtensionAvailable('.gltf')) throw new Error('Local glTF loader unavailable');
            return globalThis.BABYLON;
        })().catch(error=>{babylonLoad=null;throw error;});
        return babylonLoad;
    }
    async function previewHtmlContent(message, body, session) {
        if(!message.previewUrl)throw new Error('Interactive HTML preview requires a saved document in the Terminal workspace');
        const entry=new URL(message.previewUrl,location.origin),scope=entry.pathname.split('/').slice(0,4).join('/')+'/';
        const panel=previewNode('section','cf-preview'),bar=previewNode('div','cf-toolbar'),address=previewNode('span','cf-grow cf-address',message.name);
        const frame=document.createElement('iframe');frame.title=message.name;frame.setAttribute('sandbox','allow-scripts allow-forms allow-downloads');
        const button=(symbol,label,action)=>{const b=previewNode('button','cf-icon-button',symbol);b.title=label;b.setAttribute('aria-label',label);b.onclick=action;bar.append(b);return b;};
        let history=[entry.href],index=0,requested=null;
        function load(url){requested=url;frame.src=url;}
        function update(){back.disabled=index===0;forward.disabled=index>=history.length-1;const u=new URL(history[index]);address.textContent=decodeURIComponent(u.pathname.slice(scope.length))+u.search+u.hash;address.title=address.textContent;}
        const back=button('←','Back',()=>{if(index>0){index--;update();load(history[index]);}});
        const forward=button('→','Forward',()=>{if(index<history.length-1){index++;update();load(history[index]);}});
        const refresh=()=>load(history[index]);button('↻','Refresh',()=>message.storySite?post('story-site-refresh',{id:session.id}):refresh());bar.append(address);
        if(message.sourcePath)button('Source','Edit authored source',()=>post('story-source-open',{id:session.id}));
        button('↗','Open externally',()=>window.open(history[index],'_blank','noopener,noreferrer'));
        const receive=e=>{if(e.source!==frame.contentWindow||e.origin!=='null')return;
            if(e.data?.type==='cinterforge-preview-blocked'){address.title='Navigation or submission outside the preview is blocked';return;}
            if(e.data?.type!=='cinterforge-preview-location')return;
            let url;try{url=new URL(e.data.url);}catch(_){return;}
            if(url.origin!==entry.origin||!url.pathname.startsWith(scope))return;
            if(requested===url.href)requested=null;
            else if(url.href!==history[index]){history=history.slice(0,index+1);history.push(url.href);index=history.length-1;requested=null;}
            update();
        };
        window.addEventListener('message',receive);session.cleanups.push(()=>window.removeEventListener('message',receive));
        let css=message.uiCss;
        const sendCSS=()=>{if(typeof css==='string')frame.contentWindow?.postMessage({type:'cinterforge-ui-css',css},'*');};
        frame.addEventListener('load',sendCSS);
        session.cleanups.push(()=>frame.removeEventListener('load',sendCSS));
        session.updateUiCSS=value=>{css=value;sendCSS();};
        session.htmlUrl=message.previewUrl;session.reloadHtml=()=>{css=undefined;refresh();};
        panel.append(bar,frame);body.replaceChildren(panel);update();load(entry.href);
    }
    async function previewModel(message, body, session) {
        const B=await loadPreviewBabylon();
        if(session.closed)return;
        let file;
        if (message.mime==='model/gltf+json') {
            const model=JSON.parse(previewText(message.data));
            for (const entry of [...(model.buffers || []),...(model.images || [])]) {
                if (entry.uri && !/^data:/i.test(entry.uri)) entry.uri=(await previewResource(session,entry.uri)).url;
            }
            file=new File([JSON.stringify(model)],message.name,{type:'model/gltf+json'});
        } else file=new File([previewBytes(message.data)],message.name,{type:'model/gltf-binary'});
        if(session.closed)return;
        const canvas=document.createElement('canvas');canvas.style.cssText='width:100%;height:100%;display:block;touch-action:none;';body.replaceChildren(canvas);
        const engine=new B.Engine(canvas,true), scene=new B.Scene(engine);
        const resize=()=>engine.resize(); const observer=new ResizeObserver(resize);observer.observe(canvas);
        session.cleanups.push(()=>{observer.disconnect();engine.stopRenderLoop();scene.dispose();engine.dispose();});
        await B.SceneLoader.AppendAsync('',file,scene,undefined,message.mime==='model/gltf+json'?'.gltf':'.glb');
        if(session.closed)return;
        // Fit the existing asset geometry, without changing any model transforms.
        const meshes=scene.meshes.filter(mesh=>mesh.getTotalVertices()>0);
        if (!meshes.length) throw new Error('Model contains no renderable mesh');
        let min=new B.Vector3(Infinity,Infinity,Infinity), max=new B.Vector3(-Infinity,-Infinity,-Infinity);
        meshes.forEach(mesh=>{mesh.computeWorldMatrix(true);const bounds=mesh.getBoundingInfo().boundingBox;min=B.Vector3.Minimize(min,bounds.minimumWorld);max=B.Vector3.Maximize(max,bounds.maximumWorld);});
        const center=min.add(max).scale(.5), radius=Math.max(max.subtract(min).length(),.1);
        const camera=new B.ArcRotateCamera('previewCamera',-Math.PI/4,Math.PI/3,radius*1.4,center,scene);
        camera.minZ=Math.max(radius/10000,.001);camera.maxZ=Math.max(radius*30,100);camera.wheelDeltaPercentage=.01;camera.attachControl(canvas,true);scene.activeCamera=camera;
        if (!scene.lights.length) new B.HemisphericLight('previewLight',new B.Vector3(0,1,0),scene);
        engine.runRenderLoop(()=>scene.render());resize();
    }
    // The preview consumes physical layout geometry only. Preserve viewport
    // position on source edits; coordinates remain in construction-local XZ.
    const layoutViewState=new WeakMap();
    const SVG_NS='http://www.w3.org/2000/svg';
    function svgNode(tag,attrs={},text){const node=document.createElementNS(SVG_NS,tag);for(const [k,v] of Object.entries(attrs))node.setAttribute(k,String(v));if(text!==undefined)node.textContent=text;return node;}
    function previewNode(tag,cls='',text){const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;}
    function interactiveSvg(svg,fit,state,hover,onZoom){
        const initial=fit.slice();let view=state.view||initial.slice(),drag=null;
        const render=()=>{svg.setAttribute('viewBox',view.join(' '));state.view=view.slice();onZoom?.(Math.round(initial[2]/view[2]*100));};
        const point=e=>{const matrix=svg.getScreenCTM();if(!matrix)return null;return new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse());};
        svg.addEventListener('wheel',e=>{e.preventDefault();const p=point(e);if(!p)return;const factor=Math.max(.04,Math.min(50,view[2]/initial[2]*Math.exp(Math.max(-120,Math.min(120,e.deltaY))*.002)))*initial[2]/view[2];view=[p.x+(view[0]-p.x)*factor,p.y+(view[1]-p.y)*factor,view[2]*factor,view[3]*factor];render();},{passive:false});
        svg.addEventListener('pointerdown',e=>{if(e.button!==0)return;drag={x:e.clientX,y:e.clientY,view:view.slice()};svg.setPointerCapture(e.pointerId);});
        svg.addEventListener('pointermove',e=>{if(drag){const m=svg.getScreenCTM();if(m){view=[drag.view[0]-(e.clientX-drag.x)/m.a,drag.view[1]-(e.clientY-drag.y)/m.d,drag.view[2],drag.view[3]];render();}}const p=point(e);if(p)hover?.(p,e);});
        const finish=()=>{drag=null;};svg.addEventListener('pointerup',finish);svg.addEventListener('pointercancel',finish);svg.addEventListener('lostpointercapture',finish);
        svg.addEventListener('dblclick',()=>{view=initial.slice();render();});render();
    }
    function previewLayout(message, body) {
        const panel=previewNode('section','cf-preview'),status=previewNode('div','cf-status'),coords=previewNode('span','', 'XZ / XY'),detail=previewNode('span','cf-grow'),zoom=previewNode('span');
        status.setAttribute('role','status');status.append(coords,detail,zoom);
        if(message.error){detail.textContent=message.error;panel.append(previewNode('div','cf-canvas'),status);body.replaceChildren(panel);return;}
        const layout=message.layout,records=layout.records||[],selected=records.find(r=>r.id===layout.selected);
        const state=layoutViewState.get(body)?.id===message.id?layoutViewState.get(body):{id:message.id,top:{},vertical:{}};layoutViewState.set(body,state);
        state.top||={};
        // Elevation is an isolated selection view. Reset its viewport on selection
        // changes; keep the world-plan camera across edits and selections.
        if(state.selection!==layout.selected){state.vertical={};state.selection=layout.selected;}
        state.vertical||={};
        const viewports=previewNode('div','cf-layout-views'),zooms={top:100,vertical:100};
        const color=r=>r.air?'none':`var(--cf-layout-${r.kind==='fills'&&/moat|water/.test(r.name)?'water':r.kind==='fills'&&/path/.test(r.name)?'path':r.kind==='fills'&&/wall/.test(r.name)?'wall':r.kind})`;
        const boxList=(r,vertical)=>{
            if(!vertical||!r.grid)return r.boxes;
            const g=r.grid,p=g.prototype,boxes=[];
            // The elevation projection collapses Z. Show all Y copies and X columns,
            // sampling only unusually large grids; keep the last and first copies.
            const sample=Math.max(1,Math.ceil(Math.sqrt(g.counts[0]*g.counts[1]/4096)));
            const indices=n=>Array.from(new Set([...Array.from({length:Math.ceil(n/sample)},(_,i)=>i*sample),n-1]));
            for(const xi of indices(g.counts[0]))for(const yi of indices(g.counts[1]))boxes.push({...p,x:p.x+xi*g.step[0],y:p.y+yi*g.step[1],anchor:[g.from[0]+xi*g.step[0],g.from[1]+yi*g.step[1],g.from[2]]});
            return boxes;
        };
        const baseStatus=selected?selected.name+' · '+(selected.boxes[0]?.anchor||[selected.boxes[0]?.x,selected.boxes[0]?.y,selected.boxes[0]?.z]).join(', ')+' · rotation '+selected.rotation+'°':records.length+' placements';
        detail.textContent=baseStatus;detail.title=(layout.issues||[]).join('\n');
        const build=(vertical)=>{
            const key=vertical?'vertical':'top',label=vertical?'Elevation · XY'+(selected?' · '+selected.name:''):'Plan · XZ',pane=previewNode('section','cf-viewport');pane.append(previewNode('span','cf-view-label',label));
            if(vertical&&message.pathTitle){
                const path=message.storyPath, list=previewNode('div','cf-legend');list.style.cssText='overflow:auto;flex:1;min-height:0;padding:12px;';
                list.append(previewNode('h3','',message.pathTitle));
                if(path?.start)list.append(previewNode('p','',`Start: ${path.start.entity} · score ${path.start.score}`));
                for(const step of path?.steps||[]){const line=previewNode('p','',`${step.number}. ${step.command} · score ${step.score}${step.anchor?'':' · no Layout anchor'}`);line.title=step.output||'';list.append(line);}
                if(path?.expected_score!=null)list.append(previewNode('p','',`Expected score: ${path.expected_score}`));
                if(message.pathError||path?.error)list.append(previewNode('p','',message.pathError||path.error));
                if(path?.note)list.append(previewNode('p','',path.note));
                pane.append(list);viewports.append(pane);return;
            }
            if(vertical&&!selected){pane.append(previewNode('p','cf-layout-empty','Select a placement in the source to inspect its elevation.'));viewports.append(pane);return;}
            const svg=svgNode('svg',{class:'cf-canvas',role:'img','aria-label':label+' · wheel to zoom, drag to pan, double click to fit.',preserveAspectRatio:'xMidYMid meet'});
            let minX=Infinity,minV=Infinity,maxX=-Infinity,maxV=-Infinity;
            const project=b=>vertical?(Number.isFinite(b.y)?{x:b.x,v:-(b.y+Math.max(1,b.h||0)),w:Math.max(1,b.w||0),h:Math.max(1,b.h||0)}:null):Number.isFinite(b.z)?{x:b.x,v:b.z,w:Math.max(1,b.w||0),h:Math.max(1,b.d||0)}:null;
            const projected=(vertical?[selected]:records).map(r=>({r,boxes:boxList(r,vertical).map(b=>({b,p:project(b)})).filter(({b,p})=>p&&Number.isFinite(b.x))}));
            for(const {boxes} of projected)for(const {p} of boxes){minX=Math.min(minX,p.x);minV=Math.min(minV,p.v);maxX=Math.max(maxX,p.x+p.w);maxV=Math.max(maxV,p.v+p.h);}
            const bounds=layout.bounds;
            if(!vertical&&Array.isArray(bounds)&&bounds.length===4&&bounds.every(Number.isFinite)){[minX,minV,maxX,maxV]=bounds;maxX++;maxV++;}
            if(!Number.isFinite(minX)){
                if(vertical){pane.append(previewNode('p','cf-layout-empty','Selected placement has no resolved Y geometry.'));viewports.append(pane);return;}
                minX=minV=0;maxX=maxV=1;
            }
            const span=Math.max(1,maxX-minX,maxV-minV),pad=span*.035,marker=span*.0035,fit=[minX-pad,minV-pad,Math.max(1,maxX-minX)+2*pad,Math.max(1,maxV-minV)+2*pad];
            const draw=({r,boxes},highlight=false)=>{for(const {b,p} of boxes){const c=highlight?'var(--cf-layout-selected)':b.unknown?'var(--cf-layout-missing)':color(r);let shape;
                if(b.unknown||b.point)shape=svgNode('circle',{cx:p.x+.5,cy:p.v+.5,r:marker*(highlight?1.8:1),fill:b.unknown?'none':c,stroke:c});
                else shape=svgNode('rect',{x:p.x,y:p.v,width:p.w,height:p.h,fill:highlight||r.air?'none':c,'fill-opacity':r.kind==='fills'||r.kind==='regions'?.20:.66,stroke:c,'stroke-opacity':highlight?1:.8});
                shape.setAttribute('stroke-width',highlight?2:1);shape.setAttribute('vector-effect','non-scaling-stroke');shape.dataset.placement=r.name;shape.dataset.xyz=[b.x,b.y??'?',b.z].join(', ');shape.append(svgNode('title',{},r.name+' · '+shape.dataset.xyz));svg.append(shape);
                if(highlight&&b.anchor){const [x,y,z]=b.anchor,v=vertical?-y:z;svg.append(svgNode('path',{d:`M ${x-marker*2} ${v} h ${marker*4} M ${x} ${v-marker*2} v ${marker*4}`,stroke:c,fill:'none','stroke-width':2,'vector-effect':'non-scaling-stroke','pointer-events':'none'}));if(!vertical){const angle=(Number(r.rotation)||0)*Math.PI/180,dx=-Math.sin(angle)*marker*5,dz=Math.cos(angle)*marker*5;svg.append(svgNode('path',{d:`M ${x} ${v} l ${dx} ${dz}`,stroke:c,fill:'none','stroke-width':2,'vector-effect':'non-scaling-stroke','pointer-events':'none'}));}}
            }};
            for(const kind of ['fills','regions','grids','places','things','people'])for(const r of projected)if(r.r.kind===kind)draw(r);
            const highlighted=projected.find(r=>r.r===selected);if(highlighted)draw(highlighted,true);
            if(!vertical&&message.storyPath){
                const path=message.storyPath,points=[{number:0,anchor:path.start?.anchor,command:'Start'},...(path.steps||[])];
                const groups=new Map();let previous=null;
                for(const step of points){if(!step.anchor){previous=null;continue;}const [x,,z]=step.anchor;if(previous){svg.append(svgNode('line',{x1:previous[0],y1:previous[1],x2:x,y2:z,stroke:'var(--vscode-focusBorder, #368bd6)','stroke-width':3,'stroke-dasharray':'6 4','vector-effect':'non-scaling-stroke','pointer-events':'none'}));}previous=[x,z];const key=x+','+z;if(!groups.has(key))groups.set(key,{x,z,steps:[]});groups.get(key).steps.push(step);}
                for(const {x,z,steps} of groups.values()){const dot=svgNode('circle',{cx:x,cy:z,r:Math.max(marker*2,span*.008),fill:'var(--vscode-focusBorder, #368bd6)',stroke:'white','stroke-width':1.5,'vector-effect':'non-scaling-stroke'});dot.append(svgNode('title',{},steps.map(p=>p.number+'. '+p.command).join(' / ')));svg.append(dot);svg.append(svgNode('text',{x:x+span*.012,y:z-span*.012,fill:'var(--vscode-editor-foreground, #fff)','font-size':span*.023,'font-weight':'bold','pointer-events':'none'},steps.map(p=>p.number||'S').join(',')));}
            }
            pane.append(svg);viewports.append(pane);
            interactiveSvg(svg,fit,state[key],(p,e)=>{coords.textContent=vertical?'X: '+Math.floor(p.x)+'  Y: '+Math.floor(-p.y):'X: '+Math.floor(p.x)+'  Z: '+Math.floor(p.y);detail.textContent=e.target.dataset?.placement?e.target.dataset.placement+' · '+e.target.dataset.xyz:baseStatus;},value=>{zooms[key]=value;zoom.textContent=zooms.top+'% / '+zooms.vertical+'%';});
        };
        panel.append(viewports,status);body.replaceChildren(panel);build(false);build(true);
    }
    async function previewSchematic(message,body,session){
        const model=message.schematic,[w,h,d]=model.size,step=model.step,vs=model.voxel_step;
        const palette=model.palette||{},css=getComputedStyle(body),color=name=>{
            const base=String(name||'').replace(/^minecraft:/,'');let group;
            for(const [pattern,key] of [[/water/,'water'],[/grass|leaves|moss/,'plant'],[/sandstone|sand/,'sand'],[/stone|andesite|gravel/,'stone'],[/glass/,'glass'],[/wood|log|planks|fence/,'wood'],[/dirt|mud/,'earth'],[/snow|quartz|white/,'light']])if(pattern.test(base)){group=key;break;}
            if(group){const c=css.getPropertyValue('--cf-block-'+group).trim();if(c)return c;}
            let hash=0;for(const c of base)hash=(Math.imul(hash,31)+c.charCodeAt(0))>>>0;return 'hsl('+(hash%360)+' 28% 56%)';
        };
        const panel=previewNode('section','cf-preview'),work=previewNode('div','cf-schematic'),grid=previewNode('div','cf-views'),legend=previewNode('aside','cf-legend'),status=previewNode('div','cf-status');
        const dims=previewNode('span','',`${w} × ${h} × ${d} blocks`),info=previewNode('span','cf-grow',`Palette colors${step>1?' · projections sampled '+step: ''}${vs>1?' · 3D sampled '+vs:''}`);status.append(dims,info);status.setAttribute('role','status');
        const views=[];let maximum=null;
        function view(label){const pane=previewNode('section','cf-viewport'),title=previewNode('span','cf-view-label',label);pane.append(title);pane.title='Double-click to maximize or restore';grid.append(pane);views.push(pane);pane.ondblclick=()=>{maximum=maximum===pane?null:pane;grid.classList.toggle('cf-maximized',Boolean(maximum));for(const p of views)p.hidden=Boolean(maximum&&p!==maximum);};return pane;}
        function projection(label,width,height,rows,vertical,axis){const pane=view(label),canvas=previewNode('canvas','cf-projection');canvas.width=Math.ceil(width/step);canvas.height=Math.ceil(height/step);pane.append(canvas);const ctx=canvas.getContext('2d'),cells=new Map();for(const [x,y,n] of rows||[]){const yy=vertical?canvas.height-y-1:y;ctx.fillStyle=color(palette[n]);ctx.fillRect(x,yy,1,1);cells.set(x+','+yy,n);}const resize=()=>{const factor=Math.min(pane.clientWidth/canvas.width,pane.clientHeight/canvas.height);if(factor>0){canvas.style.width=canvas.width*factor+'px';canvas.style.height=canvas.height*factor+'px';}};const observer=new ResizeObserver(resize);observer.observe(pane);session.cleanups.push(()=>observer.disconnect());canvas.onpointermove=e=>{const r=canvas.getBoundingClientRect();const x=Math.floor((e.clientX-r.left)*canvas.width/r.width),y=Math.floor((e.clientY-r.top)*canvas.height/r.height);const n=cells.get(x+','+y);info.textContent=axis[0]+': '+x*step+' · '+axis[1]+': '+(vertical?(canvas.height-y-1):y)*step+' · '+(palette[n]||'Air')+(step>1?' (sampled)':'');};}
        projection('Top · XZ',w,d,model.top,false,['X','Z']);projection('Front · XY',w,h,model.front,true,['X','Y']);projection('Right · ZY',d,h,model.right,true,['Z','Y']);
        const perspective=view('3D'),canvas=previewNode('canvas','cf-canvas');perspective.append(canvas);
        for(const name of [...new Set(Object.values(palette))].sort()){if(/^(minecraft:)?(air|cave_air|void_air|structure_void)$/.test(name))continue;const row=previewNode('div','cf-legend-row'),swatch=previewNode('span','cf-swatch');swatch.style.setProperty('--cf-swatch',color(name));row.append(swatch,previewNode('span','',name.replace(/^minecraft:/,'')));legend.append(row);}
        work.append(grid,legend);panel.append(work,status);body.replaceChildren(panel);
        try {
            const B=await loadPreviewBabylon();if(session.closed)return;
            const engine=new B.Engine(canvas,true),scene=new B.Scene(engine);session.cleanups.push(()=>{engine.stopRenderLoop();scene.dispose();engine.dispose();});
            const sample=vs||1,ww=Math.ceil(w/sample),hh=Math.ceil(h/sample),dd=Math.ceil(d/sample),center=new B.Vector3(ww/2,hh/2,dd/2),radius=Math.max(ww,hh,dd,1);
            scene.clearColor=new B.Color4(0,0,0,0);const camera=new B.ArcRotateCamera('schematic',-Math.PI/3,Math.PI/3,radius*2.4,center,scene);camera.attachControl(canvas,true);camera.lowerRadiusLimit=.5;camera.upperRadiusLimit=radius*15;camera.wheelPrecision=20/radius;camera.minZ=.01;camera.maxZ=radius*30;
            new B.HemisphericLight('ambient',new B.Vector3(.4,1,.3),scene).intensity=.95;
            const voxels=model.voxels||[],occupied=new Set(voxels.map(v=>v.slice(0,3).join(','))),groups=new Map();
            const faces=[[[1,0,0],[[1,0,0],[1,1,0],[1,1,1],[1,0,1]]],[[-1,0,0],[[0,0,1],[0,1,1],[0,1,0],[0,0,0]]],[[0,1,0],[[0,1,1],[1,1,1],[1,1,0],[0,1,0]]],[[0,-1,0],[[0,0,0],[1,0,0],[1,0,1],[0,0,1]]],[[0,0,1],[[1,0,1],[1,1,1],[0,1,1],[0,0,1]]],[[0,0,-1],[[0,0,0],[0,1,0],[1,1,0],[1,0,0]]]];
            // Mesh exposed occupied voxel faces only, not a box mesh per block.
            for(const [x,y,z,n] of voxels){let g=groups.get(n);if(!g){g={positions:[],indices:[],normals:[]};groups.set(n,g);}for(const [normal,corners] of faces){if(occupied.has([x+normal[0],y+normal[1],z+normal[2]].join(',')))continue;const i=g.positions.length/3;for(const v of corners){g.positions.push(x+v[0],y+v[1],z+v[2]);g.normals.push(...normal);}g.indices.push(i,i+1,i+2,i,i+2,i+3);}}
            const colorCtx=document.createElement('canvas').getContext('2d');colorCtx.canvas.width=colorCtx.canvas.height=1;
            for(const [n,g] of groups){if(!g.indices.length)continue;const mesh=new B.Mesh(palette[n]||String(n),scene),data=new B.VertexData();Object.assign(data,g);data.applyToMesh(mesh);const mat=new B.StandardMaterial(mesh.name,scene);colorCtx.clearRect(0,0,1,1);colorCtx.fillStyle=color(mesh.name);colorCtx.fillRect(0,0,1,1);const [r,gc,b]=colorCtx.getImageData(0,0,1,1).data;mat.diffuseColor=new B.Color3(r/255,gc/255,b/255);mat.specularColor=new B.Color3(0,0,0);mat.backFaceCulling=false;mesh.material=mat;}
            const observer=new ResizeObserver(()=>engine.resize());observer.observe(perspective);session.cleanups.push(()=>observer.disconnect());engine.runRenderLoop(()=>scene.render());canvas.addEventListener('pointermove',()=>{const hit=scene.pick(scene.pointerX,scene.pointerY);if(hit?.hit&&hit.pickedPoint){const p=hit.pickedPoint,n=hit.getNormal(true);const v=n?p.subtract(n.scale(.001)):p;info.textContent=`X: ${Math.floor(v.x)*sample} · Y: ${Math.floor(v.y)*sample} · Z: ${Math.floor(v.z)*sample} · ${hit.pickedMesh.name}${sample>1?' (sampled)':''}`;}});
        }catch(error){if(!session.closed){canvas.remove();perspective.append(previewNode('span','', '3D unavailable: '+String(error.message||error)));}}
    }
    async function previewPDF(message,body,session){
        const base=new URL('vendor/pdfjs/',previewBase);
        pdfLoad ||= import(new URL('legacy/build/pdf.min.mjs',base).href).catch(error=>{pdfLoad=null;throw error;});
        const pdfjs=await pdfLoad;if(session.closed)return;
        pdfjs.GlobalWorkerOptions.workerSrc=new URL('legacy/build/pdf.worker.min.mjs',base).href;
        const loading=pdfjs.getDocument({data:previewBytes(message.data),isEvalSupported:false,
            cMapUrl:new URL('cmaps/',base).href,cMapPacked:true,standardFontDataUrl:new URL('standard_fonts/',base).href});
        session.cleanups.push(()=>{void loading.destroy().catch(()=>{});});
        const pdf=await loading.promise;if(session.closed)return;
        let pageNo=1, zoom=1, serial=0, task=null;
        const bar=document.createElement('div');bar.style.cssText='display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:8px;';
        const pages=document.createElement('span');const canvas=document.createElement('canvas');canvas.style.cssText='margin:auto;max-width:none;background:white;';
        const sheet=document.createElement('div');sheet.style.cssText='overflow:auto;flex:1;min-height:0;display:flex;align-items:flex-start;';sheet.appendChild(canvas);
        const make=(text,fn)=>{const button=document.createElement('button');button.textContent=text;button.onclick=fn;bar.appendChild(button);return button;};
        const previous=make('Previous',()=>{if(pageNo>1){pageNo--;void render();}});bar.appendChild(pages);
        const next=make('Next',()=>{if(pageNo<pdf.numPages){pageNo++;void render();}});
        make('−',()=>{zoom=Math.max(.25,zoom/1.25);void render();});make('+',()=>{zoom=Math.min(4,zoom*1.25);void render();});
        body.replaceChildren(bar,sheet);
        session.cleanups.push(()=>{if(task)task.cancel();});
        async function render(){
            const revision=++serial;if(task){task.cancel();try{await task.promise;}catch{}task=null;}
            try{
                const page=await pdf.getPage(pageNo);if(session.closed||revision!==serial)return;
                const initial=page.getViewport({scale:1}), scale=Math.min(1.5,Math.max(.1,(sheet.clientWidth-16)/initial.width))*zoom;
                const viewport=page.getViewport({scale}), ratio=Math.min(2,devicePixelRatio||1);
                canvas.width=Math.ceil(viewport.width*ratio);canvas.height=Math.ceil(viewport.height*ratio);
                canvas.style.width=viewport.width+'px';canvas.style.height=viewport.height+'px';
                pages.textContent=pageNo+' / '+pdf.numPages;previous.disabled=pageNo<=1;next.disabled=pageNo>=pdf.numPages;
                task=page.render({canvasContext:canvas.getContext('2d'),viewport,transform:ratio===1?null:[ratio,0,0,ratio,0,0]});await task.promise;
            }catch(error){if(!session.closed&&revision===serial&&error.name!=='RenderingCancelledException')pages.textContent='PDF: '+error.message;}
        }
        await render();
    }
    // Jspreadsheet CE browser builds are acquired in Setup and staged locally.
    let spreadsheetLoad=null;
    function loadSpreadsheet(){
        if(spreadsheetLoad)return spreadsheetLoad;
        const base=new URL('vendor/',previewBase);
        const script=async path=>{
            const url=new URL(path,base),response=await fetch(url);
            if(!response.ok && response.status!==0)throw new Error('Local spreadsheet resource unavailable: '+path);
            const element=document.createElement('script');element.nonce=previewNonce;
            // Force the browser-global UMD branch, not Code-OSS's AMD loader.
            element.text=';(function(module,exports,define,require,jSuites,formula){\n'+await response.text()+'\n}).call(window,undefined,undefined,undefined,undefined,window.jSuites,window.formula);';
            document.head.appendChild(element);element.remove();
        };
        const style=path=>new Promise((resolve,reject)=>{
            const url=new URL(path,base).href;
            const existing=Array.from(document.querySelectorAll('link[rel=stylesheet]')).find(link=>link.href===url);
            if(existing){resolve();return;}
            const link=document.createElement('link');link.rel='stylesheet';link.href=url;link.nonce=previewNonce;
            link.onload=resolve;link.onerror=()=>{link.remove();reject(new Error('Local spreadsheet stylesheet unavailable: '+path));};document.head.appendChild(link);
        });
        spreadsheetLoad=(async()=>{
            await Promise.all([style('jsuites/dist/jsuites.css'),style('jspreadsheet-ce/dist/jspreadsheet.css')]);
            if(!window.jSuites)await script('jsuites/dist/jsuites.js');
            if(!window.formula)await script('@jspreadsheet/formula/dist/index.js');
            if(!window.jspreadsheet)await script('jspreadsheet-ce/dist/index.js');
            if(typeof window.jspreadsheet!=='function')throw new Error('Jspreadsheet CE did not initialize');
            return window.jspreadsheet;
        })().catch(error=>{spreadsheetLoad=null;throw error;});
        return spreadsheetLoad;
    }
    // Keep the file's text conventions and preserve literal values (IDs, leading
    // zeros, formulas-as-text, and embedded newlines). Do not infer numeric types.
    function parseDelimited(text,delimiter){
        const rows=[];let row=[],value='',quoted=false,closed=false,started=false;
        let newline='\n',foundNewline=false,ended=false;
        const field=()=>{row.push(value);value='';closed=false;started=false;};
        for(let i=0;i<text.length;i++){
            const c=text[i];ended=false;
            if(quoted){if(c==='"'){if(text[i+1]==='"'){value+='"';i++;}else{quoted=false;closed=true;}}else value+=c;continue;}
            if(c===delimiter){field();continue;}
            if(c==='\r'||c==='\n'){
                let eol=c;if(c==='\r'&&text[i+1]==='\n'){eol='\r\n';i++;}
                if(!foundNewline){newline=eol;foundNewline=true;}
                field();rows.push(row);row=[];ended=true;continue;
            }
            if(closed)throw new Error('Unexpected text after quoted field');
            if(c==='"'&&!started){quoted=true;started=true;}else{value+=c;started=true;}
        }
        if(quoted)throw new Error('Unclosed quoted field');
        if(!ended&&text.length){field();rows.push(row);}
        return {rows,newline,ended};
    }
    function encodeDelimited(rows,delimiter,newline,ended){
        return rows.map(row=>row.map(value=>{
            const s=String(value??'');return s.includes(delimiter)||/["\r\n]/.test(s)?'"'+s.replace(/"/g,'""')+'"':s;
        }).join(delimiter)).join(newline)+(ended&&rows.length?newline:'');
    }
    function spreadsheetDocument(text,mime){
        if(mime!=='application/x-cinterforge-json-table'){
            const delimiter=mime==='text/csv'?',':'\t',parsed=parseDelimited(text,delimiter);
            return {rows:parsed.rows,encode:rows=>encodeDelimited(rows,delimiter,parsed.newline,parsed.ended),columns:null};
        }
        const values=JSON.parse(text),scalar=v=>v===null||typeof v==='string'||typeof v==='boolean'||(typeof v==='number'&&Number.isFinite(v)&&(!Number.isInteger(v)||Number.isSafeInteger(v)));
        if(!Array.isArray(values))throw new Error('JSON spreadsheet requires an array of rows or flat records; use the text editor for this document');
        const records=values.length>0&&values.every(v=>v&&typeof v==='object'&&!Array.isArray(v));
        const keys=records?Object.keys(values[0]):null;
        if(records&&(!keys.length||!values.every(v=>Object.keys(v).length===keys.length&&keys.every(k=>Object.prototype.hasOwnProperty.call(v,k)&&scalar(v[k])))))throw new Error('JSON spreadsheet requires flat records with identical fields');
        if(!records&&!values.every(row=>Array.isArray(row)&&row.every(scalar)))throw new Error('JSON spreadsheet requires scalar cells; use the text editor for nested data');
        const rows=values.map(row=>(records?keys.map(key=>row[key]):row).map(v=>JSON.stringify(v)));
        return {rows,columns:keys,encode:rows=>{
            const parsed=rows.map(row=>row.map(cell=>{const value=JSON.parse(cell===''?'null':cell);if(!scalar(value))throw new Error('Use JSON scalar values in cells');return value;}));
            if(records&&parsed.some(row=>row.length!==keys.length))throw new Error('JSON record columns must not change');
            return JSON.stringify(records?parsed.map(row=>Object.fromEntries(keys.map((key,i)=>[key,row[i]]))):parsed,null,2)+(text.endsWith('\n')?'\n':'');
        }};
    }
    function spreadsheetBase64(text,bom){
        const bytes=new TextEncoder().encode((bom?'\uFEFF':'')+text);let binary='';
        for(let i=0;i<bytes.length;i+=16384)binary+=String.fromCharCode(...bytes.subarray(i,i+16384));
        return btoa(binary);
    }
    function spreadsheetSave(session,base,data){
        if(session.closed)return Promise.reject(new Error('Spreadsheet closed'));
        const requestId='spreadsheet-save-'+(++previewSerial);
        return new Promise((resolve,reject)=>{
            const timer=setTimeout(()=>{previewPending.delete(requestId);reject(new Error('Save response timed out; check the file before retrying'));},30000);
            previewPending.set(requestId,{resolve,reject,timer,session});
            post('spreadsheet-save',{id:session.id,requestId,base,data});
        });
    }
    // Keep unsaved grid data when Code temporarily hides or reuses an editor pane.
    // Only the explicit Save action writes to the original workspace file.
    const spreadsheetDrafts=new Map();
    async function previewSpreadsheet(message,body,session){
        const raw=previewBytes(message.data),bom=raw[0]===239&&raw[1]===187&&raw[2]===191;
        const text=new TextDecoder('utf-8',{fatal:true}).decode(raw);
        const model=spreadsheetDocument(text,message.mime);
        const JSS=await loadSpreadsheet();if(session.closed)return;
        const toolbar=document.createElement('div');toolbar.style.cssText='display:flex;align-items:center;gap:10px;padding:8px;flex:none;';
        const save=document.createElement('button');save.textContent='Save';save.type='button';
        const reload=document.createElement('button');reload.textContent='Reload';reload.type='button';
        const status=document.createElement('span');status.textContent=model.columns||message.mime==='application/x-cinterforge-json-table'?'JSON cells use literal values (quote strings).':'Literal text cells; first row is editable.';
        toolbar.append(save,reload,status);
        const grid=document.createElement('div');grid.style.cssText='flex:1;min-height:0;overflow:auto;color:#222;background:#fff;';
        body.replaceChildren(toolbar,grid);
        let base=message.data;
        let draft=spreadsheetDrafts.get(session.id);
        let rows=draft?.rows||model.rows;
        if(draft)base=draft.base;
        const width=rows.reduce((max,row)=>Math.max(max,row.length),Math.max(1,model.columns?.length||0));
        const padded=rows.length?rows.map(row=>Array.from({length:width},(_,i)=>String(row[i]??''))):[Array(width).fill('')];
        const worksheets=JSS(grid,{parseFormulas:false,worksheets:[{data:padded.map(row=>row.slice()),columns:Array.from({length:width},(_,i)=>({type:'text',width:140,...(model.columns?{title:model.columns[i]}:{})})),minDimensions:[width,Math.max(1,padded.length)],parseFormulas:false,allowInsertColumn:!model.columns,allowDeleteColumn:!model.columns,columnDrag:!model.columns,columnSorting:false,allowRenameColumn:false}],});
        const sheet=worksheets[0];
        if(!sheet||!sheet.options||!Array.isArray(sheet.options.data))throw new Error('Jspreadsheet worksheet is unavailable');
        const snapshot=()=>sheet.options.data.map(row=>Array.from(row,v=>String(v??'')));
        const original=JSON.stringify(snapshot());
        let initial=original,dirty=Boolean(draft),saving=false,discarding=false;
        if(draft&&base!==message.data)status.textContent='File changed on disk; unsaved grid retained. Open the text file to reconcile.';
        else if(draft)status.textContent='Unsaved grid edits';
        const track=()=>{
            if(session.closed||discarding)return;
            const next=snapshot();
            dirty=Boolean(draft&&base===draft.base)||JSON.stringify(next)!==initial;
            if(dirty)spreadsheetDrafts.set(session.id,{base,rows:next});else spreadsheetDrafts.delete(session.id);
        };
        // Polling only while the pane exists catches all CE row/column operations,
        // including paste, undo and context menu edits, without guessing events.
        const timer=setInterval(()=>{const was=dirty;track();if(!was&&dirty)status.textContent='Unsaved grid edits';},500);
        session.cleanups.push(()=>{clearInterval(timer);const next=snapshot();if(!discarding&&(dirty||JSON.stringify(next)!==initial))spreadsheetDrafts.set(session.id,{base,rows:next});try{JSS.destroy(grid);}catch(error){console.warn(error);}});
        const commit=async()=>{
            if(saving||session.closed||discarding)return;
            try{
                // Commit the cell editor before reading the underlying CE data.
                if(grid.contains(document.activeElement))document.activeElement.blur();
                track();
                if(!dirty){status.textContent='No changes';return;}
                saving=true;save.disabled=true;
                const captured=snapshot();let next=captured;
                // Avoid expanding unchanged trailing empty cells in ragged input.
                if(next.length===model.rows.length){next=next.map((row,i)=>{const old=model.rows[i];return old.length<row.length&&row.slice(old.length).every(v=>v==='')?row.slice(0,old.length):row;});}
                const data=spreadsheetBase64(model.encode(next),bom);
                await spreadsheetSave(session,base,data);
                if(session.closed)return;
                base=data;draft=null;model.rows=next;initial=JSON.stringify(captured);const remaining=snapshot();dirty=JSON.stringify(remaining)!==initial;
                if(dirty)spreadsheetDrafts.set(session.id,{base,rows:remaining});else spreadsheetDrafts.delete(session.id);
                status.textContent=dirty?'Saved; additional unsaved grid edits':'Saved '+message.name;
            }catch(error){if(!session.closed)status.textContent='Save failed: '+String(error.message||error);}
            finally{saving=false;save.disabled=false;}
        };
        save.addEventListener('click',()=>void commit());
        reload.addEventListener('click',()=>{if(saving)return;track();if(dirty&&!window.confirm('Discard unsaved spreadsheet edits?'))return;discarding=true;spreadsheetDrafts.delete(session.id);post('spreadsheet-reload',{id:session.id});});
        const key=event=>{if((event.metaKey||event.ctrlKey)&&event.key.toLowerCase()==='s'){event.preventDefault();event.stopPropagation();void commit();}};
        body.addEventListener('keydown',key,true);session.cleanups.push(()=>body.removeEventListener('keydown',key,true));
    }

    function previewConversation(message,body){
        const old=body.querySelector('.cf-prompt input'),draft=old?.value||'',focused=old===document.activeElement;
        const panel=previewNode('section','cf-preview'),heading=previewNode('div','cf-toolbar'),thread=previewNode('div','cf-thread');
        const title=previewNode('span','cf-grow',message.name),reset=previewNode('button','','Reset');reset.type='button';reset.disabled=Boolean(message.busy);
        reset.onclick=()=>post('rive-preview-reset',{id:message.id,revision:message.revision});heading.append(title,reset);
        thread.setAttribute('role','log');thread.setAttribute('aria-label','Conversation');
        for(const item of message.transcript||[]){const player=item.role==='player',bubble=previewNode('div','cf-bubble'+(player?' cf-player':''),item.text);bubble.setAttribute('aria-label',player?'You':'Reply');thread.append(bubble);}
        if(!message.transcript?.length)thread.append(previewNode('div','cf-empty','Type a message to start a conversation.'));
        const status=previewNode('div','cf-status'+(message.dialogueError?' cf-error':''),message.dialogueError||(message.busy?'Waiting for reply…':(message.unsaved?'Unsaved script':'Saved script')+' · Offline preview'));status.setAttribute('role','status');status.title=status.textContent;
        const form=previewNode('form','cf-prompt'),input=previewNode('input'),send=previewNode('button','','Send');input.type='text';input.maxLength=4096;input.placeholder='Type a message…';input.setAttribute('aria-label','Message');input.value=draft;input.readOnly=Boolean(message.busy||message.requiresReset);send.type='submit';send.disabled=Boolean(message.busy||message.requiresReset);form.append(input,send);
        input.addEventListener('keydown',e=>e.stopPropagation());
        form.onsubmit=event=>{event.preventDefault();event.stopPropagation();const text=input.value.trim();if(!text||message.busy||message.requiresReset||send.disabled)return;send.disabled=true;input.readOnly=true;reset.disabled=true;input.value='';body.dataset.riveFocus='1';post('rive-preview-send',{id:message.id,revision:message.revision,text});};
        panel.append(heading,thread,form,status);body.replaceChildren(panel);thread.scrollTop=thread.scrollHeight;
        if(!input.readOnly&&(focused||(body.dataset.riveFocus==='1'&&document.activeElement===document.body)))input.focus();
        input.addEventListener('focus',()=>{body.dataset.riveFocus='1';});input.addEventListener('blur',()=>{if(!message.busy&&!send.disabled)body.dataset.riveFocus='0';});
    }

    // Source-outline topology, not Minecraft coordinates or compiler output.
    // Arrange each connected component in breadth-first layers; every edge
    // corresponds to a detected authored exit or two-sided portal.
    function informTopology(model,filter){
        const rooms=(model.entities||[]).filter(e=>e.category==='room'),names=new Set(rooms.map(r=>r.name));
        const edges=(model.exits||[]).filter(e=>names.has(e.from)&&names.has(e.to)).map(e=>({from:e.from,to:e.to,label:e.direction||''}));
        for(const p of model.portals||[]){const sides=(p.sides||[]).filter(s=>names.has(s.room));if(sides.length===2)edges.push({from:sides[0].room,to:sides[1].room,label:p.name});}
        const included=new Set(rooms.filter(r=>!filter||r.name.toLowerCase().includes(filter)).map(r=>r.name));
        const graphEdges=edges.filter(e=>included.has(e.from)&&included.has(e.to)),links=new Map([...included].map(n=>[n,[]]));
        for(const e of graphEdges){links.get(e.from).push(e.to);links.get(e.to).push(e.from);}
        const remaining=new Set(included),positions=new Map();let height=0,width=0;
        for(const root of [model.start?.room,...included]){if(!remaining.has(root))continue;const queue=[[root,0]],layers=[];remaining.delete(root);
            for(let i=0;i<queue.length;i++){const [name,level]=queue[i];(layers[level]||=[]).push(name);for(const other of links.get(name)||[])if(remaining.delete(other))queue.push([other,level+1]);}
            const maxRows=Math.max(...layers.map(l=>l.length));for(let x=0;x<layers.length;x++)for(let y=0;y<layers[x].length;y++)positions.set(layers[x][y],[24+x*200,height+24+(y+(maxRows-layers[x].length)/2)*64]);
            width=Math.max(width,layers.length*200+24);height+=maxRows*64+40;
        }
        return {rooms:rooms.filter(r=>included.has(r.name)),edges:graphEdges,positions,width:Math.max(width,220),height:Math.max(height,100)};
    }

    function previewInform(message,body){
        const model=message.bindings;
        if(!model||!model.tabs)throw new Error('Story binding evidence unavailable; update RuntimeEnv');
        const tabNames=['People','Places','Things','Actions','Rules','Scenes','Scoring','Walkthrough','World'];
        const panel=previewNode('section','cf-preview'),bar=previewNode('div','cf-toolbar cf-binding-toolbar'),tabbar=previewNode('div','cf-binding-tabs'),filter=previewNode('input','cf-grow'),rows=previewNode('div','cf-binding-scroll'),status=previewNode('div','cf-status');
        if(body.dataset.informPreviewId!==message.id){body.dataset.informPreviewId=message.id;body.dataset.informTab='People';body.dataset.informFilter='';}
        let tab=tabNames.includes(body.dataset.informTab)?body.dataset.informTab:'People';
        filter.type='search';filter.placeholder='Filter names, IDs or binding status';filter.value=body.dataset.informFilter||'';filter.setAttribute('aria-label','Filter bindings');tabbar.setAttribute('role','tablist');
        const open=(payload)=>post('inform7-preview-open',{id:message.id,...payload});
        const labels={'linked':'Linked','missing':'Missing','conflict':'Conflict','not-required':'Not required','overlay-only':'JSON only','unverified':'Unverified','unsupported':'Unsupported','unspecified':'Unspecified','compiled':'Compiled','declared':'Declared'};
        const buttons=new Map();for(const name of tabNames){const btn=previewNode('button','',name+' ('+(model.tabs[name]||[]).length+')');btn.type='button';btn.setAttribute('role','tab');btn.onclick=()=>{tab=name;display();};tabbar.append(btn);buttons.set(name,btn);}
        function display(){
            body.dataset.informTab=tab;body.dataset.informFilter=filter.value;for(const [name,btn] of buttons)btn.setAttribute('aria-selected',String(name===tab));
            const all=model.tabs[tab]||[],q=filter.value.trim().toLowerCase(),matches=all.filter(r=>JSON.stringify(r).toLowerCase().includes(q)),columns=[...new Set(all.flatMap(r=>Object.keys(r.links||{})))];
            const diagnostics=model.diagnostics||[],counts={};for(const r of all)for(const l of Object.values(r.links||{}))counts[l.status]=(counts[l.status]||0)+1;
            status.textContent=(message.unsaved?'Unsaved':'Saved')+' · '+matches.length+'/'+all.length+' entries · '+Object.entries(counts).map(([k,v])=>v+' '+(labels[k]||k)).join(' · ')+' · '+diagnostics.length+' semantic diagnostics';status.title=model.build+'\n'+diagnostics.map(d=>d.message||JSON.stringify(d)).join('\n');
            rows.replaceChildren();if(!matches.length){rows.append(previewNode('div','cf-empty',q?'No matching bindings.':'No authored entries.'));return;}
            const table=previewNode('table','cf-binding-table'),head=previewNode('thead'),hr=previewNode('tr');for(const name of ['Entity / declaration',...columns])hr.append(previewNode('th','',name));head.append(hr);table.append(head);const tbody=previewNode('tbody');
            for(const r of matches){const tr=previewNode('tr'),identity=previewNode('td','cf-binding-identity');const title=previewNode(Number.isSafeInteger(r.line)&&r.line>0?'button':'strong','cf-binding-name',r.name||r.key||'Unnamed');if(title.tagName==='BUTTON'){title.type='button';title.onclick=()=>open({line:r.line});title.title='Open source line '+r.line;}identity.append(title);if(r.key)identity.append(previewNode('div','cf-binding-key',r.key));if(r.detail)identity.append(previewNode('div','cf-binding-detail',r.detail));tr.append(identity);
                for(const column of columns){const td=previewNode('td'),link=r.links?.[column];if(link){const node=previewNode(link.file?'button':'span','cf-binding-status',labels[link.status]||link.status);node.dataset.status=link.status;node.title=link.detail||labels[link.status]||link.status;if(link.file){node.type='button';node.onclick=()=>open({file:link.file,key:link.key});}td.append(node);if(link.detail)td.append(previewNode('div','cf-binding-detail',link.detail));}else td.textContent='—';tr.append(td);}tbody.append(tr);}
            table.append(tbody);rows.append(table);
        }
        filter.oninput=display;bar.append(tabbar,filter);panel.append(bar,rows,status);body.replaceChildren(panel);display();
    }
    function previewMarkdown(message,body,session){
        // Use upstream Markdown's rendered HTML but construct an inert allowlisted
        // DOM. No embedded script, event attributes, external loads or workbench access.
        const panel=previewNode('section','cf-preview'),article=previewNode('article','cf-markdown');
        const source=document.createElement('template');source.innerHTML=message.markdown||'';
        const safe=new Set('H1 H2 H3 H4 H5 H6 P DIV SPAN STRONG B EM I S DEL UL OL LI DL DT DD BLOCKQUOTE PRE CODE HR BR TABLE THEAD TBODY TFOOT TR TH TD A KBD SUP SUB DETAILS SUMMARY'.split(' '));
        const drop=new Set(['SCRIPT','STYLE','IFRAME','OBJECT','EMBED','SVG','MATH','TEMPLATE','LINK','META','FORM']);
        function append(target,original){if(original.nodeType===3){target.append(document.createTextNode(original.textContent));return;}if(original.nodeType!==1||drop.has(original.tagName))return;
            if(original.tagName==='IMG'){
                const alt=original.getAttribute('alt')||'',path=original.getAttribute('src')||'',label=previewNode('span','cf-markdown-image','[Image: '+alt+']');target.append(label);
                if(/^(?![a-z][a-z0-9+.-]*:|[\/])[^?#]+\.(png|jpe?g|gif|webp|svg)(?:[?#].*)?$/i.test(path))void previewResource(session,path).then(resource=>{if(session.closed)return;const image=previewNode('img','cf-markdown-local-image');image.alt=alt;image.src=resource.url;label.replaceWith(image);}).catch(()=>{});
                return;
            }
            if(!safe.has(original.tagName)){for(const child of original.childNodes)append(target,child);return;}
            const node=document.createElement(original.tagName.toLowerCase());if(original.id)node.dataset.mdId=original.id;
            for(const attr of ['colspan','rowspan','start'])if(/^\d+$/.test(original.getAttribute(attr)||''))node.setAttribute(attr,original.getAttribute(attr));
            if(original.tagName==='A'){const href=original.getAttribute('href')||'';if(href.startsWith('#')){node.href=href;node.onclick=e=>{e.preventDefault();const id=decodeURIComponent(href.slice(1));[...article.querySelectorAll('[data-md-id]')].find(n=>n.dataset.mdId===id)?.scrollIntoView();};}else if(href&&!/^(?:[a-z][a-z0-9+.-]*:|[\/])/i.test(href)){node.href='#';node.onclick=e=>{e.preventDefault();post('markdown-preview-link',{id:message.id,path:href});};}}
            for(const child of original.childNodes)append(node,child);target.append(node);
        }
        for(const child of source.content.childNodes)append(article,child);panel.append(article);body.replaceChildren(panel);
    }

    // JSON is read-only here; the ordinary Code editor remains the authoring
    // authority. The standalone module includes its dependencies, so no CDN,
    // extension-host adaptation, or conversion of other file formats is needed.
    let jsonPreviewLoad;
    function loadJSONPreview(){
        if(!jsonPreviewLoad)jsonPreviewLoad=(async()=>{
            const css=document.createElement('link');css.rel='stylesheet';css.href=new URL('vendor/vanilla-jsoneditor/themes/jse-theme-dark.css',previewBase).href;
            await new Promise((resolve,reject)=>{css.onload=resolve;css.onerror=()=>{css.remove();reject(new Error('JSON preview theme unavailable'));};document.head.append(css);});
            const module=await import(new URL('vendor/vanilla-jsoneditor/standalone.js',previewBase).href);
            if(typeof module.createJSONEditor!=='function')throw new Error('Local JSON viewer unavailable');
            return module.createJSONEditor;
        })().catch(error=>{jsonPreviewLoad=null;throw error;});
        return jsonPreviewLoad;
    }
    async function previewJSON(message,body,session){
        const create=await loadJSONPreview();if(session.closed)return;
        const panel=previewNode('section','cf-preview'),target=previewNode('div','cf-json-view');panel.append(target);body.replaceChildren(panel);
        const theme=()=>target.classList.toggle('jse-theme-dark',Boolean(body.closest('.vs-dark,.hc-black')));
        theme();const observer=new MutationObserver(theme),workbench=body.closest('.monaco-workbench');
        if(workbench)observer.observe(workbench,{attributes:true,attributeFilter:['class']});
        session.cleanups.push(()=>observer.disconnect());
        const editor=create({target,props:{content:{text:previewText(message.data)},readOnly:true,mode:'tree',mainMenuBar:true,navigationBar:true,statusBar:true}});
        session.cleanups.push(()=>{void editor.destroy();});
    }
    // Word documents may contain active or externally linked content. Execute
    // the pinned renderer in an opaque frame with no access to editor APIs,
    // storage, network, or the parent DOM. Only the selected bytes cross in.
    let docxPreviewLoad;
    function loadDOCXPreview(){
        if(!docxPreviewLoad)docxPreviewLoad=Promise.all(['vendor/jszip/dist/jszip.min.js','vendor/docx-preview/dist/docx-preview.min.js'].map(async path=>{
            const response=await fetch(new URL(path,previewBase),{cache:'no-store'});if(!response.ok)throw new Error('Local DOCX resource unavailable: '+path);return response.text();
        })).catch(error=>{docxPreviewLoad=null;throw error;});
        return docxPreviewLoad;
    }
    async function previewDOCX(message,body,session){
        const sources=await loadDOCXPreview();if(session.closed)return;
        const panel=previewNode('section','cf-preview'),frame=document.createElement('iframe');frame.title=message.name;frame.className='cf-docx-frame';frame.setAttribute('sandbox','allow-scripts');
        const status=previewNode('div','cf-status','Rendering document…');panel.append(frame,status);body.replaceChildren(panel);
        const receive=e=>{
            if(e.source!==frame.contentWindow||e.origin!=='null')return;
            if(e.data?.type==='cf-docx-ready'){const bytes=previewBytes(message.data);frame.contentWindow.postMessage({type:'cf-docx-render',bytes:bytes.buffer},'*',[bytes.buffer]);}
            else if(e.data?.type==='cf-docx-done')status.textContent='Word document · Read-only preview';
            else if(e.data?.type==='cf-docx-error')status.textContent='Document preview: '+String(e.data.error||'Unable to render');
        };
        window.addEventListener('message',receive);session.cleanups.push(()=>window.removeEventListener('message',receive));
        const script=text=>'<script nonce="'+previewNonce+'">'+text.replace(/<\/script/gi,'<\\/script')+'</'+'script>';
        const boot=`addEventListener('message',async e=>{if(e.source!==parent||e.data?.type!=='cf-docx-render')return;try{await docx.renderAsync(e.data.bytes,document.getElementById('pages'),null,{inWrapper:true,renderAltChunks:false,useBase64URL:true});parent.postMessage({type:'cf-docx-done'},'*');}catch(error){parent.postMessage({type:'cf-docx-error',error:String(error.message||error)},'*');}});addEventListener('click',e=>{if(e.target.closest?.('a[href]'))e.preventDefault();},true);parent.postMessage({type:'cf-docx-ready'},'*');`;
        frame.srcdoc='<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data: blob:; font-src data: blob:; object-src \'none\'; base-uri \'none\'; form-action \'none\'"><style>html,body{margin:0;background:transparent} .docx-wrapper{background:transparent!important}</style><main id="pages"></main>'+sources.map(script).join('')+script(boot);
    }

    const previewWheelBoundaries = new WeakSet();
    async function renderFilePreview(message,body){
        // The preview owns wheel input, including native scroll, nested editors
        // and canvas zoom. Do not let workbench ancestor handlers cancel it.
        // Bubble phase preserves the preview control's own wheel listener;
        // passive keeps native scrolling available.
        if(!previewWheelBoundaries.has(body)){
            body.addEventListener('wheel',event=>event.stopPropagation(),{passive:true});
            previewWheelBoundaries.add(body);
        }
        const previous=previewSessions.get(body);
        if(message.mime==='text/html'&&message.previewUrl&&previous?.htmlUrl===message.previewUrl&&!message.error){if(typeof message.uiCss==='string'&&previous.updateUiCSS)previous.updateUiCSS(message.uiCss);else previous.reloadHtml();return;}
        disposePreview(body);
        if(message.type==='preview-loading'){body.textContent='Loading '+String(message.name||'preview')+'…';return;}
        if(message.type==='layout-update'){previewLayout(message,body);return;}
        const session={id:message.id,closed:false,cleanups:[]};previewSessions.set(body,session);
        body.textContent='Loading preview...';
        try{
            if(message.error)throw new Error(message.error);
            if(message.mime==='application/x-cinterforge-zoomify'){
                const frame=document.createElement('iframe');frame.title=message.name+' Zoomify preview';
                frame.style.cssText='width:100%;height:100%;border:0;';
                frame.src='/code/zoomify/index.html?path='+encodeURIComponent(message.path);
                body.replaceChildren(frame);session.cleanups.push(()=>frame.remove());
            }else if(message.mime==='application/x-cinterforge-inform7')previewInform(message,body);
            else if(message.mime==='application/x-cinterforge-rivescript')previewConversation(message,body);
            else if(message.mime==='text/markdown')previewMarkdown(message,body,session);
            else if(['text/csv','text/tab-separated-values'].includes(message.mime))await previewSpreadsheet(message,body,session);
            else if(message.mime==='application/json')await previewJSON(message,body,session);
            else if(message.mime==='application/vnd.openxmlformats-officedocument.wordprocessingml.document')await previewDOCX(message,body,session);
            else if(message.mime==='text/html')await previewHtmlContent(message,body,session);
            else if(message.mime.startsWith('image/')){
                const image=document.createElement('img');image.alt=message.name;image.style.cssText='width:100%;height:100%;object-fit:contain;';image.onerror=()=>{if(!session.closed)body.textContent='Image could not be decoded';};image.src=previewData(message.mime,message.data);body.replaceChildren(image);
            }else if(message.mime.startsWith('audio/')){
                const audio=document.createElement('audio');audio.controls=true;audio.preload='metadata';audio.style.cssText='width:100%;margin:auto;';
                const url=URL.createObjectURL(new Blob([previewBytes(message.data)],{type:message.mime}));
                session.cleanups.push(()=>{audio.pause();audio.removeAttribute('src');audio.load();URL.revokeObjectURL(url);});audio.src=url;
                const heading=document.createElement('div');heading.style.padding='12px';heading.textContent=message.name;body.replaceChildren(heading,audio);
                audio.onerror=()=>{if(!session.closed)heading.textContent=message.name+' — audio codec unavailable in this WebView';};
            }else if(message.mime==='application/pdf')await previewPDF(message,body,session);
            else if(message.mime==='application/x-schematic')await previewSchematic(message,body,session);
            else if(message.mime.startsWith('model/'))await previewModel(message,body,session);
            else throw new Error('Unsupported preview format');
        }catch(error){if(!session.closed){disposePreview(body);body.textContent='Preview failed: '+String(error.message||error);}}
    }
    window.__cinterForgeRenderFilePreview=renderFilePreview;
    if(channel)channel.addEventListener('message',event=>{
        const message=event.data||{};
        if(message.type!=='preview-resource-response'&&message.type!=='spreadsheet-save-response')return;
        const pending=previewPending.get(message.requestId);if(!pending||pending.session.closed||pending.session.id!==message.id)return;
        clearTimeout(pending.timer);previewPending.delete(message.requestId);
        if(message.error)pending.reject(new Error(message.error));else if(message.type==='spreadsheet-save-response')pending.resolve();else pending.resolve({url:previewData(message.mime,message.data)});
    });

    /* ---------- CinterForge activity-bar logo menu ---------- */
    var cinterForgeMenu = null;
    var cinterForgeMenuButton = null;
    var cinterForgeEntries = [
        ['New Game','game-new',false],
        ['Save Game','game-save',false],
        ['Load Game','game-load',false],
        ['Delete Save','game-delete',false],
        ['Save World','save-world',true],
        ['Sync','sync',false],
        ['Build','build-story',true],
        ['Test','test',false],
        ['Play','play',false],
        ['Pretty Print','pretty-print',true],
        ['Quit','quit',true]
    ];
    var gameMenuRequests = {};
    var nextGameMenuRequest = 1;
    if (channel) channel.addEventListener('message', function (event) {
        var data=event && event.data || {};
        if (data.type !== 'game-menu-response') return;
        var pending=gameMenuRequests[String(data.requestId || '')];
        if (!pending) return;
        delete gameMenuRequests[String(data.requestId || '')];
        if (data.ok) pending.resolve(data.result || {});
        else pending.reject(new Error(String(data.error || 'Game menu action failed')));
    });
    function requestGameMenu(action, saveId) {
        if (!channel) return Promise.reject(new Error('CinterForge game menu bridge is unavailable'));
        var requestId='game-menu-' + nextGameMenuRequest++;
        return new Promise(function (resolve,reject) {
            gameMenuRequests[requestId]={resolve:resolve,reject:reject};
            channel.postMessage({type:'game-menu-request',requestId:requestId,action:action,saveId:String(saveId || '')});
        });
    }
    function saveLabel(save) {
        var label=normalize(save && save.label || 'Saved Game');
        var location=normalize(save && save.location || '');
        return location ? label + ' — ' + location : label;
    }
    async function showGameSaveMenu(button, action) {
        var rect=button.getBoundingClientRect();
        var result=await requestGameMenu('list');
        var saves=Array.isArray(result && result.saves) ? result.saves : [];
        closeCinterForgeMenu();
        var menu=document.createElement('div');
        menu.id='cinterforge-file-menu';
        menu.setAttribute('role','menu');
        menu.setAttribute('aria-label',action === 'load' ? 'Load Game' : 'Delete Save');
        menu.style.left=Math.max(0,rect.right + 4) + 'px';
        menu.style.top=Math.max(0,rect.top) + 'px';
        if (!saves.length) {
            var empty=document.createElement('button');
            empty.type='button'; empty.className='cinterforge-file-menu-item'; empty.disabled=true; empty.textContent='No Saved Games';
            menu.appendChild(empty);
        }
        saves.forEach(function (save) {
            var row=document.createElement('button');
            row.type='button'; row.className='cinterforge-file-menu-item'; row.setAttribute('role','menuitem'); row.textContent=saveLabel(save);
            row.addEventListener('click',async function (event) {
                event.preventDefault(); event.stopPropagation();
                if (action === 'delete' && !window.confirm('Delete "' + saveLabel(save) + '"?')) return;
                closeCinterForgeMenu();
                try { await requestGameMenu(action,String(save.id || '')); }
                catch (error) { window.alert(String(error && error.message || error)); }
            });
            menu.appendChild(row);
        });
        document.body.appendChild(menu); cinterForgeMenu=menu; cinterForgeMenuButton=button;
        var first=menu.querySelector('button:not([disabled])'); if(first) first.focus();
    }
    function closeCinterForgeMenu() {
        if (cinterForgeMenu) { cinterForgeMenu.remove(); cinterForgeMenu = null; }
        if (cinterForgeMenuButton) cinterForgeMenuButton.setAttribute('aria-expanded','false');
        cinterForgeMenuButton = null;
    }
    function openCinterForgeMenu(button) {
        if (cinterForgeMenu && cinterForgeMenuButton === button) { closeCinterForgeMenu(); return; }
        closeCinterForgeMenu();
        var rect = button.getBoundingClientRect();
        var menu = document.createElement('div');
        menu.id = 'cinterforge-file-menu';
        menu.setAttribute('role','menu');
        menu.setAttribute('aria-label','CinterForge');
        if (button.id === 'cinterforge-activity-menu') {
            menu.style.left = Math.max(0, rect.right + 4) + 'px';
            menu.style.top = Math.max(0, rect.top) + 'px';
        } else {
            menu.style.left = Math.max(0, rect.left) + 'px';
            menu.style.top = Math.max(0, rect.bottom) + 'px';
        }
        cinterForgeEntries.forEach(function (entry) {
            var row = document.createElement('button');
            row.type = 'button';
            row.className = 'cinterforge-file-menu-item' + (entry[2] ? ' group-start' : '');
            row.setAttribute('role','menuitem');
            row.textContent = entry[0];
            if (entry[1] === 'build-story' && isTerminalWrapperHost()) {
                row.setAttribute('data-story-build','');
                row.disabled = !canBuildTerminalStory;
            }
            row.addEventListener('click', async function (event) {
                event.preventDefault(); event.stopPropagation();
                var action=entry[1];
                if (action==='game-load') { await showGameSaveMenu(row,'load'); return; }
                if (action==='game-delete') { await showGameSaveMenu(row,'delete'); return; }
                if (action==='game-new') {
                    if (!window.confirm('Start a New Game? Unsaved game progress will be lost.')) return;
                    closeCinterForgeMenu();
                    try { await requestGameMenu('new'); } catch (error) { window.alert(String(error && error.message || error)); }
                    return;
                }
                if (action==='game-save') {
                    closeCinterForgeMenu();
                    try { await requestGameMenu('save'); } catch (error) { window.alert(String(error && error.message || error)); }
                    return;
                }
                closeCinterForgeMenu();
                if (action === 'build-story' && isTerminalWrapperHost()) requestTerminalBuild(false);
                else post('menu-action',{action:action});
            });
            menu.appendChild(row);
        });
        document.body.appendChild(menu);
        cinterForgeMenu = menu; cinterForgeMenuButton = button;
        button.setAttribute('aria-expanded','true');
        var first = menu.querySelector('button'); if (first) first.focus();
    }
    var cinterForgeLogoData = 'data:image/png;base64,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';
    window.addEventListener('message', function (event) {
        if (event.source !== window.parent || event.origin !== window.location.origin ||
            event.data?.type !== 'cinterforge-terminal-wrapper-state') return;
        var button = document.getElementById('cinterforge-activity-menu');
        if (button) button.setAttribute('aria-pressed', String(!!event.data.hidden));
    });
    function isTerminalWrapperHost() {
        try {
            return window.parent !== window &&
                window.parent.document.getElementById('codeoss-frame')?.contentWindow === window;
        } catch (_) { return false; } // IFPlayer or cross-origin workbench host.
    }
    function installCinterForgeMenu() {
        if (document.getElementById('cinterforge-activity-menu')) return;
        var activity = document.querySelector('.part.activitybar .content') || document.querySelector('.part.activitybar');
        if (!activity) return;
        var button = document.createElement('button');
        button.id = 'cinterforge-activity-menu';
        button.type = 'button';
        button.title = isTerminalWrapperHost() ? 'Show or hide Terminal menus, tabs and status' : 'CinterForge';
        button.setAttribute('aria-label',button.title);
        var wrapperHost = isTerminalWrapperHost();
        var wrapperHidden = wrapperHost && window.parent.document.getElementById('terminal-overlay')?.dataset.codeWrapperHidden === 'true';
        button.setAttribute('aria-pressed',String(wrapperHidden));
        button.setAttribute('aria-haspopup',String(!wrapperHost));
        button.setAttribute('aria-expanded','false');
        // Activity-bar slot width belongs to Code-OSS. An unstyled HTML button
        // uses WebKit's white system appearance and lets the source PNG grow.
        button.style.cssText = 'display:flex;align-items:center;justify-content:center;' +
            'box-sizing:border-box;width:36px;height:36px;padding:5px;margin:4px auto;' +
            'border:0;border-radius:4px;background:transparent;color:inherit;cursor:pointer';
        var img = document.createElement('img');
        img.style.cssText = 'display:block;width:24px;height:24px;max-width:100%;' +
            'object-fit:contain;background:transparent';
        img.src = cinterForgeLogoData;
        img.alt = '';
        button.appendChild(img);
        button.addEventListener('click', function (event) {
            event.preventDefault(); event.stopImmediatePropagation();
            // Inside Terminal, the logo toggles the outer HTML chrome. Keep
            // IFPlayer's menu untouched when the workbench is hosted elsewhere.
            if (isTerminalWrapperHost()) {
                window.parent.postMessage({type:'cinterforge-terminal-wrapper-toggle'}, window.location.origin);
                return;
            }
            openCinterForgeMenu(button);
        }, true);
        var compactMenu = activity.querySelector('.menubar.compact,.menubar-menu-button,.menubar');
        while (compactMenu && compactMenu.parentNode !== activity) compactMenu = compactMenu.parentNode;
        var before = compactMenu && compactMenu.parentNode === activity ? compactMenu : activity.firstChild;
        activity.insertBefore(button, before && before.parentNode === activity ? before : null);
    }
    document.addEventListener('pointerdown', function (event) {
        if (cinterForgeMenu && !cinterForgeMenu.contains(event.target) && !cinterForgeMenuButton?.contains?.(event.target)) closeCinterForgeMenu();
    }, true);
    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape' && cinterForgeMenu) { event.preventDefault(); closeCinterForgeMenu(); return; }
        if (!cinterForgeMenu) return;
        var rows = Array.prototype.slice.call(cinterForgeMenu.querySelectorAll('button'));
        var index = rows.indexOf(document.activeElement);
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            var delta = event.key === 'ArrowDown' ? 1 : -1;
            rows[(index + delta + rows.length) % rows.length].focus();
        }
    }, true);

    /* ---------- Panel terminal tabs ---------- */
    function panelBar() { return document.querySelector('.part.panel .composite-bar'); }
    function stockItems() { return Array.prototype.slice.call(document.querySelectorAll('.part.panel .composite-bar .action-item')); }
    function itemText(node) { return normalize(node ? node.textContent : '').toUpperCase(); }
    function isStockTerminal(node) {
        var child = node ? node.querySelector('[aria-label],[title]') : null;
        var meta = normalize([
            node && node.getAttribute('aria-label'), node && node.getAttribute('title'),
            child && child.getAttribute('aria-label'), child && child.getAttribute('title')
        ].join(' ')).toUpperCase();
        return itemText(node) === 'TERMINAL' || meta === 'TERMINAL' || meta.indexOf('TERMINAL ') === 0;
    }
    function terminalButton(name) {
        var button = document.createElement('button');
        button.type = 'button'; button.textContent = name; button.title = name;
        if (name === activeTerminal) button.classList.add('active');
        button.onclick = function () { post('activate-terminal', {name:name}); };
        return button;
    }
    function addTerminalButton() {
        var button = document.createElement('button');
        button.type = 'button'; button.className = 'add'; button.textContent = '+'; button.title = 'New Terminal';
        button.onclick = function () { post('new-terminal'); };
        return button;
    }
    function installTerminalTabs() {
        var bar = panelBar(); if (!bar) return;
        var items = stockItems(), terminal = null, output = null;
        for (var i = 0; i < items.length; i += 1) {
            if (!terminal && isStockTerminal(items[i])) terminal = items[i];
            if (!output && itemText(items[i]) === 'OUTPUT') output = items[i];
        }
        if (terminal) terminal.classList.add('cinterforge-stock-terminal-parent');
        var strip = document.getElementById('cinterforge-terminal-tabs');
        if (!strip) {
            strip = document.createElement('div'); strip.id = 'cinterforge-terminal-tabs';
            if (output && output.parentElement) output.parentElement.insertBefore(strip, output.nextSibling);
            else bar.appendChild(strip);
        }
        var renderKey = JSON.stringify([terminalNames, activeTerminal]);
        if (strip.getAttribute('data-render-key') !== renderKey) {
            while (strip.firstChild) strip.removeChild(strip.firstChild);
            for (var n = 0; n < terminalNames.length; n += 1) strip.appendChild(terminalButton(terminalNames[n]));
            strip.appendChild(addTerminalButton()); strip.setAttribute('data-render-key', renderKey);
        }
        document.body.classList.add('cinterforge-terminal-tabs-ready');
    }

    function bindBuildIcon() {
        var nodes = document.querySelectorAll('[aria-label^="Run and Debug"]');
        for (var i = 0; i < nodes.length; i += 1) {
            var node = nodes[i]; if (node.getAttribute('data-cinterforge-build-bound') === '1') continue;
            var nativeTerminal = isTerminalWrapperHost();
            var label = nativeTerminal ? 'Build and Play Story' : 'Build Story';
            node.setAttribute('data-cinterforge-build-bound','1'); node.setAttribute('aria-label',label); node.setAttribute('title',label);
            node.addEventListener('click', function (event) { event.preventDefault(); event.stopImmediatePropagation(); if (isTerminalWrapperHost()) requestTerminalBuild(true); else post('menu-action', {action:'build-story'}); }, true);
        }
    }
    function apply() { installCinterForgeMenu(); bindBuildIcon(); refreshBuildCapability(); installZMachinePanelTab(); }
    function installZMachinePanelTab() {
        // Server authoring exposes Z-Machine as a peer of PROBLEMS / OUTPUT /
        // TERMINAL while retaining Code's native terminal-instance selector on
        // the right. Local file:// authoring keeps its existing presentation.
        if (window.location.protocol === 'file:') return;
        var bar = panelBar(); if (!bar) return;
        var existing = document.getElementById('cinterforge-zmachine-panel-tab');
        if (existing) return;
        var items = stockItems(), terminal = null;
        for (var i = 0; i < items.length; i += 1) if (!terminal && isStockTerminal(items[i])) terminal = items[i];
        if (!terminal || !terminal.parentElement) return;
        var peer = terminal.cloneNode(true);
        peer.id = 'cinterforge-zmachine-panel-tab';
        peer.removeAttribute('aria-selected');
        var labels = peer.querySelectorAll('[aria-label],[title]');
        for (var j = 0; j < labels.length; j += 1) { labels[j].setAttribute('aria-label','Z-Machine'); labels[j].setAttribute('title','Z-Machine'); }
        var textNodes = peer.querySelectorAll('.action-label');
        if (textNodes.length) textNodes[0].textContent = 'Z-MACHINE';
        else peer.textContent = 'Z-MACHINE';
        peer.addEventListener('click', function (event) {
            event.preventDefault(); event.stopImmediatePropagation();
            post('activate-terminal', {name:'Z-Machine'});
        }, true);
        terminal.parentElement.insertBefore(peer, terminal);
    }
    if (channel) channel.onmessage = function (event) {
        if (!event || !event.data || event.data.type !== 'terminal-tabs') return;
        installZMachinePanelTab();
        return; // Native Code terminal instance tabs remain authoritative.
        var incoming = Array.isArray(event.data.names) ? event.data.names : [], filtered = [];
        for (var i = 0; i < incoming.length; i += 1) {
            var name = String(incoming[i] || ''); if (name === 'Z-Machine' || /^Terminal \d+$/.test(name)) filtered.push(name);
        }
        terminalNames = filtered.length ? filtered : ['Z-Machine','Terminal 1'];
        terminalNames.sort(function (a,b) { if (a === 'Z-Machine') return -1; if (b === 'Z-Machine') return 1; return Number((a.match(/\d+/)||['0'])[0])-Number((b.match(/\d+/)||['0'])[0]); });
        activeTerminal = String(event.data.active || ''); installTerminalTabs();
    };
    // Do not observe the entire Code workbench DOM. VS Code mutates it continuously
    // during layout/editor/terminal activity; invoking apply() for every childList
    // mutation can monopolize the browser main thread and make the embedded server
    // workbench appear completely frozen. File-menu shaping is already event-driven,
    // terminal tabs are refreshed by their BroadcastChannel, and a bounded startup
    // sequence is sufficient for the persistent activity-bar affordance.
    document.addEventListener('DOMContentLoaded',apply,{once:true});
    [0, 100, 300, 750, 1500, 3000].forEach(function (delay) { setTimeout(apply,delay); });
    window.addEventListener('load',apply,{once:true});
    console.info('[CinterForge Code UI] workbench customization loaded current-source-v6');
}());
