# garmin-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

**What it solves:** let your agent answer questions about your Garmin health data offline — local sleep, HRV, resting HR, steps, Body Battery and activity CSV/JSON files. No account, API or network.

**Quick start:** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/garmin-lite && python3 garmin_lite.py --help`

A **read-only local health-data MCP plugin for AI agents** (lite edition): reads your own Garmin sleep / HRV / resting HR / steps / Body Battery / activity CSV or JSON files from a local directory and provides per-day queries, range summaries and data-quality stats, plus a CLI. **Python 3 standard library only, zero third-party dependencies; no network, no API keys, no account credentials, no direct Garmin connection.**

> Inspired by the "give AI agents your Garmin sleep/HRV/resting-HR/activity data" idea of [Mason-Levyy/garmin-personal-mcp](https://github.com/Mason-Levyy/garmin-personal-mcp). This is an independent Python implementation; **no source code or README text was copied**; the scope also differs: it only reads local data files and does not connect to the Garmin API.

Part of the [mcp-plugins](../README.md) collection. · [中文说明](README.zh-CN.md)

## Scope and privacy

- **Local files only**: reads CSV/JSON under `--data-dir`; makes no network requests, reads no API key/token env vars, stores/uploads nothing, writes nothing.
- **No Garmin connection**: does not call Garmin Connect / Health APIs and does not parse raw Garmin exports (no FIT files, export bundles, Apple Health XML, etc.); only the flat CSV/JSON shapes documented below.
- **No medical advice/diagnosis**: outputs are summaries of local file values; missing data is reported honestly as `null` / `n: 0`; no inference or fill-in, no health judgment. Do not use for medical diagnosis.

## Features

- Reads `daily*.csv` / `daily*.json` and `activities*.csv` / `activities*.json` (multiple files merged by date).
- Daily metrics: `date`, `sleep_minutes`, `sleep_score`, `hrv_ms`, `resting_hr`, `steps`, `body_battery_max`, `body_battery_min`, `stress_avg`, `resp_rate`, `spo2`, `weight_kg`; missing/empty values become `null`.
- Activities: `start_time` or `date`, `type`, `name`, `duration_min`, `distance_km`, `avg_hr`, `max_hr`, `calories`; multiple activities per day allowed.
- JSON accepts a bare array or `{"daily": [...], "activities": [...]}`; CSV/JSON keys tolerate case, spaces, hyphens and camelCase.
- Bad rows / rows missing a date are skipped and recorded as warnings; invalid numbers become `null` with a warning; bad files are skipped with a warning, never crash.
- MCP tools (5): `list_days`, `get_day`, `list_activities`, `summarize`, `stats`.
- Default date range: **last 7 days including today** (`[today-6, today+1)`); today injectable with `--today` / `AGENT_GARMIN_DATE`.
- MCP stdio (newline-delimited JSON-RPC 2.0): `initialize`, `notifications/initialized`, `tools/list`, `tools/call`, `ping`; stdout carries JSON-RPC only; tool errors return `isError: true`.
- CLI: `serve` / `days` / `day <date>` / `activities` / `summarize` / `stats`.

## Files

| File | Description |
| --- | --- |
| `garmin_lite.py` | Entire implementation (file discovery, CSV/JSON parsing, normalization, merging, queries, MCP server, CLI) |
| `tests/test_garmin.py` | 16 `unittest` cases (temporary data-dir CSV/JSON fixtures, MCP subprocess and CLI end-to-end, offline) |
| `example-data/` | Runnable example data (`daily.csv` 7 days + `activities.csv` 4 activities around 2026-12-24) |
| `README.md` | English README (this file) |
| `README.zh-CN.md` | Chinese README |
| `LICENSE` | MIT |
| `.gitignore` | Ignores caches and local data dirs |
| `pyproject.toml` | Python packaging metadata (console script `garmin-lite`) |
| `Dockerfile` | Minimal stdio container image with the MCP registry OCI ownership label |
| `server.json` | MCP Registry manifest (published as `io.github.zzhjjd100-dot/garmin-lite` via the GHCR OCI image) |

## Requirements

- Python 3.9+ (stdlib only: `csv`, `json`, `datetime`, `argparse`, etc.).
- Local development environment: Python 3.15.2. CI tests Python 3.9, 3.12, and 3.13.

## Install

No `pip install` required:

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/garmin-lite
python3 garmin_lite.py --help
```

(Optional) `chmod +x garmin_lite.py`. Optional isolated install: `python3 -m pip install . && garmin-lite --help`.

Published on the official MCP Registry as `io.github.zzhjjd100-dot/garmin-lite` (OCI image `ghcr.io/zzhjjd100-dot/garmin-lite:0.1.0`).

## Data directory and date injection

| Setting | Resolution order |
| --- | --- |
| Data directory | `--data-dir DIR` → env `AGENT_GARMIN_DIR` → `./.garmin/health-data` (relative to cwd, made absolute) |
| Report date (today) | `--today YYYY-MM-DD` → env `AGENT_GARMIN_DATE` → host `date.today()` |

- `--data-dir` / `--today` may appear before or after the subcommand (after wins).
- The data directory **must exist**, otherwise startup fails (CLI exit code 2; MCP startup failure writes stderr). An existing directory with no `daily*`/`activities*` files is not an error; `stats()` reports a warning (empty data).
- `--today` accepts only `YYYY-MM-DD`; invalid dates fail at startup. It only affects the default range and the `today` field; explicit `start`/`end` and data dates are unaffected.
- No credentials/config files are required in the data directory; the plugin reads no other environment variables.

## File and field formats

### File discovery

- Only scans **top-level** files in the data directory (no subdirectories); names (case-insensitive) starting with `daily` or `activities` and ending in `.csv`/`.json` are read; other files ignored.
- Both kinds are read in **filename order** (e.g. `daily.csv`, `daily2.json`, `activities.csv`, `activities2.json`).
- Files must be UTF-8 (BOM allowed); otherwise skipped with a warning. Single file cap 10 MB; larger files skipped with a warning.
- Files are re-scanned and re-read on every tool call / CLI command (no cache), so edits are visible without restarting the MCP server.

### `daily*.csv` / `daily*.json`

| Field | Type | Notes |
| --- | --- | --- |
| `date` | string, required | `YYYY-MM-DD`; missing/invalid → row skipped + warning |
| `sleep_minutes`, `sleep_score`, `hrv_ms`, `resting_hr`, `steps`, `body_battery_max`, `body_battery_min`, `stress_avg`, `resp_rate`, `spo2`, `weight_kg` | number | Output as-is; no unit conversion or range/medical validation |

- Empty values (empty string, whitespace, JSON `null`, missing column) → `null`, no warning.
- Non-number / `NaN` / `Infinity` / boolean → `null` + warning; other fields of the row kept.
- Integer-valued numbers (including `"460"`, `460.0`) output as integers, otherwise decimals. Unknown columns/keys ignored.

### `activities*.csv` / `activities*.json`

Fields: `start_time` or `date` (at least one), `type`, `name`, `duration_min`, `distance_km`, `avg_hr`, `max_hr`, `calories`.

- `start_time` accepts `YYYY-MM-DD`, `YYYY-MM-DDTHH:MM[:SS]`, `YYYY-MM-DD HH:MM[:SS]`, or ISO-8601 with `Z` or `±HH:MM`. Output `start_time` is normalized (original offset kept; UTC as `Z`; naive without offset; microseconds dropped); date-only stays a date string.
- Activity `date` = `date` field if valid; otherwise the **literal date part of `start_time`** (no timezone conversion; `2026-12-24T07:30:00+08:00` → `2026-12-24`). Range/type filters use this `date`.
- If only `date` is given, `start_time` is `null`; if only `start_time`, `date` is derived. Invalid `date` with valid `start_time` uses the start_time date (+warning); valid `date` with invalid `start_time` keeps the row with `start_time: null` (+warning); neither usable → skip + warning.
- Multiple activities on the same day are all kept (no merge/dedup); sorted by `start_time` desc with `null` last; ties keep read order.

### JSON structure and normalization

- Bare array → classified by filename prefix (`daily*` / `activities*`); array items must be objects (else skipped + warning).
- Object → may contain `daily` and/or `activities` arrays (keys tolerate case/spaces/camelCase); **both keys are read**; other keys only or no known key → file skipped + warning; a non-array value for a key → that key skipped + warning.
- Top-level non-array/object → file skipped + warning.
- CSV headers and JSON keys normalize the same way: camelCase → snake_case → lowercase → non-alphanumeric to `_` with leading/trailing `_` trimmed. Examples: `Date`→`date`, ` Sleep Minutes ` / `sleepMinutes`→`sleep_minutes`, `HRV MS` / `HRV (ms)`→`hrv_ms`, `startTime`→`start_time`, `bodyBatteryMax`→`body_battery_max`, `avgHR`→`avg_hr`, `spO2`→`spo2`.

### Multi-file merge

- Daily metrics merge by `date`: the date is created where first seen; later **non-empty** fields overwrite existing values, **empty/missing fields do not overwrite** (e.g. `daily.csv steps=9000`, later `daily2.json steps=null` keeps 9000; later `steps=9500` overwrites).
- Activities append in read order; no merge/dedup. Duplicate dates inside one file also merge by the same non-empty-overwrite rule.

### Bad rows / files and warnings

- Rows missing/invalid dates or activities without a determinable date are skipped with a warning (filename + CSV physical row number / JSON array index starting at 1).
- File-level problems (empty file/CSV/JSON, invalid JSON, missing required columns, header mismatch, non-UTF-8, oversized) skip that file with a warning; other files unaffected.
- `warnings` is returned in **all** tool/command results (including `stats()`), max 200 entries; beyond that a final `… additional warnings truncated (max 200)` is appended.
- CSV parsed with the standard `csv` module (quotes and embedded commas supported); fully blank lines ignored; extra columns ignored; missing columns treated as empty.

## Date ranges and boundaries

- Range params `start`/`end` are calendar dates `YYYY-MM-DD`; ISO-8601 datetimes are converted to UTC dates. Using `YYYY-MM-DD` is recommended.
- Half-open `[start, end)`: `start <= date < end`.
- Default (neither given): **last 7 days including today** → `[today-6, today+1)`. Example `--today 2026-12-24`: `start=2026-12-18`, `end=2026-12-25`.
- Only `start`: `[start, start+7)`; only `end`: `[end-7, end)`; both: `[start, end)`. `end <= start` errors.
- `--today` / `AGENT_GARMIN_DATE` only affects the default range and the output `today`; not explicit ranges, `get_day(date)`, or the data itself.

## Tools

`tools/call` returns `content: [{"type": "text", "text": "<JSON>"}]` (indented, Chinese not escaped). Tool errors return `isError: true` with text starting with `Error:`. Every result includes `warnings`.

### `list_days(start?, end?, limit?)`

Lists daily summaries, **newest first**. Default range as above; `limit` default 100, range 1–1000. Returns `{"days": [...], "count", "total", "truncated", "start", "end", "today", "warnings"}`. Each day object always has the 12 fields (missing → `null`). Only dates with a daily record appear; `total` is pre-truncation count.

### `get_day(date)`

Returns `{"date", "daily", "activities", "warnings"}`. `date` required (`YYYY-MM-DD`, also tolerates ISO datetime → UTC date; invalid errors). `daily` is `null` if no record for that day (not an error); `activities` is `[]` if none. Activities sorted by `start_time` desc (`null` last), ties keep read order.

### `list_activities(start?, end?, type?, limit?)`

Lists activities, **newest first** (date desc, then `start_time` desc, `null` last; ties keep read order, stable). `type` optional case-insensitive exact match (`running` matches `Running`, not `trail_running`); empty/`null` no filter. `limit` default 100, range 1–1000. Returns `{"activities": [{date, start_time, type, name, duration_min, distance_km, avg_hr, max_hr, calories}], "count", "total", "truncated", "start", "end", "type", "today", "warnings"}`.

### `summarize(start?, end?)`

Aggregates daily metrics and activities in the range. Returns `{"start", "end", "today", "days": {"records", "sleep_minutes": {avg, median, n}, "hrv_ms": {...}, "resting_hr": {...}, "steps": {...}}, "activities": {"count", "by_type", "duration_min": {total, avg, n}, "distance_km": {...}, "calories": {...}}, "warnings"}`.

- `n` is the non-empty sample count; `avg`/`median` use ROUND_HALF_UP and 1 decimal (e.g. 10,10,10,11 → 10.3); no samples → `{"avg": null, "median": null, "n": 0}`.
- `by_type` counts lowercased types (missing → `"unknown"`); activity totals/averages count only non-null samples; `distance_km` uses 2 decimals, `duration_min`/`calories` 1 decimal; no samples → `total: 0.0`, `avg: null`, `n: 0`.
- Empty range returns normal zeros/nulls, no error.

### `stats()`

Returns `{"data_dir", "today", "daily": {"count", "start", "end", "files"}, "activities": {...}, "warnings"}`; counts are merged daily dates / activities; `start`/`end` are earliest/latest data dates (`null` when empty); `files` lists contributing filenames. Empty directory yields a `no daily*/activities* CSV/JSON data files found in ...` warning.

## MCP configuration

```json
{
  "mcpServers": {
    "garmin": {
      "command": "python3",
      "args": [
        "/path/to/garmin-lite/garmin_lite.py",
        "--data-dir", "/path/to/garmin-lite/example-data",
        "--today", "2026-12-24",
        "serve"
      ]
    }
  }
}
```

- The example works as-is (`example-data/` has 7 daily rows + 4 activities around 2026-12-24). `--today 2026-12-24` aligns the default 7-day window with the sample data.
- For real use, point `--data-dir` at your own health-data directory (or set `AGENT_GARMIN_DIR`), and drop `--today` (or keep a fixed date).
- Local stdio; no listening port, network or authentication; reads only local files.

## MCP protocol behavior

- Newline-delimited JSON-RPC 2.0; supports `initialize`, `notifications/initialized`, `tools/list`, `tools/call`, `ping`.
- `initialize` echoes `protocolVersion` (default `2024-11-05`), `serverInfo.name = "garmin-lite"`, `tools.listChanged=false`.
- Parse errors `-32700`, unknown methods `-32601`, malformed `tools/call` params `-32602`. Unknown tool/missing args/invalid types/ranges/invalid dates/`end <= start` are tool errors `isError: true` (startup errors → exit code 2 / stderr `Error: ...`). File/bad-row issues appear only in `warnings`.
- Single-threaded; no batch, resources, prompts, sampling, progress/cancel.

## CLI usage

```bash
# All examples use the bundled example-data and run as-is
python3 garmin_lite.py --data-dir ./example-data --today 2026-12-24 days
python3 garmin_lite.py --data-dir ./example-data days --start 2026-12-22 --end 2026-12-25 --limit 10
python3 garmin_lite.py --data-dir ./example-data day 2026-12-24
python3 garmin_lite.py --data-dir ./example-data --today 2026-12-24 activities
python3 garmin_lite.py --data-dir ./example-data activities --start 2026-12-22 --end 2026-12-25 --type RUNNING
python3 garmin_lite.py --data-dir ./example-data --today 2026-12-24 summarize
python3 garmin_lite.py --data-dir ./example-data --today 2026-12-24 stats

# Environment variables
AGENT_GARMIN_DIR=./example-data AGENT_GARMIN_DATE=2026-12-24 python3 garmin_lite.py days

# Start the MCP stdio server
python3 garmin_lite.py --data-dir ./example-data --today 2026-12-24 serve
```

- Subcommands: `serve` / `days` / `day <date>` / `activities` / `summarize` / `stats`. Except `serve`, success prints indented JSON; warnings stay in `warnings` and exit code is 0.
- `--data-dir` / `--today` may appear before or after the subcommand (after wins). Argument/validation/config errors: stderr `Error: ...`, exit code 2, empty stdout.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Current local result: **16 tests, OK** (0 failures; also passes under `-W error::ResourceWarning`). All tests use temporary data dirs and local processes; no external network. Coverage includes default/explicit ranges and limits, multi-file date merge rules, `get_day`, case-insensitive activity type filter and sorting, summary statistics and ROUND_HALF_UP boundaries, `stats`, bad JSON/CSV/UTF-8/NaN/camelCase/spO2 handling, warning cap truncation, date helpers, the full MCP subprocess flow, and all CLI paths.

## Known limitations and risks

- **Local files only**: no Garmin API, no auto-sync, no raw Garmin export formats (FIT, Connect bundles, GPX), no Apple Health XML, no URLs/cloud storage; you must export/organize data into the documented CSV/JSON fields. No network code and no API key/credential reading.
- **Fields and units**: only the listed fields are recognized; unknown columns/keys are silently ignored; no unit conversion (`sleep_minutes` minutes, `weight_kg` kg, `distance_km` km, `duration_min` minutes, `hrv_ms` ms, etc. — values are aggregated as written); no range/outlier validation or cleaning beyond `NaN`/`Infinity`/non-number → `null`; no duplicate-activity dedup; no cross-day/timezone merging.
- **Dates/timezones**: daily metrics are archived by `YYYY-MM-DD` only (no intraday multi-row data); activity `date` uses the literal date part of `start_time` (no timezone conversion; may differ from local date when traveling); ranges and `--today` are calendar dates and half-open; default "today" is the host system date (server timezone) — pass `--today` or explicit ranges across timezones.
- **File discovery**: top-level only, names must start with `daily`/`activities` and end in `.csv`/`.json`; other names (e.g. `health.csv`, `sleep.json`) are not read; UTF-8 (with BOM) only; files >10 MB skipped; CSV does not support other delimiters or non-UTF-8 encodings (e.g. GBK exports are skipped with a warning).
- **Merging**: daily metrics merge non-empty fields in filename order (later files win); filename order determines priority; duplicate dates within one file merge the same way; activities append without dedup; file order and merge policy are not configurable.
- **Bad data**: only reported via `warnings` (max 200 + truncation notice), never blocks other data; error locations are CSV physical row numbers or JSON 1-based array indices; warnings beyond the cap are dropped (only the truncation marker remains); data authenticity/source is not validated.
- **Performance/scale**: re-reads and parses all matching files on every call (no cache/index); large datasets slow every call; MCP single-threaded; results only have `limit`/`truncated`, no cursor pagination; `summarize` aggregates in memory.
- **Medical/privacy**: outputs are statistics of local file values, **not medical advice, diagnosis, or health assessment**; missing values appear as `null`/`n: 0` without inference; data stays local (stdio process) but protect the data directory and machine access; `.gitignore` ignores `.garmin/`; `example-data/` is fictional, no real health data.
- **MCP scope**: only tools + ping; newline framing, no batch requests, `initialize` echoes client version; no resources/prompts; a missing `--data-dir` fails at startup (never silently empty).
- **Platform support**: verified locally on Python 3.15.2; Python 3.9+ declared and exercised in CI (3.9, 3.12, 3.13). Other versions/platforms not tested locally.

## Credits

- Inspiration: [Mason-Levyy/garmin-personal-mcp](https://github.com/Mason-Levyy/garmin-personal-mcp) (giving AI agents Garmin sleep/HRV/resting-HR/activity data). Independent Python implementation; no source code or README text copied; local-files-only scope.
- License: [MIT](LICENSE)
