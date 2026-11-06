from pathlib import Path
import json
import re
import pytest

ROOT = Path(__file__).resolve().parents[3]
IF_LIBS = ROOT / 'Runtime' / 'Libs'
SHARED_ASSETS = ROOT.parents[2] / 'Builds' / 'Assets'

def _shared_runtime_assets_staged():
    # Complete IFPlayer source/checkpoint drops intentionally do not carry the
    # large shared Builds/InteractiveFiction/Assets runtime.  Only validate those payloads when the
    # two canonical runtime sentinels prove the shared bundle is actually staged.
    return (SHARED_ASSETS / 'Animated/Default/DefaultCharacter.glb').is_file() and (SHARED_ASSETS / 'Worlds/regression_world.gltf').is_file()



def test_rpg_legacy_mobile_input_is_physically_absent():
    source = (ROOT / 'Server/engine/traversal/presentation.py').read_text()
    entrypoint = (ROOT / 'Runtime/Engine/Play/CIFRPGRuntime.js').read_text()
    assert 'CANVASES[1]' not in source
    assert 'src/utils/mobile/joystick.js' not in source
    assert not (ROOT / 'Runtime/Engine/mobileUI.js').exists()
    assert not (ROOT / 'Runtime/Engine/utils/mobile/joystick.js').exists()
    for legacy_name in ['ON_MOBILE', 'CANVASES', 'inputMap', 'MOVEMENT_OVERIDE_MOBILE', 'CURRENT_INTERACT_BUTTON']:
        assert legacy_name not in entrypoint



def test_rpg_removed_terrain_and_competing_input_code_stays_deleted():
    owb = ROOT / 'Runtime' / 'Engine'
    forbidden_paths = [
        owb / 'src/utils/TerrainEditor.js',
        owb / 'src/utils/TerrainEditorBurnDown.js',
        owb / 'src/utils/TerrainEditorOld.js',
        owb / 'src/utils/terrain',
        owb / 'shaders/env/terrain',
        owb / 'src/mobileUI.js',
        owb / 'src/utils/mobile/joystick.js',
    ]
    for path in forbidden_paths:
        assert not path.exists(), path

    camera = (owb / 'Rendering/camera.js').read_text()
    skillbar = (owb / 'Combat/skills/SkillBar.js').read_text()
    remote = (owb / 'NPC/RemotePlayer.js').read_text()
    assert 'addEventListener("keydown"' not in camera
    assert "addEventListener('keydown'" not in camera
    assert 'onKeyboardObservable' not in camera
    assert 'bindKeyboardEvents' not in skillbar
    assert 'setupKeyboardControls' not in remote
    enemy = (owb / 'Character/enemy.js').read_text()
    rpg = (ROOT / 'Runtime/Engine/Player/CIFPlayerRPG.js').read_text()
    assert 'getHeightAtCoordinates' not in enemy
    assert 'setupEnemies(scene, player, terrain' not in enemy
    assert 'const terrain={' not in rpg





def test_shared_assets_bundle_default_character_and_complete_animation_contract():
    if not _shared_runtime_assets_staged(): pytest.skip('complete shared Builds/InteractiveFiction/Assets runtime is not staged in this source-only test environment')
    character = SHARED_ASSETS / 'Animated/Default/DefaultCharacter.glb'
    assets = SHARED_ASSETS / 'Animations/Default'
    manifest_path = assets / 'humanoid_animation_manifest.json'
    assert character.is_file() and character.stat().st_size > 1_000_000
    # The manifest is a shared Builds/InteractiveFiction/Assets dependency, deliberately outside a
    # complete ifplayer/ source drop. Validate its contents when that shared
    # runtime asset is staged in this checkout.
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text())
        assert manifest['schema'] == 'cinterforge.humanoid-animation-contract.v1'
        assert manifest['character']['required_bone'] == 'mixamorig:Hips'
        assert manifest['required_runtime_roles'] == ['Idle','Run','Jump','Roll','Cast','Combo','Attack']
        for role in manifest['required_runtime_roles']:
            row = manifest['animations'][role]
            clip = assets / row['file']
            assert clip.is_file() and clip.stat().st_size > 10_000, (role, clip)


def test_rpg_build_uses_checked_in_test_world_and_existing_navigation_path():
    if not _shared_runtime_assets_staged(): pytest.skip('complete shared Builds/InteractiveFiction/Assets runtime is not staged in this source-only test environment')
    js = (ROOT / 'Runtime/Engine/Player/CIFPlayerRPG.js').read_text()
    world = (ROOT / 'Runtime/Engine/Test/CITestRegressionWorld.js').read_text()
    gltf = SHARED_ASSETS / 'Worlds/regression_world.gltf'
    assert "static sceneName(_mode) { return 'ifplayer'; }" in js
    assert "window.CINTERFORGE_RPG_MOVEMENT_CONTEXT" in js
    assert "Build navigation was not installed through CIPlayerMovement" in js
    assert "regressionWorld.spec?.id!=='cinterforge-rpg-regression-v1'" in js
    assert "source:'Builds/InteractiveFiction/Assets/Worlds/regression_world.gltf'" in js
    assert "navigation:'CIFPlayerInput+CIPlayerMovement'" in js
    assert "assetUrl?.('Worlds/regression_world.gltf')" in world
    assert gltf.is_file() and gltf.stat().st_size > 0






def test_rpg_has_one_physical_gameplay_input_owner():
    input_js = (ROOT / 'Runtime/Engine/Player/CIFPlayerInput.js').read_text()
    movement = (ROOT / 'Runtime/Engine/Player/CIPlayerMovement.js').read_text()
    upstream_movement_path = ROOT / 'Runtime/Engine/movement.js'
    upstream_root = ROOT / 'Runtime/Engine/src'
    assert "static storageKey = 'cinterforge.if.input.v13'" in input_js
    settings = json.loads((ROOT / 'Runtime/Engine/Settings/ifplayer_settings.json').read_text())
    assert settings['input']['default_map_mode'] == 'orbit'
    assert settings['input']['default_rpg_mode'] == 'walk'
    bindings=settings['input']['modes']['walk']
    assert bindings['sneak']['key'] == 'KeyU'
    assert bindings['pick']['key'] == 'KeyV'
    assert bindings['attack_combo']['key'] == 'KeyC'
    assert bindings['heavy_attack']['key'] == 'KeyH'
    assert bindings['toggle_skill_tree']['key'] == 'KeyN'
    assert bindings['chat']['key'] == 'KeyT'
    assert bindings['command']['key'] == 'Slash'
    assert bindings['if_command']['key'] == 'KeyI'
    assert bindings['secondary_action']['mouse'] == 'right'
    assert bindings['look']['mouse'] == 'move'
    assert 'ApplyDefaultBindingsCSV' not in input_js and 'ParseCSV' not in input_js
    assert "add(win,'keydown',down,{capture:true,passive:false})" in input_js
    assert 'body.setLinearVelocity(velocity); // the only live RPG locomotion velocity write' in movement
    physics = (ROOT / 'Runtime/Engine/Rendering/physics.js').read_text()
    # Havok is initialized immediately, but stepping must stay OFF until the
    # asynchronous authored world and static colliders are completely installed.
    assert 'scene.physicsEnabled = false;' in physics
    assert 'dummyAggregate.activateWorldPhysics = function ()' in physics
    assert 'scene.physicsEnabled = true;' in physics
    assert physics.index('scene.physicsEnabled = false;') < physics.index('dummyAggregate.activateWorldPhysics = function ()')
    assert not upstream_movement_path.exists()
    assert 'movement.js' not in ''.join(path.read_text(errors='ignore') for path in upstream_root.rglob('*.js'))
    active_global_key = re.compile(r"(?:window|document)\.addEventListener\((?:'|\")(?:keydown|keyup)(?:'|\")")
    offenders=[]
    for path in upstream_root.rglob('*.js'):
        text=path.read_text()
        if active_global_key.search(text): offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []













def test_retained_rpg_source_has_no_broken_relative_module_imports():
    import re
    source_root=ROOT/'Runtime/Engine/src'
    missing=[]
    pattern=re.compile(r"(?:import\s+(?:[^'\"]+?\s+from\s+)?|import\()\s*['\"]([^'\"]+)['\"]")
    for path in source_root.rglob('*.js'):
        for spec in pattern.findall(path.read_text(errors='ignore')):
            if not spec.startswith('.'):
                continue
            target=(path.parent/spec).resolve()
            candidates=[target] if target.suffix else [target,target.with_suffix('.js'),target/'index.js']
            if not any(candidate.exists() for candidate in candidates):
                missing.append((str(path.relative_to(source_root)),spec))
    assert missing == []


def test_rpg_enemy_is_source_owned_and_has_no_terrain_or_server_recast_patch():
    server = (ROOT / 'Server/engine/traversal/presentation.py').read_text()
    enemy = (ROOT / 'Runtime/Engine/Character/enemy.js').read_text()
    rpg = (ROOT / 'Runtime/Engine/Player/CIFPlayerRPG.js').read_text()
    assert 'const recastPathing = false;' in enemy
    assert 'setupEnemies(scene, player, terrain' not in enemy
    assert 'getHeightAtCoordinates' not in enemy
    assert 'addRandomMovement(enemy, scene, terrain)' not in enemy
    assert 'const terrain={' not in rpg
    assert 'if rel_posix == "character/enemy.js":' not in server
    assert 'recast_marker' not in server
    assert 'Open World Builder enemy Recast marker missing' not in server



def test_rpg_served_js_does_not_advertise_unshipped_source_maps():
    server = (ROOT / 'Server/engine/traversal/presentation.py').read_text()
    assert 'sourceMappingURL=' in server
    assert 'optional' in server and 'source-map files' in server
    assert 're.sub(r"(?m)^\\s*//[#@]\\s*sourceMappingURL=' in server





def test_rpg_missing_source_map_requests_are_quiet_204s():
    server = (ROOT / 'Server/engine/traversal/presentation.py').read_text()
    assert 'if rel.suffix.casefold() == ".map" and not asset_path.is_file():' in server
    assert 'self.send_response(204)' in server








def test_projectile_editor_has_no_missing_owb_texture_dependencies():
    projectile = (ROOT / 'Authoring/editors/ProjectileEditor.html').read_text()
    assert 'createEffectTexture' in projectile
    assert 'createTrailTexture' in projectile
    assert '/assets/textures/effects/spelltrail.png' not in projectile
    assert '/assets/textures/effects/spell.png' not in projectile
    assert '/assets/textures/effects/flare.png' not in projectile


def test_generic_terrain_editor_code_is_physically_absent():
    owb = ROOT / 'Runtime' / 'Engine'
    assert not (owb / 'src/utils').exists(), 'legacy src/utils classification must stay gone'
    for relative in [
        'src/TerrainEditor.js',
        'src/TerrainEditorBurnDown.js',
        'src/TerrainEditorOld.js',
        'src/terrain',
        'src/action-menu',
        'shaders/env',
    ]:
        assert not (owb / relative).exists(), f'stale generic OWB terrain/editor path remains: {relative}'
    corpus = '\n'.join(
        p.read_text(errors='replace')
        for folder in ['Character','Combat','NPC','Rendering']
        for p in (ROOT / 'Runtime' / 'Engine' / folder).rglob('*.js')
    )
    assert 'TERRAIN_EDITOR' not in corpus
    assert 'TerrainEditor' not in corpus
    assert 'terrain' not in corpus.lower()




def test_retained_standalone_editor_local_dependencies_physically_exist():
    import re
    owb = ROOT / 'Runtime' / 'Engine'
    missing = []
    for editor in (owb / 'editors').glob('*.html'):
        text = editor.read_text()
        specs = set(re.findall(r'(?:src=["\']|from\s+["\']|import\s*\(["\'])(/(?:lib|src|data|shaders)/[^"\']+)', text))
        for spec in specs:
            clean = spec.split('?', 1)[0]
            target = owb / clean.lstrip('/')
            if not target.exists():
                missing.append((editor.name, clean))
    assert missing == []


def test_retained_owb_source_has_no_remote_demo_or_debug_dependencies():
    source = ROOT / 'Runtime' / 'Engine'
    authored = ['Character','Combat','NPC','Rendering']
    corpus = '\n'.join(
        p.read_text(errors='replace')
        for folder in authored
        for p in (source / folder).rglob('*.js')
    ) + '\n' + (source / 'Play' / 'CIFRPGRuntime.js').read_text(errors='replace')
    assert 'cdn.jsdelivr.net' not in corpus
    assert 'raw.githubusercontent.com/RaggarDK' not in corpus
    assert 'createAnimationOverrideUI' not in corpus
    assert 'concept-to-model' not in corpus



def test_shared_asset_handler_rejects_obsolete_rpg_namespace_instead_of_rewriting_it():
    server = (ROOT / 'Server/engine/traversal/presentation.py').read_text()
    assert 'while rel_text.casefold().startswith("rpg/")' not in server
    assert 'legacy.startswith("util/ui/")' not in server


def test_retained_owb_urls_use_only_canonical_rpg_and_shared_asset_namespaces():
    owb = ROOT / 'Runtime' / 'Engine'
    files = list((owb / 'src').rglob('*.js')) + list((owb / 'editors').glob('*.html'))
    stale = []
    stale_patterns = [
        r'[\"\']/src/',
        r'[\"\']/lib/',
        r'[\"\']/data/',
        r'[\"\']/editors/',
        r'/assets/',
        r'\./assets/',
        r'\.\./assets/',
        r'/Assets/RPG/',
        r'\.\./\.\./\.\./shaders/',
    ]
    combined = re.compile('|'.join(stale_patterns))
    for path in files:
        text = path.read_text(errors='ignore')
        for line_no, line in enumerate(text.splitlines(), 1):
            if combined.search(line):
                stale.append((str(path.relative_to(owb)), line_no, line.strip()))
    assert stale == []


def test_retained_owb_explicit_rpg_urls_resolve_to_real_files():
    owb = ROOT / 'Runtime' / 'Engine'
    files = list((owb / 'src').rglob('*.js')) + list((owb / 'editors').glob('*.html'))
    missing = []
    url_pattern = re.compile(r'''["'](/rpg/[^"']+)["']''')
    for path in files:
        text = path.read_text(errors='ignore')
        for url in url_pattern.findall(text):
            clean = url.split('?', 1)[0].split('#', 1)[0]
            relative = clean.removeprefix('/rpg/')
            
            if relative.startswith('lib/'):
                    target = IF_LIBS / relative.removeprefix('lib/')
            else:
                target = owb / relative
            if target.exists():
                continue
            if Path(str(target) + '.vertex.fx').is_file() and Path(str(target) + '.fragment.fx').is_file():
                continue
            missing.append((str(path.relative_to(owb)), url))
    assert missing == []


def test_retained_owb_explicit_shared_asset_urls_are_canonical():
    owb = ROOT / 'Runtime' / 'Engine'
    files = list(owb.rglob('*.js')) + list((owb / 'editors').glob('*.html'))
    url_pattern = re.compile(r'''["'](/Assets/[^"']+)["']''')
    urls=[]
    for path in files:
        if '/lib/' in path.as_posix():
            continue
        urls.extend(url_pattern.findall(path.read_text(errors='ignore')))
    assert urls
    assert all(url.startswith('/Assets/') and '/RPG/' not in url for url in urls)

def test_retained_owb_editor_html_script_and_module_urls_are_absolute_and_resolve():
    owb = ROOT / 'Runtime' / 'Engine'
    missing = []
    relative = []
    attr_pattern = re.compile(r'''(?:src|href)=["']([^"']+)["']''')
    import_pattern = re.compile(r'''(?:from\s+|import\s*\()["']([^"']+)["']''')
    for path in (owb / 'editors').glob('*.html'):
        text = path.read_text(errors='ignore')
        specs = attr_pattern.findall(text) + import_pattern.findall(text)
        for spec in specs:
            if spec.startswith(('data:', 'blob:', 'http://', 'https://', '#')):
                continue
            if spec.startswith('/rpg/'):
                r = spec.split('?', 1)[0].removeprefix('/rpg/')
                if r.startswith('lib/'):
                        target = IF_LIBS / r.removeprefix('lib/')
                else:
                    target = owb / r
                if not target.exists():
                    missing.append((path.name, spec))
            elif spec.startswith('/Assets/'):
                target = SHARED_ASSETS / spec.split('?', 1)[0].removeprefix('/Assets/')
                if not target.exists():
                    missing.append((path.name, spec))
            elif spec.startswith('.'):
                target = (path.parent / spec.split('?', 1)[0]).resolve()
                if not target.exists():
                    missing.append((path.name, spec))
            else:
                relative.append((path.name, spec))
    assert relative == []
    assert missing == []


def test_all_authored_rpg_and_shared_asset_paths_resolve_against_current_trees():
    if not _shared_runtime_assets_staged(): pytest.skip('complete shared Builds/InteractiveFiction/Assets runtime is not staged in this source-only test environment')
    import re

    owb = ROOT / 'Runtime' / 'Engine'
    scan_roots = [owb, ROOT / 'presentation']
    authored = []
    for scan_root in scan_roots:
        authored.extend(
            path for path in scan_root.rglob('*')
            if path.is_file()
            and path.suffix.casefold() in {'.js', '.html', '.css'}
            and 'lib' not in path.parts
        )

    failures = []
    for path in authored:
        text = path.read_text(errors='ignore')
        source = path.relative_to(ROOT).as_posix()

        asset_refs = []
        asset_refs.extend(
            match.group(1).split('?', 1)[0].split('#', 1)[0].removeprefix('/Assets/')
            for match in re.finditer(r'[\"\'`](/Assets/[^\"\'`\r\n]+)[\"\'`]', text)
            if '${' not in match.group(1)
        )
        asset_refs.extend(
            re.sub(r'^/?Assets/', '', match.group(1).split('?', 1)[0].split('#', 1)[0], flags=re.I).lstrip('/')
            for match in re.finditer(r'\bassetUrl\s*\(\s*[\"\'`]([^\"\'`\r\n]+)[\"\'`]\s*\)', text)
            if '${' not in match.group(1)
        )
        for relative in asset_refs:
            if not (SHARED_ASSETS / relative).exists():
                failures.append(f'{source}: /Assets/{relative}')

        # modelLoader.loadModels() always resolves these names under Builds/InteractiveFiction/Assets.
        for block in re.finditer(r'loadModels\s*\([^,]+,\s*\[(.*?)\]\s*\)', text, re.S):
            for match in re.finditer(r'[\"\']([^\"\']+\.(?:glb|gltf))[\"\']', block.group(1), re.I):
                relative = match.group(1).lstrip('/')
                if not (SHARED_ASSETS / relative).exists():
                    failures.append(f'{source}: loadModels -> /Assets/{relative}')

        for match in re.finditer(r'[\"\'`](/rpg/[^\"\'`\r\n]+)[\"\'`]', text):
            relative = match.group(1).split('?', 1)[0].split('#', 1)[0].removeprefix('/rpg/')
            if '${' in relative:
                continue
            
            if relative.startswith('lib/'):
                    target = IF_LIBS / relative.removeprefix('lib/')
            else:
                target = owb / relative
            if target.exists():
                continue
            # Babylon shader URLs intentionally name the extensionless base.
            if target.with_suffix('.vertex.fx').is_file() and target.with_suffix('.fragment.fx').is_file():
                continue
            failures.append(f'{source}: /rpg/{relative}')

    assert failures == [], 'Unresolved authored IFPlayer paths:\n' + '\n'.join(sorted(set(failures)))


def test_single_server_source_owned_routes_share_authoritative_ifplayer_root():
    server = (ROOT / 'Server/engine/traversal/presentation.py').read_text()
    assert 'ancestor.name == "ifplayer"' in server
    assert 'rpg_root = ifplayer_source_root / "CIF"' in server
    assert 'asset_path = ifplayer_source_root / "Media" / "agents" / portrait_name' in server
    assert 'source_file.parents[1]' not in server


def test_checked_in_story_asset_paths_resolve_against_real_shared_asset_tree():
    if not _shared_runtime_assets_staged(): pytest.skip('complete shared Builds/InteractiveFiction/Assets runtime is not staged in this source-only test environment')
    failures = []
    for path in (ROOT / 'data').rglob('*.json'):
        payload = json.loads(path.read_text())
        def visit(value):
            if isinstance(value, dict):
                for child in value.values():
                    visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)
            elif isinstance(value, str) and value.startswith('Builds/InteractiveFiction/Assets/'):
                relative = value.removeprefix('Builds/InteractiveFiction/Assets/')
                if not (SHARED_ASSETS / relative).exists():
                    failures.append(f'{path.relative_to(ROOT)}: {value}')
        visit(payload)
    assert failures == [], 'Unresolved checked-in story asset paths:\n' + '\n'.join(sorted(set(failures)))












def test_new_scene_replaces_stale_player_visibility_cache():
    movement = (ROOT / 'Runtime/Engine/Player/CIPlayerMovement.js').read_text()
    physics = (ROOT / 'Runtime/Engine/Rendering/physics.js').read_text()
    assert "window.CINTERFORGE_RPG_PLAYER_VISUAL_STATE=visualNodes.map" in movement
    assert "window.CINTERFORGE_RPG_HERO_HIDDEN=false" in movement
    assert "The previous scene may have been disposed while first person was active" in movement
    assert "dummyPhysicsRoot.visibility = 1.0" in physics
    assert "dummyPhysicsMaterial.alpha = 0.0" in physics






def test_gameplay_player_uses_imported_visual_nodes_and_preserves_upright_basis():
    owb = (ROOT / 'Runtime/Engine/Play/CIFRPGRuntime.js').read_text()
    movement = (ROOT / 'Runtime/Engine/Player/CIPlayerMovement.js').read_text()
    assert "playerVisualNodes:[...(characterResult.meshes||[]),...(characterResult.transformNodes||[])]" in owb
    assert "for (const node of (playerVisualNodes || []))" in movement
    assert "heroBaseRotation" in movement
    assert "RotationYawPitchRoll(angle, 0, 0)" in movement
    assert "RotationYawPitchRoll(angle + Math.PI, 0, 0)" not in movement









def test_agent_portrait_source_uses_fixed9_media_directory():
    visualization = (ROOT / 'Server/engine/visualization.py').read_text()
    assert 'parent.parent.parent / "Media" / "agents"' in visualization
    assert 'parent.parent / "media"' not in visualization
    assert (ROOT / 'Media/agents/player.png').is_file()


def test_presentation_agent_routes_use_fixed9_media_directory():
    presentation = (ROOT / 'Server/engine/traversal/presentation.py').read_text()
    assert 'ifplayer_source_root / "Media" / "agents" / "player.png"' in presentation
    assert 'ifplayer_source_root / "Media" / "agents" / portrait_name' in presentation
    assert 'ifplayer_source_root / "media" / "agents"' not in presentation
