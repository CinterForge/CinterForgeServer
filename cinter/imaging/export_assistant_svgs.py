"""Export every authored Assistant PSD as an editable, layered Inkscape SVG.

Authored input is exclusively CinterForgePlugins/Assistants. Outputs are
isolated under Builds/Templates/SVG and never replace production template JSON.
"""

import argparse
import html
import json
import subprocess
import sys
from urllib.parse import quote
from pathlib import Path

from cinter_psd import psd_to_json
from json_to_svg import convert_json_to_svg


def write_contact_sheet(output_root: Path, sources: list[Path], source_root: Path, failures: list[dict]) -> Path:
    """Build a browsable index of the actual SVG outputs, including cached exports."""
    failed_sources = {entry["source"]: entry["error"] for entry in failures}
    cards = []
    available = 0
    for source in sources:
        relative = source.relative_to(source_root)
        svg_path = output_root / relative.with_suffix(".svg")
        title = html.escape(relative.stem)
        location = html.escape(relative.parent.as_posix())
        if svg_path.is_file():
            available += 1
            svg_url = quote(svg_path.relative_to(output_root).as_posix(), safe="/")
            preview = (
                f'<a class="preview" href="{svg_url}" target="_blank" title="Open SVG">'
                f'<img src="{svg_url}" loading="lazy" alt="{title}"></a>'
                f'<a class="edit" href="{svg_url}" target="_blank">Open SVG ↗</a>'
            )
        else:
            preview = '<div class="missing">SVG unavailable</div>'
        error = failed_sources.get(relative.as_posix())
        status = f'<p class="error">{html.escape(error)}</p>' if error else ""
        cards.append(
            f'<article class="card"><div class="card-head"><strong>{title}</strong>'
            f'<small>{location}</small></div>{preview}{status}</article>'
        )

    document = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CinterForge Assistant SVG Contact Sheet</title>
<style>
:root { color-scheme: dark; font-family: system-ui, -apple-system, sans-serif; }
body { margin: 0; background: #16191f; color: #edf1f6; }
header { position: sticky; top: 0; z-index: 2; background: #202631; padding: 16px 24px;
         box-shadow: 0 2px 12px #0008; }
h1 { margin: 0 0 8px; font-size: 1.4rem; }
.toolbar { display: flex; gap: 16px; flex-wrap: wrap; align-items: center; }
input { padding: 9px 12px; background: #11151c; color: white; border: 1px solid #536075;
        border-radius: 6px; min-width: min(360px, 75vw); }
#count { color: #b7c2d3; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
        gap: 18px; padding: 22px; }
.card { min-width: 0; background: #262d38; border: 1px solid #3c4757;
        border-radius: 9px; overflow: hidden; display: flex; flex-direction: column; }
.card-head { padding: 12px; overflow-wrap: anywhere; }
.card-head strong { display: block; font-size: .95rem; }
.card-head small { display: block; margin-top: 5px; color: #aebacf; }
.preview { background: #eee; height: 300px; display: flex; justify-content: center;
           align-items: center; padding: 10px; }
.preview img { width: 100%; height: 100%; object-fit: contain; }
.edit { padding: 12px; color: #9bc8ff; text-decoration: none; }
.edit:hover { text-decoration: underline; }
.missing { height: 300px; display: grid; place-items: center; color: #ffb0a8; }
.error { padding: 0 12px; color: #ffb0a8; overflow-wrap: anywhere; }
[hidden] { display: none !important; }
</style></head><body>
<header><h1>Assistant SVG Contact Sheet</h1><div class="toolbar">
<input id="search" type="search" placeholder="Filter by Assistant, folder or template…" aria-label="Filter SVGs">
<span id="count">__COUNT__</span></div></header>
<main class="grid" id="grid">__CARDS__</main>
<script>
const search = document.getElementById('search');
const cards = [...document.querySelectorAll('.card')];
const count = document.getElementById('count');
function filterCards() {
  const query = search.value.trim().toLocaleLowerCase();
  let visible = 0;
  for (const card of cards) {
    card.hidden = !card.querySelector('.card-head').textContent.toLocaleLowerCase().includes(query);
    if (!card.hidden) visible++;
  }
  count.textContent = `${visible} / ${cards.length} templates`;
}
search.addEventListener('input', filterCards);
</script></body></html>
"""
    document = document.replace("__COUNT__", f"{available} SVGs / {len(sources)} templates")
    document = document.replace("__CARDS__", "\n".join(cards))
    sheet_path = output_root / "contact_sheet.html"
    sheet_path.write_text(document, encoding="utf-8")
    return sheet_path


def export_all(repo_root: Path, output_root: Path, force: bool = False, open_svgs: bool = False) -> int:
    source_root = repo_root / "CinterForgePlugins" / "Assistants"
    if not source_root.is_dir():
        raise FileNotFoundError(f"Authored Assistant source directory missing: {source_root}")

    sources = sorted(source_root.rglob("*.psd"))
    if not sources:
        raise RuntimeError(f"No authored Assistant PSDs found in {source_root}")

    successes = []
    failures = []
    skipped = []
    for index, source in enumerate(sources, 1):
        relative = source.relative_to(source_root)
        destination = output_root / relative.with_suffix(".svg")
        json_path = destination.with_suffix(".json")
        thumb_path = destination.with_suffix(".png")
        if not force and destination.exists() and destination.stat().st_mtime >= source.stat().st_mtime:
            skipped.append(relative.as_posix())
            print(f"[{index}/{len(sources)}] SKIP {relative}", flush=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            psd_to_json(
                str(source), str(thumb_path), str(json_path),
                export_images="all", prune_flatten_children=False,
            )
            _, warnings = convert_json_to_svg(json_path, destination)
            successes.append({"source": relative.as_posix(), "svg": str(destination), "warnings": warnings})
            print(f"[{index}/{len(sources)}] OK {relative} (warnings={len(warnings)})", flush=True)
        except Exception as error:
            failures.append({"source": relative.as_posix(), "error": str(error)})
            print(f"[{index}/{len(sources)}] ERROR {relative}: {error}", flush=True)

    report = {
        "source_root": str(source_root),
        "output_root": str(output_root),
        "total": len(sources),
        "exported": len(successes),
        "skipped": len(skipped),
        "failed": len(failures),
        "successes": successes,
        "skipped_sources": skipped,
        "failures": failures,
    }
    output_root.mkdir(parents=True, exist_ok=True)
    report_path = output_root / "svg_export_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"SVG export: exported={len(successes)} skipped={len(skipped)} failed={len(failures)} report={report_path}")
    sheet_path = write_contact_sheet(output_root, sources, source_root, failures)
    print(f"SVG contact sheet: {sheet_path} (open in a browser to scroll through all templates)", flush=True)
    if open_svgs:
        command = ["open", str(sheet_path)] if sys.platform == "darwin" else ["xdg-open", str(sheet_path)]
        print("Opening SVG contact sheet in browser...", flush=True)
        try:
            subprocess.run(command, check=True)
        except (OSError, subprocess.CalledProcessError) as error:
            print(f"ERROR: Could not open SVG contact sheet: {error}", flush=True)
            return 1
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, help="CinterForge repository root (defaults to inferred root)")
    parser.add_argument("--output-root", type=Path, help="SVG output root (defaults to Builds/Templates/SVG)")
    parser.add_argument("--force", action="store_true", help="Re-export SVGs even if up to date")
    parser.add_argument("--open", action="store_true", help="Open the generated HTML SVG contact sheet in your browser")
    args = parser.parse_args()
    repo_root = (args.repo_root or Path(__file__).resolve().parents[3]).resolve()
    output_root = (args.output_root or repo_root / "Builds" / "Templates" / "SVG").resolve()
    return export_all(repo_root, output_root, args.force, args.open)


if __name__ == "__main__":
    raise SystemExit(main())
