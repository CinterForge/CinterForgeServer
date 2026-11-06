#!/usr/bin/env python3
"""Dungeon-master Puzzle: Exchange."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='exchange',
    name='Trade',
    category='People and Creatures',
    description='Supply accepted value/input to an exchange Device or actor and verify that the requested output is produced.',
    required_capabilities=('exchange', 'payment'),
    device_requirements=(DeviceRequirement('payment', 'exchange target', 'accepted value device'),) if True else (),
    evidence=('Zork II demon exchanges tribute for the wand; vending-machine-shaped mechanisms use the same capability contract when evidenced.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
