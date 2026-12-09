// Bounded, single-line native console envelopes. Not an authorization layer.
export function emit(type, sender, text) {
  const who = String(sender ?? 'World').slice(0, 32).replace(/[\r\n\x00-\x1f]/g, ' ').trim();
  const message = String(text ?? '').replace(/[\r\n\x00]/g, ' ').trim();
  if (!who || !message) return;
  // Send one copy of the command; the content-log transport is line-bounded.
  const payload = type === 'command'
    ? {type, sender: who, command: message.slice(0, 1800)}
    : {type, sender: who, message: message.slice(0, 240)};
  console.warn('CINTERFORGE_MC_STATUS:' + JSON.stringify(payload));
}

