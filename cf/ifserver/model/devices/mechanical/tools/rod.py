#!/usr/bin/env python3
"""Dungeon-master Device: Rod."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='rod',
    name='Rod',
    kind='tool',
    aliases=('rod', 'black rod', 'rusty rod'),
    provides=('actuation', 'force'),
    accepts=('target',),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
