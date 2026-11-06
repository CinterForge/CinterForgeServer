#!/usr/bin/env python3
"""Dungeon-master Device: Coin / Zorkmid."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='coin',
    name='Coin / Zorkmid',
    kind='value_device',
    aliases=('coin', 'zorkmid', 'engraved zorkmid'),
    provides=('value', 'payment'),
    accepts=('recipient', 'machine'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
