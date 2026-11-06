#!/usr/bin/env python3
"""Dungeon-master Puzzle: Capture."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='capture',
    name='Catch Something',
    category='Getting Items',
    description='Acquire a mobile creature by first supplying a compatible containment Device.',
    required_capabilities=('containment', 'capture'),
    device_requirements=(DeviceRequirement('containment', 'creature', 'cage or equivalent'),) if True else (),
    evidence=('CCA wicker cage + bird.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
