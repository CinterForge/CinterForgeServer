#!/usr/bin/env python3
"""Dungeon-master Device: Paper / Label / Card."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='paper_clue',
    name='Paper / Label / Card',
    kind='readable',
    aliases=('paper', 'label', 'card', 'magazine'),
    provides=('knowledge',),
    accepts=('read',),
    requires=(),
    relationships=(DeviceRelationship('knowledge', 'player', 'provides', 'read {device}', 'Validated CCA/Zork clue-reading commands'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
