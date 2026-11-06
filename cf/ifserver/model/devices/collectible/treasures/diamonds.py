#!/usr/bin/env python3
"""Dungeon-master Device: Diamonds."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='diamonds',
    name='Diamonds',
    kind='value_device',
    aliases=('diamond', 'diamonds'),
    provides=('value', 'payment'),
    accepts=('case', 'recipient'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
