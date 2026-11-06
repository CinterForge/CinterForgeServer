#!/usr/bin/env python3
"""Dungeon-master Device: Scarab."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='scarab',
    name='Scarab',
    kind='value_device',
    aliases=('scarab',),
    provides=('value', 'payment'),
    accepts=('case', 'recipient'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
