#!/usr/bin/env python3
"""Dungeon-master Device: Pot."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='pot',
    name='Pot',
    kind='container_value',
    aliases=('pot',),
    provides=('containment', 'value'),
    accepts=('device', 'reveal'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
