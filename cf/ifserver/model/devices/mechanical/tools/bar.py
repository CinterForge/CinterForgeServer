#!/usr/bin/env python3
"""Dungeon-master Device: Platinum Bar."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bar',
    name='Platinum Bar',
    kind='value_device',
    aliases=('bar', 'platinum bar'),
    provides=('value', 'payment'),
    accepts=('case', 'recipient'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
