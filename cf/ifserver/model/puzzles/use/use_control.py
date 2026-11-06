#!/usr/bin/env python3
"""Dungeon-master Puzzle: Actuation."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='actuation',
    name='Use a Control',
    category='Using Things',
    description='Operate a switch, bolt, button, dial, robot command, or other control with the required Device.',
    required_capabilities=('actuation',),
    device_requirements=(DeviceRequirement('actuation', 'mechanism', 'control/tool'),),
    evidence=('Zork I wrench/screwdriver/buttons; Zork II robot; Zork III controls.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
