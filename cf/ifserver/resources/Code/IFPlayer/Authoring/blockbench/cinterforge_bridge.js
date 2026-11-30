(()=>{
'use strict';
const CHANNEL='cinterforge-blockbench';
let currentSession=null;
let loaded=false;
let saveAction=null,cancelAction=null;
const send=(type,payload={})=>{ try{ window.parent.postMessage({channel:CHANNEL,type,...payload},'*'); }catch(_){} };
const waitReady=()=>new Promise((resolve,reject)=>{
  const started=Date.now();
  const tick=()=>{
    // Blockbench's visible editor can be ready before setup_successful is exposed
    // consistently to an embedded/proxied child window.  The Bedrock codec plus
    // core editor globals are the actual capabilities this bridge needs.
    if(window.Codecs?.bedrock && window.Formats?.bedrock && window.Texture && window.Canvas){resolve();return;}
    if(Date.now()-started>30000){reject(new Error('Blockbench did not finish loading.'));return;}
    setTimeout(tick,100);
  }; tick();
});
async function loadSession(session){
  await waitReady();
  currentSession=session;
  try{
    // Start from the exact generated Bedrock resource geometry that CinterForge exports.
    if(typeof Codecs.bedrock.load==='function') Codecs.bedrock.load(session.geometry,{name:session.model_name||'cinterforge.geo.json',path:''},{});
    else if(typeof Codecs.bedrock.parse==='function') Codecs.bedrock.parse(session.geometry,'',{});
    else throw new Error('Blockbench Bedrock codec is unavailable.');
    if(session.texture_data_url){
      const texture=new Texture({name:session.texture_name||'cinterforge.png'}).fromDataURL(session.texture_data_url).add(false,true);
      try{texture.setAsDefaultTexture?.();}catch(_){}
    }
    if(session.animations && Object.keys(session.animations.animations||{}).length){
      if(window.Animator?.loadFile){
        Animator.loadFile({name:(session.product_name||'CinterForge')+'.animation.json',path:'',content:JSON.stringify(session.animations)});
      }
    }
    try{Modes.options?.animate?.select?.();}catch(_){}
    try{Canvas.updateAll?.();}catch(_){}
    loaded=true;
    send('ready-for-edit',{product_name:session.product_name||''});
  }catch(error){ send('error',{message:String(error?.message||error)}); }
}
function compileSession(){
  if(!loaded || !currentSession) throw new Error('No CinterForge Blockbench session is loaded.');
  const geometry=Codecs.bedrock.compile({raw:true});
  const animations={format_version:'1.8.0',animations:{}};
  const rows=(window.Animator?.animations||[]);
  for(const animation of rows){
    if(!animation?.name || typeof animation.compileBedrockAnimation!=='function') continue;
    animations.animations[String(animation.name)]=animation.compileBedrockAnimation();
  }
  let texture_data_url='';
  try{ const texture=Texture.getDefault?.()||Texture.all?.[0]; texture_data_url=texture?.getDataURL?.()||''; }catch(_){}
  return {geometry,animations,texture_data_url};
}
function saveBack(){
  try{send('save-result',{payload:compileSession()});}
  catch(error){send('error',{message:String(error?.message||error)});}
}
function cancel(){send('cancel-result',{});}
function installBridgeActions(){
  // This bridge is a first-party script injected into CinterForge's staged local
  // Blockbench build. Plugin.register() is only valid when Blockbench's plugin
  // loader has already created a matching plugin record; direct script injection
  // has no such record and therefore produces Blockbench's load-plugin warning.
  // Install the two actions directly and idempotently instead.
  if(saveAction && cancelAction) return true;
  if(!window.Action || !window.MenuBar?.menus?.file) return false;
  try{
    saveAction=new Action('cinterforge_save_back',{name:'Save Back to CinterForge',icon:'save',click:saveBack});
    cancelAction=new Action('cinterforge_cancel_edit',{name:'Cancel CinterForge Edit',icon:'close',click:cancel});
    MenuBar.menus.file.addAction(saveAction,'save_project');
    MenuBar.menus.file.addAction(cancelAction,'save_project');
    return true;
  }catch(_){
    try{saveAction?.delete?.();cancelAction?.delete?.();}catch(__){}
    saveAction=null; cancelAction=null;
    return false;
  }
}
window.addEventListener('message',event=>{
  const msg=event.data||{}; if(msg.channel!==CHANNEL)return;
  if(msg.type==='init' || msg.type==='load-session') loadSession(msg.session||{});
  else if(msg.type==='save-request') saveBack();
  else if(msg.type==='cancel-request') cancel();
});
window.CinterForgeBlockbenchBridge={
  ready:async()=>{await waitReady();installBridgeActions();return {version:String(window.Blockbench?.version||'')};},
  loadSession,
  compileSession,
  saveBack,
  cancel
};
// The bridge is shipped with the local Blockbench web build and communicates
// with its IFPlayer parent using the small CinterForge session protocol.
waitReady().then(()=>{installBridgeActions();send('bridge-ready',{version:String(Blockbench.version||'')});}).catch(error=>send('error',{message:String(error?.message||error)}));
})();
