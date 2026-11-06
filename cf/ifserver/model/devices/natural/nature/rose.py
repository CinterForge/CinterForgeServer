#!/usr/bin/env python3
"""Dungeon-master Device: Rose."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='rose',
    name='Rose',
    kind='plant_value',
    aliases=('rose',),
    provides=('value', 'comfort'),
    accepts=('recipient',),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
