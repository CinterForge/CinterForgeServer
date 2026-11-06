#!/usr/bin/env python3
"""Dungeon-master Puzzle: Liquid Transport."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='liquid_transport',
    name='Carry Liquid',
    category='Carrying and Storing',
    description='Acquire and carry a liquid by first obtaining a compatible vessel.',
    required_capabilities=('fluid_transport', 'containment'),
    device_requirements=(DeviceRequirement('fluid_transport', '', 'portable vessel'), DeviceRequirement('containment', 'liquid', 'vessel holds liquid')),
    evidence=('CCA bottle water/oil; Zork I bottle; Zork II teapot/bucket.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
