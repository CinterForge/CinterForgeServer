#!/usr/bin/env python3
"""Dungeon-master Device: Purple Book."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='purple_book',
    name='Purple Book',
    kind='readable_container',
    aliases=('purple book',),
    provides=('knowledge', 'containment'),
    accepts=('open', 'read'),
    requires=(),
    relationships=(DeviceRelationship('knowledge', 'player', 'provides', 'open purple book', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
