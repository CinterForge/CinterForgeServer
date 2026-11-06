#!/usr/bin/env python3
"""Dungeon-master Device: Treasure / Currency."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='treasure',
    name='Treasure / Currency',
    kind='value_device',
    aliases=('coins', 'bills', 'zorkmid', 'ruby', 'crown', 'stamp', 'necklace', 'portrait', 'violin', 'statuette', 'gold key', 'egg', 'eggs', 'diamond', 'emerald', 'rug', 'pearl', 'spices', 'jewelry', 'nugget', 'silver', 'pyramid'),
    provides=('value', 'payment'),
    accepts=('bank', 'recipient', 'case'),
    requires=(),
    relationships=(DeviceRelationship('payment', 'demon/thief/troll', 'provides', 'give/throw {device} to {target}', 'Validated CCA/Zork transactions'),),
    evidence_policy='relationship',
    notes='',
)
