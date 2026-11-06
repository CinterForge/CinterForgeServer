#!/usr/bin/env python3
"""Dungeon-master Puzzle: Pacify."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='pacify',
    name='Calm a Creature',
    category='People and Creatures',
    description='Satisfy a creature with food, comfort, value, or restraint rather than assuming combat.',
    required_capabilities=('pacify',),
    device_requirements=(DeviceRequirement('pacify', 'creature', 'accepted provider'),),
    evidence=('CCA bear/troll; Zork I thief; Zork II lizard/Cerberus; Zork III old man.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
