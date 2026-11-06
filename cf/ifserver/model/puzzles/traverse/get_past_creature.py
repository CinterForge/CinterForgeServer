#!/usr/bin/env python3
"""Dungeon-master Puzzle: Creature Blocker."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='creature_blocker',
    name='Get Past a Creature',
    category='Getting Past Things',
    description='Change a blocking creature state using an accepted capability such as pacify, combat, restraint, or remove_blocker.',
    required_capabilities=('remove_blocker',),
    device_requirements=(DeviceRequirement('remove_blocker', 'creature', 'provider must match blocker'),),
    evidence=('CCA bird/snake, food/bear, eggs/troll; Zork lizard/Cerberus/old man.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
