"""Build and Stage the generic ServerSDK source distribution."""
import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

# The CLI also runs this file directly; resolve the owning SDK source.
if str(Path(__file__).resolve().parents[3]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from ServerSDK.Common.Hosting.filesystem import remove_generated_tree

REPO = Path(__file__).resolve().parents[3]
SCHEMA = 'cinterforge.server-sdk.v1'
REQUIRED_MEMBERS = ('__init__.py', 'Java/ChatAgent.java', 'Java/Events.py')


def require_members(files, location):
    missing = [name for name in REQUIRED_MEMBERS if name not in files]
    if missing:
        raise ValueError('Incomplete ServerSDK at '+str(location)+': missing '+', '.join(missing))
    events = ast.parse(files['Java/Events.py'], filename=str(location)+'/Java/Events.py')
    if not any(isinstance(node, ast.FunctionDef) and node.name == 'native_chat_event' for node in events.body):
        raise ValueError('Incompatible ServerSDK at '+str(location)+': Java/Events.py lacks native_chat_event; use current source')


def members(root):
    if not root.is_dir() or any(p.is_symlink() for p in (root, *root.parents)):
        raise ValueError('Missing or linked ServerSDK source: '+str(root))
    result = {}
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root)
        if any(p.startswith('.') or p in ('__MACOSX', '__pycache__', 'Icon\r') for p in rel.parts) or path.suffix == '.pyc':
            continue
        if path.is_symlink():
            raise ValueError('Linked ServerSDK member: '+str(path))
        if path.is_file():
            result[rel.as_posix()] = path.read_bytes()
    return result


def promote(target, files):
    if any(p.is_symlink() for p in (target, *target.parents)):
        raise ValueError('Linked ServerSDK output')
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and members(target) == files:
        return
    scratch = Path(tempfile.mkdtemp(prefix='ServerSDK-', dir=target.parent))
    pending = scratch / 'ServerSDK'
    backup = scratch / 'Previous'
    preserve = False
    try:
        pending.mkdir()
        for name, data in files.items():
            out = pending / name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
        if target.exists():
            os.replace(target, backup)
        try:
            os.replace(pending, target)
        except BaseException:
            if backup.exists():
                try:
                    os.replace(backup, target)
                except BaseException:
                    preserve = True
                    raise RuntimeError('ServerSDK rollback failed; previous output retained at ' + str(backup))
            raise
    finally:
        if not preserve:
            remove_generated_tree(scratch)


def verified_stage(root):
    """Read the sealed SDK and reject missing, altered or stale Stage members."""
    root = Path(root)
    files = members(root/'Stage/ServerSDK')
    require_members(files, root/'Stage/ServerSDK')
    expected = {'schema': SCHEMA, 'files': {n: hashlib.sha256(b).hexdigest()
                for n,b in files.items() if n != 'Manifest.json'}}
    if 'Manifest.json' not in files or json.loads(files['Manifest.json']) != expected:
        raise ValueError('ServerSDK Stage manifest mismatch; run normal Stage')
    if files != members(root/'Build/ServerSDK'):
        raise ValueError('ServerSDK Stage differs from Build; run normal Stage')
    return files


def publication_archive(root, destination):
    """Package only the verified Stage; deterministic, platform-neutral ZIP."""
    files = verified_stage(root)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='ServerSDK-', dir=destination.parent) as scratch:
        candidate = Path(scratch)/destination.name
        with zipfile.ZipFile(candidate, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in sorted(files.items()):
                info = zipfile.ZipInfo('ServerSDK/'+name)
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(candidate) as archive:
            if {name: archive.read('ServerSDK/'+name) for name in files} != files or len(archive.namelist()) != len(files):
                raise ValueError('ServerSDK publication archive mismatch')
        os.replace(candidate, destination)
    return destination


def main(phase, *, root=None):
    if root is None:
        # Use the same workspace resolver as the full Server lifecycle.
        from cf.io.CinterIO import cinterforgeServerBuildsRootPath
        root = cinterforgeServerBuildsRootPath(REPO)/'ServerSDK'
    root = Path(root)
    artifact = root/'Build/ServerSDK'
    if phase == 'build':
        files = members(REPO/'ServerSDK')
        require_members(files, REPO/'ServerSDK')
        if 'Manifest.json' in files:
            raise ValueError('Invalid ServerSDK source')
        manifest = {'schema': SCHEMA, 'files': {n: hashlib.sha256(b).hexdigest() for n,b in files.items()}}
        files['Manifest.json'] = (json.dumps(manifest, indent=2, sort_keys=True)+'\n').encode()
        promote(artifact, files)
        print(artifact)
    elif phase == 'stage':
        files = members(artifact)
        require_members(files, artifact)
        manifest = json.loads(files['Manifest.json'])
        if manifest != {'schema': SCHEMA, 'files': {n: hashlib.sha256(b).hexdigest() for n,b in files.items() if n!='Manifest.json'}}:
            raise ValueError('ServerSDK Build manifest mismatch')
        target = root/'Stage/ServerSDK'
        promote(target, files)
        print(target)
    else:
        raise ValueError('Expected build or stage')


if __name__ == '__main__':
    main(sys.argv[1])
