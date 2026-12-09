// CinterForge Essentials composition root. Native application adapters are
// registered here; generic transport is installed from the sealed ServerSDK.
import './storage.js';
import { world, system, ScriptEventSource } from '@minecraft/server';
import { dispatchNpcEvent } from './npc_ui.js';
import { dispatchTerminalEvent } from './terminal.js';
import { installEvents } from './Events.js';
import { playerPositions } from './PlayerPositions.js';

function atlasPositions(event) {
  if (event.id !== 'cinter:atlas_positions') return false;
  // Reserve even unauthorized requests: never forward them as shell commands.
  if (event.sourceType === ScriptEventSource.Server && /^[a-f0-9]{32}$/.test(event.message)) {
    const token = event.message;
    for (const row of playerPositions(world)) {
      console.warn('CINTERFORGE_ATLAS_PLAYER:'+JSON.stringify({token,...row}));
    }
    console.warn('CINTERFORGE_ATLAS_END:'+token);
  }
  return true;
}

installEvents(world, system, [dispatchNpcEvent, atlasPositions, dispatchTerminalEvent]);
