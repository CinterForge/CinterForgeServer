#!/usr/bin/env python3
"""
product_asset_sync.py

Shared Cinter/CinterForge product asset sync for setup-time assets that live in
Cloudflare R2.  The top-level Cinter shell/PowerShell wrappers should stay thin;
this module owns the USDZ, Examples, and small Pack payload-card
publish/download flow so macOS and Windows setup behave the same way and fail
gracefully.

Operations are best-effort by design.  A missing local source folder, missing
Cloudflare provider, missing USD tool, or failed download logs a warning and the
script continues so setup can still finish.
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
from pathlib import Path, PurePosixPath
from common.unicode_paths import assistant_project_entries, archive_identity, normalized_archive_name, resolve_existing_path
from external.external_template_sources import sync_external_template_sources
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from typing import Iterable

SCRIPT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_REPO_ROOT = SCRIPT_DIR.parents[2]


def builds_root(repo_root: Path) -> Path:
    """Delegate build-root ownership to the shared CinterFileIO service."""
    from cinter.io.CinterFileIO import cinterforgeBuildsRootPath

    return cinterforgeBuildsRootPath(repo_root)

def log(message: str) -> None:
    print(f"[product_asset_sync] {message}", flush=True)


def warn(message: str) -> None:
    print(f"[product_asset_sync] WARNING: {message}", flush=True)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _pack_payload_authority_marker_path(repo_root: Path) -> Path:
    """Marker written by generate_build_assets after local Pack payload staging."""
    return builds_root(repo_root) / "Models" / ".pack_payload_cards_local_authoritative.json"


def _pack_payload_sync_blocked(repo_root: Path, action: str) -> bool:
    """Return true when Pack payload Cloudflare sync must not run.

    The local-authoritative marker is written after app-finalize generates the
    current Pack payload cards into Builds/Models.  That marker must stop
    setup/download from overwriting freshly-generated local cards with an older
    Cloudflare copy, but it must not block an explicit publish.  Publishing is
    how the freshly-generated Pack payload cards become the Cloudflare source
    that Kevin and other consumer machines download.
    """
    if os.environ.get("CINTERFORGE_ALLOW_PACK_MODEL_PAYLOAD_SYNC") == "1":
        return False
    if os.environ.get("CINTERFORGE_SKIP_PACK_MODEL_PAYLOAD_SYNC") == "1":
        log(f"Pack model payload card {action} skipped because CINTERFORGE_SKIP_PACK_MODEL_PAYLOAD_SYNC=1")
        return True
    marker = _pack_payload_authority_marker_path(repo_root)
    if marker.is_file():
        if action == "download":
            log(f"Pack model payload card {action} skipped because local generated Pack payload marker exists: {marker}")
            return True
        log(f"Pack model payload card {action} allowed because local generated Pack payload cards are authoritative: {marker}")
    return False


def _copy_tree_zip(source_dir: Path, zip_path: Path) -> bool:
    """Create a deterministic zip of source_dir when content changed."""
    source_dir = source_dir.resolve()
    entries = [p for p in sorted(source_dir.rglob("*"), key=lambda p: p.relative_to(source_dir).as_posix().lower()) if p.is_file()]
    digest = hashlib.sha256()
    filtered: list[Path] = []
    for p in entries:
        rel_parts = p.relative_to(source_dir).parts
        if any(part == ".DS_Store" or part.startswith("._") or part == "__MACOSX" for part in rel_parts):
            continue
        filtered.append(p)
        rel = p.relative_to(source_dir).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(_sha256_file(p).encode("ascii"))
        digest.update(b"\0")
    digest_text = digest.hexdigest()
    stamp_path = zip_path.with_suffix(zip_path.suffix + ".sha256")
    if zip_path.exists() and stamp_path.exists() and stamp_path.read_text(encoding="utf-8").strip() == digest_text:
        return False

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = zip_path.with_suffix(zip_path.suffix + ".tmp")
    tmp_path.unlink(missing_ok=True)
    with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        for p in filtered:
            rel = p.relative_to(source_dir).as_posix()
            info = zipfile.ZipInfo(rel)
            info.date_time = (2026, 1, 1, 0, 0, 0)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, p.read_bytes())
    tmp_path.replace(zip_path)
    stamp_path.write_text(digest_text + "\n", encoding="utf-8")
    return True


def _safe_extract_zip(zip_path: Path, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    output_root = output_dir.resolve()
    seen: dict[str, str] = {}
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = normalized_archive_name(info.filename)
            identity = archive_identity(name)
            previous = seen.get(identity)
            if previous is not None and previous != name:
                raise ValueError(
                    f"Unicode-normalized archive path collision in {zip_path}: {previous!r} and {info.filename!r}"
                )
            seen[identity] = name
            target = (output_dir / Path(*PurePosixPath(name).parts)).resolve()
            if output_root != target and output_root not in target.parents:
                raise ValueError(f"unsafe extraction target in zip {zip_path}: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)


def _replace_directory_transactionally(source_dir: Path, destination_dir: Path) -> None:
    """Replace destination_dir with source_dir, including across filesystems.

    The source may live in the system temporary directory on another drive.
    Copy it first into a sibling staging directory beside the destination, then
    perform the final rename/rollback operations entirely on the destination
    filesystem.
    """
    if not source_dir.is_dir():
        raise FileNotFoundError(f"replacement source directory does not exist: {source_dir}")

    destination_dir.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = destination_dir.with_name(destination_dir.name + ".installing")
    backup_dir = destination_dir.with_name(destination_dir.name + ".old")

    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    if backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)

    try:
        shutil.copytree(source_dir, staging_dir)
        if destination_dir.exists():
            destination_dir.replace(backup_dir)
        try:
            staging_dir.replace(destination_dir)
        except Exception:
            if destination_dir.exists():
                shutil.rmtree(destination_dir, ignore_errors=True)
            if backup_dir.exists():
                backup_dir.replace(destination_dir)
            raise
        shutil.rmtree(backup_dir, ignore_errors=True)
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)


def _run(args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> int:
    log("exec: " + " ".join(str(a) for a in args))
    try:
        child_env = None
        if env:
            child_env = os.environ.copy()
            child_env.update(env)
        completed = subprocess.run(args, cwd=str(cwd) if cwd else None, text=True, env=child_env)
        return completed.returncode
    except Exception as exc:
        warn(f"command failed to launch: {exc}")
        return 1


def _sync_script(repo_root: Path) -> Path:
    return repo_root / "CinterForgeServer" / "cinter" / "build_cinterforge" / "publishing/cloudflare_r2_sync.py"


def _normalize_script(repo_root: Path) -> Path:
    return repo_root / "CinterForgeServer" / "cinter" / "build_cinterforge" / "assets/normalize_usdz_assets.py"


def _run_cloudflare_sync(
    repo_root: Path,
    config: Path,
    provider: str,
    mode: str,
    local: Path,
    extension: str,
    *,
    prefix: str | None = None,
    no_delete: bool = False,
    env: dict[str, str] | None = None,
    allow_upload: bool = False,
) -> bool:
    script = _sync_script(repo_root)
    if not script.is_file():
        warn(f"Cloudflare sync script not found; skipped {mode} for {provider}: {script}")
        return False
    local.mkdir(parents=True, exist_ok=True)
    args = [
        sys.executable,
        str(script),
        mode,
        "--config", str(config),
        "--provider", provider,
        "--local", str(local),
        "--extension", extension,
    ]
    if prefix:
        args.extend(["--prefix", prefix])
    if no_delete:
        args.append("--no-delete")
    if mode == "upload-sync" and (allow_upload or (env or {}).get("CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED") == "1"):
        args.append("--allow-upload")
    rc = _run(args, env=env)
    if rc != 0:
        warn(f"Cloudflare {mode} failed for provider {provider}; continuing")
        return False
    return True


def _cloudflare_publish_env() -> dict[str, str]:
    return {
        "CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED": "1",
        "CINTERFORGE_SETUP_DISABLE_UPLOADS": "0",
    }


def _setup_uploads_disabled() -> bool:
    return os.environ.get("CINTERFORGE_SETUP_DISABLE_UPLOADS") == "1"


def _explicit_publish_allowed(args: argparse.Namespace) -> bool:
    return bool(
        getattr(args, "allow_upload", False)
        or os.environ.get("CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED") == "1"
    )


def _find_source_usdz_dir(cinter_root: Path, repo_root: Path) -> Path | None:
    env_path = os.environ.get("CINTERFORGE_SOURCE_USDZ_DIR")
    candidates: list[Path] = []
    if env_path:
        candidates.append(Path(env_path).expanduser())
    candidates.extend([
        builds_root(repo_root) / "Research" / "3D" / "CraftMaster" / "Minecraft Models" / "5 Exported from Reality Composer",
        cinter_root / "USD" / "USDZ" / "source",
        cinter_root / "USDZ" / "source",
        cinter_root / "CinterForgeAssets" / "USDZ",
        cinter_root / "Assets" / "USDZ",
        cinter_root / "Source" / "USDZ",
        cinter_root / "USDZ",
        repo_root / "CinterForgeAssets" / "USDZ",
        repo_root / "Assets" / "USDZ",
        repo_root / "Source" / "USDZ",
        repo_root / "USDZ",
    ])
    for candidate in candidates:
        try:
            if candidate.is_dir() and any(candidate.glob("*.usdz")):
                return candidate
        except Exception:
            continue
    return None


def publish_usdz(repo_root: Path, cinter_root: Path, config: Path, *, no_publish: bool, env: dict[str, str] | None = None) -> None:
    if os.environ.get("HOPE_SETUP_SKIP_USDZ_PUBLISH") == "1":
        log("USDZ source publish skipped because HOPE_SETUP_SKIP_USDZ_PUBLISH=1")
        return
    if platform.system() != "Darwin":
        log("USDZ source publish skipped: this machine is not macOS")
        return
    source_dir = _find_source_usdz_dir(cinter_root, repo_root)
    if source_dir is None:
        log("No local source USDZ folder found; source publish skipped")
        return
    missing_tools = [tool for tool in ("usdcat", "usdzip") if shutil.which(tool) is None]
    if missing_tools:
        warn("Local USDZ source exists, but required USD tools are missing: " + ", ".join(missing_tools))
        return
    normalize_script = _normalize_script(repo_root)
    if not normalize_script.is_file():
        warn(f"normalize_usdz_assets.py not found; USDZ source publish skipped: {normalize_script}")
        return
    upload_dir = builds_root(repo_root) / "USD" / "Upload"
    usda_dir = builds_root(repo_root) / "USD" / "USDA"
    upload_dir.mkdir(parents=True, exist_ok=True)
    usda_dir.mkdir(parents=True, exist_ok=True)
    log(f"USDZ source folder: {source_dir}")
    rc = _run([sys.executable, str(normalize_script), "--source", str(source_dir), "--runtime", str(upload_dir), "--usda", str(usda_dir)])
    if rc != 0:
        warn("USDZ normalization failed; local outputs were kept if any")
        return
    if no_publish:
        log("no-publish requested: generated local USDZ outputs but skipped Cloudflare upload")
        return
    _run_cloudflare_sync(repo_root, config, "cloudflare_r2_usdz", "upload-sync", upload_dir, ".usdz", env=env, allow_upload=True)


def publish_examples(repo_root: Path, cinter_root: Path, config: Path, *, no_publish: bool, env: dict[str, str] | None = None) -> Path | None:
    if os.environ.get("HOPE_SETUP_SKIP_EXAMPLES_PUBLISH") == "1":
        log("Examples publish skipped because HOPE_SETUP_SKIP_EXAMPLES_PUBLISH=1")
        return None
    source_dir = Path(os.environ.get("CINTERFORGE_EXAMPLES_SOURCE_DIR", "")).expanduser() if os.environ.get("CINTERFORGE_EXAMPLES_SOURCE_DIR") else builds_root(repo_root) / "Research" / "Examples"
    if not source_dir.is_dir():
        log(f"Examples source folder not found; publish skipped: {source_dir}")
        return None
    zip_path = builds_root(repo_root) / "ExamplesUpload" / "Examples.zip"
    changed = _copy_tree_zip(source_dir, zip_path)
    log(("Updated" if changed else "Unchanged") + f" Examples archive: {zip_path}")

    # The local Examples source is authoritative during setup.  Even if the
    # Cloudflare provider is missing, unavailable, or intentionally skipped,
    # install the freshly staged archive into Builds/Examples so local testing
    # immediately sees the checked-in Research/Examples content.
    try:
        _replace_folder_from_zip(zip_path, builds_root(repo_root) / "Examples")
    except Exception as exc:
        warn(f"Local Examples archive could not be installed into Builds/Examples; continuing. Detail: {exc}")

    if no_publish:
        log("no-publish requested: generated and locally installed Examples.zip but skipped Cloudflare upload")
        return zip_path
    provider = os.environ.get("HOPE_EXAMPLES_CLOUDFLARE_PROVIDER", "cloudflare_r2_examples")
    _run_cloudflare_sync(repo_root, config, provider, "upload-sync", zip_path.parent, ".zip", env=env, allow_upload=True)
    return zip_path


def _replace_folder_from_zip(zip_path: Path, dest_dir: Path) -> bool:
    hash_path = dest_dir.parent / (dest_dir.name + ".zip.sha256")
    digest = _sha256_file(zip_path)
    if dest_dir.is_dir() and hash_path.is_file() and hash_path.read_text(encoding="utf-8").strip() == digest:
        log(f"Examples already current: {dest_dir}")
        return False
    with tempfile.TemporaryDirectory(prefix="cinterforge_examples_") as td:
        temp_root = Path(td) / "Examples"
        _safe_extract_zip(zip_path, temp_root)
        _replace_directory_transactionally(temp_root, dest_dir)
    hash_path.write_text(digest + "\n", encoding="utf-8")
    log(f"Examples replaced from archive: {dest_dir}")
    return True




SOURCE_TEMPLATE_ARCHIVE_NAME = "CinterForgeSourceTemplates.zip"

def _source_template_provider() -> str:
    return os.environ.get(
        "CINTERFORGE_SOURCE_TEMPLATES_CLOUDFLARE_PROVIDER",
        os.environ.get("CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"),
    )

def _source_template_prefix() -> str:
    return os.environ.get("CINTERFORGE_SOURCE_TEMPLATES_CLOUDFLARE_PREFIX", "source-templates").strip("/")

def _source_template_root(repo_root: Path) -> Path:
    return builds_root(repo_root) / "Templates" / "Input" / "AssistantTemplates"


def _packs_are_fresh_for_publish(repo_root: Path) -> tuple[bool, str]:
    """Return whether artwork-derived Generated Templates/Packs are publishable.

    Update Assets owns successful SVG/card/Pack generation and applied state.
    Publication is gated on the successfully generated asset input digest,
    not on any separate artwork-finalization workflow.
    """
    state_dir = builds_root(repo_root) / "Intermediates" / "Dirty" / "Assets"
    applied_path = state_dir / "applied_inputs.json"
    if not applied_path.is_file():
        return False, f"Update Assets applied-state marker is missing: {applied_path}"
    try:
        applied = json.loads(applied_path.read_text(encoding="utf-8"))
        applied_digest = str(applied.get("digest") or "").strip() if isinstance(applied, dict) else ""
        if not applied_digest:
            return False, f"Update Assets applied-state marker has no digest: {applied_path}"
        from assets.compute_asset_input_state import compute as compute_asset_input_state
        current = compute_asset_input_state(repo_root)
        current_digest = str(current.get("digest") or "").strip() if isinstance(current, dict) else ""
        if not current_digest:
            return False, "Current Pack/artwork input state produced no digest"
        if current_digest != applied_digest:
            return False, f"Pack/artwork inputs changed since Update Assets (applied={applied_digest[:12]} current={current_digest[:12]})"
        return True, f"Update Assets is current (digest={current_digest[:12]})"
    except Exception as exc:
        return False, f"could not verify Update Assets freshness: {type(exc).__name__}: {exc}"


def _pack_publish_readiness(repo_root: Path) -> tuple[bool, str]:
    """Resolve current authored inputs, then decide whether Packs are clean.

    Packs and templates are generated by Update Assets. A missing/stale applied
    digest prevents publishing these outputs without blocking unrelated assets.
    """
    try:
        sync_external_template_sources(repo_root)
    except Exception as exc:
        return False, f"could not refresh external template sources before Pack freshness check: {type(exc).__name__}: {exc}"
    return _packs_are_fresh_for_publish(repo_root)

def publish_source_templates(repo_root: Path, config: Path, *, no_publish: bool, env: dict[str, str] | None = None) -> None:
    sync_external_template_sources(repo_root)
    source_root = _source_template_root(repo_root)
    if not source_root.is_dir(): raise RuntimeError(f"source template folder is missing: {source_root}")
    provider, prefix = _source_template_provider(), _source_template_prefix()
    log(f"Prepared source template folder provider={provider} prefix={prefix} root={source_root}")
    if no_publish: log("no-publish requested: skipped source template Cloudflare upload"); return
    if not _run_cloudflare_sync(repo_root, config, provider, "upload-sync", source_root, "", prefix=prefix, no_delete=False, env=env, allow_upload=True):
        raise RuntimeError("Source template Cloudflare upload failed")

def download_source_templates(repo_root: Path, config: Path) -> None:
    provider, prefix = _source_template_provider(), _source_template_prefix()
    cache = builds_root(repo_root) / "Intermediates" / "Download" / "SourceTemplatesExpanded"
    if not _run_cloudflare_sync(repo_root, config, provider, "download-sync", cache, "", prefix=prefix):
        raise RuntimeError("Source template Cloudflare download failed")
    if not any(p.is_file() for p in cache.rglob("*")): raise RuntimeError(f"Published source template folder is empty: {cache}")
    destination = _source_template_root(repo_root); destination.mkdir(parents=True, exist_ok=True)
    for src in sorted(cache.rglob("*")):
        if src.is_file():
            dst=destination/src.relative_to(cache); dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dst)
    log(f"Installed published source templates from expanded Cloudflare folder: {destination}")

def download_and_overlay_source_templates(repo_root: Path, config: Path) -> None:
    """Restore published templates, then overlay externally-authored sources."""
    download_source_templates(repo_root, config)
    sync_external_template_sources(repo_root)


GENERATED_TEMPLATE_ARCHIVE_NAME = "CinterForgeGeneratedTemplates.zip"

def _generated_template_provider() -> str:
    return os.environ.get(
        "CINTERFORGE_GENERATED_TEMPLATES_CLOUDFLARE_PROVIDER",
        os.environ.get("CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"),
    )

def _generated_template_prefix() -> str:
    return os.environ.get("CINTERFORGE_GENERATED_TEMPLATES_CLOUDFLARE_PREFIX", "generated-templates").strip("/")

def _generated_template_root(repo_root: Path) -> Path:
    return builds_root(repo_root) / "Templates" / "Output"

def publish_generated_templates(repo_root: Path, config: Path, *, no_publish: bool, env: dict[str, str] | None = None) -> None:
    source_root=_generated_template_root(repo_root); cards=sorted(source_root.glob("*.jpg")) if source_root.is_dir() else []
    if not cards: raise RuntimeError(f"generated template output is missing/empty: {source_root}")
    provider,prefix=_generated_template_provider(),_generated_template_prefix()
    log(f"Prepared generated template folder provider={provider} prefix={prefix} templates={len(cards)}")
    if no_publish: log("no-publish requested: skipped generated template Cloudflare upload"); return
    if not _run_cloudflare_sync(repo_root,config,provider,"upload-sync",source_root,"",prefix=prefix,no_delete=False,env=env,allow_upload=True): raise RuntimeError("Generated template Cloudflare upload failed")

def download_generated_templates(repo_root: Path, config: Path) -> None:
    provider,prefix=_generated_template_provider(),_generated_template_prefix(); cache=builds_root(repo_root) / 'Intermediates/Download/GeneratedTemplatesExpanded'
    if not _run_cloudflare_sync(repo_root,config,provider,"download-sync",cache,"",prefix=prefix): raise RuntimeError("Generated template Cloudflare download failed")
    cards=sorted(cache.glob("*.jpg")) if cache.is_dir() else []
    if not cards: raise RuntimeError(f"Published generated template folder contains no template cards: {cache}")
    _replace_directory_transactionally(cache, _generated_template_root(repo_root))
    log(f"Installed published generated templates from expanded Cloudflare folder: templates={len(cards)}")

RAG_ARCHIVE_NAME = "CinterForgeTemplateRAG.zip"
RAG_MANIFEST_NAME = "cinterforge-template-rag-manifest.json"
RAG_PROTECTED_RELATIVE_DIRS = {
    "CONV-CRAFTMASTER/RAG/CraftMaster_RAG",
    "CONV-CRAFTMASTER/RAG/Minecraft_RAG",
}
RAG_EXCLUDED_TEMPLATE_IDS = {
    "CONV-HOPE",
}

def _rag_provider() -> str:
    return os.environ.get(
        "CINTERFORGE_TEMPLATE_RAGS_CLOUDFLARE_PROVIDER",
        os.environ.get("CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"),
    )

def _rag_prefix() -> str:
    return os.environ.get("CINTERFORGE_TEMPLATE_RAGS_CLOUDFLARE_PREFIX", "template-rags").strip("/")

def _is_protected_rag_relative(rel: Path) -> bool:
    text = rel.as_posix().strip("/")
    return any(text == protected or text.startswith(protected + "/") for protected in RAG_PROTECTED_RELATIVE_DIRS)


def _is_excluded_rag_relative(rel: Path) -> bool:
    parts = rel.parts
    return bool(parts) and parts[0] in RAG_EXCLUDED_TEMPLATE_IDS

def _assistant_project_details(repo_root: Path) -> list[dict[str, object]]:
    """Resolve Assistant projects while retaining source-ownership metadata."""
    result: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    for entry in assistant_project_entries(repo_root):
        if not bool(entry["available"]):
            log(f"Skipping unavailable optional Assistant project: {entry['requested']}")
            continue
        project = Path(entry["path"])
        assistant_file = project / "Assistant.json"
        templates_file = project / "Templates.json"
        metadata_file: Path | None = None
        metadata: dict[str, object] = {}

        # Most Assistant projects own Assistant.json.  Template-only external/local
        # projects (notably Cinter's authored template source) intentionally expose
        # only Templates.json.  Both schemas carry the same stable assistant_id,
        # so accept either declaration rather than requiring a runtime Assistant
        # project shape from a template-source owner.
        if assistant_file.is_file():
            metadata_file = assistant_file
        elif templates_file.is_file():
            metadata_file = templates_file
            log(f"Using template-only Assistant declaration: project={project} metadata={templates_file.name}")
        else:
            # Product RAG distribution only needs projects that actually declare
            # Assistant identity here. A catalogued local template owner may be
            # validated by the Assistant staging pipeline without carrying either
            # file in this source root (Cinter is such a source). Generated-RAG
            # ownership for those cases comes from the authoritative template
            # source manifest, so do not make their local directory shape a
            # publish/download blocker.
            log(
                "Skipping Assistant project without product-RAG identity declaration: "
                f"project={project}"
            )
            continue

        loaded = json.loads(metadata_file.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise RuntimeError(f"Assistant declaration must be a JSON object: {metadata_file}")
        metadata = loaded
        assistant_id = str(metadata.get("assistant_id") or metadata.get("id") or "").strip()
        if not assistant_id:
            raise RuntimeError(f"Assistant declaration has no assistant_id: {metadata_file}")
        if assistant_id in seen_ids:
            raise RuntimeError(f"Assistant project catalog contains duplicate assistant_id: {assistant_id}")
        seen_ids.add(assistant_id)
        result.append({
            "assistant_id": assistant_id,
            "project": project,
            "optional_external": bool(entry.get("optional", False)),
        })
    return result


def _assistant_projects(repo_root: Path) -> list[tuple[str, Path]]:
    return [
        (str(entry["assistant_id"]), Path(entry["project"]))
        for entry in _assistant_project_details(repo_root)
    ]


def _declared_template_assistant_ids(repo_root: Path) -> set[str]:
    """Return Assistant IDs declared by the authoritative template-source manifest.

    Some generated template/RAG owners do not have a conventional Assistant
    project directory yet (for example Agatha / Interactive Fiction).  The
    generated source manifest is the authoritative ownership index used by the
    artwork pipeline, so publishing must recognize those same owners rather than
    silently narrowing ownership back to physical Assistant projects.
    """
    manifest = builds_root(repo_root) / "Manifest" / "assistant_template_sources.json"
    if not manifest.is_file():
        return set()
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    rows = payload.get("sources") if isinstance(payload, dict) else None
    if rows is None and isinstance(payload, list):
        rows = payload
    if not isinstance(rows, list):
        raise RuntimeError(f"Assistant template source manifest has no sources list: {manifest}")
    result: set[str] = set()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise RuntimeError(f"Invalid Assistant template source row {index} in {manifest}: {row!r}")
        assistant_id = str(row.get("assistant_id") or "").strip()
        if assistant_id:
            result.add(assistant_id)
    return result


def _declared_rag_assistant_ids(repo_root: Path) -> set[str]:
    """Return Assistant IDs declared by the authoritative generated-RAG catalog.

    Generated RAG ownership is independent of whether a physical Assistant project
    has been created yet.  The RAG workbook is the producer contract used by
    build_all_rags.py, so consumers and publishers must recognize the same owners.
    """
    workbook = repo_root / "CinterForgePlugins" / "RAG" / "CinterForge RAGs.xlsx"
    import csv
    result: set[str] = set()
    for path in sorted(workbook.parent.glob(workbook.stem + " - *.csv")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                assistant_id = str(row.get("assistant_id") or "").strip()
                if assistant_id:
                    result.add(assistant_id)
    return result


def _optional_external_assistant_ids(repo_root: Path) -> set[str]:
    """Return configured optional external Assistant IDs, even when unavailable."""
    catalog = repo_root / "CinterForgePlugins" / "Assistants" / "ExternalAssistantProjects.json"
    if not catalog.is_file():
        return set()
    payload = json.loads(catalog.read_text(encoding="utf-8"))
    values = payload.get("projects") if isinstance(payload, dict) else None
    if not isinstance(values, list):
        raise RuntimeError(f"External Assistant project catalog has no projects list: {catalog}")
    result: set[str] = set()
    for entry in values:
        if not isinstance(entry, dict) or not bool(entry.get("optional", False)):
            continue
        assistant_id = str(entry.get("assistant_id") or "").strip()
        if not assistant_id:
            raise RuntimeError(f"Optional external Assistant entry has no assistant_id: {entry!r}")
        if assistant_id in result:
            raise RuntimeError(f"External Assistant project catalog contains duplicate assistant_id: {assistant_id}")
        result.add(assistant_id)
    return result


def _remove_legacy_assistant_rag(project: Path, assistant_id: str, replacement_rag: Path) -> bool:
    """Remove obsolete project-owned generated RAG after replacement validation."""
    required = (replacement_rag / "manifest.json", replacement_rag / "records.jsonl", replacement_rag / "sources.json")
    missing = [path.name for path in required if not path.is_file()]
    if missing:
        raise RuntimeError(
            f"Refusing legacy RAG cleanup for {assistant_id}: replacement is incomplete at {replacement_rag}; "
            f"missing={','.join(missing)}"
        )
    legacy = project / "Data" / "RAG"
    if not legacy.exists():
        return False
    if not legacy.is_dir():
        raise RuntimeError(f"Legacy Assistant RAG path is not a directory: {legacy}")
    shutil.rmtree(legacy)
    data_dir = legacy.parent
    try:
        data_dir.rmdir()
    except OSError:
        pass
    log(f"Removed obsolete Assistant-owned RAG: assistant={assistant_id} path={legacy}")
    return True


def _validate_complete_assistant_rag(rag_root: Path, assistant_id: str, *, context: str) -> dict:
    required_names = ("manifest.json", "records.jsonl", "sources.json")
    missing = [name for name in required_names if not (rag_root / name).is_file()]
    if missing:
        raise RuntimeError(
            f"{context} Assistant RAG is incomplete for {assistant_id}: "
            f"root={rag_root} missing={','.join(missing)}"
        )

    manifest_path = rag_root / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"{context} Assistant RAG manifest is invalid for {assistant_id}: {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise RuntimeError(f"{context} Assistant RAG manifest is not an object for {assistant_id}: {manifest_path}")

    declared_assistant_id = str(manifest.get("assistant_id") or "").strip()
    if declared_assistant_id and declared_assistant_id != assistant_id:
        raise RuntimeError(
            f"{context} Assistant RAG owner mismatch: folder={assistant_id} "
            f"manifest={declared_assistant_id} path={manifest_path}"
        )
    return manifest


def _collect_generated_template_rags(repo_root: Path) -> list[tuple[Path, Path]]:
    """Collect generated RAG payloads from Builds/Templates/RAG."""
    root = builds_root(repo_root) / "Templates" / "RAG"
    found: list[tuple[Path, Path]] = []
    if not root.is_dir():
        return found
    import unicodedata
    authored_svg_root = builds_root(repo_root) / "Templates" / "SVG"
    known_ids = {}
    for card in authored_svg_root.rglob("*.svg"):
        if not card.stem.upper().startswith("CONV-"):
            continue
        name = unicodedata.normalize("NFC", card.stem[5:]).casefold()
        if name in known_ids:
            raise RuntimeError(f"Duplicate CONV card identity {name}: {known_ids[name]} and {card}")
        known_ids[name] = card
    for assistant_dir in sorted((path for path in root.iterdir() if path.is_dir()), key=lambda path: path.name.casefold()):
        assistant_id = assistant_dir.name
        if unicodedata.normalize("NFC", assistant_id).casefold() not in known_ids:
            raise RuntimeError(f"Builds/Templates/RAG contains unmatched CONV identity: {assistant_id}")
        _validate_complete_assistant_rag(assistant_dir, assistant_id, context="Publish input")
        for file_path in sorted(assistant_dir.rglob("*"), key=lambda path: path.as_posix().lower()):
            if not file_path.is_file() or file_path.name.startswith("._") or file_path.name == ".DS_Store":
                continue
            rel = Path(assistant_id) / file_path.relative_to(assistant_dir)
            found.append((file_path, rel))
    return found


def _build_template_rag_archive(repo_root: Path, archive_dir: Path) -> tuple[Path, int, int]:
    files = _collect_generated_template_rags(repo_root)
    if not files:
        raise RuntimeError("no generated Plugin-template RAG files were found")
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive_path = archive_dir / RAG_ARCHIVE_NAME
    manifest_files = []
    total_bytes = 0
    for source, rel in files:
        size = source.stat().st_size
        total_bytes += size
        manifest_files.append({"path": rel.as_posix(), "bytes": size, "sha256": _sha256_file(source)})
    manifest = {
        "schema": "cinterforge.assistant-rag-distribution.v3",
        "root": "Builds/RAG/<assistant_id>",
        "protected": sorted(RAG_PROTECTED_RELATIVE_DIRS),
        "excluded_templates": sorted(RAG_EXCLUDED_TEMPLATE_IDS),
        "files": manifest_files,
        "file_count": len(manifest_files),
        "total_bytes": total_bytes,
    }
    tmp_path = archive_path.with_suffix(".zip.tmp")
    tmp_path.unlink(missing_ok=True)
    with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        zf.writestr(RAG_MANIFEST_NAME, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        for source, rel in files:
            zf.write(source, rel.as_posix())
    tmp_path.replace(archive_path)
    return archive_path, len(files), total_bytes

def publish_template_rags(repo_root: Path, config: Path, *, no_publish: bool, env: dict[str, str] | None = None) -> None:
    staging_dir = builds_root(repo_root) / "Intermediates" / "Publish" / "TemplateRAG"
    try:
        archive_path, file_count, total_bytes = _build_template_rag_archive(repo_root, staging_dir)
    except Exception as exc:
        raise RuntimeError(f"Template RAG publish preparation failed: {exc}") from exc
    provider = _rag_provider()
    prefix = _rag_prefix()
    log(f"Prepared generated template RAG archive provider={provider} prefix={prefix} files={file_count} bytes={total_bytes} archive={archive_path}")
    if no_publish:
        log("no-publish requested: prepared template RAG archive but skipped Cloudflare upload")
        return
    expanded_dir = staging_dir / "expanded"
    shutil.rmtree(expanded_dir, ignore_errors=True); expanded_dir.mkdir(parents=True, exist_ok=True)
    _safe_extract_zip(archive_path, expanded_dir)
    if not _run_cloudflare_sync(repo_root, config, provider, "upload-sync", expanded_dir, "", prefix=prefix, no_delete=False, env=env, allow_upload=True):
        raise RuntimeError("Template RAG Cloudflare upload failed")

def _validate_rag_archive(extract_root: Path) -> dict:
    manifest_path = extract_root / RAG_MANIFEST_NAME
    if not manifest_path.is_file():
        raise RuntimeError(f"missing {RAG_MANIFEST_NAME}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") not in {"cinterforge.template-rag-distribution.v1", "cinterforge.assistant-rag-distribution.v2", "cinterforge.assistant-rag-distribution.v3"}:
        raise RuntimeError(f"unsupported template RAG manifest schema: {manifest.get('schema')!r}")
    entries = manifest.get("files")
    if not isinstance(entries, list) or not entries:
        raise RuntimeError("template RAG manifest contains no files")
    for entry in entries:
        rel = Path(str(entry.get("path") or ""))
        if rel.is_absolute() or ".." in rel.parts or _is_protected_rag_relative(rel) or _is_excluded_rag_relative(rel):
            raise RuntimeError(f"invalid, protected, or excluded template RAG archive path: {rel}")
        file_path = extract_root / rel
        if not file_path.is_file():
            raise RuntimeError(f"template RAG archive file missing: {rel}")
        if file_path.stat().st_size != int(entry.get("bytes", -1)) or _sha256_file(file_path) != str(entry.get("sha256") or ""):
            raise RuntimeError(f"template RAG archive verification failed: {rel}")
    return manifest

def _install_template_rag_archive(repo_root: Path, archive_path: Path) -> None:
    project_details = {
        str(entry["assistant_id"]): entry
        for entry in _assistant_project_details(repo_root)
    }
    projects = {
        assistant_id: Path(entry["project"])
        for assistant_id, entry in project_details.items()
    }
    optional_external_ids = _optional_external_assistant_ids(repo_root)
    known_assistant_ids = (
        set(projects)
        | optional_external_ids
        | _declared_template_assistant_ids(repo_root)
        | _declared_rag_assistant_ids(repo_root)
    )
    with tempfile.TemporaryDirectory(prefix="cinterforge_template_rag_restore_") as td:
        extract_root = Path(td) / "extract"
        _safe_extract_zip(archive_path, extract_root)
        manifest = _validate_rag_archive(extract_root)
        schema = manifest.get("schema")
        grouped: dict[str, list[tuple[Path, Path]]] = {}
        for entry in manifest["files"]:
            rel = Path(entry["path"])
            owner = rel.parts[0]
            if schema == "cinterforge.template-rag-distribution.v1":
                # Compatibility with the previous cloud archive. Resolve legacy
                # template folders through Assistant template declarations.
                owner = ""
                for assistant_id, project in projects.items():
                    templates_file = project / "Templates.json"
                    if not templates_file.is_file():
                        continue
                    data = json.loads(templates_file.read_text(encoding="utf-8"))
                    if any(str(t.get("template_id") or "") == rel.parts[0] for t in data.get("templates", []) if isinstance(t, dict)):
                        owner = assistant_id
                        break
                if not owner:
                    raise RuntimeError(f"legacy template RAG owner is not declared by any Assistant: {rel.parts[0]}")
                inner = Path(*rel.parts[2:])
            elif schema == "cinterforge.assistant-rag-distribution.v2":
                if len(rel.parts) < 3 or rel.parts[1] != "RAG":
                    raise RuntimeError(f"invalid legacy Assistant RAG archive path: {rel}")
                inner = Path(*rel.parts[2:])
            else:
                if len(rel.parts) < 2:
                    raise RuntimeError(f"invalid Assistant RAG archive path: {rel}")
                inner = Path(*rel.parts[1:])
            grouped.setdefault(owner, []).append((extract_root / rel, inner))

        for assistant_id, entries in grouped.items():
            destination_rag = builds_root(repo_root) / "Templates" / "RAG" / assistant_id
            staged_rag = Path(td) / "staged" / assistant_id
            for source, inner in entries:
                target = staged_rag / inner
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            rag_manifest = _validate_complete_assistant_rag(staged_rag, assistant_id, context="Downloaded archive")
            # The verified distribution archive is authoritative on a clean consumer.
            # Do not require this checkout to already know every published Assistant.
            # _validate_rag_archive has verified every path/size/SHA-256 and the RAG
            # validator above rejects any explicit conflicting assistant_id.
            if assistant_id not in known_assistant_ids:
                log(
                    "Accepted verified published RAG before local Assistant staging; "
                    f"assistant={assistant_id} destination={destination_rag}"
                )
                continue
            _replace_directory_transactionally(staged_rag, destination_rag)
            if assistant_id not in projects:
                log(
                    "Installed published RAG for unavailable optional Assistant; "
                    f"assistant={assistant_id} destination={destination_rag}"
                )
            elif bool(project_details[assistant_id]["optional_external"]):
                source_rag = projects[assistant_id] / "Data" / "RAG"
                if source_rag.exists():
                    log(
                        "Preserved externally-authored Assistant RAG source: "
                        f"assistant={assistant_id} path={source_rag}"
                    )
            else:
                _remove_legacy_assistant_rag(projects[assistant_id], assistant_id, destination_rag)
        log(f"Installed generated Assistant RAG payloads: assistants={len(grouped)} files={manifest['file_count']} bytes={manifest['total_bytes']}")

def download_template_rags(repo_root: Path, config: Path) -> None:
    """Verify a coherent RAG snapshot before installing anything.

    A previously cached expanded download can contain files from a different
    publish generation. Retry once from an empty cache, without relaxing the
    manifest's size or SHA-256 checks. A genuinely inconsistent remote publish
    still fails loudly and requires republishing the RAG payload.
    """
    provider = _rag_provider()
    prefix = _rag_prefix()
    cache_dir = builds_root(repo_root) / "Intermediates" / "Download" / "TemplateRAGExpanded"

    for attempt in range(2):
        if attempt:
            log("Template RAG verification failed; clearing downloaded cache and retrying once")
            shutil.rmtree(cache_dir, ignore_errors=True)
        if not _run_cloudflare_sync(repo_root, config, provider, "download-sync", cache_dir, "", prefix=prefix):
            raise RuntimeError("Template RAG Cloudflare download failed")
        if not (cache_dir / RAG_MANIFEST_NAME).is_file():
            raise RuntimeError(f"Template RAG manifest missing from expanded Cloudflare folder: {cache_dir}")
        try:
            # Verify the expanded files *before* making a temporary archive or
            # modifying installed Assistant RAG directories.
            _validate_rag_archive(cache_dir)
        except RuntimeError as exc:
            if attempt == 0 and "archive verification failed:" in str(exc):
                warn(f"Template RAG download is inconsistent: {exc}")
                continue
            raise RuntimeError(
                f"Published Template RAG objects do not match their manifest after a clean download: {exc}. "
                "Republish Template RAGs from the producer; do not disable integrity validation."
            ) from exc

        with tempfile.TemporaryDirectory(prefix="cinterforge_rag_install_") as td:
            archive_path = Path(td) / RAG_ARCHIVE_NAME
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
                for src in sorted(cache_dir.rglob("*")):
                    if src.is_file():
                        zf.write(src, src.relative_to(cache_dir).as_posix())
            _install_template_rag_archive(repo_root, archive_path)
        return

def _pack_payload_provider() -> str:
    return os.environ.get(
        "CINTERFORGE_PACK_MODEL_PAYLOADS_CLOUDFLARE_PROVIDER",
        os.environ.get("CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"),
    )


def _pack_payload_prefix() -> str:
    # Keep Pack DLC payload cards in their own remote prefix.  They install into
    # Builds/Models locally, but they are not the large model files managed by
    # the DLC download/bake pipeline, so never mirror the whole Models tree.
    return os.environ.get(
        "CINTERFORGE_PACK_MODEL_PAYLOADS_CLOUDFLARE_PREFIX",
        "pack-models",
    ).strip("/")


def _pack_payload_cards(models_root: Path) -> list[Path]:
    if not models_root.is_dir():
        return []
    cards: list[Path] = []
    for cards_dir in sorted(models_root.glob("*/Cards"), key=lambda p: p.as_posix().lower()):
        if not cards_dir.is_dir():
            continue
        for card in sorted(cards_dir.glob("*.jpg"), key=lambda p: p.as_posix().lower()):
            if card.is_file() and not card.name.startswith("._"):
                cards.append(card)
    return cards


def _stage_pack_payload_cards_for_sync(repo_root: Path, staging_root: Path) -> int:
    models_root = builds_root(repo_root) / "Models"
    cards = _pack_payload_cards(models_root)
    for card in cards:
        rel = card.relative_to(models_root)
        target = staging_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(card, target)
    return len(cards)


def _overlay_pack_payload_cards_from_sync(repo_root: Path, staging_root: Path) -> int:
    models_root = builds_root(repo_root) / "Models"
    if not staging_root.is_dir():
        return 0
    count = 0
    for card in sorted(staging_root.glob("*/Cards/*.jpg"), key=lambda p: p.as_posix().lower()):
        if not card.is_file() or card.name.startswith("._"):
            continue
        rel = card.relative_to(staging_root)
        target = models_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.stat().st_size == card.stat().st_size and _sha256_file(target) == _sha256_file(card):
            log(f"Pack payload card already current: Builds/Models/{rel.as_posix()}")
        else:
            shutil.copy2(card, target)
            log(f"Installed Pack payload card: Builds/Models/{rel.as_posix()}")
        count += 1
    return count


def publish_pack_model_payload_cards(repo_root: Path, config: Path, *, no_publish: bool, env: dict[str, str] | None = None) -> None:
    """Publish Pack payload cards staged under Builds/Models/<Pack>/Cards.

    The normal DLC model pipeline owns large model folders under Builds/Models.
    Pack DLCs are different: app-finalize writes small, payload-filled Pack cards
    into their own Steam DLC depot folders under Models.  Publish only those Cards
    folders through a dedicated Cloudflare prefix so we do not mirror or delete the
    large model content handled by the DLC scripts.
    """
    if _pack_payload_sync_blocked(repo_root, "publish"):
        return
    with tempfile.TemporaryDirectory(prefix="cinterforge_pack_payload_upload_") as td:
        staging_root = Path(td) / "Models"
        count = _stage_pack_payload_cards_for_sync(repo_root, staging_root)
        if count <= 0:
            warn("No Pack payload cards found under Builds/Models/*/Cards; skipped Pack payload publish")
            return
        provider = _pack_payload_provider()
        prefix = _pack_payload_prefix()
        log(f"Publishing Pack payload cards: count={count} provider={provider} prefix={prefix}")
        if no_publish:
            log("no-publish requested: staged Pack payload cards locally but skipped Cloudflare upload")
            return
        # Pack payload publishing is intentionally additive/update-only.  A
        # partially staged local tree must never delete already-published remote
        # Pack payload cards; missing rows should be fixed locally and uploaded,
        # not mirrored as destructive remote deletions.
        _run_cloudflare_sync(repo_root, config, provider, "upload-sync", staging_root, ".jpg", prefix=prefix, no_delete=True, env=env, allow_upload=True)


def _safe_cache_name(text: str) -> str:
    cleaned = []
    for ch in text.strip().replace("\\", "/"):
        if ch.isalnum() or ch in ("-", "_", "."):
            cleaned.append(ch)
        elif ch in ("/", " "):
            cleaned.append("_")
    return "".join(cleaned).strip("._") or "root"


def _pack_payload_download_cache_root(repo_root: Path, provider: str, prefix: str) -> Path:
    """Persistent non-runtime cache used to avoid re-downloading Pack payloads.

    The cache is separate from Builds/Models because Models also contains
    large model DLC folders owned by the model pipeline.  Cloudflare download-sync
    is allowed to mirror this cache safely, then this script overlays only the
    downloaded Cards/*.jpg payloads into Models.
    """
    return (
        builds_root(repo_root)
        / "Intermediates"
        / "Packs"
        / "cloudflare_cache"
        / "pack-models"
        / _safe_cache_name(provider)
        / _safe_cache_name(prefix)
    )


def download_pack_model_payload_cards(repo_root: Path, config: Path) -> None:
    """Download Pack payload cards and overlay them into Builds/Models.

    The lower-level R2 helper mirrors its target folder.  Pointing it directly at
    Builds/Models would be dangerous because the large model DLC pipeline owns
    most of that tree, so downloads land in a persistent cache first.  Keeping the
    cache persistent lets download-sync report unchanged files on later setup runs
    instead of fetching every Pack payload card into a new empty temp directory.
    """
    if _pack_payload_sync_blocked(repo_root, "download"):
        return
    provider = _pack_payload_provider()
    prefix = _pack_payload_prefix()
    staging_root = _pack_payload_download_cache_root(repo_root, provider, prefix)
    ok = _run_cloudflare_sync(repo_root, config, provider, "download-sync", staging_root, ".jpg", prefix=prefix)
    if not ok:
        return
    count = _overlay_pack_payload_cards_from_sync(repo_root, staging_root)
    if count <= 0:
        warn(f"Pack payload card download completed but no cards were present at provider={provider} prefix={prefix}")
    else:
        log(f"Pack payload cards installed into Builds/Models: count={count}")




def _shared_asset_sync_script(repo_root: Path) -> Path:
    return repo_root / "CinterForgeServer" / "cinter" / "build_cinterforge" / "assets/shared_asset_sync.py"


def _resolve_product_config(requested: Path | None) -> Path:
    """Resolve the product config consistently with setup.

    Historically maintainer commands defaulted to ~/dev/config.json while setup also
    supported ~/cfdev/config.json.  Keep an explicit existing path authoritative,
    but when the historical default is absent use the setup-compatible fallback.
    """
    env_value = os.environ.get("CINTERFORGE_CONFIG_JSON", "").strip()
    if requested is None and env_value:
        requested = Path(env_value)
    primary = (Path.home() / "dev" / "config.json").resolve()
    fallback = (Path.home() / "cfdev" / "config.json").resolve()
    candidate = (requested.expanduser().resolve() if requested is not None else primary)
    if candidate.is_file():
        return candidate
    if candidate == primary and fallback.is_file():
        log(f"Product config default not found; using setup fallback: {fallback}")
        return fallback
    return candidate


def download_shared_assets(repo_root: Path, config: Path) -> None:
    """Merge the official collaborative Assets library without deleting local-only work."""
    script = _shared_asset_sync_script(repo_root)
    if not script.is_file():
        warn(f"Shared asset sync script not found; skipped collaborative Assets download: {script}")
        return
    args = [sys.executable, str(script), "download", "--repo-root", str(repo_root), "--config", str(config)]
    log(f"Collaborative Assets merge start: local={builds_root(repo_root) / 'Assets'}")
    rc = _run(args)
    if rc != 0:
        raise RuntimeError(f"Collaborative Assets download/merge failed with exit code {rc}; local unsynced Assets were not deleted")
    log(f"Collaborative Assets merge complete: local={builds_root(repo_root) / 'Assets'}")


def publish_shared_assets(
    repo_root: Path,
    config: Path,
    *,
    no_publish: bool,
    env: dict[str, str] | None = None,
) -> None:
    """Publish new/changed files from the local Assets working set.

    This operation is explicit-only and deliberately does not publish templates, artwork,
    RAGs, examples, USDZ, or Pack payloads. Missing local assets are not deletions.
    """
    if no_publish:
        log(f"no-publish requested: kept collaborative Assets local and skipped Cloudflare upload: {builds_root(repo_root) / 'Assets'}")
        return
    script = _shared_asset_sync_script(repo_root)
    if not script.is_file():
        raise FileNotFoundError(f"Shared asset sync script not found; cannot publish Builds/InteractiveFiction/Assets: {script}")
    args = [sys.executable, str(script), "publish", "--repo-root", str(repo_root), "--config", str(config)]
    log(f"Assets working-set publish start: local={builds_root(repo_root) / 'InteractiveFiction' / 'Assets'} delete_remote_missing=False")
    rc = _run(args, env=env)
    if rc != 0:
        raise RuntimeError(f"Collaborative Assets publish failed with exit code {rc}; local Assets were kept unchanged")
    log(f"Assets working-set publish complete: local={builds_root(repo_root) / 'InteractiveFiction' / 'Assets'} delete_remote_missing=False")

def _third_party_web_tools_provider() -> str:
    return os.environ.get(
        "CINTERFORGE_WEB_TOOLS_CLOUDFLARE_PROVIDER",
        os.environ.get("CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"),
    )

def _third_party_web_tools_prefix() -> str:
    return os.environ.get("CINTERFORGE_WEB_TOOLS_CLOUDFLARE_PREFIX", "third-party-web-tools").strip("/")

def publish_third_party_web_tools(repo_root: Path, config: Path, *, no_publish: bool, env: dict[str, str] | None = None) -> None:
    from runtime.third_party_web_tools import WEB_TOOLS, archive_name, prepare_tool_archive
    staging_root = builds_root(repo_root) / "Intermediates" / "Publish" / "ThirdPartyWebTools"
    provider = _third_party_web_tools_provider(); base_prefix = _third_party_web_tools_prefix()
    for tool_name in sorted(WEB_TOOLS):
        staging = staging_root / tool_name
        archive = staging / archive_name(tool_name)
        result = prepare_tool_archive(repo_root, tool_name, archive)
        prefix = f"{base_prefix}/{tool_name}"
        log(f"Prepared {tool_name} web runtime provider={provider} prefix={prefix} sha256={result['sha256'][:12]} archive={archive}")
        if no_publish:
            log(f"no-publish requested: prepared {tool_name} web runtime but skipped Cloudflare upload")
            continue
        if not _run_cloudflare_sync(repo_root, config, provider, "upload-sync", staging, ".zip", prefix=prefix, no_delete=False, env=env, allow_upload=True):
            raise RuntimeError(f"{tool_name} web runtime Cloudflare upload failed")


# Shared and Research are independently published directory trees. They are not
# generated RAG outputs, nor the collaborative InteractiveFiction/Assets store.
DISTRIBUTED_DIRECTORY_NAMES = ("Shared", "Research")


def _distributed_directory_provider() -> str:
    return os.environ.get(
        "CINTERFORGE_DISTRIBUTED_DIRECTORIES_CLOUDFLARE_PROVIDER",
        os.environ.get("CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"),
    )


def _distributed_directory_prefix(name: str) -> str:
    return os.environ.get(
        f"CINTERFORGE_{name.upper()}_CLOUDFLARE_PREFIX", name.lower()
    ).strip("/")


def publish_distributed_directories(
    repo_root: Path,
    config: Path,
    *,
    no_publish: bool,
    env: dict[str, str] | None = None,
) -> None:
    """Publish the two external Builds trees without touching remote-only files."""
    provider = _distributed_directory_provider()
    for name in DISTRIBUTED_DIRECTORY_NAMES:
        source = builds_root(repo_root) / name
        if not source.is_dir():
            raise FileNotFoundError(f"Required distribution directory missing: {source}")
        prefix = _distributed_directory_prefix(name)
        if not prefix:
            raise ValueError(f"Empty Cloudflare prefix for {name}")
        log(f"{name} publish: provider={provider} prefix={prefix} source={source}")
        if no_publish:
            continue
        if not _run_cloudflare_sync(
            repo_root, config, provider, "upload-sync", source, "",
            prefix=prefix, no_delete=True, env=env, allow_upload=True,
        ):
            raise RuntimeError(f"{name} Cloudflare publish failed")


def download_distributed_directories(repo_root: Path, config: Path) -> None:
    """Pull Shared and Research directly into their external Builds locations."""
    provider = _distributed_directory_provider()
    for name in DISTRIBUTED_DIRECTORY_NAMES:
        destination = builds_root(repo_root) / name
        prefix = _distributed_directory_prefix(name)
        if not prefix:
            raise ValueError(f"Empty Cloudflare prefix for {name}")
        if not _run_cloudflare_sync(
            repo_root, config, provider, "download-sync", destination, "",
            prefix=prefix, no_delete=True,
        ):
            raise RuntimeError(f"{name} Cloudflare download failed")
        log(f"{name} download complete: {destination}")


def _creative_suite_provider() -> str:
    return os.environ.get("CINTERFORGE_CREATIVE_SUITE_CLOUDFLARE_PROVIDER", os.environ.get("CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"))


def _creative_suite_prefix() -> str:
    return os.environ.get("CINTERFORGE_CREATIVE_SUITE_CLOUDFLARE_PREFIX", "creative-suite").strip("/")


def publish_creative_suite(repo_root: Path, config: Path, *, no_publish: bool, env: dict[str, str] | None = None) -> None:
    source = builds_root(repo_root) / "CreativeSuite"
    if not (source / "index.html").is_file() or not (source / "DataSources" / "index.html").is_file():
        raise RuntimeError(f"Creative Suite bundle is missing/incomplete: {source}; run ./Cinter setup --update-data")
    staging = builds_root(repo_root) / "Intermediates" / "Publish" / "CreativeSuite"
    if staging.exists(): shutil.rmtree(staging)
    shutil.copytree(source, staging, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    provider, prefix = _creative_suite_provider(), _creative_suite_prefix()
    files = sum(1 for path in staging.rglob("*") if path.is_file())
    log(f"Prepared Creative Suite bundle provider={provider} prefix={prefix} files={files} root={staging}")
    if no_publish:
        log("no-publish requested: prepared Creative Suite bundle but skipped Cloudflare upload")
        return
    if not _run_cloudflare_sync(repo_root, config, provider, "upload-sync", staging, "", prefix=prefix, no_delete=False, env=env, allow_upload=True):
        raise RuntimeError("Creative Suite Cloudflare upload failed")


def download_creative_suite(repo_root: Path, config: Path) -> None:
    provider, prefix = _creative_suite_provider(), _creative_suite_prefix()
    staging = builds_root(repo_root) / "Intermediates" / "Download" / "CreativeSuite"
    if staging.exists(): shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    if not _run_cloudflare_sync(repo_root, config, provider, "download-sync", staging, "", prefix=prefix, no_delete=False):
        raise RuntimeError("Creative Suite Cloudflare download failed")
    if not (staging / "index.html").is_file() or not (staging / "DataSources" / "index.html").is_file():
        raise RuntimeError(f"Published Creative Suite download is incomplete: {staging}")
    destination = builds_root(repo_root) / "CreativeSuite"
    destination.mkdir(parents=True, exist_ok=True)
    # Overlay the complete published Creative Suite application. User-installed search databases live in Builds/Databases, outside this tree.
    for item in staging.iterdir():
        target = destination / item.name
        if item.name in {"Installed"}: continue
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)
    log(f"Installed published Creative Suite bundle: {destination}")


SEARCH_INDEX_SPECS = (
    ("Objaverse", "ObjaverseSearch", "objaverse_index.db"),
    ("PD12M", "PD12MSearch", "pd12m_index.db"),
    ("Mixamo", "MixamoSearch", "mixamo_index.db"),
    ("Openclipart", "OpenclipartSearch", "openclipart_index.db"),
    ("Kenney", "KenneySearch", "kenney_index.db"),
    ("Incompetech", "IncompetechSearch", "incompetech_index.db"),
    ("Heroicons", "HeroiconsSearch", "heroicons_index.db"),
    ("Lucide", "LucideSearch", "lucide_index.db"),
    ("Poly Haven", "PolyhavenSearch", "polyhaven_index.db"),
)


def _search_index_provider() -> str:
    return os.environ.get(
        "CINTERFORGE_SEARCH_INDEX_CLOUDFLARE_PROVIDER",
        os.environ.get("CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"),
    )


def _search_index_prefix(folder: str) -> str:
    base = os.environ.get("CINTERFORGE_SEARCH_INDEX_CLOUDFLARE_PREFIX", "search-indexes").strip("/")
    return f"{base}/{folder}"


def publish_search_indexes(repo_root: Path, config: Path, *, no_publish: bool, env: dict[str, str] | None = None) -> None:
    """Publish each large search database independently.

    The SQLite files are already the finished product artifacts.  Do not wrap them
    in one archive: doing so would turn a one-index change into a multi-gigabyte
    repack/upload.  Cloudflare sync compares each independently published object.
    """
    provider = _search_index_provider()
    for label, folder, filename in SEARCH_INDEX_SPECS:
        local_dir = builds_root(repo_root) / "Databases" / folder
        db = local_dir / filename
        if not db.is_file() or db.stat().st_size < 4096:
            raise RuntimeError(f"{label} search index is missing/incomplete: {db}; run ./Cinter setup --update-data")
        prefix = _search_index_prefix(folder)
        log(f"Prepared {label} search index provider={provider} prefix={prefix} size={db.stat().st_size} path={db}")
        if no_publish:
            log(f"no-publish requested: kept {label} search index local and skipped Cloudflare upload")
            continue
        if not _run_cloudflare_sync(repo_root, config, provider, "upload-sync", local_dir, ".db", prefix=prefix, no_delete=False, env=env, allow_upload=True):
            raise RuntimeError(f"{label} search-index Cloudflare upload failed")


def download_search_indexes(repo_root: Path, config: Path) -> None:
    """Install the finished provider-owned search databases; consumer setup never rebuilds them."""
    provider = _search_index_provider()
    for label, folder, filename in SEARCH_INDEX_SPECS:
        local_dir = builds_root(repo_root) / "Databases" / folder
        prefix = _search_index_prefix(folder)
        if not _run_cloudflare_sync(repo_root, config, provider, "download-sync", local_dir, ".db", prefix=prefix, no_delete=False):
            raise RuntimeError(f"{label} search-index Cloudflare download failed")
        db = local_dir / filename
        if not db.is_file() or db.stat().st_size < 4096:
            raise RuntimeError(f"{label} search-index download completed but database is missing/incomplete: {db}")
        log(f"Installed published {label} search index: {db} ({db.stat().st_size} bytes)")


DEVELOPER_RUNTIME_ARCHIVE_NAME = "CinterForgeDeveloperRuntime.zip"

def _developer_runtime_provider() -> str:
    return os.environ.get("CINTERFORGE_DEVELOPER_RUNTIME_CLOUDFLARE_PROVIDER", os.environ.get("CINTERFORGE_PACKS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"))

def _developer_runtime_base_prefix() -> str:
    return os.environ.get("CINTERFORGE_DEVELOPER_RUNTIME_CLOUDFLARE_PREFIX", "developer-runtime").strip("/")

def _developer_runtime_platform_id() -> str:
    system = platform.system(); machine = platform.machine().lower()
    if system == "Darwin" and machine == "arm64": return "Darwin-arm64"
    if system == "Windows": return "Windows-x86"
    return f"{system}-{platform.machine()}"

def _developer_runtime_prefix(platform_id: str | None = None) -> str:
    target = platform_id or _developer_runtime_platform_id()
    return f"{_developer_runtime_base_prefix()}/{target}"

def _validate_update_data_publish_readiness(repo_root: Path) -> dict[str, Any]:
    path = builds_root(repo_root) / "Manifest" / "update_data_report.json"
    if not path.is_file():
        raise RuntimeError(
            f"Publish requires a successful current update-data readiness report: {path}. "
            "Run ./Cinter setup --update-data and resolve every DISTRIBUTION READINESS failure before Publish."
        )
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Update-data readiness report is unreadable: {path}: {exc}") from exc
    if report.get("schema") != "cinterforge.update-data-readiness.v1":
        raise RuntimeError(f"Unsupported update-data readiness report schema: {report.get('schema')!r}")
    failed = [str(x.get("name") or "unknown") for x in report.get("distribution_readiness", []) if not x.get("ok")]
    if not report.get("publish_ready") or failed:
        suffix = f" Failed checks: {', '.join(failed)}" if failed else ""
        raise RuntimeError("Publish blocked: update-data distribution readiness is NOT READY." + suffix)
    return report


def publish_developer_runtime(repo_root: Path, config: Path, *, no_publish: bool, env: dict[str, str] | None = None) -> None:
    from runtime.developer_runtime_bundle import prepare_target_directory
    provider = _developer_runtime_provider()
    # The Mac maintainer is the producer for every desktop target.  Publish both
    # independently addressable consumer components from its already-staged
    # target artifacts; Windows is never a producer requirement.
    targets = [_developer_runtime_platform_id()]
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        targets = ["Darwin-arm64", "Windows-x86"]
    for target in targets:
        staging = builds_root(repo_root) / 'Intermediates/Publish/DeveloperRuntimeTargets' / target
        result = prepare_target_directory(repo_root, staging, target)
        prefix = _developer_runtime_prefix(target)
        log(f"Prepared developer runtime target={target} provider={provider} prefix={prefix} roots={len(result.get('roots', []))}")
        if no_publish:
            log(f"no-publish requested: skipped {target} developer runtime Cloudflare upload")
            continue
        if not _run_cloudflare_sync(repo_root, config, provider, "upload-sync", staging, "", prefix=prefix,
                                    no_delete=False, env=env, allow_upload=True):
            raise RuntimeError(f"Developer runtime Cloudflare upload failed for {target}")

def download_developer_runtime(repo_root: Path, config: Path) -> None:
    from runtime.developer_runtime_bundle import install_directory
    cache=builds_root(repo_root) / 'Intermediates/Download/DeveloperRuntimeExpanded'; provider,prefix=_developer_runtime_provider(),_developer_runtime_prefix()
    if not _run_cloudflare_sync(repo_root,config,provider,"download-sync",cache,"",prefix=prefix): raise RuntimeError("Developer runtime Cloudflare download failed")
    result=install_directory(repo_root,cache); log(f"Installed published developer runtime: roots={','.join(x['path'] for x in result.get('roots', []))}")

def download_third_party_web_tools(repo_root: Path, config: Path) -> None:
    from runtime.third_party_web_tools import WEB_TOOLS, _validate_tool_root, archive_name, install_tool_archive
    cache_root = builds_root(repo_root) / "Intermediates" / "Download" / "ThirdPartyWebTools"
    provider = _third_party_web_tools_provider(); base_prefix = _third_party_web_tools_prefix()
    installed = []
    preserved = []
    for tool_name in sorted(WEB_TOOLS):
        cache = cache_root / tool_name; prefix = f"{base_prefix}/{tool_name}"
        if not _run_cloudflare_sync(repo_root, config, provider, "download-sync", cache, ".zip", prefix=prefix):
            raise RuntimeError(f"{tool_name} web runtime Cloudflare download failed")
        archive = cache / archive_name(tool_name)
        if archive.is_file():
            install_tool_archive(repo_root, tool_name, archive); installed.append(tool_name)
            continue

        # During the component migration, Blockbench and CodeOSS still have a
        # durable repository-owned consumer package under CinterForgeVendor.
        # Plain Setup must be able to bootstrap from that package before the new
        # independently-published Cloudflare component exists.  This is a binary
        # consumer restore only: it never acquires source or invokes Git/npm/Node.
        existing_root = builds_root(repo_root) / "InteractiveFiction" / tool_name
        vendor_restore_error = None
        try:
            _validate_tool_root(existing_root, tool_name)
        except Exception as initial_exc:
            # GraphViz and Bocfel are also shipped as repository-owned IFPlayer
            # runtime libraries.  On a plain consumer Setup these checked-in
            # runtime bytes are already sufficient; do not require the
            # maintainer-only Builds tree, Cloudflare migration component, or
            # any npm/Git producer work merely to validate Setup.
            packaged_runtime = repo_root / "CinterForgeWebApp" / "static" / "Code" / "IFPlayer" / "Runtime" / "Libs" / ("Graphviz" if tool_name == "GraphViz" else tool_name)
            packaged_required = {
                "GraphViz": ("package.json", "dist/viz.js"),
                "Bocfel": ("bocfel.js", "bocfel.wasm", "asyncglk.js"),
            }.get(tool_name)
            if packaged_required is not None:
                missing_packaged = [name for name in packaged_required if not (packaged_runtime / name).is_file()]
                if not missing_packaged:
                    preserved.append(tool_name)
                    log(f"Cloudflare component absent for {tool_name}; using packaged IFPlayer runtime: {packaged_runtime}")
                    continue
                initial_exc = RuntimeError(
                    f"{tool_name} packaged IFPlayer runtime is incomplete at {packaged_runtime}: "
                    + ", ".join(missing_packaged)
                )
            try:
                from runtime.client_vendor import TOOLS as CLIENT_VENDOR_TOOLS, install_tool as install_client_vendor_tool
                if tool_name not in CLIENT_VENDOR_TOOLS:
                    raise initial_exc
                vendor_archive = repo_root / "CinterForgeWebApp" / "static" / "Code" / "Libs" / "CinterForgeVendor" / f"{tool_name}.cflib"
                if not vendor_archive.is_file():
                    raise RuntimeError(f"durable client-vendor package is missing: {vendor_archive}")
                install_client_vendor_tool(repo_root, tool_name)
                _validate_tool_root(existing_root, tool_name)
                preserved.append(tool_name)
                log(f"Cloudflare component absent for {tool_name}; restored durable client-vendor package: {vendor_archive}")
                continue
            except Exception as exc:
                vendor_restore_error = exc
            raise RuntimeError(
                f"{tool_name} web runtime is absent from Cloudflare prefix {prefix!r}, "
                f"no valid packaged runtime is installed at {existing_root}, and durable client-vendor restore failed: "
                f"{vendor_restore_error}"
            ) from vendor_restore_error
        preserved.append(tool_name)
        log(f"Cloudflare component absent for {tool_name}; preserved validated packaged runtime: {existing_root}")
    if installed:
        log(f"Installed published third-party web runtimes: tools={','.join(installed)}")
    if preserved:
        log(f"Preserved validated packaged third-party web runtimes: tools={','.join(preserved)}")


def publish_interactive_fiction_product(
    repo_root: Path,
    config: Path,
    *,
    no_publish: bool,
    env: dict[str, str] | None = None,
) -> None:
    """Publish the complete consumer-ready Interactive Fiction product content.

    Normal setup already installs these bundles.  Full product publish must therefore
    publish them as part of the same product release, rather than requiring a separate
    maintainer-only command.  This is intentionally *not* part of publish-assets.
    """
    script = repo_root / "CinterForgeServer" / "cinter" / "build_cinterforge" / "interactiveFiction/publish_interactive_fiction.py"
    if not script.is_file():
        raise FileNotFoundError(f"Interactive Fiction publish script not found: {script}")
    if no_publish:
        log("no-publish requested: Interactive Fiction product bundle upload skipped")
        return
    args = [
        sys.executable,
        str(script),
        "--repo-root",
        str(repo_root),
        "--config",
        str(config),
    ]
    log("Interactive Fiction product publish start: expanded Starter Pack resources (published games use their own stable paths; browser runtimes publish separately)")
    rc = _run(args, env=env)
    if rc != 0:
        raise RuntimeError(
            "Interactive Fiction product publish failed with exit code "
            f"{rc}; refusing to report a complete product publish"
        )
    log("Interactive Fiction product publish complete")


def download_runtime_assets(repo_root: Path, config: Path) -> None:
    if os.environ.get("HOPE_SETUP_SKIP_CLOUDFLARE_DOWNLOADS") == "1":
        log("Cloudflare download syncs skipped because HOPE_SETUP_SKIP_CLOUDFLARE_DOWNLOADS=1")
        return
    registry_dir = builds_root(repo_root) / "Registry" / "Output" / "zips"
    usdz_dir = builds_root(repo_root) / "USD" / "USDZ" / "assets"
    examples_download_dir = builds_root(repo_root) / "ExamplesDownload"
    _run_cloudflare_sync(repo_root, config, "cloudflare_r2_registry", "download-sync", registry_dir, "")
    _run_cloudflare_sync(repo_root, config, "cloudflare_r2_usdz", "download-sync", usdz_dir, ".usdz")
    provider = os.environ.get("HOPE_EXAMPLES_CLOUDFLARE_PROVIDER", "cloudflare_r2_examples")
    if _run_cloudflare_sync(repo_root, config, provider, "download-sync", examples_download_dir, ".zip"):
        examples_zip = examples_download_dir / "Examples.zip"
        if examples_zip.is_file():
            try:
                _replace_folder_from_zip(examples_zip, builds_root(repo_root) / "Examples")
            except Exception as exc:
                warn(f"Examples archive could not be unpacked; keeping existing Builds/Examples. Detail: {exc}")
        else:
            warn(f"Examples download sync completed but Examples.zip was not found in {examples_download_dir}")
    elif (builds_root(repo_root) / "Examples").is_dir():
        log("Examples download skipped/failed, but local Builds/Examples already exists; keeping it")
    download_and_overlay_source_templates(repo_root, config)
    download_template_rags(repo_root, config)
    download_generated_templates(repo_root, config)
    log("Search indexes are on-demand assets; setup does not download them")
    download_third_party_web_tools(repo_root, config)
    download_developer_runtime(repo_root, config)
    download_pack_model_payload_cards(repo_root, config)
    # Collaborative IF/game Assets are synchronized by the application itself.
    # Product setup/download must not merge or otherwise manage that workspace.



def _write_publish_report(repo_root: Path, steps: list[dict], *, dry_run: bool = False) -> dict:
    """Persist and print the authoritative full-product Publish result."""
    from datetime import datetime, timezone

    required_failures = [step for step in steps if step.get("required", True) and step.get("status") == "failed"]
    required_skips = [step for step in steps if step.get("required", True) and step.get("status") == "skipped"]
    ready = not dry_run and not required_failures and not required_skips
    report = {
        "schema": "cinterforge.publish-readiness.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ok": ready,
        "consumer_setup_ready": ready,
        "dry_run": dry_run,
        "steps": steps,
    }
    path = builds_root(repo_root) / "Manifest" / "publish_report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    log("===== PUBLISH READINESS =====")
    for step in steps:
        status = str(step.get("status", "failed")).upper()
        detail = str(step.get("reason") or step.get("detail") or "").strip()
        suffix = f": {detail}" if detail else ""
        log(f"[{status}] {step.get('name', 'unknown')}{suffix}")
    log(f"PUBLISH: {'SUCCESS' if ready else ('DRY RUN' if dry_run else 'FAILED')}")
    log(f"CONSUMER SETUP READINESS: {'READY' if ready else 'NOT READY'}")
    log(f"Publish report: {path}")
    return report


def _publish_report_step(steps: list[dict], name: str, func, *, required: bool = True):
    """Run one Publish surface and retain actionable failure detail."""
    try:
        result = func()
    except Exception as exc:
        steps.append({
            "name": name, "status": "failed", "ok": False, "required": required,
            "reason": f"{type(exc).__name__}: {exc}",
        })
        if required:
            raise
        return None
    steps.append({"name": name, "status": "ok", "ok": True, "required": required})
    return result


def _publish_report_skip(steps: list[dict], name: str, reason: str, *, required: bool = False) -> None:
    steps.append({
        "name": name, "status": "skipped", "ok": not required, "required": required, "reason": reason,
    })

def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Sync Cinter/CinterForge product assets.")
    ap.add_argument("command", choices=["setup-sync", "publish", "publish-assets", "publish-search-indexes", "download"])
    ap.add_argument("--repo-root", default=str(DEFAULT_REPO_ROOT), help="CinterForge repo root")
    ap.add_argument("--cinter-root", default="", help="Parent Cinter repo root")
    ap.add_argument("--config", default="", help="Internal product config. Defaults to CINTERFORGE_CONFIG_JSON, then ~/dev/config.json, then ~/cfdev/config.json")
    ap.add_argument("--no-publish", action="store_true")
    ap.add_argument("--skip-usdz", action="store_true")
    ap.add_argument("--skip-examples", action="store_true")
    ap.add_argument("--skip-pack-payloads", action="store_true", help="Do not publish or download Pack DLC payload cards")
    ap.add_argument("--skip-downloads", action="store_true")
    ap.add_argument("--only-template-rags", action="store_true", help="Download and restore only the published generated template RAG archive")
    ap.add_argument("--only-source-templates", action="store_true", help="Download and restore only the published source template archive")
    ap.add_argument("--only-asset-inputs", action="store_true", help="Download source templates and generated template RAGs only")
    ap.add_argument("--allow-upload", action="store_true", help="Explicitly allow Cloudflare uploads. Required for publish operations; setup-sync is always download-only.")
    ap.add_argument("--only-shared-assets", action="store_true", help="With publish, upload only Builds/InteractiveFiction/Assets; do not publish templates, artwork-derived output, RAGs, examples, USDZ, or Pack payloads")
    args = ap.parse_args(argv)

    repo_root = Path(args.repo_root).expanduser().resolve()
    cinter_root = Path(args.cinter_root).expanduser().resolve() if args.cinter_root else repo_root.parent.resolve()
    config = _resolve_product_config(Path(args.config) if args.config else None)
    # A wrong checkout or missing credentials must fail the calling update/setup
    # command.  A successful exit here would falsely report completed staging.
    if not (repo_root / "CinterForgeServer" / "cinter" / "build_cinterforge").is_dir() or not (repo_root / "CinterForgePlugins").is_dir():
        warn(f"invalid CinterForge repo root for asset sync: {repo_root}")
        return 2
    if args.command in ("publish", "publish-assets", "publish-search-indexes", "setup-sync", "download") and not config.is_file():
        warn(f"product config not found: {config}")
        return 2

    if args.command == "setup-sync":
        log("setup-sync is download-only; publishing/uploading is disabled for setup")
        args.no_publish = True

    if args.command in ("publish", "publish-assets", "publish-search-indexes"):
        publish_label = args.command
        if args.no_publish:
            log(f"{publish_label} --no-publish requested: Cloudflare uploads remain disabled")
            publish_env = dict(os.environ)
            publish_env.pop("CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED", None)
        else:
            if _setup_uploads_disabled():
                warn(f"{publish_label} refused because CINTERFORGE_SETUP_DISABLE_UPLOADS=1; setup/tester machines are download-only")
                return 2
            if not _explicit_publish_allowed(args):
                warn(f"{publish_label} refused because uploads were not explicitly allowed; set CINTERFORGE_CLOUDFLARE_UPLOADS_ALLOWED=1 or pass --allow-upload")
                return 2
            publish_env = _cloudflare_publish_env()

        if args.command == "publish-search-indexes":
            log("Search-index-only publish: syncing finished Objaverse, PD12M, and Mixamo databases; no archives are created")
            publish_search_indexes(repo_root, config, no_publish=args.no_publish, env=publish_env)
        elif args.command == "publish-assets" or args.only_shared_assets:
            log("Assets-only publish: uploading new/changed files from the local Builds/InteractiveFiction/Assets working set; remote-only assets are preserved; templates/artwork/RAGs/examples/USDZ/Packs are untouched")
            publish_shared_assets(repo_root, config, no_publish=args.no_publish, env=publish_env)
            # This is an exclusive maintenance operation.  Do not fall through
            # into any setup/download/product synchronization after Assets finish.
            log("Assets-only publish complete; stopping before all non-Asset synchronization.")
            return 0
        else:
            publish_steps: list[dict] = []
            publish_failed = False

            def run_publish_step(name, func, *, required=True):
                nonlocal publish_failed
                try:
                    return _publish_report_step(publish_steps, name, func, required=required)
                except Exception as exc:
                    publish_failed = True
                    warn(f"{name} publish failed: {type(exc).__name__}: {exc}")
                    return None

            if args.skip_usdz:
                _publish_report_skip(publish_steps, "USDZ assets", "--skip-usdz supplied")
            else:
                run_publish_step("USDZ assets", lambda: publish_usdz(repo_root, cinter_root, config, no_publish=args.no_publish, env=publish_env), required=False)
            if args.skip_examples:
                _publish_report_skip(publish_steps, "Examples", "--skip-examples supplied")
            else:
                run_publish_step("Examples", lambda: publish_examples(repo_root, cinter_root, config, no_publish=args.no_publish, env=publish_env), required=False)

            run_publish_step("Shared and Research", lambda: publish_distributed_directories(repo_root, config, no_publish=args.no_publish, env=publish_env))
            run_publish_step("Source templates", lambda: publish_source_templates(repo_root, config, no_publish=args.no_publish, env=publish_env), required=False)
            run_publish_step("Creative Suite", lambda: publish_creative_suite(repo_root, config, no_publish=args.no_publish, env=publish_env))
            run_publish_step("Template RAGs", lambda: publish_template_rags(repo_root, config, no_publish=args.no_publish, env=publish_env))

            run_publish_step("Search indexes", lambda: publish_search_indexes(repo_root, config, no_publish=args.no_publish, env=publish_env))

            artwork_fresh, artwork_freshness_reason = _pack_publish_readiness(repo_root)
            if artwork_fresh:
                log(f"Generated template publish enabled: {artwork_freshness_reason}")
                run_publish_step("Generated templates", lambda: publish_generated_templates(repo_root, config, no_publish=args.no_publish, env=publish_env))
            else:
                # Generated templates require a current successful Update Assets run.
                # Stale inputs must prevent those bytes from publishing, but must not
                # block independent runtimes/libraries needed by consumer Setup.
                _publish_report_skip(publish_steps, "Generated templates", artwork_freshness_reason, required=False)
                warn(
                    "Generated template publish skipped because Update Assets is not current: "
                    f"{artwork_freshness_reason}. Independent runtime/library Publish will continue."
                )

            readiness = run_publish_step("Update-data readiness", lambda: _validate_update_data_publish_readiness(repo_root))
            if readiness is not None:
                log(f"Update-data publish readiness verified: report={builds_root(repo_root) / 'Manifest' / 'update_data_report.json'} generated_at={readiness.get('generated_at')} ")
                # Carry optional producer skips (notably Registry on machines without
                # registry source data) into the final Publish report verbatim.
                for check in readiness.get("distribution_readiness", []):
                    if check.get("status") == "skipped" and check.get("optional"):
                        _publish_report_skip(
                            publish_steps,
                            str(check.get("name") or "Optional update-data surface"),
                            str(check.get("reason") or "optional producer input unavailable"),
                            required=False,
                        )

            if not publish_failed:
                # Collaborative IF/game Assets are owned by the in-app collaboration
                # workflow, not by product Publish.  Keep the explicit publish-assets
                # maintenance command separate, but never touch collaboration here.
                _publish_report_skip(
                    publish_steps,
                    "Shared Interactive Fiction assets",
                    "managed by in-app collaboration; excluded from product Publish",
                    required=False,
                )
                run_publish_step("Third-party Web runtime", lambda: publish_third_party_web_tools(repo_root, config, no_publish=args.no_publish, env=publish_env))
                run_publish_step("Developer runtime", lambda: publish_developer_runtime(repo_root, config, no_publish=args.no_publish, env=publish_env))
                run_publish_step("Interactive Fiction product", lambda: publish_interactive_fiction_product(repo_root, config, no_publish=args.no_publish, env=publish_env))
            else:
                _publish_report_skip(
                    publish_steps,
                    "Shared Interactive Fiction assets",
                    "managed by in-app collaboration; excluded from product Publish",
                    required=False,
                )
                for name in ("Third-party Web runtime", "Developer runtime", "Interactive Fiction product"):
                    _publish_report_skip(publish_steps, name, "blocked by earlier required Publish failure", required=True)

            if args.skip_pack_payloads:
                _publish_report_skip(publish_steps, "Pack payloads", "--skip-pack-payloads supplied", required=False)
            elif artwork_fresh and not publish_failed:
                run_publish_step("Pack payloads", lambda: publish_pack_model_payload_cards(repo_root, config, no_publish=args.no_publish, env=publish_env))
            elif not artwork_fresh:
                # Pack payloads require a current successful Update Assets run.
                # Keep the freshness gate, but do not make unrelated consumer runtime
                # publication fail merely because Packs are intentionally unfinished.
                _publish_report_skip(publish_steps, "Pack payloads", artwork_freshness_reason, required=False)
            else:
                _publish_report_skip(publish_steps, "Pack payloads", "blocked by earlier required Publish failure", required=True)

            report = _write_publish_report(repo_root, publish_steps, dry_run=args.no_publish)
            if not report.get("consumer_setup_ready"):
                return 1

    if args.command in ("setup-sync", "download") and not args.skip_downloads:
        if args.only_asset_inputs:
            log("Downloading and restoring published source templates and generated template RAGs")
            download_and_overlay_source_templates(repo_root, config)
            download_template_rags(repo_root, config)
        elif args.only_source_templates:
            log("Downloading and restoring published source templates only")
            download_and_overlay_source_templates(repo_root, config)
        elif args.only_template_rags:
            log("Downloading and restoring published generated template RAGs only")
            download_template_rags(repo_root, config)
        else:
            download_distributed_directories(repo_root, config)
            download_creative_suite(repo_root, config)
            if args.skip_pack_payloads:
                os.environ["CINTERFORGE_SKIP_PACK_MODEL_PAYLOAD_SYNC"] = "1"
                log("Pack payload download/install skipped because --skip-pack-payloads was supplied")
            download_runtime_assets(repo_root, config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
