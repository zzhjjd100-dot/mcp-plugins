# spanpaw-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

**What it solves:** let your agent read local files without dumping whole files into context — paged reading, literal search and structural outlines across text, DOCX, XLSX, PPTX and ZIP. Read-only and confined to a root directory.

**Quick start:** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/spanpaw-lite && python3 spanpaw_lite.py --help`

A **read-only local file reading/searching MCP server for AI agents**: confine every tool to a root directory (`--root`, default current directory) and expose directory listing, character-budgeted paged reading, cross-format search, structural outlines, and zip entry listing. Supports plain text and `.docx` / `.xlsx` / `.pptx` / `.zip` (text members). **Python 3 standard library only — zero third-party dependencies; it never writes, deletes, or modifies files.**

> Inspired by the "give agents a focused set of local file tools (see the structure, read on demand, then search) instead of dumping whole files into context" idea of [yiguoyi1/SpanPaw](https://github.com/yiguoyi1/SpanPaw). This project is an independent Python implementation; **no Rust source code or README text was copied**.

Part of the [mcp-plugins](../README.md) collection. · [中文说明](README.zh-CN.md)

## Demo

![CLI demo](demo/demo.svg)

`demo/sample/` holds the two tiny files used in the recording; run `bash demo/demo.sh` to reproduce the exact output. The search, outline and paged-read tools are shown in one 44-line terminal capture.

## Features

- `list_files`: list file paths, sizes, and detected types; supports subdirectories, `glob`, depth and count limits; skips `.git`, `node_modules`, `__pycache__`, `venv`, etc.
- `read_file`: paged reading by **character** budget (`offset_chars` / `max_chars` → `content`, `next_offset`, `total_chars`, `eof`). Supports plain text, `.docx`, `.xlsx`, `.pptx`; `.zip` can list entries or read text members.
- `search_files`: case-insensitive **literal search** across plain text / docx / xlsx / pptx within the root, returning `path` + locator (line / paragraph / `sheet name!cell` / slide paragraph) + `snippet`; skips noise directories and symlinks; limits scanned files and results.
- `outline_file`: structure without reading the whole file: md/txt headings; docx paragraph count/headings; xlsx sheet names and dimensions; pptx slide count/titles; zip entries.
- `archive_list`: list zip entries (name / uncompressed size) without extracting or writing to disk.
- Security fence: every path is resolved with `os.path.realpath` and must stay inside `--root`; `..`, external absolute paths, and symlinks pointing outside are rejected.
- MCP stdio (newline-delimited JSON-RPC 2.0): `initialize`, `notifications/initialized`, `tools/list`, `tools/call`, `ping`; stdout carries JSON-RPC only; tool errors return `isError: true`.
- CLI subcommands: `serve` / `list` / `read` / `search` / `outline` / `archive`.

## Files

| File | Description |
| --- | --- |
| `spanpaw_lite.py` | Entire implementation (path fence, format parsing, search, MCP server, CLI) |
| `tests/test_spanpaw.py` | 25 `unittest` cases (minimal docx/xlsx/pptx/zip fixtures, corrupt deflate streams, escape tests, read-only check, full subprocess MCP flow) |
| `demo/demo.sh` | Reproducible CLI demo (real output, used for the demo image) |
| `demo/demo.svg` | Terminal-style demo image rendered from the real demo output |
| `demo/sample/` | Two tiny sample files used by the demo |
| `README.md` | English README (this file) |
| `README.zh-CN.md` | Chinese README |
| `LICENSE` | MIT |
| `.gitignore` | Ignores caches, etc. |
| `pyproject.toml` | Python packaging metadata (console script `spanpaw-lite`) |
| `Dockerfile` | Minimal stdio container image with the MCP registry OCI ownership label |
| `server.json` | MCP Registry manifest (published as `io.github.zzhjjd100-dot/spanpaw-lite` via the GHCR OCI image) |

## Requirements

- Python 3.9+ (standard library only: `zipfile`, `xml.etree.ElementTree`, `json`, `argparse`, `fnmatch`, etc.).
- Local development environment: Python 3.15.2. CI tests Python 3.9, 3.12, and 3.13.

## Install

No `pip install` required. Run it from a checkout:

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/spanpaw-lite
python3 spanpaw_lite.py --help
python3 spanpaw_lite.py --root . list --glob "*.md"
```

(Optional) `chmod +x spanpaw_lite.py` then run `./spanpaw_lite.py ...` directly.

Optional isolated install from a checkout:

```bash
python3 -m pip install .
spanpaw-lite --help
```

Published on the official MCP Registry as `io.github.zzhjjd100-dot/spanpaw-lite` (OCI image `ghcr.io/zzhjjd100-dot/spanpaw-lite:0.1.0`).

## MCP configuration

```json
{
  "mcpServers": {
    "spanpaw": {
      "command": "python3",
      "args": [
        "/path/to/spanpaw-lite/spanpaw_lite.py",
        "--root",
        "/path/to/workspace",
        "serve"
      ]
    }
  }
}
```

Notes:

- Prefer the absolute path of `python3` (find it with `which python3`); use absolute paths for the script and `--root` as well.
- `--root` is the **only directory that may be accessed**. If omitted it defaults to the server process's current working directory (an MCP host may set the cwd elsewhere, so pass `--root` explicitly).
- Local stdio, no listening port, no network or authentication; stderr is only for startup errors, stdout outputs JSON-RPC only.
- Whether tool calls run automatically is decided by the MCP host; this project does not bypass host permissions.

## Tools

`tools/call` returns `content: [{"type": "text", "text": "..."}]`, where `text` is indented JSON (Chinese characters are not escaped). Tool execution errors (invalid arguments, path escape, missing file, unsupported format, etc.) return `isError: true` with text starting with `Error:`.

### `list_files(root?, glob?, max_depth=3, limit=200)`

- `root`: a subdirectory relative to the jail root (or an absolute directory inside the jail), default `.`.
- `glob`: an `fnmatch` pattern matched against the **jail-root-relative path** or the **file name**; e.g. `*.py`, `src/*.md`, `app.py`.
- `max_depth`: depth relative to `root`; **a file directly under root has depth 1**; `0` lists no files; default 3, max 50.
- `limit`: default 200, max 1000; content scan file cap 20000.
- Returns:

```json
{
  "root": ".",
  "files": [
    {"path": "docs/readme.md", "size": 123, "type": "text", "ext": ".md"}
  ],
  "count": 1,
  "truncated": false
}
```

- `type` values: `text` / `docx` / `xlsx` / `pptx` / `zip` / `pdf` / `binary`. Files are ordered by path (depth-first with ordered directory names; final results sorted by path ascending).
- Skipped directories: `.git`, `.hg`, `.svn`, `node_modules`, `__pycache__`, `.venv`, `venv`, `env`, `.tox`, `.mypy_cache`, `.pytest_cache`, `.ruff_cache`, `.idea`; symlinks (file or directory) are **not followed** and are skipped.
- `truncated: true` means results were cut by `limit` or the scan cap.

### `read_file(path, offset_chars=0, max_chars=6000, member?)`

- `path`: file path relative to the jail root (or inside the jail).
- `offset_chars`: starting character offset, default 0; `max_chars`: max characters returned this call, default 6000, max 100000. **Character = Python Unicode code point**, not bytes.
- `member`: only for `.zip`; when omitted, returns the zip entry list as text (one `name<TAB>uncompressed size` per line); when provided, reads that member as text. `.docx/.xlsx/.pptx` are parsed specially, not as generic zip.
- Returns:

```json
{
  "path": "docs/readme.md",
  "type": "text",
  "offset_chars": 0,
  "max_chars": 6000,
  "total_chars": 1234,
  "next_offset": 6000,
  "eof": false,
  "content": "..."
}
```

- Continuation: pass `next_offset` as the next `offset_chars`; stop when `eof` is `true`. When `offset_chars >= total_chars`, returns `content: ""`, `next_offset: total_chars`, `eof: true`.
- When `member` is used, an extra `"member": "..."` is returned.
- Text decoding: UTF-8 (BOM stripped) and UTF-16 with BOM; other bytes are replaced with the replacement character (no GBK/Big5 auto-detection).
- **Zip text members use strict UTF-8 detection**: member bytes must contain no `\x00` and decode strictly as UTF-8 (optional BOM); otherwise the member is reported as binary (the error mentions the member name and `UTF-8` or `binary`), never papered over with replacement characters. Empty members are treated as empty text. Plain text files keep the lenient decoding rules.
- Unknown extensions are sniffed: if the first 4096 bytes contain no `\x00` and decode as UTF-8 → treated as plain text; otherwise rejected as binary.
- Size caps: plain text 10 MB, Office files 50 MB (single XML member 20 MB), zip member 5 MB; larger raises an error.
- **PDF is not supported in v0.1**: `read_file` / `outline_file` return a clear error for `.pdf`; `list_files` still labels it `pdf`, and `search_files` skips it. No fake-success interface exists.
- Other binary files / directories / missing files / corrupt Office files raise errors.
- **Corrupt deflate/zip streams**: `zlib.error`, `BadZipFile`, `EOFError`, encrypted/unsupported compression, etc. are converted to `SpanPawError`. `read_file` / `outline_file` return a clear error (CLI prints `Error: ...` with exit code 2 and no traceback; MCP returns `isError: true`); `search_files` does not fail overall — it skips the file and counts it in `skipped_files`. Listing entries only (zip without `member`, or `archive_list`) does not decompress, so corrupt members do not affect listing.

#### "Flat text" shape by format

- **docx**: non-empty paragraphs in document order (including paragraphs inside table cells), joined by newlines; runs are concatenated; `w:tab` → `\t`, `w:br` → newline.
- **xlsx**: workbook order; each sheet first outputs `## Sheet: <name>`, then each non-empty row (non-empty cells in column order joined by `\t`, empty columns are not padded); numeric values use cached values.
- **pptx**: numeric order of `ppt/slides/slideN.xml`; each slide first outputs `## Slide <N>`, then non-empty paragraphs in order.
- **zip (no member)**: one line per entry: `name<TAB>size`.

### `search_files(query, root?, glob?, max_results=20, context_chars=80)`

- `query`: required, non-blank string; **literal**, case-insensitive (compared after lowercasing). No regex, wildcards, fuzzy, or boolean expressions.
- `root` / `glob`: same as `list_files` (search always recurses; no `max_depth`).
- `max_results`: default 20, max 200; `context_chars`: total context characters kept around a match, default 80, range 0–1000.
- Returns:

```json
{
  "query": "预算",
  "root": ".",
  "results": [
    {"path": "report.docx", "locator": "paragraph 2", "snippet": "…说明季度预算安排。"}
  ],
  "count": 1,
  "truncated": false,
  "scanned_files": 12,
  "skipped_files": 3
}
```

- Search units and `locator`:
  - Plain text: one unit per line, `line N` (1-based).
  - docx: each non-empty paragraph, `paragraph N`.
  - xlsx: each non-empty cell, `sheet <sheet name>!<cell ref>` (e.g. `sheet 预算!B1`).
  - pptx: each non-empty paragraph per slide, `slide N, paragraph M`.
- Each matching unit yields one result (first occurrence); `snippet` keeps roughly half of `context_chars` before and after the match, collapses newlines/tabs to spaces, and `strip`s; truncated sides get `…`; `context_chars=0` returns only the match itself (preserving original case).
- Skips the same directories, symlinks, unsupported formats (zip/pdf/binary), and files larger than 5 MB; files that fail to read/parse (e.g. corrupt docx/xlsx/pptx deflate streams, undecodable XML) do not abort the search and are counted in `skipped_files`.
- Limits: at most 500 candidate files scanned (`scanned_files`) and 200 results returned; hitting a limit sets `truncated: true`.
- Does not search zip members, docx headers/footers/comments, pptx notes, or other unextracted content.

### `outline_file(path)`

| File kind | Returned fields |
| --- | --- |
| md / txt / template text | `type` (`markdown` or `text`), `path`, `lines`, `chars`, `headings: [{line, level, text}]`. Markdown recognizes ATX `#` headings and setext (`===`/`---`) headings, skipping fenced code blocks; txt recognizes ATX headings only |
| docx | `type: "docx"`, `paragraphs` (non-empty paragraph count), `tables`, `headings: [{paragraph, level, text, style}]` (`Heading1..9`, `Title`, or style id `1..6`) |
| xlsx | `type: "xlsx"`, `sheet_count`, `sheets: [{name, rows, cols}]` (uses the `<dimension>` bounding box if present, otherwise max non-empty row/col; empty sheet 0/0) |
| pptx | `type: "pptx"`, `slide_count`, `slides: [{index, title}]` (title from `title`/`ctrTitle` placeholder, falling back to the first non-empty paragraph) |
| zip | `type: "zip"`, `count`, `entries: [{name, size}]` |

- PDF / binary / missing file / directory: error.
- `.csv`, `.json`, etc. are treated as plain text with `type: "text"` (only heading lines and line count; no table parsing).

### `archive_list(path)`

- Returns `{"path": "bundle.zip", "count": 3, "entries": [{"name": "notes/a.txt", "size": 120}]}`; preserves zip central directory order; `size` is the uncompressed size.
- Reads the zip directory only; never extracts or writes to disk; errors if not a zip or missing. Office files are zip containers too, so their internal members can be listed.

## Security model (read-only)

- On startup `--root` is normalized with `realpath`; every access resolves the target `realpath` and requires it to stay inside the root (including the same-prefix sibling trap: root `/x/root`, target `/x/root-evil/...` is rejected).
- Rejects: `..` escapes, absolute paths outside root, symlinks pointing outside (file or directory), paths containing NUL.
- Directory traversal (`list_files` / `search_files`) never follows symlinks; an explicitly passed symlink path is resolved by `realpath` and may be read only if it stays inside root.
- Read-only throughout: no writes, deletes, renames, extraction to disk, or temp files; tests snapshot the whole tree's paths/sizes/mtimes before and after operations.
- This is a **path fence, not an OS sandbox**: hard links, mount points, and the host process's own file permissions are still determined by the OS. XML/zip parsing has size caps but does not guarantee resistance to every maliciously constructed file; do not use it to open large untrusted files.

## MCP protocol behavior

- Transport: one JSON-RPC 2.0 message per line (newline-delimited, not `Content-Length` framed).
- Supported: `initialize`, `notifications/initialized` (no response), `tools/list`, `tools/call`, `ping`.
- Notifications (no `id`) are never answered; `initialize` echoes the client's `protocolVersion` (default `2024-11-05`), declares `tools.listChanged=false`, and sets `serverInfo.name = "spanpaw-lite"`.
- JSON parse failure `-32700` (`id: null`); unknown method `-32601`; malformed `tools/call` `params`/`arguments` `-32602`.
- Unknown tool name, missing required arguments, invalid type/range, escape, missing file, unsupported format: all are **tool execution errors** in `result` with `isError: true`.
- Requests are processed serially line by line; no JSON-RPC batch arrays, resources, prompts, sampling, roots, or progress/cancel notifications.

## CLI usage

```bash
# List files (JSON)
python3 spanpaw_lite.py --root ./workspace list --glob "*.md" --max-depth 2 --limit 50
python3 spanpaw_lite.py --root ./workspace list docs

# Paged read (JSON); pass next_offset to --offset-chars to continue
python3 spanpaw_lite.py --root ./workspace read docs/readme.md --offset-chars 0 --max-chars 6000

# Read a zip text member; without --member it prints the entry list text
python3 spanpaw_lite.py --root ./workspace read bundle.zip --member notes/a.txt

# Search (JSON); the optional positional after the query is a subdirectory
python3 spanpaw_lite.py --root ./workspace search "预算" --glob "*.docx" --max-results 10 --context-chars 80
python3 spanpaw_lite.py --root ./workspace search "budget" docs

# Outline / zip entries (JSON)
python3 spanpaw_lite.py --root ./workspace outline report.docx
python3 spanpaw_lite.py --root ./workspace archive bundle.zip

# Start the MCP stdio server
python3 spanpaw_lite.py --root ./workspace serve
```

- `--root` may appear before or after the subcommand (the one after wins); defaults to the current working directory.
- All subcommands print JSON to stdout on success (`read`'s `content` is inside the JSON).
- Argument/validation/escape errors write `Error: ...` to stderr, exit with code 2, and print nothing on stdout; a missing or non-directory `--root` fails the same way at startup.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Current local result: **25 tests, OK** (0 failures). Coverage:

- `list_files`: defaults/types/sizes, skipped noise dirs and symlinks, `max_depth`, `glob` (path and file name), subdirectories, `limit` + `truncated`, argument validation
- `read_file`: paged continuation by characters reconstructs the full text (Chinese/punctuation/per-character), EOF and out-of-range offsets, BOM/empty files/unknown-extension sniffing, minimal docx/xlsx/pptx fixtures built with `zipfile` (parsing and paging), zip listing/member reading, non-UTF-8 member without NUL and NUL-containing member rejected as binary (`b"\xff\xfe\xfd\xfc\xfb"`), valid UTF-8/BOM members readable, PDF/binary/directory/corrupt file errors
- Corrupt deflate regression: fixtures confirm `zlib.error` is triggered; `read_file` / `outline_file` convert to `SpanPawError`; other intact members in the same zip remain readable and listing is unaffected
- `search_files`: case-insensitive search across txt/md/py/json/docx/xlsx/pptx, locators (line/paragraph/`sheet!cell`/slide), snippet and `context_chars`, `root`/`glob`, `max_results` + `truncated`, skipped dirs and escaping links, corrupt deflate docx/xlsx skipped and counted in `skipped_files`
- `outline_file`: md (ATX + setext + fenced code ignored), txt, docx, xlsx, pptx, zip
- `archive_list`: names/sizes/order, non-zip error, Office container members can be listed
- Escape rejection: `..`, external absolute paths, same-prefix sibling dirs, symlink escape, invalid subdirectory root
- Read-only: snapshot comparison of the whole tree before/after operations
- Real subprocess MCP: `initialize → notifications/initialized → tools/list → tools/call(list_files/read_file(paged)/search_files/outline_file/archive_list) → error isError → ping`, including unknown tools, missing args, escape, unknown method, JSON parse error then still usable, empty stderr; default root is cwd; bad root fails to start
- MCP corrupt deflate / non-UTF-8 member regression: `read_file` / `outline_file` return `isError: true` with no traceback; `search_files` does not error overall and still returns normal hits while counting corrupt docx/xlsx in `skipped_files`; server still answers `ping`
- All CLI subcommands, `--root` before/after, default root, error exit code and empty stdout, read-only snapshot
- CLI corrupt deflate regression: `read` / `outline` print `Error:` + exit code 2 with no traceback; `search` exits 0 and skips the corrupt file

## Known limitations and risks

- **PDF is not supported** (v0.1): `.pdf` is labeled `pdf` by `list_files`, but `read_file` / `outline_file` error and `search_files` skips it; no OCR, scanned files, or legacy `.doc/.xls/.ppt` support.
- **Office parsing is a plain-text approximation**:
  - docx: reads only `word/document.xml`, outputs non-empty paragraphs; does not keep styles/images/table structure (table text is merged into paragraphs), does not read headers/footers/footnotes/comments; text-box deduplication is not guaranteed; revision semantics are not handled (only current `w:t` is taken); field codes are not evaluated.
  - xlsx: does not compute formulas (cached `<v>` values only), shows dates/percentages as raw serial values (no number formats), does not handle merged cells, `rows/cols` use the `<dimension>` box and may include blank rows/columns; charts, comments, hidden-sheet semantics are not read.
  - pptx: follows the numeric order of `ppt/slides/slideN.xml` filenames (does not read `sldIdLst` in `presentation.xml`; custom slide show order may differ); does not read notes, master/layout text, or chart data; the title comes from the `title`/`ctrTitle` placeholder or falls back to the first paragraph.
  - Encrypted/password-protected Office files, malformed structures, or corrupt compressed data: `read_file` / `outline_file` error; `search_files` skips them and counts `skipped_files`; files over 50 MB or XML members over 20 MB are handled the same way.
- **Text encoding**: only UTF-8 (with/without BOM) and UTF-16 with BOM; GBK/GB18030/Big5 bytes become `�` (so Chinese search may miss); unknown-extension text detection is heuristic (no NUL + UTF-8 trial), so some binary files may be misclassified either way.
- **Search**: literal and case-insensitive only; no regex/fuzzy/stemming/full-width normalization; split by line/paragraph/cell, so **queries spanning lines or cells do not match**; each xlsx cell is one unit; multiple occurrences in one unit report one result; `snippet` is a character window and may cut words; result order depends on directory traversal (deterministic but not relevance-ranked); zip internals, headers/footers, notes, etc. are not searched; no index, every call scans live.
- **Search limits**: at most 500 candidate files (`scanned_files`), single file 5 MB, results default 20 max 200; `truncated` means more content may exist. Large repositories may not be fully searched; narrow `root`/`glob` or split the search.
- **zip**: `archive_list` has no entry cap (very large archives may produce long output); members are read in memory with a 5 MB cap; text members must be strictly valid UTF-8 (optional BOM, no NUL) and non-UTF-8 / NUL-containing members error as binary; encrypted or corrupt members error too (`search_files` skips corrupt Office files; zip files themselves are not searched); `archive_list` and `read_file` without `member` read the central directory only without decompressing; zip contents are not searched, nested zips are not recursed, and nothing is extracted to disk.
- **Reading**: plain text is loaded into memory at once (10 MB cap), Office is parsed at once (50 MB file cap); larger files error rather than stream; paging offsets count Python characters, not UTF-8 bytes or model tokens.
- **The fence is path-level, not OS-level**: relies on `realpath` + `commonpath`; does not defend against hard links, bind mounts, TOCTOU (file replaced after check), or the host process's own permissions; symlinked directories are skipped during traversal and only resolved when passed explicitly. Do not treat it as a sandbox for isolating malicious files.
- **MCP scope**: tools and `ping` only; newline-delimited framing, single-threaded serial processing, no batch requests, no pagination cursor (only `read_file`'s `offset_chars`), `initialize` echoes the client version without negotiation checks; the `root` of `list_files` / `search_files` must be a directory.
- **Platform support**: verified locally on Python 3.15.2; Python 3.9+ is declared and exercised in CI (3.9, 3.12, 3.13). Other versions/platforms were not tested locally.

## Credits

- Inspiration: [yiguoyi1/SpanPaw](https://github.com/yiguoyi1/SpanPaw) (focused local-file tools for agents + MCP). Independent Python implementation; no Rust source or README text copied.
- License: [MIT](LICENSE)
