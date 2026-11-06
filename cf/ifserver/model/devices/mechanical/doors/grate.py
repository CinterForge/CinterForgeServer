#!/usr/bin/env python3
"""Dungeon-master Device: Steel Grate."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='grate',
    name='Steel Grate',
    kind='lockable_boundary',
    aliases=('grate', 'steel grate'),
    provides=('access',),
    accepts=('unlock', 'open'),
    requires=(),
    relationships=(DeviceRelationship('unlock', 'set of keys', 'accepts', 'unlock grate with keys', 'CCA validated transcript'), DeviceRelationship('access', 'below the grate', 'provides', 'open grate; down', 'CCA validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
