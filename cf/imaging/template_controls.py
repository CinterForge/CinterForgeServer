"""Shared authored template control grammar, independent of image file formats."""

import re
from typing import Any, Dict, List, Optional, Tuple

TAG_TEXT = "text"
TAG_TEXTAREA = "textarea"
TAG_CHECKBOX = "checkbox"
TAG_ARTWORK = "artwork"
TAG_IMAGE = "image"
TAG_DISPLAY = "display"
TAG_HIDDEN = "hidden"
TAG_POPUP = "popup"
TAG_BUTTON = "button"

TAG_TEXT_KEY_RE = re.compile(r"\(\s*text\s*:\s*([a-zA-Z0-9_\-]+)\s*\)", re.IGNORECASE)

TAG_SELECT_RE = re.compile(r"\(\s*select\s*:\s*([a-zA-Z0-9_\-]+)\s*\)", re.IGNORECASE)

PAREN_GROUP_RE = re.compile(r"\([^)]*\)")
OPEN_TAG_RE = re.compile(r"\(\s*open\s*\)", re.IGNORECASE)
CLOSED_TAG_RE = re.compile(r"\(\s*closed\s*\)", re.IGNORECASE)
HIDDEN_TAG_RE = re.compile(r"\(\s*hidden\s*\)", re.IGNORECASE)
FLATTEN_TAG_RE = re.compile(r"\(\s*flatten\s*\)", re.IGNORECASE)

DISPLAY_TAG_RE = re.compile(r"\(\s*display\s*\)", re.IGNORECASE)

RANGE_TRIPLE_RE = re.compile(
    r"^\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)$"
)


def split_base_and_parens(name: str) -> Tuple[str, List[str]]:
    if not name:
        return "", []
    parens = PAREN_GROUP_RE.findall(name)
    base = PAREN_GROUP_RE.sub("", name).strip()
    base = re.sub(r"\s+", " ", base).strip()
    return base, parens


def has_tag(parens_chunks: List[str], tag: str) -> bool:
    tag_l = tag.strip().lower()
    for p in parens_chunks:
        if p.strip().lower() == f"({tag_l})":
            return True
    return False


def paren_words(parens_chunks: List[str]) -> List[str]:
    words: List[str] = []
    for p in parens_chunks:
        clean = p.strip().strip("()").strip().lower()
        if not clean:
            continue
        words.extend([w for w in re.split(r"[^a-z0-9_\-]+", clean) if w])
    return words


def has_paren_word(parens_chunks: List[str], word: str) -> bool:
    return word.strip().lower() in paren_words(parens_chunks)


def parse_range_triple(parens_chunks: List[str]) -> Optional[List[float]]:
    for p in parens_chunks:
        m = RANGE_TRIPLE_RE.match(p.strip())
        if m:
            return [float(m.group(1)), float(m.group(2)), float(m.group(3))]
    return None


def parse_select_tag(layer_name: str) -> Optional[str]:
    m = TAG_SELECT_RE.search(layer_name or "")
    if m:
        return m.group(1)
    return None


def jsonify_key(label: str) -> str:
    s = (label or "").strip().lower()
    s = s.replace("&", "and")
    s = re.sub(r"[^a-z0-9]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "unnamed"


def parse_group_open(name: str) -> Optional[bool]:
    if OPEN_TAG_RE.search(name or ""):
        return True
    if CLOSED_TAG_RE.search(name or ""):
        return False
    return None


def group_is_hidden(name: str) -> bool:
    return bool(HIDDEN_TAG_RE.search(name or ""))


def group_is_flatten(name: str) -> bool:
    if FLATTEN_TAG_RE.search(name or ""):
        return True
    base, _ = split_base_and_parens(name or "")
    return base.strip().lower() == "background"


def clean_group_title(name: str) -> str:
    base, _ = split_base_and_parens(name or "")
    return base or (name or "Section")


def parse_checkbox_default(layer_text: str) -> Tuple[bool, str]:
    t = (layer_text or "").strip()
    if not t:
        return False, "none"
    if t.startswith(("X", "x")):
        return True, "left"
    if t.startswith(("O", "o")):
        return False, "left"
    if t.endswith(("X", "x")):
        return True, "right"
    if t.endswith(("O", "o")):
        return False, "right"
    return False, "none"

def parse_control_descriptor(layer_name: str, layer_kind: str, layer_text: str) -> Optional[Dict[str, Any]]:
    """
    Returns a dict describing a CinterUI control inferred from naming tags.
    """
    if not layer_name:
        return None

    base, parens = split_base_and_parens(layer_name)
    if not parens:
        return None

    label = base or layer_name
    explicit_text_key = TAG_TEXT_KEY_RE.search(layer_name)
    cid = explicit_text_key.group(1) if explicit_text_key else jsonify_key(label)
    kind = (layer_kind or "").lower()

    read_only = bool(DISPLAY_TAG_RE.search(layer_name or "")) or has_tag(parens, TAG_DISPLAY)
    hidden = has_tag(parens, TAG_HIDDEN) or has_paren_word(parens, TAG_HIDDEN)

    # Hidden/backend metadata fields are real CinterUI controls, but they are not
    # visible.  This is required for plugin contracts such as Identifire where
    # PSD-authored metadata must travel through the same binder/save pipeline as
    # visible fields.  Non-type hidden layers are accepted and default to empty.
    if hidden:
        default = (layer_text or "").replace("\r", "\n").strip() if kind == "type" else ""
        return {
            "label": label,
            "id": cid,
            "type": "hidden",
            "default": default,
            "binding_kind": "hidden",
            "bind": f"meta.{cid}",
            "readOnly": True,
            "hidden": True,
        }

    # Select/popup controls.  (select:NAME) binds to an explicit runtime source;
    # (popup) uses the generated control id as its source name.
    select_source = parse_select_tag(layer_name)
    if (select_source or has_tag(parens, "select")
            or has_tag(parens, TAG_POPUP) or has_paren_word(parens, TAG_POPUP)):
        default_text = (layer_text or "").strip()
        return {
            "label": label,
            "id": cid,
            "type": "select",
            "source": select_source or cid,
            "default": default_text,
            "binding_kind": "select",
            "bind": f"meta.{cid}",
            "readOnly": read_only,
            # Select/popup PSD layers are UI controls only.  They must remain in
            # CinterUI/bindings so PanelRenderer can populate them from plugin data,
            # but empty picker layers should never render into the template/card
            # composite.
            "render": False,
        }

    is_button = has_tag(parens, TAG_BUTTON) or has_paren_word(parens, TAG_BUTTON)

    # Artwork slot
    if has_tag(parens, TAG_ARTWORK):
        artwork_slot = cid or "artwork"
        return {
            "label": label,
            "id": artwork_slot,
            "type": "file",
            "accept": "image/*",
            "default": None,
            "binding_kind": "artwork",
            # Bind authored artwork slots to stable, PSD-generated data keys.
            # Runtime plugins must read this contract instead of guessing from
            # localized layer names, geometry, or parent-group layout.
            "bind": f"artwork.{artwork_slot}",
            "artworkSlot": artwork_slot,
            "readOnly": read_only,
        }

    # Generic image slot.  (image button) is a clickable image/action control
    # used by QRCode layers.  It still binds like an image for rendering, but
    # emits action metadata so the runtime can open the associated URL in the
    # user's external/default browser.
    if has_tag(parens, TAG_IMAGE) or has_paren_word(parens, TAG_IMAGE):
        control_type = "image-button" if is_button else "file"
        out = {
            "label": label,
            "id": cid,
            "type": control_type,
            "accept": "image/*",
            "default": None,
            "binding_kind": "image-button" if is_button else "image",
            "bind": f"meta.{cid}",
            "readOnly": read_only,
        }
        if is_button:
            out["action"] = "open-external-url"
            out["urlBind"] = "meta.identifire_qr_url" if cid == "qrcode" else f"meta.{cid}_url"
        return out

    # Text-like controls require a PSD "type" layer
    if kind != "type":
        return None

    # Display-only type layers become a read-only text control
    # Example: "UCI (display)" or "Powered By (display)"
    # This fires only if no other control tag matched.
    if read_only:
        default = (layer_text or "").replace("\r", "\n").strip()
        return {
            "label": label,
            "id": cid,
            "type": "text",
            "default": default,
            "binding_kind": "text",
            "bind": f"meta.{cid}",
            "readOnly": True,
        }

    if has_tag(parens, TAG_CHECKBOX):
        checked, pos = parse_checkbox_default(layer_text)
        return {
            "label": label,
            "id": cid,
            "type": "checkbox",
            "default": bool(checked),
            "binding_kind": "checkbox",
            "bind": f"meta.{cid}",
            "marker_position": pos,
            "readOnly": read_only,
        }

    if has_tag(parens, TAG_TEXTAREA):
        default = (layer_text or "").replace("\r", "\n").strip()
        return {
            "label": label,
            "id": cid,
            "type": "textarea",
            "rows": 4,
            "default": default,
            "binding_kind": "textarea",
            "bind": f"meta.{cid}",
            "wrap": True,
            "readOnly": read_only,
        }

    if has_tag(parens, TAG_TEXT) or explicit_text_key:
        default = (layer_text or "").replace("\r", "\n").strip()
        return {
            "label": label,
            "id": cid,
            "type": "text",
            "default": default,
            "binding_kind": "text",
            "bind": f"meta.{cid}",
            "readOnly": read_only,
        }

    triple = parse_range_triple(parens)
    if triple is not None:
        txt = (layer_text or "").strip().replace("\r", "")
        try:
            d = float(txt) if "." in txt else int(txt)
        except Exception:
            d = triple[0]
        return {
            "label": label,
            "id": cid,
            "type": "range",
            "range": [triple[0], triple[1], triple[2]],
            "default": d,
            "binding_kind": "number",
            "bind": f"meta.{cid}",
            "readOnly": read_only,
        }

    return None



def _ensure_merged_section(
    merged: Dict[str, Dict[str, Any]],
    sections_out: List[Dict[str, Any]],
    title: str,
    open_default: bool,
    hidden: bool,
) -> Dict[str, Any]:
    key = title.strip().lower()
    sec = merged.get(key)
    if sec is None:
        sec = {
            "title": title,
            "open": bool(open_default),
            "hidden": bool(hidden),
            "controls": [],
            "_control_ids": set(),
            "sources": [],  # "shared" or "view:<key>"
        }
        merged[key] = sec
        sections_out.append(sec)
    else:
        sec["open"] = bool(sec.get("open", False) or open_default)
        # hidden stays True only if every contributor is hidden
        sec["hidden"] = bool(sec.get("hidden", False) and hidden)
    return sec


def _add_source_tag(section: Dict[str, Any], tag: str) -> None:
    if tag not in section["sources"]:
        section["sources"].append(tag)


def walk_layers_for_ui_and_bindings(
    layer_node: Dict[str, Any],
    sections_out: List[Dict[str, Any]],
    merged_sections: Dict[str, Dict[str, Any]],
    bindings_out: Dict[str, Dict[str, Any]],
    diagnostics: Dict[str, Any],
    current_section: Optional[Dict[str, Any]],
    parent_hidden: bool,
    view: Optional[str],
    shared: bool,
) -> None:
    kind = str(layer_node.get("kind", "")).lower()
    name = str(layer_node.get("name", "") or "")
    idx = layer_node.get("index", None)
    text = str(layer_node.get("text", "") or "")

    if kind == "group":
        title = clean_group_title(name)
        open_state = parse_group_open(name)
        hidden_here = group_is_hidden(name)

        # CinterUI panel grouping is intentionally only one level deep beneath
        # Shared/<View>.  Nested PSD groups are compositor/layout structure
        # (for example: "Title Row [cf-row gap=8]") and must not become
        # separate properties-panel sections.  Their controls still belong to
        # the nearest real panel section.
        if current_section is None:
            sec = _ensure_merged_section(
                merged_sections,
                sections_out,
                title=title,
                open_default=True if open_state is None else bool(open_state),
                hidden=hidden_here,
            )
            _add_source_tag(sec, "shared" if shared else f"view:{view or 'unknown'}")
        else:
            sec = current_section
            try:
                diagnostics.setdefault("ignored_panel_subgroups", []).append({
                    "group": name,
                    "underSection": sec.get("title"),
                    "view": view,
                    "shared": bool(shared),
                })
            except Exception:
                pass

        for child in (layer_node.get("layers") or []):
            walk_layers_for_ui_and_bindings(
                child,
                sections_out,
                merged_sections,
                bindings_out,
                diagnostics,
                current_section=sec,
                parent_hidden=(parent_hidden or hidden_here),
                view=view,
                shared=shared,
            )
        return

    ctrl = parse_control_descriptor(name, kind, text)
    if not ctrl:
        return

    if current_section is None:
        current_section = _ensure_merged_section(
            merged_sections, sections_out, title="Parameters", open_default=True, hidden=False
        )
        _add_source_tag(current_section, "shared" if shared else f"view:{view or 'unknown'}")

    cid = ctrl["id"]

    if cid not in current_section["_control_ids"]:
        control_obj: Dict[str, Any] = {
            "id": cid,
            "label": ctrl["label"],
            "type": ctrl["type"],
        }
        if "default" in ctrl:
            control_obj["default"] = ctrl["default"]
        if ctrl.get("type") == "textarea" and "rows" in ctrl:
            control_obj["rows"] = ctrl["rows"]
        if "range" in ctrl:
            control_obj["range"] = ctrl["range"]
        if ctrl.get("type") in ("file", "image-button") and "accept" in ctrl:
            control_obj["accept"] = ctrl["accept"]
        if ctrl.get("type") == "select" and "source" in ctrl:
            control_obj["source"] = ctrl["source"]
        if ctrl.get("hidden"):
            control_obj["hidden"] = True
        if ctrl.get("action"):
            control_obj["action"] = ctrl.get("action")
        if ctrl.get("urlBind"):
            control_obj["urlBind"] = ctrl.get("urlBind")
        if ctrl.get("readOnly"):
            control_obj["readOnly"] = True

        current_section["controls"].append(control_obj)
        current_section["_control_ids"].add(cid)

        diagnostics["controls"].append(
            {
                "id": cid,
                "label": ctrl["label"],
                "type": ctrl["type"],
                "section": current_section.get("title"),
                "view": view,
                "shared": shared,
                "readOnly": bool(ctrl.get("readOnly")),
            }
        )

    if idx is not None:
        b: Dict[str, Any] = {
            "key": cid,
            "kind": ctrl.get("binding_kind", "text"),
            "bind": ctrl.get("bind", f"meta.{cid}"),
            "layerName": name,
            "view": view,
            "shared": bool(shared),
            "readOnly": bool(ctrl.get("readOnly")),
        }
        if ctrl.get("binding_kind") == "artwork":
            artwork_slot = ctrl.get("artworkSlot") or ctrl.get("id") or cid
            b["artworkSlot"] = artwork_slot
            b["bindingKey"] = artwork_slot
            # Mirror the binding on the layer itself so runtime renderers that
            # walk the PSD tree can bind by the exported layer contract without
            # re-parsing the layer name.
            try:
                layer_node["artworkSlot"] = artwork_slot
                layer_node["bindingKey"] = artwork_slot
                layer_node["binding"] = b.get("bind")
            except Exception:
                pass
        if "range" in ctrl:
            b["range"] = ctrl["range"]
        if ctrl.get("binding_kind") == "checkbox":
            b["marker_position"] = ctrl.get("marker_position", "none")
        if ctrl.get("type") == "select":
            b["source"] = ctrl.get("source")
        _, tags = split_base_and_parens(name)
        if ctrl.get("render") is False or has_tag(tags, "no-render"):
            b["render"] = False
            b["renderable"] = False
            # The layer remains addressable by the UI binding but is explicitly
            # skipped by runtime renderers.  This keeps picker controls available
            # in the Forge panel without drawing their empty PSD placeholder layers
            # into the card texture.
            try:
                layer_node["render"] = False
                layer_node["renderable"] = False
            except Exception:
                pass
        if ctrl.get("hidden"):
            b["hidden"] = True
        if ctrl.get("action"):
            b["action"] = ctrl.get("action")
        if ctrl.get("urlBind"):
            b["urlBind"] = ctrl.get("urlBind")
        bindings_out[str(idx)] = b


def _finalize_sections(sections: List[Dict[str, Any]], diagnostics: Optional[Dict[str, Any]] = None) -> None:
    # Preserve PSD/export traversal order exactly.
    # PanelRenderer renders controls in schema order, so cinter_psd.py must not
    # post-flip control order to compensate for a display issue.
    for s in sections:
        if "_control_ids" in s:
            del s["_control_ids"]
        if "sources" in s:
            s["sources"].sort()



