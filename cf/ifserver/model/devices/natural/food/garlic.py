#!/usr/bin/env python3
"""Dungeon-master Device: Garlic."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='garlic',
    name='Garlic',
    kind='protection_source',
    aliases=('garlic',),
    provides=('protection',),
    accepts=('creature',),
    requires=(),
    relationships=(),
    evidence_policy='semantic',
    notes='Carried in the validated Zork I route as protective inventory.',
)
