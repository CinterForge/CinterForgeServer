#!/usr/bin/env python3
"""Dungeon-master Device: Canary."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='canary',
    name='Canary',
    kind='mechanism',
    aliases=('canary', 'clockwork canary'),
    provides=('actuation', 'reveal'),
    accepts=('wind',),
    requires=(),
    relationships=(DeviceRelationship('reveal', 'bauble', 'provides', 'wind canary', 'Zork I validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
