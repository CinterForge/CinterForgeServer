"""Trusted authored host scripts staged with the native Card service."""
from pathlib import Path
import re

# Current SVG names differ from the stable registry plugin IDs. The AICTRL
# family script explicitly registers every named color variant.
ALIASES = {"AICTRL-Full-" + color: "AICTRL-Full" for color in
           ("Gold", "Orange", "Peach", "Purple", "Red", "Silver", "Yellow")}
ALIASES.update({"UCREG-MAGIC": "UCREG-SCRY", "UCREG-POKEMON": "UCREG-PTCG",
                "UCREG-YUGIOH": "UCREG-YGDB"})

def resolve_host_script(root: Path, template: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", template):
        raise ValueError("Invalid plugin template name")
    if root.is_symlink() or not root.is_dir():
        raise FileNotFoundError(f"Missing staged host-script directory: {root}")
    name = ALIASES.get(template, template)
    path = root / (name + ".js")
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(f"Missing staged host script for {template}: {path}")
    return path
