#!/usr/bin/env python3
"""Dungeon-master Device: Hood."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='hood',
    name='Hood',
    kind='wearable',
    aliases=('hood',),
    provides=('wearable', 'state_change'),
    accepts=('player', 'figure'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
