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
