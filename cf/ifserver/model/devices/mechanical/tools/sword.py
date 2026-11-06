#!/usr/bin/env python3
"""Dungeon-master Device: Sword."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='sword',
    name='Sword',
    kind='weapon',
    aliases=('sword', 'elvish sword'),
    provides=('combat', 'cutting'),
    accepts=('creature',),
    requires=(),
    relationships=(DeviceRelationship('combat', 'troll', 'provides', 'kill troll with sword', 'Zork I validated transcript'), DeviceRelationship('combat', 'dragon', 'provides', 'attack dragon with sword', 'Zork II validated transcript')),
    evidence_policy='semantic',
    notes='',
)
