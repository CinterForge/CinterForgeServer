#!/usr/bin/env python3
"""
normalize_usdz_assets.py

Cinter-owned USD/USDZ normalizer and Cinter3D manifest generator.

This replaces the older shell normalizer because the USD pipeline now needs real
bookkeeping: incremental source checks, recursive package unrolling, parent-layer
reference rewriting, JSON manifest output, and hard timeouts around external USD
tools so setup cannot silently hang forever.

The script is intentionally local/staging only.  It does not upload to
Cloudflare.  The Cinter launcher decides whether to upload the generated/staged
USDZ files after this script finishes.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
USD_TEXT_EXTENSIONS = {".usd", ".usda"}
DEFAULT_TOOL_TIMEOUT_SECONDS = int(os.environ.get("CINTERFORGE_USD_TOOL_TIMEOUT", "120"))


def log(message: str) -> None:
    print(f"[normalize_usdz_assets] {message}", flush=True)


def fail(message: str, code: int = 1) -> None:
    print(f"[normalize_usdz_assets] ERROR: {message}", file=sys.stderr, flush=True)
    raise SystemExit(code)


def run_tool(args: List[str], *, cwd: Optional[Path] = None, timeout: int = DEFAULT_TOOL_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    pretty = " ".join(str(a) for a in args)
    try:
        return subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        fail(f"USD tool timed out after {timeout}s: {pretty}")
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        stdout = (exc.stdout or "").strip()
        detail = stderr or stdout or f"exit code {exc.returncode}"
        fail(f"USD tool failed: {pretty}\n{detail}")


def require_tool(name: str) -> None:
    if shutil.which(name) is None:
        fail(f"required tool not found: {name}")


def safe_extract_zip(zip_path: Path, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    output_root = output_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member_name = info.filename.replace("\\", "/")
            if not member_name or member_name.startswith("/") or ".." in Path(member_name).parts:
                fail(f"unsafe path in USDZ package {zip_path.name}: {info.filename}")
            target = (output_dir / member_name).resolve()
            if output_root not in target.parents and target != output_root:
                fail(f"unsafe extraction target in USDZ package {zip_path.name}: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)


def sorted_files(root: Path, suffix: Optional[str] = None) -> List[Path]:
    if suffix is None:
        return sorted([p for p in root.rglob("*") if p.is_file()], key=lambda p: str(p.relative_to(root)).lower())
    return sorted([p for p in root.rglob(f"*{suffix}") if p.is_file()], key=lambda p: str(p.relative_to(root)).lower())


def text_layers(root: Path) -> List[Path]:
    return sorted([p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in USD_TEXT_EXTENSIONS], key=lambda p: str(p.relative_to(root)).lower())


def source_mtime(src: Path) -> int:
    return int(src.stat().st_mtime)


def stamp_file_for(asset_inspect: Path) -> Path:
    return asset_inspect / ".source_mtime"


def asset_needs_update(src: Path, output: Path, asset_inspect: Path) -> Tuple[bool, str]:
    stamp = stamp_file_for(asset_inspect)
    src_mtime = source_mtime(src)

    if not output.is_file():
        return True, f"missing upload {output.name}"
    if not asset_inspect.is_dir():
        return True, f"missing USDA folder {asset_inspect.name}"
    if not stamp.is_file():
        return True, f"missing USDA source stamp {asset_inspect.name}"
    try:
        stamped_mtime = int(stamp.read_text(encoding="utf-8").strip())
    except Exception:
        stamped_mtime = 0
    if stamped_mtime != src_mtime:
        return True, f"source changed {src.name}"
    if src.stat().st_mtime > output.stat().st_mtime:
        return True, f"source newer than upload {output.name}"
    if not (asset_inspect / "Cinter3D.json").is_file():
        return True, f"missing Cinter3D.json {asset_inspect.name}"
    return False, "unchanged"


def convert_usdc_layers(root: Path) -> Dict[Path, Path]:
    """Convert every binary crate layer to text USDA and remove the .usdc file."""
    converted: Dict[Path, Path] = {}
    for usdc in sorted_files(root, ".usdc"):
        usda = usdc.with_suffix(".usda")
        log(f"usdcat {usdc.name} -> {usda.name}")
        run_tool(["usdcat", str(usdc), "--out", str(usda)])
        usdc.unlink(missing_ok=True)
        converted[usdc.resolve()] = usda.resolve()
    return converted


def find_root_layer(directory: Path) -> Optional[Path]:
    top_level = [p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in USD_TEXT_EXTENSIONS]
    if top_level:
        # Prefer a text USDA layer when there is one.  Reality Composer often
        # places exactly one root layer at package top-level after usdcat.
        return sorted(top_level, key=lambda p: (p.suffix.lower() != ".usda", p.name.lower()))[0]
    recursive = text_layers(directory)
    return recursive[0] if recursive else None


def resolve_asset_reference(reference_text: str, base_dir: Path) -> Optional[Path]:
    ref = reference_text.strip()
    if not ref or ref.startswith(("http://", "https://")):
        return None
    # USD asset paths may contain layer offsets or prim suffixes.  The packages
    # we are fixing are simple @path.usdz@ / @path.usdc@ references, so keep the
    # resolver intentionally conservative.
    if "#" in ref:
        ref = ref.split("#", 1)[0]
    ref_path = Path(ref)
    if ref_path.is_absolute():
        return ref_path.resolve()
    return (base_dir / ref_path).resolve()


def usd_package_path(root: Path, target_file: Path) -> str:
    """Return a package-root-relative USD asset path.

    The normalized USDZ package is built from `root` as its archive root.
    Rewritten layer references must therefore be archive/package paths such as
    `0/Bored/Bored-5.usda`, never filesystem-relative paths that walk out to
    `/private/var/...` temporary folders.
    """
    root_resolved = root.resolve()
    target_resolved = target_file.resolve()
    try:
        return target_resolved.relative_to(root_resolved).as_posix()
    except ValueError:
        fail(f"resolved USD reference target is outside package root: target={target_resolved} root={root_resolved}")


def rewrite_text_layer_references(root: Path, reference_map: Dict[Path, Path]) -> None:
    """
    Rewrite text USD layer references after conversion/unroll.

    This is the key fix: after nested USDZ/USDC files have been converted into
    text USDA layers, parent USDA files must stop pointing at the old packages
    and must point at the generated USDA layer instead.
    """
    asset_ref_pattern = re.compile(r"@([^@]+)@")

    for layer in text_layers(root):
        try:
            original = layer.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        def replace(match: re.Match[str]) -> str:
            raw_ref = match.group(1)
            resolved = resolve_asset_reference(raw_ref, layer.parent)
            if resolved is None:
                return match.group(0)

            target = reference_map.get(resolved)
            if target is None and resolved.suffix.lower() == ".usdc":
                target = resolved.with_suffix(".usda")
            if target is None:
                return match.group(0)

            package_ref = usd_package_path(root, target)
            return f"@{package_ref}@"

        updated = asset_ref_pattern.sub(replace, original)
        if updated != original:
            log(f"rewrite refs {layer.relative_to(root).as_posix()}")
            layer.write_text(updated, encoding="utf-8")


def normalize_inspection_tree(root: Path) -> None:
    """
    Fully unroll a USDZ tree for inspection and Cinter3D generation.

    Every nested USDZ is extracted into a same-named folder.  Every USDC layer is
    converted to USDA.  References in parent USDA/USD text layers are rewritten
    to point at the generated USDA target.  The loop continues until there are no
    USDZ files left anywhere in the inspection tree.
    """
    reference_map: Dict[Path, Path] = {}

    while True:
        nested_packages = sorted_files(root, ".usdz")
        if not nested_packages:
            break

        for nested in nested_packages:
            parent = nested.parent
            folder_name = nested.stem
            unpack_dir = parent / folder_name
            suffix = 0
            while unpack_dir.exists() and not unpack_dir.is_dir():
                suffix += 1
                unpack_dir = parent / f"{folder_name}_{suffix}"

            if unpack_dir.exists():
                shutil.rmtree(unpack_dir)
            unpack_dir.mkdir(parents=True, exist_ok=True)

            rel_unroll = unpack_dir.relative_to(root).as_posix()
            log(f"unroll {nested.name} -> {rel_unroll}")
            original_nested = nested.resolve()
            safe_extract_zip(nested, unpack_dir)
            nested.unlink(missing_ok=True)

            convert_usdc_layers(unpack_dir)
            nested_root_layer = find_root_layer(unpack_dir)
            if nested_root_layer is not None:
                reference_map[original_nested] = nested_root_layer.resolve()

            rewrite_text_layer_references(root, reference_map)

    converted = convert_usdc_layers(root)
    reference_map.update(converted)
    rewrite_text_layer_references(root, reference_map)


def iter_package_inputs(tree: Path, root_layer: Optional[Path]) -> List[str]:
    """Return explicit relative inputs for usdzip.

    Do not pass `.` to usdzip.  Passing the whole directory can cause some
    usdzip builds to walk the archive they are writing, or otherwise stall while
    trying to package the temporary output as part of its own input set.  We give
    usdzip an explicit list instead, with the root layer first so Apple/USD
    viewers see the intended default layer.
    """
    rels: List[str] = []

    def add(path: Path) -> None:
        if not path.is_file():
            return
        if path.name.startswith("__cinterforge_") or path.name.startswith("."):
            return
        rel = path.relative_to(tree).as_posix()
        if rel not in rels:
            rels.append(rel)

    if root_layer is not None and root_layer.is_file():
        add(root_layer)

    for path in sorted(tree.rglob("*"), key=lambda item: item.relative_to(tree).as_posix().lower()):
        add(path)

    if not rels:
        fail(f"no packageable files found in USD inspection tree: {tree}")
    return rels


def package_usdz_from_tree(tree: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    root_layer = find_root_layer(tree)

    # USDZ runtime/upload packages must be produced by the USD toolchain.
    # Do not synthesize a fallback ZIP here: Apple viewers are strict about USDZ
    # packaging, so a home-grown archive is not acceptable as a publishable asset.
    # The inspection tree has already converted binary USDC layers to text USDA,
    # and usdzip is given those USDA filenames explicitly.  There is no setting here
    # that asks usdzip to re-convert them; the staged package should contain the
    # same .usda layer files we pass on the command line.
    usdc_files = [p.relative_to(tree).as_posix() for p in sorted_files(tree, ".usdc")]
    if usdc_files:
        fail(f"refusing to package {output.name}; staging tree still contains USDC files: {usdc_files[:10]}")

    usda_files = [p.relative_to(tree).as_posix() for p in sorted_files(tree, ".usda")]
    log(f"package {output.name}: rootLayer={root_layer.relative_to(tree).as_posix() if root_layer else 'NONE'} usdaFiles={len(usda_files)} usdcFiles=0")

    tmp_output = output.parent / f".__cinterforge_{output.stem}_tmp.usdz"
    tmp_output.unlink(missing_ok=True)

    inputs = iter_package_inputs(tree, root_layer)
    log(f"package {output.name}: first inputs={inputs[:12]}")
    command = ["usdzip", str(tmp_output), *inputs]
    log(f"usdzip START {output.name}: inputFiles={len(inputs)} cwd={tree}")

    try:
        run_tool(command, cwd=tree)
    except SystemExit:
        fail(
            "usdzip failed while building "
            f"{output.name}. Command: {' '.join(command)}. Working directory: {tree}"
        )

    log(f"usdzip END {output.name}: expectedTemp={tmp_output} exists={tmp_output.exists()}")

    if tmp_output.exists():
        tmp_output.replace(output)
        try:
            with zipfile.ZipFile(output, "r") as zf:
                names = zf.namelist()
            packaged_usda = [name for name in names if name.lower().endswith(".usda")]
            packaged_usdc = [name for name in names if name.lower().endswith(".usdc")]
            log(f"package VERIFY {output.name}: members={len(names)} usdaMembers={len(packaged_usda)} usdcMembers={len(packaged_usdc)}")
            if packaged_usdc:
                fail(f"packaged {output.name} still contains USDC files: {packaged_usdc[:10]}")
            if not packaged_usda:
                fail(f"packaged {output.name} contains no USDA files; refusing to publish a binary-only package")
        except zipfile.BadZipFile:
            fail(f"usdzip output is not a readable USDZ/ZIP file: {output}")
        return

    fail(
        "usdzip reported success but did not create the expected package. "
        f"Expected: {tmp_output}. Command: {' '.join(command)}. Working directory: {tree}"
    )

def parse_array_numbers(text: str) -> List[float]:
    return [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", text)]


def parse_int_array(text: str) -> List[int]:
    return [int(float(x)) for x in re.findall(r"[-+]?\d+", text)]


def extract_bracket_array(content: str, key: str, start: int) -> Optional[str]:
    idx = content.find(key, start)
    if idx < 0:
        return None
    left = content.find("[", idx)
    if left < 0:
        return None
    depth = 0
    for pos in range(left, len(content)):
        ch = content[pos]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return content[left : pos + 1]
    return None


def iter_usd_blocks(content: str, type_name: str) -> Iterable[Tuple[str, int, int, str]]:
    pattern = re.compile(rf'\b(?:def|over|class)\s+{re.escape(type_name)}\s+"([^"]+)"\s*\{{')
    for match in pattern.finditer(content):
        brace = content.find("{", match.end() - 1)
        if brace < 0:
            continue
        depth = 0
        end = brace
        for pos in range(brace, len(content)):
            ch = content[pos]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = pos + 1
                    break
        yield match.group(1), match.start(), end, content[brace:end]


def image_dimensions(path: Path) -> Optional[Dict[str, int]]:
    try:
        from PIL import Image  # type: ignore
        with Image.open(path) as im:
            return {"width": int(im.width), "height": int(im.height)}
    except Exception:
        return None


def asset_refs_in_text(text: str) -> List[str]:
    refs = []
    for ref in re.findall(r"@([^@]+)@", text):
        if Path(ref).suffix.lower() in IMAGE_EXTENSIONS or Path(ref).suffix.lower() in {".usda", ".usd", ".usdz", ".usdc"}:
            refs.append(ref)
    return sorted(set(refs))


def analyze_cinter3d(asset_name: str, source: Path, asset_dir: Path, output_usdz: Path) -> Dict[str, Any]:
    root_layer = find_root_layer(asset_dir)
    layers = [p.relative_to(asset_dir).as_posix() for p in text_layers(asset_dir)]

    meshes: List[Dict[str, Any]] = []
    materials: List[Dict[str, Any]] = []
    animations: List[Dict[str, Any]] = []
    layer_asset_refs: Dict[str, List[str]] = {}
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    time_codes_per_second: Optional[float] = None

    layer_paths = text_layers(asset_dir)
    log(f"analyze {asset_name}: layers={len(layer_paths)} rootLayer={root_layer.relative_to(asset_dir).as_posix() if root_layer else 'NONE'}")

    for layer_index, layer_path in enumerate(layer_paths, start=1):
        rel_layer = layer_path.relative_to(asset_dir).as_posix()
        size_bytes = layer_path.stat().st_size
        log(f"analyze {asset_name}: layer {layer_index}/{len(layer_paths)} START {rel_layer} bytes={size_bytes}")
        try:
            content = layer_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            log(f"analyze {asset_name}: layer {layer_index}/{len(layer_paths)} SKIP non-utf8 {rel_layer}")
            continue

        refs = asset_refs_in_text(content)
        if refs:
            layer_asset_refs[rel_layer] = refs

        for key, assign_to in [
            ("startTimeCode", "start"),
            ("endTimeCode", "end"),
            ("timeCodesPerSecond", "tcps"),
        ]:
            m = re.search(rf"\b{key}\s*=\s*([-+]?\d*\.?\d+)", content)
            if m:
                value = float(m.group(1))
                if assign_to == "start" and start_time is None:
                    start_time = value
                elif assign_to == "end" and end_time is None:
                    end_time = value
                elif assign_to == "tcps" and time_codes_per_second is None:
                    time_codes_per_second = value

        for mesh_name, block_start, _block_end, block in iter_usd_blocks(content, "Mesh"):
            counts_text = extract_bracket_array(content, "faceVertexCounts", block_start)
            counts = parse_int_array(counts_text or "")
            triangle_count = sum(max(0, c - 2) for c in counts)
            point_text = extract_bracket_array(content, "points", block_start)
            point_values = parse_array_numbers(point_text or "")
            meshes.append({
                "name": mesh_name,
                "layer": rel_layer,
                "faceCount": len(counts),
                "triangleCount": triangle_count,
                "vertexCountApprox": len(point_values) // 3 if point_values else None,
            })

        for mat_name, _block_start, _block_end, block in iter_usd_blocks(content, "Material"):
            materials.append({
                "name": mat_name,
                "layer": rel_layer,
                "textures": asset_refs_in_text(block),
            })

        # USD animation is usually represented as timeSamples on attributes.
        # Do this line-by-line.  A whole-file regex over large USDA layers can
        # backtrack badly and appear to hang, especially on generated animation
        # files.  Line scanning is boring, predictable, and gives useful progress.
        time_sample_count = 0
        for line in content.splitlines():
            if ".timeSamples" not in line or "=" not in line or "{" not in line:
                continue
            label = " ".join(line.split(".timeSamples", 1)[0].split())[-160:]
            animations.append({
                "name": label or "timeSamples",
                "layer": rel_layer,
                "type": "timeSamples",
            })
            time_sample_count += 1
        if time_sample_count:
            log(f"analyze {asset_name}: {rel_layer} timeSamples={time_sample_count}")

        log(f"analyze {asset_name}: layer {layer_index}/{len(layer_paths)} END {rel_layer} meshes={len(meshes)} materials={len(materials)} animations={len(animations)}")

    textures: List[Dict[str, Any]] = []
    for tex in sorted([p for p in asset_dir.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS], key=lambda p: str(p.relative_to(asset_dir)).lower()):
        dims = image_dimensions(tex)
        textures.append({
            "path": tex.relative_to(asset_dir).as_posix(),
            "dimensions": dims,
        })

    duration_seconds: Optional[float] = None
    if start_time is not None and end_time is not None:
        tcps = time_codes_per_second or 24.0
        if tcps:
            duration_seconds = max(0.0, (end_time - start_time) / tcps)

    if animations and duration_seconds is not None:
        for anim in animations:
            anim["durationSeconds"] = duration_seconds
            anim["startTimeCode"] = start_time
            anim["endTimeCode"] = end_time
            anim["timeCodesPerSecond"] = time_codes_per_second or 24.0

    return {
        "format": "Cinter3D",
        "version": 1,
        "asset": {
            "name": asset_name,
            "sourceUSDZ": str(source),
            "stagedUSDZ": str(output_usdz),
            "rootLayer": root_layer.relative_to(asset_dir).as_posix() if root_layer else None,
            "generatedAtUTC": _dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        },
        "summary": {
            "meshCount": len(meshes),
            "triangleCount": sum(int(m.get("triangleCount") or 0) for m in meshes),
            "materialCount": len(materials),
            "textureCount": len(textures),
            "animationTrackCount": len(animations),
            "durationSeconds": duration_seconds,
        },
        "layers": layers,
        "layerAssetReferences": layer_asset_refs,
        "meshes": meshes,
        "materials": materials,
        "textures": textures,
        "animations": animations,
    }


def write_cinter3d(asset_name: str, source: Path, asset_dir: Path, output_usdz: Path) -> None:
    log(f"Cinter3D START {asset_name}: assetDir={asset_dir}")
    cinter3d = analyze_cinter3d(asset_name, source, asset_dir, output_usdz)
    out = asset_dir / "Cinter3D.json"
    out.write_text(json.dumps(cinter3d, indent=2, sort_keys=False), encoding="utf-8")
    log(f"Cinter3D END {asset_name}: wrote {out}")


def process_asset(src: Path, runtime_dir: Path, usda_dir: Path, work_root: Path) -> None:
    asset_file = src.name
    asset_name = src.stem
    output = runtime_dir / asset_file
    asset_inspect = usda_dir / asset_name

    needs, reason = asset_needs_update(src, output, asset_inspect)
    if not needs:
        log(f"unchanged {asset_file}")
        return

    log(f"normalizing {asset_file} ({reason})")
    inspection_work = work_root / f"inspection_{asset_name}"
    tmp_inspect = work_root / f"inspect_out_{asset_name}"
    shutil.rmtree(inspection_work, ignore_errors=True)
    shutil.rmtree(tmp_inspect, ignore_errors=True)
    inspection_work.mkdir(parents=True, exist_ok=True)
    tmp_inspect.mkdir(parents=True, exist_ok=True)

    log(f"extract START {asset_file}: {src} -> {inspection_work}")
    safe_extract_zip(src, inspection_work)
    log(f"extract END {asset_file}: files={len(sorted_files(inspection_work))}")
    log(f"normalize tree START {asset_file}")
    normalize_inspection_tree(inspection_work)
    log(f"normalize tree END {asset_file}: files={len(sorted_files(inspection_work))} usda={len(sorted_files(inspection_work, '.usda'))} usdc={len(sorted_files(inspection_work, '.usdc'))} usdz={len(sorted_files(inspection_work, '.usdz'))}")

    # Copy before packaging so Cinter3D paths match the final inspection folder.
    # Write Cinter3D.json before usdzip so the viewer manifest is included in
    # the staged USDZ package as well as in the USDA inspection folder.
    shutil.copytree(inspection_work, tmp_inspect, dirs_exist_ok=True)
    write_cinter3d(asset_name, src, tmp_inspect, output)
    package_usdz_from_tree(tmp_inspect, output)
    stamp_file_for(tmp_inspect).write_text(str(source_mtime(src)), encoding="utf-8")

    if asset_inspect.exists():
        shutil.rmtree(asset_inspect)
    tmp_inspect.replace(asset_inspect)

    log(f"wrote {output}")
    log(f"wrote {asset_inspect}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Normalize source USDZ assets into staged USDZ and Cinter3D inspection folders.")
    parser.add_argument("--source", required=True, help="Source folder containing authored .usdz files")
    parser.add_argument("--runtime", required=True, help="Upload/staged output folder for normalized .usdz files")
    parser.add_argument("--usda", required=True, help="Inspection output folder for unrolled USDA trees and Cinter3D.json")
    args = parser.parse_args(argv)

    if sys.platform != "darwin":
        fail("USDZ normalization is only supported on macOS in this setup.")

    require_tool("usdcat")
    require_tool("usdzip")

    source_dir = Path(args.source).expanduser().resolve()
    runtime_dir = Path(args.runtime).expanduser().resolve()
    usda_dir = Path(args.usda).expanduser().resolve()

    if not source_dir.is_dir():
        fail(f"source folder does not exist: {source_dir}")

    runtime_dir.mkdir(parents=True, exist_ok=True)
    usda_dir.mkdir(parents=True, exist_ok=True)

    sources = sorted([p for p in source_dir.iterdir() if p.is_file() and p.suffix.lower() == ".usdz"], key=lambda p: p.name.lower())
    if not sources:
        log(f"WARNING: no .usdz files found in {source_dir}")
        return 0

    processed = 0
    skipped = 0
    with tempfile.TemporaryDirectory(prefix="cinter_usdz_") as tmp:
        work_root = Path(tmp)
        for src in sources:
            asset_name = src.stem
            output = runtime_dir / src.name
            asset_inspect = usda_dir / asset_name
            needs, _ = asset_needs_update(src, output, asset_inspect)
            if needs:
                processed += 1
                process_asset(src, runtime_dir, usda_dir, work_root)
            else:
                skipped += 1
                log(f"unchanged {src.name}")

    log(f"processed {processed} asset(s), skipped {skipped} unchanged asset(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
