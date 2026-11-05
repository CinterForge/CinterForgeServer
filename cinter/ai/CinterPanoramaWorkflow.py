"""Cubemap/equirectangular panorama workflow for CinterForge.

The panorama workflow owns all panorama-specific behavior:

1. Build a canonical cube front face from the source/front image.
2. Build non-front cube-face init seeds from low-frequency color/lighting only.
3. Use the normal SDXL base image runtime in img2img mode to invent left/right/back/top/bottom faces.
4. Pack the six faces into a 4 x 3 cube-cross atlas.
5. Project the cube cross to an equirectangular panorama by destination-to-source sampling.
6. Run one final SDXL base img2img paint pass on the equirectangular seed.

CinterAIRuntime should only route workflow requests here; it should not contain the
panorama algorithm.
"""

from __future__ import annotations

import json
import math
import os
import shutil
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageOps, ImageFilter, ImageEnhance, ImageDraw

from cinter.io.CinterFileIO import cinterforgeProgressImagesPath, resource_path, cinterforgeDLCAssetPath
from cinter.io.CinterLog import print_log
from cinter.ai.CinterWorkflowCoordinator import (
    DerivedAssets,
    derive_source_assets,
    infer_depth_anything,
    load_depth_array,
    save_depth_bundle,
    save_manifest,
)

# =============================================================================
# Panorama workflow configuration
# =============================================================================
# One JSON-serializable object holds the panorama constants. Keep all tuning
# values here so the workflow can be inspected/exported as data without chasing
# individual module globals.
PANO_WORKFLOW_CONFIG = {
    "crossCols": 4,
    "crossRows": 3,
    "faceLeft": [
        0,
        1
    ],
    "faceFront": [
        1,
        1
    ],
    "faceRight": [
        2,
        1
    ],
    "faceBack": [
        3,
        1
    ],
    "faceUp": [
        1,
        0
    ],
    "faceDown": [
        1,
        2
    ],
    "defaultFaceSize": 512,
    "faceCells": {
        "left": [
            0,
            1
        ],
        "front": [
            1,
            1
        ],
        "right": [
            2,
            1
        ],
        "back": [
            3,
            1
        ],
        "top": [
            1,
            0
        ],
        "bottom": [
            1,
            2
        ]
    },
    "nonFrontFaceSteps": 16,
    "nonFrontFaceStrength": 0.72,
    "lowFrequencyGrid": 16,
    "lowFrequencyBlurRadius": 8,
    "finalPaintStrength": 0.58,
    "finalMinSteps": 18,
    "panoSpaceFinalStrength": 0.6,
    "panoFinalDepthControlNetModelId": "diffusers/controlnet-depth-sdxl-1.0-mid",
    "panoFinalDepthControlNetName": "SDXL Depth ControlNet Mid",
    "panoFinalDepthControlNetLocalPath": "SDXL Base/SDXL Base/depth-m/diffusion_pytorch_model.safetensors",
    "panoFinalDepthControlNetFormat": "single_file_safetensors",
    "panoFinalDepthControlNetStrength": 0.8,
    "panoFaceSdStrength": 0.62,
    "panoReprojectRefineStrength": 0.46,
    "panoReprojectRefineSteps": 16,
    "panoCreativeFaceFovDegrees": 90.0,
    "panoCreativeFaceVerticalFovDegrees": 108.0,
    "panoSpaceProxyCount": 42,
    "panoProxyNearEvery": 3,
    "panoProxyMidEvery": 2,
    "panoProxyNearSizeRange": [
        0.3,
        0.4
    ],
    "panoProxyNearYRange": [
        0.75,
        0.9
    ],
    "panoProxyNearOpacityRange": [
        0.72,
        0.92
    ],
    "panoProxyMidSizeRange": [
        0.09,
        0.15
    ],
    "panoProxyMidYRange": [
        0.58,
        0.74
    ],
    "panoProxyMidOpacityRange": [
        0.58,
        0.82
    ],
    "panoProxyFarSizeRange": [
        0.032,
        0.062
    ],
    "panoProxyFarYRange": [
        0.34,
        0.56
    ],
    "panoProxyFarOpacityRange": [
        0.46,
        0.7
    ],
    "panoProxyMaxHeightFrac": 0.24,
    "panoProxyBaseOverlapRange": [
        0.18,
        0.46
    ],
    "panoProxySeamExclusionFrac": 0.045,
    "octagonYawStepDegrees": 45,
    "octagonViewFovDegrees": 110.0,
    "octagonVerticalFovDegrees": 112.0,
    "octagonViewSteps": 16,
    "octagonViewStrength": 0.74,
    "topBottomCompletionSteps": 14,
    "topBottomCompletionStrength": 0.76,
    "panoCapFraction": 0.28,
    "terrainHeightfieldSize": 256,
    "terrainFaceSize": 384,
    "terrainCameraHeightMeters": 3,
    "terrainMetersPerPixel": 0.5,
    "terrainMaxRayMeters": 110.0,
    "terrainForegroundHeightFraction": 0.42,
    "terrainHorizonY": 0.48,
    "terrainHorizonFeather": 0.055,
    "terrainFloorStartY": 0.48,
    "terrainWorldMeters": 128.0,
    "panoTypePrompts": {
        "generic": {
            "terrain": "fantasy terrain, varied horizons, paths, cliffs, ruins, towers, bridges and landmarks, atmospheric sky details",
            "finalSuffix": "seamless 360 panorama inspired by the source artwork, use the source artwork color palette and lighting, transform the card motifs into a surrounding world, small distant structures, ruins, towers, bridges and landmarks across the full horizon, dramatic clouds, moons, stars, painterly fantasy landscape, no text",
            "negativeSuffix": "projection seams, square panels, cubemap faces, collage, hard rectangles, exact copied source card, pasted object, text, watermark"
        },
        "plains": {
            "tag": "[pano_plains]",
            "terrain": "open rolling plains, wide fields, stone roads, distant temples, banners, gentle hills, radiant horizon, scattered landmarks"
        },
        "forest": {
            "tag": "[pano_forest]",
            "terrain": "ancient forest terrain, giant roots, mossy paths, canopy layers, woodland ruins, glowing plants, fireflies, tree-covered ridges"
        },
        "water": {
            "tag": "[pano_water]",
            "terrain": "coastal terrain, islands, waterfalls, lagoons, reflective pools, sea cliffs, mist, bridges, shoreline ruins"
        },
        "fire": {
            "tag": "[pano_fire]",
            "terrain": "volcanic terrain, basalt cliffs, molten fissures, ash fields, smoke plumes, obsidian spires, ember-lit ruins"
        },
        "swamp": {
            "tag": "[pano_swamp]",
            "terrain": "marsh terrain, black-water pools, twisted trees, fog, mushrooms, sinking ruins, vines, ghost lights"
        },
        "mountains": {
            "tag": "[pano_mountains]",
            "terrain": "jagged peaks, cliffs, ridges, ravines, caves, bridges, distant citadels, monumental terrain"
        }
    }
}

def _pano_mana_terrain_prompts(config: dict[str, Any] | None = None) -> dict[str, str]:
    """Return tag -> terrain prompt mapping from the generator config."""
    cfg = config or PANO_GENERATOR_CONFIG
    types = cfg.get("panoTypePrompts", {})
    if not isinstance(types, dict):
        return {}

    prompts: dict[str, str] = {}
    for value in types.values():
        if not isinstance(value, dict):
            continue
        tag = value.get("tag")
        terrain = value.get("terrain")
        if isinstance(tag, str) and tag and isinstance(terrain, str) and terrain:
            prompts[tag] = terrain
    return prompts


def _expand_mana_pano_prompt(prompt: str) -> tuple[str, str, list[str]]:
    """Return cleaned prompt, terrain expansion, and detected mana terrain tags.

    Palette still comes from the source artwork.  These tags only steer the kind
    of land/scene being hallucinated; they are not LoRA syntax and should not
    force color terms that fight the card palette.
    """
    raw = str(prompt or "")
    detected: list[str] = []
    cleaned = raw
    for tag, expansion in _pano_mana_terrain_prompts().items():
        if tag.lower() in raw.lower():
            detected.append(tag)
            cleaned = cleaned.replace(tag, "")
    terrain_prompts = _pano_mana_terrain_prompts()
    expansions = [terrain_prompts[tag] for tag in detected]
    if not expansions:
        pano_type_prompts = PANO_GENERATOR_CONFIG.get("panoTypePrompts", {})
        generic_prompt = ""
        if isinstance(pano_type_prompts, dict):
            generic = pano_type_prompts.get("generic", {})
            if isinstance(generic, dict):
                generic_prompt = str(generic.get("terrain", "") or "")
        expansions = [
            generic_prompt
            or "fantasy terrain, varied horizons, paths, cliffs, ruins, towers, bridges and landmarks, atmospheric sky details"
        ]
    terrain_prompt = ", ".join(expansions)
    cleaned = " ".join(cleaned.split())
    return cleaned, terrain_prompt, detected

def _progress_dir() -> str:
    path = cinterforgeProgressImagesPath()
    os.makedirs(path, exist_ok=True)
    return path

def _deep_merge_dict(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return base recursively overlaid by override without mutating either input."""
    merged: dict[str, Any] = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge_dict(merged[key], value)  # type: ignore[arg-type]
        else:
            merged[key] = value
    return merged


def _load_pano_workflow_config_from_dlc() -> dict[str, Any]:
    """Load GeneratePano.json from the DLC folder, next to Workflow.json.

    Missing/invalid JSON is not fatal. The built-in PANO_WORKFLOW_CONFIG remains
    the default generator format and DLC JSON only overrides supplied fields.
    """
    try:
        json_path = cinterforgeDLCAssetPath("GeneratePano.json")
    except Exception as exc:
        print_log(f"[panorama] GeneratePano.json DLC path resolve failed; using defaults: {exc}")
        return PANO_WORKFLOW_CONFIG

    try:
        if not os.path.isfile(json_path):
            print_log(f"[panorama] GeneratePano.json not found; using defaults. path={json_path}")
            return PANO_WORKFLOW_CONFIG

        with open(json_path, "r", encoding="utf-8") as f:
            loaded = json.load(f)

        if not isinstance(loaded, dict):
            print_log(f"[panorama] GeneratePano.json ignored; root is not an object. path={json_path}")
            return PANO_WORKFLOW_CONFIG

        merged = _deep_merge_dict(PANO_WORKFLOW_CONFIG, loaded)
        json.dumps(merged)
        print_log(f"[panorama] GeneratePano.json loaded and applied. path={json_path}")
        return merged
    except Exception as exc:
        print_log(f"[panorama] GeneratePano.json load failed; using defaults. path={json_path} error={exc}")
        return PANO_WORKFLOW_CONFIG


PANO_GENERATOR_CONFIG = _load_pano_workflow_config_from_dlc()

def _save_progress_image(image: Image.Image, name: str, quality: int = 95) -> None:
    try:
        path = os.path.join(_progress_dir(), name)
        image.convert("RGB").save(path, quality=quality)
        print_log(f"Panorama workflow image saved: {path}")
    except Exception as exc:
        print_log(f"Panorama workflow image save failed for {name}: {exc}")

def save_workflow_step(image: Image.Image, step: int) -> None:
    """Write one frontend progress frame.

    Forge/AICTRL polls /aistep?0000, /aistep?0002, ... and then current_image.
    Some older server routes also looked for step_0000.jpg, so write both names.
    """
    try:
        step_i = max(0, int(step))
        img = image.convert("RGB")
        progress_dir = _progress_dir()
        names = [f"{step_i:04d}.jpg", f"step_{step_i:04d}.jpg"]
        for name in names:
            path = os.path.join(progress_dir, name)
            img.save(path, quality=85)
        print_log(f"Progress image saved for frontend step {step_i:04d}: {names[0]}")
    except Exception as exc:
        print_log(f"Panorama workflow progress save failed at {step}: {exc}")

def save_current_image_for_frontend(image: Image.Image) -> None:
    """Do not publish current_image from inside the panorama workflow.

    current_image.jpg is the frontend completion/save-ready sentinel.  The
    workflow only produces the repaired 2K pano and sidecar/depth/shadowbox
    assets.  CinterDraw owns the final publish step and writes current_image.jpg
    only after the required high-resolution 8K pano has been produced.
    """
    print_log("[panorama] current_image publish suppressed; CinterDraw will publish the final high-res image")
    return

class _FrontendStepProgress:
    """Backend implementation of the existing frontend step-image contract.

    The frontend polls even-numbered names: 0000, 0002, 0004... up to gTotalSteps,
    then it polls current_image.  We reserve the first half for deterministic
    workflow milestones and the second half for SD denoise previews.
    """
    def __init__(self, total_steps: int):
        total = max(2, int(total_steps or 20))
        self.total_steps = total
        self.steps = list(range(0, total, 2))
        if not self.steps:
            self.steps = [0]
        self.pre_count = max(1, len(self.steps) // 2)
        self.pre_index = 0
        self.sd_start_index = self.pre_count
        self.sd_last_index = self.sd_start_index - 1
        self.sd_total = max(1, total)
        self.written: set[int] = set()

    def emit_pre(self, image: Image.Image, label: str = "") -> None:
        if not self.steps:
            return
        idx = min(self.pre_index, self.pre_count - 1)
        step = self.steps[idx]
        save_workflow_step(image, step)
        self.written.add(step)
        self.pre_index = min(self.pre_index + 1, self.pre_count)
        if label:
            print_log(f"[panorama] frontend progress pre step={step:04d} label={label}")

    def fill_pre(self, image: Image.Image) -> None:
        while self.pre_index < self.pre_count:
            self.emit_pre(image, "pre_fill")

    def set_sd_total(self, total: int) -> None:
        self.sd_total = max(1, int(total or 1))
        self.sd_last_index = self.sd_start_index - 1

    def emit_sd(self, image: Image.Image, sd_step: int) -> None:
        if self.sd_start_index >= len(self.steps):
            return
        try:
            s = max(0, int(sd_step))
        except Exception:
            s = 0
        span = max(1, len(self.steps) - self.sd_start_index)
        idx = self.sd_start_index + min(span - 1, int((s / max(1, self.sd_total - 1)) * span))
        if idx <= self.sd_last_index:
            return
        self.sd_last_index = idx
        step = self.steps[idx]
        save_workflow_step(image, step)
        self.written.add(step)
        print_log(f"[panorama] frontend progress sd step={step:04d} sd_step={s}/{self.sd_total}")

    def fill_remaining(self, image: Image.Image) -> None:
        for step in self.steps:
            if step not in self.written:
                save_workflow_step(image, step)
                self.written.add(step)

_FRONTEND_PROGRESS: _FrontendStepProgress | None = None

def _frontend_progress_emit_sd(image: Image.Image, sd_step: int) -> None:
    try:
        if _FRONTEND_PROGRESS is not None:
            _FRONTEND_PROGRESS.emit_sd(image, sd_step)
    except Exception as exc:
        print_log(f"[panorama] frontend SD progress emit failed: {exc}")

def _make_sd_progress_callback(label: str, *, every: int = 1) -> Callable:
    """Best-effort SD progress callback that writes every denoise step image.

    Supports Diffusers callback_on_step_end(pipe, step, timestep, callback_kwargs)
    and simpler custom callbacks that may pass a PIL image directly. Returns
    callback_kwargs when Diffusers expects it.
    """
    safe_label = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in str(label or "sd"))[:80]
    every = max(1, int(every or 1))

    def _save_from_latents(pipe: Any, step: int, latents: Any) -> None:
        try:
            import torch
            with torch.no_grad():
                scale = float(getattr(getattr(pipe, "vae", None), "config", object()).scaling_factor or 0.18215)
                decoded = pipe.vae.decode(latents.detach() / scale, return_dict=False)[0]
                images = pipe.image_processor.postprocess(decoded, output_type="pil")
            if images:
                _save_progress_image(images[0], f"sd_progress_{safe_label}_step_{int(step):04d}.jpg", quality=90)
                _frontend_progress_emit_sd(images[0], int(step))
        except Exception as exc:
            print_log(f"[panorama] SD progress latent preview save failed label={safe_label} step={step}: {exc}")

    def _callback(*args: Any, **kwargs: Any) -> Any:
        step = kwargs.get("step", None)
        callback_kwargs = kwargs.get("callback_kwargs", None)
        pipe = kwargs.get("pipe", None)
        image = kwargs.get("image", None)

        if len(args) >= 4 and isinstance(args[3], dict):
            pipe, step, _timestep, callback_kwargs = args[:4]
        elif len(args) >= 2:
            # Some runtimes use callback(step, image_or_latents, ...).
            step = args[0]
            if isinstance(args[1], Image.Image):
                image = args[1]
            elif len(args) >= 3 and isinstance(args[2], Image.Image):
                image = args[2]

        try:
            step_i = int(step if step is not None else 0)
        except Exception:
            step_i = 0
        if step_i % every != 0:
            return callback_kwargs if callback_kwargs is not None else None

        if isinstance(image, Image.Image):
            _save_progress_image(image, f"sd_progress_{safe_label}_step_{step_i:04d}.jpg", quality=90)
            _frontend_progress_emit_sd(image, step_i)
            return callback_kwargs if callback_kwargs is not None else None

        if isinstance(callback_kwargs, dict):
            img = callback_kwargs.get("image") or callback_kwargs.get("images")
            if isinstance(img, Image.Image):
                _save_progress_image(img, f"sd_progress_{safe_label}_step_{step_i:04d}.jpg", quality=90)
                _frontend_progress_emit_sd(img, step_i)
            elif isinstance(img, list) and img and isinstance(img[0], Image.Image):
                _save_progress_image(img[0], f"sd_progress_{safe_label}_step_{step_i:04d}.jpg", quality=90)
                _frontend_progress_emit_sd(img[0], step_i)
            elif pipe is not None and callback_kwargs.get("latents") is not None:
                _save_from_latents(pipe, step_i, callback_kwargs.get("latents"))
        return callback_kwargs if callback_kwargs is not None else None

    return _callback

def center_crop_square(image: Image.Image, size: int) -> Image.Image:
    """Center-crop the supplied image to a square and resize to one cube face.

    This deliberately does no padding detection, thresholding, fill, masking, or
    contain-fit. It assumes the caller passed the real source/front image.
    """
    img = ImageOps.exif_transpose(image).convert("RGB")
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    square = img.crop((left, top, left + side, top + side))
    return square.resize((size, size), Image.LANCZOS)

def build_reflected_cube_cross(front_face: Image.Image) -> Image.Image:
    """Compatibility helper: build a simple reflected 4 x 3 cross from one face."""
    face = front_face.convert("RGB")
    n = face.size[0]
    if face.size[1] != n:
        raise ValueError("front_face must be square")

    mirror = ImageOps.mirror(face)
    middle = Image.new("RGB", (n * PANO_GENERATOR_CONFIG["crossCols"], n))
    middle.paste(mirror, (0 * n, 0))
    middle.paste(face, (1 * n, 0))
    middle.paste(mirror, (2 * n, 0))
    middle.paste(face, (3 * n, 0))

    cross = Image.new("RGB", (n * PANO_GENERATOR_CONFIG["crossCols"], n * PANO_GENERATOR_CONFIG["crossRows"]))
    cross.paste(ImageOps.flip(middle), (0, 0 * n))
    cross.paste(middle, (0, 1 * n))
    cross.paste(ImageOps.flip(middle), (0, 2 * n))
    return cross

def build_cube_cross_from_faces(faces: dict[str, Image.Image], face_size: int) -> Image.Image:
    """Pack six exact square cube faces into the canonical 4 x 3 cross atlas."""
    atlas = Image.new("RGB", (face_size * PANO_GENERATOR_CONFIG["crossCols"], face_size * PANO_GENERATOR_CONFIG["crossRows"]))

    def exact_face(name: str) -> Image.Image:
        img = faces.get(name) or faces.get("front")
        if img is None:
            raise ValueError("faces must include a front image")
        return ImageOps.exif_transpose(img).convert("RGB").resize((face_size, face_size), Image.LANCZOS)

    for name, (col, row) in PANO_GENERATOR_CONFIG["faceCells"].items():
        atlas.paste(exact_face(name), (col * face_size, row * face_size))

    # Fill unused cells for UV bleed/debug visibility only. The sampler never selects them.
    atlas.paste(ImageOps.flip(exact_face("top")), (0 * face_size, 0 * face_size))
    atlas.paste(ImageOps.flip(exact_face("top")), (2 * face_size, 0 * face_size))
    atlas.paste(ImageOps.flip(exact_face("top")), (3 * face_size, 0 * face_size))
    atlas.paste(ImageOps.flip(exact_face("bottom")), (0 * face_size, 2 * face_size))
    atlas.paste(ImageOps.flip(exact_face("bottom")), (2 * face_size, 2 * face_size))
    atlas.paste(ImageOps.flip(exact_face("bottom")), (3 * face_size, 2 * face_size))
    return atlas

def _sample_cross_face(
    atlas: np.ndarray,
    face_size: int,
    face_name: str,
    uu: np.ndarray,
    vv: np.ndarray,
) -> np.ndarray:
    col, row = PANO_GENERATOR_CONFIG["faceCells"][face_name]
    local_x = ((uu + 1.0) * 0.5 * (face_size - 1)).astype(np.int32)
    local_y = ((vv + 1.0) * 0.5 * (face_size - 1)).astype(np.int32)
    local_x = np.clip(local_x, 0, face_size - 1)
    local_y = np.clip(local_y, 0, face_size - 1)
    source_x = col * face_size + local_x
    source_y = row * face_size + local_y
    return atlas[source_y, source_x]

def cross_to_equirectangular(
    cross_atlas: Image.Image,
    face_size: int,
    width: int,
    height: int,
) -> Image.Image:
    """Project a 4 x 3 cube cross atlas to a 2:1 equirectangular image.

    This is pure destination-to-source sampling. It does not paste/forward-map
    the cross into the output and it does not leave holes.
    """
    atlas_img = cross_atlas.convert("RGB")
    expected_size = (face_size * PANO_GENERATOR_CONFIG["crossCols"], face_size * PANO_GENERATOR_CONFIG["crossRows"])
    if atlas_img.size != expected_size:
        raise ValueError(f"cross_atlas size must be {expected_size}, got {atlas_img.size}")

    atlas = np.asarray(atlas_img, dtype=np.uint8)

    xs = (np.arange(width, dtype=np.float32) + 0.5) / float(width)
    ys = (np.arange(height, dtype=np.float32) + 0.5) / float(height)
    xx, yy = np.meshgrid(xs, ys)

    longitude = xx * (2.0 * math.pi) - math.pi
    latitude = (0.5 - yy) * math.pi

    dx = np.cos(latitude) * np.sin(longitude)
    dy = np.sin(latitude)
    dz = np.cos(latitude) * np.cos(longitude)

    ax = np.abs(dx)
    ay = np.abs(dy)
    az = np.abs(dz)

    out = np.empty((height, width, 3), dtype=np.uint8)

    right_mask = (ax >= ay) & (ax >= az) & (dx > 0)
    left_mask = (ax >= ay) & (ax >= az) & (dx <= 0)
    top_mask = (ay > ax) & (ay >= az) & (dy > 0)
    bottom_mask = (ay > ax) & (ay >= az) & (dy <= 0)
    front_mask = (az > ax) & (az > ay) & (dz > 0)
    back_mask = (az > ax) & (az > ay) & (dz <= 0)

    eps = np.float32(1e-6)

    def fill(mask: np.ndarray, face_name: str, uu: np.ndarray, vv: np.ndarray) -> None:
        if np.any(mask):
            out[mask] = _sample_cross_face(atlas, face_size, face_name, uu[mask], vv[mask])

    fill(right_mask, "right", -dz / np.maximum(ax, eps), -dy / np.maximum(ax, eps))
    fill(left_mask, "left", dz / np.maximum(ax, eps), -dy / np.maximum(ax, eps))
    fill(top_mask, "top", dx / np.maximum(ay, eps), dz / np.maximum(ay, eps))
    fill(bottom_mask, "bottom", dx / np.maximum(ay, eps), -dz / np.maximum(ay, eps))
    fill(front_mask, "front", dx / np.maximum(az, eps), -dy / np.maximum(az, eps))
    fill(back_mask, "back", -dx / np.maximum(az, eps), -dy / np.maximum(az, eps))

    return Image.fromarray(out, "RGB")

def build_generic_continuation_seed(front_face: Image.Image, face_name: str, face_size: int = PANO_GENERATOR_CONFIG["defaultFaceSize"]) -> Image.Image:
    """Create a content-agnostic init seed for a non-front cube face.

    This is not semantic. It keeps broad palette, lighting, and frequency from
    the front image while suppressing recognizable front structure. The SDXL base
    img2img pass then invents real details from the generic continuation prompt.
    """
    face = front_face.convert("RGB").resize((face_size, face_size), Image.LANCZOS)

    # Low-frequency version: palette and light distribution, not object structure.
    low = face.resize((PANO_GENERATOR_CONFIG["lowFrequencyGrid"], PANO_GENERATOR_CONFIG["lowFrequencyGrid"]), Image.BICUBIC)

    if face_name == "left":
        low = ImageOps.mirror(low)
    elif face_name == "right":
        low = low.copy()
    elif face_name == "back":
        low = ImageOps.mirror(ImageOps.flip(low))
    elif face_name == "top":
        low = ImageOps.flip(low)
    elif face_name == "bottom":
        low = ImageOps.flip(ImageOps.mirror(low))
    else:
        low = low.copy()

    seed = low.resize((face_size, face_size), Image.BICUBIC).filter(
        ImageFilter.GaussianBlur(radius=PANO_GENERATOR_CONFIG["lowFrequencyBlurRadius"])
    )

    # Add a tiny deterministic palette variation from the same source so all
    # faces do not share the exact same low-frequency seed. This is not semantic.
    arr = np.asarray(seed, dtype=np.int16)
    offset = {"left": -8, "right": 8, "back": 0, "top": 12, "bottom": -12}.get(face_name, 0)
    arr[:, :, 0] = np.clip(arr[:, :, 0] + offset, 0, 255)
    arr[:, :, 2] = np.clip(arr[:, :, 2] - offset, 0, 255)
    return Image.fromarray(arr.astype(np.uint8), "RGB")

# Backwards-compatible name used by older runtime revisions.
def build_color_seed_face(front_face: Image.Image, face_name: str, face_size: int = PANO_GENERATOR_CONFIG["defaultFaceSize"]) -> Image.Image:
    return build_generic_continuation_seed(front_face, face_name, face_size)

def build_cube_placeholders(front: Image.Image, edge: int = 128) -> dict[str, Image.Image]:
    face_size = front.size[0]
    atlas = build_reflected_cube_cross(front)
    faces: dict[str, Image.Image] = {}
    for name, (col, row) in PANO_GENERATOR_CONFIG["faceCells"].items():
        faces[name] = atlas.crop((col * face_size, row * face_size, (col + 1) * face_size, (row + 1) * face_size))
    return faces

def make_cube_contact_sheet(faces: dict[str, Image.Image]) -> Image.Image:
    size = faces["front"].size[0]
    return build_cube_cross_from_faces(faces, size)

def cubemap_to_equirectangular(faces: dict[str, Image.Image], width: int = 2048, height: int = 1024) -> Image.Image:
    face_size = faces["front"].size[0]
    atlas = make_cube_contact_sheet(faces)
    return cross_to_equirectangular(atlas, face_size, width, height)

def generate_panorama_from_faces(
    faces: dict[str, Image.Image],
    output_width: int = 2048,
    output_height: int = 1024,
    progress_steps: int = 20,
    emit_progress: bool = True,
    **kwargs: Any,
) -> Image.Image:
    face_size = PANO_GENERATOR_CONFIG["defaultFaceSize"]
    normalized: dict[str, Image.Image] = {}
    for name in ("front", "left", "right", "back", "top", "bottom"):
        img = faces.get(name) or faces.get("front")
        if img is None:
            raise ValueError("faces must include a front image")
        normalized[name] = ImageOps.exif_transpose(img).convert("RGB").resize((face_size, face_size), Image.LANCZOS)
        _save_progress_image(normalized[name], f"panorama_face_{name}_debug.jpg")

    cross = build_cube_cross_from_faces(normalized, face_size)
    _save_progress_image(cross, "panorama_cube_cross_debug.jpg")

    pano = cross_to_equirectangular(cross, face_size, output_width, output_height)
    _save_progress_image(pano, "panorama_seed.jpg")
    if emit_progress:
        save_workflow_step(pano, max(0, progress_steps - 1))
    return pano

def generate_panorama_from_front(
    front: Image.Image,
    prompt: str = "",
    face_size: int = 512,
    output_width: int = 2048,
    output_height: int = 1024,
    progress_steps: int = 20,
    emit_progress: bool = True,
    **kwargs: Any,
) -> Image.Image:
    face_size = PANO_GENERATOR_CONFIG["defaultFaceSize"]
    _save_progress_image(ImageOps.exif_transpose(front).convert("RGB"), "panorama_input_debug.jpg")
    front_face = center_crop_square(front, face_size)
    _save_progress_image(front_face, "panorama_front_face_debug.jpg")

    cross = build_reflected_cube_cross(front_face)
    _save_progress_image(cross, "panorama_cube_cross_debug.jpg")

    pano = cross_to_equirectangular(cross, face_size, output_width, output_height)
    _save_progress_image(pano, "panorama_seed.jpg")
    if emit_progress:
        save_workflow_step(pano, max(0, progress_steps - 1))
    return pano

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

def build_depth_cube_cross_from_faces(depth_faces: dict[str, np.ndarray], face_size: int) -> np.ndarray:
    atlas = np.zeros((face_size * PANO_GENERATOR_CONFIG["crossRows"], face_size * PANO_GENERATOR_CONFIG["crossCols"]), dtype=np.float32)

    def exact_depth(name: str) -> np.ndarray:
        d = depth_faces.get(name) if depth_faces.get(name) is not None else depth_faces.get("front")
        if d is None:
            raise ValueError("depth_faces must include a front depth map")
        img = Image.fromarray(np.asarray(d, dtype=np.float32), mode="F").resize((face_size, face_size), Image.BICUBIC)
        return np.asarray(img, dtype=np.float32)

    for name, (col, row) in PANO_GENERATOR_CONFIG["faceCells"].items():
        atlas[row * face_size:(row + 1) * face_size, col * face_size:(col + 1) * face_size] = exact_depth(name)

    top = np.flipud(exact_depth("top"))
    bottom = np.flipud(exact_depth("bottom"))
    atlas[0:face_size, 0:face_size] = top
    atlas[0:face_size, 2 * face_size:3 * face_size] = top
    atlas[0:face_size, 3 * face_size:4 * face_size] = top
    atlas[2 * face_size:3 * face_size, 0:face_size] = bottom
    atlas[2 * face_size:3 * face_size, 2 * face_size:3 * face_size] = bottom
    atlas[2 * face_size:3 * face_size, 3 * face_size:4 * face_size] = bottom
    return atlas

def _sample_cross_face_float(atlas: np.ndarray, face_size: int, face_name: str, uu: np.ndarray, vv: np.ndarray) -> np.ndarray:
    col, row = PANO_GENERATOR_CONFIG["faceCells"][face_name]
    local_x = ((uu + 1.0) * 0.5 * (face_size - 1)).astype(np.int32)
    local_y = ((vv + 1.0) * 0.5 * (face_size - 1)).astype(np.int32)
    local_x = np.clip(local_x, 0, face_size - 1)
    local_y = np.clip(local_y, 0, face_size - 1)
    return atlas[row * face_size + local_y, col * face_size + local_x]

def cross_depth_to_equirectangular(cross_atlas: np.ndarray, face_size: int, width: int, height: int) -> np.ndarray:
    atlas = np.asarray(cross_atlas, dtype=np.float32)
    expected_shape = (face_size * PANO_GENERATOR_CONFIG["crossRows"], face_size * PANO_GENERATOR_CONFIG["crossCols"])
    if atlas.shape[:2] != expected_shape:
        raise ValueError(f"depth cross_atlas shape must be {expected_shape}, got {atlas.shape[:2]}")

    xs = (np.arange(width, dtype=np.float32) + 0.5) / float(width)
    ys = (np.arange(height, dtype=np.float32) + 0.5) / float(height)
    xx, yy = np.meshgrid(xs, ys)
    longitude = xx * (2.0 * math.pi) - math.pi
    latitude = (0.5 - yy) * math.pi
    dx = np.cos(latitude) * np.sin(longitude)
    dy = np.sin(latitude)
    dz = np.cos(latitude) * np.cos(longitude)
    ax = np.abs(dx)
    ay = np.abs(dy)
    az = np.abs(dz)
    out = np.empty((height, width), dtype=np.float32)
    eps = np.float32(1e-6)

    def fill(mask: np.ndarray, face_name: str, uu: np.ndarray, vv: np.ndarray) -> None:
        if np.any(mask):
            out[mask] = _sample_cross_face_float(atlas, face_size, face_name, uu[mask], vv[mask])

    right_mask = (ax >= ay) & (ax >= az) & (dx > 0)
    left_mask = (ax >= ay) & (ax >= az) & (dx <= 0)
    top_mask = (ay > ax) & (ay >= az) & (dy > 0)
    bottom_mask = (ay > ax) & (ay >= az) & (dy <= 0)
    front_mask = (az > ax) & (az > ay) & (dz > 0)
    back_mask = (az > ax) & (az > ay) & (dz <= 0)
    fill(right_mask, "right", -dz / np.maximum(ax, eps), -dy / np.maximum(ax, eps))
    fill(left_mask, "left", dz / np.maximum(ax, eps), -dy / np.maximum(ax, eps))
    fill(top_mask, "top", dx / np.maximum(ay, eps), dz / np.maximum(ay, eps))
    fill(bottom_mask, "bottom", dx / np.maximum(ay, eps), -dz / np.maximum(ay, eps))
    fill(front_mask, "front", dx / np.maximum(az, eps), -dy / np.maximum(az, eps))
    fill(back_mask, "back", -dx / np.maximum(az, eps), -dy / np.maximum(az, eps))
    return out

def smooth_equirect_depth(depth: np.ndarray) -> np.ndarray:
    depth01 = _normalize01(depth)
    try:
        import cv2
        smooth = cv2.bilateralFilter(depth01.astype(np.float32), d=9, sigmaColor=0.08, sigmaSpace=9)
    except Exception:
        smooth = np.asarray(Image.fromarray(depth01, mode="F").filter(ImageFilter.GaussianBlur(radius=1.2)), dtype=np.float32)

    # Wrap-aware seam blend at x=0 / x=width so the panorama edge does not fight ControlNet later.
    h, w = smooth.shape
    band = max(4, w // 128)
    if band * 2 < w:
        left = smooth[:, :band].copy()
        right = smooth[:, -band:].copy()
        avg = (left + right) * 0.5
        ramp = np.linspace(0.0, 1.0, band, dtype=np.float32)[None, :]
        smooth[:, :band] = avg * (1.0 - ramp) + left * ramp
        smooth[:, -band:] = right * (1.0 - ramp) + avg * ramp
    smooth = _wrap_blend_equirect_depth(smooth, band_fraction=0.055)
    return smooth.astype(np.float32)

def generate_depth_for_faces(faces: dict[str, Image.Image], request: Any, face_size: int, output_width: int, output_height: int) -> dict[str, Any]:
    progress_dir = _progress_dir()
    depth_faces: dict[str, np.ndarray] = {}
    for name, img in faces.items():
        depth, info = infer_depth_anything(img.convert("RGB"), request)
        if depth is None:
            continue
        depth_img = Image.fromarray(np.asarray(depth, dtype=np.float32), mode="F").resize((face_size, face_size), Image.BICUBIC)
        depth_faces[name] = np.asarray(depth_img, dtype=np.float32)
        save_depth_bundle(depth_faces[name], os.path.join(progress_dir, f"panorama_depth_face_{name}"))
    if not depth_faces or "front" not in depth_faces:
        print_log("[panorama] depth face generation skipped; Depth Anything unavailable")
        return {}
    cross = build_depth_cube_cross_from_faces(depth_faces, face_size)
    save_depth_bundle(cross, os.path.join(progress_dir, "panorama_depth_cube_cross"))
    equirect_raw = cross_depth_to_equirectangular(cross, face_size, output_width, output_height)
    equirect_smooth = smooth_equirect_depth(equirect_raw)
    raw_saved = save_depth_bundle(equirect_raw, os.path.join(progress_dir, "panorama_depth_equirect_raw"))
    smooth_saved = save_depth_bundle(equirect_smooth, os.path.join(progress_dir, "panorama_depth_equirect_smooth"))
    manifest = {
        "raw": raw_saved,
        "smooth": smooth_saved,
        "depth_convention": "relative_depth_or_disparity; higher values treated as nearer unless client overrides",
        "controlnet_ready": True,
    }
    save_manifest(os.path.join(progress_dir, "panorama_depth_manifest.json"), manifest)
    return manifest

def _save_image_path(image: Image.Image, path: str, quality: int = 95) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    image.convert("RGB").save(path, quality=quality)
    print_log(f"Panorama workflow image saved: {path}")
    return path

def _wrap_blend_equirect_image(image: Image.Image, *, band_fraction: float = 0.045) -> Image.Image:
    """Blend the horizontal equirect wrap seam without changing pano layout."""
    img = image.convert("RGB")
    arr = np.asarray(img, dtype=np.float32).copy()
    h, w = arr.shape[:2]
    band = int(max(8, min(w // 6, round(w * float(band_fraction)))))
    if band * 2 >= w:
        return img
    left = arr[:, :band, :].copy()
    right = arr[:, -band:, :].copy()
    avg_left = 0.5 * (left + right[:, ::-1, :])
    avg_right = avg_left[:, ::-1, :]
    t = np.linspace(0.0, 1.0, band, dtype=np.float32)[None, :, None]
    arr[:, :band, :] = avg_left * (1.0 - t) + left * t
    arr[:, -band:, :] = right * (1.0 - t) + avg_right * t
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")

def _wrap_blend_equirect_depth(depth: np.ndarray, *, band_fraction: float = 0.045) -> np.ndarray:
    """Blend depth at the horizontal equirect seam in wrap-aware column pairs."""
    arr = np.asarray(depth, dtype=np.float32).copy()
    if arr.ndim != 2:
        return arr
    h, w = arr.shape
    band = int(max(8, min(w // 6, round(w * float(band_fraction)))))
    if band * 2 >= w:
        return arr
    left = arr[:, :band].copy()
    right = arr[:, -band:].copy()
    avg_left = 0.5 * (left + right[:, ::-1])
    avg_right = avg_left[:, ::-1]
    t = np.linspace(0.0, 1.0, band, dtype=np.float32)[None, :]
    arr[:, :band] = avg_left * (1.0 - t) + left * t
    arr[:, -band:] = right * (1.0 - t) + avg_right * t
    return arr.astype(np.float32)

def _load_foreground_mask(assets: DerivedAssets | None, size: tuple[int, int]) -> Image.Image | None:
    if assets is None or not assets.foreground_mask or not os.path.isfile(assets.foreground_mask):
        return None
    try:
        mask = Image.open(assets.foreground_mask).convert("L").resize(size, Image.LANCZOS)
        # Expand the foreground cut so there is no visible subject rim/halo left in pano seeds.
        radius = max(8, min(size) // 28)
        return mask.filter(ImageFilter.MaxFilter(radius * 2 + 1)).filter(ImageFilter.GaussianBlur(radius=max(3, radius // 2)))
    except Exception as exc:
        print_log(f"[panorama] foreground mask load failed; background completion will use blur only: {exc}")
        return None

def _background_only_face(front: Image.Image, assets: DerivedAssets | None, face_size: int) -> Image.Image:
    """Return a completed, subject-removed, low-detail source face for pano environment work.

    rembg gives us a foreground mask, not a true inpainted world.  Before any
    octagon view render, fill the masked subject region with low-frequency
    background/color so side seeds do not contain a cut-out hole or the original
    foreground silhouette.  The octagon render pass invents the actual detail.
    """
    src = ImageOps.exif_transpose(front).convert("RGB")

    if assets is not None and assets.background_rgb and os.path.isfile(assets.background_rgb):
        base = ImageOps.exif_transpose(Image.open(assets.background_rgb)).convert("RGB")
        print_log("[panorama] panorama source uses rembg background asset; completing foreground hole before octagon generation")
    else:
        base = src.copy()
        print_log("[panorama] WARNING: rembg background asset unavailable; background completion starts from raw source")

    # Work in source aspect first, then crop.  Use a deliberately low-frequency
    # fill so all octagon seeds are soft/blurry and do not preserve the source
    # subject structure.
    base = base.resize(src.size, Image.LANCZOS)
    low = src.resize((max(8, src.size[0] // 32), max(8, src.size[1] // 32)), Image.BICUBIC).resize(src.size, Image.BICUBIC)
    low = low.filter(ImageFilter.GaussianBlur(radius=max(10, min(src.size) // 18)))
    mask = _load_foreground_mask(assets, src.size)
    if mask is not None:
        base.paste(low, (0, 0), mask)
        print_log("[panorama] foreground mask applied to pano seed source; subject region filled with low-frequency background")
    else:
        # Without a mask, suppress recognizable structure globally rather than
        # carrying the raw front composition into every octagon view.
        base = Image.blend(base, low, 0.55)

    completed = center_crop_square(base, face_size)
    completed = completed.filter(ImageFilter.GaussianBlur(radius=4.0))
    _save_progress_image(completed, "panorama_background_completed_seed_source.jpg")
    return completed

def _blurred_environment_seed_base(base_face: Image.Image, face_size: int) -> Image.Image:
    img = base_face.convert("RGB").resize((face_size, face_size), Image.LANCZOS)
    tiny = img.resize((10, 10), Image.BICUBIC).resize((face_size, face_size), Image.BICUBIC)
    return tiny.filter(ImageFilter.GaussianBlur(radius=8.0))

def _octagon_seed(base_face: Image.Image, yaw_degrees: int, face_size: int) -> Image.Image:
    """Build a soft, foreground-free seed for one horizontal octagon view."""
    seed = _blurred_environment_seed_base(base_face, face_size)
    # Horizontal roll gives each yaw a different low-frequency layout while
    # staying blurry enough for SDXL to invent detail instead of copying source
    # structure.
    arr = np.asarray(seed, dtype=np.int16)
    shift = int(round((yaw_degrees / 360.0) * face_size)) % max(1, face_size)
    arr = np.roll(arr, shift=shift, axis=1)
    offset = int(round(math.sin(math.radians(yaw_degrees)) * 8.0))
    arr[:, :, 0] = np.clip(arr[:, :, 0] + offset, 0, 255)
    arr[:, :, 2] = np.clip(arr[:, :, 2] - offset, 0, 255)
    out = Image.fromarray(arr.astype(np.uint8), "RGB").filter(ImageFilter.GaussianBlur(radius=4.0))
    return ImageEnhance.Contrast(out).enhance(0.72)

def _cap_seed(base_face: Image.Image, cap_name: str, face_size: int) -> Image.Image:
    seed = _blurred_environment_seed_base(base_face, face_size)
    arr = np.asarray(seed, dtype=np.int16)
    # Bias top brighter/cooler and bottom warmer/darker so the cap pass has a
    # better prior for sky/ceiling vs floor/ground without keeping source detail.
    if cap_name == "top":
        arr[:, :, 0] = np.clip(arr[:, :, 0] - 4, 0, 255)
        arr[:, :, 2] = np.clip(arr[:, :, 2] + 10, 0, 255)
        arr = np.roll(arr, shift=-face_size // 8, axis=0)
    else:
        arr[:, :, 0] = np.clip(arr[:, :, 0] + 10, 0, 255)
        arr[:, :, 2] = np.clip(arr[:, :, 2] - 6, 0, 255)
        arr = np.roll(arr, shift=face_size // 8, axis=0)
    out = Image.fromarray(arr.astype(np.uint8), "RGB").filter(ImageFilter.GaussianBlur(radius=5.0))
    return ImageEnhance.Contrast(out).enhance(0.70)

def _view_prompt(base_prompt: str, yaw_degrees: int) -> str:
    return (
        base_prompt
        + f", seamless 360 panorama environment, perspective view facing yaw {yaw_degrees} degrees, 110 degree wide angle view, continuous surrounding world, same lighting and art style, no central foreground subject, no card, no character, no frame, no text, natural overlap for adjacent pano views"
    ).strip(" ,")

def _cap_prompt(base_prompt: str, cap_name: str) -> str:
    if cap_name == "top":
        return (
            base_prompt
            + ", upper panorama cap completion, sky or ceiling area favored, coherent overhead environment, no foreground subject, no frame, no text"
        ).strip(" ,")
    return (
        base_prompt
        + ", lower panorama cap completion, floor or ground area favored, coherent lower environment, no foreground subject, no frame, no text"
    ).strip(" ,")

def _pano_negative(request: Any) -> str:
    return (
        str(getattr(request, "negative_prompt", "") or "")
        + ", foreground subject, person, character, card, product, duplicate source composition, panel borders, visible cube seams, collage, frame, border, text, watermark, logo, abstract blocks, kaleidoscope"
    ).strip(" ,")

def _extract_equirectangular_perspective_view(
    pano: Image.Image,
    *,
    yaw_degrees: float,
    output_size: int,
    horizontal_fov_degrees: float = PANO_GENERATOR_CONFIG["octagonViewFovDegrees"],
    vertical_fov_degrees: float = PANO_GENERATOR_CONFIG["octagonVerticalFovDegrees"],
) -> Image.Image:
    """Sample a perspective camera view from an equirectangular pano seed.

    This is the inverse of _project_views_to_equirectangular().  It lets the
    creative SD pass operate on normal perspective images, then we project those
    images back into equirectangular space so the final result remains a real
    pano instead of a wide landscape painting.
    """
    src = pano.convert("RGB")
    arr = np.asarray(src, dtype=np.uint8)
    src_h, src_w = arr.shape[:2]
    size = int(max(32, output_size))

    xs = (np.arange(size, dtype=np.float32) + 0.5) / float(size)
    ys = (np.arange(size, dtype=np.float32) + 0.5) / float(size)
    xx, yy = np.meshgrid(xs, ys)
    u = (xx * 2.0 - 1.0) * math.tan(math.radians(horizontal_fov_degrees) * 0.5)
    v = (yy * 2.0 - 1.0) * math.tan(math.radians(vertical_fov_degrees) * 0.5)

    yaw = math.radians(float(yaw_degrees))
    forward = np.array([math.sin(yaw), 0.0, math.cos(yaw)], dtype=np.float32)
    right = np.array([math.cos(yaw), 0.0, -math.sin(yaw)], dtype=np.float32)
    up = np.array([0.0, 1.0, 0.0], dtype=np.float32)

    # Camera ray: right * u + up * -v + forward.
    dx = right[0] * u + up[0] * (-v) + forward[0]
    dy = right[1] * u + up[1] * (-v) + forward[1]
    dz = right[2] * u + up[2] * (-v) + forward[2]
    norm = np.maximum(np.sqrt(dx * dx + dy * dy + dz * dz), 1e-6)
    dx /= norm
    dy /= norm
    dz /= norm

    lon = np.arctan2(dx, dz)
    lat = np.arcsin(np.clip(dy, -1.0, 1.0))
    map_x = ((lon + math.pi) / (2.0 * math.pi) * float(src_w)).astype(np.float32)
    map_y = ((0.5 - lat / math.pi) * float(src_h)).astype(np.float32)
    map_x = np.mod(map_x, float(src_w))
    map_y = np.clip(map_y, 0.0, float(src_h - 1))

    try:
        import cv2
        sampled = cv2.remap(arr, map_x, map_y, interpolation=cv2.INTER_CUBIC, borderMode=cv2.BORDER_WRAP)
        return Image.fromarray(sampled.astype(np.uint8), "RGB")
    except Exception:
        ix = np.clip(np.rint(map_x).astype(np.int32), 0, src_w - 1)
        iy = np.clip(np.rint(map_y).astype(np.int32), 0, src_h - 1)
        sampled = arr[iy, ix]
        return Image.fromarray(sampled.astype(np.uint8), "RGB")

def _render_seed_views_and_reproject_to_pano(
    *,
    request: Any,
    image_runtime_factory: Callable[[], Any],
    image_request_cls: type,
    pano_seed: Image.Image,
    base_prompt: str,
    negative_prompt: str,
    progress_dir: str,
    output_width: int,
    output_height: int,
    steps: int,
) -> Image.Image:
    """Run SD on four non-overlapping perspective views, reproject, then refine a bit harder.

    Six wide/overlapped generated views produced double-exposed collage artifacts.
    This path uses four cardinal 90-degree views with no intentional horizontal
    overlap, then applies one modest whole-pano img2img pass to knit seams without
    letting SD recompose the 2:1 image as a normal landscape.
    """
    yaw_values = [0.0, 90.0, 180.0, 270.0]
    view_size = int(min(768, max(512, round(min(output_width / 2.0, output_height * 0.92)))))
    view_size = (view_size // 64) * 64
    view_size = max(512, view_size)
    face_strength = float(PANO_GENERATOR_CONFIG["panoFaceSdStrength"])
    print_log(
        f"[panorama] perspective-view creative pass starting: views={len(yaw_values)} "
        f"view_size={view_size} steps={steps} face_strength={face_strength} "
        f"fov={PANO_GENERATOR_CONFIG['panoCreativeFaceFovDegrees']} no_overlap=true"
    )

    rendered_views: list[tuple[str, float, Image.Image]] = []
    rembg_detail_views: list[tuple[str, float, Image.Image]] = []
    for index, yaw in enumerate(yaw_values):
        name = f"pano_cardinal_view_{index:02d}_{int(yaw):03d}"
        seed_view = _extract_equirectangular_perspective_view(
            pano_seed,
            yaw_degrees=yaw,
            output_size=view_size,
            horizontal_fov_degrees=PANO_GENERATOR_CONFIG["panoCreativeFaceFovDegrees"],
            vertical_fov_degrees=PANO_GENERATOR_CONFIG["panoCreativeFaceVerticalFovDegrees"],
        )
        seed_path = os.path.join(progress_dir, f"{name}_seed.jpg")
        _save_image_path(seed_view, seed_path, quality=95)
        prompt = _view_prompt(base_prompt, int(yaw))
        generated = _render_img2img_view(
            request,
            image_runtime_factory,
            image_request_cls,
            seed_image=seed_view,
            seed_path=seed_path,
            prompt=prompt,
            negative=negative_prompt + ", duplicate transparent overlays, ghosted collage, repeated pasted figures",
            seed_offset=701 + index * 29,
            steps=steps,
            strength=face_strength,
            width=view_size,
            height=view_size,
        )
        _save_progress_image(generated, f"{name}_generated.jpg")
        rendered_views.append((name, yaw, generated))
        detail_rgba = _extract_face_detail_rgba_with_rembg(generated, name=name, progress_dir=progress_dir)
        if detail_rgba is not None:
            rembg_detail_views.append((name, yaw, detail_rgba))

    pano = _project_views_to_equirectangular(
        rendered_views,
        output_width=output_width,
        output_height=output_height,
        horizontal_fov_degrees=PANO_GENERATOR_CONFIG["panoCreativeFaceFovDegrees"],
        vertical_fov_degrees=PANO_GENERATOR_CONFIG["panoCreativeFaceVerticalFovDegrees"],
        fallback=pano_seed,
        no_overlap=True,
    )
    _save_progress_image(pano, "panorama_projected_cardinal_sd_views_before_detail_overlay_debug.jpg")
    pano = _project_rgba_views_over_equirectangular(
        pano,
        rembg_detail_views,
        horizontal_fov_degrees=PANO_GENERATOR_CONFIG["panoCreativeFaceFovDegrees"],
        vertical_fov_degrees=PANO_GENERATOR_CONFIG["panoCreativeFaceVerticalFovDegrees"],
    )
    pano = _wrap_blend_equirect_image(pano, band_fraction=0.035)
    _save_progress_image(pano, "panorama_projected_cardinal_sd_views_debug.jpg")

    rendered_views.clear()
    rembg_detail_views.clear()

    # A modest equirect pass is allowed only after projection, and only as seam/detail glue.
    # Keep strength low enough that the 2:1 pano does not collapse into a single flat landscape.
    try:
        pano = _render_reprojected_pano_refine_pass(
            request=request,
            image_runtime_factory=image_runtime_factory,
            image_request_cls=image_request_cls,
            pano=pano,
            progress_dir=progress_dir,
            prompt=(
                base_prompt
                + ", preserve equirectangular 360 panorama projection, continue landscape across left and right edges, add coherent sky and mountain details, no centered poster composition"
            ),
            negative=(
                negative_prompt
                + ", flat wide poster, centered normal landscape composition, broken equirectangular projection, duplicated transparent overlays, hard vertical seams"
            ),
            steps=min(PANO_GENERATOR_CONFIG["panoReprojectRefineSteps"], max(8, steps)),
            strength=PANO_GENERATOR_CONFIG["panoReprojectRefineStrength"],
        )
        _save_progress_image(pano, "panorama_reprojected_refine_pass_debug.jpg")
    except Exception as exc:
        print_log(f"[panorama] reprojected pano refine pass failed; keeping cardinal projection: {exc}")

    return pano.convert("RGB")

def _render_reprojected_pano_refine_pass(
    *,
    request: Any,
    image_runtime_factory: Callable[[], Any],
    image_request_cls: type,
    pano: Image.Image,
    progress_dir: str,
    prompt: str,
    negative: str,
    steps: int,
    strength: float,
    control_depth_path: str = "",
) -> Image.Image:
    seed = pano.convert("RGB")
    w, h = seed.size
    seed_path = os.path.join(progress_dir, "panorama_reprojected_refine_seed.jpg")
    _save_image_path(seed, seed_path, quality=96)
    print_log(
        f"[panorama] reprojected pano refine img2img: size={w}x{h} steps={steps} strength={strength}"
    )
    refine_request = _clone_request_for_img2img(
        request,
        image_request_cls,
        prompt=prompt,
        negative_prompt=negative,
        steps=steps,
        seed=int(getattr(request, "seed", 0) or 0) + 1199,
        width=w,
        height=h,
        source_image_path=seed_path,
        source_strength=float(strength),
        callback_on_step_end=_make_sd_progress_callback("pano_final_refine", every=1),
    )
    if control_depth_path:
        controlnet_local_path = _final_depth_controlnet_local_path()
        # Best-effort depth-guidance handoff for runtimes that already honor these
        # request fields.  This workflow does not add runtime/ControlNet logic.
        for attr in ("controlnet_image_uri", "controlnet_image_path", "cn_image_id"):
            try:
                setattr(refine_request, attr, control_depth_path)
            except Exception:
                pass
        try:
            scale = float(PANO_GENERATOR_CONFIG["panoFinalDepthControlNetStrength"])
            setattr(refine_request, "depth_amount", scale)
            setattr(refine_request, "controlnet_strength", scale)
            setattr(refine_request, "controlnet_conditioning_scale", scale)
            setattr(refine_request, "guidance_depth_strength", scale)

            # Diffusers-style aliases.  StableDiffusionXLControlNetPipeline expects
            # `image=<depth_rgb>` and `controlnet_conditioning_scale=<scale>`.
            # The runtime can map these request fields directly.
            setattr(refine_request, "control_image_path", control_depth_path)
            setattr(refine_request, "controlnet_image", control_depth_path)
            setattr(refine_request, "controlnet_condition_image_path", control_depth_path)

            # Explicit SDXL depth ControlNet.  The runtime should use this exact
            # model instead of guessing from generic id/name fields.
            setattr(refine_request, "controlnet_id", PANO_GENERATOR_CONFIG["panoFinalDepthControlNetModelId"])
            setattr(refine_request, "controlnet_name", PANO_GENERATOR_CONFIG["panoFinalDepthControlNetName"])
            setattr(refine_request, "controlnet_model_id", PANO_GENERATOR_CONFIG["panoFinalDepthControlNetModelId"])
            setattr(refine_request, "controlnet_model_name", PANO_GENERATOR_CONFIG["panoFinalDepthControlNetName"])
            setattr(refine_request, "controlnet_model_path", controlnet_local_path)
            setattr(refine_request, "controlnet_path", controlnet_local_path)
            setattr(refine_request, "controlnet_local_path", controlnet_local_path)
            setattr(refine_request, "controlnet_file_path", controlnet_local_path)
            setattr(refine_request, "controlnet_format", PANO_GENERATOR_CONFIG["panoFinalDepthControlNetFormat"])
            setattr(refine_request, "controlnet_single_file", True)
        except Exception:
            pass
        try:
            extra = getattr(refine_request, "extra", {}) or {}
            scale = float(PANO_GENERATOR_CONFIG["panoFinalDepthControlNetStrength"])
            extra["workflow_depth_guidance_image"] = control_depth_path
            extra["workflow_depth_guidance_strength"] = scale
            extra["workflow_depth_controlnet_model_id"] = PANO_GENERATOR_CONFIG["panoFinalDepthControlNetModelId"]
            extra["workflow_depth_controlnet_model_name"] = PANO_GENERATOR_CONFIG["panoFinalDepthControlNetName"]
            extra["workflow_depth_controlnet_local_path"] = controlnet_local_path

            # Direct Diffusers mapping, using local model path:
            # ControlNetModel.from_single_file(controlnet_local_path, local_files_only=True)
            # pipe(prompt=..., image=<depth_rgb>, controlnet_conditioning_scale=scale)
            extra["controlnet_model_id"] = PANO_GENERATOR_CONFIG["panoFinalDepthControlNetModelId"]
            extra["controlnet_model_path"] = controlnet_local_path
            extra["controlnet_path"] = controlnet_local_path
            extra["controlnet_local_path"] = controlnet_local_path
            extra["controlnet_image_path"] = control_depth_path
            extra["control_image_path"] = control_depth_path
            extra["controlnet_conditioning_scale"] = scale
            extra["diffusers_controlnet_pipeline"] = "StableDiffusionXLControlNetPipeline"
            extra["local_files_only"] = True
            extra["controlnet_format"] = PANO_GENERATOR_CONFIG["panoFinalDepthControlNetFormat"]
            extra["controlnet_single_file"] = True
            setattr(refine_request, "extra", extra)
        except Exception:
            pass
        print_log(f"[panorama] pano final pass SDXL ControlNet depth attached: image={control_depth_path} model_id={PANO_GENERATOR_CONFIG['panoFinalDepthControlNetModelId']} local_path={controlnet_local_path} controlnet_conditioning_scale={PANO_GENERATOR_CONFIG['panoFinalDepthControlNetStrength']} format={PANO_GENERATOR_CONFIG['panoFinalDepthControlNetFormat']}")
    if not getattr(refine_request, "use_img2img", False):
        raise RuntimeError(f"panorama refine img2img seed missing: {seed_path}")
    return image_runtime_factory().generate(refine_request).convert("RGB")

def _render_img2img_view(
    request: Any,
    image_runtime_factory: Callable[[], Any],
    image_request_cls: type,
    *,
    seed_image: Image.Image,
    seed_path: str,
    prompt: str,
    negative: str,
    seed_offset: int,
    steps: int,
    strength: float,
    width: int,
    height: int,
) -> Image.Image:
    _save_image_path(seed_image, seed_path, quality=95)
    view_request = _clone_request_for_img2img(
        request,
        image_request_cls,
        prompt=prompt,
        negative_prompt=negative,
        steps=steps,
        seed=int(getattr(request, "seed", 0) or 0) + seed_offset,
        width=width,
        height=height,
        source_image_path=seed_path,
        source_strength=strength,
        callback_on_step_end=_make_sd_progress_callback(os.path.splitext(os.path.basename(seed_path))[0], every=1),
    )
    if not getattr(view_request, "use_img2img", False):
        raise RuntimeError(f"panorama img2img seed missing: {seed_path}")
    print_log(
        f"[panorama] rendering img2img view: source={seed_path} steps={steps} strength={strength} size={width}x{height}"
    )
    return image_runtime_factory().generate(view_request).convert("RGB")

def _project_views_to_equirectangular(
    views: list[tuple[str, float, Image.Image]],
    *,
    output_width: int,
    output_height: int,
    horizontal_fov_degrees: float = PANO_GENERATOR_CONFIG["octagonViewFovDegrees"],
    vertical_fov_degrees: float = PANO_GENERATOR_CONFIG["octagonVerticalFovDegrees"],
    fallback: Image.Image | None = None,
    no_overlap: bool = False,
) -> Image.Image:
    """Project perspective yaw views into equirectangular pano space."""
    xs = (np.arange(output_width, dtype=np.float32) + 0.5) / float(output_width)
    ys = (np.arange(output_height, dtype=np.float32) + 0.5) / float(output_height)
    xx, yy = np.meshgrid(xs, ys)
    longitude = xx * (2.0 * math.pi) - math.pi
    latitude = (0.5 - yy) * math.pi

    dx = np.cos(latitude) * np.sin(longitude)
    dy = np.sin(latitude)
    dz = np.cos(latitude) * np.cos(longitude)

    tan_h = math.tan(math.radians(horizontal_fov_degrees) * 0.5)
    tan_v = math.tan(math.radians(vertical_fov_degrees) * 0.5)
    accum = np.zeros((output_height, output_width, 3), dtype=np.float32)
    weight_sum = np.zeros((output_height, output_width), dtype=np.float32)

    for name, yaw_degrees, image in views:
        yaw = math.radians(yaw_degrees)
        forward = (math.sin(yaw), 0.0, math.cos(yaw))
        right = (math.cos(yaw), 0.0, -math.sin(yaw))
        z = dx * forward[0] + dz * forward[2]
        x = (dx * right[0] + dz * right[2]) / np.maximum(z, 1e-6)
        y = dy / np.maximum(z, 1e-6)
        u = x / tan_h
        v = -y / tan_v
        mask = (z > 0.0) & (np.abs(u) <= 1.0) & (np.abs(v) <= 1.0)
        if not np.any(mask):
            print_log(f"[panorama] octagon view contributed no pixels: {name}")
            continue
        arr = np.asarray(image.convert("RGB"), dtype=np.float32)
        h, w = arr.shape[:2]
        px = np.clip(((u[mask] + 1.0) * 0.5 * (w - 1)).astype(np.int32), 0, w - 1)
        py = np.clip(((v[mask] + 1.0) * 0.5 * (h - 1)).astype(np.int32), 0, h - 1)
        if no_overlap:
            # Four cardinal 90-degree views should behave like clean pano quadrants.
            # Keep vertical edge feathering only to avoid cap harshness; do not blend horizontally.
            v_edge = np.abs(v[mask])
            weights = np.clip(np.cos(v_edge * (math.pi * 0.5)), 0.0, 1.0).astype(np.float32)
            weights = np.maximum(weights, 0.15)
        else:
            edge = np.maximum(np.abs(u[mask]), np.abs(v[mask]))
            weights = np.clip(np.cos(edge * (math.pi * 0.5)), 0.0, 1.0).astype(np.float32)
            weights = np.maximum(weights, 0.02)
        accum[mask] += arr[py, px] * weights[:, None]
        weight_sum[mask] += weights
        print_log(f"[panorama] perspective view projected: {name} yaw={yaw_degrees} coverage={int(mask.sum())} no_overlap={no_overlap}")

    if fallback is not None:
        fb = np.asarray(fallback.convert("RGB").resize((output_width, output_height), Image.BICUBIC), dtype=np.float32)
    else:
        fb = np.zeros_like(accum)
    valid = weight_sum > 1e-6
    out = fb.copy()
    out[valid] = accum[valid] / weight_sum[valid, None]
    missing = int((~valid).sum())
    if missing:
        print_log(f"[panorama] octagon projection filled missing pano pixels from fallback: count={missing}")
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")

def _extract_face_detail_rgba_with_rembg(face: Image.Image, *, name: str, progress_dir: str) -> Image.Image | None:
    """Extract mid-scene detail silhouettes from a generated perspective face.

    This is a color-only seam helper.  The extracted RGBA is projected over the
    stitched pano to break up hard quadrant boundaries.  Large sky/ground blobs
    are rejected so rembg cannot paste a whole square face back over the pano.
    """
    try:
        from rembg import remove  # type: ignore
    except Exception as exc:
        print_log(f"[panorama] face rembg detail extraction skipped; rembg unavailable: {exc}")
        return None

    try:
        src = face.convert("RGB")
        rgba = remove(src).convert("RGBA")
        arr = np.asarray(rgba, dtype=np.uint8).copy()
        alpha = arr[:, :, 3].astype(np.float32) / 255.0
        h, w = alpha.shape[:2]
        if h < 16 or w < 16:
            return None

        # Keep only the central/mid-ground band.  This avoids extracting the sky
        # as a giant shape and avoids dragging bottom/nadir fill into the pano.
        yy = (np.arange(h, dtype=np.float32)[:, None] + 0.5) / float(h)
        band = (yy > 0.18) & (yy < 0.82)
        alpha *= band.astype(np.float32)

        # Remove low-alpha haze and tiny rim noise.
        alpha = np.where(alpha > 0.18, alpha, 0.0).astype(np.float32)
        coverage = float((alpha > 0.05).mean())
        if coverage < 0.006:
            print_log(f"[panorama] face rembg detail rejected: name={name} coverage={coverage:.4f} too_small")
            return None
        if coverage > 0.42:
            print_log(f"[panorama] face rembg detail rejected: name={name} coverage={coverage:.4f} too_large")
            return None

        # Reject huge border-touching masks, which usually means rembg extracted
        # sky, floor, or a full-frame panel rather than useful detail islands.
        border = max(2, int(round(min(w, h) * 0.035)))
        border_alpha = np.concatenate([
            alpha[:border, :].ravel(), alpha[-border:, :].ravel(),
            alpha[:, :border].ravel(), alpha[:, -border:].ravel(),
        ])
        border_touch = float((border_alpha > 0.05).mean())
        if border_touch > 0.20:
            print_log(
                f"[panorama] face rembg detail rejected: name={name} coverage={coverage:.4f} border={border_touch:.4f}"
            )
            return None

        try:
            import cv2
            a8 = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
            kernel = np.ones((3, 3), np.uint8)
            a8 = cv2.morphologyEx(a8, cv2.MORPH_OPEN, kernel, iterations=1)
            a8 = cv2.dilate(a8, kernel, iterations=1)
            a8 = cv2.GaussianBlur(a8, (0, 0), 0.8)
            alpha = a8.astype(np.float32) / 255.0
        except Exception:
            alpha_img = Image.fromarray(np.clip(alpha * 255.0, 0, 255).astype(np.uint8), "L")
            alpha_img = alpha_img.filter(ImageFilter.GaussianBlur(radius=0.8))
            alpha = np.asarray(alpha_img, dtype=np.float32) / 255.0

        # Detail overlay should help seams, not dominate the pano.
        alpha = np.clip(alpha * 0.68, 0.0, 0.72)
        arr[:, :, 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
        out = Image.fromarray(arr, "RGBA")
        _save_image_path(out, os.path.join(progress_dir, f"{name}_rembg_detail_rgba.png"), quality=95)
        print_log(f"[panorama] face rembg detail accepted: name={name} coverage={coverage:.4f} border={border_touch:.4f}")
        return out
    except Exception as exc:
        print_log(f"[panorama] face rembg detail extraction failed: name={name} error={exc}")
        return None

def _project_rgba_views_over_equirectangular(
    base: Image.Image,
    rgba_views: list[tuple[str, float, Image.Image]],
    *,
    horizontal_fov_degrees: float,
    vertical_fov_degrees: float,
) -> Image.Image:
    """Project extracted RGBA face details back over an equirectangular pano."""
    if not rgba_views:
        return base.convert("RGB")

    out = np.asarray(base.convert("RGB"), dtype=np.float32).copy()
    output_height, output_width = out.shape[:2]
    xs = (np.arange(output_width, dtype=np.float32) + 0.5) / float(output_width)
    ys = (np.arange(output_height, dtype=np.float32) + 0.5) / float(output_height)
    xx, yy = np.meshgrid(xs, ys)
    longitude = xx * (2.0 * math.pi) - math.pi
    latitude = (0.5 - yy) * math.pi

    dx = np.cos(latitude) * np.sin(longitude)
    dy = np.sin(latitude)
    dz = np.cos(latitude) * np.cos(longitude)
    tan_h = math.tan(math.radians(horizontal_fov_degrees) * 0.5)
    tan_v = math.tan(math.radians(vertical_fov_degrees) * 0.5)

    for name, yaw_degrees, image in rgba_views:
        yaw = math.radians(yaw_degrees)
        forward = (math.sin(yaw), 0.0, math.cos(yaw))
        right = (math.cos(yaw), 0.0, -math.sin(yaw))
        z = dx * forward[0] + dz * forward[2]
        x = (dx * right[0] + dz * right[2]) / np.maximum(z, 1e-6)
        y = dy / np.maximum(z, 1e-6)
        u = x / tan_h
        v = -y / tan_v
        mask = (z > 0.0) & (np.abs(u) <= 1.0) & (np.abs(v) <= 1.0)
        if not np.any(mask):
            continue
        arr = np.asarray(image.convert("RGBA"), dtype=np.float32)
        h, w = arr.shape[:2]
        px = np.clip(((u[mask] + 1.0) * 0.5 * (w - 1)).astype(np.int32), 0, w - 1)
        py = np.clip(((v[mask] + 1.0) * 0.5 * (h - 1)).astype(np.int32), 0, h - 1)
        sample = arr[py, px]
        alpha = sample[:, 3:4] / 255.0
        if float(alpha.max(initial=0.0)) <= 0.001:
            continue
        # Avoid hard pasting at the cap edges.
        v_edge = np.abs(v[mask])
        edge_weight = np.clip(np.cos(v_edge * (math.pi * 0.5)), 0.0, 1.0).astype(np.float32)[:, None]
        alpha = np.clip(alpha * np.maximum(edge_weight, 0.20), 0.0, 0.72)
        target = out[mask]
        out[mask] = sample[:, :3] * alpha + target * (1.0 - alpha)
        print_log(f"[panorama] projected rembg face detail over pano: name={name} yaw={yaw_degrees}")

    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")

def _blend_cap_completion(pano: Image.Image, cap_image: Image.Image, cap_name: str) -> Image.Image:
    """Blend sky/ceiling and floor/ground completions into top/bottom pano bands."""
    base = np.asarray(pano.convert("RGB"), dtype=np.float32)
    h, w = base.shape[:2]
    cap_h = max(8, int(round(h * PANO_GENERATOR_CONFIG["panoCapFraction"])))
    cap_arr = np.asarray(cap_image.convert("RGB").resize((w, cap_h), Image.BICUBIC), dtype=np.float32)
    if cap_name == "top":
        ramp = np.linspace(1.0, 0.0, cap_h, dtype=np.float32)[:, None]
        ramp = np.clip(ramp ** 1.5, 0.0, 1.0)
        base[:cap_h, :, :] = cap_arr * ramp[:, :, None] + base[:cap_h, :, :] * (1.0 - ramp[:, :, None])
    else:
        ramp = np.linspace(0.0, 1.0, cap_h, dtype=np.float32)[:, None]
        ramp = np.clip(ramp ** 1.5, 0.0, 1.0)
        base[-cap_h:, :, :] = cap_arr * ramp[:, :, None] + base[-cap_h:, :, :] * (1.0 - ramp[:, :, None])
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB")

def _project_depth_views_to_equirectangular(
    depth_views: list[tuple[str, float, np.ndarray]],
    *,
    output_width: int,
    output_height: int,
    horizontal_fov_degrees: float = PANO_GENERATOR_CONFIG["octagonViewFovDegrees"],
    vertical_fov_degrees: float = PANO_GENERATOR_CONFIG["octagonVerticalFovDegrees"],
) -> tuple[np.ndarray, np.ndarray]:
    """Project overlapped perspective depth views into equirectangular pano space.

    Depth Anything V2 returns relative depth per perspective view, so each view is
    normalized to 0..1 before projection.  The important part for pano quality is
    that normalization and smoothing happen after all 110-degree overlapped views
    are accumulated in equirectangular space, not as hard cube faces.
    """
    xs = (np.arange(output_width, dtype=np.float32) + 0.5) / float(output_width)
    ys = (np.arange(output_height, dtype=np.float32) + 0.5) / float(output_height)
    xx, yy = np.meshgrid(xs, ys)
    longitude = xx * (2.0 * math.pi) - math.pi
    latitude = (0.5 - yy) * math.pi

    dx = np.cos(latitude) * np.sin(longitude)
    dy = np.sin(latitude)
    dz = np.cos(latitude) * np.cos(longitude)

    tan_h = math.tan(math.radians(horizontal_fov_degrees) * 0.5)
    tan_v = math.tan(math.radians(vertical_fov_degrees) * 0.5)
    accum = np.zeros((output_height, output_width), dtype=np.float32)
    weight_sum = np.zeros((output_height, output_width), dtype=np.float32)

    for name, yaw_degrees, depth in depth_views:
        depth01 = _normalize01(np.asarray(depth, dtype=np.float32))
        yaw = math.radians(yaw_degrees)
        forward = (math.sin(yaw), 0.0, math.cos(yaw))
        right = (math.cos(yaw), 0.0, -math.sin(yaw))
        z = dx * forward[0] + dz * forward[2]
        x = (dx * right[0] + dz * right[2]) / np.maximum(z, 1e-6)
        y = dy / np.maximum(z, 1e-6)
        u = x / tan_h
        v = -y / tan_v
        mask = (z > 0.0) & (np.abs(u) <= 1.0) & (np.abs(v) <= 1.0)
        if not np.any(mask):
            print_log(f"[panorama] depth octagon view contributed no pixels: {name}")
            continue
        h, w = depth01.shape[:2]
        px = np.clip(((u[mask] + 1.0) * 0.5 * (w - 1)).astype(np.int32), 0, w - 1)
        py = np.clip(((v[mask] + 1.0) * 0.5 * (h - 1)).astype(np.int32), 0, h - 1)
        edge = np.maximum(np.abs(u[mask]), np.abs(v[mask]))
        weights = np.clip(np.cos(edge * (math.pi * 0.5)), 0.0, 1.0).astype(np.float32)
        weights = np.maximum(weights, 0.02)
        accum[mask] += depth01[py, px] * weights
        weight_sum[mask] += weights
        print_log(f"[panorama] depth octagon view blended: {name} yaw={yaw_degrees} coverage={int(mask.sum())}")

    out = np.zeros((output_height, output_width), dtype=np.float32)
    valid = weight_sum > 1e-6
    out[valid] = accum[valid] / weight_sum[valid]
    if np.any(valid):
        fill_value = float(np.median(out[valid]))
    else:
        fill_value = 0.0
    out[~valid] = fill_value
    missing = int((~valid).sum())
    if missing:
        print_log(f"[panorama] depth octagon projection filled missing pano pixels with median: count={missing}")
    return out.astype(np.float32), valid

def _blend_cap_depth(pano_depth: np.ndarray, cap_depth: np.ndarray, cap_name: str) -> np.ndarray:
    """Blend top/bottom cap depth into equirectangular depth bands."""
    base = np.asarray(pano_depth, dtype=np.float32).copy()
    h, w = base.shape[:2]
    cap_h = max(8, int(round(h * PANO_GENERATOR_CONFIG["panoCapFraction"])))
    cap01 = _normalize01(np.asarray(cap_depth, dtype=np.float32))
    cap_img = Image.fromarray(cap01, mode="F").resize((w, cap_h), Image.BICUBIC)
    cap_arr = np.asarray(cap_img, dtype=np.float32)
    if cap_name == "top":
        ramp = np.linspace(1.0, 0.0, cap_h, dtype=np.float32)[:, None]
        ramp = np.clip(ramp ** 1.5, 0.0, 1.0)
        base[:cap_h, :] = cap_arr * ramp + base[:cap_h, :] * (1.0 - ramp)
    else:
        ramp = np.linspace(0.0, 1.0, cap_h, dtype=np.float32)[:, None]
        ramp = np.clip(ramp ** 1.5, 0.0, 1.0)
        base[-cap_h:, :] = cap_arr * ramp + base[-cap_h:, :] * (1.0 - ramp)
    return base.astype(np.float32)

def generate_depth_for_octagon_panorama(
    views: list[tuple[str, float, Image.Image]],
    caps: list[tuple[str, Image.Image]],
    request: Any,
    *,
    face_size: int,
    output_width: int,
    output_height: int,
) -> dict[str, Any]:
    """Infer depth on each 110-degree octagon view and blend in pano space."""
    progress_dir = _progress_dir()
    depth_views: list[tuple[str, float, np.ndarray]] = []
    depth_info: dict[str, str] = {}

    for name, yaw_degrees, image in views:
        print_log(f"[panorama] generating depth for octagon view: name={name} yaw={yaw_degrees}")
        depth, info = infer_depth_anything(image.convert("RGB"), request)
        if depth is None:
            print_log(f"[panorama] depth skipped for octagon view: name={name}")
            continue
        depth_img = Image.fromarray(np.asarray(depth, dtype=np.float32), mode="F").resize((face_size, face_size), Image.BICUBIC)
        depth_arr = np.asarray(depth_img, dtype=np.float32)
        depth_views.append((name, yaw_degrees, depth_arr))
        if not depth_info:
            depth_info = dict(info)
        saved = save_depth_bundle(depth_arr, os.path.join(progress_dir, f"panorama_depth_{name}"))
        print_log(f"[panorama] depth octagon view saved: name={name} preview={saved.get('preview_jpg','')}")

    if not depth_views:
        print_log("[panorama] octagon depth generation skipped; no perspective depth views succeeded")
        return {}

    equirect_raw, valid_mask = _project_depth_views_to_equirectangular(
        depth_views,
        output_width=output_width,
        output_height=output_height,
        horizontal_fov_degrees=PANO_GENERATOR_CONFIG["octagonViewFovDegrees"],
        vertical_fov_degrees=PANO_GENERATOR_CONFIG["octagonVerticalFovDegrees"],
    )

    cap_depths: list[str] = []
    for cap_name, cap_image in caps:
        print_log(f"[panorama] generating depth for cap completion: cap={cap_name}")
        cap_depth, cap_info = infer_depth_anything(cap_image.convert("RGB"), request)
        if cap_depth is None:
            print_log(f"[panorama] cap depth skipped: cap={cap_name}")
            continue
        cap_img = Image.fromarray(np.asarray(cap_depth, dtype=np.float32), mode="F").resize((face_size, face_size), Image.BICUBIC)
        cap_arr = np.asarray(cap_img, dtype=np.float32)
        equirect_raw = _blend_cap_depth(equirect_raw, cap_arr, cap_name)
        saved = save_depth_bundle(cap_arr, os.path.join(progress_dir, f"panorama_depth_cap_{cap_name}"))
        cap_depths.append(cap_name)
        if not depth_info:
            depth_info = dict(cap_info)
        print_log(f"[panorama] cap depth saved/blended: cap={cap_name} preview={saved.get('preview_jpg','')}")

    equirect_raw = _normalize01(equirect_raw)
    equirect_smooth = smooth_equirect_depth(equirect_raw)
    raw_saved = save_depth_bundle(equirect_raw, os.path.join(progress_dir, "panorama_depth_equirect_raw"))
    smooth_saved = save_depth_bundle(equirect_smooth, os.path.join(progress_dir, "panorama_depth_equirect_smooth"))
    manifest = {
        "raw": raw_saved,
        "smooth": smooth_saved,
        "depth_source": "octagon_perspective_views_projected_to_equirectangular",
        "view_count": len(depth_views),
        "yaw_step_degrees": PANO_GENERATOR_CONFIG["octagonYawStepDegrees"],
        "horizontal_fov_degrees": PANO_GENERATOR_CONFIG["octagonViewFovDegrees"],
        "vertical_fov_degrees": PANO_GENERATOR_CONFIG["octagonVerticalFovDegrees"],
        "cap_depths": cap_depths,
        "valid_projected_pixels": int(valid_mask.sum()),
        "total_pixels": int(output_width * output_height),
        "depth_encoder": depth_info.get("encoder", ""),
        "depth_checkpoint": depth_info.get("checkpoint", ""),
        "depth_convention": "relative_depth_or_disparity; normalized and blended after pano-space projection; higher values treated as nearer unless client overrides",
        "controlnet_ready": True,
    }
    save_manifest(os.path.join(progress_dir, "panorama_depth_manifest.json"), manifest)
    print_log(
        f"[panorama] octagon projected equirect depth saved: "
        f"views={len(depth_views)} caps={cap_depths} raw={raw_saved.get('float32_tiff','')} smooth={smooth_saved.get('preview_jpg','')}"
    )
    return manifest


def _resolve_workflow_resource_path(relative_or_absolute: str) -> str:
    """Resolve a workflow/model asset from installed CinterForge DLC data.

    The ControlNet model is local installed data.  Do not use Hugging Face repo
    IDs as file paths and do not depend on network/cache fetches.  For DLC assets,
    pass a DLC-relative path to cinterforgeDLCAssetPath(), which resolves to the
    app's Builds/DLC location.
    """
    value = str(relative_or_absolute or "").strip()
    if not value:
        return ""

    # Absolute path escape hatch for local/dev overrides.
    if os.path.isabs(value) and os.path.exists(value):
        return os.path.realpath(value)

    candidates: list[str] = []
    try:
        candidates.append(cinterforgeDLCAssetPath(value))
    except Exception as exc:
        print_log(f"[panorama] cinterforgeDLCAssetPath failed for {value}: {exc}")

    # Dev fallback only: if someone passed a path relative to cwd during testing.
    try:
        candidates.append(os.path.realpath(value))
    except Exception:
        pass

    # Last-resort legacy resource lookup.  This is not the preferred model path.
    try:
        candidates.append(resource_path(value))
    except Exception:
        pass

    for candidate in candidates:
        try:
            if candidate and os.path.exists(candidate):
                return os.path.realpath(candidate)
        except Exception:
            pass

    print_log(f"[panorama] WARNING: local DLC workflow resource not found: {value}")
    return value

def _final_depth_controlnet_local_path() -> str:
    return _resolve_workflow_resource_path(PANO_GENERATOR_CONFIG["panoFinalDepthControlNetLocalPath"])

def _workflow_int(request: Any, key: str, default: int) -> int:
    raw = ((getattr(request, "extra", None) or {}).get("workflow_raw") or {})
    try:
        return int(float(raw.get(key) or default))
    except Exception:
        return default

def _clone_request_for_img2img(
    request: Any,
    image_request_cls: type,
    *,
    prompt: str,
    negative_prompt: str,
    steps: int,
    seed: int,
    width: int,
    height: int,
    source_image_path: str,
    source_strength: float,
    callback_on_step_end: Callable | None = None,
) -> Any:
    """Create an image request using the existing SDXL base model contract."""
    return image_request_cls(
        prompt=prompt,
        negative_prompt=negative_prompt,
        steps=steps,
        seed=seed,
        width=width,
        height=height,
        match_amount=getattr(request, "match_amount", 1.0),
        style_description="",
        source_image_path=source_image_path,
        source_strength=source_strength,
        model_id=getattr(request, "model_id", ""),
        model_name=getattr(request, "model_name", ""),
        model_runtime=getattr(request, "model_runtime", ""),
        model_family=getattr(request, "model_family", ""),
        model_path=getattr(request, "model_path", ""),
        model_file_path=getattr(request, "model_file_path", ""),
        model_onnx_path=getattr(request, "model_onnx_path", ""),
        model_baked_diffusers_path=getattr(request, "model_baked_diffusers_path", ""),
        model_lora_path="",
        model_base_path=getattr(request, "model_base_path", ""),
        callback_on_step_end=callback_on_step_end,
        selected_model=getattr(request, "selected_model", None),
        extra={},
    )

def _make_text_front(request: Any, image_runtime_factory: Callable[[], Any], image_request_cls: type) -> Image.Image:
    prompt = (
        str(getattr(request, "prompt", "") or "")
        + ", seamless continuation of the same world, same art style as the front image, same color palette, same lighting, same rendering medium, new surrounding view, coherent environment detail, no duplicate central subject"
    ).strip(" ,")
    negative = (
        str(getattr(request, "negative_prompt", "") or "")
        + ", different art style, different medium, mismatched lighting, abstract blocks, glass artifacts, collage, frame, border, duplicate central subject, copied front view, text, watermark, blurry"
    ).strip(" ,")

    # Text-to-pano has no source. Use the normal selected base model contract.
    text_request = image_request_cls(
        prompt=prompt,
        negative_prompt=negative,
        steps=max(PANO_GENERATOR_CONFIG["finalMinSteps"], min(PANO_GENERATOR_CONFIG["nonFrontFaceSteps"], int(getattr(request, "steps", 20) or 20))),
        seed=int(getattr(request, "seed", 0) or 0),
        width=PANO_GENERATOR_CONFIG["defaultFaceSize"],
        height=PANO_GENERATOR_CONFIG["defaultFaceSize"],
        match_amount=getattr(request, "match_amount", 1.0),
        style_description="",
        source_image_path="",
        source_strength=0.0,
        model_id=getattr(request, "model_id", ""),
        model_name=getattr(request, "model_name", ""),
        model_runtime=getattr(request, "model_runtime", ""),
        model_family=getattr(request, "model_family", ""),
        model_path=getattr(request, "model_path", ""),
        model_file_path=getattr(request, "model_file_path", ""),
        model_onnx_path=getattr(request, "model_onnx_path", ""),
        model_baked_diffusers_path=getattr(request, "model_baked_diffusers_path", ""),
        model_lora_path="",
        model_base_path=getattr(request, "model_base_path", ""),
        callback_on_step_end=_make_sd_progress_callback("text_front", every=1),
        selected_model=getattr(request, "selected_model", None),
        extra={},
    )
    return image_runtime_factory().generate(text_request).convert("RGB")

def _shadowbox_root(progress_dir: str) -> str:
    path = os.path.join(progress_dir, "shadowbox")
    os.makedirs(path, exist_ok=True)
    return path

def _shadowbox_composite_dir(progress_dir: str) -> str:
    path = os.path.join(_shadowbox_root(progress_dir), "composite")
    os.makedirs(path, exist_ok=True)
    return path

def _shadowbox_panorama_dir(progress_dir: str) -> str:
    path = os.path.join(_shadowbox_root(progress_dir), "panorama")
    os.makedirs(path, exist_ok=True)
    return path

def _load_json_dict(path: str) -> dict[str, Any]:
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                return loaded
    except Exception as exc:
        print_log(f"[panorama] failed to load json manifest {path}: {exc}")
    return {}

def _manifest_relative_path(path: str, manifest_path: str) -> str:
    """Return a JSON/HTML/glTF-style path relative to the manifest file."""
    if not path:
        return path
    text = str(path)
    # Preserve URLs and already-relative references.
    if "://" in text or text.startswith("data:") or not os.path.isabs(text):
        return text.replace(os.sep, "/")
    try:
        base_dir = os.path.dirname(os.path.abspath(manifest_path))
        return os.path.relpath(os.path.abspath(text), base_dir).replace(os.sep, "/")
    except Exception:
        return text.replace(os.sep, "/")

def _manifest_make_relative(value: Any, manifest_path: str) -> Any:
    """Recursively rewrite absolute filesystem paths relative to manifest_path."""
    if isinstance(value, dict):
        return {k: _manifest_make_relative(v, manifest_path) for k, v in value.items()}
    if isinstance(value, list):
        return [_manifest_make_relative(v, manifest_path) for v in value]
    if isinstance(value, str):
        return _manifest_relative_path(value, manifest_path)
    return value

def _rewrite_manifest_paths(value: Any, path_map: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {k: _rewrite_manifest_paths(v, path_map) for k, v in value.items()}
    if isinstance(value, list):
        return [_rewrite_manifest_paths(v, path_map) for v in value]
    if isinstance(value, str):
        return path_map.get(value, value)
    return value

def _move_shadowbox_file(src: str, dst_dir: str, path_map: dict[str, str]) -> str:
    if not src or not os.path.isfile(src):
        return ""
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, os.path.basename(src))
    if os.path.abspath(src) == os.path.abspath(dst):
        path_map[src] = dst
        return dst
    try:
        if os.path.isfile(dst):
            os.remove(dst)
        shutil.move(src, dst)
        path_map[src] = dst
        print_log(f"[panorama] shadowbox organized asset: {src} -> {dst}")
        return dst
    except Exception as exc:
        print_log(f"[panorama] shadowbox asset organize failed: {src} -> {dst}: {exc}")
        return ""

def _organize_shadowbox_composite_assets(progress_dir: str) -> None:
    """Move front-view/shadowbox composite/source assets into shadowbox/composite.

    The manifest remains at shadowbox/shadowbox_manifest.json, but all paths are
    rewritten so clients can load the organized layout. Panorama assets are kept
    in shadowbox/panorama by the pano save/copy helpers below.
    """
    shadowbox_dir = _shadowbox_root(progress_dir)
    composite_dir = _shadowbox_composite_dir(progress_dir)
    composite_layers_dir = os.path.join(composite_dir, "layers")
    os.makedirs(composite_layers_dir, exist_ok=True)
    path_map: dict[str, str] = {}

    manifest_path = os.path.join(shadowbox_dir, "shadowbox_manifest.json")
    manifest = _load_json_dict(manifest_path)

    root_names = (
        "shadowbox_source_original.jpg",
        "shadowbox_background.png",
        "shadowbox_foreground_rgba.png",
        "shadowbox_foreground_mask.png",
        "shadowbox_depth_uint16.png",
        "shadowbox_depth_preview.jpg",
    )
    for name in root_names:
        _move_shadowbox_file(os.path.join(shadowbox_dir, name), composite_dir, path_map)

    # TIFFs are useful as internal/debug artifacts, but not needed in the final
    # shadowbox package.  Remove stale copies from prior organized runs.
    for stale in (
        os.path.join(shadowbox_dir, "shadowbox_depth_float32.tiff"),
        os.path.join(composite_dir, "shadowbox_depth_float32.tiff"),
    ):
        try:
            if os.path.isfile(stale):
                os.remove(stale)
                print_log(f"[panorama] removed stale shadowbox composite TIFF: {stale}")
        except Exception as exc:
            print_log(f"[panorama] failed to remove stale shadowbox composite TIFF: {stale} error={exc}")

    layers_dir = os.path.join(shadowbox_dir, "layers")
    if os.path.isdir(layers_dir):
        for name in sorted(os.listdir(layers_dir)):
            _move_shadowbox_file(os.path.join(layers_dir, name), composite_layers_dir, path_map)
        try:
            if not os.listdir(layers_dir):
                os.rmdir(layers_dir)
        except Exception:
            pass

    if manifest:
        manifest = _rewrite_manifest_paths(manifest, path_map)
        manifest["composite_assets_dir"] = composite_dir
        manifest["composite_layers_dir"] = composite_layers_dir
        manifest["panorama_assets_dir"] = _shadowbox_panorama_dir(progress_dir)
        manifest["folder_layout"] = {
            "composite": "front view/card composite shadowbox assets and depth layers",
            "panorama": "background panorama color/depth assets",
        }
        manifest = _manifest_make_relative(manifest, manifest_path)
        save_manifest(manifest_path, manifest)
        print_log(f"[panorama] shadowbox manifest rewritten with JSON-relative paths: {manifest_path}")

def _save_panorama_background_to_shadowbox(final_image: Image.Image, final_path: str, progress_dir: str) -> str:
    """Copy the completed pano into shadowbox/panorama as its background asset."""
    shadowbox_dir = _shadowbox_root(progress_dir)
    panorama_dir = _shadowbox_panorama_dir(progress_dir)
    background_path = os.path.join(panorama_dir, "panorama_background.jpg")
    try:
        final_image.convert("RGB").save(background_path, quality=96)
        print_log(f"[panorama] shadowbox panorama background saved: {background_path}")
    except Exception as exc:
        print_log(f"[panorama] failed to save shadowbox pano background from image; trying final path: {exc}")
        try:
            Image.open(final_path).convert("RGB").save(background_path, quality=96)
            print_log(f"[panorama] shadowbox panorama background saved from final path: {background_path}")
        except Exception as inner:
            print_log(f"[panorama] shadowbox panorama background save failed: final_path={final_path} error={inner}")
            return ""

    # Remove stale TIFF copies from previous runs, if present.
    for stale_name in ("panorama_depth_float32_tiff.tiff", "panorama_depth_float32_tiff.tif"):
        stale = os.path.join(panorama_dir, stale_name)
        try:
            if os.path.isfile(stale):
                os.remove(stale)
                print_log(f"[panorama] removed stale shadowbox panorama TIFF: {stale}")
        except Exception as exc:
            print_log(f"[panorama] failed to remove stale shadowbox panorama TIFF: {stale} error={exc}")

    manifest_path = os.path.join(shadowbox_dir, "shadowbox_manifest.json")
    try:
        manifest = _load_json_dict(manifest_path)
        manifest["panorama_assets_dir"] = panorama_dir
        manifest["panorama_background"] = background_path
        manifest["panorama_background_role"] = "background behind floating shadowbox/card"
        manifest = _manifest_make_relative(manifest, manifest_path)
        save_manifest(manifest_path, manifest)
        print_log(f"[panorama] shadowbox manifest updated with pano background using JSON-relative paths: {manifest_path}")
    except Exception as exc:
        print_log(f"[panorama] shadowbox manifest pano background update failed: {exc}")

    return background_path

def _save_pano_generator_config_to_shadowbox(progress_dir: str) -> str:
    """Write the exact merged GeneratePano settings used for this run.

    This is a reproducibility record for the pano background.  It belongs with
    the pano assets, not Progress root, because clients consuming the shadowbox
    package need to know which generator parameters produced the background.
    """
    shadowbox_dir = _shadowbox_root(progress_dir)
    panorama_dir = _shadowbox_panorama_dir(progress_dir)
    config_path = os.path.join(panorama_dir, "GeneratePano.used.json")
    manifest_path = os.path.join(shadowbox_dir, "shadowbox_manifest.json")

    try:
        os.makedirs(panorama_dir, exist_ok=True)
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(PANO_GENERATOR_CONFIG, f, indent=4, sort_keys=True)
            f.write("\n")
        print_log(f"[panorama] pano generator settings used saved: {config_path}")
    except Exception as exc:
        print_log(f"[panorama] pano generator settings save failed: path={config_path} error={exc}")
        return ""

    try:
        manifest = _load_json_dict(manifest_path)
        manifest["panorama_assets_dir"] = panorama_dir
        manifest["panorama_generator_config_used"] = config_path
        manifest["panorama_generator_config_role"] = "exact merged GeneratePano settings used to generate this panorama background"
        manifest = _manifest_make_relative(manifest, manifest_path)
        save_manifest(manifest_path, manifest)
        print_log(f"[panorama] shadowbox manifest updated with pano generator settings: {manifest_path}")
    except Exception as exc:
        print_log(f"[panorama] shadowbox manifest generator settings update failed: {exc}")

    return config_path



def _asset_record(path: str, *, role: str, manifest_path: str) -> dict[str, Any]:
    """Return a JSON-safe asset record for frontend/card-save handoff."""
    try:
        size_bytes = os.path.getsize(path) if path and os.path.isfile(path) else 0
    except Exception:
        size_bytes = 0
    return {
        "path": _manifest_relative_path(path, manifest_path),
        "absolutePath": path,
        "name": os.path.basename(path),
        "role": role,
        "sizeBytes": int(size_bytes),
    }


def _collect_files_by_patterns(root: str, patterns: tuple[str, ...]) -> list[str]:
    """Collect files matching simple fnmatch-style patterns under root."""
    if not root or not os.path.isdir(root):
        return []
    try:
        import fnmatch
        found: list[str] = []
        for base, _dirs, files in os.walk(root):
            for name in files:
                lower = name.lower()
                if any(fnmatch.fnmatch(lower, pattern.lower()) for pattern in patterns):
                    found.append(os.path.join(base, name))
        return sorted(set(found))
    except Exception as exc:
        print_log(f"[panorama] asset pattern collection failed: root={root} error={exc}")
        return []


def _collect_shadowbox_panorama_asset_list(
    progress_dir: str,
    *,
    extra_paths: list[str] | None = None,
    manifest_path: str | None = None,
) -> list[dict[str, Any]]:
    """Build the asset list that the backend save path should pack into the card.

    This deliberately includes the pano color/depth/settings sidecars plus common
    generated-world artifacts such as maps, map depth maps, .mcworld packages,
    world JSON, and POI JSON when they are present in the same progress/shadowbox
    package.  The save path treats this as an opaque list of files to include; the frontend should only pass lightweight metadata.
    """
    shadowbox_dir = _shadowbox_root(progress_dir)
    panorama_dir = _shadowbox_panorama_dir(progress_dir)
    manifest = manifest_path or os.path.join(shadowbox_dir, "shadowbox_manifest.json")

    role_patterns: list[tuple[str, tuple[str, ...], str]] = [
        (panorama_dir, ("*",), "shadowbox_panorama_asset"),
        (progress_dir, ("*.mcworld", "*world*.json", "*poi*.json"), "world_asset"),
        (progress_dir, ("*map*.png", "*map*.jpg", "*map*.jpeg", "*map*.json"), "map_asset"),
        (progress_dir, ("*depth*.png", "*depth*.jpg", "*depth*.jpeg", "*depth*.tif", "*depth*.tiff", "*depth*.npy"), "depth_asset"),
    ]

    records: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(path: str, role: str) -> None:
        if not path:
            return
        try:
            real = os.path.realpath(path)
        except Exception:
            real = path
        if real in seen or not os.path.isfile(real):
            return
        seen.add(real)
        records.append(_asset_record(real, role=role, manifest_path=manifest))

    for path in extra_paths or []:
        add(path, "explicit_handoff_asset")

    for root, patterns, role in role_patterns:
        for path in _collect_files_by_patterns(root, patterns):
            add(path, role)

    print_log(f"[panorama] backend asset list collected: count={len(records)} root={progress_dir}")
    return records


def _write_shadowbox_panorama_asset_list(progress_dir: str, assets: list[dict[str, Any]]) -> str:
    """Write the backend/card-save asset list next to pano assets and manifest it."""
    shadowbox_dir = _shadowbox_root(progress_dir)
    panorama_dir = _shadowbox_panorama_dir(progress_dir)
    manifest_path = os.path.join(shadowbox_dir, "shadowbox_manifest.json")
    asset_list_path = os.path.join(panorama_dir, "panorama_asset_list.json")
    try:
        os.makedirs(panorama_dir, exist_ok=True)
        with open(asset_list_path, "w", encoding="utf-8") as f:
            json.dump({"assets": assets}, f, indent=4, sort_keys=True)
            f.write("\n")
        print_log(f"[panorama] backend asset list saved: {asset_list_path}")
    except Exception as exc:
        print_log(f"[panorama] backend asset list save failed: path={asset_list_path} error={exc}")
        return ""

    try:
        manifest = _load_json_dict(manifest_path)
        manifest["panorama_assets_dir"] = panorama_dir
        manifest["panorama_asset_list"] = asset_list_path
        manifest["panorama_assets"] = assets
        manifest["panorama_asset_list_role"] = "all generated pano/world assets that the backend save path should pack into the card"
        manifest = _manifest_make_relative(manifest, manifest_path)
        save_manifest(manifest_path, manifest)
        print_log(f"[panorama] shadowbox manifest updated with backend asset list: {manifest_path}")
    except Exception as exc:
        print_log(f"[panorama] shadowbox manifest asset-list update failed: {exc}")

    return asset_list_path

def _copy_panorama_depth_to_shadowbox(depth_manifest: dict[str, Any] | None, progress_dir: str) -> dict[str, str]:
    """Copy final pano depth sidecars into shadowbox/panorama for app handoff."""
    copied: dict[str, str] = {}
    if not isinstance(depth_manifest, dict):
        return copied
    shadowbox_dir = _shadowbox_root(progress_dir)
    panorama_dir = _shadowbox_panorama_dir(progress_dir)

    smooth = depth_manifest.get("smooth") if isinstance(depth_manifest.get("smooth"), dict) else {}
    raw = depth_manifest.get("raw") if isinstance(depth_manifest.get("raw"), dict) else {}
    # Keep final shadowbox handoff lightweight: no TIFF sidecars in shadowbox.
    # The progress folder may still keep TIFFs for internal/debug use, but the
    # packaged shadowbox folder uses PNG/JPG only.
    candidates = {
        "panorama_depth_uint16_png": smooth.get("uint16_png") or raw.get("uint16_png"),
        "panorama_depth_preview_jpg": smooth.get("preview_jpg") or raw.get("preview_jpg"),
    }
    for key, src in candidates.items():
        if not src or not os.path.isfile(str(src)):
            print_log(f"[panorama] shadowbox depth copy skipped: key={key} missing source={src}")
            continue
        ext = os.path.splitext(str(src))[1] or ".dat"
        dst = os.path.join(panorama_dir, key + ext)
        try:
            shutil.copy2(str(src), dst)
            copied[key] = dst
            print_log(f"[panorama] shadowbox panorama depth copied: {key} -> {dst}")
        except Exception as exc:
            print_log(f"[panorama] shadowbox panorama depth copy failed: key={key} src={src} error={exc}")

    manifest_path = os.path.join(shadowbox_dir, "shadowbox_manifest.json")
    try:
        manifest = _load_json_dict(manifest_path)
        manifest["panorama_assets_dir"] = panorama_dir
        manifest["panorama_depth"] = copied
        manifest["panorama_depth_role"] = "background pano depth for floating shadowbox/card composition"
        manifest = _manifest_make_relative(manifest, manifest_path)
        save_manifest(manifest_path, manifest)
        print_log(f"[panorama] shadowbox manifest updated with pano depth using JSON-relative paths: {manifest_path}")
    except Exception as exc:
        print_log(f"[panorama] shadowbox manifest pano depth update failed: {exc}")
    return copied

def _regenerate_final_panorama_depth_from_final_color(
    final_image: Image.Image,
    request: Any,
    progress_dir: str,
    fallback_manifest: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Run Depth Anything on the completed pano image and make it the handoff depth.

    The synthetic/projected depth is useful as a scaffold/debug artifact, but the
    final SD/img2img pass changes the pixels.  For the app handoff, the final
    color pano should be the source of truth.  We normalize the model output to
    the existing convention: higher values are nearer; sky/far stays dark.
    """
    try:
        print_log("[panorama] regenerating final pano depth from panorama_final color image")
        depth, info = infer_depth_anything(final_image.convert("RGB"), request)
        if depth is None:
            print_log("[panorama] final pano Depth Anything unavailable; keeping projected/synthetic depth manifest")
            return fallback_manifest

        depth01 = _normalize01(np.asarray(depth, dtype=np.float32))
        h, w = depth01.shape[:2]
        if h <= 1 or w <= 1:
            print_log("[panorama] final pano depth had invalid shape; keeping projected/synthetic depth manifest")
            return fallback_manifest

        # Enforce near-is-high without hard-coding model polarity.  In this pano
        # layout the top band is usually sky/far and the bottom band is usually
        # ground/near.  If the model returns the inverse, flip it once.
        top_med = float(np.nanmedian(depth01[:max(1, h // 5), :]))
        bottom_med = float(np.nanmedian(depth01[int(h * 0.72):, :]))
        if np.isfinite(top_med) and np.isfinite(bottom_med) and bottom_med < top_med:
            depth01 = 1.0 - depth01
            print_log(
                f"[panorama] final pano depth polarity flipped: top_med={top_med:.4f} bottom_med={bottom_med:.4f}"
            )
        else:
            print_log(
                f"[panorama] final pano depth polarity kept: top_med={top_med:.4f} bottom_med={bottom_med:.4f}"
            )

        # Do not let all-sky/fog dominate the dynamic range.  Keep top/sky dark,
        # preserve the model's terrain detail, and only nudge the nadir/floor
        # toward near so pano viewers don't see a dead hole looking down.
        yy = (np.arange(h, dtype=np.float32)[:, None] + 0.5) / float(h)
        sky_far = np.clip((0.42 - yy) / 0.24, 0.0, 1.0)
        depth01 = depth01 * (1.0 - 0.80 * sky_far)
        floor_near = np.clip((yy - 0.76) / 0.24, 0.0, 1.0)
        depth01 = np.maximum(depth01, floor_near * 0.72)
        depth01 = np.clip(depth01, 0.0, 1.0).astype(np.float32)
        depth01 = _wrap_blend_equirect_depth(depth01, band_fraction=0.055)

        raw_saved = save_depth_bundle(depth01, os.path.join(progress_dir, "panorama_depth_final_from_color_raw"))
        # The old smooth pass was too destructive for the generated terrain.
        # Use only a tiny bilateral/blur for the handoff preview and PNG.
        try:
            import cv2
            smooth_depth = cv2.bilateralFilter(depth01.astype(np.float32), d=5, sigmaColor=0.035, sigmaSpace=5)
        except Exception:
            smooth_depth = np.asarray(Image.fromarray(depth01, mode="F").filter(ImageFilter.GaussianBlur(radius=0.55)), dtype=np.float32)
        smooth_depth = _wrap_blend_equirect_depth(np.clip(smooth_depth, 0.0, 1.0), band_fraction=0.055)
        smooth_saved = save_depth_bundle(smooth_depth, os.path.join(progress_dir, "panorama_depth_final_from_color"))

        manifest = {
            "depth_source": "final_panorama_depth_anything_v2_from_repaired_final_color",
            "depth_info": info,
            "raw": raw_saved,
            "smooth": smooth_saved,
            "synthetic_projected_scaffold": fallback_manifest,
            "depth_convention": "final pano depth regenerated after final repair from panorama_final.jpg; higher values are nearer; sky/far is dark; bottom/nadir nudged near; projected terrain depth retained only as scaffold/debug",
        }
        save_manifest(os.path.join(progress_dir, "panorama_depth_manifest.json"), manifest)
        print_log("[panorama] final pano depth regenerated from final color and saved")
        return manifest
    except Exception as exc:
        print_log(f"[panorama] final pano depth regeneration failed; keeping projected/synthetic depth manifest: {exc}")
        return fallback_manifest

def _export_inspection_bundles_up_front(derived_assets: DerivedAssets | None, front: Image.Image) -> None:
    """Write fast inspectable non-HEIC assets before slow pano rendering begins.

    HEIC/HEIF authoring is intentionally omitted from the Python workflow.
    The iOS app owns final Apple-compatible HEIC/depth container creation.
    """
    if derived_assets is None:
        return
    try:
        from cinter.ai.CinterShadowBoxWorkflow import build_shadowbox_bundle
        manifest = build_shadowbox_bundle(derived_assets)
        _organize_shadowbox_composite_assets(_progress_dir())
        if isinstance(manifest, dict):
            print_log(f"[panorama] upfront shadowbox bundle manifest: {manifest.get('manifest_path','')}")
        else:
            print_log("[panorama] upfront shadowbox bundle exported")
    except Exception as exc:
        print_log(f"[panorama] upfront shadowbox bundle export skipped/failed: {exc}")
    print_log("[panorama] upfront HEIC export skipped: handled by iOS app; Python writes color/depth/mask sidecars only")

# Terrain-heightfield panorama seed pipeline.
# Constants are declared in the named workflow constants block near the top.

def _rgb_tuple(arr: np.ndarray) -> tuple[int, int, int]:
    a = np.asarray(arr, dtype=np.float32)
    if a.ndim == 1:
        return tuple(int(np.clip(round(float(v)), 0, 255)) for v in a[:3])  # type: ignore[return-value]
    return _rgb_tuple(np.nanmean(a.reshape(-1, a.shape[-1]), axis=0))

def _load_background_for_terrain(front: Image.Image, assets: DerivedAssets | None) -> Image.Image:
    if assets is not None and assets.background_rgb and os.path.isfile(assets.background_rgb):
        return ImageOps.exif_transpose(Image.open(assets.background_rgb)).convert("RGB")
    return ImageOps.exif_transpose(front).convert("RGB")

def _terrain_palette_and_noise(front: Image.Image, assets: DerivedAssets | None) -> dict[str, Any]:
    """Derive palette/noise from non-foreground lower background pixels."""
    bg = _load_background_for_terrain(front, assets).resize(front.size, Image.LANCZOS).convert("RGB")
    arr = np.asarray(bg, dtype=np.float32)
    h, w = arr.shape[:2]
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    ground_mask = np.repeat(yy >= 0.50, w, axis=1)
    sky_mask = np.repeat(yy <= 0.42, w, axis=1)

    if assets is not None and assets.foreground_mask and os.path.isfile(assets.foreground_mask):
        try:
            fg = np.asarray(Image.open(assets.foreground_mask).convert("L").resize((w, h), Image.LANCZOS), dtype=np.uint8)
            non_fg = fg < 24
            ground_mask &= non_fg
            sky_mask &= non_fg
            _save_progress_image(Image.fromarray((non_fg.astype(np.uint8) * 255), "L"), "panorama_terrain_non_foreground_mask.jpg")
        except Exception as exc:
            print_log(f"[panorama] terrain palette foreground-mask read failed: {exc}")

    ground_pixels = arr[ground_mask]
    if ground_pixels.shape[0] < 64:
        ground_pixels = arr.reshape(-1, 3)
    sky_pixels = arr[sky_mask]
    if sky_pixels.shape[0] < 64:
        sky_pixels = arr[: max(1, h // 3), :, :].reshape(-1, 3)

    lum_ground = (ground_pixels[:, 0] * 0.2126 + ground_pixels[:, 1] * 0.7152 + ground_pixels[:, 2] * 0.0722)
    order = np.argsort(lum_ground)
    sorted_ground = ground_pixels[order]
    n = max(1, sorted_ground.shape[0])
    ground_dark = _rgb_tuple(sorted_ground[max(0, int(n * 0.18) - 1)])
    ground_mid = _rgb_tuple(sorted_ground[max(0, int(n * 0.55) - 1)])
    ground_light = _rgb_tuple(sorted_ground[max(0, int(n * 0.86) - 1)])

    lum_sky = (sky_pixels[:, 0] * 0.2126 + sky_pixels[:, 1] * 0.7152 + sky_pixels[:, 2] * 0.0722)
    sky_order = np.argsort(lum_sky)
    sorted_sky = sky_pixels[sky_order]
    sn = max(1, sorted_sky.shape[0])
    sky_top = _rgb_tuple(sorted_sky[max(0, int(sn * 0.68) - 1)])
    sky_horizon = _rgb_tuple(sorted_sky[max(0, int(sn * 0.45) - 1)])

    # Noise level mixes color texture and lower-frame depth variation.  Flat
    # ground stays broad/smooth; rocky/noisy ground becomes higher relief.
    color_noise = float(np.clip(np.std(lum_ground) / 64.0, 0.08, 1.0))
    depth_noise = 0.0
    if assets is not None:
        depth = load_depth_array(assets.depth_float32_npy or assets.depth_float32_tiff)
        if depth is not None:
            try:
                d = np.asarray(Image.fromarray(depth.astype(np.float32), mode="F").resize((w, h), Image.BICUBIC), dtype=np.float32)
                finite = np.isfinite(d) & ground_mask
                if finite.any():
                    vals = d[finite]
                    vals = vals[np.isfinite(vals)]
                    if vals.size:
                        denom = max(1e-6, float(np.nanmax(vals) - np.nanmin(vals)))
                        depth_noise = float(np.clip(np.nanstd(vals) / denom, 0.0, 1.0))
            except Exception as exc:
                print_log(f"[panorama] terrain depth-noise estimate failed: {exc}")
    noisiness = float(np.clip(0.65 * color_noise + 0.35 * depth_noise, 0.10, 0.95))

    palette = {
        "ground_dark": ground_dark,
        "ground_mid": ground_mid,
        "ground_light": ground_light,
        "sky_top": sky_top,
        "sky_horizon": sky_horizon,
        "noisiness": noisiness,
        "meters_per_pixel": PANO_GENERATOR_CONFIG["terrainMetersPerPixel"],
        "heightfield_size": PANO_GENERATOR_CONFIG["terrainHeightfieldSize"],
    }
    print_log(f"[panorama] terrain palette/noise: {palette}")
    try:
        save_manifest(os.path.join(_progress_dir(), "panorama_terrain_palette.json"), palette)
    except Exception:
        pass
    return palette

def _fractal_noise(size: int, seed: int, noisiness: float) -> np.ndarray:
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    accum = np.zeros((size, size), dtype=np.float32)
    amp_sum = 0.0
    for octave, grid in enumerate((4, 8, 16, 32, 64)):
        amp = (0.62 ** octave) * (0.45 + noisiness)
        coarse = rng.normal(0.0, 1.0, (grid, grid)).astype(np.float32)
        img = Image.fromarray(coarse, mode="F").resize((size, size), Image.BICUBIC)
        accum += np.asarray(img, dtype=np.float32) * amp
        amp_sum += amp
    if amp_sum > 0:
        accum /= amp_sum
    accum = _normalize01(accum)
    # Smooth enough to become terrain, not speckle.  Pillow cannot apply
    # GaussianBlur directly to mode=F on all builds, so blur a normalized
    # uint8 image and convert back to float32.
    blur = max(0.8, 3.5 - noisiness * 2.5)
    accum_u8 = (_normalize01(accum) * 255.0 + 0.5).astype(np.uint8)
    accum_blur = Image.fromarray(accum_u8, "L").filter(ImageFilter.GaussianBlur(radius=blur))
    accum = np.asarray(accum_blur, dtype=np.float32) / 255.0
    return _normalize01(accum)

def _build_heightfield(front: Image.Image, assets: DerivedAssets | None, palette: dict[str, Any], seed: int) -> np.ndarray:
    size = PANO_GENERATOR_CONFIG["terrainHeightfieldSize"]
    noisiness = float(palette.get("noisiness", 0.35))
    base = _fractal_noise(size, seed, noisiness)

    # A subtle radial basin around the camera keeps immediate foreground readable.
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    cx = cy = (size - 1) * 0.5
    r = np.sqrt((x - cx) ** 2 + (y - cy) ** 2) / max(1.0, size * 0.5)
    basin = np.clip(r, 0.0, 1.0)
    heights = base * (0.35 + 0.95 * noisiness) + basin * (0.10 + 0.18 * noisiness)
    heights = _normalize01(heights)

    # Save heightfield intermediates.
    preview = Image.fromarray((_normalize01(heights) * 255.0 + 0.5).astype(np.uint8), "L")
    _save_progress_image(preview, "panorama_terrain_heightfield_preview.jpg")
    try:
        np.save(os.path.join(_progress_dir(), "panorama_terrain_heightfield_float32.npy"), heights.astype(np.float32))
        Image.fromarray(heights.astype(np.float32), mode="F").save(os.path.join(_progress_dir(), "panorama_terrain_heightfield_float32.tiff"))
    except Exception as exc:
        print_log(f"[panorama] terrain heightfield save failed: {exc}")
    return heights.astype(np.float32)

def _prepare_heightfield_for_pano(heightfield: np.ndarray, palette: dict[str, Any]) -> np.ndarray:
    """Carve camera/front clearings and tame near-field hills for pano seed rendering.

    The perspective side views should contribute horizon/mid-ground structure, not
    giant nearby mounds that fill the center of the equirect.  This keeps a low
    bowl around the camera and a forward placement lane; distant wrapped ridges
    still remain for SDXL to elaborate.
    """
    h = np.asarray(heightfield, dtype=np.float32).copy()
    n = h.shape[0]
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
    cx = cy = (n - 1) * 0.5
    dx = (xx - cx) / max(1.0, n * 0.5)
    dy = (yy - cy) / max(1.0, n * 0.5)

    # Circular camera bowl: no mountain immediately on top of the camera.
    r = np.sqrt(dx * dx + dy * dy)
    bowl = 1.0 - np.clip((r - 0.06) / 0.34, 0.0, 1.0)
    bowl = bowl * bowl * (3.0 - 2.0 * bowl)
    low_target = np.minimum(h, 0.20 + 0.18 * r)
    h = h * (1.0 - bowl * 0.80) + low_target * (bowl * 0.80)

    # Forward lane for the future foreground/front composition.
    # In this renderer, yaw 0 looks toward negative image-y/front-ish terrain,
    # so carve an elongated lane in front of center.
    lane = np.exp(-((dx / 0.22) ** 2 + ((dy + 0.30) / 0.36) ** 2))
    h = h * (1.0 - lane * 0.72) + np.minimum(h, 0.18) * (lane * 0.72)

    # Tame extreme local peaks but keep distant ridge variation.
    h = np.clip(h, 0.0, 0.92)
    h = _normalize01(h)
    try:
        preview = Image.fromarray((_normalize01(h) * 255.0 + 0.5).astype(np.uint8), "L")
        _save_progress_image(preview, "panorama_terrain_heightfield_prepared_preview.jpg")
        np.save(os.path.join(_progress_dir(), "panorama_terrain_heightfield_prepared_float32.npy"), h.astype(np.float32))
        Image.fromarray(h.astype(np.float32), mode="F").save(os.path.join(_progress_dir(), "panorama_terrain_heightfield_prepared_float32.tiff"))
    except Exception as exc:
        print_log(f"[panorama] prepared heightfield save failed: {exc}")
    return h.astype(np.float32)

def _bilinear_height(heightfield: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    h, w = heightfield.shape
    # Terrain wraps horizontally and vertically to guarantee panorama continuity.
    x = (u % 1.0) * (w - 1)
    y = (v % 1.0) * (h - 1)
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = (x0 + 1) % w
    y1 = (y0 + 1) % h
    wx = (x - x0).astype(np.float32)
    wy = (y - y0).astype(np.float32)
    a = heightfield[y0, x0] * (1.0 - wx) + heightfield[y0, x1] * wx
    b = heightfield[y1, x0] * (1.0 - wx) + heightfield[y1, x1] * wx
    return a * (1.0 - wy) + b * wy

def _palette_array(color: tuple[int, int, int]) -> np.ndarray:
    return np.asarray(color, dtype=np.float32)

def _render_heightfield_equirect(
    heightfield: np.ndarray,
    palette: dict[str, Any],
    *,
    output_width: int,
    output_height: int,
) -> tuple[Image.Image, np.ndarray]:
    """Render a structured terrain/sky pano scaffold from the heightfield.

    The previous renderer was physically tidy but too visually flat: it produced
    a gray horizon and shallow contour marks, giving SD almost nothing to turn
    into mountains/rocks.  This version keeps the deterministic heightfield/depth
    relationship, but makes the seed deliberately readable: distant mountain
    silhouettes, rock spires, ravines, terraces, and stronger near-ground relief.
    It is still seamless because all features are functions of wrapped longitude
    and the same wrapped heightfield.
    """
    xs = (np.arange(output_width, dtype=np.float32) + 0.5) / float(output_width)
    ys = (np.arange(output_height, dtype=np.float32) + 0.5) / float(output_height)
    xx, yy = np.meshgrid(xs, ys)
    longitude = xx * (2.0 * math.pi) - math.pi
    latitude = (0.5 - yy) * math.pi

    sky_top = _palette_array(tuple(palette["sky_top"]))
    sky_horizon = _palette_array(tuple(palette["sky_horizon"]))
    ground_dark = _palette_array(tuple(palette["ground_dark"]))
    ground_mid = _palette_array(tuple(palette["ground_mid"]))
    ground_light = _palette_array(tuple(palette["ground_light"]))
    noisiness = float(palette.get("noisiness", 0.35))

    def smoothstep(edge0: float | np.ndarray, edge1: float | np.ndarray, x: np.ndarray) -> np.ndarray:
        denom = np.maximum(np.asarray(edge1, dtype=np.float32) - np.asarray(edge0, dtype=np.float32), np.float32(1e-6))
        t = np.clip((np.asarray(x, dtype=np.float32) - np.asarray(edge0, dtype=np.float32)) / denom, 0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)

    def angle_delta(a: np.ndarray, center: float) -> np.ndarray:
        return (a - center + math.pi) % (2.0 * math.pi) - math.pi

    color = np.zeros((output_height, output_width, 3), dtype=np.float32)
    depth = np.zeros((output_height, output_width), dtype=np.float32)

    # Sky gradient with slight low-frequency color bands so it is not a dead flat
    # plate, but still simple enough for SD to repaint as sky/magical atmosphere.
    sky_t = np.clip((0.5 - yy) / 0.5, 0.0, 1.0)
    sky = sky_horizon[None, None, :] * (1.0 - sky_t[:, :, None]) + sky_top[None, None, :] * sky_t[:, :, None]
    cloud_wave = 0.5 + 0.5 * np.sin(longitude * 2.0 + np.sin(longitude * 5.0) * 0.35)
    cloud_band = np.exp(-((yy - 0.22 - cloud_wave * 0.025) ** 2) / 0.010)
    sky = sky * (1.0 - cloud_band[:, :, None] * 0.055) + ground_light[None, None, :] * (cloud_band[:, :, None] * 0.045)
    color[:] = sky

    # Ground ray scaffold.  This uses the heightfield for color/depth/lighting,
    # but exaggerates relief because this is a seed, not final art.
    ground_mask = latitude < -0.006
    if np.any(ground_mask):
        down = np.maximum(-np.tan(latitude[ground_mask]), 0.010)
        distance_m = np.clip(PANO_GENERATOR_CONFIG["terrainCameraHeightMeters"] / down, 0.25, PANO_GENERATOR_CONFIG["terrainMaxRayMeters"])
        dir_x = np.sin(longitude[ground_mask])
        dir_z = np.cos(longitude[ground_mask])
        world_x = dir_x * distance_m
        world_z = dir_z * distance_m
        u = 0.5 + world_x / PANO_GENERATOR_CONFIG["terrainWorldMeters"]
        v = 0.5 + world_z / PANO_GENERATOR_CONFIG["terrainWorldMeters"]
        hh = _bilinear_height(heightfield, u, v)
        far = np.clip(distance_m / PANO_GENERATOR_CONFIG["terrainMaxRayMeters"], 0.0, 1.0)

        eps = 1.0 / float(max(8, heightfield.shape[0]))
        hx0 = _bilinear_height(heightfield, u - eps, v)
        hx1 = _bilinear_height(heightfield, u + eps, v)
        hz0 = _bilinear_height(heightfield, u, v - eps)
        hz1 = _bilinear_height(heightfield, u, v + eps)
        dxh = (hx1 - hx0) * (4.5 + noisiness * 8.0)
        dzh = (hz1 - hz0) * (4.5 + noisiness * 8.0)
        slope = np.clip(np.sqrt(dxh * dxh + dzh * dzh), 0.0, 1.0)

        light_x, light_z = -0.62, 0.78
        directional = np.clip(0.56 + (dxh * light_x + dzh * light_z) * 0.70, 0.14, 1.45)
        ao = np.clip(1.08 - slope * (0.48 + noisiness * 0.30), 0.45, 1.08)

        # Terrain bands, ravines, and terraces.  Use stronger contrast than before;
        # the final SD pass can soften, but it cannot invent reliable geometry from
        # a blank plane.
        band_a = np.sin((u * 23.0 + v * 11.0 + hh * 6.0) * (2.0 * math.pi))
        band_b = np.sin((u * 57.0 - v * 31.0 + hh * 2.5) * (2.0 * math.pi))
        terrace = 1.0 - np.abs(((hh * (10.0 + noisiness * 18.0)) % 1.0) * 2.0 - 1.0)
        terrace = smoothstep(0.68, 0.96, terrace)
        ravine = smoothstep(0.55, 0.90, -0.45 * band_a + 0.55 * band_b + slope * 0.85)
        rock = np.clip(hh * 0.70 + slope * 0.75 + ravine * 0.35, 0.0, 1.0)

        low_col = ground_dark[None, :] * (1.0 - hh[:, None]) + ground_mid[None, :] * hh[:, None]
        high_col = ground_mid[None, :] * (1.0 - rock[:, None]) + ground_light[None, :] * rock[:, None]
        ground = low_col * 0.62 + high_col * 0.38
        cool_shadow = ground_dark[None, :] * 0.86 + sky_horizon[None, :] * 0.14
        warm_lit = ground_light[None, :] * 0.78 + sky_top[None, :] * 0.22
        pattern = np.clip(0.40 + 0.24 * band_a + 0.18 * band_b + 0.34 * terrace - 0.30 * ravine, 0.0, 1.0)
        var_col = cool_shadow * (1.0 - pattern[:, None]) + warm_lit * pattern[:, None]
        near_detail = np.clip(1.0 - far * 1.08, 0.0, 1.0)
        mid_detail = np.clip(1.0 - np.abs(far - 0.45) / 0.42, 0.0, 1.0)
        detail = np.clip(0.42 + noisiness * 0.72, 0.38, 1.0) * (0.45 + 0.75 * near_detail + 0.30 * mid_detail)
        ground = ground * (1.0 - detail[:, None] * 0.58) + var_col * (detail[:, None] * 0.58)

        shade = np.clip(directional * ao * (0.78 + 0.50 * (1.0 - far)), 0.18, 1.55)
        ground = ground * shade[:, None]
        dark_lines = np.clip(terrace * 0.55 + ravine * 0.50 + slope * 0.28, 0.0, 1.0)
        ground = ground * (1.0 - dark_lines[:, None] * detail[:, None] * 0.55)
        # Less far haze than before; leave enough texture through mid-distance.
        horizon_fog = smoothstep(0.72, 1.0, far)
        ground = ground * (1.0 - horizon_fog[:, None] * 0.32) + sky_horizon[None, :] * (horizon_fog[:, None] * 0.32)

        # The equirect south pole/nadir is a singularity: ray-marched world-space
        # detail collapses into visible swirls when viewed straight down.  Keep
        # strong terrain structure through the horizon and mid-ground, but blend
        # the lower pole region into a continuous, low-frequency floor layer.
        # This removes the pinwheel/bullseye without bringing back square view
        # projection footprints.
        row_t = yy[ground_mask].astype(np.float32)
        nadir_blend = smoothstep(0.72, 0.96, row_t)[:, None]
        floor_wave = (
            0.50
            + 0.18 * np.sin(longitude[ground_mask] * 2.0)
            + 0.10 * np.sin(longitude[ground_mask] * 5.0 + row_t * 7.0)
        )
        floor_wave = np.clip(floor_wave, 0.0, 1.0)[:, None]
        floor_base = ground_mid[None, :] * (1.0 - floor_wave) + ground_light[None, :] * floor_wave
        floor_shadow = ground_dark[None, :] * 0.28 + floor_base * 0.72
        floor_smooth = floor_shadow * (1.0 - (row_t[:, None] - 0.72).clip(0.0, 0.28) / 0.28 * 0.18)
        ground = ground * (1.0 - nadir_blend) + floor_smooth * nadir_blend

        color[ground_mask] = ground
        depth[ground_mask] = np.clip((1.0 - far) * 0.62 + hh * 0.22 + slope * 0.16, 0.0, 1.0)

    # Strong 360 mountain silhouettes.  These are the missing cue in the previous
    # seed.  Build them from wrapped heightfield samples so they are deterministic
    # and seamless at the pano wrap.
    mountain_layers = (
        # offset, horizon_y, amplitude, width, opacity, depth_value
        (0.00, 0.515, 0.170 + noisiness * 0.080, 0.020, 0.82, 0.24),
        (0.19, 0.505, 0.120 + noisiness * 0.055, 0.026, 0.52, 0.18),
        (-0.27, 0.495, 0.082 + noisiness * 0.040, 0.034, 0.35, 0.13),
    )
    for i, (offset, base_y, amp, edge, opacity, dval) in enumerate(mountain_layers):
        ridge_u = (xx + offset) % 1.0
        ridge_v = (0.47 + np.sin(longitude * (1.2 + i * 0.33) + offset * 6.0) * 0.13).astype(np.float32)
        ridge_h = _bilinear_height(heightfield, ridge_u, ridge_v)
        # Spiky ridged profile, not a soft smudge.
        spike = np.clip((ridge_h - 0.30) / 0.70, 0.0, 1.0) ** (1.25 + i * 0.25)
        ridge_line = base_y - amp * spike - 0.020 * np.sin(longitude * (5.0 + i * 1.7) + offset * 3.0)
        below_peak = smoothstep(ridge_line - edge, ridge_line + edge, yy)
        fade_below = 1.0 - smoothstep(0.62 + i * 0.025, 0.72 + i * 0.025, yy)
        mount_mask = below_peak * fade_below
        texture = 0.5 + 0.5 * np.sin(longitude * (32.0 + i * 9.0) + ridge_h * 12.0)
        snow = smoothstep(0.78, 0.96, spike) * (1.0 - i * 0.25)
        base_col = ground_dark * (0.72 - i * 0.10) + ground_mid * (0.28 + i * 0.10)
        lit_col = ground_mid * 0.55 + ground_light * 0.45
        mountain_col = base_col[None, None, :] * (1.0 - texture[:, :, None] * 0.25) + lit_col[None, None, :] * (texture[:, :, None] * 0.25)
        mountain_col = mountain_col * (1.0 - snow[:, :, None] * 0.45) + ground_light[None, None, :] * (snow[:, :, None] * 0.45)
        color = color * (1.0 - mount_mask[:, :, None] * opacity) + mountain_col * (mount_mask[:, :, None] * opacity)
        depth = np.maximum(depth, mount_mask * dval)

    # Deterministic rock spires/standing stones around the horizon and mid-ground.
    # They give SD concrete vertical forms to elaborate, but are broad/soft enough
    # not to look like pasted objects.
    spire_centers = [-2.82, -2.12, -1.46, -0.82, -0.25, 0.38, 0.95, 1.58, 2.24, 2.86]
    for k, center in enumerate(spire_centers):
        local = angle_delta(longitude, center)
        width = 0.040 + 0.030 * ((k * 37) % 5) / 4.0
        top_y = 0.315 + 0.055 * ((k * 19) % 7) / 6.0
        base_y = 0.590 + 0.035 * ((k * 11) % 5) / 4.0
        xmask = np.exp(-(local * local) / (2.0 * width * width))
        ymask = smoothstep(top_y - 0.015, top_y + 0.020, yy) * (1.0 - smoothstep(base_y - 0.035, base_y + 0.045, yy))
        shape = xmask * ymask
        side_light = np.clip(0.52 + 0.48 * np.sin(local / max(width, 1e-6) * 1.7 + k), 0.20, 1.08)
        spire_col = (ground_dark[None, None, :] * 0.62 + ground_mid[None, None, :] * 0.38) * side_light[:, :, None]
        rim = np.exp(-((np.abs(local) - width * 0.72) ** 2) / (2.0 * (width * 0.16) ** 2)) * ymask
        spire_col = spire_col * (1.0 - rim[:, :, None] * 0.35) + ground_light[None, None, :] * (rim[:, :, None] * 0.35)
        color = color * (1.0 - shape[:, :, None] * 0.72) + spire_col * (shape[:, :, None] * 0.72)
        depth = np.maximum(depth, shape * (0.28 + 0.04 * (k % 3)))

    # Horizon haze binds the silhouettes into the world without flattening them.
    haze = np.exp(-((yy - 0.50) ** 2) / max(1e-6, 0.0012))[:, :, None]
    color = color * (1.0 - haze * 0.065) + sky_horizon[None, None, :] * (haze * 0.065)

    out = Image.fromarray(np.clip(color, 0, 255).astype(np.uint8), "RGB")
    return out, depth.astype(np.float32)

def _equirect_to_perspective(pano: Image.Image, yaw_degrees: float, pitch_degrees: float, fov_degrees: float, size: int) -> Image.Image:
    arr = np.asarray(pano.convert("RGB"), dtype=np.uint8)
    h, w = arr.shape[:2]
    xs = (np.arange(size, dtype=np.float32) + 0.5) / float(size) * 2.0 - 1.0
    ys = (np.arange(size, dtype=np.float32) + 0.5) / float(size) * 2.0 - 1.0
    xx, yy = np.meshgrid(xs, ys)
    tan_fov = math.tan(math.radians(fov_degrees) * 0.5)
    x = xx * tan_fov
    y = -yy * tan_fov
    z = np.ones_like(x)
    norm = np.sqrt(x * x + y * y + z * z)
    x, y, z = x / norm, y / norm, z / norm

    pitch = math.radians(pitch_degrees)
    cp, sp = math.cos(pitch), math.sin(pitch)
    y2 = y * cp - z * sp
    z2 = y * sp + z * cp
    x2 = x
    yaw = math.radians(yaw_degrees)
    cy, sy = math.cos(yaw), math.sin(yaw)
    dx = x2 * cy + z2 * sy
    dy = y2
    dz = -x2 * sy + z2 * cy
    longitude = np.arctan2(dx, dz)
    latitude = np.arcsin(np.clip(dy, -1.0, 1.0))
    px = ((longitude + math.pi) / (2.0 * math.pi) * w).astype(np.int32) % w
    py = np.clip(((0.5 - latitude / math.pi) * h).astype(np.int32), 0, h - 1)
    return Image.fromarray(arr[py, px], "RGB")

def _equirect_depth_to_perspective(depth: np.ndarray, yaw_degrees: float, pitch_degrees: float, fov_degrees: float, size: int) -> np.ndarray:
    img = Image.fromarray(np.asarray(depth, dtype=np.float32), mode="F")
    rgb = _equirect_to_perspective(img.convert("RGB"), yaw_degrees, pitch_degrees, fov_degrees, size)
    return np.asarray(rgb.convert("L"), dtype=np.float32) / 255.0

def _paste_foreground_into_front(pano: Image.Image, depth: np.ndarray, assets: DerivedAssets | None) -> tuple[Image.Image, np.ndarray]:
    if assets is None or not assets.foreground_rgba or not os.path.isfile(assets.foreground_rgba):
        print_log("[panorama] no foreground RGBA available for front placement")
        return pano, depth
    try:
        fg = Image.open(assets.foreground_rgba).convert("RGBA")
        # Trim transparent border then place near front-center, preserving inspectable source object.
        alpha = fg.getchannel("A")
        bbox = alpha.getbbox()
        if bbox:
            fg = fg.crop(bbox)
        w, h = pano.size
        target_h = int(round(h * PANO_GENERATOR_CONFIG["terrainForegroundHeightFraction"]))
        scale = target_h / max(1, fg.size[1])
        target_w = max(8, int(round(fg.size[0] * scale)))
        fg = fg.resize((target_w, target_h), Image.LANCZOS)
        x = (w - target_w) // 2
        y = int(round(h * 0.48 - target_h * 0.44))
        out = pano.convert("RGBA")
        out.alpha_composite(fg, (x, y))
        alpha_arr = np.asarray(fg.getchannel("A"), dtype=np.float32) / 255.0
        y0 = max(0, y); y1 = min(h, y + target_h)
        x0 = max(0, x); x1 = min(w, x + target_w)
        if y1 > y0 and x1 > x0:
            a = alpha_arr[(y0-y):(y1-y), (x0-x):(x1-x)]
            # Foreground should be near for HEIC/iOS/AR handoff and final paint guidance.
            depth[y0:y1, x0:x1] = np.maximum(depth[y0:y1, x0:x1], a * 0.92)
        _save_progress_image(fg, "panorama_terrain_foreground_placed_rgba_preview.jpg")
        print_log(f"[panorama] foreground placed in front pano: x={x} y={y} size={fg.size}")
        return out.convert("RGB"), depth
    except Exception as exc:
        print_log(f"[panorama] foreground placement failed: {exc}")
        return pano, depth

def _project_placeholder_bottom_face_to_equirect(width: int, height: int, palette: dict[str, Any]) -> Image.Image:
    """Project ArtworkPlaceHolder.png as a real bottom/nadir face.

    This replaces the procedural polar ground fill.  The placeholder owns the
    south-pole/nadir area, so looking straight down no longer reveals generated
    swirl/radial artifacts.  Higher terrain and horizon details are composited
    on top later by the sky/floor fallback and projected side views.
    """
    ground_mid = _palette_array(tuple(palette["ground_mid"]))
    ground_light = _palette_array(tuple(palette["ground_light"]))
    try:
        placeholder_image_path = os.path.realpath(resource_path("Assets/Images/ArtworkPlaceHolder.png"))
        bottom = ImageOps.exif_transpose(Image.open(placeholder_image_path)).convert("RGB").resize((max(64, width // 2), max(64, width // 2)), Image.BICUBIC)
        print_log(f"[panorama] using placeholder bottom face: {placeholder_image_path}")
    except Exception as exc:
        print_log(f"[panorama] placeholder bottom face load failed; using palette fallback: {exc}")
        base = np.zeros((max(64, width // 2), max(64, width // 2), 3), dtype=np.float32)
        yy, xx = np.meshgrid(np.linspace(0,1,base.shape[0], dtype=np.float32), np.linspace(0,1,base.shape[1], dtype=np.float32), indexing='ij')
        pat = 0.5 + 0.5*np.sin(xx*18.0 + yy*11.0)
        base[:] = ground_mid[None,None,:]*(1.0-pat[:,:,None]*0.35) + ground_light[None,None,:]*(pat[:,:,None]*0.35)
        bottom = Image.fromarray(np.clip(base,0,255).astype(np.uint8), "RGB")

    b = np.asarray(bottom, dtype=np.float32)
    bh, bw = b.shape[:2]
    xs = (np.arange(width, dtype=np.float32) + 0.5) / float(width)
    ys = (np.arange(height, dtype=np.float32) + 0.5) / float(height)
    xx, yy = np.meshgrid(xs, ys)
    longitude = xx * (2.0 * math.pi) - math.pi
    latitude = (0.5 - yy) * math.pi
    dx = np.cos(latitude) * np.sin(longitude)
    dy = np.sin(latitude)
    dz = np.cos(latitude) * np.cos(longitude)

    denom = np.maximum(-dy, 1e-4)
    # True cubemap bottom-face coordinates.  Outside the strict bottom face,
    # clamp rather than wrap; this is a base layer, not a semantic horizon layer.
    u = dx / denom
    v = -dz / denom
    px = np.clip(((u + 1.0) * 0.5 * (bw - 1)).astype(np.int32), 0, bw - 1)
    py = np.clip(((v + 1.0) * 0.5 * (bh - 1)).astype(np.int32), 0, bh - 1)
    out = b[py, px]

    # Color-harmonize the placeholder a little toward the derived palette without
    # removing its detail.  This prevents it from reading as a pasted image tile.
    target = ground_mid[None,None,:]*0.65 + ground_light[None,None,:]*0.35
    mean = np.mean(out.reshape(-1,3), axis=0)[None,None,:]
    out = out + (target - mean) * 0.30

    # Protect the exact nadir from longitude-dependent seams by blending the last
    # rows toward their row mean only at the pole.
    pole = np.clip((yy - 0.90) / 0.10, 0.0, 1.0).astype(np.float32)
    if np.any(pole > 0):
        row_mean = np.mean(out, axis=1, keepdims=True)
        out = out * (1.0 - pole[:,:,None]) + row_mean * pole[:,:,None]

    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")

def _terrain_sky_fallback(width: int, height: int, palette: dict[str, Any]) -> Image.Image:
    """Create the background-only equirect base for color.

    Color-only rule for the nadir/bottom: start from black and leave any lower
    pixels untouched unless an explicit sky/horizon/side-view layer paints them.
    Do not use ArtworkPlaceHolder.png, do not flood-fill downward, and do not
    generate procedural polar floor texture.  Depth generation is handled
    separately and is intentionally unchanged.
    """
    sky_top = _palette_array(tuple(palette["sky_top"]))
    sky_horizon = _palette_array(tuple(palette["sky_horizon"]))
    ground_dark = _palette_array(tuple(palette["ground_dark"]))
    ground_mid = _palette_array(tuple(palette["ground_mid"]))
    ground_light = _palette_array(tuple(palette["ground_light"]))

    xs = (np.arange(width, dtype=np.float32) + 0.5) / float(width)
    ys = (np.arange(height, dtype=np.float32) + 0.5) / float(height)
    xx, yy = np.meshgrid(xs, ys)
    lon = xx * (2.0 * math.pi) - math.pi

    def smoothstep(edge0: float | np.ndarray, edge1: float | np.ndarray, x: np.ndarray) -> np.ndarray:
        denom = np.maximum(np.asarray(edge1, dtype=np.float32) - np.asarray(edge0, dtype=np.float32), np.float32(1e-6))
        t = np.clip((np.asarray(x, dtype=np.float32) - np.asarray(edge0, dtype=np.float32)) / denom, 0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)

    horizon_y = float(PANO_GENERATOR_CONFIG["terrainHorizonY"])
    feather = float(PANO_GENERATOR_CONFIG["terrainHorizonFeather"])
    floor_start = float(PANO_GENERATOR_CONFIG["terrainFloorStartY"])

    # Start from pure black.  This is the only owner of the untouched nadir.
    arr = np.zeros((height, width, 3), dtype=np.float32)

    # Sky layer only above/around the horizon.  Motifs are explicitly masked so
    # moons/clouds cannot paint over the lower ground or black nadir.
    sky_t = np.clip(yy / max(1e-6, horizon_y), 0.0, 1.0)
    sky = sky_top[None, None, :] * (1.0 - sky_t[:, :, None]) + sky_horizon[None, None, :] * sky_t[:, :, None]
    cloud1 = np.exp(-((yy - (0.18 + 0.025*np.sin(lon*1.7))) ** 2) / 0.0016)
    cloud2 = np.exp(-((yy - (0.34 + 0.030*np.sin(lon*2.8 + 1.2))) ** 2) / 0.0028)
    cloud = np.clip(cloud1*0.50 + cloud2*0.30, 0.0, 1.0)
    cloud *= (yy < horizon_y - feather).astype(np.float32)
    sky = sky * (1.0 - cloud[:, :, None]*0.22) + ground_light[None, None, :] * (cloud[:, :, None]*0.22)
    for cx, cy, r, alpha in [(0.18, 0.18, 0.035, 0.38), (0.72, 0.25, 0.024, 0.24)]:
        dx = np.minimum(np.abs(xx-cx), 1.0-np.abs(xx-cx))
        moon = np.clip(1.0 - np.sqrt(dx*dx + (yy-cy)**2)/r, 0.0, 1.0) ** 2.0
        moon *= (yy < horizon_y - feather).astype(np.float32)
        sky = sky * (1.0 - moon[:, :, None]*alpha) + ground_light[None, None, :] * (moon[:, :, None]*alpha)

    sky_weight = (1.0 - smoothstep(horizon_y - feather, horizon_y + feather, yy)).astype(np.float32)
    arr = arr * (1.0 - sky_weight[:, :, None]) + sky * sky_weight[:, :, None]

    # Middle/horizon terrain color only.  This stops before the lower/nadir band,
    # leaving the bottom black instead of inventing fake polar floor detail.
    mid_t = np.clip((yy - (horizon_y - feather)) / max(1e-6, floor_start - (horizon_y - feather)), 0.0, 1.0)
    base_ground = ground_dark[None, None, :] * (1.0 - mid_t[:, :, None]) + ground_mid[None, None, :] * mid_t[:, :, None]
    ridge = 0.5 + 0.5*np.sin(lon*3.0 + np.sin(lon*7.0)*0.4)
    strata = 0.5 + 0.5*np.sin(lon*8.0 + mid_t*14.0 + np.sin(lon*2.0)*1.3)
    ground_col = base_ground * (1.0 - strata[:, :, None]*0.10) + ground_light[None, None, :] * (strata[:, :, None]*0.10)
    ground_col = ground_col * (0.84 + 0.16*ridge[:, :, None])
    h_fog = np.exp(-((yy-horizon_y)**2)/(feather*feather*1.8))
    ground_col = ground_col * (1.0 - h_fog[:, :, None]*0.08) + sky_horizon[None, None, :] * (h_fog[:, :, None]*0.08)

    terrain_weight = smoothstep(horizon_y - feather, horizon_y + feather, yy)
    terrain_weight *= (1.0 - smoothstep(floor_start - 0.035, floor_start + 0.025, yy))
    terrain_weight = terrain_weight.astype(np.float32)
    arr = arr * (1.0 - terrain_weight[:, :, None]) + ground_col * terrain_weight[:, :, None]

    # Fill the visual hole below the rendered middle area with a very dark,
    # non-polar ground cap. This is color-only: it does not alter pano depth.
    # The cap is derived from the last valid middle-row terrain color, then
    # darkens toward the nadir so it stays unobtrusive in the viewer.
    start_y = int(np.clip(round((floor_start - 0.015) * height), 0, height - 2))
    source_row = arr[start_y:start_y + 1, :, :].copy()
    for y in range(start_y + 1, height):
        t = (y - start_y) / max(1, height - 1 - start_y)
        dark = 0.82 * (1.0 - t) + 0.48 * t
        arr[y:y + 1, :, :] = source_row * dark

    out = _wrap_blend_equirect_image(Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB"), band_fraction=0.06)
    print_log(
        f"[panorama] color base initialized black with terrain-colored floor-hole cap; "
        f"sky_horizon_y={horizon_y:.3f} floor_start_y={floor_start:.3f} cap_start_y={start_y}"
    )
    return out

def _terrain_height_meters(heightfield: np.ndarray, u: np.ndarray, v: np.ndarray, palette: dict[str, Any]) -> np.ndarray:
    """Sample terrain height in meters from the normalized wrapped heightfield."""
    noisiness = float(palette.get("noisiness", 0.35))
    h01 = _bilinear_height(heightfield, u, v)
    # Exaggerate relief enough for the perspective views to contain real silhouettes.
    relief = 14.0 + 28.0 * noisiness
    shaped = np.clip(h01, 0.0, 1.0) ** (1.25 - min(0.45, noisiness * 0.35))
    return shaped * relief

def _terrain_shade_from_hit(
    heightfield: np.ndarray,
    palette: dict[str, Any],
    u: np.ndarray,
    v: np.ndarray,
    dist: np.ndarray,
    ray_y: np.ndarray,
) -> np.ndarray:
    ground_dark = _palette_array(tuple(palette["ground_dark"]))
    ground_mid = _palette_array(tuple(palette["ground_mid"]))
    ground_light = _palette_array(tuple(palette["ground_light"]))
    h01 = _bilinear_height(heightfield, u, v)
    eps = 1.0 / float(max(8, heightfield.shape[0]))
    hx0 = _bilinear_height(heightfield, u - eps, v)
    hx1 = _bilinear_height(heightfield, u + eps, v)
    hz0 = _bilinear_height(heightfield, u, v - eps)
    hz1 = _bilinear_height(heightfield, u, v + eps)
    slope = np.clip(np.sqrt((hx1 - hx0) ** 2 + (hz1 - hz0) ** 2) * 7.5, 0.0, 1.0)
    light = np.clip(0.48 + 0.42 * (hx0 - hx1) + 0.30 * (hz0 - hz1) + 0.30 * h01, 0.16, 1.18)
    ridge = np.clip(np.sin((h01 * 22.0 + u * 10.0 + v * 7.0) * math.pi) * 0.5 + 0.5, 0.0, 1.0)
    terrace = np.clip(1.0 - np.abs((h01 * 14.0) % 1.0 - 0.5) * 2.0, 0.0, 1.0) ** 4.0
    mix1 = np.clip(h01 * 1.25 + slope * 0.35, 0.0, 1.0)
    base = ground_dark[None, :] * (1.0 - mix1[:, None]) + ground_mid[None, :] * mix1[:, None]
    hi = np.clip(h01 * 0.75 + slope * 0.55 + terrace * 0.35, 0.0, 1.0)
    col = base * (1.0 - hi[:, None] * 0.45) + ground_light[None, :] * (hi[:, None] * 0.45)
    col *= light[:, None]
    # Creases/ravines give SD line structure but are tied to real surface hits.
    crease = np.clip(slope * 0.60 + ridge * terrace * 0.35, 0.0, 1.0)
    col = col * (1.0 - crease[:, None] * 0.28)
    fog = np.clip((dist - 58.0) / 70.0, 0.0, 0.52)
    sky_horizon = _palette_array(tuple(palette["sky_horizon"]))
    col = col * (1.0 - fog[:, None]) + sky_horizon[None, :] * fog[:, None]
    return np.clip(col, 0, 255)

def _render_heightfield_perspective_view(
    heightfield: np.ndarray,
    palette: dict[str, Any],
    *,
    yaw_degrees: float,
    pitch_degrees: float,
    fov_degrees: float,
    size: int,
    name: str,
) -> tuple[Image.Image, np.ndarray]:
    """Render one perspective terrain view by ray-marching the heightfield.

    This is the important geometry step: terrain is rendered in camera space first,
    then projected into pano space later.  It avoids the flat painted-on look that
    direct heightfield-to-equirect output produced.
    """
    xs = (np.arange(size, dtype=np.float32) + 0.5) / float(size) * 2.0 - 1.0
    ys = (np.arange(size, dtype=np.float32) + 0.5) / float(size) * 2.0 - 1.0
    xx, yy = np.meshgrid(xs, ys)
    tan_fov = math.tan(math.radians(fov_degrees) * 0.5)
    lx = xx * tan_fov
    ly = -yy * tan_fov
    lz = np.ones_like(lx)
    norm = np.sqrt(lx * lx + ly * ly + lz * lz)
    lx, ly, lz = lx / norm, ly / norm, lz / norm

    # local -> world: pitch then yaw. y is up.
    pitch = math.radians(pitch_degrees)
    cp, sp = math.cos(pitch), math.sin(pitch)
    py = ly * cp - lz * sp
    pz = ly * sp + lz * cp
    px = lx
    yaw = math.radians(yaw_degrees)
    cy, sy = math.cos(yaw), math.sin(yaw)
    dx = px * cy + pz * sy
    dy = py
    dz = -px * sy + pz * cy

    world_size = PANO_GENERATOR_CONFIG["terrainWorldMeters"]
    cam_x = world_size * 0.5
    cam_z = world_size * 0.5
    cam_u = np.asarray([[0.5]], dtype=np.float32)
    cam_v = np.asarray([[0.5]], dtype=np.float32)
    cam_ground = float(_terrain_height_meters(heightfield, cam_u, cam_v, palette)[0, 0])
    cam_y = cam_ground + PANO_GENERATOR_CONFIG["terrainCameraHeightMeters"]

    hit = np.zeros((size, size), dtype=bool)
    hit_dist = np.full((size, size), PANO_GENERATOR_CONFIG["terrainMaxRayMeters"], dtype=np.float32)
    hit_u = np.zeros((size, size), dtype=np.float32)
    hit_v = np.zeros((size, size), dtype=np.float32)

    # Coarse-to-fine enough for a seed.  March all rays together for speed.
    steps = np.linspace(0.75, PANO_GENERATOR_CONFIG["terrainMaxRayMeters"], 150, dtype=np.float32)
    for t in steps:
        active = ~hit
        if not np.any(active):
            break
        wx = cam_x + dx[active] * t
        wz = cam_z + dz[active] * t
        wy = cam_y + dy[active] * t
        u = (wx / world_size).astype(np.float32)
        v = (wz / world_size).astype(np.float32)
        terrain_y = _terrain_height_meters(heightfield, u, v, palette)
        now = wy <= terrain_y
        if np.any(now):
            idx = np.where(active)
            yy_idx = idx[0][now]
            xx_idx = idx[1][now]
            hit[yy_idx, xx_idx] = True
            hit_dist[yy_idx, xx_idx] = t
            hit_u[yy_idx, xx_idx] = u[now]
            hit_v[yy_idx, xx_idx] = v[now]

    # Sky first.
    sky_top = _palette_array(tuple(palette["sky_top"]))
    sky_horizon = _palette_array(tuple(palette["sky_horizon"]))
    sky_t = np.clip((yy + 1.0) * 0.5, 0.0, 1.0)
    sky = sky_top[None, None, :] * (1.0 - sky_t[:, :, None]) + sky_horizon[None, None, :] * sky_t[:, :, None]
    color = sky.astype(np.float32)

    if np.any(hit):
        idx = np.where(hit)
        shaded = _terrain_shade_from_hit(
            heightfield,
            palette,
            hit_u[idx],
            hit_v[idx],
            hit_dist[idx],
            dy[idx],
        )
        color[idx] = shaded

    # Add distant horizon ridge even where rays hit sky, so side views have a readable skyline.
    horizon = np.exp(-((yy + 0.03) ** 2) / 0.006).astype(np.float32)
    ridge = 0.5 + 0.5 * np.sin((np.arctan2(dx, dz) * 5.0) + _bilinear_height(heightfield, (np.arctan2(dx, dz) / (2*math.pi)) % 1.0, np.full_like(dx, 0.37)) * 10.0)
    ridge_mask = horizon * np.clip(ridge, 0.15, 1.0) * (~hit).astype(np.float32)
    ground_mid = _palette_array(tuple(palette["ground_mid"]))
    color = color * (1.0 - ridge_mask[:, :, None] * 0.18) + ground_mid[None, None, :] * (ridge_mask[:, :, None] * 0.18)

    # Nearness/disparity-style depth: higher is nearer. Sky is far/0.
    depth = np.zeros((size, size), dtype=np.float32)
    depth[hit] = np.clip(1.0 - hit_dist[hit] / PANO_GENERATOR_CONFIG["terrainMaxRayMeters"], 0.0, 1.0)
    if pitch_degrees < -45.0:
        # Ground view should carry strong usable depth.
        depth[hit] = np.clip(depth[hit] * 1.25, 0.0, 1.0)
    img = Image.fromarray(np.clip(color, 0, 255).astype(np.uint8), "RGB")
    print_log(f"[panorama] rendered terrain perspective view: name={name} yaw={yaw_degrees} pitch={pitch_degrees} hit_pixels={int(hit.sum())}")
    return img, depth

def _clean_foreground_rgba_from_assets(assets: DerivedAssets | None) -> Image.Image | None:
    """Return a tightly-cropped RGBA foreground made from source RGB + hard mask.

    rembg foreground PNGs can contain a low-alpha rectangular haze.  That haze is
    exactly what was being projected into the pano as a visible square.  Build the
    foreground from the original RGB and a thresholded/feathered mask instead.
    """
    if assets is None:
        return None
    try:
        src_path = assets.source_rgb or assets.source_original or assets.source_image_path
        mask_path = assets.foreground_mask
        if src_path and os.path.isfile(src_path) and mask_path and os.path.isfile(mask_path):
            rgb = Image.open(src_path).convert("RGB")
            mask = Image.open(mask_path).convert("L").resize(rgb.size, Image.LANCZOS)
            # Hard reject low-alpha haze, then feather only the real silhouette edge.
            m = np.asarray(mask, dtype=np.uint8)
            hard = (m >= 96).astype(np.uint8) * 255
            alpha = Image.fromarray(hard, "L")
            alpha = alpha.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1.2))
            bbox = alpha.getbbox()
            if not bbox:
                return None
            rgba = Image.merge("RGBA", (*rgb.split(), alpha)).crop(bbox)
            _save_progress_image(rgba, "panorama_clean_foreground_rgba_debug.png")
            return rgba
        if assets.foreground_rgba and os.path.isfile(assets.foreground_rgba):
            fg = Image.open(assets.foreground_rgba).convert("RGBA")
            a = np.asarray(fg.getchannel("A"), dtype=np.uint8)
            hard = (a >= 128).astype(np.uint8) * 255
            alpha = Image.fromarray(hard, "L").filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(1.0))
            fg.putalpha(alpha)
            bbox = alpha.getbbox()
            return fg.crop(bbox) if bbox else None
    except Exception as exc:
        print_log(f"[panorama] clean foreground build failed: {exc}")
    return None

def _paste_foreground_into_view(view: Image.Image, depth: np.ndarray, assets: DerivedAssets | None) -> tuple[Image.Image, np.ndarray]:
    """Place the extracted foreground into the front perspective view before pano projection."""
    fg0 = _clean_foreground_rgba_from_assets(assets)
    if fg0 is None:
        print_log("[panorama] no clean foreground available for front perspective placement")
        return view, depth
    try:
        w, h = view.size
        target_h = int(round(h * 0.52))
        scale = target_h / max(1, fg0.size[1])
        target_w = max(8, int(round(fg0.size[0] * scale)))
        fg = fg0.resize((target_w, target_h), Image.LANCZOS)
        x = (w - target_w) // 2
        # Put the subject on/into the ground, not floating at the horizon.
        y = int(round(h * 0.80 - target_h))

        out = view.convert("RGBA")
        shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sx0 = int(x + target_w * 0.13); sx1 = int(x + target_w * 0.87)
        sy0 = int(y + target_h * 0.84); sy1 = int(y + target_h * 1.03)
        sd.ellipse((sx0, sy0, sx1, sy1), fill=(0, 0, 0, 88))
        shadow = shadow.filter(ImageFilter.GaussianBlur(max(3, target_w // 22)))
        out.alpha_composite(shadow)
        out.alpha_composite(fg, (x, y))

        # Paint a small ground-colored contact lip over the lower silhouette edge so
        # the creative pass has terrain pixels to merge into the foreground base.
        lip = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ld = ImageDraw.Draw(lip)
        sample_y = min(h - 1, max(0, y + target_h - 4))
        ground_rgb = view.convert("RGB").getpixel((min(w - 1, max(0, w // 2)), sample_y))
        ld.ellipse((int(x + target_w * 0.08), int(y + target_h * 0.78), int(x + target_w * 0.92), int(y + target_h * 1.04)), fill=(*ground_rgb, 54))
        lip = lip.filter(ImageFilter.GaussianBlur(max(2, target_w // 30)))
        out.alpha_composite(lip)

        alpha = np.asarray(fg.getchannel("A"), dtype=np.float32) / 255.0
        y0 = max(0, y); y1 = min(h, y + target_h)
        x0 = max(0, x); x1 = min(w, x + target_w)
        if y1 > y0 and x1 > x0:
            a = alpha[(y0-y):(y1-y), (x0-x):(x1-x)]
            depth[y0:y1, x0:x1] = np.maximum(depth[y0:y1, x0:x1], a * 0.94)
        _save_progress_image(fg, "panorama_terrain_foreground_front_view_rgba_preview.png")
        _save_progress_image(out.convert("RGB"), "panorama_terrain_foreground_front_view_composited_debug.jpg")
        print_log(f"[panorama] clean foreground placed in front perspective view: x={x} y={y} size={fg.size}")
        return out.convert("RGB"), depth
    except Exception as exc:
        print_log(f"[panorama] foreground perspective placement failed: {exc}")
        return view, depth

def _composite_foreground_into_seed_equirect(seed: Image.Image, assets: DerivedAssets | None, *, strength: float = 0.46) -> Image.Image:
    """Place a weak, harmonized foreground proxy into the seed before SD paint.

    This is intentionally not the final protected foreground.  It gives the
    creative pano pass a subject/base silhouette to build terrain and shadows
    around.  The clean subject is restored again after SD paint.
    """
    fg0 = _clean_foreground_rgba_from_assets(assets)
    if fg0 is None:
        print_log("[panorama] seed foreground proxy skipped: no clean foreground")
        return seed
    try:
        w, h = seed.size
        target_h = int(round(h * 0.30))
        scale = target_h / max(1, fg0.size[1])
        target_w = max(8, int(round(fg0.size[0] * scale)))
        fg = fg0.resize((target_w, target_h), Image.LANCZOS)
        fg_arr = np.asarray(fg.convert("RGBA"), dtype=np.float32)

        x = (w - target_w) // 2
        y = int(round(h * (PANO_GENERATOR_CONFIG["terrainHorizonY"] + 0.04) - target_h * 0.88))
        y = max(0, min(h - target_h - 1, y))

        # Local harmonization for the seed proxy: darken and tint toward the
        # surrounding pano so SD sees it as part of the scene, not a pasted card.
        try:
            bg = seed.convert("RGB")
            sample_box = (
                max(0, x - target_w // 4),
                max(0, min(h - 1, y + int(target_h * 0.45))),
                min(w, x + target_w + target_w // 4),
                min(h, y + target_h + max(2, target_h // 5)),
            )
            bg_arr = np.asarray(bg.crop(sample_box), dtype=np.float32).reshape(-1, 3)
            alpha_mask = fg_arr[:, :, 3] > 80
            if bg_arr.size and np.any(alpha_mask):
                bg_mean = bg_arr.mean(axis=0)
                fg_mean = fg_arr[:, :, :3][alpha_mask].mean(axis=0)
                matched = fg_arr[:, :, :3] + (bg_mean - fg_mean)[None, None, :] * 0.55
                fg_arr[:, :, :3] = np.clip(fg_arr[:, :, :3] * 0.45 + matched * 0.55, 0, 255)
                fg_arr[:, :, :3] = np.clip(fg_arr[:, :, :3] * 0.82, 0, 255)
        except Exception as exc:
            print_log(f"[panorama] seed foreground proxy color match skipped: {exc}")

        # Low-opacity proxy; keep edge anti-aliased but do not introduce a rectangle.
        fg_arr[:, :, 3] = np.clip(fg_arr[:, :, 3] * strength, 0, 255)
        fg = Image.fromarray(np.clip(fg_arr, 0, 255).astype(np.uint8), "RGBA")
        fg.putalpha(fg.getchannel("A").filter(ImageFilter.GaussianBlur(0.7)))

        out = seed.convert("RGBA")

        # Shadow/contact cue first, so SD can build the terrain around the base.
        shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        shadow_box = (
            int(x + target_w * 0.12), int(y + target_h * 0.82),
            int(x + target_w * 0.88), int(y + target_h * 1.05),
        )
        sd.ellipse(shadow_box, fill=(0, 0, 0, 52))
        shadow = shadow.filter(ImageFilter.GaussianBlur(max(3, target_w // 20)))
        out.alpha_composite(shadow)
        out.alpha_composite(fg, (x, y))

        # A small opaque base cue, narrower than final rim.  This gives SD pixels
        # at the ground contact without replacing the later final occluder.
        rim_h = max(3, int(round(target_h * 0.035)))
        ground = out.convert("RGB")
        base_rgba = Image.new("RGBA", (target_w, rim_h + 2), (0, 0, 0, 0))
        bd = ImageDraw.Draw(base_rgba)
        for lx in range(target_w):
            gx = (x + lx) % w
            gy = min(h - 1, y + target_h + max(1, rim_h // 2))
            col = ground.getpixel((gx, gy))
            jitter = int(round(math.sin(lx * 0.13) * rim_h * 0.35 + math.sin(lx * 0.041 + 1.7) * rim_h * 0.25))
            top = max(0, 1 + jitter)
            bd.line((lx, top, lx, rim_h + 1), fill=(col[0], col[1], col[2], 190))
        out.alpha_composite(base_rgba, (x, min(h - rim_h - 2, y + target_h - rim_h)))

        result = out.convert("RGB")
        _save_progress_image(result, "panorama_seed_with_foreground_proxy_debug.jpg")
        print_log(f"[panorama] seed foreground proxy composited: x={x} y={y} size={target_w}x{target_h} strength={strength}")
        return result
    except Exception as exc:
        print_log(f"[panorama] seed foreground proxy failed: {exc}")
        return seed

def _terrain_surface_y_from_depth(depth: np.ndarray, *, threshold: float = 0.055) -> np.ndarray:
    """Return first strong terrain row per x from a near-is-bright depth map."""
    d = np.asarray(depth, dtype=np.float32)
    h, w = d.shape[:2]
    surface = np.full(w, int(round(h * 0.58)), dtype=np.int32)
    terrain = np.isfinite(d) & (d > float(threshold))
    for x in range(w):
        ys = np.flatnonzero(terrain[:, x])
        if ys.size:
            surface[x] = int(ys[0])
    # Smooth a little wrap-aware so stamps sit on a stable terrain line.
    if w > 16:
        r = max(2, w // 180)
        pad = np.pad(surface.astype(np.float32), (r, r), mode="wrap")
        k = np.ones(r * 2 + 1, dtype=np.float32) / float(r * 2 + 1)
        surface = np.rint(np.convolve(pad, k, mode="valid")).astype(np.int32)
    return surface

def _composite_artwork_proxy_into_seed_equirect(
    seed: Image.Image,
    artwork: Image.Image | None,
    *,
    assets: DerivedAssets | None = None,
    base_depth_manifest: dict[str, Any] | None = None,
    strength: float = 0.72,
) -> tuple[Image.Image, str]:
    """Seed many small foreground-extracted motifs directly in pano space.

    Important: this path deliberately does NOT use projected/cube depth as the
    final guidance depth.  The cube projection mask can contain thin invalid
    seam columns; if those columns are treated as depth they become the black
    vertical cracks that poison the final depth-guided pass.

    Instead:
      * build a clean pano-space terrain depth guide from the seed image
      * composite foreground motifs using depth testing, not soft alpha blending
      * stamp only nearer/brighter depth, never far/black cracks
      * add a small hard terrain rim at every proxy base
      * regenerate the real exported depth from panorama_final.jpg later
    """
    if artwork is None:
        print_log("[panorama] artwork proxy skipped: no source/front artwork")
        return seed, ""

    progress_dir = _progress_dir()
    w, h = seed.size
    color_arr = np.asarray(seed.convert("RGB"), dtype=np.float32).copy()
    debug_arr = np.zeros((h, w, 4), dtype=np.uint8)

    # Use the hard-thresholded terrain depth from the previous stage as the proxy
    # guidance base.  Do not synthesize a sky gradient here; it becomes fake geometry.
    depth = None
    try:
        if base_depth_manifest:
            for key in ("smooth", "raw"):
                bundle = base_depth_manifest.get(key) if isinstance(base_depth_manifest, dict) else None
                if isinstance(bundle, dict):
                    p = bundle.get("float32_tiff") or bundle.get("uint16_png") or bundle.get("preview_jpg")
                    if p and os.path.isfile(p):
                        depth = load_depth_array(p)
                        break
        if depth is not None:
            depth = np.asarray(Image.fromarray(np.asarray(depth, dtype=np.float32), mode="F").resize((w, h), Image.BICUBIC), dtype=np.float32)
        else:
            depth = np.zeros((h, w), dtype=np.float32)
    except Exception as exc:
        print_log(f"[panorama] proxy depth base load failed, using black sky fallback: {exc}")
        depth = np.zeros((h, w), dtype=np.float32)

    depth = _force_depth_sky_black_by_silhouette(np.asarray(depth, dtype=np.float32), threshold=0.055)
    yy = (np.arange(h, dtype=np.float32)[:, None] + 0.5) / float(max(1, h))
    floor_near = np.clip((yy - 0.80) / 0.20, 0.0, 1.0)
    depth = np.maximum(depth, 0.72 * floor_near).astype(np.float32, copy=True)
    terrain_surface_y = _terrain_surface_y_from_depth(depth, threshold=0.055)

    fg = _clean_foreground_rgba_from_assets(assets)
    if fg is None:
        # Still avoid using full-card rectangles as much as possible. If rembg failed,
        # use the artwork but make it very small and depth-tested.
        fg = ImageOps.exif_transpose(artwork).convert("RGBA")
        fg.putalpha(Image.new("L", fg.size, 255))
        print_log("[panorama] artwork proxy fallback used full artwork because extracted foreground was unavailable")

    fg_depth_pair = _clean_foreground_depth_from_assets(assets)
    if fg_depth_pair is not None:
        fg_depth_base, _unused_alpha = fg_depth_pair
    else:
        rows = np.linspace(1.0, 0.0, fg.size[1], dtype=np.float32)[:, None]
        fg_depth_base = Image.fromarray(np.repeat(rows, fg.size[0], axis=1).astype(np.float32), mode="F")

    # More, smaller, farther objects.  Concentrate many stamps near the mountain
    # band and horizon so they become landmarks/details, not foreground cutouts.
    seed_value = int((w * 73856093 + h * 19349663 + fg.size[0] * 83492791 + fg.size[1] * 2654435761) & 0xffffffff)
    rng = np.random.default_rng(seed_value)
    yaws = np.linspace(-180.0, 180.0, PANO_GENERATOR_CONFIG["panoSpaceProxyCount"], endpoint=False, dtype=np.float32)
    rng.shuffle(yaws)
    specs: list[tuple[float, float, float, float]] = []
    for i, yaw in enumerate(yaws):
        # More readable foreground/mid-ground structure anchors, plus smaller
        # distant terrain landmarks.  These ranges are now named constants so the
        # "closer/lower/bigger" behavior can be tuned without hunting magic numbers.
        if i % max(1, int(PANO_GENERATOR_CONFIG["panoProxyNearEvery"])) == 0:
            size_frac = float(rng.uniform(*PANO_GENERATOR_CONFIG["panoProxyNearSizeRange"]))
            opacity = float(rng.uniform(*PANO_GENERATOR_CONFIG["panoProxyNearOpacityRange"]))
            cy_frac = float(rng.uniform(*PANO_GENERATOR_CONFIG["panoProxyNearYRange"]))
        elif i % max(1, int(PANO_GENERATOR_CONFIG["panoProxyMidEvery"])) == 0:
            size_frac = float(rng.uniform(*PANO_GENERATOR_CONFIG["panoProxyMidSizeRange"]))
            opacity = float(rng.uniform(*PANO_GENERATOR_CONFIG["panoProxyMidOpacityRange"]))
            cy_frac = float(rng.uniform(*PANO_GENERATOR_CONFIG["panoProxyMidYRange"]))
        else:
            size_frac = float(rng.uniform(*PANO_GENERATOR_CONFIG["panoProxyFarSizeRange"]))
            opacity = float(rng.uniform(*PANO_GENERATOR_CONFIG["panoProxyFarOpacityRange"]))
            cy_frac = float(rng.uniform(*PANO_GENERATOR_CONFIG["panoProxyFarYRange"]))

        # Avoid the wrap seam.  A nearby proxy crossing x=0 is very visible in
        # pano viewers and tends to break the equirect illusion.
        seam_pad_deg = 360.0 * float(PANO_GENERATOR_CONFIG["panoProxySeamExclusionFrac"])
        yaw_jittered = float(yaw + rng.uniform(-8.5, 8.5))
        yaw_wrapped = ((yaw_jittered + 180.0) % 360.0) - 180.0
        if abs(abs(yaw_wrapped) - 180.0) < seam_pad_deg or abs(yaw_wrapped) < 0.001:
            yaw_wrapped += seam_pad_deg * (1.0 if yaw_wrapped >= 0 else -1.0)

        specs.append((yaw_wrapped, size_frac, opacity, cy_frac))
    # Do not force seam-covering proxies; they created artifacts and did not help.

    def _iter_wrap_slices(x: int, y: int, sw: int, sh: int):
        for xx0 in (x - w, x, x + w):
            if xx0 >= w or xx0 + sw <= 0 or y >= h or y + sh <= 0:
                continue
            cl = max(0, -xx0)
            ct = max(0, -y)
            cr = min(sw, w - xx0)
            cb = min(sh, h - y)
            if cr <= cl or cb <= ct:
                continue
            dx0 = max(0, xx0)
            dy0 = max(0, y)
            yield cl, ct, cr, cb, dx0, dy0

    def _source_depth_norm(obj_depth: np.ndarray, alpha_hint: np.ndarray) -> np.ndarray:
        od = np.asarray(obj_depth, dtype=np.float32)
        candidate = np.isfinite(od) & (alpha_hint > 0.04)
        vals = od[candidate]
        if vals.size < 32:
            vals = od[np.isfinite(od)]
        if vals.size < 2:
            return np.full_like(od, 0.55, dtype=np.float32)
        lo = float(np.nanpercentile(vals, 4.0))
        hi = float(np.nanpercentile(vals, 96.0))
        if hi <= lo + 1e-6:
            return np.full_like(od, 0.55, dtype=np.float32)
        norm = np.clip((od - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)
        # The foreground depth model may have either polarity depending on source.
        # Prefer the polarity that makes the visible/high-alpha object center nearer
        # than its boundary.  This is only for proxy compositing and is clamped.
        try:
            center = norm[alpha_hint > 0.55]
            edge = norm[(alpha_hint > 0.04) & (alpha_hint < 0.22)]
            if center.size > 16 and edge.size > 16 and float(np.nanmedian(center)) < float(np.nanmedian(edge)):
                norm = 1.0 - norm
        except Exception:
            pass
        return norm

    def _add_proxy_rim(x: int, y: int, target_w: int, target_h: int, alpha: np.ndarray, base_depth: float) -> None:
        """Hard-ish terrain occluder at the bottom of each proxy. No broad fade."""
        rim_h = max(2, int(round(target_h * 0.11)))
        extra_down = max(1, int(round(target_h * 0.045)))
        if rim_h <= 0:
            return
        # Bottom silhouette per local x.
        bottom = np.full(target_w, -1, dtype=np.int32)
        for lx in range(target_w):
            ys = np.where(alpha[:, lx] > 0.12)[0]
            if ys.size:
                bottom[lx] = int(ys.max())
        if np.count_nonzero(bottom >= 0) < max(2, target_w // 8):
            return
        # Fill small gaps in the bottom profile.
        good = np.where(bottom >= 0)[0]
        bottom = np.interp(np.arange(target_w), good, bottom[good]).astype(np.int32)
        for cl, ct, cr, cb, dx0, dy0 in _iter_wrap_slices(x, y, target_w, target_h + rim_h + extra_down):
            for sx in range(cl, cr):
                gx = dx0 + (sx - cl)
                if gx < 0 or gx >= w:
                    continue
                b = int(bottom[sx])
                if b < 0:
                    continue
                jitter = int(round(math.sin(sx * 0.19 + seed_value * 0.0001) * rim_h * 0.25 + math.sin(sx * 0.053) * rim_h * 0.18))
                sy0 = max(0, b - rim_h + jitter)
                sy1 = min(target_h + rim_h + extra_down - 1, b + extra_down)
                for sy in range(sy0, sy1 + 1):
                    gy = y + sy
                    if gy < 0 or gy >= h:
                        continue
                    # Sample local terrain just below the object if possible.
                    sample_y = min(h - 1, max(0, y + b + extra_down + 2))
                    col = color_arr[sample_y, gx].copy()
                    col = np.clip(col * (0.86 + 0.12 * math.sin(sx * 0.11 + sy * 0.07)), 0, 255)
                    color_arr[gy, gx] = col
                    depth[gy, gx] = max(float(depth[gy, gx]), min(1.0, base_depth + 0.035))
                    debug_arr[gy, gx, :3] = np.asarray(col, dtype=np.uint8)
                    debug_arr[gy, gx, 3] = 255

    applied: list[str] = []
    for idx, (yaw, size_frac, opacity, cy_frac) in enumerate(specs):
        target_h = int(round(h * size_frac * rng.uniform(0.86, 1.14)))
        target_h = max(10, min(int(h * float(PANO_GENERATOR_CONFIG["panoProxyMaxHeightFrac"])), target_h))
        target_w = max(6, int(round(fg.size[0] * (target_h / max(1, fg.size[1])))))
        x = int(round(((yaw + 180.0) / 360.0) * w - target_w * 0.5))
        cy = int(round(h * cy_frac))
        y = int(round(cy - target_h * rng.uniform(0.65, 0.90)))

        # Snap proxy base to the local terrain surface so objects become grounded
        # structures/landmarks instead of floaters.  Use several samples across
        # the target footprint and require support under the base.
        try:
            sample_cols = [int((x + target_w * f) % w) for f in (0.18, 0.35, 0.50, 0.65, 0.82)]
            local_surface = int(np.nanmedian(terrain_surface_y[sample_cols]))
            desired_base_offset = float(rng.uniform(*PANO_GENERATOR_CONFIG["panoProxyBaseOverlapRange"])) * target_h
            # Most distant stamps sit just behind/into the terrain silhouette;
            # larger near anchors may extend slightly below it.
            new_y = int(round(local_surface - target_h + desired_base_offset))
            # Reject if the requested placement is far above terrain; this is the
            # main floater killer.
            proposed_base = y + target_h
            if proposed_base < local_surface - max(5, int(target_h * 0.42)):
                y = new_y
            else:
                y = int(round(0.35 * y + 0.65 * new_y))
            # Keep stamps out of open sky even after snapping.
            if y + target_h < local_surface - max(4, int(target_h * 0.28)):
                applied.append(f"proxy_{idx}:rejected_floater")
                continue
        except Exception:
            pass

        stamp = fg.resize((target_w, target_h), Image.LANCZOS).convert("RGBA")
        # Keep color from the extracted foreground, but terrain-match it darker so
        # SD treats it as a landmark embedded in the world.
        stamp_rgb = np.asarray(stamp.convert("RGB"), dtype=np.float32)
        alpha_hint = np.asarray(stamp.getchannel("A"), dtype=np.float32) / 255.0
        try:
            bg_y = int(np.clip(y + target_h, 0, h - 1))
            bg_samples = []
            for sx in range(0, max(1, target_w), max(1, target_w // 8)):
                bg_samples.append(color_arr[bg_y, (x + sx) % w])
            bg_col = np.mean(np.asarray(bg_samples, dtype=np.float32), axis=0)
            fg_vals = stamp_rgb[alpha_hint > 0.2]
            fg_col = np.mean(fg_vals, axis=0) if fg_vals.size else np.mean(stamp_rgb.reshape(-1, 3), axis=0)
            # Partial local harmonization, not full recolor.
            ratio = np.clip((bg_col + 8.0) / (fg_col + 8.0), 0.45, 1.25)
            stamp_rgb = np.clip(stamp_rgb * (0.72 * ratio + 0.28), 0, 255)
        except Exception:
            stamp_rgb *= 0.82
        stamp_rgb *= float(rng.uniform(0.72, 0.94))
        stamp_rgb = np.clip(stamp_rgb, 0, 255).astype(np.float32)

        od_img = fg_depth_base.resize((target_w, target_h), Image.BICUBIC)
        od = np.asarray(od_img, dtype=np.float32)
        obj_norm = _source_depth_norm(od, alpha_hint)

        # Use local scene depth at the base. Object depth is slightly nearer than
        # the terrain it stands on, with internal variation from the card depth.
        base_y = int(np.clip(y + target_h - 1, 0, h - 1))
        xs = [(x + sx) % w for sx in range(0, max(1, target_w), max(1, target_w // 8))]
        local_depth = float(np.nanmedian(depth[base_y, xs])) if xs else float(depth[base_y, x % w])
        target_base = float(np.clip(local_depth + rng.uniform(0.030, 0.075), 0.12, 0.96))
        shifted = np.clip(target_base + (obj_norm - 0.48) * 0.16, 0.04, 0.98).astype(np.float32)

        # Depth-driven candidate mask. Use alpha only as a loose candidate, since
        # rembg masks can be unreliable; the actual compositing is depth-tested.
        # Remove weak detached bits before compositing.  These were appearing as
        # small floating fragments above the terrain.
        candidate = (alpha_hint > 0.16) & np.isfinite(shifted)
        # Remove thin needle-like alpha fragments that produced cracks.
        try:
            cand_img = Image.fromarray((candidate.astype(np.uint8) * 255), "L")
            cand_img = cand_img.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
            candidate = np.asarray(cand_img, dtype=np.uint8) > 96
        except Exception:
            pass

        # Reject masks that have no meaningful bottom support; they tend to become
        # floating balloons/heads.  Require visible pixels in the lower portion of
        # the proxy after mask cleanup.
        try:
            lower_support = float(np.mean(candidate[int(target_h * 0.58):, :]))
            if lower_support < 0.007:
                applied.append(f"proxy_{idx}:rejected_no_base")
                continue
        except Exception:
            pass

        wrote = 0
        for cl, ct, cr, cb, dx0, dy0 in _iter_wrap_slices(x, y, target_w, target_h):
            src_mask = candidate[ct:cb, cl:cr]
            if not np.any(src_mask):
                continue
            yy0 = dy0; yy1 = dy0 + (cb - ct); xx0 = dx0; xx1 = dx0 + (cr - cl)
            region_depth = depth[yy0:yy1, xx0:xx1]
            obj_d = shifted[ct:cb, cl:cr]
            # Hard depth composite: stamp only where the object is in front of the
            # current pano-space depth. This avoids soft blend ghosts and prevents
            # masks from cutting far/black holes.
            comp = src_mask & (obj_d >= (region_depth + 0.012))
            if not np.any(comp):
                continue
            rgb_region = color_arr[yy0:yy1, xx0:xx1]
            rgb_src = stamp_rgb[ct:cb, cl:cr]
            rgb_region[comp] = rgb_src[comp]
            color_arr[yy0:yy1, xx0:xx1] = rgb_region
            region_depth[comp] = np.maximum(region_depth[comp], obj_d[comp])
            depth[yy0:yy1, xx0:xx1] = region_depth
            dbg = debug_arr[yy0:yy1, xx0:xx1]
            dbg[comp, :3] = np.clip(rgb_src[comp], 0, 255).astype(np.uint8)
            dbg[comp, 3] = np.uint8(np.clip(opacity * 255, 0, 255))
            debug_arr[yy0:yy1, xx0:xx1] = dbg
            wrote += int(comp.sum())

        _add_proxy_rim(x, y, target_w, target_h, candidate.astype(np.float32), target_base)
        applied.append(f"{idx}@yaw={yaw:.1f} size={target_w}x{target_h} depth_base={target_base:.2f} pixels={wrote}")

    # Repair any accidental thin vertical dark seams in the guidance depth. This
    # specifically targets narrow columns that are much darker than neighbors.
    try:
        col_med = np.nanmedian(depth, axis=0)
        neigh = (np.roll(col_med, 1) + np.roll(col_med, -1)) * 0.5
        bad_cols = col_med < (neigh - 0.22)
        # Do not touch wide areas; only narrow isolated columns/runs.
        bad = bad_cols.copy()
        for _ in range(2):
            bad = bad & ~(np.roll(bad, 1) & np.roll(bad, -1))
        for xcol in np.where(bad)[0]:
            depth[:, xcol] = (depth[:, (xcol - 1) % w] + depth[:, (xcol + 1) % w]) * 0.5
    except Exception as exc:
        print_log(f"[panorama] proxy depth seam repair skipped: {exc}")

    depth = _force_depth_sky_black_by_silhouette(np.asarray(depth, dtype=np.float32), threshold=0.055)
    # final floater cleanup: anything bright that remains well above the local
    # terrain surface is not allowed to guide SD as geometry.
    try:
        terrain_surface_y = _terrain_surface_y_from_depth(depth, threshold=0.055)
        for xcol in range(w):
            cutoff = max(0, int(terrain_surface_y[xcol]) - 3)
            depth[:cutoff, xcol] = 0.0
    except Exception:
        pass
    color = Image.fromarray(np.clip(color_arr, 0, 255).astype(np.uint8), "RGB")
    debug = Image.fromarray(debug_arr, "RGBA")
    _save_progress_image(color, "panorama_seed_with_artwork_proxy.jpg")
    _save_progress_image(debug, "panorama_artwork_proxy_rgba_debug.png")
    depth_saved = save_depth_bundle(np.clip(depth, 0.0, 1.0).astype(np.float32), os.path.join(progress_dir, "panorama_seed_with_artwork_proxy_depth"), preview_name="panorama_seed_with_artwork_proxy_depth_preview.jpg")
    # Diffusers ControlNet depth examples expect an 8-bit RGB/PIL depth image.
    # Prefer the preview JPG for ControlNet guidance; keep uint16/float sidecars
    # for handoff/debug/export depth.
    depth_path = depth_saved.get("preview_jpg") or depth_saved.get("uint16_png") or ""
    print_log("[panorama] pano-space depth-composited foreground proxies seeded; projected depth excluded from guidance; final restore disabled: " + "; ".join(applied))
    return color, depth_path

def _restore_foreground_on_equirect(final: Image.Image, assets: DerivedAssets | None, *, strength: float = 0.92) -> Image.Image:
    """Composite the protected foreground after background paint with blending.

    This is deterministic, not another SD pass: clean alpha, slight color match to
    the pano, soft edge, contact shadow, and a ground-color lip over the base.
    """
    fg0 = _clean_foreground_rgba_from_assets(assets)
    if fg0 is None:
        print_log("[panorama] foreground restore skipped: no clean foreground")
        _FRONTEND_PROGRESS = None
    return final
    try:
        w, h = final.size
        target_h = int(round(h * 0.32))
        scale = target_h / max(1, fg0.size[1])
        target_w = max(8, int(round(fg0.size[0] * scale)))
        fg = fg0.resize((target_w, target_h), Image.LANCZOS)
        alpha = fg.getchannel("A")
        # Soft edge only; keep object opacity strong.
        alpha = alpha.filter(ImageFilter.GaussianBlur(0.8)).point(lambda v: int(np.clip(v * strength, 0, 255)))
        fg.putalpha(alpha)

        x = (w - target_w) // 2
        # Place base slightly below the lowered horizon so it sits in terrain, not sky.
        y = int(round(h * (PANO_GENERATOR_CONFIG["terrainHorizonY"] + 0.04) - target_h * 0.88))
        y = max(0, min(h - target_h - 1, y))

        out = final.convert("RGBA")

        # Simple color match: nudge foreground mean toward local pano mean so it is
        # less obviously pasted.  Preserve contrast by partial blending only.
        try:
            bg_sample = final.convert("RGB").crop((max(0, x), max(0, y), min(w, x+target_w), min(h, y+target_h)))
            bg_arr = np.asarray(bg_sample, dtype=np.float32).reshape(-1, 3)
            fg_arr = np.asarray(fg.convert("RGBA"), dtype=np.float32)
            a = fg_arr[:, :, 3] > 80
            if np.any(a) and bg_arr.size:
                fg_mean = fg_arr[:, :, :3][a].mean(axis=0)
                bg_mean = bg_arr.mean(axis=0)
                rgb = fg_arr[:, :, :3]
                matched = rgb + (bg_mean - fg_mean)[None, None, :] * 0.35
                rgb = rgb * 0.72 + matched * 0.28
                fg_arr[:, :, :3] = np.clip(rgb, 0, 255)
                fg = Image.fromarray(np.clip(fg_arr, 0, 255).astype(np.uint8), "RGBA")
        except Exception as exc:
            print_log(f"[panorama] foreground color match skipped: {exc}")

        # Contact shadow behind the object.
        shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        shadow_box = (
            int(x + target_w * 0.10), int(y + target_h * 0.82),
            int(x + target_w * 0.90), int(y + target_h * 1.05),
        )
        sd.ellipse(shadow_box, fill=(0, 0, 0, 72))
        shadow = shadow.filter(ImageFilter.GaussianBlur(max(4, target_w // 18)))
        out.alpha_composite(shadow)
        out.alpha_composite(fg, (x, y))

        # Hard-ish occluding terrain skirt over the actual lower silhouette edge.
        # This is not a fade and not per-column strokes.  It builds one opaque,
        # irregular local terrain patch that overlaps the base, using the pano
        # colors immediately below the object so the contact reads as occlusion.
        try:
            bg_rgb = out.convert("RGB")
            a_np = np.asarray(fg.getchannel("A"), dtype=np.uint8)
            rim_h = max(8, int(round(target_h * 0.095)))
            extra_down = max(3, int(round(rim_h * 0.45)))

            local_w = target_w
            local_h = target_h + rim_h + extra_down + 4
            rim_rgba = Image.new("RGBA", (local_w, local_h), (0, 0, 0, 0))
            rim_mask = Image.new("L", (local_w, local_h), 0)
            mask_px = rim_mask.load()

            # Build a continuous irregular top edge from the foreground alpha base.
            base_curve: list[int] = []
            for lx in range(local_w):
                ys_alpha = np.where(a_np[:, lx] > 56)[0]
                if ys_alpha.size == 0:
                    base_curve.append(-1)
                else:
                    base_curve.append(int(ys_alpha.max()))

            # Smooth holes in the curve so the rim is a continuous patch.
            valid = [v for v in base_curve if v >= 0]
            fallback_base = int(np.median(valid)) if valid else int(target_h * 0.86)
            for i, v in enumerate(base_curve):
                if v < 0:
                    lo = max(0, i - 8); hi = min(local_w, i + 9)
                    neigh = [base_curve[j] for j in range(lo, hi) if base_curve[j] >= 0]
                    base_curve[i] = int(np.median(neigh)) if neigh else fallback_base

            for lx, base_y in enumerate(base_curve):
                # low-frequency irregularity only; avoid vertical comb/stroke marks
                jitter = int(round(math.sin(lx * 0.075 + 0.8) * rim_h * 0.18 + math.sin(lx * 0.021 + 2.4) * rim_h * 0.22))
                top = max(0, base_y - rim_h + jitter)
                bottom = min(local_h - 1, base_y + extra_down + int(round(math.sin(lx * 0.043) * rim_h * 0.10)))
                for py in range(top, bottom + 1):
                    mask_px[lx, py] = 238

            # Anti-alias only; do not make a broad fade.
            rim_mask = rim_mask.filter(ImageFilter.GaussianBlur(0.45)).point(lambda v: 255 if v > 72 else 0)

            # Texture comes from the pano below/around the base, horizontally wrapped.
            tex = np.zeros((local_h, local_w, 3), dtype=np.float32)
            src_y0 = min(h - 1, max(0, y + target_h - max(2, rim_h // 3)))
            src_y1 = min(h, max(src_y0 + 1, y + target_h + rim_h + extra_down))
            for lx in range(local_w):
                gx = (x + lx) % w
                col_stack = []
                for sy in range(src_y0, src_y1):
                    col_stack.append(bg_rgb.getpixel((gx, sy)))
                col = np.asarray(col_stack, dtype=np.float32).mean(axis=0) if col_stack else np.asarray(bg_rgb.getpixel((gx, min(h-1, src_y0))), dtype=np.float32)
                tex[:, lx, :] = col[None, :]

            # Add small horizontal terrain variation, not vertical striping.
            yy_l, xx_l = np.meshgrid(np.arange(local_h, dtype=np.float32), np.arange(local_w, dtype=np.float32), indexing="ij")
            grain = 0.92 + 0.08 * np.sin(xx_l * 0.045 + yy_l * 0.11) + 0.05 * np.sin(xx_l * 0.133 + 1.9)
            shade = 1.0 - 0.18 * np.clip((yy_l - target_h + rim_h) / max(1.0, rim_h + extra_down), 0.0, 1.0)
            tex = np.clip(tex * grain[:, :, None] * shade[:, :, None], 0, 255).astype(np.uint8)
            rim_rgba = Image.fromarray(np.dstack([tex, np.asarray(rim_mask, dtype=np.uint8)]), "RGBA")

            out.alpha_composite(rim_rgba, (x, y))
            dbg = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            dbg.alpha_composite(rim_rgba, (x, y))
            _save_progress_image(dbg.convert("RGB"), "panorama_foreground_base_occlusion_rim_debug.jpg")
            print_log(f"[panorama] foreground base occlusion rim applied: rim_h={rim_h} extra_down={extra_down} x={x} y={y}")
        except Exception as exc:
            print_log(f"[panorama] foreground base occlusion rim skipped: {exc}")

        result = out.convert("RGB")
        _save_progress_image(result, "panorama_final_foreground_restored_debug.jpg")
        print_log(f"[panorama] foreground restored after final paint: x={x} y={y} size={fg.size} strength={strength}")
        return result
    except Exception as exc:
        print_log(f"[panorama] foreground restore after paint failed: {exc}")
        return final

def _force_depth_sky_black_by_silhouette(depth: np.ndarray, *, threshold: float = 0.055) -> np.ndarray:
    """Remove gray shelf above terrain before depth guidance."""
    d = np.asarray(depth, dtype=np.float32).copy()
    if d.ndim != 2:
        return d
    h, w = d.shape
    terrain = np.isfinite(d) & (d > float(threshold))
    for x in range(w):
        ys = np.flatnonzero(terrain[:, x])
        if ys.size:
            d[:int(ys[0]), x] = 0.0
        else:
            d[:, x] = 0.0
    return np.clip(d, 0.0, 1.0).astype(np.float32)

def _stable_equirect_pano_depth(
    projected_depth: np.ndarray,
    valid_mask: np.ndarray,
    *,
    fallback: Image.Image,
) -> np.ndarray:
    """Preserve side-projected depth and fill only the bottom/nadir gap.

    Convention:
      black/dark = far sky or no geometry
      projected side depth = terrain/horizon detail
      white = nearest bottom/nadir fill

    This intentionally does not replace the whole map with a stable row ramp.
    The projected side depth owns every valid projected pixel. The only
    synthetic part is the missing lower/nadir area below the side projections.
    """
    dproj = np.asarray(projected_depth, dtype=np.float32)
    valid = np.asarray(valid_mask, dtype=bool) & np.isfinite(dproj)
    h, w = dproj.shape[:2]

    out = np.zeros((h, w), dtype=np.float32)
    if not np.any(valid):
        y0 = int(round(h * 0.74))
        ramp = np.linspace(0.32, 1.0, max(1, h - y0), dtype=np.float32)[:, None]
        out[y0:, :] = ramp
        return np.clip(out, 0.0, 1.0).astype(np.float32)

    vals = dproj[valid].astype(np.float32)
    lo = float(np.nanpercentile(vals, 2.0))
    hi = float(np.nanpercentile(vals, 98.0))
    if hi <= lo + 1e-6:
        mapped = np.full_like(dproj, 0.55, dtype=np.float32)
    else:
        mapped = np.clip((dproj - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)
        mapped = 0.08 + mapped * 0.86
    out[valid] = mapped[valid]

    # Anti-alias only tiny projection-mask edges. Do not blur valid projected
    # depth itself; that was erasing all the mountain structure.
    try:
        mask_img = Image.fromarray((valid.astype(np.uint8) * 255), "L").filter(ImageFilter.GaussianBlur(radius=0.65))
        mask_soft = np.asarray(mask_img, dtype=np.float32) / 255.0
        edge = (mask_soft > 0.03) & (~valid)
        if np.any(edge):
            dep_img = Image.fromarray((np.clip(out, 0.0, 1.0) * 65535.0).astype(np.uint16), "I;16")
            dep_blur = np.asarray(dep_img.filter(ImageFilter.GaussianBlur(radius=0.75)), dtype=np.float32) / 65535.0
            out[edge] = dep_blur[edge] * np.clip(mask_soft[edge], 0.0, 1.0)
    except Exception:
        pass

    # Fill only the bottom/nadir hole. Start just below the last valid projected
    # side-depth pixel in each column, but never above the lower third. This
    # prevents the filler from slamming over the entire depth map.
    any_col = valid.any(axis=0)
    default_start = int(np.clip(round(h * 0.72), 0, h - 2))
    last = np.full(w, default_start, dtype=np.float32)
    if np.any(any_col):
        last[any_col] = (h - 1 - np.argmax(valid[::-1, any_col], axis=0)).astype(np.float32)
    min_bottom_start = int(np.clip(round(h * 0.66), 0, h - 2))
    last = np.maximum(last, float(min_bottom_start))
    if w > 8:
        radius = max(3, w // 220)
        pad = np.pad(last, (radius, radius), mode="wrap")
        kernel = np.ones(radius * 2 + 1, dtype=np.float32) / float(radius * 2 + 1)
        last = np.convolve(pad, kernel, mode="valid").astype(np.float32)

    for x in range(w):
        y0 = int(np.clip(round(last[x]) + 1, min_bottom_start, h - 1))
        if y0 >= h:
            continue
        col_valid = np.flatnonzero(valid[:, x])
        if col_valid.size:
            start_depth = float(out[int(col_valid[-1]), x])
        else:
            start_depth = 0.35
        start_depth = float(np.clip(start_depth, 0.25, 0.82))
        t = np.linspace(0.0, 1.0, h - y0, dtype=np.float32)
        fill = start_depth + (1.0 - start_depth) * (t ** 0.9)
        seg = out[y0:, x]
        missing = ~valid[y0:, x]
        seg[missing] = np.maximum(seg[missing], fill[missing])
        out[y0:, x] = seg

    return np.clip(out, 0.0, 1.0).astype(np.float32)

def _clean_foreground_depth_from_assets(assets: DerivedAssets | None) -> tuple[Image.Image, Image.Image] | None:
    """Return the foreground object depth crop and alpha crop in source-image space.

    The foreground object already has a Depth Anything estimate in the derived
    source depth bundle.  For pano handoff we should preserve that relative depth
    shape and shift it to the placement depth, not replace it with one flat near
    silhouette.  This helper uses the same hard foreground mask/bbox policy as
    _clean_foreground_rgba_from_assets so color and depth crops line up.
    """
    if assets is None:
        return None
    try:
        src_path = assets.source_rgb or assets.source_original or assets.source_image_path
        mask_path = assets.foreground_mask
        if not (src_path and os.path.isfile(src_path) and mask_path and os.path.isfile(mask_path)):
            return None
        rgb = Image.open(src_path).convert("RGB")
        mask = Image.open(mask_path).convert("L").resize(rgb.size, Image.LANCZOS)
        m = np.asarray(mask, dtype=np.uint8)
        hard = (m >= 96).astype(np.uint8) * 255
        alpha = Image.fromarray(hard, "L")
        alpha = alpha.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1.2))
        bbox = alpha.getbbox()
        if not bbox:
            return None

        src_depth = load_depth_array(assets.depth_float32_npy or assets.depth_float32_tiff or assets.depth_uint16_png)
        if src_depth is None:
            print_log("[panorama] foreground depth shape restore skipped: no source depth array")
            return None
        src_depth_img = Image.fromarray(np.asarray(src_depth, dtype=np.float32), mode="F").resize(rgb.size, Image.BICUBIC)
        depth_crop = src_depth_img.crop(bbox)
        alpha_crop = alpha.crop(bbox)
        return depth_crop, alpha_crop
    except Exception as exc:
        print_log(f"[panorama] foreground depth crop build failed: {exc}")
        return None

def _apply_foreground_depth_override_equirect(depth: np.ndarray, assets: DerivedAssets | None, output_size: tuple[int, int]) -> np.ndarray:
    """Composite foreground depth by shifting its own depth map to placement depth.

    Near is high.  The object depth crop keeps its relative internal depth, then
    we shift/scale it so the object's bottom/base matches the effective pano
    ground depth where the restored foreground is placed.  This avoids the old
    flat white silhouette while keeping the foreground in front of the ground.
    """
    fg0 = _clean_foreground_rgba_from_assets(assets)
    if fg0 is None:
        return depth
    try:
        w, h = output_size
        out = np.asarray(depth, dtype=np.float32).copy()
        target_h = int(round(h * 0.34))
        scale = target_h / max(1, fg0.size[1])
        target_w = max(8, int(round(fg0.size[0] * scale)))
        fg = fg0.resize((target_w, target_h), Image.LANCZOS)
        alpha = np.asarray(fg.getchannel("A"), dtype=np.float32) / 255.0
        x = (w - target_w) // 2
        y = int(round(h * 0.62 - target_h * 0.72))
        y0 = max(0, y); y1 = min(h, y + target_h)
        x0 = max(0, x); x1 = min(w, x + target_w)
        if y1 <= y0 or x1 <= x0:
            return np.clip(out, 0.0, 1.0).astype(np.float32)

        a = alpha[(y0-y):(y1-y), (x0-x):(x1-x)]
        a_img = Image.fromarray((a * 255.0).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(radius=1.1))
        a = np.asarray(a_img, dtype=np.float32) / 255.0

        # Ground/placement anchor: sample just below the subject base, around its
        # center.  This is the depth value the foreground base should match.
        sample_y = min(h - 1, max(0, y1 + max(2, h // 160)))
        sample_x0 = max(0, int(x + target_w * 0.35))
        sample_x1 = min(w, int(x + target_w * 0.65))
        if sample_x1 <= sample_x0:
            sample_x0, sample_x1 = max(0, x0), min(w, x1)
        placement_depth = float(np.nanmedian(out[sample_y:min(h, sample_y + 3), sample_x0:sample_x1]))
        if not np.isfinite(placement_depth):
            placement_depth = 0.62
        target_base_depth = float(np.clip(placement_depth + 0.045, 0.08, 0.94))

        fg_depth_pair = _clean_foreground_depth_from_assets(assets)
        if fg_depth_pair is not None:
            depth_crop_img, alpha_crop_img = fg_depth_pair
            obj_depth = np.asarray(depth_crop_img.resize((target_w, target_h), Image.BICUBIC), dtype=np.float32)
            obj_alpha = np.asarray(alpha_crop_img.resize((target_w, target_h), Image.LANCZOS), dtype=np.float32) / 255.0
            obj_alpha = obj_alpha[(y0-y):(y1-y), (x0-x):(x1-x)]
            obj_depth = obj_depth[(y0-y):(y1-y), (x0-x):(x1-x)]

            valid = (obj_alpha > 0.08) & np.isfinite(obj_depth)
            if np.any(valid):
                vals = obj_depth[valid].astype(np.float32)
                lo = float(np.nanpercentile(vals, 3.0))
                hi = float(np.nanpercentile(vals, 97.0))
                if hi <= lo + 1e-6:
                    obj_norm = np.full_like(obj_depth, target_base_depth, dtype=np.float32)
                else:
                    obj_norm = np.clip((obj_depth - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)

                # Preserve the object's own relative depth, but shift so the lower
                # masked/base area lands at the terrain placement depth.  Limit
                # contrast so the object does not punch unrealistically through the scene.
                rows = np.linspace(0.0, 1.0, obj_norm.shape[0], dtype=np.float32)[:, None]
                base_mask = valid & (rows >= 0.68)
                if not np.any(base_mask):
                    base_mask = valid
                obj_base = float(np.nanmedian(obj_norm[base_mask]))
                contrast = 0.34
                shifted = target_base_depth + (obj_norm - obj_base) * contrast
                # Subject should be in front of terrain, but still keep shape.
                shifted = np.clip(shifted, target_base_depth - 0.18, target_base_depth + 0.26)
                shifted = np.clip(shifted, 0.0, 1.0).astype(np.float32)
                a = np.maximum(a, obj_alpha * 0.96)
            else:
                shifted = np.full_like(a, target_base_depth, dtype=np.float32)
        else:
            # Fallback: shallow vertical gradient, not a flat white blob.
            rows = np.linspace(0.0, 1.0, a.shape[0], dtype=np.float32)[:, None]
            shifted = np.repeat((target_base_depth + (0.5 - rows) * 0.18).astype(np.float32), a.shape[1], axis=1)

        region = out[y0:y1, x0:x1]
        out[y0:y1, x0:x1] = region * (1.0 - a) + shifted * a
        try:
            dbg = Image.fromarray(np.clip(shifted * 255.0, 0, 255).astype(np.uint8), "L")
            _save_progress_image(dbg, "panorama_foreground_shifted_depth_debug.jpg")
        except Exception:
            pass
        print_log(
            "[panorama] foreground depth shifted to placement: "
            f"x={x} y={y} size={(target_w, target_h)} placement_depth={placement_depth:.4f} "
            f"target_base_depth={target_base_depth:.4f}"
        )
        return np.clip(out, 0.0, 1.0).astype(np.float32)
    except Exception as exc:
        print_log(f"[panorama] foreground shifted-depth override failed: {exc}")
        return depth

def _project_terrain_views_to_equirectangular(
    views: list[tuple[str, float, float, Image.Image, np.ndarray]],
    *,
    output_width: int,
    output_height: int,
    fov_degrees: float,
    fallback: Image.Image,
) -> tuple[Image.Image, np.ndarray, np.ndarray]:
    """Simple 4-side cylindrical pano lookup with fill-down.

    Four side views means no true up/down cube faces.  Longitude chooses one of
    front/right/back/left, latitude is clamped into that face, and then semantic
    depth thresholding decides where terrain actually begins.  This avoids the
    bent spike cracks from major-axis cube projection.
    """
    if not views:
        fb_img = fallback.convert("RGB").resize((output_width, output_height), Image.BICUBIC)
        return fb_img, np.zeros((output_height, output_width), dtype=np.float32), np.zeros((output_height, output_width), dtype=bool)

    def _yaw_dist(a: float, b: float) -> float:
        return abs(((a - b + 180.0) % 360.0) - 180.0)

    targets = [("front", 0.0), ("right", 90.0), ("back", 180.0), ("left", 270.0)]
    used: set[int] = set()
    face_data: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for face_name, target_yaw in targets:
        best_i = None
        best_d = 9999.0
        for i, (_name, yaw, _pitch, _img, _depth) in enumerate(views):
            if i in used:
                continue
            d = _yaw_dist(float(yaw), target_yaw)
            if d < best_d:
                best_d = d
                best_i = i
        if best_i is not None:
            used.add(best_i)
            name, yaw, pitch, img, depth = views[best_i]
            face_data[face_name] = (
                np.asarray(img.convert("RGB"), dtype=np.float32),
                np.asarray(depth, dtype=np.float32),
            )
            print_log(f"[panorama] cylindrical terrain side assigned: {face_name} <= {name} yaw={yaw} pitch={pitch}")

    if not face_data:
        fb_img = fallback.convert("RGB").resize((output_width, output_height), Image.BICUBIC)
        return fb_img, np.zeros((output_height, output_width), dtype=np.float32), np.zeros((output_height, output_width), dtype=bool)

    fallback_arr = np.asarray(
        fallback.convert("RGB").resize((output_width, output_height), Image.BICUBIC),
        dtype=np.float32,
    ).copy()
    out = fallback_arr.copy()

    yy, xx = np.meshgrid(
        np.arange(output_height, dtype=np.float32),
        np.arange(output_width, dtype=np.float32),
        indexing="ij",
    )
    u01 = (xx + 0.5) / float(output_width)
    v01 = (yy + 0.5) / float(output_height)
    lon = u01 * (2.0 * math.pi) - math.pi
    lat = (0.5 - v01) * math.pi

    yaw_deg = (np.degrees(lon) + 360.0) % 360.0
    sector = np.floor(((yaw_deg + 45.0) % 360.0) / 90.0).astype(np.int32)
    centers = np.array([0.0, 90.0, 180.0, 270.0], dtype=np.float32)
    center_deg = centers[sector]
    local_deg = ((yaw_deg - center_deg + 180.0) % 360.0) - 180.0
    local_yaw = np.radians(local_deg)

    sx_norm = np.clip(np.tan(local_yaw), -1.0, 1.0)
    sy_norm = np.clip(-np.tan(lat) / np.maximum(1e-4, np.cos(local_yaw)), -1.0, 1.0)

    sampled_color = np.zeros((output_height, output_width, 3), dtype=np.float32)
    sampled_depth_raw = np.zeros((output_height, output_width), dtype=np.float32)

    for idx, face_name in enumerate(("front", "right", "back", "left")):
        if face_name not in face_data:
            continue
        m = sector == idx
        if not np.any(m):
            continue
        img_arr, dep_arr = face_data[face_name]
        ih, iw = img_arr.shape[:2]
        dh, dw = dep_arr.shape[:2]

        px = (sx_norm + 1.0) * 0.5 * (iw - 1)
        py = (sy_norm + 1.0) * 0.5 * (ih - 1)
        ix = np.clip(np.round(px[m]).astype(np.int32), 0, iw - 1)
        iy = np.clip(np.round(py[m]).astype(np.int32), 0, ih - 1)

        dpx = (sx_norm + 1.0) * 0.5 * (dw - 1)
        dpy = (sy_norm + 1.0) * 0.5 * (dh - 1)
        dix = np.clip(np.round(dpx[m]).astype(np.int32), 0, dw - 1)
        diy = np.clip(np.round(dpy[m]).astype(np.int32), 0, dh - 1)

        sampled_color[m] = img_arr[iy, ix]
        sampled_depth_raw[m] = dep_arr[diy, dix].astype(np.float32)
        print_log(f"[panorama] cylindrical side sampled: {face_name} pixels={int(m.sum())}")

    finite = np.isfinite(sampled_depth_raw)
    vals = sampled_depth_raw[finite]
    if vals.size:
        lo = float(np.nanpercentile(vals, 2.0))
        hi = float(np.nanpercentile(vals, 98.0))
    else:
        lo, hi = 0.0, 1.0
    if hi <= lo + 1e-6:
        side_depth = np.zeros_like(sampled_depth_raw, dtype=np.float32)
    else:
        side_depth = np.clip((sampled_depth_raw - lo) / (hi - lo), 0.0, 1.0).astype(np.float32)

    horizon_y = float(PANO_GENERATOR_CONFIG["terrainHorizonY"])
    terrain_candidate = side_depth > 0.065
    terrain_candidate &= ~((v01 < max(0.05, horizon_y - 0.18)) & (side_depth < 0.32))

    valid = np.zeros((output_height, output_width), dtype=bool)
    depth_out = np.zeros((output_height, output_width), dtype=np.float32)

    default_top = int(np.clip(round(output_height * max(0.30, horizon_y - 0.18)), 0, output_height - 2))
    default_bottom = int(np.clip(round(output_height * 0.66), 1, output_height - 1))

    for x in range(output_width):
        ys = np.flatnonzero(terrain_candidate[:, x])
        if ys.size == 0:
            top = default_top
            bottom = default_bottom
        else:
            top = int(ys[0])
            bottom = int(ys[-1])

        if bottom >= top:
            valid[top:bottom + 1, x] = True
            out[top:bottom + 1, x] = sampled_color[top:bottom + 1, x]
            dcol = side_depth[top:bottom + 1, x]
            depth_out[top:bottom + 1, x] = np.clip(0.10 + 0.74 * dcol, 0.0, 0.88)

        fill_start = max(bottom + 1, default_bottom)
        if fill_start < output_height:
            if bottom >= top:
                base_color = out[bottom, x].copy()
                base_depth = float(depth_out[bottom, x])
            else:
                base_color = fallback_arr[min(default_bottom, output_height - 1), x].copy()
                base_depth = 0.34
            for y in range(fill_start, output_height):
                t = (y - fill_start) / max(1, output_height - 1 - fill_start)
                out[y, x] = base_color * (1.0 - 0.22 * t)
                depth_out[y, x] = base_depth + (1.0 - base_depth) * (t ** 0.85)
                valid[y, x] = True

    depth_out = _force_depth_sky_black_by_silhouette(depth_out, threshold=0.055)

    try:
        _save_progress_image(
            Image.fromarray(np.clip(depth_out * 255.0, 0, 255).astype(np.uint8), "L"),
            "panorama_depth_projected_side_detail_debug.jpg",
        )
    except Exception as exc:
        print_log(f"[panorama] projected side depth debug save failed: {exc}")

    print_log(
        "[panorama] cylindrical side pano complete: "
        f"valid_pixels={int(valid.sum())} sky_pixels={int((~valid).sum())}"
    )
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB"), np.clip(depth_out, 0.0, 1.0).astype(np.float32), valid

def _build_terrain_panorama_seed(front: Image.Image, assets: DerivedAssets | None, request: Any, output_width: int, output_height: int) -> tuple[Image.Image, dict[str, Any]]:
    """Build pano seed by rendering perspective heightfield views, then projecting to equirect."""
    palette = _terrain_palette_and_noise(front, assets)
    seed = int(getattr(request, "seed", 0) or 0)
    print_log("[panorama] terrain heightfield build starting")
    heightfield = _build_heightfield(front, assets, palette, seed=seed + 7001)
    heightfield = _prepare_heightfield_for_pano(heightfield, palette)
    print_log(f"[panorama] terrain heightfield built: shape={heightfield.shape} min={float(np.nanmin(heightfield)):.4f} max={float(np.nanmax(heightfield)):.4f}")

    face_size = PANO_GENERATOR_CONFIG["terrainFaceSize"]
    # Strict cardinal mode: four side views at 90-degree spacing.
    # This keeps the terrain/depth scaffold aligned with the 4-view SD repaint
    # stage and avoids the old six-view overlap/ghosting artifacts.
    # No bottom/down view; the continuous equirect fallback owns the floor.
    fov = 90.0
    view_specs = [
        ("front", 0.0, -4.5),
        ("right", 90.0, -4.5),
        ("back", 180.0, -4.5),
        ("left", 270.0, -4.5),
    ]

    print_log("[panorama] terrain perspective view render starting")
    views: list[tuple[str, float, float, Image.Image, np.ndarray]] = []
    face_entries: list[dict[str, str]] = []
    for name, yaw, pitch in view_specs:
        img, d = _render_heightfield_perspective_view(
            heightfield,
            palette,
            yaw_degrees=yaw,
            pitch_degrees=pitch,
            fov_degrees=fov,
            size=face_size,
            name=name,
        )
        # Do not include the foreground in the background/creative seed.
        # It is restored after the background pano is painted; otherwise SDXL
        # keeps reinterpreting the subject as rocks/terrain.
        img_path = os.path.join(_progress_dir(), f"panorama_terrain_rendered_view_{name}.jpg")
        _save_image_path(img, img_path, quality=95)
        saved = save_depth_bundle(d, os.path.join(_progress_dir(), f"panorama_terrain_rendered_depth_view_{name}"))
        views.append((name, yaw, pitch, img, d))
        face_entries.append({
            "name": name,
            "yaw_degrees": str(yaw),
            "pitch_degrees": str(pitch),
            "image": img_path,
            "depth_preview": saved.get("preview_jpg", ""),
            "depth_tiff": saved.get("float32_tiff", ""),
        })

    fallback = _terrain_sky_fallback(output_width, output_height, palette)
    _save_progress_image(fallback, "panorama_terrain_sky_fallback.jpg")
    print_log("[panorama] projecting terrain perspective views to equirect")
    sky_ground, depth, valid_mask = _project_terrain_views_to_equirectangular(
        views,
        output_width=output_width,
        output_height=output_height,
        fov_degrees=fov,
        fallback=fallback,
    )
    del views
    sky_ground = _wrap_blend_equirect_image(sky_ground, band_fraction=0.065)
    _save_progress_image(sky_ground, "panorama_terrain_sky_ground_seed_no_foreground.jpg")
    _save_progress_image(Image.fromarray((valid_mask.astype(np.uint8) * 255), "L"), "panorama_terrain_projection_valid_mask.jpg")

    seed_path = os.path.join(_progress_dir(), "panorama_seed.jpg")
    _save_image_path(sky_ground, seed_path, quality=95)
    _save_progress_image(sky_ground, "panorama_terrain_seed_background_only.jpg")

    # Save stable depth before smoothing.  The current pano mode is "inspired by
    # the card" rather than "place the card/object in the final pano", so do not
    # reinsert foreground/source-object depth into the final depth map.
    depth_no_foreground = _force_depth_sky_black_by_silhouette(np.asarray(depth, dtype=np.float32), threshold=0.055)
    save_depth_bundle(depth_no_foreground, os.path.join(_progress_dir(), "panorama_depth_equirect_stable_no_foreground"))
    depth = depth_no_foreground
    # Do not blur/smooth here; smoothing bleeds gray into the black sky and
    # becomes fake geometry under strong depth guidance.
    smooth_depth = _force_depth_sky_black_by_silhouette(depth, threshold=0.055)
    raw_saved = save_depth_bundle(depth, os.path.join(_progress_dir(), "panorama_depth_equirect_raw"))
    smooth_saved = save_depth_bundle(smooth_depth, os.path.join(_progress_dir(), "panorama_depth_equirect_smooth"))
    depth_manifest = {
        "depth_source": "stable_banded_equirect_depth_with_midground_projected_views",
        "raw": raw_saved,
        "smooth": smooth_saved,
        "heightfield_npy": os.path.join(_progress_dir(), "panorama_terrain_heightfield_float32.npy"),
        "heightfield_tiff": os.path.join(_progress_dir(), "panorama_terrain_heightfield_float32.tiff"),
        "terrain_faces": face_entries,
        "projection_valid_mask": os.path.join(_progress_dir(), "panorama_terrain_projection_valid_mask.jpg"),
        "palette": palette,
        "meters_per_pixel": PANO_GENERATOR_CONFIG["terrainMetersPerPixel"],
        "camera_height_meters": PANO_GENERATOR_CONFIG["terrainCameraHeightMeters"],
        "perspective_fov_degrees": fov,
        "depth_convention": "stable pano depth; sky far, horizon mid/far, floor monotonic without nadir rings, side-view depth blended only in mid-ground, no final foreground/card override in inspired-pano mode; higher values are nearer",
        "controlnet_ready": True,
    }
    save_manifest(os.path.join(_progress_dir(), "panorama_depth_manifest.json"), depth_manifest)
    print_log("[panorama] perspective terrain panorama seed/depth intermediates saved")
    return sky_ground, depth_manifest

def run_panorama_workflow(request: Any, image_runtime_factory: Callable[[], Any], image_request_cls: type) -> Image.Image:
    """Run terrain-heightfield panorama workflow plus final SDXL paint pass."""
    output_width = _workflow_int(request, "output_width", 2048)
    output_height = _workflow_int(request, "output_height", 1024)
    # Low-memory pano mode: build and paint the panorama at a capped working
    # resolution, then upscale the final image for the caller.  The previous
    # 2048x1024 float32 projection/depth buffers plus SDXL pass were causing
    # the worker to get killed after projection on memory-constrained machines.
    work_width = min(output_width, 1536)
    work_height = min(output_height, 768)
    # Frontend progress contract uses the user-specified Steps value.
    # It polls every other step: 0000, 0002, 0004..., then current_image.
    progress_steps = max(2, int(getattr(request, "steps", 20) or 20))
    progress_dir = _progress_dir()
    global _FRONTEND_PROGRESS
    _FRONTEND_PROGRESS = _FrontendStepProgress(progress_steps)
    base_prompt = str(getattr(request, "prompt", "") or "")
    base_prompt, mana_terrain_prompt, mana_tags = _expand_mana_pano_prompt(base_prompt)
    if mana_tags:
        print_log(f"[panorama] mana terrain tags detected: {mana_tags} terrain={mana_terrain_prompt}")
    else:
        print_log(f"[panorama] no mana terrain tags detected; using generic terrain prompt")
    negative = _pano_negative(request)

    print_log(
        f"[panorama] running terrain-heightfield workflow: output={output_width}x{output_height} "
        f"work={work_width}x{work_height} source={bool(getattr(request, 'use_img2img', False))} heic=false"
    )

    derived_assets: DerivedAssets | None = None
    if getattr(request, "use_img2img", False) and getattr(request, "source_image_path", "") and os.path.isfile(request.source_image_path):
        print_log(f"[panorama] deriving source/background/mask/depth before terrain pano: {request.source_image_path}")
        front = ImageOps.exif_transpose(Image.open(request.source_image_path)).convert("RGB")
        derived_assets = derive_source_assets(
            request=request,
            source_image=front,
            source_image_path=str(request.source_image_path),
            asset_dir=os.path.join(progress_dir, "derived_assets"),
            run_rembg=True,
            run_depth=True,
        )
    else:
        print_log("[panorama] no source image; generating text front image with selected SDXL base")
        front = _make_text_front(request, image_runtime_factory, image_request_cls)
        derived_assets = derive_source_assets(
            request=request,
            source_image=front,
            source_image_path="",
            asset_dir=os.path.join(progress_dir, "derived_assets"),
            run_rembg=True,
            run_depth=True,
        )

    _save_progress_image(front, "panorama_input_debug.jpg")
    if _FRONTEND_PROGRESS is not None:
        _FRONTEND_PROGRESS.emit_pre(front, "input")
    _export_inspection_bundles_up_front(derived_assets, front)

    pano_seed, depth_manifest = _build_terrain_panorama_seed(front, derived_assets, request, work_width, work_height)
    if _FRONTEND_PROGRESS is not None:
        _FRONTEND_PROGRESS.emit_pre(pano_seed, "terrain_seed")
    # Fade the source artwork into the initial/front view only.  Do not restore
    # the original foreground/card at the end; this mode generates a pano inspired
    # by the card and lets the viewer spin into the generated world.
    pano_seed_for_sd, proxy_depth_path = _composite_artwork_proxy_into_seed_equirect(
        pano_seed,
        front,
        assets=derived_assets,
        base_depth_manifest=depth_manifest,
        strength=0.68,
    )
    pano_seed_for_sd = _wrap_blend_equirect_image(pano_seed_for_sd, band_fraction=0.065)
    seed_path = os.path.join(progress_dir, "panorama_seed_with_artwork_proxy.jpg")
    _save_image_path(pano_seed_for_sd, seed_path, quality=95)
    if _FRONTEND_PROGRESS is not None:
        _FRONTEND_PROGRESS.emit_pre(pano_seed_for_sd, "proxy_seed")
        # Do not make the UI wait for SD before it sees progress.  Fill the
        # frontend's first-half progress frames with deterministic intermediate
        # images, then reserve the second half for SD previews.
        _FRONTEND_PROGRESS.fill_pre(pano_seed_for_sd)

    pano_type_prompts = PANO_GENERATOR_CONFIG.get("panoTypePrompts", {})
    generic_pano_prompts = pano_type_prompts.get("generic", {}) if isinstance(pano_type_prompts, dict) else {}
    final_prompt_suffix = ""
    if isinstance(generic_pano_prompts, dict):
        final_prompt_suffix = str(generic_pano_prompts.get("finalSuffix", "") or "")
    if not final_prompt_suffix:
        final_prompt_suffix = "seamless 360 panorama inspired by the source artwork, use the source artwork color palette and lighting, transform the card motifs into a surrounding world, small distant structures, ruins, towers, bridges and landmarks across the full horizon, dramatic clouds, moons, stars, painterly fantasy landscape, no text"

    final_prompt = (
        base_prompt
        + ", "
        + mana_terrain_prompt
        + ", "
        + final_prompt_suffix
    ).strip(" ,")
    final_negative_suffix = ""
    if isinstance(generic_pano_prompts, dict):
        final_negative_suffix = str(generic_pano_prompts.get("negativeSuffix", "") or "")
    if not final_negative_suffix:
        final_negative_suffix = "projection seams, square panels, cubemap faces, collage, hard rectangles, exact copied source card, pasted object, text, watermark"

    final_negative = (
        negative
        + ", "
        + final_negative_suffix
    ).strip(" ,")

    # Pano-space final pass: do not go back to cube/perspective space.  The seed
    # already contains many small foreground-extracted motifs and a matching depth
    # guide.  Use a medium img2img strength so SD invents color/details on the
    # strict pano-space structure without restoring/copying the original card.
    try:
        guide_note = f" depth_guide={proxy_depth_path}" if proxy_depth_path else " depth_guide=(none)"
        if _FRONTEND_PROGRESS is not None:
            _FRONTEND_PROGRESS.set_sd_total(max(12, progress_steps))
        print_log(f"[panorama] pano-space constrained final img2img starting: strength={PANO_GENERATOR_CONFIG['panoSpaceFinalStrength']} requested_steps={progress_steps} actual_steps={max(10, min(progress_steps, 16))}{guide_note}")
        final = _render_reprojected_pano_refine_pass(
            request=request,
            image_runtime_factory=image_runtime_factory,
            image_request_cls=image_request_cls,
            pano=pano_seed_for_sd,
            progress_dir=progress_dir,
            prompt=(
                final_prompt
                + ", preserve the exact 2:1 equirectangular panorama projection and horizon geometry, do not bend or recompose perspective lines, use the depth guide as strict structural control, add color detail only onto the existing scaffold, add atmospheric fantasy details on terrain and sky without changing the panorama layout, include several larger grounded foreground structures lower in the scene, include readable mid-ground structures, keep distant landmarks small, populate the full 360 scene, no wide poster composition"
            ),
            negative=(
                final_negative
                + ", single giant foreground object, centered poster composition, full-card copy, close-up object, normal landscape crop, bent panorama geometry, warped horizon, curved buildings, wide poster perspective, fisheye painting, black depth cracks, vertical cutout silhouettes, pasted repeated character"
            ),
            steps=max(10, min(progress_steps, 16)),
            strength=PANO_GENERATOR_CONFIG["panoSpaceFinalStrength"],
            control_depth_path=proxy_depth_path,
        )
        # Final color repair happens BEFORE depth regeneration.  This repaired
        # image is the only source of truth for the exported final depth.
        final = _wrap_blend_equirect_image(final.convert("RGB"), band_fraction=0.055)
        _save_progress_image(final, "panorama_final_debug.jpg")
        print_log("[panorama] final foreground/card restore disabled; pano is inspired by the source artwork")
        if final.size != (output_width, output_height):
            low_path = os.path.join(progress_dir, "panorama_final_lowmem_working.jpg")
            _save_image_path(final, low_path, quality=96)
            print_log(f"[panorama] upscaling final pano from {final.size[0]}x{final.size[1]} to {output_width}x{output_height}")
            final = final.resize((output_width, output_height), Image.LANCZOS)
            final = _wrap_blend_equirect_image(final.convert("RGB"), band_fraction=0.055)
        _save_progress_image(final, "panorama_final_repaired_for_depth.jpg")
        final_path = os.path.join(progress_dir, "panorama_final.jpg")
        _save_image_path(final, final_path, quality=96)
        if _FRONTEND_PROGRESS is not None:
            _FRONTEND_PROGRESS.fill_remaining(final)
        save_current_image_for_frontend(final)
        print_log(f"[panorama] final repaired pano saved; depth will be regenerated from this image: {final_path}")
    except Exception as exc:
        print_log(f"[panorama] pano-space final paint failed; returning terrain seed fallback: {exc}")
        final = _wrap_blend_equirect_image(pano_seed_for_sd.convert("RGB"), band_fraction=0.075)
        if final.size != (output_width, output_height):
            final = final.resize((output_width, output_height), Image.LANCZOS)
        final_path = os.path.join(progress_dir, "panorama_final_fallback_artwork_proxy.jpg")
        _save_image_path(final, final_path, quality=96)
        if _FRONTEND_PROGRESS is not None:
            _FRONTEND_PROGRESS.fill_remaining(final)
        save_current_image_for_frontend(final)

    # The repaired final SD/img2img pano is the source of truth for exported pano depth.
    # Do this after all final color repair/wrap cleanup, not before.
    # Projected/synthetic side depth is kept inside the manifest as scaffold/debug.
    print_log("[panorama] regenerating final depth AFTER final pano repair")
    depth_manifest = _regenerate_final_panorama_depth_from_final_color(final, request, progress_dir, depth_manifest)

    shadowbox_background_path = _save_panorama_background_to_shadowbox(final, final_path, progress_dir)
    shadowbox_generator_config_path = _save_pano_generator_config_to_shadowbox(progress_dir)
    shadowbox_depth_assets = _copy_panorama_depth_to_shadowbox(depth_manifest, progress_dir)
    shadowbox_asset_list = _collect_shadowbox_panorama_asset_list(
        progress_dir,
        extra_paths=[
            final_path,
            seed_path,
            shadowbox_background_path,
            shadowbox_generator_config_path,
            *list(shadowbox_depth_assets.values()),
        ],
    )
    shadowbox_asset_list_path = _write_shadowbox_panorama_asset_list(progress_dir, shadowbox_asset_list)

    try:
        handoff_manifest_path = os.path.join(progress_dir, "panorama_ios_handoff_manifest.json")
        handoff_manifest = {
            "heic_export": {"attempted": False, "reason": "HEIC authoring is handled by iOS app"},
            "final_color_jpg": final_path,
            "shadowbox_panorama_background_jpg": shadowbox_background_path,
            "shadowbox_panorama_generator_config_json": shadowbox_generator_config_path,
            "shadowbox_panorama_asset_list_json": shadowbox_asset_list_path,
            "shadowbox_panorama_assets": shadowbox_asset_list,
            "asset_list": shadowbox_asset_list,
            "shadowbox_panorama_depth": shadowbox_depth_assets,
            "panorama_seed_jpg": seed_path,
            "depth_manifest": depth_manifest,
            "derived_assets_manifest": getattr(derived_assets, "manifest_path", "") if derived_assets is not None else "",
            "intermediate_policy": "terrain, face, heightfield, depth, seed, and final images are saved in Progress/Images; shadowbox handoff is organized into shadowbox/composite and shadowbox/panorama",
        }
        handoff_manifest = _manifest_make_relative(handoff_manifest, handoff_manifest_path)
        save_manifest(handoff_manifest_path, handoff_manifest)
        print_log(f"[panorama] iOS HEIC handoff manifest saved with JSON-relative paths: {handoff_manifest_path}")
    except Exception as exc:
        print_log(f"[panorama] iOS HEIC handoff manifest save failed: {exc}")

    print_log("[panorama] HEIC export skipped: handled by iOS app; final color/depth sidecars remain available")
    print_log(
        f"[panorama] workflow complete: final_size={final.size[0]}x{final.size[1]} "
        f"depth_available={bool(depth_manifest)}"
    )
    return final
