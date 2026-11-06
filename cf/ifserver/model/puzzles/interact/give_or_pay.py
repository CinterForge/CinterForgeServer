#!/usr/bin/env python3
"""Dungeon-master Puzzle: Payment."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='payment',
    name='Give or Pay',
    category='People and Creatures',
    description='Offer a value Device to a creature/entity that accepts payment or tribute.',
    required_capabilities=('value', 'payment'),
    device_requirements=(DeviceRequirement('payment', 'recipient', 'treasure/currency'),),
    evidence=('CCA eggs/troll; Zork I egg/thief; Zork II demon tribute.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
