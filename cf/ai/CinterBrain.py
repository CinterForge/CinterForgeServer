"""
CinterBrain
-----------
First-class Cinter conversation backend.

This module deliberately does not execute the old /Code/API/Chat/chat.py plugin.
It owns the shipping Cinter path:
  Cinter Workspace -> /cinter.chat -> CinterBrain -> existing CinterSpeak runtime.

Conversation cards are saved as CONV cards.  The working JSON and the embedded
card JSON are kept in sync so the card remains portable while the editable JSON
stays cheap to load from the local runtime folder.
"""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import math
import os
import random
import re
import shutil
import struct
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from typing import Any, Callable

from cf.ai.CinterSpeak import processPromptText
from cf.io.CinterFileIO import (
    cinterforgeDocumentsPath,
    cinterforgeCardsPath,
    cinterforgeCardStoragePathForUCI,
    cinterforge_parse_v1_card_uci,
    cinterforge_generated_publisher_from_cinter,
    cinterforge_generated_publisher_storage_folder_from_cinter,
    cinterforgeInstallStorageRootPath,
    cinterforgeAppRootPath,
    cinterforgeDLCAssetPath,
    cinterforgeDLCInstallPath,
    cinterforgeTemplatesPath,
    has_nvidia_gpu,
    has_amd_ryzen_cpu,
    load_control_card_counter_state,
    save_control_card_counter_state,
    get_next_control_card_number,
)
from cf.io.CinterLog import print_log
from cf.io.CinterUCI import writeEXIF, get_embedded_asset_from_card, get_cached_embedded_json_blobs


@dataclass(frozen=True)
class ConvType:
    conv_type: str
    title: str
    rag_publisher: str
    data_code: str
    game: str
    default_rag_enabled: bool
    default_pack: str
    system_prompt: str


CONV_TYPES: dict[str, ConvType] = {
    "CONV-HOPE": ConvType(
        conv_type="CONV-HOPE",
        title="Hope Conversation",
        rag_publisher="HOPE",
        data_code="HOPE",
        game="cinter",
        default_rag_enabled=True,
        default_pack="rag.cinter",
        system_prompt=(
            "You are Hope, the CinterForge development assistant, helping with the Cinter/CinterForge source tree. "
            "Prefer retrieved local Cinter repository context over model memory. Be precise about files, "
            "paths, build modes, and whether a statement is observed or inferred."
        ),
    ),
    "CONV-CINTER": ConvType(
        conv_type="CONV-CINTER",
        title="Cinter Conversation",
        rag_publisher="CFHELP",
        data_code="CNTR",
        game="cinter",
        default_rag_enabled=True,
        default_pack="rag.cinter",
        system_prompt=(
            "You are Cinter, the local CinterForge assistant. Be concise, useful, "
            "and explicit about what is known from local context versus what is inferred."
        ),
    ),
    "CONV-SCRY": ConvType(
        conv_type="CONV-SCRY",
        title="Magic Conversation",
        rag_publisher="WIZCST",
        data_code="SCRY",
        game="magic",
        default_rag_enabled=True,
        default_pack="rag.magic",
        system_prompt=(
            "You are Cinter helping with Magic: The Gathering strategy and deckbuilding. "
            "Use retrieved local registry and strategy context when available. "
            "Distinguish card facts from recommendations."
        ),
    ),
    "CONV-YGDB": ConvType(
        conv_type="CONV-YGDB",
        title="Yu-Gi-Oh! Conversation",
        rag_publisher="KONAMI",
        data_code="YGDB",
        game="yugioh",
        default_rag_enabled=True,
        default_pack="rag.yugioh",
        system_prompt=(
            "You are Cinter helping with Yu-Gi-Oh! strategy and deckbuilding. "
            "Use retrieved local registry and strategy context when available. "
            "Distinguish card facts from recommendations."
        ),
    ),
    "CONV-PTCG": ConvType(
        conv_type="CONV-PTCG",
        title="Pokémon Conversation",
        rag_publisher="POKEMN",
        data_code="PTCG",
        game="pokemon",
        default_rag_enabled=True,
        default_pack="rag.pokemon",
        system_prompt=(
            "You are Cinter helping with Pokémon TCG strategy and deckbuilding. "
            "Use retrieved local registry and strategy context when available. "
            "Distinguish card facts from recommendations."
        ),
    ),
    "CONV-CRFT": ConvType(
        conv_type="CONV-CRFT",
        title="Minecraft Conversation",
        rag_publisher="MOJANG",
        data_code="CRFT",
        game="minecraft",
        default_rag_enabled=True,
        default_pack="MOJANG.strategy.v1",
        system_prompt=(
            "You are Cinter helping with Minecraft and CraftMaster. Prefer local curated "
            "Minecraft records over model memory. Give practical play-session answers, "
            "checklists, and markdown tables when the user asks for a spreadsheet, cheat sheet, "
            "where-to-find answer, brewing guide, taming/breeding/growing help, combat help, "
            "or Java-to-Bedrock/CraftMaster conversion guidance. Keep all wording kid-safe, "
            "friendly, and suitable for children. Be explicit when Java and "
            "Bedrock may differ. If memory-bank data is missing, say so instead of guessing."
        ),
    ),
}


def _assistant_catalog_candidates() -> list[Path]:
    # CinterFileIO owns the storage root in both Debug and Release. Do not
    # reconstruct repository-local Builds paths or search stale catalogs.
    storage = Path(cinterforgeInstallStorageRootPath()).expanduser()
    candidates = [storage / "Assistants" / "assistant_catalog.json"]
    unique: list[Path] = []
    for candidate in candidates:
        candidate = candidate.resolve(strict=False)
        if candidate not in unique:
            unique.append(candidate)
    return unique


def _load_assistant_catalog_conv_types() -> tuple[Path, dict[str, ConvType]]:
    catalog_path = next((path for path in _assistant_catalog_candidates() if path.is_file()), None)
    if catalog_path is None:
        raise RuntimeError(
            "Assistant catalog unavailable. Run setup so Builds/Assistants/assistant_catalog.json is current. "
            f"Checked: {', '.join(str(path) for path in _assistant_catalog_candidates())}"
        )
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    entries = catalog.get("assistants") if isinstance(catalog, dict) else None
    if not isinstance(entries, list):
        raise RuntimeError(f"Assistant catalog is invalid: {catalog_path}")

    # assistant_catalog.json lives at <repo>/Builds/Assistants/.  staged_path
    # entries are repo-relative (for example Builds/Assistants/hero).  Using
    # parents[3] here incorrectly escaped the CinterForge repo to its parent
    # (Cinter/) and produced /Cinter/Builds/Assistants/... at runtime.
    if catalog_path.parent.name != "Assistants" or catalog_path.parent.parent.name != "Builds":
        raise RuntimeError(f"Assistant catalog is outside the expected Builds/Assistants layout: {catalog_path}")
    repo_root = catalog_path.parents[2]
    loaded: dict[str, ConvType] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        runtime = entry.get("runtime") if isinstance(entry.get("runtime"), dict) else {}
        conv_type = str(runtime.get("conv_type") or "").strip().upper()
        if not conv_type:
            continue
        staged_value = str(entry.get("staged_path") or "").strip()
        staged_root = (repo_root / staged_value).resolve(strict=False) if staged_value else None
        assistant_json_path = staged_root / "Assistant.json" if staged_root else None
        if not assistant_json_path or not assistant_json_path.is_file():
            raise RuntimeError(f"Cataloged Assistant {entry.get('assistant_id', conv_type)} is missing staged Assistant.json: {assistant_json_path}")
        assistant_json = json.loads(assistant_json_path.read_text(encoding="utf-8"))
        prompt_rel = str(assistant_json.get("system_prompt") or "").strip()
        prompt_path = staged_root / prompt_rel
        if not prompt_rel or not prompt_path.is_file():
            raise RuntimeError(f"Cataloged Assistant {entry.get('assistant_id', conv_type)} is missing system prompt: {prompt_path}")
        system_prompt = prompt_path.read_text(encoding="utf-8").strip()
        if not system_prompt:
            raise RuntimeError(f"Cataloged Assistant {entry.get('assistant_id', conv_type)} has an empty system prompt: {prompt_path}")
        loaded[conv_type] = ConvType(
            conv_type=conv_type,
            title=str(runtime.get("title") or entry.get("name") or conv_type).strip(),
            rag_publisher=str(runtime.get("rag") or "").strip(),
            data_code=str(runtime.get("data") or "").strip().upper(),
            game=str(runtime.get("game") or entry.get("assistant_id") or "").strip(),
            default_rag_enabled=bool(runtime.get("rag_required", False)),
            default_pack=str(runtime.get("rag_pack") or "").strip(),
            system_prompt=system_prompt,
        )
    if not loaded:
        raise RuntimeError(f"Assistant catalog contains no conversation Assistants: {catalog_path}")
    return catalog_path, loaded


# Built-in conversation definitions are the shipping baseline. The generated
# Assistant catalog extends and overrides them when setup has staged it. A
# missing catalog must not make every /cinter.* route fail during module import.
_ASSISTANT_CATALOG_PATH: Path | None = None
_ASSISTANT_CATALOG_ERROR = ""
try:
    _ASSISTANT_CATALOG_PATH, _catalog_conv_types = _load_assistant_catalog_conv_types()
    CONV_TYPES.update(_catalog_conv_types)
    print_log(
        f"[CinterAssistantRegistry] loaded conversations={len(CONV_TYPES)} "
        f"catalog={_ASSISTANT_CATALOG_PATH}"
    )
except Exception as exc:
    _ASSISTANT_CATALOG_ERROR = str(exc)
    print_log(
        f"[CinterAssistantRegistry][ERROR] generated Assistant catalog unavailable; "
        f"using {len(CONV_TYPES)} built-in conversation definitions. {_ASSISTANT_CATALOG_ERROR}"
    )


# Share the same counter state as other generated cards without importing the
# control-card allocator, because CONV uses the data code (CNTR/SCRY/YGDB/PTCG)
# as its generated UCI identifier.
import threading
_CONV_UCI_LOCK = threading.Lock()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now().strftime("%Y%m%d")


def _safe_text(value: Any, fallback: str = "") -> str:
    return str(value if value is not None else fallback).strip()


_RAG_TOKEN_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can", "could",
    "did", "do", "does", "for", "from", "had", "has", "have", "how", "i", "if",
    "in", "into", "is", "it", "its", "me", "my", "of", "on", "or", "our", "please",
    "should", "so", "that", "the", "their", "them", "then", "there", "these", "they",
    "this", "to", "us", "was", "we", "were", "what", "when", "where", "which", "who",
    "why", "with", "would", "you", "your",
}


def _normalize_rag_token(token: str) -> str:
    """Normalize lightweight retrieval tokens without domain-specific rules."""
    token = _safe_text(token).lower().strip("_-. '")
    if not token:
        return ""
    # Keep obvious Minecraft-style ids readable while still matching singular
    # user text against plural record text.  This is intentionally generic: it
    # does not know card games, Minecraft, or any plugin vocabulary.
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("es") and not token.endswith(("ses", "xes")):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokenize(text: Any) -> set[str]:
    """Return normalized retrieval tokens from arbitrary record/query text.

    Several RAG paths call this directly, so keep it small, deterministic, and
    plugin-agnostic.  Domain language belongs in the RAG data; this helper only
    normalizes text shapes such as punctuation, ids, and plurals.
    """
    tokens: set[str] = set()
    raw_text = _safe_text(text).lower()
    for raw in re.findall(r"[a-z0-9][a-z0-9_./:#-]*", raw_text):
        for part in re.split(r"[_./:#-]+", raw):
            token = _normalize_rag_token(part)
            if len(token) < 2 or token in _RAG_TOKEN_STOPWORDS:
                continue
            tokens.add(token)
    return tokens


def _rag_expand_compound_query_tokens(text: Any, tokens: set[str] | None = None) -> set[str]:
    """Expand query terms with generic compound forms used in RAG records.

    Records frequently contain ids/titles with separators (for example
    `some_item_name`) while users type natural phrases.  Add adjacent bigram and
    trigram forms plus split forms so exact/fuzzy scoring can bridge that gap.
    This is deliberately generic and safe for every plugin pack.
    """
    expanded: set[str] = set(tokens or set())
    words: list[str] = []
    for raw in re.findall(r"[a-z0-9][a-z0-9_./:#-]*", _safe_text(text).lower()):
        pieces = [_normalize_rag_token(p) for p in re.split(r"[_./:#-]+", raw)]
        pieces = [p for p in pieces if len(p) >= 2 and p not in _RAG_TOKEN_STOPWORDS]
        if not pieces:
            continue
        words.extend(pieces)
        if len(pieces) > 1:
            expanded.add("_".join(pieces))
    for size in (2, 3):
        for i in range(0, max(0, len(words) - size + 1)):
            expanded.add("_".join(words[i:i + size]))
    # If a fused chat/OCR token appears, recover contained meaningful words
    # from the current query vocabulary.  This helps typo-ish inputs like
    # "killthe dragon" without hard-coding slang or game terms.
    base_words = [w for w in words if len(w) >= 3]
    for token in list(expanded):
        if "_" in token or len(token) < 7:
            continue
        for word in base_words:
            if word != token and word in token:
                expanded.add(word)
    return expanded


def _rag_token_overlap(left: set[str] | list[str], right: set[str] | list[str], *, fuzzy: bool = True) -> set[str]:
    """Return overlapping retrieval tokens with optional conservative fuzz.

    Fuzzy matching only bridges very small spelling/shape differences.  It does
    not introduce domain knowledge and it avoids two-letter tokens so broad words
    cannot dominate ranking.
    """
    left_set = {_normalize_rag_token(t) for t in (left or []) if _normalize_rag_token(t)}
    right_set = {_normalize_rag_token(t) for t in (right or []) if _normalize_rag_token(t)}
    overlap = left_set & right_set
    if not fuzzy:
        return overlap
    for lt in left_set:
        if len(lt) < 4:
            continue
        for rt in right_set:
            if len(rt) < 4:
                continue
            if lt == rt:
                continue
            if lt.startswith(rt) or rt.startswith(lt):
                overlap.add(lt)
                continue
            if abs(len(lt) - len(rt)) <= 1 and difflib.SequenceMatcher(None, lt, rt).ratio() >= 0.86:
                overlap.add(lt)
    return overlap


def _rag_distinctive_query_tokens(tokens: set[str] | list[str]) -> set[str]:
    """Filter query tokens down to terms useful for ranking/exclusion."""
    generic = set(globals().get("_RAG_ROUTING_GENERIC_TOKENS", set())) | _RAG_TOKEN_STOPWORDS
    return {
        _normalize_rag_token(t)
        for t in (tokens or [])
        if len(_normalize_rag_token(t)) >= 3 and _normalize_rag_token(t) not in generic
    }


def _rag_distinctive_overlap(left: set[str] | list[str], right: set[str] | list[str]) -> set[str]:
    """Return overlap after removing broad routing/stop tokens."""
    return _rag_token_overlap(_rag_distinctive_query_tokens(left), _rag_distinctive_query_tokens(right), fuzzy=True)


def _rag_query_wants_recipe(query: str, tokens: set[str] | list[str] | None = None) -> bool:
    """Detect recipe/crafting/brewing intent without plugin-specific facts."""
    q = _safe_text(query).lower()
    token_set = set(tokens or _tokenize(q))
    recipe_terms = set(globals().get("_RAG_RECIPE_INTENT_TERMS", set())) | {
        "recipe", "recipes", "craft", "crafting", "make", "making", "ingredient", "ingredients",
        "brew", "brewing", "potion", "potions",
    }
    return bool(token_set & {_normalize_rag_token(t) for t in recipe_terms}) or any(
        phrase in q for phrase in ("how do i craft", "how do we craft", "how do i make", "crafting recipe", "recipe for")
    )


def _rag_query_wants_action(query: str, tokens: set[str] | list[str] | None = None) -> bool:
    """Detect procedural/action intent in a generic way."""
    q = _safe_text(query).lower()
    token_set = set(tokens or _tokenize(q))
    action_terms = set(globals().get("_RAG_ACTION_INTENT_TERMS", set())) | {
        "find", "locate", "where", "get", "go", "enter", "reach", "prepare", "bring",
        "defeat", "fight", "beat", "tame", "breed", "feed", "grow", "farm", "use",
    }
    return bool(token_set & {_normalize_rag_token(t) for t in action_terms}) or any(
        phrase in q for phrase in ("how do i", "how do we", "where do i", "where can i", "what should i", "what should we")
    )


def _safe_filename(value: str) -> str:
    value = _safe_text(value)
    return re.sub(r"[^A-Za-z0-9_.#-]+", "_", value).strip("._ ") or "Untitled"


def _root() -> str:
    native_root = os.environ.get("CINTERFORGE_DESKTOP_USER_DATA_ROOT")
    return os.path.realpath(native_root or cinterforgeDocumentsPath())


def conversations_dir() -> str:
    # Working JSON is an editable mirror of the portable CONV card payload.
    # Keep it out of Cards/ so the Collection browser only sees real card JPGs.
    path = os.path.join(_root(), "Conversations", "WorkingJson")
    os.makedirs(path, exist_ok=True)
    return path


def conversation_json_path(uci: str) -> str:
    return os.path.join(conversations_dir(), _safe_filename(uci) + ".card.json")


def corrections_dir() -> str:
    """Return the nightly human correction capture folder.

    Family/play-test corrections are observations, not active plugin data.  Keep
    them in a dated inbox so the end-of-night review can promote good entries
    into a plugin-owned correction_rules.jsonl file deliberately.
    """
    path = os.path.join(_root(), "CinterCorrections", _today())
    os.makedirs(path, exist_ok=True)
    return path


def corrections_jsonl_path() -> str:
    return os.path.join(corrections_dir(), "correction_inbox.jsonl")


def feedback_dir() -> str:
    """Return the dated response-feedback capture folder.

    Thumbs up/down are product telemetry owned by the local user install.  They
    are intentionally separate from correction rules: a vote says whether a
    specific response helped, while a correction may later become plugin data.
    """
    path = os.path.join(_root(), "CinterFeedback", _today())
    os.makedirs(path, exist_ok=True)
    return path


def feedback_jsonl_path() -> str:
    return os.path.join(feedback_dir(), "response_feedback.jsonl")


def _append_jsonl(path: str, obj: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def _short_rule_id(prefix: str = "human") -> str:
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    return f"{prefix}-{stamp}"


_CORRECTION_TOKEN_STOP = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "could",
    "did", "do", "does", "for", "from", "give", "had", "has", "have", "how",
    "if", "in", "into", "is", "it", "its", "make", "makes", "me", "my",
    "of", "on", "or", "our", "please", "should", "so", "that", "the", "their",
    "them", "then", "there", "these", "they", "this", "to", "us", "was",
    "we", "what", "when", "where", "which", "who", "why", "with", "would",
    "you", "your", "answer", "better", "correction", "correct", "rule",
}

_CORRECTION_PREDICATE_HINTS = {
    "able", "allowed", "always", "avoid", "banned", "can", "cannot", "cant",
    "carry", "direct", "directly", "does", "doesnt", "dont", "legal", "make",
    "makes", "must", "never", "ok", "okay", "protect", "protection", "safe",
    "safer", "should", "target", "targets", "use", "uses", "valid", "works",
}

_CORRECTION_NEGATION_GUARDS = [
    "not", "no", "never", "cannot", "cant", "can't", "doesn't", "does not",
    "don't", "do not", "isn't", "is not", "aren't", "are not", "instead",
]


def _candidate_token_list(text: str, *, keep_short: bool = False) -> list[str]:
    """Return ordered, lightweight terms for human-review rule candidates."""
    seen: set[str] = set()
    terms: list[str] = []
    for raw in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", _safe_text(text).lower()):
        if not keep_short and len(raw) < 4:
            continue
        if raw in _CORRECTION_TOKEN_STOP:
            continue
        # The runtime matcher already handles simple singular/plural aliases.
        # Keep candidate terms plain so reviewers can understand and edit them.
        if raw not in seen:
            seen.add(raw)
            terms.append(raw)
    return terms


def _candidate_shared_terms(left: list[str], right: list[str]) -> list[str]:
    right_set = set(right)
    return [term for term in left if term in right_set]


def _candidate_anchor_terms(prompt: str, correction: str, issue: str, answer: str) -> list[str]:
    """Pick the subject terms that decide when a correction applies.

    The goal is not to prove domain truth.  It is to avoid the old bad behavior
    where the generated reject pattern only matched the exact correction
    sentence.  Shared prompt/correction nouns are strongest, then prompt terms
    that are not obvious question predicates.
    """
    prompt_terms = _candidate_token_list(prompt)
    context_terms = _candidate_token_list(" ".join([correction, issue, answer]))
    anchors: list[str] = []
    for term in _candidate_shared_terms(prompt_terms, context_terms) + prompt_terms:
        if term in _CORRECTION_PREDICATE_HINTS:
            continue
        if term not in anchors:
            anchors.append(term)
        if len(anchors) >= 3:
            break
    if not anchors:
        anchors = prompt_terms[:2]
    return anchors[:3]


def _candidate_bad_claim_terms(prompt: str, anchors: list[str], correction: str, issue: str) -> list[str]:
    """Pick predicate terms likely to appear in the wrong claim."""
    prompt_terms = _candidate_token_list(prompt)
    correction_terms = _candidate_token_list(correction + " " + issue)
    bad: list[str] = []

    # Terms from the original question that are not anchors usually describe the
    # disputed claim: safe/carry, direct/evolve, target/destroy, etc.
    for term in prompt_terms:
        if term in anchors:
            continue
        if term not in bad:
            bad.append(term)
        if len(bad) >= 5:
            break

    # Also include short predicate hints from the prompt.  This catches compact
    # claims such as "ok", "no", or "can" without making those words anchors.
    for term in _candidate_token_list(prompt, keep_short=True):
        if term in anchors or term in _CORRECTION_TOKEN_STOP:
            continue
        if term in _CORRECTION_PREDICATE_HINTS and term not in bad:
            bad.append(term)
        if len(bad) >= 6:
            break

    # If the correction repeats a predicate from the bad claim, keep it too.
    for term in correction_terms:
        if term in anchors:
            continue
        if term in _CORRECTION_PREDICATE_HINTS and term not in bad:
            bad.append(term)
        if len(bad) >= 6:
            break
    return bad[:6]


def _candidate_good_terms(correction: str, issue: str, prompt: str, anchors: list[str]) -> list[str]:
    """Terms reviewers may want in the final grounded answer."""
    prompt_set = set(_candidate_token_list(prompt))
    good: list[str] = []
    for term in _candidate_token_list(correction + " " + issue):
        if term in anchors or term in prompt_set or term in _CORRECTION_PREDICATE_HINTS:
            continue
        if term not in good:
            good.append(term)
        if len(good) >= 8:
            break
    return good


def _correction_rule_candidate(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a generalized plugin-rule candidate from human correction text.

    The candidate is still a review item, not automatically active data.  It is
    intentionally generated in the same schema as plugin `correction_rules.jsonl`
    records so a reviewer can copy it over after checking the terms.
    """
    prompt = _safe_text(payload.get("prompt"))
    correction = _safe_text(payload.get("correction") or payload.get("correction_text"))
    issue = _safe_text(payload.get("issue") or payload.get("reason"))
    answer = _safe_text(payload.get("assistant_answer"))

    anchors = _candidate_anchor_terms(prompt, correction, issue, answer)
    bad_terms = _candidate_bad_claim_terms(prompt, anchors, correction, issue)
    good_terms = _candidate_good_terms(correction, issue, prompt, anchors)
    reason = correction or issue or "Human correction rejected this claim."

    reject_patterns: list[dict[str, Any]] = []
    if anchors and bad_terms:
        reject_patterns.append({
            "all": anchors[:3],
            "any": bad_terms[:6],
            "none": _CORRECTION_NEGATION_GUARDS,
            "reason": reason,
        })
    elif anchors:
        reject_patterns.append({
            "all": anchors[:3],
            "none": _CORRECTION_NEGATION_GUARDS,
            "reason": reason,
        })

    candidate_format = "direct_answer" if correction else "correction_rule"
    candidate = {
        "id": _short_rule_id("human-correction"),
        "format": candidate_format,
        "category": "human_review_candidate",
        "title": (prompt[:80] or "Human correction"),
        "tags": anchors + [t for t in (bad_terms + good_terms) if t not in anchors][:8],
        "triggers_all": anchors[:2],
        "triggers_any": bad_terms[:6] or anchors[:3],
        "human_issue": issue,
        "bad_answer_excerpt": answer[:600],
        "grounded_answer": correction or issue,
        "reject_patterns": reject_patterns,
        "preferred_answer_terms": good_terms,
        "promotion_note": "Review/edit this generalized candidate before copying it into a plugin RAG correction_rules.jsonl file.",
    }
    return candidate


def _feedback_vote_value(value: Any) -> str:
    raw = _safe_text(value).lower()
    if raw in {"up", "thumbs_up", "vote-up", "good", "positive", "1", "+1", "true"}:
        return "up"
    if raw in {"down", "thumbs_down", "vote-down", "bad", "negative", "-1", "false"}:
        return "down"
    return ""


def save_response_feedback(payload: dict[str, Any]) -> dict[str, Any]:
    """Persist a thumbs-up/down vote for the exact assistant response clicked.

    The record keeps the user prompt, rewritten prompt, assistant answer, local
    message id/index, CONV card UCI, and active conversation state so later
    review can connect a vote back to the response that earned it.
    """
    payload = payload or {}
    vote = _feedback_vote_value(payload.get("vote") or payload.get("action"))
    if not vote:
        return {"ok": False, "error": "Feedback vote must be up or down."}
    conv_type = _safe_text(payload.get("conv_type"), "CONV-CINTER").upper()
    cfg = conv_type_config(conv_type)
    record = {
        "created_at": _now_iso(),
        "kind": "response_feedback",
        "vote": vote,
        "conv_type": cfg.conv_type,
        "game": _safe_text(payload.get("game"), cfg.game),
        "pack_ids": payload.get("pack_ids") or payload.get("packs") or ([cfg.default_pack] if cfg.default_pack else []),
        "conversation_uci": _safe_text(payload.get("conversation_uci") or payload.get("uci")),
        "message_id": _safe_text(payload.get("message_id") or payload.get("response_message_id")),
        "message_index": payload.get("message_index"),
        "prompt": _safe_text(payload.get("prompt") or payload.get("user_prompt")),
        "normalized_prompt": _safe_text(payload.get("normalized_prompt")),
        "resolved_prompt": _safe_text(payload.get("resolved_prompt")),
        "rewritten_prompt": _safe_text(payload.get("rewritten_prompt") or payload.get("function_rewrite")),
        "function_name": _safe_text(payload.get("function_name") or payload.get("capability")),
        "assistant_answer": _safe_text(payload.get("assistant_answer") or payload.get("response")),
        "rag_file": _safe_text(payload.get("rag_file")),
        "rag_title": _safe_text(payload.get("rag_title")),
    }
    path = feedback_jsonl_path()
    _append_jsonl(path, record)
    print_log(
        f"[CinterFeedback] saved vote={vote} conv_type={cfg.conv_type} "
        f"message_id={record.get('message_id','')} path={path}"
    )
    return {"ok": True, "path": path, "record": record, "message": f"Feedback saved: {vote}."}


def list_response_feedback(limit: int = 200) -> dict[str, Any]:
    path = feedback_jsonl_path()
    rows: list[dict[str, Any]] = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        rows.append(obj)
                except Exception:
                    continue
    if limit > 0:
        rows = rows[-limit:]
    return {"ok": True, "path": path, "count": len(rows), "feedback": rows}


def save_human_correction(payload: dict[str, Any]) -> dict[str, Any]:
    """Persist a family/play-test correction for later plugin-data review."""
    payload = payload or {}
    conv_type = _safe_text(payload.get("conv_type"), "CONV-CINTER").upper()
    cfg = conv_type_config(conv_type)
    prompt = _safe_text(payload.get("prompt"))
    assistant_answer = _safe_text(payload.get("assistant_answer"))
    correction = _safe_text(payload.get("correction") or payload.get("correction_text"))
    issue = _safe_text(payload.get("issue") or payload.get("reason"))
    if not correction and not issue:
        return {"ok": False, "error": "Correction requires either an issue or corrected answer text."}

    record = {
        "created_at": _now_iso(),
        "kind": "human_correction",
        "conv_type": cfg.conv_type,
        "game": _safe_text(payload.get("game"), cfg.game),
        "pack_ids": payload.get("pack_ids") or payload.get("packs") or ([cfg.default_pack] if cfg.default_pack else []),
        "conversation_uci": _safe_text(payload.get("conversation_uci") or payload.get("uci")),
        "prompt": prompt,
        "assistant_answer": assistant_answer,
        "issue": issue,
        "correction": correction,
        "rule_candidate": _correction_rule_candidate(payload),
    }
    path = corrections_jsonl_path()
    _append_jsonl(path, record)
    print_log(f"[CinterCorrection] saved conv_type={cfg.conv_type} path={path}")
    return {"ok": True, "path": path, "record": record, "message": "Correction saved for end-of-night review."}


def list_human_corrections(limit: int = 200) -> dict[str, Any]:
    path = corrections_jsonl_path()
    rows: list[dict[str, Any]] = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        rows.append(obj)
                except Exception:
                    continue
    if limit > 0:
        rows = rows[-limit:]
    return {"ok": True, "path": path, "count": len(rows), "corrections": rows}


def _correction_command_payload(prompt: str, messages: list[Any], cfg: ConvType, conv: dict[str, Any], rag: dict[str, Any]) -> dict[str, Any] | None:
    """Parse conversational correction commands into a saved review item.

    The core command syntax is intentionally plugin-agnostic.  Domain knowledge
    stays in the correction text and later becomes plugin data only after review.
    Supported prefixes:
      - Correction: what was wrong / what should be different
      - Rule: reusable fact or guardrail for this pack
      - Better answer: replacement answer for the previous question
      - Remember for this pack: pack-scoped note, not global memory
    """
    raw = _safe_text(prompt)
    m = re.match(r"^\s*(correction|correct|rule|better answer|remember for this pack)\s*[:\-]\s*(.+)$", raw, flags=re.I | re.S)
    if not m:
        return None
    command = m.group(1).lower().strip()
    body = _safe_text(m.group(2))
    if not body:
        return None

    last_user = ""
    last_assistant = ""
    for item in reversed(messages or []):
        if not isinstance(item, dict):
            continue
        role = _safe_text(item.get("role")).lower()
        text = _safe_text(item.get("text") or item.get("content") or item.get("html") or item.get("stream"))
        if role == "assistant" and not last_assistant:
            last_assistant = text
        elif role == "user" and not last_user:
            # Skip the correction command itself if the browser echoed it into
            # the transcript before posting the stream request.
            if text.strip() == raw.strip():
                continue
            last_user = text
        if last_user and last_assistant:
            break

    if command in ("rule", "remember for this pack"):
        issue = "Pack-scoped correction/rule submitted from conversation."
        correction = body
    elif command == "better answer":
        issue = "Human supplied a better answer for the previous exchange."
        correction = body
    else:
        issue = body
        correction = body

    return {
        "conv_type": cfg.conv_type,
        "game": rag.get("game") or cfg.game,
        "pack_ids": rag.get("packs") or ([cfg.default_pack] if cfg.default_pack else []),
        "conversation_uci": conv.get("uci", ""),
        "prompt": last_user or raw,
        "assistant_answer": last_assistant,
        "issue": issue,
        "correction": correction,
        "command": command,
    }


def _correction_command_confirmation(record: dict[str, Any]) -> str:
    command = _safe_text(record.get("command"), "correction")
    label = "Rule saved" if command in ("rule", "remember for this pack") else "Correction saved"
    candidate = record.get("rule_candidate") if isinstance(record.get("rule_candidate"), dict) else {}
    triggers = candidate.get("triggers_any") or []
    trigger_text = ", ".join(str(t) for t in triggers[:4]) if isinstance(triggers, list) else ""
    extra = f"\n\nReview hint: candidate triggers are `{trigger_text}`." if trigger_text else ""
    return (
        f"**Answer status:** Correction captured. This is saved for end-of-night review and has not changed the shipping plugin data yet.\n\n"
        f"{label} for this conversation pack. When you review the correction inbox, you can promote it into the plugin's `correction_rules.jsonl` or another RAG file.{extra}"
    )



def _correction_command_followup_prompt(record: dict[str, Any]) -> str:
    """Return the corrected question when a correction should also be answered.

    During live family testing, people type `correction:` both to report a bad
    answer and to immediately ask the fixed question.  Save the correction for
    review, but when the body looks like a real question/request, continue the
    chat with that body instead of stopping at a confirmation-only response.
    """
    command = _safe_text(record.get("command"), "correction").lower()
    if command not in {"correction", "correct"}:
        return ""
    body = _safe_text(record.get("correction") or record.get("issue"))
    if not body:
        return ""
    body_l = body.lower().strip()
    request_starts = (
        "how ", "what ", "where ", "when ", "why ", "who ", "which ",
        "give ", "tell ", "explain ", "show ", "list ", "only ", "try ",
        "that ", "this ",
    )
    if "?" in body or body_l.startswith(request_starts):
        return body
    return ""


def _normalize_legacy_conv_type(conv_type: Any) -> str:
    """Map persisted pre-catalog conversation identities to current IDs."""
    key = _safe_text(conv_type, "CONV-CINTER").upper().strip()
    aliases = {
        "CONV-CNTR": "CONV-CINTER",
        "CNTR": "CONV-CINTER",
        "CINTER": "CONV-CINTER",
        "CONV": "CONV-CINTER",
    }
    return aliases.get(key, key)


def conv_type_config(conv_type: str) -> ConvType:
    key = _normalize_legacy_conv_type(conv_type)
    cfg = CONV_TYPES.get(key)
    if cfg is None:
        raise ValueError(f"Unknown conversation type {key!r}; it is not present in the Assistant catalog")
    return cfg


def _default_conversation(conv_type: str = "CONV-CINTER", title: str = "") -> dict[str, Any]:
    cfg = conv_type_config(conv_type)
    now = _now_iso()
    return {
        "card_version": "1.0",
        "card_type": "CONV",
        "conv_type": cfg.conv_type,
        "uci": "",
        "title": title or cfg.title,
        "summary": "",
        "created_at": now,
        "updated_at": now,
        "template": {
            "template_id": cfg.conv_type,
            "template_version": "1.0",
        },
        "artwork": {
            "asset_id": "ArtworkPlaceholder",
            "kind": "placeholder",
        },
        "workspace": {
            "id": "Cinter",
            "mode": "conversation",
        },
        "conversation": {
            "messages": [],
            "attachments": [],
            "generated_outputs": [],
            "tags": [],
        },
        "brain": {
            "persona_name": "Hope" if cfg.conv_type == "CONV-HOPE" else "Cinter",
            "system_prompt": cfg.system_prompt,
            "voice_rules": "",
            "world_context": "",
            "output_rules": "",
        },
        "model": {
            "runtime": "",
            "model_id": "",
            "model_name": "",
            "model_path": "",
            "temperature": 0.7,
            "max_tokens": 1024,
        },
        "rag": {
            "enabled": cfg.default_rag_enabled,
            "publisher": cfg.rag_publisher,
            "data": cfg.data_code,
            "game": cfg.game,
            "format": "",
            "deck_archetype": "",
            "packs": [cfg.default_pack] if cfg.default_pack else [],
            "last_retrieval": [],
        },
    }


def _next_conv_uci(cfg: ConvType, language: str = "en") -> str:
    now = datetime.now()
    date_part = now.strftime("%Y%m%d")
    publisher = cinterforge_generated_publisher_from_cinter(None)

    # CONV uses the same daily generated-card number stream as the rest of the
    # app so the visible Number field remains the system UCI number.
    with _CONV_UCI_LOCK:
        state = load_control_card_counter_state()
        state_date = str(state.get("date") or "")
        disk_next_number = get_next_control_card_number(date_part, "conversation")
        if state_date != date_part:
            next_number = disk_next_number
        else:
            try:
                state_next_number = int(state.get("next_number") or 1)
            except Exception:
                state_next_number = 1
            next_number = max(state_next_number, disk_next_number)

        # Keep scanning in case stale working JSON exists but the counter was
        # reset during development.  The UCI owner is the local publisher id;
        # CFHELP/WIZCST/KONAMI/POKEMN remain RAG metadata only.
        work_root = conversations_dir()
        while next_number < 100000:
            uci = f"{publisher}CONV{date_part}{cfg.data_code}#{next_number}{language}"
            card_folder = cinterforgeCardStoragePathForUCI(uci)
            if not os.path.exists(os.path.join(card_folder, f"{uci}.jpg")) and not os.path.exists(os.path.join(work_root, f"{uci}.card.json")):
                state.update({
                    "date": date_part,
                    "next_number": next_number + 1,
                    "last_number": next_number,
                    "last_uci": uci,
                    "publisher": publisher,
                    "type_code": "CONV",
                    "identifier": cfg.data_code,
                    "updated_at": now.isoformat(),
                })
                save_control_card_counter_state(state)
                return uci
            next_number += 1
    raise RuntimeError("Unable to allocate CONV UCI; too many cards for today.")


def _load_json_file(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json_file(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)


def _conv_user_folders_for_publisher(publisher: str) -> list[str]:
    """Return existing Cards user folders owned by one publisher.

    Steam display names can change while the six-character publisher identity
    remains stable. New cards are written to the current display-name folder,
    but existing portable cards remain valid in earlier matching folders.
    """
    publisher = _safe_text(publisher)
    cards_root = cinterforgeCardsPath()
    current = cinterforge_generated_publisher_storage_folder_from_cinter(None, publisher)
    folders: list[str] = [current]
    suffix = f" ({publisher})".lower()
    try:
        for name in os.listdir(cards_root):
            path = os.path.join(cards_root, name)
            if not os.path.isdir(path):
                continue
            if name.lower().endswith(suffix) and name not in folders:
                folders.append(name)
    except OSError:
        pass
    return folders


def _all_conversation_roots() -> list[str]:
    """Return every CONV library root, with the active user's folder first.

    A CONV card is a portable artifact. Cinter must be able to open a card that
    the current user created, created before an identity correction, imported,
    or received from another publisher. Folder location determines library
    presence; the publisher encoded in the UCI is provenance, not permission.
    """
    cards_root = cinterforgeCardsPath()
    roots: list[str] = []

    active = os.path.join(cards_root, _local_conv_user_folder(), "CONV")
    roots.append(active)
    # Older/imported collections can keep a top-level CONV folder.
    direct = os.path.join(cards_root, "CONV")
    if os.path.isdir(direct):
        roots.append(direct)

    try:
        for user_folder in sorted(os.listdir(cards_root), key=str.lower):
            root = os.path.join(cards_root, user_folder, "CONV")
            if os.path.isdir(root) and root not in roots:
                roots.append(root)
    except OSError:
        pass
    return roots


def _existing_conversation_card_path(uci: str) -> str:
    parsed = cinterforge_parse_v1_card_uci(uci)
    if parsed.get("type_code") != "CONV":
        raise ValueError(f"Expected CONV UCI, got {uci!r}")
    date = _safe_text(parsed.get("date"))

    # Search the whole installed card library. The active user's folder is first
    # so a locally imported copy wins if the same portable UCI exists elsewhere.
    for conv_root in _all_conversation_roots():
        directory = Path(conv_root) / date
        for name in (f"{uci}.jpg", f"{uci}.jpeg", f"{uci}.JPG", f"{uci}.JPEG"):
            path = directory / name
            if path.is_file() and path.resolve().is_relative_to(Path(cinterforgeCardsPath()).resolve()):
                return str(path)
        # Imported cards may have been placed in another date folder. Locate
        # that exact portable UCI within the installed CONV library only.
        for path in Path(conv_root).rglob("*"):
            if (path.is_file() and path.resolve().is_relative_to(Path(cinterforgeCardsPath()).resolve())
                    and path.suffix.lower() in (".jpg", ".jpeg") and path.stem == uci):
                return str(path)
    return ""


def _conversation_card_path(uci: str) -> str:
    existing = _existing_conversation_card_path(uci)
    if existing:
        return existing
    folder = cinterforgeCardStoragePathForUCI(uci)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, f"{uci}.jpg")

def _local_conv_user_folder() -> str:
    """Return the strict Cards root folder for this Steam-visible user.

    The generated UCI still starts with the six-character publisher id, but the
    disk root is Cards/<Steam Visible Name> (<publisher>).  Cinter must not scan
    or serve the old Cards/<publisher> root.
    """
    owner = _local_conv_owner()
    return cinterforge_generated_publisher_storage_folder_from_cinter(None, owner)


def _conversation_card_uri(uci: str) -> str:
    """Return the runtime URL path for a generated CONV card."""
    try:
        parsed = cinterforge_parse_v1_card_uci(uci)
        if parsed.get("type_code") != "CONV":
            return ""
        date = parsed.get("date", "")
        if not date:
            return ""
        existing = _existing_conversation_card_path(uci)
        if existing:
            relative = Path(existing).resolve().relative_to(Path(cinterforgeCardsPath()).resolve())
            return "/user?/Cards/" + quote(relative.as_posix(), safe="/")
        user_folder = _local_conv_user_folder()
        return f"/user?/Cards/{quote(user_folder)}/CONV/{quote(date)}/{quote(uci + '.jpg')}"
    except Exception:
        return ""


def _local_conv_owner() -> str:
    """Return the local generated-card owner prefix used for CONV cards."""
    return _safe_text(cinterforge_generated_publisher_from_cinter(None))


def _uci_matches_conv_type(uci: str, cfg: ConvType) -> bool:
    try:
        parsed = cinterforge_parse_v1_card_uci(uci)
        return (
            parsed.get("type_code") == "CONV"
            and parsed.get("identifier") == cfg.data_code
            and parsed.get("publisher") == _local_conv_owner()
        )
    except Exception:
        return False


def _template_image_path(conv_type: str) -> str:
    cfg = conv_type_config(conv_type)
    # Runtime consumes built template cards only. Source plugin folders are build
    # inputs and must not be read by the shipping Cinter path.
    root = (Path(cinterforgeTemplatesPath()) if os.environ.get("CINTERFORGE_DESKTOP_USER_DATA_ROOT")
            else Path(_root()).resolve() / "Templates")
    path = root / f"{cfg.conv_type}.jpg"
    return str(path) if path.is_file() else ""


def _render_conversation_card(path: str, data: dict[str, Any]) -> None:
    """Create the visible CONV card face without custom text compositing.

    The template card is already rendered from the layered PSD/template pipeline.
    Do not draw white rectangles or reimplement the compositor here.  The save
    path copies the built CONV template face, then writeEXIF embeds the live
    conversation JSON payload while preserving that rendered face.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    template_path = _template_image_path(data.get("conv_type", "CONV-CINTER"))
    if not template_path:
        raise FileNotFoundError(
            f"Built CONV template card is missing for {data.get('conv_type', 'CONV-CINTER')}. "
            "Run the template build so the template payload/card face exists under Builds/Templates."
        )
    shutil.copyfile(template_path, path)


def _make_placeholder_card(path: str, data: dict[str, Any]) -> None:
    _render_conversation_card(path, data)


def save_conversation(data: dict[str, Any], render_card: bool = True) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("Conversation save expects a JSON object.")

    conv_type = _safe_text(data.get("conv_type") or data.get("template_id"), "CONV-CINTER").upper()
    cfg = conv_type_config(conv_type)
    current = _default_conversation(cfg.conv_type)
    current.update(data)
    current["card_type"] = "CONV"
    current["conv_type"] = cfg.conv_type
    current.setdefault("template", {})
    current["template"]["template_id"] = cfg.conv_type
    current["template"].setdefault("template_version", "1.0")
    current.setdefault("rag", {})
    current["rag"].setdefault("publisher", cfg.rag_publisher)
    current["rag"].setdefault("data", cfg.data_code)
    current["rag"].setdefault("game", cfg.game)
    current["rag"].setdefault("packs", [cfg.default_pack] if cfg.default_pack else [])
    current.setdefault("conversation", {})
    current["conversation"].setdefault("messages", [])
    current["updated_at"] = _now_iso()
    current.setdefault("created_at", current["updated_at"])

    # The backend owns routing/model context. A browser save may contain a
    # snapshot obtained before the latest chat turn completed. Always retain
    # the most recent server-owned state for this UCI, even when the browser
    # sends a stale state object. The visible transcript remains browser-owned.
    existing_uci = _safe_text(current.get("uci"))
    if existing_uci:
        existing = _load_json_file(conversation_json_path(existing_uci), None)
        if isinstance(existing, dict) and existing.get("uci") == existing_uci:
            existing_conversation = existing.get("conversation")
            if isinstance(existing_conversation, dict):
                existing_state = existing_conversation.get("state")
                if isinstance(existing_state, dict):
                    current["conversation"]["state"] = existing_state
            if existing.get("created_at"):
                current["created_at"] = existing["created_at"]

    uci = _safe_text(current.get("uci"))
    if not uci:
        uci = _next_conv_uci(cfg)
        current["uci"] = uci
    else:
        parsed = cinterforge_parse_v1_card_uci(uci)
        if parsed.get("type_code") != "CONV":
            raise ValueError(f"Conversation UCI must be CONV, got {uci!r}")
        if parsed.get("publisher") != _local_conv_owner():
            # CFHELP/WIZCST/KONAMI/POKEMN are RAG pack publishers, not generated
            # conversation-card owners. Old development cards may have used those
            # prefixes; never keep saving over them.
            print_log(f"[CinterBrain] CONV UCI owner mismatch uci={uci} publisher={parsed.get('publisher')} owner={_local_conv_owner()}; allocating new card")
            uci = _next_conv_uci(cfg)
            current["uci"] = uci
            parsed = cinterforge_parse_v1_card_uci(uci)
        if parsed.get("identifier") != cfg.data_code:
            # Changing CONV-CINTER <-> CONV-SCRY/YGDB/PTCG changes the Data
            # segment of the UCI.  Do not overwrite a CNTR card with SCRY
            # content or vice versa; allocate a new CONV UCI for the selected
            # conversation type.
            print_log(f"[CinterBrain] CONV UCI/data mismatch uci={uci} identifier={parsed.get('identifier')} selected_data={cfg.data_code}; allocating new card")
            uci = _next_conv_uci(cfg)
            current["uci"] = uci

    json_path = conversation_json_path(uci)
    card_path = _conversation_card_path(uci)
    current["json_path"] = json_path
    current["card_path"] = card_path
    current["card_uri"] = _conversation_card_uri(uci)

    _write_json_file(json_path, current)

    if render_card:
        # Fallback/bootstrap only.  The normal Cinter save path uses the existing
        # browser/template compositor and /saveCard, then mirrors WorkingJson with
        # render_card=False.  Keep this path only so create/chat can allocate a
        # portable draft before the browser overwrites it with the rendered card.
        _render_conversation_card(card_path, current)
        try:
            writeEXIF(card_path, json.dumps(current, ensure_ascii=False), "", "")
        except Exception as e:
            print_log(f"[CinterBrain][FATAL] failed writing CONV payload uci={uci}: {e!r}")
            raise

    return current


def create_conversation(conv_type: str = "CONV-CINTER", title: str = "") -> dict[str, Any]:
    # Allocate the working JSON/UCI only. The browser compositor and /saveCard
    # create the visible portable CONV card. This prevents static template-copy
    # draft cards from becoming stale Recent entries.
    return save_conversation(_default_conversation(conv_type, title), render_card=False)


def _normalize_loaded_conversation(data: dict[str, Any], uci: str = "") -> dict[str, Any]:
    """Upgrade legacy CONV payload shapes in memory without rewriting the card."""
    if not isinstance(data, dict):
        return {}
    out = dict(data)
    if uci:
        out["uci"] = uci
    inferred = out.get("conv_type") or out.get("conversation_type") or out.get("template_id")
    if not inferred and isinstance(out.get("template"), dict):
        inferred = out["template"].get("template_id")
    if not inferred and uci:
        try:
            identifier = _safe_text(cinterforge_parse_v1_card_uci(uci).get("identifier"))
            inferred = "CONV-" + identifier if identifier else "CONV-CINTER"
        except Exception:
            inferred = "CONV-CINTER"
    out["conv_type"] = _normalize_legacy_conv_type(inferred)

    conversation = out.get("conversation")
    if isinstance(conversation, list):
        conversation = {"messages": conversation}
    elif not isinstance(conversation, dict):
        conversation = {}

    messages = conversation.get("messages")
    if not isinstance(messages, list):
        for key in ("messages", "chat", "transcript", "history"):
            candidate = out.get(key)
            if isinstance(candidate, list):
                messages = candidate
                break
    conversation["messages"] = messages if isinstance(messages, list) else []
    out["conversation"] = conversation
    out.setdefault("title", out.get("conversation_title") or conv_type_config(out["conv_type"]).title)
    out.setdefault("summary", out.get("conversation_summary") or "")
    return out


def load_conversation(uci: str) -> dict[str, Any]:
    uci = _safe_text(uci)
    if not uci:
        raise ValueError("Missing conversation UCI.")
    card_path = _conversation_card_path(uci)
    path = conversation_json_path(uci)
    if not os.path.isfile(card_path):
        # A newly-created conversation is intentionally allocated as WorkingJson
        # before the browser compositor writes its portable CONV card. Keep that
        # live draft authoritative while the card face is pending so server-owned
        # routing state (including A/B/C clarification choices) survives the next
        # chat request instead of being replaced by a blank conversation.
        draft = _load_json_file(path, None)
        if isinstance(draft, dict):
            draft["card_path"] = card_path
            draft["card_uri"] = ""
            draft["draft"] = True
            print_log(f"[CinterBrain] loaded working CONV draft while card render is pending uci={uci}")
            return _normalize_loaded_conversation(draft, uci)
        raise FileNotFoundError(f"CONV card JPG not found for {uci}")
    data = _load_json_file(path, None)
    if not isinstance(data, dict):
        data = _embedded_conversation_data(card_path)
    if isinstance(data, dict) and data:
        data = _normalize_loaded_conversation(data, uci)
        data["card_path"] = card_path
        data["card_uri"] = _conversation_card_uri(uci)
        data["draft"] = False
        return data
    # A missing editable payload is data loss, not an empty conversation.
    # Never silently open an existing card with a fabricated blank transcript.
    raise ValueError(
        f"CONV card {uci} exists but neither its working JSON nor embedded "
        "conversation data could be recovered."
    )


def _embedded_conversation_data(card_path: str) -> dict[str, Any]:
    """Read the portable conversation JSON from a CONV card when available."""
    try:
        blobs = get_cached_embedded_json_blobs(card_path)
        for key in ("conversation_json", "card_json", "template_json"):
            value = blobs.get(key) if isinstance(blobs, dict) else None
            if isinstance(value, dict) and (
                value.get("card_type") == "CONV"
                or value.get("uci")
                or isinstance(value.get("conversation"), dict)
            ):
                return dict(value)
    except Exception as exc:
        print_log(f"[CinterBrain] unable to read embedded CONV data card={card_path}: {exc!r}")
    return {}


def list_conversations(limit: int = 50) -> list[dict[str, Any]]:
    """List every real CONV card present in the installed card library.

    UCI publisher identifies who minted a portable card; it does not determine
    whether the current user may see or load it. This deliberately includes
    legacy identity cards and cards received from somebody else.
    """
    cards_root = cinterforgeCardsPath()
    rows: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    seen_uci: set[str] = set()
    for conv_root in _all_conversation_roots():
        if not os.path.isdir(conv_root):
            continue
        for dirpath, _, filenames in os.walk(conv_root):
            for name in filenames:
                if not name.lower().endswith((".jpg", ".jpeg")):
                    continue
                card_path = os.path.realpath(os.path.join(dirpath, name))
                if card_path in seen_paths:
                    continue
                uci = os.path.splitext(name)[0]
                try:
                    parsed = cinterforge_parse_v1_card_uci(uci)
                    if parsed.get("type_code") != "CONV":
                        continue
                except Exception:
                    continue
                if uci in seen_uci:
                    continue
                try:
                    relative = Path(card_path).relative_to(Path(cards_root).resolve())
                except ValueError:
                    continue
                seen_paths.add(card_path)
                seen_uci.add(uci)

                json_path = conversation_json_path(uci)
                data = _load_json_file(json_path, {}) if os.path.isfile(json_path) else {}
                if not isinstance(data, dict) or not data:
                    data = _embedded_conversation_data(card_path)
                if not isinstance(data, dict):
                    data = {}

                updated = data.get("updated_at") or ""
                if not updated:
                    try:
                        updated = datetime.fromtimestamp(os.path.getmtime(card_path)).isoformat()
                    except Exception:
                        updated = ""
                conv_type = data.get("conv_type") or ("CONV-" + str(parsed.get("identifier") or "CINTER"))
                if conv_type == "CONV-CNTR":
                    conv_type = "CONV-CINTER"
                try:
                    default_title = conv_type_config(conv_type).title
                except Exception:
                    default_title = "Cinter Conversation"
                model = data.get("model") if isinstance(data.get("model"), dict) else {}
                card_uri = "/user?/Cards/" + quote(relative.as_posix(), safe="/")
                rows.append({
                    "uci": uci,
                    "title": data.get("title") or data.get("conversation_title") or default_title,
                    "summary": data.get("summary", ""),
                    "conv_type": conv_type,
                    "updated_at": updated,
                    "model": model.get("model_name") or model.get("model_id") or "",
                    "rag": data.get("rag") or {},
                    "json_path": json_path if os.path.isfile(json_path) else "",
                    "card_path": card_path,
                    "card_uri": card_uri,
                    "thumbnail_uri": card_uri,
                })
    # A real saved transcript may exist before the compositor successfully
    # writes its JPEG. Make those drafts resumable instead of losing them from
    # Recent. Empty allocations and invalid identities are not conversations.
    for path in Path(conversations_dir()).glob("*.card.json"):
        if path.is_symlink() or not path.is_file():
            continue
        data = _load_json_file(str(path), None)
        if not isinstance(data, dict):
            continue
        uci = _safe_text(data.get("uci"))
        if not uci or uci in seen_uci or Path(conversation_json_path(uci)) != path:
            continue
        try:
            if cinterforge_parse_v1_card_uci(uci).get("type_code") != "CONV":
                continue
            data = _normalize_loaded_conversation(data, uci)
        except (ValueError, KeyError, TypeError):
            continue
        if not data["conversation"]["messages"]:
            continue
        seen_uci.add(uci)
        rows.append({"uci": uci, "title": data.get("title") or "Cinter Conversation",
                     "summary": data.get("summary") or "", "conv_type": data["conv_type"],
                     "updated_at": data.get("updated_at") or datetime.fromtimestamp(path.stat().st_mtime).isoformat(),
                     "card_uri": "", "thumbnail_uri": "", "draft": True})
    rows.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    print_log(f"[CinterBrain] listed {len(rows)} saved CONV conversations from {cards_root}")
    return rows[:max(1, int(limit or 50))]


def _materialize_installed_pack_conv_cards() -> list[str]:
    """Extract embedded CONV child cards from installed Pack payload cards.

    The installed Pack payload is the authoritative baseline for Cinter RAG.
    Runtime PlugIns may expose a catalog template card that predates the latest
    rebuilt payload, while the Pack card under Models always carries the
    exact child CONV card written by Update Artwork.  Materialize those child
    cards into a deterministic cache so normal card readers can inspect them.
    """
    native_root = os.environ.get("CINTERFORGE_DESKTOP_USER_DATA_ROOT")
    models_root = os.path.join(native_root, "PlugIns", "Packs") if native_root else cinterforgeDLCInstallPath()
    cache_root = os.path.join(native_root or cinterforgeInstallStorageRootPath(), "Intermediates", "RuntimeRAGCards")
    out: list[str] = []
    if not os.path.isdir(models_root):
        return out

    for dirpath, dirnames, filenames in os.walk(models_root):
        if len(Path(dirpath).parts) - len(Path(models_root).parts) > 5:
            dirnames[:] = []
            continue
        for filename in filenames:
            if not filename.lower().endswith((".jpg", ".jpeg")):
                continue
            pack_card = os.path.join(dirpath, filename)
            try:
                blobs = get_cached_embedded_json_blobs(pack_card)
                asset_list = blobs.get("asset_list") if isinstance(blobs, dict) else None
                if not isinstance(asset_list, list):
                    continue
                stat = os.stat(pack_card)
                identity = hashlib.sha256(
                    f"{os.path.realpath(pack_card)}|{stat.st_mtime_ns}|{stat.st_size}".encode("utf-8")
                ).hexdigest()[:20]
                for item in asset_list:
                    if not isinstance(item, dict):
                        continue
                    rel = _safe_text(item.get("path") or item.get("id") or item.get("name")).replace("\\", "/")
                    if not rel.lower().endswith((".jpg", ".jpeg")):
                        continue
                    base = os.path.basename(rel)
                    if not _is_conv_rag_source_card(base):
                        continue
                    target_dir = os.path.join(cache_root, identity)
                    target = os.path.join(target_dir, base)
                    expected_size = int(item.get("size") or 0)
                    if not os.path.isfile(target) or (expected_size and os.path.getsize(target) != expected_size):
                        payload = get_embedded_asset_from_card(pack_card, rel)
                        if not payload:
                            continue
                        data_bytes, _mime = payload
                        os.makedirs(target_dir, exist_ok=True)
                        temp = target + ".tmp"
                        with open(temp, "wb") as handle:
                            handle.write(data_bytes)
                        os.replace(temp, target)
                        print_log(
                            f"[CinterRAG] materialized installed Pack CONV card "
                            f"pack={os.path.basename(pack_card)} asset={rel} target={target}"
                        )
                    out.append(target)
            except Exception as exc:
                print_log(f"[CinterRAG] installed Pack CONV extraction failed card={pack_card}: {exc!r}")
    return out


def _iter_payload_card_paths() -> list[str]:
    # Source precedence is deliberate. In Debug/OpenSource, the freshly built
    # CONV template cards are the authoritative local data surfaces for Cinter,
    # Cinter documentation, and the three registry-backed TCG assistants. They
    # must win over stale Pack child cards and previously saved conversations.
    # Release/Production continue to use installed Pack payload child cards.
    roots = [
        cinterforgeTemplatesPath(),
        cinterforgeCardsPath(),
    ]
    out: list[str] = []
    seen: set[str] = set()

    build_mode = _safe_text(
        os.environ.get("CINTERFORGE_BUILD_MODE")
        or os.environ.get("CINTERFORGE_CONFIGURATION")
        or os.environ.get("CONFIGURATION")
    ).lower()
    if build_mode in ("debug", "development", "dev", "opensource", "open_source"):
        build_templates_root = os.path.realpath(
            os.path.join(cinterforgeInstallStorageRootPath(), "Templates")
        )
        authoritative_templates = (
            "CONV-HOPE",
            "CONV-CINTER",
            "CONV-SCRY",
            "CONV-PTCG",
            "CONV-YGDB",
        )
        for template_id in authoritative_templates:
            card_path = os.path.realpath(
                os.path.join(build_templates_root, f"{template_id}.jpg")
            )
            if not os.path.isfile(card_path) or card_path in seen:
                continue
            seen.add(card_path)
            out.append(card_path)
            print_log(
                f"[CinterRAG] exposed Debug authoritative CONV card "
                f"template={template_id} source={card_path}"
            )

    for path in _materialize_installed_pack_conv_cards():
        real = os.path.realpath(path)
        if real not in seen:
            seen.add(real)
            out.append(real)

    for base in roots:
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            # Card/RAG discovery should inspect card payloads only. Keep the walk
            # bounded so a large user folder cannot stall Cinter startup.
            if len(Path(dirpath).parts) - len(Path(base).parts) > 8:
                dirnames[:] = []
                continue
            for filename in filenames:
                if not filename.lower().endswith((".jpg", ".jpeg")):
                    continue
                path = os.path.realpath(os.path.join(dirpath, filename))
                if path not in seen:
                    seen.add(path)
                    out.append(path)
    return out


def _looks_like_v1_uci_stem(stem: str) -> bool:
    """Cheap preflight for strict UCI parsing.

    The card-storage UCI parser intentionally logs fatal diagnostics when a
    malformed value is passed to it.  RAG discovery walks template/card image
    folders that also contain plain template names such as AICTRL-Full-Gold and
    UCREG-SCRY, so do not call the strict parser until the filename has the
    required v1 shape.  This keeps the logs actionable without weakening the
    actual UCI parser.
    """
    text = str(stem or "").strip()
    return bool(re.match(r"^[A-Za-z0-9]{10}[A-Za-z0-9_.-]+#[A-Za-z0-9_.-]+[A-Za-z]{2}$", text))


def _is_conv_rag_source_card(card_path: str) -> bool:
    """Return True when a card payload is allowed to carry Cinter RAG.

    Cinter conversation RAG belongs to CONV template cards and generated CONV
    conversation cards.  UCREG cards remain registry/recognition/data assets;
    do not discover Cinter strategy/help packs from UCREG-* payloads.
    """
    stem = Path(card_path).stem
    name = stem.upper()
    if name.startswith("CONV-"):
        return True
    if not _looks_like_v1_uci_stem(stem):
        return False
    try:
        parsed = cinterforge_parse_v1_card_uci(stem)
        return parsed.get("type_code") == "CONV"
    except Exception:
        return False


EXPECTED_RAG_BY_TEMPLATE_CARD: dict[str, tuple[str, str, set[str]]] = {
    "CONV-HOPE": ("HOPE", "cinter", {"rag.cinter"}),
    "CONV-CRFT": ("MOJANG", "minecraft", {"MOJANG.strategy.v1", "rag.minecraft"}),
    "CONV-SCRY": ("WIZCST", "magic", {"WIZCST.strategy.v1", "rag.magic"}),
    "CONV-PTCG": ("POKEMN", "pokemon", {"POKEMN.strategy.v1", "rag.pokemon"}),
    "CONV-YGDB": ("KONAMI", "yugioh", {"KONAMI.strategy.v1", "rag.yugioh"}),
    "CONV-CINTER": ("CFHELP", "cinter", {"CFHELP.strategy.v1", "rag.cinter"}),
}
for _catalog_conv_type, _catalog_cfg in CONV_TYPES.items():
    _expected_ids = {value for value in (_catalog_cfg.default_pack, f"rag.{_catalog_cfg.game}") if value}
    EXPECTED_RAG_BY_TEMPLATE_CARD.setdefault(
        _catalog_conv_type,
        (_catalog_cfg.rag_publisher, _catalog_cfg.game, _expected_ids),
    )



def _rag_owner_template_for_card(card_path: str) -> str:
    """Resolve the CONV template identity represented by a payload card.

    Template cards are named directly (for example ``CONV-PTCG.jpg``), while
    saved conversation cards use a generated UCI whose identifier is the
    conversation data code (for example ``...CONV20260713PTCG#1en.jpg``).
    RAG ownership must be checked against the logical template, not the literal
    generated card filename.
    """
    stem = Path(card_path).stem
    upper = stem.upper()
    if upper.startswith("CONV-"):
        return upper
    if not _looks_like_v1_uci_stem(stem):
        return ""
    try:
        parsed = cinterforge_parse_v1_card_uci(stem)
    except Exception:
        return ""
    if parsed.get("type_code") != "CONV":
        return ""
    identifier = _safe_text(parsed.get("identifier")).upper()
    for conv in CONV_TYPES.values():
        if conv.data_code.upper() == identifier:
            return conv.conv_type.upper()
    return ""


def _manifest_declares_expected_card_identity(manifest: dict[str, Any], card_path: str, pack_id: str) -> bool:
    """Reject RAG manifests that are embedded in the wrong CONV template card.

    RAG pack discovery walks all CONV cards and indexes packs by pack id.  A
    stale or poisoned card can otherwise claim another template's pack id and
    win the first-seen race, causing a CraftMaster conversation to retrieve Magic
    facts or another plugin's records.  Template CONV cards therefore have a
    strict identity contract: the card stem, publisher, game, and pack id must
    agree before the manifest is allowed into the runtime index.
    """
    card_stem = Path(card_path).stem
    card_template = _rag_owner_template_for_card(card_path)
    owner_template = _safe_text(manifest.get("owner_template")).strip().upper()
    if owner_template and owner_template != card_template:
        print_log(
            f"[CinterRAG] rejected pack id={pack_id} "
            f"source={os.path.basename(card_path)} reason=owner_template mismatch "
            f"owner_template={owner_template} card_template={card_template or '<unknown>'} card={card_stem}"
        )
        return False

    expected = EXPECTED_RAG_BY_TEMPLATE_CARD.get(card_template)
    if not expected:
        return True

    expected_publisher, expected_game, allowed_pack_ids = expected
    publisher = _safe_text(manifest.get("publisher") or manifest.get("registry_publisher")).strip()
    game = _safe_text(manifest.get("game") or manifest.get("topic_id")).strip().lower()
    normalized_expected_game = expected_game.lower()

    # Generated registry/document corpus manifests predate the explicit
    # publisher field.  Their card template, corpus id, and game still provide
    # a complete identity contract, so infer only the missing publisher from
    # the authoritative template mapping.  Never override a conflicting value.
    if not publisher and pack_id.startswith("rag.") and game == normalized_expected_game:
        publisher = expected_publisher

    # The previous repository RAG producer used the literal CINTER for both
    # Cinter and Hope. Recognize that exact previously produced document schema
    # until its Card is rebuilt; never permit it to claim a different corpus,
    # game, owner or template. The producer now emits the canonical publisher.
    if (publisher == "CINTER" and card_template in {"CONV-CINTER", "CONV-HOPE"}
            and manifest.get("schema") == "cinterforge.rag.manifest.v1"
            and manifest.get("template_id") == card_template
            and owner_template == card_template
            and manifest.get("corpus_id") == "rag.cinter"
            and manifest.get("rag_pack_id") == pack_id == "rag.cinter"
            and manifest.get("topic_id") == game == "cinter"):
        print_log(f"[CinterRAG] legacy repository manifest publisher CINTER; canonical owner {expected_publisher} for {card_template}")
        publisher = expected_publisher
        manifest["publisher"] = expected_publisher

    if publisher != expected_publisher or game != normalized_expected_game or pack_id not in allowed_pack_ids:
        print_log(
            f"[CinterRAG] rejected pack source={os.path.basename(card_path)} "
            f"reason=manifest identity mismatch "
            f"expected=({expected_publisher},{normalized_expected_game},{sorted(allowed_pack_ids)}) "
            f"actual=({publisher},{game},{pack_id})"
        )
        return False

    return True


def _read_payload_json_asset(card_path: str, candidates: list[str]) -> dict[str, Any] | None:
    for candidate in candidates:
        try:
            payload = get_embedded_asset_from_card(card_path, candidate)
            if not payload:
                continue
            data_bytes, _mime = payload
            data = json.loads(data_bytes.decode("utf-8"))
            if isinstance(data, dict):
                data.setdefault("_card_path", card_path)
                data.setdefault("_asset_path", candidate)
                return data
        except Exception as exc:
            print_log(f"[CinterBrain] payload JSON read failed card={card_path} asset={candidate}: {exc!r}")
    return None


def _read_payload_text_asset(card_path: str, candidates: list[str]) -> str | None:
    for candidate in candidates:
        try:
            payload = get_embedded_asset_from_card(card_path, candidate)
            if not payload:
                continue
            data_bytes, _mime = payload
            return data_bytes.decode("utf-8", errors="replace")
        except Exception as exc:
            print_log(f"[CinterBrain] payload text read failed card={card_path} asset={candidate}: {exc!r}")
    return None


def _read_payload_bytes_asset(card_path: str, candidates: list[str]) -> bytes | None:
    for candidate in candidates:
        try:
            payload = get_embedded_asset_from_card(card_path, candidate)
            if not payload:
                continue
            data_bytes, _mime = payload
            return data_bytes
        except Exception as exc:
            print_log(f"[CinterBrain] payload bytes read failed card={card_path} asset={candidate}: {exc!r}")
    return None


def _rag_file_specs_for_pack(pack: dict[str, Any]) -> list[tuple[str, str]]:
    """Return manifest-declared RAG/runtime assets as (logical_key, path).

    Older runtime code knew a fixed list of JSONL files. CraftMaster now bundles
    JSONL plus vector artifacts, and future packs may add their own runtime
    assets.  The manifest is the authority, so discovery/status/retrieval should
    iterate the manifest's `files` list instead of reconstructing a hard-coded
    list.  The small fallback only keeps older development cards readable.
    """
    files = pack.get("files") if isinstance(pack, dict) else None
    specs: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(path_name: str) -> None:
        clean = _safe_text(path_name).replace("\\", "/").lstrip("/")
        if not clean or clean in seen:
            return
        seen.add(clean)
        base = os.path.basename(clean)
        stem = os.path.splitext(base)[0].lower().replace("-", "_").replace(".", "_")
        if base == "vectors.f32":
            stem = "vectors"
        specs.append((stem, clean))

    for manifest_field in ("records_file", "runtime_records_file", "sources_file", "vector_manifest_file", "vector_index_file", "vectors_file"):
        add(_safe_text(pack.get(manifest_field)))

    if isinstance(files, list):
        for item in files:
            if isinstance(item, dict):
                add(_safe_text(item.get("path") or item.get("name") or item.get("asset")))
            else:
                add(_safe_text(item))

    if specs:
        return specs

    for fallback in (
        "capability_brewing_recipes.jsonl",
        "capability_checklists.jsonl",
        "capability_craft_recipes.jsonl",
        "capability_glossary_entities.jsonl",
        "capability_scenarios.jsonl",
        "correction_rules.jsonl",
        "curated_playbooks.jsonl",
        "curated_tables.jsonl",
        "strategy_chunks.jsonl",
        "runtime_records.jsonl",
        "leveldb_import.jsonl",
        "vector_text.jsonl",
        "vector_manifest.json",
        "vector_index.json",
        "vectors.f32",
    ):
        add(fallback)
    return specs


def _candidate_rag_asset_paths(pack: dict[str, Any], logical_key: str, fallback_name: str) -> list[str]:
    """Return likely embedded asset paths for a manifest RAG asset.

    Build assets currently embed manifest entries under `RAG/<path>`.  Older
    dev cards and early patches used a few looser names, so the candidates are
    ordered from authoritative/manifest paths to compatibility fallbacks.
    """
    logical = _safe_text(logical_key).strip().lower()
    fallback = _safe_text(fallback_name).replace("\\", "/").lstrip("/")
    base = os.path.basename(fallback)
    candidates: list[str] = []

    def add(value: str) -> None:
        value = _safe_text(value).replace("\\", "/").lstrip("/")
        if value and value not in candidates:
            candidates.append(value)

    manifest_asset_path = _safe_text(pack.get("manifest_asset_path") or pack.get("_asset_path")).replace("\\", "/").lstrip("/")
    manifest_dir = os.path.dirname(manifest_asset_path)

    def add_manifest_relative(value: str) -> None:
        clean = _safe_text(value).replace("\\", "/").lstrip("/")
        if not clean:
            return
        if manifest_dir:
            add(f"{manifest_dir}/{clean}")
        add(f"RAG/{clean}")
        add(clean)

    files = pack.get("files") if isinstance(pack, dict) else None
    if isinstance(files, list):
        for item in files:
            path_name = ""
            if isinstance(item, dict):
                path_name = _safe_text(item.get("path") or item.get("name") or item.get("asset"))
            else:
                path_name = _safe_text(item)
            clean = path_name.replace("\\", "/").lstrip("/")
            clean_base = os.path.basename(clean)
            clean_stem = os.path.splitext(clean_base)[0].lower().replace("-", "_").replace(".", "_")
            if clean_base == base or clean == fallback or (logical and clean_stem == logical):
                add_manifest_relative(clean)

    if fallback:
        add_manifest_relative(fallback)
    if base and base != fallback:
        add_manifest_relative(base)
    if logical:
        for ext in (".jsonl", ".json", ".f32"):
            add_manifest_relative(f"{logical}{ext}")
    return candidates


_RAG_VECTOR_CACHE: dict[str, dict[str, Any] | None] = {}
_RAG_DISCOVERY_CACHE: dict[str, Any] = {"signature": None, "packs": []}


def _rag_hashed_embedding(text: str, *, dim: int = 384) -> list[float]:
    """Mirror the build-time deterministic hashed vectorizer.

    The vector artifact is bundled in the card, so runtime must be able to embed
    the query with the same local algorithm without downloading a model.
    """
    vec = [0.0] * dim
    raw_tokens = re.findall(r"[a-z0-9_./:-]+", str(text or "").lower())
    expanded: list[str] = []
    for token in raw_tokens:
        if len(token) < 2:
            continue
        expanded.append(token)
        if len(token) > 4 and token.endswith("s") and not token.endswith("ss"):
            expanded.append(token[:-1])
        if len(token) > 5:
            expanded.extend(f"tri:{token[i:i+3]}" for i in range(0, len(token) - 2))
    if not expanded:
        return vec
    for token in expanded:
        digest = hashlib.blake2b(token.encode("utf-8", errors="ignore"), digest_size=8).digest()
        raw = int.from_bytes(digest, "little", signed=False)
        idx = raw % dim
        sign = -1.0 if ((raw >> 63) & 1) else 1.0
        weight = 0.35 if token.startswith("tri:") else 1.0
        vec[idx] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0:
        return vec
    return [float(v / norm) for v in vec]


def _load_rag_runtime_records_from_card(card_path: str, manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    blob = _read_payload_text_asset(card_path, _candidate_rag_asset_paths(manifest, "runtime_records", "runtime_records.jsonl"))
    records: dict[str, dict[str, Any]] = {}
    if not blob:
        return records
    for line_no, line in enumerate(blob.splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except Exception as exc:
            print_log(f"[CinterRAG] runtime_records parse failed line={line_no}: {exc!r}")
            continue
        if not isinstance(obj, dict):
            continue
        rid = _safe_text(obj.get("id") or obj.get("record_id"))
        if rid:
            records[rid] = obj
    return records


def _load_rag_vector_bundle(pack: dict[str, Any]) -> dict[str, Any] | None:
    card_path = _safe_text(pack.get("card_path"))
    if not card_path:
        return None
    cache_key = f"{card_path}|{_safe_text(pack.get('rag_pack_id'))}|{_safe_text(pack.get('manifest_asset_path'))}"
    if cache_key in _RAG_VECTOR_CACHE:
        return _RAG_VECTOR_CACHE[cache_key]

    try:
        vector_manifest = _read_payload_json_asset(card_path, _candidate_rag_asset_paths(pack, "vector_manifest", "vector_manifest.json"))
        if not isinstance(vector_manifest, dict):
            _RAG_VECTOR_CACHE[cache_key] = None
            return None
        vector_index = _read_payload_json_asset(card_path, _candidate_rag_asset_paths(pack, "vector_index", "vector_index.json"))
        if not isinstance(vector_index, dict):
            print_log(f"[CinterRAG] vector_index.json missing/invalid pack={pack.get('rag_pack_id')}")
            _RAG_VECTOR_CACHE[cache_key] = None
            return None
        rows = vector_index.get("records")
        if not isinstance(rows, list):
            print_log(f"[CinterRAG] vector_index records missing pack={pack.get('rag_pack_id')}")
            _RAG_VECTOR_CACHE[cache_key] = None
            return None
        dim = int(vector_index.get("dimension") or vector_manifest.get("embedding_model", {}).get("dimension") or 384)
        vectors_name = _safe_text(vector_index.get("vectors") or vector_manifest.get("vectors_f32") or "vectors.f32")
        vector_bytes = _read_payload_bytes_asset(card_path, _candidate_rag_asset_paths(pack, "vectors", vectors_name))
        if not vector_bytes:
            print_log(f"[CinterRAG] vectors.f32 missing pack={pack.get('rag_pack_id')}")
            _RAG_VECTOR_CACHE[cache_key] = None
            return None
        stride = dim * 4
        available_rows = len(vector_bytes) // stride if stride > 0 else 0
        if available_rows <= 0:
            print_log(f"[CinterRAG] vectors.f32 empty pack={pack.get('rag_pack_id')} bytes={len(vector_bytes)} dim={dim}")
            _RAG_VECTOR_CACHE[cache_key] = None
            return None
        runtime_records = _load_rag_runtime_records_from_card(card_path, pack)
        bundle = {
            "dimension": dim,
            "bytes": vector_bytes,
            "rows": rows[:available_rows],
            "available_rows": available_rows,
            "runtime_records": runtime_records,
            "manifest": vector_manifest,
        }
        _RAG_VECTOR_CACHE[cache_key] = bundle
        print_log(
            f"[CinterRAG] loaded vector bundle pack={pack.get('rag_pack_id')} "
            f"rows={min(len(rows), available_rows)} dim={dim} runtime_records={len(runtime_records)}"
        )
        return bundle
    except Exception as exc:
        print_log(f"[CinterRAG] vector bundle load failed pack={pack.get('rag_pack_id')}: {exc!r}")
        _RAG_VECTOR_CACHE[cache_key] = None
        return None


def _retrieve_vector_rag_rows(pack: dict[str, Any], query: str, *, limit: int, function_filter: str = "") -> list[tuple[int, dict[str, Any]]]:
    bundle = _load_rag_vector_bundle(pack)
    if not bundle:
        return []
    dim = int(bundle.get("dimension") or 384)
    query_vec = _rag_hashed_embedding(query, dim=dim)
    if not query_vec or not any(query_vec):
        return []
    vector_bytes = bundle.get("bytes") or b""
    rows = bundle.get("rows") or []
    runtime_records = bundle.get("runtime_records") or {}
    stride = dim * 4
    scored: list[tuple[float, dict[str, Any], dict[str, Any] | None]] = []
    max_rows = min(len(rows), int(bundle.get("available_rows") or 0))
    for row_idx in range(max_rows):
        index_row = rows[row_idx] if isinstance(rows[row_idx], dict) else {}
        rid = _safe_text(index_row.get("record_id"))
        rec = runtime_records.get(rid) if isinstance(runtime_records, dict) else None
        if function_filter:
            fn = _safe_text((rec or {}).get("function") or index_row.get("function"))
            if fn != function_filter:
                continue
        offset = row_idx * stride
        if offset + stride > len(vector_bytes):
            break
        values = struct.unpack_from("<" + "f" * dim, vector_bytes, offset)
        score = sum(query_vec[i] * values[i] for i in range(dim))
        if score <= 0.05:
            continue
        scored.append((score, index_row, rec))
    scored.sort(key=lambda item: item[0], reverse=True)

    out: list[tuple[int, dict[str, Any]]] = []
    pack_id = _safe_text(pack.get("rag_pack_id"))
    for score, index_row, rec in scored[:max(1, min(20, int(limit or 6) * 2))]:
        source_file = _safe_text((rec or {}).get("source_file") or index_row.get("source_file") or "runtime_records.jsonl")
        data = (rec or {}).get("data") if isinstance((rec or {}).get("data"), dict) else (rec or index_row)
        if isinstance(data, dict) and rec:
            data = dict(data)
            for meta_key in ("source_file", "source_path", "domain", "category", "title", "function"):
                if not data.get(meta_key) and (rec or {}).get(meta_key):
                    data[meta_key] = (rec or {}).get(meta_key)
        text = _safe_text((rec or {}).get("text") or data.get("text") if isinstance(data, dict) else "")
        if not text and isinstance(data, dict):
            text = json.dumps(data, ensure_ascii=False)[:1600]
        # Keep vector scores in a comparable range with lexical scores while
        # preserving lexical boosts/demotes later in the merged ranking.
        merged_score = int(34 + max(0.0, min(1.0, score)) * 90)
        out.append((merged_score, {
            "pack_id": pack_id,
            "file": source_file,
            "line": 0,
            "score": merged_score,
            "vector_score": round(float(score), 4),
            "retrieval_mode": "vector",
            "text": text[:1600],
            "data": data if isinstance(data, dict) else {"record_id": _safe_text(index_row.get("record_id")), "text": text},
        }))
    if out:
        print_log(f"[CinterRAG] vector retrieve query={query[:80]!r} pack={pack_id} hits={len(out)}")
    return out


def discover_rag_packs() -> list[dict[str, Any]]:
    # Cinter RAG packs are carried by CONV template/conversation cards. Do not
    # scan loose RAG folders, plugin source directories, or UCREG registry cards
    # at runtime.  Cache the scan by card path/mtime so status and chat requests
    # do not repeatedly unzip/read every CONV payload.
    card_paths = _iter_payload_card_paths()
    signature_parts = []
    for card_path in card_paths:
        try:
            signature_parts.append((card_path, os.path.getmtime(card_path), os.path.getsize(card_path)))
        except Exception:
            signature_parts.append((card_path, 0, 0))
    signature = tuple(signature_parts)
    if _RAG_DISCOVERY_CACHE.get("signature") == signature:
        return list(_RAG_DISCOVERY_CACHE.get("packs") or [])

    packs = []
    seen_pack_ids: set[tuple[str, str]] = set()
    for card_path in card_paths:
        if not _is_conv_rag_source_card(card_path):
            continue
        card_stem = Path(card_path).stem
        manifest_candidates = [
            "RAG/manifest.json",
            "manifest.json",
            "rag/manifest.json",
            f"{card_stem}/RAG/manifest.json",
            f"Templates/{card_stem}/RAG/manifest.json",
        ]
        manifest = _read_payload_json_asset(card_path, manifest_candidates)
        if not isinstance(manifest, dict):
            continue
        pack_id = _safe_text(
            manifest.get("rag_pack_id")
            or manifest.get("pack_id")
            or manifest.get("id")
            or manifest.get("corpus_id")
        )
        if not pack_id:
            continue
        manifest.setdefault("rag_pack_id", pack_id)
        manifest.setdefault("publisher", _safe_text(manifest.get("registry_publisher")))
        manifest.setdefault("game", _safe_text(manifest.get("topic_id")))
        manifest.setdefault("owner_template", _safe_text(manifest.get("template_id")))
        if not _manifest_declares_expected_card_identity(manifest, card_path, pack_id):
            continue
        # Cinter and developer-only Hope share the historical corpus ID but
        # own distinct document collections. Never let one win the other's
        # first-seen slot. All other corpus IDs retain their existing priority.
        owner = _rag_owner_template_for_card(card_path)
        identity = (pack_id, owner if pack_id == "rag.cinter" else "")
        if identity in seen_pack_ids:
            print_log(
                f"[CinterRAG] ignored lower-priority duplicate pack id={pack_id} "
                f"source={os.path.basename(card_path)}"
            )
            continue
        seen_pack_ids.add(identity)
        pack = dict(manifest)
        if owner:
            pack["owner_template"] = owner
        pack["card_path"] = card_path
        pack["manifest_asset_path"] = _safe_text(manifest.get("_asset_path") or "RAG/manifest.json")
        packs.append(pack)
        print_log(
            f"[CinterRAG] discovered pack id={pack_id} game={pack.get('game','')} "
            f"publisher={pack.get('publisher','')} source={os.path.basename(card_path)} "
            f"asset={pack.get('manifest_asset_path')}"
        )
    _RAG_DISCOVERY_CACHE["signature"] = signature
    _RAG_DISCOVERY_CACHE["packs"] = list(packs)
    return packs

def _rag_record_is_recipe(obj: dict[str, Any], fallback_name: str = "") -> bool:
    """Return true for plugin records that are recipe/crafting data."""
    domain_l = _safe_text(obj.get("domain")).lower()
    source_path_l = _safe_text(obj.get("source_path")).lower()
    category_l = _safe_text(obj.get("category")).lower()
    file_l = _safe_text(fallback_name).lower()
    return (
        domain_l == "recipe"
        or "/recipe/" in source_path_l
        or source_path_l.endswith("/recipe")
        or category_l == "recipe"
        or file_l.endswith("recipes.jsonl")
    )


_RAG_CURATED_MARKERS = {
    "curated", "playbook", "strategy", "checklist", "scenario", "guide", "table", "correction"
}


def _rag_record_is_curated(obj: dict[str, Any], fallback_name: str = "") -> bool:
    """Return true for human/plugin-authored strategy records."""
    haystack = " ".join([
        _safe_text(obj.get("domain")),
        _safe_text(obj.get("format")),
        _safe_text(obj.get("category")),
        _safe_text(obj.get("title")),
        _safe_text(fallback_name),
    ]).lower()
    return any(marker in haystack for marker in _RAG_CURATED_MARKERS)

_CRAFTMASTER_FUNNEL_ORDER = [
    "minecraft.recipe.craft",
    "minecraft.resource.find",
    "minecraft.combat.defeat",
    "minecraft.animal.answer",
    "minecraft.farming.grow",
    "minecraft.brewing.brew",
    "minecraft.table.lookup",
    "minecraft.checklist",
    "minecraft.glossary.explain",
    "minecraft.scenario.playbook",
]

_CRAFTMASTER_FUNCTION_LABELS = {
    "minecraft.recipe.craft": "crafting",
    "minecraft.resource.find": "where to find",
    "minecraft.combat.defeat": "combat",
    "minecraft.animal.answer": "animals",
    "minecraft.farming.grow": "farming",
    "minecraft.brewing.brew": "brewing",
    "minecraft.table.lookup": "tables",
    "minecraft.checklist": "checklists",
    "minecraft.glossary.explain": "definitions",
    "minecraft.scenario.playbook": "plans",
}

_CRAFTMASTER_FUNCTION_INTENT_TERMS = {
    "minecraft.recipe.craft": {"craft", "crafting", "recipe", "recipes", "ingredient", "ingredients", "grid", "make", "made"},
    "minecraft.resource.find": {"where", "find", "found", "locate", "located", "location", "get", "obtain", "source"},
    "minecraft.combat.defeat": {"fight", "fighting", "kill", "killing", "defeat", "combat", "battle", "survive", "beat"},
    "minecraft.animal.answer": {"tame", "taming", "breed", "breeding", "animal", "animals", "feed", "food", "pet"},
    "minecraft.farming.grow": {"grow", "growing", "farm", "farming", "crop", "crops", "plant", "harvest"},
    "minecraft.brewing.brew": {"brew", "brewing", "potion", "potions", "splash", "lingering", "redstone", "glowstone"},
    "minecraft.table.lookup": {"table", "spreadsheet", "cheat", "sheet", "chart", "list", "compare", "comparison", "faster", "slower", "fastest", "slowest", "speed", "speeds", "versus", "vs", "travel", "distance", "blocks"},
    "minecraft.checklist": {"checklist", "prepare", "preparation", "bring", "gear", "before", "supplies", "pack"},
    "minecraft.glossary.explain": {"what", "explain", "define", "definition", "meaning", "about"},
    "minecraft.scenario.playbook": {"plan", "help", "stuck", "lost", "rescue", "next", "do", "safe", "safer", "survival"},
}

_CRAFTMASTER_CATEGORY_TO_FUNCTION = {
    "where_to_find": "minecraft.resource.find",
    "resources": "minecraft.resource.find",
    "combat": "minecraft.combat.defeat",
    "animals": "minecraft.animal.answer",
    "farming": "minecraft.farming.grow",
    "brewing": "minecraft.brewing.brew",
    "mob_glossary": "minecraft.glossary.explain",
    "glossary": "minecraft.glossary.explain",
}

_CRAFTMASTER_SCENARIO_CATEGORIES = {
    "survival", "nether", "end", "enchanting", "villagers", "structures", "redstone",
    "conversion", "bedrock_creator", "family", "base", "builds", "exploration", "mining", "playbook",
}

# Generic routing/intent stop-token sets used by the CraftMaster ambiguity and
# correction resolver.  Keep these defined before _CRAFTMASTER_FUNNEL_STOP_TOKENS
# so importing CinterBrain cannot fail during early JSON actions such as
# cinter.conversation.list or cinter.models.list.
_RAG_ROUTING_GENERIC_TOKENS = {
    "a", "an", "the", "to", "of", "in", "on", "for", "from", "with", "without",
    "into", "onto", "at", "by", "as", "it", "this", "that", "these", "those",
    "i", "me", "my", "you", "your", "we", "our", "they", "them", "their",
    "do", "does", "did", "doing", "how", "what", "when", "why", "which", "who",
    "need", "needs", "needed", "get", "got", "getting", "make", "making",
}

_RAG_RECIPE_INTENT_TERMS = set(_CRAFTMASTER_FUNCTION_INTENT_TERMS.get("minecraft.recipe.craft", set())) | set(
    _CRAFTMASTER_FUNCTION_INTENT_TERMS.get("minecraft.brewing.brew", set())
)

_RAG_ACTION_INTENT_TERMS = set()
for _intent_terms in _CRAFTMASTER_FUNCTION_INTENT_TERMS.values():
    _RAG_ACTION_INTENT_TERMS.update(_intent_terms)
_RAG_ACTION_INTENT_TERMS.difference_update(_RAG_RECIPE_INTENT_TERMS)

_CRAFTMASTER_FUNNEL_STOP_TOKENS = _RAG_ROUTING_GENERIC_TOKENS | _RAG_ACTION_INTENT_TERMS | _RAG_RECIPE_INTENT_TERMS | {
    "minecraft", "java", "bedrock", "craftmaster", "please", "want", "know", "tell", "use", "using",
    "are", "am", "is", "was", "were", "and", "or", "cannot", "cant", "can", "could", "would", "should",
    "brew", "brewing", "potion", "potions", "craft", "crafting", "recipe", "recipes", "ingredient", "ingredients",
    "where", "find", "locate", "located", "location", "fight", "kill", "defeat", "combat",
    "tame", "breed", "feed", "grow", "farm", "table", "checklist", "explain", "define",
    "compare", "comparison", "faster", "slower", "fastest", "slowest", "speed", "speeds", "versus", "vs", "travel", "distance", "blocks", "block",
    "type", "types", "typ", "kind", "kinds", "kindof", "kindsof",
}


def _rag_record_function_name(obj: dict[str, Any], fallback_name: str = "") -> str:
    """Return a plugin-declared or data-derived capability function name.

    Generated capability records declare their function in `retrieval` and/or
    nested `data`.  Older curated records do not, so the shared runtime derives a
    function only from generic record metadata such as category/domain/format.
    Domain facts remain in the plugin RAG files; this helper only maps record
    shapes to callable capability names.
    """
    if not isinstance(obj, dict):
        return ""
    profile = obj.get("retrieval") if isinstance(obj.get("retrieval"), dict) else {}
    payload = obj.get("data") if isinstance(obj.get("data"), dict) else {}
    for source in (profile, payload, obj):
        for key in ("function", "capability"):
            value = _safe_text(source.get(key))
            if value:
                return value
    domain = _safe_text(obj.get("domain") or payload.get("domain")).lower()
    category = _safe_text(obj.get("category") or payload.get("category") or payload.get("source_category")).lower()
    fmt = _safe_text(obj.get("format") or payload.get("format") or payload.get("source_format")).lower()
    file_l = _safe_text(fallback_name or obj.get("file")).lower()
    title_l = _safe_text(obj.get("title") or payload.get("title") or payload.get("source_title")).lower()
    if domain == "capability_craft_recipe" or "capability_craft_recipes" in file_l:
        return "minecraft.recipe.craft"
    if domain == "capability_brewing_recipe" or "capability_brewing_recipes" in file_l:
        return "minecraft.brewing.brew"
    if domain == "capability_checklist" or "capability_checklists" in file_l:
        return "minecraft.checklist"
    if domain == "capability_glossary" or "capability_glossary" in file_l:
        return "minecraft.glossary.explain"
    if domain == "capability_scenario" or "capability_scenarios" in file_l:
        return "minecraft.scenario.playbook"
    if fmt == "markdown_table" or title_l.endswith(" table") or "curated_tables" in file_l:
        return "minecraft.table.lookup"
    if category in _CRAFTMASTER_CATEGORY_TO_FUNCTION:
        return _CRAFTMASTER_CATEGORY_TO_FUNCTION[category]
    if fmt == "checklist" or title_l.endswith(" checklist"):
        return "minecraft.checklist"
    if category in _CRAFTMASTER_SCENARIO_CATEGORIES or "playbook" in file_l:
        return "minecraft.scenario.playbook"
    if _rag_record_is_recipe(obj, fallback_name):
        return "minecraft.recipe.craft"
    return ""



def _top_local_hit_function(hits: list[dict[str, Any]] | None) -> tuple[str, str, str]:
    """Return the function/title/kind for the strongest local retrieval hit.

    The first retrieval pass is often more trustworthy than a second-stage
    keyword rewrite for aggregate/table questions.  This helper keeps that
    evidence explicit and safely returns empty values when hits are malformed.
    """
    for hit in hits or []:
        if not isinstance(hit, dict):
            continue
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        function_name = _rag_record_function_name(data, _safe_text(hit.get("file")))
        if not function_name:
            continue
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        title = _safe_text(data.get("title") or payload.get("source_title") or payload.get("title") or hit.get("title"))
        kind = _safe_text(data.get("kind") or payload.get("kind") or hit.get("kind"))
        return function_name, title, kind
    return "", "", ""


def _best_subject_hit_for_prompt(prompt: str, hits: list[dict[str, Any]] | None, allowed_functions: set[str] | None = None) -> dict[str, Any] | None:
    """Pick the strongest hit whose public subject overlaps the user topic.

    This is used when a broad list/table-shaped question does not have real
    table evidence.  It prevents generic capability rows such as tame/checklist
    records from becoming a fake table while still allowing a specific local
    record, like a find-location or glossary record, to answer the named thing.
    """
    prompt_tokens = _aggregate_focus_tokens(prompt) or _rag_distinctive_query_tokens(_rag_expand_compound_query_tokens(prompt, _tokenize(prompt)))
    if not prompt_tokens:
        return None
    best: tuple[int, int, int, dict[str, Any]] | None = None
    for index, hit in enumerate(hits or []):
        if not isinstance(hit, dict):
            continue
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        function_name = _rag_record_function_name(data, _safe_text(hit.get("file")))
        if allowed_functions and function_name not in allowed_functions:
            continue
        title_tokens = _hit_title_focus_tokens(hit)
        overlap = prompt_tokens & title_tokens
        if not overlap:
            continue
        score = int(float(hit.get("score") or 0)) if str(hit.get("score") or "").replace(".", "", 1).isdigit() else 0
        direct_bonus = 20 if _safe_text(data.get("kind") or hit.get("kind")).lower() == "direct_answer" else 0
        candidate = (len(overlap), score + direct_bonus, -index, hit)
        if best is None or candidate[:3] > best[:3]:
            best = candidate
    return best[3] if best else None


def _singular_query_token(token: str) -> str:
    """Return a small, routing-only singular form for list matching."""
    t = _safe_text(token).lower().strip()
    if not t:
        return ""
    irregular = {"woods": "wood", "planks": "plank", "logs": "log", "trees": "tree", "doors": "door"}
    if t in irregular:
        return irregular[t]
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    if t.endswith("es") and len(t) > 4:
        return t[:-2]
    if t.endswith("s") and len(t) > 3:
        return t[:-1]
    return t


def _aggregate_query_tokens(prompt: str, tokens: set[str] | None = None) -> set[str]:
    """Normalize prompt tokens used to match broad list answers."""
    raw_tokens = set(tokens or _rag_expand_compound_query_tokens(prompt, _tokenize(prompt)))
    normalized: set[str] = set()
    for token in raw_tokens:
        t = _safe_text(token).lower()
        if not t:
            continue
        normalized.add(t)
        normalized.add(_singular_query_token(t))
        if t in {"typ", "type", "types"}:
            normalized.update({"typ", "type", "types"})
        if t in {"kindof", "kindsof", "kind", "kinds"}:
            normalized.update({"kind", "kinds"})
    return {t for t in normalized if t}


def _query_prefers_aggregate_table(prompt: str, tokens: set[str] | None = None) -> bool:
    """Return true for broad list/source/comparison questions.

    This preserves list/table intent before the function funnel sees generated
    recipe or glossary records.  Kids often ask for "all the woods" or "all
    the plank types" rather than saying "show a table", so plural item words
    are normalized before scoring.
    """
    q_l = _safe_text(prompt).lower()
    normalized_tokens = _aggregate_query_tokens(prompt, tokens)
    aggregate_phrases = (
        "all the ways", "all ways", "every way", "ways to make", "ways to get",
        "all sources", "all source", "all the different", "all different", "different types",
        "different kinds", "types of", "kinds of", "kind of", "kindsof", "kindof",
        "all the", "what are all", "what're all", "sources of", "source table",
        "list of", "table of", "cheat sheet", "spreadsheet",
        "compare", "comparison", "versus", " vs ", "what is faster", "what's faster", "which is faster",
    )
    if any(phrase in q_l for phrase in aggregate_phrases):
        return True
    aggregate_words = {"all", "every", "different", "type", "types", "typ", "kind", "kinds", "source", "sources", "ways", "list", "table"}
    question_words = {"make", "get", "find", "where", "how", "what", "are", "is", "show", "give", "many"}
    return bool((normalized_tokens & aggregate_words) and (normalized_tokens & question_words))

def _extract_function_subject(prompt: str, function_name: str, hits: list[dict[str, Any]] | None = None) -> str:
    """Pick the entity/topic phrase for a rewritten function prompt."""
    hits = hits or []
    user_prompt = _strip_synthetic_context(prompt) or _safe_text(prompt)
    prompt_for_tokens = user_prompt
    # If this is a tiny contextual follow-up, use only the meaningful previous
    # question as a secondary subject source.  Never let labels like
    # "Context", "intent", or "previous question" become entity words.
    if function_name == "minecraft.table.lookup":
        q_clean = re.sub(r"\b(show|give|tell|me|the|a|an|local|table|chart|cheat|sheet|for|what|which|is|are|do|does|did|it|take|to|travel|all|different|type|types|typ|kind|kinds|kindof|kindsof|of)\b", " ", user_prompt, flags=re.I)
        q_clean = re.sub(r"[^a-zA-Z0-9]+", " ", q_clean)
        q_clean = re.sub(r"\s+", " ", q_clean).strip()
        if q_clean:
            return q_clean[:96]

    previous_match = re.search(r"previous question\s*=\s*([^.;]+)", _safe_text(prompt), flags=re.I)
    if len(re.findall(r"[a-z0-9']+", user_prompt.lower())) <= 3 and previous_match:
        prompt_for_tokens = previous_match.group(1).strip()

    tokens = _rag_expand_compound_query_tokens(prompt_for_tokens, _tokenize(prompt_for_tokens))
    subject_tokens = []
    for t in tokens:
        if t in _CRAFTMASTER_FUNNEL_STOP_TOKENS:
            continue
        # Drop fused chat tokens like "killthe" once the generic expander has
        # recovered the real intent word.  Keeping the fused token makes the
        # rewritten prompt look wrong and can hurt exact entity matching.
        if any(term in t and term != t for term in (_RAG_ACTION_INTENT_TERMS | _RAG_RECIPE_INTENT_TERMS | {"where", "what", "how"})):
            continue
        subject_tokens.append(t)
    prompt_subject = " ".join(subject_tokens[:6]).strip()

    # For direct entity lookups, the user's noun phrase is safer than blindly
    # copying the first generated/local neighbor.  A generic request like
    # "make a boat" should stay "boat" rather than becoming whichever boat
    # variant the vector index happened to return first.
    prompt_subject_first_functions = {
        "minecraft.recipe.craft",
        "minecraft.resource.find",
        "minecraft.combat.defeat",
        "minecraft.animal.answer",
        "minecraft.farming.grow",
        "minecraft.brewing.brew",
        "minecraft.glossary.explain",
    }
    if prompt_subject and function_name in prompt_subject_first_functions:
        return prompt_subject

    for hit in hits[:3]:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        if _rag_record_function_name(data, _safe_text(hit.get("file"))) != function_name:
            continue
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        profile = data.get("retrieval") if isinstance(data.get("retrieval"), dict) else {}
        for value in (
            payload.get("source_title"), payload.get("result"), payload.get("result_terms"),
            payload.get("entity_id"), payload.get("topic_id"), payload.get("scenario_id"),
            data.get("title"), profile.get("recipe_id"), profile.get("brewing_recipe_id"),
        ):
            if isinstance(value, dict):
                # Generated recipe payloads can store structured JSON objects;
                # never expose those as a rewritten subject.
                continue
            if isinstance(value, (list, tuple)) and value:
                value = next((_safe_text(v) for v in reversed(value) if not isinstance(v, dict) and _safe_text(v)), "")
            text = _safe_text(value)
            if text:
                text = re.sub(r"\b(what is|where to find|how to|checklist|table)\b", "", text, flags=re.I).strip(" -:")
                if text:
                    return text
    if prompt_subject:
        return prompt_subject
    # Keep short follow-ups readable in status text even when context supplied
    # the real target later in the prompt.
    clean = re.sub(r"\b(context|previous question|intent)\b.*$", "", _safe_text(user_prompt), flags=re.I).strip(" .:;")
    return clean[:80]


def _rewrite_for_function(function_name: str, subject: str, prompt: str) -> str:
    subject = _safe_text(subject) or _safe_text(prompt)
    if function_name == "minecraft.recipe.craft":
        return f"minecraft.recipe.craft: What is the crafting recipe for {subject}?"
    if function_name == "minecraft.resource.find":
        return f"minecraft.resource.find: Where do I find {subject}?"
    if function_name == "minecraft.combat.defeat":
        return f"minecraft.combat.defeat: How do I defeat {subject}?"
    if function_name == "minecraft.animal.answer":
        return f"minecraft.animal.answer: How do I tame, breed, or feed {subject}?"
    if function_name == "minecraft.farming.grow":
        return f"minecraft.farming.grow: How do I grow or farm {subject}?"
    if function_name == "minecraft.brewing.brew":
        return f"minecraft.brewing.brew: What is the brewing recipe for {subject}?"
    if function_name == "minecraft.table.lookup":
        return f"minecraft.table.lookup: Show the local table for {subject}."
    if function_name == "minecraft.checklist":
        return f"minecraft.checklist: What checklist should I use for {subject}?"
    if function_name == "minecraft.glossary.explain":
        return f"minecraft.glossary.explain: What is {subject}?"
    if function_name == "minecraft.scenario.playbook":
        return f"minecraft.scenario.playbook: What should I do for this scenario: {subject}?"
    return _safe_text(prompt)


def _score_function_from_prompt(prompt: str) -> dict[str, int]:
    prompt = _strip_synthetic_context(prompt) or _safe_text(prompt)
    q_l = _safe_text(prompt).lower()
    tokens = _rag_expand_compound_query_tokens(prompt, _tokenize(prompt))
    scores = {name: 0 for name in _CRAFTMASTER_FUNNEL_ORDER}
    for name, terms in _CRAFTMASTER_FUNCTION_INTENT_TERMS.items():
        scores[name] += 8 * len(_rag_token_overlap(tokens, terms, fuzzy=False))
    phrase_rules = [
        ("minecraft.recipe.craft", ("recipe for", "crafting recipe", "how do i craft", "how do we craft", "how do i make", "how do we make", "make a", "make an"), 34),
        ("minecraft.brewing.brew", ("brew", "potion", "splash", "lingering"), 30),
        ("minecraft.scenario.playbook", ("how do i get to", "how do we get to", "how can i get to", "how can we get to", "how do i go to", "how do we go to", "how do i reach", "how do we reach", "how do i enter", "how do we enter", "find a way to", "get into", "go into", "reach the", "enter the"), 34),
        ("minecraft.resource.find", ("where do i find", "where do we find", "where can i find", "how do i get", "how do we get"), 30),
        ("minecraft.combat.defeat", ("how do i kill", "how do we kill", "how do i defeat", "how do we defeat", "fight the", "beat the"), 30),
        ("minecraft.animal.answer", ("how do i tame", "how do we tame", "how do i breed", "what do i feed", "what do they eat"), 30),
        ("minecraft.farming.grow", ("how do i grow", "how do we grow", "how do i farm", "how do we farm"), 30),
        ("minecraft.table.lookup", ("cheat sheet", "spreadsheet", "show me a table", "table of", "list of", "compare", "comparison", "versus", " vs ", "faster than", "slower than", "what is faster", "what's faster", "which is faster", "which one is faster", "how fast", "how long does it take", "travel 1000 blocks"), 44),
        ("minecraft.checklist", ("what should i bring", "what should we bring", "prepare for", "checklist for", "before i go", "before we go"), 28),
        ("minecraft.glossary.explain", ("what is", "what are", "explain", "define", "tell me about"), 26),
        ("minecraft.scenario.playbook", ("what should i do", "what should we do", "we are stuck", "i am stuck", "lost in", "help me", "help us"), 24),
    ]
    for name, phrases, points in phrase_rules:
        if any(p in q_l for p in phrases):
            scores[name] += points

    # Broad list/table questions should never fall into glossary just because
    # they start with "what are". The data pack owns whether a matching table
    # exists; the shared funnel only preserves the user intent shape.
    if _query_prefers_aggregate_table(prompt, set(tokens)):
        scores["minecraft.table.lookup"] += 42
        scores["minecraft.glossary.explain"] = max(0, scores["minecraft.glossary.explain"] - 28)
        scores["minecraft.recipe.craft"] = max(0, scores["minecraft.recipe.craft"] - 10)

    # Comparative, speed, and travel-time prompts are table/cheat-sheet asks,
    # not glossary asks.  The shared brain does not hard-code which items win;
    # it only routes the question shape to plugin-owned local comparison data.
    comparative_table_prompt = (
        "what is faster" in q_l
        or "what's faster" in q_l
        or "which is faster" in q_l
        or "which one is faster" in q_l
        or "faster than" in q_l
        or "slower than" in q_l
        or " versus " in f" {q_l} "
        or " vs " in f" {q_l} "
        or "how long does it take" in q_l
        or bool(re.search(r"\b[0-9]+\s+blocks?\b", q_l))
    )
    if comparative_table_prompt:
        scores["minecraft.table.lookup"] += 48
        scores["minecraft.glossary.explain"] = max(0, scores["minecraft.glossary.explain"] - 24)
        scores["minecraft.resource.find"] = max(0, scores["minecraft.resource.find"] - 12)
        scores["minecraft.checklist"] = max(0, scores["minecraft.checklist"] - 12)

    # "Make/build a <structure/place>" is often a player wording for finding or
    # reaching a world location, not crafting a nearby block with a similar
    # name.  Keep the data generic: this only recognizes structure-shaped nouns;
    # the RAG records still decide the actual answer.
    structure_terms = {"fortress", "stronghold", "village", "temple", "mansion", "bastion", "city", "outpost", "monument", "chamber", "trial"}
    if (tokens & {"make", "build"}) and (tokens & structure_terms):
        scores["minecraft.resource.find"] += 44
        scores["minecraft.scenario.playbook"] += 12
        scores["minecraft.recipe.craft"] = max(0, scores["minecraft.recipe.craft"] - 30)
    # Direct precedence for recipe vs action collisions: "make a potion" is a
    # brewing function, while "make a shield" is a craft recipe.
    if scores["minecraft.brewing.brew"] > 0 and ("potion" in tokens or "brew" in tokens or "brewing" in tokens):
        scores["minecraft.recipe.craft"] = max(0, scores["minecraft.recipe.craft"] - 16)

    # "Find/get" can mean either acquire a thing or reach a place.  The shared
    # funnel only recognizes the reusable verb/preposition shape; plugin data
    # still owns which subjects are valid destinations and which records answer
    # them.
    if _query_prefers_destination_procedure(prompt, tokens):
        scores["minecraft.scenario.playbook"] += 22
        scores["minecraft.checklist"] += 8
        scores["minecraft.resource.find"] = max(0, scores["minecraft.resource.find"] - 18)
    return scores



def _query_prefers_destination_procedure(prompt: str, tokens: set[str]) -> bool:
    """Return true when a find/get question is about reaching a place.

    This intentionally stays domain-neutral.  Plugins still own the place
    names and destination records; the shared funnel only recognizes that
    phrases like "get to", "go to", "reach", and "enter" describe a
    procedure/destination, not an item pickup.
    """
    q_l = _safe_text(prompt).lower()
    destination_phrases = (
        "how do i get to", "how do we get to", "how can i get to", "how can we get to",
        "how do i go to", "how do we go to", "how can i go to", "how can we go to",
        "how do i reach", "how do we reach", "how can i reach", "how can we reach",
        "how do i enter", "how do we enter", "how can i enter", "how can we enter",
        "where is the way to", "find a way to", "get into", "go into", "enter the", "reach the",
    )
    if any(phrase in q_l for phrase in destination_phrases):
        return True
    # Generic fallback for typo-normalized or punctuation-heavy prompts where
    # phrase matching may miss but the verb/preposition shape is still clear.
    return bool((tokens & {"reach", "enter"}) or ((tokens & {"go", "get", "travel"}) and "to" in tokens))

def _funnel_failure_response(prompt: str, cfg: ConvType, funnel: dict[str, Any]) -> str:
    functions = ", ".join(_CRAFTMASTER_FUNNEL_ORDER)
    if _safe_text(funnel.get("reason")) == "capability_help":
        return _conversation_capability_answer(cfg)
    if _safe_text(funnel.get("reason")) == "generic_chat":
        return "I do not have that in my memory banks yet. Try a recipe, place, mob, potion, table, or checklist."
    print_log(
        "[CinterFunctionFunnel] user-visible fallback hidden details "
        f"original={_strip_synthetic_context(prompt) or prompt!r} "
        f"available={','.join(_CRAFTMASTER_FUNNEL_ORDER)}"
    )
    return "I do not have enough in my memory banks to answer that yet. Try asking it a different way."


def _rewrite_prompt_to_function(prompt: str, cfg: ConvType, rag: dict[str, Any], preliminary_hits: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Rewrite CraftMaster prompts to one of the finite local functions.

    Other CONV modes are left unchanged.  For CraftMaster, this is the function
    funnel: either produce a deterministic function call prompt or fail closed so
    the model does not free-answer outside the local capability surface.
    """
    if cfg.conv_type != "CONV-CRFT":
        return {"ok": True, "enabled": False, "rewritten_prompt": prompt, "original_prompt": prompt, "function_name": "", "confidence": 1.0}

    user_prompt = _strip_synthetic_context(prompt) or _safe_text(prompt)
    if _is_capability_help_prompt(user_prompt):
        print_log(f"[CinterFunctionFunnel] fail reason=capability_help prompt={prompt[:120]!r}")
        return {"ok": False, "enabled": True, "reason": "capability_help", "original_prompt": prompt, "rewritten_prompt": "", "function_name": "", "confidence": 0.0, "scores": {}}
    if _is_generic_chat_prompt(user_prompt):
        print_log(f"[CinterFunctionFunnel] fail reason=generic_chat prompt={prompt[:120]!r}")
        return {"ok": False, "enabled": True, "reason": "generic_chat", "original_prompt": prompt, "rewritten_prompt": "", "function_name": "", "confidence": 0.0, "scores": {}}

    explicit_match = re.match(r"^\s*(minecraft\.[a-z0-9_.]+)\s*:\s*(.+?)\s*$", _safe_text(prompt), flags=re.I | re.S)
    if explicit_match:
        explicit_function = explicit_match.group(1).lower()
        explicit_subject = _safe_text(explicit_match.group(2))
        if explicit_function in _CRAFTMASTER_FUNNEL_ORDER and explicit_subject:
            print_log(
                f"[CinterFunctionFunnel] locked explicit function "
                f"function={explicit_function} subject={explicit_subject[:100]!r}"
            )
            return {
                "ok": True,
                "enabled": True,
                "function_name": explicit_function,
                "function_label": _CRAFTMASTER_FUNCTION_LABELS.get(explicit_function, explicit_function),
                "subject": explicit_subject,
                "original_prompt": prompt,
                "rewritten_prompt": f"{explicit_function}: {explicit_subject}",
                "confidence": 0.99,
                "scores": {explicit_function: 100},
                "route_reason": "explicit_function_prompt",
            }

    hits = preliminary_hits or []
    prompt_scores = _score_function_from_prompt(prompt)
    hit_scores = {name: 0 for name in _CRAFTMASTER_FUNNEL_ORDER}
    for index, hit in enumerate(hits[:8]):
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        function_name = _rag_record_function_name(data, _safe_text(hit.get("file")))
        if function_name in hit_scores:
            hit_scores[function_name] += max(4, 18 - (index * 2)) + min(20, int(hit.get("score") or 0) // 10)
    top_hit_function, top_hit_title, top_hit_kind = _top_local_hit_function(hits)
    prompt_tokens = set(re.findall(r"[a-z0-9']+", user_prompt.lower()))
    if _is_context_pronoun_followup(prompt) and top_hit_function and top_hit_title:
        rewritten = f"{top_hit_function}: {top_hit_title}"
        print_log(
            f"[CinterFunctionFunnel] locked context follow-up target "
            f"function={top_hit_function} title={top_hit_title!r} prompt={user_prompt[:100]!r}"
        )
        return {
            "ok": True,
            "enabled": True,
            "function_name": top_hit_function,
            "function_label": _CRAFTMASTER_FUNCTION_LABELS.get(top_hit_function, top_hit_function),
            "subject": top_hit_title,
            "original_prompt": prompt,
            "rewritten_prompt": rewritten,
            "confidence": 0.99,
            "scores": {top_hit_function: 100},
            "route_reason": "context_followup_top_hit",
        }
    if _looks_like_correction_intent(user_prompt) and top_hit_function and top_hit_title:
        # Correction turns such as "no, I said nether fortress" already have
        # strong first-pass evidence for the corrected subject.  Lock that
        # title instead of rewriting it into a broader checklist/prep question.
        rewritten = f"{top_hit_function}: {top_hit_title}"
        print_log(
            f"[CinterFunctionFunnel] locked correction evidence "
            f"function={top_hit_function} title={top_hit_title!r} prompt={user_prompt[:100]!r}"
        )
        return {
            "ok": True,
            "enabled": True,
            "function_name": top_hit_function,
            "function_label": _CRAFTMASTER_FUNCTION_LABELS.get(top_hit_function, top_hit_function),
            "subject": top_hit_title,
            "original_prompt": prompt,
            "rewritten_prompt": rewritten,
            "confidence": 0.99,
            "scores": {top_hit_function: 100},
            "route_reason": "correction_top_hit",
        }

    top_table_hit = next(
        (hit for hit in hits[:4]
         if _rag_record_function_name((hit.get("data") if isinstance(hit.get("data"), dict) else {}), _safe_text(hit.get("file"))) == "minecraft.table.lookup"),
        None,
    )
    if top_table_hit and _table_hit_matches_variant_location_prompt(user_prompt, top_table_hit):
        data = top_table_hit.get("data") if isinstance(top_table_hit.get("data"), dict) else {}
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        table_title = _safe_text(data.get("title") or payload.get("source_title") or payload.get("title") or top_table_hit.get("title"))
        print_log(
            f"[CinterFunctionFunnel] locked variant/location table evidence "
            f"function=minecraft.table.lookup title={table_title!r} prompt={user_prompt[:100]!r}"
        )
        return {
            "ok": True,
            "enabled": True,
            "function_name": "minecraft.table.lookup",
            "function_label": _CRAFTMASTER_FUNCTION_LABELS.get("minecraft.table.lookup", "table or cheat sheet"),
            "subject": table_title or _extract_function_subject(prompt, "minecraft.table.lookup", hits),
            "original_prompt": prompt,
            "rewritten_prompt": _rewrite_for_function("minecraft.table.lookup", table_title, prompt),
            "confidence": 0.98,
            "scores": {**prompt_scores, **{"minecraft.table.lookup": max(prompt_scores.get("minecraft.table.lookup", 0), 98)}},
            "route_reason": "variant_location_table_evidence",
        }

    aggregate_preferred = _query_prefers_aggregate_table(user_prompt, prompt_tokens)
    aggregate_from_hits = _aggregate_list_from_hits(user_prompt, hits) if aggregate_preferred else ""
    if aggregate_from_hits:
        # Broad list prompts should render the visible list/table directly from
        # first-pass local evidence.  Do not send them through a second routed
        # lookup where a nearby but wrong table can win (for example a flower
        # table answering a tree/wood list).
        subject = top_hit_title or _extract_function_subject(prompt, "minecraft.table.lookup", hits)
        print_log(
            f"[CinterFunctionFunnel] locked aggregate preliminary evidence "
            f"function=minecraft.table.lookup subject={subject[:80]!r} prompt={user_prompt[:100]!r}"
        )
        return {
            "ok": True,
            "enabled": True,
            "function_name": "minecraft.table.lookup",
            "function_label": _CRAFTMASTER_FUNCTION_LABELS.get("minecraft.table.lookup", "table or cheat sheet"),
            "subject": subject,
            "original_prompt": prompt,
            "rewritten_prompt": _rewrite_for_function("minecraft.table.lookup", subject, prompt),
            "confidence": 0.96,
            "scores": {**prompt_scores, **{"minecraft.table.lookup": max(prompt_scores.get("minecraft.table.lookup", 0), 96)}},
            "route_reason": "aggregate_list_from_preliminary_hits",
        }

    if aggregate_preferred and not aggregate_from_hits:
        specific_hit = _best_subject_hit_for_prompt(
            user_prompt,
            hits,
            {"minecraft.resource.find", "minecraft.glossary.explain", "minecraft.animal.answer"},
        )
        if specific_hit:
            data = specific_hit.get("data") if isinstance(specific_hit.get("data"), dict) else {}
            payload = data.get("data") if isinstance(data.get("data"), dict) else {}
            specific_function = _rag_record_function_name(data, _safe_text(specific_hit.get("file")))
            specific_title = _safe_text(data.get("title") or payload.get("source_title") or payload.get("title") or specific_hit.get("title"))
            rewritten = f"{specific_function}: {specific_title}"
            print_log(
                f"[CinterFunctionFunnel] aggregate had no renderable table; locked specific evidence "
                f"function={specific_function} title={specific_title!r} prompt={user_prompt[:100]!r}"
            )
            return {
                "ok": True,
                "enabled": True,
                "function_name": specific_function,
                "function_label": _CRAFTMASTER_FUNCTION_LABELS.get(specific_function, specific_function),
                "subject": specific_title,
                "original_prompt": prompt,
                "rewritten_prompt": rewritten,
                "confidence": 0.97,
                "scores": {**prompt_scores, **{specific_function: max(prompt_scores.get(specific_function, 0), 97)}},
                "route_reason": "aggregate_no_table_specific_hit",
            }

    if top_hit_function == "minecraft.table.lookup" and aggregate_preferred:
        # Direct local table evidence is decisive for aggregate/table-shaped
        # prompts when there is no better first-pass aggregate list to render.
        subject = top_hit_title or _extract_function_subject(prompt, "minecraft.table.lookup", hits)
        rewritten = _rewrite_for_function("minecraft.table.lookup", subject, prompt)
        print_log(
            f"[CinterFunctionFunnel] locked direct table evidence "
            f"function=minecraft.table.lookup title={top_hit_title!r} kind={top_hit_kind!r} prompt={user_prompt[:100]!r}"
        )
        return {
            "ok": True,
            "enabled": True,
            "function_name": "minecraft.table.lookup",
            "function_label": _CRAFTMASTER_FUNCTION_LABELS.get("minecraft.table.lookup", "Tables, comparisons, or cheat sheets"),
            "subject": subject,
            "original_prompt": prompt,
            "rewritten_prompt": rewritten,
            "confidence": 0.99,
            "scores": {**prompt_scores, **{"minecraft.table.lookup": max(prompt_scores.get("minecraft.table.lookup", 0), 100)}},
            "route_reason": "direct_table_evidence",
        }

    prompt_best = max(_CRAFTMASTER_FUNNEL_ORDER, key=lambda name: prompt_scores.get(name, 0))
    prompt_best_score = prompt_scores.get(prompt_best, 0)

    matched_subject_hit = _best_subject_hit_for_prompt(user_prompt, hits, set(_CRAFTMASTER_FUNNEL_ORDER))
    if matched_subject_hit and prompt_best in {"minecraft.recipe.craft", "minecraft.resource.find", "minecraft.brewing.brew", "minecraft.glossary.explain", "minecraft.combat.defeat", "minecraft.animal.answer", "minecraft.farming.grow"}:
        data = matched_subject_hit.get("data") if isinstance(matched_subject_hit.get("data"), dict) else {}
        matched_function = _rag_record_function_name(data, _safe_text(matched_subject_hit.get("file")))
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        matched_title = _safe_text(data.get("title") or payload.get("source_title") or payload.get("title") or matched_subject_hit.get("title"))
        try:
            matched_score = int(matched_subject_hit.get("score") or 0)
        except Exception:
            matched_score = 0
        # Let strong first-pass evidence preserve the user's actual subject,
        # but only when the hit covers every meaningful subject word.  A partial
        # overlap such as "laser sword" -> "Copper Sword" is not a local match.
        prompt_subject_for_function = _extract_function_subject(prompt, matched_function, hits)
        prompt_subject_tokens = _rag_atomic_subject_tokens(prompt_subject_for_function or prompt)
        original_subject_tokens = _rag_atomic_subject_tokens(prompt)
        matched_title_tokens = _hit_title_focus_tokens(matched_subject_hit)
        matched_title_atoms = set()
        for title_token in matched_title_tokens:
            for piece in str(title_token).split("_"):
                piece = _singular_query_token(piece)
                if piece and len(piece) >= 3 and piece not in _CRAFTMASTER_FUNNEL_STOP_TOKENS:
                    matched_title_atoms.add(piece)
        # The function subject can intentionally collapse to a broad head noun
        # for the second-pass query. Do not let that broad subject reject a
        # first-pass exact compound hit that the original prompt actually named
        # (for example, "iron door" must keep the Iron Door record instead of
        # rewriting the query to generic "iron"). Compare atomic title words
        # instead of compound helper tokens so "iron_door" does not count as an
        # extra variant word beyond the user's "iron door" prompt.
        title_has_extra_variant_words = bool(
            len(prompt_subject_tokens) == 1
            and matched_title_atoms
            and not matched_title_atoms.issubset(prompt_subject_tokens)
            and not matched_title_atoms.issubset(original_subject_tokens)
        )
        hit_covers_prompt_subject = _rag_hit_covers_all_subject_atoms(prompt, matched_subject_hit) or bool(
            original_subject_tokens and original_subject_tokens.issubset(matched_title_atoms)
        )
        if (
            matched_function
            and matched_title
            and matched_score >= 180
            and hit_covers_prompt_subject
            and not title_has_extra_variant_words
        ):
            locked_subject = matched_title
            rewritten = _rewrite_for_function(matched_function, locked_subject, prompt)
            print_log(
                f"[CinterFunctionFunnel] locked subject-matched preliminary evidence "
                f"function={matched_function} title={matched_title!r} score={matched_score} prompt={user_prompt[:100]!r}"
            )
            return {
                "ok": True,
                "enabled": True,
                "function_name": matched_function,
                "function_label": _CRAFTMASTER_FUNCTION_LABELS.get(matched_function, matched_function),
                "subject": locked_subject,
                "original_prompt": prompt,
                "rewritten_prompt": rewritten,
                "confidence": 0.97,
                "scores": {**prompt_scores, **{matched_function: max(prompt_scores.get(matched_function, 0), matched_score)}},
                "route_reason": "subject_matched_preliminary_evidence",
            }
        if matched_function and matched_title and matched_score >= 180:
            print_log(
                f"[CinterFunctionFunnel] ignored partial/variant preliminary evidence "
                f"function={matched_function} title={matched_title!r} score={matched_score} "
                f"subject={sorted(prompt_subject_tokens)} original_subject={sorted(original_subject_tokens)} "
                f"title_atoms={sorted(matched_title_atoms)} title_tokens={sorted(matched_title_tokens)} "
                f"hit_covers_prompt_subject={hit_covers_prompt_subject} prompt={user_prompt[:100]!r}"
            )

    combined = {name: prompt_scores.get(name, 0) + hit_scores.get(name, 0) for name in _CRAFTMASTER_FUNNEL_ORDER}

    # Broad "find/get" language is intentionally allowed to be corrected by
    # plugin-owned retrieval evidence.  That keeps the shared brain neutral:
    # it does not know which subjects are places, resources, cards, rules, etc.;
    # it only lets a weak generic route yield to a much stronger compatible
    # destination/procedure record from the active plugin pack.
    if (
        prompt_best == "minecraft.resource.find"
        and prompt_best_score <= 16
        and hit_scores.get("minecraft.scenario.playbook", 0) >= hit_scores.get("minecraft.resource.find", 0) + 8
    ):
        prompt_best = "minecraft.scenario.playbook"
        prompt_best_score = max(prompt_best_score, 8)

    if prompt_best_score >= 8:
        # The user's verb phrase owns the function choice.  Preliminary RAG hits
        # are allowed to identify the subject/title, but broad generated
        # checklist records must not turn "brew", "tame", "where", or "kill"
        # into minecraft.checklist just because a checklist-flavored duplicate
        # happened to score first.
        best = prompt_best
        best_score = prompt_best_score + min(12, hit_scores.get(prompt_best, 0))
        runner_up = max([prompt_scores.get(name, 0) for name in _CRAFTMASTER_FUNNEL_ORDER if name != best] or [0])
    else:
        best = max(_CRAFTMASTER_FUNNEL_ORDER, key=lambda name: combined.get(name, 0))
        best_score = combined.get(best, 0)
        runner_up = max([combined.get(name, 0) for name in _CRAFTMASTER_FUNNEL_ORDER if name != best] or [0])
    if best_score < 8:
        print_log(f"[CinterFunctionFunnel] fail reason=no_function score={best_score} prompt={prompt[:120]!r}")
        return {"ok": False, "enabled": True, "reason": "no_function", "original_prompt": prompt, "rewritten_prompt": "", "function_name": "", "confidence": 0.0, "scores": combined}
    if runner_up and best_score - runner_up < 3 and best_score < 30:
        print_log(f"[CinterFunctionFunnel] fail reason=ambiguous best={best} score={best_score} runner_up={runner_up} prompt={prompt[:120]!r}")
        return {"ok": False, "enabled": True, "reason": "ambiguous", "original_prompt": prompt, "rewritten_prompt": "", "function_name": "", "confidence": 0.0, "scores": combined}
    subject = _extract_function_subject(prompt, best, hits)
    rewritten = _rewrite_for_function(best, subject, prompt)
    confidence = round(min(0.99, max(0.35, best_score / max(40.0, best_score + runner_up + 1))), 2)
    print_log(
        f"[CinterFunctionFunnel] function={best} confidence={confidence} "
        f"subject={subject[:80]!r} rewritten={rewritten[:140]!r}"
    )
    return {
        "ok": True,
        "enabled": True,
        "function_name": best,
        "function_label": _CRAFTMASTER_FUNCTION_LABELS.get(best, best),
        "subject": subject,
        "original_prompt": prompt,
        "rewritten_prompt": rewritten,
        "confidence": confidence,
        "scores": combined,
    }

def _rag_matches_conversation(pack: dict[str, Any], conv_type: str) -> bool:
    if pack.get("rag_pack_id") != "rag.cinter":
        return True
    return pack.get("owner_template") == (conv_type or "CONV-CINTER").upper()


def retrieve_rag(query: str, pack_ids: list[str] | None = None, game: str = "", limit: int = 6, function_filter: str = "", *, conv_type: str = "CONV-CINTER") -> list[dict[str, Any]]:
    wanted = {p for p in (pack_ids or []) if p}
    query_tokens = _rag_expand_compound_query_tokens(query, _tokenize(query))
    if not query_tokens:
        print_log("[CinterRAG] retrieve skipped: empty query")
        return []
    query_wants_recipe = _rag_query_wants_recipe(query, query_tokens)
    query_wants_action = _rag_query_wants_action(query, query_tokens)
    rows: list[tuple[int, dict[str, Any]]] = []
    for pack in discover_rag_packs():
        pack_id = pack.get("rag_pack_id", "")
        if wanted and pack_id not in wanted:
            continue
        if not _rag_matches_conversation(pack, conv_type):
            continue
        if game and str(pack.get("game", "")).lower() not in ("", game.lower()):
            continue
        card_path = _safe_text(pack.get("card_path"))
        if not card_path:
            continue
        rows.extend(_retrieve_vector_rag_rows(pack, query, limit=limit, function_filter=function_filter))
        for logical_key, fallback_name in _rag_file_specs_for_pack(pack):
            if not _safe_text(fallback_name).lower().endswith(".jsonl"):
                continue
            text_blob = _read_payload_text_asset(card_path, _candidate_rag_asset_paths(pack, logical_key, fallback_name))
            if not text_blob:
                continue
            for line_no, line in enumerate(text_blob.splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                    if not isinstance(obj, dict):
                        obj = {"text": line.strip()}
                except Exception:
                    obj = {"text": line.strip()}
                if function_filter:
                    record_function = _rag_record_function_name(obj, fallback_name)
                    if record_function != function_filter:
                        continue
                text = " ".join(str(obj.get(k, "")) for k in ("text", "summary", "name", "card_name", "oracle_text", "description", "game_plan", "deckbuilding_notes"))
                # Score broad body matches, but strongly prefer curated metadata
                # matches.  Without this, common words such as "checklist" can
                # rank a generic starter checklist above the exact Nether/Ender/
                # brewing/taming record the user asked for.
                body_tokens = _tokenize(text + " " + json.dumps(obj, ensure_ascii=False)[:1200])
                title_tokens = _tokenize(obj.get("title", ""))
                category_tokens = _tokenize(obj.get("category", ""))
                format_tokens = _tokenize(obj.get("format", ""))
                tag_tokens = _tokenize(" ".join(str(t) for t in (obj.get("tags") or [])))
                source_path_l = _safe_text(obj.get("source_path")).lower()
                domain_l = _safe_text(obj.get("domain")).lower()
                record_payload = obj.get("data") if isinstance(obj.get("data"), dict) else {}
                payload_tokens = _tokenize(json.dumps(record_payload, ensure_ascii=False)[:2400])
                metadata_tokens = title_tokens | category_tokens | format_tokens | tag_tokens | _tokenize(source_path_l)
                body_overlap = _rag_token_overlap(query_tokens, body_tokens)
                metadata_overlap = _rag_token_overlap(query_tokens, metadata_tokens)
                distinctive_body_overlap = _rag_distinctive_overlap(query_tokens, body_tokens)
                distinctive_metadata_overlap = _rag_distinctive_overlap(query_tokens, metadata_tokens)
                score = len(body_overlap) + (8 * len(metadata_overlap))
                # Distinctive entity/topic words should beat generic intent words.
                # Without this, "where do I get a slimeball" can tie records that
                # only match "where/get" and then fall through to file order.
                score += (14 * len(distinctive_body_overlap)) + (24 * len(distinctive_metadata_overlap))

                if function_filter:
                    function_tokens = _tokenize(function_filter.replace(".", " ").replace("_", " "))
                    all_function_intent_terms: set[str] = set()
                    for terms in _CRAFTMASTER_FUNCTION_INTENT_TERMS.values():
                        all_function_intent_terms.update(terms)
                    subject_tokens = _rag_distinctive_query_tokens(query_tokens) - function_tokens - {"minecraft"} - all_function_intent_terms
                    if subject_tokens:
                        # Function-filtered lookups should match the requested
                        # subject in focused metadata, not just somewhere in a
                        # large answer body.  This prevents a nearby table such
                        # as flowers from answering a wood/tree list because it
                        # shares generic words like "types" or "where".
                        focused_tokens = title_tokens | category_tokens | tag_tokens | payload_tokens
                        retrieval_profile = obj.get("retrieval") if isinstance(obj.get("retrieval"), dict) else {}
                        if retrieval_profile:
                            focused_tokens |= _tokenize(" ".join(str(t) for t in (retrieval_profile.get("entity_terms") or retrieval_profile.get("topic_terms") or retrieval_profile.get("subject_terms") or [])))
                            focused_tokens |= _tokenize(" ".join(str(t) for t in (retrieval_profile.get("aliases") or [])))
                        # Human-authored table rows may keep their search words in
                        # top-level aliases/tags rather than a retrieval profile.
                        # Include those focused cells for function-filtered lookups
                        # so a palette table can beat nearby generated recipe rows.
                        focused_tokens |= _tokenize(" ".join(str(t) for t in (obj.get("aliases") or [])))
                        focused_tokens |= _tokenize(" ".join(str(t) for t in (obj.get("tags") or [])))
                        if not _rag_token_overlap(subject_tokens, focused_tokens, fuzzy=False):
                            continue

                if query_tokens and query_tokens.issubset(metadata_tokens | title_tokens | tag_tokens):
                    score += 12

                exact_title_match = bool(title_tokens and _rag_token_overlap(query_tokens, title_tokens))
                if exact_title_match:
                    score += 18
                if payload_tokens & query_tokens:
                    score += min(18, 3 * len(payload_tokens & query_tokens))

                record_is_recipe = _rag_record_is_recipe(obj, fallback_name)
                record_is_curated = _rag_record_is_curated(obj, fallback_name)

                # Strategy/action questions must not be dominated by generated
                # crafting recipes that share one item word.  This is still
                # plugin-neutral: recipes are identified by record metadata and
                # strategy records by curated/playbook/table metadata.  Exact
                # plugin titles/tags remain the source of domain knowledge.
                if query_wants_action and not query_wants_recipe:
                    if record_is_recipe:
                        score -= 120
                    elif record_is_curated:
                        score += 72 + (10 * len(metadata_overlap)) + (4 * len(body_overlap))
                        if _rag_token_overlap(query_tokens, title_tokens):
                            score += 24
                        if any(t in query_tokens for t in ("checklist", "steps", "strategy", "prepare", "preparation")):
                            score += 18

                # Plugin records may carry a retrieval profile.  The shared
                # retriever only knows the schema: intent terms, boost/demote
                # terms, and optional answer payload hints.  Domain-specific
                # facts such as Minecraft recipe paths, card-game formats, or
                # plugin safety rules belong in the plugin's generated JSONL,
                # not here.
                retrieval_profile = obj.get("retrieval") if isinstance(obj.get("retrieval"), dict) else {}
                if retrieval_profile:
                    profile_terms = _tokenize(" ".join(str(t) for t in (retrieval_profile.get("intent_terms") or [])))
                    alias_values = []
                    for source_aliases in (retrieval_profile.get("aliases"), record_payload.get("aliases"), obj.get("aliases")):
                        if isinstance(source_aliases, list):
                            alias_values.extend(str(t) for t in source_aliases)
                    alias_text = " ".join(alias_values)
                    alias_tokens = _tokenize(alias_text)
                    profile_match = _rag_token_overlap(query_tokens, profile_terms | alias_tokens)
                    entity_terms = _tokenize(" ".join(str(t) for t in (
                        retrieval_profile.get("entity_terms")
                        or retrieval_profile.get("topic_terms")
                        or retrieval_profile.get("subject_terms")
                        or []
                    )))
                    entity_match = _rag_token_overlap(query_tokens, entity_terms | alias_tokens)
                    entity_required = bool(entity_terms or alias_tokens)
                    if alias_values:
                        q_norm = re.sub(r"[^a-z0-9]+", " ", _safe_text(query).lower()).strip()
                        for alias in alias_values:
                            alias_norm = re.sub(r"[^a-z0-9]+", " ", _safe_text(alias).lower()).strip()
                            if alias_norm and (alias_norm in q_norm or q_norm in alias_norm):
                                score += 80
                                break
                    if profile_match and (not entity_required or entity_match):
                        try:
                            profile_boost = int(retrieval_profile.get("boost") or retrieval_profile.get("priority") or 0)
                        except Exception:
                            profile_boost = 0
                        score += max(16, min(120, profile_boost or 24)) + (6 * len(profile_match)) + (10 * len(entity_match))
                    elif profile_match and entity_required:
                        # A plugin can mark records as direct answers for broad
                        # intents such as "recipe" or "price".  The shared
                        # retriever must not boost every direct-answer record in
                        # that intent family when the user's entity/topic words
                        # point elsewhere.  The plugin owns the entity terms; the
                        # runtime only enforces the schema generically.
                        score -= 16

                    demote_terms = _tokenize(" ".join(str(t) for t in (retrieval_profile.get("demote_when_terms") or [])))
                    demote_match = _rag_token_overlap(query_tokens, demote_terms)
                    if demote_match:
                        try:
                            demote_value = int(retrieval_profile.get("demote") or 24)
                        except Exception:
                            demote_value = 24
                        score -= min(120, max(4, demote_value)) + (4 * len(demote_match))

                    required_any = retrieval_profile.get("requires_payload_any") or []
                    if required_any and isinstance(record_payload, dict):
                        if any(str(k) in record_payload and record_payload.get(str(k)) not in (None, "", [], {}) for k in required_any):
                            score += 12
                    if retrieval_profile.get("direct_answer") or obj.get("answer_markdown"):
                        if not entity_required or entity_match:
                            score += 20
                        else:
                            score -= 20
                try:
                    # Curated playbooks are intentionally preferred over broad
                    # generated/wiki chunks when they match the user's words;
                    # that keeps common family-play questions deterministic.
                    score += max(0, min(100, int(obj.get("retrieval_priority") or 0))) // 25
                except Exception:
                    pass

                # Prefer exact metadata matches for any plugin-owned glossary,
                # correction, rule, or direct-answer record.  This is deliberately
                # data-driven: plugins express the important nouns/actions in
                # title/category/tags/triggers, and the shared retriever boosts
                # those records without knowing Minecraft, cards, or any other
                # domain.
                q_l = _safe_text(query).lower()
                category_l = _safe_text(obj.get("category")).lower()
                title_l = _safe_text(obj.get("title")).lower()
                tag_l = _safe_text(" ".join(str(t) for t in (obj.get("tags") or []))).lower()

                # Repository lookups frequently name an exact source filename.
                # Treat an exact basename/path mention as decisive rather than
                # allowing broad body-token overlap from unrelated large files to
                # create an A/B/C clarification. This remains repository-generic:
                # no Cinter filename or directory is special-cased.
                record_function = _rag_record_function_name(obj, fallback_name)
                if record_function in {"repository.file.lookup", "repository.asset.lookup"}:
                    record_path = _safe_text(obj.get("path") or obj.get("title"))
                    record_path_l = record_path.replace("\\", "/").lower().strip()
                    record_base_l = os.path.basename(record_path_l)
                    query_file_terms = {
                        token.lower()
                        for token in re.findall(r"[A-Za-z0-9_+.-]+\.[A-Za-z0-9_+-]+", _safe_text(query))
                    }
                    if record_base_l and record_base_l in query_file_terms:
                        score += 1000
                    elif record_path_l and any(record_path_l.endswith(term) for term in query_file_terms):
                        score += 800
                trigger_l = _safe_text(" ".join(str(t) for t in (obj.get("triggers") or []))).lower()
                ruleish = any(marker in category_l for marker in ("glossary", "rule", "correction", "guardrail", "direct_answer"))
                if ruleish:
                    meta_l = " ".join([title_l, category_l, tag_l, trigger_l])
                    matched_meta_terms = sum(1 for token in query_tokens if token in _tokenize(meta_l))
                    if matched_meta_terms:
                        score += 12 * matched_meta_terms
                    if _safe_text(obj.get("format")).lower() in ("correction_rule", "direct_answer", "grounding_rule"):
                        score += 16

                if score <= 0:
                    continue
                rows.append((score, {
                    "pack_id": pack_id,
                    "file": fallback_name,
                    "line": line_no,
                    "score": score,
                    "text": text[:1600] if text else json.dumps(obj, ensure_ascii=False)[:1600],
                    "data": {k: v for k, v in obj.items() if k not in ("embedding", "vector")},
                }))
    if query_wants_action and not query_wants_recipe:
        non_recipe_rows = [
            pair for pair in rows
            if not _rag_record_is_recipe((pair[1].get("data") if isinstance(pair[1].get("data"), dict) else {}), _safe_text(pair[1].get("file")))
        ]
        if non_recipe_rows:
            removed = len(rows) - len(non_recipe_rows)
            if removed:
                print_log(f"[CinterRAG] action query filtered generated recipe hits removed={removed} query={query[:80]!r}")
            rows = non_recipe_rows
        else:
            print_log(f"[CinterRAG] action query had only recipe hits; refusing irrelevant recipe context query={query[:80]!r}")
            rows = []

    rows.sort(key=lambda pair: pair[0], reverse=True)

    # The same logical record may be present in both strategy_chunks.jsonl and a
    # curated file for backwards compatibility.  Deduplicate before truncating so
    # one strong record does not occupy multiple retrieval slots and starve the
    # model of other relevant context.
    deduped_rows: list[tuple[int, dict[str, Any]]] = []
    seen_record_keys: set[tuple[str, str]] = set()
    for score, record in rows:
        data = record.get("data") if isinstance(record.get("data"), dict) else {}
        title_key = _safe_text(data.get("title") or record.get("title")).strip().lower()
        text_key = _safe_text(record.get("text")).strip().lower()[:320]
        record_key = (title_key, text_key)
        if record_key in seen_record_keys:
            continue
        seen_record_keys.add(record_key)
        deduped_rows.append((score, record))

    result = [r for _, r in deduped_rows[:max(1, int(limit or 6))]]
    print_log(f"[CinterRAG] retrieve query={query[:80]!r} packs={sorted(wanted) if wanted else 'all'} game={game!r} function_filter={function_filter!r} hits={len(result)}")
    for idx, rec in enumerate(result[:6], 1):
        data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
        profile = data.get("retrieval") if isinstance(data.get("retrieval"), dict) else {}
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        print_log(
            "[CinterRAG] retrieval-hit "
            f"rank={idx} score={rec.get('score')} function={_rag_record_function_name(data, _safe_text(rec.get('file')))!r} "
            f"kind={_safe_text(profile.get('kind'))!r} domain={_safe_text(data.get('domain'))!r} "
            f"category={_safe_text(data.get('category') or payload.get('source_category'))!r} "
            f"title={_safe_text(data.get('title') or payload.get('source_title'))!r} "
            f"source_path={_safe_text(data.get('source_path'))!r}"
        )
    return result


def _count_rag_records_for_pack(pack: dict[str, Any]) -> tuple[int, int]:
    """Return (record_count, file_count) for all assets declared by a pack."""
    card_path = _safe_text(pack.get("card_path"))
    if not card_path:
        return (0, 0)
    records = 0
    files = 0
    for logical_key, fallback_name in _rag_file_specs_for_pack(pack):
        clean_name = _safe_text(fallback_name).lower()
        candidates = _candidate_rag_asset_paths(pack, logical_key, fallback_name)
        if clean_name.endswith(".jsonl"):
            blob = _read_payload_text_asset(card_path, candidates)
            if not blob:
                continue
            files += 1
            records += sum(1 for line in blob.splitlines() if line.strip())
        else:
            if _read_payload_bytes_asset(card_path, candidates):
                files += 1
    return records, files


def _rag_vector_status_for_pack(pack: dict[str, Any]) -> dict[str, Any]:
    bundle = _load_rag_vector_bundle(pack)
    if not bundle:
        return {"available": False, "records": 0, "dimension": 0, "status": "missing"}
    manifest = bundle.get("manifest") if isinstance(bundle.get("manifest"), dict) else {}
    model = manifest.get("embedding_model") if isinstance(manifest.get("embedding_model"), dict) else {}
    return {
        "available": True,
        "records": int(min(len(bundle.get("rows") or []), int(bundle.get("available_rows") or 0))),
        "dimension": int(bundle.get("dimension") or 0),
        "status": _safe_text(manifest.get("embedding_status") or "loaded"),
        "model": _safe_text(model.get("id") or manifest.get("embedding_model_id") or "cinterforge.local.hashing-v1"),
    }


def rag_status_response(conv_type: str = "CONV-CINTER", pack_ids: list[str] | None = None, game: str = "", enabled: Any = None) -> dict[str, Any]:
    cfg = conv_type_config(conv_type)
    if enabled is None:
        rag_enabled = cfg.default_rag_enabled
    else:
        rag_enabled = str(enabled).lower() not in ("", "0", "false", "no", "off")
    wanted = [p for p in (pack_ids or [cfg.default_pack]) if p]
    discovered = discover_rag_packs()
    discovered_ids = [str(p.get("rag_pack_id", "")) for p in discovered if p.get("rag_pack_id")]
    matching = [p for p in discovered if str(p.get("rag_pack_id", "")) in set(wanted)
                and _rag_matches_conversation(p, cfg.conv_type)]

    base = {
        "ok": True,
        "conv_type": cfg.conv_type,
        "enabled": rag_enabled,
        "publisher": cfg.rag_publisher,
        "data": cfg.data_code,
        "game": game or cfg.game,
        "packs": wanted,
        "discovered": discovered_ids,
        "records": 0,
        "files": 0,
        "source": "",
        "last_hits": 0,
        "vectors": {"available": False, "records": 0, "dimension": 0, "status": "unchecked"},
    }
    if not rag_enabled:
        base.update({"state": "disabled", "message": f"Disabled: {', '.join(wanted) if wanted else cfg.default_pack}"})
        print_log(f"[CinterRAG] status conv_type={cfg.conv_type} pack={','.join(wanted)} state=disabled discovered={discovered_ids}")
        return base
    if not matching:
        base.update({"state": "missing", "message": f"Missing: {', '.join(wanted) if wanted else cfg.default_pack} not found in CONV card payloads"})
        print_log(f"[CinterRAG] status conv_type={cfg.conv_type} pack={','.join(wanted)} state=missing discovered={discovered_ids}")
        return base

    records = 0
    files = 0
    sources = []
    vector_summaries = []
    for pack in matching:
        r, f = _count_rag_records_for_pack(pack)
        records += r
        files += f
        vector_summaries.append(_rag_vector_status_for_pack(pack))
        src = _safe_text(pack.get("card_path"))
        if src:
            sources.append(os.path.basename(src))
    vector_available = any(v.get("available") for v in vector_summaries)
    vector_records = sum(int(v.get("records") or 0) for v in vector_summaries if isinstance(v, dict))
    vector_dim = next((int(v.get("dimension") or 0) for v in vector_summaries if isinstance(v, dict) and v.get("dimension")), 0)
    base.update({
        "records": records,
        "files": files,
        "source": ", ".join(sorted(set(sources))),
        "vectors": {
            "available": vector_available,
            "records": vector_records,
            "dimension": vector_dim,
            "status": "loaded" if vector_available else "missing",
        },
    })
    if records <= 0:
        base.update({"state": "empty", "message": f"Empty: {', '.join(wanted)} has no JSONL records"})
        print_log(f"[CinterRAG] status conv_type={cfg.conv_type} pack={','.join(wanted)} state=empty records=0 files={files} source={base['source']}")
        return base
    vector_suffix = f" • vectors={vector_records}×{vector_dim}" if vector_available and vector_records and vector_dim else ""
    base.update({"state": "loaded", "message": f"Loaded: {', '.join(wanted)} • {records} records • {files} files{vector_suffix}"})
    print_log(f"[CinterRAG] status conv_type={cfg.conv_type} pack={','.join(wanted)} state=loaded records={records} files={files} vectors={vector_records} dim={vector_dim} source={base['source']}")
    return base


# -----------------------------------------------------------------------------
# App-owned local text model manifest support for Cinter.
# -----------------------------------------------------------------------------
# Model inventory is app-level state.  Conversation/template/plugin cards may
# request a model role or default id, but they do not own the installed model
# list.  Keep the authority in the product storage root so Cinter, Forge, and
# other workspaces all resolve against the same app manifest.

def _app_generative_models_candidates() -> list[Path]:
    candidates: list[Path] = []
    env_path = _safe_text(os.environ.get("CINTERFORGE_GENERATIVE_MODELS_JSON"))
    if env_path:
        candidates.append(Path(env_path).expanduser())

    install_root = Path(cinterforgeInstallStorageRootPath()).resolve()
    app_root = Path(cinterforgeAppRootPath()).resolve()

    # The generated model catalog is immutable app inventory.  Prefer the copy
    # bundled with the running application so an updated app and CinterSteam's
    # native installed-content projection always consume the same catalog.
    # Mutable install storage can retain files from an older build (especially
    # when Steam installs the app on another drive/volume), so it is fallback
    # data only and must never override the running app's bundled manifest.
    site = os.environ.get("CINTERFORGE_DESKTOP_SITE_ROOT")
    if site:
        candidates.append(Path(site) / "Code/Workspaces/Collection/generative_models.json")
    candidates.extend([
        app_root / "Templates" / "generative_models.json",
        app_root / "Data" / "generative_models.json",
        app_root / "data" / "generative_models.json",
        app_root / "websites" / "dev" / "data" / "generative_models.json",
        app_root / "websites" / "dev" / "Code" / "Workspaces" / "Collection" / "generative_models.json",
        install_root / "Templates" / "generative_models.json",
        install_root / "Data" / "generative_models.json",
        install_root / "data" / "generative_models.json",
    ])

    seen: set[str] = set()
    unique: list[Path] = []
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return unique



def _app_pack_catalog_candidates() -> list[Path]:
    install_root = Path(cinterforgeInstallStorageRootPath()).resolve()
    app_root = Path(cinterforgeAppRootPath()).resolve()
    return [
        install_root / "Data" / "cinterforge_packs.json",
        install_root / "data" / "cinterforge_packs.json",
        app_root / "Data" / "cinterforge_packs.json",
        app_root / "data" / "cinterforge_packs.json",
        app_root / "websites" / "dev" / "data" / "cinterforge_packs.json",
        app_root / "websites" / "dev" / "Code" / "Workspaces" / "Collection" / "cinterforge_packs.json",
    ]


def _load_app_pack_catalog() -> list[dict[str, Any]]:
    for path in _app_pack_catalog_candidates():
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            rows = data.get("packs") if isinstance(data, dict) else data
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
        except Exception as exc:
            print_log(f"[CinterBrain] failed reading cinterforge_packs.json {path}: {exc!r}")
    return []


def _installed_pack_card_names() -> set[str]:
    from cf.io.CinterIO import application_root
    root = (application_root(os.environ["CINTERFORGE_DESKTOP_USER_DATA_ROOT"])
            if os.environ.get("CINTERFORGE_DESKTOP_USER_DATA_ROOT")
            else Path(cinterforgeInstallStorageRootPath()).resolve())
    manifest_path = root / "PlugIns" / "cinterforge_installed_plugins.json"
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return set()
    names: set[str] = set()
    for entry in data.get("entries") or []:
        if not isinstance(entry, dict) or entry.get("payload_installed") is False:
            continue
        for key in ("source_card_name", "pack_dest"):
            name = Path(_safe_text(entry.get(key))).name.lower()
            if name:
                names.add(name)
    return names




def _normalized_relation_path(value: Any) -> str:
    return _safe_text(value).strip().replace("\\", "/").strip("/").lower()


def _model_dlc_relation_index() -> dict[str, dict[str, Any]]:
    """Build a folder-keyed catalog index whose values carry stable Steam IDs.

    Folder/name matching is used only once to annotate legacy model rows that do
    not yet contain relational IDs.  Consumers then join by dlc_app_id/pack_app_id.
    """
    index: dict[str, dict[str, Any]] = {}
    for pack in _load_app_pack_catalog():
        pack_app_id = _safe_text(pack.get("steam_app_id") or pack.get("app_id") or pack.get("appid")).strip()
        for bound in pack.get("bound_dlcs") or []:
            if not isinstance(bound, dict):
                continue
            dlc_app_id = _safe_text(bound.get("app_id") or bound.get("appid")).strip()
            relation = {
                "dlc_app_id": dlc_app_id,
                "app_id": dlc_app_id,
                "appid": dlc_app_id,
                "pack_app_id": pack_app_id,
                "pack_steam_app_id": pack_app_id,
            }
            for key in ("models_folder_name", "models_folder", "expected_install_path", "name", "display_name"):
                value = _normalized_relation_path(bound.get(key))
                if value:
                    index[value] = relation
                    leaf = value.split("/")[-1]
                    if leaf:
                        index[leaf] = relation
    return index


def _annotate_model_relational_ids(manifest: dict[str, Any]) -> dict[str, Any]:
    """Attach stable DLC/pack IDs to model rows before any installed-state join."""
    relation_index = _model_dlc_relation_index()
    for bucket in manifest.get("buckets") or []:
        if not isinstance(bucket, dict):
            continue
        for model in bucket.get("models") or []:
            if not isinstance(model, dict):
                continue
            if model.get("dlc_app_id") or model.get("app_id") or model.get("appid"):
                continue
            relation = None
            for key in ("models_folder_name", "models_folder", "expected_install_path", "dlc_path", "dlc_name"):
                value = _normalized_relation_path(model.get(key))
                if not value:
                    continue
                relation = relation_index.get(value) or relation_index.get(value.split("/")[-1])
                if relation:
                    break
            if relation:
                model.update(relation)
    return manifest


def _model_required_pack_card_name(model: dict[str, Any]) -> str:
    dlc_name = _safe_text(model.get("dlc_path") or model.get("dlc_name")).strip().lower()
    if not dlc_name:
        return ""
    for pack in _load_app_pack_catalog():
        bound_names = set()
        for bound in pack.get("bound_dlcs") or []:
            if not isinstance(bound, dict):
                continue
            for key in ("models_folder_name", "name", "display_name"):
                value = _safe_text(bound.get(key)).strip().lower()
                if value:
                    bound_names.add(value)
        if dlc_name not in bound_names:
            continue
        artifact = _safe_text(pack.get("artifact_name")).strip()
        if artifact:
            return (artifact + ".jpg").lower()
        payloads = pack.get("payload_cards") or []
        if payloads:
            return Path(_safe_text(payloads[0])).name.lower()
    return ""


def _model_pack_is_installed(model: dict[str, Any]) -> bool:
    """Legacy endpoint projection.

    The browser-side CinterSteam installed-content service is the authoritative
    owner of installed/platform-usable projections because it has both the
    generated model catalog and the live installed Pack manifest.  Keep the
    endpoint permissive enough to return the catalog rows; CinterSteam performs
    the final installed-content intersection.
    """
    required = _model_required_pack_card_name(model)
    if not required:
        return True
    return required in _installed_pack_card_names()


def _json_from_app_manifest() -> dict[str, Any] | None:
    for path in _app_generative_models_candidates():
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("buckets"), list):
                data.setdefault("_source", "app-model-manifest")
                data.setdefault("_manifest_path", str(path))
                return data
            print_log(f"[CinterBrain] app generative_models.json ignored; missing buckets array: {path}")
        except Exception as exc:
            print_log(f"[CinterBrain] failed reading app generative_models.json {path}: {exc!r}")
    return None


def _load_generative_models_manifest_from_app(form: dict[str, str] | None = None) -> dict[str, Any]:
    manifest = _json_from_app_manifest()
    # The desktop bundle already verified and staged the designated Cinter model.
    # Project that same catalog identity into the existing model selector.
    if os.environ.get("CINTERFORGE_DESKTOP_CATALOG_ROOT"):
        from cf.io.CinterPluginCatalog import MANIFEST_NAME
        from cf.io.CinterIO import application_root
        root = application_root(os.environ.get("CINTERFORGE_DESKTOP_USER_DATA_ROOT") or None)
        catalog = json.loads((root / "Catalog" / MANIFEST_NAME).read_text(encoding="utf-8"))
        model = catalog["catalog"]["builtin_model"]
        model_id = model["id"]
        relative = f'BuiltIn/{model_id}/{Path(model["asset"]).name}'
        manifest = manifest or {"buckets": [], "defaults": {}}
        for bucket in manifest["buckets"]:
            bucket["models"] = [row for row in bucket.get("models", [])
                                if row.get("id") != model_id]
        manifest["buckets"].append({"name": "Cinter", "models": [{
            "id": model_id, "name": "Pleias-RAG-1B Q4_K_M", "selection_kind": "llm",
            "runtime": "gguf", "model_runtime": "gguf", "model_file_path": relative, "size_bytes": model["bytes"],
            "built_in": True}]})
        manifest.setdefault("defaults", {})["llm_model_id"] = model_id
        # A downloaded Forge model is not a DLC. Project the same authored
        # acquisition identity through the existing installed-layout filter.
        from cf.io.CinterPluginCatalog import desktop_forge_generation_models
        forge_models = desktop_forge_generation_models()
        ids = {row["id"] for row in forge_models}
        for bucket in manifest["buckets"]:
            bucket["models"] = [row for row in bucket.get("models", []) if row.get("id") not in ids]
        manifest["buckets"].insert(0, {"name": "AI Image Generation", "models": forge_models})
    if manifest is not None:
        return manifest
    searched = ", ".join(str(p) for p in _app_generative_models_candidates())
    raise FileNotFoundError(
        "No app generative_models.json found. Model inventory is app-owned and "
        "must be generated/staged at Templates/generative_models.json or web data/generative_models.json. "
        f"Searched: {searched}"
    )


def _iter_llm_models(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for bucket in manifest.get("buckets") or []:
        if not isinstance(bucket, dict):
            continue
        for model in bucket.get("models") or []:
            if not isinstance(model, dict):
                continue
            if str(model.get("selection_kind", "")).strip().lower() == "llm":
                rows.append(model)
    return rows


def _parse_size_bytes(value: Any) -> int:
    """Best-effort parser for manifest sizes like `5.7GB` or `1007MB`."""
    text = _safe_text(value).replace(",", "").strip().lower()
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*([kmgt]?b)", text)
    if not match:
        return 0
    amount = float(match.group(1))
    unit = match.group(2)
    scale = {"b": 1, "kb": 1024, "mb": 1024**2, "gb": 1024**3, "tb": 1024**4}.get(unit, 1)
    return int(amount * scale)


def _llm_model_raw_path_values(model: dict[str, Any]) -> list[str]:
    """Return manifest path fields in preference order without guessing roots."""
    values: list[str] = []
    for key in ("model_file_path", "modelFilePath", "file_path", "model_path", "modelPath"):
        value = _safe_text(model.get(key))
        if value and value not in values:
            values.append(value)
    return values


def _llm_model_file_candidates(model: dict[str, Any]) -> list[Path]:
    """Resolve LLM file candidates through CinterFileIO's model path helper.

    The generated manifest is supposed to store model paths relative to the
    app-owned Models folder.  If an older/stale manifest accidentally added a
    leading slash, treat that as a model-relative manifest typo unless the real
    absolute file exists.  Do not manually rebuild install/app roots here; the
    storage-root policy belongs in cinterforgeDLCAssetPath().
    """
    candidates: list[Path] = []
    for raw in _llm_model_raw_path_values(model):
        expanded = Path(raw).expanduser()
        if expanded.is_absolute() and expanded.is_file():
            candidates.append(expanded)
            continue

        probe_values = [raw]
        stripped = raw.replace("\\", "/").lstrip("/")
        if stripped and stripped != raw:
            probe_values.append(stripped)

        for value in probe_values:
            try:
                candidates.append(Path(cinterforgeDLCAssetPath(value)).resolve())
            except Exception as exc:
                print_log(f"[CinterBrain] LLM model path rejected by app path resolver value={value!r}: {exc}")

    seen: set[str] = set()
    unique: list[Path] = []
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return unique


def _llm_model_best_path(model: dict[str, Any]) -> str:
    """Return the installed model file path, or the first app-resolved candidate."""
    candidates = _llm_model_file_candidates(model)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return str(candidates[0]) if candidates else ""


def _llm_model_is_installed(model: dict[str, Any]) -> bool:
    if str(model.get("available", "")).strip().lower() in ("false", "0", "no", "off"):
        return False
    runtime = _safe_text(model.get("model_runtime") or model.get("runtime"), "gguf").lower()
    if runtime == "gguf":
        candidates = _llm_model_file_candidates(model)
        return any(path.is_file() for path in candidates) if candidates else bool(model.get("available"))
    return bool(model.get("available", True))


def _llm_model_quality_score(model: dict[str, Any]) -> tuple[int, int, str]:
    """Rank installed local LLMs from best to weakest.

    The manifest's historical default points at SmolLM2 for safety, but Cinter
    should start on the strongest installed LLM when the user has not made an
    explicit choice.  Size is a useful proxy across the current GGUF manifest
    rows: SmolLM3 f16 > SmolLM3 Q4 > SmolLM2 Q4.
    """
    installed = _llm_model_is_installed(model)
    available = str(model.get("available", "true")).strip().lower() not in ("false", "0", "no", "off")
    size_bytes = _parse_size_bytes(model.get("size"))
    text = " ".join(_safe_text(model.get(k)) for k in ("id", "name", "model_file_path", "model_path")).lower()
    precision_bonus = 0
    if "f16" in text or "fp16" in text:
        precision_bonus = 500
    elif "q8" in text:
        precision_bonus = 400
    elif "q6" in text:
        precision_bonus = 300
    elif "q5" in text:
        precision_bonus = 200
    elif "q4" in text:
        precision_bonus = 100
    tested_bonus = 50 if bool(model.get("tested")) else 0
    installed_bonus = 1_000_000_000 if installed else 0
    available_bonus = 100_000_000 if available else 0
    return (installed_bonus + available_bonus + size_bytes + precision_bonus + tested_bonus, size_bytes, _safe_text(model.get("id") or model.get("name")))


def _best_installed_llm_model(manifest: dict[str, Any]) -> dict[str, Any] | None:
    models = [model for model in _iter_llm_models(manifest) if _llm_model_is_installed(model)]
    if not models:
        return None
    return max(models, key=_llm_model_quality_score)


def _model_matches_id(model: dict[str, Any], wanted: str) -> bool:
    wanted = _safe_text(wanted)
    return bool(wanted) and (
        _safe_text(model.get("id")) == wanted
        or _safe_text(model.get("value")) == wanted
        or _safe_text(model.get("name")) == wanted
    )


def _select_llm_model(manifest: dict[str, Any], requested_id: str = "") -> dict[str, Any]:
    models = _iter_llm_models(manifest)
    if not models:
        raise ValueError("No LLM models found in app generative_models.json.")
    requested_id = _safe_text(requested_id)

    # Respect a user/conversation choice exactly when one was sent.  Only use
    # the automatic best-installed default when the caller did not specify a
    # model yet.
    if requested_id:
        for model in models:
            if _model_matches_id(model, requested_id):
                if _llm_model_is_installed(model):
                    return model
                print_log(f"[CinterBrain] requested LLM {requested_id!r} is not installed/resolvable; falling back to best installed model")
                break
        else:
            print_log(f"[CinterBrain] requested LLM {requested_id!r} not found; falling back to best installed model")

    best = _best_installed_llm_model(manifest)
    if best is not None:
        default_id = _safe_text((manifest.get("defaults") or {}).get("llm_model_id"))
        best_id = _safe_text(best.get("id") or best.get("value") or best.get("name"))
        if default_id and best_id and default_id != best_id:
            print_log(f"[CinterBrain] default LLM upgraded from manifest default {default_id!r} to best installed {best_id!r}")
        return best

    default_id = _safe_text((manifest.get("defaults") or {}).get("llm_model_id"))
    if default_id:
        for model in models:
            if _model_matches_id(model, default_id):
                return model
    return models[0]




def _is_windows_non_nvidia_for_models() -> bool:
    return sys.platform.startswith("win") and not has_nvidia_gpu()


def _is_windows_ryzen_for_models() -> bool:
    return _is_windows_non_nvidia_for_models() and has_amd_ryzen_cpu()


def _manifest_model_path_values(model: dict[str, Any]) -> list[str]:
    keys = (
        "model_onnx_dir", "model_onnx_path", "onnx_dir",
        "model_baked_diffusers_dir", "model_baked_diffusers_path", "baked_diffusers_dir",
        "model_file_path", "file_path", "model_path", "model_output_path",
        "lora_path", "base_path",
    )
    values: list[str] = []
    for key in keys:
        value = _safe_text(model.get(key))
        if value and value not in values:
            values.append(value)
    return values


def _model_runtime_file_exists(model: dict[str, Any], key: str) -> bool:
    raw = _safe_text(model.get(key))
    if not raw:
        return False
    try:
        return Path(cinterforgeDLCAssetPath(raw)).is_file()
    except Exception:
        return False


def _model_runtime_dir_has_file(model: dict[str, Any], key: str, suffix: str | tuple[str, ...] = "") -> bool:
    raw = _safe_text(model.get(key))
    if not raw:
        return False
    try:
        root = Path(cinterforgeDLCAssetPath(raw))
    except Exception:
        return False
    if not root.is_dir():
        return False
    if not suffix:
        return True
    suffixes = (suffix,) if isinstance(suffix, str) else suffix
    suffixes = tuple(str(item).lower() for item in suffixes)
    try:
        for child in root.rglob("*"):
            if child.is_file() and child.name.lower().endswith(suffixes):
                return True
    except Exception:
        return False
    return False


def _model_family_text(model: dict[str, Any]) -> tuple[str, str]:
    text = " ".join(_safe_text(model.get(k)) for k in (
        "id", "name", "model_family", "model_path", "model_file_path", "base_path", "dlc_name", "menu_group"
    )).lower()
    family = _safe_text(model.get("model_family")).lower()
    return family, text


def _is_base_sd15_manifest_model(model: dict[str, Any]) -> bool:
    family, text = _model_family_text(model)
    if not (
        family == "sd15"
        or "ai-sd15" in text
        or "sd 1.5" in text
        or "sd1.5" in text
        or "stable-diffusion-1-5" in text
    ):
        return False
    specialized_markers = ("3d", "animate", "animation", "controlnet", "depth", "canny", "inpaint", "upscale", "lora")
    if any(marker in text for marker in specialized_markers):
        return False
    return True


def _installed_ryzen_sd15_model_relative() -> str:
    if not _is_windows_ryzen_for_models():
        return ""
    rel = "SD 1.5 Ryzen/stable-diffusion-1-5-ryzen"
    sandbox_rel = "SD 1.5 Ryzen/sd-sandbox"
    try:
        model_root = Path(cinterforgeDLCAssetPath(rel))
        sandbox_root = Path(cinterforgeDLCAssetPath(sandbox_rel))
        required = [
            model_root / "scheduler" / "scheduler_config.json",
            model_root / "tokenizer" / "vocab.json",
            model_root / "tokenizer" / "merges.txt",
            model_root / "text_encoder",
            model_root / "unet" / "dd",
            model_root / "vae_decoder" / "dd",
            sandbox_root / "test" / "run_sd.py",
        ]
        if all(path.exists() for path in required):
            return rel
    except Exception:
        pass
    return ""


def _installed_onnx_model_relative_for_family(model: dict[str, Any]) -> str:
    family, text = _model_family_text(model)
    candidates: list[str] = []
    if family == "sdxl" or "sdxl" in text or "sd_xl" in text:
        if "turbo" in text:
            candidates.extend(["SDXL ONNX Turbo/sdxl-turbo-amd", "SDXL ONNX Turbo/sdxl-turbo-ryzen"])
        candidates.extend(["SDXL ONNX Base/sdxl-1-0-base-amd", "SDXL ONNX/sdxl-1-0-base-amd", "SDXL Base/sdxl-1-0-base/onnx"])
    if family == "sd15" or "sd 1.5" in text or "sd15" in text or "stable-diffusion-1-5" in text:
        candidates.extend([
            "SD 1.5 ONNX/stable-diffusion-1-5-ryzen",
            "SD 1.5 ONNX/stable-diffusion-1-5-amd",
            "SD 1.5 ONNX/stable-diffusion-1-5",
            "SD 1.5/stable-diffusion-1-5/onnx",
        ])
    for rel in candidates:
        probe = {"onnx_dir": rel}
        if _model_runtime_dir_has_file(probe, "onnx_dir", ".onnx"):
            return rel
    try:
        models_root = Path(cinterforgeDLCInstallPath())
        terms = []
        if family == "sdxl" or "sdxl" in text or "sd_xl" in text:
            terms = ["sdxl", "sd_xl", "xl"]
        elif family == "sd15" or "sd 1.5" in text or "sd15" in text or "stable-diffusion-1-5" in text:
            terms = ["sd 1.5", "sd15", "stable-diffusion-1-5"]
        if models_root.is_dir() and terms:
            for root, _dirs, _files in os.walk(models_root):
                root_path = Path(root)
                rel_text = str(root_path.relative_to(models_root)).replace("\\", "/").lower()
                if not any(term in rel_text for term in terms):
                    continue
                if not any(marker in rel_text for marker in ("onnx", "amd", "ryzen", "directml")):
                    continue
                if any(Path(root_path).rglob("*.onnx")):
                    return str(root_path.relative_to(models_root)).replace("\\", "/")
    except Exception as exc:
        print_log(f"[CinterBrain] installed ONNX family scan skipped: {exc}")
    return ""


def _image_model_is_installed_and_supported(model: dict[str, Any]) -> bool:
    kind = _safe_text(model.get("selection_kind")).lower()
    runtime = _safe_text(model.get("model_runtime") or model.get("runtime")).lower()
    if kind not in {"sd_model", "style_lora"}:
        return True
    if _safe_text(model.get("available")).lower() in {"false", "0", "no", "off"}:
        return False

    # Native downloaded generation models are independently installed local
    # assets. Their verified runtime paths, not legacy DLC Pack membership,
    # determine whether they can be used by the free Forge workspace.
    if (kind == "sd_model" and os.environ.get("CINTERFORGE_DESKTOP_USER_DATA_ROOT")
            and runtime in {"diffusers", "torch", "diffusers-single-file", "safetensors", "onnx"}):
        from cf.io.CinterPluginCatalog import native_generation_model
        if _is_windows_non_nvidia_for_models() and runtime in {"diffusers", "torch", "diffusers-single-file", "safetensors"}:
            return False
        return native_generation_model(Path(cinterforgeDLCInstallPath()), model) is not None

    # The installed Pack payload manifest is the product-level install authority.
    # Model files may remain in a shared or legacy model folder after a Pack is
    # removed, so path existence alone must not keep that Pack's model visible.
    if not _model_pack_is_installed(model):
        return False

    # Generated model rows also belong to a specific DLC root.  Validate that
    # root after the Pack-level gate so malformed/incomplete installs stay hidden.
    dlc_path = _safe_text(model.get("dlc_path") or model.get("dlc_name"))
    if dlc_path:
        try:
            if not Path(cinterforgeDLCAssetPath(dlc_path)).is_dir():
                return False
        except Exception:
            return False
    if runtime == "lora":
        return _model_runtime_file_exists(model, "lora_path") or _model_runtime_file_exists(model, "model_file_path")
    if runtime == "workflow":
        return _model_runtime_file_exists(model, "model_file_path") or _model_runtime_file_exists(model, "workflow_path")
    if runtime == "onnx":
        return _model_runtime_dir_has_file(model, "onnx_dir", ".onnx") or _model_runtime_dir_has_file(model, "model_onnx_dir", ".onnx") or _model_runtime_dir_has_file(model, "model_path", ".onnx")
    if runtime == "ryzenai":
        # RyzenAI/sd-sandbox SD 1.5 is not an Optimum .onnx folder; validate the
        # packaged component layout instead.
        return bool(_installed_ryzen_sd15_model_relative()) if _is_base_sd15_manifest_model(model) else _model_runtime_dir_has_file(model, "model_path")
    if runtime in {"diffusers-single-file", "safetensors"}:
        if _is_windows_non_nvidia_for_models():
            if _is_base_sd15_manifest_model(model) and _installed_ryzen_sd15_model_relative():
                return True
            return bool(_installed_onnx_model_relative_for_family(model))
        return _model_runtime_file_exists(model, "model_file_path") or _model_runtime_file_exists(model, "base_path")
    if runtime in {"diffusers", "torch"}:
        if _is_windows_non_nvidia_for_models():
            if _is_base_sd15_manifest_model(model) and _installed_ryzen_sd15_model_relative():
                return True
            return bool(_installed_onnx_model_relative_for_family(model))
        return _model_runtime_dir_has_file(model, "baked_diffusers_dir") or _model_runtime_dir_has_file(model, "model_baked_diffusers_dir") or _model_runtime_file_exists(model, "model_file_path")
    return True


def _platform_rewrite_image_model(model: dict[str, Any]) -> dict[str, Any]:
    row = dict(model)
    runtime = _safe_text(row.get("model_runtime") or row.get("runtime")).lower()
    kind = _safe_text(row.get("selection_kind")).lower()
    if row.get("id") == "mitsua-diffusion-one" or kind != "sd_model" or not _is_windows_non_nvidia_for_models():
        return row

    # Ryzen is still an ONNX/DirectML-capable platform for the normal ONNX DLCs,
    # but the special SD 1.5 Ryzen DLC should override the generic/base SD 1.5
    # ONNX or safetensors row when it is installed.  Do not rewrite specialized
    # SD 1.5 ONNX packs such as 3D/animation.
    ryzen_sd15_rel = _installed_ryzen_sd15_model_relative() if _is_base_sd15_manifest_model(row) else ""
    if ryzen_sd15_rel:
        row["model_runtime"] = "ryzenai"
        row["runtime"] = "ryzenai"
        row["onnx_dir"] = ryzen_sd15_rel
        row["model_onnx_dir"] = ryzen_sd15_rel
        row["model_path"] = ryzen_sd15_rel
        row["model_file_path"] = ""
        row["model_output_path"] = ryzen_sd15_rel
        row["platform_selected_runtime"] = "ryzenai-sd15"
        return row

    if runtime in {"diffusers", "diffusers-single-file", "safetensors", "torch"}:
        onnx_rel = _installed_onnx_model_relative_for_family(row)
        if onnx_rel:
            row["model_runtime"] = "onnx"
            row["runtime"] = "onnx"
            row["onnx_dir"] = onnx_rel
            row["model_onnx_dir"] = onnx_rel
            row["model_path"] = onnx_rel
            row["model_file_path"] = ""
            row["model_output_path"] = onnx_rel
            row["platform_selected_runtime"] = "onnx-directml"
    return row



_MODEL_MENU_DECORATION_RE = re.compile(r"(?i)\s*\((?:download|installed|available)\)\s*$")
_MODEL_MENU_LEADING_ICON_RE = re.compile(r"^[\s\u2190-\u21ff\u2300-\u23ff\u2460-\u24ff\u25a0-\u27bf\U0001F000-\U0001FAFF]+")


def _clean_model_menu_text(value: Any) -> str:
    """Return product/runtime menu text, not DLC-management text.

    Collection/Steam owns download/install state.  Workspaces such as Forge,
    Cinter, and Identifire receive only local usable rows, so labels must not
    carry emoji/status prefixes or "(Download)" suffixes from Collection data.
    """
    text = _safe_text(value)
    if not text:
        return text
    text = _MODEL_MENU_LEADING_ICON_RE.sub("", text).strip()
    previous = None
    while previous != text:
        previous = text
        text = _MODEL_MENU_DECORATION_RE.sub("", text).strip()
    text = re.sub(r"(?i)\bdownload\b", "", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" -–—\t\r\n")
    return text or _safe_text(value)


def _sanitize_model_manifest_row_for_workspace(model: dict[str, Any]) -> dict[str, Any]:
    row = dict(model)
    for key in ("name", "title", "label", "display_name", "menu_label", "text"):
        if key in row:
            row[key] = _clean_model_menu_text(row.get(key))
    # Keep state in structured fields only.  UI labels should not say Download.
    row.pop("download_label", None)
    row.pop("install_label", None)
    row["installed"] = True
    row["local_available"] = True
    return row


def _manifest_row_has_any_installed_path(model: dict[str, Any]) -> bool:
    for raw in _manifest_model_path_values(model):
        if not raw:
            continue
        try:
            path = Path(cinterforgeDLCAssetPath(raw))
        except Exception:
            continue
        if path.exists():
            return True
    return False


def _manifest_row_is_installed_supported(model: dict[str, Any]) -> bool:
    kind = _safe_text(model.get("selection_kind")).lower()
    runtime = _safe_text(model.get("model_runtime") or model.get("runtime")).lower()
    if kind == "llm":
        return _llm_model_is_installed(model)
    if kind in {"sd_model", "style_lora"}:
        return _image_model_is_installed_and_supported(model)
    if kind in {"assistant", "rag", "registry", "identifire", "workflow", "controlnet", "image_editing"}:
        return _manifest_row_has_any_installed_path(model) or str(model.get("available", "")).strip().lower() in {"true", "1", "yes", "on"}
    # Unknown rows with explicit runtime/path fields are features too; only show
    # them in consuming workspaces when the local payload exists.  Rows with no
    # paths are preserved as structural/static options.
    if runtime or _manifest_model_path_values(model):
        return _manifest_row_has_any_installed_path(model) or _image_model_is_installed_and_supported(model)
    return True

def _filter_manifest_for_installed_supported_models(manifest: dict[str, Any]) -> dict[str, Any]:
    filtered = dict(manifest)
    buckets = []
    emitted_ids: set[str] = set()
    for bucket in manifest.get("buckets") or []:
        if not isinstance(bucket, dict):
            continue
        out_bucket = dict(bucket)
        out_models = []
        for model in bucket.get("models") or []:
            if not isinstance(model, dict):
                continue
            row = _platform_rewrite_image_model(model)
            if (os.environ.get("CINTERFORGE_DESKTOP_USER_DATA_ROOT") and
                    _safe_text(row.get("selection_kind")).lower() == "sd_model" and
                    _safe_text(row.get("model_runtime") or row.get("runtime")).lower() in
                    {"diffusers", "torch", "diffusers-single-file", "safetensors", "onnx"}):
                from cf.io.CinterPluginCatalog import native_generation_model
                row = native_generation_model(Path(cinterforgeDLCInstallPath()), row)
                if row is None:
                    print_log(f"[Forge.ModelInventory] no complete native generation model for {model.get('id')}; expected under {cinterforgeDLCInstallPath()}/Downloaded or BuiltIn")
                    continue
            if not _manifest_row_is_installed_supported(row):
                continue
            row = _sanitize_model_manifest_row_for_workspace(row)
            out_models.append(row)
            mid = _safe_text(row.get("id") or row.get("value") or row.get("name"))
            if mid:
                emitted_ids.add(mid)
        if out_models:
            out_bucket["models"] = out_models
            buckets.append(out_bucket)
    filtered["buckets"] = buckets
    defaults = dict(filtered.get("defaults") or {})
    default_sd = _safe_text(defaults.get("sd_model_id"))
    if default_sd and default_sd not in emitted_ids:
        for bucket in buckets:
            for model in bucket.get("models") or []:
                if _safe_text(model.get("selection_kind")).lower() == "sd_model":
                    defaults["sd_model_id"] = _safe_text(model.get("id") or model.get("value") or model.get("name"))
                    defaults["sd_model_name"] = _safe_text(model.get("name") or defaults["sd_model_id"])
                    defaults["sd_model_selection"] = "installed_supported"
                    break
            if defaults.get("sd_model_selection") == "installed_supported":
                break
    filtered["defaults"] = defaults
    filtered["platform_filter"] = {
        "windows_non_nvidia_prefers_onnx": _is_windows_non_nvidia_for_models(),
        "windows_ryzen_prefers_special_sd15": _is_windows_ryzen_for_models(),
        "nvidia": has_nvidia_gpu(),
    }
    return filtered
def _apply_effective_llm_default(manifest: dict[str, Any]) -> dict[str, Any]:
    """Expose the same best-installed default to the browser model selector.

    Keep the underlying manifest rows intact, but rewrite the response defaults
    so the UI and backend agree when a new conversation has no explicit model
    selection yet.
    """
    best = _best_installed_llm_model(manifest)
    if best is None:
        return manifest
    best_id = _safe_text(best.get("id") or best.get("value") or best.get("name"))
    if not best_id:
        return manifest
    manifest = dict(manifest)
    defaults = dict(manifest.get("defaults") or {})
    original = _safe_text(defaults.get("llm_model_id"))
    defaults["llm_model_id"] = best_id
    defaults["llm_model_name"] = _safe_text(best.get("name") or best_id)
    defaults["llm_model_selection"] = "best_installed"
    if original and original != best_id:
        defaults["llm_model_manifest_default_id"] = original
    manifest["defaults"] = defaults
    return manifest


def _apply_text_model_contract(cinter, form: dict[str, str], conv_type: str, model_state: dict[str, Any]) -> None:
    manifest = _load_generative_models_manifest_from_app(form)
    selected = _safe_text(form.get("llm_model_id") or model_state.get("model_id") or model_state.get("id"))
    model = _select_llm_model(manifest, selected)
    runtime = _safe_text(model.get("model_runtime") or model.get("runtime"), "gguf").lower()
    model_id = _safe_text(model.get("id") or model.get("value"))
    model_name = _safe_text(model.get("name") or model_id)
    model_path = _llm_model_best_path(model)

    if not model_id:
        raise ValueError("Selected LLM row is missing id in app generative_models.json.")
    if runtime == "gguf":
        if not model_path:
            raise ValueError(f"Selected LLM {model_id!r} is gguf but has no model_file_path/model_path.")
        if not Path(model_path).is_file():
            searched = ", ".join(str(p) for p in _llm_model_file_candidates(model))
            raise FileNotFoundError(f"Selected LLM {model_id!r} was not found via app model paths. Searched: {searched}")

    form["llm_model_runtime"] = runtime
    form["llm_model_id"] = model_id
    form["llm_model_name"] = model_name
    form["llm_model_path"] = model_path
    form["generative_models_json"] = json.dumps(manifest, ensure_ascii=False)

    model_state["runtime"] = runtime
    model_state["model_id"] = model_id
    model_state["model_name"] = model_name
    model_state["model_path"] = model_path


def desktop_feature_inventory() -> dict[str, Any]:
    """Project the verified native installation into the shared workspace contract.

    Runtime definitions alone do not establish installation. Only installed
    template Cards enable assistants; RAG and models use their existing owners.
    """
    if not os.environ.get("CINTERFORGE_DESKTOP_USER_DATA_ROOT"):
        raise RuntimeError("Native Desktop inventory requires native user storage")
    from cf.io.CinterIO import application_root
    root = application_root(os.environ["CINTERFORGE_DESKTOP_USER_DATA_ROOT"])
    templates = Path(cinterforgeTemplatesPath())
    installed = json.loads((root / "PlugIns" / "cinterforge_installed_plugins.json").read_text(encoding="utf-8"))
    if installed.get("schema") != "cinterforge.installed_plugins.v2":
        raise RuntimeError("Invalid native installed plugin inventory")
    models = model_manifest_response()
    packs = discover_rag_packs()
    selected = set(installed.get("selected_templates", []))
    for entry in installed.get("entries", []):
        if entry.get("payload_installed") is True:
            selected.update(entry.get("template_dests", []))
    assistants = []
    for key, cfg in CONV_TYPES.items():
        if key == "CONV-HOPE" and os.environ.get("CINTERFORGE_BUILD_MODE") != "Debug":
            continue
        card = templates / (key + ".jpg")
        if card.name not in selected or not card.is_file() or card.is_symlink():
            continue
        rag_available = any(pack.get("rag_pack_id") == cfg.default_pack
                            and _rag_matches_conversation(pack, cfg.conv_type) for pack in packs)
        assistants.append({
            "assistant_id": cfg.game if key != "CONV-HOPE" else "hope",
            "name": cfg.title.removesuffix(" Conversation"),
            "installed": True, "visible": True, "rag_available": rag_available,
            "runtime": {"conv_type": key, "title": cfg.title,
                        "label": cfg.title.removesuffix(" Conversation"),
                        "rag": cfg.rag_publisher, "data": cfg.data_code,
                        "game": cfg.game, "rag_required": cfg.default_rag_enabled,
                        "rag_pack": cfg.default_pack},
        })
    types = [entry["runtime"]["conv_type"] for entry in assistants]
    payloads = [entry["pack_dest"] for entry in installed.get("entries", [])
                if entry.get("payload_installed") is True and entry.get("pack_dest")]
    from cf.io.CinterIdentifire import installed_recognizers
    return {"ok": True, "schema": "cinterforge.native-feature-inventory.v1",
            "mode": "Terminal", "assistants": assistants,
            "conversation_types": types, "payload_cards": payloads,
            "identifire_plugins": installed_recognizers(templates, installed),
            "model_manifest": models["manifest"],
            "cinter_visible": "CONV-CINTER" in types,
            "cinter_available": "CONV-CINTER" in types and bool(models["llm_models"])}


def model_manifest_response(conv_type: str = "CONV-CINTER") -> dict[str, Any]:
    # Kept for compatibility/debugging. The model inventory is app-owned;
    # conv_type is accepted so older callers do not break, but it does not
    # select a plugin/template-owned manifest.
    manifest = _apply_effective_llm_default(_load_generative_models_manifest_from_app({}))
    manifest = _annotate_model_relational_ids(manifest)
    manifest = _filter_manifest_for_installed_supported_models(manifest)
    return {
        "ok": True,
        "manifest": manifest,
        "llm_models": _iter_llm_models(manifest),
        "defaults": manifest.get("defaults") or {},
        "source": manifest.get("_source", "app-model-manifest"),
        "platform_filter": manifest.get("platform_filter") or {},
    }



_PROMPT_TYPO_NORMALIZATIONS = {
    "teh": "the",
    "ddo": "do",
    "ddoes": "does",
    "recipie": "recipe",
    "recpies": "recipes",
    "ingrediants": "ingredients",
    "gusardian": "guardian",
    "gaurdian": "guardian",
    "drgon": "dragon",
    "dragoin": "dragon",
}
_FOLLOWUP_CONTEXT_PHRASES = (
    "what should i bring", "what should we bring", "what do i bring", "what do we bring",
    "what should i use", "what should we use", "what do i use", "what do we use",
    "what else", "anything else", "what about", "how about", "what next", "next",
    "then what", "what now", "after that", "and then", "but if", "if you assume", "assuming", "yes", "no",
)
_CONTEXT_DEPENDENT_STARTERS = (
    "can i", "can we", "should i", "should we", "do i", "do we", "does it",
    "is it", "will it", "would it", "can it", "can they", "should it", "should they",
)
_STANDALONE_QUESTION_STARTERS = (
    "how do i", "how do we", "how can i", "how can we", "how to",
    "how long", "how many", "how much",
    "where do i", "where do we", "where can i", "where can we",
    "what is", "what are", "what makes", "what ingredient", "what ingredients",
    "what is faster", "what's faster", "which is faster", "which one is faster",
)
_CLARIFICATION_AFFIRMATIVE = {"yes", "y", "yeah", "yep", "sure", "ok", "okay", "correct", "right"}
_CLARIFICATION_NEGATIVE = {"no", "n", "nope", "wrong", "incorrect"}
_CLARIFICATION_OPTION_RE = re.compile(r"^\s*(?:option\s*)?([a-z]|[0-9]+)\s*[\).:-]?\s*$", re.I)
_GENERIC_CHAT_PROMPTS = {
    "hi", "hello", "hey", "yo", "sup", "thanks", "thank you", "ok", "okay",
    "cool", "nice", "great", "awesome", "test", "testing",
}
_GENERIC_CHAT_PREFIXES = ("hello ", "hi ", "hey ", "thanks ", "thank you ")
_GENERIC_CHAT_PLAYFUL_TERMS = {
    "joke", "jokes", "funny", "laugh", "silly", "goofy", "humor", "humour",
}
_PLAYFUL_CHAT_REQUEST_TERMS = {
    "tell", "say", "make", "give", "write", "do", "got", "have", "share",
}
_GENERIC_CHAT_PLAYFUL_TYPOS = {
    "somethgin": "something",
    "somethign": "something",
    "funnny": "funny",
}
_CREATIVE_CHAT_PATTERNS = (
    "what should i name", "what should we name", "what should i call", "what should we call",
    "help me name", "help us name", "help me call", "help us call",
    "name my", "name our", "names for", "name ideas", "cool names",
    "give me names", "suggest names", "suggest a name", "come up with names",
)


def _normalize_generic_chat_text(prompt: str) -> str:
    """Normalize tiny casual-chat typos before stale context can attach."""
    q = _safe_text(prompt).lower().strip(" .!?;:\t\n")
    if not q:
        return ""
    words = [_GENERIC_CHAT_PLAYFUL_TYPOS.get(w, w) for w in re.findall(r"[a-z0-9']+", q)]
    return " ".join(words)


def _is_generic_chat_prompt(prompt: str) -> bool:
    """Return true for social/non-domain chat that must not inherit game context."""
    q = _normalize_generic_chat_text(prompt)
    if not q:
        return False
    if q in _GENERIC_CHAT_PROMPTS:
        return True
    words = re.findall(r"[a-z0-9']+", q)
    if len(words) <= 3 and any(q.startswith(prefix.strip()) for prefix in _GENERIC_CHAT_PREFIXES):
        return True
    # Requests for jokes/funny banter are conversation turns, even when the user
    # gives a light topic like "about the Nether".  Keep this ahead of RAG so
    # playfulness never inherits stale game context or enters the function funnel.
    word_set = set(words)
    if word_set & _GENERIC_CHAT_PLAYFUL_TERMS:
        if len(words) <= 8 or word_set & _PLAYFUL_CHAT_REQUEST_TERMS:
            return True
    if len(words) <= 8 and "say" in word_set and "something" in word_set:
        return True
    if any(pattern in q for pattern in _CREATIVE_CHAT_PATTERNS):
        return True
    return False


def _is_creative_chat_prompt(prompt: str) -> bool:
    """Return true for creative/naming turns that should be plain chat."""
    q = _normalize_generic_chat_text(prompt)
    return bool(q and any(pattern in q for pattern in _CREATIVE_CHAT_PATTERNS))


_CONVERSATIONAL_IDENTITY_PATTERNS = (
    "what is your name", "what's your name", "who are you", "what are you",
    "what should i call you", "what do i call you", "are you cinter",
    "who am i talking to", "who am i speaking to", "who am i chatting with",
    "what assistant am i talking to", "which assistant is this", "what card am i talking to",
)
_CONVERSATIONAL_PURPOSE_PATTERNS = (
    "what is your purpose", "what's your purpose", "what do you do",
    "what can you do", "what can you help me with", "what can you help with",
    "how can you help", "how can you help me", "help me use this",
)
_CONVERSATIONAL_SCOPE_PATTERNS = (
    "anything besides minecraft", "besides minecraft", "other than minecraft",
    "other games", "what else can you do", "can you do anything else",
    "can you help with anything else", "anything else you can do",
)


def _is_capability_help_prompt(prompt: str) -> bool:
    """Return true for short help/menu requests that should bypass domain lookup."""
    q = _normalize_generic_chat_text(prompt) or _safe_text(prompt).lower().strip(" .!?;:\t\n")
    if not q:
        return False
    if q in {"help", "capabilities", "functions", "menu", "what can you do", "what do you do", "what can you help me with", "what can you help with", "show me what you can do", "what kinds of questions can i ask"}:
        return True
    return any(p in q for p in _CONVERSATIONAL_PURPOSE_PATTERNS)
_CONVERSATIONAL_UTILITY_PATTERNS = (
    "what time is it", "what's the time", "tell me the time", "current time",
)
_CONVERSATIONAL_OTHER_PACK_TERMS = {"pokemon", "magic", "yu-gi-oh", "yugioh", "tcg", "deck"}


def _is_utility_time_prompt(prompt: str) -> bool:
    """Return true only for direct clock/time questions.

    Context-resolved prompts may contain phrases like
    "previous question=what time is it".  Treating that substring as a new
    clock request caused standalone gameplay questions such as
    "How long does it take to travel 1000 blocks?" to bypass RAG.
    """
    q = _safe_text(prompt).lower().strip(" .!?;:\t\n")
    if not q:
        return False
    if any(marker in q for marker in ("context:", "previous question=", "intent=")):
        return False
    return any(q == pattern or q.startswith(pattern + " ") for pattern in _CONVERSATIONAL_UTILITY_PATTERNS)


def _looks_like_conversation_control_prompt(prompt: str) -> bool:
    """Return true for assistant/meta turns that must not inherit game context.

    This helper intentionally duplicates the broad shape of the classifier
    without needing a ConvType.  It is used before contextual rewrite so stale
    pending state cannot turn control questions into Minecraft retrieval.
    """
    q = _safe_text(prompt).lower().strip(" .!?;:\t\n")
    if not q:
        return False
    if _is_generic_chat_prompt(q):
        return True
    if any(p in q for p in _CONVERSATIONAL_IDENTITY_PATTERNS):
        return True
    if _is_capability_help_prompt(q):
        return True
    if _is_utility_time_prompt(q):
        return True
    if any(p in q for p in _CONVERSATIONAL_SCOPE_PATTERNS):
        return True
    words = set(re.findall(r"[a-z0-9']+", q))
    asks_about_ability = any(p in q for p in ("can you", "do you", "are you able", "besides", "other"))
    if asks_about_ability and ("else" in words or "anything" in words or "other" in words):
        return True
    mentions_other_pack = bool(words & _CONVERSATIONAL_OTHER_PACK_TERMS)
    card_game_context = bool(words & {"card", "cards", "deck", "tcg", "game", "games"})
    return mentions_other_pack and (asks_about_ability or card_game_context)


def _conversation_intent_kind(prompt: str, cfg: ConvType) -> str:
    """Classify safe assistant/chat questions that should not hit domain RAG.

    RAG packs answer game/card facts.  Questions about the assistant itself,
    its purpose, greetings, and available scopes are conversational control
    traffic.  Routing them here prevents generic words like "name" or
    "purpose" from retrieving unrelated Minecraft records.
    """
    q = _normalize_generic_chat_text(prompt) or _safe_text(prompt).lower().strip(" .!?;:\t\n")
    if not q:
        return ""
    # Treat bare help/greeting turns as the capability menu for the active
    # conversation card. Users commonly open a new expert card with "hello"
    # or "help", and the useful response is the same player-facing menu as
    # "what can you do?" rather than a generic salutation.
    if q in {"help", "hello", "hi", "hey"}:
        return "purpose"
    if _is_generic_chat_prompt(q):
        words = set(re.findall(r"[a-z0-9']+", q))
        if q in {"thanks", "thank you"}:
            return "thanks"
        if words & _GENERIC_CHAT_PLAYFUL_TERMS or ("say" in words and "something" in words):
            return "playful_chat"
        return "greeting"
    words = set(re.findall(r"[a-z0-9']+", q))
    if words & _GENERIC_CHAT_PLAYFUL_TERMS and (len(words) <= 8 or words & _PLAYFUL_CHAT_REQUEST_TERMS):
        return "playful_chat"
    if any(pattern in q for pattern in _CREATIVE_CHAT_PATTERNS):
        return "playful_chat"
    if any(p in q for p in _CONVERSATIONAL_IDENTITY_PATTERNS):
        return "identity"
    if _is_capability_help_prompt(q):
        return "purpose"
    if _is_utility_time_prompt(q):
        return "utility_time"
    # Scope questions are especially important on CONV-CRFT because users may
    # ask whether the Minecraft card can also talk about other games.  Explicit
    # phrases always count; individual game/card terms only count when the user
    # is asking about our abilities or another card-game context.
    if any(p in q for p in _CONVERSATIONAL_SCOPE_PATTERNS):
        return "scope"
    words = set(re.findall(r"[a-z0-9']+", q))
    asks_about_ability = any(p in q for p in ("can you", "do you", "are you able", "besides", "other"))
    if asks_about_ability and ("else" in words or "anything" in words or "other" in words):
        return "scope"
    mentions_other_pack = bool(words & _CONVERSATIONAL_OTHER_PACK_TERMS)
    card_game_context = bool(words & {"card", "cards", "deck", "tcg", "game", "games"})
    if mentions_other_pack and (asks_about_ability or card_game_context):
        return "scope"
    return ""


def _conversation_personality_line(personality_id: str, kind: str) -> str:
    """Return a kid-safe personality line for conversational control answers."""
    for category in (kind, "conversational", "generic"):
        line = _personality_line(personality_id, category)
        if line:
            return line
    return ""


def _generated_playful_chat_answer(
    prompt: str,
    cfg: ConvType,
    personality_id: str,
    conv: dict[str, Any],
    *,
    form: dict[str, str] | None = None,
) -> str:
    """Generate a fresh kid-safe joke/chat line with the local text model.

    This intentionally has no built-in joke list.  The product can tune the
    voice through the selected personality, while the actual joke text is made
    at runtime by the app-owned local model.  The function stays generic across
    CONV cards by using the active card title/game as context instead of
    hard-coding CraftMaster-specific jokes.
    """
    recent_limit = 12
    recent = _conversation_recent_commentary(conv, recent_limit)
    recent_norm = {_normalize_commentary_for_compare(v) for v in recent}
    _pid, persona = _personality_for_id(personality_id)
    label = _safe_text(persona.get("label") or personality_id or "friendly")
    description = _safe_text(persona.get("description") or "kid-safe and helpful")
    card_scope = cfg.title.replace(" Conversation", "").strip() or (cfg.game.title() if cfg.game else "this card")

    generation_form: dict[str, str] = dict(form or {})
    model_state: dict[str, Any] = conv.setdefault("model", {}) if isinstance(conv, dict) else {}
    try:
        # Conversational jokes bypass the normal RAG answer path, so they need
        # to resolve the same app-owned local model contract here.
        _apply_text_model_contract(None, generation_form, cfg.conv_type, model_state)
    except Exception as exc:
        print_log(f"[CinterConversation] playful generation unavailable conv_type={cfg.conv_type}: {exc!r}")
        return _kid_safe_filter("I need a local text model selected before I can make a fresh joke.")

    runtime = _safe_text(generation_form.get("llm_model_runtime")).lower()
    model_path = _safe_text(generation_form.get("llm_model_path"))
    if runtime != "gguf" or not model_path:
        print_log(
            f"[CinterConversation] playful generation skipped runtime={runtime!r} "
            f"model_path_present={bool(model_path)}"
        )
        return _kid_safe_filter("I need a local text model selected before I can make a fresh joke.")

    try:
        from cf.ai.CinterAIRuntime import CinterAIRuntime, CinterTextRequest

        game_hint = _safe_text(cfg.game)
        if cfg.conv_type == "CONV-CINTER":
            joke_domain = "general CinterForge / friendly everyday humor"
            domain_rule = "Cinter mode may tell a general joke."
        else:
            joke_domain = card_scope or (game_hint.title() if game_hint else "the active expert domain")
            domain_rule = (
                "The active expert card controls the joke topic domain. "
                "Always make the joke belong to this domain. If the player asks for a joke about another topic, "
                "blend that topic into the expert domain instead of leaving the domain."
            )
        style_scope = (
            "Personality controls voice, energy, pacing, and delivery only; "
            "it does not change the expert domain of the joke."
        )
        commentary = persona.get("commentary") if isinstance(persona.get("commentary"), dict) else {}
        require_joke = _is_joke_request(prompt)
        for attempt in range(1, 4):
            seed = f"{random.getrandbits(48):012x}"
            requested_shape = "Write one fresh, kid-safe joke with a complete setup and punchline. " if require_joke else "Write one fresh, kid-safe playful chat response. "
            system = (
                requested_shape
                + "Do not answer a factual lookup question. Do not use adult humor, insults, scary threats, profanity, or bathroom humor. "
                "Do not quote, parody, imitate, or name any known character, streamer, host, movie, TV show, franchise, slogan, meme, or catchphrase. "
                "Do not think out loud. Do not output reasoning tags such as <think>. "
                "Do not describe what the user wants. Never start with Okay, Let's see, The user wants, or I need to. "
                "A joke must include both the setup and the punchline in the same response. Never return only a question. "
                "Avoid labels like Here is a joke. Use simple words. No technical app words. Return only the complete joke/chat line."
            )
            user = (
                f"Card scope: {card_scope}\n"
                f"Joke domain: {joke_domain}\n"
                f"Domain rule: {domain_rule}\n"
                f"Personality: {label}\n"
                f"Personality description: {description}\n"
                f"Style scope: {style_scope}\n"
                f"Player request / optional topic to blend in: {_safe_text(prompt)[:220]}\n"
                f"Recent generated lines to avoid: {json.dumps(recent[-8:], ensure_ascii=False)}\n"
                f"Variation seed: {seed}\n"
                f"Attempt: {attempt}\n"
                "Length: one or two short sentences, 45 words max.\n"
                "Start immediately with the complete kid-safe domain joke/chat line. Include punchline. No labels. No <think>."
            )
            request = CinterTextRequest.from_values(
                prompt=user,
                system_prompt=system,
                model_id=_safe_text(generation_form.get("llm_model_id")),
                model_name=_safe_text(generation_form.get("llm_model_name")),
                model_path=model_path,
                model_runtime=runtime,
                # Reasoning-tuned GGUFs sometimes emit a hidden <think> block
                # before the final line. Give them enough room to finish so
                # `_clean_commentary_line` can strip the private block and keep
                # the generated joke, instead of failing on a truncated thought.
                max_tokens=384,
                temperature=0.98,
                top_p=0.94,
            )
            generated = CinterAIRuntime.generate_text(request)
            line = _clean_commentary_line(generated, commentary, 45, require_joke=_is_joke_request(prompt))
            if line and _normalize_commentary_for_compare(line) not in recent_norm:
                _remember_commentary(conv, line, recent_limit)
                print_log(
                    f"[CinterConversation] generated playful chat conv_type={cfg.conv_type} "
                    f"model={generation_form.get('llm_model_id','')} attempt={attempt} line={line[:90]!r}"
                )
                return line
            print_log(
                f"[CinterConversation] generated playful chat rejected duplicate/empty "
                f"conv_type={cfg.conv_type} attempt={attempt} raw={_safe_text(generated)[:80]!r}"
            )
    except Exception as exc:
        print_log(f"[CinterConversation] playful generation failed conv_type={cfg.conv_type}: {exc!r}")
    fallback = _fallback_playful_chat_line(prompt, cfg, personality_id, conv)
    print_log(f"[CinterConversation] playful generation fallback conv_type={cfg.conv_type} line={fallback[:90]!r}")
    return fallback



def _conversation_capability_answer(cfg: ConvType) -> str:
    """Describe the active expert card's abilities without exposing function ids.

    Expert-specific capability menus belong to the active plugin/RAG pack.  The
    shared brain only asks the active pack for ``conversation.capability`` rows
    and renders the player-facing descriptions it gets back.  This keeps
    CraftMaster, Magic, Yu-Gi-Oh!, Pokémon, and future expert cards from leaking
    their product-specific menus into generic Cinter code.
    """
    card_scope = cfg.title.replace(" Conversation", "").strip() or (cfg.game.title() if cfg.game else "this card")
    if cfg.default_pack and cfg.conv_type != "CONV-CINTER":
        try:
            hits = retrieve_rag(
                "what can you do capabilities help functions tell a joke",
                [cfg.default_pack],
                cfg.game,
                limit=8,
                function_filter="conversation.capability",
                conv_type=cfg.conv_type,
            )
        except Exception as exc:
            print_log(f"[CinterConversation] capability lookup failed conv_type={cfg.conv_type}: {exc!r}")
            hits = []
        for hit in hits or []:
            data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
            body = _safe_text(
                data.get("answer_markdown")
                or data.get("grounded_answer")
                or data.get("text")
                or hit.get("text")
            ).strip()
            if body:
                print_log(
                    f"[CinterConversation] capability answer loaded conv_type={cfg.conv_type} "
                    f"title={_safe_text(data.get('title') or hit.get('title'))[:80]!r}"
                )
                return body
        print_log(f"[CinterConversation] no plugin capability rows conv_type={cfg.conv_type} pack={cfg.default_pack!r}")

    # Generic Cinter fallback only.  It deliberately avoids game/card-specific
    # examples; expert cards should ship their own capability menu rows.
    return "\n".join([
        f"I can help with {card_scope}.",
        "- **Local answers** — Answer from the active card or plugin data when it is available, and say when it is missing. Example: “What do you know from this card?”",
        "- **Tables and lists** — Show readable tables or lists when the active pack provides them. Example: “Show me the main tables.”",
        "- **Conversation cards** — Keep this chat organized as a portable CONV card. Example: “What is this conversation card for?”",
        "- **Tell a joke** — Generate a fresh general Cinter joke, blending in your topic when possible. Example: “Tell me a joke about robots.”",
    ])


def _conversation_control_answer(
    prompt: str,
    cfg: ConvType,
    personality_id: str,
    conv: dict[str, Any],
    form: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Return assistant/meta answers without calling domain RAG.

    These answers are product/conversation level, not game facts.  For playful
    chat, use the selected local text model so jokes can be fresh instead of a
    baked-in list.  If no local model is available, fail visibly and safely
    instead of pretending a hard-coded joke is generated.
    """
    kind = _conversation_intent_kind(prompt, cfg)
    if not kind:
        return "", ""

    line = _conversation_personality_line(personality_id, kind)
    card_scope = cfg.title.replace(" Conversation", "").strip() or (cfg.game.title() if cfg.game else "this card")

    if kind == "identity":
        body = f"I'm Cinter. I help with {card_scope}."
    elif kind == "purpose":
        body = _conversation_capability_answer(cfg)
    elif kind == "scope":
        body = f"I am focused on {card_scope} here, so I will not mix in answers from other cards."
    elif kind == "utility_time":
        body = "I am not built to tell the current time yet."
    elif kind == "thanks":
        body = "You're welcome!"
    elif kind == "playful_chat":
        body = _generated_playful_chat_answer(prompt, cfg, personality_id, conv, form=form)
    else:
        body = f"Hi! I'm ready to help with {card_scope}."

    # Keep identity/scope/help text clean.  Personality lines are for pure
    # blue conversational turns, not for explaining how the product works.
    if kind in {"thanks", "greeting"} and line and line not in body:
        body = line + "\n\n" + body
    return _kid_safe_filter(body), kind




def _looks_like_bare_list_prompt(prompt: str) -> bool:
    """Return true for under-specified list requests that need a topic.

    A bare phrase such as "give me a list" has action words but no usable
    subject.  Treat it as a generic missing-topic clarification before any
    plugin function can turn the word "list" into a fake subject.
    """
    q = _normalize_generic_chat_text(prompt) or _safe_text(prompt).lower().strip(" .!?;:\t\n")
    if not q:
        return False
    words = re.findall(r"[a-z0-9']+", q)
    if not words or len(words) > 5:
        return False
    word_set = set(words)
    if not (word_set & {"list", "table", "chart"}):
        return False
    topic_words = word_set - {
        "give", "show", "make", "tell", "send", "me", "us", "a", "an", "the",
        "some", "list", "table", "chart", "please", "of", "for", "about",
    }
    return not topic_words

def _looks_like_speed_value_prompt(prompt: str) -> bool:
    """Return true for speed/range asks that need numeric constants.

    CraftMaster currently does not ship trustworthy normalized speed, travel,
    throw-distance, or projectile-range constants.  Treat these as blue
    unsupported-data turns instead of letting weak retrieval route them to
    nearby entities such as Enderman, sheep, or generic checklist records.
    """
    q = _safe_text(prompt).lower()
    if not q:
        return False
    speed_terms = (
        "faster", "slower", "fastest", "slowest", "speed", "speeds",
        "travel speed", "how fast", "how long", "travel time", "blocks per",
        "blocks/sec", "blocks per second", "mph", "meters per second",
    )
    distance_terms = (
        "how far", "range", "distance", "fly", "flies", "go", "goes",
        "travel", "travels", "thrown", "throw", "throws", "launch", "launched",
    )
    comparison_terms = (" vs ", " versus ", "compare", "comparison", "better")
    speed_subject_terms = (
        "boat", "horse", "camel", "strider", "minecart", "elytra",
        "player", "sprint", "swim", "walk", "run", "ice", "packed ice", "blue ice",
    )
    throw_subject_terms = (
        "ender pearl", "ender pearls", "eye of ender", "eyes of ender",
        "ender eye", "ender eyes", "snowball", "egg", "trident", "arrow",
        "potion", "splash potion", "wind charge", "firework",
    )
    asks_speed = any(t in q for t in speed_terms) and (
        any(t in q for t in speed_subject_terms) or any(t in q for t in comparison_terms)
    )
    asks_range = ("how far" in q or "range" in q or "distance" in q) and any(t in q for t in throw_subject_terms)
    asks_throw_distance = any(t in q for t in throw_subject_terms) and any(t in q for t in distance_terms) and any(t in q for t in ("throw", "thrown", "fly", "flies", "go", "goes"))
    return asks_speed or asks_range or asks_throw_distance


def _speed_values_unavailable_answer(prompt: str, cfg: ConvType, personality_id: str, conv: dict[str, Any] | None = None) -> str:
    """Return a varied blue answer when Cinter lacks speed/range numbers."""
    q = _safe_text(prompt).lower()
    range_subject = any(t in q for t in ("ender pearl", "ender pearls", "eye of ender", "eyes of ender", "ender eye", "ender eyes", "snowball", "egg", "trident", "arrow", "potion", "wind charge"))
    recent = {_normalize_commentary_for_compare(v) for v in _conversation_recent_commentary(conv, 12)}
    if range_subject:
        lines = [
            "I do not know the exact throw distance yet, and I do not want to invent Minecraft physics. The tiny measuring tape got launched with the projectile.",
            "I do not have trustworthy range numbers for that yet. I could guess, but then the Ender Eye would file a complaint with math.",
            "I cannot prove the exact distance yet, so I am not going to fake it. The projectile went that way, and my confidence went the other way.",
            "I do not know the exact range yet. The official little ruler is apparently still chasing the thing through the sky.",
        ]
    else:
        lines = [
            "I do not know the exact speed numbers yet, and I do not want to invent a horse-versus-boat race. The speedometer appears to have wandered off with a compass.",
            "I cannot call that race fairly yet. I am missing the exact speed numbers, and the horse is already looking suspiciously proud.",
            "I do not have the numbers I need to rank those speeds. No fake stopwatch today; the tiny racing judge has been dismissed.",
            "I cannot prove the winner yet, so I am not going to crown a champion. The boat and horse can keep glaring at each other for now.",
        ]
    line = next((v for v in random.sample(lines, len(lines)) if _normalize_commentary_for_compare(v) not in recent), lines[0])
    _remember_commentary(conv, line, 12)
    return _kid_safe_filter(line)


_CINTER_PRODUCT_WORDS = {
    "cinter", "cinterforge", "forge", "card", "cards", "uci", "ucreg", "registry",
    "template", "templates", "workspace", "collection", "workshop", "rag", "local",
    "pack", "packs", "conversation", "assistant", "help", "model", "steam",
}
_DOMAIN_FACT_HINT_WORDS = {
    "minecraft", "craftmaster", "potion", "potions", "dye", "dyes", "horse", "boat",
    "mob", "mobs", "biome", "biomes", "craft", "crafting", "recipe", "recipes",
    "pokemon", "pokémon", "magic", "scryfall", "yugioh", "yu-gi-oh", "konami", "deck", "tcg",
}


def _looks_like_external_fact_prompt(prompt: str, cfg: ConvType) -> bool:
    """Return true when a non-RAG card is being asked for domain facts."""
    q = _safe_text(prompt).lower().strip()
    if not q:
        return False
    words = set(re.findall(r"[a-z0-9']+", q))
    if words & _CINTER_PRODUCT_WORDS:
        return False
    if words & _DOMAIN_FACT_HINT_WORDS:
        return True
    fact_starters = (
        "what is", "what are", "which is", "which one", "who is", "where is",
        "where do", "how do", "how can", "how many", "how much", "how long",
        "tell me about", "explain", "define", "compare",
    )
    return any(q.startswith(starter) for starter in fact_starters)


def _conversation_fallback_answer(prompt: str, cfg: ConvType, personality_id: str, conv: dict[str, Any], reason: str = "") -> tuple[str, str]:
    """Return a blue/conversational fail-closed answer for unsupported facts."""
    if cfg.conv_type == "CONV-CINTER":
        body = (
            "I am not the right helper for that question yet. Pick the matching helper for the game, "
            "and I will take another swing."
        )
    elif not getattr(cfg, "default_rag_enabled", False):
        body = "I do not have that in my memory banks yet, and I do not want to guess."
    else:
        body = "I do not have that in my memory banks yet, and I do not want to guess."
    if reason:
        print_log(f"[CinterConversation] fallback reason={reason}")
    return _kid_safe_filter(body), "conversation_fallback"


async def _plain_chat_answer(
    prompt: str,
    cfg: ConvType,
    personality_id: str,
    conv: dict[str, Any],
    form: dict[str, str] | None,
    cinter: Any,
    *,
    reason: str = "",
    strict: bool = False,
) -> str:
    """Run the active local text model as plain chat, with no RAG response type.

    This is the escape hatch for low-confidence local lookup.  Once retrieval
    cannot prove that it has the requested subject, the turn is no longer a
    Minecraft function answer or a clarification; it is just chat.
    """
    if reason:
        print_log(f"[CinterConversation] plain chat fallback conv_type={cfg.conv_type} reason={reason}")
    generation_form: dict[str, str] = dict(form or {})
    model_state: dict[str, Any] = conv.setdefault("model", {}) if isinstance(conv, dict) else {}
    try:
        _apply_text_model_contract(cinter, generation_form, cfg.conv_type, model_state)
    except Exception as exc:
        print_log(f"[CinterConversation] plain chat unavailable conv_type={cfg.conv_type}: {exc!r}")
        if strict:
            raise
        fallback, _kind = _conversation_fallback_answer(prompt, cfg, personality_id, conv, reason=reason or "plain_chat_unavailable")
        return fallback

    card_scope = cfg.title.replace(" Conversation", "").strip() or (cfg.game.title() if cfg.game else "this card")
    history: list[str] = []
    for msg in (conv.get("conversation", {}) or {}).get("messages", [])[-8:]:
        if not _message_matches_current_conv(msg, cfg):
            continue
        role = _safe_text(msg.get("role"), "user").lower()
        text = _safe_text(msg.get("text") or msg.get("html"))
        if not text:
            continue
        if role == "user" and _normalize_prompt_text(text).lower() == _normalize_prompt_text(prompt).lower():
            continue
        history.append(f"{role}: {text}")

    identity = ("You are Cinter, CinterForge's friendly AI ambassador and local assistant."
                if cfg.conv_type == "CONV-CINTER" else f"You are the friendly chat voice for {card_scope}.")
    style = "Warm, lightly playful" if personality_id == "playful_light" else "Friendly and clear"
    system_prompt = (
        f"{identity} {style}. Talk naturally to the user. "
        "Answer questions, offer creative ideas and tell jokes when asked. "
        "Be honest about what you do not know. Keep replies kid-safe and on-topic. "
        "Use as much detail as the current question warrants."
    )
    chat_prompt = (
        "Same-mode recent chat:\n"
        + ("\n".join(history) if history else "(none)")
        + "\n\nUser message:\n"
        + _safe_text(prompt)
        + "\n\nAssistant chat reply:"
    )
    try:
        cinter.form = generation_form
        cinter.form["prompt"] = chat_prompt
        response = await processPromptText(chat_prompt, cinter, "local", system_prompt=system_prompt, be_silent=True,
                                           rag_query=_safe_text(prompt), conversation_mode="direct",
                                           conversation_history=tuple(history))
        response = _clean_model_response(response)
        response = _public_friendly_table_text(_strip_user_visible_source_prose(response))
        if strict:
            response = _kid_safe_filter(response)
        else:
            response = _apply_kid_safe_answer_style(response, cfg, prompt, [], clarification=False, personality_id=personality_id, conv=conv, form=form)
        if response:
            return _kid_safe_filter(response)
        if strict:
            raise RuntimeError("Local LLM returned no text")
    except Exception as exc:
        print_log(f"[CinterConversation] plain chat failed conv_type={cfg.conv_type}: {exc!r}")
        if strict:
            raise
    fallback, _kind = _conversation_fallback_answer(prompt, cfg, personality_id, conv, reason=reason or "plain_chat_failed")
    return fallback


def _top_rag_score(rag_hits: list[dict[str, Any]]) -> int:
    """Return the best retriever score as an integer for routing gates."""
    best = 0
    for hit in rag_hits or []:
        try:
            best = max(best, int(hit.get("score") or 0))
        except Exception:
            continue
    return best


def _has_explicit_domain_intent(prompt: str, cfg: ConvType) -> bool:
    """Return true when the user clearly asks a card-domain question.

    This is a coarse safety gate for generic chat. It intentionally looks for
    action/subject language rather than specific Minecraft facts, so the core
    router stays plugin-agnostic while obvious non-RAG turns can skip retrieval.
    Bare glossary shapes such as "what is unicorn" are *not* enough by
    themselves; they still need a strong local hit or the turn falls back to
    conversation instead of showing unrelated clarification options.
    """
    q = _safe_text(prompt).lower()
    if not q:
        return False
    if cfg.game and cfg.game.lower() in q:
        return True
    if cfg.conv_type == "CONV-CRFT" and any(w in q for w in ("minecraft", "craft", "recipe", "brew", "potion", "mob", "biome", "block", "item", "nether", "end", "stronghold", "villager", "farm", "tame", "breed", "where", "find", "make", "grow", "fight", "defeat", "enchant", "redstone")):
        return True
    return any(w in q for w in ("recipe", "deck", "card", "cards", "strategy", "table", "checklist", "where", "find", "how do i", "how to"))


def _has_relevant_direct_table_evidence(prompt: str, rag_hits: list[dict[str, Any]]) -> bool:
    """Return true when local plugin data already has the requested table.

    This is a generic safety valve for the low-evidence gate.  A small lexical
    score can still be a perfect answer when the active pack supplied an exact
    table row, for example a variant/location table.  Do not let stale
    conversational context turn that into a generic chat response.
    """
    user_prompt = _strip_synthetic_context(prompt) or _safe_text(prompt)
    prompt_tokens = _aggregate_focus_tokens(user_prompt)
    for hit in rag_hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        if _rag_record_function_name(data, _safe_text(hit.get("file"))) != "minecraft.table.lookup":
            continue
        if prompt_tokens and _hit_is_table_exact_enough_for_aggregate(prompt_tokens, hit):
            return True
        if _table_hit_matches_variant_location_prompt(user_prompt, hit):
            return True
    return False


def _low_evidence_non_rag_answer(prompt: str, cfg: ConvType, personality_id: str, rag_hits: list[dict[str, Any]]) -> str:
    """Return a conversational answer when retrieval evidence is clearly weak.

    The goal is to avoid surreal answers like answering "who am I talking to?"
    with a beetroot playbook. Strong or explicit domain evidence still goes down
    the normal RAG path.  Only the user's current turn is classified as chat;
    synthetic context such as ``previous question=tell me a joke`` must never
    turn a real table lookup into a joke response.
    """
    user_prompt = _strip_synthetic_context(prompt) or _safe_text(prompt)
    raw_kind = _conversation_intent_kind(user_prompt, cfg)
    if raw_kind:
        answer, _ = _conversation_control_answer(user_prompt, cfg, personality_id, {}, form=None)
        return answer
    if _looks_like_conversation_control_prompt(user_prompt) or _is_generic_chat_prompt(user_prompt):
        answer, _ = _conversation_control_answer(user_prompt, cfg, personality_id, {}, form=None)
        return answer
    top_score = _top_rag_score(rag_hits)
    if (
        top_score >= 120
        or _has_explicit_domain_intent(user_prompt, cfg)
        or _query_prefers_aggregate_table(user_prompt)
        or _has_relevant_direct_table_evidence(user_prompt, rag_hits)
    ):
        return ""
    body = "I am not sure what to do with that yet. Try asking it a different way, and I will take another swing."
    return _kid_safe_filter(body)

def _strip_synthetic_context(prompt: str) -> str:
    """Remove server-appended context metadata before function scoring/subject extraction."""
    return re.split(r"\bContext\s*:", _safe_text(prompt), maxsplit=1, flags=re.I)[0].strip(" .:;\t\n")


def _is_context_pronoun_followup(prompt: str) -> bool:
    """Return true when a follow-up depends on the active resolved topic.

    Example: after a wood-types table, "where can I find them" should keep the
    resolved table/checklist target.  Rewriting the stripped text literally into
    "Where do I find where can I find them?" loses the target and fails closed.
    """
    raw = _safe_text(prompt)
    if not re.search(r"\bContext\s*:", raw, flags=re.I):
        return False
    q = _strip_synthetic_context(raw).lower()
    q = re.sub(r"\s+", " ", q).strip(" .!?;:")
    if not q:
        return False
    patterns = (
        r"^(?:where|how)\s+(?:can|do|should|would)\s+(?:i|we)\s+(?:find|get|make|use)\s+(?:it|them|that|those)$",
        r"^where\s+(?:is|are)\s+(?:it|them|that|those)$",
        r"^(?:what|how)\s+about\s+(?:it|them|that|those)$",
    )
    return any(re.match(pattern, q) for pattern in patterns)


def _normalize_prompt_text(prompt: str) -> str:
    """Normalize the user's text before routing while preserving intent.

    This is deliberately conservative.  It fixes common chat typos and glued
    action words without rewriting domain facts.  The original prompt is still
    saved, but the normalized/resolved prompt is used for deterministic routing
    and RAG retrieval so tests do not depend on exact typing.
    """
    text = _safe_text(prompt)
    if not text:
        return ""
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = re.sub(r"\s+", " ", text).strip()

    def fix_token(match: re.Match[str]) -> str:
        raw = match.group(0)
        lower = raw.lower()
        fixed = _PROMPT_TYPO_NORMALIZATIONS.get(lower, raw)
        if raw[:1].isupper() and fixed != raw:
            fixed = fixed[:1].upper() + fixed[1:]
        return fixed

    text = re.sub(r"\b[A-Za-z][A-Za-z']*\b", fix_token, text)
    # Split only high-value intent words glued to a following article/pronoun.
    # Example: "killthe guardian" -> "kill the guardian".  Token expansion in
    # retrieval handles broader cases; this improves logs and context state.
    text = re.sub(r"\b(kill|defeat|fight|make|craft|get|find|tame|breed|grow|brew)(the|a|an|it|one)\b", r"\1 \2", text, flags=re.I)
    return text.strip()


def _normalize_incoming_messages(messages: list[Any], cfg: ConvType) -> list[dict[str, Any]]:
    """Return browser/server messages with consistent text and CONV tags.

    The UI used to send visible transcript history without `conv_type`, while
    the server intentionally accepts only same-mode history.  Tagging blank
    entries here keeps old browser payloads useful without relaxing the safety
    check for explicitly mixed conversation modes.
    """
    normalized: list[dict[str, Any]] = []
    for item in messages or []:
        if not isinstance(item, dict):
            continue
        role = _safe_text(item.get("role"), "user") or "user"
        text = _safe_text(item.get("text") or item.get("html") or item.get("stream"))
        if not text:
            continue
        tag = _safe_text(item.get("conv_type") or item.get("conversation_type")).upper()
        msg = dict(item)
        msg["role"] = role
        msg["text"] = text
        msg["conv_type"] = tag or cfg.conv_type
        if item.get("created_at"):
            msg["created_at"] = item.get("created_at")
        normalized.append(msg)
    return normalized[-24:]


def _conversation_state(conv: dict[str, Any]) -> dict[str, Any]:
    conversation = conv.setdefault("conversation", {})
    state = conversation.get("state")
    if not isinstance(state, dict):
        state = {}
        conversation["state"] = state
    return state


def _state_active_context_text(state: dict[str, Any]) -> str:
    title = _safe_text(state.get("active_title") or state.get("active_record_title"))
    entity = _safe_text(state.get("active_entity") or state.get("active_topic"))
    intent = _safe_text(state.get("active_intent"))
    prior = _safe_text(state.get("last_user_prompt") or state.get("last_resolved_prompt"))
    parts = []
    if title:
        parts.append(title)
    if entity and entity.lower() not in " ".join(parts).lower():
        parts.append(entity)
    if intent:
        parts.append(f"intent={intent}")
    if prior:
        parts.append(f"previous question={prior}")
    return "; ".join(parts)


_CORRECTION_INTENT_MARKERS = (
    "no", "nope", "nah", "not that", "not this", "wrong", "wrong one",
    "incorrect", "actually", "i mean", "i meant", "meant", "what i wanted",
    "what i asked", "instead", "rather", "the other", "other one", "bruh", "ugh",
)


def _looks_like_correction_intent(prompt: str) -> bool:
    """Return true when the user is likely correcting the previous answer.

    This intentionally recognizes shapes rather than only exact phrases, so
    casual/gamer wording such as "nah, the portal not elytra" routes through the
    correction/clarification path.  It still requires a correction marker or a
    contrast marker; domain terms remain plugin data, not hard-coded here.
    """
    q = _safe_text(prompt).lower().strip()
    if not q:
        return False
    q_clean = q.strip(" .!?;:")
    if q_clean in {"no", "nope", "nah", "wrong", "incorrect", "ugh"}:
        return True
    if any(q_clean.startswith(marker + " ") for marker in _CORRECTION_INTENT_MARKERS):
        return True
    phrase_markers = (
        "i mean", "i meant", "what i meant", "what i wanted", "that's not",
        "that is not", "not what", "wrong one", "the other one", "not the",
        "not that", "instead of", "rather than", "no bro", "nah bro",
    )
    if any(marker in q_clean for marker in phrase_markers):
        return True
    words = set(re.findall(r"[a-z0-9']+", q_clean))
    return bool((words & {"not", "instead", "actually", "rather", "other", "wrong"}) and (words & {"that", "this", "one", "it", "those", "there"}))


def _strip_correction_prefix(prompt: str) -> str:
    """Return the user's corrected target without conversational pushback words."""
    q = _safe_text(prompt).lower().strip(" .!?;:\t\n")
    if not q:
        return ""
    q = re.sub(r"^(?:no+|nope|nah|wrong|incorrect|actually|instead|rather|ugh|bruh)[,\s:;-]+", "", q)
    q = re.sub(r"^(?:i\s+said|i\s+meant|i\s+mean|what\s+i\s+said\s+was|what\s+i\s+meant\s+was)\s+", "", q)
    q = re.sub(r"^(?:the|a|an)\s+", "", q)
    return q.strip()


def _dedupe_clarification_hits(rag_hits: list[dict[str, Any]], max_options: int = 3) -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    seen: set[str] = set()
    for hit in rag_hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        title = _safe_text(data.get("title") or data.get("name") or hit.get("title") or hit.get("text")).strip()
        if not title:
            continue
        key = re.sub(r"\s+", " ", title.lower())
        if key in seen:
            continue
        seen.add(key)
        options.append(hit)
        if len(options) >= max_options:
            break
    return options

def _rag_hit_relevance_tokens(hit: dict[str, Any]) -> set[str]:
    """Return subject tokens declared by a retrieved record.

    This is a generic guardrail for weak-match routing.  Retrieval can always
    return the nearest vector neighbor, but the chat UI should only treat that
    neighbor as an answer/clarification candidate when the user's real subject
    overlaps the record title, aliases, entity terms, tags, or visible text.
    """
    data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    profile = data.get("retrieval") if isinstance(data.get("retrieval"), dict) else {}
    parts: list[str] = [
        _safe_text(data.get("title") or data.get("name") or hit.get("title")),
        _safe_text(payload.get("source_title") or payload.get("title") or payload.get("result")),
        _safe_text(hit.get("text")),
    ]
    for key in ("aliases", "tags", "entities", "entity_terms", "query_terms"):
        value = data.get(key)
        if isinstance(value, (list, tuple, set)):
            parts.extend(_safe_text(v) for v in value)
        else:
            parts.append(_safe_text(value))
    for key in ("aliases", "tags", "entity_terms", "intent_terms", "query_terms"):
        value = profile.get(key)
        if isinstance(value, (list, tuple, set)):
            parts.extend(_safe_text(v) for v in value)
        else:
            parts.append(_safe_text(value))
    return {
        _singular_query_token(t)
        for t in _aggregate_query_tokens(" ".join(parts))
        if t not in _CRAFTMASTER_FUNNEL_STOP_TOKENS and len(t) >= 3
    }


def _rag_lookup_subject_tokens(prompt: str) -> set[str]:
    """Return the real user subject tokens for lookup confidence gates."""
    clean = _strip_synthetic_context(prompt) or _safe_text(prompt)
    tokens = _rag_expand_compound_query_tokens(clean, _tokenize(clean))
    filtered: set[str] = set()
    for token in tokens:
        t = _singular_query_token(token)
        if not t or len(t) < 3 or t in _CRAFTMASTER_FUNNEL_STOP_TOKENS:
            continue
        # Generic action compounds such as find_redstone are routing noise.
        # The record only needs to cover the real subject word, redstone.
        if "_" in t:
            pieces = [p for p in t.split("_") if p]
            if any(p in _CRAFTMASTER_FUNNEL_STOP_TOKENS for p in pieces):
                continue
        filtered.add(t)
    return filtered


def _rag_atomic_subject_tokens(prompt: str) -> set[str]:
    """Return subject words that every factual hit must cover."""
    atoms: set[str] = set()
    for token in _rag_lookup_subject_tokens(prompt):
        pieces = token.split("_") if "_" in token else [token]
        for piece in pieces:
            piece = _singular_query_token(piece)
            if piece and len(piece) >= 3 and piece not in _CRAFTMASTER_FUNNEL_STOP_TOKENS:
                atoms.add(piece)
    return atoms


def _rag_hit_covers_all_subject_atoms(prompt: str, hit: dict[str, Any]) -> bool:
    """Return true only if a hit covers every meaningful user subject word."""
    atoms = _rag_atomic_subject_tokens(prompt)
    if not atoms:
        return True
    hit_tokens = _rag_hit_relevance_tokens(hit)
    for atom in atoms:
        if not _rag_token_overlap({atom}, hit_tokens, fuzzy=True):
            return False
    return True


def _rag_hits_have_subject_overlap(prompt: str, rag_hits: list[dict[str, Any]], *, min_score: int = 0) -> bool:
    """Return true when at least one strong hit matches the user's subject.

    This prevents arbitrary nearest-neighbor records from becoming verified
    answers or A/B/C choices.  For example, a missing subject such as "tigers"
    must not route to an unrelated End item simply because the query shape was
    "where do I find ...".
    """
    subject_tokens = _rag_lookup_subject_tokens(prompt)
    if not subject_tokens:
        return True
    atoms = _rag_atomic_subject_tokens(prompt)
    for hit in rag_hits or []:
        try:
            score = int(hit.get("score") or 0)
        except Exception:
            score = 0
        if score < min_score:
            continue
        hit_tokens = _rag_hit_relevance_tokens(hit)
        if atoms and len(atoms) > 1:
            if _rag_hit_covers_all_subject_atoms(prompt, hit):
                return True
            continue
        if _rag_token_overlap(subject_tokens, hit_tokens, fuzzy=True):
            return True
    return False


def _rag_has_exact_registry_title_match(original_prompt: str, rag_hits: list[dict[str, Any]]) -> bool:
    """Return true when the selected pack returned the exact requested registry card.

    Registry corpora can contain many printings of the same card. Their lexical
    score is intentionally modest because the query may ask for sets, attacks,
    legality, or another field rather than repeat record text. An exact title
    match is therefore sufficient evidence inside the already-selected pack.
    This does not select, infer, or search another pack.
    """
    prompt_norm = re.sub(r"[^a-z0-9]+", " ", _safe_text(original_prompt).lower()).strip()
    if not prompt_norm:
        return False
    padded_prompt = f" {prompt_norm} "
    for hit in rag_hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        if _safe_text(data.get("domain")).lower() != "registry_card":
            continue
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        title = _safe_text(data.get("title") or payload.get("source_title") or payload.get("title"))
        title_norm = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
        if title_norm and f" {title_norm} " in padded_prompt:
            return True
    return False


def _rag_should_decline_weak_lookup(original_prompt: str, rag_hits: list[dict[str, Any]], function_filter: str = "") -> tuple[bool, str]:
    """Decide whether RAG should decline and let conversation continue.

    The check is deliberately plugin-agnostic: it uses scores plus overlap
    between the user's subject words and plugin-authored record metadata.
    """
    if not rag_hits:
        return False, ""
    if _rag_has_exact_registry_title_match(original_prompt, rag_hits):
        return False, ""
    subject_tokens = _rag_lookup_subject_tokens(original_prompt)
    if not subject_tokens:
        return False, ""
    top_score = _top_rag_score(rag_hits)
    min_score = 90 if function_filter else 120
    if top_score < min_score:
        return True, f"low_score best_score={top_score} min_score={min_score}"
    if _rag_has_unsatisfied_subject_words(original_prompt, rag_hits):
        return True, f"subject_words_not_satisfied subject={sorted(_rag_atomic_subject_tokens(original_prompt))} best_score={top_score}"
    if not _rag_hits_have_subject_overlap(original_prompt, rag_hits, min_score=min(80, min_score)):
        return True, f"no_subject_overlap subject={sorted(subject_tokens)} best_score={top_score}"
    return False, ""




def _rag_top_hit_is_safe_direct_subject(prompt: str, hit: dict[str, Any]) -> bool:
    """Return true when the first local hit is a safe direct answer.

    This is a small guard for the final routing layer.  If the pinned/top hit
    covers the user's actual subject, we should not interrupt with unrelated
    A/B/C choices.  Recipe variants remain excluded: a broad one-word prompt
    like "boat" must not silently become "Acacia Chest Boat".
    """
    if not isinstance(hit, dict):
        return False
    if not _rag_hit_covers_all_subject_atoms(prompt, hit):
        return False
    data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
    function_name = _rag_record_function_name(data, _safe_text(hit.get("file")))
    if function_name == "minecraft.recipe.craft":
        subject_atoms = _rag_atomic_subject_tokens(prompt)
        title_tokens = _hit_title_focus_tokens(hit)
        if len(subject_atoms) == 1 and title_tokens and not title_tokens.issubset(subject_atoms):
            return False
    return True


def _rag_has_unsatisfied_subject_words(prompt: str, rag_hits: list[dict[str, Any]]) -> bool:
    """Return true when every candidate drops part of the user's subject.

    The function is deliberately generic: it only compares user subject words
    to record metadata.  This blocks partial substitutions such as
    "laser sword" becoming any ordinary sword while still allowing true matches
    like "redstone" -> "Where To Find Redstone".
    """
    atoms = _rag_atomic_subject_tokens(prompt)
    if not atoms:
        return False
    return not any(_rag_hit_covers_all_subject_atoms(prompt, hit) for hit in (rag_hits or []))


def _clarification_match_signature(text: str) -> str:
    """Return a compact intent signature for near-tie suppression.

    This prevents exact phrasing like "How do I get to the End?" from asking
    the user to choose between End-related records when the top result title is
    already the same request.  It is intentionally generic: remove routing words,
    normalize morphology lightly, and compare the remaining words.
    """
    raw = _safe_text(text).lower()
    raw = re.sub(r"[^a-z0-9']+", " ", raw)
    drops = _RAG_ROUTING_GENERIC_TOKENS | {
        "minecraft", "craftmaster", "scenario", "playbook", "checklist", "guide",
        "capability", "record", "records", "local", "answer", "answers",
    }
    out: list[str] = []
    for token in re.findall(r"[a-z0-9']+", raw):
        if token in drops:
            continue
        if token.endswith("ing") and len(token) > 5:
            token = token[:-3]
        elif token.endswith("ed") and len(token) > 4:
            token = token[:-2]
        elif token.endswith("s") and len(token) > 4:
            token = token[:-1]
        if len(token) >= 2:
            out.append(token)
    return " ".join(out[:10])


def _clarification_public_label(value: str) -> str:
    """Hide internal capability/source bucket names from player-facing choices."""
    v = _safe_text(value).strip()
    if not v:
        return ""
    key = v.lower().replace("-", "_").replace(" ", "_")
    labels = {
        "capability_scenario": "scenario",
        "capability_checklist": "checklist",
        "capability_craft_recipe": "crafting recipe",
        "capability_brewing_recipe": "brewing recipe",
        "capability_glossary": "glossary",
        "curated_playbook": "playbook",
        "related_generated_record": "related data",
    }
    if key in labels:
        return labels[key]
    if key.startswith("capability_"):
        return key[len("capability_"):].replace("_", " ")
    return v.replace("_", " ")


def _variant_recipe_clarification(prompt: str, rag_hits: list[dict[str, Any]], funnel: dict[str, Any], state: dict[str, Any]) -> dict[str, Any] | None:
    """Ask for a variant when a generic recipe subject has many item variants."""
    if not (funnel.get("enabled") and funnel.get("ok")):
        return None
    if _safe_text(funnel.get("function_name")) != "minecraft.recipe.craft":
        return None
    subject = _safe_text(funnel.get("subject")).lower().strip()
    subject_tokens = _rag_distinctive_query_tokens(_rag_expand_compound_query_tokens(subject, _tokenize(subject)))
    if not subject_tokens or len(subject_tokens) > 2:
        return None
    options: list[dict[str, Any]] = []
    seen: set[str] = set()
    exact_title = False
    for hit in rag_hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        if _rag_record_function_name(data, _safe_text(hit.get("file"))) != "minecraft.recipe.craft":
            continue
        title = _safe_text(data.get("title") or hit.get("title") or data.get("name"))
        if not title:
            continue
        title_tokens = _rag_distinctive_query_tokens(_rag_expand_compound_query_tokens(title, _tokenize(title)))
        if not subject_tokens.issubset(title_tokens):
            continue
        if title_tokens == subject_tokens:
            exact_title = True
            break
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        options.append(hit)
        if len(options) >= 3:
            break
    if exact_title or len(options) < 2:
        return None
    labels = [_clarification_public_label(_safe_text((h.get("data") if isinstance(h.get("data"), dict) else {}).get("title") or h.get("title"))) for h in options]
    pending_options: dict[str, dict[str, Any]] = {}
    for idx, (label, hit) in enumerate(zip(labels, options)):
        letter = chr(65 + idx)
        option = {
            "title": label,
            "function": "minecraft.recipe.craft",
            "function_name": "minecraft.recipe.craft",
            "resolved_prompt": f"minecraft.recipe.craft: What is the crafting recipe for {label}?",
            "rewritten_prompt": f"minecraft.recipe.craft: What is the crafting recipe for {label}?",
        }
        pending_options[letter] = option
        pending_options[str(idx + 1)] = option
    pending = {"options": pending_options, "prompt": prompt, "created_at": _now_iso()}
    state["pending_clarification"] = pending
    print_log(
        f"[CinterRAG] clarification requested: recipe variant subject={subject!r} "
        f"choices={labels}"
    )
    return {
        "text": "Which one do you mean?\n" + "\n".join(f"{chr(65+i)}. {label}" for i, label in enumerate(labels)),
        "pending": pending,
        "options": labels,
    }


def _near_tie_clarification(prompt: str, rag_hits: list[dict[str, Any]], state: dict[str, Any]) -> dict[str, Any] | None:
    """Ask the user to choose when local RAG has several close meanings.

    The assistant should not confidently answer the wrong nearby Minecraft (or
    other game) topic when the top records are close.  This helper is generic:
    it compares scores/titles/categories from retrieved records and stores a
    pending option map so a later "A" / "B" / "option 2" can resolve cleanly.
    """
    options = _dedupe_clarification_hits(rag_hits, max_options=3)
    if len(options) < 2:
        return None

    scores = [int((h or {}).get("score") or 0) for h in options]
    top_score = scores[0] if scores else 0
    second_score = scores[1] if len(scores) > 1 else 0
    q = _safe_text(prompt).lower()
    correction = _looks_like_correction_intent(q)
    very_short = len(re.findall(r"[a-z0-9']+", _strip_synthetic_context(q) or q)) <= 5
    close = bool(top_score and second_score and (second_score >= int(top_score * 0.88) or (top_score - second_score) <= 35))

    # Weak matches should not be presented as choices.  When every option is a
    # low-score nearby record, the right behavior is to fall back/decline rather
    # than ask the player to choose between random local entities.
    if not correction and top_score < 120:
        return None
    relevant_options = [h for h in options if _rag_hits_have_subject_overlap(prompt, [h], min_score=0)]
    if not correction and len(relevant_options) < 2:
        print_log(
            f"[CinterRAG] clarification suppressed: low confidence/no subject overlap "
            f"prompt={prompt[:100]!r} best_score={top_score} choices="
            f"{[_safe_text(((h.get('data') if isinstance(h.get('data'), dict) else {}).get('title') or h.get('title'))) for h in options]}"
        )
        return None
    options = relevant_options
    if not correction and options and top_score >= 300 and _rag_top_hit_is_safe_direct_subject(prompt, options[0]):
        print_log(
            f"[CinterRAG] clarification suppressed: top hit covers subject "
            f"prompt={prompt[:100]!r} title={_rag_hit_title(options[0])!r} score={top_score}"
        )
        return None

    # Do not interrupt precise recipe/brewing lookups unless the user is
    # explicitly correcting or the results are genuinely tied.  Also do not
    # ask a clarification question when the best title is effectively the same
    # intent the user typed; that was causing "How do I get to the End?" to ask
    # for options even though "How To Get To The End" was already the answer.
    funnelish = _safe_text(q).split(":", 1)[0]
    exact_function = funnelish.startswith("minecraft.")
    top_data = options[0].get("data") if isinstance(options[0].get("data"), dict) else {}
    top_title = _safe_text(top_data.get("title") or top_data.get("name") or options[0].get("title"))
    query_sig = _clarification_match_signature(_strip_synthetic_context(prompt) or prompt)
    title_sig = _clarification_match_signature(top_title)
    if not correction and query_sig and title_sig:
        query_set = set(query_sig.split())
        title_set = set(title_sig.split())
        if query_sig == title_sig or (title_set and title_set.issubset(query_set)) or (query_set and query_set.issubset(title_set)):
            return None
    if not correction and exact_function and not close:
        return None
    if not correction and not close and not very_short:
        return None

    letters = "ABC"
    lines = ["I’m not sure which one you mean — pick one:"]
    pending_options: dict[str, dict[str, Any]] = {}
    for idx, hit in enumerate(options):
        letter = letters[idx]
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        title = _safe_text(data.get("title") or data.get("name") or hit.get("title") or "Local option")
        category = _safe_text(data.get("category") or data.get("domain") or data.get("function"))
        function_name = _safe_text(data.get("function") or _rag_record_function_name(data, _safe_text(hit.get("file"))))
        # Keep user-facing clarification choices as plain titles.  The
        # category/function still stays in pending_options for routing, but
        # labels such as capability_scenario or playbook should not leak into
        # the kid-facing chat bubble.
        lines.append(f"{letter}. {title}")
        resolved_bits = []
        if function_name:
            resolved_bits.append(function_name + ":")
        resolved_bits.append(title)
        pending_options[letter] = {
            "title": title,
            "category": category,
            "function": function_name,
            "resolved_prompt": " ".join(resolved_bits),
        }
        pending_options[str(idx + 1)] = pending_options[letter]

    return {
        "text": "\n".join(lines),
        "pending": {
            "kind": "rag_near_tie",
            "prompt": _safe_text(prompt),
            "options": pending_options,
            "default_prompt": pending_options.get("A", {}).get("resolved_prompt", ""),
        },
    }


def _looks_like_followup(prompt: str, state: dict[str, Any]) -> bool:
    """Return true only for elliptical prompts that need prior topic state.

    This must be stricter than retrieval.  The active topic may be "Guardian
    combat" even after a vague follow-up such as "What should I bring?".
    A later complete question like "How do I get to the Nether?" is a topic
    change and must route on its own, not inherit the immediately previous text.
    """
    if not state:
        return False
    q = _safe_text(prompt).lower().strip()
    if not q:
        return False
    q_clean = q.strip(" .!?;:")
    tokens = _tokenize(q_clean)
    raw_words = re.findall(r"[a-z0-9']+", q_clean)
    if not raw_words:
        return False

    # Do not let ordinary social turns reuse the previous Minecraft topic.
    # The CraftMaster function funnel will fail these closed instead of
    # answering from stale context.
    if _is_generic_chat_prompt(q_clean):
        return False

    # A conversational/failed lookup turn still records the last user prompt for
    # history, but it must not become a routing anchor.  This prevents a tiny
    # follow-up such as "why" after a joke from becoming a CraftMaster capability
    # lookup just because the previous prompt was "tell me a joke".
    if not bool(state.get("last_answer_grounded")) and not any(
        _safe_text(state.get(k)) for k in ("active_title", "active_topic", "active_function", "active_capability")
    ) and not isinstance(state.get("pending_clarification"), dict):
        return False

    if _looks_like_correction_intent(q_clean):
        return True

    pending = state.get("pending_clarification") if isinstance(state.get("pending_clarification"), dict) else {}
    has_pending_options = bool((pending.get("options") if isinstance(pending, dict) else {}) or pending.get("default_prompt"))
    if has_pending_options and (q_clean in _CLARIFICATION_AFFIRMATIVE or q_clean in _CLARIFICATION_NEGATIVE):
        return True
    if has_pending_options and _CLARIFICATION_OPTION_RE.match(q_clean):
        return True

    pronouns = {"it", "that", "this", "they", "them", "those", "one", "ones", "there", "he", "she"}
    has_context_pronoun = bool(set(raw_words) & pronouns)

    # Complete WH questions with their own object should start a new topic.
    # Do not use token count here: _tokenize removes stop words, so
    # "How do I get to the Nether?" can look like only three tokens.  A pronoun
    # inside the same complete ask ("what are all the X and where do I find
    # them") usually refers to that ask's own noun phrase, not stale state.
    if any(q_clean.startswith(starter) for starter in _STANDALONE_QUESTION_STARTERS):
        content_tokens = tokens - pronouns - {
            "what", "where", "when", "why", "who", "which", "how", "do", "does",
            "did", "can", "could", "should", "would", "will", "are", "is", "was",
            "were", "i", "me", "my", "you", "your", "the", "a", "an", "and",
            "or", "to", "for", "of", "in", "on", "with", "all", "every", "find",
            "get", "make", "use", "need",
        }
        if has_context_pronoun and len(content_tokens) <= 1:
            return True
        if len(raw_words) >= 4:
            return False

    # Numeric, timing, and comparison questions are full standalone asks even
    # when a stale active topic exists.  Without this guard, a prior
    # clarification such as "Two-Player Survival Roles" can poison unrelated
    # questions like "How long does it take to travel 1000 blocks?".
    if len(raw_words) >= 4 and (
        q_clean.startswith(("how long", "how many", "how much", "what is faster", "what's faster", "which is faster", "which one is faster"))
        or " faster " in f" {q_clean} "
        or " vs " in f" {q_clean} "
        or " versus " in f" {q_clean} "
        or re.search(r"\b[0-9]+\b", q_clean)
    ):
        return False

    if any(q_clean.startswith(phrase) for phrase in _FOLLOWUP_CONTEXT_PHRASES):
        return True

    # A complete list/table ask can contain an internal pronoun that refers to the
    # noun in the same sentence: "list all wolves and where to find them".  Do
    # not attach stale prior context just because "them" appears.
    explicit_list_topic = bool(re.search(r"\b(?:all|every|list|types?|kinds?)\b", q_clean))
    explicit_topic_tokens = tokens - pronouns - {
        "all", "every", "list", "type", "types", "kind", "kinds", "where",
        "find", "get", "make", "show", "give", "table", "of", "the", "a",
        "an", "and", "to", "for", "do", "does", "can", "i", "we", "you",
    }
    if has_context_pronoun and explicit_list_topic and explicit_topic_tokens:
        return False

    if has_context_pronoun and len(raw_words) <= 10:
        return True

    # Yes/no continuations often omit the active entity: "can I use milk?",
    # "should I bring a bow?".  Treat only short versions as contextual; longer
    # forms usually carry enough noun intent to stand alone.
    if any(q_clean.startswith(starter) for starter in _CONTEXT_DEPENDENT_STARTERS) and len(raw_words) <= 7:
        return True

    # Tiny fragments like "milk?" or "the second one" need context.
    # Fragments with a standalone WH/action shape were already handled above.
    if len(raw_words) <= 3:
        return True

    return False


def _resolve_pending_clarification_choice(prompt: str, state: dict[str, Any]) -> dict[str, Any]:
    """Return a pending clarification selection with routing metadata.

    A user picking "A"/"B"/"C" has already disambiguated the target.  Preserve
    the selected function/title so the CraftMaster funnel can trust that choice
    instead of asking the same question again or failing on a close tie.
    """
    pending = state.get("pending_clarification") if isinstance(state.get("pending_clarification"), dict) else {}
    if not pending:
        return {}
    q = _safe_text(prompt).lower().strip().strip(".!?")
    raw_options = pending.get("options")
    options = raw_options if isinstance(raw_options, dict) else {}
    # Older builds briefly stored variant clarification choices as a list, while
    # the resolver expects A/B/C keys.  Convert that shape defensively so saved
    # in-progress cards do not fall through into stale active-topic routing.
    if not options and isinstance(raw_options, list):
        options = {}
        for idx, value in enumerate(raw_options[:3]):
            letter = chr(65 + idx)
            options[letter] = value
            options[str(idx + 1)] = value
    selected_key = ""
    selected_value: Any = None
    if q in _CLARIFICATION_AFFIRMATIVE:
        selected_key = "A"
        selected_value = options.get("A") or pending.get("affirmative_prompt") or pending.get("default_prompt")
    elif q in _CLARIFICATION_NEGATIVE:
        selected_key = "negative"
        selected_value = pending.get("negative_prompt") or pending.get("fallback_prompt")
    else:
        match = _CLARIFICATION_OPTION_RE.match(q)
        if match:
            selected_key = match.group(1).upper()
            selected_value = options.get(selected_key) or options.get(selected_key.lower())
    if not selected_value:
        return {}
    if isinstance(selected_value, dict):
        resolved = _safe_text(selected_value.get("resolved_prompt") or selected_value.get("prompt") or selected_value.get("question"))
        return {
            "selected_key": selected_key,
            "resolved_prompt": resolved,
            "function_name": _safe_text(selected_value.get("function") or selected_value.get("function_name")),
            "title": _safe_text(selected_value.get("title")),
            "category": _safe_text(selected_value.get("category")),
        }
    return {"selected_key": selected_key, "resolved_prompt": _safe_text(selected_value)}


def _resolve_pending_clarification(prompt: str, state: dict[str, Any]) -> str:
    return _safe_text(_resolve_pending_clarification_choice(prompt, state).get("resolved_prompt"))


def _resolve_prompt_with_context(prompt: str, messages: list[dict[str, Any]], conv: dict[str, Any], cfg: ConvType) -> tuple[str, dict[str, Any]]:
    """Return the prompt Cinter should route/retrieve against plus diagnostics."""
    normalized = _normalize_prompt_text(prompt)
    state = _conversation_state(conv)
    # Assistant/meta and generic chat turns must not consume pending RAG choices
    # or inherit the active Minecraft topic.  A stale clarification state should
    # never turn "what time is it?" into "Two-Player Survival Roles".
    if _conversation_intent_kind(normalized, cfg) or _looks_like_conversation_control_prompt(normalized):
        return normalized, {
            "original_prompt": prompt,
            "normalized_prompt": normalized,
            "resolved_prompt": normalized,
            "resolution_reason": "conversation_control",
            "was_resolved": False,
        }
    pending_choice = _resolve_pending_clarification_choice(normalized, state)
    resolved = _safe_text(pending_choice.get("resolved_prompt"))
    reason = "pending_clarification" if resolved else ""
    if not resolved and _looks_like_correction_intent(normalized):
        active_title = _safe_text(state.get("active_title") or state.get("active_topic"))
        active_function = _safe_text(state.get("active_function") or state.get("active_capability"))
        target_text = _strip_correction_prefix(normalized)
        target_tokens = _tokenize(target_text) - {"said", "say", "mean", "meant", "no", "nope", "nah", "actually", "instead"}
        active_tokens = _tokenize(active_title)
        if active_title and active_function and target_tokens and target_tokens.issubset(active_tokens):
            resolved = f"{active_function}: {active_title}"
            reason = "correction_previous_target"
            pending_choice = {
                "selected_key": "correction",
                "resolved_prompt": resolved,
                "function_name": active_function,
                "title": active_title,
                "category": _safe_text(state.get("active_intent")),
            }
        else:
            ctx = _state_active_context_text(state)
            if ctx:
                resolved = f"{normalized} Correction/clarification of previous answer: {ctx}. Prefer the user's new target terms and do not repeat a rejected nearby topic unless requested."
                reason = "correction_intent"
    if not resolved and _looks_like_followup(normalized, state):
        ctx = _state_active_context_text(state)
        if ctx:
            resolved = f"{normalized} Context: {ctx}."
            reason = "active_state"
    if not resolved:
        # Last same-mode user turn is a weak fallback for older saved cards that
        # have history but no state yet.  Do not use assistant prose here; it can
        # be verbose and less reliable than the user's prior topic.
        previous_user = ""
        for msg in reversed(messages or []):
            if not _message_matches_current_conv(msg, cfg):
                continue
            if _safe_text(msg.get("role")).lower() != "user":
                continue
            text = _normalize_prompt_text(msg.get("text") or msg.get("html"))
            if text and text.lower() != normalized.lower():
                previous_user = text
                break
        if previous_user:
            # Older saved conversations may have useful history but no compact
            # active-state block.  Only use the previous user turn for prompts
            # that clearly point backward with a pronoun/correction shape.
            # Tiny contextless chatter such as "why", "lol", or "yikes"
            # must stay blue conversation and must not inherit a stale joke or
            # weak lookup as a Minecraft RAG target.
            raw_words = re.findall(r"[a-z0-9']+", normalized.lower())
            pronouns = {"it", "that", "this", "they", "them", "those", "one", "ones", "there", "he", "she"}
            has_context_pronoun = bool(set(raw_words) & pronouns)
            can_use_previous_user = (
                has_context_pronoun
                or _looks_like_correction_intent(normalized)
                or any(normalized.lower().strip().startswith(phrase) for phrase in _FOLLOWUP_CONTEXT_PHRASES)
            )
            if can_use_previous_user and _looks_like_followup(normalized, {"last_user_prompt": previous_user, "active_title": previous_user, "last_answer_grounded": True}):
                resolved = f"{normalized} Context: previous question={previous_user}."
                reason = "previous_user_message"
    final_prompt = resolved or normalized
    diagnostics = {
        "original_prompt": prompt,
        "normalized_prompt": normalized,
        "resolved_prompt": final_prompt,
        "resolution_reason": reason,
        "was_resolved": bool(reason),
    }
    if reason in {"pending_clarification", "correction_previous_target"} and isinstance(pending_choice, dict):
        diagnostics["pending_choice"] = pending_choice
        diagnostics["resolved_function_name"] = _safe_text(pending_choice.get("function_name"))
        diagnostics["resolved_title"] = _safe_text(pending_choice.get("title"))
        diagnostics["resolved_choice_key"] = _safe_text(pending_choice.get("selected_key"))
    return final_prompt, diagnostics


def _infer_intent_from_prompt(prompt: str, rag_hits: list[dict[str, Any]]) -> str:
    tokens = _rag_expand_compound_query_tokens(prompt, _tokenize(prompt))
    if _rag_query_wants_recipe(prompt, tokens):
        return "recipe"
    if tokens & {"kill", "killing", "fight", "fighting", "defeat", "combat", "perch"}:
        return "combat"
    if tokens & {"tame", "breed"}:
        return "animal"
    if tokens & {"grow", "farm"}:
        return "farming"
    if tokens & {"brew", "potion"}:
        return "brewing"
    if tokens & {"where", "find", "located", "location"}:
        return "where_to_find"
    if tokens & {"checklist", "prepare", "preparation", "bring"}:
        return "checklist"
    for hit in rag_hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        cat = _safe_text(data.get("category") or data.get("domain") or data.get("format")).lower()
        if cat:
            return cat[:64]
    return ""


def _update_conversation_context_state(conv: dict[str, Any], cfg: ConvType, original_prompt: str, resolved_prompt: str, rag_hits: list[dict[str, Any]], response: str, *, grounded: bool) -> None:
    """Persist compact same-mode state for deterministic follow-up routing."""
    state = _conversation_state(conv)
    state["conv_type"] = cfg.conv_type
    state["updated_at"] = _now_iso()
    state["last_user_prompt"] = _safe_text(original_prompt)
    state["last_resolved_prompt"] = _safe_text(resolved_prompt)
    state["last_answer_grounded"] = bool(grounded)
    state.pop("pending_clarification", None)
    if not grounded:
        # Weak retrievals are useful evidence for deciding not to answer, but
        # they are not conversation context.  Never let a skipped low-evidence
        # hit such as a random banner pattern become the subject of the next
        # turn.
        state.pop("active_title", None)
        state.pop("active_topic", None)
        state.pop("active_record_file", None)
        state.pop("active_record_line", None)
        state.pop("active_pack_id", None)
        state.pop("active_capability", None)
        state.pop("active_function", None)
        state.pop("active_intent", None)
        return
    if rag_hits:
        top = rag_hits[0]
        data = top.get("data") if isinstance(top.get("data"), dict) else {}
        title = _safe_text(data.get("title") or data.get("name") or top.get("title"))
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        category = _safe_text(data.get("category") or data.get("domain") or data.get("format") or payload.get("source_category"))
        function_name = _rag_record_function_name(data, _safe_text(top.get("file")))
        state["active_title"] = title or _safe_text(payload.get("source_title"))
        state["active_record_file"] = _safe_text(top.get("file"))
        state["active_record_line"] = top.get("line") or 0
        state["active_pack_id"] = _safe_text(top.get("pack_id"))
        state["active_capability"] = function_name or category
        state["active_function"] = function_name
        state["active_intent"] = function_name or _infer_intent_from_prompt(resolved_prompt, rag_hits)
        # Keep a short topic alias for logs/UI.  The title remains authoritative.
        state["active_topic"] = state.get("active_title") or _safe_text(payload.get("entity_id") or payload.get("topic_id") or payload.get("scenario_id"))
    elif grounded:
        state["active_intent"] = _infer_intent_from_prompt(resolved_prompt, rag_hits)
    else:
        # Do not let an ungrounded/conversational answer become the new topic
        # anchor.  Clear all active routing fields, not just the visible title,
        # so a clock/scope/meta answer cannot make the next real question inherit
        # a stale Minecraft function or intent.
        state.pop("active_title", None)
        state.pop("active_topic", None)
        state.pop("active_record_file", None)
        state.pop("active_record_line", None)
        state.pop("active_pack_id", None)
        state.pop("active_capability", None)
        state.pop("active_function", None)
        state.pop("active_intent", None)

def _message_matches_current_conv(msg: dict[str, Any], cfg: ConvType) -> bool:
    """Return true when a saved message is explicitly tagged for this CONV mode.

    Older browser/session messages did not carry a CONV type, and mixed-mode
    testing can leave Magic, Pokémon, Yu-Gi-Oh!, and Cinter turns in the same
    client-side transcript.  Those untagged turns are useful for the visible UI
    but they are unsafe prompt context for small local models, so the RAG prompt
    only treats explicitly tagged same-mode messages as lower-priority history.
    """
    tag = _safe_text(msg.get("conv_type") or msg.get("conversation_type")).upper()
    return bool(tag and tag == cfg.conv_type)


def _clean_model_response(text: str) -> str:
    """Trim common local-LLM transcript/thinking/source spillover from Cinter answers."""
    text = _safe_text(text)
    if not text:
        return text
    text = re.sub(r"(?is)<think>.*?</think>", "", text).strip()
    # If a reasoning-tuned local model starts an unclosed scratchpad, do not
    # salvage planning prose as the visible answer.  Returning empty here lets
    # callers retry or use their safe fallback path.
    if re.match(r"(?is)^\s*<think>", text):
        return ""
    text = re.sub(r"(?is)^assistant\s*:\s*", "", text).strip()
    # Some small instruct models continue the chat transcript after answering.
    # Keep the first assistant answer and drop synthetic user/assistant turns.
    text = re.split(r"(?im)^\s*(?:user|assistant|system)\s*:\s*", text, maxsplit=1)[0].strip()
    # RAG source labels are useful in server logs but should never become the
    # visible assistant answer.  Remove bracketed labels if a small model copied
    # one from the local-context block.
    text = re.sub(r"(?is)^\s*\[[^\]\n]+\]\s*", "", text).strip()
    text = re.sub(r"(?is)^\s*source\s*\d+\s*:\s*", "", text).strip()
    return text


_RAG_GROUNDING_STOPWORDS = {
    "about", "after", "also", "among", "answer", "around", "because", "before", "being",
    "cards", "card", "deck", "decks", "does", "from", "game", "high", "into", "known",
    "local", "many", "more", "most", "opponent", "players", "role", "specific", "stage",
    "than", "that", "their", "them", "this", "turn", "used", "using", "what", "when",
    "with", "within", "your",
}


def _rag_keywords(text: str) -> set[str]:
    """Return distinctive words for checking whether an answer used RAG content."""
    words = set()
    for word in re.findall(r"[A-Za-z][A-Za-z0-9&+'-]*", _safe_text(text).lower()):
        word = word.strip("'-.+")
        if len(word) < 4 or word in _RAG_GROUNDING_STOPWORDS:
            continue
        words.add(word)
    return words



def _answer_category_header(category: str, detail: str = "") -> str:
    """Return a friendly visible category label for Cinter answers."""
    category = _safe_text(category)
    detail = _safe_text(detail)
    if detail:
        return f"**Answer status: {category}.** {detail}".strip()
    return f"**Answer status: {category}.**"


def _with_answer_category(body: str, category: str, detail: str = "") -> str:
    """Return visible answer text without repeated trust/status prose.

    The stream metadata now carries answer_kind/answer_label for the UI badge:
    Blue=Cinter conversation, Green=Verified memory-bank data, Yellow=Clarify.  That
    keeps the answer itself from repeating canned lead-ins on every turn.
    """
    body = _safe_text(body)
    if body.startswith("**Answer status:"):
        return re.sub(r"^\*\*Answer status:[^*]+\*\*\s*", "", body, flags=re.I).strip()
    return body.strip()



_DEFAULT_PERSONALITY_CONFIG: dict[str, Any] = {
    "version": 1,
    "default_personality": "playful_light",
    "kid_safe_required": True,
    "max_flavor_sentences": 1,
    "personalities": {
        "off": {
            "label": "No Flavor",
            "enabled": False,
            "kid_safe": True,
            "description": "Facts only. No added flavor line.",
            "lines": {},
        },
        "plain": {
            "label": "Helpful",
            "enabled": True,
            "kid_safe": True,
            "description": "Clear and friendly with minimal extra voice.",
            "lines": {
                "clarification": ["I’m not sure which one you mean — pick one:"],
                "correction": ["Got it — let’s aim at the right target."],
                "generic": ["Here you go:"],
            },
        },
        "playful_light": {
            "label": "Playful Light",
            "enabled": True,
            "kid_safe": True,
            "description": "A short, family-safe Minecraft-flavored line before the facts.",
            "lines": {
                "clarification": ["I’m not sure which one you mean — pick one:"],
                "correction": ["Got it — let’s aim at the right target."],
                "end": ["I found the path:"],
                "brewing": ["I found the potion notes:"],
                "crafting": ["I found the recipe:"],
                "generic": ["Here you go:"],
            },
        },
        "adventure_guide": {
            "label": "Adventure Guide",
            "enabled": True,
            "kid_safe": True,
            "description": "Upbeat quest-guide voice, still concise and factual.",
            "lines": {
                "clarification": ["Quest log has a fork in the path — choose the route you meant."],
                "correction": ["Quest updated — we’ll follow the new marker."],
                "end": ["Quest marker set: stronghold, portal room, then the big purple doorway."],
                "brewing": ["Alchemist hat on — let’s brew this safely and correctly."],
                "crafting": ["Workbench ready — recipe time."],
                "generic": ["Quest log updated with the local facts."],
            },
        },
        "coach": {
            "label": "Friendly Coach",
            "enabled": True,
            "kid_safe": True,
            "description": "Encouraging, direct, and good for younger players.",
            "lines": {
                "clarification": ["Good question — there are a few nearby answers, so let’s choose the exact one."],
                "correction": ["Thanks for clarifying — we’ll fix the target and keep going."],
                "end": ["You’ve got this — the End is a sequence, not a mystery."],
                "brewing": ["Nice — potions are just recipes with bubbles."],
                "crafting": ["Great, let’s turn ingredients into progress."],
                "generic": ["Here’s the practical path."],
            },
        },
    },
}

_PERSONALITY_CACHE: dict[str, Any] | None = None


def _personality_config_candidates() -> list[Path]:
    """Return optional JSON config locations for orthogonal answer style.

    Personalities are intentionally separate from RAG content. A pack answers
    from its data; the personality only controls short, kid-safe framing lines.
    """
    candidates: list[Path] = []
    env_path = os.environ.get("CINTER_PERSONALITIES_JSON")
    if env_path:
        candidates.append(Path(env_path).expanduser())
    try:
        app_root = Path(cinterforgeAppRootPath()).resolve()
        install_root = Path(cinterforgeInstallStorageRootPath()).resolve()
        checkout_root = app_root.parent if app_root.name.lower() == "builds" else app_root
        candidates.extend([
            # Single source-of-truth personality menu. Hugo consumes
            # CinterForgeWebApp/data/cinter_personalities.json into the Cinter
            # page. In Debug, cinterforgeAppRootPath() points at Builds, so check
            # both the checkout source path and the staged web path before
            # falling back to older packaged locations.
            checkout_root / "CinterForgeWebApp" / "data" / "cinter_personalities.json",
            checkout_root / "CinterForgeWebApp" / "static" / "Code" / "Workspaces" / "Cinter" / "cinter_personalities.json",
            app_root / "websites" / "dev" / "Code" / "Workspaces" / "Cinter" / "cinter_personalities.json",
            app_root / "websites" / "production" / "Code" / "Workspaces" / "Cinter" / "cinter_personalities.json",
            app_root / "websites" / "prod" / "Code" / "Workspaces" / "Cinter" / "cinter_personalities.json",
            app_root / "data" / "cinter_personalities.json",
            install_root / "Templates" / "cinter_personalities.json",
            install_root / "cinter_personalities.json",
            app_root / "Code" / "Workspaces" / "Cinter" / "cinter_personalities.json",
        ])
    except Exception:
        pass
    seen: set[str] = set()
    unique: list[Path] = []
    for path in candidates:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def _merge_personality_config(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = json.loads(json.dumps(base))
    for key, value in override.items():
        if key == "personalities" and isinstance(value, dict):
            merged.setdefault("personalities", {})
            for pid, pdata in value.items():
                if not isinstance(pdata, dict):
                    continue
                current = merged["personalities"].setdefault(str(pid), {})
                if isinstance(current, dict):
                    current.update(pdata)
                else:
                    merged["personalities"][str(pid)] = pdata
        else:
            merged[key] = value
    return merged


def _load_personality_config() -> dict[str, Any]:
    global _PERSONALITY_CACHE
    if isinstance(_PERSONALITY_CACHE, dict):
        return _PERSONALITY_CACHE
    config = json.loads(json.dumps(_DEFAULT_PERSONALITY_CONFIG))
    for path in _personality_config_candidates():
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                config = _merge_personality_config(config, data)
                print_log(f"[CinterPersonality] loaded config: {path}")
                break
        except Exception as exc:
            print_log(f"[CinterPersonality] config load failed path={path}: {exc!r}")
    _PERSONALITY_CACHE = config
    return config


def _personality_for_id(personality_id: str) -> tuple[str, dict[str, Any]]:
    config = _load_personality_config()
    personalities = config.get("personalities") if isinstance(config.get("personalities"), dict) else {}
    pid = _safe_text(personality_id) or _safe_text(config.get("default_personality"), "playful_light")
    if pid not in personalities:
        print_log(f"[CinterPersonality] unknown personality={pid!r}; using default")
        pid = _safe_text(config.get("default_personality"), "playful_light")
    if pid not in personalities:
        pid = "playful_light"
    persona = personalities.get(pid)
    return pid, persona if isinstance(persona, dict) else {}


def _select_personality_id(form: dict[str, str], conv: dict[str, Any], cfg: ConvType) -> str:
    """Resolve and persist the user-selected answer style.

    This is orthogonal to content: it does not affect RAG filtering, ranking, or
    facts. It only influences the final one-line, kid-safe flavor wrapper.
    """
    brain = conv.setdefault("brain", {})
    requested = _safe_text(form.get("personality_id") or form.get("personality") or brain.get("personality_id") or conv.get("personality_id"))
    if not requested:
        requested = "playful_light" if cfg.conv_type == "CONV-CRFT" else "plain"
    pid, persona = _personality_for_id(requested)
    if bool(_load_personality_config().get("kid_safe_required", True)) and persona.get("kid_safe") is False:
        print_log(f"[CinterPersonality] rejected non-kid-safe personality={pid!r}; using plain")
        pid = "plain"
    brain["personality_id"] = pid
    conv["personality_id"] = pid
    return pid


def _personality_line(personality_id: str, category: str, *, recent: list[str] | None = None) -> str:
    _pid, persona = _personality_for_id(personality_id)
    if not persona.get("enabled", True):
        return ""
    if persona.get("kid_safe") is False:
        return ""
    lines = persona.get("lines") if isinstance(persona.get("lines"), dict) else {}
    values = lines.get(category) or lines.get("generic") or []
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list) or not values:
        return ""
    recent_norm = {_normalize_commentary_for_compare(v) for v in (recent or [])}
    candidates = [_kid_safe_filter(_safe_text(v)) for v in values if _safe_text(v)]
    candidates = [v for v in candidates if v and _normalize_commentary_for_compare(v) not in recent_norm]
    if not candidates:
        candidates = [_kid_safe_filter(_safe_text(v)) for v in values if _safe_text(v)]
    if not candidates:
        return ""
    return random.choice(candidates)


def _normalize_commentary_for_compare(text: str) -> str:
    """Normalize a commentary line so repetition checks catch tiny variants."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", _safe_text(text).lower())).strip()


def _clamp_float(value: Any, default: float, min_value: float = 0.0, max_value: float = 1.0) -> float:
    try:
        result = float(value)
    except Exception:
        result = default
    return max(min_value, min(max_value, result))


def _weighted_commentary_mode(modes: dict[str, Any]) -> str:
    """Pick one commentary mode from personality JSON weights."""
    if not isinstance(modes, dict) or not modes:
        return "none"
    weighted: list[tuple[str, float]] = []
    total = 0.0
    for key, value in modes.items():
        weight = _clamp_float(value, 0.0, 0.0, 100.0)
        if weight <= 0:
            continue
        weighted.append((_safe_text(key), weight))
        total += weight
    if not weighted or total <= 0:
        return "none"
    roll = random.random() * total
    upto = 0.0
    for key, weight in weighted:
        upto += weight
        if roll <= upto:
            return key or "none"
    return weighted[-1][0] or "none"


def _conversation_recent_commentary(conv: dict[str, Any] | None, limit: int = 8) -> list[str]:
    if not isinstance(conv, dict):
        return []
    max_rows = max(1, limit)
    brain = conv.get("brain") if isinstance(conv.get("brain"), dict) else {}
    rows = [_safe_text(v) for v in (brain.get("recent_commentary") if isinstance(brain.get("recent_commentary"), list) else []) if _safe_text(v)]

    # Include recent assistant openings so reloads/older cards still suppress
    # repeated flavor lines. Only short first paragraphs are compared; full
    # factual answers should not block unrelated future answers.
    conversation = conv.get("conversation") if isinstance(conv.get("conversation"), dict) else {}
    messages = conversation.get("messages") if isinstance(conversation.get("messages"), list) else []
    for msg in messages[-max_rows * 2:]:
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        text = _safe_text(msg.get("text"))
        if not text:
            continue
        first = _safe_text(re.split(r"\n\s*\n", text, maxsplit=1)[0])
        if first and len(first) <= 180:
            rows.append(first)
    return rows[-max_rows:]


def _remember_commentary(conv: dict[str, Any] | None, line: str, limit: int) -> None:
    line = _safe_text(line)
    if not isinstance(conv, dict) or not line:
        return
    brain = conv.setdefault("brain", {})
    rows = brain.get("recent_commentary") if isinstance(brain.get("recent_commentary"), list) else []
    rows.append(line)
    brain["recent_commentary"] = rows[-max(1, limit):]


def _rag_hit_title(hit: dict[str, Any]) -> str:
    data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
    return _safe_text(data.get("title") or data.get("name") or hit.get("title"))


def _rag_title_key(title: str) -> str:
    """Normalize record titles for exact choice pinning."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", _safe_text(title).lower())).strip()


def _find_locked_preliminary_hit(preliminary_hits: list[dict[str, Any]], function_name: str, title: str) -> dict[str, Any] | None:
    """Return the first preliminary hit that exactly matches a locked route.

    The first retrieval pass is the evidence that selected the route.  When the
    second pass is broader or the vector score drifts, pin the selected local
    title instead of allowing a nearby table/checklist to steal the answer.
    """
    function_name = _safe_text(function_name)
    title_key = _rag_title_key(title)
    if not function_name or not title_key:
        return None
    for hit in preliminary_hits or []:
        if not isinstance(hit, dict):
            continue
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        hit_function = _rag_record_function_name(data, _safe_text(hit.get("file")))
        if hit_function != function_name:
            continue
        if _rag_title_key(_rag_hit_title(hit)) == title_key:
            return hit
    return None


def _pin_locked_preliminary_hit(rag_hits: list[dict[str, Any]], preliminary_hits: list[dict[str, Any]], funnel: dict[str, Any]) -> list[dict[str, Any]]:
    """Put a locked first-pass choice back on top of second-pass results."""
    route_reason = _safe_text(funnel.get("route_reason"))
    if route_reason not in {
        "subject_matched_preliminary_evidence",
        "direct_table_evidence",
        "variant_location_table_evidence",
        "pending_clarification_choice",
        "correction_previous_target",
    }:
        return rag_hits
    function_name = _safe_text(funnel.get("function_name"))
    title = _safe_text(funnel.get("subject"))
    locked = _find_locked_preliminary_hit(preliminary_hits, function_name, title)
    if not locked:
        return rag_hits
    locked_key = (_safe_text(function_name), _rag_title_key(_rag_hit_title(locked)))
    pinned = [locked]
    for hit in rag_hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        hit_key = (_rag_record_function_name(data, _safe_text(hit.get("file"))), _rag_title_key(_rag_hit_title(hit)))
        if hit_key == locked_key:
            continue
        pinned.append(hit)
    print_log(
        f"[CinterRAG] pinned locked first-pass hit "
        f"function={function_name} title={_rag_hit_title(locked)!r} reason={route_reason}"
    )
    return pinned


def _rag_topic_from_hits(prompt: str, rag_hits: list[dict[str, Any]]) -> str:
    for hit in rag_hits or []:
        title = _rag_hit_title(hit)
        if title:
            return title
    q = _strip_synthetic_context(prompt) or prompt
    words = re.findall(r"[a-zA-Z0-9_'-]+", q)
    return " ".join(words[:7]) or "this question"


def _rag_short_fact(rag_hits: list[dict[str, Any]], topic: str) -> str:
    """Return a short sentence drawn only from retrieved local text."""
    topic_l = _safe_text(topic).lower()
    for hit in rag_hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        text = _safe_text(data.get("text") or hit.get("text"))
        if not text:
            continue
        sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
        for sentence in sentences:
            sentence = _safe_text(sentence)
            if len(sentence) < 16 or len(sentence) > 180:
                continue
            if topic_l and any(part in sentence.lower() for part in topic_l.split()[:4]):
                return sentence.rstrip(" .!?;") + "."
        for sentence in sentences:
            sentence = _safe_text(sentence)
            if 16 <= len(sentence) <= 180:
                return sentence.rstrip(" .!?;") + "."
    return ""


def _format_commentary_template(template: str, *, topic: str, fact: str, mode: str, strength: float) -> str:
    try:
        return _safe_text(template).format(topic=topic, fact=fact, mode=mode, strength=f"{strength:.2f}")
    except Exception:
        return _safe_text(template)


def _commentary_ip_safe(line: str, commentary: dict[str, Any]) -> bool:
    """Block known/catchphrase-like examples from personality output."""
    line_norm = _normalize_commentary_for_compare(line)
    if not line_norm:
        return False
    ip_safety = commentary.get("ip_safety") if isinstance(commentary.get("ip_safety"), dict) else {}
    forbidden = ip_safety.get("forbidden_phrases") if isinstance(ip_safety.get("forbidden_phrases"), list) else []
    builtins = [
        "you dont know jack", "you don't know jack", "jackbox", "cookie masterson",
        "jack attack", "disordat", "gibberish question", "rick and morty", "borderlands",
        "minecraft has entered the chat", "hold my beer", "that's a fact jack",
    ]
    for phrase in list(forbidden) + builtins:
        phrase_norm = _normalize_commentary_for_compare(str(phrase))
        if phrase_norm and phrase_norm in line_norm:
            return False
    return True


_COMMENTARY_META_RE = re.compile(
    r"\b(?:the user|user wants|user asked|let'?s see|let us see|let'?s tackle|okay,? let|i need to|i should|prompt asks|the prompt|kid[- ]?safe|kid[- ]?friendly|personality|return only|max(?:imum)? words|attempt:|first,? think|classic minecraft joke|here(?:'|’)?s the answer|here is the answer|how about|wait,? maybe|maybe a joke|a joke about|joke about|sound funny|punchline|maybe|let me|could say|would be|try this|for example)\b",
    re.I,
)
_JOKE_SETUP_RE = re.compile(
    r"\b(?:why did|why do|why was|why were|what do you call|what did|how does|how do)\b",
    re.I,
)
_JOKE_REQUEST_RE = re.compile(r"\b(?:joke|jokes|funny|laugh|silly|goofy|humou?r)\b", re.I)
_JOKE_RESPONSE_SIGNAL_RE = re.compile(
    r"[?].{2,}|\b(?:because|so|but|when|then|always|never)\b|[!].*\b(?:boom|ha|oops|whoa|surprise)\b",
    re.I,
)


def _is_joke_request(prompt: str) -> bool:
    """Return true when the user asked for a joke-style response."""
    return bool(_JOKE_REQUEST_RE.search(_safe_text(prompt)))


def _looks_like_complete_sentence(text: str) -> bool:
    """Reject obvious fragments from small local models.

    This deliberately avoids domain-specific words.  It checks only visible text
    shape so the same validator works for every CONV card/personality.
    """
    q = _safe_text(text).strip()
    if not q or not re.search(r"[.!?]$", q):
        return False
    if q.endswith(("…", "...", ":", "-", "—", ",", ";")):
        return False
    words = re.findall(r"[A-Za-z0-9']+", q)
    if len(words) < 3:
        return False
    # A dangling determiner/preposition/conjunction is almost always a chopped
    # generation, even if the runtime happened to include punctuation.
    if words[-1].lower() in {
        "a", "an", "the", "to", "for", "with", "without", "into", "onto", "from",
        "of", "in", "on", "at", "by", "and", "or", "but", "because", "than",
        "your", "my", "his", "her", "their", "our", "another",
    }:
        return False
    return True


def _strip_reasoning_artifacts(text: str) -> str:
    """Remove local-LLM reasoning/control tokens from a visible chat line.

    Some reasoning GGUFs emit ``<think>`` text even for tiny joke prompts.  We
    never show that private/model-control text.  If a reasoning block is not
    closed, keep only text after an explicit final-answer marker; otherwise
    return empty so the caller retries instead of leaking the scratchpad.
    """
    out = _safe_text(text)
    if not out:
        return ""
    out = re.sub(r"(?is)<\|(?:im_start|im_end)\|>", " ", out)
    out = re.sub(r"(?im)^\s*(?:assistant|system|user)\s*:\s*", "", out)
    out = re.sub(r"(?is)<think>.*?</think>", " ", out)
    if re.search(r"(?i)<think>", out):
        marker_match = list(re.finditer(r"(?i)\b(?:final answer|final|answer|joke|reply)\s*:\s*", out))
        if marker_match:
            out = out[marker_match[-1].end():]
        else:
            return ""
    out = re.sub(r"(?i)</?think>", " ", out)
    for marker in ("Final answer:", "Final:", "Answer:", "Joke:", "Reply:", "Punchline:"):
        if marker.lower() in out.lower():
            out = re.split(re.escape(marker), out, flags=re.I)[-1]
    out = re.sub(r"\s+", " ", out).strip()
    if not out:
        return ""
    if _COMMENTARY_META_RE.search(out[:220]):
        return ""
    return out


def _commentary_candidate_parts(raw: str) -> list[str]:
    """Return user-visible joke/chat candidates without exposing model thoughts."""
    raw_text = _safe_text(raw)
    cleaned = _strip_reasoning_artifacts(raw_text)
    source_texts = [cleaned] if cleaned else []

    # Reasoning models sometimes omit a closing </think> but still write a final
    # answer near the end.  Inspect only the tail and reject anything that still
    # looks like planning/meta prose.  This salvages real jokes without leaking
    # the model's scratchpad.
    if not cleaned and raw_text:
        tail = re.sub(r"(?is)<\|(?:im_start|im_end)\|>", " ", raw_text)
        tail = re.sub(r"(?im)^\s*(?:assistant|system|user)\s*:\s*", "", tail)
        tail = re.sub(r"(?i)</?think>", " ", tail)
        for marker in ("Final:", "Answer:", "Joke:", "Punchline:"):
            if marker.lower() in tail.lower():
                tail = re.split(re.escape(marker), tail, flags=re.I)[-1]
        tail_lines = [ln.strip() for ln in re.split(r"[\r\n]+", tail) if ln.strip()]
        safe_tail = " ".join(tail_lines[-3:]) if tail_lines else tail[-420:]
        safe_tail = re.sub(r"\s+", " ", safe_tail).strip()
        if safe_tail and not _COMMENTARY_META_RE.search(safe_tail[:220]):
            source_texts.append(safe_tail)

    candidates: list[str] = []
    for text in source_texts:
        text = re.sub(r"(?i)^here(?:'|’)s (?:a|one) joke(?: about [^:]{1,80})?:\s*", "", text).strip()
        text = re.sub(r"(?i)^here(?:'|’)?s the answer:\s*", "", text).strip()
        parts = [_safe_text(p).strip(' "“”`') for p in re.split(r"(?:\n+|(?<=[.!?])\s+)", text)]
        parts = [p for p in parts if p]
        for idx, part in enumerate(parts):
            if _COMMENTARY_META_RE.search(part):
                continue
            # Keep setup + punchline together. A setup-only question is not a
            # joke, and returning only the first sentence chops the punchline.
            if "?" in part and idx + 1 < len(parts):
                joined = f"{part} {parts[idx + 1].strip()}".strip()
                if not _COMMENTARY_META_RE.search(joined):
                    candidates.append(joined)
            candidates.append(part)
        if text and not _COMMENTARY_META_RE.search(text[:220]):
            candidates.append(text.strip(' "“”`'))
    return candidates


def _joke_has_punchline(line: str, *, require_joke: bool = False) -> bool:
    """Reject setup-only, meta, greeting-only, or truncated joke fragments."""
    q = _safe_text(line).strip()
    if not _looks_like_complete_sentence(q):
        return False
    q_l = q.lower()
    if re.match(r"(?i)^\s*(?:first|wait|maybe|how about|let me|i think|we can|you could|hey|hello|hi)\b", q):
        return False
    if _COMMENTARY_META_RE.search(q_l):
        return False
    if q.count('"') % 2 or q.count("“") != q.count("”"):
        return False
    if _JOKE_SETUP_RE.search(q_l):
        if "?" not in q:
            return False
        after = q.split("?", 1)[1].strip(" —-:;,.!?")
        if len(after.split()) < 2:
            return False
        return True
    if require_joke and not _JOKE_RESPONSE_SIGNAL_RE.search(q):
        return False
    return True


def _clean_commentary_line(raw: str, commentary: dict[str, Any], max_words: int, *, require_joke: bool = False) -> str:
    for candidate in _commentary_candidate_parts(raw):
        line = _kid_safe_filter(candidate).strip(' "“”`')
        if not line or _COMMENTARY_META_RE.search(line):
            continue
        if not _joke_has_punchline(line, require_joke=require_joke):
            continue
        words = line.split()
        if max_words > 0 and len(words) > max_words:
            clipped = " ".join(words[:max_words]).rstrip(",;:") + "…"
            # Do not turn a complete joke into a setup-only fragment.
            if not _joke_has_punchline(clipped, require_joke=require_joke):
                continue
            line = clipped
        if line and _commentary_ip_safe(line, commentary):
            return line
    return ""

def _playful_topic_phrase(prompt: str, cfg: ConvType) -> str:
    """Extract a tiny visible topic phrase for generic playful fallback text.

    This is intentionally not a Minecraft/CraftMaster joke table.  It only keeps
    a short noun-ish phrase from the player's request, then falls back to the
    active card scope.  The actual expert/domain content remains in plugin data
    and RAG; this helper exists only so failed local joke generations do not
    surface broken model fragments.
    """
    text = _safe_text(prompt).strip()
    quoted = re.findall(r"[\"'“”‘’]([^\"'“”‘’]{2,48})[\"'“”‘’]", text)
    if quoted:
        return re.sub(r"\s+", " ", quoted[0]).strip()[:48]
    about = re.search(r"(?i)\babout\s+([^?.!,;:]{2,48})", text)
    if about:
        phrase = re.sub(r"\s+", " ", about.group(1)).strip()
        if phrase:
            return phrase[:48]
    cleaned = re.sub(r"(?i)\b(?:tell|give|make|write|say|me|us|a|an|the|joke|jokes|funny|silly|goofy|kid[- ]?safe|minecraft|craftmaster|please)\b", " ", text)
    words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'_-]{1,24}", cleaned) if len(w) > 1]
    if words:
        return " ".join(words[:3])[:48]
    card_scope = cfg.title.replace(" Conversation", "").strip() or (cfg.game.title() if cfg.game else "this card")
    return card_scope or "this card"


def _synthesized_playful_joke(prompt: str, cfg: ConvType, conv: dict[str, Any]) -> str:
    """Return a complete generic joke when the local model only emits fragments.

    The fallback is deliberately domain-neutral and assembled from the active
    card/request text instead of a pack-specific joke list.  It is a last-resort
    safety net for reasoning GGUFs that output ``<think>`` planning or truncated
    lines even after retries.
    """
    topic = _playful_topic_phrase(prompt, cfg)
    card_scope = cfg.title.replace(" Conversation", "").strip() or (cfg.game.title() if cfg.game else "")
    if card_scope and card_scope.lower() not in topic.lower() and cfg.conv_type != "CONV-CINTER":
        setup_subject = f"{topic} in {card_scope}"
    else:
        setup_subject = topic
    templates = [
        "Why did {subject} bring a backup plan? Because the first idea wandered off before the adventure was done.",
        "Why did {subject} check its notes twice? Because it wanted the joke to land in the right place.",
        "Why did {subject} take the long way around? Because the shortcut forgot where the funny part was hiding.",
    ]
    recent = {_normalize_commentary_for_compare(v) for v in _conversation_recent_commentary(conv, 12)}
    start = random.randrange(len(templates)) if templates else 0
    for idx in range(len(templates)):
        template = templates[(start + idx) % len(templates)]
        line = _kid_safe_filter(template.format(subject=setup_subject)).strip()
        if _joke_has_punchline(line, require_joke=True) and _normalize_commentary_for_compare(line) not in recent:
            return line
    return _kid_safe_filter(templates[0].format(subject=setup_subject)).strip()


def _fallback_playful_chat_line(prompt: str, cfg: ConvType, personality_id: str, conv: dict[str, Any]) -> str:
    """Return complete plugin-authored fallback banter when generation fails.

    The base brain stays generic by first looking for commentary/playful fallback
    lines in the active card/personality data.  For explicit joke requests, the
    last-resort fallback is a complete generic joke shape, not a model-failure
    apology and not a Minecraft-specific hard-coded joke.
    """
    require_joke = _is_joke_request(prompt)
    _pid, persona = _personality_for_id(personality_id)
    commentary = persona.get("commentary") if isinstance(persona.get("commentary"), dict) else {}
    fallback_lines = commentary.get("fallback_jokes") or commentary.get("fallback_playful") or commentary.get("fallback_lines") or []
    if isinstance(fallback_lines, str):
        fallback_lines = [fallback_lines]
    recent = {_normalize_commentary_for_compare(v) for v in _conversation_recent_commentary(conv, 12)}
    for candidate in fallback_lines if isinstance(fallback_lines, list) else []:
        line = _kid_safe_filter(_safe_text(candidate)).strip(' "“”`')
        if line and _joke_has_punchline(line, require_joke=require_joke) and _normalize_commentary_for_compare(line) not in recent:
            _remember_commentary(conv, line, 12)
            return line
    if require_joke:
        line = _synthesized_playful_joke(prompt, cfg, conv)
    else:
        line = "I can chat about that, but I do not want to show a broken local-model fragment."
    _remember_commentary(conv, line, 12)
    return _kid_safe_filter(line)


def _llm_commentary_line(
    *,
    form: dict[str, str] | None,
    commentary: dict[str, Any],
    mode: str,
    strength: float,
    prompt: str,
    topic: str,
    fact: str,
    recent: list[str],
    max_words: int,
) -> str:
    """Best-effort local LLM variation for a single non-factual garnish line."""
    if not isinstance(form, dict):
        return ""
    generation_form = dict(form)
    try:
        # Re-resolve through the same app-owned model manifest/path helper used
        # by cinter.models.list.  This prevents stale leading-slash model paths
        # from bypassing the built-in DLC/model path policy.
        _apply_text_model_contract(None, generation_form, "", {})
    except Exception as exc:
        print_log(f"[CinterPersonality] LLM commentary model contract skipped mode={mode}: {exc!r}")
        return ""
    runtime = _safe_text(generation_form.get("llm_model_runtime")).lower()
    # Keep this offline/local by default; API-backed chat can be enabled later if
    # the app explicitly wants commentary to leave the device.
    if runtime != "gguf":
        return ""
    model_path = _safe_text(generation_form.get("llm_model_path"))
    if not model_path:
        return ""
    try:
        from cf.ai.CinterAIRuntime import CinterAIRuntime, CinterTextRequest
        system = (
            "Write exactly one short, kid-safe personality garnish line. "
            "Do not answer the factual question. Do not add facts beyond the supplied fact/topic. "
            "Do not quote, parody, or imitate any known game, TV show, host, streamer, movie character, slogan, or catchphrase. "
            "No brand names. No adult humor."
        )
        user = (
            f"Mode: {mode}\n"
            f"Strength 0-1: {strength:.2f}\n"
            f"User question: {_safe_text(prompt)[:220]}\n"
            f"Current topic: {topic}\n"
            f"Allowed fact, if any: {fact}\n"
            f"Recent lines to avoid: {json.dumps(recent[-8:], ensure_ascii=False)}\n"
            f"Maximum words: {max_words}\n"
            "Return only the line."
        )
        request = CinterTextRequest.from_values(
            prompt=user,
            system_prompt=system,
            model_id=_safe_text(generation_form.get("llm_model_id")),
            model_name=_safe_text(generation_form.get("llm_model_name")),
            model_path=model_path,
            model_runtime=runtime,
            max_tokens=max(24, min(96, max_words * 4)),
            temperature=0.8,
            top_p=0.9,
        )
        generated = CinterAIRuntime.generate_text(request)
        line = _clean_commentary_line(generated, commentary, max_words)
        recent_norm = {_normalize_commentary_for_compare(v) for v in recent}
        if line and _normalize_commentary_for_compare(line) not in recent_norm:
            return line
    except Exception as exc:
        print_log(f"[CinterPersonality] LLM commentary skipped mode={mode}: {exc!r}")
    return ""


def _deterministic_commentary_line(
    commentary: dict[str, Any],
    mode: str,
    *,
    topic: str,
    fact: str,
    strength: float,
    recent: list[str],
) -> str:
    """Pick a JSON-authored fallback line for the selected commentary mode."""
    mode_lines = commentary.get("mode_lines") if isinstance(commentary.get("mode_lines"), dict) else {}
    values = mode_lines.get(mode) or []
    if mode == "random_fact" and fact:
        # The fact text itself is retrieved/local. The wrapper is personality JSON.
        values = values or ["Small note: {fact}"]
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list) or not values:
        return ""
    recent_norm = {_normalize_commentary_for_compare(v) for v in recent}
    shuffled = list(values)
    random.shuffle(shuffled)
    max_words = int(_clamp_float(commentary.get("max_words"), 28, 4, 80))
    for template in shuffled:
        line = _format_commentary_template(_safe_text(template), topic=topic, fact=fact, mode=mode, strength=strength)
        line = _clean_commentary_line(line, commentary, max_words)
        if line and _normalize_commentary_for_compare(line) not in recent_norm:
            return line
    return ""

_KID_SAFE_REPLACEMENTS = (
    (re.compile(r"\b(?:f+u+c+k+|f+\W*u+\W*c+\W*k+)\b", re.I), "fudge"),
    (re.compile(r"\b(?:s+h+i+t+|s+\W*h+\W*i+\W*t+)\b", re.I), "crud"),
    (re.compile(r"\b(?:a+s+s+h+o+l+e+|a+\W*s+\W*s+\W*h+\W*o+\W*l+\W*e+)\b", re.I), "grump"),
    (re.compile(r"\b(?:b+i+t+c+h+)\b", re.I), "grump"),
    (re.compile(r"\b(?:d+a+m+n+)\b", re.I), "darn"),
    (re.compile(r"\b(?:b+a+s+t+a+r+d+)\b", re.I), "bully"),
)


def _kid_safe_filter(text: str) -> str:
    """Best-effort final pass to keep visible assistant text child-safe."""
    out = _safe_text(text)
    for pattern, repl in _KID_SAFE_REPLACEMENTS:
        out = pattern.sub(repl, out)
    # Keep Minecraft combat language in-game and non-graphic.
    out = re.sub(r"\bslaughter\b", "defeat", out, flags=re.I)
    out = re.sub(r"\bgore\b", "mess", out, flags=re.I)
    return out.strip()




def _strip_user_visible_source_prose(text: str) -> str:
    """Remove source/status prose from visible answers while keeping content.

    The UI badge and logs carry provenance.  The chat bubble should contain only
    the answer a player can read or copy.
    """
    out = _hide_public_function_names(text)
    if not out:
        return ""
    # Remove common one-line provenance/status sentences that leaked from
    # generated records or grounding prompts.  Keep actual answer rows such as
    # "Dye Source" tables by requiring provenance phrases, not the word source
    # alone.
    provenance_patterns = [
        r"^This is from .*?(?:records|data|memory)\.?$",
        r"^This answer (?:is|was) assembled from .*?$",
        r"^This came directly from .*?$",
        r"^I used .*?(?:RAG|local|plugin|records|data).*?$",
        r"^Source(?:s)?:\s*(?:datagen|java_official|curated_|RAG|local).*?$",
        r"^Answer status:.*?$",
        r"^Local RAG status:.*?$",
        r"^Crafting table warmed up and ready\.?$",
        r"^Let[’']s keep this creeper-proof\.?$",
        r"^.*official Java datagen records.*$",
        r"^.*model memory.*$",
        r"^.*locked tables.*$",
        r"^.*conversation cards.*$",
    ]
    lines: list[str] = []
    for raw in out.splitlines():
        line = raw.strip()
        stripped = line.strip("* ")
        if any(re.search(pat, stripped, flags=re.I) for pat in provenance_patterns):
            print_log(f"[CinterAnswerClean] hid visible source/status line={stripped[:100]!r}")
            continue
        lines.append(raw.rstrip())
    out = "\n".join(lines).strip()
    # Remove inline provenance tails that sometimes appear after the answer.
    out = re.sub(r"\n?This answer is assembled from .*?(?:local RAG data|plugin data)\.?", "", out, flags=re.I | re.S).strip()
    out = re.sub(r"\n?This is from .*?(?:datagen records|model memory|official Java datagen records)\.?", "", out, flags=re.I | re.S).strip()
    return _public_friendly_table_text(out)


_PUBLIC_FUNCTION_NAME_REPLACEMENTS = {
    "minecraft.recipe.craft": "crafting",
    "minecraft.resource.find": "where to find it",
    "minecraft.combat.defeat": "fight tip",
    "minecraft.animal.answer": "animal tip",
    "minecraft.farming.grow": "farming tip",
    "minecraft.brewing.brew": "brewing recipe",
    "minecraft.table.lookup": "table",
    "minecraft.checklist": "checklists",
    "minecraft.glossary.explain": "quick explanation",
    "minecraft.scenario.playbook": "game plan",
}


def _hide_public_function_names(text: str) -> str:
    """Replace internal capability ids before text reaches the chat bubble."""
    out = _safe_text(text)
    for internal, public in _PUBLIC_FUNCTION_NAME_REPLACEMENTS.items():
        out = re.sub(re.escape(internal), public, out, flags=re.I)
    # Any unknown function-ish dotted id is useful in logs, not in the kid-facing
    # answer. Keep minecraft:item ids alone because those use a colon.
    return re.sub(r"\bminecraft\.[a-z0-9_.]+\b", "Minecraft info", out, flags=re.I)


def _public_friendly_table_text(text: str) -> str:
    """Hide internal retrieval wording from customer-facing table answers."""
    out = _hide_public_function_names(_safe_text(text))
    out = re.sub(r"User seems to want to know:\s*", "The user seems to want to know: ", out, flags=re.I)
    if not out:
        return ""
    replacements = {
        "Biome evidence": "Biome",
        "Worldgen feature evidence": "Minecraft IDs",
        "Worldgen features": "Minecraft IDs",
        "Worldgen feature": "Minecraft ID",
        "worldgen configured features": "Minecraft IDs",
        "biome feature lists": "biome lists",
    }
    for old, new in replacements.items():
        out = re.sub(re.escape(old), new, out, flags=re.I)
    # Remove generator/provenance sentences that are useful in logs but too
    # technical in the chat bubble. Tables should paste as rows/columns first.
    out = re.sub(
        r"^Minecraft Java ([0-9.]+)\.\s*Generated from official.*?$",
        r"Minecraft Java \1.",
        out,
        flags=re.I | re.M,
    )
    out = re.sub(r"Generated from official[^.]*\.\s*", "", out, flags=re.I)
    out = re.sub(r"Only .*?downloaded Java data.*?listed\.?", "", out, flags=re.I)
    out = re.sub(r"\bdownloaded Java data\b", "Minecraft data", out, flags=re.I)
    out = re.sub(r"\bconfigured features\b", "Minecraft IDs", out, flags=re.I)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out


def _looks_like_table_answer(text: str) -> bool:
    """Return true when the answer body is primarily rows for copy/paste."""
    clean = _safe_text(text).strip()
    if not clean:
        return False
    lines = [ln for ln in clean.splitlines() if ln.strip()]
    if len(lines) >= 2 and all("\t" in ln for ln in lines[:2]):
        return True
    pipe_lines = [ln for ln in lines if ln.strip().startswith("|") and ln.strip().endswith("|")]
    return len(pipe_lines) >= 2


def _markdown_table_to_tsv(text: str) -> str:
    """Convert a simple markdown pipe table into tab-separated rows."""
    rows: list[list[str]] = []
    for raw in _safe_text(text).splitlines():
        line = raw.strip()
        if not (line.startswith("|") and line.endswith("|")):
            continue
        cells = [_public_friendly_table_text(c.strip().replace("\\|", "|")) for c in line.strip("|").split("|")]
        if cells and all(re.fullmatch(r":?-{3,}:?", c.replace(" ", "")) for c in cells):
            continue
        rows.append(cells)
    if len(rows) < 2:
        return ""
    width = max(len(r) for r in rows)
    return "\n".join("\t".join((r + [""] * (width - len(r)))[:width]) for r in rows).strip()


def _tsv_rows(headers: list[str], rows: list[tuple[Any, ...]]) -> str:
    """Build tab-separated answer rows for spreadsheet-friendly copy/paste."""
    width = len(headers)
    lines = ["\t".join(_safe_text(h) for h in headers)]
    for row in rows:
        vals = [_safe_text(v).replace("\t", " ").replace("\n", " ") for v in row]
        vals = (vals + [""] * width)[:width]
        lines.append("\t".join(vals))
    return "\n".join(lines).strip()

def _craftmaster_flavor_line(
    prompt: str,
    rag_hits: list[dict[str, Any]],
    *,
    clarification: bool = False,
    personality_id: str = "",
    conv: dict[str, Any] | None = None,
    form: dict[str, str] | None = None,
) -> str:
    """Return one kid-safe, personality-controlled flavor/commentary line.

    Factual answers stay grounded in RAG/direct lookup. This layer only decides
    whether to add optional presentation garnish: nothing, a short reaction, a
    retrieved fact wrapper, or a follow-up question. The probabilities and
    intensity live in cinter_personalities.json so the product can tune them
    without changing code.
    """
    _pid, persona = _personality_for_id(personality_id)
    commentary = persona.get("commentary") if isinstance(persona.get("commentary"), dict) else {}
    recent_limit = int(_clamp_float(commentary.get("avoid_repeating_last"), 8, 1, 40)) if commentary else 8
    recent = _conversation_recent_commentary(conv, recent_limit)

    if clarification:
        line = _personality_line(personality_id, "clarification", recent=recent)
        if line:
            _remember_commentary(conv, line, recent_limit)
        return line

    if not persona.get("enabled", True) or persona.get("kid_safe") is False:
        return ""
    if commentary and not bool(commentary.get("enabled", True)):
        return ""

    # Legacy personality files without a commentary block still work, but the
    # source JSON now owns the default odds and strength bands.
    if not commentary:
        q = _safe_text(prompt).lower()
        if any(word in q for word in ("wrong", "not that", "i meant", "nope", "nah", "actually", "instead")):
            line = _personality_line(personality_id, "correction", recent=recent)
        elif any(word in q for word in ("end", "dragon", "portal", "stronghold")):
            line = _personality_line(personality_id, "end", recent=recent)
        elif any(word in q for word in ("brew", "potion")):
            line = _personality_line(personality_id, "brewing", recent=recent)
        elif any(word in q for word in ("craft", "recipe", "make")):
            line = _personality_line(personality_id, "crafting", recent=recent)
        else:
            line = _personality_line(personality_id, "generic", recent=recent)
        if line:
            _remember_commentary(conv, line, recent_limit)
        return line

    mode = _weighted_commentary_mode(commentary.get("modes") if isinstance(commentary.get("modes"), dict) else {"none": 1.0})
    if mode == "none":
        return ""

    strength_cfg = commentary.get("strength") if isinstance(commentary.get("strength"), dict) else {}
    min_strength = _clamp_float(strength_cfg.get("min"), 0.15)
    max_strength = _clamp_float(strength_cfg.get("max"), 0.85)
    if max_strength < min_strength:
        min_strength, max_strength = max_strength, min_strength
    strength = random.uniform(min_strength, max_strength)
    if mode == "big_personality":
        strength = max(strength, _clamp_float(strength_cfg.get("bold_min"), 0.72))

    topic = _rag_topic_from_hits(prompt, rag_hits)
    fact = _rag_short_fact(rag_hits, topic)
    max_words = int(_clamp_float(commentary.get("max_words"), 28, 4, 80))

    line = ""
    use_llm = bool(commentary.get("use_llm_for_variation", False))
    llm_probability = _clamp_float(commentary.get("llm_probability"), 0.25, 0.0, 1.0)
    if use_llm and random.random() < llm_probability:
        line = _llm_commentary_line(
            form=form,
            commentary=commentary,
            mode=mode,
            strength=strength,
            prompt=prompt,
            topic=topic,
            fact=fact,
            recent=recent,
            max_words=max_words,
        )

    if not line:
        line = _deterministic_commentary_line(commentary, mode, topic=topic, fact=fact, strength=strength, recent=recent)

    if line:
        _remember_commentary(conv, line, recent_limit)
        print_log(f"[CinterPersonality] commentary mode={mode} strength={strength:.2f} line={line[:80]!r}")
    return line


def _grounded_success_intro(personality_id: str, conv: dict[str, Any] | None = None) -> str:
    """Return one short natural opener for a verified answer.

    Status/provenance stays in the UI bar and server logs.  The opener is only a
    small human handoff into the data, and it avoids repeating the same phrase
    across nearby turns.
    """
    recent = {_normalize_commentary_for_compare(v) for v in _conversation_recent_commentary(conv, 14)}
    lines = [
        "Here you go:",
        "I found it:",
        "Got it:",
        "This should help:",
        "Here’s the answer:",
        "I’ve got this one:",
    ]
    random.shuffle(lines)
    for line in lines:
        if _normalize_commentary_for_compare(line) not in recent:
            _remember_commentary(conv, line, 14)
            return line
    return random.choice(lines)


def _apply_kid_safe_answer_style(
    response: str,
    cfg: ConvType,
    prompt: str = "",
    rag_hits: list[dict[str, Any]] | None = None,
    *,
    clarification: bool = False,
    personality_id: str = "",
    conv: dict[str, Any] | None = None,
    form: dict[str, str] | None = None,
) -> str:
    """Apply final kid-safe filtering and optional orthogonal personality flavor."""
    text = _kid_safe_filter(response)
    if not text:
        return text
    # The UI badge/color carries status.  Clarification stays as one ask plus
    # options.  Verified data gets only a short natural opener, never provenance
    # or spoken status.
    if clarification:
        return text
    if rag_hits:
        if _looks_like_table_answer(text):
            return text
        first = re.split(r"\n+", text.strip(), maxsplit=1)[0].strip().lower()
        intro_norms = {
            "here you go:", "i found it:", "got it:", "this should help:",
            "here’s the answer:", "here's the answer:", "i’ve got this one:", "i've got this one:",
        }
        if first in intro_norms:
            return text
        return _grounded_success_intro(personality_id, conv) + "\n" + text
    if cfg.conv_type != "CONV-CRFT":
        return text
    if "correction_saved" in text.lower():
        return text
    line = _craftmaster_flavor_line(
        prompt,
        [],
        clarification=False,
        personality_id=personality_id,
        conv=conv,
        form=form,
    )
    if not line or line in text:
        return text
    return line + "\n\n" + text


def _rag_union_text(rag_hits: list[dict[str, Any]]) -> str:
    return "\n".join(_safe_text((hit or {}).get("text")) for hit in (rag_hits or []) if _safe_text((hit or {}).get("text")))


def _rag_best_effort_summary(rag_hits: list[dict[str, Any]], max_items: int = 4) -> str:
    """Render a concise best-effort answer from retrieved local facts only."""
    seen: set[str] = set()
    bullets: list[str] = []
    for hit in rag_hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        title = _safe_text(data.get("title") or hit.get("title"))
        text = _safe_text(data.get("text") or hit.get("text"))
        if not text:
            continue
        key = (title.lower(), text.lower()[:180])
        if str(key) in seen:
            continue
        seen.add(str(key))
        if title and text.lower().startswith(title.lower() + ":"):
            text = text[len(title) + 1:].strip()
        # Keep the fallback compact.  The full retrieved fact is still saved as
        # rag_sources in the conversation for debugging, but the user sees a
        # useful partial answer rather than a raw context dump.
        first_sentence = re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)[0].strip()
        if len(first_sentence) > 260:
            first_sentence = first_sentence[:257].rstrip() + "..."
        label = title or "Local note"
        bullets.append(f"- **{label}:** {first_sentence}")
        if len(bullets) >= max_items:
            break
    return "\n".join(bullets)


def _prompt_allows_best_effort(prompt: str) -> bool:
    """Return true when partial grounded advice is better than stopping."""
    prompt_l = _safe_text(prompt).lower()
    helpful_phrases = (
        "what should", "what do we do", "what do i do", "help", "plan", "next",
        "we have", "i have", "we just", "i just", "stuck", "lost", "safe",
        "survive", "prepare", "strategy", "advice", "recommend",
    )
    strict_reference_phrases = (
        "what is", "what are", "explain", "define", "recipe", "ingredient",
        "where", "find", "tame", "breed", "grow", "brew", "command", "schema",
        "convert", "conversion", "java", "bedrock", "difference", "valid", "error",
    )
    if any(p in prompt_l for p in helpful_phrases):
        return True
    if any(p in prompt_l for p in strict_reference_phrases):
        return False
    return False


def _rule_text_from_hit(hit: dict[str, Any]) -> str:
    """Return the plugin-authored answer/fact text for any RAG hit."""
    data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
    for key in ("grounded_answer", "answer", "text", "description", "summary"):
        value = _safe_text(data.get(key) or hit.get(key))
        if value:
            return value
    return _safe_text(hit.get("text"))


def _rule_list(value: Any) -> list[str]:
    """Normalize plugin JSON scalar/list fields into text lists."""
    if value is None:
        return []
    if isinstance(value, list):
        return [_safe_text(v) for v in value if _safe_text(v)]
    text = _safe_text(value)
    return [text] if text else []


def _rule_data_with_top_level(hit: dict[str, Any]) -> dict[str, Any]:
    """Merge plugin rule fields from top-level spreadsheet columns and nested data.

    CraftMaster and future CONV packs author rule rows in Excel.  The workbook
    exporter keeps common columns such as format, triggers, and grounded_answer
    at the record top level, while some packs may place advanced fields under
    data.*.  Treat both locations as the same generic plugin rule schema.
    """
    if not isinstance(hit, dict):
        return {}
    merged = dict(hit)
    data = hit.get("data")
    if isinstance(data, dict):
        merged.update(data)
    return merged


def _rag_hit_is_rule(hit: dict[str, Any]) -> bool:
    """Return true for plugin-owned correction/direct-answer rules."""
    data = _rule_data_with_top_level(hit)
    fmt = _safe_text(data.get("format")).lower()
    category = _safe_text(data.get("category")).lower()
    domain = _safe_text(data.get("domain")).lower()
    file_name = _safe_text(hit.get("file")).lower()
    return (
        fmt in {"correction_rule", "grounding_rule", "direct_answer"}
        or "correction" in category
        or "guardrail" in category
        or "grounding_rule" in category
        or "correction_rules" in file_name
        or domain in {"correction_rule", "grounding_rule", "direct_answer"}
    )


def _tokens_match_all(text: str, terms: Any) -> bool:
    """Return true when every plugin-authored trigger term appears in text."""
    terms_list = _rule_list(terms)
    if not terms_list:
        return True
    text_l = _safe_text(text).lower()
    text_tokens = _tokenize(text_l)
    for term in terms_list:
        term_l = term.lower().strip()
        if not term_l:
            continue
        # Multi-word terms should match as phrases or all words; single terms use
        # normalized tokens so plural/singular aliases still work generically.
        if " " in term_l:
            if term_l in text_l:
                continue
            if _tokenize(term_l).issubset(text_tokens):
                continue
            return False
        if term_l not in text_tokens:
            return False
    return True


def _tokens_match_any(text: str, terms: Any) -> bool:
    """Return true when at least one plugin-authored trigger term appears."""
    terms_list = _rule_list(terms)
    if not terms_list:
        return True
    return any(_tokens_match_all(text, [term]) for term in terms_list)


def _rule_matches_prompt(rule: dict[str, Any], prompt: str) -> bool:
    """Check whether a plugin rule applies to the current user question."""
    data = _rule_data_with_top_level(rule)
    prompt_l = _safe_text(prompt).lower()
    if data.get("prompt_regex"):
        try:
            if not re.search(_safe_text(data.get("prompt_regex")), prompt_l, flags=re.I):
                return False
        except Exception as exc:
            print_log(f"[CinterRAG] invalid prompt_regex rule={data.get('id','')}: {exc!r}")
            return False
    all_terms = data.get("triggers_all") or data.get("triggers") or data.get("requires_all")
    any_terms = data.get("triggers_any") or data.get("requires_any")
    if all_terms and not _tokens_match_all(prompt_l, all_terms):
        return False
    if any_terms and not _tokens_match_any(prompt_l, any_terms):
        return False
    return True



def _hit_declares_missing_numeric_value(hit: dict[str, Any]) -> bool:
    """Return true when plugin data says a requested numeric value is absent.

    The backend does not know Minecraft speeds. It only honors a generic flag in
    the retrieved plugin record so incomplete generated tables can fail into a
    safe, human-readable answer instead of displaying a misleading spreadsheet.
    """
    data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
    status_text = " ".join([
        _safe_text(data.get("numeric_speed_status")),
        _safe_text(data.get("numeric_value_status")),
        _safe_text(data.get("value_status")),
    ]).lower()
    return bool(status_text and any(word in status_text for word in ("missing", "absent", "unavailable", "not present")))


def _missing_numeric_value_answer(prompt: str, rag_hits: list[dict[str, Any]]) -> str:
    """Return a playful but grounded response for incomplete generated values."""
    prompt_tokens = _rag_expand_compound_query_tokens(prompt, _tokenize(prompt))
    for hit in rag_hits or []:
        if not _hit_declares_missing_numeric_value(hit):
            continue
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        meta_tokens = _tokenize(" ".join([
            _safe_text(data.get("title") or hit.get("title")),
            " ".join(str(t) for t in (data.get("tags") or [])),
            " ".join(str(t) for t in (data.get("aliases") or [])),
            " ".join(str(t) for t in (data.get("entity_terms") or [])),
            _safe_text(hit.get("text"))[:500],
        ]))
        if not _rag_token_overlap(prompt_tokens, meta_tokens):
            continue
        title = _safe_text(data.get("title") or hit.get("title") or "that table")
        return (
            "I found the related record, but the numbers needed for this comparison are missing.\n\n"
            f"Related record: **{title}**. I should not rank options or invent values when the data does not provide them."
        )
    return ""

def _plugin_direct_rule_answer(prompt: str, rag_hits: list[dict[str, Any]]) -> str:
    """Return a plugin-authored deterministic answer when a rule requests it.

    This is the generic replacement for hard-coded Minecraft safety answers.
    Any CONV plugin can include a correction_rules/direct_answer record with
    triggers plus a grounded_answer/answer field and the shared backend will use
    it before invoking the local model.
    """
    for hit in rag_hits or []:
        if not _rag_hit_is_rule(hit):
            continue
        data = _rule_data_with_top_level(hit)
        fmt = _safe_text(data.get("format")).lower()
        if fmt not in {"direct_answer", "correction_rule", "grounding_rule"}:
            continue
        if not _rule_matches_prompt(hit, prompt):
            continue
        answer = _safe_text(data.get("grounded_answer") or data.get("answer"))
        if answer:
            return answer
    return ""


def _claim_pattern_failed(answer: str, pattern: dict[str, Any]) -> bool:
    """Evaluate one plugin-owned bad-claim pattern against a draft answer."""
    answer_l = _safe_text(answer).lower()
    if pattern.get("regex"):
        try:
            if not re.search(_safe_text(pattern.get("regex")), answer_l, flags=re.I):
                return False
        except Exception as exc:
            print_log(f"[CinterRAG] invalid rule regex={pattern.get('regex')!r}: {exc!r}")
            return False
    if pattern.get("all") and not _tokens_match_all(answer_l, pattern.get("all")):
        return False
    if pattern.get("any") and not _tokens_match_any(answer_l, pattern.get("any")):
        return False
    if pattern.get("none") and _tokens_match_any(answer_l, pattern.get("none")):
        return False
    return bool(pattern.get("regex") or pattern.get("all") or pattern.get("any"))


def _plugin_rule_contradiction_reason(answer: str, rag_hits: list[dict[str, Any]], prompt: str = "") -> str:
    """Use plugin-authored correction rules to reject unsupported drafts.

    The backend knows only the schema.  Domain facts such as mob behavior, card
    rulings, or app-specific terminology belong in the plugin RAG payload.
    """
    for hit in rag_hits or []:
        if not _rag_hit_is_rule(hit):
            continue
        if prompt and not _rule_matches_prompt(hit, prompt):
            continue
        data = _rule_data_with_top_level(hit)
        patterns = data.get("reject_patterns") or data.get("must_not_claim") or []
        if isinstance(patterns, str):
            patterns = [{"regex": re.escape(patterns)}]
        for pattern in patterns:
            if isinstance(pattern, str):
                pattern = {"regex": re.escape(pattern)}
            if not isinstance(pattern, dict):
                continue
            if _claim_pattern_failed(answer, pattern):
                return _safe_text(pattern.get("reason") or data.get("reason") or data.get("title") or "plugin grounding rule rejected the draft")
    return ""

def _insufficient_local_answer(prompt: str, rag_hits: list[dict[str, Any]], reason: str = "") -> str:
    """Friendly unsupported-answer response; logs keep the detailed reason."""
    reason = _safe_text(reason)
    summary = _rag_best_effort_summary(rag_hits)
    if summary and _prompt_allows_best_effort(prompt):
        detail = "I found something nearby in my memory banks, but not enough to fully answer that exact question."
        body = (
            "I do not have enough in my memory banks to answer that question properly yet. "
            "Based on the information I do have, here is my best grounded take:\n\n"
            f"{summary}"
        )
        if reason:
            body += f"\n\nI held back from a stronger answer because: {reason}."
        return _with_answer_category(body, "Partial local answer", detail)

    body = "I do not have that in my memory banks yet, so I should not guess."
    if reason:
        print_log(f"[CinterConversation] fallback reason={reason}")
    return _with_answer_category(body, "Not in my memory banks", "My memory banks did not provide enough trustworthy support for this answer.")


def _plugin_answer_contradiction_reason(answer: str, rag_hits: list[dict[str, Any]], prompt: str = "") -> str:
    """Compatibility wrapper for the generic plugin correction-rule checker."""
    return _plugin_rule_contradiction_reason(answer, rag_hits, prompt=prompt)

def _verify_rag_grounded_answer(response: str, rag_hits: list[dict[str, Any]], prompt: str = "", cfg: ConvType | None = None) -> tuple[bool, str]:
    """Return whether a model answer is sufficiently grounded in retrieved memory-bank data."""
    response = _safe_text(response)
    if not response:
        return False, "the model returned an empty answer"
    word_count = len(re.findall(r"[A-Za-z0-9]+", response))
    if word_count < 8:
        return False, f"the model answer was too short ({word_count} words)"
    if not rag_hits:
        # Without RAG this may still be a normal conversation, but enabled CONV
        # plugin modes should be transparent when no memory-bank records were found.
        if cfg is not None and getattr(cfg, "default_rag_enabled", False):
            domain = getattr(cfg, "game", "") or getattr(cfg, "conv_type", "memory-bank")
            return False, f"no memory-bank {domain} records were retrieved"
        return True, ""

    contradiction = _plugin_answer_contradiction_reason(response, rag_hits, prompt=prompt)
    if contradiction:
        return False, contradiction

    answer_keywords = _rag_keywords(response)
    rag_keywords = _rag_keywords(_rag_union_text(rag_hits))
    if rag_keywords and answer_keywords:
        overlap = rag_keywords.intersection(answer_keywords)
        overlap_ratio = len(overlap) / max(1, min(len(rag_keywords), len(answer_keywords)))
        if len(overlap) < 4 and overlap_ratio < 0.18:
            return False, f"low overlap with retrieved memory-bank facts (overlap={len(overlap)}, ratio={overlap_ratio:.2f})"
    return True, ""


def _build_grounded_retry_prompt(augmented: str, bad_response: str, reason: str) -> str:
    """Ask the model to repair an unsupported draft using only the same local context."""
    return (
        augmented
        + "\n\nGrounding review before showing the answer:\n"
        + f"The previous draft was rejected because: {_safe_text(reason)}.\n"
        + "Previous rejected draft:\n"
        + _safe_text(bad_response)[:2000]
        + "\n\nRewrite the final answer using only the memory-bank context above. "
        + "Do not add facts that are not supported by those memory-bank records. "
        + "If the memory-bank records are incomplete, clearly say that the answer is partial, then give the safest grounded advice from the records. "
        + "Return only the final answer.\n\nFinal grounded answer:"
    )


def _ground_short_rag_response(response: str, rag_hits: list[dict[str, Any]], prompt: str = "", cfg: ConvType | None = None) -> str:
    """Compatibility wrapper: return a categorized fallback only when unsupported."""
    ok, reason = _verify_rag_grounded_answer(response, rag_hits, prompt=prompt, cfg=cfg)
    if ok:
        if cfg is not None and rag_hits:
            return _with_answer_category(response, "Grounded local answer", "I used the local plugin data and checked the answer against retrieved records.")
        return response
    print_log(f"[CinterRAG] model answer failed grounding: {reason}")
    if cfg is not None and getattr(cfg, "default_rag_enabled", False):
        return _insufficient_local_answer(prompt, rag_hits, reason=reason)
    if rag_hits:
        top_text = _safe_text((rag_hits[0] or {}).get("text"))
        if top_text:
            return top_text
    return response



def _split_curated_steps(text: str, title: str = "") -> list[str]:
    """Convert a curated semicolon/period record into readable action bullets."""
    text = _safe_text(text)
    title = _safe_text(title)
    if title and text.lower().startswith(title.lower() + ":"):
        text = text[len(title) + 1:].strip()
    # Many curated records are intentionally compact, using semicolons for
    # checklist steps.  Preserve comma-heavy item lists, but split on semicolons
    # and sentence boundaries so the visible answer is not a copied paragraph.
    parts: list[str] = []
    for chunk in re.split(r"\s*;\s*", text):
        chunk = chunk.strip(" .")
        if not chunk:
            continue
        # Avoid exploding short explanatory sentences into fragments.
        subparts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", chunk)
        for sub in subparts:
            sub = sub.strip(" .")
            if sub:
                parts.append(sub)
    return parts


def _markdown_table_from_curated_text(text: str, title: str) -> str:
    """Render common curated table records as markdown tables when possible."""
    clean = _safe_text(text)
    title_l = _safe_text(title).lower()

    # Curated table records commonly use "Name — value — notes" entries split
    # by semicolons.  Convert those to stream/spreadsheet-friendly markdown.
    if "villager" in title_l and "job" in title_l:
        rows = [
            ("Armorer", "Blast Furnace"), ("Butcher", "Smoker"),
            ("Cartographer", "Cartography Table"), ("Cleric", "Brewing Stand"),
            ("Farmer", "Composter"), ("Fisherman", "Barrel"),
            ("Fletcher", "Fletching Table"), ("Leatherworker", "Cauldron"),
            ("Librarian", "Lectern"), ("Mason / Stone Mason", "Stonecutter"),
            ("Shepherd", "Loom"), ("Toolsmith", "Smithing Table"),
            ("Weaponsmith", "Grindstone"), ("Nitwit", "None; cannot take a profession"),
            ("Unemployed", "Can claim an available job block"),
        ]
        return _tsv_rows(["Villager", "Job block"], rows)

    if "potion" in title_l or "brewing" in title_l:
        rows = [
            ("Awkward Potion", "Water Bottle + Nether Wart", "Base for most useful potions"),
            ("Swiftness", "Sugar", "Speed boost"),
            ("Leaping", "Rabbit Foot", "Jump boost"),
            ("Healing", "Glistering Melon Slice", "Instant health"),
            ("Poison", "Spider Eye", "Damage over time"),
            ("Water Breathing", "Pufferfish", "Breathe underwater"),
            ("Fire Resistance", "Magma Cream", "Safe from fire/lava damage"),
            ("Night Vision", "Golden Carrot", "See in darkness"),
            ("Regeneration", "Ghast Tear", "Recover health over time"),
            ("Strength", "Blaze Powder", "More melee damage"),
            ("Turtle Master", "Turtle Shell", "Resistance + slowness"),
            ("Slow Falling", "Phantom Membrane", "Fall safely"),
            ("Extend", "Redstone", "Longer duration"),
            ("Strengthen", "Glowstone Dust", "Stronger effect where supported"),
            ("Splash", "Gunpowder", "Throwable potion"),
            ("Lingering", "Dragon Breath", "Lingering cloud"),
        ]
        return _tsv_rows(["Potion / modifier", "Ingredient", "Use"], rows)

    # Generic em-dash table fallback.
    entries = []
    for part in re.split(r"\s*;\s*", clean):
        if "—" not in part:
            continue
        cols = [c.strip(" .") for c in part.split("—")]
        if len(cols) >= 2:
            entries.append(cols[:3])
    if entries:
        max_cols = max(len(e) for e in entries)
        headers = ["Item", "Answer", "Notes"][:max_cols]
        return _tsv_rows(headers, [tuple(row + [""] * (max_cols - len(row))) for row in entries])

    return clean


def _curated_hit_query_overlap(prompt: str, hit: dict[str, Any]) -> int:
    data = hit.get("data") if isinstance(hit.get("data", {}), dict) else {}
    query_tokens = _rag_expand_compound_query_tokens(prompt, _tokenize(prompt))
    meta_tokens = _tokenize(" ".join([
        _safe_text(data.get("title")),
        _safe_text(data.get("category")),
        _safe_text(data.get("format")),
        " ".join(str(t) for t in (data.get("tags") or [])),
        _safe_text(hit.get("text"))[:600],
    ]))
    generic_overlap = _rag_token_overlap(query_tokens, meta_tokens)
    distinctive_overlap = _rag_distinctive_overlap(query_tokens, meta_tokens)
    # Weight exact topic/entity overlap above generic intent words so direct
    # rendering chooses the record about the requested thing, not merely the
    # first record that shares "where", "get", or "find".
    return len(generic_overlap) + (4 * len(distinctive_overlap))


def _curated_hit_metadata_text(hit: dict[str, Any]) -> str:
    """Return searchable metadata/body text for deterministic curated routing."""
    data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
    return " ".join([
        _safe_text(data.get("title")),
        _safe_text(data.get("category")),
        _safe_text(data.get("domain")),
        _safe_text(data.get("format")),
        " ".join(str(t) for t in (data.get("tags") or [])),
        _safe_text(hit.get("text")),
    ]).lower()


def _render_plugin_retrieval_answer(prompt: str, rag_hits: list[dict[str, Any]]) -> str:
    """Render plugin-owned deterministic answers declared in RAG data.

    The backend is intentionally domain-neutral.  A plugin can mark a record with
    `answer_markdown` or `retrieval.direct_answer` plus intent terms.  If the
    current prompt matches those terms, the declared answer is returned without
    asking the LLM to improvise.
    """
    query_tokens = _rag_expand_compound_query_tokens(prompt, _tokenize(prompt))
    for hit in rag_hits or []:
        rec = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        profile = rec.get("retrieval") if isinstance(rec.get("retrieval"), dict) else {}
        direct_value = rec.get("answer_markdown") or rec.get("grounded_answer") or rec.get("answer") or rec.get("text")
        # retrieval.direct_answer is a routing flag in the editable RAG sheets.
        # Older code treated the boolean True as answer text, which made valid
        # table requests display only "True". Only string answer fields are
        # renderable; boolean flags merely allow the record to be considered.
        direct = _safe_text(direct_value)
        if not direct:
            continue
        intent_terms = _tokenize(" ".join(str(t) for t in (profile.get("intent_terms") or [])))
        if intent_terms and not _rag_token_overlap(query_tokens, intent_terms):
            continue
        entity_terms = _tokenize(" ".join(str(t) for t in (
            profile.get("entity_terms")
            or profile.get("topic_terms")
            or profile.get("subject_terms")
            or []
        )))
        if entity_terms and not _rag_token_overlap(query_tokens, entity_terms):
            continue
        return direct.strip()
    return ""

def _repository_exact_file_summary(prompt: str, rag_hits: list[dict[str, Any]]) -> str:
    """Summarize one exact repository filename without dumping its source."""
    query_terms = {
        token.lower()
        for token in re.findall(r"[A-Za-z0-9_+.-]+\.[A-Za-z0-9_+-]+", _safe_text(prompt))
    }
    if not query_terms:
        return ""

    exact_hits = []
    for hit in rag_hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        if _rag_record_function_name(data, _safe_text(hit.get("file"))) != "repository.file.lookup":
            continue
        path = _safe_text(data.get("path") or data.get("title") or hit.get("title")).replace("\\", "/")
        if path and os.path.basename(path).lower() in query_terms:
            exact_hits.append((path, data, hit))

    if len(exact_hits) != 1:
        return ""

    path, data, hit = exact_hits[0]
    body = _safe_text(data.get("text") or hit.get("text"))
    prefix = f"Repository path: {path}"
    if body.startswith(prefix):
        body = body[len(prefix):].lstrip("\r\n " )

    description = ""
    doc_patterns = [
        r'^[\s]*(?:[rubfRUBF]*)?"""([\s\S]*?)"""',
        r"^[\s]*(?:[rubfRUBF]*)?'''([\s\S]*?)'''",
    ]
    for pattern in doc_patterns:
        match = re.match(pattern, body)
        if match:
            description = re.sub(r"\s+", " ", match.group(1)).strip()
            break
    if not description:
        block = re.match(r"^[\s]*/\*([\s\S]*?)\*/", body)
        if block:
            cleaned = re.sub(r"^[\s*]+", "", block.group(1), flags=re.M)
            description = re.sub(r"\s+", " ", cleaned).strip()
    if not description:
        comments = []
        for line in body.splitlines()[:40]:
            stripped = line.strip()
            if not stripped:
                if comments:
                    break
                continue
            if stripped.startswith("#!"):
                continue
            if stripped.startswith("#"):
                comments.append(stripped.lstrip("# "))
                continue
            if stripped.startswith("//"):
                comments.append(stripped.lstrip("/ "))
                continue
            break
        description = re.sub(r"\s+", " ", " ".join(comments)).strip()

    basename = os.path.basename(path)
    if description:
        if len(description) > 600:
            description = description[:597].rstrip() + "..."
        return f"**{basename}** is the source file at `{path}`.\n\n{description}"
    return f"**{basename}** is the source file at `{path}`. Its indexed record has no module description, so I will not guess at its role."


def _direct_curated_answer(prompt: str, rag_hits: list[dict[str, Any]], cfg: ConvType) -> str:
    """Return deterministic curated plugin answers for playbook/table prompts.

    Small local GGUF models are useful for broad conversation, but plugin data
    can explicitly mark records as tables, glossary entries, playbooks, or
    direct answers.  Rendering those records directly keeps high-confidence
    answers deterministic and avoids backend domain special cases.
    """
    if not rag_hits:
        return ""

    repository_summary = _repository_exact_file_summary(prompt, rag_hits)
    if repository_summary:
        return repository_summary

    prompt_l = _safe_text(prompt).lower()
    prompt_tokens = _rag_expand_compound_query_tokens(prompt_l, _tokenize(prompt_l))

    plugin_rule_answer = _plugin_direct_rule_answer(prompt, rag_hits)
    if plugin_rule_answer:
        return plugin_rule_answer

    missing_numeric_answer = _missing_numeric_value_answer(prompt, rag_hits)
    if missing_numeric_answer:
        return missing_numeric_answer

    plugin_retrieval_answer = _render_plugin_retrieval_answer(prompt, rag_hits)
    if plugin_retrieval_answer:
        return plugin_retrieval_answer

    # Only bypass the LLM for direct lookup/output requests.  Broad topic words
    # alone should not force deterministic playbook rendering, because open-ended
    # scenario prompts need the model to synthesize the retrieved local records.
    structured_intent_words = (
        "checklist", "cheat sheet", "spreadsheet", "table", "where", "find",
        "tame", "breed", "grow", "farm", "brew", "potion", "kill", "defeat",
        "fight", "perch", "steps", "recipe", "ingredients", "job block", "material list",
        "safe", "safer", "protect", "protection",
        "compare", "comparison", "faster", "slower", "speed", "travel", "how long",
        "explain", "what is", "what are", "who is", "who are",
    )
    has_structured_intent = any(word in prompt_l for word in structured_intent_words)
    scenario_phrases = (
        "what should we do", "what should i do", "what do we do", "what do i do",
        "we just", "i just", "we have", "i have", "spawned", "entered",
        "stuck", "lost", "plan", "help us", "help me decide", "next",
    )
    is_scenario_prompt = (
        any(phrase in prompt_l for phrase in scenario_phrases)
        or (len(prompt_tokens) >= 18 and any(p in prompt_l for p in ("we ", "i ", "our ", "my ")))
    )
    if not has_structured_intent or (is_scenario_prompt and not any(w in prompt_l for w in ("checklist", "table", "spreadsheet", "cheat sheet"))):
        return ""

    curated: list[dict[str, Any]] = []
    for hit in rag_hits:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        # Older saved/generated CONV cards may not preserve a domain field in
        # every retrieved object.  Treat plugin hits with a title, category,
        # format, or JSONL file from the curated layer as deterministic playbook
        # candidates so we can bypass tiny-model echoing of the whole context.
        if (
            _safe_text(data.get("domain")).startswith("curated_")
            or _safe_text(data.get("format"))
            or _safe_text(data.get("title"))
            or _safe_text(data.get("category"))
            or "curated_" in _safe_text(hit.get("file"))
        ):
            curated.append(hit)
    if not curated:
        curated = list(rag_hits)
    if not curated:
        return ""

    # Glossary/explanation requests need tighter routing than generic overlap.
    # Prefer records whose plugin data declares a glossary-like category and
    # whose metadata/body overlaps the user's words.  No domain nouns are hard
    # coded here; the plugin owns those through titles, categories, tags, and
    # triggers.
    glossary_intent = any(w in prompt_l for w in ("explain", "what is", "what are", "who is", "who are"))
    if glossary_intent:
        glossary_hits = []
        for h in curated:
            meta = _curated_hit_metadata_text(h)
            if "glossary" in meta and (prompt_tokens & _tokenize(meta)):
                glossary_hits.append(h)
        if glossary_hits:
            curated = glossary_hits

    # Prefer records whose metadata/body explicitly matches the user's topic
    # terms before falling back to score order.  This keeps direct playbook
    # rendering generic: a plugin adds good titles/tags and the shared code can
    # route to them without knowing the domain.
    topic_filtered = [
        h for h in curated
        if _rag_token_overlap(prompt_tokens, _tokenize(_curated_hit_metadata_text(h)))
    ]
    if topic_filtered:
        curated = topic_filtered

    # Keep only the records that match the user's metadata/body best.
    best_overlap = max(_curated_hit_query_overlap(prompt, h) for h in curated)
    if best_overlap > 0:
        curated = [h for h in curated if _curated_hit_query_overlap(prompt, h) == best_overlap]

    # A targeted prompt should usually render one exact playbook.  Let explicitly
    # broad prompts combine up to three sections.
    broad_words = ("and", "compare", "all", "overview", "plan", "together")
    if glossary_intent:
        max_sections = max(1, min(4, len(curated)))
    else:
        max_sections = 3 if any(w in prompt_l for w in broad_words) else 1
    # The same curated record is often present in both strategy_chunks.jsonl and
    # curated_playbooks.jsonl for backwards compatibility.  Deduplicate before
    # rendering so the visible answer does not repeat the same section twice.
    deduped: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for hit in curated:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        title_key = _safe_text(data.get("title") or hit.get("title")).strip().lower()
        text_key = _safe_text(data.get("text") or hit.get("text")).strip().lower()[:240]
        key = (title_key, text_key)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(hit)
    curated = deduped[:max_sections]

    sections: list[str] = []
    for hit in curated:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        title = _safe_text(data.get("title") or "Local Answer")
        fmt = _safe_text(data.get("format"))
        # Prefer plugin-authored visible answer fields over retrieval summary
        # text. Editable rows often carry a short search hint in `text` and the
        # real player-facing table/checklist in `answer_markdown`; using the
        # hint is what produced unusable answers such as "True" or "Show this...".
        text = _safe_text(
            data.get("answer_markdown")
            or data.get("grounded_answer")
            or data.get("answer")
            or data.get("text")
            or hit.get("text")
        )
        if not text:
            continue

        if fmt == "markdown_table" or "table" in prompt_l or "spreadsheet" in prompt_l:
            table = _markdown_table_from_curated_text(text, title)
            sections.append(table)
            continue

        steps = _split_curated_steps(text, title)
        if not steps:
            sections.append(f"## {title}\n\n{text}")
            continue
        bullets = "\n".join(f"- {step}." if not re.search(r"[.!?]$", step) else f"- {step}" for step in steps[:14])
        sections.append(f"## {title}\n\n{bullets}")

    return "\n\n".join(sections).strip()




_DIRECT_LOCAL_RENDER_FUNCTIONS = {
    "minecraft.resource.find",
    "minecraft.recipe",
    "minecraft.recipe.craft",
    "minecraft.brewing",
    "minecraft.brewing.brew",
    "minecraft.checklist",
    "minecraft.table.lookup",
    "minecraft.glossary.explain",
    "minecraft.scenario.playbook",
}


def _looks_like_direct_function_lookup(prompt: str, function_filter: str = "") -> bool:
    """Return true when a plugin function asks for one local record to be shown.

    Function routing is internal, but once it has selected a concrete lookup
    surface we should not ask a tiny model to restate simple facts.  Rendering
    the matching local record directly avoids hallucinated edition details while
    keeping the routing generic: plugins own the function IDs and record text.
    """
    fn = _safe_text(function_filter).strip().lower()
    if fn in _DIRECT_LOCAL_RENDER_FUNCTIONS:
        return True
    prompt_l = _safe_text(prompt).strip().lower()
    return any(prompt_l.startswith(f"{fn}:") for fn in _DIRECT_LOCAL_RENDER_FUNCTIONS)




def _aggregate_focus_tokens(prompt: str) -> set[str]:
    """Return distinctive topic tokens for generated list/table rendering.

    Aggregate prompts contain many routing words (all, where, find, kind).  The
    visible list should only render when local records match the user's actual
    topic words; otherwise a nearby checklist can look like an answer when it is
    only retrieval noise.
    """
    ignored = {
        "all", "every", "different", "type", "types", "typ", "kind", "kinds",
        "kindof", "kindsof", "many", "each", "the", "their", "them", "that", "those",
    }
    return {
        _singular_query_token(t)
        for t in _aggregate_query_tokens(prompt)
        if t not in _CRAFTMASTER_FUNNEL_STOP_TOKENS and t not in ignored and len(t) >= 3
    }


def _hit_title_focus_tokens(hit: dict[str, Any]) -> set[str]:
    """Return public-title tokens for checking aggregate result relevance."""
    data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    profile = data.get("retrieval") if isinstance(data.get("retrieval"), dict) else {}
    parts = [
        _safe_text(data.get("title") or hit.get("title") or data.get("name")),
        " ".join(str(v) for v in (data.get("aliases") or [])),
        " ".join(str(v) for v in (payload.get("aliases") or [])),
        " ".join(str(v) for v in (profile.get("aliases") or [])),
        " ".join(str(v) for v in (profile.get("entity_terms") or [])),
    ]
    return {
        _singular_query_token(t)
        for t in _aggregate_query_tokens(" ".join(parts))
        if t not in _CRAFTMASTER_FUNNEL_STOP_TOKENS and len(t) >= 3
    }

def _hit_public_title_tokens(hit: dict[str, Any]) -> set[str]:
    """Return tokens from the visible answer title only.

    Aliases/entity terms are useful for retrieval, but they are too broad for
    deciding whether to render a full table.  A table titled "Tameable Animals"
    may contain wolves, but it is not the same as a "wolf variants" table, and
    showing it leaks the wrong shape of answer.
    """
    data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
    title = _safe_text(data.get("title") or hit.get("title") or data.get("name"))
    return {
        _singular_query_token(t)
        for t in _aggregate_query_tokens(title)
        if t not in _CRAFTMASTER_FUNNEL_STOP_TOKENS and len(t) >= 3
    }


def _hit_is_table_exact_enough_for_aggregate(prompt_tokens: set[str], hit: dict[str, Any]) -> bool:
    """Gate direct table rendering to tables whose public title matches the ask."""
    title_tokens = _hit_public_title_tokens(hit)
    if not title_tokens or not (prompt_tokens & title_tokens):
        return False
    # Avoid using a broad category table as a pretend exact table.  These still
    # remain available through normal direct lookup and clarification.
    broad_titles = {"animal", "animals", "tameable", "tame", "breed", "breeding"}
    if (prompt_tokens & {"wolf", "fox", "cat", "horse", "parrot"}) and title_tokens <= broad_titles | {"table"}:
        return False
    return True


def _tokens_from_profile_value(value: Any) -> set[str]:
    """Normalize a retrieval-profile field into singular routing tokens.

    Editable RAG rows may store aliases/tags/intent terms as strings, lists, or
    small dictionaries.  The function funnel uses this generic helper only for
    routing overlap; it does not expose these internal tokens to the user.
    """
    parts: list[str] = []
    if value is None:
        return set()
    if isinstance(value, str):
        parts.append(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            parts.append(_safe_text(k))
            if isinstance(v, (list, tuple, set)):
                parts.extend(_safe_text(x) for x in v)
            else:
                parts.append(_safe_text(v))
    elif isinstance(value, (list, tuple, set)):
        parts.extend(_safe_text(v) for v in value)
    else:
        parts.append(_safe_text(value))
    return {
        _singular_query_token(t)
        for t in _aggregate_query_tokens(" ".join(parts))
        if t not in _CRAFTMASTER_FUNNEL_STOP_TOKENS and len(t) >= 3
    }


def _table_hit_matches_variant_location_prompt(prompt: str, hit: dict[str, Any]) -> bool:
    """Return true when a table is a better answer than a generic find result.

    Some prompts name a subtype/modifier (for example a color, variant, set, or
    palette entry) but still use "where do I find" wording.  The generic find
    function can only find the base entity, while a plugin-authored table can
    carry the subtype row.  This gate stays data-driven by requiring the current
    prompt's distinctive words to appear in the table title/aliases/entity
    terms rather than hard-coding a CraftMaster subject.
    """
    data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
    if _rag_record_function_name(data, _safe_text(hit.get("file"))) != "minecraft.table.lookup":
        return False
    prompt_focus = _aggregate_focus_tokens(_strip_synthetic_context(prompt) or prompt)
    if not prompt_focus:
        prompt_focus = _rag_distinctive_query_tokens(_rag_expand_compound_query_tokens(prompt, _tokenize(prompt)))
    prompt_focus = {t for t in prompt_focus if t not in {"where", "find", "location", "locations", "biome", "biomes", "spawn", "spawns"}}
    if len(prompt_focus) < 2:
        return False
    table_focus = _hit_title_focus_tokens(hit)
    overlap = prompt_focus & table_focus
    if len(overlap) >= 2:
        return True
    profile = data.get("retrieval") if isinstance(data.get("retrieval"), dict) else {}
    profile_terms = set()
    for key in ("intent_terms", "aliases", "tags", "entity_terms", "query_terms"):
        profile_terms |= _tokens_from_profile_value(profile.get(key))
    for key in ("aliases", "tags", "entities", "entity_terms"):
        profile_terms |= _tokens_from_profile_value(data.get(key))
    # A variant/location table can answer a modifier ask such as "black wolf"
    # only when both the base subject and the modifier appear in table metadata.
    # This keeps generic "Where To Find Wolf" from winning over a curated row
    # table, without hard-coding wolves or any plugin-specific animal names.
    table_terms = table_focus | profile_terms
    if (prompt_focus & {"variant", "variants", "type", "types", "kind", "kinds"}) and (prompt_focus & table_terms):
        return True
    if len(prompt_focus & table_terms) >= 2:
        return True
    return False


def _aggregate_list_from_hits(prompt: str, hits: list[dict[str, Any]], limit: int = 40) -> str:
    """Render broad list/table questions directly from local hit titles.

    The answer must be player-facing, not routing-facing: recipe records may be
    useful evidence that an item exists, but labels such as minecraft.recipe.craft
    or even a visible "Recipe" kind are not helpful when the user asked for a
    simple list of types.
    """
    if not hits or not _query_prefers_aggregate_table(prompt):
        return ""
    prompt_tokens = _aggregate_focus_tokens(prompt)
    if not prompt_tokens:
        # No usable topic word means a broad list/table request is under-specified.
        # Let clarification ask A/B/C instead of rendering a table from whichever
        # generic record ranked first.
        return ""
    blocked_kinds = {"grounding_rule", "correction_rule", "advancement", "generated_report"}
    item_rows: list[tuple[str]] = []
    support_rows: list[tuple[str, str]] = []
    seen: set[str] = set()

    # If the active plugin has a direct table/list record for this topic, use
    # that before falling back to generated recipe/item titles.  The table is
    # plugin data, so it can include kid-friendly columns like "Where to find"
    # instead of internal capability names or raw data categories.
    for hit in hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        record_function = _rag_record_function_name(data, _safe_text(hit.get("file")))
        if record_function != "minecraft.table.lookup":
            continue
        title = _safe_text(data.get("title") or hit.get("title") or data.get("name"))
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        profile = data.get("retrieval") if isinstance(data.get("retrieval"), dict) else {}
        if prompt_tokens and not _hit_is_table_exact_enough_for_aggregate(prompt_tokens, hit):
            continue
        direct = _render_local_hit_directly(hit)
        if direct:
            return direct

    for hit in hits or []:
        data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
        title = _safe_text(data.get("title") or hit.get("title") or data.get("name"))
        if not title:
            continue
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        raw_kind = _safe_text(data.get("category") or data.get("domain") or payload.get("source_category")).lower()
        raw_domain = _safe_text(data.get("domain") or payload.get("domain")).lower()
        if raw_kind in blocked_kinds or raw_domain in blocked_kinds:
            continue
        title_tokens = _hit_title_focus_tokens(hit)
        # For a plugin-owned table/list question, include records whose title
        # shares the requested item word. If prompt terms are sparse, still let
        # strongly matching curated titles through; the RAG score already put
        # them near the top.
        if prompt_tokens and not (prompt_tokens & title_tokens):
            continue
        key = re.sub(r"\s+", " ", title.lower()).strip()
        if key in seen:
            continue
        seen.add(key)

        record_function = _rag_record_function_name(data, _safe_text(hit.get("file")))
        raw_kind_value = _safe_text(data.get("kind") or hit.get("kind")).lower()
        source_path_l = _safe_text(data.get("source_path") or hit.get("source_path") or _safe_text(hit.get("file"))).lower()
        is_recipe_evidence = record_function == "minecraft.recipe.craft" or raw_domain == "recipe"
        is_generated_item_evidence = (
            raw_kind_value == "related_generated_record"
            or raw_domain in {"loot_table", "worldgen", "configured_feature", "entity_type", "entity_type_tag"}
            or "java_official" in source_path_l
            or "/datagen/" in source_path_l
        )
        if is_recipe_evidence or is_generated_item_evidence:
            item_rows.append((title,))
        else:
            # Curated/checklist records can be excellent direct answers, but as
            # aggregate evidence they often become confusing capability tables
            # (for example rows named "Where To Find Wolf" / "Checklist").
            # Do not expose internal capability buckets as a fake item list.
            kind = _safe_text(data.get("category") or data.get("domain") or payload.get("source_category"))
            support_rows.append((title, kind))
        if len(item_rows) + len(support_rows) >= limit:
            break

    # If generated item records produced the list, keep it as a clean one-column
    # answer for copy/paste into Sheets. Do not expose the internal record type.
    if len(item_rows) >= 2:
        return _tsv_rows(["Item"], item_rows[:limit])
    # Support rows are kept only for debugging/logging context.  If the list was
    # not supported by direct table data or generated item/recipe records, let
    # the normal clarification/fallback path handle it instead of showing users
    # an internal Item/Kind capability table.
    return ""

def _render_local_hit_directly(hit: dict[str, Any]) -> str:
    """Render one retrieved local record as the public answer body."""
    data = hit.get("data") if isinstance(hit.get("data"), dict) else {}
    title = _safe_text(data.get("title") or hit.get("title") or data.get("name") or "Local Answer")
    text = _safe_text(
        data.get("answer_markdown")
        or data.get("grounded_answer")
        or data.get("answer")
        or data.get("text")
        or hit.get("text")
        or _rule_text_from_hit(hit)
    )
    if not text:
        return ""

    record_function = _rag_record_function_name(data, _safe_text(hit.get("file")))
    raw_domain = _safe_text(data.get("domain") or (data.get("data") if isinstance(data.get("data"), dict) else {}).get("domain")).lower()
    if record_function == "minecraft.glossary.explain" and ("source data" in text.lower() or raw_domain == "capability_glossary_entity"):
        return f"I found it:\n\n**{title}**\n\nI found a basic Minecraft data record for this, but not a full guide yet."

    text = _public_friendly_table_text(_strip_user_visible_source_prose(text))
    text = re.sub(r"^#+\s*" + re.escape(title) + r"\s*", "", text, flags=re.IGNORECASE).strip()
    if not text:
        return ""

    table = _markdown_table_to_tsv(text)
    if table:
        return table
    steps = _split_curated_steps(text, title)
    if steps:
        return "\n".join(
            f"- {step}." if not re.search(r"[.!?]$", step) else f"- {step}"
            for step in steps[:14]
        ).strip()
    return text.strip()


def _direct_function_lookup_answer(prompt: str, rag_hits: list[dict[str, Any]], function_filter: str = "") -> str:
    """Return the top matching local record for routed direct lookup functions."""
    if not rag_hits or not _looks_like_direct_function_lookup(prompt, function_filter):
        return ""

    prompt_tokens = _rag_expand_compound_query_tokens(prompt, _tokenize(prompt))
    candidates = []
    for index, hit in enumerate(rag_hits):
        text = _safe_text(hit.get("text") or ((hit.get("data") or {}) if isinstance(hit.get("data"), dict) else {}).get("text"))
        if not text:
            continue
        overlap = _curated_hit_query_overlap(prompt, hit)
        distinctive = len(_rag_distinctive_overlap(prompt_tokens, _tokenize(_curated_hit_metadata_text(hit))))
        # Keep score as a tie-breaker only.  Query/entity overlap should decide
        # between nearby records such as Ender Pearls versus Strongholds.
        retrieval_score = int(float(hit.get("score") or 0)) if str(hit.get("score") or "").replace(".", "", 1).isdigit() else 0
        candidates.append((distinctive, overlap, retrieval_score, -index, hit))
    if not candidates:
        return ""
    candidates.sort(reverse=True)
    answer = _render_local_hit_directly(candidates[0][4])
    if answer:
        first_data = candidates[0][4].get("data") if isinstance(candidates[0][4].get("data"), dict) else {}
        print_log(
            f"[CinterRAG] direct function local answer function={_safe_text(function_filter)!r} "
            f"title={_safe_text(first_data.get('title') or candidates[0][4].get('title'))!r} "
            f"overlap={candidates[0][1]} distinctive={candidates[0][0]}"
        )
    return answer


def build_prompt(prompt: str, messages: list[dict[str, Any]], rag_hits: list[dict[str, Any]], conv: dict[str, Any], cfg: ConvType) -> str:
    history = []
    for msg in (messages or [])[-12:]:
        if not _message_matches_current_conv(msg, cfg):
            continue
        role = _safe_text(msg.get("role"), "user")
        text = _safe_text(msg.get("text") or msg.get("html"))
        if not text:
            continue
        # The browser includes the current user message in its rolling
        # transcript because it renders optimistically before streaming.  Do not
        # feed that same text twice as both history and the active question.
        if role.lower() == "user" and _normalize_prompt_text(text).lower() == _normalize_prompt_text(prompt).lower():
            continue
        history.append(f"{role}: {text}")

    context_lines = []
    for index, hit in enumerate(rag_hits, start=1):
        hit_text = _safe_text(hit.get("text"))
        if hit_text:
            # Keep source IDs in server logs/retrieval objects, but feed the
            # model plain numbered facts.  Small GGUF instruct models sometimes
            # copy bracketed source labels verbatim when those labels appear in
            # the prompt.
            context_lines.append(f"{index}. {hit_text}")
    if context_lines:
        rag_block = "\n\nMemory-bank context, authoritative for this answer:\n" + "\n".join(context_lines)
    else:
        rag_block = "\n\nMemory-bank context: none found."

    history_block = "\n".join(history) if history else "(no same-mode tagged history; answer the current question directly)"
    return (
        f"Current Cinter mode: {cfg.title} ({cfg.conv_type}).\n"
        f"Current game/domain: {cfg.game}.\n"
        "Answering rules:\n"
        "- Use the memory-bank context as the highest-priority source when it is present.\n"
        "- Do not override retrieved context with model memory or previous chat turns.\n"
        "- Ignore any prior conversation from a different game/domain.\n"
        "- Return only the assistant answer, not a continued user/assistant transcript.\n"
        "- Do not include source labels, filenames, line numbers, or bracketed citations in the answer.\n"
        "- If the memory-bank context is missing or irrelevant, say so instead of pretending.\n"
        "- Keep every answer kid-safe: no profanity, sexual content, graphic violence, insults, or adult humor.\n"
        "- Light playful flavor is allowed, but never change facts, quantities, recipes, or safety/grounding.\n"
        "- For Minecraft checklist, cheat-sheet, where-to-find, tame, breed, grow, brew, or fight questions, use concise bullets or markdown tables.\n"
        "- For Minecraft combat questions, answer only as in-game Minecraft strategy.\n"
        "- For Minecraft questions where Java and Bedrock may differ, call out the edition caveat.\n"
        + rag_block
        + "\n\nSame-mode conversation history, lower priority:\n" + history_block
        + "\n\nUser question:\n" + prompt
        + "\n\nFinal assistant answer:"
    )


async def handle_chat_stream(cinter, form: dict[str, str], write_event: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
    prompt = _safe_text(form.get("prompt") or form.get("text"))
    if not prompt:
        raise ValueError("Missing prompt.")
    conv_type = _safe_text(form.get("conv_type"), "CONV-CINTER").upper()
    cfg = conv_type_config(conv_type)
    uci = _safe_text(form.get("conversation_uci") or form.get("uci"))
    conv = None
    if uci:
        if not _uci_matches_conv_type(uci, cfg):
            print_log(f"[CinterBrain] ignoring stale CONV UCI for selected type uci={uci} selected={cfg.conv_type} data={cfg.data_code}")
            uci = ""
        else:
            try:
                conv = load_conversation(uci)
            except Exception as e:
                print_log(f"[CinterBrain] failed loading conversation {uci}: {e!r}; creating replacement working state")
    if not isinstance(conv, dict):
        conv = _default_conversation(cfg.conv_type)

    messages = []
    raw_messages = form.get("messages") or ""
    if raw_messages:
        try:
            decoded = json.loads(raw_messages)
            if isinstance(decoded, list):
                messages = _normalize_incoming_messages(decoded, cfg)
        except Exception:
            messages = []
    if messages:
        conv.setdefault("conversation", {})["messages"] = messages

    original_prompt = prompt
    prompt = _normalize_prompt_text(prompt)

    # Classify pure conversation/control turns before context resolution.
    # Otherwise stale pending choices or active domain targets can rewrite
    # a joke/chat request into a structured lookup before the conversational
    # path gets a chance to answer it.
    raw_pre_context_kind = _conversation_intent_kind(prompt, cfg)
    raw_pre_context_control = raw_pre_context_kind or _looks_like_conversation_control_prompt(prompt) or _is_generic_chat_prompt(prompt)
    if raw_pre_context_control:
        _conversation_state(conv).pop("pending_clarification", None)
        resolved_prompt = prompt
        context_info = {
            "was_resolved": False,
            "resolution_reason": "conversation_control_raw",
            "conversation_intent": raw_pre_context_kind or "control",
        }
    else:
        resolved_prompt, context_info = _resolve_prompt_with_context(prompt, messages, conv, cfg)
        if context_info.get("was_resolved") or resolved_prompt != prompt:
            print_log(
                f"[CinterContext] prompt resolved conv_type={cfg.conv_type} "
                f"reason={context_info.get('resolution_reason','')} "
                f"original={original_prompt[:90]!r} resolved={resolved_prompt[:140]!r}"
            )
    prompt_for_rag = resolved_prompt

    # Update model/rag settings from request form.
    model = conv.setdefault("model", {})
    for src, dst in (("llm_model_runtime", "runtime"), ("llm_model_id", "model_id"), ("llm_model_name", "model_name"), ("llm_model_path", "model_path")):
        if form.get(src):
            model[dst] = form.get(src)
    rag = conv.setdefault("rag", {})
    # The selected CONV type is authoritative for RAG/Data defaults.  A loaded
    # CNTR conversation may have old CFHELP fields; do not let stale fields leak
    # into a CONV-SCRY/YGDB/PTCG chat.  Explicit form values may still override
    # for future custom RAG packs.
    rag["publisher"] = _safe_text(form.get("rag_publisher"), cfg.rag_publisher)
    rag["data"] = _safe_text(form.get("data_code"), cfg.data_code)
    rag["game"] = _safe_text(form.get("game"), cfg.game)
    rag_enabled = str(form.get("rag_enabled", cfg.default_rag_enabled)).lower() not in ("", "0", "false", "no", "off")
    rag["enabled"] = rag_enabled
    if form.get("rag_pack_ids"):
        requested_packs = [p.strip() for p in str(form.get("rag_pack_ids") or "").split(",") if p.strip()]
        legacy_strategy_defaults = {
            "CONV-SCRY": "WIZCST.strategy.v1",
            "CONV-PTCG": "POKEMN.strategy.v1",
            "CONV-YGDB": "KONAMI.strategy.v1",
            "CONV-CINTER": "CFHELP.strategy.v1",
        }
        legacy_default = legacy_strategy_defaults.get(cfg.conv_type)
        if legacy_default and requested_packs == [legacy_default] and cfg.default_pack:
            rag["packs"] = [cfg.default_pack]
            print_log(
                f"[CinterRAG] upgraded legacy default pack conv_type={cfg.conv_type} "
                f"from={legacy_default} to={cfg.default_pack}"
            )
        else:
            rag["packs"] = requested_packs
    else:
        rag["packs"] = [cfg.default_pack] if cfg.default_pack else []

    personality_id = _select_personality_id(form, conv, cfg)
    print_log(f"[CinterPersonality] selected conv_type={cfg.conv_type} personality={personality_id}")

    response_mode = _safe_text(form.get("response_mode"), "auto").lower()
    if response_mode not in ("auto", "llm"):
        raise ValueError(f"Unknown Cinter response mode: {response_mode}")
    model["response_mode"] = response_mode
    if response_mode == "llm" or (cfg.conv_type == "CONV-CINTER" and not rag_enabled):
        rag["enabled"] = False
        # Explicit developer/user selection (or disabled RAG in general Cinter): invoke the selected model, never a
        # scripted reply, retrieval result, or fabricated success fallback.
        await write_event({"type": "status", "text": "generating", "kind": "llm", "rag_skipped": True})
        response = await _plain_chat_answer(original_prompt, cfg, personality_id, conv, form, cinter,
                                            reason="explicit_llm", strict=True)
        await write_event({"type": "text", "text": response, "answer_kind": "llm", "answer_label": "LLM"})
        conv["conv_type"] = cfg.conv_type
        conv.setdefault("title", cfg.title)
        turns = conv.setdefault("conversation", {}).setdefault("messages", [])
        _conversation_state(conv).pop("pending_clarification", None)
        turns.append({"role": "user", "text": original_prompt, "created_at": _now_iso(), "conv_type": cfg.conv_type})
        turns.append({"role": "assistant", "text": response, "created_at": _now_iso(), "conv_type": cfg.conv_type,
                      "answer_kind": "llm", "answer_label": "LLM", "rag_skipped": True})
        conv["summary"] = conv.get("summary") or original_prompt[:140]
        saved = save_conversation(conv, render_card=False)
        await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
        return saved

    # Assistant/meta questions are answered from the raw normalized prompt, not
    # the context-resolved prompt.  This is a hard stop against stale active
    # topics turning "what time is it?" or "can you do anything else?" into a
    # Minecraft RAG query.
    raw_conversation_kind = _conversation_intent_kind(prompt, cfg)
    if _looks_like_bare_list_prompt(prompt):
        response = "Sure — what should the list be about?"
        print_log(f"[CinterConversation] bare list prompt needs topic conv_type={cfg.conv_type} rag_skipped=True")
        await write_event({"type": "status", "text": "clarification", "kind": "missing_topic", "rag_skipped": True})
        await write_event({"type": "text", "text": response, "answer_kind": "clarification", "answer_label": "Needs clarification"})
        now = _now_iso()
        conv["conv_type"] = cfg.conv_type
        conv.setdefault("title", cfg.title)
        conv.setdefault("conversation", {}).setdefault("messages", [])
        _conversation_state(conv).pop("pending_clarification", None)
        _update_conversation_context_state(conv, cfg, original_prompt, prompt, [], response, grounded=False)
        conv["conversation"]["messages"].append({"role": "user", "text": original_prompt, "normalized_text": prompt, "resolved_text": prompt, "created_at": now, "conv_type": cfg.conv_type})
        conv["conversation"]["messages"].append({"role": "assistant", "text": response, "created_at": _now_iso(), "conv_type": cfg.conv_type, "context": {"resolution_reason": "missing_topic", "answer_kind": "clarification"}})
        conv["summary"] = conv.get("summary") or original_prompt[:140]
        saved = save_conversation(conv, render_card=False)
        await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
        return saved

    if raw_conversation_kind or _looks_like_conversation_control_prompt(prompt):
        conversational_response, conversational_kind = _conversation_control_answer(prompt, cfg, personality_id, conv, form=form)
        if not conversational_response and raw_conversation_kind:
            conversational_response, conversational_kind = _conversation_control_answer(original_prompt, cfg, personality_id, conv, form=form)
        if conversational_response:
            print_log(
                f"[CinterConversation] direct conversational answer conv_type={cfg.conv_type} "
                f"kind={conversational_kind} rag_skipped=True raw_prompt=True"
            )
            await write_event({"type": "status", "text": "conversational", "kind": conversational_kind, "rag_skipped": True})
            await write_event({"type": "text", "text": conversational_response, "answer_kind": "conversation", "answer_label": "Cinter"})
            now = _now_iso()
            conv["conv_type"] = cfg.conv_type
            conv.setdefault("title", cfg.title)
            conv.setdefault("conversation", {}).setdefault("messages", [])
            _update_conversation_context_state(conv, cfg, original_prompt, prompt, [], conversational_response, grounded=False)
            conv["conversation"]["messages"].append({"role": "user", "text": original_prompt, "normalized_text": prompt, "resolved_text": prompt, "created_at": now, "conv_type": cfg.conv_type})
            conv["conversation"]["messages"].append({"role": "assistant", "text": conversational_response, "created_at": _now_iso(), "conv_type": cfg.conv_type, "context": {"resolution_reason": "conversation_control_raw", "conversation_intent": conversational_kind}})
            conv["summary"] = conv.get("summary") or original_prompt[:140]
            saved = save_conversation(conv, render_card=False)
            await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
            return saved
        print_log(f"[CinterConversation] control prompt detected but no answer kind={raw_conversation_kind!r} prompt={prompt[:80]!r}")

    # Human correction commands must be captured before RAG retrieval.  If this
    # happens after retrieval/direct-answer routing, a message like
    # "Correction: ..." gets treated as a normal game question and can produce a
    # bogus curated answer instead of a reviewable correction record.
    correction_payload = _correction_command_payload(original_prompt, messages, cfg, conv, rag)
    if correction_payload is not None:
        print_log(f"[CinterCorrection] captured keyword={correction_payload.get('command','correction')} conv_type={cfg.conv_type} game={rag.get('game','')}")
        saved_correction = save_human_correction(correction_payload)
        await write_event({"type": "status", "text": "correction_saved", "path": saved_correction.get("path", "")})

        followup_prompt = _correction_command_followup_prompt(saved_correction.get("record", correction_payload))
        if followup_prompt:
            print_log(f"[CinterCorrection] continuing with corrected prompt={followup_prompt[:100]!r}")
            original_prompt = followup_prompt
            prompt = _normalize_prompt_text(followup_prompt)
            prompt_for_rag = prompt
        else:
            response = _correction_command_confirmation(saved_correction.get("record", correction_payload))
            response = _apply_kid_safe_answer_style(response, cfg, prompt_for_rag, [], clarification=False, personality_id=personality_id, conv=conv, form=form)
            await write_event({"type": "text", "text": response, "answer_kind": "conversation", "answer_label": "Cinter"})

            now = _now_iso()
            conv["conv_type"] = cfg.conv_type
            conv.setdefault("title", cfg.title)
            conv.setdefault("conversation", {}).setdefault("messages", [])
            conv["conversation"]["messages"].append({"role": "user", "text": original_prompt, "normalized_text": prompt, "created_at": now, "conv_type": cfg.conv_type})
            conv["conversation"]["messages"].append({"role": "assistant", "text": response, "created_at": _now_iso(), "conv_type": cfg.conv_type, "correction_path": saved_correction.get("path", "")})
            conv["summary"] = conv.get("summary") or original_prompt[:140]
            saved = save_conversation(conv, render_card=False)
            await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
            return saved

    # Only classify the user's actual turn as conversational control.  The
    # resolved RAG prompt may contain synthetic "Context: ... previous question"
    # metadata, and parsing that text here can misroute real game questions such
    # as "How long does it take to travel 1000 blocks?" as clock questions.
    conversation_control_prompt = _normalize_prompt_text(original_prompt) or original_prompt
    if _is_creative_chat_prompt(conversation_control_prompt):
        response = await _plain_chat_answer(
            original_prompt,
            cfg,
            personality_id,
            conv,
            form,
            cinter,
            reason="creative_chat",
        )
        print_log(f"[CinterConversation] creative prompt routed to plain chat conv_type={cfg.conv_type} rag_skipped=True")
        await write_event({"type": "status", "text": "conversational", "kind": "conversation", "rag_skipped": True})
        await write_event({"type": "text", "text": response, "answer_kind": "conversation", "answer_label": "Cinter"})
        now = _now_iso()
        conv["conv_type"] = cfg.conv_type
        conv.setdefault("title", cfg.title)
        conv.setdefault("conversation", {}).setdefault("messages", [])
        _conversation_state(conv).pop("pending_clarification", None)
        _update_conversation_context_state(conv, cfg, original_prompt, prompt, [], response, grounded=False)
        conv["conversation"]["messages"].append({"role": "user", "text": original_prompt, "normalized_text": prompt, "created_at": now, "conv_type": cfg.conv_type})
        conv["conversation"]["messages"].append({"role": "assistant", "text": response, "created_at": _now_iso(), "conv_type": cfg.conv_type, "context": {"resolution_reason": "creative_chat"}, "rag_skipped": True, "answer_kind": "conversation"})
        conv["summary"] = conv.get("summary") or original_prompt[:140]
        saved = save_conversation(conv, render_card=False)
        await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
        return saved
    conversational_response, conversational_kind = _conversation_control_answer(conversation_control_prompt, cfg, personality_id, conv, form=form)
    if conversational_response:
        print_log(
            f"[CinterConversation] direct conversational answer conv_type={cfg.conv_type} "
            f"kind={conversational_kind} rag_skipped=True cleaned_prompt=True"
        )
        await write_event({"type": "status", "text": "conversational", "kind": conversational_kind, "rag_skipped": True})
        await write_event({"type": "text", "text": conversational_response, "answer_kind": "conversation", "answer_label": "Cinter"})

        now = _now_iso()
        conv["conv_type"] = cfg.conv_type
        conv.setdefault("title", cfg.title)
        conv.setdefault("conversation", {}).setdefault("messages", [])
        _update_conversation_context_state(
            conv, cfg, original_prompt, prompt_for_rag, [], conversational_response, grounded=False
        )
        conv["conversation"]["messages"].append({
            "role": "user",
            "text": original_prompt,
            "normalized_text": prompt,
            "resolved_text": prompt_for_rag,
            "created_at": now,
            "conv_type": cfg.conv_type,
        })
        conv["conversation"]["messages"].append({
            "role": "assistant",
            "text": conversational_response,
            "created_at": _now_iso(),
            "conv_type": cfg.conv_type,
            "context": context_info,
            "conversation_intent": conversational_kind,
            "rag_skipped": True,
        })
        conv["summary"] = conv.get("summary") or original_prompt[:140]
        saved = save_conversation(conv, render_card=False)
        await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
        return saved

    if cfg.conv_type == "CONV-CRFT" and _looks_like_speed_value_prompt(prompt_for_rag):
        response = _speed_values_unavailable_answer(prompt_for_rag, cfg, personality_id, conv)
        print_log(f"[CinterConversation] speed values unavailable conv_type={cfg.conv_type} rag_skipped=True prompt={prompt_for_rag[:100]!r}")
        await write_event({"type": "status", "text": "conversational", "kind": "speed_values_unavailable", "rag_skipped": True, "answer_kind": "conversation", "answer_label": "Cinter"})
        await write_event({"type": "text", "text": response, "answer_kind": "conversation", "answer_label": "Cinter"})
        now = _now_iso()
        conv["conv_type"] = cfg.conv_type
        conv.setdefault("title", cfg.title)
        conv.setdefault("conversation", {}).setdefault("messages", [])
        _update_conversation_context_state(conv, cfg, original_prompt, prompt_for_rag, [], response, grounded=False)
        conv["conversation"]["messages"].append({"role": "user", "text": original_prompt, "normalized_text": prompt, "resolved_text": prompt_for_rag, "created_at": now, "conv_type": cfg.conv_type})
        conv["conversation"]["messages"].append({"role": "assistant", "text": response, "created_at": _now_iso(), "conv_type": cfg.conv_type, "context": {"resolution_reason": "speed_values_unavailable"}, "rag_skipped": True, "answer_kind": "conversation"})
        conv["summary"] = conv.get("summary") or original_prompt[:140]
        saved = save_conversation(conv, render_card=False)
        await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
        return saved

    # Non-RAG cards should not answer unsupported factual/domain questions
    # from model memory. This catches wrong-card selection before the local LLM
    # can invent a Minecraft/TCG/general fact.
    if not rag_enabled and _looks_like_external_fact_prompt(original_prompt, cfg):
        fallback_response, fallback_kind = _conversation_fallback_answer(
            original_prompt,
            cfg,
            personality_id,
            conv,
            reason="selected card has no verified memory-bank data for this fact question",
        )
        print_log(
            f"[CinterConversation] fact prompt routed to conversation fallback "
            f"conv_type={cfg.conv_type} kind={fallback_kind} rag_enabled={rag_enabled} prompt={original_prompt[:100]!r}"
        )
        await write_event({"type": "status", "text": "conversational", "kind": fallback_kind, "rag_skipped": True, "answer_kind": "conversation", "answer_label": "Cinter"})
        await write_event({"type": "text", "text": fallback_response, "answer_kind": "conversation", "answer_label": "Cinter"})
        now = _now_iso()
        conv["conv_type"] = cfg.conv_type
        conv.setdefault("title", cfg.title)
        conv.setdefault("conversation", {}).setdefault("messages", [])
        _update_conversation_context_state(conv, cfg, original_prompt, prompt_for_rag, [], fallback_response, grounded=False)
        conv["conversation"]["messages"].append({"role": "user", "text": original_prompt, "normalized_text": prompt, "resolved_text": prompt_for_rag, "created_at": now, "conv_type": cfg.conv_type})
        conv["conversation"]["messages"].append({"role": "assistant", "text": fallback_response, "created_at": _now_iso(), "conv_type": cfg.conv_type, "context": {"resolution_reason": "wrong_card_or_disabled_rag"}, "rag_skipped": True, "answer_kind": "conversation"})
        conv["summary"] = conv.get("summary") or original_prompt[:140]
        saved = save_conversation(conv, render_card=False)
        await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
        return saved

    print_log(f"[CinterRAG] selected conv_type={cfg.conv_type} enabled={rag_enabled} publisher={rag.get('publisher','')} data={rag.get('data','')} packs={rag.get('packs') or []} game={rag.get('game','')}")
    rag_status = rag_status_response(cfg.conv_type, rag.get("packs") or [], rag.get("game", ""), rag_enabled)

    preliminary_hits: list[dict[str, Any]] = []
    if rag_enabled and rag_status.get("state") == "loaded" and cfg.conv_type == "CONV-CRFT" and not _is_generic_chat_prompt(_strip_synthetic_context(prompt_for_rag) or prompt_for_rag):
        # Broad list/table prompts need enough first-pass evidence to build the
        # answer directly.  Eight hits is fine for a single recipe, but it cuts
        # off lists such as woods/planks/doors before the curated table or full
        # item family can win.
        prelim_limit = 40 if _query_prefers_aggregate_table(_strip_synthetic_context(prompt_for_rag) or prompt_for_rag) else 8
        preliminary_hits = retrieve_rag(prompt_for_rag, rag.get("packs") or [], rag.get("game", ""), limit=prelim_limit, conv_type=cfg.conv_type)

    if rag_enabled and rag_status.get("state") == "loaded" and preliminary_hits:
        low_evidence_response = _low_evidence_non_rag_answer(prompt_for_rag, cfg, personality_id, preliminary_hits)
        if low_evidence_response:
            print_log(f"[CinterConversation] plain chat after low-evidence lookup conv_type={cfg.conv_type} top_score={_top_rag_score(preliminary_hits)} prompt={prompt_for_rag[:100]!r}")
            response = await _plain_chat_answer(
                original_prompt,
                cfg,
                personality_id,
                conv,
                form,
                cinter,
                reason="low_evidence_non_rag",
            )
            await write_event({"type": "status", "text": "conversational", "kind": "conversation", "rag_skipped": True, "answer_kind": "conversation", "answer_label": "Cinter"})
            await write_event({"type": "text", "text": response, "answer_kind": "conversation", "answer_label": "Cinter"})
            now = _now_iso()
            conv["conv_type"] = cfg.conv_type
            conv.setdefault("title", cfg.title)
            conv.setdefault("conversation", {}).setdefault("messages", [])
            _update_conversation_context_state(conv, cfg, original_prompt, prompt_for_rag, preliminary_hits, response, grounded=False)
            conv["conversation"]["messages"].append({"role": "user", "text": original_prompt, "normalized_text": prompt, "resolved_text": prompt_for_rag, "created_at": now, "conv_type": cfg.conv_type})
            conv["conversation"]["messages"].append({"role": "assistant", "text": response, "created_at": _now_iso(), "conv_type": cfg.conv_type, "context": {"resolution_reason": "plain_chat_after_low_evidence", "top_score": _top_rag_score(preliminary_hits)}, "rag_skipped": True, "answer_kind": "conversation"})
            conv["summary"] = conv.get("summary") or original_prompt[:140]
            saved = save_conversation(conv, render_card=False)
            await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
            return saved

    pending_choice = context_info.get("pending_choice") if isinstance(context_info.get("pending_choice"), dict) else {}
    pending_function = _safe_text(context_info.get("resolved_function_name") or pending_choice.get("function_name"))
    pending_title = _safe_text(context_info.get("resolved_title") or pending_choice.get("title"))
    if context_info.get("resolution_reason") in {"pending_clarification", "correction_previous_target"} and pending_function in _CRAFTMASTER_FUNNEL_ORDER and pending_title:
        route_reason = "pending_clarification_choice" if context_info.get("resolution_reason") == "pending_clarification" else "correction_previous_target"
        funnel = {
            "ok": True,
            "enabled": True,
            "function_name": pending_function,
            "function_label": _CRAFTMASTER_FUNCTION_LABELS.get(pending_function, pending_function),
            "subject": pending_title,
            "original_prompt": prompt_for_rag,
            "rewritten_prompt": f"{pending_function}: {pending_title}",
            "confidence": 1.0,
            "scores": {pending_function: 100},
            "route_reason": route_reason,
        }
        prompt_for_rag = funnel["rewritten_prompt"]
        context_info["resolved_prompt"] = prompt_for_rag
        context_info["was_rewritten"] = True
        print_log(
            f"[CinterFunctionFunnel] locked resolved target "
            f"reason={context_info.get('resolution_reason','')} function={pending_function} "
            f"title={pending_title!r} choice={context_info.get('resolved_choice_key','')}"
        )
    else:
        funnel = _rewrite_prompt_to_function(prompt_for_rag, cfg, rag, preliminary_hits)
    context_info["function_funnel"] = funnel
    if funnel.get("enabled"):
        await write_event({
            "type": "status",
            "text": "function_rewrite" if funnel.get("ok") else "function_rewrite_failed",
            "function_funnel": funnel,
            "rewritten_prompt": funnel.get("rewritten_prompt", ""),
            "function_name": funnel.get("function_name", ""),
        })

    if funnel.get("enabled") and not funnel.get("ok"):
        response = _funnel_failure_response(prompt_for_rag, cfg, funnel)
        response = _apply_kid_safe_answer_style(response, cfg, prompt_for_rag, [], clarification=False, personality_id=personality_id, conv=conv, form=form)
        await write_event({"type": "text", "text": response, "answer_kind": "clarification", "answer_label": "Needs clarification"})
        now = _now_iso()
        conv["conv_type"] = cfg.conv_type
        conv.setdefault("title", cfg.title)
        conv.setdefault("conversation", {}).setdefault("messages", [])
        _update_conversation_context_state(
            conv, cfg, original_prompt, prompt_for_rag, [], response, grounded=False
        )
        conv["conversation"]["messages"].append({
            "role": "user",
            "text": original_prompt,
            "normalized_text": prompt,
            "resolved_text": prompt_for_rag,
            "function_rewrite": "",
            "created_at": now,
            "conv_type": cfg.conv_type,
        })
        conv["conversation"]["messages"].append({
            "role": "assistant",
            "text": response,
            "created_at": _now_iso(),
            "conv_type": cfg.conv_type,
            "context": context_info,
            "function_funnel": funnel,
        })
        conv["summary"] = conv.get("summary") or original_prompt[:140]
        saved = save_conversation(conv, render_card=False)
        await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
        return saved

    function_filter = ""
    if funnel.get("enabled") and funnel.get("ok"):
        prompt_for_rag = _safe_text(funnel.get("rewritten_prompt") or prompt_for_rag)
        function_filter = _safe_text(funnel.get("function_name"))
        context_info["resolved_prompt"] = prompt_for_rag
        context_info["was_rewritten"] = True

    if (
        cfg.conv_type == "CONV-CRFT"
        and funnel.get("enabled")
        and funnel.get("ok")
        and funnel.get("route_reason") == "context_followup_top_hit"
        and preliminary_hits
    ):
        context_response = _render_local_hit_directly(preliminary_hits[0])
        if context_response:
            response = _public_friendly_table_text(context_response)
            print_log(f"[CinterRAG] context follow-up rendered from preliminary top hit prompt={original_prompt[:100]!r}")
            await write_event({"type": "text", "text": response, "answer_kind": "verified", "answer_label": "Verified"})
            now = _now_iso()
            conv["conv_type"] = cfg.conv_type
            conv.setdefault("title", cfg.title)
            conv.setdefault("conversation", {}).setdefault("messages", [])
            _update_conversation_context_state(conv, cfg, original_prompt, prompt_for_rag, preliminary_hits, response, grounded=True)
            conv["conversation"]["messages"].append({"role": "user", "text": original_prompt, "normalized_text": prompt, "resolved_text": prompt_for_rag, "function_rewrite": prompt_for_rag, "created_at": now, "conv_type": cfg.conv_type})
            conv["conversation"]["messages"].append({"role": "assistant", "text": response, "created_at": _now_iso(), "conv_type": cfg.conv_type, "rag_sources": preliminary_hits, "context": context_info, "function_funnel": funnel, "answer_kind": "verified"})
            conv["summary"] = conv.get("summary") or original_prompt[:140]
            saved = save_conversation(conv, render_card=False)
            await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
            return saved

    if (
        cfg.conv_type == "CONV-CRFT"
        and funnel.get("enabled")
        and funnel.get("ok")
        and funnel.get("route_reason") == "aggregate_list_from_preliminary_hits"
    ):
        aggregate_response = _aggregate_list_from_hits(_strip_synthetic_context(original_prompt) or prompt_for_rag, preliminary_hits)
        if aggregate_response:
            response = _public_friendly_table_text(aggregate_response)
            print_log(f"[CinterRAG] aggregate list rendered before second-pass retrieve count={len(preliminary_hits)} prompt={original_prompt[:100]!r}")
            await write_event({"type": "text", "text": response, "answer_kind": "verified", "answer_label": "Verified"})
            now = _now_iso()
            conv["conv_type"] = cfg.conv_type
            conv.setdefault("title", cfg.title)
            conv.setdefault("conversation", {}).setdefault("messages", [])
            _update_conversation_context_state(conv, cfg, original_prompt, prompt_for_rag, preliminary_hits, response, grounded=True)
            conv["conversation"]["messages"].append({"role": "user", "text": original_prompt, "normalized_text": prompt, "resolved_text": prompt_for_rag, "function_rewrite": prompt_for_rag, "created_at": now, "conv_type": cfg.conv_type})
            conv["conversation"]["messages"].append({"role": "assistant", "text": response, "created_at": _now_iso(), "conv_type": cfg.conv_type, "rag_sources": preliminary_hits, "context": context_info, "function_funnel": funnel, "answer_kind": "verified"})
            conv["summary"] = conv.get("summary") or original_prompt[:140]
            saved = save_conversation(conv, render_card=False)
            await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
            return saved

    rag_hits = []
    if rag_enabled and rag_status.get("state") == "loaded":
        rag_hits = retrieve_rag(prompt_for_rag, rag.get("packs") or [], rag.get("game", ""), limit=6, function_filter=function_filter, conv_type=cfg.conv_type)
        # If the exact function filter produced no hits, fail closed for the
        # CraftMaster function surface instead of letting a tiny model invent an
        # answer.  The preliminary hits remain in the server log for debugging.
        if not rag_hits and function_filter and cfg.conv_type == "CONV-CRFT":
            print_log(f"[CinterFunctionFunnel] no RAG hits for function={function_filter} rewritten={prompt_for_rag[:120]!r}")
    elif rag_enabled:
        print_log(f"[CinterRAG] retrieve skipped pack_state={rag_status.get('state')} packs={rag.get('packs') or []}")
    if cfg.conv_type == "CONV-CRFT" and preliminary_hits and rag_hits and isinstance(funnel, dict):
        rag_hits = _pin_locked_preliminary_hit(rag_hits, preliminary_hits, funnel)

    rag_status["last_hits"] = len(rag_hits)
    rag["status"] = rag_status
    rag["last_retrieval"] = rag_hits
    rag["last_function_funnel"] = funnel

    weak_lookup_fallback_reason = ""
    if rag_enabled and rag_status.get("state") == "loaded" and rag_hits:
        decline_lookup, decline_reason = _rag_should_decline_weak_lookup(original_prompt, rag_hits, function_filter=function_filter)
        if decline_lookup:
            weak_lookup_fallback_reason = decline_reason or "weak_lookup"
            print_log(
                f"[CinterConversation] fallback after weak lookup conv_type={cfg.conv_type} "
                f"prompt={original_prompt[:100]!r} reason={weak_lookup_fallback_reason}"
            )
            rag_hits = []
            rag_status["last_hits"] = 0
            rag["last_retrieval"] = []

    pending_clarification: dict[str, Any] | None = None
    clarification = None
    if rag_enabled and rag_status.get("state") == "loaded" and not weak_lookup_fallback_reason:
        resolved_from_clarification = context_info.get("resolution_reason") == "pending_clarification"
        if not resolved_from_clarification:
            clarification = _variant_recipe_clarification(original_prompt, rag_hits, funnel, _conversation_state(conv))
            if not clarification:
                clarification = _near_tie_clarification(original_prompt, rag_hits, _conversation_state(conv))
        else:
            print_log(f"[CinterRAG] clarification resolved; suppressing second clarification prompt={prompt_for_rag[:100]!r}")
        if clarification:
            pending_clarification = clarification.get("pending") if isinstance(clarification.get("pending"), dict) else None
            print_log(f"[CinterRAG] clarification options conv_type={cfg.conv_type} hits={len(rag_hits)} prompt={prompt_for_rag[:100]!r}")

    if weak_lookup_fallback_reason:
        selected_packs = list(rag.get("packs") or [])
        response = (
            f"I could not find a confident answer in the selected {cfg.title} memory bank. "
            "Try a more specific question about the same topic."
        )
        print_log(
            f"[CinterConversation] selected-pack insufficient-data conv_type={cfg.conv_type} "
            f"packs={selected_packs} reason={weak_lookup_fallback_reason} alternate_search=False"
        )
        await write_event({"type": "status", "text": "conversational", "kind": "conversation", "rag_skipped": True, "answer_kind": "conversation", "answer_label": "Cinter"})
        await write_event({"type": "text", "text": response, "answer_kind": "conversation", "answer_label": "Cinter"})
        now = _now_iso()
        conv["conv_type"] = cfg.conv_type
        conv.setdefault("title", cfg.title)
        conv.setdefault("conversation", {}).setdefault("messages", [])
        _update_conversation_context_state(conv, cfg, original_prompt, prompt_for_rag, [], response, grounded=False)
        conv["conversation"]["messages"].append({
            "role": "user",
            "text": original_prompt,
            "normalized_text": prompt,
            "resolved_text": prompt_for_rag,
            "function_rewrite": prompt_for_rag,
            "created_at": now,
            "conv_type": cfg.conv_type,
        })
        conv["conversation"]["messages"].append({
            "role": "assistant",
            "text": response,
            "created_at": _now_iso(),
            "conv_type": cfg.conv_type,
            "context": {**context_info, "resolution_reason": "plain_chat_after_weak_lookup"},
            "function_funnel": funnel,
            "rag_skipped": True,
            "answer_kind": "conversation",
        })
        conv["summary"] = conv.get("summary") or original_prompt[:140]
        saved = save_conversation(conv, render_card=False)
        await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
        return saved

    if cfg.conv_type == "CONV-CRFT" and funnel.get("enabled") and funnel.get("ok") and rag_enabled and rag_status.get("state") == "loaded" and not rag_hits:
        aggregate_response = _aggregate_list_from_hits(_strip_synthetic_context(original_prompt) or prompt_for_rag, preliminary_hits)
        if aggregate_response:
            print_log(f"[CinterRAG] aggregate list rendered from preliminary hits count={len(preliminary_hits)} prompt={original_prompt[:100]!r}")
            response = _public_friendly_table_text(aggregate_response)
            await write_event({"type": "text", "text": response, "answer_kind": "verified", "answer_label": "Verified"})
            now = _now_iso()
            conv["conv_type"] = cfg.conv_type
            conv.setdefault("title", cfg.title)
            conv.setdefault("conversation", {}).setdefault("messages", [])
            _update_conversation_context_state(conv, cfg, original_prompt, prompt_for_rag, preliminary_hits, response, grounded=True)
            conv["conversation"]["messages"].append({
                "role": "user",
                "text": original_prompt,
                "normalized_text": prompt,
                "resolved_text": prompt_for_rag,
                "function_rewrite": prompt_for_rag,
                "created_at": now,
                "conv_type": cfg.conv_type,
            })
            conv["conversation"]["messages"].append({
                "role": "assistant",
                "text": response,
                "created_at": _now_iso(),
                "conv_type": cfg.conv_type,
                "rag_sources": preliminary_hits,
                "context": context_info,
                "function_funnel": funnel,
                "answer_kind": "verified",
            })
            conv["summary"] = conv.get("summary") or original_prompt[:140]
            saved = save_conversation(conv, render_card=False)
            await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
            return saved
        no_match_reason = "no_local_match"
        print_log(
            f"[CinterConversation] plain chat after no local match conv_type={cfg.conv_type} "
            f"prompt={original_prompt[:100]!r} function={function_filter!r}"
        )
        response = await _plain_chat_answer(
            original_prompt,
            cfg,
            personality_id,
            conv,
            form,
            cinter,
            reason=no_match_reason,
        )
        await write_event({"type": "status", "text": "conversational", "kind": "conversation", "rag_skipped": True, "answer_kind": "conversation", "answer_label": "Cinter"})
        await write_event({"type": "text", "text": response, "answer_kind": "conversation", "answer_label": "Cinter"})
        now = _now_iso()
        conv["conv_type"] = cfg.conv_type
        conv.setdefault("title", cfg.title)
        conv.setdefault("conversation", {}).setdefault("messages", [])
        _update_conversation_context_state(conv, cfg, original_prompt, prompt_for_rag, [], response, grounded=False)
        conv["conversation"]["messages"].append({
            "role": "user",
            "text": original_prompt,
            "normalized_text": prompt,
            "resolved_text": prompt_for_rag,
            "function_rewrite": prompt_for_rag,
            "created_at": now,
            "conv_type": cfg.conv_type,
        })
        conv["conversation"]["messages"].append({
            "role": "assistant",
            "text": response,
            "created_at": _now_iso(),
            "conv_type": cfg.conv_type,
            "context": {**context_info, "resolution_reason": no_match_reason},
            "function_funnel": funnel,
            "rag_skipped": True,
            "answer_kind": "conversation",
        })
        conv["summary"] = conv.get("summary") or original_prompt[:140]
        saved = save_conversation(conv, render_card=False)
        await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
        return saved

    augmented = build_prompt(prompt_for_rag, conv.get("conversation", {}).get("messages", []), rag_hits, conv, cfg)
    if rag_enabled and not rag_hits and rag_status.get("state") in ("missing", "empty"):
        augmented += "\n\nMemory-bank status: " + _safe_text(rag_status.get("message")) + "\nDo not claim memory-bank facts were found."
    system_prompt = _safe_text((conv.get("brain") or {}).get("system_prompt"), cfg.system_prompt)

    # CinterSpeak's strict text contract reads prompt/model fields from cf.form.
    # Resolve the installed manifest here as well as in the UI, so Cinter can
    # still run if the browser did not load a model list yet.
    cinter.form = dict(form)
    cinter.form["prompt"] = augmented
    _apply_text_model_contract(cinter, cinter.form, cfg.conv_type, model)

    await write_event({"type": "status", "text": "retrieved", "rag_hits": len(rag_hits), "rag_status": rag_status, "model": model.get("model_name") or model.get("model_id")})
    direct_response = ""
    grounded_model_response = False
    if clarification:
        response = _safe_text(clarification.get("text"))
        print_log("[CinterRAG] clarification shown via yellow badge; visible prose kept minimal")
    else:
        direct_response = _direct_curated_answer(prompt_for_rag, rag_hits, cfg)
        if not direct_response:
            direct_response = _direct_function_lookup_answer(prompt_for_rag, rag_hits, function_filter=function_filter)
    if direct_response:
        direct_title = ""
        if rag_hits:
            first_data = rag_hits[0].get("data") if isinstance(rag_hits[0].get("data"), dict) else {}
            direct_title = _safe_text(first_data.get("title") or first_data.get("name"))
        print_log(f"[CinterRAG] direct curated plugin answer conv_type={cfg.conv_type} hits={len(rag_hits)} title={direct_title!r}")
        response = direct_response
    elif not clarification:
        response = await processPromptText(augmented, cinter, "local", system_prompt=system_prompt, be_silent=True,
                                           rag_query=prompt_for_rag,
                                           rag_sources=tuple(_safe_text(hit.get("text")) for hit in rag_hits if _safe_text(hit.get("text"))),
                                           conversation_mode="grounded")
        response = _clean_model_response(response)
        ok, reason = _verify_rag_grounded_answer(response, rag_hits, prompt=prompt_for_rag, cfg=cfg)
        grounded_model_response = bool(ok and rag_hits)
        if not ok:
            print_log(f"[CinterRAG] draft failed grounding reason={reason}")
            response = _insufficient_local_answer(prompt_for_rag, rag_hits, reason=reason)
        else:
            response = _ground_short_rag_response(response, rag_hits, prompt=prompt_for_rag, cfg=cfg)
    response = _public_friendly_table_text(_strip_user_visible_source_prose(response))
    response = _apply_kid_safe_answer_style(response, cfg, prompt_for_rag, rag_hits, clarification=bool(clarification), personality_id=personality_id, conv=conv, form=form)
    answer_kind = "clarification" if clarification else ("verified" if (direct_response or grounded_model_response) else "conversation")
    answer_label = "Needs clarification" if answer_kind == "clarification" else ("Verified" if answer_kind == "verified" else "Cinter")
    await write_event({"type": "text", "text": response, "answer_kind": answer_kind, "answer_label": answer_label})

    now = _now_iso()
    conv["conv_type"] = cfg.conv_type
    conv.setdefault("title", cfg.title)
    conv.setdefault("conversation", {}).setdefault("messages", [])
    _update_conversation_context_state(
        conv,
        cfg,
        original_prompt,
        prompt_for_rag,
        rag_hits,
        response,
        grounded=bool((direct_response or grounded_model_response) and not clarification),
    )
    if pending_clarification:
        _conversation_state(conv)["pending_clarification"] = pending_clarification
    conv["conversation"]["messages"].append({
        "role": "user",
        "text": original_prompt,
        "normalized_text": prompt,
        "resolved_text": prompt_for_rag,
        "function_rewrite": _safe_text((context_info.get("function_funnel") or {}).get("rewritten_prompt")),
        "function_name": _safe_text((context_info.get("function_funnel") or {}).get("function_name")),
        "created_at": now,
        "conv_type": cfg.conv_type,
    })
    conv["conversation"]["messages"].append({
        "role": "assistant",
        "text": response,
        "created_at": _now_iso(),
        "conv_type": cfg.conv_type,
        "rag_sources": rag_hits,
        "context": context_info,
        "function_funnel": context_info.get("function_funnel") or {},
        "answer_kind": answer_kind,
    })
    conv["summary"] = conv.get("summary") or original_prompt[:140]
    saved = save_conversation(conv, render_card=False)
    await write_event({"type": "conversation", "conversation": _conversation_summary(saved)})
    return saved


def _conversation_summary(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "uci": data.get("uci", ""),
        "title": data.get("title", ""),
        "summary": data.get("summary", ""),
        "conv_type": data.get("conv_type", "CONV-CINTER"),
        "updated_at": data.get("updated_at", ""),
        "card_path": data.get("card_path", ""),
        "card_uri": data.get("card_uri") or _conversation_card_uri(data.get("uci", "")),
        "json_path": data.get("json_path", ""),
        "rag": data.get("rag", {}),
        "state": (data.get("conversation") or {}).get("state", {}) if isinstance(data.get("conversation"), dict) else {},
    }


def handle_json_action(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    action = _safe_text(action)
    payload = payload or {}
    if action == "create":
        return {"ok": True, "conversation": _conversation_summary(create_conversation(payload.get("conv_type", "CONV-CINTER"), payload.get("title", "")))}
    if action == "save":
        conv_payload = payload.get("conversation") if isinstance(payload.get("conversation"), dict) else payload
        render_card = not bool(payload.get("mirror_only") or payload.get("working_json_only"))
        return {"ok": True, "conversation": _conversation_summary(save_conversation(conv_payload, render_card=render_card))}
    if action == "load":
        return {"ok": True, "conversation": load_conversation(payload.get("uci", ""))}
    if action == "list":
        return {"ok": True, "conversations": list_conversations(int(payload.get("limit") or 50))}
    if action in ("models", "models.list"):
        return model_manifest_response(payload.get("conv_type", "CONV-CINTER"))
    if action == "delete":
        return delete_conversation(payload.get("uci", ""))
    if action == "export":
        data = load_conversation(payload.get("uci", ""))
        return {"ok": True, "uci": data.get("uci", ""), "card_path": data.get("card_path", "")}
    if action == "rag.pack.list":
        return {"ok": True, "packs": discover_rag_packs()}
    if action == "rag.status":
        return rag_status_response(
            payload.get("conv_type", "CONV-CINTER"),
            payload.get("pack_ids") or payload.get("packs") or [],
            payload.get("game", ""),
            payload.get("enabled", None),
        )
    if action == "rag.retrieve":
        return {"ok": True, "hits": retrieve_rag(payload.get("query", ""), payload.get("pack_ids") or payload.get("packs") or [], payload.get("game", ""), int(payload.get("limit") or 6), payload.get("function_filter", ""), conv_type=payload.get("conv_type", "CONV-CINTER"))}
    if action in ("feedback.vote", "feedback.save", "vote"):
        return save_response_feedback(payload)
    if action in ("feedback.correct", "correction.save", "correction.create", "correct"):
        return save_human_correction(payload)
    if action in ("feedback.list",):
        return list_response_feedback(int(payload.get("limit") or 200))
    if action in ("correction.list",):
        return list_human_corrections(int(payload.get("limit") or 200))
    return {"ok": False, "error": f"Unknown Cinter action: {action}"}
