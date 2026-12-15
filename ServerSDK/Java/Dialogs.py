"""Native Java dialog capture and bounded custom-click envelope decoding.

Never trust a player identity from the payload. The application owns action
semantics, ticket ownership, expiry, proximity, and one-use consumption.
"""
import json
import re
from pathlib import Path


def dialog_logging(root):
    import xml.etree.ElementTree as ET
    config = ET.Element('Configuration',status='WARN')
    appenders = ET.SubElement(config,'Appenders')
    console = ET.SubElement(appenders,'Console',name='Console',target='SYSTEM_OUT')
    ET.SubElement(console,'PatternLayout',pattern='[%d{HH:mm:ss}] [%t/%level]: %msg%n')
    ET.SubElement(console,'ThresholdFilter',level='INFO',onMatch='ACCEPT',onMismatch='DENY')
    file = ET.SubElement(appenders,'RollingFile',name='File',fileName='logs/latest.log',filePattern='logs/%d{yyyy-MM-dd}-%i.log.gz')
    ET.SubElement(file,'PatternLayout',pattern='[%d{HH:mm:ss}] [%t/%level]: %msg%n')
    ET.SubElement(file,'ThresholdFilter',level='INFO',onMatch='ACCEPT',onMismatch='DENY')
    policies = ET.SubElement(file,'Policies')
    ET.SubElement(policies,'OnStartupTriggeringPolicy')
    ET.SubElement(policies,'SizeBasedTriggeringPolicy',size='10 MB')
    evidence = ET.SubElement(appenders,'Console',name='Dialog',target='SYSTEM_OUT')
    ET.SubElement(evidence,'PatternLayout',pattern='[CINTER_DIALOG] "%enc{%msg}{JSON}"%n')
    ET.SubElement(evidence,'RegexFilter',regex=r'(?s)Received custom click action cinterforge:(?:npc|dialog)/[a-f0-9]{32} with payload .*',onMatch='ACCEPT',onMismatch='DENY',useRawMsg='false')
    loggers = ET.SubElement(config,'Loggers')
    logger = ET.SubElement(loggers,'Logger',name='net.minecraft.server.MinecraftServer',level='debug',additivity='true')
    ET.SubElement(logger,'AppenderRef',ref='Dialog')
    logger = ET.SubElement(loggers,'Root',level='info')
    ET.SubElement(logger,'AppenderRef',ref='Console')
    ET.SubElement(logger,'AppenderRef',ref='File')
    path = Path(root)/'CinterForge-log4j2.xml'
    if path.is_symlink(): raise ValueError('Linked Java logging configuration')
    path.write_bytes(ET.tostring(config,encoding='utf-8',xml_declaration=True))
    return path.resolve().as_uri()



CLICK = re.compile(r'^Received custom click action cinterforge:(npc|dialog)/([a-f0-9]{32}) with payload (.+)$')


def click_envelope(line):
    """Return (route, ticket, raw SNBT) only from the private log channel."""
    if not line.startswith('[CINTER_DIALOG] ') or len(line) > 16384:
        return None
    message = json.loads(line[len('[CINTER_DIALOG] '):])
    if not isinstance(message, str):
        return None
    match = CLICK.fullmatch(message)
    if not match or len(match[3]) > 8192:
        return None
    return match.groups()


def bind_actions(result, *, dialogs, keep_open=False):
    """Each offered button has a one-use capability; inputs never select actions."""
    import secrets
    inputs=dialogs.dialog_inputs(result); tokens={}
    for button,is_exit in dialogs.dialog_buttons(result):
        action=button.get('action')
        if action is None:
            if not is_exit and dialogs.dialog_type(result.get('type'))!='notice':continue
            action={'type':'minecraft:custom','id':'cinterforge:dialog/close'}
        kind=dialogs.dialog_type(action.get('type'))
        if kind not in ('dynamic/custom','custom'):continue
        token=secrets.token_hex(16)
        data=action.get('additions' if kind=='dynamic/custom' else 'payload',{})
        tokens[token]={'action':action['id'],'data':data,'exit':is_exit,'inputs':inputs if kind=='dynamic/custom' and not is_exit else {}}
        # Exit actions do not have to submit input values. Static custom
        # supports a close button even when a required field is incomplete.
        button['action']={'type':'minecraft:dynamic/custom' if kind=='dynamic/custom' and not is_exit else 'minecraft:custom','id':'cinterforge:dialog/'+token}
    if keep_open:
        if not tokens or not any(entry['exit'] for entry in tokens.values()):
            raise ValueError('Keep-open dialog requires a managed exit action')
        result['pause'] = False
        result['after_action'] = 'none'
    return result,tokens


# Resource-pack contract: cinterforge:dialog_pixels. Each white 1x9 bitmap
# glyph is a vertical bit mask. A glyph advances two pixels (ink + spacing);
# the negative one-pixel advance makes adjacent columns contiguous. Nine
# pixels match the native multiline label's line spacing. Space glyphs also
# allow sparse layers and a rewind between colors without a pack reload.
_PIXEL_FONT = 'cinterforge:dialog_pixels'
_PIXEL_BASE = 0xE000
_ADVANCE_BASE = 0xE200


def _advance(pixels):
    sign = 0 if pixels >= 0 else 9
    count = abs(pixels)
    result = []
    while count > 511:
        result.append(chr(_ADVANCE_BASE + sign + 8))
        count -= 256
    for bit in range(8, -1, -1):
        if count & (1 << bit):
            result.append(chr(_ADVANCE_BASE + sign + bit))
    return ''.join(result)


def bitmap_message(frame, *, world_strip=False):
    """Project a bounded indexed RGB bitmap into native dialog text.

    Frame pixels are row-major palette indices, base64 over the existing
    private worker transport. The client receives only font text components,
    not executable markup or a dynamically rebuilt resource pack.
    """
    import base64
    if not isinstance(frame, dict):
        raise ValueError('Missing dialog bitmap')
    width, height = frame.get('width'), frame.get('height')
    palette = frame.get('palette')
    if (type(width) is not int or not 1 <= width <= (1024 if world_strip else 300) or
            type(height) is not int or not 9 <= height <= (9 if world_strip else 180) or height % 9 or
            not isinstance(palette, list) or not 1 <= len(palette) <= 256 or
            any(not isinstance(color,str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',color) for color in palette)):
        raise ValueError('Invalid dialog bitmap geometry or palette')
    encoded = frame.get('pixels')
    if not isinstance(encoded,str) or len(encoded) != 4*((width*height+2)//3):
        raise ValueError('Invalid dialog bitmap payload size')
    pixels = base64.b64decode(encoded, validate=True)
    if len(pixels) != width*height or max(pixels) >= len(palette):
        raise ValueError('Invalid dialog bitmap pixels')
    extra = []
    for top in range(0,height,9):
        layers = {}
        for x in range(width):
            masks = {}
            for y in range(9):
                index = pixels[(top+y)*width+x]
                masks[index] = masks.get(index,0) | (1<<y)
            for index,mask in masks.items():
                layers.setdefault(index,[]).append((x,mask))
        for layer_index,(index,columns) in enumerate(sorted(layers.items())):
            parts = [_advance(-width)] if layer_index else []
            cursor = 0
            for x,mask in columns:
                if x > cursor:parts.append(_advance(x-cursor))
                parts.extend((chr(_PIXEL_BASE+mask), _advance(-1)))
                cursor = x+1
            if cursor < width:parts.append(_advance(width-cursor))
            extra.append({'text':''.join(parts),'color':palette[index]})
        if top+9 < height:extra.append({'text':'\n'})
    contents = {'text':'','font':_PIXEL_FONT,'shadow_color':0,'extra':extra}
    # Native plain_message reserves four pixels at each side. The line
    # splitter checks intermediate advances, not only the final line width:
    # the final 1px mask advances by two before its -1 adjustment. Without
    # this allowance it wraps a color layer and destroys the image geometry.
    if world_strip:return contents
    return {'type':'minecraft:plain_message','contents':contents,'width':width+10}


def bitmap_screen_strips(frame):
    """A 1024-square source frame, projected as independent nine-pixel rows.

    Text displays use ten-pixel line spacing, unlike dialog labels. Keep one
    glyph band per entity so the actual bitmap rows are contiguous. Pad the
    final band with the last source row; the source itself is not resized.
    """
    import base64
    if frame.get('width') != 1024 or frame.get('height') != 1024:
        raise ValueError('World screen experiment requires a 1024x1024 bitmap')
    pixels=base64.b64decode(frame['pixels'],validate=True)
    if len(pixels)!=1024*1024:raise ValueError('Invalid world screen pixels')
    for top in range(0,1024,9):
        band=pixels[top*1024:(top+9)*1024]
        band+=pixels[-1024:]*((9*1024-len(band))//1024)
        yield bitmap_message({'width':1024,'height':9,'palette':frame['palette'],
                              'pixels':base64.b64encode(band).decode('ascii')},world_strip=True)

