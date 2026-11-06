#!/usr/bin/env python3
"""Dungeon-master Puzzle: Growth."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='growth',
    name='Grow Something',
    category='Changing Things',
    description='Power a plant with its required growth resource until it changes into the needed form.',
    required_capabilities=('growth', 'climbable'),
    device_requirements=(DeviceRequirement('growth', 'plant', 'water powers growth'),),
    evidence=('CCA WATER PLANT/WATER BEANSTALK then CLIMB BEANSTALK.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
