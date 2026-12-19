#############################################################
#  AI – Text + Prompt Utilities for Cinter/CinterForge
#
#  HOW THIS MODULE FITS INTO THE SYSTEM
#  ------------------------------------
#  This module is part of the "Cinter" / CinterForge server.
#  It provides AI helpers to:
#    - Generate or reserve image outputs from text prompts
#    - Summarize text
#    - Run general chat-style LLM responses (SmolLM3)
#    - Generate short art titles
#    - Generate batches of prompts for Stable Diffusion
#
#  Most functions in this file accept a `cinter` object.
#
#  WHAT IS `cinter`?
#  ---------------
#  `cinter` is the main application context. It is created and managed
#  in higher-level server code. This module assumes that `cinter`
#  provides a few important attributes:
#
#      - Per-request / per-machine settings object.
#      - Common fields used in this file:
#          * machineName:  string identifying the current machine
#          * prompt:       text prompt being processed
#          * responseText: last response text generated
#
#    cinter.commandString
#      - Raw command string received from HTTP or Discord.
#      - Examples:
#          "chat?HOPE-DEV.local, pete, Hello Cinter!"
#          "summarize?HOPE-DEV.local, pete, Some long text..."
#      - Handler functions in this file parse commandString
#        to extract prompts and parameters.
#
#    cinter.discord_command  (bool)
#      - True if the current request came from a Discord command.
#      - False if it came from HTTP or some other channel.
#
#    cinter.discord_context
#      - Discord context object (from discord.py) when handling
#        a Discord command.
#      - Used to send messages back to the requesting channel.
#
#    cinter.cinterGeneral
#      - Discord channel or client reference used for sending
#        messages that are not tied to a specific command context
#        (for example, local messages).
#
#    cinter.httpRequest
#      - HTTP request/response handler when the server is
#        responding to a web request.
#      - Used in this module to send HTTP responses:
#          * send_response()
#          * send_header()
#          * end_headers()
#          * wfile.write(...)
#
#  HIGH-LEVEL FLOW
#  ---------------
#  - HTTP or Discord sends a command like "chat?..." or "summarize?..."
#  - Higher-level code routes that to one of the handler functions:
#       * handleSummarizeCommand
#       * handleTextChatCommand
#       * handleTextThinkCommand
#       * handleTitleCommand
#  - The handler:
#       * Parses cinter.commandString into the core prompt text.
#       * Calls one of the core AI helpers:
#            summarizePrompt, processPromptText, processPromptTitle, etc.
#       * Stores the result in cinter.responseText.
#       * Sends the result back via HTTP or Discord.
#
#############################################################

from cf.io.CinterFileIO import (
    cinterforgeDocumentsPath,
    cinterforgeDLCInstallPath,
    cinterforgeDLCAssetPath,
    cinterforgeProgressPath,
    cinterforgeProgressImagesPath
)

import os
import urllib
from pathlib import Path
from datetime import datetime

import torch
from cf.io.CinterLog import print_log
from cf.ai.CinterAIRuntime import CinterTextRequest, CinterAIRuntime
from cf.ai.CinterAIManifest import CinterAIManifest


#############################################################
#  Hidden form contract helpers
#############################################################

TEXT_CONTRACT_FIELDS = {
    "llm_model_id",
    "llm_model_name",
    "llm_model_runtime",
    "llm_model_path",
    "model_id",
    "model_name",
    "model_runtime",
    "model_path",
    "llm_max_tokens",
    "max_tokens",
    "n_predict",
    "llm_output_kind",
    "temperature", "llm_temperature", "top_p", "llm_top_p",
}


# Read a raw or wrapped value from a dictionary-style form/query object.
def _field_value(source, key: str) -> str:
    if not isinstance(source, dict):
        return ""
    value = source.get(key)
    value = getattr(value, "value", value)
    return str(value if value is not None else "").strip()


# Read one hidden text-model contract field from cf.form.
def _contract_form_value(cinter, key: str) -> str:
    """Read an explicit text-model contract field from the current request.

    POST/multipart requests provide these in cinter.form.
    GET /chat and /title requests provide these in the query string.  That is
    still the same strict request contract; it is not a model fallback.
    """
    return _field_value(getattr(cinter, "form", None) or {}, key)


# Parse both normalized /chat?prompt=... and legacy raw prompt query formats.
def _parse_text_query_fields(raw_text: str) -> tuple[str, dict[str, str]]:
    """Parse the normalized text request contract.

    Frontend text actions use:
        /chat?prompt=<text>&llm_model_runtime=gguf&llm_model_path=<file>&...

    Legacy callers may still send:
        /chat?<raw prompt>&llm_model_runtime=gguf&...

    This parser supports both, but named `prompt` is the canonical path.
    """
    text = urllib.parse.unquote(str(raw_text or "")).strip()
    normalized = text.lstrip("?&")

    if "=" in normalized:
        parsed = urllib.parse.parse_qs(normalized, keep_blank_values=True)

        contract: dict[str, str] = {}
        for key, values in parsed.items():
            if key in TEXT_CONTRACT_FIELDS:
                contract[key] = str(values[0] if values else "").strip()

        if "prompt" in parsed or "text" in parsed:
            prompt_value = ""
            if "prompt" in parsed and parsed["prompt"]:
                prompt_value = str(parsed["prompt"][0] or "")
            elif "text" in parsed and parsed["text"]:
                prompt_value = str(parsed["text"][0] or "")
            return prompt_value, contract

    if "&" not in text:
        return text, {}

    head, tail = text.split("&", 1)
    parsed_tail = urllib.parse.parse_qs(tail, keep_blank_values=True)
    contract: dict[str, str] = {}
    for key, values in parsed_tail.items():
        if key in TEXT_CONTRACT_FIELDS:
            contract[key] = str(values[0] if values else "").strip()
    return head, contract


# Compatibility alias for parsing text request contract parameters.
def _extract_contract_params_from_text(raw_text: str) -> tuple[str, dict[str, str]]:
    return _parse_text_query_fields(raw_text)


# Extract the query payload after a Cinter text command name.
def _command_payload(cinter, command_name: str) -> str:
    """Return everything after `/command?` or `command?`, without comma parsing."""
    raw = str(getattr(cinter, "commandString", "") or "")
    for prefix in (f"/{command_name}?", f"{command_name}?"):
        if raw.startswith(prefix):
            return raw[len(prefix):]
    if "?" in raw:
        return raw.split("?", 1)[1]
    return raw


# Send a plain-text HTTP response through the existing Cinter request object.
def _write_text_http_response(cinter, text: str):
    if hasattr(cinter, "httpRequest"):
        cinter.httpRequest.send_response(200)
        cinter.httpRequest.send_header("Content-type", "text/plain")
        cinter.httpRequest.end_headers()
        cinter.httpRequest.wfile.write(bytes(text or "", "utf-8"))



# Prefer explicit prompt/text form fields before falling back to the provided prompt.
def _request_prompt_value(prompt: str, cinter) -> str:
    return (
        _contract_form_value(cinter, "prompt")
        or _contract_form_value(cinter, "text")
        or str(prompt or "")
    )


# Require a strict hidden text-model field; no backend defaulting here.
def _require_contract_value(cinter, query_contract: dict[str, str], key: str) -> str:
    value = _contract_form_value(cinter, key) or _field_value(query_contract, key)
    if not value:
        raise ValueError(f"Text model contract error: missing required request field '{key}'.")
    return value


# Read an optional hidden text-model field, including legacy aliases.
def _optional_contract_value(cinter, query_contract: dict[str, str], key: str, *aliases: str) -> str:
    for candidate in (key,) + tuple(a for a in aliases if a):
        value = _contract_form_value(cinter, candidate) or _field_value(query_contract, candidate)
        if value:
            return value
    return ""


def _optional_contract_int(cinter, query_contract: dict[str, str], default: int, *keys: str) -> int:
    for key in keys:
        value = _optional_contract_value(cinter, query_contract, key)
        if not value:
            continue
        try:
            parsed = int(float(value))
            return max(1, min(2048, parsed))
        except Exception:
            continue
    return default


# Text model paths must be supplied as DLC-relative request fields, or resolved
# from an inline generative_models_json payload from the loaded template package.
def _canonical_text_model_path(model_id: str, model_name: str, model_path: str = "", manifest_json: str = "") -> str:
    if model_path:
        return cinterforgeDLCAssetPath(model_path)

    if manifest_json:
        manifest = CinterAIManifest(jsonString=manifest_json)
        model = None
        if model_id:
            model = manifest.find_model(model_id=model_id, selection_kind="llm")
        if model is None and model_name:
            model = manifest.find_model(model_name=model_name, selection_kind="llm")
        if model is not None:
            portable_path = (
                str(getattr(model, "model_file_path", "") or "").strip()
                or str(getattr(model, "model_path", "") or "").strip()
            )
            if portable_path:
                return cinterforgeDLCAssetPath(portable_path)

    return ""

# Build a CinterTextRequest from strict frontend hidden-field contract values.
def _text_request_from_contract(prompt: str, system_prompt: str, cinter, query_contract: dict[str, str]) -> CinterTextRequest:
    runtime = _require_contract_value(cinter, query_contract, "llm_model_runtime").lower()
    model_id = _optional_contract_value(cinter, query_contract, "llm_model_id", "model_id")
    model_name = _optional_contract_value(cinter, query_contract, "llm_model_name", "model_name")
    model_path = _optional_contract_value(cinter, query_contract, "llm_model_path", "model_path")
    manifest_json = _optional_contract_value(cinter, query_contract, "generative_models_json", "template_models_json")
    max_tokens = _optional_contract_int(cinter, query_contract, 1024, "llm_max_tokens", "max_tokens", "n_predict")

    if runtime not in {"gguf", "chatgpt"}:
        raise ValueError(f"Text model contract error: expected 'gguf' or 'chatgpt', got {runtime!r}.")

    if runtime == "gguf":
        if not model_id and not model_path:
            raise ValueError("Text model contract error: llm_model_id is required when llm_model_runtime='gguf'.")
        model_path = _canonical_text_model_path(model_id, model_name, model_path, manifest_json)
        if not model_path:
            raise ValueError("Text model contract error: llm_model_path is required, or generative_models_json from the loaded template must contain the selected LLM.")

    # ChatGPT/OpenAI models are API-backed and should not carry a fake GGUF path.
    if runtime == "chatgpt":
        model_path = ""

    return CinterTextRequest.from_values(
        prompt=prompt,
        system_prompt=system_prompt,
        model_id=model_id,
        model_name=model_name,
        model_path=model_path,
        model_runtime=runtime,
        max_tokens=max_tokens,
        temperature=_optional_contract_value(cinter, query_contract, "llm_temperature", "temperature") or 0.6,
        top_p=_optional_contract_value(cinter, query_contract, "llm_top_p", "top_p") or 0.95,
    )


# Check whether the text request should route to the API-backed ChatGPT path.
def _is_chatgpt_request(request: CinterTextRequest) -> bool:
    return str(getattr(request, "model_runtime", "") or "").strip().lower() == "chatgpt"


# Dispatch text generation to ChatGPT or local GGUF runtime.
async def _generate_text_for_request(request: CinterTextRequest, cinter, user_name: str, be_silent: bool) -> str:
    if _is_chatgpt_request(request):
        from cf.ai.CinterGPT import processPromptTextGPT
        return await processPromptTextGPT(
            prompt=request.prompt,
            cinter=cinter,
            user_name=user_name,
            system_prompt=request.system_prompt,
            be_silent=be_silent,
            model_id=request.model_id or request.model_name,
        )

    return CinterAIRuntime.generate_text(request)




def _strip_model_control_tokens(text: str) -> str:
    value = str(text or "")
    for token in ("<|response|>", "<|assistant|>", "<|im_start|>", "<|im_end|>", "<|user|>", "<|system|>"):
        value = value.replace(token, "")
    if "</think>\n" in value:
        value = value.split("</think>\n", 1)[1]
    if "</think>" in value:
        value = value.split("</think>", 1)[1]
    return value.strip()


def _truncate_repetitive_words(text: str, max_words: int) -> str:
    words = str(text or "").split()
    if len(words) <= max_words:
        return str(text or "").strip()

    seen_counts: dict[str, int] = {}
    out: list[str] = []
    for word in words:
        key = "".join(ch.lower() for ch in word if ch.isalnum())
        if key:
            seen_counts[key] = seen_counts.get(key, 0) + 1
            # Local helper prompts should never repeat the same content word this
            # many times. Cut at the loop instead of logging/returning pages of it.
            if len(key) > 4 and seen_counts[key] > 4:
                break
        out.append(word)
        if len(out) >= max_words:
            break
    return " ".join(out).strip()


def _clean_helper_output(text: str, output_kind: str) -> str:
    kind = str(output_kind or "").strip().lower()
    value = _strip_model_control_tokens(text)
    value = (
        value.replace('"', "")
        .replace("Stable Diffusion Prompt:", "")
        .replace("Stable Diffusion, ", "")
        .replace("Image prompt:", "")
        .replace("Prompt:", "")
        .replace(", under 70 tokens", "")
        .replace("(70 tokens)", "")
        .strip()
    )

    if kind in ("title", "prompt"):
        lower = value.casefold()
        if (not value or any(phrase in lower for phrase in (
                "please write", "use only one visual phrase", "output only", "i understand", "image prompt for the theme"))
                or "•" in value or len(value.splitlines()) > 1):
            raise ValueError("Text model did not return usable artwork text; select an instruction-tuned model")

    if kind == "title":
        value = value.replace("\n", " ").replace("Title:", "").strip()
        if len(value.split()) > 5 or len(value) > 70:
            raise ValueError("Text model did not return a short artwork title")
        return value.strip(" ,.;:-")

    if kind == "prompt":
        value = value.replace("\n", " ").strip()
        value = _truncate_repetitive_words(value, 60)
        # Keep a complete short helper answer when possible. The model sometimes
        # starts looping after a few sentences; the useful prompt is at the front.
        sentence_parts = []
        for part in value.split(". "):
            part = part.strip()
            if not part:
                continue
            sentence_parts.append(part)
            if len(". ".join(sentence_parts).split()) >= 45:
                break
        if sentence_parts:
            value = ". ".join(sentence_parts)
        return value.strip(" ,.;:-")

    return value


#############################################################
#  Image generation stub
#############################################################

# Legacy image prompt stub that reserves an output path but does not run image generation.
async def processImagePrompt(prompt, cinter, user_name):
    """
    Given a text prompt, reserve a file path for an image and return it.

    NOTE:
      - Right now this function does NOT actually generate an image.
      - The Stable Diffusion pipeline code is commented out.
      - This still creates a unique JPEG path in the Progress folder
        so the rest of the system can treat it as a generated image.

    Args:
        prompt (str): Text describing the desired image.
        cinter: Application context (unused here, but kept for API consistency).
        user_name (str): Name/ID of the calling user (unused here).

    Returns:
        str: Full path to where the image would be saved.
    """
    print_log("processImagePrompt " + prompt)

    # Example model id (currently unused, but kept as reference)
    model_id = "runwayml/stable-diffusion-v1-5"

    # Example of how you would load SD (currently disabled):
    # from diffusers import StableDiffusionPipeline
    # pipe = StableDiffusionPipeline.from_pretrained(model_id, torch_dtype=torch.float16)
    # pipe.to("cuda")  # Use GPU if available

    print_log("Generating image (stub)...")
    # image = pipe(prompt).images[0]  # Real generation (disabled)

    print_log("Saving image...")

    # Use current datetime to build a unique filename
    now = datetime.now()
    jpeg_folder_path = cinterforgeProgressImagesPath()
    os.makedirs(jpeg_folder_path, exist_ok=True)

    file_name = now.strftime("%Y-%m-%d_%H-%M-%S.jpg")
    jpeg_path = os.path.join(jpeg_folder_path, file_name)

    # If/when you enable SD, you would save the PIL image here:
    # image.save(jpeg_path)

    print_log("Image path reserved:" +  jpeg_path)
    return jpeg_path


#############################################################
#  Small helper utilities
#############################################################

# Split long generated text into Discord-safe chunks.
def chunk_string(input_string, chunk_size=1900):
    """
    Splits a long string into smaller chunks.

    This is mainly used to ensure we don't exceed message size limits
    (for example, when sending responses to Discord).

    Args:
        input_string (str): The text to split.
        chunk_size (int): Maximum length of each chunk.

    Returns:
        List[str]: List of substring chunks.
    """
    return [
        input_string[i:i + chunk_size]
        for i in range(0, len(input_string), chunk_size)
    ]


#############################################################
#  Summarization (DistilBART)
#############################################################

# Summarize text using the local/downloaded DistilBART helper.
async def summarizePrompt(prompt, cinter, user_name):
    """
    Summarize a given text using a small DistilBART model.

    The model is stored in the CinterForge models folder.
    If it's not found, we download it from Hugging Face the first time.

    Args:
        prompt (str): The text to summarize (possibly URL-encoded).
        cinter:        Application context (has Discord info, machine name, etc.).
        user_name (str): Name/ID of the user who requested the summary.

    Returns:
        str: The summarized text.
    """
    # Build a "conditioned" prompt, mainly for logging
    if hasattr(cinter, "discord_command") and cinter.discord_command:
        conditioned_prompt = (
            f"{user_name} in a Discord channel named "
            f"{cinter.discord_context.channel.name} said: {prompt}"
        )
    else:
        conditioned_prompt = "You are Cinter. Be brief in your response. " + prompt

    print_log(conditioned_prompt)

    # Model will live under: <CinterForgeModels>/distilbart-cnn-12-6
    model_folder = cinterforgeDLCInstallPath()
    os.makedirs(model_folder, exist_ok=True)
    model_path = os.path.join(model_folder, "distilbart-cnn-12-6")
    print_log(f"Loading summarization model from: {model_path}")

    # Download model repo once if missing
    if not os.path.exists(model_path):
        print_log("Downloading summarization model...")
        if hasattr(cinter, "discord_command") and cinter.discord_command:
            await cinter.discord_context.send(
                f"{cinter.machineName}: "
                "Model missing - Downloading summarization model: sshleifer/distilbart-cnn-12-6"
            )
        snapshot_download(
            repo_id="sshleifer/distilbart-cnn-12-6",
            local_dir=model_path
        )

    # Create a summarization pipeline
    summarizer = pipeline("summarization", model=model_path)

    # Decode the prompt (in case it came URL-encoded)
    decoded_prompt = urllib.parse.unquote(prompt)

    # Generate the summary; configuration can be tuned if needed
    result = summarizer(
        decoded_prompt,
        max_length=20,
        min_length=2,
        do_sample=True
    )[0]["summary_text"]

    # Optionally send to Discord
    if hasattr(cinter, "discord_command") and cinter.discord_command:
        if user_name == "local":
            await cinter.cinterGeneral.send(result)
        else:
            await cinter.discord_context.send(result)

    print_log("Summarized text:" +  result)
    return result


#############################################################
#  General chat text generation (SmolLM3)
#############################################################

# Generate prompt/chat text using the strict LLM runtime contract.
async def processPromptText(prompt, cinter, user_name, system_prompt, be_silent, *, rag_query=None, rag_sources=(),
                            conversation_mode="", conversation_history=()):
    """
    Generate a chat-style response through CinterAIRuntime.

    SmolLM is now expected to be delivered as a local GGUF model described by the
    generated `generative_models.json` manifest.  The old hardcoded
    HuggingFaceTB/SmolLM3-3B Transformers folder path is intentionally gone; model
    selection now follows the same DLC/runtime manifest as Forge.
    """
    request_prompt = _request_prompt_value(prompt, cinter)
    print_log(f"processPromptText {request_prompt}")

    decoded_prompt, query_contract = _extract_contract_params_from_text(request_prompt)
    output_kind = _optional_contract_value(cinter, query_contract, "llm_output_kind")

    # Text generation uses the explicit request contract. No backend defaults,
    # manifest guessing, or dropdown-text parsing.
    request = _text_request_from_contract(
        prompt=decoded_prompt,
        system_prompt=system_prompt,
        cinter=cinter,
        query_contract=query_contract,
    )

    request.rag_query = rag_query
    request.rag_sources = tuple(rag_sources)
    request.conversation_mode = conversation_mode or ("helper" if output_kind in ("title", "prompt") else "")
    request.conversation_history = tuple(conversation_history)

    print_log(
        "Text runtime selection: "
        + f"runtime={request.model_runtime}, id={request.model_id}, name={request.model_name}, path={request.model_path}"
    )

    generated_text = await _generate_text_for_request(request, cinter, user_name, be_silent)
    raw_for_log = generated_text if len(generated_text) <= 1000 else (generated_text[:1000] + "... [truncated]")
    print_log("Raw generated text: " + raw_for_log)

    # Conversation prose is not an image-prompt or title helper result. Preserve
    # punctuation and formatting (including quoted dialogue).
    generated_text = (_strip_model_control_tokens(generated_text) if conversation_mode
                      else _clean_helper_output(generated_text, output_kind))

    string_chunks = chunk_string(generated_text)

    if hasattr(cinter, "discord_command") and cinter.discord_command and not be_silent:
        if user_name == "local":
            for chunk in string_chunks:
                await cinter.cinterGeneral.send(chunk)
        else:
            for chunk in string_chunks:
                await cinter.discord_context.send(chunk)

    return generated_text


#############################################################
#  Title generation (short art titles using SmolLM3)
#############################################################

# Generate a concise artwork title using the same strict LLM contract.
async def processPromptTitle(prompt, cinter, user_name):
    """Generate a short title using the same strict text-model request contract.

    No hardcoded model path. No Transformers path. No downloads.
    The model/runtime/path must arrive in the same request contract used by
    processPromptText.
    """
    title_system_prompt = (
        "You create short artwork titles. "
        "Return only a two to five word title. No quotes. No commentary."
    )

    request_prompt = _request_prompt_value(prompt, cinter)
    clean_prompt, query_contract = _extract_contract_params_from_text(request_prompt)
    if not clean_prompt.strip():
        raise ValueError("Enter an image prompt before generating a title")
    title_prompt = (
        f"Art was generated with the following prompt: {clean_prompt}. "
        "Provide a brief title."
    )

    request = _text_request_from_contract(
        prompt=title_prompt,
        system_prompt=title_system_prompt,
        cinter=cinter,
        query_contract=query_contract,
    )

    print_log(
        "Title runtime selection: "
        + f"runtime={request.model_runtime}, id={request.model_id}, name={request.model_name}, path={request.model_path}"
    )

    request.conversation_mode = "helper"
    generated_title = (await _generate_text_for_request(request, cinter, user_name, True)).strip()

    return _clean_helper_output(generated_title, "title")



# Batch-generate prompt/title pairs for Discord workflows.
async def generate_prompts(cinter):
    """
    Generate multiple Stable Diffusion prompts for a given category.

    Expects `cinter.commandString` to contain something like:
        "generate_prompts?MACHINE_NAME, USER_NAME, 100 Science fiction"

    Parsing rules:
      - First part after '?' is the full string.
      - Split by ", " -> [machine, user, rest...]
      - The first token of 'rest' is the number of prompts.
      - Remaining text is used as the category/description.

    For each prompt:
      1. Ask SmolLM3 for a SD prompt.
      2. Ask SmolLM3 again to generate a title for that prompt.

    Args:
        cinter: Application context; commandString, Discord, etc. live here.
    """
    print_log("generate_prompts " + cinter.commandString)


    # Strip off the command name: "generate_prompts?"
    offset = len("generate_prompts?")
    prompt1 = cinter.commandString[offset:]

    # Split into [machine_name, user_name, rest...]
    prompt_array = prompt1.split(", ")
    del prompt_array[:2]  # remove machine + user

    # Join remaining parts back into a single string
    prompt = " ".join(prompt_array)
    regParamString = urllib.parse.unquote(prompt)

    print_log("generate_prompts decoded:" +  regParamString)

    # First token is number of prompts; rest is the category string
    num_prompts = int(regParamString.split(" ")[0])
    category_offset = len(str(num_prompts)) + 1
    categories = regParamString[category_offset:]

    print_log(f"categories: {categories}")
    print_log(f"num_prompts: {num_prompts}")

    if hasattr(cinter, "discord_command") and cinter.discord_command:
        await cinter.discord_context.send(
            f"{cinter.machineName}: Generating prompts using '{regParamString}'"
        )

    base_prompt = (
        "Generate a Stable Diffusion Prompt with a "
        f"{categories} theme that is less than 70 tokens long."
    )

    # Loop N times, generating (prompt, title) pairs
    for category_index in range(num_prompts):
        if hasattr(cinter, "discord_command") and cinter.discord_command:
            result = await processPromptText(
                base_prompt,
                cinter,
                cinter.machineName,
                system_prompt=(
                    "/no_think You are a helpful AI named Cinter. You are brief in your "
                    "responses. Do NOT include (token, count, Stable, Diffusion) "
                    "in your responses."
                ),
                be_silent=True,  # don't spam intermediate prompt text
            )
            await processPromptTitle(result, cinter, cinter.machineName)

    if hasattr(cinter, "discord_command") and cinter.discord_command:
        await cinter.discord_context.send(
            f"{cinter.machineName}: Prompts Generated!"
        )


#############################################################
#  HTTP / Discord command handlers
#############################################################

# HTTP/Discord entry point for summarize? commands.
async def handleSummarizeCommand(cinter, user_name):
    """
    Entry point for HTTP/Discord `summarize?` command.

    Expected format in cinter.commandString:
        "summarize?MACHINE_NAME, USER_NAME, <text...>"

    This:
      1. Extracts and decodes the text after the machine + user.
      2. Calls summarizePrompt().
      3. Sends the result back via HTTP if available.

    Args:
        cinter: Application context (contains commandString, httpRequest, etc.).
        user_name (str): Name/ID of the caller.
    """

    # Remove the "summarize?" prefix
    offset = len("summarize?")
    prompt1 = cinter.commandString[offset:]

    # Split into [machine_name, user_name, rest...]
    prompt_array = prompt1.split(", ")
    del prompt_array[:2]
    prompt = " ".join(prompt_array)

    cinter.prompt = urllib.parse.unquote(prompt)

    print_log("Summarize:" +  cinter.prompt)
    cinter.responseText = await summarizePrompt(
        cinter.prompt, cinter, user_name
    )

    print_log("Response to summarize:" +  cinter.responseText)

    # If we're handling an HTTP request, write the response text back
    if hasattr(cinter, "httpRequest"):
        cinter.httpRequest.send_response(200)
        cinter.httpRequest.send_header("Content-type", "text/plain")
        cinter.httpRequest.end_headers()
        cinter.httpRequest.wfile.write(bytes(cinter.responseText, "utf-8"))

    return cinter


# HTTP entry point for normalized /chat?prompt=... requests.
async def handleTextChatCommand(cinter, user_name):
    """Handle normalized `/chat?prompt=...&llm_model_*...` text requests."""
    payload = _command_payload(cinter, "chat")
    print_log("handleTextChatCommand:" + payload)

    cinter.prompt, _ = _parse_text_query_fields(payload)
    print_log("handleTextChatCommand prompt:" + cinter.prompt)

    cinter.responseText = await processPromptText(
        payload,
        cinter,
        user_name,
        system_prompt=(
            "You write concise useful answers. "
            "When asked for an image prompt, output only the requested prompt text."
        ),
        be_silent=False,
    )

    response_for_log = cinter.responseText if len(cinter.responseText) <= 1000 else (cinter.responseText[:1000] + "... [truncated]")
    print_log("Response to prompt:" + response_for_log)
    _write_text_http_response(cinter, cinter.responseText)
    return cinter


# HTTP entry point for normalized /title?prompt=... requests.
async def handleTitleCommand(cinter, user_name):
    """Handle normalized `/title?prompt=...&llm_model_*...` text requests."""
    print_log("handleTitleCommand")

    payload = _command_payload(cinter, "title")
    print_log("Title payload:" + payload)

    cinter.prompt, _ = _parse_text_query_fields(payload)
    print_log("Title prompt:" + cinter.prompt)

    cinter.responseText = await processPromptTitle(payload, cinter, user_name)

    print_log("Response to title:" + cinter.responseText)
    _write_text_http_response(cinter, cinter.responseText)
    return cinter


# Legacy think? entry point using the chat text runtime.
async def handleTextThinkCommand(cinter, user_name):
    """
    Entry point for HTTP/Discord `think?` command.

    Expected format:
        "think?MACHINE_NAME, USER_NAME, <text...>"

    This uses the same model as chat, but switches to a slightly different
    persona ("Cinter") via the system prompt.
    """

    offset = len("think?")
    prompt1 = cinter.commandString[offset:]

    prompt_array = prompt1.split(", ")
    del prompt_array[:2]
    prompt_string = " ".join(prompt_array)

    cinter.prompt = urllib.parse.unquote(prompt_string)
    print_log("handleTextThinkCommand:" +  cinter.prompt)

    cinter.responseText = await processPromptText(
        cinter.prompt,
        cinter,
        user_name,
        system_prompt=(
            "You are a helpful AI assistant named Cinter. "
            "You are brief in your responses."
        ),
        be_silent=False,
    )

    print_log("Response to prompt:" +  cinter.responseText)

    if hasattr(cinter, "httpRequest"):
        cinter.httpRequest.send_response(200)
        cinter.httpRequest.send_header("Content-type", "text/plain")
        cinter.httpRequest.end_headers()
        cinter.httpRequest.wfile.write(bytes(cinter.responseText, "utf-8"))

    return cinter


