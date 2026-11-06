#!/usr/bin/env python3
"""Dungeon-master Device: Balloon."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='balloon',
    name='Balloon',
    kind='vehicle',
    aliases=('balloon', 'basket'),
    provides=('transport',),
    accepts=('power', 'anchor', 'player'),
    requires=(DeviceRequirement('power', 'newspaper', 'hot-air lift requires fuel'), DeviceRequirement('anchor', 'wire', 'landing requires tether')),
    relationships=(),
    evidence_policy='relationship',
    notes='',
)
