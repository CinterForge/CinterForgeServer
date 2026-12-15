"""Compose Card artwork directly from the embedded SVG binding contract.

The template stays immutable. Callers own the output file and any rasterization.
The same field names and authored line geometry are used by CinterCompositor.js.
"""

import json
import re
from xml.dom import minidom

from .svg_template_controls import CF_NS, SVG_NS, children, label

XLINK_NS = "http://www.w3.org/1999/xlink"
XMLNS_NS = "http://www.w3.org/2000/xmlns/"


def _replace_text(document, element, value):
    for child in list(element.childNodes):
        element.removeChild(child)
    element.appendChild(document.createTextNode(value))


def compose_svg(source, metadata=None, artwork=None, *, view="Front"):
    """Return a composed SVG view without modifying the authored template.

    Only embedded binding records are interpreted. Unmigrated templates fail
    explicitly; there is no PSD, JSON layout or raster composition fallback.
    """
    metadata = {} if metadata is None else metadata
    artwork = {} if artwork is None else artwork
    document = minidom.parseString(source)
    root = document.documentElement
    if document.doctype or root.namespaceURI != SVG_NS or root.localName != "svg":
        raise ValueError("Invalid SVG Card template")
    panels = root.getElementsByTagNameNS(CF_NS, "cinterui")
    if len(panels) != 1:
        raise ValueError("SVG Card requires one embedded control panel")
    views = [group for group in children(root, "g") if label(group).lower() == "views"]
    if len(views) != 1:
        raise ValueError("SVG Card requires one Views group")
    groups = children(views[0], "g")
    selected = [group for group in groups
                if group.getAttributeNS(CF_NS, "view").lower() == view.lower()]
    if len(selected) != 1:
        raise ValueError(f"SVG Card view not found or ambiguous: {view}")
    for group in groups:
        if group is not selected[0]:
            views[0].removeChild(group)

    for group in root.getElementsByTagNameNS(SVG_NS, "g"):
        encoded = group.getAttributeNS(CF_NS, "binding")
        if not encoded:
            continue
        binding = json.loads(encoded)
        kind = binding["kind"]
        field = binding["key"]
        if binding.get("render") is False or kind in {"hidden", "select"}:
            group.setAttribute("display", "none")
            continue
        if kind in {"artwork", "image", "image-button"}:
            slot = binding.get("artworkSlot") or field
            if slot not in artwork:
                continue
            images = children(group, "image")
            if not images:
                raise ValueError(f"SVG artwork slot has no image: {slot}")
            uri = artwork[slot]
            if not isinstance(uri, str) or not re.match(
                    r"^data:image/(?:png|jpeg|webp|gif);base64,", uri, re.I):
                raise ValueError(f"SVG artwork must be an embedded raster image: {slot}")
            if not root.hasAttributeNS(XMLNS_NS, "xlink"):
                root.setAttributeNS(XMLNS_NS, "xmlns:xlink", XLINK_NS)
            images[0].setAttributeNS(XLINK_NS, "xlink:href", uri)
            if images[0].hasAttribute("href"):
                images[0].setAttribute("href", uri)
            continue
        bind = binding.get("bind", "")
        key = bind[5:] if bind.startswith("meta.") else field
        if key not in metadata:
            continue
        texts = children(group, "text")
        if not texts:
            raise ValueError(f"SVG text binding has no text element: {key}")
        value = metadata[key]
        if value is None:
            value = ""
        elif isinstance(value, bool):
            value = str(value).lower()
        elif not isinstance(value, (str, int, float)):
            raise ValueError(f"SVG text binding requires a scalar: {key}")
        lines = re.split(r"\r?\n", str(value))
        spans = children(texts[0], "tspan")
        if not spans:
            if len(lines) != 1:
                raise ValueError(f"SVG multiline binding has no line geometry: {key}")
            _replace_text(document, texts[0], lines[0])
        else:
            if len(lines) > len(spans):
                raise ValueError(f"SVG binding exceeds authored line count: {key}")
            for index, span in enumerate(spans):
                _replace_text(document, span, lines[index] if index < len(lines) else "")
    return document.toxml(encoding="utf-8")
