#!/usr/bin/env python3
"""Dungeon-master Device: Creature Blocker."""
from .base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='creature_blocker',
    name='Creature Blocker',
    kind='creature',
    aliases=('troll', 'dragon', 'lizard', 'cerberus', 'bear', 'thief', 'snake', 'old man', 'figure'),
    provides=(),
    accepts=('combat', 'pacify', 'remove_blocker', 'food', 'value', 'restraint'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
