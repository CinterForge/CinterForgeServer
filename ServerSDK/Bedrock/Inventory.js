// Native inventory primitive. Validate all bindings and before counts, then
// execute Minecraft commands once. Never retry or infer success from an error.
export function inventorySnapshot(player) {
  const container = player.getComponent('minecraft:inventory')?.container;
  if (!container) throw new Error('Native player inventory unavailable');
  const slots=[];
  for(let i=0;i<container.size;i++) {
    const item=container.getItem(i);
    if(item && item.amount>0) slots.push({slot:i,item:item.typeId,count:item.amount});
  }
  return slots;
}
export function inventoryCount(player, type) {
  return inventorySnapshot(player).reduce((count,row)=>count+(row.item===type?row.count:0),0);
}
export function applyInventoryChanges(player, changes, itemTypes) {
  if(!Array.isArray(changes)||changes.length>16) throw new Error('Invalid inventory request');
  for(const row of changes) {
    if(!/^[a-z0-9_]+:[a-z0-9_]+$/.test(row.item)||![row.before,row.after].every(v=>Number.isSafeInteger(v)&&v>=0&&v<=4096)) throw new Error('Invalid native inventory binding: '+JSON.stringify(row));
    if(!itemTypes.get(row.item)) throw new Error('Native item is not registered: '+row.item);
    const actual=inventoryCount(player,row.item);
    if(actual!==row.before) throw new Error(`Native inventory differs from Story: ${row.item}: expected ${row.before}, actual ${actual}`);
  }
  for(const row of [...changes].sort((a,b)=>Number(a.after>=a.before)-Number(b.after>=b.before))) {
    const delta=row.after-row.before;
    if(!delta) continue;
    const command=delta>0?`give @s ${row.item} ${delta}`:`clear @s ${row.item} 0 ${-delta}`;
    try { player.runCommand(command); }
    catch(error) { throw new Error(`Native command failed: ${command}: ${error}`, {cause:error}); }
  }
  for(const row of changes) {
    const actual=inventoryCount(player,row.item);
    if(actual!==row.after) throw new Error(`Native item count not confirmed: ${row.item}: expected ${row.after}, actual ${actual}`);
  }
}
