// Install the native script-event/chat transport exactly once at pack startup.
// Application routes must return true for reserved messages, even when rejected.
// A false result alone permits the legacy command envelope fallback.
import { emit } from './Status.js';

export function installEvents(world, system, routes) {
  system.afterEvents.scriptEventReceive.subscribe(event => {
    if (!event.id.startsWith('cinter:')) return;
    const sender = event.sourceEntity?.name ?? event.initiator?.name ??
      (event.sourceBlock ? 'CommandBlock' : 'World');
    for (const route of routes) if (route(event)) return;
    if (event.id === 'cinter:status') {
      emit('status', sender, event.message);
      return;
    }
    const name = event.id.slice('cinter:'.length);
    if (!name) return;
    emit('command', sender, name + (event.message ? ' ' + event.message : ''));
  });
  // Chat is optional on supported versions of the native API.
  if (world.afterEvents.chatSend?.subscribe) {
    world.afterEvents.chatSend.subscribe(event => {
      emit('chat', event.sender?.name ?? 'Player', event.message);
    });
  }
  console.warn('CINTERFORGE_MC_STATUS_BRIDGE_READY');
}
