"""ServerSDK-owned LinuxKit lifecycle: Setup prepares; Stage only verifies.

Setup provisions the kernel, signed VM launcher with LAN relay, guest glibc and native
NetherNet probe. Stage is read-only; Test starts only the completed runtime for acceptance.
"""
# CINTERFORGE SOURCE HEADER — host/linux/lifecycle.py
# PURPOSE: Implements the Linux lifecycle owner for guest VM tooling, Bedrock runtime and cross-platform launcher integration.
# OWNERSHIP: This authored source is part of the ServerSDK runtime.
# STARTUP: Called or loaded by the existing lifecycle/entry point; no
#          hidden dependency provisioning or alternate VM is allowed.
# SHUTDOWN: Release only resources explicitly owned by this component.
# CALLERS: Preserve existing APIs, filenames, CLI flags and data formats.
# KEY CLASSES / METHODS:
#   _call: Handle call through this component's established interfaces.
#   _linuxkit: Handle linuxkit through this component's established interfaces.
#   managed_setup_docker: Start the single disposable c Docker producer for LinuxKit inputs.
#   setup_kernel: Build the LinuxKit kernel/initrd in Setup, never in Build/Stage/Test.
#   verify: Verify verify for this module.
#   prepare_guest: Produce the Server's complete guest closure during Setup only.
#   verify_guest: Read-only closure verification; never starts Docker, Colima or a compiler.
#   setup: Handle setup through this component's established interfaces.
#   stage_guest: Read-only check of the Setup-produced closure (no VM, writes or builds).
#   _licensed: Handle licensed through this component's established interfaces.
#   ...and 3 additional internal entry points; see their local documentation.
# MAINTENANCE: Keep generated outputs in sibling Builds or the actual
# Steam library; do not change Lagomorph timings, user assets or guest
# readiness without tracing their real callers and failure boundaries.
from __future__ import annotations

import runpy

import argparse
import hashlib
import shutil
import tempfile
import json
import os
from pathlib import Path

# Resolve from the SDK itself, including standalone producer invocations.
application_root = runpy.run_path(str(Path(__file__).resolve().parents[3] /
                                      'Common/Hosting/application_paths.py'))['application_root']
import platform
import subprocess
import sys

REPO = Path(__file__).resolve().parents[4]
WORKSPACE = REPO.parent
BUILDS = WORKSPACE / 'Builds'
HERE = Path(__file__).resolve().parent

# Direct `python host/linux/lifecycle.py` starts with host/linux/ on sys.path, not
# the repository root; make package imports independent of the caller's PATH.
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def _call(*arguments: str) -> None:
    print('[ServerSDK LinuxKit] ' + ' '.join(arguments), flush=True)
    subprocess.run(arguments, check=True, cwd=REPO,
                   env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))


def _linuxkit() -> Path:
    return BUILDS / 'Applications/CreativeSuite/CFOS/LinuxKit'  # Existing shared stage, no migration of user VM state.


def managed_setup_docker() -> tuple[str, dict[str, str]]:
    """Start the single disposable c Docker producer for LinuxKit inputs.

    Setup also reuses this producer for Linux/Windows toolchain image builds
    after Bedrock acceptance. No w VM is needed or permitted.
    """
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        raise RuntimeError('LinuxKit guest provisioning requires Apple Silicon macOS')
    from .managed_backend import ensure_backend, source_directory
    return ensure_backend(source_directory(REPO))


def setup_kernel() -> None:
    """Build the LinuxKit kernel/initrd in Setup, never in Build/Stage/Test."""
    _call(sys.executable, '-B', str(HERE / 'build_linux.py'), '--repo-root', str(REPO))


def verify() -> None:
    _call(sys.executable, '-B', str(HERE / 'build_linux.py'), '--repo-root', str(REPO), '--verify-only')


def prepare_guest() -> Path:
    """Produce the Server's complete guest closure during Setup only.

    The source LinuxKit image is preserved, while the signed VZ launcher,
    LAN relay, Ubuntu loader and probe are built under Server-owned Builds.
    """
    from .build_linux import verify_shared_bootstrap
    verify_shared_bootstrap(REPO, require_launcher=False)
    origin = _linuxkit()
    output = BUILDS / 'Applications/CinterForgeServer/Dependencies/LinuxKit/mac/arm64'
    names = ('cinter-bds-kernel', 'cinter-bds-initrd.img',
             'cinter-bds-cmdline', 'built-source-fingerprint.txt')
    source_hash = {}
    for name in names:
        file = origin / name
        if not file.is_file() or file.is_symlink():
            raise RuntimeError(f'LinuxKit stage component missing or non-regular: {file}')
        source_hash[name] = hashlib.sha256(file.read_bytes()).hexdigest()
    if any(p.is_symlink() for p in (output, *output.parents)):
        raise RuntimeError(f'Linked Server-owned guest path: {output}')
    if output.exists():
        if not output.is_dir():
            raise RuntimeError(f'Unsafe Server-owned generated guest directory: {output}')
        # Setup may refresh its OWN disposable generated inputs when source
        # changed; Build/Stage/Test never repair them. Keep all other paths,
        # particularly installed Bedrock worlds, entirely untouched.
        mismatch = any(
            not (output / name).is_file() or (output / name).is_symlink() or
            hashlib.sha256((output / name).read_bytes()).hexdigest() != digest
            for name, digest in source_hash.items()
        )
        if mismatch:
            shutil.rmtree(output)
    if not output.exists():
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='LinuxKit-', dir=output.parent) as tmp:
            candidate = Path(tmp) / 'arm64'
            candidate.mkdir()
            for name in names:
                shutil.copy2(origin / name, candidate / name)
            candidate.rename(output)
    # These are disposable Setup-owned files. Never refresh one through a link.
    for name in ('CinterBDSVM', 'vm-launcher-source-fingerprint.txt', 'CinterBDSVM.new',
                 'CinterBDSNetRelay', 'CinterBDSNetRelay.new', 'relay-source-sha256.json',
                 'run-mac-bds.sh'):
        path = output / name
        if path.is_symlink():
            path.unlink()
    # ServerSDK owns the VM launcher, including networking mode and signature.
    # Refresh it without rebuilding or modifying the shared CFOS guest image.
    if platform.system() == 'Darwin':
        from .launcher_signing import sign_launcher, has_virtualization_entitlement
        swift = HERE / 'CinterBDSVM.swift'
        digest = hashlib.sha256(swift.read_bytes() + (HERE / 'CinterBDSVM.entitlements').read_bytes()).hexdigest() + '\n'
        fingerprint = output / 'vm-launcher-source-fingerprint.txt'
        target = output / 'CinterBDSVM'
        if (not target.is_file() or not fingerprint.is_file() or
                fingerprint.read_text() != digest or
                not has_virtualization_entitlement(target)):
            with tempfile.TemporaryDirectory(prefix='VMLauncher-', dir=output.parent) as temporary:
                candidate = Path(temporary) / 'CinterBDSVM'
                subprocess.run(['/usr/bin/xcrun', 'swiftc', '-framework', 'Virtualization',
                                '-o', str(candidate), str(swift)], check=True)
                sign_launcher(candidate)
                shutil.copy2(candidate, output / 'CinterBDSVM.new')
                (output / 'CinterBDSVM.new').replace(target)
                fingerprint.write_text(digest)
                print('[ServerSDK LinuxKit] staged signed VM launcher', flush=True)
    # The original Mac release exposed Bedrock on the LAN with a small
    # user-space relay. Rebuild it in Setup if its source or binary changed.
    # This does not touch the guest kernel or the player's worlds.
    if platform.system() == 'Darwin':
        import json
        from .bedrock_launcher import LAN_RELAY_C
        receipt = output / 'relay-source-sha256.json'
        relay_binary = output / 'CinterBDSNetRelay'
        source_digest = hashlib.sha256(LAN_RELAY_C.encode('utf-8')).hexdigest()
        try:
            saved = json.loads(receipt.read_text())
        except (OSError, ValueError):
            saved = {}
        if (not relay_binary.is_file() or relay_binary.is_symlink() or
                saved.get('source_sha256') != source_digest or
                hashlib.sha256(relay_binary.read_bytes()).hexdigest() != saved.get('binary_sha256')):
            sdk = subprocess.run(['/usr/bin/xcrun', '--sdk', 'macosx', '--show-sdk-path'],
                                 check=True, capture_output=True, text=True).stdout.strip()
            compiler = subprocess.run(['/usr/bin/xcrun', '--sdk', 'macosx', '-f', 'clang'],
                                      check=True, capture_output=True, text=True).stdout.strip()
            with tempfile.TemporaryDirectory(prefix='BedrockRelay-', dir=output.parent) as scratch:
                source = Path(scratch) / 'cinter_bds_lan_relay.c'
                built = Path(scratch) / 'CinterBDSNetRelay'
                source.write_text(LAN_RELAY_C, encoding='utf-8')
                subprocess.run([compiler, '-arch', 'arm64', '-isysroot', sdk,
                                '-O2', '-pthread', '-o', str(built), str(source)], check=True)
                if not built.is_file() or not built.stat().st_size:
                    raise RuntimeError('Bedrock LAN relay compilation produced no binary')
                built.chmod(0o755)
                digest = hashlib.sha256(built.read_bytes()).hexdigest()
                candidate = output / 'CinterBDSNetRelay.new'
                shutil.copy2(built, candidate)
                candidate.replace(relay_binary)
                receipt.write_text(json.dumps({'source_sha256': source_digest,
                                              'binary_sha256': digest}, sort_keys=True) + '\n')
            print('[ServerSDK LinuxKit] staged Bedrock LAN relay', flush=True)
    # The VM launcher alone cannot run the installed Bedrock package: retain
    # the existing managed Ubuntu glibc and ARM64 probe producer, independently
    # of the Bedrock server/EULA acquisition performed by the user later.
    if platform.system() == 'Darwin':
        from .guest_inputs import provision_guest_runtime
        docker, env = managed_setup_docker()
        provision_guest_runtime(output / 'GuestRuntime', docker, env)
    # Assemble the existing NAT VM launcher with its owned host LAN relay.
    from .bedrock_launcher import RUN_SH
    original = RUN_SH
    runner = original.replace(
        '[ -d "$HERE/glibc-x86_64" ]',
        '[ -d "$HERE/GuestRuntime/glibc-x86_64" ]').replace(
        'cp -R "$HERE/glibc-x86_64" "$BDS/.cinter/glibc-x86_64"',
        'cp -R "$HERE/GuestRuntime/glibc-x86_64" "$BDS/.cinter/glibc-x86_64"').replace(
        'cp "$HERE/cinter-nethernet-probe-linux-arm64" "$BDS/.cinter/cinter-nethernet-probe"',
        'cp "$HERE/GuestRuntime/cinter-nethernet-probe" "$BDS/.cinter/cinter-nethernet-probe"')
    if (runner == original or 'CinterBDSNetRelay' not in runner or
            'PROPS_BACKUP' in runner or 'set_prop' in runner):
        raise RuntimeError('Source LinuxKit LAN relay launcher contract changed')
    launcher = output / 'run-mac-bds.sh'
    if not launcher.is_file() or launcher.read_text() != runner:
        launcher.write_text(runner)
        launcher.chmod(0o755)
    return output


def verify_guest(*, output=None) -> Path:
    """Read-only closure verification; never starts Docker, Colima or a compiler."""
    from .build_linux import verify_shared_bootstrap
    verify_shared_bootstrap(REPO, require_launcher=False)
    source = _linuxkit()
    output = Path(output) if output is not None else BUILDS / 'Applications/CinterForgeServer/Dependencies/LinuxKit/mac/arm64'
    for path in (output, *output.parents):
        if path.is_symlink():
            raise RuntimeError('Linked LinuxKit guest path: ' + str(path))
    if not output.is_dir():
        raise RuntimeError('Missing LinuxKit guest closure: ' + str(output))
    for path in sorted(output.rglob('*')):
        if any(n == '.DS_Store' or n.startswith('._') or n == '__MACOSX'
               for n in path.relative_to(output).parts):
            continue
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise RuntimeError('Unsafe LinuxKit guest member: ' + str(path))
    for name in ('cinter-bds-kernel', 'cinter-bds-initrd.img',
                 'cinter-bds-cmdline', 'built-source-fingerprint.txt'):
        original, prepared = source / name, output / name
        if (not prepared.is_file() or prepared.is_symlink() or
                hashlib.sha256(original.read_bytes()).digest() !=
                hashlib.sha256(prepared.read_bytes()).digest()):
            raise RuntimeError(f'Setup-produced LinuxKit input missing or stale: {prepared}; run ./Cinter setup all')
    if platform.system() == 'Darwin':
        from .launcher_signing import has_virtualization_entitlement
        target = output / 'CinterBDSVM'
        fingerprint = output / 'vm-launcher-source-fingerprint.txt'
        expected = hashlib.sha256((HERE / 'CinterBDSVM.swift').read_bytes() +
                                  (HERE / 'CinterBDSVM.entitlements').read_bytes()).hexdigest() + '\n'
        if (not target.is_file() or target.is_symlink() or
                not fingerprint.is_file() or fingerprint.read_text() != expected or
                not has_virtualization_entitlement(target)):
            raise RuntimeError('Signed VM launcher missing/stale; run ./Cinter setup all')
        from .guest_inputs import _require_elf
        runtime = output / 'GuestRuntime'
        loader = runtime / 'glibc-x86_64/ld-linux-x86-64.so.2'
        probe = runtime / 'cinter-nethernet-probe'
        for file, machine in ((loader, 62), (probe, 183)):
            if not file.is_file() or file.is_symlink():
                raise RuntimeError(f'Setup-produced Bedrock guest dependency missing: {file}')
            _require_elf(file, machine)
        from .bedrock_launcher import LAN_RELAY_C
        runner = output / 'run-mac-bds.sh'
        relay = output / 'CinterBDSNetRelay'
        receipt = output / 'relay-source-sha256.json'
        try:
            saved = json.loads(receipt.read_text())
        except (OSError, ValueError):
            saved = {}
        if (not runner.is_file() or runner.is_symlink() or
                'CINTER_BDS_PROPERTY_PORTS_V1' not in runner.read_text() or
                not relay.is_file() or relay.is_symlink() or
                saved.get('source_sha256') != hashlib.sha256(LAN_RELAY_C.encode('utf-8')).hexdigest() or
                saved.get('binary_sha256') != hashlib.sha256(relay.read_bytes()).hexdigest()):
            raise RuntimeError('Guest LAN relay launcher missing/stale; run ./Cinter setup all')
    return output




def setup_hosting():
    """Setup-only production of the Server-owned Mac hosting closure."""
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        return
    try:
        return verify_guest()
    except (OSError, RuntimeError, ValueError):
        pass
    # The shared native toolchain is under Builds/Toolchains, not Terminal.
    # Kernel compilation may require the existing managed LinuxKit CLI.
    tools = application_root() / 'Toolchains/mac'
    old = os.environ.copy()
    try:
        os.environ['PATH'] = os.pathsep.join([str(tools/'linuxkit/bin'), str(tools/'env/bin'), old.get('PATH','')])
        docker, environment = managed_setup_docker()
        os.environ.pop('DOCKER_CONTEXT', None)
        os.environ.update(environment)
        setup_kernel()
        prepare_guest()
        return verify_guest()
    finally:
        os.environ.clear()
        os.environ.update(old)
