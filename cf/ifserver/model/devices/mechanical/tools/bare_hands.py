#!/usr/bin/env python3
"""Dungeon-master Device: Bare Hands."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='bare_hands',
    name='Bare Hands',
    kind='player_capability',
    aliases=('bare hands', 'hands'),
    provides=('combat', 'force'),
    accepts=('creature',),
    requires=(),
    relationships=(DeviceRelationship('combat', 'dragon', 'provides', 'kill dragon', 'CCA validated transcript explicitly confirms bare hands'),),
    evidence_policy='relationship',
    notes='',
)
