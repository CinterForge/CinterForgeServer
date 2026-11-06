#!/usr/bin/env python3
"""Dungeon-master Puzzle: Tether."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='tether',
    name='Tie or Attach',
    category='Carrying and Storing',
    description='Connect a tether Device to an anchor/target and preserve that world state.',
    required_capabilities=('tether', 'anchor'),
    device_requirements=(DeviceRequirement('tether', 'anchor', 'rope/wire'), DeviceRequirement('anchor', '', 'fixed target')),
    evidence=('Zork I rope/railing; Zork II wire/hook; Zork III chest/rope.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
