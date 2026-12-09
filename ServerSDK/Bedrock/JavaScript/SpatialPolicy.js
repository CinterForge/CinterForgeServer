// Inclusive block-coordinate Place resolution; no Minecraft imports or host I/O.
export function placeAt(position,dimension,volumes,fallback) {
  if(!['overworld','minecraft:overworld'].includes(dimension))return null;
  const point=[position.x,position.y,position.z].map(Math.floor);
  const matches=volumes.filter(row=>point.every((n,i)=>row.min[i]<=n&&n<=row.max[i]));
  return matches.length===1?matches[0].id:matches.length===0?fallback:null;
}
// Native callers own identity and lifecycle; return only semantic transitions.
export function placeTransitions(known,old,next) {
  const events=[];
  if(!known)events.push({type:'player_join'});
  if(old!==next) {
    if(old)events.push({type:'place_exit',place:old});
    if(next)events.push({type:'place_enter',place:next});
  }
  return events;
}
