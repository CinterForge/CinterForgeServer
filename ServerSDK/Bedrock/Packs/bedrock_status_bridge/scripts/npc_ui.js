import { installObservations } from './Observations.js';
import { placeAt, placeTransitions } from './SpatialPolicy.js';
// Native rendering of the existing shared Story menu. Gameplay belongs to the
// caller's live dispatcher; the explicit admin preview never changes state.
import { showActionForm } from './Forms.js';
import { uiManager } from '@minecraft/server-ui';
import { world, system, ScriptEventSource, DisplaySlotId, ObjectiveSortOrder, ItemTypes } from '@minecraft/server';
import { createScoreboardRenderer } from './Scoreboard.js';
import { applyInventoryChanges, inventorySnapshot } from './Inventory.js';

const ID = /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$/;
function validID(value) { return typeof value === 'string' && ID.test(value); }
export async function showNpcMenu(player, menu, dispatch) {
  if (typeof dispatch !== 'function') throw new Error('NPC menu requires an action dispatcher');
  if (!menu || menu.schema !== 'cinterforge.npc-view.v1' || !validID(menu.story) || !validID(menu.person))
    throw new Error('Invalid NPC presentation; rebuild and stage both host and behavior pack');
  // Only a selected index from the native form can select a host-authored action.
  const result = await showActionForm(player, menu);
  if (!result) return;
  const action = menu.buttons[result.index].action;
  if (!action) return;
  if (result.value !== undefined && !result.value) throw new Error('Enter a message before sending');
  await dispatch({story:menu.story,person:menu.person,...action,
                  ...(result.value === undefined ? {} : {message:result.value})});
}
export function previewNpcMenu(player, menu) {
  return showNpcMenu(player,menu,async ()=>{player.sendMessage('Preview only. No live gameplay handler is connected.');});
}

// Only the native host may configure this world or submit a transaction. The
// player can choose a menu action but cannot supply an item identifier or price.
let configuration = null;
const scoreboardRenderer = createScoreboardRenderer(()=>world.scoreboard, system, DisplaySlotId.Sidebar, ObjectiveSortOrder.Descending);
const places = new Map();
const busy = new Set();
const roomStatus = new Map();
const storyForms = new Map();
// Refresh presentation locally, without transmitting position samples.
system.runInterval(()=>{
  for(const player of world.getAllPlayers()) {
    const name=roomStatus.get(player.id);
    if(name!==undefined)player.onScreenDisplay.setActionBar(name);
  }
},40);
function nativeError(player, operation, error) {
  console.error('CINTERFORGE_NATIVE_UI_FAILED player='+player.name+' operation='+operation+' error='+String(error)+' stack='+(error.stack??''));
  player.sendMessage(String(error));
}
function arcadeAt(block) {
  if (!configuration?.ready || block.dimension.id !== 'minecraft:overworld') return null;
  const {x,y,z}=block.location;
  return configuration.arcades.find(row=>row.position[0]===x && row.position[2]===z &&
    ((row.position[1]===y && block.typeId==='minecraft:lectern') ||
     (row.position[1]+1===y && block.typeId==='cinter:cinterforge_upper'))) ?? null;
}
function nearArcade(player, key) {
  const row=configuration.arcades.find(row=>row.id===key);
  if(!row || player.dimension.id!=='minecraft:overworld')return false;
  const [x,y,z]=row.position, p=player.location;
  return Math.hypot(p.x-x-.5,p.y-y,p.z-z-.5)<=6 &&
    player.dimension.getBlock({x,y,z})?.typeId==='minecraft:lectern';
}
world.beforeEvents.playerInteractWithBlock.subscribe(event=>{
  if(event.cancel || !event.isFirstEvent || event.player.isSneaking)return;
  const row=arcadeAt(event.block);
  if(!row)return;
  event.cancel=true;
  const player=event.player;
  system.run(()=>{
    if(busy.has(player.id)) {nativeError(player,'arcade open',new Error('A Story form is already open'));return;}
    if(!nearArcade(player,row.id)){nativeError(player,'arcade open',new Error('Move closer to the Arcade'));return;}
    player.dimension.runCommand('scriptevent cinter:terminal_arcade_open '+JSON.stringify({player:player.name,row}));
  });
});
function report(value) { console.warn('CINTERFORGE_NPC_REQUEST:'+JSON.stringify({...value,nonce:configuration.nonce})); }
function personID(entity) {
  const tag = entity.getTags().find(t => t.startsWith('cinterforge.story_person.'));
  return tag?.slice('cinterforge.story_person.'.length);
}
function nearby(player, person) {
  return player.dimension.getEntities({location:player.location,maxDistance:6})
    .some(entity => personID(entity)===person);
}
function request(player, payload) {
  const {x,y,z} = player.location;
  report({player:player.name,position:[x,y,z],dimension:player.dimension.id,...payload});
}
world.beforeEvents.playerInteractWithEntity.subscribe(event => {
  const player=event.player, target=event.target;
  const tags=target.getTags(), person=personID(target);
  // A configured Story Cinter without its authored identity is an error,
  // not a different implicit trade route. Other entities remain untouched.
  if(!person && !(target.typeId==='cinter:cinter' && configuration?.people.includes('cinter')))return;
  event.cancel=true;
  const identity=JSON.stringify({entity:target.typeId,id:target.id,tags});
  console.warn('CINTERFORGE_NPC_CLICK player='+player.name+' target='+identity);
  system.run(()=>{
    try {
      if(!person)throw new Error('Missing authored Story Person tag: '+identity);
      if(!configuration?.ready || !configuration.people.includes(person))throw new Error('Story conversation is not ready for '+person);
      if(busy.has(player.id))throw new Error('A Story form is already open');
      if(!nearby(player,person))throw new Error('Story Person is outside interaction range: '+person);
      request(player,{kind:'open',person});
    } catch(error) {nativeError(player,'NPC open',error);}
  });
});
// Native callbacks and local volume transitions. Never send player position
// samples to the external Story host just because someone moved a block.
function eventSignal(type, player, fields={}) {
  if(!configuration?.ready)return;
  report({kind:'event',type,player:player?.name??null,...fields});
}
function observePlace(player) {
  if(!configuration?.ready)return;
  const next=placeAt(player.location,player.dimension.id,configuration.volumes,configuration.fallback);
  for(const {type,...fields} of placeTransitions(places.has(player.id),places.get(player.id),next)) {
    // An entry into another Place is a single logical transition. The host
    // emits the previous Place's exit only after movement commits. A standalone
    // exit is needed only when the player leaves all authored Places.
    if(type==='place_exit' && next!==null)continue;
    if(type==='place_enter'||type==='place_exit') {
      const {x,y,z}=player.location;
      const observation={position:[x,y,z],dimension:player.dimension.id};
      console.warn('CINTERFORGE_PLACE_OBSERVED '+JSON.stringify({player:player.name,type,...fields,...observation}));
      eventSignal(type,player,{...fields,...observation});
    } else eventSignal(type,player,fields);
  }
  // This is observed native membership, not a claim that the host committed it.
  places.set(player.id,next);
}
installObservations(world,system,{
  sample:observePlace,spawn:observePlace,
  enabled:()=>!!configuration?.ready,
  error:error=>console.warn('Story volume sensor failed: '+String(error)),
  leave:(id,name)=>{
    if(configuration?.ready) {
      const old=places.get(id);
      if(old)eventSignal('place_exit',{name},{place:old});
      eventSignal('player_leave',{name});
    }
    places.delete(id);busy.delete(id);roomStatus.delete(id);storyForms.delete(id);
  },
  entity:(player,target)=>{if(!personID(target))eventSignal('entity_interact',player,{entity:target.typeId});},
  block:(player,fields)=>eventSignal('block_interact',player,fields),
  inventory:(player,fields)=>eventSignal('inventory_change',player,fields),
  dimension:(player,fields)=>{eventSignal('dimension_change',player,fields);if(configuration)observePlace(player);}
});
export function customStoryEvent(event) {
  if(!configuration?.ready)return;
  const payload=JSON.parse(event.message);
  if(!payload||!validID(payload.name))throw new Error('Custom Story event requires a valid name');
  const source=event.sourceEntity;
  const player=source?.typeId==='minecraft:player'?source:null;
  eventSignal('custom',player,{name:payload.name,data:payload.data??null});
}

function receipt(token, status, error='') {
  console.warn('CINTERFORGE_NPC_RECEIPT:'+JSON.stringify({token,status,error:String(error),nonce:configuration.nonce}));
}
// A transport receipt is emitted only after the command has actually been
// accepted (and, for the sidebar, its scheduled native render has completed).
function commandReceipt(payload, action, error=null) {
  if(!/^[a-f0-9]{32}$/.test(payload._receipt??'')||!/^[a-f0-9]{48}$/.test(payload.nonce??''))return;
  console.warn('CINTERFORGE_NPC_COMMAND_RECEIPT:'+JSON.stringify({token:payload._receipt,nonce:payload.nonce,action,status:error?'failed':'ok',error:error?String(error).slice(0,200):''}));
}
export function liveNpcEvent(event, payload=JSON.parse(event.message)) {
  const complete=error=>commandReceipt(payload,event.id,error);
  if (event.id==='cinter:npc_ui_config') {
    if (!/^[a-f0-9]{48}$/.test(payload.nonce)||!validID(payload.story)||!Array.isArray(payload.people)||!payload.people.every(validID)) throw new Error('Invalid bound NPC catalog');
    configuration={...payload,volumes:[],arcades:[],fallback:payload.fallback??null,ready:false};places.clear();roomStatus.clear();scoreboardRenderer.reset(complete);return;
  }
  if(event.id==='cinter:npc_ui_people') {
    if(!configuration||payload.nonce!==configuration.nonce||!Array.isArray(payload.people)||!payload.people.every(validID))throw new Error('Invalid Story people');
    configuration.people.push(...payload.people);complete();return;
  }
  if (event.id==='cinter:npc_ui_volumes') {
    if(!configuration||payload.nonce!==configuration.nonce||!Array.isArray(payload.volumes))throw new Error('Invalid Story volumes');
    for(const row of payload.volumes) {
      if(!validID(row.id)||!Array.isArray(row.min)||!Array.isArray(row.max)||row.min.length!==3||row.max.length!==3||!row.min.every(Number.isSafeInteger)||!row.max.every(Number.isSafeInteger)||!row.min.every((n,i)=>n<=row.max[i]))throw new Error('Invalid Story volume');
    }
    configuration.volumes.push(...payload.volumes);complete();return;
  }
  if(event.id==='cinter:npc_ui_arcades') {
    if(!configuration||payload.nonce!==configuration.nonce||!Array.isArray(payload.arcades))throw new Error('Invalid Story Arcades');
    for(const row of payload.arcades) {
      if(!validID(row.id)||!Array.isArray(row.position)||row.position.length!==3||!row.position.every(Number.isSafeInteger)||!['north','south','east','west'].includes(row.facing)||configuration.arcades.some(old=>old.id===row.id))throw new Error('Invalid Story Arcade binding');
      configuration.arcades.push(row);
    }
    complete();return;
  }
  if(event.id==='cinter:npc_ui_ready') {
    if(!configuration||payload.nonce!==configuration.nonce)throw new Error('Invalid Story readiness');
    if(payload.volume_count!==configuration.volumes.length)throw new Error('Story volume count mismatch: expected '+payload.volume_count+', received '+configuration.volumes.length);
    configuration.ready=true;
    console.warn('CINTERFORGE_STORY_READY story='+configuration.story+' people='+configuration.people.length+' volumes='+configuration.volumes.length);
    complete();return;
  }
  if(event.id==='cinter:npc_ui_scoreboard'||event.id==='cinter:npc_ui_scoreboard_reset') {
    if(!configuration?.ready||payload.nonce!==configuration.nonce)throw new Error('Live scoreboard host is not configured');
    if(event.id==='cinter:npc_ui_scoreboard_reset')scoreboardRenderer.reset(complete);
    else scoreboardRenderer.apply(payload.ScoreboardOperation,payload.Arguments,error=>{
      if(!error&&payload.ScoreboardOperation==='Show')console.warn('CINTERFORGE_SCOREBOARD_READY story='+configuration.story);
      complete(error);
    });
    return;
  }
  const player=world.getAllPlayers().find(p=>p.name===payload.player);
  if (!player) throw new Error('NPC player is not online');
  if (!configuration||payload.nonce!==configuration.nonce) throw new Error('Live NPC host is not configured');
  if(event.id==='cinter:npc_ui_arcade_frame_ack') {
    commandReceipt(payload,'cinter:npc_ui_arcade_frame',payload.error?new Error(payload.error):null);return;
  }
  if(event.id==='cinter:npc_ui_arcade_frame'||event.id==='cinter:npc_ui_arcade_release') {
    if(!validID(payload.object)||!/^cinter_[a-f0-9]{32}$/.test(payload.screen))throw new Error('Invalid Arcade display request');
    system.run(()=>{try {player.dimension.runCommand('scriptevent cinter:terminal_'+(event.id.endsWith('_frame')?'arcade_frame':'arcade_release')+'_provider '+JSON.stringify(payload));}
      catch(error){console.error('CINTERFORGE_ARCADE_PROVIDER_FAILED:'+String(error));complete(error);}});
    return;
  }
  if(event.id==='cinter:npc_ui_room_status') {
    if(typeof payload.name!=='string'||payload.name.length>256||/[\x00-\x1f\x7f]/.test(payload.name))throw new Error('Invalid room status');
    if(payload.name)roomStatus.set(player.id,payload.name);else roomStatus.delete(player.id);
    system.run(()=>{try {player.onScreenDisplay.setActionBar(payload.name);} catch(error){console.error('CINTERFORGE_ROOM_STATUS_FAILED '+String(error));}});
  } else if(event.id==='cinter:npc_ui_story_teleport') {
    if(!validID(payload.place)||!Array.isArray(payload.position)||payload.position.length!==3||!payload.position.every(Number.isFinite))throw new Error('Invalid Story destination');
    system.run(()=>{
      try {
        const [x,y,z]=payload.position, destination={x,y,z};
        if(player.dimension.id!=='minecraft:overworld'||placeAt(destination,player.dimension.id,configuration.volumes,configuration.fallback)!==payload.place)throw new Error('Story arrival anchor is not in the requested Place');
        const feet={x:Math.floor(x),y:Math.floor(y),z:Math.floor(z)};
        const head={...feet,y:feet.y+1}, floor={...feet,y:feet.y-1};
        if(!player.dimension.getBlock(feet)?.isAir||!player.dimension.getBlock(head)?.isAir||!player.dimension.getBlock(floor)?.isSolid)throw new Error('Story arrival anchor is obstructed or unsupported');
        const result=player.runCommand(`tp @s ${x} ${y} ${z} true`);
        const actual=player.location;
        if(!result.successCount||Math.hypot(actual.x-x,actual.y-y,actual.z-z)>.25||placeAt(actual,player.dimension.id,configuration.volumes,configuration.fallback)!==payload.place)throw new Error('Story teleport could not be verified');
        complete();
      } catch(error) {complete(error);}
    });
  } else if(event.id==='cinter:npc_ui_story_view') {
    if(!/^[a-f0-9]{32}$/.test(payload.ticket)||!['room','terminal'].includes(payload.mode)||!Number.isSafeInteger(payload.seconds)||payload.seconds<1||payload.seconds>60)throw new Error('Invalid Story dialog');
    if(busy.has(player.id))throw new Error('A Story form is already open for '+player.name);
    busy.add(player.id);storyForms.set(player.id,payload.ticket);
    system.run(async()=>{
      let result, timer, expired=false;
      try {
        if(payload.mode==='room')timer=system.runTimeout(()=>{
          if(storyForms.get(player.id)!==payload.ticket)return;
          try {uiManager.closeAllForms(player);expired=true;}
          catch(error){console.error('CINTERFORGE_STORY_DIALOG_TIMEOUT_FAILED '+String(error));}
        },payload.seconds*20);
        result=await showActionForm(player,payload.view);
      } catch(error){if(!expired)console.error('CINTERFORGE_STORY_DIALOG_FAILED '+String(error));}
      finally {
        if(timer!==undefined)system.clearRun(timer);
        if(storyForms.get(player.id)===payload.ticket){storyForms.delete(player.id);busy.delete(player.id);}
      }
      if(!player.isValid)return;
      const action=expired||!result||result.index!==0?'close':payload.mode==='room'?'open':'command';
      request(player,{kind:'story_action',ticket:payload.ticket,action,...(action==='command'?{command:result.value}: {})});
    });
    complete();
  } else if (event.id==='cinter:npc_ui_show') {
    if(payload.menu.story!==configuration.story||!configuration.people.includes(payload.menu.person)||!nearby(player,payload.menu.person)||!/^[a-f0-9]{32}$/.test(payload.ticket)) throw new Error('Invalid live NPC dialog');
    if(busy.has(player.id)) throw new Error('A Story form is already open for '+player.name);
    busy.add(player.id);
    system.run(async()=>{
      let action;
      try {
        await showNpcMenu(player,payload.menu,selected=>{action=selected;});
      } catch(error) {nativeError(player,'NPC form',error);}
      finally {busy.delete(player.id);}
      // Release the old form before emitting the action. The host may respond
      // immediately with another form (Talk, purchase, or next page).
      if(action)system.run(()=>{
        if(!nearby(player,payload.menu.person)){nativeError(player,'NPC action',new Error('Move closer to the selected character'));return;}
        const {story,person,...selection}=action;
        if(story!==payload.menu.story || person!==payload.menu.person) {nativeError(player,'NPC action',new Error('Native NPC action identity mismatch'));return;}
        request(player,{kind:'action',person,ticket:payload.ticket,action:selection});
      });
    });
  } else if(event.id==='cinter:npc_ui_inventory') {
    const token=payload.token;
    if(!/^[a-f0-9]{32}$/.test(token)||!Array.isArray(payload.changes)||payload.changes.length>16) throw new Error('Invalid inventory request');
    system.run(()=>{
      try {
        console.warn('CINTERFORGE_NATIVE_INVENTORY_BEFORE player='+player.name+' token='+token+' slots='+JSON.stringify(inventorySnapshot(player)));
        applyInventoryChanges(player,payload.changes,ItemTypes);
        console.warn('CINTERFORGE_NATIVE_INVENTORY_AFTER player='+player.name+' token='+token+' slots='+JSON.stringify(inventorySnapshot(player)));
        receipt(token,'ok');
      } catch(error) {
        console.error('CINTERFORGE_NATIVE_INVENTORY_FAILED player='+player.name+' changes='+JSON.stringify(payload.changes)+' error='+String(error)+' stack='+(error.stack??'')+' cause='+(error.cause?.stack??''));
        receipt(token,'failed',String(error));
      }
    });
  } else if(event.id==='cinter:npc_ui_score') {
    if(!Number.isSafeInteger(payload.score)) throw new Error('Invalid native score');
    system.run(()=>{
      player.runCommand(`scoreboard players set @s cf_story ${payload.score}`);
    });
  } else if(event.id==='cinter:npc_ui_error') {
    system.run(()=>player.sendMessage(String(payload.message).slice(0,300)));
  }
}

// Reserve Story/NPC events, including rejected non-server UI requests.
export function dispatchNpcEvent(event) {
  if(event.id==='cinter:event') {
    try {customStoryEvent(event);} catch(error) {console.warn('Story custom event rejected: '+String(error));}
    return true; // Never treat authored custom event data as a host shell command.
  }
  if(event.id==='cinter:npc_ui_arcade_native') {
    if(event.sourceType===ScriptEventSource.Server && configuration?.ready) {
      try {
        const r=JSON.parse(event.message),player=world.getAllPlayers().find(p=>p.name===r.player);
        if(!player||!validID(r.object)||!/^cinter_[a-f0-9]{32}$/.test(r.screen)||!['arcade_open','arcade_chat','arcade_close'].includes(r.kind))return true;
        if(r.kind!=='arcade_close'&&!nearArcade(player,r.object))throw new Error('Move closer to the Arcade');
        request(player,{kind:r.kind,object:r.object,screen:r.screen,...(r.kind==='arcade_chat'?{command:r.command}:{})});
      } catch(error){console.error('CINTERFORGE_ARCADE_NATIVE_FAILED:'+String(error));}
    }
    return true;
  }
  if (event.id.startsWith('cinter:npc_ui_')) {
    if (event.id === 'cinter:npc_ui_preview' && event.sourceType === ScriptEventSource.Server) {
      try {
        const request=JSON.parse(event.message);
        const player=world.getAllPlayers().find(p=>p.name===request.player);
        if (!player) throw new Error('NPC preview player is not online');
        system.run(()=>previewNpcMenu(player,request.menu).catch(error=>console.warn('CINTERFORGE_NPC_UI_FAILED:'+String(error))));
      } catch(error) {console.warn('CINTERFORGE_NPC_UI_FAILED:'+String(error));}
    } else if (event.sourceType === ScriptEventSource.Server) {
      let payload;
      try {payload=JSON.parse(event.message);liveNpcEvent(event,payload);}
      catch(error) {console.error('CINTERFORGE_NPC_UI_FAILED operation='+event.id+' error='+String(error)+' stack='+(error.stack??''));if(payload)commandReceipt(payload,event.id,error);}
    }
    return true; // Never forward these events to the host shell.
  }
  return false;
}
