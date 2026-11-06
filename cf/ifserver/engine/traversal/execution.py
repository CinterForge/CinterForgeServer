# =============================================================================
# CINTERFORGE IF TRAVERSAL COMPONENT
# Authoritative turn candidate construction, probing, command execution and crawl loop.
# Loaded by engine/traversal.py into the shared engine namespace.
# =============================================================================

SOURCE = r'''        def _queued_boundary_state_exists() -> bool:
            """Handle queued boundary state exists for this stage of the Interactive Fiction pipeline."""
            if not geographic_boundary_sources:
                return False
            # The live queues are bounded by the scheduler already; an O(queue)
            # structural-ID check is cheap and avoids the broad unresolved-compass
            # heuristic that can classify ordinary rooms as geographic work.
            for candidate_sig in itertools.chain(queue, fallback_queue):
                candidate = state_by_sig.get(candidate_sig)
                if not candidate:
                    continue
                candidate_room = str(candidate.get("structural_room_id") or "").strip()
                if not candidate_room:
                    candidate_static_room = _static_room_for_probe(graph, candidate)
                    candidate_room = str((candidate_static_room or {}).get("id") or "").strip()
                if candidate_room and candidate_room in geographic_boundary_sources:
                    return True
            return False

        other_geographic_boundary_pending = _queued_boundary_state_exists()
        if (
            not solution_turn_action
            and not character_prime_action
            and not boss_prime_action
            and stagnation_level in {"directed", "critical"}
            and geographic_boundary_sources
            and not source_is_geographic_boundary
            and other_geographic_boundary_pending
        ):
            _commit_current_room_service()
            deferred_key = (sig, fallback_mode)
            if deferred_key not in deferred_room_state_keys:
                deferred_room_state_keys.add(deferred_key)
                deferred_room_states.setdefault(source_room_key, []).append(deferred_key)
            graph["analysis"]["room_service_deferred_states"] = len(deferred_room_state_keys)
            graph["analysis"]["geographic_stagnation_deferred_states"] = int(
                graph["analysis"].get("geographic_stagnation_deferred_states") or 0
            ) + 1
            session["events"].append({
                "sequence": sequence,
                "type": "room_service_deferred_for_geographic_boundary",
                "room": _room_label(str(source.get("observation") or "")),
                "room_key": source_room_key,
                "stagnation": stagnation_level,
                "boundary_rooms": len(geographic_boundary_sources),
            })
            sequence += 1
            continue

        # Direct runtime-observation acquisition.  This is intentionally built
        # outside the normal candidate-policy machinery: if LOOK visibly presents
        # an object, the crawler owes it an acquisition attempt before any travel.
        # That invariant must survive future role, logistics, constraint, and
        # pathfinder policy changes.
        forced_acquisition_actions: list[str] = []
        resume_liveness_turn = sig in resume_liveness_pending
        # Exact restored-state observation is authoritative for acquisition.
        # The semantic room graph intentionally aggregates historical sightings
        # and therefore must not seed TAKE after RESTORE.
        logistics_source = _ensure_logistics(graph, source)
        exact_state_objects = _record_exact_state_objects(graph, source)
        _record_semantic_memory_evidence(
            graph, source, "<room-observation>", "", include_observation=True
        )
        room_semantic_objects: list[dict[str, Any]] = _visible_structural_objects(graph, source)

        # v348 runtime-grounding rule: hard acquisition may only originate from
        # an object phrase in this exact restored LOOK text.  Structural visibility
        # and historical semantic-room edges remain useful for role resolution,
        # but they are not proof that a noun is physically present now.  This
        # prevents stale/static nouns such as a stalactite from manufacturing TAKE
        # work in an unrelated Maze save state.
        room_now = _room_label(str(source.get("observation") or ""))
        observed_targets = [] if pathfinder_geographic_actions else [
            _acquisition_target_name(name)
            for name in _observed_objects(str(source.get("observation") or ""), room_now)
            if _acquisition_target_name(name)
        ]
        observed_targets = [
            name for index, name in enumerate(observed_targets)
            if all(not _name_matches(name, prior) for prior in observed_targets[:index])
        ]

        inventory_now = _inventory_names(source)
        carried_containers_now = _carried_container_names(graph, source)
        visible_structural_now = _visible_structural_objects(graph, source)

        # Purpose: Handle target structural matches for this operation.
        def _target_structural_matches(target_name: str) -> list[dict[str, Any]]:
            """Handle target structural matches for this stage of the Interactive Fiction pipeline."""
            target_norm = _normalized_object_name(target_name)
            if not target_norm:
                return []
            matches: list[dict[str, Any]] = []
            for obj in visible_structural_now:
                obj_name = _normalized_object_name(str(obj.get("name") or ""))
                if obj_name and (_name_matches(obj_name, target_norm) or _name_matches(target_norm, obj_name)):
                    matches.append(obj)
            return matches

        # Purpose: Handle target structural role for this operation.
        def _target_structural_role(target_name: str) -> str:
            """Handle target structural role for this stage of the Interactive Fiction pipeline."""
            matches = _target_structural_matches(target_name)
            if len(matches) == 1:
                obj = matches[0]
                role = str(obj.get("semantic_role") or "").strip().casefold()
                attrs = {str(v).casefold() for v in obj.get("attributes", [])}
                if role:
                    return role
                if "container" in attrs:
                    return "container"
            target_norm = _normalized_object_name(target_name)
            for rec in logistics_source.get("items", {}).values():
                rec_name = _normalized_object_name(str(rec.get("name") or ""))
                if rec_name and (_name_matches(rec_name, target_norm) or _name_matches(target_norm, rec_name)):
                    if rec.get("is_container"):
                        return "container"
            return ""

        # Purpose: Handle target is animate for this operation.
        def _target_is_animate(target_name: str) -> bool:
            """Handle target is animate for this stage of the Interactive Fiction pipeline."""
            target_norm = _normalized_object_name(target_name)
            for obj in visible_structural_now:
                obj_name = _normalized_object_name(str(obj.get("name") or ""))
                if obj_name and (_name_matches(obj_name, target_norm) or _name_matches(target_norm, obj_name)):
                    if str(obj.get("semantic_role") or "") == "character":
                        return str(obj.get("character_kind") or "") != "environmental_actor"
            for obj in room_semantic_objects:
                obj_name = _normalized_object_name(str(obj.get("name") or ""))
                if obj_name and (_name_matches(obj_name, target_norm) or _name_matches(target_norm, obj_name)):
                    if str(obj.get("semantic_role") or "") == "character":
                        return str(obj.get("character_kind") or "") != "environmental_actor"
            return _target_structural_role(target_name) == "character"

        # Acquisition order is gameplay state construction, not presentation
        # order.  A portable container can enable later acquisitions/captures,
        # so build the next VM state with visible containers in hand before
        # attempting the remaining room objects.  This is deliberately generic:
        # role/attribute evidence from the story plus learned logistics decides
        # priority; no title- or object-specific vocabulary is used.
        observed_targets = sorted(
            enumerate(observed_targets),
            key=lambda pair: (
                0 if _target_structural_role(str(pair[1])) == "container" else 1,
                pair[0],
            ),
        )
        observed_targets = [str(value) for _, value in observed_targets]

        # Purpose: Handle semantic acquisition command key for this operation.
        def _semantic_acquisition_command_key(command: str) -> str:
            """Handle semantic acquisition command key for this stage of the Interactive Fiction pipeline."""
            normalized = re.sub(r"\s+", " ", str(command or "")).casefold().strip()
            match = re.match(FAILURE_ACQUISITION_FAMILY_PATTERN, normalized, flags=re.IGNORECASE)
            if match:
                return f"acquire {_normalized_object_name(_acquisition_target_name(match.group(2)))}"
            return normalized

        # Purpose: Handle semantic forced key for this operation.
        def _semantic_forced_key(command: str) -> tuple[str, str, str]:
            """Handle semantic forced key for this stage of the Interactive Fiction pipeline."""
            return (source_room_key, source_room_capability_key, _semantic_acquisition_command_key(command))

        # Purpose: Handle forced semantic already attempted for this operation.
        def _forced_semantic_already_attempted(command: str) -> bool:
            """Handle forced semantic already attempted for this stage of the Interactive Fiction pipeline."""
            semantic_command = _semantic_acquisition_command_key(command)
            if not semantic_command:
                return False
            return (
                (source_room_key, source_room_capability_key, semantic_command) in semantic_forced_acquisition_attempts
                or (source_room_key, "legacy", semantic_command) in semantic_forced_acquisition_attempts
            )

        # Purpose: Add forced.
        def _add_forced(command: str) -> None:
            """Handle add forced for this stage of the Interactive Fiction pipeline."""
            command = re.sub(r"\s+", " ", str(command or "")).strip()
            if not command:
                return
            if _forced_semantic_already_attempted(command):
                return
            if (source_id, command) in attempted_keys or command in forced_acquisition_actions:
                return
            forced_acquisition_actions.append(command)

        # Purpose: True when the interpreter has already proved this object terminal.
        def _acquisition_terminal_from_evidence(target_name: str) -> bool:
            """True when the interpreter has already proved this object terminal.

            Structural object identity wins over noun spelling so aliases such as
            ``rock``/``dusty rocks`` cannot cause the same fixture to be retried
            after material-progress generations. Conditional characters and
            genuinely state-dependent objects are never marked terminal here.
            """
            target_norm = _normalized_object_name(target_name)
            if not target_norm:
                return False

            terminal_states = {
                "proven_immobile", "proven_scenery", "proven_destructive_take",
                "already_possessed",
            }

            # Resolve this visible noun to one exact structural object when
            # possible, then consult its durable ledger row directly.
            structural_matches = [
                node for node in room_semantic_objects
                if _name_matches(str(node.get("name") or ""), target_norm)
                or _name_matches(target_norm, str(node.get("name") or ""))
            ]
            if len(structural_matches) == 1:
                node_id = str(structural_matches[0].get("id") or "").strip()
                if node_id:
                    rec = logistics_source.get("items", {}).get(f"z:{node_id}")
                    if rec and (
                        bool(rec.get("acquisition_terminal"))
                        or str(rec.get("acquisition_state") or "") in terminal_states
                    ):
                        return True

            # Backward-compatible name matching for ledger rows that predate a
            # recovered stable Z-object identity.
            for rec in logistics_source.get("items", {}).values():
                rec_name = _normalized_object_name(str(rec.get("name") or ""))
                if rec_name and (_name_matches(rec_name, target_norm) or _name_matches(target_norm, rec_name)):
                    if bool(rec.get("acquisition_terminal")) or str(rec.get("acquisition_state") or "") in terminal_states:
                        return True
            return False

        # Known-but-unreached structural geography outranks collection churn.
        # If the compiled room exposes an unseen neighbor, let the hard geographic
        # gate execute before TAKE/GET/CATCH work in this snapshot.
        pre_acquisition_geographic_obligations = _unvisited_structural_direction_obligations(graph, source)
        solve_for_acquisition = dict((graph.get("analysis") or {}).get("solve_phase") or {})
        mission_object_for_acquisition = _normalized_object_name(str(solve_for_acquisition.get("objective_object_name") or ""))
        mission_targets_now = [
            name for name in observed_targets
            if mission_object_for_acquisition and _name_matches(mission_object_for_acquisition, name)
        ]
        # Value/Treasure is completion-bearing state, not incidental collection.
        # A newly visible value object must therefore be acquired before Agatha
        # spends the canonical turn on an unrelated unseen geographic edge.  This
        # uses the shared Treasure/Currency semantic capability rather than object
        # names, so a story may express value through coins, jewels, a chest, etc.
        # If TAKE is actually blocked (guard, thief, capacity, fixture...), the
        # normal acquisition response/dependency machinery owns that evidence.
        value_targets_now = [
            name for name in observed_targets
            if _is_value_item(graph, name)
        ]
        for value_name in value_targets_now:
            if value_name not in mission_targets_now:
                mission_targets_now.append(value_name)
        # A state-changing puzzle action may expose a new portable result before
        # the original objective is formally rewritten as an object mission.
        # Treat that result as owned chain work so geography cannot make Agatha
        # walk away from a freshly dispensed/revealed prerequisite.
        pending_result_acquisitions = (
            (logistics_source.get("pending_result_acquisitions") or {})
            if isinstance(logistics_source, dict) else {}
        )
        for pending in pending_result_acquisitions.values():
            if not isinstance(pending, dict) or str(pending.get("status") or "pending") != "pending":
                continue
            pending_name = _normalized_object_name(str(pending.get("name") or ""))
            pending_room_id = str(pending.get("room_id") or "").strip()
            if pending_room_id and str(source.get("structural_room_id") or "").strip() and pending_room_id != str(source.get("structural_room_id") or "").strip():
                continue
            visible_match = next((name for name in observed_targets if pending_name and _name_matches(pending_name, name)), "")
            if visible_match and visible_match not in mission_targets_now:
                mission_targets_now.append(visible_match)
        # Ordinary collection yields to unseen geography, but the active mission
        # target does not. Once the puzzle exposes the owed object, taking it is
        # mission completion work rather than collection churn.
        acquisition_targets_for_state = (
            mission_targets_now
            if pre_acquisition_geographic_obligations and mission_targets_now
            else ([] if pre_acquisition_geographic_obligations else observed_targets)
        )

        nonportable_forced_roles = {
            "room", "portal", "portal_candidate", "fixture", "supporter",
            "character", "plant", "liquid", "vehicle",
        }
        # Purpose: Handle inventory already contains target for this operation.
        def _inventory_already_contains_target(target_name: str) -> bool:
            """Handle inventory already contains target for this stage of the Interactive Fiction pipeline."""
            target_norm = _normalized_object_name(target_name)
            if not target_norm:
                return False
            target_tokens = {
                token for token in re.findall(r"[a-z][a-z0-9'-]*", target_norm.casefold())
                if token not in {"a", "an", "the", "some"}
            }
            variants = [target_norm] + [
                _normalized_object_name(v)
                for v in _acquisition_noun_variants(graph, target_norm)
            ]
            for inv in inventory_now:
                inv_norm = _normalized_object_name(inv)
                if not inv_norm:
                    continue
                if any(
                    variant and (
                        _name_matches(variant, inv_norm)
                        or _name_matches(inv_norm, variant)
                    )
                    for variant in variants
                ):
                    return True
                inv_tokens = {
                    token for token in re.findall(r"[a-z][a-z0-9'-]*", inv_norm.casefold())
                    if token not in {"a", "an", "the", "some"}
                }
                # A visible short alias such as ``chest`` is already satisfied
                # by a carried canonical name such as ``treasure chest``.
                if target_tokens and target_tokens.issubset(inv_tokens):
                    return True
            return False

        for target_name in acquisition_targets_for_state:
            target_name = _resolve_acquisition_alias(logistics_source, target_name)
            if not target_name or _inventory_already_contains_target(target_name):
                continue
            # Hard TAKE/GET is allowed only when the exact restored LOOK noun maps
            # to one visible structural object.  Descriptive room prose such as
            # "cracks everywhere" or "a passage leading east" is useful text
            # evidence but is not an acquisitable object.  Unmatched/ambiguous nouns
            # remain available to the ordinary parser-probing policy; they simply
            # cannot seize the authoritative turn as forced acquisition debt.
            structural_matches = _target_structural_matches(target_name)
            if len(structural_matches) != 1:
                graph.setdefault("analysis", {})["forced_acquisition_ungrounded_skips"] = int(
                    graph.setdefault("analysis", {}).get("forced_acquisition_ungrounded_skips") or 0
                ) + 1
                continue
            if _target_structural_role(target_name) in nonportable_forced_roles:
                continue
            if _acquisition_terminal_from_evidence(target_name):
                continue
            # A visible object is owed a complete acquisition attempt before
            # travel, not merely one TAKE spelling.  Animate objects often need
            # CATCH syntax and, in classic IF, a carried container/cage.
            for acquisition_name in _acquisition_noun_variants(graph, target_name):
                _add_forced(f"take {acquisition_name}")
                _add_forced(f"get {acquisition_name}")
            if _target_is_animate(target_name):
                _add_forced(f"catch {target_name}")
                for container_name in carried_containers_now:
                    container_name = _normalized_object_name(container_name)
                    if not container_name:
                        continue
                    _add_forced(f"catch {target_name} in {container_name}")
                    _add_forced(f"catch {target_name} with {container_name}")
                    _add_forced(f"put {target_name} in {container_name}")

        # On the actual canonical boundary, directed/critical stagnation still
        # permits acquisitions that the constraint planner explicitly identified
        # as reachability prerequisites (for example TAKE <key> for a locked
        # portal), but defers unrelated visible-object collection.  This keeps the
        # acquisition invariant intact in normal exploration while preventing a
        # bird/cage/vase-style side quest from running before a known unseen exit.
        if forced_acquisition_actions and stagnation_level in {"directed", "critical"} and source_is_geographic_boundary:
            reachability_actions, _reachability_plans = _constraint_directed_actions(graph, source)
            reachability_acquisition_keys = {
                _semantic_acquisition_command_key(action)
                for action in reachability_actions
                if str(action or "").casefold().split(" ", 1)[0] in ACQUISITION_VERBS
            }
            reachability_acquisition_keys.discard("")
            deferred_for_geography = [
                action for action in forced_acquisition_actions
                if _semantic_acquisition_command_key(action) not in reachability_acquisition_keys
            ]
            if deferred_for_geography:
                forced_acquisition_actions = [
                    action for action in forced_acquisition_actions
                    if _semantic_acquisition_command_key(action) in reachability_acquisition_keys
                ]
                session["events"].append({
                    "sequence": sequence,
                    "type": "forced_acquisition_deferred_for_geography",
                    "node": source_id,
                    "room": _room_label(str(source.get("observation") or "")),
                    "stagnation": stagnation_level,
                    "deferred": list(deferred_for_geography),
                    "allowed_reachability": list(forced_acquisition_actions),
                })
                sequence += 1

        # Resume liveness must be decided BEFORE forced-acquisition logging and
        # before candidate-tier construction.  v329 applied this guard only after
        # `_candidate_action_tiers`, which meant a restored anchor could still
        # disappear into acquisition-heavy planning/room service before the
        # bypass was ever reached.  On the first turn of every retained native
        # recovery anchor, suppress hard acquisition at the scheduling boundary.
        # The action tiers below are also stripped of acquisition verbs so this
        # turn is guaranteed to exercise travel/probing rather than re-entering
        # TAKE/GET/CATCH through ordinary grammar generation.
        if resume_liveness_turn and forced_acquisition_actions:
            print(
                f"[interactive_fiction] resume liveness bypass acquisition story={graph.get('story_id')} "
                f"room={_room_label(str(source.get('observation') or ''))!r} "
                f"state={sig[:16]} deferred_actions={len(forced_acquisition_actions)}",
                flush=True,
            )
            session["events"].append({
                "sequence": sequence,
                "type": "resume_liveness_bypass_acquisition",
                "node": source_id,
                "room": _room_label(str(source.get("observation") or "")),
                "state": sig,
                "deferred_actions": list(forced_acquisition_actions),
            })
            sequence += 1
            forced_acquisition_actions = []

        if forced_acquisition_actions and not solution_turn_action:
            # v351: acquisition is an auxiliary capability search while geographic
            # pathfinding still has work.  Warm those commands in the gameplay
            # worker pool, but never let TAKE/GET/CATCH seize the authoritative
            # turn from continuous exploration.  Completed speculative results
            # remain keyed by (source, action); if/when geography no longer has a
            # better route, the normal acquisition path consumes the ready result.
            planner_now = _current_pathfinder_advice()
            if bool(planner_now.get("geographic")):
                warmed = 0
                for candidate_action in forced_acquisition_actions[:GAMEPLAY_PROBE_PER_STATE_PREFETCH]:
                    if (source_id, candidate_action) in attempted_keys:
                        continue
                    if _submit_gameplay_probe(source, str(sig), candidate_action, force_geographic=False) is not None:
                        warmed += 1
                graph.setdefault("analysis", {})["background_acquisition_deferrals"] = int(
                    graph.setdefault("analysis", {}).get("background_acquisition_deferrals") or 0
                ) + 1
                session["events"].append({
                    "sequence": sequence,
                    "type": "background_acquisition_deferred_to_pathfinder",
                    "node": source_id,
                    "room": _room_label(str(source.get("observation") or "")),
                    "actions": list(forced_acquisition_actions),
                    "warmed": warmed,
                    "pathfinder_signature": str(planner_now.get("signature") or ""),
                })
                sequence += 1
                forced_acquisition_actions = []

        if forced_acquisition_actions and not solution_turn_action:
            # Do not retire the whole planned acquisition list here.  Only an
            # action that actually reaches the interpreter is semantically
            # attempted.  A successful early pickup intentionally yields to its
            # resulting VM state, so later room objects must remain eligible
            # there (container -> contained/animate acquisition chains).
            print(
                f"[interactive_fiction] forced acquisition story={graph.get('story_id')} "
                f"room={_room_label(str(source.get('observation') or ''))} "
                f"actions={forced_acquisition_actions}",
                flush=True,
            )
            session["events"].append({
                "sequence": sequence,
                "type": "forced_observed_acquisition",
                "node": source_id,
                "room": _room_label(str(source.get("observation") or "")),
                "actions": list(forced_acquisition_actions),
            })
            sequence += 1

        if solution_turn_action:
            # A concrete human-readable Solution command already owns this exact
            # canonical turn. Do not build the generic semantic candidate
            # universe first: that work can be expensive (room-role analysis,
            # visible-object expansion, navigation-region scoring) and none of it
            # is eligible to compete with the selected command anyway.
            focused_actions = [solution_turn_action]
            fallback_actions = [solution_turn_action]
        elif boss_prime_action:
            # Rebuild ordinary semantic candidates once and let the Boss use them
            # as grounded vocabulary (Bank/Robot/Balloon in particular).  A
            # direct Boss command still wins even when no ordinary candidate was
            # generated because it is derived from observed runtime state.
            boss_seed_focused, boss_seed_fallback = _candidate_action_tiers(graph, source)
            boss_turn_actions, boss_repeat_actions, boss_turn_owners = _boss_runtime_actions(
                source, tuple(dict.fromkeys([*boss_seed_focused, *boss_seed_fallback]))
            )
            if boss_turn_actions:
                focused_actions = list(boss_turn_actions)
                fallback_actions = list(boss_turn_actions)
            else:
                focused_actions = list(boss_seed_focused)
                fallback_actions = list(boss_seed_fallback)
                boss_prime_action = ""
            session["events"].append({
                "sequence": sequence,
                "type": "boss_runtime_handoff",
                "node": source_id,
                "room": _room_label(str(source.get("observation") or "")),
                "owners": list(boss_turn_owners),
                "actions": list(boss_turn_actions),
            })
            sequence += 1
        elif puzzle_prime_action:
            puzzle_seed_focused, puzzle_seed_fallback = _candidate_action_tiers(graph, source)
            puzzle_turn_actions, puzzle_turn_owners = _puzzle_runtime_actions(
                source, tuple(dict.fromkeys([*puzzle_seed_focused, *puzzle_seed_fallback]))
            )
            if puzzle_turn_actions:
                focused_actions = list(puzzle_turn_actions)
                fallback_actions = list(puzzle_turn_actions)
            else:
                focused_actions = list(puzzle_seed_focused)
                fallback_actions = list(puzzle_seed_fallback)
                puzzle_prime_action = ""
            session["events"].append({
                "sequence": sequence,
                "type": "puzzle_runtime_handoff",
                "node": source_id,
                "room": _room_label(str(source.get("observation") or "")),
                "owners": list(puzzle_turn_owners),
                "actions": list(puzzle_turn_actions),
            })
            sequence += 1
        elif character_prime_action and not pathfinder_geographic_actions:
            focused_actions = [character_prime_action]
            fallback_actions = [character_prime_action]
            session["events"].append({
                "sequence": sequence,
                "type": "pathfinder_continuous_navigation_gate",
                "node": source_id,
                "room": _room_label(str(source.get("observation") or "")),
                "action": character_prime_action,
            })
            sequence += 1
        elif pathfinder_geographic_actions:
            focused_actions = list(pathfinder_geographic_actions)
            fallback_actions = list(pathfinder_geographic_actions)
            session["events"].append({
                "sequence": sequence,
                "type": "pathfinder_bypassed_auxiliary_policy",
                "node": source_id,
                "room": _room_label(str(source.get("observation") or "")),
                "actions": list(pathfinder_geographic_actions),
            })
            sequence += 1
        else:
            focused_actions, fallback_actions = _candidate_action_tiers(graph, source)
            source_room_for_evidence = _static_room_for_probe(graph, source) or {}
            source_room_id_for_evidence = str(source_room_for_evidence.get("id") or source.get("structural_room_id") or "")
            advisory_actions = [
                action for action in _specialist_advisory_actions(source_room_id_for_evidence)
                if (source_id, action) not in attempted_keys
            ]
            if advisory_actions:
                for advisory_action in reversed(advisory_actions[:8]):
                    if advisory_action in focused_actions:
                        focused_actions.remove(advisory_action)
                    focused_actions.insert(0, advisory_action)
                    if advisory_action in fallback_actions:
                        fallback_actions.remove(advisory_action)
                    fallback_actions.insert(0, advisory_action)
                print(
                    f"[interactive_fiction] Agatha consumed specialist evidence story={graph.get('story_id')} "
                    f"room={source_room_id_for_evidence!r} actions={advisory_actions[:8]!r}",
                    flush=True,
                )

        # Human-readable Solution work is selected by the single canonical
        # executor. Reuse the exact row chosen for this live turn so a second
        # policy pass cannot silently choose a different command after generic
        # tiers have been assembled.
        human_solution_action_rows = (
            [] if boss_prime_action
            else (list(solution_turn_rows) if solution_turn_action else _story_solution_action_rows(source))
        )
        human_solution_actions = [row["action"] for row in human_solution_action_rows]
        human_solution_repeat_actions = {
            row["action"] for row in human_solution_action_rows if bool(row.get("repeat"))
        }
        if human_solution_actions:
            for solution_action in reversed(human_solution_actions):
                if solution_action in focused_actions:
                    focused_actions.remove(solution_action)
                focused_actions.insert(0, solution_action)
                if solution_action in fallback_actions:
                    fallback_actions.remove(solution_action)
                fallback_actions.insert(0, solution_action)
            graph.setdefault("analysis", {})["human_solution_actions_offered"] = int(
                graph.setdefault("analysis", {}).get("human_solution_actions_offered") or 0
            ) + len(human_solution_actions)
            solution_room_label = _room_label(str(source.get("observation") or ""))
            _log_repeated_diagnostic(
                (
                    "human_solution_frontier",
                    solution_room_label,
                    tuple(human_solution_actions),
                    tuple(sorted(human_solution_repeat_actions)),
                ),
                f"[interactive_fiction] human solution frontier story={graph.get('story_id')} "
                f"room={solution_room_label!r} actions={human_solution_actions!r} "
                f"repeat={sorted(human_solution_repeat_actions)!r}",
                min_interval_s=60.0,
            )
        # Score is a first-class progression objective alongside Rooms and
        # Objects. Ask the story's own SCORE command for objective metadata once
        # as soon as the authoritative lane is not occupied by a semantic solve
        # action. This is observation, not a guessed solution, and it lets the
        # model learn a disclosed maximum even before treasure is encountered.
        scoring_analysis = graph.setdefault("analysis", {}).setdefault("scoring", {})
        if (
            not bool(scoring_analysis.get("score_probe_completed"))
            and (source_id, "score") not in attempted_keys
            and not character_prime_action
            and not boss_prime_action
            and _puzzle_verb_is_supported(graph, "score")
        ):
            if "score" in focused_actions:
                focused_actions.remove("score")
            focused_actions.insert(0, "score")
            if "score" in fallback_actions:
                fallback_actions.remove("score")
            fallback_actions.insert(0, "score")

        if resume_liveness_turn:
            # Purpose: Return whether acquisition action.
            def _is_acquisition_action(action: str) -> bool:
                """Handle is acquisition action for this stage of the Interactive Fiction pipeline."""
                verb = str(action or "").strip().casefold().split(" ", 1)[0]
                return verb in ACQUISITION_VERBS

            focused_actions = [a for a in focused_actions if not _is_acquisition_action(a)]
            fallback_actions = [a for a in fallback_actions if not _is_acquisition_action(a)]
        for forced_action in reversed(forced_acquisition_actions):
            if forced_action in focused_actions:
                focused_actions.remove(forced_action)
            focused_actions.insert(0, forced_action)
            # Acquisition is normally a traversal invariant.  A relevant human
            # solution step is stronger causal evidence, however: once the human
            # has identified the blocker, unrelated visible-object collection
            # must not steal the authoritative turn from the rescue plan.
            if forced_action in fallback_actions:
                fallback_actions.remove(forced_action)
            fallback_actions.insert(0, forced_action)

        # Re-assert the rescue frontier after every other priority layer has
        # been assembled.  Earlier code inserted hints before forced acquisition
        # and later priorities, which meant a correctly matched hint could be
        # present yet still lose the next VM turn.  Human hints are deliberately
        # small, explicit causal plans; try their parser-safe commands first.
        if human_solution_actions:
            for solution_action in reversed(human_solution_actions):
                if solution_action in focused_actions:
                    focused_actions.remove(solution_action)
                focused_actions.insert(0, solution_action)
                if solution_action in fallback_actions:
                    fallback_actions.remove(solution_action)
                fallback_actions.insert(0, solution_action)

        if solution_turn_action:
            # Hard arbitration boundary: one canonical state, one selected
            # command, one VM submission. Forced acquisition, geography,
            # specialist advice, scoring, and generic grammar remain proposals
            # for later turns only. They cannot share this turn or be prefetched
            # against Agatha while Solution execution owns it.
            focused_actions = [solution_turn_action]
            fallback_actions = [solution_turn_action]
            forced_acquisition_actions = []
            human_solution_action_rows = [solution_turn_rows[0]]
            human_solution_actions = [solution_turn_action]
            human_solution_repeat_actions = {
                solution_turn_action
            } if bool(solution_turn_rows[0].get("repeat")) else set()

            # Retire speculative siblings already queued for this canonical save.
            # They are observation-only, but allowing their futures to remain in
            # the cache lets a later generic turn inherit stale work selected
            # before the Solution arbitration decision.
            selected_source_id = str(source_id)
            for probe_key, prepared_probe in list(gameplay_probe_jobs.items()):
                if probe_key == (selected_source_id, solution_turn_action):
                    continue
                _discard_prepared_probe(probe_key[0], probe_key[1], prepared_probe)
            graph.setdefault("analysis", {})["solution_single_command_arbitrations"] = int(
                graph.setdefault("analysis", {}).get("solution_single_command_arbitrations") or 0
            ) + 1
            session["events"].append({
                "sequence": sequence,
                "type": "solution_single_command_arbitration",
                "node": source_id,
                "state": str(sig),
                "action": solution_turn_action,
                "solution_id": str(solution_turn_rows[0].get("solution_id") or ""),
                "step_id": str(solution_turn_rows[0].get("step_id") or ""),
                "work_kind": "execute" if bool(solution_turn_rows[0].get("completes_step", True)) else "route",
            })
            sequence += 1
        # An unresolved Puzzle owns its prerequisite Devices across rooms and
        # scheduler turns. Ordinary semantic/logistics candidates may acquire a
        # reserved Device, but may not manipulate/release it unless the Puzzle
        # selected that exact command. This prevents inverse DROP/TAKE and broad
        # USE cycles from undoing deterministic progress.
        if not solution_turn_action:
            reserved_devices = _reserved_puzzle_device_names(puzzle_runtime)
            puzzle_owned = {str(value).casefold() for value in puzzle_turn_actions}
            if reserved_devices:
                before_count = len(focused_actions) + len(fallback_actions)
                focused_actions = [
                    value for value in focused_actions
                    if not _puzzle_reserved_action_conflict(value, reserved_devices, puzzle_owned)
                ]
                fallback_actions = [
                    value for value in fallback_actions
                    if not _puzzle_reserved_action_conflict(value, reserved_devices, puzzle_owned)
                ]
                suppressed = before_count - len(focused_actions) - len(fallback_actions)
                if suppressed > 0:
                    graph.setdefault("analysis", {})["reserved_device_actions_suppressed"] = int(
                        graph.setdefault("analysis", {}).get("reserved_device_actions_suppressed") or 0
                    ) + suppressed

        session["events"].append({
            "sequence": sequence,
            "type": "fallback_frontier" if fallback_mode else "frontier",
            "node": source_id,
            "focused_candidate_count": len(focused_actions),
            "fallback_candidate_count": len(fallback_actions),
            "constraint_plans": source.get("constraint_plans", []),
        })
        sequence += 1

        forced_blocked_targets: list[str] = []

        # Purpose: Probe one action; return 'new', 'blocked', or 'none'.
        def probe_action(
            action: str, *, force_acquisition: bool = False, force_geographic: bool = False,
            force_navigation_replay: bool = False, force_authoritative_execution: bool = False,
            classify_navigation_blocker: bool = True,
            prepared: tuple[concurrent.futures.Future[dict[str, Any]], Path] | None = None,
        ) -> str:
            """Probe one action; return 'new', 'blocked', or 'none'.

            Forced acquisition and exact unseen structural geography are
            traversal invariants.  They must actually reach the interpreter
            rather than being satisfied by stale failure-memory suppression.
            """
            _wait_if_ui_paused()
            # Canonical commit ownership belongs to the exact VM source of this
            # command, so determine it at the moment probe_action() is entered.
            # Do not rely on the scheduler iteration's earlier
            # ``canonical_source_commit`` snapshot: solve/Puzzle handoffs can be
            # selected later in the same iteration after ownership metadata has
            # been refreshed.  In that case the VM command is correctly executed
            # from Agatha's canonical save but the stale boolean used to suppress
            # adoption of its child.  That left Agatha physically in the child
            # room while canonical_agatha_signature/current_node remained pinned
            # to the parent.
            canonical_command_source_sig = str(_current_live_state_signature() or "")
            canonical_command_commit = bool(
                canonical_command_source_sig and str(sig) == canonical_command_source_sig
            )
            nonlocal sequence, state_limit_reached, game_completed, frame_index, rendered_room_ids, destination_planner_active, last_room_discovery_attempt, major_view_revision, pathfinder_transit_successes, pathfinder_transit_timeouts, pathfinder_transit_last_stats_at
            nonlocal pathfinder_expedition_kind, pathfinder_expedition_target, pathfinder_expedition_route, pathfinder_expedition_source_sig, pathfinder_expedition_material_generation, pathfinder_transit_commit_serial
            nonlocal canonical_agatha_signature
            nonlocal last_canonical_transition_source_sig, last_canonical_transition_target_sig, last_canonical_transition_action
            compatibility_probe = _is_containment_compatibility_probe(graph, source, action)
            source_room_for_specialist_evidence = _static_room_for_probe(graph, source) or {}
            source_room_id_for_specialist_evidence = str(
                source_room_for_specialist_evidence.get("id") or source.get("structural_room_id") or ""
            )
            specialist_advisory_replay = bool(
                action in _specialist_advisory_actions(source_room_id_for_specialist_evidence)
            )
            human_solution_action = action.casefold() in {value.casefold() for value in human_solution_actions}
            human_solution_repeat_action = action.casefold() in human_solution_repeat_actions
            boss_runtime_action = action.casefold() in {value.casefold() for value in boss_turn_actions}
            boss_runtime_repeat_action = action.casefold() in boss_repeat_actions
            puzzle_runtime_action = action.casefold() in {value.casefold() for value in puzzle_turn_actions}
            # A Boss-owned command is a canonical reactive intervention. It must
            # run from Agatha's live VM state, never from a historical frontier
            # snapshot, and repeatable Boss commands are allowed to advance hidden
            # turn/RNG state even after the same semantic proposition was tried.
            if boss_runtime_action:
                force_authoritative_execution = True
            if puzzle_runtime_action:
                force_authoritative_execution = True
            # A matched human rescue command must reach the real interpreter.
            # Treat it like an authoritative replay so stale attempted/failure
            # memory or speculative probe reuse cannot silently consume it.
            if human_solution_action:
                force_authoritative_execution = True

            # Canonical movement retirement is an execution invariant, not a
            # planner preference.  Once an exact Agatha VM state has actually
            # attempted a parser movement, no planner/adopted/hydrated route may
            # submit that same movement from that same state again.  A genuine
            # world/inventory/turn state change produces a different exact state
            # signature and therefore makes the movement eligible naturally.
            #
            # This gate deliberately lives at probe_action(), below every route
            # source.  Earlier filtering in ordinary geography was insufficient:
            # force_navigation_replay could bypass attempted_keys and repeatedly
            # hammer a disproven first leg while gameplay debt still existed.
            canonical_direction = _canonical_direction_from_action(action)
            canonical_live_sig_for_retirement = str(_current_live_state_signature() or "")
            canonical_live_source_for_retirement = (
                f"state:{canonical_live_sig_for_retirement}"
                if canonical_live_sig_for_retirement else ""
            )
            # attempted_keys is a history ledger, not a failure ledger: it contains
            # successful transitions as well as rejected/no-change commands.  A
            # canonical movement is retired only when the failure classifier has
            # evidence that this action is useless in the current exact semantic /
            # structural / inventory context.  This preserves legitimate revisits
            # through a previously successful exit while still bounding maze-style
            # no-change loops.
            canonical_movement_retired = bool(
                canonical_direction
                and str(source_id) == canonical_live_source_for_retirement
                and _failed_action_is_repeat(failed_actions, source, action, stable_only=False)
            )
            if canonical_movement_retired:
                canonical_exact_movement_retired_keys.add(
                    (canonical_live_sig_for_retirement, str(action).strip().casefold())
                )
                retired_kind = str(pathfinder_expedition_kind or forced_motion_kind or "")
                retired_target = str(pathfinder_expedition_target or forced_motion_target or "")
                retired_route = tuple(
                    pathfinder_expedition_route or forced_motion_route or (str(action),)
                )
                if force_navigation_replay or retired_route:
                    _record_pathfinder_retry(
                        str(sig), str(action), retired_kind, retired_target,
                        retired_route, outcome="exact_state_movement_retired",
                    )
                graph.setdefault("analysis", {})["canonical_exact_movement_rejections"] = int(
                    graph.setdefault("analysis", {}).get("canonical_exact_movement_rejections") or 0
                ) + 1
                print(
                    f"[interactive_fiction] canonical exact-state movement retired "
                    f"story={graph.get('story_id')} state={str(sig)[:16]!r} "
                    f"room={str(source.get('structural_room_id') or '')!r} "
                    f"action={action!r} target={retired_target!r} canonical_commit=False",
                    flush=True,
                )
                # Reject only the stale route leg.  Preserve Agatha's canonical
                # live state and mission so the pathfinder can recompute another
                # route to the same target on the next scheduler pass.
                # Retire only this executable route.  The mission kind/target
                # remain intact so the next pathfinder publication replans toward
                # the same gameplay objective instead of silently dropping it.
                pathfinder_expedition_route = ()
                pathfinder_expedition_source_sig = ""
                if str(sig) in state_by_sig and str(sig) not in queue:
                    queue.appendleft(str(sig))
                return "retired"

            if (
                (source_id, action) in attempted_keys
                and not human_solution_repeat_action
                and not boss_runtime_repeat_action
                and not force_navigation_replay
                and not force_authoritative_execution
            ):
                return "none"
            # Forced acquisition must honor exact-state failure memory too.
            # A prerequisite-sensitive failure (for example no carried vessel)
            # is reusable across equivalent saves with the same inventory, but
            # automatically becomes eligible again after inventory changes.
            known_failure = False if (
                human_solution_repeat_action
                or boss_runtime_repeat_action
                or force_geographic
                or force_navigation_replay
                or force_authoritative_execution
            ) else _failed_action_is_repeat(
                failed_actions, source, action, stable_only=False
            )
            if known_failure:
                attempted_keys.add((source_id, action))
                session["events"].append({
                    "sequence": sequence,
                    "type": "suppressed_known_failed_action",
                    "from": source_id,
                    "action": action,
                    "room": _room_label(str(source.get("observation") or "")),
                    "stable_only": bool(force_acquisition),
                })
                sequence += 1
                return "none"
            objects_found_before_probe = _found_object_ledger_keys(graph)

            # There is one Agatha command lane, not one lane per state/action.
            # A second selected command must wait until the first command has
            # either committed or been cancelled. Speculative worker probes are
            # separate and never enter this operator-visible authoritative lane.
            selected_key = (str(source_id), str(action))
            # The legacy probe system can retain bookkeeping for commands issued
            # from historical saves.  Those keys are never authoritative under
            # canonical Agatha ownership and therefore must not block her one live
            # parser lane.  Only an in-flight command sourced from the *current*
            # canonical VM state can own/wait the lane.
            canonical_lane_sig = _current_live_state_signature()
            canonical_lane_source_id = f"state:{canonical_lane_sig}" if canonical_lane_sig else ""
            canonical_inflight_keys = {
                key for key in agatha_command_inflight
                if str(key[0]) == canonical_lane_source_id
            }
            if canonical_inflight_keys and selected_key not in canonical_inflight_keys:
                agatha_command_activity["phase"] = "waiting"
                graph.setdefault("analysis", {})["agatha_parallel_command_blocks"] = int(
                    graph.setdefault("analysis", {}).get("agatha_parallel_command_blocks") or 0
                ) + 1
                return "pending"

            # An authoritative/navigation command may execute only from Agatha's
            # canonical VM save. Historical frontier states are knowledge probes
            # only. Reject stale execution roots before a VM job is submitted.
            if (force_authoritative_execution or force_navigation_replay or human_solution_action):
                canonical_now = _current_live_state_signature()
                if not canonical_now or str(sig) != canonical_now:
                    graph.setdefault("analysis", {})["historical_authoritative_execution_rejections"] = int(
                        graph.setdefault("analysis", {}).get("historical_authoritative_execution_rejections") or 0
                    ) + 1
                    session["events"].append({
                        "sequence": sequence,
                        "type": "historical_authoritative_execution_rejected",
                        "source": str(sig),
                        "canonical": str(canonical_now),
                        "action": str(action),
                    })
                    sequence += 1
                    return "none"

            # Every command selected from Agatha's exact live state is a
            # canonical command, regardless of which policy selected it.  Earlier
            # revisions let ordinary exploration/acquisition enter the speculative
            # Future pool. While such a Future was pending another live command
            # could advance Agatha, and the old result could later be consumed from
            # a historical save, visibly rewinding inventory (keys/food/cage).
            # Workers may speculate, but Agatha herself is a single synchronous VM
            # timeline. If a speculative copy already exists, it is observation
            # evidence only; authoritative execution below replays from the exact
            # current canonical save.
            canonical_selected_execution = bool(canonical_command_commit)
            if canonical_selected_execution and prepared is not None and not prepared[0].done():
                _discard_prepared_probe(source_id, action, prepared)
                prepared = None

            if prepared is None and (force_authoritative_execution or canonical_selected_execution):
                # Owned canonical commands are not probes.  Execute the selected
                # command synchronously from Agatha's exact canonical save and
                # persist its child immediately.  The old two-stage Future path
                # was built for speculative frontier probing; re-entering the
                # scheduler while that Future was pending could repeatedly re-arm
                # the same command instead of ever consuming it.
                child_snapshot = _gameplay_child_snapshot(str(sig), action)
                source_semantic_signature = hashlib.sha256(
                    _semantic_state_signature_basis(
                        str(source.get("observation") or ""),
                        str(source.get("inventory_text") or ""),
                    ).encode("utf-8")
                ).hexdigest()[:16]
                try:
                    authoritative_probe = _run_vm_command_when_unpaused(
                        _probe_snapshot, runtime,
                        snapshot_dir=snapshot_dir,
                        restore_snapshot=Path(str(source["snapshot"])),
                        save_snapshot=child_snapshot,
                        action=action,
                        source_signature=str(sig),
                        source_semantic_signature=source_semantic_signature,
                        eager_snapshot=True,
                        speculative_only=False,
                    )
                except Exception:
                    child_snapshot.unlink(missing_ok=True)
                    raise
                authoritative_future: concurrent.futures.Future[dict[str, Any]] = concurrent.futures.Future()
                authoritative_future.set_result(authoritative_probe)
                prepared = (authoritative_future, child_snapshot)
            elif prepared is None:
                prepared = _submit_gameplay_probe(
                    source, str(sig), action, force_geographic=force_geographic,
                    force_navigation_replay=force_navigation_replay,
                    force_authoritative_execution=force_authoritative_execution,
                )
            if prepared is None:
                # No VM job owns this selection (usually probe-pool pressure), so
                # this is not an issued Agatha command and must not advance the
                # operator-visible total.
                agatha_command_activity["phase"] = "waiting"
                return "none"
            agatha_turn_id = _agatha_command_started(source_id, action)
            future, child_snapshot = prepared

            # Raw interpreter output belongs in the Session as soon as the VM
            # worker returns, even if the authoritative scheduler does not revisit
            # this exact source/action until a later pass.  Semantic adoption is
            # still single-writer and remains below; this callback is presentation
            # only and cannot mutate graph/VM state.
            if agatha_turn_id and agatha_turn_id not in agatha_command_response_callbacks:
                agatha_command_response_callbacks.add(agatha_turn_id)
                def _publish_agatha_probe_output(
                    done, *, turn_id=agatha_turn_id, issued_state=source_id, issued_action=action
                ):
                    """Handle publish agatha probe output for this stage of the Interactive Fiction pipeline."""
                    try:
                        observed = done.result()
                    except BaseException:
                        return
                    if turn_id in agatha_cancelled_turn_ids:
                        return
                    raw = str(observed.get("raw_action_response") or "")
                    if not raw.strip():
                        raw_tail = str(observed.get("raw_tail") or "")
                        if raw_tail.strip():
                            raw = _raw_action_response_from_output(raw_tail, issued_action)
                    if not raw.strip():
                        raw = str(observed.get("action_response") or "")
                    if raw.strip():
                        human_loop.command_game_response(
                            issued_state, issued_action, raw,
                            agent="Agatha", turn_id=turn_id,
                        )
                future.add_done_callback(_publish_agatha_probe_output)
            # Once Agatha has selected this command from her exact canonical VM
            # state and opened its authoritative turn, planning/material generation
            # changes are advisory only.  In particular, specialist discoveries may
            # advance material_progress_generation while this VM command is in
            # flight.  Cancelling here creates a livelock: the game executes the
            # same command, its response is published, but Agatha never commits the
            # resulting state and immediately selects the command again.  Stale
            # speculative probes are rejected before authoritative selection; an
            # already-issued canonical command must be allowed to finish.
            prepared_key = (source_id, action)
            prepared_generation = int(gameplay_probe_job_generation.get(prepared_key, -1))
            if not future.done():
                if force_authoritative_execution:
                    solve_timeout_seconds = max(
                        5.0,
                        float(os.environ.get("CINTERFORGE_IF_SOLVE_EXECUTION_TIMEOUT_SECONDS", "8")),
                    )
                    try:
                        future.result(timeout=solve_timeout_seconds)
                    except concurrent.futures.TimeoutError as exc:
                        _discard_prepared_probe(source_id, action, prepared)
                        solve = graph.setdefault("analysis", {}).setdefault("solve_phase", {})
                        solve["handoff"] = "probe_action_timeout"
                        solve["execution_timeout_action"] = action
                        solve["execution_timeout_state_signature"] = str(sig)
                        solve["execution_timeout_seconds"] = solve_timeout_seconds
                        _agatha_command_completed(
                            source_id, action, f"VM timeout after {solve_timeout_seconds:.1f}s",
                            raw_game_response="",
                            evaluation=f"The authoritative VM command timed out after {solve_timeout_seconds:.1f}s.",
                        )
                        raise RuntimeError(
                            "interactive-fiction solve executor timed out waiting "
                            f"for authoritative VM command state={str(sig)!r} "
                            f"action={action!r} timeout_s={solve_timeout_seconds:.1f}"
                        ) from exc
                elif force_navigation_replay:
                    # Authoritative navigation may wait briefly for its prefetched
                    # VM result, but it must never retain a timed-out Future as the
                    # canonical job for this exact source/action pair. Doing so made
                    # every later retry inherit one permanently stuck probe.
                    try:
                        future.result(timeout=pathfinder_transit_timeout_seconds)
                    except concurrent.futures.TimeoutError:
                        pathfinder_transit_timeouts += 1
                        pathfinder_transit_suppressed_until[(str(sig), str(action))] = (
                            time.monotonic() + pathfinder_transit_quarantine_seconds
                        )
                        _discard_prepared_probe(source_id, action, prepared)
                        _agatha_command_completed(
                            source_id, action,
                            f"VM timeout after {pathfinder_transit_timeout_seconds:.1f}s",
                            raw_game_response="",
                            evaluation=f"The VM probe timed out after {pathfinder_transit_timeout_seconds:.1f}s.",
                        )
                        graph.setdefault("analysis", {})["pathfinder_transit_timeouts"] = pathfinder_transit_timeouts
                        _record_pathfinder_retry(
                            str(sig), str(action), forced_motion_kind, forced_motion_target,
                            forced_motion_route or (str(action),), outcome="timeout",
                        )
                        # Timeout invalidates this executable route, not the
                        # gameplay mission. Preserve kind/target so the planner can
                        # recompute from Agatha's unchanged canonical live state.
                        pathfinder_expedition_route = ()
                        pathfinder_expedition_source_sig = ""
                        print(
                            f"[interactive_fiction] pathfinder transit timeout story={graph.get('story_id')} "
                            f"from={source_id!r} action={action!r} timeout_s={pathfinder_transit_timeout_seconds:.1f} "
                            f"quarantine_s={pathfinder_transit_quarantine_seconds:.1f}",
                            flush=True,
                        )
                        _publish_pathfinder_snapshot()
                        return "pending"
                else:
                    return "pending"
            try:
                probe = future.result()
            except Exception as exc:
                gameplay_probe_jobs.pop((source_id, action), None)
                gameplay_probe_job_generation.pop((source_id, action), None)
                gameplay_probe_inflight.discard((source_id, action))
                child_snapshot.unlink(missing_ok=True)
                _agatha_command_completed(source_id, action, f"VM probe error: {exc}", raw_game_response="", evaluation=f"The VM probe failed: {exc}")
                session["events"].append({
                    "sequence": sequence,
                    "type": "probe_error",
                    "from": source_id,
                    "action": action,
                    "error": str(exc),
                })
                sequence += 1
                return "none"

            gameplay_probe_jobs.pop((source_id, action), None)
            gameplay_probe_job_generation.pop((source_id, action), None)
            gameplay_probe_inflight.discard((source_id, action))

            # The worker result is observation-only. If the selected command may
            # have changed state (including navigation), replay exactly this one
            # chosen command on the authoritative thread and persist its child
            # snapshot now. Speculative siblings never touch disk. Parser rejects
            # and proven semantic no-ops remain completely save-free.
            if probe.get("snapshot_saved") is False and not probe.get("parser_rejected"):
                source_semantic_signature_now = hashlib.sha256(
                    _semantic_state_signature_basis(
                        str(source.get("observation") or ""),
                        str(source.get("inventory_text") or ""),
                    ).encode("utf-8")
                ).hexdigest()[:16]
                must_authoritatively_persist = bool(
                    str(probe.get("signature") or "") != source_semantic_signature_now
                    or probe.get("terminal_status")
                    or force_geographic
                    or force_navigation_replay
                    or boss_runtime_action
                    or _canonical_direction_from_action(action)
                    or _looks_like_action_gated_navigation(action)
                )
                if must_authoritatively_persist:
                    try:
                        probe = _run_vm_command_when_unpaused(
                            _probe_snapshot, runtime,
                            snapshot_dir=snapshot_dir,
                            restore_snapshot=Path(str(source["snapshot"])),
                            save_snapshot=child_snapshot,
                            action=action,
                            source_signature=str(sig),
                            source_semantic_signature=source_semantic_signature_now,
                            eager_snapshot=True,
                            speculative_only=False,
                        )
                    except Exception:
                        child_snapshot.unlink(missing_ok=True)
                        raise

            attempted_keys.add((source_id, action))
            progress("probing")
            periodic_checkpoint_attempts = max(1000, int(os.environ.get("CINTERFORGE_IF_PERIODIC_CHECKPOINT_ATTEMPTS", "5000")))
            if len(attempted_keys) % periodic_checkpoint_attempts == 0:
                # Periodic safety persistence is intentionally compact.  A full
                # semantic/dashboard checkpoint can take many seconds on the
                # mature CCA graph and must never interrupt ordinary gameplay.
                checkpoint("periodic", quick=True)
            # Do not count a navigation replay as a committed transit yet.  The
            # structuralized target identity is resolved below.  v391 incremented
            # the transit serial before that check, so a blocked/no-op movement
            # looked like forward progress to the watchdog.  That reset the stall
            # guard on every replay and allowed the exact same source/action to be
            # selected forever.

            gameplay_probe_jobs.pop((source_id, action), None)
            gameplay_probe_inflight.discard((source_id, action))
            perf_analysis = graph.setdefault("analysis", {}).setdefault("probe_performance", {})
            if probe.get("snapshot_saved") is False:
                perf_analysis["child_saves_avoided"] = int(perf_analysis.get("child_saves_avoided") or 0) + 1
            else:
                perf_analysis["child_saves_created"] = int(perf_analysis.get("child_saves_created") or 0) + 1
            total_perf_probes = int(perf_analysis.get("child_saves_avoided") or 0) + int(perf_analysis.get("child_saves_created") or 0)
            if total_perf_probes > 0 and total_perf_probes % 500 == 0:
                print(
                    f"[interactive_fiction] probe save performance story={graph.get('story_id')} "
                    f"probes={total_perf_probes} avoided={perf_analysis.get('child_saves_avoided', 0)} "
                    f"created={perf_analysis.get('child_saves_created', 0)}",
                    flush=True,
                )

            response = str(probe.get("action_response") or "")
            if force_acquisition and not response.strip():
                # dfrotz line-mode command echoes are not perfectly stable around
                # SAVE/RESTORE.  If the state-producing probe cannot recover the
                # action response, replay this one action from the exact same
                # source snapshot only for output capture.  The child snapshot
                # created above remains authoritative, so traversal state is not
                # advanced twice.
                try:
                    capture_output = _run_vm_command_when_unpaused(
                        _run_commands, runtime,
                        [action, "look", "inventory"],
                        restore_snapshot=Path(str(source["snapshot"])),
                    )
                    response = _action_response_from_output(capture_output, action)
                    if not response.strip():
                        # Keep a bounded cleaned tail rather than silently hiding
                        # the interpreter's answer again.
                        response = _clean_probe_text(capture_output)[-1200:]
                    probe["action_response"] = response
                except Exception as capture_exc:
                    session["events"].append({
                        "sequence": sequence,
                        "type": "forced_acquisition_response_capture_error",
                        "from": source_id,
                        "action": action,
                        "error": str(capture_exc),
                    })
                    sequence += 1
            if force_acquisition:
                acquisition_match_for_alias = re.match(ACQUISITION_COMMAND_PATTERN, action, flags=re.IGNORECASE)
                if acquisition_match_for_alias:
                    learned_alias = _learn_acquisition_alias_from_response(
                        _ensure_logistics(graph, source),
                        acquisition_match_for_alias.group(1),
                        response,
                    )
                    if learned_alias:
                        session["events"].append({
                            "sequence": sequence,
                            "type": "acquisition_alias_learned",
                            "from": source_id,
                            "attempted": _acquisition_target_name(acquisition_match_for_alias.group(1)),
                            "accepted": learned_alias,
                        })
                        sequence += 1
                response_summary = re.sub(r"\s+", " ", response).strip()[:280]
                print(
                    f"[interactive_fiction] forced acquisition result story={graph.get('story_id')} "
                    f"room={_room_label(str(source.get('observation') or ''))} action={action!r} "
                    f"response={response_summary!r}",
                    flush=True,
                )
            acquisition_command_match = re.match(ACQUISITION_COMMAND_PATTERN, action, flags=re.IGNORECASE)
            if canonical_command_commit and acquisition_command_match:
                # Every authoritative TAKE/GET/CATCH-family command is durable
                # world evidence, not only commands selected by the forced-
                # acquisition scheduler.  This is essential when a Puzzle action
                # succeeds by placing a target inside another carried object: a
                # later idempotent GET may be the interpreter's strongest proof
                # that acquisition is already complete.
                _record_acquisition_evidence(
                    graph, source, action, response, target_probe=probe,
                    outcome="blocked_or_conditional",
                )
                # Acquisition refusals can activate deterministic prerequisite
                # Puzzles just as movement refusals can.  Re-evaluate Puzzle
                # facts immediately after persisting the acquisition evidence so
                # a missing provider (container/cage/tool/etc.) becomes owned
                # work on the very next canonical turn instead of degrading into
                # repeated TAKE/GET attempts or unrelated exploration.
                acquisition_classification_response = str(
                    probe.get("raw_action_response") or response or ""
                )
                acquisition_advice = _update_puzzle_runtime(
                    str(action), acquisition_classification_response, probe_state=source
                )
                active_acquisition_puzzles = [
                    row for row in acquisition_advice
                    if bool(row.keep_active and not row.resolved)
                ]
                if active_acquisition_puzzles:
                    print(
                        f"[interactive_fiction] canonical acquisition classified as Puzzle "
                        f"story={graph.get('story_id')} state={str(sig)[:16]} action={str(action)!r} "
                        f"owners={[str(row.puzzle_id) for row in active_acquisition_puzzles]!r} "
                        f"reserved={[list(getattr(row, 'reserved_devices', ())) for row in active_acquisition_puzzles]!r}",
                        flush=True,
                    )

            # Every interpreter result is operator-visible, including parser
            # rejection and semantic no-op.  Previously last_command/response was
            # written only on successful state transitions, which made Agatha
            # appear frozen while she was actively testing hypotheses.
            raw_game_response = str(probe.get("raw_action_response") or "")
            if not raw_game_response.strip():
                raw_tail = str(probe.get("raw_tail") or "")
                if raw_tail.strip():
                    raw_game_response = _raw_action_response_from_output(raw_tail, action)
            if not raw_game_response.strip() and response.strip():
                # Final compatibility fallback: this is still interpreter-produced
                # prose, merely normalized by the semantic parser. Never omit a
                # visible Game turn just because a particular dfrotz echo shape
                # defeated raw block extraction.
                raw_game_response = response
            if probe.get("parser_rejected"):
                response_evaluation = "The parser rejected that command."
            elif str(probe.get("terminal_status") or "") == "terminal_loss":
                response_evaluation = "That command reached a losing terminal state; I will roll this branch back."
            elif str(probe.get("terminal_status") or "") == "game_completed":
                response_evaluation = "That command appears to have completed the game."
            else:
                source_semantic_signature = hashlib.sha256(
                    _semantic_state_signature_basis(
                        str(source.get("observation") or ""),
                        str(source.get("inventory_text") or ""),
                    ).encode("utf-8")
                ).hexdigest()[:16]
                if str(probe.get("signature") or "") != source_semantic_signature:
                    response_evaluation = "I observed a semantic state change from that command."
                elif response.strip():
                    response_evaluation = "The game answered, but I observed no semantic state change."
                else:
                    response_evaluation = "I observed no interpreter response and no semantic state change."
            if boss_runtime_action:
                _consume_boss_action(action)
            if puzzle_runtime_action:
                _consume_puzzle_action(action)
            _agatha_command_completed(
                source_id, action, response,
                raw_game_response=raw_game_response,
                evaluation=response_evaluation,
                probe_state=source,
            )

            # Learn generic blocker/dependency evidence from the interpreter's
            # authoritative answer for every probe, not only forced TAKE/GET.
            # For semantic no-progress commands (especially blocked movement),
            # ``action_response`` may be empty even though dfrotz returned a
            # meaningful refusal in ``raw_action_response``.  Puzzle ownership
            # must see that refusal or it can mistake a blocked traversal for a
            # successful one and resolve the wrong lifecycle.
            classification_response = (
                raw_game_response if raw_game_response.strip() else response
            )
            _record_dependency_evidence(
                graph, source, action, classification_response
            )

            # Navigation is discovery/transport only. If a geographic command
            # reaches a deterministic boundary, ownership transfers immediately
            # to the Puzzle layer. Pathfinding may subsequently fetch a reserved
            # Device and return to this boundary, but it must not keep treating
            # the blocked edge itself as ordinary movement.
            if (
                classify_navigation_blocker
                and (force_geographic or force_navigation_replay)
                and str(sig) == str(_current_live_state_signature() or "")
            ):
                _boundary_fact_rows = _puzzle_facts(source)
                print(
                    f"[interactive_fiction] canonical blocker Puzzle facts "
                    f"story={graph.get('story_id')} room={str(source.get('structural_room_id') or '')!r} "
                    f"action={str(action)!r} facts={[{k: row.get(k) for k in ('kind','target','key','blocked_action','room_id','source_room_id')} for row in _boundary_fact_rows]!r}",
                    flush=True,
                )
                boundary_advice = _update_puzzle_runtime(
                    str(action), str(classification_response), probe_state=source
                )
                print(
                    f"[interactive_fiction] canonical blocker Puzzle advice detail "
                    f"story={graph.get('story_id')} action={str(action)!r} "
                    f"advice={[{'puzzle_id': str(row.puzzle_id), 'reason': str(row.reason_code), 'active': bool(row.keep_active and not row.resolved), 'resolved': bool(row.resolved), 'actions': list(row.actions)} for row in boundary_advice]!r}",
                    flush=True,
                )
                active_boundary_rows = [
                    row for row in boundary_advice
                    if bool(row.keep_active and not row.resolved)
                ]
                if active_boundary_rows:
                    print(
                        f"[interactive_fiction] canonical navigation blocker classified as Puzzle "
                        f"story={graph.get('story_id')} state={str(sig)[:16]} action={str(action)!r} "
                        f"owners={[str(row.puzzle_id) for row in active_boundary_rows]!r} "
                        f"actions={[list(row.actions) for row in active_boundary_rows]!r} "
                        f"reserved={[list(getattr(row, 'reserved_devices', ())) for row in active_boundary_rows]!r}",
                        flush=True,
                    )
                    boundary_room = str(
                        (_static_room_for_probe(graph, source) or {}).get("id")
                        or source.get("structural_room_id") or ""
                    ).strip()
                    for advice in active_boundary_rows:
                        runtime_row = puzzle_runtime.get(advice.puzzle_id)
                        if not isinstance(runtime_row, dict):
                            continue
                        if boundary_room and not str(
                            runtime_row.get("boundary_room_id")
                            or runtime_row.get("source_room_id")
                            or runtime_row.get("room_id") or ""
                        ).strip():
                            runtime_row["boundary_room_id"] = boundary_room
                        runtime_row.setdefault("blocked_action", str(action).strip())
                    graph.setdefault("analysis", {})["pathfinder_puzzle_handoffs"] = int(
                        graph.setdefault("analysis", {}).get("pathfinder_puzzle_handoffs") or 0
                    ) + 1
            # Every interpreter response is durable semantic evidence, including
            # refusals. Keep room prose separate below after structural identity
            # is known so movement responses do not misattribute the destination.
            _record_semantic_memory_evidence(
                graph, source, action, response, include_observation=False
            )
            _learn_runtime_verb_support(
                graph, action, response, parser_rejected=bool(probe.get("parser_rejected"))
            )

            if probe.get("parser_rejected"):
                _mark_structural_exit_attempt(graph, source, action, status="parser_rejected", response=response, target_probe=probe)
                child_snapshot.unlink(missing_ok=True)
                _remember_failed_action(failed_actions, source, action, outcome="parser_rejected", response=response)
                _record_room_object_test_failure(_ensure_logistics(graph, source), action, response)
                if compatibility_probe:
                    m_pair = re.match(CONTAINMENT_INSERT_COMMAND_PATTERN, action, flags=re.IGNORECASE)
                    if m_pair:
                        obj_name = _normalized_object_name(m_pair.group(1))
                        container_name = _normalized_object_name(m_pair.group(2))
                        _ensure_logistics(graph, source).setdefault("containment_tests", {})[
                            _containment_pair_key(obj_name, container_name)
                        ] = {"object": obj_name, "container": container_name, "status": "rejected", "response": response[:500]}
                session["events"].append({
                    "sequence": sequence,
                    "type": "parser_rejected",
                    "from": source_id,
                    "action": action,
                    "response": response[:1000],
                })
                sequence += 1
                return "none"

            # A dead/game-over child is never persisted as a runnable state.
            # Probing is transactional, so deleting the child snapshot is the
            # rollback: the parent source snapshot remains untouched and the
            # scheduler immediately continues from another known-good branch.
            if str(probe.get("terminal_status") or "") == "terminal_loss":
                child_snapshot.unlink(missing_ok=True)
                _remember_failed_action(failed_actions, source, action, outcome="terminal_loss", response=response)
                _mark_structural_exit_attempt(graph, source, action, status="terminal_loss", response=response, target_probe=probe)
                session["events"].append({
                    "sequence": sequence, "type": "branch_rolled_back",
                    "reason": "terminal_loss", "from": source_id,
                    "action": action, "response": response[:1000],
                })
                sequence += 1
                return "blocked"

            if _accidental_destructive_loss(source, probe, action, response):
                child_snapshot.unlink(missing_ok=True)
                _remember_failed_action(failed_actions, source, action, outcome="destructive_loss", response=response)
                session["events"].append({
                    "sequence": sequence, "type": "branch_rolled_back",
                    "reason": "destructive_loss", "from": source_id,
                    "action": action, "response": response[:1000],
                })
                sequence += 1
                return "blocked"

            target_label = _room_label(str(probe.get("observation") or ""))
            # Darkness must come from the room identity produced by this move or
            # from the interpreter's response to *this command*.  The 20-line
            # observation tail can contain historical darkness prose from prior
            # commands; using that whole tail created false darkness constraints
            # across otherwise unrelated rooms.
            # dfrotz can fail to recover a normalized action_response for a
            # perfectly valid command while the raw interpreter block still
            # contains the decisive answer.  Darkness is a capability blocker,
            # so never depend on the normalized parser alone: use the same raw
            # command-local response that is shown in the Session panel.  This
            # keeps a dark move from being misclassified as a semantic change and
            # retried hundreds of times from the same saved state.
            dark_response = "\n".join(
                text for text in (
                    str(probe.get("raw_action_response") or ""),
                    str(probe.get("action_response") or ""),
                    str(response or ""),
                    str(raw_game_response or ""),
                ) if text.strip()
            ).casefold()
            direct_darkness = any(marker in dark_response for marker in (
                "pitch dark", "pitch black", "too dark",
                "can't see a thing", "cannot see a thing",
                "it is dark", "it's dark", "in the darkness",
                # Classic Z-machine games often communicate the same capability
                # blocker as a grue warning instead of literally naming Darkness.
                # This is parser/runtime language evidence, not story-specific
                # puzzle knowledge: it means the attempted move entered an area
                # where safe navigation requires a light capability.
                "likely to be eaten by a grue",
            ))
            if target_label.casefold() == "darkness" or direct_darkness:
                # Darkness is a failed child branch, never a new recovery anchor.
                # The exact parent snapshot remains known-good, so record the
                # capability constraint against that parent, discard the blind
                # child, and let normal planning obtain/activate light before
                # retrying from a different state.  Preserving blind snapshots
                # was the source of death cycles and stale Darkness resurrection.
                child_snapshot.unlink(missing_ok=True)
                constraint = _remember_darkness_constraint(graph, source, action)
                shared_room = str(constraint.get("source_room_id") or "")
                shared_action = str(constraint.get("blocked_action") or action).casefold()
                if shared_room and shared_action:
                    shared_key = (shared_room, shared_action)
                    with specialist_live_lock:
                        if shared_key not in specialist_shared_darkness_requirements:
                            specialist_team_revision["darkness"] = int(specialist_team_revision.get("darkness") or 0) + 1
                        specialist_shared_darkness_requirements[shared_key] = {
                            "source_room_id": shared_room,
                            "blocked_action": shared_action,
                            "learned_by": "Agatha",
                            "last_seen": time.monotonic(),
                        }
                        for sibling in specialist_expedition_slots.values():
                            sibling["darkness_retry_action"] = shared_action
                _remember_failed_action(failed_actions, source, action, outcome="blocked_darkness", response=response)
                _mark_structural_exit_attempt(graph, source, action, status="blocked_darkness", response=response, target_probe=probe)
                session["events"].append({
                    "sequence": sequence,
                    "type": "branch_rolled_back",
                    "reason": "darkness",
                    "from": source_id,
                    "action": action,
                    "constraint": constraint,
                    "response": response[:1000],
                })
                sequence += 1
                return "blocked"

            lower_response = response.casefold()
            if any(token in lower_response for token in INVENTORY_CAPACITY_PHRASES):
                logistics_now = _ensure_logistics(graph, source)
                logistics_now["capacity_blocked"] = True
                current_count = len(_inventory_names(source))
                if current_count > 0:
                    learned = int(logistics_now.get("learned_capacity") or 0)
                    logistics_now["learned_capacity"] = max(learned, current_count)
                    logistics_now["working_set_target"] = _inventory_capacity_target(logistics_now)
                _remember_failed_action(failed_actions, source, action, outcome="inventory_capacity_blocked", response=response)
                session["events"].append({"sequence": sequence, "type": "inventory_capacity_blocked", "from": source_id, "action": action, "response": response[:1000]})
                sequence += 1
                child_snapshot.unlink(missing_ok=True)
                return "blocked"

            # If this was the edge previously blocked by darkness and it no longer
            # produces Darkness, the lighting constraint has been satisfied.
            source_room = _static_room_for_probe(graph, source)
            source_room_id = str((source_room or {}).get("id") or "")
            active_dark = _active_darkness_constraint(graph, source_room_id)
            if active_dark and str(active_dark.get("blocked_action") or "") == action:
                if source_room_id == str(active_dark.get("source_room_id") or ""):
                    active_dark["resolved"] = True
                    mission = graph.setdefault("analysis", {}).get("darkness_recovery_mission") or {}
                    if (
                        str(mission.get("source_room_id") or "") == source_room_id
                        and str(mission.get("blocked_action") or "") == action
                    ):
                        mission["status"] = "resolved"
                        mission["resolved_by"] = "authoritative_retry"

            # The Magic Compass owns only ambiguous structural identity.  It can
            # narrow a compiler-tagged room family from runtime movement evidence,
            # but it never alters pathfinding or manufactures structural exits.
            # Keep its transient candidate set on the saved state until exactly
            # one room ID is proven.
            # Prefer the raw interpreter classification response here.  Around
            # SAVE/RESTORE, dfrotz can leave the normalized action_response empty
            # even though raw_game_response correctly contains a movement refusal
            # such as "You can't go that way.".  Passing the empty normalized
            # response made the Magic Compass treat a blocked direction as a
            # successful transition, reopen an otherwise exact guarded room
            # hypothesis, and then churn through the same directions forever.
            # classification_response is already the canonical interpreter-backed
            # response used by blocker/dependency reasoning above.
            magic_compass_target_id, magic_compass_token = _magic_compass_observe_transition(
                graph, source, action, probe, response=classification_response
            )

            # Before propagating the destination, reconcile an unresolved exact
            # source room against the structural map using the exit behavior that
            # this saved VM state has actually demonstrated.  This is what lets a
            # routine-backed entry into a duplicate-title room family become an
            # ordinary room-ID map edge as soon as runtime evidence makes the
            # physical room unique.
            reconciled_room_id, reconciled_dynamic_edge, reconciled_topology_changed = (
                _reconcile_structural_room_from_exit_evidence(
                    graph, source, action, probe, response=response
                )
            )
            if reconciled_dynamic_edge is not None:
                session["events"].append({
                    "sequence": sequence,
                    "type": "dynamic_exit_resolved",
                    "from": str(reconciled_dynamic_edge.get("from") or ""),
                    "to": str(reconciled_dynamic_edge.get("to") or ""),
                    "action": str(reconciled_dynamic_edge.get("action") or ""),
                    "routine_address": reconciled_dynamic_edge.get("routine_address"),
                    "basis": "runtime_exit_profile_matches_structural_map",
                })
                if reconciled_topology_changed:
                    refresh_canonical_graphviz_base("dynamic_exit_resolved")
                    _register_material_progress(
                        "dynamic_exit_resolved",
                        f"{reconciled_dynamic_edge.get('from')}->{reconciled_dynamic_edge.get('to')}:"
                        f"{reconciled_dynamic_edge.get('action')}",
                    )

            # Resolve structural identity before deduplication.  Same-title maze
            # cells can have identical LOOK/inventory semantics, so their exact
            # structural room object must participate in the state signature.
            propagated_room_id = _propagated_structural_room_id(graph, source, action, probe)
            if propagated_room_id and not str(probe.get("structural_room_id") or "").strip():
                probe["structural_room_id"] = propagated_room_id
                probe["signature"] = _structuralized_state_signature(probe["signature"], propagated_room_id)
            elif not propagated_room_id:
                propagated_room_id = str(probe.get("structural_room_id") or "").strip()

            # Resolve this once for every probe result.  v459 accidentally
            # assigned structural_id only inside the special WAIT entropy branch
            # and then used it in the normal authoritative-navigation provenance
            # path, causing UnboundLocalError on ordinary moves such as east/up.
            # From this point forward structural_id is the final exact room
            # identity associated with this probe, whether it was propagated
            # from known topology or reported directly by the runtime.
            structural_id = str(probe.get("structural_room_id") or propagated_room_id or "").strip()

            target_sig = probe["signature"]
            # While a Magic Compass room is not yet uniquely identified, visible
            # LOOK/inventory semantics are insufficient state identity: several
            # distinct VM locations intentionally print the same text.  Give the
            # transient observation a non-room signature derived from its finite
            # candidate set and the command history.  This preserves the real child
            # VM save without committing a fake structural room ID.  As soon as the
            # candidate set becomes unique, normal structuralized room-ID identity
            # replaces this token automatically.
            unresolved_magic_compass = bool(
                magic_compass_token
                and not str(probe.get("structural_room_id") or "").strip()
            )
            if unresolved_magic_compass:
                transient_basis = "|".join((
                    str(target_sig), str(magic_compass_token), str(sig),
                    str(action).casefold(), str(source_id),
                ))
                target_sig = hashlib.sha256(transient_basis.encode("utf-8")).hexdigest()[:16]
                probe["signature"] = target_sig
                probe["magic_compass_token"] = magic_compass_token
            terminal_status = probe.get("terminal_status")

            # A human "keep trying" hint means repeated commands must advance
            # the *actual VM state* even when LOOK/inventory are unchanged.  A
            # Z-machine save also carries RNG/turn state; restoring the same
            # parent for every retry can deterministically replay the same failed
            # random branch forever (Witt's End is the classic example).  Keep
            # the authoritative child save and give that hidden-state successor a
            # scheduler identity of its own.
            if human_solution_repeat_action and target_sig == sig and not terminal_status:
                repeat_key = f"{_room_label(str(source.get('observation') or '')) .casefold()}|{action.casefold()}"
                repeat_counts = graph.setdefault("analysis", {}).setdefault("human_solution_repeat_counts", {})
                repeat_number = int(repeat_counts.get(repeat_key) or 0) + 1
                repeat_counts[repeat_key] = repeat_number
                graph.setdefault("analysis", {})["human_solution_repeat_attempts"] = int(
                    graph.setdefault("analysis", {}).get("human_solution_repeat_attempts") or 0
                ) + 1
                entropy_basis = "|".join((
                    "human-hint-repeat", str(source.get("signature") or sig),
                    str(action).casefold(), str(repeat_number), str(source_id),
                ))
                target_sig = hashlib.sha256(entropy_basis.encode("utf-8")).hexdigest()[:16]
                if structural_id:
                    target_sig = _structuralized_state_signature(target_sig, structural_id)
                probe["signature"] = target_sig
                print(
                    f"[interactive_fiction] human hint repeat advanced hidden VM state "
                    f"story={graph.get('story_id')} room={_room_label(str(source.get('observation') or ''))!r} "
                    f"action={action!r} attempt={repeat_number}",
                    flush=True,
                )

            # Boss-owned repeats must also retain hidden VM evolution.  Combat,
            # stochastic acquisition, Carousel/Baseball movement, and asynchronous
            # WAIT mechanics can all change RNG/turn state without changing the
            # semantic LOOK/inventory signature.  Give that authoritative child
            # a scheduler identity so the next intervention starts from the new
            # VM state instead of replaying the same parent forever.
            if boss_runtime_repeat_action and target_sig == sig and not terminal_status:
                boss_row = next((
                    row for row in boss_runtime.values()
                    if isinstance(row, dict)
                    and str(action or "").casefold() in {
                        str(value).casefold() for value in (row.get("repeatable_actions") or [])
                    }
                ), {})
                repeat_number = int((boss_row or {}).get("interventions") or 0) + 1
                entropy_basis = "|".join((
                    "boss-runtime-repeat", str(source.get("signature") or sig),
                    str(action).casefold(), str(repeat_number), str(source_id),
                ))
                target_sig = hashlib.sha256(entropy_basis.encode("utf-8")).hexdigest()[:16]
                if structural_id:
                    target_sig = _structuralized_state_signature(target_sig, structural_id)
                probe["signature"] = target_sig
                graph.setdefault("analysis", {})["boss_hidden_state_advances"] = int(
                    graph.setdefault("analysis", {}).get("boss_hidden_state_advances") or 0
                ) + 1

            # Puzzle-owned commands are canonical deterministic state changes,
            # even when the normal semantic signature cannot see them. UNLOCK is
            # the canonical example: CCA changes the grate's internal locked bit
            # while LOOK and inventory remain identical. Discarding that child
            # snapshot silently re-locks the grate on the next step. Preserve the
            # exact VM successor and give it a scheduler identity so OPEN and the
            # originally blocked traversal continue from the changed world.
            if puzzle_runtime_action and target_sig == sig and not terminal_status:
                puzzle_row = next((
                    row for row in puzzle_runtime.values()
                    if isinstance(row, dict)
                    and bool(row.get("active"))
                    and str(action or "").casefold() in {
                        str(value).casefold() for value in (row.get("pending_actions") or [])
                    }
                ), {})
                puzzle_id = str((puzzle_row or {}).get("puzzle_id") or "puzzle")
                intervention_number = int((puzzle_row or {}).get("interventions") or 0) + 1
                entropy_basis = "|".join((
                    "puzzle-runtime-step", puzzle_id, str(source.get("signature") or sig),
                    str(action).casefold(), str(intervention_number), str(source_id),
                ))
                target_sig = hashlib.sha256(entropy_basis.encode("utf-8")).hexdigest()[:16]
                if structural_id:
                    target_sig = _structuralized_state_signature(target_sig, structural_id)
                probe["signature"] = target_sig
                graph.setdefault("analysis", {})["puzzle_hidden_state_advances"] = int(
                    graph.setdefault("analysis", {}).get("puzzle_hidden_state_advances") or 0
                ) + 1

            # WAIT used by the divergent-geography state-advance gate is
            # intentionally allowed to preserve an otherwise semantically
            # identical VM snapshot. The normal traversal signature collapses
            # harmless turn-count/RNG differences, which is desirable for broad
            # exploration but fatal for computed/random exits: restoring the
            # same semantic state can replay the same branch forever. Give this
            # narrowly-scoped entropy state its own scheduler identity while
            # retaining the real saved VM snapshot. Existing room-service caps
            # bound how many such variants can exist.
            if (
                force_geographic
                and str(action or "").casefold().strip() == "wait"
                and target_sig == sig
                and not terminal_status
            ):
                entropy_basis = "|".join((
                    "divergent-geography-wait",
                    str(source.get("signature") or sig),
                    str(len(attempted_keys)),
                    str(source_id),
                ))
                target_sig = hashlib.sha256(entropy_basis.encode("utf-8")).hexdigest()[:16]
                if structural_id:
                    target_sig = _structuralized_state_signature(target_sig, structural_id)
                probe["signature"] = target_sig

            if target_sig == sig and not terminal_status:
                if force_navigation_replay and not force_authoritative_execution:
                    # This authoritative replay produced neither a new semantic
                    # state nor a different exact structural room.  It is a real
                    # no-progress result, not a successful transit.  Charge the
                    # retry debt to the original semantic proposition, quarantine
                    # this exact first leg briefly, and release the expedition so
                    # arbitration can choose another target.
                    completed_source = str(pathfinder_expedition_source_sig or sig)
                    completed_kind = str(pathfinder_expedition_kind or forced_motion_kind or "")
                    completed_target = str(pathfinder_expedition_target or forced_motion_target or "")
                    completed_route = tuple(pathfinder_expedition_route or forced_motion_route or (str(action),))
                    _record_pathfinder_retry(
                        completed_source, str(action), completed_kind, completed_target,
                        completed_route, outcome="goal_no_progress",
                    )
                    pathfinder_transit_suppressed_until[(str(sig), str(action))] = (
                        time.monotonic() + pathfinder_transit_quarantine_seconds
                    )
                    graph.setdefault("analysis", {})["pathfinder_transit_no_progress"] = int(
                        graph.setdefault("analysis", {}).get("pathfinder_transit_no_progress") or 0
                    ) + 1
                    print(
                        f"[interactive_fiction] pathfinder transit no progress; quarantined "
                        f"story={graph.get('story_id')} from={source_id!r} action={action!r} "
                        f"kind={completed_kind!r} target={completed_target!r} "
                        f"quarantine_s={pathfinder_transit_quarantine_seconds:.1f}",
                        flush=True,
                    )
                if force_acquisition:
                    acquisition_match = re.match(TAKE_GET_COMMAND_PATTERN, action, flags=re.IGNORECASE)
                    blocked_language = IMMOBILE_OBJECT_PHRASES + OBJECT_NOT_REFERABLE_PHRASES
                    if acquisition_match and any(token in lower_response for token in blocked_language):
                        blocked_target = _acquisition_target_name(acquisition_match.group(1))
                        if blocked_target and all(not _name_matches(blocked_target, prior) for prior in forced_blocked_targets):
                            forced_blocked_targets.append(blocked_target)
                            session["events"].append({
                                "sequence": sequence,
                                "type": "fixed_object_acquisition_blocked",
                                "from": source_id,
                                "room": _room_label(str(source.get("observation") or "")),
                                "target": blocked_target,
                                "action": action,
                                "response": response[:1000],
                            })
                            sequence += 1
                _mark_structural_exit_attempt(graph, source, action, status="blocked_or_no_change", response=response, target_probe=probe)
                _remember_failed_action(failed_actions, source, action, outcome="blocked_or_no_change", response=response)
                _record_room_object_test_failure(_ensure_logistics(graph, source), action, response)
                if compatibility_probe:
                    m_pair = re.match(CONTAINMENT_INSERT_COMMAND_PATTERN, action, flags=re.IGNORECASE)
                    if m_pair:
                        obj_name = _normalized_object_name(m_pair.group(1))
                        container_name = _normalized_object_name(m_pair.group(2))
                        _ensure_logistics(graph, source).setdefault("containment_tests", {})[
                            _containment_pair_key(obj_name, container_name)
                        ] = {"object": obj_name, "container": container_name, "status": "rejected", "response": response[:500]}
                child_snapshot.unlink(missing_ok=True)
                session["events"].append({
                    "sequence": sequence,
                    "type": "no_state_change",
                    "from": source_id,
                    "action": action,
                    "response": response[:1000],
                })
                sequence += 1
                if specialist_advisory_replay:
                    print(
                        f"[interactive_fiction] Agatha specialist evidence rejected story={graph.get('story_id')} "
                        f"room={source_room_id_for_specialist_evidence!r} action={action!r} "
                        "reason='no_state_change' canonical_commit=True",
                        flush=True,
                    )
                if force_navigation_replay:
                    # A disproven first leg invalidates only the executable route.
                    # Keep the mission kind/target and replan around this exact
                    # failed state/action evidence on the next scheduler pass.
                    pathfinder_expedition_route = ()
                    pathfinder_expedition_source_sig = ""
                elif not force_acquisition:
                    # A semantic no-op consumes exactly this command, not the
                    # whole live state.  Keep the authoritative snapshot hot so
                    # the next parser-valid clue/actor alternative can run
                    # immediately.  attempted_keys bounds the branch: on the
                    # next scheduler pass the failed command is filtered and the
                    # next candidate is selected.  Previously the state was
                    # simply dropped here, which made Agatha appear frozen after
                    # one harmless interaction such as an unsupported PAY form.
                    if str(sig) in state_by_sig and str(sig) not in queue:
                        queue.appendleft(str(sig))
                    graph.setdefault("analysis", {})["semantic_noop_state_requeues"] = int(
                        graph.setdefault("analysis", {}).get("semantic_noop_state_requeues") or 0
                    ) + 1
                return "none"

            # Only now is a pathfinder replay known to have displaced the live
            # game state (semantic and/or exact structural identity).  Count this
            # as a committed transit only after the no-change gate above.
            if force_navigation_replay:
                pathfinder_transit_successes += 1
                pathfinder_transit_commit_serial += 1
                graph.setdefault("analysis", {})["pathfinder_transit_successes"] = pathfinder_transit_successes
                _record_pathfinder_retry(
                    str(sig), str(action), forced_motion_kind, forced_motion_target,
                    forced_motion_route or (str(action),), outcome="committed",
                )
                now_stats = time.monotonic()
                runtime_edge_evidence = _specialist_runtime_edge_matches(
                    source_room_id_for_specialist_evidence, action, structural_id
                )
                specialist_workers = tuple(dict.fromkeys(
                    str(row.get("worker") or "") for row in runtime_edge_evidence
                    if str(row.get("worker") or "")
                ))
                # Individual pathfinder commits are extremely frequent.  The
                # throughput heartbeat reports aggregate transit health; retain
                # only an initial sample and periodic milestone here.
                if pathfinder_transit_successes <= 3 or pathfinder_transit_successes % 25 == 0:
                    print(
                        f"[interactive_fiction] pathfinder transit committed story={graph.get('story_id')} "
                        f"from={source_id!r} action={action!r} attempts={len(attempted_keys)} "
                        f"specialist_runtime_match={bool(runtime_edge_evidence)} "
                        f"specialists={specialist_workers!r} successes={pathfinder_transit_successes}",
                        flush=True,
                    )
                if runtime_edge_evidence:
                    _log_repeated_diagnostic(
                        (
                            "validated_specialist_transition",
                            source_room_id_for_specialist_evidence,
                            action,
                            structural_id,
                            specialist_workers,
                        ),
                        f"[interactive_fiction] Agatha validated specialist transition "
                        f"story={graph.get('story_id')} room={source_room_id_for_specialist_evidence!r} "
                        f"action={action!r} to_room={structural_id!r} specialists={specialist_workers!r} "
                        "canonical_commit=True",
                        min_interval_s=60.0,
                    )
                    graph.setdefault("analysis", {})["specialist_runtime_edges_validated"] = int(
                        graph.setdefault("analysis", {}).get("specialist_runtime_edges_validated") or 0
                    ) + 1
                if now_stats - pathfinder_transit_last_stats_at >= 10.0:
                    elapsed_stats = max(0.001, now_stats - pathfinder_transit_last_stats_at)
                    print(
                        f"[interactive_fiction] pathfinder transit throughput story={graph.get('story_id')} "
                        f"successes={pathfinder_transit_successes} timeouts={pathfinder_transit_timeouts} "
                        f"window_rate={1.0 / elapsed_stats:.2f}_commit/s inflight={len(gameplay_probe_inflight)}",
                        flush=True,
                    )
                    pathfinder_transit_last_stats_at = now_stats

            if specialist_advisory_replay:
                print(
                    f"[interactive_fiction] Agatha specialist evidence accepted story={graph.get('story_id')} "
                    f"room={source_room_id_for_specialist_evidence!r} action={action!r} "
                    f"target_state={str(target_sig)[:16]!r} canonical_commit=True",
                    flush=True,
                )
                graph.setdefault("analysis", {})["specialist_evidence_replays_accepted"] = int(
                    graph.setdefault("analysis", {}).get("specialist_evidence_replays_accepted") or 0
                ) + 1
            discovered = target_sig not in state_by_sig
            if discovered:
                if max_states > 0 and len(state_by_sig) >= max_states:
                    state_limit_reached = True
                    session["truncated"] = True
                    session["events"].append({
                        "sequence": sequence,
                        "type": "state_limit_reached",
                        "from": source_id,
                        "action": action,
                        "limit": max_states,
                    })
                    sequence += 1
                    child_snapshot.unlink(missing_ok=True)
                    return "none"
                target_id = f"state:{target_sig}"
                target_snapshot = snapshot_dir / f"{target_sig}.sav"
                if child_snapshot != target_snapshot:
                    # Promote the authoritative child save with one atomic
                    # replace.  Never pre-unlink the destination: another
                    # canonical publication of the same state should simply be
                    # overwritten atomically, not create a missing-file window.
                    #
                    # A retired speculative-probe cleanup callback can finish at
                    # exactly the wrong instant and remove its per-probe path
                    # after the authoritative replay has populated that path.
                    # If that happens, replay the *same selected Agatha command*
                    # from the immutable source snapshot into a brand-new temp
                    # save and promote that result.  This preserves single-writer
                    # canonical semantics instead of letting a UI/search worker
                    # race terminate the whole crawl.
                    try:
                        os.replace(child_snapshot, target_snapshot)
                    except FileNotFoundError:
                        recovery_snapshot = _gameplay_child_snapshot(
                            str(sig), f"{action}|snapshot-promotion-recovery"
                        )
                        recovered_probe = _run_vm_command_when_unpaused(
                            _probe_snapshot, runtime,
                            snapshot_dir=snapshot_dir,
                            restore_snapshot=Path(str(source["snapshot"])),
                            save_snapshot=recovery_snapshot,
                            action=action,
                            source_signature=str(sig),
                            source_semantic_signature=hashlib.sha256(
                                _semantic_state_signature_basis(
                                    str(source.get("observation") or ""),
                                    str(source.get("inventory_text") or ""),
                                ).encode("utf-8")
                            ).hexdigest()[:16],
                            eager_snapshot=True,
                            speculative_only=False,
                        )
                        recovered_sig = str(recovered_probe.get("signature") or "")
                        if propagated_room_id:
                            recovered_sig = _structuralized_state_signature(
                                recovered_sig, propagated_room_id
                            )
                        if recovered_sig != str(target_sig):
                            recovery_snapshot.unlink(missing_ok=True)
                            attempted_keys.discard((source_id, action))
                            session["events"].append({
                                "sequence": sequence,
                                "type": "snapshot_promotion_replay_diverged",
                                "from": source_id,
                                "action": action,
                                "expected_signature": str(target_sig),
                                "replayed_signature": recovered_sig,
                            })
                            sequence += 1
                            print(
                                f"[interactive_fiction] snapshot promotion replay diverged "
                                f"story={graph.get('story_id')} from={source_id!r} action={action!r} "
                                f"expected={str(target_sig)!r} replayed={recovered_sig!r}; retrying later",
                                flush=True,
                            )
                            return "pending"
                        os.replace(recovery_snapshot, target_snapshot)
                        probe = recovered_probe
                        probe["signature"] = str(target_sig)
                        if propagated_room_id:
                            probe["structural_room_id"] = propagated_room_id
                        graph.setdefault("analysis", {})["snapshot_promotion_recoveries"] = int(
                            graph.setdefault("analysis", {}).get("snapshot_promotion_recoveries") or 0
                        ) + 1
                        print(
                            f"[interactive_fiction] recovered missing authoritative child snapshot "
                            f"story={graph.get('story_id')} from={source_id!r} action={action!r} "
                            f"target={str(target_snapshot)!r}",
                            flush=True,
                        )
                response_for_transcript = str(
                    probe.get("raw_action_response") or probe.get("action_response") or probe.get("observation") or ""
                ).strip()
                _extend_snapshot_transcript(
                    Path(str(source["snapshot"])), target_snapshot,
                    command=action, response=response_for_transcript, agent="Agatha",
                )
                probe["snapshot"] = str(target_snapshot)
                state_by_sig[target_sig] = {
                    **probe,
                    "id": target_id,
                    "path": path + [action],
                    "snapshot": str(target_snapshot),
                    # Remember how this exact saved state was first reached so
                    # direction scheduling can avoid immediately undoing that
                    # move (for example down -> up). Non-movement actions store
                    # no arrival direction and therefore receive normal order.
                    "arrival_action": _canonical_direction_from_action(action),
                }
                graph["nodes"].append({
                    "id": target_id,
                    "type": "state",
                    "name": probe["label"],
                    "observation": probe["observation"],
                    "inventory": probe.get("inventory_text", ""),
                    "path": path + [action],
                    "structural_room_id": probe.get("structural_room_id"),
                    "magic_compass_candidates": list(probe.get("magic_compass_candidates") or []),
                    "magic_compass_token": str(probe.get("magic_compass_token") or ""),
                    "terminal_status": terminal_status,
                })
                session["visited_nodes"].append(target_id)
                session["discovered_nodes"].append(target_id)
                if canonical_command_commit:
                    session["current_node"] = target_id
                    if probe.get("inventory_text"):
                        session["inventory"] = list(_inventory_names(probe))
                session["events"].append({
                    "sequence": sequence,
                    "type": "discovered",
                    "from": source_id,
                    "to": target_id,
                    "action": action,
                    "path": path + [action],
                    "response": response[:1000],
                    "terminal_status": terminal_status,
                })
                if terminal_status != "terminal_loss":
                    if _priority_state_action(action, probe, source):
                        queue.appendleft(target_sig)
                    else:
                        queue.append(target_sig)
            else:
                existing_target = state_by_sig[target_sig]
                target_id = existing_target["id"]
                if propagated_room_id and not str(existing_target.get("structural_room_id") or "").strip():
                    existing_target["structural_room_id"] = propagated_room_id
                    existing_target.pop("magic_compass_candidates", None)
                    existing_target.pop("magic_compass_token", None)
                    for existing_node in graph.get("nodes", []):
                        if str(existing_node.get("id") or "") == str(target_id):
                            existing_node["structural_room_id"] = propagated_room_id
                            existing_node.pop("magic_compass_candidates", None)
                            existing_node.pop("magic_compass_token", None)
                            break
                elif probe.get("magic_compass_candidates"):
                    existing_target["magic_compass_candidates"] = list(probe.get("magic_compass_candidates") or [])
                    existing_target["magic_compass_token"] = str(probe.get("magic_compass_token") or "")

                # A semantic revisit can land on a historical state whose VM save
                # was retired by an earlier checkpoint/compaction pass.  The
                # authoritative replay above has just produced a valid child save
                # for exactly that state; never throw it away while leaving the
                # scheduler pointed at the missing historical path.  Rehydrate the
                # known state atomically from the new authoritative child so every
                # queued/runnable state continues to own real rollback material.
                existing_snapshot = Path(str(existing_target.get("snapshot") or ""))
                if not existing_snapshot.is_file() and child_snapshot.is_file():
                    target_snapshot = snapshot_dir / f"{target_sig}.sav"
                    if child_snapshot != target_snapshot:
                        os.replace(child_snapshot, target_snapshot)
                    else:
                        target_snapshot = child_snapshot
                    response_for_transcript = str(
                        probe.get("raw_action_response")
                        or probe.get("action_response")
                        or probe.get("observation")
                        or ""
                    ).strip()
                    _extend_snapshot_transcript(
                        Path(str(source["snapshot"])), target_snapshot,
                        command=action, response=response_for_transcript, agent="Agatha",
                    )
                    existing_target["snapshot"] = str(target_snapshot)
                    existing_target["observation"] = probe.get("observation", existing_target.get("observation", ""))
                    existing_target["inventory_text"] = probe.get("inventory_text", existing_target.get("inventory_text", ""))
                    graph.setdefault("analysis", {})["known_state_snapshots_rehydrated"] = int(
                        graph.setdefault("analysis", {}).get("known_state_snapshots_rehydrated") or 0
                    ) + 1
                    print(
                        f"[interactive_fiction] rehydrated known state snapshot "
                        f"story={graph.get('story_id')} state={target_id!r} "
                        f"from={source_id!r} action={action!r} snapshot={str(target_snapshot)!r}",
                        flush=True,
                    )
                else:
                    child_snapshot.unlink(missing_ok=True)

            # A successful state-changing command moves the live player even
            # when it lands on a machine state we discovered earlier.  v28 only
            # updated current_node for newly discovered states, which made the
            # SVG player marker lag behind or appear to disappear on revisits.
            if canonical_command_commit:
                last_canonical_transition_source_sig = str(sig)
                last_canonical_transition_target_sig = str(target_sig)
                last_canonical_transition_action = str(action)
                canonical_agatha_signature = str(target_sig)
                graph.setdefault("analysis", {})["canonical_agatha_signature"] = canonical_agatha_signature
                session["current_node"] = target_id
            # A canonical route leg is consumed by what Agatha actually executed,
            # not by which scheduler owner submitted it. Puzzle/Device owners may
            # legitimately service a prerequisite that is also the next pathfinder
            # leg (LOCK: unlock/open/down is the canonical example). Restricting
            # consumption to force_navigation_replay left that successful prefix
            # on the expedition, so Pathfinding replayed UNLOCK after Agatha was
            # already Below the Grate.
            if canonical_command_commit and pathfinder_expedition_route:
                expected_leg = str(pathfinder_expedition_route[0])
                if expected_leg == str(action):
                    # Keep the expedition's ORIGINAL proposition source stable until
                    # completion.  v386 overwrote this with target_sig before recording
                    # goal_no_progress.  For a one-leg route that charged semantic debt
                    # to the destination state while worker selection queried debt from
                    # the source state, so the exact same hydrated target could never
                    # become exhausted and was selected forever.
                    completed_source = str(pathfinder_expedition_source_sig or sig)
                    pathfinder_expedition_route = tuple(pathfinder_expedition_route[1:])
                    pathfinder_expedition_continuity["expected_room"] = _state_structural_room_id(str(target_sig))
                    if not pathfinder_expedition_route:
                        completed_kind = str(pathfinder_expedition_kind or "")
                        completed_target = str(pathfinder_expedition_target or "")
                        # v396: finishing a navigation route is NOT a failed semantic
                        # goal when the authoritative VM actually arrived in the
                        # requested structural room.  v395 charged goal_no_progress
                        # here merely because navigation itself did not change the
                        # inventory/world capability generation.  That poisoned the
                        # very room we had just reached, so hydration workers could
                        # bounce among old saves instead of handing the arrived room
                        # to local puzzle/object/device service.
                        arrived_state = state_by_sig.get(target_sig) or probe
                        arrived_room_info = _static_room_for_probe(graph, arrived_state) or {}
                        arrived_room = str(
                            arrived_room_info.get("id")
                            or arrived_state.get("structural_room_id")
                            or ""
                        ).strip()
                        reached_navigation_target = bool(
                            completed_target and arrived_room and arrived_room == completed_target
                        )
                        if reached_navigation_target:
                            if completed_kind == "hydrated_specialist_validation_target":
                                graph.setdefault("analysis", {})["specialist_validation_targets_reached"] = int(
                                    graph.setdefault("analysis", {}).get("specialist_validation_targets_reached") or 0
                                ) + 1
                                print(
                                    f"[interactive_fiction] Agatha validated specialist territory "
                                    f"story={graph.get('story_id')} target={completed_target!r} "
                                    f"room={arrived_room!r} canonical_commit=True",
                                    flush=True,
                                )
                            _log_repeated_diagnostic(
                                ("semantic_target_reached", completed_kind, completed_target, arrived_room),
                                f"[interactive_fiction] pathfinder semantic target reached "
                                f"story={graph.get('story_id')} source={completed_source[:16]} "
                                f"kind={completed_kind!r} target={completed_target!r} "
                                f"room={arrived_room!r}; handing off to local service",
                                min_interval_s=60.0,
                            )
                            graph.setdefault("analysis", {})["pathfinder_navigation_targets_reached"] = int(
                                graph.setdefault("analysis", {}).get("pathfinder_navigation_targets_reached") or 0
                            ) + 1
                        elif int(pathfinder_expedition_material_generation) == int(material_progress_generation):
                            # The route completed somewhere other than its promised
                            # structural destination.  This is genuine evidence that
                            # the planned proposition was unproductive/divergent.
                            _record_pathfinder_retry(
                                completed_source, str(action), completed_kind, completed_target,
                                forced_motion_route or (str(action),), outcome="goal_no_progress",
                            )
                            debt_key = f"target|{completed_source}|{completed_kind}|{completed_target}"
                            print(
                                f"[interactive_fiction] pathfinder semantic goal completed without progress "
                                f"story={graph.get('story_id')} source={completed_source[:16]} "
                                f"kind={completed_kind!r} target={completed_target!r} "
                                f"arrived_room={arrived_room!r} "
                                f"debt={int(pathfinder_retry_history.get(debt_key, 0))}",
                                flush=True,
                            )
                            graph.setdefault("analysis", {})["pathfinder_no_progress_goal_completions"] = int(
                                graph.setdefault("analysis", {}).get("pathfinder_no_progress_goal_completions") or 0
                            ) + 1
                        pathfinder_expedition_kind = ""
                        pathfinder_expedition_target = ""
                        pathfinder_expedition_source_sig = ""
                        pathfinder_expedition_continuity["expected_room"] = ""
                else:
                    # Another canonical owner (Puzzle/Device/etc.) changed the
                    # world with a command that was not the route's next leg. The
                    # route was computed from the old state and is now stale, but
                    # the mission remains valid. Discard only execution material
                    # and let pathfinding recompute from the new canonical state.
                    pathfinder_expedition_route = ()
                    pathfinder_expedition_source_sig = ""
            if target_id not in session.get("visited_nodes", []):
                session.setdefault("visited_nodes", []).append(target_id)
            if canonical_command_commit:
                if probe.get("inventory_text"):
                    session["inventory"] = list(_inventory_names(probe))
                record_live_movement(source, state_by_sig.get(target_sig) or probe, action)
                set_live_player(target_id, state_by_sig.get(target_sig) or probe, write_now=True)
            else:
                graph.setdefault("analysis", {})["solution_historical_probe_commits_suppressed"] = int(
                    graph.setdefault("analysis", {}).get("solution_historical_probe_commits_suppressed") or 0
                ) + 1

            # Continue from where the player actually arrived.  Saved snapshots
            # remain available for branch exploration, but an unrelated old
            # frontier must not become the default next move after a successful
            # transition. attempted_keys prevents this from looping forever.
            if terminal_status != "terminal_loss" and target_sig != sig and target_sig not in queue:
                target_room_key_for_schedule = _probe_room_key(state_by_sig.get(target_sig) or probe, target_sig)
                target_capability_for_schedule = _room_service_capability_key(
                    state_by_sig.get(target_sig) or probe, target_room_key_for_schedule
                )
                target_service_key_for_schedule = f"{target_room_key_for_schedule}|{target_capability_for_schedule}"
                target_unresolved = _state_unresolved_direction_work(target_sig) if target_sig in state_by_sig else 0
                target_unvisited_structural = (
                    _state_unvisited_structural_work(target_sig) if target_sig in state_by_sig else 0
                )
                # Reaching an already-known state is not new scheduler work.
                # Do not resurrect an exact retired state or a durably exhausted
                # room/capability bucket unless it still owes geographic closure.
                should_enqueue_target = discovered or target_unresolved > 0 or target_unvisited_structural > 0 or (
                    target_sig not in retired_state_signatures
                    and target_service_key_for_schedule not in durably_exhausted_service_keys
                )
                if should_enqueue_target:
                    try:
                        fallback_queue.remove(target_sig)
                        fallback_queued.discard(target_sig)
                    except ValueError:
                        pass
                    queue.appendleft(target_sig)

            probe_inventory = {
                _normalized_object_name(name)
                for name in _inventory_names(probe)
                if _normalized_object_name(name)
            }
            new_inventory_capabilities = sorted(probe_inventory - material_inventory_seen)
            if new_inventory_capabilities:
                material_inventory_seen.update(new_inventory_capabilities)
                _register_material_progress("inventory_capability", ", ".join(new_inventory_capabilities))

            portable_capability = _portable_capability_signature(probe)
            if portable_capability not in material_capability_seen:
                material_capability_seen.add(portable_capability)
                _register_material_progress("portable_capability", portable_capability)

            # Material room discovery is structural geography, not scheduler
            # belief-state churn.  In structurally decoded stories an unresolved
            # duplicate-title state (for example a Magic Compass candidate set)
            # must not reset stagnation or claim a new room merely because its VM
            # signature/candidate set changed.  Emit the exact room ID once that
            # identity is established.
            # Keep the player-visible room label available for trace/logistics
            # bookkeeping.  Material discovery itself is keyed separately by the
            # exact structural identity below.  The v578 room-discovery refactor
            # removed the old assignment while later solve-trace code still used
            # ``target_room_name``, causing an immediate NameError on the first
            # successful move of a fresh run.
            target_room_name = _room_label(str(probe.get("observation") or ""))
            target_room_key, target_room_detail = _material_room_identity(probe)
            newly_discovered_room = bool(target_room_key) and target_room_key not in material_rooms_seen
            if newly_discovered_room:
                material_rooms_seen.add(target_room_key)
                _register_material_progress("room_discovered", target_room_detail)

            # Every authoritative state-changing result is a fresh exact runtime
            # observation.  Promote objects seen by Agatha immediately instead of
            # waiting until this state is selected again as a future source.
            _record_exact_state_objects(graph, probe)
            _update_item_ledger(graph, probe)
            _record_semantic_memory_evidence(
                graph, probe, action, "", include_observation=True
            )
            objects_found_after_probe = _found_object_ledger_keys(graph)
            newly_found_object_keys = objects_found_after_probe - objects_found_before_probe
            if newly_found_object_keys:
                # A non-navigation state change that exposes a brand-new portable
                # object is an intermediate puzzle result, not merely catalog
                # progress. Own its acquisition until the exact item is carried.
                # This closes chains such as machine -> dispensed resource ->
                # repair/use resource without story-specific nouns.
                action_head_for_result = str(action or "").casefold().split(" ", 1)[0]
                same_result_room = (
                    _room_label(str(source.get("observation") or ""))
                    == _room_label(str(probe.get("observation") or ""))
                )
                if same_result_room and action_head_for_result not in DIRECTIONS and action_head_for_result not in ACQUISITION_VERBS:
                    result_pending = _ensure_logistics(graph, probe).setdefault("pending_result_acquisitions", {})
                    ledger_items = (_ensure_logistics(graph, probe).get("items") or {})
                    for object_key in newly_found_object_keys:
                        rec = ledger_items.get(object_key)
                        if not isinstance(rec, dict) or str(rec.get("status") or "") != "found":
                            continue
                        item_name = _normalized_object_name(str(rec.get("name") or ""))
                        if not item_name:
                            continue
                        result_pending[object_key] = {
                            "name": item_name,
                            "room": _room_label(str(probe.get("observation") or "")),
                            "room_id": str(probe.get("structural_room_id") or ""),
                            "created_by_action": str(action or ""),
                            "created_from_state": str(source.get("signature") or ""),
                            "created_state": str(probe.get("signature") or ""),
                            "status": "pending",
                        }
                # The stagnation/status counter measures attempts since the last
                # material discovery, not only the last room.  A newly discovered
                # object is real frontier progress and resets it exactly like a
                # newly discovered room.
                last_room_discovery_attempt = len(attempted_keys)
                graph.setdefault("analysis", {})["attempts_since_last_room"] = 0
                session["events"].append({
                    "sequence": sequence,
                    "type": "object_discovery_attempt_counter_reset",
                    "new_objects": len(newly_found_object_keys),
                    "objects_found": len(objects_found_after_probe),
                    "attempt": len(attempted_keys),
                })
                sequence += 1
            logistics = _ensure_logistics(graph, probe)
            carried_after_result = _inventory_names(probe)
            for pending in (logistics.get("pending_result_acquisitions") or {}).values():
                if not isinstance(pending, dict) or str(pending.get("status") or "pending") != "pending":
                    continue
                pending_name = _normalized_object_name(str(pending.get("name") or ""))
                if pending_name and any(_name_matches(pending_name, carried) for carried in carried_after_result):
                    pending["status"] = "acquired"
                    pending["acquired_state"] = str(probe.get("signature") or "")
                    pending["acquired_by_action"] = str(action or "")
                    _register_material_progress("puzzle_chain_result_acquired", pending_name)
            _update_dependency_progress_after_state_change(graph, source, probe, action, response)

            # Record concept-neutral consequences for new semantic modules. This
            # is additive bookkeeping only: the legacy scheduler/frontier remains
            # authoritative. A Plant or Character interaction that demonstrably
            # changes world/inventory state is now remembered as stateful revisit
            # evidence for future capability generations.
            semantic_events = interaction_consequences(source, probe)

            source_room_for_hypothesis = _static_room_for_probe(graph, source) or {}
            hypothesis_matches = record_clue_hypothesis_result(
                graph,
                action=action,
                response=response,
                source_state=str(source.get("signature") or ""),
                target_state=str(probe.get("signature") or ""),
                consequences=semantic_events,
                room_changed=(
                    _room_label(str(source.get("observation") or ""))
                    != _room_label(str(probe.get("observation") or ""))
                ),
                source_room_id=str(source_room_for_hypothesis.get("id") or source.get("structural_room_id") or ""),
            )
            if hypothesis_matches and semantic_events:
                for hypothesis_id in hypothesis_matches:
                    _register_material_progress("clue_hypothesis_progress", hypothesis_id)

            source_room_info_for_trace = _static_room_for_probe(graph, source) or {}
            target_room_info_for_trace = _static_room_for_probe(graph, probe) or {}
            new_room_trace = [target_room_name] if newly_discovered_room else []
            new_object_trace = sorted(newly_found_object_keys)
            record_solve_trace(
                graph,
                source_room_id=str(source_room_info_for_trace.get("id") or source.get("structural_room_id") or ""),
                source_room=_room_label(str(source.get("observation") or "")),
                target_room_id=str(target_room_info_for_trace.get("id") or probe.get("structural_room_id") or ""),
                target_room=target_room_name,
                action=action,
                response=response,
                source_state=str(source.get("signature") or ""),
                target_state=str(probe.get("signature") or ""),
                inventory_before=_inventory_names(source),
                inventory_after=_inventory_names(probe),
                consequences=semantic_events,
                new_rooms=new_room_trace,
                new_objects=new_object_trace,
            )

            # Successful portal manipulation is a persistent capability fact.
            # Keep one fact per exact room/action and treat first proof as
            # material progress so parked boundary states are reconsidered.
            action_head = str(action or "").casefold().split(" ", 1)[0]
            if action_head in OPEN_UNLOCK_VERBS and ("target_or_world_state_changed" in semantic_events or "player_location_changed" in semantic_events):
                portal_key = _persistent_portal_fact_key(graph, source, action)
                if portal_key:
                    facts = graph.setdefault("analysis", {}).setdefault("persistent_portal_facts", {})
                    if portal_key not in facts:
                        facts[portal_key] = {
                            "room": str((_static_room_for_probe(graph, source) or {}).get("id") or ""),
                            "action": action,
                            "first_state": str(probe.get("signature") or ""),
                            "events": sorted(semantic_events),
                        }
                        _register_material_progress("portal_state_changed", portal_key)

            # Global *world-phase* progression can rewrite the reachable graph,
            # but an ordinary score increase usually cannot.  Earlier code treated
            # every treasure/score increment as permission to reopen all bounded
            # negative structural evidence.  That defeated runtime_unconfirmed:
            # an impossible compiled edge could be retired after the direct-probe
            # limit, reopened by the next treasure, retired again, and accumulate
            # scores of identical attempts over a run.  Preserve score changes as
            # material progress, but only explicit phase-transition prose may
            # reactivate negative structural topology.
            phase_changed, phase_reason = _world_phase_transition(source, probe, response)
            if phase_changed:
                phase_seen = graph.setdefault("analysis", {}).setdefault("world_phase_evidence", [])
                phase_key = phase_reason
                if phase_key not in phase_seen:
                    phase_seen.append(phase_key)
                    score_only_progress = str(phase_reason or "").startswith("score:")
                    reopened = 0 if score_only_progress else _reactivate_phase_sensitive_structural_edges(graph, phase_reason)
                    _register_material_progress("world_phase_changed", f"{phase_reason};reopened={reopened}")
                    session["events"].append({
                        "sequence": sequence,
                        "type": "world_phase_structural_reactivation" if reopened else "world_phase_progress",
                        "reason": phase_reason,
                        "reopened": reopened,
                    })
                    sequence += 1

            # Break refill -> waste -> refill loops generically.  If a liquid
            # application changed only inventory (typically by emptying a
            # vessel), with no room/world or score change, remember that exact
            # application as ineffective for the unchanged target/world state.
            # Plant targets are exempt because repeated watering is explicitly
            # useful semantic behavior.
            if (
                semantic_events == {"inventory_changed"}
                and _probe_score(source) == _probe_score(probe)
                and _record_ineffective_fluid_application(graph, source, action, response)
            ):
                session["events"].append({
                    "sequence": sequence,
                    "type": "ineffective_fluid_application_learned",
                    "from": source_id,
                    "action": action,
                    "reason": "inventory_changed_without_world_or_score_change",
                })
                sequence += 1

            # A successful transfer into a carried vessel upgrades environmental
            # Liquid evidence into a proven Fluid capability.  This is deliberately
            # evidence-based: merely seeing water/oil does not claim portability.
            # The exact container/resource pair is retained so refill/use/refill
            # cycles remain distinct scheduler states rather than a one-shot flag.
            if "inventory_changed" in semantic_events:
                transfer_match = re.match(
                    FLUID_CONTAINER_TRANSFER_PATTERN,
                    action, flags=re.IGNORECASE,
                )
                if transfer_match:
                    groups = [_normalized_object_name(v or "") for v in transfer_match.groups()]
                    container_name = resource_name = ""
                    if groups[0] and groups[1]:       # fill CONTAINER with RESOURCE
                        container_name, resource_name = groups[0], groups[1]
                    elif groups[2] and groups[3]:     # put RESOURCE in CONTAINER
                        resource_name, container_name = groups[2], groups[3]
                    elif groups[4] and groups[5]:     # pour RESOURCE into CONTAINER
                        resource_name, container_name = groups[4], groups[5]
                    elif groups[6] and groups[7]:     # take RESOURCE in CONTAINER
                        resource_name, container_name = groups[6], groups[7]
                    elif groups[8] and groups[9]:     # get RESOURCE in CONTAINER
                        resource_name, container_name = groups[8], groups[9]
                    if container_name and resource_name and (
                        is_vessel_text(container_name) or is_liquid_text(resource_name)
                    ):
                        capability = fluid_capability(resource_name, container_name)
                        capabilities = graph.setdefault("analysis", {}).setdefault("fluid_capabilities", [])
                        if not any(
                            _name_matches(str(old.get("resource") or ""), resource_name)
                            and _name_matches(str(old.get("container") or ""), container_name)
                            for old in capabilities
                        ):
                            capability["first_action"] = action
                            capability["first_state"] = str(probe.get("signature") or "")
                            capabilities.append(capability)

            target_match = re.match(STATEFUL_ACTOR_TARGET_PATTERN, action, flags=re.IGNORECASE)
            if target_match and semantic_events - {"nothing_changed"}:
                target_text = _normalized_object_name(target_match.group(1))
                stateful_actor_rooms = graph.setdefault("analysis", {}).setdefault("stateful_actor_rooms", {})
                for visible_node in _visible_structural_objects(graph, source):
                    visible_name = _normalized_object_name(str(visible_node.get("name") or ""))
                    role = str(visible_node.get("semantic_role") or "")
                    if role in ACTOR_ROLES and visible_name and (
                        _name_matches(visible_name, target_text) or _name_matches(target_text, visible_name)
                    ):
                        actor_id = str(visible_node.get("id") or visible_name)
                        source_room = str(( _static_room_for_probe(graph, source) or {}).get("id") or _room_label(str(source.get("observation") or "")))
                        rec = stateful_actor_rooms.setdefault(actor_id, {"role": role, "name": visible_name, "rooms": [], "events": []})
                        if source_room and source_room not in rec["rooms"]:
                            rec["rooms"].append(source_room)
                        rec["events"] = sorted(set([*rec.get("events", []), *semantic_events]))
                        rec["last_action"] = action
                        rec["stateful"] = True
                        break
            if canonical_command_commit and re.match(ACQUISITION_COMMAND_PATTERN, action, flags=re.IGNORECASE):
                _record_acquisition_evidence(
                    graph, source, action, response, target_probe=probe,
                    outcome="state_changed_not_acquired",
                )

            _advance_room_object_test_after_success(logistics, action, response)

            learned_inventory_alias = _learn_successful_acquisition_inventory_alias(
                logistics, source, probe, action
            )
            if learned_inventory_alias:
                acquisition_match_success = re.match(ACQUISITION_COMMAND_PATTERN, action, flags=re.IGNORECASE)
                if acquisition_match_success:
                    session["events"].append({
                        "sequence": sequence,
                        "type": "acquisition_inventory_alias_learned",
                        "from": source_id,
                        "attempted": _acquisition_target_name(acquisition_match_success.group(1)),
                        "accepted": learned_inventory_alias,
                    })
                    sequence += 1

            action_lower = action.casefold().strip()

            # Learn involuntary inventory loss from authoritative before/after
            # state.  If an item disappears without the submitted command
            # deliberately transferring/consuming it, keep a recovery obligation
            # instead of silently accepting the loss.  This is generic adversarial
            # inventory reasoning: theft, confiscation, teleportation, etc. all
            # begin as the same observed unexplained-loss event.
            unexpected_losses = unexpected_inventory_losses(
                _inventory_names(source), _inventory_names(probe), action
            )
            if unexpected_losses:
                loss_events = graph.setdefault("analysis", {}).setdefault("inventory_loss_events", [])
                source_room_for_loss = _static_room_for_probe(graph, source) or {}
                source_room_id_for_loss = str(source_room_for_loss.get("id") or source.get("structural_room_id") or "")
                visible_loss_actors = [
                    _normalized_object_name(str(node.get("name") or ""))
                    for node in _visible_structural_objects(graph, source)
                    if (str(node.get("semantic_role") or "") == "character" or is_character_text(str(node.get("name") or "")))
                ]
                event = {
                    "action": action,
                    "room_id": source_room_id_for_loss,
                    "state_before": str(source.get("signature") or ""),
                    "state_after": str(probe.get("signature") or ""),
                    "items": list(unexpected_losses),
                    "visible_characters": [v for v in visible_loss_actors if v],
                    "response": str(response or "")[-600:],
                }
                loss_events.append(event)
                del loss_events[:-128]
                for lost_name in unexpected_losses:
                    for rec in logistics.get("items", {}).values():
                        if _name_matches(str(rec.get("name") or ""), lost_name):
                            rec["status"] = "lost"
                            rec["location"] = "unknown"
                            rec["cache_id"] = None
                            rec["container"] = None
                            rec["recovery_obligation"] = True
                            rec["loss_room_id"] = source_room_id_for_loss
                            rec["loss_action"] = action
                            rec["loss_visible_characters"] = [v for v in visible_loss_actors if v]
                            break
                _register_material_progress(
                    "unexpected_inventory_loss",
                    ",".join(unexpected_losses),
                )

            # Learn stateful character relationships only from observed change.
            # FEED/FREE/CAPTURE attempts that do nothing create no relationship.
            rel_effect = relationship_effect(
                action,
                world_changed="target_or_world_state_changed" in semantic_events,
                inventory_changed="inventory_changed" in semantic_events,
            )
            if rel_effect:
                actor_name, learned_state = rel_effect
                # Parser grammars such as ``FEED <actor> <item>`` are ambiguous
                # without noun boundaries. Resolve the learned relationship to
                # the longest visible character name present in the command.
                visible_relation_actors = sorted(
                    [
                        _normalized_object_name(str(node.get("name") or ""))
                        for node in _visible_structural_objects(graph, source)
                        if (str(node.get("semantic_role") or "") == "character" or is_character_text(str(node.get("name") or "")))
                    ],
                    key=len, reverse=True,
                )
                action_name_text = _normalized_object_name(action)
                actor_name = next(
                    (name for name in visible_relation_actors if name and name.casefold() in action_name_text.casefold()),
                    actor_name,
                )
                relationships = graph.setdefault("analysis", {}).setdefault("character_relationships", {})
                rel_key = actor_name.casefold()
                old = relationships.get(rel_key) or {}
                if relationship_priority(learned_state) >= relationship_priority(str(old.get("state") or "")):
                    relationships[rel_key] = {
                        **old,
                        "name": actor_name,
                        "state": learned_state,
                        "last_action": action,
                        "last_state": str(probe.get("signature") or ""),
                        "last_room_id": str((_static_room_for_probe(graph, probe) or {}).get("id") or probe.get("structural_room_id") or ""),
                    }
                    _register_material_progress("character_relationship", f"{actor_name}:{learned_state}")

            # If a relationship-bearing character is present before and after a
            # player relocation, that is direct evidence that the actor can move
            # with the player. Promote it to a companion capability.
            if "player_location_changed" in semantic_events:
                relationships = graph.setdefault("analysis", {}).setdefault("character_relationships", {})
                source_actor_names = [
                    _normalized_object_name(str(node.get("name") or ""))
                    for node in _visible_structural_objects(graph, source)
                    if (str(node.get("semantic_role") or "") == "character" or is_character_text(str(node.get("name") or "")))
                ]
                target_actor_names = [
                    _normalized_object_name(str(node.get("name") or ""))
                    for node in _visible_structural_objects(graph, probe)
                    if (str(node.get("semantic_role") or "") == "character" or is_character_text(str(node.get("name") or "")))
                ]
                for rel in relationships.values():
                    if not isinstance(rel, dict) or relationship_priority(str(rel.get("state") or "")) <= 0:
                        continue
                    name = _normalized_object_name(str(rel.get("name") or ""))
                    if (
                        name
                        and any(_name_matches(name, seen) for seen in source_actor_names)
                        and any(_name_matches(name, seen) for seen in target_actor_names)
                    ):
                        if relationship_priority("companion") > relationship_priority(str(rel.get("state") or "")):
                            rel["state"] = "companion"
                            rel["companion_evidence_action"] = action
                            rel["last_state"] = str(probe.get("signature") or "")
                            _register_material_progress("character_companion", name)

            # Successful directed object-on-object actions become causal evidence.
            # Store semantic roles as well as names so the affordance can later be
            # tried with equivalent resources/targets, rather than hardcoding a
            # specific story object pair. Inventory-only transfers are excluded:
            # causal capability requires world/location change.
            directed = directed_interaction(action)
            if directed and (
                "target_or_world_state_changed" in semantic_events
                or "player_location_changed" in semantic_events
            ):
                source_name = _normalized_object_name(str(directed.get("source") or ""))
                target_name = _normalized_object_name(str(directed.get("target") or ""))
                source_role = _object_role_for_name(graph, source_name) if source_name else "object"
                target_role = _object_role_for_name(graph, target_name) if target_name else "object"
                causal = graph.setdefault("analysis", {}).setdefault("causal_interactions", [])
                key = (str(directed.get("verb") or ""), source_role, target_role)
                existing = next((row for row in causal if (str(row.get("verb") or ""), str(row.get("source_role") or ""), str(row.get("target_role") or "")) == key), None)
                if existing is None:
                    existing = {
                        "verb": str(directed.get("verb") or ""),
                        "source_role": source_role,
                        "target_role": target_role,
                        "examples": [],
                        "successes": 0,
                    }
                    causal.append(existing)
                existing["successes"] = int(existing.get("successes") or 0) + 1
                example = {"source": source_name, "target": target_name, "command": action}
                examples = existing.setdefault("examples", [])
                if example not in examples:
                    examples.append(example)
                    del examples[:-12]
                _register_material_progress(
                    "causal_interaction_learned",
                    f"{directed.get('verb')}:{source_role}->{target_role}",
                )

            # A connection-discovery objective is satisfied by authoritative
            # evidence that Agatha actually left its source room.  The destination
            # may remain structurally unidentified (for example an all-alike maze);
            # that identity debt is separate from discovering that the connection
            # works.  Preserve this proof for catalog regeneration so the source
            # frontier cannot drag Agatha back to re-solve an already traversed edge.
            solve_now = (graph.get("analysis") or {}).get("solve_phase") or {}
            if (
                "player_location_changed" in semantic_events
                and str(solve_now.get("objective_type") or "").casefold() == "connection"
            ):
                source_room_for_connection = _static_room_for_probe(graph, source) or {}
                source_room_id_for_connection = str(
                    source_room_for_connection.get("id") or source.get("structural_room_id") or ""
                ).strip()
                objective_action_for_connection = str(solve_now.get("objective_action") or "").casefold().strip()
                if source_room_id_for_connection and objective_action_for_connection:
                    proofs = graph.setdefault("analysis", {}).setdefault("runtime_connection_discovery_proofs", [])
                    proof_key = (source_room_id_for_connection, objective_action_for_connection)
                    if not any(
                        (str(row.get("source_room_id") or ""), str(row.get("objective_action") or "").casefold()) == proof_key
                        for row in proofs if isinstance(row, dict)
                    ):
                        proofs.append({
                            "source_room_id": source_room_id_for_connection,
                            "objective_action": objective_action_for_connection,
                            "executed_action": str(action),
                            "source_state_id": str(source_id),
                            "target_state_id": str(target_id),
                            "target_label": _room_label(str(probe.get("observation") or "")),
                            "target_structural_room_id": str(probe.get("structural_room_id") or ""),
                            "basis": "authoritative_location_change",
                        })
                        _register_material_progress(
                            "connection_discovery_proven",
                            f"{source_room_id_for_connection}:{objective_action_for_connection}",
                        )

            if action_lower == "score":
                scoring = graph.setdefault("analysis", {}).setdefault("scoring", {})
                scoring["score_probe_completed"] = True
                current_score = _probe_score(probe)
                maximum_score = _probe_score_max(probe)
                if current_score is not None:
                    scoring["current_score"] = int(current_score)
                if maximum_score is not None:
                    scoring["maximum_score"] = int(maximum_score)
                    scoring["completion_objective"] = f"score:{int(maximum_score)}/{int(maximum_score)}"
                scoring["score_probe_response"] = str(response or "")[-1000:]
                _register_material_progress(
                    "score_objective_observed",
                    f"current={current_score};maximum={maximum_score}",
                )

            # Generic treasure scoring/deposit learning.  A score increase caused
            # by DROP/PUT/INSERT establishes a scoring destination and fulfills
            # that treasure's current score obligation.  A later negative delta
            # caused by TAKE/GET reopens it.  This models CCA-style room deposits
            # and Zork-style container deposits without naming either story.
            before_action_score = _probe_score(source)
            after_action_score = _probe_score(probe)
            score_delta = (
                after_action_score - before_action_score
                if before_action_score is not None and after_action_score is not None
                else None
            )
            scoring = graph.setdefault("analysis", {}).setdefault("scoring", {})
            if after_action_score is not None:
                scoring["current_score"] = int(after_action_score)
                scoring["best_score"] = max(
                    int(scoring.get("best_score") or after_action_score),
                    int(after_action_score),
                )
            disclosed_maximum_score = _probe_score_max(probe)
            if disclosed_maximum_score is not None:
                scoring["maximum_score"] = int(disclosed_maximum_score)
                scoring["completion_objective"] = (
                    f"score:{int(disclosed_maximum_score)}/{int(disclosed_maximum_score)}"
                )
            score_transfer = re.match(
                SCORE_TRANSFER_ACTION_PATTERN,
                action, flags=re.IGNORECASE,
            )
            if score_transfer and score_delta:
                score_verb = score_transfer.group(1).casefold()
                score_item = _normalized_object_name(score_transfer.group(2) or "")
                score_container = _normalized_object_name(score_transfer.group(3) or "")
                matched_rec = next((
                    rec for rec in logistics.get("items", {}).values()
                    if _name_matches(str(rec.get("name") or ""), score_item)
                ), None)
                value_is_treasure = bool(
                    is_currency_text(score_item)
                    or is_treasure_text(score_item)
                    or _object_role_for_name(graph, score_item) in {"currency", "treasure"}
                    or str((matched_rec or {}).get("semantic_role") or "").casefold() in {"currency", "treasure"}
                    or bool((matched_rec or {}).get("treasure"))
                )
                if matched_rec is not None and value_is_treasure:
                    # Currency is a Treasure capability for score/completion
                    # reasoning even when its presentation role stays Currency.
                    matched_rec["treasure"] = True
                    if score_delta > 0 and score_verb in DROP_DEPOSIT_VERBS:
                        matched_rec["score_obligation"] = "fulfilled"
                        matched_rec["score_deposited"] = True
                        matched_rec["score_deposit_gain"] = int(score_delta)
                        matched_rec["score_destination_room"] = target_room_name
                        matched_rec["score_destination_container"] = score_container or None
                        scoring = graph.setdefault("analysis", {}).setdefault("scoring", {})
                        destinations = scoring.setdefault("destinations", [])
                        destination = {
                            "room": target_room_name,
                            "container": score_container or "",
                            "action": score_verb,
                        }
                        if destination not in destinations:
                            destinations.append(destination)
                        scoring["last_positive_delta"] = int(score_delta)
                        scoring["last_score"] = int(after_action_score)
                        _register_material_progress(
                            "treasure_score_deposit",
                            f"{score_item}:{score_delta:+d}@{target_room_name}:{score_container}",
                        )
                    elif score_delta < 0 and score_verb in TAKE_GET_VERBS:
                        matched_rec["score_obligation"] = "unresolved"
                        matched_rec["score_deposited"] = False
                        matched_rec["score_withdrawal_loss"] = int(-score_delta)

            if action_lower.startswith(TAKE_COMMAND_PREFIXES):
                taken_name = _normalized_object_name(action.split(" ", 1)[1] if " " in action else "")
                before_score = _probe_score(source)
                after_score = _probe_score(probe)
                if before_score is not None and after_score is not None and after_score > before_score:
                    for rec in logistics.get("items", {}).values():
                        if _name_matches(str(rec.get("name") or ""), taken_name):
                            rec["treasure"] = True
                            rec["score_gain_on_take"] = after_score - before_score
                            rec.setdefault("score_obligation", "unresolved")
                            break

            # Any previously lost object that is once again present in exact
            # authoritative inventory has satisfied its recovery obligation.
            current_inventory_names = _inventory_names(probe)
            for rec in logistics.get("items", {}).values():
                if not isinstance(rec, dict) or not bool(rec.get("recovery_obligation")):
                    continue
                rec_name = _normalized_object_name(str(rec.get("name") or ""))
                if rec_name and any(_name_matches(rec_name, held) for held in current_inventory_names):
                    rec["recovery_obligation"] = False
                    rec["recovered_state"] = str(probe.get("signature") or "")
                    rec["status"] = "inventory"
                    rec["location"] = "inventory"
                    _register_material_progress("inventory_item_recovered", rec_name)

            source_room_name = _room_label(str(source.get("observation") or ""))
            _remember_proven_room_transition(
                graph, source, probe, action=action, source_state_id=source_id, target_state_id=target_id
            )
            structural_edge = _structural_edge_for_probe_action(graph, source, action)
            if structural_edge is not None:
                if structural_edge.get("type") == "structural_dynamic_exit":
                    promoted_edge, topology_changed = _resolve_dynamic_structural_exit(
                        graph, source, action, probe, response=response
                    )
                    if promoted_edge is not None:
                        _mark_structural_edge_attempt(
                            graph, structural_edge, action, status="verified", response=response, target_probe=probe
                        )
                        _mark_structural_edge_attempt(
                            graph, promoted_edge, action, status="verified", response=response, target_probe=probe
                        )
                        session["events"].append({
                            "sequence": sequence,
                            "type": "dynamic_exit_resolved",
                            "from": str(promoted_edge.get("from") or ""),
                            "to": str(promoted_edge.get("to") or ""),
                            "action": str(promoted_edge.get("action") or action),
                            "routine_address": structural_edge.get("routine_address"),
                        })
                        if topology_changed:
                            refresh_canonical_graphviz_base("dynamic_exit_resolved")
                            _register_material_progress(
                                "dynamic_exit_resolved",
                                f"{promoted_edge.get('from')}->{promoted_edge.get('to')}:{promoted_edge.get('action') or action}",
                            )
                    else:
                        # The transition succeeded, but duplicate player-visible
                        # room text may not identify the destination object yet.
                        # Keep the routine-backed edge pending instead of treating
                        # it as divergent.  Subsequent ordinary movement from that
                        # exact saved state reconciles it against the structural
                        # map and promotes the learned destination automatically.
                        _remember_pending_dynamic_structural_exit(
                            graph, structural_edge, source, probe, action=action, response=response
                        )
                        _mark_structural_edge_attempt(
                            graph, structural_edge, action, status="pending_runtime_destination", response=response, target_probe=probe
                        )
                else:
                    expected_target = str(structural_edge.get("to") or "")
                    actual_target_room = _static_room_for_probe(graph, probe)
                    actual_target = str((actual_target_room or {}).get("id") or "")
                    exit_status = "verified" if actual_target and actual_target == expected_target else "state_dependent_or_divergent"
                    _mark_structural_edge_attempt(
                        graph, structural_edge, action, status=exit_status, response=response, target_probe=probe
                    )
            if action.casefold().startswith("drop "):
                active_cache = _cache_for_room(logistics, target_room_name)
                dropped = _normalized_object_name(action[5:])
                for rec in logistics.get("items", {}).values():
                    if _name_matches(str(rec.get("name") or ""), dropped):
                        was_container = any(_name_matches(str(child.get("container") or ""), dropped)
                                            for child in logistics.get("items", {}).values()
                                            if child.get("status") == "contained")
                        if active_cache:
                            rec.update({"status": "cache", "location": target_room_name, "cache_id": active_cache.get("cache_id"), "container": None})
                        else:
                            rec.update({"status": "found", "location": target_room_name, "cache_id": None, "container": None})
                        if was_container:
                            for child in logistics.get("items", {}).values():
                                if child.get("status") == "contained" and _name_matches(str(child.get("container") or ""), dropped):
                                    child["location"] = target_room_name
                                    child["cache_id"] = active_cache.get("cache_id") if active_cache else None
                        pending_pkg = logistics.get("pending_package_room_test")
                        if isinstance(pending_pkg, dict) and str(pending_pkg.get("stage") or "") == "loaded" and _name_matches(
                            str(pending_pkg.get("container") or ""), dropped
                        ):
                            pending_pkg["stage"] = "dropped"
                        logistics["capacity_blocked"] = False
                        break
            if action.casefold().startswith("eat "):
                eaten = _normalized_object_name(action[4:])
                for rec in logistics.get("items", {}).values():
                    if _name_matches(str(rec.get("name") or ""), eaten):
                        rec.update({"status": "consumed", "location": "consumed", "cache_id": None, "container": None})
                        break
            pending_restore = logistics.get("pending_containment_restore")
            if isinstance(pending_restore, dict):
                parts = _containment_restore_action_parts(action)
                pending_obj = _normalized_object_name(str(pending_restore.get("object") or ""))
                pending_container = _normalized_object_name(str(pending_restore.get("container") or ""))
                if parts and _name_matches(parts[0], pending_obj) and (
                    not parts[1] or _name_matches(parts[1], pending_container)
                ):
                    # This command changed interpreter state, so restoration
                    # succeeded. Re-expose the object at top-level inventory.
                    for rec in logistics.get("items", {}).values():
                        if _name_matches(str(rec.get("name") or ""), pending_obj):
                            rec.update({
                                "status": "inventory",
                                "location": "inventory",
                                "container": None,
                                "cache_id": None,
                            })
                            break
                    logistics["pending_containment_restore"] = None

            pending_pkg = logistics.get("pending_package_room_test")
            if isinstance(pending_pkg, dict):
                pkg_container = _normalized_object_name(str(pending_pkg.get("container") or ""))
                pkg_object = _normalized_object_name(str(pending_pkg.get("object") or ""))
                pkg_stage = str(pending_pkg.get("stage") or "")
                action_norm = re.sub(r"\s+", " ", action).casefold().strip()
                if pkg_stage == "dropped" and action_norm in {
                    f"take {pkg_container}".casefold(),
                    f"get {pkg_container}".casefold(),
                }:
                    pending_pkg["stage"] = "retrieved"
                elif pkg_stage == "retrieved":
                    parts = _containment_restore_action_parts(action)
                    if parts and _name_matches(parts[0], pkg_object) and (
                        not parts[1] or _name_matches(parts[1], pkg_container)
                    ):
                        for rec in logistics.get("items", {}).values():
                            if _name_matches(str(rec.get("name") or ""), pkg_object):
                                rec.update({
                                    "status": "inventory",
                                    "location": "inventory",
                                    "container": None,
                                    "cache_id": None,
                                })
                                break
                        key = str(pending_pkg.get("key") or "")
                        if key:
                            logistics.setdefault("package_room_tests", {}).setdefault(key, {})["status"] = "completed"
                        logistics["pending_package_room_test"] = None

            if action.casefold().startswith(INSERT_COMMAND_PREFIXES) and " in " in action.casefold():
                m = re.match(CONTAINMENT_INSERT_COMMAND_PATTERN, action, flags=re.IGNORECASE)
                if m:
                    packed_item = _normalized_object_name(m.group(1)); container_name = _normalized_object_name(m.group(2))
                    for rec in logistics.get("items", {}).values():
                        if _name_matches(str(rec.get("name") or ""), packed_item):
                            rec.update({"status": "contained", "location": "inventory", "container": container_name})
                            _record_containment_success(logistics, packed_item, container_name)
                            if compatibility_probe:
                                logistics["pending_containment_restore"] = {
                                    "object": packed_item,
                                    "container": container_name,
                                    "reason": "compatibility_probe",
                                }
                            elif not logistics.get("capacity_blocked"):
                                fit = any(
                                    str(combo.get("status") or "") == "fits"
                                    and _name_matches(str(combo.get("object") or ""), packed_item)
                                    and _name_matches(str(combo.get("container") or ""), container_name)
                                    for combo in logistics.get("successful_containment_combinations", [])
                                )
                                if fit:
                                    room_for_test = target_room_name
                                    test_key = _package_room_test_key(room_for_test, packed_item, container_name)
                                    if str((logistics.get("package_room_tests", {}).get(test_key) or {}).get("status") or "") not in {"in_progress", "completed"}:
                                        logistics.setdefault("package_room_tests", {})[test_key] = {
                                            "room": room_for_test,
                                            "object": packed_item,
                                            "container": container_name,
                                            "status": "in_progress",
                                        }
                                        logistics["pending_package_room_test"] = {
                                            "key": test_key,
                                            "room": room_for_test,
                                            "object": packed_item,
                                            "container": container_name,
                                            "stage": "loaded",
                                        }
                            logistics["capacity_blocked"] = False
                            break
            success_response = _capture_success_response(runtime, source, action, probe)
            session["last_command"] = action
            session["last_response"] = success_response
            _record_successful_command(output_dir, graph, session, action=action, response=success_response, source_room=source_room_name, target_room=target_room_name, sequence=sequence)
            if human_solution_action:
                completing_rows = [
                    row for row in human_solution_action_rows
                    if bool(row.get("completes_step", True))
                    and str(row.get("action") or "").strip().casefold() == action.strip().casefold()
                ]
                if completing_rows:
                    _complete_solution_action(action, completing_rows)
                    session["events"].append({
                        "sequence": sequence,
                        "type": "solution_step_completed",
                        "from": source_id,
                        "action": action,
                        "room": source_room_name,
                        "solution_id": str(completing_rows[0].get("solution_id") or ""),
                        "step_id": str(completing_rows[0].get("step_id") or ""),
                    })
                    graph.setdefault("analysis", {})["story_solution_steps_completed_by_executor"] = int(
                        graph.setdefault("analysis", {}).get("story_solution_steps_completed_by_executor") or 0
                    ) + 1
                else:
                    session["events"].append({
                        "sequence": sequence,
                        "type": "solution_route_progress",
                        "from": source_id,
                        "action": action,
                        "room": source_room_name,
                    })

            key = (source_id, target_id, action)
            if key not in transition_keys:
                transition_keys.add(key)
                graph["edges"].append({
                    "from": source_id,
                    "to": target_id,
                    "type": "transition",
                    "action": action,
                    "response": success_response[:1000],
                })

            if discovered and render_frames:
                current_room_ids = _semantic_room_ids_for_session(graph, session)
                if not current_room_ids.issubset(rendered_room_ids):
                    # Mark the newly visible room immediately, but do not render
                    # a full traversal frame here.  On the mature graph that
                    # synchronous dashboard build costs ~9-10 seconds, and the
                    # old code then immediately paid for a second full checkpoint
                    # render.  Live status/movement continues on the 2s heartbeat;
                    # the next normal major/final render coalesces all discoveries.
                    rendered_room_ids = current_room_ids

                    # A new room resets the stall counter, but it must not
                    # disable canonical guidance when the static graph still has
                    # a found/unfound boundary.  Re-evaluate immediately so the
                    # crawler continues through the newly opened gray region
                    # instead of spending another full FAST tranche elsewhere.
                    last_room_discovery_attempt = len(attempted_keys)
                    observed_after_room = _observed_static_room_ids(graph)
                    boundary_after_room = bool(_canonical_boundary_edges(graph, observed_after_room))
                    graph.setdefault("analysis", {})["canonical_boundary_priority_active"] = boundary_after_room
                    if destination_planner_active and not boundary_after_room:
                        destination_planner_active = False
                        graph.setdefault("analysis", {})["destination_planner_active"] = False
                        graph["analysis"]["traversal_mode"] = "fast"
                        graph["analysis"]["current_exploration_destination"] = None
                        session["events"].append({
                            "sequence": sequence,
                            "type": "traversal_mode_changed",
                            "mode": "fast",
                            "reason": "canonical_boundary_exhausted",
                            "attempts_since_last_room": 0,
                        })
                        sequence += 1
                    elif boundary_after_room:
                        destination_planner_active = True
                        graph.setdefault("analysis", {})["destination_planner_active"] = True
                        graph["analysis"]["traversal_mode"] = "pathfinder"
                    graph["analysis"]["attempts_since_last_room"] = 0

                    # Runtime room discovery is also the earliest trustworthy
                    # structural-correlation boundary for original Infocom v3
                    # stories.  Those story files do not expose Inform's Room /
                    # CompassDirection class conventions, so a fresh run begins
                    # with zero statically classified rooms even though the raw
                    # object table is complete.  Feed the newly observed room and
                    # transition evidence back into the compiled object graph now,
                    # not only after traversal returns.  Specialists and the
                    # pathfinder can therefore acquire stable object:<n> room IDs
                    # during the same live run instead of operating with room=''.
                    enrich_zstructure_from_traversal(graph)
                    if int((graph.get("analysis") or {}).get("structural_room_count") or 0) > 0:
                        _infer_static_z_semantics(graph)

                    progress("room_discovered", force=True)
                    # A newly discovered room becomes authoritative only at the
                    # checkpoint boundary.  That boundary is also the graph/map
                    # synchronization point: stop gameplay, recompute canonical
                    # Graphviz geometry from the newly committed graph, then run
                    # the full checkpoint so semantic views, dungeon map, SVG,
                    # GLTF, HTML, canonical JSON, and session JSON all describe
                    # the same room-discovery generation before traversal resumes.
                    refresh_canonical_graphviz_base("room_discovered", publish_svg=False)
                    checkpoint("room_discovered")

            if terminal_status == "game_completed":
                game_completed = True
                session["completion_node"] = target_id
                session["events"].append({
                    "sequence": sequence,
                    "type": "game_completed",
                    "node": target_id,
                    "action": action,
                    "path": path + [action],
                })
            sequence += 1
            return "new" if discovered else "none"

        # DURABLE RUNTIME-OWNER EXECUTION.
        #
        # Boss, Puzzle, and Pathfinding ownership is a control decision, not a
        # ranking hint. Already-issued work owns the parser first, then Boss and
        # Puzzle. Canonical room-entry acquisition is allowed to run before a new
        # Pathfinding departure so discovered/required Devices are not abandoned
        # at the very room that supplied them. The remaining legacy candidate and
        # dependency machinery may discover future work, but it cannot interpose
        # a different parser command ahead of an owned turn.
        if not solve_execution_lock and (
            inflight_resume_action
            or boss_prime_action
            or puzzle_prime_action
            or (character_prime_action and not forced_acquisition_actions)
        ):
            if inflight_resume_action:
                owned_action = str(inflight_resume_action).strip()
                owned_kind = "inflight"
            elif boss_prime_action:
                owned_action = str(boss_prime_action).strip()
                owned_kind = "boss"
            elif puzzle_prime_action:
                owned_action = str(puzzle_prime_action).strip()
                owned_kind = "puzzle"
            else:
                owned_action = str(character_prime_action).strip()
                owned_kind = "pathfinding"
            if owned_action:
                print(
                    f"[interactive_fiction] canonical owner VM submit "
                    f"story={graph.get('story_id')} owner={owned_kind!r} "
                    f"state={str(sig)[:16]!r} room={str(source.get('structural_room_id') or '')!r} "
                    f"action={owned_action!r}",
                    flush=True,
                )
                owned_prepared = None
                if owned_kind == "inflight":
                    owned_prepared = gameplay_probe_jobs.get((source_id, owned_action))
                    if owned_prepared is not None and not owned_prepared[0].done():
                        try:
                            owned_prepared[0].result(timeout=0.05)
                        except concurrent.futures.TimeoutError:
                            pass
                owned_result = probe_action(
                    owned_action,
                    force_navigation_replay=(owned_kind == "pathfinding"),
                    force_authoritative_execution=(owned_kind != "inflight"),
                    prepared=owned_prepared,
                )
                # Ownership is reconsidered only after this command has either
                # committed, completed without a semantic state change, or been
                # left pending on the single Agatha VM lane. In every case, do
                # not fall through into legacy parser competition on this turn.
                if owned_result == "pending":
                    if sig in state_by_sig and sig not in queue:
                        queue.appendleft(sig)
                continue

        # DURABLE SOLVE COMMAND EXECUTION.
        #
        # Once the solve executor has selected an exact saved VM state and an
        # exact command, that command owns the authoritative lane completely.
        # Do not merely put it at the head of a candidate list: the hard
        # acquisition, geography, dependency, inventory-churn, and room-service
        # gates below are intentionally allowed to reorder/execute work.  That
        # caused a solve command to be selected over and over while unrelated
        # work consumed every visit to the saved state.
        #
        # Execute the locked command immediately after probe_action() exists,
        # before *any* other gameplay policy can run.
        if solve_execution_lock:
            locked_action = str(solve_execution_lock_action or "").strip()
            locked_state = str(solve_execution_lock_sig or "").strip()
            if not locked_action or locked_state != str(sig):
                raise RuntimeError(
                    "interactive-fiction solve execution lock lost exact state/action "
                    f"selected_state={locked_state!r} ifplayer={str(sig)!r} "
                    f"action={locked_action!r}"
                )
            solve = graph.setdefault("analysis", {}).setdefault("solve_phase", {})
            solve["execution_started_state_signature"] = str(sig)
            solve["execution_started_action"] = locked_action
            solve["execution_started_at_attempt"] = len(attempted_keys)
            print(
                f"[interactive_fiction] solve executor VM submit "
                f"story={graph.get('story_id')} "
                f"hypothesis={str(solve.get('hypothesis_id') or '')!r} "
                f"state={str(sig)[:16]!r} "
                f"room={str(source.get('structural_room_id') or '')!r} "
                f"action={locked_action!r}",
                flush=True,
            )
            locked_result = probe_action(
                locked_action,
                force_authoritative_execution=True,
            )
            if (source_id, locked_action) not in attempted_keys:
                solve["handoff"] = "probe_action_not_committed"
                solve["execution_result"] = locked_result
                raise RuntimeError(
                    "interactive-fiction solve executor returned without committing "
                    f"the locked VM command state={str(sig)!r} "
                    f"action={locked_action!r} result={locked_result!r}"
                )
            solve["handoff"] = "probe_action_consumed"
            solve["last_consumed_state_signature"] = str(sig)
            solve["last_consumed_action"] = locked_action
            solve["next_action"] = ""
            solve["pending_scheduler_seen"] = 0
            solve["pending_scheduler_key"] = ""
            solve["execution_result"] = locked_result
            solve["executed_actions"] = int(solve.get("executed_actions") or 0) + 1
            graph.setdefault("analysis", {})["solve_phase_actions_executed"] = int(
                graph.setdefault("analysis", {}).get("solve_phase_actions_executed") or 0
            ) + 1
            session["events"].append({
                "sequence": sequence,
                "type": "solve_phase_action_consumed",
                "node": source_id,
                "state": str(sig),
                "action": locked_action,
                "result": locked_result,
            })
            sequence += 1
            print(
                f"[interactive_fiction] solve executor VM consumed "
                f"story={graph.get('story_id')} state={str(sig)[:16]!r} "
                f"action={locked_action!r} result={locked_result!r}",
                flush=True,
            )
            # Preserve solve-branch continuity. probe_action() moves
            # session.current_node to a changed child state when one exists. If
            # the command produced no state change, the exact source save is still
            # the best place to interpret that refusal and generate the next
            # prerequisite/alternate action. Requeue that source at the front; the
            # attempted-key filter above guarantees the consumed command itself
            # cannot spin. If a child exists, put that child first instead.
            continuation_sig = ""
            current_after_solve = str(session.get("current_node") or "").strip()
            if current_after_solve.startswith("state:"):
                candidate_continuation = current_after_solve.split(":", 1)[1]
                if candidate_continuation in state_by_sig:
                    continuation_sig = candidate_continuation
            if not continuation_sig and str(sig) in state_by_sig:
                continuation_sig = str(sig)
            if continuation_sig:
                try:
                    queue.remove(continuation_sig)
                except ValueError:
                    pass
                try:
                    fallback_queue.remove(continuation_sig)
                except ValueError:
                    pass
                fallback_queued.discard(continuation_sig)
                queue.appendleft(continuation_sig)
                solve["continuation_state_signature"] = continuation_sig
            # The command may have created/activated a child state. Return to the
            # scheduler immediately so the hypothesis is re-evaluated against the
            # resulting world state instead of probing stale pre-command policy.
            continue

        # HARD ROOM-ENTRY ACQUISITION EXECUTION.
        #
        # Earlier revisions only moved TAKE commands to the front of candidate
        # lists.  That still allowed later scheduler/failure policy to suppress
        # them.  Execute observed acquisitions here, directly, before normal
        # focused/fallback probing.  If an acquisition changes semantic state
        # (normally inventory), immediately continue from the newly queued child
        # snapshot instead of exploring movement from the old pre-pickup state.
        acquisition_state_changed = False
        acquisition_quantum_yielded = False
        forced_commands_executed = 0
        forced_probe_window: dict[str, tuple[concurrent.futures.Future[dict[str, Any]], Path] | None] = {}
        for candidate_action in forced_acquisition_actions[:GAMEPLAY_PROBE_PER_STATE_PREFETCH]:
            if (source_id, candidate_action) in attempted_keys:
                continue
            forced_probe_window[candidate_action] = _submit_gameplay_probe(
                source, str(sig), candidate_action, force_geographic=False
            )
        for forced_action in ([] if solution_turn_action else forced_acquisition_actions):
            if (source_id, forced_action) in attempted_keys:
                continue
            semantic_command = _semantic_acquisition_command_key(forced_action)
            semantic_key = _semantic_forced_key(forced_action)
            if semantic_command and _forced_semantic_already_attempted(forced_action):
                continue
            # Do not mark the semantic acquisition complete merely because an
            # asynchronous VM job was submitted.  A pending probe yields this
            # state back to the scheduler; marking it here would cause the next
            # visit to skip the finished worker result forever.  Record the
            # semantic attempt only after the result is actually consumed below.
            print(
                f"[interactive_fiction] executing forced acquisition story={graph.get('story_id')} "
                f"room={_room_label(str(source.get('observation') or ''))} action={forced_action!r}",
                flush=True,
            )
            live_before = str(session.get("current_node") or source_id)
            prepared_forced = forced_probe_window.pop(forced_action, None)
            result = probe_action(
                forced_action, force_acquisition=True, prepared=prepared_forced
            )
            if result == "pending":
                if fallback_mode:
                    if sig not in fallback_queued:
                        fallback_queue.append(sig)
                        fallback_queued.add(sig)
                elif sig not in queue:
                    queue.append(sig)
                session["events"].append({
                    "sequence": sequence, "type": "gameplay_probe_pending_yield",
                    "node": source_id, "action": forced_action, "kind": "forced_acquisition",
                })
                sequence += 1
                acquisition_quantum_yielded = True
                break
            # A completed parser rejection or no-state-change result is still a
            # genuine semantic acquisition attempt and should be suppressed across
            # equivalent room states until the next material-progress generation.
            if semantic_command:
                semantic_forced_acquisition_attempts.add(semantic_key)
            forced_commands_executed += 1
            live_after = str(session.get("current_node") or source_id)
            # A pickup may land on a state that was discovered earlier.  That is
            # still a real VM transition and must become the next source state.
            # v197 only yielded on result == 'new', so TAKE CAGE followed by
            # TAKE BIRD was incorrectly probed from the pre-cage snapshot when
            # the cage state already existed.
            if result == "new" or (live_after and live_after != live_before):
                acquisition_state_changed = True
                session["events"].append({
                    "sequence": sequence,
                    "type": "forced_acquisition_state_chain",
                    "from": source_id,
                    "to": live_after,
                    "action": forced_action,
                    "new_state": result == "new",
                })
                sequence += 1
                break
            # Forced pickup chains are deliberately cooperative.  One command
            # may invoke a comparatively expensive VM save/restore/probe cycle;
            # never let a room monopolize the scheduler by trying every noun and
            # synonym in one visit.  Requeue the exact source snapshot when any
            # acquisition spelling remains genuinely unattempted.
            if forced_commands_executed >= 1:
                remaining_forced = False
                for pending_action in forced_acquisition_actions:
                    if (source_id, pending_action) in attempted_keys:
                        continue
                    pending_semantic = _semantic_acquisition_command_key(pending_action)
                    if pending_semantic and _forced_semantic_already_attempted(pending_action):
                        continue
                    remaining_forced = True
                    break
                if remaining_forced:
                    if fallback_mode:
                        if sig not in fallback_queued:
                            fallback_queue.append(sig)
                            fallback_queued.add(sig)
                    elif sig not in queue:
                        queue.append(sig)
                    session["events"].append({
                        "sequence": sequence,
                        "type": "forced_acquisition_quantum_yield",
                        "node": source_id,
                        "room": _room_label(str(source.get("observation") or "")),
                        "remaining": True,
                    })
                    sequence += 1
                    acquisition_quantum_yielded = True
                break
        for pending_action, pending_probe in list(forced_probe_window.items()):
            _discard_prepared_probe(source_id, pending_action, pending_probe)
        forced_probe_window.clear()
        if acquisition_state_changed or acquisition_quantum_yielded:
            continue

        if resume_liveness_turn:
            resume_liveness_pending.discard(sig)

        # HARD UNVISITED-NEIGHBOR GEOGRAPHIC GATE.
        #
        # An exact structural room that still points at an unseen structural
        # neighbor must try those owed exits before it is allowed to backtrack
        # into already-observed geography. This is intentionally keyed only by
        # structural object IDs. It prevents a maze cell (or any repeated-title
        # room) from repeatedly retreating through a known exit while a specific
        # attached Dead End / branch remains undiscovered.
        owed_unvisited_directions = (
            [] if solution_turn_action
            else _unvisited_structural_direction_obligations(graph, source)
        )

        # The geographic obligation belongs to the physical structural room, not
        # to each transient VM snapshot produced while servicing that room.  A
        # repeated-title maze/canyon can generate many equivalent saved states;
        # keying this gate by source_id caused every equivalent snapshot to force
        # the same owed exit again, recreating an in/out bounce.  Treat an exit as
        # already serviced when an equivalent gameplay-capability snapshot from
        # the same exact structural room has attempted it.  A materially changed
        # capability (inventory / observable gate state) is intentionally eligible
        # to retry the exit because a puzzle may have become passable.
        observed_geographic_ids = _observed_static_room_ids(graph)

        # Purpose: Handle geographic obligation attempted for this operation.
        def _geographic_obligation_attempted(direction: str) -> bool:
            """Handle geographic obligation attempted for this stage of the Interactive Fiction pipeline."""
            structural_edge = _structural_edge_for_probe_action(graph, source, direction)
            structural_status = (
                _structural_exit_status(graph, structural_edge)
                if structural_edge is not None else "untried"
            )
            destination_id = str((structural_edge or {}).get("to") or "").strip()
            destination_unseen = bool(
                destination_id
                and destination_id not in observed_geographic_ids
                and not is_guarded_orphan_room(graph, destination_id)
            )
            # A verified transition whose exact destination is still absent from
            # retained traversal state is internally incomplete. Keep it a hard
            # obligation; executing the command is not the same as closing the
            # geography.
            if structural_status == "verified" and destination_unseen:
                return False
            if (source_id, direction) in attempted_keys:
                return True

            # An equivalent-capability attempt may suppress another retry only
            # when the structural exit is behaving like a deterministic blocker.
            # If runtime has shown this exit to be state-dependent/divergent, a
            # different saved VM snapshot must get its own direct-direction try:
            # classic IF geography can be probabilistic even with unchanged
            # inventory (CCA forest movement is one example).  Treating one
            # divergent attempt as service for every equivalent state can erase
            # a known-but-unreached structural neighbor forever.
            if structural_status == "state_dependent_or_divergent":
                return False

            for prior in state_by_sig.values():
                prior_id = str(prior.get("id") or "")
                if not prior_id or (prior_id, direction) not in attempted_keys:
                    continue
                prior_room_key = _probe_room_key(prior, "")
                if prior_room_key != source_room_key:
                    continue
                prior_capability = _room_service_capability_key(prior, prior_room_key)
                if prior_capability == source_room_capability_key:
                    return True
            return False

        # Generic structural coverage is target discovery, not an execution
        # owner. If Boss/Puzzle/Pathfinding already selected this parser turn,
        # do not let legacy owed-exit coverage issue a competing command before
        # the owned action reaches probe_action(). The world debt remains in the
        # graph and will be reconsidered after the current owner releases.
        owned_parser_turn = bool(
            character_prime_action or boss_prime_action or puzzle_prime_action or solution_turn_action
        )

        # Maze Help must not alter Agatha's canonical structural-coverage policy.
        # The same hard obligations apply whether or not private navigation help
        # is deployed; specialists are additional actors, never a replacement for
        # canonical exploration.
        owed_untried_directions = [] if owned_parser_turn else [
            direction for direction in owed_unvisited_directions
            if not _geographic_obligation_attempted(direction)
        ]
        if owed_untried_directions:
            session["events"].append({
                "sequence": sequence,
                "type": "unvisited_neighbor_geographic_gate",
                "node": source_id,
                "structural_room_id": str(source.get("structural_room_id") or ""),
                "room": _room_label(str(source.get("observation") or "")),
                "remaining": list(owed_untried_directions),
            })
            sequence += 1
            geographic_gate_yielded = False
            portal_prep_actions, _portal_prep_plans = _constraint_directed_actions(graph, source)
            source_static_room = _static_room_for_probe(graph, source) or {}
            source_static_room_id = str(source_static_room.get("id") or source.get("structural_room_id") or "")
            local_darkness = _active_darkness_constraint(graph, source_static_room_id)
            darkness_recovery_actions, darkness_recovery_plans = _darkness_recovery_actions(graph, source)

            # A known capability blocker outranks blindly reissuing the blocked
            # structural direction.  Unlike portal OPEN/UNLOCK preparation,
            # darkness recovery may need to travel several rooms, acquire a lamp,
            # return, activate it, and only then retry the blocked edge.  Execute
            # the first authoritative recovery command here and let the persisted
            # recovery mission continue from the resulting VM state.
            prep_candidates: list[tuple[str, str]] = []
            for prep_action in darkness_recovery_actions:
                prep_candidates.append((prep_action, "darkness_recovery"))
            for prep_action in portal_prep_actions:
                prep_head = str(prep_action or "").casefold().split(" ", 1)[0]
                if prep_head in OPEN_UNLOCK_VERBS:
                    prep_candidates.append((prep_action, "boundary_portal_preparation"))
            seen_prep: set[str] = set()
            for prep_action, prep_kind in prep_candidates:
                if not prep_action or prep_action in seen_prep:
                    continue
                seen_prep.add(prep_action)
                if (source_id, prep_action) in attempted_keys and prep_kind != "darkness_recovery":
                    continue
                live_before_prep = str(session.get("current_node") or source_id)
                prep_result = probe_action(
                    prep_action,
                    force_geographic=True,
                    force_navigation_replay=(prep_kind == "darkness_recovery"),
                )
                live_after_prep = str(session.get("current_node") or source_id)
                if prep_result == "new" or (live_after_prep and live_after_prep != live_before_prep):
                    geographic_gate_yielded = True
                    session["events"].append({
                        "sequence": sequence,
                        "type": prep_kind,
                        "from": source_id,
                        "to": live_after_prep,
                        "action": prep_action,
                        "plans": darkness_recovery_plans if prep_kind == "darkness_recovery" else [],
                    })
                    sequence += 1
                    break
            if geographic_gate_yielded:
                continue

            # If the exact owed direction is already known to produce darkness in
            # this capability state, do not force it again merely because it is an
            # unseen structural edge.  Recovery work remains owed and will be
            # serviced by the persisted mission above.
            if local_darkness and not _probe_has_portable_light(graph, source):
                blocked_dark_action = str(local_darkness.get("blocked_action") or "")
                owed_untried_directions = [
                    direction for direction in owed_untried_directions
                    if str(direction) != blocked_dark_action
                ]
                if not owed_untried_directions:
                    session["events"].append({
                        "sequence": sequence,
                        "type": "darkness_blocked_geography_deferred",
                        "node": source_id,
                        "room": _room_label(str(source.get("observation") or "")),
                        "blocked_action": blocked_dark_action,
                    })
                    sequence += 1
                    continue
            for direction in owed_untried_directions:
                # This is a hard geographic obligation: the exact direct
                # direction must reach the interpreter, bypassing stale failure
                # suppression from earlier snapshots.
                result = probe_action(direction, force_geographic=True)

                structural_edge_direct = _structural_edge_for_probe_action(graph, source, direction)
                runtime_unconfirmed_now = False
                direct_obligation_attempts = 0
                if structural_edge_direct is not None:
                    direct_status = _structural_exit_status(graph, structural_edge_direct)
                    # A compiled edge can fail to reproduce in two generic ways:
                    # it can land somewhere else (state-dependent/divergent), or
                    # it can repeatedly produce no room change at all.  Both are
                    # bounded structural hypotheses, provided Puzzle ownership has
                    # not identified this exact direction as a real gameplay
                    # blocker.  Previously only the divergent case was charged,
                    # which allowed an impossible compiled neighbor to monopolize
                    # traversal forever (for example dozens of identical compass
                    # probes from one room).
                    source_structural_id = str(source.get("structural_room_id") or "").strip()
                    direct_action_key = str(direction or "").strip().casefold()
                    explicit_puzzle_blocker = any(
                        isinstance(runtime_row, dict)
                        and bool(runtime_row.get("active"))
                        and str(runtime_row.get("blocked_action") or "").strip().casefold() == direct_action_key
                        and (
                            not str(runtime_row.get("source_room_id") or runtime_row.get("room_id") or "").strip()
                            or str(runtime_row.get("source_room_id") or runtime_row.get("room_id") or "").strip() == source_structural_id
                        )
                        for runtime_row in puzzle_runtime.values()
                    )
                    if (
                        direct_status in {"state_dependent_or_divergent", "blocked_or_no_change"}
                        and not explicit_puzzle_blocker
                    ):
                        direct_obligation_attempts, runtime_unconfirmed_now = _register_unreproduced_structural_direct_attempt(
                            graph, structural_edge_direct, source_id
                        )
                        if runtime_unconfirmed_now:
                            print(
                                f"[interactive_fiction] structural edge runtime-unconfirmed "
                                f"story={graph.get('story_id')} from={structural_edge_direct.get('from')} "
                                f"action={direction} to={structural_edge_direct.get('to')} "
                                f"distinct_direct_states={direct_obligation_attempts} "
                                f"limit={STRUCTURAL_RUNTIME_UNCONFIRMED_DIRECT_LIMIT}",
                                flush=True,
                            )
                            session["events"].append({
                                "sequence": sequence,
                                "type": "structural_edge_runtime_unconfirmed",
                                "from": str(structural_edge_direct.get("from") or ""),
                                "to": str(structural_edge_direct.get("to") or ""),
                                "action": direction,
                                "distinct_direct_states": direct_obligation_attempts,
                                "limit": STRUCTURAL_RUNTIME_UNCONFIRMED_DIRECT_LIMIT,
                            })
                            sequence += 1

                # The obligation is satisfied by reaching the exact structural
                # destination, not merely by executing the direction once. A
                # computed/random exit can legitimately produce a different room
                # from the same source. Preserve that source snapshot so a later
                # state-advance can create another RNG/world-state variant from
                # which the owed direction gets another direct try.
                owed_after_probe = _unvisited_structural_direction_obligations(graph, source)
                structural_edge_after = _structural_edge_for_probe_action(graph, source, direction)
                structural_status_after = (
                    _structural_exit_status(graph, structural_edge_after)
                    if structural_edge_after is not None else "untried"
                )
                divergent_destination_still_owed = (
                    direction in owed_after_probe
                    and structural_status_after == "state_dependent_or_divergent"
                )
                remaining_owed = divergent_destination_still_owed or any(
                    not _geographic_obligation_attempted(candidate)
                    for candidate in owed_after_probe
                )
                if remaining_owed:
                    if divergent_destination_still_owed:
                        # Do not let the wrong-destination child steal scheduling
                        # from the source that still owes the compiled neighbor.
                        # The next loop will revisit this exact snapshot, advance
                        # it with WAIT, then retry the direct structural exit.
                        resume_pending_active_sig = sig
                        resume_pending_active_fallback = fallback_mode
                    elif fallback_mode:
                        if sig not in fallback_queued:
                            fallback_queue.appendleft(sig)
                            fallback_queued.add(sig)
                    elif sig not in queue:
                        queue.appendleft(sig)
                session["events"].append({
                    "sequence": sequence,
                    "type": "unvisited_neighbor_geographic_probe",
                    "node": source_id,
                    "structural_room_id": str(source.get("structural_room_id") or ""),
                    "action": direction,
                    "reason": result,
                    "remaining": bool(remaining_owed),
                    "divergent_destination_still_owed": bool(divergent_destination_still_owed),
                    "direct_obligation_attempts": int(direct_obligation_attempts),
                    "runtime_unconfirmed": bool(runtime_unconfirmed_now),
                })
                sequence += 1
                # A newly reached state must be serviced immediately. A blocked
                # owed exit also yields so puzzle/state work can alter the exact
                # snapshot before that direction is retried from a new state.
                if result in {"new", "blocked"} or state_limit_reached or game_completed:
                    geographic_gate_yielded = True
                    break
            if geographic_gate_yielded:
                continue

        # DIVERGENT GEOGRAPHY STATE-ADVANCE GATE.
        #
        # If this exact snapshot already tried a known structural direction but
        # the compiled destination is still unseen and runtime classified the
        # exit as state-dependent/divergent, executing that same direction from
        # the identical restored VM snapshot is usually deterministic (the RNG
        # state is commonly restored too). Advance the game one harmless turn
        # with WAIT before object churn. The resulting same-room VM state gets a
        # fresh source id and therefore must try the owed direct direction again.
        # Existing per-room/capability service budgets bound this exploration.
        divergent_owed_after_direct: list[str] = []
        for direction in ([] if solution_turn_action else _unvisited_structural_direction_obligations(graph, source)):
            if (source_id, direction) not in attempted_keys:
                continue
            structural_edge = _structural_edge_for_probe_action(graph, source, direction)
            if structural_edge is None:
                continue
            if _structural_exit_status(graph, structural_edge) == "state_dependent_or_divergent":
                divergent_owed_after_direct.append(direction)

        if divergent_owed_after_direct:
            suppression_actions, suppression_plans = _divergent_light_suppression_actions(
                graph, source, divergent_owed_after_direct
            )
            suppression_yielded = False
            for suppression_action in suppression_actions:
                if (source_id, suppression_action) in attempted_keys:
                    continue
                session["events"].append({
                    "sequence": sequence,
                    "type": "inverse_capability_probe",
                    "node": source_id,
                    "structural_room_id": str(source.get("structural_room_id") or ""),
                    "owed_directions": list(divergent_owed_after_direct),
                    "action": suppression_action,
                    "plans": suppression_plans,
                })
                sequence += 1
                suppression_result = probe_action(
                    suppression_action,
                    force_geographic=True,
                    classify_navigation_blocker=False,
                )
                if suppression_result in {"new", "blocked"}:
                    graph.setdefault("analysis", {})["inverse_light_capability_probes"] = int(
                        graph.setdefault("analysis", {}).get("inverse_light_capability_probes") or 0
                    ) + 1
                    suppression_yielded = True
                    break
            if suppression_yielded:
                # The child state has a different light capability.  Service it
                # immediately; its hard geographic gate will retry the still-
                # owed compiled direction before generic object/grammar churn.
                continue

        if divergent_owed_after_direct and (source_id, "wait") not in attempted_keys:
            session["events"].append({
                "sequence": sequence,
                "type": "divergent_geographic_state_advance",
                "node": source_id,
                "structural_room_id": str(source.get("structural_room_id") or ""),
                "owed_directions": list(divergent_owed_after_direct),
                "action": "wait",
            })
            sequence += 1
            wait_result = probe_action("wait", force_geographic=True)
            if wait_result in {"new", "blocked"}:
                # Service the advanced state immediately. If WAIT leaves us in
                # this room, its hard geographic gate will issue the owed direct
                # direction before any acquisition/object work.
                continue

        # HARD UNRESOLVED-DIRECTION COVERAGE GATE.
        #
        # Before blocked-object or generic inventory cycling, try the standard
        # directions that are still *unresolved* for this room. A direction is
        # resolved only after runtime has proven a room-to-room transition.
        # Successful/known directions are therefore skipped on later states in
        # the same room. A direction that failed in an earlier state remains
        # unresolved and is required again on a newly discovered saved state,
        # because inventory/puzzle state may have changed. The exact same saved
        # state still probes each unresolved direction only once; replaying a
        # deterministic failure from an identical VM snapshot is not useful.
        structural_first = _static_room_direction_actions(graph, source)
        standard_direction_actions: list[str] = []
        for direction in structural_first + _defer_immediate_reverse(
            source, _fair_direction_order(source, DIRECTIONS)
        ):
            direction = str(direction or "").casefold().strip()
            if direction in DIRECTIONS and direction not in standard_direction_actions:
                standard_direction_actions.append(direction)
        proven_directions = _proven_successful_room_directions(graph, source)
        unresolved_standard_directions = [] if (
            solution_turn_action or character_prime_action or boss_prime_action or puzzle_prime_action
        ) else [
            direction for direction in standard_direction_actions
            if direction not in proven_directions
            and (source_id, direction) not in attempted_keys
        ]
        if unresolved_standard_directions:
            session["events"].append({
                "sequence": sequence,
                "type": "unresolved_direction_coverage_gate",
                "node": source_id,
                "room": _room_label(str(source.get("observation") or "")),
                "mode": "fallback" if fallback_mode else "focused",
                "known_successful": sorted(proven_directions),
                "remaining": list(unresolved_standard_directions),
            })
            sequence += 1
            direction_gate_yielded = False
            for direction in unresolved_standard_directions:
                result = probe_action(direction)
                if result == "pending":
                    # This is a hard geography gate.  An asynchronous direction
                    # probe that has not completed yet still owns the scheduler
                    # turn; falling through to generic active actions lets META
                    # probes such as SCORE interleave repeatedly between every
                    # direction and turns simple exit coverage into a long stall.
                    # Requeue this exact snapshot and resume only after the owed
                    # movement probe can be consumed.
                    if fallback_mode:
                        if sig not in fallback_queued:
                            fallback_queue.append(sig)
                            fallback_queued.add(sig)
                    elif sig not in queue:
                        queue.append(sig)
                    session["events"].append({
                        "sequence": sequence,
                        "type": "unresolved_direction_coverage_pending_yield",
                        "node": source_id,
                        "room": _room_label(str(source.get("observation") or "")),
                        "action": direction,
                    })
                    sequence += 1
                    direction_gate_yielded = True
                    break
                if result in {"new", "blocked"}:
                    # Recompute success knowledge because this probe may just
                    # have resolved the direction. Only unresolved, untried
                    # directions from this exact state require more service.
                    now_proven = _proven_successful_room_directions(graph, source)
                    remaining_directions = any(
                        candidate not in now_proven
                        and (source_id, candidate) not in attempted_keys
                        for candidate in standard_direction_actions
                    )
                    if remaining_directions:
                        if fallback_mode:
                            if sig not in fallback_queued:
                                fallback_queue.append(sig)
                                fallback_queued.add(sig)
                        elif sig not in queue:
                            queue.append(sig)
                    session["events"].append({
                        "sequence": sequence,
                        "type": "unresolved_direction_coverage_yield",
                        "node": source_id,
                        "room": _room_label(str(source.get("observation") or "")),
                        "action": direction,
                        "reason": result,
                        "remaining": bool(remaining_directions),
                    })
                    sequence += 1
                    direction_gate_yielded = True
                    break
                if state_limit_reached or game_completed:
                    direction_gate_yielded = True
                    break
            if direction_gate_yielded:
                continue

        # A failed TAKE/GET that proves an object is fixed/rooted/attached is
        # itself puzzle evidence.  Immediately churn the current inventory and
        # state-changing verbs against that exact target before resuming generic
        # exploration.  This is generic IF behavior: no story/object names are
        # hard-coded here.
        if forced_blocked_targets:
            # During a critical geographic stall, do not let blocked-object
            # inventory matrices run ahead of unresolved directional work that
            # already exists elsewhere in the preserved frontier.
            geographic_work_pending = False
            if stagnation_level in {"directed", "critical"}:
                geographic_work_pending = any(
                    _state_unresolved_direction_work(candidate_sig) > 0
                    for candidate_sig in list(queue)[:128] + list(fallback_queue)[:256]
                )
            if geographic_work_pending:
                session["events"].append({
                    "sequence": sequence,
                    "type": "blocked_object_churn_deferred_for_geography",
                    "node": source_id,
                    "room": _room_label(str(source.get("observation") or "")),
                    "targets": list(forced_blocked_targets),
                })
                sequence += 1
            else:
                targeted_stateful, _ = _stateful_puzzle_actions(graph, source)
                targeted_churn, _ = _inventory_frontier_churn_actions(graph, source)
                immediate_actions: list[str] = []
                for blocked_target in forced_blocked_targets:
                    for candidate in targeted_stateful + targeted_churn:
                        candidate_norm = re.sub(r"\s+", " ", str(candidate or "")).strip()
                        if not candidate_norm or (source_id, candidate_norm) in attempted_keys:
                            continue
                        if blocked_target.casefold() not in candidate_norm.casefold():
                            continue
                        if candidate_norm not in immediate_actions:
                            immediate_actions.append(candidate_norm)
                if immediate_actions:
                    immediate_budget, immediate_policy = _adaptive_inventory_churn_budget(graph)
                    # Blocker evidence is stronger than generic churn, so retain a
                    # slightly larger minimum while still preventing a deep stall
                    # from exploding into a full inventory matrix.
                    immediate_budget = max(8, immediate_budget)
                    immediate_actions = immediate_actions[:immediate_budget]
                    print(
                        f"[interactive_fiction] blocked object inventory churn story={graph.get('story_id')} "
                        f"room={_room_label(str(source.get('observation') or ''))} "
                        f"targets={forced_blocked_targets} budget={immediate_budget} "
                        f"coverage={immediate_policy['room_coverage']:.3f} "
                        f"since_room={immediate_policy['attempts_since_room']} actions={immediate_actions[:24]}",
                        flush=True,
                    )
                    session["events"].append({
                        "sequence": sequence,
                        "type": "blocked_object_inventory_churn",
                        "node": source_id,
                        "room": _room_label(str(source.get("observation") or "")),
                        "targets": list(forced_blocked_targets),
                        "actions": list(immediate_actions),
                    })
                    sequence += 1
                    for immediate_action in immediate_actions:
                        result = probe_action(immediate_action)
                        if result == "new":
                            acquisition_state_changed = True
                            break
                    if acquisition_state_changed:
                        continue
        # Search policy: follow one meaningful discovery immediately instead
        # of exhausting hundreds of stale commands from the old state.  The
        # source state is requeued with already-attempted commands filtered out,
        # preserving completeness without delaying the newly discovered path.
        active_actions = fallback_actions if fallback_mode else focused_actions

        # Maze Help is observational/additive only.  Do not remove any canonical
        # Agatha action here.  Her ordinary candidate generation and pathfinder
        # must behave identically whether navigation specialists are deployed or
        # not; private scouts are extra concurrent attempts, not branch owners.

        # Inventory/problem-solving completeness gate.  The semantic generators
        # are deterministic, while attempted_keys lives here at the exact VM-state
        # scheduler.  Therefore budgets MUST be applied after filtering commands
        # already attempted in this source state.  Older code sliced the raw head
        # of the matrices first, so commands beyond that slice could never surface.
        dependency_matrix, dependency_plans = _dependency_directed_actions(graph, source)
        dependency_chain_priority = any(
            str(plan.get("kind") or "") in {
                "verify_blocked_dependency_after_progress",
                "restore_powered_device",
            }
            for plan in dependency_plans if isinstance(plan, dict)
        )
        dependency_untried = [
            action for action in dependency_matrix
            if (source_id, action) not in attempted_keys
        ][:36]
        if dependency_untried:
            active_actions = dependency_untried + [
                action for action in active_actions if action not in dependency_untried
            ]
            graph.setdefault("analysis", {})["dependency_untried_window"] = len(dependency_untried)

        churn_matrix, _ = _inventory_frontier_churn_actions(graph, source)
        churn_budget, churn_policy = _adaptive_inventory_churn_budget(graph)
        churn_untried = [
            action for action in churn_matrix
            if (source_id, action) not in attempted_keys and action not in active_actions
        ][:churn_budget]
        # Broad churn remains behind the already-ranked focused/fallback work, but
        # its untried tail is now actually reachable. Evidence-backed dependency
        # work above remains first-class and is never throttled by this broad budget.
        if churn_untried:
            active_actions.extend(churn_untried)
        graph.setdefault("analysis", {})["inventory_churn_untried_window"] = len(churn_untried)
        graph.setdefault("analysis", {})["inventory_churn_effective_budget"] = int(churn_budget)
        graph.setdefault("analysis", {})["inventory_churn_effective_pressure"] = float(churn_policy.get("pressure") or 0.0)

        # Exact structural geography is a hard obligation, not merely a ranking
        # hint.  If this room has a compiled exit to an unseen structural room,
        # send that direct movement command before acquisition/object churn.
        # ``crawl <dir>`` or a same-title transition does not satisfy the owed
        # direct edge.  This closes the failure seen at Secret N/S Canyon where
        # NORTH -> In Mirror Canyon existed structurally but NORTH itself never
        # reached the interpreter.
        geographic_obligation_actions = list(pathfinder_geographic_actions)
        darkness_execution_actions, darkness_execution_plans = _darkness_recovery_actions(graph, source)
        if darkness_execution_actions:
            # Capability recovery is a prerequisite to the blocked geography,
            # not optional room-service churn.  Keep it ahead of generic unseen
            # exits so the scheduler cannot repeatedly walk into a known dark
            # edge while the required portable light remains elsewhere.
            active_actions = darkness_execution_actions + [
                action for action in active_actions if action not in darkness_execution_actions
            ]
            blocked_dark_action = str(
                (darkness_execution_plans[0] if darkness_execution_plans else {}).get("blocked_action") or ""
            )
            if blocked_dark_action and not _probe_has_portable_light(graph, source):
                geographic_obligation_actions = [
                    action for action in geographic_obligation_actions
                    if str(action) != blocked_dark_action
                ]
            graph.setdefault("analysis", {})["darkness_recovery_execution_gate_count"] = int(
                graph.setdefault("analysis", {}).get("darkness_recovery_execution_gate_count") or 0
            ) + 1
        if geographic_obligation_actions and not dependency_chain_priority and not darkness_execution_actions:
            # Exact unresolved geography owns this scheduler quantum.  Do not
            # merely put its command at the front of the generic action list:
            # the active-probe prefetch window can submit later object/inventory
            # probes while the geographic command is still waiting on Agatha's
            # single authoritative VM lane.  That turns a simple owed exit into
            # long semantic churn (for example repeatedly manipulating carried
            # objects while WEST is the one outstanding structural edge).
            #
            # Service only the geographic obligation(s) on this visit.  Once the
            # movement attempt is consumed, normal scheduling resumes from the
            # resulting/requeued state.  Puzzle/Boss/dependency and darkness
            # owners are excluded above, so this cannot steal a legitimately
            # owned gameplay turn.
            active_actions = list(geographic_obligation_actions)
            session["events"].append({
                "sequence": sequence,
                "type": "geographic_obligation_execution_gate",
                "node": source_id,
                "room": _room_label(str(source.get("observation") or "")),
                "structural_room_id": str(source.get("structural_room_id") or ""),
                "actions": list(geographic_obligation_actions),
            })
            sequence += 1

        # Enforce acquisition again at the execution boundary so later scheduler,
        # pathfinder, or fallback policy cannot silently move work ahead of
        # TAKE/GET/CATCH. This gate applies in both focused and fallback mode,
        # but exact unseen structural geography above takes precedence.
        acquisition_heads = ACQUISITION_VERBS

        # Recompute contained-actor priority from this exact restored VM state
        # here, where source_id, attempted_keys, active_actions, and the current
        # scheduler mode all exist.  v137 accidentally placed this execution
        # gate inside _candidate_action_tiers(), where those traversal locals are
        # unavailable; that made exact_contained_pending undefined on resume.
        # Exact interpreter containment evidence is authoritative and is
        # reconciled into the logistics ledger by the helper itself.
        exact_contained_priority = _contained_animate_blocker_actions(graph, source)
        exact_contained_pending = [
            action for action in exact_contained_priority
            if (source_id, action) not in attempted_keys
        ]
        if exact_contained_pending:
            active_actions = exact_contained_pending + [
                action for action in active_actions if action not in exact_contained_pending
            ]
            session["events"].append({
                "sequence": sequence,
                "type": "contained_actor_execution_gate",
                "node": source_id,
                "room": _room_label(str(source.get("observation") or "")),
                "mode": "fallback" if fallback_mode else "focused",
                "actions": list(exact_contained_pending),
            })
            sequence += 1

        # Do not let the generic acquisition invariant jump ahead of an already
        # constructed contained-actor puzzle capability.  RELEASE/FREE are the
        # strongest signal; OPEN may be the parser's way to expose that actor.
        contained_actor_priority_pending = bool(exact_contained_pending) or any(
            str(action or "").casefold().split(" ", 1)[0] in RELEASE_FREE_VERBS
            and (source_id, action) not in attempted_keys
            for action in active_actions
        )
        # The hard acquisition gate may prioritize only acquisition debt that was
        # grounded against this exact restored VM state above.  Candidate grammar
        # intentionally contains speculative TAKE/GET probes (useful eventually),
        # but treating every one of those as mandatory collection work lets prose
        # nouns such as "forest", "ladder bottom", or "shallow ford" repeatedly
        # outrank real exits.  Keep speculative acquisition in ``active_actions``
        # for ordinary probing; only exact/mission-grounded forced acquisition is
        # allowed to seize the front of the authoritative scheduler.
        grounded_acquisition_keys = {
            _semantic_acquisition_command_key(action)
            for action in forced_acquisition_actions
            if _semantic_acquisition_command_key(action)
        }
        # Exact interpreter-visible nouns are also safe acquisition priority.
        # Old Z-machine object tables can expose a compiler/static short name
        # that differs from the player's current noun (for example an object's
        # runtime adjective/state changes). Requiring a unique static-name match
        # in that case throws away stronger LOOK evidence. Speculative grammar
        # remains non-priority; only nouns extracted from explicit visible-object
        # prose enter this set.
        observed_acquisition_keys: set[str] = set()
        for observed_name in observed_targets:
            for acquisition_name in _acquisition_noun_variants(graph, observed_name):
                for verb in ("take", "get"):
                    key = _semantic_acquisition_command_key(f"{verb} {acquisition_name}")
                    if key:
                        observed_acquisition_keys.add(key)
        priority_acquisition_keys = grounded_acquisition_keys | observed_acquisition_keys
        acquisition_actions = [] if (contained_actor_priority_pending or geographic_obligation_actions) else [
            action for action in active_actions
            if str(action or "").casefold().split(" ", 1)[0] in acquisition_heads
            and _semantic_acquisition_command_key(action) in priority_acquisition_keys
            and (source_id, action) not in attempted_keys
        ]
        if acquisition_actions:
            other_actions = [action for action in active_actions if action not in acquisition_actions]
            active_actions = acquisition_actions + other_actions
            session["events"].append({
                "sequence": sequence,
                "type": "acquisition_gate",
                "node": source_id,
                "room": _room_label(str(source.get("observation") or "")),
                "mode": "fallback" if fallback_mode else "focused",
                "actions": acquisition_actions,
            })
            sequence += 1

        # Final ownership barrier. Candidate-generation below the scheduler is
        # allowed to accumulate useful semantic/geographic debt, but it may not
        # reorder an already-owned parser turn. This is the execution-side half
        # of Boss > Puzzle > Pathfinding ownership: the owner's command must be
        # the first command submitted to Agatha's authoritative VM lane.
        if owned_parser_turn:
            if solution_turn_action:
                owner_execution_actions = [solution_turn_action]
            elif boss_prime_action:
                owner_execution_actions = list(boss_turn_actions or (boss_prime_action,))
            elif puzzle_prime_action:
                owner_execution_actions = list(puzzle_turn_actions or (puzzle_prime_action,))
            elif character_prime_action:
                owner_execution_actions = [character_prime_action]
            else:
                owner_execution_actions = []
            owner_execution_actions = [
                str(value).strip() for value in owner_execution_actions if str(value).strip()
            ]
            if owner_execution_actions:
                active_actions = owner_execution_actions + [
                    action for action in active_actions if action not in owner_execution_actions
                ]

        discovered_this_visit = False
        scheduler_quantum_yielded = False
        visit_started = time.monotonic()
        visit_attempt_start = len(attempted_keys)
        active_probe_window: dict[str, tuple[concurrent.futures.Future[dict[str, Any]], Path] | None] = {}
        active_pending = [
            action for action in active_actions
            if (source_id, action) not in attempted_keys or action == character_prime_action
        ]
        next_active_prefetch = 0

        # Purpose: Handle fill active probe window for this operation.
        def _fill_active_probe_window() -> None:
            """Handle fill active probe window for this stage of the Interactive Fiction pipeline."""
            nonlocal next_active_prefetch
            while (len(active_probe_window) < GAMEPLAY_PROBE_PER_STATE_PREFETCH
                   and next_active_prefetch < len(active_pending)):
                candidate_action = active_pending[next_active_prefetch]
                next_active_prefetch += 1
                if candidate_action in active_probe_window:
                    continue
                candidate_is_solve_lock = bool(
                    solve_execution_lock
                    and candidate_action == character_prime_action
                    and candidate_action == solve_execution_lock_action
                )
                candidate_is_human_repeat = candidate_action.casefold() in human_solution_repeat_actions
                active_probe_window[candidate_action] = _submit_gameplay_probe(
                    source, str(sig), candidate_action,
                    force_geographic=candidate_action in geographic_obligation_actions,
                    force_navigation_replay=(
                        candidate_action == character_prime_action
                        and bool(character_prime_action)
                        and not candidate_is_solve_lock
                    ),
                    force_authoritative_execution=(candidate_is_solve_lock or candidate_is_human_repeat),
                )

        _fill_active_probe_window()
        for action in active_actions:
            action_is_human_repeat = action.casefold() in human_solution_repeat_actions
            if (source_id, action) in attempted_keys and action != character_prime_action and not action_is_human_repeat:
                continue
            prepared_action = active_probe_window.pop(action, None)
            action_is_solve_lock = bool(
                solve_execution_lock
                and action == character_prime_action
                and action == solve_execution_lock_action
            )
            probe_result = probe_action(
                action,
                force_geographic=action in geographic_obligation_actions,
                force_navigation_replay=(
                    action == character_prime_action
                    and bool(character_prime_action)
                    and not action_is_solve_lock
                ),
                force_authoritative_execution=(action_is_solve_lock or action_is_human_repeat),
                prepared=prepared_action,
            )
            if action_is_solve_lock and (source_id, action) in attempted_keys:
                solve = graph.setdefault("analysis", {}).setdefault("solve_phase", {})
                solve["handoff"] = "probe_action_consumed"
                solve["last_consumed_state_signature"] = str(sig)
                solve["last_consumed_action"] = action
                solve["next_action"] = ""
                solve["pending_scheduler_seen"] = 0
                solve["pending_scheduler_key"] = ""
                solve["executed_actions"] = int(solve.get("executed_actions") or 0) + 1
                graph.setdefault("analysis", {})["solve_phase_actions_executed"] = int(
                    graph.setdefault("analysis", {}).get("solve_phase_actions_executed") or 0
                ) + 1
                session["events"].append({
                    "sequence": sequence,
                    "type": "solve_phase_action_consumed",
                    "node": source_id,
                    "state": str(sig),
                    "action": action,
                    "result": probe_result,
                })
                sequence += 1
            _fill_active_probe_window()
            if probe_result == "pending":
                if fallback_mode:
                    if sig not in fallback_queued:
                        fallback_queue.append(sig)
                        fallback_queued.add(sig)
                elif sig not in queue:
                    queue.append(sig)
                session["events"].append({
                    "sequence": sequence, "type": "gameplay_probe_pending_yield",
                    "node": source_id, "action": action,
                    "kind": "geographic" if action in geographic_obligation_actions else "normal",
                })
                sequence += 1
                scheduler_quantum_yielded = True
                break
            if probe_result in {"new", "blocked"}:
                discovered_this_visit = probe_result == "new"
                remaining = any((source_id, candidate) not in attempted_keys for candidate in active_actions)
                if probe_result == "blocked":
                    # Recompute the source frontier immediately; the new darkness
                    # constraint will replace stale actions with a light-recovery plan.
                    if sig not in queue:
                        queue.appendleft(sig)
                elif remaining and not (
                    probe_result == "new"
                    and str(action or "").casefold().split(" ", 1)[0] in TAKE_GET_VERBS
                ):
                    # Collection is an invariant: once TAKE/GET succeeds, do not
                    # later explore movement from the old pre-pickup snapshot.
                    if fallback_mode:
                        if sig not in fallback_queued:
                            fallback_queue.append(sig)
                            fallback_queued.add(sig)
                    elif sig not in queue:
                        queue.append(sig)
                session["events"].append({
                    "sequence": sequence,
                    "type": "frontier_yield",
                    "node": source_id,
                    "action": action,
                    "mode": "fallback" if fallback_mode else "focused",
                    "reason": probe_result,
                    "requeued": bool(remaining or probe_result == "blocked"),
                })
                sequence += 1
                break
            if state_limit_reached or game_completed:
                break
            attempts_this_visit = max(0, len(attempted_keys) - visit_attempt_start)
            visit_elapsed = time.monotonic() - visit_started
            if (attempts_this_visit >= STATE_VISIT_ATTEMPT_QUANTUM
                    or visit_elapsed >= STATE_VISIT_TIME_QUANTUM_SECONDS):
                remaining_same_tier = any(
                    (source_id, candidate) not in attempted_keys
                    for candidate in active_actions
                )
                if remaining_same_tier:
                    if fallback_mode:
                        if sig not in fallback_queued:
                            fallback_queue.append(sig)
                            fallback_queued.add(sig)
                    elif sig not in queue:
                        queue.append(sig)
                    session["events"].append({
                        "sequence": sequence,
                        "type": "scheduler_quantum_yield",
                        "node": source_id,
                        "room": _room_label(str(source.get("observation") or "")),
                        "mode": "fallback" if fallback_mode else "focused",
                        "attempts": attempts_this_visit,
                        "elapsed_ms": round(visit_elapsed * 1000.0, 1),
                    })
                    sequence += 1
                    scheduler_quantum_yielded = True
                    break

        for pending_action, pending_probe in list(active_probe_window.items()):
            _discard_prepared_probe(source_id, pending_action, pending_probe)
        active_probe_window.clear()

        # Broad parser-grammar probing is globally deferred.  A structurally
        # resolvable state gets all focused navigation/affordance opportunities
        # before any dead-end fallback vocabulary is considered anywhere.
        if (not scheduler_quantum_yielded and not fallback_mode and not discovered_this_visit and
                not state_limit_reached and not game_completed):
            remaining_fallback = any((source_id, action) not in attempted_keys for action in fallback_actions)
            if remaining_fallback and sig not in fallback_queued:
                fallback_queue.append(sig)
                fallback_queued.add(sig)
                session["events"].append({
                    "sequence": sequence,
                    "type": "fallback_deferred",
                    "node": source_id,
                    "candidate_count": len(fallback_actions),
                })
                sequence += 1

        if fallback_mode and not state_limit_reached and not game_completed:
            # An exact VM snapshot whose fallback tier is fully attempted is
            # finite work. Retire it durably so later transitions/restarts do
            # not recreate the same parser/capability workload. Unresolved
            # directions remain an explicit override and are never retired.
            remaining_exact_fallback = any(
                (source_id, candidate) not in attempted_keys for candidate in fallback_actions
            )
            if (not remaining_exact_fallback
                    and _state_unresolved_direction_work(sig) <= 0
                    and _state_unvisited_structural_work(sig) <= 0):
                retired_state_signatures.add(sig)
                graph["analysis"]["retired_scheduler_states"] = len(retired_state_signatures)

        if state_limit_reached or game_completed:
            break

    # No state is actively being serviced once the traversal loop has ended.
    # Keep current_node as the actual last VM location for visualization, but do
    # not manufacture an active scheduler slot in a terminal checkpoint.
    active_state_sig = ""
    active_state_fallback = False
    resume_pending_active_sig = ""
    resume_pending_active_fallback = False

    if interrupt_stop_requested.is_set():
        status = "interrupted"
    elif operator_quit_requested.is_set():
        status = "stopped"
    elif game_completed:
        status = "game_completed"
    elif state_limit_reached:
        status = "state_limit_reached"
    elif not resume_pending_active_sig and not queue and not fallback_queue:
        # Fixed point is legal only after canonical geographic debt is zero.
        # The traversal loop above either recovers an executable anchor or fails
        # loudly while preserving a checkpoint when that invariant cannot be met.
        remaining_structural_debt = _actionable_structural_debt_count()
        if remaining_structural_debt:
            raise RuntimeError(
                f"refusing scheduler fixed point with {remaining_structural_debt} "
                f"actionable structural obligations for {graph.get('story_id')}"
            )
        status = "scheduler_fixed_point" if deferred_room_state_keys or retired_state_signatures else "frontier_exhausted"
        if status == "scheduler_fixed_point":
            print(
                f"[interactive_fiction] scheduler fixed point story={graph.get('story_id')} "
                f"states={len(state_by_sig)} retired={len(retired_state_signatures)} "
                f"deferred={len(deferred_room_state_keys)} attempts={len(attempted_keys)}",
                flush=True,
            )
    else:
        status = "stopped"
    session["exploration_status"] = status
    graph["analysis"]["traversal_state_count"] = len(state_by_sig)
    graph["analysis"]["traversal_transition_count"] = len(transition_keys)
    graph["analysis"]["traversal_attempted_action_count"] = len(attempted_keys)
    graph["analysis"]["traversal_truncated"] = bool(session.get("truncated"))
    graph["analysis"]["exploration_status"] = status
    graph["analysis"]["game_completed"] = game_completed
    progress(status, force=True)
    if status == "interrupted":
        # SIGINT already requested a quick executable checkpoint in the signal
        # handler. Refresh it once at the scheduler boundary, but deliberately do
        # not run the expensive semantic/dashboard checkpoint path here. More
        # importantly, keep traversal_resume.json: it is the exact native resume
        # contract for the interrupted canonical VM. Deleting it here caused the
        # next invocation to reconstruct from the broader full session and could
        # resume on historical/in-flight states instead of Agatha's canonical
        # location.
        checkpoint("interrupt", quick=True)
    else:
        checkpoint(status)
    # checkpoint() marks in-progress checkpoints as running; restore the final
    # terminal status after the final checkpoint write and persist it once more.
    session["exploration_status"] = status
    graph["analysis"]["exploration_status"] = status
    _write_json_atomic(output_dir / "canonical_graph.json", graph)
    _write_json_atomic(output_dir / "automated_traversal.json", session)
    if status != "interrupted":
        fast_resume_path.unlink(missing_ok=True)
        (snapshot_dir / "native_resume.json").unlink(missing_ok=True)
    if render_frames and not interrupt_stop_requested.is_set():
        # The interactive control plane has a longer lifetime than the automatic
        # traversal scheduler.  Reaching a scheduler fixed point, frontier
        # exhaustion, or even game completion must NOT tear down the loopback UI
        # server while the browser/player session is still mounted.  Session,
        # New Game, Follow/Lead, saves, and Frobozz handoffs all live on this
        # server and remain valid after autonomous traversal goes idle.
        #
        # Historically execution fell through to _stop_traversal_control_server()
        # here, causing the child Python process to exit and leaving the browser
        # polling a dead /changes port.  In Frobozz that first child exit then
        # caused the supervisor to terminate the other three worlds as well.
        print(
            f"[interactive_fiction] traversal scheduler idle; UI control remains live "
            f"story={graph.get('story_id')} status={status} awaiting=/quit",
            flush=True,
        )
        while not operator_quit_requested.wait(0.25):
            # The HTTP server and its long-poll handlers run on their own threads.
            # Keeping this main runtime thread alive is sufficient; no periodic
            # UI heartbeat or broad polling is reintroduced here.
            pass

    if render_frames:
        live_stop.set()
        if live_thread is not None:
            live_thread.join()
        if live_writer_errors:
            raise RuntimeError(f"live player SVG heartbeat failed: {live_writer_errors[0]}")
    _stop_traversal_control_server()
    # TraversalState is intentionally persistent. Deleting the story graph
    # folder is the supported way to request a completely fresh traversal.
    signal.signal(signal.SIGINT, previous_sigint_handler)
    if sigbreak is not None and previous_sigbreak_handler is not None:
        signal.signal(sigbreak, previous_sigbreak_handler)
    _persist_recovery_probe_cache()
    pathfinder_stop.set()
    for worker_wake in pathfinder_worker_wakes.values():
        worker_wake.set()
    for pathfinder_thread in pathfinder_threads:
        if pathfinder_thread.is_alive():
            pathfinder_thread.join(timeout=1.0)
    gameplay_navigation_executor.shutdown(wait=False, cancel_futures=True)
    gameplay_probe_executor.shutdown(wait=False, cancel_futures=True)
    recovery_probe_executor.shutdown(wait=False, cancel_futures=True)
    return session


_SPATIAL_DIRECTION_VECTORS: dict[str, tuple[int, int, int]] = {
    "north": (0, 0, -1), "south": (0, 0, 1),
    "east": (1, 0, 0), "west": (-1, 0, 0),
    "northeast": (1, 0, -1), "northwest": (-1, 0, -1),
    "southeast": (1, 0, 1), "southwest": (-1, 0, 1),
    "up": (0, 1, 0), "down": (0, -1, 0),
}
'''
