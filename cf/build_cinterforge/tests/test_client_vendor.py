import json, zipfile
from pathlib import Path
from cf.build_cinterforge.runtime.client_vendor import build_all, install_tool, vendor_root

def _tool(repo, name, manifest, required):
 r=repo/'Builds/InteractiveFiction'/name; w=r/'Web'; w.mkdir(parents=True)
 for rel,data in required.items():
  p=w/rel; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(data)
 (w/'junk.js.map').write_bytes(b'x'*1000)
 (r/manifest).write_text(json.dumps({'commit':'abc','version':'1','repository':'x','ref':'v1','schema':'x'}))

def test_vendor_archives_finished_web_and_excludes_maps(tmp_path):
 repo=tmp_path
 _tool(repo,'Blockbench','blockbench.json',{'index.html':b'<html>', 'dist/bundle.js':b'bb'})
 _tool(repo,'CodeOSS','codeoss.json',{'out/vs/code/browser/workbench/workbench.html':b'<html>', 'product.json':b'{}'})
 (repo/'CinterForgeWebApp/static/Code/Libs').mkdir(parents=True)
 result=build_all(repo)
 assert {r['tool'] for r in result['tools']} == {'Blockbench','CodeOSS'}
 for name in ('Blockbench','CodeOSS'):
  a=vendor_root(repo)/f'{name}.cflib'
  with zipfile.ZipFile(a) as z: assert 'junk.js.map' not in z.namelist()
 shutil_target=repo/'Builds/InteractiveFiction/Blockbench/Web'
 import shutil; shutil.rmtree(shutil_target)
 install_tool(repo,'Blockbench')
 assert (shutil_target/'dist/bundle.js').read_bytes()==b'bb'

def test_legal_bundle_groups_real_license_text_and_writes_summary(tmp_path, monkeypatch):
 from cf.build_cinterforge.common import legal_bundle
 monkeypatch.setattr(legal_bundle, "cinterforgeBuildsRootPath", lambda _repo: tmp_path/"Builds")
 collect = legal_bundle.collect
 p=tmp_path/'Builds/InteractiveFiction/Thing/LICENSE'; p.parent.mkdir(parents=True); p.write_text('Permission is hereby granted, free of charge, to any person obtaining a copy')
 result=collect(tmp_path)
 root=tmp_path/'Builds/Legal/Generated/InteractiveFiction'
 assert result['licenses'][0]['license_type']=='MIT'
 assert (root/'SUMMARY.md').is_file()
 assert list((root/'MIT').iterdir())
 assert (root/'MIT'/'Thing — MIT License.txt').is_file()
 summary=(root/'SUMMARY.md').read_text()
 assert '| Thing |' in summary
 assert 'Thing' in summary and 'MIT License' in summary
 assert not any('-' + ('0'*12) in q.name for q in (root/'MIT').iterdir())

def test_vendor_writes_requirements_for_every_lib_without_duplicate_legal(tmp_path):
 repo=tmp_path
 _tool(repo,'Blockbench','blockbench.json',{'index.html':b'<html>', 'dist/bundle.js':b'bb'})
 _tool(repo,'CodeOSS','codeoss.json',{'out/vs/code/browser/workbench/workbench.html':b'<html>', 'product.json':b'{}'})
 libs=repo/'CinterForgeWebApp/static/Code/Libs'; (libs/'LegacyThing').mkdir(parents=True); (libs/'LegacyThing/x.js').write_bytes(b'legacy')
 (libs/'Legal/MIT').mkdir(parents=True); (libs/'Legal/SUMMARY.md').write_text('legal'); (libs/'Legal/MIT/LICENSE').write_text('license')
 result=build_all(repo)
 root=vendor_root(repo)
 req=(repo/'CinterForgeWebApp/static/Code/Libs/REQUIREMENTS.md').read_text()
 assert '| Blockbench | 1 |' in req
 assert '| CodeOSS | 1 |' in req
 assert '| LegacyThing | content pin |' in req
 assert not (root/'Legal').exists()


def test_legal_collision_names_are_human_readable_and_single_source(tmp_path, monkeypatch):
 from cf.build_cinterforge.common import legal_bundle
 monkeypatch.setattr(legal_bundle, "cinterforgeBuildsRootPath", lambda _repo: tmp_path/"Builds")
 collect = legal_bundle.collect
 root=tmp_path/'Builds/InteractiveFiction/Thing'; root.mkdir(parents=True)
 (root/'LICENSE').write_text('Permission is hereby granted, free of charge, to any person obtaining a copy')
 (root/'NOTICE').write_text('Different custom notice text')
 collect(tmp_path)
 legal=tmp_path/'Builds/Legal/Generated/InteractiveFiction'
 names=[p.name for p in legal.rglob('*') if p.is_file()]
 assert not any(__import__('re').search(r'[0-9a-f]{8,}', n, __import__('re').I) for n in names)
 assert (legal/'MIT/Thing — MIT License.txt').is_file()
 assert (legal/'Custom-Other/Thing — Custom - Other Legal Terms.txt').is_file()
 vendor=tmp_path/'CinterForgeWebApp/static/Code/Libs/CinterForgeVendor/Legal'
 assert not vendor.exists()

def test_generated_legal_preserves_moved_root_documents(tmp_path, monkeypatch):
 from cf.build_cinterforge.common import legal_bundle
 monkeypatch.setattr(legal_bundle, "cinterforgeBuildsRootPath", lambda _repo: tmp_path/"Builds")
 root = tmp_path/'Builds/Legal'
 root.mkdir(parents=True)
 (root/'Manual-Terms.txt').write_text('This document is preserved verbatim')
 source = tmp_path/'Builds/InteractiveFiction/Thing/LICENSE'
 source.parent.mkdir(parents=True)
 source.write_text('Permission is hereby granted, free of charge, to any person obtaining a copy')
 legal_bundle.collect(tmp_path)
 assert (root/'Manual-Terms.txt').read_text() == 'This document is preserved verbatim'
 assert (root/'Generated/InteractiveFiction/SUMMARY.md').is_file()
 assert not (tmp_path/'CinterForgeWebApp/static/Code/Libs/Legal').exists()

def test_requirements_exposes_every_if_runtime_file_including_havok(tmp_path):
 repo=tmp_path
 _tool(repo,'Blockbench','blockbench.json',{'index.html':b'<html>', 'dist/bundle.js':b'bb'})
 _tool(repo,'CodeOSS','codeoss.json',{'out/vs/code/browser/workbench/workbench.html':b'<html>', 'product.json':b'{}'})
 libs=repo/'CinterForgeWebApp/static/Code/Libs'; libs.mkdir(parents=True)
 (libs/'Havok').mkdir(parents=True,exist_ok=True); (libs/'Havok'/'HavokPhysics_umd.js').write_bytes(b'havok-js'); (libs/'Havok'/'HavokPhysics.wasm').write_bytes(b'havok-wasm'); (libs/'Graphviz/dist').mkdir(parents=True); (libs/'Graphviz'/'dist/viz.js').write_bytes(b'viz'); (libs/'Graphviz'/'package.json').write_bytes(b'{}'); (libs/'Bocfel').mkdir(); (libs/'Bocfel'/'asyncglk.js').write_bytes(b'g'); (libs/'Bocfel'/'bocfel.js').write_bytes(b'b'); (libs/'Bocfel'/'bocfel.wasm').write_bytes(b'w'); (libs/'Colyseus').mkdir(); (libs/'Colyseus'/'colyseus.js').write_bytes(b'c'); (libs/'ZMachine').mkdir(); (libs/'ZMachine'/'package.json').write_bytes(b'{"name":"zmachine","version":"0.3.2"}'); (libs/'PEP').mkdir(); (libs/'PEP'/'pep.js').write_bytes(b'pep'); (libs/'Vue').mkdir(); (libs/'Vue'/'vue.global.prod.min.js').write_bytes(b'vue'); (libs/'LilGUI').mkdir(); (libs/'LilGUI'/'lil-gui.umd.min.js').write_bytes(b'lil'); (libs/'MSDF-Text/fontAssets').mkdir(parents=True); [(libs/x).write_bytes(b'x') for x in ['MSDF-Text/babylon-msdf-text.es.js','MSDF-Text/MSDF-text-single.js','MSDF-Text/fontAssets/abel-regular.json','MSDF-Text/fontAssets/roboto-regular.png','MSDF-Text/fontAssets/roboto-regular.json','MSDF-Text/fontAssets/abel-regular.png']]
 build_all(repo)
 req=(repo/'CinterForgeWebApp/static/Code/Libs/REQUIREMENTS.md').read_text()
 assert req.count('| Havok | content pin |') == 2
 assert 'HavokPhysics_umd.js' in req
 assert 'HavokPhysics.wasm' in req
 assert '| PEP | content pin |' in req and 'PEP/pep.js' in req

def test_external_frontend_producers_consolidate_into_normal_libs(tmp_path):
 from cf.build_cinterforge.runtime.external_frontend_libs import sync
 repo=tmp_path; builds=repo/'Builds/InteractiveFiction'
 files={
  'GraphViz/Web/dist/viz.js':b'viz','GraphViz/Web/package.json':b'{"name":"@viz-js/viz","version":"3.30.0"}',
  'Bocfel/Web/asyncglk.js':b'glk','Bocfel/Web/bocfel.js':b'boc','Bocfel/Web/bocfel.wasm':b'wasm',
  'Collaboration/browser/colyseus.js':b'colyseus',
 }
 for rel,data in files.items(): p=builds/rel; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(data)
 result=sync(repo)
 libs=repo/'CinterForgeWebApp/static/Code/Libs'
 assert (libs/'Graphviz/dist/viz.js').read_bytes()==b'viz'
 assert (libs/'Bocfel/bocfel.wasm').read_bytes()==b'wasm'
 assert (libs/'Colyseus/colyseus.js').read_bytes()==b'colyseus'
 assert set(result['components'])=={'Graphviz','Bocfel','Colyseus'}

def test_ifplayer_runtime_subset_is_generated_only_from_authoritative_libs(tmp_path):
    from cf.build_cinterforge.runtime.external_frontend_libs import sync_ifplayer_runtime
    repo=tmp_path
    libs=repo/'CinterForgeWebApp/static/Code/Libs'
    files={
      'Graphviz/dist/viz.js':b'viz','Graphviz/package.json':b'{}',
      'Bocfel/asyncglk.js':b'a','Bocfel/bocfel.js':b'b','Bocfel/bocfel.wasm':b'w',
      'Colyseus/colyseus.js':b'c','ZMachine/dist/index.js':b'z','ZMachine/package.json':b'{}',
      'MSDF-Text/MSDF-text-single.js':b'm','Babylon/9.26.1/babylon.js':b'babylon',
      'Havok/HavokPhysics_umd.js':b'hj','Havok/HavokPhysics.wasm':b'hw',
      'PEP/pep.js':b'p','Vue/vue.global.prod.min.js':b'v','LilGUI/lil-gui.umd.min.js':b'l',
      'AuthoringOnly/editor.js':b'NO',
    }
    for rel,data in files.items():
        p=libs/rel; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(data)
    dest=repo/'CinterForgeServer/cf/ifplayer/Runtime/Libs'
    dest.mkdir(parents=True); (dest/'stale.js').write_bytes(b'stale')
    result=sync_ifplayer_runtime(repo)
    assert result['files'] == 15
    assert (dest/'Graphviz/dist/viz.js').read_bytes()==b'viz'
    assert (dest/'vendor/babylon/9.26.1/babylon.js').read_bytes()==b'babylon'
    assert (dest/'HavokPhysics_umd.js').read_bytes()==b'hj'
    assert not (dest/'stale.js').exists()
    assert not (dest/'AuthoringOnly').exists()
