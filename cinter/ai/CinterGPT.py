# pip install openai
"""CinterGPT - OpenAI/ChatGPT text runtime for CinterForge.

OpenAI-specific code lives here so the local GGUF runtime stays clean.

Important compatibility note:
    This module intentionally does not instantiate the OpenAI Python SDK.
    Some Cinter environments have openai/httpx version mismatches where the SDK
    crashes with `Client.__init__() got an unexpected keyword argument 'proxies'`.
    ChatGPT/OpenAI integration is REST-only here, through requests.

API key order:
  1. OPENAI_API_KEY
  2. CINTERFORGE_OPENAI_API_KEY
  3. TEMPORARY_LEGACY_OPENAI_API_KEY (left blank here; fill locally only)
"""

from __future__ import annotations

import os
import urllib.parse
from typing import Any

import requests

from cinter.io.CinterLog import print_log

# Temporary local-only escape hatch. Do not commit a real key here.
TEMPORARY_LEGACY_OPENAI_API_KEY = ""
DEFAULT_OPENAI_MODEL = os.environ.get("CINTERFORGE_DEFAULT_OPENAI_MODEL", "gpt-4o-mini")
OPENAI_BASE_URL = os.environ.get("CINTERFORGE_OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")


def chunk_string(input_string: str, chunk_size: int = 1900) -> list[str]:
    value = str(input_string or "")
    return [value[i:i + chunk_size] for i in range(0, len(value), chunk_size)] or [""]


def get_openai_api_key() -> str:
    return (
        os.environ.get("OPENAI_API_KEY", "").strip()
        or os.environ.get("CINTERFORGE_OPENAI_API_KEY", "").strip()
        or TEMPORARY_LEGACY_OPENAI_API_KEY.strip()
    )


def normalize_openai_model_id(model_id: str | None) -> str:
    value = str(model_id or "").strip()
    if not value or value.lower() in {"chatgpt", "openai"}:
        return DEFAULT_OPENAI_MODEL
    return value


def build_messages(prompt: str, system_prompt: str = "") -> list[dict[str, str]]:
    system = str(system_prompt or "You are Cinter. Be brief.").strip()
    user = str(prompt or "").strip()
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": user})
    return messages


def _headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }


def _extract_responses_text(payload: dict[str, Any]) -> str:
    text = str(payload.get("output_text") or "").strip()
    if text:
        return text

    pieces: list[str] = []
    for item in payload.get("output") or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content") or []:
            if not isinstance(content, dict):
                continue
            value = content.get("text") or content.get("output_text")
            if value:
                pieces.append(str(value))
    return "".join(pieces).strip()


def _post_json(url: str, api_key: str, body: dict[str, Any]) -> dict[str, Any]:
    response = requests.post(url, headers=_headers(api_key), json=body, timeout=120)
    if response.status_code >= 400:
        raise RuntimeError(f"OpenAI HTTP {response.status_code}: {response.text[:1000]}")
    return response.json()


def _generate_with_responses_api(api_key: str, model: str, prompt: str, system_prompt: str) -> str:
    body = {
        "model": model,
        "input": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "store": False,
    }
    payload = _post_json(f"{OPENAI_BASE_URL}/responses", api_key, body)
    return _extract_responses_text(payload)


def _generate_with_chat_completions_api(api_key: str, model: str, prompt: str, system_prompt: str) -> str:
    body = {
        "model": model,
        "messages": build_messages(prompt, system_prompt),
    }
    payload = _post_json(f"{OPENAI_BASE_URL}/chat/completions", api_key, body)
    choices = payload.get("choices") or []
    if choices:
        message = choices[0].get("message") or {}
        return str(message.get("content") or "").strip()
    return ""


def generate_text(prompt: str, system_prompt: str = "", model_id: str = "") -> str:
    """Generate text with an OpenAI API model."""
    api_key = get_openai_api_key()
    if not api_key:
        raise RuntimeError("ChatGPT/OpenAI runtime requires OPENAI_API_KEY or CINTERFORGE_OPENAI_API_KEY.")

    model = normalize_openai_model_id(model_id)
    user_prompt = str(prompt or "").strip()
    system = str(system_prompt or "You are Cinter. Be brief.").strip()

    print_log(f"CinterGPT runtime selection: model={model}")

    # Prefer the newer Responses API.  Fall back to Chat Completions for models
    # or accounts that do not expose /responses.
    try:
        text = _generate_with_responses_api(api_key, model, user_prompt, system)
        if text:
            return text
    except Exception as exc:
        print_log(f"CinterGPT Responses API failed for {model}; falling back to chat/completions: {exc}")

    try:
        text = _generate_with_chat_completions_api(api_key, model, user_prompt, system)
        if text:
            return text
    except Exception as exc:
        print_log(f"CinterGPT chat/completions API failed for {model}: {exc}")
        raise

    raise RuntimeError(f"CinterGPT returned no text for model {model}.")


def chat(input_text: str, model_id: str = "") -> str:
    return generate_text(input_text, "You are Cinter. Be brief.", model_id)


async def processPromptTextGPT(prompt: str, cinter: Any, user_name: str, system_prompt: str = "", be_silent: bool = False, model_id: str = "") -> str:
    """Async wrapper used by CinterSpeak for ChatGPT/OpenAI models."""
    decoded_prompt = urllib.parse.unquote_plus(str(prompt or ""))

    if hasattr(cinter, "discord_command") and cinter.discord_command:
        channel_name = getattr(getattr(cinter, "discord_context", None), "channel", None)
        channel_name = getattr(channel_name, "name", "Discord")
        conditioned_prompt = f"{user_name} in a Discord channel named {channel_name} said: {decoded_prompt}"
    else:
        conditioned_prompt = decoded_prompt

    response_text = generate_text(conditioned_prompt, system_prompt or "You are Cinter. Be brief in your response.", model_id)
    print_log("CinterGPT generated text: " + response_text)

    if hasattr(cinter, "discord_command") and cinter.discord_command and not be_silent:
        chunks = chunk_string(response_text)
        if user_name == "local":
            for chunk in chunks:
                await cinter.cinterGeneral.send(chunk)
        else:
            for chunk in chunks:
                await cinter.discord_context.send(chunk)

    return response_text


# Legacy voice/load handlers preserved for older routes.
def handleVoiceCommand(cinter):
    print("handleVoiceCommand ")
    outPath = "Assets/Audio/Hello.mp3"
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "audio/mp3")
    cinter.httpRequest.end_headers()
    cinter.httpRequest.wfile.write(bytes(outPath, "utf-8"))
    return cinter


def handleVoiceID(cinter):
    offset = len("voicedID?") - 1
    idString = urllib.parse.unquote(cinter.commandString[offset:])
    cinter.voiceID = int(idString)
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "text/plain")
    cinter.httpRequest.end_headers()
    cinter.httpRequest.wfile.write(bytes("Voice set to " + idString, "utf-8"))
    return cinter


def handleLoadCommand(cinter):
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "text/plain")
    cinter.httpRequest.end_headers()
    cinter.httpRequest.wfile.write(bytes("success", "utf-8"))
    return cinter


def handleUnloadCommand(cinter):
    cinter.httpRequest.send_response(200)
    cinter.httpRequest.send_header("Content-type", "text/plain")
    cinter.httpRequest.end_headers()
    cinter.httpRequest.wfile.write(bytes("success", "utf-8"))
    return cinter
