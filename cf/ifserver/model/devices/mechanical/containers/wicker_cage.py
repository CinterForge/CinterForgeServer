#!/usr/bin/env python3
"""Dungeon-master Device: Wicker Cage."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='wicker_cage',
    name='Wicker Cage',
    kind='container',
    aliases=('cage', 'wicker cage'),
    provides=('containment', 'capture'),
    accepts=('creature',),
    requires=(),
    relationships=(DeviceRelationship('capture', 'creature', 'provides', 'get {creature}', 'CCA validated bird/cage capture relationship'), DeviceRelationship('containment', 'bird', 'holds', 'get bird', 'CCA validated transcript'),),
    evidence_policy='semantic',
    notes='',
)
