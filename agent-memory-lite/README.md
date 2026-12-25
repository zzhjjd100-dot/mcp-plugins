# agent-memory-lite

[![CI](https://github.com/zzhjjd100-dot/agent-memory-lite/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/agent-memory-lite/actions/workflows/ci.yml)

**What it solves:** give your agent long-term memory it can trust — store facts in local SQLite with expiry, supersession and soft delete, plus Chinese-friendly lexical recall. No embeddings, no cloud, no dependencies.

**Quick start:** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/agent-memory-lite && python3 agent_memory_lite.py --help`

A minimal **long-term memory MCP server for AI agents**: a local SQLite file with temporal fields (created, updated, expires, superseded, soft-deleted), Chinese-friendly lexical recall, and both an MCP stdio server and a CLI. **Python 3 standard library only — zero third-party dependencies.**

> Inspired by the temporal-memory + MCP combination in [Astrivya/memnoth](https://github.com/Astrivya/memnoth). This project is an independent implementation written from scratch; it does **not** copy memnoth's source code and keeps only minimal memory storage, temporal expiry/supersession, and an MCP interface.

Part of the [mcp-plugins](../README.md) collection. · [中文说明](README.zh-CN.md)

## Features

- Local SQLite single-file database; path resolved from `--db`, `AGENT_MEMORY_DB`, or default `./.agent-memory/memory.sqlite3`.
- Temporal fields: `created_at`, `updated_at`, `valid_until`, `superseded_by`, `deleted_at`.
- Expired memories are excluded from recall by default; `include_expired=true` shows them.
- `replaces` supersedes an old memory: the old row is marked expired and linked via `superseded_by`.
- `forget` is a soft delete (writes `deleted_at`, never physically deletes).
- Purely lexical recall (no embeddings): ASCII words plus CJK character unigrams and adjacent bigrams, with `tags` filtering; sortable by relevance / `importance` / time.
- `context` returns compact injectable Markdown with a hard character budget.
- MCP stdio (newline-delimited JSON-RPC 2.0): `initialize`, `notifications/initialized`, `tools/list`, `tools/call`, `ping`.
- CLI subcommands: `serve` / `remember` / `recall` / `forget` / `context` / `stats`.
- 18 `unittest` cases, including a full MCP round trip over a real subprocess.

## Files

| File | Description |
| --- | --- |
| `agent_memory_lite.py` | Entire implementation (storage, lexical recall, MCP server, CLI) |
| `tests/test_memory.py` | `unittest` suite (including a real subprocess MCP flow) |
| `demo/demo.sh` | Reproducible CLI demo (real output, used for the demo image) |
| `demo/demo.svg` | Terminal-style demo image rendered from the real demo output |
| `README.md` | English README (this file) |
| `README.zh-CN.md` | Chinese README |
| `LICENSE` | MIT |
| `.gitignore` | Ignores caches and local databases |
| `pyproject.toml` | Python packaging metadata (console script `agent-memory-lite`) |
| `Dockerfile` | Minimal stdio container image |
| `server.json` | MCP Registry manifest (published as `io.github.zzhjjd100-dot/agent-memory-lite` via the GHCR OCI image) |

## Requirements

- Python 3.9+ (standard library only: `sqlite3`, `json`, `argparse`).
- Development environment tested locally: Python 3.15.2. Python 3.9 is verified by CI (see the workflow) rather than only locally.
- No `pip install` is required to run the script from a checkout.

## Install / Quick start

```bash
git clone https://github.com/zzhjjd100-dot/agent-memory-lite.git
cd agent-memory-lite
python3 agent_memory_lite.py --help
```

(Optional) make it executable:

```bash
chmod +x agent_memory_lite.py
./agent_memory_lite.py --help
```

If you prefer an isolated install from a checkout (optional):

```bash
python3 -m pip install .
agent-memory-lite --help
```

Published on the official MCP Registry as `io.github.zzhjjd100-dot/agent-memory-lite` (OCI image `ghcr.io/zzhjjd100-dot/agent-memory-lite:0.1.0`).

### Database path resolution order

1. `--db PATH` (before or after the subcommand; the one after the subcommand wins)
2. Environment variable `AGENT_MEMORY_DB`
3. Default `./.agent-memory/memory.sqlite3` (relative to the current working directory; the directory is created automatically)

## Demo

![CLI demo](demo/demo.svg)

Run it yourself:

```bash
bash demo/demo.sh
```

## MCP configuration

Generic MCP client (`mcpServers` format). Replace `/path/to/agent-memory-lite` with the absolute path of your checkout:

```json
{
  "mcpServers": {
    "agent-memory": {
      "command": "python3",
      "args": [
        "/path/to/agent-memory-lite/agent_memory_lite.py",
        "serve"
      ],
      "env": {
        "AGENT_MEMORY_DB": "/path/to/agent-memory-lite/.agent-memory/memory.sqlite3"
      }
    }
  }
}
```

Notes:

- Prefer the absolute path of `python3` (find it with `which python3`) and an absolute script path in `args`.
- Alternatively omit `env` and pass `--db` in `args`: `["/path/to/agent-memory-lite/agent_memory_lite.py", "--db", "/path/to/memory.sqlite3", "serve"]`.
- The server is **local stdio**; it opens no port and needs no network or authentication. Only errors go to stderr; stdout carries JSON-RPC only.
- Whether a client may call the tools is up to the MCP host; this project does not bypass host permissions.

## MCP tools

`tools/call` returns `content:[{"type":"text","text":"..."}]`. Tool execution errors (invalid arguments, unknown tool, missing ID, etc.) return `isError: true` with text starting with `Error:`. Except for `context` (Markdown), tools return indented JSON text.

| Tool | Arguments | Returns |
| --- | --- | --- |
| `remember` | `text` (required, non-empty); `tags?` (string array); `topic?`; `importance` 1–5, default 3; `source?`; `valid_until?` (ISO-8601); `replaces?` (old memory ID) | JSON object of the new memory; with `replaces`, also includes `"replaces": old_id` |
| `recall` | `query?`; `tags?` (AND filter); `limit` default 5 (1–100); `include_expired` default `false` | JSON array of memory objects, each with an extra `score` (`0` when there is no query) |
| `forget` | `id` (required) | `{"forgotten": id, "status": "deleted" \| "already_deleted", "deleted_at": "..."}` |
| `context` | `query?`; `limit` default 8 (1–100); `max_chars` default 1500 | Compact Markdown string (at most `max_chars` characters) |
| `stats` | none | `{total, active, expired, superseded, deleted, as_of}` |

Memory object fields:

```json
{
  "id": 1,
  "text": "用户喜欢喝绿茶，尤其是龙井",
  "tags": ["偏好", "饮食"],
  "topic": "饮食",
  "importance": 4,
  "source": "对话",
  "created_at": "2026-12-23T14:32:09Z",
  "updated_at": "2026-12-23T14:32:09Z",
  "valid_until": null,
  "superseded_by": null,
  "deleted_at": null
}
```

`stats` counts: `total` is every row (including soft-deleted); `active` is not deleted and not expired; `expired` is not deleted and `valid_until <= now`; `superseded` is not deleted and `superseded_by` is set (may overlap with `expired`); `deleted` is soft-deleted. `as_of` is the UTC time used for the calculation.

### MCP protocol behavior

- Transport: one JSON-RPC 2.0 message per line (newline-delimited, not `Content-Length` framed).
- Supported: `initialize`, `notifications/initialized` (no response), `tools/list`, `tools/call`, `ping`.
- Notifications (no `id`) are never answered; `initialize` echoes the client's `protocolVersion` (default `2024-11-05`).
- JSON parse failures return `-32700` (`id: null`); unknown methods return `-32601`; malformed `tools/call` `params`/`arguments` return `-32602`.
- Unsupported MCP capabilities (resources, prompts, sampling, etc.) are not advertised.
- Design choice: an unknown tool name is treated as a **tool execution error** (`isError: true`), not JSON-RPC `-32602`.

## Temporal semantics

- All times are stored in UTC as `YYYY-MM-DDTHH:MM:SSZ` (second precision; microseconds are dropped on JSON serialization).
- `valid_until` accepts ISO-8601: with `Z`, with an offset (e.g. `+08:00`), without a timezone (interpreted as UTC), or date-only (midnight UTC). Output is normalized to UTC `Z`; empty/whitespace input means no expiry.
- Expiry check: `valid_until IS NOT NULL AND valid_until <= now`. `recall` and `context` exclude expired memories by default; `recall(include_expired=true)` shows them (with `superseded_by` etc.). `context` has no `include_expired` argument and always uses active memories only.
- `replaces`: in one transaction, creates the new memory and sets the old memory's `valid_until` to `min(old valid_until, now)`, `superseded_by` to the new ID, and updates `updated_at`. It **never extends** an earlier expiry and never physically deletes the old row. A `replaces` pointing to a missing or soft-deleted ID returns an error and creates nothing.
- `forget`: writes only `deleted_at` and `updated_at`; deleted memories are never returned by `recall` / `context` (even with `include_expired=true`). Repeating `forget` is idempotent (`already_deleted`); a missing ID errors.
- There is no "undelete / unexpire / purge" interface.

## Recall and ranking (purely lexical)

Tokenize `query` after lowercasing:

- Contiguous ASCII letters/digits/underscores (`[a-z0-9_]+`): weight 2;
- Contiguous CJK ideograph runs: weight 1 per character, weight 2 per adjacent bigram.

For each candidate, merge tokens from `text`, `topic`, and `tags` into a document token set; `score` is the sum of weights of query tokens present in the document. An empty or missing query applies no filter and returns `score = 0`.

Sort order: `score` desc → `importance` desc → `created_at` desc → `id` desc. `limit` defaults to `recall=5` / `context=8`, max 100. `tags` filtering is **AND** (a memory must contain every requested tag); tags are `strip`ped, lowercased, and deduplicated (a comma-separated string also works).

> Example: the query 「喜欢喝什么茶」 yields unigrams `喜/欢/喝/什/么/茶` and bigrams `喜欢/欢喝/喝什/什么/么茶`, matching `喜欢`, `欢`, `喝`, etc. in 「用户喜欢喝绿茶，尤其是龙井」.

## `context` output format

```markdown
## Memory

- 用户喜欢喝绿茶，尤其是龙井 (#1; tags: 偏好, 饮食)
- 周五下午有项目周会 (#2)
```

- Header is fixed as `## Memory` + a blank line; one line per memory; newlines/whitespace inside a memory are collapsed to single spaces.
- Each line: `- {text} (#{id}; tags: {tag1}, {tag2})`; the `; tags: ...` part is omitted when there are no tags.
- `max_chars` is a hard limit in **characters** (not UTF-8 bytes and not tokens). Entries are added in sorted order; when the next one does not fit, the prefix that fits is kept, the last entry is truncated with a trailing `…`, and generation stops.
- Returns an empty string (no CLI output) when there is nothing to show or when `max_chars` cannot hold even the header plus one line.

## CLI usage

```bash
# Store (JSON output)
python3 agent_memory_lite.py --db ./my.sqlite3 remember "用户喜欢喝绿茶，尤其是龙井" \
  --tags 偏好,饮食 --topic 饮食 --importance 4 --source 对话

# Recall with a Chinese question (JSON array)
python3 agent_memory_lite.py --db ./my.sqlite3 recall "喜欢喝什么茶" --tags 偏好 --limit 5

# Show expired / superseded memories
python3 agent_memory_lite.py --db ./my.sqlite3 recall "旧地址" --include-expired

# Soft delete
python3 agent_memory_lite.py --db ./my.sqlite3 forget 1

# Generate injectable context (Markdown)
python3 agent_memory_lite.py --db ./my.sqlite3 context "绿茶" --limit 8 --max-chars 1500

# Stats (JSON)
python3 agent_memory_lite.py --db ./my.sqlite3 stats

# Start the MCP stdio server with a database path from the environment
AGENT_MEMORY_DB=./my.sqlite3 python3 agent_memory_lite.py serve
```

- `--db` may appear before or after the subcommand (the one after wins).
- `remember --replaces ID` supersedes an old memory; `--valid-until ISO` sets an expiry.
- The query for `recall` / `context` may be omitted (lists all active memories).
- `context` prints Markdown (nothing when empty); the other subcommands print JSON.
- Argument/validation errors write `Error: ...` to stderr, exit with code 2, and print nothing on stdout.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Current local result: **18 tests, OK** (0 failures). Coverage:

- Chinese `remember` + `recall` (English tokens, empty query, unrelated query)
- `tags` filtering (AND, lowercase normalization), `importance`, relevance and time sorting
- `valid_until` expiry / `include_expired`, timezone normalization, date-only / naive times
- `replaces` supersession and `superseded_by`, not extending an earlier expiry, invalid replacement
- `forget` soft delete, idempotency, deleted memories never recalled
- `context` format, `limit`, empty result, `max_chars` hard limit and truncation
- argument validation errors
- real subprocess: `initialize` → `notifications/initialized` → `tools/list` → `tools/call(remember)` → `tools/call(recall)` → `context` → `isError` → `stats` → `forget` → `ping`, plus JSON parse errors, unknown methods, malformed params, and service still usable afterwards with empty stderr
- CLI subcommands, environment variable, default database path, `--db` override

## Known limitations and risks

- **Purely lexical**: no embeddings, semantic similarity, synonyms, pinyin, traditional/simplified conversion, or stopwords; a paraphrase may miss. Chinese unigram matching causes false positives (e.g. querying 「旧」 can hit other memories containing 「旧」).
- **Query tokenization edge case**: a query made only of punctuation/whitespace (or other non-tokenized characters) yields zero tokens and behaves like an empty query, returning active memories sorted by importance/time.
- **Token script coverage**: only ASCII alphanumerics and CJK ideographs are tokenized; other scripts (kana, Hangul, Cyrillic, etc.) are basically not searchable. Without a query, memories are still listed by importance/time.
- **Tag edge case**: tags supplied as a comma-separated string (or a string containing commas inside an array) are split on commas, so a tag cannot itself contain a comma.
- **Plaintext storage**: the SQLite file is not encrypted; do not store passwords or secrets. The database path and file permissions are the user's responsibility.
- **Concurrency**: WAL is not enabled, only `busy_timeout=5000ms`; frequent concurrent writes from multiple processes may hit `database is locked` (especially on network filesystems). The MCP server is single-threaded and processes lines sequentially; no batch JSON-RPC or parallel requests.
- **No pagination**: `limit` caps at 100; there is no offset/cursor, so large stores cannot be paged.
- **No update / restore API**: edits require `replaces`; `forget` is irreversible; there is no purge command (soft-deleted rows stay in the file until manual `VACUUM`/deletion).
- **Time precision and clock**: second precision, depends on the system UTC clock; `valid_until` equal to the current second counts as expired; timezone-less input is interpreted as UTC, which may differ from local expectations by hours.
- **`context` truncation**: truncates by characters and may cut inside a word/tag; it does not guarantee a token limit; tune `max_chars` for your model. Truncated entries lose complete metadata.
- **MCP scope**: only tools methods and `ping`; no resources/prompts/sampling/roots, progress notifications, cancellation, or JSON-RPC batch requests; newline-delimited framing only (not `Content-Length`); `initialize` echoes the client version without negotiation checks.
- **Security boundary**: local stdio only; no network listener or authentication; whether tools may be called is decided by the MCP host.
- **Platform support**: verified locally on Python 3.15.2; Python 3.9+ is declared and exercised in CI. Other Python versions and platforms were not tested locally.

## Credits

- Inspiration: [Astrivya/memnoth](https://github.com/Astrivya/memnoth) (temporal memory + MCP). Independent implementation; no source code copied.
- License: [MIT](LICENSE)

<!-- mcp-name: io.github.zzhjjd100-dot/agent-memory-lite -->
