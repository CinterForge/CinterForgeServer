#!/usr/bin/env python3
"""Dungeon-master Device: Troll."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='troll',
    name='Troll',
    kind='creature',
    aliases=('troll',),
    provides=(),
    accepts=('combat', 'pacify', 'payment'),
    requires=(),
    relationships=(DeviceRelationship('pacify', 'eggs', 'accepts', 'throw eggs at troll', 'CCA validated transcript'), DeviceRelationship('combat', 'sword', 'accepts', 'kill troll with sword', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
