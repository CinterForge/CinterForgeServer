#!/usr/bin/env python3
"""Dungeon-master Device: Snake."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='snake',
    name='Snake',
    kind='creature_blocker',
    aliases=('snake',),
    provides=(),
    accepts=('remove_blocker', 'pacify', 'combat', 'comfort'),
    requires=(),
    relationships=(),
    evidence_policy='semantic',
    notes='',
)
