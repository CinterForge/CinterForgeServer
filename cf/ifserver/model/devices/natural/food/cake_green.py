#!/usr/bin/env python3
"""Dungeon-master Device: Green Cake."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='green_cake',
    name='Green Cake',
    kind='consumable',
    aliases=('green cake',),
    provides=('size_change', 'transformation'),
    accepts=('consume',),
    requires=(),
    relationships=(DeviceRelationship('size_change', 'player', 'powers', 'eat green cake', 'Zork II validated transcript'),) if True else (),
    evidence_policy='relationship',
    notes='',
)
