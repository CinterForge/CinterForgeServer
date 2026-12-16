#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

# Direct CLI execution needs the package root for `cinter.io.CinterIO`.
# This is the only import bootstrap; physical Builds paths are resolved by IO.
_CINTER_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_CINTER_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_CINTER_SERVER_ROOT))
from cf.io.CinterIO import cinterforgeBuildsRootPath, cinterforgeApplicationRootPath
# Artwork-extension discovery belongs to CFOS, not the retired Server Creative Suite tree.
# Load its optional source module directly without importing CFOS build side effects.
def _converter_artwork_extensions():
    import importlib.util
    source = Path(__file__).resolve().parents[4] / 'CinterForgeOS' / 'build' / 'creativeSuite' / 'shared' / 'source' / 'source_artwork.py'
    if not source.is_file():
        return frozenset(), {'status': 'cfos_source_not_installed'}
    spec = importlib.util.spec_from_file_location('cinterforge_cfos_artwork_extensions', source)
    if spec is None or spec.loader is None:
        return frozenset(), {'status': 'cfos_source_unavailable'}
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.converter_extensions()

import argparse, json, os, re, time
from datetime import datetime, timezone
from pathlib import Path

HANDOFF_DIR = "CinterForgePreflight"
HANDOFF_ZIP = "CinterForgePreflight.zip"
REPORT_NAME = "BUILDS_REPORT.txt"
REPORT_PATH = Path("Intermediates/Reports/Builds")
PROGRESS_FILES = 5000

# The CDN inventory is deliberately a *pruned* view of Builds, not a
# comprehensive filesystem inventory. Excluded trees are never descended into,
# even to count their files. Their owners have separate build or publication
# pipelines (notably most Models and Registry source/output trees).
_NON_REFLECTED_ROOTS = frozenset({
    "deriveddata", "cinterenv", "cfos", "vscoderecovery", "logs",
    "intermediates", "craftmaster",
    "caches", "cache", "colima", "temp", "tmp", "diagnostics",
    "progress", "steamos", "cinterforgepreflight", "steamapps",
})
_NON_REFLECTED_NAMES = frozenset({
    "logs", "log", "__pycache__", "deriveddata", "cinterenv", "vscoderecovery",
    "caches", "cache", "colima", "temp", "tmp", "diagnostics",
})
_NON_REFLECTED_IF_CHILDREN = frozenset({
    "cinterforgepreflight", "intermediates", "manifest", "offlinecache",
})
# The relocated Registry's current card images are useful to development
# machines; its RawData, archives of old images, generated Output and Input
# remain owned by the Registry producer and are not mirrored here.
_REGISTRY_IMAGE_PREFIX = ("registry", "ucreg", "rawimages")
_REGISTRY_ZIPS_PREFIX = ("registry", "output", "zips")
_REGISTRY_IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})
_MODEL_PACKAGES_PREFIX = ("packs", "built", "packages")
_MODEL_PRIVATE_FILENAMES = frozenset({
    "credentials.json", "config.json", "secret.json", "secrets.json",
    "private_key.json", "passwords.json", "cinterforge_production.csv",
})
_MODEL_PRIVATE_SUFFIXES = frozenset({".env", ".pem", ".key", ".p12", ".pfx"})


def is_reflected_builds_path(relative: str) -> bool:
    """Whether inventory/catalog publishing may consider a Builds-relative path.

    Evaluated *before* entering directories and again when reading an existing
    inventory. Both uses are required: an old report must not republish a tree
    that has since been excluded. This does not remove any local data.
    """
    parts = relative.replace("\\", "/").split("/")
    if not parts or any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        return False
    names = tuple(p.casefold() for p in parts)
    # The one non-Builds source uses a virtual, stable object-key namespace.
    # It is resolved from the real Steam installation, never from Builds/steamapps.
    if names[0] == "steamapps":
        if len(names) < 3 or names[:3] != ("steamapps", "cinterforge", "interactivefiction"):
            return False
        return len(names) > 3 and not any(p in _NON_REFLECTED_NAMES for p in names)
    if names[0] in _NON_REFLECTED_ROOTS or any(p in _NON_REFLECTED_NAMES for p in names):
        return False
    # Companion source-input contract: the private dev CDN mirrors only
    # Builds/Companion/{3D,Examples}. No generated build state is reflected.
    if names[0] == 'companion':
        if len(names) == 1:
            return True
        if names[1] not in ('3d', 'examples', 'resources'):
            return False
        if any(n in ('examplesupload', 'examplesdownload', '.swiftpm', 'xcodepackages', 'deriveddata', 'build', '.build')
               for n in names[2:]):
            return False
        return True
    # These two relocated, internal-CDN-only trees may contain review or
    # authoring data. Never traverse explicitly private subtrees.
    if names[0] in {"legal", "universes"} and any(
        part in {"private", "secrets", "credentials", "tokens", "unpublished"}
        for part in names[1:]
    ):
        return False
    # The main Hugo website is maintained by Git and deployed to Namecheap,
    # never through either Builds-backed R2 bucket. The generated WebApp demo
    # under websites/dev is a separate distributable artifact.
    if names[0] == "websites" and len(names) > 1 and names[1] == "site":
        return False
    # Update Artwork consumes complete model packages, including binary weights
    # and package metadata. No other Models trees join the static CDN inventory.
    if names[0] == "models":
        return False  # retired developer path
    if names[:2] == ("packs", "built"):
        return (len(names) <= 2 or names[:3] == _MODEL_PACKAGES_PREFIX or
                (names[2].startswith("pack-") and
                 (len(names) == 3 or names[3] == "cards")))
    if names[0] == "applications":
        # Owner lifecycle artifacts are published by the owner, never by a
        # generic scan of complete build environments or test installations.
        return False
    # Curated source Artwork belongs INSIDE Inspection/Sources/Artwork. The
    # separate CinterForgeArtwork library belongs to Kevin and is development
    # CDN-only. There is no top-level CreativeSuite/Artwork publication tree.
    # Never enumerate Built dependencies, CFOS images, Staged or app-local logs.
    if names[0] == "creativesuite" and len(names) > 1 and names[1] not in (
        "cinterforgeartwork", "inspection", "zipped", "unforkedinstallers"
    ):
        return False
    # Final Registry data-only ZIPs live in Output/zips; the retired Zipped
    # directory must never be recreated. RawImages are individual public files.
    # All other Registry Input/Output/UCReg paths are producer-owned and excluded.
    if names[0] == "registry":
        if len(names) == 1:
            return True  # allow entering Builds/Registry
        if names[1] == "output":
            return (len(names) == 2 or
                    (len(names) == 3 and names[:3] == _REGISTRY_ZIPS_PREFIX) or
                    (len(names) == 4 and names[:3] == _REGISTRY_ZIPS_PREFIX and names[3].endswith(".zip")))
        if names[1] == "ucreg":
            return len(names) == 2 or names[:3] == _REGISTRY_IMAGE_PREFIX
        return False
    if names[0] == "interactivefiction" and len(names) > 1 and names[1] in _NON_REFLECTED_IF_CHILDREN:
        return False
    return True


def is_reflected_builds_file(relative: str) -> bool:
    """Apply file-type exclusions after directory traversal is authorized.

    RawImages may contain auxiliary metadata, but only actual image assets
    belong on the development CDN. Use this guard when scanning, cataloguing
    existing reports and selecting from previously generated catalogs.
    """
    if not is_reflected_builds_path(relative):
        return False
    names = tuple(p.casefold() for p in relative.replace("\\", "/").split("/"))
    if names[0] == 'companion':
        return len(names) >= 3 and names[1] in ('3d', 'examples', 'resources')
    if names[:3] == _REGISTRY_IMAGE_PREFIX:
        return len(names) > 3 and Path(relative).suffix.casefold() in _REGISTRY_IMAGE_SUFFIXES
    if names[:2] == ("creativesuite", "cinterforgeartwork"):
        return (len(names) == 3 and names[2] == "manifest.json") or (
            len(names) >= 4 and Path(relative).suffix.casefold().lstrip(".")
            in _converter_artwork_extensions()[0])
    if names[:3] == _MODEL_PACKAGES_PREFIX:
        filename = names[-1]
        return (len(names) > 3 and filename not in _MODEL_PRIVATE_FILENAMES
                and Path(filename).suffix.casefold() not in _MODEL_PRIVATE_SUFFIXES)
    if names[:2] == ("creativesuite", "unforkedinstallers"):
        # Direct originals only; no sidecars, scripts, nested output or logs.
        return (len(names) == 4 and names[2] in {"linux", "macos", "windows"}
                and Path(relative).name.casefold().endswith((
                    ".dmg", ".pkg", ".zip", ".exe", ".msi", ".7z",
                    ".appimage", ".deb", ".run", ".tar.xz",
                    ".tar.gz", ".tgz", ".rpm", ".sh")))
    return True

# Logical catalog prefix; physically backed by <SteamAppInstallDir>/InteractiveFiction.
_STEAM_IF_PREFIX = "steamapps/CinterForge/InteractiveFiction"


def _sync_source(builds: Path, relative: str, steam_install: Path | None) -> tuple[Path, Path]:
    """Return physical file and its permitted root for a catalog object key."""
    if relative.startswith(_STEAM_IF_PREFIX + "/"):
        if steam_install is None:
            raise FileNotFoundError("Steam InteractiveFiction source is not installed")
        root = (steam_install / "InteractiveFiction").resolve()
        suffix = relative[len(_STEAM_IF_PREFIX) + 1:]
        candidate = root.joinpath(*suffix.split("/"))
    else:
        root = builds.resolve()
        candidate = root / relative
    return candidate, root


def _steam_if_root() -> Path | None:
    installed = cinterforgeApplicationRootPath()
    return (installed / "InteractiveFiction") if installed and (installed / "InteractiveFiction").is_dir() else None


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def generate_builds_report(repo: Path) -> Path:
    builds = cinterforgeBuildsRootPath(repo)
    builds.mkdir(parents=True, exist_ok=True)
    report = builds / REPORT_PATH / REPORT_NAME
    report.parent.mkdir(parents=True, exist_ok=True)
    tmp = report.with_name(f"{REPORT_NAME}.tmp.{os.getpid()}")
    excluded = {builds / HANDOFF_DIR, builds / HANDOFF_ZIP, report, tmp}
    count = files = dirs = links = total_bytes = 0
    started = time.monotonic()
    print("[builds] inventory: scanning Builds metadata...", flush=True)
    with tmp.open("w", encoding="utf-8", newline="\n") as out:
        out.write("# CinterForge Builds Inventory\n")
        out.write(f"generated_utc={datetime.now(timezone.utc).isoformat()}\n")
        out.write(f"repo_root={repo}\n\n")
        out.write("TYPE\tBYTES\tMTIME_UTC\tPATH\tTARGET\n")
        steam_if = _steam_if_root()
        # A source absent on a headless builder is not an error; a configured
        # Steam root that exists is inventoried without copying it into Builds.
        stack = [(builds, False)]
        if steam_if is not None:
            stack.append((steam_if, True))
        while stack:
            directory, external = stack.pop()
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        p = Path(entry.path)
                        if p in excluded or (HANDOFF_DIR in p.parts and builds in p.parents):
                            continue
                        rel = (_STEAM_IF_PREFIX + "/" + p.relative_to(steam_if).as_posix()
                               if external else p.relative_to(builds).as_posix())
                        if not external and rel.startswith("steamapps/"):
                            continue  # virtual namespace cannot be shadowed in Builds
                        if not is_reflected_builds_path(rel):
                            continue
                        try:
                            if entry.is_symlink():
                                links += 1; count += 1
                                try: target = os.readlink(p)
                                except OSError as exc: target = f"<readlink-error:{exc}>"
                                out.write(f"symlink\t-\t-\t{rel}\t{target}\n")
                            elif entry.is_dir(follow_symlinks=False):
                                dirs += 1; count += 1
                                out.write(f"dir\t-\t-\t{rel}\t\n")
                                stack.append((p, external))
                            elif entry.is_file(follow_symlinks=False):
                                if not is_reflected_builds_file(rel):
                                    continue
                                st = entry.stat(follow_symlinks=False)
                                files += 1; count += 1; total_bytes += st.st_size
                                out.write(f"file\t{st.st_size}\t{_utc(st.st_mtime)}\t{rel}\t\n")
                            else:
                                count += 1
                                out.write(f"other\t-\t-\t{rel}\t\n")
                        except OSError as exc:
                            count += 1
                            out.write(f"error\t-\t-\t{rel}\t{exc}\n")
                        if count and count % PROGRESS_FILES == 0:
                            print(f"[builds] inventory: {count:,} entries ({files:,} files)...", flush=True)
            except OSError as exc:
                rel = (_STEAM_IF_PREFIX + "/" + directory.relative_to(steam_if).as_posix()
                       if external else directory.relative_to(builds).as_posix() if directory != builds else ".")
                out.write(f"error\t-\t-\t{rel}\t{exc}\n")
    os.replace(tmp, report)
    print(f"[builds] inventory complete: {count:,} entries, {files:,} files, {total_bytes:,} bytes in {time.monotonic()-started:.1f}s", flush=True)
    print(f"[builds] report: {report}", flush=True)
    return report

# The existing inventory is the source of truth. This catalog interprets its
# paths; it does not crawl the repo for generated inputs or move user files.
CATALOG_NAME = "BUILDS_CATALOG.json"
SUMMARY_NAME = "BUILDS_SUMMARY.txt"
CATALOG_DIR = Path("Intermediates/Reports/Builds")
_LOCAL_ROOTS = frozenset({
    "CFOS", "Logs", "Caches", "Cache", "Colima",
    "cinterenv", "Temp", "Tmp", "Diagnostics",
    "CinterForgePreflight", "Progress", "VSCodeRecovery", "SteamOS",
})
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
# Browser-consumable free content participates in both CDN environments.
# Source/build support trees participate in the development reflection only;
# production can never include them, even with an overly broad private CSV.
_DEV_ONLY_ROOTS = frozenset({
    "sharedcode", "research", "templates", "steamapps", "cinterforgeconverter",
    # These are now standalone Builds trees. They belong only on the
    # development CDN, irrespective of a broad public release allowlist.
    "legal", "universes",
})


def is_development_only_builds_path(relative: str) -> bool:
    """Hard boundary applied even to stale catalogs and broad release CSVs."""
    names = tuple(p.casefold() for p in relative.replace("\\", "/").split("/"))
    return bool(names) and (names[0] in _DEV_ONLY_ROOTS or
        names[:3] == _MODEL_PACKAGES_PREFIX or
        names[0] in {"tools", "examples"} or
        (names[0] == "usd" and not (len(names) >= 2 and names[1] == "usdz")) or
        names[:2] in {( "creativesuite", "cinterforgeartwork"),
                      ("creativesuite", "inspection"),
                      ("creativesuite", "unforkedinstallers")} or
        (names[0] == "interactivefiction" and len(names) > 1 and
         names[1] not in {"assets", "runtime", "codeoss", "blockbench"}))


_PUBLIC_IF_AREAS = frozenset({"assets", "runtime", "codeoss", "blockbench", "artwork"})


def discover_assistant_packs(repo: Path) -> list[dict]:
    """Only authored PACK plugins establish pack identities.

    Generated manifests and image filenames are never used to discover packs.
    """
    root = repo / "CinterForgePlugins" / "Assistants"
    result = []
    if not root.is_dir():
        return result
    for assistant in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        code = assistant / "PluginCode"
        if not code.is_dir():
            continue
        for plugin in sorted(code.glob("PACK-*.js")):
            result.append({"id": plugin.stem, "assistant": assistant.name,
                           "source": plugin.relative_to(repo).as_posix()})
    return result


def classify_builds_path(relative: str, *, production_paths: set[str] | None = None) -> dict:
    """Assign a deterministic destination without inferring a release.

    Unknown content is INTERNAL; internal != automatically uploadable. Logs,
    caches, compiled objects and temporary directories are always local-only.
    Production requires a separate explicit approval of an exact Builds path.
    """
    parts = Path(relative).parts
    if not parts or any(part in (".", "..") for part in parts):
        raise ValueError(f"Invalid Builds path: {relative!r}")
    first = parts[0]
    if first.casefold() == "applications" or (tuple(x.casefold() for x in parts[:2]) == ("packs", "built") and not is_reflected_builds_file(relative)):
        return {"classification": "local", "kind": "generated", "object_key": None}
    if (any(part.startswith(".") for part in parts)
        or Path(relative).name.casefold() in (
            "cinterforge_production.csv", "config.json", "credentials.json",
            "secret.json", "secrets.json", "private_key.json", "passwords.json"
        )
        or Path(relative).suffix.lower() in (".pem", ".key", ".p12", ".pfx", ".env")):
        return {"classification": "local", "kind": "generated", "object_key": None}
    # Development-only source, generated Templates and installed Interactive
    # Fiction are deliberately downloadable in
    # full (including build scripts/binaries) for maintainers running Setup,
    # Build and Update Data. Hidden paths, cache/log trees and credentials
    # remain excluded by the preceding checks and traversal pruning.
    if first.casefold() == 'companion':
        if not is_reflected_builds_file(relative):
            return {'classification': 'local', 'kind': 'generated', 'object_key': None}
        return {'classification': 'development', 'kind': 'companion-input', 'object_key': relative}
    if tuple(part.casefold() for part in parts[:3]) == _MODEL_PACKAGES_PREFIX:
        if not is_reflected_builds_file(relative):
            return {"classification": "local", "kind": "generated", "object_key": None}
        return {"classification": "development", "kind": "model-package", "object_key": relative}
    if first.casefold() in _DEV_ONLY_ROOTS:
        kind = ("template" if first.casefold() == "templates"
                else "installed-interactive-fiction" if first.casefold() == "steamapps"
                else "legal-resource" if first.casefold() == "legal"
                else "universe-resource" if first.casefold() == "universes"
                else "developer-resource")
        return {"classification": "development", "kind": kind, "object_key": relative}
    if first.casefold() == "websites" and (len(parts) < 3 or parts[1].casefold() != "dev"):
        return {"classification": "local", "kind": "generated", "object_key": None}
    # Never publish arbitrary compiled code; the public CodeOSS and Blockbench
    # distributions are explicit exceptions that include their own executables.
    # Nested Logs, caches and hidden configuration remain excluded.
    distributable_code = (
        (first.casefold() == "interactivefiction" and len(parts) >= 3) or
        first.casefold() in {"tools", "examples"} or
        (first.casefold() == "usd" and len(parts) >= 3)
    )
    local_directories = {"Logs", "Log", "Cache", "Caches", "__pycache__", "Temp", "Tmp", "Diagnostics"}
    if (relative in (REPORT_NAME, CATALOG_NAME, str(REPORT_PATH / REPORT_NAME))
        or first in _LOCAL_ROOTS
        or any(part in local_directories for part in parts)
        or Path(relative).suffix.lower() in (".py", ".pyc", ".pyo", ".sh", ".exe", ".dylib", ".so", ".dll", ".o", ".obj", ".a", ".lib")
        and not (distributable_code or
                 (first == "websites" and Path(relative).suffix.lower() == ".js") or
                 (first.casefold() == "creativesuite" and len(parts) >= 4 and
                  parts[1].casefold() == "unforkedinstallers"))):
        return {"classification": "local", "kind": "generated", "object_key": None}
    if first.casefold() == "registry":
        if (len(parts) == 4 and tuple(x.casefold() for x in parts[:3]) == _REGISTRY_ZIPS_PREFIX
                and Path(relative).suffix.casefold() == ".zip"):
            return {"classification": "development", "kind": "registry-archive", "object_key": relative}
        if (len(parts) > 3 and tuple(p.casefold() for p in parts[:3]) == _REGISTRY_IMAGE_PREFIX
                and Path(relative).suffix.casefold() in _REGISTRY_IMAGE_SUFFIXES):
            return {"classification": "development", "kind": "registry-image", "object_key": relative}
        return {"classification": "local", "kind": "generated", "object_key": None}
    if first == "CreativeSuite":
        if len(parts) < 3:
            return {"classification": "internal", "kind": "unclassified", "object_key": relative}
        area = parts[1].casefold()
        if area == "zipped" and len(parts) == 3 and Path(relative).suffix.casefold() == ".zip":
            # Stage supplies these only after successful installed validation.
            return {"classification": "development", "kind": "application-archive", "object_key": relative}
        if area == "zipped" and len(parts) == 3 and parts[2] == "CinterForgeOS-mac-latest.json":
            # Only this generated, constrained CFOS checksum sidecar is eligible
            # alongside its validated latest-release ZIP. Arbitrary JSON in
            # Zipped remains local-only to avoid leaking secrets/diagnostics.
            return {"classification": "development", "kind": "application-release-index", "object_key": relative}
        if area == "unforkedinstallers":
            # Third-party publisher binaries are private distribution inputs.
            # Never auto-upload. The dev publisher requires an explicit file
            # selection and an authorized/protected delivery channel.
            if (len(parts) == 4 and parts[2] in {"Linux", "macOS", "Windows"}
                    and Path(relative).suffix.casefold() not in {".part", ".tmp"}):
                return {"classification": "internal", "kind": "publisher-installer", "object_key": relative}
            return {"classification": "local", "kind": "generated", "object_key": None}
        if area == "inspection":
            # Inspection can contain machine-specific paths and source metadata:
            # inventory it, but require explicit internal-file selection to upload.
            return {"classification": "internal", "kind": "inspection", "object_key": relative}
        if area == "cinterforgeartwork":
            if is_reflected_builds_file(relative):
                # Kevin's entire source artwork library belongs ONLY to cdn-dev;
                # never infer a public-demo release even with a production allowlist.
                return {"classification": "development", "kind": "cinterforge-artwork",
                        "object_key": relative}
            return {"classification": "local", "kind": "generated", "object_key": None}
        # The old Builds/CreativeSuite/Artwork location is retired.
        return {"classification": "local", "kind": "generated", "object_key": None}
    if first.casefold() in {"databases", "rag"} and len(parts) >= 2:
        return {"classification": "development", "kind": "public-data", "object_key": relative}
    # These are intentional free, browser/runtime-ready IF products. They
    # must not become "internal" simply because their parent is Runtime or
    # CodeOSS rather than Assets/Artwork.
    if (first.casefold() == "interactivefiction" and len(parts) >= 3
            and parts[1].casefold() in _PUBLIC_IF_AREAS):
        return {"classification": "development", "kind": "interactive-fiction-resource", "object_key": relative}
    if first.casefold() in {"tools", "examples"} and len(parts) >= 2:
        return {"classification": "development", "kind": "developer-resource", "object_key": relative}
    if first.casefold() == "interactivefiction" and len(parts) >= 3:
        return {"classification": "development", "kind": "if-developer-resource", "object_key": relative}
    if first.casefold() == "usd" and len(parts) >= 3 and parts[1].casefold() != "usdz":
        return {"classification": "development", "kind": "usd-source", "object_key": relative}
    if first.casefold() == "usd" and len(parts) >= 3 and parts[1].casefold() == "usdz":
        return {"classification": "development", "kind": "usd-asset", "object_key": relative}
    if first == "Steam":
        return {"classification": "local", "kind": "generated", "object_key": None}
    if first == "Intermediates" and parts[:3] != ("Intermediates", "Packs", "PackMasters"):
        return {"classification": "local", "kind": "generated", "object_key": None}
    if len(parts) >= 3 and parts[:2] in (("websites", "dev"), ("websites", "production"), ("websites", "prod")):
        # Website objects retain their full Builds-relative location, just
        # like other published assets. This keeps Debug, bundle and CDN paths
        # consistent without a second flattened publishing layout.
        kind, key = "website", relative
    elif len(parts) >= 5 and parts[:2] == ("Packs", "Built") and parts[3] == "Cards" and _SAFE_ID.fullmatch(parts[2]):
        kind, key = "pack-card", relative
    elif len(parts) >= 3 and parts[:2] == ("Templates", "Output"):
        kind, key = "template", relative
    elif len(parts) == 3 and parts[:2] == ("Packs", "Staged"):
        kind, key = "pack-install-card", relative
    elif len(parts) >= 4 and parts[:3] == ("Intermediates", "Packs", "PackMasters"):
        kind, key = "pack-master", relative
    elif any(part.lower() in ("assets", "artwork") for part in parts[:-1]):
        # Explicit asset/artwork folders participate in the CDN mirror, unless
        # overridden by the local-only build/cache rules above.
        kind, key = "asset", relative
    else:
        # All other content retains its Builds-relative object key. It is
        # INTERNAL by default and not selected for upload automatically.
        return {"classification": "internal", "kind": "unclassified", "object_key": relative}
    # The staged Python WSGI backend is NOT a public static website asset.
    # It runs on the API host and must never be copied into the CDN bucket.
    if kind == "website" and Path(relative).suffix.lower() in (".py", ".pyc", ".pyo"):
        return {"classification": "local", "kind": "generated", "object_key": None}
    release = relative in (production_paths or set())
    return {"classification": "production" if release else "development",
            "kind": kind, "object_key": key}


def generate_builds_summary(catalog: dict, *, builds: Path) -> Path:
    """Summarize automatic CDN candidates, without walking sources a second time.

    A Builds or installed Steam file is not necessarily publishable. Only files classified as
    ``development`` are automatically selected by the dev publisher; internal
    files need explicit approval, while local/compiled files are never served
    by the static publisher. This report describes candidates, not the state
    of an R2 bucket. Production requires its separate private CSV allowlist.

    Top-level rows include all eligible descendants; second-level rows are
    their subdivisions. Bytes in each section must *not* be added together.
    """
    totals: dict[str, list[int]] = {}
    children: dict[str, list[int]] = {}
    all_bytes = all_files = 0
    for record in catalog.get("files", ()):
        if record.get("classification") != "development" or not record.get("object_key"):
            continue
        relative = record.get("path")
        if not isinstance(relative, str) or not is_reflected_builds_file(relative):
            continue
        parts = relative.split("/")
        if len(parts) < 2:  # Only folders, not individual top-level files.
            continue
        size = record.get("bytes")
        if not isinstance(size, int) or size < 0:
            continue
        all_bytes += size
        all_files += 1
        groups = [(totals, parts[0] + "/")]
        if len(parts) >= 3:
            # Show the current Registry image subtree explicitly, rather than
            # merging its size with unrelated UCReg products.
            depth = (3 if relative.startswith(_STEAM_IF_PREFIX + "/")
                     or tuple(p.casefold() for p in parts[:3]) in (_REGISTRY_IMAGE_PREFIX, _REGISTRY_ZIPS_PREFIX)
                     else 2)
            groups.append((children, "/".join(parts[:depth]) + "/"))
        for lookup, key in groups:
            count = lookup.setdefault(key, [0, 0])
            count[0] += size
            count[1] += 1

    def human_size(value: int) -> str:
        size = float(value)
        for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
            if size < 1024 or unit == "PiB":
                return f"{size:.0f} {unit}" if unit == "B" else f"{size:.2f} {unit}"
            size /= 1024
        raise AssertionError("unreachable")

    summary = builds / CATALOG_DIR / SUMMARY_NAME
    summary.parent.mkdir(parents=True, exist_ok=True)
    temp = summary.with_name(f"{SUMMARY_NAME}.tmp.{os.getpid()}")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as output:
            output.write("# CinterForge Builds: automatic development CDN candidates\n")
            output.write("# Paths are Builds-relative except steamapps/CinterForge/InteractiveFiction (Steam installation).\n")
            output.write("# This is a size estimate before upload, NOT proof of remote synchronization.\n")
            output.write("# Production additionally requires its private release allowlist.\n")
            output.write("# Top-level totals INCLUDE their second-level children; do not sum both sections.\n")
            output.write(f"TOTAL\t{all_bytes}\t{human_size(all_bytes)}\t{all_files} files\n")
            for title, rows in (("TOP_LEVEL", totals), ("ONE_LEVEL_DEEP", children)):
                output.write(f"\n[{title}]\n")
                output.write("BYTES\tSIZE\tFILES\tSYNC_RELATIVE_PATH\n")
                for path, (size, number) in sorted(rows.items(), key=lambda item: (-item[1][0], item[0].casefold())):
                    output.write(f"{size}\t{human_size(size)}\t{number}\t{path}\n")
        os.replace(temp, summary)
    finally:
        temp.unlink(missing_ok=True)
    print(f"[builds] summary: {summary} (development candidates: {all_files:,} files, {human_size(all_bytes)})", flush=True)
    return summary


def generate_builds_catalog(repo: Path, *, builds: Path | None = None,
                            production_paths: set[str] | None = None) -> Path:
    """Classify the current Builds report into a reproducible publish inventory.

    Does not move, delete or upload files. Entries have only relative paths, so
    catalog files can be compared across machines without absolute host paths.
    A production designation is never inferred from a directory or filename.
    """
    repo = repo.resolve()
    builds = (builds or cinterforgeBuildsRootPath(repo)).resolve()
    report = builds / REPORT_PATH / REPORT_NAME
    if not report.is_file():
        raise FileNotFoundError(f"Generate the Builds inventory first: {report}")
    records: list[dict] = []
    counts: dict[str, int] = {"production": 0, "development": 0, "internal": 0, "local": 0}
    steam_install = cinterforgeApplicationRootPath()
    with report.open(encoding="utf-8") as lines:
      for line in lines:
          if not line.startswith("file\t"):
              continue
          columns = line.split("\t", 4)
          if len(columns) < 4:
              continue
          relative = columns[3]
          if not is_reflected_builds_file(relative):
              continue
          try:
              source, allowed_root = _sync_source(builds, relative, steam_install)
          except FileNotFoundError:
              continue
          if (not source.is_file() or source.is_symlink()
                  or not source.resolve().is_relative_to(allowed_root.resolve())):
              continue
          info = classify_builds_path(relative, production_paths=production_paths)
          counts[info["classification"]] += 1
          records.append({"path": relative, "bytes": source.stat().st_size, **info})
    catalog = {
        "schema": "cinterforge.builds.catalog.v1",
        "classification_default": "internal",
        "production_requires_explicit_approval": True,
        "packs_discovered_from": "CinterForgePlugins/Assistants/*/PluginCode/PACK-*.js",
        "assistant_packs": discover_assistant_packs(repo),
        "counts": counts,
        "files": sorted(records, key=lambda record: record["path"]),
    }
    destination = builds / CATALOG_DIR / CATALOG_NAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(CATALOG_NAME + f".tmp.{os.getpid()}")
    try:
        temporary.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"[builds] catalog: {destination} counts={counts}", flush=True)
    generate_builds_summary(catalog, builds=builds)
    return destination


def organize_builds(repo: Path, *, builds: Path | None = None, dry_run: bool = True) -> list[tuple[str, str]]:
    """Safely relocate known legacy loose outputs; never wipe a Builds tree.

    App/version-local Logs directories remain untouched because build tools
    may be actively reading them. Only loose top-level logs, the obsolete
    root-level Java tree and the previous root inventory are migrated.
    """
    builds = (builds or cinterforgeBuildsRootPath(repo)).resolve()
    if not builds.is_dir():
        raise FileNotFoundError(f"Builds missing: {builds}")
    plan: list[tuple[Path, Path]] = []
    for parent, logdir in ((builds, builds / "Logs"),
                           (builds / "CreativeSuite", builds / "CreativeSuite/Logs")):
        if parent.is_dir():
            for source in sorted(parent.iterdir()):
                if source.is_file() and not source.is_symlink() and source.suffix.lower() in (".log", ".trace"):
                    plan.append((source, logdir / source.name))
    java = builds / "Java"
    if java.is_dir() and not java.is_symlink():
        plan.append((java, builds / "CreativeSuite/Java"))
    legacy_report = builds / REPORT_NAME
    if legacy_report.is_file() and not legacy_report.is_symlink():
        plan.append((legacy_report, builds / REPORT_PATH / "BUILDS_REPORT.legacy.txt"))
    actions = []
    for source, target in plan:
        if target.exists() or target.is_symlink():
            print(f"[builds] skip collision: {source} -> {target}", flush=True)
            continue
        actions.append((source.relative_to(builds).as_posix(), target.relative_to(builds).as_posix()))
        print(f"[builds] {'would-move' if dry_run else 'move'} {actions[-1][0]} -> {actions[-1][1]}", flush=True)
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
    return actions


def main() -> int:
    ap=argparse.ArgumentParser(description="Generate Builds inventory without running preflight.")
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--organize", action="store_true", help="Relocate known legacy loose logs/Java before inventory")
    ap.add_argument("--dry-run", action="store_true", help="Preview organization without mutation")
    ap.add_argument("--cached", action="store_true", help="Reuse the existing report, catalog and summary without a filesystem scan (snapshot may be stale)")
    ap.add_argument("--summary", action="store_true", help="Print existing short summary immediately; does not inspect source files")
    args=ap.parse_args()
    repo = Path(args.repo_root).resolve()
    if args.organize:
        organize_builds(repo, dry_run=args.dry_run)
        if args.dry_run:
            return 0
    builds = cinterforgeBuildsRootPath(repo)
    summary = builds / CATALOG_DIR / SUMMARY_NAME
    if args.summary:
        if not summary.is_file():
            ap.error("No cached summary. Run a full inventory first.")
        print(summary.read_text(encoding="utf-8"), end="")
        print("[builds] CACHED SNAPSHOT: not a fresh filesystem scan", file=sys.stderr)
        return 0
    if args.cached:
        expected = (builds / REPORT_PATH / REPORT_NAME,
                    builds / CATALOG_DIR / CATALOG_NAME, summary)
        if all(p.is_file() for p in expected):
            print(f"[builds] CACHED SNAPSHOT: {summary}; use without --cached to refresh", flush=True)
            return 0
        print("[builds] cache missing, creating full inventory", flush=True)
    generate_builds_report(repo)
    generate_builds_catalog(repo)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
