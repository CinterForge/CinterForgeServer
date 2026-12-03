/* CinterForge browser-native Z-machine host. */
import { CIFBrowserHost } from '../Play/CIFBrowserHost.js';
import { CinterIFSession } from './CinterIFSession.js';

function readU32BE(bytes, offset) {
    if (offset < 0 || offset + 4 > bytes.length) throw new Error(`truncated Blorb integer at offset ${offset}`);
    return new DataView(bytes.buffer, bytes.byteOffset + offset, 4).getUint32(0, false);
}
function ascii(bytes, start, end) { return String.fromCharCode(...bytes.subarray(start, end)); }
function extractZCode(input, sourceName='story') {
    const bytes=input instanceof Uint8Array ? input : new Uint8Array(input || 0);
    if (bytes.length < 12 || ascii(bytes,0,4) !== 'FORM') return bytes;
    if (ascii(bytes,8,12) !== 'IFRS') throw new Error(`unsupported IFF FORM (expected IFRS Blorb): ${sourceName}`);
    const formEnd=8+readU32BE(bytes,4); if(formEnd>bytes.length) throw new Error(`truncated Blorb FORM: ${sourceName}`);
    let ridx=null; const chunks=new Map();
    for(let offset=12; offset+8<=formEnd;) {
        const id=ascii(bytes,offset,offset+4), size=readU32BE(bytes,offset+4), dataStart=offset+8, dataEnd=dataStart+size;
        if(dataEnd>formEnd) throw new Error(`truncated Blorb chunk ${id}: ${sourceName}`);
        chunks.set(offset,{id,dataStart,dataEnd}); if(id==='RIdx') ridx=bytes.subarray(dataStart,dataEnd); offset=dataEnd+(size&1);
    }
    if(!ridx||ridx.length<4) throw new Error(`Blorb has no valid RIdx: ${sourceName}`);
    const count=readU32BE(ridx,0);
    for(let i=0;i<count;i++) { const e=4+i*12; if(e+12>ridx.length) break; const usage=ascii(ridx,e,e+4), number=readU32BE(ridx,e+4), off=readU32BE(ridx,e+8); if(usage!=='Exec'||number!==0) continue; const c=chunks.get(off); if(!c||c.id!=='ZCOD') throw new Error(`Blorb Exec/0 is not ZCOD: ${sourceName}`); return bytes.subarray(c.dataStart,c.dataEnd); }
    throw new Error(`Blorb contains no Exec/0 ZCOD resource: ${sourceName}`);
}

class CinterBrowserZMachineIO {
    constructor(runtime) { this.runtime=runtime; this.pending=null; this.output=[]; this.tail=''; this.reachedLine=false; this.saved=null; this.currentWindow=0; }
    initialize(version){ this.version=version; }
    print(text){ const v=String(text); this.tail=(this.tail+v).slice(-4000); if(this.currentWindow===0) this.output.push(v); }
    printLine(text){ this.print(String(text)+'\n'); } newLine(){ this.print('\n'); }
    flush(){ const text=this.output.join('').trim(); this.output.length=0; return text; }
    readLine(maxLength,_timeout=0){ this.reachedLine=true; return this._wait('line',maxLength); }
    readChar(_timeout=0){ if(!this.reachedLine) return Promise.resolve(32); return this._wait('char',1); }
    _wait(kind,maxLength){ if(this.pending) return Promise.reject(new Error('concurrent Z-machine input request')); return new Promise(resolve=>{ this.pending={kind,maxLength,resolve}; this.runtime._inputReady(); }); }
    submit(value){ const p=this.pending; if(!p) throw new Error('Z-machine did not request input'); this.pending=null; if(p.kind==='char'){ const c=String(value||' ').charAt(0)||' '; p.resolve(c==='\n'?13:c.charCodeAt(0)); } else p.resolve({text:String(value||'').slice(0,p.maxLength),terminator:13}); }
    quit(){ this.runtime.ended=true; this.runtime._inputReady(); } restart(){ this.runtime.restarted=true; }
    setWindow(v){this.currentWindow=v;} splitWindow(){} eraseWindow(){} eraseLine(){} setCursor(){} getCursor(){return {line:1,column:1};} setTextStyle(){} setBufferMode(){} setForegroundColor(){} setBackgroundColor(){} setColor(){} soundEffect(){} setOutputStream(){} setInputStream(){} setFont(){return 0;}
    showStatusLine(location,score,turns,isTime){ this.runtime.status={location,score,turns,isTime}; }
    async save(data){ this.saved=new Uint8Array(data); return true; } async restore(){ return this.saved?new Uint8Array(this.saved):null; }
}

// A CONV card owns these bytes, not a global IFPlayer save key. The Z-machine
// produces a portable Quetzal snapshot at the next input boundary.
function cinterBytesToBase64(bytes) {
    let result='';
    for (let i=0; i<bytes.length; i+=8192)
        result += String.fromCharCode(...bytes.subarray(i, i+8192));
    return btoa(result);
}
function cinterBase64ToBytes(value) {
    if (typeof value !== 'string' || !/^[A-Za-z0-9+/]*={0,2}$/.test(value) || value.length > 12*1024*1024)
        throw new Error('Invalid serialized Z-machine state');
    const binary=atob(value);
    return Uint8Array.from(binary, char=>char.charCodeAt(0));
}

class CinterZMachineRuntime {
    constructor(binary, options={}) {
        this.binary=binary instanceof Uint8Array?binary:new Uint8Array(binary||0);
        this.storyFileName=String(options.storyFileName||`story.z${this.binary[0]||8}`);
        this.host=options.host instanceof CIFBrowserHost?options.host:new CIFBrowserHost(options.host||{});
        this.randomSeed=Math.max(1,Number(options.randomSeed||1)|0); this.machine=null; this.io=null; this.runTask=null; this.waiters=[]; this.ended=false; this.restarted=false; this.startupOutput='';
    }
    static async fromCurrentStory(options={}) {
        const host=options.host instanceof CIFBrowserHost?options.host:new CIFBrowserHost(options.host||{});
        const [story,programData]=await Promise.all([host.loadStory(),host.loadProgramData().catch(()=>({}))]);
        const runtime=new CinterZMachineRuntime(story.bytes,{storyFileName:story.fileName,host,randomSeed:programData.random_seed||1});
        await runtime.start(options.vmState || null);
        return runtime;
    }
    async snapshot() {
        if (!this.io || !this.io.pending || this.ended)
            throw new Error('Cannot save Z-machine state outside a live input boundary');
        const {createQuetzalSave}=await (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(this.host.resolveZMachineAsset('core/state/Quetzal.js'));
        const data=createQuetzalSave(this.machine.memory, this.machine.stack.snapshot(), this.machine.pc);
        const random=this.machine.executor;
        return {
            schema:'cinterforge.if.quetzal.v1',
            data_base64:cinterBytesToBase64(data),
            random_mode:String(random.randomMode || 'random'),
            random_configured_seed:random.randomConfiguredSeed,
            random_xorshift_state:random.randomXorshiftState >>> 0,
            native_save_base64:this.io.saved ? cinterBytesToBase64(this.io.saved) : null
        };
    }
    async restoreSnapshot(snapshot) {
        if (!snapshot || snapshot.schema !== 'cinterforge.if.quetzal.v1')
            throw new Error('Unsupported Z-machine save-state schema');
        const {parseQuetzalSave,verifySaveCompatibility}=await (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(
            this.host.resolveZMachineAsset('core/state/Quetzal.js'));
        const state=parseQuetzalSave(cinterBase64ToBytes(snapshot.data_base64));
        if (!verifySaveCompatibility(state, this.machine.memory))
            throw new Error('CONV save-state does not match this Z-machine story');
        const dynamicSize=Math.min(state.dynamicMemory.length, this.machine.memory.staticBase);
        for(let i=0;i<dynamicSize;i++) this.machine.memory.writeByte(i,state.dynamicMemory[i]);
        this.machine.stack.restore(state.callStack);
        this.machine._pc=state.gameId.pc;
        const random=this.machine.executor;
        random.randomMode=String(snapshot.random_mode || 'random');
        random.randomConfiguredSeed=snapshot.random_configured_seed === null ? null :
            Number(snapshot.random_configured_seed);
        random.randomXorshiftState=Number(snapshot.random_xorshift_state || 1) >>> 0;
        this.io.saved=snapshot.native_save_base64 ? cinterBase64ToBytes(snapshot.native_save_base64) : null;
    }
    _inputReady(){ const rows=this.waiters.splice(0); for(const row of rows) row(); }
    async _waitForInput(timeoutMs=5000){ if((this.io&&this.io.pending)||this.ended) return; await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(new Error('JavaScript Z-machine did not request input')),timeoutMs); this.waiters.push(()=>{clearTimeout(timer);resolve();});}); }
    async start(vmState=null){
        const zcode=extractZCode(this.binary,this.storyFileName);
        const story=zcode.buffer.slice(zcode.byteOffset,zcode.byteOffset+zcode.byteLength);
        this.io=new CinterBrowserZMachineIO(this);
        const {ZMachine}=await (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(this.host.resolveZMachineAsset('index.js'));
        this.machine=ZMachine.load(story,this.io);
        this.machine.executor.setRandomSeed(this.randomSeed);
        // Restore before run() so the first instruction executes at the saved
        // program counter. Do not replay a transcript to reconstruct game state.
        if(vmState) await this.restoreSnapshot(vmState);
        this.runTask=this.machine.run().catch(error=>{this.runError=error;this._inputReady();throw error;});
        await this._waitForInput();
        if(this.runError) throw this.runError;
        this.startupOutput=this.io.flush();
        return this.startupOutput;
    }
    async command(command,timeoutMs=5000){ await this._waitForInput(timeoutMs); if(this.runError) throw this.runError; if(this.ended) throw new Error('Z-machine program has ended'); this.io.output.length=0; this.io.submit(String(command||'').trim()); await this._waitForInput(timeoutMs); if(this.runError) throw this.runError; return this.io.flush(); }
}

window.CinterZMachineRuntime = CinterZMachineRuntime;
window.CinterZMachineRuntime = CinterZMachineRuntime;
const cinterZMachineWorlds = new Map();
const cinterZMachinePendingRestores = new Map();
function cinterZMachineGame() { return String(window.CINTERFORGE_IF_CINTER_GAME || window.CINTERFORGE_IF_SELECTED_STORY || window.CINTERFORGE_IF_ACTIVE_GAME || ''); }
function cinterZMachineWorld(game=cinterZMachineGame()) {
    const key=String(game||'');
    if(!cinterZMachineWorlds.has(key)) cinterZMachineWorlds.set(key,{runtime:null,session:null,host:null,initializing:null});
    return cinterZMachineWorlds.get(key);
}
// These aliases remain only for older presentation helpers. They are never used
// as ownership/storage for a world: Frobozz can inspect several worlds while an
// interpreter await is in flight.
let cinterZMachinePlayerRuntime = null;
let cinterZMachinePlayerSessionState = null;
let cinterZMachinePlayerHost = null;
function cinterZMachineBindWorld(game=cinterZMachineGame()) {
    const world=cinterZMachineWorld(game);
    cinterZMachinePlayerRuntime=world.runtime; cinterZMachinePlayerSessionState=world.session; cinterZMachinePlayerHost=world.host;
    return world;
}

function currentStoryTitle(game=cinterZMachineGame()) {
    return String((window.CINTERFORGE_IF_STORIES || {})[String(game || '')]?.title || game || 'Interactive Fiction');
}

async function cinterZMachinePlayer(game=cinterZMachineGame()) {
    game=String(game || cinterZMachineGame());
    const world=cinterZMachineWorld(game);
    if (!world.runtime) {
        if (!world.initializing) {
            world.initializing=(async()=>{
                const host=new CIFBrowserHost({game});
                console.info('[if-world-init]', {game, phase:'start'});
                try {
                    const restore=cinterZMachinePendingRestores.get(game) || null;
                    const runtime=await CinterZMachineRuntime.fromCurrentStory({host, vmState:restore && restore.vm_state});
                    const session=new CinterIFSession({storyTitle:currentStoryTitle(game), startup:runtime.startupOutput});
                    if (restore && restore.session_state) {
                        const prior=restore.session_state;
                        if (!Array.isArray(prior.events)) throw new Error('Invalid CONV interpreter transcript state');
                        session.state={...session.state,...prior};
                        session._uniqueCommands=new Set(prior.events.filter(row=>row && row.kind === 'command')
                            .map(row=>String(row.command||'').toLocaleLowerCase()));
                    }
                    // Commit only to the world that requested this initialization.
                    // Never route these objects through mutable global aliases.
                    world.host=host; world.runtime=runtime; world.session=session;
                    window.CINTERFORGE_IF_BROWSER_SESSION_ACTIVE = true;
                    // Initialization itself creates authoritative Session state. Publish that
                    // initial snapshot immediately; otherwise the presentation can finish
                    // loading its static graph while Rooms/Score/Current Location remain at
                    // their empty defaults until the first command or an explicit Session
                    // refresh happens to emit state. This event is the same shared authority
                    // path used after every interpreter turn, so standalone and embedded
                    // IFPlayer initialize identically.
                    const player_session=session.snapshot();
                    window.dispatchEvent(new CustomEvent('cinterforge-zmachine-session-state', {
                        detail:{player_session, agent:'Player', speaker:'Player', game}
                    }));
                    console.info('[if-world-init]', {game, phase:'ready', hostGame:String(host.game || '')});
                    return runtime;
                } catch(error) {
                    console.error('[if-world-init-failed]', {game, error});
                    throw error;
                } finally {
                    cinterZMachinePendingRestores.delete(game);
                    world.initializing=null;
                }
            })();
        }
        await world.initializing;
    }
    cinterZMachineBindWorld(game); // compatibility projection only, after ownership is stable
    return world.runtime;
}

async function cinterZMachineSessionCommand(command, {agent='Player', speaker=agent, observation={}, game=cinterZMachineGame(), commandIndex=null, commandTotal=null} = {}) {
    const value = String(command || '').trim();
    if (!value) throw new Error('Player command is empty');
    game=String(game || cinterZMachineGame());
    const runtime = await cinterZMachinePlayer(game);
    // cinterZMachinePlayer() also supports UI inspection of other Frobozz worlds.
    // Those asynchronous reads may rebind the legacy globals while this WASM
    // command is in flight. Capture the requested world's durable objects and
    // never use the mutable global binding after an await.
    const world = cinterZMachineWorld(game);
    const session = world.session;
    if (!runtime || !session) throw new Error(`Browser world ${game} is not initialized`);
    const turnLabel = commandIndex === null ? '' : ` ${commandIndex}/${commandTotal ?? '?'}`;
    const trace = {game, agent, index:commandIndex, total:commandTotal, command:value};
    let output;
    try {
        output = await runtime.command(value);
    } catch (error) {
        console.error(`[if-interpreter-error]${turnLabel} ${game} ${agent} > ${value}`, error);
        throw error;
    }
    const responseText=String(output || '');
    const responseSummary=responseText.replace(/\s+/g, ' ').trim();
    console.debug(`[if-interpreter] ${commandIndex ?? '-'}${commandTotal == null ? '' : `/${commandTotal}`} ${game} ${agent} > ${value} < ${responseSummary}`);
    const player_session = session.recordTurn(value, output, {agent, speaker, observation});
    world.runtime = runtime;
    world.session = session;
    window.dispatchEvent(new CustomEvent('cinterforge-zmachine-session-state', {detail:{player_session, agent, speaker, game}}));
    return {ok:true, player_session};
}
window.cinterZMachinePlayerCommand = command => cinterZMachineSessionCommand(command, {agent:'Player', speaker:'Player'});

window.cinterZMachinePlayerSession = async function(game=cinterZMachineGame()) {
    await cinterZMachinePlayer(game);
    const world=cinterZMachineWorld(game);
    return {ok:true, player_session:world.session ? world.session.snapshot() : null};
};

window.cinterZMachineResetWorld = function(game=cinterZMachineGame()) {
    const key=String(game||'');
    cinterZMachineWorlds.delete(key);
    // Compatibility projections are valid only for the world they actually
    // reference. Clearing a dormant world must not tear down the active VM.
    if (String((cinterZMachinePlayerHost && cinterZMachinePlayerHost.game) || '') === key) {
        cinterZMachinePlayerRuntime = null; cinterZMachinePlayerSessionState = null; cinterZMachinePlayerHost = null;
    }
    console.debug('[if-world-reset]', {game:key, initialized:false});
    return {ok:true, game:key, initialized:false};
};
window.cinterZMachinePlayerNew = async function(game=cinterZMachineGame()) {
    const key=String(game||'');
    window.cinterZMachineResetWorld(key);
    cinterGameState().New(key);
    return window.cinterZMachinePlayerSession(key);
};
// Cinter's CONV card is the only browser save authority. No standalone
// localStorage save slots or command-replay fallback for Cinter conversations.
window.cinterZMachinePlayerSnapshot = async function(game=cinterZMachineGame()) {
    const key=String(game||'');
    await cinterZMachinePlayer(key);
    const world=cinterZMachineWorld(key);
    return {
        vm_state:await world.runtime.snapshot(),
        session_state:world.session.snapshot()
    };
};
window.cinterZMachinePlayerResume = async function(game, saved) {
    const key=String(game||'');
    if (!saved || !saved.vm_state || !saved.session_state)
        throw new Error('CONV card has no restorable Z-machine state');
    window.cinterZMachineResetWorld(key);
    cinterZMachinePendingRestores.set(key,saved);
    return window.cinterZMachinePlayerSession(key);
};

window.cinterZMachineWorldSession = async function(game) { return window.cinterZMachinePlayerSession(String(game||'')); };
window.cinterZMachineWorldSessions = function() {
    const out={}; for(const [game,world] of cinterZMachineWorlds.entries()) if(world.session) out[game]={ok:true,player_session:world.session.snapshot()}; return out;
};

// Build reload requests are polled by CIFRuntime, which is loaded by the
// editor shell unconditionally.  This module may not exist yet for a brand-new
// story/session, so it cannot own the host acknowledgement loop.
if (typeof BroadcastChannel === 'function') {
    const buildReloadChannel = new BroadcastChannel('cinterforge-ifplayer-runtime-reload');
    buildReloadChannel.onmessage = async event => {
        if (event?.data?.type !== 'reload-story') return;
        const game = cinterZMachineGame();
        try {
            await window.cinterZMachinePlayerNew(game);
            console.info('[if-build-reload]', {game, state:'ready'});
            buildReloadChannel.postMessage({type:'reload-result', game, state:'ready'});
        } catch (error) {
            const message=String(error?.message||error);
            console.error('[if-build-reload]', {game, state:'failed', error:message});
            buildReloadChannel.postMessage({type:'reload-result', game, state:'failed', error:message});
        }
    };
}


function cinterGameState() {
    if (!window.CIGameState) throw new Error('CIGameState.js is not loaded');
    return window.CIGameState;
}

// Save slots and Cinter conversations use one CONV card namespace. There is
// no independent Z-machine saves array or alternate localStorage database.
const CINTER_IF_CARD_PREFIX='Cards/CinterForge/CONV/';
function cinterIFCardPath(uci, now) {
    const day=String(now || new Date().toISOString()).slice(0,10).replace(/-/g,'');
    return `${CINTER_IF_CARD_PREFIX}${day}/${uci}.json`;
}
function cinterIFCards(game=cinterZMachineGame()) {
    const results=[];
    for(let i=0;i<localStorage.length;i++) {
        const key=localStorage.key(i);
        if(!key || !key.startsWith(CINTER_IF_CARD_PREFIX)) continue;
        try {
            const card=JSON.parse(localStorage.getItem(key)||'null');
            if(card && card.schema==='cinterforge.conv.if.v1' && card.card_type==='CONV' &&
                card.card_path===key && card.story===game) results.push(card);
        } catch (_) { /* Preserve other cards when one is damaged. */ }
    }
    return results.sort((a,b)=>String(b.updated_at||'').localeCompare(String(a.updated_at||'')));
}
function cinterZMachineCommands(session=cinterZMachinePlayerSessionState) {
    const state = session ? session.snapshot() : {events:[]};
    // The Player and Lead share one VM, so a save/replay must include every
    // command that advanced that VM, regardless of which actor owned the turn.
    return (state.events || []).filter(row => row && row.kind === 'command').map(row => String(row.command || row.text || '')).filter(Boolean);
}
function cinterZMachineReadSaves() {
    return cinterIFCards().map(card => ({
        id:card.uci, label:card.save_label || card.title || 'Saved game',
        location:String((card.session_state || {}).current_location || 'Game'),
        created_at:card.created_at, updated_at:card.updated_at,
        commands:card.commands || []
    }));
}
window.cinterZMachinePlayerSaves = async function() {
    await cinterZMachinePlayer();
    return {ok:true, saves:cinterZMachineReadSaves()};
};
window.cinterZMachinePlayerSave = async function() {
    await cinterZMachinePlayer();
    const game=cinterZMachineGame();
    const snapshot=await window.cinterZMachinePlayerSnapshot(game);
    const now=new Date().toISOString();
    cinterGameState().CapturePlayer();
    const uci=`CONV-IF-${game.replace(/[^A-Za-z0-9_-]/g,'-')}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2,10)}`;
    const cardPath=cinterIFCardPath(uci,now);
    const title=currentStoryTitle(game);
    const card={schema:'cinterforge.conv.if.v1', card_type:'CONV', card_path:cardPath,
        uci,story:game,title,conv_type:'CONV-CINTER',interpreter:'zmachine',
        story_sha256:(window.CINTERFORGE_IF_BROWSER_STORIES || {})[game]?.story_sha256 || null,
        vm_state:snapshot.vm_state,session_state:snapshot.session_state,
        commands:cinterZMachineCommands(),game_state:cinterGameState().Snapshot(),
        created_at:now,updated_at:now,save_label:`Save ${new Date(now).toLocaleString()}`};
    localStorage.setItem(cardPath,JSON.stringify(card));
    return {ok:true,save:{id:uci,label:card.save_label,created_at:now,
        location:String(snapshot.session_state.current_location||'Game')},
        player_session:snapshot.session_state};
};
window.cinterZMachinePlayerRestore = async function(id) {
    const game=cinterZMachineGame();
    const card=cinterIFCards(game).find(item=>item.uci===String(id||''));
    if(!card || !card.vm_state) throw new Error('Saved CONV game card was not found or has no Z-machine state');
    const expectedHash=(window.CINTERFORGE_IF_BROWSER_STORIES || {})[game]?.story_sha256;
    if(expectedHash && card.story_sha256 !== expectedHash)
        throw new Error('Saved CONV game card was built for a different story version');
    const world=await window.cinterZMachinePlayerResume(game,card);
    if(card.game_state) {
        cinterGameState().Restore(card.game_state,game);
        cinterGameState().RestorePlayer();
    }
    return {ok:true,save:{id:card.uci,label:card.save_label},player_session:world.player_session};
};
window.cinterZMachinePlayerDelete = async function(id) {
    const card=cinterIFCards().find(item=>item.uci===String(id||''));
    if(!card) throw new Error('Saved CONV game card was not found');
    localStorage.removeItem(card.card_path);
    return {ok:true};
};

window.cinterZMachineSmokeTestLoaded = async function(commands = ['look']) {
    const runtime = await CinterZMachineRuntime.fromCurrentStory();
    const results = [{command:null, output:runtime.startupOutput}];
    for (const command of commands) results.push({command, output:await runtime.command(command)});
    console.table(results.map(row => ({command:row.command || '<startup>', output:row.output.slice(0, 160)})));
    return {ok:true, version:runtime.binary[0], results, runtime};
};

let cinterZMachineLeadToken = 0;
let cinterZMachineLeadTask = null;
window.cinterZMachineLeadStop = async function() {
    // Follow is a real hand-off barrier, not just a UI-state toggle.  Invalidate
    // the current producer and wait for any command already inside JavaScript Z-machine to
    // return before reporting that Player owns the session again.
    cinterZMachineLeadToken += 1;
    const task = cinterZMachineLeadTask;
    if (task) {
        try { await task; } catch (_) {}
    }
    return {ok:true, stopped:true, player_session:cinterZMachinePlayerSessionState ? cinterZMachinePlayerSessionState.snapshot() : null};
};
window.cinterZMachineLeadStart = function({delayMs = 100} = {}) {
    // There is exactly one interpreter producer at a time. A second Play/Lead
    // request invalidates the prior producer, waits for its in-flight JavaScript Z-machine
    // turn to return, and only the newest request is then allowed to start.
    // Without this barrier rapid UI/run-state changes could leave multiple
    // world interpreters advancing concurrently.
    const previousTask = cinterZMachineLeadTask;
    const token = ++cinterZMachineLeadToken;
    const leadGame=cinterZMachineGame();
    const task = (async () => {
        if (previousTask) {
            console.debug('[if-lead-serialize]', {game:leadGame, phase:'waiting-for-previous'});
            try { await previousTask; } catch (_) {}
        }
        if (token !== cinterZMachineLeadToken)
            return {ok:true, stopped:true, superseded:true, game:leadGame, commands_sent:0};
        // Publish the one browser-owned producer identity only after every prior
        // producer has crossed the serialization barrier. Presentation may read
        // this value, but it never chooses or starts an interpreter.
        window.CINTERFORGE_IF_ACTIVE_LEAD_GAME = leadGame;
        await cinterZMachinePlayer(leadGame);
        // Do not read the mutable global host here. Session/roster inspection can
        // bind another Frobozz world between awaits (the last one is commonly
        // Watson/Zork III), which made CCA Lead silently consume its 216-command
        // program. The Lead owns the host captured for leadGame.
        const leadWorld = cinterZMachineWorld(leadGame);
        // The runtime's host is the host that actually loaded this VM's story.
        // Use that immutable pairing as the authority instead of a separately
        // projected world.host reference.  A mismatch here means the world map
        // itself is corrupt, so log all identities before failing.
        const leadHost = leadWorld.runtime && leadWorld.runtime.host;
        const worldHost = leadWorld.host;
        const hostGame = String((leadHost && leadHost.game) || '');
        const worldHostGame = String((worldHost && worldHost.game) || '');
        console.info('[if-lead-world]', {
            game:leadGame, hostGame, worldHostGame,
            runtimeHostIsWorldHost:!!leadHost && leadHost === worldHost,
            hasRuntime:!!leadWorld.runtime, hasSession:!!leadWorld.session,
        });
        if (!leadHost || hostGame !== String(leadGame)) {
            const error = new Error(`Lead runtime host mismatch: requested=${leadGame} runtime=${hostGame || '<none>'} world=${worldHostGame || '<none>'}`);
            console.error('[if-lead-world-mismatch]', {game:leadGame, hostGame, worldHostGame, runtimeHostIsWorldHost:leadHost === worldHost, error});
            throw error;
        }
        // Keep the compatibility field self-healing, but never use it to choose
        // which story/program Lead executes.
        if (worldHost !== leadHost) leadWorld.host = leadHost;
        const programData = await leadHost.loadProgramData();
        console.info('[if-lead-program]', {game:leadGame, commands:(programData.commands || []).length, randomSeed:leadWorld.runtime.randomSeed, url:leadHost.programUrl || ''});
        const verifiedFlow = Array.isArray(programData.verified_flow) ? programData.verified_flow : [];
        const commands = verifiedFlow.length ? verifiedFlow.map(row => String(row.command || '').trim()).filter(Boolean) : (programData.commands || []);
        const observations = programData.observations || [];
        if (!commands.length) throw new Error('Verified Play program is empty');
        console.info('[if-lead-flow]', {game:leadGame, mode:verifiedFlow.length?'verified-literal':'baseline', commands:commands.length, interpreter:'javascript'});
        // Lead takes over the exact browser-owned Player VM. Never reset/replay
        // the story here: that destroys the human's live session and is the root
        // cause of repeated Lead/Follow regressions. Advance the verified program
        // cursor only across solution commands already observed in this session;
        // unrelated human commands (LOOK, INVENTORY, experimentation) do not move
        // the cursor and are preserved in the same VM.
        const observed = cinterZMachineCommands(leadWorld.session).map(value => String(value || '').trim().toLowerCase());
        let startIndex = 0;
        for (const value of observed) {
            if (startIndex < commands.length && value === String(commands[startIndex] || '').trim().toLowerCase()) startIndex += 1;
        }
        for (let index = startIndex; index < commands.length; index++) {
            if (token !== cinterZMachineLeadToken) return {ok:true, stopped:true, commands_sent:index, player_session:leadWorld.session.snapshot()};
            const leadAgent = String((window.CINTERFORGE_IF_PRIMARY_AGENTS || {})[leadGame] || 'Agatha');
            try {
                await cinterZMachineSessionCommand(commands[index], {
                    agent:leadAgent, speaker:leadAgent, observation:observations[index] || {},
                    game:leadGame, commandIndex:index + 1, commandTotal:commands.length,
                });
            } catch (error) {
                console.error('[if-lead-failed]', {game:leadGame, index:index + 1, total:commands.length, command:commands[index], error});
                throw error;
            }
            // Follow may have been clicked while the synchronous WASM turn was in
            // progress.  Do not publish another Lead step after that hand-off.
            if (token !== cinterZMachineLeadToken) return {ok:true, stopped:true, commands_sent:index + 1, player_session:leadWorld.session.snapshot()};
            window.dispatchEvent(new CustomEvent('cinterforge-zmachine-lead-step', {detail:{game:leadGame, index:index + 1, total:commands.length, command:commands[index], player_session:leadWorld.session.snapshot()}}));
            // A completed WASM turn and CustomEvent dispatch do not themselves
            // guarantee that Safari has painted the Session/Graph mutations. Give
            // presentation one animation frame and then resume from a new task.
            await new Promise(resolve => requestAnimationFrame(() => setTimeout(resolve, 0)));
            if (delayMs > 0) await new Promise(resolve => setTimeout(resolve, delayMs));
        }
        console.info('[if-lead-complete]', {game:leadGame, commands_sent:commands.length, total:commands.length, location:leadWorld.session.snapshot().current_location || ''});
        return {ok:true, stopped:false, completed_program:true, game:leadGame, commands_sent:commands.length, total:commands.length, player_session:leadWorld.session.snapshot()};
    })();
    cinterZMachineLeadTask = task;
    // Do not use task.finally() without consuming the returned promise: when
    // Lead fails Safari reports that derived promise as an unhandled rejection.
    // Cleanup on both branches while preserving the original task for callers.
    const clearLeadTask = () => {
        if (cinterZMachineLeadTask === task) {
            cinterZMachineLeadTask = null;
            if (String(window.CINTERFORGE_IF_ACTIVE_LEAD_GAME || '') === String(leadGame))
                window.CINTERFORGE_IF_ACTIVE_LEAD_GAME = '';
        }
    };
    task.then(clearLeadTask, clearLeadTask);
    return task;
};
