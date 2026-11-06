#!/usr/bin/env python3
"""Dungeon-master Device: Brick."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='brick',
    name='Brick',
    kind='weight_container',
    aliases=('brick',),
    provides=('weight', 'containment'),
    accepts=('string', 'hole'),
    requires=(),
    relationships=(DeviceRelationship('weight', 'hole', 'provides', 'put brick in hole', 'Zork II validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
