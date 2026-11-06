#!/usr/bin/env python3
"""Dungeon-master Device: Skull."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='skull',
    name='Skull',
    kind='value_device',
    aliases=('skull',),
    provides=('value', 'payment'),
    accepts=('case', 'recipient'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
