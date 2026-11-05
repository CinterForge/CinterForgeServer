"""Workflow coordinator and shared derived-image assets for CinterForge.

The runtime should stay generic: detect that a request is a workflow and hand it
here.  This module derives reusable assets once, then dispatches to workflow
modules such as panorama, shadowbox, and HEIC/depth export.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageOps, ImageFilter

from cinter.io.CinterFileIO import (
    cinterforgeDLCAssetPath,
    cinterforgeProgressImagesPath,
)
from cinter.io.CinterLog import print_log


DEPTH_MODEL_CONFIGS: dict[str, dict[str, Any]] = {
    "vits": {"encoder": "vits", "features": 64, "out_channels": [48, 96, 192, 384]},
    "vitb": {"encoder": "vitb", "features": 128, "out_channels": [96, 192, 384, 768]},
    "vitl": {"encoder": "vitl", "features": 256, "out_channels": [256, 512, 1024, 1024]},
}
# Required Depth Anything V2 assets in the Imaging DLC.
# The Python code repo and the .pth checkpoint are separate required DLC assets.
# Both paths are resolved through CinterFileIO only; there is no manifest lookup
# and no filesystem search.
DEPTH_ANYTHING_ENCODER = "vitb"
DEPTH_ANYTHING_CODE_DLC_PATH = "Imaging/depth-anything-python"
DEPTH_ANYTHING_CHECKPOINT_DLC_PATH = "Imaging/depth-anything-b/depth_anything_v2_vitb.pth"

# Required SDXL depth ControlNet checkpoint for panorama-owned depth guidance.
# This remains a separate pano workflow asset; it is not used by runtime routing.
SDXL_DEPTH_CONTROLNET_DLC_PATH = "SDXL Base/depth-m/diffusion_pytorch_model.safetensors"


@dataclass
class DerivedAssets:
    root_dir: str
    source_image_path: str
    source_original: str
    source_rgb: str
    foreground_rgba: str = ""
    foreground_mask: str = ""
    background_rgb: str = ""
    depth_float32_tiff: str = ""
    depth_float32_npy: str = ""
    depth_uint16_png: str = ""
    depth_preview_jpg: str = ""
    depth_min: float = 0.0
    depth_max: float = 0.0
    depth_near_is_high: bool = True
    rembg_available: bool = False
    depth_available: bool = False
    depth_encoder: str = ""
    depth_checkpoint: str = ""
    manifest_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def progress_dir() -> str:
    path = cinterforgeProgressImagesPath()
    os.makedirs(path, exist_ok=True)
    return path


def workflow_assets_dir(name: str = "workflow_assets") -> str:
    path = os.path.join(progress_dir(), name)
    os.makedirs(path, exist_ok=True)
    return path


def _safe_save_rgb(image: Image.Image, path: str, quality: int = 95) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    image.convert("RGB").save(path, quality=quality)
    return path


def _safe_save_rgba(image: Image.Image, path: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    image.convert("RGBA").save(path)
    return path


def _normalize01(arr: np.ndarray) -> np.ndarray:
    a = np.asarray(arr, dtype=np.float32)
    finite = np.isfinite(a)
    if not finite.any():
        return np.zeros_like(a, dtype=np.float32)
    lo = float(np.nanmin(a[finite]))
    hi = float(np.nanmax(a[finite]))
    if hi <= lo:
        return np.zeros_like(a, dtype=np.float32)
    return np.clip((a - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)


def save_depth_bundle(depth: np.ndarray, base_path_no_ext: str, preview_name: str | None = None) -> dict[str, str]:
    """Save depth as inspectable float/uint/preview files.

    Depth Anything returns relative depth/disparity.  We preserve the float values
    in TIFF/NPY and also write normalized uint16/preview images for tools like PS.
    """
    depth32 = np.asarray(depth, dtype=np.float32)
    norm = _normalize01(depth32)
    uint16 = (norm * 65535.0 + 0.5).astype(np.uint16)
    uint8 = (norm * 255.0 + 0.5).astype(np.uint8)

    tiff_path = base_path_no_ext + "_float32.tiff"
    npy_path = base_path_no_ext + "_float32.npy"
    png_path = base_path_no_ext + "_uint16.png"
    preview_path = base_path_no_ext + "_preview.jpg" if preview_name is None else os.path.join(os.path.dirname(base_path_no_ext), preview_name)

    os.makedirs(os.path.dirname(tiff_path), exist_ok=True)
    Image.fromarray(depth32, mode="F").save(tiff_path)
    np.save(npy_path, depth32)
    Image.fromarray(uint16, mode="I;16").save(png_path)
    Image.fromarray(uint8, mode="L").save(preview_path, quality=95)
    return {
        "float32_tiff": tiff_path,
        "float32_npy": npy_path,
        "uint16_png": png_path,
        "preview_jpg": preview_path,
    }


def load_depth_array(path: str) -> np.ndarray | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        if path.lower().endswith(".npy"):
            return np.load(path).astype(np.float32)
        return np.asarray(Image.open(path), dtype=np.float32)
    except Exception as exc:
        print_log(f"[workflow] failed to load depth array {path}: {exc}")
        return None


def save_manifest(path: str, data: dict[str, Any]) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return path


def _workflow_raw(request: Any | None) -> dict[str, Any]:
    if request is None:
        return {}
    extra = getattr(request, "extra", None) or {}
    raw = extra.get("workflow_raw") or {}
    return raw if isinstance(raw, dict) else {}


def _resolve_required_dlc_asset(relative_path: str, *, label: str) -> str:
    """Resolve one required DLC-relative asset through CinterFileIO only."""
    resolved = cinterforgeDLCAssetPath(relative_path)
    print_log(f"[workflow] {label} DLC path: relative={relative_path} resolved={resolved}")
    return resolved


def _resolve_depth_anything_checkpoint() -> tuple[str, str] | None:
    """Resolve the required single-file Depth Anything V2 .pth checkpoint."""
    encoder = DEPTH_ANYTHING_ENCODER
    checkpoint = _resolve_required_dlc_asset(
        DEPTH_ANYTHING_CHECKPOINT_DLC_PATH,
        label="Depth Anything V2 checkpoint",
    )

    if encoder not in DEPTH_MODEL_CONFIGS:
        print_log(f"[workflow] Depth Anything unsupported encoder configured: encoder={encoder}")
        return None

    if not os.path.isfile(checkpoint):
        print_log(
            "[workflow] Depth Anything required checkpoint missing; "
            f"dlc_relative={DEPTH_ANYTHING_CHECKPOINT_DLC_PATH} "
            f"resolved={checkpoint} "
            "resolver=cinterforgeDLCAssetPath no_manifest_lookup=true no_filesystem_search=true"
        )
        return None

    return encoder, checkpoint


def _resolve_depth_anything_code_root() -> str | None:
    """Resolve the required Depth Anything V2 Python code DLC repo."""
    code_root = _resolve_required_dlc_asset(
        DEPTH_ANYTHING_CODE_DLC_PATH,
        label="Depth Anything V2 code",
    )
    expected = os.path.join(code_root, "depth_anything_v2", "dpt.py")
    print_log(
        "[workflow] Depth Anything V2 code expected file: "
        f"dlc_relative={DEPTH_ANYTHING_CODE_DLC_PATH} "
        f"resolved={code_root} expected_python_file={expected}"
    )
    if not os.path.isfile(expected):
        print_log(
            "[workflow] Depth Anything V2 required Python code missing; "
            f"code_dlc_relative={DEPTH_ANYTHING_CODE_DLC_PATH} "
            f"resolved={code_root} expected_python_file={expected} "
            "resolver=cinterforgeDLCAssetPath no_manifest_lookup=true no_filesystem_search=true"
        )
        return None
    return code_root


def resolve_sdxl_depth_controlnet_path() -> str:
    """Resolve the required SDXL depth ControlNet file for pano-owned guidance."""
    path = _resolve_required_dlc_asset(
        SDXL_DEPTH_CONTROLNET_DLC_PATH,
        label="SDXL depth ControlNet",
    )
    if not os.path.isfile(path):
        print_log(
            "[workflow] SDXL depth ControlNet required file missing; "
            f"dlc_relative={SDXL_DEPTH_CONTROLNET_DLC_PATH} resolved={path}"
        )
    return path


def _torch_device() -> str:
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
    except Exception:
        pass
    return "cpu"


_DEPTH_MODEL_CACHE: dict[tuple[str, str], Any] = {}


def infer_depth_anything(image: Image.Image, request: Any | None = None) -> tuple[np.ndarray | None, dict[str, str]]:
    """Run Depth Anything V2 using the required single-file .pth DLC checkpoint."""
    found = _resolve_depth_anything_checkpoint()
    if not found:
        print_log(
            "[workflow] Depth Anything V2 unavailable after required DLC checkpoint validation; "
            f"checkpoint_dlc_relative={DEPTH_ANYTHING_CHECKPOINT_DLC_PATH}"
        )
        return None, {}

    encoder, checkpoint = found
    code_root = _resolve_depth_anything_code_root()
    if not code_root:
        print_log(
            "[workflow] Depth Anything V2 unavailable after required DLC code validation; "
            f"code_dlc_relative={DEPTH_ANYTHING_CODE_DLC_PATH} "
            f"checkpoint={checkpoint}"
        )
        return None, {}

    try:
        import torch
        if code_root not in sys.path:
            sys.path.insert(0, code_root)
        from depth_anything_v2.dpt import DepthAnythingV2

        device = _torch_device()
        cache_key = (encoder, checkpoint)
        model = _DEPTH_MODEL_CACHE.get(cache_key)
        if model is None:
            print_log(
                f"[workflow] loading Depth Anything V2 {encoder}: "
                f"checkpoint={checkpoint} device={device}"
            )
            model = DepthAnythingV2(**DEPTH_MODEL_CONFIGS[encoder])
            model.load_state_dict(torch.load(checkpoint, map_location="cpu"))
            model = model.to(device).eval()
            _DEPTH_MODEL_CACHE[cache_key] = model

        rgb = ImageOps.exif_transpose(image).convert("RGB")
        arr_rgb = np.asarray(rgb, dtype=np.uint8)
        # Depth Anything V2 sample uses cv2.imread(), which supplies BGR.
        arr_bgr = arr_rgb[:, :, ::-1]
        with torch.no_grad():
            depth = model.infer_image(arr_bgr)
        return np.asarray(depth, dtype=np.float32), {
            "encoder": encoder,
            "checkpoint": checkpoint,
            "code_root": code_root,
            "device": device,
        }
    except ImportError as exc:
        print_log(
            "[workflow] Depth Anything Python module import failed; "
            "expected import='depth_anything_v2.dpt.DepthAnythingV2' "
            f"code_root={code_root} checkpoint={checkpoint} error={exc}"
        )
        return None, {}
    except Exception as exc:
        print_log(
            "[workflow] Depth Anything load/infer failed; "
            f"checkpoint={checkpoint} encoder={encoder} error={exc}"
        )
        return None, {}


def derive_rembg_assets(image: Image.Image, out_dir: str) -> dict[str, Any]:
    result: dict[str, Any] = {"available": False, "foreground_rgba": "", "foreground_mask": "", "background_rgb": ""}
    try:
        from rembg import remove
        rgba = ImageOps.exif_transpose(image).convert("RGBA")
        fg = remove(rgba).convert("RGBA")
        alpha = fg.getchannel("A")
        src_rgb = rgba.convert("RGB")
        # Background for downstream generation: remove the foreground subject by
        # filling masked pixels with a blurred version of the same image.
        # This is deterministic image processing; model paths are still metadata-driven.
        bg = src_rgb.filter(ImageFilter.GaussianBlur(radius=max(8, min(src_rgb.size) // 24)))
        bg.paste(src_rgb, (0, 0), ImageOps.invert(alpha))
        result["foreground_rgba"] = _safe_save_rgba(fg, os.path.join(out_dir, "rembg_foreground_rgba.png"))
        result["foreground_mask"] = os.path.join(out_dir, "rembg_foreground_mask.png")
        alpha.save(result["foreground_mask"])
        result["background_rgb"] = _safe_save_rgb(bg, os.path.join(out_dir, "rembg_background_rgb.png"))
        result["available"] = True
    except Exception as exc:
        print_log(f"[workflow] rembg unavailable/failed; mask assets skipped: {exc}")
    return result


def derive_source_assets(
    request: Any | None = None,
    source_image: Image.Image | None = None,
    source_image_path: str = "",
    asset_dir: str | None = None,
    run_rembg: bool = True,
    run_depth: bool = True,
) -> DerivedAssets:
    """Create shared reusable assets from one source image."""
    out_dir = asset_dir or workflow_assets_dir("derived_assets")
    os.makedirs(out_dir, exist_ok=True)

    if source_image is None:
        src_path = source_image_path or str(getattr(request, "source_image_path", "") or "")
        if not src_path or not os.path.isfile(src_path):
            raise ValueError("derive_source_assets requires a source image or valid source_image_path")
        source_image = Image.open(src_path)
        source_image_path = src_path

    src = ImageOps.exif_transpose(source_image).convert("RGB")
    source_original = _safe_save_rgb(src, os.path.join(out_dir, "source_original.jpg"), quality=97)
    source_rgb = _safe_save_rgb(src, os.path.join(out_dir, "source_rgb.jpg"), quality=97)

    assets = DerivedAssets(
        root_dir=out_dir,
        source_image_path=source_image_path or source_original,
        source_original=source_original,
        source_rgb=source_rgb,
    )

    if run_rembg:
        rembg_assets = derive_rembg_assets(src, out_dir)
        assets.rembg_available = bool(rembg_assets.get("available"))
        assets.foreground_rgba = str(rembg_assets.get("foreground_rgba") or "")
        assets.foreground_mask = str(rembg_assets.get("foreground_mask") or "")
        assets.background_rgb = str(rembg_assets.get("background_rgb") or "")

    if run_depth:
        depth, info = infer_depth_anything(src, request)
        if depth is not None:
            saved = save_depth_bundle(depth, os.path.join(out_dir, "depth_raw"), preview_name="depth_preview.jpg")
            assets.depth_available = True
            assets.depth_encoder = info.get("encoder", "")
            assets.depth_checkpoint = info.get("checkpoint", "")
            assets.depth_float32_tiff = saved["float32_tiff"]
            assets.depth_float32_npy = saved["float32_npy"]
            assets.depth_uint16_png = saved["uint16_png"]
            assets.depth_preview_jpg = saved["preview_jpg"]
            finite = np.isfinite(depth)
            if finite.any():
                assets.depth_min = float(np.nanmin(depth[finite]))
                assets.depth_max = float(np.nanmax(depth[finite]))

    assets.manifest_path = os.path.join(out_dir, "derived_assets_manifest.json")
    save_manifest(assets.manifest_path, assets.to_dict())
    print_log(f"[workflow] derived assets manifest saved: {assets.manifest_path}")
    return assets


def request_workflow_name(request: Any) -> str:
    raw = ((getattr(request, "extra", None) or {}).get("workflow_raw") or {})
    for key in ("workflow", "workflow_name", "model_workflow"):
        value = str(raw.get(key) or getattr(request, key, "") or "").strip()
        if value:
            return value
    lora_path = str(getattr(request, "model_lora_path", "") or getattr(request, "workflow_path", "") or "").lower()
    lora_id = str(getattr(request, "model_lora_model_id", "") or getattr(request, "workflow_model_id", "") or "")
    if "cubemap-panorama" in lora_path or lora_id == "cinterforge-cubemap-panorama":
        return "cubemap-panorama"
    return ""


def run_workflow(request: Any, image_runtime_factory: Callable[[], Any], image_request_cls: type) -> Image.Image | dict[str, Any]:
    """Dispatch a workflow request.  Keep this small and explicit."""
    name = request_workflow_name(request)
    print_log(f"[workflow] coordinator dispatch: {name or '(none)'}")
    if name == "cubemap-panorama":
        from cinter.ai.CinterPanoramaWorkflow import run_panorama_workflow
        return run_panorama_workflow(request, image_runtime_factory, image_request_cls)
    if name in ("shadowbox", "ar-shadowbox"):
        from cinter.ai.CinterShadowBoxWorkflow import run_shadowbox_workflow
        return run_shadowbox_workflow(request, image_runtime_factory, image_request_cls)
    if name in ("heic-depth", "heic", "apple-depth-heic"):
        from cinter.ai.CinterHEICWorkflow import run_heic_workflow
        return run_heic_workflow(request, image_runtime_factory, image_request_cls)
    raise ValueError(f"Unknown workflow: {name}")
