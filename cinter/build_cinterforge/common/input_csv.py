"""CSV-backed authored build inputs.

Multi-sheet Excel inputs were replaced with one UTF-8 CSV per former worksheet.
A family is addressed by its base name, for example ``CinterForge Packs``;
files are named ``CinterForge Packs - Packs.csv`` and
``CinterForge Packs - DLC Mappings.csv`` beneath build_cinterforge/input.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

INPUT_DIR = Path(__file__).resolve().parent.parent / "input"


def family_prefix(name_or_path: str | Path) -> str:
    name = Path(name_or_path).name
    if name.lower().endswith(".csv"):
        name = name[:-4]
    return name.strip()


def family_files(name_or_path: str | Path) -> list[Path]:
    prefix = family_prefix(name_or_path)
    requested = Path(name_or_path)
    source_dir = requested.parent if requested.is_absolute() or requested.parent != Path(".") else INPUT_DIR
    direct = source_dir / f"{prefix}.csv"
    manifest = source_dir / "CinterForge Input Sheets.csv"
    files: list[Path] = []
    if manifest.is_file():
        with manifest.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = [row for row in csv.DictReader(handle) if str(row.get("family") or "").strip() == prefix]
        rows.sort(key=lambda row: int(str(row.get("order") or "0") or "0"))
        files = [source_dir / str(row.get("file") or "").strip() for row in rows]
        files = [path for path in files if path.is_file()]
    if not files:
        files = sorted(source_dir.glob(f"{prefix} - *.csv"), key=lambda p: p.name.casefold())
    if direct.is_file():
        files.insert(0, direct)
    return files

def family_exists(name_or_path: str | Path) -> bool:
    return bool(family_files(name_or_path))


def _sheet_name(path: Path, prefix: str) -> str:
    direct = f"{prefix}.csv"
    if path.name == direct:
        return prefix
    lead = f"{prefix} - "
    return path.stem[len(lead):] if path.stem.startswith(lead) else path.stem


def _value(text: str):
    if text == "":
        return None
    lowered = text.strip().lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    stripped = text.strip()
    try:
        if stripped and stripped.lstrip("+-").isdigit():
            return int(stripped)
        if stripped and any(ch in stripped for ch in (".", "e", "E")):
            return float(stripped)
    except ValueError:
        pass
    return text


@dataclass(frozen=True)
class CsvCell:
    value: object


class CsvWorksheet:
    def __init__(self, title: str, rows: list[list[object]]):
        self.title = title
        self._rows = rows
        self.max_row = len(rows)
        self.max_column = max((len(row) for row in rows), default=0)

    def iter_rows(self, min_row: int = 1, max_row: int | None = None, values_only: bool = False):
        start = max(0, min_row - 1)
        stop = self.max_row if max_row is None else min(self.max_row, max_row)
        for row in self._rows[start:stop]:
            padded = list(row) + [None] * (self.max_column - len(row))
            if values_only:
                yield tuple(padded)
            else:
                yield tuple(CsvCell(value) for value in padded)

    def cell(self, row: int, column: int) -> CsvCell:
        r = row - 1
        c = column - 1
        value = self._rows[r][c] if 0 <= r < len(self._rows) and 0 <= c < len(self._rows[r]) else None
        return CsvCell(value)


class CsvWorkbook:
    def __init__(self, worksheets: list[CsvWorksheet]):
        self.worksheets = worksheets
        self._by_name = {ws.title: ws for ws in worksheets}
        self.sheetnames = [ws.title for ws in worksheets]

    def __getitem__(self, name: str) -> CsvWorksheet:
        return self._by_name[name]


def load_csv_workbook(name_or_path: str | Path, **_ignored) -> CsvWorkbook:
    prefix = family_prefix(name_or_path)
    files = family_files(name_or_path)
    if not files:
        raise FileNotFoundError(f"CSV input family not found: {name_or_path}")
    worksheets: list[CsvWorksheet] = []
    # A single CSV can carry multiple original worksheets without forcing
    # unrelated schemas into one flat table. Each row retains its sheet and
    # exact CSV cell values; consumers still receive the normal workbook API.
    if len(files) == 1 and files[0].name == f"{prefix}.csv":
        with files[0].open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            header = next(reader, None)
            if header == ["Sheet", "Row JSON"]:
                sheets: dict[str, list[list[object]]] = {}
                for line, record in enumerate(reader, start=2):
                    if len(record) != 2 or not record[0]:
                        raise ValueError(f"Invalid multi-sheet CSV record at {files[0]}:{line}")
                    values = json.loads(record[1])
                    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                        raise ValueError(f"Invalid multi-sheet CSV row at {files[0]}:{line}")
                    sheets.setdefault(record[0], []).append([_value(v) for v in values])
                return CsvWorkbook([CsvWorksheet(title, rows) for title, rows in sheets.items()])
    for path in files:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = [[_value(value) for value in row] for row in csv.reader(handle)]
        title = _sheet_name(path, prefix)
        manifest = path.parent / "CinterForge Input Sheets.csv"
        if manifest.is_file():
            with manifest.open("r", encoding="utf-8-sig", newline="") as manifest_handle:
                for manifest_row in csv.DictReader(manifest_handle):
                    if str(manifest_row.get("family") or "").strip() == prefix and str(manifest_row.get("file") or "").strip() == path.name:
                        title = str(manifest_row.get("sheet") or title).strip() or title
                        break
        worksheets.append(CsvWorksheet(title, rows))
    return CsvWorkbook(worksheets)
