"""Terminal transport for the CraftMaster-owned native Identifire engines.

Server owns installed Card/registry resolution and private scan files; the
receipt-verified native CraftMaster CLI owns geometry and recognition. No
browser-supplied filesystem paths are accepted. Developer mode uses the
separately prepared UCReg output; release retains installed Card resolution.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
import threading
import uuid

# Same three authored registry-template identities as the WebApp contracts.
RECOGNIZERS = {'WIZCST': 'UCREG-SCRY', 'POKEMN': 'UCREG-PTCG', 'KONAMI': 'UCREG-YGDB'}
REGISTRY_TEMPLATES = {'WIZCST': 'UCREG-MAGIC', 'POKEMN': 'UCREG-POKEMON', 'KONAMI': 'UCREG-YUGIOH'}
_registry_lock = threading.Lock()


def installed_recognizers(templates: Path, receipt: dict) -> list[str]:
    selected = set(receipt.get('selected_templates', []))
    for entry in receipt.get('entries', []):
        if entry.get('payload_installed') is True:
            selected.update(entry.get('template_dests', []))
    return [plugin for publisher, plugin in RECOGNIZERS.items()
            if (name := REGISTRY_TEMPLATES[publisher] + '.jpg') in selected
            and (templates / name).is_file() and not (templates / name).is_symlink()]


def _native_binary() -> Path:
    configured = os.environ.get('CINTERFORGE_DESKTOP_CRAFTMASTER_PACKAGE')
    if not configured:
        raise RuntimeError('Terminal has not declared a staged CraftMaster package')
    root = Path(configured)
    system = {'Darwin': 'mac', 'Linux': 'linux', 'Windows': 'win'}[platform.system()]
    name = 'CinterForgeCraftMaster.exe' if system == 'win' else 'CinterForgeCraftMaster'
    manifest = root / 'manifest.json'
    binary = root / 'bin' / name
    if any(p.is_symlink() for p in (root, manifest, binary.parent, binary)) or not manifest.is_file() or not binary.is_file():
        raise RuntimeError(f'Missing staged CraftMaster Identifire owner: {root}')
    receipt = json.loads(manifest.read_text(encoding='utf-8'))
    with binary.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if (receipt.get('schema') != 'cinterforge.craftmaster.stage.v1' or receipt.get('platform') != system
            or receipt.get('files', {}).get('bin/' + name) != digest):
        raise RuntimeError(f'Invalid staged CraftMaster binary receipt: {binary}')
    return binary


def _native_call(payload: dict, scratch: Path) -> dict:
    request, response = scratch / 'Request.json', scratch / 'Result.json'
    request.write_text(json.dumps(payload, allow_nan=False), encoding='utf-8')
    binary = _native_binary()
    result = subprocess.run([str(binary), 'identifire', str(request), str(response)],
                            capture_output=True, text=True, errors='replace', timeout=120)
    if result.stdout:
        print(result.stdout, flush=True)
    if result.stderr:
        print(result.stderr, flush=True)
    if result.returncode:
        raise RuntimeError(f'CraftMaster Identifire exit {result.returncode}: {result.stderr.strip()}')
    data = json.loads(response.read_text(encoding='utf-8'))
    if data.get('ok') is not True:
        raise RuntimeError(data.get('error') or 'Invalid CraftMaster Identifire response')
    return data


def developer_registry_archive(publisher: str) -> Path:
    """Use only the independent UCReg owner's staged output in native dev mode."""
    import zipfile
    if not os.environ.get('CINTERFORGE_DESKTOP_APP_ROOT') or os.environ.get('CINTERFORGE_BUILD_MODE') != 'Debug':
        raise PermissionError('Prepared registry archives are available only in native development mode')
    if publisher not in REGISTRY_TEMPLATES:
        raise ValueError('Unknown Identifire publisher')
    from cf.io.CinterFileIO import cinterforgeInstallStorageRootPath
    root = Path(cinterforgeInstallStorageRootPath()).resolve()
    archive = root / 'Registry/Output/zips' / (publisher + '.zip')
    if any(p.is_symlink() for p in (archive, *[p for p in archive.parents if p != root and root in p.parents])) or not archive.is_file():
        raise FileNotFoundError(f'Missing prepared UCReg archive: {archive}; run the independent UCReg setup/build/stage lifecycle')
    with zipfile.ZipFile(archive) as bundle:
        if not any(n in bundle.namelist() for n in ('Cards.csv', publisher + '/Cards.csv', 'Registry/' + publisher + '/Cards.csv')):
            raise ValueError(f'UCReg archive has no Cards.csv for {publisher}: {archive}')
    return archive


def _registry_files(publisher: str, scratch: Path) -> Path:
    from cf.io.CinterFileIO import cinterforgeTemplatesPath
    from cf.io.CinterIO import application_root
    from cf.io.CinterUCI import get_embedded_asset_from_card
    from cf.io.CinterRegistryArchiveStore import prepare_registry_archive
    template = REGISTRY_TEMPLATES.get(publisher)
    if not template:
        raise ValueError('Unknown Identifire publisher')
    root = application_root(os.environ['CINTERFORGE_DESKTOP_USER_DATA_ROOT'])
    if os.environ.get('CINTERFORGE_BUILD_MODE') == 'Debug':
        archive = developer_registry_archive(publisher)
    else:
        templates = Path(cinterforgeTemplatesPath())
        receipt = json.loads((root / 'PlugIns/cinterforge_installed_plugins.json').read_text(encoding='utf-8'))
        if receipt.get('schema') != 'cinterforge.installed_plugins.v2' or RECOGNIZERS[publisher] not in installed_recognizers(templates, receipt):
            raise ValueError(f'Identifire recognizer is not installed: {template}')
        card = templates / (template + '.jpg')
        asset = get_embedded_asset_from_card(card, 'Assets/Registry/' + publisher + '.zip')
        if not asset:
            raise RuntimeError(f'Embedded registry archive missing in {card.name}: {publisher}.zip')
        archive = scratch / (publisher + '.zip')
        archive.write_bytes(asset[0])
    with _registry_lock:
        staged = prepare_registry_archive(archive, publisher, cache_root=root / 'RegistryCache')
    directory = Path(staged['publisher_dir'])
    if not (directory / 'Cards.csv').is_file():
        raise RuntimeError(f'Installed registry has no Cards.csv: {publisher}')
    return directory


def execute(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError('Expected Identifire JSON object')
    from cf.io.CinterFileIO import cinterforgeProgressImagesPath
    images = Path(cinterforgeProgressImagesPath())
    cache = images.parent / 'IdentifireNative'
    cache.mkdir(parents=True, exist_ok=True)
    operation = payload.get('operation')
    with tempfile.TemporaryDirectory(prefix='Identifire-', dir=cache) as temp:
        scratch = Path(temp)
        if operation == 'recognize':
            publisher = str(payload.get('publisher', '')).upper()
            ocr = payload.get('ocr_text', '')
            if not isinstance(ocr, str) or len(ocr) > 65536:
                raise ValueError('Invalid recognition text')
            registry = _registry_files(publisher, scratch)
            return _native_call({'operation': operation, 'publisher': publisher,
                                 'registry_csv': str(registry / 'Cards.csv'),
                                 'signature_file': str(registry / 'CardImageSignatures.jsonl'),
                                 'ocr_text': ocr, 'image_signature': payload.get('image_signature'),
                                 'limit': max(1, min(50, int(payload.get('limit', 20))))}, scratch)
        if operation != 'normalize':
            raise ValueError('Unknown Identifire operation')
        ref = payload.get('input_ref', '')
        if not isinstance(ref, str) or not re.fullmatch(r'Progress/IdentifireNative/identifire_native_[A-Za-z0-9_-]+\.rgba', ref):
            raise ValueError('Invalid native image ref')
        source = cache / ref.rsplit('/', 1)[1]
        if source.is_symlink() or not source.is_file():
            raise ValueError('Cached native image not found')
        # Claim exactly one cached input, then always release it on exit.
        input_file = scratch / 'Input.rgba'
        source.rename(input_file)
        output_file = scratch / 'Normalized.rgba'
        data = _native_call({'operation': operation, 'input_file': str(input_file), 'output_file': str(output_file),
                             'width': payload.get('width'), 'height': payload.get('height'), 'text': payload.get('text')}, scratch)
        from PIL import Image
        width, height = data['width'], data['height']
        raw = output_file.read_bytes()
        if not (0 < width <= 8192 and 0 < height <= 8192) or len(raw) != width * height * 4:
            raise RuntimeError('Invalid normalized RGBA output')
        images.mkdir(parents=True, exist_ok=True)
        name = 'step_identifire_native_' + uuid.uuid4().hex + '.png'
        temporary = scratch / 'Normalized.png'
        Image.frombytes('RGBA', (width, height), raw).save(temporary, format='PNG')
        temporary.replace(images / name)
        data['output_ref'] = '/card-service/identifire/image?name=' + name
        return data
