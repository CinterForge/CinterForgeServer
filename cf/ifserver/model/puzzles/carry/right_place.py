#!/usr/bin/env python3
"""Dungeon-master Puzzle: Placement."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='placement',
    name='Put It in the Right Place',
    category='Carrying and Storing',
    description='Place a Device at a specifically evidenced target/stand/seat to alter world state.',
    required_capabilities=('placement',),
    device_requirements=(DeviceRequirement('placement', 'target', 'matching device'),),
    evidence=('Zork II colored spheres/stands/pentagram; Zork III ring/seat.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
