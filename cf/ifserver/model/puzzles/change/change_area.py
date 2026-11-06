#!/usr/bin/env python3
"""Dungeon-master Puzzle: Environment Change."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='environment_change',
    name='Change the Area',
    category='Changing Things',
    description='Apply a reagent or Device to alter an environmental obstacle such as a pool, revealing or enabling downstream access.',
    required_capabilities=('transformation', 'state_change'),
    device_requirements=(DeviceRequirement('transformation', 'environment', 'matching reagent/device'),) if True else (),
    evidence=('Zork II red cake evaporates the pool and reveals candies.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
