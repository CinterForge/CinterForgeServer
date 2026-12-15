#!/usr/bin/env python3
"""Interactive Fiction Player developer/designer launcher.

Usage (normally through the Cinter wrapper):
    ./Cinter ifplayer list
    ./Cinter ifplayer cca
    ./Cinter ifplayer z1
    ./Cinter ifplayer z2
    ./Cinter ifplayer z3
    ./Cinter ifplayer dr
    ./Cinter ifplayer cca --solutions
    ./Cinter ifplayer linux setup
    ./Cinter ifplayer linux run cca
    ./Cinter ifplayer linux minecraft test

The launcher guarantees a staged Z-machine runtime for the requested curated
story, prepares static graph/presentation artifacts if necessary, starts the
normal CinterForge IF runtime/traversal loopback service, and opens the Photoshop-
style HTML viewer in the default browser.
"""
from __future__ import annotations
from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member, organized_source
from cf.ifserver.data.project_paths import authored_root

import argparse
import errno
from dataclasses import dataclass
import hashlib
import mimetypes
import importlib
import json
import os
import signal
import re
from pathlib import Path
from ..data.project_paths import project_semantic_root, project_game_root, data_dir, frobozz_data_dir, frobozz_project_root, migrate_legacy_projects, project_root, project_root_for_story_id
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import urllib.error
from urllib.parse import unquote, urlparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import webbrowser

from .process_launch import kill_all_other_python_dfrotz_processes, launch_python_module, python_child_environment
from ..maintenance.runtime_identity import STARTUP_CODE_SIGNATURE
from ..maintenance.install.blockbench_install import ensure_blockbench_for_runtime
from ..data.story_registry import BY_ALIAS as STORY_BY_ALIAS, story_specs
from ..data.metaproject import constituent_aliases, constituent_specs
from ..settings import SETTINGS_PATH, runtime_settings, runtime_value, zmachine_suffixes

# Project migration must happen before any module-level metadata is read.
# In particular, Frobozz composition metadata now lives under
# Builds/InteractiveFiction/Projects/STORY-Frobozz, so loading its aliases before
# moving legacy projects would make a normal first launch fail before main().
for _legacy_project, _project in migrate_legacy_projects():
    print(f"[ifplayer] migrated Project: {_legacy_project} -> {_project}", flush=True)

os.environ["CINTERFORGE_IF_CODE_SIGNATURE"] = STARTUP_CODE_SIGNATURE

ALIASES = {alias: spec.title for alias, spec in STORY_BY_ALIAS.items()}
PRIMARY_AGENTS = {alias: spec.primary_agent for alias, spec in STORY_BY_ALIAS.items()}
FROBOZZ_STORY_ALIASES = constituent_aliases()
Z_SUFFIXES = zmachine_suffixes()
STARTER_PAYLOAD_FOLDER = runtime_value("starter_pack_folder")


# Play launches are intentionally HTTP, even for a completely local Build.
# Keep the tiny static servers alive in this authoring process for as long as
# their browser tabs need them.  A new Play for the same Project replaces the
# previous server so repeated authoring runs do not accumulate listeners.
_PLAY_HTTP_SERVERS: dict[str, ThreadingHTTPServer] = {}
_PLAY_HTTP_SERVERS_LOCK = threading.Lock()


@dataclass(frozen=True)
class LaunchStory:
    alias: str
    story_id: str
    title: str
    primary_agent: str
    runtime_relative_path: str = ""
    maintainer_runtime: str = ""


class ProjectSourceCompileError(RuntimeError):
    """Current Project Source did not compile during launch.

    Launch treats this as an editable authoring state, not as a fatal Project
    error.  The caller opens the Project workspace so the source can be repaired
    in the IDE.
    """

    def __init__(self, story_id: str, source: Path, cause: BaseException):
        self.story_id = str(story_id)
        self.source = Path(source).resolve()
        self.cause = cause
        super().__init__(f"{self.story_id}: Project Source compile failed: {cause}")


def _normalize_launch_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _roman_zork_key(title: str) -> str:
    match = re.search(r"\bzork\s+(iii|ii|iv|i|[1-9][0-9]*)\b", title, re.IGNORECASE)
    if not match:
        return ""
    token = match.group(1).casefold()
    roman = {"i": "1", "ii": "2", "iii": "3", "iv": "4"}
    return "z" + roman.get(token, token)


def _content_roots(repo: Path) -> tuple[Path, ...]:
    """Return configured IF content roots in launch priority order.

    Packaged/installed content is authoritative when present.  A source checkout
    may additionally use the checked-in Stories/Graphs tree; this is a configured
    developer content root, not a hidden fallback or generated manifest.
    """
    cfg = runtime_settings()
    staged = _interactive_fiction_root(repo) / "Runtime" / "Code"
    roots = [staged]
    source_relative = str(cfg.get("source_checkout_content_root") or "").strip()
    if source_relative:
        source = (repo / source_relative).resolve()
        if source != staged.resolve():
            roots.append(source)
    return tuple(roots)


def _catalog_path(repo: Path) -> Path:
    catalog_name = runtime_value("catalog_file")
    for root in _content_roots(repo):
        candidate = root / catalog_name
        if candidate.is_file():
            return candidate
    return _content_roots(repo)[0] / catalog_name


def _launch_catalog(repo: Path) -> dict[str, LaunchStory]:
    """Return every staged IF title, with registry metadata overriding defaults.

    The generated Starter Pack catalog is the discovery authority.  The checked-in
    story registry remains an override layer for stable aliases, primary agents,
    Frobozz-mode membership, maintainer source metadata, and spatial placement.
    """
    stories: dict[str, LaunchStory] = {}
    manifest = _catalog_path(repo)
    if manifest.is_file():
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            raise RuntimeError(f"Invalid IF Starter Pack catalog: {manifest}")
        from ..data.world_data import story_alias as world_story_alias
        for raw in items:
            if not isinstance(raw, dict):
                continue
            story_id = str(raw.get("story_id") or "").strip()
            title = str(raw.get("title") or "").strip()
            if not story_id or not title:
                continue
            registered = next((spec for spec in STORY_BY_ALIAS.values() if spec.story_id == story_id), None)
            alias = registered.alias if registered is not None else world_story_alias(story_id, title)
            primary_agent = registered.primary_agent if registered is not None else "Agatha"
            runtime_relative_path = str(raw.get("runtime_relative_path") or raw.get("runtime_payload") or "").strip()
            maintainer_runtime = registered.maintainer_runtime if registered is not None else ""
            stories[alias] = LaunchStory(
                alias,
                story_id,
                title,
                primary_agent,
                runtime_relative_path,
                maintainer_runtime,
            )

    # Keep checked-in first-class stories visible even when a developer has not
    # generated product data yet. Launch will still fail loudly if their staged
    # runtime/product files are absent.
    for spec in STORY_BY_ALIAS.values():
        stories.setdefault(
            spec.alias,
            LaunchStory(
                spec.alias,
                spec.story_id,
                spec.title,
                spec.primary_agent,
                "",
                spec.maintainer_runtime,
            ),
        )

    # Editor fallback is deliberately limited to projects with source CinterForge
    # can actually author/build. Runtime-only binaries remain Player material and
    # must not become fake editable projects. ZIL is retained for provenance/build
    # work but is not an Editor source format yet.
    from ..data.project_catalog import editor_project_ids
    from ..data.world_data import story_alias as world_story_alias
    from ..data.project_paths import story_root as projects_story_root
    project_root = projects_story_root().resolve()
    registered_ids = {story.story_id for story in stories.values()}
    # Series/metaprojects are first-class editor projects. Their source may be
    # composed from child stories rather than containing a standalone .inf file.
    # Discover them by the authored Project manifest, not by a hard-coded name.
    from ..data.project_catalog import _project_type
    series_project_ids = {
        project.name
        for project in project_root.glob("STORY-*")
        if project.is_dir() and _project_type(project) == "Series"
    }
    for project_id in sorted(editor_project_ids() | series_project_ids, key=str.casefold):
        if project_id in registered_ids:
            continue
        title = project_id.removeprefix("STORY-").replace("-", " ")
        alias = world_story_alias(project_id, title)
        if alias in stories and stories[alias].story_id != project_id:
            raise RuntimeError(f"Duplicate IF project alias {alias!r}: {stories[alias].story_id} and {project_id}")
        stories[alias] = LaunchStory(alias, project_id, title, "Agatha")
        registered_ids.add(project_id)
    return stories


def _launch_keys(story: LaunchStory) -> set[str]:
    """Return memorable command-line keys for one title.

    Users are not required to remember generated story slugs. Exact keys and any
    unambiguous prefix of these keys are accepted by the resolver, so short words
    such as ``dr``, ``bed``, ``clue``, ``hell``, plus ``z1``/``z2``/``z3`` work
    without a new launcher code change for each title.
    """
    keys: set[str] = set()
    for value in (story.alias, story.title, story.story_id.removeprefix("STORY-")):
        normalized = _normalize_launch_key(value)
        if normalized:
            keys.add(normalized)
    words = re.findall(r"[A-Za-z0-9]+", story.title.casefold())
    stop = {"a", "an", "and", "for", "from", "in", "not", "of", "on", "or", "the", "to", "your"}
    meaningful = [word for word in words if word not in stop]
    keys.update(_normalize_launch_key(word) for word in meaningful if _normalize_launch_key(word))
    if meaningful:
        acronym = "".join(word[0] for word in meaningful if word)
        if len(acronym) >= 2:
            keys.add(acronym)
    zork_key = _roman_zork_key(story.title)
    if zork_key:
        keys.add(zork_key)
    return keys


def _resolve_launch_story(repo: Path, query: str) -> LaunchStory:
    catalog = _launch_catalog(repo)
    needle = _normalize_launch_key(query)
    if not needle:
        raise RuntimeError("IFPlayer title is empty")

    exact = [story for story in catalog.values() if needle in _launch_keys(story)]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        names = ", ".join(sorted(story.title for story in exact))
        raise RuntimeError(f"Ambiguous IFPlayer title {query!r}: {names}")

    prefix = [story for story in catalog.values() if any(key.startswith(needle) for key in _launch_keys(story))]
    if len(prefix) == 1:
        return prefix[0]
    if len(prefix) > 1:
        names = ", ".join(sorted(story.title for story in prefix))
        raise RuntimeError(f"Ambiguous IFPlayer title {query!r}: {names}. Type one more letter.")
    raise RuntimeError(f"Unknown IFPlayer title {query!r}. Run 'Cinter ifplayer list' to see staged titles.")


def _shortest_launch_key(story: LaunchStory, catalog: dict[str, LaunchStory]) -> str:
    """Find a compact unambiguous key for display; resolution accepts many more."""
    preferred = _roman_zork_key(story.title)
    if preferred:
        return preferred
    all_keys = {alias: _launch_keys(item) for alias, item in catalog.items()}
    candidates: list[str] = []
    for key in sorted(_launch_keys(story), key=lambda value: (len(value), value)):
        for length in range(2, min(len(key), 6) + 1):
            candidate = key[:length]
            matches = sum(1 for keys in all_keys.values() if any(other.startswith(candidate) for other in keys))
            if matches == 1:
                candidates.append(candidate)
                break
    if candidates:
        return min(candidates, key=lambda value: (len(value), value))
    return story.alias


def _print_launch_catalog(repo: Path) -> None:
    catalog = _launch_catalog(repo)
    print("IFPlayer staged titles:")
    for story in sorted(catalog.values(), key=lambda item: item.title.casefold()):
        print(f"  {_shortest_launch_key(story, catalog):<8} {story.title}")


def _repo_root() -> Path:
    """Resolve the checkout using CinterForge's shared path authority.

    An embedded Python module lives inside the app bundle, not the checkout.
    Its parent directories must never be interpreted as repository directories.
    """
    from cf.io.CinterFileIO import _cinterforgeSourceCheckoutRootPath

    checkout = _cinterforgeSourceCheckoutRootPath()
    if not checkout:
        raise RuntimeError(
            "IFPlayer source checkout is unavailable; cannot resolve the "
            "CinterForge repository through the shared source-path resolver"
        )
    return Path(checkout).resolve()


def _editor_source_root() -> Path:
    """Resolve the editor from the website root served by CinterForge.

    Debug and Release must use the same website-resource path authority as
    HopeHTTP, rather than constructing paths from Git or the Python bundle.
    """
    from cf.io.CinterFileIO import resource_path

    editor_html = Path(resource_path("Code/IFPlayer/ifeditor.html"))
    source = editor_html.parent
    if not (source / "Runtime").is_dir() or not editor_html.is_file():
        raise RuntimeError(
            f"IFPlayer editor source is missing at resolved website root: {source}"
        )
    return source.resolve()


_IF_LOG_ENV = "CINTERFORGE_IF_LOG_ACTIVE"
_IF_LOG_THREADS: list[threading.Thread] = []
_IF_LOG_FDS: list[int] = []


def _ifplayer_log_path() -> Path:
    """Return the dedicated IFPlayer progress log path for source or packaged runs."""
    for name in ("CINTERFORGE_INSTALL_STORAGE_ROOT", "CINTERFORGE_STORAGE_ROOT"):
        value = str(os.environ.get(name, "") or "").strip()
        if value:
            return Path(value).expanduser().resolve() / "Progress" / "ifplayer.log"
    from cf.ifserver.engine.build_layout import builds_root

    return builds_root(_repo_root()) / "Progress" / "ifplayer.log"


def _start_ifplayer_process_log() -> Path | None:
    """Tee process stdout/stderr, including inherited child output, to ifplayer.log.

    The Frobozz-mode supervisor establishes the tee once. Child Python runtimes inherit
    the redirected OS file descriptors and the environment marker, so they do not
    open or truncate the same log independently. This captures launch cleanup and
    failures that happen before the ordinary IF runtime is initialized.
    """
    if os.environ.get(_IF_LOG_ENV) == "1":
        return None
    log_path = _ifplayer_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)

    # Windows must preserve the native console handles because replacing fd 1/2
    # with POSIX-style pipes can disconnect PowerShell/Git-Bash and inherited
    # child processes. Mirror Python stdout/stderr at the TextIO layer instead.
    # Browser console messages are routed through these streams by IFPlayer, so
    # Test/Map/RPG failures are captured without sacrificing the live console.
    if os.name == "nt":
        log_handle = log_path.open("w", encoding="utf-8", buffering=1)
        write_lock = threading.Lock()

        class WindowsTee:
            def __init__(self, terminal):
                self._terminal = terminal

            def write(self, value):
                text = str(value)
                with write_lock:
                    terminal_result = self._terminal.write(text)
                    log_handle.write(text)
                return terminal_result

            def flush(self):
                with write_lock:
                    self._terminal.flush()
                    log_handle.flush()

            def isatty(self):
                return self._terminal.isatty()

            def fileno(self):
                return self._terminal.fileno()

            @property
            def encoding(self):
                return getattr(self._terminal, "encoding", None)

            @property
            def errors(self):
                return getattr(self._terminal, "errors", None)

        sys.stdout = WindowsTee(sys.stdout)
        sys.stderr = WindowsTee(sys.stderr)
        os.environ[_IF_LOG_ENV] = "1"
        print(f"[ifplayer log] path={log_path} (Windows console + file)", flush=True)
        return log_path

    # Preserve the original terminal descriptors before replacing fd 1/2 with
    # pipes. A daemon reader for each pipe mirrors bytes to both the original
    # terminal and one append-only log descriptor. Descendant processes inherit
    # the pipe write ends, so their stdout/stderr is captured as well.
    log_fd = os.open(str(log_path), os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_APPEND, 0o644)
    stdout_terminal = os.dup(1)
    stderr_terminal = os.dup(2)
    _IF_LOG_FDS.extend((log_fd, stdout_terminal, stderr_terminal))
    write_lock = threading.Lock()

    def install(fd: int, terminal_fd: int, label: str) -> None:
        read_fd, write_fd = os.pipe()
        os.dup2(write_fd, fd)
        os.close(write_fd)

        def pump() -> None:
            try:
                while True:
                    chunk = os.read(read_fd, 65536)
                    if not chunk:
                        return
                    try:
                        os.write(terminal_fd, chunk)
                    except OSError:
                        pass
                    with write_lock:
                        try:
                            os.write(log_fd, chunk)
                        except OSError:
                            pass
            finally:
                try:
                    os.close(read_fd)
                except OSError:
                    pass

        thread = threading.Thread(target=pump, name=f"ifplayer-log-{label}", daemon=True)
        _IF_LOG_THREADS.append(thread)
        thread.start()

    install(1, stdout_terminal, "stdout")
    install(2, stderr_terminal, "stderr")

    # Daemon pipe readers can be terminated during interpreter shutdown before
    # they drain a long uncaught traceback.  Route uncaught exceptions directly
    # to both destinations so the progress log always contains the complete
    # failure rather than only "Traceback (most recent call last):".
    def log_excepthook(exc_type, exc_value, exc_tb):
        payload = "".join(traceback.format_exception(exc_type, exc_value, exc_tb)).encode("utf-8", errors="replace")
        for target_fd in (stderr_terminal, log_fd):
            try:
                os.write(target_fd, payload)
            except OSError:
                pass

    sys.excepthook = log_excepthook
    os.environ[_IF_LOG_ENV] = "1"
    print(f"[ifplayer log] path={log_path}", flush=True)
    return log_path


def _python_module_root() -> Path:
    """Return the directory that must be on ``sys.path`` to import ``cinter``.

    In a source checkout this is ``CinterForgeServer``.  In the packaged desktop
    application it is ``Contents/Resources/python/app``.  The distinction matters
    when all-mode launches its four child interpreters: the parent process already
    has the packaged app directory on ``sys.path``, but a fresh Python child does
    not inherit that in-memory import path merely because it inherited the same
    executable.

    Keeping this derivation relative to this module preserves standalone/source
    command-line launches while also giving embedded CinterForge children the exact
    package root they need.
    """
    return Path(__file__).resolve().parents[4]


def _interactive_fiction_root(repo: Path) -> Path:
    """Return the authoritative staged Interactive Fiction product-data root.

    Standalone/source launches retain the historical repository contract:
    ``<CinterForge>/Builds/InteractiveFiction``.  Embedded CinterForge launches
    inherit the native host's canonical mutable storage root and therefore use
    ``<storage>/InteractiveFiction`` instead.  This distinction is essential in
    a packaged app, where ``__file__`` lives under ``Contents/Resources/python``
    and must never be mistaken for the source checkout.

    The environment lookup is intentionally additive: when the native storage
    variables are absent, command-line behavior is byte-for-byte equivalent in
    path semantics to the original launcher.
    """
    for name in ("CINTERFORGE_INSTALL_STORAGE_ROOT", "CINTERFORGE_STORAGE_ROOT"):
        value = str(os.environ.get(name, "") or "").strip()
        if value:
            return Path(value).expanduser().resolve() / "InteractiveFiction"
    from cf.ifserver.engine.build_layout import interactive_fiction_root

    return interactive_fiction_root(repo)



def _viewer_url(port: int, root: Path, path: Path) -> str:
    try:
        relative = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError as exc:
        raise RuntimeError(f"IFPlayer viewer escaped its standalone root: viewer={path} root={root}") from exc
    from urllib.parse import quote
    return f"http://127.0.0.1:{int(port)}/" + quote(relative, safe="/")


def _load_update_helpers(repo: Path):
    """Load the IF-owned acquisition/update helpers.

    Interactive Fiction implementation belongs under ``cinter/ifplayer``.  The
    build_cinterforge module is now only a compatibility entry point and does
    not re-export the helper API, so IFPlayer imports the owning module directly.
    """
    del repo  # retained in the signature for call-site stability
    return importlib.import_module("cf.ifserver.maintenance.update_data")


def _find_existing_runtime(payload: Path, story_id: str) -> Path | None:
    story_dir = payload / runtime_value("stories_folder") / story_id
    if not story_dir.is_dir():
        return None
    candidates = sorted(
        (p for p in story_dir.iterdir() if p.is_file() and p.suffix.casefold() in Z_SUFFIXES),
        key=lambda p: p.name.casefold(),
    )
    return candidates[0] if candidates else None


def _ensure_runtime(repo: Path, alias: str) -> tuple[str, str, Path, Path]:
    """Resolve one configured story runtime without a product-manifest gate.

    IFPlayer settings define the content layout.  Normal launch checks configured
    roots directly for the story runtime and graph data; there is no generated
    product manifest that can become a second source of truth.  Maintainer-only
    acquisition remains an explicit escape hatch for genuinely missing content.
    """
    story = _launch_catalog(repo).get(alias)
    if story is None:
        raise RuntimeError(f"IFPlayer story alias is not staged or registered: {alias}")
    target_title = story.title
    helper = _load_update_helpers(repo)
    story_id = story.story_id
    computed_story_id = helper.story_card_id(target_title)
    if computed_story_id != story_id:
        raise RuntimeError(
            f"{target_title}: story registry ID mismatch; registry={story_id} computed={computed_story_id}. "
            "Fix the data registry rather than silently changing a stable story ID."
        )

    cfg = runtime_settings()

    # A successfully built Project Story is the launch authority for Play/Test.
    # Source compilers belong to explicit Build/update-data workflows; a consumer
    # or builder launching an already-built story must not need Inform 6/7 merely
    # because the distributable Project also contains its editable Source tree.
    from cf.ifserver.data.project_paths import project_root_for_story_id
    from cf.ifserver.data.project_source import (
        authoritative_ni_source, build_project_source_runtime, require_glulx_pipeline,
    )

    checked_in_project = project_root_for_story_id(story_id).resolve()
    ni_source = authoritative_ni_source(checked_in_project)
    if ni_source is not None:
        require_glulx_pipeline(ni_source)
    source_payload = checked_in_project / "Source"
    story_payload = project_semantic_root(checked_in_project)

    if story_payload.is_dir():
        story_runtimes = sorted(
            (p for p in story_payload.iterdir() if p.is_file() and p.suffix.casefold() in Z_SUFFIXES),
            key=lambda p: p.name.casefold(),
        )
        _gltf, _svg, project_missing = _resolve_frozen_world_files(story_payload)
        if len(story_runtimes) == 1 and not project_missing:
            helper.validate_zmachine(story_runtimes[0])
            print(f"[ifplayer] Using built Project Story runtime+graph: {story_payload}", flush=True)
            return story_id, target_title, story_runtimes[0], story_payload

    # Source-only/incomplete development Projects retain the existing editor-repair
    # behavior. This path may compile source, but it is no longer taken when a
    # complete built Story closure is already available.
    if source_payload.is_dir():
        launch_build_root = (
            _interactive_fiction_root(repo)
            / "Intermediates"
            / "SourceLaunch"
            / story_id
        )
        if launch_build_root.exists():
            shutil.rmtree(launch_build_root)
        from cf.ifserver.data.project_source import resolve_project_source

        resolved_source = resolve_project_source(checked_in_project).source
        try:
            source_runtime = build_project_source_runtime(checked_in_project, launch_build_root)
            helper.validate_zmachine(source_runtime)
        except Exception as exc:
            # A compile error is a normal development state.  Preserve the last
            # successful Story/Play and let play() open this exact Project Source
            # in the IDE so the user can repair it.  Only a successful compile
            # proceeds into the ordinary runtime/graph launch sequence.
            raise ProjectSourceCompileError(story_id, resolved_source, exc) from exc
        runtime_graph = (
            _interactive_fiction_root(repo)
            / "Intermediates"
            / "GeneratedGraphs"
            / story_id
        )
        # This runtime was compiled from the current Project Source in this launch.
        # Any existing GeneratedGraphs closure belongs to an earlier runtime/source
        # generation and must not participate in artifact-completeness checks. Rebuild
        # the graph from the newly compiled runtime before validation/promotion.
        if runtime_graph.exists():
            shutil.rmtree(runtime_graph)
        print(
            f"[ifplayer] Built authoritative Project Source for launch: "
            f"story={story_id} runtime={source_runtime} generated_graph={runtime_graph}",
            flush=True,
        )
        return story_id, target_title, source_runtime, runtime_graph

    # Projects are the development authority. Packs are generated consumer
    # products and are consulted only when no local Project runtime exists.
    installed_story = project_game_root(project_root_for_story_id(story_id)) / "Story"
    if installed_story.is_dir():
        installed_runtimes = sorted(
            (p for p in installed_story.iterdir() if p.is_file() and p.suffix.casefold() in Z_SUFFIXES),
            key=lambda p: p.name.casefold(),
        )
        if len(installed_runtimes) != 1:
            raise RuntimeError(
                f"{target_title}: installed story Pack must contain exactly one Z-machine runtime: "
                f"{installed_story}; found {[p.name for p in installed_runtimes]}"
            )
        _gltf, _svg, installed_missing = _resolve_frozen_world_files(installed_story)
        if installed_missing:
            raise RuntimeError(
                f"{target_title}: installed story Pack is incomplete; missing "
                f"{[p.name for p in installed_missing]} in {installed_story}. Re-run setup."
            )
        helper.validate_zmachine(installed_runtimes[0])
        print(f"[ifplayer] Using installed story Pack because no Project runtime exists: {installed_story.parent}", flush=True)
        return story_id, target_title, installed_runtimes[0], installed_story

    # --update-data publishes the organized editor-capable product here.  It is
    # the first-class launch input: the same Story payload later copied into the
    # serverless Pack is what Editor mode runs against.
    product_story = (
        _interactive_fiction_root(repo) / "Intermediates" / "ProductStaging" /
        "Interactive Fiction Starter Pack" / "Products" / story_id / "Story"
    )
    if product_story.is_dir():
        candidates = sorted(
            (p for p in product_story.iterdir() if p.is_file() and p.suffix.casefold() in Z_SUFFIXES),
            key=lambda p: p.name.casefold(),
        )
        if len(candidates) == 1:
            # A newly-authored story is allowed to have only its runnable
            # Z-machine image. Graph/layout/presentation products are derived
            # launch data and play() will generate any that are absent. Do not
            # turn those optional derived files into a launch gate.
            helper.validate_zmachine(candidates[0])
            print(f"[ifplayer] Using staged editor product: {product_story.parent}", flush=True)
            return story_id, target_title, candidates[0], product_story

    stories_folder = str(cfg["stories_folder"])
    graphs_folder = str(cfg["graphs_folder"])
    required_graph_files = tuple(str(value) for value in cfg.get("required_graph_files") or ())
    checked: list[str] = []
    for root in _content_roots(repo):
        runtime = _find_existing_runtime(root, story_id)
        graph_dir = root / graphs_folder / story_id
        if runtime is None:
            checked.append(str(root / stories_folder / story_id))
            continue
        # The runtime is the only hard launch prerequisite here. A new story
        # may not have graph/layout/presentation products yet; play() owns the
        # bounded bootstrap of those derived artifacts when they are missing.
        helper.validate_zmachine(runtime)
        print(f"[ifplayer] Using configured runtime: {runtime}", flush=True)
        return story_id, target_title, runtime, graph_dir

    maintainer_bootstrap = str(os.environ.get("CINTERFORGE_IF_ALLOW_MAINTAINER_ACQUISITION", "") or "").strip() == "1"
    if not maintainer_bootstrap:
        raise RuntimeError(
            f"{target_title}: no configured Z-machine runtime was found. Checked: "
            + "; ".join(checked)
            + ". Runtime/content layout is defined by cinter/ifplayer/Runtime/Engine/Settings/ifplayer_settings.json."
        )

    # Maintainer acquisition stages into the configured Starter Pack root.
    interactive_fiction_root = _interactive_fiction_root(repo)
    payload = interactive_fiction_root / str(cfg["starter_pack_folder"])
    workbook = Path("CinterForge IF Downloads")
    from cf.build_cinterforge.common.input_csv import family_exists
    if not family_exists(workbook):
        raise RuntimeError(
            f"{target_title}: configured runtime is missing and the maintainer acquisition CSV inputs are unavailable: {workbook}."
        )
    rows, _rights, _excluded = helper.load_rows(workbook)
    row = next(
        (r for r in rows if str(r.get("ifdb_title") or r.get("query_title") or "").strip().casefold() == target_title.casefold()),
        None,
    )
    if row is None:
        raise RuntimeError(f"Curated IF title is missing from {workbook.name} CSV inputs: {target_title}")
    title = str(row.get("ifdb_title") or row.get("query_title") or target_title).strip()
    acquired_story_id = helper.story_card_id(title)
    if acquired_story_id != story_id:
        raise RuntimeError(
            f"{target_title}: acquisition CSV inputs resolve to {acquired_story_id}, but the stable registry ID is {story_id}."
        )
    url = str(row.get("playback_or_download_url") or "").strip()
    filename = Path(str(row.get("file_name") or "").strip()).name
    if not url or not filename:
        raise RuntimeError(f"{title}: curated runtime URL/file name is missing")
    download_path = interactive_fiction_root / "Downloads" / story_id / filename
    print(f"[ifplayer] Runtime not staged; acquiring curated Z-machine file for {title}...", flush=True)
    downloaded = helper.download(url, download_path, force=False)
    runtime_source = downloaded
    if downloaded.name.casefold().endswith(helper.ARCHIVE_SUFFIXES):
        extracted = helper.extract_single_z(downloaded, interactive_fiction_root / "Extracted" / story_id / "Runtime")
        if extracted is None:
            raise RuntimeError(f"{title}: downloaded archive contained no single Z-machine runtime")
        runtime_source = extracted
    helper.validate_zmachine(runtime_source)
    story_dir = payload / stories_folder / story_id
    story_dir.mkdir(parents=True, exist_ok=True)
    runtime = story_dir / runtime_source.name
    if runtime_source.resolve() != runtime.resolve():
        shutil.copy2(runtime_source, runtime)
    graph_dir = payload / graphs_folder / story_id
    print(f"[ifplayer] Staged runtime: {runtime}", flush=True)
    return story_id, title, runtime, graph_dir

def _wait_for_live_view(graph_dir: Path, stop: threading.Event, timeout: float = 90.0) -> Path:
    """Wait until the traversal loopback bootstrap has been published.

    The traversal itself must stay on Python's main thread because its durable
    Ctrl-C checkpoint handler uses ``signal.signal``.  This helper therefore runs
    in the lightweight browser-opening thread, not the game runtime thread.
    """
    html = graph_dir / "ifplayer.html"
    bootstrap = graph_dir / "SVG" / "ifplayer_bootstrap.js"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not stop.is_set():
        if html.is_file() and bootstrap.is_file():
            try:
                text = bootstrap.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                text = ""
            match = re.search(r"CINTERFORGE_IF_CONTROL_PORT\s*=\s*(\d+)", text)
            if match is not None and int(match.group(1)) > 0:
                return html
        time.sleep(0.15)
    if html.is_file():
        # Static presentation is still useful for diagnosis even if the runtime
        # bootstrap took longer than expected.
        return html
    raise RuntimeError(f"IF presentation did not become available: {html}")


def _resolve_frozen_world_files(graph_dir: Path) -> tuple[Path | None, Path | None, list[Path]]:
    """Resolve either the organized Product contract or producer Graphs contract."""
    required = (graph_dir / "canonical_graph.json", graph_dir / "dungeon_map.json")
    missing = [path for path in required if not path.is_file()]
    gltf_candidates = (
        graph_dir / "world_gltf.gltf",
        graph_dir / "dungeon_map.gltf",
        graph_dir / "SVG" / "current_gltf.gltf",
    )
    svg_candidates = (
        graph_dir / "world_svg.svg",
        graph_dir / "SVG" / "ifplayer.svg",
        graph_dir / "SVG" / "canonical_graph_base.svg",
        graph_dir / "SVG" / "canonical_graph.svg",
        graph_dir / "dungeon_map.svg",
    )
    gltf = next((path for path in gltf_candidates if path.is_file()), None)
    svg = next((path for path in svg_candidates if path.is_file()), None)
    if gltf is None:
        missing.append(gltf_candidates[0])
    if svg is None:
        missing.append(svg_candidates[0])
    return gltf, svg, missing


def _project_story_assets_dir(project_or_story: Path) -> Path:
    """Return the legacy checked-in Story Assets path without creating it.

    This helper is retained for source inspection/migration only. Runtime/editor
    persistence must use ``_runtime_story_assets_dir`` so merely loading a story
    can never mutate the checked-in project tree.
    """
    path = Path(project_or_story).resolve()
    if path.name == "Story" and path.parent.name.startswith("STORY-"):
        return path / "Assets"
    if path.name.startswith("STORY-"):
        return path / "Story" / "Assets"
    return path / "Story" / "Assets"


def _runtime_story_assets_dir(repo: Path, story_id: str) -> Path:
    """Return the Build-owned writable asset mirror for one story session."""
    return (_interactive_fiction_root(repo) / "Runtime" / "StoryAssets" / story_id / "Assets").resolve()


WORLD_DATA_SEED_FILENAMES = (
    "rooms.json",
    "objects.json",
    "characters.json",
    "puzzles.json",
    "grammar.json",
    "vocabulary.json",
    "physics.json",
    "map.json",
    "map_shell.json",
)


def _initialize_missing_world_data_files(seed_dir: Path, world_data_dir: Path) -> list[str]:
    """Initialize absent Project/Data files from the generated Story closure.

    Project/Data is the mutable authoring authority and is never overwritten here.
    A freshly imported/source-only Project, however, has no authored datasets yet.
    The organized Story closure carries its generated datasets in world_data.json,
    so use those only as first-write seeds.  Older closures that still expose the
    individual JSON files remain supported as seed input.
    """
    if organized_source(world_data_dir):
        return []  # Organized Source/Story contains only authored data.
    world_data_dir.mkdir(parents=True, exist_ok=True)
    seeded: list[str] = []

    packaged_world_data: dict[str, object] = {}
    packaged_world_data_path = seed_dir / "world_data.json"
    if packaged_world_data_path.is_file():
        payload = json.loads(packaged_world_data_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise RuntimeError(f"Packaged world_data.json must be an object: {packaged_world_data_path}")
        candidate = payload.get("world_data", payload)
        if not isinstance(candidate, dict):
            raise RuntimeError(f"Packaged world_data payload must be an object: {packaged_world_data_path}")
        packaged_world_data = candidate

    from cf.ifserver.data.world_data import canonical_catalog_path
    for filename in WORLD_DATA_SEED_FILENAMES:
        destination = world_data_dir / filename
        if destination.exists() or canonical_catalog_path(world_data_dir, filename.removesuffix(".json")) is not None:
            continue

        source = seed_dir / filename
        if source.is_file():
            shutil.copy2(source, destination)
            seeded.append(filename)
            continue

        kind = filename.removesuffix(".json")
        dataset = packaged_world_data.get(kind)
        if isinstance(dataset, dict):
            destination.write_text(
                json.dumps(dataset, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            seeded.append(filename)

    return seeded


def _open_project_after_compile_failure(
    alias: str,
    story: LaunchStory,
    compile_error: ProjectSourceCompileError,
    *,
    no_browser: bool,
    serve_only: bool,
) -> int | str:
    """Open the editable Project when launch-time compilation fails.

    Compilation is attempted on every source-backed launch, but a broken source
    file must never make the Project inaccessible.  This path stages the normal
    current editor implementation and Code workspace without publishing a new
    Story.  If a last successful Story exists it remains visible; a first-build
    Project receives an empty presentation shell.  Code-OSS restores the active
    maintained story source on startup.
    """
    project = project_root(alias).resolve()
    session = project / "Runtime" / "Session"
    session.mkdir(parents=True, exist_ok=True)

    world_data_dir = data_dir(alias).resolve()
    world_data_dir.mkdir(parents=True, exist_ok=True)

    # Compilation failed before a fresh graph/Story closure was produced, so
    # there is no launch-local graph_dir to seed from.  If this Project has a
    # last successful Story closure, it is the only valid generated seed.
    # Otherwise leave Project/Data untouched and open the editor with the
    # source compile error; never manufacture authoring data from another run.
    project_story = project_semantic_root(project)
    seeded_world_data: list[str] = []
    if project_story.is_dir():
        seeded_world_data = _initialize_missing_world_data_files(project_story, world_data_dir)
    if seeded_world_data:
        print(
            f"[ifplayer] Initialized Project WorldData alias={alias} "
            f"files={','.join(seeded_world_data)} source={project_story / 'world_data.json'}",
            flush=True,
        )
    os.environ["CINTERFORGE_IF_WORLD_DATA_DIR"] = str(world_data_dir)
    os.environ["CINTERFORGE_IF_STORY_ALIAS"] = str(alias)

    if project_story.is_dir():
        presentation_source = project_story
    else:
        presentation_source = (
            _interactive_fiction_root(_repo_root())
            / "Intermediates"
            / "SourceEditor"
            / story.story_id
            / "Story"
        )
        if presentation_source.parent.exists():
            shutil.rmtree(presentation_source.parent)
        presentation_source.mkdir(parents=True, exist_ok=True)

    print(
        f"[ifplayer] Project Source did not compile; opening Project for repair: "
        f"story={story.story_id} source={compile_error.source} error={compile_error.cause}",
        flush=True,
    )
    _stage_browser_presentation(
        session,
        presentation_source,
        alias=alias,
        title=story.title,
        primary_agent=story.primary_agent,
    )

    # This session exists specifically because Project Source did not compile.
    # Mark that state in the staged browser bootstrap so the editor can expose
    # Code/Assets/Build without pretending a playable Story/Map/Test runtime
    # exists.  A successful Build replaces the staged Story/runtime normally.
    repair_bootstrap = session / "Runtime" / "Engine" / "Play" / "CIFPlayBootstrap.js"
    if not repair_bootstrap.is_file():
        raise FileNotFoundError(f"Project repair bootstrap is missing: {repair_bootstrap}")
    # Repair mode still has a selected Project identity even though it has no
    # successfully compiled playable Story.  Keep editor/Assets identity separate
    # from runtime availability.
    from cf.ifserver.maintenance.install.codeoss_install import codeoss_is_installed
    with repair_bootstrap.open("a", encoding="utf-8") as bootstrap_file:
        bootstrap_file.write("window.CINTERFORGE_IF_SELECTED_STORY = " + json.dumps(alias) + ";\n")
        bootstrap_file.write("window.CINTERFORGE_IF_SOURCE_REPAIR_ONLY = true;\n")
        bootstrap_file.write(
            "window.CINTERFORGE_IF_CODEOSS_AVAILABLE = "
            + ("true" if codeoss_is_installed() else "false")
            + ";\n"
        )

    if no_browser:
        return 0

    # No newly compiled runtime exists.  The server is still the normal authoring
    # host (including the Code bridge), but runtime staging is deliberately
    # skipped so a failed compile cannot replace the last successful Story.
    server = _start_browser_resource_server(
        session,
        compile_error.source,
        alias=alias,
        title=story.title,
        primary_agent=story.primary_agent,
        stage_runtime=False,
    )
    port = int(server.server_address[1])
    viewer_url = _viewer_url(port, session, session / "ifeditor.html") + "?catalog=skip"
    print(f"[ifplayer] Project repair editor: {viewer_url}", flush=True)
    if not serve_only:
        webbrowser.open(viewer_url)
    _start_browser_terminal_prompt(server)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    selected = str(getattr(server, "ifplayer_switch_alias", "") or "").strip()
    if selected:
        print(
            f"[ifplayer] switching project in existing backend process: "
            f"{alias} -> {selected} pid={os.getpid()}",
            flush=True,
        )
        return selected
    return 0


def open_project_catalog(*, no_browser: bool = False, serve_only: bool = False) -> int | str:
    """Open the lightweight Project catalog without staging a story session."""
    repo = _repo_root()
    source_root = _editor_source_root()
    empty_story = _interactive_fiction_root(repo) / "Intermediates" / "Catalog" / "Story"
    empty_story.mkdir(parents=True, exist_ok=True)

    # Catalog startup has exactly one filesystem synchronization job: refresh
    # launcher artwork from Agatha. Do not copy/stage the IFPlayer implementation
    # or enumerate every Project file merely to display eight launcher cards.
    from cf.ifserver.data.project_catalog import sync_authored_thumbnails
    sync_authored_thumbnails()

    if no_browser:
        return 0

    server = _start_browser_resource_server(
        source_root,
        empty_story,
        alias="catalog",
        title="Interactive Fiction",
        primary_agent="Agatha",
        stage_runtime=False,
        prepare_code_workspace=False,
    )
    server.ifplayer_project_alias = "catalog"
    port = int(server.server_address[1])
    viewer_url = _viewer_url(port, source_root, source_root / "ifeditor.html")
    print(f"[ifplayer] Project catalog: {viewer_url}", flush=True)
    if not serve_only:
        webbrowser.open(viewer_url)
    _start_browser_terminal_prompt(server)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    selected = str(getattr(server, "ifplayer_switch_alias", "") or "").strip()
    if selected:
        print(f"[ifplayer] Project selected from catalog: {selected}", flush=True)
        return selected
    return 0


def play(alias: str, *, no_browser: bool = False, serve_only: bool = False, solutions: bool = False, embedded: bool = False) -> int:
    repo = _repo_root()
    story = _launch_catalog(repo).get(alias)
    if story is None:
        raise RuntimeError(f"IFPlayer story alias is not staged or registered: {alias}")
    from cf.ifserver.data.project_source import authoritative_ni_source
    project = project_root_for_story_id(story.story_id)
    if authoritative_ni_source(project) is not None:
        if solutions or embedded:
            raise RuntimeError('Source-backed stories use Terminal Play; legacy RPG/solution launch is not supported')
        return play_built_project(story.story_id, no_browser=serve_only, validate_only=no_browser)
    os.environ["CINTERFORGE_IF_PRIMARY_AGENT"] = story.primary_agent

    # A single IFPlayer backend can switch between Projects without restarting.
    # Environment variables are process-global, so the previous Project's Data
    # authority must never survive that switch.  Rebind WorldData from the
    # selected Project identity before any launch/build work consults it.
    world_data_dir = data_dir(alias).resolve()
    world_data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["CINTERFORGE_IF_WORLD_DATA_DIR"] = str(world_data_dir)

    # Bind data-driven taxonomy before importing the engine/concept registry.
    os.environ["CINTERFORGE_IF_STORY_ALIAS"] = str(alias)
    # Import the full IF engine only for an actual story run.  The `linux`
    # harness must remain bootstrap-safe on a clean host where only system
    # Python is available and the CinterForge venv has not been created yet.
    from ..main import prepare_canonical_if_graph

    try:
        story_id, title, runtime, graph_dir = _ensure_runtime(repo, alias)
    except ProjectSourceCompileError as compile_error:
        return _open_project_after_compile_failure(
            alias,
            story,
            compile_error,
            no_browser=no_browser,
            serve_only=serve_only,
        )
    # Runtime asset bytes are Cloudflare-only; WorldData carries portable identities.
    os.environ.pop("CINTERFORGE_IF_STORY_ASSETS_DIR", None)
    os.environ["CINTERFORGE_IF_STORY_ALIAS"] = str(alias)
    # A Project Story created by an older/partial staging pass can contain a
    # complete-looking dungeon_map.json whose room catalog survived but whose
    # structural exits did not.  Do not stage that stale topology into Map/Test.
    # Rebuild the canonical Story closure from the exact runtime + matching Project
    # source in Intermediates, then let the normal promotion path below replace the
    # Project Story atomically.  This is source recovery, not inferred/fallback
    # topology: prepare_canonical_if_graph() admits authored exits only when the
    # Project source proves the exact runtime hash.
    project_story_dir = project_root(alias) / "Story"
    dungeon_map_path = graph_dir / "dungeon_map.json"
    if graph_dir == project_story_dir and dungeon_map_path.is_file():
        try:
            staged_dungeon_map = json.loads(dungeon_map_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"{title}: Project Story dungeon_map.json is unreadable: {exc}") from exc
        staged_rooms = staged_dungeon_map.get("rooms") if isinstance(staged_dungeon_map, dict) else None
        staged_connections = staged_dungeon_map.get("connections") if isinstance(staged_dungeon_map, dict) else None
        if (
            isinstance(staged_rooms, list)
            and len(staged_rooms) > 1
            and isinstance(staged_connections, list)
            and not staged_connections
        ):
            repair_dir = _interactive_fiction_root(repo) / "Intermediates" / "GeneratedGraphs" / story_id
            if repair_dir.exists():
                shutil.rmtree(repair_dir)
            print(
                f"[ifplayer] Project Story topology is empty for {len(staged_rooms)} rooms; "
                f"rebuilding exact-runtime source topology in {repair_dir}",
                flush=True,
            )
            prepare_canonical_if_graph(
                runtime, repair_dir, story_id=story_id, title=title, rebuild_for_runtime=True,
            )
            graph_dir = repair_dir

    frozen_world_gltf, frozen_world_svg, missing_world_artifacts = _resolve_frozen_world_files(graph_dir)
    if missing_world_artifacts:
        # The checked/staged graph is the preferred runtime source, but a missing
        # build artifact must not make standalone IFPlayer unusable.  Generate
        # the canonical presentation only when something required is absent.
        # This keeps the normal launch fast and dependency-light while preserving
        # the historical command-line ability to bootstrap a missing graph on a
        # maintainer machine (where Graphviz is available).
        missing = ", ".join(path.name for path in missing_world_artifacts)
        print(
            f"[ifplayer] Frozen world incomplete ({missing}); generating missing canonical artifacts in {graph_dir}",
            flush=True,
        )
        prepare_canonical_if_graph(runtime, graph_dir, story_id=story_id, title=title)

        # Re-resolve the generated products rather than assuming a particular
        # renderer filename.  If generation could not provide the complete world,
        # fail here with the exact remaining artifact names.
        frozen_world_gltf, frozen_world_svg, missing_world_artifacts = _resolve_frozen_world_files(graph_dir)
        if missing_world_artifacts:
            missing = ", ".join(path.name for path in missing_world_artifacts)
            raise RuntimeError(f"{title}: canonical world generation remained incomplete ({missing}) in {graph_dir}")

    # A launchable Project Story is a complete presentation closure, not merely
    # canonical_graph.json plus whichever renderer files happened to exist.
    # Source-only projects are initially generated in Intermediates so a failed
    # preparation cannot damage Project state. Once the canonical graph is
    # complete, generate the spatial scene and atomically promote the entire
    # closure into Projects/<STORY>/Story before staging Runtime/Session.
    if graph_dir != project_story_dir:
        from cf.ifserver.maintenance.spatial_scene import generate_unified_scene

        scene_output = graph_dir.parent / (story_id + "-Scene")
        if scene_output.exists():
            shutil.rmtree(scene_output)
        _default_scene, generated_scene = generate_unified_scene(
            graph_dir.parent,
            scene_output,
            story_ids={story_id},
        )
        shutil.copy2(generated_scene, graph_dir / "unified_scene.json")

        # prepare_canonical_if_graph() publishes browser media beneath SVG/.
        # Project/Story has a flatter machine-facing contract: resources fetched
        # as /Story/<name> must also exist at the Story root.  Promote the panel
        # manifest into that canonical location before validating the closure.
        panel_manifest = _frobozz_graph_resource(
            graph_dir,
            "ifplayer_panels.json",
            "SVG/ifplayer_panels.json",
        )
        if panel_manifest.is_file() and panel_manifest != graph_dir / "ifplayer_panels.json":
            shutil.copy2(panel_manifest, graph_dir / "ifplayer_panels.json")

        # SVG is renderer/build scratch.  Preserve the one frozen 2D presentation
        # needed by Runtime at the Story root, then discard the large generated SVG
        # working tree before Project promotion.  A later Build regenerates SVG in
        # Intermediates; Projects/<STORY>/Story never owns that scratch directory.
        generated_svg = next(
            (candidate for candidate in (
                graph_dir / "world_svg.svg",
                graph_dir / "SVG" / "ifplayer.svg",
                graph_dir / "SVG" / "canonical_graph_base.svg",
                graph_dir / "SVG" / "canonical_graph.svg",
            ) if candidate.is_file()),
            graph_dir / "world_svg.svg",
        )
        if generated_svg.is_file() and generated_svg != graph_dir / "world_svg.svg":
            shutil.copy2(generated_svg, graph_dir / "world_svg.svg")
        generated_svg_dir = graph_dir / "SVG"
        if generated_svg_dir.is_dir():
            shutil.rmtree(generated_svg_dir)

        required_story_presentation = (
            "canonical_graph.json",
            "dungeon_map.json",
            "dungeon_map.gltf",
            "ifplayer_panels.json",
            "unified_scene.json",
        )
        missing_presentation = [
            name for name in required_story_presentation
            if not (graph_dir / name).is_file()
        ]
        if missing_presentation:
            raise RuntimeError(
                f"{title}: generated Project Story presentation is incomplete before promotion: "
                f"{missing_presentation} in {graph_dir}"
            )

        # Never replace a Project's last usable Story with a structurally empty
        # multi-room build.  Source/Build owns topology; zero exits here means
        # extraction failed and must be repaired rather than silently published.
        generated_dungeon_map = json.loads(
            (graph_dir / "dungeon_map.json").read_text(encoding="utf-8")
        )
        generated_rooms = generated_dungeon_map.get("rooms") if isinstance(generated_dungeon_map, dict) else None
        generated_connections = generated_dungeon_map.get("connections") if isinstance(generated_dungeon_map, dict) else None
        if (
            isinstance(generated_rooms, list)
            and len(generated_rooms) > 1
            and isinstance(generated_connections, list)
            and not generated_connections
        ):
            raise RuntimeError(
                f"{title}: refusing to promote structurally empty Story: "
                f"{len(generated_rooms)} rooms and 0 connections in {graph_dir}. "
                "Project Source topology extraction must succeed before Story promotion."
            )

        promotion = project_story_dir.with_name(f"~story{os.getpid():x}")
        if promotion.exists():
            shutil.rmtree(promotion)
        shutil.copytree(graph_dir, promotion)
        promoted_runtime = promotion / runtime.name
        shutil.copy2(runtime, promoted_runtime)

        if project_story_dir.exists():
            shutil.rmtree(project_story_dir)
        promotion.replace(project_story_dir)
        if scene_output.exists():
            shutil.rmtree(scene_output)
        if graph_dir.exists():
            shutil.rmtree(graph_dir)

        graph_dir = project_story_dir
        runtime = project_story_dir / runtime.name
        frozen_world_gltf, frozen_world_svg, missing_world_artifacts = _resolve_frozen_world_files(graph_dir)
        if missing_world_artifacts:
            missing = ", ".join(path.name for path in missing_world_artifacts)
            raise RuntimeError(f"{title}: promoted Project Story remained incomplete ({missing}) in {graph_dir}")
        print(f"[ifplayer] Promoted complete generated Story presentation into Project: {graph_dir}", flush=True)

    # Complete presentation resources are mandatory before Runtime staging.
    # Regenerate panels from the canonical graph when an older Project Story
    # predates that artifact, and generate the per-story spatial scene through
    # a disposable graph-root shaped exactly like the scene generator expects.
    if not (graph_dir / "ifplayer_panels.json").is_file():
        prepare_canonical_if_graph(runtime, graph_dir, story_id=story_id, title=title)
    if not (graph_dir / "unified_scene.json").is_file():
        from cf.ifserver.maintenance.spatial_scene import generate_unified_scene

        scene_scratch_root = _interactive_fiction_root(repo) / "Intermediates" / "SceneStaging"
        scene_graph = scene_scratch_root / story_id
        scene_output = scene_scratch_root / "Output"
        if scene_scratch_root.exists():
            shutil.rmtree(scene_scratch_root)
        scene_graph.mkdir(parents=True, exist_ok=True)
        for scene_input_name in ("canonical_graph.json", "dungeon_map.json"):
            scene_input = graph_dir / scene_input_name
            if not scene_input.is_file():
                raise RuntimeError(
                    f"{title}: cannot generate unified_scene.json without {scene_input_name}: {scene_input}"
                )
            shutil.copy2(scene_input, scene_graph / scene_input_name)
        _default_scene, generated_scene = generate_unified_scene(
            scene_scratch_root,
            scene_output,
            story_ids={story_id},
        )
        shutil.copy2(generated_scene, graph_dir / "unified_scene.json")
        shutil.rmtree(scene_scratch_root)

    # Older Project Stories may still contain the pre-reorganization SVG build
    # tree.  Flatten the frozen graph image once and remove the generated scratch.
    legacy_story_svg = graph_dir / "SVG"
    if legacy_story_svg.is_dir():
        frozen_svg = next(
            (candidate for candidate in (
                graph_dir / "world_svg.svg",
                graph_dir / "SVG" / "ifplayer.svg",
                graph_dir / "SVG" / "canonical_graph_base.svg",
                graph_dir / "SVG" / "canonical_graph.svg",
            ) if candidate.is_file()),
            graph_dir / "world_svg.svg",
        )
        if frozen_svg.is_file() and frozen_svg != graph_dir / "world_svg.svg":
            shutil.copy2(frozen_svg, graph_dir / "world_svg.svg")
        shutil.rmtree(legacy_story_svg)

    required_project_story = ("ifplayer_panels.json", "unified_scene.json")
    missing_project_story = [name for name in required_project_story if not (graph_dir / name).is_file()]
    if missing_project_story:
        raise RuntimeError(
            f"{title}: Project Story presentation is incomplete: {missing_project_story} in {graph_dir}"
        )

    runtime_output_dir = project_root(alias) / "Runtime" / "Session"

    # Remove timestamped runtime-session backups created by older builds.
    # Project Runtime/Session is disposable launch state and must not accumulate
    # historical sibling directories.
    for legacy_runtime in runtime_output_dir.parent.glob(runtime_output_dir.name + ".previous-*"):
        if legacy_runtime.is_dir() and not legacy_runtime.is_symlink():
            shutil.rmtree(legacy_runtime)
        else:
            legacy_runtime.unlink()

    runtime_output_dir.mkdir(parents=True, exist_ok=True)

    # Projects/<STORY>/Data is the one mutable WorldData/Map authority. There is
    # no separate Authoring/WorldData working mirror. Save, Build, Map, Test,
    # Push, and Pull all resolve this exact directory.
    world_data_dir = data_dir(alias).resolve()
    configured_world_data = str(os.environ.get("CINTERFORGE_IF_WORLD_DATA_DIR", "")).strip()
    if configured_world_data and Path(configured_world_data).expanduser().resolve() != world_data_dir:
        raise RuntimeError(
            f"{story_id}: CINTERFORGE_IF_WORLD_DATA_DIR points outside Project authority: "
            f"{configured_world_data}; expected {world_data_dir}"
        )
    world_data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["CINTERFORGE_IF_WORLD_DATA_DIR"] = str(world_data_dir)
    os.environ["CINTERFORGE_IF_STORY_ALIAS"] = str(alias)
    print(f"[ifplayer-physics] Project WorldData authority alias={alias} path={world_data_dir}", flush=True)

    working_map_shell = authored_member(world_data_dir, "map_shell.json")
    if working_map_shell.is_file():
        try:
            working_map_shell_payload = json.loads(working_map_shell.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError(
                f"{story_id}: working map_shell.json is unreadable: {working_map_shell}: {exc}"
            ) from exc
        working_floor_names = working_map_shell_payload.get("floor_names")
        if working_floor_names is not None and not isinstance(working_floor_names, dict):
            raise RuntimeError(
                f"{story_id}: working map_shell.json floor_names must be an object: {working_map_shell}"
            )
        # floor_names is authored presentation metadata, not a prerequisite for
        # a valid generated structural map.  Fresh source-backed Projects can
        # legitimately start with an empty/generated map_shell and acquire floor
        # names only after the author edits the map.

    # Deterministic Play proof is optional for a staged story.  A story with a
    # canonical world and runnable Z-machine binary must still be launchable in
    # IFPlayer for inspection/editor/Solve even when no verified solution replay
    # has been published yet (for example a newly-authored Inform story).  When
    # an atlas exists, however, its runtime hash remains a strict integrity check.
    deterministic_atlas_path = graph_dir / "deterministic_atlas.json"
    deterministic_atlas: dict[str, object] | None = None
    actual_runtime_sha256 = hashlib.sha256(runtime.read_bytes()).hexdigest().lower()
    if deterministic_atlas_path.is_file():
        deterministic_atlas = json.loads(deterministic_atlas_path.read_text(encoding="utf-8"))
        expected_runtime_sha256 = str(deterministic_atlas.get("runtime_sha256") or "").strip().lower()
        if expected_runtime_sha256 and expected_runtime_sha256 != actual_runtime_sha256:
            raise RuntimeError(
                f"{title}: installed Interactive Fiction Starter Pack is internally inconsistent: "
                f"runtime does not match deterministic atlas; expected_sha256={expected_runtime_sha256} "
                f"actual_sha256={actual_runtime_sha256} runtime={runtime}. "
                "Run normal CinterForge setup to reinstall the published Starter Pack."
            )
        print(
            f"[ifplayer] Verified runtime identity: sha256={actual_runtime_sha256} "
            f"seed={int(deterministic_atlas.get('random_seed') or 1)}",
            flush=True,
        )
    else:
        print(
            f"[ifplayer] Deterministic Play proof not published for {title}; "
            "launching IFPlayer without verified Play replay.",
            flush=True,
        )

    # Locate the verifier proof now, but do NOT stage it into Runtime yet.
    # Runtime may be archived/recreated below when the frozen world changes.
    # Staging before that reset caused a deterministic two-launch failure: the
    # first launch copied verified_replay.jsonl, then moved it away with the old
    # Runtime directory while CINTERFORGE_IF_VERIFIED_REPLAY still pointed at
    # the now-missing path.  The second launch happened to work only because
    # the new world marker already matched.  Keep source validation here and
    # perform the actual Runtime copy only after world mounting/reset is final.
    # Play is a product runtime feature.  Its deterministic verifier proof must
    # therefore travel inside the Starter Pack with the exact story binary and
    # deterministic atlas it validates.  Never make a customer/source consumer
    # depend on the maintainer-only sibling SolutionValidation build tree.
    # Organized staged products return Products/<story>/Story as graph_dir.
    # Legacy/configured content returns Graphs/<story>. Resolve the Starter Pack
    # staging root from the actual shape rather than assuming Graphs geometry.
    if graph_dir.name == "Story" and graph_dir.parent.name == story_id:
        starter_pack_root = graph_dir.parents[2]
        packaged_replay = graph_dir / "verified_replay.jsonl"
    else:
        starter_pack_root = graph_dir.parent.parent
        packaged_replay = graph_dir / "verified_replay.jsonl"
    staged_replay = starter_pack_root / "SolutionValidation" / story_id / "verified_replay.jsonl"
    verified_replay_source = packaged_replay if packaged_replay.is_file() else staged_replay
    verified_play_available = deterministic_atlas is not None and verified_replay_source.is_file()
    os.environ["CINTERFORGE_IF_PLAY_AVAILABLE"] = "1" if verified_play_available else "0"

    # Pin every shared IF writer away from the immutable build tree.  This is a
    # second line of defense in addition to routing all runtime output below to
    # Runtime/STORY: an accidental future writer pointed at Graphs/STORY fails
    # loudly instead of corrupting the deterministic world.
    os.environ["CINTERFORGE_IF_IMMUTABLE_GRAPH_ROOT"] = str(graph_dir.resolve())
    os.environ["CINTERFORGE_IF_FROZEN_WORLD_ROOT"] = str(graph_dir.resolve())
    os.environ["CINTERFORGE_IF_FROZEN_GRAPH_DIR"] = str(graph_dir.resolve())
    os.environ["CINTERFORGE_IF_FROZEN_WORLD_GLTF"] = str(frozen_world_gltf.resolve())
    os.environ["CINTERFORGE_IF_FROZEN_WORLD_SVG"] = str(frozen_world_svg.resolve())
    unified_scene = graph_dir / "unified_scene.json"
    if not unified_scene.is_file():
        unified_scene = starter_pack_root / "UnifiedScene" / "unified_scene.json"
    if unified_scene.is_file():
        # The packaged unified scene is immutable topology/presentation input.
        # In authoring, saved Story WorldData/map.json is the placement authority.
        # Build a disposable Runtime/Session scene with those authored room/group
        # records overlaid before any browser resources are staged.
        runtime_unified_scene = runtime_output_dir / "unified_scene.json"
        scene_payload = json.loads(unified_scene.read_text(encoding="utf-8"))
        if not isinstance(scene_payload, dict):
            raise RuntimeError(f"{title}: unified scene must be a JSON object: {unified_scene}")

        authored_map_path = authored_member(world_data_dir, "map.json")
        authored_room_count = 0
        authored_group_count = 0
        if authored_map_path.is_file():
            authored_map = json.loads(authored_map_path.read_text(encoding="utf-8"))
            if not isinstance(authored_map, dict):
                raise RuntimeError(f"{title}: authored map must be a JSON object: {authored_map_path}")

            scene_rooms = scene_payload.get("rooms")
            if not isinstance(scene_rooms, dict):
                scene_rooms = {}
                scene_payload["rooms"] = scene_rooms
            authored_rooms = authored_map.get("rooms")
            if isinstance(authored_rooms, dict):
                # Story/scene owns room membership and topology. Project Data owns
                # spatial placement. Inform object:<number> IDs are compile-local and
                # MUST NOT participate in this join: after a rebuild the same object
                # number can identify a different room. Overlay authored placement
                # directly onto the new scene roster by stable id when available,
                # otherwise by exact unique printed room name. New Story rooms simply
                # retain their generated placement.
                def canonical_room_id(value: object) -> str:
                    room_id = str(value or "").strip()
                    prefix = f"{alias}:"
                    if room_id.lower().startswith(prefix.lower()):
                        room_id = room_id[len(prefix):]
                    return room_id

                def is_compiler_object_id(value: object) -> bool:
                    return bool(re.fullmatch(r"object:\d+", canonical_room_id(value), re.IGNORECASE))

                def normalized_room_name(value: object) -> str:
                    # Exact printed-name identity, with only Unicode/case normalization
                    # needed to make straight/curly apostrophe compiler spellings equal.
                    text = str(value or "").casefold().replace("’", "'")
                    return " ".join(text.split())

                scene_stable_ids: dict[str, list[tuple[str, dict[str, object]]]] = {}
                scene_names: dict[str, list[tuple[str, dict[str, object]]]] = {}
                for scene_id, scene_room in scene_rooms.items():
                    if not isinstance(scene_room, dict):
                        continue
                    owner = str(scene_room.get("game") or scene_room.get("story") or "").strip()
                    if owner and owner.lower() not in {alias.lower(), title.lower()}:
                        continue
                    for candidate in (scene_room.get("canonical_room_id"), scene_room.get("id"), scene_id):
                        stable_id = canonical_room_id(candidate)
                        if stable_id and not is_compiler_object_id(stable_id):
                            scene_stable_ids.setdefault(stable_id, []).append((scene_id, scene_room))
                    name_key = normalized_room_name(scene_room.get("name") or scene_room.get("label"))
                    if name_key:
                        scene_names.setdefault(name_key, []).append((scene_id, scene_room))

                authored_names: dict[str, list[tuple[str, dict[str, object]]]] = {}
                for authored_id, authored_room in authored_rooms.items():
                    if not isinstance(authored_room, dict):
                        continue
                    name_key = normalized_room_name(authored_room.get("name") or authored_room.get("title"))
                    if name_key:
                        authored_names.setdefault(name_key, []).append((str(authored_id), authored_room))

                matched_scene_ids: set[str] = set()
                for authored_id, authored_room in authored_rooms.items():
                    if not isinstance(authored_room, dict):
                        continue
                    matches: list[tuple[str, dict[str, object]]] = []
                    authored_stable_id = canonical_room_id(authored_room.get("canonical_room_id") or authored_room.get("id") or authored_id)
                    if authored_stable_id and not is_compiler_object_id(authored_stable_id):
                        stable_matches = scene_stable_ids.get(authored_stable_id, [])
                        if len(stable_matches) == 1:
                            matches = stable_matches
                    if not matches:
                        name_key = normalized_room_name(authored_room.get("name") or authored_room.get("title"))
                        scene_name_matches = scene_names.get(name_key, []) if name_key else []
                        authored_name_matches = authored_names.get(name_key, []) if name_key else []
                        if len(scene_name_matches) == 1 and len(authored_name_matches) == 1:
                            matches = scene_name_matches
                    if len(matches) != 1:
                        continue
                    matched_scene_id, matched_scene_room = matches[0]
                    if matched_scene_id in matched_scene_ids:
                        raise RuntimeError(f"{title}: duplicate authored spatial match for scene room {matched_scene_id!r}")
                    merged_room = dict(matched_scene_room)
                    for field in ("localXYZ", "floorY", "groups", "group", "rotation", "scale"):
                        if field in authored_room:
                            merged_room[field] = authored_room[field]
                    merged_room["id"] = str(matched_scene_room.get("id") or matched_scene_id)
                    merged_room["game"] = alias
                    scene_rooms[matched_scene_id] = merged_room
                    matched_scene_ids.add(matched_scene_id)
                    authored_room_count += 1

                # New Story rooms must not manufacture a new floor merely because
                # their generated atlas placement happens to use another Y level.
                # Seed each genuinely new room from an already-authored connected
                # neighbor. Horizontal exits inherit that neighbor's authored floor;
                # only explicit up/down topology may introduce a floor above/below.
                # This preserves the Project floor stack while still giving new
                # structural rooms a deterministic initial placement.
                connectors = scene_payload.get("connectors")
                if isinstance(connectors, list):
                    horizontal_deltas = {
                        "north": (0.0, 0.0, 1.0),
                        "south": (0.0, 0.0, -1.0),
                        "east": (1.0, 0.0, 0.0),
                        "west": (-1.0, 0.0, 0.0),
                        "northeast": (1.0, 0.0, 1.0),
                        "northwest": (-1.0, 0.0, 1.0),
                        "southeast": (1.0, 0.0, -1.0),
                        "southwest": (-1.0, 0.0, -1.0),
                    }
                    authored_y_values = sorted({
                        float(room.get("localXYZ", [0, 0, 0])[1])
                        for scene_id, room in scene_rooms.items()
                        if scene_id in matched_scene_ids
                        and isinstance(room, dict)
                        and isinstance(room.get("localXYZ"), list)
                        and len(room["localXYZ"]) >= 3
                    })
                    authored_gaps = [
                        authored_y_values[index] - authored_y_values[index - 1]
                        for index in range(1, len(authored_y_values))
                        if authored_y_values[index] - authored_y_values[index - 1] > 1e-6
                    ]
                    semantic_gap = min(authored_gaps) if authored_gaps else 1.0
                    room_step = 16.0

                    for new_scene_id, new_room in scene_rooms.items():
                        if new_scene_id in matched_scene_ids or not isinstance(new_room, dict):
                            continue
                        candidates = []
                        for connector in connectors:
                            if not isinstance(connector, dict):
                                continue
                            source = str(connector.get("from") or "")
                            target = str(connector.get("to") or "")
                            action = str(connector.get("action") or "").strip().casefold()
                            if source == new_scene_id and target in matched_scene_ids:
                                candidates.append((target, action, True))
                            elif target == new_scene_id and source in matched_scene_ids:
                                candidates.append((source, action, False))
                        if not candidates:
                            # A newly compiled Story room may not have a connector whose
                            # endpoint IDs survive into the presentation scene.  That must
                            # never allow its generated atlas Y to manufacture another
                            # authored floor.  Preserve generated X/Z, but snap Y onto the
                            # nearest existing authored floor.  The user can explicitly
                            # create/move it to another floor later.
                            generated_xyz = new_room.get("localXYZ")
                            if (
                                isinstance(generated_xyz, list)
                                and len(generated_xyz) >= 3
                                and authored_y_values
                            ):
                                generated_y = float(generated_xyz[1])
                                authored_y = min(
                                    authored_y_values,
                                    key=lambda candidate_y: abs(candidate_y - generated_y),
                                )
                                new_room["localXYZ"] = [
                                    float(generated_xyz[0]),
                                    authored_y,
                                    float(generated_xyz[2]),
                                ]
                                new_room["floorY"] = authored_y
                            continue
                        neighbor_id, action, reversed_edge = candidates[0]
                        neighbor = scene_rooms.get(neighbor_id)
                        neighbor_xyz = neighbor.get("localXYZ") if isinstance(neighbor, dict) else None
                        if not isinstance(neighbor_xyz, list) or len(neighbor_xyz) < 3:
                            continue
                        x, y, z = (float(neighbor_xyz[0]), float(neighbor_xyz[1]), float(neighbor_xyz[2]))
                        if action in horizontal_deltas:
                            dx, _, dz = horizontal_deltas[action]
                            if reversed_edge:
                                dx, dz = -dx, -dz
                            x += dx * room_step
                            z += dz * room_step
                        elif action in {"up", "down"}:
                            dy = semantic_gap if action == "up" else -semantic_gap
                            if reversed_edge:
                                dy = -dy
                            y += dy
                        else:
                            # Unknown/non-spatial actions do not justify a new floor.
                            # Keep the authored neighbor floor and only use generated X/Z.
                            generated_xyz = new_room.get("localXYZ")
                            if isinstance(generated_xyz, list) and len(generated_xyz) >= 3:
                                x, z = float(generated_xyz[0]), float(generated_xyz[2])
                        new_room["localXYZ"] = [x, y, z]
                        new_room["floorY"] = y

            scene_groups = scene_payload.get("groups")
            if not isinstance(scene_groups, dict):
                scene_groups = {}
                scene_payload["groups"] = scene_groups
            authored_groups = authored_map.get("groups")
            if isinstance(authored_groups, dict):
                for group_id, authored_group in authored_groups.items():
                    if not isinstance(authored_group, dict):
                        continue
                    existing_group = scene_groups.get(group_id)
                    merged_group = dict(existing_group) if isinstance(existing_group, dict) else {}
                    merged_group.update(authored_group)
                    merged_group["id"] = str(group_id)
                    scene_groups[str(group_id)] = merged_group
                    authored_group_count += 1

        # Project Data owns the complete authored Map shell.  Carry it into the
        # disposable Runtime Session explicitly instead of relying on a later
        # browser fetch from generated presentation folders.  This preserves the
        # castle transform, authored floor coordinate system/names/offsets/scales,
        # sectioning, and camera across Story rebuilds.
        authored_map_shell_path = authored_member(world_data_dir, "map_shell.json")
        if authored_map_shell_path.is_file():
            authored_map_shell = json.loads(authored_map_shell_path.read_text(encoding="utf-8"))
            if not isinstance(authored_map_shell, dict):
                raise RuntimeError(f"{title}: authored map shell must be a JSON object: {authored_map_shell_path}")
            scene_payload["map_shell_transform"] = authored_map_shell

        runtime_unified_scene.write_text(
            json.dumps(scene_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.environ["CINTERFORGE_IF_UNIFIED_SCENE"] = str(runtime_unified_scene.resolve())
        print(
            f"[ifplayer] Authoring spatial bootstrap alias={alias} "
            f"rooms={authored_room_count} groups={authored_group_count} "
            f"source={authored_map_path} runtime={runtime_unified_scene}",
            flush=True,
        )
    if os.environ.get("CINTERFORGE_IF_ALL", "").strip() == "1":
        frobozz_map_dir = frobozz_data_dir() / "map"
        frobozz_map_gltf = frobozz_map_dir / "map.glb"
        frobozz_map_seed = frobozz_map_dir / "map.json"
        if not frobozz_map_gltf.is_file() or not frobozz_map_seed.is_file():
            raise RuntimeError(f"IFPlayer Frobozz requires merged Frobozz map assets in {frobozz_map_dir}")
        frobozz_world_data = frobozz_data_dir()
        frobozz_world_data.mkdir(parents=True, exist_ok=True)
        frobozz_map = frobozz_world_data / "map.json"
        if not frobozz_map.is_file():
            shutil.copy2(frobozz_map_seed, frobozz_map)
            print(f"[ifplayer frobozz] initialized persistent WorldData from Story seed: {frobozz_map}", flush=True)
        os.environ["CINTERFORGE_IF_FROBOZZ_MAP_GLTF"] = str(frobozz_map_gltf.resolve())
        os.environ.setdefault("CINTERFORGE_IF_FROBOZZ_MAP_JSON", str(frobozz_map.resolve()))
        os.environ.pop("CINTERFORGE_IF_FROBOZZ_MAP_REPO_JSON", None)
    print(f"[ifplayer] Frozen 2D world: {frozen_world_svg}", flush=True)
    print(f"[ifplayer] Frozen 3D world: {frozen_world_gltf}", flush=True)

    world_source = graph_dir / "canonical_graph.json"
    runtime_graph = runtime_output_dir / "canonical_graph.json"
    world_sha256 = __import__("hashlib").sha256(world_source.read_bytes()).hexdigest()
    world_marker = runtime_output_dir / "WorldSource.json"
    marker_payload: dict[str, object] = {}
    if world_marker.is_file():
        try:
            loaded_marker = json.loads(world_marker.read_text(encoding="utf-8"))
            if isinstance(loaded_marker, dict):
                marker_payload = loaded_marker
        except Exception:
            marker_payload = {}

    if not runtime_graph.is_file():
        shutil.copyfile(world_source, runtime_graph)
        world_marker.write_text(
            json.dumps({"schema": "cinterforge.if.runtime-world-source.v1", "canonical_graph_sha256": world_sha256}, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[ifplayer] Loaded frozen world into runtime session: {world_source}", flush=True)
    elif str(marker_payload.get("canonical_graph_sha256") or "") != world_sha256:
        # Runtime/Session is disposable launch state.  When the deterministic
        # world changes, replace the old session instead of accumulating
        # timestamped backup trees beside the live runtime.
        if runtime_output_dir.exists():
            shutil.rmtree(runtime_output_dir)
        runtime_output_dir.mkdir(parents=True, exist_ok=True)
        runtime_graph = runtime_output_dir / "canonical_graph.json"
        world_marker = runtime_output_dir / "WorldSource.json"
        shutil.copyfile(world_source, runtime_graph)
        world_marker.write_text(
            json.dumps({"schema": "cinterforge.if.runtime-world-source.v1", "canonical_graph_sha256": world_sha256}, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"[ifplayer] Frozen world changed; replaced disposable runtime session "
            f"and loaded the new world read-only from {graph_dir}",
            flush=True,
        )
    else:
        print(f"[ifplayer] Frozen world mounted read-only: {graph_dir}", flush=True)

    # Session reset above can remove the authored spatial overlay prepared earlier.
    # Restore that exact scene only after the final Runtime/Session is established.
    if unified_scene.is_file():
        final_unified_scene = runtime_output_dir / "unified_scene.json"
        final_unified_scene.write_text(
            json.dumps(scene_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.environ["CINTERFORGE_IF_UNIFIED_SCENE"] = str(final_unified_scene.resolve())
        if not final_unified_scene.is_file():
            raise RuntimeError(f"{title}: authored unified scene not staged: {final_unified_scene}")

    # The Runtime directory is now final for this launch.  Stage the verified
    # replay only after any frozen-world migration above so the environment
    # always names a file in the live Runtime tree, never in an archived one.
    verified_replay_runtime = runtime_output_dir / "verified_replay.jsonl"
    if verified_play_available:
        shutil.copyfile(verified_replay_source, verified_replay_runtime)
        if not verified_replay_runtime.is_file():
            raise RuntimeError(
                f"{title}: verified Play replay did not survive Runtime staging: "
                f"{verified_replay_runtime}"
            )
        os.environ["CINTERFORGE_IF_VERIFIED_REPLAY"] = str(verified_replay_runtime.resolve())
        print(f"[ifplayer] Verified Play replay: {verified_replay_runtime}", flush=True)
    else:
        os.environ.pop("CINTERFORGE_IF_VERIFIED_REPLAY", None)
        if verified_replay_runtime.is_file():
            verified_replay_runtime.unlink()
        print(f"[ifplayer] Verified Play replay unavailable for {title}; Play remains unavailable.", flush=True)

    # ``--solutions`` seeds the runtime-session human-readable solution oracle.
    # Removing that file gives the discovery run no preloaded puzzle answers.
    solution_path = runtime_output_dir / "solutions.json"
    if solutions:
        authored_solution_path = authored_member(data_dir(alias), "solutions.json")
        if not authored_solution_path.is_file():
            raise RuntimeError(f"No repo-authored solutions for {alias}: {authored_solution_path}")
        solution_payload = json.loads(authored_solution_path.read_text(encoding="utf-8"))
        rows = solution_payload.get("solutions") if isinstance(solution_payload, dict) else solution_payload
        if not isinstance(rows, list):
            raise RuntimeError(f"Repo solutions have invalid schema: {authored_solution_path}")
        # ``--solutions`` explicitly means run the authored acceptance-test
        # walkthrough. Refresh it every time so an older graph-local schema or
        # stale test copy cannot silently survive a code/data upgrade. A normal
        # run without this switch never overwrites the graph-local file.
        # Shared/container filesystems may reject timestamp/metadata preservation
        # even when ordinary file writes are valid.  solutions.json is runtime
        # input data, so copy its bytes without requiring copystat semantics.
        shutil.copyfile(authored_solution_path, solution_path)
        print(f"[ifplayer] Seeded solutions chains={len(rows)} source={authored_solution_path} destination={solution_path}", flush=True)
    elif solution_path.is_file():
        print(f"[ifplayer] Using existing solutions: {solution_path}", flush=True)
    else:
        print("[ifplayer] Solutions absent; agents must discover solution chains", flush=True)

    # Runtime launch is browser-owned. Prepare only static presentation data;
    # Runtime launch is presentation staging only. Canonical graph mining,
    # Graphviz layout, semantic extraction, traversal/checkpoint generation and
    # other Python world-building belong to --update-data. Keeping them out of
    # launch prevents legacy Python session machinery from becoming live merely
    # because a browser feature is added or an authoring backend is present.
    _stage_browser_presentation(runtime_output_dir, graph_dir, alias=alias, title=title, primary_agent=story.primary_agent)
    if unified_scene.is_file():
        # Atomic editor staging replaces Runtime/Session, including the earlier
        # authored overlay. Restore it into the published session before HTTP
        # resource staging consumes CINTERFORGE_IF_UNIFIED_SCENE.
        final_unified_scene = runtime_output_dir / "unified_scene.json"
        final_unified_scene.write_text(
            json.dumps(scene_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.environ["CINTERFORGE_IF_UNIFIED_SCENE"] = str(final_unified_scene.resolve())
    if no_browser:
        return 0

    # Standalone and embedded CinterForge both use IFPlayer's real resource
    # server. Embedded launch sets --serve-only and CINTERFORGE_IFPLAYER_PORT=legacy standalone:
    # same handler, same /Assets and /rpg contracts, no extra browser window.
    # Standalone launch keeps opening its browser normally.
    # Standalone IFPlayer needs only a resource host. It deliberately exposes no
    # gameplay/traversal control API: Session/Play execute in browser Bocfel.
    # Backend-only requests therefore fail normally and the UI enters its
    # JavaScript-Only mode instead of resurrecting the old Python session engine.
    server = _start_browser_resource_server(
        runtime_output_dir, runtime, alias=alias, title=title,
        primary_agent=story.primary_agent, embedded=embedded,
    )
    # The embedded dispatcher identifies the active project through this field.
    # The standalone catalog and Frobozz paths set it explicitly too.
    server.ifplayer_project_alias = alias
    if embedded:
        return server
    port = int(server.server_address[1])
    html = runtime_output_dir / "ifeditor.html"
    viewer_url = _viewer_url(port, runtime_output_dir, html)
    print(f"[ifplayer] Viewer: {viewer_url}", flush=True)
    if not serve_only:
        webbrowser.open(viewer_url)
    _start_browser_terminal_prompt(server)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    selected = str(getattr(server, "ifplayer_switch_alias", "") or "").strip()
    if selected:
        print(f"[ifplayer] switching project in existing backend process: {alias} -> {selected} pid={os.getpid()}", flush=True)
        return selected
    return 0


def _rmtree_generated_session_strict(path: Path, *, attempts: int = 20, delay: float = 0.1) -> None:
    """Remove a detached generated session tree, retrying only macOS ENOTEMPTY."""
    path = path.resolve()
    for attempt in range(attempts):
        if not path.exists():
            return
        try:
            shutil.rmtree(path)
            return
        except OSError as exc:
            if exc.errno != errno.ENOTEMPTY or attempt + 1 >= attempts:
                raise
            time.sleep(delay)


def _publish_generated_session(staged: Path, live: Path) -> None:
    """Publish a complete generated session without deleting the live tree in place."""
    staged = staged.resolve(); live = live.resolve()
    retired = live.with_name(f"~r{os.getpid():x}")
    moved_live = False
    if live.exists():
        live.rename(retired)
        moved_live = True
    try:
        staged.rename(live)
    except BaseException:
        if moved_live and retired.exists() and not live.exists():
            retired.rename(live)
        raise
    if moved_live:
        _rmtree_generated_session_strict(retired)


def _stage_browser_presentation(root: Path, graph_dir: Path, *, alias: str, title: str, primary_agent: str, catalog_only: bool = False) -> None:
    """Assemble a fresh Editor session from current implementation + Project Story."""
    del title, primary_agent
    live_root = root.resolve(); graph_dir = graph_dir.resolve()
    root = live_root.with_name(f"~s{os.getpid():x}")
    if root.exists():
        raise RuntimeError(f"IFPlayer session staging path unexpectedly exists: {root}")
    repo = _repo_root()
    # Development Editor sessions are assembled from two authorities only:
    # current IFPlayer implementation source plus this Project's generated Story.
    # ProductStaging and Packs are disposable build/publication outputs and are
    # never used as the editable session authority.
    if catalog_only:
        # The Project catalog is an IFPlayer host state, not a Project launch.
        # It must never select, compile, stage, or mutate an arbitrary story merely
        # to make the catalog visible. A Project becomes active only after the user
        # selects it through /host/select-project.
        project = None
        project_story_source = None
    else:
        story_spec = _launch_catalog(repo).get(alias)
        if story_spec is None:
            raise RuntimeError(f"Unknown IF Project alias while staging editor: {alias}")
        project = project_root_for_story_id(story_spec.story_id).resolve()
        project_story = project_semantic_root(project).resolve()
        if graph_dir != project_story:
            # A source-only Project may be opened before its first successful Build.
            # In that case graph_dir is a disposable generated workspace; use it only
            # as launch material and never mistake ProductStaging/Plays for authority.
            project_story_source = graph_dir
        else:
            project_story_source = project_story

    source_root = _editor_source_root()
    root.mkdir(parents=True, exist_ok=True)
    for name in ("Runtime", "Style", "Media", "Authoring"):
        source_dir = source_root / name
        if not source_dir.is_dir():
            raise RuntimeError(f"{alias}: current IFPlayer editor source is missing required directory: {source_dir}")
        shutil.copytree(source_dir, root / name, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store'))
    for name in ("ifplayer.html", "ifeditor.html"):
        source_file = source_root / name
        if not source_file.is_file():
            raise RuntimeError(f"{alias}: current IFPlayer editor source is missing: {source_file}")
        shutil.copy2(source_file, root / name)
    story_destination = root / "Story"
    story_destination.mkdir(parents=True, exist_ok=True)
    if project_story_source is not None and project_story_source.is_dir():
        shutil.copytree(project_story_source, story_destination, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store'))

    # projects.js is shared browser bootstrap data, not per-story Story state.
    # Generate it directly into the staged implementation Runtime so editor/player
    # HTML never depends on a global Builds/InteractiveFiction/Story directory.
    from cf.ifserver.data.project_catalog import generate_projects_manifest
    projects_manifest = generate_projects_manifest(publish=False)
    projects_script = (
        "window.CINTERFORGE_IF_PROJECTS = "
        + json.dumps(projects_manifest, ensure_ascii=False, separators=(",", ":"))
        + ";\n"
    )
    (root / "Runtime" / "projects.js").write_text(projects_script, encoding="utf-8")

    # Validate the exact HTML that will be served from the generated Runtime
    # Session.  Source-only checks are insufficient: a stale entry point can
    # otherwise request a deleted class even when the staged Engine tree is
    # current.
    obsolete_asset_script = "Runtime/Engine/Player/" + "CIFPlayer" + "Objaverse.js"
    asset_browser_script = "Runtime/Engine/Asset/CIFAssetBrowser.js"
    asset_browser_consumers = (
        "Runtime/Engine/Player/CIFPlayerRPG.js",
        "Runtime/Engine/Play/CIFCommands.js",
        "Runtime/Engine/UI/CIFLobby.js",
    )
    for html_name in ("ifeditor.html", "ifplayer.html"):
        staged_html_path = root / html_name
        staged_html = staged_html_path.read_text(encoding="utf-8")
        if obsolete_asset_script in staged_html:
            raise RuntimeError(
                f"{alias}: staged {html_name} still loads deleted {obsolete_asset_script}"
            )
        if asset_browser_script not in staged_html:
            raise RuntimeError(
                f"{alias}: staged {html_name} is missing required {asset_browser_script}"
            )
        browser_index = staged_html.index(asset_browser_script)
        for consumer_script in asset_browser_consumers:
            if consumer_script in staged_html and browser_index > staged_html.index(consumer_script):
                raise RuntimeError(
                    f"{alias}: staged {html_name} loads {asset_browser_script} after {consumer_script}"
                )
        for script_source in re.findall(r'<script[^>]+src=["\']([^"\']+)["\']', staged_html):
            if "://" in script_source or script_source.startswith("//"):
                continue
            script_path = root / script_source.split("?", 1)[0].split("#", 1)[0]
            if not script_path.is_file():
                raise RuntimeError(
                    f"{alias}: staged {html_name} references missing local script: {script_source}"
                )

    # Development Editor launches must never silently serve an older copied
    # implementation from ProductStaging.  Verify the exact files that own the
    # Physics authoring contract before publishing the session.  If a future
    # staging change misses one of these surfaces, fail launch instead of
    # presenting an editor that appears current but POSTs to an obsolete API.
    current_contract_files = (
        "Runtime/Engine/World/CIFWorldStore.js",
        "Runtime/Engine/Player/CIFPlayerRPG.js",
        "Authoring/editors/PhysicsEditor.html",
    )
    for relative_name in current_contract_files:
        source_file = source_root / relative_name
        staged_file = root / relative_name
        if not source_file.is_file() or not staged_file.is_file():
            raise RuntimeError(f"{alias}: IFPlayer current-source overlay is incomplete: {relative_name}")
        if source_file.read_bytes() != staged_file.read_bytes():
            raise RuntimeError(f"{alias}: IFPlayer current-source overlay is stale after staging: {relative_name}")
    staged_world = (root / "Runtime/Engine/World/CIFWorldStore.js").read_text(encoding="utf-8")
    if "/host/physics-settings" not in staged_world:
        raise RuntimeError(f"{alias}: staged IFPlayer is missing the current Physics persistence contract")

    _publish_generated_session(root, live_root)
    print(f"[ifplayer] staged editor session project={project} story_source={project_story_source} session={live_root} story={alias}", flush=True)
    print(f"[ifplayer] overlaid current editor source={source_root}", flush=True)
    print(f"[ifplayer-physics] staged current contract endpoint=/host/physics-settings files={len(current_contract_files)}", flush=True)

def _rewrite_live_story_runtime_url(root: Path, story_name: str) -> None:
    """Point the live browser bootstrap at the runtime file just published by Build."""
    bootstrap = root.resolve() / "Runtime" / "Engine" / "Play" / "CIFPlayBootstrap.js"
    if not bootstrap.is_file():
        raise RuntimeError(f"Build reload bootstrap is missing: {bootstrap}")
    text = bootstrap.read_text(encoding="utf-8")
    pattern = re.compile(r"^window\.CINTERFORGE_IF_STORY_URL\s*=.*;$", re.MULTILINE)
    matches = pattern.findall(text)
    if len(matches) != 1:
        raise RuntimeError(
            f"Build reload bootstrap must contain exactly one CINTERFORGE_IF_STORY_URL assignment: "
            f"{bootstrap} found={len(matches)}"
        )
    replacement = "window.CINTERFORGE_IF_STORY_URL = " + json.dumps(f"./Story/{story_name}") + ";"
    bootstrap.write_text(pattern.sub(replacement, text, count=1), encoding="utf-8")


def _runtime_public_asset_base_url() -> str:
    """Resolve the canonical public Cloudflare Assets base for live editor runtime."""
    from cf.ifserver.assets.asset_management import public_asset_base_url
    return public_asset_base_url()


def _serve_built_player_over_http(story_id: str, play_root: Path) -> str:
    """Serve one built Project/Play directory and return its localhost URL.

    Play artifacts use fetch() for their packaged Story and Runtime resources, so
    file:// is not a valid execution origin.  The authoring host owns this small
    loopback server and opens the exact artifact produced by the last Build.
    """
    from functools import partial
    from http.server import SimpleHTTPRequestHandler

    story_key = str(story_id or "").strip().casefold()
    play_root = Path(play_root).resolve()

    class BuiltPlayerHandler(SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            print(f"[ifplayer play] {format % args}", flush=True)

    handler = partial(BuiltPlayerHandler, directory=str(play_root))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)

    with _PLAY_HTTP_SERVERS_LOCK:
        previous = _PLAY_HTTP_SERVERS.pop(story_key, None)
        _PLAY_HTTP_SERVERS[story_key] = server

    if previous is not None:
        try:
            previous.shutdown()
            previous.server_close()
        except Exception:
            pass

    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.25},
        daemon=True,
        name=f"ifplayer-play-{story_key or 'story'}",
    )
    thread.start()

    port = int(server.server_address[1])
    url = f"http://127.0.0.1:{port}/index.html"
    print(f"[ifplayer play] story={story_id} root={play_root} url={url}", flush=True)
    return url


def _published_story_player_url(story_id: str) -> str:
    """Return the deterministic published Player URL without depending on Build modules."""
    story_id = str(story_id or "").strip()
    if not story_id or "/" in story_id or "\\" in story_id or ".." in story_id:
        raise RuntimeError(f"Invalid story id: {story_id!r}")
    assets_base = _runtime_public_asset_base_url().rstrip("/")
    public_base = assets_base[:-7] if assets_base.endswith("/assets") else assets_base
    prefix = os.environ.get("CINTERFORGE_IF_GAME_PUBLISH_PREFIX", "interactive-fiction/games").strip("/")
    return f"{public_base}/{prefix}/{story_id}/ifplayer.html"


def _stage_static_browser_runtime(root: Path, runtime: Path, *, alias: str, title: str, primary_agent: str, verified_replay_override: Path | None = None) -> None:
    """Stage Session/Play so a generic static HTTP server is sufficient."""
    root = root.resolve()
    runtime = runtime.resolve()
    svg = root / "Story"
    svg.mkdir(parents=True, exist_ok=True)

    # Browser-owned Z-machine resources are ordinary files beside the viewer.
    story_name = f"story{runtime.suffix.casefold()}" if runtime.suffix else "story.z8"
    shutil.copyfile(runtime, svg / story_name)
    if story_name != "story.z8":
        # The bootstrap names the exact file below; no fake extension alias needed.
        pass

    from cf.ifserver.maintenance.solution_validation import TARGETS, baseline_program_from_verified_replay, literal_program_from_verified_replay
    # The organized Build product already publishes the authoritative browser
    # program at Story/program.json.  Launch staging must not overwrite that
    # proven program with an empty one merely because the maintainer-only replay
    # proof is not present at Runtime/Session/<story>/verified_replay.jsonl.
    # Prefer an explicit/runtime replay when one exists; otherwise preserve the
    # product program byte-for-byte.  A genuinely new story with neither source
    # gets an empty program and remains launchable for authoring.
    verified_replay = verified_replay_override.resolve() if verified_replay_override is not None else root / "verified_replay.jsonl"
    existing_program = svg / "program.json"
    preserve_existing_program = verified_replay_override is None and not verified_replay.is_file() and existing_program.is_file()
    commands = baseline_program_from_verified_replay(verified_replay) if verified_replay.is_file() else []
    verified_flow = literal_program_from_verified_replay(verified_replay) if verified_replay.is_file() else []
    observations = []
    if verified_replay.is_file() and commands:
        by_index = {}
        for line in verified_replay.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or row.get("baseline_index") is None:
                continue
            index = int(row["baseline_index"])
            if index > 0 and index not in by_index:
                by_index[index] = {
                    "room": row.get("room"), "score": row.get("score"), "moves": row.get("moves"),
                }
        observations = [by_index.get(index, {}) for index in range(1, len(commands) + 1)]
    if preserve_existing_program:
        try:
            existing_payload = json.loads(existing_program.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(f"{alias}: staged browser program is invalid JSON: {existing_program}: {exc}") from exc
        existing_commands = existing_payload.get("verified_flow") or existing_payload.get("commands") or [] if isinstance(existing_payload, dict) else []
        print(f"[ifplayer] Browser Lead program: preserved staged product commands={len(existing_commands)} path={existing_program}", flush=True)
    else:
        existing_program.write_text(
            json.dumps({"ok": True, "commands": commands, "verified_flow": verified_flow, "observations": observations, "random_seed": next((int(t.random_seed) for t in TARGETS if t.alias == alias), 1), "interpreter": "javascript"}, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        print(f"[ifplayer] Browser Lead program: commands={len(commands)} path={existing_program}", flush=True)

    # Single-story resource-only mode resolves story-owned data beside
    # SVG/ifplayer.html. Stage the same static contract Frobozz publishes under
    # SVG/stories/<alias>; otherwise Dracula asks the real legacy standalone server for
    # /SVG/map_shell.json and /SVG/terrain.json and receives 404.
    # Resource-only Test must read the same one persistent WorldData copy used by
    # authoring, Save, Push, and Pull. Story/Data is seed input only.
    from cf.ifserver.data.world_data import editable_dir
    active_world_data = editable_dir(alias)
    if active_world_data is None:
        raise RuntimeError(f"No persistent WorldData directory is bound for {alias!r}")
    map_shell_source = authored_member(active_world_data, "map_shell.json")
    if map_shell_source.is_file():
        shutil.copy2(map_shell_source, svg / "map_shell.json")
    else:
        (svg / "map_shell.json").write_text("{}\n", encoding="utf-8")

    from cf.ifserver.assets.asset_management import terrain_world_payload
    terrain_rows = terrain_world_payload(alias, root.name, title)
    (svg / "terrain.json").write_text(
        json.dumps({"ok": True, "terrain": terrain_rows}, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )

    vocab_source = authored_member(active_world_data, "vocabulary.json")
    vocab_groups = []
    if vocab_source.is_file():
        vocab_data = json.loads(vocab_source.read_text(encoding="utf-8"))
        categories = {
            str(row.get("id", "")): str(row.get("name") or row.get("id") or "Vocabulary")
            for row in vocab_data.get("categories", []) if isinstance(row, dict)
        }
        grouped = {key: [] for key in categories}
        for row in vocab_data.get("records", {}).values():
            if isinstance(row, dict):
                grouped.setdefault(str(row.get("category") or "word"), []).append(str(row.get("name") or ""))
        vocab_groups = [
            {"name": categories.get(key, key.title()), "count": len(items), "items": sorted(x for x in items if x)}
            for key, items in grouped.items()
        ]
    (svg / "vocabulary.json").write_text(
        json.dumps({"ok": True, "groups": vocab_groups}, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    (svg / "learnings.json").write_text(
        json.dumps({"ok": True, "learnings": [], "sources": []}, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )

    # Browser Graph owns live 2D layout. Graphviz WASM is product content: maintainer
    # --update-data places the finished consumer runtime inside the Starter Pack.
    # Launch only copies those already-packaged browser files; it never imports the
    # Graphviz maintenance installer and never discovers a separate Builds product.
    # The organized editor product has already been copied into this runtime
    # session. Consume Graphviz from that product closure; launch must not
    # reach sideways into an obsolete Builds/InteractiveFiction/Runtime tree.
    graphviz_source = (root / "Runtime" / "Libs" / "Graphviz").resolve()
    if not (graphviz_source / "package.json").is_file() or not any(graphviz_source.rglob("*.js")):
        raise FileNotFoundError(
            f"Interactive Fiction Starter Pack is missing packaged Graphviz WASM browser runtime: {graphviz_source}"
        )
    graphviz_dest = svg / "graphviz"
    if graphviz_dest.exists(): shutil.rmtree(graphviz_dest)
    shutil.copytree(graphviz_source, graphviz_dest)

    # Publish the immutable logical graph model beside the viewer. Graphviz WASM
    # lays this model out in-browser; frozen SVG remains only a compatibility/
    # export artifact and is no longer the live Graph source.
    logical_graph_source = root / "canonical_graph.json"
    if logical_graph_source.is_file():
        shutil.copyfile(logical_graph_source, svg / "logical_graph.json")
        from cf.ifserver.data.world_data import normalize_with_authored
        graph_payload = json.loads(logical_graph_source.read_text(encoding="utf-8"))
        world_payload = normalize_with_authored(graph_payload, write_canonical=False) if isinstance(graph_payload, dict) else {}
        (svg / "world_data.json").write_text(
            json.dumps({"ok": True, "world_data": world_payload}, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )

    # The app now uses the same pure-JavaScript Z-machine interpreter that
    # --update-data proves.  Stage its finished ES-module distribution beside
    # the viewer; ordinary users need no Node/npm and no Bocfel WASM.
    zmachine_source = (_editor_source_root() / "Runtime" / "Libs" / "ZMachine" / "dist").resolve()
    if not (zmachine_source / "index.js").is_file():
        raise FileNotFoundError(f"Missing packaged JavaScript Z-machine runtime: {zmachine_source}")
    zmachine_dest = svg / "zmachine"
    if zmachine_dest.exists(): shutil.rmtree(zmachine_dest)
    shutil.copytree(zmachine_source, zmachine_dest)
    # The checked-in Z-machine distribution intentionally omits developer source
    # maps. Do not publish dangling sourceMappingURL comments that browsers turn
    # into noisy 404/source-map errors. Runtime JavaScript itself is unchanged.
    from cf.ifserver.maintenance.install.codeoss_install import _strip_dangling_source_map_references
    _strip_dangling_source_map_references(zmachine_dest)

    # Static graph/editor resources previously virtualized by /ui/ are now
    # physically staged beside the viewer and therefore use relative URLs.
    frozen_svg = Path(os.environ.get("CINTERFORGE_IF_FROZEN_WORLD_SVG", "")).expanduser()
    if frozen_svg.is_file(): shutil.copyfile(frozen_svg, svg / "world_svg.svg")
    unified = Path(os.environ.get("CINTERFORGE_IF_UNIFIED_SCENE", "")).expanduser()
    if not unified.is_file():
        raise FileNotFoundError(f"Missing authoritative runtime unified scene: {unified}")
    shutil.copyfile(unified, svg / "unified_scene.json")
    if not (svg / "unified_scene.json").is_file():
        raise RuntimeError(f"Failed to publish runtime unified scene: {svg}")
    frozen_gltf = Path(os.environ.get("CINTERFORGE_IF_FROZEN_WORLD_GLTF", "")).expanduser()
    if frozen_gltf.is_file(): shutil.copyfile(frozen_gltf, svg / "world_gltf.gltf")

    # Agent portraits are static presentation resources.  Keep the browser
    # contract relative by publishing the authoritative checked-in portraits
    # beside the viewer rather than virtualizing them through /ui/.
    agent_source = (_editor_source_root() / "Media" / "agents").resolve()
    for agent_name in ("player", "agatha", "perot", "holmes", "watson"):
        source = agent_source / f"{agent_name}.png"
        if not source.is_file():
            raise FileNotFoundError(f"Missing authoritative IFPlayer agent portrait: {source}")
        shutil.copyfile(source, svg / f"agent_{agent_name}.png")

    # Authoring editors still use root-relative /rpg/... URLs. The organized
    # product owns Open World Builder under Runtime/Engine/, so publish that already-
    # staged copy at the compatibility URL. Never reach back into Server/engine
    # for presentation content.
    rpg_source = (root / "Runtime" / "Engine").resolve()
    if not (rpg_source / "Play" / "CIFRPGRuntime.js").is_file():
        raise FileNotFoundError(f"Staged IFPlayer product is missing Open World Builder runtime: {rpg_source}")
    rpg_dest = root / "rpg"
    if rpg_dest.exists(): shutil.rmtree(rpg_dest)
    shutil.copytree(rpg_source, rpg_dest, ignore=shutil.ignore_patterns("lib"))
    runtime_libs = (root / "Runtime" / "Libs").resolve()
    if not runtime_libs.is_dir():
        raise FileNotFoundError(f"Staged IFPlayer product is missing Runtime/Libs: {runtime_libs}")
    shutil.copytree(runtime_libs, rpg_dest / "lib")

    # Shared content assets are Cloudflare resources.  Launch staging must not
    # inspect, copy, require, or recreate Builds/Assets.
    # All runtime model/image/sound URLs resolve through the public Assets base.

    # Code - OSS is a packaged third-party Web runtime, not a host endpoint.
    # Clear readiness before validation so a stale marker can never bless an
    # incomplete or template-only workbench from an earlier staging pass.
    (root / "codeoss_ready.json").unlink(missing_ok=True)
    codeoss_available = False
    # Consumers receive the finished Web tree and static IFPlayer publishes it
    # verbatim under /codeoss.
    try:
        from cf.ifserver.maintenance.install.codeoss_install import codeoss_web_root
        codeoss_source = codeoss_web_root().resolve()
        codeoss_target = root / "codeoss"
        if not codeoss_source.is_dir():
            raise FileNotFoundError(
                f"Installed Code-OSS Web runtime is missing: {codeoss_source}. "
                "Install the InteractiveFiction CodeOSS/Web build product before launching the editor."
            )
        if codeoss_source.is_dir():
            workbench = codeoss_source / "out/vs/code/browser/workbench/workbench.html"
            html = workbench.read_text(encoding="utf-8") if workbench.is_file() else ""
            unresolved = ("{{WORKBENCH_NLS_URL}}", "{{WORKBENCH_NLS_FALLBACK_URL}}", "{{")
            if not workbench.is_file() or any(token in html for token in unresolved):
                raise RuntimeError(f"Code-OSS Web runtime is not consumer-ready: {workbench}")
            # A template-free HTML file is not enough: reject the package unless
            # every local stylesheet/script referenced by the workbench exists.
            import re
            missing = []
            pattern = r"(?:src|href)=[\"']([^\"']+)[\"']"
            for attr in re.findall(pattern, html, flags=re.IGNORECASE):
                value = str(attr).strip()
                if not value or value.startswith(("data:", "http:", "https:", "//", "#")):
                    continue
                clean = value.split("?", 1)[0].split("#", 1)[0]
                if clean.startswith("/codeoss/"):
                    candidate = (codeoss_source / clean[len("/codeoss/"):]).resolve()
                else:
                    candidate = (workbench.parent / clean).resolve()
                try: candidate.relative_to(codeoss_source)
                except ValueError: missing.append(value); continue
                if not candidate.is_file(): missing.append(value)
            if missing:
                raise RuntimeError(f"Code-OSS Web runtime has missing workbench resources: {missing[:8]}")
            # Publish only a story-session workbench bootstrap override. Other
            # /codeoss resources fall through to the packaged Web tree.
            if codeoss_target.exists():
                shutil.rmtree(codeoss_target)
            session_workbench = codeoss_target / "out/vs/code/browser/workbench/workbench.html"
            session_workbench.parent.mkdir(parents=True, exist_ok=True)
            # The Code-OSS customization is one current-source implementation, not a
            # second inline copy.  Stage that exact script beside the session workbench
            # so the browser executes the same code we syntax-test and ship.
            workbench_ui_source = _editor_source_root() / "Authoring" / "codeoss_extension" / "workbench_ui.js"
            if not workbench_ui_source.is_file():
                raise FileNotFoundError(f"Missing CinterForge Code UI source: {workbench_ui_source}")
            workbench_ui_target = codeoss_target / "cinterforge" / "workbench_ui.js"
            workbench_ui_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(workbench_ui_source, workbench_ui_target)
            # The CinterForge-owned extension is first-party session code, just like
            # workbench_ui.js. Overlay the current source on every launch so fixes to
            # Terminal/Z-Machine behavior do not require rebuilding the packaged
            # third-party Code-OSS distribution with --update-data.
            extension_source = _editor_source_root() / "Authoring" / "codeoss_extension"
            extension_target = codeoss_target / "extensions" / "cinterforge-if"
            if not (extension_source / "package.json").is_file() or not (extension_source / "extension.js").is_file():
                raise FileNotFoundError(f"Missing CinterForge Code extension source: {extension_source}")
            # Stage the maintained extension scripts without generating artifacts.
            # The extension worker loads them through extension.js on activation.
            shutil.copytree(
                extension_source,
                extension_target,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", "extension.bundle.js"),
            )
            # Compile the readable extension sources into one worker entry point.
            # Web extension hosts cannot load extra CommonJS files or reliably
            # fetch/evaluate them from their own extension filesystem.
            from ..maintenance.extension_bundle import build_extension_bundle
            build_extension_bundle(extension_target)

            # The installed Code-OSS Web product includes the CinterForge patch to
            # its built-in extension scanner. That scanner reads the DOM manifest
            # without invoking the extension gallery. Do not populate
            # additionalBuiltinExtensions: that invokes gallery-backed extension
            # discovery, which fails in this offline, gallery-free workbench.
            import html as html_module

            static_builtin_pattern = re.compile(
                r"(<meta\s+id=\"vscode-workbench-builtin-extensions\"\s+"
                r"data-settings=\")([^\"]*)(\"\s*/?>)",
                re.IGNORECASE,
            )
            matches = list(static_builtin_pattern.finditer(html))
            if len(matches) != 1:
                raise RuntimeError("Code-OSS must declare exactly one built-in extension manifest")
            builtin_manifest = json.loads(html_module.unescape(matches[0].group(2)))
            if not isinstance(builtin_manifest, list):
                raise RuntimeError("Code-OSS built-in extension manifest must be an array")
            extension_entries = [
                entry for entry in builtin_manifest
                if isinstance(entry, dict) and entry.get("extensionPath") == "cinterforge-if"
            ]
            if len(extension_entries) != 1:
                raise RuntimeError("Code-OSS built-in manifest must contain exactly one cinterforge-if extension")
            source_manifest = json.loads((extension_target / "package.json").read_text(encoding="utf-8"))
            extension_entries[0]["packageJSON"] = source_manifest
            escaped_manifest = html_module.escape(
                json.dumps(builtin_manifest, separators=(",", ":")), quote=True
            )
            html = html[:matches[0].start(2)] + escaped_manifest + html[matches[0].end(2):]

            # Preserve the static manifest. It is consumed by the patched
            # built-in scanner in both HTTP and file:// sessions.
            if html.count("c.additionalBuiltinExtensions=[];") != 1:
                raise RuntimeError("Code-OSS offline extension bootstrap changed")

            # The installed Code-OSS distribution may predate the folderUri
            # setting in codeoss_install.py.  Session staging is authoritative:
            # mounting cinterforge:/ must not require rebuilding the workbench.
            # The bootstrap script runs before workbench.js reads its config.
            workspace_bootstrap = "c.additionalBuiltinExtensions=[];"
            html = html.replace(
                workspace_bootstrap,
                "c.folderUri='cinterforge:/';" + workspace_bootstrap,
                1,
            )
            if html.count("c.folderUri='cinterforge:/';") != 1:
                raise RuntimeError("Code-OSS workspace root was not mounted")
            print("[ifplayer code] workspace root mounted uri=cinterforge:/", flush=True)
            print(
                "[ifplayer code] static built-in extension manifest staged "
                "name=cinterforge-if activation=onStartupFinished",
                flush=True,
            )

            panel_override = r'''<style id="cinterforge-panel-contract">
#cinterforge-terminal-tabs{display:inline-flex;align-items:stretch;height:35px;vertical-align:top}
#cinterforge-terminal-tabs button{appearance:none;border:0;border-bottom:1px solid transparent;background:transparent;color:var(--vscode-panelTitle-inactiveForeground);padding:0 10px;cursor:pointer;font:inherit;text-transform:uppercase;white-space:nowrap}
#cinterforge-terminal-tabs button.active{border-bottom-color:var(--vscode-panelTitle-activeBorder);color:var(--vscode-panelTitle-activeForeground)}
#cinterforge-terminal-tabs button.add{font-size:18px;text-transform:none}
body.cinterforge-terminal-tabs-ready .part.panel .terminal-tabs,
body.cinterforge-terminal-tabs-ready .part.panel .terminal-tabs-container,
body.cinterforge-terminal-tabs-ready .part.panel .tabs-container[role="tablist"]{display:none!important}
body.cinterforge-terminal-tabs-ready .part.panel .terminal-toolbar .monaco-dropdown-with-primary{display:none!important}
body.cinterforge-terminal-tabs-ready .part.panel .cinterforge-stock-terminal-parent{display:none!important}
body.cinterforge-terminal-tabs-ready .part.panel .terminal-outer-container{grid-template-columns:1fr!important}
body.cinterforge-terminal-tabs-ready .part.panel .tabs-list-container{display:none!important}
.cinterforge-file-hidden{display:none!important}
#cinterforge-activity-menu{display:flex;align-items:center;justify-content:center;width:48px;height:48px;padding:7px;border:0;background:transparent;cursor:pointer;flex:0 0 auto;}
#cinterforge-activity-menu:hover,#cinterforge-activity-menu[aria-expanded="true"]{background:var(--vscode-toolbar-hoverBackground,rgba(127,127,127,.18));}
#cinterforge-activity-menu img{display:block;width:34px;height:34px;object-fit:contain;}
#cinterforge-file-menu{position:fixed;z-index:1000000;min-width:220px;padding:4px 0;background:var(--vscode-menu-background,#1f1f1f);color:var(--vscode-menu-foreground,#f0f0f0);border:1px solid var(--vscode-menu-border,#454545);box-shadow:0 2px 8px var(--vscode-widget-shadow,rgba(0,0,0,.36));font:13px var(--vscode-font-family,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif);}
#cinterforge-file-menu .cinterforge-file-menu-item{display:block;width:100%;box-sizing:border-box;border:0;background:transparent;color:inherit;text-align:left;padding:5px 22px;white-space:nowrap;font:inherit;cursor:default;}
#cinterforge-file-menu .cinterforge-file-menu-item:hover,#cinterforge-file-menu .cinterforge-file-menu-item:focus{outline:none;background:var(--vscode-menu-selectionBackground,#04395e);color:var(--vscode-menu-selectionForeground,#fff);}
#cinterforge-file-menu .cinterforge-file-menu-item.group-start{border-top:1px solid var(--vscode-menu-separatorBackground,#454545);margin-top:4px;padding-top:8px;}
</style>'''

            if "</head>" not in html:
                raise RuntimeError(f"Code-OSS workbench has no panel override injection point: {workbench}")

            # The installed static workbench already includes this customization.
            # Adding another script tag here runs the entire workbench controller
            # twice, creating competing event listeners and initialization flows.
            # Replace its URL with the session-owned current source instead.
            ui_script_pattern = re.compile(
                r'(<script\b(?=[^>]*\bid=["\']cinterforge-workbench-ui["\'])'
                r'[^>]*\bsrc=["\'])([^"\']+)(["\'][^>]*></script>)',
                re.IGNORECASE,
            )
            if len(ui_script_pattern.findall(html)) != 1:
                raise RuntimeError("Code-OSS workbench must contain exactly one customization script")
            html = ui_script_pattern.sub(
                lambda match: match.group(1) + "/codeoss/cinterforge/workbench_ui.js" + match.group(3),
                html,
                count=1,
            )
            session_workbench.write_text(html.replace("</head>", panel_override + "</head>", 1), encoding="utf-8")
            codeoss_available = True
    except Exception as exc:
        print(f"[ifplayer] Code-OSS static staging unavailable: {exc}", flush=True)
    # Assets is a read-only browser in resource-only mode. Snapshot the existing
    # filesystem-authoritative library/assignment metadata while staging; live
    # browser code reads these JSON products and performs no Python HTTP calls.
    try:
        from cf.ifserver.assets.asset_management import list_saved
        saved_payload = {"ok": True, **list_saved()}
    except Exception as exc:
        saved_payload = {"ok": False, "error": str(exc), "groups": {}}

    try:
        from cf.ifserver.data.world_data import available_assignment_datasets
        assignment_payload = {"ok": True, "games": available_assignment_datasets()}
    except Exception as exc:
        assignment_payload = {"ok": False, "error": str(exc), "games": []}
    (svg / "saved_library.json").write_text(json.dumps(saved_payload, ensure_ascii=False, separators=(",", ":"))+"\n", encoding="utf-8")
    (svg / "assignment_library.json").write_text(json.dumps(assignment_payload, ensure_ascii=False, separators=(",", ":"))+"\n", encoding="utf-8")

    bootstrap = root / "Runtime" / "Engine" / "Play" / "CIFPlayBootstrap.js"
    # Bootstrap identity is written from launch inputs, never inherited from a
    # previous Python traversal/control publication. This removes the stale-port
    # and wrong-story state that repeatedly resurrected legacy Session behavior.
    bootstrap.write_text(
        "window.CINTERFORGE_IF_MODE = 'single';\n"
        "window.CINTERFORGE_IF_CONTROL_PORTS = null;\n"
        + "window.CINTERFORGE_IF_ACTIVE_GAME = " + json.dumps(alias) + ";\n"
        + "window.CINTERFORGE_IF_CINTER_GAME = " + json.dumps(alias) + ";\n"
        + "window.CINTERFORGE_IF_STORIES = " + json.dumps({alias:{"title":title}}) + ";\n"
        + "window.CINTERFORGE_IF_PRIMARY_AGENTS = " + json.dumps({alias:primary_agent}) + ";\n"
        + "window.CINTERFORGE_IF_CONTROL_PORT = 0;\n"
        + "window.CINTERFORGE_IF_RESOURCE_ONLY = true;\n"
        + "window.CINTERFORGE_IF_HOST_BASE = window.location.origin;\n"
        + "window.CINTERFORGE_IF_AUTHORING_BASE = window.location.origin;\n"
        + "window.CINTERFORGE_IF_ASSETS_PUBLIC_BASE_URL = " + json.dumps(_runtime_public_asset_base_url()) + ";\n"
        + "window.CINTERFORGE_IF_STORY_URL = " + json.dumps(f"./Story/{story_name}") + ";\n"
        + "window.CINTERFORGE_IF_PROGRAM_URL = './Story/program.json';\n"
        + "window.CINTERFORGE_IF_ZMACHINE_BASE_URL = './Runtime/Libs/ZMachine/dist/';\n"
        + f"window.CINTERFORGE_IF_CODEOSS_AVAILABLE = {str(bool(codeoss_available)).lower()};\n", encoding="utf-8")



def _create_inform_story_project(repo: Path, project_name: str) -> dict[str, str]:
    """Create one authoritative CinterForge project under Story/<STORY-id>."""
    title = re.sub(r"\s+", " ", str(project_name or "").strip())
    if not title:
        raise ValueError("Project name is required")
    folder_name = re.sub(r"[^A-Za-z0-9._-]+", "-", title.replace(" ", "-")).strip("-.")
    folder_name = re.sub(r"-+", "-", folder_name)
    if not folder_name:
        raise ValueError("Project name must contain at least one letter or number")
    story_id = f"STORY-{folder_name}"
    from cf.ifserver.data.project_paths import story_root as projects_story_root
    projects_root = projects_story_root().resolve()
    project_root = projects_root / story_id
    source_root = project_root / "Source"
    if project_root.exists():
        raise FileExistsError(f"Story project already exists: {project_root}")
    inform_name = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-") or "story"
    for child in ("Data", "Story"):
        (project_root / child).mkdir(parents=True, exist_ok=True)
    inform_project = source_root / f"{inform_name}.inform"
    story_file = inform_project / "Source" / "story.ni"
    story_file.parent.mkdir(parents=True, exist_ok=False)
    story_file.write_text(f'"{title}" by CinterForge\n', encoding="utf-8")
    return {
        "title": title,
        "story_id": story_id,
        "project_root": str(project_root),
        "inform_project": str(inform_project),
        "story_file": str(story_file),
    }


def _refresh_code_project_assets_view(repo: Path, alias: str, assets_view: Path) -> dict[str, int]:
    """Expose only local authoring inputs in Code; Cloudflare stays virtual/R2-backed."""
    repo = Path(repo).resolve(); assets_view = Path(assets_view).resolve()
    from cf.ifserver.assets.asset_management import assets_root
    testing_grounds = (assets_root() / "TestingGrounds").resolve()
    testing_grounds.mkdir(parents=True, exist_ok=True)
    if assets_view.exists() or assets_view.is_symlink():
        if assets_view.is_symlink() or assets_view.is_file(): assets_view.unlink()
        else: shutil.rmtree(assets_view)
    assets_view.mkdir(parents=True, exist_ok=True)
    (assets_view / "TestingGrounds").symlink_to(testing_grounds, target_is_directory=True)
    print(f"[ifplayer code] Assets view refreshed alias={alias} cloudflare=virtual-r2 testinggrounds=writable", flush=True)
    return {"references": 0, "linked": 1, "missing": 0}


def _prepare_code_story_workspace(publication_root: Path, runtime: Path, *, alias: str) -> Path:
    """Build a virtual Code workspace facade for the active story.

    The facade contains links only; authoritative files stay where CinterForge
    already owns them.  This gives Code a stable story-centric namespace without
    duplicating source/assets/generated data or exposing the whole host filesystem.
    """
    # Never place the Code facade inside publication_root.  For a single-story
    # launch publication_root is itself Data/Runtime's authoritative target, so
    # linking Data/Runtime back to it would make the workspace contain itself
    # recursively (.cinterforge-code-workspace/Data/Runtime/...).
    legacy_workspace = publication_root / ".cinterforge-code-workspace"
    if legacy_workspace.exists() or legacy_workspace.is_symlink():
        if legacy_workspace.is_dir() and not legacy_workspace.is_symlink():
            shutil.rmtree(legacy_workspace)
        else:
            legacy_workspace.unlink()

    # Older builds placed these facades in a hidden Runtime sibling.  They are
    # generated workspace views, not application state, so remove the obsolete
    # hidden tree; the replacement workspace now lives inside the active Project.
    legacy_workspace_root = publication_root.parent / ".cinterforge-code-workspaces"
    if legacy_workspace_root.exists() or legacy_workspace_root.is_symlink():
        if legacy_workspace_root.is_dir() and not legacy_workspace_root.is_symlink():
            shutil.rmtree(legacy_workspace_root)
        else:
            legacy_workspace_root.unlink()

    # Resolve Project identity before constructing the workspace path.  Keep this
    # import ahead of the first project_root() call: importing project_root later
    # in this function makes it a Python local for the entire function body.
    from cf.ifserver.data.project_paths import project_root, project_root_for_story_id

    workspace = (project_root(alias) / "Runtime" / "CodeWorkspace").resolve()
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True)

    runtime = Path(runtime).expanduser().resolve()
    repo = _repo_root()
    from cf.ifserver.data.story_registry import BY_ALIAS
    spec = BY_ALIAS.get(str(alias or "").casefold())
    registered_source_archive = (repo / spec.maintainer_source_archive).resolve() if spec is not None and spec.maintainer_source_archive else None
    registered_product_root = ((_interactive_fiction_root(repo) / "Intermediates" / "ProductStaging" /
                                "Interactive Fiction Starter Pack" / "Products" / spec.story_id).resolve() if spec is not None else None)
    try:
        publication_root.relative_to(repo)
        repo_owned_publication = True
    except ValueError:
        repo_owned_publication = False
    # Project identity belongs to the selected story, never to the publication
    # directory.  A staged publication normally ends in Runtime/Session, so using
    # publication_root.name here turns "Session" into a bogus story id.  Resolve
    # the authoritative Project from the launch alias and keep the registered
    # story id only as the preferred fast path.
    if spec is not None:
        checked_in_story_id = spec.story_id
        checked_in_project = project_root_for_story_id(checked_in_story_id).resolve()
    else:
        checked_in_project = project_root(alias).resolve()
        checked_in_story_id = checked_in_project.name
    if repo_owned_publication and checked_in_project.is_dir():
        if spec is not None and spec.maintainer_source_file and registered_source_archive is not None:
            source_file = (registered_source_archive / spec.maintainer_source_file).resolve()
            if not source_file.is_file():
                raise FileNotFoundError(f"Registered story source is missing: {source_file}")
        story_id = checked_in_story_id
        # The checked-in Project/Source directory is authoritative.  If source was
        # acquired into Builds, materialize a real copy into Project/Source so it
        # can be committed to Git.  Never expose acquired source through a symlink.
        from cf.ifserver.data.project_catalog import (
            EDITOR_SOURCE_SUFFIXES,
            editor_source_roots,
        )
        checked_in_source = checked_in_project / "Source"

        def has_editor_source(root: Path) -> bool:
            return root.is_dir() and any(
                candidate.is_file()
                and candidate.suffix.casefold() in EDITOR_SOURCE_SUFFIXES
                for candidate in root.rglob("*")
            )
        if not has_editor_source(checked_in_source):
            generated_root = next(
                (root for root in editor_source_roots(checked_in_project, checked_in_project.parents[1])
                 if root.resolve() != checked_in_source.resolve() and has_editor_source(root)),
                None,
            )
            if generated_root is None:
                raise FileNotFoundError(f"Editor source is missing for {story_id}")
            if checked_in_source.exists():
                if checked_in_source.is_symlink():
                    checked_in_source.unlink()
                elif any(checked_in_source.iterdir()):
                    raise RuntimeError(
                        f"Refusing to replace non-empty checked-in Source without editable source: {checked_in_source}"
                    )
                else:
                    checked_in_source.rmdir()
            shutil.copytree(generated_root, checked_in_source, symlinks=False)
            if any(path.is_symlink() for path in checked_in_source.rglob("*")):
                raise RuntimeError(f"Materialized checked-in Source contains a symlink: {checked_in_source}")
            print(
                f"[ifplayer] Materialized acquired source into checked-in Project: "
                f"{generated_root} -> {checked_in_source}",
                flush=True,
            )
        source_root = checked_in_source
        story_input = checked_in_project
        story_output = registered_product_root if registered_product_root is not None and registered_product_root.is_dir() else runtime.parent
        graph_data = project_semantic_root(checked_in_project)
        runtime_data = project_semantic_root(checked_in_project)
    else:
        # Registry-less test/legacy fixtures retain their data-derived topology.
        story_output = runtime.parent
        stories_root = story_output.parent
        payload_root = stories_root.parent if stories_root.name == "Stories" else story_output.parent
        story_id = story_output.name
        story_input = payload_root / "Sources" / story_id
        graph_data = payload_root / "Graphs" / story_id
        runtime_data = payload_root / "Runtime" / story_id

    def link_dir(destination: Path, source: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            destination.symlink_to(source, target_is_directory=True)
        else:
            destination.mkdir(parents=True, exist_ok=True)

    # Code presents the active story as a project, not as the IFPlayer source
    # tree. Project is authoritative user input; Output is the clean distributable
    # story pack; Assets is the central synchronized asset library; Intermediates
    # exposes generated working state. Cinter is present only in an internal checkout.
    is_frobozz = publication_root.name.casefold() == "frobozz"
    if is_frobozz:
        # Frobozz is a metaproject: /Project/Source is its own additive Inform
        # authoring layer, while the manifest-selected pre-built worlds remain
        # available as child projects for inspection/composition.
        frobozz_source = project_root_for_story_id("STORY-Frobozz").resolve() / "Source"
        if not frobozz_source.is_dir():
            raise FileNotFoundError(f"Frobozz metaproject source is missing: {frobozz_source}")
        link_dir(workspace / "Project" / "Source", frobozz_source)
        # Each constituent world gets a project/output child while the top-level
        # contract stays identical.
        # The metaproject manifest, not registry flags, is authoritative for
        # which pre-built worlds are composed into Frobozz.
        for story_spec in constituent_specs():
            if repo_owned_publication:
                # Frobozz is a four-title authoring workspace.  Unlike local Inform
                # stories, the classic titles do not necessarily declare a
                # maintainer_source_file in the registry; their authoritative
                # project is the complete per-title source directory.  Always
                # expose that directory so Project/{cca,zork1,zork2,zork3} exists.
                source_project = project_root_for_story_id(story_spec.story_id).resolve()
                if not source_project.is_dir():
                    raise FileNotFoundError(
                        f"Frobozz project source directory is missing for {story_spec.alias}: {source_project}"
                    )
                link_dir(workspace / "Project" / story_spec.alias, source_project)
                pack = project_game_root(project_root_for_story_id(story_spec.story_id))
            else:
                link_dir(workspace / "Project" / story_spec.alias, payload_root / "Sources" / story_spec.story_id)
                pack = payload_root / "Stories" / story_spec.story_id
            link_dir(workspace / "Output" / story_spec.alias, pack)
    else:
        link_dir(workspace / "Project", story_input)
        if repo_owned_publication and spec is not None:
            pack_output = project_game_root(project_root_for_story_id(spec.story_id))
        else:
            pack_output = story_output
        link_dir(workspace / "Output", pack_output)

    if repo_owned_publication:
        from cf.ifserver.assets.asset_management import assets_root
        from cf.ifserver.data.project_paths import interactive_fiction_root

        central_assets = assets_root()
        intermediates = interactive_fiction_root() / "Intermediates"
    else:
        central_assets = story_output / "Story" / "Assets"
        intermediates = story_output.parent / "Intermediates"

    # Project > Assets deliberately exposes two different authorities:
    #   Cloudflare/      read-only view of the complete shared Assets hierarchy
    #   TestingGrounds/  writable local authoring source published by Build
    # Do not collapse these into asset_references.json: artists need to edit the
    # master testing_grounds.gltf locally, Save, Build, then enter Test and see it.
    assets_view = workspace / "Assets"
    if assets_view.exists():
        shutil.rmtree(assets_view)
    assets_view.mkdir(parents=True, exist_ok=True)
    if repo_owned_publication:
        _refresh_code_project_assets_view(repo, alias, assets_view)
        os.environ["CINTERFORGE_IF_CODE_ASSETS_VIEW"] = str(assets_view.resolve())
    else:
        testing_grounds = central_assets / "TestingGrounds"
        if testing_grounds.is_dir():
            link_dir(assets_view / "TestingGrounds", testing_grounds)
    link_dir(workspace / "Intermediates", intermediates)

    # Asset assignments persist portable Cloudflare identities in WorldData.
    # There is no writable per-story asset mirror in normal authoring/runtime.
    os.environ.pop("CINTERFORGE_IF_STORY_ASSETS_DIR", None)
    os.environ["CINTERFORGE_IF_STORY_ALIAS"] = str(alias)

    # Cinter is an internal-only convenience. It is absent when this is not a
    # CinterForge source checkout. Explorer ordering is handled by CodeBridge.
    if (repo / "CinterForgeServer").is_dir() and (repo / ".git").exists():
        (workspace / "Cinter").symlink_to(repo, target_is_directory=True)

    return workspace


def _start_browser_resource_server(root: Path, runtime: Path, *, alias: str, title: str, primary_agent: str, stage_runtime: bool = True, code_workspace_alias: str | None = None, prepare_code_workspace: bool = True, embedded: bool = False) -> ThreadingHTTPServer:
    """Serve IFPlayer with Python's generic static-file handler only."""
    root = root.resolve()
    if stage_runtime:
        _stage_static_browser_runtime(root, runtime, alias=alias, title=title, primary_agent=primary_agent)

    from functools import partial
    from http.server import SimpleHTTPRequestHandler
    from cf.ifserver.engine.code_bridge import CodeBridge
    # Bind/reclaim the fixed origin before doing expensive workspace/asset
    # reconciliation.  A port conflict must not trigger a full assignment scan.
    code_bridge = None

    class QuietStaticHandler(SimpleHTTPRequestHandler):
        def handle(self) -> None:
            # Browsers routinely cancel superseded fetches while Test/Map assets are
            # loading. On Windows that surfaces as WinError 10053/10054 from any
            # response-body write. Treat client disconnects uniformly at the request
            # boundary instead of adding endpoint-specific try/except blocks.
            try:
                super().handle()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return

        def translate_path(self, path: str) -> str:
            # Catalog thumbnails/Game files are source-project publications, not
            # aliases for the active runtime root. Keep the path bounded to Story/.
            from urllib.parse import unquote, urlsplit
            request_path=unquote(urlsplit(path).path)
            if request_path.startswith('/Projects/'):
                rel=Path(request_path[len('/Projects/'):])
                from cf.ifserver.data.project_paths import story_root as projects_story_root
                story_root=projects_story_root().resolve()
                candidate=(story_root/rel).resolve()
                try: candidate.relative_to(story_root)
                except ValueError: candidate=story_root/'.cinterforge-http-404'
                if candidate.is_file(): return str(candidate)
            if request_path in {'/Story/projects.js','/Story/projects.json'}:
                from cf.ifserver.data.project_paths import story_root as projects_story_root
                story_root=projects_story_root().resolve()
                candidate=(story_root/Path(request_path).name).resolve()
                if candidate.is_file(): return str(candidate)
            # One resolver owns standalone and CinterForge-embedded IFPlayer.
            from cf.ifserver.engine.http_paths import resolve_ifplayer_http_path
            resolved = resolve_ifplayer_http_path(path, root)
            return str(resolved) if resolved is not None else str(root / ".cinterforge-http-404")

        # Static resources are the runtime.  The one POST below is deliberately
        # authoring-only: it restores launch asset reconciliation without
        # reintroducing Python gameplay/session/traversal authority.
        def log_message(self, _format: str, *_args) -> None:
            return
        def end_headers(self) -> None:
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS, POST")
            # Code-OSS owns a browser extension-host iframe and worker. Do not
            # impose a COOP browsing-context boundary on the entire IFPlayer
            # origin; the authoring host does not require cross-origin isolation.
            # IFPlayer deliberately consumes persistent managed assets directly from
            # the Cloudflare asset origin.  COEP=require-corp makes Safari reject
            # those cross-origin GLB/image responses before Babylon can consume
            # them unless every object also carries an explicit CORP header.
            # IFPlayer does not require browser cross-origin isolation, so do not
            # opt the editor into COEP.  CORS remains enabled above for the local
            # authoring API; managed asset retrieval stays direct Cloudflare.
            super().end_headers()
        def do_OPTIONS(self) -> None:
            self.send_response(204); self.end_headers()
        def do_GET(self) -> None:
            from urllib.parse import unquote, urlsplit
            request_path = urlsplit(self.path).path

            if request_path == "/play":
                # Play stays on the authoring host's stable loopback origin.  The
                # backend resolves the currently loaded project and redirects the
                # browser to that project's exact Build-owned Play closure.
                current_alias = str(getattr(self.server, "ifplayer_project_alias", alias) or alias).strip()
                catalog = _launch_catalog(_repo_root())
                story = catalog.get(current_alias)
                if story is None:
                    story = next(
                        (item for item in catalog.values() if item.alias.casefold() == current_alias.casefold()),
                        None,
                    )
                if story is None:
                    self.send_error(404, f"Unknown IF project: {current_alias}")
                    return
                pack_entry = project_game_root(project_root_for_story_id(story.story_id)) / "index.html"
                if not pack_entry.is_file():
                    self.send_error(404, f"Build the story before Play: {story.story_id}")
                    return
                # The authoring server already publishes the selected project's complete
                # Runtime/Session at the origin root.  Redirect Play to that publication
                # root, not to Project/Play: the latter is a standalone closure whose
                # relative Runtime/Story URLs would resolve beneath /Projects/.../Play
                # when mounted on this server.  Keeping the redirect at the publication
                # root gives the Player the same Runtime, Story, ui, and API paths as the
                # editor while catalog=skip enters the currently selected story directly.
                target = "/ifplayer.html?catalog=skip&autoplay=1"
                self.send_response(302)
                self.send_header("Location", target)
                self.send_header("Content-Length", "0")
                self.end_headers()
                print(f"[ifplayer play] redirect story={story.story_id} target={target}", flush=True)
                return

            if request_path.startswith("/Projects/"):
                from urllib.parse import unquote
                rel = Path(unquote(request_path[len("/Projects/"):]))
                from cf.ifserver.data.project_paths import story_root as projects_story_root
                story_root = projects_story_root().resolve()
                candidate = (story_root / rel).resolve()
                try:
                    candidate.relative_to(story_root)
                except ValueError:
                    candidate = story_root / ".cinterforge-http-404"
                if candidate.is_file():
                    import mimetypes
                    encoded = candidate.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", mimetypes.guess_type(candidate.name)[0] or "application/octet-stream")
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers(); self.wfile.write(encoded); return

            if request_path == "/blockbench/cinterforge/api/stats/plugins":
                encoded = b"{}"
                self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return

            if request_path == "/runtime-identity":
                encoded = json.dumps({"ok": True, "service": "cinterforge-ifplayer", "pid": os.getpid(), "code_signature": STARTUP_CODE_SIGNATURE}, separators=(",", ":")).encode("utf-8")
                self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return

            if request_path == "/host/world-data":
                from urllib.parse import parse_qs
                try:
                    params=parse_qs(urlsplit(self.path).query)
                    game=str((params.get("game") or [""])[0] or "").strip()
                    if not game:
                        raise RuntimeError("world data load requires a game alias")
                    from cf.ifserver.data.world_data import WORLD_KINDS, editable_dir, load_dataset
                    world_data={}
                    for kind in WORLD_KINDS:
                        dataset=load_dataset(game,kind)
                        if dataset is not None:
                            world_data[kind]=dataset
                    world_root=editable_dir(game)
                    if world_root is not None:
                        for auxiliary_name in ("map", "map_shell"):
                            auxiliary_path=authored_member(world_root, f"{auxiliary_name}.json")
                            if auxiliary_path.is_file():
                                auxiliary=json.loads(auxiliary_path.read_text(encoding="utf-8"))
                                if isinstance(auxiliary,dict):
                                    world_data[auxiliary_name]=auxiliary
                    payload={"ok":True,"story_alias":game,"world_data":world_data}
                    status=200
                    print(f"[ifplayer] authoring world data loaded alias={game} files={len(world_data)}",flush=True)
                except Exception as exc:
                    payload={"ok":False,"error":str(exc)}
                    status=500
                    print(f"[ifplayer] authoring world data load failed error={exc!r}",flush=True)
                encoded=json.dumps(payload,ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Content-Type","application/json; charset=utf-8")
                self.send_header("Content-Length",str(len(encoded))); self.end_headers()
                try: self.wfile.write(encoded)
                except (BrokenPipeError,ConnectionResetError): pass
                return

            if request_path == "/Runtime/projects.js" and not (root / "Runtime" / "projects.js").is_file():
                # The catalog serves checked-in source directly, without staging
                # a Project. Supply its browser manifest dynamically rather than
                # writing generated files into the maintained source tree.
                from cf.ifserver.data.project_catalog import generate_projects_manifest
                manifest = generate_projects_manifest(publish=False, include_files=False)
                body = ("window.CINTERFORGE_IF_PROJECTS = " + json.dumps(manifest, ensure_ascii=False) + ";\n").encode("utf-8")
                self.send_response(200)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if request_path == "/host/projects":
                from urllib.parse import parse_qs
                from cf.ifserver.data.project_catalog import generate_projects_manifest
                query = parse_qs(urlsplit(self.path).query)
                catalog_mode = str((query.get("mode") or ["editor"])[0] or "editor").casefold()
                payload=generate_projects_manifest(mode=catalog_mode, publish=False, include_files=False)
                encoded=json.dumps(payload,ensure_ascii=False).encode("utf-8")
                self.send_response(200); self.send_header("Cache-Control","no-store"); self.send_header("Content-Type","application/json; charset=utf-8")
                self.send_header("Content-Length",str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return

            if request_path == "/host/physics-settings":
                from urllib.parse import parse_qs
                try:
                    params = parse_qs(urlsplit(self.path).query)
                    game = str((params.get("game") or [alias])[0] or alias).strip()
                    from cf.ifserver.data.world_data import load_dataset
                    physics = load_dataset(game, "physics") or {}
                    settings = physics.get("settings") if isinstance(physics.get("settings"), dict) else {}
                    payload = {"ok": True, "story_alias": game, "settings": settings}
                    status = 200
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}; status = 500
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return

            if request_path == "/host/story-list":
                catalog = _launch_catalog(_repo_root())
                items = [{"alias": item.alias, "title": item.title, "story_id": item.story_id} for item in sorted(catalog.values(), key=lambda value: value.title.casefold())]
                current_project = str(getattr(self.server, "ifplayer_project_alias", alias) or alias)
                encoded = json.dumps({"ok": True, "current": current_project, "stories": items}, ensure_ascii=False).encode("utf-8")
                self.send_response(200); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return

            if request_path == "/host/theme":
                encoded = json.dumps({"ok": True, "dark": bool(getattr(self.server, "ifplayer_dark_theme", False))}, ensure_ascii=False).encode("utf-8")
                self.send_response(200); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if request_path == "/host/runtime-reload-state":
                encoded = json.dumps({
                    "ok": True,
                    "requested": int(getattr(self.server, "runtime_reload_requested", 0)),
                    "acknowledged": int(getattr(self.server, "runtime_reload_acknowledged", 0)),
                    "state": str(getattr(self.server, "runtime_reload_state", "idle")),
                    "error": str(getattr(self.server, "runtime_reload_error", "")),
                    "story_url": str(getattr(self.server, "runtime_reload_story_url", "")),
                }, ensure_ascii=False).encode("utf-8")
                self.send_response(200); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if request_path == "/host/player-session":
                from urllib.parse import parse_qs
                import time as _time
                params=parse_qs(urlsplit(self.path).query)
                try: after=max(0,int((params.get('after') or ['0'])[0] or 0))
                except (TypeError,ValueError): after=0
                try: wait_seconds=max(0.0,min(25.0,float((params.get('wait') or ['0'])[0] or 0)))
                except (TypeError,ValueError): wait_seconds=0.0
                deadline=_time.monotonic()+wait_seconds
                while wait_seconds>0 and int(getattr(self.server, "player_session_revision", 0))<=after and _time.monotonic()<deadline:
                    _time.sleep(min(0.1,max(0.0,deadline-_time.monotonic())))
                snapshot = dict(getattr(self.server, "player_session_snapshot", {}) or {})
                encoded = json.dumps({"ok": True, "revision": int(getattr(self.server, "player_session_revision", 0)), "player_session": snapshot}, ensure_ascii=False).encode("utf-8")
                self.send_response(200); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if request_path == "/host/spatial-map":
                # This is deliberately the read side of /host/spatial-save. Both
                # operations resolve the exact same configured Authoring WorldData
                # file so a Room-panel Save is necessarily what the next Load reads.
                try:
                    editable_text = str(os.environ.get("CINTERFORGE_IF_FROBOZZ_MAP_JSON") or "").strip()
                    if not editable_text:
                        raise RuntimeError("Frobozz canonical WorldData map is not configured")
                    editable_path = Path(editable_text).expanduser().resolve()
                    if not editable_path.is_file():
                        raise RuntimeError(f"Spatial map does not exist: {editable_path}")
                    encoded = editable_path.read_bytes()
                    # Parse before serving so malformed saved state fails loudly here.
                    document = json.loads(encoded.decode("utf-8"))
                    room_count = len(document.get("rooms") or {}) if isinstance(document, dict) else 0
                    group_count = len(document.get("groups") or {}) if isinstance(document, dict) else 0
                    print(
                        f"[ifplayer] authoring spatial map loaded path={editable_path} "
                        f"rooms={room_count} groups={group_count}",
                        flush=True,
                    )
                    self.send_response(200)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("X-CinterForge-Spatial-Source", str(editable_path))
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers()
                    self.wfile.write(encoded)
                except Exception as exc:
                    encoded = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8")
                    print(f"[ifplayer] authoring spatial map load failed error={exc!r}", flush=True)
                    self.send_response(500)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers()
                    try:
                        self.wfile.write(encoded)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                return
            if request_path == "/host/code-shell-output":
                from urllib.parse import parse_qs
                terminal_id=(parse_qs(urlsplit(self.path).query).get('id') or ['terminal-1'])[0]
                shell = self.server.code_shells.get(str(terminal_id or 'terminal-1'))
                wait_raw=(parse_qs(urlsplit(self.path).query).get('wait') or ['0'])[0]
                try: wait_seconds=max(0.0,min(25.0,float(wait_raw or 0)))
                except (TypeError,ValueError): wait_seconds=0.0
                payload = shell.poll(wait_seconds=wait_seconds) if shell is not None else {'ok': True, 'shell': '', 'pid': 0, 'running': False, 'rows': [], 'created': False}
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(200); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if request_path == "/host/terminal-command":
                try:
                    queued = self.server.terminal_commands.get(timeout=25.0)
                except Exception:
                    queued = ""
                if isinstance(queued, dict):
                    command = str(queued.get("command") or ""); request_id = str(queued.get("request_id") or "")
                else:
                    command = str(queued or ""); request_id = ""
                encoded = json.dumps({"ok": True, "command": command, "request_id": request_id}, ensure_ascii=False).encode("utf-8")
                self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                try:
                    self.wfile.write(encoded)
                except (BrokenPipeError, ConnectionResetError):
                    # The editor intentionally abandons this long-poll when switching
                    # overlays/tabs.  A disconnected client is not a server failure.
                    pass
                return
            from cf.ifserver.engine.http_paths import resolve_ifplayer_http_path
            if resolve_ifplayer_http_path(self.path, root) is None:
                print(f"[ifplayer http] 404 path={self.path!r} publication={str(root)!r}", flush=True)
            super().do_GET()
        def do_POST(self) -> None:
            from urllib.parse import urlsplit
            path = urlsplit(self.path).path
            if path == "/host/physics-settings":
                try:
                    length = min(int(self.headers.get("Content-Length", "0") or 0), 1024 * 1024)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    game = str(body.get("game") or "").strip()
                    settings = body.get("settings")
                    if not game: raise RuntimeError("physics save requires a game alias")
                    if not isinstance(settings, dict): raise RuntimeError("physics save requires settings")
                    allowed = {"walkSpeed","sprintMultiplier","groundAcceleration","groundDeceleration","airControl","jumpVelocity","flightVerticalSpeed","lookSpeed","animationSpeed"}
                    clean = {k: float(v) for k, v in settings.items() if k in allowed and isinstance(v, (int, float))}
                    from cf.ifserver.data.world_data import WORLD_DATA_SCHEMA, load_dataset, save_editable_dataset
                    physics = load_dataset(game, "physics") or {"schema": WORLD_DATA_SCHEMA, "story_alias": game, "kind": "physics", "settings": {}}
                    physics["settings"] = {**(physics.get("settings") if isinstance(physics.get("settings"), dict) else {}), **clean}
                    written = save_editable_dataset(game, "physics", physics)
                    persisted = load_dataset(game, "physics") or {}
                    payload = {"ok": True, "story_alias": game, "written": written, "settings": persisted.get("settings", {})}
                    status = 200
                    print(f"[ifplayer-physics] authored settings saved alias={game} path={written} settings={payload['settings']!r}", flush=True)
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}; status = 500
                    print(f"[ifplayer-physics] authored settings save failed error={exc!r}", flush=True)
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                try: self.wfile.write(encoded)
                except (BrokenPipeError, ConnectionResetError): pass
                return
            if path == "/host/spatial-save":
                # Authoring-only spatial persistence. Save must never depend on the
                # gameplay/traversal control server being present.
                try:
                    length = min(int(self.headers.get("Content-Length", "0") or 0), 8 * 1024 * 1024)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    editable_text = str(os.environ.get("CINTERFORGE_IF_FROBOZZ_MAP_JSON") or "").strip()
                    if not editable_text:
                        raise RuntimeError("Frobozz canonical WorldData map is not configured")
                    editable_path = Path(editable_text).expanduser().resolve()
                    if not editable_path.is_file():
                        raise RuntimeError(f"Spatial map does not exist: {editable_path}")
                    document = json.loads(editable_path.read_text(encoding="utf-8"))
                    rooms = body.get("rooms")
                    groups = body.get("groups")
                    if rooms is not None or groups is not None:
                        if not isinstance(rooms, dict) or not isinstance(groups, dict):
                            raise RuntimeError("spatial save requires rooms and groups dictionaries")
                        current_rooms = document.get("rooms")
                        if not isinstance(current_rooms, dict):
                            raise RuntimeError(f"Spatial map rooms are invalid: {editable_path}")
                        if set(current_rooms) != set(rooms):
                            missing = sorted(set(current_rooms) - set(rooms))[:10]
                            extra = sorted(set(rooms) - set(current_rooms))[:10]
                            raise RuntimeError(
                                f"Spatial save room identity mismatch for {editable_path}: missing={missing} extra={extra}"
                            )
                        document["rooms"] = rooms
                        document["groups"] = groups
                    if "map_shell_transform" in body:
                        shell = body.get("map_shell_transform")
                        if shell is not None and not isinstance(shell, dict):
                            raise RuntimeError("map_shell_transform must be an object or null")
                        document["map_shell_transform"] = shell
                    tmp = editable_path.with_name(editable_path.name + ".tmp")
                    tmp.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    tmp.replace(editable_path)
                    payload = {"ok": True, "saved": str(editable_path)}
                    status = 200
                    print(f"[ifplayer] authoring spatial map saved path={editable_path}", flush=True)
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}
                    status = 500
                    print(f"[ifplayer] authoring spatial map save failed error={exc!r}", flush=True)
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                try: self.wfile.write(encoded)
                except (BrokenPipeError, ConnectionResetError): pass
                return
            if path == "/host/world-save":
                # Authoring-only WorldData persistence.  Test/Play may be running
                # from a resource-only Story/ base, so browser editors must not POST
                # persistence to the gameplay resource origin.
                try:
                    length = min(int(self.headers.get("Content-Length", "0") or 0), 8 * 1024 * 1024)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    world_data = body.get("world_data")
                    game = str(body.get("game") or "").strip()
                    if not game:
                        raise RuntimeError("world save requires a game alias")
                    if not isinstance(world_data, dict):
                        raise RuntimeError("world save requires a world_data dictionary")
                    from cf.ifserver.data.world_data import save_auxiliary, save_editable
                    written = save_editable(game, world_data)
                    for auxiliary_name in ("map", "map_shell"):
                        if auxiliary_name not in world_data:
                            continue
                        auxiliary = world_data.get(auxiliary_name)
                        if not isinstance(auxiliary, dict):
                            raise RuntimeError(f"{auxiliary_name} must be a dictionary")
                        written.append(save_auxiliary(game, auxiliary_name, auxiliary))
                    payload = {"ok": True, "story_alias": game, "written": written}
                    status = 200
                    print(f"[ifplayer] authoring world data saved alias={game} files={len(written)}", flush=True)
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}
                    status = 500
                    print(f"[ifplayer] authoring world data save failed error={exc!r}", flush=True)
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                try: self.wfile.write(encoded)
                except (BrokenPipeError, ConnectionResetError): pass
                return
            if path == "/host/runtime-reload-request":
                length=int(self.headers.get('Content-Length','0') or 0); self.rfile.read(length) if length else b""
                revision=int(getattr(self.server,'runtime_reload_requested',0))+1
                self.server.runtime_reload_requested=revision; self.server.runtime_reload_state='requested'; self.server.runtime_reload_error=''
                story_url=str(getattr(self.server,'runtime_reload_story_url',''))
                if not story_url: raise RuntimeError('runtime reload requested without a staged story URL')
                encoded=json.dumps({"ok":True,"revision":revision,"story_url":story_url}).encode('utf-8')
                self.send_response(200); self.send_header("Cache-Control","no-store"); self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
            if path == "/host/runtime-reload-ack":
                length=int(self.headers.get('Content-Length','0') or 0); body=json.loads(self.rfile.read(length).decode('utf-8')) if length else {}
                revision=int(body.get('revision') or 0); requested=int(getattr(self.server,'runtime_reload_requested',0))
                if revision!=requested: raise RuntimeError(f'runtime reload acknowledgement revision mismatch: ack={revision} requested={requested}')
                self.server.runtime_reload_acknowledged=revision; self.server.runtime_reload_state=str(body.get('state') or 'failed'); self.server.runtime_reload_error=str(body.get('error') or '')
                encoded=json.dumps({"ok":True,"revision":revision}).encode('utf-8')
                self.send_response(200); self.send_header("Cache-Control","no-store"); self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
            if path.startswith("/blockbench/cinterforge/api/event/"):
                # Packaged Blockbench telemetry is intentionally local/no-op.
                # Consume the body so persistent HTTP connections remain clean.
                length = min(int(self.headers.get("Content-Length", "0") or 0), 65536)
                if length:
                    self.rfile.read(length)
                encoded = b'{"ok":true}'
                self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if path == "/host/asset-cors-diagnostic":
                try:
                    length = min(int(self.headers.get("Content-Length", "0") or 0), 65536)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    target = str(body.get("url") or "").strip()
                    origin = str(body.get("origin") or "").strip()
                    parsed = urlparse(target)
                    if parsed.scheme != "https" or parsed.hostname != "usdzs.ucreg.io":
                        raise RuntimeError(f"asset diagnostic rejects non-canonical URL: {target}")
                    request = urllib.request.Request(target, method="GET", headers={"Origin": origin, "Cache-Control": "no-cache", "Range": "bytes=0-0"})
                    try:
                        with urllib.request.urlopen(request, timeout=15) as upstream:
                            status = int(getattr(upstream, "status", 0) or 0)
                            final_url = str(upstream.geturl() or target)
                            headers = {str(k).lower(): str(v) for k, v in upstream.headers.items()}
                    except urllib.error.HTTPError as upstream_error:
                        status = int(upstream_error.code or 0)
                        final_url = str(upstream_error.geturl() or target)
                        headers = {str(k).lower(): str(v) for k, v in upstream_error.headers.items()}
                    wanted = ("access-control-allow-origin","access-control-allow-methods","access-control-allow-headers","access-control-expose-headers","vary","etag","content-type","content-length","content-range","accept-ranges","cache-control","age","cf-cache-status","cf-ray","server","date","location")
                    selected = {key: headers.get(key, "<missing>") for key in wanted}
                    payload = {"ok": True, "requested_url": target, "origin": origin, "status": status, "final_url": final_url, "headers": selected, "all_headers": headers}
                    print(f"[asset-cors-server-diagnostic] {json.dumps(payload, ensure_ascii=False, sort_keys=True)}", flush=True)
                    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(200); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                except Exception as exc:
                    print(f"[asset-cors-server-diagnostic] FAILED {type(exc).__name__}: {exc}", flush=True)
                    self.send_error(400, str(exc))
                return
            if path == "/host/console":
                try:
                    length = min(int(self.headers.get("Content-Length", "0") or 0), 65536)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    level = str(body.get("level") or "log").upper()
                    message = str(body.get("message") or "")
                    print(f"[browser:{level}] {message}", flush=True)
                    encoded = b'{"ok":true}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers(); self.wfile.write(encoded)
                except Exception as exc:
                    self.send_error(400, str(exc))
                return
            if path == "/host/quit":
                # Quit is a gameplay/catalog navigation action.  The legacy standalone host is
                # the persistent catalog/session host and must survive returning
                # from a story so another Project/Game can be selected.
                encoded = b'{"ok":true,"catalog":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers(); self.wfile.write(encoded)
                return
            if path == "/host/operator-shutdown":
                # Host administration only (stale-port reclamation/process exit),
                # never normal in-game Quit. shutdown() must run off the request
                # thread or BaseServer would deadlock waiting on itself.
                encoded = b'{"ok":true,"shutdown":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers(); self.wfile.write(encoded); self.wfile.flush()
                def _shutdown_and_close():
                    self.server.shutdown()
                    self.server.server_close()
                threading.Thread(target=_shutdown_and_close, daemon=True, name="ifplayer-http-shutdown").start()
                return
            if path == "/host/new-story":
                try:
                    length = min(int(self.headers.get("Content-Length", "0") or 0), 65536)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    created = _create_inform_story_project(_repo_root(), str(body.get("name") or ""))
                    payload = {"ok": True, **created}; status = 200
                except FileExistsError as exc:
                    payload = {"ok": False, "error": str(exc), "error_code": "already_exists"}; status = 409
                except ValueError as exc:
                    payload = {"ok": False, "error": str(exc), "error_code": "invalid_name"}; status = 400
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}; status = 500
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if path == "/host/player-session":
                try:
                    length = min(int(self.headers.get("Content-Length", "0") or 0), 1024 * 1024)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    snapshot = dict(body.get("player_session") or {})
                    self.server.player_session_snapshot = snapshot
                    self.server.player_session_revision = int(getattr(self.server, "player_session_revision", 0)) + 1
                    payload = {"ok": True, "revision": self.server.player_session_revision}; status = 200
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}; status = 400
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if path == "/world/local-camera":
                # Machine-local Build view belongs to the legacy standalone authoring host.
                # Do not route it through the removed Python traversal/gameplay
                # server: standalone and embedded IFPlayer share this handler.
                try:
                    length = min(int(self.headers.get("Content-Length", "0") or 0), 1024 * 1024)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    interactive_root = next((parent for parent in (root, *root.parents) if parent.name == "InteractiveFiction"), None)
                    if interactive_root is None:
                        raise RuntimeError(f"Cannot locate InteractiveFiction root from {root}")
                    local_root = interactive_root / ".local" / "ifplayer" / "build_camera"
                    local_root.mkdir(parents=True, exist_ok=True)
                    safe_alias = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(alias)) or "default"
                    camera_path = local_root / f"{safe_alias}.json"
                    if body.get("load") is True:
                        view = None
                        if camera_path.is_file():
                            loaded = json.loads(camera_path.read_text(encoding="utf-8"))
                            if isinstance(loaded, dict):
                                view = loaded if isinstance(loaded.get("camera"), dict) else {"camera": loaded}
                        payload = {"ok": True, "story_alias": alias, "view": view, "camera": (view or {}).get("camera")}
                    else:
                        view = body.get("view")
                        if not isinstance(view, dict):
                            camera = body.get("camera")
                            if isinstance(camera, dict):
                                view = {"camera": camera}
                        if not isinstance(view, dict) or not isinstance(view.get("camera"), dict):
                            raise RuntimeError("local-camera save requires a Build view with camera dictionary")
                        tmp = camera_path.with_name(camera_path.name + ".tmp")
                        tmp.write_text(json.dumps(view, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                        tmp.replace(camera_path)
                        payload = {"ok": True, "story_alias": alias}
                    status = 200
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}
                    status = 500
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if path == "/world/map-shell":
                # Story-owned map presentation state is an authoring concern.
                # The old traversal/control service is no longer the authority,
                # so persist it on the owned legacy standalone authoring host beside the
                # existing local-camera endpoint.
                try:
                    length = min(int(self.headers.get("Content-Length", "0") or 0), 1024 * 1024)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    from cf.ifserver.data.world_data import editable_dir, story_alias
                    story = _launch_catalog(_repo_root()).get(alias)
                    story_id = str(story.story_id if story is not None else "")
                    title = str(story.title if story is not None else alias)
                    resolved_alias = story_alias(story_id, title)
                    world_root = editable_dir(resolved_alias)
                    if world_root is None:
                        raise RuntimeError("editable world-data root is not configured")
                    world_root.mkdir(parents=True, exist_ok=True)
                    shell_path = authored_member(world_root, "map_shell.json")
                    if body.get("load") is True:
                        shell = None
                        if shell_path.is_file():
                            loaded = json.loads(shell_path.read_text(encoding="utf-8"))
                            if isinstance(loaded, dict):
                                shell = loaded
                        payload = {"ok": True, "story_alias": resolved_alias, "path": str(shell_path), "map_shell": shell}
                    else:
                        shell = body.get("map_shell")
                        if not isinstance(shell, dict):
                            raise RuntimeError("map-shell save requires a map_shell dictionary")
                        tmp = shell_path.with_name(shell_path.name + ".tmp")
                        tmp.write_text(json.dumps(shell, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                        tmp.replace(shell_path)
                        print(f"[interactive_fiction] MAP SHELL SAVED alias={resolved_alias} path={shell_path} state={shell!r}", flush=True)
                        payload = {"ok": True, "story_alias": resolved_alias, "saved": str(shell_path), "map_shell": shell}
                    status = 200
                except Exception as exc:
                    print(f"[interactive_fiction] MAP SHELL persistence failed error={exc!r}", flush=True)
                    payload = {"ok": False, "error": str(exc)}
                    status = 500
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if path == "/host/theme":
                try:
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    if not isinstance(body.get("dark"), bool): raise ValueError("theme update requires boolean dark")
                    self.server.ifplayer_dark_theme = body["dark"]
                    payload = {"ok": True, "dark": self.server.ifplayer_dark_theme}; status = 200
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}; status = 400
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if path == "/host/code-shell-open":
                try:
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    terminal_id = str(body.get("id") or "terminal-1")
                    shell = _code_shell(self.server, terminal_id)
                    payload = {"ok": True, "id": terminal_id, "shell": shell.shell_name, "pid": shell.process.pid}; status = 200
                    print(f"[ifplayer code] terminal opened id={terminal_id} shell={shell.shell_name} pid={shell.process.pid}", flush=True)
                except Exception as exc:
                    payload={"ok":False,"error":str(exc)}; status=400
                encoded=json.dumps(payload).encode("utf-8"); self.send_response(status); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
            if path == "/host/code-shell-write":
                try:
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    terminal_id = str(body.get("id") or "terminal-1")
                    _code_shell(self.server, terminal_id).write(str(body.get("data") or ""))
                    payload={"ok":True}; status=200
                except Exception as exc: payload={"ok":False,"error":str(exc)}; status=400
                encoded=json.dumps(payload).encode("utf-8"); self.send_response(status); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
            if path == "/host/code-shell-input":
                try:
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    terminal_id=str(body.get('id') or 'terminal-1'); _code_shell(self.server, terminal_id).command(str(body.get("command") or ""))
                    payload={"ok":True}; status=200
                except Exception as exc: payload={"ok":False,"error":str(exc)}; status=400
                encoded=json.dumps(payload).encode("utf-8"); self.send_response(status); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
            if path == '/host/code-shell-close':
                try:
                    length=int(self.headers.get('Content-Length','0') or 0); body=json.loads(self.rfile.read(length).decode('utf-8')) if length else {}; terminal_id=str(body.get('id') or '')
                    if terminal_id and len(self.server.code_shells)>1:
                        shell=self.server.code_shells.pop(terminal_id,None); shell and shell.close()
                    payload={'ok':True,'remaining':len(self.server.code_shells)}; status=200
                except Exception as exc: payload={'ok':False,'error':str(exc)}; status=400
                encoded=json.dumps(payload).encode('utf-8'); self.send_response(status); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
            if path == "/host/select-project":
                try:
                    length=int(self.headers.get("Content-Length", "0") or 0)
                    body=json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    requested=str(body.get("story") or "").strip()
                    mode=str(body.get("mode") or "editor").strip().casefold()
                    # STORY-Frobozz is the first-class Project for the composite
                    # Frobozz supervisor.  It is intentionally not a StorySpec alias
                    # (``frobozz`` is reserved by the launcher), so catalog selection
                    # must route it to that real launcher mode rather than pretending
                    # it is one of the individual Z-machine stories.
                    if requested.casefold() == "story-frobozz":
                        selected_story_id = "STORY-Frobozz"
                        selected_alias = "frobozz"
                    else:
                        catalog=_launch_catalog(_repo_root())
                        selected=next((item for item in catalog.values() if requested.casefold() in {item.alias.casefold(),item.story_id.casefold()}),None)
                        if selected is None: raise KeyError(f"Unknown IF Project: {requested}")
                        selected_story_id = selected.story_id
                        selected_alias = selected.alias
                    current_project = str(getattr(self.server, "ifplayer_project_alias", alias) or alias)
                    if selected_alias.casefold()==current_project.casefold():
                        payload={"ok":True,"reload":False,"story":selected_story_id,"alias":selected_alias,"mode":mode}; status=200
                    else:
                        # Keep the Cinter-owned backend PROCESS alive across project changes.
                        # The serving loop observes this request after the response has
                        # been flushed and closes only this story's HTTP listener. main()
                        # then stages the requested project and rebinds legacy standalone in the same
                        # Python PID. Never exec/replace or terminate the backend process.
                        self.server.ifplayer_switch_alias = selected_alias
                        self.server.ifplayer_switch_mode = mode
                        payload={"ok":True,"reload":True,"story":selected_story_id,"alias":selected_alias,"mode":mode}; status=200
                        def _switch_after_response():
                            time.sleep(0.05)
                            self.server.shutdown()
                        threading.Thread(target=_switch_after_response,daemon=True,name="ifplayer-story-switch").start()
                except Exception as exc: payload={"ok":False,"error":str(exc)}; status=400
                encoded=json.dumps(payload,ensure_ascii=False).encode("utf-8"); self.send_response(status); self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
            if path == "/host/play-built-player":
                try:
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    self.rfile.read(length) if length else b""
                    repo = _repo_root()
                    story = _launch_catalog(repo)[alias]
                    # Build owns the project's runnable Player Pack. Play runs that
                    # exact local build artifact; it never substitutes a cloud publish
                    # or reconstructs a Player from authoring/session state.
                    pack_entry = project_game_root(project_root_for_story_id(story.story_id)) / "index.html"
                    if not pack_entry.is_file():
                        raise RuntimeError(f"Build the story before Play; Pack entry is missing: {pack_entry}")
                    # Use this same stable authoring origin.  GET /play performs
                    # the backend-owned redirect to the currently loaded story's
                    # exact Build-owned Play closure.  Do not create a second
                    # random-port HTTP server: origin-scoped browser state and the
                    # host API must remain on the IFPlayer port.
                    host, port = self.server.server_address[:2]
                    browser_host = "127.0.0.1" if str(host) in {"", "0.0.0.0", "::"} else str(host)
                    url = f"http://{browser_host}:{int(port)}/play"
                    if not webbrowser.open(url):
                        raise RuntimeError(f"Default browser refused built Player URL: {url}")
                    payload = {"ok": True, "story": story.story_id, "url": url}; status = 200
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}; status = 400
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if path == "/host/build-story-start":
                try:
                    import shlex
                    length=int(self.headers.get('Content-Length','0') or 0)
                    body=json.loads(self.rfile.read(length).decode('utf-8')) if length else {}
                    job=getattr(self.server,'build_job',None)
                    if job and job.get('state')=='running': raise RuntimeError('A story build is already running')
                    repo=_repo_root()
                    # Runtime Session is presentation scratch, so its directory name is
                    # always 'Session' and cannot identify the owning Project.  Frobozz
                    # publishes child stories into that shared session; use the explicit
                    # server Project identity established by play_frobozz() instead.
                    project_alias = str(getattr(self.server, 'ifplayer_project_alias', '') or '').strip().casefold()
                    is_frobozz = project_alias == 'frobozz'
                    requested_alias=str(body.get('story') or '').strip().casefold()
                    if is_frobozz and not requested_alias:
                        payload={'ok':False,'requires_story_selection':True,'error':'Frobozz Build requires an active Project/<story> source file'}; status=409
                        encoded=json.dumps(payload).encode('utf-8'); self.send_response(status); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
                    build_alias=requested_alias or str(alias).casefold()
                    if is_frobozz and build_alias not in FROBOZZ_STORY_ALIASES:
                        raise ValueError(f'Frobozz Build story is not one of the four project aliases: {build_alias}')
                    command=[sys.executable,'-m','cf.ifserver.maintenance.story_build','--repo-root',str(repo),'--story',build_alias]
                    job={'state':'running','lines':[],'returncode':None,'error':'','artifact':'','command':' '.join(shlex.quote(x) for x in command)}; self.server.build_job=job
                    def _run_build():
                        try:
                            from cf.ifserver.engine.process_launch import python_child_environment
                            package_root=str((repo/'CinterForgeServer').resolve())
                            build_env=python_child_environment(package_root)
                            job['lines'].append(f'[Build] Python package root: {package_root}')
                            job['lines'].append(f'[Build] PYTHONPATH: {build_env.get("PYTHONPATH", "")}')
                            proc=subprocess.Popen(command,cwd=str(repo),env=build_env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,bufsize=1); job['process']=proc
                            assert proc.stdout is not None
                            for raw in proc.stdout:
                                line=raw.rstrip('\r\n'); job['lines'].append(line)
                                if line.startswith('[story-build] URL '): job['url']=line[len('[story-build] URL '):].strip()
                            rc=proc.wait(); job['returncode']=rc
                            if rc!=0:
                                job['state']='failed'; job['error']=f'Story build failed with exit code {rc}'; return
                            # Build is deliberately local-only. Asset/game publication belongs
                            # exclusively to Push; do not call publish_official() here.
                            job['lines'].append('[Build] Local build complete; cloud publication skipped (use Push)')
                            story=_launch_catalog(repo)[build_alias]
                            project=project_root_for_story_id(story.story_id)
                            product_story=project/'Story'
                            seeded_world_data=_initialize_missing_world_data_files(product_story, authored_root(project))
                            if seeded_world_data:
                                job['lines'].append(
                                    f"[Build] Initialized Project WorldData: {','.join(seeded_world_data)}"
                                )
                            candidates=sorted(p for p in product_story.iterdir() if p.is_file() and p.suffix.casefold() in Z_SUFFIXES)
                            if len(candidates)!=1: raise RuntimeError(f'Built story runtime is ambiguous/missing under {product_story}: {len(candidates)} candidates')
                            built=candidates[0]; _load_update_helpers(repo).validate_zmachine(built)
                            session_story=(root/'Story'/'stories'/build_alias) if is_frobozz else (root/'Story')

                            # A successful Build publishes an exact generated Story closure
                            # into Project/Story.  The live editor session must reload that
                            # whole closure, not only the Z-machine binary.  Copying only the
                            # runtime left world_data.json, dungeon_map.json, graph data, and
                            # other structural resources from the pre-Build launch in place;
                            # fresh/source-only Projects therefore continued to show zero
                            # rooms in Assets even though Graph/Test were using the new Build.
                            if not is_frobozz:
                                if session_story.exists():
                                    shutil.rmtree(session_story)
                                shutil.copytree(product_story, session_story)
                                job['lines'].append(
                                    f'[Build] Runtime Story closure refreshed from Project: {product_story}'
                                )
                            else:
                                session_story.mkdir(parents=True,exist_ok=True)
                                for old_runtime in session_story.iterdir():
                                    if old_runtime.is_file() and old_runtime.suffix.casefold() in Z_SUFFIXES:
                                        old_runtime.unlink()

                            target=session_story/(f'story{built.suffix.casefold()}' if built.suffix else 'story.z8')
                            if is_frobozz:
                                shutil.copy2(built,target)
                            elif not target.is_file():
                                raise RuntimeError(
                                    f'Built Project Story closure is missing runtime {target.name}: {session_story}'
                                )
                            if not is_frobozz:
                                _rewrite_live_story_runtime_url(root, target.name)
                                self.server.runtime_reload_story_url=f'./Story/{target.name}'
                                job['lines'].append(f'[Build] Reload runtime URL: {self.server.runtime_reload_story_url}')
                            job['artifact']=str(target); job['story']=build_alias; job['reload_required']=not is_frobozz
                            job['lines'].append(f'[Build] Runtime staged story={build_alias}: {target.name}')
                            if is_frobozz:
                                job['lines'].append('[Build] Frobozz project build complete; live multi-story session reload is not performed by the single-story reload handshake.')
                            job['state']='complete'
                        except Exception as exc:
                            job['state']='failed'; job['error']=f'{type(exc).__name__}: {exc}'; job['lines'].append(f'[Build] FAILED: {job["error"]}')
                    threading.Thread(target=_run_build,name='ifplayer-story-build',daemon=True).start(); payload={'ok':True,'state':'running','command':job['command']}; status=200
                except Exception as exc: payload={'ok':False,'error':str(exc)}; status=400
                encoded=json.dumps(payload).encode('utf-8'); self.send_response(status); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
            if path == "/host/build-story-output":
                try:
                    length=int(self.headers.get('Content-Length','0') or 0); body=json.loads(self.rfile.read(length).decode('utf-8')) if length else {}; cursor=max(0,int(body.get('cursor') or 0)); job=getattr(self.server,'build_job',None)
                    if not job: raise RuntimeError('No story build has been started')
                    lines=list(job.get('lines') or []); payload={'ok':True,'state':job.get('state'),'lines':lines[cursor:],'cursor':len(lines),'returncode':job.get('returncode'),'error':job.get('error',''),'artifact':job.get('artifact',''),'story':job.get('story',''),'reload_required':job.get('reload_required',True),'url':job.get('url','')}; status=200
                except Exception as exc: payload={'ok':False,'error':str(exc)}; status=400
                encoded=json.dumps(payload).encode('utf-8'); self.send_response(status); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(encoded))); self.end_headers(); self.wfile.write(encoded); return
            if path == "/host/code-terminal-command":
                import uuid
                try:
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    command = str(body.get("command") or "").strip()
                    if not command: raise ValueError("IF terminal command is empty")
                    request_id = uuid.uuid4().hex
                    event = threading.Event()
                    self.server.terminal_results[request_id] = {"event": event, "payload": None}
                    self.server.terminal_commands.put({"request_id": request_id, "command": command})
                    if not event.wait(30.0): raise TimeoutError("Browser IF session did not answer Code terminal command")
                    payload = self.server.terminal_results.get(request_id, {}).get("payload") or {"ok": False, "error": "Missing browser IF terminal result"}
                    status = 200 if payload.get("ok", False) else 400
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}; status = 504 if isinstance(exc, TimeoutError) else 400
                finally:
                    if 'request_id' in locals(): self.server.terminal_results.pop(request_id, None)
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if path == "/host/terminal-result":
                try:
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    request_id = str(body.get("request_id") or "")
                    slot = self.server.terminal_results.get(request_id)
                    if slot is None: raise KeyError("Unknown Code terminal request")
                    slot["payload"] = {"ok": bool(body.get("ok", True)), "player_session": dict(body.get("player_session") or {}), "error": str(body.get("error") or "")}
                    slot["event"].set(); payload = {"ok": True}; status = 200
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}; status = 400
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
                return
            if path == "/code/command":
                try:
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                    payload = code_bridge.execute(body)
                    if str(body.get('operation') or '').strip().casefold() == 'write-file':
                        print(
                            f"[ifplayer code] SAVED virtual={str(body.get('path') or '')!r} "
                            f"physical={str(payload.get('physical_path') or '')!r} "
                            f"bytes={int(payload.get('size') or 0)} sha256={str(payload.get('sha256') or '')}",
                            flush=True,
                        )
                    status = 200
                except (FileNotFoundError, NotADirectoryError) as exc:
                    payload = {"ok": False, "error": str(exc), "error_code": "not_found" if isinstance(exc, FileNotFoundError) else "not_directory"}
                    status = 200
                except PermissionError as exc:
                    payload = {"ok": False, "error": str(exc), "error_code": "permission_denied"}; status = 200
                except Exception as exc:
                    # Do not let a 500 ms Code - OSS poll fail silently.  Keep
                    # protocol errors visible to the client and put the actual
                    # operation/exception in the launch log for diagnosis.
                    operation = str(body.get("operation") or "") if isinstance(locals().get("body"), dict) else ""
                    print(f"[ifplayer code] command failed operation={operation!r} error={type(exc).__name__}: {exc}", flush=True)
                    payload = {"ok": False, "error": str(exc), "error_code": "bridge_error"}; status = 400
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded))); self.end_headers()
                try:
                    self.wfile.write(encoded)
                except OSError as exc:
                    # Browser polling can close the loopback request after the
                    # command completed.  The command result is already final;
                    # a dead response socket must not crash the request thread.
                    if getattr(exc, "errno", None) != 22:
                        raise
                    print(f"[ifplayer http] client disconnected before /code/command response write: {exc}", flush=True)
                return
            if path != "/assets/command":
                self.send_error(404, "Host endpoint not found")
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                if str(body.get("operation") or "") == "assignment-list" and not str(body.get("project_alias") or "").strip():
                    body["project_alias"] = str(getattr(self.server, "ifplayer_project_alias", alias) or alias)
                from cf.ifserver.assets.asset_command import execute_asset_command
                payload = execute_asset_command(body, presentation_dir=(root / "SVG").resolve())
                status = 200
            except Exception as exc:
                payload = {"ok": False, "error": str(exc)}
                status = 400
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    # The embedded host owns the listening socket. Standalone test runs require
    # an explicitly supplied port; neither path assumes a legacy fixed origin.
    configured_port = str(os.environ.get("CINTERFORGE_IFPLAYER_PORT", "") or "").strip()
    if embedded:
        port = 0
    elif configured_port:
        port = int(configured_port)
    else:
        raise RuntimeError(
            "Standalone IFPlayer requires CINTERFORGE_IFPLAYER_PORT; "
            "normal CinterForge operation uses the embedded HTTP host."
        )

    class IFPlayerHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    handler = partial(QuietStaticHandler, directory=str(root))
    if embedded:
        server = IFPlayerHTTPServer(("127.0.0.1", port), handler, bind_and_activate=False)
    else:
        server = IFPlayerHTTPServer(("127.0.0.1", port), handler)

    workspace_alias = str(code_workspace_alias or alias)
    code_workspace = (
        _prepare_code_story_workspace(root, runtime, alias=workspace_alias)
        if prepare_code_workspace
        else None
    )

    def _compile_code_workspace(request: dict) -> dict:
        """Compile the active story source through the same Inform producer used by update-data."""
        import re as _re

        requested = str(request.get("path") or "").strip()
        source_root = (code_workspace / "Project").resolve()
        compile_dir = (root / "CodeBuild" / str(alias or "story")).resolve()
        compile_dir.mkdir(parents=True, exist_ok=True)
        artifact = compile_dir / f"{str(alias or 'story')}.ulx"
        try:
            main = source_root / "story.ni"
            if not main.is_file():
                raise FileNotFoundError(f"Project main Inform source is missing: {main}")
            parts = [main] + sorted(
                (path for path in source_root.iterdir() if path.is_file() and path.suffix.casefold() == ".ni" and path.name.casefold() != "story.ni"),
                key=lambda path: path.name.casefold(),
            )
            combined_project = compile_dir / "CombinedSource.inform"
            combined_source = combined_project / "Source"
            if combined_project.exists():
                shutil.rmtree(combined_project)
            combined_source.mkdir(parents=True)
            combined_story = combined_source / "story.ni"
            with combined_story.open("w", encoding="utf-8", newline="\n") as output:
                for index, part in enumerate(parts):
                    if index:
                        output.write("\n\n")
                    content = part.read_text(encoding="utf-8")
                    output.write(content)
                    if content and not content.endswith("\n"):
                        output.write("\n")
            from cf.ifserver.maintenance.update_data import compile_ni_glulx
            compiled = compile_ni_glulx(compile_dir, combined_story, artifact, release=False)
            return {"compiled": True, "artifact": str(compiled), "diagnostics": []}
        except Exception as compile_error:
            text = str(compile_error)
            diagnostics = []
            match = _re.search(r"(?P<path>[^\n:]+\.ni):(?P<line>\d+)(?::(?P<column>\d+))?[: ]+(?P<message>.+)", text)
            if match:
                diag_path = requested or "/Project/story.ni"
                diagnostics.append({"path": diag_path, "line": int(match.group("line")), "column": int(match.group("column") or 1), "message": match.group("message").strip()})
            else:
                diagnostics.append({"path": requested or "/Project/story.ni", "line": 1, "column": 1, "message": text})
            return {"compiled": False, "artifact": "", "diagnostics": diagnostics, "error": text}

    # The authoring Code workspace is local-only. Cloudflare is never consulted
    # merely because the editor launches or Code-OSS scans its workspace. Remote
    # Assets enter local authoring state only through explicit Pull; Push/Build
    # remain the explicit outbound boundaries.
    if code_workspace is not None:
        code_bridge = CodeBridge(
            code_workspace,
            compile_callback=_compile_code_workspace,
        )
        print(f"[ifplayer code] workspace alias={alias!r} root={code_workspace}", flush=True)
    else:
        code_bridge = None
        print("[ifplayer code] Project catalog host; Code workspace deferred until Project launch", flush=True)

    import queue as _queue
    server.terminal_commands = _queue.Queue()
    server.terminal_results = {}
    server.player_session_snapshot = {}
    server.player_session_revision = 0
    server.ifplayer_dark_theme = False
    # Native Code terminals are deliberately lazy.  Editor launch must never
    # start a login shell or touch the terminal/session that invoked ./Cinter.
    # Code-OSS creates Terminal 1 only when its terminal UI is actually opened.
    server.code_shells = {}
    server.build_job = None
    print("[ifplayer code] native terminals deferred until Code terminal opens", flush=True)
    # The browser derives its authoring host from window.location.origin. Never
    # write launch-specific host state back into CIFPlayBootstrap.js here: catalog
    # mode serves IFPlayer directly from the source tree, so doing so dirties the
    # repository on every launch. Story/session staging may generate its own copied
    # bootstrap, but starting the HTTP host is read-only with respect to its root.

    # World-data collaboration receive is a launch service, not an Assets-tab side
    # effect. Start its worker as soon as the owned legacy standalone authoring host exists.
    # start() is intentionally non-blocking; the worker performs the initial R2
    # world-data pull in the background while the browser launches, and sync-start remains
    # an idempotent capability acknowledgement from the browser.
    from cf.ifserver.assets.collaboration_sync import launch_full_pull_async
    launch_full_pull_async()
    return server


def _code_shell(server, terminal_id: str):
    from cf.ifserver.engine.native_shell import NativeShellSession
    key=str(terminal_id or 'terminal-1')
    shell=server.code_shells.get(key)
    if shell is None:
        shell=NativeShellSession(_repo_root()); server.code_shells[key]=shell
    return shell


def _start_browser_terminal_prompt(server) -> None:
    """Expose an optional terminal input surface without owning gameplay state.

    The terminal only queues text. The browser polls the owned host and executes
    the command against its own Bocfel VM, preserving browser gameplay authority.
    """
    if not getattr(sys.stdin, "isatty", lambda: False)():
        return
    def prompt_loop():
        while True:
            try:
                command = input("IFPlayer> ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            if not command:
                continue
            if command.lower() in {"quit-host", "/quit-host"}:
                threading.Thread(target=server.shutdown, daemon=True).start(); return
            server.terminal_commands.put(command)
    threading.Thread(target=prompt_loop, daemon=True, name="ifplayer-terminal-prompt").start()


def _published_runtime_port(runtime_dir: Path) -> int:
    """Return a previously published IFPlayer control port, or 0 if absent/stale text."""
    bootstrap = runtime_dir / "SVG" / "ifplayer_bootstrap.js"
    if not bootstrap.is_file():
        return 0
    try:
        text = bootstrap.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return 0
    match = re.search(r"CINTERFORGE_IF_CONTROL_PORT\s*=\s*(\d+)", text)
    return int(match.group(1)) if match and int(match.group(1)) > 0 else 0


def _runtime_port_live(port: int, *, timeout: float = 0.75) -> bool:
    """Probe an IFPlayer control server without causing any presentation refresh."""
    if int(port or 0) <= 0:
        return False
    try:
        payload = _runtime_json(
            int(port),
            "/changes?live=-1&movement=-1",
            timeout=max(0.1, float(timeout)),
        )
        return bool(payload.get("ok"))
    except Exception:
        return False


def _runtime_code_current(port: int, *, timeout: float = 0.75) -> bool:
    """Return whether a live child was started from this exact IFPlayer source."""
    if int(port or 0) <= 0:
        return False
    try:
        payload = _runtime_json(int(port), "/runtime-identity", timeout=max(0.1, float(timeout)))
        return bool(payload.get("ok")) and str(payload.get("code_signature") or "") == STARTUP_CODE_SIGNATURE
    except Exception:
        # Older children do not expose /runtime-identity. They are stale by
        # definition and must not survive a source/app update.
        return False


def _stop_stale_runtime(port: int, *, timeout: float = 5.0) -> None:
    """Ask an obsolete IFPlayer child to quit before replacing its single-writer runtime."""
    if int(port or 0) <= 0:
        return
    try:
        _runtime_json(int(port), "/quit", method="POST", body={"intent": "supervisor-replace"}, timeout=1.0)
    except Exception:
        return
    deadline = time.monotonic() + max(0.5, float(timeout))
    while time.monotonic() < deadline:
        if not _runtime_port_live(int(port), timeout=0.3):
            return
        time.sleep(0.1)


def _bootstrap_port(runtime_dir: Path, process: subprocess.Popen | None = None, timeout: float = 120.0) -> int:
    bootstrap = runtime_dir / "SVG" / "ifplayer_bootstrap.js"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"IFPlayer child exited before publishing control port: rc={process.returncode} runtime={runtime_dir}")
        if bootstrap.is_file():
            text = bootstrap.read_text(encoding="utf-8", errors="ignore")
            match = re.search(r"CINTERFORGE_IF_CONTROL_PORT\s*=\s*(\d+)", text)
            if match and int(match.group(1)) > 0:
                return int(match.group(1))
        time.sleep(0.1)
    raise RuntimeError(f"IFPlayer runtime did not publish a control port: {runtime_dir}")




def _runtime_json(port: int, path: str, *, method: str = "GET", body: dict | None = None, timeout: float = 2.0) -> dict:
    url = f"http://127.0.0.1:{int(port)}/{path.lstrip('/')}"
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _wait_startup_state(port: int, *, timeout: float = 8.0, require_player: bool = False) -> dict:
    """Capture the best startup state without ever blocking all-mode UI launch.

    The presentation server can come up before every derived room field is filled.
    A startup state is ready once it has a real room/location and the startup
    response.  If a story is slower, return its latest published state at the
    deadline; the browser will continue polling that live endpoint.
    """
    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        try:
            last = _runtime_json(port, "/ui/ifplayer_live.json", timeout=1.0)
            primary_session = dict(last.get("primary_session") or {})
            room_id = str(primary_session.get("current_room") or last.get("current_room") or "").strip()
            location = str(primary_session.get("current_location") or last.get("current_location") or "").strip()
            response = str(primary_session.get("last_response") or last.get("last_response") or "").strip()
            has_room = bool(room_id) or (location and location.casefold() not in {"unknown", "game start"})
            inventories = [row for row in (last.get("character_inventories") or []) if isinstance(row, dict)]
            primary = next((row for row in inventories if str(row.get("name") or "") == str(last.get("primary_agent") or "")), None)
            if primary is None and inventories:
                primary = inventories[0]
            room_card = dict((primary or {}).get("room_card") or {})
            media_ready = bool(str(room_card.get("thumbnail") or "").strip())
            player_ready = True
            if require_player:
                player = dict(last.get("player_session") or {})
                player_room = str(player.get("current_room") or "").strip()
                player_location = str(player.get("current_location") or "").strip()
                player_response = str(player.get("last_response") or "").strip()
                player_ready = bool(player_room or (player_location and player_location.casefold() not in {"unknown", "game start"})) and bool(player_response)
            if has_room and response and media_ready and player_ready:
                return last
        except Exception:
            pass
        time.sleep(0.1)
    return last


def _ensure_frobozz_transition_connectors(editable_map: Path) -> int:
    """Merge authored cross-title portal connectors into an existing All map.

    Projects/STORY-Frobozz/Data/map.json is persistent editable Project data, so a
    product update cannot replace it just to introduce title boundaries.  Read
    the transition table from unified IFPlayer settings and append only connectors that
    are missing. Existing room coordinates, groups, and connector edits are left
    untouched.
    """
    if not editable_map.is_file():
        return 0
    config_path = SETTINGS_PATH
    config = json.loads(config_path.read_text(encoding="utf-8"))
    scene = json.loads(editable_map.read_text(encoding="utf-8"))
    connectors = scene.get("connectors")
    rooms = scene.get("rooms")
    if not isinstance(connectors, list) or not isinstance(rooms, dict):
        raise RuntimeError(f"Unified spatial map has invalid rooms/connectors: {editable_map}")
    existing = {str(row.get("id") or "") for row in connectors if isinstance(row, dict)}
    added = 0
    for row in config.get("all_mode_game_transitions") or []:
        if not isinstance(row, dict):
            continue
        source = str(row.get("from_map_room") or "").strip()
        target = str(row.get("to_map_room") or "").strip()
        from_game = str(row.get("from") or "").strip()
        to_game = str(row.get("to") or "").strip()
        if not source or not target or not from_game or not to_game:
            continue
        if source not in rooms or target not in rooms:
            raise RuntimeError(
                f"Frobozz-mode transition {from_game}->{to_game} references unknown map rooms: {source}, {target}"
            )
        connector_id = f"All:transition:{from_game}:{to_game}"
        if connector_id in existing:
            continue
        connectors.append({
            "id": connector_id, "game": "all", "story": "Frobozz",
            "from": source, "to": target, "action": "transition",
            "portal": True, "original": False, "transition": True,
            "transitionFrom": from_game, "transitionTo": to_game,
        })
        existing.add(connector_id)
        added += 1
    if added:
        editable_map.write_text(json.dumps(scene, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return added



def _frobozz_verified_replay(repo: Path, story_id: str, graph_dir: Path) -> Path | None:
    """Frobozz runtime does not depend on maintainer-only verified replay artifacts."""
    # Browser Frobozz must remain launchable from the installed story product alone.
    # Verified replay files are build/maintenance evidence, not runtime authority.
    return None


def _frobozz_graph_resource(graph_dir: Path, flat_name: str, legacy_relative: str) -> Path:
    """Resolve a graph resource from organized flat Story/ or legacy Graphs/ layout."""
    flat = graph_dir / flat_name
    return flat if flat.is_file() else graph_dir / legacy_relative


def _ensure_frobozz_graph(runtime: Path, graph_dir: Path, story_id: str, title: str) -> None:
    """Ensure Frobozz has the same derived graph closure as a normal story launch.

    Source-backed stories can return a freshly built runtime with an intentionally
    empty GeneratedGraphs directory.  Normal ``play()`` fills that directory before
    staging the browser.  Frobozz stages several stories directly, so it must run
    the same graph producer instead of assuming ``dungeon_map.json`` already exists.
    """
    _world_gltf, _world_svg, missing_artifacts = _resolve_frozen_world_files(graph_dir)
    if not missing_artifacts:
        return

    missing_names = ", ".join(path.name for path in missing_artifacts)
    print(
        f"[ifplayer frobozz] derived world incomplete for {story_id} ({missing_names}); "
        f"generating from runtime {runtime}",
        flush=True,
    )

    from ..main import prepare_canonical_if_graph

    prepare_canonical_if_graph(
        runtime,
        graph_dir,
        story_id=story_id,
        title=title,
    )

    _world_gltf, _world_svg, remaining_artifacts = _resolve_frozen_world_files(graph_dir)
    if remaining_artifacts:
        remaining_names = ", ".join(path.name for path in remaining_artifacts)
        raise RuntimeError(
            f"Frobozz story {story_id!r} canonical world generation remained incomplete "
            f"({remaining_names}) in {graph_dir}"
        )


def play_frobozz(*, no_browser: bool = False, serve_only: bool = False, solutions: bool = False, embedded: bool = False) -> int:
    """Launch Frobozz as one static browser app with one Bocfel VM/session per story."""
    kill_all_other_python_dfrotz_processes()
    print(f"[ifplayer identity] code_signature={STARTUP_CODE_SIGNATURE} pid={os.getpid()} mode=frobozz-browser", flush=True)
    repo = _repo_root()
    if not FROBOZZ_STORY_ALIASES:
        raise RuntimeError("IFPlayer Frobozz has no registered stories")
    start_alias = FROBOZZ_STORY_ALIASES[0]
    runtime_root = frobozz_project_root() / "Runtime"
    unified = runtime_root / "Session"
    legacy_all = _interactive_fiction_root(repo) / "Runtime" / "Session" / "All"
    if not unified.exists() and legacy_all.exists():
        legacy_all.rename(unified)
        print(f"[ifplayer frobozz] migrated runtime folder {legacy_all} -> {unified}", flush=True)
    unified.mkdir(parents=True, exist_ok=True)

    seed_map = frobozz_data_dir() / "map" / "map.json"
    canonical_glb = frobozz_data_dir() / "map" / "map.glb"
    frobozz_world_data = frobozz_data_dir()
    frobozz_world_data.mkdir(parents=True, exist_ok=True)
    editable_map = frobozz_world_data / "map.json"
    if not editable_map.is_file():
        if not seed_map.is_file():
            raise RuntimeError(f"Missing Frobozz seed map JSON: {seed_map}")
        shutil.copy2(seed_map, editable_map)
        print(f"[ifplayer frobozz] initialized persistent Project Data map from Story seed: {editable_map}", flush=True)

    # Frobozz is a first-class Project.  Its authored shell belongs to
    # Projects/STORY-Frobozz/Data exactly like every other Project; the old
    # Authoring/WorldData tree is legacy migration input, never runtime authority.
    # CIFMapTerrain reads the composite map through /host/spatial-map, so carry the
    # Project-owned map_shell.json into that document before the browser starts.
    authored_shell_path = frobozz_world_data / "map_shell.json"
    editable_map_document = json.loads(editable_map.read_text(encoding="utf-8"))
    if not isinstance(editable_map_document, dict):
        raise RuntimeError(f"Frobozz Project Data map must be a JSON object: {editable_map}")
    if authored_shell_path.is_file():
        authored_shell = json.loads(authored_shell_path.read_text(encoding="utf-8"))
        if not isinstance(authored_shell, dict):
            raise RuntimeError(f"Frobozz Project Data map shell must be a JSON object: {authored_shell_path}")
        if editable_map_document.get("map_shell_transform") != authored_shell:
            editable_map_document["map_shell_transform"] = authored_shell
            editable_map.write_text(
                json.dumps(editable_map_document, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            print(f"[ifplayer frobozz] applied Project Data map shell: {authored_shell_path}", flush=True)
    elif not isinstance(editable_map_document.get("map_shell_transform"), dict):
        # map_shell.json is authored Map-view state (camera, floor labels, terrain
        # presentation), not the Frobozz shell geometry itself.  A freshly migrated
        # Frobozz Project may legitimately have no saved Map-view state yet.  The
        # composite shell geometry is the required Data/map/map.glb below and must
        # still load in that case; the browser will create/persist map_shell.json
        # when there is authored presentation state to save.
        print(
            f"[ifplayer frobozz] no authored Map-view shell state yet: {authored_shell_path}; "
            "loading required composite map.glb without persisted view settings",
            flush=True,
        )

    _ensure_frobozz_transition_connectors(editable_map)
    os.environ["CINTERFORGE_IF_FROBOZZ_MAP_JSON"] = str(editable_map.resolve())
    os.environ.pop("CINTERFORGE_IF_FROBOZZ_MAP_REPO_JSON", None)

    stories = {}
    first_runtime = None
    first_graph = None
    first_verified_replay: Path | None = None
    for alias in FROBOZZ_STORY_ALIASES:
        # _ensure_runtime validates/mounts frozen build products but does not start
        # an interpreter. Runtime execution below is the browser JavaScript Z-machine only.
        story_id, title, runtime, graph_dir = _ensure_runtime(repo, alias)
        _ensure_frobozz_graph(runtime, graph_dir, story_id, title)
        if first_runtime is None:
            first_runtime, first_graph = runtime, graph_dir
            first_verified_replay = _frobozz_verified_replay(repo, story_id, graph_dir)
        story_stage = unified / "Story" / "stories" / alias
        story_stage.mkdir(parents=True, exist_ok=True)
        story_name = f"story{runtime.suffix.casefold()}" if runtime.suffix else "story.z8"
        shutil.copyfile(runtime, story_stage / story_name)
        from cf.ifserver.maintenance.solution_validation import TARGETS, baseline_program_from_verified_replay, literal_program_from_verified_replay
        replay = _frobozz_verified_replay(repo, story_id, graph_dir)
        commands = baseline_program_from_verified_replay(replay) if replay is not None else []
        verified_flow = literal_program_from_verified_replay(replay) if replay is not None else []
        observations=[]
        if replay is not None and replay.is_file() and commands:
            by_index={}
            for line in replay.read_text(encoding="utf-8").splitlines():
                if not line.strip(): continue
                row=json.loads(line)
                if not isinstance(row,dict) or row.get("baseline_index") is None: continue
                idx=int(row["baseline_index"])
                if idx>0 and idx not in by_index:
                    by_index[idx]={"room":row.get("room"),"score":row.get("score"),"moves":row.get("moves")}
            observations=[by_index.get(i,{}) for i in range(1,len(commands)+1)]
        (story_stage / "program.json").write_text(json.dumps({"ok":True,"commands":commands,"verified_flow":verified_flow,"observations":observations,"random_seed":next((int(t.random_seed) for t in TARGETS if t.alias==alias),1),"interpreter":"javascript"},separators=(",",":"))+"\n",encoding="utf-8")
        panel_source=_frobozz_graph_resource(graph_dir, "ifplayer_panels.json", "SVG/ifplayer_panels.json")
        if panel_source.is_file(): shutil.copy2(panel_source, story_stage / "ifplayer_panels.json")
        graph_svg=_frobozz_graph_resource(graph_dir, "world_svg.svg", "SVG/canonical_graph_base.svg")
        if graph_svg.is_file():
            shutil.copy2(graph_svg, story_stage / "world_svg.svg")
            shutil.copy2(graph_svg, story_stage / "logical_graph.svg")
        dungeon_map_source = graph_dir / "dungeon_map.json"
        if not dungeon_map_source.is_file():
            raise RuntimeError(f"Frobozz story {alias!r} has no dungeon_map.json: {dungeon_map_source}")
        shutil.copy2(dungeon_map_source, story_stage / "dungeon_map.json")
        graph_json=graph_dir / "canonical_graph.json"
        if graph_json.is_file():
            shutil.copy2(graph_json, story_stage / "logical_graph.json")
            from cf.ifserver.data.world_data import editable_dir, normalize_with_authored
            graph_payload=json.loads(graph_json.read_text(encoding="utf-8"))
            world_payload=normalize_with_authored(graph_payload, write_canonical=False) if isinstance(graph_payload,dict) else {}
            (story_stage / "world_data.json").write_text(json.dumps({"ok":True,"world_data":world_payload},ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
        thumbnails=graph_dir / "Thumbnails"
        if thumbnails.is_dir(): shutil.copytree(thumbnails, story_stage / "Thumbnails", dirs_exist_ok=True)
        active_world_data = editable_dir(alias)
        if active_world_data is None:
            raise RuntimeError(f"No persistent WorldData directory is bound for {alias!r}")
        map_shell=authored_member(active_world_data, "map_shell.json")
        if map_shell.is_file(): shutil.copy2(map_shell, story_stage / "map_shell.json")
        else: (story_stage / "map_shell.json").write_text("{}\n",encoding="utf-8")
        # Terrain is a story-owned static runtime product.  Python may assemble it
        # while staging, but live Session/Play/Build never calls terrain-world.
        from cf.ifserver.assets.asset_management import terrain_world_payload
        terrain_rows=terrain_world_payload(alias,story_id,title)
        (story_stage / "terrain.json").write_text(json.dumps({"ok":True,"terrain":terrain_rows},ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
        if not (story_stage / "ifplayer_panels.json").is_file(): (story_stage / "ifplayer_panels.json").write_text("{}\n",encoding="utf-8")
        vocab_source=authored_member(active_world_data, "vocabulary.json")
        vocab_groups=[]
        if vocab_source.is_file():
            vocab_data=json.loads(vocab_source.read_text(encoding="utf-8"))
            categories={str(c.get("id","")):str(c.get("name") or c.get("id") or "Vocabulary") for c in vocab_data.get("categories",[]) if isinstance(c,dict)}
            grouped={key:[] for key in categories}
            for rec in vocab_data.get("records",{}).values():
                if isinstance(rec,dict): grouped.setdefault(str(rec.get("category") or "word"),[]).append(str(rec.get("name") or ""))
            vocab_groups=[{"name":categories.get(key,key.title()),"count":len(items),"items":sorted(x for x in items if x)} for key,items in grouped.items()]
        (story_stage / "vocabulary.json").write_text(json.dumps({"ok":True,"groups":vocab_groups},ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
        (story_stage / "learnings.json").write_text(json.dumps({"ok":True,"learnings":[],"sources":[]},separators=(",",":"))+"\n",encoding="utf-8")
        stories[alias]={
            "story_id":story_id,
            "title":title,
            "primary_agent":PRIMARY_AGENTS.get(alias,"Agatha"),
            "story_url":f"Story/stories/{alias}/{story_name}",
            "program_url":f"Story/stories/{alias}/program.json",
            "resource_base":f"Story/stories/{alias}",
            "zmachine_base_url":"Runtime/Libs/ZMachine/dist/",
        }
        print(f"[ifplayer frobozz] browser story {PRIMARY_AGENTS.get(alias,'Agatha')} -> {title} commands={len(commands)}", flush=True)

    assert first_runtime is not None and first_graph is not None
    # Frobozz stages the same static browser shell as a single story, but it does
    # not run the single-story authoring bootstrap that normally sets this env var.
    # Use the already-built first Story scene as the shell authority; the composite
    # Frobozz map remains independently owned by Project Data/map/map.glb.
    frobozz_runtime_scene = first_graph / "unified_scene.json"
    if not frobozz_runtime_scene.is_file():
        raise FileNotFoundError(f"Frobozz first Story is missing built unified scene: {frobozz_runtime_scene}")
    os.environ["CINTERFORGE_IF_UNIFIED_SCENE"] = str(frobozz_runtime_scene.resolve())

    # Stage one shared presentation/runtime shell. Per-story story/program files
    # above remain under Story/stories and are selected by CIFBrowserHost.
    _stage_browser_presentation(unified, first_graph, alias=start_alias, title=ALIASES[start_alias], primary_agent=PRIMARY_AGENTS[start_alias])
    _stage_static_browser_runtime(
        unified, first_runtime, alias=start_alias, title=ALIASES[start_alias],
        primary_agent=PRIMARY_AGENTS[start_alias], verified_replay_override=first_verified_replay,
    )
    # Preserve the validated static Code-OSS capability before the Frobozz
    # bootstrap below replaces the single-story bootstrap.  File existence is
    # not sufficient: a template-only workbench can exist while still carrying
    # unresolved WORKBENCH_* substitutions and missing JS/CSS resources.
    staged_bootstrap = unified / "Runtime" / "Engine" / "Play" / "CIFPlayBootstrap.js"
    staged_bootstrap_text = staged_bootstrap.read_text(encoding="utf-8") if staged_bootstrap.is_file() else ""
    codeoss_available = "window.CINTERFORGE_IF_CODEOSS_AVAILABLE = true;" in staged_bootstrap_text
    print(
        f"[ifplayer frobozz] Code-OSS staged={'yes' if codeoss_available else 'no'} "
        f"bootstrap={staged_bootstrap}",
        flush=True,
    )
    # _stage_browser_presentation replaces SVG, so restage the per-story packages.
    for alias in FROBOZZ_STORY_ALIASES:
        story_id, title, runtime, graph_dir = _ensure_runtime(repo, alias)
        _ensure_frobozz_graph(runtime, graph_dir, story_id, title)
        dst=unified / "Story" / "stories" / alias; dst.mkdir(parents=True,exist_ok=True)
        story_name=f"story{runtime.suffix.casefold()}" if runtime.suffix else "story.z8"
        shutil.copyfile(runtime,dst/story_name)
        replay=_frobozz_verified_replay(repo, story_id, graph_dir)
        from cf.ifserver.maintenance.solution_validation import TARGETS, baseline_program_from_verified_replay
        commands=baseline_program_from_verified_replay(replay) if replay is not None else []
        verified_flow=literal_program_from_verified_replay(replay) if replay is not None else []
        by_index={}
        if replay is not None and replay.is_file():
            for line in replay.read_text(encoding="utf-8").splitlines():
                if not line.strip(): continue
                row=json.loads(line)
                if isinstance(row,dict) and row.get("baseline_index") is not None:
                    idx=int(row["baseline_index"]); by_index.setdefault(idx,{"room":row.get("room"),"score":row.get("score"),"moves":row.get("moves")})
        observations=[by_index.get(i,{}) for i in range(1,len(commands)+1)]
        (dst/"program.json").write_text(json.dumps({"ok":True,"commands":commands,"verified_flow":verified_flow,"observations":observations,"random_seed":next((int(t.random_seed) for t in TARGETS if t.alias==alias),1),"interpreter":"javascript"},separators=(",",":"))+"\n",encoding="utf-8")
        panel=_frobozz_graph_resource(graph_dir,"ifplayer_panels.json","SVG/ifplayer_panels.json")
        if panel.is_file(): shutil.copy2(panel,dst/"ifplayer_panels.json")
        graph_svg=_frobozz_graph_resource(graph_dir,"world_svg.svg","SVG/canonical_graph_base.svg")
        if graph_svg.is_file():
            shutil.copy2(graph_svg,dst/"world_svg.svg")
            shutil.copy2(graph_svg,dst/"logical_graph.svg")
        dungeon_map_source=graph_dir/"dungeon_map.json"
        if not dungeon_map_source.is_file():
            raise RuntimeError(f"Frobozz story {alias!r} has no dungeon_map.json: {dungeon_map_source}")
        shutil.copy2(dungeon_map_source,dst/"dungeon_map.json")
        graph_json=graph_dir/"canonical_graph.json"
        if graph_json.is_file():
            shutil.copy2(graph_json,dst/"logical_graph.json")
            from cf.ifserver.data.world_data import editable_dir, normalize_with_authored
            graph_payload=json.loads(graph_json.read_text(encoding="utf-8"))
            world_payload=normalize_with_authored(graph_payload,write_canonical=False) if isinstance(graph_payload,dict) else {}
            (dst/"world_data.json").write_text(json.dumps({"ok":True,"world_data":world_payload},ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
        thumbnails=graph_dir/"Thumbnails"
        if thumbnails.is_dir(): shutil.copytree(thumbnails,dst/"Thumbnails",dirs_exist_ok=True)
        active_world_data=editable_dir(alias)
        if active_world_data is None:
            raise RuntimeError(f"No persistent WorldData directory is bound for {alias!r}")
        map_shell=authored_member(active_world_data, "map_shell.json")
        if map_shell.is_file(): shutil.copy2(map_shell,dst/"map_shell.json")
        else: (dst/"map_shell.json").write_text("{}\n",encoding="utf-8")
        from cf.ifserver.assets.asset_management import terrain_world_payload
        terrain_rows=terrain_world_payload(alias,story_id,title)
        (dst/"terrain.json").write_text(json.dumps({"ok":True,"terrain":terrain_rows},ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
        if not (dst/"ifplayer_panels.json").is_file(): (dst/"ifplayer_panels.json").write_text("{}\n",encoding="utf-8")
        vocab_source=authored_member(active_world_data, "vocabulary.json")
        vocab_groups=[]
        if vocab_source.is_file():
            vocab_data=json.loads(vocab_source.read_text(encoding="utf-8")); categories={str(c.get("id","")):str(c.get("name") or c.get("id") or "Vocabulary") for c in vocab_data.get("categories",[]) if isinstance(c,dict)}; grouped={key:[] for key in categories}
            for rec in vocab_data.get("records",{}).values():
                if isinstance(rec,dict): grouped.setdefault(str(rec.get("category") or "word"),[]).append(str(rec.get("name") or ""))
            vocab_groups=[{"name":categories.get(key,key.title()),"count":len(items),"items":sorted(x for x in items if x)} for key,items in grouped.items()]
        (dst/"vocabulary.json").write_text(json.dumps({"ok":True,"groups":vocab_groups},ensure_ascii=False,separators=(",",":"))+"\n",encoding="utf-8")
        (dst/"learnings.json").write_text(json.dumps({"ok":True,"learnings":[],"sources":[]},separators=(",",":"))+"\n",encoding="utf-8")

    # The organized runtime stager writes its shared program under Story/. Frobozz uses the same organized
    # Fixed9 publication root; publish the already-validated start-story program
    # into that Story resource root explicitly. This is the same verified
    # replay product, not a fallback or independently generated command stream.
    shared_program = unified / "Story" / "program.json"
    start_program = unified / "Story" / "stories" / start_alias / "program.json"
    if not start_program.is_file():
        raise RuntimeError(f"Frobozz start-story program is missing: {start_program}")
    shutil.copy2(start_program, shared_program)

    # The shared program must be a valid exact copy of the start-story program.
    # A runnable story may legitimately have no verified replay yet, in which
    # case commands is an empty list and the browser starts interactively.
    shared_program_payload = json.loads(shared_program.read_text(encoding="utf-8")) if shared_program.is_file() else None
    shared_commands = shared_program_payload.get("commands") if isinstance(shared_program_payload, dict) else None
    if not isinstance(shared_commands, list):
        raise RuntimeError(f"Frobozz shared browser program has invalid commands: {shared_program}")
    start_program_payload = json.loads(start_program.read_text(encoding="utf-8")) if start_program.is_file() else None
    start_commands = start_program_payload.get("commands") if isinstance(start_program_payload, dict) else None
    if shared_program_payload != start_program_payload or shared_commands != start_commands:
        raise RuntimeError(f"Frobozz shared browser program does not match start story: {shared_program}")
    print(
        f"[ifplayer frobozz] shared browser Lead program -> {start_alias} "
        f"commands={len(shared_commands)} path={shared_program}",
        flush=True,
    )

    # Project Runtime/Session is presentation scratch. Publish the persistent Project
    # WorldData into the staged browser; never recreate runtime state from Story/Data.
    session_map = unified / "map.json"
    shutil.copy2(editable_map, session_map)
    shutil.copy2(editable_map, unified / "Story" / "frobozz_map.json")
    if not canonical_glb.is_file(): raise RuntimeError(f"Missing Frobozz map GLB: {canonical_glb}")
    shutil.copy2(canonical_glb, unified / "Story" / "frobozz_map.glb")
    bootstrap=unified/"Runtime"/"Engine"/"Play"/"CIFPlayBootstrap.js"
    bootstrap.write_text(
        "window.CINTERFORGE_IF_MODE = 'frobozz';\n"
        "window.CINTERFORGE_IF_RESOURCE_ONLY = true;\n"
        "window.CINTERFORGE_IF_AUTO_PLAY = false;\n"
        "window.CINTERFORGE_IF_CONTROL_PORTS = null;\n"
        + "window.CINTERFORGE_IF_START_GAME = " + json.dumps(start_alias) + ";\n"
        + "window.CINTERFORGE_IF_ACTIVE_GAME = window.CINTERFORGE_IF_ACTIVE_GAME || window.CINTERFORGE_IF_START_GAME;\n"
        + "window.CINTERFORGE_IF_CINTER_GAME = window.CINTERFORGE_IF_CINTER_GAME || window.CINTERFORGE_IF_START_GAME;\n"
        + "window.CINTERFORGE_IF_STORIES = " + json.dumps({a:{"title":stories[a]["title"],"primary_agent":stories[a]["primary_agent"]} for a in stories},ensure_ascii=False,sort_keys=True) + ";\n"
        + "window.CINTERFORGE_IF_PRIMARY_AGENTS = " + json.dumps(PRIMARY_AGENTS,sort_keys=True) + ";\n"
        + "window.CINTERFORGE_IF_BROWSER_STORIES = " + json.dumps(stories,ensure_ascii=False,sort_keys=True) + ";\n"
        + "window.CINTERFORGE_IF_CONTROL_PORT = 0;\n"
        # Frobozz is still an authoring launch on the fixed local IFPlayer host.
        # The common editor runtime probes HOST_BASE before revealing authoring UI;
        # without these values it deliberately classifies the staged editor as an
        # offline/static publication even though the Python host is live.
        + "window.CINTERFORGE_IF_HOST_BASE = window.location.origin;\n"
        + "window.CINTERFORGE_IF_AUTHORING_BASE = window.location.origin;\n"
        + "window.CINTERFORGE_IF_ASSETS_PUBLIC_BASE_URL = " + json.dumps(_runtime_public_asset_base_url()) + ";\n"
        + "window.CINTERFORGE_IF_ZMACHINE_BASE_URL = 'Runtime/Libs/ZMachine/dist/';\n"
        + "window.CINTERFORGE_IF_CODEOSS_AVAILABLE = " + ("true" if codeoss_available else "false") + ";\n",
        encoding="utf-8")

    if no_browser:
        return 0
    server = _start_browser_resource_server(
        unified, first_runtime, alias=start_alias, title=ALIASES[start_alias],
        primary_agent=PRIMARY_AGENTS[start_alias], stage_runtime=False,
        code_workspace_alias="frobozz", embedded=embedded,
    )
    # The Frobozz Project has a CCA Lead story, but Project identity is Frobozz.
    # Keep those identities separate so selecting Frobozz while it is already
    # active is a same-Project navigation, not an endless cca -> frobozz switch.
    server.ifplayer_project_alias = "frobozz"
    if embedded:
        return server
    port=int(server.server_address[1])
    # `Cinter ifplayer frobozz` is an authoring/development launch, just like a
    # single story.  Frobozz changes the story/session model, not the launch
    # surface: open the Editor and let the user enter Test/Play explicitly.
    viewer=unified/"ifeditor.html"
    url=_viewer_url(port,unified,viewer)
    print(f"[ifplayer frobozz] Viewer: {url}",flush=True)
    if not serve_only:
        webbrowser.open(url)
    _start_browser_terminal_prompt(server)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    selected = str(getattr(server, "ifplayer_switch_alias", "") or "").strip()
    if selected:
        print(f"[ifplayer] switching project in existing backend process: frobozz -> {selected} pid={os.getpid()}", flush=True)
        return selected
    return 0


def play_built_project(title: str, *, no_browser: bool = False, validate_only: bool = False) -> int:
    """Serve and open the exact Project/Play artifact from the last successful Build.

    Play is a browser application, not a file:// document.  Even a self-contained
    Project Play closure uses fetch() for Story/Runtime resources, so launching it
    directly from disk breaks the browser security/origin contract.  Serve only
    this Project's Play directory; do not start the authoring host or catalog.
    """
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    repo = _repo_root()
    story = _resolve_launch_story(repo, str(title or "").strip())
    project = project_root_for_story_id(story.story_id)
    play_root = project_game_root(project)
    from cf.ifserver.data.project_source import authoritative_ni_source, verify_source_story_product
    if authoritative_ni_source(project) is not None:
        from cf.build_cinterforge.interactiveFiction.terminal_play import validate
        manifest = play_root / 'manifest.json'
        if not manifest.is_file():
            raise RuntimeError(f'Build the source-backed story before Play: {project}')
        metadata = json.loads(manifest.read_bytes())
        verify_source_story_product(play_root/'Story', identity=metadata.get('source_candidate'), project=project)
        validate(play_root, story.story_id)
    pack_entry = play_root / "index.html"
    if not pack_entry.is_file():
        raise RuntimeError(f"Build the story before Play; Play entry is missing: {pack_entry}")

    if validate_only:
        return 0

    class QuietPlayHandler(SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            print(f"[ifplayer play] {format % args}", flush=True)

    handler = partial(QuietPlayHandler, directory=str(play_root))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = int(server.server_address[1])
    url = f"http://127.0.0.1:{port}/index.html"
    print(f"[ifplayer play] story={story.story_id} root={play_root} url={url}", flush=True)
    if not no_browser and not webbrowser.open(url):
        server.server_close()
        raise RuntimeError(f"Default browser refused built Play entry: {url}")
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    # ``linux`` is a command-line development/runtime harness. Keep it under
    # ifplayer so the same developer entry point can create a clean Linux host and
    # then execute the ordinary ifplayer runtime inside it.
    effective_argv = list(sys.argv[1:] if argv is None else argv)
    if effective_argv and effective_argv[0] == "play-built":
        if len(effective_argv) != 2 or not str(effective_argv[1]).strip():
            raise SystemExit("Usage: ifplayer play-built <title-id>")
        return play_built_project(effective_argv[1])
    if effective_argv and effective_argv[0] == "linux":
        from ..maintenance.linux.linux_runtime import main as linux_main
        return linux_main(effective_argv[1:])

    _start_ifplayer_process_log()

    parser = argparse.ArgumentParser(description="Launch a staged Interactive Fiction title in the CinterForge browser viewer.")
    parser.add_argument("title", nargs="?", default="catalog", help="Short title key, full title, 'list', 'catalog', or 'frobozz' ('all' remains a compatibility alias)")
    parser.add_argument("--no-browser", action="store_true", help="Stage the IF runtime without starting its browser resource server")
    parser.add_argument("--serve-only", action="store_true", help="Start IFPlayer's real browser resource server without opening an external browser")
    parser.add_argument(
        "--solutions",
        action="store_true",
        help="Seed runtime-session solutions.json from Builds/InteractiveFiction/Projects/<STORY-id>/Data/solutions.json for the solved execution test",
    )
    args = parser.parse_args(effective_argv)
    repo = _repo_root()
    from cf.ifserver.data.project_catalog import generate_projects_manifest
    manifest = generate_projects_manifest(publish=False, include_files=False)
    print(f"[ifplayer] Project catalog contains {len(manifest['projects'])} projects", flush=True)
    requested = str(args.title or "").strip()
    if requested.casefold() == "list":
        _print_launch_catalog(repo)
        return 0
    # Project selection is a session change, not a backend-process change. Keep
    # this launcher/PID alive and rebuild only the per-project HTTP session.
    # play()/play_frobozz() return the next alias when /host/select-project asks
    # for another title; 0 means the host was actually shut down.
    first_project = True
    while True:
        # Only the initial standalone launch owns opening the browser. Project
        # switches are initiated by the already-open catalog document, which waits
        # for the replacement legacy standalone host and navigates itself with catalog=skip.
        # Opening a second bare /ifeditor.html here races that navigation and
        # reopens the Project catalog (the historical "click Load twice" bug).
        project_serve_only = args.serve_only or not first_project
        if requested.casefold() in {"catalog", "projects"}:
            result = open_project_catalog(no_browser=args.no_browser, serve_only=project_serve_only)
        elif requested.casefold() in {"frobozz", "all"}:
            ensure_blockbench_for_runtime(repo)
            result = play_frobozz(no_browser=args.no_browser, serve_only=project_serve_only, solutions=args.solutions)
        else:
            ensure_blockbench_for_runtime(repo)
            story = _resolve_launch_story(repo, requested)
            print(f"[ifplayer] title={story.title!r} alias={story.alias!r} requested={requested!r}", flush=True)
            result = play(story.alias, no_browser=args.no_browser, serve_only=project_serve_only, solutions=args.solutions)
        first_project = False
        if not isinstance(result, str) or not result.strip():
            return int(result or 0)
        requested = result.strip()


if __name__ == "__main__":
    raise SystemExit(main())
