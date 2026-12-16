from pathlib import Path
import importlib.util
HERE=Path(__file__).resolve().parent
BUILD = HERE.parent
_OWNER = {
    'build_craftmaster_server': 'craftmaster/build_craftmaster_server.py',
    'build_if_collaboration': 'interactiveFiction/build_if_collaboration.py',
    'build_if_inform_toolchain': 'interactiveFiction/build_if_inform_toolchain.py',
}
def load(name):
    path = BUILD / _OWNER[name]
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def test_collaboration_is_bun_compiled_and_product_owned():
    m=load("build_if_collaboration"); text=(BUILD/'interactiveFiction/build_if_collaboration.py').read_text()
    assert "Builds/InteractiveFiction/Collaboration" in text
    assert "--compile" in text
    assert "bun-linux-x64" in text
    assert '@colyseus/bun-websockets' in m.SERVER_SOURCE
    assert 'cinter_action' in m.SERVER_SOURCE

def test_craftmaster_server_acquires_and_proves_native_bds(tmp_path, monkeypatch):
    m=load("build_craftmaster_server")
    repo=tmp_path/'CinterForge'
    (repo/'CinterForgeServer/cf').mkdir(parents=True)
    product=tmp_path/'steamapps/common/CinterForge'
    monkeypatch.setenv('CINTERFORGE_PRODUCT_ROOT',str(product))
    monkeypatch.setattr(m.platform,'system',lambda:'Windows')
    def fake_acquire(root,kind):
        d=root/'Windows'; server=d/'Server'; server.mkdir(parents=True)
        (server/'bedrock_server.exe').write_bytes(b'fixture')
        archive=d/'bedrock-server.zip'; archive.write_bytes(b'zip')
        return d,server,'https://example.invalid/bedrock-server.zip',archive
    monkeypatch.setattr(m,'acquire',fake_acquire)
    monkeypatch.setattr(m,'smoke',lambda server:{'status':'pass','startup_observed':True,'console_command':'list','graceful_stop':True})
    result=m.build(repo)
    assert result['smoke']['status']=='pass' and result['deployment'] is False
    assert result['archive_sha256'] and (tmp_path/'Builds/CraftMaster/Server/server.json').is_file()
    assert (product/'Applications/Windows/Minecraft Bedrock Server/bedrock_server.exe').is_file()

def test_craftmaster_server_refresh_preserves_world_and_configuration(tmp_path):
    m=load("build_craftmaster_server")
    server=tmp_path/'Server'; (server/'worlds/Candlewood').mkdir(parents=True)
    original_props=b'server-name=Candlewood\nlevel-name=Candlewood\ngamemode=creative\n'
    (server/'server.properties').write_bytes(original_props)
    (server/'worlds/Candlewood/level.dat').write_bytes(b'candlewood-level')
    (server/'bedrock_server').write_bytes(b'old-bds')
    (server/'stale-generated-file').write_bytes(b'stale')
    archive=tmp_path/'bedrock-server.zip'
    import zipfile
    with zipfile.ZipFile(archive,'w') as z:
        z.writestr('bedrock_server',b'new-bds')
        z.writestr('server.properties','server-name=Dedicated Server\nlevel-name=Bedrock level\n')
        z.writestr('new-runtime-file',b'new')
    m._replace_server_from_archive_preserving_state(archive,server)
    assert (server/'bedrock_server').read_bytes()==b'new-bds'
    assert (server/'new-runtime-file').read_bytes()==b'new'
    assert (server/'server.properties').read_bytes()==original_props
    assert (server/'worlds/Candlewood/level.dat').read_bytes()==b'candlewood-level'
    assert not (server/'stale-generated-file').exists()


def test_craftmaster_acceptance_extract_is_isolated_from_imported_world(tmp_path, monkeypatch):
    m=load("build_craftmaster_server")
    monkeypatch.setattr(m.platform,"system",lambda:"Linux")
    live=tmp_path/'LiveServer'; (live/'worlds/Candlewood').mkdir(parents=True)
    live_props=b'server-name=Candlewood\nlevel-name=Candlewood\ngamemode=creative\n'
    (live/'server.properties').write_bytes(live_props)
    (live/'worlds/Candlewood/level.dat').write_bytes(b'candlewood-level')
    archive=tmp_path/'bedrock-server.zip'
    import zipfile
    with zipfile.ZipFile(archive,'w') as z:
        z.writestr('bedrock_server',b'official-bds')
        z.writestr('server.properties','server-name=Dedicated Server\nlevel-name=Bedrock level\n')
    acceptance=m.extract_pristine_acceptance_server(archive,tmp_path/'AcceptanceServer')
    (acceptance/'server.properties').write_text('level-name=Mutated By Smoke\n')
    (acceptance/'worlds/Bedrock level').mkdir(parents=True)
    assert (live/'server.properties').read_bytes()==live_props
    assert (live/'worlds/Candlewood/level.dat').read_bytes()==b'candlewood-level'
    assert not (live/'worlds/Bedrock level').exists()


def test_craftmaster_acquire_preflight_path_preserves_imported_world(tmp_path, monkeypatch):
    m=load("build_craftmaster_server")
    root=tmp_path/'Builds/CraftMaster/Server'; linux=root/'Linux'; server=linux/'Server'
    (server/'worlds/Candlewood').mkdir(parents=True)
    original_props=b'server-name=Candlewood\nlevel-name=Candlewood\ngamemode=creative\n'
    (server/'server.properties').write_bytes(original_props)
    (server/'worlds/Candlewood/level.dat').write_bytes(b'candlewood-level')
    archive=linux/'bedrock-server.zip'
    import zipfile
    with zipfile.ZipFile(archive,'w') as z:
        z.writestr('bedrock_server',b'new-bds')
        z.writestr('server.properties','server-name=Dedicated Server\nlevel-name=Bedrock level\n')
    monkeypatch.setattr(m,'discover',lambda kind:'https://www.minecraft.net/bedrockdedicatedserver/bin-linux/test.zip')
    _,result_server,_,_=m.acquire(root,'linux')
    assert result_server==server
    assert (server/'server.properties').read_bytes()==original_props
    assert (server/'worlds/Candlewood/level.dat').read_bytes()==b'candlewood-level'
    assert (server/'bedrock_server').read_bytes()==b'new-bds'


def test_collaboration_prebuilt_linux_stages_only_runtime_files(tmp_path):
    m=load("build_if_collaboration"); repo=tmp_path/'repo'; root=repo/'Builds/InteractiveFiction/Collaboration'
    (root/'linux-x64').mkdir(parents=True); (root/'linux-x64/CinterCollabServer').write_bytes(b'exe')
    (root/'browser').mkdir(); (root/'browser/colyseus.js').write_text('js')
    (root/'licenses').mkdir(); (root/'licenses/colyseus.LICENSE').write_text('license')
    (root/'collaboration.json').write_text('{}')
    (root/'Source/node_modules/pkg').mkdir(parents=True); (root/'Source/node_modules/pkg/index.js').write_text('build-only')
    m.smoke_test=lambda exe: {'ok':True,'health':{'ok':True,'service':'cinter-collab'}}
    result=m.stage_prebuilt_linux(repo); runtime=repo/'Builds/InteractiveFiction/Runtime/Collaboration'
    assert result['prebuilt'] is True
    assert result['smoke_test']['status']=='passed' and result['smoke_test']['graceful_shutdown'] is True
    assert (runtime/'CinterCollabServer').read_bytes()==b'exe'
    assert (runtime/'browser/colyseus.js').is_file()
    assert not (runtime/'node_modules').exists() and not (runtime/'Source').exists()

def test_collaboration_smoke_launches_health_and_gracefully_stops(tmp_path):
    m=load("build_if_collaboration")
    exe=tmp_path/'fake_collab.py'
    exe.write_text('''#!/usr/bin/env python3\nimport json, os, signal\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\nclass H(BaseHTTPRequestHandler):\n def do_GET(self):\n  body=json.dumps({"ok":True,"service":"cinter-collab"}).encode(); self.send_response(200); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)\n def log_message(self,*a): pass\ns=HTTPServer(("127.0.0.1",int(os.environ["CINTER_COLLAB_HEALTH_PORT"])),H)\nsignal.signal(signal.SIGTERM,lambda *_: exit(0))\ns.serve_forever()\n''')
    exe.chmod(0o755)
    assert m.smoke_test(exe,timeout=5)['ok'] is True

def test_inform_toolchain_stages_configured_compiler(tmp_path, monkeypatch):
    m=load('build_if_inform_toolchain'); compiler=tmp_path/'inform6'; compiler.write_text('#!/bin/sh\necho Inform 6.44\n'); compiler.chmod(0o755)
    monkeypatch.setenv('CINTERFORGE_INFORM6',str(compiler)); monkeypatch.setattr(m.platform,'system',lambda:'Linux')
    monkeypatch.setattr(m, 'cinterforgeBuildsRootPath', lambda _: tmp_path / 'Builds')
    root=m.build(tmp_path); manifest=__import__('json').loads((root/'inform.json').read_text())
    assert manifest['tools'][0]['kind']=='inform6' and manifest['tools'][0]['sha256']
    assert (root/'linux-x64/inform6').is_file()

def test_craftmaster_discovers_linux_bds_from_download_links_api(monkeypatch):
    m=load('build_craftmaster_server')
    payload=b'{"result":{"links":[{"downloadType":"serverBedrockLinux","downloadUrl":"https://www.minecraft.net/bedrockdedicatedserver/bin-linux/bedrock-server-1.26.32.2.zip"},{"downloadType":"serverBedrockWindows","downloadUrl":"https://www.minecraft.net/bedrockdedicatedserver/bin-win/bedrock-server-1.26.32.2.zip"}]}}'
    class R:
        def read(self): return payload
        def __enter__(self): return self
        def __exit__(self,*a): pass
    monkeypatch.setattr(m.urllib.request,'urlopen',lambda *a,**k:R())
    assert m.discover('linux').endswith('/bin-linux/bedrock-server-1.26.32.2.zip')
    assert m.discover('win').endswith('/bin-win/bedrock-server-1.26.32.2.zip')

def test_craftmaster_rejects_nonofficial_download_link(monkeypatch):
    m=load('build_craftmaster_server')
    payload=b'{"result":{"links":[{"downloadType":"serverBedrockLinux","downloadUrl":"https://evil.invalid/bedrock-server-1.2.3.zip"}]}}'
    class R:
        def read(self): return payload
        def __enter__(self): return self
        def __exit__(self,*a): pass
    monkeypatch.setattr(m.urllib.request,'urlopen',lambda *a,**k:R())
    import pytest
    with pytest.raises(RuntimeError,match='unexpected'): m.discover('linux')

def test_craftmaster_download_streams_with_browser_headers_and_atomic_replace(tmp_path, monkeypatch):
    m=load('build_craftmaster_server'); archive=tmp_path/'bedrock-server.zip'
    import io, zipfile
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w') as z: z.writestr('bedrock_server',b'exe')
    payload=b.getvalue(); seen=[]
    class Headers:
        def get(self,k,default=None): return {'Content-Type':'application/zip','Content-Length':str(len(payload))}.get(k,default)
    class R:
        status=200; headers=Headers()
        def __init__(self): self.bio=io.BytesIO(payload)
        def read(self,n=-1): return self.bio.read(n)
        def __enter__(self): return self
        def __exit__(self,*a): pass
    def fake(req,timeout=0):
        seen.append((dict(req.header_items()),timeout)); return R()
    monkeypatch.setattr(m.urllib.request,'urlopen',fake)
    m._download('https://www.minecraft.net/bedrockdedicatedserver/bin-linux/bedrock-server-1.2.3.zip',archive,attempts=1)
    assert archive.read_bytes()==payload and not (tmp_path/'bedrock-server.zip.part').exists()
    headers={k.lower():v for k,v in seen[0][0].items()}
    assert 'mozilla' in headers['user-agent'].lower() and headers['accept-encoding']=='identity' and headers['referer']==m.PAGE

def test_craftmaster_download_retries_truncated_response_without_accepting_partial(tmp_path, monkeypatch):
    m=load('build_craftmaster_server'); archive=tmp_path/'bedrock-server.zip'; calls=[0]
    import io, zipfile
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w') as z: z.writestr('bedrock_server',b'exe')
    payload=b.getvalue()
    class Headers:
        def get(self,k,default=None): return {'Content-Type':'application/zip','Content-Length':str(len(payload))}.get(k,default)
    class R:
        status=200; headers=Headers()
        def __init__(self,data): self.bio=io.BytesIO(data)
        def read(self,n=-1): return self.bio.read(n)
        def __enter__(self): return self
        def __exit__(self,*a): pass
    def fake(*a,**k):
        calls[0]+=1; return R(payload[:10] if calls[0]==1 else payload)
    monkeypatch.setattr(m.urllib.request,'urlopen',fake); monkeypatch.setattr(m.time,'sleep',lambda *_:None)
    m._download('https://www.minecraft.net/bedrockdedicatedserver/bin-linux/bedrock-server-1.2.3.zip',archive,attempts=2)
    assert calls[0]==2 and archive.read_bytes()==payload


def test_inspect_requirement_candidates_are_evidence_not_recipe_writes(tmp_path, monkeypatch):
    import importlib.util
    import json

    scripts = HERE.parent / 'creativeSuite/shared/source'
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location('repository_inspection_test', scripts / 'repository_inspection.py')
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    repo = tmp_path / 'Source'
    repo.mkdir()
    (repo / 'CMakeLists.txt').write_text('find_package(ZLIB 1.2 REQUIRED)\nfind_package(OpenGL REQUIRED)\n')
    (repo / 'package.json').write_text('{"dependencies": {"react": "^18.0.0"}}')
    (repo / 'src-tauri').mkdir()
    (repo / 'src-tauri/Cargo.toml').write_text('[package]\nname = "demo"\nversion = "1.0.0"\n[dependencies]\nserde = "1.0"\n')
    suite = tmp_path / 'creativeSuite'
    for platform in ('mac', 'linux', 'win'):
        folder = suite / 'apps/testapp' / platform
        folder.mkdir(parents=True)
        (folder / 'setup.py').write_text('''# No installation is performed by Inspect.\nsubprocess.run(["apt-get", "install", "libz-dev"])\n''')
    monkeypatch.setattr(inspector, 'SUITE', suite)
    declared = {
        'preparation': {'packages': ['libz-dev']},
        'dependencies': [{'name': 'zlib', 'observed_version': '1.2',
                          'version_policy': 'observed_upstream_not_pinned'}],
        'cfos_ubuntu_requirements': {'complete': False, 'tools': ['gcc']},
    }
    analysis = {'application': 'testapp',
                'platforms': {p: {'recipe': declared if p == 'linux' else None}
                              for p in inspector.PLATFORMS},
                'repositories': [{'status': 'inspected', 'path': str(repo)}]}
    result = inspector.candidate_requirements_for_app(analysis)
    linux = result['platforms']['linux']
    assert result['acceptance'] == 'not_verified_by_inspect'
    assert linux['frozenUbuntuContractComplete'] is False
    assert any(r['name'] == 'OpenGL' for r in linux['unmappedCheckoutEvidence'])
    assert any(r['name'] == 'react' and r['version_constraint'] == '^18.0.0'
               and r['kind'] == 'npm_package' for r in linux['checkoutEvidence'])
    assert any(r['name'] == 'serde' and r['version_constraint'] == '1.0'
               and r['kind'] == 'rust_crate' for r in linux['checkoutEvidence'])
    assert any(r['name'] == 'zlib' and r['required'] is None for r in linux['declared'])
    assert any(r['status'] == 'command_evidence_only' for r in linux['adapterCommandEvidence'])
    assert not list(suite.rglob('RequirementsCandidate.json'))
    summary = inspector.summarize_requirement_candidates([result])
    assert summary['status'] == 'review_only_not_a_build_lock'
    assert summary['platforms']['linux']['completeFrozenUbuntuContracts'] == 0
    assert summary['platforms']['linux']['unmappedSourceChecks'] >= 1
    assert 'not_verified' not in json.dumps(declared)


def test_inspect_legacy_linux_update_data_evidence_and_product_branding(tmp_path, monkeypatch):
    import importlib.util
    import json
    scripts = HERE.parent / 'creativeSuite/shared/source'
    spec = importlib.util.spec_from_file_location('repository_inspection_legacy', scripts / 'repository_inspection.py')
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    legacy = inspector.legacy_update_data_evidence()
    assert legacy['status'] == 'reference_only_not_migrated'
    assert any(row['script'].endswith('build_if_collaboration.py') for row in legacy['producers'])
    assert any(row['script'].endswith('update_interactive_fiction.py') for row in legacy['producers'])
    assert any(row['name'] == 'interactive-fiction' for row in legacy['stages'])

    bs = importlib.util.spec_from_file_location('branding_assets_test', scripts / 'branding_assets.py')
    branding = importlib.util.module_from_spec(bs)
    bs.loader.exec_module(branding)
    suite = tmp_path / 'creativeSuite'
    for app, value in {'audio': {'bundle_name': 'CinterForge Audio'},
                       'image': {'product_name': 'CinterForge Image'}}.items():
        recipe = suite / 'apps' / app / 'mac' / 'recipe.json'
        recipe.parent.mkdir(parents=True)
        recipe.write_text(json.dumps({'branding': value}))
    monkeypatch.setattr(branding, 'SUITE', suite)
    dest = tmp_path / 'Inspection'
    assert branding.copy_review_code(dest, [tmp_path])['copied'] == []
    branding.write_catalog(dest, [tmp_path])
    assert (dest / 'artwork.csv').is_file()
    assert not list(suite.rglob('RepositoryAnalysis.json'))


def test_inspect_writes_real_mac_recipe_without_rewriting_authored_contract(tmp_path):
    """Generated macOS recipe must load with the real Setup/Build reader."""
    import json
    import importlib.util
    source = HERE.parent / 'creativeSuite/shared/source/repository_inspection.py'
    spec = importlib.util.spec_from_file_location('repository_inspection_recipe_generation', source)
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    original_path = HERE.parent / 'creativeSuite/apps/cfaudio/mac/recipe.json'
    original = json.loads(original_path.read_text())
    analysis = {
        'application': 'cfaudio', 'repositoryStatus': 'inspected',
        'repositories': [{'path': '/elsewhere/CinterForgeAudio', 'status': 'inspected'}],
        'platforms': {
            p: {'recipe': original if p == 'mac' else None}
            for p in inspector.PLATFORMS},
    }
    candidate = {'platforms': {p: {
        'recipeSha256': 'test-digest' if p == 'mac' else None,
        'checkoutEvidence': [{'kind': 'pkg_config', 'name': 'jack',
                              'checkout': '/elsewhere/CinterForgeAudio',
                              'path': 'wscript', 'line': 42}],
        'unmappedCheckoutEvidence': [], 'adapterCommandEvidence': [],
    } for p in inspector.PLATFORMS}}
    output = tmp_path / 'Sources'
    records = inspector.write_inspected_recipes(
        analysis, candidate, output, inspector._load_recipe_reader())
    assert len(records) == 3
    mac_path = output / 'cfaudio/mac/recipe.json'
    document = json.loads(mac_path.read_text())
    assert document['schema'] == 'cinterforge.creative-suite.recipe.v1'
    # Historical READY flags are evidence, NOT current candidate execution state.
    assert inspector._load_recipe_module().authored_instructions_preserved(document, original)
    assert document['build']['verified'] is False
    assert 'last_result' not in document['build']
    assert document['readiness']['ready'] is False
    assert document['readiness']['setup_result'] is None
    assert document['inspection_generation']['authored_runtime_evidence']['readiness'] == original['readiness']
    assert document['inspection_generation']['source_requirements'][0]['path'] == 'wscript'
    assert '/elsewhere/' not in mac_path.read_text()
    assert records[0]['productionReaderAccepts']
    mac_record = next(r for r in records if r['platform'] == 'mac')
    assert mac_record['status'] == 'schema_valid_authored_recipe_preserved'
    assert mac_record['runtimeReadinessReset'] is True
    assert mac_record['candidateReady'] is False
    acceptance = json.loads((mac_path.parent/'RecipeAcceptance.json').read_text())
    assert acceptance['planStatus'] == 'plan_declared_for_native_validation'
    assert acceptance['nativeAcceptance']['test'] == 'not_run_by_inspect'
    assert acceptance['lifecycleAdapters']['build'] == 'apps/cfaudio/mac/build.sh'
    assert acceptance['declaredProviders']['sourceRecipes'] > 0
    assert acceptance['historicalEvidenceConflicts']  # authored source has inconsistent READY evidence
    assert json.loads(original_path.read_text()) == original  # read-only inspection


def test_inspect_missing_recipe_emits_schema_valid_non_buildable_scaffold(tmp_path):
    import json
    import importlib.util
    source = HERE.parent / 'creativeSuite/shared/source/repository_inspection.py'
    spec = importlib.util.spec_from_file_location('repository_inspection_recipe_scaffold', source)
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    analysis = {'application': 'cfvoxel', 'repositoryStatus': 'not_found',
                'repositories': [],
                'platforms': {p: {'recipe': None} for p in inspector.PLATFORMS}}
    candidate = {'platforms': {p: {'recipeSha256': None, 'checkoutEvidence': [],
                                  'unmappedCheckoutEvidence': [], 'adapterCommandEvidence': []}
                               for p in inspector.PLATFORMS}}
    records = inspector.write_inspected_recipes(
        analysis, candidate, tmp_path, inspector._load_recipe_reader())
    assert len(records) == 3
    for platform in inspector.PLATFORMS:
        path = tmp_path / 'cfvoxel' / platform / 'recipe.json'
        item = inspector._load_recipe_reader()(path, application='cfvoxel', target=platform)
        assert item['build']['verified'] is False
        assert item['configure']['argv'] == []
        assert item['readiness']['ready'] is False
        record = json.loads((path.parent/'RecipeComparison.json').read_text())
        assert record['status'] == 'incomplete_or_invalid'
        assert record['promotedToBuildLifecycle'] is False
        assert record['productionReaderAccepts'] is True
        assert record['candidatePlanStatus'] == 'incomplete_plan'
        assert record['candidateReady'] is False



def test_inspected_runtime_reset_is_verified_by_setup_without_promoting_candidate(tmp_path, monkeypatch):
    """Setup cannot accept a stale READY flag or edited build commands."""
    import hashlib
    import importlib.util
    import json
    from copy import deepcopy
    import pytest
    base = HERE.parent / 'creativeSuite'
    spec = importlib.util.spec_from_file_location('recipe_runtime_reset_test', base / 'recipe.py')
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    source = tmp_path / 'authored/cfaudio/mac/recipe.json'
    source.parent.mkdir(parents=True)
    authored = json.loads((base / 'apps/cfaudio/mac/recipe.json').read_text())
    source.write_text(json.dumps(authored))
    monkeypatch.setattr(reader, 'ROOT', tmp_path / 'authored')
    builds = tmp_path / 'Builds'
    candidate = builds / 'CreativeSuite/Inspection/Sources/cfaudio/mac/recipe.json'
    candidate.parent.mkdir(parents=True)
    gen = deepcopy(authored)
    gen['readiness'] = {'ready': False, 'configured': False, 'setup_result': None, 'issues': ['not yet tested']}
    gen['build']['verified'] = False
    gen['build'].pop('last_result', None)
    gen['inspection_generation'] = {
        'schema': 'cinterforge.inspect.recipe-generation.v1',
        'source_recipe_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
        'source_checkout_status': 'inspected',
        'runtime_state_reset': True,
        'authored_runtime_evidence': {
            'readiness': authored.get('readiness'),
            'build_verified': authored['build'].get('verified'),
            'build_last_result': authored['build'].get('last_result'),
        },
    }
    candidate.write_text(json.dumps(gen))
    comparison = {'status': 'schema_valid_authored_recipe_preserved',
                  'generatedSha256': hashlib.sha256(candidate.read_bytes()).hexdigest(),
                  'sourceRecipeSha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                  'promotedToBuildLifecycle': False}
    (candidate.parent / 'RecipeComparison.json').write_text(json.dumps(comparison))
    assert reader.review_inspected_recipe('cfaudio', 'mac', builds)['status'] == 'authored_recipe_matches_inspection'
    gen['build']['argv_by_config']['Release'] = ['echo', 'WRONG']
    candidate.write_text(json.dumps(gen))
    with pytest.raises(ValueError, match='differs from authored'):
        reader.review_inspected_recipe('cfaudio', 'mac', builds)
    gen['build']['argv_by_config'] = deepcopy(authored['build']['argv_by_config'])
    gen['readiness']['ready'] = True
    candidate.write_text(json.dumps(gen))
    with pytest.raises(ValueError, match='Invalid inspected recipe runtime-state reset'):
        reader.review_inspected_recipe('cfaudio', 'mac', builds)


def test_inspect_mac_blender_reports_historical_result_conflict_without_modifying_original(tmp_path):
    """An old Build success is not a newly verified candidate."""
    import importlib.util
    import json
    base = HERE.parent / 'creativeSuite'
    spec = importlib.util.spec_from_file_location('inspector_blender_acceptance_test',
                                                 base / 'shared/source/repository_inspection.py')
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    authored = json.loads((base / 'apps/cf3d/mac/recipe.json').read_text())
    analysis = {'application': 'cf3d', 'repositoryStatus': 'inspected',
                'repositories': [{'path': '/checkout/CinterForge3D', 'status': 'inspected'}],
                'platforms': {p: {'recipe': authored if p == 'mac' else None}
                              for p in inspector.PLATFORMS}}
    candidate = {'platforms': {p: {'recipeSha256': None, 'checkoutEvidence': [],
                                   'unmappedCheckoutEvidence': [], 'adapterCommandEvidence': []}
                               for p in inspector.PLATFORMS}}
    generated = inspector.generate_inspected_recipe(analysis, candidate, 'mac')
    assert generated['readiness']['ready'] is False
    assert generated['build']['verified'] is False
    assert generated['configure']['argv'] == authored['configure']['argv']
    audit = inspector.audit_generated_recipe(analysis, generated, 'mac')
    assert audit['ready'] is False
    assert 'setup_result.ready=false' in ' '.join(audit['historicalEvidenceConflicts'])


def test_inspect_cache_review_preserves_authored_recipe_and_detects_stale_evidence(tmp_path, monkeypatch):
    """Setup reads candidate evidence but only the authored recipe can execute."""
    import json
    import hashlib
    import importlib.util
    from copy import deepcopy
    path = HERE.parent / 'creativeSuite/recipe.py'
    spec = importlib.util.spec_from_file_location('recipe_review_inspection_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / 'authored/cfaudio/mac/recipe.json'
    source.parent.mkdir(parents=True)
    document = json.loads((HERE.parent / 'creativeSuite/apps/cfaudio/mac/recipe.json').read_text())
    source.write_text(json.dumps(document, indent=2))
    monkeypatch.setattr(module, 'ROOT', tmp_path / 'authored')
    builds = tmp_path / 'Builds'
    missing = module.review_inspected_recipe('cfaudio', 'mac', builds)
    assert missing['status'] == 'not_inspected'
    candidate = builds / 'CreativeSuite/Inspection/Sources/cfaudio/mac/recipe.json'
    candidate.parent.mkdir(parents=True)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    generated = deepcopy(document)
    generated['inspection_generation'] = {
        'schema': 'cinterforge.inspect.recipe-generation.v1',
        'status': 'authored_recipe_preserved',
        'source_recipe_sha256': digest,
        'source_checkout_status': 'inspected',
    }
    candidate.write_text(json.dumps(generated, indent=2))
    comparison = {
        'status': 'schema_valid_authored_recipe_preserved',
        'sourceRecipeSha256': digest,
        'generatedSha256': hashlib.sha256(candidate.read_bytes()).hexdigest(),
        'promotedToBuildLifecycle': False,
    }
    (candidate.parent / 'RecipeComparison.json').write_text(json.dumps(comparison))
    reviewed = module.review_inspected_recipe('cfaudio', 'mac', builds)
    assert reviewed['status'] == 'authored_recipe_matches_inspection'
    assert reviewed['build_test_verified'] is False
    # A newly edited authored recipe invalidates the inspection snapshot.
    altered = deepcopy(document)
    altered['preparation']['packages'].append('developer-added-package')
    source.write_text(json.dumps(altered, indent=2))
    import pytest
    with pytest.raises(ValueError, match='Stale inspected recipe'):
        module.review_inspected_recipe('cfaudio', 'mac', builds)
    source.write_text(json.dumps(document, indent=2))
    # A modified generated recipe must not become an executable plan.
    generated['build']['system'] = 'tampered'
    candidate.write_text(json.dumps(generated, indent=2))
    with pytest.raises(ValueError, match='Inspected recipe differs'):
        module.review_inspected_recipe('cfaudio', 'mac', builds)


def test_inspect_public_dispatch_targets_builds_and_keeps_steam_inspection_separate():
    """No second inspector or incorrect installed-app Builds path."""
    path = HERE.parent.parent / 'dispatch/Cinter.lifecycle.sh'
    contents = path.read_text()
    section = contents.split('if [[ "$cmd" == "inspect" ]]; then', 1)[1].split('\nfi\n', 1)[0]
    assert 'inspection_root="$builds/Inspection"' in section
    assert 'inspector_args+=(--product-root "$product_root")' in section
    assert '|| product_root=""' in section
    assert '"$suite/shared/source/repository_inspection.py"' in section
    assert 'inspection_root="$product_root/Applications/Logs/Inspections"' not in section


def test_inspect_resolves_canonical_code_and_voxel_forks(tmp_path):
    """Adapter IDs are not checkout names: reuse the Fork command's registry."""
    import importlib.util
    import subprocess
    inspector_path = HERE.parent / 'creativeSuite/shared/source/repository_inspection.py'
    spec = importlib.util.spec_from_file_location('inspector_fork_checkout_regression', inspector_path)
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    assert inspector._maintained_forks()['cfcode'] == 'CinterForgeCode'
    assert inspector._maintained_forks()['cfvoxel'] == 'CinterForgeVoxel'
    for app, folder in (('cfcode', 'CinterForgeCode'), ('cfvoxel', 'CinterForgeVoxel')):
        checkout = tmp_path / folder
        checkout.mkdir()
        subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
        subprocess.run(['git', '-C', str(checkout), 'config', 'user.name', 'Test User'], check=True)
        subprocess.run(['git', '-C', str(checkout), 'config', 'user.email', 'test@example.org'], check=True)
        (checkout / 'README.md').write_text('test source\n', encoding='utf-8')
        subprocess.run(['git', '-C', str(checkout), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(checkout), 'commit', '-qm', 'source'], check=True)
        found = inspector.inspect(app, [tmp_path], tmp_path / 'Builds')
        assert found['repositoryStatus'] == 'inspected'
        assert any(Path(item['path']) == checkout and item['status'] == 'inspected'
                   for item in found['repositories'])


def test_inspect_converter_is_an_internal_web_component_with_cli_requirements():
    """Converter must not be reported as an absent external Git checkout."""
    import importlib.util
    source = HERE.parent / 'creativeSuite/shared/source/repository_inspection.py'
    spec = importlib.util.spec_from_file_location('inspector_converter_source_regression', source)
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    info = inspector.inspect('cfconverter', [source.parents[6]], source.parents[6] / 'Builds')
    assert info['repositoryStatus'] == 'internal_web_component'
    assert info['internalSource']['status'] == 'located'
    assert info['repositories'] == []
    requirements = inspector.candidate_requirements_for_app(info)
    for platform in inspector.PLATFORMS:
        scanned = requirements['platforms'][platform]['checkoutEvidence']
        assert {row['name'] for row in scanned} == {'ffmpeg', 'assimp', 'ImageMagick'}
        magick = next(row for row in scanned if row['name'] == 'ImageMagick')
        assert magick['alternatives'] == ['magick', 'identify']
        assert all(row['provider_status'] == 'unresolved' for row in scanned)


def test_inspect_source_archive_without_git_preserves_requirement_evidence(tmp_path):
    """A Code OSS zip has no history, but its package manifest is inspectable."""
    import importlib.util
    import json
    source = HERE.parent / 'creativeSuite/shared/source/repository_inspection.py'
    spec = importlib.util.spec_from_file_location('inspect_source_archive_test', source)
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    snapshot = tmp_path / 'CinterForgeCode'
    snapshot.mkdir()
    (snapshot / 'package.json').write_text(json.dumps({
        'name': 'code-oss-dev', 'packageManager': 'pnpm@12.16.0',
        'engines': {'node': '>=20.0.0'}, 'dependencies': {'foo': '^1.0'},
    }))
    info = inspector.inspect('cfcode', [tmp_path], tmp_path / 'Builds')
    assert info['repositoryStatus'] == 'source_snapshot'
    assert info['repositories'][0]['git'] is False
    assert info['repositories'][0]['trackedFileCount'] is None
    assert info['repositories'][0]['commit'] is None
    candidate = inspector.candidate_requirements_for_app(info)
    for platform in inspector.PLATFORMS:
        entries = candidate['platforms'][platform]['checkoutEvidence']
        assert any(e['kind'] == 'package_manager' and e['name'] == 'pnpm'
                   and e['version_constraint'] == '12.16.0' for e in entries)
        assert any(e['kind'] == 'runtime_version_constraint' and e['name'] == 'node'
                   and e['version_constraint'] == '>=20.0.0' for e in entries)
        assert any(e['kind'] == 'npm_package' and e['name'] == 'foo' for e in entries)
    recipe = inspector.generate_inspected_recipe(info, candidate, 'win')
    assert recipe['inspection_generation']['source_checkout_status'] == 'source_snapshot'


def test_inspect_non_git_folder_without_build_files_is_not_source(tmp_path):
    import importlib.util
    source = HERE.parent / 'creativeSuite/shared/source/repository_inspection.py'
    spec = importlib.util.spec_from_file_location('inspect_empty_source_test', source)
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    checkout = tmp_path / 'CinterForgeCode'
    checkout.mkdir()
    (checkout / 'README.md').write_text('not enough to prove build sources')
    info = inspector.inspect('cfcode', [tmp_path], tmp_path / 'Builds')
    assert info['repositoryStatus'] == 'not_found'
    assert info['repositories'] == []


def test_source_scanner_reads_nested_maintained_build_manifests(tmp_path):
    """Code OSS has additional Rust/npm build roots, not just root package.json."""
    import importlib.util
    source = HERE.parent / 'creativeSuite/shared/source/source_requirements.py'
    spec = importlib.util.spec_from_file_location('inspect_nested_build_manifests', source)
    scanner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)
    for directory in ('build/ripple', 'cli', 'copilot_shim', 'build'):
        (tmp_path / directory).mkdir(parents=True, exist_ok=True)
    (tmp_path / 'build/ripple/Cargo.toml').write_text(
        '[package]\nname = "ripple"\nversion = "0.1.0"\n'
        '[dependencies]\nserde = "1.0"\n')
    (tmp_path / 'build/package.json').write_text('{"dependencies":{"esbuild":"^0.24.0"}}')
    results = scanner.scan_checkout(tmp_path, 'linux')
    assert any(row['name'] == 'serde' and row['path'] == 'build/ripple/Cargo.toml'
               for row in results)
    assert any(row['name'] == 'esbuild' and row['path'] == 'build/package.json'
               for row in results)


def test_inspect_artwork_includes_source_forks_without_branding_recipes(tmp_path, monkeypatch):
    """Artwork must not vanish because an app has product-only or no recipe branding."""
    import csv
    import importlib.util
    import json
    scripts = HERE.parent / 'creativeSuite/shared/source'
    spec = importlib.util.spec_from_file_location('branding_assets_missing_apps', scripts / 'branding_assets.py')
    branding = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(branding)
    suite = tmp_path / 'creativeSuite'
    for app, value in {'cfimage': {'product_name': 'CinterForge Image'},
                       'cfcode': {}, 'cfvoxel': {}, 'cfconverter': {}}.items():
        recipe = suite / 'apps' / app / 'mac' / 'recipe.json'
        recipe.parent.mkdir(parents=True, exist_ok=True)
        recipe.write_text(json.dumps({'branding': value}))
    monkeypatch.setattr(branding, 'SUITE', suite)
    workspace = tmp_path / 'workspace'
    for app in ('cfimage', 'cfcode', 'cfvoxel', 'cfconverter'):
        contract = branding.INSPECTION_ARTWORK[app]
        root = (workspace / 'CinterForge' / 'CinterForgeWebApp'
                if app == 'cfconverter' else workspace / contract['repository'])
        for relative in contract['icons'] + contract['splashes']:
            destination = root / relative
            if app == 'cfvoxel' and relative == 'assets/splash_art':
                destination.mkdir(parents=True, exist_ok=True)
                (destination / '1.webp').write_bytes(b'art frame')
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b'source asset')
    output = tmp_path / 'Builds/CreativeSuite/Inspection/Sources/Artwork'
    for app in ('cfimage', 'cfcode', 'cfvoxel', 'cfconverter'):
        first = branding.sync(app, None, [workspace], inspect=True, inspection_root=output)
        assert first['copied'], first
        assert not first['errors'] and not first['missing'], first
        again = branding.sync(app, None, [workspace], inspect=True, inspection_root=output)
        assert not again['copied'] and again['current'], again
        # No automatic artwork injection without an authored recipe contract.
        setup = branding.sync(app, 'mac', [workspace], inspect=False)
        assert not setup['copied'] and not setup['missing']
    branding.write_catalog(output, [workspace])
    with (output / 'artwork.csv').open(newline='') as handle:
        rows = list(csv.DictReader(handle))
    assert {row['app'] for row in rows} == {'cfimage', 'cfcode', 'cfvoxel', 'cfconverter'}
    assert all(row['source_exists'] == 'yes' for row in rows)
    assert all(row['platform'] == 'all' for row in rows)
    assert (output / 'CinterForgeVoxel/assets/splash_art/1.webp').exists()
    assert (output / 'CinterForgeWebApp/static/Assets/Images/CinterForge-logo-v1.svg').exists()


def test_inspect_artwork_retains_authored_contract_precedence(tmp_path, monkeypatch):
    import importlib.util
    import json
    path = HERE.parent / 'creativeSuite/shared/source/branding_assets.py'
    spec = importlib.util.spec_from_file_location('branding_assets_authored_precedence', path)
    branding = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(branding)
    suite = tmp_path / 'creativeSuite'
    recipe = suite / 'apps/cfimage/mac/recipe.json'
    recipe.parent.mkdir(parents=True)
    recipe.write_text(json.dumps({'branding': {'repository': 'CinterForgeImage',
                     'icons': ['authored/logo.svg'], 'splashes': []}}))
    monkeypatch.setattr(branding, 'SUITE', suite)
    contracts = branding._artwork_contracts('cfimage', inspect=True)
    assert len(contracts) == 1
    assert contracts[0][0] == 'mac'
    assert contracts[0][1]['icons'] == ['authored/logo.svg']


def test_inspect_emits_linux_platform_reports_without_fabricating_build_verification(tmp_path):
    """Linux is visible beside macOS/Windows, but source evidence != guest Test."""
    import json
    import importlib.util
    source = HERE.parent / 'creativeSuite/shared/source/repository_inspection.py'
    spec = importlib.util.spec_from_file_location('repository_inspection_linux_reports_test', source)
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    candidates = [
        {'application': 'cfaudio', 'sourceCheckoutStatus': 'inspected',
         'platforms': {'linux': {
             'declared': [{'name': 'jack', 'kind': 'pkg_config'}],
             'checkoutEvidence': [{'name': 'jack', 'path': 'wscript'}],
             'unmappedCheckoutEvidence': [],
             'adapterCommandEvidence': [{'path': 'apps/cfaudio/linux/setup.py'}],
             'frozenUbuntuContractComplete': False}}},
        {'application': 'cfcode', 'sourceCheckoutStatus': 'source_snapshot',
         'platforms': {'linux': {
             'declared': [], 'checkoutEvidence': [],
             'unmappedCheckoutEvidence': [], 'adapterCommandEvidence': [],
             'frozenUbuntuContractComplete': False}}},
    ]
    comparisons = [
        {'application': app, 'platform': 'linux', 'authoredRecipeExists': exists,
         'sourceRecipeSha256': 'a1' if exists else None,
         'generatedSha256': 'b2', 'productionReaderAccepts': True,
         'issues': [] if exists else ['Missing build plan']}
        for app, exists in [('cfaudio', True), ('cfcode', False)]
    ]
    legacy = {'status': 'reference_only_not_migrated',
              'producers': [{'script': 'interactiveFiction/build_if_collaboration.py'}],
              'stages': [{'name': 'interactive-fiction'}]}
    overview = inspector.write_linux_inspection(tmp_path / 'Inspection', candidates, comparisons, legacy)
    linux = tmp_path / 'Inspection/Linux'
    assert (linux / 'Overview.json').is_file()
    assert (linux / 'LegacyUpdateDataEvidence.json').is_file()
    assert overview['totalApplications'] == 2
    assert overview['authoredLinuxRecipes'] == 1
    assert overview['completeFrozenUbuntuContracts'] == 0
    assert overview['verifiedApplicationBuilds'] == 0
    audio = json.loads((linux / 'cfaudio/RequirementsInspection.json').read_text())
    assert audio['requirements']['declared'][0]['name'] == 'jack'
    assert audio['verification']['linuxTest'] == 'not_run'
    assert audio['recipe']['promotedToBuildLifecycle'] is False
    assert (linux / 'cfaudio' / audio['recipe']['path']).resolve() == (
        tmp_path / 'Inspection/Sources/cfaudio/linux/recipe.json').resolve()
    assert json.loads((linux / 'cfcode/RequirementsInspection.json').read_text())['status'] == 'generated_scaffold_incomplete'
    assert not (tmp_path / 'Inspection/macOS').exists()  # existing platform output untouched
    assert not (tmp_path / 'Inspection/Windows').exists()


def test_linux_inspection_fails_if_generated_recipe_comparison_missing(tmp_path):
    import pytest
    import importlib.util
    source = HERE.parent / 'creativeSuite/shared/source/repository_inspection.py'
    spec = importlib.util.spec_from_file_location('repository_inspection_linux_missing_test', source)
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    candidate = {'application': 'cfvideo', 'sourceCheckoutStatus': 'inspected',
                 'platforms': {'linux': {}}}
    with pytest.raises(ValueError, match='Missing generated Linux recipe'):
        inspector.write_linux_inspection(tmp_path, [candidate], [],
            {'status': 'reference_only_not_migrated', 'producers': [], 'stages': []})


def test_cfos_linuxkit_bedrock_test_install_is_isolated_and_offline(tmp_path):
    """CFOS's official BDS test uses shared cache, not a live Steam world."""
    import pytest
    import zipfile
    from cf.build_cinterforge.craftmaster import build_craftmaster_server as builder
    repo = tmp_path / 'CinterForge'
    (repo / 'CinterForgeServer/cf').mkdir(parents=True)
    (repo / 'Cinter').touch()
    cache = tmp_path / 'Builds/Intermediates/CFOS/LinuxKit/Downloads/bedrock-server-linux.zip'
    cache.parent.mkdir(parents=True)
    with zipfile.ZipFile(cache, 'w') as archive:
        archive.writestr('bedrock_server', b'fixture executable')
        archive.writestr('server.properties', b'online-mode=true\n')
    live = tmp_path / 'steamapps/common/CinterForge/Applications/Linux/Minecraft Bedrock Server'
    live.mkdir(parents=True)
    (live / 'server.properties').write_text('level-name=My World\n')
    destination = tmp_path / 'Builds/Intermediates/CFOS/LinuxKit/Acceptance/Server'
    builder.install_linuxkit_acceptance_server(repo, destination, offline=True)
    assert (destination / 'bedrock_server').is_file()
    assert (destination / 'server.properties').read_text() == 'online-mode=true\n'
    assert (live / 'server.properties').read_text() == 'level-name=My World\n'
    with pytest.raises(RuntimeError, match='Builds/Intermediates'):
        builder.install_linuxkit_acceptance_server(repo, live, offline=True)
