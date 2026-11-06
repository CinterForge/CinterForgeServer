#!/usr/bin/env python3
"""Dungeon-master Device: Sand."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='sand',
    name='Sand',
    kind='diggable_surface',
    aliases=('sand',),
    provides=('concealment',),
    accepts=('digging',),
    requires=(),
    relationships=(DeviceRelationship('digging', 'shovel', 'accepts', 'dig sand with shovel', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
