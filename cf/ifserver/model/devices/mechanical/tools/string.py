#!/usr/bin/env python3
"""Dungeon-master Device: String."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='string',
    name='String',
    kind='fuse',
    aliases=('string',),
    provides=('fuse',),
    accepts=('ignition', 'brick'),
    requires=(DeviceRequirement('ignition', 'match', 'must be lit'),),
    relationships=(DeviceRelationship('fuse', 'brick/hole', 'provides', 'put string in brick; burn string', 'Zork II validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
