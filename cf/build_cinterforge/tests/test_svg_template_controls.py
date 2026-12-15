"""The editable SVG retains the existing PSD control contract without sidecars."""
import json
from xml.etree import ElementTree as ET

import pytest

from cf.imaging.json_to_svg import INKSCAPE_NS, SVG_NS, convert_json_to_svg


def make_template():
    def text(index):
        return {"index": index, "name": "Title (text)", "kind": "type",
                "text": "Sample", "left": 5, "top": 5, "right": 100,
                "bottom": 30, "font_size": 12, "R": 0, "G": 0, "B": 0}

    return {
        "width": 120, "height": 60, "root_order": ["views", "shared"],
        "views": {"order": ["front"], "items": {"front": {
            "name": "Front", "kind": "group", "layers": [text(1)]}}},
        "shared": {"name": "Shared", "kind": "group", "layers": [text(2)]},
        "bindings": {
            "1": {"key": "title", "kind": "text", "bind": "meta.title",
                  "layerName": "Title (text)", "view": "front", "shared": False},
            "2": {"key": "title", "kind": "text", "bind": "meta.title",
                  "layerName": "Title (text)", "view": None, "shared": True,
                  "readOnly": True},
        },
        "cinterui": {"panel": {"sections": [{"title": "Identity", "controls": [
            {"id": "title", "type": "text", "default": "A & B < Café"}]}]},
            "sources": {}},
    }


def test_svg_retains_original_controls(tmp_path):
    template = make_template()
    source = tmp_path / "template.json"
    source.write_text(json.dumps(template), encoding="utf-8")
    output, _ = convert_json_to_svg(source)
    source.unlink()
    root = ET.parse(output).getroot()
    ns = {"svg": SVG_NS, "cf": INKSCAPE_NS}
    index_attr = f"{{{INKSCAPE_NS}}}index"
    binding_attr = f"{{{INKSCAPE_NS}}}binding"
    actual = {group.get(index_attr): json.loads(group.get(binding_attr))
              for group in root.iter(f"{{{SVG_NS}}}g") if group.get(binding_attr)}
    assert actual == template["bindings"]
    assert json.loads(root.find("svg:metadata/cf:cinterui", ns).text) == template["cinterui"]
    assert len(root.findall(".//svg:text", ns)) == 2
    assert root.find("svg:g/svg:g", ns).get(f"{{{INKSCAPE_NS}}}view") == "front"


def test_unmapped_binding_fails_before_writing(tmp_path):
    template = make_template()
    template["bindings"]["999"] = template["bindings"]["1"]
    source = tmp_path / "template.json"
    source.write_text(json.dumps(template), encoding="utf-8")
    with pytest.raises(ValueError, match="999"):
        convert_json_to_svg(source)
    assert not source.with_suffix(".svg").exists()


def test_untagged_art_still_exports(tmp_path):
    template = make_template()
    del template["bindings"], template["cinterui"]
    source = tmp_path / "template.json"
    source.write_text(json.dumps(template), encoding="utf-8")
    output, _ = convert_json_to_svg(source)
    root = ET.parse(output).getroot()
    assert len(root.findall(f".//{{{SVG_NS}}}text")) == 2
    assert root.find(f"{{{SVG_NS}}}metadata") is None


def test_authored_svg_migration_retains_geometry_and_control_contract():
    from cf.imaging.svg_template_controls import migrate_svg

    source = b'''<svg xmlns="http://www.w3.org/2000/svg"
        xmlns:i="http://www.inkscape.org/namespaces/inkscape" width="120" height="60">
        <g i:label="Views"><g i:label="Front">
            <g i:label="Generation (open)">
                <g i:label="Steps (1,200,1)"><text x="5">20</text></g>
                <g i:label="Control Type(select)"><text>Canny</text></g>
                <g i:label="Cover (artwork)"><image width="30" height="40"/></g>
                <g i:label="Cinter (no-render)" style="display:none"><image/></g>
                <g i:label="Title (text) (no-render)"><text>Draft</text></g>
            </g>
        </g></g>
        <g i:label="Shared"><g i:label="Identity (closed)">
            <g i:label="Number(text:set_numbers)"><text>42</text></g>
            <g i:label="Powered By (display)"><image width="10" height="10"/></g>
        </g></g>
    </svg>'''
    root = ET.fromstring(migrate_svg(source))
    ns = {"svg": SVG_NS, "cf": INKSCAPE_NS}
    panel = json.loads(root.find("svg:metadata/cf:cinterui", ns).text)["panel"]
    assert [section["title"] for section in panel["sections"]] == ["Identity", "Generation"]
    assert panel["sections"][0]["open"] is False
    controls = {control["id"]: control for section in panel["sections"]
                for control in section["controls"]}
    assert controls["set_numbers"]["default"] == "42"
    assert controls["steps"]["range"] == [1, 200, 1]
    assert controls["steps"]["default"] == 20
    assert controls["control_type"]["source"] == "control_type"
    assert controls["cover"]["type"] == "file"
    assert "powered_by" not in controls
    assert "cinter" not in controls

    bindings = [json.loads(group.get(f"{{{INKSCAPE_NS}}}binding"))
                for group in root.iter(f"{{{SVG_NS}}}g")
                if group.get(f"{{{INKSCAPE_NS}}}binding")]
    by_key = {binding["key"]: binding for binding in bindings}
    assert by_key["set_numbers"]["bind"] == "meta.set_numbers"
    assert by_key["set_numbers"]["shared"] is True
    assert by_key["control_type"]["render"] is False
    assert by_key["title"]["render"] is False
    assert by_key["cover"]["artworkSlot"] == "cover"
    assert by_key["cover"]["view"] == "front"
    assert root.find("svg:g/svg:g", ns).get(f"{{{INKSCAPE_NS}}}view") == "front"

    # All original SVG elements, attributes and text remain exactly as authored.
    root.remove(root.find("svg:metadata", ns))
    for element in root.iter():
        for attribute in list(element.attrib):
            if attribute.startswith(f"{{{INKSCAPE_NS}}}"):
                del element.attrib[attribute]
    assert ET.tostring(root) == ET.tostring(ET.fromstring(source))


def test_authored_svg_migration_rejects_unknown_and_already_migrated_controls():
    from cf.imaging.svg_template_controls import migrate_svg

    source = b'''<svg xmlns="http://www.w3.org/2000/svg"
        xmlns:i="http://www.inkscape.org/namespaces/inkscape">
        <g i:label="Views"><g i:label="Front">
            <g i:label="Model Type (model_type_menu)"><text>Steve</text></g>
        </g></g></svg>'''
    with pytest.raises(ValueError, match="Model Type.*model_type_menu"):
        migrate_svg(source)
    migrated = migrate_svg(source.replace(b"model_type_menu", b"display"))
    with pytest.raises(ValueError, match="already contains a control panel"):
        migrate_svg(migrated)


def test_compose_svg_preserves_authored_geometry_and_selects_view():
    from cf.imaging.svg_card_compositor import compose_svg
    from cf.imaging.svg_template_controls import migrate_svg

    source = migrate_svg(b'''<svg xmlns="http://www.w3.org/2000/svg"
        xmlns:i="http://www.inkscape.org/namespaces/inkscape">
        <g i:label="Views"><g i:label="Front">
            <g i:label="Title (text)"><text x="5">Original</text></g>
        </g><g i:label="Back"><text>Back only</text></g></g>
    </svg>''')
    result = ET.fromstring(compose_svg(source, {"title": "A & <B>"}))
    texts = result.findall(f".//{{{SVG_NS}}}text")
    assert len(texts) == 1
    assert texts[0].text == "A & <B>"
    assert texts[0].get("x") == "5"
    with pytest.raises(ValueError, match="view not found"):
        compose_svg(source, view="Unknown")
    with pytest.raises(ValueError, match="scalar"):
        compose_svg(source, {"title": ["invalid"]})
    with pytest.raises(ValueError, match="embedded control panel"):
        compose_svg(b'<svg xmlns="http://www.w3.org/2000/svg"/>')
