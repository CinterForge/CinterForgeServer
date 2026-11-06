#!/usr/bin/env python3
"""Dungeon-master Device: Repellent."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='repellent',
    name='Repellent',
    kind='protection_source',
    aliases=('repellent', 'can of grue repellent'),
    provides=('protection',),
    accepts=('player',),
    requires=(),
    relationships=(DeviceRelationship('protection', 'player', 'provides', 'spray/apply repellent on me', 'Zork II/III validated transcripts'),),
    evidence_policy='semantic',
    notes='',
)
