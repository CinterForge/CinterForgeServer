#!/usr/bin/env python3
"""Dungeon-master Device: Vase."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='vase',
    name='Vase',
    kind='container_value',
    aliases=('vase',),
    provides=('containment', 'value'),
    accepts=('liquid', 'case'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
