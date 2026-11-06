#!/usr/bin/env python3
"""Maintainer-only CinterForge data update pipeline.

Owns source acquisition, Registry generation/image signatures, and RAG rebuilding.
The default durable cache is sibling Builds/Registry/UCReg. It is populated from
remote source providers when missing. The large RawImages warehouse is optional. When present, signature staleness is
detected automatically; when absent, committed signature artifacts are preserved.
This command is not called by ordinary tester setup.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Support direct invocation without depending on the caller's PYTHONPATH.
_CINTERFORGE_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_CINTERFORGE_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_CINTERFORGE_SERVER_ROOT))

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))

import argparse
import hashlib
import json
import os
import platform
import signal
import subprocess
import sys
import zipfile
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def builds_root(repo_root: Path) -> Path:
    """Delegate build-root ownership to the existing CinterIO resolver."""
    from cf.io.CinterIO import cinterforgeBuildsRootPath

    return cinterforgeBuildsRootPath(repo_root)

# Each executed producer owns a full, untruncated console log beside its Builds
# output. Other stages (Templates, MODS, Packs) are owned by Update Assets,
# not this data pipeline; never report them as executed here.
PRODUCER_LOG_DESTINATIONS = {
    "run_acquisition.py": "Acquisition",
    "download_cinterforge_models_v4.py": "Models",
    "build_openclipart_index.py": "Databases/OpenclipartSearch",
    "build_kenney_index.py": "Databases/KenneySearch",
    "build_incompetech_index.py": "Databases/IncompetechSearch",
    "build_heroicons_index.py": "Databases/HeroiconsSearch",
    "build_lucide_index.py": "Databases/LucideSearch",
    "build_polyhaven_index.py": "Databases/PolyhavenSearch",
    "build_data_sources.py": "DataSources",
    "build_craftmaster_server.py": "CraftMaster",
    "validate_minecraft_server.py": "CraftMaster",
    "create_registry.py": "Registry",
    "build_assistant_rags.py": "Assistants",
    "build_all_rags.py": "RAG",
}


def producer_log_directory(command: list[str], cwd: Path) -> Path | None:
    """Return the output-owned diagnostics directory for a producer invocation."""
    if len(command) < 2:
        return None
    script_name = next((Path(arg).name for arg in command[1:] if arg.endswith((".py", ".sh"))), "")
    destination = PRODUCER_LOG_DESTINATIONS.get(script_name)
    if script_name == "compute_producer_input_state.py":
        if "--kind" in command:
            kind_index = command.index("--kind") + 1
            if kind_index < len(command):
                destination = {"registry": "Registry", "rag": "RAG"}.get(command[kind_index])
    if destination is None:
        return None
    return builds_root(cwd) / destination / "Logs"


def run(command: list[str], cwd: Path, *, env: dict[str, str] | None = None) -> dict[str, Any]:
    streamed_command = list(command)
    if streamed_command and Path(streamed_command[0]).resolve() == Path(sys.executable).resolve():
        if len(streamed_command) < 2 or streamed_command[1] != "-u":
            streamed_command.insert(1, "-u")
    print(f"[update_data] run: {' '.join(streamed_command)}", flush=True)
    popen_kwargs: dict[str, Any] = {}
    if os.name == "nt":
        # Put each update stage in its own console process group.  The parent
        # then owns Ctrl-C propagation and can wait for the child traversal to
        # finish its atomic interrupt checkpoint instead of both processes
        # unwinding independently.
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True
    process = subprocess.Popen(
        streamed_command,
        cwd=cwd,
        text=True,
        # Producer output may contain filenames or tool diagnostics encoded
        # differently from the host console locale (especially on Windows).
        # A decode error must not abort the parent while the producer runs.
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=1,
        env=env,
        **popen_kwargs,
    )
    tail: deque[str] = deque()
    log_directory = producer_log_directory(streamed_command, cwd)
    log_path: Path | None = None
    log_stream = None
    if log_directory is not None:
        log_directory.mkdir(parents=True, exist_ok=True)
        script_name = next((Path(arg).stem for arg in streamed_command[1:] if arg.endswith((".py", ".sh"))), "producer")
        run_suffix = "_check_ready" if "--check-ready" in streamed_command else ""
        if "--kind" in streamed_command:
            run_suffix += "_" + streamed_command[streamed_command.index("--kind") + 1]
        log_path = log_directory / f"{script_name}{run_suffix}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.log"
        log_stream = log_path.open("w", encoding="utf-8")
        log_stream.write(f"COMMAND: {' '.join(streamed_command)}\n\n")
    tail_size = 0

    def consume_line(line: str) -> None:
        nonlocal tail_size
        print(line, end="", flush=True)
        if log_stream is not None:
            log_stream.write(line)
        tail.append(line)
        tail_size += len(line)
        while tail and tail_size > 8000:
            tail_size -= len(tail.popleft())

    def forward_interrupt() -> None:
        print(
            f"[update_data] interrupt received; forwarding to active child pid={process.pid} and waiting for checkpoint",
            flush=True,
        )
        if process.poll() is not None:
            return
        if os.name == "nt":
            ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None)
            if ctrl_break is None:
                raise RuntimeError("Windows CTRL_BREAK_EVENT is unavailable; cannot safely forward Ctrl-C")
            process.send_signal(ctrl_break)
        else:
            os.killpg(process.pid, signal.SIGINT)

    assert process.stdout is not None
    interrupted = False
    try:
        for line in process.stdout:
            consume_line(line)
    except KeyboardInterrupt:
        interrupted = True
        forward_interrupt()
        # Drain the child's remaining output while it handles SIGINT.  In
        # particular this preserves the traversal's reason=interrupt checkpoint
        # line and, more importantly, keeps this parent alive until the child
        # has atomically replaced its persistent state.
        try:
            for line in process.stdout:
                consume_line(line)
        except KeyboardInterrupt:
            # A second Ctrl-C is not allowed to silently abandon the child.
            # Forward it again and continue waiting for the process to exit.
            forward_interrupt()
    returncode = process.wait()
    if log_stream is not None:
        log_stream.write(f"\nEXIT CODE: {returncode}\n")
        log_stream.close()
    if interrupted and returncode == 0:
        # A child may intentionally translate SIGINT into a clean shutdown.
        # The update-data pipeline itself was still interrupted, so stop the
        # remaining stages after the child has checkpointed.
        returncode = 130
    return {
        "ok": returncode == 0,
        "returncode": returncode,
        "interrupted": bool(interrupted),
        "command": streamed_command,
        "stdout": "".join(tail)[-8000:],
        "stderr": "",
        "log_path": str(log_path) if log_path is not None else None,
    }


def validate_pipeline_sources(script_dir: Path) -> None:
    """Fail once, before maintenance work, if the checked-in producer closure is incomplete."""
    required = (
        script_dir / "acquisition" / "run_acquisition.py",
        script_dir / "interactiveFiction/build_if_collaboration.py",
        script_dir / "craftmaster/build_craftmaster_server.py",
        script_dir / "craftmaster/validate_minecraft_server.py",
        script_dir / "runtime/pin_ifplayer_browser_libs.py",
        script_dir / "runtime/external_frontend_libs.py",
        script_dir / "runtime/frontend_dependency_audit.py",
        script_dir / "runtime/client_vendor.py",
        script_dir / "interactiveFiction/update_interactive_fiction.py",
        script_dir / "interactiveFiction/update_interactive_fiction_solutions.py",
        script_dir / "interactiveFiction/stage_if_story_products.py",
        script_dir / "interactiveFiction/build_if_packs.py",
        script_dir.parents[2] / "CinterForgePlugins" / "RAG" / "build_assistant_rags.py",
        script_dir / "registry" / "create_registry.py",
        script_dir.parents[2] / "CinterForgePlugins" / "RAG" / "build_all_rags.py",
        script_dir / "orchestration/compute_producer_input_state.py",
        script_dir.parents[2] / "CinterForgeOS" / "build" / "creativeSuite" / "shared" / "model_pipeline.py",
        script_dir / "indexing" / "media_index_common.py",
        script_dir / "runtime/developer_runtime_bundle.py",
        script_dir / "runtime/third_party_web_tools.py",
        script_dir / "interactiveFiction/build_if_inform_toolchain.py",
        script_dir / "interactiveFiction/build_if_product_bundle.py",
        script_dir / "indexing" / "build_openclipart_index.py",
        script_dir / "indexing" / "build_kenney_index.py",
        script_dir / "indexing" / "build_incompetech_index.py",
        script_dir / "indexing" / "build_heroicons_index.py",
        script_dir / "indexing" / "build_lucide_index.py",
        script_dir / "indexing" / "build_polyhaven_index.py",
        script_dir / "dataSources" / "build_data_sources.py",
        script_dir / "input" / "Asset Libraries.csv",
        script_dir / "dataSources" / "data_sources_server.py",
    )
    missing = [path for path in required if not path.is_file()]
    if missing:
        rendered = "\n".join(f"  - {path}" for path in missing)
        raise RuntimeError(
            "update-data source closure is incomplete; restore the missing checked-in producer files before running maintenance:\n"
            + rendered
        )


def registry_source_files(source_root: Path) -> list[Path]:
    """Return authoritative Registry inputs, excluding generated/image warehouses."""
    if not source_root.is_dir():
        return []
    excluded = {"RawImages", "Registry", "__pycache__", ".git", ".svn"}
    return [
        path for path in source_root.rglob("*")
        if path.is_file()
        and path.name not in {".DS_Store", "Thumbs.db"}
        and not any(part in excluded for part in path.relative_to(source_root).parts[:-1])
    ]


def main(argv: list[str] | None = None) -> int:
    script_dir = Path(__file__).resolve().parent.parent
    validate_pipeline_sources(script_dir)
    default_repo = script_dir.parents[2]
    parser = argparse.ArgumentParser(description="Update CinterForge source data, Registry, signatures, and RAGs.")
    parser.add_argument("--repo-root", type=Path, default=default_repo)
    parser.add_argument("--force-acquisition", action="store_true")
    parser.add_argument("--offline-acquisition", action="store_true", help="Use preflight-seeded raw acquisition downloads only; never access the network.")
    parser.add_argument("--linux", action="store_true", help="Run the Linux-portable IFPlayer update-data acceptance slice.")
    parser.add_argument("--skip-interactive-fiction", action="store_true", help="Skip curated Interactive Fiction acquisition and STORY card generation.")
    parser.add_argument("--force-interactive-fiction", action="store_true", help="Redownload curated Interactive Fiction artifacts/covers and rebuild STORY cards.")
    parser.add_argument(
        "--zmachine-backend", choices=("bocfel", "javascript", "both"), default="javascript",
        help="Interactive Fiction VM acceptance backend. Default: javascript; use bocfel for the reference fallback.",
    )
    parser.add_argument(
        "--blockbench-override", "--skip-blockbench",
        dest="blockbench_override",
        action="store_true",
        help="Override Blockbench maintenance for this run: do not bootstrap, refresh, or restage Blockbench. Off by default.",
    )
    parser.add_argument(
        "--codeoss-override", "--skip-codeoss",
        dest="codeoss_override",
        action="store_true",
        help="Reuse an existing staged Code - OSS runtime while still running its browser acceptance.",
    )
    parser.add_argument("--skip-registry", action="store_true")
    parser.add_argument("--skip-acquisition", action="store_true")
    parser.add_argument("--prepare-builtin-models", action="store_true",
                        help="Prepare persistent Steam BuiltIn models and the card-owned Pleias Q4 even when general acquisition is skipped.")
    parser.add_argument("--skip-rags", action="store_true")
    parser.add_argument("--skip-auxiliary-data", action="store_true", help="Skip external media-provider database indexes and Data Sources catalog for targeted Registry/RAG maintenance.")
    parser.add_argument("--rag-topics", nargs="+", choices=("minecraft", "magic", "yugioh", "pokemon", "cinter", "cinter"))
    parser.add_argument("--registry-max-cards", type=int, default=0)
    parser.add_argument("--registry-source-root", type=Path, help="Durable UCReg cache/warehouse; defaults to sibling Builds/Registry/UCReg")
    parser.add_argument("--update-image-signatures", action="store_true", help="Maintenance override: force signature rebuild. Normal runs detect RawImages automatically.")
    parser.add_argument("--update-card-images", action="store_true", help="Download/canonicalize missing registry card images before rebuilding signatures. Off by default.")
    parser.add_argument("--force-registry", action="store_true", help="Run Registry generation even when its local producer inputs and required outputs are unchanged.")
    parser.add_argument("--force-rags", action="store_true", help="Run all RAG topic checks even when their aggregate producer inputs and required outputs are unchanged.")
    args = parser.parse_args(argv)

    repo_root = args.repo_root.expanduser().resolve()
    # An incorrect --repo-root otherwise creates dirty state in an unrelated
    # sibling Builds directory before the first producer has even started.
    expected_repo_root = script_dir.parents[2].resolve()
    if repo_root != expected_repo_root:
        parser.error(
            f"--repo-root must identify the current CinterForge checkout "
            f"({expected_repo_root}); received {repo_root}"
        )
    python = sys.executable
    steps: list[dict[str, Any]] = []
    from cf.io.CinterIO import cinterforgeRegistrySourcePath
    registry_source_root = (args.registry_source_root.expanduser().resolve()
                            if args.registry_source_root else cinterforgeRegistrySourcePath(repo_root))

    # BuiltIn is persistent Steam application data, not a generated DLC asset.
    # Install it independently, before database, RAG or other producers
    # that may fail because of unavailable external services.
    if args.prepare_builtin_models or not args.skip_acquisition:
        builtin_command = [
            python,
            str(script_dir.parents[2] / "CinterForgeOS" / "build" / "creativeSuite" / "shared" / "model_pipeline.py"),
            "prepare-builtins",
            "--builds",
            str(builds_root(repo_root)),
        ]
        result = run(builtin_command, repo_root)
        steps.append({**result, "stage": "steam-builtin-models"})
        if not result["ok"]:
            return finish(repo_root, steps)

    # The single card-owned model is a separate Builds artifact. Prepare it
    # before optional RAG/cloud producers can interrupt --update-data.
    if args.prepare_builtin_models or not args.skip_acquisition:
        card_model_command = [
            python,
            str(script_dir.parents[2] / "CinterForgeOS" / "build" / "creativeSuite" / "shared" / "model_pipeline.py"),
            "prepare",
            "--builds",
            str(builds_root(repo_root)),
        ]
        result = run(card_model_command, repo_root)
        steps.append({**result, "stage": "cinter-card-pleias-q4"})
        if not result["ok"]:
            return finish(repo_root, steps)

    if not args.skip_auxiliary_data:
        # Creative Suite toolchains, native applications, and guest smoke tests
        # are owned by the public Cinter setup/build/stage/test lifecycle.
        # Data maintenance only produces independent provider search databases.
        # Provider-owned media indexes follow the same independent producer pattern
        # as PD12M, Objaverse, and Mixamo. Keep each provider responsible for its
        # own acquisition/normalization and validate its finished database here.
        for media_provider in ("openclipart", "kenney", "incompetech", "heroicons", "lucide", "polyhaven"):
            media_builder = script_dir / "indexing" / f"build_{media_provider}_index.py"
            result = run([python, str(media_builder)], repo_root)
            steps.append({**result, "stage": f"{media_provider}-search-index"})
            if not result["ok"]:
                return finish(repo_root, steps)
            ready_result = run([python, str(media_builder), "--check-ready"], repo_root)
            steps.append({**ready_result, "stage": f"{media_provider}-search-index-readiness"})
            if not ready_result["ok"]:
                return finish(repo_root, steps)

        data_sources = script_dir / "dataSources" / "build_data_sources.py"
        result = run([python, str(data_sources), "--repo-root", str(repo_root)], repo_root)
        steps.append({**result, "stage": "data-sources"})
        if not result["ok"]:
            return finish(repo_root, steps)

    if not args.skip_acquisition:
        acquisition = script_dir / "acquisition" / "run_acquisition.py"
        command = [python, str(acquisition), "--repo-root", str(repo_root)]
        if args.force_acquisition:
            command.append("--force")
        if args.offline_acquisition:
            command.append("--offline")
        steps.append(run(command, repo_root))
        if not steps[-1]["ok"]:
            return finish(repo_root, steps)

    # Build-owned infrastructure is prepared before IF content generation so all
    # downstream product staging sees the canonical organized Builds layout.
    collaboration = script_dir / "interactiveFiction/build_if_collaboration.py"
    prebuilt_linux_collab = builds_root(repo_root) / "InteractiveFiction/Collaboration/linux-x64/CinterCollabServer"
    if args.linux and prebuilt_linux_collab.is_file():
        collaboration_command = [python, str(collaboration), "--repo-root", str(repo_root), "--stage-prebuilt-linux"]
    else:
        collaboration_command = [python, str(collaboration), "--repo-root", str(repo_root), "--target", "all"]
    result = run(collaboration_command, repo_root)
    steps.append({**result, "stage": "interactive-fiction-collaboration"})
    if not result["ok"]:
        return finish(repo_root, steps)

    # Dedicated server acquisition and Bedrock/Rosetta smoke are CFOS LinuxKit
    # Test responsibilities, never side effects of generating Registry/RAG data.

    if not args.skip_interactive_fiction:
        # Build the complete authoritative browser-library surface first.  Finished
        # producer outputs land in static/Code/Libs; only after that surface passes
        # the dependency audit do we materialize the player-only Runtime/Libs subset.
        # Product staging and launch copy/use that Fixed9 runtime closure as-is.
        pin_browser_libs = script_dir / "runtime/pin_ifplayer_browser_libs.py"
        result = run([python, str(pin_browser_libs), "--repo-root", str(repo_root)], repo_root)
        steps.append({**result, "stage": "frontend-libs-babylon"})
        if not result["ok"]:
            return finish(repo_root, steps)

        external_frontend_libs = script_dir / "runtime/external_frontend_libs.py"
        result = run([python, str(external_frontend_libs), "--repo-root", str(repo_root)], repo_root)
        steps.append({**result, "stage": "frontend-libs-authoritative"})
        if not result["ok"]:
            return finish(repo_root, steps)

        frontend_audit = script_dir / "runtime/frontend_dependency_audit.py"
        result = run([python, str(frontend_audit), "--repo-root", str(repo_root)], repo_root)
        steps.append({**result, "stage": "frontend-libs-audit"})
        if not result["ok"]:
            return finish(repo_root, steps)

        result = run([python, str(external_frontend_libs), "--repo-root", str(repo_root), "--runtime-only"], repo_root)
        steps.append({**result, "stage": "ifplayer-runtime-libs"})
        if not result["ok"]:
            return finish(repo_root, steps)

        # Checked-in compressed client libraries are the durable consumer boundary.
        # Expand them into build-owned Web roots before IF maintenance/acceptance;
        # no Git/npm/Node producer is needed on consumer or Linux acceptance paths.
        vendor_script = script_dir / "runtime/client_vendor.py"
        vendor_root = repo_root / "CinterForgeWebApp/static/Code/Libs/CinterForgeVendor"
        for tool in ("Blockbench", "CodeOSS"):
            archive = vendor_root / f"{tool}.cflib"
            web_marker = (builds_root(repo_root) / "InteractiveFiction" / tool / "Web" /
                          ("index.html" if tool == "Blockbench" else "out/vs/code/browser/workbench/workbench.html"))
            if archive.is_file() and (args.linux or not web_marker.is_file()):
                result = run([python, str(vendor_script), "--repo-root", str(repo_root), "--install", tool], repo_root)
                steps.append({**result, "stage": f"client-vendor-{tool.lower()}"})
                if not result["ok"]:
                    return finish(repo_root, steps)
        interactive_fiction = script_dir / "interactiveFiction/update_interactive_fiction.py"
        command = [python, str(interactive_fiction), "--repo-root", str(repo_root)]
        command.extend(["--zmachine-backend", args.zmachine_backend])
        if args.force_interactive_fiction:
            command.append("--force")
        prebuilt_blockbench = builds_root(repo_root) / "InteractiveFiction/Blockbench/Web/index.html"
        if args.blockbench_override or (args.linux and prebuilt_blockbench.is_file()):
            command.append("--blockbench-override")
        prebuilt_codeoss = builds_root(repo_root) / "InteractiveFiction/CodeOSS/Web/out/vs/code/browser/workbench/workbench.html"
        if args.codeoss_override or (args.linux and prebuilt_codeoss.is_file()):
            command.append("--codeoss-override")
        if args.linux:
            command.append("--linux")
        internal_env = os.environ.copy()
        internal_env["CINTERFORGE_UPDATE_DATA_PIPELINE"] = "1"
        if_tool_bin = builds_root(repo_root) / "InteractiveFiction" / "Tools" / "bin"
        internal_env["CINTERFORGE_IF_TOOL_BIN"] = str(if_tool_bin)
        internal_env["PATH"] = str(if_tool_bin) + os.pathsep + internal_env.get("PATH", "")
        result = run(command, repo_root, env=internal_env)
        steps.append({**result, "stage": "interactive-fiction"})
        if result.get("interrupted") and int(result.get("returncode") or 0) == 130:
            print(
                "[update_data] Interactive Fiction traversal checkpointed and update-data was interrupted; "
                "stopping remaining stages.",
                flush=True,
            )
            return finish(repo_root, steps, interrupted=True)
        if not result["ok"]:
            return finish(repo_root, steps)

        if args.linux:
            print("[update_data] Linux IFPlayer acceptance slice complete; skipping story solution/Registry/RAG producers.", flush=True)
            return finish(repo_root, steps)

        # Deterministic IF Solution acceptance test.  Acquisition/staging above
        # prepares the five curated titles across four story families; this stage then imports the proven
        # one-command-per-line bootstrap streams and replays every one from a
        # clean VM.  A single failure aborts --update-data before Registry/RAG
        # work so a maintainer can never publish data while the canonical IF
        # replay baseline is broken.
        solution_validator = script_dir / "interactiveFiction/update_interactive_fiction_solutions.py"
        # Solution replay uses the same selected production-maintenance backend.
        # "both" keeps the corpus dual-smoke behavior while the deterministic
        # Solution gate runs on JavaScript, the new default production backend.
        solution_backend = "javascript" if args.zmachine_backend == "both" else args.zmachine_backend
        solution_command = [python, str(solution_validator), "--repo-root", str(repo_root),
                            "--zmachine-backend", solution_backend]
        if args.force_interactive_fiction:
            solution_command.append("--force")
        solution_result = run(solution_command, repo_root, env=internal_env)
        steps.append({**solution_result, "stage": "interactive-fiction-solutions"})
        if not solution_result["ok"]:
            return finish(repo_root, steps)

        story_product_stager = script_dir / "interactiveFiction/stage_if_story_products.py"
        stage_result = run([python, str(story_product_stager), "--repo-root", str(repo_root)], repo_root, env=internal_env)
        steps.append({**stage_result, "stage": "interactive-fiction-story-products"})
        if not stage_result["ok"]:
            return finish(repo_root, steps)

        pack_builder = script_dir / "interactiveFiction/build_if_packs.py"
        pack_result = run([python, str(pack_builder), "--repo-root", str(repo_root)], repo_root, env=internal_env)
        steps.append({**pack_result, "stage": "interactive-fiction-packs"})
        if not pack_result["ok"]:
            return finish(repo_root, steps)

    state_tool = script_dir / "orchestration/compute_producer_input_state.py"

    if not args.skip_registry:
        # Registry source data is an optional maintainer dataset.  Developers who
        # do not have the UCReg warehouse (for example a fresh collaborator
        # machine) must still be able to complete update-data for IFPlayer and
        # the rest of CinterForge.  Do not confuse a missing dataset with a
        # broken dataset: once any authoritative source files are present, the
        # normal Registry producer runs and any error remains fatal.
        registry_inputs = registry_source_files(registry_source_root)
        if not registry_inputs:
            reason = f"Registry source data not installed: {registry_source_root}"
            print(f"[update_data] [SKIPPED] Registry: {reason}", flush=True)
            steps.append({
                "ok": True, "returncode": 0, "command": [], "stdout": "", "stderr": "",
                "stage": "registry", "dirty": False, "skipped": True, "optional": True,
                "status": "skipped", "reason": reason,
            })
        else:
            state_dir = builds_root(repo_root) / "Intermediates" / "Dirty" / "Registry"
            current_state = state_dir / "current_inputs.json"
            applied_state = state_dir / "applied_inputs.json"
            state_command = [python, str(state_tool), "--repo-root", str(repo_root), "--kind", "registry",
                             "--source-root", str(registry_source_root), "--output", str(current_state)]
            state_result = run(state_command, repo_root)
            steps.append({**state_result, "stage": "registry-input-check"})
            if not state_result["ok"]:
                return finish(repo_root, steps)
            current = json.loads(current_state.read_text(encoding="utf-8"))
            applied = json.loads(applied_state.read_text(encoding="utf-8")) if applied_state.is_file() else {}
            force_registry = args.force_registry or args.update_image_signatures or args.update_card_images or args.registry_max_cards > 0
            registry_dirty = force_registry or not current.get("outputs_complete") or current.get("digest") != applied.get("digest")
            if registry_dirty:
                registry = script_dir / "registry" / "create_registry.py"
                command = [python, str(registry), "--no-upload", "True", "--source-root", str(registry_source_root)]
                if args.registry_max_cards > 0:
                    command.extend(["--max-cards", str(args.registry_max_cards)])
                if args.update_image_signatures:
                    command.extend(["--update-image-signatures", "True"])
                if args.update_card_images:
                    command.extend(["--update_downloaded_images", "True", "--update-image-signatures", "True"])
                result = run(command, repo_root)
                steps.append({**result, "stage": "registry", "dirty": True})
                if not result["ok"]:
                    return finish(repo_root, steps)
                refreshed = run(state_command, repo_root)
                steps.append({**refreshed, "stage": "registry-input-record"})
                if not refreshed["ok"]:
                    return finish(repo_root, steps)
                applied_state.parent.mkdir(parents=True, exist_ok=True)
                applied_state.write_text(current_state.read_text(encoding="utf-8"), encoding="utf-8")
                print("[update_data] Registry inputs changed or outputs were incomplete; Registry generation completed.", flush=True)
            else:
                print("[update_data] Registry inputs unchanged and required outputs are complete; skipped Registry generation.", flush=True)
                steps.append({"ok": True, "returncode": 0, "command": [], "stdout": "", "stderr": "",
                              "stage": "registry", "dirty": False, "skipped": True})
    if not args.skip_rags:
        # Always perform the lightweight Assistant source refresh first. This
        # conditionally checks remote URLs (ETag/Last-Modified), scans local
        # Editable workbook sources, and rewrites Data/RAG only from authoritative
        # inputs. The subsequent producer-state comparison decides whether the
        # shared topic pipeline and downstream assets are dirty.
        assistant_rag = repo_root / "CinterForgePlugins" / "RAG" / "build_assistant_rags.py"
        assistant_result = run([python, str(assistant_rag), "--repo-root", str(repo_root)], repo_root)
        assistant_step = {**assistant_result, "stage": "assistant-rag-source-refresh"}
        if assistant_result["ok"]:
            assistant_report_path = builds_root(repo_root) / "Intermediates" / "RAG" / "assistant_rag_build_report.json"
            if assistant_report_path.is_file():
                assistant_report = json.loads(assistant_report_path.read_text(encoding="utf-8"))
                assistant_step["deferred_sources"] = assistant_report.get("deferred", [])
        steps.append(assistant_step)
        if not assistant_result["ok"]:
            return finish(repo_root, steps)

        state_dir = builds_root(repo_root) / "Intermediates" / "Dirty" / "RAG"
        current_state = state_dir / "current_inputs.json"
        applied_state = state_dir / "applied_inputs.json"
        state_command = [python, str(state_tool), "--repo-root", str(repo_root), "--kind", "rag",
                         "--output", str(current_state)]
        state_result = run(state_command, repo_root)
        steps.append({**state_result, "stage": "rag-input-check"})
        if not state_result["ok"]:
            return finish(repo_root, steps)
        current = json.loads(current_state.read_text(encoding="utf-8"))
        applied = json.loads(applied_state.read_text(encoding="utf-8")) if applied_state.is_file() else {}
        aggregate_dirty = (
            args.force_rags
            or bool(args.rag_topics)
            or not current.get("outputs_complete")
            or current.get("digest") != applied.get("digest")
        )

        # Always run the topic pipeline. build_all_rags.py owns the authoritative
        # per-topic fingerprints and cheaply skips topics whose inputs are clean.
        # The aggregate producer fingerprint is useful for reporting and downstream
        # invalidation, but it must not prevent those finer-grained checks from
        # running. Otherwise a source known only to a topic fingerprint can change
        # while the entire RAG stage is incorrectly skipped.
        rag = repo_root / "CinterForgePlugins" / "RAG" / "build_all_rags.py"
        command = [
            python,
            str(rag),
            "--repo-root",
            str(repo_root),
            "--output-root",
            str(builds_root(repo_root) / "Intermediates" / "RAG"),
        ]
        if args.force_rags:
            command.append("--force-refresh")
        if args.rag_topics:
            command.extend(["--topics", *args.rag_topics])
        # Acquisition and Registry maintenance run earlier in this invocation.
        # Inspect the current warehouse, not its pre-acquisition state, before
        # deciding whether registry-backed RAG topics can be built.
        if not registry_source_files(registry_source_root):
            command.append("--skip-registry-topics")
            print(
                "[update_data] Registry source is not installed; preserving existing/published "
                "Magic, Yu-Gi-Oh!, and Pokémon RAG corpora.",
                flush=True,
            )

        if aggregate_dirty:
            print(
                "[update_data] Aggregate RAG state is dirty; checking authoritative per-topic fingerprints.",
                flush=True,
            )
        else:
            print(
                "[update_data] Aggregate RAG state is clean; still checking authoritative per-topic fingerprints.",
                flush=True,
            )

        result = run(command, repo_root)
        steps.append({**result, "stage": "rags", "dirty": aggregate_dirty})
        if not result["ok"]:
            return finish(repo_root, steps)

        refreshed = run(state_command, repo_root)
        steps.append({**refreshed, "stage": "rag-input-record"})
        if not refreshed["ok"]:
            return finish(repo_root, steps)

        applied_state.parent.mkdir(parents=True, exist_ok=True)
        applied_state.write_text(current_state.read_text(encoding="utf-8"), encoding="utf-8")
        print(
            "[update_data] Per-topic RAG fingerprint check completed; dirty topics were rebuilt and clean topics were skipped.",
            flush=True,
        )
    return finish(repo_root, steps)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _distribution_readiness(repo_root: Path, steps: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Validate the finished producer outputs that Publish/consumer Setup depend on."""
    checks: list[dict[str, Any]] = []
    steps = steps or []

    def file_check(name: str, path: Path, *, publish_surface: str) -> None:
        ok = path.is_file() and path.stat().st_size > 0
        item: dict[str, Any] = {
            "name": name,
            "ok": ok,
            "path": str(path),
            "publish_surface": publish_surface,
        }
        if ok:
            item["size"] = path.stat().st_size
            item["sha256"] = _sha256(path)
        else:
            item["error"] = "required file is missing or empty"
        checks.append(item)

    def dir_check(name: str, path: Path, required: tuple[str, ...], *, publish_surface: str) -> None:
        missing = [rel for rel in required if not (path / rel).is_file()]
        checks.append({
            "name": name,
            "ok": path.is_dir() and not missing,
            "path": str(path),
            "publish_surface": publish_surface,
            "required": list(required),
            "missing": missing,
        })

    if_root = builds_root(repo_root) / "InteractiveFiction"
    dir_check("Code-OSS Web runtime", if_root / "CodeOSS" / "Web", (
        "out/vs/code/browser/workbench/workbench.html", "product.json",
    ), publish_surface="third-party-web-tools")
    dir_check("Blockbench Web runtime", if_root / "Blockbench" / "Web", (
        "index.html", "dist/bundle.js",
    ), publish_surface="third-party-web-tools")
    dir_check("Bocfel / Z-machine runtime", if_root / "Bocfel" / "Web", (
        "bocfel.js", "bocfel.wasm", "asyncglk.js",
    ), publish_surface="third-party-web-tools")
    dir_check("Graphviz WASM", if_root / "GraphViz" / "Web", ("package.json",),
              publish_surface="third-party-web-tools")
    tools_root = if_root / "Tools"
    if platform.system() == "Darwin" and platform.machine().lower() == "arm64":
        # update-data is the producer for the published developer runtime. Stage
        # the complete native Inform installation before validating/publishing it.
        # Merely finding /Applications/Inform.app during IF maintenance is not
        # enough: MAC-BUILDER consumes the copy under Builds/InteractiveFiction/Tools.
        try:
            from interactiveFiction.build_if_inform_toolchain import build as build_inform_toolchain
            build_inform_toolchain(repo_root, require_inform7=True)
        except Exception as exc:
            checks.append({
                "name": "Inform compiler / Mac developer runtime",
                "ok": False,
                "path": str(tools_root),
                "publish_surface": "developer-runtime",
                "error": f"{type(exc).__name__}: {exc}",
            })
        else:
            # The expanded Darwin developer-runtime publishes the complete native IF
            # toolchain, not merely its manifests.  Validate the exact consumer
            # contract here so update-data cannot report READY for an artifact that
            # MAC-BUILDER will reject after downloading it.
            from runtime.developer_runtime_bundle import _find_mac_inform_components

            dot = tools_root / "bin" / "dot"
            inform_home = tools_root / "Inform7"
            inform7, inform6, internal = _find_mac_inform_components(inform_home)
            missing_native: list[str] = []
            if not dot.is_file() or not os.access(dot, os.X_OK):
                missing_native.append("bin/dot (executable)")
            if inform7 is None or not os.access(inform7, os.X_OK):
                missing_native.append("Inform7/**/inform7|ni (executable)")
            if inform6 is None or not os.access(inform6, os.X_OK):
                missing_native.append("Inform7/**/inform6 (executable)")
            if internal is None:
                missing_native.append("Inform7/**/Internal")
            for required_manifest in ("manifest.json", "Inform/inform.json"):
                if not (tools_root / required_manifest).is_file():
                    missing_native.append(required_manifest)
            checks.append({
                "name": "Inform compiler / Mac developer runtime",
                "ok": tools_root.is_dir() and not missing_native,
                "path": str(tools_root),
                "publish_surface": "developer-runtime",
                "required": [
                    "manifest.json",
                    "Inform/inform.json",
                    "bin/dot (executable)",
                    "Inform7/**/inform7|ni (executable)",
                    "Inform7/**/inform6 (executable)",
                    "Inform7/**/Internal",
                ],
                "missing": missing_native,
            })
    else:
        dir_check("Inform compiler", tools_root, ("manifest.json", "Inform/inform.json"),
                  publish_surface="developer-runtime")
    dir_check("CraftMaster server/bootstrap", builds_root(repo_root) / "CraftMaster" / "Server", ("server.json",),
              publish_surface="developer-runtime")
    # The Starter Pack product manifest is intentionally refreshed by Publish.
    # update-data must validate the actual staged product closure, not require a
    # Publish-generated metadata file to exist already.
    # build_if_packs publishes the editor-capable Starter Pack to the canonical
    # generated IF intermediate and each runnable story Pack to its owning
    # Projects/STORY-*/Play directory.  Builds/InteractiveFiction/Packs is a
    # retired layout and must not be used as distribution-readiness authority.
    starter_root = if_root / "Intermediates" / "Interactive Fiction Starter Pack"
    try:
        from interactiveFiction.build_if_product_bundle import validate as validate_starter_pack
        starter_payload = validate_starter_pack(starter_root)
        checks.append({
            "name": "Interactive Fiction Starter Pack",
            "ok": True,
            "path": str(starter_root),
            "publish_surface": "interactive-fiction-product",
            "validation": "build_if_product_bundle.validate",
            "product": starter_payload,
        })
    except Exception as exc:
        checks.append({
            "name": "Interactive Fiction Starter Pack",
            "ok": False,
            "path": str(starter_root),
            "publish_surface": "interactive-fiction-product",
            "validation": "build_if_product_bundle.validate",
            "error": f"{type(exc).__name__}: {exc}",
        })

    projects = if_root / "Projects"
    story_dirs = sorted(
        (
            project / "Play"
            for project in projects.glob("STORY-*")
            if project.is_dir() and (project / "Play").is_dir()
        ),
        key=lambda p: p.parent.name.casefold(),
    ) if projects.is_dir() else []
    invalid_story_packs = [
        play.parent.name
        for play in story_dirs
        if not (play / "index.html").is_file()
        or not all((play / name).is_dir() for name in ("Runtime", "Story", "Style", "Media"))
    ]
    checks.append({
        "name": "Individual IF story Packs",
        "ok": bool(story_dirs) and not invalid_story_packs,
        "path": str(projects),
        "publish_surface": "interactive-fiction-story-packs",
        "count": len(story_dirs),
        "packs": [play.parent.name for play in story_dirs],
        **(
            {"error": f"incomplete project-owned Play closures: {invalid_story_packs}"}
            if invalid_story_packs
            else ({} if story_dirs else {"error": "no project-owned story Play closures were staged"})
        ),
    })

    registry_steps = [step for step in steps if step.get("stage") == "registry"]
    if registry_steps:
        registry_step = registry_steps[-1]
        if registry_step.get("skipped") and registry_step.get("optional"):
            checks.append({
                "name": "Registry", "ok": True, "status": "skipped", "optional": True,
                "reason": str(registry_step.get("reason") or "Registry source data not installed"),
                "publish_surface": "registry",
            })
        else:
            checks.append({
                "name": "Registry", "ok": bool(registry_step.get("ok")), "status": "ok" if registry_step.get("ok") else "failed",
                "path": str(builds_root(repo_root) / "Registry" / "Output"), "publish_surface": "registry",
            })

    # Validate the expanded developer-runtime publication tree.  Do not create
    # the former ~1.3 GB monolithic CinterForgeDeveloperRuntime.zip.
    try:
        from runtime.developer_runtime_bundle import prepare_directory as prepare_dev
        dev_dir=builds_root(repo_root) / "Intermediates/Publish/DeveloperRuntimeExpanded"; result=prepare_dev(repo_root,dev_dir)
        checks.append({"name":"Developer runtime expanded publish tree","ok":True,"path":str(dev_dir),"publish_surface":"developer-runtime","roots":result.get("roots",[])})
    except Exception as exc:
        checks.append({"name":"Developer runtime expanded publish tree","ok":False,"path":str(builds_root(repo_root) / "Intermediates/Publish/DeveloperRuntimeExpanded"),"publish_surface":"developer-runtime","error":f"{type(exc).__name__}: {exc}"})

    try:
        from runtime.third_party_web_tools import prepare_archives as prepare_web_archives
        web_dir = if_root / "ToolBundles" / "ThirdPartyWebTools"
        results = prepare_web_archives(repo_root, web_dir)
        for tool_name, result in sorted(results.items()):
            web_archive = Path(result["archive"])
            checks.append({"name": f"{tool_name} Web runtime publish archive", "ok": True, "path": str(web_archive),
                           "publish_surface": f"third-party-web-tools/{tool_name}", "size": web_archive.stat().st_size,
                           "sha256": result.get("sha256") or _sha256(web_archive)})
    except Exception as exc:
        checks.append({"name": "Third-party Web runtime publish archive", "ok": False,
                       "path": str(if_root / "ToolBundles"), "publish_surface": "third-party-web-tools",
                       "error": f"{type(exc).__name__}: {exc}"})
    return checks


def _print_readiness(checks: list[dict[str, Any]], ready: bool) -> None:
    print("[update_data] ===== DISTRIBUTION READINESS =====", flush=True)
    for item in checks:
        status = "SKIPPED" if item.get("status") == "skipped" else ("OK" if item.get("ok") else "FAIL")
        detail = item.get("reason") or item.get("error") or item.get("path") or ""
        print(f"[update_data] [{status}] {item.get('name')}: {detail}", flush=True)
        if not item.get("ok"):
            if item.get("path") and detail != item.get("path"):
                print(f"[update_data]        path: {item['path']}", flush=True)
            missing = item.get("missing") or []
            if missing:
                print(f"[update_data]        missing: {', '.join(str(value) for value in missing)}", flush=True)
            if item.get("validation"):
                print(f"[update_data]        validation: {item['validation']}", flush=True)
    print(f"[update_data] UPDATE-DATA: {'SUCCESS' if ready else 'FAILED'}", flush=True)
    print(f"[update_data] PUBLISH READINESS: {'READY' if ready else 'NOT READY'}", flush=True)


def archive_interactive_fiction_diagnostics(repo_root: Path, report_path: Path) -> Path | None:
    """Archive existing IF diagnostics without moving files or bundling runtime assets.

    Generated stories, source trees, tool installations and compiled products are
    deliberately excluded. This archive records available diagnostics only; it
    does not claim that a missing Frobozz acceptance report passed.
    """
    diagnostics_root = builds_root(repo_root) / "InteractiveFiction"
    archive_path = diagnostics_root / "Logs.zip"
    diagnostic_directories = {"Logs", "Tests", "Reports"}
    diagnostic_suffixes = {".log", ".txt"}
    diagnostic_names = {"interactive_fiction.json", "frobozz.json"}
    diagnostic_files: set[Path] = set()

    if diagnostics_root.is_dir():
        for directory_name in sorted(diagnostic_directories):
            directory = diagnostics_root / directory_name
            if directory.is_dir():
                diagnostic_files.update(path for path in directory.rglob("*") if path.is_file())

        # Individual IF producers can keep logs beside their project outputs.
        # Never include source, runtime, tool, or third-party installation trees.
        excluded = {"Source", "Web", "Tools", "node_modules", "Runtime", "Intermediates"}
        for path in diagnostics_root.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(diagnostics_root)
            if any(part in excluded for part in relative.parts[:-1]):
                continue
            if path.suffix.lower() in diagnostic_suffixes and (
                "log" in path.name.lower() or "test" in path.name.lower()
                or "report" in path.name.lower() or "frobozz" in path.name.lower()
            ):
                diagnostic_files.add(path)
            elif path.name.lower() in diagnostic_names:
                diagnostic_files.add(path)

    if not diagnostic_files and not report_path.is_file():
        return None

    diagnostics_root.mkdir(parents=True, exist_ok=True)
    temporary_archive = archive_path.with_name("Logs.zip.incoming")
    try:
        with zipfile.ZipFile(temporary_archive, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(diagnostic_files):
                archive.write(path, arcname=path.relative_to(diagnostics_root).as_posix())
            if report_path.is_file():
                archive.write(report_path, arcname="Reports/update_data_report.json")
        temporary_archive.replace(archive_path)
    except Exception:
        temporary_archive.unlink(missing_ok=True)
        raise
    return archive_path



def archive_template_diagnostics(repo_root: Path, report_path: Path) -> Path | None:
    """Collect generated Template diagnostics, including after a failed update.

    Template Input and Output contain source inputs and generated card assets,
    not diagnostics; never recurse into either tree for the archive.
    """
    templates_root = builds_root(repo_root) / "Templates"
    archive_path = templates_root / "Logs.zip"
    diagnostic_files: set[Path] = set()

    if templates_root.is_dir():
        for directory_name in ("Logs", "Tests", "Reports"):
            directory = templates_root / directory_name
            if directory.is_dir():
                diagnostic_files.update(path for path in directory.rglob("*") if path.is_file())

        # Capture diagnostics written directly beside a Template producer's
        # output, without archiving template cards or authored definitions.
        for path in templates_root.iterdir():
            if not path.is_file():
                continue
            if path.suffix.lower() in {".log", ".txt"} and any(
                token in path.name.lower() for token in ("log", "test", "report")
            ):
                diagnostic_files.add(path)

    if not diagnostic_files and not report_path.is_file():
        return None

    templates_root.mkdir(parents=True, exist_ok=True)
    temporary_archive = archive_path.with_name("Logs.zip.incoming")
    try:
        with zipfile.ZipFile(temporary_archive, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(diagnostic_files):
                archive.write(path, arcname=path.relative_to(templates_root).as_posix())
            if report_path.is_file():
                archive.write(report_path, arcname="Reports/update_data_report.json")
        temporary_archive.replace(archive_path)
    except Exception:
        temporary_archive.unlink(missing_ok=True)
        raise
    return archive_path


def archive_remaining_producer_diagnostics(repo_root: Path, report_path: Path, steps: list[dict[str, Any]]) -> None:
    """Archive only actual producer diagnostics, within each producer's Builds folder.

    Each archive contains the full console logs, a per-group stage summary, and
    the global readiness report. Missing/unrun producers are not claimed to pass.
    """
    builds = builds_root(repo_root)
    destinations = sorted(set(PRODUCER_LOG_DESTINATIONS.values()) | {"RAG"})
    for destination in destinations:
        output_root = builds / destination
        logs_root = output_root / "Logs"
        if not logs_root.is_dir():
            continue
        log_files = sorted(path for path in logs_root.rglob("*") if path.is_file() and path.suffix.lower() in {".log", ".txt", ".json"})
        if not log_files:
            continue
        relevant_steps = [
            {"stage": step.get("stage"), "ok": step.get("ok"), "skipped": step.get("skipped", False),
             "returncode": step.get("returncode"), "log_path": step.get("log_path")}
            for step in steps
            if step.get("log_path") and Path(step["log_path"]).is_relative_to(output_root)
        ]
        archive_path = output_root / "Logs.zip"
        incoming = output_root / "Logs.zip.incoming"
        try:
            with zipfile.ZipFile(incoming, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for log_file in log_files:
                    archive.write(log_file, arcname=log_file.relative_to(output_root).as_posix())
                archive.writestr("Reports/stages.json", json.dumps(relevant_steps, indent=2) + "\n")
                if report_path.is_file():
                    archive.write(report_path, arcname="Reports/update_data_report.json")
            incoming.replace(archive_path)
        except Exception:
            incoming.unlink(missing_ok=True)
            raise
        print(f"[update_data] {destination} diagnostics archived: {archive_path}", flush=True)


def linux_diagnostics_snapshot(output_root: Path) -> dict[str, Any]:
    """Describe Linux artifacts without embedding VM disks, images or private data."""
    paths = {
        "linux_kernel": output_root / "CreativeSuite" / "CFOS" / "LinuxKit" / "cinter-bds-kernel",
        "linux_initrd": output_root / "CreativeSuite" / "CFOS" / "LinuxKit" / "cinter-bds-initrd.img",
        "linux_cmdline": output_root / "CreativeSuite" / "CFOS" / "LinuxKit" / "cinter-bds-cmdline",
        "debian_amd64_disk": output_root / "Linux" / "DebianAMD64.ext4",
        "debian_amd64_root": output_root / "Linux" / "DebianAMD64",
    }
    snapshot: dict[str, Any] = {"schema": "cinterforge.linux-diagnostics.v1", "artifacts": {}}
    for name, path in paths.items():
        try:
            info = path.stat()
            snapshot["artifacts"][name] = {
                "exists": True, "is_directory": path.is_dir(), "bytes": info.st_size,
                "mtime_utc": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(),
                "path": path.relative_to(output_root).as_posix(),
            }
        except FileNotFoundError:
            snapshot["artifacts"][name] = {"exists": False, "path": path.relative_to(output_root).as_posix()}
    return snapshot


def finish(repo_root: Path, steps: list[dict[str, Any]], *, interrupted: bool = False) -> int:
    pipeline_ok = all(bool(step.get("ok")) for step in steps) and not interrupted
    checks = _distribution_readiness(repo_root, steps) if pipeline_ok else []
    deferred_sources = [source for step in steps for source in step.get("deferred_sources", [])]
    ready = pipeline_ok and not deferred_sources and all(bool(item.get("ok")) for item in checks)
    report = {
        "schema": "cinterforge.update-data-readiness.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ok": ready,
        "pipeline_ok": pipeline_ok,
        "publish_ready": ready,
        "deferred_sources": deferred_sources,
        "interrupted": bool(interrupted),
        "steps": steps,
        "distribution_readiness": checks,
    }
    # Durable producer contract consumed by Publish.
    manifest_path = builds_root(repo_root) / "Manifest" / "update_data_report.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    # Preserve the existing detailed report location for diagnostics/backward compatibility.
    legacy_path = builds_root(repo_root) / "Intermediates" / "Reports" / "UpdateData" / "manifest.json"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if checks:
        _print_readiness(checks, ready)
    print(json.dumps({"ok": ready, "interrupted": bool(interrupted), "publish_ready": ready,
                      "report": str(manifest_path)}, indent=2), flush=True)
    # One archive for the entire update-data run. Producer-owned logs remain in
    # their output directories, but there is only one diagnostics ZIP to collect.
    # Include the run report even when the first producer fails.
    diagnostics_archive = builds_root(repo_root) / "Manifest" / "UpdateDataLogs.zip"
    temporary_archive = diagnostics_archive.with_name("UpdateDataLogs.zip.incoming")
    output_root = builds_root(repo_root)
    try:
        with zipfile.ZipFile(temporary_archive, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(manifest_path, arcname="Manifest/update_data_report.json")
            archive.writestr("Linux/Reports/diagnostics_snapshot.json", json.dumps(
                linux_diagnostics_snapshot(output_root), indent=2) + "\n")
            # Guest-side logs are generated outside Logs/ and were previously
            # silently omitted, including the Rosetta/binfmt failure markers.
            guest_logs = (
                output_root / "Linux" / ".cinter" / "linux-guest-log",
            )
            for guest_log in guest_logs:
                if guest_log.is_file() and not guest_log.is_symlink():
                    archive.write(guest_log, arcname=guest_log.relative_to(output_root).as_posix())
            for diagnostic_path in sorted(output_root.rglob("*")):
                if not diagnostic_path.is_file():
                    continue
                relative = diagnostic_path.relative_to(output_root)
                if diagnostic_path == manifest_path:
                    continue
                if any(part in {"Source", "Web", "Tools", "node_modules", "Runtime"} for part in relative.parts[:-1]):
                    continue
                # Only diagnostic directories, not source inputs, staged
                # products, compiled runtimes, or existing ZIP archives.
                if not any(part in {"Logs", "Tests", "Reports"} for part in relative.parts[:-1]):
                    continue
                if diagnostic_path.suffix.lower() not in {".log", ".txt", ".json"}:
                    continue
                archive.write(diagnostic_path, arcname=relative.as_posix())
        temporary_archive.replace(diagnostics_archive)
        print(f"[update_data] Diagnostics: {diagnostics_archive}", flush=True)
    except OSError as error:
        temporary_archive.unlink(missing_ok=True)
        print(f"[update_data] ERROR: could not archive diagnostics: {error}", flush=True)
        return 1
    if interrupted:
        return 130
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
