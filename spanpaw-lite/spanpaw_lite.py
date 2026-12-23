#!/usr/bin/env python3
"""SpanPaw Lite: a read-only local file reading/searching MCP server.

Zero third-party dependencies (Python standard library only).

Design notes
------------
* Every tool is rooted at a single jail directory (``--root``, default cwd).
  Paths are resolved with ``os.path.realpath`` and rejected when they escape
  the jail (including through symlinks or ``..``).
* The server never writes, deletes or renames anything.
* ``docx`` / ``xlsx`` / ``pptx`` are parsed in memory with ``zipfile`` plus
  ``xml.etree.ElementTree``; plain text is decoded as UTF-8 (with BOM).
* ``.zip`` archives can be listed and text members can be read; members are
  never extracted to disk.
* PDF is intentionally out of scope for v0.1 and raises a clear error.
* ``serve`` speaks newline-delimited JSON-RPC 2.0 over stdio and writes
  nothing but JSON-RPC messages to stdout.

Inspired by the "give AI agents focused local-file tools instead of dumping
whole files" idea of yiguoyi1/SpanPaw (https://github.com/yiguoyi1/SpanPaw),
implemented from scratch in Python (no Rust source or README text copied).
"""

from __future__ import annotations

import argparse
import codecs
import fnmatch
import json
import os
import posixpath
import re
import sys
import zipfile
import zlib
import xml.etree.ElementTree as ET
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

__version__ = "0.1.0"
SERVER_NAME = "spanpaw-lite"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

# Tool defaults / limits
DEFAULT_MAX_DEPTH = 3
DEFAULT_LIST_LIMIT = 200
DEFAULT_READ_OFFSET = 0
DEFAULT_READ_MAX_CHARS = 6000
DEFAULT_SEARCH_MAX_RESULTS = 20
DEFAULT_SEARCH_CONTEXT_CHARS = 80

MAX_LIST_DEPTH = 50
MAX_LIST_LIMIT = 1000
MAX_LIST_SCAN = 20000
MAX_READ_CHARS = 100000
MAX_READ_FILE_BYTES = 10 * 1024 * 1024
MAX_OFFICE_FILE_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_MEMBER_BYTES = 5 * 1024 * 1024
MAX_OFFICE_XML_BYTES = 20 * 1024 * 1024
MAX_SEARCH_RESULTS = 200
MAX_CONTEXT_CHARS = 1000
MAX_SEARCH_FILES = 500
MAX_SEARCH_FILE_BYTES = 5 * 1024 * 1024

# Directories skipped by list_files / search_files / archive walking.
SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        "env",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".idea",
        ".DS_Store",
    }
)

TEXT_EXTS = frozenset(
    {
        ".txt", ".text", ".md", ".markdown", ".mdx", ".rst",
        ".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".log",
        ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
        ".py", ".pyi", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx",
        ".html", ".htm", ".css", ".scss", ".less", ".xml", ".svg",
        ".sql", ".sh", ".bash", ".zsh", ".bat", ".cmd", ".ps1",
        ".c", ".h", ".cpp", ".cc", ".hpp", ".java", ".go", ".rs",
        ".rb", ".php", ".swift", ".kt", ".kts", ".lua", ".r", ".pl",
        ".tex", ".env", ".properties", ".gradle", ".dockerfile",
    }
)
TEXT_BASENAMES = frozenset(
    {
        ".gitignore", ".gitattributes", ".dockerignore", ".editorconfig",
        "Dockerfile", "Makefile", "README", "LICENSE", "CHANGELOG",
    }
)
OFFICE_EXTS = {".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx"}
SEARCHABLE_CATEGORIES = frozenset({"text", "docx", "xlsx", "pptx"})

# Errors that a damaged/unsupported zip member read can raise: zipfile wraps
# some problems in BadZipFile/runtime errors, while a corrupt deflate stream
# surfaces as zlib.error (or EOFError for a truncated stream).
ZIP_READ_ERRORS = (
    zipfile.BadZipFile,
    RuntimeError,
    OSError,
    EOFError,
    zlib.error,
    ValueError,
)

# XML namespaces are matched by local name, so files from different Office
# versions (and minimal test fixtures) parse the same way.


class SpanPawError(ValueError):
    """A user-facing validation or tool-execution error."""


# ---------------------------------------------------------------------------
# Small argument / text helpers
# ---------------------------------------------------------------------------


def _as_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise SpanPawError(f"{field} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise SpanPawError(f"{field} must be an integer")
    if isinstance(value, str) and re.match(r"^[+-]?\d+$", value.strip()):
        return int(value.strip())
    raise SpanPawError(f"{field} must be an integer")


def _int_in_range(value: Any, field: str, minimum: int, maximum: Optional[int]) -> int:
    number = _as_int(value, field)
    if number < minimum:
        raise SpanPawError(f"{field} must be >= {minimum}")
    if maximum is not None and number > maximum:
        raise SpanPawError(f"{field} must be <= {maximum}")
    return number


def _validate_glob(glob: Any) -> Optional[str]:
    if glob is None:
        return None
    if not isinstance(glob, str):
        raise SpanPawError("glob must be a string")
    cleaned = glob.strip()
    return cleaned or None


def _match_glob(rel_path: str, pattern: str) -> bool:
    """Match a jail-relative path or its basename with an fnmatch pattern."""
    if fnmatch.fnmatch(rel_path, pattern):
        return True
    basename = rel_path.rsplit("/", 1)[-1]
    return fnmatch.fnmatch(basename, pattern)


def _local(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _attr(elem: ET.Element, name: str) -> Optional[str]:
    for key, value in elem.attrib.items():
        if _local(key) == name:
            return value
    return None


def decode_text_bytes(data: bytes) -> str:
    """Decode text bytes: UTF-16 BOM or UTF-8 (with BOM), replacement on error."""
    if data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8-sig", errors="replace")


def decode_strict_utf8_text(data: bytes, label: str) -> str:
    """Decode a zip text member strictly as UTF-8 (BOM allowed).

    Unlike plain-text files (which decode with replacement characters), zip
    members are either valid UTF-8 text, or rejected as binary. NUL bytes are
    always treated as binary.
    """
    if b"\x00" in data:
        raise SpanPawError(f"{label} looks binary (contains NUL bytes)")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SpanPawError(
            f"{label} is not valid UTF-8 text (binary members are not supported)"
        ) from exc


def _collect_text(elem: ET.Element, skip_locals: Sequence[str] = ()) -> str:
    parts: List[str] = []
    skip = set(skip_locals)

    def walk(node: ET.Element) -> None:
        name = _local(node.tag)
        if name in skip:
            return
        if name == "t" and node.text:
            parts.append(node.text)
        for child in node:
            walk(child)

    walk(elem)
    return "".join(parts)


# ---------------------------------------------------------------------------
# Zip / Office parsing (in memory, read-only)
# ---------------------------------------------------------------------------


def _read_zip_member_limited(zf: zipfile.ZipFile, name: str, limit: int) -> bytes:
    try:
        info = zf.getinfo(name)
    except KeyError as exc:
        raise SpanPawError(f"required archive member is missing: {name}") from exc
    if info.file_size > limit:
        raise SpanPawError(
            f"archive member {name} is too large ({info.file_size} bytes > {limit})"
        )
    try:
        with zf.open(info) as handle:
            data = handle.read(limit + 1)
    except ZIP_READ_ERRORS as exc:
        raise SpanPawError(f"failed to read archive member {name}: {exc}") from exc
    if len(data) > limit:
        raise SpanPawError(f"archive member {name} exceeds the {limit}-byte limit")
    return data


def _docx_heading_level(style: Optional[str]) -> Optional[int]:
    if not style:
        return None
    normalized = style.strip().lower().replace(" ", "").replace("-", "")
    if normalized == "title":
        return 1
    match = re.match(r"^heading([1-9])$", normalized)
    if match:
        return int(match.group(1))
    if normalized in ("1", "2", "3", "4", "5", "6"):
        return int(normalized)
    return None


def _parse_docx(abs_path: str) -> Dict[str, Any]:
    with zipfile.ZipFile(abs_path) as zf:
        data = _read_zip_member_limited(zf, "word/document.xml", MAX_OFFICE_XML_BYTES)
    root = ET.fromstring(data)
    paragraphs: List[Dict[str, Any]] = []
    table_count = 0
    for node in root.iter():
        if _local(node.tag) == "tbl":
            table_count += 1
            continue
        if _local(node.tag) != "p":
            continue
        style: Optional[str] = None
        for child in node.iter():
            if _local(child.tag) == "pStyle":
                value = _attr(child, "val")
                if value:
                    style = value
                break
        pieces: List[str] = []

        def collect(current: ET.Element) -> None:
            name = _local(current.tag)
            if name == "pPr":
                # Paragraph properties (including tab-stop definitions) are
                # not content and must not leak into the paragraph text.
                return
            if name == "t":
                if current.text:
                    pieces.append(current.text)
            elif name == "tab":
                pieces.append("\t")
            elif name == "br":
                pieces.append("\n")
            for child in current:
                collect(child)

        collect(node)
        text = "".join(pieces).strip()
        if text:
            paragraphs.append({"text": text, "style": style})

    headings: List[Dict[str, Any]] = []
    blocks: List[Dict[str, str]] = []
    for index, paragraph in enumerate(paragraphs, 1):
        blocks.append({"locator": f"paragraph {index}", "text": paragraph["text"]})
        level = _docx_heading_level(paragraph["style"])
        if level is not None:
            headings.append(
                {
                    "paragraph": index,
                    "level": level,
                    "text": paragraph["text"],
                    "style": paragraph["style"],
                }
            )
    return {
        "type": "docx",
        "paragraphs": paragraphs,
        "headings": headings,
        "tables": table_count,
        "blocks": blocks,
        "text": "\n".join(paragraph["text"] for paragraph in paragraphs),
    }


def _xlsx_shared_strings(zf: zipfile.ZipFile) -> List[str]:
    names = set(zf.namelist())
    if "xl/sharedStrings.xml" not in names:
        return []
    data = _read_zip_member_limited(zf, "xl/sharedStrings.xml", MAX_OFFICE_XML_BYTES)
    root = ET.fromstring(data)
    strings: List[str] = []
    for item in root:
        if _local(item.tag) != "si":
            continue
        strings.append(_collect_text(item, skip_locals=("rPh",)))
    return strings


def _xlsx_target_path(target: Optional[str], fallback_index: int) -> str:
    if not target:
        return f"xl/worksheets/sheet{fallback_index}.xml"
    cleaned = target.replace("\\", "/").lstrip("/")
    if cleaned.startswith("xl/"):
        return posixpath.normpath(cleaned)
    return posixpath.normpath(posixpath.join("xl", cleaned))


def _col_to_index(letters: str) -> int:
    number = 0
    for char in letters.upper():
        number = number * 26 + (ord(char) - ord("A") + 1)
    return number


def _parse_cell_ref(ref: str) -> Optional[Tuple[int, int]]:
    match = re.match(r"^([A-Za-z]+)(\d+)$", ref.strip())
    if not match:
        return None
    col = _col_to_index(match.group(1))
    row = int(match.group(2))
    if col < 1 or row < 1:
        return None
    return row, col


def _xlsx_cell_value(cell: ET.Element, shared: Sequence[str]) -> str:
    cell_type = _attr(cell, "t") or "n"
    if cell_type == "inlineStr":
        for child in cell:
            if _local(child.tag) == "is":
                return _collect_text(child)
        return ""
    raw = ""
    for child in cell:
        if _local(child.tag) == "v":
            raw = child.text or ""
            break
    if cell_type == "s":
        try:
            index = int(raw.strip())
        except ValueError:
            return ""
        if 0 <= index < len(shared):
            return shared[index]
        return ""
    if cell_type == "b":
        return "TRUE" if raw.strip().lower() in ("1", "true") else "FALSE"
    return raw


def _parse_xlsx(abs_path: str) -> Dict[str, Any]:
    with zipfile.ZipFile(abs_path) as zf:
        names = set(zf.namelist())
        shared = _xlsx_shared_strings(zf)

        rels: Dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            root = ET.fromstring(
                _read_zip_member_limited(zf, "xl/_rels/workbook.xml.rels", MAX_OFFICE_XML_BYTES)
            )
            for rel in root.iter():
                if _local(rel.tag) != "Relationship":
                    continue
                rid = rel.attrib.get("Id")
                target = rel.attrib.get("Target")
                if rid and target:
                    rels[rid] = target

        sheet_defs: List[Tuple[str, str]] = []
        if "xl/workbook.xml" in names:
            root = ET.fromstring(
                _read_zip_member_limited(zf, "xl/workbook.xml", MAX_OFFICE_XML_BYTES)
            )
            for sheet in root.iter():
                if _local(sheet.tag) != "sheet":
                    continue
                name = _attr(sheet, "name") or f"Sheet{len(sheet_defs) + 1}"
                rid = _attr(sheet, "id")
                target = rels.get(rid) if rid else None
                sheet_defs.append((name, _xlsx_target_path(target, len(sheet_defs) + 1)))
        if not sheet_defs:
            worksheet_names = [
                name
                for name in names
                if re.match(r"^xl/worksheets/sheet\d+\.xml$", name)
            ]
            worksheet_names.sort(
                key=lambda name: int(re.search(r"sheet(\d+)\.xml$", name).group(1))  # type: ignore[union-attr]
            )
            sheet_defs = [
                (f"Sheet{index}", name)
                for index, name in enumerate(worksheet_names, 1)
            ]

        sheets: List[Dict[str, Any]] = []
        blocks: List[Dict[str, str]] = []
        lines: List[str] = []
        for sheet_name, sheet_path in sheet_defs:
            if sheet_path not in names:
                sheets.append(
                    {"name": sheet_name, "rows": 0, "cols": 0, "cells": []}
                )
                lines.append(f"## Sheet: {sheet_name}")
                continue
            root = ET.fromstring(
                _read_zip_member_limited(zf, sheet_path, MAX_OFFICE_XML_BYTES)
            )
            dimension: Optional[Tuple[int, int, int, int]] = None
            for node in root.iter():
                if _local(node.tag) == "dimension":
                    ref = _attr(node, "ref")
                    if ref and ":" in ref:
                        start_ref, end_ref = ref.split(":", 1)
                        start = _parse_cell_ref(start_ref)
                        end = _parse_cell_ref(end_ref)
                        if start and end:
                            dimension = (start[0], start[1], end[0], end[1])
                    elif ref:
                        single = _parse_cell_ref(ref)
                        if single:
                            dimension = (single[0], single[1], single[0], single[1])
                    break

            cells: List[Dict[str, Any]] = []
            for cell in root.iter():
                if _local(cell.tag) != "c":
                    continue
                ref = _attr(cell, "r")
                if not ref:
                    continue
                position = _parse_cell_ref(ref)
                if position is None:
                    continue
                value = _xlsx_cell_value(cell, shared)
                if value == "":
                    continue
                cells.append(
                    {
                        "ref": f"{re.match(r'^([A-Za-z]+)', ref.strip()).group(1).upper()}{position[0]}",  # type: ignore[union-attr]
                        "row": position[0],
                        "col": position[1],
                        "text": value,
                    }
                )
            cells.sort(key=lambda item: (item["row"], item["col"]))
            if cells:
                if dimension is not None:
                    rows = dimension[2] - dimension[0] + 1
                    cols = dimension[3] - dimension[1] + 1
                else:
                    rows = max(cell["row"] for cell in cells)
                    cols = max(cell["col"] for cell in cells)
            else:
                rows, cols = 0, 0
            sheets.append(
                {"name": sheet_name, "rows": rows, "cols": cols, "cells": cells}
            )

            lines.append(f"## Sheet: {sheet_name}")
            by_row: Dict[int, List[Dict[str, Any]]] = {}
            for cell in cells:
                by_row.setdefault(cell["row"], []).append(cell)
                blocks.append(
                    {
                        "locator": f"sheet {sheet_name}!{cell['ref']}",
                        "text": cell["text"],
                    }
                )
            for row_index in sorted(by_row):
                row_cells = sorted(by_row[row_index], key=lambda item: item["col"])
                lines.append("\t".join(cell["text"] for cell in row_cells))
        text = "\n".join(lines)
    return {"type": "xlsx", "sheets": sheets, "blocks": blocks, "text": text}


def _parse_pptx(abs_path: str) -> Dict[str, Any]:
    with zipfile.ZipFile(abs_path) as zf:
        names = zf.namelist()
        slide_names = [
            name for name in names if re.match(r"^ppt/slides/slide\d+\.xml$", name)
        ]
        slide_names.sort(
            key=lambda name: int(re.search(r"slide(\d+)\.xml$", name).group(1))  # type: ignore[union-attr]
        )
        slides: List[Dict[str, Any]] = []
        blocks: List[Dict[str, str]] = []
        lines: List[str] = []
        for index, slide_name in enumerate(slide_names, 1):
            root = ET.fromstring(
                _read_zip_member_limited(zf, slide_name, MAX_OFFICE_XML_BYTES)
            )
            title: Optional[str] = None
            for shape in root.iter():
                if _local(shape.tag) != "sp":
                    continue
                placeholder_type = ""
                for ph in shape.iter():
                    if _local(ph.tag) == "ph":
                        placeholder_type = (_attr(ph, "type") or "").strip()
                        break
                if placeholder_type not in ("title", "ctrTitle"):
                    continue
                title_parts: List[str] = []
                for paragraph in shape.iter():
                    if _local(paragraph.tag) != "p":
                        continue
                    line = "".join(
                        node.text or ""
                        for node in paragraph.iter()
                        if _local(node.tag) == "t"
                    ).strip()
                    if line:
                        title_parts.append(line)
                if title_parts:
                    title = " ".join(title_parts)
                    break

            paragraphs: List[str] = []
            for paragraph in root.iter():
                if _local(paragraph.tag) != "p":
                    continue
                line = "".join(
                    node.text or ""
                    for node in paragraph.iter()
                    if _local(node.tag) == "t"
                ).strip()
                if line:
                    paragraphs.append(line)
            if title is None and paragraphs:
                title = paragraphs[0]

            slides.append(
                {
                    "index": index,
                    "title": title or "",
                    "paragraphs": paragraphs,
                }
            )
            lines.append(f"## Slide {index}")
            lines.extend(paragraphs)
            for paragraph_index, paragraph_text in enumerate(paragraphs, 1):
                blocks.append(
                    {
                        "locator": f"slide {index}, paragraph {paragraph_index}",
                        "text": paragraph_text,
                    }
                )
        text = "\n".join(lines)
    return {"type": "pptx", "slides": slides, "blocks": blocks, "text": text}


def _parse_office(abs_path: str, category: str) -> Dict[str, Any]:
    try:
        size = os.path.getsize(abs_path)
    except OSError as exc:
        raise SpanPawError(f"cannot stat file: {exc}") from exc
    if size > MAX_OFFICE_FILE_BYTES:
        raise SpanPawError(
            f"office file is too large ({size} bytes > {MAX_OFFICE_FILE_BYTES} bytes)"
        )
    try:
        if category == "docx":
            return _parse_docx(abs_path)
        if category == "xlsx":
            return _parse_xlsx(abs_path)
        if category == "pptx":
            return _parse_pptx(abs_path)
    except SpanPawError:
        raise
    except (
        zipfile.BadZipFile,
        ET.ParseError,
        KeyError,
        ValueError,
        OSError,
        EOFError,
        zlib.error,
    ) as exc:
        raise SpanPawError(f"failed to parse .{category} file: {exc}") from exc
    raise SpanPawError(f"unsupported office type: {category}")


# ---------------------------------------------------------------------------
# Plain text / headings / snippets
# ---------------------------------------------------------------------------


def _read_plain_text(abs_path: str) -> str:
    try:
        size = os.path.getsize(abs_path)
    except OSError as exc:
        raise SpanPawError(f"cannot stat file: {exc}") from exc
    if size > MAX_READ_FILE_BYTES:
        raise SpanPawError(
            f"file is too large to read ({size} bytes > {MAX_READ_FILE_BYTES} bytes)"
        )
    try:
        with open(abs_path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        raise SpanPawError(f"cannot read file: {exc}") from exc
    return decode_text_bytes(data)


def _text_headings(text: str, markdown: bool) -> List[Dict[str, Any]]:
    lines = text.splitlines()
    headings: List[Dict[str, Any]] = []
    in_fence = False
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if markdown and (stripped.startswith("```") or stripped.startswith("~~~")):
            in_fence = not in_fence
            index += 1
            continue
        if in_fence:
            index += 1
            continue
        match = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if match:
            title = match.group(2).strip()
            if title:
                headings.append(
                    {"line": index + 1, "level": len(match.group(1)), "text": title}
                )
            index += 1
            continue
        if markdown and index + 1 < len(lines) and stripped:
            underline = lines[index + 1].strip()
            if re.match(r"^=+$", underline):
                headings.append({"line": index + 1, "level": 1, "text": stripped})
                index += 2
                continue
            if re.match(r"^-{3,}$", underline):
                headings.append({"line": index + 1, "level": 2, "text": stripped})
                index += 2
                continue
        index += 1
    return headings


def _make_snippet(text: str, start: int, end: int, context_chars: int) -> str:
    if context_chars <= 0:
        return text[start:end]
    left = context_chars // 2
    right = context_chars - left
    slice_start = max(0, start - left)
    slice_end = min(len(text), end + right)
    prefix = "…" if slice_start > 0 else ""
    suffix = "…" if slice_end < len(text) else ""
    body = text[slice_start:slice_end]
    body = body.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return prefix + body.strip() + suffix


# ---------------------------------------------------------------------------
# File walking / category detection
# ---------------------------------------------------------------------------


def _walk_files(start: str, max_depth: Optional[int]):
    """Yield (abs_path, depth) for regular files, sorted, skipping noise dirs."""
    def walk(current: str, depth: int):
        if max_depth is not None and depth > max_depth:
            return
        try:
            with os.scandir(current) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_symlink():
                    # Never follow symlinks while walking; explicit paths are
                    # still checked with realpath before reading.
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name in SKIP_DIRS:
                        continue
                    yield from walk(entry.path, depth + 1)
                elif entry.is_file(follow_symlinks=False):
                    yield entry.path, depth
            except OSError:
                continue

    yield from walk(start, 1)


def detect_category(abs_path: str) -> str:
    """Classify a file as text/docx/xlsx/pptx/zip/pdf/binary."""
    name = os.path.basename(abs_path)
    extension = os.path.splitext(name)[1].lower()
    if extension in OFFICE_EXTS:
        return OFFICE_EXTS[extension]
    if extension == ".pdf":
        return "pdf"
    if extension == ".zip":
        return "zip"
    if extension in TEXT_EXTS or name in TEXT_BASENAMES:
        return "text"
    # Unknown extension: sniff for binary content / UTF-8 decodability.
    try:
        with open(abs_path, "rb") as handle:
            chunk = handle.read(4096)
    except OSError:
        return "binary"
    if b"\x00" in chunk:
        return "binary"
    try:
        chunk.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "binary"
    return "text"


# ---------------------------------------------------------------------------
# Read-only file application
# ---------------------------------------------------------------------------


class SpanPaw:
    """Read-only local file access rooted at a single jail directory."""

    def __init__(self, root: Optional[str] = None):
        raw = root if root else os.getcwd()
        try:
            resolved = os.path.realpath(os.path.expanduser(str(raw)))
        except (OSError, ValueError) as exc:
            raise SpanPawError(f"invalid root directory: {root!r}") from exc
        if not os.path.exists(resolved):
            raise SpanPawError(f"root directory does not exist: {root}")
        if not os.path.isdir(resolved):
            raise SpanPawError(f"root is not a directory: {root}")
        self.root = resolved

    # -- paths -------------------------------------------------------------

    def _resolve(self, path: Any) -> str:
        if not isinstance(path, str) or not path.strip():
            raise SpanPawError("path must be a non-empty string")
        raw = path.strip()
        if "\x00" in raw:
            raise SpanPawError(f"invalid path: {path!r}")
        try:
            if os.path.isabs(raw):
                candidate = os.path.realpath(raw)
            else:
                candidate = os.path.realpath(os.path.join(self.root, raw))
            inside = os.path.commonpath([self.root, candidate]) == self.root
        except (ValueError, OSError) as exc:
            raise SpanPawError(f"invalid path: {path!r}") from exc
        if not inside:
            raise SpanPawError(f"path escapes root directory: {path}")
        return candidate

    def _rel(self, abs_path: str) -> str:
        rel = os.path.relpath(abs_path, self.root)
        if rel == ".":
            return "."
        return rel.replace(os.sep, "/")

    def _start_dir(self, root: Any) -> str:
        if root is None or (isinstance(root, str) and root.strip() == ""):
            candidate = self.root
        else:
            candidate = self._resolve(root)
        if not os.path.isdir(candidate):
            raise SpanPawError("root must be a directory")
        return candidate

    # -- list_files --------------------------------------------------------

    def list_files(
        self,
        root: Optional[str] = None,
        glob: Optional[str] = None,
        max_depth: Any = DEFAULT_MAX_DEPTH,
        limit: Any = DEFAULT_LIST_LIMIT,
    ) -> Dict[str, Any]:
        depth_limit = _int_in_range(max_depth, "max_depth", 0, MAX_LIST_DEPTH)
        limit_value = _int_in_range(limit, "limit", 1, MAX_LIST_LIMIT)
        pattern = _validate_glob(glob)
        start = self._start_dir(root)

        files: List[Dict[str, Any]] = []
        scanned = 0
        truncated = False
        for abs_path, _depth in _walk_files(start, depth_limit):
            scanned += 1
            if scanned > MAX_LIST_SCAN:
                truncated = True
                break
            rel = self._rel(abs_path)
            if pattern is not None and not _match_glob(rel, pattern):
                continue
            if len(files) >= limit_value:
                truncated = True
                break
            try:
                size = os.path.getsize(abs_path)
            except OSError:
                size = 0
            files.append(
                {
                    "path": rel,
                    "size": size,
                    "type": detect_category(abs_path),
                    "ext": os.path.splitext(abs_path)[1].lower(),
                }
            )
        return {
            "root": self._rel(start),
            "files": files,
            "count": len(files),
            "truncated": truncated,
        }

    # -- read_file ---------------------------------------------------------

    def read_file(
        self,
        path: Any,
        offset_chars: Any = DEFAULT_READ_OFFSET,
        max_chars: Any = DEFAULT_READ_MAX_CHARS,
        member: Optional[str] = None,
    ) -> Dict[str, Any]:
        offset = _int_in_range(offset_chars, "offset_chars", 0, None)
        budget = _int_in_range(max_chars, "max_chars", 1, MAX_READ_CHARS)
        if member is not None and (not isinstance(member, str) or not member):
            raise SpanPawError("member must be a non-empty string")

        abs_path = self._resolve(path)
        if not os.path.isfile(abs_path):
            raise SpanPawError(f"not a file: {path}")
        rel = self._rel(abs_path)
        category = detect_category(abs_path)

        if category == "pdf":
            raise SpanPawError("PDF is not supported in v0.1")
        if category == "binary":
            raise SpanPawError(f"unsupported binary file: {rel}")

        if category == "zip":
            try:
                with zipfile.ZipFile(abs_path) as zf:
                    if member is not None:
                        text = self._read_zip_member_text(zf, member)
                    else:
                        text = "\n".join(
                            f"{info.filename}\t{info.file_size}"
                            for info in zf.infolist()
                        )
            except (zipfile.BadZipFile, zlib.error) as exc:
                raise SpanPawError(f"not a valid zip archive: {rel}") from exc
        elif member is not None:
            raise SpanPawError("member is only supported for .zip files")
        elif category == "text":
            text = _read_plain_text(abs_path)
        else:
            text = _parse_office(abs_path, category)["text"]

        total = len(text)
        if offset >= total:
            chunk = ""
        else:
            chunk = text[offset : offset + budget]
        next_offset = offset + len(chunk)
        if next_offset > total:
            next_offset = total
        eof = next_offset >= total
        payload: Dict[str, Any] = {
            "path": rel,
            "type": category,
            "offset_chars": offset,
            "max_chars": budget,
            "total_chars": total,
            "next_offset": next_offset,
            "eof": eof,
            "content": chunk,
        }
        if member is not None:
            payload["member"] = member
        return payload

    @staticmethod
    def _read_zip_member_text(zf: zipfile.ZipFile, member: str) -> str:
        try:
            info = zf.getinfo(member)
        except KeyError as exc:
            raise SpanPawError(f"zip member not found: {member}") from exc
        if info.is_dir():
            raise SpanPawError(f"zip member is a directory: {member}")
        if info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
            raise SpanPawError(
                f"zip member is too large ({info.file_size} bytes > {MAX_ARCHIVE_MEMBER_BYTES})"
            )
        try:
            with zf.open(info) as handle:
                data = handle.read(MAX_ARCHIVE_MEMBER_BYTES + 1)
        except ZIP_READ_ERRORS as exc:
            raise SpanPawError(f"failed to read zip member {member}: {exc}") from exc
        if len(data) > MAX_ARCHIVE_MEMBER_BYTES:
            raise SpanPawError(
                f"zip member exceeds the {MAX_ARCHIVE_MEMBER_BYTES}-byte limit"
            )
        return decode_strict_utf8_text(data, f"zip member {member}")

    # -- search_files ------------------------------------------------------

    def _search_units(self, abs_path: str, category: str) -> List[Tuple[str, str]]:
        if category == "text":
            text = _read_plain_text(abs_path)
            return [
                (f"line {index}", line)
                for index, line in enumerate(text.splitlines(), 1)
            ]
        if category == "docx":
            document = _parse_office(abs_path, "docx")
        elif category == "xlsx":
            document = _parse_office(abs_path, "xlsx")
        elif category == "pptx":
            document = _parse_office(abs_path, "pptx")
        else:
            return []
        return [
            (block["locator"], block["text"]) for block in document.get("blocks", [])
        ]

    def search_files(
        self,
        query: Any,
        root: Optional[str] = None,
        glob: Optional[str] = None,
        max_results: Any = DEFAULT_SEARCH_MAX_RESULTS,
        context_chars: Any = DEFAULT_SEARCH_CONTEXT_CHARS,
    ) -> Dict[str, Any]:
        if not isinstance(query, str) or not query.strip():
            raise SpanPawError("query must be a non-empty string")
        max_results_value = _int_in_range(max_results, "max_results", 1, MAX_SEARCH_RESULTS)
        context_value = _int_in_range(context_chars, "context_chars", 0, MAX_CONTEXT_CHARS)
        pattern = _validate_glob(glob)
        start = self._start_dir(root)

        needle = query.lower()
        matches: List[Dict[str, str]] = []
        scanned = 0
        skipped = 0
        truncated = False
        scan_capped = False

        for abs_path, _depth in _walk_files(start, None):
            rel = self._rel(abs_path)
            if pattern is not None and not _match_glob(rel, pattern):
                continue
            try:
                category = detect_category(abs_path)
                size = os.path.getsize(abs_path)
            except OSError:
                skipped += 1
                continue
            if category not in SEARCHABLE_CATEGORIES:
                skipped += 1
                continue
            if size > MAX_SEARCH_FILE_BYTES:
                skipped += 1
                continue
            if scanned >= MAX_SEARCH_FILES:
                scan_capped = True
                break
            scanned += 1
            try:
                units = self._search_units(abs_path, category)
            except (
                SpanPawError,
                zipfile.BadZipFile,
                ET.ParseError,
                OSError,
                ValueError,
                EOFError,
                zlib.error,
            ):
                # A damaged/unreadable file is skipped and counted; it must
                # not fail the whole search.
                skipped += 1
                continue
            stop = False
            for locator, unit_text in units:
                position = unit_text.lower().find(needle)
                if position < 0:
                    continue
                end = position + len(needle)
                matches.append(
                    {
                        "path": rel,
                        "locator": locator,
                        "snippet": _make_snippet(unit_text, position, end, context_value),
                    }
                )
                if len(matches) > max_results_value:
                    stop = True
                    break
            if stop:
                break

        if len(matches) > max_results_value:
            truncated = True
            matches = matches[:max_results_value]
        if scan_capped:
            truncated = True
        return {
            "query": query,
            "root": self._rel(start),
            "results": matches,
            "count": len(matches),
            "truncated": truncated,
            "scanned_files": scanned,
            "skipped_files": skipped,
        }

    # -- outline_file ------------------------------------------------------

    def outline_file(self, path: Any) -> Dict[str, Any]:
        abs_path = self._resolve(path)
        if not os.path.isfile(abs_path):
            raise SpanPawError(f"not a file: {path}")
        rel = self._rel(abs_path)
        category = detect_category(abs_path)

        if category == "pdf":
            raise SpanPawError("PDF is not supported in v0.1")
        if category == "binary":
            raise SpanPawError(f"unsupported binary file: {rel}")
        if category == "zip":
            archive = self.archive_list(rel)
            return {
                "type": "zip",
                "path": rel,
                "count": archive["count"],
                "entries": archive["entries"],
            }
        if category == "text":
            text = _read_plain_text(abs_path)
            extension = os.path.splitext(abs_path)[1].lower()
            is_markdown = extension in (".md", ".markdown")
            return {
                "type": "markdown" if is_markdown else "text",
                "path": rel,
                "lines": len(text.splitlines()),
                "chars": len(text),
                "headings": _text_headings(text, markdown=is_markdown),
            }
        if category == "docx":
            document = _parse_office(abs_path, "docx")
            return {
                "type": "docx",
                "path": rel,
                "paragraphs": len(document["paragraphs"]),
                "tables": document["tables"],
                "headings": document["headings"],
            }
        if category == "xlsx":
            document = _parse_office(abs_path, "xlsx")
            return {
                "type": "xlsx",
                "path": rel,
                "sheet_count": len(document["sheets"]),
                "sheets": [
                    {
                        "name": sheet["name"],
                        "rows": sheet["rows"],
                        "cols": sheet["cols"],
                    }
                    for sheet in document["sheets"]
                ],
            }
        if category == "pptx":
            document = _parse_office(abs_path, "pptx")
            return {
                "type": "pptx",
                "path": rel,
                "slide_count": len(document["slides"]),
                "slides": [
                    {"index": slide["index"], "title": slide["title"]}
                    for slide in document["slides"]
                ],
            }
        raise SpanPawError(f"unsupported file type: {rel}")

    # -- archive_list ------------------------------------------------------

    def archive_list(self, path: Any) -> Dict[str, Any]:
        abs_path = self._resolve(path)
        if not os.path.isfile(abs_path):
            raise SpanPawError(f"not a file: {path}")
        rel = self._rel(abs_path)
        try:
            with zipfile.ZipFile(abs_path) as zf:
                entries = [
                    {"name": info.filename, "size": info.file_size}
                    for info in zf.infolist()
                ]
        except (zipfile.BadZipFile, OSError) as exc:
            raise SpanPawError(f"not a valid zip archive: {rel}") from exc
        return {"path": rel, "count": len(entries), "entries": entries}


# ---------------------------------------------------------------------------
# MCP tool definitions and dispatch
# ---------------------------------------------------------------------------


def _tool(
    name: str,
    title: str,
    description: str,
    properties: Dict[str, Any],
    required: Sequence[str] = (),
) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = list(required)
    return {
        "name": name,
        "title": title,
        "description": description,
        "inputSchema": schema,
    }


TOOLS: List[Dict[str, Any]] = [
    _tool(
        "list_files",
        "List files",
        "List files under the jail root (or a subdirectory) with size and "
        "detected type. Skips .git, node_modules, __pycache__, venv and similar "
        "directories and does not follow symlinks while walking.",
        {
            "root": {
                "type": "string",
                "description": "Subdirectory relative to the jail root. Defaults to '.'.",
            },
            "glob": {
                "type": "string",
                "description": "Optional fnmatch pattern matched against the root-relative path or basename.",
            },
            "max_depth": {
                "type": "integer",
                "minimum": 0,
                "maximum": MAX_LIST_DEPTH,
                "default": DEFAULT_MAX_DEPTH,
                "description": "Directory depth relative to root: files directly in root are depth 1. Default 3.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIST_LIMIT,
                "default": DEFAULT_LIST_LIMIT,
                "description": "Maximum number of files to return. Default 200.",
            },
        },
    ),
    _tool(
        "read_file",
        "Read file",
        "Read a text / docx / xlsx / pptx file in character-budgeted chunks. "
        "Pass offset_chars=next_offset to continue; eof tells you when done. "
        "For .zip archives, omit member to list entries as text or pass member "
        "to read a text member. PDF is not supported in v0.1.",
        {
            "path": {
                "type": "string",
                "description": "File path relative to the jail root (or absolute inside it).",
            },
            "offset_chars": {
                "type": "integer",
                "minimum": 0,
                "default": DEFAULT_READ_OFFSET,
                "description": "Character offset to start from (default 0).",
            },
            "max_chars": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_READ_CHARS,
                "default": DEFAULT_READ_MAX_CHARS,
                "description": "Maximum characters to return (default 6000).",
            },
            "member": {
                "type": "string",
                "description": "Optional text member name inside a .zip file.",
            },
        },
        required=("path",),
    ),
    _tool(
        "search_files",
        "Search files",
        "Case-insensitive literal search across text, docx, xlsx and pptx files "
        "under the jail root. Each result carries the path, a locator (line, "
        "paragraph, sheet!cell, slide) and a short snippet. Noise directories "
        "are skipped; scanned files and results are capped.",
        {
            "query": {"type": "string", "description": "Literal text to search for."},
            "root": {
                "type": "string",
                "description": "Subdirectory relative to the jail root. Defaults to '.'.",
            },
            "glob": {
                "type": "string",
                "description": "Optional fnmatch pattern matched against the root-relative path or basename.",
            },
            "max_results": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_SEARCH_RESULTS,
                "default": DEFAULT_SEARCH_MAX_RESULTS,
                "description": "Maximum number of matches to return. Default 20.",
            },
            "context_chars": {
                "type": "integer",
                "minimum": 0,
                "maximum": MAX_CONTEXT_CHARS,
                "default": DEFAULT_SEARCH_CONTEXT_CHARS,
                "description": "Characters of context kept around the match. Default 80.",
            },
        },
        required=("query",),
    ),
    _tool(
        "outline_file",
        "Outline file",
        "Return a structural outline without the full content: headings for "
        "md/txt, paragraph count and headings for docx, sheet names and "
        "row/column counts for xlsx, slide count and titles for pptx, entries "
        "for zip.",
        {
            "path": {
                "type": "string",
                "description": "File path relative to the jail root (or absolute inside it).",
            },
        },
        required=("path",),
    ),
    _tool(
        "archive_list",
        "Archive list",
        "List the entries (name and uncompressed size) of a zip archive. "
        "Nothing is extracted or modified.",
        {
            "path": {
                "type": "string",
                "description": "Zip file path relative to the jail root (or absolute inside it).",
            },
        },
        required=("path",),
    ),
]

TOOL_NAMES = {tool["name"] for tool in TOOLS}


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def execute_tool(app: SpanPaw, name: Any, arguments: Any) -> str:
    if not isinstance(name, str) or not name:
        raise SpanPawError("tool name must be a non-empty string")
    if name not in TOOL_NAMES:
        raise SpanPawError(f"unknown tool: {name}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, Mapping):
        raise SpanPawError("arguments must be an object")
    args = arguments

    if name == "list_files":
        return _dumps(
            app.list_files(
                root=args.get("root"),
                glob=args.get("glob"),
                max_depth=args.get("max_depth", DEFAULT_MAX_DEPTH),
                limit=args.get("limit", DEFAULT_LIST_LIMIT),
            )
        )
    if name == "read_file":
        if "path" not in args:
            raise SpanPawError("missing required argument: path")
        return _dumps(
            app.read_file(
                path=args.get("path"),
                offset_chars=args.get("offset_chars", DEFAULT_READ_OFFSET),
                max_chars=args.get("max_chars", DEFAULT_READ_MAX_CHARS),
                member=args.get("member"),
            )
        )
    if name == "search_files":
        if "query" not in args:
            raise SpanPawError("missing required argument: query")
        return _dumps(
            app.search_files(
                query=args.get("query"),
                root=args.get("root"),
                glob=args.get("glob"),
                max_results=args.get("max_results", DEFAULT_SEARCH_MAX_RESULTS),
                context_chars=args.get("context_chars", DEFAULT_SEARCH_CONTEXT_CHARS),
            )
        )
    if name == "outline_file":
        if "path" not in args:
            raise SpanPawError("missing required argument: path")
        return _dumps(app.outline_file(args.get("path")))
    if name == "archive_list":
        if "path" not in args:
            raise SpanPawError("missing required argument: path")
        return _dumps(app.archive_list(args.get("path")))
    raise SpanPawError(f"unknown tool: {name}")  # pragma: no cover


# ---------------------------------------------------------------------------
# MCP stdio server (newline-delimited JSON-RPC 2.0)
# ---------------------------------------------------------------------------


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _rpc_error(
    request_id: Any, code: int, message: str, data: Any = None
) -> Dict[str, Any]:
    error: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _rpc_result(request_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


class McpServer:
    """Newline-delimited JSON-RPC 2.0 MCP server over text streams."""

    def __init__(self, app: SpanPaw, stdin: Any = None, stdout: Any = None):
        self.app = app
        self.stdin = stdin if stdin is not None else sys.stdin
        self.stdout = stdout if stdout is not None else sys.stdout

    # -- transport ---------------------------------------------------------

    def send(self, payload: Mapping[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        self.stdout.write(line + "\n")
        self.stdout.flush()

    def run(self) -> None:
        for raw_line in self.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                self.send(_rpc_error(None, -32700, f"Parse error: {exc.msg}"))
                continue
            response = self.handle_message(message)
            if response is not None:
                self.send(response)

    # -- message handling --------------------------------------------------

    def handle_message(self, message: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(message, dict):
            return _rpc_error(None, -32600, "Invalid Request: expected a JSON object")
        is_notification = "id" not in message
        request_id = message.get("id")
        if message.get("jsonrpc") != "2.0":
            if is_notification:
                return None
            return _rpc_error(
                request_id, -32600, "Invalid Request: jsonrpc must be '2.0'"
            )
        method = message.get("method")
        if not isinstance(method, str) or not method:
            if is_notification:
                return None
            return _rpc_error(request_id, -32600, "Invalid Request: missing method")
        params = message.get("params")
        if params is None:
            params = {}

        if is_notification:
            # Notifications (including notifications/initialized) get no reply.
            return None

        try:
            result = self._dispatch(method, params)
        except RpcError as exc:
            return _rpc_error(request_id, exc.code, exc.message, exc.data)
        except Exception as exc:  # pragma: no cover - defensive guard
            return _rpc_error(request_id, -32603, f"Internal error: {exc}")
        return _rpc_result(request_id, result)

    def _dispatch(self, method: str, params: Any) -> Any:
        if method == "initialize":
            requested = params.get("protocolVersion") if isinstance(params, dict) else None
            protocol = (
                requested
                if isinstance(requested, str) and requested
                else DEFAULT_PROTOCOL_VERSION
            )
            return {
                "protocolVersion": protocol,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": __version__},
                "instructions": (
                    "Read-only local file tools. Use list_files/search_files to "
                    "locate files, outline_file for structure, read_file with "
                    "offset_chars/max_chars for chunked reading, and archive_list "
                    "for zip entries. All paths are confined to the configured root."
                ),
            }
        if method == "ping":
            return {}
        if method == "notifications/initialized":
            # Tolerate clients that (incorrectly) send it as a request.
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            if not isinstance(params, dict):
                raise RpcError(-32602, "Invalid params: expected an object")
            name = params.get("name")
            if not isinstance(name, str) or not name:
                raise RpcError(
                    -32602, "Invalid params: 'name' must be a non-empty string"
                )
            arguments = params.get("arguments", {})
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                raise RpcError(
                    -32602, "Invalid params: 'arguments' must be an object"
                )
            try:
                text = execute_tool(self.app, name, arguments)
            except Exception as exc:
                # Tool execution errors are reported in-band with isError: true.
                return {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                }
            return {"content": [{"type": "text", "text": text}]}
        raise RpcError(-32601, f"Method not found: {method}")


def serve_forever(app: SpanPaw) -> int:
    """Run the MCP stdio server until stdin closes."""
    try:
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    server = McpServer(app)
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spanpaw_lite.py",
        description=(
            "SpanPaw Lite: read-only local file reading/searching MCP server. "
            "All paths are confined to --root (default: current working directory)."
        ),
    )
    parser.add_argument(
        "--root",
        metavar="DIR",
        default=None,
        help="Jail root directory (default: current working directory)",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")
    subparsers.required = True

    def add_root_option(subparser: argparse.ArgumentParser) -> None:
        # Accept --root after the subcommand too; it overrides the global one.
        subparser.add_argument(
            "--root",
            dest="root_sub",
            metavar="DIR",
            default=None,
            help="Jail root directory (overrides the global --root)",
        )

    p_serve = subparsers.add_parser(
        "serve", help="Run the MCP stdio server (newline-delimited JSON-RPC 2.0)"
    )
    add_root_option(p_serve)

    p_list = subparsers.add_parser("list", help="List files as JSON")
    add_root_option(p_list)
    p_list.add_argument("subdir", nargs="?", default=None, metavar="ROOT", help="Subdirectory to list (default: jail root)")
    p_list.add_argument("--glob", default=None, help="fnmatch pattern on path or basename")
    p_list.add_argument("--max-depth", type=int, default=DEFAULT_MAX_DEPTH, dest="max_depth")
    p_list.add_argument("--limit", type=int, default=DEFAULT_LIST_LIMIT)

    p_read = subparsers.add_parser("read", help="Read a file in chunks as JSON")
    add_root_option(p_read)
    p_read.add_argument("path", help="File path relative to the jail root")
    p_read.add_argument("--offset-chars", type=int, default=DEFAULT_READ_OFFSET, dest="offset_chars")
    p_read.add_argument("--max-chars", type=int, default=DEFAULT_READ_MAX_CHARS, dest="max_chars")
    p_read.add_argument("--member", default=None, help="Text member name inside a .zip file")

    p_search = subparsers.add_parser("search", help="Search files as JSON")
    add_root_option(p_search)
    p_search.add_argument("query", help="Literal text to search for")
    p_search.add_argument("subdir", nargs="?", default=None, metavar="ROOT", help="Subdirectory to search (default: jail root)")
    p_search.add_argument("--glob", default=None, help="fnmatch pattern on path or basename")
    p_search.add_argument("--max-results", type=int, default=DEFAULT_SEARCH_MAX_RESULTS, dest="max_results")
    p_search.add_argument("--context-chars", type=int, default=DEFAULT_SEARCH_CONTEXT_CHARS, dest="context_chars")

    p_outline = subparsers.add_parser("outline", help="Print a structural outline as JSON")
    add_root_option(p_outline)
    p_outline.add_argument("path", help="File path relative to the jail root")

    p_archive = subparsers.add_parser("archive", help="List zip entries as JSON")
    add_root_option(p_archive)
    p_archive.add_argument("path", help="Zip file path relative to the jail root")

    return parser


def _emit_json(value: Any) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root_arg = getattr(args, "root_sub", None) or args.root

    try:
        app = SpanPaw(root_arg)
        if args.command == "serve":
            return serve_forever(app)
        if args.command == "list":
            _emit_json(
                app.list_files(
                    root=args.subdir,
                    glob=args.glob,
                    max_depth=args.max_depth,
                    limit=args.limit,
                )
            )
        elif args.command == "read":
            _emit_json(
                app.read_file(
                    path=args.path,
                    offset_chars=args.offset_chars,
                    max_chars=args.max_chars,
                    member=args.member,
                )
            )
        elif args.command == "search":
            _emit_json(
                app.search_files(
                    query=args.query,
                    root=args.subdir,
                    glob=args.glob,
                    max_results=args.max_results,
                    context_chars=args.context_chars,
                )
            )
        elif args.command == "outline":
            _emit_json(app.outline_file(args.path))
        elif args.command == "archive":
            _emit_json(app.archive_list(args.path))
        else:  # pragma: no cover - argparse enforces a valid command
            parser.error(f"unknown command: {args.command}")
            return 2
    except (
        SpanPawError,
        OSError,
        zipfile.BadZipFile,
        ET.ParseError,
        EOFError,
        zlib.error,
    ) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
