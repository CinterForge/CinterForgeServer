#!/usr/bin/env python3
"""Dungeon-master Device: Golden Chain."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='chain',
    name='Golden Chain',
    kind='lockable_restraint',
    aliases=('chain', 'golden chain'),
    provides=('restraint', 'tether'),
    accepts=('unlock',),
    requires=(),
    relationships=(DeviceRelationship('unlock', 'set of keys', 'accepts', 'unlock chain with keys', 'CCA validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
