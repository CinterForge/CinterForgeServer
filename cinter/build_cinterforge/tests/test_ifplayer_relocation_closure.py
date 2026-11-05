from pathlib import Path
import ast,re

REPO=Path(__file__).resolve().parents[3]
IFP=REPO/'CinterForgeServer/cinter/ifplayer'

def test_browser_local_import_closure():
    errors=[]
    for base in (IFP/'Engine',IFP/'Authoring'):
        for path in base.rglob('*.js'):
            text=path.read_text(encoding='utf-8',errors='ignore')
            for pattern in (r'\bfrom\s+["\']([^"\']+)["\']',r'\bimport\s*["\']([^"\']+)["\']',r'\bimport\(\s*["\']([^"\']+)["\']\s*\)'):
                for match in re.finditer(pattern,text):
                    spec=match.group(1)
                    if spec.startswith('/') and not spec.startswith('//'):
                        errors.append(f'{path.relative_to(IFP)}: root-absolute import {spec}')
                    elif spec.startswith('.'):
                        target=(path.parent/spec.split('?',1)[0].split('#',1)[0]).resolve()
                        if not target.is_file(): errors.append(f'{path.relative_to(IFP)}: missing import {spec}')
    assert not errors,'\n'.join(errors)

def test_html_local_resource_closure():
    errors=[]
    for name in ('ifplayer.html','ifeditor.html'):
        text=(IFP/name).read_text(encoding='utf-8')
        for match in re.finditer(r'(?:src|href)=["\']([^"\']+)["\']',text):
            spec=match.group(1)
            if spec.startswith(('http:','https:','data:','about:','#')): continue
            if spec.startswith('/'): errors.append(f'{name}: root-absolute resource {spec}'); continue
            target=IFP/spec.split('?',1)[0].split('#',1)[0]
            if not target.is_file(): errors.append(f'{name}: missing resource {spec}')
    assert not errors,'\n'.join(errors)

def test_server_python_import_relocation_closure():
    errors=[]
    for path in (IFP/'Server').rglob('*.py'):
        if 'tests' in path.parts: continue
        tree=ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node,ast.ImportFrom):
                if node.level:
                    base=path.parent
                    for _ in range(node.level-1): base=base.parent
                    if node.module:
                        target=base.joinpath(*node.module.split('.'))
                        if not (target.with_suffix('.py').is_file() or (target/'common/__init__.py').is_file()):
                            errors.append(f'{path.relative_to(IFP)}:{node.lineno}: unresolved {"."*node.level}{node.module}')
                elif node.module and node.module.startswith('cinter.ifplayer.'):
                    target=IFP.joinpath(*node.module.split('.')[2:])
                    if not (target.with_suffix('.py').is_file() or (target/'common/__init__.py').is_file()): errors.append(f'{path.relative_to(IFP)}:{node.lineno}: unresolved {node.module}')
    assert not errors,'\n'.join(errors)

def test_no_pre_reorganization_production_imports():
    forbidden=('cinter.ifplayer.maintenance','cinter.ifplayer.blockbench_install','cinter.ifplayer.bocfel_wasm_install','cinter.ifplayer.codeoss_install','cinter.ifplayer.Runtime.runtime_staging','cinter.ifplayer.Engine.data','cinter.ifplayer.Engine.puzzles')
    errors=[]
    for path in (IFP/'Server').rglob('*.py'):
        if 'tests' in path.parts: continue
        text=path.read_text(encoding='utf-8')
        for token in forbidden:
            if token in text: errors.append(f'{path.relative_to(IFP)}: {token}')
    assert not errors,'\n'.join(errors)

def test_player_source_resources_have_organized_owners():
    for rel in ('Engine/settings/ifplayer_settings.json','Engine/settings/viewer.json','Media/agents/player.png','Media/agents/agatha.png','Media/agents/perot.png','Media/agents/holmes.png','Media/agents/watson.png','Authoring/codeoss_extension/package.json','Authoring/codeoss_extension/extension.js','Authoring/blockbench/cinterforge_bridge.js'):
        assert (IFP/rel).is_file(),rel
