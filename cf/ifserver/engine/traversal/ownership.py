# =============================================================================
# CINTERFORGE IF TRAVERSAL COMPONENT
# Boss/Puzzle ownership, Device reservations, Puzzle-to-geography handoff.
# Loaded by engine/traversal.py into the shared engine namespace.
# =============================================================================

SOURCE = r'''    def _agatha_command_started(source_id_value: str, action_value: str) -> str:
        """Handle agatha command started for this stage of the Interactive Fiction pipeline."""
        key = (str(source_id_value), str(action_value))
        if key not in agatha_command_inflight:
            agatha_command_inflight.add(key)
            agatha_command_activity["issued"] = int(agatha_command_activity.get("issued") or 0) + 1
            agatha_command_activity["serial"] = int(agatha_command_activity.get("serial") or 0) + 1
            graph.setdefault("analysis", {})["agatha_commands_issued"] = int(agatha_command_activity["issued"])
            turn = human_loop.command_started(str(source_id_value), str(action_value), agent="Agatha")
            agatha_command_turn_ids[key] = str(turn.get("turn_id") or "")
        agatha_command_activity["current_action"] = str(action_value)
        agatha_command_activity["ifplayer"] = str(source_id_value)
        agatha_command_activity["phase"] = "trying"
        # Publish the command immediately.  last_response is deliberately a
        # transient activity marker until the interpreter result is consumed.
        session["last_command"] = str(action_value)
        session["last_response"] = "Trying\u2026"
        return str(agatha_command_turn_ids.get(key) or "")

    # Boss lifecycle state is tiny semantic knowledge persisted with the graph,
    # never a VM checkpoint.  It lets a reactive mechanic keep parser ownership
    # across bland responses (for example repeated WAIT turns) without depending
    # on walkthrough saves or replay program counters.
    boss_runtime = graph.setdefault("analysis", {}).setdefault("boss_runtime", {})

    def _active_boss_ids() -> tuple[str, ...]:
        return tuple(
            boss_id for boss_id, row in boss_runtime.items()
            if isinstance(row, dict) and bool(row.get("active"))
        )

    def _boss_context(
        *, command: str = "", response: str = "", probe_state: dict[str, Any] | None = None,
        candidate_actions: tuple[str, ...] = (),
    ) -> BossRuntimeContext:
        state = probe_state or {}
        inventory = tuple(
            str(value) for value in (
                _inventory_names(state) if state else session.get("inventory", [])
            ) if str(value).strip()
        )
        return BossRuntimeContext(
            command=str(command or ""),
            response=str(response or ""),
            observation=str(state.get("observation") or ""),
            inventory=inventory,
            candidate_actions=tuple(str(value) for value in candidate_actions if str(value).strip()),
            runtime_state={
                str(boss_id): dict(row) for boss_id, row in boss_runtime.items()
                if isinstance(row, dict)
            },
        )

    def _update_boss_runtime(command: str, response: str) -> tuple[Any, ...]:
        """Advance Boss lifecycle knowledge from one authoritative parser result."""
        matched = detect_bosses(command=str(command or ""), response=str(response or ""))
        active_before = _active_boss_ids()
        now = datetime.now(timezone.utc).isoformat()
        for definition in matched:
            row = boss_runtime.setdefault(definition.boss_id, {
                "boss_id": definition.boss_id,
                "name": definition.name,
                "category": definition.category,
                "active": False,
                "interventions": 0,
            })
            if not row.get("activation_command"):
                row["activation_command"] = str(command or "")
            row["last_command"] = str(command or "")
            row["last_response"] = re.sub(r"\s+", " ", str(response or "")).strip()[:1200]
            row["last_observed_at"] = now

        advice_rows = advise_bosses(
            _boss_context(command=command, response=response),
            active_boss_ids=active_before,
        )
        for advice in advice_rows:
            definition = next((row for row in BOSS_DEFINITIONS if row.boss_id == advice.boss_id), None)
            row = boss_runtime.setdefault(advice.boss_id, {
                "boss_id": advice.boss_id,
                "name": definition.name if definition else advice.boss_id,
                "category": definition.category if definition else "",
                "active": False,
                "interventions": 0,
            })
            if not row.get("activation_command") and (advice.keep_active or advice.actions):
                row["activation_command"] = str(command or "")
            row["last_command"] = str(command or "")
            row["last_response"] = re.sub(r"\s+", " ", str(response or "")).strip()[:1200]
            row["reason_code"] = str(advice.reason_code or "")
            row["pending_actions"] = list(advice.actions)
            row["repeatable_actions"] = list(advice.repeatable_actions)
            row["active"] = bool(advice.keep_active and not advice.resolved)
            row["resolved"] = bool(advice.resolved)
            row["last_observed_at"] = now
        graph.setdefault("analysis", {})["active_bosses"] = list(_active_boss_ids())
        return advice_rows

    def _boss_runtime_actions(
        probe_state: dict[str, Any], candidate_actions: tuple[str, ...] = ()
    ) -> tuple[tuple[str, ...], set[str], tuple[str, ...]]:
        """Return ordered Boss-owned actions for this exact live semantic state.

        Pending release actions survive a one-turn lifecycle resolution (for
        example TAKE CLOAK after Hooded Figure release or retrying the blocked
        movement after an earthquake). Active mechanics are then re-evaluated
        against the current room/inventory and ordinary semantic candidates.
        """
        pending: list[tuple[int, str, str, bool]] = []
        for boss_id, row in boss_runtime.items():
            if not isinstance(row, dict):
                continue
            if int(row.get("interventions") or 0) >= 128:
                row["active"] = False
                row["exhausted"] = True
                row["pending_actions"] = []
                continue
            priority = 100 if row.get("resolved") else 90
            repeatable = {str(v).casefold() for v in (row.get("repeatable_actions") or [])}
            for action in row.get("pending_actions") or []:
                value = re.sub(r"\s+", " ", str(action or "")).strip()
                if value:
                    pending.append((priority, str(boss_id), value, value.casefold() in repeatable))

        active_ids = _active_boss_ids()
        advice_rows = advise_bosses(
            _boss_context(probe_state=probe_state, candidate_actions=candidate_actions),
            active_boss_ids=active_ids,
        ) if active_ids else ()
        for advice in advice_rows:
            row = boss_runtime.setdefault(advice.boss_id, {"boss_id": advice.boss_id, "active": False, "interventions": 0})
            row["reason_code"] = str(advice.reason_code or "")
            row["pending_actions"] = list(advice.actions)
            row["repeatable_actions"] = list(advice.repeatable_actions)
            row["active"] = bool(advice.keep_active and not advice.resolved)
            row["resolved"] = bool(advice.resolved)
            repeatable = {str(v).casefold() for v in advice.repeatable_actions}
            for action in advice.actions:
                pending.append((int(advice.priority), advice.boss_id, action, action.casefold() in repeatable))

        pending.sort(key=lambda item: (-int(item[0]), item[1], item[2].casefold()))
        actions: list[str] = []
        repeatable_actions: set[str] = set()
        owners: list[str] = []
        seen: set[str] = set()
        for _priority, boss_id, action, repeatable in pending:
            key = action.casefold()
            if key in seen:
                continue
            seen.add(key)
            actions.append(action)
            owners.append(boss_id)
            if repeatable:
                repeatable_actions.add(key)
        return tuple(actions), repeatable_actions, tuple(owners)

    def _consume_boss_action(action: str) -> None:
        key = str(action or "").strip().casefold()
        if not key:
            return
        for row in boss_runtime.values():
            if not isinstance(row, dict):
                continue
            pending = [str(value) for value in (row.get("pending_actions") or [])]
            if any(value.strip().casefold() == key for value in pending):
                row["pending_actions"] = [value for value in pending if value.strip().casefold() != key]
                row["interventions"] = int(row.get("interventions") or 0) + 1
                row["last_intervention_action"] = str(action)

    # Deterministic puzzle mechanics use the same persistent-knowledge pattern as
    # Bosses, but they own prerequisite state transformations rather than random
    # episodes.  The ledger is semantic graph data, never a VM save.
    puzzle_runtime = graph.setdefault("analysis", {}).setdefault("puzzle_runtime", {})
    # Device definitions are story-structural puzzle knowledge. Build the concrete
    # profiles once for this traversal; runtime state (carried/not carried, active
    # puzzle phase) remains in the Puzzle context rather than mutating profiles.
    puzzle_device_profiles = profiles_from_graph(graph)

    def _active_puzzle_ids() -> tuple[str, ...]:
        return tuple(
            puzzle_id for puzzle_id, row in puzzle_runtime.items()
            if isinstance(row, dict) and bool(row.get("active"))
        )

    def _puzzle_facts(probe_state: dict[str, Any] | None) -> tuple[dict[str, Any], ...]:
        """Expose exact story-structural facts relevant to the current room."""
        state = probe_state or {}
        # Canonical VM state identity is authoritative for Puzzle ownership.
        # Observation text is cumulative and may contain prose from previously
        # visited rooms, so description/title matching must never override an
        # already-proven structural_room_id while classifying a live blocker.
        exact_room_id = str(state.get("structural_room_id") or "").strip()
        exact_room = _structural_room_by_id(graph, exact_room_id) if exact_room_id else None
        room = exact_room or _static_room_for_probe(graph, state) or {}
        room_id = str((exact_room or {}).get("id") or room.get("id") or exact_room_id or "")
        try:
            room_number = int(room_id.split(":", 1)[1]) if room_id.startswith("object:") else -1
        except ValueError:
            room_number = -1
        if room_number < 0:
            return ()
        facts: list[dict[str, Any]] = []
        for node in graph.get("nodes", []) or []:
            if not isinstance(node, dict):
                continue
            # Portal identity is structural and may coexist with a later runtime
            # semantic role.  Do not discard an exact Z-machine door merely
            # because generic enrichment has chosen another single display role
            # (for example ``room``).  The portal semantic tag is deliberately
            # additive and survives that enrichment.
            semantic_role = str(node.get("semantic_role") or "").casefold()
            semantic_tags = {
                str(value).casefold() for value in (node.get("semantic_tags") or ())
                if str(value).strip()
            }
            attrs = {str(v).casefold() for v in (node.get("attributes") or [])}
            portal_like = semantic_role == "portal" or "portal" in semantic_tags
            if not portal_like or "lockable" not in attrs:
                continue
            connected = {int(v) for v in (node.get("connected_rooms") or []) if str(v).isdigit()}
            if room_number not in connected:
                continue
            portal_id = str(node.get("id") or "")
            blocked_action = ""
            for edge in graph.get("edges", []) or []:
                if not isinstance(edge, dict):
                    continue
                if str(edge.get("from") or "") == room_id and str(edge.get("via_portal") or "") == portal_id:
                    blocked_action = str(edge.get("action") or "").strip()
                    if blocked_action:
                        break
            facts.append({
                "kind": "lock",
                "target": str(node.get("name") or "").strip(),
                "key": str(node.get("key_name") or "").strip(),
                "portal_id": portal_id,
                # The lock fact belongs to the exact room currently being
                # classified.  ``target_room_id`` is used by unrelated provider
                # routing below and is not defined on this branch.
                "room_id": room_id,
                "blocked_action": blocked_action,
            })

        # A valuable/goal object guarded by a live character is an item-acquisition
        # Puzzle, not automatically a passage blocker or Boss.  Structural parentage
        # gives us a generic, story-independent signal: both objects occupy this exact
        # room.  The Puzzle owns the objective while Device relationships supply the
        # concrete character interaction (including unarmed combat when explicitly
        # learned).  Once the guard is gone, ordinary acquisition can take the item.
        room_children = [
            node for node in (graph.get("nodes", []) or [])
            if isinstance(node, dict) and int(node.get("parent") or 0) == room_number
        ]
        guarding_characters = [
            node for node in room_children
            if (
                str(node.get("semantic_role") or "").casefold() == "character"
                or "character" in {str(v).casefold() for v in (node.get("semantic_tags") or ())}
            )
        ]
        observation_folded = str(state.get("observation") or "").casefold()
        guarding_characters = [
            node for node in guarding_characters
            if str(node.get("name") or "").strip().casefold() in observation_folded
        ]
        guarded_items = [
            node for node in room_children
            if node not in guarding_characters
            and (
                "treasure" in {str(v).casefold() for v in (node.get("semantic_tags") or ())}
                or any(str(v).casefold() in {"treasure", "valuable"} for v in (node.get("classes") or ()))
            )
        ]
        guarded_items = [
            node for node in guarded_items
            if str(node.get("name") or "").strip().casefold() in observation_folded
        ]
        if guarding_characters and guarded_items:
            guard = guarding_characters[0]
            item = guarded_items[0]
            guard_name = str(guard.get("name") or "").strip()
            item_name = str(item.get("name") or "").strip()
            guarded_runtime = puzzle_runtime.get("guarded_item") or {}
            # Structural room text can remain stale after a successful character
            # interaction.  Once authoritative parser evidence resolved this exact
            # guard/item/room tuple, do not manufacture the same live-guard fact
            # again merely because the static Character node and old prose remain.
            # A different guard, item, or room is a distinct guarded-item Puzzle and
            # is still eligible to activate normally.
            already_resolved = bool(
                isinstance(guarded_runtime, dict)
                and guarded_runtime.get("resolved")
                and str(guarded_runtime.get("resolved_room_id") or guarded_runtime.get("room_id") or "") == room_id
                and str(guarded_runtime.get("resolved_guard") or guarded_runtime.get("guard") or "").casefold() == guard_name.casefold()
                and str(guarded_runtime.get("resolved_item") or guarded_runtime.get("item") or "").casefold() == item_name.casefold()
            )
            if not already_resolved:
                facts.append({
                    "kind": "guarded_item",
                    "target": guard_name,
                    "capability_target": "",
                    "guard": guard_name,
                    "item": item_name,
                    "room_id": room_id,
                    "reason_code": "character_guards_item",
                    "priority": 86,
                    "state_updates": {
                        "guard": guard_name,
                        "item": item_name,
                        "room_id": room_id,
                    },
                })

        # Failed acquisition of a live creature can itself prove a missing
        # containment/capture prerequisite.  This is the generic bridge from an
        # interpreter refusal such as "you can catch it, but cannot carry it" to
        # the Catch Something Puzzle.  The provider is selected from concrete
        # Device profiles plus the already-discovered item ledger; no story noun
        # is hard-coded here.  Prefer an explicit Device relationship that names
        # capture/containment for a creature, then fall back to a discovered
        # container profile that explicitly accepts creatures.
        logistics_items = ((_ensure_logistics(graph, state).get("items") or {}) if state else {})
        inventory_names = tuple(_inventory_names(state)) if state else ()
        capture_failure_patterns = (
            r"\bcan(?:not|'t)\s+carry\s+(?:it|him|her|them)\b",
            r"\bcan\s+catch\b.*\bbut\b.*\bcan(?:not|'t)\s+carry\b",
            r"\bneed\b.*\b(?:cage|container|basket|box|receptacle)\b",
        )

        def _known_profile_item(profile_name: str) -> dict[str, Any] | None:
            wanted = _normalized_object_name(profile_name)
            if not wanted:
                return None
            for rec in logistics_items.values():
                if not isinstance(rec, dict) or not bool(rec.get("discovered")):
                    continue
                name = _normalized_object_name(str(rec.get("name") or ""))
                if name and (_name_matches(name, wanted) or _name_matches(wanted, name)):
                    return rec
            return None

        def _capture_provider_candidates(target_name: str) -> list[str]:
            rows: list[tuple[int, str]] = []
            seen: set[str] = set()
            target_folded = _normalized_object_name(target_name).casefold()
            for profile in puzzle_device_profiles:
                if not profile.provides_capability("containment") and not profile.provides_capability("capture"):
                    continue
                rec = _known_profile_item(profile.name)
                if not rec:
                    continue
                explicit = False
                for device_id in tuple(str(v) for v in (profile.state.get("device_ids") or ()) if str(v)):
                    definition = get_device_definition(device_id)
                    if definition is None:
                        continue
                    for relation in definition.relationships:
                        capability = str(relation.capability or "").strip().casefold()
                        rel_target = _normalized_object_name(str(relation.target or "")).casefold()
                        if capability not in {"capture", "containment"}:
                            continue
                        if rel_target in {"", "creature", "character", "target"} or (
                            rel_target and target_folded and (
                                rel_target == target_folded
                                or rel_target in target_folded
                                or target_folded in rel_target
                            )
                        ):
                            explicit = True
                            break
                    if explicit:
                        break
                accepts_creature = any(str(v).casefold() == "creature" for v in profile.accepts)
                if not explicit and not accepts_creature:
                    continue
                name = _normalized_object_name(profile.name)
                key = name.casefold()
                if not name or key in seen:
                    continue
                seen.add(key)
                rows.append((0 if explicit else 1, name))
            rows.sort(key=lambda item: (item[0], item[1].casefold()))
            return [name for _priority, name in rows]

        for rec in logistics_items.values():
            if not isinstance(rec, dict):
                continue
            target_name = _normalized_object_name(str(rec.get("name") or ""))
            if not target_name:
                continue
            target_role = str(rec.get("semantic_role") or "").strip().casefold()
            target_node_id = str(rec.get("z_object_id") or "").strip()
            target_node = next((
                node for node in (graph.get("nodes", []) or [])
                if isinstance(node, dict) and str(node.get("id") or "") == target_node_id
            ), {})
            target_tags = {
                str(value).strip().casefold()
                for value in (target_node.get("semantic_tags") or ())
                if str(value).strip()
            }
            if target_role != "character" and "character" not in target_tags:
                continue
            if bool(rec.get("acquired")) or str(rec.get("status") or "").casefold() in {"inventory", "contained"}:
                continue
            target_room_id = str(rec.get("location_room_id") or rec.get("last_observed_room_id") or "").strip()
            if not target_room_id:
                continue
            response_text = str(rec.get("acquisition_response") or "")
            if not any(re.search(pattern, response_text, flags=re.IGNORECASE | re.DOTALL) for pattern in capture_failure_patterns):
                continue
            providers = _capture_provider_candidates(target_name)
            if not providers:
                continue
            provider = providers[0]
            facts.append({
                "kind": "capture",
                "target": target_name,
                "capability_target": target_name,
                "room_id": target_room_id,
                "reason_code": "containment_provider_required",
                "priority": 88,
                "reserved_devices": (provider,),
                "state_updates": {
                    "target": target_name,
                    "room_id": target_room_id,
                    "required_provider": provider,
                    "blocked_response": re.sub(r"\s+", " ", response_text).strip()[:500],
                },
            })
            break

        # Lightness is the explicit inverse of Darkness.  It may activate only
        # from positive illumination evidence that this exact room/action needs
        # darkness; a lit lamp plus a dynamic exit is not evidence by itself.
        illumination_rooms = (((graph.get("analysis") or {}).get("illumination_memory") or {}).get("rooms") or {})
        illumination_row = dict(illumination_rooms.get(room_id) or {})
        illumination_evidence = [dict(v) for v in (illumination_row.get("evidence") or ()) if isinstance(v, dict)]
        latest_dark_required = next((
            row for row in reversed(illumination_evidence)
            if str(row.get("requirement") or "").casefold() == "requires_dark"
        ), None)
        lightness_evidenced = bool(
            str(illumination_row.get("requirement") or "").casefold() == "requires_dark"
            or latest_dark_required
        )
        lightness_active = bool((puzzle_runtime.get("lightness") or {}).get("active"))
        if lightness_evidenced or lightness_active:
            suppression_actions, suppression_plans = _light_suppression_actions_for_probe(graph, state)
            light_name = str((suppression_plans[0] if suppression_plans else {}).get("light") or "").strip()
            blocked_action = str((latest_dark_required or {}).get("action") or (puzzle_runtime.get("lightness") or {}).get("blocked_action") or "").strip()
            # Never mistake the light-suppression command itself for the world
            # action that originally proved darkness was required.
            if re.match(r"^(?:turn\s+off|switch\s+off|extinguish|douse|snuff|drop)\b", blocked_action, flags=re.I):
                blocked_action = str((puzzle_runtime.get("lightness") or {}).get("blocked_action") or "").strip()
            facts.append({
                "kind": "lightness",
                "source_room_id": room_id,
                "blocked_action": blocked_action,
                "light_name": light_name,
                "actions": tuple(str(v) for v in suppression_actions if str(v).strip()),
                "phase": "darkness_required" if lightness_evidenced else str((puzzle_runtime.get("lightness") or {}).get("phase") or ""),
                "reason_code": "suppress_light" if suppression_actions else "retry_without_light",
            })

        # Darkness is already learned as exact-state capability evidence by the
        # traversal/navigation layer. Expose that evidence through the shared
        # Puzzle API so Agatha and specialists use the same deterministic
        # mechanic rather than maintaining a second title-specific rule.
        # While Lightness owns the boundary, literal Darkness after deliberately
        # extinguishing the source is expected and must not activate the opposite
        # Puzzle and immediately undo that state.
        darkness_actions, darkness_plans = _darkness_recovery_actions(graph, state)
        if darkness_plans and not (lightness_evidenced or lightness_active):
            plan = dict(darkness_plans[0] or {})
            source_room_id = str(plan.get("blocked_source_room") or plan.get("source_room_id") or "")
            blocked_action = str(plan.get("blocked_action") or "").strip()
            if source_room_id or blocked_action:
                phase = str(plan.get("status") or "")
                reason_code = "recover_from_darkness"
                if phase == "no_structural_light_source":
                    reason_code = "no_known_light_source"
                elif plan.get("missing_dependency"):
                    reason_code = "light_dependency_required"
                elif plan.get("light_name") and not darkness_actions:
                    reason_code = "route_to_light_required"
                facts.append({
                    "kind": "darkness",
                    "source_room_id": source_room_id,
                    "blocked_action": blocked_action,
                    "light_name": str(plan.get("light_name") or "").strip(),
                    "light_room": str(plan.get("light_room") or "").strip(),
                    "missing_dependency": str(plan.get("missing_dependency") or "").strip(),
                    "dependency_room": str(plan.get("dependency_room") or "").strip(),
                    "actions": tuple(str(v) for v in darkness_actions if str(v).strip()),
                    "phase": phase,
                    "reason_code": reason_code,
                })
        return tuple(facts)

    def _puzzle_context(
        *, command: str = "", response: str = "", probe_state: dict[str, Any] | None = None,
        candidate_actions: tuple[str, ...] = (), runtime: dict[str, Any] | None = None,
    ) -> PuzzleRuntimeContext:
        state = probe_state or {}
        inventory = tuple(
            str(value) for value in (_inventory_names(state) if state else session.get("inventory", []))
            if str(value).strip()
        )
        ledger = runtime if runtime is not None else puzzle_runtime
        exact_room_id = str(state.get("structural_room_id") or "").strip()
        exact_room = _structural_room_by_id(graph, exact_room_id) if exact_room_id else None
        current_room = exact_room or _static_room_for_probe(graph, state) or {}
        current_room_id = str((exact_room or {}).get("id") or current_room.get("id") or exact_room_id or "").strip()
        return PuzzleRuntimeContext(
            command=str(command or ""), response=str(response or ""),
            observation=str(state.get("observation") or ""), current_room_id=current_room_id, inventory=inventory,
            candidate_actions=tuple(str(v) for v in candidate_actions if str(v).strip()),
            facts=_puzzle_facts(state), devices=puzzle_device_profiles, runtime_state={
                str(pid): dict(row) for pid, row in ledger.items() if isinstance(row, dict)
            },
        )

    def _apply_puzzle_advice(advice_rows: tuple[Any, ...], ledger: dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        for advice in advice_rows:
            definition = next((d for d in PUZZLE_DEFINITIONS if d.puzzle_id == advice.puzzle_id), None)
            row = ledger.setdefault(advice.puzzle_id, {
                "puzzle_id": advice.puzzle_id,
                "name": definition.name if definition else advice.puzzle_id,
                "category": definition.category if definition else "",
                "active": False,
                "interventions": 0,
            })
            row.update(dict(advice.state_updates or {}))
            row["reason_code"] = str(advice.reason_code or "")
            row["pending_actions"] = list(advice.actions)
            row["reserved_devices"] = [
                str(value).strip() for value in getattr(advice, "reserved_devices", ())
                if str(value).strip()
            ]
            row["active"] = bool(advice.keep_active and not advice.resolved)
            row["resolved"] = bool(advice.resolved)
            row["last_observed_at"] = now


    def _reserved_puzzle_device_names(*ledgers: dict[str, Any]) -> tuple[str, ...]:
        """Return Devices currently owned by any active deterministic Puzzle.

        Reservations are puzzle lifecycle state, not inventory policy. They exist
        solely to stop ordinary exploration/service from undoing a prerequisite
        while the owning Puzzle is still unresolved.
        """
        names: list[str] = []
        seen: set[str] = set()
        for ledger in ledgers or (puzzle_runtime,):
            for row in (ledger or {}).values():
                if not isinstance(row, dict) or not bool(row.get("active")):
                    continue
                for value in row.get("reserved_devices") or ():
                    name = re.sub(r"\s+", " ", str(value or "")).strip()
                    key = name.casefold()
                    if name and key not in seen:
                        seen.add(key); names.append(name)
        return tuple(names)

    def _puzzle_reserved_action_conflict(
        action: str, reserved_devices: tuple[str, ...], puzzle_owned_actions: set[str] | frozenset[str] = frozenset(),
    ) -> bool:
        """True when generic policy would manipulate a Puzzle-owned Device.

        Acquiring a reserved Device is always legal. Any other command naming it
        must come from the owning Puzzle itself. This prevents DROP/USE/GIVE/etc.
        churn without encoding object-specific exceptions such as keys or lamps.
        """
        value = re.sub(r"\s+", " ", str(action or "")).strip()
        if not value:
            return False
        folded = value.casefold()
        if folded in puzzle_owned_actions:
            return False
        head = folded.split(" ", 1)[0]
        if head in TAKE_GET_VERBS:
            return False
        target_text = _normalized_object_name(value.split(" ", 1)[1] if " " in value else value)
        for reserved in reserved_devices:
            reserved_name = _normalized_object_name(reserved)
            if not reserved_name:
                continue
            if (
                reserved_name.casefold() in folded
                or _name_matches(target_text, reserved_name)
                or _name_matches(reserved_name, target_text)
            ):
                return True
        return False

    def _known_puzzle_device_room(device_name: str) -> str:
        """Resolve the best known room for a reserved Device without title-specific rules."""
        wanted = _normalized_object_name(str(device_name or ""))
        if not wanted:
            return ""
        logistics_items = ((graph.get("logistics") or {}).get("items") or {})
        for rec in logistics_items.values():
            if not isinstance(rec, dict):
                continue
            name = _normalized_object_name(str(rec.get("name") or ""))
            if name and (_name_matches(name, wanted) or _name_matches(wanted, name)):
                room_id = str(rec.get("location_room_id") or rec.get("last_observed_room_id") or "").strip()
                if room_id:
                    return room_id
        by_id = {str(node.get("id") or ""): node for node in graph.get("nodes", []) or [] if isinstance(node, dict)}
        candidates = [
            node for node in by_id.values()
            if _normalized_object_name(str(node.get("name") or ""))
            and (
                _name_matches(_normalized_object_name(str(node.get("name") or "")), wanted)
                or _name_matches(wanted, _normalized_object_name(str(node.get("name") or "")))
            )
        ]
        for node in candidates:
            parent = int(node.get("parent") or 0)
            seen: set[int] = set()
            while parent and parent not in seen:
                seen.add(parent)
                parent_node = by_id.get(f"object:{parent}") or {}
                if str(parent_node.get("semantic_role") or "").casefold() == "room":
                    return str(parent_node.get("id") or "")
                parent = int(parent_node.get("parent") or 0)
        return ""

    def _puzzle_navigation_target(ledger: dict[str, Any], probe_state: dict[str, Any]) -> tuple[str, str, str]:
        """Return (room, reason, device) for an active Puzzle dependency/return trip.

        This is the generic Puzzle -> Device -> geography bridge.  Puzzle modules
        reserve prerequisite Devices; traversal locates those Devices, routes to
        acquire them, then returns to the Puzzle's owning room.  No key/lamp noun
        special cases live here.
        """
        exact_room_id = str(probe_state.get("structural_room_id") or "").strip()
        exact_room = _structural_room_by_id(graph, exact_room_id) if exact_room_id else None
        room = exact_room or _static_room_for_probe(graph, probe_state) or {}
        current_room_id = str((exact_room or {}).get("id") or room.get("id") or exact_room_id or "").strip()
        inventory = tuple(_inventory_names(probe_state))
        for puzzle_id, row in sorted(ledger.items(), key=lambda item: str(item[0])):
            if not isinstance(row, dict) or not bool(row.get("active")):
                continue
            reserved = tuple(str(v).strip() for v in (row.get("reserved_devices") or ()) if str(v).strip())
            missing = [
                name for name in reserved
                if not any(_name_matches(name, carried) or _name_matches(carried, name) for carried in inventory)
            ]
            for device_name in missing:
                target_room = _known_puzzle_device_room(device_name)
                if target_room and target_room != current_room_id:
                    return target_room, f"{puzzle_id}:required_device", device_name
            if reserved and not missing:
                owner_room = str(
                    row.get("boundary_room_id") or row.get("source_room_id")
                    or row.get("room_id") or row.get("location_room_id") or ""
                ).strip()
                if owner_room and owner_room != current_room_id:
                    return owner_room, f"{puzzle_id}:return_to_boundary", ""
        return "", "", ""

    def _update_puzzle_runtime(
        command: str, response: str, *, probe_state: dict[str, Any] | None = None
    ) -> tuple[Any, ...]:
        """Update deterministic Puzzle state from one interpreter observation.

        Puzzle classification is structural: the same refusal text can mean
        different things in different rooms, and required Devices come from the
        current room/inventory/portal facts.  Callers that are classifying a live
        VM turn therefore pass the exact probe state rather than asking the
        Puzzle layer to reason from response prose alone.
        """
        advice_rows = advise_puzzles(
            _puzzle_context(command=command, response=response, probe_state=probe_state),
            active_puzzle_ids=_active_puzzle_ids(),
        )
        _apply_puzzle_advice(advice_rows, puzzle_runtime)
        graph.setdefault("analysis", {})["active_puzzles"] = list(_active_puzzle_ids())
        return advice_rows

    def _puzzle_has_remote_parser_handoff(
        ledger: dict[str, Any], probe_state: dict[str, Any]
    ) -> bool:
        """Return True while an active Puzzle owns the goal but not this parser turn.

        Puzzle lifecycle state deliberately survives trips away from its boundary.
        That persistence must not be confused with permission to emit manipulation
        commands remotely.  While any reserved Device is still missing, ordinary
        Device acquisition/pathfinding owns execution; once all Devices are carried,
        pathfinding owns the return trip until the actor reaches the Puzzle boundary.
        Only then may deterministic Puzzle commands compete for the parser.
        """
        exact_room_id = str(probe_state.get("structural_room_id") or "").strip()
        exact_room = _structural_room_by_id(graph, exact_room_id) if exact_room_id else None
        room = exact_room or _static_room_for_probe(graph, probe_state) or {}
        current_room_id = str((exact_room or {}).get("id") or room.get("id") or exact_room_id or "").strip()
        inventory = tuple(_inventory_names(probe_state))
        for row in (ledger or {}).values():
            if not isinstance(row, dict) or not bool(row.get("active")):
                continue
            reserved = tuple(
                str(value).strip() for value in (row.get("reserved_devices") or ())
                if str(value).strip()
            )
            missing = [
                name for name in reserved
                if not any(
                    _name_matches(name, carried) or _name_matches(carried, name)
                    for carried in inventory
                )
            ]
            if missing:
                return True
            boundary_room = str(
                row.get("boundary_room_id") or row.get("source_room_id")
                or row.get("room_id") or row.get("location_room_id") or ""
            ).strip()
            if boundary_room and current_room_id and boundary_room != current_room_id:
                return True
        return False

    def _puzzle_runtime_actions(
        probe_state: dict[str, Any], candidate_actions: tuple[str, ...] = ()
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        advice_rows = advise_puzzles(
            _puzzle_context(probe_state=probe_state, candidate_actions=candidate_actions),
            active_puzzle_ids=_active_puzzle_ids(),
        )
        _apply_puzzle_advice(advice_rows, puzzle_runtime)
        # A remote Puzzle normally delegates parser ownership to Pathfinding,
        # but arrival in the known room of a still-missing reserved Device is the
        # one deliberate hand-back: acquire the prerequisite before geography is
        # allowed to retarget.  Specialists already use this same generic bridge;
        # canonical Agatha must not fall into opportunistic local service here.
        exact_room_id = str(probe_state.get("structural_room_id") or "").strip()
        exact_room = _structural_room_by_id(graph, exact_room_id) if exact_room_id else None
        room = exact_room or _static_room_for_probe(graph, probe_state) or {}
        current_room_id = str((exact_room or {}).get("id") or room.get("id") or exact_room_id or "").strip()
        inventory = tuple(_inventory_names(probe_state))
        visible_names = tuple(
            str(node.get("name") or "").strip()
            for node in _visible_structural_objects(graph, probe_state)
            if isinstance(node, dict) and str(node.get("name") or "").strip()
        )
        acquisition_rows: list[tuple[str, str]] = []
        for puzzle_id, runtime_row in puzzle_runtime.items():
            if not isinstance(runtime_row, dict) or not bool(runtime_row.get("active")):
                continue
            for device_name in (
                str(value).strip() for value in (runtime_row.get("reserved_devices") or ())
                if str(value).strip()
            ):
                if any(
                    _name_matches(device_name, carried) or _name_matches(carried, device_name)
                    for carried in inventory
                ):
                    continue
                device_room = _known_puzzle_device_room(device_name)
                if not device_room or device_room != current_room_id:
                    continue
                visible_name = next((
                    name for name in visible_names
                    if _name_matches(device_name, name) or _name_matches(name, device_name)
                ), "")
                if not visible_name:
                    continue
                acquisition_rows.append((str(puzzle_id), f"take {device_name}"))
        if acquisition_rows:
            actions: list[str] = []
            owners: list[str] = []
            seen: set[str] = set()
            for owner, action in acquisition_rows:
                key = action.casefold()
                if key in seen:
                    continue
                seen.add(key)
                actions.append(action)
                owners.append(owner)
            graph.setdefault("analysis", {})["canonical_puzzle_device_acquisitions_offered"] = int(
                graph.setdefault("analysis", {}).get("canonical_puzzle_device_acquisitions_offered") or 0
            ) + len(actions)
            return tuple(actions), tuple(owners)

        # A remote Puzzle may own the larger objective while a different local
        # deterministic blocker appears on its route.  Do not let the remote
        # owner suppress that local Puzzle: the local blocker temporarily owns
        # parser commands, then Pathfinding resumes the parent Puzzle transit.
        remote_handoff = _puzzle_has_remote_parser_handoff(puzzle_runtime, probe_state)
        local_parser_owners: set[str] = set()
        for puzzle_id, runtime_row in puzzle_runtime.items():
            if not isinstance(runtime_row, dict) or not bool(runtime_row.get("active")):
                continue
            reserved = tuple(
                str(value).strip() for value in (runtime_row.get("reserved_devices") or ())
                if str(value).strip()
            )
            missing = [
                name for name in reserved
                if not any(
                    _name_matches(name, carried) or _name_matches(carried, name)
                    for carried in inventory
                )
            ]
            if missing:
                continue
            boundary_room = str(
                runtime_row.get("boundary_room_id") or runtime_row.get("source_room_id")
                or runtime_row.get("room_id") or runtime_row.get("location_room_id") or ""
            ).strip()
            if not boundary_room or boundary_room == current_room_id:
                local_parser_owners.add(str(puzzle_id))

        # Preserve each Puzzle's action order.  An advice row is an ordered
        # parser plan, not an unordered bag of verbs: for example a lock may
        # explicitly require UNLOCK before OPEN.  The old alphabetical tie-break
        # silently reversed such plans (OPEN sorts before UNLOCK), causing a
        # deterministic refusal loop at any locked boundary.
        pending: list[tuple[int, str, int, str]] = []
        for advice in advice_rows:
            for action_index, action in enumerate(advice.actions):
                pending.append((int(advice.priority), advice.puzzle_id, action_index, str(action)))
        for puzzle_id, row in puzzle_runtime.items():
            if not isinstance(row, dict) or not row.get("active"):
                continue
            for action_index, action in enumerate(row.get("pending_actions") or []):
                pending.append((90, str(puzzle_id), action_index, str(action)))
        if remote_handoff:
            pending = [item for item in pending if str(item[1]) in local_parser_owners]
            if not pending:
                return (), ()
        pending.sort(key=lambda item: (-item[0], item[1], item[2]))
        actions: list[str] = []
        owners: list[str] = []
        seen: set[str] = set()
        for _priority, owner, _action_index, action in pending:
            key = action.strip().casefold()
            if key and key not in seen:
                seen.add(key); actions.append(action.strip()); owners.append(owner)
        if actions:
            active_ledger = {
                str(pid): {
                    "reason": str((row or {}).get("reason_code") or ""),
                    "pending": list((row or {}).get("pending_actions") or ()),
                    "active": bool((row or {}).get("active")),
                }
                for pid, row in puzzle_runtime.items()
                if isinstance(row, dict) and bool(row.get("active"))
            }
            print(
                f"[interactive_fiction] canonical Puzzle actions offered "
                f"story={graph.get('story_id')} room={current_room_id!r} "
                f"active={list(_active_puzzle_ids())!r} actions={actions!r} owners={owners!r} "
                f"ledger={active_ledger!r}",
                flush=True,
            )
        return tuple(actions), tuple(owners)

    def _consume_puzzle_action(action: str) -> None:
        key = str(action or "").strip().casefold()
        if not key:
            return
        for row in puzzle_runtime.values():
            if not isinstance(row, dict):
                continue
            pending = [str(v) for v in (row.get("pending_actions") or [])]
            if any(v.strip().casefold() == key for v in pending):
                row["pending_actions"] = [v for v in pending if v.strip().casefold() != key]
                row["interventions"] = int(row.get("interventions") or 0) + 1
                row["last_intervention_action"] = str(action)

    # Purpose: Handle agatha command completed for this operation.
    def _agatha_command_completed(
        source_id_value: str, action_value: str, response_value: str,
        *, raw_game_response: str | None = None, evaluation: str = "",
        probe_state: dict[str, Any] | None = None,
    ) -> None:
        """Handle agatha command completed for this stage of the Interactive Fiction pipeline."""
        key = (str(source_id_value), str(action_value))
        if key in agatha_command_inflight:
            agatha_command_inflight.discard(key)
            turn_id = str(agatha_command_turn_ids.pop(key, "") or "")
            if raw_game_response == "" and turn_id:
                agatha_cancelled_turn_ids.add(turn_id)
            agatha_command_activity["completed"] = int(agatha_command_activity.get("completed") or 0) + 1
            graph.setdefault("analysis", {})["agatha_commands_completed"] = int(agatha_command_activity["completed"])
            human_loop.command_completed(
                str(source_id_value), str(action_value),
                str(response_value if raw_game_response is None else raw_game_response), str(evaluation or ""),
                agent="Agatha", turn_id=turn_id,
            )
        agatha_command_activity["current_action"] = str(action_value)
        agatha_command_activity["ifplayer"] = str(source_id_value)
        agatha_command_activity["phase"] = "result"
        session["last_command"] = str(action_value)
        cleaned = re.sub(r"\s+", " ", str(response_value or "")).strip()
        session["last_response"] = cleaned[:1200] if cleaned else "No visible state change"

        # Boss classification is shared with the Solution proving/setup path.
        # This is deliberately observational for now: normal play records which
        # nondeterminism classes have appeared without stealing parser ownership
        # from Agatha until a runtime controller elects to activate one.
        boss_response = str(response_value if raw_game_response is None else raw_game_response)
        _append_complete_transcript(agent="Agatha", command=str(action_value), response=boss_response)
        matched_bosses = detect_bosses(command=str(action_value), response=boss_response)
        if matched_bosses:
            analysis = graph.setdefault("analysis", {})
            observed = analysis.setdefault("bosses_observed", {})
            for definition in matched_bosses:
                row = observed.setdefault(definition.boss_id, {
                    "boss_id": definition.boss_id,
                    "name": definition.name,
                    "category": definition.category,
                    "description": definition.description,
                    "observations": 0,
                })
                row["observations"] = int(row.get("observations") or 0) + 1
                row["last_command"] = str(action_value)
                row["last_response"] = re.sub(r"\s+", " ", boss_response).strip()[:1200]
            analysis["last_bosses_observed"] = [definition.boss_id for definition in matched_bosses]
        boss_advice = _update_boss_runtime(str(action_value), boss_response)
        puzzle_advice = _update_puzzle_runtime(
            str(action_value), boss_response, probe_state=probe_state
        )
        if puzzle_advice:
            graph.setdefault("analysis", {})["last_puzzle_advice"] = [
                {
                    "puzzle_id": row.puzzle_id,
                    "actions": list(row.actions),
                    "active": bool(row.keep_active and not row.resolved),
                    "resolved": bool(row.resolved),
                    "reason_code": str(row.reason_code or ""),
                }
                for row in puzzle_advice
            ]
        if boss_advice:
            graph.setdefault("analysis", {})["last_boss_advice"] = [
                {
                    "boss_id": row.boss_id,
                    "actions": list(row.actions),
                    "repeatable_actions": list(row.repeatable_actions),
                    "active": bool(row.keep_active and not row.resolved),
                    "resolved": bool(row.resolved),
                    "reason_code": str(row.reason_code or ""),
                }
                for row in boss_advice
            ]
    # Room-role classification is one of the most expensive live-UI operations.
    # Its result changes only when material graph state changes, not on every
    # heartbeat or specialist transit. Keep it process-local and generation-bound.
    live_room_presentation_cache: dict[str, Any] = {"material_generation": -1, "value": None}
    live_room_card_cache: dict[str, Any] = {"material_generation": -1, "value": None}
    # Purpose: Handle live object progress for this operation.
'''
