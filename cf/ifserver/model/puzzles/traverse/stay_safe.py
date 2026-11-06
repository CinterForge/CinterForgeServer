#!/usr/bin/env python3
"""Dungeon-master Puzzle: Protection."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='protection',
    name='Stay Safe',
    category='Getting Past Things',
    description='Apply/carry a protection Device before entering a known hazard.',
    required_capabilities=('protection',),
    device_requirements=(DeviceRequirement('protection', 'player', 'repellent/garlic/etc'),),
    evidence=('Zork I garlic; Zork II/III repellent.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
