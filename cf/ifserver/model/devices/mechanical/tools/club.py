#!/usr/bin/env python3
"""Dungeon-master Device: Club."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='club',
    name='Club',
    kind='weapon',
    aliases=('club',),
    provides=('combat', 'force'),
    accepts=('creature',),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
