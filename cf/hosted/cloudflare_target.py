"""Build-time owner of the isolated Workers compatibility candidate.

No native environment, Wrangler invocation, cloud credentials, or deployment.
The staged archive is a candidate for runtime acceptance, not a release.
"""
from __future__ import annotations

from email.parser import BytesParser
from itertools import product
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import zipfile

from cf.io.CinterHTTPS import download
from cf.io.CinterIO import cinterforgeBuildsRootPath
from cf.hosted import cloudflare_runtime

SERVER = Path(__file__).resolve().parents[2]
DATE = cloudflare_runtime.COMPATIBILITY_DATE
PYODIDE = '314.0.6'
ABI_VERSION = '2026_0'
ABI = f'pyemscripten_{ABI_VERSION}_wasm32'
CATALOG_URL = f'https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full/'
# Exact filenames confirmed in the versioned Pyodide index. The catalog must
# supply the actual SHA-256 and dependency records before any wheel is used.
PYODIDE_WHEELS = {
    'bcrypt': f'bcrypt-5.0.0-cp314-cp314-{ABI}.whl',
    'cryptography': f'cryptography-47.0.0-cp314-abi3-{ABI}.whl',
    'cffi': f'cffi-2.0.0-cp314-cp314-{ABI}.whl',
    'pycparser': 'pycparser-3.0-py3-none-any.whl',
}
# Pure-Python artifacts: PyPI release metadata publishes these exact digests.
# The target JWT pin supersedes 2.13.0 because of published security fixes.
PURE_WHEELS = {
    # Pyodide cryptography declares six in its target lock. Use the exact
    # universal upstream wheel rather than guessing the repackaged CDN name.
    'six': ('six-1.17.0-py2.py3-none-any.whl',
            'https://files.pythonhosted.org/packages/b7/ce/149a00dd41f10bc29e5921b496af8b574d8413afcd5e30dfa0ed46c2cc5e/six-1.17.0-py2.py3-none-any.whl',
            '4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274'),
    'pyjwt': ('pyjwt-2.15.1-py3-none-any.whl',
              'https://files.pythonhosted.org/packages/50/ca/44de4e75f8aadc457f0634be3b542815078ded46dca30efb960edeecad6e/pyjwt-2.15.1-py3-none-any.whl',
              '42d59d631f7768a1028a64c7ff581a9bf7519804daf91fc5b6c56e30eec5e193'),
    'workers-runtime-sdk': ('workers_runtime_sdk-1.9.7-py3-none-any.whl',
                            'https://files.pythonhosted.org/packages/67/1e/cdef3dc0bb249e9e7dee433f6ca8796241328f5134c8d0a97056f064590c/workers_runtime_sdk-1.9.7-py3-none-any.whl',
                            '2bda7f2d640aef09cb7c3d2f3c07ad87e649340b313b80b08a06a85b2202bd1e'),
}
SOURCE_FILES = ('cf/__init__.py', 'cf/hosted/accounts.py',
                'cf/hosted/ucreg_core.py', 'cf/hosted/account_api.py',
                'cf/hosted/cloudflare_account.py', 'cf/hosted/cloudflare_probe.py', 'cf/hosted/federation.py',
                'cf/hosted/public_registry.py', 'cf/hosted/commerce.py')
ARCHIVE = 'Compatibility.zip'
RECEIPT = 'Candidate.json'


def _json(value):
    return (json.dumps(value, indent=2, sort_keys=True) + '\n').encode('utf-8')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _name(value):
    return re.sub(r'[-_.]+', '-', value).lower()


def _version(filename):
    return filename.split('-')[1]


def fixture_files():
    """Only authored portable account modules and private fixture configuration."""
    native = {}
    for line in (SERVER / 'requirements.txt').read_text().splitlines():
        name, separator, version = line.partition('==')
        name = name.strip().lower()
        if name in {'bcrypt', 'pyjwt', 'cryptography'}:
            if not separator or not version.strip() or name in native:
                raise RuntimeError(f'Invalid canonical Server crypto requirement: {name}')
            native[name] = version.strip()
    if set(native) != {'bcrypt', 'pyjwt', 'cryptography'}:
        raise RuntimeError('Missing canonical Server crypto requirements')
    # Explicit target overrides, not a second native requirements file.
    pins = [f'{name}=={_version(filename)}' for name, filename in PYODIDE_WHEELS.items()]
    pins += [f'{name}=={_version(entry[0])}' for name, entry in PURE_WHEELS.items()]
    files = {f'src/{relative}': (SERVER / relative).read_bytes() for relative in SOURCE_FILES}
    files['src/main.py'] = (SERVER / 'cf/hosted/cloudflare_worker_probe.py').read_bytes()
    files['pyproject.toml'] = (
        '[project]\nname = "cinterforge-cloudflare-compatibility"\nversion = "0.0.0"\n'
        'requires-python = ">=3.14,<3.15"\ndependencies = ' + json.dumps(pins) + '\n').encode()
    files['wrangler.jsonc'] = _json({
        'name': 'cinterforge-cloudflare-compatibility', 'main': 'src/main.py',
        'compatibility_date': DATE, 'compatibility_flags': ['python_workers'],
        'workers_dev': False, 'preview_urls': False,
        'durable_objects': {'bindings': [{'name': 'COMPATIBILITY', 'class_name': 'CompatibilityObject'},
                                         {'name': 'ACCOUNTS', 'class_name': 'AccountObject'}]},
        'migrations': [{'tag': 'v1', 'new_sqlite_classes': ['CompatibilityObject', 'AccountObject']}],
    })
    return files


def prepare_fixture(project):
    for name, data in fixture_files().items():
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def wheel_plan(catalog):
    """Validate the fixed wheel candidate against the upstream lock, not host tags.

    If the catalog introduces a dependency outside this reviewed candidate,
    stop rather than silently omit a library or invent a replacement wheel.
    """
    info = catalog['info']
    # Pyodide 314 decouples the package lock from the runtime release.
    # Its version and Python fields describe the lock producer, not the
    # runtime. The pinned release requires ABI 2026_0 and wasm32; each
    # exact wheel identity and digest must still match below.
    if info.get('abi_version') != ABI_VERSION or info.get('arch') != 'wasm32':
        raise RuntimeError(
            f'Incompatible Pyodide catalog: expected ABI {ABI_VERSION} / wasm32; '
            f'got ABI {info.get("abi_version")!r} / {info.get("arch")!r} '
            f'(catalog version={info.get("version")!r}, Python={info.get("python")!r})')
    packages = catalog['packages']
    result = {}
    unreviewed = {}
    for name, filename in PYODIDE_WHEELS.items():
        entry = packages.get(name, {})
        if entry.get('file_name') != filename or str(entry.get('version')) != _version(filename):
            raise RuntimeError(f'Pyodide catalog does not match candidate wheel {name}: '
                               f'expected {filename}; got {entry.get("file_name")!r} '
                               f'(version={entry.get("version")!r})')
        if entry.get('install_dir') != 'site':
            raise RuntimeError(f'Unsupported Pyodide installation location: {name}')
        depends = entry.get('depends')
        if not isinstance(depends, list) or any(not isinstance(item, str) for item in depends):
            raise RuntimeError(f'Missing Pyodide dependency metadata: {name}')
        unknown = set(map(_name, depends)) - PYODIDE_WHEELS.keys() - PURE_WHEELS.keys()
        if unknown:
            unreviewed[name] = sorted(unknown)
        result[name] = {'filename': filename, 'url': CATALOG_URL + filename,
                        'sha256': entry.get('sha256')}
    if unreviewed:
        details = "; ".join(f"{name}: {dependencies}" for name, dependencies in sorted(unreviewed.items()))
        raise RuntimeError(f'Unreviewed Pyodide dependencies: {details}')
    for name, (filename, url, sha) in PURE_WHEELS.items():
        result[name] = {'filename': filename, 'url': url, 'sha256': sha}
    for name, entry in result.items():
        if not re.fullmatch('[0-9a-f]{64}', str(entry['sha256'])):
            raise RuntimeError(f'Missing upstream SHA-256 for {name}')
    return result


def _path(name):
    path = PurePosixPath(name)
    if (not name or not path.parts or path.is_absolute() or '\\' in name or ':' in name
            or any(part.startswith('.') for part in path.parts)
            or path.as_posix() != name.rstrip('/')):
        raise RuntimeError(f'Unsafe or hidden candidate path: {name}')
    return path


def _members(archive):
    seen = set()
    for entry in archive.infolist():
        path = _path(entry.filename)
        key = path.as_posix().casefold()
        if key in seen or stat.S_ISLNK(entry.external_attr >> 16):
            raise RuntimeError(f'Duplicate or linked candidate path: {entry.filename}')
        seen.add(key)
        if not entry.is_dir():
            yield path, archive.read(entry)


def wheel_modules(name, filename, wheel):
    """Vendor verified packages without installing or executing them on the host."""
    files = {}
    keys = set()
    sdk = name == 'workers-runtime-sdk'
    with zipfile.ZipFile(wheel) as archive:
        if sdk:
            # Trust the official SDK as a complete release artifact, not an
            # inventory of internal filenames or implementation details.
            expected, _, digest = PURE_WHEELS[name]
            stream = archive.fp
            position = stream.tell()
            try:
                stream.seek(0)
                if filename != expected or _sha(stream.read()) != digest:
                    raise RuntimeError('Workers SDK requires the pinned wheel SHA-256 and filename')
            finally:
                stream.seek(position)
        for path, data in _members(archive):
            # Standard purelib/platlib relocation; other installation schemes
            # are not meaningful in the Workers site-packages directory.
            if path.parts[0].endswith('.data'):
                if len(path.parts) < 3 or path.parts[1] not in ('purelib', 'platlib'):
                    raise RuntimeError(f'Unsupported wheel installation scheme: {path}')
                path = PurePosixPath(*path.parts[2:])
            if not sdk:
                if path.suffix in ('.dll', '.pyd', '.dylib') or (
                        (re.search(r'\.so(?:\.\d+)*$', path.name) or path.suffix == '.wasm')
                        and not data.startswith(b'\x00asm')):
                    raise RuntimeError(f'Non-WASM native module: {path}')
                if path.suffix in ('.pth', '.pyc'):
                    raise RuntimeError(f'Unsupported executable wheel metadata: {path}')
            key = path.as_posix()
            if key.casefold() in keys:
                raise RuntimeError(f'Wheel path collision: {path}')
            keys.add(key.casefold())
            files[key] = data
    if sdk:
        # Preserve every SDK payload byte, including startup hooks and
        # release metadata. Only the Worker runtime loads the SDK.
        return {f'python_modules/{key}': data for key, data in files.items()}
    metadata = [value for key, value in files.items() if key.endswith('.dist-info/METADATA')]
    tags = [value for key, value in files.items() if key.endswith('.dist-info/WHEEL')]
    if len(metadata) != 1 or len(tags) != 1:
        raise RuntimeError(f'Missing or ambiguous wheel metadata: {filename}')
    info = BytesParser().parsebytes(metadata[0])
    wheel_info = BytesParser().parsebytes(tags[0])
    # Wheel filenames may compress multiple tags (e.g. py2.py3-none-any).
    # WHEEL metadata lists the expanded tags individually. Check the exact
    # expanded set rather than comparing a compressed filename as one tag.
    expected_tags = {'-'.join(tag) for tag in product(
        *(part.split('.') for part in filename[:-4].split('-')[-3:]))}
    if (_name(info.get('Name', '')) != name or info.get('Version') != _version(filename)
            or expected_tags != set(wheel_info.get_all('Tag', []))):
        raise RuntimeError(f'Wheel identity/tag mismatch: {filename}')
    # The catalog supplies Pyodide dependency records; pure wheel metadata
    # must not introduce unexpected mandatory dependencies. Do not resolve
    # arbitrary marker expressions here or claim a general package installer.
    if name in PURE_WHEELS:
        allowed = {
            'pyjwt': {'typing_extensions>=4.0;python_version<"3.11"',
                      'cryptography>=3.4.0;extra=="crypto"'},
            'six': set(),
        }[name]
        for requirement in info.get_all('Requires-Dist', []):
            normalized = re.sub(r'\s+', '', requirement).replace("'", '"')
            if normalized not in allowed:
                raise RuntimeError(f'Unreviewed requirement in {filename}: {requirement}')
    return {f'python_modules/{key}': data for key, data in files.items()}


class Target:
    def __init__(self, builds):
        self.builds = builds
        self.cache = builds / 'Tools/Cloudflare' / f'Pyodide-{PYODIDE}'
        self.work = builds / 'Intermediates/WebApps/CloudflareCompatibility'
        self.catalog = self.cache / 'pyodide-lock.json'
        self.built = self.work / 'Built' / ARCHIVE
        self.staged = self.work / 'Staged' / ARCHIVE

    def plan(self):
        if not self.catalog.is_file():
            raise RuntimeError('Missing Pyodide catalog; run ./Cinter setup cloudflare')
        try:
            return wheel_plan(json.loads(self.catalog.read_bytes()))
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f'Invalid Pyodide catalog: {self.catalog}') from exc

    def setup(self):
        print(f'[Cloudflare] Wheel cache: {self.cache}', flush=True)
        if not self.catalog.is_file():
            print(f'[Cloudflare] ACQUIRE {CATALOG_URL}{self.catalog.name}', flush=True)
            # Validate before publishing the cached catalog. A failed download
            # or incompatible catalog must not become a reusable input.
            self.cache.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='Catalog-', dir=self.cache) as scratch:
                pending = Path(scratch) / self.catalog.name
                download(CATALOG_URL + self.catalog.name, pending, timeout=45)
                catalog = json.loads(pending.read_bytes())
                wheel_plan(catalog)
                info = catalog['info']
                print(f'[Cloudflare] Catalog ABI {info["abi_version"]} / {info["arch"]}; '
                      f'lock producer version={info.get("version")!r}, Python={info.get("python")!r}; '
                      f'pinned runtime={PYODIDE}', flush=True)
                pending.replace(self.catalog)
        for name, entry in sorted(self.plan().items()):
            path = self.cache / entry['filename']
            if path.is_file() and _sha(path.read_bytes()) == entry['sha256']:
                print(f'[Cloudflare] REUSE {path.name}', flush=True)
                continue
            print(f'[Cloudflare] ACQUIRE {entry["url"]}', flush=True)
            with tempfile.TemporaryDirectory(prefix='Wheel-', dir=self.cache) as scratch:
                pending = Path(scratch) / path.name
                download(entry['url'], pending, timeout=120)
                if _sha(pending.read_bytes()) != entry['sha256']:
                    raise RuntimeError(f'Upstream wheel SHA-256 mismatch: {path.name}')
                wheel_modules(name, path.name, pending)
                pending.replace(path)
        print('[Cloudflare] Verified candidate wheel inputs (not runtime acceptance)', flush=True)
        cloudflare_runtime.Runtime(self.builds).setup()

    def candidate_files(self):
        files = fixture_files()
        plan = self.plan()
        keys = {name.casefold() for name in files}
        for name, entry in sorted(plan.items()):
            wheel = self.cache / entry['filename']
            if not wheel.is_file() or _sha(wheel.read_bytes()) != entry['sha256']:
                raise RuntimeError(f'Missing or stale {wheel.name}; run ./Cinter setup cloudflare')
            modules = wheel_modules(name, wheel.name, wheel)
            new_keys = {key.casefold() for key in modules}
            if keys & new_keys:
                raise RuntimeError(f'Vendored module collision: {name}')
            keys.update(new_keys)
            files.update(modules)
        files[RECEIPT] = _json({
            'schema': 'cinterforge.cloudflare.compatibility-candidate.v1',
            'compatibility_date': DATE, 'pyodide_catalog_sha256': _sha(self.catalog.read_bytes()),
            'wheels': plan, 'files': {name: _sha(data) for name, data in sorted(files.items())},
            'runtime_accepted': False, 'deployment_authorized': False,
        })
        return files

    def verify(self, path):
        if not path.is_file():
            raise RuntimeError(f'Missing candidate archive: {path}; run the preceding lifecycle verb')
        # Stage checks the entire prepared candidate against the authored
        # closure and exact cached wheels; it does not rebuild or download.
        with zipfile.ZipFile(path) as archive:
            if any(entry.is_dir() for entry in archive.infolist()):
                raise RuntimeError(f'Unexpected directory entry in candidate: {path}')
            actual = {name.as_posix(): data for name, data in _members(archive)}
        if actual != self.candidate_files():
            raise RuntimeError(f'Stale or corrupt candidate: {path}; run ./Cinter build cloudflare')
        return actual

    def build(self):
        files = self.candidate_files()
        self.built.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='Candidate-', dir=self.built.parent) as scratch:
            pending = Path(scratch) / ARCHIVE
            with zipfile.ZipFile(pending, 'w') as archive:
                for name, data in sorted(files.items()):
                    entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    entry.external_attr = 0o100644 << 16
                    archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
            if self.built.is_file() and _sha(pending.read_bytes()) == _sha(self.built.read_bytes()):
                print(f'[Cloudflare] REUSE {self.built}', flush=True)
            else:
                pending.replace(self.built)
                print(f'[Cloudflare] BUILD {self.built}', flush=True)

    def stage(self):
        self.verify(self.built)
        self.staged.parent.mkdir(parents=True, exist_ok=True)
        if self.staged.is_file() and _sha(self.staged.read_bytes()) == _sha(self.built.read_bytes()):
            print(f'[Cloudflare] REUSE {self.staged}', flush=True)
            return
        with tempfile.TemporaryDirectory(prefix='Stage-', dir=self.staged.parent) as scratch:
            pending = Path(scratch) / ARCHIVE
            shutil.copyfile(self.built, pending)
            self.verify(pending)
            pending.replace(self.staged)
        print(f'[Cloudflare] STAGE {self.staged} (not runtime accepted or deployable)', flush=True)

    def prepare(self):
        # Ordinary local application preparation. Reuse verified owner artifacts.
        try:
            self.verify(self.staged)
            cloudflare_runtime.Runtime(self.builds).verify()
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
            print(f'[UCReg] UPDATE local account artifact: {exc}', flush=True)
        else:
            print(f'[UCReg] REUSE {self.staged}', flush=True)
            return
        self.setup()
        self.build()
        self.stage()

    def test(self):
        files = self.verify(self.staged)
        cloudflare_runtime.run(cloudflare_runtime.Runtime(self.builds), files, self.work)


def main(verb):
    target = Target(cinterforgeBuildsRootPath(SERVER))
    try:
        getattr(target, verb)()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        print(f'[Cloudflare] FAIL: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in ('setup', 'build', 'stage', 'test', 'prepare'):
        raise SystemExit('Use the WebApp ./Cinter lifecycle with target cloudflare')
    raise SystemExit(main(sys.argv[1]))
