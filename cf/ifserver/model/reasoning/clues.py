# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Extracts durable clues, associates them with objectives, and tracks evidence-backed hypotheses.
# This module is part of the reasoning layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Durable clue extraction and puzzle association.

This module does not contain story solutions. It records the game's own prose,
extracts useful noun/verb evidence, and links that evidence to currently known
puzzles/objectives by lexical and location overlap.
"""
from __future__ import annotations
import hashlib
import re
from typing import Any

CLUE_MODEL_SCHEMA = "cinterforge.if.clues.v3-model"
CLUE_HISTORY_SCHEMA = "cinterforge.if.clue-history.v5-model"

from ..language.vocabulary import (
    ACTOR_BLOCKING_PHRASES,
    BLOCKING_EVIDENCE_PHRASES,
    CATALOG_REQUIREMENT_PHRASES,
    CHARACTER_NOUNS,
    CLIMBABLE_PLANT_NOUNS,
    CLUE_INSTRUCTION_PATTERNS,
    CLUE_HYPOTHESIS_VERB_ROLE_HINTS,
    CLUE_STOPWORDS,
    CONTAINER_NOUNS,
    CURRENCY_NOUNS,
    DARKNESS_REQUIRED_PHRASES,
    DEAD_BATTERY_PHRASES,
    DIALOGUE_EXPLICIT_PATTERNS,
    FIXTURE_NOUNS,
    FOOD_NOUNS,
    FRESH_BATTERY_PHRASES,
    IMMOBILE_OR_REQUIREMENT_PHRASES,
    LIGHT_NOUNS,
    KNOWN_INTERACTION_VERBS,
    LIQUID_NOUNS,
    PLANT_NOUNS,
    PORTAL_BLOCKED_PHRASES,
    PORTAL_NOUNS,
    POWER_BATTERY_EVIDENCE_PHRASES,
    POWER_DEPLETION_PHRASES,
    TOOL_NOUNS,
    TREASURE_NOUNS,
    VALUE_REQUIREMENT_TERMS,
    VEHICLE_NOUNS,
    WEAPON_NOUNS,
    WEARABLE_NOUNS,
)

_STOPWORDS = CLUE_STOPWORDS

# Purpose: Handle norm for this operation.
def _norm(text: Any) -> str:
    """Handle norm for this stage of the Interactive Fiction pipeline."""
    return re.sub(r"\\s+", " ", str(text or "")).strip()

# Purpose: Handle tokens for this operation.
# Purpose: Remove interpreter/session chrome before prose can become semantic clue evidence.
def _clean_clue_source_text(text: Any) -> str:
    """Handle clean clue source text for this stage of the Interactive Fiction pipeline."""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    # Inventory/status probes are already represented structurally elsewhere.
    # Once an inventory heading begins, discard that tail rather than letting
    # carried objects manufacture fake clue connections.
    raw = re.split(r"(?i)\b(?:you're carrying|you are carrying|you have):", raw, maxsplit=1)[0]
    # Remove SAVE/RESTORE dialogue and score/status snapshots from historical
    # dfrotz transcripts. These are interpreter mechanics, never story clues.
    raw = re.sub(r"(?i)>?\s*please enter a filename\s*\[[^\]]*\]\s*:?", " ", raw)
    raw = re.sub(r"(?i)\bscore:\s*-?\d+\s+moves:\s*\d+\b", " ", raw)
    raw = re.sub(r"(?i)\bcommand:\s*[^\n]+", " ", raw)
    return _norm(raw)


def _tokens(text: str) -> list[str]:
    """Handle tokens for this stage of the Interactive Fiction pipeline."""
    return [t for t in re.findall(r"[a-z][a-z0-9'-]*", text.casefold()) if len(t) >= 3 and t not in _STOPWORDS]

# Purpose: Return noun-like terms plus command-like verbs literally present in prose.
def extract_clue_terms(text: str, known_verbs) -> tuple[list[str], list[str]]:
    """Return noun-like terms plus command-like verbs literally present in prose.

    Known semantic verbs are harvested anywhere. Unknown verbs are admitted only
    by command-shaped language: explicit instructions ("you must WHISPER") or a
    sentence-start imperative with an object determiner ("Whisper the word").
    This lets the game's own prose teach new verbs without treating every prose
    word as a command candidate.
    """
    normalized = _norm(text)
    words = _tokens(normalized)
    verbs: list[str] = []
    verb_set = {str(v).casefold() for v in known_verbs}
    for word in words:
        if word in verb_set and word not in verbs:
            verbs.append(word)

    # Explicit instruction syntax can introduce a story-specific verb that is
    # absent from the generic semantic vocabulary.
    instruction_patterns = CLUE_INSTRUCTION_PATTERNS
    for pattern in instruction_patterns:
        for match in re.finditer(pattern, normalized.casefold()):
            candidate = match.group(1)
            if candidate not in _STOPWORDS and candidate not in verbs:
                verbs.append(candidate)

    # Unknown story-specific verbs are not guessed from ordinary sentence
    # grammar. If they are real parser commands, the Z8/parser scrape supplies
    # them; if prose introduces them outside that metadata, require an explicit
    # instruction pattern above. This prevents descriptions such as "Above the
    # pit..." from turning ABOVE into a solver command.

    verb_members = set(verbs)
    nouns = []
    for word in words:
        if word not in verb_members and word not in nouns:
            nouns.append(word)
    return nouns[:80], verbs[:40]


# Purpose: Extract phrases the game plausibly intends the player to SAY.
def extract_dialogue_phrases(text: str) -> list[str]:
    """Extract phrases the game plausibly intends the player to SAY.

    We preserve quoted text and conspicuous incantation-like uppercase runs.
    This is evidence extraction only; dialogue_candidates() still gates where
    each phrase may be attempted.
    """
    raw = str(text or "")
    phrases: list[str] = []

    # Quotation alone does *not* mean "say this". Signs and books routinely
    # quote instructions ("Stop! Pay troll!") that should be interpreted as
    # clues, not recited. Spoken candidates come only from incantation-like
    # typography below or explicit SAY/SPEAK/WORD/PHRASE instructions.

    # IF incantations are often printed as conspicuous uppercase word sequences
    # without quotation marks. Require at least two words so ordinary initials
    # and room headings do not become SAY spam.
    for m in re.finditer(r'\b[A-Z]{2,}(?:[\s,;:!?.-]+[A-Z]{2,}){1,7}\b', raw):
        phrase = _norm(re.sub(r'[,;:!?.]+$', '', m.group(0)))
        words = re.findall(r"[A-Za-z][A-Za-z'-]*", phrase)
        lowered = [word.casefold() for word in words]
        # Reject ordinary headings such as "HALL OF MISTS". Incantation-like
        # runs are short, content-heavy words rather than title connectors.
        if (
            2 <= len(words) <= 8
            and all(len(word) <= 7 for word in words)
            and not any(word in _STOPWORDS for word in lowered)
            and phrase not in phrases
        ):
            phrases.append(phrase)

    # Explicit prose such as SAY "X" or "the magic word is X". Prefer
    # quoted payloads so surrounding instructions are never swallowed into the
    # phrase. Unquoted forms stop at punctuation.
    explicit_patterns = DIALOGUE_EXPLICIT_PATTERNS
    for pattern in explicit_patterns:
        for m in re.finditer(pattern, raw, flags=re.I):
            phrase = _norm(m.group(1)).strip('"\u201d')
            if phrase and len(_tokens(phrase)) >= 1 and phrase not in phrases:
                phrases.append(phrase)

    # Prefer the longest version when two extraction strategies return a
    # strict prefix/subphrase of the same incantation.
    pruned: list[str] = []
    for phrase in sorted(phrases, key=lambda v: (-len(v), v.casefold())):
        phrase_l = phrase.casefold()
        if any(phrase_l != prior.casefold() and phrase_l in prior.casefold() for prior in pruned):
            continue
        pruned.append(phrase)
    return pruned[:16]


# Purpose: Handle puzzle text for this operation.
def _puzzle_text(puzzle: dict[str, Any]) -> str:
    """Handle puzzle text for this stage of the Interactive Fiction pipeline."""
    return " ".join(str(puzzle.get(k) or "") for k in (
        "name","location","blocks","evidence","action","object_name","kind","category"
    )).casefold()

# Purpose: Handle objective text for this operation.
def _objective_text(obj: dict[str, Any]) -> str:
    """Handle objective text for this stage of the Interactive Fiction pipeline."""
    return " ".join(str(obj.get(k) or "") for k in (
        "name","location","source_room_name","target_room_name","kind","objective_type"
    )).casefold()


# Vocabulary-defined noun families used to decide which prose nouns are worth
# persisting as solver concepts. Structural object names are added dynamically
# below, so this remains generic across stories.
_SEMANTIC_CLUE_NOUNS = {
    str(value).casefold().strip()
    for family in (
        CHARACTER_NOUNS, CLIMBABLE_PLANT_NOUNS, CONTAINER_NOUNS, CURRENCY_NOUNS,
        FIXTURE_NOUNS, FOOD_NOUNS, LIGHT_NOUNS, LIQUID_NOUNS, PLANT_NOUNS,
        PORTAL_NOUNS, TOOL_NOUNS, TREASURE_NOUNS, VEHICLE_NOUNS, WEAPON_NOUNS,
        WEARABLE_NOUNS, VALUE_REQUIREMENT_TERMS,
    )
    for value in family
    if str(value).strip()
}

# Purpose: Return only nouns that connect prose to structural objects, objectives, or vocabulary semantic classes.
def _semantic_clue_nouns(graph: dict[str, Any], nouns: list[str], source_object: str = "") -> list[str]:
    """Handle semantic clue nouns for this stage of the Interactive Fiction pipeline."""
    wanted = set(_SEMANTIC_CLUE_NOUNS)
    for node in graph.get("nodes", []) or []:
        if node.get("type") != "object" or str(node.get("semantic_role") or "").casefold() == "room":
            continue
        wanted.update(_tokens(str(node.get("name") or "")))
    wanted.update(_tokens(source_object))
    return [noun for noun in nouns if noun in wanted][:20]


# Purpose: Collapse prose conditions into a tiny set of vocabulary-backed relation concepts.
def _semantic_clue_relations(text: str) -> list[str]:
    """Handle semantic clue relations for this stage of the Interactive Fiction pipeline."""
    normalized = _norm(text).casefold()
    relations: list[str] = []

    def contains_any(values) -> bool:
        """Handle contains any for this stage of the Interactive Fiction pipeline."""
        return any(str(value).casefold().strip() in normalized for value in values if str(value).strip())

    strong_block_phrases = [
        value for value in (*BLOCKING_EVIDENCE_PHRASES, *ACTOR_BLOCKING_PHRASES, *PORTAL_BLOCKED_PHRASES)
        if " " in str(value).strip()
    ]
    explicit_block_state = bool(
        re.search(r"\b(?:locked|closed|blocked|barred)\b", normalized)
        and re.search(r"\b(?:door|gate|grate|passage|way|path|exit|entrance|portal|bridge)\b", normalized)
    )
    if contains_any(strong_block_phrases) or explicit_block_state:
        relations.append("BLOCKS")
    if contains_any(CATALOG_REQUIREMENT_PHRASES) or contains_any(IMMOBILE_OR_REQUIREMENT_PHRASES):
        relations.append("REQUIRES")
    if contains_any(DARKNESS_REQUIRED_PHRASES):
        relations.append("DARKNESS")
    power_context = any(token in normalized for token in ("battery", "batteries", "power", "lamp", "lantern", "light"))
    if power_context and (
        contains_any(POWER_BATTERY_EVIDENCE_PHRASES)
        or contains_any(POWER_DEPLETION_PHRASES)
        or contains_any(DEAD_BATTERY_PHRASES)
        or contains_any(FRESH_BATTERY_PHRASES)
    ):
        relations.append("POWER")
    value_context = bool(
        re.search(r"\b(?:pay|payment|buy|sell|trade|exchange|spend|offer|give|insert|coin slot|vending|price|cost|worth)\b", normalized)
    )
    if value_context and contains_any(VALUE_REQUIREMENT_TERMS):
        relations.append("VALUE")
    return relations[:8]


# Purpose: Return structural semantic roles explicitly connected to one compact clue.
def _semantic_clue_roles(graph: dict[str, Any], nouns: list[str], source_object: str = "") -> list[str]:
    """Handle semantic clue roles for this stage of the Interactive Fiction pipeline."""
    noun_set = set(nouns)
    source_l = _norm(source_object).casefold()
    roles: list[str] = []
    for node in graph.get("nodes", []) or []:
        if node.get("type") != "object":
            continue
        name = _norm(node.get("name"))
        name_tokens = set(_tokens(name))
        if not (name_tokens & noun_set) and (not source_l or name.casefold() != source_l):
            continue
        role = str(node.get("semantic_role") or "object").casefold().strip()
        if role and role not in roles:
            roles.append(role)
        for tag in node.get("semantic_tags", []) or []:
            value = str(tag).casefold().strip()
            if value and value not in roles:
                roles.append(value)
    return roles[:12]


# Purpose: Keep a short supporting excerpt around the semantic terms instead of an entire transcript.
def _compact_clue_excerpt(text: str, terms: list[str], *, limit: int = 360) -> str:
    """Handle compact clue excerpt for this stage of the Interactive Fiction pipeline."""
    normalized = _norm(text)
    if len(normalized) <= limit:
        return normalized
    lower = normalized.casefold()
    positions = [lower.find(term.casefold()) for term in terms if term and lower.find(term.casefold()) >= 0]
    center = min(positions) if positions else 0
    start = max(0, center - limit // 3)
    end = min(len(normalized), start + limit)
    start = max(0, end - limit)
    excerpt = normalized[start:end].strip()
    if start > 0:
        excerpt = "\u2026 " + excerpt
    if end < len(normalized):
        excerpt += " \u2026"
    return excerpt


# Purpose: Isolate the small clause/window containing vocabulary-backed clue signal.
def _clue_signal_excerpt(text: str) -> str:
    """Handle clue signal excerpt for this stage of the Interactive Fiction pipeline."""
    normalized = _norm(text)
    lower = normalized.casefold()
    positions: list[int] = []
    phrase_families = (
        BLOCKING_EVIDENCE_PHRASES, ACTOR_BLOCKING_PHRASES, PORTAL_BLOCKED_PHRASES,
        CATALOG_REQUIREMENT_PHRASES, IMMOBILE_OR_REQUIREMENT_PHRASES,
        DARKNESS_REQUIRED_PHRASES, POWER_BATTERY_EVIDENCE_PHRASES,
        DEAD_BATTERY_PHRASES, FRESH_BATTERY_PHRASES,
    )
    for family in phrase_families:
        for phrase in family:
            value = str(phrase).casefold().strip()
            if value:
                pos = lower.find(value)
                if pos >= 0:
                    positions.append(pos)
    for pattern in CLUE_INSTRUCTION_PATTERNS:
        for match in re.finditer(pattern, lower):
            positions.append(match.start())
    for pattern in DIALOGUE_EXPLICIT_PATTERNS:
        for match in re.finditer(pattern, normalized, flags=re.I):
            positions.append(match.start())

    semantic_verbs = [
        str(value).casefold().strip()
        for value in CLUE_HYPOTHESIS_VERB_ROLE_HINTS.keys()
        if str(value).strip()
    ]
    semantic_alt = "|".join(re.escape(value) for value in sorted(semantic_verbs, key=len, reverse=True))
    if semantic_alt:
        # Quoted command/prompt language: "Pay troll", plant murmuring
        # "Water, water", inscriptions, etc.
        for quote in re.finditer(r'["\u201c]([^"\u201d\n]{1,180})(?:["\u201d]|$)', normalized):
            if re.search(rf"\b(?:{semantic_alt})\b", quote.group(1), flags=re.I):
                start = max(0, quote.start() - 140)
                end = min(len(normalized), quote.end() + 140)
                return normalized[start:end].strip()
        # Modal/pronoun instructions such as "you could climb down it".
        for match in re.finditer(
            rf"\b(?:can|could|must|should|need to|have to|might be able to)\s+(?:probably\s+)?(?:{semantic_alt})\b",
            lower,
        ):
            positions.append(match.start())
    if not positions:
        return ""
    center = min(positions)
    start = max(0, center - 140)
    end = min(len(normalized), center + 340)
    # Keep the preceding context because pronoun instructions ("climb down
    # it") need their antecedent object ("stalactite"). Bound only the tail.
    next_marks = [pos for pos in (normalized.find(".", center), normalized.find("!", center), normalized.find("?", center)) if pos >= 0]
    if next_marks:
        nearest = min(next_marks)
        if nearest - center <= 360:
            end = nearest + 1
    return normalized[start:end].strip()


# Purpose: Produce the compact vocabulary/system connection that uniquely identifies a useful clue.
def _compact_clue_semantics(
    graph: dict[str, Any], *, text: str, known_verbs, source_object: str = ""
) -> dict[str, Any]:
    """Handle compact clue semantics for this stage of the Interactive Fiction pipeline."""
    raw_nouns, extracted_verbs = extract_clue_terms(text, known_verbs)
    # Parser dictionaries contain noun/verb homonyms (PLANT is both). The clue
    # model is relational, so independently recover semantic noun concepts from
    # all text tokens rather than letting verb classification erase the object.
    nouns = _semantic_clue_nouns(
        graph, list(dict.fromkeys([*raw_nouns, *_tokens(text)])), source_object
    )
    semantic_verbs = {
        str(value).casefold().strip()
        for value in CLUE_HYPOTHESIS_VERB_ROLE_HINTS.keys()
        if str(value).strip()
    }
    # Preserve story-specific verbs only when they were introduced by explicit
    # instruction syntax rather than merely appearing in the parser dictionary.
    explicit_verbs: set[str] = set()
    normalized_l = _norm(text).casefold()
    for pattern in CLUE_INSTRUCTION_PATTERNS:
        explicit_verbs.update(
            str(match.group(1)).casefold().strip()
            for match in re.finditer(pattern, normalized_l)
            if str(match.group(1)).strip()
        )
    verbs = [
        verb for verb in extracted_verbs
        if verb in semantic_verbs or verb in explicit_verbs
    ][:12]
    phrases = extract_dialogue_phrases(text)
    relations = _semantic_clue_relations(text)
    roles = _semantic_clue_roles(graph, nouns, source_object)
    concepts = list(dict.fromkeys([
        *(verb.upper() for verb in verbs),
        *(noun.upper() for noun in nouns),
        *relations,
        *(role.upper() for role in roles),
    ]))[:40]
    excerpt = _compact_clue_excerpt(text, [*verbs, *nouns, *relations], limit=180)
    return {
        "nouns": nouns[:20],
        "verbs": verbs[:12],
        "phrases": phrases[:8],
        "relations": relations,
        "roles": roles,
        "concepts": concepts,
        "explicit_verbs": sorted(explicit_verbs),
        "evidence": excerpt,
    }


# Purpose: Associate a clue with candidate puzzles/objectives using explainable overlap.
def link_clue(graph: dict[str, Any], clue: dict[str, Any]) -> None:
    """Associate a clue with candidate puzzles/objectives using explainable overlap."""
    terms = (
        set(clue.get("nouns", []))
        | set(clue.get("verbs", []))
        | {str(value).casefold() for value in clue.get("relations", []) or []}
    )
    room_id = str(clue.get("room_id") or "")
    puzzle_links = []
    for puzzle in graph.get("puzzles", []) or []:
        if str(puzzle.get("status") or "") == "solved":
            continue
        score = 0
        why = []
        if room_id and room_id == str(puzzle.get("source_room_id") or ""):
            score += 5; why.append("same_room")
        ptext = _puzzle_text(puzzle)
        overlap = sorted(t for t in terms if len(t) >= 3 and re.search(rf"\\b{re.escape(t)}\\b", ptext))
        if overlap:
            score += min(8, len(overlap) * 2); why.append("terms:" + ",".join(overlap[:6]))
        if score:
            puzzle_links.append({"puzzle_id": str(puzzle.get("id") or ""), "score": score, "why": why})
    puzzle_links.sort(key=lambda r: (-r["score"], r["puzzle_id"]))

    objective_links = []
    for obj in graph.get("discovery_objectives", []) or []:
        if str(obj.get("status") or "") == "discovered":
            continue
        score = 0
        why = []
        if room_id and room_id in {
            str(obj.get("source_room_id") or ""), str(obj.get("origin_room_id") or "")
        }:
            score += 4; why.append("same_room")
        otext = _objective_text(obj)
        overlap = sorted(t for t in terms if len(t) >= 3 and re.search(rf"\\b{re.escape(t)}\\b", otext))
        if overlap:
            score += min(8, len(overlap) * 2); why.append("terms:" + ",".join(overlap[:6]))
        if score:
            objective_links.append({"objective_id": str(obj.get("id") or ""), "score": score, "why": why})
    objective_links.sort(key=lambda r: (-r["score"], r["objective_id"]))

    clue["candidate_puzzles"] = puzzle_links[:12]
    clue["candidate_objectives"] = objective_links[:12]

# Purpose: Record one compact semantic clue rather than another copy of transcript prose.
def record_clue(
    graph: dict[str, Any], *, room_id: str, room_name: str, state: str,
    action: str, text: str, source_kind: str, known_verbs, source_object: str = ""
) -> dict[str, Any] | None:
    """Record clue as durable semantic/runtime evidence."""
    text = _clean_clue_source_text(text)
    if not text or len(text) < 3:
        return None

    semantic_action_heads = {
        str(value).casefold().strip()
        for value in CLUE_HYPOTHESIS_VERB_ROLE_HINTS.keys()
        if str(value).strip()
    }
    action_head = _norm(action).casefold().split(" ", 1)[0] if _norm(action) else ""
    signal_excerpt = _clue_signal_excerpt(text)
    prose_history_kind = source_kind in {"room", "room_history", "transition_response_history"}
    # Historical prose is useful only when it contains a semantic relation or
    # explicit instruction. A transition created by a semantic interaction may
    # also contribute its own response, but ordinary movement/LOOK history does
    # not become clue memory.
    if prose_history_kind and not signal_excerpt and not (
        source_kind == "transition_response_history" and action_head in semantic_action_heads
    ):
        return None
    semantic_text = signal_excerpt or text
    semantic = _compact_clue_semantics(
        graph, text=semantic_text, known_verbs=known_verbs, source_object=source_object
    )
    nouns = list(semantic["nouns"])
    verbs = list(semantic["verbs"])
    phrases = list(semantic["phrases"])
    relations = list(semantic["relations"])
    roles = list(semantic["roles"])

    # A readable sign/inscription can encode an incantation without literally
    # saying "say". Only admit quoted text when every word is itself a
    # parser-known command word: "Fee fie foe foo [sic]" qualifies, while
    # ordinary quoted prose such as "Stop! Pay troll!" does not.
    known_command_words = {str(v).casefold().strip() for v in known_verbs if str(v).strip()}
    if source_kind == "readable":
        for match in re.finditer(r'["\u201c]([^"\u201d\n]{1,140})(?:["\u201d]|$)', text):
            payload = re.sub(r"\[[^\]]{1,32}\]", " ", match.group(1))
            words = re.findall(r"[A-Za-z][A-Za-z'-]*", payload)
            lowered = [word.casefold() for word in words]
            if 3 <= len(words) <= 8 and all(word in known_command_words for word in lowered):
                phrase = _norm(" ".join(words))
                if phrase and phrase not in phrases:
                    phrases.append(phrase)

    # A clue is now a connection, not prose storage.  Nouns by themselves are
    # descriptions; retain a durable clue only when the game connects them to
    # an actionable verb, relation, dialogue phrase, or a readable instruction.
    explicit_verbs = list(semantic.get("explicit_verbs") or [])
    if not verbs and not phrases and not relations:
        return None
    if not nouns and not source_object and not phrases:
        return None
    if (
        prose_history_kind
        and not signal_excerpt
        and not relations
        and not phrases
        and not explicit_verbs
        and action_head not in semantic_action_heads
    ):
        return None

    semantic_basis = "|".join([
        str(room_id or ""),
        _norm(source_object).casefold(),
        ",".join(sorted(set(verbs))),
        ",".join(sorted(set(nouns))),
        ",".join(sorted(set(relations))),
        ",".join(sorted(set(roles))),
        ",".join(sorted(_norm(value).casefold() for value in phrases)),
    ])
    digest = hashlib.sha1(semantic_basis.encode("utf-8", "ignore")).hexdigest()[:16]
    memory = graph.setdefault("analysis", {}).setdefault("clue_memory", {
        "schema": CLUE_MODEL_SCHEMA, "clues": {}, "order": []
    })
    memory["schema"] = CLUE_MODEL_SCHEMA
    clues = memory.setdefault("clues", {})

    evidence = str(semantic.get("evidence") or "")[:360]
    if digest in clues:
        rec = clues[digest]
        rec["seen_count"] = int(rec.get("seen_count") or 1) + 1
        samples = list(rec.get("evidence_samples") or [])
        if evidence and evidence not in samples:
            samples.append(evidence)
            rec["evidence_samples"] = [str(v)[:180] for v in samples[-2:]]
        source_kinds = list(rec.get("source_kinds") or [])
        if source_kind and source_kind not in source_kinds:
            source_kinds.append(source_kind)
        rec["source_kinds"] = source_kinds[-8:]
        actions = list(rec.get("actions") or [])
        if action and action not in actions:
            actions.append(action)
        rec["actions"] = actions[-8:]
        return rec

    # Verbs literally present in game prose become admissible puzzle-solving
    # vocabulary. This is separate from runtime-confirmed parser support because
    # an exploratory generic probe may be accepted by the parser without ever
    # being suggested by the game's own clues.
    observed_verbs = {
        str(v).casefold().strip()
        for v in graph.setdefault("analysis", {}).get("response_observed_verbs", [])
        if str(v).strip()
    }
    observed_verbs.update(str(v).casefold().strip() for v in verbs if str(v).strip())
    graph["analysis"]["response_observed_verbs"] = sorted(observed_verbs)

    concepts = list(dict.fromkeys([
        *(str(v).upper() for v in verbs),
        *(str(v).upper() for v in nouns),
        *(str(v).upper() for v in relations),
    ]))[:32]
    rec = {
        "id": f"clue:{digest}",
        "room_id": room_id or None,
        "room": room_name,
        "state": state or None,
        "action": action,
        "actions": [action] if action else [],
        "source_kind": source_kind,
        "source_kinds": [source_kind] if source_kind else [],
        "source_object": source_object or None,
        # Raw interpreter prose belongs in Session history.  The semantic clue
        # keeps only a tiny provenance excerpt for human audit/debugging.
        "evidence": evidence[:180],
        "evidence_samples": [evidence[:180]] if evidence else [],
        "nouns": nouns[:20],
        "verbs": verbs[:12],
        "phrases": phrases[:8],
        "relations": relations[:8],
        "roles": roles[:12],
        "concepts": concepts,
        "seen_count": 1,
    }
    clues[digest] = rec
    memory.setdefault("order", []).append(digest)
    link_clue(graph, rec)
    graph.setdefault("analysis", {})["clue_hypotheses_dirty"] = True
    return rec


# Purpose: Collapse legacy prose-heavy clue memory into the compact semantic v3 model representation once.
def _migrate_clue_memory_to_semantic_v3(graph: dict[str, Any], known_verbs) -> dict[str, int]:
    """Handle migrate clue memory to semantic v3 for this stage of the Interactive Fiction pipeline."""
    analysis = graph.setdefault("analysis", {})
    memory = analysis.get("clue_memory") or {}
    if str(memory.get("schema") or "") == CLUE_MODEL_SCHEMA:
        return {"before": len(memory.get("clues") or {}), "after": len(memory.get("clues") or {})}

    old_records = [
        rec for rec in (memory.get("clues") or {}).values()
        if isinstance(rec, dict)
    ]
    analysis["clue_memory"] = {
        "schema": CLUE_MODEL_SCHEMA,
        "clues": {},
        "order": [],
    }
    kept = 0
    for rec in old_records:
        text = str(rec.get("evidence") or rec.get("text") or "")
        if not text:
            continue
        new_rec = record_clue(
            graph,
            room_id=str(rec.get("room_id") or ""),
            room_name=str(rec.get("room") or ""),
            state=str(rec.get("state") or ""),
            action=str(rec.get("action") or ""),
            text=text,
            source_kind=str(rec.get("source_kind") or "legacy"),
            known_verbs=known_verbs,
            source_object=str(rec.get("source_object") or ""),
        )
        if new_rec is not None:
            new_rec["seen_count"] = max(
                int(new_rec.get("seen_count") or 1),
                int(rec.get("seen_count") or 1),
            )
            kept += 1

    analysis["clue_hypotheses_dirty"] = True
    analysis["clue_compaction"] = {
        "schema": "cinterforge.if.clue-compaction.v1",
        "before": len(old_records),
        "after": len((analysis.get("clue_memory") or {}).get("clues") or {}),
    }
    return {
        "before": len(old_records),
        "after": len((analysis.get("clue_memory") or {}).get("clues") or {}),
    }


# Purpose: Handle relink all clues for this operation.
def relink_all_clues(graph: dict[str, Any]) -> None:
    """Handle relink all clues for this stage of the Interactive Fiction pipeline."""
    memory = (graph.get("analysis") or {}).get("clue_memory") or {}
    for rec in (memory.get("clues") or {}).values():
        if isinstance(rec, dict):
            link_clue(graph, rec)


# Purpose: Return clue-grounded SAY/TELL/ASK candidates for the current context.
def dialogue_candidates(
    graph: dict[str, Any], *, room_id: str, visible_names: list[str],
    visible_characters: list[str]
) -> list[dict[str, Any]]:
    """Return clue-grounded SAY/TELL/ASK candidates for the current context.

    A phrase is eligible only when at least one grounding relation exists:
    it was learned in this room, its clue names something visible here, or its
    clue is linked to a puzzle/objective in this room. Character-directed forms
    are emitted only for visible characters.
    """
    memory = (graph.get("analysis") or {}).get("clue_memory") or {}
    results: list[dict[str, Any]] = []
    visible_tokens = set()
    for name in visible_names:
        visible_tokens.update(_tokens(name))
    character_tokens = {
        character: set(_tokens(character)) for character in visible_characters
    }

    for clue in (memory.get("clues") or {}).values():
        if not isinstance(clue, dict):
            continue
        phrases = [str(v).strip() for v in clue.get("phrases", []) or [] if str(v).strip()]
        if not phrases:
            continue

        reasons: list[str] = []
        local_unsolved_puzzle = any(
            str(puzzle.get("source_room_id") or "") == room_id
            and str(puzzle.get("status") or "unsolved") == "unsolved"
            for puzzle in graph.get("unsolved_puzzles", []) or []
        )
        local_dependency = any(
            str(dep.get("status") or "active") == "active"
            and (
                str(dep.get("room_id") or "") == room_id
                or (
                    not str(dep.get("room_id") or "")
                    and _norm(dep.get("room")).casefold() == _norm(clue.get("room")).casefold()
                )
            )
            for dep in (((graph.get("analysis") or {}).get("logistics") or {}).get("dependency_blockers", {})).values()
            if isinstance(dep, dict)
        )
        same_clue_room = bool(room_id and room_id == str(clue.get("room_id") or ""))
        if same_clue_room and (local_unsolved_puzzle or local_dependency):
            reasons.append("phrase_found_at_active_puzzle")

        # A game-authored explicit spoken command is itself sufficient grounding
        # at the place where the player discovers it.  Classic IF often teaches
        # movement/teleport commands on signs, notes, inscriptions, or dialogue
        # before any formal blocker exists.  Requiring an already-known puzzle
        # here meant the solver could record "Magic word XYZZY" forever but
        # never actually try XYZZY in the Debris Room and therefore never learn
        # the runtime transition.  This remains closed-world: the phrase must
        # have been extracted from authored game text by extract_dialogue_phrases.
        if same_clue_room:
            evidence_l = str(clue.get("evidence") or "").casefold()
            explicit_spoken_instruction = bool(
                re.search(r"\b(?:magic\s+word|password|say|speak|utter|chant|incantation|word\s+is|phrase\s+is)\b", evidence_l)
            )
            if explicit_spoken_instruction:
                reasons.append("authored_spoken_command_here")

        clue_terms = set(clue.get("nouns", []) or [])
        overlap = sorted(clue_terms & visible_tokens)
        if overlap:
            reasons.append("visible_context:" + ",".join(overlap[:6]))

        linked_here = False
        puzzle_ids = {
            str(link.get("puzzle_id") or "")
            for link in clue.get("candidate_puzzles", []) or []
            if int(link.get("score") or 0) > 0
        }
        for puzzle in graph.get("unsolved_puzzles", []) or []:
            if str(puzzle.get("id") or "") in puzzle_ids and str(puzzle.get("source_room_id") or "") == room_id:
                linked_here = True
                break
        if linked_here:
            reasons.append("linked_puzzle_here")

        if not reasons:
            continue

        addressed = []
        for character, tokens in character_tokens.items():
            if tokens & clue_terms or any(
                token in str(clue.get("evidence") or "").casefold() for token in tokens
            ):
                addressed.append(character)

        for phrase in phrases:
            results.append({
                "phrase": phrase,
                "characters": addressed,
                "clue_id": str(clue.get("id") or ""),
                "reasons": reasons,
            })

    # Strongest grounding first and one candidate per phrase/context.
    results.sort(key=lambda r: (-len(r.get("reasons", [])), r["phrase"].casefold()))
    dedup: list[dict[str, Any]] = []
    seen = set()
    for rec in results:
        key = (rec["phrase"].casefold(), tuple(rec.get("characters", [])))
        if key not in seen:
            seen.add(key)
            dedup.append(rec)
    return dedup[:12]


# Purpose: Return clue-grounded noun/verb pairs worth probing at one puzzle location.
def clue_term_candidates(
    graph: dict[str, Any], *, room_id: str, dictionary_nouns: set[str]
) -> list[dict[str, Any]]:
    """Return clue-grounded noun/verb pairs worth probing at one puzzle location.

    Nouns must be game-evidenced too: parser noun metadata or an exact structural
    object name/token. This prevents prose filler from becoming invented parser
    objects. Verbs come from the clue's own text and are filtered again by the
    puzzle command evidence gate before execution.
    """
    memory = (graph.get("analysis") or {}).get("clue_memory") or {}
    structural_tokens: set[str] = set()
    for node in graph.get("nodes", []) or []:
        if node.get("type") != "object":
            continue
        structural_tokens.update(_tokens(str(node.get("name") or "")))

    current_puzzle_ids = {
        str(p.get("id") or "")
        for p in graph.get("unsolved_puzzles", []) or []
        if str(p.get("source_room_id") or "") == room_id
    }
    out: list[dict[str, Any]] = []
    for clue in (memory.get("clues") or {}).values():
        if not isinstance(clue, dict):
            continue
        same_room = bool(room_id and room_id == str(clue.get("room_id") or ""))
        linked = any(
            str(link.get("puzzle_id") or "") in current_puzzle_ids
            for link in clue.get("candidate_puzzles", []) or []
        )
        if not same_room and not linked:
            continue
        nouns = [
            noun for noun in clue.get("nouns", []) or []
            if noun in dictionary_nouns or noun in structural_tokens
        ]
        verbs = [str(v).casefold().strip() for v in clue.get("verbs", []) or [] if str(v).strip()]
        if not nouns:
            continue
        out.append({
            "clue_id": str(clue.get("id") or ""),
            "nouns": nouns[:12],
            "verbs": verbs[:12],
            "reason": "same_room" if same_room else "linked_puzzle",
        })
    return out[:16]


# Purpose: Require clue grounding before executing chant/incantation-like bare verbs.
def clue_supports_ordered_phrase(
    graph: dict[str, Any], *, room_id: str, commands: list[str]
) -> bool:
    """Require clue grounding before executing chant/incantation-like bare verbs."""
    words = [str(c).casefold().strip() for c in commands if str(c).strip()]
    if not words:
        return False
    needle = " ".join(words)
    for rec in dialogue_candidates(
        graph, room_id=room_id, visible_names=[], visible_characters=[]
    ):
        phrase = " ".join(re.findall(r"[a-z][a-z0-9'-]*", str(rec.get("phrase") or "").casefold()))
        if phrase and (needle in phrase or phrase in needle):
            return True
    # Some clues contain an unquoted command sequence that did not qualify as a
    # dialogue phrase. Preserve the same contextual grounding rule and match the
    # sequence directly in the game's text.
    memory = (graph.get("analysis") or {}).get("clue_memory") or {}
    for clue in (memory.get("clues") or {}).values():
        if not isinstance(clue, dict) or str(clue.get("room_id") or "") != room_id:
            continue
        text_words = " ".join(re.findall(r"[a-z][a-z0-9'-]*", str(clue.get("evidence") or "").casefold()))
        if needle and needle in text_words:
            return True
    return False


# Purpose: Incrementally import durable canonical history into clue memory.
def hydrate_clues_from_graph_history(graph: dict[str, Any], known_verbs) -> dict[str, int]:
    """Incrementally import durable canonical history into clue memory.

    Resuming a mature crawl must not discard the information already present in
    state observations and transition responses. Cursors make this O(new data)
    after the first migration while record_clue() de-duplicates repeated prose.
    """
    analysis = graph.setdefault("analysis", {})
    # One-time compatibility migration for resumed graphs. This collapses the
    # old transcript-shaped corpus before importing any newly appended history.
    _migrate_clue_memory_to_semantic_v3(graph, known_verbs)
    migration = analysis.setdefault("clue_history_migration", {
        "schema": CLUE_HISTORY_SCHEMA,
        "node_cursor": 0,
        "edge_cursor": 0,
        "room_observations_imported": 0,
        "transition_responses_imported": 0,
    })

    # v2 is also the compatibility boundary for resumed graphs: this function
    # is imported by engine/prelude.py and must ship with every clue-enabled
    # engine patch so source updates cannot leave prelude newer than clues.py.
    migration["schema"] = CLUE_HISTORY_SCHEMA
    nodes = graph.get("nodes", []) or []
    edges = graph.get("edges", []) or []
    node_cursor = max(0, min(int(migration.get("node_cursor") or 0), len(nodes)))
    edge_cursor = max(0, min(int(migration.get("edge_cursor") or 0), len(edges)))
    object_cursor = max(0, min(int(migration.get("object_cursor") or 0), len(nodes)))

    state_by_id = {
        str(node.get("id") or ""): node
        for node in nodes
        if node.get("type") == "state" and str(node.get("id") or "")
    }

    imported_rooms = 0
    for node in nodes[node_cursor:]:
        if node.get("type") != "state":
            continue
        observation = _norm(node.get("observation"))
        if not observation:
            continue
        room_id = str(node.get("structural_room_id") or "")
        room_name = _norm(node.get("name")) or observation.split("\n", 1)[0]
        if record_clue(
            graph,
            room_id=room_id,
            room_name=room_name,
            state=str(node.get("id") or "").removeprefix("state:"),
            action="<historical-room-observation>",
            text=observation,
            source_kind="room_history",
            known_verbs=known_verbs,
        ) is not None:
            imported_rooms += 1

    imported_responses = 0
    for edge in edges[edge_cursor:]:
        if edge.get("type") != "transition":
            continue
        response = _norm(edge.get("response"))
        if not response:
            continue
        source_id = str(edge.get("from") or "")
        source = state_by_id.get(source_id) or {}
        observation = _norm(source.get("observation"))
        room_id = str(source.get("structural_room_id") or "")
        room_name = _norm(source.get("name")) or (observation.split("\n", 1)[0] if observation else "")
        if record_clue(
            graph,
            room_id=room_id,
            room_name=room_name,
            state=source_id.removeprefix("state:"),
            action=_norm(edge.get("action")),
            text=response,
            source_kind="transition_response_history",
            known_verbs=known_verbs,
        ) is not None:
            imported_responses += 1

    imported_z8_strings = 0
    for node in nodes[object_cursor:]:
        if node.get("type") != "object" or str(node.get("semantic_role") or "") == "room":
            continue
        object_name = _norm(node.get("name"))
        if not object_name:
            continue
        parent_id, room_name = _structural_owner_room(graph, node)
        samples: list[str] = []
        for field in ("character_static_evidence", "plant_evidence"):
            value = _norm(node.get(field))
            if value and value not in samples:
                samples.append(value)
        for prop in node.get("properties", []) or []:
            for interp in prop.get("interpretations", []) or []:
                if str(interp.get("kind") or "") != "packed_string_candidate":
                    continue
                value = _norm(interp.get("text"))
                if len(value) >= 5 and value not in samples:
                    samples.append(value)
        for value in samples[:24]:
            if record_clue(
                graph,
                room_id=parent_id,
                room_name=room_name,
                state="<z8-structure>",
                action="<z8-string>",
                text=value,
                source_kind="z8_string",
                known_verbs=known_verbs,
                source_object=object_name,
            ) is not None:
                imported_z8_strings += 1

    migration["node_cursor"] = len(nodes)
    migration["edge_cursor"] = len(edges)
    migration["object_cursor"] = len(nodes)
    migration["room_observations_imported"] = int(migration.get("room_observations_imported") or 0) + imported_rooms
    migration["transition_responses_imported"] = int(migration.get("transition_responses_imported") or 0) + imported_responses
    migration["z8_strings_imported"] = int(migration.get("z8_strings_imported") or 0) + imported_z8_strings
    return {
        "room_observations": imported_rooms,
        "transition_responses": imported_responses,
        "z8_strings": imported_z8_strings,
    }

# ---------------------------------------------------------------------------
# Clue -> hypothesis promotion
# ---------------------------------------------------------------------------

_HYPOTHESIS_VERB_ROLE_HINTS = CLUE_HYPOTHESIS_VERB_ROLE_HINTS


# Process-local only. These indexes contain live structural node references and
# must never be attached to graph["analysis"] or any persisted graph/checkpoint.
# Persisting them duplicates the structural tree and can leak implementation-only
# numeric lookup mappings into canonical JSON during a later refresh.
_CLUE_OBJECT_LEXICAL_RUNTIME_CACHE: dict[
    int, tuple[int, dict[str, list[dict[str, Any]]], dict[str, tuple[str, str, str]]]
] = {}


# Purpose: Return structural objects explicitly named in clue prose efficiently.
def _clue_object_mentions(graph: dict[str, Any], text: str, room_id: str = "") -> list[dict[str, Any]]:
    """Return structural objects explicitly named in clue prose efficiently.

    Mature CCA runs contain >1,500 durable clues. Scanning every structural
    object for every clue made hypothesis rebuilds quadratic. Build one inverted
    lexical index per graph and inspect only objects sharing a clue token.
    """
    # v500 briefly persisted this implementation cache under analysis. Remove
    # that stale field on first use during resume; the authoritative cache now
    # lives only in _CLUE_OBJECT_LEXICAL_RUNTIME_CACHE below.
    graph.setdefault("analysis", {}).pop("_clue_object_lexical_index", None)
    normalized = " ".join(re.findall(r"[a-z0-9'-]+", str(text or "").casefold()))
    tokens = set(normalized.split())
    if not tokens:
        return []

    node_count = len(graph.get("nodes", []) or [])
    graph_key = id(graph)
    cache = _CLUE_OBJECT_LEXICAL_RUNTIME_CACHE.get(graph_key)
    if cache is None or cache[0] != node_count:
        token_index: dict[str, list[dict[str, Any]]] = {}
        meta: dict[str, tuple[str, str, str]] = {}
        for node in graph.get("nodes", []) or []:
            if node.get("type") != "object" or str(node.get("semantic_role") or "") == "room":
                continue
            name = _norm(node.get("name"))
            words = re.findall(r"[a-z0-9'-]+", name.casefold())
            if not words:
                continue
            full = " ".join(words)
            distinctive = words[-1]
            owner_room_id, _ = _structural_owner_room(graph, node)
            key = str(node.get("id") or id(node))
            meta[key] = (full, distinctive, owner_room_id)
            for token in set(words):
                if len(token) >= 3:
                    token_index.setdefault(token, []).append(node)
        cache = (node_count, token_index, meta)
        _CLUE_OBJECT_LEXICAL_RUNTIME_CACHE[graph_key] = cache

    _, token_index, meta = cache
    candidates: dict[str, dict[str, Any]] = {}
    for token in tokens:
        for node in token_index.get(token, ()):
            candidates[str(node.get("id") or id(node))] = node

    found: list[dict[str, Any]] = []
    for key, node in candidates.items():
        full, distinctive, owner_room_id = meta.get(key, ("", "", ""))
        if not full:
            continue
        same_room = bool(room_id and owner_room_id == room_id)
        # Remote objects require their full structural name; a distinctive final
        # parser noun is accepted only for objects owned by the clue room.
        if full in normalized or (same_room and len(distinctive) >= 3 and distinctive in tokens):
            found.append(node)
    return found


_STRUCTURAL_OWNER_RUNTIME_CACHE: dict[int, tuple[int, dict[int, dict[str, Any]], dict[int, tuple[str, str]]]] = {}


# Purpose: Walk object ancestry to the nearest structural room in O(depth).
def _structural_owner_room(graph: dict[str, Any], node: dict[str, Any]) -> tuple[str, str]:
    """Walk object ancestry to the nearest structural room in O(depth).

    Clue hydration calls this for many object mentions. Rebuilding the complete
    object-number index for every clue \u00d7 object candidate made checkpoint refresh
    effectively quadratic on CCA. Keep this cache process-local so implementation
    indexes never leak into canonical_graph.json or traversal checkpoints.
    """
    node_count = len(graph.get("nodes", []) or [])
    graph_key = id(graph)
    cached = _STRUCTURAL_OWNER_RUNTIME_CACHE.get(graph_key)
    if cached is None or cached[0] != node_count:
        by_number = {
            int(n.get("object_number") or 0): n
            for n in graph.get("nodes", []) or []
            if n.get("type") == "object" and int(n.get("object_number") or 0) > 0
        }
        owners: dict[int, tuple[str, str]] = {}
        _STRUCTURAL_OWNER_RUNTIME_CACHE[graph_key] = (node_count, by_number, owners)
    else:
        _, by_number, owners = cached

    node_no = int(node.get("object_number") or 0)
    if node_no > 0 and node_no in owners:
        return owners[node_no]

    current = node
    seen: set[int] = set()
    result = ("", "")
    for _ in range(24):
        parent_no = int(current.get("parent") or 0)
        if parent_no <= 0 or parent_no in seen:
            break
        seen.add(parent_no)
        parent = by_number.get(parent_no)
        if parent is None:
            break
        if str(parent.get("semantic_role") or "") == "room":
            result = (str(parent.get("id") or f"object:{parent_no}"), _norm(parent.get("name")))
            break
        current = parent
    if node_no > 0:
        owners[node_no] = result
    return result


# Purpose: Promote only strong game-authored instructions into solver hypotheses.
def refresh_clue_hypotheses(graph: dict[str, Any], parser_verbs) -> list[dict[str, Any]]:
    """Promote only strong game-authored instructions into solver hypotheses.

    Strong means one of two generic forms:
      * an imperative/instruction explicitly relates VERB to TARGET; or
      * a named semantic target emits/contains a quoted command word nearby
        (for example a plant murmuring "Water, water").

    This deliberately rejects descriptive adjective collisions such as "open
    forest". A hypothesis may exist before we know which discovery objective it
    unlocks; that is useful experimental knowledge, but it remains separate from
    the Puzzle ledger until discovery evidence connects the two.
    """
    parser_verbs = {str(v).casefold().strip() for v in parser_verbs if str(v).strip()}
    analysis = graph.setdefault("analysis", {})
    memory = (analysis.get("clue_memory") or {}).get("clues") or {}
    ledger = analysis.setdefault("clue_hypotheses", {
        "schema": "cinterforge.if.clue-hypotheses.v2", "records": {}, "order": []
    })
    ledger["schema"] = "cinterforge.if.clue-hypotheses.v2"
    records = ledger.setdefault("records", {})
    order = ledger.setdefault("order", [])

    unsolved = [
        p for p in graph.get("unsolved_puzzles", []) or []
        if isinstance(p, dict) and str(p.get("status") or "unsolved") == "unsolved"
    ]
    puzzle_by_id = {str(p.get("id") or ""): p for p in unsolved if str(p.get("id") or "")}
    current_ids: set[str] = set()

    for clue in memory.values():
        if not isinstance(clue, dict):
            continue
        clue_room = str(clue.get("room_id") or "")
        linked_ids = {
            str(link.get("puzzle_id") or "")
            for link in clue.get("candidate_puzzles", []) or []
            if str(link.get("puzzle_id") or "") in puzzle_by_id
        }
        local_ids = {
            str(p.get("id") or "") for p in unsolved
            if clue_room and str(p.get("source_room_id") or "") == clue_room
        }
        puzzle_ids = sorted(linked_ids | local_ids)

        text = _norm(clue.get("evidence"))
        text_l = text.casefold()
        if not text_l:
            continue
        # Object matching is driven primarily by the compact semantic noun set,
        # not by rescanning a transcript-sized evidence blob.
        mention_basis = " ".join([
            *(str(v) for v in clue.get("nouns", []) or []),
            str(clue.get("source_object") or ""),
            text,
        ])
        mentions = _clue_object_mentions(graph, mention_basis, clue_room)
        if not mentions:
            continue

        # Isolate quoted spans once. Quoted command language is especially
        # valuable in IF because signs, inscriptions, and actors carry puzzle
        # instructions there.
        quoted_spans = [
            _norm(m.group(1)).casefold()
            for m in re.finditer(r'["\u201c]([^"\u201d\n]{1,180})(?:["\u201d]|$)', text)
            if _norm(m.group(1))
        ]

        clue_verbs = [str(v).casefold().strip() for v in clue.get("verbs", []) or [] if str(v).strip()]
        for verb in clue_verbs:
            if verb not in parser_verbs or verb not in _HYPOTHESIS_VERB_ROLE_HINTS:
                continue
            wanted_roles = _HYPOTHESIS_VERB_ROLE_HINTS[verb]
            for node in mentions:
                role = str(node.get("semantic_role") or "object").casefold()
                tags = {str(v).casefold() for v in node.get("semantic_tags", []) or []}
                if not ({role, *tags} & wanted_roles):
                    continue
                target = _norm(node.get("name"))
                target_words = re.findall(r"[a-z0-9'-]+", target.casefold())
                if not target_words:
                    continue
                aliases = [target.casefold(), target_words[-1]]
                alias_pattern = r"(?:" + "|".join(re.escape(a) for a in aliases) + r")"

                # Strong form A: an explicit quoted imperative or command-like
                # clause says VERB TARGET. This catches "Pay troll" but rejects
                # descriptive "open forest" outside an instruction context.
                direct_instruction = any(
                    re.search(rf"(?:^|[.!?;:]\s*){re.escape(verb)}\s+(?:the\s+)?{alias_pattern}\b", q)
                    or re.search(rf"\b(?:must|should|need to|have to|try to)\s+{re.escape(verb)}\s+(?:the\s+)?{alias_pattern}\b", q)
                    for q in quoted_spans
                )
                direct_instruction = direct_instruction or bool(
                    re.search(
                        rf"(?:^|[.!?]\s+){re.escape(verb)}\s+(?:the\s+)?{alias_pattern}\b",
                        text_l,
                    )
                    or re.search(
                        rf"(?:^|[.!?]\s+)you\s+(?:must|should|need to|have to|try to)\s+{re.escape(verb)}\s+(?:the\s+)?{alias_pattern}\b",
                        text_l,
                    )
                )

                # Strong form B: a semantic target is named immediately before
                # a quoted/repeated command word, such as PLANT ... "Water,
                # water". Require proximity so unrelated transcript text cannot
                # cross-link.
                quoted_verb = any(re.search(rf"\b{re.escape(verb)}\b", q) for q in quoted_spans)
                reverse_prompt = False
                distance = 10_000
                if quoted_verb:
                    verb_positions = [m.start() for m in re.finditer(rf"\b{re.escape(verb)}\b", text_l)]
                    alias_positions = []
                    for alias in aliases:
                        alias_positions.extend(m.start() for m in re.finditer(rf"\b{re.escape(alias)}\b", text_l))
                    if verb_positions and alias_positions:
                        distance = min(abs(v - a) for v in verb_positions for a in alias_positions)
                        reverse_prompt = distance <= 80 and any(a <= v for a in alias_positions for v in verb_positions if abs(v-a) <= 80)

                source_object_named = (
                    target.casefold() in text_l
                    or str(clue.get("source_kind") or "") != "z8_string"
                )
                source_targets_node = bool(
                    str(clue.get("source_object") or "")
                    and _norm(clue.get("source_object")).casefold() == target.casefold()
                    and source_object_named
                    and re.search(
                        rf"\b(?:you\s+)?(?:must\s+|should\s+|need to\s+|have to\s+|can\s+|could\s+|might\s+|insists?\s+(?:that\s+)?you\s+)?(?:probably\s+)?{re.escape(verb)}(?:\s+(?:up|down|in|out|into|onto|over|across))?\s+(?:him|her|it|them)\b",
                        text_l,
                    )
                )
                source_device_instruction = bool(
                    str(clue.get("source_object") or "")
                    and _norm(clue.get("source_object")).casefold() == target.casefold()
                    and ({role, *tags} & {"device", "container"})
                    and any(re.search(rf"(?:^|[.!?;:]\s*){re.escape(verb)}\s+", q) for q in quoted_spans)
                )
                target_pronoun_instruction = bool(
                    re.search(
                        rf"\b{alias_pattern}\b.{{0,90}}\b(?:you\s+)?(?:could|can|must|should|need to|have to)\s+{re.escape(verb)}\b.{{0,30}}\b(?:it|them|him|her)\b",
                        text_l,
                    )
                )
                if not direct_instruction and not reverse_prompt and not source_targets_node and not source_device_instruction and not target_pronoun_instruction:
                    continue

                # If this is not currently linked to a Puzzle, retain it only
                # when the instruction itself is strong. This is how a clue can
                # teach us that manipulating a stateful object may reveal new
                # geography before the compiler/runtime can name that connection.
                score = 180
                if direct_instruction: score += 100
                if source_targets_node: score += 110
                if source_device_instruction: score += 120
                if target_pronoun_instruction: score += 90
                if reverse_prompt: score += 60 + max(0, 80 - min(distance, 80))
                if linked_ids: score += 30
                if str(clue.get("source_kind") or "") == "readable": score += 30

                # When a strong clue is not yet attached to a Puzzle, use the
                # target's structural owner as the hypothesis room. This repairs
                # transition-response provenance where the response contains the
                # *destination* room description but the transition edge records
                # the source room. Linked Puzzle location always wins.
                hypothesis_room = clue_room
                hypothesis_room_name = str(clue.get("room") or "")
                if not puzzle_ids:
                    owner_room_id, owner_room_name = _structural_owner_room(graph, node)
                    if owner_room_id:
                        hypothesis_room = owner_room_id
                        hypothesis_room_name = owner_room_name or hypothesis_room_name

                # Logical identity is independent of duplicate transcript/clue
                # records and duplicate structural aliases. Repeated observations
                # strengthen evidence_count rather than creating hypotheses.
                logical_basis = f"{hypothesis_room}|{verb}|{target.casefold()}|{'|'.join(puzzle_ids)}"
                hid = "hypothesis:" + hashlib.sha1(logical_basis.encode("utf-8", "ignore")).hexdigest()[:16]
                current_ids.add(hid)
                prior = records.get(hid) if isinstance(records.get(hid), dict) else {}
                evidence_samples = list(prior.get("evidence_samples") or [])
                sample = text[:180]
                if sample and sample not in evidence_samples:
                    evidence_samples.append(sample)
                    evidence_samples = evidence_samples[-2:]

                # Support is semantic evidence, not refresh frequency.  The old
                # counter incremented every time hypotheses were rebuilt, which
                # made one durable clue look like thousands of independent
                # confirmations. Track distinct clue identities instead.
                support_clue_ids = [
                    str(value) for value in prior.get("support_clue_ids", []) or []
                    if str(value).strip()
                ]
                current_clue_id = str(clue.get("id") or "").strip()
                if current_clue_id and current_clue_id not in support_clue_ids:
                    support_clue_ids.append(current_clue_id)
                required_terms: list[str] = []
                if source_device_instruction:
                    for q in quoted_spans:
                        m_req = re.search(rf"(?:^|[.!?;:]\s*){re.escape(verb)}\s+(?:the\s+)?([a-z][a-z0-9'-]*)", q)
                        if m_req and m_req.group(1) not in _STOPWORDS:
                            required_terms.append(m_req.group(1))
                rec = {
                    **prior,
                    "id": hid,
                    "status": (
                        "progressing" if str(prior.get("status") or "") == "proven_progress"
                        else str(prior.get("status") or "active")
                        if str(prior.get("status") or "") in {"progressing", "proven_no_progress"}
                        else "active"
                    ),
                    "clue_id": str(clue.get("id") or prior.get("clue_id") or ""),
                    "room_id": hypothesis_room or None,
                    "room": hypothesis_room_name or str(prior.get("room") or ""),
                    "puzzle_ids": puzzle_ids,
                    "verb": verb,
                    "target": target,
                    "target_id": str(node.get("id") or "") or None,
                    "target_role": role,
                    "required_terms": list(dict.fromkeys(required_terms or prior.get("required_terms", []) or []))[:8],
                    "score": max(score, int(prior.get("score") or 0)),
                    "evidence": sample,
                    "evidence_samples": evidence_samples,
                    "support_clue_ids": support_clue_ids[-16:],
                    "evidence_count": max(1, len(support_clue_ids)),
                    "reason": (
                        "direct_instruction" if direct_instruction
                        else "source_device_instruction" if source_device_instruction
                        else "source_object_instruction" if source_targets_node
                        else "target_pronoun_instruction" if target_pronoun_instruction
                        else "target_prompt"
                    ),
                    "attempts": int(prior.get("attempts") or 0),
                    "results": list(prior.get("results") or [])[-12:],
                }
                records[hid] = rec
                if hid not in order:
                    order.append(hid)

    for hid, rec in records.items():
        if not isinstance(rec, dict):
            continue
        if hid not in current_ids and str(rec.get("status") or "") in {"active", "progressing"}:
            rec["status"] = "retired"
            rec["retired_reason"] = "clue_context_changed"

    active = [r for r in records.values() if isinstance(r, dict) and r.get("status") in {"active", "progressing"}]
    linked_keys = {
        (str(r.get("verb") or ""), str(r.get("target") or "").casefold())
        for r in active if r.get("puzzle_ids")
    }
    for rec in active:
        key = (str(rec.get("verb") or ""), str(rec.get("target") or "").casefold())
        if key in linked_keys and not rec.get("puzzle_ids"):
            rec["status"] = "shadowed"
            rec["retired_reason"] = "stronger_puzzle_linked_hypothesis_exists"
    active = [r for r in records.values() if isinstance(r, dict) and r.get("status") in {"active", "progressing"}]
    active.sort(key=lambda r: (-int(r.get("score") or 0), str(r.get("verb") or ""), str(r.get("target") or "")))
    analysis["active_clue_hypothesis_count"] = len(active)
    analysis["active_clue_hypotheses"] = [str(r.get("id") or "") for r in active]
    analysis["clue_hypotheses_dirty"] = False
    return active


# Purpose: Attach observed outcomes only to the hypothesis command valid in this room.
def record_clue_hypothesis_result(
    graph: dict[str, Any], *, action: str, response: str, source_state: str,
    target_state: str, consequences, room_changed: bool = False, source_room_id: str = ""
) -> list[str]:
    """Attach observed outcomes only to the hypothesis command valid in this room.

    Navigation/prerequisite commands may be generated while pursuing a hypothesis,
    but they are not evidence that the hypothesis itself advanced.  Attribution is
    therefore bound to ``generated_command_contexts`` and the structural source
    room.  Legacy ``generated_commands`` entries without a context are deliberately
    not trusted for progress attribution.
    """
    normalized = _norm(action).casefold()
    if not normalized:
        return []
    records = (((graph.get("analysis") or {}).get("clue_hypotheses") or {}).get("records") or {})
    matched: list[str] = []
    material = bool(consequences) or bool(room_changed)
    for hid, rec in records.items():
        if not isinstance(rec, dict) or str(rec.get("status") or "") not in {"active", "progressing"}:
            continue
        contexts = [
            ctx for ctx in (rec.get("generated_command_contexts") or [])
            if isinstance(ctx, dict)
            and str(ctx.get("command") or "").casefold().strip() == normalized
            and str(ctx.get("source_room_id") or "") == str(source_room_id or "")
        ]
        if not contexts:
            continue
        attribution_kinds = {str(ctx.get("kind") or "") for ctx in contexts}
        # Route steps merely acquire/reposition prerequisites.  They can change
        # rooms and VM state, but must never increment hypothesis progress.
        if attribution_kinds <= {"route_prerequisite"}:
            continue
        eligible = bool(attribution_kinds & {"hypothesis_action", "blocked_edge_retry"})
        if not eligible:
            continue
        rec["attempts"] = int(rec.get("attempts") or 0) + 1
        result = {
            "action": _norm(action), "response": _norm(response)[:180],
            "source_state": source_state or None, "target_state": target_state or None,
            "consequences": sorted(str(v) for v in (consequences or [])),
            "material": material,
        }
        rec.setdefault("results", []).append(result)
        if len(rec["results"]) > 6:
            del rec["results"][:-6]
        if material:
            # A state change is progress, not necessarily completion. Keep the
            # hypothesis active in the new VM state so multi-stage mechanisms
            # can respond differently to the same clue-driven action a second
            # time (and preserve those differences for solve optimization).
            rec["status"] = "progressing"
            rec["proven_by"] = _norm(action)
            rec["progress_count"] = int(rec.get("progress_count") or 0) + 1
            fingerprints = rec.setdefault("result_fingerprints", [])
            basis = "|".join((
                _norm(action).casefold(),
                _norm(response).casefold()[:180],
                ",".join(sorted(str(v) for v in (consequences or []))),
            ))
            fingerprint = hashlib.sha1(basis.encode("utf-8", "ignore")).hexdigest()[:16]
            prior_fingerprint = fingerprints[-1] if fingerprints else ""
            if fingerprint not in fingerprints:
                fingerprints.append(fingerprint)
                if len(fingerprints) > 12:
                    del fingerprints[:-12]
            rec["latest_result_different"] = bool(prior_fingerprint and fingerprint != prior_fingerprint)
        matched.append(str(hid))
    return matched
