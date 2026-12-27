/* Deterministic Node acceptance for the CinterForge Code - OSS adapter. ASCII only. */
const Module = require('module');
const path = require('path');
const fs = require('fs');
const extensionPath = path.resolve(process.argv[2]);
const runtimeBase = String(process.argv[3] || '').replace(/\/$/, '');
globalThis.location = new URL(runtimeBase);
const commands = new Map();
const executedCommands = [];
let provider = null;
let terminal = null;
let diagnosticCollection = null;
let terminalCreateCount = 0;
const terminalCloseListeners = [];
const configurationUpdates = [];
class Disposable { constructor(fn) { this.fn = fn || (() => {}); } dispose() { this.fn(); } }
class EventEmitter { constructor() { this.listeners=[]; this.event=(fn)=>{this.listeners.push(fn); return new Disposable(()=>{});}; } fire(value) { for (const fn of this.listeners) fn(value); } dispose() { this.listeners=[]; } }
class Uri {
  constructor(value) {
    this.value = value;
    const match = value.match(/^([^:]+):(.*)$/);
    this.scheme = match ? match[1] : '';
    this.path = (match ? match[2] : value) || '/';
    this.fsPath = this.scheme === 'file' ? decodeURIComponent(this.path) : this.path;
  }
  toString() { return this.value; }
  static parse(value) { return new Uri(value); }
  static from(value) { return new Uri(`${value.scheme}:${value.path}`); }
  static file(value) { return new Uri(`file:${path.resolve(value)}`); }
  static joinPath(base, ...segments) {
    const joined = path.posix.join(base.path, ...segments);
    return new Uri(`${base.scheme}:${joined}`);
  }
}
class Range { constructor(sl,sc,el,ec) { this.start={line:sl,character:sc}; this.end={line:el,character:ec}; } }
class Diagnostic { constructor(range,message,severity) { this.range=range; this.message=message; this.severity=severity; } }
const diagnostics = new Map();
async function bridgeRequest(operation, uri, extra={}) {
  const response=await fetch(`${runtimeBase}/code/command`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({operation,path:uri?.path||'',...extra})});
  const payload=await response.json(); if(!response.ok||payload.ok===false) throw Object.assign(new Error(payload.error||`HTTP ${response.status}`),{code:payload.error_code==='not_found'?'FileNotFound':'Unavailable'}); return payload;
}
const workspaceFs={
  async stat(uri){const p=await bridgeRequest('stat',uri);return {type:p.type==='directory'?2:1,ctime:0,mtime:p.mtime||0,size:p.size||0};},
  async readDirectory(uri){const p=await bridgeRequest('read-directory',uri);return (p.entries||[]).map(e=>[e.name,e.type==='directory'?2:1]);},
  async readFile(uri){
    if (uri && uri.scheme === 'file') {
      return Uint8Array.from(fs.readFileSync(uri.fsPath));
    }
    const p=await bridgeRequest('read-file',uri);
    return Uint8Array.from(Buffer.from(String(p.data||''),'base64'));
  },
  async writeFile(uri,content,options){await bridgeRequest('write-file',uri,{data:Buffer.from(content).toString('base64'),create:!!options.create,overwrite:!!options.overwrite});},
  async createDirectory(uri){await bridgeRequest('create-directory',uri);},
  async delete(uri,options){await bridgeRequest('delete',uri,{recursive:!!options.recursive});},
  async rename(oldUri,newUri,options){await bridgeRequest('rename',oldUri,{target:newUri.path,overwrite:!!options.overwrite});}
};
const vscode = {
  EventEmitter, Disposable, Uri, Range, Diagnostic,
  FileType:{File:1,Directory:2}, FileChangeType:{Changed:1,Created:2,Deleted:3}, DiagnosticSeverity:{Error:0}, ConfigurationTarget:{Global:1,Workspace:2,WorkspaceFolder:3},
  workspace:{
    workspaceFolders:[],
    textDocuments:[],
    fs:workspaceFs,
    onDidOpenTextDocument:()=>new Disposable(),
    onDidChangeTextDocument:()=>new Disposable(),
    onDidSaveTextDocument:()=>new Disposable(),
    openTextDocument:async(uri)=>({uri,isDirty:false,languageId:'plaintext',save:async()=>true}),
    getConfiguration:(section)=>({get:key=>section==='cinterforge'&&key==='controlBase'?runtimeBase:'',update:async(key,value)=>{configurationUpdates.push({section,key,value});}}),
    registerFileSystemProvider:(_scheme,p)=>{provider=p; return new Disposable();},
    updateWorkspaceFolders:()=>true
  },
  extensions:{all:[]}, ColorThemeKind:{Dark:2,HighContrast:3},
  languages:{getLanguages:async()=>['inform7','inform6','rivescript'],setTextDocumentLanguage:async(doc,language)=>{doc.languageId=language; return doc;},createDiagnosticCollection:()=>{ diagnosticCollection={clear:()=>diagnostics.clear(),set:(uri,items)=>diagnostics.set(uri.toString(),items)}; return diagnosticCollection; }},
  commands:{registerCommand:(name,fn)=>{commands.set(name,fn); return new Disposable();}, executeCommand:async(name,...args)=>{executedCommands.push([name,...args]); if(commands.has(name)) return commands.get(name)(...args); if(name==='workbench.action.focusPanel' || name==='workbench.action.terminal.focus') return undefined; throw new Error(`missing command ${name}`);}},
  window:{
    activeTextEditor:null,
    activeTerminal:null,
    terminals:[],
    showTextDocument:async()=>({}),
    onDidChangeActiveTextEditor:()=>new Disposable(),
    onDidChangeTextEditorSelection:()=>new Disposable(),
    showErrorMessage:message=>{throw new Error(message);},
    showWarningMessage:message=>{throw new Error(message);},
    showInformationMessage:async()=>{},
    activeColorTheme:{kind:2},
    createOutputChannel:()=>({clear:()=>{},appendLine:()=>{},show:()=>{},dispose:()=>{}}),
    createTerminal:(options)=>{terminalCreateCount++; const created={name:String(options.name||''),options,sendText:(text)=>options.pty.handleInput(String(text)+'\r'),show:()=>{vscode.window.activeTerminal=created;},dispose:()=>{options.pty.close(); vscode.window.terminals=vscode.window.terminals.filter(t=>t!==created); for(const fn of terminalCloseListeners) fn(created);}}; terminal=created; vscode.window.terminals.push(created); options.pty.open(); return created;},
    onDidCloseTerminal:(fn)=>{terminalCloseListeners.push(fn); return new Disposable();}
  }
};
const originalLoad=Module._load;
Module._load=function(request,parent,isMain){ if(request==='vscode') return vscode; return originalLoad.call(this,request,parent,isMain); };
function assert(value,message){ if(!value) throw new Error(message); }
async function main(){
  const extension=require(extensionPath);
  const context={
    subscriptions:[],
    extensionUri:Uri.file(path.dirname(extensionPath)),
    globalState:{get:(_key,fallback)=>fallback,update:async()=>{}}
  };
  const api=await extension.activate(context);
  api.setRuntimeBaseForTests(runtimeBase);
  // cinterforge: registration now belongs to the early Code browser bootstrap.
  // Exercise the same filesystem adapter directly without requiring the web-extension
  // host to register a duplicate provider.
  provider=api.acceptanceFileSystemProvider;
  assert(provider,'CinterForge filesystem adapter was not exposed for acceptance');
  for(let attempt=0;terminalCreateCount<2&&attempt<100;attempt++) await new Promise(r=>setTimeout(r,25));
  assert(terminalCreateCount===2,`extension activation must create exactly the two required workbench terminals, got ${terminalCreateCount}`);
  assert((vscode.window.terminals||[]).some(item=>item.name==='Z-Machine'),'extension activation did not create the required Z-Machine terminal');
  assert((vscode.window.terminals||[]).some(item=>item.name==='Terminal 1'),'extension activation did not create the required native Terminal 1');
  assert(configurationUpdates.some(row=>row.section==='window' && row.key==='confirmBeforeClose' && row.value==='never'),'embedded Code did not disable browser leave-page confirmation');
  const story=Uri.parse('cinterforge:/story.ni');
  let text=new TextDecoder().decode(await provider.readFile(story));
  assert(text.includes('The Lab is a room.'),'filesystem read failed');
  await provider.writeFile(story,new TextEncoder().encode('Changed from Code OSS\n'),{create:true,overwrite:true});
  await api.acceptanceCodeCommand({operation:'write-file',path:'/story.ni',data:Buffer.from('Changed from IFPlayer\n').toString('base64'),create:true,overwrite:true});
  await new Promise(r=>setTimeout(r,700));
  text=new TextDecoder().decode(await provider.readFile(story));
  assert(text==='Changed from IFPlayer\n','external IFPlayer write was not visible');
  await provider.writeFile(story,new TextEncoder().encode('Changed from Code OSS\n'),{create:true,overwrite:true});
  const sub=Uri.parse('cinterforge:/sub'), created=Uri.parse('cinterforge:/sub/new.ni'), renamed=Uri.parse('cinterforge:/sub/renamed.ni');
  await provider.createDirectory(sub); await provider.writeFile(created,new TextEncoder().encode('new file\n'),{create:true,overwrite:false}); await provider.rename(created,renamed,{overwrite:false});
  assert((await provider.readDirectory(sub)).some(([name])=>name==='renamed.ni'),'filesystem create/rename/list failed');
  const compiled=await vscode.commands.executeCommand('cinterforge.compileInform');
  assert(compiled && compiled.compiled===true && compiled.artifact==='story.zblorb','compile command failed');
  const diag=[...diagnostics.values()].flat(); assert(diag.length && diag[0].range.start.line===1 && diag[0].range.start.character===2,'compiler diagnostics failed');
  const session=await api.acceptanceSessionCommand('LOOK'); assert(session.player_session && session.player_session.last_response==='SESSION:LOOK','shared session command failed');
  const t=await vscode.commands.executeCommand('cinterforge.openIFTerminal'); assert(t && t.name==='Z-Machine','IF terminal was not created'); const beforeClose=terminalCreateCount; t.sendText('WEST'); await new Promise(r=>setTimeout(r,150));
  const state=await api.acceptanceSessionState(); assert(state.last_command==='WEST','IF terminal did not reach shared session'); assert(executedCommands.some(([name])=>name==='workbench.action.terminal.focus'),'IF terminal did not request Code terminal focus'); t.dispose(); await new Promise(r=>setTimeout(r,25)); assert(terminalCreateCount===beforeClose,'closed terminal was automatically recreated (hot-loop risk)');
  await provider.delete(sub,{recursive:true});
  let deleted=false; try { await provider.stat(sub); } catch (_) { deleted=true; } assert(deleted,'filesystem delete failed');
  for (const item of context.subscriptions) if (item && typeof item.dispose==='function') item.dispose();
  console.log('[codeoss acceptance] PASS Node extension adapter: filesystem + compile/diagnostics + shared IF terminal/session');
  process.exit(0);
}
main().catch(error=>{console.error(error && error.stack || error); process.exit(1);});
