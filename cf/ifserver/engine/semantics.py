# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Connects reusable model, world, language, and reasoning semantics to concrete runtime command generation.
# It turns observed objects, actors, clues, capabilities, and state into evidence-backed actions and obligations.
# This file should orchestrate generic semantics rather than accumulate story-specific solution scripts.
# =============================================================================

"""Generate semantic puzzle and interaction actions from vocabulary, object roles, hypotheses, and current runtime state.

Architecture notes:
- Canonical solver/runtime state remains the source of truth.
- Persisted references should remain portable and relative to the story output tree.
- Presentation data may describe state but must never become a second mutable model.
- Authoritative VM mutation stays on the designated single-writer traversal path.
"""

from __future__ import annotations

# Purpose: Handle plant recently watered for this operation.
def _plant_recently_watered(graph: dict[str, Any], plant_node: dict[str, Any]) -> bool:
    """Handle plant recently watered for this stage of the Interactive Fiction pipeline."""
    actor_id = str(plant_node.get("id") or "")
    rec = ((graph.get("analysis") or {}).get("stateful_actor_rooms") or {}).get(actor_id) or {}
    head = str(rec.get("last_action") or "").casefold().split(" ", 1)[0]
    return head in PLANT_WATERING_ACTION_VERBS


# Purpose: Return explicit water resources and currently water-filled containers.
def _plant_water_state(graph: dict[str, Any], probe: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return explicit water resources and currently water-filled containers."""
    inventory = _inventory_names(probe)
    water_resources = [item for item in inventory if "water" in item.casefold()]
    water_containers = [
        str(v.get("container") or "")
        for v in _inventory_vessel_states(graph, probe)
        if "water" in str(v.get("content") or "").casefold()
    ]
    return (
        [v for i, v in enumerate(water_resources) if v and v not in water_resources[:i]],
        [v for i, v in enumerate(water_containers) if v and v not in water_containers[:i]],
    )


# Purpose: Generate bounded, parser-driven actions for stateful world puzzles.
def _stateful_puzzle_actions(graph: dict[str, Any], probe: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Generate bounded, parser-driven actions for stateful world puzzles.

    This stays deliberately generic. It does not know any story solution.
    Instead it covers two common IF relationships that ordinary verb/noun
    probing misses:

    * animate object + carried container/animate object (capture, release,
      show/give/use/throw), and
    * mutable environmental object + carried container/resource (fill,
      pour/empty/use).

    Because traversal state ids include the exact VM state, these actions become
    eligible again after a meaningful world-state change. That permits
    sequences such as refill -> revisit -> apply -> observe -> repeat without
    hardcoding a walkthrough.
    """
    dictionary = set(_dictionary_words(graph))
    parser_verbs = _dictionary_verbs(graph)
    visible = _visible_structural_objects(graph, probe)
    available = _available_object_names(graph, probe)
    carried_containers = _carried_container_names(graph, probe)
    logistics = _ensure_logistics(graph, probe)

    static_nodes = [
        node for node in graph.get("nodes", [])
        if node.get("type") == "object" and node.get("semantic_role") != "room"
    ]

    # Inventory prose often decorates a vessel with its current contents
    # ("small bottle of water"). Augment the normal carried-container match
    # with a conservative phrase containment check so the structural vessel is
    # still addressable by its stable parser noun.
    inventory_phrases = _inventory_names(probe)
    for node in static_nodes:
        if str(node.get("semantic_role") or "") != "container":
            continue
        stable_name = _normalized_object_name(str(node.get("name") or ""))
        if not stable_name:
            continue
        stable_l = stable_name.casefold()
        if any(stable_l in phrase.casefold() or phrase.casefold() in stable_l for phrase in inventory_phrases):
            if stable_name not in carried_containers:
                carried_containers.append(stable_name)

    # Purpose: Handle role for name for this operation.
    def role_for_name(name: str) -> str:
        """Handle role for name for this stage of the Interactive Fiction pipeline."""
        for node in static_nodes:
            if _name_matches(str(node.get("name") or ""), name):
                return str(node.get("semantic_role") or "object")
        return "object"

    # Purpose: Handle recognized for this operation.
    def recognized(verb: str) -> bool:
        """Handle recognized for this stage of the Interactive Fiction pipeline."""
        head = verb.split()[0].casefold()
        if head not in KNOWN_INTERACTION_VERBS:
            return False
        return _verb_is_supported(graph, head)

    actions: list[str] = []
    plans: list[dict[str, Any]] = []

    power_actions, power_plans = powered_device_actions(graph, available, recognized)
    actions.extend(power_actions)
    plans.extend(power_plans)

    # Purpose: Add the requested value.
    def add(command: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        command = re.sub(r"\s+", " ", str(command or "")).strip()
        if not command or command in actions:
            return
        # A successful refill creates a different exact VM state, but it must
        # not resurrect a fluid application already proven to do nothing except
        # consume that resource in the same visible world state. Plants are
        # deliberately exempt in _ineffective_fluid_application_key().
        if _fluid_application_known_ineffective(graph, probe, command):
            return
        actions.append(command)

    # Learned score repositories are active obligations, not passive memory.
    # Once SCORE deltas prove that depositing Treasure/Value in a room/container
    # advances completion, route later unresolved carried treasure back there.
    scoring = (graph.get("analysis") or {}).get("scoring") or {}
    destinations = list(scoring.get("destinations") or ())
    unresolved_values = [
        item for item in available
        if _is_value_item(graph, item) and _value_item_has_unresolved_score_obligation(graph, item)
    ]
    if unresolved_values and destinations:
        current_room = _static_room_for_probe(graph, probe) or {}
        current_room_id = str(current_room.get("id") or probe.get("structural_room_id") or "")
        current_room_name = _normalized_object_name(str(current_room.get("name") or _room_label(str(probe.get("observation") or ""))))
        for destination in destinations[:4]:
            destination_name = _normalized_object_name(str(destination.get("room") or ""))
            container_name = _normalized_object_name(str(destination.get("container") or ""))
            destination_id = ""
            for room_node in graph.get("nodes", []) or []:
                if not (
                    room_node.get("type") == "room"
                    or (room_node.get("type") == "object" and str(room_node.get("semantic_role") or "") == "room")
                ):
                    continue
                candidate_name = _normalized_object_name(str(room_node.get("name") or ""))
                if destination_name and _name_matches(candidate_name, destination_name):
                    destination_id = str(room_node.get("id") or "")
                    break
            if destination_name and (
                _name_matches(current_room_name, destination_name)
                or (destination_id and destination_id == current_room_id)
            ):
                for item in unresolved_values[:4]:
                    action = str(destination.get("action") or "drop").casefold()
                    if container_name and action in CONTAINER_DEPOSIT_VERBS:
                        if recognized(action):
                            prep = "into" if action == "insert" else "in"
                            add(f"{action} {item} {prep} {container_name}")
                    elif recognized("drop"):
                        add(f"drop {item}")
                plans.append({
                    "kind": "treasure_scoring_deposit",
                    "destination": destination_name,
                    "container": container_name,
                    "items": unresolved_values[:4],
                })
                break
            if destination_id and current_room_id:
                route = _proven_room_path_actions(graph, current_room_id, destination_id)
                if route:
                    add(str(route[0]))
                    plans.append({
                        "kind": "treasure_scoring_route",
                        "destination": destination_name,
                        "route": list(route),
                        "items": unresolved_values[:4],
                    })
                    break

    visible_actors = [
        node for node in visible
        if (
            str(node.get("semantic_role") or "") == "character"
            or is_character_text(str(node.get("name") or ""))
        )
    ]
    environmental_targets = [
        node for node in visible
        if (
            str(node.get("semantic_role") or "") in {"object", "fixture", "supporter", "plant"}
        )
        and not _looks_structural_fixture_name(str(node.get("name") or ""))
    ]
    # Mirror the semantic graph's observation-only objects into puzzle targeting.
    # They are runtime evidence even when compiler structure cannot identify them.
    for observed_name in _observed_action_target_names(graph, probe):
        if all(
            not _name_matches(observed_name, str(node.get("name") or ""))
            for node in environmental_targets
        ):
            environmental_targets.append({
                "id": f"runtime-observed:{observed_name}",
                "type": "object",
                "name": observed_name,
                "semantic_role": "object",
                "runtime_observed": True,
            })

    # A character whose state changed after feeding/freeing can become a mobile
    # puzzle capability.  If that same actor is visible with another character,
    # try bounded actor-on-actor interactions before broad generic probing.
    # This covers tame/freed companion mechanics without naming any creature.
    relationships = (graph.get("analysis") or {}).get("character_relationships") or {}
    visible_actor_names = [
        _normalized_object_name(str(node.get("name") or ""))
        for node in visible_actors
        if _normalized_object_name(str(node.get("name") or ""))
    ]
    for rel in relationships.values():
        if not isinstance(rel, dict) or relationship_priority(str(rel.get("state") or "")) <= 0:
            continue
        actor_name = _normalized_object_name(str(rel.get("name") or ""))
        if not actor_name or not any(_name_matches(actor_name, seen) for seen in visible_actor_names):
            continue
        for blocker in visible_actor_names:
            if _name_matches(actor_name, blocker):
                continue
            if recognized("use"):
                add(f"use {actor_name} on {blocker}")
            if recognized("show"):
                add(f"show {actor_name} to {blocker}")
            if recognized("throw"):
                add(f"throw {actor_name} at {blocker}")
                add(f"throw {actor_name}")
            if recognized("release"):
                add(f"release {actor_name}")
        plans.append({
            "kind": "character_capability_candidate",
            "actor": actor_name,
            "state": str(rel.get("state") or ""),
            "targets": [v for v in visible_actor_names if not _name_matches(v, actor_name)],
        })

    # Animate objects are normally classified as characters, so the generic
    # collection invariant intentionally does not TAKE them. Some IF puzzles,
    # however, make a creature portable/capturable. Give each visible actor a
    # bounded acquisition probe here rather than making every character in the
    # game globally collectible. Container-assisted forms are especially
    # important because some parsers require the carried cage/vessel to make
    # the acquisition legal.
    for actor in visible_actors[:4]:
        actor_name = _normalized_object_name(str(actor.get("name") or ""))
        if not actor_name:
            continue
        # Characters/creatures get an explicit interaction vocabulary.  These
        # are cheap, high-value probes and should not depend on a game exposing
        # a TAKE-like acquisition path.
        if recognized("examine"):
            add(f"examine {actor_name}")
        if recognized("distract"):
            add(f"distract {actor_name}")
        if recognized("catch"):
            add(f"catch {actor_name}")
        if recognized("capture"):
            add(f"capture {actor_name}")
        if recognized("take"):
            add(f"take {actor_name}")
        if recognized("get"):
            add(f"get {actor_name}")

        for container in carried_containers[:4]:
            if recognized("take"):
                add(f"take {actor_name} with {container}")
            if recognized("get"):
                add(f"get {actor_name} with {container}")
            if recognized("put"):
                add(f"put {actor_name} in {container}")
            if recognized("insert"):
                add(f"insert {actor_name} into {container}")
            if recognized("catch"):
                add(f"catch {actor_name} in {container}")
                add(f"catch {actor_name} with {container}")
            if recognized("capture"):
                add(f"capture {actor_name} in {container}")
                add(f"capture {actor_name} with {container}")

        plans.append({
            "kind": "animate_acquisition_candidate",
            "target": actor_name,
            "containers": carried_containers[:4],
        })

    # If an animate object is available directly or inside a carried container,
    # it is a strong candidate for interacting with another visible actor.
    for item in available[:12]:
        item_name = _normalized_object_name(item)
        if not item_name or role_for_name(item_name) != "character":
            continue
        rec = next(
            (
                r for r in logistics.get("items", {}).values()
                if _name_matches(str(r.get("name") or ""), item_name)
            ),
            None,
        )
        parent = _normalized_object_name(str((rec or {}).get("container") or ""))
        contained = bool(rec and rec.get("status") == "contained" and parent)

        # If a portable animate object is currently carried/addressable and
        # another animate actor/blocker is visible, DROP is a high-value generic
        # creature-on-creature probe regardless of whether the logistics ledger
        # currently remembers the creature as loose inventory or contained.
        # Inventory text is intentionally flattened by _inventory_object_phrases,
        # so restored VM snapshots can legitimately lose containment ancestry
        # while still proving the creature is available.  Do not let that
        # bookkeeping detail suppress the action that may release the creature
        # into the room.  RELEASE/FREE remain containment-specific.
        if visible_actors:
            if recognized("drop"):
                add(f"drop {item_name}")
            if contained and recognized("release"):
                add(f"release {item_name}")
            if contained and recognized("free"):
                add(f"free {item_name}")

        for actor in visible_actors[:4]:
            actor_name = _normalized_object_name(str(actor.get("name") or ""))
            if not actor_name or _name_matches(actor_name, item_name):
                continue
            if recognized("show"):
                add(f"show {item_name} to {actor_name}")
            if recognized("give"):
                add(f"give {item_name} to {actor_name}")
            if recognized("use"):
                add(f"use {item_name} on {actor_name}")
            if recognized("throw"):
                add(f"throw {item_name} at {actor_name}")

        if contained:
            if recognized("release"):
                add(f"release {item_name}")
            if recognized("free"):
                add(f"free {item_name}")
            if recognized("remove"):
                add(f"remove {item_name} from {parent}")
            if recognized("take"):
                add(f"take {item_name} from {parent}")
            if recognized("drop"):
                add(f"drop {item_name}")
            plans.append({
                "kind": "contained_animate_release_candidate",
                "object": item_name,
                "container": parent,
                "visible_actors": [
                    _normalized_object_name(str(v.get("name") or ""))
                    for v in visible_actors[:4]
                ],
            })

    # Only vessel-like containers get liquid-resource operations. A cage, box,
    # sack, etc. remains useful for containment but must not become FILL/POUR
    # noise merely because it has the generic Z-machine container attribute.
    liquid_containers = [
        name for name in carried_containers
        if is_vessel_text(name)
    ]
    water_resources, water_containers = _plant_water_state(graph, probe)

    # Carried liquid vessels get one FILL attempt in each exact VM state. A
    # successful fill produces a new state, so the same vessel can be refilled
    # later after its contents have been applied elsewhere.
    for container in liquid_containers[:4]:
        if recognized("fill"):
            add(f"fill {container}")

    # Apply carried vessels/resources to visible mutable environment.
    resource_like: list[str] = []
    for item in available:
        role = role_for_name(item)
        item_l = item.casefold()
        if any(_name_matches(item, vessel) for vessel in liquid_containers) or is_liquid_text(item_l):
            if item not in resource_like:
                resource_like.append(item)

    for target in environmental_targets[:6]:
        target_name = _normalized_object_name(str(target.get("name") or ""))
        if not target_name:
            continue
        # A successful watering state change is a strong signal to harvest
        # immediately before generic inventory-on-environment churn consumes the
        # next service slot. This is the deliberate WATER -> HARVEST plant loop.
        if str(target.get("semantic_role") or "") == "plant" and _plant_recently_watered(graph, target):
            for verb in PLANT_HARVEST_VERBS:
                if recognized(verb):
                    add(f"{verb} {target_name}")
        for item in resource_like[:6]:
            if _name_matches(item, target_name):
                continue
            if recognized("pour"):
                add(f"pour {item} on {target_name}")
            if recognized("empty"):
                add(f"empty {item} on {target_name}")
            if recognized("use"):
                add(f"use {item} on {target_name}")

        # Some parsers expose a liquid itself as a verb (WATER <object>,
        # OIL <object>). Do not infer that every such parser verb is available
        # merely because *some* fluid is carried. In the bad refill loop a
        # water-filled bottle caused both WATER and OIL to be generated against
        # every target. Tie these implicit-resource verbs to evidence for the
        # matching carried fluid. WET/WASH are water-family operations.
        resource_text = " ".join(resource_like).casefold()
        implicit_fluid_verbs: list[str] = []
        if "water" in resource_text:
            implicit_fluid_verbs.extend(WATER_IMPLICIT_RESOURCE_VERBS)
        if "oil" in resource_text:
            implicit_fluid_verbs.append("oil")
        for verb in implicit_fluid_verbs:
            if verb in parser_verbs and recognized(verb):
                add(f"{verb} {target_name}")

        if str(target.get("semantic_role") or "") == "plant":
            post_water = _plant_recently_watered(graph, target)
            for command in plant_actions(
                target_name, resource_like, liquid_containers, recognized,
                water_resources=water_resources,
                water_containers=water_containers,
                post_water=post_water,
            ):
                add(command)
            # A mutable plant's printed noun can change with growth even though
            # the compiler object identity remains the same. Harvest mature
            # climbable aliases from this exact room observation so WATER ->
            # BEANSTALK transitions immediately expose CLIMB BEANSTALK/STALK.
            for plant_alias in plant_climbable_aliases(str(probe.get("observation") or "")):
                if not _name_matches(plant_alias, target_name):
                    for command in plant_actions(
                        plant_alias, resource_like, liquid_containers, recognized,
                        water_resources=water_resources,
                        water_containers=water_containers,
                        post_water=post_water,
                    ):
                        if command.casefold().startswith("climb "):
                            add(command)
            plans.append({
                "kind": "plant_actor_candidate",
                "target": target_name,
                "resources": resource_like[:6],
                "containers": liquid_containers[:4],
                "waterable": bool(target.get("waterable", True)),
                "water_resources": water_resources[:4],
                "water_containers": water_containers[:4],
                "needs_water_container": not bool(water_resources or water_containers),
                "harvest_after_water": True,
                "revisit_on_state_or_inventory_change": True,
            })
        elif resource_like or liquid_containers:
            plans.append({
                "kind": "environmental_state_change_candidate",
                "target": target_name,
                "resources": resource_like[:6],
                "containers": liquid_containers[:4],
            })

    # Environmental liquids are resources rather than portable objects.  Try
    # every plausible vessel/container form supported by the parser; a success
    # yields a distinct exact inventory/capability state and therefore receives
    # its own scheduler service bucket.
    visible_liquids = [
        _normalized_object_name(str(node.get("name") or ""))
        for node in visible
        if str(node.get("semantic_role") or "") == "liquid"
    ]
    for liquid_name in [name for name in visible_liquids if name][:4]:
        for command in liquid_container_actions(liquid_name, liquid_containers, recognized):
            add(command)
        if liquid_containers:
            plans.append({
                "kind": "liquid_container_candidate",
                "resource": liquid_name,
                "containers": liquid_containers[:8],
                "promote_success_to": "fluid_capability",
            })

    # Re-acquisition obligations created by unexplained inventory loss become
    # immediate local work when the missing item is seen again.  The solver does
    # not need to know whether the cause was a thief, trap, confiscation, or
    # teleport; disappearance plus later visibility is enough evidence.
    recovery_actions: list[str] = []
    visible_names = [
        _normalized_object_name(str(node.get("name") or ""))
        for node in visible
        if _normalized_object_name(str(node.get("name") or ""))
    ]
    for rec in logistics.get("items", {}).values():
        if not isinstance(rec, dict) or not bool(rec.get("recovery_obligation")):
            continue
        lost_name = _normalized_object_name(str(rec.get("name") or ""))
        if not lost_name or not any(_name_matches(lost_name, name) for name in visible_names):
            continue
        if recognized("take"):
            recovery_actions.append(f"take {lost_name}")
        if recognized("get"):
            recovery_actions.append(f"get {lost_name}")
        plans.append({"kind": "inventory_recovery", "object": lost_name})

    # Replay learned *role-level* causal affordances with equivalent local
    # objects.  Names are retained only as evidence/examples; selection uses the
    # source/target semantic roles so a discovery generalizes across a story.
    causal_actions: list[str] = []
    causal_rows = list(((graph.get("analysis") or {}).get("causal_interactions") or ()))
    local_targets = [
        (_normalized_object_name(str(node.get("name") or "")), str(node.get("semantic_role") or "object"))
        for node in visible
        if _normalized_object_name(str(node.get("name") or ""))
    ]
    source_candidates = [(item, role_for_name(item)) for item in available]
    # Relationship-bearing visible characters can be capabilities even when a
    # game models following as location state rather than inventory containment.
    relationships = (graph.get("analysis") or {}).get("character_relationships") or {}
    for rel in relationships.values():
        if not isinstance(rel, dict) or relationship_priority(str(rel.get("state") or "")) <= 0:
            continue
        actor_name = _normalized_object_name(str(rel.get("name") or ""))
        if actor_name and any(_name_matches(actor_name, name) for name in visible_names):
            source_candidates.append((actor_name, "character"))

    for learned in causal_rows[:24]:
        if not isinstance(learned, dict) or int(learned.get("successes") or 0) <= 0:
            continue
        verb = str(learned.get("verb") or "").casefold()
        source_role = str(learned.get("source_role") or "object")
        target_role = str(learned.get("target_role") or "object")
        if not verb or not recognized(verb):
            continue
        for source_name, role in source_candidates[:16]:
            if role != source_role:
                continue
            for target_name, role_t in local_targets[:16]:
                if role_t != target_role or _name_matches(source_name, target_name):
                    continue
                if verb in {"use"}:
                    causal_actions.append(f"use {source_name} on {target_name}")
                elif verb == "show":
                    causal_actions.append(f"show {source_name} to {target_name}")
                elif verb == "throw":
                    causal_actions.append(f"throw {source_name} at {target_name}")
                elif verb in VALUE_TRANSFER_VERBS:
                    causal_actions.append(f"{verb} {source_name} to {target_name}")
                elif verb == "put":
                    causal_actions.append(f"put {source_name} in {target_name}")
                elif verb == "insert":
                    causal_actions.append(f"insert {source_name} into {target_name}")
                else:
                    causal_actions.append(f"{verb} {target_name} with {source_name}")

    prioritized=[]
    for command in [*recovery_actions, *causal_actions, *actions]:
        command=re.sub(r"\s+", " ", str(command or "")).strip()
        if command and command not in prioritized:
            prioritized.append(command)
    return prioritized[:64], plans[:32]



# Purpose: Systematically try carried resources against every visible world target.
def _inventory_frontier_churn_actions(graph: dict[str, Any], probe: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Systematically try carried resources against every visible world target.

    This is ordinary frontier exploration, not recovery and not a walkthrough.
    Each exact VM state receives a deterministic inventory x target sweep. The
    traversal's existing ``attempted_keys`` memory guarantees each command is
    tried at most once in that state, while successful inventory/world changes
    create a new VM state where the useful relationships become eligible again.

    Structural roles select sensible command families, but deliberately retain
    a generic USE/SHOW/THROW family for fixtures and otherwise inert objects:
    many IF puzzles make a fixed room object or creature the actual blockage.
    """
    dictionary = set(_dictionary_words(graph))
    parser_verbs = _dictionary_verbs(graph)
    visible = _visible_structural_objects(graph, probe)
    available = _available_object_names(graph, probe)
    logistics = _ensure_logistics(graph, probe)

    # A loaded container is itself a useful inventory state. Generic churn must
    # not destroy that state merely to test another item/container pairing.
    # Some parsers (Adventure's cage is a concrete example) evict/release the
    # existing contents when a different object is inserted. Preserve loaded
    # containers here; explicit containment/package puzzle machinery can still
    # manipulate their contents when there is evidence to do so.
    loaded_containers: list[str] = []
    for rec in logistics.get("items", {}).values():
        if str(rec.get("status") or "") != "contained":
            continue
        parent = _normalized_object_name(str(rec.get("container") or ""))
        if parent and all(not _name_matches(parent, prior) for prior in loaded_containers):
            loaded_containers.append(parent)

    # Purpose: Handle container is loaded for this operation.
    def container_is_loaded(name: str) -> bool:
        """Handle container is loaded for this stage of the Interactive Fiction pipeline."""
        return any(_name_matches(name, parent) for parent in loaded_containers)

    # Purpose: Handle recognized for this operation.
    def recognized(verb: str) -> bool:
        """Handle recognized for this stage of the Interactive Fiction pipeline."""
        head = verb.split()[0].casefold()
        return _verb_is_supported(graph, head)

    # Purpose: Handle stable names for this operation.
    def stable_names(values: list[str]) -> list[str]:
        """Handle stable names for this stage of the Interactive Fiction pipeline."""
        out: list[str] = []
        for value in values:
            name = _normalized_object_name(value)
            if name and name not in out:
                out.append(name)
        return out

    items = stable_names(available)
    targets: list[tuple[str, str]] = []
    for node in visible:
        name = _normalized_object_name(str(node.get("name") or ""))
        if not name:
            continue
        role = str(node.get("semantic_role") or "object")
        if all(not _name_matches(name, prior_name) for prior_name, _ in targets):
            targets.append((name, role))
    for observed_name in _observed_action_target_names(graph, probe):
        if all(not _name_matches(observed_name, prior_name) for prior_name, _ in targets):
            targets.append((observed_name, "object"))

    actions: list[str] = []
    plans: list[dict[str, Any]] = []

    # Purpose: Add the requested value.
    def add(command: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        command = re.sub(r"\s+", " ", str(command or "")).strip()
        if not command or command in actions:
            return
        if _fluid_application_known_ineffective(graph, probe, command):
            return
        actions.append(command)

    for target, role in targets:
        target_items: list[str] = []
        for item in items:
            if _name_matches(item, target):
                continue
            target_items.append(item)

            # Universal object-on-world probes. These are intentionally valid
            # for fixed room objects as well as creatures: USE/SHOW/THROW are
            # common ways inventory changes a blockage without moving it.
            if recognized("use"):
                add(f"use {item} on {target}")
            if recognized("show"):
                add(f"show {item} to {target}")
            if recognized("throw"):
                add(f"throw {item} at {target}")

            if role == "character":
                if recognized("give"):
                    add(f"give {item} to {target}")
                if recognized("feed"):
                    add(f"feed {target} {item}")
                    add(f"feed {item} to {target}")

            elif role == "container":
                # Do not repurpose a container that already carries something.
                # Retaining the loaded configuration is more valuable than
                # testing unrelated storage permutations during frontier churn.
                if not container_is_loaded(target):
                    if recognized("put"):
                        add(f"put {item} in {target}")
                    if recognized("insert"):
                        add(f"insert {item} into {target}")
                if recognized("unlock"):
                    add(f"unlock {target} with {item}")
                if recognized("open"):
                    add(f"open {target} with {item}")

            elif role == "supporter":
                if recognized("put"):
                    add(f"put {item} on {target}")

            elif role in {"portal", "portal_candidate"}:
                if recognized("unlock"):
                    add(f"unlock {target} with {item}")
                if recognized("open"):
                    add(f"open {target} with {item}")

            else:
                # Fixed scenery/environmental objects often consume or react
                # to carried resources. Keep the high-value transitive verbs
                # here even when Z-machine structure calls the target fixture.
                if recognized("put"):
                    add(f"put {item} on {target}")
                if recognized("pour"):
                    add(f"pour {item} on {target}")
                if recognized("rub"):
                    add(f"rub {target} with {item}")
                if recognized("cut"):
                    add(f"cut {target} with {item}")
                if recognized("dig"):
                    add(f"dig {target} with {item}")
                if recognized("break"):
                    add(f"break {target} with {item}")

        if target_items:
            plans.append({
                "kind": "inventory_frontier_churn",
                "target": target,
                "role": role,
                "items": target_items,
            })

    return actions, plans



# Purpose: Handle dependency key for this operation.
def _dependency_key(room: str, target: str) -> str:
    """Handle dependency key for this stage of the Interactive Fiction pipeline."""
    payload = "|".join((
        re.sub(r"\s+", " ", str(room or "")).casefold().strip(),
        _normalized_object_name(target).casefold(),
    ))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


# Purpose: Return the world-side target of a potentially blocked command.
def _action_dependency_target(action: str) -> str:
    """Return the world-side target of a potentially blocked command.

    Movement is represented explicitly as ``exit:<direction>``.  That lets an
    interpreter refusal such as "the guard blocks your way" become a durable
    dependency on the *exit*, rather than being discarded because NORTH/CROSS
    does not syntactically name an object.
    """
    text = re.sub(r"\s+", " ", str(action or "")).strip()
    direction = _canonical_direction_from_action(text)
    if direction:
        return f"exit:{direction}"
    patterns = ACTION_TARGET_PATTERNS
    for pattern in patterns:
        m = re.match(pattern, text, flags=re.IGNORECASE)
        if m:
            return _normalized_object_name(m.group(1))
    return ""



# Purpose: Harvest clues plus light/portal state from one exact runtime observation.
def _record_semantic_memory_evidence(
    graph: dict[str, Any],
    probe: dict[str, Any],
    action: str,
    response: str,
    *,
    include_observation: bool = True,
) -> None:
    """Harvest clues plus light/portal state from one exact runtime observation.

    This is deliberately called for both successful and failed commands. A
    refusal can contain the decisive clue ("locked", "pay troll", "too dark"),
    while a successful READ/LOOK can expose instructions without changing VM
    state at all.
    """
    room_node = _static_room_for_probe(graph, probe)
    room_id = str((room_node or {}).get("id") or probe.get("structural_room_id") or "")
    room_name = _room_label(str(probe.get("observation") or ""))
    state = str(probe.get("signature") or "")
    action_n = re.sub(r"\s+", " ", str(action or "")).strip()
    response_n = re.sub(r"\s+", " ", str(response or "")).strip()
    observation_n = re.sub(r"\s+", " ", str(probe.get("observation") or "")).strip()

    visible_nodes = _visible_structural_objects(graph, probe)
    target_name = _action_dependency_target(action_n)
    target_node = None
    if target_name and not target_name.startswith("exit:"):
        target_node = next(
            (
                node for node in visible_nodes
                if _name_matches(str(node.get("name") or ""), target_name)
            ),
            None,
        )
    target_tags = {str(v) for v in (target_node or {}).get("semantic_tags", []) or []}
    target_role = str((target_node or {}).get("semantic_role") or "")
    action_head = action_n.casefold().split(" ", 1)[0] if action_n else ""
    source_kind = "response"
    if action_head == "read" or (
        action_head == "examine" and (
            "readable" in target_tags
            or is_readable_text(str((target_node or {}).get("name") or target_name))
        )
    ):
        source_kind = "readable"

    if response_n:
        record_clue(
            graph,
            room_id=room_id, room_name=room_name, state=state,
            action=action_n, text=response_n, source_kind=source_kind,
            known_verbs=(set(KNOWN_INTERACTION_VERBS) | set(_dictionary_verbs(graph))),
            source_object=str((target_node or {}).get("name") or target_name or ""),
        )

    # Runtime behavior can promote an unusual object to Readable even when its
    # noun was absent from the lexical list. Require a parser-accepted-looking
    # READ response with actual content; refusals do not establish readability.
    if action_head == "read" and target_node is not None:
        response_low = response_n.casefold()
        read_failed = any(marker in response_low for marker in READ_FAILURE_PHRASES)
        if response_n and not read_failed:
            tags = [str(v) for v in target_node.get("semantic_tags", []) or [] if str(v)]
            if "readable" not in tags:
                target_node["semantic_tags"] = tags + ["readable"]
            target_id = str(target_node.get("id") or "")
            if target_id:
                for rec in (_ensure_logistics(graph, probe).get("items") or {}).values():
                    if str(rec.get("z_object_id") or "") != target_id:
                        continue
                    rec_tags = [str(v) for v in rec.get("semantic_tags", []) or [] if str(v)]
                    if "readable" not in rec_tags:
                        rec["semantic_tags"] = rec_tags + ["readable"]
                    break

    # Room prose is clue evidence too, but de-duplication makes repeated LOOK
    # redisplays cheap.
    if include_observation and observation_n:
        record_clue(
            graph,
            room_id=room_id, room_name=room_name, state=state,
            action="<room-observation>", text=observation_n, source_kind="room",
            known_verbs=(set(KNOWN_INTERACTION_VERBS) | set(_dictionary_verbs(graph))),
        )

    record_illumination_evidence(
        graph,
        room_id=room_id, room_name=room_name, action=action_n,
        response=response_n, observation=observation_n, state=state,
        inventory_names=_inventory_names(probe),
    )
    record_power_evidence(
        graph, room_id=room_id, action=action_n, response=response_n,
        observation=observation_n, state=state,
    )
    record_portal_evidence(
        graph,
        room_id=room_id, room_name=room_name, state=state,
        action=action_n, response=response_n, observation=observation_n,
        visible_nodes=visible_nodes,
    )



# Purpose: Learn blocker/dependency relationships only from interpreter evidence.
def _record_dependency_evidence(
    graph: dict[str, Any],
    probe: dict[str, Any],
    action: str,
    response: str,
) -> None:
    """Learn blocker/dependency relationships only from interpreter evidence.

    The dependency layer is intentionally generic.  Failed movement can bind a
    visible Character to an exit (``exit:north`` etc.), while readable prose can
    provide weak actor-action clues such as PAY/GIVE/FEED.  No story-specific
    actor, room, or puzzle names are embedded here.
    """
    text = re.sub(r"\s+", " ", str(response or "")).strip()
    lower = text.casefold()
    if not text:
        return

    logistics = _ensure_logistics(graph, probe)
    visible_structural = _visible_structural_objects(graph, probe)
    room_node = _static_room_for_probe(graph, probe)
    room_id = str((room_node or {}).get("id") or "")
    visible_characters = [
        _normalized_object_name(str(node.get("name") or ""))
        for node in visible_structural
        if str(node.get("semantic_role") or "") in ACTOR_ROLES
        and _normalized_object_name(str(node.get("name") or ""))
    ]
    # A gate actor may deliberately be hidden until movement is attempted.
    # Include structurally room-owned Characters as evidence candidates, but
    # still require the interpreter text to name them before learning a blocker.
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or str(node.get("semantic_role") or "") not in ACTOR_ROLES:
            continue
        parent_room = _structural_parent_room(graph, int(node.get("object_number") or 0))
        if room_id and str((parent_room or {}).get("id") or "") != room_id:
            continue
        name = _normalized_object_name(str(node.get("name") or ""))
        if name and all(not _name_matches(name, prior) for prior in visible_characters):
            visible_characters.append(name)

    # Preserve explicit/readable actor instructions even when the action itself
    # was READ/EXAMINE rather than an attempted gate traversal.  Match a visible
    # actor by either its full parser name or its distinctive final noun so prose
    # like "Pay troll" can ground "burly troll" without a title-specific alias.
    clue_verbs = CHARACTER_CLUE_VERBS
    clue_text = (lower + " " + re.sub(r"\s+", " ", str(probe.get("observation") or "")).casefold()).strip()
    for actor in visible_characters:
        aliases = [actor]
        words = re.findall(r"[a-z0-9'-]+", actor.casefold())
        if words and words[-1] not in aliases:
            aliases.append(words[-1])
        hints: list[str] = []
        for verb in clue_verbs:
            for alias in aliases:
                if re.search(rf"\b{re.escape(verb)}\s+(?:the\s+)?{re.escape(alias)}\b", clue_text):
                    hints.append(verb)
                    break
                if re.search(rf"\b{re.escape(alias)}\b.{{0,32}}\b(?:needs?|wants?|requires?)\b.{{0,24}}\b{re.escape(verb)}\b", clue_text):
                    hints.append(verb)
                    break
        if hints:
            key = actor.casefold()
            clue = logistics.setdefault("actor_clues", {}).setdefault(key, {
                "actor": actor,
                "verb_hints": [],
                "evidence": [],
            })
            for hint in hints:
                if hint in KNOWN_INTERACTION_VERBS and hint not in clue["verb_hints"]:
                    clue["verb_hints"].append(hint)
            evidence = clue.setdefault("evidence", [])
            sample = {"action": action, "response": text[:700], "state": str(probe.get("signature") or "")}
            if not any(e.get("action") == sample["action"] and e.get("response") == sample["response"] for e in evidence[-8:]):
                evidence.append(sample)
                if len(evidence) > 12:
                    del evidence[:-12]

    target = _action_dependency_target(action)
    if not target:
        return

    blocker = ""
    blocker_operation = ""
    explicit_patterns = BLOCKER_REQUIREMENT_PATTERNS
    for pattern, blocker_group, op_group in explicit_patterns:
        m = re.search(pattern, lower, flags=re.IGNORECASE)
        if m:
            blocker = _normalized_object_name(m.group(blocker_group))
            blocker_operation = m.group(op_group).casefold() if op_group else ""
            break

    # Common IF prose names the actor as sentence subject instead of using
    # "blocked by": "The X ... blocks your way."  Prefer an actually visible
    # structural Character so descriptive prose cannot manufacture an actor.
    actor_block_phrase = any(token in lower for token in ACTOR_BLOCKING_PHRASES)
    if actor_block_phrase and not blocker:
        matches: list[str] = []
        for actor in visible_characters:
            actor_words = re.findall(r"[a-z0-9'-]+", actor.casefold())
            aliases = [actor] + ([actor_words[-1]] if actor_words else [])
            if any(re.search(rf"\b{re.escape(alias)}\b", lower) for alias in aliases if alias):
                matches.append(actor)
        if len(matches) == 1:
            blocker = matches[0]
        elif matches:
            # Prefer the longest parser name when several visible actor aliases
            # overlap; it is normally the most structurally specific match.
            blocker = sorted(matches, key=lambda value: (-len(value), value))[0]

    refusal_tokens = IMMOBILE_OR_REQUIREMENT_PHRASES
    explicit_requirement = bool(blocker) or any(token in lower for token in refusal_tokens)
    if not explicit_requirement:
        return

    room = _room_label(str(probe.get("observation") or ""))
    key = _dependency_key(room, target)
    deps = logistics.setdefault("dependency_blockers", {})
    rec = deps.setdefault(key, {
        "room": room,
        "target": target,
        "status": "active",
        "evidence": [],
        "blockers": [],
        "verb_hints": [],
        "attempts": 0,
    })
    rec["status"] = "active"
    rec["attempts"] = int(rec.get("attempts") or 0) + 1
    direction = _canonical_direction_from_action(action)
    if direction:
        rec["blocked_action"] = action
        rec["blocked_direction"] = direction
        # A fresh refusal means any earlier one-shot retry has been consumed.
        rec["retry_pending"] = False
    if blocker and all(not _name_matches(blocker, prior) for prior in rec.setdefault("blockers", [])):
        rec["blockers"].append(blocker)
    if blocker_operation and blocker_operation not in rec.setdefault("verb_hints", []):
        rec["verb_hints"].append(blocker_operation)

    for known_actor, clue in logistics.get("actor_clues", {}).items():
        if blocker and _name_matches(blocker, str(clue.get("actor") or known_actor)):
            for hint in clue.get("verb_hints", []):
                if hint in KNOWN_INTERACTION_VERBS and hint not in rec.setdefault("verb_hints", []):
                    rec["verb_hints"].append(hint)

    # The interpreter often tells us the operation without naming the tool.
    for verb in REQUIREMENT_HINT_VERBS:
        if verb in KNOWN_INTERACTION_VERBS and re.search(rf"\b{re.escape(verb)}(?:ed|ing|s)?\b", lower) and verb not in rec.setdefault("verb_hints", []):
            rec["verb_hints"].append(verb)

    evidence = rec.setdefault("evidence", [])
    sample = {"action": action, "response": text[:700], "state": str(probe.get("signature") or "")}
    if not any(e.get("action") == sample["action"] and e.get("response") == sample["response"] for e in evidence[-8:]):
        evidence.append(sample)
        if len(evidence) > 12:
            del evidence[:-12]

# Purpose: Resolve stable vessel nouns plus their currently observed contents.
def _inventory_vessel_states(graph: dict[str, Any], probe: dict[str, Any]) -> list[dict[str, Any]]:
    """Resolve stable vessel nouns plus their currently observed contents."""
    vessel_words = VESSEL_NOUNS
    stable = [
        name for name in _carried_container_names(graph, probe)
        if any(word in name.casefold() for word in vessel_words)
    ]
    # Prefer explicit semantic capability when the structural graph has already
    # tagged the vessel. This keeps the mechanic data-driven after startup.
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or not bool(node.get("water_container") or node.get("liquid_container")):
            continue
        stable_name = _normalized_object_name(str(node.get("name") or ""))
        if stable_name and any(_name_matches(stable_name, carried) for carried in _carried_container_names(graph, probe)):
            if all(not _name_matches(stable_name, prior) for prior in stable):
                stable.append(stable_name)
    phrases = _inventory_names(probe)
    # Inventory text commonly names a vessel by a decorated current-content
    # phrase ("small bottle of oil") while the canonical graph node remains
    # "small bottle".  Recover that stable noun directly from observed
    # inventory, just as the general stateful puzzle layer does.
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or str(node.get("semantic_role") or "") != "container":
            continue
        stable_name = _normalized_object_name(str(node.get("name") or ""))
        if not stable_name or not any(word in stable_name.casefold() for word in vessel_words):
            continue
        stable_l = stable_name.casefold()
        if any(stable_l in phrase.casefold() or phrase.casefold() in stable_l for phrase in phrases):
            if all(not _name_matches(stable_name, prior) for prior in stable):
                stable.append(stable_name)
    states: list[dict[str, Any]] = []
    for vessel in stable:
        phrase = next((p for p in phrases if _name_matches(p, vessel) or vessel.casefold() in p.casefold()), "")
        content = ""
        m = re.search(r"\b(?:of|containing|filled with)\s+(.+)$", phrase, flags=re.IGNORECASE)
        if m:
            content = _normalized_object_name(m.group(1))
        elif phrase:
            for token in RESOURCE_LIQUID_TERMS:
                if token in phrase.casefold():
                    content = token
                    break
        # Some games expose vessel and contents as separate inventory objects
        # (for example "a small bottle" plus "some bottled water"). If exactly
        # one carried water-capable vessel is present, bind the separate liquid
        # object to that vessel. This is current-state evidence, not a permanent
        # assumption about the bottle's contents.
        if not content:
            liquid_phrases = [p for p in phrases if is_liquid_text(p)]
            water_phrases = [p for p in liquid_phrases if "water" in p.casefold()]
            if water_phrases and len(stable) == 1:
                content = "water"
        states.append({"container": vessel, "inventory_phrase": phrase, "content": content})
    return states


# Purpose: Conservatively identify visible liquid sources from current observation.
def _visible_liquid_resource_names(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Conservatively identify visible liquid sources from current observation."""
    values = _observed_action_target_names(graph, probe)
    observation = re.sub(r"\s+", " ", str(probe.get("observation") or "")).casefold()
    resource_words = RESOURCE_LIQUID_TERMS
    result: list[str] = []
    for value in values:
        name = _normalized_object_name(value)
        if name and any(word in name.casefold() for word in resource_words) and name not in result:
            result.append(name)
    # Room prose can describe a source without promoting it into an object row.
    # Add only parser-friendly generic nouns actually evidenced by the prose.
    for noun in WATER_OR_OIL_TERMS:
        if re.search(rf"\b{noun}\b", observation) and noun not in result:
            result.append(noun)
    if not any(v for v in result if "water" in v.casefold()) and any(word in observation for word in ("reservoir", "stream", "river", "lake", "spring")):
        result.append("water")
    return result


# Purpose: Return whether character object name.
def _is_character_object_name(graph: dict[str, Any], name: str) -> bool:
    """Handle is character object name for this stage of the Interactive Fiction pipeline."""
    normalized = _normalized_object_name(name)
    return any(
        node.get("type") == "object"
        and str(node.get("semantic_role") or "") in ACTOR_ROLES
        and _name_matches(normalized, str(node.get("name") or ""))
        for node in graph.get("nodes", [])
    )


# Purpose: Handle logistics item for name for this operation.
def _logistics_item_for_name(graph: dict[str, Any], name: str) -> dict[str, Any] | None:
    """Handle logistics item for name for this stage of the Interactive Fiction pipeline."""
    normalized = _normalized_object_name(name)
    for rec in (((graph.get("logistics") or {}).get("items") or {}).values()):
        if isinstance(rec, dict) and _name_matches(normalized, str(rec.get("name") or "")):
            return rec
    return None


# Purpose: Protect every Treasure/Value item until its scoring duty is resolved.
def _value_item_has_unresolved_score_obligation(graph: dict[str, Any], item: str) -> bool:
    """Protect every Treasure/Value item until its scoring duty is resolved.

    Currency is a Treasure capability, not an exemption from Treasure scoring.
    A coin, bar, nugget, or other currency-like object may be accepted by a
    payment puzzle *and* still be required for the game's score/completion
    objective.  Until runtime score evidence proves the obligation fulfilled
    (or the item recoverable), irreversible payment actions must preserve it.
    """
    rec = _logistics_item_for_name(graph, item)
    graph_role = _object_role_for_name(graph, item)
    runtime_role = str((rec or {}).get("semantic_role") or "").casefold()
    value_is_treasure = bool(
        graph_role in {"currency", "treasure"}
        or runtime_role in {"currency", "treasure"}
        or bool((rec or {}).get("treasure"))
        or is_currency_text(item)
        or is_treasure_text(item)
    )
    return treasure_score_obligation(rec, lexical_treasure=value_is_treasure) == "unresolved"


# Purpose: Return a generic relative risk for consuming one Treasure/Value item.
def _value_spend_risk(graph: dict[str, Any], item: str) -> int:
    """Return a generic relative risk for consuming one Treasure/Value item.

    Treasure and Value are the same solver capability.  Scoring evidence does
    not make an item unspendable; it only changes preference when several
    equivalent values can satisfy the same interaction.  Proven recoverable or
    already-scored value is preferred, unresolved value remains legal, and
    explicit evidence of irreversible score loss is most expensive.
    """
    rec = _logistics_item_for_name(graph, item) or {}
    if bool(rec.get("recoverable")) or bool(rec.get("renewable")):
        return 0
    obligation = treasure_score_obligation(
        rec,
        lexical_treasure=bool(
            _is_value_item(graph, item)
            or is_currency_text(item)
            or is_treasure_text(item)
        ),
    )
    if obligation == "fulfilled":
        return 0
    if bool(rec.get("consumed_on_spend")) and int(rec.get("score_withdrawal_loss") or 0) > 0:
        return 3
    if obligation == "unresolved":
        return 1
    return 0


# Purpose: Prefer lower-risk Treasure/Value without ever making value illegal.
def _rank_value_items_for_spend(graph: dict[str, Any], items: list[str]) -> list[str]:
    """Prefer lower-risk Treasure/Value without ever making value illegal."""
    indexed = list(enumerate(items))
    indexed.sort(key=lambda pair: (_value_spend_risk(graph, pair[1]), pair[0]))
    return [item for _, item in indexed]


# Purpose: Currency and Treasure are one solver-level payment/value capability.
def _is_value_item(graph: dict[str, Any], item: str) -> bool:
    """Currency and Treasure are one solver-level payment/value capability."""
    name = _normalized_object_name(item)
    if not name:
        return False
    return bool(
        is_value_text(name)
        or _object_role_for_name(graph, name) in {"currency", "treasure"}
        or any(
            _name_matches(name, str(rec.get("name") or ""))
            and (
                bool(rec.get("treasure"))
                or str(rec.get("semantic_role") or "").casefold() in {"currency", "treasure"}
            )
            for rec in (((graph.get("logistics") or {}).get("items") or {}).values())
            if isinstance(rec, dict)
        )
    )


# Purpose: Find runtime-discovered Value resources and proven routes to them.
def _known_value_resource_routes(graph: dict[str, Any], probe: dict[str, Any]) -> list[dict[str, Any]]:
    """Find runtime-discovered Value resources and proven routes to them."""
    current = _static_room_for_probe(graph, probe) or {}
    current_room_id = str(current.get("id") or probe.get("structural_room_id") or "")
    rows, seen = [], set()
    for rec in (((graph.get("logistics") or {}).get("items") or {}).values()):
        if not isinstance(rec, dict) or not bool(rec.get("discovered", True)):
            continue
        name = _normalized_object_name(str(rec.get("name") or ""))
        room_id = str(rec.get("location_room_id") or rec.get("last_observed_room_id") or "")
        if not name or not room_id or not _is_value_item(graph, name):
            continue
        key = (name.casefold(), room_id)
        if key in seen:
            continue
        seen.add(key)
        route = [] if room_id == current_room_id else _proven_room_path_actions(graph, current_room_id, room_id)
        if room_id == current_room_id or route:
            rows.append({"name": name, "room_id": room_id, "route": list(route or [])})
    rows.sort(key=lambda r: (len(r["route"]), r["name"].casefold()))
    return rows


# Purpose: Use explicit tight/squeeze prose to drive bounded inventory minimization.
def _tight_passage_inventory_actions(graph: dict[str, Any], probe: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Use explicit tight/squeeze prose to drive bounded inventory minimization."""
    observation = re.sub(r"\s+", " ", str(probe.get("observation") or "")).strip()
    low = observation.casefold()
    if not any(token in low for token in (
        "tight squeeze", "extremely tight", "very tight", "narrow squeeze",
        "won't fit through", "will not fit through", "too large to fit",
    )):
        return [], []
    room = _static_room_for_probe(graph, probe) or {}
    room_id = str(room.get("id") or probe.get("structural_room_id") or "")
    directions = []
    for m in re.finditer(
        DIRECTIONAL_PASSAGE_DESCRIPTION_PATTERN, low):
        if m.group(1) not in directions:
            directions.append(m.group(1))
    if not directions:
        for puzzle in graph.get("unsolved_puzzles", []) or []:
            if str(puzzle.get("source_room_id") or "") != room_id:
                continue
            for constraint in puzzle.get("constraints", []) or []:
                action = str(constraint.get("action") or "").casefold().strip()
                if action in DIRECTIONS and action not in directions:
                    directions.append(action)
    if not directions:
        return [], []
    inventory = _inventory_names(probe)
    actions = list(directions[:2])
    if inventory:
        # Purpose: Handle keep score for this operation.
        def keep_score(item: str):
            """Handle keep score for this stage of the Interactive Fiction pipeline."""
            role = _object_role_for_name(graph, item)
            score = 0
            if role == "light" or any(w in item.casefold() for w in PRIMARY_LIGHT_SOURCE_NOUNS):
                score += 300
            if _is_value_item(graph, item):
                score += 220
            if role in {"tool", "device"} or any(w in item.casefold() for w in ("key", "rod", "axe", "knife")):
                score += 120
            return score, item.casefold()
        for item in sorted(inventory, key=keep_score)[:8]:
            actions.append(f"drop {item}")
    return actions[:10], [{
        "kind": "tight_passage_inventory_minimization", "room_id": room_id,
        "directions": directions[:2], "inventory": inventory[:12],
        "reason": "room prose explicitly describes a tight/squeeze passage",
    }]


# Purpose: Rank one carried capability for an evidence-backed actor gate.
def _actor_blocker_item_score(graph: dict[str, Any], item: str, verb_hints: list[str] | tuple[str, ...] = ()) -> int:
    """Rank one carried capability for an evidence-backed actor gate.

    Semantic classes are generic IF concepts.  Clues only *re-rank* those
    classes; they never inject a story-specific object or solution.
    """
    name = _normalized_object_name(item)
    if not name:
        return 0
    node = next((
        n for n in graph.get("nodes", [])
        if n.get("type") == "object"
        and str(n.get("semantic_role") or "") != "room"
        and _name_matches(name, str(n.get("name") or ""))
    ), None)
    role = str((node or {}).get("semantic_role") or "object").casefold()
    hints = {str(v).casefold() for v in verb_hints}
    treasure = role == "treasure" or is_treasure_text(name)
    currency = role == "currency" or is_currency_text(name)
    value = _is_value_item(graph, name)
    food = role in {"food", "edible"} or is_food_text(name)
    tool = role in {"tool", "device", "weapon"} or is_tool_text(name)
    score = 0
    if treasure: score += 70
    if currency: score += 80
    if food: score += 45
    if tool: score += 20
    if hints & VALUE_PAYMENT_VERBS:
        if value: score += 200
    if hints & VALUE_TRANSFER_VERBS:
        if treasure or currency: score += 110
        if food: score += 70
    if "feed" in hints and food:
        score += 180
    if hints & COMBAT_OR_TOOL_INTERACTION_VERBS and tool:
        score += 80
    return score


# Purpose: Reward saved states carrying plausible capabilities for a learned gate.
def _dependency_boundary_capability_score(graph: dict[str, Any], probe: dict[str, Any]) -> int:
    """Reward saved states carrying plausible capabilities for a learned gate.

    A state already at the blocker receives the full score.  A state elsewhere
    receives a slightly smaller score only when a runtime-proven route back to
    the dependency room exists, which makes capability transport schedulable
    without inventing connectivity.
    """
    logistics = _ensure_logistics(graph, probe)
    room = _room_label(str(probe.get("observation") or ""))
    current_static = _static_room_for_probe(graph, probe)
    current_room_id = str((current_static or {}).get("id") or "")
    inventory = _available_object_names(graph, probe)
    best = 0
    for rec in logistics.get("dependency_blockers", {}).values():
        if str(rec.get("status") or "active") != "active":
            continue
        blockers = [str(v) for v in rec.get("blockers", []) if str(v).strip()]
        if not blockers or not any(_is_character_object_name(graph, blocker) for blocker in blockers):
            continue
        hints = [str(v).casefold() for v in rec.get("verb_hints", [])]
        for blocker in blockers:
            for clue in logistics.get("actor_clues", {}).values():
                if _name_matches(str(blocker), str(clue.get("actor") or "")):
                    hints.extend(str(v).casefold() for v in clue.get("verb_hints", []))
        local_best = max((_actor_blocker_item_score(graph, item, hints) for item in inventory), default=0)
        if local_best <= 0:
            continue
        dependency_room = str(rec.get("room") or "")
        dependency_room_id = _static_room_id_for_name(graph, dependency_room)
        if room == dependency_room:
            if str(rec.get("target") or "").startswith("exit:"):
                local_best += 40
            best = max(best, local_best)
        elif current_room_id and dependency_room_id:
            route = _proven_room_path_actions(graph, current_room_id, dependency_room_id)
            if route:
                best = max(best, max(1, local_best - 20))

    # Strong clue hypotheses participate in state selection too. This is what
    # turns "we once had water" into "select the saved state carrying water and
    # deliberately route it to the plant" rather than waiting for chance.
    hypotheses = _active_clue_hypotheses(graph)
    vessels = _inventory_vessel_states(graph, probe)
    for hyp in hypotheses[:16]:
        verb = str(hyp.get("verb") or "").casefold().strip()
        target_room_id = str(hyp.get("room_id") or "")
        if not verb or not target_room_id:
            continue
        evidence_l = str(hyp.get("evidence") or "").casefold()
        capability = 0
        if verb == "water":
            if any("water" in item.casefold() for item in inventory):
                capability = 260
            elif any("water" in str(v.get("content") or "").casefold() for v in vessels):
                capability = 250
        elif verb in VALUE_BLOCKER_INTERACTION_VERBS:
            candidates = list(inventory)
            if verb == "pay" or "treasure" in evidence_l:
                candidates = [
                    item for item in candidates
                    if is_currency_text(item) or is_treasure_text(item)
                    or _object_role_for_name(graph, item) in {"currency", "treasure"}
                ]
            capability = max((_actor_blocker_item_score(graph, item, [verb]) for item in candidates), default=0)
            if candidates and capability <= 0:
                capability = 120
        elif verb == "feed":
            candidates = [
                item for item in inventory
                if is_food_text(item) or _object_role_for_name(graph, item) in {"food", "edible"}
            ]
            capability = 230 if candidates else 0
        elif verb == "unlock":
            capability = 210 if any("key" in item.casefold() for item in inventory) else 0
        elif verb in CONTAINER_DEPOSIT_VERBS:
            terms = [str(v).casefold().strip() for v in hyp.get("required_terms", []) or [] if str(v).strip()]
            capability = 240 if any(any(term in item.casefold() for term in terms) for item in inventory) else 0
        elif verb == "climb":
            capability = 120
        else:
            capability = 80 if inventory else 30
        if capability <= 0:
            continue
        if current_room_id == target_room_id:
            best = max(best, capability + 80)
        elif current_room_id:
            route = _proven_room_path_actions(graph, current_room_id, target_room_id)
            if route:
                best = max(best, max(1, capability - min(60, len(route) * 2)))
    return best



# Purpose: Score how directly one saved VM state can execute one clue hypothesis.
def _clue_hypothesis_capability_score(
    graph: dict[str, Any], probe: dict[str, Any], hyp: dict[str, Any]
) -> int:
    """Score how directly one saved VM state can execute one clue hypothesis.

    This is intentionally story-agnostic.  It uses only the hypothesis verb,
    clue-required terms, semantic object classes, carried liquid state, and
    runtime-proven room routes.  A positive score therefore means the scheduler
    can deliberately choose a state that already owns the prerequisite instead
    of waiting for that capability to drift back into the target room by chance.
    """
    verb = str(hyp.get("verb") or "").casefold().strip()
    target_room_id = str(hyp.get("room_id") or "").strip()
    if not verb or not target_room_id:
        return 0

    current_static = _static_room_for_probe(graph, probe)
    current_room_id = str((current_static or {}).get("id") or probe.get("structural_room_id") or "").strip()
    if not current_room_id:
        return 0
    inventory = _available_object_names(graph, probe)
    vessels = _inventory_vessel_states(graph, probe)
    evidence_l = str(hyp.get("evidence") or "").casefold()
    capability = 0

    if verb == "water":
        if any("water" in item.casefold() for item in inventory):
            capability = 260
        elif any("water" in str(v.get("content") or "").casefold() for v in vessels):
            capability = 250
    elif verb in VALUE_BLOCKER_INTERACTION_VERBS:
        candidates = list(inventory)
        if verb == "pay" or "treasure" in evidence_l:
            candidates = [
                item for item in candidates
                if is_currency_text(item) or is_treasure_text(item)
                or _object_role_for_name(graph, item) in {"currency", "treasure"}
            ]
        capability = max((_actor_blocker_item_score(graph, item, [verb]) for item in candidates), default=0)
        if candidates and capability <= 0:
            capability = 120
    elif verb == "feed":
        candidates = [
            item for item in inventory
            if is_food_text(item) or _object_role_for_name(graph, item) in {"food", "edible"}
        ]
        capability = 230 if candidates else 0
    elif verb == "unlock":
        capability = 210 if any("key" in item.casefold() for item in inventory) else 0
    elif verb in CONTAINER_DEPOSIT_VERBS:
        terms = [
            str(v).casefold().strip() for v in hyp.get("required_terms", []) or []
            if str(v).strip()
        ]
        evidence_l = str(hyp.get("evidence") or "").casefold()
        value_requirement = bool(
            any(is_currency_text(term) or is_treasure_text(term) or term in VALUE_REQUIREMENT_TERMS for term in terms)
            or any(token in evidence_l for token in VALUE_INSERTION_EVIDENCE_PHRASES)
        )
        capability = 240 if (
            (value_requirement and any(_is_value_item(graph, item) for item in inventory))
            or (terms and any(any(term in item.casefold() for term in terms) for item in inventory))
        ) else 0
    elif verb == "climb":
        capability = 120
    else:
        capability = 80 if inventory else 30

    if capability <= 0:
        return 0
    if current_room_id == target_room_id:
        return capability + 120
    route = _proven_room_path_actions(graph, current_room_id, target_room_id)
    if not route:
        return 0
    return max(1, capability - min(80, len(route) * 3))


# Purpose: Return cached active hypotheses, rebuilding only after clue changes.
def _active_clue_hypotheses(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Return cached active hypotheses, rebuilding only after clue changes."""
    analysis = graph.setdefault("analysis", {})
    ledger = analysis.get("clue_hypotheses") or {}
    records = ledger.get("records") or {}
    if analysis.get("clue_hypotheses_dirty") or not records:
        return refresh_clue_hypotheses(graph, _dictionary_verbs(graph))
    active = [
        rec for rec in records.values()
        if isinstance(rec, dict) and str(rec.get("status") or "") in {"active", "progressing"}
    ]
    solve_phase = analysis.get("solve_phase") or {}
    committed_id = str(solve_phase.get("hypothesis_id") or "") if bool(solve_phase.get("active")) else ""
    active.sort(key=lambda r: (
        0 if committed_id and str(r.get("id") or "") == committed_id else 1,
        -int(r.get("score") or 0),
        str(r.get("verb") or ""),
        str(r.get("target") or ""),
    ))
    return active



# Purpose: Prefer the game's own parser noun from an explicit clue over display prose.
def _clue_required_item_reference(
    graph: dict[str, Any],
    item_name: str,
    required_terms: list[str],
) -> str:
    """Prefer the game's own parser noun from an explicit clue over display prose.

    Runtime inventory descriptions are presentation strings and may contain
    quantifiers/adjectives ("many rare coins", "a small bottle", etc.).  When a
    clue explicitly names a required object word and that word is a compiled
    parser noun contained in the carried item's description, use that clue noun
    as the command reference.  This keeps execution faithful to instructions
    such as "Insert coins ..." without inventing or preserving display-only
    modifiers.
    """
    display = re.sub(r"\s+", " ", str(item_name or "")).casefold().strip()
    if not display:
        return ""
    nouns = _dictionary_nouns(graph)
    candidates: list[tuple[int, str]] = []
    for raw in required_terms:
        term = re.sub(r"\s+", " ", str(raw or "")).casefold().strip()
        if not term:
            continue
        words = re.findall(r"[a-z0-9'-]+", term)
        if not words:
            continue
        # Prefer the longest exact clue phrase whose constituent words are
        # parser-known nouns and which is actually present in this inventory
        # display string.
        if all(word in nouns for word in words) and all(
            re.search(rf"\b{re.escape(word)}\b", display) for word in words
        ):
            candidates.append((len(words), " ".join(words)))
    if candidates:
        candidates.sort(key=lambda pair: (-pair[0], len(pair[1]), pair[1]))
        return candidates[0][1]
    return _normalized_object_name(item_name)


# Purpose: Upgrade a persisted clue command to current parser-facing noun policy.
def _normalize_pending_clue_command(
    graph: dict[str, Any],
    command: str,
    hypothesis: dict[str, Any] | None,
    probe: dict[str, Any] | None = None,
) -> str:
    """Upgrade a persisted clue command to current parser-facing noun policy.

    Checkpoints can retain commands generated by an older pipeline revision.
    Only rewrite object-taking clue commands when the hypothesis provides an
    explicit required term and the persisted command contains a carried display
    name matching that term.  The verb/preposition/target are otherwise left
    intact.
    """
    text = re.sub(r"\s+", " ", str(command or "")).strip()
    if not text or not isinstance(hypothesis, dict):
        return text
    required_terms = [
        str(v).casefold().strip()
        for v in hypothesis.get("required_terms", []) or []
        if str(v).strip()
    ]
    if not required_terms:
        return text
    inventory = _available_object_names(graph, probe or {})
    # Longest first so a verbose display string is replaced atomically.
    for item in sorted(inventory, key=lambda value: (-len(str(value)), str(value).casefold())):
        item_text = re.sub(r"\s+", " ", str(item or "")).strip()
        if not item_text:
            continue
        ref = _clue_required_item_reference(graph, item_text, required_terms)
        if not ref or ref.casefold() == item_text.casefold():
            continue
        pattern = re.compile(rf"\b{re.escape(item_text)}\b", re.IGNORECASE)
        if pattern.search(text):
            return pattern.sub(ref, text, count=1)
    return text


# Purpose: Instantiate recovered parser forms for a held-item/actor interaction.
def _parser_binary_actor_commands(
    graph: dict[str, Any], verb: str, actor: str, held: str,
) -> list[str]:
    """Instantiate recovered parser forms for a held-item/actor interaction.

    The semantic layer decides *why* an interaction is warranted (for example a
    Value payment clue).  Once that intent exists, the story's recovered Inform
    grammar is authoritative about word order and prepositions.  This avoids
    burning an exact VM state on plausible English that the parser never accepts.
    """
    verb = str(verb or "").casefold().strip()
    actor = _normalized_object_name(actor)
    held = _normalized_object_name(held)
    if not verb or not actor or not held:
        return []
    grammar = next((n for n in graph.get("nodes", []) if n.get("type") == "parser_grammar"), None)
    rows = []
    if grammar:
        for verb_row in grammar.get("verbs", []) or []:
            aliases = [str(v).casefold().strip() for v in verb_row.get("aliases", []) or []]
            if verb not in aliases:
                continue
            for line in verb_row.get("lines", []) or []:
                for form in line.get("forms", []) or []:
                    text = str(form or "").strip()
                    if "<creature>" not in text or "<held>" not in text:
                        continue
                    command = text.replace("<creature>", actor).replace("<held>", held)
                    command = re.sub(r"\s+", " ", f"{verb} {command}").strip()
                    if command and command not in rows:
                        rows.append(command)
    return rows


# Purpose: Turn active clue hypotheses into a tiny prerequisite-aware action plan.
def _clue_hypothesis_actions(graph: dict[str, Any], probe: dict[str, Any], *, committed_hypothesis_id: str = "", record_generation: bool = True) -> tuple[list[str], list[dict[str, Any]]]:
    """Turn active clue hypotheses into a tiny prerequisite-aware action plan.

    This is the solver's strongest semantic tier. It does not invent verbs,
    targets, or object relationships: the hypothesis was promoted from the
    game's own prose and the verb must exist in the Z8/parser vocabulary.
    """
    parser_verbs = _dictionary_verbs(graph)
    active = _active_clue_hypotheses(graph)
    if not active:
        return [], []

    room_node = _static_room_for_probe(graph, probe) or {}
    room_id = str(probe.get("structural_room_id") or room_node.get("id") or "")
    visible_nodes = _visible_structural_objects(graph, probe)
    visible_names = [_normalized_object_name(str(n.get("name") or "")) for n in visible_nodes]
    visible_names = [v for v in visible_names if v]
    available = _available_object_names(graph, probe)
    vessels = _inventory_vessel_states(graph, probe)

    actions: list[str] = []
    plans: list[dict[str, Any]] = []

    # Mission completion outranks the clue that exposed the objective.  If the
    # active solve phase owes an object and that exact object is now visible,
    # acquire it before continuing the hypothesis or routing elsewhere.
    solve_phase = dict((graph.get("analysis") or {}).get("solve_phase") or {})
    mission_object = _normalized_object_name(str(solve_phase.get("objective_object_name") or ""))
    if mission_object and str(solve_phase.get("objective_type") or "").casefold() == "object":
        carried_now = _inventory_names(probe)
        mission_visible = next((name for name in visible_names if _name_matches(mission_object, name)), "")
        mission_carried = any(_name_matches(mission_object, name) for name in carried_now)
        if mission_visible and not mission_carried:
            for verb in TAKE_GET_VERBS:
                if _puzzle_verb_is_supported(graph, verb):
                    actions.append(f"{verb} {mission_visible}")
            if actions:
                plans.append({
                    "kind": "mission_object_acquisition",
                    "objective": str(solve_phase.get("objective") or mission_object),
                    "target": mission_visible,
                    "reason": "active_mission_target_visible",
                })
                return actions, plans

    # Remote hypotheses are ranked by whether this exact VM state already
    # carries the clue-relevant prerequisite. Resource-matched states must beat
    # unrelated remote direct-action clues.
    deferred_remote: list[tuple[int, dict[str, Any], list[str], dict[str, Any]]] = []

    # Purpose: Handle supported for this operation.
    def supported(verb: str) -> bool:
        """Handle supported for this stage of the Interactive Fiction pipeline."""
        return _puzzle_verb_is_supported(graph, verb)

    # Purpose: Add the requested value.
    def add(command: str, hypothesis: dict[str, Any], *, attribution_kind: str = "hypothesis_action", source_room_id: str | None = None) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        command = re.sub(r"\s+", " ", str(command or "")).strip()
        if not command or command in actions:
            return
        head = (command.casefold().split() or [""])[0]
        if head not in DIRECTIONS and not supported(head):
            return
        actions.append(command)
        if record_generation:
            generated = hypothesis.setdefault("generated_commands", [])
            if command not in generated:
                generated.append(command)
                if len(generated) > 24:
                    del generated[:-24]
            # Attribution is deliberately stricter than generation. Route steps and
            # blocked-edge retests are useful parts of a clue plan, but they are not
            # themselves proof that the hypothesis advanced. Bind each generated
            # command to the structural room where it is valid so a common direction
            # such as WEST cannot later earn progress from an unrelated room.
            contexts = hypothesis.setdefault("generated_command_contexts", [])
            context = {
                "command": command,
                "kind": str(attribution_kind or "hypothesis_action"),
                "source_room_id": str(source_room_id if source_room_id is not None else room_id or ""),
            }
            if context not in contexts:
                contexts.append(context)
                if len(contexts) > 48:
                    del contexts[:-48]

    # Highest-score hypotheses first. If this room owns any hypothesis, service
    # only local hypotheses; do not spend planning time routing toward unrelated
    # remote clues while executable local work exists.
    solve_phase = graph.setdefault("analysis", {}).get("solve_phase") or {}
    committed_id = str(committed_hypothesis_id or "").strip()
    if not committed_id:
        committed_id = str(solve_phase.get("hypothesis_id") or "") if bool(solve_phase.get("active")) else ""
    committed = next((hyp for hyp in active if str(hyp.get("id") or "") == committed_id), None) if committed_id else None
    local_active = [hyp for hyp in active if str(hyp.get("room_id") or "") == room_id]
    # During solve mode the scheduler and semantic layer must execute the same
    # theory.  Do not merely sort the committed clue first and then append other
    # local experiments: that recreates the broad-service churn solve mode exists
    # to eliminate.  Outside solve mode retain normal local clue servicing.
    # A committed remote objective must not suppress an executable clue in the
    # exact room we are currently servicing. Local blocker instructions can be
    # prerequisites for reaching that remote objective (for example a paid
    # character gate). The objective executor still gets exclusive ownership
    # when it restores a state at its own target room.
    if committed is not None and str(committed.get("room_id") or "") == room_id:
        service_hypotheses = [committed]
    elif local_active:
        service_hypotheses = local_active
    elif committed is not None:
        service_hypotheses = [committed]
    else:
        service_hypotheses = active
    for hyp in service_hypotheses[:16]:
        target = _normalized_object_name(str(hyp.get("target") or ""))
        verb = str(hyp.get("verb") or "").casefold().strip()
        target_room_id = str(hyp.get("room_id") or "")
        if not target or not verb or not supported(verb):
            continue

        observation_l = re.sub(r"\s+", " ", str(probe.get("observation") or "")).casefold()
        target_visible = any(_name_matches(target, v) for v in visible_names)
        if not target_visible:
            target_words = re.findall(r"[a-z0-9'-]+", target.casefold())
            if target_words and all(re.search(rf"\b{re.escape(word)}\b", observation_l) for word in target_words[-2:]):
                target_visible = True
        target_tail = (re.findall(r"[a-z0-9'-]+", target.casefold()) or [target.casefold()])[-1]
        if target_tail and (
            re.search(rf"\b{re.escape(target_tail)}\b.{{0,24}}\bnowhere to be seen\b", observation_l)
            or re.search(rf"\bno\s+[^.!?]{{0,20}}\b{re.escape(target_tail)}\b", observation_l)
        ):
            target_visible = False
        plan = {
            "kind": "clue_hypothesis",
            "hypothesis_id": str(hyp.get("id") or ""),
            "clue_id": str(hyp.get("clue_id") or ""),
            "score": int(hyp.get("score") or 0),
            "verb": verb,
            "target": target,
            "target_role": str(hyp.get("target_role") or ""),
            "target_room_id": target_room_id,
            "target_visible": target_visible,
            "reason": str(hyp.get("reason") or ""),
        }

        # Carry strong actor-gate capabilities to the puzzle location before
        # trying anything generic. PAY/GIVE/OFFER prefer currency/treasure;
        # FEED prefers food. The ranking is generic semantic evidence.
        ranked_items = sorted(
            available,
            key=lambda item: (-_actor_blocker_item_score(graph, item, [verb]), item.casefold()),
        )
        useful_items = [item for item in ranked_items if _actor_blocker_item_score(graph, item, [verb]) > 0]
        evidence_l = str(hyp.get("evidence") or "").casefold()
        if verb == "pay" or "treasure" in evidence_l:
            useful_items = [
                item for item in ranked_items
                if is_currency_text(item) or is_treasure_text(item)
                or _object_role_for_name(graph, item) in {"currency", "treasure"}
            ]
            # Treasure and Value are one solver capability.  Payment can consume
            # treasure, but unresolved scoring value is a planning cost rather
            # than a prohibition: prefer scored/recoverable value when there is
            # a choice, while still allowing the only evidenced treasure to be
            # spent when progression requires it.
            if verb in VALUE_BLOCKER_INTERACTION_VERBS:
                useful_items = _rank_value_items_for_spend(graph, useful_items)
        elif verb == "feed" or re.search(r"\bfood\b", evidence_l):
            useful_items = [
                item for item in ranked_items
                if is_food_text(item) or _object_role_for_name(graph, item) in {"food", "edible"}
            ]
        water_items = [item for item in available if "water" in item.casefold()]
        required_terms = [str(v).casefold().strip() for v in hyp.get("required_terms", []) or [] if str(v).strip()]
        evidence_l = str(hyp.get("evidence") or "").casefold()
        value_requirement = bool(
            any(is_currency_text(term) or is_treasure_text(term) or term in VALUE_REQUIREMENT_TERMS for term in required_terms)
            or any(token in evidence_l for token in VALUE_INSERTION_EVIDENCE_PHRASES)
        )
        required_items = [
            item for item in available
            if ((value_requirement and _is_value_item(graph, item))
                or any(term in item.casefold() for term in required_terms))
        ]

        if value_requirement and verb in VALUE_DELIVERY_VERBS and not required_items and not useful_items:
            known_values = _known_value_resource_routes(graph, probe)
            if known_values:
                resource = known_values[0]
                if str(resource.get("room_id") or "") == room_id:
                    add(f"take {resource['name']}", hyp, attribution_kind="route_prerequisite", source_room_id=room_id)
                    plan["prerequisite"] = "acquire_value_resource"
                elif resource.get("route"):
                    add(resource["route"][0], hyp, attribution_kind="route_prerequisite", source_room_id=room_id)
                    plan["prerequisite"] = "route_to_value_resource"
                    plan["route"] = resource["route"]
                plan["value_resource"] = resource["name"]
                plans.append(plan)
                continue


        if room_id and target_room_id and room_id != target_room_id:
            capability_ready = False
            remote_priority = 0
            if verb == "water":
                capability_ready = bool(water_items) or any(
                    "water" in str(v.get("content") or "").casefold() for v in vessels
                )
                if capability_ready:
                    remote_priority = 1000 + int(hyp.get("score") or 0)
            elif verb in CONTAINER_DEPOSIT_VERBS and required_terms:
                capability_ready = bool(required_items)
                if capability_ready:
                    remote_priority = 950 + int(hyp.get("score") or 0)
            elif verb in VALUE_OR_ACTOR_INTERACTION_VERBS:
                capability_ready = bool(useful_items)
                if capability_ready:
                    remote_priority = 900 + int(hyp.get("score") or 0)
            else:
                # Direct clue actions such as CLIMB/OPEN need no carried item,
                # but they rank below a state that already owns a required
                # resource/currency/food capability.
                capability_ready = True
                remote_priority = 100 + int(hyp.get("score") or 0)
            if capability_ready:
                route = _proven_room_path_actions(graph, room_id, target_room_id)
                if route:
                    plan["prerequisite"] = "route_capability_to_clue_target"
                    plan["route"] = route
                    plan["remote_priority"] = remote_priority
                    deferred_remote.append((remote_priority, hyp, route, plan))
            continue

        if not target_visible:
            # Stateful blockers are often absent until the player challenges the
            # connection they guard.  Hypothesis-wide attempt count is the wrong
            # suppression key here: route prerequisites can raise that count long
            # before the exact target-room state has ever tested the blocker.
            # Emit the evidence-backed blocked edge on every eligible state; the
            # authoritative scheduler's exact (state, action) attempted-key filter
            # still guarantees bounded execution.
            for puzzle in graph.get("unsolved_puzzles", []) or []:
                if str(puzzle.get("source_room_id") or "") != room_id:
                    continue
                for constraint in puzzle.get("constraints", []) or []:
                    blockers = [str(v) for v in constraint.get("blockers", []) or []]
                    if any(_name_matches(target, blocker) for blocker in blockers):
                        retry = str(constraint.get("action") or "").strip()
                        if retry:
                            add(
                                retry, hyp,
                                attribution_kind="blocked_edge_retry",
                                source_room_id=room_id,
                            )
                            plan["prerequisite"] = "retest_blocked_connection_for_target_state"
                            plan["retry"] = retry
                            break

            # An explicit actor clue plus a carried matching resource is also
            # enough evidence to try the directed interaction even when LOOK says
            # the stateful actor is currently absent.  This is essential for
            # blockers whose parser/routine accepts the payment/offer to summon or
            # satisfy them.  Parser rejection/no-op is bounded by exact-state
            # attempted_keys, so this does not become random verb spam.
            if str(hyp.get("target_role") or "") == "character" and useful_items and verb in VALUE_OR_ACTOR_INTERACTION_VERBS:
                for item in useful_items[:5]:
                    if _name_matches(item, target):
                        continue
                    templates = {

                        "pay": [

                            f"pay {item} to {target}",

                            f"pay {target} {item}",

                            f"pay over {item} to {target}",

                            f"give {item} to {target}",

                            f"offer {item} to {target}",

                            # Some actor tolls accept value only when it is
                            # physically thrown across/at the blocker.  Keep
                            # THROW after non-destructive PAY/GIVE/OFFER forms:
                            # it may consume the Value object.
                            f"throw {item} at {target}",

                        ],

                        "give": [f"give {item} to {target}", f"give {target} {item}"],

                        "offer": [f"offer {item} to {target}", f"offer {target} {item}", f"give {item} to {target}"],

                        "feed": [f"feed {target} {item}", f"give {item} to {target}"],

                        "show": [f"show {item} to {target}"],

                        "throw": [

                            f"throw {item} at {target}",

                            f"give {item} to {target}",

                            f"offer {item} to {target}",

                            f"pay {item} to {target}",

                            f"pay {target} {item}",

                        ],

                    }
                    parser_commands = _parser_binary_actor_commands(graph, verb, target, item)
                    for command in parser_commands + templates.get(verb, []):
                        add(command, hyp)
                if useful_items:
                    plan["prerequisite"] = plan.get("prerequisite") or "interact_with_stateful_actor_blocker"
                    plan["candidate_items"] = useful_items[:6]

            if len(actions) and (not plans or plans[-1].get("hypothesis_id") != plan["hypothesis_id"]):
                plans.append(plan)
            continue

        # Direct clue commands. Exact compiler key relationships can fully
        # specify UNLOCK without guessing a second object.
        if verb == "unlock":
            target_node = next((
                n for n in visible_nodes
                if _name_matches(str(n.get("name") or ""), target)
                and str(n.get("key_name") or "").strip()
            ), None)
            key_name = _normalized_object_name(str((target_node or {}).get("key_name") or ""))
            if key_name and any(_name_matches(key_name, item) for item in available):
                add(f"unlock {target} with {key_name}", hyp)
        if verb in STATE_CHANGE_PRIORITY_VERBS:
            add(f"{verb} {target}", hyp)

        if verb in CONTAINER_DEPOSIT_VERBS:
            for item in required_items[:5]:
                item_ref = _clue_required_item_reference(graph, item, required_terms)
                if supported("insert"):
                    # If the clue itself gives the complete imperative object
                    # ("Insert coins ..."), try that exact concise parser form
                    # before adding a target-qualified variant.
                    add(f"insert {item_ref}", hyp)
                    add(f"insert {item_ref} in {target}", hyp)
                if supported("put"):
                    add(f"put {item_ref} in {target}", hyp)

        if verb in VALUE_OR_ACTOR_INTERACTION_VERBS:
            for item in useful_items[:5]:
                if _name_matches(item, target):
                    continue
                templates = {

                    "pay": [

                        f"pay {item} to {target}",

                        f"pay {target} {item}",

                        f"pay over {item} to {target}",

                        f"give {item} to {target}",

                        f"offer {item} to {target}",

                        # Destructive payment fallback.  A clue that says PAY
                        # establishes Value+actor intent; THROW is a parser/
                        # mechanic variant, but comes last because it can lose
                        # the resource.
                        f"throw {item} at {target}",

                    ],

                    "give": [f"give {item} to {target}", f"give {target} {item}"],

                    "offer": [f"offer {item} to {target}", f"offer {target} {item}", f"give {item} to {target}"],

                    "feed": [f"feed {target} {item}", f"give {item} to {target}"],

                    "show": [f"show {item} to {target}"],

                    "throw": [

                        f"throw {item} at {target}",

                        f"give {item} to {target}",

                        f"offer {item} to {target}",

                        f"pay {item} to {target}",

                        f"pay {target} {item}",

                    ],

                }
                parser_commands = _parser_binary_actor_commands(graph, verb, target, item)
                for command in parser_commands + templates.get(verb, []):
                    add(command, hyp)

        # WATER is special only in the generic resource sense: a loaded water
        # vessel is stronger evidence than an arbitrary carried object.
        if verb == "water":
            # A direct WATER TARGET parser action is useful only when this exact
            # state carries a water capability; do not burn it globally.
            if water_items:
                add(f"water {target}", hyp)
            for item in water_items[:4]:
                if supported("pour"):
                    add(f"pour {item} on {target}", hyp)
                if supported("use"):
                    add(f"use {item} on {target}", hyp)
            for vessel in vessels[:6]:
                container = str(vessel.get("container") or "").strip()
                content = str(vessel.get("content") or "").casefold()
                if not container or "water" not in content:
                    continue
                if supported("pour"):
                    add(f"pour {container} on {target}", hyp)
                if supported("use"):
                    add(f"use {container} on {target}", hyp)

        plan["candidate_items"] = (
            water_items[:6] if verb == "water"
            else required_items[:6] if required_terms
            else useful_items[:6]
        )
        plan["generated"] = [c for c in hyp.get("generated_commands", []) if c in actions][-12:]
        plans.append(plan)

    # Do not abandon a room with executable clue work in order to chase a lower
    # remote hypothesis. Only route to another clue target when no local strong
    # hypothesis produced a command in this exact state.
    if not actions and deferred_remote:
        deferred_remote.sort(key=lambda item: (-item[0], -int(item[1].get("score") or 0)))
        _, hyp, route, plan = deferred_remote[0]
        add(
            route[0], hyp,
            attribution_kind="route_prerequisite",
            source_room_id=room_id,
        )
        plans.append(plan)

    return actions[:24], plans[:16]


# Purpose: Build a small high-value frontier around currently learned blockers.
def _dependency_directed_actions(graph: dict[str, Any], probe: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Build a small high-value frontier around currently learned blockers.

    This layer does not replace exhaustive traversal.  It moves evidence-backed
    prerequisite work ahead of generic inventory\u00d7target churn: interact with an
    explicitly named blocker, preserve/transform carried vessels, obtain visible
    resources, then re-apply those states to the blocked target.
    """
    logistics = _ensure_logistics(graph, probe)

    # Checkpoints created before the dependency ledger learned an actor gate may
    # already contain the same evidence in canonical unsolved-puzzle constraints.
    # Hydrate that evidence once so clue execution, successful-interaction retry,
    # and resume all use the same persistent dependency record.
    deps = logistics.setdefault("dependency_blockers", {})
    clue_hypotheses = _active_clue_hypotheses(graph)
    for puzzle in graph.get("unsolved_puzzles", []) or []:
        source_room_id = str(puzzle.get("source_room_id") or "")
        for constraint in puzzle.get("constraints", []) or []:
            blockers = [_normalized_object_name(str(v)) for v in constraint.get("blockers", []) or []]
            blockers = [v for v in blockers if v]
            action = str(constraint.get("action") or "").casefold().strip()
            if not blockers or action not in DIRECTIONS:
                continue
            room_name = _normalized_object_name(str(puzzle.get("location") or constraint.get("location") or ""))
            key = _dependency_key(room_name, f"exit:{action}")
            rec = deps.setdefault(key, {
                "room": room_name,
                "target": f"exit:{action}",
                "status": "active",
                "evidence": [],
                "blockers": list(blockers),
                "verb_hints": [],
                "attempts": int(constraint.get("attempts") or 0),
            })
            # Canonical unsolved discovery is authoritative.  Older checkpoints
            # could falsely mark a directional dependency resolved when the same
            # direction succeeded in an unrelated room.  Re-open that stale
            # ledger row until traversal through *this* source room is proven.
            rec["status"] = "active"
            rec["source_room_id"] = source_room_id
            rec.pop("resolved_by", None)
            rec.pop("resolved_state", None)
            rec["blocked_action"] = action
            rec["blocked_direction"] = action
            for blocker in blockers:
                if blocker not in rec.setdefault("blockers", []):
                    rec["blockers"].append(blocker)
                for hyp in clue_hypotheses:
                    if _name_matches(blocker, str(hyp.get("target") or "")):
                        verb = str(hyp.get("verb") or "").casefold().strip()
                        if verb in KNOWN_INTERACTION_VERBS and verb not in rec.setdefault("verb_hints", []):
                            rec["verb_hints"].append(verb)

    active = [
        rec for rec in deps.values()
        if str(rec.get("status") or "active") == "active"
    ]
    if not active:
        return [], []

    dictionary = set(_dictionary_words(graph))
    parser_verbs = _dictionary_verbs(graph)
    visible_names = [_normalized_object_name(v) for v in _observed_action_target_names(graph, probe)]
    visible_names += [
        _normalized_object_name(str(n.get("name") or ""))
        for n in _visible_structural_objects(graph, probe)
    ]
    visible_names = [v for i, v in enumerate(visible_names) if v and v not in visible_names[:i]]
    available = _available_object_names(graph, probe)
    vessels = _inventory_vessel_states(graph, probe)
    resources = _visible_liquid_resource_names(graph, probe)

    # Purpose: Handle recognized for this operation.
    def recognized(verb: str) -> bool:
        """Handle recognized for this stage of the Interactive Fiction pipeline."""
        head = verb.split()[0].casefold()
        if head not in KNOWN_INTERACTION_VERBS:
            return False
        return _verb_is_supported(graph, head)

    actions: list[str] = []
    plans: list[dict[str, Any]] = []
    # Purpose: Add the requested value.
    def add(command: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        command = re.sub(r"\s+", " ", str(command or "")).strip()
        if command and command not in actions:
            actions.append(command)

    # Powered-device restoration is itself a dependency chain.  Once the
    # required resource is actually carried, repair/restore must outrank
    # unrelated geography until the device state is verified again.
    power_chain_actions, power_chain_plans = powered_device_actions(
        graph, _inventory_names(probe), recognized
    )
    for command in power_chain_actions:
        add(command)
    plans.extend(power_chain_plans)

    # If this exact VM state carries a promising actor-gate capability but is
    # not currently at the learned blocker, route the state back through only
    # runtime-proven navigation.  This composes saved inventory capabilities
    # with blocker learning instead of hoping an arbitrary room-service state
    # eventually happens to carry the right object to the right boundary.
    current_room = _static_room_for_probe(graph, probe)
    current_room_id = str((current_room or {}).get("id") or "")
    for rec in active[-12:]:
        rec_blockers = [str(v) for v in rec.get("blockers", []) if str(v).strip()]
        if not rec_blockers or not any(_is_character_object_name(graph, blocker) for blocker in rec_blockers):
            continue
        blocker_hints = [str(v).casefold() for v in rec.get("verb_hints", [])]
        for blocker in rec_blockers:
            for clue in logistics.get("actor_clues", {}).values():
                if _name_matches(str(blocker), str(clue.get("actor") or "")):
                    blocker_hints.extend(str(v).casefold() for v in clue.get("verb_hints", []))
        capability_score = max((_actor_blocker_item_score(graph, item, blocker_hints) for item in available), default=0)
        dependency_room_id = _static_room_id_for_name(graph, str(rec.get("room") or ""))
        if capability_score > 0 and current_room_id and dependency_room_id and current_room_id != dependency_room_id:
            route = _proven_room_path_actions(graph, current_room_id, dependency_room_id)
            if route:
                add(route[0])
                plans.append({
                    "kind": "route_capability_to_actor_blocker",
                    "dependency_room": str(rec.get("room") or ""),
                    "dependency_room_id": dependency_room_id,
                    "blockers": list(rec.get("blockers", [])),
                    "verb_hints": sorted(set(blocker_hints)),
                    "capability_score": capability_score,
                    "route": route,
                })

    # 1. Explicit blockers from refusal text are the strongest evidence.
    for rec in active[-12:]:
        target = _normalized_object_name(str(rec.get("target") or ""))
        blockers = [_normalized_object_name(str(v)) for v in rec.get("blockers", []) if _normalized_object_name(str(v))]
        hints = [str(v).casefold() for v in rec.get("verb_hints", [])]
        visible_blockers = [b for b in blockers if any(_name_matches(b, v) for v in visible_names)]
        visible_target = bool(target and not target.startswith("exit:") and any(_name_matches(target, v) for v in visible_names))
        for blocker in blockers:
            for clue in logistics.get("actor_clues", {}).values():
                if _name_matches(blocker, str(clue.get("actor") or "")):
                    for hint in clue.get("verb_hints", []):
                        hint = str(hint).casefold()
                        if hint not in hints:
                            hints.append(hint)

        # A world-state change involving the blocker earns exactly one immediate
        # re-test of the blocked movement before any more speculative actor work.
        pending_retry = str(rec.get("retry_pending_action") or "").strip()
        if pending_retry:
            # Do not clear the obligation merely because an action candidate was
            # generated.  It remains owned until an authoritative traversal from
            # the dependency's exact source room proves the blocked edge crossed.
            add(pending_retry)
            plans.append({
                "kind": "verify_blocked_dependency_after_progress",
                "dependency_room": str(rec.get("room") or ""),
                "dependency_room_id": str(rec.get("source_room_id") or ""),
                "action": pending_retry,
                "blockers": list(rec.get("blockers", [])),
            })

        ranked_available = sorted(
            available,
            key=lambda item: (-_actor_blocker_item_score(graph, item, hints), item.casefold()),
        )
        for blocker in visible_blockers:
            for hint in hints:
                if recognized(hint) and hint not in VALUE_OR_ACTOR_INTERACTION_VERBS:
                    add(f"{hint} {blocker}")
            for item in ranked_available[:10]:
                if _name_matches(item, blocker):
                    continue
                clue_templates: list[tuple[str, str]] = []
                payment_value = _is_value_item(graph, item)
                if "pay" in hints and payment_value:
                    clue_templates += list(CLUE_PAYMENT_ACTOR_TEMPLATES)
                if "feed" in hints:
                    clue_templates += list(CLUE_FEED_ACTOR_TEMPLATES)
                if "throw" in hints and ("pay" not in hints or payment_value):
                    clue_templates += list(CLUE_THROW_ACTOR_TEMPLATES)
                if "show" in hints:
                    clue_templates += list(CLUE_SHOW_ACTOR_TEMPLATES)
                if "give" in hints and not any(v == "give" for v, _ in clue_templates):
                    clue_templates += list(CLUE_GIVE_ACTOR_TEMPLATES)
                if "offer" in hints and not any(v == "offer" for v, _ in clue_templates):
                    clue_templates += list(CLUE_OFFER_ACTOR_TEMPLATES)
                if set(hints) & COMBAT_VERBS:
                    clue_templates += list(CLUE_COMBAT_ACTOR_TEMPLATES)

                # Once the game has supplied a clue verb for this actor, stay
                # inside that clue family. The older generic USE/SHOW/GIVE/THROW
                # sweep is retained only when there is no clue at all.
                templates = clue_templates or list(CLUE_GENERIC_ITEM_TARGET_TEMPLATES)
                for verb, template in templates:
                    if recognized(verb):
                        add(template.format(item=item, target=blocker))

        # 2. Apply currently addressable resources/vessels directly to blocker.
        if visible_target:
            for vessel in vessels:
                container = vessel["container"]
                for verb, template in RESOURCE_CONTAINER_TARGET_TEMPLATES:
                    if recognized(verb):
                        add(template.format(item=container, target=target))
            for item in available[:10]:
                item_l = item.casefold()
                if any(token in item_l for token in RESOURCE_LIQUID_TERMS):
                    for verb, template in RESOURCE_ITEM_TARGET_TEMPLATES:
                        if recognized(verb):
                            add(template.format(item=item, target=target))
            for verb in RESOURCE_TARGET_VERBS:
                if recognized(verb):
                    add(f"{verb} {target}")

        plans.append({
            "kind": "dependency_directed_blocker",
            "target": target,
            "blockers": blockers,
            "verb_hints": hints,
            "visible_target": visible_target,
            "visible_blockers": visible_blockers,
        })

    # 3. With any unresolved blocker, visible liquid sources and carried vessels
    # become prerequisite-state opportunities.  If a vessel is already loaded,
    # preserve its useful state in ordinary churn but deliberately allow an
    # evidence-directed EMPTY -> FILL branch here so alternate contents can be
    # explored.  Each successful operation creates a separate VM snapshot.
    if resources and vessels:
        for vessel in vessels[:4]:
            container = vessel["container"]
            content = str(vessel.get("content") or "")
            if content:
                if recognized("empty"):
                    add(f"empty {container}")
                if recognized("pour"):
                    add(f"pour {container}")
            for resource in resources[:6]:
                if content and _name_matches(content, resource):
                    continue
                if recognized("fill"):
                    add(f"fill {container}")
                    add(f"fill {container} with {resource}")
                    add(f"fill {container} from {resource}")
                if recognized("put"):
                    add(f"put {resource} in {container}")
                if recognized("take"):
                    add(f"take {resource}")
        plans.append({
            "kind": "dependency_container_state_construction",
            "vessels": vessels,
            "visible_resources": resources,
        })

    return actions[:36], plans[:24]


# Purpose: Update dependency progress after state change.
def _update_dependency_progress_after_state_change(
    graph: dict[str, Any],
    source: dict[str, Any],
    target_probe: dict[str, Any],
    action: str,
    response: str,
) -> None:
    """Handle update dependency progress after state change for this stage of the Interactive Fiction pipeline."""
    logistics = _ensure_logistics(graph, target_probe)
    deps = logistics.get("dependency_blockers", {})
    if not deps:
        return
    visible_after = [_normalized_object_name(v) for v in _observed_action_target_names(graph, target_probe)]
    visible_after += [
        _normalized_object_name(str(n.get("name") or ""))
        for n in _visible_structural_objects(graph, target_probe)
    ]
    source_room = _room_label(str(source.get("observation") or ""))
    target_room = _room_label(str(target_probe.get("observation") or ""))
    source_room_node = _static_room_for_probe(graph, source) or {}
    source_room_id = str(source.get("structural_room_id") or source_room_node.get("id") or "").strip()
    for rec in deps.values():
        if str(rec.get("status") or "") != "active":
            continue
        # A directional success proves only the dependency whose exact source
        # room produced it.  The old global direction-only test let e.g. a
        # NORTHEAST move in an unrelated room falsely resolve another room's
        # NORTHEAST blocker.
        dependency_room_id = str(rec.get("source_room_id") or "").strip()
        dependency_room = _normalized_object_name(str(rec.get("room") or ""))
        source_room_norm = _normalized_object_name(source_room)
        same_dependency_source = bool(
            (dependency_room_id and source_room_id and dependency_room_id == source_room_id)
            or (
                not dependency_room_id
                and dependency_room
                and source_room_norm
                and _name_matches(dependency_room, source_room_norm)
            )
        )
        if not same_dependency_source:
            continue
        blockers = [_normalized_object_name(str(v)) for v in rec.get("blockers", []) if _normalized_object_name(str(v))]
        dep_target = str(rec.get("target") or "")
        blocked_action = str(rec.get("blocked_action") or "").strip()
        if dep_target.startswith("exit:"):
            blocked_direction = dep_target.split(":", 1)[1]
            if source_room != target_room and _canonical_direction_from_action(action) == blocked_direction:
                rec["status"] = "resolved"
                rec["resolved_by"] = action
                rec["resolved_state"] = str(target_probe.get("signature") or "")
                rec["retry_pending_action"] = ""
            elif source_room == target_room and blocked_action:
                blocker_disappeared = bool(blockers) and all(
                    not any(_name_matches(blocker, v) for v in visible_after)
                    for blocker in blockers
                )
                blocker_was_targeted = any(
                    blocker.casefold() in str(action or "").casefold()
                    or any(token and re.search(rf"\b{re.escape(token)}\b", str(action or "").casefold()) for token in re.findall(r"[a-z0-9'-]+", blocker.casefold())[-1:])
                    for blocker in blockers
                )
                if blocker_disappeared or blocker_was_targeted:
                    rec["retry_pending_action"] = blocked_action
        elif blockers and source_room == target_room:
            if all(not any(_name_matches(blocker, v) for v in visible_after) for blocker in blockers):
                rec["status"] = "resolved"
                rec["resolved_by"] = action
                rec["resolved_state"] = str(target_probe.get("signature") or "")
        target = _normalized_object_name(dep_target)
        if target and target.casefold() in str(action or "").casefold():
            rec["last_progress_action"] = action
            rec["last_progress_response"] = re.sub(r"\s+", " ", str(response or "")).strip()[:500]
            rec["last_progress_state"] = str(target_probe.get("signature") or "")
    logistics.setdefault("dependency_progress", []).append({
        "from_state": str(source.get("signature") or ""),
        "to_state": str(target_probe.get("signature") or ""),
        "action": action,
        "room": target_room,
    })
    if len(logistics["dependency_progress"]) > 500:
        del logistics["dependency_progress"][:-500]


# Purpose: Return a shrinking inventory\u00d7world probe budget as topology search stalls.
def _adaptive_inventory_churn_budget(graph: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Return a shrinking inventory\u00d7world probe budget as topology search stalls.

    Inventory cycling is valuable for puzzle solving, but when room discovery is
    still a small fraction of the static map and thousands of attempts have
    elapsed since the last new room, exhaustive inventory permutations are the
    wrong use of the frontier.  Keep a small deterministic recovery allowance
    while progressively shifting work toward navigation/boundary search.

    The budget is intentionally derived only from generic traversal metrics:
    attempts since the last room and observed/static room coverage.
    """
    analysis = graph.setdefault("analysis", {})
    attempts_since_room = max(0, int(analysis.get("attempts_since_last_room") or 0))
    critical_threshold = max(1, int(analysis.get("critical_stagnation_threshold") or 600))
    static_rooms = max(0, int(analysis.get("location_count") or analysis.get("structural_room_count") or 0))
    observed_rooms = len(_observed_static_room_ids(graph)) if static_rooms else 0
    coverage = min(1.0, max(0.0, (observed_rooms / static_rooms) if static_rooms else 1.0))

    # 48 is the ordinary per-state ceiling.  Once we are beyond the critical
    # stagnation threshold, low map coverage progressively suppresses churn.
    # At extreme stalls with <25% coverage this asymptotically reaches four
    # commands, preserving an occasional puzzle-state recovery probe without
    # allowing inventory cycling to dominate traversal.
    stall_ratio = min(8.0, attempts_since_room / float(critical_threshold))
    low_coverage_weight = max(0.0, 1.0 - coverage)
    pressure = min(1.0, (stall_ratio / 4.0) * low_coverage_weight)
    budget = max(4, min(48, int(round(48.0 * ((1.0 - pressure) ** 2)))))

    # Do not throttle before directed stagnation.  The adaptive policy is for
    # long stalls, not ordinary local puzzle exploration.
    directed_threshold = max(1, critical_threshold // 2)
    if attempts_since_room < directed_threshold:
        budget = 48

    info = {
        "budget": budget,
        "attempts_since_room": attempts_since_room,
        "observed_rooms": observed_rooms,
        "static_rooms": static_rooms,
        "room_coverage": coverage,
        "pressure": pressure,
    }
    analysis["inventory_churn_budget"] = budget
    analysis["inventory_churn_room_coverage"] = coverage
    analysis["inventory_churn_pressure"] = pressure
    return budget, info


# Purpose: Infer which grammar families are useful in the *current* VM state.
def _runtime_grammar_capabilities(graph: dict[str, Any], probe: dict[str, Any]) -> set[str]:
    """Infer which grammar families are useful in the *current* VM state.

    This does not replace the semantic object-specific action generators.  It
    selectively promotes a bounded slice of the story's own recovered parser
    grammar when the room/inventory proves that family is currently relevant.
    """
    roles = {str(node.get('semantic_role') or 'object') for node in _visible_structural_objects(graph, probe)}
    inventory = bool(_available_object_names(graph, probe))
    # Baseline movement/perception already have dedicated fast-path actions.
    # Start empty so recovered grammar is promoted only by *additional* runtime
    # semantic capability, avoiding a new per-state grammar tax.
    caps: set[str] = set()
    if inventory or roles - {'room', 'fixture'}:
        caps.add('inventory')
    if roles & {'container', 'supporter'} or inventory:
        caps.add('placement')
    if roles & {'portal', 'portal_candidate', 'container', 'fixture', 'device'}:
        caps.add('mechanical')
    if roles & {'character'}:
        caps.update({'characters', 'combat'})
    if roles & {'plant', 'liquid', 'fluid', 'food', 'edible', 'light', 'container'}:
        caps.add('resources')
    # Active actionable puzzle evidence can request a capability even when the
    # responsible object is currently hidden or represented indirectly.
    room = _static_room_for_probe(graph, probe)
    room_id = str((room or {}).get('id') or '')
    for puzzle in graph.get('unsolved_puzzles', []) or []:
        if not isinstance(puzzle, dict) or not puzzle.get('pathfinder_relevant'):
            continue
        if room_id and str(puzzle.get('source_room_id') or '') != room_id:
            continue
        if str(puzzle.get('category') or '') == 'discovery':
            caps.update({'navigation', 'resources', 'placement'})

    # Supporting constraints refine *how* to solve the discovery puzzle without
    # being counted as additional puzzles themselves.
    for constraint in graph.get('unsolved_constraints', []) or []:
        if not isinstance(constraint, dict) or not constraint.get('pathfinder_relevant'):
            continue
        if room_id and str(constraint.get('source_room_id') or '') != room_id:
            continue
        category = str(constraint.get('category') or '')
        if category == 'darkness':
            caps.update({'resources', 'mechanical'})
        elif category == 'access':
            caps.update({'mechanical', 'placement'})
        elif category == 'character':
            caps.update({'characters', 'combat'})
        elif category in {'prerequisite', 'hazard', 'conditional'}:
            caps.update({'placement', 'mechanical', 'resources'})
    return caps


# Purpose: Handle grammar command display group for this operation.
def _grammar_command_display_group(command: str) -> str:
    """Handle grammar command display group for this stage of the Interactive Fiction pipeline."""
    command = re.sub(r'\s+', ' ', str(command or '')).strip()
    if not command:
        return 'other'
    head, _, rest = command.partition(' ')
    return _grammar_display_group(head, rest)

# Purpose: Return focused actions first and parser-grammar fallbacks second.
def _candidate_action_tiers(graph: dict[str, Any], probe: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return focused actions first and parser-grammar fallbacks second.

    The focused tier is always exhausted for a state.  The fallback tier is
    attempted only when the focused tier produces no new semantic state.  This
    avoids the old parser-verb \u00d7 noun cross product on every state while still
    giving dead ends a broader vocabulary search.
    """
    dictionary = set(_dictionary_words(graph))
    parser_verbs = _dictionary_verbs(graph)
    nouns = _candidate_nouns(graph, probe)
    inventory_nouns = _available_object_names(graph, probe)
    inventory_aliases: list[str] = []
    for phrase in inventory_nouns:
        value = re.sub(r"\s+", " ", phrase.casefold()).strip(" .,:;!?\t")
        if value and value not in inventory_aliases:
            inventory_aliases.append(value)
        for word in re.findall(r"[a-z][a-z0-9'-]*", value):
            if len(word) >= 3 and word not in inventory_aliases:
                inventory_aliases.append(word)

    inventory_alias_set = set(inventory_aliases)
    target_nouns = [noun for noun in nouns if noun.casefold() not in inventory_alias_set]
    structural_by_name = {str(n.get("name") or "").casefold(): n for n in _visible_structural_objects(graph, probe)}

    # Purpose: Handle structural node for this operation.
    def structural_node(noun: str) -> dict[str, Any] | None:
        """Handle structural node for this stage of the Interactive Fiction pipeline."""
        exact = structural_by_name.get(noun.casefold())
        if exact:
            return exact
        for name, node in structural_by_name.items():
            if noun.casefold() in name.split() or name in noun.casefold():
                return node
        return None

    # Purpose: Handle structural role for this operation.
    def structural_role(noun: str) -> str:
        """Handle structural role for this stage of the Interactive Fiction pipeline."""
        node = structural_node(noun)
        role = str((node or {}).get("semantic_role") or "object")
        tags = {str(v) for v in ((node or {}).get("semantic_tags") or [])}
        if "device" in tags and role in {"object", "fixture", "supporter"}:
            return "device"
        # Static object-role recovery is intentionally conservative and can leave
        # obviously animate nouns (for example a cave bear) as plain objects.
        # Runtime semantics may safely refine only the generic OBJECT bucket from
        # the visible noun itself; explicit compiler roles still win.  This makes
        # carried food/treasure interaction grammar available to creatures without
        # hard-coding a story or creature name.
        if role == "object" and is_character_text(noun):
            return "character"
        if role == "object" and is_food_text(noun):
            return "edible"
        return role

    # Purpose: Handle structural character kind for this operation.
    def structural_character_kind(noun: str) -> str:
        """Handle structural character kind for this stage of the Interactive Fiction pipeline."""
        node = structural_node(noun)
        return str((node or {}).get("character_kind") or "")

    analysis = graph.setdefault("analysis", {})
    stagnation_level = str(analysis.get("stagnation_level") or "normal")
    critical_stagnation = stagnation_level == "critical"
    directed_stagnation = stagnation_level in {"directed", "critical"}

    # Puzzle solving is intentionally closed-world. Once this exact room owns
    # an actionable discovery/puzzle obligation (or the run has entered directed
    # stagnation), semantic generators may use only verbs evidenced by the story:
    # Z-machine/parser grammar or verbs literally observed in game prose.
    local_mode_room = _static_room_for_probe(graph, probe) or {}
    local_mode_room_id = str(local_mode_room.get("id") or probe.get("structural_room_id") or "")
    local_puzzle_solving_mode = bool(
        directed_stagnation
        or any(
            isinstance(puzzle, dict)
            and str(puzzle.get("status") or "") == "unsolved"
            and bool(puzzle.get("pathfinder_relevant", True))
            and str(puzzle.get("source_room_id") or "") == local_mode_room_id
            for puzzle in (graph.get("unsolved_puzzles", []) or graph.get("puzzles", []) or [])
        )
    )
    probe["puzzle_solving_mode"] = local_puzzle_solving_mode

    # Purpose: Handle recognized for this operation.
    def recognized(verb: str) -> bool:
        """Handle recognized for this stage of the Interactive Fiction pipeline."""
        head = verb.split()[0].casefold()
        if local_puzzle_solving_mode:
            return _puzzle_verb_is_supported(graph, head)
        return _verb_is_supported(graph, head)

    focused: list[str] = []
    fallback: list[str] = []
    # Candidate construction can produce several thousand parser-grammar
    # fallbacks in a mature story.  Linear ``command in list`` duplicate checks
    # made building that list quadratic and became visible precisely when the
    # crawler entered stagnation.  Preserve list order for execution while a
    # companion set provides O(1) duplicate suppression.
    candidate_seen: set[str] = set()
    constraint_actions, constraint_plans = _constraint_directed_actions(graph, probe)
    probe["constraint_plans"] = constraint_plans

    # A portal whose crossing is already runtime-proven to an observed room is
    # transit topology, not a standing invitation to exhaust inventory/object
    # permutations.  Forced acquisition of genuinely visible new objects is
    # enforced separately by traverse_zmachine, while route/portal preparation
    # remains available below.  This keeps Agatha moving through solved gateways
    # instead of repeatedly servicing inventory experiments at them.
    local_room_for_transit = _static_room_for_probe(graph, probe)
    local_room_id_for_transit = str((local_room_for_transit or {}).get("id") or "")
    local_role_for_transit = (
        classify_room_roles(graph, observed=_observed_static_room_ids(graph)).get(local_room_id_for_transit, {})
        if local_room_id_for_transit else {}
    )
    portal_transit_mode = bool(
        local_role_for_transit.get("portal_room")
        and local_role_for_transit.get("proven_portal_passage")
        and not local_role_for_transit.get("unresolved_interaction_boundary")
        and int(local_role_for_transit.get("progression_puzzles") or 0) == 0
        and int(local_role_for_transit.get("known_unexplored_exits") or 0) == 0
    )
    probe["portal_transit_mode"] = portal_transit_mode

    # Purpose: Add the requested value.
    def add(bucket: list[str], command: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        command = re.sub(r"\s+", " ", command).strip()
        if command and command not in candidate_seen:
            candidate_seen.add(command)
            bucket.append(command)

    # Purpose: Do not synthesize traversal commands from recovered parser grammar.
    def parser_grammar_commands() -> tuple[list[str], list[str]]:
        """Do not synthesize traversal commands from recovered parser grammar.

        The Inform grammar table is still retained in the graph for inspection
        and parser-support checks, but it is descriptive evidence rather than a
        command generator.  Command candidates come from the curated semantic
        vocabulary and affordance-specific generators above/below.  This avoids
        the recovered grammar's verb \u00d7 object \u00d7 object Cartesian frontier while
        keeping game-specific parser knowledge available for validation.
        """
        return [], []

    # Direct runtime-visible acquisition is separately forced by the traversal
    # loop.  During ordinary exploration, item acquisition stays focused.  Once
    # room discovery has critically stagnated, historical/non-forced TAKE work
    # is demoted so inventory permutations cannot outrank the known topological
    # boundary.
    for command in _item_take_actions(graph, probe):
        add(fallback if directed_stagnation else focused, command)
    for command in _logistics_actions(graph, probe):
        add(focused, command)

    # Finish active reversible tests before unrelated exploration.
    # A half-finished DROP/PICKUP or containment restore must remain atomic.
    for command in _pending_room_object_test_actions(graph, probe):
        add(focused, command)
    for command in _pending_package_room_test_actions(graph, probe):
        add(focused, command)

    # New object/container compatibility is useful during normal search, but it
    # is not topological progress. Under critical stagnation it becomes fallback
    # work unless dependency evidence explicitly promotes the relationship.
    for command in _containment_learning_actions(graph, probe):
        add(fallback if directed_stagnation else focused, command)

    # A contained animate actor is an already-constructed puzzle capability.
    # When another actor/blocker is visible, consume that capability before any
    # broad item-pair matrix (and even during critical stagnation).
    contained_actor_actions = _contained_animate_blocker_actions(graph, probe)
    probe["contained_animate_blocker_actions"] = list(contained_actor_actions)
    for command in contained_actor_actions:
        add(focused, command)

    # Strong story-authored clue hypotheses outrank ordinary dependency work.
    # This is the missing Objective -> Puzzle -> Clue -> Hypothesis -> Action
    # layer: PAY TROLL and WATER ... PLANT become explicit plans with generic
    # prerequisites instead of waiting behind local command churn.
    hypothesis_actions, hypothesis_plans = _clue_hypothesis_actions(graph, probe)
    probe["clue_hypothesis_plans"] = hypothesis_plans
    for command in hypothesis_actions:
        add(focused, command)

    # Tight/squeeze prose is itself puzzle evidence. Test the passage and
    # progressively minimize inventory in exact child VM states.
    tight_actions, tight_plans = _tight_passage_inventory_actions(graph, probe)
    probe["tight_passage_plans"] = tight_plans
    for command in tight_actions:
        add(focused, command)

    # Evidence-backed dependency work outranks broad local churn.  This is the
    # deliberate prerequisite layer: satisfy a learned blocker or construct a
    # promising container/resource state before trying the full inventory\u00d7world
    # matrix.
    dependency_actions, dependency_plans = _dependency_directed_actions(graph, probe)
    probe["dependency_plans"] = dependency_plans
    for command in dependency_actions:
        add(focused, command)

    # Dialogue is clue-driven only. The engine never synthesizes random SAY,
    # ASK, or TELL permutations. A spoken phrase must have been harvested from
    # game prose and grounded to this room, something visible here, a linked
    # puzzle, or a visible character named by that clue.
    dialogue_room = _static_room_for_probe(graph, probe) or {}
    dialogue_room_id = str(dialogue_room.get("id") or probe.get("structural_room_id") or "")
    visible_dialogue_nodes = _visible_structural_objects(graph, probe)
    visible_dialogue_names = [
        _normalized_object_name(str(node.get("name") or ""))
        for node in visible_dialogue_nodes
        if _normalized_object_name(str(node.get("name") or ""))
    ]
    visible_dialogue_characters = [
        _normalized_object_name(str(node.get("name") or ""))
        for node in visible_dialogue_nodes
        if str(node.get("semantic_role") or "") in ACTOR_ROLES
        and _normalized_object_name(str(node.get("name") or ""))
    ]
    grounded_dialogue = dialogue_candidates(
        graph,
        room_id=dialogue_room_id,
        visible_names=visible_dialogue_names,
        visible_characters=visible_dialogue_characters,
    )
    dialogue_commands, dialogue_plans = dialogue_actions(grounded_dialogue, recognized)
    probe["dialogue_plans"] = dialogue_plans
    for command in dialogue_commands:
        add(focused, command)

    # Farm nouns/verbs from clues, but keep the command space closed-world. A
    # clue noun must also exist in parser noun metadata or structural object
    # vocabulary; the verb must have been observed in that clue and will still
    # pass the final puzzle evidence gate below. EXAMINE/SEARCH/READ are added
    # only when this story's parser actually exposes them.
    clue_term_plans = clue_term_candidates(
        graph, room_id=dialogue_room_id, dictionary_nouns=set(_dictionary_nouns(graph))
    )
    probe["clue_term_plans"] = clue_term_plans
    for clue_plan in clue_term_plans[:12]:
        clue_verbs = [str(v).casefold().strip() for v in clue_plan.get("verbs", []) if str(v).strip()]
        for noun in clue_plan.get("nouns", [])[:8]:
            for verb in clue_verbs[:6]:
                if recognized(verb):
                    add(focused, f"{verb} {noun}")
            for verb in PERCEPTION_PROBE_VERBS:
                if recognized(verb):
                    add(focused, f"{verb} {noun}")

    # Undiscovered Frontier includes both geography and room-local objects.
    # If the structural object table says an as-yet-unobserved object belongs to
    # this exact room, actively try to expose it before wandering away.  This is
    # exact structural-ID work, never printed-room-name inference.
    undiscovered_object_frontier = _undiscovered_structural_object_frontier(graph, probe)
    probe["undiscovered_object_frontier"] = undiscovered_object_frontier
    for command in _undiscovered_structural_object_actions(graph, probe, undiscovered_object_frontier):
        add(focused, command)

    # Navigation is topology work and must not be starved by the parser's full
    # interaction vocabulary. Runtime-visible acquisition has already been
    # forced by traverse_zmachine, and evidence-backed dependency work above may
    # still solve a known blocker first. After those invariants, immediately try
    # structural exits whose destination has not yet been observed. This keeps
    # a richer grammar from turning every room into hundreds or thousands of
    # speculative object commands before the crawler simply walks onward.
    unseen_directions, seen_directions = _static_room_direction_frontiers(graph, probe)
    for direction in unseen_directions:
        add(focused, direction)

    # Stateful inventory/object work remains fully reachable, but it follows the
    # unexplored topological boundary. Once movement ceases to produce new rooms
    # the state is requeued and these actions are tried normally. Under critical
    # stagnation they are demoted further to fallback as before.
    stateful_actions, stateful_plans = _stateful_puzzle_actions(graph, probe)
    probe["stateful_puzzle_plans"] = stateful_plans
    for command in stateful_actions:
        add(fallback if directed_stagnation else focused, command)

    churn_actions, churn_plans = _inventory_frontier_churn_actions(graph, probe)
    churn_budget, churn_policy = _adaptive_inventory_churn_budget(graph)
    probe["inventory_frontier_churn_plans"] = churn_plans
    probe["inventory_frontier_churn_policy"] = churn_policy
    for command in churn_actions[:churn_budget]:
        add(fallback if directed_stagnation else focused, command)

    # Every available object is still eventually USE/DROP/PICKUP tested. During
    # critical stagnation this is fallback work: exact-state object matrices are
    # precisely the combinatorial branch that must not starve map expansion.
    for command in _start_next_room_object_test(graph, probe):
        add(fallback if directed_stagnation else focused, command)

    # Constraint/pathfinder actions remain ahead of loops/backtracking.
    for command in constraint_actions:
        add(focused, command)
    constraint_mode = bool(constraint_actions)

    # Then probe remaining structural directions. If static structure cannot be
    # resolved, use the complete compass set.
    structural_directions = _static_room_direction_actions(graph, probe)
    if structural_directions:
        remaining_directions = [
            d for d in structural_directions
            if d not in unseen_directions
        ]
    else:
        remaining_directions = _defer_immediate_reverse(
            probe, _fair_direction_order(probe, DIRECTIONS)
        )

    for direction in remaining_directions:
        add(focused, direction)

    # Static Z structure is a navigation accelerator, not an authority on the
    # parser's runtime movement surface.  Computed/conditional exits and some
    # classic binaries cannot be represented as a direct structural_exit.  If
    # we restrict a room to only statically recovered directions, traversal can
    # permanently strand itself in a small connected component while thousands
    # of grammar fallbacks churn.  Probe every remaining canonical direction
    # after the structural directions, but still before broad object/grammar
    # fallback.  Already-attempted state/action keys make this finite.
    for direction in _defer_immediate_reverse(
        probe, _fair_direction_order(probe, DIRECTIONS)
    ):
        add(focused, direction)

    for direction in (unseen_directions + remaining_directions):
        add(focused, f"crawl {direction}")

    # A few harmless global actions can expose status or time-driven changes.
    for verb in COMMON_BARE_VERBS:
        if recognized(verb) or verb in WAIT_SCORE_VERBS:
            add(focused, verb)
    # CROSS/ENTER without an explicit noun are common parser-defined passage
    # actions around bridges, chasms, ferries and similar access puzzles.  Keep
    # them focused only when a Portal or Character is actually present.
    local_roles = {
        str(node.get("semantic_role") or "")
        for node in _visible_structural_objects(graph, probe)
    }
    if local_roles & {"portal", "portal_candidate", "character"}:
        for verb in PORTAL_ENTRY_VERBS:
            if recognized(verb):
                add(focused, verb)

    # High-value object operations. Structural Z-object roles suppress
    # nonsensical actions: containers receive Insert/Search, portals receive
    # Enter/Unlock, supporters receive PutOn, etc. Name heuristics remain only
    # for binaries whose compiler attributes cannot be identified.
    for noun in target_nouns:
        noun_l = noun.casefold()
        role = structural_role(noun)
        if recognized("examine"):
            add(focused, f"examine {noun}")
        matching_node = next(
            (
                node for node in _visible_structural_objects(graph, probe)
                if _name_matches(str(node.get("name") or ""), noun)
            ),
            None,
        )
        matching_tags = {str(v) for v in (matching_node or {}).get("semantic_tags", []) or []}
        if "readable" in matching_tags or is_readable_text(noun):
            for command in readable_actions(noun, recognized):
                add(focused, command)
        if role not in {"fixture", "portal", "portal_candidate", "character", "plant", "liquid"} and recognized("take"):
            add(focused, f"take {noun}")
        if role == "container":
            for verb in PORTAL_STATE_PROBE_VERBS:
                if recognized(verb): add(focused, f"{verb} {noun}")
        elif role in {"portal", "portal_candidate"}:
            # Prefer useful stable portal states. CLOSE/LOCK remain available in
            # broad grammar fallback for puzzles that genuinely require them,
            # but they must not compete with OPEN/UNLOCK/ENTER during normal
            # traversal.
            for verb in PORTAL_FALLBACK_VERBS:
                if recognized(verb): add(focused, f"{verb} {noun}")
        elif role == "supporter":
            if recognized("search"): add(focused, f"search {noun}")
        elif role == "plant":
            # Plants are Actor-priority stateful targets and are explicitly
            # climbable traversal candidates.  The structural noun may remain
            # "plant" while room prose changes to "beanstalk" after watering,
            # so service both the stable noun and mature live aliases.
            plant_water_resources, plant_water_containers = _plant_water_state(graph, probe)
            plant_node = matching_node or {}
            for command in plant_actions(
                noun, inventory_aliases, _carried_container_names(graph, probe), recognized,
                water_resources=plant_water_resources,
                water_containers=plant_water_containers,
                post_water=_plant_recently_watered(graph, plant_node),
            ):
                add(focused, command)
            for plant_alias in plant_climbable_aliases(str(probe.get("observation") or "")):
                if not _name_matches(plant_alias, noun):
                    for command in plant_actions(
                        plant_alias, inventory_aliases, _carried_container_names(graph, probe), recognized,
                        water_resources=plant_water_resources,
                        water_containers=plant_water_containers,
                        post_water=_plant_recently_watered(graph, plant_node),
                    ):
                        if command.casefold().startswith("climb "):
                            add(focused, command)
        elif role == "currency":
            for command in currency_actions(noun, recognized):
                add(focused, command)
        elif role == "character":
            # Characters receive autonomous-agent interaction vocabulary.
            # but do not inherit animal/NPC capture vocabulary. Their stateful
            # WATER/FEED/USE/POUR actions are generated above.
            if structural_character_kind(noun) == "environmental_actor":
                for verb in CHARACTER_DIALOGUE_PROBE_VERBS:
                    if recognized(verb):
                        add(focused, f"{verb} {noun}")
            else:
                # Direct actor probes. GIVE is intentionally handled below as the
                # grammatically useful ``give <inventory item> to <character>``
                # combination rather than the incomplete ``give <character>``.
                for verb in CHARACTER_DIRECT_PROBE_VERBS:
                    if recognized(verb):
                        add(focused, f"{verb} {noun}")
        elif role == "edible":
            # Preserve consumables in inventory/cache unless puzzle evidence
            # gives us a reason to consume or give them away.
            pass
        elif role == "wearable" and recognized("wear"):
            add(focused, f"wear {noun}")
        elif role == "device":
            # Devices are deliberately broad, overlapping manipulable scenery.
            # Use the story's recovered grammar to bound generic operations;
            # bridges/gorges can therefore expose CROSS/CLIMB/ENTER while
            # inscriptions/signs expose READ without any story-specific names.
            for command in device_actions(noun, recognized):
                add(focused, command)
            if recognized("light"):
                add(focused, f"light {noun}")
        else:
            for verb in GENERIC_OBJECT_FALLBACK_VERBS:
                if recognized(verb): add(focused, f"{verb} {noun}")

        # Conservative lexical fallback for non-Inform binaries.
        if role == "object" and any(token in noun_l for token in PORTAL_FALLBACK_NOUNS):
            for verb in PORTAL_FALLBACK_VERBS:
                if recognized(verb): add(focused, f"{verb} {noun}")

    # If the Z object itself identifies a key for a visible lockable portal,
    # put that exact relationship at the front of the focused frontier.
    exact_priority: list[str] = []
    exact_portal_nodes = list(_visible_structural_objects(graph, probe))
    local_exact_room = _static_room_for_probe(graph, probe) or {}
    local_exact_room_no = int(local_exact_room.get("object_number") or 0)
    local_exact_room_id = str(local_exact_room.get("id") or probe.get("structural_room_id") or "")
    # A closed/hidden portal can be absent from runtime-visible nouns precisely
    # when we need its key. Compiler portal ownership/connected-room metadata is
    # exact enough to include it at this room without globally spraying portals.
    for node in graph.get("nodes", []) or []:
        if node.get("type") != "object" or str(node.get("semantic_role") or "") not in {"portal", "portal_candidate"}:
            continue
        connected = {int(v) for v in node.get("connected_rooms", []) or [] if str(v).isdigit()}
        parent_no = int(node.get("parent") or 0)
        if local_exact_room_no and (parent_no == local_exact_room_no or local_exact_room_no in connected):
            if all(str(existing.get("id") or "") != str(node.get("id") or "") for existing in exact_portal_nodes):
                exact_portal_nodes.append(node)
    for node in exact_portal_nodes:
        if str(node.get("semantic_role") or "") not in {"portal", "portal_candidate"}:
            continue
        key_name = str(node.get("key_name") or "").casefold().strip()
        portal_name = str(node.get("name") or "").casefold().strip()
        if not key_name or not portal_name:
            continue
        if any(key_name == alias or key_name.endswith(" " + alias) or alias.endswith(" " + key_name) for alias in inventory_aliases):
            if recognized("unlock"):
                exact_priority.append(f"unlock {portal_name} with {key_name}")
            if recognized("open"):
                exact_priority.append(f"open {portal_name}")
    for command in reversed(exact_priority):
        if command in focused:
            focused.remove(command)
        focused.insert(0, command)

    # Inventory-sensitive combinations are more likely to solve a gate than
    # arbitrary parser verbs, so probe them before broad fallback vocabulary.
    # For characters, treasure/currency/food are especially plausible payment,
    # offering or feeding resources, so try those before arbitrary tools.
    inventory_role_rank = {"treasure": 0, "currency": 1, "food": 2, "edible": 2, "character": 3, "object": 4}
    ranked_inventory_aliases = sorted(
        inventory_aliases,
        key=lambda item: (
            inventory_role_rank.get(structural_role(item), 5),
            item.casefold(),
        ),
    )
    for target in target_nouns:
        role = structural_role(target)
        for item in ranked_inventory_aliases:
            if target == item:
                continue
            templates: list[tuple[str, str]] = []
            if role in {"portal", "portal_candidate", "container"}:
                templates += list(FOCUSED_PORTAL_ITEM_TEMPLATES)
            if role == "container":
                templates += list(FOCUSED_CONTAINER_ITEM_TEMPLATES)
            if role == "supporter":
                templates += list(FOCUSED_SUPPORTER_ITEM_TEMPLATES)
            if role == "character":
                item_role = structural_role(item)
                # Carried resources are deliberate character interactions, not
                # generic grammar noise.  Food gets FEED/GIVE/OFFER/THROW first;
                # treasure/currency can be GIVEN/OFFERED/THROWN; and any carried
                # object may still be thrown when the parser supports it.  This
                # supports the generic chain FOOD -> creature state change ->
                # TAKE creature -> THROW carried creature at a later blocker.
                if item_role in {"food", "edible"}:
                    templates += list(FOCUSED_FOOD_CHARACTER_TEMPLATES)
                elif item_role in {"treasure", "currency"}:
                    templates += list(FOCUSED_VALUE_CHARACTER_TEMPLATES)
                else:
                    templates += list(FOCUSED_GENERIC_CHARACTER_TEMPLATES)
            if role == "object":
                templates += list(FOCUSED_GENERIC_OBJECT_TEMPLATES)
            for template, verb in templates:
                if recognized(verb):
                    add(focused, template.format(target=target, item=item))

    # Some games deliberately turn an autonomous creature into a portable puzzle
    # resource after an interaction (feeding, freeing, taming, etc.).  Try TAKE/GET
    # only *after* the carried-resource interaction matrix above, so a visible
    # creature with carried food is fed/offered/thrown-to before we attempt to pick
    # it up.  Once acquired, the same carried-item THROW matrix can apply that
    # creature to a later visible blocker.
    for target in target_nouns:
        if structural_role(target) != "character":
            continue
        if recognized("take"):
            add(focused, f"take {target}")
        if recognized("get"):
            add(focused, f"get {target}")

    # The story file remains the authoritative parser vocabulary, but recovered
    # grammar is *evidence*, not a license to put the complete instantiated
    # grammar on every state's hot path. The classified high-value relationships
    # above already cover creatures (GIVE/SHOW/CATCH/etc.), portals/containers
    # (OPEN/UNLOCK/PUT), supporters, devices, and ordinary visible objects. Keep
    # all remaining grammar-derived commands in dead-end fallback so they remain
    # eventually reachable without swamping navigation.
    grammar_targeted, grammar_broad = parser_grammar_commands()
    runtime_caps = _runtime_grammar_capabilities(graph, probe)
    promoted_grammar = 0

    ordered_sequences = _ordered_bare_grammar_sequences(graph)
    ordered_room = _static_room_for_probe(graph, probe) or {}
    ordered_room_id = str(ordered_room.get("id") or probe.get("structural_room_id") or "")
    for sequence_commands in ordered_sequences:
        if any((str(command or "").split() or [""])[0].casefold() not in KNOWN_INTERACTION_VERBS for command in sequence_commands):
            continue
        # Bare chant/incantation commands are dialogue-like even when the parser
        # implements each word as a zero-argument verb. Parser metadata proves
        # legality; clue context decides where the sequence is worth executing.
        if not clue_supports_ordered_phrase(
            graph, room_id=ordered_room_id, commands=sequence_commands
        ):
            continue
        sequence_action = _ordered_grammar_action(sequence_commands)
        add(focused, sequence_action)

    local_room = _static_room_for_probe(graph, probe)
    local_room_id = str((local_room or {}).get("id") or "")
    local_darkness = _active_darkness_constraint(graph, local_room_id)
    if local_darkness:
        # Parser-defined bare commands are disproportionately important for
        # alternate transport/magic transitions in classic IF.  Under a local
        # darkness capability obligation, promote a small safe subset so a
        # route that can carry the lamp into this room is discoverable without
        # waiting behind the complete fallback grammar.
        unsafe_bare = UNSAFE_BARE_COMMANDS
        bare_promoted = 0
        for command in grammar_broad:
            normalized = re.sub(r"\s+", " ", str(command or "")).strip().casefold()
            if not normalized or " " in normalized or normalized in unsafe_bare:
                continue
            add(focused, command)
            bare_promoted += 1
            if bare_promoted >= 24:
                break
        probe["darkness_bare_grammar_promoted"] = bare_promoted
    # Runtime semantic capability is an accelerator, not a new combinatorial
    # sweep. Promote at most 24 recovered commands whose grammar family matches
    # what is actually present/needed in this state; everything else remains
    # eventual fallback exactly as before.
    for command in grammar_targeted + grammar_broad:
        command_head = (str(command or "").split() or [""])[0].casefold()
        if command_head not in KNOWN_INTERACTION_VERBS:
            continue
        if promoted_grammar < 24 and _grammar_command_display_group(command) in runtime_caps:
            add(focused, command)
            promoted_grammar += 1
        else:
            add(fallback, command)
    probe['runtime_grammar_capabilities'] = sorted(runtime_caps)
    probe['runtime_grammar_promoted'] = promoted_grammar

    # Static Z-machine parser metadata plus runtime-confirmed verbs are the
    # normal command universe. Keep exactly one evidence-backed, story-global
    # discovery probe in fallback as a safety valve for custom parser code.
    discovery_actions = (
        [] if local_puzzle_solving_mode
        else _bounded_generic_verb_discovery_actions(graph, probe)
    )
    probe['generic_verb_discovery_actions'] = list(discovery_actions)
    probe['generic_verb_discovery_suppressed_for_puzzle'] = bool(local_puzzle_solving_mode)
    for command in discovery_actions:
        add(fallback, command)

    # A strong clue hypothesis is the solver's deliberate plan, not another
    # candidate mixed into local-service churn. Forced exact-visible acquisition
    # happens outside this tier, so when a hypothesis can act now (or supplies a
    # prerequisite route), put it immediately after any half-finished reversible
    # test and demote unrelated semantic experiments. This is what makes a state
    # carrying water head toward the plant instead of servicing CLIMB/USE noise.
    if hypothesis_actions:
        pending_atomic = (
            _pending_room_object_test_actions(graph, probe)
            + _pending_package_room_test_actions(graph, probe)
        )
        hypothesis_order: list[str] = []
        for command in hypothesis_actions + pending_atomic + dependency_actions:
            command = re.sub(r"\s+", " ", str(command or "")).strip()
            if command and command in focused and command not in hypothesis_order:
                hypothesis_order.append(command)
        unrelated = [command for command in focused if command not in hypothesis_order]
        focused = hypothesis_order
        for command in unrelated:
            if command not in fallback:
                fallback.append(command)
        probe["clue_hypothesis_focus_mode"] = True
        probe["clue_hypothesis_demoted_actions"] = len(unrelated)
    else:
        probe["clue_hypothesis_focus_mode"] = False

    if constraint_mode:
        # PATHFINDER means exactly that: while a canonical found/unfound boundary
        # is reachable, spend the hot path on reaching it and on evidence-backed
        # prerequisites for that boundary.  Generic object/state/grammar churn
        # remains available as fallback, but it must not consume thousands of
        # attempts before the crawler services the known topological target.
        #
        # Keep reversible pending tests atomic, then dependency work, then the
        # canonical route/edge commands.  Everything else is demoted for this
        # state. Forced acquisition is handled separately by traverse_zmachine.
        pending_atomic = (
            _pending_room_object_test_actions(graph, probe)
            + _pending_package_room_test_actions(graph, probe)
        )
        directed_order: list[str] = []
        for command in hypothesis_actions + pending_atomic + dependency_actions + constraint_actions:
            command = re.sub(r"\s+", " ", str(command or "")).strip()
            if command and command in focused and command not in directed_order:
                directed_order.append(command)

        demoted = [command for command in focused if command not in directed_order]
        focused = directed_order
        for command in demoted:
            if command not in fallback:
                fallback.append(command)

        analysis["pathfinder_focused_actions"] = len(focused)
        analysis["pathfinder_demoted_actions"] = len(demoted)

    if portal_transit_mode and not constraint_mode:
        # Keep movement and direct gateway operations; discard generic room
        # inventory/object service from both tiers for this solved transit room.
        # If a real puzzle or unseen structural destination appears later, room
        # classification leaves transit mode and the full interaction frontier
        # becomes available again automatically.
        movement_heads = set(DIRECTIONS) | set(TRANSIT_MOVEMENT_HEADS) | set(TRANSIT_PORTAL_HEADS)
        portal_names = {
            _normalized_object_name(str(node.get("name") or "")).casefold()
            for node in _visible_structural_objects(graph, probe)
            if str(node.get("semantic_role") or "") in {"portal", "portal_candidate"}
        }
        # Purpose: Handle keep transit command for this operation.
        def keep_transit_command(command: str) -> bool:
            """Handle keep transit command for this stage of the Interactive Fiction pipeline."""
            normalized = re.sub(r"\s+", " ", str(command or "")).strip().casefold()
            if not normalized:
                return False
            head = normalized.split(" ", 1)[0]
            if head in set(DIRECTIONS) | set(TRANSIT_MOVEMENT_HEADS):
                return True
            if head in TRANSIT_PORTAL_HEADS:
                return any(name and name in normalized for name in portal_names)
            return False
        old_focused_count, old_fallback_count = len(focused), len(fallback)
        focused = [command for command in focused if keep_transit_command(command)]
        fallback = [command for command in fallback if keep_transit_command(command)]
        analysis["portal_transit_suppressed_actions"] = (old_focused_count - len(focused)) + (old_fallback_count - len(fallback))

    # Final puzzle-mode gate. Older helper layers may synthesize commands
    # without using the local recognized() callback, so enforce the closed-world
    # evidence rule on the complete candidate tiers before anything reaches the
    # VM. Directions remain allowed; all other command heads must come from Z8
    # parser metadata or literal game-text verb evidence.
    if local_puzzle_solving_mode:
        before_gate = len(focused) + len(fallback)
        focused = [command for command in focused if _puzzle_command_is_evidenced(graph, command)]
        fallback = [command for command in fallback if _puzzle_command_is_evidenced(graph, command)]
        analysis["puzzle_command_gate_rejected"] = max(
            0, before_gate - len(focused) - len(fallback)
        )

    # Runtime-visible acquisition is an invariant, but it is enforced by the
    # forced-acquisition list in traverse_zmachine, not by promoting every TAKE
    # produced by historical semantic state.  In normal mode retain the older
    # convenience ordering; in critical stagnation leave topology/dependency
    # work ahead of non-forced inventory churn.
    if not critical_stagnation and not hypothesis_actions:
        acquisition_heads = ACQUISITION_VERBS
        acquisition = [command for command in focused if str(command or "").casefold().split(" ", 1)[0] in acquisition_heads]
        non_acquisition = [command for command in focused if command not in acquisition]
        focused = acquisition + non_acquisition
    return focused, fallback


# Purpose: Compatibility helper returning focused then fallback actions.
def _candidate_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Compatibility helper returning focused then fallback actions."""
    focused, fallback = _candidate_action_tiers(graph, probe)
    return focused + fallback

# Purpose: Handle semantic room ID for this operation.
def _semantic_room_id(name: str) -> str:
    """Handle semantic room id for this stage of the Interactive Fiction pipeline."""
    normalized = re.sub(r"\s+", " ", str(name or "Unknown location").strip()).casefold()
    return "room:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


# Purpose: Handle semantic room IDs for session for this operation.
def _semantic_room_ids_for_session(graph: dict[str, Any], session: dict[str, Any]) -> set[str]:
    """Handle semantic room ids for session for this stage of the Interactive Fiction pipeline."""
    semantic = semantic_graph_view(graph, session=session, player_view=True)
    return {
        str(node.get("id"))
        for node in semantic.get("nodes", [])
        if node.get("type") == "room" and str(node.get("id") or "").strip()
    }


# Purpose: Extract conservative, human-facing object mentions from LOOK text.
def _observed_objects(observation: str, room_name: str) -> list[str]:
    """Extract conservative, human-facing object mentions from LOOK text.

    This is deliberately observation-driven. It does not expose hidden static
    object-table names; only things the interpreter has actually described to
    the crawler are promoted into the semantic graph.
    """
    cleaned = _extract_last_look(observation) or _current_room_observation(observation, room_name)
    results: list[str] = []

    # Purpose: Add the requested value.
    def add(value: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        value = re.sub(r"\s+", " ", value).strip(" .,:;!?\t")
        value = re.sub(r"^(?:a|an|the|some)\s+", "", value, flags=re.IGNORECASE)
        value = re.sub(r"\s+(?:on the ground|nearby|here)$", "", value, flags=re.IGNORECASE)
        if not value or value.casefold() == room_name.casefold():
            return
        if len(value) > 80 or len(value.split()) > 12:
            return
        if value.casefold() not in {v.casefold() for v in results}:
            results.append(value)

    patterns = VISIBLE_OBJECT_PROSE_PATTERNS
    for raw in cleaned.splitlines():
        line = raw.strip()
        if not line:
            continue
        # Ignore actual room/status headings, but do not use _room_label()
        # recursively on a single prose line here.  _room_label() intentionally
        # accepts any short punctuation-free line as a fallback room title; when
        # called on a descriptive sentence such as
        # "A cheerful little bird is sitting here singing." that heuristic can
        # incorrectly classify the visible-object sentence as a room heading
        # before the object regexes get a chance to see it.
        if _STATUS_LINE_RE.match(line):
            continue
        if not line.endswith((".", "!", "?", ":")) and _room_label(line) == line and len(line.split()) <= 10:
            continue
        for pattern in patterns:
            match = re.match(pattern, line, flags=re.IGNORECASE)
            if match:
                phrase = match.group(1)
                # Split only simple top-level conjunctions. Parenthetical
                # object-state prose such as ``(which is closed and empty)``
                # belongs to one object and must never manufacture ``empty`` or
                # ``closed`` as standalone objects.
                parts = [phrase] if "(" in phrase else re.split(r"\s+(?:and|, and)\s+", phrase)
                for part in parts:
                    add(part)
                break
    return results


# Purpose: Return the exact semantic room identity for a runtime state.
def _semantic_room_identity_for_state(graph: dict[str, Any], state: dict[str, Any]) -> tuple[str, str]:
    """Return the exact semantic room identity for a runtime state.

    Structural room object IDs are authoritative whenever traversal has one.
    Printed room names are only a fallback, and are allowed to resolve to a
    structural room only when that printed name identifies exactly one room.
    This keeps same-title locations (mazes are the classic case) distinct in
    visualization, visited coloring, and live-player placement without adding
    any story-specific rules.
    """
    observation = str(state.get("observation") or "")
    stored_name = str(state.get("label") or state.get("name") or "").strip()
    parsed_room = _room_label(observation) if observation else "Unknown location"
    # The explicit state label/name is the parser's current-room result.  A saved
    # observation may include earlier rooms from the replay transcript, so do not
    # let the first room-like header in that blob override the current state.
    room_name = stored_name or (parsed_room if parsed_room != "Unknown location" else "Unknown location")

    structural_rooms = [
        node for node in graph.get("nodes", [])
        if node.get("type") == "object" and str(node.get("semantic_role") or "") == "room"
    ]
    structural_by_id = {str(node.get("id") or ""): node for node in structural_rooms if str(node.get("id") or "")}

    # Purpose: Handle visual identity for this operation.
    def visual_identity(structural: dict[str, Any]) -> tuple[str, str]:
        # Exact structural room identity is also the canonical visual identity.
        # Printed/internal room names are labels, never keys: multiple distinct
        # locations are allowed to print the same title (classic IF mazes), and
        # hashing that title here collapses those rooms back together.  Using the
        # recovered Z-object ID keeps traversal, visited coloring, player marker,
        # object placement, and rendering on the same story-agnostic identity.
        """Handle visual identity for this stage of the Interactive Fiction pipeline."""
        structural_id = str(structural.get("id") or "").strip()
        structural_name = _structural_room_printed_name(structural) or structural_id or "Unknown location"
        return structural_id or _semantic_room_id(structural_name), structural_name

    exact_id = str(state.get("structural_room_id") or "").strip()
    if exact_id and exact_id in structural_by_id:
        visual_id, structural_name = visual_identity(structural_by_id[exact_id])
        # Runtime prose remains the friendly title where it is useful, but
        # duplicate-title rooms keep their distinct canonical visual identity.
        return visual_id, (room_name if room_name != "Unknown location" else structural_name)

    wanted = _normalized_object_name(room_name).casefold()
    if wanted:
        matches = []
        for structural in structural_rooms:
            structural_name = _structural_room_printed_name(structural)
            if structural_name and structural_name.casefold() == wanted:
                matches.append(structural)
        unique = {str(value.get("id") or ""): value for value in matches if str(value.get("id") or "")}
        if len(unique) == 1:
            visual_id, _ = visual_identity(next(iter(unique.values())))
            return visual_id, room_name

    # Structural recovery establishes the universe of physical rooms. Once it
    # exists, a runtime state without an exact/uniquely recoverable structural
    # room ID is unresolved evidence, not another room. Never manufacture a
    # physical node from its printed title. This invariant prevents anonymous
    # same-name buckets, misplaced player markers, and object replication.
    if structural_rooms:
        return "", room_name

    # Engines/stories for which no structural room table can be recovered still
    # need a semantic projection; only in that case may the runtime title define
    # the room identity.
    return _semantic_room_id(room_name), room_name


# Purpose: Collapse raw interpreter states into a human-facing semantic graph.
def semantic_graph_view(graph: dict[str, Any], *, session: dict[str, Any] | None = None, player_view: bool = False) -> dict[str, Any]:
    """Collapse raw interpreter states into a human-facing semantic graph.

    Raw states and transitions remain authoritative evidence in canonical JSON.
    Structural room IDs remain authoritative in this projection as well, so two
    distinct locations that print the same title never collapse together.
    """
    raw_nodes = {str(node.get("id") or ""): node for node in graph.get("nodes", [])}
    visible_states: set[str] | None = None
    if player_view and session:
        visible_states = {str(v) for v in session.get("visited_nodes", [])}

    structural_rooms = {
        str(node.get("id") or ""): node
        for node in graph.get("nodes", [])
        if node.get("type") == "object"
        and str(node.get("semantic_role") or "") == "room"
        and str(node.get("id") or "")
    }
    # Structural room object IDs are both traversal identity and canonical
    # visual identity.  Never derive visual keys from printed names: doing so
    # merges distinct same-title rooms and can also attach objects/visited state
    # to the wrong location.
    z_room_to_visual: dict[str, str] = {}
    visual_to_structural: dict[str, dict[str, Any]] = {}
    for z_id, structural in structural_rooms.items():
        z_room_to_visual[z_id] = z_id
        visual_to_structural[z_id] = structural

    semantic_nodes: dict[str, dict[str, Any]] = {}
    # Human-facing topology has at most one directed connection for each room
    # pair.  Raw transition/structural evidence remains untouched in graph["edges"].
    # Multiple parser commands that traverse the same directed connection are
    # retained as metadata on that one semantic edge rather than becoming
    # parallel rendered edges.
    semantic_edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    state_to_room: dict[str, str] = {}
    room_to_states: dict[str, list[str]] = {}

    for node_id, node in raw_nodes.items():
        if node.get("type") != "state":
            continue
        if visible_states is not None and node_id not in visible_states:
            continue
        room_id, room_name = _semantic_room_identity_for_state(graph, node)
        observation = str(node.get("observation") or "")
        if not room_id:
            # Unresolved runtime evidence is intentionally absent from the
            # physical/semantic map until structural identity is known.
            continue
        state_to_room[node_id] = room_id
        room_to_states.setdefault(room_id, []).append(node_id)
        structural = visual_to_structural.get(room_id)
        room = semantic_nodes.setdefault(room_id, {
            "id": room_id,
            "type": "room",
            "name": room_name,
            "state_count": 0,
            "observations": [],
            "z_object_id": structural.get("id") if structural else None,
        })
        room["state_count"] += 1
        if observation and observation not in room["observations"]:
            room["observations"].append(observation)
        structural_matches = _visible_structural_objects(graph, {"observation": observation, "inventory_text": node.get("inventory", "")})
        structural_by_name = {str(v.get("name") or "").casefold(): v for v in structural_matches}
        for obj_name in _observed_objects(observation, room_name):
            # Runtime observations belong to this exact structural/semantic
            # room occurrence.  A global name-only key makes an object observed
            # in one same-title maze cell appear in every maze cell.  Scope the
            # observation node to the exact room; stable Z-object identity is
            # retained separately when available.
            obj_key = hashlib.sha256(f"{room_id}|{obj_name.casefold()}".encode("utf-8")).hexdigest()[:16]
            obj_id = f"object-observed:{obj_key}"
            visible_structural = structural_by_name.get(obj_name.casefold())
            role = str((visible_structural or {}).get("semantic_role") or "object")
            semantic_nodes.setdefault(obj_id, {
                "id": obj_id,
                "type": "object",
                "name": obj_name,
                "observed": True,
                "semantic_role": role,
                "z_object_id": (visible_structural or {}).get("id"),
                "attributes": (visible_structural or {}).get("attributes", []),
            })
            edge_key = (room_id, obj_id, "contains")
            semantic_edges.setdefault(edge_key, {
                "from": room_id,
                "to": obj_id,
                "type": "contains",
            })

    for edge in graph.get("edges", []):
        if edge.get("type") != "transition":
            continue
        source_state = str(edge.get("from") or "")
        target_state = str(edge.get("to") or "")
        source_room = state_to_room.get(source_state)
        target_room = state_to_room.get(target_state)
        if not source_room or not target_room or source_room == target_room:
            continue
        action = str(edge.get("action") or "transition")
        key = (source_room, target_room, "exit")
        existing = semantic_edges.setdefault(key, {
            "from": source_room,
            "to": target_room,
            "type": "exit",
            "action": action,
            "actions": [],
            "evidence_count": 0,
        })
        actions = existing.setdefault("actions", [])
        if action and action not in actions:
            actions.append(action)
        # Prefer a directional command as the representative action because the
        # dungeon mapper can use it spatially.  All aliases remain in actions[].
        if _action_direction(action) and not _action_direction(str(existing.get("action") or "")):
            existing["action"] = action
        existing["evidence_count"] = int(existing.get("evidence_count", 0)) + 1

    # Canonical/debug view includes every structurally recovered room and exit.
    # Structural object IDs are used directly so duplicate printed room names
    # remain distinct nodes. Player view stays observation-only to avoid spoilers.
    if not player_view:
        for z_id, node in structural_rooms.items():
            room_id = z_room_to_visual[z_id]
            room_name = _normalized_object_name(
                str(
                    node.get("source_room_name")
                    or node.get("matched_room_name")
                    or node.get("name")
                    or z_id
                )
            ) or z_id
            existing = semantic_nodes.setdefault(room_id, {
                "id": room_id,
                "type": "room",
                "name": room_name,
                "state_count": len(room_to_states.get(room_id, [])),
                "observations": [],
                "z_object_id": node.get("id"),
                "structurally_recovered": bool(node.get("structurally_inferred_room") or node.get("structurally_identified_room")),
            })
            existing["z_object_id"] = node.get("id")
            existing["structurally_recovered"] = bool(node.get("structurally_inferred_room") or node.get("structurally_identified_room"))
        for edge in graph.get("edges", []):
            if edge.get("type") not in {"structural_exit", "structural_procedural_bridge"}:
                continue
            src_z = str(edge.get("from") or "")
            dst_z = str(edge.get("to") or "")
            src = z_room_to_visual.get(src_z, "")
            dst = z_room_to_visual.get(dst_z, "")
            if not src or not dst or src == dst:
                continue
            action = str(edge.get("action") or "transition")
            key = (src, dst, "exit")
            existing = semantic_edges.setdefault(key, {
                "from": src,
                "to": dst,
                "type": "exit",
                "action": action,
                "actions": [],
                "evidence_count": 0,
            })
            actions = existing.setdefault("actions", [])
            if action and action not in actions:
                actions.append(action)
            if _action_direction(action) and not _action_direction(str(existing.get("action") or "")):
                existing["action"] = action
            existing["structural"] = True
            if edge.get("type") == "structural_procedural_bridge":
                existing["procedural_bridge"] = True
                existing["solver_traversable"] = False
            if existing.get("property_number") is None:
                existing["property_number"] = edge.get("property_number")

    current_room = None
    if session:
        current_node = str(session.get("current_node") or "")
        current_room = state_to_room.get(current_node)
        if not current_room:
            current_raw = raw_nodes.get(current_node)
            if current_raw and current_raw.get("type") == "state":
                current_room, _ = _semantic_room_identity_for_state(graph, current_raw)

    return {
        "schema": "cinterforge.if.semantic_graph.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "story_id": graph.get("story_id"),
        "nodes": list(semantic_nodes.values()),
        "edges": list(semantic_edges.values()),
        "state_to_room": state_to_room,
        "room_to_states": room_to_states,
        "current_room": current_room,
        "player_view": bool(player_view),
    }
