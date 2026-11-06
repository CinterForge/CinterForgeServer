#!/usr/bin/env python3
"""Dungeon-master Puzzle: Dig."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='dig',
    name='Dig',
    category='Getting Items',
    description='Use a digging Device repeatedly until a buried target becomes available.',
    required_capabilities=('digging',),
    device_requirements=(DeviceRequirement('digging', 'ground', 'shovel'),),
    evidence=('Zork I sand/scarab.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
