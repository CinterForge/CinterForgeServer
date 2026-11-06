from __future__ import annotations

import hashlib
import io
import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tempfile
import zipfile
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path

from cinter.io.HopeFileIO import cinterforgeBuildsRootPath
from typing import Any

_HTML_ESCAPE = html.escape

# Generated Blockify runtime GLTF recipe. Bump when runtime geometry/export changes.
BLOCKIFY_RUNTIME_RECIPE = "bedrock16-batched-static-mixamo-pose-v2"
BLOCKIFY_RUNTIME_RECIPE_FINGERPRINT = hashlib.sha256(BLOCKIFY_RUNTIME_RECIPE.encode("utf-8")).hexdigest()

from .asset_command_jobs import (
    _is_asset_migration_source,
    _asset_command_job_progress,
    _run_asset_push_job,
    _start_asset_push_job,
    _start_asset_pull_job,
    _asset_command_job_status,
)
from .asset_test_server import (
    _record_asset_test_server_output,
    _read_asset_test_server_output,
    _asset_test_server_output,
    _asset_test_server_input,
    _asset_test_server_root,
    _craftmaster_maps_root,
    _mcworld_level_name,
    _minecraft_windows_world_roots,
    _minecraft_world_directory_name,
    _asset_test_worlds,
    _resolve_asset_test_world,
    _MinecraftEulaTextParser,
    _minecraft_eula_text,
    _asset_test_server_executable,
    _asset_test_server_acceptance_path,
    _asset_test_server_terms_accepted,
    _load_craftmaster_server_builder,
    _install_asset_test_server,
    _asset_test_server_status,
    _start_asset_test_server,
    _stop_asset_test_server,
)


_ASSET_COMMAND_JOBS: dict[str, dict[str, Any]] = {}


def _migration_asset_category(source_path: str) -> str:
    """Map the authored source grouping to the public gallery category."""
    parts = {part.casefold() for part in Path(str(source_path or "").replace("\\", "/")).parts}
    if "mixamo" in parts:
        return "character"
    if "fixed" in parts:
        return "creature"
    return "object"


def _stage_block_preview(block_folder: Path, staged_folder: Path, asset_name: str) -> str:
    """Copy the complete Blockify GLTF representation beside a staged Minecraft asset."""
    preview_folder = staged_folder / "preview"
    if preview_folder.exists():
        shutil.rmtree(preview_folder)
    shutil.copytree(block_folder, preview_folder)
    preview_model = preview_folder / f"{asset_name}_block.gltf"
    if not preview_model.is_file():
        raise FileNotFoundError(f"Block preview GLTF is missing: {preview_model}")
    return preview_model.relative_to(staged_folder).as_posix()




def _blockify_runtime_recipe_is_current(manifest_path: Path, resolution: int) -> bool:
    """Generated runtime GLTF is reusable only when its recipe fingerprint matches."""
    try:
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        representation = (manifest.get("representations") or {}).get(f"block_{int(resolution)}") or {}
        return str(representation.get("runtime_recipe_fingerprint") or "") == BLOCKIFY_RUNTIME_RECIPE_FINGERPRINT
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return False

def _queue_world_asset_paths(paths: list[str]) -> None:
    with _PENDING_WORLD_ASSET_LOCK:
        _PENDING_WORLD_ASSET_PATHS.update(str(p) for p in paths if str(p).strip())


def _consume_world_asset_paths() -> list[str]:
    with _PENDING_WORLD_ASSET_LOCK:
        paths = sorted(_PENDING_WORLD_ASSET_PATHS, key=str.casefold)
        _PENDING_WORLD_ASSET_PATHS.clear()
        return paths


def _log(event: str, **fields: Any) -> None:
    detail = " ".join(f"{key}={value!r}" for key, value in fields.items())
    print(f"[ifplayer assets command] {event}{(' ' + detail) if detail else ''}", flush=True)


def _safe_name(value: str, fallback: str = "asset") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "").strip()).strip("-._")
    return cleaned[:120] or fallback


def _stage_file(source: Path, presentation_dir: Path, *, cache_key: str = "") -> str:
    source = Path(source).expanduser().resolve()
    presentation_dir = Path(presentation_dir).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    stage_dir = presentation_dir / "_ifplayer_assets"
    stage_dir.mkdir(parents=True, exist_ok=True)
    stat = source.stat()
    digest_input = "|".join(
        [str(source), str(stat.st_size), str(stat.st_mtime_ns), str(cache_key or "")]
    ).encode("utf-8", errors="replace")
    digest = hashlib.sha256(digest_input).hexdigest()[:16]
    target = stage_dir / f"{digest}-{_safe_name(source.name)}"
    if not target.is_file() or target.stat().st_size != stat.st_size:
        # Multiple visible cards can request the same resource at once.  Never
        # share a fixed .tmp name across handler threads: one request could replace
        # another request's temporary file and make the loser fail with ENOENT.
        temp = target.with_name(
            target.name + f".{os.getpid()}.{threading.get_ident()}.tmp"
        )
        try:
            shutil.copy2(source, temp)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        _log("staged", source=str(source), target=str(target), bytes=stat.st_size)
    else:
        _log("stage-cache-hit", source=str(source), target=str(target), bytes=stat.st_size)
    return target.relative_to(presentation_dir).as_posix()




def _stage_gltf_representation(source: Path, presentation_dir: Path, *, cache_key: str = "") -> str:
    """Stage a local GLTF representation together with its sibling dependencies.

    Blockify exports are GLTF packages, not single files: the document commonly
    references model.bin and may reference textures beside it. Preserve that
    representation directory and its relative URI layout when exposing it to the
    browser. Identity remains the UCI; this helper only stages the resolved local
    representation bytes.
    """
    source = Path(source).expanduser().resolve()
    presentation_dir = Path(presentation_dir).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.suffix.casefold() != ".gltf":
        raise ValueError(f"GLTF representation stage requires a .gltf document: {source}")

    representation_root = source.parent
    files = sorted(path for path in representation_root.rglob("*") if path.is_file())
    signature_parts = [str(source), str(cache_key or "")]
    for path in files:
        stat = path.stat()
        signature_parts.extend(
            [
                path.relative_to(representation_root).as_posix(),
                str(stat.st_size),
                str(stat.st_mtime_ns),
            ]
        )
    digest = hashlib.sha256("|".join(signature_parts).encode("utf-8", errors="replace")).hexdigest()[:16]
    stage_root = presentation_dir / "_ifplayer_assets" / f"gltf-{digest}"
    stage_root.mkdir(parents=True, exist_ok=True)

    copied = 0
    for path in files:
        relative = path.relative_to(representation_root)
        target = stage_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        source_stat = path.stat()
        if (
            not target.is_file()
            or target.stat().st_size != source_stat.st_size
            or target.stat().st_mtime_ns != source_stat.st_mtime_ns
        ):
            shutil.copy2(path, target)
            copied += 1

    staged_source = stage_root / source.name
    if not staged_source.is_file():
        raise FileNotFoundError(staged_source)
    _log(
        "gltf-representation-staged",
        source=str(source),
        target=str(staged_source),
        files=len(files),
        copied=copied,
    )
    return staged_source.relative_to(presentation_dir).as_posix()



def _stage_testing_grounds_tree(source: Path, testing_grounds_root: Path, presentation_dir: Path) -> str:
    """Stage the authored TestingGrounds GLTF with its relative dependency tree intact."""
    source = Path(source).expanduser().resolve()
    testing_grounds_root = Path(testing_grounds_root).expanduser().resolve()
    presentation_dir = Path(presentation_dir).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    relative_source = source.relative_to(testing_grounds_root)
    stat = source.stat()
    digest_input = "|".join([str(source), str(stat.st_size), str(stat.st_mtime_ns)]).encode("utf-8", errors="replace")
    digest = hashlib.sha256(digest_input).hexdigest()[:16]
    stage_root = presentation_dir / "_ifplayer_assets" / f"testing-grounds-{digest}"
    stage_root.mkdir(parents=True, exist_ok=True)

    # The master GLTF intentionally uses relative URIs for its replacement GLBs.
    # Staging only the .gltf changes their base URL and leaves every dependency
    # missing. Mirror the authored TestingGrounds tree so those portable relative
    # identities keep exactly the same meaning in the browser.
    copied = 0
    for authored_file in testing_grounds_root.rglob("*"):
        if not authored_file.is_file():
            continue
        relative = authored_file.relative_to(testing_grounds_root)
        target = stage_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        source_stat = authored_file.stat()
        if (
            not target.is_file()
            or target.stat().st_size != source_stat.st_size
            or target.stat().st_mtime_ns != source_stat.st_mtime_ns
        ):
            shutil.copy2(authored_file, target)
            copied += 1
    staged_source = stage_root / relative_source
    _log("testing-grounds-tree-staged", source=str(source), target=str(staged_source), copied=copied)
    return staged_source.relative_to(presentation_dir).as_posix()

def _ok(payload: Any = None, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": True}
    if isinstance(payload, dict):
        result.update(payload)
    elif payload is not None:
        result["result"] = payload
    result.update(extra)
    return result



def reconcile_story_assigned_assets() -> dict[str, Any]:
    """Inventory WorldData assignments without consulting local asset bytes.

    Kept for API compatibility with the assignment command response.  Missing
    local cache entries are not missing assets: Cloudflare is the runtime store.
    """
    from cinter.ifserver.data.world_data import load_dataset
    alias = os.environ.get("CINTERFORGE_IF_STORY_ALIAS", "").strip()
    if not alias:
        return {"ok": True, "skipped": True, "reason": "story asset context unavailable"}
    assigned: set[str] = set()
    prefixes = ("<builds>/InteractiveFiction/Assets/", "Builds/InteractiveFiction/Assets/")
    for kind in ("objects", "rooms", "characters"):
        dataset = load_dataset(alias, kind) or {}
        for record in (dataset.get("records") or {}).values():
            if not isinstance(record, dict):
                continue
            refs = [record.get("asset3d"), record.get("image")]
            refs.extend(row.get("path") for row in (record.get("assets") or []) if isinstance(row, dict))
            for ref in refs:
                value = str(ref or "").replace("\\", "/").strip()
                for prefix in prefixes:
                    if value.startswith(prefix):
                        value = value[len(prefix):]; break
                if value.startswith(("/Assets/", "Assets/")):
                    value = value.split("Assets/", 1)[1]
                if value and not value.startswith(("http://", "https://", "file:", "blob:", "data:")) and ".." not in Path(value).parts:
                    assigned.add(value.lstrip("/"))
    return {"ok": True, "authority": "cloudflare", "assigned": sorted(assigned), "missing": [], "copied": []}

def execute_asset_command(body: dict[str, Any], *, presentation_dir: Path) -> dict[str, Any]:
    """Execute one Assets-workspace operation through the existing IFPlayer command channel.

    JSON/control traffic continues to use the runtime command endpoint. Binary/image
    resources are copied into the staged presentation directory and returned as a
    relative URL, so the browser never embeds the transient runtime port in asset URLs.
    """
    body = dict(body or {})
    operation = str(body.get("operation") or "").strip().casefold()
    # Asset commands execute inside the IFPlayer runtime HTTP server. Mark this
    # boundary explicitly so asset_management logging never appends directly to
    # ifplayer.log in addition to the process-level stdout/stderr tee.
    os.environ["CINTERFORGE_IF_LOG_ACTIVE"] = "1"
    # Ordinary Asset/editor commands are local-authoring operations. They must not
    # trigger Cloudflare -> local WorldData reconciliation as a side effect.
    # Frequent collaboration housekeeping stays quiet; only failures or actual
    # content transfers are useful console/log events.
    if operation not in {"sync", "sync-start", "sync-status", "sync-approve-conflict", "asset-command-progress"}:
        _log("request", operation=operation, keys=sorted(body.keys()))

    if operation == "asset-test-worlds":
        return _asset_test_worlds()
    if operation == "asset-test-server-status":
        return _asset_test_server_status()
    if operation == "asset-test-server-terms":
        return _minecraft_eula_text()
    if operation == "asset-test-server-install":
        return _install_asset_test_server(bool(body.get("accepted")))
    if operation == "asset-test-server-start":
        return _start_asset_test_server(
            str(body.get("world") or ""),
            list(body.get("addons") or []),
            str(body.get("pack") or ""),
        )
    if operation == "asset-test-server-stop":
        return _stop_asset_test_server()
    if operation == "asset-test-server-output":
        return _asset_test_server_output(int(body.get("cursor") or 0))
    if operation == "asset-test-server-input":
        return _asset_test_server_input(str(body.get("data") or ""))

    if operation == "asset-migration-block-thumbnail":
        import base64
        from cinter.ifserver.assets.asset_management import _blockify_hero_icon_png
        voxels = [row for row in list(body.get("voxels") or []) if isinstance(row, dict)]
        if not voxels:
            raise ValueError("migration block thumbnail requires voxels")
        png = _blockify_hero_icon_png(voxels, size=512, transparent=False)
        return _ok(data_url="data:image/png;base64," + base64.b64encode(png).decode("ascii"))


    if operation in {"asset-migration-save", "asset-migration-save-proof"}:
        import base64
        from cinter.ifserver.assets.asset_management import assets_root
        from cinter.ifserver.assets.asset_management import _write_blockify_mcaddon

        top_level = str(body.get("top_level") or "").strip()
        uci = str(body.get("uci") or "").strip()
        source_path = str(body.get("source_path") or "").strip().replace("\\", "/")
        name = str(body.get("name") or "").strip()
        minecraft_name = str(body.get("minecraft_name") or name).strip()
        command_name = str(body.get("command_name") or "").strip()
        pack_name = str(body.get("pack_name") or "").strip()
        resolution = int(body.get("blockify_resolution") or 0)
        if not top_level or not uci or not source_path or not name or not minecraft_name or not command_name or not pack_name:
            raise ValueError("migration proof requires top_level, uci, source_path, asset name, Minecraft name, command name, and pack name")
        if resolution < 0 or (resolution > 0 and resolution % 16):
            raise ValueError("asset migration Blockify Resolution must be 0 or a positive multiple of 16")

        root = assets_root().resolve()
        source = (root / source_path).resolve()
        if root not in source.parents or not source.is_file():
            raise FileNotFoundError(source_path)
        destination = (root / top_level / uci).resolve()
        if root not in destination.parents:
            raise ValueError("invalid migration proof destination")
        # The proof is intentionally rerunnable. Generated representation files may be
        # replaced, but authored edits.json is preserved below.
        destination_existed = destination.exists()
        destination.mkdir(parents=True, exist_ok=True)

        def write_export_files(folder: Path, rows: list[dict[str, Any]], representation: str) -> list[str]:
            written: list[str] = []
            folder.mkdir(parents=True, exist_ok=True)
            for row in rows:
                relative = str(row.get("name") or "").replace("\\", "/").lstrip("/")
                # Keep exporter resource names (.bin and textures) untouched. Only the
                # human-facing GLTF gets the asset name. Its internal URI references
                # therefore continue to point at the exporter-named resources.
                if Path(relative).suffix.casefold() == ".gltf":
                    relative = f"{name}_{representation}.gltf"
                if not relative or ".." in Path(relative).parts:
                    raise ValueError(f"invalid exported GLTF resource path: {relative}")
                target = (folder / relative).resolve()
                if folder.resolve() not in target.parents:
                    raise ValueError(f"exported GLTF resource escapes representation folder: {relative}")
                target.parent.mkdir(parents=True, exist_ok=True)
                encoding = str(row.get("encoding") or "text")
                payload = row.get("data") or ""
                if encoding == "base64":
                    target.write_bytes(base64.b64decode(str(payload), validate=True))
                else:
                    target.write_text(str(payload), encoding="utf-8")
                written.append(target.relative_to(destination).as_posix())
            return written

        solid_rows = list(body.get("solid_files") or [])
        block_rows = list(body.get("block_files") or [])
        if not solid_rows:
            raise ValueError("asset migration requires a Solid GLTF export")
        if resolution > 0 and not block_rows:
            raise ValueError("blockified asset migration requires a Block GLTF export")

        try:
            solid_files = write_export_files(destination / "solid", solid_rows, "solid")
            block_folder = destination / f"block_{resolution}" if resolution > 0 else None
            block_files = write_export_files(block_folder, block_rows, "block") if block_folder else []

            def write_thumbnail(folder: Path, data_url: str) -> str:
                header, encoded = str(data_url or "").split(",", 1)
                if ";base64" not in header.casefold():
                    raise ValueError("thumbnail must be a base64 data URL")
                representation = "solid" if folder.name == "solid" else "block"
                path = folder / f"{name}_{representation}_thumbnail.png"
                path.write_bytes(base64.b64decode(encoded, validate=True))
                return path.relative_to(destination).as_posix()

            solid_thumbnail_data = str(body.get("solid_thumbnail") or "")
            if solid_thumbnail_data:
                solid_thumbnail = write_thumbnail(destination / "solid", solid_thumbnail_data)
            elif resolution == 0:
                # Animation-only catalog rows may legitimately contain no visible
                # mesh. They still get a canonical Solid GLTF, but no fabricated
                # thumbnail is required. Remove any stale thumbnail left by an older
                # migration so the manifest and filesystem remain truthful.
                stale_thumbnail = destination / "solid" / f"{name}_solid_thumbnail.png"
                if stale_thumbnail.exists():
                    stale_thumbnail.unlink()
                solid_thumbnail = None
            else:
                raise ValueError("placeable asset migration requires a Solid thumbnail")
            block_thumbnail = None
            edits = None
            if block_folder:
                block_thumbnail = write_thumbnail(block_folder, str(body.get("block_thumbnail") or ""))
                edits = block_folder / "edits.json"
                if not edits.exists():
                    edits.write_text(json.dumps({"version": 1, "edits": []}, indent=2) + "\n", encoding="utf-8")

            # Remove only obsolete generic names from the earlier proof format.
            # Never remove exporter resources, textures, or authored edits.
            obsolete_paths = [
                destination / "solid" / "model.gltf",
                destination / "solid" / "thumbnail.png",
            ]
            if block_folder:
                obsolete_paths.extend([
                    block_folder / "model.gltf",
                    block_folder / "thumbnail.png",
                    block_folder / "minecraft.mcaddon",
                ])
            for obsolete in obsolete_paths:
                if obsolete.exists():
                    obsolete.unlink()

            voxels = list(body.get("voxels") or [])
            character_voxels = list(body.get("character_voxels") or [])
            character_rig = body.get("character_rig") or {}
            character_animations = body.get("character_animations") or {}
            behavior_profile = list(body.get("behavior_profile") or [])
            source_sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
            representations = {
                "solid": {
                    "model": f"solid/{name}_solid.gltf",
                    "thumbnail": solid_thumbnail,
                    "files": solid_files,
                },
            }
            if block_folder:
                addon = block_folder / f"{name}.mcaddon"
                cube_blocks = max(1, resolution // 16)
                _write_blockify_mcaddon(
                    addon,
                    source=source,
                    source_sha256=source_sha256,
                    width=cube_blocks,
                    height=cube_blocks,
                    depth=cube_blocks,
                    voxels=voxels,
                    character_voxels=character_voxels,
                    character_rig=character_rig,
                    character_animations=character_animations,
                    behavior_profile=behavior_profile,
                    product_name=minecraft_name,
                    item_icon_png=(block_folder / f"{name}_block_thumbnail.png").read_bytes(),
                    command_name=command_name,
                )

                # Stage a distribution copy by themed pack without disturbing the
                # canonical UCI-owned representation under Assets.  Only the compact
                # Minecraft artifact + rendered thumbnail + metadata are duplicated.
                # The large Solid/Block GLTF trees remain single-copy canonical data.
                if pack_name:
                    from cinter.ifserver.assets.asset_management import project_root
                    safe_pack = re.sub(r"[^A-Za-z0-9 &'-]+", "", pack_name).strip()
                    staged_folder = cinterforgeBuildsRootPath(project_root()) / "InteractiveFiction" / "MCAddons" / safe_pack / command_name
                    staged_folder.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(addon, staged_folder / f"{command_name}.mcaddon")
                    shutil.copy2(block_folder / f"{name}_block_thumbnail.png", staged_folder / f"{command_name}.png")
                    preview_model = _stage_block_preview(block_folder, staged_folder, name)
                    (staged_folder / "asset.json").write_text(
                        json.dumps({
                            "asset_name": name,
                            "minecraft_name": minecraft_name,
                            "command_name": command_name,
                            "pack_name": pack_name,
                            "uci": uci,
                            "give_command": f"/give @s cinter:{command_name}",
                            "preview_model": preview_model,
                            "category": _migration_asset_category(source_path),
                        }, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8",
                    )
                representations[f"block_{resolution}"] = {
                    "resolution": resolution,
                    "model": f"block_{resolution}/{name}_block.gltf",
                    "thumbnail": block_thumbnail,
                    "edits": f"block_{resolution}/edits.json",
                    "minecraft": f"block_{resolution}/{name}.mcaddon",
                    "files": block_files,
                }

            manifest = {
                "uci": uci,
                "name": name,
                "minecraft_name": minecraft_name,
                "command_name": command_name,
                "pack_name": pack_name,
                "version": 1,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "legacy_source": source_path,
                "category": _migration_asset_category(source_path),
                "representations": representations,
            }
            (destination / "manifest.json").write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except Exception:
            # A first-time failed proof may be removed wholesale. On a rerun, never
            # destroy an existing UCI directory because it can contain authored edits.
            if not destination_existed:
                shutil.rmtree(destination, ignore_errors=True)
            raise

        return _ok(
            proof=True,
            destination=destination.relative_to(root).as_posix(),
            manifest=manifest,
        )

    if operation == "asset-image-convert-publish":
        from cinter.ifserver.assets.asset_management import assets_root, publish_cloudflare_asset_bundle
        source_relative = str(body.get("path") or "").strip().replace("\\", "/").strip("/")
        root = assets_root().resolve()
        source = (root / source_relative).resolve()
        if root not in source.parents or not source.is_file():
            raise FileNotFoundError(source_relative)
        name = source.stem
        code = "".join(ch for ch in name.upper() if ch.isalnum())[:8] or "IMAGE"
        stamp = datetime.now(timezone.utc).replace(microsecond=0)
        while True:
            uci = f"CINTERASST{stamp.strftime('%Y%m%d%H%M%S')}#{code}en"
            destination = root / "Images" / uci
            if not destination.exists():
                break
            stamp += timedelta(seconds=1)
        solid = destination / "solid"
        solid.mkdir(parents=True, exist_ok=False)
        copied = solid / source.name
        shutil.copy2(source, copied)
        manifest = {
            "uci": uci,
            "name": name,
            "version": 1,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "legacy_source": source_relative,
            "representations": {
                "solid": {
                    "file": f"solid/{source.name}",
                }
            },
        }
        (destination / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        files = {}
        rows = []
        for item in sorted(path for path in destination.rglob("*") if path.is_file()):
            rel = item.relative_to(root).as_posix(); files[rel] = item
            rows.append({"path": rel, "name": item.name, "size": item.stat().st_size, "kind": "image", "uci": uci})
        publish_cloudflare_asset_bundle(files, rows)
        return _ok(path=destination.relative_to(root).as_posix(), uci=uci, files=len(files))

    if operation == "asset-managed-publish":
        from cinter.ifserver.assets.asset_management import assets_root, publish_cloudflare_asset_bundle
        relative = str(body.get("path") or "").strip().replace("\\", "/").strip("/")
        if not relative:
            raise ValueError("managed asset path is required")
        root = assets_root().resolve()
        folder = (root / relative).resolve()
        if root not in folder.parents or not folder.is_dir():
            raise FileNotFoundError(relative)
        manifest_path = folder / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"managed asset manifest is missing: {relative}/manifest.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        files = {}
        rows = []
        for source in sorted(path for path in folder.rglob("*") if path.is_file()):
            rel = source.relative_to(root).as_posix()
            files[rel] = source
            rows.append({"path": rel, "name": source.name, "size": source.stat().st_size, "kind": "managed", "uci": str(manifest.get("uci") or "")})
        publish_cloudflare_asset_bundle(files, rows)
        return _ok(path=relative, uci=str(manifest.get("uci") or ""), files=len(files))

    if operation == "asset-migration-stage-existing":
        from cinter.ifserver.assets.asset_management import assets_root, project_root

        top_level = str(body.get("top_level") or "").strip()
        uci = str(body.get("uci") or "").strip()
        name = str(body.get("name") or "").strip()
        command_name = str(body.get("command_name") or "").strip()
        pack_name = str(body.get("pack_name") or "").strip()
        resolution = int(body.get("blockify_resolution") or 0)
        if not top_level or not uci or not name or not command_name:
            raise ValueError("existing migration staging requires top_level, uci, name, and command_name")

        root = assets_root().resolve()
        destination = (root / top_level / uci).resolve()
        if root not in destination.parents or not destination.is_dir():
            raise FileNotFoundError(f"managed asset does not exist: {top_level}/{uci}")

        manifest_path = destination / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"existing managed asset manifest is missing: {top_level}/{uci}/manifest.json")

        addon_relative = ""
        if resolution > 0 and pack_name:
            block_folder = destination / f"block_{resolution}"
            addon = block_folder / f"{name}.mcaddon"
            thumbnail = block_folder / f"{name}_block_thumbnail.png"
            if not addon.is_file():
                raise FileNotFoundError(f"existing managed asset MCAddon is missing: {addon}")
            if not thumbnail.is_file():
                raise FileNotFoundError(f"existing managed asset Block thumbnail is missing: {thumbnail}")

            safe_pack = re.sub(r"[^A-Za-z0-9 &'-]+", "", pack_name).strip()
            staged_folder = cinterforgeBuildsRootPath(project_root()) / "InteractiveFiction" / "MCAddons" / safe_pack / command_name
            staged_folder.mkdir(parents=True, exist_ok=True)
            shutil.copy2(addon, staged_folder / f"{command_name}.mcaddon")
            shutil.copy2(thumbnail, staged_folder / f"{command_name}.png")
            preview_model = _stage_block_preview(block_folder, staged_folder, name)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            minecraft_name = str(manifest.get("minecraft_name") or body.get("minecraft_name") or name).strip()
            (staged_folder / "asset.json").write_text(
                json.dumps({
                    "asset_name": name,
                    "minecraft_name": minecraft_name,
                    "command_name": command_name,
                    "pack_name": pack_name,
                    "uci": uci,
                    "give_command": f"/give @s cinter:{command_name}",
                    "preview_model": preview_model,
                    "category": str(manifest.get("category") or _migration_asset_category(str(manifest.get("legacy_source") or ""))),
                }, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            addon_relative = addon.relative_to(root).as_posix()

        return _ok(path=destination.relative_to(root).as_posix(), addon=addon_relative)

    if operation == "asset-migration-pack-reset":
        from cinter.ifserver.assets.asset_management import project_root
        root = cinterforgeBuildsRootPath(project_root()) / "InteractiveFiction" / "MCAddons"
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True, exist_ok=True)
        return _ok(path=str(root))


    if operation == "asset-migration-build-packs":
        import uuid
        from cinter.ifserver.assets.asset_management import project_root, BLOCKIFY_ADDON_PACK_VERSION

        root = cinterforgeBuildsRootPath(project_root()) / "InteractiveFiction" / "MCAddons"
        root.mkdir(parents=True, exist_ok=True)
        built: list[dict[str, Any]] = []

        def pack_uuid(pack_name: str, suffix: str) -> str:
            return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://cinterforge.com/minecraft/themed/{pack_name}/{suffix}"))

        for pack_folder in sorted((path for path in root.iterdir() if path.is_dir()), key=lambda path: path.name.casefold()):
            asset_folders = sorted(
                (path for path in pack_folder.iterdir() if path.is_dir() and (path / "asset.json").is_file()),
                key=lambda path: path.name.casefold(),
            )
            if not asset_folders:
                continue
            resource_files: dict[str, bytes] = {}
            behavior_files: dict[str, bytes] = {}
            texture_data: dict[str, Any] = {}
            language_lines: list[str] = []
            icon_png = b""

            for asset_folder in asset_folders:
                metadata = json.loads((asset_folder / "asset.json").read_text(encoding="utf-8"))
                command_name = str(metadata.get("command_name") or asset_folder.name)
                addon = asset_folder / f"{command_name}.mcaddon"
                if not addon.is_file():
                    raise FileNotFoundError(f"Themed pack source Add-On is missing: {addon}")
                if not icon_png:
                    thumb = asset_folder / f"{command_name}.png"
                    if thumb.is_file():
                        icon_png = thumb.read_bytes()
                with zipfile.ZipFile(addon) as outer:
                    nested = [row for row in outer.infolist() if not row.is_dir() and row.filename.casefold().endswith(".mcpack")]
                    if len(nested) != 2:
                        raise RuntimeError(f"Expected one RP and one BP in {addon}; found {len(nested)} packs")
                    for nested_info in nested:
                        payload = outer.read(nested_info)
                        with zipfile.ZipFile(io.BytesIO(payload)) as inner:
                            manifest = json.loads(inner.read("manifest.json").decode("utf-8"))
                            module_types = {str(module.get("type") or "") for module in manifest.get("modules") or [] if isinstance(module, dict)}
                            target = resource_files if "resources" in module_types else behavior_files if "data" in module_types else None
                            if target is None:
                                raise RuntimeError(f"Unknown nested pack type in {addon}: {nested_info.filename}")
                            for info in inner.infolist():
                                if info.is_dir() or info.filename in {"manifest.json", "pack_icon.png", "cinterforge_export.json"}:
                                    continue
                                data = inner.read(info)
                                if target is resource_files and info.filename == "textures/item_texture.json":
                                    item_texture = json.loads(data.decode("utf-8"))
                                    for key, value in dict(item_texture.get("texture_data") or {}).items():
                                        if key in texture_data and texture_data[key] != value:
                                            raise RuntimeError(f"Themed pack texture key collision: {pack_folder.name}: {key}")
                                        texture_data[key] = value
                                    continue
                                if target is resource_files and info.filename == "texts/en_US.lang":
                                    language_lines.extend(line for line in data.decode("utf-8").splitlines() if line.strip())
                                    continue
                                if target is resource_files and info.filename == "texts/languages.json":
                                    continue
                                if info.filename in target and target[info.filename] != data:
                                    raise RuntimeError(f"Themed pack file collision: {pack_folder.name}: {info.filename}")
                                target[info.filename] = data

            version = list(BLOCKIFY_ADDON_PACK_VERSION)
            rp_id = pack_uuid(pack_folder.name, "rp")
            rpm_id = pack_uuid(pack_folder.name, "rp-module")
            bp_id = pack_uuid(pack_folder.name, "bp")
            bpm_id = pack_uuid(pack_folder.name, "bp-module")

            rp_manifest = {
                "format_version": 2,
                "header": {
                    "name": f"CinterForge - {pack_folder.name}",
                    "description": f"CinterForge themed asset pack: {pack_folder.name}",
                    "uuid": rp_id,
                    "version": version,
                    "min_engine_version": [1, 21, 80],
                },
                "modules": [
                    {
                        "type": "resources",
                        "uuid": rpm_id,
                        "version": version,
                    }
                ],
            }
            bp_manifest = {
                "format_version": 2,
                "header": {
                    "name": f"CinterForge - {pack_folder.name}",
                    "description": f"CinterForge themed asset pack: {pack_folder.name}",
                    "uuid": bp_id,
                    "version": version,
                    "min_engine_version": [1, 21, 80],
                },
                "modules": [
                    {
                        "type": "data",
                        "uuid": bpm_id,
                        "version": version,
                    }
                ],
                "dependencies": [
                    {
                        "uuid": rp_id,
                        "version": version,
                    }
                ],
            }
            item_texture = {
                "resource_pack_name": f"CinterForge - {pack_folder.name}",
                "texture_name": "atlas.items",
                "texture_data": texture_data,
            }
            resource_files["textures/item_texture.json"] = (
                json.dumps(item_texture, indent=2, sort_keys=True) + "\n"
            ).encode("utf-8")
            resource_files["texts/en_US.lang"] = ("\n".join(dict.fromkeys(language_lines)) + "\n").encode("utf-8")
            resource_files["texts/languages.json"] = (json.dumps(["en_US"], indent=2) + "\n").encode("utf-8")

            safe_name = re.sub(r"[^A-Za-z0-9]+", "_", pack_folder.name).strip("_")
            with tempfile.TemporaryDirectory(prefix="cinterforge-themed-pack-") as td:
                td_path = Path(td)
                rp_path = td_path / f"{safe_name}_RP.mcpack"
                bp_path = td_path / f"{safe_name}_BP.mcpack"
                for path, manifest, files in ((rp_path, rp_manifest, resource_files), (bp_path, bp_manifest, behavior_files)):
                    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                        zf.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")
                        if icon_png:
                            zf.writestr("pack_icon.png", icon_png)
                        for name, data in sorted(files.items()):
                            zf.writestr(name, data)
                destination = pack_folder / f"{pack_folder.name}.mcaddon"
                with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                    zf.write(rp_path, rp_path.name)
                    zf.write(bp_path, bp_path.name)
            built.append({"name": pack_folder.name, "assets": len(asset_folders), "file": str(destination), "bytes": destination.stat().st_size})
        return _ok(packs=built, count=len(built))

    if operation == "asset-migration-pack-galleries":
        from cinter.ifserver.assets.asset_management import project_root

        root = cinterforgeBuildsRootPath(project_root()) / "InteractiveFiction" / "MCAddons"
        root.mkdir(parents=True, exist_ok=True)
        content_root = project_root() / "CinterForgeServer" / "cinter" / "ifplayer" / "Media" / "content-packs"
        background_width = 1536
        background_height = 864

        runtime_root = project_root() / "CinterForgeWebApp" / "static" / "Code" / "IFPlayer" / "Runtime" / "Libs" / "vendor" / "babylon" / "9.26.1"
        viewer_root = root / "_viewer"
        viewer_root.mkdir(parents=True, exist_ok=True)
        for library_name in ("babylon.js", "babylonjs.loaders.min.js"):
            source_library = runtime_root / library_name
            if not source_library.is_file():
                raise FileNotFoundError(f"Babylon gallery runtime is missing: {source_library}")
            shutil.copy2(source_library, viewer_root / library_name)

        pack_order = [
            "Heroes of the Realm", "Monsters of the Realm", "Dragons & Wild Things",
            "Dungeons & Adventures", "Beyond the Stars", "Wild Kingdom",
            "Things in the Dark", "Everyday Heroes", "People & Places",
            "Modern Life", "City Stories", "Moves & Actions", "Unassigned",
        ]
        authored_packs = {path.name for path in content_root.iterdir() if path.is_dir() and path.name != "assets"}
        missing_art = [name for name in pack_order if name != "Unassigned" and name not in authored_packs]
        if missing_art:
            raise FileNotFoundError(f"Content-pack artwork folders are missing: {', '.join(missing_art)}")

        for pack_name in pack_order:
            pack_folder = root / pack_name
            pack_folder.mkdir(parents=True, exist_ok=True)
            if pack_name == "Unassigned":
                # Unassigned is an intentional review/staging collection. Generate
                # neutral artwork so it is browsable without pretending it is an
                # authored product pack.
                from PIL import Image, ImageDraw, ImageFont
                for art_name, size, subtitle in (
                    ("banner.png", (1536, 864), "Review · classify · run Blockify All again"),
                    ("thumbnail.png", (512, 288), "Assets awaiting pack assignment"),
                ):
                    image = Image.new("RGB", size, (18, 26, 34))
                    draw = ImageDraw.Draw(image)
                    font = ImageFont.load_default()
                    draw.rectangle((0, 0, size[0] - 1, size[1] - 1), outline=(90, 116, 135), width=max(2, size[0] // 256))
                    draw.text((size[0] * .06, size[1] * .40), "UNASSIGNED", fill=(235, 241, 245), font=font)
                    draw.text((size[0] * .06, size[1] * .52), subtitle, fill=(156, 181, 198), font=font)
                    image.save(pack_folder / art_name, format="PNG")
            else:
                art_folder = content_root / pack_name
                for art_name in ("banner.png", "thumbnail.png"):
                    art = art_folder / art_name
                    if not art.is_file():
                        raise FileNotFoundError(f"Pack artwork is missing: {art}")
                shutil.copy2(art_folder / "banner.png", pack_folder / "banner.png")
                shutil.copy2(art_folder / "thumbnail.png", pack_folder / "thumbnail.png")

        nav_rows = [
            {"name": name, "href": f"../{name}/index.html", "thumbnail": f"../{name}/thumbnail.png"}
            for name in pack_order
        ]
        total_assets = 0
        generated_packs = 0

        page_template = r'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>__TITLE__ - CinterForge</title><style>
*{box-sizing:border-box}html,body{margin:0;min-height:100%;background:#050a0f;font-family:Arial,Helvetica,sans-serif;color:#fff}body{padding:18px;background:radial-gradient(circle at 50% 0,#17344a 0,#0a1721 38%,#050a0f 100%)}#stage{width:min(1500px,100%);margin:0 auto;display:grid;grid-template-columns:235px minmax(0,1fr) 465px;grid-template-rows:auto auto 1fr;gap:15px;padding:15px;border:1px solid #29485d;border-radius:16px;background:#08131d;box-shadow:0 18px 60px #000a}#packRail{grid-column:1;grid-row:1/4;display:flex;flex-direction:column;gap:7px;max-height:820px;overflow-y:auto;padding-right:5px;scrollbar-width:thin;scrollbar-color:#168dcc #05090d}.pack{display:grid;grid-template-columns:62px minmax(0,1fr);align-items:center;gap:9px;min-height:53px;border:1px solid #20394a;border-radius:8px;background:#0b1822;color:#fff;text-decoration:none;padding:6px}.pack:hover{border-color:#72d9ff}.pack.active{border-color:#42bfff;background:#0b4164;box-shadow:0 0 16px #009ee855}.pack img{width:62px;height:38px;object-fit:cover;border-radius:5px}.pack span{font-size:14px;line-height:1.08;font-weight:800}#hero{grid-column:2;grid-row:1;display:grid;gap:11px;min-width:0}#banner{display:block;width:100%;height:225px;object-fit:cover;border:1px solid #35546a;border-radius:12px;background:#000}#stats{display:grid;grid-template-columns:repeat(4,1fr);gap:7px}.stat{text-align:center;padding:8px 3px;border:1px solid #29485d;border-radius:8px;background:#0b1822}.stat b{display:block;font-size:21px}.stat small{font-size:10px;letter-spacing:.07em;color:#9fb4c3}#viewer{grid-column:3;grid-row:1/3;position:relative;min-height:330px;border:1px solid #35546a;border-radius:12px;overflow:hidden;background:linear-gradient(#10293b,#08121a)}#renderCanvas{width:100%;height:100%;min-height:330px;display:block;outline:0;touch-action:none}#assetInfo{position:absolute;left:12px;top:12px;padding:7px 10px;background:#07121ddd;border-radius:6px;font-weight:900;text-shadow:0 2px 3px #000}#assetInfo small{display:block;color:#c2ccd5;margin-top:2px}#play{position:absolute;right:12px;top:12px;border:1px solid #73d9ff;background:#087ec3;color:#fff;border-radius:6px;padding:8px 14px;font-weight:900;cursor:pointer}#actions{grid-column:2;grid-row:2;display:flex;gap:9px}#download,#minecraft{flex:1;min-height:44px;display:flex;align-items:center;justify-content:center;border-radius:8px;font-weight:900}#download{border:1px solid #e4ad2b;background:linear-gradient(#ffc94c,#d99a16);color:#171008;text-decoration:none}#minecraft{border:1px solid #35546a;background:#102332;color:#fff}#gridWrap{grid-column:2/4;grid-row:3;min-width:0}#gridHeader{display:flex;justify-content:space-between;align-items:end;margin:2px 2px 8px}#gridHeader strong{font-size:17px}#gridHeader small{color:#91a8b8}#grid{display:grid;grid-template-columns:repeat(13,minmax(0,1fr));grid-auto-rows:86px;gap:7px}.slot{position:relative;padding:0;border:2px solid #29485d;border-radius:7px;overflow:hidden;background:#111a21;cursor:pointer}.slot img{display:block;width:100%;height:100%;object-fit:contain;background:#101820}.slot span{position:absolute;left:0;right:0;bottom:0;padding:3px 4px;background:#05080be8;font-size:8px;font-weight:900;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.slot.character{border-color:#087fbd}.slot.creature{border-color:#a61d2a}.slot.object{border-color:#a36c0c}.slot.character:hover,.slot.character.selected{border-color:#6bdcff;box-shadow:0 0 10px #00a9ff}.slot.creature:hover,.slot.creature.selected{border-color:#ff7782;box-shadow:0 0 10px #ff3345}.slot.object:hover,.slot.object.selected{border-color:#ffe36c;box-shadow:0 0 10px #ffbd22}.slot.empty{cursor:default;border-color:#15232d;background:#0a1117}@media(max-width:1100px){#stage{grid-template-columns:190px minmax(0,1fr)}#packRail{grid-row:1/4}#hero{grid-column:2}#viewer{grid-column:2;grid-row:2;min-height:360px}#actions{grid-column:2;grid-row:3}#gridWrap{grid-column:1/3;grid-row:4;overflow-x:auto}#grid{grid-template-columns:repeat(13,90px)}}</style></head><body><main id="stage"><nav id="packRail"></nav><section id="hero"><img id="banner" src="banner.png" alt=""><div id="stats"></div></section><div id="viewer"><canvas id="renderCanvas"></canvas><div id="assetInfo">Select an asset<small>Click a thumbnail below</small></div><button id="play" type="button">Play</button></div><div id="actions"><a id="download" download>Download Pack</a><div id="minecraft">View in Minecraft</div></div><section id="gridWrap"><div id="gridHeader"><strong>Pack Assets</strong><small>Characters → Creatures → Objects</small></div><div id="grid"></div></section></main>
<script>window.CINTERFORGE_PACK_DATA=__DATA__;</script><script src="../_viewer/babylon.js"></script><script src="../_viewer/babylonjs.loaders.min.js"></script><script>(()=>{"use strict";const d=window.CINTERFORGE_PACK_DATA,$=id=>document.getElementById(id);for(const p of d.packs){const a=document.createElement("a");a.className="pack"+(p.name===d.currentPack?" active":"");a.href=p.href;const i=document.createElement("img");i.src=p.thumbnail;i.alt="";const s=document.createElement("span");s.textContent=p.name;a.append(i,s);$("packRail").appendChild(a)}const ordered=[...d.assets.filter(a=>a.type==="character").sort(byName),...d.assets.filter(a=>a.type==="creature").sort(byName),...d.assets.filter(a=>a.type==="object").sort(byName)];const c={character:ordered.filter(a=>a.type==="character").length,creature:ordered.filter(a=>a.type==="creature").length,object:ordered.filter(a=>a.type==="object").length};$("stats").innerHTML=[["ASSETS",ordered.length],["CHARACTERS",c.character],["CREATURES",c.creature],["OBJECTS",c.object]].map(([k,v])=>`<div class="stat"><b>${v}</b><small>${k}</small></div>`).join("");if(d.mcaddon){$("download").href=d.mcaddon}else{$("download").style.visibility="hidden"}const buttons=[];const slotCount=Math.max(39,ordered.length);for(let n=0;n<slotCount;n++){const x=ordered[n],b=document.createElement("button");b.type="button";if(!x){b.className="slot empty";b.disabled=true}else{b.className="slot "+x.type;const i=document.createElement("img");i.src=x.thumbnail;i.alt=x.name;i.loading="lazy";const s=document.createElement("span");s.textContent=x.name;b.append(i,s);b.onclick=()=>select(x,b)}$("grid").appendChild(b);buttons.push(b)}let engine=null,scene=null,camera=null,container=null;if(window.BABYLON){engine=new BABYLON.Engine($("renderCanvas"),true,{alpha:true,preserveDrawingBuffer:true,stencil:true});scene=new BABYLON.Scene(engine);scene.clearColor=new BABYLON.Color4(0,0,0,0);camera=new BABYLON.ArcRotateCamera("camera",-Math.PI/2,Math.PI/2.25,4,new BABYLON.Vector3(0,1,0),scene);camera.attachControl($("renderCanvas"),true);camera.wheelPrecision=45;const key=new BABYLON.HemisphericLight("key",new BABYLON.Vector3(0,1,0),scene);key.intensity=1.35;const fill=new BABYLON.HemisphericLight("fill",new BABYLON.Vector3(0,-1,0),scene);fill.intensity=.35;engine.runRenderLoop(()=>scene.render());addEventListener("resize",()=>engine.resize())}async function select(a,b){document.querySelectorAll(".slot.selected").forEach(x=>x.classList.remove("selected"));b.classList.add("selected");$("assetInfo").innerHTML=esc(a.name)+`<small>${a.type[0].toUpperCase()+a.type.slice(1)}${a.animated?" - Animated":""}</small>`;$("play").style.display=a.animated?"block":"none";if(!scene||!a.gltf)return;try{if(container){container.removeAllFromScene();container.dispose();container=null}container=await BABYLON.SceneLoader.LoadAssetContainerAsync("",a.gltf,scene);container.addAllToScene();frame();playFirst()}catch(e){console.error("[CinterForge pack viewer] preview load failed",a,e);$("assetInfo").innerHTML=esc(a.name)+"<small>Preview failed</small>"}}function frame(){const m=container.meshes.filter(x=>x.getBoundingInfo&&x.isEnabled());if(!m.length)return;let min=new BABYLON.Vector3(Infinity,Infinity,Infinity),max=new BABYLON.Vector3(-Infinity,-Infinity,-Infinity);for(const x of m){x.computeWorldMatrix(true);const b=x.getBoundingInfo().boundingBox;min=BABYLON.Vector3.Minimize(min,b.minimumWorld);max=BABYLON.Vector3.Maximize(max,b.maximumWorld)}camera.target=min.add(max).scale(.5);camera.radius=Math.max(max.subtract(min).length()*1.25,.75)}function playFirst(){if(!container)return;for(const g of container.animationGroups)g.stop();if(container.animationGroups.length)container.animationGroups[0].start(true)}$("play").onclick=playFirst;function byName(a,b){return a.name.localeCompare(b.name)}function esc(s){const e=document.createElement("div");e.textContent=s;return e.innerHTML}if(ordered.length)select(ordered[0],buttons[0])})();</script></body></html>'''

        for pack_name in pack_order:
            pack_folder = root / pack_name
            asset_rows = []
            for metadata_path in sorted(pack_folder.glob("*/asset.json"), key=lambda path: path.parent.name.casefold()):
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                command_name = str(metadata.get("command_name") or metadata_path.parent.name)
                preview_model = str(metadata.get("preview_model") or "").strip()
                if not preview_model:
                    continue
                model_path = metadata_path.parent / preview_model
                if not model_path.is_file():
                    raise FileNotFoundError(f"Pack preview model is missing: {model_path}")
                category = str(metadata.get("category") or "").strip().casefold()
                if category not in {"character", "creature", "object"}:
                    raise ValueError(f"Pack asset category is invalid for {metadata_path}: {category!r}")
                try:
                    model_document = json.loads(model_path.read_text(encoding="utf-8"))
                    animated = bool(model_document.get("animations"))
                except Exception as exc:
                    raise RuntimeError(f"Cannot inspect pack preview GLTF {model_path}: {exc}") from exc
                thumbnail = metadata_path.parent / f"{command_name}.png"
                if not thumbnail.is_file():
                    raise FileNotFoundError(f"Pack thumbnail is missing: {thumbnail}")
                asset_rows.append({
                    "name": str(metadata.get("minecraft_name") or metadata.get("asset_name") or command_name),
                    "type": category,
                    "thumbnail": f"{command_name}/{command_name}.png",
                    "gltf": f"{command_name}/{preview_model}",
                    "animated": animated,
                })
            addon_name = f"{pack_name}.mcaddon"
            addon = pack_folder / addon_name
            data = {
                "currentPack": pack_name,
                "packs": nav_rows,
                "mcaddon": addon_name if addon.is_file() else "",
                "assets": asset_rows,
            }
            data_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
            page = (
                page_template
                .replace("__TITLE__", _HTML_ESCAPE(pack_name))
                .replace("__DATA__", data_json)
                .replace("__CANVAS_WIDTH__", str(background_width))
                .replace("__CANVAS_HEIGHT__", str(background_height))
            )
            (pack_folder / "index.html").write_text(page, encoding="utf-8")
            generated_packs += 1
            total_assets += len(asset_rows)

        # The pack pages themselves are the catalog/navigation. Root index only opens
        # the first authored pack for people who browse the generated folder directly.
        root_index = '<!doctype html><meta charset="utf-8"><title>CinterForge Content Packs</title><script>location.replace("Heroes%20of%20the%20Realm/index.html")</script><a href="Heroes%20of%20the%20Realm/index.html">Open CinterForge Content Packs</a>\n'
        (root / "index.html").write_text(root_index, encoding="utf-8")
        return _ok(packs=generated_packs, assets=total_assets, path=str(root / "Heroes of the Realm" / "index.html"))

    if operation == "asset-migration-gallery":
        from html import escape
        from cinter.ifserver.assets.asset_management import assets_root

        root = assets_root().resolve()
        cards: list[str] = []
        for manifest_path in sorted(root.glob("*/CINTERASST*/manifest.json"), key=lambda path: path.as_posix().casefold()):
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            name = str(manifest.get("name") or manifest_path.parent.name)
            uci = str(manifest.get("uci") or manifest_path.parent.name)
            representations = manifest.get("representations") or {}
            solid = representations.get("solid") or {}
            block_key = next((key for key in representations if str(key).startswith("block_")), "")
            block = representations.get(block_key) or {}
            base = manifest_path.parent.relative_to(root).as_posix()
            solid_model = f"{base}/{solid.get('model')}" if solid.get("model") else ""
            solid_thumb = f"{base}/{solid.get('thumbnail')}" if solid.get("thumbnail") else ""
            block_model = f"{base}/{block.get('model')}" if block.get("model") else ""
            block_thumb = f"{base}/{block.get('thumbnail')}" if block.get("thumbnail") else ""
            thumb = block_thumb or solid_thumb
            cards.append(
                f'<article class="asset" data-name="{escape(name, quote=True)}">'
                f'<button class="thumb" data-model="{escape(block_model or solid_model, quote=True)}" data-title="{escape(name, quote=True)}"><img loading="lazy" src="{escape(thumb, quote=True)}" alt="{escape(name, quote=True)}"></button>'
                f'<div class="meta"><strong>{escape(name)}</strong><small>{escape(uci)}</small>'
                f'<div class="actions"><button data-model="{escape(solid_model, quote=True)}" data-title="{escape(name + " · Solid", quote=True)}" {"" if solid_model else "disabled"}>Solid</button>'
                f'<button data-model="{escape(block_model, quote=True)}" data-title="{escape(name + " · Block", quote=True)}" {"" if block_model else "disabled"}>Block</button></div></div></article>'
            )

        html = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>CinterForge Asset Gallery</title>
<style>body{margin:0;font:14px system-ui;background:#111;color:#eee}header{position:sticky;top:0;z-index:2;padding:12px 16px;background:#181818;border-bottom:1px solid #333}h1{font-size:18px;margin:0}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:12px;padding:12px}.asset{background:#1b1b1b;border:1px solid #333;border-radius:8px;overflow:hidden}.thumb{display:block;width:100%;height:180px;padding:0;border:0;background:#222;cursor:pointer}.thumb img{width:100%;height:100%;object-fit:contain}.meta{padding:9px}.meta strong,.meta small{display:block;overflow:hidden;text-overflow:ellipsis}.meta small{color:#999;font-size:10px;margin-top:3px}.actions{display:flex;gap:6px;margin-top:8px}.actions button{flex:1}.viewer{position:fixed;inset:0;z-index:10;background:#000d;display:none}.viewer.open{display:block}.viewer canvas{width:100%;height:100%;touch-action:none}.viewer .bar{position:absolute;z-index:11;top:10px;left:10px;right:10px;display:flex;justify-content:space-between;align-items:center}.viewer .bar button{font-size:20px}</style>
<script src="https://cdn.babylonjs.com/babylon.js"></script><script src="https://cdn.babylonjs.com/loaders/babylonjs.loaders.min.js"></script></head>
<body><header><h1>CinterForge Asset Gallery · __COUNT__ assets</h1></header><main class="grid">__CARDS__</main>
<div id="viewer" class="viewer"><div class="bar"><strong id="viewerTitle"></strong><button id="close">×</button></div><canvas id="canvas"></canvas></div>
<script>const viewer=document.getElementById('viewer'),canvas=document.getElementById('canvas'),title=document.getElementById('viewerTitle');let engine=null,scene=null;
async function show(model,label){if(!model)return;viewer.classList.add('open');title.textContent=label;if(!engine)engine=new BABYLON.Engine(canvas,true);if(scene)scene.dispose();scene=new BABYLON.Scene(engine);scene.clearColor=new BABYLON.Color4(.08,.08,.08,1);const camera=new BABYLON.ArcRotateCamera('camera',Math.PI/2,Math.PI/2.4,4,BABYLON.Vector3.Zero(),scene);camera.attachControl(canvas,true);new BABYLON.HemisphericLight('fill',new BABYLON.Vector3(0,1,0),scene).intensity=1.2;const result=await BABYLON.SceneLoader.ImportMeshAsync('',model.substring(0,model.lastIndexOf('/')+1),model.substring(model.lastIndexOf('/')+1),scene);const meshes=result.meshes.filter(m=>m.getBoundingInfo&&m.getTotalVertices&&m.getTotalVertices()>0);if(meshes.length){let min=meshes[0].getBoundingInfo().boundingBox.minimumWorld.clone(),max=meshes[0].getBoundingInfo().boundingBox.maximumWorld.clone();for(const m of meshes.slice(1)){m.computeWorldMatrix(true);const b=m.getBoundingInfo().boundingBox;min=BABYLON.Vector3.Minimize(min,b.minimumWorld);max=BABYLON.Vector3.Maximize(max,b.maximumWorld)}const center=min.add(max).scale(.5),size=Math.max(...max.subtract(min).asArray(),.01);camera.target=center;camera.radius=size*1.8}if(scene.animationGroups.length)scene.animationGroups[0].start(true);engine.runRenderLoop(()=>scene&&scene.render());engine.resize()}
document.addEventListener('click',e=>{const b=e.target.closest('[data-model]');if(b&&!b.disabled)show(b.dataset.model,b.dataset.title).catch(err=>{title.textContent='FAILED: '+err.message;console.error(err)})});document.getElementById('close').onclick=()=>{viewer.classList.remove('open');if(scene){scene.dispose();scene=null}};window.addEventListener('resize',()=>engine&&engine.resize());</script></body></html>"""
        html = html.replace("__COUNT__", str(len(cards))).replace("__CARDS__", "\n".join(cards))
        output = root / "AssetGallery.html"
        output.write_text(html, encoding="utf-8")
        return _ok(path=str(output), assets=len(cards))

    if operation in {"search-index-status", "search-index-install"}:
        provider = str(body.get("provider") or "").strip().casefold()
        kind = str(body.get("kind") or "").strip().casefold()
        specs = {
            "objaverse": ("ObjaverseSearch", "objaverse_index.db"),
            "pd12m": ("PD12MSearch", "pd12m_index.db"),
            "mixamo": ("MixamoSearch", "mixamo_index.db"),
            "openclipart": ("OpenclipartSearch", "openclipart_index.db"),
            "kenney": ("KenneySearch", "kenney_index.db"),
            "incompetech": ("IncompetechSearch", "incompetech_index.db"),
            "heroicons": ("HeroiconsSearch", "heroicons_index.db"),
            "lucide": ("LucideSearch", "lucide_index.db"),
            "polyhaven": ("PolyhavenSearch", "polyhaven_index.db"),
        }
        if provider == "library":
            provider = "pd12m" if kind == "image" else "mixamo"
        if provider not in specs:
            raise ValueError(f"Unsupported search-index provider: {provider}")
        folder, filename = specs[provider]
        from cinter.ifserver.assets.asset_library import _install_roots, _project_root, _external_builds_root
        candidates = []
        builds_root = _external_builds_root()
        for root in _install_roots():
            candidates.append(root / "Media" / folder / filename)
            if root != builds_root:
                candidates.append(root / "Builds" / "Media" / folder / filename)
        # New indexes install into external Builds when no existing index is found.
        target = next(
            (candidate for candidate in candidates if candidate.is_file()),
            builds_root / "Media" / folder / filename,
        )
        if operation == "search-index-status":
            return _ok(provider=provider, installed=target.is_file() and target.stat().st_size >= 4096, path=str(target), bytes=target.stat().st_size if target.is_file() else 0)
        target.parent.mkdir(parents=True, exist_ok=True)
        from cinter.ifserver.assets.asset_transport import _cloudflare_script, _config_path
        script = _cloudflare_script()
        config = _config_path()
        if not script.is_file():
            raise FileNotFoundError(f"Cloudflare sync helper is missing: {script}")
        if not config.is_file():
            raise FileNotFoundError(f"Cloudflare config is missing: {config}")
        cloudflare_provider = os.environ.get("CINTERFORGE_SEARCH_INDEX_CLOUDFLARE_PROVIDER", os.environ.get("CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"))
        base = os.environ.get("CINTERFORGE_SEARCH_INDEX_CLOUDFLARE_PREFIX", "search-indexes").strip("/")
        command = [sys.executable, str(script), "download-sync", "--config", str(config), "--provider", cloudflare_provider, "--local", str(target.parent), "--extension", ".db", "--prefix", f"{base}/{folder}"]
        subprocess.run(command, cwd=_project_root(), check=True)
        if not target.is_file() or target.stat().st_size < 4096:
            raise RuntimeError(f"Search-index download completed but database is missing/incomplete: {target}")
        return _ok(provider=provider, installed=True, path=str(target), bytes=target.stat().st_size)

    if operation == "search":
        provider = str(body.get("provider") or "library").strip().casefold()
        query = str(body.get("q") or "").strip()
        try:
            limit = max(1, min(10000, int(body.get("limit") or 50)))
        except Exception:
            limit = 50
        try:
            offset = max(0, int(body.get("offset") or 0))
        except Exception:
            offset = 0
        if provider in ('openclipart', 'kenney', 'incompetech', 'heroicons', 'lucide', 'freesound'):
            from cinter.ifserver.assets.media_library import search as search_media
            payload = search_media(provider, query, limit=limit, offset=offset)
            _log('search-complete', provider=provider, query=query, count=len(payload['results']))
            return _ok(payload)
        if provider == "objaverse":
            from cinter.ifserver.assets.objaverse import search
            payload = search(query, limit=limit, offset=offset)
        else:
            from cinter.ifserver.assets.asset_library import search_3d, search_animations, search_images
            kind = str(body.get("kind") or "image").strip().casefold()
            if kind == "image":
                payload = search_images(query, limit=limit, offset=offset) if offset else search_images(query, limit=limit)
            elif kind == "animation":
                payload = search_animations(query, limit=limit, offset=offset) if offset else search_animations(query, limit=limit)
            elif kind == "3d":
                payload = search_3d(query, limit=limit, offset=offset) if offset else search_3d(query, limit=limit)
            else:
                raise ValueError(f"Unsupported asset kind: {kind}")
        _log("search-complete", provider=provider, query=query, count=len(payload.get("results") or []))
        return _ok(payload)

    if operation == 'media-preview':
        from cinter.ifserver.assets.media_library import preview
        return _ok(preview(str(body.get('provider') or ''), str(body.get('id') or '')))

    if operation == "download":
        provider = str(body.get("provider") or "library").strip().casefold()
        asset_id = str(body.get("id") or "").strip()
        query = str(body.get("q") or "").strip()
        if not asset_id:
            raise ValueError("id is required")
        if provider in ('openclipart', 'kenney', 'incompetech', 'heroicons', 'lucide', 'freesound'):
            from cinter.ifserver.assets.media_library import download as download_media
            return _ok(download_media(provider, asset_id))
        if provider == "objaverse":
            from cinter.ifserver.assets.objaverse import start
            mode = str(body.get("mode") or "download").strip().casefold()
            payload = start(asset_id, query, permanent=(mode == "download"))
        else:
            from cinter.ifserver.assets.asset_library import start_download
            kind = str(body.get("kind") or "").strip().casefold()
            if not kind:
                raise ValueError("kind is required")
            payload = start_download(kind, asset_id, query=query)
        _log("download-started", provider=provider, id=asset_id)
        return _ok(payload)

    if operation == "status":
        provider = str(body.get("provider") or "library").strip().casefold()
        asset_id = str(body.get("id") or "").strip()
        if not asset_id:
            raise ValueError("id is required")
        if provider == "objaverse":
            from cinter.ifserver.assets.objaverse import status
            payload = status(asset_id)
        else:
            from cinter.ifserver.assets.asset_library import download_status
            kind = str(body.get("kind") or "").strip().casefold()
            if not kind:
                raise ValueError("kind is required")
            payload = download_status(kind, asset_id)
        return _ok(payload)

    if operation == "save-character-thumbnail":
        from cinter.ifserver.assets.asset_library import save_character_thumbnail
        asset_id = str(body.get("id") or "").strip()
        data_url = str(body.get("data_url") or "")
        recipe = str(body.get("recipe") or "").strip()
        animation_id = str(body.get("animation_id") or "").strip()
        path, relative = save_character_thumbnail(asset_id, data_url, recipe=recipe, animation_id=animation_id)
        _log("character-thumbnail-saved", id=asset_id, path=str(path), managed_path=relative)
        return _ok(saved=True, managed_path=relative)

    if operation == "save-saved-thumbnail":
        relative = str(body.get("path") or "").strip().replace("\\", "/").lstrip("/")
        data_url = str(body.get("data_url") or "")
        from cinter.ifserver.assets.asset_management import assets_root, save_generated_thumbnail
        thumbnail = save_generated_thumbnail(relative, data_url)
        relative_thumb = thumbnail.resolve().relative_to(assets_root().expanduser().resolve()).as_posix()
        _log("saved-thumbnail-generated", path=relative, thumbnail=relative_thumb, authority="local")
        return _ok(saved=True, thumbnail_path=relative_thumb, authority="local")

    if operation == "save-objaverse-thumbnail":
        from cinter.ifserver.assets.objaverse import save_rendered_thumbnail
        uid = str(body.get("id") or "").strip()
        if not uid:
            raise ValueError("Objaverse asset id is required")
        path = save_rendered_thumbnail(uid, str(body.get("data_url") or ""))
        _log("objaverse-thumbnail-rendered", id=uid, path=str(path))
        return _ok(saved=True)

    if operation == "cloudflare-tree":
        # Cloudflare is the authority for normal assets.  Never reconstruct this
        # browser from a machine-local Builds/Assets cache: collaborators may have
        # no local copy at all.  Build publishes this catalog beside the assets.
        from cinter.ifserver.assets.asset_management import load_cloudflare_visual_catalog
        try:
            payload = load_cloudflare_visual_catalog()
        except RuntimeError as exc:
            # A Cloudflare metadata/list failure must not blank the whole Asset
            # workspace.  Surface the authenticated-R2 error as data and keep the
            # UI alive.  Never substitute a machine-local Assets inventory.
            _log("cloudflare-tree", authority="cloudflare-r2", files=0, catalog_missing=True, error=str(exc))
            return _ok(root="Assets", authority="cloudflare", files=[], catalog_missing=True, catalog_error=str(exc))
        files = payload.get("files") if isinstance(payload, dict) else None
        if not isinstance(files, list):
            raise RuntimeError("Cloudflare visual asset catalog is invalid")
        visual = []
        for row in files:
            if not isinstance(row, dict):
                continue
            kind = str(row.get("kind") or "")
            path = str(row.get("path") or "").replace("\\", "/").lstrip("/")
            if kind not in {"3d", "image"} or not path or ".." in Path(path).parts:
                continue
            clean = {
                "path": path,
                "name": str(row.get("name") or Path(path).name),
                "size": int(row.get("size") or 0),
                "kind": kind,
                "uci": str(row.get("uci") or ""),
            }
            thumb = str(row.get("thumbnail_path") or "").replace("\\", "/").lstrip("/")
            if thumb and ".." not in Path(thumb).parts:
                clean["thumbnail_path"] = thumb
            visual.append(clean)
        _log("cloudflare-tree", authority="cloudflare-r2", files=len(visual), catalog="assets/.cinterforge_catalog.json")
        return _ok(root="Assets", authority="cloudflare", files=visual)

    if operation == "saved-list":
        from cinter.ifserver.assets.asset_management import list_saved
        return _ok(list_saved())


    if operation == "assignment-list":
        from cinter.ifserver.data.world_data import available_assignment_datasets
        # Read-only browsing must never import legacy shell files or recreate the
        # retired local Assets library. Terrain migration belongs to update/migration.
        requested_project = str(body.get("project_alias") or "").strip()
        active_alias = requested_project or os.environ.get("CINTERFORGE_IF_STORY_ALIAS", "").strip()
        return _ok(games=available_assignment_datasets(active_alias or None))

    if operation in {"assignment-add", "assignment-remove"}:
        from cinter.ifserver.data.world_data import add_asset_assignment, remove_asset_assignment, load_dataset
        alias = str(body.get("alias") or "").strip()
        story_id = str(body.get("story_id") or "").strip()
        relative = str(body.get("asset_path") or "").strip().replace("\\", "/")
        if relative.startswith("Builds/InteractiveFiction/Assets/"):
            relative = relative[len("Builds/InteractiveFiction/Assets/"):]

        # Asset identity is portable. Adding/removing a WorldData reference never
        # requires the referenced bytes to exist in the optional local Assets cache.

        if operation == "assignment-add":
            # Asset bytes are Cloudflare-managed and assignment identity is the
            # portable relative key.  Assignment must never require or publish a
            # local Assets copy; the scraper/publisher owns asset-byte publication.
            # Normal assignments are Cloudflare identities. Do not consult the
            # machine-local Assets authoring tree to manufacture assignment metadata;
            # Art Department/TestingGrounds publication is a separate Build concern.
            provenance = {"canonical_asset_available": True}
            record = add_asset_assignment(
                alias,
                str(body.get("node_kind") or "objects"),
                str(body.get("node_id") or ""),
                relative,
                str(body.get("asset_kind") or "asset"),
                label=str(body.get("label") or ""),
                primary=bool(body.get("primary", False)),
                provenance=provenance,
                story_id=story_id,
            )
        else:
            record = remove_asset_assignment(
                alias,
                str(body.get("node_kind") or "objects"),
                str(body.get("node_id") or ""),
                relative,
                str(body.get("asset_kind") or ""),
                story_id=story_id,
            )
        # _write_record() owns the WorldData commit boundary and marks the exact
        # synchronized file dirty for Cloudflare collaboration.
        mirror = reconcile_story_assigned_assets()
        return _ok(record=record, story_assets=mirror)

    if operation == "testing-grounds-refresh":
        # Compatibility command for older callers.  Pull and this command must use
        # the same authoritative transport implementation so TestingGrounds cannot
        # drift into a second download path.
        from cinter.ifserver.assets.asset_management import refresh_testing_grounds

        result = refresh_testing_grounds()
        return _ok(
            refreshed=True,
            files=int(result.get("files") or 0),
            path=str(result.get("path") or "TestingGrounds/testing_grounds.gltf"),
        )

    if operation == "testing-grounds-gltf-save":
        # TestingGrounds is the writable Build-time authoring source.  Creative
        # placement edits must use the always-available IFPlayer authoring host,
        # not the optional Code-OSS bridge: Save World is valid even when Code is
        # closed.  Keep the browser payload portable and resolve the physical
        # authoring path only on the server.
        from cinter.ifserver.assets.asset_management import project_root

        relative = str(body.get("path") or "").strip().replace("\\", "/").lstrip("/")
        parts = Path(relative).parts
        if len(parts) < 2 or parts[0] != "TestingGrounds" or ".." in parts:
            raise ValueError(f"TestingGrounds glTF save rejected invalid path: {relative}")
        if Path(relative).suffix.casefold() != ".gltf":
            raise ValueError(f"TestingGrounds glTF save requires a .gltf document: {relative}")

        document = body.get("document")
        if not isinstance(document, dict):
            raise ValueError("TestingGrounds glTF save requires a JSON object document")
        if str(document.get("asset", {}).get("version") or "") != "2.0":
            raise ValueError("TestingGrounds glTF save requires a glTF 2.0 document")

        target = (cinterforgeBuildsRootPath(project_root()) / "InteractiveFiction" / "Assets" / Path(relative)).resolve()
        testing_grounds = (cinterforgeBuildsRootPath(project_root()) / "InteractiveFiction" / "Assets" / "TestingGrounds").resolve()
        try:
            target.relative_to(testing_grounds)
        except ValueError as exc:
            raise ValueError(f"TestingGrounds glTF save escapes authoring root: {relative}") from exc

        target.parent.mkdir(parents=True, exist_ok=True)
        encoded = (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        temporary = target.with_name(f".{target.name}.tmp-{os.getpid()}-{threading.get_ident()}")
        try:
            temporary.write_bytes(encoded)
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()
        digest = hashlib.sha256(encoded).hexdigest()
        _log("testing-grounds-gltf-saved", path=relative, bytes=len(encoded), sha256=digest)
        return _ok(path=relative, size=len(encoded), sha256=digest)

    if operation == "local-asset-resolve":
        from cinter.ifserver.assets.asset_management import resolve_uci_asset
        return _ok(**resolve_uci_asset(str(body.get("uci") or "")))

    if operation == "local-blockify-load":
        from cinter.ifserver.assets.asset_management import resolve_uci_asset
        from cinter.ifserver.assets.asset_terrain import load_uci_blockify
        resolved = resolve_uci_asset(str(body.get("uci") or ""))
        blockify = load_uci_blockify(resolved["uci"])
        return _ok(
            uci=resolved["uci"],
            model_path=str(resolved.get("block_model") or ""),
            resolution=int(blockify.get("resolution") or resolved.get("block_resolution") or 16),
            blockify=blockify,
        )

    if operation == "local-blockify-save":
        from cinter.ifserver.assets.asset_management import resolve_uci_asset
        from cinter.ifserver.assets.asset_terrain import save_uci_blockify
        resolved = resolve_uci_asset(str(body.get("uci") or ""))
        requested_resolution = int(body.get("resolution") or 16)
        if requested_resolution != 16:
            raise ValueError(f"Blockify resolution is fixed at 16 for Bedrock voxel space, got {requested_resolution}")
        meta = {
            "schema": "cinterforge-blockify-v3",
            "width": int(body.get("width") or 1),
            "height": int(body.get("height") or 1),
            "depth": int(body.get("depth") or 1),
            "resolution": 16,
            "voxel_count": len(list(body.get("voxels") or [])),
            "voxels": list(body.get("voxels") or []),
            "product_name": str(body.get("product_name") or resolved.get("name") or ""),
        }
        meta = save_uci_blockify(resolved["uci"], meta)
        return _ok(uci=resolved["uci"], blockify=meta, local_paths=[])

    if operation == "cloudflare-blockify-load":
        from cinter.ifserver.assets.asset_management import cloudflare_blockify_load
        result = cloudflare_blockify_load(str(body.get("path") or ""))
        return _ok(blockify=result)

    if operation == "cloudflare-blockify-save":
        from cinter.ifserver.assets.asset_management import cloudflare_blockify_save
        result = cloudflare_blockify_save(
            str(body.get("path") or ""),
            width=int(body.get("width") or 1),
            height=int(body.get("height") or 1),
            depth=int(body.get("depth") or 1),
            resolution=int(body.get("resolution") or 16),
            voxels=list(body.get("voxels") or []),
            product_name=str(body.get("product_name") or ""),
        )
        return _ok(**result)

    if operation == "local-blockbench-session":
        from cinter.ifserver.assets.asset_blockify import blockbench_resource_session_for_uci
        uci = str(body.get("uci") or "").strip()
        if not uci:
            raise ValueError("asset UCI is required for local Blockbench")
        session = blockbench_resource_session_for_uci(
            uci, product_name=str(body.get("product_name") or "")
        )
        return _ok(session=session)

    if operation == "local-blockbench-save":
        from cinter.ifserver.assets.asset_blockify import save_blockbench_override
        rel = str(body.get("path") or "").replace("\\", "/").lstrip("/")
        if not rel or ".." in Path(rel).parts:
            raise ValueError(f"invalid local asset path: {rel}")
        result = save_blockbench_override(
            Path(rel).parent.as_posix(), Path(rel).name,
            geometry=body.get("geometry") or {}, animations=body.get("animations") or {},
            texture_data_url=str(body.get("texture_data_url") or ""),
            product_name=str(body.get("product_name") or ""),
        )
        return _ok(result=result)

    if operation == "cloudflare-blockbench-session":
        from cinter.ifserver.assets.asset_management import cloudflare_blockbench_session
        result = cloudflare_blockbench_session(
            str(body.get("path") or ""),
            width=int(body.get("width") or 1),
            height=int(body.get("height") or 1),
            depth=int(body.get("depth") or 1),
            voxels=list(body.get("voxels") or []),
            product_name=str(body.get("product_name") or ""),
        )
        return _ok(**result)

    if operation == "cloudflare-blockbench-save":
        from cinter.ifserver.assets.asset_management import cloudflare_blockbench_save
        result = cloudflare_blockbench_save(
            str(body.get("path") or ""),
            width=int(body.get("width") or 1),
            height=int(body.get("height") or 1),
            depth=int(body.get("depth") or 1),
            voxels=list(body.get("voxels") or []),
            product_name=str(body.get("product_name") or ""),
            geometry=body.get("geometry") or {},
            animations=body.get("animations") or {},
            texture_data_url=str(body.get("texture_data_url") or ""),
        )
        return _ok(result=result)

    # Retired local-library mutation commands. They previously read/wrote the
    # central Builds/.../Assets tree during normal authoring. Failing visibly is
    # safer than silently violating Cloudflare authority. Their Cloudflare-native
    # replacements must operate on portable identities/temp storage only.
    if operation in {
        "saved-image-minecraft-save", "saved-image-minecraft-export",
        "saved-blockify-save", "saved-blockify-load", "saved-blockbench-session",
        "saved-blockbench-save", "saved-blockify-export", "saved-viewed",
        "saved-delete", "saved-default-animation", "saved-assign-animation",
        "saved-remove-animation", "saved-embedded-animation-enabled", "saved-promote",
    }:
        raise RuntimeError(f"{operation} is retired from the local Assets tree; normal asset mutation must use Cloudflare-native storage")

    if operation == "terrain-world":
        from cinter.ifserver.assets.asset_management import terrain_world_payload
        from cinter.ifserver.data.world_data import story_alias
        sid = str(body.get("story_id") or body.get("alias") or "")
        title = str(body.get("title") or "")
        alias = story_alias(sid, title)

        # Terrain is an ordinary World category. terrain_world_payload performs only
        # the one-time path->UCI WorldData format migration for pre-UCI projects; it
        # does not import, manufacture, or special-case a Castle/shell asset.
        terrain = terrain_world_payload(alias, sid, title)
        # Terrain is a World category, not a promise that every member owns a
        # Blockify representation.  A missing/legacy asset must not make the entire
        # Map/Test transition fail: return every Terrain row and let each renderer
        # consume the representations it actually supports.  Invalid rows remain
        # explicit (row.error) so they fail visibly instead of being hidden.
        incomplete = [
            row for row in terrain
            if not (isinstance(row.get("blockify"), dict) and list(row["blockify"].get("voxels") or []))
        ]
        if incomplete:
            details = [
                {
                    "id": str(row.get("id") or ""),
                    "uci": str(row.get("uci") or ""),
                    "asset3d": str(row.get("asset3d") or ""),
                    "error": str(row.get("error") or "Blockify payload missing"),
                }
                for row in incomplete
            ]
            _log("terrain-world-partial", alias=alias, incomplete=details)
        _log("terrain-world-ready", alias=alias, terrain=len(terrain), incomplete=len(incomplete))
        return _ok(terrain=terrain)

    if operation == "asset-push":
        # Push remains an asset-service operation. Start it as an owned server job
        # so the browser can poll live output while publish_official() is running;
        # no shell/Setup process participates in this path.
        return _start_asset_push_job()

    if operation == "asset-pull":
        # Pull is the symmetric asset-service operation. The job implementation
        # lives beside Push and streams progress through the same command plane.
        return _start_asset_pull_job()

    if operation == "asset-command-progress":
        return _asset_command_job_status(
            str(body.get("job_id") or ""),
            int(body.get("cursor") or 0),
        )

    if operation == "asset-r2-sync":
        # Full shared-Assets synchronization uses the exact authenticated R2
        # transport used by the Build pipeline.  This is deliberately separate
        # from WorldData collaboration: TestingGrounds is app/build content, while
        # World assets such as Blockify remain world content with their own portable
        # identities.  The three-way reconcile fails loudly if both local and R2
        # changed the same asset since the last accepted revision.
        from cinter.ifserver.assets.asset_management import sync_cloudflare_visual_assets
        from cinter.ifserver.assets.collaboration_sync import sync_now, start
        reason = str(body.get("reason") or "IFPlayer").strip() or "IFPlayer"
        _log("asset-r2-sync-start", reason=reason)

        # Use the same signed R2 WorldData reconciliation as the Sync button.
        # This is fast (manifest/ETag based) and is the semantic commit/check
        # boundary for World content.
        start()
        world = sync_now(push=True)
        if world.get("state") == "failed" or world.get("error"):
            raise RuntimeError(world.get("error") or world.get("message") or "WorldData R2 sync failed")

        # App/build Assets use Build's expanded assets/.cinterforge_catalog.json.
        # Receive through authenticated R2 directly; never invoke the old bundle
        # index transport and never enumerate the whole bucket in a subprocess.
        assets = sync_cloudflare_visual_assets()
        conflicts = int(assets.get("conflicts") or 0)
        if conflicts:
            raise RuntimeError(
                f"Cloudflare Assets reconciliation found {conflicts} conflict(s); "
                "local authored files were preserved and nothing was published"
            )

        # Asset R2 sync is receive/reconcile only. Publishing local Assets is an
        # explicit Push Assets operation so opening a project, saving a world, or
        # entering Build/Test can never modify the shared Cloudflare asset library.
        publication = {
            "ok": True,
            "skipped": True,
            "reason": "Asset publication is Push Assets only.",
        }
        result = {
            "world": world,
            "assets": assets,
            "publication": publication,
            "root": assets.get("root"),
        }
        _log(
            "asset-r2-sync-complete",
            reason=reason,
            root=str(assets.get("root") or ""),
            downloaded=int(assets.get("downloaded") or 0),
            preserved_local=int(assets.get("preserved_local") or 0),
            published=False,
        )
        return _ok(result)

    if operation == "sync":
        from cinter.ifserver.assets.collaboration_sync import sync_now, start
        start()
        result = sync_now(push=True)
        changes = list(result.get("changes") or [])
        if result.get("error") or result.get("state") == "failed":
            _log("sync-failed", error=str(result.get("error") or result.get("message") or "unknown error"))
        elif changes:
            incoming = sum(1 for row in changes if row.get("direction") == "incoming")
            outgoing = sum(1 for row in changes if row.get("direction") == "outgoing")
            _log("sync-transfer", received=incoming, sent=outgoing, conflicts=len(result.get("conflicts") or []))
        return _ok(result)

    if operation == "sync-start":
        # legacy standalone starts the launch pull before the browser opens.  This browser call
        # is only the capability handshake.  Starting another launch pull here
        # creates a second worker that waits behind the first sync lock and makes
        # launch diagnostics look hung even though only one network pull can run.
        from cinter.ifserver.assets.collaboration_sync import start
        return _ok(start())

    if operation == "project-open-finalize":
        # Project-open is read-only with respect to authored WorldData. Legacy
        # v1/unversioned references may be normalized in memory for immediate
        # Cloudflare use, but only an intentional Save writes canonical v2.
        from cinter.ifserver.data.world_data import reconcile_loaded_world_data_provenance
        alias = str(body.get("alias") or os.environ.get("CINTERFORGE_IF_STORY_ALIAS", "")).strip()
        if not alias:
            raise ValueError("project-open-finalize requires an active project alias")
        migration = reconcile_loaded_world_data_provenance(alias)
        print(f"[project-open] legacy-assets-read-only story={alias} total={migration.get('total',0)} known={migration.get('known',0)} unknown={migration.get('unknown',0)} normalized_in_memory={migration.get('changed_files',0)}", flush=True)
        return _ok(project=alias, provenance=migration, publication={"state":"read-only"})

    if operation == "sync-mark-dirty":
        from cinter.ifserver.assets.collaboration_sync import mark_dirty
        dataset = str(body.get("dataset") or "")
        paths = list(body.get("paths") or []) if isinstance(body.get("paths"), list) else None
        # Save World synchronizes authored WorldData only. Asset bytes are external.
        return _ok(mark_dirty(dataset, paths))

    if operation == "sync-status":
        from cinter.ifserver.assets.collaboration_sync import status
        return _ok(status())

    if operation == "sync-approve-conflict":
        from cinter.ifserver.assets.collaboration_sync import approve_asset_conflicts
        paths=body.get("paths") if isinstance(body.get("paths"),list) else []
        return _ok(approve_asset_conflicts([str(p) for p in paths]))

    if operation == "stage":
        resource = str(body.get("resource") or "").strip().casefold()
        cache_key = json.dumps(body, sort_keys=True, ensure_ascii=False)
        source: Path | None = None
        if resource == "preview-model":
            from cinter.ifserver.assets.asset_library import preview_asset_path
            source = preview_asset_path(str(body.get("kind") or ""), str(body.get("id") or ""))
        elif resource == "objaverse-model":
            from cinter.ifserver.assets.objaverse import model_path
            source = model_path(str(body.get("id") or ""))
        elif resource == "objaverse-thumb":
            # Thumbnail availability is optional. Objaverse may return provider
            # renditions that are expired or access-controlled. Keep this path
            # non-exceptional and make the active downloader policy observable.
            import cinter.ifserver.assets.objaverse as _objaverse
            source = _objaverse.thumbnail_path(str(body.get("id") or ""))
            if source is None:
                _log(
                    "stage-unavailable",
                    resource=resource,
                    id=str(body.get("id") or ""),
                    policy=getattr(_objaverse, "THUMBNAIL_POLICY_VERSION", "legacy"),
                    module=str(getattr(_objaverse, "__file__", "")),
                )
                return _ok(available=False, url="")
        elif resource == "image-thumb":
            from cinter.ifserver.assets.asset_library import image_thumbnail
            source = image_thumbnail(str(body.get("id") or ""))
        elif resource == "testing-grounds-gltf":
            # Creative authoring must immediately reopen the same local project
            # source that its debounced transform editor writes. Publishing that
            # source is a separate concern; never read the stale public R2 copy
            # while an authoring host is active.
            from cinter.ifserver.assets.asset_management import project_root
            relative = str(body.get("path") or "").strip().replace("\\", "/").lstrip("/")
            parts = Path(relative).parts
            if len(parts) < 2 or parts[0] != "TestingGrounds" or ".." in parts:
                raise ValueError(f"TestingGrounds glTF stage rejected invalid path: {relative}")
            if Path(relative).suffix.casefold() != ".gltf":
                raise ValueError(f"TestingGrounds glTF stage requires a .gltf document: {relative}")
            source = (cinterforgeBuildsRootPath(project_root()) / "InteractiveFiction" / "Assets" / Path(relative)).resolve()
            testing_grounds = (cinterforgeBuildsRootPath(project_root()) / "InteractiveFiction" / "Assets" / "TestingGrounds").resolve()
            try:
                source.relative_to(testing_grounds)
            except ValueError as exc:
                raise ValueError(f"TestingGrounds glTF stage escapes authoring root: {relative}") from exc
        elif resource == "character-thumb":
            # A Mixamo thumbnail is a generated presentation cache, not a
            # required managed asset. A missing cache entry is a normal first-
            # use condition: the browser renders frame 0 of Idle and saves it.
            # Do not turn that cache miss into HTTP 400.
            from cinter.ifserver.assets.asset_library import (
                character_thumbnail_path,
                character_thumbnail_recipe,
                character_thumbnail_relative_path,
            )
            character_id = str(body.get("id") or "")
            requested_recipe = str(body.get("recipe") or "").strip()
            relative = character_thumbnail_relative_path(character_id)
            cached_recipe = str(character_thumbnail_recipe(character_id).get("recipe") or "").strip()
            if requested_recipe and cached_recipe != requested_recipe:
                _log(
                    "stage-unavailable",
                    resource=resource,
                    id=character_id,
                    reason="thumbnail-recipe-stale",
                    managed_path=relative,
                    cached_recipe=cached_recipe,
                    requested_recipe=requested_recipe,
                )
                return _ok(available=False, url="", managed_path=relative)
            try:
                source = character_thumbnail_path(character_id)
            except FileNotFoundError:
                _log(
                    "stage-unavailable",
                    resource=resource,
                    id=character_id,
                    reason="thumbnail-cache-miss",
                    managed_path=relative,
                )
                return _ok(available=False, url="", managed_path=relative)
            _log("stage-local", resource=resource, id=character_id, managed_path=relative, source=str(source))
        elif resource in {"saved-file", "saved-thumb", "saved-runtime-animation"}:
            from cinter.ifserver.assets.asset_management import assets_root, ensure_saved_thumbnail
            requested_path = str(body.get("path") or "").strip().replace("\\", "/").lstrip("/")
            if not requested_path or ".." in Path(requested_path).parts:
                raise ValueError(f"Invalid saved asset path: {requested_path}")
            root = assets_root().expanduser().resolve()
            if resource == "saved-runtime-animation" and requested_path.casefold().endswith(".fbx"):
                requested_path = requested_path[:-4] + ".preview.glb"
            if resource == "saved-thumb":
                try:
                    source = ensure_saved_thumbnail(requested_path)
                except FileNotFoundError:
                    source = None
                if source is None:
                    _log("stage-unavailable", resource=resource, path=requested_path, reason="thumbnail-cache-miss", authority="local")
                    return _ok(available=False, url="", managed_path=requested_path, authority="local")
            elif resource == "saved-runtime-animation":
                from cinter.ifserver.assets.asset_library import saved_animation_preview_path
                try:
                    source = saved_animation_preview_path(str(body.get("path") or ""))
                except FileNotFoundError:
                    source = None
                if source is None or not Path(source).is_file():
                    _log("stage-unavailable", resource=resource, path=requested_path, reason="missing-local-asset", authority="local")
                    return _ok(available=False, url="", managed_path=requested_path, authority="local")
            else:
                from cinter.ifserver.assets.asset_management import resolve_saved
                try:
                    source = resolve_saved(requested_path)
                except FileNotFoundError:
                    source = None
                if source is None or not Path(source).is_file():
                    _log("stage-unavailable", resource=resource, path=requested_path, reason="missing-local-asset", authority="local")
                    return _ok(available=False, url="", managed_path=requested_path, authority="local")
            _log("stage-local", resource=resource, path=requested_path, source=str(source))
        else:
            raise ValueError(f"Unsupported staged asset resource: {resource}")
        if source is None:
            _log("stage-unavailable", resource=resource, reason="missing-on-drive")
            return _ok(available=False, url="")
        if resource == "testing-grounds-gltf":
            # The authored catalog already owns canonical UCI identity.
            # Stage it without consulting any retired migration spreadsheet.
            url = _stage_testing_grounds_tree(Path(source), testing_grounds, presentation_dir)
        elif resource == "saved-file" and Path(source).suffix.casefold() == ".gltf":
            # A Blockify GLTF is a representation package. Stage its complete
            # local dependency directory so model.bin/textures remain relative
            # to the GLTF exactly as authored.
            url = _stage_gltf_representation(Path(source), presentation_dir, cache_key=cache_key)
        else:
            url = _stage_file(Path(source), presentation_dir, cache_key=cache_key)
        _log("stage-complete", resource=resource, url=url)
        return _ok(url=url)

    raise ValueError(f"Unsupported asset command operation: {operation or '(missing)'}")
