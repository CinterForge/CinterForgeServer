#!/usr/bin/env python3
"""Dungeon-master Puzzle: Read / Learn."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='reading',
    name='Read and Learn',
    category='Words and Clues',
    description='Read an evidenced readable Device and retain learned words, instructions, labels, or ordered procedures as durable puzzle knowledge.',
    required_capabilities=('knowledge',),
    device_requirements=(DeviceRequirement('knowledge', 'player', 'readable device'),) if True else (),
    evidence=('CCA signs/magazine; Zork books, paper, labels, and cards.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
