// Generic Bedrock native scoreboard renderer. The authored SDK supplies
// presentation operations; cf_story remains exclusively engine-owned.
export function createScoreboardRenderer(getScoreboard, system, sidebar, descending) {
  let title='Story', visible=null, rows=new Map(), players=new Map(), rendered=new Map(), scheduled=false, reset=false;
  const id='cf_hud', titleMarker='§r§r';
  let completions=[];
  function render() {
    scheduled=false;
    let failure=null;
    const callbacks=completions;completions=[];
    try {
      const scoreboard=getScoreboard();
      let objective=scoreboard.getObjective(id);
      if(reset) {
        const current=scoreboard.getObjectiveAtDisplaySlot(sidebar)?.objective;
        if(current?.id===id) {
          const fallback=scoreboard.getObjective('cf_story');
          if(fallback) scoreboard.setObjectiveAtDisplaySlot(sidebar,{objective:fallback,sortOrder:descending});
          else scoreboard.clearObjectiveAtDisplaySlot(sidebar);
        }
        if(objective) scoreboard.removeObjective(id);
        objective=undefined; rendered.clear(); reset=false;
      }
      if(visible===null) return;
      if(!objective || objective.displayName!==titleMarker+title) {
        if(objective) scoreboard.removeObjective(id);
        objective=scoreboard.addObjective(id,titleMarker+title); rendered.clear();
      }
      // Bedrock has no independent number format. Put the actual value in
      // the label, and use the native numeric column only for ordering.
      // The matching Essentials resource UI hides that column for our marker.
      const labels=[...rows].sort((a,b)=>a[0]-b[0]).map(([,label])=>label);
      const scores=[...players].sort((a,b)=>b[1]-a[1] || a[0].localeCompare(b[0]));
      for(const [name,score] of scores) labels.push('§r§f'+name+' §r§a'+score);
      const desired=new Map(labels.slice(0,15).map((label,i)=>[label+'§r§'+i.toString(16)+'§r',15-i]));
      for(const label of rendered.keys()) if(!desired.has(label)) objective.removeParticipant(label);
      for(const [label,rank] of desired) if(rendered.get(label)!==rank) objective.setScore(label,rank);
      rendered=desired;
      if(visible) scoreboard.setObjectiveAtDisplaySlot(sidebar,{objective,sortOrder:descending});
      else scoreboard.clearObjectiveAtDisplaySlot(sidebar);
    } catch(error) { failure=error;console.warn('CINTERFORGE_SCOREBOARD_FAILED:'+String(error)); }
    finally {for(const callback of callbacks)callback(failure);}
  }
  function schedule(complete){ if(complete)completions.push(complete); if(!scheduled){scheduled=true;system.run(render);} }
  function resetPresentation(complete){title='Story';visible=null;rows.clear();players.clear();reset=true;schedule(complete);}
  function apply(operation,args,complete){
    switch(operation){
      case 'Show': visible=true; break;
      case 'Hide': visible=false; break;
      case 'Clear': rows.clear();players.clear();break;
      case 'SetTitle': title=args.Text;break;
      case 'SetLine': rows.set(args.Row,args.Text+(args.Value===null?'':' §r  '+args.Value));break;
      case 'RemoveLine': rows.delete(args.Row);break;
      case 'SetPlayerScore': players.set(args.Player,args.Score);break;
      case 'RemovePlayerScore': players.delete(args.Player);break;
      default: throw new Error('Unknown native scoreboard operation');
    }
    schedule(complete);
  }
  return {apply,reset:resetPresentation};
}
