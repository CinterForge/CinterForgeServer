#!/usr/bin/env python3
"""Convert all XLSX worksheets under authored CinterForge sources to CSV.

Standard-library only. Default is NON-DESTRUCTIVE. After reviewing the manifest,
run with --delete-originals to remove workbooks only after all conversions validate.

From Cinter repository root:
  python3 CinterForge/CinterForgeServer/cinter/build_cinterforge/tests/convert_xlsx_to_csv.py
  python3 CinterForge/CinterForgeServer/cinter/build_cinterforge/tests/convert_xlsx_to_csv.py --delete-originals
"""

import argparse
import csv
import json
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from datetime import datetime, timezone

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "p": "http://schemas.openxmlformats.org/package/2006/relationships"}
M = "{" + NS["m"] + "}"
R = "{" + NS["r"] + "}"


def column_number(cell_ref):
    letters = re.match(r"[A-Z]+", cell_ref)
    if not letters:
        raise ValueError(f"Invalid cell reference: {cell_ref}")
    result = 0
    for char in letters.group():
        result = result * 26 + ord(char) - 64
    return result


def safe_sheet_name(name):
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not cleaned:
        raise ValueError(f"Worksheet name cannot form a filename: {name!r}")
    return cleaned


def load_shared_strings(archive):
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    return ["".join(part.text or "" for part in item.iter(M + "t"))
            for item in root.findall("m:si", NS)]


def worksheets(archive):
    book = ET.fromstring(archive.read("xl/workbook.xml"))
    rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {}
    for rel in rels:
        target = rel.attrib.get("Target", "")
        if target.startswith("/"):
            target = target.lstrip("/")
        else:
            target = "xl/" + target
        targets[rel.attrib["Id"]] = os.path.normpath(target).replace("\\", "/")
    for sheet in book.findall("m:sheets/m:sheet", NS):
        path = targets[sheet.attrib[R + "id"]]
        if path not in archive.namelist():
            raise ValueError(f"Worksheet XML missing: {path}")
        yield sheet.attrib["name"], path


def extract_rows(archive, sheet_path, strings):
    root = ET.fromstring(archive.read(sheet_path))
    values = {}
    max_col = 0
    max_row = 0
    for row in root.findall("m:sheetData/m:row", NS):
        for cell in row.findall("m:c", NS):
            ref = cell.attrib.get("r", "")
            match = re.fullmatch(r"([A-Z]+)([1-9][0-9]*)", ref)
            if not match:
                raise ValueError(f"Invalid or missing cell reference: {ref!r}")
            col = column_number(ref) - 1
            row_idx = int(match.group(2)) - 1
            if col > 16383 or row_idx > 1048575:
                raise ValueError(f"Cell outside XLSX limits: {ref}")
            formula = cell.find("m:f", NS)
            value = cell.find("m:v", NS)
            inline = cell.find("m:is", NS)
            raw = value.text if value is not None else None
            if formula is not None and raw is None:
                raise ValueError(f"Formula has no cached result: {sheet_path}!{ref}. Recalculate and save workbook first.")
            kind = cell.attrib.get("t", "n")
            if kind == "s":
                if raw is None:
                    raise ValueError(f"Shared string index missing: {sheet_path}!{ref}")
                text = strings[int(raw)]
            elif kind == "inlineStr":
                text = "".join(node.text or "" for node in inline.iter(M + "t")) if inline is not None else ""
            elif kind == "b":
                text = "TRUE" if raw == "1" else "FALSE"
            elif kind == "e":
                raise ValueError(f"Spreadsheet error at {sheet_path}!{ref}: {raw}")
            else:
                text = raw or ""
            values[(row_idx, col)] = text
            max_row = max(max_row, row_idx + 1)
            max_col = max(max_col, col + 1)
    if max_col > 4096 or max_row > 1000000:
        raise ValueError(f"Unusually large worksheet ({max_row} rows x {max_col} cols): {sheet_path}")
    rows = [[values.get((r, c), "") for c in range(max_col)] for r in range(max_row)]
    while rows and not any(value != "" for value in rows[-1]):
        rows.pop()
    return rows


def convert_workbook(path):
    result = []
    with zipfile.ZipFile(path) as archive:
        strings = load_shared_strings(archive)
        sheets = list(worksheets(archive))
        if not sheets:
            raise ValueError("Workbook has no worksheets")
        names = set()
        for name, xml_path in sheets:
            filename = f"{path.stem} - {safe_sheet_name(name)}.csv"
            if filename.casefold() in names:
                raise ValueError(f"Duplicate output filename: {filename}")
            names.add(filename.casefold())
            result.append((name, path.with_name(filename), extract_rows(archive, xml_path, strings)))
    return result


def write_verified_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="csv-conversion-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerows(rows)
        with open(tmp, "r", newline="", encoding="utf-8-sig") as stream:
            actual = list(csv.reader(stream))
        if actual != rows:
            raise ValueError(f"CSV round-trip validation failed: {path}")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, help="CinterForge directory; defaults to auto-detect from script or current directory")
    parser.add_argument("--delete-originals", action="store_true", help="Delete XLSX only after ALL conversions pass")
    parser.add_argument("--overwrite", action="store_true", help="Allow replacement of existing CSV outputs")
    args = parser.parse_args()

    if args.repo_root:
        root = args.repo_root.resolve()
    else:
        candidates = [Path.cwd(), Path.cwd() / "CinterForge"] + list(Path(__file__).resolve().parents)
        root = next((p for p in candidates if (p / "CinterForgePlugins" / "Assistants").is_dir()
                     and (p / "CinterForgeServer" / "cinter" / "build_cinterforge").is_dir()), None)
        if root is None:
            parser.error("Cannot locate CinterForge root; pass --repo-root")

    source_roots = [root / "CinterForgePlugins" / "Assistants",
                    root / "CinterForgeServer" / "cinter" / "build_cinterforge"]
    books = sorted((p for folder in source_roots for p in folder.rglob("*.xlsx")
                    if not p.name.startswith("~$") and "Builds" not in p.parts), key=str)
    if not books:
        print("No XLSX workbooks found in authored source directories.")
        return 0

    manifest = {"generated_utc": datetime.now(timezone.utc).isoformat(),
                "repo_root": str(root), "workbooks": [], "status": "incomplete"}
    planned = []
    try:
        seen = set()
        for book in books:
            sheets = convert_workbook(book)
            entry = {"source": str(book.relative_to(root)), "worksheets": []}
            for sheet_name, output, rows in sheets:
                if output in seen:
                    raise ValueError(f"CSV destination collision: {output}")
                seen.add(output)
                if output.exists() and not args.overwrite:
                    raise FileExistsError(f"CSV exists; refusing overwrite: {output} (use --overwrite)")
                entry["worksheets"].append({"sheet": sheet_name, "csv": str(output.relative_to(root)),
                                            "rows": len(rows), "columns": max(map(len, rows), default=0)})
                planned.append((output, rows))
            manifest["workbooks"].append(entry)
        print(f"Validated XLSX input: {len(books)} workbooks, {len(planned)} worksheets")
        for output, rows in planned:
            write_verified_csv(output, rows)
            print(f"  OK {output.relative_to(root)} ({len(rows)} rows)")
        manifest["status"] = "validated"
        manifest["deleted_originals"] = False
        if args.delete_originals:
            for book in books:
                book.unlink()
                print(f"  DELETED {book.relative_to(root)}")
            manifest["deleted_originals"] = True
    except Exception as exc:
        manifest["error"] = str(exc)
        print(f"ERROR: {exc}", file=sys.stderr)
        return_code = 1
    else:
        return_code = 0
    # The manifest is generated output, not authored source. Resolve it through
    # the shared filesystem authority so running from Cinter never creates
    # CinterForge/Builds inside the checkout.
    server_root = Path(__file__).resolve().parents[3]
    if str(server_root) not in sys.path:
        sys.path.insert(0, str(server_root))
    from cinter.io.CinterFileIO import cinterforgeBuildsRootPath

    manifest_path = cinterforgeBuildsRootPath(root) / "Manifest" / "xlsx_to_csv_conversion.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Manifest: {manifest_path}")
    return return_code


if __name__ == "__main__":
    raise SystemExit(main())
