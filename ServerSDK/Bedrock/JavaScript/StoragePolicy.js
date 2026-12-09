// Pure visual projection of native storage observations; never mutates inventory.
export function rackProjection(mask,direction) {
  if(!Number.isInteger(mask)||mask<0||mask>63||!Number.isInteger(direction)||direction<0||direction>3)
    throw new Error('Missing native Rack occupancy/facing states');
  return {mask,direction};
}
export function collectionProjection(types) {
  if(!Array.isArray(types)||types.length!==27)throw new Error('Native Collection inventory unavailable');
  return Math.min(types.filter(type=>type==='cinter:binder'||type==='cinter:graphic_novel').length,4);
}
export function rackDirection(yaw) {
  return ((Math.round(yaw/90)+2)%4+4)%4;
}
export function isShulker(type) {
  return typeof type==='string' && /^minecraft:(?:[a-z_]+_)?shulker_box$/.test(type);
}
