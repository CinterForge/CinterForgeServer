"""Private native Java command barriers and predicate confirmations.

The embedding application serializes calls, authorizes commands and owns
transaction ordering. A barrier proves delivery, not successful game effects.
"""
import uuid


def batch(server, commands):
    """Submit a command sequence and wait for a non-chat native receipt."""
    marker = 'cinterforge:npc_done_' + uuid.uuid4().hex
    for command in commands:
        server.send(command)
    server.send('data get storage ' + marker)
    return server.wait(lambda line: 'Storage ' + marker + ' has the following contents:' in line, 10)


def verified(server, condition, *, batch_operation=batch):
    """Confirm a native execute predicate without broadcasting in chat."""
    marker = 'cinterforge:npc_check_' + uuid.uuid4().hex
    lines = batch_operation(server, [condition + ' run data get storage ' + marker])
    return any('Storage ' + marker + ' has the following contents:' in line for line in lines)


def count_is(server, player, item, expected, *, batch_operation=batch, confirm=None):
    """Observe a native item count using clear's zero-count query only."""
    batch_operation(server, ['scoreboard players set #count cf_npc_count -1',
        f'execute store result score #count cf_npc_count run clear {player} {item} 0'])
    condition = f'execute if score #count cf_npc_count matches {expected}'
    return confirm(condition) if confirm is not None else verified(server, condition, batch_operation=batch_operation)
