#!/usr/bin/env python3
"""Dungeon-master Puzzle: Lubrication."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='lubrication',
    name='Loosen Something',
    category='Getting Past Things',
    description='Apply a lubricant Device to a stuck mechanical boundary.',
    required_capabilities=('lubrication', 'access'),
    device_requirements=(DeviceRequirement('lubrication', 'boundary', 'lubricant'),),
    evidence=('CCA oil door.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
