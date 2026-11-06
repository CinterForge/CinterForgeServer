#!/usr/bin/env python3
"""Dungeon-master Device: Teapot."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='teapot',
    name='Teapot',
    kind='container',
    aliases=('teapot',),
    provides=('containment', 'fluid_transport'),
    accepts=('liquid',),
    requires=(),
    relationships=(DeviceRelationship('containment', 'water', 'holds', 'fill teapot', 'Zork II validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
