#!/usr/bin/env python3
"""Dungeon-master Device: Vial."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='vial',
    name='Vial',
    kind='container',
    aliases=('vial',),
    provides=('containment', 'fluid_transport'),
    accepts=('liquid',),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
