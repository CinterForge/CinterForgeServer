#!/usr/bin/env python3
"""Dungeon-master Device: Dial."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='dial',
    name='Dial',
    kind='selector',
    aliases=('dial',),
    provides=('selection', 'actuation'),
    accepts=('number',),
    requires=(),
    relationships=(DeviceRelationship('selection', 'machine', 'provides', 'turn dial to {value}', 'Zork III validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
