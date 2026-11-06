#!/usr/bin/env python3
"""Dungeon-master Device: Magic Words."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='magic_words',
    name='Magic Words',
    kind='knowledge_device',
    aliases=('xyzzy', 'plugh', 'plover', 'fee', 'fie', 'foe', 'foo', 'ulysses', 'echo', 'pray'),
    provides=('transport', 'transformation', 'knowledge'),
    accepts=('learned_word',),
    requires=(),
    relationships=(),
    evidence_policy='relationship',
    notes='Commands are valid only after story evidence teaches/permits them; vocabulary alone is not a walkthrough.',
)
