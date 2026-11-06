#!/usr/bin/env python3
"""Dungeon-master Device: Painting."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='painting',
    name='Painting',
    kind='value_device',
    aliases=('painting',),
    provides=('value', 'payment'),
    accepts=('case', 'recipient'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
