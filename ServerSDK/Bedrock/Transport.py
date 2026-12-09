"""Native Bedrock console/script-event transport.

This module owns framing, nonce validation and bounded content-log reads.
The caller owns endpoint authorization, event interpretation and transactions.
"""
import json
import re
import time


def decode_event(line, marker, nonce):
    # Require the native scripting envelope and private per-launch nonce.
    # A player's ordinary chat line containing the marker is not a request.
    # BDS console and latest.log use different timestamp envelopes.
    prefix = r'(?:\[\d{2}:\d{2}:\d{2} (?:WARNING|INFO|ERROR)\]:\s*|\[\d{2}:\d{2}:\d{2}\]\s+\[(?:Main|Server)/(?:WARNING|INFO|ERROR)\]:\s*)?'
    match = re.fullmatch(prefix+r'\[Scripting\]\s*'+re.escape(marker)+r':(\{.*\})',line)
    if not match: return None
    try: value=json.loads(match[1])
    except ValueError: return None
    return value if isinstance(value,dict) and value.get('nonce')==nonce else None


def encode_event(channel, payload, nonce):
    """Encode one trusted console request without permitting newline injection."""
    if not re.fullmatch(r'[a-z0-9_]+:[a-z0-9_]+', channel):
        raise ValueError('Invalid Bedrock script event channel')
    command = 'scriptevent ' + channel + ' ' + json.dumps({**payload, 'nonce':nonce}, ensure_ascii=True, separators=(',',':'))
    if len(command.encode('utf-8')) > 2048:
        raise ValueError('NPC native message exceeds Bedrock console limit')
    return command


def read_events(path, offset, marker, nonce):
    """Consume complete log lines only, leaving a partial line for next read."""
    with path.open('rb') as stream:
        stream.seek(offset)
        raw = stream.read(256*1024)
    complete = raw.rfind(b'\n') + 1
    records = []
    for line in raw[:complete].decode('utf-8','replace').splitlines():
        event = decode_event(line, marker, nonce)
        if event is not None:
            records.append(event)
    return records, offset + complete


def wait_receipt(path, offset, marker, nonce, token, timeout=10):
    """Return the matching native receipt; never retry a mutation on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        records, offset = read_events(path, offset, marker, nonce)
        for receipt in records:
            if receipt.get('token') == token:
                return receipt
        time.sleep(.05)
    raise RuntimeError('Bedrock native receipt timed out ('+marker+'); do not retry blindly')
