#!/usr/bin/env python3
"""Dungeon-master Device: Menhir."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='menhir',
    name='Menhir',
    kind='transformable_fixture',
    aliases=('menhir',),
    provides=('state_change',),
    accepts=('magic', 'transformation'),
    requires=(),
    relationships=(DeviceRelationship('transformation', 'wand', 'accepts', 'wave wand at menhir', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
