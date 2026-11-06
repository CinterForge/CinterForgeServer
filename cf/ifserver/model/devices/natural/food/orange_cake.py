#!/usr/bin/env python3
"""Dungeon-master Device: Orange Cake."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='orange_cake',
    name='Orange Cake',
    kind='consumable',
    aliases=('orange cake',),
    provides=('transformation',),
    accepts=('consume', 'environment'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
