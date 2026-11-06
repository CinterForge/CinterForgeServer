#!/usr/bin/env python3
"""Dungeon-master Device: Battery."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='battery',
    name='Battery',
    kind='power_source',
    aliases=('battery', 'batteries'),
    provides=('power',),
    accepts=('powered_device',),
    requires=(),
    relationships=(DeviceRelationship('power', 'lamp', 'powers', 'insert/replace battery', 'Zork I transcript describes battery-powered brass lantern'),),
    evidence_policy='relationship',
    notes='',
)
