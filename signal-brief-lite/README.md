# signal-brief-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

A **personal news-brief MCP plugin for AI agents** (lite edition): fetch local RSS 2.0 / Atom feeds → deduplicate into SQLite → build a Markdown brief. **Python 3 standard library only, zero third-party dependencies; calls no LLM API, does not fetch full article text, and has no Web UI.**

> Inspired by the "RSS aggregation + dedup + brief + MCP" idea of [ChengTang1205/signal-brief](https://github.com/ChengTang1205/signal-brief). This is an independent Python implementation; **no source code or README text was copied**.

Part of the [mcp-plugins](../README.md) collection. · [中文说明](README.zh-CN.md)

## Features

- Feeds: `feeds.json` (a list or `{"feeds": [...]}`) or OPML; feeds can also be added to SQLite via `add_feed`. Configuration is synced into the database on startup and on every `refresh`.
- Fetching: `urllib` + timeout (default 15s) + custom User-Agent + response size cap (2 MB, before and after decompression); gzip/deflate supported. **A single feed failure does not affect other feeds**; errors go to `feeds.last_error` and `fetch_log`.
- Parsing: RSS 2.0, Atom (plus RSS 1.0/RDF item structure); HTML summaries are cleaned and truncated to 600 characters.
- Dedup: normalized links, normalized-title SHA-256 (same UTC day), and Jaccard near-duplicate matching on ASCII/CJK bigram tokens (threshold 0.70, same day, both sides ≥3 tokens); cross-source duplicates on the same day are merged and multi-source is recorded.
- Storage: SQLite tables `feeds` / `items` / `fetch_log`; item fields include `guid`, `link`, `title`, `source`, `published_at`, `summary`, `category`, `fetched_at`, `dedup_key`, etc.
- MCP tools (7): `add_feed`, `list_feeds`, `refresh`, `list_items`, `search_items`, `build_brief`, `stats`.
- Brief: `build_brief` outputs Markdown (title / source / time / link / deduplicated summary), grouped by category. **It only uses the feed's own description as the summary and calls no LLM** — AI summarization/rewriting is left to the host agent.
- CLI: `serve` / `add-feed` / `list-feeds` / `refresh` / `list` / `search` / `brief` / `stats`.
- MCP stdio (newline-delimited JSON-RPC 2.0): `initialize`, `notifications/initialized`, `tools/list`, `tools/call`, `ping`; stdout carries JSON-RPC only; tool errors return `isError: true`.

## Files

| File | Description |
| --- | --- |
| `signal_brief_lite.py` | Entire implementation (parsing, dedup, SQLite, brief, MCP server, CLI) |
| `tests/test_signal_brief.py` | 22 `unittest` cases (local `ThreadingHTTPServer` fixtures, no external network) |
| `README.md` | English README (this file) |
| `README.zh-CN.md` | Chinese README |
| `LICENSE` | MIT |
| `.gitignore` | Ignores caches and local data |
| `pyproject.toml` | Python packaging metadata (console script `signal-brief-lite`) |
| `Dockerfile` | Minimal stdio container image with the MCP registry OCI ownership label |
| `server.json` | MCP Registry manifest (published as `io.github.zzhjjd100-dot/signal-brief-lite` via the GHCR OCI image) |

## Requirements

- Python 3.9+ (standard library only: `urllib`, `sqlite3`, `xml.etree.ElementTree`, `json`, `html.parser`, `zlib`, etc.).
- Local development environment: Python 3.15.2. CI tests Python 3.9, 3.12, and 3.13.

## Install

No `pip install` required:

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/signal-brief-lite
python3 signal_brief_lite.py --help
```

(Optional) `chmod +x signal_brief_lite.py`.

Optional isolated install:

```bash
python3 -m pip install .
signal-brief-lite --help
```

Published on the official MCP Registry as `io.github.zzhjjd100-dot/signal-brief-lite` (OCI image `ghcr.io/zzhjjd100-dot/signal-brief-lite:0.1.0`).

### Default paths and configuration

| Setting | Resolution order |
| --- | --- |
| SQLite database | `--db PATH` → env `AGENT_SIGNAL_DB` → `./.signal-brief/signals.sqlite3` (relative to cwd; directory is created automatically) |
| Feeds file | `--feeds PATH` → env `AGENT_SIGNAL_FEEDS` → `./.signal-brief/feeds.json` |
| Fetch timeout | `--timeout SECONDS` → env `AGENT_SIGNAL_TIMEOUT` → 15 seconds (range 0–120, excluding 0) |

`--db` / `--feeds` may appear before or after the subcommand (the one after wins). A missing default `feeds.json` means "no file feeds" and is not an error; an **explicitly** specified `--feeds` or `AGENT_SIGNAL_FEEDS` that is missing or malformed is an error (CLI exit code 2; MCP startup failure writes stderr). `--timeout` is a global option and may only appear before the subcommand.

Without `--feeds`, the default `./.signal-brief/feeds.json` is relative to the **server process cwd** (not necessarily this directory); in an MCP host, pass an absolute `--feeds` path or set `AGENT_SIGNAL_FEEDS` for stable file feeds. Feeds can also be managed solely via `add_feed` in SQLite.

### `feeds.json` format

```json
[
  {"url": "https://example.com/tech.xml", "name": "Tech Daily", "category": "Tech"},
  {"url": "https://example.com/world.atom", "name": "World", "category": "World"},
  "https://example.com/plain.xml"
]
```

- Top level may also be `{"feeds": [...]}`; entries may be a URL string or an object; `title` may substitute for `name`; `name`/`category` are optional.
- Only `http`/`https` URLs are accepted; whitespace is not allowed.
- Files ending in `.json` are parsed as JSON; files ending in `.opml`/`.xml` or starting with `<` are parsed as OPML; an empty file means no feeds.
- Each `refresh` re-reads the feeds file and merges it into the database: non-empty `name`/`category` from the file overwrite the same-URL row; **removing a feed from the file does not delete it from the database** (and sources added via `add_feed` are not written back to the file).
- Feeds file size cap: 1 MB.

### OPML format

```xml
<opml version="2.0">
  <body>
    <outline text="Tech">
      <outline type="rss" text="Tech Daily" xmlUrl="https://example.com/tech.xml"/>
    </outline>
    <outline type="rss" text="Atom Example" xmlUrl="https://example.com/atom.xml" category="Science"/>
  </body>
</opml>
```

- Reads all `<outline>` elements with `xmlUrl`; name comes from `title` or `text`; category takes the element's own `category` attribute, otherwise inherits the nearest grouping outline's `text`/`title`, otherwise empty.
- Invalid XML or invalid URLs are errors.

## MCP configuration

```json
{
  "mcpServers": {
    "signal-brief": {
      "command": "python3",
      "args": [
        "/path/to/signal-brief-lite/signal_brief_lite.py",
        "--db", "/path/to/signal-brief-lite/.signal-brief/signals.sqlite3",
        "serve"
      ],
      "env": {
        "AGENT_SIGNAL_TIMEOUT": "15"
      }
    }
  }
}
```

- This configuration starts without pre-creating `feeds.json` or `.signal-brief/` (the DB parent directory is created; a missing default feeds file starts with no file feeds). The example intentionally omits `--feeds`.
- Prefer absolute paths for `python3`, the script, and `--db`; `AGENT_SIGNAL_DB` can replace `--db`.
- Adding feeds: (1) call the MCP tool `add_feed` (writes SQLite; `refresh` fetches it); or (2) create a real `feeds.json`/OPML file and pass `"--feeds", "/path/to/feeds.json"` before `"serve"`, or set `AGENT_SIGNAL_FEEDS`. **An explicitly specified feeds file must exist**, otherwise startup fails; the default path is relative to the server cwd.
- Local stdio; no listening port or authentication; network access depends on fetching feed URLs. Whether tools run automatically is decided by the MCP host.
- Suggested first-use order: `add_feed` (optional) → `refresh` → `build_brief` / `list_items`. `build_brief` itself **does not** fetch or refresh.

## Tools

`tools/call` returns `content: [{"type": "text", "text": "..."}]`. Except for `build_brief` (Markdown), `text` is indented JSON (Chinese not escaped). Tool execution errors return `isError: true` with text starting with `Error:`.

### `add_feed(url, name?, category?)`

Registers a feed in SQLite (**does not fetch** and does not write back to `feeds.json`). Returns:

```json
{"created": true, "updated": false, "feed": {"id": 1, "url": "...", "name": "Manual feed", "category": "Tech", "created_at": "...", "last_fetched_at": null, "last_error": null, "last_item_count": 0}}
```

- Registering the same URL again: `created: false`; only non-empty `name`/`category` update fields (`updated` reports whether anything changed).
- URL must be http/https without whitespace; `name` max 120 chars, `category` max 60 chars; non-strings error.

### `list_feeds()`

Returns `{"feeds": [...], "count": n}`; each item has `id`, `url`, `name`, `category`, `created_at`, `last_fetched_at`, `last_error`, `last_item_count` (sorted by `id`).

### `refresh()`

Syncs the feeds file → fetches every registered feed → parses/dedups/stores. **A single feed failure does not raise a tool error**; it is recorded in the result and database. Returns:

```json
{
  "started_at": "2026-12-24T12:00:00Z",
  "finished_at": "2026-12-24T12:00:02Z",
  "feeds_total": 3,
  "feeds_ok": 2,
  "feeds_failed": 1,
  "fetched": 9,
  "new_items": 6,
  "merged_items": 3,
  "errors": [{"url": "https://.../bad.xml", "error": "HTTP 500 Internal Server Error"}],
  "results": [
    {"url": "https://.../tech.xml", "name": "Tech Daily", "ok": true, "fetched": 4, "new": 4, "merged": 0, "error": null}
  ]
}
```

- `fetched`: total items parsed; `new_items`: newly stored; `merged_items`: duplicates merged into existing items.
- Per-feed results go to `fetch_log` and update `feeds.last_fetched_at` / `feeds.last_error` / `feeds.last_item_count`.
- With no feeds, returns all-zero results normally.
- If a feed has no configured `name`, the first successful fetch fills `feeds.name` with the feed title (falling back to the hostname).

### `list_items(since?, category?, limit?)`

- `since`: relative duration (`24h` / `7d` / `2w`, supports h/d/w) or ISO-8601 timestamp (naive = UTC, date-only = 00:00 UTC); filters `effective_at >= since`.
- `category`: category filter (ASCII case-insensitive).
- `limit`: default 50, range 1–500.
- Returns `{"items": [...], "count": items on this page, "total": total after filters, "since": normalized since or null, "category": ...}`, sorted by `effective_at` desc, `id` desc.

Item fields:

```json
{
  "id": 1,
  "guid": "tech-openai-gpt5",
  "link": "https://example.com/gpt5?utm_source=rss&id=1#frag",
  "title": "OpenAI releases GPT-5",
  "source": "Tech Daily",
  "sources": ["Tech Daily", "VC Observer"],
  "summary": "OpenAI released GPT-5 & new features.",
  "category": "Tech",
  "published_at": "2026-12-24T10:00:00Z",
  "effective_at": "2026-12-24T10:00:00Z",
  "fetched_at": "2026-12-24T12:00:00Z",
  "dedup_key": "title:2026-12-24:9c1e..."
}
```

- `source` is the first source stored; `sources` = first source + merged sources (`merged_sources` column).
- `published_at` is `null` when missing; `effective_at` = `published_at` or `fetched_at` (used by filters, sorting, and the brief window).

### `search_items(query, limit?)`

Lexical search over stored `title` / `summary` / `source` / `category`; returns `{"query": ..., "items": [...each with an extra "score"...], "count": n}`.

- Query tokens: ASCII alphanumeric words (weight 2); contiguous CJK: a single-character query uses unigrams (weight 1), a multi-character query uses adjacent bigrams (weight 2, not split into unigrams, avoiding false matches like 「芯片」 hitting 「照片」 on 「片」).
- Document tokens: ASCII words, CJK unigrams and adjacent bigrams (title/summary/source/category). `score` = sum of matched query-token weights + title hits count once more (title priority); sorted by `score`, `effective_at`, `id` desc.
- `query` must be a non-empty string; `limit` default 20, range 1–200; punctuation-only queries return empty results.
- Linear scan over all items each call (no index/FTS).

### `build_brief(hours=24, limit=10, category?)`

Builds a Markdown brief from the database (**no network refresh, no LLM**). `hours` default 24 (1–8760), `limit` default 10 (1–100), `category` optional. Format:

```markdown
# News Brief · 2026-12-24 (last 24 hours)

6 items in the window after cross-source dedup; showing the latest 6.

## Science

- **New quantum computing advance**
  - Source: Atom Example · 2026-12-24 08:00 UTC
  - Summary: Researchers demonstrated a new quantum error-correction scheme.
  - Link: https://atom.example.com/quantum
```

- Filter: `effective_at >= now - hours` (optional `category`); `total` is the deduplicated count in the window; `limit` takes the latest N by `effective_at` desc.
- Categories sorted by name (Unicode), items within a category by time desc; empty title shows `(untitled)`, empty summary `(no summary)`, empty link `(no link)`.
- Times display in UTC (`YYYY-MM-DD HH:MM UTC`); with no items the header and a "no matching items in the last N hours" notice are still printed.
- Summary = the feed's own description (HTML stripped, whitespace collapsed, truncated to 600 chars); **not an AI summary** — AI refinement/translation is the host agent's job after receiving the brief.
- The returned text ends with a newline.

### `stats()`

```json
{
  "feeds": 2,
  "items": 7,
  "categories": {"Tech": 4, "Science": 3},
  "sources": {"Tech Daily": 4, "Atom Example": 3},
  "last_item_at": "2026-12-24T12:00:00Z",
  "last_refresh_at": "2026-12-24T12:00:00Z",
  "feeds_with_errors": 0,
  "errors": []
}
```

`errors` lists feeds that failed in the most recent fetch: `{"url", "name", "error", "last_fetched_at"}`. `sources` counts by each item's first source.

## Dedup rules (details)

A newly parsed item is treated as a duplicate in this order:

1. **Same normalized link**: `normalize_link` lowercases scheme/host, strips `www.`, default ports, fragments, trailing `/`, and tracking params (`utm_*`, `fbclid`, `gclid`, `msclkid`, `mc_cid`, `mc_eid`, `igshid`, `yclid`, `mkt_tok`, `spm`, `scm`, `ref_src`, `ref_url`, etc.), and sorts remaining query params; **path case is preserved**. Link matching is **not limited by day** (a repost on another day still merges).
2. **Same source and guid**: non-empty `guid` and identical `source` (refetch of the same feed).
3. **Same normalized-title hash and same UTC day**: `normalize_title` = NFKC + lowercase + keep only letters/digits/CJK; `title_hash` = SHA-256; `pub_day` = UTC date of `effective_at`.
4. **Near-duplicate title (Jaccard) and same UTC day**: title tokens = ASCII words + adjacent bigrams of CJK runs (after NFKC + lowercase); both sides need ≥3 tokens and `Jaccard = |A∩B| / |A∪B| ≥ 0.70`.
   - Example: "OpenAI launches GPT-5 model" vs "OpenAI officially launches GPT-5 model" = 5/6 ≈ 0.833 → merge; vs "OpenAI launches GPT-5 pricing" = 4/6 ≈ 0.667 → no merge.
   - Example: 「国产芯片突破」 vs 「国产芯片突破（快讯）」= 5/6 ≈ 0.833 → merge; 「苹果发布新品手机」 vs 「苹果发布新品平板」= 5/9 ≈ 0.556 → no merge.

**Merge behavior**: no new row; keeps the first stored item's title, link, summary, source, category; appends the new source to `sources`; fills previously empty summary/link/guid/`published_at` (filling `published_at` also updates `effective_at` and `pub_day`). So a duplicate story appears once in the brief with sources shown as "A / B".

`dedup_key` records the dedup identity: with a title `title:<pub_day>:<title_hash>`; else with a link `link:<sha256(normalized_link)>`; else `guid:<sha256(source|guid)>`; else `raw:<sha256(title|link|guid|published_at)>`.

## Time and storage

- All times are stored in UTC as `YYYY-MM-DDTHH:MM:SSZ` (second precision). RSS RFC 822 and Atom ISO-8601 times normalize to UTC; timezone-less input is treated as UTC; only `published` is used (RSS `pubDate`, plus `dc:date`; Atom falls back to `updated` when `published` is absent). Parse failures count as no publish time.
- "Same day" = UTC calendar day (`pub_day`), not local timezone.
- `fetch_log` records each fetch per feed (`feed_url`, `fetched_at`, `ok`, `items_fetched`, `items_new`, `items_merged`, `error`).

## MCP protocol behavior

- Transport: one JSON-RPC 2.0 message per line (newline-delimited, not `Content-Length` framed).
- Supported: `initialize`, `notifications/initialized` (no response), `tools/list`, `tools/call`, `ping`.
- Notifications (no `id`) are never answered; `initialize` echoes the client's `protocolVersion` (default `2024-11-05`), sets `serverInfo.name = "signal-brief-lite"`, and declares `tools.listChanged=false`.
- JSON parse failure `-32700` (`id: null`); unknown method `-32601`; malformed `tools/call` `params`/`arguments` `-32602`.
- Unknown tools, missing arguments, invalid types/ranges, invalid URLs, corrupt feeds files, etc. are **tool execution errors** (`result` with `isError: true`); a single feed failing during `refresh` is not a tool error and is recorded in the return value and database.
- Startup with a corrupt feeds file or invalid `--db`/`--feeds`/timeout: CLI exit code 2, stderr `Error: ...`, empty stdout.
- Single-threaded line-by-line processing; no JSON-RPC batch, resources, prompts, sampling, or progress/cancel notifications.

## CLI usage

The examples run inside the repository directory and **do not require a pre-existing `feeds.json`** (a missing default `.signal-brief/feeds.json` is fine; the database and directory are created automatically). The example URL `https://example.com/feed.xml` is only a placeholder — replace it with a real RSS/Atom URL; refreshing the placeholder records a single-feed failure but the command still returns normally and does not affect other feeds.

```bash
# Register a feed (SQLite, no fetch; JSON output)
python3 signal_brief_lite.py --db ./signals.sqlite3 add-feed "https://example.com/feed.xml" --name "Example" --category "Tech"
python3 signal_brief_lite.py --db ./signals.sqlite3 list-feeds

# Fetch (JSON output; single-feed failures do not abort)
python3 signal_brief_lite.py --db ./signals.sqlite3 refresh

# List / search (JSON output)
python3 signal_brief_lite.py --db ./signals.sqlite3 list --since 24h --category Tech --limit 20
python3 signal_brief_lite.py --db ./signals.sqlite3 search "chip" --limit 10

# Brief (Markdown on stdout)
python3 signal_brief_lite.py --db ./signals.sqlite3 brief --hours 24 --limit 10
python3 signal_brief_lite.py --db ./signals.sqlite3 brief --hours 48 --category Tech

# Stats (JSON)
python3 signal_brief_lite.py --db ./signals.sqlite3 stats

# Start the MCP stdio server (AGENT_SIGNAL_DB can replace --db)
python3 signal_brief_lite.py --db ./signals.sqlite3 serve
```

To manage feeds via file, first create a real `feeds.json` or OPML file (e.g. `./signal-feeds.json`) and pass `--feeds`; an explicitly specified missing path errors:

```bash
# Optional: file feeds (create ./signal-feeds.json first; replace the example URL with a real feed)
python3 signal_brief_lite.py --db ./signals.sqlite3 --feeds ./signal-feeds.json list-feeds
python3 signal_brief_lite.py --db ./signals.sqlite3 --feeds ./signal-feeds.json refresh
```

- Subcommands: `serve` / `add-feed` / `list-feeds` / `refresh` / `list` / `search` / `brief` / `stats`.
- Except for `brief` (Markdown), successful subcommands print JSON (`list` / `search` items are under `items`).
- Argument/validation/config errors write `Error: ...` to stderr (except argparse usage errors), exit code 2, empty stdout.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Current local result: **22 tests, OK** (0 failures; also passes under `-W error::ResourceWarning`). All tests use local `127.0.0.1` ephemeral-port `ThreadingHTTPServer` fixtures and an injectable clock; **no external network access**. Coverage:

- RSS 2.0 / Atom parsing: HTML cleaning, entity decoding, relative links, `published`/`updated`/`pubDate`, missing dates, long-summary truncation, empty-item filtering, malformed/invalid XML
- Link normalization, title normalization/hash, token and Jaccard threshold boundaries (Chinese/English merge and non-merge examples), `since` parsing
- `feeds.json` (list / `{"feeds": [...]}` / string entries) and OPML (nested grouping category inheritance) loading, invalid input, config sync overwrites, explicit missing-file errors
- Refresh: RSS + Atom stored fields and ordering, `list_items` `since`/`category`/`limit`, single-feed 500/bad XML not affecting other feeds and recording errors, idempotent merge on repeated refresh
- Dedup: same-day cross-source title merge, Chinese/English Jaccard merge/no-merge, link-parameter normalization merge, same title on different days not merged, `sources` merging
- `add_feed` create/update/validation, OPML feeds, refresh sync after editing feeds.json
- Timeout (slow feed fails fast), response size cap (patched cap), gzip decompression
- `build_brief`: 24h window, category filter, limit truncation, 1h window, empty-result notice, fields and grouping format; `search_items` Chinese/English/case/limit/empty/validation
- Real subprocess MCP: `initialize → notifications/initialized → tools/list → add_feed/list_feeds/refresh/list_items/search_items/build_brief/stats → error isError → ping`, including unknown tools, unknown methods, bad JSON, invalid params then service still usable, empty stderr; default paths + `AGENT_SIGNAL_DB`; bad/missing feeds startup failure
- CLI: all 8 subcommands, `--db`/`--feeds` before and after, `AGENT_SIGNAL_DB` / `AGENT_SIGNAL_FEEDS`, default `.signal-brief` paths, Markdown brief, error exit code 2 with empty stdout

## Known limitations and risks

- **No AI summarization / translation / rewriting**: the "summary" in `build_brief` is only the feed's own description (HTML stripped, whitespace collapsed, ≤600 chars, `…` when truncated); no full-text fetching, no market charts, no Web UI. Titles/summaries in the brief are not Markdown-escaped (characters such as `**` may affect display); links are raw URLs.
- **Feed formats**: only RSS 2.0, Atom, and basic RSS 1.0 (RDF); no JSON Feed, podcast/media extension semantics, login/paywall/Cookie/JS-rendered pages; many sites return HTML block pages: if the page is valid XML (root `<html>`), the feed is recorded as `unsupported feed format <html> (expected RSS 2.0 or Atom)`; otherwise `invalid feed XML: ...`; both only affect that feed. No conditional requests (no ETag/Last-Modified cache); every `refresh` re-downloads all feeds; no retries; serial fetching (a slow feed can consume up to `timeout` seconds before the next feed).
- **Network and security**: only `http`/`https` feed URLs; `add_feed` does not check reachability, only `refresh` fetches; fetching uses `urllib` (honors environment proxy variables); **no SSRF protection** (internal/private addresses can be subscribed); feed content is untrusted, `xml.etree.ElementTree` parsing only has a response size limit and no dedicated XML entity-attack audit; summaries are treated as plain text and HTML/scripts inside are not executed.
- **Dedup is heuristic**: title hash / Jaccard (≥0.70, both sides ≥3 tokens) only within the same UTC day; short titles (<3 tokens) rely only on exact hash or link; the threshold may miss substantially rewritten titles or falsely merge very similar but different titles (e.g. differing by one trailing word, 4/5=0.8, merges); different URLs/short links, canonical differences, cross-day duplicates are not merged (except link/guid matches); merging does no semantic clustering and **does not merge summaries from multiple sources** (keeps the first summary); different headlines from different sources for the same event may remain separate; category is not updated after the first store.
- **Time**: "same day" uses the UTC calendar day; items without a publish time use fetch time as `effective_at`/`pub_day` (so refreshes do not re-bucket them by day); RSS date parse failures count as missing; no local-timezone display (brief times are UTC); ties within the same second are broken by `id`.
- **Concurrency and scale**: SQLite WAL is not enabled, only a 5s `busy_timeout`; MCP is single-threaded; `search_items` scans and scores the whole table in memory each time; `list_items` caps at 500, no offset/cursor pagination; `fetch_log` only grows; no delete/archive/retention features; plaintext database storage.
- **Fetch caps**: per-feed timeout default 15s (max 120s); both raw and decompressed responses capped at 2 MB (exceeding fails that feed); `feeds.json`/OPML cap 1 MB; large feeds are skipped with an error; no rate limiting/concurrency/retry/incremental fetching.
- **Config sync**: `feeds.json`/OPML only adds/updates, never deletes database feeds; `add_feed` writes SQLite only and not the file; a missing default feeds file is silently ignored, while a missing explicit `--feeds`/`AGENT_SIGNAL_FEEDS` errors.
- **MCP scope**: only tools and `ping`; newline-delimited framing, no batch requests, `initialize` echoes the client version; `refresh` blocks until all feeds finish or time out; `build_brief` does not auto-refresh.
- **Platform support**: verified locally on Python 3.15.2; Python 3.9+ is declared and exercised in CI (3.9, 3.12, 3.13). Other versions/platforms were not tested locally.

## Credits

- Inspiration: [ChengTang1205/signal-brief](https://github.com/ChengTang1205/signal-brief) (RSS aggregation + dedup + brief + MCP). Independent Python implementation; no source code or README text copied.
- License: [MIT](LICENSE)
