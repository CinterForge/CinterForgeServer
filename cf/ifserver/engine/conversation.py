"""Offline RiveScript dialogue using the existing RuntimeEnv V8 host.

Only trusted project/upstream scripts are loaded. No game mutations or network
bindings are exposed. Each character gets a separate bot; player IDs partition
its conversational state. Use existing authored fields, not a new schema.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

from cf.ifserver.maintenance.install.rivescript_install import verify_runtime


class Conversation:
    def __init__(self, runtime_root, person=None, script=None):
        from py_mini_racer import mini_racer
        files = verify_runtime(runtime_root)
        self._host = mini_racer()
        self.ctx = self._host.__enter__()
        try:
            self.ctx.eval('globalThis.window=globalThis; globalThis.self=globalThis; globalThis.console=globalThis.console||{log(){},warn(){},error(){}};', timeout_sec=5)
            self.ctx.eval(files['rivescript.min.js'].read_text('utf-8'), timeout_sec=15)
            self.ctx.eval('var bot = new RiveScript({strict:true, depth:30});', timeout_sec=5)
            # Stream upstream source in stable order (browser-compatible API).
            for name,path in sorted(files.items()):
                if name.startswith('StandardBrain/') and name.endswith('.rive'):
                    if self.ctx.eval('bot.stream('+json.dumps(path.read_text('utf-8-sig'))+')', timeout_sec=20) is False:
                        raise RuntimeError(f'Invalid Standard Brain script: {name}')
            if script is not None:
                if self.ctx.eval('bot.stream('+json.dumps(Path(script).read_text('utf-8-sig'))+')', timeout_sec=10) is False:
                    raise RuntimeError('Invalid character dialogue script')
            if person:
                native_fields = ('name','fullname','age','birthday','sex','location','city',
                                 'eyes','hair','hairlen','color','band','book','author','job','website')
                fields = {key: person.get(key) for key in native_fields}
                fields['fullname'] = fields['fullname'] or fields['name']
                fields['job'] = fields['job'] or person.get('profession-name')
                fields['location'] = fields['location'] or person.get('initial_location_id')
                fields['description'] = person.get('description')
                fields['biography'] = person.get('biography-text')
                for key,value in fields.items():
                    if isinstance(value,(str,int)) and not isinstance(value,bool):
                        self.ctx.eval('bot.setVariable('+json.dumps(key)+','+json.dumps(str(value))+')', timeout_sec=5)
            # Never let a caller-supplied player identity become the example botmaster.
            self.ctx.eval('bot.setVariable("master","cinterforge-runtime");bot.sortReplies()', timeout_sec=60)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _user(player_id):
        if not isinstance(player_id, str) or not player_id:
            raise ValueError('Invalid conversation player ID')
        return 'player-'+hashlib.sha256(player_id.encode('utf-8')).hexdigest()

    def _await_js(self, expression, *, timeout=20):
        # The browser distribution can return a Promise-compatible object
        # rather than a native V8 Promise. MiniRacer maps the former to a
        # Mapping, whose get() is not a promise wait. A native async function
        # assimilates either kind of thenable (and propagates rejection).
        promise = self.ctx.eval('(async () => await ('+expression+'))()', timeout_sec=15)
        return promise.get(timeout=timeout)

    def set_user_vars(self, player_id, fields):
        user = self._user(player_id)
        self._await_js('bot.setUservars('+json.dumps(user)+','+json.dumps(fields)+')')

    def reply(self, player_id, message):
        if not isinstance(message,str) or len(message)>4096:
            raise ValueError('Invalid conversation input')
        user = self._user(player_id)
        result = self._await_js('bot.reply('+json.dumps(user)+','+json.dumps(message)+')')
        if not isinstance(result,str) or not result.strip() or result.startswith('ERR:'):
            raise RuntimeError(f'RiveScript reply failed: {result!r}')
        return result

    def close(self):
        if self._host is not None:
            host, self._host = self._host, None
            host.__exit__(None,None,None)

    def __enter__(self):
        return self

    def __exit__(self,*exc):
        self.close()


def smoke(runtime_root, script):
    # These two prompts are defined by upstream clients.rive, not our probe.
    with Conversation(runtime_root, {'name':'Guide'}, script) as bot:
        for player, name in (('player-a','Ada'), ('player-b','Grace')):
            if name.casefold() not in bot.reply(player,'My name is '+name).casefold():
                raise RuntimeError('Standard Brain greeting did not use the player name')
        for player, name in (('player-a','Ada'), ('player-b','Grace')):
            if name.casefold() not in bot.reply(player,'What is my name?').casefold():
                raise RuntimeError('Standard Brain player state mismatch')
        bot.set_user_vars('player-a', {'cinter_context_probe': 'north'})
        bot.set_user_vars('player-b', {'cinter_context_probe': 'south'})
        if (bot.reply('player-a','cinter context probe') != 'north' or
                bot.reply('player-b','cinter context probe') != 'south'):
            raise RuntimeError('Injected context mismatch')
        if bot.reply('player-a','cinter test identity') != 'Guide':
            raise RuntimeError('Character variable mismatch')
        if bot.reply('player-a','cinter remember alpha') != 'Stored.':
            raise RuntimeError('Conversation state write failed')
        if bot.reply('player-a','cinter recall') != 'alpha':
            raise RuntimeError('Conversation state read failed')
        if bot.reply('player-b','cinter recall') == 'alpha':
            raise RuntimeError('Conversation state crossed player identities')
    print('RiveScript Standard Brain offline conversation PASS: Guide; independent player state', flush=True)
