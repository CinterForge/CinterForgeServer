#!/usr/bin/env python3
"""Dungeon-master Puzzle: Reveal."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='reveal',
    name='Find What Is Hidden',
    category='Getting Items',
    description='Actuate a special Device to reveal a hidden object or route.',
    required_capabilities=('reveal', 'actuation'),
    device_requirements=(DeviceRequirement('reveal', '', 'mechanism'),),
    evidence=('Zork I canary/bauble and sceptre/pot.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
