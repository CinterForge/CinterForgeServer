#!/usr/bin/env python3
"""Dungeon-master Device: Machine."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='machine',
    name='Machine',
    kind='transformer',
    aliases=('machine', 'gold machine'),
    provides=('transformation', 'transport', 'actuation'),
    accepts=('input', 'coal', 'dial', 'button', 'player'),
    requires=(),
    relationships=(DeviceRelationship('transformation', 'coal', 'provides', 'put coal in machine; turn switch', 'Zork I validated transcript'), DeviceRelationship('transport', 'player', 'provides', 'turn dial; sit; push button', 'Zork III validated transcript')),
    evidence_policy='relationship',
    notes='',
)
