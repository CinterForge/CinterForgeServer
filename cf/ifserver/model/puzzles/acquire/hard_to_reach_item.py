#!/usr/bin/env python3
"""Dungeon-master Puzzle: Indirect Retrieval."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='retrieval',
    name='Get a Hard-to-Reach Item',
    category='Getting Items',
    description='Recover an otherwise inaccessible object by placing a catching/probing Device and manipulating the surrounding mechanism.',
    required_capabilities=('probe', 'catch', 'containment'),
    device_requirements=(DeviceRequirement('probe', 'mechanism', 'probe/tool'), DeviceRequirement('catch', 'object', 'catching surface/container'),) if True else (),
    evidence=('Zork II mat + letter opener + keyhole sequence.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
