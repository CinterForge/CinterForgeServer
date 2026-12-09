// Portable display dimensions and placement geometry. Native observations are supplied by the adapter.
export const SIZES = Object.freeze({ '1':[1,1], '2':[2,2], '3':[3,3], '4':[4,4], sm:[2,1], med:[3,2], lg:[4,3], xl:[5,4] });
const MAX_WIDTH = 7, MAX_HEIGHT = 4; // physical MediaPlayer limit, not logical SDK limit
export function dimensions(width = 5, height = 4) {
  if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || width > MAX_WIDTH || height < 1 || height > MAX_HEIGHT) {
    throw new Error('Terminal dimensions must be 1–7 tiles wide and 1–4 tiles high.');
  }
  return [width, height];
}
export const directions = {south:[0,1,180],north:[0,-1,0],east:[1,0,90],west:[-1,0,-90]};
export function panelCells(origin,dx,dz,w,h) {
  const cells=[];
  for(let y=0;y<h;y++) for(let x=0;x<w;x++)
    cells.push({x:origin.x+x*dz,y:origin.y+y,z:origin.z-x*dx});
  return cells;
}
export function anchoredPanel(hit,face,w,h,inspectCell) {
  const normal=directions[face.toLowerCase()];
  if(!normal) throw new Error('Place the Terminal against a vertical wall.');
  const [dx,dz,yaw]=normal;
  // The clicked backing block is always the player's bottom-left corner.
  // MediaPlayer discovers the exposed backing from the player's feet row,
  // so reject ambiguous larger rectangles rather than moving the anchor.
  const origin={x:hit.x,y:hit.y,z:hit.z};
  const cells=panelCells(origin,dx,dz,w,h);
  // Block.isSolid is pre-release, not part of our stable 2.1.0 contract.
  // Check stable block properties here; MediaPlayer performs the definitive
  // native backing/physical-screen validation before inventory consumption.
  const inspect=p=>inspectCell(p,dx,dz);
  const clearBacking=p=>inspect(p).valid;
  for(const p of cells) {
    const cell=inspect(p);
    if(!cell.valid) throw new Error(`Invalid backing at ${p.x},${p.y},${p.z}: ${cell.backing}; front: ${cell.front}. Click the bottom-left backing block of a clear ${w} × ${h} vertical wall.`);
  }
  for(let j=0;j<h;j++) {
    if(clearBacking({x:origin.x-dz,y:origin.y+j,z:origin.z+dx}) ||
       clearBacking({x:origin.x+w*dz,y:origin.y+j,z:origin.z-w*dx}))
      throw new Error(`MediaPlayer requires an exposed backing exactly ${w} blocks wide. Click its bottom-left block.`);
  }
  for(let i=0;i<w;i++) if(clearBacking({x:origin.x+i*dz,y:origin.y+h,z:origin.z-i*dx}))
    throw new Error(`MediaPlayer requires an exposed backing exactly ${h} blocks high above the clicked row.`);
  return {origin,dx,dz,yaw,width:w,height:h,cells:cells.map(p=>({x:p.x+dx,y:p.y,z:p.z+dz}))};
}
