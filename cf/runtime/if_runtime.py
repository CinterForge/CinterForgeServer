"""Headless I/O for the existing Daniel Lockard Z-machine 0.3.2.

The verified compiled JS modules are bundled at Server Build, not replaced with
another VM. RuntimeEnv's existing MiniRacer executes that exact JS core.
"""
from __future__ import annotations

import base64
import json
import re
import time
import hashlib
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path


def bundle_zmachine(source: Path):
    """Link the pinned compiled core's named ESM imports for bare V8.

    Reject any unexpected module syntax rather than guessing. Each module has
    its own lexical scope; no source-level interpreter behavior is changed.
    """
    package = json.loads((source / 'package.json').read_text('utf-8'))
    if (package['name'], package['version']) != ('zmachine', '0.3.2'):
        raise ValueError('Expected Daniel Lockard Z-machine 0.3.2')
    root = (source / 'dist').resolve()
    modules = {}; visiting = set(); inputs = [source/'package.json', source/'LICENSE']
    def visit(path):
        path = path.resolve(); key = path.relative_to(root).as_posix()
        if key in modules: return key
        if key in visiting: raise ValueError('Unexpected cyclic Z-machine dependency: '+key)
        visiting.add(key)
        if path.suffix != '.js' or not path.is_file(): raise ValueError('Missing JS module: '+key)
        code = path.read_text('utf-8')
        def load(match):
            names, spec = match.groups()
            if not spec.startswith('.'): raise ValueError('Unexpected external Z-machine import: '+spec)
            dep = visit(path.parent/spec)
            names = names.strip().rstrip(',')
            if not re.fullmatch(r'[\w$,\s]+',names): raise ValueError('Unexpected named import: '+names)
            return 'const {'+names+'}=modules['+json.dumps(dep)+'];'
        code = re.sub(r'^import\s*\{([^}]+)\}\s*from\s*[\'\"]([^\'\"]+)[\'\"];\s*$',load,code,flags=re.M)
        exports = []
        def export(match):
            kind, name = match.groups(); exports.append(name); return kind+' '+name
        code = re.sub(r'^export (class|function|const|let|var)\s+([\w$]+)',export,code,flags=re.M)
        code = re.sub(r'^export\s*\{\s*\};\s*$', '', code, flags=re.M)
        if re.search(r'^\s*(?:import|export)\b',code,re.M): raise ValueError('Unsupported compiled module syntax: '+key)
        modules[key] = code+'\nreturn {'+','.join(exports)+'};'
        visiting.remove(key); inputs.append(path); return key
    entry = visit(root/'core/ZMachine.js')
    quetzal = visit(root/'core/state/Quetzal.js')
    out = ['(function(){"use strict";const modules=Object.create(null);']
    for name, code in modules.items(): out.append('modules['+json.dumps(name)+']=(function(){\n'+code+'\n})();')
    out.append('globalThis.CinterZMachine=modules['+json.dumps(entry)+'].ZMachine;globalThis.CinterQuetzal=modules['+json.dumps(quetzal)+'];})();')
    return '\n'.join(out), inputs


HOST_JS = r'''
const cinterAlphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
function cinterDecode(s){let out=[];let bits=0,v=0;for(const c of s){if(c==='=')break;const n=cinterAlphabet.indexOf(c);if(n<0)throw Error('Invalid base64');v=(v<<6)|n;bits+=6;if(bits>=8){bits-=8;out.push((v>>bits)&255);}}return Uint8Array.from(out);}
function cinterEncode(bytes){let out='';for(let i=0;i<bytes.length;i+=3){const n=(bytes[i]<<16)|((bytes[i+1]||0)<<8)|(bytes[i+2]||0);out+=cinterAlphabet[n>>18]+cinterAlphabet[(n>>12)&63]+(i+1<bytes.length?cinterAlphabet[(n>>6)&63]:'=')+(i+2<bytes.length?cinterAlphabet[n&63]:'=');}return out;}
class CinterIO {
  constructor(){this.output='';this.pending=null;this.finished=false;this.error='';this.saved=null;this.window=0;this.status='';}
  initialize(){} print(s){if(this.window===0)this.output=(this.output+String(s)).slice(-16000);} printLine(s){this.print(s+'\n');} newLine(){this.print('\n');}
  readLine(n){return new Promise(resolve=>{this.pending={kind:'line',n,resolve};});}
  readChar(){return new Promise(resolve=>{this.pending={kind:'char',resolve};});}
  submit(s){const p=this.pending;if(!p)throw Error('Story not waiting for input');this.pending=null;this.print(s+'\n');p.resolve(p.kind==='char'?(s? s.charCodeAt(0):13):{text:s.slice(0,p.n),terminator:13});}
  quit(){this.finished=true;} restart(){} setWindow(n){this.window=n;} splitWindow(){} eraseWindow(n){if(n===0||n===-1)this.output='';} eraseLine(){} setCursor(){} getCursor(){return {line:1,column:1};} setTextStyle(){} setBufferMode(){} setForegroundColor(){} setBackgroundColor(){} soundEffect(){} setOutputStream(){} setInputStream(){}
  showStatusLine(location,score,turns,isTime){this.status=location+' '+(isTime?score+':'+turns:score+'/'+turns);}
  async save(data){this.saved=cinterEncode(data);return true;} async restore(){return this.saved?cinterDecode(this.saved):null;}
}
let cinterIO,cinterVM;
function cinterStart(bytes,snapshot){cinterIO=new CinterIO();const story=cinterDecode(bytes);cinterVM=CinterZMachine.load(story,cinterIO);
 if(snapshot){try{
   const q=CinterQuetzal.parseQuetzalSave(cinterDecode(snapshot.data_base64));
   if(!CinterQuetzal.verifySaveCompatibility(q,cinterVM.memory)||q.dynamicMemory.length!==cinterVM.memory.staticBase)throw Error('Incompatible story snapshot');
   for(let i=0;i<q.dynamicMemory.length;i++)cinterVM.memory.writeByte(i,q.dynamicMemory[i]);
   cinterVM.stack.restore(q.callStack);cinterVM._pc=q.gameId.pc;
   const e=cinterVM.executor;e.randomMode=String(snapshot.random_mode||'random');e.randomConfiguredSeed=snapshot.random_configured_seed===null?null:Number(snapshot.random_configured_seed);e.randomXorshiftState=Number(snapshot.random_xorshift_state||1)>>>0;
   cinterIO.saved=snapshot.native_save_base64||null;cinterIO.output=String(snapshot.display_output||'').slice(-16000);cinterIO.status=String(snapshot.display_status||'');if(!snapshot.display_output)cinterIO.print('[IF] Restored autosave\n');
 }catch(e){cinterVM=CinterZMachine.load(story,cinterIO);cinterIO.saved=null;cinterIO.print('[IF] Restore failed: '+String(e)+'; starting fresh\n');}}
 cinterVM.run().then(()=>{cinterIO.finished=true;},e=>{cinterIO.error=String(e);cinterIO.finished=true;});return true;}
function cinterState(){return JSON.stringify({ready:!!cinterIO.pending,finished:cinterIO.finished,error:cinterIO.error,output:(cinterIO.status?cinterIO.status+'\n':'')+cinterIO.output,saved:cinterIO.saved});}
function cinterSnapshot(){if(!cinterIO.pending)return null;const e=cinterVM.executor;return JSON.stringify({schema:'cinterforge.if.quetzal.v1',data_base64:cinterEncode(CinterQuetzal.createQuetzalSave(cinterVM.memory,cinterVM.stack.snapshot(),cinterVM.pc)),random_mode:String(e.randomMode||'random'),random_configured_seed:e.randomConfiguredSeed??null,random_xorshift_state:e.randomXorshiftState>>>0,native_save_base64:cinterIO.saved,display_output:cinterIO.output,display_status:cinterIO.status});}
function cinterSubmit(s){cinterIO.submit(s);return true;}
'''


def zcode(path):
    data = path.read_bytes()
    if data[:4] == b'FORM':
        if len(data)<12 or data[8:12]!=b'IFRS' or int.from_bytes(data[4:8],'big')+8>len(data):
            raise ValueError('Invalid ZBlorb story')
        limit=int.from_bytes(data[4:8],'big')+8; offset=12
        while offset+8<=limit:
            n=int.from_bytes(data[offset+4:offset+8],'big'); end=offset+8+n
            if end>limit: raise ValueError('Truncated ZBlorb chunk')
            if data[offset:offset+4]==b'ZCOD':
                data=data[offset+8:end];break
            offset=end+(n&1)
        else: raise ValueError('ZBlorb has no Z-code executable')
    if len(data)<64 or data[0] not in (3,5,8): raise ValueError('Unsupported Z-code story')
    return data


class ZMachineHeadless:
    def __init__(self, story, root, save_path=None):
        from py_mini_racer import MiniRacer
        data=zcode(story); self.story_sha256=hashlib.sha256(data).hexdigest()
        self.ctx=MiniRacer(); self.story=story; self.save_path=save_path
        try:
            self.ctx.eval((root/'zmachine.js').read_text('utf-8'),timeout_sec=10)
            self.ctx.eval(HOST_JS,timeout_sec=5)
            snapshot=self.load_save()
            self.ctx.eval('cinterStart('+json.dumps(base64.b64encode(data).decode())+','+json.dumps(snapshot)+')',timeout_sec=10)
            state=self.wait(); self.save_boundary(state); self.startup_output=state['output']; self.finished=state['finished']
        except BaseException:
            self.close();raise
    def wait(self):
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            state=json.loads(self.ctx.eval('cinterState()',timeout_sec=3))
            if state['error']: raise RuntimeError(state['error'])
            if state['ready'] or state['finished']:return state
            time.sleep(.02)
        raise RuntimeError('Z-machine did not reach its next input prompt')
    def submit(self, command, **_):
        self.ctx.eval('cinterSubmit('+json.dumps(command)+')',timeout_sec=10)
        state=self.wait(); self.save_boundary(state); return state
    def load_save(self):
        path=self.save_path
        if path is None:return None
        if any(p.is_symlink() for p in (path,*path.parents)):raise ValueError('Unsafe story save path')
        if not path.exists():return None
        if not path.is_file() or path.stat().st_size>2*1024*1024:raise ValueError('Invalid IF autosave')
        card=json.loads(path.read_text('utf-8')); snapshot=card.get('vm_state')
        if (card.get('schema')!='cinterforge.conv.if.v1' or card.get('story')!=self.story.stem or
                card.get('story_sha256')!=self.story_sha256 or not isinstance(snapshot,dict) or
                snapshot.get('schema')!='cinterforge.if.quetzal.v1'):
            raise ValueError('IF autosave is incompatible with this story')
        return snapshot
    def save_boundary(self,state):
        path=self.save_path
        if path is None or not state['ready']:return
        if any(p.is_symlink() for p in (path,*path.parents)):raise ValueError('Unsafe story save path')
        snapshot=json.loads(self.ctx.eval('cinterSnapshot()',timeout_sec=5))
        card={'schema':'cinterforge.conv.if.v1','card_type':'CONV','story':self.story.stem,
              'interpreter':'zmachine','story_sha256':self.story_sha256,'vm_state':snapshot,
              'session_state':{},'updated_at':datetime.now(timezone.utc).isoformat()}
        raw=json.dumps(card,separators=(',',':')).encode('utf-8')
        if len(raw)>2*1024*1024:raise ValueError('IF autosave exceeds size limit')
        path.parent.mkdir(parents=True,exist_ok=True)
        previous=path.with_name('autosave.previous.conv.json')
        if previous.is_symlink():raise ValueError('Unsafe previous story save path')
        pending=path.with_name('autosave-'+uuid.uuid4().hex+'.tmp')
        try:
            with pending.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
            if path.exists():shutil.copyfile(path,previous)
            os.replace(pending,path)
        finally:pending.unlink(missing_ok=True)
    def close(self):
        self.ctx.close()


def prepare_glulxe_factory(source: str) -> str:
    """Expose the pinned Emglken module to the existing bare V8 host.

    The interpreter and WASM remain upstream bytes. This transforms only the
    ESM entry point for script evaluation, as in the Bocfel maintenance host.
    """
    source = source.replace('import.meta.url', '"file:///cinterforge/glulxe.js"')
    source = source.replace('const {createRequire} = await import("module");', 'const createRequire = null;')
    source, count = re.subn(r'\bexport\s+default\s+Module\s*;\s*$',
                           'globalThis.CinterGlulxeFactory = Module;', source)
    if count != 1:
        raise ValueError('Unexpected Emglken Glulxe module entry point')
    return source


GLULXE_HOST_JS = r'''
// Bare V8 host services; no Node, DOM, or external file/network access.
globalThis.window = globalThis;
globalThis.console = globalThis.console || {log(){}, warn(){}, error(){}};
globalThis.URL = globalThis.URL || class URL { constructor(path){this.href=String(path);} toString(){return this.href;} };
globalThis.performance = globalThis.performance || {now:()=>Date.now()};
globalThis.TextEncoder = globalThis.TextEncoder || class TextEncoder {encode(s){const x=unescape(encodeURIComponent(String(s)));return Uint8Array.from(x,c=>c.charCodeAt(0));}};
globalThis.TextDecoder = globalThis.TextDecoder || class TextDecoder {decode(a){const u=new Uint8Array(a?.buffer||a||0,a?.byteOffset||0,a?.byteLength);let s='';for(const c of u)s+=String.fromCharCode(c);try{return decodeURIComponent(escape(s));}catch(_){return s;}}};
let glulxeHost;
const cinterGlulxeSaveSlot='/cinter-save.glksave';
const cinterGlulxeFileLimit=64*1024*1024;
class CinterGlulxeHost {
  constructor(story, name, seed, nativeSave){this.story=story;this.name=name;this.seed=seed;this.output='';this.status='';this.pending=null;this.finished=false;this.error='';this.gen=0;this.windows=new Map();this.files=new Map();if(nativeSave){if(nativeSave.length>cinterGlulxeFileLimit)throw Error('Glulxe save exceeds limit');this.files.set(cinterGlulxeSaveSlot,Uint8Array.from(nativeSave));}}
  append(s){this.output=(this.output+s).slice(-16000);}
  isStory(p){return p===this.name||p.endsWith('/'+this.name);}
  dialog(){return {async:true,get_dirs:()=>({storyfile:'/',system_cwd:'/',temp:'/',working:'/'}),set_storyfile_dir:()=>({storyfile:'/',working:'/'}),read:async p=>this.isStory(p)?this.story:this.files.get(p)||null,exists:async p=>this.isStory(p)||this.files.has(p),write:async files=>{for(const [p,b] of Object.entries(files)){if(this.isStory(p))throw Error('Cannot write story');if(b.length>cinterGlulxeFileLimit)throw Error('Glulxe file exceeds limit');this.files.set(p,Uint8Array.from(b));}},delete:async p=>{if(this.isStory(p))throw Error('Cannot delete story');this.files.delete(p);}};}
  glkOte(){return {init:o=>{this.accept=o.accept;this.accept({type:'init',gen:0,metrics:{width:80,height:24},support:[]});},update:d=>this.update(d)};}
  update(d){
    if(d.gen!==undefined)this.gen=d.gen;
    if(d.windows)for(const w of d.windows)this.windows.set(w.id,w.type);
    for(const win of d.content||[]){
      if(this.windows.get(win.id)==='grid'){
        this.status=(win.text||[]).map(l=>(l.content||[]).map(p=>typeof p==='string'?p:p.text||'').join('')).join(' ');
        continue;
      }
      if(win.clear)this.output='';
      for(const line of win.text||[]){
        if(!line.append&&this.output&&!this.output.endsWith('\n'))this.append('\n');
        this.append((line.content||[]).map(p=>typeof p==='string'?p:p.text||'').join(''));
      }
    }
    if(d.specialinput){
      this.pending=null;
      const prompt=d.specialinput;
      if(prompt.type!=='fileref_prompt'){this.error='Unsupported Glulxe special input: '+prompt.type;return;}
      // Native SAVE/RESTORE use a private, session-local slot. Never resolve
      // a filename from the story to a real host path. Other prompts cancel.
      const value=prompt.filetype==='save'&&(prompt.filemode!=='read'||this.files.has(cinterGlulxeSaveSlot))?{filename:cinterGlulxeSaveSlot}:null;
      const gen=this.gen;
      Promise.resolve().then(()=>this.accept({type:'specialresponse',response:'fileref_prompt',gen,value}));
      return;
    }
    if(d.disable){this.finished=true;this.pending=null;return;}
    if(d.timer){this.error='Glulxe timer events are not yet supported by the shared runtime';this.pending=null;return;}
    this.pending=(d.input||[]).find(i=>i.type==='line'||i.type==='char')||null;
  }
  submit(value){if(!this.pending||this.finished||this.error)throw Error('Glulxe not waiting for input');const p=this.pending;this.pending=null;const text=String(value);this.accept({type:p.type,gen:this.gen,window:p.id,value:p.type==='char'?(text.charAt(0)||'return'):text.slice(0,p.maxlen??text.length)});return true;}
  state(){return JSON.stringify({ready:!!this.pending,finished:this.finished,error:this.error,output:(this.status?this.status+'\n':'')+this.output,saved:null});}
}
async function cinterGlulxeStart(wasm,story,name,seed,nativeSave=null){
  glulxeHost=new CinterGlulxeHost(story,name,seed,nativeSave);
  let entropy=seed>>>0;
  globalThis.crypto={getRandomValues(view){for(let i=0;i<view.length;i++){entropy^=entropy<<13;entropy^=entropy>>>17;entropy^=entropy<<5;view[i]=entropy&255;}return view;}};
  try{const vm=await CinterGlulxeFactory({wasmBinary:wasm,printErr:s=>{glulxeHost.error=String(s);},onAbort:s=>{glulxeHost.error=String(s);}});
    vm.start({arguments:['--rngseed',String(seed),name],Dialog:glulxeHost.dialog(),GlkOte:glulxeHost.glkOte()});return true;
  }catch(e){glulxeHost.error=String(e);throw e;}
}
function cinterGlulxeState(){return glulxeHost.state();}
function cinterGlulxeSubmit(value){return glulxeHost.submit(value);}
function cinterGlulxeNativeSave(){const data=glulxeHost.files.get(cinterGlulxeSaveSlot);if(!data)return null;const buffer=new SharedArrayBuffer(data.length);new Uint8Array(buffer).set(data);return buffer;}
'''


GLULXE_NATIVE_SAVE_LIMIT = 64 * 1024 * 1024


def _glulxe_native_save_bytes(record, story_sha256):
    """Validate the explicit native-save envelope, never an autosave snapshot."""
    if (not isinstance(record, dict) or record.get('schema') != 'cinterforge.if.glulxe.native.v1' or
            record.get('story_sha256') != story_sha256):
        raise ValueError('Glulxe native save is incompatible with this story')
    encoded = record.get('data_base64')
    if not isinstance(encoded, str) or len(encoded) > 4 * ((GLULXE_NATIVE_SAVE_LIMIT + 2) // 3):
        raise ValueError('Invalid Glulxe native save size')
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError('Invalid Glulxe native save encoding') from exc
    if (not 12 <= len(data) <= GLULXE_NATIVE_SAVE_LIMIT or data[:4] != b'FORM' or
            data[8:12] != b'IFZS' or int.from_bytes(data[4:8], 'big') + 8 != len(data)):
        raise ValueError('Invalid Glulxe IFZS save')
    return data


class GlulxeHeadless:
    """Glulx engine foundation using the existing RuntimeEnv V8 host.

    Native in-game SAVE/RESTORE is supported in a private session slot.
    Arbitrary input-boundary snapshots are still intentionally rejected.
    An imported native save is available to an explicit RESTORE command;
    it does not restore the current VM automatically.
    """
    def __init__(self, story, root, save_path=None, random_seed=1, *, native_save=None):
        if save_path is not None:
            raise RuntimeError('Glulxe persistent snapshots are not yet supported')
        from py_mini_racer import MiniRacer
        story, root = Path(story), Path(root)
        data = story.read_bytes()
        if len(data) < 36 or data[:4] != b'Glul':
            raise ValueError('Expected raw Glulx executable')
        self.story = story
        self.story_sha256 = hashlib.sha256(data).hexdigest()
        save_data = None if native_save is None else _glulxe_native_save_bytes(native_save, self.story_sha256)
        self.ctx = MiniRacer()
        try:
            self.ctx.eval(prepare_glulxe_factory((root/'glulxe.js').read_text('utf-8')), timeout_sec=15)
            self.ctx.eval(GLULXE_HOST_JS, timeout_sec=5)
            payloads = [('cinterGlulxeWasm', (root/'glulxe.wasm').read_bytes()), ('cinterGlulxeStory', data)]
            if save_data is not None:
                payloads.append(('cinterGlulxeSaved', save_data))
            for name, payload in payloads:
                buffer = self.ctx.eval(f'globalThis.{name}Backing=new SharedArrayBuffer({len(payload)});globalThis.{name}=new Uint8Array({name}Backing);{name}Backing')
                memoryview(buffer)[:] = payload
            seed = max(1, min(2147483647, int(random_seed)))
            promise = self.ctx.eval('cinterGlulxeStart(cinterGlulxeWasm,cinterGlulxeStory,'+json.dumps(story.name)+','+str(seed)+(','+'cinterGlulxeSaved' if save_data is not None else '')+')', timeout_sec=10)
            promise.get(timeout=15)
            state = self.wait()
            self.startup_output, self.finished = state['output'], state['finished']
        except BaseException:
            self.close(); raise
    def wait(self):
        deadline = time.monotonic()+15
        while time.monotonic() < deadline:
            state = json.loads(self.ctx.eval('cinterGlulxeState()', timeout_sec=3))
            if state['error']:
                raise RuntimeError(state['error'])
            if state['ready'] or state['finished']:
                self.finished = state['finished']
                return state
            time.sleep(.02)
        raise RuntimeError('Glulxe did not reach its next input prompt')
    def submit(self, command, **_):
        self.ctx.eval('cinterGlulxeSubmit('+json.dumps(command)+')', timeout_sec=10)
        return self.wait()
    def export_native_save(self):
        """Return an explicit in-game SAVE, not the current execution state."""
        state = self.wait()
        if not state['ready'] and not state['finished']:
            raise RuntimeError('Glulxe save requested outside an input boundary')
        buffer = self.ctx.eval('cinterGlulxeNativeSave()', timeout_sec=5)
        if buffer is None:
            return None
        record = {'schema': 'cinterforge.if.glulxe.native.v1',
                  'story_sha256': self.story_sha256,
                  'data_base64': base64.b64encode(memoryview(buffer)).decode('ascii')}
        _glulxe_native_save_bytes(record, self.story_sha256)
        return record
    def close(self):
        self.ctx.close()


from urllib.parse import urlparse
from urllib.request import Request, urlopen
import tempfile

LIMIT = 32 * 1024 * 1024


def catalog(path):
    doc = json.loads(path.read_text('utf-8'))
    if doc.get('schema') != 'cinterforge.terminal.external-if-titles.v1' or len(doc.get('titles', [])) != 16:
        raise ValueError('Invalid existing IF title catalog')
    entries = {}
    for item in doc['titles']:
        name = item['file']; command = item['command']; url = urlparse(item['url'])
        if (not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_-]*\.(?:z3|z5|z8|zblorb)', name) or
                not re.fullmatch(r'[a-z0-9]+', command) or command in entries or
                url.scheme != 'https' or not url.netloc or url.username or url.password or
                not url.path.endswith('/' + name) or not isinstance(item['title'], str)):
            raise ValueError('Invalid existing IF title entry')
        entries[command] = item
    return entries


def safe_file(path):
    return path.is_file() and not any(p.is_symlink() for p in (path, *path.parents))


def story_valid(path):
    if not safe_file(path) or not 64 <= path.stat().st_size <= LIMIT:
        raise ValueError('Invalid story file: ' + path.name)
    with path.open('rb') as stream:
        head = stream.read(16)
    if path.suffix == '.zblorb':
        if head[:4] != b'FORM' or head[8:12] != b'IFRS':
            raise ValueError('Invalid ZBlorb story')
    elif head[0] not in (3,5,8):
        raise ValueError('Invalid Z-machine story')


def acquire_story(cache, item):
    # Existing Terminal catalog and direct upstream acquisition contract. No
    # story binaries are distributed with Server or CraftMaster.
    path = cache / Path(item['file']).stem / item['file']
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Linked story installation path')
    if path.exists():
        story_valid(path)
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with urlopen(Request(item['url'], headers={'User-Agent':'CinterForgeTerminal/1.0'}), timeout=30) as response:
            if getattr(response, 'status', 200) != 200 or urlparse(response.geturl()).scheme != 'https':
                raise ValueError('Unexpected story download response')
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix='download-', suffix=path.suffix, delete=False) as stream:
                pending = Path(stream.name); total = 0
                while True:
                    chunk = response.read(65536)
                    if not chunk: break
                    total += len(chunk)
                    if total > LIMIT: raise ValueError('Story exceeds 32 MiB')
                    stream.write(chunk)
        story_valid(pending)
        os.replace(pending, path)
        return path
    finally:
        if pending is not None: pending.unlink(missing_ok=True)


class GamesOnlySession:
    """Private per-player Arcade, using the shipped IF catalog and bound reference VM."""
    def __init__(self, tools, product, state):
        self.tools, self.product, self.state = Path(tools), product, Path(state)
        self.titles = catalog(Path(__file__).with_name('if_titles.json'))
        self.vm = None
        self.title = None
        self.output = ''

    def menu(self):
        lines = ['SHALL WE PLAY A GAME?', 'games — list games; play <title> — start game',
                 'play lobby — bound Story reference game']
        lines += [key+' — '+item['title'] for key,item in self.titles.items()]
        return {'output':'\n'.join(lines), 'mode':'menu', 'finished':False}

    def open(self):
        return self.menu() if self.vm is None else {'output':self.output, 'mode':'if', 'finished':False}

    def close(self):
        if self.vm is not None:
            self.vm.close()
            self.vm = None

    def submit(self, command):
        if not isinstance(command,str) or len(command)>180 or any(ord(c)<32 for c in command):
            raise ValueError('Invalid Arcade command')
        key=command.strip().casefold()
        if key==':games':
            self.close()
            return self.menu()
        if self.vm is not None:
            result=self.vm.submit(command,allow_finish=True)
            self.output=result['output']
            if result.get('finished'):
                self.close()
                return {'output':self.output+'\nStory closed. Type games.', 'mode':'menu','finished':True}
            return self.open()
        if key in ('','games','help'):return self.menu()
        key=key.removeprefix('play ').strip()
        if key=='lobby':
            self.vm=self.product.open_reference(self.tools/'Glulxe')
        else:
            item=self.titles.get(key) or next((v for v in self.titles.values() if v['title'].casefold()==key),None)
            if item is None:return {'output':'Unknown game. Type games for the catalog.','mode':'menu','finished':False}
            story=acquire_story(self.state.parent/'Titles',item)
            self.state.mkdir(parents=True,exist_ok=True)
            source=Path(__file__).resolve().parents[1]/'ifserver/resources/Code/IFPlayer/Runtime/Libs/ZMachine'
            js,_=bundle_zmachine(source)
            (self.state/'zmachine.js').write_text(js,'utf-8')
            self.vm=ZMachineHeadless(story,self.state,self.state/'Saves'/story.stem/'autosave.conv.json')
        self.title=key
        self.output=self.vm.startup_output
        if self.vm.finished:
            self.close()
            return {'output':self.output+'\nStory closed.','mode':'menu','finished':True}
        return self.open()
