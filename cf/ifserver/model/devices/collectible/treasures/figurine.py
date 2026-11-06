#!/usr/bin/env python3
"""Dungeon-master Device: Figurine."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='figurine',
    name='Figurine',
    kind='value_device',
    aliases=('figurine',),
    provides=('value', 'payment'),
    accepts=('case', 'recipient'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
