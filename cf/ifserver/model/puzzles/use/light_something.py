#!/usr/bin/env python3
"""Dungeon-master Puzzle: Ignition."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='ignition',
    name='Light Something',
    category='Using Things',
    description='Ignite fuel or a light Device with an ignition source.',
    required_capabilities=('ignition',),
    device_requirements=(DeviceRequirement('ignition', 'fuel', 'match or equivalent'),),
    evidence=('Zork I candles; Zork II newspaper/string.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
