# =============================================================================
# CINTERFORGE IF TRAVERSAL COMPONENT
# Specialist branch deployment, service, rejoin, retarget and collaboration.
# Loaded by engine/traversal.py into the shared engine namespace.
# =============================================================================

SOURCE = r'''    def _ensure_specialist_expedition(anchor_sig: str, anchor_state: dict[str, Any]) -> None:
        """Keep Perot, Holmes, and Watson alive on independent private VM streams.

        Specialists fork from an Agatha save, but after deployment every move is
        restored from that specialist's own most recent private Quetzal save.  No
        specialist state is inserted into ``state_by_sig`` or any other canonical
        scheduler structure; Agatha remains the sole ground-truth committer.

        The roster is filled incrementally because worker advice is asynchronous.
        A one-route assignment is *not* the lifetime of an agent: arrival causes a
        private re-plan from the specialist's current room so the named explorers
        keep wandering instead of making one hop and retiring.
        """
        nonlocal specialist_expedition_key
        # In Play mode the specialist roster does not exist.  Do not publish rows,
        # fork saves, start workers, or otherwise instantiate specialist runtime
        # state until the operator explicitly enters Solve mode.
        if not solve_mode_enabled.is_set() or solution_execution_owned.is_set():
            return
        specialist_specs = (("Perot", "#dc2626"), ("Holmes", "#16a34a"), ("Watson", "#d97706"))
        # A specialist is a scout, not a long-lived alternate protagonist.  If its
        # private branch fails to make spatial progress for this long, Agatha's
        # scheduler retires that branch and forks a fresh one from the live
        # canonical save.  Use monotonic wall time so system clock changes do not
        # affect the watchdog.
        specialist_stall_watchdog_seconds = 10.0
        candidate_expedition_key = (int(material_progress_generation), str(anchor_sig))
        warmed_actions: set[str] = set()

        with specialist_live_lock:
            start_expedition = specialist_expedition_key is None
            if start_expedition:
                specialist_expedition_key = candidate_expedition_key
                specialist_expedition_slots.clear()
                specialist_live.clear()
            expedition_key = specialist_expedition_key
            assigned_names = set(specialist_expedition_slots)

        # Publish stable named rows immediately, but never overwrite a running
        # specialist's runtime-confirmed position when the scheduler refreshes.
        # Old Z-machine binaries do not always expose a recoverable structural
        # room table (rooms=0 is valid for several classic Z3 stories).  In that
        # case specialists must use the same runtime semantic-room identity that
        # canonical traversal already uses; otherwise Agatha can explore while
        # every specialist is incorrectly deployed with room_id="" and therefore
        # has no routeable mission.
        anchor_room_info = _static_room_for_probe(graph, anchor_state) or {}
        semantic_anchor_room, semantic_anchor_name = _semantic_room_identity_for_state(graph, anchor_state or {})
        anchor_room = str(
            anchor_room_info.get("id")
            or (anchor_state or {}).get("structural_room_id")
            or semantic_anchor_room
            or ""
        )
        anchor_room_name = str(
            anchor_room_info.get("matched_room_name")
            or anchor_room_info.get("name")
            or semantic_anchor_name
            or _room_label(str((anchor_state or {}).get("observation") or ""))
        )

        def _specialist_ambiguous_geography_state(probe_state: dict[str, Any]) -> bool:
            """Return True when visible room prose cannot uniquely identify geography.

            Classic mazes intentionally reuse the same printed room title for several
            physical locations.  A structural matcher may still attach one concrete
            room id to such an observation, but that id is only a *hypothesis* when
            several maze-like structural rooms share the same printed identity.  Maze
            scouts must therefore retain the exact VM signature as their private route
            identity instead of collapsing every same-title successor onto whichever
            structural room happened to match first.
            """
            probe_state = probe_state or {}
            info = _static_room_for_probe(graph, probe_state) or {}
            room_name = _normalized_object_name(
                str(
                    info.get("matched_room_name") or info.get("name")
                    or _room_label(str(probe_state.get("observation") or ""))
                )
            ).casefold()
            # Internal/compiler object names are not the visible room identity.  If
            # the structural row has one, always prefer its recovered printed name.
            structural_id = str(info.get("id") or probe_state.get("structural_room_id") or "").strip()
            if structural_id:
                structural_node = next((
                    node for node in graph.get("nodes", [])
                    if isinstance(node, dict) and str(node.get("id") or "") == structural_id
                ), None)
                if structural_node is not None:
                    printed = _normalized_object_name(_structural_room_printed_name(structural_node)).casefold()
                    if printed:
                        room_name = printed
            if not room_name:
                return False
            matches = [
                node for node in graph.get("nodes", [])
                if isinstance(node, dict)
                and node.get("type") == "object"
                and str(node.get("semantic_role") or "") == "room"
                and _normalized_object_name(_structural_room_printed_name(node)).casefold() == room_name
            ]
            if len(matches) < 2:
                return False
            roles = (graph.get("analysis") or {}).get("room_roles") or {}
            return any(
                bool((roles.get(str(node.get("id") or "")) or {}).get("maze_like"))
                or str((roles.get(str(node.get("id") or "")) or {}).get("role") or "").casefold() == "maze"
                for node in matches
            )


        def _specialist_maze_structural_candidates(probe_state: dict[str, Any]) -> tuple[str, ...]:
            """Return finite compiled room candidates for an unresolved maze observation."""
            probe_state = probe_state or {}
            room_name = _normalized_object_name(
                _probe_room_printed_name(probe_state)
                or _room_label(str(probe_state.get("observation") or ""))
            )
            if not room_name:
                return ()
            roles = (graph.get("analysis") or {}).get("room_roles") or {}
            values = []
            nodes_by_id: dict[str, dict[str, Any]] = {}
            for node in graph.get("nodes", []) or []:
                if not isinstance(node, dict) or node.get("type") != "object" or node.get("semantic_role") != "room":
                    continue
                room_id = str(node.get("id") or "").strip()
                if not room_id or _normalized_object_name(_structural_room_printed_name(node)) != room_name:
                    continue
                role = roles.get(room_id) or {}
                if bool(role.get("maze_like")) or str(role.get("role") or "").casefold() == "maze":
                    values.append(room_id)
                    nodes_by_id[room_id] = node
            # Duplicate-title maze families often have different compiled long
            # descriptions.  Restrict the belief to the family whose description
            # is actually visible, while deliberately preserving all candidates
            # that share that same prose (the classic "all alike" maze).
            observation = re.sub(r"\s+", " ", str(probe_state.get("observation") or "")).casefold().strip()
            described = [
                room_id for room_id in values
                if _structural_room_description_text(nodes_by_id.get(room_id) or {})
                and _structural_room_description_text(nodes_by_id.get(room_id) or {}) in observation
            ]
            if described:
                values = described
            return tuple(sorted(set(values)))

        def _specialist_maze_belief_id(candidates: tuple[str, ...]) -> str:
            """Stable finite identity for unresolved same-description maze geography."""
            values = tuple(sorted({str(value) for value in candidates if str(value)}))
            if not values:
                return ""
            digest = hashlib.sha256("|".join(values).encode("utf-8")).hexdigest()[:16]
            return f"maze-belief:{digest}"

        def _specialist_maze_candidate_successors(
            source_candidates: tuple[str, ...], action: str, target_probe: dict[str, Any]
        ) -> tuple[str, ...]:
            """Propagate a finite maze-location belief through compiled topology.

            When same-description maze prose cannot identify the exact room, the
            compiled room graph still constrains where a compass command can go.
            Carry that candidate set forward until it becomes unique rather than
            manufacturing one permanent cell per volatile VM signature.
            """
            direction = _canonical_direction_from_action(action)
            if not direction or not source_candidates:
                return _specialist_maze_structural_candidates(target_probe)
            target_name = _normalized_object_name(
                _probe_room_printed_name(target_probe)
                or _room_label(str((target_probe or {}).get("observation") or ""))
            )
            destinations: set[str] = set()
            for edge in graph.get("edges", []) or []:
                if not isinstance(edge, dict) or str(edge.get("type") or "") != "structural_exit":
                    continue
                if str(edge.get("from") or "") not in source_candidates:
                    continue
                if str(edge.get("action") or "").casefold().strip() != direction:
                    continue
                destination = str(edge.get("to") or "").strip()
                room = _structural_room_by_id(graph, destination)
                if room is None:
                    continue
                if target_name and _normalized_object_name(_structural_room_printed_name(room)) != target_name:
                    continue
                destinations.add(destination)
            return tuple(sorted(destinations))

        def _specialist_private_room_identity(probe_state: dict[str, Any]) -> tuple[str, str]:
            """Return a route key that remains distinct inside unresolved maze geography."""
            info = _static_room_for_probe(graph, probe_state) or {}
            semantic_id, semantic_name = _semantic_room_identity_for_state(graph, probe_state or {})
            room_name = str(
                info.get("matched_room_name") or info.get("name") or semantic_name
                or _room_label(str((probe_state or {}).get("observation") or ""))
            )
            structural_room_id = str(
                info.get("id") or (probe_state or {}).get("structural_room_id") or ""
            ).strip()
            room_id = structural_room_id or str(semantic_id or "").strip()
            # Compiled structural room identity is the finite geography key when
            # it is available.  Same-description mazes intentionally contain many
            # distinct structural room objects, so preserving those object ids is
            # both more accurate and more stable than the raw VM signature (which
            # changes with turn/RNG state).  Fall back to an exact private state
            # only when runtime cannot resolve any structural room at all.
            if not structural_room_id and _specialist_ambiguous_geography_state(probe_state):
                sig = str((probe_state or {}).get("signature") or "").strip()
                if sig:
                    room_id = f"private-state:{sig}"
            return room_id, room_name

        if not anchor_room and _specialist_ambiguous_geography_state(anchor_state or {}):
            anchor_room, anchor_room_name = _specialist_private_room_identity(anchor_state or {})
        with specialist_live_lock:
            for pending_name, pending_color in specialist_specs:
                specialist_live.setdefault(pending_name, {
                    "name": pending_name, "color": pending_color, "kind": "waiting",
                    "deployed": False, "room_id": anchor_room, "room_name": anchor_room_name,
                    "target": "", "generation": int(material_progress_generation),
                    "material_generation": int(material_progress_generation),
                    "left_entry": False, "route_step": 0, "route_len": 0,
                    "status": "waiting",
                })

        # Purpose: Handle expedition is current for this operation.
        def _expedition_is_current() -> bool:
            """Handle expedition is current for this stage of the Interactive Fiction pipeline."""
            with specialist_live_lock:
                return specialist_expedition_key == expedition_key

        def _specialist_direct_route_to_room(
            worker_name: str, current_room: str, target_room: str
        ) -> tuple[tuple[str, ...], tuple[str, ...]]:
            """Route a private specialist to an exact capability-recovery room.

            Normal specialist targeting is novelty-driven.  Capability recovery is
            different: once the team learns that LIGHT is required, the agent must
            be able to revisit an already-known room containing the provider or one
            of its prerequisites.  Use proven/private runtime topology first and
            structural topology second, while preserving this specialist's own
            negative edge evidence.
            """
            if not current_room or not target_room or current_room == target_room:
                return (), ()
            with pathfinder_lock:
                planner_snapshot = dict(pathfinder_snapshot)
            adjacency_sets: list[dict[str, list[tuple[str, str]]]] = []
            proven: dict[str, list[tuple[str, str]]] = {}
            structural: dict[str, list[tuple[str, str]]] = {}
            for src, dst, command in planner_snapshot.get("proven_adjacency") or ():
                proven.setdefault(str(src), []).append((str(dst), str(command)))
            for src, rows in proven.items():
                structural[src] = list(rows)
            for src, dst, command in planner_snapshot.get("structural_adjacency") or ():
                row = (str(dst), str(command))
                if row not in structural.setdefault(str(src), []):
                    structural[str(src)].append(row)
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(worker_name) or {}
                blocked_edges = {(str(r), str(a)) for r, a in (slot.get("blocked_edges") or ())}
                disproved = {(str(a), str(b), str(c)) for a, b, c in (slot.get("disproved_edges") or ())}
                runtime_edges = {
                    (str(a), str(b), str(c))
                    for other in specialist_expedition_slots.values()
                    for a, b, c in (other.get("runtime_edges") or ())
                }
            for src, dst, command in runtime_edges:
                if (src, command) in blocked_edges or (src, dst, command) in disproved:
                    continue
                row = (dst, command)
                if row not in proven.setdefault(src, []):
                    proven[src].append(row)
                if row not in structural.setdefault(src, []):
                    structural[src].append(row)
            adjacency_sets.extend((proven, structural))
            for adjacency in adjacency_sets:
                queue = deque([(current_room, [])])
                seen = {current_room}
                while queue:
                    node, path = queue.popleft()
                    for nxt, action in adjacency.get(node, []):
                        if (node, action) in blocked_edges or (node, nxt, action) in disproved:
                            continue
                        if not nxt or nxt in seen:
                            continue
                        next_path = path + [(str(nxt), str(action))]
                        if nxt == target_room:
                            return (
                                tuple(action for _room, action in next_path),
                                tuple(room for room, _action in next_path),
                            )
                        seen.add(nxt)
                        queue.append((nxt, next_path))
            return (), ()

        def _specialist_darkness_recovery(
            worker_name: str, probe_state: dict[str, Any]
        ) -> dict[str, Any] | None:
            """Return the next shared LIGHT-capability recovery step for a specialist."""
            with specialist_live_lock:
                requirements = list(specialist_shared_darkness_requirements.values())
            if not requirements:
                return None
            room_info = _static_room_for_probe(graph, probe_state) or {}
            room_id = str(room_info.get("id") or probe_state.get("structural_room_id") or "")
            inventory = [
                _normalized_object_name(v) for v in _inventory_names(probe_state)
                if _normalized_object_name(v)
            ]
            requirement = max(requirements, key=lambda row: float(row.get("last_seen") or 0.0))
            blocked_room = str(requirement.get("source_room_id") or "")
            blocked_action = str(requirement.get("blocked_action") or "")
            sources = _light_capability_profiles(graph)
            if not sources or not blocked_room or not blocked_action:
                return None

            def carried(name: str) -> bool:
                name = _normalized_object_name(name)
                return bool(name) and any(
                    _name_matches(name, item) or _name_matches(item, name) for item in inventory
                )

            light = next((row for row in sources if carried(str(row.get("name") or ""))), sources[0])
            light_name = _normalized_object_name(str(light.get("name") or ""))
            if not light_name:
                return None
            if not carried(light_name):
                target = str(light.get("parent_room_id") or "")
                if room_id == target:
                    return {"kind": "acquire_light", "actions": (f"take {light_name}", f"get {light_name}"), "target_room": target}
                return {"kind": "route_to_light", "actions": (), "target_room": target}

            missing_name = ""
            missing_room = ""
            for required in light.get("required_items", []) or []:
                required_name = _normalized_object_name(str(required))
                if required_name and not carried(required_name):
                    missing_name = required_name
                    missing_room = _structural_item_room_id_by_name(graph, required_name)
                    break
            if not missing_name:
                for capability in light.get("required_power_capabilities", []) or []:
                    candidate_name, candidate_room = _structural_item_for_power_capability(graph, str(capability))
                    if candidate_name and not carried(candidate_name):
                        missing_name, missing_room = candidate_name, candidate_room
                        break
            if missing_name:
                if room_id == missing_room:
                    return {"kind": "acquire_light_dependency", "actions": (f"take {missing_name}", f"get {missing_name}"), "target_room": missing_room}
                return {"kind": "route_to_light_dependency", "actions": (), "target_room": missing_room}

            with specialist_live_lock:
                slot = specialist_expedition_slots.get(worker_name) or {}
                activated_for = str(slot.get("darkness_light_ready") or "")
            if activated_for.casefold() != light_name.casefold():
                actions = tuple(_carried_light_readiness_actions(graph, probe_state, light))
                if actions:
                    return {"kind": "activate_light", "actions": actions, "target_room": room_id, "light_name": light_name}
            if room_id != blocked_room:
                return {"kind": "return_to_dark_edge", "actions": (), "target_room": blocked_room, "light_name": light_name}
            return {"kind": "retry_dark_edge", "actions": (blocked_action,), "target_room": blocked_room, "light_name": light_name}

        specialist_snapshot_dir = snapshot_dir / "Specialists"

        # Purpose: Handle specialist child snapshot for this operation.
        def _specialist_child_snapshot(worker_name: str, step_number: int) -> Path:
            # Keep private branch saves outside TraversalState/*.sav so resume
            # recovery can never mistake them for cold Agatha canonical saves.
            """Handle specialist child snapshot for this stage of the Interactive Fiction pipeline."""
            specialist_snapshot_dir.mkdir(parents=True, exist_ok=True)
            token = hashlib.sha256(
                f"specialist|{expedition_key}|{worker_name}|{step_number}|{time.time_ns()}".encode("utf-8")
            ).hexdigest()[:16]
            return specialist_snapshot_dir / f"{worker_name.lower()}-{step_number:05d}-{token}.sav"

        def _specialist_fork_state(worker_name: str, agatha_state: dict[str, Any]) -> tuple[dict[str, Any], str]:
            """Create a literal private VM fork from Agatha's immutable save.

            Specialists must never execute directly against the canonical save
            path.  The canonical snapshot is copied once at deployment/rejoin;
            every subsequent specialist restore occurs wholly inside the private
            Specialists directory.  This makes the documented branch model true
            in the filesystem as well as in scheduler metadata.
            """
            source_value = str(agatha_state.get("snapshot") or "")
            source = Path(source_value) if source_value else Path()
            if not source_value or not source.is_file():
                return dict(agatha_state), ""
            specialist_snapshot_dir.mkdir(parents=True, exist_ok=True)
            token = hashlib.sha256(
                f"specialist-fork|{expedition_key}|{worker_name}|{source}|{time.time_ns()}".encode("utf-8")
            ).hexdigest()[:16]
            fork = specialist_snapshot_dir / f"{worker_name.lower()}-fork-{token}.sav"
            shutil.copy2(source, fork)
            # Snapshot transcript sidecars are presentation/history only.  Copy
            # them when present so the private branch remains self-describing.
            for source_sidecar, fork_sidecar in zip(
                _snapshot_transcript_paths(source), _snapshot_transcript_paths(fork)
            ):
                if source_sidecar.is_file():
                    shutil.copy2(source_sidecar, fork_sidecar)
            private_state = dict(agatha_state)
            private_state["snapshot"] = str(fork)
            return private_state, str(fork)

        # Purpose: Plan a fresh route from a specialist's *private* current room.
        def _specialist_planned_route(
            worker_name: str, worker_kind: str, current_room: str
        ) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
            """Plan a fresh route from a specialist's *private* current room.

            Return both the executable action sequence and the expected destination
            room after each action.  The latter is essential for detecting when a
            compiled/static edge disagrees with what this specialist's live VM
            actually does.
            """
            if not current_room:
                return "", (), ()
            with pathfinder_lock:
                planner_snapshot = dict(pathfinder_snapshot)

            proven: dict[str, list[tuple[str, str]]] = {}
            for src, dst, command in planner_snapshot.get("proven_adjacency") or ():
                proven.setdefault(str(src), []).append((str(dst), str(command)))
            structural: dict[str, list[tuple[str, str]]] = {key: list(value) for key, value in proven.items()}
            for src, dst, command in planner_snapshot.get("structural_adjacency") or ():
                row = (str(dst), str(command))
                bucket = structural.setdefault(str(src), [])
                if row not in bucket:
                    bucket.append(row)

            with specialist_live_lock:
                slot = specialist_expedition_slots.get(worker_name) or {}
                blocked_edges = {
                    (str(room), str(action))
                    for room, action in (slot.get("blocked_edges") or ())
                    if str(room) and str(action)
                }
                visited_targets = {str(v) for v in slot.get("visited_targets") or () if str(v)}
                visited_rooms = {str(v) for v in slot.get("visited_rooms") or () if str(v)}
                previous_room = str(slot.get("previous_room_id") or "")
                occupied_targets = {
                    str(other.get("target") or "")
                    for other_name, other in specialist_expedition_slots.items()
                    if other_name != worker_name and str(other.get("target") or "")
                }
                # Runtime-confirmed topology is expedition-private, not agent-private.
                # All three specialists begin from the same authoritative material
                # generation and execute movement-only private branches, so a
                # successful room/action transition learned by one specialist is
                # useful routing evidence for the others.  Keeping this evidence
                # isolated per agent caused v404 agents to strand independently in
                # rooms whose compiled exits were wrong even though a sibling had
                # already discovered the live way out.  Positive runtime edges are
                # therefore shared across the expedition; negative evidence remains
                # local because a failed action can depend on that specialist's
                # exact private VM state.  None of this enters Agatha's canonical
                # graph or canonical state tables.
                runtime_edges = {
                    (str(src), str(dst), str(action))
                    for other in specialist_expedition_slots.values()
                    for src, dst, action in (other.get("runtime_edges") or ())
                    if str(src) and str(dst) and str(action)
                }
                disproved_edges = {
                    (str(src), str(dst), str(action))
                    for src, dst, action in (slot.get("disproved_edges") or ())
                    if str(src) and str(dst) and str(action)
                }

            # Purpose: Handle filtered for this operation.
            def _filtered(adjacency: dict[str, list[tuple[str, str]]]) -> dict[str, list[tuple[str, str]]]:
                """Handle filtered for this stage of the Interactive Fiction pipeline."""
                filtered: dict[str, list[tuple[str, str]]] = {}
                for src, rows in adjacency.items():
                    bucket: list[tuple[str, str]] = []
                    for dst, action in rows:
                        if (src, action) in blocked_edges:
                            continue
                        if (src, dst, action) in disproved_edges:
                            continue
                        bucket.append((dst, action))
                    filtered[src] = bucket
                return filtered

            proven = _filtered(proven)
            structural = _filtered(structural)
            # Runtime-confirmed private edges override stale compiled topology for
            # this specialist only.  They never enter Agatha's canonical graph.
            for src, dst, action in runtime_edges:
                # A sibling's positive runtime edge may rescue this specialist
                # from stale compiled topology, but never override an edge/action
                # that this specialist has already demonstrated is unusable in its
                # own private state.
                if (src, action) in blocked_edges or (src, dst, action) in disproved_edges:
                    continue
                row = (dst, action)
                if row not in proven.setdefault(src, []):
                    proven[src].append(row)
                if row not in structural.setdefault(src, []):
                    structural[src].append(row)
            field_for_kind = {
                "geography": "geographic_target_rooms",
                "unvisited_room": "geographic_target_rooms",
                "character": "hydration_character_rooms",
                "device": "hydration_device_rooms",
                "object": "hydration_object_rooms",
                "capability": "hydration_object_rooms",
            }
            primary_field = field_for_kind.get(worker_kind, "geographic_target_rooms")
            primary_targets = [str(v) for v in planner_snapshot.get(primary_field) or () if str(v)]
            all_semantic_targets: list[str] = []
            for field in (
                "geographic_target_rooms", "hydration_character_rooms",
                "hydration_device_rooms", "hydration_object_rooms",
            ):
                all_semantic_targets.extend(str(v) for v in planner_snapshot.get(field) or () if str(v))
            # Specialists are scouts first.  Their private VM streams should spend
            # their movement budget pushing toward rooms Agatha has not yet
            # canonically observed, not re-tour the already-known cave merely
            # because that particular specialist has never walked it.  Keep the
            # semantic target sets as useful secondary destinations and retain the
            # entire structural graph only as a final liveness fallback.
            canonical_observed_rooms = set(_observed_static_room_ids(graph))
            geographic_targets = {
                str(v) for v in planner_snapshot.get("geographic_target_rooms") or () if str(v)
            }
            primary_target_set = set(primary_targets)
            semantic_target_set = set(all_semantic_targets)
            human_priority_room = str(
                (graph.get("analysis", {}).get("specialist_human_priority_rooms") or {}).get(worker_name) or ""
            )
            all_graph_rooms = [
                dst for rows in structural.values() for dst, _action in rows
                if dst and not str(dst).startswith("exit-routine:")
            ]
            target_pool = [
                target for target in dict.fromkeys(all_graph_rooms + primary_targets + all_semantic_targets)
                if target and not str(target).startswith("exit-routine:")
            ]

            # Maze help is a team mission.  All specialists share Agatha's
            # frontier objective; they are not assigned three unrelated semantic
            # chores while the maze is blocking exploration.  Each private VM can
            # still discover a different path because blocked/disproved evidence
            # remains specialist-local and runtime edges are merged continuously.
            maze_shared_target = str(specialist_maze_help_target or "").strip() if (
                specialist_on_demand_active and specialist_on_demand_reason == "maze"
            ) else ""
            help_shared_target = str(specialist_help_target or "").strip() if (
                specialist_on_demand_active and specialist_on_demand_reason == "stall"
            ) else ""
            shared_mission_target = maze_shared_target or help_shared_target
            if shared_mission_target and shared_mission_target not in target_pool:
                target_pool.insert(0, shared_mission_target)

            # Specialists share Agatha's mission objective, but they must not all
            # shadow her (or each other) down the same equally-good route.  Keep the
            # graph and cost model intact and vary only the specialist tie-breaker.
            # The per-worker hash is deterministic for a given expedition/edge, so
            # runs remain reproducible while Perot/Holmes/Watson naturally prefer
            # different exits whenever several shortest-path choices are available.
            def _specialist_route_tiebreak(
                node: str, target: str, nxt: str, action: str
            ) -> tuple[int, str, str]:
                worker_salt = {"Perot": "P", "Holmes": "H", "Watson": "W"}.get(
                    worker_name, worker_name
                )
                digest = hashlib.sha256(
                    f"specialist-route|{expedition_key}|{worker_salt}|{node}|{target}|{action}|{nxt}".encode("utf-8")
                ).digest()
                return (int.from_bytes(digest[:8], "big"), str(action), str(nxt))

            # Purpose: Handle bfs steps for this operation.
            def _bfs_steps(
                start: str, target: str, adjacency: dict[str, list[tuple[str, str]]]
            ) -> list[tuple[str, str, str]]:
                """Return a shortest route with a specialist-specific stable tie-break."""
                if not start or not target or start == target:
                    return []
                search_queue = deque([(start, [])])
                seen = {start}
                while search_queue:
                    node, path = search_queue.popleft()
                    rows = sorted(
                        adjacency.get(node, []),
                        key=lambda row: _specialist_route_tiebreak(
                            str(node), str(target), str(row[0]), str(row[1])
                        ),
                    )
                    for nxt, action in rows:
                        if not nxt or nxt in seen:
                            continue
                        next_path = path + [(node, str(nxt), str(action))]
                        if nxt == target:
                            return next_path
                        seen.add(nxt)
                        search_queue.append((nxt, next_path))
                return []

            specialist_target_coverage = dict(
                graph.get("analysis", {}).get("specialist_target_novelty") or {}
            )

            # During Maze Help the preserved objective is the shared mission for
            # all four actors.  Specialists should pathfind directly toward that
            # same target whenever their private topology currently supports a
            # route; local frontier probing is only the fallback that discovers
            # missing links needed to make such a route possible.

            ranked: list[tuple[int, int, int, int, int, str, tuple[str, ...], tuple[str, ...]]] = []
            for target in target_pool:
                if not target or target == current_room:
                    continue
                # A specialist explores targets; it may *travel through* an old
                # room/exit as often as a route requires, but a completed target
                # is not a new assignment.  Treating visited_targets as merely a
                # sort penalty allowed reciprocal exits to become each other's
                # best fallback forever (A -> B -> A -> B).  New canonical graph
                # discoveries naturally add fresh target ids later; until then an
                # exhausted specialist waits instead of manufacturing motion.
                if target in visited_targets and target != shared_mission_target:
                    continue
                # One specialist owns a destination at a time. A sort penalty was
                # insufficient: when frontier debt was scarce, all three agents
                # still selected the same room and re-proved the same route.
                if target in occupied_targets and target != shared_mission_target:
                    continue
                # Team-wide novelty survives branch retirement/re-fork.  If the
                # canonical reason for visiting this target is byte-for-byte the
                # same as when any specialist last serviced it, another private
                # proof adds no knowledge.  Human-directed targets deliberately
                # bypass this suppression.
                prior_coverage = dict(specialist_target_coverage.get(target) or {})
                current_fingerprint = _specialist_target_novelty_fingerprint(target, planner_snapshot)
                if (
                    target not in {human_priority_room, shared_mission_target}
                    and current_fingerprint
                    and str(prior_coverage.get("fingerprint") or "") == current_fingerprint
                ):
                    graph.setdefault("analysis", {})["specialist_duplicate_targets_suppressed"] = int(
                        graph.setdefault("analysis", {}).get("specialist_duplicate_targets_suppressed") or 0
                    ) + 1
                    continue
                steps = _bfs_steps(current_room, target, proven)
                if not steps:
                    steps = _bfs_steps(current_room, target, structural)
                if not steps:
                    continue
                route_tuple = tuple(action for _src, _dst, action in steps if action)
                expected_rooms = tuple(dst for _src, dst, _action in steps if dst)
                if not route_tuple or len(route_tuple) != len(expected_rooms):
                    continue
                # Priority is global/canonical usefulness first, private novelty
                # second.  v406 proved that using only ``visited_rooms`` makes a
                # fresh specialist regard every already-known room as unexplored,
                # producing long local tours around rooms 30/35/38/48/49/51/53.
                # A structurally reachable room that Agatha has never canonically
                # observed is the highest-value scouting assignment.  After that,
                # head toward canonical geographic/frontier debt, then the
                # specialist's own semantic domain, then other semantic work.
                # Ordinary known rooms remain only a final liveness fallback.
                if shared_mission_target and target == shared_mission_target:
                    canonical_priority = -2
                elif human_priority_room and target == human_priority_room:
                    canonical_priority = -1
                elif target not in canonical_observed_rooms:
                    canonical_priority = 0
                elif target in geographic_targets:
                    canonical_priority = 1
                elif target in primary_target_set:
                    canonical_priority = 2
                elif target in semantic_target_set:
                    canonical_priority = 3
                else:
                    # Ordinary already-known rooms are valid *transit* nodes, but
                    # they are not useful specialist missions.  v407 still kept
                    # them as a final liveness fallback, which made a specialist
                    # whose frontier route was blocked immediately manufacture
                    # motion around the local known-room cluster (for CCA, e.g.
                    # 30/35/38/48/49/51/53).  If no canonical or semantic debt is
                    # reachable from this private VM state, the specialist should
                    # wait for new topology/material evidence instead of pretending
                    # that re-visiting a known room is exploration.
                    continue
                rank = (
                    canonical_priority,
                    1 if target in occupied_targets else 0,
                    1 if previous_room and target == previous_room else 0,
                    0 if target not in visited_rooms else 1,
                    len(route_tuple),
                    target,
                    route_tuple,
                )
                ranked.append(rank + (expected_rooms,))
            if not ranked:
                # Frontier-residency must not become hibernation.  If the shared
                # canonical mission planner has no useful target, fall back to the
                # nearest structurally reachable room this *private specialist* has
                # not visited yet.  This is deliberately weaker than canonical debt:
                # it never manufactures a canonical commit, but it lets a scout keep
                # extending its own frontier instead of parking forever simply because
                # the global novelty ledger has already serviced every named mission.
                private_ranked: list[tuple[int, int, str, tuple[str, ...], tuple[str, ...]]] = []
                for target in dict.fromkeys(all_graph_rooms):
                    if (
                        not target or target == current_room or target in visited_rooms
                        or target in occupied_targets or str(target).startswith("exit-routine:")
                    ):
                        continue
                    steps = _bfs_steps(current_room, target, proven)
                    if not steps:
                        steps = _bfs_steps(current_room, target, structural)
                    if not steps:
                        continue
                    route_tuple = tuple(action for _src, _dst, action in steps if action)
                    expected_rooms = tuple(dst for _src, dst, _action in steps if dst)
                    if not route_tuple or len(route_tuple) != len(expected_rooms):
                        continue
                    private_ranked.append((
                        0 if target not in canonical_observed_rooms else 1,
                        len(route_tuple), target, route_tuple, expected_rooms,
                    ))
                if not private_ranked:
                    return "", (), ()
                private_ranked.sort(key=lambda row: (row[0], row[1], row[2], row[3], row[4]))
                best_private = private_ranked[0]
                graph.setdefault("analysis", {})["specialist_private_frontier_fallbacks"] = int(
                    graph.setdefault("analysis", {}).get("specialist_private_frontier_fallbacks") or 0
                ) + 1
                return str(best_private[2]), tuple(best_private[3]), tuple(best_private[4])
            ranked.sort(key=lambda row: (row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[7]))
            best = ranked[0]
            return str(best[5]), tuple(best[6]), tuple(best[7])

        # Purpose: Return Agatha's current executable canonical state for specialist rejoin.
        def _current_agatha_redeployment_state() -> tuple[str, dict[str, Any], str, str]:
            """Return Agatha's current executable canonical state for specialist rejoin.

            Specialists are allowed to abandon private branches, but they are never
            allowed to make one canonical.  Re-deployment therefore resolves the
            canonical state currently owned by Agatha (``session.current_node``)
            and forks its existing save.  The durable material anchor is only a
            safety fallback when the live canonical node is transiently unavailable.
            """
            current_node = str(session.get("current_node") or "")
            live_sig = current_node[6:] if current_node.startswith("state:") else current_node
            live_state = state_by_sig.get(live_sig)
            if live_state is None or not str(live_state.get("snapshot") or ""):
                live_sig = str(material_anchor_signature or anchor_sig)
                live_state = state_by_sig.get(live_sig) or anchor_state
            live_state = dict(live_state or {})
            live_room_info = _static_room_for_probe(graph, live_state) or {}
            semantic_live_room, semantic_live_name = _semantic_room_identity_for_state(graph, live_state)
            live_room = str(
                live_room_info.get("id")
                or live_state.get("structural_room_id")
                or semantic_live_room
                or ""
            )
            live_room_name = str(
                live_room_info.get("matched_room_name")
                or live_room_info.get("name")
                or semantic_live_name
                or _room_label(str(live_state.get("observation") or ""))
            )
            if not live_room and _specialist_ambiguous_geography_state(live_state):
                live_room, live_room_name = _specialist_private_room_identity(live_state)
            return live_sig, live_state, live_room, live_room_name

        # Purpose: Retire a dead private branch and immediately fork Agatha's live save.
        def _rejoin_and_redeploy_specialist(index: int, reason: str) -> bool:
            """Retire a dead private branch and immediately fork Agatha's live save."""
            if index >= len(specialist_specs) or not _expedition_is_current():
                return False
            name, _color = specialist_specs[index]
            live_sig, live_state, live_room, live_room_name = _current_agatha_redeployment_state()

            # Maze is persistent Help Exploring, not a disposable specialist
            # excursion.  Agatha is deliberately free to leave the maze and keep
            # pursuing her ordinary mission while the team maps it.  Therefore an
            # exhausted private maze branch must NOT re-fork from Agatha's current
            # live save: doing so silently pulls the scout out of the maze and,
            # once all three scouts do it, leaves a deployed-but-idle team sitting
            # beside Agatha.  Backtrack to the preserved maze-entry VM state instead.
            maze_redeployment = bool(
                specialist_on_demand_active
                and specialist_on_demand_reason == "maze"
                and str(specialist_maze_help_entry_sig or "").strip()
            )
            if maze_redeployment:
                # Resume from the deepest still-actionable private maze frontier,
                # not blindly from the original entry.  Each successful maze move
                # contributes its exact VM state to this bounded frontier stack.
                # Once a branch exhausts, the next scheduler tick walks the stack
                # backwards until it finds a state with an untried direction.
                # This is ordinary DFS backtracking over private saves: finite,
                # persistent across branch retirement, and incapable of replaying
                # the same exhausted entry/action combination forever.
                with specialist_live_lock:
                    maze_slot = specialist_expedition_slots.get(name) or {}
                    maze_frontier_states = [
                        dict(value) for value in (maze_slot.get("maze_frontier_states") or ())
                        if isinstance(value, dict)
                    ]
                resume_state = {}
                for candidate_state in reversed(maze_frontier_states):
                    candidate_snapshot = str(candidate_state.get("snapshot") or "")
                    if not candidate_snapshot or not Path(candidate_snapshot).is_file():
                        continue
                    if _specialist_untried_dynamic_frontier_actions(name, candidate_state):
                        resume_state = dict(candidate_state)
                        break

                maze_entry_sig = str(specialist_maze_help_entry_sig or "").strip()
                maze_entry_state = dict(state_by_sig.get(maze_entry_sig) or {})
                if not resume_state:
                    # Every saved DFS node for this scout is exhausted.  Falling
                    # back to the original Maze entry here simply recreates the
                    # same branch forever because its exact-state/action ledger is
                    # intentionally persistent.  Park until canonical/sibling
                    # knowledge or material state changes instead.
                    with specialist_live_lock:
                        slot = specialist_expedition_slots.get(name)
                        row = specialist_live.get(name)
                        knowledge_generation = int(
                            (graph.get("analysis") or {}).get("specialist_knowledge_generation") or 0
                        )
                        if slot is not None:
                            slot["status"] = "maze_frontier_waiting"
                            slot["route_running"] = False
                            slot["step_inflight"] = False
                            slot["service_inflight"] = False
                            slot["maze_backtrack_reason"] = ""
                            slot["maze_wait_knowledge_generation"] = knowledge_generation
                            slot["maze_wait_material_generation"] = int(material_progress_generation)
                        if row is not None:
                            row["status"] = "maze_frontier_waiting"
                            row["route_complete"] = True
                    graph.setdefault("analysis", {})["specialist_maze_frontiers_exhausted"] = int(
                        graph.setdefault("analysis", {}).get("specialist_maze_frontiers_exhausted") or 0
                    ) + 1
                    print(
                        f"[interactive_fiction] specialist maze DFS exhausted story={graph.get('story_id')} "
                        f"name={name} mission_target={str(specialist_maze_help_target or '')!r} "
                        f"canonical_commit=False",
                        flush=True,
                    )
                    return True
                maze_entry_snapshot = str(resume_state.get("snapshot") or "")
                if resume_state and maze_entry_snapshot and Path(maze_entry_snapshot).is_file():
                    live_sig = str(resume_state.get("signature") or "").strip() or maze_entry_sig
                    live_state = resume_state
                    maze_room_info = _static_room_for_probe(graph, resume_state) or {}
                    semantic_maze_room, semantic_maze_name = _semantic_room_identity_for_state(
                        graph, resume_state
                    )
                    live_room = str(
                        maze_room_info.get("id")
                        or resume_state.get("structural_room_id")
                        or resume_state.get("private_room_id")
                        or semantic_maze_room
                        or specialist_maze_help_entry_room
                        or ""
                    )
                    live_room_name = str(
                        maze_room_info.get("matched_room_name")
                        or maze_room_info.get("name")
                        or semantic_maze_name
                        or _room_label(str(resume_state.get("observation") or ""))
                    )
                    if not live_room or _specialist_ambiguous_geography_state(resume_state):
                        private_id = str(resume_state.get("private_room_id") or "").strip()
                        if private_id:
                            live_room = private_id
                        else:
                            live_room, live_room_name = _specialist_private_room_identity(resume_state)

            restore_value = str(live_state.get("snapshot") or "")
            if not live_sig or not restore_value:
                print(
                    f"[interactive_fiction] specialist waiting with Agatha story={graph.get('story_id')} "
                    f"name={name} agatha_state={str(live_state.get('id') or live_sig)!r} "
                    f"agatha_room={live_room!r} reason='no useful specialist mission' canonical_commit=False",
                    flush=True,
                )
                return False
            private_live_state, private_fork_snapshot = _specialist_fork_state(name, live_state)
            if not private_fork_snapshot:
                return False
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(name)
                row = specialist_live.get(name)
                if slot is None or bool(slot.get("step_inflight")) or bool(slot.get("service_inflight")):
                    return False
                old_private = str(slot.get("private_snapshot") or "")
                worker_kind = str(slot.get("kind") or "geography")
                total_steps = int(slot.get("total_steps") or 0)
                prior_fork_signature = str(slot.get("fork_agatha_signature") or "")
                # Negative navigation evidence belongs to the canonical VM state
                # from which this private branch was forked.  A blocked specialist
                # route often rejoins Agatha without Agatha having changed at all;
                # discarding blocked/disproved edges at that point immediately
                # assigns the same failed route again forever.  Preserve that
                # evidence only while re-forking the exact same canonical state.
                # A genuinely newer Agatha state gets a clean slate because a
                # puzzle/capability change may have made the edge traversable.
                same_canonical_fork = bool(prior_fork_signature and prior_fork_signature == live_sig)
                # Maze backtracking is still the same exploration mission even when
                # the scout is returning from a deeper private state to the entry
                # root.  Preserve branch-negative evidence and the per-semantic-state
                # action ledger so the next fork chooses an untried branch instead of
                # replaying the dead path it just exhausted.
                retain_maze_history = bool(maze_redeployment)
                retained_blocked_edges = list(slot.get("blocked_edges") or ()) if (same_canonical_fork or retain_maze_history) else []
                retained_disproved_edges = list(slot.get("disproved_edges") or ()) if (same_canonical_fork or retain_maze_history) else []
                retained_service_attempted = list(slot.get("service_attempted") or ()) if retain_maze_history else []
                retained_runtime_edges = list(slot.get("runtime_edges") or ()) if retain_maze_history else []
                slot.update({
                    "target": "", "route": (), "route_expected_rooms": (),
                    "route_step": 0, "route_complete": False, "route_running": False,
                    "step_inflight": False, "ifplayer": private_live_state,
                    "private_snapshot": private_fork_snapshot, "current_room_id": live_room,
                    "current_room_name": live_room_name, "previous_room_id": "",
                    "visited_rooms": [live_room] if live_room else [],
                    "visited_targets": [], "blocked_edges": retained_blocked_edges,
                    "runtime_edges": retained_runtime_edges, "disproved_edges": retained_disproved_edges,
                    "service_inflight": False, "service_remaining": 0,
                    "service_attempted": retained_service_attempted, "service_successes": [],
                    "branch_actions": [], "branch_action_count": 0, "branch_actions_overflow": False,
                    "fork_agatha_signature": live_sig,
                    "fork_snapshot": private_fork_snapshot,
                    "status": "rejoined", "deployed": True,
                    "rejoin_agatha_signature": live_sig,
                    "last_room_change_at": time.monotonic(),
                    "last_room_change_id": live_room,
                    "stall_watchdog_rejoin_requested": False,
                    "frontier_wait_material_generation": -1,
                    "frontier_wait_pathfinder_generation": -1,
                    "frontier_wait_hint_revision": -1,
                    "frontier_wait_replans": 0,
                    "left_entry": False, "total_steps": total_steps,
                    "agatha_material_generation": int(material_progress_generation),
                    # Rejoin means this private branch is retired and a new branch
                    # forks Agatha's current authoritative state.  Private reactive
                    # lifecycle ledgers must be rebased at the same boundary;
                    # preserving stale Puzzle/Boss state from the retired save can
                    # make a solved lock or finished Boss keep owning unrelated
                    # commands after Agatha has already progressed past it.
                    "puzzle_runtime": {
                        str(pid): dict(value) for pid, value in puzzle_runtime.items()
                        if isinstance(value, dict)
                    },
                    "active_puzzles": [
                        str(pid) for pid, value in puzzle_runtime.items()
                        if isinstance(value, dict) and bool(value.get("active"))
                    ],
                    "boss_runtime": {
                        str(bid): dict(value) for bid, value in boss_runtime.items()
                        if isinstance(value, dict)
                    },
                })
                if row is not None:
                    row.update({
                        "kind": worker_kind, "deployed": True, "room_id": live_room,
                        "room_name": live_room_name, "target": "",
                        "material_generation": int(material_progress_generation),
                        "left_entry": False, "route_step": 0, "route_len": 0,
                        "route_complete": False, "status": "rejoined",
                    })
                # Private saves are branch execution infrastructure.  Do not
                # unlink the retired head here: callbacks from the just-retired
                # generation may still be restoring it, and promotion may have
                # pinned metadata referring to it.  Specialist filenames are
                # generation-unique, so retaining them for the graph lifetime is
                # safe; graph-lifetime cleanup/archive owns reclamation.
            if maze_redeployment:
                print(
                    f"[interactive_fiction] specialist maze branch backtracked story={graph.get('story_id')} "
                    f"name={name} reason={reason!r} maze_entry_state={str(live_state.get('id') or live_sig)!r} "
                    f"maze_entry_room={live_room!r} private_branch_retired={bool(old_private)} "
                    f"canonical_commit=False",
                    flush=True,
                )
            else:
                print(
                    f"[interactive_fiction] specialist rejoined Agatha story={graph.get('story_id')} "
                    f"name={name} reason={reason!r} agatha_state={str(live_state.get('id') or live_sig)!r} "
                    f"agatha_room={live_room!r} private_branch_retired={bool(old_private)} "
                    f"canonical_commit=False",
                    flush=True,
                )
            # Maze Help owns a private navigation frontier rooted at the preserved
            # maze-entry save.  Never fall through from that root into the ordinary
            # global specialist route planner: doing so is exactly what caused an
            # exhausted Maze scout to redeploy toward arbitrary cave rooms such as
            # Hall of Mists / Mountain King / other normal geography.  The scout
            # either has another exact maze direction to probe, or it is finished
            # for now and remains quietly deployed at the Maze entry.
            if maze_redeployment:
                frontier_actions = _specialist_untried_dynamic_frontier_actions(name, private_live_state)
                if frontier_actions:
                    print(
                        f"[interactive_fiction] specialist maze rejoin frontier story={graph.get('story_id')} "
                        f"name={name} room={live_room!r} actions={frontier_actions!r} "
                        f"mission_target={str(specialist_maze_help_target or '')!r} canonical_commit=False",
                        flush=True,
                    )
                    return _begin_specialist_local_service(index, "maze_rejoin_frontier")
                with specialist_live_lock:
                    slot = specialist_expedition_slots.get(name)
                    row = specialist_live.get(name)
                    knowledge_generation = int(
                        (graph.get("analysis") or {}).get("specialist_knowledge_generation") or 0
                    )
                    if slot is not None:
                        slot["status"] = "maze_frontier_waiting"
                        slot["route_running"] = False
                        slot["step_inflight"] = False
                        slot["service_inflight"] = False
                        slot["maze_wait_knowledge_generation"] = knowledge_generation
                        slot["maze_wait_material_generation"] = int(material_progress_generation)
                    if row is not None:
                        row["status"] = "maze_frontier_waiting"
                        row["target"] = ""
                        row["route_step"] = 0
                        row["route_len"] = 0
                        row["route_complete"] = True
                graph.setdefault("analysis", {})["specialist_maze_frontiers_exhausted"] = int(
                    graph.setdefault("analysis", {}).get("specialist_maze_frontiers_exhausted") or 0
                ) + 1
                print(
                    f"[interactive_fiction] specialist maze frontier parked story={graph.get('story_id')} "
                    f"name={name} room={live_room!r} "
                    f"mission_target={str(specialist_maze_help_target or '')!r} canonical_commit=False",
                    flush=True,
                )
                return True

            target, route, expected_rooms = _specialist_planned_route(name, worker_kind, live_room)
            if not route:
                with specialist_live_lock:
                    slot = specialist_expedition_slots.get(name)
                    row = specialist_live.get(name)
                    if slot is not None:
                        slot["status"] = "waiting_for_agatha_progress"
                    if row is not None:
                        row["status"] = "waiting_for_agatha_progress"
                print(
                    f"[interactive_fiction] specialist waiting with Agatha story={graph.get('story_id')} "
                    f"name={name} agatha_state={str(live_state.get('id') or live_sig)!r} "
                    f"agatha_room={live_room!r} reason='no useful specialist mission' canonical_commit=False",
                    flush=True,
                )
                return False
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(name)
                row = specialist_live.get(name)
                if slot is None:
                    return False
                slot["target"] = target
                slot["route"] = route
                slot["route_expected_rooms"] = expected_rooms
                slot["route_step"] = 0
                slot["route_complete"] = False
                slot["route_running"] = True
                slot["status"] = "traveling"
                slot["route_cycle"] = int(slot.get("route_cycle") or 0) + 1
                if row is not None:
                    row["target"] = target
                    row["route_step"] = 0
                    row["route_len"] = len(route)
                    row["route_complete"] = False
                    row["status"] = "traveling"
            print(
                f"[interactive_fiction] specialist redeployed story={graph.get('story_id')} "
                f"name={name} reason={reason!r} from_agatha_room={live_room!r} "
                f"target={target!r} route_len={len(route)} canonical_commit=False",
                flush=True,
            )
            _launch_specialist_step(index, 0)
            return True

        # Purpose: Retire a specialist branch once it has no productive local work.
        # A specialist is a scout, not an independently persistent player.  When its
        # private branch exhausts routes, executable hints, exact unknown exits, and
        # capability recovery, keeping that branch resident only creates duplicate
        # "stuck" debt.  Rejoin Agatha immediately so the specialist inherits the
        # team's latest canonical knowledge/state and can be redeployed from there.
        def _park_specialist_frontier(index: int, reason: str) -> bool:
            """Retire an exhausted private branch without recursive specialist execution.

            Maze Help used to synchronously call rejoin/redeploy here.  A rejoined
            scout could immediately enter local service, discover no candidate, and
            park again, producing park -> rejoin -> service -> park recursion in one
            Python call stack.  Maze backtracking is now a scheduler boundary: mark
            the branch pending and return.  The ordinary specialist scheduler performs
            exactly one backtrack/redeploy operation on a later tick.
            """
            if index >= len(specialist_specs) or not _expedition_is_current():
                return False
            name, _color = specialist_specs[index]
            graph.setdefault("analysis", {})["specialist_exhausted_branch_rejoins"] = int(
                graph.setdefault("analysis", {}).get("specialist_exhausted_branch_rejoins") or 0
            ) + 1
            maze_help_owned = bool(
                specialist_on_demand_active and specialist_on_demand_reason == "maze"
            )
            if maze_help_owned:
                pending_reason = f"exhausted_private_branch:{reason}"
                with specialist_live_lock:
                    slot = specialist_expedition_slots.get(name)
                    row = specialist_live.get(name)
                    if slot is None:
                        return False
                    slot["status"] = "maze_backtrack_pending"
                    slot["route_running"] = False
                    slot["step_inflight"] = False
                    slot["service_inflight"] = False
                    slot["service_remaining"] = 0
                    slot["maze_backtrack_reason"] = pending_reason
                    if row is not None:
                        row["status"] = "maze_backtrack_pending"
                graph.setdefault("analysis", {})["specialist_maze_backtracks_deferred"] = int(
                    graph.setdefault("analysis", {}).get("specialist_maze_backtracks_deferred") or 0
                ) + 1
                print(
                    f"[interactive_fiction] specialist maze backtrack deferred "
                    f"story={graph.get('story_id')} name={name} reason={pending_reason!r} "
                    f"canonical_commit=False",
                    flush=True,
                )
                return True
            return _rejoin_and_redeploy_specialist(index, f"exhausted_private_branch:{reason}")

        # Purpose: Identify real unknown-destination exits at this exact private state.
        def _specialist_untried_dynamic_frontier_actions(
            worker_name: str, probe_state: dict[str, Any]
        ) -> tuple[str, ...]:
            """Return unresolved compiled exit directions not yet tried in this semantic state.

            This is deliberately narrower than puzzle debt.  A specialist may probe a
            direction locally only when the structural graph says that direction is an
            unresolved dynamic exit whose destination is genuinely unknown.  Ordinary
            blockers and already-known routes stay with puzzle/service and route planning.
            The private semantic signature makes each probe one-shot until inventory or
            room state materially changes.
            """
            room_info = _static_room_for_probe(graph, probe_state) or {}
            room_id = str(room_info.get("id") or probe_state.get("structural_room_id") or "")
            # ``private-state:<signature>`` is created only for an exact VM state
            # whose visible geography is known to belong to an ambiguous maze-like
            # room family.  Successor observations can be terse enough that a fresh
            # title-based ambiguity check no longer reconstructs that fact.  Preserve
            # the specialist's already-proven private room identity so each newly
            # reached maze cell gets its own one-shot direction ledger.
            with specialist_live_lock:
                private_room_id = str(
                    probe_state.get("private_room_id")
                    or (specialist_expedition_slots.get(worker_name) or {}).get("current_room_id")
                    or ""
                ).strip()
            # Prefer the compiled structural room whenever runtime can resolve
            # one.  A private-state key is only a fallback for truly unresolved
            # geography; otherwise every turn/RNG change can manufacture a new
            # pseudo-cell and make maze exploration infinite.
            if not room_id and private_room_id.startswith(("private-state:", "maze-belief:")):
                room_id = private_room_id
            ambiguous_geography = bool(
                not str(room_info.get("id") or probe_state.get("structural_room_id") or "").strip()
                and (
                    private_room_id.startswith(("private-state:", "maze-belief:"))
                    or _specialist_ambiguous_geography_state(probe_state)
                )
            )
            if not room_id and not ambiguous_geography:
                return ()
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(worker_name) or {}
                # Exact private VM states are allowed to distinguish otherwise
                # indistinguishable maze cells, but they are never allowed to grow
                # without bound.  A branch that has walked this many maze steps is
                # retired/backtracked and another direction ordering is explored.
                if (
                    specialist_on_demand_active
                    and specialist_on_demand_reason == "maze"
                    and int(slot.get("branch_action_count") or 0) >= 32
                ):
                    return ()
                belief_candidates = tuple(
                    str(value) for value in (
                        probe_state.get("structural_room_candidates")
                        or slot.get("structural_room_candidates")
                        or ()
                    ) if str(value)
                )
            belief_id = _specialist_maze_belief_id(belief_candidates) if ambiguous_geography else ""
            semantic_sig = (
                # Maze presentation identity is deliberately finite (belief id),
                # but exploration attempts must be keyed to the exact private VM
                # state.  Two physically different same-description maze cells can
                # have the same belief id; collapsing their attempt ledgers makes
                # every direction appear exhausted after the first cell.
                str(probe_state.get("signature") or "").strip()
                if ambiguous_geography else
                hashlib.sha256(
                    _semantic_state_signature_basis(
                        str(probe_state.get("observation") or ""),
                        str(probe_state.get("inventory_text") or ""),
                    ).encode("utf-8")
                ).hexdigest()[:16]
            )
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(worker_name) or {}
                attempted = {
                    (str(sig), str(action).casefold())
                    for sig, action in (slot.get("service_attempted") or ())
                }
                private_runtime_actions = {
                    str(action).casefold()
                    for src, _dst, action in (slot.get("runtime_edges") or ())
                    if str(src) == room_id and str(action).strip()
                }
            canonical_runtime_actions = {
                str(edge.get("action") or "").strip().casefold()
                for edge in (graph.get("edges") or ())
                if isinstance(edge, dict)
                and str(edge.get("from") or "") == room_id
                and str(edge.get("type") or "") == "transition"
                and str(edge.get("action") or "").strip()
            }
            if ambiguous_geography:
                with specialist_live_lock:
                    candidate_rooms = tuple(
                        str(value) for value in (
                            (specialist_expedition_slots.get(worker_name) or {}).get("structural_room_candidates") or ()
                        ) if str(value)
                    )
                if not candidate_rooms:
                    candidate_rooms = tuple(
                        str(value) for value in (probe_state.get("structural_room_candidates") or ())
                        if str(value)
                    )
                if not candidate_rooms:
                    candidate_rooms = _specialist_maze_structural_candidates(probe_state)
                # An ambiguous maze belief deliberately means the compiled
                # structural room candidates are not authoritative enough to
                # constrain runtime movement.  Filtering by their exits caused
                # diagonal/up/down directions to disappear as the belief set
                # narrowed, exactly when the scouts are supposed to discover the
                # real VM topology.  Probe every still-untried parser direction
                # from the exact private VM state; runtime results become the
                # evidence that constrains subsequent pathfinding.
                actions = [
                    action for action in DIRECTIONS
                    if (semantic_sig, action.casefold()) not in attempted
                ]
                if actions:
                    rotation = {"Perot": 0, "Holmes": 1, "Watson": 2}.get(worker_name, 0) % len(actions)
                    actions = actions[rotation:] + actions[:rotation]
                return tuple(actions)

            # Maze Help may be triggered by live randomized-navigation prose before
            # enough statistical runtime evidence exists to reclassify the compiled
            # room as maze-like.  At that exact maze-local state, known structural
            # destinations are hypotheses rather than reliable routes: the point of
            # the scouts is to sample those directional exits privately and publish
            # what the VM actually does.  Admit the room's compiled directions even
            # when they are ordinary structural_exit rows; outside Maze Help this
            # function retains its narrow unresolved-dynamic-only contract.
            maze_help_owned = bool(
                specialist_on_demand_active and specialist_on_demand_reason == "maze"
            )
            room_role = (
                ((graph.get("analysis") or {}).get("room_roles") or {}).get(room_id) or {}
            )
            observation_text = str(probe_state.get("observation") or "").casefold()
            semantic_random_navigation = bool(
                ("at random" in observation_text or "randomly" in observation_text or "random" in observation_text)
                and (
                    "explor" in observation_text or "direction" in observation_text
                    or any(f" {direction} " in f" {observation_text} " for direction in DIRECTIONS)
                )
            )
            maze_local_state = bool(
                maze_help_owned
                and (
                    bool(room_role.get("maze_like"))
                    or str(room_role.get("role") or "").casefold() == "maze"
                    or semantic_random_navigation
                )
            )
            if maze_local_state:
                # Once Maze Help owns this private navigation session, the
                # compiled structural exits are evidence, not a whitelist.
                # Randomized/ambiguous maze topology can expose valid runtime
                # moves that are absent from (or contradictory to) the static
                # room record.  Probe the complete parser movement vocabulary
                # exactly once per private VM state, then let observed runtime
                # transitions constrain future planning.  This includes all
                # compass diagonals, vertical movement, and in/out.
                actions = [
                    action for action in DIRECTIONS
                    if (semantic_sig, action.casefold()) not in attempted
                ]
                if actions:
                    rotation = {"Perot": 0, "Holmes": 1, "Watson": 2}.get(worker_name, 0) % len(actions)
                    actions = actions[rotation:] + actions[:rotation]
                return tuple(actions)

            actions: list[str] = []
            for edge in graph.get("edges", []) or []:
                if not isinstance(edge, dict):
                    continue
                if (
                    str(edge.get("type") or "") != "structural_dynamic_exit"
                    or str(edge.get("from") or "") != room_id
                    or bool(edge.get("resolved"))
                ):
                    continue
                action = str(edge.get("action") or "").strip().casefold()
                if (
                    not action or action not in DIRECTIONS
                    or action in canonical_runtime_actions
                    or action in private_runtime_actions
                    or (semantic_sig, action) in attempted
                    or action in actions
                ):
                    continue
                actions.append(action)
            if actions:
                rotation = {"Perot": 0, "Holmes": 1, "Watson": 2}.get(worker_name, 0)
                rotation %= len(actions)
                actions = actions[rotation:] + actions[:rotation]
            return tuple(actions)

        # Purpose: Re-plan from the specialist's current private save while it has
        # productive work.  Once that work is exhausted, retire the branch and rejoin
        # Agatha rather than preserving an isolated stuck frontier.
        def _retarget_specialist(index: int, reason: str) -> bool:
            """Retarget locally while productive; otherwise discard and rejoin Agatha."""
            if solution_execution_owned.is_set():
                return False
            if index >= len(specialist_specs) or not _expedition_is_current():
                return False
            name, _color = specialist_specs[index]
            if _specialist_is_paused(name):
                with specialist_live_lock:
                    row = specialist_live.get(name)
                    if row is not None:
                        row["status"] = "paused"
                return False
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(name)
                if (
                    slot is None or not bool(slot.get("deployed"))
                    or bool(slot.get("step_inflight")) or bool(slot.get("service_inflight"))
                ):
                    return False
                current_room = str(slot.get("current_room_id") or "")
                worker_kind = str(slot.get("kind") or "geography")
                ifplayer = dict(slot.get("ifplayer") or {})
                private_snapshot = str(ifplayer.get("snapshot") or slot.get("private_snapshot") or "")
            # Missing/corrupt private execution state is an actual branch failure.
            # That is one of the few reasons a specialist should restore from Agatha.
            if not current_room or not private_snapshot or not Path(private_snapshot).is_file():
                return _rejoin_and_redeploy_specialist(index, f"private_state_unusable:{reason}")

            # Generic Help is additive parallel pathfinding too. During a material
            # stall, every specialist keeps Agatha's exact current mission target.
            # Different private tie-breakers may find different routes, but a scout
            # is never reassigned to unrelated semantic chores just to stay busy.
            if specialist_on_demand_active and specialist_on_demand_reason == "stall":
                mission_target = str(specialist_help_target or "").strip()
                if mission_target and mission_target != current_room:
                    planned_target, planned_route, planned_expected = _specialist_planned_route(
                        name, "geography", current_room
                    )
                    if planned_target == mission_target and planned_route:
                        with specialist_live_lock:
                            live_slot = specialist_expedition_slots.get(name)
                            live_row = specialist_live.get(name)
                            if live_slot is None:
                                return False
                            live_slot["mission_target"] = mission_target
                            live_slot["target"] = mission_target
                            live_slot["route"] = planned_route
                            live_slot["route_expected_rooms"] = planned_expected
                            live_slot["route_step"] = 0
                            live_slot["route_complete"] = False
                            live_slot["route_running"] = True
                            live_slot["status"] = "traveling"
                            live_slot["route_cycle"] = int(live_slot.get("route_cycle") or 0) + 1
                            if live_row is not None:
                                live_row["mission_target"] = mission_target
                                live_row["target"] = mission_target
                                live_row["route_step"] = 0
                                live_row["route_len"] = len(planned_route)
                                live_row["route_complete"] = False
                                live_row["status"] = "traveling"
                        print(
                            f"[interactive_fiction] specialist help pathfind "
                            f"story={graph.get('story_id')} name={name} from_room={current_room!r} "
                            f"target={mission_target!r} route_len={len(planned_route)} canonical_commit=False",
                            flush=True,
                        )
                        _launch_specialist_step(index, 0)
                        return True

                frontier_actions = _specialist_untried_dynamic_frontier_actions(name, ifplayer)
                if frontier_actions:
                    with specialist_live_lock:
                        live_slot = specialist_expedition_slots.get(name)
                        live_row = specialist_live.get(name)
                        if live_slot is None:
                            return False
                        live_slot["mission_target"] = mission_target
                        live_slot["target"] = mission_target
                        live_slot["route"] = (frontier_actions[0],)
                        live_slot["route_expected_rooms"] = ()
                        live_slot["route_step"] = 0
                        live_slot["route_complete"] = False
                        live_slot["route_running"] = True
                        live_slot["status"] = "probing_for_mission_route"
                        live_slot["route_cycle"] = int(live_slot.get("route_cycle") or 0) + 1
                        if live_row is not None:
                            live_row["mission_target"] = mission_target
                            live_row["target"] = mission_target
                            live_row["route_step"] = 0
                            live_row["route_len"] = 1
                            live_row["route_complete"] = False
                            live_row["status"] = "probing_for_mission_route"
                    print(
                        f"[interactive_fiction] specialist help frontier probe "
                        f"story={graph.get('story_id')} name={name} room={current_room!r} "
                        f"action={frontier_actions[0]!r} mission_target={mission_target!r} canonical_commit=False",
                        flush=True,
                    )
                    _launch_specialist_step(index, 0)
                    return True

                with specialist_live_lock:
                    live_slot = specialist_expedition_slots.get(name)
                    live_row = specialist_live.get(name)
                    if live_slot is not None:
                        live_slot["mission_target"] = mission_target
                        live_slot["target"] = mission_target
                        live_slot["route"] = ()
                        live_slot["route_expected_rooms"] = ()
                        live_slot["route_running"] = False
                        live_slot["status"] = "waiting_for_mission_route"
                    if live_row is not None:
                        live_row["mission_target"] = mission_target
                        live_row["target"] = mission_target
                        live_row["route_len"] = 0
                        live_row["status"] = "waiting_for_mission_route"
                return False

            # Maze Help is additive parallel pathfinding.  Every specialist keeps
            # Agatha's current mission target and first asks the ordinary private
            # pathfinder for a route to that SAME target.  If topology is still
            # incomplete, the scout probes its local dynamic frontier to discover
            # missing links, then replans toward the same mission.  It never gets
            # retargeted to unrelated cave chores merely because a maze was seen.
            if specialist_on_demand_active and specialist_on_demand_reason == "maze":
                mission_target = str(specialist_maze_help_target or "").strip()
                if mission_target and mission_target != current_room:
                    planned_target, planned_route, planned_expected = _specialist_planned_route(
                        name, "geography", current_room
                    )
                    if planned_target == mission_target and planned_route:
                        with specialist_live_lock:
                            live_slot = specialist_expedition_slots.get(name)
                            live_row = specialist_live.get(name)
                            if live_slot is None:
                                return False
                            live_slot["mission_target"] = mission_target
                            live_slot["target"] = mission_target
                            live_slot["route"] = planned_route
                            live_slot["route_expected_rooms"] = planned_expected
                            live_slot["route_step"] = 0
                            live_slot["route_complete"] = False
                            live_slot["route_running"] = True
                            live_slot["status"] = "traveling"
                            live_slot["route_cycle"] = int(live_slot.get("route_cycle") or 0) + 1
                            if live_row is not None:
                                live_row["mission_target"] = mission_target
                                live_row["target"] = mission_target
                                live_row["route_step"] = 0
                                live_row["route_len"] = len(planned_route)
                                live_row["route_complete"] = False
                                live_row["status"] = "traveling"
                        print(
                            f"[interactive_fiction] specialist maze pathfind "
                            f"story={graph.get('story_id')} name={name} from_room={current_room!r} "
                            f"target={mission_target!r} route_len={len(planned_route)} canonical_commit=False",
                            flush=True,
                        )
                        _launch_specialist_step(index, 0)
                        return True

                frontier_actions = _specialist_untried_dynamic_frontier_actions(name, ifplayer)
                if frontier_actions:
                    graph.setdefault("analysis", {})["specialist_maze_frontier_probe_wakeups"] = int(
                        graph.setdefault("analysis", {}).get("specialist_maze_frontier_probe_wakeups") or 0
                    ) + 1
                    print(
                        f"[interactive_fiction] specialist maze frontier probe "
                        f"story={graph.get('story_id')} name={name} room={current_room!r} "
                        f"actions={frontier_actions!r} mission_target={str(specialist_maze_help_target or '')!r} "
                        f"canonical_commit=False",
                        flush=True,
                    )
                    return _begin_specialist_local_service(index, f"maze_frontier:{reason}")
                # This private branch has no untried maze direction left.  A
                # deeper branch should backtrack once to the preserved maze entry,
                # but an already-exhausted entry is DONE WORK, not a reason to
                # re-fork the identical save forever.  Keep the named scout
                # deployed as quiet Maze Help so Agatha can continue her mission
                # and the other scouts can finish sibling branches.  The scheduler
                # wakes this row only if shared maze knowledge actually changes.
                probe_signature = str(ifplayer.get("signature") or "").strip()
                with specialist_live_lock:
                    entry_slot = specialist_expedition_slots.get(name) or {}
                    entry_left = bool(entry_slot.get("left_entry"))
                at_maze_entry = bool(
                    (
                        str(specialist_maze_help_entry_sig or "").strip()
                        and probe_signature == str(specialist_maze_help_entry_sig or "").strip()
                    )
                    or (
                        str(specialist_maze_help_entry_room or "").strip()
                        and current_room == str(specialist_maze_help_entry_room or "").strip()
                        and not entry_left
                    )
                )
                if at_maze_entry:
                    with specialist_live_lock:
                        live_slot = specialist_expedition_slots.get(name)
                        live_row = specialist_live.get(name)
                        if live_slot is not None:
                            live_slot["status"] = "maze_frontier_waiting"
                            live_slot["route_running"] = False
                            live_slot["step_inflight"] = False
                            live_slot["service_inflight"] = False
                            live_slot["maze_wait_knowledge_generation"] = int(
                                (graph.get("analysis") or {}).get("specialist_knowledge_generation") or 0
                            )
                            live_slot["maze_wait_material_generation"] = int(material_progress_generation)
                        if live_row is not None:
                            live_row["status"] = "maze_frontier_waiting"
                    graph.setdefault("analysis", {})["specialist_maze_frontiers_exhausted"] = int(
                        graph.setdefault("analysis", {}).get("specialist_maze_frontiers_exhausted") or 0
                    ) + 1
                    print(
                        f"[interactive_fiction] specialist maze frontier exhausted story={graph.get('story_id')} "
                        f"name={name} room={current_room!r} mission_target={str(specialist_maze_help_target or '')!r} "
                        f"canonical_commit=False",
                        flush=True,
                    )
                    return True
                # A deeper branch has exhausted its local choices.  Backtrack once
                # to the preserved entry; its attempted-direction ledger survives
                # that backtrack, so another branch is chosen there.
                return _park_specialist_frontier(index, f"maze_frontier_exhausted:{reason}")

            recovery = _specialist_darkness_recovery(name, ifplayer)
            if recovery:
                recovery_target = str(recovery.get("target_room") or "")
                recovery_actions = tuple(str(v) for v in recovery.get("actions") or () if str(v))
                if recovery_actions:
                    with specialist_live_lock:
                        live_slot = specialist_expedition_slots.get(name)
                        if live_slot is not None:
                            live_slot["forced_service_actions"] = list(recovery_actions)
                            live_slot["darkness_retry_action"] = (
                                recovery_actions[0] if str(recovery.get("kind") or "") == "retry_dark_edge" else
                                str(live_slot.get("darkness_retry_action") or "")
                            )
                    # Do not recreate the old retarget -> empty service -> retarget
                    # recursion.  Wake service only if at least one recovery action
                    # survives exact-state inventory and attempted-action filtering.
                    filtered_recovery = _specialist_local_action_candidates(name, ifplayer)
                    recovery_keys = {value.casefold() for value in recovery_actions}
                    actionable_recovery = tuple(
                        value for value in filtered_recovery if value.casefold() in recovery_keys
                    )
                    if actionable_recovery:
                        return _begin_specialist_local_service(index, f"shared_darkness:{recovery.get('kind')}")
                    with specialist_live_lock:
                        live_slot = specialist_expedition_slots.get(name)
                        if live_slot is not None:
                            live_slot["forced_service_actions"] = []
                    return _park_specialist_frontier(index, f"darkness_recovery_exhausted:{recovery.get('kind')}")
                if recovery_target and recovery_target != current_room:
                    route, expected_rooms = _specialist_direct_route_to_room(name, current_room, recovery_target)
                    if route:
                        target = recovery_target
                    else:
                        target = ""
                else:
                    target, route, expected_rooms = "", (), ()
            else:
                with specialist_live_lock:
                    live_slot = specialist_expedition_slots.get(name) or {}
                    specialist_puzzle_runtime = dict(live_slot.get("puzzle_runtime") or {})
                puzzle_target, puzzle_reason, puzzle_device = _puzzle_navigation_target(
                    specialist_puzzle_runtime, ifplayer
                )
                if puzzle_target and puzzle_target != current_room:
                    route, expected_rooms = _specialist_direct_route_to_room(name, current_room, puzzle_target)
                    target = puzzle_target if route else ""
                    if route:
                        print(
                            f"[interactive_fiction] specialist puzzle dependency route story={graph.get('story_id')} "
                            f"name={name} reason={puzzle_reason!r} device={puzzle_device!r} "
                            f"from_room={current_room!r} target={puzzle_target!r} route_len={len(route)} "
                            f"canonical_commit=False",
                            flush=True,
                        )
                else:
                    target, route, expected_rooms = _specialist_planned_route(name, worker_kind, current_room)
            if not route:
                # A human-readable solution step attached to this exact private room is
                # executable work even when topology has no named destination.
                # This is especially important for probabilistic dead ends such
                # as Witt's End: parking is wrong when the user explicitly told
                # the specialist to keep trying a parser command.
                local_solution_actions = _story_solution_actions(ifplayer)
                if local_solution_actions:
                    # A relevant solution step is not automatically executable in
                    # every private VM state.  The specialist candidate filter
                    # applies inventory/visibility and per-state attempted-action
                    # debt.  Only wake local service when at least one compiled
                    # hint command survives that filter; otherwise parking is the
                    # correct bounded outcome.  Without this gate, retarget ->
                    # service(no candidates) -> retarget recursively re-entered
                    # forever and eventually exhausted Python's call stack.
                    filtered_local_actions = _specialist_local_action_candidates(name, ifplayer)
                    actionable_hint_keys = {str(action).casefold() for action in local_solution_actions}
                    actionable_hints = tuple(
                        action for action in filtered_local_actions
                        if str(action).casefold() in actionable_hint_keys
                    )
                    if actionable_hints:
                        print(
                            f"[interactive_fiction] specialist servicing human hint "
                            f"story={graph.get('story_id')} name={name} room={current_room!r} "
                            f"actions={actionable_hints!r} reason={reason!r} canonical_commit=False",
                            flush=True,
                        )
                        return _begin_specialist_local_service(index, f"human_solution:{reason}")
                # Route planning cannot name the destination of an unresolved
                # dynamic exit.  Before parking, service only those exact unknown
                # directions from the current private save.  This is the missing
                # bridge between frontier residency and actual frontier discovery.
                frontier_actions = _specialist_untried_dynamic_frontier_actions(name, ifplayer)
                if frontier_actions:
                    graph.setdefault("analysis", {})["specialist_unknown_frontier_probe_wakeups"] = int(
                        graph.setdefault("analysis", {}).get("specialist_unknown_frontier_probe_wakeups") or 0
                    ) + 1
                    print(
                        f"[interactive_fiction] specialist probing unknown private frontier "
                        f"story={graph.get('story_id')} name={name} room={current_room!r} "
                        f"actions={frontier_actions!r} reason={reason!r} canonical_commit=False",
                        flush=True,
                    )
                    return _begin_specialist_local_service(index, f"unknown_frontier:{reason}")
                return _park_specialist_frontier(index, reason)

            with specialist_live_lock:
                slot = specialist_expedition_slots.get(name)
                row = specialist_live.get(name)
                if slot is None:
                    return False
                slot["target"] = target
                slot["route"] = route
                slot["route_expected_rooms"] = expected_rooms
                slot["route_step"] = 0
                slot["route_complete"] = False
                slot["route_running"] = True
                slot["status"] = "traveling"
                slot["route_cycle"] = int(slot.get("route_cycle") or 0) + 1
                slot["frontier_wait_replans"] = 0
                if row is not None:
                    row["target"] = target
                    row["route_step"] = 0
                    row["route_len"] = len(route)
                    row["route_complete"] = False
                    row["status"] = "traveling"
            print(
                f"[interactive_fiction] specialist retarget story={graph.get('story_id')} "
                f"name={name} reason={reason!r} from_room={current_room!r} "
                f"target={target!r} route_len={len(route)} canonical_commit=False",
                flush=True,
            )
            _launch_specialist_step(index, 0)
            return True

        # Purpose: Return bounded, semantic-only actions for a specialist's private VM.
        def _specialist_local_action_candidates(
            worker_name: str, probe_state: dict[str, Any]
        ) -> tuple[str, ...]:
            """Return bounded, semantic-only actions for a specialist's private VM.

            Named specialists use the same story-derived semantic candidate generator
            as Agatha, but movement commands are removed here.  Travel belongs to the
            specialist route planner; this phase exists specifically so an arrival can
            manipulate inventory, devices, characters, containers, and local puzzles
            before choosing another destination.
            """
            observation = str(probe_state.get("observation") or "")
            room_name = _room_label(observation)
            inventory_names = [
                _normalized_object_name(name)
                for name in _inventory_names(probe_state)
                if _normalized_object_name(name)
            ]

            # Candidate generation contains useful story-derived semantic logic,
            # but several helpers intentionally maintain graph logistics/analysis
            # as a side effect.  A specialist is a private VM branch, so running
            # those helpers against Agatha's canonical graph violates the commit
            # boundary.  Generate against an isolated graph image instead.  The
            # private VM observation/inventory remains the authoritative live state.
            # Specialists run from worker callbacks while Agatha and sibling
            # specialists may be extending the in-memory canonical graph.  A
            # deepcopy of that live mutable dictionary is therefore neither a
            # stable snapshot nor a valid concurrency boundary.  Generate private
            # service candidates from the most recently atomically published
            # canonical checkpoint instead.  Specialists may be one checkpoint
            # behind Agatha, which is appropriate for advisory/private work; they
            # must never race the authoritative graph writer.
            published_graph_path = Path(output_dir) / "canonical_graph.json"
            try:
                private_graph = json.loads(published_graph_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return ()
            private_probe_state = dict(probe_state)
            focused, fallback = _candidate_action_tiers(private_graph, private_probe_state)
            exact_structural_room_id = str(probe_state.get("structural_room_id") or "").strip()
            exact_structural_room = (
                _structural_room_by_id(graph, exact_structural_room_id)
                if exact_structural_room_id else None
            )
            room_info = exact_structural_room or _static_room_for_probe(graph, probe_state) or {}
            exact_room_id = str(
                (exact_structural_room or {}).get("id")
                or room_info.get("id")
                or exact_structural_room_id
                or ""
            )
            local_puzzle = next((
                puzzle for puzzle in graph.get("unsolved_puzzles", []) or []
                if isinstance(puzzle, dict) and str(puzzle.get("source_room_id") or "") == exact_room_id
            ), None)
            # Unknown-destination exits are the one movement class admitted to
            # specialist local service.  Use exact unresolved structural dynamic
            # exits, not the much broader set of unsolved puzzle obligations.
            frontier_probe_actions = list(
                _specialist_untried_dynamic_frontier_actions(worker_name, probe_state)
            )

            # Exact LOOK-grounded acquisition gets the first chance, matching the
            # important part of Agatha's acquisition invariant without touching her
            # canonical logistics/attempt ledgers.  The specialist's own semantic
            # signature + attempted-action memory supplies the private deduplication.
            # Structural identification may inspect inventory text as well as LOOK,
            # so it is not itself proof that an object is physically in this room.
            # Start from nouns exposed by this exact room observation, then use the
            # structural table only to identify/classify those nouns.
            exact_room_targets = [
                _normalized_object_name(_acquisition_target_name(name))
                for name in _observed_objects(observation, room_name)
                if _normalized_object_name(_acquisition_target_name(name))
            ]
            exact_room_targets = [
                name for index, name in enumerate(exact_room_targets)
                if all(not _name_matches(name, prior) for prior in exact_room_targets[:index])
                and all(not _name_matches(name, carried) for carried in inventory_names)
            ]
            visible_objects = _visible_structural_objects(graph, probe_state)
            visible_by_name = {
                _normalized_object_name(str(obj.get("name") or "")): obj
                for obj in visible_objects if _normalized_object_name(str(obj.get("name") or ""))
            }
            locally_available_names = list(dict.fromkeys([
                *exact_room_targets, *visible_by_name.keys(), *inventory_names,
            ]))
            structural_object_names = sorted({
                _normalized_object_name(str(obj.get("name") or ""))
                for obj in graph.get("nodes", []) or []
                if obj.get("type") == "object"
                and str(obj.get("semantic_role") or "").casefold() != "room"
                and _normalized_object_name(str(obj.get("name") or ""))
            }, key=len, reverse=True)

            # Purpose: Handle action references unavailable object for this operation.
            def _action_references_unavailable_object(action_text: str) -> bool:
                """Handle action references unavailable object for this stage of the Interactive Fiction pipeline."""
                normalized_action = _normalized_object_name(str(action_text or "")).casefold()
                if not normalized_action:
                    return False
                for object_name in structural_object_names:
                    needle_name = object_name.casefold()
                    if not needle_name or needle_name not in normalized_action:
                        continue
                    if any(
                        _name_matches(object_name, available) or _name_matches(available, object_name)
                        for available in locally_available_names
                    ):
                        continue
                    return True
                return False

            acquisition: list[str] = []
            for target in exact_room_targets:
                matches = [
                    obj for obj_name, obj in visible_by_name.items()
                    if _name_matches(obj_name, target) or _name_matches(target, obj_name)
                ]
                if len(matches) != 1:
                    continue
                role = str(matches[0].get("semantic_role") or "object").casefold()
                if role in {
                    "room", "portal", "portal_candidate", "fixture", "supporter",
                    "character", "plant", "liquid", "vehicle",
                }:
                    continue
                for noun in _acquisition_noun_variants(graph, target):
                    acquisition.extend((f"take {noun}", f"get {noun}"))

            with specialist_live_lock:
                slot = specialist_expedition_slots.get(worker_name) or {}
                attempted = {
                    (str(sig), str(action))
                    for sig, action in (slot.get("service_attempted") or ())
                }
            semantic_sig = hashlib.sha256(
                _semantic_state_signature_basis(
                    observation, str(probe_state.get("inventory_text") or "")
                ).encode("utf-8")
            ).hexdigest()[:16]

            successful_service_keys = _specialist_service_success_keys(exact_room_id)
            ordered: list[str] = []
            seen: set[str] = set()
            movement_heads = set(DIRECTIONS) | BASIC_MOVEMENT_VERBS
            passive_heads = set(META_STATE_COMMANDS)
            # Specialists are scouts, not independent brute-force crawlers. On a
            # non-puzzle arrival they may acquire an exact LOOK-visible object and
            # then immediately travel again. Only an actual local puzzle may open
            # semantic service, and even there we keep the focused clue/dependency
            # tier; broad fallback combinations such as "use silver on keys" or
            # "use silver on room" are explicitly excluded.
            with specialist_live_lock:
                forced_service_actions = list(
                    (specialist_expedition_slots.get(worker_name) or {}).get("forced_service_actions") or ()
                )
            solution_action_rows = _story_solution_action_rows(probe_state)
            solution_actions = [row["action"] for row in solution_action_rows]
            hint_repeat_actions = {row["action"] for row in solution_action_rows if bool(row.get("repeat"))}
            team_advisory_actions = _specialist_team_advisory_actions(exact_room_id, worker_name)
            team_advisory_keys = {action.casefold() for action in team_advisory_actions}
            maze_help_owned = bool(
                specialist_on_demand_active and specialist_on_demand_reason == "maze"
            )
            if maze_help_owned and (
                str((specialist_expedition_slots.get(worker_name) or {}).get("current_room_id") or "").startswith(("maze-belief:", "private-state:"))
                or _specialist_ambiguous_geography_state(probe_state)
            ):
                # Same-description Maze cells share prose/semantic identity.
                # Direction attempts are private-state scoped so moving into a
                # second identical-looking cell does not inherit the first cell's
                # exhausted direction list.  The UI still uses the finite belief id.
                semantic_sig = str(probe_state.get("signature") or semantic_sig).strip()
            if maze_help_owned:
                # Maze Help specialists are navigators.  Do not burn their private
                # service budget taking/dropping ordinary objects or replaying
                # unrelated semantic advice.  Exact directional frontier probes
                # remain allowed; reactive Boss/Puzzle logic appended below can
                # still intervene if a genuine mechanic blocks that probe.
                candidate_source = [*frontier_probe_actions]
            else:
                candidate_source = [
                    *solution_actions, *team_advisory_actions, *forced_service_actions,
                    *acquisition, *frontier_probe_actions,
                ]
                if local_puzzle is not None:
                    candidate_source.extend(focused)

            # Specialists get the same file-backed Boss knowledge as Agatha, but
            # their lifecycle ledger stays inside the private expedition slot.
            # No private Boss action can commit canonical graph/VM state; useful
            # results still flow through the existing specialist evidence lane.
            with specialist_live_lock:
                live_row = dict(specialist_live.get(worker_name) or {})
                live_slot = specialist_expedition_slots.get(worker_name) or {}
                specialist_boss_runtime = dict(live_slot.get("boss_runtime") or {})
            specialist_boss_command = str(live_row.get("last_action") or "")
            specialist_boss_response = str(
                live_row.get("last_response")
                or probe_state.get("raw_action_response")
                or probe_state.get("action_response")
                or ""
            )
            specialist_active_bosses = tuple(
                boss_id for boss_id, row in specialist_boss_runtime.items()
                if isinstance(row, dict) and bool(row.get("active"))
            )
            specialist_boss_advice = advise_bosses(
                BossRuntimeContext(
                    command=specialist_boss_command,
                    response=specialist_boss_response,
                    observation=observation,
                    inventory=tuple(inventory_names),
                    candidate_actions=tuple(candidate_source),
                    runtime_state=specialist_boss_runtime,
                ),
                active_boss_ids=specialist_active_bosses,
            )
            boss_actions: list[str] = []
            specialist_boss_repeat_actions: set[str] = set()
            if specialist_boss_advice:
                for advice in specialist_boss_advice:
                    row = dict(specialist_boss_runtime.get(advice.boss_id) or {})
                    row.setdefault("boss_id", advice.boss_id)
                    if not row.get("activation_command") and (advice.keep_active or advice.actions):
                        row["activation_command"] = specialist_boss_command
                    row["active"] = bool(advice.keep_active and not advice.resolved)
                    row["resolved"] = bool(advice.resolved)
                    row["reason_code"] = str(advice.reason_code or "")
                    row["pending_actions"] = list(advice.actions)
                    row["repeatable_actions"] = list(advice.repeatable_actions)
                    specialist_boss_runtime[advice.boss_id] = row
                    boss_actions.extend(advice.actions)
                    specialist_boss_repeat_actions.update(
                        str(value).casefold() for value in advice.repeatable_actions
                    )
                with specialist_live_lock:
                    live_slot = specialist_expedition_slots.get(worker_name)
                    if live_slot is not None:
                        live_slot["boss_runtime"] = specialist_boss_runtime
                        live_slot["active_bosses"] = [
                            boss_id for boss_id, row in specialist_boss_runtime.items()
                            if isinstance(row, dict) and bool(row.get("active"))
                        ]
                        if live_slot["active_bosses"]:
                            # Reactive mechanics must be allowed to finish their
                            # bounded lifecycle even when ordinary local-service
                            # policy would have retired the scout after only a few
                            # no-op turns. Wizard waits, stochastic combat, and
                            # Earthquake waits all legitimately exceed that budget.
                            live_slot["service_remaining"] = max(
                                int(live_slot.get("service_remaining") or 0), 64
                            )
            # Deterministic puzzle mechanics use the same shared source as Agatha.
            # Their private lifecycle is expedition-local just like specialist Boss state.
            with specialist_live_lock:
                live_slot = specialist_expedition_slots.get(worker_name) or {}
                specialist_puzzle_runtime = dict(live_slot.get("puzzle_runtime") or {})
            specialist_active_puzzles = tuple(
                puzzle_id for puzzle_id, row in specialist_puzzle_runtime.items()
                if isinstance(row, dict) and bool(row.get("active"))
            )
            # Puzzle feedback is state-local.  Never feed a specialist's last UI
            # action/response blindly into a Puzzle after the specialist has moved:
            # that replays an old UNLOCK/OPEN result in a different room and can
            # manufacture remote puzzle actions.  Service completion records a
            # one-shot feedback tuple keyed to the exact private semantic state and
            # room; movement clears it.
            with specialist_live_lock:
                live_slot = specialist_expedition_slots.get(worker_name) or {}
                feedback_signature = str(live_slot.get("puzzle_feedback_signature") or "")
                feedback_room_id = str(live_slot.get("puzzle_feedback_room_id") or "")
                current_signature = str(probe_state.get("signature") or semantic_sig or "")
                feedback_matches = bool(
                    feedback_signature
                    and feedback_signature == current_signature
                    and (not feedback_room_id or feedback_room_id == exact_room_id)
                )
                puzzle_feedback_command = str(live_slot.get("puzzle_feedback_command") or "") if feedback_matches else ""
                puzzle_feedback_response = str(live_slot.get("puzzle_feedback_response") or "") if feedback_matches else ""
            # Transit may have just asked the Puzzle layer to take ownership of
            # a blocked route and persisted the resulting commands in the private
            # lifecycle ledger.  Preserve those pending commands across the
            # transit -> local-service handoff instead of immediately recomputing
            # them away with a different candidate set.  Boundary-scoped puzzles
            # (Lock and similar access mechanics) may replay their pending actions
            # only in the exact room where the lifecycle recorded the boundary;
            # this keeps the handoff local and prevents stale remote manipulation.
            persisted_puzzle_actions: list[str] = []
            for runtime_row in specialist_puzzle_runtime.values():
                if not isinstance(runtime_row, dict) or not bool(runtime_row.get("active")):
                    continue
                boundary_room_id = str(runtime_row.get("boundary_room_id") or "").strip()
                if boundary_room_id and boundary_room_id != exact_room_id:
                    continue
                for value in runtime_row.get("pending_actions") or ():
                    action_text = re.sub(r"\s+", " ", str(value or "")).strip()
                    if action_text and action_text.casefold() not in {v.casefold() for v in persisted_puzzle_actions}:
                        persisted_puzzle_actions.append(action_text)

            specialist_puzzle_advice = advise_puzzles(
                PuzzleRuntimeContext(
                    command=puzzle_feedback_command,
                    response=puzzle_feedback_response,
                    observation=observation,
                    current_room_id=exact_room_id,
                    inventory=tuple(inventory_names),
                    candidate_actions=tuple(candidate_source),
                    facts=_puzzle_facts(probe_state),
                    devices=puzzle_device_profiles,
                    runtime_state=specialist_puzzle_runtime,
                ),
                active_puzzle_ids=specialist_active_puzzles,
            )
            puzzle_actions: list[str] = list(persisted_puzzle_actions)
            if specialist_puzzle_advice:
                for advice in specialist_puzzle_advice:
                    row = dict(specialist_puzzle_runtime.get(advice.puzzle_id) or {})
                    row.setdefault("puzzle_id", advice.puzzle_id)
                    row.update(dict(advice.state_updates or {}))
                    row["active"] = bool(advice.keep_active and not advice.resolved)
                    row["resolved"] = bool(advice.resolved)
                    row["reason_code"] = str(advice.reason_code or "")
                    row["pending_actions"] = list(advice.actions)
                    row["reserved_devices"] = [
                        str(value).strip() for value in getattr(advice, "reserved_devices", ())
                        if str(value).strip()
                    ]
                    specialist_puzzle_runtime[advice.puzzle_id] = row
                    puzzle_actions.extend(advice.actions)
                with specialist_live_lock:
                    live_slot = specialist_expedition_slots.get(worker_name)
                    if live_slot is not None:
                        live_slot["puzzle_runtime"] = specialist_puzzle_runtime
                        live_slot["active_puzzles"] = [
                            puzzle_id for puzzle_id, row in specialist_puzzle_runtime.items()
                            if isinstance(row, dict) and bool(row.get("active"))
                        ]
                        if feedback_matches:
                            # Advice has consumed this exact command/result pair.
                            # Keeping it around would re-apply state transitions on
                            # every candidate-generation pass.
                            live_slot["puzzle_feedback_command"] = ""
                            live_slot["puzzle_feedback_response"] = ""
                            live_slot["puzzle_feedback_signature"] = ""
                            live_slot["puzzle_feedback_room_id"] = ""
                        if live_slot["active_puzzles"]:
                            live_slot["service_remaining"] = max(
                                int(live_slot.get("service_remaining") or 0), 24
                            )

            # Generic Puzzle -> Device acquisition bridge.  Once a Puzzle reserves
            # a missing Device and geography has delivered the specialist to that
            # Device's known room, TAKE becomes a Puzzle-owned action.  This avoids
            # falling back to opportunistic room service at the exact moment the
            # prerequisite should be acquired.
            puzzle_device_actions: list[str] = []
            for puzzle_id, runtime_row in specialist_puzzle_runtime.items():
                if not isinstance(runtime_row, dict) or not bool(runtime_row.get("active")):
                    continue
                reserved = tuple(
                    str(value).strip() for value in (runtime_row.get("reserved_devices") or ())
                    if str(value).strip()
                )
                for device_name in reserved:
                    if any(
                        _name_matches(device_name, carried) or _name_matches(carried, device_name)
                        for carried in inventory_names
                    ):
                        continue
                    device_room = _known_puzzle_device_room(device_name)
                    visible_here = any(
                        _name_matches(device_name, visible) or _name_matches(visible, device_name)
                        for visible in exact_room_targets
                    )
                    if device_room == exact_room_id and visible_here:
                        take_action = f"take {device_name}"
                        if take_action.casefold() not in {value.casefold() for value in puzzle_device_actions}:
                            puzzle_device_actions.append(take_action)
                        pending = [str(value) for value in (runtime_row.get("pending_actions") or []) if str(value).strip()]
                        if take_action.casefold() not in {value.casefold() for value in pending}:
                            pending.insert(0, take_action)
                        runtime_row["pending_actions"] = pending
                        specialist_puzzle_runtime[puzzle_id] = runtime_row
            if puzzle_device_actions:
                puzzle_actions = [*puzzle_device_actions, *puzzle_actions]
                with specialist_live_lock:
                    live_slot = specialist_expedition_slots.get(worker_name)
                    if live_slot is not None:
                        live_slot["puzzle_runtime"] = specialist_puzzle_runtime
                graph.setdefault("analysis", {})["specialist_puzzle_device_acquisitions_offered"] = int(
                    graph.setdefault("analysis", {}).get("specialist_puzzle_device_acquisitions_offered") or 0
                ) + len(puzzle_device_actions)

            if boss_actions or puzzle_actions:
                candidate_source = [*boss_actions, *puzzle_actions, *candidate_source]
            for action in candidate_source:
                action = re.sub(r"\s+", " ", str(action or "")).strip()
                if not action or action in seen:
                    continue
                repeat_hint = action.casefold() in hint_repeat_actions
                repeat_boss = action.casefold() in specialist_boss_repeat_actions
                maze_direction_candidate = bool(maze_help_owned and action.casefold() in DIRECTIONS)
                if (semantic_sig, action) in attempted and not repeat_hint and not repeat_boss:
                    continue
                if repeat_hint:
                    with specialist_live_lock:
                        live_slot = specialist_expedition_slots.get(worker_name) or {}
                        repeat_counts = dict(live_slot.get("hint_repeat_counts") or {})
                    repeat_key = f"{semantic_sig}:{action.casefold()}"
                    if int(repeat_counts.get(repeat_key) or 0) >= 48:
                        continue
                learned_from_teammate = action.casefold() in team_advisory_keys
                if (
                    not maze_direction_candidate
                    and not repeat_hint
                    and not repeat_boss
                    and not learned_from_teammate
                    and _specialist_team_service_is_suppressed(
                        worker_name, exact_room_id, semantic_sig, action
                    )
                ):
                    graph.setdefault("analysis", {})["specialist_team_duplicate_actions_suppressed"] = int(
                        graph.setdefault("analysis", {}).get("specialist_team_duplicate_actions_suppressed") or 0
                    ) + 1
                    continue
                novelty_key = _specialist_action_novelty_key(action)
                if (
                    not maze_direction_candidate
                    and novelty_key and novelty_key in successful_service_keys and not learned_from_teammate
                ):
                    graph.setdefault("analysis", {})["specialist_duplicate_actions_suppressed"] = int(
                        graph.setdefault("analysis", {}).get("specialist_duplicate_actions_suppressed") or 0
                    ) + 1
                    continue
                if learned_from_teammate:
                    graph.setdefault("analysis", {})["specialist_shared_puzzle_actions_offered"] = int(
                        graph.setdefault("analysis", {}).get("specialist_shared_puzzle_actions_offered") or 0
                    ) + 1
                head = action.casefold().split(" ", 1)[0]
                if head in passive_heads:
                    continue
                forced_action_keys = {value.casefold() for value in forced_service_actions}
                if (
                    head in movement_heads
                    and action.casefold() not in frontier_probe_actions
                    and action.casefold() not in {value.casefold() for value in solution_actions}
                    and action.casefold() not in forced_action_keys
                    and action.casefold() not in {value.casefold() for value in boss_actions}
                    and action.casefold() not in {value.casefold() for value in puzzle_actions}
                ):
                    continue
                # Semantic service is local to the specialist's exact private VM
                # state. Reject actions naming a structural object that is neither
                # LOOK-visible nor carried. This prevents nonsense such as using or
                # dropping a vending machine while servicing the stalactite room.
                # Puzzle-owned actions are grounded by the active Puzzle lifecycle,
                # which may legitimately refer to a blocker/device known from
                # structural/runtime evidence even when its noun is omitted from the
                # current LOOK prose.  The generic local-availability guard exists to
                # suppress opportunistic nonsense and must not veto the command that
                # the Puzzle layer explicitly owns.
                puzzle_owned_action_keys = {value.casefold() for value in puzzle_actions}
                if (
                    head not in TAKE_GET_VERBS
                    and action.casefold() not in puzzle_owned_action_keys
                    and _action_references_unavailable_object(action)
                ):
                    continue
                if head in TAKE_GET_VERBS:
                    target = _normalized_object_name(
                        _acquisition_target_name(action.split(" ", 1)[1] if " " in action else "")
                    )
                    if (
                        not target
                        or any(_name_matches(target, carried) for carried in inventory_names)
                        or not any(
                            _name_matches(target, visible) or _name_matches(visible, target)
                            for visible in exact_room_targets
                        )
                    ):
                        continue
                specialist_puzzle_owned = {str(v).casefold() for v in puzzle_actions}
                reserved_devices = _reserved_puzzle_device_names(puzzle_runtime, specialist_puzzle_runtime)
                if _puzzle_reserved_action_conflict(action, reserved_devices, specialist_puzzle_owned):
                    graph.setdefault("analysis", {})["specialist_reserved_device_actions_suppressed"] = int(
                        graph.setdefault("analysis", {}).get("specialist_reserved_device_actions_suppressed") or 0
                    ) + 1
                    continue
                seen.add(action)
                ordered.append(action)
                # Candidate generation can be broad; the service turn itself has a
                # strict budget, so retaining a modest ordered window avoids carrying
                # thousands of parser candidates in every specialist callback.
                if len(ordered) >= 32:
                    break
            return tuple(ordered)

        # Purpose: Service one specialist room privately before it travels again.
        def _begin_specialist_local_service(index: int, reason: str) -> bool:
            """Service one specialist room privately before it travels again.

            Every accepted semantic state remains on the named specialist's private
            Quetzal lineage.  Nothing here writes ``state_by_sig``, canonical attempt
            ledgers, material progress, or Agatha's current node.
            """
            if solution_execution_owned.is_set():
                return False
            if index >= len(specialist_specs) or not _expedition_is_current():
                return False
            name, _color = specialist_specs[index]
            if _specialist_is_paused(name):
                with specialist_live_lock:
                    row = specialist_live.get(name)
                    if row is not None:
                        row["status"] = "paused"
                return
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(name)
                row = specialist_live.get(name)
                if (
                    slot is None or not bool(slot.get("deployed"))
                    or bool(slot.get("step_inflight")) or bool(slot.get("service_inflight"))
                ):
                    return False
                state = dict(slot.get("ifplayer") or {})
                room_id = str(slot.get("current_room_id") or "")
                if not state or not str(state.get("snapshot") or ""):
                    return _retarget_specialist(index, f"service_missing_state:{reason}")
                # A fresh arrival gets a bounded service budget.  Explicit human
                # repeat hints are the exception: probabilistic parser actions need
                # enough consecutive trials to be meaningful, but remain capped.
                repeat_solution_here = bool(_story_solution_repeat_actions(state))
                service_budget = 48 if repeat_solution_here else max(1, min(int(room_service_attempt_budget), 8))
                slot["service_remaining"] = service_budget
                slot["service_inflight"] = False
                slot["route_running"] = False
                slot["status"] = "servicing"
                # Local service is deliberately opportunistic, not a second crawler.
                # A specialist that cannot make useful progress must get back on the
                # road quickly.  Track consecutive no-op turns and semantic states
                # seen during this one room visit so parser spam and inverse action
                # cycles (drop/take, open/close, etc.) cannot pin an agent in place.
                slot["service_no_progress_streak"] = 0
                slot["service_visit_actions"] = []
                initial_service_sig = hashlib.sha256(
                    _semantic_state_signature_basis(
                        str(state.get("observation") or ""),
                        str(state.get("inventory_text") or ""),
                    ).encode("utf-8")
                ).hexdigest()[:16]
                slot["service_seen_signatures"] = [initial_service_sig]
                if row is not None:
                    row["status"] = "servicing"
                    row["service_remaining"] = int(slot["service_remaining"])
            print(
                f"[interactive_fiction] specialist local service story={graph.get('story_id')} "
                f"name={name} reason={reason!r} room={room_id!r} "
                f"budget={service_budget} canonical_commit=False",
                flush=True,
            )
            _launch_specialist_service_action(index)
            return True

        # Purpose: Handle launch specialist service action for this operation.
        def _launch_specialist_service_action(index: int) -> None:
            """Handle launch specialist service action for this stage of the Interactive Fiction pipeline."""
            _wait_if_ui_paused()
            if solution_execution_owned.is_set():
                return
            if index >= len(specialist_specs) or not _expedition_is_current():
                return
            name, _color = specialist_specs[index]
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(name)
                if (
                    slot is None or not bool(slot.get("deployed"))
                    or bool(slot.get("step_inflight")) or bool(slot.get("service_inflight"))
                ):
                    return
                remaining = int(slot.get("service_remaining") or 0)
                state = dict(slot.get("ifplayer") or {})
                room_id = str(slot.get("current_room_id") or "")
                room_name = str(slot.get("current_room_name") or "")
            if remaining <= 0:
                print(
                    f"[interactive_fiction] specialist local service complete story={graph.get('story_id')} "
                    f"name={name} room={room_id!r} reason='budget_exhausted' canonical_commit=False",
                    flush=True,
                )
                _retarget_specialist(index, "local_service_complete")
                return

            candidates = _specialist_local_action_candidates(name, state)
            if not candidates:
                print(
                    f"[interactive_fiction] specialist local service complete story={graph.get('story_id')} "
                    f"name={name} room={room_id!r} reason='no_semantic_actions' canonical_commit=False",
                    flush=True,
                )
                # No executable semantic action means this exact private branch
                # is exhausted.  Do not immediately retarget from the same state:
                # that can rediscover the same nominal unknown frontier, re-enter
                # local service, find no candidates again, and spin at very high
                # frequency while starving Agatha's canonical VM.  Parking uses
                # the normal exhausted-branch policy: ordinary specialists rejoin
                # and redeploy, while Maze Help backtracks to its preserved maze
                # root with attempted-direction history intact.
                _park_specialist_frontier(index, "no_semantic_actions")
                return

            restore_value = str(state.get("snapshot") or "")
            with specialist_live_lock:
                source_private_room = str(
                    (specialist_expedition_slots.get(name) or {}).get("current_room_id") or ""
                ).strip()
            ambiguous_geography_move_state = bool(
                source_private_room.startswith(("private-state:", "maze-belief:"))
                or _specialist_ambiguous_geography_state(state)
            )
            # Maze service attempts must use the same finite identity that the
            # frontier selector uses.  Previously the selector checked
            # ``(maze-belief-id, action)`` while launch recorded
            # ``(raw-vm-signature, action)``.  Because the VM signature changes
            # with turn/RNG state, no direction was ever considered attempted and
            # the three scouts could repeat the same six directions forever.
            # A resolved structural room or finite maze-belief is the navigation
            # state identity; raw VM identity is only the last-resort fallback.
            source_semantic_signature = (
                # Keep the finite maze-belief id for map/display identity, but key
                # private directional attempts to the exact forked VM state.  This
                # lets a scout try directions again after it has genuinely moved to
                # another indistinguishable Maze cell without creating graph nodes
                # for every transient VM signature.
                str(state.get("signature") or "").strip()
                if ambiguous_geography_move_state else
                hashlib.sha256(
                    _semantic_state_signature_basis(
                        str(state.get("observation") or ""), str(state.get("inventory_text") or "")
                    ).encode("utf-8")
                ).hexdigest()[:16]
            )
            repeat_solution_actions = _story_solution_repeat_actions(state)
            with specialist_live_lock:
                current_slot = specialist_expedition_slots.get(name) or {}
                current_boss_runtime = dict(current_slot.get("boss_runtime") or {})
                current_puzzle_runtime = dict(current_slot.get("puzzle_runtime") or {})
            repeat_boss_actions = {
                str(value).casefold()
                for row in current_boss_runtime.values() if isinstance(row, dict)
                for value in (row.get("repeatable_actions") or [])
            }
            puzzle_owned_actions = {
                str(value).casefold()
                for row in current_puzzle_runtime.values() if isinstance(row, dict) and bool(row.get("active"))
                for value in (row.get("pending_actions") or [])
            }
            action = ""
            maze_navigation_service = bool(
                specialist_on_demand_active and specialist_on_demand_reason == "maze"
            )
            for candidate in candidates:
                # Maze directions are private VM experiments, not ordinary shared
                # room-service claims.  Two scouts may legitimately sample the same
                # direction from different private RNG histories, and rejecting a
                # direction merely because a teammate claimed it leaves that action
                # forever "untried" in this scout's ledger, causing backtrack/rejoin
                # churn.  Accept the probe locally; service_attempted then makes it
                # one-shot for this exact private state.
                maze_direction_probe = bool(
                    maze_navigation_service and candidate.casefold() in DIRECTIONS
                )
                if (
                    maze_direction_probe
                    or candidate.casefold() in repeat_solution_actions
                    or candidate.casefold() in repeat_boss_actions
                    or _claim_specialist_team_service_action(
                        name, room_id, source_semantic_signature, candidate
                    )
                ):
                    action = candidate
                    break
            if not action:
                graph.setdefault("analysis", {})["specialist_team_duplicate_actions_suppressed"] = int(
                    graph.setdefault("analysis", {}).get("specialist_team_duplicate_actions_suppressed") or 0
                ) + len(candidates)
                print(
                    f"[interactive_fiction] specialist local service complete story={graph.get('story_id')} "
                    f"name={name} room={room_id!r} reason='team_actions_already_serviced' canonical_commit=False",
                    flush=True,
                )
                _retarget_specialist(index, "team_actions_already_serviced")
                return
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(name)
                if slot is None:
                    return
                total_step = int(slot.get("total_steps") or 0) + 1
                slot["service_inflight"] = True
                slot["status"] = "servicing"
                attempted = list(slot.get("service_attempted") or ())
                key = (source_semantic_signature, action)
                if key not in attempted:
                    attempted.append(key)
                slot["service_attempted"] = attempted[-512:]
                forced = list(slot.get("forced_service_actions") or ())
                if action in forced:
                    forced.remove(action)
                    slot["forced_service_actions"] = forced
                visit_actions = list(slot.get("service_visit_actions") or ())
                visit_actions.append(action)
                slot["service_visit_actions"] = visit_actions[-32:]
            child_snapshot = _specialist_child_snapshot(name, total_step)
            specialist_turn = human_loop.command_started(str(state.get("id") or ""), action, agent=name)
            specialist_turn_id = str(specialist_turn.get("turn_id") or "")
            try:
                future = gameplay_probe_executor.submit(
                    _run_vm_command_when_unpaused, _probe_snapshot, runtime, snapshot_dir=snapshot_dir,
                    restore_snapshot=Path(restore_value), save_snapshot=child_snapshot,
                    action=action, source_signature=source_semantic_signature,
                    source_semantic_signature=source_semantic_signature,
                    # Repeated human-hint commands must retain hidden VM/RNG
                    # progression even when LOOK/inventory are unchanged.
                    eager_snapshot=bool(
                        action.casefold() in _story_solution_repeat_actions(state)
                        or action.casefold() in repeat_boss_actions
                        # Deterministic puzzle prerequisites (UNLOCK/OPEN, switch
                        # state, etc.) may mutate only hidden VM/world state. The
                        # next puzzle step must restore from that exact child, not
                        # from the pre-puzzle parent merely because LOOK/inventory
                        # happened to remain textually identical.
                        or action.casefold() in puzzle_owned_actions
                        # In unresolved maze geography, identical LOOK text does not
                        # prove that a movement command stayed in the same physical
                        # cell. Keep the private child so the scout can continue a
                        # bounded path search from that exact VM successor.
                        or (ambiguous_geography_move_state and action.casefold() in DIRECTIONS)
                    ),
                    speculative_only=False,
                )
            except BaseException as exc:
                if action.casefold() not in repeat_solution_actions:
                    _finish_specialist_team_service_action(
                        name, room_id, source_semantic_signature, action, keep_negative=False
                    )
                child_snapshot.unlink(missing_ok=True)
                with specialist_live_lock:
                    slot = specialist_expedition_slots.get(name)
                    if slot is not None:
                        slot["service_inflight"] = False
                        slot["service_remaining"] = max(0, int(slot.get("service_remaining") or 1) - 1)
                # Ctrl-C shuts the executor down before callbacks finish.  Do not
                # manufacture a gameplay blockage from that shutdown race.
                if "cannot schedule new futures after shutdown" in str(exc):
                    human_loop.command_completed(
                        str(state.get("id") or ""), action, "",
                        "My session stopped before that VM command could start.",
                        agent=name, turn_id=specialist_turn_id,
                    )
                    return
                human_loop.command_completed(
                    str(state.get("id") or ""), action, "",
                    f"My VM probe could not start: {type(exc).__name__}: {exc}",
                    agent=name, turn_id=specialist_turn_id,
                )
                print(
                    f"[interactive_fiction] specialist local service blocked story={graph.get('story_id')} "
                    f"name={name} room={room_id!r} action={action!r} "
                    f"reason={type(exc).__name__}: {exc} canonical_commit=False",
                    flush=True,
                )
                _launch_specialist_service_action(index)
                return

            # Purpose: Handle service done for this operation.
            def _service_done(done, *, worker_name=name, worker_action=action,
                              worker_turn_id=specialist_turn_id,
                              source_sig=source_semantic_signature, private_child=child_snapshot,
                              private_total_step=total_step, worker_room=room_id,
                              worker_room_name=room_name,
                              source_inventory_text=str(state.get("inventory_text") or ""),
                              worker_repeat_solution=action.casefold() in _story_solution_repeat_actions(state),
                              worker_repeat_boss=action.casefold() in repeat_boss_actions, idx=index):
                """Handle service done for this stage of the Interactive Fiction pipeline."""
                _wait_if_ui_paused()
                try:
                    probe = done.result()
                except BaseException as exc:
                    if not worker_repeat_solution and not worker_repeat_boss:
                        _finish_specialist_team_service_action(
                            worker_name, worker_room, source_sig, worker_action, keep_negative=False
                        )
                    private_child.unlink(missing_ok=True)
                    if (
                        not _expedition_is_current()
                        or "cannot schedule new futures after shutdown" in str(exc)
                    ):
                        human_loop.command_completed(
                            source_sig, worker_action, "",
                            "My private specialist expedition ended before I could integrate that VM result.",
                            agent=worker_name, turn_id=worker_turn_id,
                        )
                        return
                    with specialist_live_lock:
                        live_slot = specialist_expedition_slots.get(worker_name)
                        if live_slot is not None:
                            live_slot["service_inflight"] = False
                            live_slot["service_remaining"] = max(0, int(live_slot.get("service_remaining") or 1) - 1)
                    human_loop.command_completed(
                        source_sig, worker_action, "",
                        f"My VM probe failed: {type(exc).__name__}: {exc}",
                        agent=worker_name, turn_id=worker_turn_id,
                    )
                    print(
                        f"[interactive_fiction] specialist local service blocked story={graph.get('story_id')} "
                        f"name={worker_name} room={worker_room!r} action={worker_action!r} "
                        f"reason={type(exc).__name__}: {exc} canonical_commit=False",
                        flush=True,
                    )
                    _launch_specialist_service_action(idx)
                    return
                if not _expedition_is_current():
                    if not worker_repeat_solution and not worker_repeat_boss:
                        _finish_specialist_team_service_action(
                            worker_name, worker_room, source_sig, worker_action, keep_negative=False
                        )
                    private_child.unlink(missing_ok=True)
                    stale_raw = str(probe.get("raw_action_response") or probe.get("action_response") or "")
                    human_loop.command_completed(
                        source_sig, worker_action, stale_raw,
                        "I received the VM result, but my specialist expedition had already ended, so I did not integrate it.",
                        agent=worker_name, turn_id=worker_turn_id,
                    )
                    return

                snapshot_saved = bool(probe.get("snapshot_saved")) and private_child.is_file()
                parser_rejected = bool(probe.get("parser_rejected"))
                terminal = probe.get("terminal_status")
                new_signature = str(probe.get("signature") or "")
                with specialist_live_lock:
                    live_slot_now = specialist_expedition_slots.get(worker_name) or {}
                    live_puzzle_runtime = dict(live_slot_now.get("puzzle_runtime") or {})
                worker_puzzle_action = worker_action.casefold() in {
                    str(value).casefold()
                    for row in live_puzzle_runtime.values() if isinstance(row, dict) and bool(row.get("active"))
                    for value in (row.get("pending_actions") or [])
                }
                worker_ambiguous_geography_move = bool(
                    ambiguous_geography_move_state and worker_action.casefold() in DIRECTIONS
                )
                if (worker_repeat_solution or worker_repeat_boss or worker_puzzle_action or worker_ambiguous_geography_move) and snapshot_saved and new_signature == source_sig and not terminal:
                    hidden_kind = (
                        "specialist-boss-repeat" if worker_repeat_boss else
                        "specialist-human-hint-repeat" if worker_repeat_solution else
                        "specialist-puzzle-step" if worker_puzzle_action else
                        "specialist-ambiguous-geography-step"
                    )
                    hidden_basis = "|".join((
                        hidden_kind, worker_name, source_sig, worker_action.casefold(), str(private_total_step),
                    ))
                    new_signature = hashlib.sha256(hidden_basis.encode("utf-8")).hexdigest()[:16]
                    probe["signature"] = new_signature
                    if worker_puzzle_action:
                        graph.setdefault("analysis", {})["specialist_puzzle_hidden_state_advances"] = int(
                            graph.setdefault("analysis", {}).get("specialist_puzzle_hidden_state_advances") or 0
                        ) + 1
                changed = bool(snapshot_saved and new_signature and new_signature != source_sig and not terminal)
                if not worker_repeat_solution and not worker_repeat_boss and not worker_puzzle_action:
                    _finish_specialist_team_service_action(
                        worker_name, worker_room, source_sig, worker_action,
                        keep_negative=bool(not changed and not terminal),
                    )
                if not changed:
                    private_child.unlink(missing_ok=True)
                publish_service_success = False
                publish_service_runtime_edge = False
                publish_service_room = worker_room
                publish_service_to_room = worker_room
                publish_service_response = str(probe.get("action_response") or "").strip()
                with specialist_live_lock:
                    live_slot = specialist_expedition_slots.get(worker_name)
                    live_row = specialist_live.get(worker_name)
                    if live_slot is None:
                        private_child.unlink(missing_ok=True)
                        return
                    live_slot["service_inflight"] = False
                    live_slot["service_remaining"] = max(0, int(live_slot.get("service_remaining") or 1) - 1)
                    live_slot["total_steps"] = private_total_step
                    response = str(probe.get("action_response") or "").strip()
                    # Preserve the just-completed command/result for exactly one
                    # Puzzle advice pass on this resulting private state.  The
                    # signature is finalized below for hidden puzzle state changes;
                    # update it again after next_state is committed when necessary.
                    live_slot["puzzle_feedback_command"] = worker_action
                    live_slot["puzzle_feedback_response"] = response
                    live_slot["puzzle_feedback_signature"] = new_signature or source_sig
                    live_slot["puzzle_feedback_room_id"] = worker_room
                    action_head = worker_action.casefold().split(" ", 1)[0]
                    if action_head in {"turn", "switch", "light", "ignite", "use"}:
                        carried_lights = [
                            _normalized_object_name(str(row.get("name") or ""))
                            for row in _light_capability_profiles(graph)
                            if _normalized_object_name(str(row.get("name") or ""))
                            and any(
                                _name_matches(_normalized_object_name(str(row.get("name") or "")), item)
                                or _name_matches(item, _normalized_object_name(str(row.get("name") or "")))
                                for item in _inventory_names(probe)
                            )
                        ]
                        positive_light_response = bool(re.search(
                            r"(?:switch(?:ed)? .* on|turn(?:ed)? .* on|already on|light(?:ed)?|lit|begins? to glow|now shines?)",
                            response, flags=re.IGNORECASE,
                        ))
                        if carried_lights and (changed or positive_light_response):
                            live_slot["darkness_light_ready"] = carried_lights[0]
                    seen_service_signatures = list(live_slot.get("service_seen_signatures") or ())
                    repeat_counts = dict(live_slot.get("hint_repeat_counts") or {})
                    repeat_key = f"{source_sig}:{worker_action.casefold()}"
                    if worker_repeat_solution:
                        repeat_counts[repeat_key] = int(repeat_counts.get(repeat_key) or 0) + 1
                        live_slot["hint_repeat_counts"] = repeat_counts
                        graph.setdefault("analysis", {})["human_solution_repeat_attempts"] = int(
                            graph.setdefault("analysis", {}).get("human_solution_repeat_attempts") or 0
                        ) + 1
                    service_cycle = bool(
                        changed
                        and new_signature in seen_service_signatures
                        and not worker_repeat_solution
                        # Same-description maze traversal can legitimately revisit
                        # the same semantic signature after moving to a different
                        # physical cell.  Do not discard such movement solely on
                        # semantic identity; the bounded branch-depth guard below
                        # prevents unbounded private exploration.
                        and not worker_ambiguous_geography_move
                    )
                    if changed and not service_cycle:
                        seen_service_signatures.append(new_signature)
                        live_slot["service_seen_signatures"] = seen_service_signatures[-32:]
                        live_slot["service_no_progress_streak"] = 0
                    elif not changed:
                        if worker_repeat_solution:
                            live_slot["service_no_progress_streak"] = 0
                        else:
                            live_slot["service_no_progress_streak"] = int(
                                live_slot.get("service_no_progress_streak") or 0
                            ) + 1
                    if changed and not service_cycle:
                        probe_room = _static_room_for_probe(graph, probe) or {}
                        structural_next_room = str(probe_room.get("id") or probe.get("structural_room_id") or "")
                        source_candidates = tuple(
                            str(value) for value in (
                                live_slot.get("structural_room_candidates")
                                or state.get("structural_room_candidates")
                                or ()
                            ) if str(value)
                        )
                        next_candidates = (
                            (structural_next_room,) if structural_next_room else
                            _specialist_maze_candidate_successors(source_candidates, worker_action, probe)
                        )
                        if not structural_next_room and len(next_candidates) == 1:
                            structural_next_room = next_candidates[0]
                            probe["structural_room_id"] = structural_next_room
                        next_room = structural_next_room
                        next_room_name = str(
                            probe_room.get("matched_room_name") or probe_room.get("name")
                            or _room_label(str(probe.get("observation") or "")) or worker_room_name
                        )
                        if not structural_next_room and len(next_candidates) > 1:
                            next_room = _specialist_maze_belief_id(next_candidates)
                        elif (
                            not structural_next_room
                            and not next_candidates
                            and new_signature
                            and worker_action.casefold() in DIRECTIONS
                            and (
                                worker_room.startswith(("private-state:", "maze-belief:"))
                                or _specialist_ambiguous_geography_state(probe)
                            )
                        ):
                            # Last-resort identity when neither compiled location nor
                            # a finite structural belief can be recovered.
                            next_room = f"private-state:{new_signature}"
                        if not next_room:
                            next_room = worker_room
                        next_state = {
                            "id": f"specialist:{worker_name}:{new_signature}",
                            "signature": new_signature, "snapshot": str(private_child),
                            "observation": str(probe.get("observation") or ""),
                            "inventory_text": str(probe.get("inventory_text") or ""),
                            "structural_room_id": structural_next_room,
                            "private_room_id": next_room if next_room.startswith(("private-state:", "maze-belief:")) else "",
                            "structural_room_candidates": list(next_candidates),
                        }
                        old_private = str(live_slot.get("private_snapshot") or "")
                        live_slot["ifplayer"] = next_state
                        live_slot["private_snapshot"] = str(private_child)
                        live_slot["previous_room_id"] = worker_room if next_room != worker_room else str(live_slot.get("previous_room_id") or "")
                        live_slot["current_room_id"] = next_room
                        live_slot["current_room_name"] = next_room_name
                        live_slot["structural_room_candidates"] = list(next_candidates)
                        live_slot["puzzle_feedback_signature"] = new_signature
                        live_slot["puzzle_feedback_room_id"] = next_room
                        if next_room and next_room != worker_room:
                            live_slot["last_room_change_at"] = time.monotonic()
                            live_slot["last_room_change_id"] = next_room
                            live_slot["stall_watchdog_rejoin_requested"] = False
                        if (
                            specialist_on_demand_active
                            and specialist_on_demand_reason == "maze"
                            and worker_action.casefold() in DIRECTIONS
                            and new_signature
                        ):
                            frontier_states = [
                                dict(value) for value in (live_slot.get("maze_frontier_states") or ())
                                if isinstance(value, dict)
                            ]
                            known_signatures = {
                                str(value.get("signature") or "") for value in frontier_states
                            }
                            if new_signature not in known_signatures:
                                frontier_states.append(dict(next_state))
                            # Exact private saves are bounded infrastructure, not
                            # graph identity.  Keeping the most recent 128 states is
                            # ample for DFS while preventing unbounded save history.
                            live_slot["maze_frontier_states"] = frontier_states[-128:]
                        successes = list(live_slot.get("service_successes") or ())
                        successes.append((worker_room, worker_action, new_signature))
                        live_slot["service_successes"] = successes[-256:]
                        branch_action_count = int(live_slot.get("branch_action_count") or 0) + 1
                        live_slot["branch_action_count"] = branch_action_count
                        if branch_action_count <= 256:
                            branch_actions = list(live_slot.get("branch_actions") or ())
                            branch_actions.append(worker_action)
                            live_slot["branch_actions"] = branch_actions
                        else:
                            live_slot["branch_actions_overflow"] = True
                        publish_service_success = True
                        publish_service_to_room = next_room
                        # A local-service frontier probe that actually changes rooms
                        # is movement evidence, not merely a generic service success.
                        # Preserve it in the expedition-private routing table and in
                        # advisory evidence so siblings/Agatha can validate it later.
                        if (
                            worker_action.casefold() in DIRECTIONS
                            and next_room and next_room != worker_room
                        ):
                            darkness_key = (worker_room, worker_action.casefold())
                            specialist_shared_darkness_requirements.pop(darkness_key, None)
                            for sibling in specialist_expedition_slots.values():
                                if str(sibling.get("darkness_retry_action") or "").casefold() == worker_action.casefold():
                                    sibling.pop("darkness_retry_action", None)
                                    sibling.pop("darkness_light_ready", None)
                            runtime_edges = list(live_slot.get("runtime_edges") or ())
                            runtime_edge = (worker_room, next_room, worker_action.casefold())
                            if runtime_edge not in runtime_edges:
                                runtime_edges.append(runtime_edge)
                            live_slot["runtime_edges"] = runtime_edges[-512:]
                            publish_service_runtime_edge = True
                        # The evidence belongs to the room where the command was
                        # issued, even when that command itself moves the specialist.
                        publish_service_room = worker_room
                        if live_row is not None:
                            live_row["room_id"] = next_room
                            live_row["room_name"] = next_room_name
                        # Preserve the previous private snapshot until graph-
                        # lifetime cleanup; concurrent specialist callbacks may
                        # still be reading it.
                    live_slot["status"] = "servicing"
                    if live_row is not None:
                        live_row["status"] = "servicing"
                        live_row["service_remaining"] = int(live_slot["service_remaining"])
                        live_row["last_action"] = worker_action
                        live_row["last_response"] = response[-600:]
                        live_row["inventory_text"] = str(probe.get("inventory_text") or "")[-1200:]
                specialist_raw = str(probe.get("raw_action_response") or "")
                if not specialist_raw.strip():
                    raw_tail = str(probe.get("raw_tail") or "")
                    if raw_tail.strip():
                        specialist_raw = _raw_action_response_from_output(raw_tail, worker_action)
                if not specialist_raw.strip():
                    specialist_raw = str(probe.get("action_response") or "")
                specialist_evaluation = (
                    "I found a semantic state cycle and discarded that branch." if service_cycle else
                    "I found a useful semantic state change." if changed else
                    "That command reached a terminal state; I discarded the branch." if terminal else
                    "The parser rejected that command." if parser_rejected else
                    "The game answered, but I observed no semantic state change." if specialist_raw.strip() else
                    "I observed no interpreter response and no semantic state change."
                )
                human_loop.command_completed(
                    source_sig, worker_action, specialist_raw, specialist_evaluation,
                    agent=worker_name, turn_id=worker_turn_id,
                )
                _append_complete_transcript(
                    agent=worker_name, command=worker_action, response=specialist_raw,
                )
                if publish_service_success and not service_cycle:
                    _publish_specialist_evidence(
                        "service_success", worker_name, room_id=publish_service_room,
                        action=worker_action,
                        to_room=publish_service_to_room if publish_service_to_room != publish_service_room else "",
                        response=publish_service_response, signature=new_signature,
                        source_inventory_text=source_inventory_text,
                        resulting_inventory_text=str(probe.get("inventory_text") or ""),
                    )
                    if publish_service_runtime_edge:
                        _publish_specialist_evidence(
                            "runtime_edge", worker_name, room_id=publish_service_room,
                            action=worker_action.casefold(), to_room=publish_service_to_room,
                            signature=new_signature,
                        )
                outcome = (
                    "cycle_discarded" if service_cycle else "changed" if changed
                    else "terminal_discarded" if terminal
                    else "parser_rejected" if parser_rejected else "no_state_change"
                )
                with specialist_live_lock:
                    post_slot = specialist_expedition_slots.get(worker_name)
                    no_progress_streak = int(
                        (post_slot or {}).get("service_no_progress_streak") or 0
                    )
                print(
                    f"[interactive_fiction] specialist local service result story={graph.get('story_id')} "
                    f"name={worker_name} room={worker_room!r} action={worker_action!r} "
                    f"outcome={outcome} no_progress_streak={no_progress_streak} "
                    f"save={str(private_child)!r} canonical_commit=False",
                    flush=True,
                )
                if service_cycle:
                    private_child.unlink(missing_ok=True)
                    print(
                        f"[interactive_fiction] specialist local service complete story={graph.get('story_id')} "
                        f"name={worker_name} room={worker_room!r} "
                        f"reason='semantic_state_cycle' canonical_commit=False",
                        flush=True,
                    )
                    _retarget_specialist(idx, "local_service_cycle")
                    return
                if no_progress_streak >= 2:
                    human_loop.ask_question(
                        f"I tried the local puzzle actions I know in {worker_room_name or _learning_place_name(worker_room)} without making progress. Should I keep this area high priority?",
                        choices=[
                            {"key": "yes", "label": "Yes \u2014 keep working it", "value": "prioritize"},
                            {"key": "no", "label": "No \u2014 move on", "value": "deprioritize"},
                        ],
                        context={"kind": "specialist_service", "specialist": worker_name, "room_id": worker_room, "room": worker_room_name},
                        dedupe_key=f"specialist-service:{worker_name}:{worker_room}",
                        agent=worker_name,
                    )
                    print(
                        f"[interactive_fiction] specialist local service complete story={graph.get('story_id')} "
                        f"name={worker_name} room={worker_room!r} "
                        f"reason='no_progress_streak' streak={no_progress_streak} canonical_commit=False",
                        flush=True,
                    )
                    _retarget_specialist(idx, "local_service_no_progress")
                    return
                _launch_specialist_service_action(idx)

            future.add_done_callback(_service_done)

        # Purpose: Handle launch specialist step for this operation.
        def _launch_specialist_step(index: int, step_index: int) -> None:
            """Handle launch specialist step for this stage of the Interactive Fiction pipeline."""
            _wait_if_ui_paused()
            """Advance exactly one action on one specialist's private save lineage."""
            if index >= len(specialist_specs) or not _expedition_is_current():
                return
            name, _color = specialist_specs[index]
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(name)
                if slot is None or not bool(slot.get("deployed")):
                    return
                route = tuple(str(v).strip() for v in (slot.get("route") or ()) if str(v).strip())
                route_expected_rooms = tuple(
                    str(v).strip() for v in (slot.get("route_expected_rooms") or ()) if str(v).strip()
                )
                target = str(slot.get("target") or "")
                # Maze Help never owns a separate mission.  If Agatha's canonical
                # pathfinder has advanced to a new objective since this private
                # route was planned, stop before submitting another stale route
                # command.  Replanning happens below from this exact private save.
                current_maze_target = str(specialist_maze_help_target or "").strip() if (
                    specialist_on_demand_active and specialist_on_demand_reason == "maze"
                ) else ""
                maze_target_changed = bool(current_maze_target and target != current_maze_target)
                source_state = dict(slot.get("ifplayer") or {})
                source_room = str(slot.get("current_room_id") or "")
                expected_step = int(slot.get("route_step") or 0)
                if expected_step != step_index or bool(slot.get("step_inflight")):
                    return
                if maze_target_changed:
                    slot["target"] = current_maze_target
                    slot["mission_target"] = current_maze_target
                    slot["route"] = ()
                    slot["route_expected_rooms"] = ()
                    slot["route_step"] = 0
                    slot["route_running"] = False
                    slot["route_complete"] = False
                    slot["status"] = "replanning"
                    row = specialist_live.get(name)
                    if row is not None:
                        row["target"] = current_maze_target
                        row["mission_target"] = current_maze_target
                        row["route_step"] = 0
                        row["route_len"] = 0
                        row["route_complete"] = False
                        row["status"] = "replanning"
                elif step_index >= len(route):
                    slot["route_running"] = False
                    slot["route_complete"] = True
                    slot["status"] = "arrived"
                    row = specialist_live.get(name)
                    if row is not None:
                        row["route_complete"] = True
                        row["status"] = "arrived"
                    # Re-plan below, outside the lock.
                    source_state = {}
                else:
                    slot["step_inflight"] = True
                    slot["route_running"] = True
                    slot["status"] = "traveling"
                    row = specialist_live.get(name)
                    if row is not None:
                        row["status"] = "traveling"
            if maze_target_changed:
                print(
                    f"[interactive_fiction] specialist maze mission replan "
                    f"story={graph.get('story_id')} name={name} from_room={source_room!r} "
                    f"old_target={target!r} target={current_maze_target!r} canonical_commit=False",
                    flush=True,
                )
                _retarget_specialist(index, "maze_mission_target_changed")
                return
            if step_index >= len(route):
                _begin_specialist_local_service(index, "route_exhausted")
                return

            # Every parser-command lane must honor deterministic Puzzle ownership.
            # Specialist transit used to bypass this gate entirely, so a scout
            # could stand at a known lock and submit DOWN directly, get blocked,
            # and immediately retarget without ever giving Lock a turn.
            with specialist_live_lock:
                live_slot = specialist_expedition_slots.get(name) or {}
                specialist_puzzle_runtime = dict(live_slot.get("puzzle_runtime") or {})
            active_private_puzzles = tuple(
                puzzle_id for puzzle_id, row in specialist_puzzle_runtime.items()
                if isinstance(row, dict) and bool(row.get("active"))
            )
            source_inventory = tuple(_inventory_names(source_state))
            source_room_info = _static_room_for_probe(graph, source_state) or {}
            source_room_id = str(source_room_info.get("id") or source_state.get("structural_room_id") or "").strip()
            route_puzzle_advice = advise_puzzles(
                PuzzleRuntimeContext(
                    observation=str(source_state.get("observation") or ""),
                    current_room_id=source_room_id, inventory=source_inventory,
                    candidate_actions=(route[step_index],), facts=_puzzle_facts(source_state),
                    devices=puzzle_device_profiles, runtime_state=specialist_puzzle_runtime,
                ),
                active_puzzle_ids=active_private_puzzles,
            )
            route_puzzle_actions: list[str] = []
            if route_puzzle_advice:
                for advice in route_puzzle_advice:
                    row = dict(specialist_puzzle_runtime.get(advice.puzzle_id) or {})
                    row.setdefault("puzzle_id", advice.puzzle_id)
                    row.update(dict(advice.state_updates or {}))
                    row["active"] = bool(advice.keep_active and not advice.resolved)
                    row["resolved"] = bool(advice.resolved)
                    row["reason_code"] = str(advice.reason_code or "")
                    row["pending_actions"] = list(advice.actions)
                    row["reserved_devices"] = [
                        str(value).strip() for value in getattr(advice, "reserved_devices", ())
                        if str(value).strip()
                    ]
                    specialist_puzzle_runtime[advice.puzzle_id] = row
                    route_puzzle_actions.extend(str(value) for value in advice.actions if str(value).strip())
                with specialist_live_lock:
                    live_slot = specialist_expedition_slots.get(name)
                    if live_slot is not None:
                        live_slot["puzzle_runtime"] = specialist_puzzle_runtime
                        live_slot["active_puzzles"] = [
                            puzzle_id for puzzle_id, row in specialist_puzzle_runtime.items()
                            if isinstance(row, dict) and bool(row.get("active"))
                        ]
                        # Keep the transit ownership token while merely refreshing
                        # Puzzle state.  Clearing step_inflight here opened a race in
                        # which the scheduler could install the same dependency route
                        # again while this VM step was still being launched.  Release
                        # it only when Puzzle service actually intercepts the route.
                        if route_puzzle_actions:
                            live_slot["step_inflight"] = False
                            live_slot["route_running"] = False
                            live_slot["status"] = "puzzle_service"
                # Active lifecycle state is not automatically local parser
                # ownership.  During a missing-Device trip or return-to-boundary
                # trip, the Puzzle owns the objective while route execution owns
                # the parser.  Do not intercept that route merely because the
                # Puzzle module can describe its eventual deterministic actions.
                specialist_remote_handoff = _puzzle_has_remote_parser_handoff(
                    specialist_puzzle_runtime, source_state
                )
                if route_puzzle_actions and not specialist_remote_handoff:
                    graph.setdefault("analysis", {})["specialist_puzzle_transit_intercepts"] = int(
                        graph.setdefault("analysis", {}).get("specialist_puzzle_transit_intercepts") or 0
                    ) + 1
                    print(
                        f"[interactive_fiction] specialist puzzle transit intercepted story={graph.get('story_id')} "
                        f"name={name} room={source_room_id!r} planned_action={route[step_index]!r} "
                        f"puzzle_actions={route_puzzle_actions!r} canonical_commit=False",
                        flush=True,
                    )
                    _begin_specialist_local_service(index, "puzzle_transit_intercept")
                    return
                # A Puzzle can own the state without yet having a local command
                # (usually because a reserved Device must be fetched elsewhere).
                # Retarget through the generic dependency bridge instead of
                # throwing the blocked navigation command at the VM.
                if any(bool((row or {}).get("active")) for row in specialist_puzzle_runtime.values() if isinstance(row, dict)):
                    target_room, _reason, _device = _puzzle_navigation_target(specialist_puzzle_runtime, source_state)
                    if target_room and target_room != source_room_id:
                        # If this route already targets the Puzzle dependency, let
                        # the transit command execute.  Previously the ownership
                        # gate saw an active Puzzle with no local action, called
                        # _retarget_specialist(), installed the same dependency
                        # route, and immediately intercepted that route again from
                        # the same source state.  That produced an infinite
                        # retarget-without-transit loop at deterministic puzzles.
                        if target_room != target:
                            with specialist_live_lock:
                                live_slot = specialist_expedition_slots.get(name)
                                if live_slot is not None:
                                    # No VM command has been submitted yet, so the
                                    # current step token must be released before the
                                    # dependency planner replaces the route.  Keeping
                                    # it set makes _retarget_specialist correctly
                                    # refuse the replan and strands the Puzzle.
                                    live_slot["step_inflight"] = False
                                    live_slot["route_running"] = False
                                    live_slot["status"] = "replanning"
                            _retarget_specialist(index, "puzzle_dependency")
                            return
                        graph.setdefault("analysis", {})["specialist_puzzle_dependency_transits_allowed"] = int(
                            graph.setdefault("analysis", {}).get("specialist_puzzle_dependency_transits_allowed") or 0
                        ) + 1

            restore_value = str(source_state.get("snapshot") or "")
            if not restore_value:
                with specialist_live_lock:
                    slot = specialist_expedition_slots.get(name)
                    if slot is not None:
                        slot["step_inflight"] = False
                        slot["route_running"] = False
                        slot["status"] = "blocked"
                print(
                    f"[interactive_fiction] specialist route blocked story={graph.get('story_id')} "
                    f"name={name} step={step_index + 1}/{len(route)} reason='missing private restore save'",
                    flush=True,
                )
                return

            action = route[step_index]
            expected_room = (
                route_expected_rooms[step_index]
                if step_index < len(route_expected_rooms) else ""
            )
            with specialist_live_lock:
                live_slot = specialist_expedition_slots.get(name) or {}
                total_step = int(live_slot.get("total_steps") or 0) + 1
            child_snapshot = _specialist_child_snapshot(name, total_step)
            source_semantic_signature = (
                str(source_state.get("signature") or "").strip()
                if source_room.startswith("private-state:")
                else hashlib.sha256(
                    _semantic_state_signature_basis(
                        str(source_state.get("observation") or ""),
                        str(source_state.get("inventory_text") or ""),
                    ).encode("utf-8")
                ).hexdigest()[:16]
            )
            source_state_id = str(source_state.get("id") or source_state.get("signature") or source_semantic_signature)
            specialist_turn = human_loop.command_started(source_state_id, action, agent=name)
            specialist_turn_id = str(specialist_turn.get("turn_id") or "")
            try:
                future = gameplay_probe_executor.submit(
                    _probe_snapshot,
                    runtime,
                    snapshot_dir=snapshot_dir,
                    restore_snapshot=Path(restore_value),
                    save_snapshot=child_snapshot,
                    action=action,
                    source_signature=source_semantic_signature,
                    source_semantic_signature=source_semantic_signature,
                    eager_snapshot=True,
                    speculative_only=False,
                )
            except BaseException as exc:
                with specialist_live_lock:
                    slot = specialist_expedition_slots.get(name)
                    if slot is not None:
                        slot["step_inflight"] = False
                        slot["route_running"] = False
                        slot["status"] = "blocked"
                child_snapshot.unlink(missing_ok=True)
                # Executor shutdown after Ctrl-C is lifecycle completion, not a
                # blocked gameplay edge.  Do not feed it into specialist state
                # or print misleading route-failure noise.
                if "cannot schedule new futures after shutdown" in str(exc):
                    human_loop.command_completed(
                        source_state_id, action, "",
                        "My session stopped before that navigation VM command could start.",
                        agent=name, turn_id=specialist_turn_id,
                    )
                    return
                human_loop.command_completed(
                    source_state_id, action, "",
                    f"My navigation VM command could not start: {type(exc).__name__}: {exc}",
                    agent=name, turn_id=specialist_turn_id,
                )
                print(
                    f"[interactive_fiction] specialist route blocked story={graph.get('story_id')} "
                    f"name={name} step={step_index + 1}/{len(route)} action={action!r} "
                    f"reason={type(exc).__name__}: {exc}",
                    flush=True,
                )
                return

            # Purpose: Handle step done for this operation.
            def _step_done(done, *, idx=index, worker_name=name, worker_action=action,
                           worker_turn_id=specialist_turn_id,
                           worker_step=step_index, worker_route=route, worker_target=target,
                           expected_to_room=expected_room,
                           from_room=source_room, from_state_id=source_state_id,
                           private_child=child_snapshot, private_total_step=total_step):
                """Handle step done for this stage of the Interactive Fiction pipeline."""
                _wait_if_ui_paused()
                try:
                    probe = done.result()
                except BaseException as exc:
                    private_child.unlink(missing_ok=True)
                    if "cannot schedule new futures after shutdown" in str(exc):
                        human_loop.command_completed(
                            from_state_id, worker_action, "",
                            "My specialist session stopped before that navigation result could be integrated.",
                            agent=worker_name, turn_id=worker_turn_id,
                        )
                        return
                    human_loop.command_completed(
                        from_state_id, worker_action, "",
                        f"My navigation VM probe failed: {type(exc).__name__}: {exc}",
                        agent=worker_name, turn_id=worker_turn_id,
                    )
                    if _expedition_is_current():
                        with specialist_live_lock:
                            live_slot = specialist_expedition_slots.get(worker_name)
                            if live_slot is not None:
                                live_slot["step_inflight"] = False
                                live_slot["route_running"] = False
                                live_slot["status"] = "blocked"
                        print(
                            f"[interactive_fiction] specialist route blocked story={graph.get('story_id')} "
                            f"name={worker_name} step={worker_step + 1}/{len(worker_route)} "
                            f"action={worker_action!r} reason={type(exc).__name__}: {exc}",
                            flush=True,
                        )
                    return
                if not _expedition_is_current():
                    private_child.unlink(missing_ok=True)
                    stale_raw = str(probe.get("raw_action_response") or probe.get("action_response") or "")
                    human_loop.command_completed(
                        from_state_id, worker_action, stale_raw,
                        "I received the navigation result, but my specialist expedition had already ended, so I did not integrate it.",
                        agent=worker_name, turn_id=worker_turn_id,
                    )
                    return

                # Classify the interpreter response before resolving location.
                # Duplicate-title rooms (most notably mazes) cannot use the printed
                # room name as movement identity: a successful transition may print
                # exactly the same title/description as its source.  Specialists
                # therefore feed their private transition through the same Magic
                # Compass evidence layer used by Agatha before deciding whether the
                # route step moved.
                transit_raw = str(probe.get("raw_action_response") or "")
                if not transit_raw.strip():
                    raw_tail = str(probe.get("raw_tail") or "")
                    if raw_tail.strip():
                        transit_raw = _raw_action_response_from_output(raw_tail, worker_action)
                if not transit_raw.strip():
                    transit_raw = str(probe.get("action_response") or "")

                identity_source = dict(source_state)
                if (
                    not str(identity_source.get("structural_room_id") or "").strip()
                    and str(from_room).startswith("object:")
                ):
                    identity_source["structural_room_id"] = str(from_room)
                source_candidates = tuple(
                    str(value).strip() for value in (
                        identity_source.get("magic_compass_candidates")
                        or identity_source.get("structural_room_candidates")
                        or ()
                    ) if str(value).strip()
                )
                if source_candidates and not identity_source.get("magic_compass_candidates"):
                    identity_source["magic_compass_candidates"] = list(source_candidates)

                identity_target = dict(probe)
                resolved_compass_room, compass_belief = _magic_compass_observe_transition(
                    graph, identity_source, worker_action, identity_target, response=transit_raw
                )
                probe.update({
                    key: value for key, value in identity_target.items()
                    if key in {"structural_room_id", "magic_compass_candidates"}
                })
                probe_room = _static_room_for_probe(graph, identity_target) or {}
                room_id = str(
                    resolved_compass_room
                    or identity_target.get("structural_room_id")
                    or probe_room.get("id")
                    or ""
                ).strip()
                target_candidates = tuple(
                    str(value).strip() for value in (identity_target.get("magic_compass_candidates") or ())
                    if str(value).strip()
                )
                if not room_id and target_candidates:
                    room_id = _specialist_maze_belief_id(target_candidates) or (
                        f"maze-belief:{compass_belief}" if compass_belief else ""
                    )
                room_name = str(
                    probe_room.get("matched_room_name")
                    or probe_room.get("name")
                    or _room_label(str(probe.get("observation") or ""))
                )
                snapshot_saved = bool(probe.get("snapshot_saved")) and private_child.is_file()
                parser_rejected = bool(probe.get("parser_rejected"))
                probe_signature = str(probe.get("signature") or "").strip()
                if (
                    not room_id
                    and from_room.startswith("private-state:")
                    and worker_action.casefold() in DIRECTIONS
                    and snapshot_saved
                    and probe_signature
                ):
                    room_id = f"private-state:{probe_signature}"
                moved = bool(room_id and (not from_room or room_id != from_room))
                transit_evaluation = (
                    "The parser rejected that navigation command." if parser_rejected else
                    "I could not preserve a private child state for that route step." if not snapshot_saved else
                    f"I moved from {_learning_place_name(from_room)} to {room_name or _learning_place_name(room_id)}." if moved else
                    "The game answered, but this route step did not reach a different room."
                )
                human_loop.command_completed(
                    from_state_id, worker_action, transit_raw, transit_evaluation,
                    agent=worker_name, turn_id=worker_turn_id,
                )
                if parser_rejected or not snapshot_saved or not moved:
                    private_child.unlink(missing_ok=True)
                    reason = (
                        "parser_rejected" if parser_rejected else
                        "private_save_missing" if not snapshot_saved else
                        "no_room_progress"
                    )
                    darkness_blocked = bool(
                        re.search(r"(?:\bdarkness\b|pitch dark|can't see a thing|cannot see a thing)",
                                  str(transit_raw or ""), flags=re.IGNORECASE)
                    )
                    with specialist_live_lock:
                        live_slot = specialist_expedition_slots.get(worker_name)
                        live_row = specialist_live.get(worker_name)
                        if live_slot is not None:
                            live_slot["step_inflight"] = False
                            live_slot["route_running"] = False
                            live_slot["status"] = "blocked"
                            # Darkness is capability/state evidence, never permanent
                            # topology.  Poisoning this edge in blocked_edges strands a
                            # specialist even after it turns on a carried lamp.
                            if not darkness_blocked:
                                blocked = list(live_slot.get("blocked_edges") or ())
                                edge = (from_room, worker_action)
                                if edge not in blocked:
                                    blocked.append(edge)
                                live_slot["blocked_edges"] = blocked[-64:]
                            else:
                                darkness_key = (from_room, worker_action.casefold())
                                prior_darkness = specialist_shared_darkness_requirements.get(darkness_key)
                                specialist_shared_darkness_requirements[darkness_key] = {
                                    "source_room_id": from_room,
                                    "blocked_action": worker_action.casefold(),
                                    "learned_by": worker_name,
                                    "last_seen": time.monotonic(),
                                }
                                if prior_darkness is None:
                                    specialist_team_revision["darkness"] = int(specialist_team_revision.get("darkness") or 0) + 1
                                # Every sibling inherits the same capability debt.
                                # Do not give them a noun-specific command here; the
                                # shared recovery planner resolves whichever LIGHT
                                # provider and prerequisites are valid in each private
                                # VM state.
                                for sibling in specialist_expedition_slots.values():
                                    sibling["darkness_retry_action"] = worker_action.casefold()
                        if live_row is not None:
                            live_row["status"] = "blocked"
                    print(
                        f"[interactive_fiction] specialist route blocked story={graph.get('story_id')} "
                        f"name={worker_name} step={worker_step + 1}/{len(worker_route)} "
                        f"from_state={from_state_id!r} from_room={from_room!r} "
                        f"action={worker_action!r} to_room={room_id!r} reason={reason}",
                        flush=True,
                    )
                    if darkness_blocked:
                        print(
                            f"[interactive_fiction] specialist darkness capability shared story={graph.get('story_id')} "
                            f"name={worker_name} room={from_room!r} blocked_action={worker_action!r} "
                            f"capability='light' canonical_commit=False",
                            flush=True,
                        )
                        _retarget_specialist(idx, "shared_darkness_recovery")
                        return

                    # Every blocked geographic observation is Puzzle evidence
                    # before it is retarget evidence.  Preserve the exact command
                    # and refusal on the private branch and let local Puzzle
                    # service classify/own any deterministic boundary.  If no
                    # Puzzle applies, bounded local service naturally falls back
                    # to retargeting; this keeps pathfinding from discarding a
                    # newly discovered deterministic blocker.
                    with specialist_live_lock:
                        live_slot = specialist_expedition_slots.get(worker_name)
                        if live_slot is not None:
                            live_slot["puzzle_feedback_command"] = worker_action
                            live_slot["puzzle_feedback_response"] = str(transit_raw or "").strip()
                            live_slot["puzzle_feedback_signature"] = str(source_state.get("signature") or source_semantic_signature)
                            live_slot["puzzle_feedback_room_id"] = from_room
                            live_slot["step_inflight"] = False
                            live_slot["route_running"] = False
                            live_slot["status"] = "servicing"
                    if _begin_specialist_local_service(idx, "blocked_route_puzzle_classification"):
                        return
                    _retarget_specialist(idx, f"blocked:{reason}")
                    return

                next_semantic_signature = str(probe.get("signature") or "")
                next_state = {
                    "id": f"specialist:{worker_name}:{next_semantic_signature}",
                    "signature": next_semantic_signature,
                    "snapshot": str(private_child),
                    "observation": str(probe.get("observation") or ""),
                    "inventory_text": str(probe.get("inventory_text") or ""),
                    "structural_room_id": room_id if str(room_id).startswith("object:") else "",
                }
                if target_candidates:
                    next_state["magic_compass_candidates"] = list(target_candidates)
                    next_state["structural_room_candidates"] = list(target_candidates)
                    if not str(room_id).startswith("object:"):
                        next_state["private_room_id"] = room_id
                topology_diverged = bool(expected_to_room and room_id != expected_to_room)
                with specialist_live_lock:
                    live_slot = specialist_expedition_slots.get(worker_name)
                    live_row = specialist_live.get(worker_name)
                    if live_slot is None:
                        private_child.unlink(missing_ok=True)
                        return
                    old_private = str(live_slot.get("private_snapshot") or "")
                    # Puzzle commands are obligations of the exact VM state/room
                    # where they were advised.  Crossing a room boundary invalidates
                    # those pending parser commands while preserving the lifecycle
                    # and reserved Devices themselves.  Advice in the destination
                    # state will regenerate whatever is valid there.
                    private_puzzles = dict(live_slot.get("puzzle_runtime") or {})
                    for puzzle_id, puzzle_row in private_puzzles.items():
                        if isinstance(puzzle_row, dict):
                            puzzle_row = dict(puzzle_row)
                            # A deterministic boundary Puzzle is complete when the
                            # exact movement it previously blocked now succeeds from
                            # its recorded boundary room into a different room.
                            # Specialist transit does not pass through Agatha's
                            # canonical Puzzle-feedback lane, so without this commit
                            # the stale private Lock lifecycle follows the scout to
                            # the far side and starts intercepting unrelated exits.
                            boundary_room_id = str(puzzle_row.get("boundary_room_id") or "").strip()
                            blocked_action = str(puzzle_row.get("blocked_action") or "").strip().casefold()
                            if (
                                bool(puzzle_row.get("active"))
                                and boundary_room_id and boundary_room_id == from_room
                                and blocked_action and blocked_action == worker_action.casefold()
                                and room_id and room_id != from_room
                            ):
                                puzzle_row["active"] = False
                                puzzle_row["resolved"] = True
                                puzzle_row["reason_code"] = "blocked_traversal_succeeded"
                                puzzle_row["reserved_devices"] = []
                            puzzle_row["pending_actions"] = []
                            private_puzzles[puzzle_id] = puzzle_row
                    live_slot["puzzle_runtime"] = private_puzzles
                    live_slot["puzzle_feedback_command"] = ""
                    live_slot["puzzle_feedback_response"] = ""
                    live_slot["puzzle_feedback_signature"] = ""
                    live_slot["puzzle_feedback_room_id"] = ""
                    live_slot["ifplayer"] = next_state
                    live_slot["private_snapshot"] = str(private_child)
                    live_slot["previous_room_id"] = from_room
                    live_slot["current_room_id"] = room_id
                    live_slot["current_room_name"] = room_name
                    if room_id and room_id != from_room:
                        live_slot["last_room_change_at"] = time.monotonic()
                        live_slot["last_room_change_id"] = room_id
                        live_slot["stall_watchdog_rejoin_requested"] = False
                    live_slot["route_step"] = worker_step + 1
                    live_slot["total_steps"] = private_total_step
                    branch_action_count = int(live_slot.get("branch_action_count") or 0) + 1
                    live_slot["branch_action_count"] = branch_action_count
                    if branch_action_count <= 256:
                        branch_actions = list(live_slot.get("branch_actions") or ())
                        branch_actions.append(worker_action)
                        live_slot["branch_actions"] = branch_actions
                    else:
                        live_slot["branch_actions_overflow"] = True
                    live_slot["step_inflight"] = False
                    live_slot["left_entry"] = True
                    visited_rooms = list(live_slot.get("visited_rooms") or ())
                    if room_id and room_id not in visited_rooms:
                        visited_rooms.append(room_id)
                    live_slot["visited_rooms"] = visited_rooms[-256:]
                    runtime_edges = list(live_slot.get("runtime_edges") or ())
                    runtime_edge = (from_room, room_id, worker_action)
                    if from_room and room_id and worker_action and runtime_edge not in runtime_edges:
                        runtime_edges.append(runtime_edge)
                    live_slot["runtime_edges"] = runtime_edges[-128:]
                    if topology_diverged:
                        disproved_edges = list(live_slot.get("disproved_edges") or ())
                        disproved_edge = (from_room, expected_to_room, worker_action)
                        if from_room and expected_to_room and worker_action and disproved_edge not in disproved_edges:
                            disproved_edges.append(disproved_edge)
                        live_slot["disproved_edges"] = disproved_edges[-128:]
                        live_slot["route_running"] = False
                        live_slot["route_complete"] = False
                        live_slot["status"] = "replanning"
                    else:
                        live_slot["status"] = "traveling" if worker_step + 1 < len(worker_route) else "arrived"
                    if live_row is not None:
                        live_row["room_id"] = room_id
                        live_row["room_name"] = room_name
                        live_row["left_entry"] = True
                        live_row["route_step"] = worker_step + 1
                        live_row["status"] = live_slot["status"]
                    # Keep the previous private head for the graph lifetime.
                    # A sibling callback/service task may still be restoring that
                    # exact immutable save even though this successor is already
                    # published. Immediate unlinking creates a race with no solver
                    # benefit; private branch saves are bounded by the run itself.

                print(
                    f"[interactive_fiction] specialist transit story={graph.get('story_id')} "
                    f"name={worker_name} step={worker_step + 1}/{len(worker_route)} "
                    f"from_state={from_state_id!r} from_room={from_room!r} "
                    f"action={worker_action!r} to_state={next_state['id']!r} "
                    f"to_room={room_id!r} save={str(private_child)!r} canonical_commit=False",
                    flush=True,
                )
                _append_complete_transcript(
                    agent=worker_name, command=worker_action,
                    response=str(probe.get("raw_action_response") or probe.get("action_response") or probe.get("observation") or ""),
                )
                _publish_specialist_evidence(
                    "runtime_edge", worker_name, room_id=from_room, action=worker_action,
                    to_room=room_id, signature=next_semantic_signature,
                )

                if topology_diverged:
                    print(
                        f"[interactive_fiction] specialist topology corrected story={graph.get('story_id')} "
                        f"name={worker_name} from_room={from_room!r} action={worker_action!r} "
                        f"expected_room={expected_to_room!r} actual_room={room_id!r} "
                        f"canonical_commit=False",
                        flush=True,
                    )
                    _retarget_specialist(idx, "runtime_topology_divergence")
                    return

                # Staged launch remains useful for readable UI motion, but a late
                # Holmes/Watson assignment can also be filled by later scheduler
                # passes if worker advice was not ready when Perot departed.
                if worker_step == 0:
                    _deploy_specialist(idx + 1)

                if worker_step + 1 >= len(worker_route):
                    with specialist_live_lock:
                        live_slot = specialist_expedition_slots.get(worker_name)
                        live_row = specialist_live.get(worker_name)
                        if live_slot is not None:
                            live_slot["route_running"] = False
                            live_slot["route_complete"] = True
                            visited_targets = list(live_slot.get("visited_targets") or ())
                            if worker_target and worker_target not in visited_targets:
                                visited_targets.append(worker_target)
                            live_slot["visited_targets"] = visited_targets[-256:]
                        if live_row is not None:
                            live_row["route_complete"] = True
                    with pathfinder_lock:
                        arrival_planner_snapshot = dict(pathfinder_snapshot)
                    _mark_specialist_target_serviced(
                        worker_name, worker_target or room_id, arrival_planner_snapshot
                    )
                    print(
                        f"[interactive_fiction] specialist arrived story={graph.get('story_id')} "
                        f"name={worker_name} target={worker_target!r} room={room_id!r} "
                        f"steps={len(worker_route)} canonical_commit=False",
                        flush=True,
                    )
                    # If this private timeline is now substantially beyond Agatha's
                    # canonical territory, stop extending it for one scheduler
                    # boundary.  That gives the authoritative lane a race-free
                    # chance to validate/promote the branch before the specialist
                    # deletes its current private source while racing farther ahead.
                    canonical_observed_now = set(_observed_static_room_ids(graph))
                    with specialist_live_lock:
                        promotion_slot = specialist_expedition_slots.get(worker_name)
                        promotion_row = specialist_live.get(worker_name)
                        specialist_unseen = sorted({
                            str(value) for value in ((promotion_slot or {}).get("visited_rooms") or ())
                            if str(value) and str(value) not in canonical_observed_now
                        })
                        if promotion_slot is not None and len(specialist_unseen) >= 3:
                            promotion_slot["status"] = "promotion_candidate"
                            promotion_slot["route_running"] = False
                            if promotion_row is not None:
                                promotion_row["status"] = "promotion_candidate"
                    if len(specialist_unseen) >= 3:
                        print(
                            f"[interactive_fiction] specialist branch offered for Agatha promotion "
                            f"story={graph.get('story_id')} name={worker_name} "
                            f"new_rooms={len(specialist_unseen)} commands={int((promotion_slot or {}).get('branch_action_count') or 0)} "
                            f"canonical_commit=False",
                            flush=True,
                        )
                        return
                    _begin_specialist_local_service(idx, "arrival")
                    return
                _launch_specialist_step(idx, worker_step + 1)

            future.add_done_callback(_step_done)

        # Worker advice arrives asynchronously. Fill whichever named slots are
        # still missing on *every* scheduler pass; the old code stopped looking as
        # soon as Perot existed, permanently preventing Holmes/Watson from joining.
        selected_by_index: dict[int, dict[str, Any]] = {}
        missing_indices = [
            index for index, (name, _color) in enumerate(specialist_specs)
            if name not in assigned_names
        ]
        if missing_indices:
            with pathfinder_lock:
                generation_now = int(pathfinder_snapshot.get("generation") or 0)
                worker_rows = [dict(value) for value in pathfinder_worker_advice.values()]
            candidates: list[dict[str, Any]] = []
            for worker_advice in worker_rows:
                if int(worker_advice.get("generation") or -1) != generation_now:
                    continue
                if int(worker_advice.get("material_generation") or -1) != int(material_progress_generation):
                    continue
                action = str(worker_advice.get("navigation_action") or "").strip()
                if not action or str(worker_advice.get("live_signature") or "") != anchor_sig:
                    continue
                if _pathfinder_transit_suppressed(anchor_sig, action):
                    continue
                candidates.append(worker_advice)
            candidates.sort(key=lambda a: (
                str(a.get("worker_kind") or "") == "geography",
                len(a.get("navigation_route") or ()),
                str(a.get("worker_kind") or ""),
            ))

            with specialist_live_lock:
                used_kinds = {str(slot.get("kind") or "") for slot in specialist_expedition_slots.values()}
                used_first_actions = {
                    str((tuple(slot.get("route") or ()) or ("",))[0])
                    for slot in specialist_expedition_slots.values()
                }
                used_targets = {str(slot.get("target") or "") for slot in specialist_expedition_slots.values()}
            remaining = list(candidates)
            for index in missing_indices:
                if not remaining:
                    break
                preferred = next((
                    advice for advice in remaining
                    if str(advice.get("worker_kind") or "") not in used_kinds
                    and str(advice.get("navigation_action") or "") not in used_first_actions
                    and str(advice.get("navigation_target") or "") not in used_targets
                ), None)
                advice = preferred or remaining[0]
                selected_by_index[index] = advice
                remaining.remove(advice)
                used_kinds.add(str(advice.get("worker_kind") or ""))
                used_first_actions.add(str(advice.get("navigation_action") or ""))
                used_targets.add(str(advice.get("navigation_target") or ""))

        # Purpose: Handle deploy specialist for this operation.
        def _deploy_specialist(index: int) -> None:
            """Handle deploy specialist for this stage of the Interactive Fiction pipeline."""
            if index >= len(specialist_specs) or not _expedition_is_current():
                return
            # Exact-anchor worker advice is an optimization, not a liveness
            # prerequisite.  Resume recovery can legitimately publish useful
            # worker advice for recovered live states before any row happens to
            # match the material anchor signature.  v405 therefore produced no
            # specialist roster at all on such resumes.  The named explorers
            # already have an authoritative Agatha save to fork from, so create
            # every missing private branch regardless and let the specialist's
            # own planner choose a route when direct worker advice is absent.
            advice = selected_by_index.get(index) or {}
            name, color = specialist_specs[index]
            if _specialist_is_paused(name):
                with specialist_live_lock:
                    row = specialist_live.get(name)
                    if row is not None:
                        row["status"] = "paused"
                return
            fallback_kinds = ("device", "object", "geography")
            kind = str(advice.get("worker_kind") or fallback_kinds[index])
            target = str(advice.get("navigation_target") or "")
            route = tuple(str(v).strip() for v in (advice.get("navigation_route") or ()) if str(v).strip())
            mission_target = ""
            if specialist_on_demand_active and specialist_on_demand_reason in {"maze", "stall"}:
                # All Help specialists inherit Agatha's exact mission. Do not
                # replace it with a generic exploration chore and do not blank the
                # target. A route may be unavailable at deployment time; the
                # retarget loop then probes only enough private frontier to make a
                # route to this same objective possible.
                if specialist_on_demand_reason == "maze":
                    mission_target = str(specialist_maze_help_target or "").strip()
                else:
                    mission_target = str(specialist_help_target or "").strip()
                kind = "geography"
                target = mission_target
                route = ()
            private_anchor_state, private_fork_snapshot = _specialist_fork_state(name, anchor_state)
            if not private_fork_snapshot:
                return
            anchor_structural_candidates = tuple(
                [str(private_anchor_state.get("structural_room_id") or "").strip()]
                if str(private_anchor_state.get("structural_room_id") or "").strip()
                else _specialist_maze_structural_candidates(private_anchor_state)
            ) if (specialist_on_demand_active and specialist_on_demand_reason == "maze") else ()
            if anchor_structural_candidates:
                private_anchor_state["structural_room_candidates"] = list(anchor_structural_candidates)
            slot_anchor_room = anchor_room
            if (
                len(anchor_structural_candidates) > 1
                and not str(private_anchor_state.get("structural_room_id") or "").strip()
            ):
                slot_anchor_room = _specialist_maze_belief_id(anchor_structural_candidates) or anchor_room
                private_anchor_state["private_room_id"] = slot_anchor_room
            with specialist_live_lock:
                if name in specialist_expedition_slots and bool(specialist_expedition_slots[name].get("deployed")):
                    return
                specialist_expedition_slots[name] = {
                    "name": name, "kind": kind, "target": target, "mission_target": mission_target, "route": route,
                    "deployed": True, "left_entry": False, "route_complete": False,
                    "route_running": bool(route), "route_step": 0, "step_inflight": False,
                    "route_cycle": 0, "total_steps": 0,
                    "ifplayer": dict(private_anchor_state), "private_snapshot": private_fork_snapshot,
                    "current_room_id": slot_anchor_room, "current_room_name": anchor_room_name,
                    "structural_room_candidates": list(anchor_structural_candidates),
                    "visited_rooms": [slot_anchor_room] if slot_anchor_room else [],
                    "visited_targets": [], "blocked_edges": [],
                    "runtime_edges": [], "disproved_edges": [],
                    "route_expected_rooms": (),
                    "service_inflight": False, "service_remaining": 0,
                    "service_attempted": [], "service_successes": [],
                    "branch_actions": [], "branch_action_count": 0, "branch_actions_overflow": False,
                    # DFS frontier of exact private Maze states.  Presentation still
                    # uses finite maze-belief ids; these saves exist only so a scout
                    # can backtrack to a genuinely unexpanded cell instead of
                    # restarting the same entry directions forever.
                    "maze_frontier_states": [dict(private_anchor_state)] if (
                        specialist_on_demand_active and specialist_on_demand_reason == "maze"
                    ) else [],
                    "fork_agatha_signature": str(anchor_sig),
                    "fork_snapshot": private_fork_snapshot,
                    "status": "traveling" if route else "waiting",
                    "last_room_change_at": time.monotonic(),
                    "last_room_change_id": slot_anchor_room,
                    "stall_watchdog_rejoin_requested": False,
                    "frontier_wait_material_generation": -1,
                    "frontier_wait_pathfinder_generation": -1,
                    "frontier_wait_replans": 0,
                    "agatha_material_generation": int(material_progress_generation),
                    "puzzle_runtime": {
                        str(pid): dict(value) for pid, value in puzzle_runtime.items()
                        if isinstance(value, dict)
                    },
                    "active_puzzles": [
                        str(pid) for pid, value in puzzle_runtime.items()
                        if isinstance(value, dict) and bool(value.get("active"))
                    ],
                    "boss_runtime": {
                        str(bid): dict(value) for bid, value in boss_runtime.items()
                        if isinstance(value, dict)
                    },
                }
                specialist_live[name] = {
                    "name": name, "color": color, "kind": kind, "deployed": True,
                    "room_id": slot_anchor_room, "room_name": anchor_room_name,
                    "target": target, "mission_target": mission_target, "generation": int(material_progress_generation),
                    "material_generation": int(material_progress_generation),
                    "left_entry": False, "route_step": 0, "route_len": len(route),
                    "status": "traveling" if route else "waiting",
                }
            print(
                f"[interactive_fiction] specialist deployed story={graph.get('story_id')} "
                f"name={name} kind={kind} target={target!r} route_len={len(route)} "
                f"anchor_state={str(anchor_state.get('id') or anchor_sig)!r} "
                f"anchor_room={slot_anchor_room!r} material_generation={material_progress_generation} "
                f"canonical_commit=False",
                flush=True,
            )
            if route:
                warmed_actions.add(route[0])
                _launch_specialist_step(index, 0)
            else:
                _retarget_specialist(index, "deployment_planner")

        if missing_indices:
            print(
                f"[interactive_fiction] specialist expedition roster story={graph.get('story_id')} "
                f"material_generation={material_progress_generation} anchor={anchor_sig[:16]} "
                f"assigned={len(assigned_names)} adding={len(missing_indices)} "
                f"direct_advice={len(selected_by_index)} "
                f"total_after={len(assigned_names) + len(missing_indices)}",
                flush=True,
            )
            # The roster itself is deterministic and must not depend on async
            # worker timing.  Deploy every missing named specialist now.  Rows
            # with exact-anchor advice can start immediately; the others plan
            # from their private fork of the same Agatha material save.
            for missing_index in missing_indices:
                _deploy_specialist(missing_index)
        elif assigned_names:
            # A scheduler pass over an already-live roster is not an expedition
            # reuse.  Older builds incremented ``specialist_expedition_reuses``
            # here on every heartbeat, producing huge numbers that looked like
            # duplicate exploration even when no target/action was repeated.
            graph.setdefault("analysis", {})["specialist_scheduler_roster_reuse_passes"] = int(
                graph.setdefault("analysis", {}).get("specialist_scheduler_roster_reuse_passes") or 0
            ) + 1

        # Agatha periodically checks that each scout is actually extending the map.
        # A specialist can remain busy forever in parser/service loops without ever
        # reaching one of the explicit "stuck" states below, so status alone is not
        # a sufficient liveness signal.  Spatial progress is the signal: after ten
        # seconds in the same room, request retirement of that private branch.  Never
        # mutate a branch while a VM command is in flight; the request stays latched
        # until the ordinary scheduler reaches a safe quiescent point.
        watchdog_now = time.monotonic()
        for index, (name, _color) in enumerate(specialist_specs):
            should_rejoin = False
            watchdog_age = 0.0
            watchdog_room = ""
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(name)
                if not slot or not slot.get("deployed") or _specialist_is_paused(name):
                    continue
                watchdog_room = str(slot.get("current_room_id") or "")
                last_room = str(slot.get("last_room_change_id") or watchdog_room)
                last_change = float(slot.get("last_room_change_at") or 0.0)
                if not last_change or last_room != watchdog_room:
                    slot["last_room_change_at"] = watchdog_now
                    slot["last_room_change_id"] = watchdog_room
                    slot["stall_watchdog_rejoin_requested"] = False
                    continue
                watchdog_age = max(0.0, watchdog_now - last_change)
                if watchdog_age >= specialist_stall_watchdog_seconds:
                    slot["stall_watchdog_rejoin_requested"] = True
                requested = bool(slot.get("stall_watchdog_rejoin_requested"))
                busy = bool(
                    slot.get("step_inflight") or slot.get("service_inflight")
                    or slot.get("route_running")
                )
                # A validated branch promotion owns the private save while replay is
                # being considered; do not tear it out from under that transaction.
                promotion_owned = str(slot.get("status") or "") in {
                    "promotion_candidate", "promotion_replaying", "promoting"
                }
                # A private branch that has not changed physical/belief location
                # for the watchdog interval is exhausted regardless of why Help was
                # deployed.  Maze Help is additive assistance, not a special ownership
                # mode that can pin a scout forever.  Once its current command is
                # quiescent, discard that branch and re-fork from Agatha just like any
                # other stalled specialist.
                should_rejoin = requested and not busy and not promotion_owned
            if should_rejoin:
                graph.setdefault("analysis", {})["specialist_stall_watchdog_rejoins"] = int(
                    graph.setdefault("analysis", {}).get("specialist_stall_watchdog_rejoins") or 0
                ) + 1
                print(
                    f"[interactive_fiction] Agatha specialist watchdog rejoin story={graph.get('story_id')} "
                    f"name={name} room={watchdog_room!r} stationary_s={watchdog_age:.1f} "
                    f"canonical_commit=False",
                    flush=True,
                )
                _rejoin_and_redeploy_specialist(index, "agatha_stationary_watchdog")

        # Re-plan active private branches locally while they still have work.  Old
        # persisted ``frontier_waiting`` rows from earlier builds are allowed one
        # evidence-driven recheck; if still exhausted, _retarget_specialist retires
        # them and rejoins Agatha through the same branch-discard path.
        for index, (name, _color) in enumerate(specialist_specs):
            with pathfinder_lock:
                planner_generation_now = int(pathfinder_snapshot.get("generation") or 0)
            with specialist_live_lock:
                slot = specialist_expedition_slots.get(name)
                status = str((slot or {}).get("status") or "")
                stopped = bool(
                    slot and slot.get("deployed") and not slot.get("step_inflight")
                    and not slot.get("service_inflight") and not slot.get("route_running")
                    and (status in {"waiting", "blocked", "arrived", "rejoined"}
                         or (status == "paused" and not _specialist_is_paused(name)))
                )
                # ``frontier_waiting`` is legacy persisted state from the old
                # frontier-residency policy.  It now means the private branch is
                # exhausted, so wake it immediately and let retarget retire/rejoin it.
                frontier_recheck = bool(
                    slot and status == "frontier_waiting"
                    and not slot.get("step_inflight") and not slot.get("service_inflight")
                    and not slot.get("route_running")
                )
                # A Maze Help scout that has exhausted the preserved entry should
                # not be re-planned every scheduler tick.  Wake it only when a
                # teammate publishes genuinely new maze knowledge; ordinary Agatha
                # material progress is intentionally irrelevant because the scout's
                # private VM is still rooted at the same maze-entry snapshot.
                # Exhausted Maze branches cross a hard scheduler boundary before
                # rejoining the preserved maze entry.  This prevents synchronous
                # park -> rejoin -> local-service -> park recursion while keeping
                # the exact same branch-retirement semantics.
                maze_backtrack_pending = bool(
                    slot and status == "maze_backtrack_pending"
                    and specialist_on_demand_active
                    and specialist_on_demand_reason == "maze"
                    and not slot.get("step_inflight")
                    and not slot.get("service_inflight")
                    and not slot.get("route_running")
                )
                maze_backtrack_reason = str((slot or {}).get("maze_backtrack_reason") or "maze_branch_exhausted")
                maze_frontier_recheck = False
                if slot and status == "maze_frontier_waiting":
                    wait_knowledge = int(slot.get("maze_wait_knowledge_generation") or 0)
                    current_knowledge = int(
                        (graph.get("analysis") or {}).get("specialist_knowledge_generation") or 0
                    )
                    maze_frontier_recheck = bool(
                        specialist_on_demand_active
                        and specialist_on_demand_reason == "maze"
                        and current_knowledge > wait_knowledge
                        and not slot.get("step_inflight")
                        and not slot.get("service_inflight")
                        and not slot.get("route_running")
                    )
                    if maze_frontier_recheck:
                        slot["status"] = "waiting"
                        live_row = specialist_live.get(name)
                        if live_row is not None:
                            live_row["status"] = "waiting"
                        graph.setdefault("analysis", {})["specialist_maze_frontier_probe_wakeups"] = int(
                            graph.setdefault("analysis", {}).get("specialist_maze_frontier_probe_wakeups") or 0
                        ) + 1
                ifplayer = dict((slot or {}).get("ifplayer") or {})
                private_snapshot = str(ifplayer.get("snapshot") or (slot or {}).get("private_snapshot") or "")
            if maze_backtrack_pending:
                _rejoin_and_redeploy_specialist(index, maze_backtrack_reason)
                continue
            if stopped or frontier_recheck or maze_frontier_recheck:
                if not private_snapshot or not Path(private_snapshot).is_file():
                    _rejoin_and_redeploy_specialist(index, "scheduler_missing_private_state")
                else:
                    replan_reason = (
                        "maze_frontier_evidence_changed" if maze_frontier_recheck else
                        ("scheduler_local_replan" if stopped else "frontier_evidence_changed")
                    )
                    _retarget_specialist(index, replan_reason)

        if warmed_actions:
            graph.setdefault("analysis", {})["specialized_worker_race_probes"] = int(
                graph.setdefault("analysis", {}).get("specialized_worker_race_probes") or 0
            ) + len(warmed_actions)
            print(
                f"[interactive_fiction] specialized worker race story={graph.get('story_id')} "
                f"anchor={anchor_sig[:16]} probes={sorted(warmed_actions)!r}",
                flush=True,
            )


    # Purpose: Restart ordinary work from the one authoritative material checkpoint.
    def _reseed_from_material_anchor_goals(reason: str) -> bool:
        """Restart ordinary work from the one authoritative material checkpoint.

        Frontier exhaustion is not a reason to promote historical VM saves. The
        canonical graph is our memory of what still deserves attention; the
        material checkpoint is the VM execution root. Re-publish those goals, let
        the pathfinder choose a reachable destination, and queue only that anchor.
        """
        nonlocal resume_pending_active_sig, resume_pending_active_fallback, material_anchor_signature, material_goal_frontier_force_sig, pathfinder_retry_nonce, specialist_expedition_key
        nonlocal pathfinder_expedition_kind, pathfinder_expedition_target, pathfinder_expedition_route, pathfinder_expedition_source_sig
        nonlocal continuous_motion_force_sig, continuous_motion_force_action, continuous_motion_force_kind, continuous_motion_force_target, continuous_motion_force_route
        nonlocal canonical_agatha_signature

        anchor_sig = str(material_anchor_signature or "")
        anchor_state = state_by_sig.get(anchor_sig)

        # The material anchor must always be executable.  If metadata from an
        # older checkpoint names a state that resume compaction no longer has in
        # the active in-memory scheduler, adopt the current live state (or the
        # remaining active state) as the new material root.  This is not a disk
        # recovery/promotion path: we only select among already-live states.
        if not anchor_state:
            current_node = str(session.get("current_node") or "")
            current_sig = current_node.split(":", 1)[1] if current_node.startswith("state:") else ""
            candidate_sig = current_sig if current_sig in state_by_sig else ""
            if not candidate_sig:
                candidate_sig = str(active_state_sig or resume_pending_active_sig or "")
                if candidate_sig not in state_by_sig:
                    candidate_sig = ""
            if not candidate_sig:
                candidate_sig = next(iter(queue), "") or next(iter(state_by_sig), "")
            if candidate_sig in state_by_sig:
                anchor_sig = candidate_sig
                anchor_state = state_by_sig[candidate_sig]
                material_anchor_signature = candidate_sig
                graph.setdefault("analysis", {})["material_anchor_signature"] = candidate_sig
                print(
                    f"[interactive_fiction] material anchor repaired in memory "
                    f"story={graph.get('story_id')} anchor={candidate_sig[:16]}",
                    flush=True,
                )
        if not anchor_state:
            return False
        anchor_id = str(anchor_state.get("id") or f"state:{anchor_sig}")
        anchor_state["id"] = anchor_id

        # A dry scheduler queue does NOT mean Agatha's current expedition is dry.
        # Continuous navigation intentionally walks away from the definitive save
        # one validated VM step at a time.  The old reseed path immediately reset
        # ``current_node`` to the material anchor as soon as the transient target
        # state had no ordinary frontier entry.  That discarded every successful
        # first route step, so logs showed the same anchor/action being committed
        # forever while route_len changed.  Before restoring the definitive save,
        # give the pathfinder one bounded generation from the state where Agatha
        # actually arrived.  Only a genuinely dry live expedition falls back to
        # the material anchor below.
        live_sig_before_reseed = _current_live_state_signature()
        live_state_before_reseed = state_by_sig.get(live_sig_before_reseed) if live_sig_before_reseed else None
        live_snapshot_before_reseed = str((live_state_before_reseed or {}).get("snapshot") or "")
        live_is_executable = bool(
            live_sig_before_reseed
            and live_state_before_reseed
            and live_snapshot_before_reseed
            and Path(live_snapshot_before_reseed).is_file()
        )
        if live_is_executable and live_sig_before_reseed != anchor_sig:
            _publish_pathfinder_snapshot()
            _wait_for_pathfinder_generation(timeout=0.25)
            if _schedule_pathfinder_continuous_motion():
                print(
                    f"[interactive_fiction] pathfinder expedition continued "
                    f"story={graph.get('story_id')} live={live_sig_before_reseed[:16]} "
                    f"anchor={anchor_sig[:16]} reason={reason}",
                    flush=True,
                )
                return True

            # A dry planner answer is not a rollback condition. Agatha has already
            # committed this live VM state, so it remains the execution root while
            # the material anchor stays available only as a durable rollback point.
            # Rebuild ordinary scheduling around the live state instead of silently
            # restoring the older material anchor. This preserves movement continuity
            # and prevents repeated VM restores during semantic hydration.
            pathfinder_expedition_kind = ""
            pathfinder_expedition_target = ""
            pathfinder_expedition_route = ()
            pathfinder_expedition_source_sig = ""
            resume_pending_active_sig = ""
            resume_pending_active_fallback = False
            queue.clear()
            fallback_queue.clear()
            fallback_queued.clear()
            deferred_room_states.clear()
            deferred_room_state_keys.clear()
            material_goal_frontier_force_sig = ""
            pathfinder_navigation_arm_history.clear()
            pathfinder_retry_nonce += 1
            graph.setdefault("analysis", {})["pathfinder_retry_nonce"] = int(pathfinder_retry_nonce)
            queue.append(live_sig_before_reseed)
            # This queued live state needs one ordinary canonical service pass even
            # if its room/capability bucket was previously marked exhausted.  The
            # reseed is specifically saying that planner transit had no command;
            # semantic/Puzzle/Device/frontier service must now get the turn.
            material_goal_frontier_force_sig = live_sig_before_reseed
            _publish_pathfinder_snapshot()
            _wait_for_pathfinder_generation(timeout=0.25)
            scheduled_live = _schedule_pathfinder_continuous_motion()

            # Do not wait through another worker generation when the async
            # planner is dry. Rebuild one route synchronously from Agatha's exact
            # live state using the same canonical graph and target families.
            if not scheduled_live:
                scheduled_live = _schedule_canonical_liveness_route(reason)

            graph.setdefault("analysis", {})["live_state_goal_reseeds"] = int(
                graph.setdefault("analysis", {}).get("live_state_goal_reseeds") or 0
            ) + 1
            session["events"].append({
                "sequence": int(sequence),
                "type": "live_state_goal_reseed",
                "reason": str(reason or ""),
                "state": live_sig_before_reseed,
                "rollback_anchor": anchor_sig,
                "scheduled": bool(scheduled_live),
            })
            print(
                f"[interactive_fiction] live state goal frontier story={graph.get('story_id')} "
                f"reason={reason} live={live_sig_before_reseed[:16]} "
                f"rollback_anchor={anchor_sig[:16]} scheduled={scheduled_live} restore=False",
                flush=True,
            )
            # If continuous motion produced a command, tell the caller to restart
            # scheduling around that newly armed canonical action.  If it did not,
            # DO NOT report a successful reseed: the live state was just placed on
            # the ordinary queue and must be serviced in this same scheduler pass.
            # Returning True for ``scheduled_live == False`` used to make the outer
            # loop immediately ``continue``, clear/requeue this exact state on the
            # next pass, and spin forever in ``dry_path_semantic_hydration`` without
            # ever allowing Puzzle/Device/frontier service to execute.
            return bool(scheduled_live)

        # The anchor is the definitive rollback state. Do not revive, copy, or promote
        # any historical saves here. Keep the old files on disk solely as an
        # emergency/manual reservoir.  A dry path means the *frontier* was bad,
        # not the save: throw every parked/failed scheduling entry away and build
        # a completely fresh planner snapshot from the current in-memory world.
        # Never roll Agatha backward merely because a planner frontier dried up.
        # The material anchor remains a recovery reference, not player ownership.
        # It may seed execution only when no valid canonical state exists.
        canonical_now_for_reseed = _current_live_state_signature()
        if not canonical_now_for_reseed:
            canonical_agatha_signature = str(anchor_sig)
            graph.setdefault("analysis", {})["canonical_agatha_signature"] = canonical_agatha_signature
            session["current_node"] = anchor_id
        pathfinder_expedition_kind = ""
        pathfinder_expedition_target = ""
        pathfinder_expedition_route = ()
        pathfinder_expedition_source_sig = ""
        resume_pending_active_sig = ""
        resume_pending_active_fallback = False
        queue.clear()
        fallback_queue.clear()
        fallback_queued.clear()
        deferred_room_states.clear()
        deferred_room_state_keys.clear()
        material_goal_frontier_force_sig = ""

        # Throw away the executable frontier, but keep bounded route-failure memory
        # and advance the tie-break nonce.  Clearing both here was the v371 loop:
        # every dry recalculation deterministically chose the same dead answer.
        pathfinder_transit_suppressed_until.clear()
        pathfinder_navigation_arm_history.clear()
        pathfinder_retry_nonce += 1
        graph.setdefault("analysis", {})["pathfinder_retry_nonce"] = int(pathfinder_retry_nonce)
        queue.append(anchor_sig)

        _publish_pathfinder_snapshot()
        _wait_for_pathfinder_generation()
        # Dry-frontier recovery belongs to Agatha first. Specialists are no longer
        # automatically launched by a reseed; the on-demand watchdog in guidance
        # will deploy them only if canonical command activity actually remains
        # stalled after this recovery attempt.

        scheduled = _schedule_pathfinder_continuous_motion()
        if not scheduled:
            # A local-puzzle worker may deliberately ask for one more service pass
            # in the anchor room, but an exhausted room is dead work for this
            # material generation and must be thrown away rather than force-fed
            # forever.  This is the key dry-frontier invariant.
            advice_now = _current_pathfinder_advice()
            anchor_room_key = _frontier_room_key(anchor_sig)
            anchor_capability_key = _room_service_capability_key(anchor_state, anchor_room_key)
            anchor_service_key = f"{anchor_room_key}|{anchor_capability_key}"
            local_service = bool(advice_now.get("local_service"))
            local_budget_available = (
                anchor_service_key not in durably_exhausted_service_keys
                and _current_room_service_attempts(anchor_room_key, anchor_capability_key) < room_service_attempt_budget
            )
            if local_service and local_budget_available:
                material_goal_frontier_force_sig = anchor_sig
            else:
                material_goal_frontier_force_sig = ""
            graph.setdefault("analysis", {})["material_goal_frontier_refills"] = int(
                graph.setdefault("analysis", {}).get("material_goal_frontier_refills") or 0
            ) + 1
            session["events"].append({
                "sequence": int(sequence),
                "type": "material_goal_frontier_refill",
                "reason": str(reason or ""),
                "state": anchor_sig,
                "characters": list(pathfinder_snapshot.get("hydration_character_rooms") or ()),
                "devices": list(pathfinder_snapshot.get("hydration_device_rooms") or ()),
                "objects": list(pathfinder_snapshot.get("hydration_object_rooms") or ()),
                "geography": list(pathfinder_snapshot.get("geographic_target_rooms") or ()),
            })
            print(
                f"[interactive_fiction] semantic frontier refill story={graph.get('story_id')} "
                f"reason={reason} anchor={anchor_sig[:16]} "
                f"characters={len(pathfinder_snapshot.get('hydration_character_rooms') or ())} "
                f"devices={len(pathfinder_snapshot.get('hydration_device_rooms') or ())} "
                f"objects={len(pathfinder_snapshot.get('hydration_object_rooms') or ())} "
                f"geo_targets={len(pathfinder_snapshot.get('geographic_target_rooms') or ())} "
                f"local_service={bool(material_goal_frontier_force_sig == anchor_sig)}",
                flush=True,
            )
        graph.setdefault("analysis", {})["material_anchor_goal_reseeds"] = int(
            graph.setdefault("analysis", {}).get("material_anchor_goal_reseeds") or 0
        ) + 1
        session["events"].append({
            "sequence": int(sequence),
            "type": "material_anchor_goal_reseed",
            "reason": str(reason or ""),
            "state": anchor_sig,
            "scheduled": bool(scheduled),
        })
        print(
            f"[interactive_fiction] material anchor goal frontier story={graph.get('story_id')} "
            f"reason={reason} anchor={anchor_sig[:16]} scheduled={scheduled} "
            f"geo_targets={len(pathfinder_snapshot.get('geographic_target_rooms') or ())} "
            f"characters={len(pathfinder_snapshot.get('hydration_character_rooms') or ())} "
            f"devices={len(pathfinder_snapshot.get('hydration_device_rooms') or ())} "
            f"objects={len(pathfinder_snapshot.get('hydration_object_rooms') or ())}",
            flush=True,
        )
        # True means the material anchor has executable frontier work queued.
        # It may be a concrete pathfinder transit OR the explicit semantic refill
        # above; either way the caller should return to the scheduler and execute
        # the anchor rather than re-enter fixed-point recovery immediately.
        return bool(scheduled or material_goal_frontier_force_sig == anchor_sig)

    _publish_pathfinder_snapshot()
    # Do not launch specialists at startup. Agatha is the sole default actor;
    # Perot/Holmes/Watson are private on-demand helpers deployed only after the
    # canonical command stream has genuinely stalled.
    _wait_for_pathfinder_generation(timeout=1.0)

    # Purpose: Integrate asynchronous human guidance without ever blocking traversal.
'''
