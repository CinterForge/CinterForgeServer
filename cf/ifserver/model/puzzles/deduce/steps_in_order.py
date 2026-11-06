#!/usr/bin/env python3
"""Dungeon-master Puzzle: Ritual."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='ritual',
    name='Do Steps in Order',
    category='Words and Clues',
    description='Execute a learned ordered ritual using required Devices and knowledge.',
    required_capabilities=('ritual', 'knowledge', 'light', 'ignition'),
    device_requirements=(DeviceRequirement('ritual', '', 'ritual devices'), DeviceRequirement('knowledge', '', 'readable clue')),
    evidence=('Zork I bell/candles/book sequence.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
