import { rackProjection, collectionProjection, rackDirection, isShulker } from './StoragePolicy.js';
// Native containers own every ItemStack. These persistent visual actors are
// identity and rendering only, never a second inventory or a serialized copy.
import { world, system, BlockPermutation, ItemStack, GameMode } from '@minecraft/server';

const RACK = 'cinter:magazine_rack', COLLECTION = 'cinter:collection';
const RACK_NATIVE = 'minecraft:chiseled_bookshelf';
const ARCADE = 'cinter:cinterforge', ARCADE_NATIVE = 'minecraft:lectern', ARCADE_UPPER = 'cinter:cinterforge_upper';
const ARCADE_OWNER = 'cinterforge.arcade_upper';
const RACK_LIFTED = 'cinterforge.visual_lifted';
const cardinal = {south:0,west:1,north:2,east:3};
const RACK_NAME = 'CinterForge Magazine Rack', COLLECTION_NAME = 'CinterForge Collection';
const COLLECTION_IDENTITY = 'cinterforge:collection';
const VISUALS = {rack:'cinter:magazine_rack_visual', collection:'cinter:collection_visual',arcade:'cinter:cinterforge_visual'};
const dimensions = ['overworld','nether','the_end'];
const faces = {down:[0,-1,0],up:[0,1,0],north:[0,0,-1],south:[0,0,1],west:[-1,0,0],east:[1,0,0]};
const pending = new Map();
const recovering = new Set();
const warnings = new Set();
const position = p => ({x:Math.floor(p.x),y:Math.floor(p.y),z:Math.floor(p.z)});
const center = p => ({x:p.x+.5,y:p.y,z:p.z+.5});
const rackAnchor = p => ({x:p.x+.5,y:p.y+1,z:p.z+.5});
function backingPosition(entity,kind) {
  const pos=position(entity.location);
  if(kind==='rack'&&entity.hasTag(RACK_LIFTED))pos.y--;
  return pos;
}
const same = (a,b) => a.x===b.x && a.y===b.y && a.z===b.z;
const key = (d,p) => `${d.id}:${p.x},${p.y},${p.z}`;
function warnOnce(context,error) {
  const message=`${context}: ${String(error)}`;
  if(!warnings.has(message) && warnings.size<32) {warnings.add(message);console.warn('CINTERFORGE_STORAGE_FAILED:'+message);}
}
// Extend the existing named-native-item contract with a real item property.
// Never construct a new stack for a filled Collection. Native slot mutation
// leaves the actual shulker payload in place. Legacy name recognition stays
// available because the engine may discard item properties on placement.
function isCollectionItem(item) {
  if(!isShulker(item?.typeId))return false;
  if(item.nameTag===COLLECTION_NAME)return true;
  try {return item.getDynamicProperty(COLLECTION_IDENTITY)===true;}
  catch(error){warnOnce('Collection identity',error);return false;}
}
function markCarriedCollections(player) {
  const inventory=player.getComponent('minecraft:inventory')?.container;
  if(!inventory)return;
  // The hotbar and main inventory event indices may differ. Inspect the
  // actual current native slots, not an event's detached stack or stale index.
  for(let i=0;i<inventory.size;i++) {
    const slot=inventory.getSlot(i);
    if(!slot.hasItem()||!isShulker(slot.typeId)||slot.nameTag!==COLLECTION_NAME||slot.amount!==1||slot.maxAmount!==1)continue;
    if(slot.getDynamicProperty(COLLECTION_IDENTITY)!==true)slot.setDynamicProperty(COLLECTION_IDENTITY,true);
  }
}
world.afterEvents.playerInventoryItemChange.subscribe(event=>{
  if(!isShulker(event.itemStack?.typeId)||event.itemStack.nameTag!==COLLECTION_NAME)return;
  try {markCarriedCollections(event.player);}catch(error){warnOnce('Collection inventory identity',error);}
});
world.afterEvents.playerSpawn.subscribe(event=>{
  if(!event.initialSpawn)return;
  try {markCarriedCollections(event.player);}catch(error){warnOnce('Collection initial inventory identity',error);}
});
function backing(kind,block) {
  return kind==='rack'?block?.typeId===RACK_NATIVE:kind==='arcade'?block?.typeId===ARCADE_NATIVE:isShulker(block?.typeId);
}
function upperBlock(dim,pos) {return dim.getBlock({x:pos.x,y:pos.y+1,z:pos.z});}
function releaseArcadeUpper(dim,pos) {
  // Only our distinct upper cell can be removed. Never clear a vanilla
  // barrier or an unrelated block during pickup or stale-marker cleanup.
  const upper=upperBlock(dim,pos);
  if(!upper)throw new Error('Arcade upper cell unloaded');
  if(upper.typeId===ARCADE_UPPER)upper.setType('minecraft:air');
}
function syncArcade(entity,block) {
  const upper=upperBlock(block.dimension,block.location);
  if(!upper)return;
  // Java owns its barrier only when the original authored visual had the
  // arcade_upper tag. Do not infer ownership just from a nearby barrier.
  if(upper.typeId==='minecraft:air'||(upper.typeId==='minecraft:barrier'&&entity.hasTag(ARCADE_OWNER))) {
    upper.setType(ARCADE_UPPER);
  }
  const ready=upper.typeId===ARCADE_UPPER;
  if(!ready){
    if(entity.getProperty('cinter:ready')!==false)entity.setProperty('cinter:ready',false);
    warnOnce('Arcade placement','Upper cell obstructed; native base retained');return;
  }
  if(entity.hasTag(ARCADE_OWNER))entity.removeTag(ARCADE_OWNER);
  const direction=cardinal[block.permutation.getState('minecraft:cardinal_direction')];
  if(!Number.isInteger(direction))throw new Error('Missing native Arcade facing state');
  const rotation=entity.getRotation();
  if(rotation.x!==0||rotation.y!==0)entity.setRotation({x:0,y:0});
  if(entity.getProperty('cinter:orientation')!==direction)entity.setProperty('cinter:orientation',direction);
  if(entity.getProperty('cinter:ready')!==true)entity.setProperty('cinter:ready',true);
}
// One-time in-place body migration for actors saved with earlier definitions.
// Never replace an actor, its economy trade table, or its restock state.
const BODY_REVISION = 'cinterforge:body_revision';
const BODY_VERSION = 118, BODY_SPEED = 0.17;
const bodyAttempts = new Map();
const near = (a,b) => Number.isFinite(a)&&Math.abs(a-b)<0.00001;
function normalizeCinterBody(entity) {
  if(entity.getDynamicProperty(BODY_REVISION)===BODY_VERSION)return;
  const attempt=bodyAttempts.get(entity.id);
  if(attempt===2)return; // A failed native readback must not restart AI every tick.
  if(attempt===undefined) {
    // Even a correctly moving saved actor can retain earlier collision bounds.
    // Apply the matching body group once; native events take effect later.
    bodyAttempts.set(entity.id,1);
    entity.triggerEvent('cinter:normalize_body_v118');
    return;
  }
  bodyAttempts.set(entity.id,2);
  const movement=entity.getComponent('minecraft:movement');
  const scale=entity.getComponent('minecraft:scale');
  if(!movement||!near(movement.defaultValue,BODY_SPEED)||!scale||!near(scale.value,1))
    throw new Error('Native Cinter body migration did not apply: default='+movement?.defaultValue+' scale='+scale?.value);
  if(!near(movement.currentValue,BODY_SPEED))movement.setCurrentValue(BODY_SPEED);
  if(!near(movement.currentValue,BODY_SPEED))throw new Error('Native Cinter movement readback differs: '+movement.currentValue);
  entity.setDynamicProperty(BODY_REVISION,BODY_VERSION);
  bodyAttempts.delete(entity.id);
  console.warn('CINTERFORGE_CINTER_BODY_READY id='+entity.id+' movement='+movement.currentValue+' scale='+scale.value+' tags='+JSON.stringify(entity.getTags())+' position='+JSON.stringify(entity.location));
}
// Native AI reports completion of its stay at an Arcade, not mere proximity.
// Bedrock owns trade usage and resupply. Two work windows per in-game day;
// the persistent high-water mark also prevents repeated restocks after reload
// or a backward time command. No replacement of the economy trade component.
const RESTOCK_WINDOW = 'cinterforge:restock_window';
function restockCinter(entity,dim) {
  if(entity.getProperty('cinter:resupplying')===true) {
    entity.triggerEvent('cinter:clear_resupply');
    return;
  }
  if(entity.getProperty('cinter:work_completed')!==true)return;
  entity.setProperty('cinter:work_completed',false);
  const day=world.getDay(), time=world.getTimeOfDay();
  if(!Number.isSafeInteger(day)||day<0||!Number.isInteger(time)||time<2000||time>=10000)return;
  const window=day*2+(time>=6000?1:0);
  if(!Number.isSafeInteger(window))return;
  const previous=entity.getDynamicProperty(RESTOCK_WINDOW);
  if(previous!==undefined&&(!Number.isSafeInteger(previous)||previous>=window))return;
  // Confirm the actual marked workstation and both backing cells still exist.
  // A loose upper collision block, stale visual or ordinary lectern is not a job.
  const ready=dim.getEntities({type:VISUALS.arcade,location:entity.location,maxDistance:3})
    .some(marker=>{
      const pos=position(marker.location),base=dim.getBlock(pos),upper=upperBlock(dim,pos);
      return marker.getProperty('cinter:ready')===true&&backing('arcade',base)&&upper?.typeId===ARCADE_UPPER;
    });
  if(!ready)return;
  // Record the attempt before dispatch. If an engine event fails, do not
  // repeatedly resupply in the same window; log the native failure instead.
  entity.setDynamicProperty(RESTOCK_WINDOW,window);
  entity.triggerEvent('cinter:resupply_trades');
}
function arcadeEmpty(block) {
  const inv=block.getComponent('minecraft:inventory')?.container;
  // No destructive scripted removal when the real lectern inventory is not
  // accessible. Never assume a book is absent from a visual or block state.
  if(!inv||inv.size!==1)throw new Error('Native Arcade lectern inventory unavailable');
  return !inv.getItem(0);
}
function markers(dim,pos,kind) {
  const query=location=>dim.getEntities({type:VISUALS[kind],location,maxDistance:.35});
  const candidates=kind==='rack'?[...query(rackAnchor(pos)),...query(center(pos))]:query(center(pos));
  return candidates.filter(entity=>same(backingPosition(entity,kind),pos));
}
function rackState(block) {
  return rackProjection(block.permutation.getState('books_stored'),block.permutation.getState('direction'));
}
function collectionCount(block) {
  const container=block.getComponent('minecraft:inventory')?.container;
  if(!container || container.size!==27) throw new Error('Native Collection inventory unavailable');
  return collectionProjection(Array.from({length:container.size},(_,i)=>container.getItem(i)?.typeId));
}
function sync(entity,kind,block) {
  if(kind==='arcade'){syncArcade(entity,block);return;}
  // Match the original Java Collection's fixed display front; the native
  // ShulkerBox facing/contents remain owned by Bedrock itself.
  if(kind==='rack'&&!entity.hasTag(RACK_LIFTED)) {
    // Migrate old placed markers without touching the native block or items.
    entity.teleport(rackAnchor(block.location),{checkForBlocks:false});
    entity.addTag(RACK_LIFTED);
  }
  const data=kind==='rack'?rackState(block):{mask:collectionCount(block),direction:0};
  const rotation=entity.getRotation();
  if(rotation.x!==0||rotation.y!==0)entity.setRotation({x:0,y:0});
  if(entity.getProperty('cinter:contents')!==data.mask)entity.setProperty('cinter:contents',data.mask);
  if(entity.getProperty('cinter:orientation')!==data.direction)entity.setProperty('cinter:orientation',data.direction);
}
function attach(kind,block) {
  if(!backing(kind,block))throw new Error('Wrong native storage backing');
  const dim=block.dimension,pos=block.location;
  const found=markers(dim,pos,kind);
  const entity=found[0]??dim.spawnEntity(VISUALS[kind],kind==='rack'?rackAnchor(pos):center(pos));
  if(!found.length&&kind==='rack')entity.addTag(RACK_LIFTED);
  for(const duplicate of found.slice(1))duplicate.remove();
  // A failure to read the native inventory must never remove a real container.
  try {sync(entity,kind,block);} catch(error) {warnOnce(kind,error);}
  return entity;
}
// Do not replace a filled shulker or reconstruct an ItemStack from an id.
// Native placement and native pickup are the lossless Collection path.
world.beforeEvents.playerInteractWithBlock.subscribe(event=> {
  if(event.cancel)return;
  const item=event.itemStack,player=event.player;
  // Held interaction repeats must not bypass the Arcade's two-cell check.
  // Other existing storage actions still run only on the first interaction.
  if(!event.isFirstEvent&&item?.typeId!==ARCADE)return;
  pending.delete(player.id);
  if(!item)return;
  if(item.typeId===COLLECTION) {
    // The older decorative block is an empty acquisition token only. Convert
    // just one held token to a real named shulker, then let the next click use
    // the native placement action. Never convert a filled native Collection.
    event.cancel=true;
    const slot=player.selectedSlotIndex;
    system.run(()=>{
      try {
        const inventory=player.getComponent('minecraft:inventory')?.container;
        const current=inventory?.getItem(slot);
        if(player.selectedSlotIndex!==slot||current?.typeId!==COLLECTION)return;
        if(current.amount!==1){player.sendMessage('Split one empty Collection into the selected slot first.');return;}
        const native=new ItemStack('minecraft:undyed_shulker_box',1);native.nameTag=COLLECTION_NAME;
        try {native.setDynamicProperty(COLLECTION_IDENTITY,true);}catch(error){warnOnce('Collection acquisition identity',error);}
        inventory.setItem(slot,native);player.sendMessage('Collection ready. Place it normally.');
      }catch(error){warnOnce('Collection acquisition',error);}
    });
    return;
  }
  const kind=item.typeId===ARCADE?'arcade':isCollectionItem(item)?'collection':
    item.typeId===RACK_NATIVE&&item.nameTag===RACK_NAME?'rack':undefined;
  if(!kind)return;
  const hit=event.block.location,face=faces[String(event.blockFace).toLowerCase()];
  if(!face)return;
  const next={x:hit.x+face[0],y:hit.y+face[1],z:hit.z+face[2]};
  if(kind==='arcade') {
    try {
      const dim=event.block.dimension,base=dim.getBlock(next),upper=upperBlock(dim,next);
      if(base?.typeId!=='minecraft:air'||upper?.typeId!=='minecraft:air') {
        event.cancel=true;if(event.isFirstEvent)system.run(()=>player.sendMessage('CinterForge Arcade needs two empty vertical blocks.'));return;
      }
    }catch(error){event.cancel=true;warnOnce('Arcade placement space',error);return;}
  }
  pending.set(player.id,{kind,dimension:event.block.dimension.id,hit,next,tick:system.currentTick});
});
world.afterEvents.playerPlaceBlock.subscribe(event=>{
  const {block,player}=event;
  const intent=pending.get(player.id);pending.delete(player.id);
  try {
    if(block.typeId===RACK) {
      // Custom item/visual identity in inventory; native six-slot block once
      // placed. Derive the front opposite the placing player's native yaw.
      const direction=rackDirection(player.getRotation().y);
      const native=BlockPermutation.resolve(RACK_NATIVE,{direction,books_stored:0});
      const original=block.permutation;
      block.setPermutation(native);
      try {attach('rack',block);} catch(error) {block.setPermutation(original);throw error;}
      return;
    }
    if(!intent||system.currentTick-intent.tick>2||intent.dimension!==block.dimension.id||
      (!same(block.location,intent.next)&&!same(block.location,intent.hit))||!backing(intent.kind,block))return;
    if(intent.kind==='arcade'&&!same(block.location,intent.next))return;
    attach(intent.kind,block);
  }catch(error){warnOnce('placement',error);try{player.sendMessage('CinterForge storage appearance could not be attached. Native contents are unchanged.');}catch(_) {}}
});
// Both Rack and Arcade retain native book storage. Refuse destructive pickup
// while occupied or unverified; empty pickup returns the original custom item.
world.beforeEvents.playerBreakBlock.subscribe(event=>{
  if(event.cancel)return;
  const {block,player}=event,dim=block.dimension,pos=block.location;
  const kind=block.typeId===RACK_NATIVE?'rack':block.typeId===ARCADE_NATIVE?'arcade':undefined;
  if(!kind)return;
  const itemId=kind==='rack'?RACK:ARCADE;
  let marked=false;
  try {
    marked=markers(dim,pos,kind).length>0;
    if(!marked)return;
    const mode=player.getGameMode();
    if(mode!==GameMode.Survival&&mode!==GameMode.Creative)return;
    event.cancel=true;
    const empty=kind==='rack'?rackState(block).mask===0:arcadeEmpty(block);
    if(!empty){system.run(()=>player.sendMessage(kind==='rack'?'Remove all Graphic Novels before picking up the Magazine Rack.':'Remove the book before picking up the Arcade.'));return;}
    const id=key(dim,pos);if(recovering.has(id))return;recovering.add(id);
    system.run(()=>{
      try {
        const current=dim.getBlock(pos);
        if(!backing(kind,current)||!markers(dim,pos,kind).length||!(kind==='rack'?rackState(current).mask===0:arcadeEmpty(current)))return;
        if(kind==='arcade'&&!upperBlock(dim,pos))return;
        const p=player.location;
        if(player.dimension.id!==dim.id||Math.hypot(p.x-pos.x-.5,p.y-pos.y,p.z-pos.z-.5)>8||player.getGameMode()!==mode)return;
        const original=current.permutation;
        const drop=mode===GameMode.Survival?new ItemStack(itemId,1):undefined;
        current.setType('minecraft:air');
        try {if(drop)dim.spawnItem(drop,center(pos));} catch(error){current.setPermutation(original);throw error;}
        if(kind==='arcade')releaseArcadeUpper(dim,pos);
        for(const entity of markers(dim,pos,kind))entity.remove();
      }catch(error){warnOnce(kind+' pickup',error);}finally{recovering.delete(id);}
    });
  }catch(error){if(marked){event.cancel=true;system.run(()=>player.sendMessage('CinterForge object could not be safely picked up. Native contents are unchanged.'));}warnOnce(kind+' break',error);}
});
world.afterEvents.playerBreakBlock.subscribe(event=>{
  const block=event.block,dim=block.dimension,pos=block.location;
  try {for(const kind of Object.keys(VISUALS)) {
    const found=markers(dim,pos,kind);
    if(kind==='arcade'&&found.length)releaseArcadeUpper(dim,pos);
    for(const entity of found)entity.remove();
  }}
  catch(error){warnOnce('storage marker removal',error);}
});
world.afterEvents.playerLeave.subscribe(event=>pending.delete(event.playerId));
// Native container state is always authoritative after interaction, hopper
// transfer, reload or restart. Never delete a marker merely because its
// chunk is unloaded. No global block scan and no per-tick inventory copying.
system.runInterval(()=>{
  for(const [id,intent] of pending)if(system.currentTick-intent.tick>2)pending.delete(id);
  const loadedCinter=new Set();
  let allDimensionsRead=true;
  for(const dimension of dimensions) {
    let dim;try{dim=world.getDimension(dimension);}catch(_){allDimensionsRead=false;continue;}
    for(const [kind,type] of Object.entries(VISUALS)) {
      let entities;try{entities=dim.getEntities({type});}catch(error){warnOnce(kind,error);continue;}
      const seen=new Set();
      for(const entity of entities)try {
        const pos=backingPosition(entity,kind),block=dim.getBlock(pos);
        if(!block)continue;
        const id=key(dim,pos);
        if(!backing(kind,block)){
          if(kind==='arcade')releaseArcadeUpper(dim,pos);
          entity.remove();continue;
        }
        if(seen.has(id)){entity.remove();continue;}
        seen.add(id);sync(entity,kind,block);
      }catch(error){warnOnce(kind,error);}
    }
    try {
      for(const entity of dim.getEntities({type:'cinter:cinter'})) {
        loadedCinter.add(entity.id);
        try {normalizeCinterBody(entity);}catch(error){warnOnce('Cinter body migration',error);}
        try {restockCinter(entity,dim);}catch(error){warnOnce('Cinter restock',error);}
      }
    }catch(error){allDimensionsRead=false;warnOnce('Cinter enumeration',error);}
  }
  if(allDimensionsRead)for(const id of bodyAttempts.keys())if(!loadedCinter.has(id))bodyAttempts.delete(id);
},20);
console.warn('CINTERFORGE_STORAGE_BRIDGE_READY');
