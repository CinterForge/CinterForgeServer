#!/usr/bin/env python3
"""One-time migration of expanded Interactive Fiction assets to canonical R2 paths.

This deliberately does *not* use the historical bundle transport.  Every file below
Builds/Assets is published at the same relative path below the
configured R2 asset prefix (normally ``assets``).

Safety contract:
  * existing remote objects are never overwritten;
  * remote objects are never deleted;
  * a same-path size mismatch is reported as a conflict and makes the run fail;
  * after upload, every local file is verified to exist remotely at the same size.

Once this reports success on each maintainer machine, the old transport ZIPs can be
retired separately.  This script never deletes those ZIPs.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Import the central storage authority even when invoked as a standalone script.
_CINTERFORGE_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_CINTERFORGE_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_CINTERFORGE_SERVER_ROOT))

from cf.io.CinterIO import cinterforgeBuildsRootPath, cinterforgeApplicationRootPath

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))

import argparse
import os
from pathlib import Path
import sys

from publishing import cloudflare_r2_sync as r2
def _log(message: str) -> None:
    print(f"[publish_expanded_assets] {message}", flush=True)


def publish_missing(*, cfg: dict, local_root: Path, prefix: str, dry_run: bool = False) -> dict[str, int]:
    local_root = local_root.expanduser().resolve()
    if not local_root.is_dir():
        raise FileNotFoundError(f"Asset root does not exist: {local_root}")

    prefix = r2._trim_slashes(prefix or cfg.get("object_prefix") or "assets")
    local = r2._local_files(local_root, "")
    remote = r2._list_remote(cfg, prefix)
    _log(f"scan local={local_root} files={len(local)} remote={cfg['bucket']}/{prefix} objects={len(remote)}")

    missing: list[tuple[str, Path]] = []
    conflicts: list[str] = []
    existing = 0
    for rel, path in sorted(local.items()):
        item = remote.get(rel)
        if item is None:
            missing.append((rel, path))
            continue
        local_size = path.stat().st_size
        remote_size = int(item.get("size", -1))
        if remote_size != local_size:
            conflicts.append(f"{rel}: local={local_size} remote={remote_size}")
        else:
            existing += 1

    _log(f"plan existing={existing} missing={len(missing)} conflicts={len(conflicts)}")
    if conflicts:
        for conflict in conflicts[:50]:
            _log(f"CONFLICT {conflict}")
        if len(conflicts) > 50:
            _log(f"CONFLICT ... {len(conflicts) - 50} more")
        raise RuntimeError(
            "Refusing to overwrite existing canonical asset object(s) with different sizes. "
            "Resolve the conflicts explicitly before migration."
        )

    if dry_run:
        for rel, path in missing:
            _log(f"would-upload {rel} size={r2._fmt_bytes(path.stat().st_size)}")
        return {"local": len(local), "existing": existing, "uploaded": 0, "missing": len(missing)}

    # Direct browser retrieval is part of the canonical asset contract.  Ensure the
    # bucket permits GET/HEAD before adding more canonical objects.
    r2.ensure_public_asset_cors(cfg)

    uploaded = 0
    uploaded_bytes = 0
    total_bytes = sum(path.stat().st_size for _, path in missing)
    for index, (rel, path) in enumerate(missing, start=1):
        key = f"{prefix}/{rel}" if prefix else rel
        size = path.stat().st_size
        _log(f"upload start {rel} ({index}/{len(missing)}) size={r2._fmt_bytes(size)} -> {key}")
        r2._put_file(cfg, key, path, uploaded_before=uploaded_bytes, upload_total=total_bytes)
        uploaded += 1
        uploaded_bytes += size
        _log(f"upload done {rel} ({index}/{len(missing)})")

    verified = r2._list_remote(cfg, prefix)
    failures: list[str] = []
    for rel, path in sorted(local.items()):
        item = verified.get(rel)
        if item is None:
            failures.append(f"missing: {rel}")
            continue
        local_size = path.stat().st_size
        remote_size = int(item.get("size", -1))
        if local_size != remote_size:
            failures.append(f"size mismatch: {rel} local={local_size} remote={remote_size}")
    if failures:
        preview = "; ".join(failures[:20])
        if len(failures) > 20:
            preview += f"; ... {len(failures) - 20} more"
        raise RuntimeError(f"Expanded asset verification failed: {preview}")

    _log(
        f"complete local={len(local)} existing={existing} uploaded={uploaded} "
        f"uploaded_bytes={r2._fmt_bytes(uploaded_bytes)} verified={len(local)}"
    )
    return {"local": len(local), "existing": existing, "uploaded": uploaded, "missing": 0}


# Public-website staging shares the existing R2 client, but never mirrors private
# dependency archives or local Builds paths into a public catalog.
import csv
import hashlib
import json
import re
import shutil
import urllib.parse
import zipfile

_WEB_ASSET_SUFFIXES = frozenset({
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".json",
    ".glb", ".gltf", ".bin", ".obj", ".mtl", ".stl", ".usdz",
    ".mp3", ".ogg", ".wav", ".mp4", ".webm", ".txt",
})
_WEB_MAX_ARCHIVE_FILES = 20000
_WEB_MAX_ARCHIVE_EXPANDED = 2 * 1024**3
_WEB_MAX_MEMBER_BYTES = 256 * 1024**2
_WEB_FIELDS = (
    "pack_name", "pack_title", "Description", "pack_kind", "pack_type",
    "pack_section", "pack_group", "steam_app_id", "Number", "Publish Date",
    "built_in", "template_id", "pack_card_template", "category", "tags",
)
_WEB_IMAGE_FIELDS = ("pack_card_image", "template_card_path", "template_card_ref")


def _web_public_url(base_url: str, key: str) -> str:
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("--public-base-url must be a public HTTPS R2/custom-domain origin")
    return base_url.rstrip("/") + "/" + urllib.parse.quote(key, safe="/-_.~")


def _web_object_key(value: str) -> str:
    """Accept only a named object inside the configured R2 bucket."""
    raw = str(value).replace("\\", "/").strip("/")
    parts = raw.split("/")
    if not raw or any(part in (".", "..", "") for part in parts) or any("\\" in p for p in parts):
        raise ValueError(f"Invalid Cloudflare object key: {value!r}")
    return "/".join(parts)


def _web_local_asset(builds: Path, ref: str) -> Path | None:
    """Resolve authored manifest references only under Builds; never under source."""
    if not isinstance(ref, str) or not ref:
        return None
    ref = ref.removeprefix("repo:").replace("\\", "/")
    if not ref.startswith("Builds/"):
        return None
    parts = Path(ref).parts
    if ".." in parts or len(parts) < 3:
        return None
    candidate = builds.joinpath(*parts[1:])
    # Resolve symlinks and reject pointers outside the generated root.
    resolved_builds = builds.resolve()
    resolved = candidate.resolve()
    if not resolved.is_relative_to(resolved_builds) or not resolved.is_file():
        return None
    if resolved.suffix.lower() not in _WEB_ASSET_SUFFIXES:
        return None
    return resolved


def _web_copy_asset(builds: Path, staged: Path, ref: str) -> str:
    path = _web_local_asset(builds, ref)
    if path is None:
        return ""
    rel = path.relative_to(builds.resolve()).as_posix()
    destination = staged / "assets" / rel
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists() or destination.stat().st_size != path.stat().st_size:
        shutil.copy2(path, destination)
    return "assets/" + rel


def _web_expand_archive(archive: Path, destination: Path) -> int:
    """Extract browser-compatible members, bounding ZIP traversal and ZIP bombs."""
    count = 0
    size = 0
    with zipfile.ZipFile(archive) as zipped:
        entries = zipped.infolist()
        if len(entries) > _WEB_MAX_ARCHIVE_FILES:
            raise ValueError(f"Archive contains too many files: {archive.name}")
        for info in entries:
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            parts = name.split("/")
            if name.startswith("/") or any(p in ("", ".", "..") for p in parts):
                raise ValueError(f"Unsafe archive member: {name!r}")
            # Symlinks are not assets; never follow or publish them.
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Archive symlink is not allowed: {name!r}")
            if Path(name).suffix.lower() not in _WEB_ASSET_SUFFIXES:
                continue
            if info.file_size > _WEB_MAX_MEMBER_BYTES:
                raise ValueError(f"Oversized web asset: {name!r}")
            size += info.file_size
            if size > _WEB_MAX_ARCHIVE_EXPANDED:
                raise ValueError(f"Archive expanded payload too large: {archive.name}")
            target = destination.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            # Stream into a temporary file in Builds, not into a memory buffer.
            temp = target.with_suffix(target.suffix + ".partial")
            try:
                with zipped.open(info) as source, temp.open("wb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
            count += 1
    return count


def stage_web_catalog(*, repo_root: Path, staged: Path, base_url: str, prefix: str,
                      archives: list[tuple[str, Path]] | None = None) -> dict:
    """Stage only explicitly published metadata and browser-readable assets.

    Asset references that cannot be found locally are omitted; they are never
    replaced by invented Cloudflare URLs. The manifest is published last.
    """
    builds = cinterforgeBuildsRootPath(repo_root)
    source = builds / "Intermediates/Packs/manifest.json"
    if not source.is_file():
        raise FileNotFoundError(f"Missing pack catalog: {source}")
    data = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(data.get("packs"), list):
        raise ValueError("Pack source catalog must have a packs array")
    assets = staged / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    packs = []
    asset_count = 0
    for index, source_pack in enumerate(data["packs"]):
        if not isinstance(source_pack, dict):
            continue
        pack = {k: source_pack[k] for k in _WEB_FIELDS if isinstance(source_pack.get(k), (str, bool, int, float, list))}
        pack["id"] = str(source_pack.get("steam_app_id") or source_pack.get("pack_name") or index)
        pack["pack_title"] = str(source_pack.get("pack_title") or source_pack.get("Title") or pack["id"])
        for field in _WEB_IMAGE_FIELDS:
            ref = source_pack.get(field)
            key = _web_copy_asset(builds, staged, ref) if isinstance(ref, str) else ""
            if key:
                pack["thumbnail_url" if field == "pack_card_image" else "preview_url"] = _web_public_url(base_url, prefix + "/" + key)
                asset_count += 1
        cards = []
        seen = set()
        # Use authored per-pack references, not arbitrary file scans.
        for entry in (*source_pack.get("contents", []), *source_pack.get("included_cards", []), *source_pack.get("cards", [])):
            if isinstance(entry, str):
                entry = {"card": entry, "name": Path(entry).stem}
            if not isinstance(entry, dict):
                continue
            ref = entry.get("card")
            key = _web_copy_asset(builds, staged, ref) if isinstance(ref, str) else ""
            if not key or key in seen:
                continue
            seen.add(key)
            card = {"id": str(entry.get("id") or entry.get("name") or Path(ref).stem),
                    "name": str(entry.get("title") or entry.get("name") or Path(ref).stem),
                    "image_url": _web_public_url(base_url, prefix + "/" + key),
                    "format": Path(ref).suffix.lstrip(".").lower()}
            cards.append(card)
            asset_count += 1
        pack["cards"] = cards
        pack["templates"] = [dict(card) for card in cards if card["id"].upper().startswith(("PACK-", "CONV-", "INSTALL-", "TEMPLATE-", "MINE-"))]
        pack["minecraft_cards"] = [dict(card) for card in cards if "MINECRAFT" in card["id"].upper() or card["id"].upper().startswith("MC-")]
        packs.append(pack)
    expanded = []
    for label, archive in archives or []:
        label = re.sub(r"[^A-Za-z0-9_.-]", "_", label).strip("._")
        if not label:
            raise ValueError("Archive requires a valid label")
        destination = assets / "archives" / label
        n = _web_expand_archive(archive, destination)
        expanded.append({"name": label, "count": n, "public_url": _web_public_url(base_url, prefix + "/assets/archives/" + label + "/")})
    manifest = {"schema": "cinterforge.public.catalog.v1", "packs": packs,
                "count": len(packs), "expanded_archives": expanded}
    (staged / "catalog.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _log(f"staged web catalog packs={len(packs)} referenced_assets={asset_count} expanded_archives={len(expanded)}")
    return manifest


def _resolve_bucket_config(config: Path, requested_bucket: str, provider: str) -> dict:
    """Never accidentally upload production content into an old USDZ bucket."""
    if provider:
        cfg = r2._load_config(config, provider)
        if cfg["bucket"] != requested_bucket:
            raise ValueError(f"Provider {provider!r} targets {cfg['bucket']!r}; expected {requested_bucket!r}")
        return cfg
    matches = []
    for path in r2._candidate_config_paths(config):
        if not path.is_file():
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        candidates = dict(raw.get("providers") or {})
        candidates.update({k: v for k, v in raw.items() if isinstance(v, dict)})
        for name, value in candidates.items():
            fields = r2._extract_canonical_fields(r2._provider_from_config(raw, name) or {})
            if fields.get("bucket") == requested_bucket:
                matches.append(name)
    for name in dict.fromkeys(matches):
        try:
            cfg = r2._load_config(config, name)
            if cfg["bucket"] == requested_bucket:
                return cfg
        except (KeyError, FileNotFoundError):
            continue
    raise RuntimeError(
        f"No configured R2 provider for bucket {requested_bucket!r}. "
        "Create its Cloudflare credentials in the existing config or pass --provider."
    )


def _production_directories(config: Path, filename: str, *, repo: Path, builds: Path) -> tuple[tuple[str, bool], ...]:
    """Read the maintainer-owned directory allowlist, never from source or Builds.

    `cinterforge_production.csv` lives beside the private R2 configuration and
    is distributed directly to developers. Only explicit directory prefixes
    are accepted. An optional `**/` matches that folder at any depth.
    """
    path = (Path(filename).expanduser() if filename else config.expanduser().parent / "cinterforge_production.csv").resolve()
    if path.is_relative_to(repo) or path.is_relative_to(builds):
        raise ValueError("Production CSV must be private: outside CinterForge repositories and Builds")
    if not path.is_file() or path.is_symlink():
        raise FileNotFoundError(f"Private production allowlist not found: {path}")
    allowed: list[tuple[str, bool]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != ["path", "enabled"]:
            raise ValueError("Production CSV must have exactly: path,enabled")
        for row in reader:
            if not row or not row["path"].strip():
                continue
            prefix = row["path"].strip().replace("\\", "/")
            if not prefix.endswith("/") or prefix.startswith("/") or "/../" in "/" + prefix or "/./" in "/" + prefix:
                raise ValueError(f"Production entry must be a safe directory ending in '/': {prefix!r}")
            tail = prefix.removeprefix("**/")
            if not tail or any(not part or part in (".", "..") or "*" in part or "?" in part for part in tail.strip("/").split("/")):
                raise ValueError(f"Unsupported production directory pattern: {prefix!r}")
            enabled = (row.get("enabled") or "").strip().lower()
            if enabled not in ("true", "false"):
                raise ValueError(f"Production entry must use true/false: {prefix!r}")
            allowed.append((prefix, enabled == "true"))
    if not any(include for _, include in allowed):
        raise ValueError("Production CSV contains no enabled directories")
    return tuple(allowed)


def _production_allowed(relative: str, directories: tuple[tuple[str, bool], ...]) -> bool:
    """CSV entries are processed in order; later false entries exclude paths."""
    allowed = False
    for prefix, enabled in directories:
        if prefix.startswith("**/"):
            segment = "/" + prefix[3:]
            matches = relative.startswith(prefix[3:]) or segment in "/" + relative
        else:
            matches = relative.startswith(prefix)
        if matches:
            allowed = enabled
    return allowed


def _select_published_files(catalog: dict, *, scope: str, environment: str,
                            production_directories: tuple[tuple[str, bool], ...], internal_paths: set[str]) -> list[dict]:
    """The Builds catalog, not an R2 listing, determines what is publishable."""
    from orchestration.builds_inventory import (
        is_reflected_builds_file, is_development_only_builds_path,
    )

    selected: list[dict] = []
    found_internal = set()
    for record in catalog.get("files", []):
        relative = record["path"]
        # These are hard bucket boundaries, independent of stale catalogs,
        # --internal-file, or a production CSV with broad wildcard rules.
        # The main website is delivered from Git to Namecheap, not R2.
        components = relative.replace("\\", "/").split("/")
        top = components[0].casefold()
        if (top == "websites" and len(components) > 1
                and components[1].casefold() == "site"):
            continue
        if environment == "production" and is_development_only_builds_path(relative):
            continue
        # Old catalogs can predate the current reflection exclusions. Never
        # select an excluded tree, even with --internal-file or a broad CSV.
        if not is_reflected_builds_file(relative):
            continue
        kind = record["kind"]
        if (scope == "website") != (kind == "website") and scope != "all":
            continue
        if environment == "production":
            if not _production_allowed(relative, production_directories):
                continue
            if record["classification"] == "local":
                raise ValueError(f"Cannot promote generated caches/logs: {relative}")
        elif record["classification"] == "development":
            pass
        elif record["classification"] == "internal" and relative in internal_paths:
            found_internal.add(relative)
        else:
            continue
        key = record["object_key"]
        if not key:
            raise ValueError(f"No R2 object key for {relative}")
        selected.append(record)
    if environment == "dev" and found_internal != internal_paths:
        raise ValueError(f"Internal files missing from current Builds catalog: {sorted(internal_paths - found_internal)}")
    keys = {}
    for row in selected:
        key = row["object_key"]
        if key in keys and keys[key] != row["path"]:
            raise ValueError(f"Conflicting destination {key}: {keys[key]} and {row['path']}")
        keys[key] = row["path"]
    return selected


def _public_pack_manifest(catalog: dict, selected: list[dict], base_url: str) -> dict:
    """Published schema matches the local Build catalog API preview.

    Pack identities come only from authored Assistant plugins. Asset URLs are
    issued only for exact published object keys verified by this invocation.
    """
    packs: list[dict] = []
    by_name: dict[str, dict] = {}
    for plugin in catalog.get("assistant_packs", []):
        if not isinstance(plugin, dict) or not isinstance(plugin.get("id"), str):
            continue
        ident = plugin["id"]
        slug = ident.removeprefix("PACK-")
        pack = {"id": ident, "pack_name": slug,
                "pack_title": slug.replace("-", " "),
                "cards": [], "templates": [], "minecraft_cards": []}
        packs.append(pack)
        by_name[slug.casefold()] = pack
    standalone_templates = []
    for row in sorted(selected, key=lambda item: item["object_key"]):
        parts = Path(row["path"]).parts
        kind = row["kind"]
        key = row["object_key"]
        url = _web_public_url(base_url, key) if base_url else ""
        item = {"id": Path(row["path"]).stem, "name": Path(row["path"]).stem,
                "format": Path(row["path"]).suffix.lstrip(".").lower()}
        if url:
            item["image_url"] = url
        if kind == "pack-card" and len(parts) >= 4:
            pack = by_name.get(parts[1].casefold())
            if pack is None:
                continue
            pack["cards"].append(item)
            if "MINECRAFT" in item["id"].upper() or item["id"].upper().startswith("MC-"):
                pack["minecraft_cards"].append(item)
        elif kind in ("pack-master", "pack-install-card"):
            stem = Path(row["path"]).stem.casefold()
            for slug, pack in by_name.items():
                if stem in (slug, "pack-" + slug) and url:
                    pack.setdefault("thumbnail_url", url)
                    break
        elif kind == "template":
            standalone_templates.append(item)
            for slug, pack in by_name.items():
                if slug in item["id"].casefold():
                    pack["templates"].append(item)
                    break
    return {"schema": "cinterforge.public.catalog.v1", "packs": packs,
            "templates": standalone_templates, "count": len(packs)}


# These are existing R2 buckets, not URL path prefixes. The custom domains
# attach directly to bucket roots; the website stays under websites/dev/.
_PUBLISH_DESTINATIONS = {
    "production": ("cinterforge", "https://cinterforge.ucreg.io"),
    "dev": ("cdn-assets-dev", "https://cdn-dev.ucreg.io"),
}


def _publish_destination(environment: str, supplied_url: str = "") -> tuple[str, str]:
    bucket, default_url = _PUBLISH_DESTINATIONS[environment]
    base = supplied_url.strip().rstrip("/") or default_url
    # An explicitly supplied alias is allowed only when it is one of the R2
    # custom domains configured for this environment. Otherwise the published
    # catalog could silently send users to a different bucket or host.
    parsed = urllib.parse.urlparse(base)
    valid_hosts = ({"cinterforge.ucreg.io"} if environment == "production"
                   else {"cdn-dev.ucreg.io", "cdndev.ucreg.io"})
    if (parsed.scheme != "https" or parsed.hostname not in valid_hosts
            or parsed.port not in (None, 443) or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment or parsed.username or parsed.password):
        raise ValueError(f"--public-base-url must match a configured {environment} R2 custom domain")
    return bucket, base


def publish_catalogued_builds(argv: list[str], *, default_scope: str = "all") -> int:
    """Publish from existing Builds paths; never create a parallel staging tree.

    The pruned, explicitly eligible Builds inventory is classified by builds_inventory.py.
    Only development outputs and CSV-allowlisted production directories leave
    Builds. Unknown content is internal, requiring explicit per-file selection.
    Upload is non-destructive; manifests are written LAST.
    """
    ap = argparse.ArgumentParser(description="Publish catalogued Builds objects to clean Cloudflare R2 buckets")
    ap.add_argument("environment", choices=("dev", "production"))
    ap.add_argument("--repo-root", type=Path, required=True)
    ap.add_argument("--config", type=Path, default=(Path.home() / "dev/config.json" if (Path.home() / "dev/config.json").is_file() else Path.home() / "cfdev/config.json"))
    ap.add_argument("--provider", default="", help="R2 provider; bucket must match selected environment")
    ap.add_argument("--scope", choices=("all", "website", "assets"), default=default_scope)
    ap.add_argument("--public-base-url", default="", help="HTTPS CDN origin override (defaults to the mapped R2 custom domain)")
    ap.add_argument("--production-csv", default="", help="Private directory allowlist (default: beside --config; never stored in Builds)")
    ap.add_argument("--internal-file", action="append", default=[], help="Explicit Builds-relative file; dev bucket only")
    ap.add_argument("--refresh-catalog", action="store_true", help="Regenerate existing Builds inventory and catalog")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-upload", action="store_true")
    args = ap.parse_args(argv)
    if not args.dry_run and not args.allow_upload:
        ap.error("Uploads require --allow-upload; use --dry-run to inspect first")
    if args.environment == "production" and args.internal_file:
        ap.error("Internal files can only be published to the private dev bucket")
    if not args.dry_run and os.environ.get("CINTERFORGE_SETUP_DISABLE_UPLOADS") == "1":
        raise RuntimeError("Setup/test environment is not permitted to upload")
    if not args.dry_run:
        from cf.hosted.federation_publish import require_live
        require_live()
    repo = args.repo_root.expanduser().resolve()
    builds = cinterforgeBuildsRootPath(repo).resolve()
    if not builds.is_dir():
        raise FileNotFoundError(f"Builds not present: {builds}")
    from orchestration.builds_inventory import (
        CATALOG_DIR, CATALOG_NAME, generate_builds_catalog, generate_builds_report, _sync_source,
    )
    catalog_path = builds / CATALOG_DIR / CATALOG_NAME
    if args.refresh_catalog or not catalog_path.is_file():
        generate_builds_report(repo)
        generate_builds_catalog(repo)
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    if catalog.get("schema") != "cinterforge.builds.catalog.v1":
        raise ValueError("Unsupported Builds catalog schema")
    production_directories = (_production_directories(args.config, args.production_csv, repo=repo, builds=builds)
                              if args.environment == "production" else ())
    selected = _select_published_files(catalog, scope=args.scope,
                                      environment=args.environment, production_directories=production_directories,
                                      internal_paths=set(args.internal_file))
    steam_install = cinterforgeApplicationRootPath()
    for item in selected:
        source, permitted_root = _sync_source(builds, item["path"], steam_install)
        if (not source.resolve().is_relative_to(permitted_root.resolve())
                or not source.is_file() or source.is_symlink()):
            raise RuntimeError(f"Catalog contains missing/unsafe source: {item['path']}")
        if source.stat().st_size != item["bytes"]:
            raise RuntimeError(f"Builds source changed since inventory: {item['path']}; refresh catalog")
    bucket, base = _publish_destination(args.environment, args.public_base_url)
    _log(f"plan bucket={bucket} origin={base} scope={args.scope} selected={len(selected)}")
    by_class: dict[str, int] = {}
    for item in selected:
        by_class[item["classification"]] = by_class.get(item["classification"], 0) + 1
        if args.dry_run:
            _log(f"would-upload {item['path']} -> {bucket}/{item['object_key']}")
    _log(f"classification={by_class} dry_run={args.dry_run}")
    if args.dry_run:
        return 0
    if not selected:
        raise RuntimeError("Refusing to publish an empty selection")
    cfg = _resolve_bucket_config(args.config.expanduser(), bucket, args.provider)
    # Every R2 object key mirrors its Builds-relative path, including
    # websites/dev/index.html. List by top-level prefix for verification.
    prefixes = {item["object_key"].split("/", 1)[0]
                if "/" in item["object_key"] else "" for item in selected}

    def list_selected() -> dict[str, dict]:
        discovered: dict[str, dict] = {}
        for prefix in sorted(prefixes):
            for suffix, value in r2._list_remote(cfg, prefix).items():
                key = prefix + "/" + suffix if prefix else suffix
                discovered[key] = value
        return discovered

    remote = list_selected()
    # Compare actual bytes on upload. Multi-part ETags cannot be used as checksums.
    for index, item in enumerate(selected, start=1):
        key = item["object_key"]
        source, _ = _sync_source(builds, item["path"], steam_install)
        old = remote.get(key)
        if old and old.get("size") == source.stat().st_size:
            etag = str(old.get("etag") or "").strip('"').lower()
            if re.fullmatch(r"[0-9a-f]{32}", etag) and etag == r2._md5_file(source):
                continue
        _log(f"upload {index}/{len(selected)} {item['path']} -> {bucket}/{key}")
        r2._put_file(cfg, key, source)
    verified = list_selected()
    for item in selected:
        actual = verified.get(item["object_key"])
        if not actual or actual["size"] != item["bytes"]:
            raise RuntimeError(f"Upload verification failed: {item['object_key']}")
    # Website-only deployments must not erase an already-published catalog.
    # The catalog is updated only when publishing assets, and only AFTER
    # those object uploads have been verified.
    if args.scope == "website" or not any(
        item["kind"] in ("pack-card", "pack-master", "pack-install-card", "template")
        for item in selected
    ):
        _log(f"published verified objects={len(selected)}; pack manifest unchanged (no catalogued assets)")
        return 0
    # Keep internal inventory details out of the public catalog.
    public = [item for item in selected if item["classification"] != "internal"]
    manifest = _public_pack_manifest(catalog, public, base)
    destination = builds / "Intermediates" / "Reports" / "Publish" / args.environment
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / "packs.json"
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    # The Registry's CINTERFORGE_PUBLIC_MANIFEST_URL points to this object.
    r2._put_file(cfg, "manifests/packs.json", path)
    _log(f"published verified objects={len(selected)}, catalog=manifests/packs.json LAST")
    return 0


def publish_web_main(argv: list[str]) -> int:
    """Publish Builds/websites/dev under the identical R2 object prefix."""
    return publish_catalogued_builds(argv, default_scope="website")


def main(argv: list[str]) -> int:
    if argv and argv[0] == "web":
        return publish_web_main(argv[1:])
    if argv and argv[0] in ("builds", "assets"):
        return publish_catalogued_builds(argv[1:], default_scope="assets" if argv[0] == "assets" else "all")
    default_config = Path.home() / "dev" / "config.json"
    if not default_config.exists() and (Path.home() / "cfdev" / "config.json").exists():
        default_config = Path.home() / "cfdev" / "config.json"

    ap = argparse.ArgumentParser(description="Publish missing expanded CinterForge assets to canonical Cloudflare R2 paths.")
    ap.add_argument("--repo-root", type=Path, required=True, help="CinterForge repository root")
    ap.add_argument("--config", type=Path, default=default_config)
    ap.add_argument("--provider", default=os.environ.get("CINTERFORGE_ASSETS_CLOUDFLARE_PROVIDER", "cloudflare_r2_usdz"))
    ap.add_argument("--prefix", default=os.environ.get("CINTERFORGE_ASSETS_CLOUDFLARE_PREFIX", "assets"))
    ap.add_argument("--dry-run", action="store_true", help="List missing objects without uploading")
    ap.add_argument("--allow-upload", action="store_true", help="Required for a real upload")
    args = ap.parse_args(argv)

    if not args.dry_run and not args.allow_upload:
        ap.error("real migration requires --allow-upload (or use --dry-run)")
    if os.environ.get("CINTERFORGE_SETUP_DISABLE_UPLOADS") == "1" and not args.dry_run:
        raise RuntimeError("Refusing upload because CINTERFORGE_SETUP_DISABLE_UPLOADS=1")

    if not args.dry_run:
        from cf.hosted.federation_publish import require_live
        require_live()
    repo_root = args.repo_root.expanduser().resolve()
    local_root = cinterforgeBuildsRootPath(repo_root) / "Assets"
    cfg = r2._load_config(args.config.expanduser(), args.provider)
    publish_missing(cfg=cfg, local_root=local_root, prefix=args.prefix, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except Exception as exc:
        _log(f"ERROR: {exc}")
        raise SystemExit(1)
