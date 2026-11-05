from pathlib import Path
import importlib.util

HERE=Path(__file__).resolve().parent.parent
spec=importlib.util.spec_from_file_location('publish_if_story_game_tested',HERE/'interactiveFiction/publish_if_story_game.py')
p=importlib.util.module_from_spec(spec); spec.loader.exec_module(p)

def test_publish_one_game_does_not_require_or_publish_local_assets(monkeypatch,tmp_path):
    game=tmp_path/'Builds/InteractiveFiction/Projects/STORY-Dracula/Play'; game.mkdir(parents=True)
    (game/'index.html').write_text("<script>const asset='https://cdn.example/assets/Objects/Missing/Missing.glb'</script>")
    sync=tmp_path/'CinterForgeServer/cinter/build_cinterforge/publishing/cloudflare_r2_sync.py'; sync.parent.mkdir(parents=True); sync.write_text('')
    cfg=tmp_path/'config.json'; cfg.write_text('{"providers":{"cloudflare_r2_usdz":{"public_base_url":"https://cdn.example"}}}')
    calls=[]; monkeypatch.setattr(p.subprocess,'run',lambda argv,**kw:calls.append((argv,kw)))
    url=p.publish(tmp_path,'STORY-Dracula',config=cfg)
    assert url=='https://cdn.example/interactive-fiction/games/STORY-Dracula/index.html'
    assert len(calls)==1
    argv=calls[0][0]
    assert '--prefix' in argv and argv[argv.index('--prefix')+1]=='interactive-fiction/games/STORY-Dracula'
    assert 'assets' not in argv[argv.index('--prefix')+1]

def test_publish_rejects_assets_leaked_into_game(tmp_path):
    game=tmp_path/'Builds/InteractiveFiction/Projects/STORY-X/Play'; game.mkdir(parents=True)
    (game/'index.html').write_text('x'); (game/'Assets').mkdir()
    try: p.publish(tmp_path,'STORY-X',config=tmp_path/'missing.json')
    except RuntimeError as e: assert 'shared Assets leaked' in str(e)
    else: raise AssertionError('expected rejection')
