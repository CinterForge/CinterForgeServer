#!/usr/bin/env python3
"""Dungeon-master Device: Bracelet."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bracelet',
    name='Bracelet',
    kind='value_device',
    aliases=('bracelet',),
    provides=('value', 'payment'),
    accepts=('case', 'recipient'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
