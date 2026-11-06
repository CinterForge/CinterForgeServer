#!/usr/bin/env python3
"""Dungeon-master Device: Boat."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='boat',
    name='Boat',
    kind='vehicle',
    aliases=('boat', 'magic boat', 'plastic boat'),
    provides=('transport',),
    accepts=('player',),
    requires=(DeviceRequirement('pressurization', 'pump', 'inflatable boat must be inflated'),),
    relationships=(DeviceRelationship('transport', 'water crossing', 'provides', 'launch boat', 'Zork I validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
