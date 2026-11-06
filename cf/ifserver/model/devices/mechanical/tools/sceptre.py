#!/usr/bin/env python3
"""Dungeon-master Device: Sceptre."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='sceptre',
    name='Sceptre',
    kind='magic_tool',
    aliases=('sceptre',),
    provides=('magic', 'reveal'),
    accepts=('target',),
    requires=(),
    relationships=(DeviceRelationship('reveal', 'pot', 'provides', 'wave sceptre', 'Zork I validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
