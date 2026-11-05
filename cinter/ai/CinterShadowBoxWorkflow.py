"""Shadow-box asset workflow for CinterForge.

This workflow creates an AR-friendly bundle of source, foreground, background,
mask, depth, and quantized depth layers.  It does not render AR; RealityKit,
Babylon, or another client can consume the manifest and assets.
"""

from __future__ import annotations

import json
import os
import shutil
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageOps

from cinter.io.CinterFileIO import cinterforgeProgressImagesPath
from cinter.io.CinterLog import print_log
from cinter.ai.CinterWorkflowCoordinator import (
    DerivedAssets,
    derive_source_assets,
    load_depth_array,
    save_manifest,
)


DEFAULT_LAYER_COUNT = 6


def _shadowbox_dir() -> str:
    path = os.path.join(cinterforgeProgressImagesPath(), "shadowbox")
    os.makedirs(path, exist_ok=True)
    return path


def _source_image_from_request(request: Any) -> Image.Image:
    path = str(getattr(request, "source_image_path", "") or "")
    if path and os.path.isfile(path):
        return ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    raise ValueError("Shadowbox workflow requires a source image")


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


def _write_depth_layers(source: Image.Image, depth: np.ndarray, out_dir: str, layer_count: int) -> list[dict[str, Any]]:
    layers_dir = os.path.join(out_dir, "layers")
    os.makedirs(layers_dir, exist_ok=True)
    rgb = source.convert("RGBA")
    depth01 = _normalize01(depth)
    layers: list[dict[str, Any]] = []
    for i in range(layer_count):
        lo = i / float(layer_count)
        hi = (i + 1) / float(layer_count)
        mask = ((depth01 >= lo) & (depth01 < hi)).astype(np.uint8) * 255
        if i == layer_count - 1:
            mask = ((depth01 >= lo) & (depth01 <= hi)).astype(np.uint8) * 255
        mask_img = Image.fromarray(mask, mode="L")
        layer = Image.new("RGBA", rgb.size, (0, 0, 0, 0))
        layer.paste(rgb, (0, 0), mask_img)
        layer_path = os.path.join(layers_dir, f"shadowbox_depth_layer_{i:02d}.png")
        mask_path = os.path.join(layers_dir, f"shadowbox_depth_layer_{i:02d}_mask.png")
        layer.save(layer_path)
        mask_img.save(mask_path)
        layers.append({
            "index": i,
            "near_depth_min": lo,
            "near_depth_max": hi,
            "image": layer_path,
            "mask": mask_path,
            "suggested_z_offset": float(i) / max(1.0, float(layer_count - 1)),
        })
    return layers


def _copy_asset(src: str, dst: str) -> str:
    if not src or not os.path.isfile(src):
        return ""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    return dst



def _shadowbox_asset_record(path: str, out_dir: str, role: str) -> dict[str, Any]:
    try:
        size = os.path.getsize(path) if path and os.path.isfile(path) else 0
    except Exception:
        size = 0
    rel = path
    try:
        rel = os.path.relpath(os.path.abspath(path), os.path.abspath(out_dir)).replace(os.sep, "/")
    except Exception:
        rel = str(path).replace(os.sep, "/")
    return {
        "path": rel,
        "absolutePath": path,
        "name": os.path.basename(path),
        "role": role,
        "sizeBytes": int(size),
    }


def _collect_shadowbox_asset_list(manifest: dict[str, Any], out_dir: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(path: str, role: str) -> None:
        if not path or not os.path.isfile(path):
            return
        real = os.path.realpath(path)
        if real in seen:
            return
        seen.add(real)
        records.append(_shadowbox_asset_record(real, out_dir, role))

    for key in (
        "source_image",
        "background_rgb",
        "foreground_rgba",
        "foreground_mask",
        "depth_uint16_png",
        "depth_preview_jpg",
    ):
        add(str(manifest.get(key, "") or ""), key)
    for layer in manifest.get("layers", []) if isinstance(manifest.get("layers"), list) else []:
        if not isinstance(layer, dict):
            continue
        add(str(layer.get("image", "") or ""), "shadowbox_depth_layer")
        add(str(layer.get("mask", "") or ""), "shadowbox_depth_layer_mask")
    return records

def build_shadowbox_bundle(assets: DerivedAssets, layer_count: int = DEFAULT_LAYER_COUNT) -> dict[str, Any]:
    out_dir = _shadowbox_dir()
    source = Image.open(assets.source_rgb).convert("RGB")

    source_path = _copy_asset(assets.source_original, os.path.join(out_dir, "shadowbox_source_original.jpg")) or os.path.join(out_dir, "shadowbox_source_original.jpg")
    if not os.path.isfile(source_path):
        source.save(source_path, quality=97)

    background_path = _copy_asset(assets.background_rgb, os.path.join(out_dir, "shadowbox_background.png"))
    if not background_path:
        background_path = os.path.join(out_dir, "shadowbox_background.png")
        source.save(background_path)

    foreground_path = _copy_asset(assets.foreground_rgba, os.path.join(out_dir, "shadowbox_foreground_rgba.png"))
    mask_path = _copy_asset(assets.foreground_mask, os.path.join(out_dir, "shadowbox_foreground_mask.png"))

    depth_float32_tiff = _copy_asset(assets.depth_float32_tiff, os.path.join(out_dir, "shadowbox_depth_float32.tiff"))
    # Do not copy the raw .npy into the shadowbox bundle.  TIFF/PNG/JPG are the
    # inspectable and app-facing formats; the source derived-assets folder may
    # still contain .npy for internal/debug use.
    depth_uint16_png = _copy_asset(assets.depth_uint16_png, os.path.join(out_dir, "shadowbox_depth_uint16.png"))
    depth_preview_jpg = _copy_asset(assets.depth_preview_jpg, os.path.join(out_dir, "shadowbox_depth_preview.jpg"))

    depth = load_depth_array(depth_float32_tiff or assets.depth_float32_tiff)
    if depth is None:
        depth = load_depth_array(assets.depth_float32_npy)
    layers: list[dict[str, Any]] = []
    if depth is not None:
        if depth.shape[:2] != (source.height, source.width):
            depth_img = Image.fromarray(depth.astype(np.float32), mode="F").resize(source.size, Image.BICUBIC)
            depth = np.asarray(depth_img, dtype=np.float32)
        layers = _write_depth_layers(source, depth, out_dir, layer_count)

    manifest = {
        "workflow": "shadowbox",
        "source_image": source_path,
        "background_rgb": background_path,
        "foreground_rgba": foreground_path,
        "foreground_mask": mask_path,
        "depth_float32_tiff": depth_float32_tiff,
        "depth_uint16_png": depth_uint16_png,
        "depth_preview_jpg": depth_preview_jpg,
        "depth_convention": "relative_depth_or_disparity; higher values are treated as nearer unless client overrides",
        "layer_count": layer_count,
        "layers": layers,
        "intended_use": ["realitykit", "babylon", "ar-shadowbox"],
    }
    asset_list = _collect_shadowbox_asset_list(manifest, out_dir)
    manifest["asset_list"] = asset_list
    manifest["shadowbox_assets"] = asset_list
    manifest["asset_list_role"] = "all generated shadowbox assets that should be included when the card is saved"

    asset_list_path = os.path.join(out_dir, "shadowbox_asset_list.json")
    try:
        with open(asset_list_path, "w", encoding="utf-8") as f:
            json.dump({"assets": asset_list}, f, indent=4, sort_keys=True)
            f.write("\n")
        manifest["asset_list_json"] = asset_list_path
        print_log(f"[shadowbox] asset list saved: {asset_list_path}")
    except Exception as exc:
        print_log(f"[shadowbox] asset list save failed: {exc}")

    manifest_path = os.path.join(out_dir, "shadowbox_manifest.json")
    save_manifest(manifest_path, manifest)
    manifest["manifest_path"] = manifest_path
    print_log(f"[shadowbox] manifest saved: {manifest_path}")
    return manifest


def run_shadowbox_workflow(request: Any, image_runtime_factory: Callable[[], Any] | None = None, image_request_cls: type | None = None) -> dict[str, Any]:
    source = _source_image_from_request(request)
    assets = derive_source_assets(request=request, source_image=source, source_image_path=str(getattr(request, "source_image_path", "") or ""))
    return build_shadowbox_bundle(assets)
