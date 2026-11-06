#!/usr/bin/env python3
"""Dungeon-master Puzzle: Break Barrier."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='break_barrier',
    name='Break Through',
    category='Getting Past Things',
    description='Apply an evidenced impact/force Device to break a barrier or container when ordinary opening is not the mechanism.',
    required_capabilities=('force', 'access'),
    device_requirements=(DeviceRequirement('force', 'barrier', 'impact-capable device'),) if True else (),
    evidence=('Zork II sword thrown at aquarium.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
