#!/usr/bin/env python3
"""Dungeon-master Device: Seat."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='seat',
    name='Seat',
    kind='positioning_device',
    aliases=('seat',),
    provides=('positioning', 'transport'),
    accepts=('player', 'hidden object'),
    requires=(),
    relationships=(DeviceRelationship('positioning', 'machine', 'provides', 'sit on seat', 'Zork III validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
