#!/usr/bin/env python3
"""Validate, package, and publish Interactive Fiction consumer content.

This is product-build orchestration, not launcher policy.  The top-level Cinter
wrapper may invoke this command, while all IF-specific archive/platform/CDN
behavior remains beside the IF bundle builders under build_cinterforge.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parents[3]
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))

# Resolve the external generated Builds directory through the shared filesystem authority.
_CINTERFORGE_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_CINTERFORGE_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_CINTERFORGE_SERVER_ROOT))
from cf.io.CinterIO import cinterforgeBuildsRootPath

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def distribution_destination(channel: str) -> tuple[str, str, str]:
    """Use the existing Server environment distribution channel layout."""
    if channel == "internal":
        bucket, domain = "cdn-assets-dev", "https://cdn-dev.ucreg.io"
    elif channel in ("beta", "release"):
        bucket, domain = "cinterforge", "https://cinterforge.ucreg.io"
    else:
        raise ValueError(f"Unsupported IF distribution channel: {channel!r}")
    prefix = "CinterForgeServer/Distribution"
    if channel == "beta":
        prefix += "/beta"
    prefix += "/InteractiveFiction"
    return bucket, prefix, f"{domain}/{prefix}"


def _run(command: list[str]) -> None:
    """Run one required publish step and fail immediately on any error."""
    print("[if-publish] exec: " + " ".join(command), flush=True)
    subprocess.run(command, check=True)


def _upload_one(
    python: Path,
    cloudflare_sync: Path,
    config: Path,
    provider: str,
    bucket: str,
    prefix: str,
    archive: Path,
) -> None:
    with tempfile.TemporaryDirectory(prefix="cinterforge-if-publish-") as tmp:
        stage = Path(tmp)
        shutil.copy2(archive, stage / archive.name)
        _run(
            [
                str(python),
                str(cloudflare_sync),
                "upload-sync",
                "--config",
                str(config),
                "--provider",
                provider,
                "--require-bucket",
                bucket,
                "--prefix",
                prefix.strip("/"),
                "--local",
                str(stage),
                "--extension",
                ".gz",
                "--no-delete",
                "--allow-upload",
            ]
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument(
        "--bootstrap-starter",
        action="store_true",
        help="Also rebuild/upload the monolithic Starter Pack bootstrap archive. Normal publishes are incremental-only.",
    )
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--channel", choices=("internal", "beta", "release"), default="internal")
    parser.add_argument("--provider", default="auto", help="Configured R2 provider for the selected channel bucket")
    parser.add_argument("--starter-prefix", help="Must match the selected Server distribution channel prefix")
    args = parser.parse_args()
    bucket, prefix, _ = distribution_destination(args.channel)
    if args.starter_prefix and args.starter_prefix.strip("/") != prefix:
        parser.error(f"IF distribution prefix for {args.channel} must be {prefix}")
    args.starter_prefix = prefix
    print(f"[if-publish] Channel {args.channel}: {bucket}/{prefix}", flush=True)
    # The owner validates this first nonempty line before any other output.
    from cf.hosted.federation_publish import require_live
    require_live()

    repo = args.repo_root.resolve()
    script_root = Path(__file__).resolve().parent.parent
    product_builder = script_root / "interactiveFiction/build_if_product_bundle.py"
    resource_sync = script_root / "interactiveFiction/if_starter_resource_sync.py"
    story_pack_builder = script_root / "interactiveFiction/build_if_story_pack_bundle.py"
    cloudflare_sync = script_root / "publishing/cloudflare_r2_sync.py"
    builds = cinterforgeBuildsRootPath(repo)
    python = Path(sys.executable)
    toolbundles = builds / "InteractiveFiction" / "ToolBundles"
    from cf.ifserver.data.project_paths import story_root
    projects_root = story_root()
    starter_root = builds / "InteractiveFiction" / "Intermediates" / "Interactive Fiction Starter Pack"
    story_catalog = builds / "InteractiveFiction" / "Intermediates" / "ProductStaging" / "Interactive Fiction Starter Pack" / "interactive_fiction.json"

    if not python.is_file():
        raise RuntimeError(f"CinterForge venv python not found: {python}")
    if not product_builder.is_file() or not resource_sync.is_file() or not story_pack_builder.is_file() or not cloudflare_sync.is_file():
        raise RuntimeError(f"Interactive Fiction publish tools are missing under: {script_root}")
    if not starter_root.is_dir():
        raise RuntimeError(
            "Interactive Fiction Starter Pack is missing: "
            f"{starter_root}. Run ./Cinter setup --update-data before publishing."
        )
    if not story_catalog.is_file():
        raise RuntimeError(
            "Interactive Fiction runnable-story catalog is missing: "
            f"{story_catalog}. Run ./Cinter setup --update-data before publishing."
        )
    if not args.config.is_file():
        raise RuntimeError(f"Internal publish config not found: {args.config}")

    starter_archive = toolbundles / "CinterForge-InteractiveFictionStarterPack-v2.tar.gz"
    story_packs_root = toolbundles / "InteractiveFictionStoryPacks"
    resource_publish_root = toolbundles / "InteractiveFictionStarterResources"
    toolbundles.mkdir(parents=True, exist_ok=True)

    if args.bootstrap_starter:
        print("[if-publish] Building monolithic Starter Pack bootstrap archive...", flush=True)
        _run([str(python), str(product_builder), "--root", str(starter_root), "--archive", str(starter_archive)])
    else:
        # Incremental publication still needs a freshly validated product manifest:
        # it is part of the resource set and is what a fresh consumer uses to
        # validate the installed Starter Pack after file-addressed sync.
        print("[if-publish] Validating Starter Pack and refreshing product manifest...", flush=True)
        _run([str(python), str(product_builder), "--root", str(starter_root), "--write-manifest"])
        print("[if-publish] Normal publish: monolithic Starter Pack bootstrap is NOT rebuilt/uploaded.", flush=True)

    print("[if-publish] Building individual Interactive Fiction story Pack deltas...", flush=True)
    _run([str(python), str(story_pack_builder), "build", "--root", str(projects_root), "--starter-root", str(starter_root), "--output-root", str(story_packs_root), "--catalog", str(story_catalog)])
    # A zero-object story-pack publish used to count as success, leaving fresh
    # Windows consumers with an empty R2 prefix and no manifest.  Validate the
    # exact distribution surface before upload so Publish cannot report READY
    # unless manifest.json and every referenced archive exist.
    _run([str(python), str(story_pack_builder), "validate-bundle", "--bundle-root", str(story_packs_root)])

    print("[if-publish] Building incremental Starter Pack resource manifest (self-contained channel objects)...", flush=True)
    _run([
        str(python), str(resource_sync), "build",
        "--root", str(starter_root),
        "--publish-root", str(resource_publish_root),
        # The legacy canonical Assets may be in another bucket. Keep this
        # channel manifest self-contained rather than emitting broken R2 keys.
    ])

    if args.bootstrap_starter:
        print(f"[if-publish] Uploading Starter Pack bootstrap bundle: {starter_archive.name}", flush=True)
        _upload_one(python, cloudflare_sync, args.config, args.provider, bucket, args.starter_prefix, starter_archive)

    print("[if-publish] Uploading individual story Pack deltas...", flush=True)
    _run([str(python), str(cloudflare_sync), "upload-sync", "--config", str(args.config), "--provider", args.provider, "--require-bucket", bucket, "--prefix", args.starter_prefix.strip("/") + "/story-packs", "--local", str(story_packs_root), "--extension", "", "--no-delete", "--allow-upload"])

    print("[if-publish] Uploading incremental Starter Pack resources...", flush=True)
    _run([str(python), str(cloudflare_sync), "upload-sync", "--config", str(args.config), "--provider", args.provider, "--require-bucket", bucket, "--prefix", args.starter_prefix.strip("/") + "/resources", "--local", str(resource_publish_root), "--extension", "", "--no-delete", "--allow-upload"])

    mode = "bootstrap + incremental" if args.bootstrap_starter else "incremental"
    print(f"[if-publish] Interactive Fiction publish complete ({mode}).", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[if-publish] ERROR: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
