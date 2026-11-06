#!/usr/bin/env python3
"""Dungeon-master Device: Lake."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='lake',
    name='Lake',
    kind='environment_device',
    aliases=('lake',),
    provides=('liquid', 'transport_gate'),
    accepts=('boat', 'player', 'protection'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
