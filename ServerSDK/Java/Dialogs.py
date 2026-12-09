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


def bind_actions(result, *, dialogs):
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
    return result,tokens
