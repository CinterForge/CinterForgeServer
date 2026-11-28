"""Server-owned standalone display commands, using the existing IO protocol.

Launched by the Minecraft host using its verified RuntimeEnv. Only the display
queue, server-owned Java inventory, and IF title cache are available here.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import tempfile
import threading
import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen

# RuntimeEnv uses -I; import only the explicitly staged, manifest-verified
# sibling payload, not an ambient checkout or site customization.
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from CinterForgeBedrockMap import DisplayMaps, MAP_ACTIONS, LAYERS, DEFAULT_LAYERS
from if_runtime import ZMachineHeadless

SIZES = {(w*128,h*128) for w in range(1,8) for h in range(1,5)}
LIMIT = 32 * 1024 * 1024


def catalog(path):
    doc = json.loads(path.read_text('utf-8'))
    if doc.get('schema') != 'cinterforge.terminal.external-if-titles.v1' or len(doc.get('titles', [])) != 16:
        raise ValueError('Invalid existing IF title catalog')
    entries = {}
    for item in doc['titles']:
        name = item['file']; command = item['command']; url = urlparse(item['url'])
        if (not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_-]*\.(?:z3|z5|z8|zblorb)', name) or
                not re.fullmatch(r'[a-z0-9]+', command) or command in entries or
                url.scheme != 'https' or not url.netloc or url.username or url.password or
                not url.path.endswith('/' + name) or not isinstance(item['title'], str)):
            raise ValueError('Invalid existing IF title entry')
        entries[command] = item
    return entries


def safe_file(path):
    return path.is_file() and not any(p.is_symlink() for p in (path, *path.parents))


def story_valid(path):
    if not safe_file(path) or not 64 <= path.stat().st_size <= LIMIT:
        raise ValueError('Invalid story file: ' + path.name)
    with path.open('rb') as stream:
        head = stream.read(16)
    if path.suffix == '.zblorb':
        if head[:4] != b'FORM' or head[8:12] != b'IFRS':
            raise ValueError('Invalid ZBlorb story')
    elif head[0] not in (3,5,8):
        raise ValueError('Invalid Z-machine story')


def acquire_story(cache, item):
    # Existing Terminal catalog and direct upstream acquisition contract. No
    # story binaries are distributed with Server or CraftMaster.
    path = cache / Path(item['file']).stem / item['file']
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Linked story installation path')
    if path.exists():
        story_valid(path)
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with urlopen(Request(item['url'], headers={'User-Agent':'CinterForgeTerminal/1.0'}), timeout=30) as response:
            if getattr(response, 'status', 200) != 200 or urlparse(response.geturl()).scheme != 'https':
                raise ValueError('Unexpected story download response')
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix='download-', suffix=path.suffix, delete=False) as stream:
                pending = Path(stream.name); total = 0
                while True:
                    chunk = response.read(65536)
                    if not chunk: break
                    total += len(chunk)
                    if total > LIMIT: raise ValueError('Story exceeds 32 MiB')
                    stream.write(chunk)
        story_valid(pending)
        os.replace(pending, path)
        return path
    finally:
        if pending is not None: pending.unlink(missing_ok=True)


class MapWorlds:
    def __init__(self, inventory, current):
        self.worlds = {r['id']: r for r in inventory['worlds'] if r['edition'] == 'java'}
        self.current = current

    def find_java_world(self, name):
        if not name: return self.worlds.get(self.current)
        matches = [r for r in self.worlds.values() if name.casefold() in
                   (r['id'].casefold(), r['name'].casefold(), Path(r['path']).name.casefold())]
        if len(matches) > 1: raise ValueError('Ambiguous Java world; specify its folder name')
        return matches[0] if matches else None

    def craftmaster_output_root(self, world):
        path = Path(world['path'])
        root = path / 'CinterForge'
        if not safe_file(path/'level.dat') or any(p.is_symlink() for p in (root, *root.parents)):
            raise ValueError('Unsafe or missing Java world')
        return root


class DisplayHost:
    def __init__(self, io, inventory, current, stories, town_names=None):
        self.io, self.stories = io, stories
        self.titles = catalog(ROOT/'if_titles.json')
        self.worlds = MapWorlds(inventory, current)
        self.maps = DisplayMaps(self.worlds, io, town_names=town_names, dialog_controls=True)
        self.fiction = {}
        self.story_keys = {}

    def state_path(self, screen):
        return self.io / (screen + '.state.json')

    def read_state(self, screen):
        path = self.state_path(screen)
        if not path.exists(): return {'mode':'terminal'}
        if not safe_file(path) or path.stat().st_size > 8192:
            raise ValueError('Invalid saved Terminal state')
        record = json.loads(path.read_text('utf-8'))
        if not isinstance(record,dict) or record.get('mode') not in ('terminal','map','if'):
            raise ValueError('Invalid saved Terminal mode')
        return record

    def persist(self, screen):
        record = {'mode':'terminal'}
        if screen in self.maps.active:
            state = self.maps.active[screen]
            record = {'mode':'map','world':state['world']['id'],'size':list(state['size']),
                      'dimension':state['dimension'],'view':state['view'],'layers':state['layers'],'list_pages':state['list_pages']}
        elif screen in self.fiction:
            record = {'mode':'if','story':self.story_keys[screen]}
        path = self.state_path(screen)
        raw = json.dumps(record,separators=(',',':'))
        if path.exists():
            if not safe_file(path): raise ValueError('Unsafe Terminal state path')
            if path.read_text('utf-8') == raw: return
        pending = path.with_suffix('.tmp')
        if pending.is_symlink(): raise ValueError('Unsafe Terminal state temporary path')
        pending.write_text(raw,encoding='utf-8'); pending.replace(path)

    def start_story(self, screen, key):
        if len(self.fiction)>=8: raise RuntimeError('Maximum in-world story sessions reached')
        story=acquire_story(self.stories,self.titles[key])
        save=self.stories.parent/'Saves'/story.stem/'Bedrock'/screen/'autosave.conv.json'
        vm=ZMachineHeadless(story,ROOT,save)
        if vm.finished:
            output=vm.startup_output; vm.close()
            return {'mode':'terminal','replace':True,'output':output+'\nStory closed.'}
        self.fiction[screen]=vm; self.story_keys[screen]=key
        return {'mode':'if','replace':True,'output':vm.startup_output}

    def resume(self, screen, request, data):
        if screen in self.maps.active: return self.maps.turn(screen,request)
        if screen in self.fiction:
            state=self.fiction[screen].wait()
            return {'mode':'if','replace':True,'output':state['output']}
        saved=self.read_state(screen)
        if saved['mode']=='map':
            size=(data.get('width'),data.get('height'))
            if any(type(v) is not int for v in size) or size not in SIZES or list(size)!=saved.get('size'): raise ValueError('Saved map dimensions changed')
            dimension=saved.get('dimension'); view=saved.get('view')
            if type(dimension) is not int or not 0<=dimension<3: raise ValueError('Invalid saved map dimension')
            if view is not None and (not isinstance(view,list) or len(view)!=5 or any(type(v) not in (int,float) or not math.isfinite(v) for v in view) or not 0<view[2]<=8 or not all(0<v<=2**31 for v in view[3:])):
                raise ValueError('Invalid saved map viewport')
            if len(self.maps.active)>=16:raise RuntimeError('Maximum active map displays reached')
            self.maps.start(screen,saved['world'],*size,generate_missing=False)
            layers=saved.get('layers',list(DEFAULT_LAYERS));pages=saved.get('list_pages',{'players':0,'places':0})
            if not isinstance(layers,list) or any(not isinstance(k,str) or k not in LAYERS for k in layers) or len(set(layers))!=len(layers):raise ValueError('Invalid saved map layers')
            if not isinstance(pages,dict) or set(pages)!={'players','places'} or any(type(v) is not int or not 0<=v<=2**31 for v in pages.values()):raise ValueError('Invalid saved map directory pages')
            self.maps.active[screen].update(dimension=dimension,view=tuple(view) if view else None,layers=layers,list_pages=pages)
            return self.maps.turn(screen,request)
        if saved['mode']=='if':
            return self.start_story(screen,saved['story'])
        return {'mode':'terminal','resume':True,'output':''}

    def command(self, request, data):
        screen=data.get('screen')
        if not isinstance(screen,str) or not re.fullmatch(r'cinter_[0-9a-f]{32}',screen):
            raise ValueError('Invalid display screen')
        result=self._command(request,data)
        self.persist(screen)
        return result

    def _command(self, request, data):
        screen = data.get('screen'); command = data.get('command'); action = data.get('action')
        if not isinstance(screen,str) or not re.fullmatch(r'cinter_[0-9a-f]{32}',screen):
            raise ValueError('Invalid display screen')
        if not isinstance(command,str) or len(command)>180 or any(ord(c)<32 for c in command):
            raise ValueError('Invalid display input')
        if action=='resume': return self.resume(screen,request,data)
        if action is not None:
            if screen not in self.maps.active or action not in MAP_ACTIONS:
                raise ValueError('No active CraftMaster map')
            return self.maps.turn(screen,request,action)
        if screen in self.maps.active:
            raise ValueError('Use the Atlas navigation dialog.')
        if screen not in self.fiction and self.read_state(screen)['mode']!='terminal':
            raise ValueError('Reopen the Terminal to restore the active application.')
        if screen in self.fiction:
            vm = self.fiction[screen]
            try:
                state = vm.submit(command, allow_finish=True)
            except Exception:
                # Preserve the last verified autosave and mode for a later retry.
                self.fiction.pop(screen).close(); self.story_keys.pop(screen,None)
                raise
            output = state.get('output','')
            if state.get('finished'):
                self.fiction.pop(screen).close(); self.story_keys.pop(screen,None)
                return {'mode':'terminal','replace':True,'output': output + '\nStory closed.'}
            return {'mode':'if','replace':True,'output': output}
        parts = shlex.split(command)
        name = parts[0].casefold() if parts else ''
        if name == 'help' and len(parts)==1:
            return {'mode':'terminal','output':'help  Show available commands\ngames  Show available stories\nplay <title>  Play a story\ncraftmaster [world]  Open Atlas\nEnter submits text. Done leaves the display without closing its session.'}
        if name == 'games' and len(parts)==1:
            return {'mode':'terminal','output':'\n'.join(key+'  '+item['title'] for key,item in self.titles.items())}
        if name == 'craftmaster':
            if data.get('operator') is not True: raise PermissionError('Starting a map requires a server operator.')
            w,h = data.get('width'),data.get('height')
            if type(w) is not int or type(h) is not int or (w,h) not in SIZES: raise ValueError('Invalid display dimensions')
            world = self.worlds.find_java_world(' '.join(parts[1:]))
            if world is None: raise ValueError('No associated Java Atlas; specify a local Java world with an existing map')
            if len(self.maps.active)>=16: raise RuntimeError('Maximum active map displays reached')
            self.maps.start(screen,world['id'],w,h,generate_missing=False)
            return self.maps.turn(screen,request)
        value = ' '.join(parts[1:] if name=='play' else parts).casefold()
        if value=='zork': value='zork1'
        key = next((key for key,item in self.titles.items() if value in
                    (key,Path(item['file']).stem.casefold(),item['title'].casefold())),None)
        if key is not None:
            if data.get('operator') is not True: raise PermissionError('Starting a story requires a server operator.')
            return self.start_story(screen,key)
        return {'mode':'terminal','output':'Available commands: help, games, play <title>, craftmaster [world]'}

    def poll(self):
        for path in sorted(self.io.glob('*.request.json')):
            if not re.fullmatch(r'[0-9a-f]{32}\.request\.json',path.name): continue
            request = path.name.split('.')[0]; response = self.io/(request+'.response.json')
            if response.exists(): continue
            screen = None
            try:
                if path.is_symlink() or path.stat().st_size > 4096: raise ValueError('Invalid display request')
                data = json.loads(path.read_text('utf-8'))
                if not isinstance(data,dict): raise ValueError('Invalid display request')
                screen = data.get('screen') if isinstance(data.get('screen'),str) else None
                result = self.command(request,data)
            except Exception as exc:
                print('CINTERFORGE_DISPLAY_COMMAND_FAILED',screen,str(exc),flush=True)
                shutil.rmtree(self.io/(request+'.tiles'),ignore_errors=True)
                result = {'output':str(exc),'error':True}
            # A timed-out/removed request must not leave an orphan response.
            if path.exists():
                pending = response.with_suffix('.tmp')
                pending.write_text(json.dumps(result),encoding='utf-8'); pending.replace(response)
                path.unlink(missing_ok=True)

    def close(self):
        for vm in self.fiction.values(): vm.close()
        self.fiction.clear(); self.story_keys.clear()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--io',type=Path,required=True);parser.add_argument('--catalog',type=Path,required=True)
    parser.add_argument('--current',default='');parser.add_argument('--stories',type=Path,required=True)
    parser.add_argument('--town-names',type=Path,required=True)
    args = parser.parse_args()
    # Fail at startup rather than claim that IF is ready with missing native V8.
    from py_mini_racer import MiniRacer
    with MiniRacer() as vm:
        vm.eval((ROOT/'zmachine.js').read_text('utf-8'),timeout_sec=10)
        if vm.eval('typeof CinterZMachine',timeout_sec=5)!='function': raise RuntimeError('Z-machine JavaScript execution failed')
    host = DisplayHost(args.io,json.loads(args.catalog.read_text('utf-8')),args.current,args.stories,args.town_names)
    stop = threading.Event()
    def parent():
        try: sys.stdin.buffer.read()
        finally: stop.set()
    threading.Thread(target=parent,daemon=True).start()
    print('CINTERFORGE_HOST_DISPLAY_READY',flush=True)
    try:
        while not stop.wait(.15): host.poll()
    finally: host.close()


if __name__ == '__main__': main()
