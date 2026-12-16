#!/usr/bin/env python3
# CINTERFORGE SOURCE HEADER — host/linux/guest_inputs.py
# PURPOSE: Implements the Linux guest inputs owner for guest VM tooling, Bedrock runtime and cross-platform launcher integration.
# OWNERSHIP: This authored source is part of one canonical Terminal runtime.
# STARTUP: Called or loaded by the existing lifecycle/entry point; no
#          hidden dependency provisioning or alternate VM is allowed.
# SHUTDOWN: Release only resources explicitly owned by this component.
# CALLERS: Preserve existing APIs, filenames, CLI flags and data formats.
# KEY CLASSES / METHODS:
#   _run: Run run for this module.
#   _require_elf: Handle require elf through this component's established interfaces.
#   prepare_official_bedrock_archive: Setup-only acquisition of official Bedrock acceptance bytes.
#   provision_guest_runtime: Build the LinuxKit guest loader/probe without downloading Bedrock.
# MAINTENANCE: Keep generated outputs in sibling Builds or the actual
# Steam library; do not change Lagomorph timings, user assets or guest
# readiness without tracing their real callers and failure boundaries.
"""Production LinuxKit input provisioning for Setup, never acceptance tests.

Only Setup calls ``provision_guest_runtime`` and ``prepare_official_bedrock_archive``.
Build, Stage and Test consume these pinned, checksum-verified outputs; no
acceptance code or test package is needed to produce the build inputs.
"""
from __future__ import annotations

import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
PROBE_SOURCE = HERE / 'probes/cinter_nethernet_probe.c'
GLIBC_IMAGE = 'ubuntu:24.04'
PROBE_IMAGE = 'alpine:3.20'


def _run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    print('[CFOS LinuxKit Setup] ' + ' '.join(map(str, command)), flush=True)
    return subprocess.run(command, check=True, **kwargs)


def _require_elf(path: Path, machine: int) -> None:
    with path.open('rb') as stream:
        header = stream.read(20)
    if len(header) < 20 or header[:4] != b'\x7fELF' or header[4] != 2 or header[5] != 1:
        raise RuntimeError(f'Not a 64-bit little-endian ELF executable: {path}')
    actual = struct.unpack_from('<H', header, 18)[0]
    if actual != machine:
        raise RuntimeError(f'Unexpected ELF architecture {actual} (expected {machine}): {path}')


def _library_aliases(root: Path) -> list[Path]:
    """The copied Ubuntu library directory is flat except for real subdirectories."""
    return sorted(p for p in root.rglob('*') if p.is_symlink() and
                  not any(n == '.DS_Store' or n.startswith('._') or n == '__MACOSX'
                          for n in p.relative_to(root).parts))


def _materialize_library_aliases(root: Path, *, docker=None, container=None, docker_env=None) -> None:
    """Resolve library aliases without ever following a link into the Mac host.

    Relative aliases wholly within the guest library tree can be copied from
    cached bytes. Other aliases must be fetched by their original path from the
    Ubuntu container, not interpreted against the host filesystem.
    """
    if not root.is_dir() or any(p.is_symlink() for p in (root, *root.parents)):
        raise RuntimeError(f'Missing or linked guest library directory: {root}')
    aliases = _library_aliases(root)
    if not aliases:
        return
    with tempfile.TemporaryDirectory(prefix='GuestAliases-', dir=root.parent) as scratch:
        pending = []
        for index, alias in enumerate(aliases):
            target = Path(scratch) / str(index)
            # Do not resolve absolute Linux paths against the host; even a
            # relative alias chain may eventually leave the guest root.
            try:
                resolved = alias.resolve(strict=True)
            except (OSError, RuntimeError):
                resolved = None
            if resolved is not None and resolved.is_relative_to(root) and resolved.is_file():
                shutil.copy2(resolved, target)
            elif docker and container:
                source = '/lib/x86_64-linux-gnu/' + alias.relative_to(root).as_posix()
                _run([docker, 'cp', '-L', f'{container}:{source}', str(target)], env=docker_env)
            else:
                raise RuntimeError(f'Guest library alias requires upstream recovery: {alias}')
            if not target.is_file() or target.is_symlink():
                raise RuntimeError(f'Guest library alias is not a regular file: {alias}')
            pending.append((target, alias))
        for target, alias in pending:
            target.replace(alias)
    if _library_aliases(root):
        raise RuntimeError(f'Guest library aliases remain in {root}')
    print(f'[LinuxKit] Materialized {len(aliases)} guest library aliases', flush=True)


def provision_guest_runtime(destination: Path, docker: str, docker_env: dict[str, str]) -> None:
    """Provision regular-file guest infrastructure during Setup only."""
    if any(p.is_symlink() for p in (destination, *destination.parents)):
        raise RuntimeError(f'Linked guest runtime directory: {destination}')
    destination.mkdir(parents=True, exist_ok=True)
    root = destination / 'glibc-x86_64'
    loader = root / 'ld-linux-x86-64.so.2'
    probe = destination / 'cinter-nethernet-probe'
    if root.is_symlink() or probe.is_symlink():
        raise RuntimeError(f'Linked guest runtime root or probe: {destination}')
    # Reuse a healthy probe even when the library cache needs repair.
    if probe.is_file():
        _require_elf(probe, 183)
    else:
        if not PROBE_SOURCE.is_file():
            raise FileNotFoundError('Missing original NetherNet probe source: '+str(PROBE_SOURCE))
        builds = next(p for p in destination.parents if p.name == 'Builds')
        intermediates = builds / 'Applications/CinterForgeServer/Intermediates'
        if any(p.is_symlink() for p in (intermediates, *intermediates.parents)):
            raise RuntimeError(f'Linked guest probe staging directory: {intermediates}')
        intermediates.mkdir(parents=True, exist_ok=True)
        # The managed guest can read the Builds share. Keep its temporary
        # source copy in the existing Server intermediates root, not a second
        # Server product tree, and remove it even if compilation fails.
        with tempfile.TemporaryDirectory(prefix='GuestProbe-',
                                         dir=intermediates) as scratch:
            probe_source = Path(scratch) / PROBE_SOURCE.name
            shutil.copy2(PROBE_SOURCE, probe_source)
            _run([docker, 'run', '--rm', '--platform', 'linux/arm64',
                  '--mount', f'type=bind,src={probe_source.parent.resolve()},dst=/source,readonly',
                  '--mount', f'type=bind,src={destination},dst=/out',
                  PROBE_IMAGE, 'sh', '-ec',
                  'apk add --no-cache build-base >/dev/null && '
                  'cc -O2 -static -o /out/cinter-nethernet-probe /source/cinter_nethernet_probe.c && '
                  'chmod 755 /out/cinter-nethernet-probe'], env=docker_env)
        _require_elf(probe, 183)
    if root.is_dir():
        try:
            _materialize_library_aliases(root)
            if not loader.is_file():
                raise RuntimeError('Missing cached Ubuntu loader')
            _require_elf(loader, 62)
            return
        except (OSError, RuntimeError) as exc:
            print(f'[LinuxKit] Refreshing guest libraries: {exc}', flush=True)
    # Acquire a fresh candidate in the same filesystem. Do not overwrite the
    # previous cache unless the replacement is verified and link-free.
    container = _run([docker, 'create', '--platform', 'linux/amd64', GLIBC_IMAGE,
                      '/bin/true'], capture_output=True, text=True, env=docker_env).stdout.strip()
    if not container:
        raise RuntimeError('Docker failed to acquire Ubuntu x86-64 guest loader')
    try:
        with tempfile.TemporaryDirectory(prefix='GuestLibraries-', dir=destination) as scratch:
            candidate = Path(scratch) / 'glibc-x86_64'
            candidate.mkdir()
            _run([docker, 'cp', '-L', f'{container}:/lib/x86_64-linux-gnu/.', str(candidate)], env=docker_env)
            _materialize_library_aliases(candidate, docker=docker, container=container, docker_env=docker_env)
            new_loader = candidate / loader.name
            if not new_loader.is_file():
                _run([docker, 'cp', '-L', f'{container}:/lib64/ld-linux-x86-64.so.2', str(new_loader)], env=docker_env)
            if not new_loader.is_file() or new_loader.is_symlink():
                raise RuntimeError(f'Ubuntu loader is not a regular file: {new_loader}')
            _require_elf(new_loader, 62)
            new_loader.chmod(new_loader.stat().st_mode | 0o111)
            backup = Path(scratch) / 'Previous'
            if root.exists():
                root.replace(backup)
            try:
                candidate.replace(root)
            except BaseException:
                if backup.exists():
                    backup.replace(root)
                raise
    finally:
        _run([docker, 'rm', '-f', container], stdout=subprocess.DEVNULL, env=docker_env)
    print('[LinuxKit] Standalone guest runtime provisioned (no Bedrock game)', flush=True)
