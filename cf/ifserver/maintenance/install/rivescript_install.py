"""Setup-only acquisition of offline dialogue sources and browser prebuilt."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import tempfile
import urllib.request

VERSION = '2.2.1'
NPM = 'https://registry.npmjs.org/rivescript'
NPM_ARCHIVE = f'{NPM}/-/rivescript-{VERSION}.tgz'
SOURCE_REPO = 'https://github.com/aichaos/rivescript-js'
SCHEMA = 'cinterforge.dialogue.standard.v1'


def _get(url, path):
    request = urllib.request.Request(url, headers={'User-Agent': 'CinterForgeServer-Dialogue'})
    with urllib.request.urlopen(request, timeout=90) as response, path.open('wb') as output:
        shutil.copyfileobj(response, output, 1024*1024)


def _sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _read_member(tar, name):
    matches = [m for m in tar.getmembers() if m.name == name]
    if len(matches) != 1 or not matches[0].isfile() or not matches[0].size:
        raise RuntimeError(f'Dialogue archive missing unique regular file: {name}')
    with tar.extractfile(matches[0]) as stream:
        return stream.read()


def _members(cache, lock):
    metadata = json.loads((cache/'registry.json').read_text('utf-8'))
    dist = metadata.get('dist', {})
    if (metadata.get('name'), metadata.get('version'), dist.get('tarball')) != ('rivescript', VERSION, NPM_ARCHIVE):
        raise RuntimeError('RiveScript registry identity mismatch')
    npm = cache/'rivescript.tgz'
    with npm.open('rb') as stream:
        integrity = 'sha512-' + base64.b64encode(hashlib.file_digest(stream, 'sha512').digest()).decode('ascii')
    if integrity != dist.get('integrity') or integrity != lock['npm_integrity']:
        raise RuntimeError('RiveScript registry integrity mismatch')
    revision = lock['source_commit']
    if not re.fullmatch('[0-9a-f]{40}', revision) or revision != metadata.get('gitHead'):
        raise RuntimeError('RiveScript source revision mismatch')
    with tarfile.open(npm, 'r:gz') as tar:
        package = json.loads(_read_member(tar, 'package/package.json'))
        if (package.get('name'), package.get('version'), package.get('license')) != ('rivescript', VERSION, 'MIT'):
            raise RuntimeError('RiveScript archive package identity/license mismatch')
        license_name = next((n for n in ('package/LICENSE', 'package/LICENSE.md', 'package/LICENSE.txt') if n in tar.getnames()), None)
        if not license_name:
            raise RuntimeError('RiveScript upstream license missing')
        output = {'rivescript.min.js': _read_member(tar, 'package/dist/rivescript.min.js'),
                  'RiveScript-LICENSE': _read_member(tar, license_name)}
    source = cache/'source.tar.gz'
    if _sha(source) != lock['source_sha256']:
        raise RuntimeError('Standard Brain source archive integrity mismatch')
    with tarfile.open(source, 'r:gz') as tar:
        prefix = 'rivescript-js-'+revision
        package = json.loads(_read_member(tar, prefix+'/package.json'))
        if (package.get('name'), package.get('version'), package.get('license')) != ('rivescript', VERSION, 'MIT'):
            raise RuntimeError('Standard Brain source identity/license mismatch')
        license_name = next((prefix+'/'+n for n in ('LICENSE', 'LICENSE.md', 'LICENSE.txt') if prefix+'/'+n in tar.getnames()), None)
        if not license_name:
            raise RuntimeError('Standard Brain upstream license missing')
        output['StandardBrain-LICENSE'] = _read_member(tar, license_name)
        for member in tar.getmembers():
            parts = PurePosixPath(member.name).parts
            if len(parts) != 4 or parts[:3] != (prefix, 'eg', 'brain'):
                continue
            name = parts[3]
            if name.startswith('.') or not name.endswith('.rive'):
                continue
            if not re.fullmatch(r'[A-Za-z0-9_ .-]+', name):
                raise RuntimeError(f'Unsafe Standard Brain filename {name!r}')
            output['StandardBrain/'+name] = _read_member(tar, member.name)
        if not {'StandardBrain/begin.rive','StandardBrain/clients.rive','StandardBrain/admin.rive'} <= output.keys():
            raise RuntimeError('Standard Brain corpus incomplete')
    return output


def acquire_dialogue(root, report=print):
    """Retain the npm verified release and its exact source commit on first Setup.

    Reuse never resolves a moving branch; a corrupt retained download is rejected.
    No downloaded code is run during acquisition.
    """
    root = Path(root)
    cache = root/'Acquisition'/VERSION/'StandardBrain'
    cache.mkdir(parents=True, exist_ok=True)
    lock_path = cache/'lock.json'
    if lock_path.is_file():
        lock = json.loads(lock_path.read_text('utf-8'))
        if lock.get('schema') != SCHEMA or lock.get('version') != VERSION:
            raise RuntimeError('Invalid dialogue acquisition lock')
        output = _members(cache, lock)
        report('[Cinter setup] Reusing verified RiveScript and Standard Brain cache')
    else:
        with tempfile.TemporaryDirectory(prefix='dialogue-', dir=cache) as pending:
            pending = Path(pending)
            report('[Cinter setup] Acquiring RiveScript '+VERSION+' browser prebuilt')
            _get(NPM+'/'+VERSION, pending/'registry.json')
            _get(NPM_ARCHIVE, pending/'rivescript.tgz')
            metadata = json.loads((pending/'registry.json').read_text('utf-8'))
            revision = metadata.get('gitHead','')
            if not re.fullmatch('[0-9a-f]{40}', revision):
                raise RuntimeError('RiveScript release metadata lacks immutable gitHead')
            report('[Cinter setup] Acquiring Standard Brain at '+revision)
            _get(f'https://codeload.github.com/aichaos/rivescript-js/tar.gz/{revision}', pending/'source.tar.gz')
            lock = {'schema': SCHEMA, 'version': VERSION, 'source_commit': revision,
                    'source_sha256': _sha(pending/'source.tar.gz'), 'source': SOURCE_REPO+'/tree/'+revision+'/eg/brain',
                    'npm_integrity': metadata['dist']['integrity']}
            output = _members(pending, lock)
            for name in ('registry.json','rivescript.tgz','source.tar.gz'):
                (pending/name).replace(cache/name)
            (pending/'lock.json').write_text(json.dumps(lock, indent=2)+'\n', encoding='utf-8')
            (pending/'lock.json').replace(lock_path)
    runtime = root/'Runtime'/VERSION/'StandardBrain'
    runtime.mkdir(parents=True, exist_ok=True)
    for name, data in output.items():
        path = runtime/name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_bytes() != data:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                stream.write(data)
                temp = Path(stream.name)
            try:
                temp.chmod(0o644)
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
    receipt = dict(lock, files={n:hashlib.sha256(b).hexdigest() for n,b in sorted(output.items())})
    (runtime/'manifest.json').write_text(json.dumps(receipt, indent=2, sort_keys=True)+'\n', encoding='utf-8')
    report(f'[Cinter setup] RiveScript {VERSION}; Standard Brain {lock["source_commit"]}; {len(output)} files verified')
    return runtime


def verify_runtime(root):
    """Build and runtime consume only receipt-bound local members."""
    root = Path(root)
    receipt = json.loads((root/'manifest.json').read_text('utf-8'))
    if receipt.get('schema') != SCHEMA or receipt.get('version') != VERSION or not re.fullmatch('[0-9a-f]{40}',receipt.get('source_commit','')):
        raise RuntimeError('Invalid dialogue runtime manifest; run Setup')
    result = {}
    for name, expected in receipt['files'].items():
        relative = PurePosixPath(name)
        if relative.is_absolute() or '..' in relative.parts or '\\' in name:
            raise RuntimeError('Invalid dialogue member path')
        path = root/name
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()) or _sha(path) != expected:
            raise RuntimeError(f'Dialogue runtime member missing/corrupt: {name}; run Setup')
        result[name] = path
    if not {'rivescript.min.js','RiveScript-LICENSE','StandardBrain-LICENSE','StandardBrain/begin.rive','StandardBrain/clients.rive','StandardBrain/admin.rive'} <= result.keys() or any(n.startswith('Alice/') for n in result):
        raise RuntimeError('Incomplete dialogue runtime; run Setup')
    return dict(result, **{'manifest.json':root/'manifest.json'})
