#!/usr/bin/env python3
"""Dungeon-master Device: Mat."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='mat',
    name='Mat',
    kind='placement_tool',
    aliases=('mat', 'place mat'),
    provides=('catch', 'containment'),
    accepts=('door', 'falling object'),
    requires=(),
    relationships=(DeviceRelationship('catch', 'key', 'provides', 'put mat under door', 'Zork II validated command sequence'),),
    evidence_policy='relationship',
    notes='',
)
