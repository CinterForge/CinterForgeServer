#!/usr/bin/env python3
"""Dungeon-master Device: Wand."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='wand',
    name='Wand',
    kind='magic_tool',
    aliases=('wand',),
    provides=('transformation', 'magic'),
    accepts=('target',),
    requires=(),
    relationships=(DeviceRelationship('transformation', 'menhir', 'provides', 'wave wand at menhir', 'Zork II validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
