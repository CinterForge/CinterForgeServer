#!/usr/bin/env python3
"""Dungeon-master Device: Candies."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='candies',
    name='Candies',
    kind='food',
    aliases=('candies',),
    provides=('pacify',),
    accepts=('creature',),
    requires=(),
    relationships=(DeviceRelationship('pacify', 'lizard', 'provides', 'give candies to lizard', 'Zork II validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
