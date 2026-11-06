#!/usr/bin/env python3
"""Dungeon-master Puzzle: Fuse / Explosion."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='explosive',
    name='Explosion',
    category='Using Things',
    description='Assemble a weighted/fused charge and ignite it only when structural evidence supports the relationship.',
    required_capabilities=('weight', 'fuse', 'ignition'),
    device_requirements=(DeviceRequirement('weight', 'hole', 'brick'), DeviceRequirement('fuse', 'brick', 'string'), DeviceRequirement('ignition', 'string', 'match')),
    evidence=('Zork II brick/string/match sequence.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
