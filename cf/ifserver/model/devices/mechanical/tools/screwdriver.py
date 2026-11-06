#!/usr/bin/env python3
"""Dungeon-master Device: Screwdriver."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='screwdriver',
    name='Screwdriver',
    kind='tool',
    aliases=('screwdriver',),
    provides=('actuation',),
    accepts=('switch', 'machine'),
    requires=(),
    relationships=(DeviceRelationship('actuation', 'machine', 'provides', 'turn switch with screwdriver', 'Zork I validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
