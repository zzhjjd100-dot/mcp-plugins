# signal-brief-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

[![signal-brief-lite on Glama](https://glama.ai/mcp/servers/zzhjjd100-dot/signal-brief-lite/badges/score.svg)](https://glama.ai/mcp/servers/zzhjjd100-dot/signal-brief-lite)

**What it solves:** turn your RSS/Atom feeds into a daily brief — fetch into SQLite, deduplicate across sources, build Markdown briefs, rank daily hot topics and track watched topics. No LLM API needed.

**Quick start:** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/signal-brief-lite && python3 signal_brief_lite.py --help`

A **personal news-brief MCP plugin for AI agents** (lite edition): fetch local RSS 2.0 / Atom feeds → deduplicate into SQLite → build a Markdown brief, a daily **hot-topics** ranking and **topic-watch** reports. **Python 3 standard library only, zero third-party dependencies; calls no LLM API, does not fetch full article text, and has no Web UI.**

> Inspired by the "RSS aggregation + dedup + brief + MCP" idea of [ChengTang1205/signal-brief](https://github.com/ChengTang1205/signal-brief). This is an independent Python implementation; **no source code or README text was copied**.

Part of the [mcp-plugins](../README.md) collection. · [中文说明](README.zh-CN.md)

## Features

- Feeds: `feeds.json` (a list or `{"feeds": [...]}`) or OPML; feeds can also be added to SQLite via `add_feed`. Configuration is synced into the database on startup and on every `refresh`.
- Fetching: `urllib` + timeout (default 15s) + custom User-Agent + response size cap (2 MB, before and after decompression); gzip/deflate supported. **A single feed failure does not affect other feeds**; errors go to `feeds.last_error` and `fetch_log`.
- Parsing: RSS 2.0, Atom (plus RSS 1.0/RDF item structure); HTML summaries are cleaned and truncated to 600 characters.
- Dedup: normalized links, normalized-title SHA-256 (same UTC day), and Jaccard near-duplicate matching on ASCII/CJK bigram tokens (threshold 0.70, same day, both sides ≥3 tokens); cross-source duplicates on the same day are merged and multi-source is recorded.
- Storage: SQLite tables `feeds` / `items` / `fetch_log` / `topics`; item fields include `guid`, `link`, `title`, `source`, `published_at`, `summary`, `category`, `fetched_at`, `dedup_key`, etc. `topics` stores the watched-topic list (`keyword`, `keyword_norm`, `created_at`). Existing 0.1.0 databases are upgraded automatically on open (`CREATE TABLE IF NOT EXISTS`).
- MCP tools (9): `add_feed`, `list_feeds`, `refresh`, `list_items`, `search_items`, `build_brief`, `stats`, `hot_topics`, `track_topic`.
- Brief: `build_brief` outputs Markdown (title / source / time / link / deduplicated summary), grouped by category. **It only uses the feed's own description as the summary and calls no LLM** — AI summarization/rewriting is left to the host agent.
- Hot topics: `hot_topics` ranks repeated topics/keywords from stored **titles** in a window (default last 24h; pass `hours` or `since`, Top 10 by default). Candidates are English words/adjacent word pairs and 2–4 character Chinese n-grams with stop-word/particle filtering; duplicate titles are grouped and merged sources are counted; ranking uses mentions, source diversity and freshness. Each topic carries `count`, `source_count`, source distribution, `score`, `freshness` and 1–2 representative items (title/source/time/link).
- Topic watch: `track_topic` adds/removes/lists watched keywords (SQLite `topics` table, created_at UTC) and reports one topic (watched or not) or every watched topic: match count, source distribution, representative titles, by-day counts and a timeline in the window. Matching is AND over English words + CJK bigrams against title/summary/source/category. No LLM and no network.
- CLI: `serve` / `add-feed` / `list-feeds` / `refresh` / `list` / `search` / `brief` / `stats` / `hot-topics` / `add-topic` / `remove-topic` / `list-topics` / `track-topic`.
- MCP stdio (newline-delimited JSON-RPC 2.0): `initialize`, `notifications/initialized`, `tools/list`, `tools/call`, `ping`; stdout carries JSON-RPC only; tool errors return `isError: true`.

## Files

| File | Description |
| --- | --- |
| `signal_brief_lite.py` | Entire implementation (parsing, dedup, SQLite, brief, MCP server, CLI) |
| `tests/test_signal_brief.py` | 33 `unittest` cases (local `ThreadingHTTPServer` fixtures, fixed clocks, no external network; covers hot topics, topic watch and the new MCP/CLI commands) |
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

Published on the official MCP Registry as `io.github.zzhjjd100-dot/signal-brief-lite` (OCI image `ghcr.io/zzhjjd100-dot/signal-brief-lite:0.2.0`).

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
- Suggested first-use order: `add_feed` (optional) → `refresh` → `build_brief` / `list_items` / `hot_topics`. Add watched keywords with `track_topic(action="add")` then call `track_topic(action="report")`. None of `build_brief`, `hot_topics` or `track_topic` fetches or refreshes.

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

### `hot_topics(hours?, since?, limit?, min_count?, min_sources?)`

Ranks repeated topics/keywords found in stored **titles** inside a time window. Heuristic, stdlib-only, no network/LLM.

- **Window**: default last 24 hours. Pass `hours` (1–8760) **or** `since` (`24h` / `7d` / `2w` or ISO-8601); passing both is an error. Items are filtered by `effective_at >= cutoff`.
- **Limits**: `limit` default 10 (1–50); `min_count` default 2 (1–1000) = minimum distinct grouped titles mentioning a term; `min_sources` default 2 (1–500) = minimum distinct sources. Set `min_sources=1` for single-source bursts, `min_count=1` for one-off terms.
- **Title grouping**: rows in the window are grouped by normalized title (fallback: normalized link / row id); repeated titles count once and their `sources` are unioned. Cross-source duplicates already merged at ingest contribute every merged source; each source is counted once per title group.
- **Candidates**:
  - English: alphanumeric tokens (2+ chars, hyphenated compounds such as `GPT-5` stay one token, no pure digits, not in the English stop-word list) plus adjacent word pairs when both words are eligible (a stop word between them breaks adjacency).
  - Chinese: 2–4 character n-grams inside contiguous CJK runs. Characters covered by multi-character stop words (`公司`, `发布`, `报告`, …) or single-character particles (`的`, `了`, `与`, …) are blocked first, so only clean segments of length ≥ 2 produce n-grams (e.g. `苹果发布新品手机` → `苹果`, `新品`, `手机`, `新品手机`, plus overlapping 2–3 character n-grams such as `品手`, `新品手`, `品手机`; never `果发`).
  - Generic news words (`AI`, `company`/`公司`, `launch`/`发布`, `report`/`报告`, `today`/`今日`, …), pure numbers, single CJK characters and 1-char Latin tokens never become topics.
- **Ranking**: for each term, `count` = grouped titles containing it, `source_count` = distinct sources, `freshness` = mean of `1 / (1 + age_hours / 24)` over those titles, and `score = count * (1 + 0.5 * (source_count - 1)) * (0.7 + 0.6 * freshness)`. Sorted by score, count, source_count, longer phrase, freshness, term. A selected term suppresses candidates that are identical, a CJK substring, or an English token-subset/superset (e.g. `芯片` hides `国产芯片`; `OpenAI GPT-5` hides `OpenAI` and `GPT-5` when it ranks first).
- **Representative items**: 1–2 newest titles; the second prefers a different primary source. Fields: `title`, `source`, `sources`, `published_at`, `effective_at`, `link`.
- **Returns**: `generated_at`, `window`, `cutoff`, `limit`, `min_count`, `min_sources`, `raw_items_in_window` (stored rows), `items_in_window` (grouped titles), `topics`, `count` (number of topics returned).
- Each topic: `rank`, `topic` (most common surface form, e.g. `OpenAI`/`GPT-5`), `count`, `source_count`, `sources` (`[{source, count}]` sorted by count then name), `freshness`, `score`, `latest_at`, `representative_items`.
- Empty DB/window → `topics: []`, `count: 0`. English + CJK only: no stemming/lemmas/synonyms/semantic clustering; punctuation-only titles produce no candidates.

Example (real run against the demo DB used for this README — one returned topic object; the run summary follows):

```json
{
  "rank": 1,
  "topic": "芯片",
  "count": 4,
  "source_count": 3,
  "sources": [
    {"source": "科技日报", "count": 2},
    {"source": "国际观察", "count": 1},
    {"source": "财经晨报", "count": 1}
  ],
  "freshness": 0.7558,
  "score": 9.2281,
  "latest_at": "2026-12-24T04:26:06Z",
  "representative_items": [
    {"title": "国产芯片突破", "source": "科技日报", "sources": ["科技日报"], "published_at": "2026-12-24T04:26:06Z", "effective_at": "2026-12-24T04:26:06Z", "link": "https://demo.example/chip-1"},
    {"title": "芯片设备出口增长", "source": "财经晨报", "sources": ["财经晨报"], "published_at": "2026-12-24T01:26:06Z", "effective_at": "2026-12-24T01:26:06Z", "link": "https://demo.example/chip-2"}
  ]
}
```

The same run returned `window: {"hours": 24}`, `cutoff: "2026-12-23T06:26:06Z"`, `limit: 10`, `min_count: 2`, `min_sources: 2`, `raw_items_in_window: 11`, `items_in_window: 11`, `count: 4`, with topics `芯片 (4 mentions / 3 sources)`, `OpenAI (3/3)`, `GPT-5 (3/3)`, `量子计算 (2/2)`. The demo DB mixed Chinese chip stories across 3 sources, English GPT-5 stories across 3 sources, quantum stories across 2 sources and generic `AI 公司发布…` noise, which was filtered out.

### `track_topic(action, topic?, hours?, since?)`

One MCP tool for the watched-topic list and topic reports; the same logic backs the CLI `add-topic` / `remove-topic` / `list-topics` / `track-topic` commands.

| `action` | Required | Behaviour |
| --- | --- | --- |
| `add` | `topic` | Add a keyword (English/Chinese). Re-adding the same keyword (case/width/whitespace-insensitive) returns `created: false`; a different display spelling updates `keyword` and returns `updated: true`. |
| `remove` | `topic` | Delete a watched keyword → `{"removed": true|false, "topic": ...}` (idempotent, no error if absent). |
| `list` | — | `{"topics": [{"id", "keyword", "created_at"}...], "count": n}` ordered by id. |
| `report` | — | Report `topic` (watched or not; `watched` says which) or, if `topic` is omitted, every watched topic. |

- **Keyword rules**: NFKC + collapsed whitespace, 1–80 characters, must contain at least one letter/digit/CJK character. Stored in SQLite `topics` (`keyword`, `keyword_norm` UNIQUE, `created_at` UTC). `add`/`remove` return `{"created", "updated", "topic"}` / `{"removed", "topic"}`.
- **Matching**: every lexical term of the topic must appear in the item's token set (AND): ASCII words are lowercase words; a multi-character CJK topic uses all adjacent bigrams (a 1-char CJK topic uses that character). Document tokens come from `title` + `summary` + `source` + `category` (same tokenizer as `search_items`). So `量子计算` requires `量子` + `子计` + `计算` (no match for a title containing `量子` and `计算` separately), while `OpenAI` / `GPT-5` match case-insensitively. Punctuation-only topics are rejected.
- **Window**: default last 24h; `hours` (1–8760) or `since`; both together is an error.
- **Report fields** (per topic): `keyword`, `watched`, `created_at` (null if not watched), `count` (matched stored items in the window), `source_count`, `sources` (`[{source, count}]`: number of matched items that include each source, merged sources included), `first_seen_at`, `last_seen_at`, `representative_items` (up to 3 newest; the second prefers a different primary source, the third follows by recency), `by_day` (ascending UTC dates: `date`, `count`, `source_count`, `sources`), `timeline_total`, `timeline` (the latest ≤50 matches in chronological order: `date`, `effective_at`, `title`, `source`, `sources`, `link`). Empty results keep the same shape with zeros / `[]` / `null` times.
- Top level: `generated_at`, `window`, `cutoff`, `topics`, `count` (number of topic reports). With no watched topics and no `topic`, returns `topics: []`, `count: 0`.

Example (real run from the demo DB; selected fields of the first topic report — `representative_items` (3 items) and `timeline` (5 entries) are omitted for brevity):

```json
{
  "keyword": "芯片",
  "watched": true,
  "created_at": "2026-12-24T06:26:07Z",
  "count": 5,
  "source_count": 3,
  "sources": [
    {"source": "科技日报", "count": 3},
    {"source": "国际观察", "count": 1},
    {"source": "财经晨报", "count": 1}
  ],
  "first_seen_at": "2026-12-23T10:26:06Z",
  "last_seen_at": "2026-12-24T04:26:06Z",
  "by_day": [
    {"date": "2026-12-23", "count": 2, "source_count": 2, "sources": [{"source": "国际观察", "count": 1}, {"source": "科技日报", "count": 1}]},
    {"date": "2026-12-24", "count": 3, "source_count": 2, "sources": [{"source": "科技日报", "count": 2}, {"source": "财经晨报", "count": 1}]}
  ],
  "timeline_total": 5
}
```

In the same demo, `track_topic` with no `topic` (after adding `芯片` and `OpenAI`) returned two watched reports: `芯片` 5 matches / 3 sources and `OpenAI` 3 matches / 3 sources, both with `watched: true`. Note that hot topics use **titles only** (`芯片`: 4), while topic tracking also searches summaries (`苹果发布新品手机` mentions `新芯片` in its summary → `芯片`: 5).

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
- `topics` stores watched keywords (`id`, `keyword`, `keyword_norm` UNIQUE, `created_at`); it is created with `CREATE TABLE IF NOT EXISTS`, so databases from 0.1.0 open and upgrade automatically. Hot topics and topic reports are computed on demand from `items` (nothing extra is persisted).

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

# Daily hot topics (JSON; default last 24h, Top 10, >=2 titles, >=2 sources)
python3 signal_brief_lite.py --db ./signals.sqlite3 hot-topics
python3 signal_brief_lite.py --db ./signals.sqlite3 hot-topics --hours 48 --limit 5 --min-count 2 --min-sources 2
python3 signal_brief_lite.py --db ./signals.sqlite3 hot-topics --since 7d --min-sources 1

# Watched topics: add / list / report / remove (JSON)
python3 signal_brief_lite.py --db ./signals.sqlite3 add-topic "芯片"
python3 signal_brief_lite.py --db ./signals.sqlite3 add-topic "OpenAI"
python3 signal_brief_lite.py --db ./signals.sqlite3 list-topics
python3 signal_brief_lite.py --db ./signals.sqlite3 track-topic "芯片" --hours 24
python3 signal_brief_lite.py --db ./signals.sqlite3 track-topic          # all watched topics
python3 signal_brief_lite.py --db ./signals.sqlite3 track-topic "OpenAI" --since 48h
python3 signal_brief_lite.py --db ./signals.sqlite3 remove-topic "芯片"

# Start the MCP stdio server (AGENT_SIGNAL_DB can replace --db)
python3 signal_brief_lite.py --db ./signals.sqlite3 serve
```

To manage feeds via file, first create a real `feeds.json` or OPML file (e.g. `./signal-feeds.json`) and pass `--feeds`; an explicitly specified missing path errors:

```bash
# Optional: file feeds (create ./signal-feeds.json first; replace the example URL with a real feed)
python3 signal_brief_lite.py --db ./signals.sqlite3 --feeds ./signal-feeds.json list-feeds
python3 signal_brief_lite.py --db ./signals.sqlite3 --feeds ./signal-feeds.json refresh
```

- Subcommands: `serve` / `add-feed` / `list-feeds` / `refresh` / `list` / `search` / `brief` / `stats` / `hot-topics` / `add-topic` / `remove-topic` / `list-topics` / `track-topic`.
- Except for `brief` (Markdown), successful subcommands print JSON (`list` / `search` items are under `items`; `hot-topics` and `track-topic` return topic objects under `topics`).
- Argument/validation/config errors write `Error: ...` to stderr (except argparse usage errors), exit code 2, empty stdout.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Current local result: **33 tests, OK** (0 failures; also passes under `-W error::ResourceWarning`). All tests use local `127.0.0.1` ephemeral-port `ThreadingHTTPServer` fixtures and injectable/fixed clocks; **no external network access**. Coverage:

- RSS 2.0 / Atom parsing: HTML cleaning, entity decoding, relative links, `published`/`updated`/`pubDate`, missing dates, long-summary truncation, empty-item filtering, malformed/invalid XML
- Link normalization, title normalization/hash, token and Jaccard threshold boundaries (Chinese/English merge and non-merge examples), `since` parsing
- `feeds.json` (list / `{"feeds": [...]}` / string entries) and OPML (nested grouping category inheritance) loading, invalid input, config sync overwrites, explicit missing-file errors
- Refresh: RSS + Atom stored fields and ordering, `list_items` `since`/`category`/`limit`, single-feed 500/bad XML not affecting other feeds and recording errors, idempotent merge on repeated refresh
- Dedup: same-day cross-source title merge, Chinese/English Jaccard merge/no-merge, link-parameter normalization merge, same title on different days not merged, `sources` merging
- `add_feed` create/update/validation, OPML feeds, refresh sync after editing feeds.json
- Timeout (slow feed fails fast), response size cap (patched cap), gzip decompression
- `build_brief`: 24h window, category filter, limit truncation, 1h window, empty-result notice, fields and grouping format; `search_items` Chinese/English/case/limit/empty/validation
- Hot topics (fixed data/clock): Chinese + English multi-source ranking, title/source counts, surface form, representative items and source diversity, merged-source counting, time window (`hours` / `since`), freshness ordering, `limit` / `min_count` / `min_sources`, same-title grouping across days, stop-word/single-character filtering (only generic titles → no topics), empty DB, and all parameter validation
- Topic tokenizer/matching unit checks (English tokens/bigrams, stop-word adjacency, CJK segments, stop-word/particle blocking, AND-semantics for CJK phrases)
- Topic watch: add / list / remove, duplicate case/width/whitespace handling, created_at, validation; Chinese and English topic reports with window counts, source distribution, representative items, by-day buckets, chronological timeline, empty results, watched vs unwatched reports, report-all, and invalid arguments
- Old-schema upgrade: dropping the new `topics` table from an existing DB and reopening recreates it while items/hot topics keep working
- Real subprocess MCP: `initialize → notifications/initialized → tools/list → add_feed/list_feeds/refresh/list_items/search_items/build_brief/stats → error isError → ping`, including unknown tools, unknown methods, bad JSON, invalid params then service still usable, empty stderr; default paths + `AGENT_SIGNAL_DB`; bad/missing feeds startup failure; new `hot_topics` and `track_topic` (add/list/report/remove + error handling)
- CLI: all 13 subcommands, `--db`/`--feeds` before and after, `AGENT_SIGNAL_DB` / `AGENT_SIGNAL_FEEDS`, default `.signal-brief` paths, Markdown brief, `--version` 0.2.0, new hot-topic/topic commands (JSON, `--hours`/`--since`, add/list/track/remove), error exit code 2 with empty stdout

## Known limitations and risks

- **Hot topics / topic watch are lexical heuristics, not semantic clustering**: English is lowercased word tokens + adjacent pairs; Chinese is 2–4 character n-grams cut at stop words/particles. There is no stemming, lemmatization, synonym expansion, entity recognition, or cross-language matching (`AI` and `人工智能` are unrelated; `OpenAI` matches only the lowercase token `openai`). Generic stop-word lists can hide terms a particular user cares about, and CJK n-grams can surface odd overlapping fragments on small data (defaults `min_count=2`, `min_sources=2` usually suppress them; use `min_count=1`/`min_sources=1` for loose results). Hot topics use **titles only**; topic tracking uses title + summary + source + category. Topic matching is AND (all words/CJK bigrams must occur) and case-insensitive; no fuzzy matching, regex, boolean syntax, author/source/category filters, or aliases. Titles are grouped by exact normalized title (existing ingest already merges same-day Jaccard/title/link duplicates); near-duplicate headlines across different days remain separate groups unless their normalized title is identical. Source diversity counts unique source names (merged sources included); a single cross-source merged item gives `count: 1` per title group but multiple sources. Hot topics/reports scan all items in the window each call (in-memory; no index/FTS), and report timelines are capped at the latest 50 entries. The ranking formula (`count`, `source_count`, `freshness`, suppression) is fixed and not tunable beyond `limit` / `min_count` / `min_sources` / window.
- **No AI summarization / translation / rewriting**: the "summary" in `build_brief` is only the feed's own description (HTML stripped, whitespace collapsed, ≤600 chars, `…` when truncated); no full-text fetching, no market charts, no Web UI. Titles/summaries in the brief are not Markdown-escaped (characters such as `**` may affect display); links are raw URLs.
- **Feed formats**: only RSS 2.0, Atom, and basic RSS 1.0 (RDF); no JSON Feed, podcast/media extension semantics, login/paywall/Cookie/JS-rendered pages; many sites return HTML block pages: if the page is valid XML (root `<html>`), the feed is recorded as `unsupported feed format <html> (expected RSS 2.0 or Atom)`; otherwise `invalid feed XML: ...`; both only affect that feed. No conditional requests (no ETag/Last-Modified cache); every `refresh` re-downloads all feeds; no retries; serial fetching (a slow feed can consume up to `timeout` seconds before the next feed).
- **Network and security**: only `http`/`https` feed URLs; `add_feed` does not check reachability, only `refresh` fetches; fetching uses `urllib` (honors environment proxy variables); **no SSRF protection** (internal/private addresses can be subscribed); feed content is untrusted, `xml.etree.ElementTree` parsing only has a response size limit and no dedicated XML entity-attack audit; summaries are treated as plain text and HTML/scripts inside are not executed.
- **Dedup is heuristic**: title hash / Jaccard (≥0.70, both sides ≥3 tokens) only within the same UTC day; short titles (<3 tokens) rely only on exact hash or link; the threshold may miss substantially rewritten titles or falsely merge very similar but different titles (e.g. differing by one trailing word, 4/5=0.8, merges); different URLs/short links, canonical differences, cross-day duplicates are not merged (except link/guid matches); merging does no semantic clustering and **does not merge summaries from multiple sources** (keeps the first summary); different headlines from different sources for the same event may remain separate; category is not updated after the first store.
- **Time**: "same day" uses the UTC calendar day; items without a publish time use fetch time as `effective_at`/`pub_day` (so refreshes do not re-bucket them by day); RSS date parse failures count as missing; no local-timezone display (brief times are UTC); ties within the same second are broken by `id`.
- **Concurrency and scale**: SQLite WAL is not enabled, only a 5s `busy_timeout`; MCP is single-threaded; `search_items` scans and scores the whole table in memory each time; `list_items` caps at 500, no offset/cursor pagination; `fetch_log` only grows; no delete/archive/retention features; plaintext database storage.
- **Fetch caps**: per-feed timeout default 15s (max 120s); both raw and decompressed responses capped at 2 MB (exceeding fails that feed); `feeds.json`/OPML cap 1 MB; large feeds are skipped with an error; no rate limiting/concurrency/retry/incremental fetching.
- **Config sync**: `feeds.json`/OPML only adds/updates, never deletes database feeds; `add_feed` writes SQLite only and not the file; a missing default feeds file is silently ignored, while a missing explicit `--feeds`/`AGENT_SIGNAL_FEEDS` errors.
- **MCP scope**: only tools and `ping`; newline-delimited framing, no batch requests, `initialize` echoes the client version; `refresh` blocks until all feeds finish or time out; none of `build_brief`, `hot_topics` or `track_topic` auto-refreshes; topic management and reports are merged into one `track_topic` tool with an `action` field to keep the tool table at 9 tools.
- **Platform support**: verified locally on Python 3.15.2; Python 3.9+ is declared and exercised in CI (3.9, 3.12, 3.13). Other versions/platforms were not tested locally.

## Credits

- Inspiration: [ChengTang1205/signal-brief](https://github.com/ChengTang1205/signal-brief) (RSS aggregation + dedup + brief + MCP). Independent Python implementation; no source code or README text copied.
- License: [MIT](LICENSE)
