#!/usr/bin/env python3
"""Dungeon-master Puzzle: Transformation."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='transformation',
    name='Change Something',
    category='Using Things',
    description='Supply a machine with required input, close/prepare it, actuate it, then retrieve transformed output.',
    required_capabilities=('transformation', 'actuation', 'containment'),
    device_requirements=(DeviceRequirement('containment', 'input', 'machine'), DeviceRequirement('actuation', 'machine', 'tool/control')),
    evidence=('Zork I coal -> machine -> diamond.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
