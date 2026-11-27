"""Standalone Endstone entry point; existing display remains the rendering adapter.

Hosted display commands use the existing local display queue. Never forward a
player's request to a shell, desktop WebView, or a remote Terminal instance.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from cinterforge_display import CinterForgeDisplay, write_json


def local_command(data, screen):
    if not isinstance(data, dict) or data.get('screen') != screen:
        raise ValueError('Invalid display request')
    command = data.get('command')
    if not isinstance(command, str) or len(command) > 180 or any(ord(c) < 32 for c in command):
        raise ValueError('Invalid display input')
    if data.get('action') is not None:
        raise ValueError('Standalone map service is not yet installed.')
    name = command.strip().casefold()
    if name == 'help':
        output = 'help  Show available commands\ngames  Show available stories\nexit  Close the command form'
    elif name == 'games':
        output = 'Standalone interactive fiction is not yet installed.'
    else:
        output = 'Command unavailable in this standalone Runtime milestone. Type help.'
    return {'output': output, 'mode': 'terminal'}


class CinterForgeRuntime(CinterForgeDisplay):
    """Run the existing display and input path with a local request consumer."""
    api_version = CinterForgeDisplay.api_version
    depend = CinterForgeDisplay.depend

    def on_enable(self):
        # The pack's reserved structure slots have to exist BEFORE BDS loads
        # the packs; do not silently attempt to seed them during plugin startup.
        from terminal_mount import structure_root
        folder = structure_root(Path.cwd())
        if not (folder / 'probe.mcstructure').is_file():
            raise RuntimeError('Prepare the stopped BDS world with the Runtime deployment package before startup.')
        super().on_enable()
        self.hosted = (self.io / 'host-runtime.json').is_file()
        self.logger.info('CINTERFORGE_RUNTIME_STANDALONE_READY: ' + ('host runtime' if self.hosted else 'local commands only'))

    def poll(self):
        # Process only requests this plugin instance created. The original
        # display owns the form and main-thread rendering lifecycle.
        if self.hosted and (self.io / 'host-runtime.json').is_file():
            super().poll()
            return
        for request, (screen, _command, _started) in list(self.pending.items()):
            if not re.fullmatch(r'[0-9a-f]{32}', request):
                continue
            path = self.io / (request + '.request.json')
            response = self.io / (request + '.response.json')
            if not path.exists() or response.exists():
                continue
            try:
                if path.is_symlink() or path.stat().st_size > 4096:
                    raise ValueError('Invalid display request')
                result = local_command(json.loads(path.read_text('utf-8')), screen)
            except (OSError, ValueError, TypeError) as exc:
                result = {'output': str(exc), 'mode': 'terminal'}
            write_json(response, result)
            path.unlink(missing_ok=True)
        super().poll()
