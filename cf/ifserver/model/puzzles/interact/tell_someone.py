#!/usr/bin/env python3
"""Dungeon-master Puzzle: Helper Command."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='helper_command',
    name='Tell a Helper',
    category='People and Creatures',
    description='Command an autonomous helper Device/creature to apply force or actuate an inaccessible control.',
    required_capabilities=('coordination', 'force', 'actuation'),
    device_requirements=(DeviceRequirement('coordination', 'helper', 'robot/master'),),
    evidence=('Zork II robot; Zork III Dungeon Master.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
