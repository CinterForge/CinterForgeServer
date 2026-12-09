"""Validate the owner-authorized console request without submitting it."""


def normalize_command(command):
    if not isinstance(command, str): raise ValueError('Minecraft command must be text')
    command=command.strip()
    if command.startswith('/'): command=command[1:].lstrip()
    if not command or len(command.encode('utf-8'))>2048 or any(ord(c)<32 or ord(c)==127 for c in command):
        raise ValueError('Enter one Minecraft command (maximum 2048 bytes, no control characters)')
    if command.split(None,1)[0].casefold().rsplit(':',1)[-1] in ('stop','quit'):
        raise ValueError('Use the server Stop button for graceful shutdown')
    return command
