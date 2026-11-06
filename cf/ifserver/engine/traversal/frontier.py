# =============================================================================
# CINTERFORGE IF TRAVERSAL COMPONENT
# Knowledge/frontier bookkeeping, recovery anchors, material-progress state.
# Loaded by engine/traversal.py into the shared engine namespace.
# =============================================================================

SOURCE = r'''    def _portable_capability_signature(probe_state: dict[str, Any]) -> str:
        """Fingerprint *functional* portable puzzle capability, not every carried noun.

        Mature crawls accumulate many treasures and incidental objects.  Treating each
        distinct inventory noun-set as a new scheduler capability made equivalent room
        states manufacture endless fresh service buckets (the v348/v349 Outside Grate
        churn).  Service identity now keeps only semantics that can change what actions
        are possible: known non-generic roles, generic affordance classes, containment,
        and explicit carried-object state such as lit/open/full.  Exact generic nouns are
        retained when the state's constraint planner explicitly depends on them.
        """
        constraint_text = json.dumps(probe_state.get("constraint_plans") or [], sort_keys=True).casefold()

        # Purpose: Handle capability token for this operation.
        def capability_token(name: str) -> str:
            """Handle capability token for this stage of the Interactive Fiction pipeline."""
            normalized = _normalized_object_name(name)
            if not normalized:
                return ""
            role = _object_role_for_name(graph, normalized)
            if role and role not in {"object", "fixture", "supporter"}:
                return f"role:{role}:{normalized}"
            folded = normalized.casefold()
            if folded and folded in constraint_text:
                return f"constraint:{folded}"
            # Generic affordance classes are intentionally story-agnostic.  They
            # preserve puzzle-relevant capability without letting every treasure
            # or descriptive noun create a new scheduler generation.
            light_names = tuple(
                _normalized_object_name(str(source.get("name") or ""))
                for source in _light_capability_profiles(graph)
                if _normalized_object_name(str(source.get("name") or ""))
            )
            if any(_name_matches(normalized, light_name) for light_name in light_names):
                return "affordance:light"
            affordances = (
                ("key", ("key", "keys")),
                ("container", CONTAINER_CAPABILITY_NOUNS),
                ("liquid", LIQUID_CAPABILITY_NOUNS),
                ("weapon", WEAPON_CAPABILITY_NOUNS),
                ("tool", TOOL_CAPABILITY_NOUNS),
                ("food", FOOD_CAPABILITY_NOUNS),
                ("creature", CREATURE_CAPABILITY_NOUNS),
            )
            for category, words in affordances:
                if any(re.search(rf"\b{re.escape(word)}\b", folded) for word in words):
                    return f"affordance:{category}"
            return ""

        inventory_tokens = tuple(sorted({
            token for name in _inventory_names(probe_state)
            if (token := capability_token(name))
        }))
        containment_tokens = tuple(sorted({
            (capability_token(child), capability_token(parent))
            for child, parent in _inventory_containment_pairs(probe_state)
            if capability_token(child) or capability_token(parent)
        }))
        inventory_state = tuple(sorted(set(_inventory_state_markers(str(probe_state.get("inventory_text") or "")))))
        payload = json.dumps(
            {"inventory": inventory_tokens, "containment": containment_tokens, "inventory_state": inventory_state},
            sort_keys=True, separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


    saved_material_capability = {
        str(value) for value in scheduler_resume.get("material_capability_seen", []) if str(value)
    }
    if resumed and resume_kind == "native":
        material_capability_seen: set[str] = saved_material_capability
    else:
        material_capability_seen = saved_material_capability or {
            _portable_capability_signature(state) for state in state_by_sig.values()
        }
    # Forced acquisition debt is global to an equivalent gameplay opportunity,
    # not to a transient material-progress generation.  A new room elsewhere
    # must not make the same TAKE/GET spelling owed again from another save-state
    # hash with the same room + portable capability.  Older checkpoints stored
    # (generation, room, command); preserve their learned command debt by mapping
    # them into a wildcard capability bucket.
    semantic_forced_acquisition_attempts: set[tuple[str, str, str]] = set()
    for saved_attempt in scheduler_resume.get("semantic_forced_acquisition_attempts", []):
        if not isinstance(saved_attempt, list) or len(saved_attempt) != 3:
            continue
        if isinstance(saved_attempt[0], int):
            semantic_forced_acquisition_attempts.add((str(saved_attempt[1]), "legacy", str(saved_attempt[2])))
        else:
            semantic_forced_acquisition_attempts.add((str(saved_attempt[0]), str(saved_attempt[1]), str(saved_attempt[2])))
    room_service_attempts: dict[tuple[int, str], int] = {}
    durable_room_service_attempts: dict[str, int] = {}
    for saved_service in scheduler_resume.get("room_service_attempts", []):
        if not isinstance(saved_service, dict):
            continue
        service_key = str(saved_service.get("service_key") or "")
        attempts = int(saved_service.get("attempts", 0))
        room_service_attempts[(int(saved_service.get("generation", 0)), service_key)] = attempts
        if service_key:
            durable_room_service_attempts[service_key] = int(durable_room_service_attempts.get(service_key, 0)) + attempts
    # v131: topology/material generations must not renew already exhausted
    # room+capability work.  These optional fields are backward-compatible with
    # native-v3 checkpoints; old checkpoints reconstruct the durable total from
    # their complete room_service_attempts history.
    durably_exhausted_service_keys: set[str] = {
        str(v) for v in scheduler_resume.get("durably_exhausted_service_keys", []) if str(v)
    }
    # When the pathfinder cannot produce a proven movement route even though
    # canonical gameplay debt remains, the material anchor gets one ordinary
    # semantic-service turn with the complete character/device/object goal set
    # republished. This is a frontier refill, not historical-save promotion.
    material_goal_frontier_force_sig = ""
    retired_state_signatures: set[str] = {
        str(v) for v in scheduler_resume.get("retired_state_signatures", [])
        if str(v) in state_by_sig
    }

    # Purpose: Return a coarse gameplay-capability bucket for room scheduling.
    def _room_service_capability_key(probe_state: dict[str, Any], room_key: str) -> str:
        """Return a coarse gameplay-capability bucket for room scheduling.

        The room-service cap suppresses duplicate VM-state churn without merging
        materially different inventory/container/resource configurations.
        Portable capability includes normalized carried-object identity, observed
        containment/resource state, and room-local gate markers.  Exact inventory
        prose is deliberately excluded so equivalent saves do not manufacture new
        scheduler opportunities.
        """
        portable = _portable_capability_signature(probe_state)
        observation = str(probe_state.get("observation") or "").casefold()
        markers = tuple(
            marker for marker in OBJECT_STATE_WORDS
            if re.search(rf"\b{re.escape(marker)}\b", observation)
        )
        payload = json.dumps(
            {"room": room_key, "portable": portable, "markers": markers},
            sort_keys=True, separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    # States from a room that has exhausted its per-generation service budget
    # are parked here instead of being put straight back on either active
    # frontier. Requeueing them immediately allowed the preferred-frontier
    # selector to choose the same exhausted room again, producing repeated
    # room-service-yield loops. A genuine material-progress event advances the
    # generation and releases every parked state because new inventory/topology
    # can make previously exhausted work useful again.
    deferred_room_states: dict[str, list[tuple[str, bool]]] = {
        str(room_key): [(str(v[0]), bool(v[1])) for v in parked if isinstance(v, list) and len(v) == 2 and str(v[0]) in state_by_sig]
        for room_key, parked in dict(scheduler_resume.get("deferred_room_states") or {}).items()
        if isinstance(parked, list)
    }
    deferred_room_state_keys: set[tuple[str, bool]] = {
        parked for states in deferred_room_states.values() for parked in states
    }

    # Historical branch saves are deliberately NOT an executable recovery
    # reservoir anymore. The persisted scheduler has one human-style material
    # checkpoint; old speculative/branch .sav files are legacy debris only and
    # are never scanned, hydrated, or paged back into live scheduling. This makes
    # restart behavior deterministic and prevents thousands of old disk states
    # from reintroducing branch churn.
    inactive_recovery_states: dict[str, dict[str, Any]] = {}
    graph.setdefault("analysis", {})["inactive_recovery_reservoir"] = 0
    graph.setdefault("analysis", {})["disk_only_recovery_saves"] = 0

    # Room identity helpers are needed by destructive native-resume recovery
    # compaction as well as by the live scheduler below.  Keep them initialized
    # before any resume-only path can rank or diversify recovery anchors.
    # Purpose: Probe room key.
    def _probe_room_key(probe_state: dict[str, Any], fallback_sig: str = "") -> str:
        """Handle probe room key for this stage of the Interactive Fiction pipeline."""
        static_room = _static_room_for_probe(graph, probe_state)
        static_id = str((static_room or {}).get("id") or "").strip()
        if static_id:
            return f"static:{static_id}"

        # If a compiled structural room table exists, printed room titles are
        # never valid scheduler identity.  Duplicate-title geography (mazes,
        # repeated dead ends, mirrored rooms, etc.) would otherwise collapse
        # every temporarily-unresolved state into one service bucket such as
        # ``label:maze``.  Keep those states independent until exact structural
        # identity is recovered; the existing backfill/transition propagation
        # can then merge service naturally onto ``static:<room-id>``.
        has_structural_rooms = any(
            node.get("type") == "object"
            and node.get("semantic_role") == "room"
            and str(node.get("id") or "").strip()
            for node in graph.get("nodes", [])
        )
        if has_structural_rooms:
            return f"state:{fallback_sig}" if fallback_sig else "state:unknown"

        # Non-structural story formats retain the legacy printed-title grouping.
        label = _room_label(str(probe_state.get("observation") or "")).strip().casefold()
        return f"label:{label}" if label else (f"state:{fallback_sig}" if fallback_sig else "state:unknown")

    def _material_room_identity(probe_state: dict[str, Any]) -> tuple[str, str]:
        """Return durable material-discovery identity, never transient VM identity.

        Scheduler service identity and room discovery are deliberately different
        concepts.  The scheduler may need a temporary ``state:<signature>`` key
        while duplicate-title geography is unresolved, but that transient belief
        state is not a newly discovered room.  When a compiled structural room
        table exists, material room progress is therefore emitted only after an
        exact structural room ID is known.
        """
        static_room = _static_room_for_probe(graph, probe_state)
        static_id = str((static_room or {}).get("id") or "").strip()
        if static_id:
            return f"static:{static_id}", static_id

        has_structural_rooms = any(
            node.get("type") == "object"
            and node.get("semantic_role") == "room"
            and str(node.get("id") or "").strip()
            for node in graph.get("nodes", [])
        )
        if has_structural_rooms:
            return "", ""

        label = _room_label(str(probe_state.get("observation") or "")).strip()
        if not label:
            return "", ""
        return f"label:{label.casefold()}", label

    # Purpose: Handle frontier room key for this operation.
    def _frontier_room_key(queued_sig: str) -> str:
        """Handle frontier room key for this stage of the Interactive Fiction pipeline."""
        return _probe_room_key(state_by_sig[queued_sig], queued_sig)

    if resumed and resume_kind == "native":
        # A complete graph can contain thousands of historical semantic states,
        # but only a small rolling set needs to remain executable.  Preserve the
        # durable action/failure ledgers unchanged and bound only the VM recovery
        # pool.  Historical graph nodes remain in canonical_graph.json.
        ordered_recovery: list[str] = []

        # Purpose: Handle keep recovery for this operation.
        def _keep_recovery(sig: str, *, canonical: bool = False) -> None:
            """Keep one executable recovery state.

            Canonical Agatha is execution infrastructure, not a ranked recovery
            candidate.  It must survive compaction even when the current printed
            observation is ``Darkness``: darkness is precisely the kind of active
            Puzzle boundary that may need to resume.  Optional historical anchors
            retain the older darkness/terminal filtering.
            """
            sig = str(sig or "")
            if not sig or sig not in state_by_sig or sig in ordered_recovery:
                return
            if canonical:
                ordered_recovery.append(sig)
                return
            if (
                str(state_by_sig[sig].get("terminal_status") or "") != "terminal_loss"
                and _room_label(str(state_by_sig[sig].get("observation") or "")).casefold() != "darkness"
            ):
                ordered_recovery.append(sig)

        # One ordinary actor exists under the simplified traversal model.  Pin
        # its exact VM snapshot before allocating any optional recovery capacity.
        # material_anchor_signature is rollback/knowledge infrastructure only and
        # may never displace the live executable Agatha state.
        _keep_recovery(canonical_agatha_signature, canonical=True)
        _keep_recovery(resume_pending_active_sig, canonical=True)
        _keep_recovery(saved_material_anchor_sig)

        # Recovery compaction must preserve *advancing* VM anchors, not simply
        # whichever snapshots happened to be sitting in the scheduler queues at
        # interruption time.  CCA can have thousands of historical states while
        # only a small subset sit on compiled found/unfound geographic boundaries.
        # v327 bounded the save pool correctly but could retain 32 already-serviced
        # states and discard the exact snapshots that still owned unseen structural
        # exits.  The next resume then validated one save, immediately reached a
        # scheduler fixed point, and appeared dead while writing its final checkpoint.
        #
        # Rank every still-restorable state by hard structural work *before* any
        # snapshots are deleted.  These anchors are the first occupants of the
        # bounded pool.  Queue/current-state continuity remains the second priority,
        # followed by a few deep/capability-rich parked states for puzzle recovery.
        observed_for_recovery = _observed_static_room_ids(graph)

        # Reserve recovery capacity by authoritative *boundary room* before looking
        # at state-local unresolved-direction debt.  A saved state can have no
        # remaining generic direction probes while its physical room still borders
        # an unseen compiled destination.  v334 correctly detected that canonical
        # debt at fixed point, but v333's prior destructive compaction had retained
        # zero such geographic anchors.  Keep at least one strong restorable state
        # for each observed room on the found/unfound structural boundary so future
        # recovery can actually execute the canonical obligations it detects.
        boundary_weight_by_room: dict[str, int] = {}
        for region in _canonical_unfound_regions(graph, observed_for_recovery):
            region_weight = (
                int(region.get("size") or 0) * 1000
                + int(region.get("object_count") or 0) * 120
                + int(region.get("boundary_count") or 0) * 25
            )
            for boundary_edge in region.get("boundary_edges", []):
                source_room = str(boundary_edge.get("from") or "").strip()
                if source_room:
                    boundary_weight_by_room[source_room] = max(
                        boundary_weight_by_room.get(source_room, 0), region_weight
                    )
        for structural_edge in graph.get("edges", []):
            if str(structural_edge.get("type") or "") != "structural_exit":
                continue
            source_room = str(structural_edge.get("from") or "").strip()
            target_room = str(structural_edge.get("to") or "").strip()
            if (
                source_room
                and target_room
                and target_room not in observed_for_recovery
                and not is_guarded_orphan_room(graph, target_room)
                and _structural_exit_status(graph, structural_edge) != "runtime_unconfirmed"
            ):
                boundary_weight_by_room[source_room] = (
                    boundary_weight_by_room.get(source_room, 0) + 10000
                )

        best_boundary_state: dict[str, tuple[int, int, int, int, str]] = {}
        for candidate_sig, candidate_state in state_by_sig.items():
            if str(candidate_state.get("terminal_status") or "") == "terminal_loss":
                continue
            if _room_label(str(candidate_state.get("observation") or "")).casefold() == "darkness":
                continue
            room_id = str(candidate_state.get("structural_room_id") or "").strip()
            if room_id not in boundary_weight_by_room:
                continue
            rank = (
                -int(boundary_weight_by_room.get(room_id, 0)),
                -(_probe_light_capability_score(graph, candidate_state) if _portable_light_still_needed(graph) else 0),
                -len(_inventory_names(candidate_state)),
                -len(candidate_state.get("path", [])),
                str(candidate_sig),
            )
            prior = best_boundary_state.get(room_id)
            if prior is None or rank < prior:
                best_boundary_state[room_id] = rank

        boundary_recovery_signatures: set[str] = set()
        for _weight, _light_rank, _inv_rank, _depth_rank, candidate_sig in sorted(best_boundary_state.values()):
            if len(ordered_recovery) >= MAX_RECOVERY_ANCHORS:
                break
            _keep_recovery(candidate_sig)
            boundary_recovery_signatures.add(candidate_sig)

        # Older checkpoints may already have lost every save *on* a canonical
        # found/unfound boundary.  Do not give up in that case: interpreter-proven
        # room routes are durable traversal evidence, so retain the nearest saved
        # VM state that can walk back to each boundary room.  This makes recovery
        # self-healing even after an earlier version destructively compacted away
        # the exact boundary snapshot.
        reverse_proven_for_recovery: dict[str, list[str]] = {}
        for route_rec in graph.get("analysis", {}).get("proven_room_routes", []) or []:
            route_src = str(route_rec.get("from") or "").strip()
            route_dst = str(route_rec.get("to") or "").strip()
            route_cmd = re.sub(r"\s+", " ", str(route_rec.get("command") or "")).strip()
            if route_src and route_dst and route_cmd:
                reverse_proven_for_recovery.setdefault(route_dst, []).append(route_src)

        route_distance_to_boundary: dict[str, int] = {}
        for boundary_room in boundary_weight_by_room:
            distances = {boundary_room: 0}
            work = deque([boundary_room])
            while work:
                route_dst = work.popleft()
                next_distance = distances[route_dst] + 1
                for route_src in reverse_proven_for_recovery.get(route_dst, []):
                    if route_src in distances:
                        continue
                    distances[route_src] = next_distance
                    work.append(route_src)
            for route_room, route_distance in distances.items():
                prior_distance = route_distance_to_boundary.get(route_room)
                if prior_distance is None or route_distance < prior_distance:
                    route_distance_to_boundary[route_room] = route_distance

        routed_boundary_recovery_signatures: set[str] = set()
        routed_candidates: list[tuple[int, int, int, str, str]] = []
        for candidate_sig, candidate_state in state_by_sig.items():
            if str(candidate_state.get("terminal_status") or "") == "terminal_loss":
                continue
            if _room_label(str(candidate_state.get("observation") or "")).casefold() == "darkness":
                continue
            room_id = str(candidate_state.get("structural_room_id") or "").strip()
            if not room_id:
                inferred_room = _static_room_for_probe(graph, candidate_state)
                room_id = str((inferred_room or {}).get("id") or "").strip()
                if room_id:
                    candidate_state["structural_room_id"] = room_id
            route_distance = route_distance_to_boundary.get(room_id) if room_id else None
            if route_distance is None:
                continue
            routed_candidates.append((
                int(route_distance),
                -len(_inventory_names(candidate_state)),
                -len(candidate_state.get("path", [])),
                str(candidate_sig),
                str(room_id),
            ))
        # Recovery anchors represent geography, not historical state churn.
        # Keep at most two routed capability variants from any physical room;
        # otherwise a room such as Outside Grate can consume the entire bounded
        # pool and the scheduler simply services dozens of equivalent snapshots.
        routed_room_counts: dict[str, int] = {}
        for _route_distance, _inv_rank, _depth_rank, candidate_sig, room_id in sorted(routed_candidates):
            if len(ordered_recovery) >= MAX_RECOVERY_ANCHORS:
                break
            if routed_room_counts.get(room_id, 0) >= 2:
                continue
            before = len(ordered_recovery)
            _keep_recovery(candidate_sig)
            if len(ordered_recovery) != before:
                routed_room_counts[room_id] = routed_room_counts.get(room_id, 0) + 1
                routed_boundary_recovery_signatures.add(candidate_sig)

        geographic_recovery_candidates: list[tuple[int, int, int, str, str]] = []
        for candidate_sig, candidate_state in state_by_sig.items():
            if str(candidate_state.get("terminal_status") or "") == "terminal_loss":
                continue
            if _room_label(str(candidate_state.get("observation") or "")).casefold() == "darkness":
                continue
            obligations = _unvisited_structural_direction_obligations(
                graph, candidate_state, observed_static_ids=observed_for_recovery
            )
            if not obligations:
                continue
            candidate_room_id = str(candidate_state.get("structural_room_id") or "").strip()
            if not candidate_room_id:
                inferred_room = _static_room_for_probe(graph, candidate_state)
                candidate_room_id = str((inferred_room or {}).get("id") or "").strip()
            geographic_recovery_candidates.append((
                -len(obligations),
                -len(_inventory_names(candidate_state)),
                -len(candidate_state.get("path", [])),
                str(candidate_sig),
                candidate_room_id or _frontier_room_key(str(candidate_sig)),
            ))
        geographic_room_counts: dict[str, int] = {}
        for _owed_rank, _inv_rank, _depth_rank, candidate_sig, candidate_room_key in sorted(geographic_recovery_candidates):
            if len(ordered_recovery) >= MAX_RECOVERY_ANCHORS:
                break
            if geographic_room_counts.get(candidate_room_key, 0) >= 2:
                continue
            before = len(ordered_recovery)
            _keep_recovery(candidate_sig)
            if len(ordered_recovery) != before:
                geographic_room_counts[candidate_room_key] = geographic_room_counts.get(candidate_room_key, 0) + 1

        # If the exact structural-debt helper cannot identify an advancing anchor,
        # do not let compaction collapse onto whichever serviced states happened
        # to be queued at interruption time.  Preserve broad physical-room
        # coverage instead.  This is especially important for older checkpoints
        # whose structural_room_id attribution is incomplete: those states can
        # still restore and walk, and a diverse anchor pool lets runtime probing
        # rediscover the missing exact identity.
        if not geographic_recovery_candidates:
            diverse_by_room: dict[str, list[tuple[int, int, str]]] = {}
            for candidate_sig, candidate_state in state_by_sig.items():
                if str(candidate_state.get("terminal_status") or "") == "terminal_loss":
                    continue
                if _room_label(str(candidate_state.get("observation") or "")).casefold() == "darkness":
                    continue
                room_id = str(candidate_state.get("structural_room_id") or "").strip()
                if room_id:
                    room_key = f"static:{room_id}"
                else:
                    room_key = _frontier_room_key(str(candidate_sig))
                diverse_by_room.setdefault(room_key, []).append((
                    -len(_inventory_names(candidate_state)),
                    -len(candidate_state.get("path", [])),
                    str(candidate_sig),
                ))
            # Round-robin rooms before taking a second state from any room.  That
            # makes a 32-save pool represent geography instead of historical
            # capability churn in one or two rooms.
            ranked_rooms = sorted(
                (min(members), room_key, sorted(members))
                for room_key, members in diverse_by_room.items() if members
            )
            depth_index = 0
            while len(ordered_recovery) < MAX_RECOVERY_ANCHORS:
                added = False
                for _best, _room_key, members in ranked_rooms:
                    if depth_index < len(members):
                        _keep_recovery(members[depth_index][2])
                        added = True
                        if len(ordered_recovery) >= MAX_RECOVERY_ANCHORS:
                            break
                if not added:
                    break
                depth_index += 1

        _keep_recovery(resume_pending_active_sig)
        current_node_for_recovery = str(session.get("current_node") or "")
        if current_node_for_recovery.startswith("state:"):
            _keep_recovery(current_node_for_recovery.split(":", 1)[1])
        for sig in list(queue):
            _keep_recovery(sig)
        for sig in list(fallback_queue):
            _keep_recovery(sig)
        # If the live scheduler has fewer than the configured anchor budget, add
        # only a few parked states, preferring deeper/capability-rich snapshots.
        parked_candidates = []
        for parked in deferred_room_states.values():
            for sig, is_fallback in parked:
                if sig not in state_by_sig:
                    continue
                state = state_by_sig[sig]
                parked_candidates.append((
                    -len(_inventory_names(state)),
                    -len(state.get("path", [])),
                    str(sig), bool(is_fallback),
                ))
        for _inv_rank, _depth_rank, sig, _is_fallback in sorted(parked_candidates):
            if len(ordered_recovery) >= MAX_RECOVERY_ANCHORS:
                break
            _keep_recovery(sig)
        if not ordered_recovery:
            for sig, state in state_by_sig.items():
                _keep_recovery(sig)
                if ordered_recovery:
                    break

        # v339: recovery capacity is allocated by *physical room*, not by an
        # arbitrary global slice.  Keep two executable anchors for every room
        # represented by a viable saved VM state, then admit up to two more only
        # when they add a genuinely different portable puzzle capability.  This
        # preserves broad geography (CCA currently has ~108 observed rooms) while
        # retaining useful inventory/container variants without allowing one room
        # such as Outside Grate to monopolize the active pool.  The configured
        # MAX_RECOVERY_ANCHORS remains only a safety ceiling; with the default 512
        # it comfortably covers four anchors for 108 rooms (432 total).
        # Purpose: Handle recovery physical room key for this operation.
        def _recovery_physical_room_key(sig: str) -> str:
            """Handle recovery physical room key for this stage of the Interactive Fiction pipeline."""
            state = state_by_sig[sig]
            room_id = str(state.get("structural_room_id") or "").strip()
            if not room_id:
                inferred_room = _static_room_for_probe(graph, state)
                room_id = str((inferred_room or {}).get("id") or "").strip()
                if room_id:
                    state["structural_room_id"] = room_id
            return f"static:{room_id}" if room_id else _frontier_room_key(sig)

        priority_order = list(ordered_recovery)
        priority_seen = set(priority_order)
        remaining_viable = []
        for sig, state in state_by_sig.items():
            if sig in priority_seen:
                continue
            if str(state.get("terminal_status") or "") == "terminal_loss":
                continue
            if _room_label(str(state.get("observation") or "")).casefold() == "darkness":
                continue
            remaining_viable.append((
                -len(_inventory_names(state)),
                -len(state.get("path", [])),
                str(sig),
            ))
        priority_order.extend(sig for _inv, _depth, sig in sorted(remaining_viable))

        room_members: dict[str, list[str]] = {}
        room_first_rank: dict[str, int] = {}
        for rank_index, sig in enumerate(priority_order):
            if sig not in state_by_sig:
                continue
            room_key = _recovery_physical_room_key(sig)
            room_members.setdefault(room_key, []).append(sig)
            room_first_rank.setdefault(room_key, rank_index)

        ranked_room_keys = sorted(room_members, key=lambda key: (room_first_rank.get(key, 10**9), key))
        balanced_recovery: list[str] = []
        balanced_seen: set[str] = set()

        # Baseline: two anchors from every represented physical room before any
        # room receives a third.  This guarantees geographic breadth.
        for depth_index in range(2):
            for room_key in ranked_room_keys:
                members = room_members[room_key]
                if depth_index >= len(members):
                    continue
                sig = members[depth_index]
                if sig in balanced_seen:
                    continue
                balanced_recovery.append(sig)
                balanced_seen.add(sig)
                if len(balanced_recovery) >= MAX_RECOVERY_ANCHORS:
                    break
            if len(balanced_recovery) >= MAX_RECOVERY_ANCHORS:
                break

        # Diversity: a third/fourth state is worthwhile only if it contributes a
        # portable capability signature not already represented for that room.
        if len(balanced_recovery) < MAX_RECOVERY_ANCHORS:
            room_capabilities: dict[str, set[str]] = {}
            room_counts: dict[str, int] = {}
            for sig in balanced_recovery:
                room_key = _recovery_physical_room_key(sig)
                room_counts[room_key] = room_counts.get(room_key, 0) + 1
                room_capabilities.setdefault(room_key, set()).add(
                    _portable_capability_signature(state_by_sig[sig])
                )
            for room_key in ranked_room_keys:
                if len(balanced_recovery) >= MAX_RECOVERY_ANCHORS:
                    break
                for sig in room_members[room_key]:
                    if sig in balanced_seen:
                        continue
                    if room_counts.get(room_key, 0) >= 4:
                        break
                    capability = _portable_capability_signature(state_by_sig[sig])
                    if capability in room_capabilities.setdefault(room_key, set()):
                        continue
                    balanced_recovery.append(sig)
                    balanced_seen.add(sig)
                    room_counts[room_key] = room_counts.get(room_key, 0) + 1
                    room_capabilities[room_key].add(capability)
                    if len(balanced_recovery) >= MAX_RECOVERY_ANCHORS:
                        break

        ordered_recovery = balanced_recovery
        recovery_set = set(ordered_recovery)
        recovery_room_counts: dict[str, int] = {}
        for sig in ordered_recovery:
            key = _recovery_physical_room_key(sig)
            recovery_room_counts[key] = recovery_room_counts.get(key, 0) + 1
        graph.setdefault("analysis", {})["recovery_anchor_rooms"] = len(recovery_room_counts)
        graph["analysis"]["recovery_anchor_room_min"] = min(recovery_room_counts.values(), default=0)
        graph["analysis"]["recovery_anchor_room_max"] = max(recovery_room_counts.values(), default=0)
        before_states = len(state_by_sig)
        before_deferred = len(deferred_room_state_keys)

        # Historical semantic states remain in canonical_graph.json and are no
        # longer executable branches, but their VM snapshots are preserved.
        # Compaction is a scheduling/memory operation only: it removes states
        # from state_by_sig and the active queues without destroying rollback
        # material on disk.  This keeps the runtime pool bounded while allowing
        # a later structural-recovery pass (or manual rollback) to resurrect a
        # branch if new evidence shows that it was still geographically useful.
        retired_now = [sig for sig in list(state_by_sig) if sig not in recovery_set]
        preserved_retired_saves = 0
        for retired_sig in retired_now:
            retired_state = state_by_sig.pop(retired_sig, None) or {}
            retired_snapshot = Path(str(retired_state.get("snapshot") or ""))
            if retired_snapshot.is_file():
                preserved_retired_saves += 1
                # Preserve both bytes and metadata.  The state leaves only the
                # active scheduler; it remains eligible for later recovery.
                inactive_recovery_states[retired_sig] = dict(retired_state)
        removed_recovery_saves = 0
        retired_state_signatures.intersection_update(recovery_set)
        queue = deque(sig for sig in queue if sig in recovery_set)
        fallback_queue = deque(sig for sig in fallback_queue if sig in recovery_set)
        fallback_queued = set(fallback_queue)

        # Native resume keeps historical VM snapshots as *knowledge/recovery*
        # anchors only.  They are not alternate executable Agathas.  Older resume
        # compaction promoted every retained geographic anchor into ``queue``; on
        # a mature graph that produced ~100 runnable historical states immediately
        # after restart.  The scheduler then spent its turns demoting historical
        # picks while the actual canonical VM sat idle, which is exactly the
        # live!=rollback_anchor / scheduled=False stall pattern.
        #
        # Preserve the broad recovery pool in ``state_by_sig`` so pathfinding and
        # specialist evidence can still learn from it, but executable ownership
        # begins from exactly one state: Agatha's canonical live checkpoint.
        geographic_recovery_set = (
            {entry[3] for entry in geographic_recovery_candidates}
            | boundary_recovery_signatures
            | routed_boundary_recovery_signatures
        )
        promoted_recovery_geography = 0
        canonical_resume_sig = str(canonical_agatha_signature or "").strip()
        if canonical_resume_sig not in recovery_set:
            canonical_resume_sig = (
                current_node_for_recovery.split(":", 1)[1]
                if current_node_for_recovery.startswith("state:") else ""
            )
        if canonical_resume_sig not in recovery_set and ordered_recovery:
            canonical_resume_sig = ordered_recovery[0]
        queue = deque([canonical_resume_sig]) if canonical_resume_sig in recovery_set else deque()
        fallback_queue = deque()
        fallback_queued = set()
        deferred_room_states = {}
        deferred_room_state_keys = set()
        if canonical_resume_sig in recovery_set:
            canonical_agatha_signature = canonical_resume_sig
            graph.setdefault("analysis", {})["canonical_agatha_signature"] = canonical_agatha_signature
            session["current_node"] = str(
                state_by_sig[canonical_resume_sig].get("id") or f"state:{canonical_resume_sig}"
            )
            resume_pending_active_sig = canonical_resume_sig
            resume_pending_active_fallback = False
        graph.setdefault("analysis", {})["recovery_anchor_limit"] = MAX_RECOVERY_ANCHORS
        graph["analysis"]["recovery_anchor_count"] = len(recovery_set)
        graph["analysis"]["historical_states_nonrunnable"] = max(0, before_states - len(recovery_set))
        graph["analysis"]["recovery_saves_retired_on_resume"] = removed_recovery_saves
        graph["analysis"]["recovery_saves_preserved_but_inactive_on_resume"] = preserved_retired_saves
        print(
            f"[interactive_fiction] resume recovery anchors bounded story={graph.get('story_id')} "
            f"states={before_states}->{len(state_by_sig)} frontier={len(queue)} fallback={len(fallback_queue)} "
            f"deferred={before_deferred}->{len(deferred_room_state_keys)} saves_retired={removed_recovery_saves} "
            f"saves_preserved_inactive={preserved_retired_saves} "
            f"rooms_represented={len(recovery_room_counts)} per_room={min(recovery_room_counts.values(), default=0)}-{max(recovery_room_counts.values(), default=0)} "
            f"geographic_anchors={len(recovery_set & geographic_recovery_set)} "
            f"geographic_promoted={promoted_recovery_geography} "
            f"canonical_executable={str(canonical_agatha_signature or '')[:16]!r} "
            f"attempts_preserved={len(attempted_keys)}",
            flush=True,
        )
        # The bounded pool is a destructive resume migration: thousands of old
        # VM save files may just have been retired. Persist the repaired native
        # checkpoint *before* executing another command. The ordinary
        # checkpoint("resume") call below intentionally skips when durable
        # visuals already exist, which is correct for a lossless resume but was
        # wrong after this one-time compaction: an interrupt in that window left
        # automated_traversal.json pointing at save files we had already deleted.
        checkpoint("resume_recovery_compacted", quick=True)
    graph["analysis"]["material_progress_generation"] = material_progress_generation
    graph["analysis"]["semantic_revisit_suppression"] = True

    if not (resumed and resume_kind == "native") and not material_rooms_seen:
        material_rooms_seen = {
            room_key
            for existing_sig, existing_state in state_by_sig.items()
            for room_key, _room_detail in (_material_room_identity(existing_state),)
            if room_key
        }


    # Purpose: Handle current room service attempts for this operation.
    def _current_room_service_attempts(room_key: str, capability_key: str | None = None) -> int:
        """Handle current room service attempts for this stage of the Interactive Fiction pipeline."""
        bucket = capability_key or serviced_room_capability_key
        if not bucket:
            return 0
        service_key = f"{room_key}|{bucket}"
        committed = int(durable_room_service_attempts.get(service_key, 0))
        if room_key == serviced_room_key and bucket == serviced_room_capability_key:
            committed += max(0, len(attempted_keys) - serviced_room_attempt_start)
        return committed

    # Purpose: Handle commit current room service for this operation.
    def _commit_current_room_service() -> None:
        """Handle commit current room service for this stage of the Interactive Fiction pipeline."""
        nonlocal serviced_room_attempt_start
        if not serviced_room_key or not serviced_room_capability_key:
            serviced_room_attempt_start = len(attempted_keys)
            return
        service_key = f"{serviced_room_key}|{serviced_room_capability_key}"
        key = (material_progress_generation, service_key)
        delta = max(0, len(attempted_keys) - serviced_room_attempt_start)
        room_service_attempts[key] = int(room_service_attempts.get(key, 0)) + delta
        durable_room_service_attempts[service_key] = int(durable_room_service_attempts.get(service_key, 0)) + delta
        if durable_room_service_attempts[service_key] >= room_service_attempt_budget:
            durably_exhausted_service_keys.add(service_key)
        serviced_room_attempt_start = len(attempted_keys)

    # Purpose: Register material progress.
    def _register_material_progress(kind: str, detail: str) -> None:
        """Handle register material progress for this stage of the Interactive Fiction pipeline."""
        nonlocal material_progress_generation, serviced_room_key, serviced_room_capability_key, serviced_room_attempt_start, sequence, material_anchor_signature, last_room_discovery_attempt, pathfinder_retry_nonce, specialist_expedition_key
        nonlocal material_progress_attempt_start, solve_phase_hypothesis_id, solve_phase_generation, solve_phase_attempt_start, solve_phase_hypothesis_attempt_start, solve_phase_rotated_ids, solve_phase_no_action_states, solve_phase_no_action_streak
        nonlocal pathfinder_expedition_kind, pathfinder_expedition_target, pathfinder_expedition_route, pathfinder_expedition_source_sig, pathfinder_expedition_material_generation
        _commit_current_room_service()
        material_progress_generation += 1
        graph["analysis"]["material_progress_generation"] = material_progress_generation
        learning_store.learn(
            source="Agatha", kind=str(kind or "material_progress"),
            statement=str(detail or kind or "Material progress"),
            learning_key=f"agatha:{kind}:{detail}",
            context={"material_generation": int(material_progress_generation)},
        )
        material_progress_attempt_start = len(attempted_keys)
        # Material progress is not, by itself, a reason to abandon a puzzle.
        # A multi-stage hypothesis (grow a plant, alter a blocker, descend a
        # stateful connection) must retain scheduler ownership until its linked
        # discovery objective is solved, becomes non-viable, or exhausts its
        # bounded genuine hypothesis attempts.  Refresh the generation and
        # clear only rotations from the previous world state.
        solve_phase_generation = int(material_progress_generation)
        solve_phase_attempt_start = len(attempted_keys)
        solve_phase_rotated_ids.clear()
        solve_phase_no_action_states.clear()
        solve_phase_no_action_streak = 0
        current_hyp = next((
            hyp for hyp in _active_clue_hypotheses(graph)
            if str(hyp.get("id") or "") == solve_phase_hypothesis_id
        ), None) if solve_phase_hypothesis_id else None
        solve_phase_hypothesis_attempt_start = int((current_hyp or {}).get("attempts") or 0)
        graph.setdefault("analysis", {})["solve_phase"] = {
            "active": bool(current_hyp),
            "reason": "objective_progress" if current_hyp else "material_progress",
            "generation": int(material_progress_generation),
            "hypothesis_id": str((current_hyp or {}).get("id") or ""),
            "verb": str((current_hyp or {}).get("verb") or ""),
            "target": str((current_hyp or {}).get("target") or ""),
            "room": str((current_hyp or {}).get("room") or ""),
        }
        pathfinder_expedition_kind = ""
        pathfinder_expedition_target = ""
        pathfinder_expedition_route = ()
        pathfinder_expedition_source_sig = ""
        pathfinder_expedition_material_generation = int(material_progress_generation)
        # Agatha's authoritative material stream and the specialist streams are
        # intentionally independent.  A canonical material promotion MUST NOT
        # destroy or re-root Perot/Holmes/Watson: each specialist continues from
        # its own private Quetzal save lineage.  Their observations may inform
        # planning, but only Agatha's authoritative lane can change ground truth.
        with specialist_live_lock:
            for specialist_slot in specialist_expedition_slots.values():
                specialist_slot["agatha_material_generation"] = int(material_progress_generation)
        # The definitive restore point changed. All speculative workers from the
        # previous generation are now invalid, even if their subprocess finishes
        # successfully later. They may clean themselves up, but they cannot commit.
        stale_probe_count = _invalidate_stale_gameplay_probes()
        if stale_probe_count:
            graph.setdefault("analysis", {})["stale_gameplay_probes_invalidated"] = int(
                graph.setdefault("analysis", {}).get("stale_gameplay_probes_invalidated") or 0
            ) + stale_probe_count

        # Pin restart recovery to the exact live state that just produced the
        # material achievement. This is the definitive human-style save point.
        # Recovery follows Agatha's authoritative execution lineage, never the
        # presentation/session pointer. Speculative probes and specialist knowledge
        # can discover material facts without moving the canonical VM. Using
        # session.current_node here allowed such discoveries to become recovery
        # anchors and later compete with the real player state.
        current_material_sig = str(_current_live_state_signature() or "")
        if current_material_sig in state_by_sig:
            material_anchor_signature = current_material_sig
            graph.setdefault("analysis", {})["material_anchor_signature"] = material_anchor_signature
            last_room_discovery_attempt = len(attempted_keys)
            graph["analysis"]["attempts_since_last_room"] = 0

        # The player has achieved something material, so old route aversion no
        # longer applies. Start this new save point with a clean exploration
        # slate while retaining all durable semantic/topology learning elsewhere.
        pathfinder_retry_history.clear()
        pathfinder_retry_nonce = 0
        graph.setdefault("analysis", {})["pathfinder_retry_memory_entries"] = 0
        serviced_room_key = ""
        serviced_room_capability_key = ""
        serviced_room_attempt_start = len(attempted_keys)

        # A new capability/topology generation is exactly when an exhausted room
        # deserves another chance. Restore its parked states once, preserving
        # the frontier class they came from.
        if deferred_room_states:
            released = 0
            survivors: dict[str, list[tuple[str, bool]]] = {}
            # Material progress should reopen old capability states, but releasing
            # the entire parked history at once recreates the resume bounce.  Admit
            # at most one useful deferred snapshot per room per generation.
            for deferred_key, parked in list(deferred_room_states.items()):
                released_for_room = False
                for parked_sig, parked_fallback in parked:
                    parked_key = (parked_sig, parked_fallback)
                    if parked_sig not in state_by_sig or parked_sig in retired_state_signatures:
                        deferred_room_state_keys.discard(parked_key)
                        continue
                    parked_room_key = _frontier_room_key(parked_sig)
                    parked_capability_key = _room_service_capability_key(state_by_sig[parked_sig], parked_room_key)
                    parked_service_key = f"{parked_room_key}|{parked_capability_key}"
                    if (parked_service_key in durably_exhausted_service_keys
                            and _state_unresolved_direction_work(parked_sig) <= 0
                            and _state_unvisited_structural_work(parked_sig) <= 0):
                        deferred_room_state_keys.discard(parked_key)
                        continue
                    if released_for_room:
                        survivors.setdefault(deferred_key, []).append(parked_key)
                        continue
                    admitted = False
                    if parked_fallback:
                        if parked_sig not in fallback_queued:
                            fallback_queue.append(parked_sig)
                            fallback_queued.add(parked_sig)
                            admitted = True
                    elif parked_sig not in queue:
                        queue.append(parked_sig)
                        admitted = True
                    if admitted:
                        deferred_room_state_keys.discard(parked_key)
                        released += 1
                        released_for_room = True
                    else:
                        survivors.setdefault(deferred_key, []).append(parked_key)
            deferred_room_states.clear()
            deferred_room_states.update(survivors)
            graph["analysis"]["room_service_deferred_states"] = len(deferred_room_state_keys)
            if released:
                graph["analysis"]["room_service_deferred_releases"] = int(
                    graph["analysis"].get("room_service_deferred_releases") or 0
                ) + released
        session["events"].append({
            "sequence": sequence,
            "type": "material_progress",
            "generation": material_progress_generation,
            "kind": kind,
            "detail": detail,
        })
        sequence += 1
        print(
            f"[interactive_fiction] material progress story={graph.get('story_id')} "
            f"generation={material_progress_generation} kind={kind} detail={detail!r}",
            flush=True,
        )

    # Purpose: Handle pop different room for this operation.
    def _pop_different_room(q: deque[str], current_room_key: str) -> str | None:
        """Handle pop different room for this stage of the Interactive Fiction pipeline."""
        for index, queued_sig in enumerate(q):
            queued_room_key = _frontier_room_key(queued_sig)
            if queued_room_key == current_room_key:
                continue
            if queued_sig in retired_state_signatures:
                continue
            queued_capability_key = _room_service_capability_key(state_by_sig[queued_sig], queued_room_key)
            queued_service_key = f"{queued_room_key}|{queued_capability_key}"
            # Durable exhaustion survives topology/material generations. Only
            # unresolved standard-direction work can override it.
            if ((queued_service_key in durably_exhausted_service_keys
                    or _current_room_service_attempts(queued_room_key, queued_capability_key) >= room_service_attempt_budget)
                    and _state_unresolved_direction_work(queued_sig) <= 0
                    and _state_unvisited_structural_work(queued_sig) <= 0):
                continue
            if index == 0:
                return q.popleft()
            q.rotate(-index)
            chosen = q.popleft()
            q.rotate(index)
            return chosen
        return None

    # Cache only graph-wide facts used by unresolved-direction counting.
    # This does NOT cache per-state eligibility: exact (state-id, action) attempts
    # are still checked live every call, so character/object/world-state behavior
    # is unchanged.
    unresolved_proven_route_count = -1
    unresolved_proven_dirs_by_room: dict[str, set[str]] = {}

    # Purpose: Count unresolved standard directions for one exact saved state.
    def _state_unresolved_direction_work(queued_sig: str) -> int:
        """Count unresolved standard directions for one exact saved state.

        Semantics are identical to the earlier implementation.  The old version
        rebuilt structural direction ordering and rescanned all proven routes for
        every saved state.  Because the final de-duplicated action set always
        contains all canonical DIRECTIONS, unresolved *count* depends only on:
        exact room, room-proven directions, and this exact state's attempted
        direction keys.  Cache the room-proven portion and keep the exact-state
        test live.
        """
        nonlocal unresolved_proven_route_count, unresolved_proven_dirs_by_room
        probe_state = state_by_sig.get(queued_sig)
        if not probe_state:
            return 0
        source_state_id = str(probe_state.get("id") or "")
        if not source_state_id:
            return 0

        routes = graph.get("analysis", {}).get("proven_room_routes", []) or []
        if len(routes) != unresolved_proven_route_count:
            rebuilt: dict[str, set[str]] = {}
            for rec in routes:
                room_id = str(rec.get("from") or "").strip()
                direction = _canonical_direction_from_action(str(rec.get("command") or ""))
                if room_id and direction in DIRECTIONS:
                    rebuilt.setdefault(room_id, set()).add(direction)
            unresolved_proven_dirs_by_room = rebuilt
            unresolved_proven_route_count = len(routes)

        room_id = str(probe_state.get("structural_room_id") or "").strip()
        if not room_id:
            room = _static_room_for_probe(graph, probe_state)
            room_id = str((room or {}).get("id") or "").strip()
        proven = unresolved_proven_dirs_by_room.get(room_id, set()) if room_id else set()

        return sum(
            1 for direction in DIRECTIONS
            if direction not in proven
            and (source_state_id, direction) not in attempted_keys
        )

    # Purpose: Count compiled neighbors whose exact structural destination is unseen.
    def _state_unvisited_structural_work(
        queued_sig: str,
        observed_static_ids: set[str] | None = None,
    ) -> int:
        """Count compiled neighbors whose exact structural destination is unseen.

        This is stronger than unresolved-direction work: a direction may already
        have produced some proven runtime route while its compiled destination is
        still unreached. Those states must bypass room-service retirement until
        the hard geographic obligation gate has serviced them.
        """
        probe_state = state_by_sig.get(queued_sig)
        if not probe_state:
            return 0
        return len(
            _unvisited_structural_direction_obligations(
                graph,
                probe_state,
                observed_static_ids=observed_static_ids,
            )
        )

    # A resumed checkpoint can predate newly recovered structural exits.  The
    # old scheduler may therefore remember ``(state, direction)`` as attempted
    # even though the canonical structural edge is still untried and its exact
    # destination has never been observed.  That is precisely how individual
    # same-title maze cells can remain purple while their attached Dead End is
    # never entered.  Repair this once at resume: reopen only directions whose
    # exact structural destination is still unseen, then put the owning exact
    # state back on the geographic frontier.  Never merge by printed room name.
    if resumed and resume_kind != "native":
        observed_structural_ids = {
            str(state.get("structural_room_id") or "").strip()
            for state in state_by_sig.values()
            if str(state.get("structural_room_id") or "").strip()
        }
        reopened_geographic: list[str] = []
        reopened_direction_attempts = 0
        for queued_sig, probe_state in state_by_sig.items():
            source_id = str(probe_state.get("id") or "")
            room = _static_room_for_probe(graph, probe_state)
            room_id = str((room or {}).get("id") or "").strip()
            if not source_id or not room_id:
                continue
            owes_unseen = False
            for structural_edge in graph.get("edges", []):
                if structural_edge.get("type") != "structural_exit":
                    continue
                if str(structural_edge.get("from") or "") != room_id:
                    continue
                destination_id = str(structural_edge.get("to") or "").strip()
                direction = str(structural_edge.get("action") or "").casefold().strip()
                if direction not in DIRECTIONS or not destination_id or destination_id in observed_structural_ids:
                    continue
                if _structural_exit_status(graph, structural_edge) == "verified":
                    continue
                owes_unseen = True
                attempt_key = (source_id, direction)
                if attempt_key in attempted_keys:
                    attempted_keys.discard(attempt_key)
                    reopened_direction_attempts += 1
            if not owes_unseen:
                continue
            retired_state_signatures.discard(queued_sig)
            if queued_sig in fallback_queued:
                try:
                    fallback_queue.remove(queued_sig)
                except ValueError:
                    pass
                fallback_queued.discard(queued_sig)
            if queued_sig not in queue:
                queue.appendleft(queued_sig)
            reopened_geographic.append(queued_sig)
        if reopened_geographic:
            # Repair changes the executable frontier and may remove stale
            # attempted-key entries.  Any persisted critical-recovery cadence
            # belongs to the pre-repair scheduler topology and must not suppress
            # an immediate recovery pass in the repaired epoch.
            graph.setdefault("analysis", {}).pop("critical_rebuild_epoch", None)
            graph.setdefault("analysis", {}).pop("critical_rebuild_bucket", None)
            graph.setdefault("analysis", {}).pop("authoritative_frontier_rebuild_attempt", None)
            print(
                f"[interactive_fiction] resume geographic closure repair story={graph.get('story_id')} "
                f"states={len(reopened_geographic)} attempts={reopened_direction_attempts}",
                flush=True,
            )

    # Purpose: Incrementally promote states that still owe directional closure.
    def _promote_geographic_closure_states(limit: int = 16, scan_limit: int = 64) -> int:
        """Incrementally promote states that still owe directional closure.

        v131 synchronously inspected the entire fallback/deferred backlog on every
        critical rebalance.  Once a traversal had hundreds of saved states and
        thousands of transitions, each unresolved-direction test became expensive
        enough that a rebalance could pause the crawler for many seconds.  Keep
        the same prioritization semantics, but inspect only a bounded rotating
        slice per pass.  The cursor advances through the complete preserved pool,
        so repeated critical rebalances eventually cover all backlog entries
        without one large stop-the-world scan.
        """
        started = time.monotonic()
        candidates: list[tuple[int, int, int, str, str, str, bool]] = []
        seen_buckets: set[str] = set()
        pool: list[tuple[str, str, bool]] = [
            (queued_sig, "fallback", True) for queued_sig in list(fallback_queue)
        ]
        for deferred_room_key, parked in deferred_room_states.items():
            for queued_sig, was_fallback in list(parked):
                pool.append((queued_sig, str(deferred_room_key), bool(was_fallback)))

        pool_size = len(pool)
        if not pool_size:
            graph.setdefault("analysis", {})["critical_geographic_rebalance_cursor"] = 0
            return 0

        analysis = graph.setdefault("analysis", {})
        cursor = int(analysis.get("critical_geographic_rebalance_cursor") or 0) % pool_size
        bounded_scan = max(1, min(int(scan_limit), pool_size))
        selected = [pool[(cursor + offset) % pool_size] for offset in range(bounded_scan)]
        analysis["critical_geographic_rebalance_cursor"] = (cursor + bounded_scan) % pool_size
        analysis["critical_geographic_rebalance_pool"] = pool_size
        analysis["critical_geographic_rebalance_scanned"] = bounded_scan

        observed_for_rebalance = _observed_static_room_ids(graph)
        for queued_sig, origin, was_fallback in selected:
            if queued_sig in retired_state_signatures or queued_sig not in state_by_sig:
                continue
            unresolved = _state_unresolved_direction_work(queued_sig)
            structural = _state_unvisited_structural_work(
                queued_sig, observed_static_ids=observed_for_rebalance
            )
            # Hard geographic work has two independent forms.  A state can have
            # no generic unresolved direction left while still owning a compiled
            # structural neighbor whose exact destination has never been reached.
            # The old fixed-point recovery looked only at ``unresolved`` and could
            # therefore strand precisely those states in the deferred pool.
            if unresolved <= 0 and structural <= 0:
                continue
            probe_state = state_by_sig.get(queued_sig) or {}
            room_key = _frontier_room_key(queued_sig)
            capability_key = _room_service_capability_key(probe_state, room_key)
            bucket = f"{room_key}|{capability_key}"
            if bucket in seen_buckets:
                continue
            seen_buckets.add(bucket)
            inventory_count = len(_inventory_names(probe_state))
            depth = len(probe_state.get("path", []))
            candidates.append((-(unresolved + structural), -inventory_count, -depth, queued_sig, bucket, origin, was_fallback))
        candidates.sort()

        promoted = 0
        promoted_from_deferred = 0
        for _u, _i, _d, queued_sig, _bucket, origin, was_fallback in candidates[:max(1, int(limit))]:
            if origin == "fallback":
                try:
                    fallback_queue.remove(queued_sig)
                except ValueError:
                    continue
                fallback_queued.discard(queued_sig)
            else:
                parked = deferred_room_states.get(origin) or []
                parked_key = (queued_sig, was_fallback)
                try:
                    parked.remove(parked_key)
                except ValueError:
                    continue
                deferred_room_state_keys.discard(parked_key)
                if parked:
                    deferred_room_states[origin] = parked
                else:
                    deferred_room_states.pop(origin, None)
                promoted_from_deferred += 1
            if queued_sig not in queue:
                queue.appendleft(queued_sig)
            promoted += 1

        elapsed_ms = (time.monotonic() - started) * 1000.0
        analysis["critical_geographic_rebalance_ms"] = round(elapsed_ms, 1)
        if promoted:
            analysis["critical_geographic_promotions"] = int(
                analysis.get("critical_geographic_promotions") or 0
            ) + promoted
            analysis["room_service_deferred_states"] = len(deferred_room_state_keys)
        print(
            f"[interactive_fiction] critical geographic rebalance story={graph.get('story_id')} "
            f"scanned={bounded_scan}/{pool_size} cursor={analysis['critical_geographic_rebalance_cursor']} "
            f"promoted={promoted} from_deferred={promoted_from_deferred} ms={elapsed_ms:.1f} "
            f"frontier={len(queue)} fallback={len(fallback_queue)} deferred={len(deferred_room_state_keys)}",
            flush=True,
        )
        return promoted

    # Purpose: Legacy compatibility hook; cold disk reservoirs are intentionally disabled.
    def _activate_preserved_recovery_states(limit: int = 64) -> int:
        """Legacy compatibility hook; cold disk reservoirs are intentionally disabled."""
        graph.setdefault("analysis", {})["inactive_recovery_reservoir"] = 0
        return 0

    # Purpose: Return untried commands for one hypothesis/state without mutating clue history.
    def _untried_hypothesis_actions(candidate_sig: str, hypothesis_id: str) -> list[str]:
        """Handle untried hypothesis actions for this stage of the Interactive Fiction pipeline."""
        candidate = state_by_sig.get(str(candidate_sig))
        hypothesis_id = str(hypothesis_id or "").strip()
        if not candidate or not hypothesis_id:
            return []
        generated_actions, _plans = _clue_hypothesis_actions(
            graph,
            candidate,
            committed_hypothesis_id=hypothesis_id,
            record_generation=False,
        )
        state_id = str(candidate.get("id") or f"state:{candidate_sig}")
        return [
            str(action).strip()
            for action in generated_actions
            if str(action).strip()
            and (state_id, str(action).strip()) not in attempted_keys
        ]

    # Purpose: Rank strong unresolved hypotheses by the best executable saved state.
    def _solve_phase_viable_hypotheses(
        q: deque[str], *, preferred_hypothesis_id: str = ""
    ) -> list[tuple[tuple[int, ...], dict[str, Any], str]]:
        """Rank strong unresolved hypotheses by the best executable saved state.

        State suitability is computed from generic semantic capability evidence
        (currency/treasure, liquids, required terms, keys, food) plus runtime-
        proven navigation.  No story-specific solution table participates.

        When an objective already owns the scheduler, only that one hypothesis is
        rescored first.  Mature graphs can retain hundreds of executable saves;
        rescoring 24 unrelated hypotheses against all of them on every scheduler
        turn made Agatha spend seconds in Python while the async specialists kept
        printing progress.  Full ranking is still used when ownership must be
        established or rotated.
        """
        unresolved_puzzle_ids = {
            str(p.get("id") or "") for p in graph.get("unsolved_puzzles", []) or []
            if str(p.get("id") or "")
        }
        ranked: list[tuple[tuple[int, ...], dict[str, Any], str]] = []
        hypotheses = _active_clue_hypotheses(graph)[:24]
        preferred = str(preferred_hypothesis_id or "").strip()
        if preferred:
            hypotheses = [hyp for hyp in hypotheses if str(hyp.get("id") or "") == preferred]
        for hyp in hypotheses:
            hyp_id = str(hyp.get("id") or "")
            if not hyp_id or hyp_id in solve_phase_rotated_ids:
                continue
            puzzle_linked = bool(
                unresolved_puzzle_ids.intersection(
                    str(v) for v in hyp.get("puzzle_ids", []) or [] if str(v)
                )
            )
            best_sig = ""
            best_fit = 0
            best_local = 0
            best_depth = -1
            for candidate_sig in q:
                candidate = state_by_sig.get(candidate_sig)
                if not candidate or candidate_sig in retired_state_signatures:
                    continue
                if (int(material_progress_generation), hyp_id, str(candidate_sig)) in solve_phase_no_action_states:
                    continue
                fit = int(_clue_hypothesis_capability_score(graph, candidate, hyp))
                if fit <= 0:
                    continue
                # Capability is only a coarse prefilter.  A mature resumed graph
                # may have already consumed every command this exact save can
                # generate.  Reject that state here, before scheduler ownership is
                # handed to it, instead of selecting it and emitting repeated
                # "solve executor no action" cycles.
                if not _untried_hypothesis_actions(candidate_sig, hyp_id):
                    solve_phase_no_action_states.add((
                        int(material_progress_generation), hyp_id, str(candidate_sig)
                    ))
                    continue
                candidate_room_id = str(candidate.get("structural_room_id") or "").strip()
                if not candidate_room_id:
                    candidate_room = _static_room_for_probe(graph, candidate)
                    candidate_room_id = str((candidate_room or {}).get("id") or "").strip()
                local = 1 if candidate_room_id and candidate_room_id == str(hyp.get("room_id") or "") else 0
                depth = len(candidate.get("path", []))
                state_rank = (fit, local, depth)
                if state_rank > (best_fit, best_local, best_depth):
                    best_fit, best_local, best_depth = state_rank
                    best_sig = candidate_sig
            if not best_sig:
                continue
            # Puzzle-linked hypotheses win first, then hypotheses with an exact
            # local executable state, then semantic capability and clue score.
            # This makes a coins-at-vending-machine state beat generic map churn
            # while still allowing a resource-bearing state to route to a remote
            # target such as the plant.
            rank = (
                1 if puzzle_linked else 0,
                int(hyp.get("score") or 0),
                best_local,
                best_fit,
                -int(hyp.get("attempts") or 0),
                best_depth,
            )
            ranked.append((rank, hyp, best_sig))
        ranked.sort(key=lambda item: item[0], reverse=True)
        return ranked

    # Purpose: Return the exact durable solve action that must execute next.
    def _pending_solve_execution() -> tuple[str, str]:
        """Return the exact durable solve action that must execute next.

        ``probe_action_pending`` is not advisory scheduler state.  Once the
        objective executor has chosen a concrete saved VM state and command, the
        pair owns the authoritative lane until that command reaches the
        interpreter.  This survives checkpoint/resume and prevents planner,
        watchdog, frontier, or recovery-validation churn from repeatedly
        selecting the same state without consuming its action.
        """
        solve = graph.setdefault("analysis", {}).setdefault("solve_phase", {})
        if str(solve.get("handoff") or "") != "probe_action_pending":
            return "", ""
        sig = str(solve.get("selected_state_signature") or "").strip()
        action = str(solve.get("next_action") or "").strip()
        hypothesis_id = str(solve.get("hypothesis_id") or "").strip()
        hypothesis = (
            (((graph.get("analysis") or {}).get("clue_hypotheses") or {}).get("records") or {}).get(hypothesis_id)
            if hypothesis_id else None
        )
        source_for_normalization = state_by_sig.get(sig) if sig else None
        normalized_action = _normalize_pending_clue_command(
            graph, action, hypothesis, source_for_normalization
        )
        if normalized_action and normalized_action != action:
            print(
                f"[interactive_fiction] solve pending command normalized "
                f"story={graph.get('story_id')} state={sig!r} "
                f"old={action!r} new={normalized_action!r}"
            )
            action = normalized_action
            solve["next_action"] = action
        if not sig or not action:
            solve["handoff"] = "invalid_pending_action"
            solve["next_action"] = ""
            solve["pending_scheduler_seen"] = 0
            return "", ""
        source = state_by_sig.get(sig)
        if not source:
            solve["handoff"] = "pending_state_unavailable"
            solve["pending_scheduler_seen"] = 0
            return "", ""
        # Only the solve executor's own durable consumption marker proves that
        # this exact semantic command was committed.  ``attempted_keys`` also
        # contains speculative/pathfinder probes, and v530 could put the vending
        # INSERT there before the solve lock existed on the same scheduler turn.
        if (
            str(solve.get("last_consumed_state_signature") or "") == sig
            and str(solve.get("last_consumed_action") or "") == action
        ):
            solve["handoff"] = "probe_action_consumed"
            solve["next_action"] = ""
            solve["pending_scheduler_seen"] = 0
            return "", ""
        return sig, action

    # Purpose: Return the saved state owned by the current puzzle objective.
    def _pop_solve_phase_frontier(q: deque[str]) -> str | None:
        """Return the saved state owned by the current puzzle objective.

        A strong hypothesis linked to an unsolved first-class puzzle owns the
        scheduler immediately.  General exploration may resume only when that
        objective is solved/non-viable or after a bounded number of *genuine*
        hypothesis attempts.  Non-puzzle hypotheses retain the older stagnation
        fallback so useful speculative clues do not monopolize discovery.
        """
        nonlocal solve_phase_hypothesis_id, solve_phase_generation, solve_phase_attempt_start, solve_phase_hypothesis_attempt_start
        attempts_since_material = max(0, len(attempted_keys) - material_progress_attempt_start)
        analysis = graph.setdefault("analysis", {})
        analysis["attempts_since_material_progress"] = attempts_since_material

        # v537 fast path: a successful/no-op solve command leaves an exact
        # continuation VM state.  Honor that branch directly before doing any
        # frontier-wide hypothesis scoring.  v534 persisted this field but never
        # consumed it, so Agatha still rescanned hundreds of historical saves
        # after every solve action while the specialists appeared much busier.
        solve_state = analysis.setdefault("solve_phase", {})
        continuation_sig = str(solve_state.get("continuation_state_signature") or "").strip()
        if (
            solve_phase_hypothesis_id
            and continuation_sig
            and continuation_sig in q
            and continuation_sig in state_by_sig
            and continuation_sig not in retired_state_signatures
        ):
            active_records = {
                str(h.get("id") or ""): h for h in _active_clue_hypotheses(graph)[:24]
                if str(h.get("id") or "")
            }
            active_hypothesis = active_records.get(solve_phase_hypothesis_id)
            if active_hypothesis is not None:
                fit = int(_clue_hypothesis_capability_score(graph, state_by_sig[continuation_sig], active_hypothesis))
                if fit > 0 and _untried_hypothesis_actions(continuation_sig, solve_phase_hypothesis_id):
                    solve_state["continuation_state_signature"] = ""
                    solve_state["continuation_fast_path_hits"] = int(
                        solve_state.get("continuation_fast_path_hits") or 0
                    ) + 1
                    index = q.index(continuation_sig)
                    if index == 0:
                        return q.popleft()
                    q.rotate(-index)
                    chosen = q.popleft()
                    q.rotate(index)
                    return chosen
            solve_state["continuation_state_signature"] = ""

        # If a solve objective already owns the scheduler, score only that owner
        # first.  Full 24-hypothesis ranking is necessary only when selecting or
        # rotating ownership.
        owner_rank_only = bool(solve_phase_hypothesis_id)
        if owner_rank_only:
            ranked = _solve_phase_viable_hypotheses(q, preferred_hypothesis_id=solve_phase_hypothesis_id)
        elif human_preferred_hypothesis_id:
            preferred_ranked = _solve_phase_viable_hypotheses(q, preferred_hypothesis_id=human_preferred_hypothesis_id)
            remaining_ranked = _solve_phase_viable_hypotheses(q)
            ranked = preferred_ranked + [entry for entry in remaining_ranked if str(entry[1].get("id") or "") != human_preferred_hypothesis_id]
        else:
            ranked = _solve_phase_viable_hypotheses(q)
        puzzle_ranked = [entry for entry in ranked if int(entry[0][0]) == 1]

        # Keep an existing puzzle owner if it is still active, unsolved and has
        # an executable state.  This deliberately survives unrelated material
        # progress so multi-stage puzzle mechanisms are actually completed.
        selected = None
        if solve_phase_hypothesis_id:
            selected = next((entry for entry in ranked if str(entry[1].get("id") or "") == solve_phase_hypothesis_id), None)
            # A committed discovery objective releases ownership as soon as its
            # linked puzzle is solved. A speculative stagnation hypothesis may
            # persist only while the crawler is still genuinely stalled.
            if selected is not None and int(selected[0][0]) != 1 and attempts_since_material < solve_phase_stall_attempts:
                selected = None
            if selected is None:
                solve_phase_hypothesis_id = ""

        # If the prior owner disappeared or became non-executable, do one full
        # ranking now.  This preserves rotation/selection semantics without paying
        # that frontier-wide cost on every ordinary continuation turn.
        if selected is None and owner_rank_only and solve_phase_hypothesis_id == "":
            ranked = _solve_phase_viable_hypotheses(q)
            puzzle_ranked = [entry for entry in ranked if int(entry[0][0]) == 1]

        # Puzzle-linked work does not wait for a stagnation timer.  If no puzzle
        # owns the scheduler, choose the strongest executable discovery objective.
        if selected is None and puzzle_ranked:
            selected = puzzle_ranked[0]

        # Only speculative/non-puzzle hypotheses use the old stall threshold.
        if selected is None:
            if attempts_since_material < solve_phase_stall_attempts:
                analysis["solve_phase"] = {
                    "active": False,
                    "reason": "no_executable_puzzle_objective",
                    "attempts_since_material_progress": attempts_since_material,
                }
                return None
            if not ranked and solve_phase_rotated_ids:
                solve_phase_rotated_ids.clear()
                ranked = _solve_phase_viable_hypotheses(q)
            if not ranked:
                analysis["solve_phase"] = {
                    "active": False,
                    "reason": "no_viable_hypothesis_state",
                    "attempts_since_material_progress": attempts_since_material,
                }
                return None
            selected = ranked[0]

        _rank, hyp, chosen_sig = selected
        chosen_id = str(hyp.get("id") or "")
        if chosen_id != solve_phase_hypothesis_id:
            solve_phase_hypothesis_id = chosen_id
            solve_phase_generation = int(material_progress_generation)
            solve_phase_attempt_start = len(attempted_keys)
            solve_phase_hypothesis_attempt_start = int(hyp.get("attempts") or 0)
            analysis["solve_phase_activations"] = int(analysis.get("solve_phase_activations") or 0) + 1

        # Budget only actions actually attributed to this hypothesis. Navigation
        # used to reach the room cannot consume the solve budget or masquerade as
        # progress. This is the objective executor's bounded-failure condition.
        genuine_attempts = max(0, int(hyp.get("attempts") or 0) - solve_phase_hypothesis_attempt_start)
        if genuine_attempts >= solve_phase_attempt_budget:
            solve_phase_rotated_ids.add(solve_phase_hypothesis_id)
            analysis["solve_phase_rotations"] = int(analysis.get("solve_phase_rotations") or 0) + 1
            exhausted_id = solve_phase_hypothesis_id
            solve_phase_hypothesis_id = ""
            alternatives = [entry for entry in ranked if str(entry[1].get("id") or "") != exhausted_id]
            if alternatives:
                choice_rows = []
                for index, entry in enumerate(alternatives[:3]):
                    candidate = entry[1]
                    cid = str(candidate.get("id") or "")
                    label = str(candidate.get("evidence") or candidate.get("target") or candidate.get("verb") or cid)
                    choice_rows.append({"key": chr(ord("a") + index), "label": label[:180], "value": cid})
                if len(choice_rows) >= 2:
                    human_loop.ask_question(
                        "I exhausted one solve hypothesis and have several alternatives. Which should I prioritize?",
                        choices=choice_rows,
                        context={"kind": "hypothesis_choice", "exhausted_hypothesis_id": exhausted_id},
                        dedupe_key=f"solve-alternatives:{material_progress_generation}:{exhausted_id}",
                    )
                _rank, hyp, chosen_sig = alternatives[0]
                solve_phase_hypothesis_id = str(hyp.get("id") or "")
                solve_phase_attempt_start = len(attempted_keys)
                solve_phase_hypothesis_attempt_start = int(hyp.get("attempts") or 0)
                genuine_attempts = 0
                analysis["solve_phase_activations"] = int(analysis.get("solve_phase_activations") or 0) + 1
            else:
                analysis["solve_phase"] = {
                    "active": False,
                    "reason": "objective_attempt_budget_exhausted",
                    "exhausted_hypothesis_id": exhausted_id,
                    "attempt_budget": int(solve_phase_attempt_budget),
                }
                return None

        unresolved_puzzle_ids = {
            str(p.get("id") or "") for p in graph.get("unsolved_puzzles", []) or [] if str(p.get("id") or "")
        }
        linked_unsolved = sorted(unresolved_puzzle_ids.intersection(
            str(v) for v in hyp.get("puzzle_ids", []) or [] if str(v)
        ))
        objective_label = ""
        objective_type = ""
        objective_object_name = ""
        objective_action = ""
        if linked_unsolved:
            puzzle_by_id = {str(p.get("id") or ""): p for p in graph.get("unsolved_puzzles", []) or []}
            owned = puzzle_by_id.get(linked_unsolved[0]) or {}
            owed = [row for row in owned.get("owed_objectives", []) or [] if isinstance(row, dict)]
            if owed:
                objective_type = str(owed[0].get("objective_type") or "").casefold().strip()
                objective_name = str(owed[0].get("name") or "").strip()
                if objective_type == "object" and objective_name:
                    objective_object_name = objective_name
                    objective_label = f"Acquire {objective_name}"
                elif objective_type == "connection":
                    objective_action = str(owed[0].get("action") or "").strip().casefold()
                    direction = objective_action.upper()
                    objective_label = f"Discover {direction} connection" if direction else "Discover room connection"
            if not objective_label:
                objective_label = str(owned.get("name") or owned.get("location") or "Solve discovery puzzle").strip()
        analysis["solve_phase"] = {
            "active": True,
            "mode": "objective_executor" if linked_unsolved else "stagnation_hypothesis",
            "generation": int(material_progress_generation),
            "hypothesis_id": solve_phase_hypothesis_id,
            "puzzle_ids": linked_unsolved,
            "objective": objective_label,
            "objective_type": objective_type,
            "objective_object_name": objective_object_name,
            "objective_action": objective_action,
            "verb": str(hyp.get("verb") or ""),
            "target": str(hyp.get("target") or ""),
            "room": str(hyp.get("room") or ""),
            "score": int(hyp.get("score") or 0),
            "attempts_since_material_progress": attempts_since_material,
            "attempts_on_plan": genuine_attempts,
            "attempt_budget": int(solve_phase_attempt_budget),
            "rotated_hypothesis_ids": sorted(solve_phase_rotated_ids),
        }
        index = q.index(chosen_sig)
        if index == 0:
            return q.popleft()
        q.rotate(-index)
        chosen = q.popleft()
        q.rotate(index)
        return chosen


    # Purpose: Pop a deep frontier state without starving retained older states.
    def _pop_preferred_frontier(q: deque[str]) -> str:
        """Pop a deep frontier state without starving retained older states.

        The crawler still prefers the oldest state within three moves of the
        deepest queued frontier, preserving the successful FAST exploration
        behavior.  But a continuously growing deep frontier must not postpone
        an older retained state forever: every bounded number of preferred pops
        we service the true FIFO head once.  That gives conditional object and
        logistics states an eventual retry opportunity without turning the
        traversal back into shallow breadth-first churn.
        """
        nonlocal frontier_preferred_pops, portal_region_cache_observed, portal_region_scores_cache
        # Frontiers are now knowledge/recovery queues, not alternate execution
        # owners.  Canonical-owner demotion can legitimately drain either queue
        # completely between scheduler turns.  An empty knowledge frontier means
        # "no historical preference", not an exceptional traversal state; the
        # caller will fall through to canonical Agatha and current ownership.
        if not q:
            return ""
        if len(q) == 1:
            frontier_preferred_pops += 1
            return q.popleft()

        # If a darkness-blocked room already has a saved state carrying a light
        # source, service that capability state immediately.  This is especially
        # important when the ordinary route into the room cannot carry the lamp:
        # an alternate/portal route may have produced the exact state we need,
        # and depth ranking must not bury it behind unrelated frontier churn.
        for index, queued_sig in enumerate(q):
            queued_state = state_by_sig.get(queued_sig) or {}
            queued_room = _static_room_for_probe(graph, queued_state)
            queued_room_id = str((queued_room or {}).get("id") or "")
            if not queued_room_id or not _active_darkness_constraint(graph, queued_room_id):
                continue
            if not _probe_has_portable_light(graph, queued_state):
                continue
            graph["analysis"]["darkness_capability_priority_pops"] = int(
                graph["analysis"].get("darkness_capability_priority_pops") or 0
            ) + 1
            if index == 0:
                frontier_preferred_pops += 1
                return q.popleft()
            q.rotate(-index)
            chosen = q.popleft()
            q.rotate(index)
            frontier_preferred_pops += 1
            return chosen

        # Snapshot observed geography once for this ranking pass.  Cache the
        # non-portal component scores until a genuinely new room is observed.
        observed_for_region = _observed_static_room_ids(graph)
        observed_key = frozenset(observed_for_region)
        if portal_region_cache_observed != observed_key:
            portal_region_scores_cache = _nonportal_unseen_region_scores(
                graph,
                observed_for_region,
            )
            portal_region_cache_observed = observed_key
            graph["analysis"]["portal_region_score_rebuilds"] = int(
                graph["analysis"].get("portal_region_score_rebuilds") or 0
            ) + 1
        region_scores = portal_region_scores_cache
        # A portal boundary must inherit the value of the unresolved region on
        # its far side. Without this projection, the SW side of an untraversed
        # bridge (for example) scores only as its already-explored current region
        # and can lose to thousands of low-value room-service states elsewhere.
        portal_opportunity_scores = _portal_destination_opportunity_scores(
            graph, observed_for_region
        )

        # Any saved state that still borders an exact unseen structural room is
        # a hard geographic obligation.  Earlier versions only honored this when
        # that state happened to be q[0]; a perfectly good Bedquilt/Giant-Room
        # boundary state could therefore sit behind thousands of unrelated states.
        # Scan the live frontier and service the strongest exact boundary now.
        # Build exact unseen-neighbor work once per structural room instead of
        # rescanning all structural edges for every queued VM state.
        unseen_work_by_room: dict[str, int] = defaultdict(int)
        for structural_edge in graph.get("edges", []):
            if structural_edge.get("type") != "structural_exit":
                continue
            src_room_id = str(structural_edge.get("from") or "")
            dst_room_id = str(structural_edge.get("to") or "")
            direction = str(structural_edge.get("action") or "").casefold().strip()
            if (
                direction not in DIRECTIONS
                or not src_room_id
                or not dst_room_id
                or dst_room_id in observed_for_region
                or is_guarded_orphan_room(graph, dst_room_id)
                or _structural_exit_status(graph, structural_edge) == "runtime_unconfirmed"
            ):
                continue
            unseen_work_by_room[src_room_id] += 1

        # Red conditional-exit rooms are hard solver boundaries too.  Their
        # destination can be an exit routine rather than a concrete unseen room,
        # so they would otherwise disappear from this exact-edge ranking.
        conditional_boundary_rooms: set[str] = set()
        for constraint in graph.get("unsolved_constraints", []) or []:
            if not bool(constraint.get("pathfinder_relevant", True)):
                continue
            constraint_kind = str(constraint.get("kind") or "").casefold()
            constraint_blocks = str(constraint.get("blocks") or "").casefold()
            if "exit" not in constraint_kind and not constraint_blocks.startswith("exit-routine:"):
                continue
            constraint_room_id = str(
                constraint.get("location_room_id")
                or constraint.get("source_room_id")
                or constraint.get("room_id")
                or ""
            )
            if constraint_room_id:
                conditional_boundary_rooms.add(constraint_room_id)

        # Portal-side commitment scopes hard-boundary priority to the reachable
        # region with the most unresolved structural geography.  This preserves
        # exact/red-boundary preference *inside* the useful region without letting
        # an unrelated surface boundary yank traversal back across a solved portal.
        # Only queued/saved VM states participate, so this cannot teleport Agatha
        # into a region she has not actually reached.
        queued_region_scores: dict[str, int] = {}
        preferred_region_score = 0
        for queued_sig in q:
            queued_state = state_by_sig.get(queued_sig) or {}
            queued_room_id = str(queued_state.get("structural_room_id") or "").strip()
            if not queued_room_id:
                queued_room = _static_room_for_probe(graph, queued_state)
                queued_room_id = str((queued_room or {}).get("id") or "")
            score = max(
                int(region_scores.get(queued_room_id, 0)),
                int(portal_opportunity_scores.get(queued_room_id, 0)),
            ) if queued_room_id else 0
            queued_region_scores[queued_sig] = score
            preferred_region_score = max(preferred_region_score, score)

        # A portal boundary that projects into an unresolved far-side region is
        # itself hard geographic work, even if its conditional puzzle record has
        # not yet captured the perfect refusal wording.  A character physically
        # associated with that gateway raises the priority further: actor + portal
        # + unseen geography is exactly the generic shape of a guarded crossing.
        static_gateway_actor_rooms: set[str] = set()
        for object_node in graph.get("nodes", []) or []:
            if object_node.get("type") != "object" or str(object_node.get("semantic_role") or "").casefold() != "character":
                continue
            parent_room_id = str(object_node.get("parent_room_id") or object_node.get("origin_room_id") or "").strip()
            if not parent_room_id:
                raw_parent = int(object_node.get("parent") or 0)
                candidate_parent = f"object:{raw_parent}" if raw_parent else ""
                if candidate_parent:
                    parent_room_id = candidate_parent
            if parent_room_id:
                static_gateway_actor_rooms.add(parent_room_id)
        for item_rec in (((graph.get("logistics") or {}).get("items") or {}).values()):
            if str(item_rec.get("semantic_role") or "").casefold() != "character":
                continue
            item_room = str(item_rec.get("location_room_id") or "").strip()
            if item_room:
                static_gateway_actor_rooms.add(item_room)

        hard_candidates: list[tuple[Any, ...]] = []
        for index, queued_sig in enumerate(q):
            queued_state = state_by_sig.get(queued_sig) or {}
            queued_room_id = str(queued_state.get("structural_room_id") or "").strip()
            if not queued_room_id:
                queued_room = _static_room_for_probe(graph, queued_state)
                queued_room_id = str((queued_room or {}).get("id") or "")
            if not queued_room_id:
                continue
            # If some reachable portal-separated region still contains more
            # unresolved rooms, do not let a lower-value region's boundary pull
            # execution back across the portal. Once the committed region is
            # exhausted its score naturally drops and other regions become eligible.
            if preferred_region_score > 0 and int(queued_region_scores.get(queued_sig, 0)) < preferred_region_score:
                continue
            unseen_work = int(unseen_work_by_room.get(queued_room_id, 0))
            conditional_work = 1 if queued_room_id in conditional_boundary_rooms else 0
            portal_opportunity = int(portal_opportunity_scores.get(queued_room_id, 0))
            portal_work = 1 if portal_opportunity > 0 else 0
            actor_gateway = 1 if portal_work and queued_room_id in static_gateway_actor_rooms else 0
            work = unseen_work + conditional_work + portal_work
            if work <= 0:
                continue
            portal_score = _portal_boundary_capability_score(graph, queued_state)
            dependency_score = _dependency_boundary_capability_score(graph, queued_state)
            light_score = _probe_light_capability_score(graph, queued_state) if _portable_light_still_needed(graph) else 0
            inventory_count = len(_inventory_names(queued_state))
            depth = len(queued_state.get("path", []))
            # Exact unseen geography remains strongest. A portal into unresolved
            # geography is hard work too, and an actor at that portal is a strong
            # generic guarded-gateway signal. Directed dependency capability then
            # distinguishes which saved inventory state should service the gate.
            hard_candidates.append(
                (-unseen_work, -portal_work, -actor_gateway, -conditional_work, -portal_opportunity,
                 -dependency_score, -portal_score, -light_score, -inventory_count, -depth, queued_sig)
            )
        if hard_candidates:
            hard_candidates.sort()
            chosen_sig = hard_candidates[0][-1]
            index = q.index(chosen_sig)
            frontier_preferred_pops += 1
            graph["analysis"]["hard_geographic_priority_pops"] = int(
                graph["analysis"].get("hard_geographic_priority_pops") or 0
            ) + 1
            if str((state_by_sig.get(chosen_sig) or {}).get("structural_room_id") or "") in conditional_boundary_rooms:
                graph["analysis"]["conditional_boundary_priority_pops"] = int(
                    graph["analysis"].get("conditional_boundary_priority_pops") or 0
                ) + 1
            if index == 0:
                return q.popleft()
            q.rotate(-index)
            chosen = q.popleft()
            q.rotate(index)
            return chosen

        # Only after exact/red boundaries are exhausted do we apply the broad
        # "stay on the side of a portal that still contains unresolved rooms"
        # bias.  Within that component prefer deeper states so an old entrance
        # snapshot cannot repeatedly pull traversal back toward the portal.
        region_candidates: list[tuple[int, int, int, int, int, str]] = []
        for index, queued_sig in enumerate(q):
            queued_state = state_by_sig.get(queued_sig) or {}
            queued_room_id = str(queued_state.get("structural_room_id") or "").strip()
            if not queued_room_id:
                queued_room = _static_room_for_probe(graph, queued_state)
                queued_room_id = str((queued_room or {}).get("id") or "")
            if not queued_room_id:
                continue
            score = max(
                int(region_scores.get(queued_room_id, 0)),
                int(portal_opportunity_scores.get(queued_room_id, 0)),
            )
            if score <= 0:
                continue
            dependency_score = _dependency_boundary_capability_score(graph, queued_state)
            light_score = _probe_light_capability_score(graph, queued_state) if _portable_light_still_needed(graph) else 0
            depth = len(queued_state.get("path", []))
            region_candidates.append((-score, -dependency_score, -light_score, -depth, index, queued_sig))
        if region_candidates:
            region_candidates.sort()
            chosen_sig = region_candidates[0][-1]
            index = q.index(chosen_sig)
            graph["analysis"]["portal_frontier_side_priority_pops"] = int(
                graph["analysis"].get("portal_frontier_side_priority_pops") or 0
            ) + 1
            frontier_preferred_pops += 1
            if index == 0:
                return q.popleft()
            q.rotate(-index)
            chosen = q.popleft()
            q.rotate(index)
            return chosen

        frontier_preferred_pops += 1
        if frontier_preferred_pops % frontier_age_service_interval == 0:
            graph["analysis"]["frontier_age_service_count"] = int(
                graph["analysis"].get("frontier_age_service_count") or 0
            ) + 1
            return q.popleft() if q else ""

        # In PATHFINDER mode the queue order itself must honor the canonical
        # found/unfound boundary.  Earlier code generated boundary-directed
        # actions only *after* a state happened to be popped, while the popper
        # still preferred deep states.  That allowed thousands of unrelated
        # surface-state probes to run before an old snapshot at the one useful
        # boundary (for example a locked portal with the newly acquired key)
        # was serviced.
        if destination_planner_active:
            observed = _observed_static_room_ids(graph)
            regions = _canonical_unfound_regions(graph, observed)

            # Preserve exactly the old ranking semantics, but compute proven-route
            # distances once per boundary room instead of running a fresh BFS for
            # every queued state x every boundary candidate.
            boundary_score_by_source: dict[str, int] = {}
            for region in regions:
                region_score = (
                    int(region.get("size") or 0) * 1000
                    + int(region.get("object_count") or 0) * 120
                    + int(region.get("boundary_count") or 0) * 25
                    + (140 if (
                        int(region.get("size") or 0) == 1
                        and int(region.get("dead_end_count") or 0) == 1
                    ) else 0)
                )
                for edge in region.get("boundary_edges", []):
                    src = str(edge.get("from") or "").strip()
                    if src:
                        boundary_score_by_source[src] = max(
                            boundary_score_by_source.get(src, -10**9),
                            region_score,
                        )

            if boundary_score_by_source:
                # Reverse the interpreter-proven room graph. A BFS outward from a
                # boundary source on this reversed graph gives the exact same
                # shortest route length that _proven_room_path_actions(start,
                # boundary) returned, but for every start room in one pass.
                reverse_proven: dict[str, list[str]] = {}
                for rec in graph.get("analysis", {}).get("proven_room_routes", []) or []:
                    src = str(rec.get("from") or "").strip()
                    dst = str(rec.get("to") or "").strip()
                    command = re.sub(r"\s+", " ", str(rec.get("command") or "")).strip()
                    if src and dst and command:
                        reverse_proven.setdefault(dst, []).append(src)

                distance_by_boundary: dict[str, dict[str, int]] = {}
                for boundary_src in boundary_score_by_source:
                    distances = {boundary_src: 0}
                    work: deque[str] = deque([boundary_src])
                    while work:
                        dst = work.popleft()
                        next_distance = distances[dst] + 1
                        for src in reverse_proven.get(dst, []):
                            if src in distances:
                                continue
                            distances[src] = next_distance
                            work.append(src)
                    distance_by_boundary[boundary_src] = distances

                ranked: list[tuple[tuple[int, int, int, int, int], int, str]] = []
                for index, queued_sig in enumerate(q):
                    queued_state = state_by_sig[queued_sig]
                    room_id = str(queued_state.get("structural_room_id") or "").strip()
                    if not room_id:
                        room = _static_room_for_probe(graph, queued_state)
                        room_id = str((room or {}).get("id") or "").strip()

                    best_region_score = -10**9
                    best_route_len = 10**6
                    if room_id:
                        for boundary_src, region_score in boundary_score_by_source.items():
                            route_len = distance_by_boundary[boundary_src].get(room_id)
                            if route_len is None:
                                continue
                            if region_score > best_region_score or (
                                region_score == best_region_score and route_len < best_route_len
                            ):
                                best_region_score = region_score
                                best_route_len = route_len

                    inventory_count = len(_inventory_names(queued_state))
                    depth = len(queued_state.get("path", []))
                    # Ranking tuple is intentionally unchanged.
                    unreachable = 1 if best_route_len >= 10**6 else 0
                    rank = (unreachable, -best_region_score, best_route_len, -inventory_count, -depth)
                    ranked.append((rank, index, queued_sig))

                ranked.sort(key=lambda item: (item[0], item[1]))
                if ranked and ranked[0][0][0] == 0:
                    index = ranked[0][1]
                    graph["analysis"]["canonical_frontier_priority_pops"] = int(
                        graph["analysis"].get("canonical_frontier_priority_pops") or 0
                    ) + 1
                    if index == 0:
                        return q.popleft()
                    q.rotate(-index)
                    chosen = q.popleft()
                    q.rotate(index)
                    return chosen

        depths = {sig: len(state_by_sig[sig].get("path", [])) for sig in q}
        deepest = max(depths.values(), default=0)
        min_preferred_depth = max(0, deepest - 3)
        for index, queued_sig in enumerate(q):
            if depths.get(queued_sig, 0) >= min_preferred_depth:
                if index == 0:
                    return q.popleft()
                q.rotate(-index)
                chosen = q.popleft()
                q.rotate(index)
                return chosen
        return q.popleft() if q else ""

    # Purpose: Bound a resumed scheduler to a small per-room working set.
    def _compact_resume_frontier_if_flooded() -> int:
        """Bound a resumed scheduler to a small per-room working set.

        A native checkpoint can be perfectly valid yet still contain hundreds of
        distinct capability snapshots.  Treating every one as immediately active
        makes the crawler bounce across old history for thousands of commands.
        Capability differences remain important, so do not discard or merge them:
        keep the two strongest snapshots per semantic room active and park every
        other snapshot in the normal deferred store.  Material progress releases
        deferred snapshots incrementally rather than flooding the scheduler again.
        """
        nonlocal queue, fallback_queue, fallback_queued, sequence
        compact_started = time.monotonic()
        if not resumed:
            return 0
        active_count = len(queue) + len(fallback_queue)
        state_count = len(state_by_sig)
        if state_count < 48 or active_count < max(96, int(state_count * 0.60)):
            return 0

        entries: list[tuple[str, bool]] = []
        seen: set[str] = set()
        for sig in queue:
            if str(sig) not in seen:
                seen.add(str(sig)); entries.append((str(sig), False))
        for sig in fallback_queue:
            if str(sig) not in seen:
                seen.add(str(sig)); entries.append((str(sig), True))

        groups: dict[str, list[tuple[int, str, bool]]] = {}
        for order, (sig, is_fallback) in enumerate(entries):
            if sig in state_by_sig and sig not in retired_state_signatures:
                groups.setdefault(_frontier_room_key(sig), []).append((order, sig, is_fallback))
        if not groups:
            return 0

        # Two live snapshots per room preserve immediate capability diversity
        # without allowing a large historical checkpoint to dominate scheduling.
        max_live_per_room = 2
        if active_count <= len(groups) * max_live_per_room:
            return 0

        kept: list[tuple[int, str, bool]] = []
        parked_count = 0
        for room_key, members in groups.items():
            ranked = sorted(
                members,
                key=lambda item: (
                    -_state_unresolved_direction_work(item[1]),
                    -len(_inventory_names(state_by_sig[item[1]])),
                    -len(state_by_sig[item[1]].get("path", [])),
                    item[0],
                ),
            )
            keep_sigs = {sig for _order, sig, _fb in ranked[:max_live_per_room]}
            for order, sig, is_fallback in members:
                if sig in keep_sigs:
                    kept.append((order, sig, is_fallback))
                    continue
                park_key = (sig, is_fallback)
                if park_key not in deferred_room_state_keys:
                    deferred_room_state_keys.add(park_key)
                    deferred_room_states.setdefault(room_key, []).append(park_key)
                    parked_count += 1

        if parked_count <= 0:
            return 0
        kept.sort(key=lambda item: item[0])
        queue = deque(sig for _order, sig, is_fallback in kept if not is_fallback)
        fallback_queue = deque(sig for _order, sig, is_fallback in kept if is_fallback)
        fallback_queued = set(fallback_queue)
        graph["analysis"]["resume_frontier_compactions"] = int(
            graph["analysis"].get("resume_frontier_compactions") or 0
        ) + 1
        graph["analysis"]["resume_frontier_states_parked"] = int(
            graph["analysis"].get("resume_frontier_states_parked") or 0
        ) + parked_count
        graph["analysis"]["room_service_deferred_states"] = len(deferred_room_state_keys)
        session["events"].append({
            "sequence": sequence, "type": "resume_frontier_compacted",
            "states": state_count, "active_before": active_count,
            "active_after": len(queue) + len(fallback_queue),
            "semantic_rooms": len(groups), "live_per_room": max_live_per_room,
            "parked": parked_count,
        })
        sequence += 1
        compact_ms = (time.monotonic() - compact_started) * 1000.0
        graph["analysis"]["resume_frontier_compaction_ms"] = round(compact_ms, 1)
        print(
            f"[interactive_fiction] resume working set bounded story={graph.get('story_id')} "
            f"states={state_count} active={active_count}->{len(queue) + len(fallback_queue)} "
            f"rooms={len(groups)} live_per_room={max_live_per_room} parked={parked_count} "
            f"ms={compact_ms:.1f}",
            flush=True,
        )
        return parked_count

    _compact_resume_frontier_if_flooded()

    # A filename-existing check is not enough for a recovery anchor: an
    # interrupted/native Frotz save can exist but fail to restore. Validate each
    # retained anchor lazily the first time the scheduler selects it. One bad
    # anchor is retired and skipped; it can never pin the traversal while only
    # the independent live-UI heartbeat continues to update.
    validated_recovery_signatures: set[str] = set()

    # Recovery validation is read-only work against immutable VM save snapshots,
    # so it is safe to overlap several independent dfrotz processes.  The graph,
    # scheduler queues, attempt ledger and checkpoint files remain exclusively
    # owned by this main traversal thread.  This avoids both the long serial
    # restore stalls seen on large resumes and any need for locks around canonical
    # traversal state.
    recovery_probe_cache_path = output_dir / "recovery_probe_cache.json"
    recovery_probe_cache: dict[str, Any] = {}
    if recovery_probe_cache_path.is_file():
        try:
            loaded_probe_cache = json.loads(recovery_probe_cache_path.read_text(encoding="utf-8"))
            if (isinstance(loaded_probe_cache, dict)
                    and str(loaded_probe_cache.get("runtime_sha256") or "") == str(graph.get("runtime_sha256") or "")):
                recovery_probe_cache = dict(loaded_probe_cache.get("entries") or {})
        except Exception as exc:
            print(
                f"[interactive_fiction] recovery probe cache ignored story={graph.get('story_id')} "
                f"reason={exc!r}",
                flush=True,
            )

    recovery_probe_cache_dirty = False
    recovery_probe_futures: dict[str, concurrent.futures.Future[tuple[bool, str, str]]] = {}
    recovery_probe_executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=RECOVERY_PROBE_WORKERS,
        thread_name_prefix="if-recovery-probe",
    )

    # Gameplay workers are disposable speculative readers. Each worker restores
    # an immutable authoritative save, executes its candidate command(s), inspects
    # LOOK/INVENTORY, and exits without writing a child save. Only the single
    # authoritative traversal thread may persist a child state, and only when it
    # actually consumes/commits that worker result. This keeps parallel search
    # CPU/RAM-heavy rather than disk-I/O-heavy and prevents speculative save-tree
    # growth.
    gameplay_probe_executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=GAMEPLAY_PROBE_WORKERS,
        thread_name_prefix="if-gameplay-probe",
    )
    # Agatha's authoritative pathfinder gets a dedicated VM observation lane.
    # Speculative room/object probing must never queue ahead of the one command
    # that Agatha has actually selected to execute.  The authoritative thread
    # still performs the definitive replay/save itself; this worker only obtains
    # the observation used to validate that selected transit.
    gameplay_navigation_executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=1,
        thread_name_prefix="if-agatha-navigation",
    )
    gameplay_probe_inflight: set[tuple[str, str]] = set()
    gameplay_probe_jobs: dict[
        tuple[str, str], tuple[concurrent.futures.Future[dict[str, Any]], Path]
    ] = {}
    gameplay_probe_job_generation: dict[tuple[str, str], int] = {}
    gameplay_probe_serial = itertools.count(1)
    # Bound speculative work.  A completed prefetch is still retained until the
    # authoritative lane consumes it, so without a hard ceiling mature graphs can
    # accumulate hundreds of unique source/action jobs.  That backlog makes route
    # advice stale long before it can be committed.
    gameplay_probe_max_inflight = max(
        GAMEPLAY_PROBE_WORKERS,
        int(os.environ.get("CINTERFORGE_IF_GAMEPLAY_PROBE_MAX_INFLIGHT", str(GAMEPLAY_PROBE_PREFETCH))),
    )

    # Purpose: Handle gameplay child snapshot for this operation.
    def _gameplay_child_snapshot(source_sig: str, action: str) -> Path:
        """Handle gameplay child snapshot for this stage of the Interactive Fiction pipeline."""
        serial = next(gameplay_probe_serial)
        token = hashlib.sha256(
            f"{source_sig}|{action}|{serial}|{time.time_ns()}".encode("utf-8")
        ).hexdigest()[:16]
        return snapshot_dir / f"probe-async-{token}.sav"

    # Purpose: Submit gameplay probe.
    def _submit_gameplay_probe(
        source_state: dict[str, Any], source_sig: str, action: str,
        *, force_geographic: bool = False, force_navigation_replay: bool = False,
        force_authoritative_execution: bool = False,
    ) -> tuple[concurrent.futures.Future[dict[str, Any]], Path] | None:
        """Handle submit gameplay probe for this stage of the Interactive Fiction pipeline."""
        key = (str(source_state.get("id") or f"state:{source_sig}"), str(action))
        if (
            key in attempted_keys
            and not force_navigation_replay
            and not force_authoritative_execution
        ):
            return None
        existing = gameplay_probe_jobs.get(key)
        if existing is not None:
            # Promote a queued speculative copy exactly once when this command
            # becomes canonical owner work.  If the speculative future is already
            # running, consume it; if it is merely queued, cancel it and submit
            # the same immutable (state, action) on Agatha's dedicated lane.
            # Once probe_action() marks the command in-flight, every scheduler
            # revisit reuses the selected job instead of cancelling it again.
            if (force_navigation_replay or force_authoritative_execution) and key not in agatha_command_inflight:
                future, child = existing
                if future.cancel():
                    gameplay_probe_jobs.pop(key, None)
                    gameplay_probe_job_generation.pop(key, None)
                    gameplay_probe_inflight.discard(key)
                    child.unlink(missing_ok=True)
                    existing = None
            if existing is not None:
                return existing
        if (
            not force_navigation_replay
            and not force_authoritative_execution
            and len(gameplay_probe_inflight) >= gameplay_probe_max_inflight
        ):
            return None
        child_snapshot = _gameplay_child_snapshot(source_sig, action)
        restore_snapshot = Path(str(source_state["snapshot"]))
        source_semantic_signature = hashlib.sha256(
            _semantic_state_signature_basis(
                str(source_state.get("observation") or ""),
                str(source_state.get("inventory_text") or ""),
            ).encode("utf-8")
        ).hexdigest()[:16]
        eager_snapshot = bool(
            force_geographic
            or _canonical_direction_from_action(action)
            or _looks_like_action_gated_navigation(action)
        )
        gameplay_probe_inflight.add(key)
        probe_executor = (
            gameplay_navigation_executor
            if (force_navigation_replay or force_authoritative_execution)
            else gameplay_probe_executor
        )
        # VM workers are observation-only, including Agatha's dedicated selected-command
        # lane.  The authoritative traversal thread alone creates/commits child saves.
        # Keeping SAVE out of the worker is slower than an ideal one-pass VM protocol,
        # but it preserves the single-writer ownership contract: a worker must never
        # publish a child snapshot while the canonical scheduler is concurrently
        # managing generations, queues, and exact-state adoption.
        future = probe_executor.submit(
            _run_vm_command_when_unpaused,
            _probe_snapshot,
            runtime,
            snapshot_dir=snapshot_dir,
            restore_snapshot=restore_snapshot,
            save_snapshot=child_snapshot,
            action=action,
            source_signature=str(source_sig),
            source_semantic_signature=source_semantic_signature,
            eager_snapshot=False,
            speculative_only=True,
        )
        prepared = (future, child_snapshot)
        gameplay_probe_jobs[key] = prepared
        gameplay_probe_job_generation[key] = int(material_progress_generation)
        return prepared

    # Purpose: Handle discard prepared probe for this operation.
    def _discard_prepared_probe(
        source_id_value: str, action: str,
        prepared: tuple[concurrent.futures.Future[dict[str, Any]], Path] | None,
    ) -> None:
        """Handle discard prepared probe for this stage of the Interactive Fiction pipeline."""
        if prepared is None:
            return
        future, child_snapshot = prepared
        key = (str(source_id_value), str(action))
        gameplay_probe_jobs.pop(key, None)
        gameplay_probe_job_generation.pop(key, None)
        gameplay_probe_inflight.discard(key)
        if future.cancel():
            child_snapshot.unlink(missing_ok=True)
            return
        # A running dfrotz cannot be safely killed from ThreadPoolExecutor.  Let
        # it finish in the worker, then asynchronously remove the speculative
        # save so the canonical scheduler never adopts a stale sibling branch.
        # Purpose: Handle cleanup for this operation.
        def _cleanup(done: concurrent.futures.Future[dict[str, Any]]) -> None:
            """Handle cleanup for this stage of the Interactive Fiction pipeline."""
            try:
                done.result()
            except BaseException:
                pass
            child_snapshot.unlink(missing_ok=True)
        future.add_done_callback(_cleanup)


    # Purpose: Invalidate every speculative VM probe from an older material restore.
    def _invalidate_stale_gameplay_probes() -> int:
        """Invalidate every speculative VM probe from an older material restore.

        Running dfrotz subprocesses cannot be force-killed safely through a
        ThreadPoolExecutor, so cancellation is logical and immediate: queued work
        is cancelled when possible, running work is allowed to exit, and its
        result/save is deleted without ever reaching the authoritative commit
        lane.  This is the generation tear-down barrier.
        """
        stale = [
            (key, prepared) for key, prepared in list(gameplay_probe_jobs.items())
            if int(gameplay_probe_job_generation.get(key, -1)) != int(material_progress_generation)
        ]
        for (source_id_value, action_value), prepared in stale:
            key = (str(source_id_value), str(action_value))
            if key in agatha_command_inflight:
                _agatha_command_completed(
                    source_id_value, action_value,
                    "Cancelled: material world state changed",
                    raw_game_response="",
                    evaluation="I cancelled this pending VM probe because the material world state changed before I could integrate it.",
                )
            _discard_prepared_probe(source_id_value, action_value, prepared)
        return len(stale)

    # Purpose: Handle recovery probe identity for this operation.
    def _recovery_probe_identity(sig: str, snapshot: Path) -> str:
        """Handle recovery probe identity for this stage of the Interactive Fiction pipeline."""
        try:
            stat = snapshot.stat()
            stamp = f"{stat.st_size}:{stat.st_mtime_ns}"
        except OSError:
            stamp = "missing"
        basis = "|".join((
            str(graph.get("runtime_sha256") or ""),
            str(sig or ""),
            str(snapshot.resolve()),
            stamp,
            "look+inventory:v1",
        ))
        return hashlib.sha256(basis.encode("utf-8")).hexdigest()

    # Purpose: Handle persist recovery probe cache for this operation.
    def _persist_recovery_probe_cache() -> None:
        """Handle persist recovery probe cache for this stage of the Interactive Fiction pipeline."""
        nonlocal recovery_probe_cache_dirty
        if not recovery_probe_cache_dirty:
            return
        payload = {
            "format": "cinterforge.if.recovery-probe-cache.v1",
            "runtime_sha256": str(graph.get("runtime_sha256") or ""),
            "story_id": str(graph.get("story_id") or ""),
            "entries": recovery_probe_cache,
        }
        _write_text_atomic_ephemeral(
            recovery_probe_cache_path,
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        )
        recovery_probe_cache_dirty = False

    # Purpose: Probe recovery anchor worker.
    def _probe_recovery_anchor_worker(sig: str, snapshot: Path) -> tuple[bool, str, str]:
        """Handle probe recovery anchor worker for this stage of the Interactive Fiction pipeline."""
        if not snapshot.is_file():
            return False, "missing_snapshot", ""
        try:
            restored_output = _run_vm_command_when_unpaused(
                _run_commands, runtime, list(STATE_OBSERVATION_COMMANDS),
                restore_snapshot=snapshot, timeout=5,
            )
            cleaned = _clean_probe_text(restored_output)
            if not cleaned.strip():
                raise RuntimeError("restored interpreter produced no usable output")
            return True, "", cleaned
        except Exception as exc:
            return False, f"restore_failed:{exc}", ""

    # Purpose: Schedule recovery probe.
    def _schedule_recovery_probe(sig: str) -> concurrent.futures.Future[tuple[bool, str, str]] | None:
        """Handle schedule recovery probe for this stage of the Interactive Fiction pipeline."""
        sig = str(sig or "")
        if not sig or sig in validated_recovery_signatures:
            return None
        state = state_by_sig.get(sig)
        if not state:
            return None
        snapshot = Path(str(state.get("snapshot") or ""))
        identity = _recovery_probe_identity(sig, snapshot)
        cached = recovery_probe_cache.get(identity)
        if isinstance(cached, dict):
            if bool(cached.get("ok")):
                validated_recovery_signatures.add(sig)
                return None
            # A failed restore is also deterministic for an unchanged runtime +
            # snapshot.  Avoid repeatedly launching an interpreter just to prove
            # the same broken save again.
            future: concurrent.futures.Future[tuple[bool, str, str]] = concurrent.futures.Future()
            future.set_result((False, str(cached.get("reason") or "cached_restore_failure"), ""))
            recovery_probe_futures[sig] = future
            return future
        future = recovery_probe_futures.get(sig)
        if future is None:
            future = recovery_probe_executor.submit(_probe_recovery_anchor_worker, sig, snapshot)
            recovery_probe_futures[sig] = future
        return future

    # Purpose: Handle prefetch recovery probes for this operation.
    def _prefetch_recovery_probes(current_sig: str = "") -> None:
        """Handle prefetch recovery probes for this stage of the Interactive Fiction pipeline."""
        if not resumed or resume_kind != "native":
            return
        candidates: list[str] = []
        if current_sig:
            candidates.append(str(current_sig))
        # Snapshot queue inspection is read-only and does not alter scheduling
        # order.  Upcoming anchors can therefore be warming in separate Frotz
        # processes while the main thread performs useful work on the current one.
        candidates.extend(str(v) for v in itertools.islice(queue, RECOVERY_PROBE_PREFETCH))
        if len(candidates) < RECOVERY_PROBE_PREFETCH:
            candidates.extend(
                str(v) for v in itertools.islice(
                    fallback_queue, 0, RECOVERY_PROBE_PREFETCH - len(candidates)
                )
            )
        scheduled = 0
        for candidate_sig in candidates:
            if candidate_sig in validated_recovery_signatures:
                continue
            if candidate_sig not in recovery_probe_futures:
                if _schedule_recovery_probe(candidate_sig) is not None:
                    scheduled += 1
        if scheduled:
            graph.setdefault("analysis", {})["recovery_probe_prefetches"] = int(
                graph.setdefault("analysis", {}).get("recovery_probe_prefetches") or 0
            ) + scheduled

    # Every retained native anchor gets one liveness turn after resume.  On that
    # first turn the crawler must execute traversal/probing work rather than an
    # opportunistic forced acquisition.  Stale pickup obligations were able to
    # monopolize a restored anchor (notably Oriental Room / Darkness branches),
    # leaving only heartbeat output and making resume appear dead.  After one
    # normal turn, ordinary acquisition semantics resume unchanged.
    resume_liveness_pending: set[str] = set(state_by_sig) if resumed and resume_kind == "native" else set()

    # Purpose: Validate recovery anchor.
    def _validate_recovery_anchor(sig: str) -> bool | None:
        """Handle validate recovery anchor for this stage of the Interactive Fiction pipeline."""
        nonlocal recovery_probe_cache_dirty
        sig = str(sig or "")
        if sig in validated_recovery_signatures:
            return True
        state = state_by_sig.get(sig)
        if not state:
            return False
        snapshot = Path(str(state.get("snapshot") or ""))
        identity = _recovery_probe_identity(sig, snapshot)
        cached = recovery_probe_cache.get(identity)
        if isinstance(cached, dict) and bool(cached.get("ok")):
            validated_recovery_signatures.add(sig)
            graph.setdefault("analysis", {})["recovery_probe_cache_hits"] = int(
                graph.setdefault("analysis", {}).get("recovery_probe_cache_hits") or 0
            ) + 1
            return True

        _prefetch_recovery_probes(sig)
        future = _schedule_recovery_probe(sig)
        if future is None and sig in validated_recovery_signatures:
            return True
        if future is None:
            ok, reason, cleaned = False, "probe_not_scheduled", ""
        else:
            if not future.done():
                return None
            ok, reason, cleaned = future.result()
            recovery_probe_futures.pop(sig, None)

        recovery_probe_cache[identity] = {
            "ok": bool(ok),
            "reason": str(reason or ""),
            "room": _room_label(str(state.get("observation") or "")),
            "validated_at": datetime.now(timezone.utc).isoformat(),
        }
        recovery_probe_cache_dirty = True
        # Cache writes are tiny and non-durable presentation/acceleration state.
        # Flush in batches so a crash only costs a few future re-validations.
        if len(recovery_probe_cache) % 16 == 0:
            _persist_recovery_probe_cache()

        if ok:
            validated_recovery_signatures.add(sig)
            graph.setdefault("analysis", {})["recovery_probe_vm_runs"] = int(
                graph.setdefault("analysis", {}).get("recovery_probe_vm_runs") or 0
            ) + 1
            print(
                f"[interactive_fiction] recovery anchor validated story={graph.get('story_id')} "
                f"state={sig[:16]} room={_room_label(str(state.get('observation') or ''))!r} "
                f"workers={RECOVERY_PROBE_WORKERS}",
                flush=True,
            )
            return True

        retired_state_signatures.add(sig)
        # Invalid recovery anchors are retired logically but their save file is
        # preserved for forensic/manual recovery.  Do not physically destroy a
        # checkpoint-era VM state merely because the current interpreter could
        # not restore it during this pass.
        session.setdefault("events", []).append({
            "sequence": int(sequence), "type": "recovery_anchor_retired",
            "state": sig, "reason": reason,
        })
        graph.setdefault("analysis", {})["invalid_recovery_anchors"] = int(
            graph.setdefault("analysis", {}).get("invalid_recovery_anchors") or 0
        ) + 1
        print(
            f"[interactive_fiction] recovery anchor retired story={graph.get('story_id')} "
            f"state={sig[:16]} reason={reason!r}",
            flush=True,
        )
        return False


    if resumed and resume_kind == "native":
        if RECOVERY_HOT_PATH_VALIDATION:
            _prefetch_recovery_probes()
        print(
            f"[interactive_fiction] recovery probe pool story={graph.get('story_id')} "
            f"workers={RECOVERY_PROBE_WORKERS} prefetch={RECOVERY_PROBE_PREFETCH} "
            f"cached={len(recovery_probe_cache)} hot_path={RECOVERY_HOT_PATH_VALIDATION}",
            flush=True,
        )
        print(
            f"[interactive_fiction] gameplay probe pool story={graph.get('story_id')} "
            f"workers={GAMEPLAY_PROBE_WORKERS} global_prefetch={GAMEPLAY_PROBE_PREFETCH} "
            f"max_inflight={gameplay_probe_max_inflight} navigation_workers=1 "
            f"per_state_prefetch={GAMEPLAY_PROBE_PER_STATE_PREFETCH} "
            "commit=single-authoritative-thread",
            flush=True,
        )

    # Purpose: Re-promote saved states on the authoritative unfound frontier cheaply.
    def _rebuild_authoritative_undiscovered_frontier(reason: str) -> int:
        """Re-promote saved states on the authoritative unfound frontier cheaply.

        The earlier implementation recomputed room topology/object obligations
        separately for every saved VM state.  With 1k+ states that became a
        stop-the-world O(states * graph-work) recovery pass.  Frontier facts are
        properties of physical rooms, not VM snapshots, so compute them once per
        exact structural room and then rank saved states using their already
        stored ``structural_room_id``.
        """
        nonlocal queue, fallback_queue, fallback_queued, sequence

        started = time.monotonic()
        observed = _observed_static_room_ids(graph)

        # Canonical boundary value is room-level work.
        boundary_score_by_room: dict[str, int] = {}
        for region in _canonical_unfound_regions(graph, observed):
            region_score = (
                int(region.get("size") or 0) * 1000
                + int(region.get("object_count") or 0) * 120
                + int(region.get("boundary_count") or 0) * 25
                + (140 if (
                    int(region.get("size") or 0) == 1
                    and int(region.get("dead_end_count") or 0) == 1
                ) else 0)
            )
            for edge in region.get("boundary_edges", []):
                room_id = str(edge.get("from") or "").strip()
                if room_id:
                    boundary_score_by_room[room_id] = max(
                        boundary_score_by_room.get(room_id, -10**9),
                        region_score,
                    )

        # Unvisited structural-exit debt is also room-level.  Count exact
        # destinations that are still unseen and whose structural edge has not
        # already been verified/exhausted.
        unseen_exit_count_by_room: dict[str, int] = {}
        for edge in graph.get("edges", []):
            if edge.get("type") not in {"structural_exit", "structural_dynamic_exit"}:
                continue
            source_room = str(edge.get("from") or "").strip()
            if not source_room:
                continue
            target_room = str(edge.get("to") or "").strip()
            if edge.get("type") == "structural_exit":
                if (
                    target_room
                    and target_room not in observed
                    and not is_guarded_orphan_room(graph, target_room)
                    and _structural_exit_status(graph, edge) != "runtime_unconfirmed"
                ):
                    unseen_exit_count_by_room[source_room] = (
                        unseen_exit_count_by_room.get(source_room, 0) + 1
                    )
            elif not edge.get("resolved"):
                unseen_exit_count_by_room[source_room] = (
                    unseen_exit_count_by_room.get(source_room, 0) + 1
                )

        # Undiscovered-object debt: compute from the same human-facing structural
        # object universe used by the dashboard, once per object rather than once
        # per VM state.  Only exact structural origin-room IDs participate.
        found_keys = _found_object_ledger_keys(graph)
        object_debt_by_room: dict[str, int] = {}
        for item in _dashboard_object_catalog(graph, location_catalog=[]):
            room_id = str(item.get("origin_room_id") or "").strip()
            if not room_id:
                continue
            zid = str(item.get("z_object_id") or "").strip()
            if zid:
                found = f"z:{zid}" in found_keys
            else:
                name = _normalized_object_name(str(item.get("name") or "")).casefold()
                found = bool(name and f"name:{name}" in found_keys)
            if not found:
                object_debt_by_room[room_id] = object_debt_by_room.get(room_id, 0) + 1

        frontier_rooms = (
            set(boundary_score_by_room)
            | set(unseen_exit_count_by_room)
            | set(object_debt_by_room)
        )
        if not frontier_rooms:
            return 0

        # Direct boundary saves are best, but an older checkpoint may already
        # have discarded all of them.  Build reverse distances over interpreter-
        # proven room routes so any surviving VM save with a known route back to
        # a boundary can become a recovery anchor.  PATHFINDER will then replay
        # the proven route toward the high-value boundary rather than declaring
        # the canonical debt unreachable.
        reverse_proven: dict[str, list[str]] = {}
        for route_rec in graph.get("analysis", {}).get("proven_room_routes", []) or []:
            route_src = str(route_rec.get("from") or "").strip()
            route_dst = str(route_rec.get("to") or "").strip()
            route_cmd = re.sub(r"\s+", " ", str(route_rec.get("command") or "")).strip()
            if route_src and route_dst and route_cmd:
                reverse_proven.setdefault(route_dst, []).append(route_src)

        best_route_by_room: dict[str, tuple[int, int]] = {}
        for frontier_room in frontier_rooms:
            frontier_value = (
                int(unseen_exit_count_by_room.get(frontier_room, 0)) * 100000
                + int(object_debt_by_room.get(frontier_room, 0)) * 10000
                + max(0, int(boundary_score_by_room.get(frontier_room, 0)))
            )
            distances = {frontier_room: 0}
            work = deque([frontier_room])
            while work:
                route_dst = work.popleft()
                next_distance = distances[route_dst] + 1
                for route_src in reverse_proven.get(route_dst, []):
                    if route_src in distances:
                        continue
                    distances[route_src] = next_distance
                    work.append(route_src)
            for route_room, route_distance in distances.items():
                prior = best_route_by_room.get(route_room)
                candidate = (int(route_distance), -int(frontier_value))
                if prior is None or candidate < prior:
                    best_route_by_room[route_room] = candidate

        ranked: list[tuple[tuple[int, int, int, int, int, int, int], str, str, str]] = []
        routed_ranked_count = 0
        for candidate_sig, candidate_state in state_by_sig.items():
            if candidate_sig in retired_state_signatures:
                continue
            candidate_id = str(candidate_state.get("id") or "")
            room_id = str(candidate_state.get("structural_room_id") or "").strip()
            if not room_id:
                inferred_room = _static_room_for_probe(graph, candidate_state)
                room_id = str((inferred_room or {}).get("id") or "").strip()
                if room_id:
                    candidate_state["structural_room_id"] = room_id
            if not candidate_id or not room_id:
                continue

            route_info = best_route_by_room.get(room_id)
            if route_info is None:
                continue
            route_distance, neg_frontier_value = route_info
            direct_frontier = 0 if room_id in frontier_rooms else 1
            if direct_frontier:
                routed_ranked_count += 1

            unseen_count = int(unseen_exit_count_by_room.get(room_id, 0))
            object_count = int(object_debt_by_room.get(room_id, 0))
            boundary_score = int(boundary_score_by_room.get(room_id, -10**9))
            inventory_count = len(_inventory_names(candidate_state))
            depth = len(candidate_state.get("path", []))

            rank = (
                direct_frontier,
                int(route_distance),
                int(neg_frontier_value),
                -unseen_count,
                -object_count,
                -boundary_score,
                -inventory_count - depth,
            )
            room_key = f"static:{room_id}"
            capability = _room_service_capability_key(candidate_state, room_key)
            service_key = f"{room_key}|{capability}"

            # Exhaustion is durable for a direct boundary/capability bucket.
            # Canonical debt at the room does *not* make an already-serviced
            # snapshot executable again: doing that caused fixed-point rebuild
            # to promote the same Outside Grate states forever.  The only safe
            # override is a routed anchor whose current room is elsewhere; that
            # state is being selected for proven transit to the boundary rather
            # than another probe of its exhausted local room.
            service_exhausted = (
                service_key in durably_exhausted_service_keys
                or _current_room_service_attempts(room_key, capability) >= room_service_attempt_budget
            )
            if service_exhausted and int(route_distance) <= 0:
                continue

            ranked.append((rank, candidate_sig, room_key, capability))

        if not ranked:
            return 0

        ranked.sort(key=lambda item: item[0])
        selected: list[str] = []
        room_counts: dict[str, int] = {}
        capability_seen: set[tuple[str, str]] = set()
        for _rank, candidate_sig, room_key, capability in ranked:
            if room_counts.get(room_key, 0) >= 2:
                continue
            cap_key = (room_key, capability)
            if cap_key in capability_seen:
                continue
            capability_seen.add(cap_key)
            room_counts[room_key] = room_counts.get(room_key, 0) + 1
            selected.append(candidate_sig)
            if len(selected) >= 64:
                break

        if not selected:
            return 0

        selected_set = set(selected)
        queue = deque(sig for sig in queue if sig not in selected_set)
        fallback_queue = deque(sig for sig in fallback_queue if sig not in selected_set)
        fallback_queued = set(fallback_queue)
        for room_key, parked in list(deferred_room_states.items()):
            kept = []
            for parked_key in parked:
                parked_sig, parked_fallback = parked_key
                if parked_sig in selected_set:
                    deferred_room_state_keys.discard((parked_sig, parked_fallback))
                else:
                    kept.append(parked_key)
            if kept:
                deferred_room_states[room_key] = kept
            else:
                deferred_room_states.pop(room_key, None)
        for candidate_sig in reversed(selected):
            queue.appendleft(candidate_sig)

        elapsed_ms = (time.monotonic() - started) * 1000.0
        graph["analysis"]["authoritative_frontier_rebuilds"] = int(
            graph["analysis"].get("authoritative_frontier_rebuilds") or 0
        ) + 1
        graph["analysis"]["authoritative_frontier_promoted"] = len(selected)
        graph["analysis"]["authoritative_frontier_rebuild_ms"] = round(elapsed_ms, 2)
        graph["analysis"]["room_service_deferred_states"] = len(deferred_room_state_keys)
        session["events"].append({
            "sequence": sequence,
            "type": "authoritative_frontier_rebuilt",
            "reason": reason,
            "promoted": len(selected),
            "boundary_rooms": len(boundary_score_by_room),
            "frontier_rooms": len(frontier_rooms),
            "frontier": len(queue),
            "fallback": len(fallback_queue),
            "elapsed_ms": round(elapsed_ms, 2),
        })
        sequence += 1
        print(
            f"[interactive_fiction] authoritative frontier rebuild story={graph.get('story_id')} "
            f"reason={reason} promoted={len(selected)} boundary_rooms={len(boundary_score_by_room)} "
            f"frontier_rooms={len(frontier_rooms)} routed_candidates={routed_ranked_count} "
            f"frontier={len(queue)} fallback={len(fallback_queue)} "
            f"deferred={len(deferred_room_state_keys)} elapsed_ms={elapsed_ms:.1f}",
            flush=True,
        )
        return len(selected)


    # Ctrl-C is a normal maintainer workflow during long graph discovery.  The
    # parent setup process can be interrupted while this child still has new VM
    # states and scheduler metadata that have not reached the next periodic
    # checkpoint. Persist that exact frontier immediately, then terminate with
    # the conventional interrupt exit status so a restart resumes where the
    # maintainer stopped without emitting a traceback after a successful save.
    previous_sigint_handler = signal.getsignal(signal.SIGINT)
    sigbreak = getattr(signal, "SIGBREAK", None)
    previous_sigbreak_handler = signal.getsignal(sigbreak) if sigbreak is not None else None
    interrupt_checkpoint_active = False
    interrupt_stop_requested = threading.Event()

    # Purpose: Handle checkpoint on sigint for this operation.
    def _checkpoint_on_sigint(signum: int, frame: Any) -> None:
        """Checkpoint once, request a graceful traversal stop, and return from the signal handler."""
        nonlocal interrupt_checkpoint_active
        # Never throw SystemExit/KeyboardInterrupt from this handler.  Python may
        # deliver a second Ctrl-C while concurrent.futures is already joining its
        # worker threads; raising from that shutdown callback produces the noisy
        # ``Exception ignored in threading._shutdown`` traceback even though the
        # graph checkpoint itself succeeded.  Instead, checkpoint exactly once and
        # let the authoritative scheduler unwind through its normal cleanup block.
        if interrupt_checkpoint_active:
            return
        interrupt_checkpoint_active = True
        interrupt_stop_requested.set()
        # Wake every lane that can be sleeping so the main traversal reaches its
        # cleanup boundary promptly, including a UI-paused authoritative lane.
        traversal_pause_requested.clear()
        with vm_command_condition:
            vm_command_condition.notify_all()
        pathfinder_stop.set()
        for worker_wake in pathfinder_worker_wakes.values():
            worker_wake.set()
        try:
            _commit_current_room_service()
            session["exploration_status"] = "interrupted"
            graph["analysis"]["exploration_status"] = "interrupted"
            checkpoint("interrupt", quick=True)
        except Exception as exc:
            print(
                f"[interactive_fiction] interrupt checkpoint failed story={graph.get('story_id')} "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )

    signal.signal(signal.SIGINT, _checkpoint_on_sigint)
    if sigbreak is not None:
        # update_data_pipeline uses CTRL_BREAK_EVENT for a dedicated Windows
        # child process group; treat that console interrupt identically to
        # SIGINT so the same atomic checkpoint path runs on Windows.
        signal.signal(sigbreak, _checkpoint_on_sigint)

    # The scheduler is now fully reconstructed and the interrupt handler is
    # active. Start the loopback UI control before publishing the first live state
    # so the Pause button is actionable as soon as the viewer connects.
    _start_traversal_control_server()
    # Persist the migrated/native shape before executing another VM command so a
    # resume cannot regress to graph-only legacy state.
    progress("resume" if resumed else "start", force=True)
    checkpoint("resume" if resumed else "start")
    if render_frames:
        # Prime the change-driven presentation once after the control server and
        # durable checkpoint are ready.  From here on, interpreter/state events
        # publish explicitly; no periodic live UI heartbeat thread is started.
        live_browser_ready = True
        with live_state_lock:
            initial_node = str(live_state.get("current_node") or "")
            initial_room = str(live_state.get("current_room") or "")
            initial_location = str(live_state.get("current_location") or "Unknown")
            initial_movement = list(live_state.get("movement_events") or [])[-32:]
        initial_status = _live_status_snapshot(initial_location)
        _write_live_browser_state(initial_node, initial_room, initial_location, initial_status)
        _write_current_movement_js(output_dir, initial_movement)
        _mark_live_change("movement")

    # Purpose: Count canonical geographic obligations that still require runtime work.
    def _actionable_structural_debt_count() -> int:
        """Count canonical geographic obligations that still require runtime work.

        This is deliberately room-level and cheap enough for fixed-point checks.
        Runtime-unconfirmed and guarded-orphan exits are already terminal planning
        evidence and therefore do not keep the crawl alive.
        """
        observed = _observed_static_room_ids(graph)
        debt = 0
        for edge in graph.get("edges", []):
            edge_type = str(edge.get("type") or "")
            if edge_type == "structural_exit":
                destination_id = str(edge.get("to") or "").strip()
                if (
                    destination_id
                    and destination_id not in observed
                    and not is_guarded_orphan_room(graph, destination_id)
                    and _structural_exit_status(graph, edge) != "runtime_unconfirmed"
                ):
                    debt += 1
            elif edge_type == "structural_dynamic_exit" and not edge.get("resolved"):
                debt += 1
        return debt

    # v351: pathfinding owns a dedicated, persistent advisory thread.  The
    # authoritative traversal/VM state remains single-writer on this thread, but
    # deciding *which saved anchor should run next* must never wait behind object
    # acquisition, recovery validation, rendering, or puzzle bookkeeping.
    #
    # The traversal thread publishes small immutable frontier snapshots.  The
    # planner continuously ranks the newest snapshot and publishes one recommendation.
    # Recommendations are advisory only: before adoption the authoritative thread
    # re-checks that the state still exists and is still queued.  This preserves
    # checkpoint determinism while allowing the planner to run for the entire crawl.
    pathfinder_stop = threading.Event()
    pathfinder_ready = threading.Event()
    pathfinder_lock = threading.Lock()
    pathfinder_snapshot: dict[str, Any] = {"generation": 0, "candidates": ()}
    # The fallback planner is a small heterogeneous team, not N copies of the
    # same heuristic.  Every worker consumes the exact same immutable material-
    # generation snapshot and therefore reasons from one definitive restore
    # point, but each worker owns a different search bias.  A material discovery
    # invalidates the whole generation at once; stale advice is never adopted.
    pathfinder_worker_kinds = (
        "specialist_validation", "geography", "unvisited_room", "character", "device", "object", "capability", "local_puzzle",
    )
    pathfinder_worker_wakes = {kind: threading.Event() for kind in pathfinder_worker_kinds}
    # Worker planning is concurrent. Keep diagnostic lines whole and only emit a
    # lane when its effective advice changes; logging every identical generation
    # was both unreadable and expensive enough to distort traversal timing.
    worker_log_lock = threading.Lock()
    worker_last_lane_log: dict[str, tuple[Any, ...]] = {}
    worker_last_material_log = -1

    # High-frequency scheduler events can occur hundreds of times per minute.
    # Keep the terminal useful by rate-limiting repeated diagnostics while still
    # logging the first occurrence of each materially distinct event immediately.
    diagnostic_log_lock = threading.Lock()
    diagnostic_last_at: dict[tuple[Any, ...], float] = {}
    diagnostic_counts: dict[tuple[Any, ...], int] = {}

    def _log_repeated_diagnostic(
        key: tuple[Any, ...],
        message: str,
        *,
        min_interval_s: float = 0.0,
        every_n: int = 0,
    ) -> bool:
        """Print a repeated diagnostic sparsely without changing solver behavior."""
        now = time.monotonic()
        with diagnostic_log_lock:
            count = int(diagnostic_counts.get(key) or 0) + 1
            diagnostic_counts[key] = count
            last_at = diagnostic_last_at.get(key)
            should_log = last_at is None
            if not should_log and min_interval_s > 0.0 and now - float(last_at) >= min_interval_s:
                should_log = True
            if not should_log and every_n > 0 and count % every_n == 0:
                should_log = True
            if should_log:
                diagnostic_last_at[key] = now
        if should_log:
            print(message, flush=True)
        return should_log

    # Purpose: Handle log worker generation for this operation.
    def _log_worker_generation(snapshot_payload: dict[str, Any]) -> None:
        """Handle log worker generation for this stage of the Interactive Fiction pipeline."""
        nonlocal worker_last_material_log
        generation = int(pathfinder_snapshot_generation)
        material_generation = int(material_progress_generation)
        should_log = generation <= 3 or generation % 25 == 0 or material_generation != worker_last_material_log
        if not should_log:
            return
        with worker_log_lock:
            worker_last_material_log = material_generation
            print(
                f"[interactive_fiction] worker generation story={graph.get('story_id')} "
                f"generation={generation} material_generation={material_generation} "
                f"anchor={str(snapshot_payload.get('material_anchor_signature') or '')[:16]} "
                f"geo_targets={len(snapshot_payload.get('geographic_target_rooms') or ())} "
                f"characters={len(snapshot_payload.get('hydration_character_rooms') or ())} "
                f"devices={len(snapshot_payload.get('hydration_device_rooms') or ())} "
                f"objects={len(snapshot_payload.get('hydration_object_rooms') or ())} "
                f"specialist_edges={len(snapshot_payload.get('specialist_advisory_edges') or ())} "
                f"specialist_validation_targets={len(snapshot_payload.get('specialist_validation_targets') or ())} "
                f"specialist_service_rooms={len(snapshot_payload.get('specialist_evidence_rooms') or ())}",
                flush=True,
            )

    # Purpose: Suppress per-lane planner chatter; meaningful worker motion is logged by specialists.
'''
