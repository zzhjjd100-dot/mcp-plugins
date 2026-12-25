# MCP Plugins

**Small, dependency-free MCP plugins for personal assistant agents — local-first, seven plugins, one command to try.** They give your agent long-term memory, local file reading/search, RSS/Atom briefs, task planning, calendar/task access, Garmin health data, and local video processing — without third-party dependencies.

**Quick start (first plugin):** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/agent-memory-lite && python3 agent_memory_lite.py --help`

```text
mcp-plugins/
├── agent-memory-lite   # temporal long-term memory (local SQLite)
├── spanpaw-lite        # read-only local file reading & search
├── signal-brief-lite   # RSS/Atom briefs, hot topics, topic tracking
├── plancraft-lite      # local task DAG & heuristic scheduling
├── caldav-lite         # read-only CalDAV / ICS calendar & tasks
├── garmin-lite         # local Garmin health data (CSV/JSON)
└── video-lite          # local video processing (Node.js + ffmpeg)
```

Real CLI demo from agent-memory-lite (rendered from actual command output):

![agent-memory-lite CLI demo](agent-memory-lite/demo/demo.svg)

## Plugins

| Plugin | What it does | Version |
| --- | --- | --- |
| [agent-memory-lite](agent-memory-lite/) · [mirror](https://github.com/zzhjjd100-dot/agent-memory-lite) | Minimal temporal long-term memory MCP server: local SQLite, expiry / supersession / soft delete, Chinese-friendly lexical recall, MCP stdio + CLI. Python standard library only. | v0.1.0 |
| [spanpaw-lite](spanpaw-lite/) · [mirror](https://github.com/zzhjjd100-dot/spanpaw-lite) | Read-only local file MCP server: jailed directory listing, character-budgeted paged reading, literal search and outlines across text / docx / xlsx / pptx / zip, MCP stdio + CLI. Python standard library only. | v0.1.0 |
| [signal-brief-lite](signal-brief-lite/) · [mirror](https://github.com/zzhjjd100-dot/signal-brief-lite) | Personal news-brief MCP server: RSS 2.0 / Atom fetching into SQLite, cross-source dedup, Markdown briefs, daily **hot-topics** ranking and **topic-watch** tracking (9 MCP tools, 13 CLI subcommands), CLI + MCP stdio. Python standard library only. | v0.2.0 |
| [plancraft-lite](plancraft-lite/) · [mirror](https://github.com/zzhjjd100-dot/plancraft-lite) | Local task and scheduling MCP server: projects, tasks, dependency DAG, ready tasks, heuristic Markdown schedules, overdue/completion stats, CLI + MCP stdio. Python standard library only. | v0.1.0 |
| [caldav-lite](caldav-lite/) · [mirror](https://github.com/zzhjjd100-dot/caldav-lite) | Read-only CalDAV / local ICS calendar and task MCP server: event and VTODO queries with simple RRULE expansion, per-source errors, CLI + MCP stdio. Python standard library only. | v0.1.0 |
| [garmin-lite](garmin-lite/) · [mirror](https://github.com/zzhjjd100-dot/garmin-lite) | Read-only local Garmin health-data MCP server: CSV/JSON sleep, HRV, resting HR, steps, Body Battery and activity queries, summaries, CLI + MCP stdio. Python standard library only. | v0.1.0 |
| [video-lite](video-lite/) · [mirror](https://github.com/zzhjjd100-dot/video-lite) | Local video-processing MCP server (Node.js single file): probe, trim, concat, fit (crop/pad), frames contact sheet, export/compress, audio extract/mute/replace via local ffmpeg/ffprobe (7 tools, MCP stdio + CLI). Zero npm dependencies. | v0.1.0 |

All seven plugins are published on the official MCP Registry:

- `io.github.zzhjjd100-dot/agent-memory-lite` — OCI image `ghcr.io/zzhjjd100-dot/agent-memory-lite:0.1.0`
- `io.github.zzhjjd100-dot/spanpaw-lite` — OCI image `ghcr.io/zzhjjd100-dot/spanpaw-lite:0.1.0`
- `io.github.zzhjjd100-dot/signal-brief-lite` — OCI image `ghcr.io/zzhjjd100-dot/signal-brief-lite:0.2.0`
- `io.github.zzhjjd100-dot/plancraft-lite` — OCI image `ghcr.io/zzhjjd100-dot/plancraft-lite:0.1.0`
- `io.github.zzhjjd100-dot/caldav-lite` — OCI image `ghcr.io/zzhjjd100-dot/caldav-lite:0.1.0`
- `io.github.zzhjjd100-dot/garmin-lite` — OCI image `ghcr.io/zzhjjd100-dot/garmin-lite:0.1.0`
- `io.github.zzhjjd100-dot/video-lite` — OCI image `ghcr.io/zzhjjd100-dot/video-lite:0.1.0`

Single-plugin mirror repositories are synced from the subdirectories for directory listings (Glama, awesome-mcp-servers); the subdirectories here are the canonical source.

Each plugin lives in its own subdirectory with its own README, tests, and license. This collection will grow as more plugins are ready.

## Quick start

Every plugin is self-contained. Start with the plugin's own README for details; for example:

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git

cd mcp-plugins/agent-memory-lite
python3 agent_memory_lite.py --help
python3 -m unittest discover -s tests -v

cd ../caldav-lite
python3 caldav_lite.py --help
python3 -m unittest discover -s tests -v

cd ../garmin-lite
python3 garmin_lite.py --help
python3 -m unittest discover -s tests -v

cd ../video-lite
node video_lite.js --help
node tests/video_lite.test.js   # requires Node.js 24 and ffmpeg/ffprobe on PATH
```

## Structure

```text
mcp-plugins/
├── agent-memory-lite/   # minimal long-term memory MCP server
├── spanpaw-lite/        # read-only local file MCP server
├── signal-brief-lite/   # RSS/Atom news-brief MCP server
├── plancraft-lite/      # local task and scheduling MCP server
├── caldav-lite/         # read-only CalDAV / local ICS MCP server
├── garmin-lite/         # read-only local Garmin health-data MCP server
└── video-lite/          # local video-processing MCP server (Node.js)
```

Each plugin directory has its own README, tests, packaging metadata, and license.

## Credits and inspiration

- [agent-memory-lite](agent-memory-lite/README.md) is inspired by [Astrivya/memnoth](https://github.com/Astrivya/memnoth) (temporal memory + MCP).
- [spanpaw-lite](spanpaw-lite/README.md) is inspired by [yiguoyi1/SpanPaw](https://github.com/yiguoyi1/SpanPaw) (focused local-file tools for agents).
- [signal-brief-lite](signal-brief-lite/README.md) is inspired by [ChengTang1205/signal-brief](https://github.com/ChengTang1205/signal-brief) (RSS aggregation + dedup + brief + MCP).
- [plancraft-lite](plancraft-lite/README.md) is inspired by [rallegretti/PlanCraft](https://github.com/rallegretti/PlanCraft) (project planning and scheduling + MCP).
- [caldav-lite](caldav-lite/README.md) is inspired by [langmail/caldav-mcp](https://github.com/langmail/caldav-mcp) (CalDAV calendars/tasks + MCP).
- [garmin-lite](garmin-lite/README.md) is inspired by [Mason-Levyy/garmin-personal-mcp](https://github.com/Mason-Levyy/garmin-personal-mcp) (Garmin sleep/HRV/resting-HR/activity data for AI).
- [video-lite](video-lite/README.md) is inspired by [kajisho5/ffmpeg-skill](https://github.com/kajisho5/ffmpeg-skill) (probe-first, validate-before-run, never-overwrite ffmpeg workflow).

All are independent implementations; no source code or README text was copied.

## License

MIT. See [LICENSE](LICENSE) at the repository root and each plugin's `LICENSE` file.
