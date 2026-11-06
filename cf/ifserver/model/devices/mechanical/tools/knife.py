#!/usr/bin/env python3
"""Dungeon-master Device: Knife."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='knife',
    name='Knife',
    kind='weapon',
    aliases=('knife',),
    provides=('combat', 'cutting'),
    accepts=('creature',),
    requires=(),
    relationships=(DeviceRelationship('combat', 'thief', 'provides', 'kill thief with knife', 'Zork I validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
