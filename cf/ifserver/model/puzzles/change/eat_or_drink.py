#!/usr/bin/env python3
"""Dungeon-master Puzzle: Consumption / Size Change."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='consumption',
    name='Eat or Drink',
    category='Changing Things',
    description='Consume an evidenced reagent whose effect transforms the player or world state, then continue from the resulting state.',
    required_capabilities=('transformation', 'size_change'),
    device_requirements=(DeviceRequirement('size_change', 'player', 'consumable reagent'),) if True else (),
    evidence=('Zork II green/blue cakes.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
