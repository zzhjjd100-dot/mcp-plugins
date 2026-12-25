# caldav-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

**What it solves:** let your agent read your calendars and tasks safely — read-only CalDAV / local ICS events and VTODOs with simple RRULE expansion. It never writes or modifies calendar data.

**Quick start:** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/caldav-lite && python3 caldav_lite.py --help`

A **read-only CalDAV / local ICS calendar and task MCP plugin for AI agents** (lite edition): reads configured CalDAV collections (`REPORT calendar-query`) or local `.ics` files and provides calendar listing, event queries (with simple RRULE expansion) and VTODO task queries, plus a CLI. **Python 3 standard library only, zero third-party dependencies; it never writes, creates, modifies, or deletes calendar data.**

> Inspired by the "CalDAV calendars/tasks + MCP" idea of [langmail/caldav-mcp](https://github.com/langmail/caldav-mcp). This is an independent Python implementation; **no TypeScript source code or README text was copied**.

Part of the [mcp-plugins](../README.md) collection. · [中文说明](README.zh-CN.md)

## Features

- Config: JSON file (`--config` / `AGENT_CALDAV_CONFIG`, default `./.caldav/config.json`), with two calendar kinds:
  - **CalDAV**: `{"name", "url", "username", "password" | "password_env"}` (direct calendar collection URL; no discovery);
  - **Local ICS**: `{"name", "ics": "/path/file.ics"}` (relative paths resolve against the config file's directory).
- `list_calendars()`: names, type (`caldav`/`ics`), redacted URL (or ICS path), auth mode; never returns usernames/passwords/tokens.
- `list_events(calendar?, start?, end?, limit?)`: defaults `start=today 00:00 UTC`, `end=start+7 days` (today injectable with `--today` / `AGENT_CALDAV_DATE`). CalDAV uses read-only `REPORT calendar-query` (VEVENT + `time-range`, HTTP Basic, timeout and response size caps); local ICS is parsed directly. Output fields: `uid`, `summary`, `start`, `end`, `all_day`, `location`, `description`, `calendar`.
- Simple RRULE expansion: `FREQ=DAILY/WEEKLY/MONTHLY` + `INTERVAL`, `COUNT`, `UNTIL`, `BYDAY`, `WKST`; other complex rules keep only the DTSTART occurrence.
- `list_tasks(calendar?, due_before?, status?, limit?)`: VTODO (`uid`, `summary`, `due`, `status`, `description`, `calendar`); CalDAV uses VTODO `calendar-query`; **by default only incomplete tasks (`STATUS != COMPLETED`)**; `status="ALL"` lists all.
- Per-source failure isolation: any calendar read failure (network error, 401/404/500, timeout, oversize, bad XML, missing env var, missing ICS) never fails the whole call; errors go into the `errors` list.
- MCP stdio (newline-delimited JSON-RPC 2.0): `initialize`, `notifications/initialized`, `tools/list`, `tools/call`, `ping`; stdout carries JSON-RPC only; tool errors return `isError: true`.
- CLI: `serve` / `calendars` / `events` / `tasks` (`events`/`tasks` support `--ics PATH` to read a local ICS directly, bypassing config; `--today` injects today).
- **Strictly read-only**: only CalDAV `REPORT` requests; no PUT/DELETE/POST/MKCALENDAR; passwords and `Authorization` headers are never printed.

## Files

| File | Description |
| --- | --- |
| `caldav_lite.py` | Entire implementation (config, ICS parsing, RRULE expansion, CalDAV REPORT, MCP server, CLI) |
| `tests/test_caldav.py` | 20 `unittest` cases (local ICS fixtures + local `127.0.0.1` mock CalDAV server, no external network) |
| `config.example.json` | Runnable example config pointing at `example.ics` in the same directory |
| `example.ics` | Example local calendar (RRULE, all-day event, VEVENT and VTODO) |
| `README.md` | English README (this file) |
| `README.zh-CN.md` | Chinese README |
| `LICENSE` | MIT |
| `.gitignore` | Ignores caches and local config/data |
| `pyproject.toml` | Python packaging metadata (console script `caldav-lite`) |
| `Dockerfile` | Minimal stdio container image with the MCP registry OCI ownership label |
| `server.json` | MCP Registry manifest (published as `io.github.zzhjjd100-dot/caldav-lite` via the GHCR OCI image) |

## Requirements

- Python 3.9+ (stdlib only: `urllib`, `xml.etree.ElementTree`, `zoneinfo`, `json`, `base64`, etc.).
- Local development environment: Python 3.15.2. CI tests Python 3.9, 3.12, and 3.13.
- TZID resolution depends on system IANA timezone data (`zoneinfo`); unknown TZIDs fall back to floating/UTC handling (see limitations).

## Install

No `pip install` required:

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/caldav-lite
python3 caldav_lite.py --help
```

(Optional) `chmod +x caldav_lite.py`. Optional isolated install: `python3 -m pip install . && caldav-lite --help`.

Published on the official MCP Registry as `io.github.zzhjjd100-dot/caldav-lite` (OCI image `ghcr.io/zzhjjd100-dot/caldav-lite:0.1.0`).

## Configuration

Config path resolution: `--config PATH` → `AGENT_CALDAV_CONFIG` → `./.caldav/config.json`. **The config file must exist and be valid**, otherwise startup fails (CLI exit code 2; MCP startup failure writes stderr). `--today` and `--timeout` are global options (`--today` may also appear after the subcommand).

```json
{
  "calendars": [
    {
      "name": "Work",
      "url": "https://cal.example.com/dav/calendars/me/work/",
      "username": "alice",
      "password_env": "WORK_CALDAV_PASSWORD"
    },
    {
      "name": "Local timetable",
      "ics": "timetable.ics"
    }
  ]
}
```

- The top level may also be an array; an empty array is allowed. Each entry needs a unique non-empty `name` and **exactly one of `url` or `ics`**.
- `url`: http/https with host, no whitespace; must be the **calendar collection URL** (usually ending in `/`); no principal/home-set auto-discovery.
- `username` optional; if set, exactly one of `password` (non-empty string, plaintext, not recommended) or `password_env` (non-empty env var name) must be provided. Using both, empty password, or password without username is a config error.
- `password_env`: recommended. An unset/empty environment variable does not block startup; that calendar fails as a per-source error (`password_env XXX is not set`).
- `ics`: local ICS path, resolved relative to the config file directory; `~` expands. Missing/read failure is a per-source error (`list_calendars` still lists it).
- Config file limit 1 MB, UTF-8. `list_calendars` URL redaction: embedded userinfo replaced with `***@` only when present in the URL; query parameter values replaced with `***`; fragment dropped; host/port/path kept. No username/password/token is output.
- Runnable example in the repo (local ICS only, no credentials, no network):

```bash
python3 caldav_lite.py --config ./config.example.json calendars
python3 caldav_lite.py --config ./config.example.json --today 2026-12-24 events
python3 caldav_lite.py --config ./config.example.json --today 2026-12-24 tasks
```

## MCP configuration

```json
{
  "mcpServers": {
    "caldav": {
      "command": "python3",
      "args": [
        "/path/to/caldav-lite/caldav_lite.py",
        "--config", "/path/to/caldav-lite/config.example.json",
        "serve"
      ]
    }
  }
}
```

- The example config works as-is (local `example.ics`, no credentials, no network). To fix "today", add `"--today", "2026-12-24"` before `"serve"` or set `AGENT_CALDAV_DATE`.
- For real CalDAV, copy your config to `./.caldav/config.json` (or point `--config` elsewhere), put the password in `env` (e.g. `WORK_CALDAV_PASSWORD`), and reference it with `password_env`. Never commit real credentials.
- Local stdio; no listening port or authentication; only reads local ICS and CalDAV URLs from the config.

## Tools

`tools/call` returns `content: [{"type": "text", "text": "<JSON>"}]` (indented, Chinese not escaped). Tool execution errors return `isError: true` with text starting with `Error:`. Single-source fetch/parse failures are **not** tool errors; they appear in `errors`.

### `list_calendars()`

No args. Returns `{"calendars": [{"name", "type": "caldav"|"ics", "url", "ics", "auth": "basic"|"none"|null}], "count": n}`. Makes no network requests.

### `list_events(calendar?, start?, end?, limit?)`

- `calendar`: omitted = all; otherwise exact name match (with case-insensitive fallback); unknown errors.
- `start`: inclusive range start, `YYYY-MM-DD` (00:00:00 UTC) or ISO-8601 (timezone converted to UTC; naive = UTC). Default: today 00:00:00 UTC.
- `end`: exclusive range end (half-open `[start, end)`). Default: `start + 7 days`. `end <= start` errors.
- `limit`: default 100, range 1–500.
- Returns `{"events": [{uid, summary, start, end, all_day, location, description, calendar}], "count", "total", "truncated", "start", "end", "today", "errors"}`.
- Overlap: `event.start < end` and `event.end > start`; zero-duration events included when `start <= t < end`. Sorted by start asc → calendar → uid → summary. `total` is pre-truncation count.
- All-day events use `YYYY-MM-DD` start/end (exclusive next day; missing DTEND = start + 1 day), `all_day: true`. Timed events use UTC `YYYY-MM-DDTHH:MM:SSZ`.
- `description` is a single-line ICS-unescaped summary truncated to 300 chars; `summary` ≤300 and `location` ≤200, truncated with `…`.

### `list_tasks(calendar?, due_before?, status?, limit?)`

- `calendar`: same as events.
- Default excludes `STATUS == COMPLETED`; missing STATUS is normalized to `NEEDS-ACTION`. `status="ALL"` or `"*"` = all; any other non-empty string = exact case-insensitive filter.
- `due_before`: keep only `due < due_before` (strict; date-only = 00:00 UTC; **tasks without DUE are excluded**). Omitted includes tasks without due.
- `limit`: default 100, range 1–500.
- Returns `{"tasks": [{uid, summary, due, status, description, calendar}], "count", "total", "truncated", "due_before", "status_filter", "today", "errors"}`, sorted by due asc (no due last) → calendar → uid → summary.
- DATE-only `DUE` outputs `YYYY-MM-DD`; timed outputs UTC `Z`. VTODO `RRULE` is not expanded; `DTSTART`, `PERCENT-COMPLETE`, `PRIORITY`, `CATEGORIES` are ignored.

## Time and precision

- All input/output times are **UTC** (`Z`; date-only values use `YYYY-MM-DD`). No output timezone selection.
- ICS time handling: `Z` = UTC; `TZID` = IANA zone via `zoneinfo` with a small Windows-name map; **unknown TZID falls back to floating/UTC**; floating times (no Z/TZID) are interpreted as UTC.
- `--today YYYY-MM-DD` / `AGENT_CALDAV_DATE` only affects the default `list_events` window and the `today` field.

## RRULE support

Expansion is local for both CalDAV-returned and local ICS events; only occurrences overlapping `[start, end)` are output.

| Rule | Support |
| --- | --- |
| `FREQ=DAILY` | Yes; `INTERVAL`, `COUNT`, `UNTIL`, `BYDAY` |
| `FREQ=WEEKLY` | Yes; `INTERVAL`, `COUNT`, `UNTIL`, `BYDAY` (multi-day, ordered by `WKST`, default `MO`) |
| `FREQ=MONTHLY` | Yes; `INTERVAL`, `COUNT`, `UNTIL`, `BYDAY` (e.g. `2MO`, `-1FR`; no ordinal = all matching weekdays; no BYDAY uses DTSTART day-of-month, skipping months without that day) |
| `INTERVAL` / `COUNT` / `UNTIL` / `WKST` | Yes (`COUNT` includes DTSTART; `UNTIL` inclusive) |
| `FREQ=YEARLY/HOURLY/MINUTELY/SECONDLY` | Not expanded: only the DTSTART occurrence |
| Other `BY*` or invalid params | Not expanded: only the DTSTART occurrence |
| `EXDATE` / `RDATE` / `RECURRENCE-ID` overrides | Not supported (`RECURRENCE-ID` components skipped; EXDATE/RDATE ignored) |
| VTODO `RRULE` | Not expanded |

- Expansion is capped at 20000 iterations (infinite old rules may be incomplete).
- Occurrence duration follows the master event: all-day by day count; timed = (DTEND converted to UTC − DTSTART converted to UTC), or DURATION, or zero. Each occurrence end = occurrence UTC start + duration.

## CalDAV request behavior

- Sends `REPORT` to the configured collection URL with `Depth: 1`, `Content-Type: application/xml; charset=utf-8`, `User-Agent: CalDAVLite/0.1.0 ...`, `Accept: application/xml, text/xml`; adds `Authorization: Basic ...` when username is configured.
- Event query: `calendar-query` with `comp-filter VCALENDAR > VEVENT` + `time-range start="...Z" end="...Z"`.
- Task query: `calendar-query` with `comp-filter VCALENDAR > VTODO` (no time-range; state/due filtered locally).
- Only `REPORT`; no write methods, no PROPFIND/discovery. Accepts HTTP 200/207; parses 207 Multi-Status, skipping non-200 propstats; parses `calendar-data` ICS locally; each resource parsed separately (`RECURRENCE-ID` skipped).
- Timeout default 15s (`--timeout` / `AGENT_CALDAV_TIMEOUT`, 0–120 excluding 0); response size cap 5 MB; local ICS file cap 10 MB. HTTP/timeout/bad XML/root errors become per-calendar `errors`.
- Passwords and `Authorization` are never printed.

## MCP protocol behavior

- Newline-delimited JSON-RPC 2.0; supports `initialize`, `notifications/initialized`, `tools/list`, `tools/call`, `ping`.
- `initialize` echoes `protocolVersion` (default `2024-11-05`), `serverInfo.name = "caldav-lite"`, `tools.listChanged=false`.
- Parse errors `-32700`, unknown methods `-32601`, malformed `tools/call` params `-32602`. Unknown tool/missing args/invalid values/unknown calendar/config/date errors are tool errors `isError: true`. Single-source failures stay in `errors`.
- Single-threaded; no batch, resources, prompts, sampling, progress/cancel.

## CLI usage

```bash
# List configured calendars (JSON; the bundled example runs as-is)
python3 caldav_lite.py --config ./config.example.json calendars

# Events (JSON); --today fixes the default window
python3 caldav_lite.py --config ./config.example.json --today 2026-12-24 events
python3 caldav_lite.py --config ./config.example.json events --start 2026-12-24 --end 2026-12-31 --limit 50

# Tasks (JSON); default excludes COMPLETED, --all or --status ALL lists everything
python3 caldav_lite.py --config ./config.example.json tasks
python3 caldav_lite.py --config ./config.example.json tasks --all

# Read a local ICS directly (bypasses config; calendar name = ICS basename)
python3 caldav_lite.py events --ics ./example.ics --today 2026-12-24 --limit 20
python3 caldav_lite.py tasks --ics ./example.ics --all

# Start the MCP stdio server
python3 caldav_lite.py --config ./config.example.json serve
```

- Subcommands: `serve` / `calendars` / `events` / `tasks`. Except `serve`, output is indented JSON; per-source errors stay in `errors` and exit code is 0 (including a missing `--ics` file). Argument/config errors: stderr `Error: ...`, exit code 2, empty stdout.
- `--config` / `--today` may appear before or after the subcommand (after wins); `--timeout` is global.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Current local result: **20 tests, OK** (0 failures; also passes under `-W error::ResourceWarning`). All tests use local ICS fixtures and a `127.0.0.1` ephemeral-port mock CalDAV server; no external network. Coverage includes ICS parsing/folding/escaping/timezones/all-day/overlap boundaries, RRULE matrix, mixed timezone durations and DST, config validation and URL redaction, local mock CalDAV `REPORT`/Basic/207/401/404/500/bad XML/timeout/size caps, MCP subprocess flow, and all CLI paths.

## Known limitations and risks

- **Read-only**: no create/update/delete, no invitations, no write methods, no local cache/database.
- **Protocol scope**: direct calendar collection URL + HTTP Basic only; no CalDAV discovery/PROPFIND, OAuth/Bearer, Digest/NTLM, client certs, custom CA or explicit proxy config; no sync-collection/ETag incremental sync; every query re-sends REPORT; remote ICS subscription URLs are not supported as local ICS.
- **CalDAV queries**: events use server `time-range` + local re-filter; tasks fetch all VTODOs (no time-range) then filter locally (may exceed the 5 MB cap on large collections); serial requests; no retries; no cross-calendar dedup.
- **ICS subset**: ignores VALARM, ATTENDEE/ORGANIZER, attachments, CATEGORIES, GEO, URL, CLASS, TRANSP and most other properties; no group-prefixed property names; `RECURRENCE-ID` overrides skipped; EXDATE/RDATE ignored; VEVENT without DTSTART skipped; timed event without DTEND/DURATION is zero duration; invalid VTODO DUE treated as no due; VTODO filters/order by DUE only; VTIMEZONE definitions are not used (TZID via zoneinfo/internal map, unknown falls back to UTC).
- **Timezone precision**: floating times and unknown TZIDs are treated as UTC; Windows TZID map covers only common names; output is UTC only; all-day boundaries use UTC 00:00.
- **RRULE scope**: only DAILY/WEEKLY/MONTHLY + INTERVAL/COUNT/UNTIL/BYDAY/WKST; other FREQ or any extra BY* keep only DTSTART; no EXDATE/RDATE/RECURRENCE-ID; 20000-step cap; COUNT/UNTIL approximate common implementations.
- **Config/credentials**: plaintext `password` allowed but not recommended (use `password_env`); missing env var is a per-source error, not startup failure; malformed config fails startup; HTTP Basic over plain HTTP is unencrypted — use https or trusted local network; `.gitignore` ignores `.caldav/`; URL redaction keeps host/path/parameter names (path may contain account/calendar IDs).
- **MCP scope**: only tools + ping; newline framing; no batch; results returned in one response with `limit`/`truncated`, no cursor pagination.
- **Tests/examples**: `config.example.json` contains only a local sample calendar; example dates are around 2026-12-24 (use `--today 2026-12-24` or explicit ranges); mock server tests do not cover every real CalDAV server's REPORT quirks.
- **Platform support**: verified locally on Python 3.15.2; Python 3.9+ declared and exercised in CI (3.9, 3.12, 3.13). Other versions/platforms not tested locally.

## Credits

- Inspiration: [langmail/caldav-mcp](https://github.com/langmail/caldav-mcp) (CalDAV calendars/tasks + MCP). Independent Python implementation; no TypeScript source or README text copied.
- License: [MIT](LICENSE)
