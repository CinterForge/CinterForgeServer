#!/usr/bin/env python3
"""Dungeon-master Device: Switch."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='switch',
    name='Switch',
    kind='control',
    aliases=('switch',),
    provides=('actuation',),
    accepts=('tool', 'screwdriver'),
    requires=(),
    relationships=(DeviceRelationship('actuation', 'machine', 'provides', 'turn switch with screwdriver', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
