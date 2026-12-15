"""
psd_to_cinter_template.py

PSD -> Cinter Template JSON exporter with CinterUI schema + bindings.

MODEL (Views + Shared):
- Top-level group "Views" contains one or more view groups (Front, Back, ControlNet, etc.)
- Top-level group "Shared" contains groups/layers shared across views (Identity, Background, etc.)

Output includes:
    - template["views"] = { "order": [...], "items": { "<viewKey>": <layerNode>, ... } }
    - template["shared"] = <layerNode> (optional)
    - template["bindings"] keyed by layer index, each binding includes {"view": "<viewKey>" | None, "shared": bool}
    - template["cinterui"]["panel"]["sections"] merged across Shared + all views by section title
    - template["diagnostics"] with discovered controls/sections and warnings

Control conventions (layer name tags):
- (text) (textarea) (checkbox) (artwork) (image) (popup) (select:NAME) (hidden) (button) (image button)
- numeric triple (min,max,step) anywhere in parentheses => range slider
- (display) => read-only in UI (still bound for rendering)
- group modifiers: (open) (closed) (hidden) (flatten)

Flattening:
- Groups named "Background" OR tagged (flatten) produce node["composite_image"]
- Flattened groups are PRUNED: their children are not serialized into JSON (no round-trip spam)

Image export modes:
- export_images="none"      -> only thumbnail
- export_images="flattened" -> export only composite_image PNGs for flattened groups
- export_images="all"       -> export per-layer PNGs + composites (debug)
"""

import os
import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from psd_tools import PSDImage
from psd_tools.constants import Tag


# -----------------------------
# Naming / parsing helpers
# -----------------------------
if __package__:
    from .template_controls import (
        split_base_and_parens,
        has_tag,
        paren_words,
        has_paren_word,
        parse_range_triple,
        parse_select_tag,
        jsonify_key,
        parse_group_open,
        group_is_hidden,
        group_is_flatten,
        clean_group_title,
        parse_checkbox_default,
        parse_control_descriptor,
        walk_layers_for_ui_and_bindings,
        _finalize_sections,
    )
else:
    from template_controls import (
        split_base_and_parens,
        has_tag,
        paren_words,
        has_paren_word,
        parse_range_triple,
        parse_select_tag,
        jsonify_key,
        parse_group_open,
        group_is_hidden,
        group_is_flatten,
        clean_group_title,
        parse_checkbox_default,
        parse_control_descriptor,
        walk_layers_for_ui_and_bindings,
        _finalize_sections,
    )


def extract_type_layer_text(layer) -> str:
    try:
        return layer.engine_dict["Editor"]["Text"].value
    except Exception:
        try:
            return str(getattr(layer, "text", "") or "")
        except Exception:
            return ""


# -----------------------------
# JSON-ability helpers (fix psd-tools Bool, etc.)
# -----------------------------
def to_jsonable(v):
    """
    Convert psd-tools descriptor scalar types (Bool, Integer, Float, Enum, etc.)
    into plain Python types so json.dumps() won't explode.
    Works recursively on dict/list/tuple.
    """
    if isinstance(v, dict):
        return {str(to_jsonable(k)): to_jsonable(val) for k, val in v.items()}
    if isinstance(v, (list, tuple)):
        return [to_jsonable(x) for x in v]

    if v is None or isinstance(v, (str, int, float, bool)):
        return v

    if hasattr(v, "value"):
        try:
            return to_jsonable(v.value)
        except Exception:
            pass

    # best-effort coercions
    try:
        return int(v)
    except Exception:
        pass
    try:
        return float(v)
    except Exception:
        pass

    return str(v)


# -----------------------------
# PSD style extraction
# -----------------------------
def extract_color_fill_and_stroke(layer, layer_data: Dict[str, Any]) -> None:
    # Fill color
    try:
        if Tag.SOLID_COLOR_SHEET_SETTING in layer.tagged_blocks:
            descriptor = layer.tagged_blocks.get_data(Tag.SOLID_COLOR_SHEET_SETTING)
            if b"Clr " in descriptor:
                color_data = descriptor[b"Clr "]
                layer_data["R"] = int(color_data[b"Rd  "])
                layer_data["G"] = int(color_data[b"Grn "])
                layer_data["B"] = int(color_data[b"Bl  "])
    except Exception:
        pass

    # Stroke effect
    try:
        if layer.has_effects():
            for effect in layer.effects:
                if getattr(effect, "name", "") == "Stroke":
                    color_data = effect.color
                    layer_data["STROKE_R"] = int(color_data[b"Rd  "])
                    layer_data["STROKE_G"] = int(color_data[b"Grn "])
                    layer_data["STROKE_B"] = int(color_data[b"Bl  "])
                    layer_data["STROKE_WIDTH"] = float(getattr(effect, "size", 0) or 0)
    except Exception:
        pass


def extract_type_style(layer, layer_data: Dict[str, Any]) -> None:
    def first_int(value, default: Optional[int] = None) -> Optional[int]:
        if value is None:
            return default
        try:
            return int(to_jsonable(value))
        except Exception:
            try:
                return int(value)
            except Exception:
                return default

    def get_paragraph_justification(engine_dict: Dict[str, Any]) -> Optional[int]:
        """Return Photoshop paragraph justification when present.

        IMPORTANT: StyleRunAlignment is a character/style-run value and is not
        the paragraph text alignment used by Photoshop for left/right/center
        text layout.  Paragraph alignment lives under ParagraphRun.

        Known mapping used by the renderer:
            0 = left
            1 = right
            2 = center
        """
        paragraph_run = (engine_dict or {}).get("ParagraphRun", {}) or {}
        run_array = paragraph_run.get("RunArray", []) or []

        for run in run_array:
            try:
                sheet = (run or {}).get("ParagraphSheet", {}) or {}
                props = sheet.get("Properties", {}) or sheet.get("DefaultStyleSheet", {}) or {}

                # psd-tools/Photoshop descriptors have used a few spellings in
                # different exports.  Keep this intentionally broad, but only
                # write layer_data["alignment"] from the paragraph run.
                for key in (
                    "Justification",
                    "justification",
                    "Alignment",
                    "alignment",
                    "TextJustification",
                    "textJustification",
                ):
                    if key in props:
                        v = first_int(props.get(key), None)
                        if v is not None:
                            return v
            except Exception:
                continue

        return None

    try:
        layer_text = extract_type_layer_text(layer)
        layer_data["text"] = layer_text

        fontset = layer.resource_dict.get("FontSet", None)
        runlength = layer.engine_dict["StyleRun"]["RunLengthArray"]
        rundata = layer.engine_dict["StyleRun"]["RunArray"]

        paragraph_alignment = get_paragraph_justification(layer.engine_dict)
        if paragraph_alignment is not None:
            layer_data["alignment"] = paragraph_alignment
            layer_data["alignment_source"] = "ParagraphRun.ParagraphSheet.Properties.Justification"

        for _length, style in zip(runlength, rundata):
            stylesheet = style["StyleSheet"]["StyleSheetData"]
            if fontset is not None:
                layer_data["font"] = fontset[stylesheet["Font"]]["Name"].value

            layer_data["font_size"] = int(stylesheet.get("FontSize", 18))
            layer_data["bold"] = int(stylesheet.get("FauxBold", 0))
            layer_data["italic"] = int(stylesheet.get("FauxItalic", 0))
            layer_data["underline"] = int(to_jsonable(stylesheet.get("Underline", 0)))
            layer_data["strikethrough"] = int(to_jsonable(stylesheet.get("Strikethrough", 0)))

            # Keep the old StyleRunAlignment value for diagnostics only.  Do not
            # use it as layer_data["alignment"]; it is not paragraph alignment.
            style_run_alignment = first_int(stylesheet.get("StyleRunAlignment", None), None)
            if style_run_alignment is not None:
                layer_data["style_run_alignment"] = style_run_alignment

            # Conservative fallback: if Photoshop did not expose a ParagraphRun
            # justification, default to left rather than using StyleRunAlignment.
            if "alignment" not in layer_data:
                layer_data["alignment"] = 0
                layer_data["alignment_source"] = "default-left"

            fill = stylesheet.get("FillColor", {}).get("Values", None)
            if fill and len(fill) >= 4:
                layer_data["R"] = int(fill[1])
                layer_data["G"] = int(fill[2])
                layer_data["B"] = int(fill[3])
            break
    except Exception as e:
        try:
            layer_data["text"] = extract_type_layer_text(layer)
        except Exception:
            pass
        layer_data["type_style_error"] = str(e)


# -----------------------------
# Layer tree build (view/shared)
# -----------------------------
def build_layer_node(
    layer,
    next_index: List[int],
    layer_png_dir: Optional[str],
    psd_obj: PSDImage,
    view: Optional[str],
    shared: bool,
    export_images: str,
    prune_flatten_children: bool = True,
) -> Dict[str, Any]:
    idx = next_index[0]
    next_index[0] += 1

    node: Dict[str, Any] = {
        "name": getattr(layer, "name", ""),
        "index": idx,
        "kind": getattr(layer, "kind", ""),
        "top": int(getattr(layer, "top", 0) or 0),
        "bottom": int(getattr(layer, "bottom", 0) or 0),
        "left": int(getattr(layer, "left", 0) or 0),
        "right": int(getattr(layer, "right", 0) or 0),
        "blend_mode": str(getattr(layer, "blend_mode", "")),
        "opacity": float(getattr(layer, "opacity", 255) if getattr(layer, "opacity", None) is not None else 255),
        "visible": bool(getattr(layer, "visible", True)),
        "clipping": bool(getattr(layer, "clipping", False)),
    }
    if view is not None:
        node["view"] = view
    if shared:
        node["shared"] = True

    kind = str(node["kind"]).lower()

    if kind == "solidcolorfill":
        extract_color_fill_and_stroke(layer, node)
    elif kind == "type":
        extract_type_style(layer, node)

    if kind == "group":
        should_flatten = group_is_flatten(node["name"])

        # If flattened: optionally export ONE composite image
        if should_flatten:
            node["flattened"] = True
            if export_images in ("flattened", "all") and layer_png_dir:
                os.makedirs(layer_png_dir, exist_ok=True)
                out_name = f"{idx:04d} {node['name']}.png"
                out_path = os.path.join(layer_png_dir, out_name)
                try:
                    grp_img = layer.composite(viewport=None, force=True)
                    if os.path.exists(out_path):
                        os.remove(out_path)
                    grp_img.save(out_path)
                    node["composite_image"] = out_name
                except Exception:
                    # fallback crop full psd composite
                    try:
                        full = psd_obj.composite()
                        w, h = full.width, full.height
                        left = max(0, int(node.get("left", 0)))
                        top = max(0, int(node.get("top", 0)))
                        right = min(w, int(node.get("right", w)))
                        bottom = min(h, int(node.get("bottom", h)))
                        if right > left and bottom > top:
                            crop = full.crop((left, top, right, bottom))
                            if os.path.exists(out_path):
                                os.remove(out_path)
                            crop.save(out_path)
                            node["composite_image"] = out_name
                    except Exception:
                        pass

            # PRUNE children from JSON for flattened groups
            if prune_flatten_children:
                return node

        # Normal group (or flattened-but-not-pruned): recurse children
        node["layers"] = []
        try:
            for child in layer:
                node["layers"].append(
                    build_layer_node(
                        child,
                        next_index,
                        layer_png_dir,
                        psd_obj,
                        view=view,
                        shared=shared,
                        export_images=export_images,
                        prune_flatten_children=prune_flatten_children,
                    )
                )
        except Exception as error:
            raise RuntimeError(
                f"Unable to export child layers for group {node['name']!r}"
            ) from error

        return node

    # Non-group: export all visible pixel/image layers in flattened/all mode.
    # Text and solid color layers remain JSON-rendered, not raster-exported.
    if export_images in ("flattened", "all") and layer_png_dir:
        try:
            is_visible = bool(getattr(layer, "visible", True))
            is_pixel_like = kind in ("pixel", "smartobject", "shape")

            if is_pixel_like and (is_visible or not prune_flatten_children):
                os.makedirs(layer_png_dir, exist_ok=True)
                out_name = f"{idx:04d} {node['name']}.png"
                out_path = os.path.join(layer_png_dir, out_name)

                img = layer.composite(viewport=None, force=True)
                if img is not None:
                    if os.path.exists(out_path):
                        os.remove(out_path)
                    img.save(out_path)
                    node["img"] = out_name
        except Exception as e:
            node["export_error"] = str(e)

    return node


# -----------------------------
# CinterUI schema + bindings (merged)
# -----------------------------
# -----------------------------
# Identifire plugin/registry packaging helpers
# -----------------------------
IDENTIFIRE_BUILTINS: Dict[str, Dict[str, Any]] = {
    "UCREG-SCRY": {
        "plugin_id": "UCREG-SCRY",
        "card_game_name": "Magic: The Gathering",
        "data_source_name": "Scryfall",
        "display_name": "Magic: The Gathering / Scryfall",
        "publisher_code": "WIZCST",
        "uci_type_code": "SCRY",
        "api_docs_url": "https://scryfall.com/docs/api",
        "collection_scope": "identifire-scry",
        "registry_index": "WIZCST",
    },
    "UCREG-PTCG": {
        "plugin_id": "UCREG-PTCG",
        "card_game_name": "Pokémon TCG",
        "data_source_name": "Pokemon",
        "display_name": "Pokémon TCG / Pokemon",
        "publisher_code": "POKEMN",
        "uci_type_code": "PTCG",
        "api_docs_url": "https://docs.pokemontcg.io/",
        "collection_scope": "identifire-ptcg",
        "registry_index": "POKEMN",
    },
    "UCREG-YGDB": {
        "plugin_id": "UCREG-YGDB",
        "card_game_name": "Yu-Gi-Oh!",
        "data_source_name": "YGOPRODeck",
        "display_name": "Yu-Gi-Oh! / YGOPRODeck",
        "publisher_code": "KONAMI",
        "uci_type_code": "YGDB",
        "api_docs_url": "https://ygoprodeck.com/api-guide/",
        "collection_scope": "identifire-ygdb",
        "registry_index": "KONAMI",
    },
}


def _find_registry_manifest_for_psd(psd_path: str) -> Optional[Dict[str, Any]]:
    candidates: List[Path] = []
    try:
        p = Path(psd_path).resolve()
        for parent in [p.parent] + list(p.parents):
            candidates.append(parent / "Builds" / "Registry" / "Output" / "RegistryManifest.json")
            candidates.append(parent / "Registry" / "RegistryManifest.json")
            candidates.append(parent / "RegistryManifest.json")
    except Exception:
        pass

    seen = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        try:
            if candidate.is_file():
                with candidate.open("r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    data["__manifest_path"] = str(candidate)
                    data["__registry_root"] = str(candidate.parent)
                    return data
        except Exception:
            continue
    return None


def _registry_manifest_entry(manifest: Optional[Dict[str, Any]], publisher_code: str) -> Optional[Dict[str, Any]]:
    if not isinstance(manifest, dict):
        return None
    wanted = f"zips/{publisher_code}.zip".lower()
    for entry in manifest.get("files", []) or []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("path") or "").replace("\\", "/").lower() == wanted:
            return entry
    return None


def _find_registry_archive_for_psd(psd_path: str, publisher_code: str, manifest: Optional[Dict[str, Any]], entry: Optional[Dict[str, Any]]) -> Optional[Path]:
    publisher_code = str(publisher_code or "").strip().upper()
    if not publisher_code:
        return None

    if isinstance(manifest, dict) and isinstance(entry, dict):
        try:
            registry_root = Path(str(manifest.get("__registry_root") or ""))
            archive_path = registry_root / str(entry.get("path") or "")
            if archive_path.is_file():
                return archive_path
        except Exception:
            pass

    try:
        p = Path(psd_path).resolve()
        for parent in [p.parent] + list(p.parents):
            for rel in (
                Path("Builds") / "Registry" / "Output",
                Path("Builds") / "Registry" / "Output" / "zips",
                Path("Registry"),
                Path("Registry") / "zips",
            ):
                candidate = parent / rel / f"{publisher_code}.zip"
                if candidate.is_file():
                    return candidate
    except Exception:
        pass
    return None


def _strip_identifire_registry_transient_paths(contract: Optional[Dict[str, Any]]) -> None:
    if not isinstance(contract, dict):
        return
    registry = contract.get("registry")
    if not isinstance(registry, dict):
        return
    for key in ("source_path", "manifest_path"):
        registry.pop(key, None)


def _identifire_contract_for_template(template_name: str, psd_path: str, diagnostics: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    name = str(template_name or "").strip()
    cfg = IDENTIFIRE_BUILTINS.get(name.upper())
    if not cfg:
        return None

    contract = dict(cfg)
    contract.setdefault("template_name", name)
    contract.setdefault("source_template_name", "IMPORT-Timestamp")
    contract.setdefault("source_type_code", "SRCI")
    contract.setdefault("auto_crop_on_import", True)
    contract.setdefault("crop_aspect", "2.5:3.5")
    contract.setdefault("save_source_card", True)
    contract.setdefault("save_identified_card", True)

    publisher_code = str(contract.get("publisher_code") or "").strip().upper()
    archive_name = f"{publisher_code}.zip" if publisher_code else ""
    manifest = _find_registry_manifest_for_psd(psd_path)
    entry = _registry_manifest_entry(manifest, publisher_code)
    archive_path = _find_registry_archive_for_psd(psd_path, publisher_code, manifest, entry)

    contract["registry"] = {
        "asset_role": "identifire-registry-archive",
        "publisher_code": publisher_code,
        "archive_name": archive_name,
        "archive_path": archive_name,
        "archive_sha256": str(entry.get("sha256") or "") if isinstance(entry, dict) else "",
        "archive_size": int(entry.get("size") or 0) if isinstance(entry, dict) else (archive_path.stat().st_size if archive_path and archive_path.is_file() else 0),
        "manifest_digest": str(manifest.get("digest") or "") if isinstance(manifest, dict) else "",
    }
    if archive_path and archive_path.is_file():
        contract["registry"]["source_path"] = str(archive_path)
    else:
        diagnostics.setdefault("warnings", []).append(
            f"Identifire registry archive not found for {publisher_code}; expected relative runtime path Builds/Registry/Output/{archive_name}"
        )

    return contract



def _stage_identifire_registry_asset(
    contract: Optional[Dict[str, Any]],
    json_path: str,
    diagnostics: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Copy the Identifire registry archive into the generated template folder.

    The plugin package must be self-contained: PSD/template JSON + plugin
    metadata + registry archive asset.  The archive may be named anything in the
    staging area, but the packaged logical name is <PUBLISHER>.zip so Desktop
    and iOS can consume the same zip layout.
    """
    if not isinstance(contract, dict):
        return None
    registry = contract.get("registry")
    if not isinstance(registry, dict):
        return None

    source_path = str(registry.get("source_path") or "").strip()
    publisher_code = str(registry.get("publisher_code") or contract.get("publisher_code") or "").strip().upper()
    if not source_path:
        diagnostics.setdefault("warnings", []).append(
            f"Identifire registry archive source path missing for {publisher_code or contract.get('plugin_id') or 'plugin'}"
        )
        return None

    try:
        source = Path(source_path)
        if not source.is_file():
            diagnostics.setdefault("warnings", []).append(
                f"Identifire registry archive not found: {source}"
            )
            return None

        if not publisher_code:
            publisher_code = source.stem.upper()
        archive_name = f"{publisher_code}.zip"

        template_dir = Path(json_path).resolve().parent
        asset_dir = template_dir / "Assets" / "Registry"
        asset_dir.mkdir(parents=True, exist_ok=True)
        dest = asset_dir / archive_name

        # Avoid re-copying huge registry zips when regeneration touches only JSON.
        should_copy = True
        if dest.is_file():
            try:
                should_copy = dest.stat().st_size != source.stat().st_size
            except Exception:
                should_copy = True
        if should_copy:
            shutil.copy2(str(source), str(dest))

        relative_path = dest.relative_to(template_dir).as_posix()
        asset = {
            "role": "identifire-registry-archive",
            "asset_role": "identifire-registry-archive",
            "type": "archive",
            "publisher_code": publisher_code,
            "name": archive_name,
            "filename": archive_name,
            "path": relative_path,
            "relative_path": relative_path,
            "source_filename": source.name,
            "sha256": str(registry.get("archive_sha256") or ""),
            "size": int(registry.get("archive_size") or 0),
            "manifest_digest": str(registry.get("manifest_digest") or ""),
        }
        registry["archive_name"] = archive_name
        registry["asset_path"] = relative_path
        registry["relative_asset_path"] = relative_path
        registry["packaged_path"] = relative_path
        registry["source_filename"] = source.name
        registry["embedded"] = True
        diagnostics.setdefault("identifire_registry_assets", []).append(asset)
        _strip_identifire_registry_transient_paths(contract)
        print(f"[IdentifireRegistryAssets] embedded registry archive asset for {contract.get('plugin_id') or publisher_code}: {dest}")
        return asset
    except Exception as e:
        diagnostics.setdefault("warnings", []).append(
            f"Identifire registry archive staging failed for {publisher_code or contract.get('plugin_id') or 'plugin'}: {e}"
        )
        print(f"[IdentifireRegistryAssets] staging failed: {e}")
        return None

# -----------------------------
# Main export
# -----------------------------
def psd_to_json(
    psd_path: str,
    thumb_path: str,
    json_path: str,
    export_images: str = "flattened",   # "none" | "flattened" | "all"
    prune_flatten_children: bool = True,
) -> str:
    psd = PSDImage.open(psd_path)

    # Thumbnail (always)
        # Thumbnail/card image (always)
    # This MUST create thumb_path. Do not hide failures here because
    # initializeServer depends on this file existing immediately after psd_to_json().
    try:
        if os.path.exists(thumb_path):
            os.remove(thumb_path)

        composite = psd.composite()
        if composite is None:
            raise RuntimeError("psd.composite() returned None")

        os.makedirs(os.path.dirname(thumb_path) or ".", exist_ok=True)

        if str(thumb_path).lower().endswith((".jpg", ".jpeg")):
            composite = composite.convert("RGB")

        composite.save(thumb_path)

        if not os.path.isfile(thumb_path):
            raise RuntimeError("psd.composite().save() returned but output file does not exist")

    except Exception as e:
        raise RuntimeError(
            "PSD thumbnail/card image export failed: "
            + str(psd_path)
            + " -> "
            + str(thumb_path)
            + " : "
            + str(e)
        ) from e

    os.makedirs(os.path.dirname(json_path) or ".", exist_ok=True)

    layer_png_dir = None
    if export_images in ("flattened", "all"):
        layer_png_dir = os.path.join(os.path.dirname(json_path), "layers")

    next_index = [0]

    # find top-level Views/Shared
    views_group = None
    shared_group = None
    root_order = []
    for layer in psd:
        name = getattr(layer, "name", "") or ""
        base, _ = split_base_and_parens(name)
        base_l = base.strip().lower()
        if str(getattr(layer, "kind", "")).lower() == "group" and base_l == "views":
            if views_group is not None:
                raise ValueError("PSD has more than one top-level Views group")
            views_group = layer
            root_order.append("views")
        elif str(getattr(layer, "kind", "")).lower() == "group" and base_l == "shared":
            if shared_group is not None:
                raise ValueError("PSD has more than one top-level Shared group")
            shared_group = layer
            root_order.append("shared")

    views: Dict[str, Dict[str, Any]] = {}
    view_order: List[str] = []

    if views_group is not None:
        for view_layer in views_group:
            if str(getattr(view_layer, "kind", "")).lower() != "group":
                continue
            vname = getattr(view_layer, "name", "") or "View"
            vbase, _ = split_base_and_parens(vname)
            vkey = jsonify_key(vbase or vname)
            vnode = build_layer_node(
                view_layer,
                next_index,
                layer_png_dir,
                psd_obj=psd,
                view=vkey,
                shared=False,
                export_images=export_images,
                prune_flatten_children=prune_flatten_children,
            )
            views[vkey] = vnode
            view_order.append(vkey)

    shared_node = None
    if shared_group is not None:
        shared_node = build_layer_node(
            shared_group,
            next_index,
            layer_png_dir,
            psd_obj=psd,
            view=None,
            shared=True,
            export_images=export_images,
            prune_flatten_children=prune_flatten_children,
        )

    tpl: Dict[str, Any] = {
        "width": int(getattr(psd, "width", 0) or 0),
        "height": int(getattr(psd, "height", 0) or 0),
        "depth": int(getattr(psd, "depth", 0) or 0),
        "color_mode": str(getattr(psd, "color_mode", "")),
        "root_order": root_order,  # PSD top-to-bottom stacking of Views and Shared.
        "views": {
            "order": view_order,
            "items": views,
        },
        "shared": shared_node,
    }

    sections: List[Dict[str, Any]] = []
    merged_sections: Dict[str, Dict[str, Any]] = {}
    bindings: Dict[str, Dict[str, Any]] = {}

    diagnostics: Dict[str, Any] = {
        "views_found": list(view_order),
        "has_shared": bool(shared_node is not None),
        "export_images": export_images,
        "prune_flatten_children": bool(prune_flatten_children),
        "controls": [],
        "warnings": [],
    }

    template_name = Path(psd_path).stem
    identifire_contract = _identifire_contract_for_template(template_name, psd_path, diagnostics)
    if identifire_contract:
        tpl["pluginType"] = "identifire"
        tpl["kind"] = "registry"
        tpl["cardType"] = "source-registry-card"
        tpl["workspaceRoles"] = ["template", "collection", "identifire-registry"]
        tpl["identifireContract"] = identifire_contract
        tpl["templatePlugin"] = {
            "id": identifire_contract.get("plugin_id") or template_name,
            "templateName": template_name,
            "name": identifire_contract.get("display_name") or template_name,
            "label": identifire_contract.get("display_name") or template_name,
            "kind": "registry",
            "pluginType": "identifire",
            "cardType": "source-registry-card",
            "workspaceRoles": ["template", "collection", "identifire-registry"],
            "priority": 20,
        }
        registry_asset = _stage_identifire_registry_asset(identifire_contract, json_path, diagnostics)
        _strip_identifire_registry_transient_paths(identifire_contract)
        if registry_asset:
            tpl.setdefault("assets", []).append(registry_asset)
            tpl.setdefault("pluginAssets", []).append(registry_asset)
            tpl["templatePlugin"].setdefault("assets", []).append(registry_asset)

    # walk Shared first
    if shared_node is not None:
        for child in (shared_node.get("layers") or []):
            walk_layers_for_ui_and_bindings(
                child,
                sections_out=sections,
                merged_sections=merged_sections,
                bindings_out=bindings,
                diagnostics=diagnostics,
                current_section=None,
                parent_hidden=False,
                view=None,
                shared=True,
            )

    # walk each view
    for vkey in view_order:
        vnode = views.get(vkey)
        if not vnode:
            continue
        for child in (vnode.get("layers") or []):
            walk_layers_for_ui_and_bindings(
                child,
                sections_out=sections,
                merged_sections=merged_sections,
                bindings_out=bindings,
                diagnostics=diagnostics,
                current_section=None,
                parent_hidden=False,
                view=vkey,
                shared=False,
            )

    _finalize_sections(sections, diagnostics)

    if not view_order:
        diagnostics["warnings"].append("No view groups found under top-level 'Views'.")
    if shared_node is None:
        diagnostics["warnings"].append("No top-level 'Shared' group found (optional).")

    tpl["bindings"] = bindings
    tpl["cinterui"] = {
        "panel": {"sections": sections},
        "sources": {},
    }
    tpl["diagnostics"] = diagnostics

    tpl = to_jsonable(tpl)
    json_string = json.dumps(tpl, indent=2, ensure_ascii=False)

    if os.path.exists(json_path):
        os.remove(json_path)
    with open(json_path, "w", encoding="utf-8") as f:
        f.write(json_string)

    return json_string


# -----------------------------
# Cinter HTTP command entrypoint
# -----------------------------
def psd_to_json_command(cinter):
    from pathlib import Path
    from cf.io.CinterLog import print_log
    import urllib

    print_log("psd_to_json")
    offset = len("psd_json?")

    prompt1 = cinter.commandString[offset:]
    prompt_array = prompt1.split(", ")
    del prompt_array[:2]
    prompt = " ".join(prompt_array)

    psd_filename = urllib.parse.unquote(prompt)

    my_data_folder = os.path.expanduser("~/CIIData/")
    psd_folder = os.path.join(my_data_folder, "Templates")
    psd_path = os.path.join(psd_folder, "PSD", psd_filename)

    out_folder = os.path.join(psd_folder, "JSON", psd_filename)
    os.makedirs(out_folder, exist_ok=True)

    psd_basename = Path(psd_filename).stem
    json_path = os.path.join(out_folder, f"{psd_basename}.json")
    thumb_path = os.path.join(out_folder, f"{psd_basename}.png")

    # Default: ONLY export flattened composites (Background, (flatten)), NOT all layer PNGs
    json_string = psd_to_json(
        psd_path,
        thumb_path,
        json_path,
        export_images="flattened",     # change to "none" or "all" if you want
        prune_flatten_children=True,
    )

    if hasattr(cinter, "httpRequest"):
        cinter.httpRequest.send_response(200)
        cinter.httpRequest.send_header("Content-type", "text/plain")
        cinter.httpRequest.end_headers()
        cinter.httpRequest.wfile.write(bytes(json_string, "utf-8"))

    return json_string


# -----------------------------
# Optional CLI
# -----------------------------
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Export PSD -> Cinter template JSON + thumbnail.")
    ap.add_argument("psd", help="Path to .psd file")
    ap.add_argument("--thumb", required=True, help="Output thumbnail image path (png/jpg)")
    ap.add_argument("--json", required=True, help="Output template json path")
    ap.add_argument("--export-images", default="flattened", choices=["none", "flattened", "all"])
    ap.add_argument("--no-prune-flatten", action="store_true", help="Do not prune children of flattened groups")
    ap.add_argument("--svg", help="Also create an editable layered Inkscape SVG at this path")
    args = ap.parse_args()

    psd_to_json(
        args.psd,
        args.thumb,
        args.json,
        export_images="all" if args.svg else args.export_images,
        prune_flatten_children=False if args.svg else (not args.no_prune_flatten),
    )
    if args.svg:
        from json_to_svg import convert_json_to_svg

        svg_path, warnings = convert_json_to_svg(args.json, args.svg)
        print("SVG:", svg_path)
        for warning in warnings:
            print("WARNING:", warning)
    print("Wrote:", args.json)
    print("Thumb:", args.thumb)
