#!/usr/bin/env python3
"""Dungeon-master Puzzle: Force Open."""
from ..base import PuzzleDefinition, PuzzleRuntimeContext, advise_from_fact
from ...devices.core.base import DeviceRequirement

DEFINITION = PuzzleDefinition(
    puzzle_id='force_open',
    name='Force It Open',
    category='Getting Past Things',
    description='Apply a demonstrated force/tool capability to open a resistant container or shell.',
    required_capabilities=('force', 'access'),
    device_requirements=(DeviceRequirement('force', 'target', 'tool'),),
    evidence=('CCA trident/clam; Zork sword/aquarium and force mechanisms.',),
)

def advise(context: PuzzleRuntimeContext):
    return advise_from_fact(DEFINITION, context)
