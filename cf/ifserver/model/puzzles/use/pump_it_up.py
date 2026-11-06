#!/usr/bin/env python3
"""Dungeon-master Puzzle: Pressurization."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='pressure',
    name='Pump It Up',
    category='Using Things',
    description='Pressurize an inflatable Device before using it.',
    required_capabilities=('pressurization', 'transport'),
    device_requirements=(DeviceRequirement('pressurization', 'inflatable', 'pump'),),
    evidence=('Zork I pump/plastic boat.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
