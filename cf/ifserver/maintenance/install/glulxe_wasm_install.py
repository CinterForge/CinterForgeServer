"""Setup-only acquisition of the pinned, platform-neutral Glulxe prebuilt.

The npm tarball includes unrelated interpreters with other licenses. Keep it
in Builds as acquisition evidence; never copy it into a distributed runtime.
The runtime adapter and selective, license-audited staging are separate gates.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

VERSION = '0.7.2'
PACKAGE = 'emglken'
REGISTRY = 'https://registry.npmjs.org'
METADATA_URL = f'{REGISTRY}/{PACKAGE}/{VERSION}'
ARCHIVE_NAME = f'{PACKAGE}-{VERSION}.tgz'
ARCHIVE_URL = f'{REGISTRY}/{PACKAGE}/-/{ARCHIVE_NAME}'
ARCHIVE_SHA256 = '672a65fb2c6cb039e8d29d1c2cb64f3f4fe8565b7117e073004e82a8ee249df3'
REQUIRED = ('package/build/glulxe.js', 'package/build/glulxe.wasm',
            'package/build/asyncglk.js', 'package/package.json')


def _mac_download_environment() -> tuple[dict, str]:
    # A relocated Python CA bundle is not the macOS system trust store.
    # Preserve an explicitly configured private CA, but do not force the
    # automatically selected toolchain CA onto the system HTTPS client.
    env = dict(os.environ)
    ca = env.get('SSL_CERT_FILE', '')
    managed = env.pop('CINTERFORGE_MANAGED_CA_FILE', '')
    if ca and ca == managed:
        env.pop('SSL_CERT_FILE', None)
        ca = ''
    ca = env.get('CURL_CA_BUNDLE') or ca
    return env, ca


def _download(url: str, destination: Path) -> None:
    if url not in (METADATA_URL, ARCHIVE_URL):
        raise ValueError('Unexpected Glulxe acquisition URL')
    if sys.platform == 'darwin':
        env, ca = _mac_download_environment()
        command = ['/usr/bin/curl', '--disable', '--fail', '--silent', '--show-error',
                   '--location', '--proto', '=https', '--proto-redir', '=https',
                   '--connect-timeout', '20', '--max-time', '120']
        if ca:
            command += ['--cacert', ca]
        command += ['--output', str(destination), url]
        result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
        if result.returncode:
            raise RuntimeError(f'macOS HTTPS download failed (curl exit {result.returncode}): '
                               f'{result.stderr.strip()}; trust: {ca or "system default"}')
        return
    with urllib.request.urlopen(url, timeout=60) as response, destination.open('wb') as output:
        shutil.copyfileobj(response, output, 1024 * 1024)



def _integrity(metadata: Path) -> str:
    value = json.loads(metadata.read_text(encoding='utf-8'))
    dist = value.get('dist', {})
    if (value.get('name'), value.get('version'), dist.get('tarball')) != (PACKAGE, VERSION, ARCHIVE_URL):
        raise RuntimeError('Glulxe package registry identity mismatch')
    integrity = dist.get('integrity', '')
    if not integrity.startswith('sha512-') or len(base64.b64decode(integrity[7:], validate=True)) != 64:
        raise RuntimeError('Glulxe package has no valid registry SHA-512 integrity')
    return integrity


def _verify(archive: Path, metadata: Path) -> dict:
    expected = _integrity(metadata)
    with archive.open('rb') as stream:
        actual = 'sha512-' + base64.b64encode(hashlib.file_digest(stream, 'sha512').digest()).decode('ascii')
    if actual != expected:
        raise RuntimeError('Glulxe package registry SHA-512 mismatch')
    archive_digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if archive_digest != ARCHIVE_SHA256:
        raise RuntimeError('Glulxe prebuilt differs from the pinned upstream archive')
    files = {}
    # Inspect only required regular files; do not extract or execute the archive.
    with tarfile.open(archive, 'r:gz') as tar:
        for name in REQUIRED:
            members = [m for m in tar.getmembers() if m.name == name]
            if len(members) != 1 or not members[0].isfile() or not members[0].size:
                raise RuntimeError(f'Glulxe package missing unique regular member: {name}')
            with tar.extractfile(members[0]) as stream:
                data = stream.read()
            if name.endswith('.wasm') and not data.startswith(b'\x00asm\x01\x00\x00\x00'):
                raise RuntimeError('Glulxe prebuilt is not a WebAssembly v1 module')
            if name.endswith('/package.json'):
                package = json.loads(data)
                if (package.get('name'), package.get('version')) != (PACKAGE, VERSION):
                    raise RuntimeError('Glulxe archive package identity mismatch')
            files[name] = {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    return {'schema': 'cinterforge.glulxe-acquisition.v1', 'package': PACKAGE,
            'version': VERSION, 'url': ARCHIVE_URL, 'registry_integrity': expected,
            'archive_sha256': archive_digest,
            'members': files, 'redistribution_ready': False, 'runtime_verified': False}


def acquire_glulxe_prebuilt(cache: Path, report=print) -> dict:
    """Download once for macOS, Windows and Linux; verify every reuse.

    Keep the original tarball and registry metadata together for offline reuse.
    A corrupt or incomplete cache is never accepted as a successful Setup.
    """
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    archive, metadata = cache / ARCHIVE_NAME, cache / 'registry.json'
    try:
        receipt = _verify(archive, metadata)
        report(f'[Cinter setup] Glulxe verified cached prebuilt: {archive}')
    except (OSError, ValueError, KeyError, RuntimeError, tarfile.TarError):
        report(f'[Cinter setup] Acquiring Glulxe prebuilt: {ARCHIVE_URL}')
        if sys.platform == 'darwin':
            _, ca = _mac_download_environment()
            report(f'[Cinter setup] Glulxe HTTPS: /usr/bin/curl; trust: {ca or "macOS system default"}; Python: {sys.executable}')
        else:
            report(f'[Cinter setup] Glulxe HTTPS: {sys.executable}; CA: {ssl.get_default_verify_paths().cafile}')
        with tempfile.TemporaryDirectory(prefix='acquire-', dir=cache) as tmp:
            pending = Path(tmp)
            try:
                _download(METADATA_URL, pending / metadata.name)
                _integrity(pending / metadata.name)
                _download(ARCHIVE_URL, pending / archive.name)
                receipt = _verify(pending / archive.name, pending / metadata.name)
            except Exception as exc:
                raise RuntimeError(f'Glulxe prebuilt acquisition failed: {exc}; expected cache: {cache}') from exc
            (pending / archive.name).replace(archive)
            (pending / metadata.name).replace(metadata)
    receipt_path = cache / 'acquisition.json'
    pending_receipt = cache / 'acquisition.tmp'
    pending_receipt.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    pending_receipt.replace(receipt_path)
    report(f'[Cinter setup] Glulxe acquisition verified; engine acceptance pending. Cache: {cache}')
    return receipt


def glulxe_runtime_members(cache: Path) -> dict[str, bytes]:
    """Return only the verified Glulxe VM and its Emglken glue for local tests.

    No other interpreter, npm CLI or dependency is included. Redistribution
    is gated separately on the full embedded dependency notice inventory.
    """
    cache = Path(cache)
    archive = cache / ARCHIVE_NAME
    receipt = _verify(archive, cache / 'registry.json')
    # Pin the actual upstream artifact inspected and exercised on 2026-12-02.
    if receipt['archive_sha256'] != ARCHIVE_SHA256:
        raise RuntimeError('Glulxe prebuilt differs from the pinned upstream archive')
    output = {}
    with tarfile.open(archive, 'r:gz') as tar:
        for name in ('package/build/glulxe.js', 'package/build/glulxe.wasm', 'package/LICENSE'):
            matches = [m for m in tar.getmembers() if m.name == name]
            if len(matches) != 1 or not matches[0].isfile():
                raise RuntimeError(f'Glulxe runtime member missing: {name}')
            data = tar.extractfile(matches[0]).read()
            if name in receipt['members'] and hashlib.sha256(data).hexdigest() != receipt['members'][name]['sha256']:
                raise RuntimeError(f'Glulxe runtime member integrity mismatch: {name}')
            output[Path(name).name] = data
    return output


# Selected local candidate bytes. The rest of the npm tarball must never enter
# RuntimeEnv. The full embedded-license audit is still a separate release gate.
RUNTIME_SHA256 = {
    'glulxe.js': '6d370730f7f745a6e70a17b09f581de5b0c711731aaa0581814afc6a23bc6134',
    'glulxe.wasm': '6544c4c909c965b8d1dee287043f10b70b4e500e9a22e99d549e072333d94920',
    'LICENSE': '7f832914e3a094960455f9a5ef730c7d6141222f1da8649511839bb3e0efd38c',
}


def prepare_local_runtime(cache: Path, report=print) -> Path:
    """Setup materializes just the pinned engine for local Build/Test."""
    cache = Path(cache)
    root = cache.parent.parent / 'Runtime' / VERSION
    members = glulxe_runtime_members(cache)
    if {name: hashlib.sha256(data).hexdigest() for name, data in members.items()} != RUNTIME_SHA256:
        raise RuntimeError('Glulxe local runtime does not match pinned member hashes')
    root.mkdir(parents=True, exist_ok=True)
    for name, data in members.items():
        path = root / name
        if not path.is_file() or path.read_bytes() != data:
            with tempfile.NamedTemporaryFile(prefix='member-', dir=root, delete=False) as pending:
                temp = Path(pending.name)
                pending.write(data)
            try:
                temp.chmod(0o644)
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
    report(f'[Cinter setup] Glulxe local runtime prepared: {root}; not redistribution accepted')
    return root


def runtime_root(builds: Path) -> Path:
    """Use the sealed RuntimeEnv engine in installed consumers, never a cache fallback."""
    packaged = os.environ.get('CINTERFORGE_IF_TOOLCHAIN_ROOT', '').strip()
    if packaged:
        bundle = Path(packaged).expanduser()
        if not bundle.is_absolute():
            raise RuntimeError('Packaged IF toolchain root must be absolute')
        return bundle / 'Tools/Glulxe'
    return Path(builds) / 'InteractiveFiction/Glulxe/Runtime' / VERSION


def verify_local_runtime(root: Path) -> dict[str, Path]:
    """Build consumes existing selected files only; never downloads."""
    root = Path(root)
    paths = {}
    for name, expected in RUNTIME_SHA256.items():
        path = root / name
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError(f'Missing or corrupt Glulxe runtime member {path}; run RuntimeEnv Setup')
        paths[name] = path
    return paths


# Explicit release-owner decision, scoped to the exact selected prebuilt.
# This is an acknowledgement, not a claim of legal clearance.
LICENSE_REVIEW_ENV = 'CINTERFORGE_GLULXE_LICENSE_REVIEW'
LICENSE_REVIEW_TOKEN = 'emglken-0.7.2-672a65fb2c6cb039'

def _review_path() -> Path:
    # Maintainer-local state, outside the repository, caches and distributions.
    from cf.io.CinterIO import cinterforgeServerBuildsRootPath
    return cinterforgeServerBuildsRootPath() / 'Approvals' / 'Glulxe.json'


def _review_record() -> dict:
    return {'schema': 'cinterforge.glulxe-redistribution-review.v1',
            'decision': 'approved', 'token': LICENSE_REVIEW_TOKEN,
            'package': PACKAGE, 'version': VERSION,
            'archive_sha256': ARCHIVE_SHA256, 'runtime_sha256': RUNTIME_SHA256}


def _has_review(path: Path) -> bool:
    try:
        return (not path.is_symlink() and path.is_file() and
                json.loads(path.read_text(encoding='utf-8')) == _review_record())
    except (OSError, ValueError):
        return False


def _save_review(path: Path) -> None:
    # Atomic replacement; NamedTemporaryFile restricts POSIX permissions to
    # the owner. A failed save must not be treated as durable approval.
    pending = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                                         prefix='.glulxe-review-', dir=path.parent,
                                         delete=False) as stream:
            pending = Path(stream.name)
            json.dump(_review_record(), stream, indent=2, sort_keys=True)
            stream.write('\n')
        pending.replace(path)
        if not _has_review(path):
            raise OSError('saved acknowledgement could not be verified')
    except OSError as exc:
        raise RuntimeError(f'Cannot save Glulxe release-owner review: {path}: {exc}') from exc
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def require_redistribution_review(*, prompt=False, report=print):
    import os, sys
    # An explicitly supplied token remains supported for CI. It authorizes
    # this invocation, without implicitly changing the local approval state.
    if os.environ.get(LICENSE_REVIEW_ENV) == LICENSE_REVIEW_TOKEN:
        return
    path = _review_path()
    if _has_review(path):
        report(f'[Cinter publish] Reusing saved release-owner Glulxe review: {path}')
        return
    message = ("Glulxe: Emglken 0.7.2 selected Glulxe JS/WASM only. Upstream lists "
               "Glulxe, Emglken and RemGlk-rs as MIT; the entire npm archive also "
               "contains GPL interpreters, which are excluded. Embedded dependency "
               "notice inventory is not independently certified. Review the upstream "
               "licenses and ensure all required notices/source obligations are met "
               "before distribution: https://github.com/curiousdannii/emglken .")
    report(message)
    if prompt and sys.stdin.isatty():
        try:
            answer = input('Have you reviewed and approved redistribution of this pinned runtime? [y/N] ')
        except EOFError:
            answer = ''
        if answer.strip().lower() in ('y', 'yes'):
            _save_review(path)
            report(f'[Cinter publish] Release-owner Glulxe review saved: {path}')
            return
    raise RuntimeError(f'Publish requires explicit release-owner Glulxe review. After review, run with {LICENSE_REVIEW_ENV}={LICENSE_REVIEW_TOKEN} or answer the interactive preflight once. Saved approval: {path}. Local Setup/Build/Stage/Test need no approval.')
