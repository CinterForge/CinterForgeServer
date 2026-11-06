#!/usr/bin/env python3
"""Dungeon-master Device: Bottle."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bottle',
    name='Bottle',
    kind='container',
    aliases=('bottle', 'small bottle', 'glass bottle'),
    provides=('containment', 'fluid_transport'),
    accepts=('liquid',),
    requires=(),
    relationships=(DeviceRelationship('containment', 'water', 'holds', 'fill bottle', 'CCA/Zork I validated transcripts'), DeviceRelationship('containment', 'oil', 'holds', 'fill bottle', 'CCA validated transcript')),
    evidence_policy='semantic',
    notes='',
)
