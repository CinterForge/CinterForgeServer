#!/usr/bin/env python3
"""Dungeon-master Puzzle: Climb."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='climb',
    name='Climb',
    category='Getting Past Things',
    description='Use a climbable Device to satisfy a vertical traversal requirement.',
    required_capabilities=('climbable', 'access'),
    device_requirements=(DeviceRequirement('climbable', '', 'climbable device'),),
    evidence=('CCA beanstalk.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
