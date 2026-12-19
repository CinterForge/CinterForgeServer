"""CinterAIRuntime - runtime adapters for CinterForge AI models.

This module owns model loading, model caching, and runtime-specific inference.
CinterDraw and CinterSpeak should parse requests and route responses; they should not
need to know how Diffusers, ONNX Runtime, or llama.cpp are initialized.

Supported runtimes without adding new dependencies:
  - diffusers: StableDiffusionPipeline / StableDiffusionXLPipeline
  - onnx:      Optimum ORT Stable Diffusion pipelines + ONNX Runtime providers
  - gguf:      llama-cpp-python for local SmolLM/LLM files
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
import gc
import json
import math
import os
import platform as platform_module
import re
import shlex
import subprocess
import sys
import tempfile
import glob
import time


# ---------------------------------------------------------------------------
# Production runtime network policy
# ---------------------------------------------------------------------------
# Runtime inference must never download model assets.
# Model acquisition belongs to installer/DLC/update tooling only.
#
# These flags make Hugging Face ecosystem libraries fail fast if a code path
# accidentally tries to resolve missing files from the network.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("DIFFUSERS_OFFLINE", "1")
os.environ.setdefault("HF_DATASETS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


# Runtime guard: require a real local model file and reject missing/wrong-suffix inputs early.
def enforce_local_runtime_file(path_value: str, suffixes: tuple[str, ...], label: str) -> str:
    raw = str(path_value or "").strip()
    if not raw:
        raise ValueError(f"{label} requires an explicit local file path.")

    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = path.resolve()

    if not path.is_file():
        raise FileNotFoundError(f"{label} file not found: {path}")

    lower_name = path.name.lower()
    allowed = tuple(s.lower() for s in suffixes)
    if allowed and not lower_name.endswith(allowed):
        raise ValueError(f"{label} must be one of {allowed}; got: {path}")

    return str(path)


# Runtime guard: require a real local model directory before passing paths to model loaders.
def enforce_local_runtime_directory(path_value: str, label: str) -> str:
    raw = str(path_value or "").strip()
    if not raw:
        raise ValueError(f"{label} requires an explicit local directory path.")

    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = path.resolve()

    if not path.is_dir():
        raise FileNotFoundError(f"{label} directory not found: {path}")

    return str(path)


# Runtime guard: block remote URLs/repo ids so inference never downloads assets.
def reject_remote_model_reference(path_value: str, label: str) -> None:
    raw = str(path_value or "").strip()
    if not raw:
        return

    lowered = raw.lower()
    if "://" in lowered or lowered.startswith(("hf:", "huggingface:", "http:", "https:")):
        raise ValueError(f"{label} must be a local path, not a remote model reference: {raw}")

    # Hugging Face repo IDs commonly look like owner/repo and are relative paths.
    # Relative filesystem paths are allowed only if they exist after resolution.
    # Missing relative paths fail through enforce_local_* rather than being passed
    # to from_pretrained(), which would otherwise attempt a download.

import torch
from PIL import Image, ImageOps

from cf.io.CinterLog import print_log
from cf.io.CinterFileIO import cinterforgeDLCInstallPath, cinterforgeDLCAssetPath, cinterforgeScansPath, cinterforgeProgressImagesPath, has_nvidia_gpu
from cf.ai.CinterAIManifest import CinterAIModel, get_manifest


_STYLE_ENTRY_RE = re.compile(r"^\s*(.+?)\s*([+-])\s*([-+]?\d*\.?\d+)\s*\|\s*(.+?)\s*$")


# Normalize arbitrary form/manifest values into trimmed strings.
def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _is_remote_reference(path_value: str) -> bool:
    text = str(path_value or "").strip().lower()
    return "://" in text or text.startswith(("hf:", "huggingface:", "http:", "https:"))


def resolve_dlc_runtime_path(path_value: str) -> str:
    """Resolve a manifest/data path through CinterFileIO.

    Disk layout belongs to CinterFileIO.  Runtime code does not search, walk,
    sanitize, or guess alternate roots.
    """
    raw = str(path_value or "").strip()
    if not raw or _is_remote_reference(raw):
        return raw
    return cinterforgeDLCAssetPath(raw)



# Platform helper used for device/runtime routing.
def is_macos() -> bool:
    return platform_module.system() == "Darwin"


# Check PyTorch MPS availability without crashing on older torch/platform builds.
def mps_is_available() -> bool:
    try:
        mps = getattr(torch.backends, "mps", None)
        return bool(mps is not None and mps.is_available())
    except Exception:
        return False


# Platform helper used for DirectML/ONNX routing.
def is_windows() -> bool:
    return platform_module.system() == "Windows"


# True when local Diffusers should prefer Apple MPS.
def has_apple_silicon_mps() -> bool:
    """True when this Mac can use PyTorch/MPS.

    macOS is a first-class target for CinterForge.  We intentionally prefer MPS
    before CPU and do not route Apple Silicon through ONNX/CPU unless the user
    explicitly selected an ONNX model.
    """
    return is_macos() and mps_is_available()


# Choose the torch device for Diffusers generation.
def preferred_torch_device() -> str:
    """Return the best local torch device for Diffusers-style models.

    Priority:
      1. Apple Silicon/macOS with MPS -> mps
      2. NVIDIA CUDA machine       -> cuda
      3. Everything else           -> cpu

    AMD Windows is handled by the image runtime factory: if an ONNX build is
    available, it routes to ONNX Runtime/DirectML instead of forcing PyTorch CPU.
    """
    if has_apple_silicon_mps():
        return "mps"
    if has_nvidia_gpu():
        return "cuda"
    return "cpu"


def windows_directml_prefers_onnx() -> bool:
    """True on Windows machines that should not be offered/forced into PyTorch Diffusers.

    NVIDIA Windows uses CUDA through PyTorch and is allowed to run the normal
    safetensors/Diffusers rows.  Non-NVIDIA Windows machines, including AMD
    Ryzen/DirectML systems, should use installed ONNX model folders instead.
    """
    return is_windows() and not has_nvidia_gpu()


def _onnx_pipeline_dir_exists(path_value: str) -> bool:
    """Return true only for an installed ONNX/Optimum pipeline directory."""
    try:
        root = Path(path_value).expanduser()
        if not root.is_dir():
            return False
        if (root / "model_index.json").is_file():
            return True
        # ONNX DLC folders are shallow component layouts; this verifies install
        # presence without treating an empty DLC folder as usable.
        for child in root.rglob("*.onnx"):
            if child.is_file():
                return True
    except Exception:
        pass
    return False


def _resolve_installed_onnx_relative(relative_path: str) -> str:
    """Return the DLC-relative ONNX path only when that installed folder is usable."""
    raw = str(relative_path or "").strip().replace("\\", "/").lstrip("/")
    if not raw:
        return ""
    try:
        resolved = cinterforgeDLCAssetPath(raw)
        if _onnx_pipeline_dir_exists(resolved):
            return raw
    except Exception:
        pass
    return ""


def _relative_model_path_from_absolute(path_value: str) -> str:
    """Return a Models-relative path for a discovered installed model folder."""
    try:
        root = Path(cinterforgeDLCInstallPath()).resolve()
        path = Path(path_value).resolve()
        return str(path.relative_to(root)).replace("\\", "/")
    except Exception:
        return ""


def _request_family_text(model_id: str, model_name: str, family: str, model_path: str, base_path: str = "") -> str:
    return " ".join(str(v or "") for v in (model_id, model_name, family, model_path, base_path)).lower()


def _directml_onnx_fallback_path(model_id: str, model_name: str, family: str, model_path: str, base_path: str = "") -> str:
    """Find an installed ONNX replacement for a stale Diffusers request.

    Release/Production can have the NVIDIA safetensors DLC absent while the AMD
    DirectML ONNX DLC is installed.  A stale Forge form must not submit the
    safetensors row on Ryzen; this maps by declared family/id and only returns
    a path that actually exists on disk.
    """
    if not windows_directml_prefers_onnx():
        return ""

    text = _request_family_text(model_id, model_name, family, model_path, base_path)
    candidates: list[str] = []

    if "sdxl" in text or "sd_xl" in text or "xl" in text:
        if "turbo" in text:
            candidates.extend([
                "SDXL ONNX Turbo/sdxl-turbo-amd",
                "SDXL ONNX Turbo/sdxl-turbo-ryzen",
            ])
        candidates.extend([
            "SDXL ONNX Base/sdxl-1-0-base-amd",
            "SDXL ONNX/sdxl-1-0-base-amd",
            "SDXL Base/sdxl-1-0-base/onnx",
        ])
    if "sd15" in text or "sd 1.5" in text or "sd1.5" in text or "stable-diffusion-1-5" in text or family == "sd15":
        candidates.extend([
            "SD 1.5 ONNX/stable-diffusion-1-5-amd",
            "SD 1.5 ONNX/stable-diffusion-1-5-ryzen",
            "SD 1.5 ONNX/stable-diffusion-1-5",
            "SD 1.5/stable-diffusion-1-5/onnx",
        ])

    seen: set[str] = set()
    for candidate in candidates:
        key = candidate.replace("\\", "/").lower()
        if key in seen:
            continue
        seen.add(key)
        resolved = _resolve_installed_onnx_relative(candidate)
        if resolved:
            return resolved

    # Last resort: scan the installed Models root for ONNX folders matching the
    # requested family.  This is still install-state driven; it does not download
    # or guess a model that is not present.
    try:
        models_root = Path(cinterforgeDLCAssetPath(""))
        family_terms = []
        if "sdxl" in text or "sd_xl" in text or "xl" in text:
            family_terms = ["sdxl", "sd_xl", "xl"]
        elif "sd15" in text or "sd 1.5" in text or "sd1.5" in text or "stable-diffusion-1-5" in text or family == "sd15":
            family_terms = ["sd 1.5", "sd15", "stable-diffusion-1-5"]
        if models_root.is_dir() and family_terms:
            for root, dirs, files in os.walk(models_root):
                root_path = Path(root)
                rel_text = str(root_path.relative_to(models_root)).replace("\\", "/").lower()
                if "onnx" not in rel_text and "amd" not in rel_text and "ryzen" not in rel_text and "directml" not in rel_text:
                    continue
                if not any(term in rel_text for term in family_terms):
                    continue
                if _onnx_pipeline_dir_exists(str(root_path)):
                    rel = _relative_model_path_from_absolute(str(root_path))
                    if rel:
                        return rel
    except Exception as exc:
        print_log(f"DirectML ONNX fallback scan skipped: {exc}")

    return ""


# Choose Diffusers vs ONNX based on selected model, baked outputs, and local hardware.
def preferred_image_runtime(request: Any) -> str:
    """Choose the runtime requested by declared model data.

    Do not silently convert explicit ONNX selections to baked Diffusers on
    NVIDIA.  NVIDIA is how we validate Optimum/ONNX exports when CUDAExecutionProvider
    is available.  macOS remains Diffusers/MPS for SD/SDXL checkpoints and fails
    clearly for explicit ONNX/RyzenAI selections.
    """
    extra = getattr(request, "extra", {}) or {}
    if _clean_text(extra.get("workflow_runtime", "")).lower() == "cubemap-panorama":
        return "workflow"

    explicit = _clean_text(getattr(request, "model_runtime", "")).lower()
    onnx_path = _clean_text(getattr(request, "model_onnx_path", ""))

    if explicit == "ryzenai":
        return "ryzenai"

    if explicit == "onnx":
        return "onnx"

    if explicit in {"diffusers", "diffusers-single-file", "torch", "safetensors"}:
        return "diffusers"

    if is_windows() and onnx_path and os.path.isdir(onnx_path):
        return "onnx"

    return "diffusers"

# Read one form field from Cinter form dictionaries that may store wrapper objects.
def _form_value(form: dict, key: str, default: str = "") -> str:
    if not form or key not in form:
        return default
    item = form.get(key)
    value = getattr(item, "value", item)
    if value is None:
        return default
    return str(value)


# Read an integer form field with a safe default.
def _form_int(form: dict, key: str, default: int) -> int:
    try:
        return int(float(_form_value(form, key, str(default)) or default))
    except Exception:
        return default


# Read a float form field with a safe default.
def _form_float(form: dict, key: str, default: float) -> float:
    try:
        return float(_form_value(form, key, str(default)) or default)
    except Exception:
        return default


# Convert the UI match slider value into the numeric value expected by custom pipelines.
def normalize_match_amount(value: Any) -> float:
    try:
        return float(value) / 5.0
    except Exception:
        return 1.0


# Parse the LoRA descriptor contract: [prompt_token+weight|file.safetensors].
def parse_style_descriptor(desc: str) -> list[tuple[str, str, float, str]]:
    """Parse `[token+1.0|file.safetensors]` style descriptors."""
    text = _clean_text(desc)
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    if not text:
        return []

    out: list[tuple[str, str, float, str]] = []
    for part in [p.strip() for p in text.split(",") if p.strip()]:
        m = _STYLE_ENTRY_RE.match(part)
        if not m:
            continue
        key = m.group(1).strip()
        sign = m.group(2).strip()
        weight = max(0.0, min(1.5, float(m.group(3).strip())))
        file_name = m.group(4).strip()
        if key and file_name:
            out.append((key, sign, weight, file_name))
    return out


# Add required LoRA trigger tokens to the prompt when the user did not already type them.
def maybe_inject_tokens(prompt: str, entries: list[tuple[str, str, float, str]]) -> str:
    prompt = prompt or ""
    prompt_lc = prompt.lower()
    to_add = []
    for key, sign, _weight, _file_name in entries:
        if sign == "+" and key.lower() not in prompt_lc:
            to_add.append(key)
    return (", ".join(to_add) + ", " + prompt) if to_add else prompt


# Filename/path heuristic for distinguishing SDXL LoRAs.
def _looks_sdxl_lora(path_or_name: str) -> bool:
    text = str(path_or_name or "").lower()
    return "sdxl" in text or "_xl" in text or "-xl" in text or " xl" in text


# Filename/path heuristic for distinguishing SD1.5 LoRAs.
def _looks_sd15_lora(path_or_name: str) -> bool:
    text = str(path_or_name or "").lower()
    return "sd1.5" in text or "sd-15" in text or "sd15" in text or "stable-diffusion-1-5" in text


# Prevent obvious SD1.5/SDXL LoRA-family mismatches before loading adapters.
def lora_compatible_with_request(path_or_name: str, request: "CinterImageRequest") -> bool:
    family = _clean_text(getattr(request, "model_family", "")).lower()
    load_path = _clean_text(request.load_path() if hasattr(request, "load_path") else "").lower()
    text = (str(path_or_name or "") + " " + load_path).lower()

    if family in {"sd15", "sd1.5"}:
        return not _looks_sdxl_lora(text)
    if family == "sdxl":
        # SDXL should not try SD1.5 LoRAs. Unknown names are allowed because many
        # LoRAs do not encode family in the filename.
        return not (_looks_sd15_lora(path_or_name) and not _looks_sdxl_lora(path_or_name))
    return True


# Resolve the selected LoRA filename against form fields, DLC folders, and manifest-provided paths.


# Runtime classification based on declared tab/model data only.
# These helpers intentionally do not scan model folders.
def _declared_model_text(form: dict | None, model: CinterAIModel | None = None) -> str:
    parts = []
    form = form or {}
    for key in (
        "model_bucket", "model_dlc_name", "model_dlc_path", "model_name",
        "model_id", "model_path", "model_output_path", "model_file_name",
        "model_repo_id", "model_model_uri", "model_card_uri",
    ):
        parts.append(_form_value(form, key, ""))
    if model is not None:
        parts.extend([
            model.bucket, model.dlc_name, model.dlc_path, model.name, model.id,
            model.model_path, model.model_output_path, model.file_name,
            model.repo_id, model.model_uri, model.card_uri,
        ])
    return " ".join(str(part or "") for part in parts).lower()


def _declared_family_from_text(text: str) -> str:
    if "sdxl" in text or "sd xl" in text or "sd_xl" in text or "stable-diffusion-xl" in text:
        return "sdxl"
    if "sd 1.5" in text or "sd1.5" in text or "sd15" in text or "stable-diffusion-1-5" in text or "stable-diffusion-1.5" in text:
        return "sd15"
    return ""


def _declared_is_ryzenai_text(text: str) -> bool:
    return "ryzen" in text or "amdnpu" in text


def _declared_is_onnx_text(text: str) -> bool:
    return "onnx" in text or "amdgpu" in text or "directml" in text


def _declared_file_name(form: dict | None, model: CinterAIModel | None = None) -> str:
    value = _form_value(form or {}, "model_file_name", "")
    if not value and model is not None:
        value = model.file_name
    value = str(value or "").strip()
    if "|" in value:
        value = value.split("|")[-1].strip()
    if value.lower() in {"", "na", "n/a", "none", "whole_repo_required"}:
        return ""
    return value


def _join_declared_model_file(root_value: str, file_name: str) -> str:
    root = str(root_value or "").strip()
    name = str(file_name or "").strip()
    if not root or not name:
        return ""
    if root.lower().endswith((".safetensors", ".ckpt", ".onnx", ".gguf")):
        return root
    return str(Path(root) / name)

def resolve_lora_file(file_name: str, request: "CinterImageRequest") -> str:
    """Resolve one LoRA adapter from the explicit request contract.

    Style descriptors intentionally carry only the trigger token and the adapter
    filename (``[ token+1.0|adapter.safetensors ]``).  The actual install
    location is model-DLC data under the canonical Models root.  Resolve exact
    filenames deterministically inside that root instead of accidentally looking
    only at ``Models/<filename>``, which made valid installed DLC LoRAs appear
    missing.
    """
    raw_name = str(file_name or "").strip()
    if "|" in raw_name:
        raw_name = raw_name.split("|")[-1].strip()
    raw_name = raw_name.replace("\\", "/")
    requested_name = os.path.basename(raw_name)

    def _existing_exact(path_value: str) -> str:
        path = resolve_dlc_runtime_path(path_value)
        if path and os.path.isfile(path):
            return path
        return ""

    # First honor fully-resolved LoRA entries supplied by the frontend contract.
    for entry in getattr(request, "model_loras", []) or []:
        entry_path = str(entry.get("path") or "").strip()
        entry_file = str(entry.get("file_name") or os.path.basename(entry_path)).strip()
        if requested_name and entry_file and os.path.basename(entry_file) != requested_name:
            continue
        hit = _existing_exact(entry_path)
        if hit:
            return hit

    # Then honor the single legacy model_lora_path field.
    path_value = str(getattr(request, "model_lora_path", "") or "").strip()
    if path_value and (not requested_name or os.path.basename(path_value) == requested_name):
        hit = _existing_exact(path_value)
        if hit:
            return hit

    if raw_name:
        hit = _existing_exact(raw_name)
        if hit:
            return hit

    # Last resort for descriptor-only requests: exact basename search inside the
    # canonical Models root.  This is not a loose fallback outside product data;
    # it only resolves installed DLC files whose descriptors intentionally omit
    # their DLC folder.
    if not requested_name:
        return ""

    models_root = cinterforgeDLCInstallPath()
    def _norm_lora_name(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", os.path.splitext(os.path.basename(str(value or "")))[0].lower())

    candidates = []
    for candidate in glob.glob(os.path.join(models_root, "**", requested_name), recursive=True):
        try:
            real = os.path.realpath(candidate)
            if os.path.isfile(real):
                candidates.append(real)
        except Exception:
            continue

    if not candidates:
        # Some manifests/descriptors use a display-normalized adapter filename while
        # the installed DLC file keeps slightly different punctuation/case.  Keep
        # the search bounded to Models and require an exact normalized basename
        # match so we still fail loudly for genuinely missing adapters.
        requested_norm = _norm_lora_name(requested_name)
        if requested_norm:
            for candidate in glob.glob(os.path.join(models_root, "**", "*.safetensors"), recursive=True):
                try:
                    real = os.path.realpath(candidate)
                    if os.path.isfile(real) and _norm_lora_name(real) == requested_norm:
                        candidates.append(real)
                except Exception:
                    continue
            if candidates:
                print_log(f"Resolved style LoRA {requested_name} via normalized DLC filename match")

    if not candidates:
        fallback = resolve_dlc_runtime_path(raw_name)
        print_log(f"Style LoRA descriptor file not found in Models tree: requested={requested_name} models_root={models_root} fallback={fallback}")
        return fallback

    candidates = sorted(set(candidates))
    base_text = " ".join([
        str(getattr(request, "model_id", "") or ""),
        str(getattr(request, "model_name", "") or ""),
        str(getattr(request, "model_path", "") or ""),
        str(getattr(request, "model_file_path", "") or ""),
        str(getattr(request, "model_base_path", "") or ""),
    ]).lower()

    folder_preferences = []
    if "sdxl lightning" in base_text or "lightning" in base_text:
        folder_preferences.append(os.path.join("DLC", "SDXL Lightning"))
    if "sdxl turbo" in base_text or "turbo" in base_text:
        folder_preferences.append(os.path.join("DLC", "SDXL Turbo"))
    if "sdxl" in base_text:
        folder_preferences.append(os.path.join("DLC", "SDXL Base"))
    if "sd 1.5" in base_text or "sd15" in base_text or "stable-diffusion-1-5" in base_text:
        folder_preferences.append(os.path.join("DLC", "SD 1.5"))

    normalized_candidates = [(c, c.replace("\\", "/")) for c in candidates]
    for pref in folder_preferences:
        pref_norm = pref.replace("\\", "/") + "/"
        matches = [c for c, norm in normalized_candidates if pref_norm in norm]
        if len(matches) == 1:
            print_log(f"Resolved style LoRA {requested_name} via DLC folder: {matches[0]}")
            return matches[0]
        if len(matches) > 1:
            chosen = sorted(matches)[0]
            print_log(f"Resolved style LoRA {requested_name} via DLC folder with multiple exact matches; using {chosen}")
            return chosen

    chosen = candidates[0]
    if len(candidates) > 1:
        print_log(f"Resolved style LoRA {requested_name} from multiple exact DLC matches without base-folder hint; using {chosen}")
    else:
        print_log(f"Resolved style LoRA {requested_name} via exact DLC filename: {chosen}")
    return chosen


@dataclass
# Normalized image generation request assembled from Forge hidden fields and manifest rows.
class CinterImageRequest:
    """Normalized image generation request."""

    prompt: str
    negative_prompt: str = ""
    steps: int = 20
    seed: int = 0
    width: int = 1024
    height: int = 1024
    match_amount: float = 1.0
    style_description: str = ""
    source_image_path: str = ""
    source_strength: float = 0.3
    model_id: str = ""
    model_name: str = ""
    model_runtime: str = ""
    model_family: str = ""
    model_path: str = ""
    model_file_path: str = ""
    model_original_config_path: str = ""
    model_onnx_path: str = ""
    model_baked_diffusers_path: str = ""
    model_lora_path: str = ""
    model_loras: list[dict[str, Any]] = field(default_factory=list)
    model_base_path: str = ""
    callback_on_step_end: Callable | None = None
    selected_model: CinterAIModel | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    # True only when a real source image file exists; this controls img2img and step compensation.
    def use_img2img(self) -> bool:
        return bool(self.source_image_path and os.path.isfile(self.source_image_path))

    @classmethod
    # Build a CinterImageRequest from the Cinter form contract and generated model manifest.
    def from_cinter(cls, cinter: Any, callback_on_step_end: Callable | None = None) -> "CinterImageRequest":
        form = getattr(cinter, "form", {}) or {}
        source_image_uri = _form_value(form, "source_image_uri", "")
        source_path = os.path.join(cinterforgeScansPath(), source_image_uri) if source_image_uri else ""
        source_strength = 0.3
        if _form_value(form, "source_image_strength", ""):
            source_strength = 1.0 - (_form_float(form, "source_image_strength", 70.0) / 100.0)

        # ------------------------------------------------------------------
        # Image generation must be driven by the explicit request contract.
        # Do NOT load generative_models.json here. The frontend/plugin has the
        # currently loaded template package and must submit the resolved base
        # model + optional LoRA adapter fields. If those fields are missing or
        # wrong, fail here so the request can be fixed instead of guessing from
        # a stale/global website manifest.
        # ------------------------------------------------------------------
        model_id = _form_value(form, "model_id", "").strip()
        model_name = _form_value(form, "model_name", "").strip()
        runtime = _form_value(form, "model_runtime", "").strip().lower()
        family = _form_value(form, "model_family", "").strip().lower()
        model_path = _form_value(form, "model_path", "").strip()
        file_path = (_form_value(form, "model_file_path", "") or _form_value(form, "model_output_path", "")).strip()
        original_config_path = _form_value(form, "model_original_config_path", "").strip()
        onnx_path = (_form_value(form, "model_onnx_dir", "") or _form_value(form, "model_onnx_path", "")).strip()
        baked_path = (_form_value(form, "model_baked_diffusers_dir", "") or _form_value(form, "model_baked_diffusers_path", "")).strip()
        base_model_id = (_form_value(form, "model_base_model_id", "") or _form_value(form, "base_model_id", "")).strip()
        base_path = (_form_value(form, "model_base_path", "") or _form_value(form, "base_path", "")).strip()
        lora_id = (_form_value(form, "model_lora_model_id", "") or _form_value(form, "style_lora_id", "") or _form_value(form, "style_lora_preset", "")).strip()
        lora_path = (_form_value(form, "model_lora_path", "") or _form_value(form, "style_lora_path", "") or _form_value(form, "lora_path", "")).strip()
        model_loras_json = _form_value(form, "model_loras_json", "").strip()

        # A LoRA request carries the selected base checkpoint explicitly as
        # model_base_path. Treat that field as the base pipeline file when the
        # older model_file_path alias is absent. This is not manifest lookup or
        # path inference: both values come from the submitted request contract.
        if not file_path and lora_path and base_path:
            file_path = base_path

        model_loras: list[dict[str, Any]] = []
        if model_loras_json:
            try:
                parsed_loras = json.loads(model_loras_json)
            except Exception as exc:
                raise ValueError(f"Image request contract error: model_loras_json is invalid JSON: {exc}")
            if not isinstance(parsed_loras, list):
                raise ValueError("Image request contract error: model_loras_json must be a JSON array.")
            for index, entry in enumerate(parsed_loras):
                if not isinstance(entry, dict):
                    raise ValueError(f"Image request contract error: model_loras_json[{index}] must be an object.")
                entry_id = str(entry.get("id") or entry.get("model_id") or "").strip()
                entry_path = str(entry.get("path") or entry.get("lora_path") or "").strip()
                entry_weight = entry.get("weight", 1.0)
                try:
                    entry_weight = max(0.0, min(1.5, float(entry_weight)))
                except Exception:
                    raise ValueError(f"Image request contract error: model_loras_json[{index}].weight must be numeric.")
                if not entry_id:
                    raise ValueError(f"Image request contract error: model_loras_json[{index}] missing id.")
                _require_path_pending = entry_path
                model_loras.append({
                    "id": entry_id,
                    "path": entry_path,
                    "weight": entry_weight,
                    "prompt_key": str(entry.get("prompt_key") or entry.get("token") or entry_id).strip(),
                    "sign": "-" if str(entry.get("sign") or "+").strip() == "-" else "+",
                    "file_name": str(entry.get("file_name") or os.path.basename(entry_path)).strip(),
                })
        workflow_name = (_form_value(form, "workflow", "") or _form_value(form, "workflow_runtime", "")).strip()
        workflow_path = (_form_value(form, "workflow_path", "") or _form_value(form, "workflow-model-path", "")).strip()

        # Workflow selections are carried in the style selector UI, but they are
        # not LoRA adapters and must never be validated or loaded as LoRA weights.
        # The template/plugin must submit explicit workflow fields; this block
        # only normalizes those explicit fields into the runtime request.
        is_workflow_request = (
            workflow_name == "cubemap-panorama"
            or workflow_path.lower().endswith("workflow.json")
            or lora_id == "cinterforge-cubemap-panorama"
            or lora_path.lower().endswith("workflow.json")
        )
        if is_workflow_request:
            if not workflow_name:
                workflow_name = "cubemap-panorama"
            if not workflow_path and lora_path.lower().endswith("workflow.json"):
                workflow_path = lora_path
            # Prevent workflow.json from entering LoRA validation/loading paths.
            lora_path = ""
            model_loras = []

        def _is_absolute_or_remote_request_path(value: str) -> bool:
            text = str(value or "").strip()
            if not text:
                return False
            if _is_remote_reference(text):
                return True
            try:
                return Path(text).expanduser().is_absolute()
            except Exception:
                return False

        def _require_relative_request_path(field_name: str, value: str, required: bool = False, suffixes: tuple[str, ...] = ()) -> str:
            text = str(value or "").strip()
            if required and not text:
                raise ValueError(f"Image request contract error: missing required field {field_name}.")
            if not text:
                return ""
            if _is_absolute_or_remote_request_path(text):
                raise ValueError(f"Image request contract error: {field_name} must be a DLC-relative path, not an absolute/remote path: {text}")
            if suffixes and not text.lower().endswith(tuple(s.lower() for s in suffixes)):
                raise ValueError(f"Image request contract error: {field_name} must end with {suffixes}; got {text}")
            return text

        for _field_name, _field_value in (
            ("model_path", model_path),
            ("model_file_path", file_path),
            ("model_original_config_path", original_config_path),
            ("model_onnx_dir", onnx_path),
            ("model_baked_diffusers_dir", baked_path),
            ("model_base_path", base_path),
            ("model_lora_path", lora_path),
            ("workflow_path", workflow_path),
        ):
            _require_relative_request_path(_field_name, _field_value)

        if not model_id:
            raise ValueError("Image request contract error: missing model_id. The plugin must submit the resolved base model id from the loaded template.")
        if not runtime:
            raise ValueError("Image request contract error: missing model_runtime. The plugin must submit the resolved base model runtime from the loaded template.")
        if not family:
            raise ValueError("Image request contract error: missing model_family. The plugin must submit the resolved base model family from the loaded template.")

        if runtime in {"lora", "style_lora"} or family == "lora":
            raise ValueError("Image request contract error: model_id/model_runtime describe a LoRA adapter, not a base image pipeline. Submit the base model in model_* and the adapter in model_lora_*.")

        for index, entry in enumerate(model_loras):
            entry["path"] = _require_relative_request_path(f"model_loras_json[{index}].path", str(entry.get("path") or ""), required=True, suffixes=(".safetensors", ".ckpt"))

        has_lora = (not is_workflow_request) and (bool(model_loras) or bool(lora_id and lora_id != "none"))
        if has_lora and model_loras:
            lora_id = str(model_loras[0].get("id") or "").strip()
            lora_path = str(model_loras[0].get("path") or "").strip()
        if has_lora:
            _require_relative_request_path("model_lora_path", lora_path, required=True, suffixes=(".safetensors", ".ckpt"))
            if model_id == lora_id:
                raise ValueError("Image request contract error: model_id equals model_lora_model_id. The base model id must be submitted in model_id.")
            if base_model_id and base_model_id == lora_id:
                raise ValueError("Image request contract error: model_base_model_id equals the LoRA id. Submit the real SD/SDXL base id.")
            if file_path and os.path.normpath(file_path) == os.path.normpath(lora_path):
                raise ValueError("Image request contract error: model_file_path points at the LoRA adapter. Submit the base checkpoint in model_file_path and the LoRA in model_lora_path.")

        if (
            windows_directml_prefers_onnx()
            and runtime in {"diffusers", "diffusers-single-file", "safetensors", "torch"}
            and not is_workflow_request
            and model_id != "mitsua-diffusion-one"
        ):
            fallback_onnx = _directml_onnx_fallback_path(model_id, model_name, family, model_path, base_path or file_path)
            if fallback_onnx:
                print_log(
                    "Image runtime platform remap: Windows non-NVIDIA selected "
                    f"{runtime}/{model_id}; using installed ONNX DirectML model {fallback_onnx}"
                )
                runtime = "onnx"
                onnx_path = fallback_onnx
                file_path = ""
                baked_path = ""
                model_path = fallback_onnx
            else:
                print_log(
                    "Image runtime platform warning: Windows non-NVIDIA selected "
                    f"{runtime}/{model_id}, but no installed ONNX replacement was found."
                )

        if is_workflow_request:
            _require_relative_request_path("workflow_path", workflow_path, required=True, suffixes=(".json",))
            workflow_extra = {
                "workflow_runtime": "cubemap-panorama",
                "workflow_model_id": _form_value(form, "workflow_model_id", "") or lora_id or "cinterforge-cubemap-panorama",
                "workflow_model_name": _form_value(form, "workflow_model_name", "") or "Cubemap Panorama",
                "workflow_path": resolve_dlc_runtime_path(workflow_path),
                "workflow_raw": {},
            }
        else:
            workflow_extra = {}

        progress_job_dir = str(getattr(cinter, "progress_job_dir", "") or "").strip()
        if progress_job_dir:
            workflow_extra["progress_job_dir"] = progress_job_dir

        if runtime in {"diffusers-single-file", "safetensors"}:
            runtime = "diffusers-single-file"
            _require_relative_request_path("model_file_path", file_path, required=True, suffixes=(".safetensors", ".ckpt"))
        elif runtime in {"diffusers", "torch"}:
            if not (baked_path or file_path):
                raise ValueError("Image request contract error: diffusers runtime requires model_baked_diffusers_dir or model_file_path.")
        elif runtime == "onnx":
            _require_relative_request_path("model_onnx_dir", onnx_path, required=True)
            file_path = ""
        elif runtime == "ryzenai":
            _require_relative_request_path("model_onnx_dir", onnx_path or model_path, required=True)
            if not onnx_path:
                onnx_path = model_path
            file_path = ""
        else:
            raise ValueError(f"Image request contract error: unsupported model_runtime '{runtime}'.")

        # If the UI supplied model_lora_* fields but did not build the legacy
        # style descriptor, synthesize it using the adapter file name only.
        style_description = _form_value(form, "style_description", "")
        if has_lora and model_loras:
            style_description = "[ " + ", ".join(
                f"{entry.get('prompt_key') or entry.get('id')}{entry.get('sign') or '+'}{entry.get('weight', 1.0)}|{entry.get('file_name') or os.path.basename(str(entry.get('path') or ''))}"
                for entry in model_loras
            ) + " ]"
        elif has_lora and not style_description:
            lora_file_name = _form_value(form, "model_lora_file_name", "") or os.path.basename(lora_path)
            lora_prompt_key = _form_value(form, "style_lora_prompt_key", "") or _form_value(form, "model_lora_prompt_key", "") or lora_id
            if lora_file_name and lora_prompt_key:
                style_description = f"[ {lora_prompt_key}+1.0|{lora_file_name} ]"

        return cls(
            prompt=_form_value(form, "prompt_text", _form_value(form, "prompt", "")),
            negative_prompt=_form_value(form, "avoid_text", ""),
            steps=_form_int(form, "steps_amount", 20),
            seed=_form_int(form, "seed_value", 0),
            width=_form_int(form, "width", 512),
            height=_form_int(form, "height", 512),
            match_amount=normalize_match_amount(_form_value(form, "match_amount", "5")),
            style_description=style_description,
            source_image_path=source_path,
            source_strength=source_strength,
            model_id=model_id,
            model_name=model_name,
            model_runtime=runtime,
            model_family=family,
            model_path=resolve_dlc_runtime_path(model_path),
            model_file_path=resolve_dlc_runtime_path(file_path),
            model_original_config_path=resolve_dlc_runtime_path(original_config_path),
            model_onnx_path=resolve_dlc_runtime_path(onnx_path),
            model_baked_diffusers_path=resolve_dlc_runtime_path(baked_path),
            model_lora_path=resolve_dlc_runtime_path(lora_path),
            model_loras=[dict(entry, path=resolve_dlc_runtime_path(str(entry.get("path") or ""))) for entry in model_loras],
            model_base_path=resolve_dlc_runtime_path(base_path),
            callback_on_step_end=callback_on_step_end,
            selected_model=None,
            extra=workflow_extra,
        )

        # Legacy manifest-driven image routing below is intentionally unreachable
        # for new requests. It remains only to reduce patch risk for older local
        # branches; the strict return above is the supported contract.
        explicit_runtime_hint = runtime
        explicit_family_hint = family
        manifest = get_manifest()

        # LoRA rows can declare the base SD/SDXL model they belong to.  Treat
        # that as an explicit base-model hint; the LoRA remains an adapter, not
        # the selected pipeline.
        selected_lora_id = (
            _form_value(form, "style_lora_id", "")
            or _form_value(form, "model_lora_model_id", "")
            or _form_value(form, "style_lora_preset", "")
        )
        selected_lora_model = manifest.find_model(selected_lora_id, "style_lora") if selected_lora_id else None

        # Some generated JSON intentionally displays workflows in the style/LoRA
        # dropdown.  Be defensive: older/bad generator output may still say
        # model_runtime=lora/model_family=lora and may even put workflow.json in
        # lora_path.  Treat any workflow marker as a workflow, never as LoRA.
        selected_workflow_model = None
        if selected_lora_model is not None:
            sruntime = _clean_text(selected_lora_model.model_runtime).lower()
            sfamily = _clean_text(selected_lora_model.model_family).lower()
            sfile = _clean_text(selected_lora_model.file_name).lower()
            slora = _clean_text(selected_lora_model.lora_path or selected_lora_model.model_file_path).lower()
            sraw = selected_lora_model.raw or {}
            sworkflow = _clean_text(sraw.get("workflow", "")).lower()
            if (
                sruntime == "workflow"
                or sfamily == "cubemap-panorama"
                or sworkflow == "cubemap-panorama"
                or sfile == "workflow.json"
                or slora.endswith("workflow.json")
            ):
                selected_workflow_model = selected_lora_model

        base_model_id_hint = (
            _form_value(form, "model_base_model_id", "")
            or _form_value(form, "style_lora_base_model_id", "")
            or (selected_lora_model.base_model_id if selected_lora_model else "")
        )

        # A malformed/stale frontend can submit the selected LoRA id as
        # model_base_model_id.  Never resolve a base hint to a style_lora row; the
        # pipeline must be an sd_model and the LoRA must remain an adapter.
        if selected_lora_id and base_model_id_hint == selected_lora_id:
            base_model_id_hint = ""
        explicit_base_model = manifest.find_model(base_model_id_hint, "sd_model") if base_model_id_hint else None

        # Prefer an actual SD base model when the submitted runtime/family says this
        # is a base image model.  Older Forge UI state can leave model_id pointing
        # at the last LoRA row while model_name/model_runtime/model_path point at
        # the newly selected base model.  In that mixed state, generic
        # find_model(model_id) would pick the LoRA and the backend would try to
        # load the LoRA safetensors as the pipeline, producing no progress.
        prefer_sd_model = explicit_runtime_hint not in {"lora", "style_lora"} and explicit_family_hint != "lora"
        if explicit_base_model is not None:
            model = explicit_base_model
            model_id = explicit_base_model.id
            model_name = explicit_base_model.name
        elif prefer_sd_model:
            model = (
                manifest.find_model(model_id, "sd_model")
                or manifest.find_model(model_name, "sd_model")
                or manifest.default_for_kind("sd_model")
                or manifest.find_model(model_id)
                or manifest.find_model(model_name)
            )
        else:
            model = (
                manifest.find_model(model_id, "sd_model")
                or manifest.find_model(model_id)
                or manifest.find_model(model_name, "sd_model")
                or manifest.find_model(model_name)
                or manifest.default_for_kind("sd_model")
            )

        # Function: model_field.
        def model_field(form_name: str, attr: str = "") -> str:
            form_value = _form_value(form, form_name, "")
            if form_value:
                return form_value
            if model and attr:
                return str(getattr(model, attr, "") or "")
            return ""

        runtime = model_field("model_runtime", "model_runtime").lower()
        family = model_field("model_family", "model_family").lower()
        model_path = model_field("model_path", "model_path")
        file_path = model_field("model_file_path", "model_file_path") or model_field("model_output_path", "model_file_path")
        onnx_path = model_field("model_onnx_dir", "onnx_dir") or model_field("model_onnx_path", "onnx_dir")
        baked_path = model_field("model_baked_diffusers_dir", "baked_diffusers_dir") or model_field("model_baked_diffusers_path", "baked_diffusers_dir")
        base_path = model_field("model_base_path", "base_path")

        # Once a manifest row has been selected, that row is the source of truth
        # for runtime and paths.  Forge hidden fields can remain stale after a
        # previous dropdown selection (for example an ONNX model followed by an
        # SDXL + LoRA preset).  Do not let those stale form fields reroute a
        # manifest-selected SD/SDXL base model into ONNX.
        if model is not None and model.selection_kind == "sd_model":
            runtime = _clean_text(model.model_runtime).lower() or runtime
            family = _clean_text(model.model_family).lower() or family
            model_path = model.model_path or model_path
            file_path = model.model_file_path or file_path
            onnx_path = model.onnx_dir or onnx_path
            baked_path = model.baked_diffusers_dir or baked_path
            base_path = model.base_path or base_path
        lora_path = (
            _form_value(form, "style_lora_path", "")
            or _form_value(form, "model_lora_path", "")
            or (selected_lora_model.best_runtime_path() if selected_lora_model else "")
            or model_field("model_lora_path", "lora_path")
        )

        # When a selected LoRA declares a base model, the base model is the
        # pipeline source of truth. Older/stale UI fields may still contain the
        # previous model_id/model_family/model_path, so do not let those override
        # the explicit manifest base.
        if explicit_base_model is not None:
            runtime = _clean_text(explicit_base_model.model_runtime).lower() or runtime
            family = _clean_text(explicit_base_model.model_family).lower() or family
            model_path = explicit_base_model.model_path or model_path
            file_path = explicit_base_model.model_file_path or file_path
            onnx_path = explicit_base_model.onnx_dir or onnx_path
            baked_path = explicit_base_model.baked_diffusers_dir or baked_path
            base_path = explicit_base_model.base_path or base_path

        # If the UI sends a LoRA id/path separately from style_description, build
        # the descriptor here so the adapter gets loaded even when the menu only
        # supplied model_lora_* hidden fields.
        if selected_lora_model is not None and selected_workflow_model is None and not _form_value(form, "style_description", ""):
            lora_file_name = (
                _form_value(form, "style_lora_file_name", "")
                or _form_value(form, "model_lora_file_name", "")
                or selected_lora_model.file_name
                or os.path.basename(lora_path)
            )
            if "|" in lora_file_name:
                lora_file_name = lora_file_name.split("|")[-1].strip()
            lora_prompt_key = selected_lora_model.prompt_key or selected_lora_model.descriptor_token or selected_lora_model.name
            lora_sign = "-1.0" if selected_lora_model.prompt_injection == "-" else "+1.0"
            if lora_prompt_key and lora_file_name and selected_lora_model.id != "none":
                try:
                    form["style_description"] = type("_FormValue", (), {"value": f"[ {lora_prompt_key}{lora_sign}|{lora_file_name} ]"})()
                except Exception:
                    pass

        # Defensive compatibility: if an older frontend submits a Style LoRA row
        # as the selected model, keep that row as the LoRA and switch the base
        # model back to an sd_model from the DLC manifest.  The frontend should
        # now send LoRAs through style_lora_* fields, but this prevents a LoRA
        # safetensors file from being loaded as the base pipeline.
        if runtime == "lora" or family == "lora":
            lora_model = model
            lora_file_name = _form_value(form, "model_file_name", "") or (lora_model.file_name if lora_model else "")
            if "|" in lora_file_name:
                lora_file_name = lora_file_name.split("|")[-1].strip()
            lora_prompt_key = _form_value(form, "model_prompt_key", "") or (lora_model.prompt_key if lora_model else "") or (lora_model.descriptor_token if lora_model else "")
            lora_sign = "-1.0" if ((_form_value(form, "model_prompt_injection", "") or (lora_model.prompt_injection if lora_model else "")) == "-") else "+1.0"
            if not _form_value(form, "style_description", "") and lora_prompt_key and lora_file_name:
                try:
                    form["style_description"] = type("_FormValue", (), {"value": f"[ {lora_prompt_key}{lora_sign}|{lora_file_name} ]"})()
                except Exception:
                    pass

            explicit_base_id = _form_value(form, "model_base_model_id", "") or _form_value(form, "base_model_id", "") or (lora_model.base_model_id if lora_model else "")
            explicit_base_path = _form_value(form, "model_base_path", "") or _form_value(form, "base_path", "") or (lora_model.base_path if lora_model else "")

            # Older UI state can put the LoRA id in model_base_model_id.  Treat
            # that as "no explicit base" instead of loading the LoRA as a base
            # pipeline.  Only sd_model rows are valid bases here.
            if lora_model is not None and explicit_base_id == lora_model.id:
                explicit_base_id = ""
            if explicit_base_path and lora_model is not None:
                try:
                    lora_best = lora_model.best_runtime_path()
                except Exception:
                    lora_best = ""
                if lora_best and os.path.normpath(resolve_dlc_runtime_path(explicit_base_path)) == os.path.normpath(resolve_dlc_runtime_path(lora_best)):
                    explicit_base_path = ""

            if not lora_path and lora_model is not None:
                try:
                    lora_path = lora_model.best_runtime_path()
                except Exception:
                    lora_path = lora_path

            base = None
            if explicit_base_id:
                base = manifest.find_model(explicit_base_id, "sd_model")

            if base is not None:
                model = base
                model_id = base.id
                model_name = base.name
                runtime = base.model_runtime.lower() or "diffusers"
                family = base.model_family.lower() or ("sdxl" if "sdxl" in (base.id + " " + base.name + " " + base.model_path).lower() else "sd15")
                model_path = base.model_path
                file_path = base.model_file_path
                onnx_path = base.onnx_dir
                baked_path = base.baked_diffusers_dir
                base_path = base.base_path or explicit_base_path
            elif explicit_base_path:
                # Manifest LoRA rows now declare the exact base.  Honor that before
                # falling back to family guessing so SDXL Base/Turbo/Lightning LoRA
                # menu copies route to the intended base model.
                model_id = explicit_base_id or ""
                model_name = explicit_base_id or ""
                base_path = explicit_base_path
                model_path = explicit_base_path
                if os.path.isdir(explicit_base_path):
                    runtime = "diffusers"
                    baked_path = explicit_base_path if os.path.exists(os.path.join(explicit_base_path, "model_index.json")) else baked_path
                    onnx_path = explicit_base_path if any(str(p).lower().endswith(".onnx") for p in Path(explicit_base_path).rglob("*.onnx")) else onnx_path
                else:
                    runtime = "diffusers-single-file"
                    file_path = explicit_base_path
                family = "sdxl" if "sdxl" in explicit_base_path.lower() or "sd_xl" in explicit_base_path.lower() or "xl" in explicit_base_path.lower() else "sd15"
            else:
                hint = (str(lora_model.bucket if lora_model else "") + " " + str(lora_model.dlc_name if lora_model else "") + " " + str(lora_model.dlc_path if lora_model else "")).lower()
                for candidate in manifest.by_kind("sd_model"):
                    ctext = (candidate.model_family + " " + candidate.bucket + " " + candidate.dlc_name + " " + candidate.model_path + " " + candidate.id).lower()
                    if "lightning" in hint and "lightning" in ctext:
                        base = candidate
                        break
                    if "turbo" in hint and "turbo" in ctext:
                        base = candidate
                        break
                    if "sdxl" in hint and "sdxl" in ctext:
                        base = candidate
                        break
                    if ("sd1.5" in hint or "sd15" in hint) and ("sd15" in ctext or "sd1.5" in ctext or "stable-diffusion-1-5" in ctext):
                        base = candidate
                        break
                if base is None:
                    base = manifest.default_for_kind("sd_model")
                if base is not None:
                    model = base
                    model_id = base.id
                    model_name = base.name
                    runtime = base.model_runtime.lower() or "diffusers"
                    family = base.model_family.lower() or ("sdxl" if "sdxl" in (base.id + " " + base.name + " " + base.model_path).lower() else "sd15")
                    model_path = base.model_path
                    file_path = base.model_file_path
                    onnx_path = base.onnx_dir
                    baked_path = base.baked_diffusers_dir
                    base_path = base.base_path

        # Generated manifests can leave single-file model_file_path blank for
        # plain SD base models.  Never use model_lora_path as the base model
        # fallback: that field is allowed to carry the selected style LoRA and may
        # be stale from the previous menu choice.  Use explicit base_path or the
        # selected manifest model's resolved runtime file instead.
        if not file_path and runtime in {"diffusers-single-file", "safetensors"}:
            if base_path and os.path.isfile(base_path):
                file_path = base_path
            elif model is not None:
                try:
                    candidate_runtime_path = model.best_runtime_path()
                    if candidate_runtime_path and os.path.isfile(candidate_runtime_path):
                        file_path = candidate_runtime_path
                except Exception:
                    pass

        # If the UI submitted a DLC directory plus a file name, resolve it to the
        # real local safetensors file before Diffusers sees it.
        if runtime in {"diffusers-single-file", "safetensors"}:
            model_file_name = _form_value(form, "model_file_name", "") or (model.file_name if model else "")
            for root_value in (file_path, model_path, _form_value(form, "model_output_path", ""), _form_value(form, "model_path", "")):
                try:
                    root_path = Path(str(root_value or "")).expanduser()
                    if model_file_name and root_path.is_dir():
                        candidate_file = root_path / model_file_name
                        if candidate_file.is_file():
                            file_path = str(candidate_file)
                            break
                    if root_path.is_file():
                        file_path = str(root_path)
                        break
                except Exception:
                    pass

        if model:
            try:
                # best_runtime_path handles the app resource resolver and common
                # DLC-relative paths.  Only use it as a final fallback; do not let
                # it collapse ONNX directories into one .onnx file for image DLCs.
                best = model.best_runtime_path()
            except Exception:
                best = ""
            if not model_path:
                model_path = best
            if runtime == "gguf" and not file_path:
                file_path = best
            if runtime in {"diffusers-single-file", "safetensors"}:
                try:
                    current_file_path = Path(str(file_path or "")).expanduser()
                    if best and os.path.isfile(best) and (not file_path or not current_file_path.exists()):
                        file_path = best
                except Exception:
                    if best and os.path.isfile(best):
                        file_path = best

        # Apply the same declared-data rules used by the generator.
        # Tab/model names carry the model family and ONNX intent; explicit file
        # names carry the single-file checkpoint intent.  This does not scan the
        # filesystem and it intentionally lets bad declared data fail clearly.
        # Apply declared-data rules to the selected manifest model when we have
        # one.  Falling back to the form is only for old requests that do not map
        # to a manifest row.  This prevents stale form values such as
        # "SDXL ONNX" from overriding a current "SDXL Base" selection.
        declared_text = _declared_model_text({}, model) if model is not None else _declared_model_text(form, model)
        declared_family = _declared_family_from_text(declared_text)
        if declared_family:
            family = declared_family

        declared_file_name = _declared_file_name(form, model)
        declared_file_is_checkpoint = declared_file_name.lower().endswith((".safetensors", ".ckpt"))

        if _declared_is_ryzenai_text(declared_text):
            runtime = "ryzenai"
            if not onnx_path:
                onnx_path = model_path or _form_value(form, "model_output_path", "")
            file_path = ""
        elif _declared_is_onnx_text(declared_text):
            runtime = "onnx"
            if not onnx_path:
                onnx_path = model_path or _form_value(form, "model_output_path", "")
            # ONNX folders are not single checkpoint files, even when they
            # contain component .safetensors files inside the repo.
            file_path = ""
        elif declared_file_is_checkpoint and family in {"sd15", "sdxl"}:
            runtime = "diffusers-single-file"
            if not file_path:
                file_path = _join_declared_model_file(model_path or _form_value(form, "model_output_path", ""), declared_file_name)

        if not runtime:
            runtime = "diffusers"
        if runtime in {"diffusers-single-file", "safetensors"}:
            runtime = "diffusers-single-file"
        if not family:
            family = "sdxl" if "sdxl" in (model_id + " " + model_name + " " + model_path + " " + base_path).lower() else "sd15"

        workflow_extra: dict[str, Any] = {}
        if selected_workflow_model is not None:
            # This style menu row is a workflow, not an adapter.  Do not let the
            # normal LoRA path build/load a fake LoRA descriptor for workflow.json.
            try:
                form["style_description"] = type("_FormValue", (), {"value": ""})()
            except Exception:
                pass
            lora_path = ""
            workflow_extra = {
                "workflow_runtime": "cubemap-panorama",
                "workflow_model_id": selected_workflow_model.id,
                "workflow_model_name": selected_workflow_model.name,
                "workflow_path": selected_workflow_model.best_runtime_path(),
                "workflow_raw": dict(selected_workflow_model.raw or {}),
            }

        return cls(
            prompt=_form_value(form, "prompt_text", _form_value(form, "prompt", "")),
            negative_prompt=_form_value(form, "avoid_text", ""),
            steps=_form_int(form, "steps_amount", 20),
            seed=_form_int(form, "seed_value", 0),
            width=_form_int(form, "width", 512),
            height=_form_int(form, "height", 512),
            match_amount=normalize_match_amount(_form_value(form, "match_amount", "5")),
            style_description=_form_value(form, "style_description", ""),
            source_image_path=source_path,
            source_strength=source_strength,
            model_id=model_id or (model.id if model else ""),
            model_name=model_name or (model.name if model else ""),
            model_runtime=runtime,
            model_family=family,
            model_path=resolve_dlc_runtime_path(model_path),
            model_file_path=resolve_dlc_runtime_path(file_path),
            model_onnx_path=resolve_dlc_runtime_path(onnx_path),
            model_baked_diffusers_path=resolve_dlc_runtime_path(baked_path),
            model_lora_path=resolve_dlc_runtime_path(lora_path),
            model_loras=model_loras,
            model_base_path=resolve_dlc_runtime_path(base_path),
            callback_on_step_end=callback_on_step_end,
            selected_model=model,
            extra=workflow_extra,
        )

    # Return the base model path to load; intentionally never returns a LoRA adapter as the pipeline.
    def load_path(self) -> str:
        runtime = _clean_text(self.model_runtime).lower()

        if runtime == "onnx":
            if self.model_onnx_path:
                return self.model_onnx_path
            if self.model_baked_diffusers_path:
                return self.model_baked_diffusers_path

        if runtime == "ryzenai":
            if self.model_onnx_path:
                return self.model_onnx_path
            if self.model_path:
                return self.model_path

        if runtime in {"diffusers", "torch"}:
            if self.model_baked_diffusers_path:
                return self.model_baked_diffusers_path
            if self.model_file_path:
                return self.model_file_path

        if runtime in {"diffusers-single-file", "safetensors"}:
            if self.model_file_path:
                return self.model_file_path
            if self.model_base_path:
                return self.model_base_path
            # Intentionally do not fall back to model_lora_path here.  LoRAs are
            # adapters, not base pipelines.

        if self.model_file_path:
            return self.model_file_path
        if self.model_baked_diffusers_path:
            return self.model_baked_diffusers_path
        if self.model_base_path:
            return self.model_base_path
        if self.model_path:
            return self.model_path
        return os.path.join(cinterforgeDLCInstallPath(), "sd_xl_base_1.0.safetensors")


@dataclass
# Normalized text-generation request for local GGUF or API-backed text models.
class CinterTextRequest:
    prompt: str
    system_prompt: str = "You are Cinter. Be brief."
    model_id: str = ""
    model_name: str = ""
    model_path: str = ""
    model_runtime: str = ""
    max_tokens: int = 1024
    temperature: float = 0.6
    top_p: float = 0.95
    selected_model: CinterAIModel | None = None
    # Server-owned retrieval context. Never infer sources from a formatted chat prompt.
    rag_query: str | None = None
    rag_sources: tuple[str, ...] = ()
    # Explicit server-owned chat intent; other text tasks retain their native protocol.
    conversation_mode: str = ""
    conversation_history: tuple[str, ...] = ()

    @classmethod
    # Build a text request from explicit hidden fields without backend guessing.
    def from_values(
        cls,
        prompt: str,
        system_prompt: str = "",
        model_id: str = "",
        model_name: str = "",
        model_path: str = "",
        model_runtime: str = "",
        max_tokens: int = 1024,
        temperature: float = 0.6,
        top_p: float = 0.95,
    ) -> "CinterTextRequest":
        """Build a text request from the explicit hidden-form contract.

        No manifest lookup and no backend fallback happens here. The caller must
        provide model_runtime plus the fields required by that runtime. Keep the
        generation controls in the request object too; CinterSpeak normalizes them
        from the frontend contract before constructing this request.
        """
        runtime = _clean_text(model_runtime).lower()
        path = _clean_text(model_path)
        mid = _clean_text(model_id)
        mname = _clean_text(model_name)

        if runtime not in {"gguf", "chatgpt"}:
            raise ValueError(
                "Text model contract error: llm_model_runtime must be 'gguf' or 'chatgpt'. "
                f"Got: {model_runtime!r}"
            )

        if runtime == "gguf" and not path:
            raise ValueError("Text model contract error: llm_model_path is required for GGUF requests. The frontend/plugin must submit the loaded-template relative path.")

        try:
            clean_max_tokens = int(max_tokens)
        except Exception:
            clean_max_tokens = 1024
        if clean_max_tokens <= 0:
            clean_max_tokens = 1024

        try:
            clean_temperature = float(temperature)
        except Exception:
            clean_temperature = 0.6

        try:
            clean_top_p = float(top_p)
        except Exception:
            clean_top_p = 0.95

        return cls(
            prompt=prompt,
            system_prompt=system_prompt or "You are Cinter. Be brief.",
            model_id=mid,
            model_name=mname,
            model_path=path,
            model_runtime=runtime,
            max_tokens=clean_max_tokens,
            temperature=clean_temperature,
            top_p=clean_top_p,
        )


# In-process cache for loaded image pipelines and text models.
class CinterRuntimeCache:
    """Shared in-process model cache."""

    image_pipelines: dict[str, Any] = {}
    text_models: dict[str, Any] = {}

    @classmethod
    # Drop cached models and request GPU memory cleanup.
    def clear(cls) -> None:
        cls.image_pipelines.clear()
        cls.text_models.clear()
        gc.collect()
        try:
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass
        try:
            if hasattr(torch, "mps") and torch.backends.mps.is_available():
                torch.mps.empty_cache()
        except Exception:
            pass


# Diffusers runtime for SD/SDXL single-file and baked Diffusers DLC models.
class CinterDiffusersImageRuntime:
    # Choose float precision; MPS/CPU stay float32, CUDA uses float16.
    def _dtype(self):
        # Preserve the original Mac behavior: SD/SDXL on MPS uses float32.
        # CUDA can use float16; CPU stays float32.
        if preferred_torch_device() == "cuda":
            return torch.float16
        return torch.float32

    # Resolve the selected torch device for this runtime.
    def _device(self) -> str:
        # macOS is not fallback/second-class. Prefer MPS first when present.
        return preferred_torch_device()

    # Load/cache text-to-image plus img2img pipelines for the selected base model.
    def _load_pipeline_pair(self, request: CinterImageRequest):
        from diffusers import DPMSolverMultistepScheduler
        from diffusers import StableDiffusionPipeline, StableDiffusionXLPipeline, StableDiffusionXLImg2ImgPipeline, AutoPipelineForImage2Image

        load_path = resolve_dlc_runtime_path(request.load_path())
        family = _clean_text(request.model_family).lower()
        load_path_lc = load_path.lower()
        is_sdxl = family == "sdxl" or "sdxl" in load_path_lc or "sd_xl" in load_path_lc or "stable-diffusion-xl" in load_path_lc
        family_key = family or ("sdxl" if is_sdxl else "sd15")
        key = "diffusers|" + family_key + "|" + load_path

        if key in CinterRuntimeCache.image_pipelines:
            return CinterRuntimeCache.image_pipelines[key]

        dtype = self._dtype()
        pipe_cls = StableDiffusionXLPipeline if is_sdxl else StableDiffusionPipeline
        kwargs: dict[str, Any] = {"torch_dtype": dtype}
        if not is_sdxl:
            kwargs["safety_checker"] = None
        if request.model_id == "mitsua-diffusion-one":
            kwargs["use_safetensors"] = True

        print_log(f"CinterDiffusersImageRuntime loading {load_path}")
        lower_load_path = load_path.lower()
        if lower_load_path.endswith((".safetensors", ".ckpt")):
            if not is_sdxl:
                raise RuntimeError(
                    "SD 1.5 single-file checkpoints are no longer a supported runtime package. "
                    "Install the current SD 1.5 DLC containing the complete Diffusers folder."
                )
            load_path = enforce_local_runtime_file(
                load_path,
                (".safetensors", ".ckpt"),
                "Diffusers single-file image model",
            )
            pipe = pipe_cls.from_single_file(load_path, **kwargs)
        else:
            load_path = enforce_local_runtime_directory(load_path, "Diffusers image model")
            if not is_sdxl:
                required_sd15_files = (
                    Path(load_path) / "model_index.json",
                    Path(load_path) / "scheduler" / "scheduler_config.json",
                    Path(load_path) / "tokenizer" / "vocab.json",
                    Path(load_path) / "tokenizer" / "merges.txt",
                    Path(load_path) / "text_encoder" / "config.json",
                    Path(load_path) / "text_encoder" / "model.safetensors",
                    Path(load_path) / "unet" / "config.json",
                    Path(load_path) / "unet" / "diffusion_pytorch_model.safetensors",
                    Path(load_path) / "vae" / "config.json",
                    Path(load_path) / "vae" / "diffusion_pytorch_model.safetensors",
                )
                missing = [str(path) for path in required_sd15_files if not path.is_file()]
                if missing:
                    raise FileNotFoundError(
                        "SD 1.5 DLC is not a complete offline Diffusers folder. Missing: "
                        + ", ".join(missing)
                    )
                print_log(f"CinterDiffusersImageRuntime SD 1.5 folder {load_path}")
            pipe = pipe_cls.from_pretrained(
                load_path,
                local_files_only=True,
                **kwargs,
            )

        if is_sdxl:
            img2img_pipe = StableDiffusionXLImg2ImgPipeline(**pipe.components)
        else:
            img2img_pipe = AutoPipelineForImage2Image.from_pipe(pipe)

        try:
            pipe.scheduler = DPMSolverMultistepScheduler.from_config(pipe.scheduler.config, use_karras_sigmas=True)
            img2img_pipe.scheduler = pipe.scheduler
        except Exception as exc:
            print_log(f"Scheduler update skipped: {exc}")

        device = self._device()
        if device == "mps":
            if is_sdxl:
                # SDXL can exceed practical unified-memory limits when every
                # component is moved to MPS together. Keep inactive components
                # on CPU and move one complete model at a time to MPS. Do not
                # call pipe.to("mps") before or after installing these hooks.
                print_log("CinterDiffusersImageRuntime SDXL MPS memory policy: model CPU offload + VAE tiling")
                for target_pipe in (pipe, img2img_pipe):
                    target_pipe.enable_model_cpu_offload(device="mps")
                    target_pipe.enable_vae_tiling()
            else:
                pipe.to("mps")
                img2img_pipe.to("mps")
                for obj_name in ("unet", "text_encoder", "text_encoder_2", "vae"):
                    obj = getattr(pipe, obj_name, None)
                    if obj is not None:
                        try:
                            obj.to(dtype=dtype)
                        except Exception:
                            pass
        elif device == "cuda":
            pipe.to("cuda")
            img2img_pipe.to("cuda")
            try:
                pipe.enable_model_cpu_offload()
                img2img_pipe.enable_model_cpu_offload()
            except Exception:
                pass
        else:
            pipe.to("cpu")
            img2img_pipe.to("cpu")

        for p in (pipe, img2img_pipe):
            try:
                p.enable_attention_slicing()
            except Exception:
                pass
            try:
                p.vae.enable_slicing()
            except Exception:
                pass

        CinterRuntimeCache.image_pipelines[key] = (pipe, img2img_pipe)
        return pipe, img2img_pipe

    # Reset any previous adapters and load only the LoRAs requested for this generation.
    def _apply_loras(self, pipe: Any, img2img_pipe: Any, request: CinterImageRequest) -> dict[str, Any]:
        if getattr(request, "model_loras", None):
            entries = [
                (
                    str(entry.get("prompt_key") or entry.get("id") or "").strip(),
                    "-" if str(entry.get("sign") or "+").strip() == "-" else "+",
                    max(0.0, min(1.5, float(entry.get("weight", 1.0)))),
                    str(entry.get("file_name") or os.path.basename(str(entry.get("path") or ""))).strip(),
                )
                for entry in request.model_loras
            ]
        else:
            entries = parse_style_descriptor(request.style_description)

        # Text-to-image and image-to-image are separate pipeline objects.  The
        # generation path may use either one depending on source_image_path, so
        # adapter state must be reset and loaded on both.  Loading only the
        # text-to-image pipe makes img2img runs ignore the selected LoRA.
        pipelines = [p for p in (pipe, img2img_pipe) if p is not None]
        for target_pipe in pipelines:
            if hasattr(target_pipe, "unload_lora_weights"):
                try:
                    target_pipe.unload_lora_weights()
                except Exception:
                    pass

        adapter_names = []
        adapter_weights = []
        missing = []

        def _adapter_name_for(key: str, lora_path: str) -> str:
            """Return a deterministic Diffusers adapter id for this exact LoRA file.

            The prompt trigger token and the Diffusers adapter name are separate
            concepts.  Older code used the trigger token as the adapter name
            (for example ``AetherGhost``), which can collide with an adapter that
            Diffusers still has registered on a cached pipeline even after an
            attempted unload.  Include a short path hash so the same trigger can
            be reused safely for distinct files and repeated generations become
            idempotent.
            """
            import hashlib
            safe_key = re.sub(r"[^A-Za-z0-9_]+", "_", (key or "style_lora")).strip("_") or "style_lora"
            digest = hashlib.sha1(os.path.normcase(os.path.abspath(lora_path)).encode("utf-8", errors="ignore")).hexdigest()[:10]
            return f"{safe_key}_{digest}"

        for key, _sign, weight, file_name in entries:
            lora_path = resolve_lora_file(file_name, request)
            if not os.path.exists(lora_path):
                missing.append({"key": key, "file_name": file_name, "path": lora_path, "reason": "file not found"})
                continue
            if not lora_compatible_with_request(lora_path, request):
                missing.append({"key": key, "file_name": file_name, "path": lora_path, "reason": f"incompatible with {request.model_family}"})
                continue

            adapter_name = _adapter_name_for(key, lora_path)
            loaded = False
            for target_pipe in pipelines:
                try:
                    if os.path.isfile(lora_path):
                        target_pipe.load_lora_weights(os.path.dirname(lora_path), weight_name=os.path.basename(lora_path), adapter_name=adapter_name)
                    else:
                        target_pipe.load_lora_weights(lora_path, adapter_name=adapter_name)
                    loaded = True
                except Exception as exc:
                    message = str(exc)
                    # Diffusers can retain adapter registry entries on cached
                    # pipelines.  If the requested adapter name is already
                    # registered, treat it as loaded and make set_adapters choose
                    # it below instead of reporting the file as missing.
                    if "already in use" in message.lower():
                        print_log(f"Reusing already-registered LoRA adapter {adapter_name} for {file_name} on {target_pipe.__class__.__name__}")
                        loaded = True
                        continue
                    missing.append({"key": key, "adapter_name": adapter_name, "file_name": file_name, "path": lora_path, "reason": "load failed: " + message})
                    print_log(f"Skipping LoRA {file_name} for {target_pipe.__class__.__name__}: {exc}")
                    loaded = False
                    break

            if loaded:
                adapter_names.append(adapter_name)
                adapter_weights.append(weight)
                print_log(f"Loaded style LoRA trigger={key} adapter={adapter_name} weight={weight} path={lora_path}")

        for target_pipe in pipelines:
            try:
                if adapter_names:
                    target_pipe.set_adapters(adapter_names, adapter_weights=adapter_weights)
                else:
                    target_pipe.set_adapters([], adapter_weights=[])
            except Exception:
                try:
                    if not adapter_names and hasattr(target_pipe, "disable_lora"):
                        target_pipe.disable_lora()
                except Exception:
                    pass

        if adapter_names:
            print_log(f"Active style LoRAs: {list(zip(adapter_names, adapter_weights))}")

        return {"entries": entries, "active_adapters": adapter_names, "active_weights": adapter_weights, "missing": missing}

    # Create deterministic torch generator on a device compatible with the current backend.
    def _generator(self, request: CinterImageRequest):
        # MPS uses a CPU generator for compatibility, matching the prior CinterDraw path.
        if self._device() == "cuda":
            return torch.Generator(device="cuda").manual_seed(request.seed)
        return torch.Generator(device="cpu").manual_seed(request.seed)

    # Run Diffusers image generation, including LoRA injection and img2img step compensation.
    def generate(self, request: CinterImageRequest) -> Image.Image:
        pipe, img2img_pipe = self._load_pipeline_pair(request)
        style_loras = self._apply_loras(pipe, img2img_pipe, request)
        prompt = maybe_inject_tokens(request.prompt, style_loras["entries"])
        if prompt != (request.prompt or ""):
            added_tokens = [key for key, sign, _weight, _file_name in style_loras["entries"] if sign == "+" and key.lower() not in (request.prompt or "").lower()]
            print_log(f"LoRA prompt injection: added={added_tokens} final_prompt={prompt}")
        elif style_loras["entries"]:
            print_log("LoRA prompt injection: no new trigger tokens needed")

        if style_loras["missing"]:
            print_log(f"Missing style LoRAs: {style_loras['missing']}")

        # Diffusers img2img treats strength as a fraction of num_inference_steps.
        # Example: num_inference_steps=20, strength=0.5 -> about 10 real denoise steps.
        # CinterForge's UI contract is that the user-entered Steps means actual
        # useful denoising steps, so compensate by passing steps / strength only
        # when img2img is truly active. This restores the old CinterDraw behavior.
        requested_steps = max(1, int(request.steps or 1))
        effective_steps = requested_steps
        if request.use_img2img:
            strength = max(0.01, min(1.0, float(request.source_strength or 1.0)))
            effective_steps = max(requested_steps, int(math.ceil(requested_steps / strength)))
            print_log(
                f"CinterDiffusersImageRuntime img2img step compensation: "
                f"requested_steps={requested_steps} strength={strength:.4f} "
                f"effective_num_inference_steps={effective_steps}"
            )

        progress_callback = request.callback_on_step_end
        if request.use_img2img and request.callback_on_step_end:
            progress_callback = make_img2img_progress_crop_callback(request)

        common_kwargs = dict(
            prompt=prompt,
            negative_prompt=request.negative_prompt,
            width=request.width,
            height=request.height,
            callback_on_step_end=progress_callback,
            callback_on_step_end_tensor_inputs=["latents"] if progress_callback else None,
            num_inference_steps=effective_steps,
            generator=self._generator(request),
        )
        # This adapter owns stock StableDiffusion/SDXL pipelines. The request
        # stores the legacy 0..20 normalized match slider; map it to a useful
        # classifier-free guidance range rather than silently dropping it.
        common_kwargs["guidance_scale"] = 1.0 + 11.0 * max(0.0, min(20.0, float(request.match_amount))) / 20.0
        print_log(f"CinterDiffusersImageRuntime guidance_scale={common_kwargs['guidance_scale']:.2f}")
        common_kwargs = {k: v for k, v in common_kwargs.items() if v is not None}

        if request.use_img2img:
            init_image = prepare_init_image(request.source_image_path, request.width, request.height)
            images = img2img_pipe(image=init_image, strength=request.source_strength, **common_kwargs).images
        else:
            images = pipe(**common_kwargs).images
        image = images[0]
        if request.use_img2img:
            image = crop_img2img_output_to_source_aspect(image, request.source_image_path, request.width, request.height)
        return image


# Metadata-driven panorama workflow.  It appears as a Style LoRA row in the UI,
# but it is routed to CinterPanoramaWorkflow and never loaded with load_lora_weights().
class CinterPanoramaWorkflowRuntime:
    def generate(self, request: CinterImageRequest) -> Image.Image:
        from cf.ai.CinterPanoramaWorkflow import run_panorama_workflow

        return run_panorama_workflow(
            request,
            image_runtime_factory=CinterDiffusersImageRuntime,
            image_request_cls=CinterImageRequest,
        )


# ONNX/Optimum runtime for Windows/DirectML and explicit ONNX selections.
class CinterONNXImageRuntime:
    """ONNX/Optimum image runtime.

    Windows ONNX uses DirectML deliberately. That lets one Windows build run
    ONNX models on AMD, NVIDIA, and Intel GPUs while normal Diffusers models can
    still use CUDA through PyTorch.

    This runtime preserves the frontend progress contract:
      - Progress/Images/step_####.jpg appears while generation is running.
      - current_image.jpg is still published only by CinterDraw after final output.
    """

    def _job_status_path(self, request: CinterImageRequest) -> str:
        try:
            job_dir = str((request.extra or {}).get("progress_job_dir") or "").strip()
        except Exception:
            job_dir = ""
        if not job_dir:
            return ""
        return os.path.join(job_dir, "status.json")

    def _update_job_progress(self, request: CinterImageRequest, progress: float, message: str) -> None:
        """Update queue status.json while ONNX is busy.

        The frontend/job client polls status.json; Progress/Images/*.jpg alone
        is not enough to wake clients that are waiting on job state. This keeps
        the same job contract used by worker_main without requiring ONNX runtime
        to import worker_main.
        """
        status_path = self._job_status_path(request)
        if not status_path:
            return

        try:
            payload = {}
            if os.path.exists(status_path):
                try:
                    with open(status_path, "r", encoding="utf-8") as f:
                        payload = json.load(f) or {}
                except Exception:
                    payload = {}

            payload["state"] = payload.get("state") or "running"
            payload["progress"] = max(0.0, min(0.99, float(progress)))
            payload["message"] = str(message)
            payload["updated_ts"] = time.time()

            tmp_path = status_path + ".onnx.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp_path, status_path)
        except Exception as exc:
            print_log(f"ONNX progress status update failed: {exc}")

    def _providers(self) -> list[str]:
        if is_macos():
            raise RuntimeError(
                "ONNX image runtime is not supported on macOS in CinterForge; "
                "use SD/SDXL Diffusers on MPS or test ONNX on Windows DirectML."
            )

        try:
            import onnxruntime as ort
            try:
                # Suppress ORT's ANSI-colored provider-assignment warnings in the
                # worker log. They are not actionable for users and can look like
                # progress corruption in pythonw logs.
                ort.set_default_logger_severity(3)
            except Exception:
                pass
            available_list = list(ort.get_available_providers())
            available = set(available_list)
        except Exception as exc:
            raise RuntimeError("ONNX image runtime requires ONNX Runtime.") from exc

        print_log(f"ONNX Runtime available providers: {available_list}")

        if is_windows():
            # One Windows requirements path: DirectML for ONNX on AMD/NVIDIA/Intel.
            # CUDA remains available to normal Diffusers models through PyTorch.
            if "DmlExecutionProvider" not in available:
                raise RuntimeError(
                    "Windows ONNX image runtime requires DmlExecutionProvider, "
                    f"but ONNX Runtime reported {available_list}. This usually "
                    "means plain onnxruntime was installed after "
                    "onnxruntime-directml. Clean the venv with:\n"
                    "  python -m pip uninstall -y onnxruntime onnxruntime-gpu onnxruntime-directml\n"
                    "then reinstall:\n"
                    "  python -m pip install --no-deps onnxruntime-directml==1.18.1"
                )
            if "CPUExecutionProvider" in available:
                return ["DmlExecutionProvider", "CPUExecutionProvider"]
            return ["DmlExecutionProvider"]

        if "CUDAExecutionProvider" in available:
            if "CPUExecutionProvider" in available:
                return ["CUDAExecutionProvider", "CPUExecutionProvider"]
            return ["CUDAExecutionProvider"]

        if "CPUExecutionProvider" in available:
            return ["CPUExecutionProvider"]

        raise RuntimeError(f"No supported ONNX Runtime execution provider is available. Providers reported: {available_list}")

    def _validate_optimum_onnx_pipeline_dir(self, load_path: str, family: str) -> None:
        """Validate the exact local Optimum ONNX pipeline layout before loading.

        This intentionally does not search alternate folders. The manifest/data
        path either points to a complete Optimum ONNX pipeline directory, or the
        job fails with a precise packaging error.
        """
        required = [
            os.path.join(load_path, "model_index.json"),
            os.path.join(load_path, "scheduler", "scheduler_config.json"),
            os.path.join(load_path, "tokenizer", "tokenizer_config.json"),
            os.path.join(load_path, "unet", "config.json"),
        ]

        # Optimum SD 1.5 exports vary between vae_decoder-only and full vae dirs.
        vae_decoder_config = os.path.join(load_path, "vae_decoder", "config.json")
        vae_config = os.path.join(load_path, "vae", "config.json")
        if not (os.path.isfile(vae_decoder_config) or os.path.isfile(vae_config)):
            required.append(vae_decoder_config + " OR " + vae_config)

        # Text encoder config is expected by most Optimum SD pipelines. Some
        # exports can store it under text_encoder/config.json; fail clearly if not.
        text_encoder_config = os.path.join(load_path, "text_encoder", "config.json")
        if not os.path.isfile(text_encoder_config):
            required.append(text_encoder_config)

        missing = []
        for path in required:
            if " OR " in path:
                left, right = path.split(" OR ", 1)
                if not (os.path.isfile(left) or os.path.isfile(right)):
                    missing.append(path)
            elif not os.path.isfile(path):
                missing.append(path)

        if missing:
            raise FileNotFoundError(
                "ONNX image model folder is not a complete Optimum ONNX Stable Diffusion pipeline. "
                "The selected path came from the request data and exists, but required pipeline files are missing.\n\n"
                "Missing:\n  "
                + "\n  ".join(missing)
                + "\n\n"
                "Fix the DLC/model package at that exact path. Do not solve this with fallback path searching. "
                "For this failure, the critical missing file is usually unet/config.json next to the ONNX UNet weights."
            )

    def _progress_preview_path(self, step: int) -> str:
        progress_folder_path = cinterforgeProgressImagesPath()
        os.makedirs(progress_folder_path, exist_ok=True)
        return os.path.join(progress_folder_path, f"step_{step:04d}.jpg")

    def _vae_scaling_factor(self, pipe) -> float:
        """Return SD latent scaling factor.

        Some third-party ONNX exports ship VAE configs without scaling_factor.
        SD 1.x uses 0.18215.  Use that as the explicit product default so both
        final decode and progress decode stay consistent.
        """
        try:
            config = getattr(getattr(pipe, "vae_decoder", None), "config", None)
            if isinstance(config, dict):
                value = config.get("scaling_factor")
            else:
                value = getattr(config, "scaling_factor", None)
            if value is not None:
                return float(value)
        except Exception:
            pass
        return 0.18215

    def _extract_vae_sample(self, output):
        """Normalize several Optimum/Diffusers VAE return shapes to one array."""
        if hasattr(output, "sample"):
            return output.sample
        if isinstance(output, dict):
            if "sample" in output:
                return output["sample"]
            if "images" in output:
                return output["images"]
        if isinstance(output, (list, tuple)) and output:
            return output[0]
        return output

    def _write_latent_progress_preview(self, pipe, request: CinterImageRequest, step: int, total_steps: int, latents) -> None:
        """Decode real ONNX latents into the existing frontend step_####.jpg contract.

        Unlike the previous placeholder progress marker, this writes actual
        Stable Diffusion intermediate images.  current_image.jpg is still written
        only by CinterDraw after final generation.
        """
        if latents is None:
            print_log(f"ONNX progress skipped at step {step}: callback did not provide latents")
            return

        try:
            import numpy as np

            # Optimum ONNX callbacks usually provide numpy latents; handle torch
            # tensors too in case a future backend changes this.
            try:
                import torch
                if isinstance(latents, torch.Tensor):
                    latents_np = latents.detach().cpu().float().numpy()
                else:
                    latents_np = np.asarray(latents, dtype=np.float32)
            except Exception:
                latents_np = np.asarray(latents, dtype=np.float32)

            scaling_factor = self._vae_scaling_factor(pipe)
            latent_sample = latents_np / scaling_factor

            vae_decoder = getattr(pipe, "vae_decoder", None)
            if vae_decoder is None:
                print_log(f"ONNX progress skipped at step {step}: pipe has no vae_decoder")
                return

            # Optimum ORT VAE decoders have used both callable signatures across
            # versions.  Try the named form first because it matches the ONNX
            # input name used by exported SD pipelines.
            try:
                decoded = vae_decoder(latent_sample=latent_sample)
            except TypeError:
                decoded = vae_decoder(latent_sample)

            image_tensor = self._extract_vae_sample(decoded)
            image_np = np.asarray(image_tensor, dtype=np.float32)

            # Expected shape is NCHW in [-1, 1].  Accept NHWC too.
            if image_np.ndim == 4 and image_np.shape[1] in (1, 3, 4):
                image_np = np.transpose(image_np, (0, 2, 3, 1))

            if image_np.ndim == 4:
                image_np = image_np[0]

            image_np = (image_np / 2.0 + 0.5)
            image_np = np.nan_to_num(image_np, nan=0.0, posinf=1.0, neginf=0.0)
            image_np = np.clip(image_np, 0.0, 1.0)

            pil = Image.fromarray((image_np * 255.0).astype(np.uint8)).convert("RGB")
            preview_path = self._progress_preview_path(max(0, int(step)))
            pil.save(preview_path, quality=85)
            print_log(f"ONNX SD progress image saved: {preview_path}")
        except Exception as exc:
            print_log(f"ONNX SD progress image decode failed at step {step}: {exc}")

    def _make_callback(self, pipe, request: CinterImageRequest):
        total_steps = max(1, int(request.steps or 1))
        last_written = {"step": -1}

        def callback(step: int, timestep=None, latents=None):
            # Frontend contract: the first visible progress artifact is
            # step_0000.jpg. Diffusers/Optimum callback step numbering is not
            # consistent across versions; some ONNX pipelines call back first
            # with step=1. Therefore the first callback is always published as
            # step 0, using real callback latents, not a rendered placeholder.
            if last_written["step"] < 0:
                visible_step = 0
            else:
                try:
                    visible_step = int(step)
                except Exception:
                    visible_step = last_written["step"] + 1
                if visible_step <= last_written["step"]:
                    visible_step = last_written["step"] + 1

            visible_step = max(0, min(total_steps, visible_step))
            if visible_step == last_written["step"]:
                return

            last_written["step"] = visible_step
            progress = 0.12 + (0.78 * (float(visible_step) / float(total_steps)))
            self._update_job_progress(request, progress, f"Generating ONNX image {visible_step}/{total_steps}")
            self._write_latent_progress_preview(pipe, request, visible_step, total_steps, latents)

        return callback

    def _load_pipeline(self, request: CinterImageRequest):
        family = _clean_text(request.model_family).lower()
        load_path = resolve_dlc_runtime_path(request.model_onnx_path or request.load_path())
        load_path = enforce_local_runtime_directory(load_path, "ONNX image model")

        load_path_lc = load_path.lower()
        if not family:
            family = "sdxl" if ("sdxl" in load_path_lc or "sd_xl" in load_path_lc or "stable-diffusion-xl" in load_path_lc) else "sd15"

        key = "onnx|" + family + "|" + load_path
        if key in CinterRuntimeCache.image_pipelines:
            pipe = CinterRuntimeCache.image_pipelines[key]
            try:
                pipe.set_progress_bar_config(disable=True)
            except Exception:
                pass
            self._update_job_progress(request, 0.10, "ONNX pipeline cached")
            return pipe

        print_log(f"CinterONNXImageRuntime loading {load_path}")
        self._update_job_progress(request, 0.05, "Loading ONNX model")
        self._validate_optimum_onnx_pipeline_dir(load_path, family)

        try:
            from optimum.onnxruntime import ORTStableDiffusionPipeline, ORTStableDiffusionXLPipeline
        except Exception as exc:
            raise RuntimeError(
                "ONNX image runtime requires optimum.onnxruntime. "
                "Install/bundle optimum plus optimum-onnx."
            ) from exc

        pipe_cls = ORTStableDiffusionXLPipeline if family == "sdxl" or "sdxl" in load_path_lc else ORTStableDiffusionPipeline
        provider_list = self._providers()
        provider = provider_list[0]

        print_log(f"CinterONNXImageRuntime creating ORT pipeline with provider {provider}")
        try:
            pipe = pipe_cls.from_pretrained(load_path, provider=provider, local_files_only=True)
        except TypeError:
            pipe = pipe_cls.from_pretrained(load_path, provider=provider)

        try:
            pipe.set_progress_bar_config(disable=True)
        except Exception as exc:
            print_log(f"CinterONNXImageRuntime progress-bar disable skipped: {exc}")

        CinterRuntimeCache.image_pipelines[key] = pipe
        print_log(f"CinterONNXImageRuntime ORT pipeline created with provider {provider}")
        self._update_job_progress(request, 0.12, "ONNX model loaded")
        return pipe

    def generate(self, request: CinterImageRequest) -> Image.Image:
        if request.use_img2img:
            print_log("CinterONNXImageRuntime: source image ignored because ONNX img2img is not wired; running text-to-image.")

        prompt = str(request.prompt or "").strip()
        if not prompt:
            raise ValueError("Image request contract error: prompt_text is empty for ONNX generation.")

        pipe = self._load_pipeline(request)

        steps = max(1, int(request.steps or 1))
        kwargs = dict(
            prompt=prompt,
            negative_prompt=request.negative_prompt or None,
            width=request.width,
            height=request.height,
            num_inference_steps=steps,
            generator=torch.Generator(device="cpu").manual_seed(int(request.seed or 0)),
            callback=self._make_callback(pipe, request),
            callback_steps=1,
        )
        kwargs = {k: v for k, v in kwargs.items() if v is not None}

        print_log(f"CinterONNXImageRuntime starting generation prompt={prompt!r} steps={steps} size={request.width}x{request.height}")
        self._update_job_progress(request, 0.12, "Starting ONNX inference")
        try:
            result = pipe(**kwargs)
        except TypeError as exc:
            if "callback" not in str(exc) and "callback_steps" not in str(exc):
                raise
            print_log(f"CinterONNXImageRuntime callback unsupported by this Optimum pipeline; retrying without callback: {exc}")
            print_log("CinterONNXImageRuntime callback unavailable; ONNX intermediate images will not be published for this run")
            self._update_job_progress(request, 0.20, "ONNX running without step callback")
            kwargs.pop("callback", None)
            kwargs.pop("callback_steps", None)
            result = pipe(**kwargs)

        print_log("CinterONNXImageRuntime generation returned")
        self._update_job_progress(request, 0.92, "ONNX generation complete; saving image")
        return result.images[0]


class CinterRyzenAIImageRuntime:
    """Runtime bridge for AMD Ryzen AI / sd-sandbox Stable Diffusion folders.

    CinterForge owns path resolution through CinterFileIO.  The supported shipped
    layout for this runtime is exactly:

        <DLC root>/SD 1.5 Ryzen/stable-diffusion-1-5-ryzen
        <DLC root>/SD 1.5 Ryzen/sd-sandbox

    Do not walk parent folders, do not use environment variables, and do not
    launch a second Python interpreter.  The worker is already running inside the
    app's Python runtime, so the AMD runner is invoked in-process.
    """

    _RYZEN_SD15_MODEL_RELATIVE_PATH = "SD 1.5 Ryzen/stable-diffusion-1-5-ryzen"
    _RYZEN_SD15_SANDBOX_RELATIVE_PATH = "SD 1.5 Ryzen/sd-sandbox"

    def _validate_model_dir(self, load_path: str) -> str:
        load_path = enforce_local_runtime_directory(load_path, "RyzenAI image model")

        required_paths = [
            os.path.join(load_path, "scheduler", "scheduler_config.json"),
            os.path.join(load_path, "tokenizer", "vocab.json"),
            os.path.join(load_path, "tokenizer", "merges.txt"),
            os.path.join(load_path, "text_encoder"),
            os.path.join(load_path, "unet", "dd"),
            os.path.join(load_path, "vae_decoder", "dd"),
        ]
        missing = [p for p in required_paths if not os.path.exists(p)]
        if missing:
            raise FileNotFoundError(
                "RyzenAI SD 1.5 model folder is incomplete or is not the AMD sd-sandbox component layout. "
                "Missing:\n" + "\n".join(missing) + f"\nModel folder: {load_path}"
            )
        return load_path

    def _sandbox_root(self) -> str:
        """Return the one supported packaged AMD sd-sandbox location."""
        sandbox_root = cinterforgeDLCAssetPath(self._RYZEN_SD15_SANDBOX_RELATIVE_PATH)
        run_script = os.path.join(sandbox_root, "test", "run_sd.py")
        if not os.path.isfile(run_script):
            raise FileNotFoundError(
                "RyzenAI sd-sandbox is missing from the packaged DLC asset location.\n"
                f"Expected script: {run_script}\n"
                f"Expected folder: {sandbox_root}"
            )
        return sandbox_root

    def _latest_image(self, roots: list[str], since: float) -> str:
        candidates: list[str] = []
        for root in roots:
            for ext in ("*.png", "*.jpg", "*.jpeg"):
                candidates.extend(glob.glob(os.path.join(root, "**", ext), recursive=True))
        candidates = [p for p in candidates if os.path.isfile(p) and os.path.getmtime(p) >= since]
        if not candidates:
            raise FileNotFoundError("RyzenAI sd-sandbox finished but no generated image file was found.")
        return max(candidates, key=os.path.getmtime)

    def _run_sd15_in_process(self, request: CinterImageRequest, sandbox_root: str, load_path: str, out_dir: str) -> None:
        """Run AMD sd-sandbox test/run_sd.py inside the current worker process."""
        import contextlib
        import io
        import runpy
        import traceback

        test_dir = os.path.join(sandbox_root, "test")
        run_script = os.path.join(test_dir, "run_sd.py")
        os.makedirs(out_dir, exist_ok=True)

        # The AMD SD 1.5 NPU package/config is a 512x512 pipeline.  The older
        # subprocess bridge went through run_pipelines.py, whose YAML defaults
        # also resolve sd_15 to 512x512.
        width = 512
        height = 512

        argv = [
            run_script,
            "--model_id", "amd/stable-diffusion-1.5-amdnpu",
            "--model_path", load_path,
            "--prompt", request.prompt or "",
            "--num_inference_steps", str(max(1, int(request.steps or 20))),
            "--width", str(width),
            "--height", str(height),
            "--seed", str(int(request.seed or 0)),
            "--profiling_rounds", "1",
            "--output_path", out_dir,
            "--no_excel",
        ]

        old_argv = sys.argv[:]
        old_cwd = os.getcwd()
        old_path = sys.path[:]
        stdout = io.StringIO()
        stderr = io.StringIO()

        env_updates = {
            "PYTHONUNBUFFERED": "1",
            "CINTER_RYZENAI_MODEL_PATH": load_path,
            "CINTER_RYZENAI_OUTPUT_DIR": out_dir,
        }
        if "DD_PLUGINS_ROOT" not in os.environ:
            env_updates["DD_PLUGINS_ROOT"] = r"C:\Program Files\RyzenAI\1.7.1\GenAI-SD\lib\transaction\stx"

        old_env_values = {key: os.environ.get(key) for key in env_updates}

        print_log("CinterRyzenAIImageRuntime in-process run: " + " ".join(shlex.quote(x) for x in argv))

        try:
            os.environ.update(env_updates)
            os.chdir(test_dir)
            sys.argv = argv
            if sandbox_root not in sys.path:
                sys.path.insert(0, sandbox_root)
            src_path = os.path.join(sandbox_root, "src")
            if src_path not in sys.path:
                sys.path.insert(0, src_path)

            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                runpy.run_path(run_script, run_name="__main__")

        except SystemExit as exc:
            code = exc.code
            if code not in (None, 0):
                raise RuntimeError(
                    "RyzenAI in-process run_sd.py exited with a non-zero status.\n\n"
                    f"Exit code: {code}\n\nSTDOUT:\n{stdout.getvalue()[-6000:]}\n\nSTDERR:\n{stderr.getvalue()[-6000:]}"
                ) from exc
        except Exception as exc:
            raise RuntimeError(
                "RyzenAI in-process run_sd.py failed.\n\n"
                f"Script: {run_script}\n"
                f"Model path: {load_path}\n"
                f"Output dir: {out_dir}\n\n"
                f"STDOUT:\n{stdout.getvalue()[-6000:]}\n\n"
                f"STDERR:\n{stderr.getvalue()[-6000:]}\n\n"
                f"Traceback:\n{traceback.format_exc()}"
            ) from exc
        finally:
            sys.argv = old_argv
            os.chdir(old_cwd)
            sys.path[:] = old_path
            for key, old_value in old_env_values.items():
                if old_value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = old_value

        captured_out = stdout.getvalue().strip()
        captured_err = stderr.getvalue().strip()
        if captured_out:
            print_log("CinterRyzenAIImageRuntime stdout:\n" + captured_out[-3000:])
        if captured_err:
            print_log("CinterRyzenAIImageRuntime stderr:\n" + captured_err[-3000:])

    def generate(self, request: CinterImageRequest) -> Image.Image:
        load_path = resolve_dlc_runtime_path(request.model_onnx_path or request.load_path())
        load_path = self._validate_model_dir(load_path)

        expected_model_path = cinterforgeDLCAssetPath(self._RYZEN_SD15_MODEL_RELATIVE_PATH)
        if os.path.normcase(os.path.realpath(load_path)) != os.path.normcase(os.path.realpath(expected_model_path)):
            raise RuntimeError(
                "RyzenAI SD 1.5 runtime only supports the packaged DLC model path.\n"
                f"Selected model path: {load_path}\n"
                f"Expected model path: {expected_model_path}"
            )

        if not is_windows():
            raise RuntimeError(
                "RyzenAI image runtime requires Windows with the AMD RyzenAI/sd-sandbox runtime stack. "
                f"Model folder: {load_path}"
            )

        if request.use_img2img:
            print_log("CinterRyzenAIImageRuntime: source image ignored because AMD sd-sandbox SD 1.5 text-to-image is wired here.")

        sandbox_root = self._sandbox_root()
        out_dir = tempfile.mkdtemp(prefix="cinter_ryzenai_")
        before = __import__("time").time() - 2.0

        self._run_sd15_in_process(request, sandbox_root, load_path, out_dir)

        image_path = self._latest_image([out_dir], before)
        print_log(f"CinterRyzenAIImageRuntime generated {image_path}")
        return Image.open(image_path).convert("RGB")


import threading as _gguf_threading
_GGUF_NATIVE_LOAD_LOCK = _gguf_threading.RLock()

# llama.cpp GGUF runtime used for local SmolLM text models.
class CinterGGUFTextRuntime:
    @staticmethod
    def _pleias_tokenizer(model_file):
        """Use the original tokenizer for the custom GGUF pre-tokenizer.

        The native metadata override only enables vocabulary initialization.
        Actual input tokenization uses the pinned upstream tokenizer, and its
        vocabulary must match the GGUF before a single completion is allowed.
        """
        import hashlib
        from transformers import PreTrainedTokenizerFast
        from llama_cpp.llama_tokenizer import LlamaHFTokenizer
        target = model_file.parent / 'tokenizer.json'
        receipt = model_file.parent / 'tokenizer-receipt.json'
        if not target.is_file() or not receipt.is_file():
            raise FileNotFoundError('Official Pleias tokenizer missing; run Plugins: ./Cinter setup models --model pleias-rag-1b-q4_k_m')
        raw = target.read_bytes()
        meta = json.loads(receipt.read_text(encoding='utf-8'))
        if (meta.get('source') != 'PleIAs/Pleias-RAG-1B@c2903193af5f76e28adc52850ca3e1a1b5dbfa9d' or
                meta.get('bytes') != len(raw) or meta.get('sha256') != hashlib.sha256(raw).hexdigest()):
            raise ValueError('Official Pleias tokenizer receipt mismatch')
        fast = PreTrainedTokenizerFast(tokenizer_file=str(target), clean_up_tokenization_spaces=False,
                                      unk_token='[UNK]', eos_token='<|end_of_text|>', bos_token='<|begin_of_text|>', pad_token='[PAD]')
        vocab = fast.get_vocab()
        required = ('<|query_start|>', '<|query_end|>', '<|source_start|>', '<|source_id|>',
                    '<|source_end|>', '<|language_start|>', '<|answer_start|>', '<|answer_end|>')
        if any(token not in vocab or fast.encode(token, add_special_tokens=False) != [vocab[token]]
               for token in required):
            raise ValueError('Pleias tokenizer lacks single-token query/source/answer controls')
        return LlamaHFTokenizer(fast), vocab

    @staticmethod
    def _validate_pleias_vocab(llama, vocab):
        if len(vocab) != llama._model.n_vocab():
            raise ValueError('Official Pleias vocabulary size differs from GGUF')
        for token, index in vocab.items():
            if llama._model.token_get_text(index) != token:
                raise ValueError(f'Official Pleias tokenizer differs from GGUF at token {index}')

    @staticmethod
    def _load_native_with_diagnostics(loader, kwargs):
        # llama.cpp's logger is process-wide. Serialize model initialization and
        # restore the exact pinned wrapper callback even if loading fails.
        with _GGUF_NATIVE_LOAD_LOCK:
            try:
                import llama_cpp
                from llama_cpp._logger import llama_log_callback as original
                import ctypes
            except ImportError:
                # Unit tests may provide only the Llama constructor.
                return loader(**kwargs)
            errors = []
            @llama_cpp.llama_log_callback
            def capture(level, text, user_data):
                original(level, text, user_data)
                # The bundled wrapper's level mapping differs from its newer
                # native library. Capture warning/error candidates and prefer
                # explicit loader failures over unrelated device diagnostics.
                if level in (3, 4, 5) and text:
                    value = text.decode('utf-8', errors='replace').strip()
                    if value:
                        errors.append(value)
                        del errors[:-80]
            llama_cpp.llama_log_set(capture, ctypes.c_void_p(0))
            try:
                return loader(**kwargs)
            except Exception as error:
                fatal = [value for value in errors if any(marker in value.lower() for marker in ('error loading', 'failed to load', 'unknown pre-tokenizer', 'failed to initialize', 'failed to create'))]
                detail = ' | '.join(fatal or errors[-12:])
                if detail:
                    raise RuntimeError(f"{error}; llama.cpp: {detail[:4000]}") from error
                raise
            finally:
                llama_cpp.llama_log_set(original, ctypes.c_void_p(0))

    # Load/cache a local GGUF model with no network fallback.
    def _load_llama(self, request: CinterTextRequest):
        reject_remote_model_reference(request.model_path, "GGUF text runtime")
        model_path = enforce_local_runtime_file(request.model_path, (".gguf",), "GGUF text runtime")
        key = "gguf|" + model_path
        if key in CinterRuntimeCache.text_models:
            return CinterRuntimeCache.text_models[key]

        try:
            from llama_cpp import Llama
            try:
                import llama_cpp.llama_chat_format as _llama_chat_format
                _orig_formatter = getattr(_llama_chat_format, "Jinja2ChatFormatter", None)
                if _orig_formatter is not None and not getattr(_orig_formatter, "_cinter_safe_wrapper", False):
                    class _CinterSafeJinja2ChatFormatter:
                        _cinter_safe_wrapper = True
                        def __init__(self, *args, **kwargs):
                            self._inner = None
                            try:
                                self._inner = _orig_formatter(*args, **kwargs)
                            except Exception as formatter_error:
                                # Some GGUFs, including newer SmolLM3 builds, carry
                                # tokenizer.chat_template metadata using Jinja tags not
                                # supported by the llama-cpp-python/Jinja version bundled
                                # with the app. CinterForge uses raw completion with its
                                # own ChatML prompt below, but llama-cpp still constructs
                                # a chat handler during Llama() init. Keep that init from
                                # failing while leaving the raw completion path unchanged.
                                print_log(f"CinterGGUFTextRuntime ignored invalid GGUF chat template: {formatter_error!r}")

                        def to_chat_handler(self):
                            if self._inner is not None and hasattr(self._inner, "to_chat_handler"):
                                return self._inner.to_chat_handler()
                            return self

                        def __call__(self, *args, **kwargs):
                            if self._inner is not None:
                                return self._inner(*args, **kwargs)
                            messages = kwargs.get("messages") if isinstance(kwargs, dict) else None
                            if messages is None and args and isinstance(args[0], list):
                                messages = args[0]
                            if isinstance(messages, list):
                                return "\n".join(str((m or {}).get("content", "")) for m in messages)
                            return ""
                    _llama_chat_format.Jinja2ChatFormatter = _CinterSafeJinja2ChatFormatter
            except Exception as patch_error:
                print_log(f"CinterGGUFTextRuntime chat-template safety patch skipped: {patch_error!r}")
        except Exception as exc:
            raise RuntimeError("GGUF text runtime requires llama-cpp-python, already listed in requirements.") from exc

        model_file = Path(model_path)
        receipt_path = model_file.parent / "cinterforge-model.json"
        if receipt_path.is_file():
            import hashlib
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            if receipt.get("builtin_owner") == "Cinter":
                if receipt.get("filename") != model_file.name or receipt.get("size") != model_file.stat().st_size:
                    raise ValueError(f"Cinter GGUF does not match its installation receipt: {model_file}")
                expected = receipt.get("sha256")
                if not isinstance(expected, str) or len(expected) != 64:
                    raise ValueError(f"Missing Cinter GGUF SHA-256: {receipt_path}")
                with model_file.open("rb") as stream:
                    actual = hashlib.file_digest(stream, "sha256").hexdigest()
                if actual != expected:
                    raise ValueError(f"Cinter GGUF SHA-256 mismatch: {model_file}; expected={expected}; actual={actual}")
                print_log(f"CinterGGUFTextRuntime verified native model receipt: {actual}")
        with model_file.open("rb") as stream:
            header = stream.read(8)
        if len(header) != 8 or header[:4] != b"GGUF":
            raise ValueError(f"Invalid GGUF header: {model_path} ({model_file.stat().st_size} bytes; magic={header[:4].hex()})")
        version = int.from_bytes(header[4:], "little")
        print_log(f"CinterGGUFTextRuntime loading {model_path}; bytes={model_file.stat().st_size}; GGUF version={version}; platform={platform_module.system()}/{platform_module.machine()}")
        kwargs = {
            "model_path": model_path,
            "n_ctx": 4096,
            # llama.cpp writes the actual model loader error to stderr. Keep
            # that stream enabled during initialization, including failures.
            "verbose": True,
            # CinterForge calls llama.cpp as a plain completion runtime after
            # formatting its own prompt.  Some GGUFs ship tokenizer.chat_template
            # metadata containing newer Jinja tags unsupported by the bundled
            # llama-cpp-python/Jinja stack (for example SmolLM3 `{% generation %}`).
            # llama-cpp-python parses GGUF chat templates during Llama() init even
            # when we never call create_chat_completion(). The safety wrapper above
            # ignores invalid embedded templates, while this keeps an explicit known
            # chat_format for any future chat-completion caller. Raw completion below
            # is unchanged.
            "chat_format": "chatml",
        }
        pleias_vocab = None
        if self._is_pleias(request):
            tokenizer, pleias_vocab = self._pleias_tokenizer(model_file)
            kwargs.update(tokenizer=tokenizer, kv_overrides={'tokenizer.ggml.pre': 'gpt-2'})
        # llama.cpp can offload when available; safe default keeps CPU compatibility.
        if has_nvidia_gpu():
            kwargs["n_gpu_layers"] = -1
        try:
            llama = self._load_native_with_diagnostics(Llama, kwargs)
            if pleias_vocab is not None:
                try:
                    self._validate_pleias_vocab(llama, pleias_vocab)
                except Exception:
                    llama.close()
                    raise
        except Exception as exc:
            print_log(f"[CinterGGUFTextRuntime] native loader failed: {exc!r}; see preceding llama.cpp stderr; model={model_path}; bytes={model_file.stat().st_size}; version={version}")
            raise
        # Keep ordinary inference quiet, as before. Do not retry with other
        # models or suppress any failure from native initialization.
        llama.verbose = False
        CinterRuntimeCache.text_models[key] = llama
        return llama

    # Format a ChatML prompt for the local instruct GGUF models.
    def _format_prompt(self, request: CinterTextRequest) -> str:
        """Format prompt for local instruct GGUF models.

        SmolLM2 Instruct GGUF uses a ChatML-style template. The previous
        <|system|>/<|user|> tags caused the model to emit role/control tokens
        and generic refusal text.
        """
        system = request.system_prompt or "You are Cinter. Be brief."
        if self._is_pleias(request):
            # The original Pleias-RAG-1B tokenizer/library uses source_id and
            # answer_start (not the incompatible names in some GGUF readmes).
            # Preserve native controls. Conversational style belongs inside the
            # query; only actual retrieved evidence belongs in source passages.
            def content(value):
                return re.sub(r"<\|[^|]*\|>", "", str(value or "")).strip()
            query = content(request.rag_query if request.rag_query is not None else request.prompt)
            if not query:
                raise ValueError("Pleias query is empty")
            if request.conversation_mode == "direct":
                # The plain-chat caller supplies a concise identity/style prompt.
                # Recent chat is context, never evidence or artificial sources.
                history = "\n".join(content(item)[:500] for item in request.conversation_history[-8:])
                query = (content(system) + "\n"
                         "Reply in natural conversation, directly to the current message. "
                         "Use first person when speaking about yourself. "
                         "Stay on the current topic; explain in detail when helpful. "
                         "If you don't know, say so. "
                         "Give an answer in your own words without citations.\n"
                         + ("Recent conversation:\n" + history + "\n" if history else "")
                         + "Current message: " + query)
            elif request.conversation_mode == "helper":
                query = content(system) + "\n" + query
            elif request.conversation_mode == "grounded":
                query = (content(system) + "\nRespond in friendly, natural conversation. "
                         "Use the supplied passages for factual claims; acknowledge unknowns. "
                         "Stay on the current question and use as much detail as warranted.\n"
                         "Current question: " + query)
            parts = ["<|query_start|>" + query + "<|query_end|>"]
            for index, text in enumerate((content(item) for item in request.rag_sources), 1):
                if text:
                    parts.append(f"<|source_start|><|source_id|>{index} {text}<|source_end|>")
            # Grounded turns follow the original library's reasoning format.
            # Source-free direct mode is experimental; no artificial sources.
            parts.append("<|language_start|>" if len(parts) > 1 else "<|answer_start|>")
            return "\n".join(parts)
        return (
            "<|im_start|>system\n" + system.strip() + "<|im_end|>\n"
            "<|im_start|>user\n" + request.prompt.strip() + "<|im_end|>\n"
            "<|im_start|>assistant\n"
        )

    @staticmethod
    def _is_pleias(request: CinterTextRequest) -> bool:
        return (request.model_id.lower().startswith('pleias-') or
                Path(request.model_path).name.lower().startswith('pleias-rag-'))

    @staticmethod
    def _direct_pleias_control_filter(vocab, stops):
        # Direct chat starts inside the answer section. Prevent the specialized
        # RAG model from reopening query/source/reasoning sections mid-answer.
        # Leave every ordinary text token and all legitimate EOS tokens intact.
        blocked = tuple(sorted({index for token, index in vocab.items()
                                if re.fullmatch(r"<\|[^|]+\|>", token) and index not in stops}))

        def filter_controls(input_ids, scores):
            for index in blocked:
                scores[index] = float("-inf")
            return scores

        return filter_controls

    def generate(self, request: CinterTextRequest) -> str:
        llama = self._load_llama(request)
        pleias = self._is_pleias(request)
        formatted = self._format_prompt(request)
        if pleias:
            # llama-cpp-python's ordinary completion API decodes with
            # skip_special_tokens=True for an HF tokenizer. Generate token IDs
            # explicitly, so the answer boundary and stopping controls survive.
            tokenizer = llama.tokenizer_.hf_tokenizer
            vocab = tokenizer.get_vocab()
            prompt = tokenizer.encode(formatted, add_special_tokens=False)
            limit = min(request.max_tokens, llama.n_ctx() - len(prompt))
            if limit <= 0:
                raise ValueError("Pleias query and sources exceed the local context window")
            stops = {llama.token_eos(), vocab["<|answer_end|>"], vocab["<|query_start|>"]}
            if "<|end_of_text|>" in vocab:
                stops.add(vocab["<|end_of_text|>"])
            from itertools import islice
            tokens = []
            direct = request.conversation_mode in ("direct", "helper") and not request.rag_sources
            options = dict(temp=request.temperature, top_p=request.top_p, repeat_penalty=1.15 if request.conversation_mode == "helper" else 1.0, reset=True)
            if direct:
                # llama-cpp-python 0.3.19 runs these processors before sampling.
                # The normal grounded RAG protocol is deliberately unaffected.
                options["logits_processor"] = [self._direct_pleias_control_filter(vocab, stops)]
            stream = llama.generate(prompt, **options)
            finish_reason = "token_limit"
            try:
                for token in islice(stream, limit):
                    if token in stops:
                        finish_reason = "stop"
                        break
                    tokens.append(token)
                else:
                    if len(tokens) < limit:
                        finish_reason = "stream_end"
            finally:
                stream.close()
            print_log(f"[Pleias] mode={request.conversation_mode or 'structured'} prompt_tokens={len(prompt)} "
                      f"generated_tokens={len(tokens)} budget={limit} finish={finish_reason}")
            text = tokenizer.decode(tokens, skip_special_tokens=False).strip()
        else:
            result = llama(formatted, max_tokens=request.max_tokens, temperature=request.temperature,
                           top_p=request.top_p, stop=["<|im_end|>", "<|im_start|>", "<|user|>", "<|system|>", "</s>"])
            choices = result.get("choices") if isinstance(result, dict) else None
            text = str(choices[0].get("text") or "").strip() if choices else str(result or "").strip()
        if pleias:
            marker = "<|answer_start|>"
            if marker in text:
                text = text.split(marker, 1)[1].strip()
            elif formatted.endswith("<|language_start|>") or (
                    not direct and re.search(r"<\|(?:language|query_analysis|query_report|source_analysis|source_report|draft)_", text)):
                # Never expose a structured reasoning/draft sequence as an answer.
                raise RuntimeError(f"Pleias did not generate a final answer (finish={finish_reason}, generated={len(tokens)}, budget={limit})")
            text = text.split("<|answer_end|>", 1)[0].strip()
            # The public chat bubble displays the answer, not Pleias XML-like
            # control syntax. Preserve the quoted text for the existing RAG
            # grounding validator. In direct chat there are deliberately no
            # sources: an emitted reference wrapper is formatting, not evidence.
            # Keep the generated prose, log the discarded ungrounded reference,
            # and never promote it to a verified answer. Grounded requests retain
            # strict reference validation, even when retrieval found nothing.
            def clean_reference(match):
                if request.conversation_mode == "direct" and not request.rag_sources:
                    print_log("[Pleias] discarded ungrounded reference in direct conversation")
                    return match.group(2)
                if not 1 <= int(match.group(1)) <= len(request.rag_sources):
                    raise RuntimeError("Pleias answer referenced a source that was not supplied")
                return match.group(2)
            text = re.sub(r'<ref\s+name="<\|source_id\|>(\d+)">(.*?)</ref>', clean_reference, text, flags=re.S)
            if request.conversation_mode == "direct" and not request.rag_sources:
                # Pleias may emit a dangling ref or a source ID without a matching
                # closing tag. Direct dialogue has no citations: preserve prose
                # and remove only reference markup, not arbitrary model controls.
                text = re.sub(r"<ref\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>", "", text, flags=re.I)
                text = re.sub(r"</ref\s*>", "", text, flags=re.I)
                text = re.sub(r"<\|source_id\|>\s*\d*", "", text)
                text = re.sub(r"<\|source_(?:start|end)\|>", "", text)
                # A truncated opening citation at the end carries no answer text.
                text = re.sub(r"\s*</?ref\b[^>]*$", "", text, flags=re.I).strip()
                # An answer followed by unexpected control syntax is still an
                # answer. Stop displaying at that boundary, never expose a new
                # reasoning or source segment as conversational prose.
                boundary = re.search(r"<\|[^|]*\|>|</?ref\b", text)
                if boundary and text[:boundary.start()].strip():
                    print_log("[Pleias] direct answer ended at unexpected control: " + boundary.group(0)[:80])
                    text = text[:boundary.start()].strip()
            if re.search(r"<\|[^|]*\|>|</?ref\b", text):
                raise RuntimeError("Pleias returned incomplete answer control syntax")
            # Detect the observed Stack Exchange/web continuation, not ordinary
            # markdown tables. Surface a model failure rather than fake a reply.
            lower = text.lower()
            if ("improve this answer" in lower and ("your answer" in lower or "up vote" in lower)) or not text:
                raise RuntimeError("Pleias returned a web-text continuation instead of an answer; use Local RAG or a conversational instruction model")
        return text



# Facade used by CinterDraw/CinterSpeak so callers do not know backend details.
class CinterAIRuntime:
    """Factory facade used by CinterDraw and CinterSpeak."""

    @staticmethod
    # Factory method for image runtime selection.
    def image_runtime_for(request: CinterImageRequest):
        runtime = preferred_image_runtime(request)
        print_log(f"CinterAIRuntime selected image runtime: {runtime} device={preferred_torch_device()}")
        if runtime == "workflow":
            return CinterPanoramaWorkflowRuntime()
        if runtime == "onnx":
            return CinterONNXImageRuntime()
        if runtime == "ryzenai":
            return CinterRyzenAIImageRuntime()
        return CinterDiffusersImageRuntime()

    @staticmethod
    # Generate an image through the selected image runtime.
    def generate_image(request: CinterImageRequest) -> Image.Image:
        return CinterAIRuntime.image_runtime_for(request).generate(request)

    @staticmethod
    # Generate text through the selected text runtime.
    def generate_text(request: CinterTextRequest) -> str:
        runtime = _clean_text(request.model_runtime).lower()
        if runtime == "gguf":
            return CinterGGUFTextRuntime().generate(request)
        raise ValueError(
            "Text model contract error: unsupported llm_model_runtime. "
            f"Production runtime only accepts local 'gguf', got {request.model_runtime!r}."
        )


# Prepare source images for img2img by fitting them into the requested generation canvas.
def prepare_init_image(path: str, target_w: int, target_h: int) -> Image.Image:
    print_log(f"Prepared init image trying: {path}")
    img = Image.open(path).convert("RGB")
    img.thumbnail((target_w, target_h), Image.LANCZOS)
    canvas = Image.new("RGB", (target_w, target_h), (0, 0, 0))
    x = (target_w - img.width) // 2
    y = (target_h - img.height) // 2
    canvas.paste(img, (x, y))
    return canvas


def fitted_source_rect(source_w: int, source_h: int, target_w: int, target_h: int) -> tuple[int, int, int, int]:
    # Match prepare_init_image(): fit the source into the generation canvas without stretching.
    # The returned rectangle is the non-padded source area in target-canvas coordinates.
    if source_w <= 0 or source_h <= 0 or target_w <= 0 or target_h <= 0:
        return (0, 0, max(0, target_w), max(0, target_h))
    scale = min(float(target_w) / float(source_w), float(target_h) / float(source_h))
    fit_w = max(1, int(round(float(source_w) * scale)))
    fit_h = max(1, int(round(float(source_h) * scale)))
    x = max(0, (int(target_w) - fit_w) // 2)
    y = max(0, (int(target_h) - fit_h) // 2)
    return (x, y, min(int(target_w), x + fit_w), min(int(target_h), y + fit_h))


def crop_img2img_progress_image_to_source_aspect(path: str, source_path: str, target_w: int, target_h: int) -> bool:
    # Apply the same letterbox/pillarbox crop used for the final img2img output to
    # a progress preview file that has just been written by the step callback.
    # This keeps the visible progress sequence in the same aspect/crop space as
    # current_image.jpg, avoiding a large visual jump at the end of generation.
    try:
        if not path or not os.path.isfile(path):
            return False
        with Image.open(path) as preview:
            original_size = preview.size
            cropped = crop_img2img_output_to_source_aspect(preview.convert("RGB"), source_path, target_w, target_h)
        if cropped.size == original_size:
            return False
        tmp_path = path + ".tmp"
        cropped.save(tmp_path, format="JPEG", quality=92)
        os.replace(tmp_path, path)
        print_log(f"Img2img progress padding crop applied: {path} {original_size[0]}x{original_size[1]} -> {cropped.width}x{cropped.height}")
        return True
    except Exception as exc:
        print_log(f"Img2img progress padding crop failed for {path}: {exc}")
        try:
            tmp_path = path + ".tmp"
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        return False


def make_img2img_progress_crop_callback(request: CinterImageRequest) -> Callable:
    original_callback = request.callback_on_step_end
    started_at = time.time() - 2.0
    cropped_paths: set[str] = set()

    def crop_new_progress_files() -> None:
        try:
            progress_folder = cinterforgeProgressImagesPath()
            for path in sorted(glob.glob(os.path.join(progress_folder, "step_*.jpg"))):
                if path in cropped_paths:
                    continue
                try:
                    if os.path.getmtime(path) < started_at:
                        continue
                except Exception:
                    continue
                cropped_paths.add(path)
                crop_img2img_progress_image_to_source_aspect(path, request.source_image_path, request.width, request.height)
        except Exception as exc:
            print_log(f"Img2img progress padding crop scan failed: {exc}")

    def callback(*args, **kwargs):
        result = original_callback(*args, **kwargs)
        crop_new_progress_files()
        return result

    return callback


def crop_img2img_output_to_source_aspect(image: Image.Image, source_path: str, target_w: int, target_h: int) -> Image.Image:
    # Img2img starts from a letterboxed/pillarboxed init canvas when the source aspect
    # does not match the requested generation canvas.  Diffusers tends to preserve that
    # padding, which then becomes black bands inside the card art.  Crop the final image
    # back to the fitted source rectangle so the published artwork matches the source
    # aspect and contains only generated image content.
    try:
        with Image.open(source_path) as src:
            source_w, source_h = src.size
        left, top, right, bottom = fitted_source_rect(source_w, source_h, int(target_w), int(target_h))
        if left <= 0 and top <= 0 and right >= int(target_w) and bottom >= int(target_h):
            return image

        out_w, out_h = image.size
        sx = float(out_w) / max(1.0, float(target_w))
        sy = float(out_h) / max(1.0, float(target_h))
        crop_box = (
            max(0, min(out_w - 1, int(round(left * sx)))),
            max(0, min(out_h - 1, int(round(top * sy)))),
            max(1, min(out_w, int(round(right * sx)))),
            max(1, min(out_h, int(round(bottom * sy)))),
        )
        if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
            print_log(f"Img2img padding crop skipped: invalid crop_box={crop_box} image={out_w}x{out_h} source={source_w}x{source_h} target={target_w}x{target_h}")
            return image
        cropped = image.crop(crop_box)
        print_log(
            "Img2img padding crop applied: "
            f"source={source_w}x{source_h} target={target_w}x{target_h} "
            f"output={out_w}x{out_h} crop_box={crop_box} cropped={cropped.width}x{cropped.height}"
        )
        return cropped
    except Exception as exc:
        print_log(f"Img2img padding crop failed; keeping uncropped output: {exc}")
        return image


# Backward-compatible helper.  It does not search; CinterFileIO owns layout.
def resolve_runtime_model_file(path_value: str, suffixes=(".gguf",)) -> str:
    raw = str(path_value or "").strip()
    if not raw:
        return ""
    return cinterforgeDLCAssetPath(raw)
