# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines first-class Plant semantics including plant-specific interactions and climbability.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""First-class Plant concept and plant-specific interactions.

A Plant is anything lexically/structurally suggestive of living botanical growth:
seed, seedling, sprout, flower, bush, vine, tree, beanstalk, fungus, and related
forms. Lexical recognition only creates a semantic candidate. Runtime evidence
(state change or resource consumption) proves that a particular Plant is a
stateful Actor worth deliberate return trips.
"""
from __future__ import annotations
from ..language.vocabulary import (
    CLIMBABLE_PLANT_NOUNS,
    PLANT_CULTIVATION_VERBS,
    PLANT_HARVEST_VERBS,
    PLANT_NOUNS,
    PLANT_PICK_VERBS,
    PLANT_WETTING_VERBS,
    contains_any,
)


# Purpose: Return whether plant text.
def is_plant_text(text: str) -> bool:
    """Return whether plant text applies to the supplied value."""
    return contains_any(text, PLANT_NOUNS)


# Climbable plant aliases are centralized in language.vocabulary.
CLIMBABLE_PLANT_ALIASES = CLIMBABLE_PLANT_NOUNS


# Purpose: Handle climbable aliases for this operation.
def climbable_aliases(text: str) -> list[str]:
    """Handle climbable aliases for this stage of the Interactive Fiction pipeline."""
    normalized = " ".join(str(text or "").casefold().replace("-", " ").split())
    out: list[str] = []
    for alias in CLIMBABLE_PLANT_ALIASES:
        if alias in normalized.split() or (" " in alias and alias in normalized):
            if alias not in out:
                out.append(alias)
    return out


# Purpose: Promote a non-structural botanical object to semantic_role='plant'.
def classify_node(node: dict) -> bool:
    """Promote a non-structural botanical object to semantic_role='plant'."""
    # Use the object's own stable name as the primary classifier. Runtime
    # transcript evidence is intentionally excluded: a room fixture may have a
    # refusal transcript that happens to mention a nearby plant, which must not
    # turn the fixture itself into a Plant.
    name = str(node.get("name") or "")
    if not is_plant_text(name):
        return False
    role = str(node.get("semantic_role") or "object")
    if role in {"room","portal","portal_candidate","container","supporter"}:
        return False
    # Earlier crawler revisions temporarily represented botanical actors as
    # character/environmental_actor solely for revisit scheduling. A strong
    # botanical object name now migrates that old representation to Plant.
    if role == "character" and str(node.get("character_kind") or "") not in {"", "environmental_actor"}:
        return False
    evidence = " ".join((name, str(node.get("plant_evidence") or "")))
    node["semantic_role"]="plant"
    node["plant_kind"]=str(node.get("plant_kind") or "plant")
    # Plants are stateful traversal candidates. A small plant may reject CLIMB
    # now, but the exact same structural object can later grow into a vine or
    # beanstalk; keeping the capability on the object guarantees that changed
    # VM states retry the traversal verb instead of treating growth as cosmetic.
    node["climbable"] = True
    # Plant care is an intentional generic IF mechanic. Every object promoted
    # to Plant is a candidate for WATER and, after a successful growth/state
    # change, PICK/HARVEST. These capabilities are semantic facts, not claims
    # that every story must accept every verb.
    node["waterable"] = True
    node["harvestable"] = True
    node["plant_evidence"]=" ".join(evidence.split())[:500]
    return True


# Purpose: Generate parser-supported botanical actions.
def actions(
    name: str,
    resources: list[str],
    containers: list[str],
    supported,
    *,
    water_resources: list[str] | None = None,
    water_containers: list[str] | None = None,
    post_water: bool = False,
) -> list[str]:
    """Generate parser-supported botanical actions.

    WATER/WET/POUR are emitted only when the current exact VM state actually
    carries a water capability. This prevents empty bottles or oil vessels from
    masquerading as water. After a demonstrated watering state change,
    PICK/HARVEST move to the front so growth can immediately expose fruit,
    seeds, or another portable puzzle object.
    """
    out=[]
    # Purpose: Add the requested value.
    def add(command: str):
        """Handle add for this stage of the Interactive Fiction pipeline."""
        command=" ".join(str(command or "").split())
        if command and command not in out:
            out.append(command)

    water_resources = list(water_resources or [])
    water_containers = list(water_containers or [])
    has_water = bool(water_resources or water_containers)

    if post_water:
        for verb in PLANT_HARVEST_VERBS:
            if supported(verb):
                add(f"{verb} {name}")

    if has_water:
        if supported("water"):
            add(f"water {name}")
        for container in water_containers[:6]:
            if supported("pour"): add(f"pour {container} on {name}")
            if supported("empty"): add(f"empty {container} on {name}")
            if supported("use"): add(f"use {container} on {name}")
        for resource in water_resources[:6]:
            if supported("pour"): add(f"pour {resource} on {name}")
            if supported("use"): add(f"use {resource} on {name}")
        for verb in PLANT_WETTING_VERBS:
            if supported(verb):
                add(f"{verb} {name}")

    for verb in PLANT_CULTIVATION_VERBS:
        if supported(verb):
            add(f"{verb} {name}")
    if not post_water:
        for verb in PLANT_PICK_VERBS:
            if supported(verb):
                add(f"{verb} {name}")
    if supported("climb"):
        add(f"climb {name}")
        add(f"climb up {name}")
    return out


# Purpose: A demonstrated state/resource change turns a Plant into persistent frontier work.
def should_promote_revisit(*, target_changed: bool, inventory_changed: bool, resource_changed: bool) -> bool:
    """A demonstrated state/resource change turns a Plant into persistent frontier work."""
    return bool(target_changed or inventory_changed or resource_changed)
