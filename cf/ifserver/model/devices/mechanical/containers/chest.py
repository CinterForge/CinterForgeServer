#!/usr/bin/env python3
"""Dungeon-master Device: Chest."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='chest',
    name='Chest',
    kind='container',
    aliases=('chest',),
    provides=('containment',),
    accepts=('open', 'tether'),
    requires=(),
    relationships=(DeviceRelationship('containment', 'treasure', 'provides', 'open chest', 'Zork II validated transcript'), DeviceRelationship('tether', 'rope', 'accepts', 'tie chest to rope', 'Zork III validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
