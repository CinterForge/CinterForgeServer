#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import argparse, json, os, platform, re, shutil, stat, subprocess, sys, tempfile, time, urllib.request, zipfile
from datetime import datetime, timezone
from pathlib import Path

_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))

from cf.io.CinterIO import cinterforgeBuildsRootPath

ASSET_PREFIX = 'Builds/InteractiveFiction/Assets/'
MAX_PAYLOAD_BYTES = 2 * 1024 * 1024 * 1024
MAX_PAYLOAD_FILES = 100_000
ASSET_TEXT_SUFFIXES = {'.json', '.js', '.html', '.css', '.svg', '.gltf', '.txt', '.md'}
EXPLICIT_ASSET_FILES = (
    'Animated/Default/DefaultCharacter.glb',
    'Animations/Default/humanoid_animation_manifest.json',
    'Worlds/regression_world.gltf',
)
EXPLICIT_ASSET_DIRS = ('Animations/Default/slime', 'Weapons', 'HitPoints')
REPRODUCIBLE_ROOTS = (
    'InteractiveFiction/Blockbench', 'InteractiveFiction/Bocfel',
    'InteractiveFiction/CodeOSS', 'InteractiveFiction/GraphViz',
    'InteractiveFiction/Collaboration', 'InteractiveFiction/Tools',
    'InteractiveFiction/Runtime',
)
HANDOFF_DIR = 'CinterForgePreflight'
HANDOFF_ZIP = 'CinterForgePreflight.zip'
REPORT_NAME = 'BUILDS_REPORT.txt'
PROGRESS_FILES = 5000
PROGRESS_BYTES = 1024 * 1024 * 1024
BUN_VERSION = '1.4.2'
COLLAB_CACHE_REL = Path('InteractiveFiction/OfflineCache/Collaboration/linux-x64')
ACQUISITION_CACHE_REL = Path('InteractiveFiction/OfflineCache/Acquisition')
BLOCKBENCH_CACHE_REL = Path('InteractiveFiction/OfflineCache/Blockbench/build-input')
# Root packages used only to package/run the Electron desktop application. The
# upstream web build explicitly targets web and externalizes Electron. Keep this
# list deliberately narrow: everything else remains in the web-build profile and
# a missing dependency fails during the real build.
BLOCKBENCH_WEB_EXCLUDED_ROOT_PACKAGES = {
    '@electron/notarize', 'electron', 'electron-builder',
    '@electron/remote', 'electron-color-picker', 'electron-updater',
}
COLLAB_PACKAGE = {
    'private': True, 'type': 'module',
    'dependencies': {'colyseus': '0.18.6', '@colyseus/bun-websockets': '0.18.2', '@colyseus/sdk': '0.18.2'},
}


def external_builds_root(repo: Path) -> Path:
    """Resolve generated products beside Cinter, never inside the source checkout."""
    return cinterforgeBuildsRootPath(repo)


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _walk(root: Path):
    """Fast, unsorted filesystem walk. Never follows directory symlinks."""
    stack = [root]
    while stack:
        directory = stack.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    p = Path(entry.path)
                    yield p, entry
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(p)
                    except OSError:
                        pass
        except (FileNotFoundError, NotADirectoryError):
            continue


try:
    from .builds_inventory import generate_builds_report
except ImportError:
    from builds_inventory import generate_builds_report

def _link_or_copy(src: str, dst: str) -> str:
    try:
        os.link(src, dst)
        return dst
    except OSError:
        return shutil.copy2(src, dst)


def _count_tree(root: Path) -> tuple[int, int]:
    files = total = 0
    if root.is_file():
        st = root.stat(); return 1, st.st_size
    for p, entry in _walk(root):
        try:
            if entry.is_file(follow_symlinks=False):
                st = entry.stat(follow_symlinks=False); files += 1; total += st.st_size
        except OSError:
            pass
    return files, total


def _safe_asset_rel(value: str) -> str | None:
    value = value.strip().rstrip('),.;')
    if not value or value.startswith(('/', '\\')):
        return None
    rel = Path(value)
    if rel.is_absolute() or '..' in rel.parts:
        return None
    return rel.as_posix()


def _discover_asset_refs(repo: Path) -> set[str]:
    pattern = re.compile(r"Builds/InteractiveFiction/Assets/([^\"'<>\\\s]+)")
    refs: set[str] = set()
    # Input discovery must be source-authoritative. Never inspect generated Builds
    # output here: doing so makes one --update-data run expand the next preflight.
    for root in (
        repo / 'CinterForgeServer' / 'cinter' / 'ifplayer',
    ):
        if not root.is_dir():
            continue
        for path, entry in _walk(root):
            try:
                if not entry.is_file(follow_symlinks=False) or path.suffix.lower() not in ASSET_TEXT_SUFFIXES:
                    continue
                text = path.read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError):
                continue
            for match in pattern.finditer(text):
                rel = _safe_asset_rel(match.group(1))
                if rel:
                    refs.add(rel)
    return refs


def _add_asset(asset_root: Path, rel: str, selected: dict[str, str], reason: str) -> None:
    src = asset_root / rel
    if not src.is_file():
        return
    selected.setdefault(rel, reason)
    if src.suffix.lower() != '.gltf':
        return
    try:
        doc = json.loads(src.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return
    for collection in ('buffers', 'images'):
        for row in doc.get(collection, []) or []:
            uri = str(row.get('uri') or '').strip() if isinstance(row, dict) else ''
            if not uri or uri.startswith(('data:', 'http:', 'https:')):
                continue
            dep = (src.parent / uri).resolve()
            try:
                dep_rel = dep.relative_to(asset_root.resolve()).as_posix()
            except ValueError:
                raise RuntimeError(f'IF asset dependency escapes asset root: {src} -> {uri}')
            if dep.is_file():
                selected.setdefault(dep_rel, f'dependency of {rel}')


def _prepare_collaboration_final_artifact(repo: Path) -> tuple[Path | None, str | None]:
    """Cross-compile the finished Linux collaboration runtime; never transport Bun/node_modules."""
    root = external_builds_root(repo) / 'InteractiveFiction/Collaboration'
    script = repo / 'CinterForgeServer/cf/build_cinterforge/interactiveFiction/build_if_collaboration.py'
    if not script.is_file():
        return None, f'collaboration final artifact: builder missing: {script}'
    # Linux preflight consumes the already-produced Linux executable. Bun and
    # node_modules are maintainer build inputs, not preflight/runtime dependencies.
    # Native-smoke the finished artifact and stage it; fail loudly if it is absent.
    if platform.system() == 'Linux':
        linux_exe = root / 'linux-x64/CinterCollabServer'
        if not linux_exe.is_file():
            return None, f'collaboration final artifact: prebuilt Linux executable missing: {linux_exe}'
        print('[preflight] final-artifact: smoke-testing prebuilt Linux Collaboration executable (no Bun)...', flush=True)
        linux = subprocess.run([sys.executable, str(script), '--repo-root', str(repo), '--stage-prebuilt-linux'], cwd=repo, text=True)
        if linux.returncode:
            return None, f'collaboration final artifact: prebuilt Linux executable smoke/stage failed ({linux.returncode})'
    else:
        # Maintainer hosts build/smoke the native server and cross-compile Linux + Windows.
        print('[preflight] final-artifact: building all Collaboration targets...', flush=True)
        all_targets = subprocess.run([sys.executable, str(script), '--repo-root', str(repo), '--target', 'all'], cwd=repo, text=True)
        linux_exe = root / 'linux-x64/CinterCollabServer'
        windows_exe = root / 'windows-x64/CinterCollabServer.exe'
        if all_targets.returncode or not linux_exe.is_file() or not windows_exe.is_file():
            return None, f'collaboration final artifact: all-target build failed ({all_targets.returncode})'
    host_dir = 'macos-arm64' if platform.system() == 'Darwin' and platform.machine() == 'arm64' else ('linux-x64' if platform.system() == 'Linux' else platform.system().lower())
    host_exe = root / host_dir / ('CinterCollabServer.exe' if os.name == 'nt' else 'CinterCollabServer')
    if not host_exe.is_file():
        return None, f'collaboration final artifact: host executable missing after native build: {host_exe}'
    manifest_path = root / 'collaboration.json'
    try:
        collaboration_manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except Exception as exc:
        return None, f'collaboration final artifact: unreadable manifest after builds: {exc}'
    host_smoke = (collaboration_manifest.get('smoke_tests') or {}).get(host_dir) or {}
    if host_smoke.get('status') != 'passed' or host_smoke.get('graceful_shutdown') is not True:
        return None, f'collaboration final artifact: native smoke test evidence missing/failed for {host_dir}'
    return root, None

def _add_tree_to_plan(root: Path, payload_root: Path, plan: list[dict], reason: str) -> None:
    if not root.is_dir():
        return
    for path, entry in _walk(root):
        try:
            if entry.is_file(follow_symlinks=False):
                plan.append({'source': path, 'payload_rel': payload_root / path.relative_to(root),
                             'bytes': entry.stat(follow_symlinks=False).st_size, 'reason': reason})
        except OSError:
            continue


def _prepare_acquisition_offline_cache(repo: Path) -> tuple[Path | None, list[str]]:
    """Snapshot only the enabled raw acquisition downloads needed by offline update-data."""
    import csv
    source = repo / 'CinterForgePlugins/RAG/CinterForge RAGs - Acquisition Sources.csv'
    if not source.is_file():
        return None, [f'acquisition offline cache: CSV missing: {source}']
    with source.open(encoding='utf-8-sig', newline='') as stream:
        records = list(csv.DictReader(stream))
    cache = external_builds_root(repo) / ACQUISITION_CACHE_REL
    shutil.rmtree(cache, ignore_errors=True)
    missing: list[str] = []
    copied = 0
    for row in records:
        source_id = str(row.get('Source ID') or '').strip()
        enabled = str(row.get('Enabled') or '').strip().lower() not in {'', '0', 'false', 'no', 'off', 'disabled'}
        if not source_id or not enabled:
            continue
        corpus = re.sub(r'[^a-z0-9]+', '-', str(row.get('Output Corpus') or 'uncategorized').strip().lower()).strip('-')
        sid = re.sub(r'[^a-z0-9]+', '-', source_id.lower()).strip('-')
        ext = str(row.get('Extension') or '').strip().lstrip('.')
        if not ext:
            parser = str(row.get('Parser') or 'text').strip().lower()
            ext = {'json':'json','mediawiki':'json','html':'html','markdown':'md','text':'txt'}.get(parser, 'bin')
        src = external_builds_root(repo) / 'Intermediates/Downloads' / corpus / sid / f'source.{ext}'
        if not src.is_file():
            missing.append(f'acquisition offline cache: cached raw source missing for {source_id}: {src}')
            continue
        dst = cache / 'Downloads' / corpus / sid / f'source.{ext}'
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
    if missing:
        shutil.rmtree(cache, ignore_errors=True)
        return None, missing
    if copied == 0:
        return None, ['acquisition offline cache: no enabled acquisition sources were found']
    return cache, []



def _prepare_codeoss_final_artifact(repo: Path) -> tuple[Path | None, str | None]:
    """Build and require the finished Code - OSS Web runtime; never transport build inputs."""
    root = external_builds_root(repo) / 'InteractiveFiction/CodeOSS'
    module_path = repo / 'CinterForgeServer/cf/ifserver/maintenance/install/codeoss_install.py'
    # Tiny preflight unit-test fixtures intentionally omit the real producer.
    # A real CinterForge checkout always contains it; if it is present, Code-OSS
    # is mandatory and any producer/validation failure is fatal.
    if not module_path.is_file():
        return None, None
    server_root = repo / 'CinterForgeServer'
    if str(server_root) not in sys.path:
        sys.path.insert(0, str(server_root))
    try:
        from cf.ifserver.maintenance.install.codeoss_install import ensure_codeoss, validate_codeoss_web
        web = root / 'Web'
        if platform.system() == 'Linux':
            print('[preflight] final-artifact: validating prebuilt Code - OSS browser runtime (no upstream build)...', flush=True)
        else:
            print('[preflight] final-artifact: building Code - OSS browser runtime...', flush=True)
            ensure_codeoss(repo, refresh=True)
        manifest = root / 'codeoss.json'
        validate_codeoss_web(web)
        if not manifest.is_file():
            return None, f'codeoss final artifact: runtime manifest missing: {manifest}'
        return root, None
    except Exception as exc:
        return None, f'codeoss final artifact: build/validation failed: {exc}'


def _prepare_blockbench_final_artifact(repo: Path) -> tuple[Path | None, str | None]:
    """Require the finished Blockbench Web runtime. Build inputs never enter preflight."""
    root = external_builds_root(repo) / 'InteractiveFiction/Blockbench'
    if not root.exists():
        return None, None
    web = root / 'Web'
    manifest = root / 'blockbench.json'
    if not web.is_dir() or not (web / 'index.html').is_file() or not manifest.is_file():
        return None, f'blockbench final artifact: finished Web runtime is missing under {root}'
    return root, None

def _plan_payload(repo: Path) -> tuple[list[dict], list[str]]:
    """Plan only offline build prerequisites. Never duplicate IF authoring Assets."""
    plan: list[dict] = []
    missing: list[str] = []

    collaboration_root, collaboration_error = _prepare_collaboration_final_artifact(repo)
    if collaboration_error:
        missing.append(collaboration_error)
    elif collaboration_root:
        host_dir = 'macos-arm64' if platform.system() == 'Darwin' and platform.machine() == 'arm64' else ('linux-x64' if platform.system() == 'Linux' else platform.system().lower())
        host_name = 'CinterCollabServer.exe' if os.name == 'nt' else 'CinterCollabServer'
        runtime_rels = [Path('linux-x64/CinterCollabServer'), Path('windows-x64/CinterCollabServer.exe'), Path(host_dir) / host_name, Path('browser/colyseus.js'), Path('collaboration.json')]
        seen = set()
        for rel in runtime_rels:
            if rel in seen:
                continue
            seen.add(rel)
            src = collaboration_root / rel
            if not src.is_file():
                missing.append(f'collaboration final artifact: required runtime file missing: {src}')
                continue
            plan.append({'source': src, 'payload_rel': Path('InteractiveFiction/Collaboration') / rel,
                         'bytes': src.stat().st_size, 'reason': 'finished Collaboration runtime artifact'})
        licenses = collaboration_root / 'licenses'
        _add_tree_to_plan(licenses, Path('InteractiveFiction/Collaboration/licenses'), plan, 'Collaboration runtime license')

    blockbench_root, blockbench_error = _prepare_blockbench_final_artifact(repo)
    if blockbench_error:
        missing.append(blockbench_error)
    elif blockbench_root:
        pass  # packaged below as a compressed checked-in client library

    codeoss_root, codeoss_error = _prepare_codeoss_final_artifact(repo)
    if codeoss_error:
        missing.append(codeoss_error)

    # Blockbench and Code-OSS are durable client libraries, not preflight runtime
    # directory trees. Build deterministic compressed .cflib artifacts into the
    # repository vendor area, then transport only those archives on the one-time
    # handoff. Once checked in, ordinary builds need neither preflight nor upstream
    # producer trees for these browser tools.
    if blockbench_root and codeoss_root and not blockbench_error and not codeoss_error:
        try:
            from runtime.client_vendor import build_all, vendor_root
            vendor = build_all(repo, require_all=True)
            vroot = vendor_root(repo)
            for record in vendor.get('tools', []):
                src = vroot / str(record['archive'])
                plan.append({'source': src,
                             'payload_rel': Path('InteractiveFiction/OfflineCache/ClientVendor') / src.name,
                             'bytes': src.stat().st_size,
                             'reason': f"compressed checked-in client library for {record['tool']}"})
            vm = vroot / 'vendor_manifest.json'
            plan.append({'source': vm, 'payload_rel': Path('InteractiveFiction/OfflineCache/ClientVendor/vendor_manifest.json'),
                         'bytes': vm.stat().st_size, 'reason': 'pinned client-library inventory and hashes'})
        except Exception as exc:
            missing.append(f'client vendor artifact: build/validation failed: {exc}')

    # Build-only native tool/server artifacts needed by disconnected acceptance.
    # Inform remains under Tools; BDS remains under CraftMaster/Server and is never deployment Runtime.
    try:
        if not (repo / 'CinterForgeServer/cf/build_cinterforge/interactiveFiction/build_if_inform_toolchain.py').is_file():
            raise ModuleNotFoundError('fixture has no Inform toolchain producer')
        if platform.system() == 'Linux':
            inform_root = external_builds_root(repo) / 'InteractiveFiction/Tools/Inform'
            if not (inform_root / 'inform.json').is_file():
                raise RuntimeError(f'finished Inform toolchain missing: {inform_root}')
            print('[preflight] final-artifact: consuming prebuilt Inform toolchain (no host compiler discovery)...', flush=True)
        else:
            from interactiveFiction.build_if_inform_toolchain import build as build_inform_toolchain
            inform_root = build_inform_toolchain(repo, require_inform7=False)
        _add_tree_to_plan(inform_root, Path('InteractiveFiction/Tools/Inform'), plan, 'proven Inform compiler/toolchain')
    except ModuleNotFoundError:
        pass
    except Exception as exc:
        missing.append(f'inform toolchain artifact: {exc}')
    try:
        if not (repo / 'CinterForgeServer/cf/build_cinterforge/craftmaster/build_craftmaster_server.py').is_file():
            raise ModuleNotFoundError('fixture has no CraftMaster server producer')
        craft_root = external_builds_root(repo) / 'CraftMaster/Server'
        mac_bootstrap = None
        if platform.system() == 'Darwin' and platform.machine() == 'arm64':
            from craftmaster.craftmaster_mac_bootstrap import build as build_mac_bootstrap
            mac_bootstrap = build_mac_bootstrap(craft_root)
            print(f'[preflight] CraftMaster Mac bootstrap constructed: {mac_bootstrap}', flush=True)
            print('[preflight] CraftMaster Mac bootstrap: building ARM64 LinuxKit guest...', flush=True)
            subprocess.run([str(mac_bootstrap / 'build-mac-guest.sh')], cwd=mac_bootstrap, check=True)
            swiftc = shutil.which('swiftc')
            if not swiftc:
                raise RuntimeError('CraftMaster Mac bootstrap requires swiftc/Xcode command-line tools')
            launcher = mac_bootstrap / 'CinterBDSVM'
            entitlements = mac_bootstrap / 'CinterBDSVM.entitlements'
            entitlements.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict><key>com.apple.security.virtualization</key><true/></dict></plist>\n')
            subprocess.run([swiftc, '-O', '-framework', 'Virtualization', str(mac_bootstrap/'CinterBDSVM.swift'), '-o', str(launcher)], check=True)
            clang = shutil.which('clang')
            if not clang:
                raise RuntimeError('CraftMaster Mac bootstrap requires clang/Xcode command-line tools')
            relay = mac_bootstrap / 'CinterBDSNetRelay'
            subprocess.run([clang, '-O2', str(mac_bootstrap/'cinter_bds_lan_relay.c'), '-o', str(relay)], check=True)
            if not relay.is_file():
                raise RuntimeError(f'CraftMaster Mac bootstrap relay missing after compile: {relay}')
            print(f'[preflight] CraftMaster Mac NetherNet LAN relay built: {relay}', flush=True)
            codesign = shutil.which('codesign')
            if not codesign:
                raise RuntimeError('CraftMaster Mac bootstrap requires codesign')
            subprocess.run([codesign, '--force', '--sign', '-', '--entitlements', str(entitlements), str(launcher)], check=True)
            subprocess.run([codesign, '--verify', '--strict', '--verbose=2', str(launcher)], check=True)
            signed = subprocess.run([codesign, '-d', '--entitlements', ':-', str(launcher)], text=True, capture_output=True, check=True)
            signed_text = (signed.stdout or '') + (signed.stderr or '')
            if 'com.apple.security.virtualization' not in signed_text:
                raise RuntimeError('CraftMaster Mac bootstrap launcher signature is missing com.apple.security.virtualization')
            print('[preflight] CraftMaster Mac bootstrap launcher signature/virtualization entitlement verified', flush=True)
            if not launcher.is_file():
                raise RuntimeError(f'CraftMaster Mac bootstrap launcher missing after compile: {launcher}')
            print(f'[preflight] CraftMaster Mac bootstrap launcher built: {launcher}', flush=True)
            from craftmaster.build_craftmaster_server import build as build_craftmaster_server
            build_craftmaster_server(repo, offline=False)
            from craftmaster.craftmaster_mac_bootstrap import smoke as smoke_mac_craftmaster
            from craftmaster.build_craftmaster_server import extract_pristine_acceptance_server
            acceptance_server = craft_root / 'Linux/AcceptanceServer'
            if acceptance_server.exists():
                shutil.rmtree(acceptance_server)
            try:
                extract_pristine_acceptance_server(craft_root / 'Linux/bedrock-server.zip', acceptance_server)
                mac_proof = smoke_mac_craftmaster(mac_bootstrap, acceptance_server)
            finally:
                shutil.rmtree(acceptance_server, ignore_errors=True)
            print(f"[preflight] CraftMaster Mac BDS smoke: {mac_proof['status']}", flush=True)
        if platform.system() == 'Linux':
            print('[preflight] final-artifact: consuming prebuilt CraftMaster server handoff (no Microsoft acquisition)...', flush=True)
            # Acceptance must exercise the real staged BDS, not just validate
            # that its ZIP exists.  Recreate the expanded server from that
            # exact archive when necessary, then require network + console +
            # graceful-shutdown acceptance through the production controller.
            from craftmaster.build_craftmaster_server import smoke as smoke_craftmaster_server
            archive = craft_root / 'Linux/bedrock-server.zip'
            server = craft_root / 'Linux/Server'
            if not archive.is_file():
                raise RuntimeError(f'finished Linux BDS archive missing: {archive}')
            if not (server / 'bedrock_server').is_file():
                # Restore the official executable without deleting existing worlds,
                # server configuration, or installed resource/behavior packs.
                # The shared builder handles staging and atomic replacement.
                from craftmaster.build_craftmaster_server import (
                    _replace_server_from_archive_preserving_state,
                )
                _replace_server_from_archive_preserving_state(archive, server)
                executable = server / 'bedrock_server'
                if not executable.is_file():
                    raise RuntimeError(f'Linux BDS archive lacks bedrock_server: {archive}')
                executable.chmod(executable.stat().st_mode | 0o111)
            proof = smoke_craftmaster_server(server)
            print(f"[preflight] CraftMaster Linux BDS smoke: {proof['status']}", flush=True)
        elif platform.system() != 'Darwin':
            from craftmaster.build_craftmaster_server import build as build_craftmaster_server
            build_craftmaster_server(repo, offline=False)
        # Ship only the official Bedrock distribution for the target host.
        # Windows runs native BDS: no Linux guest or Mac bootstrap in its handoff.
        host_system = platform.system()
        if host_system == 'Windows':
            server_artifacts = (
                Path('Windows/bedrock-server.zip'),
                Path('Windows/source.json'),
                Path('server.json'),
            )
        elif host_system in ('Darwin', 'Linux'):
            server_artifacts = (
                Path('Linux/bedrock-server.zip'),
                Path('Linux/source.json'),
                Path('server.json'),
            )
        else:
            raise RuntimeError(f'Unsupported CraftMaster Bedrock host: {host_system}')

        for relative_path in server_artifacts:
            source_path = craft_root / relative_path
            if not source_path.is_file():
                raise RuntimeError(f'CraftMaster handoff artifact missing: {source_path}')
            plan.append({
                'source': source_path,
                'payload_rel': Path('CraftMaster/Server') / relative_path,
                'bytes': source_path.stat().st_size,
                'reason': f'official {host_system} Bedrock distribution',
            })

        if mac_bootstrap is not None:
            # A runnable Mac guest needs the compiled kernel, initrd, signed
            # virtualization launcher, relay, and build fingerprint together.
            # Do not publish a handoff containing only bootstrap source files.
            required_mac_artifacts = (
                'bootstrap.json', 'built-source-fingerprint.txt',
                'cinter-bds-kernel', 'cinter-bds-initrd.img',
                'cinter-bds-cmdline', 'run-mac-bds.sh',
                'CinterBDSVM', 'CinterBDSNetRelay',
            )
            for artifact_name in required_mac_artifacts:
                artifact = mac_bootstrap / artifact_name
                if not artifact.is_file() or artifact.stat().st_size == 0:
                    raise RuntimeError(f'CraftMaster Mac bootstrap handoff artifact missing or empty: {artifact}')
            bootstrap_manifest = json.loads((mac_bootstrap / 'bootstrap.json').read_text(encoding='utf-8'))
            built_fingerprint = (mac_bootstrap / 'built-source-fingerprint.txt').read_text(encoding='utf-8').strip()
            if not built_fingerprint or bootstrap_manifest.get('source_fingerprint') != built_fingerprint:
                raise RuntimeError('CraftMaster Mac bootstrap manifest and compiled guest fingerprint disagree')
            for source_path in sorted(mac_bootstrap.iterdir()):
                if source_path.is_file():
                    plan.append({
                        'source': source_path,
                        'payload_rel': Path('CraftMaster/Server/MacBootstrap') / source_path.name,
                        'bytes': source_path.stat().st_size,
                        'reason': 'Apple-Silicon CraftMaster BDS bootstrap source',
                    })
    except ModuleNotFoundError:
        pass
    except Exception as exc:
        missing.append(f'craftmaster server artifact: {exc}')

    if platform.system() == 'Linux':
        acquisition_cache = external_builds_root(repo) / ACQUISITION_CACHE_REL
        acquisition_errors = [] if acquisition_cache.is_dir() and any(p.is_file() for p in acquisition_cache.rglob('*')) else [f'acquisition offline cache: finished cache missing: {acquisition_cache}']
        if not acquisition_errors:
            print('[preflight] final-artifact: consuming prebuilt acquisition cache (no network acquisition)...', flush=True)
    else:
        acquisition_cache, acquisition_errors = _prepare_acquisition_offline_cache(repo)
    missing.extend(acquisition_errors)
    if acquisition_cache:
        _add_tree_to_plan(
            acquisition_cache,
            ACQUISITION_CACHE_REL,
            plan,
            'offline raw acquisition source required by Linux --update-data',
        )

    # Hard invariant: preflight is a build-prerequisite handoff, not a duplicate
    # of the maintainer's InteractiveFiction/Assets authoring library.
    forbidden = Path('InteractiveFiction/Assets')
    leaked = [item for item in plan if Path(item['payload_rel']) == forbidden or forbidden in Path(item['payload_rel']).parents]
    if leaked:
        paths = ', '.join(str(item['payload_rel']) for item in leaked[:10])
        raise RuntimeError(f'preflight planner attempted to capture forbidden InteractiveFiction/Assets content: {paths}')
    return plan, missing


def stage(repo: Path, *, report_already_generated: bool = False) -> Path:
    repo = repo.resolve()
    # preflight_handoff.py is also executed directly by Cinter. In that mode Python
    # only puts this script's directory on sys.path, not CinterForgeServer, so
    # absolute `cinter.*` imports used by the producer helpers would fail. Make
    # the repository package root explicit before importing any helper.
    server_root = repo / 'CinterForgeServer'
    if str(server_root) not in sys.path:
        sys.path.insert(0, str(server_root))

    builds = external_builds_root(repo); out = builds / HANDOFF_DIR; zpath = builds / HANDOFF_ZIP
    if not report_already_generated:
        generate_builds_report(repo)

    # Pin the exact-version IFPlayer CDN libraries into the repository before
    # planning. Tiny unit-test fixture repos omit the real IFPlayer tree and skip it.
    if (repo / 'CinterForgeWebApp/static/Code/IFPlayer/ifplayer.html').is_file():
        from runtime.pin_ifplayer_browser_libs import ensure as ensure_pinned_browser_libs
        ensure_pinned_browser_libs(repo)

    # Nothing under Payload is created until selection and the complete budget check pass.
    print('[preflight] planning: discovering exact non-reproducible inputs (no staging yet)...', flush=True)
    plan, missing = _plan_payload(repo)

    # _plan_payload prepares the finished Collaboration/browser producer. Consolidate
    # all finished external browser runtimes into authoritative Libs only after that.
    # Consumer/developer preflight must not require maintainer-only Graphviz/Bocfel
    # producer trees. external_frontend_libs accepts the durable Libs authority or
    # the checked-in IFPlayer runtime closure and only fails when all are absent.
    if (repo / 'CinterForgeWebApp/static/Code/IFPlayer/ifplayer.html').is_file():
        from runtime.external_frontend_libs import sync as sync_external_frontend_libs
        sync_external_frontend_libs(repo, require_all=True)
        # The consolidated Libs tree is the authority. Rebuild its human pin ledger
        # after producer outputs have landed, then fail if executable frontend code
        # still lives outside Libs or a direct remote script/link remains.
        from runtime.client_vendor import refresh_requirements
        refresh_requirements(repo)
        from runtime.frontend_dependency_audit import audit as audit_frontend_dependencies
        audit_frontend_dependencies(repo)

    # Legal is generated after Libs consolidation so it reviews the same dependency set.
    from common.legal_bundle import collect as collect_legal_bundle
    collect_legal_bundle(repo)
    # Vendor artifacts are generated directly into their final repository folder.
    # Mirror the pin ledger at Payload root for handoff/review as well.
    vendor_root_path = repo / 'CinterForgeWebApp/static/Code/Libs/CinterForgeVendor'
    vendor_requirements = repo / 'CinterForgeWebApp/static/Code/Libs/REQUIREMENTS.md'
    if vendor_requirements.is_file():
        plan.append({'source': vendor_requirements, 'payload_rel': Path('REQUIREMENTS.md'),
                     'payload_at_root': True, 'bytes': vendor_requirements.stat().st_size,
                     'reason': 'complete pinned client-library requirements ledger'})

    # Carry the exact Fixed9-owned IF frontend runtime closure directly.
    if_lib_root = repo / 'CinterForgeWebApp/static/Code/IFPlayer/Runtime/Libs'
    if if_lib_root.is_dir() and (repo / 'CinterForgeWebApp/static/Code/IFPlayer/ifplayer.html').is_file():
        for source, entry in _walk(if_lib_root):
            if entry.is_file(follow_symlinks=False) and source.name != '.DS_Store' and not source.name.startswith('._'):
                rel = source.relative_to(if_lib_root)
                plan.append({'source': source, 'payload_rel': Path('ClientLibs') / rel,
                             'payload_at_root': True, 'bytes': entry.stat(follow_symlinks=False).st_size,
                             'reason': 'authoritative Interactive Fiction frontend runtime library'})

    legal_root = cinterforgeBuildsRootPath(repo) / 'Legal/Generated/InteractiveFiction'
    if legal_root.is_dir():
        for path, entry in _walk(legal_root):
            if entry.is_file(follow_symlinks=False):
                plan.append({'source': path, 'payload_rel': Path('Legal') / path.relative_to(legal_root),
                             'payload_at_root': True, 'bytes': entry.stat(follow_symlinks=False).st_size,
                             'reason': 'generated third-party legal review bundle from Builds/Legal'})
    cache_errors = [item for item in missing if item.startswith(('collaboration final artifact:', 'acquisition offline cache:', 'blockbench final artifact:', 'codeoss final artifact:', 'client vendor artifact:', 'inform toolchain artifact:', 'craftmaster server artifact:'))]
    if cache_errors:
        raise RuntimeError('preflight cannot produce a reproducible Linux handoff before staging: ' + '; '.join(cache_errors))
    planned_files = len(plan); planned_bytes = sum(int(x['bytes']) for x in plan)
    print(f'[preflight] planning complete: {planned_files:,} files, {planned_bytes:,} bytes', flush=True)
    if planned_files > MAX_PAYLOAD_FILES or planned_bytes > MAX_PAYLOAD_BYTES:
        largest = sorted(plan, key=lambda x: int(x['bytes']), reverse=True)[:10]
        details = '\n'.join(f"  {int(x['bytes']):>12,}  {x['payload_rel']}" for x in largest)
        raise RuntimeError(
            f'preflight payload budget exceeded before staging: {planned_files:,} files / {planned_bytes:,} bytes; '
            f'limits are {MAX_PAYLOAD_FILES:,} files / {MAX_PAYLOAD_BYTES:,} bytes. Largest planned files:\n{details}'
        )

    shutil.rmtree(out, ignore_errors=True); zpath.unlink(missing_ok=True)
    payload = out / 'Payload' / 'Builds'; payload.mkdir(parents=True)
    captured = []
    print('[preflight] staging: exact planned inputs...', flush=True)
    for index, item in enumerate(plan, 1):
        src = Path(item['source']); dst = (out / 'Payload' if item.get('payload_at_root') else payload) / Path(item['payload_rel'])
        dst.parent.mkdir(parents=True, exist_ok=True)
        _link_or_copy(str(src), str(dst))
        captured.append({'path': item['payload_rel'].as_posix(), 'bytes': int(item['bytes']), 'reason': item['reason']})
        if index % PROGRESS_FILES == 0:
            print(f'[preflight] staging: {index:,}/{planned_files:,} files...', flush=True)

    # The exhaustive Builds inventory stays beside the handoff locally. It is diagnostic
    # metadata, not a restore input, and can be hundreds of MB; never transport it.
    excluded = list(REPRODUCIBLE_ROOTS) + [
        'InteractiveFiction/Intermediates', 'InteractiveFiction/MaintainerTools',
        'InteractiveFiction/ToolBundles', 'CraftMaster', 'Registry', 'Manifest',
    ]
    manifest = {
        'schema': 3, 'generated_utc': datetime.now(timezone.utc).isoformat(),
        'purpose': 'Restore exact non-downloadable inputs required before --update-data and product launch.',
        'captured_files': captured, 'captured_file_count': planned_files, 'captured_bytes': planned_bytes,
        'missing_inputs': missing, 'reproducible_not_captured': excluded,
        'payload_budget': {'max_files': MAX_PAYLOAD_FILES, 'max_bytes': MAX_PAYLOAD_BYTES},
        'integrity_note': 'Selection and budget are finalized before Payload is created; ZIP structure is validated.',
    }
    (out / 'PREFLIGHT_MANIFEST.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    lines = ['# CinterForge Preflight Handoff', '', f'Captured files: {planned_files:,}', f'Captured bytes: {planned_bytes:,}', '', '## Captured exact inputs']
    lines += [f"- {x['path']} ({x['bytes']:,} bytes) — {x['reason']}" for x in captured]
    lines += ['', '## Missing local inputs'] + [f'- {x}' for x in missing]
    lines += ['', '## Explicitly reproducible/generated and not captured'] + [f'- {x}' for x in excluded]
    (out / 'PREFLIGHT_REPORT.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    restore = """#!/usr/bin/env python3
from pathlib import Path
import argparse, shutil, platform, zipfile
ap=argparse.ArgumentParser()
ap.add_argument('repo_root_positional', nargs='?', type=Path)
ap.add_argument('--repo-root', dest='repo_root_option', type=Path)
a=ap.parse_args()
here=Path(__file__).resolve().parent.parent
repo=(a.repo_root_option or a.repo_root_positional or Path.cwd()).resolve()
# The handoff is invoked with the CinterForge source root, not the Cinter root.
# Restore generated assets beside Cinter, never into the source checkout.
if repo.name != 'CinterForge' or repo.parent.name != 'Cinter':
    raise SystemExit(f'Expected Cinter/CinterForge source root, got: {repo}')
src=here/'Payload'/'Builds'; dst=repo.parent.parent/'Builds'
for p in src.rglob('*'):
    rel=p.relative_to(src); q=dst/rel
    if p.is_dir(): q.mkdir(parents=True,exist_ok=True)
    elif p.is_file(): q.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(p,q)

# The handoff transports the official BDS archive, not an expanded mutable
# server directory. Refresh through the same state-preserving implementation
# used by the CraftMaster builder whenever the archive has changed.
system = platform.system()
if system in ('Windows', 'Linux', 'Darwin'):
    import hashlib, json, sys
    platform_name = 'Windows' if system == 'Windows' else 'Linux'
    executable_name = 'bedrock_server.exe' if system == 'Windows' else 'bedrock_server'
    server_root = dst / 'CraftMaster' / 'Server' / platform_name
    archive = server_root / 'bedrock-server.zip'
    executable = server_root / 'Server' / executable_name
    marker = server_root / 'restored-archive-sha256.txt'
    if not archive.is_file():
        raise RuntimeError(f'Missing restored {platform_name} Bedrock archive: {archive}')
    digest = hashlib.file_digest(archive.open('rb'), 'sha256').hexdigest()
    source_marker = server_root / 'source.json'
    if source_marker.is_file():
        expected = json.loads(source_marker.read_text(encoding='utf-8')).get('sha256')
        if expected and expected != digest:
            raise RuntimeError(f'Restored Bedrock archive does not match source.json: {archive}')
    current = marker.read_text(encoding='utf-8').strip() if marker.is_file() else None
    if current != digest or not executable.is_file():
        build_root = repo / 'CinterForgeServer' / 'cinter' / 'build_cinterforge'
        if str(build_root) not in sys.path:
            sys.path.insert(0, str(build_root))
        from craftmaster.build_craftmaster_server import _replace_server_from_archive_preserving_state
        _replace_server_from_archive_preserving_state(archive, executable.parent)
        if not executable.is_file():
            raise RuntimeError(f'Restored Bedrock archive lacks {executable_name}: {archive}')
        if system != 'Windows':
            executable.chmod(executable.stat().st_mode | 0o111)
        marker.write_text(digest + '\n', encoding='utf-8')
        print(f'[preflight] refreshed {platform_name} Bedrock server from restored archive: {executable}')
    elif system != 'Windows':
        executable.chmod(executable.stat().st_mode | 0o111)
# A macOS handoff must contain a complete compiled guest, not just source.
# Verify the restored files before allowing the handoff to report success.
if system == 'Darwin':
    bootstrap = dst / 'CraftMaster' / 'Server' / 'MacBootstrap'
    if bootstrap.is_dir():
        import json
        required = (
            'bootstrap.json', 'built-source-fingerprint.txt',
            'cinter-bds-kernel', 'cinter-bds-initrd.img',
            'cinter-bds-cmdline', 'run-mac-bds.sh',
            'CinterBDSVM', 'CinterBDSNetRelay',
        )
        for name in required:
            artifact = bootstrap / name
            if not artifact.is_file() or artifact.stat().st_size == 0:
                raise RuntimeError(f'Incomplete restored CraftMaster Mac bootstrap: {artifact}')
        manifest = json.loads((bootstrap / 'bootstrap.json').read_text(encoding='utf-8'))
        fingerprint = (bootstrap / 'built-source-fingerprint.txt').read_text(encoding='utf-8').strip()
        if not fingerprint or manifest.get('source_fingerprint') != fingerprint:
            raise RuntimeError('Restored CraftMaster Mac bootstrap fingerprint mismatch')
# Restore one-time generated client libraries into the repository vendor area so
# they can be checked in and ordinary consumers no longer need this handoff.
cv=dst/'InteractiveFiction/OfflineCache/ClientVendor'
if cv.is_dir():
    vend=repo/'CinterForgeWebApp/static/Code/Libs/CinterForgeVendor'; vend.mkdir(parents=True,exist_ok=True)
    for p in cv.iterdir():
        if p.is_file(): shutil.copy2(p, vend/p.name)
# Restore the human-readable frontend dependency ledger at the Libs root.
req=here/'Payload'/'REQUIREMENTS.md'
if req.is_file():
    libs=repo/'CinterForgeWebApp/static/Code/Libs'; libs.mkdir(parents=True,exist_ok=True)
    shutil.copy2(req, libs/'REQUIREMENTS.md')
# Restore the authoritative IF frontend library closure into the repository.
client_if=here/'Payload'/'ClientLibs'
if client_if.is_dir():
    if_dst=repo/'CinterForgeWebApp/static/Code/Libs'
    # Overlay rather than delete: the payload is the runtime closure and intentionally
    # excludes authoring-only files. Runtime bytes themselves are replaced exactly.
    for p in client_if.rglob('*'):
        rel=p.relative_to(client_if); q=if_dst/rel
        if p.is_dir(): q.mkdir(parents=True,exist_ok=True)
        elif p.is_file(): q.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(p,q)
# Restore only the owned generated legal subtree into Builds/Legal.
# Never replace the user's other legal documents or create WebApp/Libs/Legal.
legal=here/'Payload'/'Legal'
if legal.is_dir():
    legal_dst=dst/'Legal/Generated/InteractiveFiction'
    shutil.rmtree(legal_dst, ignore_errors=True); shutil.copytree(legal, legal_dst)
# Seed the normal acquisition Downloads tree from the explicit offline cache.
acq=dst/'InteractiveFiction/OfflineCache/Acquisition/Downloads'
if acq.is_dir():
    normal=dst/'Intermediates/Downloads'
    for p in acq.rglob('*'):
        rel=p.relative_to(acq); q=normal/rel
        if p.is_dir(): q.mkdir(parents=True,exist_ok=True)
        elif p.is_file(): q.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(p,q)
print(f'[preflight] restored staged prerequisites into {dst}')
"""
    rp = out / 'restore_preflight.py'; rp.write_text(restore, encoding='utf-8'); rp.chmod(rp.stat().st_mode | stat.S_IXUSR)
    print('[preflight] package: writing ZIP (store mode; no recompression)...', flush=True)
    zipped_files = zipped_bytes = 0; next_bytes = PROGRESS_BYTES; started = time.monotonic()
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_STORED, allowZip64=True) as z:
        for p, entry in _walk(out):
            try:
                if entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False); z.write(p, p.relative_to(builds).as_posix())
                    zipped_files += 1; zipped_bytes += st.st_size
                    if zipped_files % PROGRESS_FILES == 0 or zipped_bytes >= next_bytes:
                        print(f'[preflight] package: {zipped_files:,} files, {zipped_bytes:,} bytes...', flush=True)
                        while zipped_bytes >= next_bytes: next_bytes += PROGRESS_BYTES
            except OSError as exc:
                raise RuntimeError(f'failed to package {p}: {exc}') from exc
    print(f'[preflight] package written: {zipped_files:,} files, {zipped_bytes:,} bytes in {time.monotonic()-started:.1f}s', flush=True)
    print('[preflight] package: validating ZIP structure...', flush=True)
    with zipfile.ZipFile(zpath) as z: bad = z.testzip()
    if bad: raise RuntimeError(f'preflight ZIP integrity failed at {bad}')
    print('[preflight] package validation complete.', flush=True)

    # The same proven outputs are also a normal product artifact. Publish later
    # uploads this archive; a second developer machine consumes it via setup only.
    from cf.build_cinterforge.runtime.developer_runtime_bundle import ARCHIVE_NAME as DEV_ARCHIVE_NAME, prepare_archive as prepare_developer_runtime
    dev_archive = external_builds_root(repo) / 'Intermediates/Publish/DeveloperRuntime' / DEV_ARCHIVE_NAME
    dev = prepare_developer_runtime(repo, dev_archive)
    print(f"[preflight] developer runtime staged: {dev_archive} sha256={dev['sha256'][:12]}", flush=True)
    return zpath

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); ap.add_argument('--report-already-generated',action='store_true'); ap.add_argument('--report-only',action='store_true'); a=ap.parse_args()
    repo=a.repo_root.resolve()
    if a.report_only:
        generate_builds_report(repo); return
    p=stage(repo,report_already_generated=a.report_already_generated); print(f'[preflight] handoff package: {p}')
if __name__=='__main__': main()
