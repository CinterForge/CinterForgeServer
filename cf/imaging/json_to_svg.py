"""Convert the existing psd_to_json template schema into editable Inkscape SVG.

This converter reads JSON and its already-exported layer images. It never reads
PSD files. Unsupported Photoshop-only layers are skipped with explicit warnings; supported
image layers with unavailable raster data are left as named placeholders.
"""

import argparse
import base64
import json
import mimetypes
from pathlib import Path

from PIL import Image, ImageFont
from xml.etree import ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
INKSCAPE_NS = "http://www.cfvector.org/namespaces/cfvector"
XLINK_NS = "http://www.w3.org/1999/xlink"

ET.register_namespace("", SVG_NS)
ET.register_namespace("cfvector", INKSCAPE_NS)
ET.register_namespace("xlink", XLINK_NS)


def _svg_tag(name):
    return f"{{{SVG_NS}}}{name}"


def _number(value, field):
    try:
        return float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Invalid {field}: {value!r}") from error


def _bounds(node):
    left = _number(node.get("left", 0), "left")
    top = _number(node.get("top", 0), "top")
    width = _number(node.get("right", left), "right") - left
    height = _number(node.get("bottom", top), "bottom") - top
    return left, top, width, height


def _image(parent, node, filename, json_directory):
    image_path = json_directory / "layers" / filename
    if not image_path.is_file():
        raise ValueError(f"Missing exported layer image: {image_path}")
    media_type = mimetypes.guess_type(image_path.name)[0]
    if media_type not in ("image/png", "image/jpeg", "image/webp"):
        raise ValueError(f"Unsupported image format: {image_path}")
    left, top, width, height = _bounds(node)
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid image bounds for {node.get('name')!r}")
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    ET.SubElement(parent, _svg_tag("image"), {
        "x": str(left), "y": str(top),
        "width": str(width), "height": str(height),
        "preserveAspectRatio": "none",
        f"{{{XLINK_NS}}}href": f"data:{media_type};base64,{encoded}",
    })


def _svg_blend_mode(raw_mode, layer_name):
    """Translate psd-tools enum names to SVG/CSS compositing modes.

    psd-tools serializes its BlendMode enum as strings such as
    ``BlendMode.PASS_THROUGH`` rather than ``pass through``.
    """
    mode = str(raw_mode or "normal").strip().lower()
    if mode.startswith("blendmode.") or mode.startswith("blend_mode."):
        mode = mode.split(".", 1)[1]
    mode = mode.replace("-", "_").replace(" ", "_")

    if mode in ("", "normal", "pass_through", "pass"):
        return None

    supported_modes = {
        "multiply": "multiply",
        "screen": "screen",
        "overlay": "overlay",
        "darken": "darken",
        "lighten": "lighten",
        "color_dodge": "color-dodge",
        "color_burn": "color-burn",
        "hard_light": "hard-light",
        "soft_light": "soft-light",
        "difference": "difference",
        "exclusion": "exclusion",
        "hue": "hue",
        "saturation": "saturation",
        "color": "color",
        "luminosity": "luminosity",
    }
    if mode not in supported_modes:
        raise ValueError(f"Unsupported blend mode {raw_mode!r} for {layer_name!r}")
    return supported_modes[mode]


def _wrap_text(text, max_width, font_size, font_name):
    """Wrap editable SVG text using measured glyph advances, not character counts.

    PSD JSON currently contains text bounds and a font name, but not Photoshop's
    paragraph composer output. Use the closest available font for line breaks;
    the original font remains on the SVG text element for Inkscape editing.
    """
    if max_width <= 0:
        raise ValueError("Textarea has no positive width")
    # Pillow does not ship DejaVuSans.ttf on macOS. Resolve an actual font
    # file before measuring; a bare fallback filename is not portable.
    font = None
    font_candidates = [
        font_name,
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for candidate in font_candidates:
        if not candidate:
            continue
        try:
            font = ImageFont.truetype(candidate, max(1, round(font_size)))
            break
        except (OSError, ValueError):
            continue
    if font is None:
        # Pillow's built-in font requires no platform-specific font files.
        # It may not match Photoshop's metrics, so SVG text still needs review.
        try:
            font = ImageFont.load_default(size=max(1, round(font_size)))
        except TypeError:
            font = ImageFont.load_default()

    result = []
    for paragraph in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        words = paragraph.split()
        if not words:
            result.append("")
            continue
        current = ""
        for word in words:
            candidate = f"{current} {word}" if current else word
            if font.getlength(candidate) <= max_width:
                current = candidate
                continue
            if current:
                result.append(current)
                current = ""
            # Long words must not silently overflow the text box.
            for character in word:
                if current and font.getlength(current + character) > max_width:
                    result.append(current)
                    current = ""
                current += character
        result.append(current)
    return result


def _draw_node(parent, node, json_directory, warnings, textarea_indices=None):
    """Isolate failures to one PSD layer, never the entire editable SVG.

    Retain an explicitly named, hidden Inkscape layer when its content cannot
    be translated. Kevin can find it in the Layers panel during manual repair.
    """
    initial_children = len(parent)
    try:
        _draw_node_content(parent, node, json_directory, warnings, textarea_indices)
    except Exception as error:
        # Remove only the incomplete SVG node emitted by this layer. Sibling
        # layers have already been committed and must remain untouched.
        for incomplete in list(parent)[initial_children:]:
            parent.remove(incomplete)
        name = str(node.get("name") or "Unnamed") if isinstance(node, dict) else "Unnamed"
        placeholder = ET.SubElement(parent, _svg_tag("g"), {
            f"{{{INKSCAPE_NS}}}label": f"{name} [UNSUPPORTED - {type(error).__name__}]",
            "style": "display:none",
        })
        ET.SubElement(placeholder, _svg_tag("desc")).text = str(error)
        warnings.append(f"Layer {name!r} left as hidden placeholder: {error}")


def _draw_node_content(parent, node, json_directory, warnings, textarea_indices=None):
    if not isinstance(node, dict):
        raise ValueError("Layer node must be an object")
    name = str(node.get("name") or "Unnamed")
    kind = str(node.get("kind") or "").lower()
    attributes = {f"{{{INKSCAPE_NS}}}label": name}
    if kind == "group":
        attributes[f"{{{INKSCAPE_NS}}}groupmode"] = "layer"
    group = ET.SubElement(parent, _svg_tag("g"), attributes)
    if node.get("visible") is False:
        group.set("style", "display:none")
    opacity = _number(node.get("opacity", 255), "opacity")
    if not 0 <= opacity <= 255:
        raise ValueError(f"Invalid opacity for {name}")
    if opacity != 255:
        group.set("opacity", str(opacity / 255))
    if node.get("export_error"):
        group.set("style", "display:none")
        ET.SubElement(group, _svg_tag("desc")).text = str(node["export_error"])
        warnings.append(
            f"Unsupported Photoshop layer {name!r} ({kind}) kept hidden: "
            f"{node['export_error']}"
        )
        return
    if node.get("clipping"):
        warnings.append(f"Clipping mask not reproduced for {name!r}; layer retained for editing")
    try:
        blend = _svg_blend_mode(node.get("blend_mode"), name)
    except ValueError as error:
        warnings.append(f"{error}; using normal blend for manual correction")
        blend = None
    if blend is not None:
        existing_style = group.get("style", "")
        group.set("style", f"{existing_style};mix-blend-mode:{blend}".lstrip(";"))

    if kind == "group":
        if node.get("flattened") and not node.get("layers"):
            # Existing psd_to_json intentionally prunes children of Background
            # and (flatten) groups. Their composite is a raster image, not
            # editable source layers. Keep it visible and report that limit.
            composite_image = node.get("composite_image")
            if not composite_image:
                raise ValueError(f"Flattened group has no children or composite image: {name!r}")
            try:
                _image(group, node, str(composite_image), json_directory)
            except (ValueError, OSError) as error:
                warnings.append(f"Skipped unavailable flattened artwork {name!r}: {error}")
            warnings.append(
                f"Flattened group {name!r} has only a composite image in the existing JSON; "
                "its original child layers cannot be recovered from JSON"
            )
        # A flattened group's composite is only a fallback when its original
        # children were pruned. Never draw the composite over editable children.
        children = node.get("layers", [])
        # cinter_psd.build_layer_node preserves Photoshop's top-to-bottom order.
        # Preserve the source sequence uniformly for all sibling types.
        for child in children:
            _draw_node(group, child, json_directory, warnings, textarea_indices)
    elif kind == "type":
        left, top, width, height = _bounds(node)
        text = str(node.get("text") or "")
        size = _number(node.get("font_size", 18), "font_size")
        # Missing PSD color metadata is unknown, not black. Keep the text
        # editable but transparent until its color can be recovered.
        color_channels = ("R", "G", "B")
        if all(node.get(channel) is not None for channel in color_channels):
            color = "#{:02x}{:02x}{:02x}".format(
                *(int(_number(node[channel], channel)) for channel in color_channels)
            )
        else:
            color = "none"
            warnings.append(f"Text color unavailable for {name!r}; left transparent")
        style = {"x": str(left), "y": str(top + size), "font-size": str(size), "fill": color}
        if node.get("font"):
            style["font-family"] = str(node["font"])
        if node.get("bold"):
            style["font-weight"] = "bold"
        if node.get("italic"):
            style["font-style"] = "italic"
        if node.get("underline"):
            style["text-decoration"] = "underline"
        if node.get("strikethrough"):
            style["text-decoration"] = "line-through" if not node.get("underline") else "underline line-through"
        alignment = node.get("alignment", 0)
        if alignment == 1:
            style["text-anchor"] = "end"
        elif alignment == 2:
            style["text-anchor"] = "middle"
        text_element = ET.SubElement(group, _svg_tag("text"), style)
        is_textarea = str(node.get("index")) in (textarea_indices or set())
        if is_textarea:
            lines = _wrap_text(text, width, size, str(node.get("font") or ""))
            if len(lines) * size * 1.2 > height + size * 0.5:
                warnings.append(f"Textarea {name!r} exceeds its authored height after wrapping")
        else:
            lines = text.replace("\r", "\n").split("\n")
        for line_index, line in enumerate(lines):
            span = ET.SubElement(text_element, _svg_tag("tspan"), {
                "x": str(left), "dy": "0" if line_index == 0 else str(size * 1.2),
            })
            span.text = line
        warnings.append(f"Text positioning/font metrics require visual verification: {name}")
    elif kind == "solidcolorfill":
        left, top, width, height = _bounds(node)
        if width <= 0 or height <= 0:
            raise ValueError(f"Invalid solid fill bounds: {name}")
        # Do not invent a black fill when Photoshop's color descriptor
        # could not be decoded. SVG's `none` leaves the region transparent.
        color_channels = ("R", "G", "B")
        if all(node.get(channel) is not None for channel in color_channels):
            color = "#{:02x}{:02x}{:02x}".format(
                *(int(_number(node[channel], channel)) for channel in color_channels)
            )
        else:
            color = "none"
            warnings.append(f"Solid fill color unavailable for {name!r}; left transparent")
        rectangle = {
            "x": str(left), "y": str(top), "width": str(width),
            "height": str(height), "fill": color,
        }
        if node.get("STROKE_WIDTH"):
            stroke_channels = ("STROKE_R", "STROKE_G", "STROKE_B")
            if all(node.get(channel) is not None for channel in stroke_channels):
                rectangle["stroke"] = "#{:02x}{:02x}{:02x}".format(
                    *(int(_number(node[channel], channel)) for channel in stroke_channels)
                )
                rectangle["stroke-width"] = str(_number(node["STROKE_WIDTH"], "STROKE_WIDTH"))
            else:
                warnings.append(f"Stroke color unavailable for {name!r}; left transparent")
        ET.SubElement(group, _svg_tag("rect"), rectangle)
    elif node.get("img"):
        left, top, width, height = _bounds(node)
        if width <= 0 or height <= 0:
            # PSDs can contain zero-area image placeholders for picker bindings.
            # There is no drawable raster to embed, but keep the named SVG group
            # so the template remains structurally editable.
            warnings.append(f"Image placeholder {name!r} has zero area; no pixels to render")
        else:
            try:
                _image(group, node, str(node["img"]), json_directory)
            except (ValueError, OSError) as error:
                warnings.append(f"Skipped unavailable image layer {name!r}: {error}")
    else:
        left, top, width, height = _bounds(node)
        if kind in ("pixel", "smartobject", "shape") and (width <= 0 or height <= 0):
            warnings.append(f"Empty image placeholder {name!r}; no pixels to render")
        else:
            warnings.append(f"Skipped unsupported Photoshop layer {name!r} ({kind}); no SVG-representable content")



def _svg_paint_order(nodes):
    """Preserve source sibling sequence consistently at every hierarchy level."""
    return list(nodes)


def _assert_photoshop_stacking(template, svg_root):
    """Fail export if SVG sibling order differs from Photoshop at any depth.

    Photoshop and psd-tools enumerate layers topmost first. SVG/Inkscape
    paints the last sibling on top. Compare the complete hierarchy, not
    selected layers or names (Photoshop permits duplicate layer names).
    """
    label_attribute = f"{{{INKSCAPE_NS}}}label"

    def expected_children(node):
        return _svg_paint_order(node.get("layers") or [])

    def check_group(svg_group, source_node, location):
        actual = [child for child in svg_group if child.tag == _svg_tag("g")]
        expected = expected_children(source_node)
        actual_names = [child.get(label_attribute) for child in actual]
        expected_names = [str(child.get("name") or "Unnamed") for child in expected]
        if actual_names != expected_names:
            raise ValueError(
                f"Photoshop layer order mismatch at {location}: "
                f"SVG bottom-to-top={actual_names!r}, "
                f"PSD bottom-to-top={expected_names!r}"
            )
        for index, (svg_child, psd_child) in enumerate(zip(actual, expected)):
            if str(psd_child.get("kind") or "").lower() == "group":
                check_group(svg_child, psd_child, f"{location}/{index}:{expected_names[index]}")

    views = template.get("views") or {}
    items = views.get("items") or {}
    view_order = views.get("order") or list(items)
    root_order = template.get("root_order") or []
    expected_root = _svg_paint_order(root_order)
    actual_root = [child for child in svg_root if child.tag == _svg_tag("g")]
    actual_root_names = [child.get(label_attribute) for child in actual_root]
    expected_root_names = ["Views" if key == "views" else str(template["shared"].get("name") or "Unnamed") for key in expected_root]
    if actual_root_names != expected_root_names:
        raise ValueError(
            f"Photoshop root order mismatch: SVG={actual_root_names!r}, "
            f"PSD={expected_root_names!r}"
        )
    for svg_group, key in zip(actual_root, expected_root):
        if key == "shared":
            check_group(svg_group, template["shared"], "Shared")
        else:
            actual_views = [child for child in svg_group if child.tag == _svg_tag("g")]
            expected_views = [items[key] for key in _svg_paint_order(view_order)]
            if [child.get(label_attribute) for child in actual_views] != [str(node.get("name") or "Unnamed") for node in expected_views]:
                raise ValueError("Photoshop Views order mismatch")
            for svg_view, view_node in zip(actual_views, expected_views):
                check_group(svg_view, view_node, f"Views/{view_node.get('name')}")

def convert_json_to_svg(json_path, svg_path=None):
    """Convert one existing template JSON; return (output path, warnings)."""
    source = Path(json_path)
    destination = Path(svg_path) if svg_path else source.with_suffix(".svg")
    template = json.loads(source.read_text(encoding="utf-8"))
    width = _number(template.get("width"), "canvas width")
    height = _number(template.get("height"), "canvas height")
    if width <= 0 or height <= 0:
        raise ValueError("Canvas dimensions must be positive")
    root = ET.Element(_svg_tag("svg"), {
        "width": str(width), "height": str(height),
        "viewBox": f"0 0 {width} {height}", "version": "1.1",
    })
    warnings = []
    textarea_indices = {
        str(index)
        for index, binding in (template.get("bindings") or {}).items()
        if binding.get("kind") == "textarea"
    }
    views = template.get("views") or {}
    items = views.get("items") or {}
    order = views.get("order") or list(items)
    if not items and not template.get("shared"):
        raise ValueError("Template has no Views or Shared layers")
    if items and (len(order) != len(set(order)) or set(order) != set(items)):
        raise ValueError("View order must contain each view exactly once")

    root_order = template.get("root_order")
    present_roots = {key for key, present in (("views", bool(items)), ("shared", bool(template.get("shared")))) if present}
    if root_order is None:
        if len(present_roots) > 1:
            raise ValueError("JSON lacks root_order; cannot preserve authored Photoshop stacking")
        root_order = list(present_roots)
    if len(root_order) != len(set(root_order)) or set(root_order) != present_roots:
        raise ValueError("root_order must contain each present Photoshop root exactly once")

    # Both PSD root groups and their descendants are stored top-to-bottom.
    # Preserve the authored root sequence consistently with descendants.
    # Never force Shared over Views: doing so changes Photoshop stacking.
    for root_key in _svg_paint_order(root_order):
        if root_key == "views":
            views_layer = ET.SubElement(root, _svg_tag("g"), {
                f"{{{INKSCAPE_NS}}}label": "Views",
                f"{{{INKSCAPE_NS}}}groupmode": "layer",
            })
            for key in _svg_paint_order(order):
                _draw_node(views_layer, items[key], source.parent, warnings, textarea_indices)
        elif root_key == "shared":
            _draw_node(root, template["shared"], source.parent, warnings, textarea_indices)
    _assert_photoshop_stacking(template, root)
    destination.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(destination, encoding="utf-8", xml_declaration=True)
    return destination, warnings


def main():
    parser = argparse.ArgumentParser(description="Convert existing PSD-template JSON to layered Inkscape SVG")
    parser.add_argument("json", type=Path)
    parser.add_argument("svg", nargs="?", type=Path)
    arguments = parser.parse_args()
    output, warnings = convert_json_to_svg(arguments.json, arguments.svg)
    print(f"Created {output}")
    for warning in warnings:
        print(f"WARNING: {warning}")


if __name__ == "__main__":
    main()
