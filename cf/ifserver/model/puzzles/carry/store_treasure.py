#!/usr/bin/env python3
"""Dungeon-master Puzzle: Banking."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='banking',
    name='Store Treasure',
    category='Carrying and Storing',
    description='Deposit/stage value Devices in a recognized scoring/storage location.',
    required_capabilities=('bank', 'containment', 'value'),
    device_requirements=(DeviceRequirement('bank', 'treasure', 'case/staging location'),),
    evidence=('Zork I trophy case; complements reactive Bank Boss capacity handling.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
