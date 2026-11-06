#!/usr/bin/env python3
"""Dungeon-master Device: Ring."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='ring',
    name='Ring',
    kind='token',
    aliases=('ring',),
    provides=('placement', 'value'),
    accepts=('seat', 'container'),
    requires=(),
    relationships=(DeviceRelationship('placement', 'under seat', 'provides', 'put ring under seat', 'Zork III validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
