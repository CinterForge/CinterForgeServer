"""Native Java console event formats and bounded observation decoding.

No Story routing, world mutation or authorization is performed here. The
caller owns the serialized console and the per-world native identity cache.
"""
import re

JAVA_PRESENCE = re.compile(r'^\[\d{2}:\d{2}:\d{2}\] \[Server thread/INFO\]: (?:System chat: )?([A-Za-z0-9_]{1,16}) (joined|left) the game$')
JAVA_POSITION = re.compile(r'^\[\d{2}:\d{2}:\d{2}\] \[Server thread/INFO\]: ([A-Za-z0-9_]{1,16}) has the following entity data: \[(-?[0-9.eE+]+)d, (-?[0-9.eE+]+)d, (-?[0-9.eE+]+)d\]$')

def decode_event_storage(raw):
    if len(raw)>2*1024*1024: raise ValueError('Story event mailbox too large')
    import math
    pos=0
    # Read quoted strings separately so escaped quotes are never delimiters.
    def next_token():
        nonlocal pos
        while pos<len(raw) and raw[pos].isspace(): pos+=1
        if pos>=len(raw): return None
        ch=raw[pos];pos+=1
        if ch in '{}[]:,;': return ch
        if ch in '"\'':
            chars=[]
            while pos<len(raw):
                c=raw[pos];pos+=1
                if c==ch:return ('string',''.join(chars))
                if c=='\\':
                    if pos>=len(raw):break
                    c=raw[pos];pos+=1
                    if c not in (ch,'\\'):raise ValueError('Invalid SNBT escape')
                chars.append(c)
            raise ValueError('Unterminated SNBT string')
        start=pos-1
        while pos<len(raw) and not raw[pos].isspace() and raw[pos] not in '{}[]:,;':pos+=1
        return ('word',raw[start:pos])
    pending=next_token()
    def pop():
        nonlocal pending
        value=pending;pending=next_token();return value
    def expect(value):
        if pop()!=value:raise ValueError('Invalid SNBT event mailbox')
    def parse(depth=0):
        if depth>20:raise ValueError('Story event mailbox nesting limit')
        item=pop()
        if item=='{':
            result={}
            while pending!='}':
                key=pop()
                if not isinstance(key,tuple):raise ValueError('Invalid SNBT key')
                if key[1] in result:raise ValueError('Duplicate SNBT key')
                expect(':');result[key[1]]=parse(depth+1)
                if pending=='}':break
                expect(',')
            expect('}');return result
        if item=='[':
            result=[]
            if pending in (('word','I'),('word','B'),('word','L')):pop();expect(';')
            while pending!=']':
                result.append(parse(depth+1))
                if pending==']':break
                expect(',')
            expect(']');return result
        if not isinstance(item,tuple):raise ValueError('Invalid SNBT value')
        value=item[1]
        if item[0]=='string':return value
        if re.fullmatch(r'[+-]?\d+[bBsSlL]?',value):return int(value.rstrip('bBsSlL'))
        if re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[fFdD]?',value):
            number=float(value.rstrip('fFdD'))
            if not math.isfinite(number):raise ValueError('Nonfinite SNBT number')
            return number
        if value in ('true','false'):return value=='true'
        return value
    value=parse()
    if pending is not None:raise ValueError('Trailing SNBT event data')
    return value


def observe_player(server, names, event, *, batch, position_needed=False):
    """Resolve the native UUID only after Minecraft actually emits an event."""
    import uuid
    value=event.get('player_uuid')
    if value is None:return None,None
    if not isinstance(value,list) or len(value)!=4 or any(type(i) is not int or not -2**31<=i<2**31 for i in value):
        raise ValueError('Invalid native player UUID')
    identity=str(uuid.UUID(bytes=b''.join((i & 0xffffffff).to_bytes(4,'big') for i in value)))
    if not position_needed and identity in names:return names[identity],None
    scope=' at @s if dimension minecraft:overworld' if position_needed else ''
    server.npc_observing=True
    try:lines=batch(server,['execute as '+identity+scope+' run data get entity @s Pos'])
    finally:server.npc_observing=False
    for line in lines:
        match=JAVA_POSITION.fullmatch(line.replace(': System chat: ',': ',1))
        if match:
            names[identity]=match[1]
            return match[1],tuple(float(v) for v in match.groups()[1:])
    return None,None


# Only the real console's storage query response is accepted, never player chat.
CONSTRUCTION_STORAGE = 'cinterforge:construction'
CONSTRUCTION_RESPONSE = re.compile(
    r'^\[\d{2}:\d{2}:\d{2}\] \[Server thread/INFO\]: (?:System chat: )?(?:Storage )?'
    + re.escape(CONSTRUCTION_STORAGE) + r' has the following contents: (.*)$')
CONSTRUCTION_ENTRY = re.compile(r'\[I;\s*(-?\d+),\s*(-?\d+),\s*(-?\d+),\s*(-?\d+)\s*\]')


def construction_requests(line):
    """Decode a vanilla data-get response containing the FIFO of integer arrays."""
    match = CONSTRUCTION_RESPONSE.fullmatch(line)
    if match is None:
        return None
    value = match.group(1).strip()
    if value == '[]':
        return []
    if not re.fullmatch(r'\[\s*' + CONSTRUCTION_ENTRY.pattern +
                        r'(?:\s*,\s*' + CONSTRUCTION_ENTRY.pattern + r')*\s*\]', value):
        raise RuntimeError('Invalid Java construction request storage')
    return [tuple(map(int, entry)) for entry in CONSTRUCTION_ENTRY.findall(value)]


# Only internal NPC command receipts are quieted. They are still delivered
# to the controller's response queue for inventory/transaction verification.
NPC_RECEIPT = re.compile(r'^\[\d{2}:\d{2}:\d{2}\] \[Server thread/INFO\]: (?:System chat: )?Storage cinterforge:npc_(?:done|check)_[a-f0-9]{32} has the following contents: .*')
NPC_OBSERVATION = re.compile(r'^\[\d{2}:\d{2}:\d{2}\] \[Server thread/INFO\]: (?:System chat: )?[A-Za-z0-9_]{1,16} has the following entity data: \[.*\]$')


def quiet_console_line(line, *, observing=False):
    match = CONSTRUCTION_RESPONSE.fullmatch(line)
    return bool((match and (match.group(1).strip() == '[]' or match.group(1).lstrip().startswith('{'))) or NPC_RECEIPT.fullmatch(line)
                or (observing and NPC_OBSERVATION.fullmatch(line)))



def decode_mailbox(value):
    """Validate the native construction/event FIFO envelope; do not consume it."""
    mailbox = decode_event_storage(value)
    if not isinstance(mailbox, dict):
        raise ValueError('Invalid native Story mailbox')
    requests=mailbox.get('requests',[])
    events=mailbox.get('events',[])
    if not isinstance(requests,list) or any(not isinstance(row,list) or len(row)!=4 or any(type(i) is not int for i in row) for row in requests):
        raise ValueError('Invalid native construction FIFO')
    if not isinstance(events,list) or len(events)>1024 or any(not isinstance(event,dict) for event in events):
        raise ValueError('Invalid native Story event FIFO')
    return mailbox, requests, events


# The agent writes a private, process-authenticated raw stdout record, not chat logs.
def native_chat_event(line, token):
    import base64
    prefix = 'CINTER_NATIVE_CHAT '+token+' '
    if not line.startswith(prefix):
        return None
    value = line[len(prefix):]
    if value == 'READY': return {'type':'chat_ready'}
    if value.startswith('ERROR '): return {'type':'chat_error','error':value[6:]}
    fields = value.split(' ', 2)
    if len(fields)!=3 or fields[0]!='INPUT' or not re.fullmatch(r'[A-Za-z0-9_]{1,16}',fields[1]):
        raise ValueError('Invalid native chat event')
    text = base64.b64decode(fields[2],validate=True).decode('utf-8')
    if not text.strip() or len(text)>256 or any(ord(c)<32 for c in text):
        raise ValueError('Invalid native chat input')
    return {'type':'arcade_chat','player':fields[1],'command':text}
