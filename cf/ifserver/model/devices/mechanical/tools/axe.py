#!/usr/bin/env python3
"""Dungeon-master Device: Axe."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='axe',
    name='Axe',
    kind='weapon',
    aliases=('axe',),
    provides=('combat', 'cutting', 'force'),
    accepts=('creature', 'wood'),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
