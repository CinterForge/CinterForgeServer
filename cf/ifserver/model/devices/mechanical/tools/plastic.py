#!/usr/bin/env python3
"""Dungeon-master Device: Inflatable Plastic."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='plastic',
    name='Inflatable Plastic',
    kind='inflatable_vehicle',
    aliases=('plastic', 'pile of plastic'),
    provides=('transport',),
    accepts=('pressurization', 'pump'),
    requires=(),
    relationships=(DeviceRelationship('pressurization', 'pump', 'accepts', 'inflate plastic with pump', 'Zork I validated transcript'),),
    evidence_policy='runtime',
    notes='',
)
