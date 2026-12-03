/*
 * CINTERFORGE MODULE PURPOSE
 * IFPlayer presentation controller: CIFLobby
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

// Project-open status is independent of the Code/Map/Test viewport blockers.
// A single current message is shown in the existing title/status bar.
const CIFProjectLoadingStatus = {
    update(message, state = 'loading') {
        if (state === 'loading' && this.state === 'ready') {
            return;
        }
        this.state = state;
        const element = document.getElementById('if-project-loading-status');
        if (!element) {
            return;
        }
        element.textContent = message;
        element.dataset.state = state;
        element.title = message;
    }
};

window.addEventListener('ifplayer:world-loaded', (event) => {
    const { game, rooms, connections } = event.detail || {};
    if (rooms === undefined) {
        return;
    }
    const name = game ? `${game} · ` : '';
    CIFProjectLoadingStatus.update(`World loaded: ${name}${rooms} rooms, ${connections || 0} connections`);
});

//========= Copyright 2025+, CinterForge, Inc. All rights reserved. ============
//
// CIFLobby
// ---------------------------------------------------------------------------
// Lobby-facing application owner for the Interactive Fiction Player.  This is
// the presentation entry point: it loads presentation/runtime configuration,
// binds the HTML controls to the subsystem classes, establishes the polling
// loops, and starts the initial Graph/Map/Session render.
//
// The class deliberately does not own game rules or Z-machine state.  Those
// remain authoritative in the IFPlayer runtime.  CIFLobby coordinates
// browser presentation only and delegates substantial work to CIFRuntime,
// CIFWorldStore, CIFPanels, CIFAgents, CIFGraph, and
// CIFMapRuntime.  Keeping that boundary explicit lets the IFPlayer slot into the
// same Lobby/application lifecycle style used elsewhere in CinterForge.
//
// All methods are static because the page has one Lobby presentation owner.
// Compatibility aliases at the bottom keep the existing generated HTML and
// event callbacks working while the codebase migrates away from the original
// monolithic CIFUIState.js globals.
//
//=============================================================================

const SESSION_DISPLAY_PROFILES = {
    modern: { id:'modern', stringKey:'session_display_profile_modern' },
    'apple-ii': { id:'apple-ii', stringKey:'session_display_profile_apple_ii', columns:40, foreground:'#66FF66', background:'#001400', accent:'#B8FFB8' },
    'commodore-pet': { id:'commodore-pet', stringKey:'session_display_profile_commodore_pet', columns:40, foreground:'#B7B7B7', background:'#1A1A1A', accent:'#FFFFFF' },
    'commodore-vic-20': { id:'commodore-vic-20', stringKey:'session_display_profile_commodore_vic20', columns:22, foreground:'#8FE8E8', background:'#18243D', accent:'#FFFFFF' },
    'commodore-64': { id:'commodore-64', stringKey:'session_display_profile_commodore_64', columns:40, foreground:'#A8A8A8', background:'#352879', accent:'#FFFFFF' },
    'atari-400-800': { id:'atari-400-800', stringKey:'session_display_profile_atari_400_800', columns:40, foreground:'#FFB84D', background:'#160900', accent:'#FFE0A3' },
    'zx-spectrum': { id:'zx-spectrum', stringKey:'session_display_profile_zx_spectrum', columns:256, foreground:'#FFFFFF', background:'#0000AA', accent:'#FFFF00' },
    'bbc-micro': { id:'bbc-micro', stringKey:'session_display_profile_bbc_micro', columns:40, foreground:'#33FF33', background:'#001800', accent:'#FFFF33' },
    msx1: { id:'msx1', stringKey:'session_display_profile_msx1', columns:40, foreground:'#FFFFFF', background:'#183A8A', accent:'#FF4444' },
    'amstrad-cpc': { id:'amstrad-cpc', stringKey:'session_display_profile_amstrad_cpc', columns:320, foreground:'#FFFF00', background:'#000080', accent:'#00FFFF' },
    'ibm-pc-cga': { id:'ibm-pc-cga', stringKey:'session_display_profile_ibm_pc_cga', columns:80, foreground:'#55FFFF', background:'#0000AA', accent:'#FF55FF' },
    'ibm-pc-ega': { id:'ibm-pc-ega', stringKey:'session_display_profile_ibm_pc_ega', columns:80, foreground:'#FFFF55', background:'#000055', accent:'#55FF55' },
    'ibm-pc-vga': { id:'ibm-pc-vga', stringKey:'session_display_profile_ibm_pc_vga', columns:80, foreground:'#E0E0E0', background:'#101820', accent:'#55AAFF' },
    'vt100-terminal': { id:'vt100-terminal', stringKey:'session_display_profile_vt100_terminal', columns:80, foreground:'#33FF33', background:'#001800', accent:'#99FF99' },
    'unix-ansi-terminal': { id:'unix-ansi-terminal', stringKey:'session_display_profile_unix_ansi_terminal', columns:80, foreground:'#FFB000', background:'#050505', accent:'#FFFF66' },
    'macintosh-128k': { id:'macintosh-128k', stringKey:'session_display_profile_macintosh_128k', columns:512, foreground:'#000000', background:'#FFFFFF', accent:'#000000' },
    'atari-st': { id:'atari-st', stringKey:'session_display_profile_atari_st', columns:320, foreground:'#202020', background:'#C0C0C0', accent:'#000080' },
    'amiga-ocs': { id:'amiga-ocs', stringKey:'session_display_profile_amiga_ocs', columns:320, foreground:'#FFFFFF', background:'#0055AA', accent:'#FF8800' },
    'trs-80': { id:'trs-80', stringKey:'session_display_profile_trs_80', columns:64, foreground:'#D8D8D8', background:'#000000', accent:'#FFFFFF' }
};
const SESSION_DISPLAY_PROFILE_STORAGE_KEY = 'cinterforge.ifplayer.sessionDisplayProfile';
const SESSION_DISPLAY_PROFILE_DEFAULT = 'commodore-64';

// A Project switch tears down the fixed-port server, stages the selected Project,
// then rebinds the same port. Composite Projects such as Frobozz may legitimately
// regenerate several derived story worlds during that staging pass. Keep the
// already-loaded catalog alive long enough for that real backend work to finish.
const PROJECT_SWITCH_READY_TIMEOUT_MS = 180000;

class CIFLobby {


    static setAuthoringServerAvailability(available) {
        const offline=!available;
        document.documentElement.dataset.authoringServer=offline?'offline':'online';
        for(const id of ['save-world','asset-push-button','asset-pull-button','build-story','play-built-player','generate-cards']) {
            const button=ifGetElementById(id);
            if (!button) {
                continue;
            }
            if (id === 'build-story') {
                CIFCommands.RefreshBuildButton();
                continue;
            }
            button.disabled = offline;
            if (offline) {
                button.title='Requires the CinterForge authoring server';
            }
            else if(button.title==='Requires the CinterForge authoring server')button.removeAttribute('title');
        }
    }

    static installLocalCodeWorkspaceBridge() {
        if (window.CINTERFORGE_IF_LOCAL_CODE_BRIDGE_BOUND===true) {
            return;
        }
        window.CINTERFORGE_IF_LOCAL_CODE_BRIDGE_BOUND=true;
        window.addEventListener('message',async event=>{
            const frame=ifGetElementById('code-workbench');
            if (!frame||event.source!==frame.contentWindow||event.data?.type!=='cinterforge-code-request') {
                return;
            }
            const id=String(event.data.id||''), body=event.data.body||{}, operation=String(body.operation||'');
            const reply=(ok,payload={},error='',error_code='')=>event.source?.postMessage({type:'cinterforge-code-response',id,ok,payload,error,error_code},'*');
            const project=window.CINTERFORGE_IF_LOCAL_WORLD_FILES;
            if(!(project instanceof Map)){reply(false,{},'No local CinterForge Project is loaded','not_found');
            return;
            }
            const clean=value=>String(value||'').replace(/\\/g,'/').replace(/^\/+|\/+$/g,'');
            const virtual=clean(body.path);
            const resolve=value=>{
                const path=clean(value);
                if (path==='Project') {
                    return {map:project,path:'',root:'Project'};
                }
                if (path.startsWith('Project/')) {
                    return {map:project,path:path.slice(8),root:'Project'};
                }
                return null;
            };
            const target=resolve(virtual);
            const isDirectory=(map,dir)=>{if(!(map instanceof Map))return false;
                const prefix=dir?`${dir}/`:'';
                for(const key of map.keys())if(String(key).startsWith(prefix))return true;
                return dir==='';
                };
            try{
                if(operation==='workspace-state'){reply(true,{revision:String(window.CINTERFORGE_IF_LOCAL_WORLD_REVISION||1)});
                    return;
                    }
                if(operation==='stat' && virtual===''){reply(true,{type:'directory',mtime:0,size:0});
                return;
                }
                if(operation==='read-directory' && virtual===''){
                    const entries=[{name:'Project',type:'directory'}];
                    reply(true,{entries});
                    return;
                }
                if(!target || !(target.map instanceof Map)){reply(false,{},`Not found: ${virtual}`,'not_found');
                return;
                }
                const {map,path}=target,file=map.get(path);
                if(operation==='stat'){
                    if(file){reply(true,{type:'file',mtime:Number(file.lastModified||0),size:Number(file.size||0)});
                        return;
                        }
                    if(isDirectory(map,path)){reply(true,{type:'directory',mtime:0,size:0});
                    return;
                    }
                    reply(false,{},`Not found: ${virtual}`,'not_found');
                    return;
                }
                if(operation==='read-directory'){
                    if(!isDirectory(map,path)){reply(false,{},`Not a directory: ${virtual}`,'not_directory');
                    return;
                    }
                    const prefix=path?`${path}/`:'';
                     const children=new Map();
                    for(const keyValue of map.keys()){const key=String(keyValue);
                        if (!key.startsWith(prefix)) {
                            continue;
                        }
                        const rest=key.slice(prefix.length);
                        if (!rest) {
                            continue;
                        }
                        const slash=rest.indexOf('/');
                        const name=slash<0?rest:rest.slice(0,slash);
                        children.set(name,slash<0?'file':'directory');
                        }
                    reply(true,{entries:Array.from(children,([name,type])=>({name,type}))});
                    return;
                }
                if(operation==='read-file'){
                    if(!file){reply(false,{},`Not found: ${virtual}`,'not_found');
                    return;
                    }
                    const bytes=new Uint8Array(await file.arrayBuffer());
                        let binary='';
                        for(let i=0;i<bytes.length;i+=0x8000)binary+=String.fromCharCode(...bytes.subarray(i,i+0x8000));
                        reply(true,{data:btoa(binary),mtime:Number(file.lastModified||0),size:Number(file.size||0)});
                        return;
                }
                if(target.root==='Assets'){reply(false,{},'Shared Assets are read-only in local browser mode','permission_denied');
                    return;
                    }
                if(operation==='write-file'){const binary=atob(String(body.data||''));
                    const bytes=new Uint8Array(binary.length);
                    for(let i=0;
                    i<binary.length;
                    i++)bytes[i]=binary.charCodeAt(i);
                    map.set(path,new File([bytes],path.split('/').pop()||'file',{lastModified:Date.now()}));
                    window.CINTERFORGE_IF_LOCAL_WORLD_REVISION=Number(window.CINTERFORGE_IF_LOCAL_WORLD_REVISION||0)+1;
                    reply(true,{});
                    return;
                    }
                if(operation==='create-directory'){window.CINTERFORGE_IF_LOCAL_WORLD_REVISION=Number(window.CINTERFORGE_IF_LOCAL_WORLD_REVISION||0)+1;
                    reply(true,{});
                    return;
                    }
                if(operation==='delete'){const prefix=path?`${path}/`:'';
                    for(const key of Array.from(map.keys()))if(key===path||key.startsWith(prefix))map.delete(key);
                    window.CINTERFORGE_IF_LOCAL_WORLD_REVISION=Number(window.CINTERFORGE_IF_LOCAL_WORLD_REVISION||0)+1;
                    reply(true,{});
                    return;
                    }
                if(operation==='rename'){const dest=resolve(body.target);
                    if(!dest||dest.map!==map||dest.root!=='Project'){reply(false,{},'Rename must remain inside Project','permission_denied');
                    return;
                    }const prefix=path?`${path}/`:'';
                    for(const key of Array.from(map.keys()))if(key===path||key.startsWith(prefix)){const suffix=key===path?'':key.slice(path.length);
                    map.set(dest.path+suffix,map.get(key));
                    map.delete(key);
                    }window.CINTERFORGE_IF_LOCAL_WORLD_REVISION=Number(window.CINTERFORGE_IF_LOCAL_WORLD_REVISION||0)+1;
                    reply(true,{});
                    return;
                    }
                reply(false,{},`Unsupported local Project workspace operation: ${operation}`,'permission_denied');
            }catch(err){reply(false,{},String(err?.message||err),'unknown');
            }
        });
    }

    static installLocalCodeControlBridge() {
        if (window.CINTERFORGE_IF_LOCAL_CONTROL_BRIDGE) {
            return;
        }
        if (typeof BroadcastChannel!=='function') {
            return;
        }
        const channel=new BroadcastChannel('cinterforge-ifplayer-control');
        window.CINTERFORGE_IF_LOCAL_CONTROL_BRIDGE=channel;
        channel.onmessage=async event=>{
            const request=event?.data;
            if (!request||request.type!=='request') {
                return;
            }
            const id=String(request.id||''),path=String(request.path||''),body=request.body||{};
            const respond=(ok,payload={},error='',error_code='')=>channel.postMessage({type:'response',id,ok,payload,error,error_code});
            try{
                if(path==='/host/player-session'){
                    const result=await CIFRuntime.playerSession();
                        respond(true,{revision:Number(window.CINTERFORGE_IF_LOCAL_SESSION_REVISION||0)+1,player_session:result?.player_session||result||{}});
                        window.CINTERFORGE_IF_LOCAL_SESSION_REVISION=Number(window.CINTERFORGE_IF_LOCAL_SESSION_REVISION||0)+1;
                        return;
                }
                if(path==='/host/code-terminal-command'){
                    const result=await CIFRuntime.playerCommand(String(body.command||''));
                        respond(true,result||{});
                        return;
                }
                if(path==='/host/js-console-command'){
                    const source=String(body.command||'');
                    try{const value=(0,eval)(source);
                        const resolved=value&&typeof value.then==='function'?await value:value;
                        respond(true,{text:typeof resolved==='string'?resolved:String(resolved)});
                        }
                    catch(error){respond(true,{text:`${error?.name||'Error'}: ${error?.message||error}`,error:true});
                    }
                    return;
                }
                respond(false,{},`Standalone Project has no authoring host for ${path}`,'authoring_host_unavailable');
            }catch(error){respond(false,{},String(error?.message||error),'local_control_error');
            }
        };
    }

    static async openLocalWorldFiles(fileList, { preserveAssets = false } = {}) {
        const files=Array.from(fileList||[]);
        if (!files.length) {
            return false;
        }
        const rawFiles=files.map(file=>({file,rel:String(file.webkitRelativePath||file.name||'').replace(/\\/g,'/').replace(/^\/+/, '')}));
        const mapEntry=rawFiles.find(entry=>entry.rel==='Story/dungeon_map.json'||entry.rel.endsWith('/Story/dungeon_map.json'));
        if (!mapEntry) {
            throw new Error('Selected folder is not a CinterForge Project (Story/dungeon_map.json is missing)');
        }
        const marker='Story/dungeon_map.json';
        const rootPrefix=mapEntry.rel.slice(0,mapEntry.rel.length-marker.length);
        const paths=new Map();
        for(const entry of rawFiles){
            if (rootPrefix&&!entry.rel.startsWith(rootPrefix)) {
                continue;
            }
            const rel=rootPrefix?entry.rel.slice(rootPrefix.length):entry.rel;
            if (rel) {
                paths.set(rel,entry.file);
            }
        }
        const sourceProject=[...paths.keys()].some(key=>key.startsWith('Source/')) && paths.has('Story/dungeon_map.json');
        const hasFrozenWorld=paths.has('Story/world_data.json') && paths.has('Story/world_svg.svg');

        // The selected directory is the browser-local Project workspace. Layer it over
        // the editor resource boundary. Browser picker File objects are immutable;
        // Code writes update the mounted Project map for this browser session.
        const priorFetch=window.__CINTERFORGE_IF_LOCAL_WORLD_PRIOR_FETCH||window.fetch.bind(window);
        window.__CINTERFORGE_IF_LOCAL_WORLD_PRIOR_FETCH=priorFetch;
        window.CINTERFORGE_IF_LOCAL_WORLD_FILES=paths;
        window.CINTERFORGE_IF_LOCAL_WORLD_REVISION=Number(window.CINTERFORGE_IF_LOCAL_WORLD_REVISION||0)+1;
        this.installLocalCodeWorkspaceBridge();
        this.installLocalCodeControlBridge();
        window.fetch=async function(input,init){
            const raw=typeof input==='string'?input:(input&&input.url)||'';
            let u;
            try{u=new URL(raw,document.baseURI);
            }catch(_){return priorFetch(input,init);
            }
            let rel='';
            try{
                if(u.protocol==='file:'){const base=new URL('.',document.baseURI);
                    rel=decodeURIComponent(u.pathname.slice(base.pathname.length)).replace(/^\/+/, '');
                    }
                else rel=decodeURIComponent(u.pathname).replace(/^\/+/, '');
            } catch (_) {
            }
            const file=paths.get(rel);
            if (file) {
                return new Response(file,{status:200,headers:{'Content-Type':file.type||'application/octet-stream'}});
            }
            return priorFetch(input,init);
        };
        const priorResolver=window.CINTERFORGE_IF_FILE_RESOURCE_URL;
        window.CINTERFORGE_IF_LOCAL_WORLD_URLS=new Map();
        window.CINTERFORGE_IF_FILE_RESOURCE_URL=function(key){
            const clean=String(key||'').replace(/^\/+/, '');
            let file=paths.get(clean),cacheKey=clean;
            if(file){
                if (!window.CINTERFORGE_IF_LOCAL_WORLD_URLS.has(cacheKey)) {
                    window.CINTERFORGE_IF_LOCAL_WORLD_URLS.set(cacheKey,URL.createObjectURL(file));
                }
                return window.CINTERFORGE_IF_LOCAL_WORLD_URLS.get(cacheKey);
            }
            return typeof priorResolver==='function'?priorResolver(clean):'';
        };

        let map={};
        try{map=JSON.parse(await paths.get('Story/dungeon_map.json').text());
            }catch(err){throw new Error(`Selected World dungeon_map.json is invalid: ${err.message||err}`);
            }
        const storyId=String(map.story_id||'').trim();
        const alias=(storyId.replace(/^STORY-/i,'')||'world').toLowerCase();
        window.CINTERFORGE_IF_MODE='single';
        window.CINTERFORGE_IF_RESOURCE_ONLY=true;
        // A Project chosen from the offline Project picker is authoritative for every
        // browser-only editor surface.  Keep this distinct from the shipped Player
        // shell so Build/Test can select story-only behavior without pretending the
        // Editor itself is the standalone Player.
        window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE=true;
        window.CINTERFORGE_IF_LOCAL_HAS_DERIVED_WORLD=hasFrozenWorld;
        window.CINTERFORGE_IF_API_READY=false;
        window.CINTERFORGE_IF_CONTROL_PORTS=null;
        window.CINTERFORGE_IF_CONTROL_PORT=0;
        window.CINTERFORGE_IF_SELECTED_STORY=alias;
        window.CINTERFORGE_IF_ACTIVE_GAME=alias; // compatibility mirror: selected Story only
        window.CINTERFORGE_IF_CINTER_GAME=alias;
        window.CINTERFORGE_IF_STORIES={[alias]:{title:storyId.replace(/^STORY-/i,'')||'Local World'}};
        window.CINTERFORGE_IF_PRIMARY_AGENTS={[alias]:'Agatha'};
        const zStory=[...paths.entries()].find(([key])=>/^Source\/Release\/.*\.z(?:3|4|5|8|blorb)$/i.test(key));
        if(zStory){
            window.CINTERFORGE_IF_STORY_BYTES=new Uint8Array(await zStory[1].arrayBuffer());
            window.CINTERFORGE_IF_STORY_FILENAME=zStory[0].split('/').pop();
            window.CINTERFORGE_IF_STORY_URL='';
        }else{
            window.CINTERFORGE_IF_STORY_BYTES=null;
            window.CINTERFORGE_IF_STORY_FILENAME='';
            window.CINTERFORGE_IF_STORY_URL='./Story/story.z8';
        }
        window.CINTERFORGE_IF_PROGRAM_URL='';
        window.CINTERFORGE_IF_PROGRAM=[];
        // The Editor owns a complete browser Z-machine runtime locally. Keep code
        // execution on that immutable runtime while the selected Pack supplies
        // only World/Story data. This avoids trying to import ES modules from an
        // external directory selected through the browser file picker.
        window.CINTERFORGE_IF_ZMACHINE_BASE_URL='./Runtime/Libs/ZMachine/dist/';
        presentationConfigurationLoading=null;
        lastLiveState=null;
        panelData={};
        // A first-class source Project intentionally contains Source/Data/Story, not
        // --update-data's frozen presentation products. Do not issue bogus requests
        // for world_data/world_svg/panels/unified_scene when the user correctly picks
        // Story/STORY-*. The source and Z-machine remain authorable/runnable; frozen
        // world surfaces are enabled only when the selected directory actually owns them.
        if(hasFrozenWorld){
            try{await loadWorldDataForGame(alias,true);
            } catch (_) {
            }
            await this.loadPresentationConfiguration();
            await refreshMajorSurfaces(0,true);
            await loadPanelData(()=>switchPanel(activePanel));
            refreshAgentThumbnailSources();
        }else{
            await this.loadPresentationConfiguration();
            console.info('[ifplayer] source Project opened without derived world presentation', {story:storyId||alias, sourceProject, projectFiles:paths.size});
            // Build the source-project graph immediately from Story/dungeon_map.json.
            // This is independent of shared Assets and prevents Graph from retaining
            // the shell's "Loading graph..." placeholder while the Assets picker is open.
            await refreshMajorSurfaces(Number(window.CINTERFORGE_IF_LOCAL_WORLD_REVISION||0), true);
        }
        this.updateHeaderPresentation({});
        // Project remains the real packaged Code-OSS workbench offline.  Do not
        // replace it with a second Project UI merely because the authoring server
        // is absent.  The workbench itself decides which server-backed operations
        // are unavailable; the Editor keeps the browsing context mounted.
        const codeFrame=ifGetElementById('code-workbench');
        if(codeFrame){ codeFrame.hidden=false;
            if (codeFrame.dataset.loaded==='unavailable') {
                delete codeFrame.dataset.loaded;
            }
            }
        const offlineProject=ifGetElementById('code-offline');
        if (offlineProject) {
            offlineProject.hidden=true;
        }
        setLiveIndicator(`Local Project opened · ${storyId||alias} · authoring server offline`);
        if(window.CINTERFORGE_IF_PLAYER_SHELL===true){
            window.CINTERFORGE_IF_PLAYER_NEEDS_PACK=false;
            await this.bootstrapViewer();
            this.setPlayerSplash('ready','Ready');
        }else{
            // The offline editor initially reaches Code before a Project has been
            // selected, so the workbench iframe can still be about:blank when the
            // Load Story overlay is dismissed.  Opening a Project is the state
            // transition that makes the Code workspace usable: explicitly enter
            // Code again now, after the Project filesystem and story bytes are
            // mounted.  setStageMode owns the one canonical Code-OSS navigation
            // path and will start the packaged workbench when needed.
            await setStageMode('code', { persist: false });
            // A successful local Project activation must dismiss the catalog.
            // The Project and shared Assets mounts are now live; leaving the startup
            // overlay visible makes a successful load look like a failure.
            this.setEditorStartup('ready');
        }
        return true;
    }

    static setEditorStartup(state, message='') {
        if (window.CINTERFORGE_IF_PLAYER_SHELL===true) {
            return;
        }
        const root=ifGetElementById('if_root'), splash=ifGetElementById('editor-startup');
        const status=ifGetElementById('editor-startup-status'), offline=ifGetElementById('editor-startup-offline');
        if (!root||!splash) {
            return;
        }
        const ready=state==='ready';
        root.classList.toggle('if_editor-starting',!ready);
        splash.hidden=ready;
        if (status) {
            status.textContent=message||'';
        }
        if (offline) {
            offline.hidden=state!=='offline';
        }
    }

    static editorPackGroups(fileList) {
        const files=Array.from(fileList||[]), groups=new Map();
        for(const file of files){
            const rel=String(file.webkitRelativePath||file.name||'').replace(/\\/g,'/').replace(/^\/+/, '');
            const suffix='/Story/dungeon_map.json';
            if(rel==='Story/dungeon_map.json'||rel.endsWith(suffix)){
                const root=rel==='Story/dungeon_map.json'?'':rel.slice(0,-suffix.length);
                const name=(root.split('/').filter(Boolean).pop()||'Story');
                groups.set(root,{name,files:[]});
            }
        }
        for(const entry of groups.values()){
            const root=[...groups.entries()].find(([,value])=>value===entry)?.[0]||'';
            const prefix=root?`${root}/`:'';
            entry.files=files.filter(file=>{
                const rel=String(file.webkitRelativePath||file.name||'').replace(/\\/g,'/').replace(/^\/+/, '');
                return prefix?rel.startsWith(prefix):true;
            });
        }
        return [...groups.values()].sort((a,b)=>a.name.localeCompare(b.name));
    }

    static renderEditorPackChoices(fileList) {
        const list=ifGetElementById('editor-startup-pack-list');
        if (!list) {
            return 0;
        }
        list.replaceChildren();
        const groups=this.editorPackGroups(fileList);
        for(const group of groups){
            const row=document.createElement('div');
            row.className='editor-pack-row';
            const label=document.createElement('span');
            label.textContent=group.name;
            const button=document.createElement('button');
            button.type='button';
            button.textContent='Load Story';
            button.addEventListener('click',async()=>{
                button.disabled=true;
                try{await this.openLocalWorldFiles(group.files);
                }
                catch(error){button.disabled=false;
                    const status=ifGetElementById('editor-startup-status');
                    if(status)status.textContent=`Load Story failed: ${error.message||error}`;
                    }
            });
            row.append(label,button);
            list.append(row);
        }
        return groups.length;
    }

    static async cacheEditorPackFiles(fileList) {
        const files=Array.from(fileList||[]);
        if (!files.length) {
            return;
        }
        try{
            const db=await new Promise((resolve,reject)=>{
                const request=indexedDB.open('cinterforge-if-editor',1);
                request.onupgradeneeded=()=>{if(!request.result.objectStoreNames.contains('startup'))request.result.createObjectStore('startup');
                    };
                request.onsuccess=()=>resolve(request.result);
                request.onerror=()=>reject(request.error);
            });
            const records=files.map(file=>({name:file.name,type:file.type,lastModified:file.lastModified,rel:String(file.webkitRelativePath||file.name||''),blob:file}));
            await new Promise((resolve,reject)=>{const tx=db.transaction('startup','readwrite');
                tx.objectStore('startup').put(records,'project-files');
                tx.oncomplete=resolve;
                tx.onerror=()=>reject(tx.error);
                });
            db.close();
        }catch(error){console.warn('[ifplayer] could not cache Project selection',error);
        }
    }

    static async restoreCachedEditorPackFiles() {
        try{
            const db=await new Promise((resolve,reject)=>{
                const request=indexedDB.open('cinterforge-if-editor',1);
                request.onupgradeneeded=()=>{if(!request.result.objectStoreNames.contains('startup'))request.result.createObjectStore('startup');
                    };
                request.onsuccess=()=>resolve(request.result);
                request.onerror=()=>reject(request.error);
            });
            const records=await new Promise((resolve,reject)=>{const tx=db.transaction('startup','readonly');
                const request=tx.objectStore('startup').get('project-files');
                request.onsuccess=()=>resolve(request.result||[]);
                request.onerror=()=>reject(request.error);
                });
            db.close();
            const files=records.map(record=>{const file=new File([record.blob],record.name,{type:record.type||'',lastModified:record.lastModified||Date.now()});
                Object.defineProperty(file,'webkitRelativePath',{value:record.rel||record.name});
                return file;
                });
            const count=this.renderEditorPackChoices(files);
            if(count){const status=ifGetElementById('editor-startup-status');
                if(status)status.textContent=`Authoring server unavailable · restored ${count} local ${count===1?'project':'projects'}`;
                }
            return count;
        }catch(error){console.warn('[ifplayer] could not restore cached Project selection',error);
        return 0;
        }
    }

    static showProjectLoadScreen() {
        if (window.CINTERFORGE_IF_PLAYER_SHELL===true) {
            return false;
        }
        const hasStory=Boolean(window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE||window.CINTERFORGE_IF_ACTIVE_GAME);
        const heading=ifGetElementById('editor-startup-heading');
        const status=ifGetElementById('editor-startup-status');
        const offline=ifGetElementById('editor-startup-offline');
        const cancel=ifGetElementById('editor-cancel-project');
        if (heading) {
            heading.textContent='Load Story';
        }
        if (status) {
            status.textContent='Choose a CinterForge Project';
        }
        if (offline) {
            offline.hidden=false;
        }
        if (cancel) {
            cancel.hidden=!hasStory;
        }
        this.setEditorStartup('offline', status?.textContent||'Choose a CinterForge Project');
        void this.restoreCachedEditorPackFiles();
        return true;
    }

    static dismissProjectLoadScreen() {
        if (window.CINTERFORGE_IF_PLAYER_SHELL===true) {
            return false;
        }
        if (!(window.CINTERFORGE_IF_LOCAL_WORLD_ACTIVE||window.CINTERFORGE_IF_ACTIVE_GAME)) {
            return false;
        }
        const heading=ifGetElementById('editor-startup-heading');
        const cancel=ifGetElementById('editor-cancel-project');
        if (heading) {
            heading.textContent='CinterForge Interactive Fiction';
        }
        if (cancel) {
            cancel.hidden=true;
        }
        this.setEditorStartup('ready');
        return true;
    }

    static dispatchCodeMenuAction(action) {
        const name=String(action||'');
        console.info('[CinterForge menu] command',name);
        void CIFCommands.Dispatch(name);
        return true;
    }

    static async handleGameMenuRequest(channel, request) {
        const requestId=String(request?.requestId||'');
        const action=String(request?.action||'');
        const saveId=String(request?.saveId||'');
        try {
            let result=null;
            if (action==='list') {
                result=await CIFRuntime.playerSaves();
            } else if (action==='new') {
                result=await CIFRuntime.playerNew();
            } else if (action==='save') {
                result=await CIFRuntime.playerSave();
            } else if (action==='load') {
                result=await CIFRuntime.playerRestore(saveId);
            } else if (action==='delete') {
                result=await CIFRuntime.playerDelete(saveId);
            } else {
                throw new Error(`Unknown game menu action: ${action}`);
            }
            channel.postMessage({type:'game-menu-response',requestId,action,ok:true,result});
        } catch (error) {
            channel.postMessage({type:'game-menu-response',requestId,action,ok:false,error:String(error?.message||error)});
        }
    }

    static installCodeMenuBridge() {
        if (window.CINTERFORGE_IF_CODE_MENU_BRIDGE||typeof BroadcastChannel!=='function') {
            return;
        }
        const channel=new BroadcastChannel('cinterforge-ifplayer-code-ui');
        window.CINTERFORGE_IF_CODE_MENU_BRIDGE=channel;
        channel.addEventListener('message',event=>{
            if (event?.data?.type==='menu-action') {
                this.dispatchCodeMenuAction(event.data.action);
            }
            if (event?.data?.type==='game-menu-request') {
                void this.handleGameMenuRequest(channel,event.data);
            }
            if (event?.data?.type==='build-story-state') {
                CIFCommands.SetBuildBusy(event.data.building===true);
            }
        });
    }

    static async openLocalAssetFiles(_fileList) {
        throw new Error('Local Assets folders are retired; normal assets are Cloudflare-only.');
    }

    static requestLocalAssets() {
        const status=ifGetElementById('editor-startup-status');
        if (status) {
            status.textContent='Cloudflare Assets are unavailable';
        }
        this.setEditorStartup('offline',status?.textContent||'Cloudflare Assets are unavailable');
    }

    static bindEditorStartupFallback() {
        const choose=ifGetElementById('editor-choose-project'), picker=ifGetElementById('editor-project-picker'), chooseAssets=ifGetElementById('editor-choose-assets'), assetsPicker=ifGetElementById('editor-assets-picker'), cancel=ifGetElementById('editor-cancel-project');
        this.installCodeMenuBridge();
        if(cancel&&!cancel.dataset.bound){
            cancel.dataset.bound='1';
            cancel.addEventListener('click',()=>this.dismissProjectLoadScreen());
            document.addEventListener('keydown',event=>{
                if(event.key==='Escape'&&!ifGetElementById('editor-startup')?.hidden&&ifGetElementById('if_root')?.classList.contains('if_editor-starting')){
                    if (this.dismissProjectLoadScreen()) {
                        event.preventDefault();
                    }
                }
            });
        }
        if(choose&&picker&&!choose.dataset.bound){
            choose.dataset.bound='1';
            choose.addEventListener('click',()=>picker.click());
            picker.addEventListener('change',async()=>{
                const count=this.renderEditorPackChoices(picker.files);
                if (count) {
                    await this.cacheEditorPackFiles(picker.files);
                }
                const status=ifGetElementById('editor-startup-status');
                if(status)status.textContent=count?`Authoring server unavailable · ${count} local ${count===1?'project':'projects'} found`:'No CinterForge Projects found in that folder';
            });
        }
    }

    static fullStoryTitle(game) {
        const key=String(game||activeGameKey()||'').trim();
        const metadata=window.CINTERFORGE_IF_STORIES&&window.CINTERFORGE_IF_STORIES[key];
        const title=String(metadata&&metadata.title||'').trim();
        if (title) {
            return title;
        }
        if(unifiedSpatialScene&&unifiedSpatialScene.games&&unifiedSpatialScene.games[key]){
            const spatialTitle=String(unifiedSpatialScene.games[key].title||'').trim();
                if (spatialTitle) {
                    return spatialTitle;
                }
        }
        const liveTitle=String(lastLiveState&&lastLiveState.player_session&&lastLiveState.player_session.story_title||'').trim();
        return liveTitle||key||uiString('interactive_fiction_title','Interactive Fiction');
    }

    static updateHeaderPresentation(liveState = lastLiveState || {}) {
        const applicationTitle = uiString('interactive_fiction_title', 'CinterForge Interactive Fiction');
        const appNode = ifGetElementById('application-title');
        const storyNode = ifGetElementById('playing-story-title');
        if (appNode && appNode.textContent !== applicationTitle) {
            appNode.textContent = applicationTitle;
        }

        const player = (liveState && liveState.player_session) || {};
        // Frobozz is the Project/workspace shown in the application chrome.
        // CCA/Zork are Lead stories inside that Project and must not replace the
        // Project identity in the title bar.
        const storyTitle = ifplayerFrobozzMode()
            ? 'Frobozz'
            : String(player.story_title || runtimePresentation.story_title || this.fullStoryTitle(activeGameKey()) || 'Interactive Fiction');
        if (storyNode && storyNode.textContent !== storyTitle) {
            storyNode.textContent = storyTitle;
        }

        const browserTitle = `${storyTitle} \u2014 ${applicationTitle}`;
        if (document.title !== browserTitle) {
            document.title = browserTitle;
        }
    }

    static async loadPresentationConfiguration() {
        if (presentationConfigurationLoading)
            return presentationConfigurationLoading;
        presentationConfigurationLoading = (async () => {
            const offlineEditorShell = window.CINTERFORGE_IF_PLAYER_SHELL !== true
                && window.CINTERFORGE_IF_API_READY !== true
                && window.CINTERFORGE_IF_RESOURCE_ONLY !== true;
            if (!window.CINTERFORGE_IF_STANDALONE_GAME && !runtimeAssetBase())
                await reloadRuntimeBootstrap();
            let configOk = false, runtimeOk = false;
            try {
                const [cfgRes, runRes, dataRes] = await Promise.all([
                    fetch(`${runtimeAssetUrl('settings/ifplayer_settings.json')}?t=${Date.now()}`, { cache: 'no-store' }),
                    (window.CINTERFORGE_IF_RESOURCE_ONLY || offlineEditorShell)
                        ? Promise.resolve(new Response('{}', {status: 200, headers: {'Content-Type':'application/json'}}))
                        : fetch(`${runtimeAssetUrl('ifplayer_runtime.json')}?t=${Date.now()}`, { cache: 'no-store' }),
                    fetch(`${runtimeAssetUrl('data/viewer.json')}?t=${Date.now()}`, { cache: 'no-store' })
                ]);
                if (cfgRes.ok) {
                    ifplayerSettings = await cfgRes.json();
                    if(!ifplayerSettings?.input?.modes || typeof ifplayerSettings.input.modes!=='object')
                        throw new Error('IFPlayer settings input.modes is unavailable');
                    configOk = true;
                    if (window.CIFPlayerInput?.Initialize) {
                        window.CIFPlayerInput.Initialize();
                    }
                }
                if (runRes.ok) {
                    runtimePresentation = await runRes.json();
                    runtimeOk = true;
                }
                if (dataRes.ok) {
                    const viewerData = await dataRes.json();
                    IFPLAYER_ACTOR_GAMES = Object.freeze({ ...(viewerData.actor_games || {}) });
                    IFPLAYER_GAME_STORY_PREFIX = Object.freeze({ ...(viewerData.game_story_prefix || {}) });
                    const objectTypes = viewerData.object_types || {};
                    objectTypeLabels = { ...(objectTypes.labels || {}) };
                    objectTypeColors = { ...(objectTypes.colors || {}) };
                    objectTypeOrder = Array.isArray(objectTypes.order) ? [...objectTypes.order] : [];
                    mapStateLegend = Array.isArray(viewerData.map_state_legend) ? viewerData.map_state_legend.map(row => [...row]) : [];
                    mapSectionPalette = Array.isArray(viewerData.map_section_palette) ? [...viewerData.map_section_palette] : [];
                }
            }
            catch (_err) {
                /* file:// commonly wins the startup race against the traversal server.
                   Keep this retryable;
                    loadLiveState() retries as soon as heartbeat works. */
            }
            this.updateHeaderPresentation(lastLiveState || {});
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
                if (saveWorldButton) {
                    saveWorldButton.textContent = uiString('save_world_button','Save');
                }
                const quitButton = ifGetElementById('quit-ifplayer');
                if (quitButton) { quitButton.textContent = uiString('quit_button','Quit');
                    quitButton.title = uiString('quit_title','Shut down IFPlayer and close this window');
                    }
                activeMapCategory = String(ifplayerSettings.default_map_category || '3d');
                presentationConfigurationLoaded = true;
                if (window.CIFPlayerInput) {
                    CIFPlayerInput.load();
                    CIFPlayerInput.RefreshLabels();
                    CIFPlayerInput.Render();
                    CIFPlayerInput.SyncModeButtons();
                    // RPG may have activated while settings were still loading.
                    // Install the now-authoritative bindings immediately so
                    // T (chat), / (engine command), and I (IF interpreter) work
                    // on the first live frame after configuration arrives.
                    window.CIFPlayerRPG?.ApplyInputMode?.(CIFPlayerInput.rpgMode,{force:true});
                }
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

    static StartBackgroundLiveWorldPreparation() {
        // Project/Code/Graph/Assets are usable immediately.  The shared Map/Test
        // world is still a project resource, though, so construct it in the
        // background instead of waiting for the first Map/Test navigation.
        //
        // Do NOT show or move any startup shield here.  CIFMapRuntime owns the
        // existing viewport-local Map/Test barrier; if the user enters Map/Test
        // before this promise finishes, that workspace joins the same preparation
        // and its existing blocker remains responsible for that viewport only.
        if (this.backgroundLiveWorldPreparationPromise) {
            return this.backgroundLiveWorldPreparationPromise;
        }

        CIFCommands.SetBuildWorldReady(false);
        CIFProjectLoadingStatus.update('Preparing Map renderer…');
        console.info('[live-world] background project-open preparation scheduled');
        let preparationSucceeded = false;
        this.backgroundLiveWorldPreparationPromise = Promise.resolve().then(async () => {
            await CIFMapRuntime.ensureBabylon();
            CIFProjectLoadingStatus.update('Map renderer ready · preparing Test scene…');
            console.info('[live-world] authored Map preparation complete');

            // Project-open readiness means the complete resident Map/Test scene is
            // prepared, not merely the authored Map presentation.  Test is deliberately
            // disabled while this runs, so this background path must perform the same
            // shared-superset preparation that Test would otherwise trigger on entry.
            // This preserves lazy/background loading while ensuring Map, Test, Push,
            // Pull, and Build all open from one fully prepared scene.
            await CIFMapRuntime.EnsureLiveSupersetPrepared();
            preparationSucceeded = true;
            CIFProjectLoadingStatus.update('Map and Test ready', 'ready');
            console.info('[live-world] project-open Map/Test scene preparation complete');

            // World > Objects may already be visible while the user works in Code,
            // Graph, or Assets.  Refresh it now that every live placement exists so
            // rows such as Terrain can bind their transform controls without forcing
            // the user to visit Map first.
            if (activePanel === 'objects') {
                await CIFPanels.renderObjectBrowser();
            }
        }).catch(error => {
            // Background failure must never cover or disable the rest of the editor.
            // Map/Test will retry/join through their existing local loading barrier
            // when entered, while Project/Code/Graph/Assets remain available.
            CIFCommands.SetBuildWorldReady(false);
            CIFProjectLoadingStatus.update(`Map/Test preparation failed: ${error.message || error}`, 'error');
            console.error('[live-world] background project-open preparation failed', error);
            return null;
        }).finally(() => {
            // Clear the outer project-open promise BEFORE refreshing Build.  Build's
            // readiness contract deliberately includes this promise, so enabling the
            // button while the promise still exists leaves it disabled forever with
            // no later refresh.
            this.backgroundLiveWorldPreparationPromise = null;
            CIFCommands.SetBuildWorldReady(preparationSucceeded);
        });

        return this.backgroundLiveWorldPreparationPromise;
    }

    static async bootstrapViewer() {
        const playerShell = window.CINTERFORGE_IF_PLAYER_SHELL === true;
        const offlineEditorShell = !playerShell
            && window.CINTERFORGE_IF_HOST_API_READY !== true
            && window.CINTERFORGE_IF_API_READY !== true
            && window.CINTERFORGE_IF_RESOURCE_ONLY !== true;
        await loadPresentationConfiguration();
        refreshAgentThumbnailSources();
        if (!playerShell && !offlineEditorShell) {
            await refreshMajorSurfaces(pageMajorRevision, true);
            applyInlineSvgTheme(graphSvg, darkUi);
            CIFGraph.normalizeEmbeddedSvgPresentation(graphSvg, darkUi);
        }
        renderInventory({ character_inventories: [] });
        if (!offlineEditorShell) {
            loadPanelData(() => switchPanel(activePanel));
        }
        layoutFrames();
        if (playerShell) {
            if (window.CINTERFORGE_IF_STANDALONE_GAME === true) {
                // Initialize the real interpreter before declaring startup successful.
                await CIFRuntime.playerSession();
                this.setPlayerSplash('playing');
            }
            ifGetElementById('if_root')?.classList.add('if_player-shell');
            setGameMode(true);
            await setStageMode(this.preferredExecutionStage(), { persist: false });
        } else {
            // Authoring opens as a Project workspace. Publish the already-owned
            // IFPlayer theme before Code-OSS is first navigated so the workbench
            // cannot paint with its default light theme while waiting for the
            // theme bridge to initialize.
            applyUiTheme();
            // A file:// editor has no workspace until the user has selected both a
            // Project and its shared Assets root. Do NOT navigate Code-OSS here: an
            // early cinterforge:/ validation is cached by Explorer as NotFound and
            // leaves the tree empty even after the bridge is mounted. openLocalAssetFiles()
            // performs the first Code navigation once both roots are authoritative.
            if(!offlineEditorShell) {
                const selectedProjectDocument = new URLSearchParams(location.search).get('catalog') === 'skip';
                // Project is the editor's immediate landing workspace. Map and Test
                // own their own initialization barriers and may prepare when entered;
                // world/physics readiness must never sit on the Project critical path.
                await setStageMode('code', { persist: false });
            }
            setGameMode(true);
        }
        if (!offlineEditorShell) {
            await loadLiveState();
            await loadMovementEvents();
        } else {
            setLiveIndicator('No World loaded · File → Load Story…');
        }
        // A resource-only host has no Python gameplay authority and therefore no
        // /changes stream. Session/Play publish their live state in the browser.
        // Legacy/full authoring hosts may still expose the event stream while its
        // remaining consumers are migrated.
        if (!offlineEditorShell && !window.CINTERFORGE_IF_RESOURCE_ONLY) {
            watchRuntimeChanges();
        }
    }

    // CodeOSS and Kevin's retro Session profiles are two presentations of the
    // same loaded project/runtime. Never open another interpreter or reset state
    // just because the display profile changed.
    static async selectCodeSessionView(value) {
        if (value === 'code') {
            await setStageMode('code', { persist: false });
            return;
        }
        if (!Object.prototype.hasOwnProperty.call(SESSION_DISPLAY_PROFILES, value)) {
            throw new Error(`Unknown terminal Session view: ${value}`);
        }
        this.applySessionDisplayProfile(value);
        await setStageMode('session', { persist: false });
    }

    static syncCodeSessionView() {
        const picker = ifGetElementById('code-session-view');
        if (!picker) return;
        if (stageMode === 'code') {
            picker.value = 'code';
        } else if (stageMode === 'session') {
            const profile = ifGetElementById('session-display-profile');
            picker.value = profile?.value || SESSION_DISPLAY_PROFILE_DEFAULT;
        }
    }

    static applySessionDisplayProfile(profileId, { persist = true } = {}) {
        const profile = SESSION_DISPLAY_PROFILES[profileId] || SESSION_DISPLAY_PROFILES[SESSION_DISPLAY_PROFILE_DEFAULT];
        const consoleNode = ifGetElementById('session-console');
        const rootNode = ifGetElementById('if_root');
        const picker = ifGetElementById('session-display-profile');
        if (!consoleNode) {
            return;
        }
        consoleNode.setAttribute('data-display-profile', profile.id);
        if (rootNode) {
            rootNode.setAttribute('data-session-display-profile', profile.id);
        }
        const columns = Number(profile.columns) || 80;
        const scale = Math.max(.85, Math.min(1.8, 80 / columns));
        const foreground = profile.foreground || 'var(--ink)';
        const background = profile.background || 'var(--surface)';
        const accent = profile.accent || profile.foreground || 'var(--blue)';
        consoleNode.style.setProperty('--if-retro-fg', foreground);
        consoleNode.style.setProperty('--if-retro-bg', background);
        consoleNode.style.setProperty('--if-retro-accent', accent);
        consoleNode.style.setProperty('--if-retro-font-scale', String(scale));
        /* The root receives the same palette so No UI can make the selected
           Session look own the entire IFPlayer surface.  Editor mode does not
           consume these variables, so its normal panel chrome is unchanged. */
        if (rootNode) {
            rootNode.style.setProperty('--if-retro-fg', foreground);
            rootNode.style.setProperty('--if-retro-bg', background);
            rootNode.style.setProperty('--if-retro-accent', accent);
            rootNode.style.setProperty('--if-retro-font-scale', String(scale));
        }
        if (picker && picker.value !== profile.id) {
            picker.value = profile.id;
        }
        this.syncCodeSessionView();
        if (persist) {
            try { localStorage.setItem(SESSION_DISPLAY_PROFILE_STORAGE_KEY, profile.id);
             } catch (_) {
             }
        }
        /* A display-profile change can alter line wrapping and font metrics after
           the current frame.  Keep the normal Session transcript anchored to its
           newest entry across those relayouts instead of leaving the scrollbar at
           the old pixel offset. */
        this.scrollSessionHistoryToEndAfterProfileChange();
    }

    static scrollSessionHistoryToEndAfterProfileChange() {
        const history = ifGetElementById('session-history');
        if (!history) {
            return;
        }
        const scrollToEnd = () => { history.scrollTop = history.scrollHeight;
         };
        scrollToEnd();
        requestAnimationFrame(() => {
            scrollToEnd();
            requestAnimationFrame(scrollToEnd);
        });
        /* Browser font/layout settling may occur after animation frames,
           particularly in the embedded WebView. */
        setTimeout(scrollToEnd, 120);
        if (document.fonts && document.fonts.ready) {
            document.fonts.ready.then(scrollToEnd).catch(() => {});
        }
    }

    static initializeSessionDisplayProfiles() {
        const picker = ifGetElementById('session-display-profile');
        const label = ifGetElementById('session-display-profile-label');
        if (!picker) {
            return;
        }
        if (label) {
            label.textContent = uiString('session_display_profile_label', 'Look');
        }
        picker.innerHTML = Object.values(SESSION_DISPLAY_PROFILES).map(profile =>
            `<option value="${profile.id}">${uiString(profile.stringKey, profile.id)}</option>`).join('');
        let profileId = SESSION_DISPLAY_PROFILE_DEFAULT;
        try { profileId = localStorage.getItem(SESSION_DISPLAY_PROFILE_STORAGE_KEY) || profileId;
         } catch (_) {
         }
        this.applySessionDisplayProfile(profileId, { persist: false });
        picker.addEventListener('change', () => this.applySessionDisplayProfile(picker.value));
        const viewPicker = ifGetElementById('code-session-view');
        if (viewPicker) {
            viewPicker.innerHTML = '<option value="code">VS Code + Terminals</option>' +
                Object.values(SESSION_DISPLAY_PROFILES).map(profile =>
                    `<option value="${profile.id}">${uiString(profile.stringKey, profile.id)}</option>`).join('');
            viewPicker.addEventListener('change', () => {
                void this.selectCodeSessionView(viewPicker.value).catch(error => {
                    console.error('[ifplayer] terminal session view failed', error);
                });
            });
            this.syncCodeSessionView();
        }
    }

    static sessionOverlayVisible() {
        return ifGetElementById('if_root')?.classList.contains('if_session-overlay') === true;
    }

    static setSessionOverlayVisible(visible) {
        const root=ifGetElementById('if_root');
        if (!root) {
            return;
        }
        root.classList.toggle('if_session-overlay', !!visible);
        if(visible){
            // Z is only another view of the existing live session.  Hydrate the
            // overlay from the same browser Z-machine state and save registry
            // used by the compact I interpreter before rendering it.  Do not
            // create/restart a session and do not involve traversal ownership.
            void (async () => {
                try {
                    await loadHumanSession();
                    if (activeSessionAgent === 'Player') {
                        await loadPlayerSaves();
                    }
                    renderSession();
                } catch (error) {
                    console.error('[ifplayer session] failed to hydrate live Session overlay', error);
                } finally {
                    requestAnimationFrame(()=>{ try { sessionInput?.focus({preventScroll:true}); } catch (_) {} });
                }
            })();
        } else {
            const focusTarget = stageMode === 'rpg'
                ? (window.CIFMapRuntime?.GetLiveBabylonWorld?.()?.canvas || ifGetElementById('map-canvas') || ifGetElementById('ifplayer-rpg-canvas'))
                : mapCanvas;
            try { focusTarget?.focus({preventScroll:true});
             } catch (_) {
             }
        }
    }

    static toggleSessionOverlay() { this.setSessionOverlayVisible(!this.sessionOverlayVisible());
     }


    static executionViewStorageKey() {
        return window.CINTERFORGE_IF_PLAYER_SHELL === true ? 'cinterforge.if.playerExecutionView' : 'cinterforge.if.editorTestView';
    }

    static preferredExecutionStage() {
        // Editor Test is always the live Babylon/game presentation. Session is a
        // view layered over that presentation, never an alternative execution
        // stage.  Do not let an old remembered Session preference make F5 boot the
        // interpreter first and defer Test creation until the overlay is hidden.
        if (window.CINTERFORGE_IF_PLAYER_SHELL !== true) {
            return 'rpg';
        }
        try { return localStorage.getItem(this.executionViewStorageKey()) === 'rpg' ? 'rpg' : 'session';
            } catch (_) { return 'session';
            }
    }

    static rememberExecutionStage(mode) {
        if (!['session','rpg'].includes(mode)) {
            return;
        }
        try { localStorage.setItem(this.executionViewStorageKey(), mode);
         } catch (_) {
         }
    }

    static async enterExecutionView(requestedStage = null) {
        const stage = ['session', 'rpg'].includes(requestedStage)
            ? requestedStage
            : this.preferredExecutionStage();
        await setStageMode(stage, {persist:false});
    }

    static inputOverlayVisible() { return !!ifGetElementById('if_root')?.classList.contains('if_input-overlay');
     }
    static setInputOverlayVisible(visible) {
        const root=ifGetElementById('if_root');
         if (!root) {
             return;
         }
        root.classList.toggle('if_input-overlay', !!visible);
        if(visible){
            window.CIFPlayerInput?.Render?.();
            const browser=ifGetElementById('input-browser');
             browser?.focus?.({preventScroll:true});
        } else if(stageMode==='rpg') {
            try { (window.CIFMapRuntime?.GetLiveBabylonWorld?.()?.canvas || ifGetElementById('map-canvas') || ifGetElementById('ifplayer-rpg-canvas'))?.focus?.({preventScroll:true});
             } catch (_) {
             }
        } else if(stageMode==='session') {
            try { sessionInput?.focus?.({preventScroll:true});
             } catch (_) {
             }
        }
    }

    static toggleInputOverlay() { this.setInputOverlayVisible(!this.inputOverlayVisible());
     }

    static async loadProjectCatalog() {
        if(location.protocol!=='file:'){
            const mode=window.CINTERFORGE_IF_PLAYER_SHELL===true?'player':'editor';
            try{
                const r=await fetch(`/host/projects?mode=${mode}`,{cache:'no-store'});
                if (!r.ok) {
                    throw new Error(`Project catalog HTTP ${r.status}`);
                }
                const catalog=await r.json();
                if (!catalog||!Array.isArray(catalog.projects)) {
                    throw new Error('Project catalog payload is invalid');
                }
                return catalog;
            }catch(error){
                console.error('[IFPlayer Catalog] live catalog unavailable; refusing stale embedded catalog',error);
                return null;
            }
        }
        const catalog=window.CINTERFORGE_IF_PROJECTS||null;
        if (!catalog||!Array.isArray(catalog.projects)) {
            return null;
        }
        return catalog;
    }

    static catalogLocalProjectBase(storyId) {
        const path=decodeURIComponent(location.pathname||'').replace(/\\/g,'/');
        return /\/Story\/STORY-[^/]+\/Game\//.test(path) ? `../../${storyId}/` : `Story/${storyId}/`;
    }

    static async localProjectFiles(row) {
        const files=[];
         const base=this.catalogLocalProjectBase(row.id);
        for(const rel of (row.files||[])){
            const url=new URL(base+rel,document.baseURI).href;
            const bytes=await new Promise((resolve,reject)=>{const x=new XMLHttpRequest();
                x.open('GET',url,true);
                x.responseType='arraybuffer';
                x.onload=()=>((x.status===0||x.status===200)&&x.response)?resolve(x.response):reject(new Error(`Cannot read ${rel}`));
                x.onerror=()=>reject(new Error(`Cannot read ${rel}`));
                x.send();
                });
            const file=new File([bytes],rel.split('/').pop()||'file',{lastModified:Date.now()});
                Object.defineProperty(file,'webkitRelativePath',{value:`${row.id}/${rel}`});
                files.push(file);
        }
        return files;
    }

    static async localGameFiles(row) {
        const files=[];
         const base=this.catalogLocalProjectBase(row.id)+'Game/';
        for(const rel of (row.game_files||[])){
            const url=new URL(base+rel,document.baseURI).href;
            const bytes=await new Promise((resolve,reject)=>{const x=new XMLHttpRequest();
                x.open('GET',url,true);
                x.responseType='arraybuffer';
                x.onload=()=>((x.status===0||x.status===200)&&x.response)?resolve(x.response):reject(new Error(`Cannot read Game/${rel}`));
                x.onerror=()=>reject(new Error(`Cannot read Game/${rel}`));
                x.send();
                });
            const file=new File([bytes],rel.split('/').pop()||'file',{lastModified:Date.now()});
                Object.defineProperty(file,'webkitRelativePath',{value:`${row.id}/Game/${rel}`});
                files.push(file);
        }
        return files;
    }

    static async selectCatalogProject(row, mode) {
        if (!row||window.CINTERFORGE_IF_PROJECT_SWITCH_PENDING===true) {
            return;
        }
        const status=ifGetElementById(mode==='player'?'player-startup-status':'editor-startup-status');
        const list=ifGetElementById(mode==='player'?'player-project-catalog':'editor-startup-pack-list');
        const cards=list?[...list.querySelectorAll('.if-project-card')]:[];
        const beginSwitch=()=>{
            window.CINTERFORGE_IF_PROJECT_SWITCH_PENDING=true;
            cards.forEach(card=>card.disabled=true);
            if (list) {
                list.hidden=true;
            }
            if(status)status.textContent=`Loading ${row.title}…`;
        };
        const restoreSwitch=error=>{
            window.CINTERFORGE_IF_PROJECT_SWITCH_PENDING=false;
            cards.forEach(card=>card.disabled=false);
            if (list) {
                list.hidden=false;
            }
            if(status)status.textContent=`Load failed: ${error?.message||error}`;
        };
        beginSwitch();
        if(mode==='player'&&!row.has_game){if(status)status.textContent='Build Not Available';
        return;
        }
        if(location.protocol==='file:'){
            if(mode==='player'){
                try{
                    const files=await this.localGameFiles(row);
                    if (!files.length) {
                        throw new Error('Game snapshot is empty');
                    }
                    window.CINTERFORGE_IF_CATALOG_ACTIVE=false;
                    await this.openLocalWorldFiles(files,{preserveAssets:false});
                    window.CINTERFORGE_IF_AUTO_PLAY=true;
                    this.setPlayerSplash('playing');
                    await this.enterExecutionView();
                }catch(error){if(status)status.textContent=`Game load failed: ${error.message||error}`;
                }
                return;
            }
            try{const files=await this.localProjectFiles(row);
                window.CINTERFORGE_IF_CATALOG_ACTIVE=false;
                await this.openLocalWorldFiles(files,{preserveAssets:false});
                }
            catch(error){if(status)status.textContent=`Project load failed: ${error.message||error}`;
            }
            return;
        }
        try{
            const response=await fetch('/host/select-project',{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify({story:row.id,mode})});
            const payload=await response.json();
                if (!response.ok||!payload.ok) {
                    throw new Error(payload.error||`HTTP ${response.status}`);
                }
            const target=new URL(location.href);
                target.searchParams.set('catalog','skip');
                if (mode==='player') {
                    target.searchParams.set('autoplay','1');
                }
            if(payload.reload){
                if(status)status.textContent=`Switching server to ${row.title}…`;
                // The active story owns the fixed legacy standalone server.  Switching stories
                // deliberately restarts that server, so never navigate on a guessed
                // timeout: Safari can otherwise land on its "can't connect" page.
                // Keep this already-loaded catalog alive and wait until the replacement
                // server explicitly reports the requested alias.
                const wanted=String(payload.alias||'').toLowerCase();
                const deadline=Date.now()+PROJECT_SWITCH_READY_TIMEOUT_MS;
                let ready=false;
                while(Date.now()<deadline){
                    try{
                        const probe=await fetch('/host/story-list',{cache:'no-store'});
                        if(probe.ok){
                            const state=await probe.json();
                            if(String(state.current||'').toLowerCase()===wanted){ready=true;
                            break;
                            }
                        }
                    } catch (_) {
                    }
                    await new Promise(resolve=>setTimeout(resolve,150));
                }
                if (!ready) {
                    throw new Error(`Timed out waiting for ${row.title} server`);
                }
                // The catalog can be opened while the current document already has
                // catalog=skip.  Navigating to that identical URL is not a reliable
                // reload in Safari.  Make the post-switch document URL unique so the
                // browser must fetch the newly rebound legacy standalone publication.
                target.searchParams.set('project_switch',`${wanted}-${Date.now()}`);
                location.replace(target.href);
            }else{
                // The requested Project is already the fixed-host publication, but
                // the current document is the catalog document. Force the exact same
                // replacement-document transition as a real backend switch. Safari
                // must never require a second Load click merely to leave the catalog.
                const wanted=String(payload.alias||row.id||'project').toLowerCase();
                target.searchParams.set('project_switch',`${wanted}-${Date.now()}`);
                location.replace(target.href);
            }
        }catch(error){restoreSwitch(error);
        }
    }

    static async showProjectCatalog() {
        const mode=window.CINTERFORGE_IF_PLAYER_SHELL===true?'player':'editor';
        const list=ifGetElementById(mode==='player'?'player-project-catalog':'editor-startup-pack-list');
            if (!list) {
                return false;
            }
        const catalog=await this.loadProjectCatalog();
        if (!catalog) {
            return false;
        }
        window.CINTERFORGE_IF_CATALOG_ACTIVE=true;
        list.hidden=false;
        list.replaceChildren();
        const preferred=[
            'STORY-Dracula',
            'STORY-Colossal-Cave-Adventure',
            'STORY-Zork-I-The-Great-Underground-Empire',
            'STORY-Zork-II-The-Wizard-of-Frobozz',
            'STORY-Zork-III-The-Dungeon-Master',
            'STORY-Frobozz'
        ];
        const priority=new Map(preferred.map((id,index)=>[id,index]));
        const rows=[...catalog.projects].sort((a,b)=>{
            const ai=priority.has(a.id)?priority.get(a.id):preferred.length;
            const bi=priority.has(b.id)?priority.get(b.id):preferred.length;
            return ai!==bi?ai-bi:String(a.title).localeCompare(String(b.title));
        });
        if(mode==='editor')rows.push({id:'__new_story__',title:'New Story',new_story:true,thumbnail:'',has_game:false,has_project:false});
        let selected=0;
        const choose=index=>{selected=Math.max(0,Math.min(rows.length-1,index));
            [...list.children].forEach((el,i)=>el.setAttribute('aria-selected',i===selected?'true':'false'));
            list.children[selected]?.focus({preventScroll:true});
            };
        rows.forEach((row,index)=>{
            const card=document.createElement('button');
                card.type='button';
                card.className='if-project-card';
                card.setAttribute('role','option');
                card.setAttribute('aria-selected',index===selected?'true':'false');
                card.title=row.new_story?'Create a new story':row.title;
            if(row.new_story){const create=document.createElement('div');
                create.className='if-project-new';
                create.textContent='+';
                card.append(create);
                }
            else if(row.thumbnail){const img=document.createElement('img');
                img.className='if-project-thumb';
                img.alt='';
                img.src=location.protocol==='file:'?(this.catalogLocalProjectBase(row.id)+String(row.thumbnail).split('/').pop()):('/Projects/'+String(row.thumbnail).replace(/^\/+/,''));
                img.onerror=()=>{img.remove();
                const m=document.createElement('div');
                m.className='if-project-missing';
                m.textContent='Thumbnail unavailable';
                card.prepend(m);
                };
                card.append(img);
                }
            else{const missing=document.createElement('div');
                missing.className='if-project-missing';
                missing.textContent='Thumbnail unavailable';
                card.append(missing);
                }
            const name=document.createElement('span');
                name.className='if-project-name';
                name.textContent=row.new_story?'New Story':String(row.id||'').replace(/^STORY-/,'').replaceAll('-',' ');
                card.append(name);
            card.addEventListener('mouseenter',()=>choose(index));
                card.addEventListener('focus',()=>choose(index));
                card.addEventListener('click',()=>row.new_story?CIFCommands.Dispatch('new-story'):this.selectCatalogProject(row,mode));
                list.append(card);
        });
        choose(selected);
        if(!list.dataset.keys){list.dataset.keys='1';
            list.addEventListener('keydown',event=>{let next=selected;
            if (event.key==='ArrowRight') {
                next++;
            }
            else if(event.key==='ArrowLeft')next--;
            else if(event.key==='ArrowDown')next+=6;
            else if(event.key==='ArrowUp')next-=6;
            else if(event.key==='Enter'||event.key===' '){event.preventDefault();
            void this.selectCatalogProject(rows[selected],mode);
            return;
            }else return;
            event.preventDefault();
            choose(next);
            });
            }
        const status=ifGetElementById(mode==='player'?'player-startup-status':'editor-startup-status');
            if(status)status.textContent=`${rows.length} ${mode==='player'?'games':'projects'} available`;
        const picker=ifGetElementById(mode==='player'?'player-assets-picker':'editor-assets-picker'),button=ifGetElementById(mode==='player'?'player-choose-assets':'editor-choose-assets');
        const assetsPanel=button?.closest?.('.if-catalog-assets');
        if(assetsPanel)assetsPanel.hidden=true; // Normal assets are Cloudflare-only; no local Assets picker.
        document.querySelectorAll('[data-catalog-quit]').forEach(quit=>{if(!quit.dataset.bound){quit.dataset.bound='1';
            quit.addEventListener('click',()=>CIFCommands.ShutdownApplication());
            }});
        return true;
    }

    static setPlayerSplash(state, message='') {
        if (window.CINTERFORGE_IF_PLAYER_SHELL !== true) {
            return;
        }
        const root=ifGetElementById('if_root'), splash=ifGetElementById('player-startup'), start=ifGetElementById('player-start-button'), status=ifGetElementById('player-startup-status');
        if (!root||!splash||!start) {
            return;
        }
        const ready=state==='ready', playing=state==='playing', failed=state==='failed';
        root.classList.toggle('if_player-starting', !playing);
        root.classList.toggle('if_player-playing', playing);
        splash.hidden=playing;
        start.disabled=!ready;
        start.textContent='Play';
        start.title=failed ? 'Player initialization failed' : (ready ? 'Play' : 'Initializing Player');
        if (status) {
            status.textContent=message || (failed ? 'Player initialization failed.' : ready ? 'Ready' : 'Initializing…');
        }
        const quit=ifGetElementById('quit-ifplayer');
            if(quit){ quit.textContent='Quit';
            quit.title='Return to Player startup';
            quit.disabled=false;
            }
    }

    static async startPlayer() {
        if (window.CINTERFORGE_IF_PLAYER_SHELL !== true) {
            return;
        }
        if(window.CINTERFORGE_IF_PLAYER_NEEDS_PACK===true){ ifGetElementById('open-world-picker')?.click();
         return;
         }
        // Readiness has already completed before Play is enabled. Remove the
        // splash synchronously from the trusted click so a slow execution-view
        // activation cannot leave an enabled Play button apparently inert.
        this.setInputOverlayVisible(false);
        this.setPlayerSplash('playing');
        await this.enterExecutionView();
    }

    static stopPlayer() {
        if (window.CINTERFORGE_IF_PLAYER_SHELL !== true) {
            return false;
        }
        this.setInputOverlayVisible(false);
        window.CIFPlayerInput?.RemoveRPGController?.();
        this.setPlayerSplash('ready','Ready');
        return true;
    }

    static BindEvents()
    {
        const openWorldPicker=ifGetElementById('open-world-picker');
        if(openWorldPicker&&!openWorldPicker.dataset.bound){
            openWorldPicker.dataset.bound='1';
            openWorldPicker.addEventListener('change',async()=>{
                try{await CIFLobby.openLocalWorldFiles(openWorldPicker.files);
                }
                catch(err){console.error('[ifplayer] Load Story failed',err);
                    setLiveIndicator(`Load Story failed: ${err.message||err}`);
                    }
                finally{openWorldPicker.value='';
                }
            });
        }
        // Legacy extension messages enter the same repo-owned Load Story screen.
        // Code-OSS never owns the project picker or its behavior.
        if(openWorldPicker&&typeof BroadcastChannel==='function'&&!window.CINTERFORGE_IF_LOAD_STORY_CHANNEL){
            const channel=new BroadcastChannel('cinterforge-ifplayer-code-ui');
            channel.addEventListener('message',event=>{
                if (event?.data?.type==='open-local-world') {
                    CIFLobby.showProjectLoadScreen();
                }
            });
            window.CINTERFORGE_IF_LOAD_STORY_CHANNEL=channel;
        }
        const offlineFileButton=ifGetElementById('code-offline-file');
        const offlineMenu=ifGetElementById('code-offline-menu');
        const offlineLoadStory=ifGetElementById('code-offline-load-story');
        if(offlineFileButton&&offlineMenu&&!offlineFileButton.dataset.bound){
            offlineFileButton.dataset.bound='1';
            offlineFileButton.addEventListener('click',()=>{ offlineMenu.hidden=!offlineMenu.hidden; });
            document.addEventListener('pointerdown',event=>{
                if (!offlineMenu.hidden&&!offlineMenu.contains(event.target)&&event.target!==offlineFileButton) {
                    offlineMenu.hidden=true;
                }
            });
        }
        if(offlineLoadStory&&openWorldPicker&&!offlineLoadStory.dataset.bound){
            offlineLoadStory.dataset.bound='1';
            offlineLoadStory.addEventListener('click',()=>{ offlineMenu.hidden=true; openWorldPicker.click(); });
        }
        this.initializeSessionDisplayProfiles();
        if (playerNewGame) {
            playerNewGame.textContent = uiString('player_new_game', 'New Game');
        }
        ifQuerySelectorAll('#properties-tabs .property-tab').forEach(button => button.addEventListener('click', () => switchPanel(button.dataset.panel)));
        ifQuerySelectorAll('#inventory-tabs .inventory-tab').forEach(button => button.addEventListener('click', async () => { await selectViewedActor(String(button.dataset.inventoryCharacter || 'Player'));
            }));
        traversalPauseButton && traversalPauseButton.addEventListener('click', toggleTraversalPause);
        graphTab.addEventListener('click', () => setStageMode('graph'));
        mapTab.addEventListener('click', () => setStageMode('map'));
        codeTab && codeTab.addEventListener('click', () => setStageMode('code'));
        sessionTab && sessionTab.addEventListener('click', () => {
            if (stageMode === 'rpg') {
                CIFLobby.toggleSessionOverlay();
                return;
            }
            setStageMode('session');
        });
        objaverseTab && objaverseTab.addEventListener('click', () => setStageMode('objaverse'));
        const rpgTab=ifGetElementById('rpg-tab');
            rpgTab && rpgTab.addEventListener('click', () => CIFLobby.enterExecutionView());
        mapConnectionsButton && mapConnectionsButton.addEventListener('click', () => { if (stageMode === 'map') toggleMapConnections();
            });
        mapRoomLabelsButton && mapRoomLabelsButton.addEventListener('click', () => { if (stageMode === 'map') toggleMapRoomLabels();
            });
        mapCharacterLabelsButton && mapCharacterLabelsButton.addEventListener('click', () => { if (stageMode === 'map') toggleMapCharacterLabels();
            });
        mapAgentFloorButton && mapAgentFloorButton.addEventListener('click', () => { if (stageMode === 'map') toggleMapAgentSolidFloor();
            });
        mapCheckerboardsButton && mapCheckerboardsButton.addEventListener('click', () => { if (stageMode === 'map') toggleMapCheckerboards();
            });
        mapModeChessButton && mapModeChessButton.addEventListener('click', () => { if (stageMode === 'map') setMapViewMode('chess');
            });
        mapModeDiagramButton && mapModeDiagramButton.addEventListener('click', () => { if (stageMode === 'map') setMapViewMode('diagram');
            });
        mapModePlayerButton && mapModePlayerButton.addEventListener('click', async () => { if (stageMode !== 'map') return;
            if (ifplayerFrobozzMode()) {
                await switchUnifiedGame(cinterGameKey());
            }
            setMapViewMode('Player');
            });
        mapModeAgathaButton && mapModeAgathaButton.addEventListener('click', async () => { if (stageMode !== 'map') return;
            if (ifplayerFrobozzMode()) { const game=CIFRuntime.gameForPrimaryAgent('Agatha');
            if (game) {
                await switchUnifiedGame(game);
            }
            } setMapViewMode('Agatha');
            });
        mapModePerotButton && mapModePerotButton.addEventListener('click', async () => { if (stageMode !== 'map') return;
            if (ifplayerFrobozzMode()) { const game=CIFRuntime.gameForPrimaryAgent('Perot');
            if (game) {
                await switchUnifiedGame(game);
            }
            } setMapViewMode('Perot');
            });
        mapModeHolmesButton && mapModeHolmesButton.addEventListener('click', async () => { if (stageMode !== 'map') return;
            if (ifplayerFrobozzMode()) { const game=CIFRuntime.gameForPrimaryAgent('Holmes');
            if (game) {
                await switchUnifiedGame(game);
            }
            } setMapViewMode('Holmes');
            });
        mapModeWatsonButton && mapModeWatsonButton.addEventListener('click', async () => { if (stageMode !== 'map') return;
            if (ifplayerFrobozzMode()) { const game=CIFRuntime.gameForPrimaryAgent('Watson');
            if (game) {
                await switchUnifiedGame(game);
            }
            } setMapViewMode('Watson');
            });
        mapFloorSpacingSlider && mapFloorSpacingSlider.addEventListener('input', () => {
            if (stageMode !== 'map') {
                return;
            }
            /* The slider is the live global Y transform.  Previewing checkerboards
               separately created a second transient coordinate system: rooms looked
               correct during drag, then jumped when mouse-up committed the real
               transform.  Apply the SAME complete frame continuously instead. */
            setMapFloorSpacingSetting(mapFloorSpacingSlider.value, { animate: false });
        });
        mapFloorSpacingSlider && mapFloorSpacingSlider.addEventListener('change', () => {
            if (stageMode !== 'map') {
                return;
            }
            /* input already applied the final geometry. change is only the commit
               boundary;
                this call is idempotent and must not run another animation. */
            setMapFloorSpacingSetting(mapFloorSpacingSlider.value, { animate: false });
        });
        mapFloorSelector && mapFloorSelector.addEventListener('change',()=>{if(stageMode!=='map')return;
            const layer=Number(mapFloorSelector.value),ordinal=mapLayerLevels.indexOf(layer)+1;
            if (ordinal>0) {
                isolateMapLayerOrdinal(ordinal);
            }
            });
        mapFloorNameInput && mapFloorNameInput.addEventListener('change',()=>{if(stageMode==='map')CIFMapRuntime.setSelectedFloorName(mapFloorNameInput.value);
            });
        mapFloorNameInput && mapFloorNameInput.addEventListener('keydown',event=>{if(event.key==='Enter'&&stageMode==='map'){event.preventDefault();
            CIFMapRuntime.setSelectedFloorName(mapFloorNameInput.value);
            mapFloorNameInput.blur();
            }});
        mapFloorAddButton && mapFloorAddButton.addEventListener('click',()=>{if(stageMode==='map')CIFMapRuntime.addFloorAboveSelected();
            });
        mapFloorRemoveButton && mapFloorRemoveButton.addEventListener('click',()=>{if(stageMode==='map')CIFMapRuntime.removeSelectedFloor();
            });
        mapFloorOffsetSlider && mapFloorOffsetSlider.addEventListener('input', () => { if (stageMode === 'map') setSelectedFloorOffset(mapFloorOffsetSlider.value);
            });
        mapFloorOffsetInput && mapFloorOffsetInput.addEventListener('change', () => { if (stageMode === 'map') setSelectedFloorOffset(mapFloorOffsetInput.value);
            });
        mapFloorScaleXInput && mapFloorScaleXInput.addEventListener('change', () => { if (stageMode === 'map') CIFMapRuntime.setSelectedFloorXZScale('x', mapFloorScaleXInput.value);
            });
        mapFloorScaleZInput && mapFloorScaleZInput.addEventListener('change', () => { if (stageMode === 'map') CIFMapRuntime.setSelectedFloorXZScale('z', mapFloorScaleZInput.value);
            });
        mapFloorSpacingInput && mapFloorSpacingInput.addEventListener('change', () => { if (stageMode === 'map') setMapFloorSpacingSetting(mapFloorSpacingInput.value, { animate: false });
            });
        mapFloorSpacingInput && mapFloorSpacingInput.addEventListener('keydown', event => { if (event.key !== 'Enter' || stageMode !== 'map') return;
            event.preventDefault();
            setMapFloorSpacingSetting(mapFloorSpacingInput.value, { animate: false });
            mapFloorSpacingInput.blur();
            });

        sessionAgentTabs.forEach(btn => btn.addEventListener('click', () => selectSessionAgent(String(btn.dataset.sessionAgent || 'Player'))));
        specialistSessionToggles.forEach(btn => btn.addEventListener('click', () => selectSessionAgent(String(btn.dataset.sessionAgent || 'Player'))));
        playerNewGame && playerNewGame.addEventListener('click', () => playerSaveAction('new'));
        playerSaveCreate && playerSaveCreate.addEventListener('click', () => playerSaveAction('save'));
        playerSaveRestore && playerSaveRestore.addEventListener('click', () => playerSaveAction('restore'));
        playerSaveDelete && playerSaveDelete.addEventListener('click', () => playerSaveAction('delete'));
        sessionForm && sessionForm.addEventListener('submit', async event => {
            event.preventDefault();
            const command = String(sessionInput?.value || '').trim();
            if (!command) {
                return;
            }

            // The Session overlay and the in-game I command both terminate at
            // CIFRuntime.playerCommand(), the single live Z-machine command
            // authority.  Submit through this presentation's sendHumanMessage()
            // wrapper so its own lastLiveState is updated from the returned
            // player_session before the Session transcript is rendered.  Calling
            // CIFPanels here executes the command but updates CIFPanels' private
            // presentation state, leaving this overlay visually stale.
            await sendHumanMessage(command);
        });
        sessionInput && sessionInput.addEventListener('keydown', event => {
            if (event.key !== 'Enter' || event.isComposing) {
                return;
            }
            event.preventDefault();
            event.stopPropagation();
            if (sessionForm && typeof sessionForm.requestSubmit === 'function') {
                sessionForm.requestSubmit();
            }
            else sendHumanMessage(sessionInput.value);
        });

        viewport.addEventListener('wheel', event => { if (stageMode !== 'graph') return;
            event.preventDefault();
            const rect = viewport.getBoundingClientRect(), px = (event.clientX - rect.left) / rect.width, py = (event.clientY - rect.top) / rect.height, factor = Math.exp(event.deltaY * .0015), nw = Math.min(base.w * 5, Math.max(base.w / 200, view.w * factor)), nh = nw * (view.h / view.w), wx = view.x + px * view.w, wy = view.y + py * view.h;
            setView({ x: wx - px * nw, y: wy - py * nh, w: nw, h: nh });
            }, { passive: false });
        viewport.addEventListener('mousedown', event => { if (stageMode !== 'graph' || event.button !== 0) return;
            drag = true;
            lx = event.clientX;
            ly = event.clientY;
            viewport.classList.add('dragging');
            });
        window.addEventListener('mousemove', event => { if (stageMode !== 'graph' || !drag) return;
            const rect = viewport.getBoundingClientRect(), dx = (event.clientX - lx) * view.w / rect.width, dy = (event.clientY - ly) * view.h / rect.height;
            lx = event.clientX;
            ly = event.clientY;
            setView({ x: view.x - dx, y: view.y - dy, w: view.w, h: view.h });
            });
        window.addEventListener('mouseup', () => { drag = false; viewport.classList.remove('dragging'); });
        viewport.addEventListener('dblclick', event => { if (stageMode !== 'graph') return;
            event.preventDefault();
            reset();
            });

        const concreteUndoSpatial=ifGetElementById('undo-spatial');
        if(concreteUndoSpatial&&!concreteUndoSpatial.dataset.undoBound){concreteUndoSpatial.dataset.undoBound='1';
            concreteUndoSpatial.addEventListener('click',()=>{if(typeof CIFWorldStore!=='undefined')CIFWorldStore.undoSpatialEdit().catch(err=>{console.error(err);
            setLiveIndicator(`Undo failed: ${err.message||err}`);
            });
            });
            if (typeof CIFWorldStore!=='undefined') {
                CIFWorldStore.refreshSpatialUndoButton();
            }
            }

        // Project command surfaces are deliberately thin. The top toolbar and
        // Project File menu both dispatch through CIFCommands so there is
        // exactly one implementation of each command.
        const commandButtons={
            'save-world':'save',
            'asset-push-button':'push-assets',
            'asset-pull-button':'pull-assets',
            'build-story':'build-story',
            'play-built-player':'play',
            'quit-ifplayer':'quit'
        };
        for(const [id,command] of Object.entries(commandButtons)){
            const button=ifGetElementById(id);
            if (!button||button.dataset.commandBound==='1') {
                continue;
            }
            button.dataset.commandBound='1';
            button.addEventListener('click',event=>{
                event.preventDefault();
                void CIFCommands.Dispatch(command);
            });
        }
        document.querySelectorAll('[data-cinterforge-command]').forEach(button=>{
            if (button.dataset.commandBound==='1') {
                return;
            }
            button.dataset.commandBound='1';
            button.addEventListener('click',event=>{
                event.preventDefault();
                void CIFCommands.Dispatch(String(button.dataset.cinterforgeCommand||''));
            });
        });
        worldOwnerTabs.forEach(button => button.addEventListener('click', async () => { await selectViewedActor(String(button.dataset.worldOwner || 'Player'));
            }));

        window.addEventListener('keydown', event => {
            const target = event.target, tag = String(target && target.tagName || '').toLowerCase(), editing = !!(target && (target.isContentEditable || tag === 'input' || tag === 'textarea' || tag === 'select'));
            const key = String(event.key || '').toLowerCase();
            // Text-entry surfaces own every keystroke while focused.  Global IFPlayer
            // shortcuts (Tab/Z/O/F-keys/etc.) must never steal characters or change
            // presentation while the user is typing a Session command or another
            // editable field.  The field's own handlers (for example Enter/submit)
            // run before this window-level handler.
            if (editing) {
                return;
            }
            if (key === 'tab' && !event.ctrlKey && !event.metaKey && !event.altKey) { event.preventDefault();
                toggleGameMode();
                return;
                }
            if (key === 'l' && !event.ctrlKey && !event.metaKey && !event.altKey && !['session','input','code'].includes(stageMode)) { event.preventDefault();
                toggleUiTheme();
                return;
                }
            if (key === 'escape' && CIFLobby.sessionOverlayVisible()) { event.preventDefault();
                CIFLobby.setSessionOverlayVisible(false);
                return;
                }
            if (!event.ctrlKey && !event.metaKey && !event.altKey && ['session','rpg'].includes(stageMode)) {
                if (key === 'z') {
                    event.preventDefault();
                    CIFLobby.setInputOverlayVisible(false);
                    // The interpreter is a view of the live Test session, not a
                    // different game/runtime stage.  While Test is active, Z only
                    // shows/hides the Session overlay so Babylon, player services,
                    // physics, inventory and CIGameState stay attached.
                    if (stageMode === 'rpg') {
                        CIFLobby.toggleSessionOverlay();
                    } else {
                        setStageMode('rpg', {persist:false});
                    }
                    return;
                }
                if (key === 'o') { event.preventDefault();
                 CIFLobby.toggleInputOverlay();
                 return;
                 }
            }
            if (editing) {
                return;
            }
            // While RPG is active, gameplay keys belong exclusively to
            // CIFPlayerInput. The Lobby keeps only explicit host-stage keys.
            if (stageMode === 'rpg') {
                if (key === 'f1') { event.preventDefault();
                 setStageMode('code');
                 return;
                 }
                if (key === 'f4') { event.preventDefault();
                 setStageMode('map');
                 return;
                 }
                if (key === 'f5') { event.preventDefault();
                 CIFLobby.enterExecutionView();
                 return;
                 }
                return;
            }
            if (key === 'l' && !event.ctrlKey && !event.metaKey && !event.altKey) { event.preventDefault();
                toggleUiTheme();
                return;
                }
            if (key === 'f1') { event.preventDefault();
             setStageMode('code');
             return;
             }
            if (key === 'f2') { event.preventDefault();
             setStageMode('graph');
             return;
             }
            if (key === 'f3') { event.preventDefault();
             setStageMode('objaverse');
             return;
             }
            if (key === 'f4') { event.preventDefault();
             setStageMode('map');
             return;
             }
            if (key === 'f5') { event.preventDefault();
             CIFLobby.enterExecutionView();
             return;
             }
            // RPG is a nested interactive application.  Once F5 is active,
            // IFPlayer must not reinterpret gameplay keys as graph navigation
            // if focus momentarily lands on this parent document.
            if (stageMode === 'rpg' || stageMode === 'input') {
                return;
            }
            const digitMatch = /^Digit([0-9])$/.exec(String(event.code || ''));
            if (stageMode === 'map') { if(event.code==='ShiftLeft'){event.preventDefault();
                window.CIFMapTerrain?.EditAtHover?.(true,window.CIPlayerInventory?.SelectedBuildItem?.());
                return;
                } if(event.code==='ShiftRight'){event.preventDefault();
                window.CIFMapTerrain?.EditAtHover?.(false,null);
                return;
                } if(key==='i'&&!event.ctrlKey&&!event.metaKey&&!event.altKey){event.preventDefault();
                window.CIPlayerInventory?.ToggleBuildInventory?.();
                return;
                } if(key==='b'&&!event.ctrlKey&&!event.metaKey&&!event.altKey){event.preventDefault();
                window.CIPlayerInventory?.ToggleBlockPicker?.();
                return;
                } if(!event.ctrlKey&&digitMatch&&Number(digitMatch[1])>=1&&Number(digitMatch[1])<=9){event.preventDefault();
                window.CIPlayerInventory?.SelectBuild?.(Number(digitMatch[1])-1);
                return;
                } if (key === 't' && !event.ctrlKey && !event.metaKey && !event.altKey) { event.preventDefault();
                if (window.CIFMapTerrain) {
                    CIFMapTerrain.ToggleTransformCage();
                }
                return;
                } if (event.ctrlKey && digitMatch && Number(digitMatch[1]) <= 9) { event.preventDefault();
                isolateMapLayerOrdinal(Number(digitMatch[1]));
                return;
                } if (key === 'c' && !event.ctrlKey && !event.metaKey && !event.altKey) { event.preventDefault();
                toggleMapConnections();
                return;
                } if (key === 'g' && !event.ctrlKey && !event.metaKey && !event.altKey) { event.preventDefault();
                toggleMapCheckerboards();
                return;
                } if (key === 'escape') {
                // Escape is never a Map camera command. In Fly the browser uses it
                // to release pointer lock; in Orbit it must likewise leave the
                // authored view untouched. R is the explicit Fly reset command.
                return;
                } return;
                }
            if (key === 'escape') { event.preventDefault();
             reset();
             return;
             }
            if (event.ctrlKey || event.metaKey || event.altKey) {
                return;
            }
            if (event.shiftKey && digitMatch) { const idx = Number(digitMatch[1]);
                const subs = panelData[activePanel] || [];
                if (idx < subs.length) { event.preventDefault();
                switchSubtype(idx);
                return;
                } }
            if (!event.shiftKey && /^[0-7]$/.test(key)) { event.preventDefault();
                switchPanel(panelKeys[Number(key)]);
                return;
                }
            const sx = view.w * .08, sy = view.h * .08;
             let dx = 0, dy = 0;
            if (key === 'a' || key === 'arrowleft') {
                dx = -sx;
            }
                else if (key === 'd' || key === 'arrowright') dx = sx;
                else if (key === 'w' || key === 'arrowup') dy = -sy;
                else if (key === 's' || key === 'arrowdown') dy = sy;
                else if (key === '+' || key === '=') { const factor = .8, cx = view.x + view.w / 2, cy = view.y + view.h / 2, nw = view.w * factor, nh = view.h * factor;
                setView({ x: cx - nw / 2, y: cy - nh / 2, w: nw, h: nh });
                event.preventDefault();
                return;
                } else if (key === '-' || key === '_') { const factor = 1.25, cx = view.x + view.w / 2, cy = view.y + view.h / 2, nw = view.w * factor, nh = view.h * factor;
                setView({ x: cx - nw / 2, y: cy - nh / 2, w: nw, h: nh });
                event.preventDefault();
                return;
                } else return;
            event.preventDefault();
             setView({ x: view.x + dx, y: view.y + dy, w: view.w, h: view.h });
        });
        window.addEventListener('pointermove', event=>{if(stageMode!=='map'||!mapCanvas)return;
            const r=mapCanvas.getBoundingClientRect();
            const pointerLocked=document.pointerLockElement===mapCanvas;
            /* In Fly, pointer-lock mouse events do not represent the aiming point: the
               camera crosshair is always the center of the render canvas.  Feeding the
               locked event's stale clientX/clientY into Terrain picking made floor/checker
               targeting appear alive while voxel hover never followed the crosshair. */
            const pointerX=pointerLocked?r.left+r.width*.5:event.clientX;
            const pointerY=pointerLocked?r.top+r.height*.5:event.clientY;
            if (pointerX<r.left||pointerX>r.right||pointerY<r.top||pointerY>r.bottom) {
                return;
            }
            window.CIFPLAYER_LAST_MAP_POINTER_X=pointerX;
            window.CIFPLAYER_LAST_MAP_POINTER_Y=pointerY;
            window.CIFMapTerrain?.UpdateHover?.(pointerX,pointerY);
            });
        window.addEventListener('resize', () => { fitMapControlsSingleRow();
            layoutFrames();
            if (lastLiveState) {
                updatePlayer(lastLiveState);
            }
            });
    }

    static async Initialize()
    {
        const standaloneGame = window.CINTERFORGE_IF_STANDALONE_GAME === true;
        const skipCatalog = standaloneGame || new URLSearchParams(location.search).get('catalog') === 'skip';

        // The launch catalog is deliberately a lightweight page.  It needs only
        // /host/projects plus static thumbnail files; it must not wait for or
        // initialize Project/runtime APIs, physics, Assets, Code, or Babylon.
        // Project selection replaces this document with ?catalog=skip, and that
        // selected-Project document performs the full initialization below.
        this.bindEditorStartupFallback();
        this.BindEvents();
        if (!skipCatalog) {
            const shown = await this.showProjectCatalog();
            if (shown) {
                return;
            }
            const mode = window.CINTERFORGE_IF_PLAYER_SHELL === true ? 'player' : 'editor';
            if (mode === 'player') {
                this.setPlayerSplash('failed', 'Project catalog unavailable');
            } else {
                this.setEditorStartup('offline', 'Project catalog unavailable');
            }
            return;
        }

        // A selected Project owns the full host/runtime initialization.
        CIFProjectLoadingStatus.state = 'loading';
        CIFProjectLoadingStatus.update('Connecting to project host…');
        const runtimeApiInit = CIFRuntime.InitializeAPI();
        if (window.CINTERFORGE_IF_HOST_API_INIT) {
            await window.CINTERFORGE_IF_HOST_API_INIT;
        }
        if (window.CINTERFORGE_IF_HOST_API_READY !== true) {
            await runtimeApiInit;
        }
        this.setAuthoringServerAvailability(window.CINTERFORGE_IF_HOST_API_READY === true);
        if (saveWorldButton) {
            saveWorldButton.style.display = '';
        }
        window.CINTERFORGE_IF_SET_CINTER_GAME = setCinterWorld;

        if (!standaloneGame && window.CINTERFORGE_IF_HOST_API_READY === true && window.CINTERFORGE_IF_PLAYER_SHELL !== true) {
            // A selected Project must not expose any editor UI until its persistent
            // live world is completely constructed.  The catalog document has
            // already been replaced at this point, so cover the replacement page
            // immediately and keep it covered through Babylon/CIFWorld/Terrain/
            // Rooms/shared-physics/RPG-component preparation.  The regression
            // Testing Grounds remain Test-only and are intentionally NOT part of
            // this Project-open bootstrap.
            // Project, Graph, Assets, and the title bar must remain usable while
            // the shared Map/Test world prepares. Map/Test own their loading barrier
            // when the user actually enters those workspaces.
            CIFProjectLoadingStatus.update('Project host ready · loading Code workspace…');
            console.info('[ifplayer] Project host ready; preparing authored Map world without blocking editor UI');
        }

        // A direct file:// document is already the published standalone Player.
        // There is no host/environment capability to discover before offering Play:
        // enable the trusted user gesture immediately while the remaining local
        // presentation/assets initialization continues in the background.
        if (window.CINTERFORGE_IF_PLAYER_SHELL === true && window.CINTERFORGE_IF_AUTO_PLAY === true) {
            this.setPlayerSplash('loading', 'Starting story…');
            if (!standaloneGame) this.setPlayerSplash('playing');
        }
        else if (window.CINTERFORGE_IF_PLAYER_SHELL === true && location.protocol === 'file:') {
            let packagedWorld=false;
            try { const response=await fetch('./Story/dungeon_map.json',{cache:'no-store'});
                packagedWorld=response.ok;
                } catch (_) {
                }
            if(!packagedWorld){
                window.CINTERFORGE_IF_PLAYER_NEEDS_PACK=true;
                this.setPlayerSplash('ready','Load Pack');
                const start=ifGetElementById('player-start-button');
                    if(start){start.textContent='Load Pack';
                    start.title='Choose a CinterForge Pack';
                    }
                return;
            }
            // A built standalone Game already has its packaged Story payload.
            // There is no visible Play control in this shell, so reaching Ready must
            // transition directly into execution instead of leaving the startup
            // catalog covering the initialized game forever.
            // Carry the successful built-game execution state through the rest of
            // Initialize().  The common Player finalizer below uses AUTO_PLAY to
            // decide whether to expose Ready or keep execution visible; without
            // this latch it immediately reopened the startup splash after the
            // built game had already entered execution.
            window.CINTERFORGE_IF_AUTO_PLAY=true;
            this.setPlayerSplash('playing');
            await this.enterExecutionView();
        }

        // Capability negotiation must begin at IFPlayer launch, independently of
        // Assets initialization.  The only probe is the real sync-start command:
        // Session/Play remain available until that command is acknowledged, at
        // which point the authoring tabs can be enabled immediately.
        const offlineEditorShell = window.CINTERFORGE_IF_PLAYER_SHELL !== true
            && window.CINTERFORGE_IF_HOST_API_READY !== true
            && window.CINTERFORGE_IF_API_READY !== true
            && window.CINTERFORGE_IF_RESOURCE_ONLY !== true;
        let launchSync=null;
        let launchSyncPromise=null;
        const fixedAuthoringHostReady = window.CINTERFORGE_IF_HOST_API_READY === true;
        // A catalog=skip document is the replacement Project document. Once its
        // fixed authoring host has identified successfully, the Project chooser is
        // finished. Do not reopen that same startup/catalog DOM merely to report
        // background Assets synchronization; Assets/Build have their own gates.
        const replacementProjectReady = skipCatalog
            && fixedAuthoringHostReady
            && window.CINTERFORGE_IF_PLAYER_SHELL !== true;
        if (window.CINTERFORGE_IF_PLAYER_SHELL !== true && !replacementProjectReady)
            this.setEditorStartup('looking','Looking for server…');
        if (!offlineEditorShell) {
            if (window.CINTERFORGE_IF_PLAYER_SHELL !== true && !replacementProjectReady)
                this.setEditorStartup('looking','Synchronizing world data…');
            launchSyncPromise=CIFAssetBrowser.StartAutomaticSync();
            // The fixed legacy standalone host already proves that the selected Project is live.
            // Its launch R2 reconciliation gates Assets/Build only; it must not keep
            // the Project catalog covering Code/World/Session while synchronization
            // continues in the background.  Standalone/legacy paths retain their
            // existing synchronous readiness check below.
            if (!fixedAuthoringHostReady) {
                launchSync=await launchSyncPromise;
            }
        }

        if (window.CINTERFORGE_IF_PLAYER_SHELL !== true && (offlineEditorShell || (!fixedAuthoringHostReady && launchSync?.state!=='complete'))) {
            this.setEditorStartup('offline','Authoring server unavailable · choose the Packs folder');
            await this.restoreCachedEditorPackFiles();
            return;
        }

        // The fixed authoring host is enough to enter Project. Do this before any
        // viewer/world bootstrap so Map/Test asset or physics work can never delay
        // the editor's primary recovery/authoring surface.
        if (replacementProjectReady) {
            this.setEditorStartup('ready');
            await setStageMode('code', { persist: false });
            CIFProjectLoadingStatus.update('Code ready · loading project world…');
            console.info('[ifplayer] Project workspace revealed before Map/Test initialization');
        }

        // A missing local asset must not trap a selected Project behind the startup
        // shield. The fixed authoring host is already authoritative at this point,
        // and Assets is the recovery surface: the user must be able to reach Pull
        // Assets even when viewer bootstrap cannot load a referenced GLTF yet.
        const sourceRepairOnly = window.CINTERFORGE_IF_SOURCE_REPAIR_ONLY === true;
        let projectBootstrapError = null;
        if (sourceRepairOnly) {
            // Source compilation failed before a playable Story closure existed.
            // Keep the Project open for Code/Assets/Build, but do not start any
            // gameplay, Graph, Map, Test, authoring-world, or live-change runtime
            // that would require generated Story artifacts which do not exist yet.
            CIFCommands.SetBuildWorldReady(false);
            console.info('[ifplayer] source-repair Project ready; playable world initialization deferred until successful Build');
        }
        else try {
            CIFProjectLoadingStatus.update('Loading project data and editor panels…');
            await this.bootstrapViewer();

            // A Player document launched with autoplay=1 is already the user's
            // explicit Play action. HTTP Play must enter the execution surface
            // after the selected story has finished bootstrapping, just like the
            // packaged file:// Player does. Merely hiding the startup catalog is
            // not execution and left the freshly loaded story parked in Session.
            if (!standaloneGame && window.CINTERFORGE_IF_PLAYER_SHELL === true
                && window.CINTERFORGE_IF_AUTO_PLAY === true
                && location.protocol !== 'file:') {
                await this.enterExecutionView();
            }
        } catch (error) {
            if (!replacementProjectReady) {
                throw error;
            }
            projectBootstrapError = error;
            CIFProjectLoadingStatus.update(`World loading failed: ${error.message || error}`, 'error');
            console.error('[ifplayer] selected Project world bootstrap incomplete; revealing Project so Assets can recover missing content', error);
        }
        if (replacementProjectReady && !projectBootstrapError && !sourceRepairOnly) {
            // Restore project-open live-world preload without restoring the old
            // full-window blackout.  This is intentionally fire-and-forget: Code,
            // Graph, Assets, the title bar, and World panels remain interactive while
            // Map/Test build in the background.  Their existing viewport-local shield
            // is unchanged and is used only if one of those workspaces is opened
            // before preparation completes.
            this.StartBackgroundLiveWorldPreparation();
        }

        if (!offlineEditorShell && !standaloneGame) {
            if (replacementProjectReady && !projectBootstrapError) {
                CIFProjectLoadingStatus.update('Loading saved assets…');
            }
            await CIFAssetBrowser.Initialize();
        }

        if (replacementProjectReady && !projectBootstrapError && !sourceRepairOnly) {
            CIFProjectLoadingStatus.update('Code ready · preparing Map and Test in background…');
            console.info('[ifplayer] selected Project ready; Map/Test world preparing in background');
        }

        if (window.CINTERFORGE_IF_PLAYER_SHELL !== true) {
            this.setEditorStartup('ready');
            if (projectBootstrapError) {
                setLiveIndicator('Project world incomplete · use Assets > Pull to restore missing content');
            }
        }

        // Initialize() continues after the initial Session focus request, and the
        // embedded Lobby mount can still be finishing its own layout at that time.
        // Reassert Player command focus only after every IFPlayer subsystem has
        // initialized so users can type immediately on entry in Safari and the app.
        if (stageMode === 'session' && gameMode && sessionInput) {
            const focusPlayerCommand = () => {
                try { window.focus();
                 } catch (_) {
                 }
                try { sessionInput.focus({preventScroll:true});
                    } catch (_) { try { sessionInput.focus();
                    } catch (_) {
                        }
                    }
            };
            focusPlayerCommand();
            requestAnimationFrame(() => requestAnimationFrame(focusPlayerCommand));
            setTimeout(focusPlayerCommand, 120);
        }
        if (window.CINTERFORGE_IF_PLAYER_SHELL === true) {
            const splashStory=ifGetElementById('player-startup-story'), liveStory=ifGetElementById('playing-story-title');
            if (splashStory&&liveStory) {
                splashStory.textContent=liveStory.textContent||'Interactive Fiction';
            }
            if (window.CINTERFORGE_IF_AUTO_PLAY === true) {
                this.setPlayerSplash('playing');
            }
            else this.setPlayerSplash('ready','Ready');
        }
    }

}

const loadPresentationConfiguration = CIFLobby.loadPresentationConfiguration.bind(CIFLobby);
const bootstrapViewer = CIFLobby.bootstrapViewer.bind(CIFLobby);
CIFLobby.Initialize().catch(error=>{ console.error('[ifplayer] initialization failed',error);
    CIFProjectLoadingStatus.update(`Project initialization failed: ${error?.message || error}`, 'error');
    CIFLobby.setPlayerSplash('failed',`Initialization failed: ${error?.message||error}`);
    });
