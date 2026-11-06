#!/usr/bin/env python3
"""Dungeon-master Device: Eggs."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='eggs',
    name='Eggs',
    kind='food_value',
    aliases=('eggs', 'egg', 'jewel-encrusted egg'),
    provides=('pacify', 'value'),
    accepts=('creature',),
    requires=(),
    relationships=(DeviceRelationship('pacify', 'troll', 'powers', 'throw eggs at troll', 'CCA validated transcript'), DeviceRelationship('pacify', 'thief', 'powers', 'give egg to thief', 'Zork I validated transcript')),
    evidence_policy='relationship',
    notes='',
)
