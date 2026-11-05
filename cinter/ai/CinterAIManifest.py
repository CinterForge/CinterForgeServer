"""CinterAIManifest - inline model manifest parsing for CinterForge AI runtimes.

This module deliberately does not locate or load loose generative_models.json
files from the website/Templates tree. The caller must pass the JSON payload
that came from the currently loaded template package. Build-time scripts may
write that asset into templates, and psd_to_json may bake it into runtime
template cards, but runtime backend code must not read the loose source file.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
import json
import os

from cinter.io.CinterLog import print_log
from cinter.io.CinterFileIO import cinterforgeDLCAssetPath


# Helper: validate a candidate path and return it only when it exists as a regular file.
def _try_path(path_value: str) -> Path | None:
    try:
        if not path_value:
            return None
        p = Path(path_value)
        if p.exists() and p.is_file():
            return p
    except Exception:
        pass
    return None


# Helper: try the application resource resolver first so dev and packaged paths behave the same.
def _resource_candidate(relative_path: str) -> Path | None:
    try:
        resolved = resource_path(relative_path)
        return _try_path(resolved)
    except Exception:
        return None


# Helper: support command-line/test execution where relative paths start at the current directory.
def _cwd_candidate(relative_path: str) -> Path | None:
    try:
        return _try_path(str(Path.cwd() / relative_path))
    except Exception:
        return None


# Backend model lookup must not walk the filesystem.  Static asset lookup goes
# through CinterFileIO.resource_path().
def _module_walk_candidate(relative_path: str) -> Path | None:
    return None

# Normalize manifest values to trimmed strings; generated JSON may contain bools, ints, nulls, or paths.
def _as_str(value: Any) -> str:
    return str(value or "").strip()



# Resolve manifest paths into concrete local runtime files/directories.
def _resolve_runtime_path(path_value: str, manifest_path: str = "", suffixes: tuple[str, ...] = ()) -> str:
    """Resolve a generated manifest path through CinterFileIO only.

    Runtime manifests should store paths relative to the app-owned Models root.
    Some older generated manifests accidentally wrote a leading slash, which
    makes a model-relative path look like a volume-root absolute path.  Keep real
    absolute paths subject to cinterforgeDLCAssetPath() validation, but retry a
    stripped model-relative form when the raw absolute path is not an actual file.
    """
    raw = str(path_value or "").strip()
    if not raw:
        return ""
    try:
        return cinterforgeDLCAssetPath(raw)
    except Exception:
        p = Path(raw).expanduser()
        stripped = raw.replace("\\", "/").lstrip("/")
        if p.is_absolute() and stripped and stripped != raw and not p.is_file():
            return cinterforgeDLCAssetPath(stripped)
        raise


# Legacy wrappers retained for imports; do not alter paths here.
def _gguf_sanitized_sidecar(path_value: str) -> str:
    return ""

def _prefer_sanitized_gguf(path_value: str) -> str:
    return str(path_value or "").strip()

@dataclass
# Data object for one normalized model row from generative_models.json.
class CinterAIModel:
    """Normalized model entry from the generated UI/runtime manifest."""

    id: str = ""
    name: str = ""
    selection_kind: str = ""
    bucket: str = ""
    repo_id: str = ""
    file_name: str = ""
    model_uri: str = ""
    card_uri: str = ""
    prompt_key: str = ""
    prompt_injection: str = ""
    descriptor_token: str = ""
    single_file: str = ""
    image_size: str = ""
    token_count: str = ""
    available: str = ""
    tested: str = ""
    size: str = ""
    updatable: str = ""
    dlc_name: str = ""
    dlc_path: str = ""
    model_path: str = ""
    model_output_path: str = ""
    model_file_path: str = ""
    model_runtime: str = ""
    model_family: str = ""
    model_source: str = ""
    has_onnx: str = ""
    has_baked_diffusers: str = ""
    onnx_dir: str = ""
    baked_diffusers_dir: str = ""
    base_model_id: str = ""
    base_path: str = ""
    lora_model_id: str = ""
    lora_path: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    # Convert one raw manifest model dictionary into the stable CinterAIModel shape used by runtimes.
    def from_dict(cls, data: dict[str, Any], bucket_name: str = "", bucket_kind: str = "") -> "CinterAIModel":
        kind = _as_str(data.get("selection_kind") or data.get("bucket_kind") or bucket_kind)
        return cls(
            id=_as_str(data.get("id")),
            name=_as_str(data.get("name") or data.get("label") or data.get("id")),
            selection_kind=kind,
            bucket=_as_str(data.get("bucket") or bucket_name),
            repo_id=_as_str(data.get("repo_id")),
            file_name=_as_str(data.get("file_name")),
            model_uri=_as_str(data.get("model_uri")),
            card_uri=_as_str(data.get("card_uri")),
            prompt_key=_as_str(data.get("prompt_key")),
            prompt_injection=_as_str(data.get("prompt_injection")),
            descriptor_token=_as_str(data.get("descriptor_token")),
            single_file=_as_str(data.get("single_file")),
            image_size=_as_str(data.get("image_size")),
            token_count=_as_str(data.get("token_count")),
            available=_as_str(data.get("available")),
            tested=_as_str(data.get("tested")),
            size=_as_str(data.get("size")),
            updatable=_as_str(data.get("updatable")),
            dlc_name=_as_str(data.get("dlc_name")),
            dlc_path=_as_str(data.get("dlc_path")),
            model_path=_as_str(data.get("model_path")),
            model_output_path=_as_str(data.get("model_output_path")),
            model_file_path=_as_str(data.get("model_file_path") or data.get("file_path")),
            model_runtime=_as_str(data.get("model_runtime") or data.get("runtime")),
            model_family=_as_str(data.get("model_family") or data.get("family")),
            model_source=_as_str(data.get("model_source")),
            has_onnx=_as_str(data.get("has_onnx")),
            has_baked_diffusers=_as_str(data.get("has_baked_diffusers")),
            onnx_dir=_as_str(data.get("onnx_dir")),
            baked_diffusers_dir=_as_str(data.get("baked_diffusers_dir")),
            base_model_id=_as_str(data.get("base_model_id")),
            base_path=_as_str(data.get("base_path")),
            lora_model_id=_as_str(data.get("lora_model_id")),
            lora_path=_as_str(data.get("lora_path")),
            raw=dict(data),
        )

    # Return the best loadable local path for this model based on runtime type.
    def best_runtime_path(self) -> str:
        manifest_path = ""
        try:
            manifest_path = get_manifest().path
        except Exception:
            manifest_path = ""

        if self.model_runtime == "onnx":
            return _resolve_runtime_path(self.onnx_dir or self.model_path, manifest_path, (".onnx",))
        if self.model_runtime == "lora":
            return _resolve_runtime_path(self.lora_path or self.model_file_path or self.model_path, manifest_path, (".safetensors", ".ckpt"))
        if self.model_runtime == "workflow":
            return _resolve_runtime_path(self.model_file_path or self.lora_path or self.model_path, manifest_path, (".json",))
        if self.model_runtime == "gguf":
            # Prefer the generated manifest path first. The bake script may have
            # redirected model_file_path to a sanitized sidecar GGUF. Do not
            # override it with the original cinterforge_dlcs spreadsheet output_file.
            resolved = _resolve_runtime_path(self.model_file_path or self.model_path, manifest_path, (".gguf",))
            if resolved:
                return _prefer_sanitized_gguf(resolved)

            return ""
        return _resolve_runtime_path(self.model_file_path or self.model_path or self.baked_diffusers_dir or self.base_path, manifest_path, (".safetensors", ".ckpt", ".bin", ".onnx", ".gguf"))


# Manifest loader/cache wrapper used by CinterDraw, CinterSpeak, and runtime adapters.
class CinterAIManifest:
    # Function: __init__.
    def __init__(self, jsonString: str = "", template_name: str = "") -> None:
        self.template_name = _as_str(template_name)
        self.source = "inline-template-json" if jsonString else "inline-template-json-missing"
        self.path = self.source
        self.payload: dict[str, Any] = {}
        self.models: list[CinterAIModel] = []
        self.defaults: dict[str, str] = {}
        if not jsonString:
            raise ValueError("CinterAIManifest requires inline generative_models_json from the loaded template package.")
        self.load(jsonString)

    # Parse buckets from generative_models.json while preserving backward-compatible flat model arrays.
    def load(self, jsonString: str) -> bool:

        if isinstance(jsonString, str):
            try:
                self.payload = json.loads(jsonString)
            except Exception as exc:
                raise ValueError(f"CinterAIManifest could not parse inline generative_models_json: {exc}") from exc
        elif isinstance(jsonString, dict):
            self.payload = jsonString
        else:
            raise ValueError("CinterAIManifest requires a JSON string or dict payload.")

        self.models = []
        self.defaults = dict(self.payload.get("defaults") or {})

        buckets = self.payload.get("buckets")
        if isinstance(buckets, list):
            for bucket in buckets:
                if not isinstance(bucket, dict):
                    continue
                bucket_name = _as_str(bucket.get("name") or bucket.get("key"))
                bucket_kind = _as_str(bucket.get("kind"))
                for item in bucket.get("models") or []:
                    if isinstance(item, dict):
                        self.models.append(CinterAIModel.from_dict(item, bucket_name, bucket_kind))

        # Backward-compatible flat array support.
        if not self.models and isinstance(self.payload.get("models"), list):
            for item in self.payload.get("models") or []:
                if isinstance(item, dict):
                    self.models.append(CinterAIModel.from_dict(item))

        print_log(f"CinterAIManifest: loaded {len(self.models)} models from {self.path}")
        return True

    # Backward-compatible lookup entry point for older call sites that pass id/name/kind.
    def find_model(self, model_id: str = "", model_name: str = "", selection_kind: str = "") -> CinterAIModel | None:
        """Backward-compatible lookup used by older CinterSpeak/CinterDraw code."""
        if model_id:
            found = self.by_id(model_id, selection_kind)
            if found:
                return found
        if model_name:
            return self.by_id(model_name, selection_kind)
        return None

    # Alias for explicit id lookup.
    def get_model(self, model_id: str = "", selection_kind: str = "") -> CinterAIModel | None:
        return self.by_id(model_id, selection_kind)

    # Find by id first, then by display name, optionally constrained to a selection kind.
    def by_id(self, model_id: str, selection_kind: str = "") -> CinterAIModel | None:
        model_id = _as_str(model_id)
        selection_kind = _as_str(selection_kind)
        if not model_id:
            return None
        for model in self.models:
            if model.id == model_id and (not selection_kind or model.selection_kind == selection_kind):
                return model
        for model in self.models:
            if model.name == model_id and (not selection_kind or model.selection_kind == selection_kind):
                return model
        return None

    # Return all manifest models of a particular selection kind, such as sd_model, llm, or style_lora.
    def by_kind(self, selection_kind: str) -> list[CinterAIModel]:
        selection_kind = _as_str(selection_kind)
        return [m for m in self.models if m.selection_kind == selection_kind]

    # Resolve the manifest-declared default for a kind, falling back to the first available model.
    def default_for_kind(self, selection_kind: str) -> CinterAIModel | None:
        key_map = {
            "sd_model": "sd_model_id",
            "llm": "llm_model_id",
            "style_lora": "style_lora_id",
        }
        default_id = self.defaults.get(key_map.get(selection_kind, ""), "")
        if default_id:
            found = self.by_id(default_id, selection_kind)
            if found:
                return found
        items = self.by_kind(selection_kind)
        return items[0] if items else None


_manifest_cache: dict[str, CinterAIManifest] = {}


# Compatibility accessor. Runtime code should not call this unless it has first
# populated the cache with an inline template manifest. There is intentionally no
# loose-file fallback here.
def get_manifest(force_reload: bool = False, template_name: str = "", jsonString: str = "") -> CinterAIManifest:
    global _manifest_cache
    key = _as_str(template_name) or "__default__"
    if jsonString:
        _manifest_cache[key] = CinterAIManifest(jsonString=jsonString, template_name=template_name)
        return _manifest_cache[key]
    if force_reload or key not in _manifest_cache:
        raise ValueError("CinterAIManifest.get_manifest requires inline generative_models_json; loose backend manifest loading is disabled.")
    return _manifest_cache[key]


def get_manifest_for_template(template_name: str = "", force_reload: bool = False, jsonString: str = "") -> CinterAIManifest:
    return get_manifest(force_reload=force_reload, template_name=template_name, jsonString=jsonString)


# Public convenience wrapper retained for imports; callers must provide jsonString.
def load_default_manifest(template_name: str = "", jsonString: str = "") -> CinterAIManifest:
    return get_manifest(force_reload=True, template_name=template_name, jsonString=jsonString)


# Normalize path fields in-place after load so callers receive concrete local paths.
def _normalize_loaded_model_paths(model: CinterAIModel, manifest_path: str) -> CinterAIModel:
    try:
        if model.model_runtime == "gguf":
            resolved = _resolve_runtime_path(model.model_file_path or model.model_path, manifest_path, (".gguf",))
            resolved = _prefer_sanitized_gguf(resolved)
            model.model_file_path = resolved
            model.model_path = resolved
        elif model.model_runtime == "workflow":
            resolved = _resolve_runtime_path(model.model_file_path or model.lora_path or model.model_path, manifest_path, (".json",))
            model.model_file_path = resolved
            model.lora_path = resolved
        elif model.model_runtime == "lora":
            resolved = _resolve_runtime_path(model.lora_path or model.model_file_path or model.model_path, manifest_path, (".safetensors", ".ckpt"))
            model.lora_path = resolved
            model.model_file_path = resolved
        elif model.model_runtime == "onnx":
            resolved = _resolve_runtime_path(model.onnx_dir or model.model_path, manifest_path, (".onnx",))
            model.onnx_dir = resolved
        else:
            resolved = _resolve_runtime_path(model.model_file_path or model.model_path, manifest_path, (".safetensors", ".ckpt", ".bin", ".onnx", ".gguf"))
            if resolved:
                model.model_file_path = resolved
    except Exception:
        pass
    return model


# Legacy name retained for imports; path lookup is not performed here.
def _lookup_output_file_from_dlc_manifest(model_id: str) -> str:
    return ""
