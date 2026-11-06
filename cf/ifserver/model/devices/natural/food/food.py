#!/usr/bin/env python3
"""Dungeon-master Device: Food / Bread."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='food',
    name='Food / Bread',
    kind='food',
    aliases=('food', 'tasty food', 'bread'),
    provides=('pacify',),
    accepts=('creature',),
    requires=(),
    relationships=(DeviceRelationship('pacify', 'bear', 'powers', 'give food to bear', 'CCA validated transcript'), DeviceRelationship('pacify', 'old man', 'powers', 'give bread to man', 'Zork III validated transcript')),
    evidence_policy='relationship',
    notes='',
)
