#!/usr/bin/env python3
"""Dungeon-master Device: Bird."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bird',
    name='Bird',
    kind='creature',
    aliases=('bird', 'little bird'),
    provides=('remove_blocker',),
    accepts=('containment',),
    requires=(),
    relationships=(DeviceRelationship('remove_blocker', 'snake', 'provides', 'drop bird', 'CCA validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
