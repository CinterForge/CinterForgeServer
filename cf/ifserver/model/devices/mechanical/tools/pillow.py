#!/usr/bin/env python3
"""Dungeon-master Device: Pillow."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='pillow',
    name='Pillow',
    kind='comfort_device',
    aliases=('pillow',),
    provides=('comfort',),
    accepts=('creature', 'object'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
