#!/usr/bin/env python3
"""Acquire and prove deterministic command-stream solutions for curated IF baselines.

The executable Solution format is deliberately tiny: one literal game command per
line.  This maintainer stage imports four independently verified public command
streams, replays them against *CinterForge's own staged story runtimes* from a
clean VM, and publishes only streams that reproduce the expected completed score.

This is not the exploratory solver.  No graph frontier, specialist, pathfinder,
or historical state is involved.  The story interpreter is the only authority:
commands are fed in order and a stream is accepted only if the packaged runtime
itself reaches the expected winning score/end state.
"""
from __future__ import annotations

from ..engine.process_launch import launch_process

import argparse
import ast
import os
import select
import subprocess
import time
import queue
import threading

if os.name != "nt":
    import pty
    import termios
else:
    pty = None
    termios = None
import hashlib
import json
import re
import shutil
import sys
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
SERVER_DIR = SCRIPT_DIR.parents[2]
REPO_ROOT_DEFAULT = SERVER_DIR.parent
for candidate in (str(SERVER_DIR), str(REPO_ROOT_DEFAULT)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

import importlib  # noqa: E402
from cf.ifserver.engine.build_layout import builds_root

_if_core = importlib.import_module("cf.ifserver.engine.core")

STARTER_PAYLOAD_FOLDER = "Interactive Fiction Starter Pack"
Z_SUFFIXES = {".z1", ".z2", ".z3", ".z4", ".z5", ".z6", ".z7", ".z8", ".zblorb", ".zlb"}
USER_AGENT = "CinterForge-InteractiveFiction-SolutionVerifier/1.0"
REPLAY_CACHE_SCHEMA = "4"


from cf.ifserver.engine.build_layout import if_browser_code_root

def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validation_fingerprint(repo_root: Path, target: SolutionTarget) -> dict[str, str]:
    """Fingerprint story-specific inputs for a deterministic replay proof.

    Shared verifier edits do not invalidate every already-proven story during
    maintainer iteration.  REPLAY_CACHE_SCHEMA is the explicit invalidation
    switch for genuinely shared replay-contract changes; --force remains the
    exhaustive regression path.
    """
    payload_root = builds_root(repo_root) / "InteractiveFiction" / "Intermediates" / "ProductStaging" / STARTER_PAYLOAD_FOLDER
    runtime = _runtime_for(payload_root, target)
    source_text = _solution_source_text(repo_root, target)

    # Hash only Device implementations actually referenced by this target.
    # A Zork III Old Man change must not invalidate Zork I/II/CCA proofs.
    device_digest = hashlib.sha256()
    rule_values: list[Any] = []
    for field_name, value in vars(target).items():
        if field_name.startswith("runtime_") and field_name.endswith("_rules"):
            rule_values.extend(value or ())
    modules: set[str] = set()
    for rule in rule_values:
        module_name = getattr(type(rule), "__module__", "")
        if module_name.startswith("cf.ifserver.model.devices."):
            modules.add(module_name)
    for module_name in sorted(modules):
        module = importlib.import_module(module_name)
        path = Path(module.__file__).resolve()
        device_digest.update(module_name.encode("utf-8"))
        device_digest.update(b"\0")
        device_digest.update(path.read_bytes())
        device_digest.update(b"\0")

    backend = str(os.environ.get("CINTERFORGE_IF_ZMACHINE_BACKEND") or "javascript").strip().casefold()
    if backend not in {"bocfel", "javascript"}:
        raise RuntimeError(f"unsupported Solution validation backend: {backend}")
    backend_digest = hashlib.sha256()
    if backend == "bocfel":
        from cf.ifserver.maintenance.install.bocfel_wasm_install import bocfel_wasm_web_root
        backend_root = bocfel_wasm_web_root(repo_root)
        backend_files = tuple(backend_root / name for name in ("bocfel.js", "bocfel.wasm", "asyncglk.js"))
    else:
        backend_root = if_browser_code_root(repo_root) / "Libs" / "ZMachine" / "dist"
        backend_files = (SCRIPT_DIR / "zmachine_browser_stdio.py",) + tuple(sorted(backend_root.rglob("*.js")))
    if not backend_files:
        raise RuntimeError(f"{backend} validation dependencies are missing under {backend_root}")
    for path in backend_files:
        if not path.is_file():
            raise RuntimeError(f"{backend} validation dependency missing: {path}")
        backend_digest.update(str(path.relative_to(repo_root) if path.is_relative_to(repo_root) else path.name).encode("utf-8"))
        backend_digest.update(b"\0")
        backend_digest.update(path.read_bytes())
        backend_digest.update(b"\0")

    target_json = json.dumps(asdict(target), sort_keys=True, separators=(",", ":"), default=str)
    payload = {
        "cache_schema": REPLAY_CACHE_SCHEMA,
        "backend": backend,
        "runtime_sha256": _sha256_file(runtime),
        "solution_source_sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
        "target_contract_sha256": hashlib.sha256(target_json.encode("utf-8")).hexdigest(),
        "target_devices_sha256": device_digest.hexdigest(),
        "backend_runtime_sha256": backend_digest.hexdigest(),
    }
    payload["fingerprint_sha256"] = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return payload


def _replay_cache_root(repo_root: Path) -> Path:
    return builds_root(repo_root) / "InteractiveFiction" / "Intermediates" / "SolutionReplayCache"


def _project_validation_root(repo_root: Path, story_id: str) -> Path:
    from cf.ifserver.data.project_paths import project_validation_root
    from cf.ifserver.data.project_paths import story_root
    return project_validation_root(story_root() / story_id)


def _cached_validation(repo_root: Path, output_root: Path, target: SolutionTarget) -> tuple[dict[str, Any] | None, dict[str, str], Path | None]:
    current = _validation_fingerprint(repo_root, target)
    candidates = (
        _replay_cache_root(repo_root) / target.story_id,
        _project_validation_root(repo_root, target.story_id) / "Solution",
        output_root / target.story_id,
    )
    for target_root in candidates:
        metadata_path = target_root / "solution.json"
        required = (
            metadata_path,
            target_root / "solution.commands",
            target_root / "solution.transcript.txt",
            target_root / "verified_replay.jsonl",
        )
        if not all(path.is_file() for path in required):
            continue
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(metadata, dict) or not metadata.get("validated"):
            continue
        previous = metadata.get("validation_fingerprint")
        if not isinstance(previous, dict):
            continue
        if str(previous.get("fingerprint_sha256") or "") != current["fingerprint_sha256"]:
            continue
        return metadata, current, target_root
    return None, current, None


def _store_replay_cache(repo_root: Path, story_id: str, source: Path) -> None:
    """Persist each passing story immediately, even if a later story fails."""
    cache_root = _replay_cache_root(repo_root)
    cache_root.mkdir(parents=True, exist_ok=True)
    destination = cache_root / story_id
    staging = cache_root / f".{story_id}.staging"
    shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(source, staging)
    if destination.exists():
        shutil.rmtree(destination)
    staging.replace(destination)


# Boss runtime policies are Device behaviors, not a separate ontology.  The
# maintainer replay harness imports the same concrete Device modules used by
# live ifplayer so taxonomy moves cannot silently leave --update-data testing a
# dead compatibility package.
_boss_registry = importlib.import_module("cf.ifserver.model.devices.core.boss_registry")
RuntimeCombatRule = importlib.import_module("cf.ifserver.model.devices.natural.people.rogue").RuntimeCombatRule
RuntimeHoodedFigureRule = importlib.import_module("cf.ifserver.model.devices.natural.people.hooded_figure").RuntimeHoodedFigureRule
RuntimeCarouselRule = importlib.import_module("cf.ifserver.model.devices.mechanical.vehicles.carousel").RuntimeCarouselRule
RuntimeGhostRule = importlib.import_module("cf.ifserver.model.devices.natural.people.ghost").RuntimeGhostRule
RuntimeMazeRule = importlib.import_module("cf.ifserver.model.devices.mechanical.machines.baseball_diamond").RuntimeMazeRule
RuntimeRobotRule = importlib.import_module("cf.ifserver.model.devices.natural.people.robot").RuntimeRobotRule
RuntimePrincessRule = importlib.import_module("cf.ifserver.model.devices.natural.people.princess").RuntimePrincessRule
RuntimeWizardRule = importlib.import_module("cf.ifserver.model.devices.natural.people.wizard").RuntimeWizardRule
RuntimeBankRule = importlib.import_module("cf.ifserver.model.devices.mechanical.containers.bank").RuntimeBankRule
RuntimeBalloonRule = importlib.import_module("cf.ifserver.model.devices.mechanical.vehicles.balloon_boss").RuntimeBalloonRule
RuntimeEarthquakeRule = importlib.import_module("cf.ifserver.model.devices.natural.nature.earthquake").RuntimeEarthquakeRule
RuntimeOldManRule = importlib.import_module("cf.ifserver.model.devices.natural.people.old_man").RuntimeOldManRule


@dataclass(frozen=True)
class SolutionTarget:
    alias: str
    story_id: str
    title: str
    source_url: str
    expected_commands: int
    expected_score: int
    random_seed: int
    source_random_seed: int | None = None
    source_format: str = "plain_commands"
    source_key: str = ""
    expected_runtime_markers: tuple[str, ...] = ()
    runtime_command_rewrites: tuple[tuple[str, str], ...] = ()
    # Some verified walkthroughs intentionally repeat the same command while
    # waiting for a probabilistic combat outcome.  These rewrites preserve that
    # repetition while still pinning the exact upstream occurrence count so
    # source drift fails loudly.  Each entry is (source, runtime, expected_count).
    runtime_command_rewrite_all: tuple[tuple[str, str, int], ...] = ()
    # Zero-based source-program edits are intentionally separate from textual
    # rewrites because some public walkthroughs contain repeated navigation
    # commands that are explicitly optional for variant-dependent maze exits.
    # The index is 1-based in target declarations/logs for human readability.
    runtime_command_deletions: tuple[tuple[int, str], ...] = ()
    # Runtime-only command insertions are narrow, provenance-bearing route
    # adaptations.  Each entry is (unique anchor command, commands inserted
    # immediately after it).  They are used when the exact staged runtime can
    # make a public walkthrough safer/more deterministic without changing any
    # puzzle semantics -- for example, banking a treasure before a known random
    # pirate window.
    runtime_command_insertions: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # Positional insertions are reserved for runtime adaptations whose anchor
    # command is not unique. Each entry names the one-based command position
    # after all rewrite/deletion/unique-anchor edits, the literal command that
    # must be there, and commands to insert immediately after it.
    runtime_command_index_insertions: tuple[tuple[int, str, tuple[str, ...]], ...] = ()
    runtime_command_index_rewrites: tuple[tuple[int, str, str], ...] = ()
    # Some story actions may open a non-parser prompt.  A target can ask the
    # verifier to stop immediately after selected commands and print the exact
    # story response before any guessed answer or following Solution command is
    # consumed.  This is maintainer instrumentation, not solver knowledge.
    prompt_probe_after_commands: tuple[str, ...] = ()
    # Conditional story-side input belongs to the triggering parser command,
    # not to the baseline Solution program counter.  Each tuple is
    # (trigger command, prompt regex, response).
    runtime_conditional_responses: tuple[tuple[str, str, str], ...] = ()
    # Random story events can also require literal parser commands without
    # advancing the baseline Solution program counter.  Each tuple is
    # (event response regex, commands).  These are target-specific replay
    # branches proved against the exact staged runtime, not generic solver
    # knowledge.
    runtime_event_responses: tuple[tuple[str, tuple[str, ...]], ...] = ()
    runtime_event_retries: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # Combat duration is runtime state, not a fixed walkthrough command count.
    # A target can replace repeated source attacks with one baseline trigger and
    # a bounded reactive loop that owns retries/recovery until victory or death.
    runtime_combat_rules: tuple[RuntimeCombatRule, ...] = ()
    runtime_hooded_figure_rules: tuple[RuntimeHoodedFigureRule, ...] = ()
    runtime_carousel_rules: tuple[RuntimeCarouselRule, ...] = ()
    runtime_acquire_rules: tuple[RuntimeGhostRule, ...] = ()
    runtime_maze_rules: tuple[RuntimeMazeRule, ...] = ()
    runtime_robot_rules: tuple[RuntimeRobotRule, ...] = ()
    runtime_princess_rules: tuple[RuntimePrincessRule, ...] = ()
    runtime_wizard_rules: tuple[RuntimeWizardRule, ...] = ()
    runtime_bank_rules: tuple[RuntimeBankRule, ...] = ()
    runtime_balloon_rules: tuple[RuntimeBalloonRule, ...] = ()
    runtime_earthquake_rules: tuple[RuntimeEarthquakeRule, ...] = ()
    runtime_old_man_rules: tuple[RuntimeOldManRule, ...] = ()
    runtime_event_nonfatal_reasons: tuple[str, ...] = ()
    # A recoverable random event may invalidate later baseline commands until
    # the walkthrough reaches its built-in recovery phase.  Each tuple is
    # (event reason, baseline commands to suppress while that event state is
    # active).  Suppression happens before commands are sent, preserving the
    # invariant that the executed Solution stream contains no known failures.
    runtime_event_command_suppressions: tuple[tuple[str, tuple[str, ...]], ...] = ()
    replay_seed_candidates: tuple[int, ...] = ()
    # Some authored regression programs intentionally prove a semantic ending
    # without collecting the story's maximum possible score.  When present,
    # these exact output markers are the completion contract; legacy targets
    # continue to use expected_score exactly as before.
    expected_completion_markers: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReplayStep:
    """One literal interpreter input and the complete response it produced."""

    kind: str
    command: str
    response: str
    baseline_index: int | None = None
    terminal: bool = False
    next_input_marker: str | None = None


@dataclass(frozen=True)
class ReplayResult:
    transcript: str
    commands_sent: int
    terminal_reason: str | None
    last_response: str
    command_transcript: tuple[ReplayStep, ...] = ()


# ZWalker is used only as a maintainer bootstrap source.  These command streams
# are independently replayed against CinterForge's own curated story files before
# being accepted.  They are intentionally kept out of source-controlled runtime
# data: --update-data re-acquires/proves them and records provenance in Builds/.
TARGETS: tuple[SolutionTarget, ...] = (
    SolutionTarget(
        alias="cca",
        story_id="STORY-Colossal-Cave-Adventure",
        title="Colossal Cave Adventure",
        # Jericho's Advent entry is for Graham Nelson's Advent.z5, the same
        # NELS0350 Release 9 / Serial 060321 game family staged by CinterForge.
        # The previous ZWalker source was for Jesse McGrew's different ZILF V3
        # port (Release 1 / Serial 151001), so replaying it against NELS0350
        # could never be a valid deterministic proof even with the same score.
        source_url="https://raw.githubusercontent.com/microsoft/jericho/master/jericho/game_info.py",
        expected_commands=0,
        expected_score=350,
        # Runtime calibration against CinterForge's exact staged NELS0350 build
        # showed seed 2 can consume the entire imported command program.  This
        # is deliberately separate from Jericho's source/emulator seed below.
        random_seed=2,
        source_random_seed=5,
        source_format="jericho_game_info",
        source_key="advent",
        expected_runtime_markers=("Release 9", "Serial number 060321"),
        # NELS0350 differs from Jericho's Advent walkthrough at the troll.
        # Exact replay proves bare THROW EGGS is directionless here and answers
        # "Futile."  The Release 9 troll handles ThrowAt/Give only when the troll
        # is the explicit recipient, so target it directly.
        runtime_command_rewrites=(
            ("GIVE EGGS", "THROW EGGS AT TROLL"),
            ("POUR WATER ON PLANT", "WATER PLANT"),
            ("POUR WATER ON BEANSTALK", "WATER BEANSTALK"),
        ),
        # Jericho/Wheeler explicitly says the Swiss Cheese -> Oriental Room
        # NW may need to be repeated.  Remove the source walkthrough's fixed
        # second NW from the baseline program; the runtime Maze Boss below now
        # owns however many NW attempts the live VM actually requires.  Once
        # Oriental Room is observed, the following source command N is the
        # correct continuation.
        runtime_command_deletions=((40, "YES"), (54, "NW"), (205, "THROW AXE AT DWARF")),
        # Seed-2 replay proves the Persian rug is acquired successfully and then
        # exposed to the random pirate five moves later.  Most other treasures
        # in this walkthrough are already banked promptly after their final
        # puzzle use.  The rug is the exception, so make a short deterministic
        # round trip back through Y2, bank it in the building, return to the
        # Secret Canyon, and resume the original route.  Y2's proven building
        # shortcut is PLUGH (not XYZZY, which belongs to the Debris Room route).
        runtime_command_insertions=(
            (
                "GET RUG",
                ("E", "E", "N", "N", "PLUGH", "DROP RUG",
                 "PLUGH", "S", "S", "SW", "W"),
            ),
        ),
        # The imported walkthrough picks up the empty bottle in the Building
        # and does not fill it before the first plant watering.  Exact replay
        # proves that WATER PLANT therefore answers "The bottle is empty." and
        # leaves the plant tiny.  Fill the bottle immediately after the opening
        # GET ALL while we are already at the spring.  That water survives until
        # the first WATER PLANT.  The later Building FILL BOTTLE supplies the
        # second dose for WATER BEANSTALK; the East-Pit refill after that is oil.
        runtime_command_index_insertions=((2, "GET ALL", ("FILL BOTTLE",)),),
        # Do not inject an extra watering immediately before the climb.  With
        # the opening refill above, the baseline's two watering commands now
        # perform the intended two growth stages in order.
        # Exact Release 9 / 060321 replay proved that KILL DRAGON opens the
        # story-side prompt "With what? Your bare hands?".  Jericho's following
        # YES is therefore not a normal parser command: attach it to KILL DRAGON
        # and remove the standalone YES from the baseline program.
        runtime_conditional_responses=((
            "KILL DRAGON",
            r"With what\?\s*Your bare hands\?",
            "YES",
        ),),
        # NELS0350's first dwarf encounter is a two-turn random event.  Merely
        # appearing is not a failure: on a later turn the first dwarf throws
        # the unique dwarvish axe, misses, and runs away.  Acquire that axe
        # immediately before resuming the baseline.  Once the axe has been
        # introduced, later knife-miss events are answered by attacking the
        # present dwarf and recovering the axe before continuing.
        runtime_event_responses=(
            (
                r"The dwarf throws a nasty little axe at you,\s*misses,\s*curses, and runs away\.",
                ("GET AXE",),
            ),
            (
                r"The dwarf throws a nasty little knife at you,\s*but misses!",
                ("THROW AXE AT DWARF", "GET AXE"),
            ),
        ),
        runtime_event_retries=((
            r"Missed!\s*The little dwarf dodges out of the way of the axe\.",
            ("THROW AXE AT DWARF", "GET AXE"),
        ),),
        runtime_event_nonfatal_reasons=("random_event:dwarf_unhandled",),
        # Pirate theft moves treasure to the pirate's maze chest; the baseline
        # later reaches that chest, GET ALL recovers it, and a later Building
        # DROP ALL banks it.  Commands that assume a stolen treasure is still at
        # its pre-theft location (GET VASE) or still carried for an earlier bank
        # (DROP VASE / DROP EMERALD / DROP RUG) are stale on that branch.  Suppress
        # only those
        # commands; the walkthrough's existing chest recovery remains authoritative.
        # Seed-2 Bocfel replay is deterministic: the pirate fires immediately
        # after the Oriental Room dwarf's GET AXE, taking the visible vase before
        # baseline GET VASE.
        runtime_event_command_suppressions=((
            "random_event:pirate_theft",
            ("GET VASE", "DROP VASE", "DROP EMERALD", "DROP RUG"),
        ),),
        # Swiss Cheese -> Oriental Room is itself a stochastic-navigation
        # transition.  The imported walkthrough documents that NW may need to
        # be repeated; a resumed/live VM can therefore remain in Swiss Cheese
        # after the first attempt even when update-data's proof run crossed on
        # attempt one.  Park Solution PC 64, let the existing Maze Boss own NW
        # retries, and consume that one baseline movement only when Oriental
        # Room is actually observed.
        runtime_maze_rules=(
            RuntimeMazeRule(
                name="Swiss Cheese oriental passage",
                trigger_baseline_index=64,
                trigger_command="NW",
                target_context_pattern=r"(?im)^\s*Oriental Room\s*$",
                probe_commands=("NW",),
                suppress_baseline_count=1,
                max_attempts=64,
            ),
        ),
        # Jericho's seed is interpreted by Jericho's own Z-machine.  Frotz's
        # seeded RNG is deterministic too, but the integer need not map to the
        # same random-event sequence.  Normal --update-data uses only random_seed
        # so maintenance is a single deterministic regression replay.  The wider
        # set is available only through explicit --calibrate-seeds diagnostics.
        replay_seed_candidates=tuple(range(1, 33)),
    ),
    SolutionTarget(
        alias="zork1",
        story_id="STORY-Zork-I-The-Great-Underground-Empire",
        title="Zork I: The Great Underground Empire",
        source_url="https://raw.githubusercontent.com/avwohl/zwalker/main/walkthroughs/zork1_verified_350.txt",
        expected_commands=431,
        expected_score=350,
        random_seed=3,
        # The verified source uses the abbreviated command ``launch`` after
        # entering the inflated boat.  CinterForge's exact staged Zork I
        # runtime asks "What do you want to launch?", so make the intended
        # direct object explicit rather than consuming the next walkthrough
        # command as a clarification answer.
        #
        # Zork combat is a reactive VM episode, not a fixed number of parser
        # commands.  More importantly, this exact dfrotz seed proves that
        # entering the thief's Treasure Room and attacking there is fatal before
        # a retry loop can react: he lands an entry blow and then kills the
        # player on the first exchange.  Keep the verified puzzle route, but
        # move only the combat episode one room earlier into the cleared Cyclops
        # Room.  The runtime waits there for the wandering thief, engages him
        # when his arrival text appears.  The sword is retained as the proximity
        # warning system, but the fight itself uses the nasty knife: Zork I's
        # combat table explicitly declares KNIFE as the best weapon against the
        # Thief.  Only after victory does the replay go UP to collect the
        # Treasure Room contents.
        #
        # All seven source knife attacks are still provenance-checked by the
        # literal positional deletions below, then removed from the baseline so
        # the runtime combat episode owns the variable number of attack turns.
        # The source UP into the hostile Treasure Room is removed with them.
        # A precise indexed insertion installs WAIT (the encounter trigger),
        # then drops the sword after combat victory before continuing UP.  The
        # sword exists here only because the ambush needs its proximity warning;
        # the verified walkthrough had already dropped it in the Living Room.
        # Releasing it immediately after the thief dies restores the source
        # route's inventory pressure so TAKE CANARY and the later TAKE CANDLES
        # remain valid.  The combat loop blocks all post-WAIT baseline commands
        # until victory, so DROP SWORD cannot run while the thief is alive.
        # This is runtime adaptation around stochastic combat, not solver knowledge.
        runtime_command_rewrites=(("launch", "launch boat"),),
        # The walkthrough contains five literal troll attacks.  Combat length is
        # RNG/state dependent, and the Zork I source explicitly makes an
        # unconscious troll non-blocking (all passages open).  Let the shared
        # reactive combat controller own this episode instead of requiring the
        # fifth swing.  The first baseline attack is the trigger; on observed
        # death/incapacitation the remaining four fixed attacks are suppressed.
        # If the combat table actually disarms the player, recover the sword
        # before continuing the episode.
        runtime_command_deletions=(
            (142, "up"),
            (143, "kill thief with knife"),
            (144, "kill thief with knife"),
            (145, "kill thief with knife"),
            (146, "kill thief with knife"),
            (147, "kill thief with knife"),
            (148, "kill thief with knife"),
            (149, "kill thief with knife"),
        ),
        runtime_command_insertions=(("put trident in case", ("take sword",)),),
        runtime_command_index_insertions=((142, "se", ("wait", "drop sword", "up")),),
        runtime_combat_rules=(
            RuntimeCombatRule(
                trigger_command="kill troll with sword",
                trigger_baseline_index=30,
                attack_command="kill troll with sword",
                victory_pattern=(
                    r"(?is)(?:troll.{0,180}(?:dies|dead|killed|unconscious|knocked\s+out|incapacitated|"
                    r"breathes\s+his\s+last\s+breath|removes\s+his\s+head)|"
                    r"(?:dies|dead|killed|unconscious|knocked\s+out|incapacitated|curtains\s+for).{0,180}troll)"
                ),
                recovery_responses=((
                    r"(?is)(?:sword.{0,160}(?:goes flying|drops? to the floor|slips? out of (?:your )?hand)|"
                    r"(?:goes flying|drops? to the floor|slips? out of (?:your )?hand).{0,160}sword)",
                    ("take sword",),
                ),),
                max_rounds=24,
                suppress_baseline_count=4,
            ),
            RuntimeCombatRule(
                trigger_command="wait",
            trigger_baseline_index=143,
            seek_command="wait",
            engagement_pattern=(
                r"(?is)(?:suspicious-looking individual|lean and hungry|"
                r"carrying a large bag|sword (?:has begun|begins) to glow very brightly)"
            ),
            max_seek_rounds=64,
            attack_command="kill thief with knife",
            # The exact wording varies with the combat outcome, but every
            # successful thief fight ends by explicitly reporting his death.
            victory_pattern=r"(?is)(?:thief.{0,160}(?:dies|dead|killed)|(?:dies|dead|killed).{0,160}thief)",
            recovery_responses=((
                # Only the explicit LOSE-WEAPON combat messages mean the
                # player's weapon actually left their hand.  Wound text such
                # as "grip is slippery with blood" is a serious wound in the
                # original combat table, not a disarm.  The Thief's declared
                # best weapon is the nasty knife, so recover that weapon only
                # when the response says it flew/dropped/slipped away.
                r"(?is)(?:knife.{0,160}(?:goes flying|drops? to the floor|"
                r"slips? out of (?:your )?hand)|"
                r"(?:goes flying|drops? to the floor|slips? out of (?:your )?hand)"
                r".{0,160}knife)",
                ("take knife",),
            ),),
            max_rounds=24,
        ),),
    ),
    SolutionTarget(
        alias="zork2",
        story_id="STORY-Zork-II-The-Wizard-of-Frobozz",
        title="Zork II: The Wizard of Frobozz",
        source_url="https://raw.githubusercontent.com/avwohl/zwalker/main/walkthroughs/zork2_verified_400.txt",
        expected_commands=386,
        expected_score=400,
        random_seed=2,
        # Zork II has two coupled stochastic navigation phases controlled by
        # CAROUSEL-FLIP-FLAG.  With the flag clear, the Carousel Room itself
        # rewrites compass exits randomly.  The robot's TRIANGULAR button toggles
        # that flag: the Carousel becomes stable, but the Low Room magnetic field
        # then randomizes player exits 50/50 between Machine Room and Tea Room.
        # (SQUARE controls field intensity; it is not the stop button.)  The
        # first stochastic phase is modeled as Carousel; the second is modeled
        # separately as Robot because the robot-controlled machinery causes it.
        runtime_command_rewrites=(
            # The gold key is consumed as a capacity-management opportunity:
            # unlock the Workshop immediately before taking the red sphere, then
            # drop the no-longer-needed key.  The later compound command therefore
            # only has to open the already-unlocked door and enter.
            ("unlock door with gold key. open door. south", "open door. south"),
        ),
        runtime_command_deletions=(
            (20, "west"),
            (21, "southeast"),
            (52, "west"),
            (53, "southeast"),
            # The upstream ZWalker seed waits twelve turns in the Guarded Room
            # before returning to the Pentagram.  Frotz has already reached the
            # required state at that point, so these LOOKs are pure idle turns.
            # Keeping them burns almost the entire remaining lamp budget and
            # forces premature use of the one-shot Grue Repellent in the
            # Oddly-Angled Rooms.  Delete only this exact documented wait block;
            # the earlier LOOK used while gathering the second treasure batch is
            # intentionally retained.
            (316, "look"),
            (317, "look"),
            (318, "look"),
            (319, "look"),
            (320, "look"),
            (321, "look"),
            (322, "look"),
            (323, "look"),
            (324, "look"),
            (325, "look"),
            (326, "look"),
            (327, "look"),
        ),
        runtime_command_index_insertions=(
            (148, "sw", ("unlock door with gold key", "drop gold key")),
        ),
        runtime_command_index_rewrites=(
            # Baseball Diamond mechanic: after entering the Oddly-Angled maze,
            # the first WEST in this Frotz runtime reaches home plate (the room
            # containing Babe Flathead's club).  The upstream ZWalker stream's
            # second WEST is RNG/topology-specific and leaves home plate before
            # the SE,NE,NW,SW base-running sequence.  Replace that second WEST
            # with TAKE CLUB so the canonical sequence starts from the observed
            # home-plate state and opens the Cerberus route.
            # Twelve runtime-only Guarded Room LOOKs are removed above and
            # the two premature repellent sprays are gone, so the second WEST
            # now occupies replay PC 355.  Preserve the repellent for its
            # intended final-crypt use.
            (355, "west", "take club"),
        ),
        runtime_carousel_rules=(
            RuntimeCarouselRule(
                trigger_command="southeast",
                trigger_baseline_index=19,
                target_room_pattern=r"(?im)^\s*Riddle Room\s*$",
                retry_command="southeast",
                return_commands=(
                    (r"(?im)^\s*Marble Hall\s*$", "south"),
                    (r"(?im)^\s*Path Near Stream\s*$", "sw"),
                    (r"(?im)^\s*Topiary\s*$", "west"),
                    (r"(?im)^\s*Menhir Room\s*$", "north"),
                    (r"(?im)^\s*Cobwebby Corridor\s*$", "ne"),
                    (r"(?im)^\s*Room 8\s*$", "east"),
                    (r"(?im)^\s*Cool Room\s*$", "se"),
                ),
                max_attempts=64,
            ),
        ),
        runtime_maze_rules=(
            RuntimeMazeRule(
                name="Baseball Diamond post-solve stairway search",
                # SW at baseline 359 completes the base-running sequence and
                # opens the hidden passage.  The following WEST/SOUTH/NORTH/EAST
                # in the upstream ZWalker stream are only one RNG realization of
                # the probabilistic Oddly-Angled maze.  Hold WEST (baseline 360),
                # search using observed VM state, and consume that four-command
                # wandering tail only after the marble-stairway room is real.
                trigger_baseline_index=360,
                trigger_command="west",
                target_context_pattern=r"(?is)marble stairway leads upward",
                probe_commands=("west", "north", "east", "south", "ne", "nw", "se", "sw"),
                suppress_baseline_count=4,
                max_attempts=128,
            ),
        ),
        runtime_bank_rules=(
            RuntimeBankRule(
                name="Bank of Zork load staging",
                # The Bank vault's bills exceed the Frotz carrying budget while
                # the post-aquarium sword is still held. Bank stages that now-
                # unnecessary load in the Guarded Room, then releases NORTH and
                # lets the ordinary Solution make its Bank/vault trip.
                trigger_command="north",
                trigger_baseline_index=228,
                stage_commands=("drop sword",),
            ),
            RuntimeBankRule(
                name="Guarded Room capacity staging",
                stage_commands=("drop repellent",),
                capacity_failure_pattern=r"(?i)holding too many things",
                capacity_command_pattern=r"(?i)^take\s+",
                recovery_room_pattern=r"(?im)^\s*Guarded Room\s*$",
                recovery_commands=("take repellent",),
            ),
        ),
        runtime_princess_rules=(
            RuntimePrincessRule(),
        ),
        runtime_robot_rules=(
            RuntimeRobotRule(
                # ROBOT, PUSH TRIANGULAR BUTTON changes the machinery state.
                # From Low Room, SE can be scrambled back to Machine Room.
                # Keep the baseline PC parked until SE really reaches Tea Room.
                trigger_command="southeast",
                trigger_room_pattern=r"(?im)^\s*Low Room\s*$",
                target_room_pattern=r"(?im)^\s*Tea Room\s*$",
                retry_command="southeast",
                return_commands=((r"(?im)^\s*Machine Room\s*$", "west"),),
                hub_room_pattern=r"(?im)^\s*Low Room\s*$",
                max_attempts=64,
            ),
        ),
        # Temporary Wizard F-spells can invalidate otherwise correct commands.
        # Hold the baseline PC and WAIT until the source-defined stop message.
        # Immediate inventory mutation spells (Fumble/Filch) are deliberately
        # left out of this status-wait mechanic and will get state recovery when
        # they are observed in a proving replay.
        runtime_conditional_responses=((
            "take key",
            r"Which key do you mean",
            "delicate gold key",
        ),),
        runtime_wizard_rules=(
            RuntimeWizardRule(
                name="Feeble",
                activation_pattern=r"(?is)All at once you feel very tired\.",
                expiration_pattern=r"(?is)You feel more energetic now\.",
            ),
            RuntimeWizardRule(
                name="Fear",
                activation_pattern=r"(?is)You look at the Wizard in terror\.",
                expiration_pattern=r"(?is)You suddenly decide that the Wizard isn't that terrifying",
            ),
            RuntimeWizardRule(
                name="Freeze",
                activation_pattern=r"(?is)Your limbs suddenly feel like they have turned to stone\.\s*You can't move a muscle\.",
                expiration_pattern=r"(?is)Your little finger begins to twitch, and then your whole body is free again\.",
            ),
            RuntimeWizardRule(
                name="Ferment",
                activation_pattern=r"(?is)You begin to feel lightheaded\.",
                expiration_pattern=r"(?is)Your head is clearer now\.",
            ),
            RuntimeWizardRule(
                name="Fierce",
                activation_pattern=r"(?is)You rush at the Wizard, intending to tear him limb from limb\.",
                expiration_pattern=r"(?is)You feel cooler and less angry now\.",
            ),
            RuntimeWizardRule(
                name="Float",
                activation_pattern=r"(?is)you and all your belongings rise into the air",
                expiration_pattern=r"(?is)You sink quietly down again\.",
            ),
            RuntimeWizardRule(
                name="Fall",
                # The Wizard may whisper only "a word beginning with F".  Fall
                # is then identified by its actual source-defined movement effect.
                effect_pattern=(
                    r"(?is)(?:You just tripped on an invisible cord, or perhaps your own feet|"
                    r"For some odd reason you have tripped on your own feet, or perhaps an "
                    r"invisible cord stretched across the path|"
                    r"You find yourself drawn toward the edge of the bridge)"
                ),
                # I-WIZARD removes temporary spells silently.  Hold the baseline
                # PC, wait out the bounded spell, then retry the movement command
                # that Fall prevented.
                max_waits=34,
                release_after_max_waits=True,
                retry_failed_baseline=True,
            ),
            RuntimeWizardRule(
                name="Magical Fence",
                activation_pattern=r'(?is)speaks the word "Fence!"',
                effect_pattern=r"(?is)An invisible fence of magical force bars your way\.",
                # Magical Fence expires silently in the historical source.
                max_waits=34,
                release_after_max_waits=True,
                retry_failed_baseline=True,
            ),
        ),
        runtime_balloon_rules=(
            RuntimeBalloonRule(
                name="Small Ledge ascent", start_baseline_index=179,
                target_room_pattern=r"(?im)^\s*Volcano Near Small Ledge(?:, in the basket)?\s*$",
            ),
            RuntimeBalloonRule(
                name="Wide Ledge ascent", start_baseline_index=190,
                target_room_pattern=r"(?im)^\s*Volcano Near Wide Ledge(?:, in the basket)?\s*$",
            ),
            RuntimeBalloonRule(
                name="Volcano Bottom descent", start_baseline_index=209,
                target_room_pattern=r"(?im)^\s*Volcano Bottom(?:, in the basket)?\s*$",
            ),
        ),
    ),
    SolutionTarget(
        alias="zork3",
        story_id="STORY-Zork-III-The-Dungeon-Master",
        title="Zork III: The Dungeon Master",
        source_url="https://raw.githubusercontent.com/avwohl/zwalker/main/walkthroughs/zork3_verified_7.txt",
        expected_commands=216,
        expected_score=7,
        random_seed=1,
        runtime_hooded_figure_rules=(
            RuntimeHoodedFigureRule(
                # The verified source happened to need four ATTACK FIGURE turns.
                # Earlier reactive code incorrectly waited for language about the
                # *player* being badly hurt/defenseless.  The actual puzzle gate is
                # the opponent state emitted by the VM: the figure has accumulated
                # enough wounds that it can no longer hinder movement.  Release at
                # that non-lethal state so TAKE HOOD / TAKE CLOAK can proceed.
                trigger_command="attack figure",
                trigger_baseline_index=66,
                attack_command="attack figure",
                victory_pattern=(
                    # The mercy gate is semantic, not one exact sentence.  The
                    # VM can describe the opponent as either explicitly "badly
                    # hurt and defenseless" or as wounded enough that it is
                    # "probably not capable of hindering your movement".  The
                    # latter is the state observed immediately before this replay
                    # killed a badly-wounded player by blindly attacking again.
                    # Treat either opponent-incapacitated state as the moment to
                    # reciprocate the Figure's demonstrated mercy and TAKE HOOD.
                    # Do NOT confuse this with the player-defenseless sword-return
                    # text; that sentence contains no opponent wound-state match.
                    r"(?is)(?:"
                    r"figure\s+(?:appears\s+to\s+be\s+)?badly\s+(?:hurt|wounded)\s+and\s+(?:is\s+)?(?:defenseless|defenceless)"
                    r"|figure.{0,180}badly\s+(?:hurt|wounded).{0,180}(?:defenseless|defenceless)"
                    r"|figure\s+has\s+some\s+wounds\s+and\s+is\s+probably\s+not\s+capable\s+of\s+hindering\s+your\s+movement"
                    r")"
                ),
                # Three lucky seed-specific ATTACK FIGURE commands plus the
                # source TAKE HOOD are replaced by the observed-state Boss.
                suppress_baseline_count=4,
                max_rounds=64,
            ),
        ),
        runtime_earthquake_rules=(
            RuntimeEarthquakeRule(
                name="Great Door cleft earthquake",
                trigger_command="east",
                trigger_baseline_index=81,
                event_pattern=(
                    r"(?is)(?:"
                    r"great\s+tremor\s+from\s+within\s+the\s+earth"
                    r"|entire\s+dungeon\s+shakes\s+violently"
                    r"|cleft\s+opens\s+up.{0,160}revealing\s+an\s+open\s+area\s+behind"
                    r"|full\s+of\s+debris\s+from\s+a\s+recent\s+earthquake.{0,240}gaping\s+cleft"
                    r")"
                ),
                wait_command="wait",
                max_waits=32,
            ),
        ),
        runtime_old_man_rules=(
            RuntimeOldManRule(
                name="Engravings Room old-man arrival",
                trigger_command="wake man",
                absent_pattern=r"(?is)you can(?:not|'t) see any man here",
                presence_pattern=r"(?is)(?:old man|man).{0,120}(?:appears|arrives|here|sleep|wake|wakes)",
                # The Old Man is an entrance/event encounter, not a timer.
                # Re-enter Engravings Room until his presence is observed.
                probe_commands=("sw", "ne"),
                max_waits=32,
            ),
        ),
        runtime_acquire_rules=(
            RuntimeGhostRule(
                name="Lake grue-repellent recovery",
                # ENTER LAKE deliberately drops carried possessions. The public
                # walkthrough has two seed-specific GET CAN attempts, but Zork
                # III makes underwater grasping probabilistic. Own that episode
                # until the can is actually taken and the player is back on the
                # lake surface; then discard only the two fixed retry commands.
                trigger_baseline_index=29,
                trigger_command="get can",
                success_pattern=r"(?im)^\s*Taken\.\s*$",
                retry_command="get can",
                release_context_pattern=r"(?im)^\s*On the Lake\s*$",
                recovery_responses=(
                    (r"(?im)^\s*On the Lake\s*$", "dive"),
                ),
                post_success_command="up",
                suppress_baseline_count=2,
                max_attempts=16,
            ),
        ),
    ),
    SolutionTarget(
        alias="dracula",
        story_id="STORY-Dracula",
        title="Dracula",
        # This is the project's own authored Inform regression program.  Keep
        # the source local and versioned with the story rather than replacing
        # it with a second hand-maintained walkthrough.
        source_url=(
            "Projects/STORY-Dracula/Source/"
            "dracula.inform/Source/story.ni"
        ),
        source_format="inform7_test",
        source_key="escape",
        expected_commands=15,
        # The authored escape regression deliberately exits with 20/25; the
        # semantic completion marker below is therefore the authoritative win
        # condition rather than a maximum-score assumption.
        expected_score=20,
        random_seed=1,
        expected_completion_markers=("You have escaped Castle Dracula.",),
    ),
)


# Existing target declarations preserve the proven classic-game replay policies.
# Membership comes from the built catalog, not this compatibility table.
def _authored_target(project: Path, *, alias: str, title: str) -> SolutionTarget | None:
    manifest = project / "Source" / "solution.json"
    if not manifest.is_file():
        return None
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != "cinterforge.if.authored-solution.v1":
        raise RuntimeError(f"Invalid authored Solution manifest: {manifest}")
    relative = Path(str(data.get("source") or ""))
    source = (project / relative).resolve()
    if (relative.is_absolute() or ".." in relative.parts or not relative.parts
            or not source.is_relative_to(project.resolve()) or not source.is_file()):
        raise RuntimeError(f"Invalid or missing authored Solution command file: {manifest}: {relative}")
    count = data.get("expected_commands")
    score = data.get("expected_score")
    seed = data.get("random_seed", 1)
    markers = data.get("completion_markers", [])
    if (type(count) is not int or count < 1 or type(score) is not int or score < 0
            or type(seed) is not int or seed < 1 or not isinstance(markers, list)
            or any(not isinstance(m, str) or not m.strip() for m in markers)
            or (not markers and score == 0)):
        raise RuntimeError(f"Invalid authored Solution completion contract: {manifest}")
    if len(_commands_from_text(source.read_text(encoding="utf-8"))) != count:
        raise RuntimeError(f"Authored Solution command count differs from manifest: {source}")
    return SolutionTarget(
        alias=alias, story_id=project.name, title=title,
        source_url=(Path("Projects") / project.name / relative).as_posix(),
        expected_commands=count, expected_score=score, random_seed=seed,
        expected_completion_markers=tuple(markers),
    )


def discover_solution_targets(repo_root: Path, *, selection: str | None = None) -> tuple[SolutionTarget, ...]:
    """Join authored Project solutions and legacy replay policies to staged story membership."""
    from cf.ifserver.data.story_registry import BY_STORY_ID
    root = builds_root(repo_root) / "InteractiveFiction"
    catalog = root / "Intermediates" / "ProductStaging" / STARTER_PAYLOAD_FOLDER / "interactive_fiction.json"
    if not catalog.is_file():
        raise RuntimeError(f"Staged story catalog missing: {catalog}; run Setup first")
    payload = json.loads(catalog.read_text(encoding="utf-8"))
    rows = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError(f"Invalid staged story catalog: {catalog}")
    legacy = {target.story_id: target for target in TARGETS}
    discovered: dict[str, SolutionTarget] = {}
    seen_ids: set[str] = set()
    aliases: set[str] = set()
    for row in rows:
        sid = str(row.get("story_id") or "") if isinstance(row, dict) else ""
        if not sid.startswith("STORY-") or Path(sid).name != sid or "\\" in sid or sid in seen_ids:
            raise RuntimeError(f"Invalid or duplicate staged story identity: {sid!r}")
        seen_ids.add(sid)
        if row.get("source_candidate"):
            if row.get("runtime_format") != ".ulx":
                raise RuntimeError(f"Invalid source-backed solution row: {sid}")
            # Source-backed independent replay is owned by Test, not this
            # legacy Z-machine solution generator.
            continue
        spec = BY_STORY_ID.get(sid)
        alias = spec.alias if spec else str(row.get("alias") or sid).strip().casefold()
        if selection is not None and selection.casefold() not in {alias, sid.casefold(), sid[6:].casefold()}:
            continue
        title = str(row.get("title") or (spec.title if spec else sid[6:].replace("-", " ")))
        target = legacy.get(sid)
        if target is None:
            from cf.ifserver.data.project_paths import story_root
            target = _authored_target(story_root() / sid, alias=alias, title=title)
        if target is not None:
            if target.alias in aliases:
                raise RuntimeError(f"Duplicate discovered Solution alias: {target.alias}")
            aliases.add(target.alias)
            discovered[sid] = target
    # Preserve classic replay order and all existing fingerprint inputs.
    ordered = [discovered.pop(target.story_id) for target in TARGETS if target.story_id in discovered]
    return tuple(ordered + sorted(discovered.values(), key=lambda target: target.story_id.casefold()))


def log(message: str) -> None:
    print(f"[interactive_fiction_solution] {message}", flush=True)


def _download_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=120) as response:
        raw = response.read()
    if not raw:
        raise RuntimeError(f"empty solution source download: {url}")
    return raw.decode("utf-8", errors="strict")


def _solution_source_text(repo_root: Path, target: SolutionTarget) -> str:
    """Acquire a target's declared proof source.

    Maintainer-authored stories use their registry-declared canonical source.
    If that source is unavailable on a consumer/update-data machine, fall back
    to the replay proof shipped in the published Starter Pack.
    """
    source = str(target.source_url or "").strip()
    if re.match(r"^https?://", source, flags=re.IGNORECASE):
        cache = builds_root(repo_root) / "InteractiveFiction" / "Downloads" / "Solutions" / (hashlib.sha256(source.encode()).hexdigest() + ".txt")
        if os.environ.get("CINTERFORGE_IF_OFFLINE") == "1":
            if not cache.is_file():
                raise RuntimeError(f"Retained Solution source missing: {cache}; run Setup")
            return cache.read_text(encoding="utf-8")
        if cache.is_file():
            return cache.read_text(encoding="utf-8")
        contents = _download_text(source)
        cache.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache.with_suffix(".pending")
        temporary.write_text(contents, encoding="utf-8")
        temporary.replace(cache)
        return contents
    if not source:
        raise RuntimeError(f"{target.title}: Solution source is empty")

    root = Path(repo_root).resolve()
    # Registry paths prefixed with Builds/ refer to the shared sibling Builds
    # directory, not a generated directory inside the source repository.
    relative_source = Path(source)
    if relative_source.is_absolute() or ".." in relative_source.parts:
        raise RuntimeError(f"{target.title}: invalid Solution source path: {source}")
    if relative_source.parts and relative_source.parts[0] == "Projects":
        from cf.ifserver.data.project_paths import story_root
        authority_root = story_root().resolve()
        source_path = authority_root.joinpath(*relative_source.parts[1:]).resolve()
    elif relative_source.parts and relative_source.parts[0] == "Builds":
        source_path = builds_root(root).joinpath(*relative_source.parts[1:]).resolve()
        authority_root = builds_root(root).resolve()
    else:
        source_path = (root / relative_source).resolve()
        authority_root = root
    if not source_path.is_relative_to(authority_root):
        raise RuntimeError(f"{target.title}: Solution source escapes its authority root: {source}")

    checked_paths: list[Path] = []
    for path in (source_path,):
        checked_paths.append(path)
        if path.is_file():
            return path.read_text(encoding="utf-8")

        # Maintainer source trees may be intentionally kept as a single archive.
        # Resolve a requested repo-relative member from a sibling <tree>.zip.
        for ancestor in (path, *path.parents):
            if ancestor == authority_root:
                break
            archive = ancestor.with_suffix(".zip")
            if not archive.is_file():
                continue
            try:
                member = path.relative_to(ancestor).as_posix()
            except ValueError:
                continue
            import zipfile
            with zipfile.ZipFile(archive) as zf:
                names = {name.rstrip("/"): name for name in zf.namelist() if not name.endswith("/")}
                actual = names.get(member)
                if actual is None:
                    suffix = "/" + member
                    matches = [name for name in names if name.endswith(suffix)]
                    if len(matches) == 1:
                        actual = matches[0]
                if actual is not None:
                    return zf.read(actual).decode("utf-8", errors="strict")

    # Consumer/update-data machines intentionally do not carry maintainer-only
    # source projects.  The product bundle carries the verified replay proof,
    # which is the authoritative baseline for cache fingerprinting/replay.
    replay = (
        builds_root(root)
        / "InteractiveFiction"
        / STARTER_PAYLOAD_FOLDER
        / "SolutionValidation"
        / target.story_id
        / "verified_replay.jsonl"
    )
    if replay.is_file():
        commands = baseline_program_from_verified_replay(replay)
        if not commands:
            raise RuntimeError(f"{target.title}: published Solution replay contains no baseline commands: {replay}")
        if target.source_format == "inform7_test":
            test_name = target.source_key.strip()
            if not test_name:
                raise RuntimeError(f"{target.title}: Inform 7 test source requires source_key")
            encoded = " / ".join(command.replace('"', '\"') for command in commands)
            return f'Test {test_name} with "{encoded}".\n'
        return "\n".join(commands) + "\n"

    checked = ", ".join(str(path) for path in checked_paths)
    raise RuntimeError(
        f"{target.title}: local Solution source missing under both known story directories and "
        f"published replay unavailable: sources=[{checked}] replay={replay}"
    )


def _commands_from_text(text: str) -> list[str]:
    """Normalize a walkthrough to the executable one-command-per-line format."""
    commands: list[str] = []
    for raw in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = " ".join(raw.strip().split())
        if not line or line.startswith("#"):
            continue
        commands.append(line)
    return commands


def _commands_from_source(target: SolutionTarget, text: str) -> list[str]:
    """Extract a command stream from the target's declared public source format.

    Source-specific parsing belongs here, at acquisition time.  The published
    CinterForge artifact remains deliberately source-agnostic: one literal
    command per line.  Runtime replay, not the source site's claims, is the
    authority for whether the extracted stream is accepted.
    """
    if target.source_format == "plain_commands":
        return _commands_from_text(text)
    if target.source_format == "inform7_test":
        test_name = target.source_key.strip()
        if not test_name:
            raise RuntimeError(f"{target.title}: Inform 7 test source requires source_key")
        match = re.search(
            rf'(?im)^\s*Test\s+{re.escape(test_name)}\s+with\s+"([^"]*)"\s*\.\s*$',
            text,
        )
        if not match:
            raise RuntimeError(
                f"{target.title}: Inform 7 test {test_name!r} was not found in {target.source_url}"
            )
        return [
            " ".join(command.strip().split())
            for command in match.group(1).split("/")
            if command.strip()
        ]
    if target.source_format == "jericho_game_info":
        try:
            module = ast.parse(text, filename=target.source_url)
        except SyntaxError as exc:
            raise RuntimeError(f"{target.title}: could not parse Jericho game_info.py: {exc}") from exc
        wanted = target.source_key.strip()
        for statement in module.body:
            if not isinstance(statement, ast.Assign):
                continue
            if not any(isinstance(name, ast.Name) and name.id == wanted for name in statement.targets):
                continue
            if not isinstance(statement.value, ast.Dict):
                break
            values: dict[str, Any] = {}
            for key_node, value_node in zip(statement.value.keys, statement.value.values):
                if not isinstance(key_node, ast.Constant) or not isinstance(key_node.value, str):
                    continue
                try:
                    values[key_node.value] = ast.literal_eval(value_node)
                except (ValueError, TypeError, SyntaxError):
                    continue
            walkthrough = values.get("walkthrough")
            if not isinstance(walkthrough, str) or not walkthrough.strip():
                raise RuntimeError(f"{target.title}: Jericho entry {wanted!r} has no literal walkthrough")
            source_seed = values.get("seed")
            if (
                source_seed is not None
                and target.source_random_seed is not None
                and int(source_seed) != int(target.source_random_seed)
            ):
                raise RuntimeError(
                    f"{target.title}: Jericho seed changed upstream: "
                    f"expected {target.source_random_seed}, found {source_seed}"
                )
            return [
                " ".join(command.strip().split())
                for command in walkthrough.split("/")
                if command.strip()
            ]
        raise RuntimeError(f"{target.title}: Jericho entry {wanted!r} not found")
    raise RuntimeError(f"{target.title}: unsupported Solution source format {target.source_format!r}")


def _apply_runtime_command_rewrites(
    target: SolutionTarget, commands: list[str]
) -> tuple[list[str], list[dict[str, Any]]]:
    """Adapt a public bootstrap stream to the exact staged story runtime.

    Rewrites are deliberately narrow and provenance-bearing.  They exist only
    when a source walkthrough documents a command form for a sibling variant,
    while the exact CinterForge runtime is known to require another literal
    command.  Each declared source command must occur exactly once so an
    upstream walkthrough change fails loudly instead of being silently edited.
    """
    rewritten = list(commands)
    applied: list[dict[str, Any]] = []
    for source_command, runtime_command in target.runtime_command_rewrites:
        indexes = [
            index for index, command in enumerate(rewritten)
            if command.casefold() == source_command.casefold()
        ]
        if len(indexes) != 1:
            raise RuntimeError(
                f"{target.title}: runtime command rewrite expected exactly one "
                f"{source_command!r}, found {len(indexes)}; review the upstream stream"
            )
        index = indexes[0]
        rewritten[index] = runtime_command
        applied.append({
            "kind": "rewrite",
            "command_index": index + 1,
            "source_command": source_command,
            "runtime_command": runtime_command,
        })

    # Repeated rewrites are explicit too: the target pins the exact number of
    # occurrences expected in the verified source.  This is useful for combat
    # loops where the public walkthrough deliberately issues the same attack
    # several times.
    for source_command, runtime_command, expected_count in target.runtime_command_rewrite_all:
        indexes = [
            index for index, command in enumerate(rewritten)
            if command.casefold() == source_command.casefold()
        ]
        if len(indexes) != expected_count:
            raise RuntimeError(
                f"{target.title}: repeated runtime command rewrite expected exactly "
                f"{expected_count} occurrences of {source_command!r}, found {len(indexes)}; "
                "review the upstream stream"
            )
        for index in indexes:
            rewritten[index] = runtime_command
            applied.append({
                "kind": "rewrite_all",
                "command_index": index + 1,
                "source_command": source_command,
                "runtime_command": runtime_command,
                "expected_occurrences": expected_count,
            })

    # Apply positional deletions from highest source index to lowest so earlier
    # source positions remain stable while we edit the list.  These edits are
    # for documented optional/repeated commands, never as a generic recovery
    # mechanism.  The expected literal makes upstream drift fail loudly.
    for command_index, expected_command in sorted(
        target.runtime_command_deletions, reverse=True
    ):
        index = command_index - 1
        if index < 0 or index >= len(rewritten):
            raise RuntimeError(
                f"{target.title}: runtime command deletion index {command_index} "
                f"is outside source stream length {len(rewritten)}"
            )
        actual = rewritten[index]
        if actual.casefold() != expected_command.casefold():
            raise RuntimeError(
                f"{target.title}: runtime command deletion expected "
                f"{expected_command!r} at source command {command_index}, "
                f"found {actual!r}; review the upstream stream"
            )
        del rewritten[index]
        applied.append({
            "kind": "delete",
            "command_index": command_index,
            "source_command": actual,
            "runtime_command": None,
        })

    # Insert narrow runtime route adaptations only after deletion/rewrite edits
    # are complete.  Anchors must be unique in the resulting baseline so an
    # upstream source change cannot silently move an insertion to the wrong
    # occurrence.
    for anchor_command, inserted_commands in target.runtime_command_insertions:
        indexes = [
            index for index, command in enumerate(rewritten)
            if command.casefold() == anchor_command.casefold()
        ]
        if len(indexes) != 1:
            raise RuntimeError(
                f"{target.title}: runtime command insertion expected exactly one "
                f"anchor {anchor_command!r}, found {len(indexes)}; review the upstream stream"
            )
        if not inserted_commands:
            raise RuntimeError(
                f"{target.title}: runtime command insertion after {anchor_command!r} is empty"
            )
        anchor_index = indexes[0]
        insertion = list(inserted_commands)
        rewritten[anchor_index + 1:anchor_index + 1] = insertion
        applied.append({
            "kind": "insert_after",
            "command_index": anchor_index + 1,
            "source_command": anchor_command,
            "runtime_command": insertion,
        })

    # Some runtime fixes need to be tied to an exact program-counter position
    # because the neighboring command (for example D) occurs many times. Apply
    # these only after all prior edits so the declared index refers to the exact
    # replay program the diagnostic log displays.
    for command_index, expected_command, inserted_commands in target.runtime_command_index_insertions:
        index = command_index - 1
        if index < 0 or index >= len(rewritten):
            raise RuntimeError(
                f"{target.title}: runtime indexed insertion position {command_index} "
                f"is outside baseline stream length {len(rewritten)}"
            )
        actual = rewritten[index]
        if actual.casefold() != expected_command.casefold():
            raise RuntimeError(
                f"{target.title}: runtime indexed insertion expected {expected_command!r} "
                f"at command {command_index}, found {actual!r}; review the upstream stream"
            )
        if not inserted_commands:
            raise RuntimeError(
                f"{target.title}: runtime indexed insertion after command {command_index} is empty"
            )
        insertion = list(inserted_commands)
        rewritten[index + 1:index + 1] = insertion
        applied.append({
            "kind": "insert_after_index",
            "command_index": command_index,
            "source_command": actual,
            "runtime_command": insertion,
        })

    # Exact-PC rewrites are applied last so their indexes refer to the same
    # replay program counter printed by diagnostics after all insertions above.
    # This is useful for runtime-specific topology differences where a repeated
    # command such as WEST cannot safely be rewritten globally.
    for command_index, expected_command, replacement_command in target.runtime_command_index_rewrites:
        index = command_index - 1
        if index < 0 or index >= len(rewritten):
            raise RuntimeError(
                f"{target.title}: runtime indexed rewrite position {command_index} "
                f"is outside baseline stream length {len(rewritten)}"
            )
        actual = rewritten[index]
        if actual.casefold() != expected_command.casefold():
            raise RuntimeError(
                f"{target.title}: runtime indexed rewrite expected {expected_command!r} "
                f"at command {command_index}, found {actual!r}; review the upstream stream"
            )
        if not replacement_command.strip():
            raise RuntimeError(
                f"{target.title}: runtime indexed rewrite at command {command_index} is empty"
            )
        rewritten[index] = replacement_command
        applied.append({
            "kind": "rewrite_at_index",
            "command_index": command_index,
            "source_command": actual,
            "runtime_command": replacement_command,
        })

    applied.sort(key=lambda item: int(item["command_index"]))
    return rewritten, applied


def _runtime_for(payload_root: Path, target: SolutionTarget) -> Path:
    story_dir = payload_root / "Stories" / target.story_id
    if not story_dir.is_dir():
        raise RuntimeError(f"{target.title}: staged story directory missing: {story_dir}")
    runtimes = sorted(
        (path for path in story_dir.iterdir() if path.is_file() and path.suffix.casefold() in Z_SUFFIXES),
        key=lambda path: path.name.casefold(),
    )
    if len(runtimes) != 1:
        raise RuntimeError(f"{target.title}: expected exactly one staged Z-machine runtime, found {len(runtimes)} in {story_dir}")
    return runtimes[0]


def _winning_score_seen(output: str, expected: int) -> bool:
    """Recognize the expected final score without depending on one game's prose."""
    text = str(output or "")
    patterns = (
        rf"\bscore\s*(?::|=|is|would\s+be)\s*{expected}\b",
        # Zork III reports its terminal achievement as potential rather than score:
        #   "Your potential is 7 of a possible 7"
        rf"\bpotential\s+is\s+{expected}\s+of\s+(?:a\s+possible\s+)?{expected}\b",
        rf"\b{expected}\s+out\s+of\s+(?:a\s+possible\s+)?{expected}\b",
        rf"\bscore\s+of\s+{expected}\b",
        rf"\btotal\s+score\s+(?:is\s+)?{expected}\b",
        rf"\b{expected}\s*/\s*{expected}\b",
    )
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)


def _target_completed(output: str, target: SolutionTarget) -> bool:
    markers = tuple(marker for marker in target.expected_completion_markers if marker)
    if markers:
        text = str(output or "")
        return all(marker in text for marker in markers)
    return _winning_score_seen(output, target.expected_score)


def _last_output_excerpt(output: str, limit: int = 2400) -> str:
    cleaned = str(output or "").replace("\r\n", "\n").replace("\r", "\n")
    return cleaned[-limit:]


def _command_window(commands: list[str], next_index: int, radius: int = 4) -> str:
    """Show the exact program counter neighborhood for a replay divergence."""
    start = max(0, int(next_index) - radius)
    stop = min(len(commands), int(next_index) + radius + 1)
    rows: list[str] = []
    for index in range(start, stop):
        marker = "->" if index == next_index else "  "
        rows.append(f"{marker} {index + 1:04d}: {commands[index]}")
    return "\n".join(rows)


def _final_question_seen(output: str) -> bool:
    text = str(output or "")
    return bool(re.search(
        r"Would you like to\s+(?:RESTART|restart)|Please give one of the answers above\.",
        text,
        flags=re.IGNORECASE,
    ))


def _conditional_prompt_seen(output: str) -> bool:
    """Recognize story-side prompts that are not ordinary parser commands.

    Dumb Frotz's ``T`` marker only tells us that the VM requested timed line
    input; it does *not* mean that the request is the normal ``>`` parser
    prompt.  CCA uses timed yes/no questions for random/death/recovery events.
    Feeding the next walkthrough command into one of those prompts silently
    shifts the entire command program.  Stop before consuming another Solution
    command so the caller can report the exact branch point.
    """
    text = str(output or "")
    return bool(re.search(
        r"Please answer yes or no\.|(?:Would|Do) you .*?\?\s*$",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    ))


def _walkthrough_command_failure(output: str) -> str | None:
    """Return a concise parser-failure reason for a completed CCA command.

    This is deliberately a replay *diagnostic*, not game-solving knowledge.  A
    bootstrap walkthrough assumes each command advances a particular state.  If
    the exact staged runtime answers with one of its unambiguous failure texts,
    consuming another walkthrough command would only move the program counter
    farther away from the real divergence.
    """
    text = str(output or "")
    # Random actors are shared Boss definitions rather than verifier-local
    # English.  The setup replay and live ifplayer runtime therefore classify the
    # same stochastic events from the same source files.
    thief = _boss_registry.get_boss_definition("thief")
    if thief is not None and thief.matches(response=text):
        return "random_event:pirate_theft"
    dwarf = _boss_registry.get_boss_definition("dwarf")
    if dwarf is not None and dwarf.matches(response=text):
        return "random_event:dwarf_unhandled"

    patterns: tuple[tuple[str, str], ...] = (
        (r"\bYou can't go that way\.", "movement_rejected"),
        (r"\bYou can't see any such thing\.", "object_not_present"),
        (r"\bThere is nothing to get\.", "nothing_to_get"),
        (r"\bNothing happens\.", "no_effect"),
        (r"\bYou aren't carrying (?:that|anything like that)\.", "required_item_not_carried"),
        (r"\bYou don't have (?:that|anything like that)\.", "required_item_not_carried"),
    )
    for pattern, reason in patterns:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return reason
    return None


def _recoverable_random_event(reason: str | None) -> bool:
    """Return True for random events the CCA baseline may continue through.

    Pirate theft moves carried treasure to the pirate's maze chest.  The
    imported walkthrough already reaches that recovery area later, so stopping
    at the theft itself prevents the program from executing its own recovery.
    If an item is actually needed before that recovery point, the first later
    parser/state failure still identifies the real incompatibility.
    """
    return reason == "random_event:pirate_theft"


def _last_room_score(output: str) -> tuple[str | None, int | None, int | None]:
    """Best-effort status snapshot from dumb-Frotz transcript text.

    Dumb Frotz emits at least two status-line layouts depending on the story's
    status-window style.  Classic Infocom games use ``Score: N  Moves: M``;
    modern Inform games commonly use the compact ``N/M`` form.  Treat both as
    equivalent structural evidence so replay-atlas generation is format-driven,
    not title-specific.
    """
    text = str(output or "").replace("\r\n", "\n").replace("\r", "\n")
    patterns = (
        r"(?m)^\s*(?P<room>.*?)\s{2,}Score:\s*(?P<score>-?\d+)\s+Moves:\s*(?P<moves>\d+)\s*$",
        r"(?m)^\s*(?P<room>.*?)\s{2,}(?P<score>-?\d+)\s*/\s*(?P<moves>\d+)\s*$",
    )
    matches: list[re.Match[str]] = []
    for pattern in patterns:
        matches.extend(re.finditer(pattern, text, flags=re.IGNORECASE))
    if not matches:
        return None, None, None
    match = max(matches, key=lambda item: item.start())
    room = " ".join(match.group("room").split()) or None
    return room, int(match.group("score")), int(match.group("moves"))


def _response_matches_room_pattern(output: str, pattern: str) -> tuple[bool, str | None]:
    """Match an observed room without depending on an interpreter status window.

    Dumb Frotz exposes the current room in its status line, while the Bocfel/Glk
    maintenance host currently serializes the main-window transcript.  Bosses
    must therefore treat the story's printed room heading as equivalent state
    evidence instead of silently depending on Frotz-only status-window text.
    """
    room, _score, _moves = _last_room_score(output)
    if room is not None and re.search(pattern, room, flags=re.IGNORECASE | re.MULTILINE):
        return True, room
    text = str(output or "").replace("\r\n", "\n").replace("\r", "\n")
    match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
    if match is None:
        return False, room
    observed = " ".join(match.group(0).strip().split()) or room
    return True, observed


def _format_command_transcript(
    steps: tuple[ReplayStep, ...],
    *,
    start_ordinal: int = 1,
) -> str:
    """Render every submitted parser input beside the response it produced."""
    if not steps:
        return "<no command/result transcript captured>"
    rows: list[str] = []
    for ordinal, step in enumerate(steps, start=start_ordinal):
        if step.baseline_index is not None:
            label = f"baseline {step.baseline_index:04d}"
        else:
            label = step.kind
        rows.append(f"=== {ordinal:04d} [{label}] > {step.command} ===")
        response = step.response.strip("\n")
        rows.append(response if response else "<no response text>")
    return "\n".join(rows)


def _write_replay_transcript_artifact(
    repo_root: Path,
    target: SolutionTarget,
    result: ReplayResult,
    seed: int,
    *,
    status: str,
) -> Path:
    """Persist the complete command/result transcript even when replay fails."""
    artifact_root = _project_validation_root(repo_root, target.story_id) / "Artifacts"
    artifact_root.mkdir(parents=True, exist_ok=True)
    path = artifact_root / f"replay-seed-{seed}-latest.transcript.txt"
    body = [
        f"story_id={target.story_id}",
        f"title={target.title}",
        f"seed={seed}",
        f"status={status}",
        f"commands_sent={result.commands_sent}",
        f"terminal_reason={result.terminal_reason or ''}",
        "",
        _format_command_transcript(result.command_transcript),
        "",
    ]
    path.write_text("\n".join(body), encoding="utf-8")
    return path


def _failure_diagnostic(commands: list[str], result: ReplayResult, seed: int) -> str:
    """Describe the exact command/program-counter state at first divergence."""
    sent = int(result.commands_sent)
    last_index = sent - 1 if sent > 0 else None
    next_index = sent if sent < len(commands) else None
    room, score, moves = _last_room_score(result.transcript)
    rows = [
        f"seed={seed}",
        f"reason={result.terminal_reason or 'score_not_reached'}",
        f"commands_sent={sent}/{len(commands)}",
    ]
    if last_index is not None:
        rows.append(f"last_command={last_index + 1}/{len(commands)} {commands[last_index]!r}")
    if next_index is not None:
        rows.append(f"next_command={next_index + 1}/{len(commands)} {commands[next_index]!r}")
    if room is not None:
        rows.append(f"room={room!r}")
    if score is not None:
        rows.append(f"score={score}")
    if moves is not None:
        rows.append(f"moves={moves}")
    focus = last_index if last_index is not None else (next_index or 0)
    rows.extend((
        "--- command window ---",
        _command_window(commands, focus),
        "--- response after last command ---",
        _last_output_excerpt(result.last_response, 1600) or "<no response captured>",
        "--- full command/result transcript ---",
        _format_command_transcript(result.command_transcript),
        "--- command/result tail ---",
        _format_command_transcript(
            result.command_transcript[-12:],
            start_ordinal=max(1, len(result.command_transcript) - 11),
        ),
    ))
    return "\n".join(rows)


def _run_dfrotz_command_stream(
    runtime: Path,
    commands: list[str],
    *,
    target: SolutionTarget,
    timeout: int,
    random_seed: int,
    detect_command_failures: bool = False,
    step_callback: Callable[[ReplayStep], None] | None = None,
    step_snapshot_path: Path | None = None,
    restore_snapshot: Path | None = None,
    start_command_index: int = 0,
    interpreter_backend: str = "bocfel",
) -> ReplayResult:
    """Replay one command at a time, synchronized to dfrotz input requests.

    Bulk stdin is deliberately not used here.  Classic Z-machine stories mix
    line-input and single-character prompts; blindly concatenating the entire
    walkthrough can leave bytes queued for the next read and shift every later
    command.  Dumb Frotz's ``lt1`` mode identifies each input request, so this
    driver waits for the VM to ask before supplying exactly one walkthrough
    command.  The walkthrough is therefore the canonical executable stream.
    """
    backend = str(interpreter_backend or "bocfel").strip().casefold()
    if backend not in {"bocfel", "javascript"}:
        raise RuntimeError(f"unsupported Z-machine backend {interpreter_backend!r}; expected bocfel or javascript")
    tester = sys.executable

    restore_input = b""
    windows_restore_copy: Path | None = None
    live_save_workdir: Path | None = None
    if step_snapshot_path is not None:
        snapshot_target = Path(step_snapshot_path)
        snapshot_target.parent.mkdir(parents=True, exist_ok=True)
        save_token = hashlib.sha256(
            f"{snapshot_target}|{os.getpid()}|{threading.get_ident()}|{time.time_ns()}".encode("utf-8")
        ).hexdigest()[:16]
        live_save_workdir = snapshot_target.parent / f".lead-save-{snapshot_target.stem}-{save_token}"
        live_save_workdir.mkdir(parents=True, exist_ok=False)
    if restore_snapshot is not None and not Path(restore_snapshot).is_file():
        raise RuntimeError(f"deterministic replay restore snapshot is missing: {restore_snapshot}")
    if backend in {"bocfel", "javascript"}:
        if backend == "bocfel" and (step_snapshot_path is not None or restore_snapshot is not None):
            raise RuntimeError("bocfel maintenance replay does not yet expose checkpoint transport")
        if backend == "bocfel":
            argv = [
                tester, str(SCRIPT_DIR / "bocfel_stdio.py"),
                "--story", str(runtime.resolve()),
                "--random-seed", str(max(1, int(random_seed))),
            ]
        else:
            # JavaScript replay belongs to the browser-native IFPlayer engine.
            # Drive that engine through a real Chromium/Edge page; do not make
            # Node.js a second Z-machine runtime or a build prerequisite.
            argv = [
                tester, str(SCRIPT_DIR / "zmachine_browser_stdio.py"),
                "--story", str(runtime.resolve()),
                "--random-seed", str(max(1, int(random_seed))),
            ]
            if restore_snapshot is not None:
                argv += ["--restore-snapshot", str(Path(restore_snapshot).resolve())]
            if step_snapshot_path is not None:
                argv += ["--checkpoint-path", str(Path(step_snapshot_path).resolve())]
    elif backend in {"bocfel", "javascript"} or os.name == "nt":
        # The product Windows bundle carries Dumb Frotz 2.44.  That build uses
        # repeated -R for runtime settings and has neither -q nor modern -r/-L.
        # Restore exactly like runtime_probe: use a short local filename and the
        # interpreter's RESTORE command rather than a long absolute argv path.
        argv = [
            tester, "-m", "-p", "-S", "0",
            "-s", str(max(1, int(random_seed))),
            "-R", "lt1", "-R", "cm",
            str(runtime.resolve()),
        ]
        if restore_snapshot is not None:
            windows_restore_copy = runtime.parent / f"r{os.getpid()}{threading.get_ident() & 0xffff:x}.qzl"
            shutil.copy2(Path(restore_snapshot), windows_restore_copy)
            restore_input = f"restore\n{windows_restore_copy.name}\n".encode("utf-8")
    else:
        argv = [
            tester, "-q", "-m", "-p", "-S", "0",
            "-s", str(max(1, int(random_seed))),
            "-r", "lt1", "-r", "cm",
        ]
        # Deterministic Lead checkpoint export uses the same proven Frotz SAVE
        # transport as runtime_probe: a private restricted save directory and
        # Frotz's default/blank SAVE filename.  Do not feed an absolute pathname
        # to the story's SAVE dialogue.
        if live_save_workdir is not None:
            argv += ["-R", str(live_save_workdir.resolve())]
        if restore_snapshot is not None:
            argv += ["-L", str(Path(restore_snapshot).resolve())]
        argv.append(str(runtime.resolve()))
    # POSIX uses a PTY because Frotz can mix character and line input. Windows
    # has no pty/termios module, so Dumb Frotz is driven through binary pipes
    # with a dedicated reader thread. The replay state machine below remains
    # identical on both platforms: it still waits for each ``lt1`` input
    # request before sending exactly one command or conditional response.
    master_fd: int | None = None
    pipe_chunks: queue.Queue[bytes] | None = None
    reader_thread: threading.Thread | None = None
    if backend in {"bocfel", "javascript"} or os.name == "nt":
        process = launch_process(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=str(runtime.parent),
            bufsize=0,
        )
        if process.stdin is None or process.stdout is None:
            raise RuntimeError("failed to open Windows dfrotz replay pipes")
        pipe_chunks = queue.Queue()

        def _pipe_reader() -> None:
            assert process.stdout is not None
            try:
                while True:
                    chunk = process.stdout.read(65536)
                    if not chunk:
                        break
                    pipe_chunks.put(chunk)
            finally:
                pipe_chunks.put(b"")

        reader_thread = threading.Thread(
            target=_pipe_reader,
            name=f"ifplayer-dfrotz-{runtime.stem}",
            daemon=True,
        )
        reader_thread.start()
    else:
        assert pty is not None and termios is not None
        master_fd, slave_fd = pty.openpty()
        attrs = termios.tcgetattr(slave_fd)
        attrs[3] &= ~termios.ECHO
        termios.tcsetattr(slave_fd, termios.TCSANOW, attrs)
        process = launch_process(
            argv,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=str(live_save_workdir or runtime.parent),
            close_fds=True,
        )
        os.close(slave_fd)
    if restore_input:
        if backend in {"bocfel", "javascript"} or os.name == "nt":
            assert process.stdin is not None
            process.stdin.write(restore_input); process.stdin.flush()
        else:
            assert master_fd is not None
            os.write(master_fd, restore_input)
    transcript = bytearray()
    command_index = max(0, min(len(commands), int(start_command_index or 0)))
    deadline = time.monotonic() + max(10, int(timeout))
    # A local dfrotz command should produce its next input request essentially
    # immediately.  Keep the overall deadline as a hard safety bound, but also
    # maintain a short per-command inactivity watchdog so one malformed prompt
    # cannot make --update-data appear hung for many minutes.
    command_idle_timeout = 8.0
    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
    scan_from = 0
    last_progress_log = time.monotonic()
    response_start = 0
    last_submission_was_conditional = False
    last_submission_was_event = False
    last_submitted_baseline_command: str | None = None
    pending_event_commands: list[str] = []
    active_recoverable_events: set[str] = set()
    event_retry_count = 0
    max_event_retries = 20
    class _ReplayTranscript(list[ReplayStep]):
        """Collect replay steps and synchronously expose each completed VM turn.

        The callback fires only after dfrotz has asked for its next input, which
        means ``step.response`` is the complete response to exactly one command.
        Play uses this hook to publish/paint the command before this same
        program-counter engine is allowed to continue.  --update-data supplies
        no callback and retains its existing throughput behavior.
        """

        def append(self, step: ReplayStep) -> None:
            super().append(step)

    command_transcript: list[ReplayStep] = _ReplayTranscript()
    active_submission: tuple[str, str, int | None] | None = None
    active_combat_rule: RuntimeCombatRule | None = None
    combat_round_count = 0
    combat_seek_count = 0
    pending_combat_commands: list[str] = []
    active_carousel_rule: RuntimeCarouselRule | None = None
    carousel_attempt_count = 0
    carousel_phase = ""
    pending_carousel_commands: list[str] = []
    active_acquire_rule: RuntimeGhostRule | None = None
    acquire_attempt_count = 0
    acquire_phase = ""
    active_maze_rule: RuntimeMazeRule | None = None
    maze_attempt_count = 0
    maze_probe_index = 0
    active_robot_rule: RuntimeRobotRule | None = None
    active_princess_rule: RuntimePrincessRule | None = None
    robot_attempt_count = 0
    robot_phase = ""
    pending_robot_commands: list[str] = []
    active_wizard_rule: RuntimeWizardRule | None = None
    wizard_wait_count = 0
    pending_wizard_retry_command: str | None = None
    active_balloon_rule: RuntimeBalloonRule | None = None
    balloon_wait_count = 0
    active_bank_rule: RuntimeBankRule | None = None
    pending_bank_commands: list[str] = []
    held_bank_baseline_command: str | None = None
    deferred_bank_recovery_rule: RuntimeBankRule | None = None
    pending_bank_recovery_commands: list[str] = []
    active_earthquake_rule: RuntimeEarthquakeRule | None = None
    earthquake_wait_count = 0
    held_earthquake_baseline_command: str | None = None
    active_old_man_rule: RuntimeOldManRule | None = None
    old_man_wait_count = 0
    old_man_probe_index = 0
    held_old_man_baseline_command: str | None = None

    def decoded() -> str:
        return transcript.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")

    def schedule_event_retry(response: str) -> bool:
        nonlocal event_retry_count
        for retry_pattern, retry_commands in target.runtime_event_retries:
            if re.search(retry_pattern, response, flags=re.IGNORECASE | re.MULTILINE):
                if not retry_commands:
                    raise RuntimeError(f"empty event retry for pattern {retry_pattern!r}")
                event_retry_count += 1
                if event_retry_count > max_event_retries:
                    return False
                pending_event_commands.extend(retry_commands)
                log(
                    f"replay event retry runtime={runtime.name} seed={random_seed} "
                    f"pattern={retry_pattern!r} queued={len(pending_event_commands)} "
                    f"retry={event_retry_count}/{max_event_retries}"
                )
                return True
        return False

    def _send_bytes(payload: bytes) -> None:
        if backend in {"bocfel", "javascript"} or os.name == "nt":
            if process.stdin is None:
                raise RuntimeError("Windows dfrotz replay stdin is unavailable")
            process.stdin.write(payload)
            process.stdin.flush()
            return
        assert master_fd is not None
        os.write(master_fd, payload)

    def pump(wait: float = 0.10) -> None:
        end_at = min(deadline, time.monotonic() + max(0.0, wait))
        if backend in {"bocfel", "javascript"} or os.name == "nt":
            assert pipe_chunks is not None
            while time.monotonic() < end_at:
                remaining = max(0.0, end_at - time.monotonic())
                try:
                    chunk = pipe_chunks.get(timeout=remaining)
                except queue.Empty:
                    break
                if not chunk:
                    break
                transcript.extend(chunk)
                # Drain anything already queued without adding latency.
                while True:
                    try:
                        chunk = pipe_chunks.get_nowait()
                    except queue.Empty:
                        break
                    if not chunk:
                        return
                    transcript.extend(chunk)
            return

        assert master_fd is not None
        while time.monotonic() < end_at:
            ready, _, _ = select.select([master_fd], [], [], max(0.0, end_at - time.monotonic()))
            if not ready:
                break
            try:
                chunk = os.read(master_fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            transcript.extend(chunk)

    def _wait_for_input_request(
        start_offset: int,
        *,
        allow_inline_tail: bool = False,
    ) -> tuple[int, str]:
        """Wait for the next dfrotz lt1 input request and return its absolute end.

        Normal game input markers begin a line.  Genuine Dumb Frotz 2.55 was
        also observed returning from its interpreter-level SAVE filename dialog
        as ``Please enter a filename [...]: > `` with the next lt1 marker on
        that same line.  ``allow_inline_tail`` is therefore restricted to the
        post-SAVE synchronization point and accepts a documented marker only
        when it is the final non-newline token currently emitted by dfrotz.
        """
        local_deadline = min(deadline, time.monotonic() + command_idle_timeout)
        while time.monotonic() < local_deadline:
            pump(0.05)
            current = decoded()
            origin = max(0, int(start_offset))
            fresh = current[origin:]
            matches = list(re.finditer(r"(?m)^(>|\)|}|T|t|D)(?:[ \t]|$)", fresh))
            if matches:
                match = matches[-1]
                return origin + match.end(), match.group(1)
            if allow_inline_tail:
                inline = re.search(r":\s(>|\)|}|T|t|D)(?:[ \t]*)$", fresh)
                if inline:
                    return origin + inline.end(), inline.group(1)
            if process.poll() is not None:
                raise RuntimeError(
                    "interpreter exited while exporting deterministic Lead checkpoint"
                    f"\n--- interpreter tail ---\n{_last_output_excerpt(current)}"
                )
        raise RuntimeError(
            "timed out waiting for dfrotz prompt while exporting deterministic Lead checkpoint"
            f"\n--- interpreter tail ---\n{_last_output_excerpt(decoded())}"
        )

    def _export_live_checkpoint(destination: Path, prompt_end: int) -> int:
        """Capture the exact live VM at the current prompt without advancing game state."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if backend == "javascript":
            # The JS host writes a Quetzal atomically whenever the VM reaches an
            # input request.  By the time this synchronizer observes that prompt,
            # the checkpoint already represents the exact same suspended VM.
            if not destination.is_file():
                raise RuntimeError(f"JavaScript Lead checkpoint was not emitted at input prompt: {destination}")
            return prompt_end
        temporary = destination.with_suffix(destination.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
        temporary.unlink(missing_ok=True)

        if backend in {"bocfel", "javascript"} or os.name == "nt":
            # Dumb Frotz 2.44 has no modern restricted save directory.  Its
            # process cwd is the story directory, so use a short local filename
            # and copy the resulting Quetzal into the authoritative slot.
            created = runtime.parent / f"ifp{os.getpid()}{threading.get_ident() & 0xffff:x}.qzl"
            created.unlink(missing_ok=True)
            save_answer = created.name
        else:
            if live_save_workdir is None:
                raise RuntimeError("deterministic Lead checkpoint work directory is unavailable")
            for candidate in live_save_workdir.iterdir():
                if candidate.is_file():
                    candidate.unlink(missing_ok=True)
            # Do not rely on Frotz's default filename.  Live product testing
            # proved that SAVE can expose an interpreter-level filename prompt
            # without an lt1 game-input marker.  Use a short filename inside the
            # already restricted -R directory, exactly like the synchronized
            # startup snapshot path does.  Absolute filenames are deliberately
            # forbidden here because the first rejected implementation showed
            # they are not portable across the bundled Frotz builds.
            created = live_save_workdir / "lead.qzl"
            created.unlink(missing_ok=True)
            save_answer = created.name

        # SAVE's filename dialogue is interpreter-level file I/O, not a
        # Z-machine input opcode.  Send SAVE first, then wait for either the
        # checkpoint to appear directly or an explicit filename prompt.  Only
        # answer that prompt after it is observed; this prevents filename bytes
        # from being queued into the next game parser read on Frotz builds that
        # save immediately.
        before = len(decoded())
        _send_bytes(b"save\n")
        save_deadline = min(deadline, time.monotonic() + command_idle_timeout)
        filename_answered = False
        save_submit_count = 1
        timed_retry_scan_from = before
        while time.monotonic() < save_deadline:
            pump(0.05)
            if created is not None and created.is_file():
                break
            current_text = decoded()
            save_tail = current_text[before:]
            if not filename_answered and "filename" in save_tail.casefold():
                _send_bytes((save_answer + "\n").encode("utf-8"))
                filename_answered = True
                continue

            # Timed Z-machine line input can expire in the tiny window between
            # observing Frotz's ``T``/``t``/``D`` lt1 marker and submitting the
            # interpreter-level SAVE command.  Real Zork II balloon playback
            # demonstrated this as a newly emitted ``T >`` with *no* filename
            # prompt: the first ``save`` was never accepted because the timed
            # request had already been replaced.  A new timed input request is
            # exact protocol evidence that no SAVE dialogue is active, so retry
            # SAVE against that new request.  Do not retry on ordinary ``>``
            # prompts; that would risk submitting duplicate game input.
            retry_fresh = current_text[max(before, timed_retry_scan_from):]
            timed_requests = list(re.finditer(r"(?m)^(T|t|D)(?:[ \t]|$)", retry_fresh))
            if not filename_answered and timed_requests:
                latest = timed_requests[-1]
                timed_retry_scan_from = max(before, timed_retry_scan_from) + latest.end()
                _send_bytes(b"save\n")
                save_submit_count += 1
                continue

            if process.poll() is not None:
                raise RuntimeError(
                    "interpreter exited while exporting deterministic Lead checkpoint"
                    f"\n--- interpreter tail ---\n{_last_output_excerpt(current_text)}"
                )
        else:
            raise RuntimeError(
                "timed out waiting for dfrotz to write deterministic Lead checkpoint"
                f" filename_prompt_seen={filename_answered}"
                f" save_submits={save_submit_count}"
                f"\n--- interpreter tail ---\n{_last_output_excerpt(decoded())}"
            )

        if created is None or not created.is_file():
            raise RuntimeError(f"dfrotz did not create live Lead checkpoint: {created}")

        shutil.copy2(created, temporary)
        created.unlink(missing_ok=True)
        os.replace(temporary, destination)

        # Do not publish the completed turn until Frotz has returned to a real
        # game input request.  ``}`` and ``D`` are valid dfrotz line-input markers
        # and commonly occur when an interpreter-level SAVE returns to the line
        # editor with buffered text.
        next_prompt_end, next_marker = _wait_for_input_request(before, allow_inline_tail=True)
        if next_marker in {"}", "D"}:
            # Drop any line-editor residue before the next deterministic command.
            # This is a dfrotz control escape, not a game command and therefore
            # does not alter the Z-machine state captured above.
            _send_bytes(b"\\d")
        return next_prompt_end

    try:
        while command_index < len(commands):
            now = time.monotonic()
            if now >= deadline or now >= command_deadline:
                timeout_kind = "overall" if now >= deadline else "input-inactivity"
                raise RuntimeError(
                    f"{timeout_kind} timeout waiting for input before command "
                    f"{command_index + 1}/{len(commands)} ({commands[command_index]!r})\n"
                    f"--- interpreter tail ---\n{_last_output_excerpt(decoded())}"
                )
            pump(0.01 if backend in {"bocfel", "javascript"} else 0.10)
            text = decoded()
            fresh = text[scan_from:]
            # A final-question prompt before the program is exhausted means the
            # canonical run ended early (death or another terminal outcome).
            # Stop immediately; never feed ordinary Solution commands into the
            # restart/restore/quit menu, because doing so destroys the location
            # of the first real divergence.
            if _final_question_seen(fresh):
                completed_response = text[response_start:]
                if active_submission is not None:
                    submission_kind, submission_command, submission_index = active_submission
                    command_transcript.append(ReplayStep(
                        kind=submission_kind,
                        command=submission_command,
                        response=completed_response,
                        baseline_index=submission_index,
                    ))
                    active_submission = None
                return ReplayResult(
                    transcript=text,
                    commands_sent=command_index,
                    terminal_reason="premature_final_question",
                    last_response=completed_response,
                    command_transcript=tuple(command_transcript),
                )
            # A declared runtime conditional response must get first refusal on
            # story-side clarification prompts.  The generic prompt watchdog is
            # intentionally conservative and can recognize a clarification
            # before the normal input-request path below has had a chance to
            # attach it to the command that caused it.  Do not abort in that
            # case: let the ordinary marker processing record the baseline
            # response and submit the declared clarification without advancing
            # the Solution PC.
            declared_conditional_prompt = False
            if active_submission is not None and target.runtime_conditional_responses:
                submission_kind, submission_command, _submission_index = active_submission
                if submission_kind == "baseline":
                    pending_response = text[response_start:]
                    declared_conditional_prompt = any(
                        submission_command.casefold() == rule_trigger.casefold()
                        and re.search(
                            prompt_pattern,
                            pending_response,
                            flags=re.IGNORECASE | re.MULTILINE,
                        ) is not None
                        for rule_trigger, prompt_pattern, _conditional_response
                        in target.runtime_conditional_responses
                    )
            if _conditional_prompt_seen(fresh) and not declared_conditional_prompt:
                completed_response = text[response_start:]
                if active_submission is not None:
                    submission_kind, submission_command, submission_index = active_submission
                    command_transcript.append(ReplayStep(
                        kind=submission_kind,
                        command=submission_command,
                        response=completed_response,
                        baseline_index=submission_index,
                    ))
                    active_submission = None
                return ReplayResult(
                    transcript=text,
                    commands_sent=command_index,
                    terminal_reason="conditional_prompt_required",
                    last_response=completed_response,
                    command_transcript=tuple(command_transcript),
                )
            # lt1 prefixes an input request at the beginning of a line: '>' for
            # ordinary line input, ')' for single-character input, and their
            # timed variants T/t.  Consume only the newest request so prior
            # prompts cannot trigger duplicate command submission.
            matches = list(re.finditer(r"(?m)^(>|\)|}|T|t|D)(?:[ \t]|$)", fresh))
            if not matches:
                if process.poll() is not None:
                    raise RuntimeError(
                        f"interpreter exited before command {command_index + 1}/{len(commands)} "
                        f"({commands[command_index]!r}) exit={process.returncode}\n"
                        f"--- interpreter tail ---\n{_last_output_excerpt(text)}"
                    )
                continue
            match = matches[-1]
            marker = match.group(1)

            # The input request terminates the response to the previously
            # submitted command.  Record that command/result pair for every
            # target, not only CCA.  The transcript is durable game/replay data
            # and must remain useful when a Zork validation diverges too.
            completed_response = ""
            completed_step: ReplayStep | None = None
            prompt_consumed_to = scan_from + match.end()
            if command_index > 0:
                response_end = scan_from + match.start()
                completed_response = text[response_start:response_end]
                if active_submission is not None:
                    submission_kind, submission_command, submission_index = active_submission
                    completed_step = ReplayStep(
                        kind=submission_kind,
                        command=submission_command,
                        response=completed_response,
                        baseline_index=submission_index,
                        next_input_marker=marker,
                    )
                    command_transcript.append(completed_step)
                    active_submission = None
                    if step_snapshot_path is not None:
                        prompt_consumed_to = _export_live_checkpoint(Path(step_snapshot_path), prompt_consumed_to)
                        text = decoded()
                        response_start = len(text)
                    if step_callback is not None:
                        step_callback(completed_step)

            # Death invalidates the durable VM state for every story, not just
            # CCA.  Stop at the command that caused it rather than continuing
            # to feed the remaining Solution into a reincarnated/restarted
            # state and producing hundreds of misleading downstream failures.
            if command_index > 0 and re.search(
                r"(?is)\*{2,}\s*You have died\s*\*{2,}|\bI(?:'m| am) afraid you are dead\b",
                completed_response,
            ):
                return ReplayResult(
                    transcript=text,
                    commands_sent=command_index,
                    terminal_reason="player_died",
                    last_response=completed_response,
                    command_transcript=tuple(command_transcript),
                )

            # Wizard mechanics can interrupt any completed command. Temporary
            # status spells own subsequent input until their source-defined
            # expiration text appears. WAIT commands do not advance the baseline
            # Solution PC.  A whispered spell can instead be recognized from its
            # first source-defined effect; if that effect blocked the just-issued
            # baseline command, replay retries that command after the spell clears.
            if target.runtime_wizard_rules and command_index > 0:
                if active_wizard_rule is not None:
                    expired_by_text = bool(active_wizard_rule.expiration_pattern) and re.search(
                        active_wizard_rule.expiration_pattern, completed_response,
                        flags=re.IGNORECASE | re.MULTILINE,
                    ) is not None
                    expired_silently = (
                        active_wizard_rule.release_after_max_waits
                        and wizard_wait_count >= active_wizard_rule.max_waits
                    )
                    if expired_by_text or expired_silently:
                        cleared_rule = active_wizard_rule
                        log(
                            f"replay wizard clear runtime={runtime.name} seed={random_seed} "
                            f"spell={cleared_rule.name!r} waits={wizard_wait_count}"
                        )
                        active_wizard_rule = None
                        wizard_wait_count = 0
                        if pending_wizard_retry_command is not None:
                            retry_command = pending_wizard_retry_command
                            pending_wizard_retry_command = None
                            scan_from = prompt_consumed_to
                            response_start = len(text)
                            if marker in {")", "t"}:
                                value = retry_command.strip()
                                if not value:
                                    raise RuntimeError("empty wizard retry command")
                                _send_bytes(value[0].encode("utf-8"))
                            else:
                                _send_bytes((retry_command + "\n").encode("utf-8"))
                            active_submission = ("wizard", retry_command, None)
                            last_submission_was_event = False
                            last_submission_was_conditional = False
                            command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                            log(
                                f"replay wizard retry runtime={runtime.name} seed={random_seed} "
                                f"spell={cleared_rule.name!r} command={retry_command!r}"
                            )
                            continue
                    else:
                        if wizard_wait_count >= active_wizard_rule.max_waits:
                            return ReplayResult(
                                transcript=text, commands_sent=command_index,
                                terminal_reason=f"wizard_spell_wait_limit_exceeded:{active_wizard_rule.name}",
                                last_response=completed_response,
                                command_transcript=tuple(command_transcript),
                            )
                        wizard_wait_count += 1
                        wizard_command = active_wizard_rule.wait_command
                        scan_from = prompt_consumed_to
                        response_start = len(text)
                        if marker in {")", "t"}:
                            value = wizard_command.strip()
                            if not value:
                                raise RuntimeError("empty wizard wait command")
                            _send_bytes(value[0].encode("utf-8"))
                        else:
                            _send_bytes((wizard_command + "\n").encode("utf-8"))
                        active_submission = ("wizard", wizard_command, None)
                        last_submission_was_event = False
                        last_submission_was_conditional = False
                        command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                        log(
                            f"replay wizard wait runtime={runtime.name} seed={random_seed} "
                            f"spell={active_wizard_rule.name!r} "
                            f"wait={wizard_wait_count}/{active_wizard_rule.max_waits}"
                        )
                        continue

                if active_wizard_rule is None:
                    for wizard_rule in target.runtime_wizard_rules:
                        activated_by_cast = bool(wizard_rule.activation_pattern) and re.search(
                            wizard_rule.activation_pattern, completed_response,
                            flags=re.IGNORECASE | re.MULTILINE,
                        ) is not None
                        activated_by_effect = bool(wizard_rule.effect_pattern) and re.search(
                            wizard_rule.effect_pattern, completed_response,
                            flags=re.IGNORECASE | re.MULTILINE,
                        ) is not None
                        already_expired = bool(wizard_rule.expiration_pattern) and re.search(
                            wizard_rule.expiration_pattern, completed_response,
                            flags=re.IGNORECASE | re.MULTILINE,
                        ) is not None
                        if (activated_by_cast or activated_by_effect) and not already_expired:
                            active_wizard_rule = wizard_rule
                            if (
                                activated_by_effect
                                and wizard_rule.retry_failed_baseline
                                and last_submitted_baseline_command
                            ):
                                pending_wizard_retry_command = last_submitted_baseline_command
                            else:
                                pending_wizard_retry_command = None
                            wizard_wait_count = 1
                            wizard_command = wizard_rule.wait_command
                            log(
                                f"replay wizard start runtime={runtime.name} seed={random_seed} "
                                f"spell={wizard_rule.name!r} baseline={command_index} "
                                f"detected={'effect' if activated_by_effect and not activated_by_cast else 'cast'} "
                                f"max_waits={wizard_rule.max_waits}"
                            )
                            scan_from = prompt_consumed_to
                            response_start = len(text)
                            if marker in {")", "t"}:
                                value = wizard_command.strip()
                                if not value:
                                    raise RuntimeError("empty wizard wait command")
                                _send_bytes(value[0].encode("utf-8"))
                            else:
                                _send_bytes((wizard_command + "\n").encode("utf-8"))
                            active_submission = ("wizard", wizard_command, None)
                            last_submission_was_event = False
                            last_submission_was_conditional = False
                            command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                            log(
                                f"replay wizard wait runtime={runtime.name} seed={random_seed} "
                                f"spell={wizard_rule.name!r} wait=1/{wizard_rule.max_waits}"
                            )
                            break
                    if active_wizard_rule is not None:
                        continue

            # A declared combat loop owns parser input until the victory text is
            # observed.  It never advances the baseline Solution PC.  This makes
            # combat duration responsive to the exact VM/RNG while keeping the
            # canonical puzzle route literal and deterministic.
            if active_combat_rule is not None and command_index > 0:
                last_step = command_transcript[-1] if command_transcript else None
                last_combat_command = last_step.command if last_step is not None else ""

                if (
                    active_combat_rule.engagement_pattern
                    and last_combat_command.casefold() in {
                        active_combat_rule.trigger_command.casefold(),
                        active_combat_rule.seek_command.casefold(),
                    }
                ):
                    combat_seek_count += 1
                    if re.search(
                        active_combat_rule.engagement_pattern,
                        completed_response,
                        flags=re.IGNORECASE | re.MULTILINE,
                    ):
                        pending_combat_commands.append(active_combat_rule.attack_command)
                        log(
                            f"replay combat encounter runtime={runtime.name} seed={random_seed} "
                            f"trigger={active_combat_rule.trigger_command!r} seeks={combat_seek_count}"
                        )
                    else:
                        if combat_seek_count >= active_combat_rule.max_seek_rounds:
                            return ReplayResult(
                                transcript=text,
                                commands_sent=command_index,
                                terminal_reason="combat_encounter_limit_exceeded",
                                last_response=completed_response,
                                command_transcript=tuple(command_transcript),
                            )
                        pending_combat_commands.append(active_combat_rule.seek_command)
                        if combat_seek_count == 1 or combat_seek_count % 10 == 0:
                            log(
                                f"replay combat seek runtime={runtime.name} seed={random_seed} "
                                f"command={active_combat_rule.seek_command!r} "
                                f"seek={combat_seek_count}/{active_combat_rule.max_seek_rounds}"
                            )

                elif (
                    isinstance(active_combat_rule, RuntimeHoodedFigureRule)
                    and last_combat_command.casefold() == active_combat_rule.release_command.casefold()
                ):
                    if not re.search(
                        active_combat_rule.release_pattern,
                        completed_response,
                        flags=re.IGNORECASE | re.MULTILINE,
                    ):
                        # TAKE HOOD is itself an observed-state probe.  Zork III
                        # has two adjacent opponent wound bands: "some wounds /
                        # probably not capable of hindering your movement" and
                        # the true "badly hurt and defenseless" mercy window.
                        # The former is close enough to justify trying the hood,
                        # but the VM can still reject it with "cannot get close
                        # enough".  That rejection is not a replay divergence:
                        # keep Boss ownership, let the VM's counter-attack advance
                        # combat/RNG state, and resume attacking until a later
                        # TAKE HOOD is actually accepted.  This also avoids the
                        # old rigid "seven rounds then hood" failure mode.
                        if combat_round_count >= active_combat_rule.max_rounds:
                            return ReplayResult(
                                transcript=text,
                                commands_sent=command_index,
                                terminal_reason="hooded_figure_combat_limit_exceeded",
                                last_response=completed_response,
                                command_transcript=tuple(command_transcript),
                            )
                        pending_combat_commands.clear()
                        pending_combat_commands.append(active_combat_rule.attack_command)
                        log(
                            f"replay hooded figure release rejected runtime={runtime.name} "
                            f"seed={random_seed} rounds={combat_round_count}; resuming combat"
                        )
                    else:
                        cleared_combat_rule = active_combat_rule
                        active_combat_rule = None
                        pending_combat_commands.clear()
                        log(
                            f"replay hooded figure clear runtime={runtime.name} seed={random_seed} "
                            f"rounds={combat_round_count} release={cleared_combat_rule.release_command!r}"
                        )
                        combat_round_count = 0
                        combat_seek_count = 0
                        for _ in range(cleared_combat_rule.suppress_baseline_count):
                            if command_index >= len(commands):
                                break
                            suppressed = commands[command_index]
                            command_transcript.append(ReplayStep(
                                kind="suppressed",
                                command=suppressed,
                                response=(
                                    f"<suppressed by Hooded Figure; "
                                    f"required state and hood release already observed>"
                                ),
                                baseline_index=command_index + 1,
                            ))
                            log(
                                f"replay hooded figure suppress baseline runtime={runtime.name} "
                                f"seed={random_seed} baseline={command_index + 1} command={suppressed!r}"
                            )
                            command_index += 1
                        continue
                    cleared_combat_rule = None
                elif last_combat_command.casefold() == active_combat_rule.attack_command.casefold():
                    combat_round_count += 1
                    if re.search(
                        active_combat_rule.victory_pattern,
                        completed_response,
                        flags=re.IGNORECASE | re.MULTILINE,
                    ):
                        if isinstance(active_combat_rule, RuntimeHoodedFigureRule):
                            pending_combat_commands.clear()
                            pending_combat_commands.append(active_combat_rule.release_command)
                            log(
                                f"replay hooded figure release runtime={runtime.name} seed={random_seed} "
                                f"rounds={combat_round_count} command={active_combat_rule.release_command!r}"
                            )
                        else:
                            log(
                                f"replay combat victory runtime={runtime.name} seed={random_seed} "
                                f"trigger={active_combat_rule.trigger_command!r} rounds={combat_round_count}"
                            )
                            cleared_combat_rule = active_combat_rule
                            active_combat_rule = None
                            pending_combat_commands.clear()
                            combat_round_count = 0
                            combat_seek_count = 0
                            for _ in range(cleared_combat_rule.suppress_baseline_count):
                                if command_index >= len(commands):
                                    break
                                suppressed = commands[command_index]
                                command_transcript.append(ReplayStep(
                                    kind="suppressed",
                                    command=suppressed,
                                    response=(
                                        f"<suppressed by reactive combat; "
                                        f"goal state already observed>"
                                    ),
                                    baseline_index=command_index + 1,
                                ))
                                log(
                                    f"replay combat suppress baseline runtime={runtime.name} "
                                    f"seed={random_seed} baseline={command_index + 1} "
                                    f"command={suppressed!r}"
                                )
                                command_index += 1
                    else:
                        if combat_round_count >= active_combat_rule.max_rounds:
                            return ReplayResult(
                                transcript=text,
                                commands_sent=command_index,
                                terminal_reason="combat_round_limit_exceeded",
                                last_response=completed_response,
                                command_transcript=tuple(command_transcript),
                            )
                        recovery_commands: tuple[str, ...] = ()
                        for recovery_pattern, commands_for_recovery in active_combat_rule.recovery_responses:
                            if re.search(
                                recovery_pattern,
                                completed_response,
                                flags=re.IGNORECASE | re.MULTILINE,
                            ):
                                recovery_commands = commands_for_recovery
                                break
                        pending_combat_commands.extend(recovery_commands)
                        pending_combat_commands.append(active_combat_rule.attack_command)

                # A recovery command (for example TAKE SWORD) gets its own VM
                # turn.  Reject an unambiguous parser failure before attacking
                # again, otherwise submit the next queued combat command now.
                elif last_combat_command and pending_combat_commands:
                    recovery_failure = _walkthrough_command_failure(completed_response)
                    if recovery_failure is not None:
                        return ReplayResult(
                            transcript=text,
                            commands_sent=command_index,
                            terminal_reason=f"combat_recovery_failed:{recovery_failure}",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )

                if active_combat_rule is not None and pending_combat_commands:
                    combat_command = pending_combat_commands.pop(0)
                    scan_from = prompt_consumed_to
                    response_start = len(text)
                    if marker in {")", "t"}:
                        value = combat_command.strip()
                        if not value:
                            raise RuntimeError("empty combat command")
                        _send_bytes(value[0].encode("utf-8"))
                    else:
                        _send_bytes((combat_command + "\n").encode("utf-8"))
                    active_submission = ("combat", combat_command, None)
                    last_submission_was_event = False
                    last_submission_was_conditional = False
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay combat runtime={runtime.name} seed={random_seed} "
                        f"command={combat_command!r} round={combat_round_count + 1}/"
                        f"{active_combat_rule.max_rounds} queued_remaining={len(pending_combat_commands)}"
                    )
                    continue

            # Stochastic acquisition mechanics own parser input while an item
            # must be physically recovered before the baseline may continue.
            if active_acquire_rule is not None:
                success = re.search(
                    active_acquire_rule.success_pattern,
                    completed_response,
                    flags=re.IGNORECASE | re.MULTILINE,
                ) is not None
                release_context = (
                    not active_acquire_rule.release_context_pattern
                    or re.search(
                        active_acquire_rule.release_context_pattern,
                        completed_response,
                        flags=re.IGNORECASE | re.MULTILINE,
                    ) is not None
                )

                if acquire_phase == "post_success":
                    if not release_context:
                        return ReplayResult(
                            transcript=text, commands_sent=command_index,
                            terminal_reason=f"acquire_release_context_failed:{active_acquire_rule.name}",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    success = True

                if success:
                    if (
                        active_acquire_rule.post_success_command
                        and not release_context
                        and acquire_phase != "post_success"
                    ):
                        acquire_command = active_acquire_rule.post_success_command
                        acquire_phase = "post_success"
                        scan_from = prompt_consumed_to
                        response_start = len(text)
                        _send_bytes((acquire_command + "\n").encode("utf-8"))
                        active_submission = ("acquire", acquire_command, None)
                        command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                        log(
                            f"replay acquire surface runtime={runtime.name} seed={random_seed} "
                            f"boss={active_acquire_rule.name!r} command={acquire_command!r}"
                        )
                        continue

                    cleared_acquire_rule = active_acquire_rule
                    active_acquire_rule = None
                    acquire_attempt_count = 0
                    acquire_phase = ""
                    for _ in range(cleared_acquire_rule.suppress_baseline_count):
                        if command_index >= len(commands):
                            break
                        suppressed = commands[command_index]
                        command_transcript.append(ReplayStep(
                            kind="suppressed", command=suppressed,
                            response=f"<suppressed by {cleared_acquire_rule.name}; acquisition state observed>",
                            baseline_index=command_index + 1,
                        ))
                        log(
                            f"replay acquire suppress baseline runtime={runtime.name} seed={random_seed} "
                            f"boss={cleared_acquire_rule.name!r} baseline={command_index + 1} "
                            f"command={suppressed!r}"
                        )
                        command_index += 1
                else:
                    acquire_attempt_count += 1
                    if acquire_attempt_count > active_acquire_rule.max_attempts:
                        return ReplayResult(
                            transcript=text, commands_sent=command_index,
                            terminal_reason=f"acquire_attempt_limit_exceeded:{active_acquire_rule.name}",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    acquire_command = active_acquire_rule.retry_command
                    for response_pattern, recovery_command in active_acquire_rule.recovery_responses:
                        if re.search(response_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE):
                            acquire_command = recovery_command
                            break
                    acquire_phase = "acquire"
                    scan_from = prompt_consumed_to
                    response_start = len(text)
                    _send_bytes((acquire_command + "\n").encode("utf-8"))
                    active_submission = ("acquire", acquire_command, None)
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay acquire runtime={runtime.name} seed={random_seed} "
                        f"boss={active_acquire_rule.name!r} command={acquire_command!r} "
                        f"attempt={acquire_attempt_count}/{active_acquire_rule.max_attempts} "
                        f"held_baseline={command_index + 1}"
                    )
                    continue

            # Probabilistic maze mechanics own parser input while a baseline
            # command is parked.  Unlike ordinary walkthrough movement, failed
            # exits are expected observations here, not replay failures.
            if active_maze_rule is not None:
                if re.search(
                    active_maze_rule.target_context_pattern,
                    completed_response,
                    flags=re.IGNORECASE | re.MULTILINE,
                ):
                    log(
                        f"replay maze target runtime={runtime.name} seed={random_seed} "
                        f"boss={active_maze_rule.name!r} attempts={maze_attempt_count} "
                        f"baseline={command_index + 1}"
                    )
                    suppress_count = active_maze_rule.suppress_baseline_count
                    cleared_maze_rule = active_maze_rule
                    active_maze_rule = None
                    maze_attempt_count = 0
                    maze_probe_index = 0
                    for _ in range(suppress_count):
                        if command_index >= len(commands):
                            break
                        suppressed = commands[command_index]
                        command_transcript.append(ReplayStep(
                            kind="suppressed",
                            command=suppressed,
                            response=f"<suppressed by {cleared_maze_rule.name}; target state observed>",
                            baseline_index=command_index + 1,
                        ))
                        log(
                            f"replay maze suppress baseline runtime={runtime.name} seed={random_seed} "
                            f"boss={cleared_maze_rule.name!r} baseline={command_index + 1} "
                            f"command={suppressed!r}"
                        )
                        command_index += 1
                else:
                    maze_attempt_count += 1
                    if maze_attempt_count >= active_maze_rule.max_attempts:
                        return ReplayResult(
                            transcript=text,
                            commands_sent=command_index,
                            terminal_reason=f"maze_attempt_limit_exceeded:{active_maze_rule.name}",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    maze_command = active_maze_rule.probe_commands[
                        maze_probe_index % len(active_maze_rule.probe_commands)
                    ]
                    maze_probe_index += 1
                    scan_from = prompt_consumed_to
                    response_start = len(text)
                    _send_bytes((maze_command + "\n").encode("utf-8"))
                    active_submission = ("maze", maze_command, None)
                    last_submission_was_event = False
                    last_submission_was_conditional = False
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay maze runtime={runtime.name} seed={random_seed} "
                        f"boss={active_maze_rule.name!r} command={maze_command!r} "
                        f"attempt={maze_attempt_count}/{active_maze_rule.max_attempts} "
                        f"held_baseline={command_index + 1}"
                    )
                    continue

            # Carousel mechanics own parser input until the requested target
            # room is actually reached.  The VM-selected destination is observed,
            # its deterministic return exit is used, and another randomized exit
            # attempt is made without advancing the baseline program counter.
            if active_carousel_rule is not None and command_index > 0:
                if re.search(active_carousel_rule.target_room_pattern, completed_response,
                             flags=re.IGNORECASE | re.MULTILINE):
                    log(
                        f"replay carousel target runtime={runtime.name} seed={random_seed} "
                        f"attempts={carousel_attempt_count} baseline={command_index}"
                    )
                    active_carousel_rule = None
                    pending_carousel_commands.clear()
                    carousel_phase = ""
                    carousel_attempt_count = 0
                elif carousel_phase in {"trigger", "retry"}:
                    return_command = None
                    destination_pattern = None
                    for room_pattern, room_return_command in active_carousel_rule.return_commands:
                        if re.search(room_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE):
                            return_command = room_return_command
                            destination_pattern = room_pattern
                            break
                    if return_command is None:
                        return ReplayResult(
                            transcript=text, commands_sent=command_index,
                            terminal_reason="carousel_unrecognized_destination",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    pending_carousel_commands.append(return_command)
                    carousel_phase = "return"
                    log(
                        f"replay carousel destination runtime={runtime.name} seed={random_seed} "
                        f"attempt={carousel_attempt_count}/{active_carousel_rule.max_attempts} "
                        f"return={return_command!r} room_pattern={destination_pattern!r}"
                    )
                elif carousel_phase == "return":
                    if not re.search(active_carousel_rule.carousel_room_pattern, completed_response,
                                     flags=re.IGNORECASE | re.MULTILINE):
                        return ReplayResult(
                            transcript=text, commands_sent=command_index,
                            terminal_reason="carousel_return_failed",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    if carousel_attempt_count >= active_carousel_rule.max_attempts:
                        return ReplayResult(
                            transcript=text, commands_sent=command_index,
                            terminal_reason="carousel_attempt_limit_exceeded",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    carousel_attempt_count += 1
                    pending_carousel_commands.append(active_carousel_rule.retry_command)
                    carousel_phase = "retry"

                if active_carousel_rule is not None and pending_carousel_commands:
                    carousel_command = pending_carousel_commands.pop(0)
                    scan_from = prompt_consumed_to
                    response_start = len(text)
                    if marker in {")", "t"}:
                        value = carousel_command.strip()
                        if not value:
                            raise RuntimeError("empty carousel command")
                        _send_bytes(value[0].encode("utf-8"))
                    else:
                        _send_bytes((carousel_command + "\n").encode("utf-8"))
                    active_submission = ("carousel", carousel_command, None)
                    last_submission_was_event = False
                    last_submission_was_conditional = False
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay carousel runtime={runtime.name} seed={random_seed} "
                        f"command={carousel_command!r} attempt={carousel_attempt_count}/"
                        f"{active_carousel_rule.max_attempts} phase={carousel_phase}"
                    )
                    continue

            # Robot owns parser input while robot-controlled machinery makes
            # the declared navigation step stochastic. This is intentionally
            # distinct from the Carousel room mechanic.
            if active_robot_rule is not None and command_index > 0:
                if re.search(active_robot_rule.target_room_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE):
                    log(f"replay robot target runtime={runtime.name} seed={random_seed} attempts={robot_attempt_count} baseline={command_index}")
                    active_robot_rule = None
                    pending_robot_commands.clear()
                    robot_phase = ""
                    robot_attempt_count = 0
                elif robot_phase in {"trigger", "retry"}:
                    return_command = None
                    destination_pattern = None
                    for room_pattern, room_return_command in active_robot_rule.return_commands:
                        if re.search(room_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE):
                            return_command, destination_pattern = room_return_command, room_pattern
                            break
                    if return_command is None:
                        return ReplayResult(transcript=text, commands_sent=command_index, terminal_reason="robot_unrecognized_destination", last_response=completed_response, command_transcript=tuple(command_transcript))
                    pending_robot_commands.append(return_command)
                    robot_phase = "return"
                    log(f"replay robot destination runtime={runtime.name} seed={random_seed} attempt={robot_attempt_count}/{active_robot_rule.max_attempts} return={return_command!r} room_pattern={destination_pattern!r}")
                elif robot_phase == "return":
                    if not re.search(active_robot_rule.hub_room_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE):
                        return ReplayResult(transcript=text, commands_sent=command_index, terminal_reason="robot_return_failed", last_response=completed_response, command_transcript=tuple(command_transcript))
                    if robot_attempt_count >= active_robot_rule.max_attempts:
                        return ReplayResult(transcript=text, commands_sent=command_index, terminal_reason="robot_attempt_limit_exceeded", last_response=completed_response, command_transcript=tuple(command_transcript))
                    robot_attempt_count += 1
                    pending_robot_commands.append(active_robot_rule.retry_command)
                    robot_phase = "retry"
                if active_robot_rule is not None and pending_robot_commands:
                    robot_command = pending_robot_commands.pop(0)
                    scan_from = prompt_consumed_to; response_start = len(text)
                    if marker in {")", "t"}:
                        value = robot_command.strip()
                        if not value: raise RuntimeError("empty robot command")
                        _send_bytes(value[0].encode("utf-8"))
                    else:
                        _send_bytes((robot_command + "\n").encode("utf-8"))
                    active_submission = ("robot", robot_command, None)
                    last_submission_was_event = False; last_submission_was_conditional = False
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(f"replay robot runtime={runtime.name} seed={random_seed} command={robot_command!r} attempt={robot_attempt_count}/{active_robot_rule.max_attempts} phase={robot_phase}")
                    continue

            # CCA additionally inspects each completed response before consuming
            # another baseline command so parser failures branch immediately.
            if detect_command_failures and command_index > 0:
                trigger_command = last_submitted_baseline_command or commands[command_index - 1]

                # A proven story-side prompt is answered here without advancing
                # the baseline Solution program counter.  This keeps conditional
                # input attached to the action that caused it and prevents the
                # next ordinary parser command from being consumed as an answer.
                if not last_submission_was_conditional:
                    for rule_trigger, prompt_pattern, conditional_response in target.runtime_conditional_responses:
                        if (
                            trigger_command.casefold() == rule_trigger.casefold()
                            and re.search(prompt_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE)
                        ):
                            scan_from = prompt_consumed_to
                            response_start = len(text)
                            if marker in {")", "t"}:
                                value = conditional_response.strip()
                                if not value:
                                    raise RuntimeError(
                                        f"empty conditional response for {trigger_command!r}"
                                    )
                                _send_bytes(value[0].encode("utf-8"))
                            else:
                                _send_bytes((conditional_response + "\n").encode("utf-8"))
                            active_submission = ("conditional", conditional_response, None)
                            last_submission_was_conditional = True
                            command_deadline = min(
                                deadline, time.monotonic() + command_idle_timeout
                            )
                            log(
                                f"replay conditional runtime={runtime.name} seed={random_seed} "
                                f"trigger={trigger_command!r} response={conditional_response!r}"
                            )
                            break
                    else:
                        conditional_response = None
                    if conditional_response is not None:
                        continue

                    if any(
                        trigger_command.casefold() == probe.casefold()
                        for probe in target.prompt_probe_after_commands
                    ):
                        return ReplayResult(
                            transcript=text,
                            commands_sent=command_index,
                            terminal_reason=f"prompt_probe_required:{trigger_command}",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )

                # Random-event branches are also literal parser commands, but
                # they are not part of the baseline program counter.  Match an
                # event only on a baseline/conditional response, queue its
                # declared commands, and submit the first one at this same VM
                # input request.  Responses to injected event commands are not
                # re-matched as fresh events, preventing self-trigger loops.
                if not last_submission_was_event:
                    for event_pattern, event_commands in target.runtime_event_responses:
                        if re.search(event_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE):
                            if not event_commands:
                                raise RuntimeError(f"empty event response for pattern {event_pattern!r}")
                            pending_event_commands.extend(event_commands)
                            event_command = pending_event_commands.pop(0)
                            scan_from = prompt_consumed_to
                            response_start = len(text)
                            if marker in {")", "t"}:
                                value = event_command.strip()
                                if not value:
                                    raise RuntimeError(f"empty event command for pattern {event_pattern!r}")
                                _send_bytes(value[0].encode("utf-8"))
                            else:
                                _send_bytes((event_command + "\n").encode("utf-8"))
                            active_submission = ("event", event_command, None)
                            last_submission_was_event = True
                            last_submission_was_conditional = False
                            command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                            log(
                                f"replay event runtime={runtime.name} seed={random_seed} "
                                f"command={event_command!r} pattern={event_pattern!r}"
                            )
                            break
                    else:
                        event_command = None
                    if event_command is not None:
                        continue

                # Continue a multi-command event branch before returning to the
                # baseline stream.  Each injected command still gets a complete
                # interpreter turn and response.
                if last_submission_was_event and pending_event_commands:
                    retry_scheduled = schedule_event_retry(completed_response)
                    if event_retry_count > max_event_retries:
                        return ReplayResult(
                            transcript=text, commands_sent=command_index,
                            terminal_reason="event_retry_limit_exceeded",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    failure_reason = _walkthrough_command_failure(completed_response)
                    if failure_reason in target.runtime_event_nonfatal_reasons:
                        failure_reason = None
                    if _recoverable_random_event(failure_reason):
                        active_recoverable_events.add(str(failure_reason))
                        log(
                            f"replay recoverable event runtime={runtime.name} seed={random_seed} "
                            f"event={failure_reason} during=event-command"
                        )
                        failure_reason = None
                    if failure_reason is not None:
                        return ReplayResult(
                            transcript=text,
                            commands_sent=command_index,
                            terminal_reason=f"event_command_failed:{failure_reason}",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    event_command = pending_event_commands.pop(0)
                    scan_from = prompt_consumed_to
                    response_start = len(text)
                    if marker in {")", "t"}:
                        value = event_command.strip()
                        if not value:
                            raise RuntimeError("empty queued event command")
                        _send_bytes(value[0].encode("utf-8"))
                    else:
                        _send_bytes((event_command + "\n").encode("utf-8"))
                    active_submission = ("event", event_command, None)
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay event runtime={runtime.name} seed={random_seed} "
                        f"command={event_command!r} queued_remaining={len(pending_event_commands)}"
                    )
                    continue

                # The final response of an injected event command must also be
                # semantically valid before baseline replay resumes.
                if last_submission_was_event:
                    retry_scheduled = schedule_event_retry(completed_response)
                    if event_retry_count > max_event_retries:
                        return ReplayResult(
                            transcript=text, commands_sent=command_index,
                            terminal_reason="event_retry_limit_exceeded",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    failure_reason = _walkthrough_command_failure(completed_response)
                    if failure_reason in target.runtime_event_nonfatal_reasons and pending_event_commands:
                        failure_reason = None
                    if _recoverable_random_event(failure_reason):
                        active_recoverable_events.add(str(failure_reason))
                        log(
                            f"replay recoverable event runtime={runtime.name} seed={random_seed} "
                            f"event={failure_reason} during=event-command"
                        )
                        failure_reason = None
                    if failure_reason is not None:
                        return ReplayResult(
                            transcript=text,
                            commands_sent=command_index,
                            terminal_reason=f"event_command_failed:{failure_reason}",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    if pending_event_commands:
                        event_command = pending_event_commands.pop(0)
                        scan_from = prompt_consumed_to
                        response_start = len(text)
                        if marker in {")", "t"}:
                            value = event_command.strip()
                            if not value:
                                raise RuntimeError("empty queued retry event command")
                            _send_bytes(value[0].encode("utf-8"))
                        else:
                            _send_bytes((event_command + "\n").encode("utf-8"))
                        command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                        log(
                            f"replay event runtime={runtime.name} seed={random_seed} "
                            f"command={event_command!r} queued_remaining={len(pending_event_commands)}"
                        )
                        continue
                    last_submission_was_event = False
                    event_retry_count = 0

                # A carrying-capacity rejection is observed VM state, not a
                # reason to consume another baseline command.  Let a reactive
                # Bank rule stage safe load and retry the exact failed TAKE.
                if completed_step is not None and completed_step.kind == "baseline" and active_bank_rule is None:
                    for bank_rule in target.runtime_bank_rules:
                        if not bank_rule.capacity_failure_pattern or not bank_rule.stage_commands:
                            continue
                        if bank_rule.capacity_command_pattern and re.search(
                            bank_rule.capacity_command_pattern, completed_step.command, flags=re.IGNORECASE
                        ) is None:
                            continue
                        if re.search(
                            bank_rule.capacity_failure_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE
                        ) is None:
                            continue
                        active_bank_rule = bank_rule
                        held_bank_baseline_command = completed_step.command
                        pending_bank_commands = list(bank_rule.stage_commands)
                        command_index = max(0, command_index - 1)
                        bank_command = pending_bank_commands.pop(0)
                        scan_from = prompt_consumed_to
                        response_start = len(text)
                        _send_bytes((bank_command + "\n").encode("utf-8"))
                        active_submission = ("bank", bank_command, None)
                        command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                        log(
                            f"replay bank capacity runtime={runtime.name} seed={random_seed} "
                            f"boss={bank_rule.name!r} held={held_bank_baseline_command!r} command={bank_command!r}"
                        )
                        break
                    if active_bank_rule is not None:
                        continue

                # Bank is a first-class inventory-capacity Boss. Its injected
                # staging commands must succeed before the held baseline command
                # is released. These commands do not advance the Solution PC.
                if active_bank_rule is not None and held_bank_baseline_command is not None:
                    failure_reason = _walkthrough_command_failure(completed_response)
                    if failure_reason is not None:
                        return ReplayResult(
                            transcript=text, commands_sent=command_index,
                            terminal_reason=f"bank_stage_command_failed:{active_bank_rule.name}:{failure_reason}",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    if pending_bank_commands:
                        bank_command = pending_bank_commands.pop(0)
                        scan_from = prompt_consumed_to
                        response_start = len(text)
                        _send_bytes((bank_command + "\n").encode("utf-8"))
                        active_submission = ("bank", bank_command, None)
                        command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                        log(
                            f"replay bank stage runtime={runtime.name} seed={random_seed} "
                            f"boss={active_bank_rule.name!r} command={bank_command!r} "
                            f"remaining={len(pending_bank_commands)}"
                        )
                        continue
                    released_command = held_bank_baseline_command
                    cleared_bank_rule = active_bank_rule
                    active_bank_rule = None
                    held_bank_baseline_command = None
                    if cleared_bank_rule.recovery_room_pattern and cleared_bank_rule.recovery_commands:
                        deferred_bank_recovery_rule = cleared_bank_rule
                        pending_bank_recovery_commands = list(cleared_bank_rule.recovery_commands)
                    scan_from = prompt_consumed_to
                    response_start = len(text)
                    _send_bytes((released_command + "\n").encode("utf-8"))
                    active_submission = ("baseline", released_command, command_index + 1)
                    last_submitted_baseline_command = released_command
                    command_index += 1
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay bank release runtime={runtime.name} seed={random_seed} "
                        f"boss={cleared_bank_rule.name!r} command={released_command!r} "
                        f"baseline={command_index}"
                    )
                    continue

                # Asynchronous actor Boss: once a dependent command proves
                # the actor absent, park that baseline PC and wait for observed
                # presence before retrying it.  Some actors are entrance-event driven,
                # so the Boss may probe by leaving/re-entering rather than WAITing.
                if active_old_man_rule is not None and held_old_man_baseline_command is not None:
                    if re.search(active_old_man_rule.presence_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE):
                        released_command = held_old_man_baseline_command
                        cleared_rule = active_old_man_rule
                        active_old_man_rule = None
                        held_old_man_baseline_command = None
                        scan_from = prompt_consumed_to
                        response_start = len(text)
                        _send_bytes((released_command + "\n").encode("utf-8"))
                        active_submission = ("baseline", released_command, command_index + 1)
                        last_submitted_baseline_command = released_command
                        command_index += 1
                        command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                        log(f"replay old man release runtime={runtime.name} seed={random_seed} boss={cleared_rule.name!r} waits={old_man_wait_count} command={released_command!r} baseline={command_index}")
                        old_man_wait_count = 0
                        old_man_probe_index = 0
                        continue
                    if old_man_wait_count >= active_old_man_rule.max_waits:
                        return ReplayResult(transcript=text, commands_sent=command_index, terminal_reason=f"old_man_wait_limit_exceeded:{active_old_man_rule.name}", last_response=completed_response, command_transcript=tuple(command_transcript))
                    old_man_wait_count += 1
                    probe_command = active_old_man_rule.probe_commands[old_man_probe_index % len(active_old_man_rule.probe_commands)]
                    old_man_probe_index += 1
                    scan_from = prompt_consumed_to
                    response_start = len(text)
                    _send_bytes((probe_command + "\n").encode("utf-8"))
                    active_submission = ("old_man", probe_command, None)
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(f"replay old man probe runtime={runtime.name} seed={random_seed} boss={active_old_man_rule.name!r} probe={probe_command!r} turn={old_man_wait_count}/{active_old_man_rule.max_waits}")
                    continue

                # Earthquake owns WAIT responses while a world-state gate is
                # parked.  Do not let those injected turns flow through the
                # ordinary baseline failure detector.
                if active_earthquake_rule is not None and held_earthquake_baseline_command is not None:
                    if re.search(
                        active_earthquake_rule.event_pattern,
                        completed_response,
                        flags=re.IGNORECASE | re.MULTILINE,
                    ) is not None:
                        released_command = held_earthquake_baseline_command
                        cleared_rule = active_earthquake_rule
                        active_earthquake_rule = None
                        held_earthquake_baseline_command = None
                        scan_from = prompt_consumed_to
                        response_start = len(text)
                        _send_bytes((released_command + "\n").encode("utf-8"))
                        active_submission = ("baseline", released_command, command_index + 1)
                        last_submitted_baseline_command = released_command
                        command_index += 1
                        command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                        log(
                            f"replay earthquake release runtime={runtime.name} seed={random_seed} "
                            f"boss={cleared_rule.name!r} waits={earthquake_wait_count} "
                            f"command={released_command!r} baseline={command_index}"
                        )
                        earthquake_wait_count = 0
                        continue
                    if earthquake_wait_count >= active_earthquake_rule.max_waits:
                        return ReplayResult(
                            transcript=text, commands_sent=command_index,
                            terminal_reason=f"earthquake_wait_limit_exceeded:{active_earthquake_rule.name}",
                            last_response=completed_response,
                            command_transcript=tuple(command_transcript),
                        )
                    earthquake_wait_count += 1
                    wait_command = active_earthquake_rule.wait_command
                    scan_from = prompt_consumed_to
                    response_start = len(text)
                    _send_bytes((wait_command + "\n").encode("utf-8"))
                    active_submission = ("earthquake", wait_command, None)
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay earthquake wait runtime={runtime.name} seed={random_seed} "
                        f"boss={active_earthquake_rule.name!r} "
                        f"wait={earthquake_wait_count}/{active_earthquake_rule.max_waits}"
                    )
                    continue

                # Princess Boss: the Zork II princess/unicorn sequence is an
                # autonomous clock-driven escort.  Keep it active from the
                # observed rescue response through the garden reward.  The
                # upstream verified solution deliberately uses one EAST as a
                # timing/probe turn; under Bocfel that turn can be rejected in
                # Formal Garden while still correctly advancing the daemon.
                for princess_rule in target.runtime_princess_rules:
                    if (
                        active_princess_rule is None
                        and last_submitted_baseline_command
                        and last_submitted_baseline_command.casefold() == princess_rule.trigger_command.casefold()
                        and re.search(princess_rule.activation_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE)
                    ):
                        active_princess_rule = princess_rule
                        log(
                            f"replay princess start runtime={runtime.name} seed={random_seed} "
                            f"baseline={command_index} trigger={last_submitted_baseline_command!r}"
                        )
                        break
                if (
                    active_princess_rule is not None
                    and re.search(active_princess_rule.release_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE)
                ):
                    log(
                        f"replay princess resolved runtime={runtime.name} seed={random_seed} "
                        f"baseline={command_index}"
                    )
                    active_princess_rule = None

                failure_reason = _walkthrough_command_failure(completed_response)
                if (
                    failure_reason is not None
                    and active_princess_rule is not None
                    and command_index == active_princess_rule.nonfatal_probe_baseline_index
                    and last_submitted_baseline_command is not None
                    and last_submitted_baseline_command.casefold() == active_princess_rule.nonfatal_probe_command.casefold()
                    and re.search(active_princess_rule.nonfatal_probe_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE)
                ):
                    log(
                        f"replay princess probe runtime={runtime.name} seed={random_seed} "
                        f"baseline={command_index} command={last_submitted_baseline_command!r} "
                        f"result={failure_reason}; daemon turn accepted"
                    )
                    failure_reason = None
                # Asynchronous-actor activation is driven by the Boss rule's
                # own observed-absence pattern, not by the generic walkthrough
                # failure classifier.  Actor-specific parser text such as
                # "You can't see any man here!" is intentionally not required
                # to be a globally fatal parser failure.
                if active_old_man_rule is None and last_submitted_baseline_command is not None:
                    for old_man_rule in target.runtime_old_man_rules:
                        if (last_submitted_baseline_command.casefold() == old_man_rule.trigger_command.casefold()
                            and re.search(old_man_rule.absent_pattern, completed_response, flags=re.IGNORECASE | re.MULTILINE)):
                            active_old_man_rule = old_man_rule
                            held_old_man_baseline_command = last_submitted_baseline_command
                            command_index -= 1
                            old_man_wait_count = 1
                            old_man_probe_index = 1
                            probe_command = old_man_rule.probe_commands[0]
                            scan_from = prompt_consumed_to
                            response_start = len(text)
                            _send_bytes((probe_command + "\n").encode("utf-8"))
                            active_submission = ("old_man", probe_command, None)
                            command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                            log(f"replay old man start runtime={runtime.name} seed={random_seed} boss={old_man_rule.name!r} held={held_old_man_baseline_command!r} probe={probe_command!r} turn=1/{old_man_rule.max_waits}")
                            failure_reason = None
                            break
                    if active_old_man_rule is not None:
                        continue
                if _recoverable_random_event(failure_reason):
                    active_recoverable_events.add(str(failure_reason))
                    log(
                        f"replay recoverable event runtime={runtime.name} seed={random_seed} "
                        f"event={failure_reason} during=baseline"
                    )
                    failure_reason = None
                if failure_reason is not None:
                    return ReplayResult(
                        transcript=text,
                        commands_sent=command_index,
                        terminal_reason=f"walkthrough_command_failed:{failure_reason}",
                        last_response=completed_response,
                        command_transcript=tuple(command_transcript),
                    )

            scan_from = prompt_consumed_to

            # Recoverable event state can make specific later baseline commands
            # obsolete.  Skip them *before* submission so the executed command
            # stream remains successful.  This is branch semantics, not parser
            # failure tolerance.
            # Suppression consumes a baseline Solution entry, not the VM input
            # request that is already waiting for us.  Keep using this same
            # prompt and advance through any consecutive suppressed entries;
            # waiting for another prompt here deadlocks because no command was
            # sent to the interpreter.
            while command_index < len(commands):
                raw = commands[command_index]
                suppressed_by: str | None = None
                for event_reason, suppressed_commands in target.runtime_event_command_suppressions:
                    if (
                        event_reason in active_recoverable_events
                        and any(raw.casefold() == item.casefold() for item in suppressed_commands)
                    ):
                        suppressed_by = event_reason
                        break
                if suppressed_by is None:
                    break
                command_transcript.append(ReplayStep(
                    kind="suppressed",
                    command=raw,
                    response=f"<suppressed by {suppressed_by}; not sent to interpreter>",
                    baseline_index=command_index + 1,
                ))
                command_index += 1
                command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                log(
                    f"replay suppress baseline runtime={runtime.name} seed={random_seed} "
                    f"command={raw!r} event={suppressed_by}"
                )
            if command_index >= len(commands):
                break

            # Restore temporarily staged capacity load on the next observed
            # return to its safe room, without consuming the Solution PC.
            if deferred_bank_recovery_rule is not None and pending_bank_recovery_commands:
                matched_recovery_room, _recovery_room = _response_matches_room_pattern(
                    completed_response, deferred_bank_recovery_rule.recovery_room_pattern
                )
                if matched_recovery_room:
                    recovery_command = pending_bank_recovery_commands.pop(0)
                    response_start = len(text)
                    _send_bytes((recovery_command + "\n").encode("utf-8"))
                    active_submission = ("bank_recovery", recovery_command, None)
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay bank recover runtime={runtime.name} seed={random_seed} "
                        f"boss={deferred_bank_recovery_rule.name!r} command={recovery_command!r}"
                    )
                    if not pending_bank_recovery_commands:
                        deferred_bank_recovery_rule = None
                    continue

            raw = commands[command_index]

            # Stochastic TAKE Boss: park the baseline before sending a
            # seed-specific acquisition attempt. Retries and recovery movement
            # are runtime-owned and never advance the Solution PC.
            for acquire_rule in target.runtime_acquire_rules:
                if (
                    command_index + 1 == acquire_rule.trigger_baseline_index
                    and raw.casefold() == acquire_rule.trigger_command.casefold()
                ):
                    if active_acquire_rule is not None:
                        raise RuntimeError(f"nested acquire mechanic for {raw!r} is not supported")
                    active_acquire_rule = acquire_rule
                    acquire_attempt_count = 1
                    acquire_phase = "acquire"
                    acquire_command = raw
                    scan_from = prompt_consumed_to
                    response_start = len(text)
                    _send_bytes((acquire_command + "\n").encode("utf-8"))
                    active_submission = ("acquire", acquire_command, None)
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay acquire start runtime={runtime.name} seed={random_seed} "
                        f"boss={acquire_rule.name!r} baseline={command_index + 1} "
                        f"held={raw!r} command={acquire_command!r}"
                    )
                    break
            if active_acquire_rule is not None:
                continue

            # Baseball Diamond and similar probabilistic mazes: park the
            # baseline PC before sending its RNG-specific movement command. The
            # Boss probes until the required observed state exists, then removes
            # only the declared source-walkthrough wandering tail.
            for maze_rule in target.runtime_maze_rules:
                if (
                    command_index + 1 == maze_rule.trigger_baseline_index
                    and raw.casefold() == maze_rule.trigger_command.casefold()
                ):
                    if active_maze_rule is not None:
                        raise RuntimeError(f"nested maze mechanic for {raw!r} is not supported")
                    if not maze_rule.probe_commands:
                        raise RuntimeError(f"maze mechanic {maze_rule.name!r} has no probe commands")
                    active_maze_rule = maze_rule
                    maze_attempt_count = 1
                    maze_probe_index = 1
                    maze_command = maze_rule.probe_commands[0]
                    # The ordinary prompt was already consumed by the common
                    # scan_from advance immediately above. Advancing it a second
                    # time can skip the newly-emitted Frotz ``T >`` request when
                    # the injected probe returns quickly, leaving the replay
                    # parked forever at the held baseline PC.
                    response_start = len(text)
                    _send_bytes((maze_command + "\n").encode("utf-8"))
                    active_submission = ("maze", maze_command, None)
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay maze start runtime={runtime.name} seed={random_seed} "
                        f"boss={maze_rule.name!r} baseline={command_index + 1} "
                        f"held={raw!r} command={maze_command!r}"
                    )
                    break
            if active_maze_rule is not None:
                continue

            # Earthquake: the public Solution assumes the randomized cleft
            # event has happened before EAST at the Great Door.  If this VM/RNG
            # stream reaches the gate early, park the baseline PC and wait for
            # the observed event instead of sending a command known to fail.
            for earthquake_rule in target.runtime_earthquake_rules:
                if (
                    command_index + 1 == earthquake_rule.trigger_baseline_index
                    and raw.casefold() == earthquake_rule.trigger_command.casefold()
                    and re.search(
                        earthquake_rule.event_pattern,
                        text,
                        flags=re.IGNORECASE | re.MULTILINE,
                    ) is None
                ):
                    if active_earthquake_rule is not None:
                        raise RuntimeError(f"nested Earthquake mechanic for {raw!r} is not supported")
                    active_earthquake_rule = earthquake_rule
                    held_earthquake_baseline_command = raw
                    earthquake_wait_count = 1
                    wait_command = earthquake_rule.wait_command
                    response_start = len(text)
                    _send_bytes((wait_command + "\n").encode("utf-8"))
                    active_submission = ("earthquake", wait_command, None)
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay earthquake start runtime={runtime.name} seed={random_seed} "
                        f"boss={earthquake_rule.name!r} baseline={command_index + 1} "
                        f"held={raw!r} command={wait_command!r}"
                    )
                    break
            if active_earthquake_rule is not None and held_earthquake_baseline_command == raw:
                continue

            # Bank Boss: stage inventory without consuming the held baseline PC.
            # This is deliberately runtime state rather than a transformed
            # DROP/TAKE in the canonical command stream.
            for bank_rule in target.runtime_bank_rules:
                if (
                    command_index + 1 == bank_rule.trigger_baseline_index
                    and raw.casefold() == bank_rule.trigger_command.casefold()
                ):
                    if active_bank_rule is not None:
                        raise RuntimeError(f"nested Bank mechanic for {raw!r} is not supported")
                    if not bank_rule.stage_commands:
                        raise RuntimeError(f"Bank mechanic {bank_rule.name!r} has no staging commands")
                    active_bank_rule = bank_rule
                    held_bank_baseline_command = raw
                    pending_bank_commands = list(bank_rule.stage_commands)
                    bank_command = pending_bank_commands.pop(0)
                    scan_from = prompt_consumed_to
                    response_start = len(text)
                    _send_bytes((bank_command + "\n").encode("utf-8"))
                    active_submission = ("bank", bank_command, None)
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay bank start runtime={runtime.name} seed={random_seed} "
                        f"boss={bank_rule.name!r} baseline={command_index + 1} "
                        f"held={raw!r} command={bank_command!r}"
                    )
                    break
            if active_bank_rule is not None and held_bank_baseline_command == raw:
                continue

            # Balloon flight is turn-driven.  A declared leg owns only WAIT/LAND
            # timing; the ordinary Solution still owns fuel, anchoring, boarding,
            # disembarking, and exploration commands.
            if active_balloon_rule is None:
                for balloon_rule in target.runtime_balloon_rules:
                    if command_index + 1 == balloon_rule.start_baseline_index:
                        active_balloon_rule = balloon_rule
                        balloon_wait_count = 0
                        log(f"replay balloon start runtime={runtime.name} seed={random_seed} leg={balloon_rule.name!r} baseline={command_index + 1}")
                        break
            if active_balloon_rule is not None:
                at_target, room = _response_matches_room_pattern(
                    completed_response, active_balloon_rule.target_room_pattern
                )
                if raw.casefold() == active_balloon_rule.wait_command.casefold() and at_target:
                    command_transcript.append(ReplayStep(kind="suppressed", command=raw, response=f"<balloon target {room!r} reached; WAIT not sent>", baseline_index=command_index + 1))
                    command_index += 1
                    log(f"replay balloon target runtime={runtime.name} seed={random_seed} leg={active_balloon_rule.name!r} room={room!r} waits={balloon_wait_count}")
                    continue
                if raw.casefold() == active_balloon_rule.wait_command.casefold():
                    balloon_wait_count += 1
                    if balloon_wait_count > active_balloon_rule.max_waits:
                        return ReplayResult(transcript=text, commands_sent=command_index, terminal_reason=f"balloon_wait_limit_exceeded:{active_balloon_rule.name}", last_response=completed_response, command_transcript=tuple(command_transcript))
                elif not at_target:
                    # Balloon owns the parser until the declared altitude is
                    # actually observed. Never consume later baseline commands
                    # just because a walkthrough's fixed WAIT count ran out.
                    balloon_wait_count += 1
                    if balloon_wait_count > active_balloon_rule.max_waits:
                        return ReplayResult(transcript=text, commands_sent=command_index, terminal_reason=f"balloon_wait_limit_exceeded:{active_balloon_rule.name}", last_response=completed_response, command_transcript=tuple(command_transcript))
                    balloon_command = active_balloon_rule.wait_command
                    scan_from = prompt_consumed_to; response_start = len(text)
                    _send_bytes((balloon_command + "\n").encode("utf-8"))
                    active_submission = ("balloon", balloon_command, None)
                    command_deadline = min(deadline, time.monotonic() + command_idle_timeout)
                    log(
                        f"replay balloon hold runtime={runtime.name} seed={random_seed} "
                        f"leg={active_balloon_rule.name!r} baseline={command_index + 1} "
                        f"held={raw!r} command={balloon_command!r} "
                        f"wait={balloon_wait_count}/{active_balloon_rule.max_waits} room={room!r}"
                    )
                    continue
                else:
                    # The target state is real. Release the held baseline command.
                    # LAND remains baseline-owned for ledges; descent releases the
                    # next ordinary command only after Volcano Bottom is observed.
                    log(
                        f"replay balloon target runtime={runtime.name} seed={random_seed} "
                        f"leg={active_balloon_rule.name!r} room={room!r} "
                        f"waits={balloon_wait_count} release={raw!r}"
                    )
                    active_balloon_rule = None
                    balloon_wait_count = 0

            for robot_rule in target.runtime_robot_rules:
                index_matches = robot_rule.trigger_baseline_index is None or command_index + 1 == robot_rule.trigger_baseline_index
                if robot_rule.trigger_room_pattern:
                    room_matches, room = _response_matches_room_pattern(
                        completed_response, robot_rule.trigger_room_pattern
                    )
                else:
                    room_matches, room = True, _last_room_score(completed_response)[0]
                if raw.casefold() == robot_rule.trigger_command.casefold() and index_matches and room_matches:
                    if active_robot_rule is not None: raise RuntimeError(f"nested robot mechanic for {raw!r} is not supported")
                    active_robot_rule = robot_rule
                    robot_attempt_count = 1
                    robot_phase = "trigger"
                    pending_robot_commands.clear()
                    anchor = f"baseline={command_index + 1}" if robot_rule.trigger_baseline_index is not None else f"room={room!r}"
                    log(f"replay robot start runtime={runtime.name} seed={random_seed} trigger={raw!r} {anchor} max_attempts={robot_rule.max_attempts}")
                    break

            for carousel_rule in target.runtime_carousel_rules:
                index_matches = (
                    carousel_rule.trigger_baseline_index is None
                    or command_index + 1 == carousel_rule.trigger_baseline_index
                )
                context_matches = (
                    not carousel_rule.trigger_context_pattern
                    or re.search(
                        carousel_rule.trigger_context_pattern,
                        completed_response,
                        flags=re.IGNORECASE | re.MULTILINE,
                    ) is not None
                )
                if (
                    raw.casefold() == carousel_rule.trigger_command.casefold()
                    and index_matches
                    and context_matches
                ):
                    if active_carousel_rule is not None:
                        raise RuntimeError(f"nested carousel mechanic for {raw!r} is not supported")
                    active_carousel_rule = carousel_rule
                    carousel_attempt_count = 1
                    carousel_phase = "trigger"
                    pending_carousel_commands.clear()
                    anchor = (
                        f"baseline={command_index + 1}"
                        if carousel_rule.trigger_baseline_index is not None
                        else "baseline=observed-state"
                    )
                    log(
                        f"replay carousel start runtime={runtime.name} seed={random_seed} "
                        f"trigger={raw!r} {anchor} "
                        f"max_attempts={carousel_rule.max_attempts}"
                    )
                    break

            for combat_rule in (
                *target.runtime_combat_rules,
                *target.runtime_hooded_figure_rules,
            ):
                if (
                    raw.casefold() == combat_rule.trigger_command.casefold()
                    and (
                        combat_rule.trigger_baseline_index is None
                        or command_index + 1 == combat_rule.trigger_baseline_index
                    )
                ):
                    if active_combat_rule is not None:
                        raise RuntimeError(
                            f"nested combat loop for {raw!r} is not supported"
                        )
                    active_combat_rule = combat_rule
                    combat_round_count = 0
                    combat_seek_count = 0
                    pending_combat_commands.clear()
                    mechanic_name = (
                        combat_rule.name
                        if isinstance(combat_rule, RuntimeHoodedFigureRule)
                        else "combat"
                    )
                    log(
                        f"replay {mechanic_name.casefold()} start runtime={runtime.name} "
                        f"seed={random_seed} trigger={raw!r} "
                        f"baseline={command_index + 1} max_rounds={combat_rule.max_rounds}"
                    )
                    break

            response_start = len(text)
            last_submission_was_conditional = False
            last_submission_was_event = False
            last_submitted_baseline_command = raw
            active_submission = ("baseline", raw, command_index + 1)
            if marker in {")", "t"}:
                # A character read consumes exactly one key.  Walkthroughs use
                # human words such as "no"/"yes"; send only the intended key
                # and do not leave a newline or trailing characters queued.
                value = raw.strip()
                if not value:
                    raise RuntimeError(f"empty command at character input index {command_index}")
                _send_bytes(value[0].encode("utf-8"))
            else:
                _send_bytes((raw + "\n").encode("utf-8"))
            command_index += 1
            # A command was accepted by the interpreter input layer, so reset
            # the inactivity watchdog for the *next* expected input request.
            # Without this reset the eight-second watchdog measured the whole
            # replay instead of one command-to-command interval.
            command_deadline = min(deadline, time.monotonic() + command_idle_timeout)

            # Keep long solution verification visibly alive.  Log at useful
            # command milestones, and also at a bounded wall-clock cadence for
            # slower interpreters, without flooding normal --update-data logs.
            now = time.monotonic()
            if (
                command_index == len(commands)
                or command_index % 25 == 0
                or now - last_progress_log >= 2.0
            ):
                log(
                    f"replay progress runtime={runtime.name} seed={random_seed} "
                    f"commands_sent={command_index}/{len(commands)}"
                )
                last_progress_log = now

        # Drain the final winning prose/status after the last command.  Do not
        # inject QUIT/Y: those are not part of the proven Solution and can
        # themselves enter story-specific prompts or create recording artifacts.
        quiet_until = time.monotonic() + 1.0
        prior_len = -1
        while time.monotonic() < deadline and time.monotonic() < quiet_until:
            pump(0.01 if backend in {"bocfel", "javascript"} else 0.10)
            if len(transcript) != prior_len:
                prior_len = len(transcript)
                quiet_until = min(deadline, time.monotonic() + 0.35)
        final_text = decoded()
        final_response = final_text[response_start:]
        if active_submission is not None:
            submission_kind, submission_command, submission_index = active_submission
            final_step = ReplayStep(
                kind=submission_kind,
                command=submission_command,
                response=final_response,
                baseline_index=submission_index,
                terminal=True,
            )
            command_transcript.append(final_step)
            active_submission = None
            # A story-finishing command often exits or stops requesting input, so
            # there is no subsequent lt1 prompt at which the normal completion
            # path can publish it.  It is still a completed interpreter input and
            # must advance deterministic Play's baseline PC.  Do not export a
            # post-command SAVE here: a finished story may no longer accept SAVE.
            if step_callback is not None:
                step_callback(final_step)
        return ReplayResult(
            transcript=final_text,
            commands_sent=command_index,
            terminal_reason=None,
            last_response=final_response,
            command_transcript=tuple(command_transcript),
        )
    finally:
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=1.0)
        finally:
            if backend in {"bocfel", "javascript"} or os.name == "nt":
                try:
                    if process.stdin is not None:
                        process.stdin.close()
                except OSError:
                    pass
                if reader_thread is not None:
                    reader_thread.join(timeout=0.5)
                if windows_restore_copy is not None:
                    windows_restore_copy.unlink(missing_ok=True)
            elif master_fd is not None:
                try:
                    os.close(master_fd)
                except OSError:
                    pass
            if live_save_workdir is not None:
                shutil.rmtree(live_save_workdir, ignore_errors=True)



def target_for_story_id(story_id: str) -> SolutionTarget:
    """Return the proven Solution target for one curated story.

    Runtime Play and --update-data intentionally share these declarations so
    Boss/reactive behavior, parser conditionals, and deterministic seeds cannot
    drift into separate implementations.
    """
    wanted = str(story_id or "").strip()
    for target in TARGETS:
        if target.story_id == wanted:
            return target
    from cf.ifserver.data.project_paths import project_root_for_story_id
    from cf.ifserver.data.story_registry import BY_STORY_ID
    spec = BY_STORY_ID.get(wanted)
    target = _authored_target(project_root_for_story_id(wanted),
                              alias=spec.alias if spec else wanted.casefold(),
                              title=spec.title if spec else wanted[6:].replace("-", " "))
    if target is not None:
        return target
    raise KeyError(f"no verified Solution target for story {wanted!r}")


def literal_program_from_verified_replay(replay_path: Path) -> list[dict[str, Any]]:
    """Return the exact interpreter inputs proven by the successful replay.

    Unlike the baseline PC reconstruction, this includes Boss/reactive inputs and
    omits suppressed rows that were never sent to the VM.  Browser Lead uses this
    literal proof with the same JavaScript interpreter and seed, so the app runs
    the exact flow that --update-data proved rather than reimplementing Boss logic.
    """
    result: list[dict[str, Any]] = []
    for line_number, line in enumerate(Path(replay_path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            continue
        kind = str(value.get("kind") or "").strip().casefold()
        command = str(value.get("command") or "").strip()
        if not command or kind == "suppressed":
            continue
        result.append({
            "command": command,
            "kind": kind or "baseline",
            "baseline_index": value.get("baseline_index"),
            "response": str(value.get("response") or ""),
            "terminal": bool(value.get("terminal")),
        })
    if not result:
        raise RuntimeError(f"verified replay has no literal VM inputs: {replay_path}")
    return result


def baseline_program_from_verified_replay(replay_path: Path) -> list[str]:
    """Reconstruct the verifier's baseline PC program from its durable proof.

    ``verified_replay.jsonl`` contains both baseline commands and commands that
    were injected by Boss/reactive mechanics.  Play must never flatten that
    artifact back into literal input.  The ``baseline_index`` field is the
    durable program-counter identity assigned by the verifier; selecting one
    command for each baseline PC recovers the exact program while discarding
    reactive insertions.  Suppressed baseline rows remain part of the program
    because the live Boss engine must make the suppression decision again from
    observed state.
    """
    rows: dict[int, str] = {}
    path = Path(replay_path)
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            continue
        raw_index = value.get("baseline_index")
        if raw_index is None:
            continue
        index = int(raw_index)
        command = str(value.get("command") or "").strip()
        if index <= 0 or not command:
            raise RuntimeError(f"invalid baseline replay row {path}:{line_number}")
        prior = rows.get(index)
        if prior is not None and prior.casefold() != command.casefold():
            raise RuntimeError(
                f"conflicting baseline PC {index} in {path}: {prior!r} vs {command!r}"
            )
        rows[index] = command
    if rows:
        expected = list(range(1, max(rows) + 1))
        missing = [index for index in expected if index not in rows]
        if missing:
            raise RuntimeError(
                f"verified replay baseline PC is not contiguous: missing={missing[:12]} path={path}"
            )
        return [rows[index] for index in expected]

    # Migration path for replay proofs produced before ``baseline_index`` was
    # persisted.  Those files still identify the source of each executed row
    # with ``kind``.  Reconstruct only the Solution program rows and never
    # flatten Boss/reactive rows back into Play.  A suppressed row is a baseline
    # PC command that the live engine must reconsider from current state, so it
    # belongs in the reconstructed program even though no VM bytes were sent in
    # the original verification run.
    legacy_program: list[str] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            continue
        kind = str(value.get("kind") or "").strip().casefold()
        if kind not in {"baseline", "suppressed"}:
            continue
        command = str(value.get("command") or "").strip()
        if not command:
            raise RuntimeError(f"invalid legacy baseline replay row {path}:{line_number}")
        legacy_program.append(command)
    if legacy_program:
        return legacy_program

    raise RuntimeError(
        f"verified replay contains no reconstructable baseline program: {path}. "
        "Re-run --update-data to regenerate the durable replay proof."
    )


def run_verified_program(
    runtime: Path,
    verified_replay_path: Path,
    *,
    story_id: str,
    random_seed: int | None = None,
    timeout: int | None = None,
    step_callback: Callable[[ReplayStep], None] | None = None,
    step_snapshot_path: Path | None = None,
    restore_snapshot: Path | None = None,
    start_command_index: int = 0,
    interpreter_backend: str = "javascript",
) -> ReplayResult:
    """Run deterministic Play through the same PC/Boss engine as --update-data.

    The durable replay artifact is used only to recover the baseline Solution
    program.  Boss commands are *not* replayed from that artifact: they are
    generated again by this engine from the live interpreter responses, exactly
    as they are during update-data verification.
    """
    target = target_for_story_id(story_id)
    commands = baseline_program_from_verified_replay(Path(verified_replay_path))
    seed = max(1, int(target.random_seed if random_seed is None else random_seed))
    effective_timeout = int(timeout or max(90, min(180, len(commands))))
    return _run_dfrotz_command_stream(
        Path(runtime),
        commands,
        target=target,
        timeout=effective_timeout,
        random_seed=seed,
        detect_command_failures=bool(
            target.runtime_conditional_responses
            or target.runtime_event_retries
            or target.runtime_combat_rules
            or target.runtime_carousel_rules
            or target.runtime_acquire_rules
            or target.runtime_maze_rules
            or target.runtime_robot_rules
            or target.runtime_wizard_rules
            or target.runtime_bank_rules
            or target.runtime_balloon_rules
            or target.runtime_earthquake_rules
        ),
        step_callback=step_callback,
        step_snapshot_path=step_snapshot_path,
        restore_snapshot=restore_snapshot,
        start_command_index=start_command_index,
        interpreter_backend=interpreter_backend,
    )


def _verify_target(
    repo_root: Path,
    target: SolutionTarget,
    output_root: Path,
    *,
    calibrate_seeds: bool = False,
) -> dict[str, Any]:
    payload_root = builds_root(repo_root) / "InteractiveFiction" / "Intermediates" / "ProductStaging" / STARTER_PAYLOAD_FOLDER
    runtime = _runtime_for(payload_root, target)
    source_text = _solution_source_text(repo_root, target)
    source_digest = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
    commands = _commands_from_source(target, source_text)
    if target.expected_commands > 0 and len(commands) != target.expected_commands:
        raise RuntimeError(
            f"{target.title}: bootstrap command stream changed upstream: "
            f"expected {target.expected_commands} commands, found {len(commands)}. "
            f"Review and re-prove the new stream before accepting it."
        )
    if not commands:
        raise RuntimeError(f"{target.title}: bootstrap source produced no executable commands")

    replay_commands, runtime_rewrites = _apply_runtime_command_rewrites(target, commands)

    if calibrate_seeds:
        seed_candidates = list(target.replay_seed_candidates or (target.random_seed,))
        if target.random_seed in seed_candidates:
            seed_candidates.remove(target.random_seed)
        seed_candidates.insert(0, target.random_seed)
    else:
        # Normal maintenance is deliberately one clean deterministic replay.
        # Do not restart the story repeatedly looking for a lucky RNG path.
        seed_candidates = [target.random_seed]

    transcript = ""
    selected_seed: int | None = None
    failures: list[str] = []
    for seed in seed_candidates:
        log(
            f"replay start alias={target.alias} story={target.story_id} commands={len(replay_commands)} "
            f"seed={seed} runtime={runtime.name} rewrites={len(runtime_rewrites)} "
            f"mode={'seed-calibration' if calibrate_seeds else 'single-replay'}"
        )
        result = _run_dfrotz_command_stream(
            runtime,
            replay_commands,
            target=target,
            timeout=max(90, min(180, len(commands))),
            random_seed=seed,
            interpreter_backend=str(os.environ.get("CINTERFORGE_IF_ZMACHINE_BACKEND") or "javascript").strip().casefold(),
            # Enable response-aware replay whenever a target declares runtime
            # branches/retries. CCA opts in for its broader parser-failure
            # diagnostics; Zork I opts in because combat is an event loop.
            # Zork II must also fail at the *first* parser/state divergence: its
            # spinning Carousel rewrites attempted compass exits with RANDOM, so
            # a ZWalker-pinned route can otherwise drift silently for hundreds of
            # commands under Frotz and leave only meaningless missing-object
            # fallout at the end. The first rejected movement/object assumption is
            # the only useful point from which to prove a Frotz runtime adaptation.
            detect_command_failures=(
                target.alias in {"cca", "zork2"}
                or bool(target.runtime_conditional_responses)
                or bool(target.runtime_event_responses)
                or bool(target.runtime_event_retries)
                or bool(target.runtime_combat_rules)
                or bool(target.runtime_hooded_figure_rules)
                or bool(target.runtime_carousel_rules)
                or bool(target.runtime_acquire_rules)
                or bool(target.runtime_maze_rules)
                or bool(target.runtime_wizard_rules)
                or bool(target.runtime_bank_rules)
                or bool(target.runtime_earthquake_rules)
                or bool(target.runtime_event_command_suppressions)
            ),
        )
        candidate_transcript = result.transcript
        replay_status = "passed" if _target_completed(candidate_transcript, target) else "failed"
        transcript_artifact = _write_replay_transcript_artifact(
            repo_root, target, result, seed, status=replay_status
        )
        log(
            f"replay transcript artifact alias={target.alias} seed={seed} "
            f"status={replay_status} path={transcript_artifact}"
        )
        if not transcript:
            transcript = candidate_transcript
            missing_runtime_markers = [
                marker for marker in target.expected_runtime_markers if marker not in transcript
            ]
            if missing_runtime_markers:
                raise RuntimeError(
                    f"{target.title}: staged runtime identity does not match the walkthrough provenance. "
                    f"Missing banner markers: {missing_runtime_markers!r}\n"
                    f"--- interpreter head ---\n{transcript[:1800]}"
                )
        if _target_completed(candidate_transcript, target):
            transcript = candidate_transcript
            selected_seed = seed
            break

        diagnostic = _failure_diagnostic(replay_commands, result, seed)
        failures.append(diagnostic)
        log(
            f"replay failed alias={target.alias} seed={seed} "
            f"reason={result.terminal_reason or 'score_not_reached'} "
            f"commands_sent={result.commands_sent}/{len(replay_commands)} "
            f"last_command={result.commands_sent if result.commands_sent else 0}"
        )

        if not calibrate_seeds:
            # First divergence is the useful result in ordinary maintenance.
            # Fail now instead of throwing away the state and starting over.
            raise RuntimeError(
                f"{target.title}: deterministic Solution replay diverged before reaching "
                f"winning score {target.expected_score}.\n{diagnostic}"
            )

    if selected_seed is None:
        raise RuntimeError(
            f"{target.title}: seed calibration did not find a deterministic 350-point replay. "
            f"commands={len(replay_commands)} seeds={seed_candidates!r}\n"
            + "\n\n".join(failures[-6:])
        )

    target_root = output_root / target.story_id
    target_root.mkdir(parents=True, exist_ok=True)
    command_path = target_root / "solution.commands"
    command_path.write_text("\n".join(replay_commands) + "\n", encoding="utf-8")
    validated_transcript_path = target_root / "solution.transcript.txt"
    validated_transcript_path.write_text(
        _format_command_transcript(result.command_transcript) + "\n",
        encoding="utf-8",
    )
    metadata = {
        "schema": "cinterforge.if.solution-command-stream.v1",
        "story_id": target.story_id,
        "title": target.title,
        "alias": target.alias,
        "format": "one-command-per-line",
        "commands": len(replay_commands),
        "expected_score": target.expected_score,
        "random_seed": selected_seed,
        "source_random_seed": target.source_random_seed,
        "replay_seed_candidates": seed_candidates if calibrate_seeds and len(seed_candidates) > 1 else None,
        "source_url": target.source_url,
        "source_format": target.source_format,
        "source_key": target.source_key or None,
        "source_sha256": source_digest,
        "runtime_identity_markers": list(target.expected_runtime_markers),
        "completion_markers": list(target.expected_completion_markers),
        "runtime_command_rewrites": runtime_rewrites,
        "runtime_conditional_responses": [
            {
                "trigger_command": trigger,
                "prompt_pattern": prompt_pattern,
                "response": response,
            }
            for trigger, prompt_pattern, response in target.runtime_conditional_responses
        ],
        "runtime_event_responses": [
            {
                "event_pattern": event_pattern,
                "commands": list(event_commands),
            }
            for event_pattern, event_commands in target.runtime_event_responses
        ],
        "runtime_combat_rules": [
            {
                "trigger_command": rule.trigger_command,
                "attack_command": rule.attack_command,
                "victory_pattern": rule.victory_pattern,
                "recovery_responses": [
                    {"pattern": pattern, "commands": list(commands)}
                    for pattern, commands in rule.recovery_responses
                ],
                "engagement_pattern": rule.engagement_pattern,
                "seek_command": rule.seek_command,
                "trigger_baseline_index": rule.trigger_baseline_index,
                "max_seek_rounds": rule.max_seek_rounds,
                "max_rounds": rule.max_rounds,
            }
            for rule in target.runtime_combat_rules
        ],
        "runtime_hooded_figure_rules": [
            {
                "name": rule.name,
                "trigger_command": rule.trigger_command,
                "attack_command": rule.attack_command,
                "victory_pattern": rule.victory_pattern,
                "release_command": rule.release_command,
                "release_pattern": rule.release_pattern,
                "recovery_responses": [
                    {"pattern": pattern, "commands": list(commands)}
                    for pattern, commands in rule.recovery_responses
                ],
                "trigger_baseline_index": rule.trigger_baseline_index,
                "max_rounds": rule.max_rounds,
                "suppress_baseline_count": rule.suppress_baseline_count,
            }
            for rule in target.runtime_hooded_figure_rules
        ],
        "runtime_acquire_rules": [
            {
                "name": rule.name,
                "trigger_baseline_index": rule.trigger_baseline_index,
                "trigger_command": rule.trigger_command,
                "success_pattern": rule.success_pattern,
                "retry_command": rule.retry_command,
                "release_context_pattern": rule.release_context_pattern,
                "recovery_responses": list(rule.recovery_responses),
                "post_success_command": rule.post_success_command,
                "suppress_baseline_count": rule.suppress_baseline_count,
                "max_attempts": rule.max_attempts,
            }
            for rule in target.runtime_acquire_rules
        ],
        "runtime_carousel_rules": [
            {
                "trigger_command": rule.trigger_command,
                "trigger_baseline_index": rule.trigger_baseline_index,
                "target_room_pattern": rule.target_room_pattern,
                "retry_command": rule.retry_command,
                "return_commands": [list(item) for item in rule.return_commands],
                "carousel_room_pattern": rule.carousel_room_pattern,
                "max_attempts": rule.max_attempts,
            }
            for rule in target.runtime_carousel_rules
        ],
        "runtime_wizard_rules": [
            {
                "name": rule.name,
                "activation_pattern": rule.activation_pattern,
                "expiration_pattern": rule.expiration_pattern,
                "effect_pattern": rule.effect_pattern,
                "wait_command": rule.wait_command,
                "max_waits": rule.max_waits,
                "release_after_max_waits": rule.release_after_max_waits,
                "retry_failed_baseline": rule.retry_failed_baseline,
            }
            for rule in target.runtime_wizard_rules
        ],
        "runtime_bank_rules": [
            {
                "name": rule.name,
                "trigger_command": rule.trigger_command,
                "trigger_baseline_index": rule.trigger_baseline_index,
                "stage_commands": list(rule.stage_commands),
            }
            for rule in target.runtime_bank_rules
        ],
        "runtime_balloon_rules": [
            {
                "name": rule.name,
                "start_baseline_index": rule.start_baseline_index,
                "target_room_pattern": rule.target_room_pattern,
                "land_command": rule.land_command,
                "wait_command": rule.wait_command,
                "max_waits": rule.max_waits,
            }
            for rule in target.runtime_balloon_rules
        ],
        "runtime_earthquake_rules": [
            {
                "name": rule.name,
                "trigger_command": rule.trigger_command,
                "trigger_baseline_index": rule.trigger_baseline_index,
                "event_pattern": rule.event_pattern,
                "wait_command": rule.wait_command,
                "max_waits": rule.max_waits,
            }
            for rule in target.runtime_earthquake_rules
        ],
        "runtime_old_man_rules": [
            {
                "name": rule.name,
                "trigger_command": rule.trigger_command,
                "absent_pattern": rule.absent_pattern,
                "presence_pattern": rule.presence_pattern,
                "probe_commands": list(rule.probe_commands),
                "max_waits": rule.max_waits,
            }
            for rule in target.runtime_old_man_rules
        ],
        "runtime_event_command_suppressions": [
            {
                "event_reason": event_reason,
                "commands": list(suppressed_commands),
            }
            for event_reason, suppressed_commands in target.runtime_event_command_suppressions
        ],
        "validated_runtime": runtime.name,
        "validated_backend": str(os.environ.get("CINTERFORGE_IF_ZMACHINE_BACKEND") or "javascript").strip().casefold(),
        "validated": True,
        "validated_at": datetime.now(timezone.utc).isoformat(),
        "validation_fingerprint": _validation_fingerprint(repo_root, target),
    }
    # Build-time deterministic traversal atlas.  The winning command program is
    # consumed only here by the maintainer verifier; runtime Agatha receives the
    # resulting structural atlas/canonical graph, never the walkthrough itself.
    replay_steps: list[dict[str, Any]] = []
    for ordinal, replay_step in enumerate(result.command_transcript, start=1):
        room, score, moves = _last_room_score(replay_step.response)
        replay_steps.append({
            "ordinal": ordinal,
            "kind": replay_step.kind,
            "command": replay_step.command,
            "response": replay_step.response,
            "baseline_index": replay_step.baseline_index,
            "room": room,
            "score": score,
            "moves": moves,
        })
    replay_trace_path = target_root / "verified_replay.jsonl"
    replay_trace_path.write_text(
        "".join(json.dumps(step, ensure_ascii=False, sort_keys=True) + "\n" for step in replay_steps),
        encoding="utf-8",
    )

    runtime_digest = hashlib.sha256(runtime.read_bytes()).hexdigest()
    graph_dir = (
        builds_root(repo_root) / "InteractiveFiction" / "Intermediates" / "ProductStaging" / STARTER_PAYLOAD_FOLDER
        / "Graphs" / target.story_id
    )
    if not (graph_dir / "canonical_graph.json").is_file():
        raise RuntimeError(
            f"{target.title}: deterministic replay passed but canonical graph is missing: {graph_dir}"
        )
    if_main = importlib.import_module("cf.ifserver.main")
    atlas_report = if_main.publish_verified_replay_atlas(
        graph_dir, replay_steps, story_id=target.story_id, title=target.title,
        runtime_sha256=runtime_digest, random_seed=selected_seed,
    )
    metadata["verified_replay_relative_path"] = replay_trace_path.name
    def artifact_relative(value):
        path = Path(value).resolve()
        if path.is_relative_to(repo_root):
            return str(path.relative_to(repo_root))
        return str(Path("Builds") / path.relative_to(builds_root(repo_root).resolve()))
    metadata["deterministic_atlas"] = {
        "graph_relative_path": artifact_relative(atlas_report["atlas"]),
        "resolved_observations": int(atlas_report["resolved_observations"]),
        "unresolved_observations": int(atlas_report["unresolved_observations"]),
        "verified_transitions": int(atlas_report["verified_transitions"]),
        "dungeon_map_relative_path": artifact_relative(atlas_report["dungeon_json"]),
        "dungeon_svg_relative_path": artifact_relative(atlas_report["dungeon_svg"]),
        "dungeon_gltf_relative_path": artifact_relative(atlas_report["dungeon_gltf"]),
        "current_gltf_relative_path": artifact_relative(atlas_report["current_gltf"]),
    }
    (target_root / "solution.json").write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    log(
        f"replay PASS alias={target.alias} story={target.story_id} "
        f"score={target.expected_score}/{target.expected_score} commands={len(replay_commands)} seed={selected_seed} "
        f"atlas_resolved={atlas_report['resolved_observations']} "
        f"atlas_transitions={atlas_report['verified_transitions']} "
        f"gltf={atlas_report['dungeon_gltf']}"
    )
    return metadata


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Acquire and prove deterministic IF Solution command streams.")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT_DEFAULT)
    parser.add_argument("--prepare-sources", action="store_true", help="Setup: retain remote Solution sources without replaying them.")
    parser.add_argument("--force", action="store_true", help="Replay all selected Solution targets even when cached proofs are valid.")
    parser.add_argument(
        "--zmachine-backend", choices=("javascript", "bocfel"), default="javascript",
        help="Deterministic Solution replay backend. Default: vendored pure-JavaScript Z-machine; use bocfel for the reference fallback.",
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--target",
        help=(
            "Validate only one story. This is intended for focused maintainer iteration "
            "after the staged runtime already exists; it does not perform a seed sweep."
        ),
    )
    selection.add_argument(
        "--calibrate-seeds",
        help=(
            "Diagnostic only: restart the selected story across its declared seed candidates. "
            "Normal --update-data never performs this sweep."
        ),
    )
    args = parser.parse_args(argv)

    repo_root = args.repo_root.expanduser().resolve()
    os.environ["CINTERFORGE_IF_ZMACHINE_BACKEND"] = args.zmachine_backend
    selection_value = args.calibrate_seeds or args.target
    try:
        targets = discover_solution_targets(repo_root, selection=selection_value)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    if selection_value and len(targets) != 1:
        parser.error(f"No unique discovered Solution for {selection_value!r}")
    if args.prepare_sources:
        for target in targets:
            if re.match(r"^https?://", target.source_url or "", flags=re.IGNORECASE):
                _solution_source_text(repo_root, target)
        log("Retained declared remote Solution sources")
        return 0
    calibration_target = targets[0] if args.calibrate_seeds else None
    selected_target = targets[0] if args.target else None
    output_name = "SolutionSeedCalibration" if calibration_target is not None else "SolutionValidation"
    output_root = builds_root(repo_root) / "InteractiveFiction" / "Intermediates" / output_name
    staging = output_root.with_name(output_root.name + ".staging")
    if staging.exists():
        shutil.rmtree(staging)
    # A focused explicit Build (--target) must update only that story's proof.
    # Do not erase proofs for the other stories: Frobozz is a composite project
    # and depends on the independently validated constituent-story proofs.
    if selected_target is not None and output_root.is_dir():
        shutil.copytree(output_root, staging)
        shutil.rmtree(staging / selected_target.story_id, ignore_errors=True)
        (staging / "validation_report.json").unlink(missing_ok=True)
    else:
        staging.mkdir(parents=True, exist_ok=True)

    # Reuse a successful proof only when every dependency that can affect the
    # replay is byte-for-byte unchanged. --force and seed calibration always run.
    cached: dict[str, tuple[dict[str, Any], Path]] = {}
    replay_targets: list[SolutionTarget] = []
    smoke_story_id = ""
    for target in targets:
        cached_metadata = None
        if not args.force and calibration_target is None:
            cached_metadata, _, cached_source = _cached_validation(repo_root, output_root, target)
        if cached_metadata is None:
            replay_targets.append(target)
            log(f"replay required via {args.zmachine_backend} alias={target.alias} story={target.story_id}")
        else:
            cached[target.story_id] = (cached_metadata, cached_source)
            log(f"replay cached PASS alias={target.alias} story={target.story_id}")
    replay_ids = {target.story_id for target in replay_targets}
    results: list[dict[str, Any]] = []
    try:
        for target in targets:
            if target.story_id not in replay_ids:
                cached_metadata, source = cached[target.story_id]
                destination = staging / target.story_id
                if not source.is_dir():
                    raise RuntimeError(f"cached Solution validation directory missing: {source}")
                shutil.copytree(source, destination)
                reused = dict(cached_metadata)
                reused["validation_action"] = "reused"
                results.append(reused)
                log(f"replay SKIP clean alias={target.alias} story={target.story_id}")
                continue
            replayed = _verify_target(
                repo_root,
                target,
                staging,
                calibrate_seeds=calibration_target is not None,
            )
            if calibration_target is None:
                _store_replay_cache(repo_root, target.story_id, staging / target.story_id)
                log(f"replay cache STORE alias={target.alias} story={target.story_id}")
            replayed = dict(replayed)
            replayed["validation_action"] = "smoke" if target.story_id == smoke_story_id else "replayed"
            results.append(replayed)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    report = {
        "schema": "cinterforge.if.solution-validation-report.v1",
        "validated_at": datetime.now(timezone.utc).isoformat(),
        "passed": len(results),
        "required": len(targets),
        "all_passed": len(results) == len(targets),
        "stories": results,
    }
    (staging / "validation_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    # Validation is story-owned state. Publish each proof beneath its Project;
    # Intermediates is only the atomic scratch workspace used while replay runs.
    destination_name = "SeedCalibration" if calibration_target is not None else "Solution"
    for target in targets:
        source = staging / target.story_id
        if not source.is_dir():
            raise RuntimeError(f"Solution validation did not produce story proof: {source}")
        destination = _project_validation_root(repo_root, target.story_id) / destination_name
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            shutil.rmtree(destination)
        shutil.move(str(source), str(destination))
    from cf.ifserver.data.project_paths import story_root
    report_destination = story_root() / "validation_report.json"
    shutil.copy2(staging / "validation_report.json", report_destination)
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(output_root, ignore_errors=True)
    log(f"all deterministic Solution replays PASS count={len(results)}/{len(targets)} projects={report_destination.parent}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
