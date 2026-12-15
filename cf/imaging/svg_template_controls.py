"""One-time migration of authored SVG layer labels into embedded Card controls.

Uses the established template control grammar; does not render or alter artwork.
The explicit migration command is not a runtime compatibility path.
"""

import argparse
import json
from pathlib import Path
from xml.dom import Node, minidom

from .template_controls import (
    _finalize_sections,
    has_tag,
    jsonify_key,
    split_base_and_parens,
    walk_layers_for_ui_and_bindings,
)

SVG_NS = "http://www.w3.org/2000/svg"
INK_NS = "http://www.inkscape.org/namespaces/inkscape"
CF_NS = "http://www.cfvector.org/namespaces/cfvector"
XMLNS_NS = "http://www.w3.org/2000/xmlns/"


def children(element, name):
    return [child for child in element.childNodes
            if child.nodeType == Node.ELEMENT_NODE
            and child.namespaceURI == SVG_NS and child.localName == name]


def label(element):
    return (element.getAttributeNS(INK_NS, "label")
            or element.getAttributeNS(CF_NS, "label"))


def text_content(element):
    return "".join(child.data if child.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE)
                   else text_content(child) if child.nodeType == Node.ELEMENT_NODE else ""
                   for child in element.childNodes)


def migrate_svg(source):
    """Return SVG bytes with the original controls embedded; fail on unknown tags."""
    document = minidom.parseString(source)
    if document.doctype is not None:
        raise ValueError("SVG Card templates must not contain a document type declaration")
    root = document.documentElement
    if root.namespaceURI != SVG_NS or root.localName != "svg":
        raise ValueError("Expected an SVG Card template")
    if root.getElementsByTagNameNS(CF_NS, "cinterui"):
        raise ValueError("SVG already contains a control panel; edit the SVG directly")
    if any(group.hasAttributeNS(CF_NS, "binding")
           for group in root.getElementsByTagNameNS(SVG_NS, "g")):
        raise ValueError("SVG already contains binding records without a control panel")
    root.setAttributeNS(XMLNS_NS, "xmlns:cfvector", CF_NS)
    groups = children(root, "g")
    views = [group for group in groups if label(group).lower() == "views"]
    shared = [group for group in groups if label(group).lower() == "shared"]
    if len(views) != 1 or len(shared) > 1:
        raise ValueError("Expected one Views group and at most one Shared group")
    elements = {}
    unrecognized = set()

    def describe(element):
        index = str(len(elements) + 1)
        elements[index] = element
        nested = children(element, "g")
        texts = children(element, "text")
        name = label(element)
        if not name:
            raise ValueError(f"Unnamed SVG layer at index {index}")
        kind = "group" if nested else "type" if texts else "pixel"
        text = ""
        if texts:
            spans = children(texts[0], "tspan")
            text = "\n".join(map(text_content, spans)) if spans else text_content(texts[0])
        return {"index": index, "name": name, "kind": kind, "text": text,
                "layers": [describe(child) for child in nested]}

    sections, merged, bindings = [], {}, {}
    diagnostics = {"controls": []}

    def walk(container, view=None):
        for group in children(container, "g"):
            walk_layers_for_ui_and_bindings(
                describe(group), sections, merged, bindings, diagnostics,
                current_section=None, parent_hidden=False, view=view,
                shared=view is None,
            )

    if shared:
        walk(shared[0])
    view_keys = set()
    for group in children(views[0], "g"):
        base, _ = split_base_and_parens(label(group))
        view = jsonify_key(base)
        if view in view_keys:
            raise ValueError(f"Duplicate SVG view: {view}")
        view_keys.add(view)
        group.setAttributeNS(CF_NS, "cfvector:view", view)
        walk(group, view)
    if not view_keys:
        raise ValueError("SVG has no views")

    for index, element in elements.items():
        name = label(element)
        _, tags = split_base_and_parens(name)
        binding = bindings.get(index)
        if binding:
            element.setAttributeNS(CF_NS, "cfvector:index", index)
            element.setAttributeNS(CF_NS, "cfvector:binding", json.dumps(binding, ensure_ascii=False))
        elif tags and not children(element, "g"):
            # The original exporter did not create controls for static image
            # labels. A no-render image must already be hidden in the SVG.
            if has_tag(tags, "display") and children(element, "image"):
                continue
            if has_tag(tags, "no-render"):
                style = element.getAttribute("style").replace(" ", "")
                if (element.getAttribute("display") == "none"
                        or "display:none" in style.split(";")):
                    continue
            unrecognized.add(name)
    if unrecognized:
        raise ValueError("Unrecognized SVG control labels: " + ", ".join(sorted(unrecognized)))
    _finalize_sections(sections, diagnostics)
    metadata = document.createElementNS(SVG_NS, "metadata")
    panel = document.createElementNS(CF_NS, "cfvector:cinterui")
    panel.appendChild(document.createTextNode(json.dumps(
        {"panel": {"sections": sections}, "sources": {}}, ensure_ascii=False)))
    metadata.appendChild(panel)
    root.appendChild(metadata)
    return document.toxml(encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("svg", type=Path, nargs="+")
    args = parser.parse_args()
    for path in args.svg:
        try:
            result = migrate_svg(path.read_bytes())
        except ValueError as error:
            parser.exit(1, f"{path}: {error}\n")
        path.write_bytes(result)
        print(f"{path}: embedded control definitions")


if __name__ == "__main__":
    main()
