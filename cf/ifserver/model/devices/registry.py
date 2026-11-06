#!/usr/bin/env python3
"""Evidence-bounded conversion from world semantics to shared Device profiles."""
from __future__ import annotations

from typing import Any, Iterable

from .core.base import DeviceDefinition, DeviceProfile, DeviceRequirement
from .core.catalog import DEVICE_DEFINITIONS, get_device_definition
from .core import capabilities as cap
from ..character import is_character_text
from ..world.container import is_container_text, is_vessel_text
from ..world.light import is_light_text
from ..world.liquid import is_liquid_text
from ..world.plant import climbable_aliases, is_plant_text
from ..world.tool import is_tool_text
from ..world.weapon import is_weapon_text


def _norm(value: Any) -> str:
    return " ".join(str(value or "").split())


def _uniq(values: Iterable[str]) -> tuple[str, ...]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        value = _norm(value).casefold()
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return tuple(out)


def _definition_matches(name: str) -> tuple[DeviceDefinition, ...]:
    value = _norm(name).casefold()
    if not value:
        return ()
    rows: list[DeviceDefinition] = []
    for definition in DEVICE_DEFINITIONS:
        aliases = tuple(_norm(alias).casefold() for alias in definition.aliases)
        if value == _norm(definition.name).casefold() or value in aliases:
            rows.append(definition)
    return tuple(rows)


def profile_from_node(node: dict[str, Any]) -> DeviceProfile | None:
    """Project one known world node into the Device capability vocabulary.

    Concrete Device source modules supply explicit dungeon-master relationships,
    while this projection remains evidence bounded.  Definitions whose policy is
    ``relationship``/``runtime`` do not grant their target-bound capabilities by
    noun name alone; those are added when the graph/VM proves the relationship.
    """
    name = _norm(node.get("name"))
    if not name:
        return None
    role = _norm(node.get("semantic_role") or "object").casefold()
    provides: list[str] = []
    accepts: list[str] = []
    requirements: list[DeviceRequirement] = []
    evidence: list[dict[str, Any]] = []

    # Generic semantic projection remains useful for unseen stories.
    if is_light_text(name) or bool(node.get("provides_light")):
        provides.append(cap.LIGHT)
        for required in node.get("required_items", []) or []:
            required = _norm(required)
            if required:
                requirements.append(DeviceRequirement(cap.POWER, required, "runtime light dependency"))
    if role == "container" or is_container_text(name):
        provides.append(cap.CONTAINMENT)
        accepts.extend(("device", "creature"))
        if bool(node.get("liquid_container")) or is_vessel_text(name):
            provides.append(cap.FLUID_TRANSPORT)
            accepts.append("liquid")
    if role == "liquid" or is_liquid_text(name):
        accepts.append("container")
    if role == "plant" or is_plant_text(name):
        if bool(node.get("climbable")) or climbable_aliases(name):
            provides.append(cap.CLIMBABLE)
        accepts.extend((cap.GROWTH, "water"))
    if role == "character" or is_character_text(name):
        accepts.extend((cap.PACIFY, cap.COMFORT, cap.COMBAT, cap.VALUE))
    if is_weapon_text(name):
        provides.append(cap.COMBAT)
    if is_tool_text(name):
        provides.append(cap.ACTUATION)
    attrs = {str(v).casefold() for v in node.get("attributes", []) or []}
    if "lockable" in attrs:
        accepts.append(cap.UNLOCK)
        provides.append(cap.ACCESS)

    # Apply concrete definitions only where their evidence policy allows noun/
    # semantic classification to establish the capability safely.  Target-bound
    # relations (keys, food-for-specific-creature, magic tools, etc.) are exposed
    # in source but activated below from structural/runtime evidence.
    matched = _definition_matches(name)
    kind = role or "device"
    for definition in matched:
        if definition.kind and kind in {"", "object", "device"}:
            kind = definition.kind
        accepts.extend(definition.accepts)
        if definition.evidence_policy in {"semantic", "structural"}:
            provides.extend(definition.provides)
            requirements.extend(definition.requires)
            evidence.append({"kind": "device_definition", "device_id": definition.device_id, "policy": definition.evidence_policy})

    if not (provides or accepts or requirements or matched or role in {"plant", "character", "container", "liquid"}):
        return None
    return DeviceProfile(
        name=name,
        kind=kind,
        provides=_uniq(provides),
        requires=tuple(requirements),
        accepts=_uniq(accepts),
        state={"node_id": node.get("id"), "semantic_role": role, "device_ids": tuple(d.device_id for d in matched)},
        evidence=tuple(evidence),
    )


def profiles_from_graph(graph: dict[str, Any]) -> tuple[DeviceProfile, ...]:
    """Project graph nodes plus authoritative relationships into Devices."""
    nodes = [node for node in graph.get("nodes", []) or [] if isinstance(node, dict)]
    by_object_number = {
        int(node["object_number"]): node
        for node in nodes
        if isinstance(node.get("object_number"), int)
    }
    profiles_by_id: dict[str, DeviceProfile] = {}
    unkeyed_rows: list[DeviceProfile] = []
    for node in nodes:
        profile = profile_from_node(node)
        if profile is None:
            continue
        node_id = str(node.get("id") or "")
        if node_id:
            profiles_by_id[node_id] = profile
        else:
            unkeyed_rows.append(profile)

    # Structural lock -> matching key relationship.  This is the canonical
    # example of a Device capability that must not be inferred from its noun.
    for portal in nodes:
        attrs = {str(v).casefold() for v in portal.get("attributes", []) or []}
        key_number = portal.get("key_object_number")
        key_name = _norm(portal.get("key_name"))
        if "lockable" not in attrs or (not isinstance(key_number, int) and not key_name):
            continue
        provider_node = by_object_number.get(key_number) if isinstance(key_number, int) else None
        if provider_node is None and key_name:
            matches = [node for node in nodes if _norm(node.get("name")).casefold() == key_name.casefold()]
            if len(matches) == 1:
                provider_node = matches[0]
        if provider_node is None:
            continue
        provider_id = str(provider_node.get("id") or "")
        profile = profiles_by_id.get(provider_id) or profile_from_node(provider_node)
        if profile is None:
            profile = DeviceProfile(name=_norm(provider_node.get("name")), kind="tool")
        target = _norm(portal.get("name"))
        evidence = tuple(profile.evidence) + ({
            "kind": "structural_key_relationship",
            "capability": cap.UNLOCK,
            "target": target,
            "portal_id": portal.get("id"),
        },)
        state = dict(profile.state)
        unlock_targets = list(state.get("unlock_targets") or [])
        if target and target.casefold() not in {str(v).casefold() for v in unlock_targets}:
            unlock_targets.append(target)
        state["unlock_targets"] = tuple(unlock_targets)
        profile = DeviceProfile(
            name=profile.name,
            kind=profile.kind,
            provides=_uniq((*profile.provides, cap.UNLOCK)),
            requires=profile.requires,
            accepts=profile.accepts,
            state=state,
            evidence=evidence,
        )
        if provider_id:
            profiles_by_id[provider_id] = profile
        else:
            unkeyed_rows.append(profile)

    rows: list[DeviceProfile] = []
    emitted: set[str] = set()
    for node in nodes:
        node_id = str(node.get("id") or "")
        profile = profiles_by_id.get(node_id)
        if profile is not None and node_id not in emitted:
            rows.append(profile)
            emitted.add(node_id)
    rows.extend(unkeyed_rows)
    return tuple(rows)


def providers(profiles: Iterable[DeviceProfile], capability: str) -> tuple[DeviceProfile, ...]:
    return tuple(profile for profile in profiles if profile.provides_capability(capability))


__all__ = [
    "DEVICE_DEFINITIONS", "get_device_definition", "profile_from_node",
    "profiles_from_graph", "providers",
]

_GENERIC_RELATION_TARGETS = frozenset({
    "", "target", "world", "player", "creature", "boundary", "lockable boundary",
    "mechanism", "environment", "recipient", "fuel", "input", "device", "object",
    "container", "anchor", "stand", "machine", "passage", "contents", "ground",
})


def _target_matches(relationship_target: str, target: str) -> bool:
    rel = _norm(relationship_target).casefold()
    wanted = _norm(target).casefold()
    if not wanted or rel in _GENERIC_RELATION_TARGETS:
        return True
    if rel == wanted:
        return True
    rel_words = {v for v in rel.replace('/', ' ').replace('-', ' ').split() if len(v) > 2}
    wanted_words = {v for v in wanted.replace('/', ' ').replace('-', ' ').split() if len(v) > 2}
    return bool(rel_words and wanted_words and rel_words.intersection(wanted_words))


def relationship_actions(
    profiles: Iterable[DeviceProfile], capability: str, *, target: str = "",
    inventory: Iterable[str] = (),
) -> tuple[str, ...]:
    """Return evidence-backed command shapes for a Puzzle capability requirement.

    This function never invents parser grammar.  It only instantiates command
    shapes explicitly recorded on Device source cards, and only when the concrete
    world profile is linked to that Device definition.  Unknown placeholders are
    rejected rather than guessed.
    """
    wanted = _norm(capability).casefold()
    carried = {_norm(v).casefold() for v in inventory if _norm(v)}
    out: list[str] = []
    seen: set[str] = set()
    for profile in profiles:
        ids = tuple(str(v) for v in (profile.state.get("device_ids") or ()) if str(v))
        for device_id in ids:
            definition = get_device_definition(device_id)
            if definition is None:
                continue
            for relation in definition.relationships:
                if _norm(relation.capability).casefold() != wanted:
                    continue
                if not _target_matches(relation.target, target):
                    continue
                shape = _norm(relation.command_shape)
                if not shape:
                    continue
                # Some creature relationships name the required provider as the
                # relationship target (for example a weapon or Bare Hands).  Do
                # not offer a weapon-backed command unless that portable provider
                # is actually carried. Player capabilities such as Bare Hands are
                # intrinsically available and therefore need no inventory object.
                provider_id = _norm(relation.target).casefold().replace(" ", "_").replace("-", "_")
                provider_definition = get_device_definition(provider_id)
                if provider_definition is not None and provider_definition.kind != "player_capability":
                    provider_names = {
                        _norm(provider_definition.name).casefold(),
                        *(_norm(v).casefold() for v in provider_definition.aliases),
                    }
                    if provider_names and not carried.intersection(provider_names):
                        continue
                # Portable/provider relationships are safest when the provider is
                # actually carried.  World fixtures/creatures/controls are allowed
                # to remain in-place.  This is a guard, not a portability ontology.
                if carried and profile.kind not in {
                    "boundary", "lockable_boundary", "lockable_restraint", "control",
                    "control_bank", "placement_target", "environment_device",
                    "transport_machine", "transformable_fixture", "creature",
                    "container_creature", "anchor", "closure", "diggable_surface",
                    "hidden_boundary", "teleport_fixture", "exchange_machine",
                }:
                    pname = profile.name.casefold()
                    aliases = {_norm(v).casefold() for v in definition.aliases}
                    if pname not in carried and not carried.intersection(aliases):
                        continue
                rendered = shape.replace("{device}", profile.name)
                if target:
                    rendered = rendered.replace("{target}", target)
                    for placeholder in (
                        "creature", "recipient", "environment", "boundary", "fuel",
                        "input", "object", "anchor", "mechanism", "ground",
                    ):
                        rendered = rendered.replace("{" + placeholder + "}", target)
                # A source card may intentionally retain more specific placeholders
                # (e.g. {sphere}/{stand}); those need exact runtime binding and are
                # therefore not emitted by this generic helper.
                for action in (part.strip() for part in rendered.split(';')):
                    if not action or '{' in action or '}' in action:
                        continue
                    key = action.casefold()
                    if key not in seen:
                        seen.add(key)
                        out.append(action)
    return tuple(out)


__all__ = [
    "DEVICE_DEFINITIONS", "get_device_definition", "profile_from_node",
    "profiles_from_graph", "providers", "relationship_actions",
]
