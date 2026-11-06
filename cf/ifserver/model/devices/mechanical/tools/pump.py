#!/usr/bin/env python3
"""Dungeon-master Device: Pump."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='pump',
    name='Pump',
    kind='pressure_source',
    aliases=('pump',),
    provides=('pressurization',),
    accepts=('inflatable',),
    requires=(),
    relationships=(DeviceRelationship('pressurization', 'plastic boat', 'powers', 'inflate plastic with pump', 'Zork I validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
