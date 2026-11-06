#!/usr/bin/env python3
"""Dungeon-master Device: Wrench."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='wrench',
    name='Wrench',
    kind='tool',
    aliases=('wrench',),
    provides=('actuation', 'force'),
    accepts=('bolt',),
    requires=(),
    relationships=(DeviceRelationship('actuation', 'bolt', 'provides', 'turn bolt with wrench', 'Zork I validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
