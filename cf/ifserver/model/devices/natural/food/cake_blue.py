#!/usr/bin/env python3
"""Dungeon-master Device: Blue Cake."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='blue_cake',
    name='Blue Cake',
    kind='consumable',
    aliases=('blue cake',),
    provides=('size_change', 'transformation'),
    accepts=('consume',),
    requires=(),
    relationships=(DeviceRelationship('size_change', 'player', 'powers', 'eat blue cake', 'Zork II validated transcript'),) if True else (),
    evidence_policy='relationship',
    notes='',
)
