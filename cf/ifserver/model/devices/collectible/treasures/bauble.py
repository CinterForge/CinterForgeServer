#!/usr/bin/env python3
"""Dungeon-master Device: Bauble."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bauble',
    name='Bauble',
    kind='value_device',
    aliases=('bauble',),
    provides=('value', 'payment'),
    accepts=('case', 'recipient'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
