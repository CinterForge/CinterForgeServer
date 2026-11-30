/* Browser-owned IFPlayer session state. The Z-machine VM remains authoritative for story semantics. */
export class CinterIFSession {
    constructor({storyTitle='Interactive Fiction', startup=''} = {}) {
        this.state = {
            story_title:String(storyTitle || 'Interactive Fiction'),
            current_location:'Game Start', current_room:'', inventory:[], visited_rooms:[], seen_objects:[],
            events:[], commands_issued:0, commands_completed:0, story_complete:false, last_command:'', last_response:String(startup || ''),
            room_contents:[], known_exits:[], known_puzzles:[], score_current:null, score_maximum:null, moves:0,
            attempted_actions:0, state_count:1, transition_count:0, rooms_found:0, commands_per_minute:0,
            started_at:Date.now(), last_agent:'Player', last_speaker:'Player', agent_locations:{}
        };
        this._uniqueCommands = new Set();
        if (startup) this._append('Game', 'response', '', startup, true);
    }

    _nextId() { return this.state.events.length ? Math.max(...this.state.events.map(row => Number(row.id || 0)), 0) + 1 : 1; }

    _append(speaker, kind, command, text, rawInterpreter=false, agent='Player') {
        this.state.events.push({id:this._nextId(), agent:String(agent || 'Player'), speaker, kind, command:String(command || ''), text:String(text || ''), ...(kind === 'response' ? {response:String(text || '')} : {}), ...(rawInterpreter ? {raw_interpreter:true} : {})});
        this.state.events = this.state.events.slice(-1000);
    }

    _observeInterpreter(output, observation={}, agent='Player') {
        const text = String(output || '').replace(/\r\n?/g, '\n');
        const priorLocation = String(this.state.current_location || '');
        const room = String(observation.room || '').trim();
        if (room) {
            this.state.current_location = room;
            this.state.current_room = room;
            if (!this.state.visited_rooms.includes(room)) this.state.visited_rooms.push(room);
            const owner=String(agent || 'Player');
            this.state.agent_locations[owner]={room_id:room, room_name:room};
            // Lead controls the same protagonist while Player follows it. Keep both
            // visible actors on the authoritative protagonist location during Lead.
            if (owner !== 'Player') this.state.agent_locations.Player={room_id:room, room_name:room};
        }
        const score = observation.score === null || observation.score === undefined ? NaN : Number(observation.score);
        if (Number.isFinite(score)) this.state.score_current = score;
        const moves = observation.moves === null || observation.moves === undefined ? NaN : Number(observation.moves);
        if (Number.isFinite(moves)) this.state.moves = moves;
        const scoreLine = [...text.matchAll(/scored\s+(-?\d+)\s+out\s+of\s+(?:a\s+possible\s+)?(-?\d+)/gi)].pop();
        if (scoreLine) { this.state.score_current = Number(scoreLine[1]); this.state.score_maximum = Number(scoreLine[2]); }
        const scoreDelta = [...text.matchAll(/score has just gone up by\s+(\w+|\d+)/gi)].pop();
        if (scoreDelta && !Number.isFinite(this.state.score_current)) this.state.score_current = 0;
        if (/would you like to\s+(?:restart|restore)|\*\*\*.*(?:won|escaped|completed)|you have (?:won|escaped)/i.test(text)) this.state.story_complete = true;
        if (room && priorLocation && priorLocation !== 'Game Start' && room !== priorLocation) this.state.transition_count += 1;
        this.state.rooms_found = this.state.visited_rooms.length;
        this.state.state_count = Math.max(1, this.state.commands_completed + 1);
    }

    recordTurn(command, response, {agent='Player', speaker=agent, observation={}} = {}) {
        const value = String(command || '').trim(), output = String(response || ''), owner = String(agent || 'Player');
        this.state.commands_issued += 1;
        this.state.commands_completed += 1;
        this.state.last_command = value;
        this.state.last_response = output;
        this.state.last_agent = owner;
        this.state.last_speaker = String(speaker || owner);
        this._uniqueCommands.add(value.toLocaleLowerCase());
        this.state.attempted_actions = this._uniqueCommands.size;
        const elapsedMinutes = Math.max((Date.now() - this.state.started_at) / 60000, 1 / 60);
        this.state.commands_per_minute = this.state.commands_completed / elapsedMinutes;
        this._append(String(speaker || owner), 'command', value, value, false, owner);
        this._append('Game', 'response', value, output, true, owner);
        this._observeInterpreter(output, observation || {}, owner);
        return this.snapshot();
    }

    snapshot() { return {...this.state, inventory:[...this.state.inventory], visited_rooms:[...this.state.visited_rooms], seen_objects:[...this.state.seen_objects], room_contents:[...this.state.room_contents], known_exits:[...this.state.known_exits], known_puzzles:[...this.state.known_puzzles], events:this.state.events.map(row => ({...row})), agent_locations:Object.fromEntries(Object.entries(this.state.agent_locations||{}).map(([k,v])=>[k,{...v}]))}; }
}

window.CinterIFSession = CinterIFSession;
