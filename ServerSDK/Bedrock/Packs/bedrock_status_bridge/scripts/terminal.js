import { SIZES, dimensions, panelCells, directions, anchoredPanel as resolvePanel } from './TerminalGeometry.js';
// Native Terminal display adapter; reusable event transport is owned by ServerSDK.
import { world, system, ScriptEventSource, ItemStack, CommandPermissionLevel,
  CustomCommandParamType, CustomCommandStatus, InputPermissionCategory } from '@minecraft/server';

// Command registry is available in stable @minecraft/server 2.1.0.
// Native callbacks run in restricted context; inventory changes run next tick.
const TERMINAL = 'cinter:terminal';
const WIDTH = 'cinter:width', HEIGHT = 'cinter:height';
const sizedId = key => TERMINAL+'_'+key;
function itemDimensions(item) {
  if (!item) return undefined;
  if (item.typeId===TERMINAL) return dimensions(item.getDynamicProperty(WIDTH)??5,item.getDynamicProperty(HEIGHT)??4);
  const key=Object.keys(SIZES).find(k=>item.typeId===sizedId(k));
  return key===undefined?undefined:SIZES[key];
}
function matchesItem(item,w,h) {
  const size=itemDimensions(item); return !!size && size[0]===w && size[1]===h;
}
const ok = message => ({status: CustomCommandStatus.Success, message});
const fail = message => ({status: CustomCommandStatus.Failure, message});
function terminalItem(width, height, amount=1) {
  const [w,h] = dimensions(width,height);
  const key=Object.keys(SIZES).find(k=>SIZES[k][0]===w && SIZES[k][1]===h);
  if(key!==undefined) return new ItemStack(sizedId(key),amount);
  if(amount!==1) throw new Error('Legacy custom dimensions cannot stack');
  const item = new ItemStack(TERMINAL,1);
  item.setDynamicProperty(WIDTH,w);
  item.setDynamicProperty(HEIGHT,h);
  item.nameTag = 'CinterForge Terminal';
  item.setLore([`${w} × ${h} tiles (${w*128} × ${h*128} pixels)`]);
  return item;
}
function giveTerminal(origin, width, height) {
  const player = origin.sourceEntity;
  if (player?.typeId !== 'minecraft:player') return fail('Run this command as a player.');
  let size;
  // One dimension means a square. Explicit width/height retains existing rectangular items.
  try {
    const key=String(width??'xl').toLowerCase();
    if(height===undefined && Object.hasOwn(SIZES,key)) size=SIZES[key];
    else if(height!==undefined && /^[1-7]$/.test(key)) size=dimensions(Number(key),height);
    else throw new Error('Choose 1, 2, 3, 4, sm, med, lg or xl.');
  } catch (e) { return fail(String(e.message)); }
  system.run(() => {
    try {
      const inventory = player.getComponent('minecraft:inventory')?.container;
      if (!inventory) throw new Error('Your inventory is unavailable.');
      const remainder = inventory.addItem(terminalItem(...size));
      if (remainder) throw new Error('Could not add Terminal to your inventory.');
      player.sendMessage(`CinterForge Terminal ${size[0]} × ${size[1]} added to your inventory.`);
    } catch (error) { try { player.sendMessage(String(error.message ?? error)); } catch (_) {} }
  });
  return ok('Terminal inventory request accepted.');
}
function hostCommand(name, origin, argument) {
  const player = origin.sourceEntity;
  if (player?.typeId !== 'minecraft:player') return fail('Run this command as a player.');
  if (typeof argument !== 'string' || !argument.trim() || argument !== argument.trim() ||
      argument.length > 160 || argument.startsWith('-') || /[\x00-\x1f\x7f]/.test(argument)) return fail('Supply one game or world name (quote names containing spaces).');
  // Preserve the single existing console transport, but use a structured
  // envelope so player data is never interpreted as a new shell command.
  const sender = String(player.name).slice(0,32);
  system.run(() => console.warn('CINTERFORGE_MC_STATUS:' + JSON.stringify({type:'native-command',sender,name,argument})));
  return ok(`Forwarded ${name} request to CinterForge Terminal.`);
}
system.beforeEvents.startup.subscribe(init => {
  const registry = init.customCommandRegistry;
  const admin = CommandPermissionLevel.Admin;
  registry.registerCommand({name:TERMINAL, description:'Give yourself a CinterForge Terminal: 1, 2, 3, 4, sm, med, lg, xl', permissionLevel:admin,
    cheatsRequired:false, optionalParameters:[{name:'size',type:CustomCommandParamType.String},{name:'height',type:CustomCommandParamType.Integer}]},giveTerminal);
  for (const name of ['play','craftmaster']) {
    registry.registerCommand({name:`cinter:${name}`, description:`Run the existing host ${name} command`,permissionLevel:admin,
      cheatsRequired:false,mandatoryParameters:[{name:name==='play'?'game':'world',type:CustomCommandParamType.String}]},
      (origin,argument)=>hostCommand(name,origin,argument));
  }
  registry.registerCommand({name:'cinter:help',description:'Show CinterForge commands',permissionLevel:CommandPermissionLevel.Any,cheatsRequired:false},()=> {
    // Test uses the actual registered native command from the BDS console.
    system.run(()=>console.warn('CINTERFORGE_NATIVE_COMMAND_HELP_READY'));
    return ok('/cinter:terminal [1|2|3|4|sm|med|lg|xl]; /cinter:play <game>; /cinter:craftmaster <world>; /cinter:help');
  });
  console.warn('CINTERFORGE_NATIVE_COMMANDS_REGISTERED');
});
// A physical terminal is owned by MediaPlayer. The pack owns inventory and
// world geometry, and acknowledges placement only after provider materialization.
const DISPLAY_KEY = 'cinterforge:physical_terminals';
const placements = new Map();
// Converted Java displays are exact world-local placement intents. They are
// registered by the server console, never by players or command blocks.
const convertedTerminals = new Map();
const CONVERTED_KEY='cinterforge:converted_terminal_';
function registerConvertedTerminal(record) {
  const {key,dimension,size,x,y,z,dx,dz}=record;
  if(!/^[0-9a-f]{32}$/.test(key)||!['minecraft:overworld','minecraft:nether','minecraft:the_end'].includes(dimension)||
      !Object.hasOwn(SIZES,size)||![x,y,z,dx,dz].every(Number.isInteger)||Math.abs(dx)+Math.abs(dz)!==1||
      Math.abs(x)>30000000||Math.abs(z)>30000000||y<-64||y>319)throw new Error('Invalid converted Terminal');
  if(world.getDynamicProperty(CONVERTED_KEY+key)===true)return;
  const [width,height]=SIZES[size];
  const cells=panelCells({x,y,z},dx,dz,width,height);
  // A previously mounted screen takes priority over an immutable seed even
  // if the source server stopped between writing the screen and its receipt.
  if(displays().some(d=>d.dimension===dimension&&d.width===width&&d.height===height&&d.dx===dx&&d.dz===dz&&samePos(d.cells[0],cells[0]))) {
    world.setDynamicProperty(CONVERTED_KEY+key,true); return;
  }
  convertedTerminals.set(key,{key,dimension,width,height,dx,dz,cells});
}
function finishConvertedTerminal(key) {
  if(!key)return;
  world.setDynamicProperty(CONVERTED_KEY+key,true);
  convertedTerminals.delete(key);
}
function materializeConvertedTerminal(player,dim,seed) {
  if([...placements.values()].some(q=>q.player.id===player.id||q.convertedKey===seed.key))return;
  let id;
  try {
    const first=seed.cells[0];
    const face=Object.keys(directions).find(k=>directions[k][0]===seed.dx&&directions[k][1]===seed.dz);
    const panel=anchoredPanel(dim,{x:first.x-seed.dx,y:first.y,z:first.z-seed.dz},face,seed.width,seed.height);
    if(!panel.cells.every((p,i)=>samePos(p,seed.cells[i])))throw new Error('Converted Terminal geometry changed');
    const screen=screenId(); id=screen.slice(7);
    const old=player.location,rotation=player.getRotation();
    placements.set(id,{player,old,rotation,panel,dim,screen,consume:false,convertedKey:seed.key});
    const p=panel.cells[Math.floor(seed.width/2)];
    player.teleport({x:p.x+.5,y:p.y+.05,z:p.z+.5},{dimension:dim,rotation:{x:0,y:panel.yaw}});
    console.warn('CINTERFORGE_TERMINAL_CONVERTED_REQUEST:'+seed.key);
    providerEvent(dim,'place',mountPayload(id,screen,panel,player));
    system.runTimeout(()=>finishPlacement(id,false,'Timed out waiting for native frame mounting'),200);
  } catch(error) {
    if(id&&placements.has(id))finishPlacement(id,false,String(error));
    else player.sendMessage(String(error.message??error));
  }
}
const FOCUS_KEY='cinterforge:terminal_focus';
const focused=new Map();
const mapScreens=new Set();
function endFocus(player) {
  focused.delete(player.id);
  const old=player.getDynamicProperty(FOCUS_KEY);
  if(old===undefined)return;
  try { player.camera.clear(); } finally {
    player.inputPermissions.setPermissionCategory(InputPermissionCategory.Movement,old===true);
    player.setDynamicProperty(FOCUS_KEY,undefined);
    focused.delete(player.id);
  }
}
function closeFocus(player,record) {
  try {providerEvent(player.dimension,'close',{player:player.name,screen:record.screen});}
  finally {endFocus(player);}
}
function renewFocus(player,screen) {
  const old=focused.get(player.id);
  if(!old || old.screen!==screen)return;
  const record={...old,token:screenId()};focused.set(player.id,record);
  system.runTimeout(()=>{if(focused.get(player.id)===record)closeFocus(player,record);},2400);
}
function focusDisplay(player,display) {
  const previous=focused.get(player.id);
  if(previous) {closeFocus(player,previous);return;}
  if(!panelOccupied(player.dimension,display)) {
    player.sendMessage("Terminal frames are not all filled; display interaction is unavailable.");return;
  }
  if([...focused.values()].some(v=>v.screen===display.screen)) {
    player.sendMessage('Terminal is already in use.');return;
  }
  // The physical display and chat lease do not change the player's camera or position.
  focused.set(player.id,display);renewFocus(player,display.screen);
  try {
    providerEvent(player.dimension,'open',{player:player.name,screen:display.screen,...(display.arcade?{arcade:display.arcade}:{})});
  } catch(error) {endFocus(player);player.sendMessage(String(error.message??error));}
}
// Native local observation, not host position polling. Other players can watch.
system.runInterval(()=>{
  for(const player of world.getAllPlayers()) {
    const record=focused.get(player.id);if(!record)continue;
    const p=player.location;
    if(player.dimension.id!==record.dimension || !record.cells.some(c=>Math.hypot(p.x-c.x-.5,p.y-c.y-.5,p.z-c.z-.5)<=6))closeFocus(player,record);
  }
},10);
function displays() { return JSON.parse(world.getDynamicProperty(DISPLAY_KEY) ?? '[]'); }
function saveDisplays(records) { world.setDynamicProperty(DISPLAY_KEY,JSON.stringify(records)); }
function providerEvent(dim,id,payload) {
  dim.runCommand(`scriptevent cinter:terminal_${id}_provider ${JSON.stringify(payload)}`);
}
function samePos(a,b) { return a.x===b.x && a.y===b.y && a.z===b.z; }
// Stable block state can prove occupancy, not the underlying map ID.
// The provider's inventory-delivery acknowledgement is not physical proof.
function frameState(dim,p,display) {
  const b=dim.getBlock(p);
  const expected=display.dx===1?5:display.dx===-1?4:display.dz===1?3:2;
  if(b?.typeId!=='minecraft:frame' || b.permutation.getState('facing_direction')!==expected) return 'missing';
  return b.permutation.getState('item_frame_map_bit')===true?'occupied':'empty';
}
function panelOccupied(dim,display) {
  try {return display.cells.length===display.width*display.height && display.cells.every(p=>frameState(dim,p,display)==='occupied');}
  catch(_) {return false;}
}
function tileStates(dim,display) {
  // Native provider orders tiles top-left first; our cells start bottom-left.
  return Array.from({length:display.width*display.height},(_,i)=> {
    const row=Math.floor(i/display.width),col=i%display.width;
    return frameState(dim,display.cells[(display.height-1-row)*display.width+col],display);
  });
}
function mountPayload(id,screen,panel,player,extra={}) {
  return {id,screen,width:panel.width,height:panel.height,player:player.name,
    origin:panel.cells[0],dx:panel.dx,dz:panel.dz,...extra};
}
// Repair the registered display in place, never allocate a new screen. Only
// its original frames or air may be replaced, and all backing must survive.
function repairablePanel(dim,display) {
  if(display.cells.length!==display.width*display.height)throw new Error('Invalid registered Terminal geometry');
  for(const p of display.cells) {
    const backing=dim.getBlock({x:p.x-display.dx,y:p.y,z:p.z-display.dz});
    if(!backing || backing.isAir || backing.isLiquid)throw new Error('Restore the Terminal backing wall before repairing');
    const b=dim.getBlock(p);
    if(!b || (!b.isAir && frameState(dim,p,display)==='missing'))throw new Error('Clear obstructions from the original Terminal rectangle before repairing');
  }
}
function repairDisplay(player,dim,display) {
  if([...placements.values()].some(q=>q.player.id===player.id || q.screen===display.screen))return;
  let id;
  try {
    repairablePanel(dim,display);
    id=screenId().slice(7);
    placements.set(id,{player,panel:display,dim,screen:display.screen,relabel:true});
    providerEvent(dim,'relabel',mountPayload(id,display.screen,display,player));
    system.runTimeout(()=>finishRepair(id,false,'Timed out waiting for Terminal repair'),200);
  } catch(error) {
    if(id)placements.delete(id);
    player.sendMessage(String(error.message??error));
  }
}
function finishRepair(id,ok,reason,screen) {
  const q=placements.get(id);
  if(!q?.relabel)return;
  placements.delete(id);
  try {
    if(!ok || screen!==q.screen || !panelOccupied(q.dim,q.panel))throw new Error(reason||'Terminal repair not verified');
    saveDisplays(displays().map(d=>d.screen===screen?{...d,cleanLabels:true}:d));
    q.player.sendMessage('CinterForge Terminal repaired. Click to enter commands.');
    console.warn('CINTERFORGE_TERMINAL_REPAIR_READY:'+screen);
  } catch(error) {
    console.warn('CINTERFORGE_TERMINAL_REPAIR_FAILED:'+String(error));
    q.player.sendMessage(String(error.message??error));
    // A label refresh is optional if the old display is already complete.
    if(panelOccupied(q.dim,q.panel))focusDisplay(q.player,q.panel);
  }
}
function requestRemoval(player,dim,display) {
  if(display.pending || [...placements.values()].some(q=>q.player.id===player.id || q.screen===display.screen))throw new Error('Finish the pending Terminal operation first.');
  repairablePanel(dim,display);
  const inventory=player.getComponent('minecraft:inventory')?.container;
  if(!inventory)throw new Error('Inventory unavailable');
  const item=terminalItem(display.width,display.height);
  // Reserve a place for the returned item before dismantling.
  let returnSlot=-1;
  for(let i=0;i<inventory.size;i++) {
    const existing=inventory.getItem(i);
    if(!existing || (existing.typeId===item.typeId && item.typeId!==TERMINAL && existing.amount<64)) {returnSlot=i;break;}
  }
  if(returnSlot<0)throw new Error('Free an inventory slot before removing the Terminal.');
  if(focused.has(player.id)){providerEvent(dim,'close',{player:player.name,screen:display.screen});endFocus(player);}
  const id=screenId().slice(7);
  placements.set(id,{player,dim,panel:display,screen:display.screen,remove:true,returnSlot});
  providerEvent(dim,'remove',mountPayload(id,display.screen,display,player));
  system.runTimeout(()=>finishRemoval(id,false,'Timed out waiting for provider removal',display.screen),200);
}
function finishRemoval(id,ok,reason,screen) {
  const q=placements.get(id); if(!q?.remove)return;
  placements.delete(id);
  try {
    if(!ok || screen!==q.screen)throw new Error(reason||'Provider did not remove Terminal');
    for(const p of q.panel.cells)if(frameState(q.dim,p,q.panel)!=='missing')q.dim.setBlockType(p,AIR);
    if(q.panel.cells.some(p=>q.dim.getBlock(p)?.typeId==='minecraft:frame'))throw new Error('Provider left frames behind; inspect the log.');
    // Provider deleted the old screen. Never overwrite another inventory item.
    const inventory=q.player.getComponent('minecraft:inventory')?.container;
    const remainder=inventory.addItem(terminalItem(q.panel.width,q.panel.height));
    if(remainder)q.dim.spawnItem(remainder,q.player.location);
    saveDisplays(displays().filter(d=>d.screen!==screen));
    q.player.sendMessage('Terminal removed and returned. Adjust the backing size if needed, then click the new bottom-left block.');
    console.warn('CINTERFORGE_TERMINAL_REMOVED:'+screen);
  } catch(error){q.player.sendMessage(String(error.message??error));console.warn('CINTERFORGE_TERMINAL_REMOVE_FAILED:'+String(error));}
}
function recoverDisplay(player,dim,display,slot) {
  if(display.arcade){
    if(!panelOccupied(dim,display)){player.sendMessage('Arcade screen frame is missing; inspect the cabinet before reopening.');return;}
    focusDisplay(player,display);return;
  }
  if([...placements.values()].some(q=>q.player.id===player.id || q.screen===display.screen))return;
  let id;
  try {
    const held=player.getComponent('minecraft:inventory')?.container?.getItem(slot);
    if(!display.pending && player.isSneaking && itemDimensions(held)) {requestRemoval(player,dim,display);return;}
    const states=tileStates(dim,display);
    if(!display.pending && (states.some(state=>state!=='occupied') || player.isSneaking)) {
      if(focused.has(player.id)){focusDisplay(player,display);return;}
      repairDisplay(player,dim,display);return;
    }
    if(states.includes('missing'))throw new Error('Terminal backing frames are missing or changed');
    const empty=states.flatMap((state,i)=>state==='empty'?[i]:[]);
    if(display.pending) {
      const item=player.getComponent('minecraft:inventory')?.container?.getItem(slot);
      if(!matchesItem(item,display.width,display.height))
        throw new Error('Hold the retained Terminal item and click its frames to complete installation');
    }
    if(!empty.length) {
      if(display.pending)throw new Error('Terminal is awaiting a verified inventory acknowledgement; inspect server log');
      focusDisplay(player,display); return;
    }
    id=screenId().slice(7);
    placements.set(id,{player,slot,panel:display,dim,screen:display.screen,recover:true,consume:display.pending===true});
    console.warn('CINTERFORGE_TERMINAL_RECOVERY_REQUEST:'+display.screen+' remaining='+empty.length);
    providerEvent(dim,'recover',mountPayload(id,display.screen,display,player,{empty}));
    system.runTimeout(()=>finishPlacement(id,false,'Timed out waiting for native frame mounting'),200);
  } catch(error) {
    if(id && placements.has(id))finishPlacement(id,false,String(error));
    else player.sendMessage(String(error.message??error));
  }
}

function mountStructure(data) {
  const q=placements.get(data.id);
  if(!q || q.screen!==data.screen)return;
  const {panel,dim}=q;
  let started=false;
  const reply=(ok,reason,mounted=[])=>providerEvent(dim,'mount_ack',{id:data.id,screen:data.screen,ok,reason,mounted});
  try {
    if(!/^cinterforge_terminal:panel[0-9]{3}$/.test(data.structure))throw new Error('Unrecognized structure slot');
    const before=tileStates(dim,panel);
    if(q.relabel)repairablePanel(dim,panel);
    const empty=q.relabel?Array.from({length:panel.width*panel.height},(_,i)=>i):before.flatMap((state,i)=>state==='empty'?[i]:[]);
    if((!q.relabel && before.includes('missing')) || !Array.isArray(data.indices) || JSON.stringify(empty)!==JSON.stringify(data.indices))
      throw new Error('Target frames changed before mounting');
    const low={},size={};
    for(const k of ['x','y','z']) {
      low[k]=Math.min(...panel.cells.map(p=>p[k]));
      size[k]=Math.max(...panel.cells.map(p=>p[k]))-low[k]+1;
      if(low[k]!==data.low[k] || size[k]!==data.size[k])throw new Error('Mismatched mount geometry');
    }
    const structure=world.structureManager.get(data.structure);
    if(!structure || ['x','y','z'].some(k=>structure.size[k]!==size[k]))throw new Error('Server did not resolve the generated map structure');
    // Verify the native loader sees frame states rather than its startup placeholder.
    const facing=panel.dx===1?5:panel.dx===-1?4:panel.dz===1?3:2;
    for(const i of empty) {
      const row=Math.floor(i/panel.width),col=i%panel.width;
      const p=panel.cells[(panel.height-1-row)*panel.width+col];
      const b=structure.getBlockPermutation({x:p.x-low.x,y:p.y-low.y,z:p.z-low.z});
      if(b?.type?.id!=='minecraft:frame' || b.getState('facing_direction')!==facing || b.getState('item_frame_map_bit')!==true)
        throw new Error('Generated frame structure does not match target');
    }
    started=true;
    world.structureManager.place(structure,dim,low,{includeEntities:false});
    // The actual blocks, not the structure data or provider's backend, prove placement.
    system.runTimeout(()=> {
      try {
        const after=tileStates(dim,panel),mounted=empty.filter(i=>after[i]==='occupied');
        reply(after.every(s=>s==='occupied') && mounted.length===empty.length,
          mounted.length===empty.length?'':'Native structure load did not fill every frame',mounted);
      } catch(error) {reply(false,String(error));}
    },1);
  } catch(error) {
    const mounted=started?data.indices.filter(i=>tileStates(dim,panel)[i]==='occupied'):[];
    reply(false,String(error),mounted);
  }
}

// Translate native stable block observations into the SDK geometry contract.
function anchoredPanel(dim,hit,face,w,h) {
  return resolvePanel(hit,face,w,h,(p,dx,dz)=>{
    const backing=dim.getBlock(p),front=dim.getBlock({x:p.x+dx,y:p.y,z:p.z+dz});
    return {position:p,backing:backing?.typeId??'unloaded',front:front?.typeId??'unloaded',
      valid:!!backing && backing.isAir===false && backing.isLiquid===false && front?.isAir===true};
  });
}
function screenId() {
  return 'cinter_'+Array.from({length:32},()=>Math.floor(Math.random()*16).toString(16)).join('');
}
function finishPlacement(id,ok,reason,screen) {
  const request=placements.get(id);
  if(!request) return;
  placements.delete(id);
  const {player,slot,old,rotation,panel,dim}=request;
  const record={screen:request.screen,dimension:dim.id,cells:panel.cells,dx:panel.dx,dz:panel.dz,width:panel.width,height:panel.height,cleanLabels:true,...(request.arcade?{arcade:request.arcade}:{})};
  try {
    if(old)player.teleport(old,{dimension:dim,rotation});
    if(!ok) throw new Error(reason || 'Display materialization failed');
    if(screen!==request.screen) throw new Error('Mismatched display acknowledgement');
    if(!panelOccupied(dim,panel)) throw new Error('Provider did not fill all Terminal frames; placement not completed');
    if(request.consume) {
      const inventory=player.getComponent('minecraft:inventory')?.container;
      const item=inventory?.getItem(slot);
      if(!matchesItem(item,panel.width,panel.height))
        throw new Error('Terminal item moved during placement');
      if(item.amount===1) inventory.setItem(slot,undefined);
      else {item.amount--;inventory.setItem(slot,item);}
    }
    saveDisplays([...displays().filter(d=>d.screen!==screen),record]);
    finishConvertedTerminal(request.convertedKey);
    if(request.arcade)focusDisplay(player,record);
    else player.sendMessage('CinterForge Terminal installed. Click the screen to enter commands.');
    console.warn('CINTERFORGE_TERMINAL_PLACEMENT_READY:'+screen);
  } catch(error) {
    // Keep exact locations of provider-created frames for an automatic retry.
    // An old registered screen never owes another Terminal item.
    try {
      if(tileStates(dim,panel).every(s=>s!=='missing')) {
        saveDisplays([...displays().filter(d=>d.screen!==request.screen),{...record,pending:request.consume===true}]);
        finishConvertedTerminal(request.convertedKey);
      }
    } catch(_) {}
    console.warn('CINTERFORGE_TERMINAL_PLACEMENT_FAILED:'+JSON.stringify({id,screen:request.screen,reason:String(error)}));
    try {player.sendMessage(String(error.message ?? error)+'; see server log.');} catch(_) {}
  }
}
world.beforeEvents.playerInteractWithBlock.subscribe(event=> {
  if(event.cancel)return;
  const player=event.player, dim=event.block.dimension, hit=event.block.location;
  const face=String(event.blockFace).toLowerCase();
  const display=displays().find(d=>d.dimension===dim.id && d.cells.some(p=>samePos(p,hit) ||
    (directions[face]?.[0]===d.dx && directions[face]?.[1]===d.dz && samePos({x:p.x-d.dx,y:p.y,z:p.z-d.dz},hit))));
  if(display) {
    event.cancel=true;
    if(event.isFirstEvent) {
      const slot=player.selectedSlotIndex;
      if(mapScreens.has(display.screen) && !player.isSneaking && !display.pending) {
        const local=event.faceLocation;
        const cell=display.cells.findIndex(p=>samePos(p,hit)||samePos({x:p.x-display.dx,y:p.y,z:p.z-display.dz},hit));
        // Cells are registered bottom-left first. Project the native face hit
        // onto the same right/up axes used by the physical map tiles.
        const frac=local && (display.dz===1?local.x:display.dz===-1?1-local.x:display.dx===-1?local.z:1-local.z);
        const pixel=v=>Math.max(0,Math.min(127,Math.floor(v*128)));
        const point=local?[cell%display.width*128+pixel(frac),(display.height-1-Math.floor(cell/display.width))*128+pixel(1-local.y)]:null;
        system.run(()=>{
          if(!panelOccupied(dim,display)) {recoverDisplay(player,dim,display,slot);return;}
          if(cell>=0 && point && point.every(Number.isFinite))providerEvent(dim,'map_click',{player:player.name,screen:display.screen,point});
        });
      } else system.run(()=>recoverDisplay(player,dim,display,slot));
    }
    return;
  }
  const seed=[...convertedTerminals.values()].find(d=>d.dimension===dim.id &&
    directions[face]?.[0]===d.dx && directions[face]?.[1]===d.dz &&
    d.cells.some(p=>samePos({x:p.x-d.dx,y:p.y,z:p.z-d.dz},hit)));
  if(seed) {
    event.cancel=true;
    if(event.isFirstEvent)system.run(()=>materializeConvertedTerminal(player,dim,seed));
    return;
  }
  const chosen=itemDimensions(event.itemStack);
  if(!chosen)return;
  event.cancel=true;
  if(!event.isFirstEvent || [...placements.values()].some(q=>q.player.id===player.id)) return;
  const slot=player.selectedSlotIndex;
  const [width,height]=chosen;
  system.run(()=> {
    let id;
    try {
      const [w,h]=dimensions(width,height);
      const panel=anchoredPanel(dim,hit,face,w,h);
      const screen=screenId(); id=screen.slice(7);
      const old=player.location,rotation=player.getRotation();
      const inventory=player.getComponent('minecraft:inventory')?.container;
      if(!matchesItem(inventory?.getItem(slot),w,h)) throw new Error('Hold the selected Terminal item to place it');
      placements.set(id,{player,slot,old,rotation,panel,dim,screen,consume:true});
      const p=panel.cells[Math.floor(w/2)];
      player.teleport({x:p.x+.5,y:p.y+.05,z:p.z+.5},{dimension:dim,rotation:{x:0,y:panel.yaw}});
      console.warn('CINTERFORGE_TERMINAL_PLACEMENT_REQUEST:'+JSON.stringify({id,screen,width:w,height:h,player:player.name,origin:panel.origin}));
      providerEvent(dim,'place',mountPayload(id,screen,panel,player));
      system.runTimeout(()=>finishPlacement(id,false,'Timed out waiting for native frame mounting'),200);
    } catch(error) {
      if(id && placements.has(id)) finishPlacement(id,false,String(error));
      else {
        console.warn('CINTERFORGE_TERMINAL_PLACEMENT_FAILED:'+JSON.stringify({player:player.name,dimension:dim.id,hit,face,width,height,reason:String(error)}));
        player.sendMessage(String(error.message??error));
      }
    }
  });
});
// The physical provider persists its screens. Refresh the greeting after a
// world is entered, without rebuilding any frames or replacing player data.
world.afterEvents.playerSpawn.subscribe(event=> {
  if(!event.initialSpawn)return;
  try {endFocus(event.player);}catch(error){console.warn('CINTERFORGE_TERMINAL_FOCUS_FAILED:'+String(error));}
  system.runTimeout(()=> {
    for(const display of displays()) if(!display.arcade && !display.pending && display.dimension===event.player.dimension.id && panelOccupied(event.player.dimension,display))
      providerEvent(event.player.dimension,'restore',{screen:display.screen});
  },40);
});

world.afterEvents.playerLeave.subscribe(event=>focused.delete(event.playerId));


// The authored cabinet has one native map tile on its front upper face.
// Reuse the verified mount transaction; the first mount is an operator action.
function openStoryArcade(player,row) {
  const dim=player.dimension;
  if(dim.id!=='minecraft:overworld'||!Array.isArray(row.position)||row.position.length!==3||!row.position.every(Number.isSafeInteger)||!Object.hasOwn(directions,row.facing)||! /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$/.test(row.id))throw new Error('Invalid Arcade screen binding');
  const [x,y,z]=row.position,[dx,dz]=directions[row.facing];
  if(dim.getBlock({x,y,z})?.typeId!=='minecraft:lectern'||dim.getBlock({x,y:y+1,z})?.typeId!=='cinter:cinterforge_upper')throw new Error('Arcade cabinet backing is missing');
  const front={x:x+dx,y:y+1,z:z+dz};
  const existing=displays().find(d=>d.arcade===row.id&&d.dimension===dim.id&&d.cells.length===1&&samePos(d.cells[0],front)&&d.dx===dx&&d.dz===dz);
  if(existing){recoverDisplay(player,dim,existing,player.selectedSlotIndex);return;}
  if([...placements.values()].some(q=>q.player.id===player.id||q.arcade===row.id))throw new Error('Arcade screen mounting already in progress');
  const panel=anchoredPanel(dim,{x,y:y+1,z},row.facing,1,1);
  const screen=screenId(),id=screen.slice(7);
  // MediaPlayer's materialize command discovers the wall from the operator's
  // feet row and facing, not from our registered panel coordinates. Position
  // only for this first installation, exactly like converted Terminal mounts.
  // finishPlacement restores the original position/rotation before focus opens.
  // Ordinary clicks on the installed Arcade never reposition the player.
  const old={...player.location},rotation={...player.getRotation()};
  placements.set(id,{player,old,rotation,panel,dim,screen,consume:false,arcade:row.id});
  try {
    const p=panel.cells[0];
    player.teleport({x:p.x+.5,y:p.y+.05,z:p.z+.5},{dimension:dim,rotation:{x:0,y:panel.yaw}});
    console.warn('CINTERFORGE_ARCADE_MOUNT_REQUEST:'+JSON.stringify({id,screen,width:panel.width,height:panel.height,origin:p,facing:row.facing}));
    providerEvent(dim,'place',mountPayload(id,screen,panel,player));
    system.runTimeout(()=>finishPlacement(id,false,'Timed out waiting for native Arcade screen mounting'),200);
  } catch(error){finishPlacement(id,false,String(error));}
}

export function dispatchTerminalEvent(event) {
  if (event.id === TERMINAL || event.id.startsWith('cinter:terminal_')) {
    if(event.id==='cinter:terminal_arcade_open' && event.sourceType===ScriptEventSource.Server) {
      try {const r=JSON.parse(event.message),p=world.getAllPlayers().find(p=>p.name===r.player);if(!p)throw new Error('Arcade player left');openStoryArcade(p,r.row);}
      catch(error){console.error('CINTERFORGE_ARCADE_MOUNT_FAILED:'+String(error));const r=JSON.parse(event.message);world.getAllPlayers().find(p=>p.name===r.player)?.sendMessage(String(error));}
    } else if (event.id === 'cinter:terminal_import' && event.sourceType === ScriptEventSource.Server) {
      try {const r=JSON.parse(event.message);registerConvertedTerminal(r);console.warn('CINTERFORGE_TERMINAL_IMPORT_READY:'+r.key);}
      catch(error){console.warn('CINTERFORGE_TERMINAL_IMPORT_FAILED:'+String(error));}
    } else if (event.id === 'cinter:terminal_mount_probe' && event.sourceType === ScriptEventSource.Server) {
      try {
        const r=JSON.parse(event.message);
        const probe=world.structureManager.get('cinterforge_terminal:probe');
        const ok=probe?.size?.x===2 && probe.size.y===1 && probe.size.z===1;
        providerEvent(world.getDimension('overworld'),'mount_probe_ack',{token:r.token,ok});
      } catch(error) {console.warn('CINTERFORGE_TERMINAL_MOUNT_PROBE_FAILED:'+String(error));}
    } else if (event.id === 'cinter:terminal_mount_load' && event.sourceType === ScriptEventSource.Server) {
      try {mountStructure(JSON.parse(event.message));}
      catch(error) {console.warn('CINTERFORGE_TERMINAL_MOUNT_FAILED:'+String(error));}
    } else if (event.id === 'cinter:terminal_map_mode' && event.sourceType === ScriptEventSource.Server) {
      try {const r=JSON.parse(event.message);if(/^cinter_[0-9a-f]{32}$/.test(r.screen)){if(r.active===true)mapScreens.add(r.screen);else mapScreens.delete(r.screen);}}catch(error){console.warn('CINTERFORGE_TERMINAL_MAP_MODE_FAILED:'+String(error));}
    } else if (event.id === 'cinter:terminal_focus_keepalive' && event.sourceType === ScriptEventSource.Server) {
      try {const r=JSON.parse(event.message);const player=world.getAllPlayers().find(p=>p.name===r.player);if(player && focused.has(player.id))renewFocus(player,r.screen);}catch(error){console.warn('CINTERFORGE_TERMINAL_FOCUS_FAILED:'+String(error));}
    } else if (event.id === 'cinter:terminal_focus_end' && event.sourceType === ScriptEventSource.Server) {
      try {const r=JSON.parse(event.message);const player=world.getAllPlayers().find(p=>p.name===r.player);if(player){endFocus(player);focused.delete(player.id);}}catch(error){console.warn('CINTERFORGE_TERMINAL_FOCUS_FAILED:'+String(error));}
    } else if (event.id === 'cinter:terminal_remove_result' && event.sourceType === ScriptEventSource.Server) {
      try {const r=JSON.parse(event.message);finishRemoval(r.id,r.ok,r.reason,r.screen);}
      catch(error){console.warn('CINTERFORGE_TERMINAL_REMOVE_FAILED:'+String(error));}
    } else if (event.id === 'cinter:terminal_relabel_result' && event.sourceType === ScriptEventSource.Server) {
      try {const r=JSON.parse(event.message);finishRepair(r.id,r.ok,r.reason,r.screen);}
      catch(error) {console.warn('CINTERFORGE_TERMINAL_REPAIR_FAILED:'+String(error));}
    } else if (event.id === 'cinter:terminal_display_result' && event.sourceType === ScriptEventSource.Server) {
      try { const r=JSON.parse(event.message); finishPlacement(r.id,r.ok,r.reason,r.screen); }
      catch(error) { console.warn('CINTERFORGE_TERMINAL_PLACEMENT_FAILED:'+String(error)); }

    }
    return true;
  }
  return false;
}
