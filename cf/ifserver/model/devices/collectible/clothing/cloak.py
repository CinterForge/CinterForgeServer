#!/usr/bin/env python3
"""Dungeon-master Device: Cloak."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='cloak',
    name='Cloak',
    kind='wearable',
    aliases=('cloak',),
    provides=('wearable', 'protection'),
    accepts=('player',),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
