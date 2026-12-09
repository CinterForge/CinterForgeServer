// Generic native lifecycle/interaction observation. Application code owns routing.
export function installObservations(world,system,handlers) {
  system.runInterval(()=>{
    if(!handlers.enabled())return;
    for(const player of world.getAllPlayers()) {
      try {handlers.sample(player);} catch(error) {handlers.error(error);}
    }
  },10);
  world.afterEvents.playerSpawn.subscribe(event=>{if(event.initialSpawn)handlers.spawn(event.player);});
  world.afterEvents.playerLeave.subscribe(event=>handlers.leave(event.playerId,event.playerName));
  world.afterEvents.playerInteractWithEntity.subscribe(event=>handlers.entity(event.player,event.target));
  world.afterEvents.playerInteractWithBlock.subscribe(event=>{
    const block=event.block;
    handlers.block(event.player,{block:block.typeId,position:[block.location.x,block.location.y,block.location.z],dimension:block.dimension.id});
  });
  world.afterEvents.playerInventoryItemChange.subscribe(event=>{
    const stack=event.itemStack;
    handlers.inventory(event.player,{item:stack?.typeId??null,count:stack?.amount??0,slot:event.slot??null});
  });
  world.afterEvents.playerDimensionChange.subscribe(event=>handlers.dimension(event.player,{from:event.fromDimension?.id??null,to:event.toDimension?.id??null}));
}
