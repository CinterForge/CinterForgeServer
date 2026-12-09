"""Bounded Java-to-Bedrock command translation; no world-specific logic or save writes.

Java uses the native dispatcher. Bedrock translation is deliberately bounded to
rules whose arguments have equivalent semantics. Unmapped commands fail closed.
Engine-owned command grammar is trusted application data, not authored content.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from functools import lru_cache


@lru_cache(maxsize=1)
def command_data():
    return json.loads(Path(__file__).with_name('WorldCommands.json').read_text(encoding='utf-8'))


def translate_java(command, edition):
    if not isinstance(command, str) or not command.strip():
        raise ValueError('Expected a Java command')
    command = command.strip().removeprefix('/').lstrip()
    if any(ord(character) < 32 or ord(character) == 127 for character in command):
        raise ValueError('Only one command may be submitted')
    if edition == 'java':
        return command
    if edition != 'bedrock':
        raise ValueError('Unknown Minecraft edition')
    for rule in command_data()['bedrock']['rules']:
        match = re.fullmatch(rule['pattern'], command)
        if match:
            return match.expand(rule['command'])
    raise ValueError('Java command not supported by the Bedrock compatibility layer: ' + command.split()[0])
