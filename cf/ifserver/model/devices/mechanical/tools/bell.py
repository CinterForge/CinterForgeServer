#!/usr/bin/env python3
"""Dungeon-master Device: Bell."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bell',
    name='Bell',
    kind='ritual_device',
    aliases=('bell',),
    provides=('ritual', 'sound'),
    accepts=('player',),
    requires=(),
    relationships=(DeviceRelationship('ritual', 'underworld rite', 'provides', 'ring bell', 'Zork I validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
