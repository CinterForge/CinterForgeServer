#!/usr/bin/env python3
"""Dungeon-master Device: Cage."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='cage',
    name='Cage',
    kind='container',
    aliases=('cage', 'wicker cage'),
    provides=('containment', 'capture'),
    accepts=('creature',),
    requires=(),
    relationships=(DeviceRelationship('capture', 'creature', 'provides', 'get {creature}', 'CCA validated bird/cage capture relationship'), DeviceRelationship('containment', 'bird', 'holds', 'get bird', 'CCA validated transcript'),) if True else (),
    evidence_policy='semantic',
    notes='',
)
