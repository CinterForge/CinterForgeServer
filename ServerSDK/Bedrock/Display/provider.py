"""Setup-only acquisition of the pinned prebuilt Bedrock display providers."""
from __future__ import annotations
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ENDSTONE = '0.11.17.dev128'
ENDSTONE_RUN = 46714598618
ENDSTONE_COMMIT = '9f42a73'
ENDSTONE_OBJECT_PREFIX = 'CinterForgeCraftMaster/Endstone'
ENDSTONE_LOCAL_DIRECTORY = 'Applications/CinterForgeCraftMaster/Endstone'
ENDSTONE_BASE = 'https://cinterforge.ucreg.io/' + ENDSTONE_OBJECT_PREFIX + '/'
ENDWEAVE = '0.7.0'
# Official PyPI CPython 3.11 wheel hashes, published 2026-12-08.
ENDWEAVE_PINS = {
    'linux': ('endstone_endweave-0.7.0-cp311-cp311-manylinux_2_28_x86_64.whl', '353baa924abfd30e9ff49a6a0bac5b188bb088f210c0ef6a0c04603e41ec1f3d'),
    'win': ('endstone_endweave-0.7.0-cp311-cp311-win_amd64.whl', '7fe1c725789a99684da28c587e714db2684f3884a72e7f426fe48989fe0fea19'),
}
MEDIAPLAYER = '2.3.1'
BASE = f'https://github.com/ReallocAll/endstone-mediaplayer/releases/download/v{MEDIAPLAYER}/'
# PINS[target][1] is the upstream SHA-256 digest of the raw wheel artifact.
PINS = {
    'linux': ('manylinux_2_31_x86_64', 'bf59b73add09ba0f4d655324b4bbe037d709dec7c6dd5162a4167ce77c38f8e8',
              'endstone_mediaplayer-linux-x64.tar.gz', 'cee92d3a1d011f42c1f602cdb5a46d2dc55529c17215acb4d18db68bb2cac9ef', 'endstone_mediaplayer.so'),
    'win': ('win_amd64', '0d0951f1cc6b5546d7fa59209eaaa7494b1d3a3fc9b00158df6298a91a0cf065',
            'endstone_mediaplayer-windows-x64.zip', 'ba7f88bdef01215077e9bbb67c8e52c481c4e6b9ef6282af5518cd9cedae4f1d', 'endstone_mediaplayer.dll'),
}
SDK = ('endstone_mediaplayer-sdk.zip', 'e17b2d6e513a67b20d26ccf3a8ac79123ce409ae24156f26000dbdf596ef2ebc')


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def download(root, filename, sha, *, base=BASE, url=None):
    path = root / filename
    if path.is_file() and digest(path) == sha:
        return path
    tmp = path.with_suffix(path.suffix + '.partial')
    source_url = url if url is not None else base + filename
    print('[BEDROCK DISPLAY] Downloading', source_url, flush=True)
    try:
        with urllib.request.urlopen(urllib.request.Request(source_url, headers={'User-Agent':'CinterForgeServer'}), timeout=120) as src, tmp.open('wb') as out:
            shutil.copyfileobj(src, out)
        if digest(tmp) != sha:
            raise RuntimeError('Bedrock display release SHA-256 mismatch: ' + filename)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def extract_member(archive, name, output):
    if archive.suffix == '.zip':
        with zipfile.ZipFile(archive) as z:
            members = [n for n in z.namelist() if Path(n).name == name and not n.endswith('/')]
            if len(members) != 1:
                raise RuntimeError(f'Expected exactly one {name} in {archive}')
            with z.open(members[0]) as src, output.open('wb') as dst:
                shutil.copyfileobj(src, dst)
    else:
        with tarfile.open(archive) as t:
            members = [m for m in t.getmembers() if m.isfile() and Path(m.name).name == name]
            if len(members) != 1:
                raise RuntimeError(f'Expected exactly one {name} in {archive}')
            with t.extractfile(members[0]) as src, output.open('wb') as dst:
                shutil.copyfileobj(src, dst)


def endstone_inputs(builds: Path, *, pull: bool = False):
    """The two raw pinned wheels in the shared producer/consumer directory."""
    root = builds / ENDSTONE_LOCAL_DIRECTORY
    if pull:
        root.mkdir(parents=True, exist_ok=True)
    inputs = []
    for platform, sha, *_ in PINS.values():
        name = f'endstone-{ENDSTONE}-cp311-cp311-{platform}.whl'
        path = root / name
        if not path.exists() and pull:
            download(root, name, sha, base=ENDSTONE_BASE)
        if not path.is_file() or path.is_symlink():
            raise RuntimeError('Missing pinned Endstone wheel: ' + str(path))
        if digest(path) != sha:
            raise RuntimeError('Pinned Endstone wheel SHA-256 mismatch: ' + str(path))
        inputs.append((path, sha))
    return inputs


def acquire_endstone(root: Path, target: str, destination: Path) -> str:
    """Copy the exact wheel from the shared Setup acquisition directory."""
    platform, wheel_sha, *_ = PINS[target]
    filename = f'endstone-{ENDSTONE}-cp311-cp311-{platform}.whl'
    wheel = root / filename
    if not wheel.is_file() or wheel.is_symlink() or digest(wheel) != wheel_sha:
        raise RuntimeError('Missing or invalid pinned Endstone wheel: ' + str(wheel))
    shutil.copyfile(wheel, destination / filename)
    return wheel_sha


def provision(builds: Path, runtimes: dict[str, Path]):
    import runpy
    access = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'CinterForgeBedrockAccess.py'))
    ignored = access['display_generated_member']
    root = builds / 'Applications/CinterForgeServer/Dependencies/BedrockDisplay'
    downloads = builds / 'Intermediates/CinterForgeServer/BedrockDisplayDownloads'
    downloads.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    sdk = download(downloads, *SDK)
    for target in sorted(set(runtimes) & set(PINS)):
        platform, archive_sha, native, native_sha, plugin = PINS[target]
        receipt = {'schema':'cinterforge.terminal.bedrock-display.v1', 'endstone':ENDSTONE,
                   'mediaplayer':MEDIAPLAYER, 'endweave':ENDWEAVE, 'endweave_wheel_sha256':ENDWEAVE_PINS[target][1],
                   'target':target, 'endstone_artifact_sha256':archive_sha,
                   'provider_sha256':native_sha, 'sdk_sha256':SDK[1]}
        destination = root / target
        saved = destination / 'receipt.json'
        if saved.is_file():
            old = json.loads(saved.read_text())
            if (all(old.get(k) == v for k,v in receipt.items()) and
                    old.get('wheel_sha256') and old.get('wheels', {}).get(
                        f'endstone-{ENDSTONE}-cp311-cp311-{platform}.whl') == old['wheel_sha256']):
                try:
                    access['_display_provider_members'](destination, old, target)
                except (RuntimeError, OSError, ValueError):
                    pass
                else:
                    files = {name: sha for name, sha in old['files'].items() if not ignored(name)}
                    if files != old['files']:
                        old['files'] = files
                        saved.write_text(json.dumps(old, indent=2)+'\n')
                    print('[BEDROCK DISPLAY] Verified', target, flush=True)
                    continue
        with tempfile.TemporaryDirectory(prefix='Display-', dir=root) as temp:
            stage = Path(temp) / 'runtime'; stage.mkdir()
            wheels = Path(temp) / 'wheels'; wheels.mkdir()
            flags = ['--only-binary=:all:', '--implementation','cp','--python-version','3.11','--abi','cp311','--platform',platform]
            if target == 'linux':
                for p in ('manylinux_2_28_x86_64','manylinux_2_27_x86_64','manylinux_2_24_x86_64','manylinux_2_17_x86_64','manylinux2014_x86_64','manylinux2010_x86_64','manylinux1_x86_64'):
                    flags += ['--platform',p]
            wheel_sha = acquire_endstone(builds / ENDSTONE_LOCAL_DIRECTORY, target, wheels)
            endstone_wheel = wheels / f'endstone-{ENDSTONE}-cp311-cp311-{platform}.whl'
            receipt['wheel_sha256'] = wheel_sha
            requirements = [str(endstone_wheel), f'endstone-endweave=={ENDWEAVE}', 'Pillow==11.3.0', 'colorama==0.4.6']
            subprocess.run([sys.executable,'-m','pip','--no-input','download',*flags,'--dest',str(wheels),*requirements],check=True)
            provider_wheels = list(wheels.glob(f'endstone-{ENDSTONE}-cp311-*.whl'))
            if len(provider_wheels)!=1 or digest(provider_wheels[0])!=wheel_sha:
                raise RuntimeError('Pinned Endstone wheel SHA-256 mismatch for '+target)
            endweave_name, endweave_sha = ENDWEAVE_PINS[target]
            endweave_wheel = wheels / endweave_name
            if not endweave_wheel.is_file() or digest(endweave_wheel) != endweave_sha:
                raise RuntimeError('Pinned Endweave wheel SHA-256 mismatch for '+target)
            sdk_wheel = wheels / 'endstone_mediaplayer-0.1.0-py3-none-any.whl'
            extract_member(sdk,sdk_wheel.name,sdk_wheel)
            subprocess.run([sys.executable,'-m','pip','--no-input','install',*flags,'--no-index','--no-deps','--no-compile','--target',str(stage/'site'),*[str(p) for p in sorted(wheels.glob('*.whl'))]],check=True)
            # Extract directly from the pinned upstream archive with the shared safe alias flattener.
            portable = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'Common/Hosting/portable_python.py'))
            portable['_extract_portable'](runtimes[target], stage/'python')
            if any(p.is_symlink() for p in (stage/'python').rglob('*')):
                raise RuntimeError('Linked provider Python after extraction')
            native_archive=download(downloads,native,native_sha)
            extract_member(native_archive,plugin,stage/plugin)
            notices=stage/'upstream'; notices.mkdir()
            for name in ('LICENSE','LICENSE.txt','COPYING','README.md'):
                try: extract_member(native_archive,name,notices/name)
                except RuntimeError: pass
            (notices/'Sources.txt').write_text('Endstone '+ENDSTONE+'\nhttps://github.com/EndstoneMC/endstone/actions/runs/'+str(ENDSTONE_RUN)+'\nhttps://github.com/EndstoneMC/endstone/commit/'+ENDSTONE_COMMIT+'\nEndweave '+ENDWEAVE+'\nhttps://github.com/EndstoneMC/endweave/tree/v'+ENDWEAVE+'\nMediaPlayer '+MEDIAPLAYER+'\nhttps://github.com/ReallocAll/endstone-mediaplayer/tree/v'+MEDIAPLAYER+'\n',encoding='utf-8')
            # Include upstream notices alongside the binary where provided by release.
            receipt['files'] = {p.relative_to(stage).as_posix():digest(p) for p in sorted(stage.rglob('*')) if p.is_file() and not ignored(p.relative_to(stage).as_posix())}
            receipt['wheels'] = {p.name:digest(p) for p in sorted(wheels.glob('*.whl'))}
            access['_display_provider_members'](stage, receipt, target)
            (stage/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
            if destination.exists(): shutil.rmtree(destination)
            stage.rename(destination)
        print('[BEDROCK DISPLAY] Provisioned prebuilt Endstone, Endweave and MediaPlayer:',target,flush=True)


def setup(builds, platform):
    """Acquire hosting inputs in Server Setup, without Terminal or guest execution."""
    endstone_inputs(builds, pull=True)
    import runpy
    portable = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'Common/Hosting/portable_python.py'))
    target = 'win' if platform == 'win' else 'linux'
    provision(builds, {target: portable['acquire_archive'](builds, target, 'x64')})
