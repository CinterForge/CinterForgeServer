# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Executes and interprets runtime Z-machine probes against saved VM states.
# It provides observation-only probing primitives used by traversal while preserving authoritative single-writer state.
# Probe results are evidence until the authoritative traversal path explicitly adopts and persists progress.
# =============================================================================

"""Execute and parse Z-machine runtime probes, preserving raw interpreter output while extracting compact semantic state changes.

Architecture notes:
- Canonical solver/runtime state remains the source of truth.
- Persisted references should remain portable and relative to the story output tree.
- Presentation data may describe state but must never become a second mutable model.
- Authoritative VM mutation stays on the designated single-writer traversal path.
"""

from __future__ import annotations

from .process_launch import launch_process, run_process

# Purpose: Run commands.
def _snapshot_command_history(snapshot: Path | None) -> list[str]:
    if snapshot is None:
        return []
    path = Path(snapshot)
    if not path.is_file():
        raise RuntimeError(f"IF traversal snapshot is missing: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(
            f"IF traversal snapshot is not a Bocfel replay snapshot: {path}. "
            "Delete the stale runtime Graph/TraversalState and restart from the frozen build graph."
        ) from exc
    if str(payload.get("schema") or "") != "cinterforge.if.bocfel-replay-snapshot.v1":
        raise RuntimeError(f"unsupported IF traversal snapshot schema: {path}")
    return [str(v) for v in payload.get("commands", []) if str(v).strip()]


def _write_bocfel_snapshot(path: Path, commands: list[str], *, random_seed: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "cinterforge.if.bocfel-replay-snapshot.v1",
        "random_seed": max(1, int(random_seed)),
        "commands": [str(v) for v in commands if str(v).strip()],
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    tmp.replace(path)


def _capture_interpreter_startup(
    runtime: Path,
    *,
    restore_snapshot: Path | None = None,
    timeout: float = 0.9,
    random_seed: int = 1,
) -> str:
    """Capture Bocfel startup/restore-equivalent prose without a native interpreter."""
    history = _snapshot_command_history(restore_snapshot)
    output = _run_commands(runtime, history, random_seed=random_seed) if history else _run_commands(runtime, [], random_seed=random_seed)
    if history:
        # A replay snapshot reconstructs state by replaying commands; only the
        # initial banner is presentation startup, not the historical responses.
        return _clean_probe_text(output.split(">", 1)[0])
    return _clean_probe_text(output)


def _run_commands(
    runtime: Path,
    commands: list[str],
    *,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    restore_snapshot: Path | None = None,
    snapshot_dir: Path | None = None,
    raw_input_prefix: str = "",
    random_seed: int = 1,
) -> str:
    """Execute a deterministic command stream through the packaged Bocfel WASM host.

    Traversal snapshots are replay programs rather than interpreter-specific
    Quetzal files.  This keeps maintenance/traversal on the same Bocfel WASM
    implementation while avoiding any native Z-machine process dependency.
    """
    if raw_input_prefix:
        raise RuntimeError("Bocfel traversal does not accept raw queued input prefixes")
    history = _snapshot_command_history(restore_snapshot)
    program = history + [str(v) for v in commands if str(v).strip()]
    from cinter.ifserver.maintenance.bocfel_stdio import BocfelHeadless, _repo_root, _web_root
    host = BocfelHeadless(Path(runtime).resolve(), _web_root(_repo_root()), random_seed=max(1, int(random_seed)))
    transcript: list[str] = []
    try:
        if host.startup_output:
            transcript.append(host.startup_output.rstrip())
        for command in program:
            transcript.append(f"> {command}")
            state = host.submit(command)
            output = str(state.get("output") or "").rstrip()
            if output:
                transcript.append(output)
    finally:
        host.close()
    return "\n".join(transcript) + "\n"

_INTERPRETER_CONTROL_PATTERNS = DFROTZ_CONTROL_PATTERNS


# Purpose: Return whether interpreter control line.
def _is_interpreter_control_line(line: str) -> bool:
    """Handle is interpreter control line for this stage of the Interactive Fiction pipeline."""
    return any(re.search(pattern, line, flags=re.IGNORECASE) for pattern in _INTERPRETER_CONTROL_PATTERNS)


# Purpose: Remove interpreter/front-end diagnostics while preserving game output.
def _clean_probe_text(text: str) -> str:
    """Remove interpreter/front-end diagnostics while preserving game output."""
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        line = re.sub(r"^>\s*", "", line)
        if _is_interpreter_control_line(line):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


# Status lines differ across Z-machine story/interpreter combinations.  Classic
# games commonly use ``Room Name    Score: 0  Moves: 1`` while some modern
# stories expose a compact progress counter such as ``Room Name    0/50``.
# The latter must not become part of the room identity: otherwise every move
# manufactures a new room (``Room 0/50``, ``Room 0/51``, ...), defeating state
# deduplication and any same-room stall protection.  Require the normal status
# bar spacing before the compact counter so legitimate room names ending in a
# fraction-like token are not stripped.
_STATUS_LINE_RE = re.compile(STATUS_ROOM_LINE_PATTERN, flags=re.IGNORECASE)

_FULL_STATUS_LINE_RE = re.compile(FULL_STATUS_LINE_PATTERN, flags=re.IGNORECASE)


# Purpose: Return only meaningful player-visible prose from one VM turn.
def _normalize_single_turn_response(text: str, *, current_room: str = "") -> str:
    """Return only meaningful player-visible prose from one VM turn.

    dfrotz can interleave status-bar snapshots with the actual action response,
    and older checkpoint data may contain prompt-separated transcript fragments.
    Status chrome is interpreter presentation, not semantic game output.  Strip
    it while preserving parser feedback and the destination room description.
    """
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return ""

    # Prompt separators occasionally survive as inline text in captured output.
    raw = re.sub(r"\s+>\s+", "\n", raw)
    parts: list[str] = []
    for raw_line in raw.splitlines():
        line = re.sub(r"[ \t]+", " ", raw_line).strip().lstrip(">").strip()
        if not line or _is_interpreter_control_line(line):
            continue
        if _FULL_STATUS_LINE_RE.match(line):
            continue

        # Some line-mode builds prepend a status snapshot to game prose on the
        # same physical line. Remove just that prefix.
        line = re.sub(
            STATUS_SCORE_MOVES_PREFIX_PATTERN,
            "",
            line,
            count=1,
            flags=re.IGNORECASE,
        ).strip()
        if not line:
            continue
        parts.append(line)

    # Consecutive duplicate headings/prose are output chrome, not new evidence.
    deduped: list[str] = []
    for part in parts:
        if deduped and part.casefold() == deduped[-1].casefold():
            continue
        deduped.append(part)

    # A trailing bare room heading is commonly the next status redraw. Drop it
    # when meaningful prose for that same room already precedes it.
    room = str(current_room or "").strip()
    if room and len(deduped) > 1 and deduped[-1].casefold() == room.casefold():
        deduped.pop()

    return "\n".join(deduped).strip()


# Purpose: Extract the final room description from dfrotz output without relying on echoed commands.
def _extract_last_look(output: str) -> str:
    """Extract the final room description from dfrotz output without relying on echoed commands."""
    cleaned = _clean_probe_text(output)
    lines = cleaned.splitlines()
    candidates: list[str] = []
    for index, raw in enumerate(lines):
        status = _STATUS_LINE_RE.match(raw.strip())
        if not status:
            continue
        room = status.group("room").strip()
        j = index + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        if j >= len(lines) or lines[j].strip().casefold() != room.casefold():
            continue
        collected = [lines[j].strip()]
        j += 1
        while j < len(lines):
            if _STATUS_LINE_RE.match(lines[j].strip()):
                break
            text = lines[j].strip()
            if text:
                collected.append(text)
            j += 1
        candidates.append("\n".join(collected).strip())
    return candidates[-1] if candidates else ""


# Purpose: Extract only the final inventory report from interpreter output.
def _extract_last_inventory(output: str) -> str:
    """Extract only the final inventory report from interpreter output.

    Frotz may wrap a prose inventory sentence across physical terminal lines and
    may immediately follow it with its quit-confirmation prompt.  Inventory is
    semantic game state, so neither terminal wrapping nor the interpreter prompt
    may become object identity.
    """
    cleaned = _clean_probe_text(output)
    lines = cleaned.splitlines()
    for index in range(len(lines) - 1, -1, -1):
        line = lines[index].strip()
        lower = line.casefold()
        if lower in EMPTY_INVENTORY_PHRASES:
            return line
        if lower.startswith(INVENTORY_HEADING_PREFIXES):
            collected = [line]
            for next_line in lines[index + 1:]:
                text = next_line.strip()
                folded = text.casefold()
                if (
                    not text
                    or _STATUS_LINE_RE.match(text)
                    or folded.startswith(QUIT_PROMPT_PHRASES)
                ):
                    break
                collected.append(text)
            return "\n".join(collected)
    return ""


# Purpose: Return only the final current-room slice of a replay-heavy observation.
def _current_room_observation(observation: str, room_name: str) -> str:
    """Return only the final current-room slice of a replay-heavy observation."""
    cleaned = _clean_probe_text(observation)
    lines = cleaned.splitlines()
    last_heading = -1
    for index, raw in enumerate(lines):
        line = raw.strip()
        status = _STATUS_LINE_RE.match(line)
        if status and status.group("room").strip().casefold() == room_name.casefold():
            last_heading = index
        elif line.casefold() == room_name.casefold():
            last_heading = index
    if last_heading < 0:
        return cleaned
    collected: list[str] = []
    for raw in lines[last_heading:]:
        line = raw.strip()
        if collected and _STATUS_LINE_RE.match(line):
            break
        if line:
            collected.append(line)
    return "\n".join(collected)


# Purpose: Extract a human-facing room/location title from cleaned dfrotz output.
def _room_label(observation: str) -> str:
    """Extract a human-facing room/location title from cleaned dfrotz output.

    Dumb Frotz emits status lines such as ``West of House    Score: 0``.
    Prefer the last such status line because fallback observations may contain
    replay history.  If no status line is present, use a conservative
    standalone-line heuristic while excluding interpreter/game boilerplate.
    """
    cleaned = _clean_probe_text(observation)
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]

    for line in reversed(lines):
        match = _STATUS_LINE_RE.match(line)
        if match:
            room = match.group("room").strip()
            if room:
                return room

    excluded_prefixes = RUNTIME_BOILERPLATE_PHRASES
    for line in reversed(lines):
        candidate = line.strip(" >\t")
        lower = candidate.casefold()
        if not (1 < len(candidate) <= 100):
            continue
        if _is_interpreter_control_line(candidate) or lower.startswith(excluded_prefixes):
            continue
        if candidate.endswith((".", "!", "?", ":")):
            continue
        # Room headings are generally compact title-like lines; avoid prose.
        if len(candidate.split()) <= 10:
            return candidate
    return "Unknown location"


# Purpose: Handle segment for command for this operation.
def _segment_for_command(output: str, command: str) -> str:
    """Handle segment for command for this stage of the Interactive Fiction pipeline."""
    lines = output.replace("\r\n", "\n").splitlines()
    wanted = command.casefold().strip()
    start_index = -1
    for index, raw in enumerate(lines):
        stripped = raw.strip()
        lower = stripped.casefold()
        # Dumb Frotz with `-r lt1` marks a normal input line with `>`.
        if lower.startswith(">") and lower[1:].strip() == wanted:
            start_index = index + 1
        elif lower == f"command:  {wanted}" or lower == f"command: {wanted}":
            start_index = index + 1
    if start_index < 0:
        return ""
    collected: list[str] = []
    for raw in lines[start_index:]:
        stripped = raw.strip()
        if stripped.startswith(">") or stripped.casefold().startswith("command:"):
            break
        collected.append(raw)
    return _clean_probe_text("\n".join(collected))




# Purpose: Recover the exact game-output block produced by one scripted command.

# Purpose: Decode Dumb Frotz line-type records without losing command/output boundaries.
def _dfrotz_line_record(line: str) -> tuple[str, str]:
    """Return ``(line_type, payload)`` for one Dumb Frotz line.

    With ``-r lt1`` Dumb Frotz reserves the first column for a line-type
    identifier.  Input is normally ``>``; output containing the cursor is ``]``;
    ordinary output uses a blank first column; ``.`` is a compressed blank line.
    Older Frotz variants occasionally omit the separating space, so accept both
    forms.  The returned payload removes only this transport marker -- it is
    otherwise player-visible game text.
    """
    raw = str(line or "")
    if not raw:
        return "", ""
    marker = raw[0]
    known = {">", ")", "}", "T", "t", "D", "]", "."}
    if marker in known:
        payload = raw[1:]
        if payload.startswith(" "):
            payload = payload[1:]
        return marker, payload
    # A leading blank is the documented identifier for an ordinary output line.
    if raw.startswith(" "):
        return " ", raw[1:]
    return "?", raw


# Purpose: Segment a complete Dumb Frotz transcript into command turns.
def _dfrotz_turns(output: str) -> list[dict[str, Any]]:
    """Return ordered input turns and the raw game output following each input.

    This intentionally uses the Frotz transport protocol instead of searching
    prose for command strings.  A turn begins at any input line-type record and
    ends at the next input record.  Output transport markers are removed while
    original game line breaks/text are preserved.
    """
    raw = str(output or "").replace("\\r\\n", "\\n").replace("\\r", "\\n")
    turns: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    input_markers = {">", ")", "}", "T", "t", "D"}
    for line in raw.splitlines():
        marker, payload = _dfrotz_line_record(line)
        if marker in input_markers:
            if current is not None:
                current["response"] = "\\n".join(current.pop("_lines", [])).strip("\\n")
                turns.append(current)
            current = {"marker": marker, "command": payload.strip(), "_lines": []}
            continue
        if current is None:
            continue
        if marker == "." and not payload:
            current["_lines"].append("")
        elif marker == "]" and payload.strip() in {">", ""}:
            # Cursor-only parser prompts are transport/UI chrome, not the game's
            # answer to the command.  Do not show them as Game prose.
            continue
        else:
            # ']' and blank/unknown output markers are transport metadata. Keep
            # the game payload exactly, including indentation after that marker.
            current["_lines"].append(payload)
    if current is not None:
        current["response"] = "\\n".join(current.pop("_lines", [])).strip("\\n")
        turns.append(current)
    return turns


# Purpose: Resolve raw Game output using both protocol turn order and command identity.
def _raw_response_for_command_sequence(
    output: str, command_sequence: list[str] | tuple[str, ...], target_command: str, *, occurrence: int = 0
) -> str:
    """Return raw interpreter output for one command in a known scripted sequence.

    Exact command text remains the first choice.  If a Frotz build reformats or
    suppresses echoed command text, the known input sequence provides a safe
    positional fallback.  This is possible because ``_run_commands`` itself
    constructs that sequence; we are not guessing from story prose.
    """
    target = re.sub(r"\\s+", " ", str(target_command or "")).casefold().strip()
    if not target:
        return ""
    turns = _dfrotz_turns(output)
    if not turns:
        return ""

    matches: list[str] = []
    for turn in turns:
        command = re.sub(r"\\s+", " ", str(turn.get("command") or "")).casefold().strip()
        if command == target:
            matches.append(str(turn.get("response") or ""))
    if occurrence < len(matches):
        return matches[occurrence].strip("\\n")

    expected = [re.sub(r"\\s+", " ", str(value or "")).casefold().strip() for value in command_sequence]
    wanted_indices = [index for index, value in enumerate(expected) if value == target]
    if occurrence < len(wanted_indices):
        index = wanted_indices[occurrence]
        # Frotz may emit startup/synthetic input before our first scripted line.
        # Align by the longest suffix whose visible command payloads agree.
        if len(turns) >= len(expected):
            candidate = turns[-len(expected):]
            if index < len(candidate):
                return str(candidate[index].get("response") or "").strip("\\n")
        if index < len(turns):
            return str(turns[index].get("response") or "").strip("\\n")
    return ""


# Purpose: Recover the interpreter's unnormalized output block for one command for the Human-in-the-Loop transcript.
def _raw_action_response_from_output(output: str, command: str) -> str:
    """Return player-visible interpreter text produced by one command.

    Prefer the documented Dumb Frotz line-type protocol.  Retain the historical
    text-boundary parser as a compatibility fallback for interpreters that do
    not emit line-type identifiers.
    """
    protocol = _raw_response_for_command_sequence(output, [command], command)
    if protocol.strip():
        return protocol
    wanted = str(command or "").casefold().strip()
    if not wanted:
        return ""
    raw = str(output or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = raw.splitlines()

    def echo_value(line: str) -> str | None:
        """Handle echo value for this stage of the Interactive Fiction pipeline."""
        stripped = line.strip()
        lower = stripped.casefold()
        if lower.startswith("command:"):
            return stripped.split(":", 1)[1].strip().casefold()
        if stripped.startswith(">"):
            value = re.sub(r"^(?:>\s*)+", "", stripped).strip()
            return value.casefold() if value else ""
        return None

    echoes = [(i, echo_value(line)) for i, line in enumerate(lines)]
    echoes = [(i, value) for i, value in echoes if value is not None]
    start_index = None
    for i, value in echoes:
        if value == wanted:
            start_index = i + 1
            break
    if start_index is None:
        return ""
    end_index = len(lines)
    for i, _value in echoes:
        if i >= start_index:
            end_index = i
            break
    return "\n".join(lines[start_index:end_index]).strip("\n")


def _action_response_from_output(output: str, command: str) -> str:
    """Recover the exact game-output block produced by one scripted command.

    Frotz line-type output is not perfectly uniform across story/library
    versions; some builds echo commands as `> cmd`, others may prefix an
    extra prompt marker.  Successful transcripts must never silently lose the
    response just because the echo format varied.
    """
    direct = _segment_for_command(output, command)
    if direct.strip():
        return _normalize_single_turn_response(direct)
    wanted = command.casefold().strip()
    lines = output.replace("\r\n", "\n").splitlines()

    # Purpose: Handle echo value for this operation.
    def echo_value(raw: str) -> str | None:
        """Handle echo value for this stage of the Interactive Fiction pipeline."""
        stripped = raw.strip()
        lower = stripped.casefold()
        if lower.startswith("command:"):
            return stripped.split(":", 1)[1].strip().casefold()
        if stripped.startswith(">"):
            value = re.sub(r"^(?:>\s*)+", "", stripped).strip()
            return value.casefold() if value else ""
        return None

    echoes=[(i, echo_value(raw)) for i,raw in enumerate(lines)]
    echoes=[(i,v) for i,v in echoes if v is not None]
    start=None
    for i,v in echoes:
        if v == wanted:
            start=i+1
            break
    if start is not None:
        end=len(lines)
        for i,v in echoes:
            if i >= start:
                end=i
                break
        text=_normalize_single_turn_response(_clean_probe_text("\n".join(lines[start:end])))
        if text.strip():
            return text

    # Last-resort structural parse: SAVE is always the next synthetic command
    # after the candidate action.  Capture the unmarked block immediately
    # preceding SAVE.
    save_idx=None
    for i,v in echoes:
        if v == "save":
            save_idx=i
            break
    if save_idx is not None:
        prev=-1
        for i,v in echoes:
            if i < save_idx:
                prev=i
            else:
                break
        if prev >= 0:
            text=_normalize_single_turn_response(_clean_probe_text("\n".join(lines[prev+1:save_idx])))
            if text.strip():
                return text
    return ""

# Purpose: Handle terminal status for this operation.
def _terminal_status(text: str) -> str | None:
    """Handle terminal status for this stage of the Interactive Fiction pipeline."""
    normalized = text.casefold()
    for pattern in WIN_PATTERNS:
        if re.search(pattern, normalized, flags=re.IGNORECASE):
            return "game_completed"
    for pattern in LOSS_PATTERNS:
        if re.search(pattern, normalized, flags=re.IGNORECASE):
            return "terminal_loss"
    return None


# Purpose: Return True when a casual DROP/THROW irreversibly destroys carried capability.
def _accidental_destructive_loss(source: dict[str, Any], target: dict[str, Any], action: str, response: str) -> bool:
    """Return True when a casual DROP/THROW irreversibly destroys carried capability.

    Branch exploration is transactional: accidentally smashing a carried puzzle
    object must invalidate only that child branch and immediately return to the
    known-good parent snapshot.  Deliberate BREAK/DESTROY commands are not
    classified here because some games require them as puzzle actions.
    """
    normalized_action = re.sub(r"\s+", " ", str(action or "").casefold()).strip()
    head = (normalized_action.split(" ", 1) or [""])[0]
    if head not in DESTRUCTIVE_DROP_ACTION_VERBS:
        return False
    text = re.sub(r"\s+", " ", str(response or "").casefold())
    destructive_markers = OBJECT_DESTRUCTION_PHRASES
    if not any(marker in text for marker in destructive_markers):
        return False
    before = {_normalized_object_name(name) for name in _inventory_names(source)}
    after = {_normalized_object_name(name) for name in _inventory_names(target)}
    return bool(before - after)


# Purpose: Handle parser rejected for this operation.
def _parser_rejected(text: str) -> bool:
    """Handle parser rejected for this stage of the Interactive Fiction pipeline."""
    normalized = re.sub(r"\s+", " ", text.casefold()).strip()
    return any(re.search(pattern, normalized, flags=re.IGNORECASE) for pattern in PARSER_REJECTION_PATTERNS)


# Purpose: Return a safe generic confirmation answer for a live parser question.
def _confirmation_followup_for_output(output: str) -> str:
    """Return a safe generic confirmation answer for a live parser question.

    This is intentionally narrow.  We only auto-answer affirmative prompts that
    explicitly read like yes/no confirmation.  Disambiguation questions such as
    "which do you mean?" are left unresolved for normal grammar exploration.
    """
    text = re.sub(r"\s+", " ", str(output or "")).casefold()
    markers = YES_NO_PROMPT_PHRASES
    return "yes" if any(marker in text for marker in markers) else ""


# Purpose: Return the zero-based occurrence number of a command at one scripted position.
def _command_occurrence_at(sequence: list[str], index: int) -> int:
    """Handle command occurrence at for this stage of the Interactive Fiction pipeline."""
    wanted = re.sub(r"\s+", " ", str(sequence[index] or "")).casefold().strip()
    return sum(
        1 for prior in sequence[:index]
        if re.sub(r"\s+", " ", str(prior or "")).casefold().strip() == wanted
    )


# Purpose: Probe the requested value.
def _probe(runtime: Path, path: list[str]) -> dict[str, Any]:
    # LOOK and INVENTORY are explicit probe commands after replaying the path.
    # They are executed only in the setup-time traversal interpreter, never in a
    # player's live session, so analysis cannot advance or mutate player state.
    """Handle probe for this stage of the Interactive Fiction pipeline."""
    output = _run_commands(runtime, path + list(STATE_OBSERVATION_COMMANDS))
    observation = _extract_last_look(output) or _segment_for_command(output, "look")
    inv = _extract_last_inventory(output) or _segment_for_command(output, "inventory")
    action_response = _action_response_from_output(output, path[-1]) if path else ""
    scripted_commands = list(path) + list(STATE_OBSERVATION_COMMANDS) + ["quit", "y"]
    raw_action_response = ""
    if path:
        action_index = len(path) - 1
        raw_action_response = _raw_response_for_command_sequence(
            output, scripted_commands, path[-1],
            occurrence=_command_occurrence_at(scripted_commands, action_index),
        ) or _raw_action_response_from_output(output, path[-1])
    if not observation:
        cleaned = _clean_probe_text(output)
        lines = [line for line in cleaned.splitlines() if line.strip()]
        observation = "\n".join(lines[-20:])
    # Deduplicate by stable player-visible semantics rather than rendered prose.
    signature_basis = _semantic_state_signature_basis(observation, inv)
    signature = hashlib.sha256(signature_basis.encode("utf-8")).hexdigest()[:16]
    label = _room_label(observation)
    # Completion/loss must be caused by the probed action itself.  Never scan
    # the entire replay transcript: banners, room prose, help text, or the
    # synthetic quit sequence can contain words such as "congratulations" or
    # "the end" and must not mark an adventure complete.
    terminal = _terminal_status(action_response) if action_response else None
    return {
        "signature": signature,
        "label": label,
        "observation": observation,
        "inventory_text": inv,
        "action_response": action_response,
        "raw_action_response": raw_action_response,
        "parser_rejected": _parser_rejected(action_response),
        "terminal_status": terminal,
        "raw_tail": output[-6000:],
    }


# Purpose: Return a stable traversal-state identity from player-visible semantics.
def _semantic_state_signature_basis(observation: str, inventory_text: str) -> str:
    """Return a stable traversal-state identity from player-visible semantics.

    Rendered LOOK text is not a safe state key: randomized prose, status text,
    formatting, and harmless wording changes can manufacture thousands of
    distinct hashes in the same room.  The frontier instead keys on the room,
    explicitly observed objects, inventory, and generic state-bearing phrases
    such as open/closed/locked/on/off.  Raw observations are still retained in
    JSON as evidence; this key only controls traversal deduplication.
    """
    room = _room_label(observation)
    objects = sorted({v.casefold() for v in _observed_objects(observation, room)})
    inventory = sorted({v.casefold() for v in _inventory_object_phrases(inventory_text)})
    inventory_state = sorted(set(_inventory_state_markers(inventory_text)))

    cleaned = _extract_last_look(observation) or _current_room_observation(observation, room)
    state_phrases: set[str] = set()
    cue_re = re.compile(RUNTIME_STATE_CHANGE_EVIDENCE_PATTERN, flags=re.IGNORECASE)
    for raw in cleaned.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if line and cue_re.search(line):
            # Keep the whole short sentence so the cue remains tied to its
            # object/subject, but avoid feeding long narrative prose into the
            # identity hash.
            if len(line) <= 180:
                state_phrases.add(line.casefold())

    payload = {
        "room": room.casefold(),
        "objects": objects,
        "inventory": inventory,
        "inventory_state": inventory_state,
        "state_phrases": sorted(state_phrases),
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


# Purpose: Probe one branch from an interpreter save state and save its child state.
def _probe_snapshot(
    runtime: Path,
    *,
    snapshot_dir: Path,
    save_snapshot: Path,
    restore_snapshot: Path | None = None,
    action: str | None = None,
    source_signature: str | None = None,
    source_semantic_signature: str | None = None,
    eager_snapshot: bool = False,
    speculative_only: bool = False,
    random_seed: int = 1,
) -> dict[str, Any]:
    """Probe one branch from an interpreter save state and save its child state.

    The SAVE happens immediately after the candidate action and before the
    synthetic LOOK/INVENTORY analysis commands. This keeps traversal snapshots
    at the actual gameplay frontier rather than after observer commands.
    """
    action_commands = _ordered_grammar_commands(action)

    # Do not allocate any output path or temporary SAVE directory for a
    # speculative worker.  Its job is observation only: restore the one durable
    # material anchor/source state, execute commands, report findings, and die.
    # The authoritative thread creates filesystem state only if it chooses to
    # commit a state-changing result.
    probe_workdir: Path | None = None

    # Most candidate interactions do not change semantic game state.  The old
    # probe path nevertheless asked Frotz to create a Quetzal child save for
    # every attempt, only to delete that file a few lines later when the state
    # signature matched its parent.  On a mature crawl, where rejected/no-op
    # object interactions dominate, SAVE filesystem work can become a major
    # fraction of the attempt budget.
    #
    # For an action restored from a known source snapshot, first perform a
    # read-only semantic probe: action -> LOOK -> INVENTORY, with no SAVE.  If
    # it is rejected or returns the exact parent semantic signature, return the
    # observation immediately and reuse the parent snapshot.  Only a genuinely
    # distinct state is replayed once through the durable child-SAVE path below.
    #
    # Movement/geographic probes opt out via eager_snapshot.  Same-title maze
    # rooms and divergent/random exits can be structurally different despite
    # identical player-visible prose, so those transitions must retain the
    # historical save-first behavior.  Confirmation prompts also fall through
    # to the save-first path so the existing two-turn continuation machinery
    # remains authoritative.
    # Traversal state IDs can be structuralized after discovery (semantic hash
    # plus exact compiled-room identity).  A dry probe, by design, has only the
    # player-visible semantic observation/inventory hash.  Comparing it to the
    # structuralized crawler ID made the no-op fast path miss every time.
    # Prefer the explicit parent semantic hash here; retain source_signature only
    # as a compatibility fallback for callers whose ID is still semantic-only.
    if (
        restore_snapshot is not None
        and action
        and (source_semantic_signature or source_signature)
        and not eager_snapshot
    ):
        dry_commands = list(action_commands) + list(STATE_OBSERVATION_COMMANDS)
        dry_output = _run_commands(
            runtime,
            dry_commands,
            restore_snapshot=restore_snapshot,
            random_seed=random_seed,
        )
        dry_observation = _extract_last_look(dry_output) or _segment_for_command(dry_output, "look")
        dry_inventory = _extract_last_inventory(dry_output) or _segment_for_command(dry_output, "inventory")
        if action and len(action_commands) > 1:
            dry_action_response = "\n".join(
                response for command in action_commands
                if (response := _action_response_from_output(dry_output, command))
            ).strip()
            dry_script = list(dry_commands) + ["quit", "y"]
            raw_parts: list[str] = []
            for command_index, command in enumerate(action_commands):
                response = _raw_response_for_command_sequence(
                    dry_output, dry_script, command,
                    occurrence=_command_occurrence_at(dry_script, command_index),
                ) or _raw_action_response_from_output(dry_output, command)
                if response:
                    raw_parts.append(response)
            dry_raw_action_response = "\n".join(raw_parts).strip()
        else:
            dry_action_response = _action_response_from_output(dry_output, action) if action else ""
            dry_script = list(dry_commands) + ["quit", "y"]
            dry_raw_action_response = (
                _raw_response_for_command_sequence(dry_output, dry_script, action or "", occurrence=0)
                or (_raw_action_response_from_output(dry_output, action) if action else "")
            )
        if not dry_observation:
            cleaned = _clean_probe_text(dry_output)
            lines = [line for line in cleaned.splitlines() if line.strip()]
            dry_observation = "\n".join(lines[-20:])
        dry_signature_basis = _semantic_state_signature_basis(dry_observation, dry_inventory)
        dry_signature = hashlib.sha256(dry_signature_basis.encode("utf-8")).hexdigest()[:16]
        dry_terminal = _terminal_status(dry_action_response) if dry_action_response else None
        dry_rejected = _parser_rejected(dry_action_response)
        dry_confirmation = _confirmation_followup_for_output(dry_output)
        # Background gameplay workers are advisory/speculative only.  They may
        # restore the immutable authoritative source save and run commands, but
        # they never write a child Quetzal save.  If a command opens a narrowly
        # recognized confirmation prompt, complete that dialogue in the same
        # disposable worker process and inspect the resulting state read-only.
        if speculative_only and dry_confirmation and action and len(action_commands) == 1:
            dry_commands = [action, dry_confirmation, "look", "inventory"]
            dry_output = _run_commands(runtime, dry_commands, restore_snapshot=restore_snapshot, random_seed=random_seed)
            dry_observation = _extract_last_look(dry_output) or _segment_for_command(dry_output, "look")
            dry_inventory = _extract_last_inventory(dry_output) or _segment_for_command(dry_output, "inventory")
            dry_action_response = "\n".join(v for v in (
                _action_response_from_output(dry_output, action),
                _action_response_from_output(dry_output, dry_confirmation),
            ) if v).strip()
            confirmation_script = list(dry_commands) + ["quit", "y"]
            dry_raw_action_response = "\n".join(v for v in (
                _raw_response_for_command_sequence(dry_output, confirmation_script, action, occurrence=0)
                    or _raw_action_response_from_output(dry_output, action),
                _raw_response_for_command_sequence(dry_output, confirmation_script, dry_confirmation, occurrence=0)
                    or _raw_action_response_from_output(dry_output, dry_confirmation),
            ) if v).strip()
            if not dry_observation:
                cleaned = _clean_probe_text(dry_output)
                lines = [line for line in cleaned.splitlines() if line.strip()]
                dry_observation = "\n".join(lines[-20:])
            dry_signature_basis = _semantic_state_signature_basis(dry_observation, dry_inventory)
            dry_signature = hashlib.sha256(dry_signature_basis.encode("utf-8")).hexdigest()[:16]
            dry_terminal = _terminal_status(dry_action_response) if dry_action_response else None
            dry_rejected = _parser_rejected(dry_action_response)
            dry_confirmation = ""

        if speculative_only or dry_rejected or (
            dry_signature == str(source_semantic_signature or source_signature)
            and not dry_terminal
            and not dry_confirmation
        ):
            if probe_workdir is not None:
                shutil.rmtree(probe_workdir, ignore_errors=True)
            return {
                "signature": dry_signature,
                "label": _room_label(dry_observation),
                "observation": dry_observation,
                "inventory_text": dry_inventory,
                "action_response": dry_action_response,
                "raw_action_response": dry_raw_action_response,
                "parser_rejected": dry_rejected,
                "terminal_status": dry_terminal,
                "raw_tail": dry_output[-6000:],
                "snapshot": str(restore_snapshot),
                "snapshot_saved": False,
                "speculative_only": bool(speculative_only),
            }

    # Authoritative Bocfel traversal snapshots are deterministic replay programs.
    # Reconstruct the source state, execute the mutation, observe it, and persist
    # only the mutation command history. LOOK/INVENTORY remain observation-only.
    source_history = _snapshot_command_history(restore_snapshot)
    confirmation_followup = ""
    if action and len(action_commands) == 1:
        if 'dry_confirmation' in locals() and dry_confirmation:
            confirmation_followup = dry_confirmation
        elif eager_snapshot and restore_snapshot is not None:
            confirmation_probe_output = _run_commands(runtime, [action], restore_snapshot=restore_snapshot, random_seed=random_seed)
            confirmation_followup = _confirmation_followup_for_output(confirmation_probe_output)
    mutation_commands = list(action_commands)
    if confirmation_followup:
        mutation_commands.append(confirmation_followup)
    commands = mutation_commands + list(STATE_OBSERVATION_COMMANDS)
    output = _run_commands(runtime, commands, restore_snapshot=restore_snapshot, random_seed=random_seed)
    _write_bocfel_snapshot(save_snapshot, source_history + mutation_commands, random_seed=random_seed)
    observation = _extract_last_look(output) or _segment_for_command(output, "look")
    inv = _extract_last_inventory(output) or _segment_for_command(output, "inventory")
    if action and len(action_commands) > 1:
        action_response = "\n".join(
            response for command in action_commands
            if (response := _action_response_from_output(output, command))
        ).strip()
        authoritative_script = list(commands) + ["quit", "y"]
        raw_parts: list[str] = []
        for command_index, command in enumerate(action_commands):
            response = _raw_response_for_command_sequence(
                output, authoritative_script, command,
                occurrence=_command_occurrence_at(authoritative_script, command_index),
            ) or _raw_action_response_from_output(output, command)
            if response:
                raw_parts.append(response)
        raw_action_response = "\n".join(raw_parts).strip()
    else:
        action_response = _action_response_from_output(output, action) if action else ""
        authoritative_script = list(commands) + ["quit", "y"]
        raw_action_response = (
            _raw_response_for_command_sequence(output, authoritative_script, action or "", occurrence=0)
            or (_raw_action_response_from_output(output, action) if action else "")
        )
    if action and 'confirmation_followup' in locals() and confirmation_followup:
        followup_response = _action_response_from_output(output, confirmation_followup)
        if followup_response:
            action_response = "\n".join(v for v in (action_response, followup_response) if v).strip()
        raw_followup_response = (
            _raw_response_for_command_sequence(
                output, list(commands) + ["quit", "y"], confirmation_followup, occurrence=0
            )
            or _raw_action_response_from_output(output, confirmation_followup)
        )
        if raw_followup_response:
            raw_action_response = "\n".join(v for v in (raw_action_response, raw_followup_response) if v).strip()
    if not observation:
        cleaned = _clean_probe_text(output)
        lines = [line for line in cleaned.splitlines() if line.strip()]
        observation = "\n".join(lines[-20:])
    signature_basis = _semantic_state_signature_basis(observation, inv)
    signature = hashlib.sha256(signature_basis.encode("utf-8")).hexdigest()[:16]
    label = _room_label(observation)
    terminal = _terminal_status(action_response) if action_response else None
    return {
        "signature": signature,
        "label": label,
        "observation": observation,
        "inventory_text": inv,
        "action_response": action_response,
        # Specialist transit/local-service probes use the eager durable-snapshot
        # path above.  Preserve the exact interpreter block here just as the
        # dry/speculative return path does; otherwise specialist Session tabs
        # can only show their semantic evaluation and lose the Game voice.
        "raw_action_response": raw_action_response,
        "parser_rejected": _parser_rejected(action_response),
        "terminal_status": terminal,
        "raw_tail": output[-6000:],
        "snapshot": str(save_snapshot),
        "snapshot_saved": True,
    }


# Purpose: Handle dictionary words for this operation.
def _dictionary_words(graph: dict[str, Any]) -> list[str]:
    """Handle dictionary words for this stage of the Interactive Fiction pipeline."""
    for node in graph.get("nodes", []):
        if node.get("type") == "vocabulary":
            return [str(word).casefold().strip() for word in node.get("words", []) if str(word).strip()]
    return []


# Purpose: Handle dictionary nouns for this operation.
def _dictionary_nouns(graph: dict[str, Any]) -> set[str]:
    """Handle dictionary nouns for this stage of the Interactive Fiction pipeline."""
    for node in graph.get("nodes", []):
        if node.get("type") != "vocabulary":
            continue
        explicit = {str(word).casefold().strip() for word in node.get("nouns", []) if str(word).strip()}
        if explicit:
            return explicit
        return {
            str(entry.get("word") or "").casefold().strip()
            for entry in node.get("entries", [])
            if entry.get("noun") and str(entry.get("word") or "").strip()
        }
    return set()


# Purpose: Return verbs proven by compiled Z-machine parser metadata.
def _dictionary_verbs(graph: dict[str, Any]) -> set[str]:
    """Return verbs proven by compiled Z-machine parser metadata.

    Dictionary membership alone is intentionally *not* enough: nouns,
    adjectives and prepositions live in the same Z-machine dictionary and were
    previously being mistaken for verbs by several command generators.
    """
    verbs: set[str] = set()
    for node in graph.get("nodes", []):
        if node.get("type") == "vocabulary":
            verbs.update(str(word).casefold().strip() for word in node.get("verbs", []) if str(word).strip())
            verbs.update(
                str(entry.get("word") or "").casefold().strip()
                for entry in node.get("entries", [])
                if int(entry.get("verb_number") or 0) != 0 and str(entry.get("word") or "").strip()
            )
        elif node.get("type") == "parser_grammar":
            for verb in node.get("verbs", []) or []:
                verbs.update(str(alias).casefold().strip() for alias in verb.get("aliases", []) or [] if str(alias).strip())
    return {verb for verb in verbs if verb}


# Purpose: Handle runtime verb sets for this operation.
def _runtime_verb_sets(graph: dict[str, Any]) -> tuple[set[str], set[str], set[str]]:
    """Handle runtime verb sets for this stage of the Interactive Fiction pipeline."""
    analysis = graph.setdefault("analysis", {})
    confirmed = {str(v).casefold().strip() for v in analysis.get("runtime_confirmed_verbs", []) if str(v).strip()}
    rejected = {str(v).casefold().strip() for v in analysis.get("runtime_rejected_verbs", []) if str(v).strip()}
    probed = {str(v).casefold().strip() for v in analysis.get("runtime_verb_discovery_probed", []) if str(v).strip()}
    return confirmed, rejected, probed


# Purpose: Normal exploration may use only Z-machine-proven/runtime-proven verbs.
def _verb_is_supported(graph: dict[str, Any], verb: str) -> bool:
    """Normal exploration may use only Z-machine-proven/runtime-proven verbs.

    For story files whose compiler does not expose usable verb metadata, fall
    back conservatively to the intersection of dictionary vocabulary and our
    semantic interaction vocabulary. Unknown generic verbs are *not* sprayed
    state-by-state; `_bounded_generic_verb_discovery_actions` probes them once
    per story when visible semantic evidence makes a probe worthwhile.
    """
    head = (str(verb or '').casefold().strip().split() or [''])[0]
    if not head:
        return False
    parser_verbs = _dictionary_verbs(graph)
    confirmed, rejected, _ = _runtime_verb_sets(graph)
    if head in rejected:
        return False
    if head in parser_verbs or head in confirmed:
        return True
    if parser_verbs:
        return False
    dictionary = set(_dictionary_words(graph))
    return bool(dictionary and head in dictionary and head in KNOWN_INTERACTION_VERBS)


# Purpose: Puzzle solving may use only verbs evidenced by this game.
def _puzzle_verb_is_supported(graph: dict[str, Any], verb: str) -> bool:
    """Puzzle solving may use only verbs evidenced by this game.

    Evidence is either static parser/Z-machine grammar or a command-like verb
    literally observed in runtime prose/readable text. Runtime confirmation from
    a generic exploratory probe is intentionally insufficient here: accepting an
    invented English verb once does not make it a clue to a puzzle solution.
    """
    head = (str(verb or "").casefold().strip().split() or [""])[0]
    if not head:
        return False
    if head in _dictionary_verbs(graph):
        return True
    observed = {
        str(v).casefold().strip()
        for v in (graph.get("analysis") or {}).get("response_observed_verbs", [])
        if str(v).strip()
    }
    return head in observed


# Purpose: Return whether every operative command head is evidenced by this story.
def _puzzle_command_is_evidenced(graph: dict[str, Any], command: str) -> bool:
    """Return whether every operative command head is evidenced by this story."""
    commands = _ordered_grammar_commands(command)
    if not commands:
        commands = [str(command or "")]
    for part in commands:
        normalized = re.sub(r"\s+", " ", str(part or "")).strip().casefold()
        if not normalized:
            return False
        head = normalized.split(" ", 1)[0]
        if head in set(DIRECTIONS):
            continue
        if not _puzzle_verb_is_supported(graph, head):
            return False
    return True


# Purpose: Handle unknown word rejection for head for this operation.
def _unknown_word_rejection_for_head(response: str, head: str) -> bool:
    """Handle unknown word rejection for head for this stage of the Interactive Fiction pipeline."""
    text = re.sub(r"\s+", " ", str(response or "").casefold()).strip()
    head = str(head or '').casefold().strip()
    if not text or not head:
        return False
    if "don't know the word" in text or "do not know the word" in text:
        # Most classic parsers quote or otherwise repeat the offending token.
        # If they do not, a one-word discovery probe still makes the head the
        # only plausible unknown token.
        return head in text or len(head.split()) == 1
    return False


# Purpose: Learn runtime verb support.
def _learn_runtime_verb_support(graph: dict[str, Any], action: str, response: str, *, parser_rejected: bool) -> None:
    """Handle learn runtime verb support for this stage of the Interactive Fiction pipeline."""
    commands = _ordered_grammar_commands(action)
    command = commands[0] if commands else str(action or '')
    head = (re.sub(r"\s+", " ", command).strip().casefold().split() or [''])[0]
    if not head or head in set(DIRECTIONS):
        return
    parser_verbs = _dictionary_verbs(graph)
    if head in parser_verbs:
        return
    confirmed, rejected, probed = _runtime_verb_sets(graph)
    if head in KNOWN_INTERACTION_VERBS:
        probed.add(head)
    if _unknown_word_rejection_for_head(response, head):
        rejected.add(head)
        confirmed.discard(head)
    elif not parser_rejected:
        # A normal game response proves the parser accepted the verb/form.
        confirmed.add(head)
        rejected.discard(head)
    analysis = graph.setdefault("analysis", {})
    analysis["runtime_confirmed_verbs"] = sorted(confirmed)
    analysis["runtime_rejected_verbs"] = sorted(rejected)
    analysis["runtime_verb_discovery_probed"] = sorted(probed)


# Purpose: Return at most one story-global generic verb discovery probe.
def _bounded_generic_verb_discovery_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Return at most one story-global generic verb discovery probe.

    This is the safety valve for parser behavior that static Z-machine analysis
    cannot recover. Each generic verb is tested at most once per story, and only
    against a currently visible object whose semantic role makes the verb
    plausible. It therefore cannot recreate the old verb \u00d7 noun \u00d7 state spam.
    """
    confirmed, rejected, probed = _runtime_verb_sets(graph)
    parser_verbs = _dictionary_verbs(graph)
    visible = [n for n in _visible_structural_objects(graph, probe) if str(n.get("semantic_role") or "") != "room"]
    role_verbs = SEMANTIC_ROLE_DISCOVERY_VERBS
    for node in visible[:12]:
        noun = _normalized_object_name(str(node.get("name") or ""))
        role = str(node.get("semantic_role") or "object")
        tags = {str(v) for v in node.get("semantic_tags", []) or []}
        if "device" in tags and role in {"object", "fixture", "supporter"}:
            role = "device"
        if not noun:
            continue
        for verb in role_verbs.get(role, role_verbs["object"]):
            head = verb.split()[0].casefold()
            if head in parser_verbs or head in confirmed or head in rejected or head in probed:
                continue
            if head not in KNOWN_INTERACTION_VERBS:
                continue
            if head in SECOND_OBJECT_REQUIRED_VERBS:
                # These require a second object/resource; let relationship-specific
                # generators discover them once another supported verb/form exists.
                continue
            return [f"{verb} {noun}"]
    return []


ORDERED_GRAMMAR_SEQUENCE_PREFIX = "__ordered_grammar_sequence__:"


# Purpose: Detect short chant-like runs of parser-defined zero-argument actions.
def _ordered_bare_grammar_sequences(graph: dict[str, Any]) -> list[list[str]]:
    """Detect short chant-like runs of parser-defined zero-argument actions.

    Consecutive action numbers alone are not enough: compilers place unrelated
    metacommands next to one another.  Require a run of at least three adjacent
    bare actions that also share their leading letter.  That is conservative
    lexical evidence of an intentional word family (for example a chant), while
    avoiding SAVE/SCORE/NOSCRIPT/SCRIPT-style accidental groupings.
    """
    grammar = next((n for n in graph.get("nodes", []) if n.get("type") == "parser_grammar"), None)
    if not grammar:
        return []
    bare: list[tuple[int, str]] = []
    for verb in grammar.get("verbs", []) or []:
        aliases = [str(v).casefold().strip() for v in verb.get("aliases", []) or [] if str(v).strip()]
        if not aliases:
            continue
        alias = aliases[0]
        if not re.fullmatch(r"[a-z][a-z0-9'-]{1,15}", alias):
            continue
        for line in verb.get("lines", []) or []:
            if (line.get("forms") or []) or (line.get("tokens") or []):
                continue
            action_number = int(line.get("action_number") or -1)
            if action_number >= 0:
                bare.append((action_number, alias))
    bare = sorted(set(bare))

    result: list[list[str]] = []
    run: list[tuple[int, str]] = []
    for pair in bare:
        same_family = (
            run
            and pair[0] == run[-1][0] + 1
            and pair[1][0] == run[-1][1][0]
        )
        if run and not same_family:
            if 3 <= len(run) <= 6:
                result.append([word for _, word in run])
            run = []
        run.append(pair)
    if 3 <= len(run) <= 6:
        result.append([word for _, word in run])
    return result


# Purpose: Handle ordered grammar action for this operation.
def _ordered_grammar_action(commands: list[str]) -> str:
    """Handle ordered grammar action for this stage of the Interactive Fiction pipeline."""
    return ORDERED_GRAMMAR_SEQUENCE_PREFIX + "|".join(commands)


# Purpose: Handle ordered grammar commands for this operation.
def _ordered_grammar_commands(action: str | None) -> list[str]:
    """Handle ordered grammar commands for this stage of the Interactive Fiction pipeline."""
    text = str(action or "")
    if not text.startswith(ORDERED_GRAMMAR_SEQUENCE_PREFIX):
        return [text] if text else []
    return [part.strip() for part in text[len(ORDERED_GRAMMAR_SEQUENCE_PREFIX):].split("|") if part.strip()]


# Purpose: Split one prose inventory sentence into individual carried objects.
def _split_inventory_list(value: str) -> list[str]:
    """Split one prose inventory sentence into individual carried objects.

    Some Inform games print ``You're carrying: a lamp, a bottle and some food``
    on one physical line.  Treating that tail as one noun polluted both the
    object ledger and the SVG with every historical inventory combination.
    Split only at top-level list punctuation/conjunctions; commas inside
    parenthetical state annotations remain attached to their object.
    """
    text = re.sub(r"\s+", " ", str(value or "")).strip(" .,:;!?\t")
    if not text:
        return []
    parts: list[str] = []
    start = 0
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
        if depth == 0:
            remainder = text[i:]
            match = re.match(r",\s+(?=(?:a|an|the|some)\s+)|\s+and\s+(?=(?:a|an|the|some)\s+)", remainder, flags=re.IGNORECASE)
            if match:
                part = text[start:i].strip(" ,")
                if part:
                    parts.append(part)
                i += match.end()
                start = i
                continue
        i += 1
    tail = text[start:].strip(" ,")
    if tail:
        parts.append(tail)
    return parts


# Purpose: Return transient carried-object state cues that affect gameplay capability.
def _inventory_state_markers(inventory_text: str) -> list[str]:
    """Return transient carried-object state cues that affect gameplay capability.

    Object identity intentionally strips annotations such as ``(providing light)``
    so inventory lists do not manufacture duplicate objects.  Traversal state is
    different: a lamp that is actively providing light is materially different
    from the same lamp switched off, just as an open container differs from a
    closed one.  Keep these short interpreter-authored annotations in the state
    and scheduler signatures without making them part of the object's name.
    """
    normalized = re.sub(r"\s+", " ", str(inventory_text or "")).casefold().strip()
    if not normalized:
        return []
    cue = re.compile(INVENTORY_STATE_ANNOTATION_PATTERN, flags=re.IGNORECASE)
    markers: list[str] = []
    for match in cue.finditer(normalized):
        value = re.sub(r"\s+", " ", match.group(1)).strip(" .,:;!?")
        if value and value not in markers:
            markers.append(value)
    return markers


# Purpose: Return exact carried-object phrases from one Frotz inventory report.
def _inventory_object_phrases(inventory_text: str) -> list[str]:
    """Return exact carried-object phrases from one Frotz inventory report.

    Two output shapes are common:

    * ``You're carrying: a lamp, some food and a small`` followed by a wrapped
      continuation such as ``bottle, inside which is some water``.  These lines
      are one prose sentence and must be joined before list splitting.
    * ``You're carrying:`` followed by one object per physical line.  Those
      continuation lines are independent list entries.

    Keeping this distinction here prevents terminal line wrapping from creating
    fake objects such as ``small``, ``inside`` or ``set of``.
    """
    raw_lines = [re.sub(r"\s+", " ", line).strip() for line in str(inventory_text or "").splitlines()]
    raw_lines = [line for line in raw_lines if line]
    if not raw_lines:
        return []

    result: list[str] = []

    # Purpose: Add the requested value.
    def add(value: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        value = value.strip(" .,:;!?\t")
        # Container-printing prose such as ``a bottle, inside which ...`` is
        # state/detail, not part of the object's parser identity.
        value = re.split(r",\s+(?:inside|in|on)\s+which\b", value, maxsplit=1, flags=re.IGNORECASE)[0]
        value = re.sub(r"^(?:a|an|the|some)\s+", "", value.strip(), flags=re.IGNORECASE)
        value = _normalized_object_name(value)
        tokens = re.findall(r"[a-z0-9]+", value.casefold()) if value else []
        fragment_only = {
            "small", "large", "little", "tiny", "big", "huge", "brass",
            "steel", "wicker", "rare", "many", "inside", "outside", "which",
        }
        bad_tail = {"of", "with", "in", "on", "inside", "outside", "and", "or"}
        if (
            value
            and len(value) <= 80
            and not (len(tokens) == 1 and tokens[0] in fragment_only)
            and not (tokens and tokens[-1] in bad_tail)
            and value.casefold() not in {item.casefold() for item in result}
        ):
            result.append(value)

    first = raw_lines[0]
    first_lower = first.casefold()
    if first_lower in EMPTY_INVENTORY_PHRASES:
        return []

    if first_lower.startswith(INVENTORY_PROSE_PREFIXES):
        tail = re.sub(r"^(?:you are|you\'re) carrying:?\s*", "", first, flags=re.IGNORECASE)
        continuation = raw_lines[1:]
        if tail:
            # A non-empty first-line tail means Frotz is printing a prose list.
            # Subsequent lines are terminal wrapping, not additional records.
            prose = " ".join([tail] + continuation)
            for phrase in _split_inventory_list(prose):
                add(phrase)
        else:
            # A bare ``You're carrying:`` header means Frotz is using its
            # one-object-per-line form.  Preserve each line, except that an
            # explicit container-detail continuation belongs to the prior row.
            pending = ""
            for line in continuation:
                # Frotz may append prompt/status text to the captured inventory
                # report (score/potential/move counters, quit prompts, etc.).
                # A prompt-prefixed line is a hard boundary, never a wrapped
                # continuation of the preceding carried object.  Without this
                # boundary ``A lamp`` + ``> Your potential ... in N moves``
                # becomes a brand-new fake inventory item every turn, which
                # falsely resets material-progress/stall detection forever.
                if line.lstrip().startswith(">"):
                    if pending:
                        for phrase in _split_inventory_list(pending):
                            add(phrase)
                    pending = ""
                    break
                # A new article-led line is a new object.  Anything else is a
                # width-wrap continuation of the preceding noun phrase: this
                # repairs ``a set of`` + ``keys`` and ``a small`` + ``bottle``
                # without ever admitting ``set of``/``small`` as identities.
                starts_object = bool(re.match(r"^(?:a|an|the|some)\s+", line, flags=re.IGNORECASE))
                if pending and not starts_object:
                    pending += " " + line
                    continue
                if pending:
                    for phrase in _split_inventory_list(pending):
                        add(phrase)
                pending = line
            if pending:
                for phrase in _split_inventory_list(pending):
                    add(phrase)
        return result

    # Defensive fallback for old checkpoint fragments that stored only the body
    # of an inventory report.  Treat each physical line conservatively.
    for line in raw_lines:
        for phrase in _split_inventory_list(line):
            add(phrase)
    return result


# Purpose: Identify compiler direction objects that are parser infrastructure, not room contents.
def _is_compiler_direction_object(node: dict[str, Any]) -> bool:
    """Return True for compiler-owned CompassDirection objects.

    Inform exposes north/south/east/west/etc. as ordinary Z-machine objects so
    the parser can resolve movement words.  They are grammar infrastructure,
    not physical objects present in whichever room description happens to say
    "east" or "west".  Treating those names as visible objects pollutes the
    logistics ledger and can create bogus object obligations that compete with
    ordinary geographic traversal.
    """
    classes = {str(value).casefold() for value in node.get("classes", []) or []}
    if "compassdirection" in classes:
        return True
    memberships = node.get("class_memberships", []) or []
    # Prefer the decoded class name above.  This fallback recognizes graphs
    # where class_memberships were preserved but the display class list was not.
    for candidate in node.get("class_membership_names", []) or []:
        if str(candidate).casefold() == "compassdirection":
            return True
    return False


# Purpose: Return graph objects that the current interpreter state visibly exposes.
def _visible_structural_objects(graph: dict[str, Any], probe: dict[str, Any]) -> list[dict[str, Any]]:
    """Return graph objects that the current interpreter state visibly exposes.

    Static graph names are authoritative, but compiler object names can contain
    qualifiers that are omitted from room prose (for example a graph object
    named ``Little Bird (caged)`` may be described simply as ``little bird``).
    Requiring every graph-name token to appear therefore creates a bad failure
    mode: the object is present in the graph and plainly described by the game,
    yet never enters TAKE or inventory-target action generation.

    Prefer an exact normalized phrase match.  If that fails, permit a partial
    graph-name match only when it contains a distinctive token unique to one
    structural object.  This keeps the graph authoritative without promoting
    generic prose words into objects.
    """
    observation_text = str(probe.get("observation") or "")
    inventory_text = str(probe.get("inventory_text") or "")
    text = f"{observation_text}\n{inventory_text}".casefold()
    text_tokens = re.findall(r"[a-z][a-z0-9'-]*", text)
    tokens = set(text_tokens)
    normalized_text = " " + " ".join(text_tokens) + " "

    # Partial structural-name matching exists for compiler qualifiers that are
    # not printed verbatim (for example ``Little Bird (caged)`` described as
    # ``little bird``).  Such a partial match must be grounded in a phrase the
    # runtime object extractor actually identified, not merely in an arbitrary
    # prose token somewhere in the room description.  Otherwise incidental
    # language can relocate a hidden object: ``Set into the dirt ...`` used to
    # make a structural ``set of keys`` look locally visible even though no keys
    # were present.  Exact/full-name matches below intentionally remain valid
    # against all visible text.
    room_name = _room_label(observation_text)
    object_phrase_tokens: set[str] = set()
    for phrase in _observed_objects(observation_text, room_name):
        object_phrase_tokens.update(re.findall(r"[a-z][a-z0-9'-]*", str(phrase).casefold()))
    for phrase in _inventory_object_phrases(inventory_text):
        object_phrase_tokens.update(re.findall(r"[a-z][a-z0-9'-]*", str(phrase).casefold()))
    stop = {
        "object", "the", "and", "with", "from", "into", "your", "you",
        "this", "that", "some", "small", "large", "little", "old", "new",
    }

    candidates: list[tuple[dict[str, Any], str, list[str]]] = []
    token_frequency: dict[str, int] = {}
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or node.get("semantic_role") == "room":
            continue
        if _is_compiler_direction_object(node):
            continue
        name = str(node.get("name") or "").strip()
        if not name or re.fullmatch(r"Object \d+", name):
            continue
        words = [
            w for w in re.findall(r"[a-z][a-z0-9'-]*", name.casefold())
            if len(w) >= 3 and w not in stop
        ]
        if not words:
            continue
        candidates.append((node, name, words))
        for word in set(words):
            token_frequency[word] = token_frequency.get(word, 0) + 1

    result: list[dict[str, Any]] = []
    for node, name, words in candidates:
        normalized_name_tokens = re.findall(r"[a-z][a-z0-9'-]*", name.casefold())
        normalized_name = " ".join(normalized_name_tokens)

        # Strongest evidence: the graph object's normalized name is literally
        # present in the interpreter's visible text.  Do not mistake explicit
        # negative-presence prose ("X is nowhere to be seen", "no X here") for
        # visibility merely because it contains the object's name.
        negative_presence = False
        if normalized_name:
            escaped_name = re.escape(normalized_name)
            negative_presence = bool(
                re.search(rf"\b{escaped_name}\s+is\s+nowhere\s+to\s+be\s+seen\b", normalized_text)
                or re.search(rf"\bno\s+{escaped_name}\s+(?:is\s+)?here\b", normalized_text)
                or re.search(rf"\b(?:cannot|can't)\s+see\s+(?:any\s+)?{escaped_name}\b", normalized_text)
            )
        if negative_presence:
            continue
        if normalized_name and f" {normalized_name} " in normalized_text:
            result.append(node)
            continue

        present = [word for word in words if word in tokens]
        if not present:
            continue

        # Normal case: every meaningful graph-name token is visible.
        if len(present) == len(words):
            result.append(node)
            continue

        # Compiler names sometimes add state/qualifier words not printed in
        # prose.  A unique distinctive token is enough to associate the prose
        # with that one graph object, but only if at least half of its meaningful
        # name survives.  This is what lets a known Little Bird remain
        # actionable even when the compiler decorates its internal name.
        unique_present = [
            word for word in present
            if token_frequency.get(word, 0) == 1 and word in object_phrase_tokens
        ]
        if unique_present and len(present) * 2 >= len(words):
            result.append(node)

    return result

# Purpose: Return parser-safe names for observation-only objects shown in the graph.
def _observed_action_target_names(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Return parser-safe names for observation-only objects shown in the graph.

    The semantic graph intentionally promotes conservative LOOK-text mentions even
    when no Z-object can be matched. Gameplay must honor the same evidence: if an
    object is visible enough to appear on the graph, it is owed local interaction
    before the crawler travels away. Prefer a short dictionary noun so descriptive
    prose such as ``a tiny little plant in the pit, murmuring ...`` becomes the
    parser-safe target ``plant`` rather than an unusable sentence fragment.
    """
    observation = str(probe.get("observation") or "")
    room = _room_label(observation)
    dictionary = set(_dictionary_words(graph))
    stop = RUNTIME_OBJECT_DESCRIPTOR_WORDS
    out: list[str] = []
    for raw in _observed_objects(observation, room):
        phrase = re.sub(r"\([^)]*\)", " ", str(raw or ""))
        phrase = phrase.split(",", 1)[0]
        phrase = re.sub(
            r"\s+(?:in|on|at|near|beside|by)\s+(?:the|a|an)\s+.+$",
            "", phrase, flags=re.IGNORECASE,
        )
        phrase = _normalized_object_name(phrase)
        if not phrase:
            continue
        tokens = re.findall(r"[a-z][a-z0-9'-]*", phrase.casefold())
        preferred = ""
        for token in reversed(tokens):
            if token in stop or len(token) < 3:
                continue
            if not dictionary or token in dictionary:
                preferred = token
                break
        # Prefer the canonical graph object name when this observed noun maps
        # uniquely back to a structural object.  The graph may know a parser-
        # precise name such as ``little bird`` while LOOK prose contains a
        # decorated phrase such as ``a cheerful little bird``.  Sending only
        # the reduced noun (``bird``) needlessly throws away that precision.
        # Fall back to the short observed alias only when structural identity is
        # genuinely ambiguous or absent.
        name = preferred or phrase
        if preferred:
            structural_matches: list[str] = []
            for node in graph.get("nodes", []):
                if node.get("type") != "object" or node.get("semantic_role") == "room":
                    continue
                structural_name = _normalized_object_name(str(node.get("name") or ""))
                if not structural_name:
                    continue
                structural_tokens = set(re.findall(r"[a-z][a-z0-9'-]*", structural_name))
                if preferred not in structural_tokens:
                    continue
                # Require visible evidence for the candidate name as well.  A
                # unique noun in the current prose is enough when compiler
                # qualifiers differ, but do not resolve to an unrelated hidden
                # object elsewhere in the static object table.
                visible_tokens = set(re.findall(r"[a-z][a-z0-9'-]*", phrase.casefold()))
                meaningful = {
                    token for token in structural_tokens
                    if token not in {"the", "a", "an", "some", "small", "large", "little", "old", "new"}
                }
                if meaningful and not (meaningful & visible_tokens):
                    continue
                structural_matches.append(structural_name)
            unique_matches = []
            for candidate in structural_matches:
                if candidate not in unique_matches:
                    unique_matches.append(candidate)
            if len(unique_matches) == 1:
                name = unique_matches[0]
        name = _acquisition_target_name(name)
        if name and all(not _name_matches(name, prior) for prior in out):
            out.append(name)
    return out

# Purpose: Derive a compact, player-visible noun frontier for parser probing.
def _candidate_nouns(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Derive a compact, player-visible noun frontier for parser probing."""
    observation = str(probe.get("observation") or "")
    inventory_text = str(probe.get("inventory_text") or "")
    room_name = _room_label(observation)
    visible_text = f"{observation}\n{inventory_text}".casefold()
    tokens = re.findall(r"[a-z][a-z0-9'-]*", visible_text)
    token_set = set(tokens)
    dictionary = set(_dictionary_words(graph))
    result: list[str] = []
    stopwords = RUNTIME_PROSE_STOPWORDS

    # Purpose: Add the requested value.
    def add(value: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        value = re.sub(r"\s+", " ", value.casefold()).strip(" .,:;!?\t")
        if not value or len(value) > 80 or len(value.split()) > 12:
            return
        if value in stopwords:
            return
        if len(value.split()) == 1 and len(value) < 3:
            return
        if value not in result:
            result.append(value)

    # Explicitly rendered objects and carried objects are the strongest nouns.
    for phrase in _observed_objects(observation, room_name):
        add(phrase)
        for word in re.findall(r"[a-z][a-z0-9'-]*", phrase.casefold()):
            if word not in stopwords and len(word) >= 3 and (not dictionary or word in dictionary):
                add(word)

    for phrase in _inventory_object_phrases(inventory_text):
        add(phrase)
        for word in re.findall(r"[a-z][a-z0-9'-]*", phrase.casefold()):
            if word not in stopwords and len(word) >= 3 and (not dictionary or word in dictionary):
                add(word)

    # Preserve useful static short names only when all meaningful words are
    # actually visible.  Hidden object-table entries never enter the frontier.
    for node in _visible_structural_objects(graph, probe):
        add(str(node.get("name") or ""))

    # Inform noun flags can promote nouns embedded in prose (for example
    # "grate" in "a strong steel grate"), but keep only visible non-stopwords.
    visible_dictionary_nouns = [
        word for word in _dictionary_nouns(graph)
        if len(word) >= 3 and word not in stopwords and word in token_set
    ]
    for word in sorted(visible_dictionary_nouns, key=lambda v: (-len(v), v))[:16]:
        add(word)

    return result
