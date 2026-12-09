// Read a bounded snapshot; disconnected players may disappear during sampling.
// The caller owns authorization, request correlation and transport.
export function playerPositions(world) {
  const rows = [];
  for (const player of world.getAllPlayers().slice(0, 200)) {
    try {
      const {x,y,z} = player.location;
      rows.push({name:player.name,dimension:player.dimension.id,x,y,z,yaw:player.getRotation().y});
    } catch (_) { /* Player disconnected during the sample. */ }
  }
  return rows;
}
