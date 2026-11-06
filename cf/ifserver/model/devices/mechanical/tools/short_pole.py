#!/usr/bin/env python3
"""Dungeon-master Device: Short Pole."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='short_pole',
    name='Short Pole',
    kind='state_control',
    aliases=('short pole', 'pole'),
    provides=('state_gate', 'actuation'),
    accepts=('raise', 'lower'),
    requires=(),
    relationships=(DeviceRelationship('state_gate', 'movable walls', 'provides', 'raise/lower short pole', 'Zork III validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
