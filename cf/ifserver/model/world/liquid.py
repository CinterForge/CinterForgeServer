# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Recognizes liquids and proven carried Fluid capabilities.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Liquid candidates and proven carried Fluid capabilities.

A Liquid is environmental evidence (water, oil, juice, soda, potion, fuel, etc.).
A Fluid is stronger runtime knowledge: the crawler has demonstrated that a
specific Liquid can be carried in a specific container. This distinction keeps
"there is water here" separate from "this VM state can deliver water elsewhere."
"""
from __future__ import annotations
from ..language.vocabulary import LIQUID_NOUNS, VESSEL_NOUNS, contains_any


# Purpose: Return whether liquid text.
def is_liquid_text(text: str) -> bool:
    """Return whether liquid text applies to the supplied value."""
    return contains_any(text, LIQUID_NOUNS)


# Purpose: Return whether vessel text.
def is_vessel_text(text: str) -> bool:
    """Return whether vessel text applies to the supplied value."""
    return contains_any(text, VESSEL_NOUNS)


# Purpose: Classify node.
def classify_node(node: dict) -> bool:
    # Classify the object's stable name, not arbitrary refusal/LOOK transcript
    # text, so a room that merely mentions water is not itself labeled Liquid.
    """Classify node into the semantic category used by reasoning."""
    evidence=str(node.get("name") or "")
    if not is_liquid_text(evidence):
        return False
    if str(node.get("semantic_role") or "object") in {"room","portal","portal_candidate","container","supporter","character","plant"}:
        return False
    node["semantic_role"]="liquid"
    node["liquid_state"]=str(node.get("liquid_state") or "environmental")
    node["liquid_evidence"]=" ".join(evidence.split())[:500]
    return True


# Purpose: Mark a container as a liquid/water-carrying capability.
def annotate_vessel_node(node: dict) -> bool:
    """Mark a container as a liquid/water-carrying capability.

    This is capability metadata, not a claim about its current contents. A
    bottle, flask, bucket, etc. can carry water; exact VM inventory state still
    decides whether it is currently full of water.
    """
    name = str(node.get("name") or "")
    if not is_vessel_text(name):
        return False
    role = str(node.get("semantic_role") or "object")
    if role not in {"container", "object"}:
        return False
    node["liquid_container"] = True
    node["water_container"] = True
    node["liquid_container_evidence"] = "vessel vocabulary"
    return True


# Purpose: Probe each known vessel with parser-supported transfer phrasings.
def container_actions(liquid_name: str, containers: list[str], supported) -> list[str]:
    """Probe each known vessel with parser-supported transfer phrasings."""
    out=[]
    # Purpose: Add the requested value.
    def add(command):
        """Handle add for this stage of the Interactive Fiction pipeline."""
        command=" ".join(str(command or "").split())
        if command and command not in out: out.append(command)
    for container in containers[:12]:
        if supported("fill"):
            add(f"fill {container} with {liquid_name}")
            add(f"fill {container}")
        if supported("put"): add(f"put {liquid_name} in {container}")
        if supported("pour"): add(f"pour {liquid_name} into {container}")
        if supported("take"): add(f"take {liquid_name} in {container}")
        if supported("get"): add(f"get {liquid_name} in {container}")
    return out


# Purpose: Describe a proven transferable liquid/container capability.
def fluid_capability(liquid_name: str, container_name: str) -> dict:
    """Describe a proven transferable liquid/container capability."""
    return {"kind":"fluid","resource":liquid_name,"container":container_name,"priority":"actor_frontier"}
