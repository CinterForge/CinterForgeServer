#!/usr/bin/env python3
"""CinterForge CF Style generator.

Loads one CFStyle.json and writes an isolated output folder for each of the
8 Creative Suite applications.  It never edits an installed application's
preferences.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

APPS = ("GIMP", "Krita", "Inkscape", "Scribus", "Blender", "Kdenlive", "Natron", "Tenacity")
COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def validate(style: dict) -> None:
    for section in ("colors", "typography", "geometry", "workspace"):
        if not isinstance(style.get(section), dict):
            raise ValueError(f"Missing CF Style section: {section}")
    required_colors = (
        "windowBackground", "workspaceBackground", "panelBackground", "raisedBackground",
        "border", "primaryText", "secondaryText", "disabledText", "accent", "selection",
        "hover", "error", "warning", "success",
    )
    for key in required_colors:
        value = style["colors"].get(key)
        if not isinstance(value, str) or not COLOR_RE.fullmatch(value):
            raise ValueError(f"Invalid or missing color {key}: {value!r}")


def rgb_csv(hex_color: str) -> str:
    return ",".join(str(int(hex_color[i:i + 2], 16)) for i in (1, 3, 5))


def rgb_float(hex_color: str) -> tuple[float, float, float]:
    return tuple(round(int(hex_color[i:i + 2], 16) / 255.0, 6) for i in (1, 3, 5))


def gtk_css(style: dict, app_name: str) -> str:
    c, t, g = style["colors"], style["typography"], style["geometry"]
    return f'''/* Generated from CFStyle.json for {app_name}. */
* {{
  color: {c['primaryText']};
  font-family: "{t['uiFont']}";
  font-size: {t['uiSize']}px;
}}
window, .background {{ background-color: {c['windowBackground']}; }}
.view, view, textview text {{ background-color: {c['workspaceBackground']}; color: {c['primaryText']}; }}
headerbar, toolbar, .toolbar, .sidebar {{ background-color: {c['panelBackground']}; color: {c['primaryText']}; }}
button, entry, combobox {{
  background-color: {c['raisedBackground']};
  color: {c['primaryText']};
  border: 1px solid {c['border']};
  min-height: {g['controlHeight']}px;
}}
button:hover {{ background-color: {c['hover']}; }}
button:checked, button:active {{ background-color: {c['accent']}; }}
*:selected, selection {{ background-color: {c['selection']}; color: {c['primaryText']}; }}
*:disabled {{ color: {c['disabledText']}; }}
tooltip {{ background-color: {c['raisedBackground']}; color: {c['primaryText']}; }}
'''


def kde_colors(style: dict) -> str:
    c = style["colors"]
    rgb = rgb_csv
    return f'''[General]
Name=CinterForge
ColorScheme=CinterForge

[Colors:Window]
BackgroundNormal={rgb(c['windowBackground'])}
ForegroundNormal={rgb(c['primaryText'])}
ForegroundInactive={rgb(c['disabledText'])}

[Colors:View]
BackgroundNormal={rgb(c['workspaceBackground'])}
BackgroundAlternate={rgb(c['panelBackground'])}
ForegroundNormal={rgb(c['primaryText'])}
ForegroundInactive={rgb(c['disabledText'])}
DecorationFocus={rgb(c['accent'])}
DecorationHover={rgb(c['hover'])}

[Colors:Button]
BackgroundNormal={rgb(c['raisedBackground'])}
ForegroundNormal={rgb(c['primaryText'])}
DecorationFocus={rgb(c['accent'])}
DecorationHover={rgb(c['hover'])}

[Colors:Selection]
BackgroundNormal={rgb(c['selection'])}
ForegroundNormal={rgb(c['primaryText'])}

[Colors:Tooltip]
BackgroundNormal={rgb(c['raisedBackground'])}
ForegroundNormal={rgb(c['primaryText'])}

[WM]
activeBackground={rgb(c['panelBackground'])}
activeForeground={rgb(c['primaryText'])}
inactiveBackground={rgb(c['windowBackground'])}
inactiveForeground={rgb(c['secondaryText'])}
'''


def qt_qss(style: dict, app_name: str) -> str:
    c, t, g = style["colors"], style["typography"], style["geometry"]
    return f'''/* Generated from CFStyle.json for {app_name}. */
QWidget {{
    color: {c['primaryText']};
    font-family: "{t['uiFont']}";
    font-size: {t['uiSize']}px;
}}
QMainWindow, QDialog {{ background-color: {c['windowBackground']}; }}
QDockWidget, QToolBar, QMenuBar, QMenu {{ background-color: {c['panelBackground']}; }}
QAbstractItemView, QTextEdit, QPlainTextEdit {{ background-color: {c['workspaceBackground']}; }}
QPushButton, QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {c['raisedBackground']};
    color: {c['primaryText']};
    border: 1px solid {c['border']};
    min-height: {g['controlHeight']}px;
    padding-left: {g['panelSpacing']}px;
    padding-right: {g['panelSpacing']}px;
}}
QPushButton:hover, QToolButton:hover {{ background-color: {c['hover']}; }}
QPushButton:checked, QToolButton:checked {{ background-color: {c['accent']}; }}
QAbstractItemView::item:selected {{ background-color: {c['selection']}; color: {c['primaryText']}; }}
QWidget:disabled {{ color: {c['disabledText']}; }}
QToolTip {{ background-color: {c['raisedBackground']}; color: {c['primaryText']}; border: 1px solid {c['border']}; }}
'''


def blender_python(style: dict) -> str:
    c = style["colors"]
    mapping = {
        "wcol_regular.inner": c["raisedBackground"], "wcol_regular.text": c["primaryText"],
        "wcol_regular.outline": c["border"], "wcol_tool.inner": c["panelBackground"],
        "wcol_tool.text": c["primaryText"], "wcol_toolbar_item.inner": c["panelBackground"],
        "wcol_toolbar_item.text": c["primaryText"], "wcol_option.inner": c["panelBackground"],
        "wcol_option.text": c["primaryText"], "wcol_radio.inner": c["raisedBackground"],
        "wcol_radio.text": c["primaryText"], "wcol_text.inner": c["workspaceBackground"],
        "wcol_text.text": c["primaryText"], "wcol_text_sel.inner_sel": c["selection"],
    }
    return f'''# Generated from CFStyle.json. Run inside Blender; does not auto-save preferences.
import bpy

COLORS = {mapping!r}

def rgb(value):
    return tuple(int(value[i:i + 2], 16) / 255.0 for i in (1, 3, 5))

theme = bpy.context.preferences.themes[0]
for path, value in COLORS.items():
    parent_name, attribute = path.split(".")
    parent = getattr(theme.user_interface, parent_name, None)
    if parent is None or not hasattr(parent, attribute):
        print("UNSUPPORTED", path)
        continue
    try:
        setattr(parent, attribute, rgb(value))
        print("APPLIED", path)
    except (TypeError, ValueError, AttributeError) as error:
        print("UNSUPPORTED", path, error)
'''


def tenacity_target(style: dict) -> str:
    # Tenacity native persisted keys are deliberately not fabricated here.
    return json.dumps({
        "format": "CinterForge-Tenacity-target",
        "native": False,
        "reason": "Tenacity persisted appearance/workspace schema is not yet verified.",
        "colors": style["colors"],
        "typography": style["typography"],
        "geometry": style["geometry"],
        "workspace": style["workspace"],
    }, indent=2) + "\n"


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def generate(style: dict, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    report = {"style": style.get("name", "CinterForge"), "applications": {}}

    products = {
        "GIMP": {
            "files": {"CinterForge.css": gtk_css(style, "GIMP")},
            "status": "native-format-candidate",
            "note": "GTK/GIMP CSS payload; final GIMP 3 theme packaging/activation path must be validated against distributed build."
        },
        "Krita": {
            "files": {"CinterForge.colors": kde_colors(style)},
            "status": "native-format-candidate",
            "note": "KDE color scheme payload; workspace export is version/runtime-specific and is not fabricated."
        },
        "Inkscape": {
            "files": {"gtk.css": gtk_css(style, "Inkscape")},
            "status": "native-format-candidate",
            "note": "GTK CSS payload for a named Inkscape theme directory; exact packaged theme structure must be validated."
        },
        "Scribus": {
            "files": {"CinterForge.qss": qt_qss(style, "Scribus")},
            "status": "native-format-candidate",
            "note": "Qt stylesheet. Scribus can be launched with a stylesheet; automatic persistent activation remains version-specific."
        },
        "Blender": {
            "files": {"apply_cinterforge.py": blender_python(style)},
            "status": "executable-native-api",
            "note": "Uses Blender's Python theme API and reports unsupported properties at runtime; application-template workspace is separate work."
        },
        "Kdenlive": {
            "files": {"CinterForge.colors": kde_colors(style)},
            "status": "native-format-candidate",
            "note": "KDE color scheme payload; workspace/layout serialization is not generated until validated for target Kdenlive version."
        },
        "Natron": {
            "files": {"CinterForge.qss": qt_qss(style, "Natron")},
            "status": "native-format-candidate",
            "note": "Qt stylesheet payload; exact automatic stylesheet preference/launch integration must be validated."
        },
        "Tenacity": {
            "files": {"CinterForge.target.json": tenacity_target(style)},
            "status": "mapping-only",
            "note": "NOT an Tenacity native config. Native Tenacity persistence schema is still unverified, so the generator intentionally does not invent one."
        },
    }

    for app_name in APPS:
        app = products[app_name]
        app_dir = output / app_name
        for filename, content in app["files"].items():
            write(app_dir / filename, content)
        write(app_dir / "manifest.json", json.dumps({
            "application": app_name,
            "sourceStyle": style.get("name", "CinterForge"),
            "status": app["status"],
            "files": list(app["files"].keys()),
            "note": app["note"],
        }, indent=2) + "\n")
        report["applications"][app_name] = {
            "folder": app_name,
            "status": app["status"],
            "files": list(app["files"].keys()),
            "note": app["note"],
        }

    write(output / "report.json", json.dumps(report, indent=2) + "\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate all CinterForge application style payloads from CFStyle.json")
    parser.add_argument("--style", type=Path, default=Path(__file__).with_name("CFStyle.json"))
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("Generated"))
    args = parser.parse_args()

    style = json.loads(args.style.read_text(encoding="utf-8"))
    validate(style)
    report = generate(style, args.output)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
