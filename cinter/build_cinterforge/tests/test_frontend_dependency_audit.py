from pathlib import Path
import pytest
from cinter.build_cinterforge.runtime.frontend_dependency_audit import audit, IF_COMPONENTS

def _repo(tmp_path:Path)->Path:
    libs=tmp_path/'CinterForgeWebApp/static/Code/Libs'; libs.mkdir(parents=True)
    for name in IF_COMPONENTS: (libs/name).mkdir(parents=True)
    layouts=tmp_path/'CinterForgeWebApp/layouts'; layouts.mkdir(parents=True)
    (libs/'Havok/runtime.js').write_text('ok')
    (layouts/'index.html').write_text('<script src="./Code/Libs/Havok/runtime.js"></script>')
    return tmp_path

def test_audit_accepts_local_authoritative_lib(tmp_path):
    result=audit(_repo(tmp_path)); assert 'Havok' in result['components']

def test_audit_rejects_remote_executable_tag(tmp_path):
    repo=_repo(tmp_path); (repo/'CinterForgeWebApp/layouts/index.html').write_text('<script src="https://cdn.example/x.js"></script>')
    with pytest.raises(RuntimeError,match='remote URL'): audit(repo)

def test_audit_rejects_browser_runtime_hidden_under_third_party(tmp_path):
    repo=_repo(tmp_path); p=repo/'CinterForgeServer/cinter/ifplayer/third_party/foo/x.js'; p.parent.mkdir(parents=True); p.write_text('x')
    with pytest.raises(RuntimeError,match='outside Libs'): audit(repo)

def test_audit_removes_verified_stale_zmachine_overlay(tmp_path):
    repo=_repo(tmp_path)
    new=repo/'CinterForgeWebApp/static/Code/Libs/ZMachine/dist/index.js'; new.parent.mkdir(parents=True,exist_ok=True); new.write_text('same')
    old=repo/'CinterForgeServer/cinter/ifplayer/third_party/zmachine/dist/index.js'; old.parent.mkdir(parents=True); old.write_text('same')
    audit(repo)
    assert not (repo/'CinterForgeServer/cinter/ifplayer/third_party/zmachine').exists()

def test_audit_refuses_divergent_stale_zmachine_overlay(tmp_path):
    repo=_repo(tmp_path)
    new=repo/'CinterForgeWebApp/static/Code/Libs/ZMachine/dist/index.js'; new.parent.mkdir(parents=True,exist_ok=True); new.write_text('new')
    old=repo/'CinterForgeServer/cinter/ifplayer/third_party/zmachine/dist/index.js'; old.parent.mkdir(parents=True); old.write_text('old')
    with pytest.raises(RuntimeError,match='differs from authoritative'):
        audit(repo)
    assert old.exists()
