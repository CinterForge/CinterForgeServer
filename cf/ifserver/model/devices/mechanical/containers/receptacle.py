#!/usr/bin/env python3
"""Dungeon-master Device: Receptacle."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='receptacle',
    name='Receptacle',
    kind='container',
    aliases=('receptacle',),
    provides=('containment',),
    accepts=('fuel',),
    requires=(),
    relationships=(DeviceRelationship('containment', 'newspaper', 'holds', 'put newspaper in receptacle', 'Zork II validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
