#!/usr/bin/env python3
"""Dungeon-master Puzzle: State Machine."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='state_machine',
    name='Controls in the Right Order',
    category='Using Things',
    description='Manipulate controls in an evidenced sequence while preserving hidden machine state between commands.',
    required_capabilities=('selection', 'actuation', 'state_gate'),
    device_requirements=(DeviceRequirement('selection', 'machine', 'dial'), DeviceRequirement('actuation', 'machine', 'button')),
    evidence=('Zork III gold machine and wall/pole controls.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
