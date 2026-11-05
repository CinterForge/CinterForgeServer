 #
# CinterCore.py
# Copyright 2025 CinterForge, Inc.
#
# Runs until user sleeps her
#Save Cinter's global settings to disk
# from cinter.CinterDispatcher import HandleCinterCommand

import os, socket, sys
import json
import copy

#Load Cinter's settings from disk
import json
import os

def _json_safe(value, depth=0, max_depth=4):
    if depth > max_depth:
        return "<max-depth>"

    if value is None or isinstance(value, (bool, int, float, str)):
        return value

    if isinstance(value, (list, tuple)):
        return [_json_safe(v, depth + 1, max_depth) for v in value]

    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if isinstance(k, (str, int, float, bool)) or k is None:
                out[str(k)] = _json_safe(v, depth + 1, max_depth)
        return out

    # last resort: stringify instead of recursing into arbitrary objects
    return str(value)


def save_cinter(session_in, docs_path):
    try:
        os.makedirs(docs_path, exist_ok=True)

        full_path = os.path.join(docs_path, "ServerSettings.json")

        # Build a clean dict explicitly.
        data_obj = {}

        for key, value in vars(session_in).items():
            if key in ("HandleCinterCommand", "httpRequest"):
                data_obj[key] = ""
            else:
                data_obj[key] = _json_safe(value)

        data = json.dumps(data_obj, allow_nan=True, indent=2)

        print(f"[CinterSession] settings saved current_number={data_obj.get('current_number')} mode={data_obj.get('mode')} path={full_path}")
        with open(full_path, "w", encoding="utf-8") as file:
            file.write(data)

    except Exception as e:
        print(f"save_cinter failed: {e}")
        raise


def cinterforgeDocumentsPathLocalCopyBecausePythonSucks():
    # Historical name retained for compatibility only.  The path itself is no
    # longer a user documents/Application Support location.  Product/runtime
    # state lives in the strict CinterForge storage root beside Cards, Models,
    # Packs, CraftMaster, and Progress.
    from cinter.io.CinterFileIO import cinterforgeDocumentsPath
    return os.path.realpath(cinterforgeDocumentsPath())


def restore_cinter(self):
  from types import SimpleNamespace

  import json

  data = "{}"
  full_path = os.path.join(cinterforgeDocumentsPathLocalCopyBecausePythonSucks(),"ServerSettings.json")
 
  if(os.path.exists(full_path)):
    with open(full_path, 'r') as file:
      data = str(file.read())
    if data != None and data != "{}":
      # Parse JSON into an object with attributes corresponding to dict keys.
      self = json.loads(data, object_hook=lambda d: SimpleNamespace(**d))
    self.isInitialized = True
  return self

class CinterSession:
  def __init__(self, HandleCinterCommand):
    from cinter.io.CinterFileIO import resource_path
    self.isInitialized = False

    self.HandleCinterCommand = HandleCinterCommand
    self.mode = "Cinter"
    self.is_cinter = False
       
    self.hostName = socket.gethostname()
    self.serverPort = 20380
    self.progress = 8081
    self.filesBrowser = 8082
    self.defaultPrompt = "Type here and click Submit to speak to Cinter."
    self.defaultResponse = "Output from Cinter will appear here."
    self.prompt = "Type here and click Submit to speak to Cinter."
    self.responseText = "Output from Cinter will appear here."
    self.savePath = "./CinterServer.json"
    self.voiceID = 2330
    self.machineName = socket.gethostname()
    self.discord_token = ""
    self.current_number = 1
    self.current_number = 1
    self.commandString = ""
    self.commandString = ""
    self.discord_command = False
    restore_cinter(self)


  