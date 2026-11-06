#!/usr/bin/env python3
"""Dungeon-master Puzzle: Containment."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='containment',
    name='Put Something Inside',
    category='Carrying and Storing',
    description='Put/catch/hold a required Device or resource in a compatible container.',
    required_capabilities=('containment',),
    device_requirements=(DeviceRequirement('containment', '', 'container must accept payload'),),
    evidence=('CCA cage/bird and bottle/liquids; Zork baskets/receptacles/machine inputs.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
