// Optional Test Grounds pack. No fixtures are generated on normal startup.
import { world, system, ScriptEventSource, ItemStack } from '@minecraft/server';
const TERMINAL='cinter:terminal';
const SIZES=Object.freeze({'1':[1,1],'2':[2,2],'3':[3,3],'4':[4,4],sm:[2,1],med:[3,2],lg:[4,3],xl:[5,4]});
const sizedId=key=>TERMINAL+'_'+key;
const FIXTURE_KEY = 'cinterforge:testgrounds_fixture';
const OAK = 'minecraft:oak_planks';
const GRASS = 'minecraft:grass_block';
const AIR = 'minecraft:air';
function savedFixture() {
  const value = world.getDynamicProperty(FIXTURE_KEY);
  if (value === undefined) return undefined;
  return JSON.parse(value);
}
function spawnLocation() {
  const p = world.getDefaultSpawnLocation();
  return {x:Math.floor(p.x),y:Math.floor(p.y),z:Math.floor(p.z)};
}
function reportTerminalSpawn(event) {
  if (event.sourceType !== ScriptEventSource.Server) return;
  console.warn('CINTERFORGE_TERMINAL_SPAWN:' + JSON.stringify({spawn:spawnLocation()}));
}
function fixtureCells({x,y,z}) {
  const cells = [];
  for (let j=0;j<6;j++) for (let i=-3;i<=3;i++) {
    const trim = j===0 || j===5 || i===-3 || i===3;
    cells.push({x:x+i,y:y+j,z:z-(trim?7:6)});
  }
  return cells;
}
const STOCK_VERSION=1;
const SHOWROOM_VERSION=1;
function stockFixture(inventory) {
  if(inventory?.size!==27) throw new Error('TestGrounds chest is missing or invalid');
  const keys=Object.keys(SIZES), slots=[];
  for(let i=0;i<inventory.size;i++) if(!inventory.getItem(i))slots.push(i);
  if(slots.length<keys.length)throw new Error('Free eight chest slots for the new Terminal sizes; existing contents were preserved.');
  const written=[];
  try {
    keys.forEach((key,i)=> {
      const slot=slots[i]; written.push(slot);
      inventory.setItem(slot,new ItemStack(sizedId(key),64));
      const item=inventory.getItem(slot);
      if(item?.typeId!==sizedId(key)||item.amount!==64)throw new Error('Terminal stack verification failed: '+key);
    });
  } catch(error) {for(const slot of written)inventory.setItem(slot,undefined); throw error;}
}
// Eight freestanding, exactly sized rectangles; no connected backing or frame trim.
function showroom(dim,spawn,y) {
  const occupied=new Set(), result=[], key=p=>`${p.x},${p.y},${p.z}`;
  for(const [size,[w,h]] of Object.entries(SIZES)) {
    let chosen;
    for(const dz of [15,-15,20,-20,12,-12,24,-24]) {
      for(let dx=-22;dx<=22;dx++) {
        const x=spawn.x+dx,z=spawn.z+dz;
        if((dx+w+2)**2+(Math.abs(dz)+3)**2>28**2 || dx*dx+(Math.abs(dz)+3)**2>28**2)continue;
        const reserve=[], cells=[];
        for(let i=-2;i<w+2;i++)for(let j=0;j<=h;j++)for(let k=-1;k<=3;k++)reserve.push({x:x+i,y:y+j,z:z+k});
        if(reserve.some(p=>occupied.has(key(p)) || !dim.getBlock(p)?.isAir))continue;
        if(Array.from({length:w},(_,i)=>({x:x+i,y:y-1,z})).some(p=>dim.getBlock(p)?.typeId!==GRASS))continue;
        for(let i=0;i<w;i++)for(let j=0;j<h;j++)cells.push({x:x+i,y:y+j,z});
        chosen={size,width:w,height:h,origin:{x,y,z},face:'south',cells,reserve};break;
      }
      if(chosen)break;
    }
    if(!chosen)throw new Error('No clear showroom site for '+size+'; existing structures preserved.');
    chosen.reserve.forEach(p=>occupied.add(key(p))); result.push(chosen);
  }
  const added=[];
  try {
    for(const wall of result)for(const p of wall.cells){dim.setBlockType(p,OAK);added.push(p);}
    for(const wall of result)if(wall.cells.some(p=>dim.getBlock(p)?.typeId!==OAK))throw new Error('Showroom wall verification failed');
    return result.map(({cells,reserve,...wall})=>wall);
  } catch(error){for(const p of added.reverse())try{dim.setBlockType(p,AIR);}catch(_){} throw error;}
}
function prepareTerminalWall(event) {
  if (event.sourceType !== ScriptEventSource.Server) return;
  if (String(event.message ?? '').trim() !== 'TestGrounds') throw new Error('Expected TestGrounds');
  const dim = world.getDimension('overworld');
  const spawn = spawnLocation();
  const previous = savedFixture();
  const top = dim.getTopmostBlock({x:spawn.x,z:spawn.z});
  if (!top) throw new Error('TestGrounds spawn surface is not loaded');
  // The saved spawn Y may be a sentinel or stale conversion height. Read the
  // actual terrain, not the metadata height or a fixed absolute coordinate.
  const surfaceY = top.location.y+1;
  const announce = (proof, previouslyPrepared=false) => {
    const result = {...proof,item:TERMINAL,amount:1,stockVersion:STOCK_VERSION,showroomVersion:SHOWROOM_VERSION,stock:Object.keys(SIZES).map(key=>({size:key,width:SIZES[key][0],height:SIZES[key][1],item:sizedId(key),amount:64})),previouslyPrepared};
    world.setDynamicProperty(FIXTURE_KEY,JSON.stringify(result));
    console.warn('CINTERFORGE_TERMINAL_WALL_READY:' + JSON.stringify(result));
  };
  // A completed fixture is player-owned. Never rebuild or refill it.
  if (previous) { announce(previous,true); return; }
  let plan;
  // Deterministic small search near spawn; a flat grass pad and clear front
  // are required. No modification of the circle, torches or existing builds.
  const offsets = [0,-2,2,-4,4];
  for (const dz of offsets) {
    for (const dx of offsets) {
      const x=spawn.x+dx,z=spawn.z+dz,y=surfaceY;
      if (y < -60 || y > 313 || dim.getBlock({x,y:y-1,z})?.typeId!==GRASS) continue;
      const cells=fixtureCells({x,y,z}), chest={x:x+4,y,z:z-5};
      if (cells.some(p=>!dim.getBlock(p)?.isAir || !dim.getBlock({...p,z:p.z+1})?.isAir)) continue;
      if (cells.filter(p=>p.y===y).some(p=>dim.getBlock({...p,y:y-1})?.typeId!==GRASS)) continue;
      if (!dim.getBlock(chest)?.isAir || !dim.getBlock({...chest,y:y+1})?.isAir ||
          dim.getBlock({...chest,y:y-1})?.typeId!==GRASS) continue;
      plan={x,y,z,cells,chest}; break;
    }
    if (plan) break;
  }
  if (!plan) throw new Error('No clear grass wall and chest site near TestGrounds spawn '+JSON.stringify({x:spawn.x,y:surfaceY,z:spawn.z}));
  const {x,y,z,cells,chest}=plan;
  const added=[];
  let chestAdded=false;
  let walls=[];
  try {
    for (const p of cells) { dim.setBlockType(p,OAK); added.push(p); }
    if (cells.some(p=>dim.getBlock(p)?.typeId!==OAK)) throw new Error('Wall verification failed');
    dim.setBlockType(chest,'minecraft:chest'); chestAdded=true;
    const inventory=dim.getBlock(chest)?.getComponent('minecraft:inventory')?.container;
    if (!inventory || inventory.size!==27 || inventory.emptySlotsCount!==inventory.size) throw new Error('Smoke chest inventory unavailable or not empty');
    stockFixture(inventory);
    walls=showroom(dim,spawn,surfaceY);
    announce({layout:2,spawn:{...spawn,y:surfaceY},x,y,z,columns:5,rows:4,face:'south',backingZ:z-6,chest,walls});
  } catch (error) {
    for (const wall of walls) for(let i=0;i<wall.width;i++) for(let j=0;j<wall.height;j++)
      try { dim.setBlockType({x:wall.origin.x+i,y:wall.origin.y+j,z:wall.origin.z},AIR); } catch (_) {}
    if (chestAdded) try {
      const inventory=dim.getBlock(chest)?.getComponent('minecraft:inventory')?.container;
      inventory?.clearAll(); dim.setBlockType(chest,AIR);
    } catch (_) {}
    for (const p of added.reverse()) try { dim.setBlockType(p,AIR); } catch (_) {}
    throw error;
  }
  console.warn('CinterForge Test Grounds: fixture ready.');
}


system.afterEvents.scriptEventReceive.subscribe(event=>{
  if(event.sourceType!==ScriptEventSource.Server) return;
  try {
    if(event.id==='cinter:terminal_spawn') reportTerminalSpawn(event);
    else if(event.id==='cinter:terminal_smoke') prepareTerminalWall(event);
  } catch(error) { console.warn('CINTERFORGE_TERMINAL_WALL_FAILED:'+String(error)); }
});
console.warn('CINTERFORGE_TEST_GROUNDS_READY');
