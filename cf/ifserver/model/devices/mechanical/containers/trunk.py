#!/usr/bin/env python3
"""Dungeon-master Device: Trunk."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='trunk',
    name='Trunk',
    kind='container_value',
    aliases=('trunk',),
    provides=('containment', 'value'),
    accepts=('device', 'case'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
