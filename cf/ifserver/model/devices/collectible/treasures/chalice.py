#!/usr/bin/env python3
"""Dungeon-master Device: Chalice."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='chalice',
    name='Chalice',
    kind='value_device',
    aliases=('chalice',),
    provides=('value', 'containment'),
    accepts=('case', 'liquid'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
