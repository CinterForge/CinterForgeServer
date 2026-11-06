#!/usr/bin/env python3
"""Dungeon-master Device: Buoy."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='buoy',
    name='Buoy',
    kind='container',
    aliases=('buoy',),
    provides=('containment', 'floatation'),
    accepts=('open',),
    requires=(),
    relationships=(DeviceRelationship('containment', 'emerald', 'provides', 'open buoy; take emerald', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
