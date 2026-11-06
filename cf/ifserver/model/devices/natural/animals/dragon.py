#!/usr/bin/env python3
"""Dungeon-master Device: Dragon."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='dragon',
    name='Dragon',
    kind='creature',
    aliases=('dragon', 'huge green dragon'),
    provides=(),
    accepts=('combat', 'force'),
    requires=(),
    relationships=(DeviceRelationship('combat', 'bare hands', 'accepts', 'kill dragon', 'CCA validated transcript'), DeviceRelationship('combat', 'sword', 'accepts', 'attack dragon with sword', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
