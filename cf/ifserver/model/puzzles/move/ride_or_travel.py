#!/usr/bin/env python3
"""Dungeon-master Puzzle: Transport."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='transport',
    name='Ride or Travel',
    category='Moving Around',
    description='Prepare/enter/operate a transport Device to cross otherwise unavailable movement.',
    required_capabilities=('transport',),
    device_requirements=(DeviceRequirement('transport', 'player', 'vehicle'),),
    evidence=('Zork I boat; Zork II bucket/balloon; Zork III machine.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
