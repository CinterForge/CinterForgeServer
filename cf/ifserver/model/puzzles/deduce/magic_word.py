#!/usr/bin/env python3
"""Dungeon-master Puzzle: Magic Word."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='magic_word',
    name='Magic Words',
    category='Words and Clues',
    description='Use a learned parser word as a transport/transformation Device only after story evidence teaches it.',
    required_capabilities=('knowledge', 'transport'),
    device_requirements=(DeviceRequirement('knowledge', 'word', 'must be learned'),),
    evidence=('CCA XYZZY/PLUGH/PLOVER/FEE-FIE-FOE-FOO; Zork ULYSSES/ECHO/PRAY.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
