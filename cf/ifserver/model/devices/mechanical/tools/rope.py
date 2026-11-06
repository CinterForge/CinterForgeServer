#!/usr/bin/env python3
"""Dungeon-master Device: Rope."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='rope',
    name='Rope',
    kind='tether',
    aliases=('rope',),
    provides=('tether',),
    accepts=('anchor', 'device'),
    requires=(),
    relationships=(DeviceRelationship('tether', 'railing', 'provides', 'tie rope to railing', 'Zork I validated transcript'), DeviceRelationship('tether', 'chest', 'provides', 'tie chest to rope', 'Zork III validated transcript')),
    evidence_policy='semantic',
    notes='',
)
