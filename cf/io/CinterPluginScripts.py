"""Trusted authored host scripts staged with the native Card service."""
from pathlib import Path
import re

# Current SVG names differ from the stable registry plugin IDs. The AICTRL
# family script explicitly registers every named color variant.
ALIASES = {"AICTRL-Full-" + color: "AICTRL-Full" for color in
           ("Gold", "Orange", "Peach", "Purple", "Red", "Silver", "Yellow")}
ALIASES.update({"UCREG-MAGIC": "UCREG-SCRY", "UCREG-POKEMON": "UCREG-PTCG",
                "UCREG-YUGIOH": "UCREG-YGDB"})

def host_script_stems(template: str):
    """Resolve aliases and authored family variants in producer/viewer order."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", template):
        raise ValueError("Invalid plugin template name")
    stem = ALIASES.get(template, template)
    while stem:
        yield stem
        stem = stem.rpartition("-")[0]


def resolve_host_script(root: Path, template: str) -> Path:
    stems = tuple(host_script_stems(template))
    if root.is_symlink() or not root.is_dir():
        raise FileNotFoundError(f"Missing staged host-script directory: {root}")
    for stem in stems:
        path = root / (stem + ".js")
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise FileNotFoundError(f"Unsafe staged host script for {template}: {path}")
        if path.is_file():
            return path
    raise FileNotFoundError(f"Missing staged host script for {template}: {root / (stems[0] + '.js')}")
