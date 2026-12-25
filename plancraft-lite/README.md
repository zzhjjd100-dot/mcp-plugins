# plancraft-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

**What it solves:** give your agent a local project and task planner — projects, tasks with a dependency DAG, ready-task queries, heuristic Markdown schedules, overdue stats and a CLI in one SQLite file.

**Quick start:** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/plancraft-lite && python3 plancraft_lite.py --help`

A **local task and scheduling MCP plugin for AI agents** (lite edition): SQLite stores projects, tasks, and a multi-dependency DAG; provides ready-task queries, dependency-aware heuristic scheduling (readable Markdown output), overdue/completion statistics, and a CLI. **Python 3 standard library only, zero third-party dependencies.**

> Inspired by the "project planning and scheduling + MCP" idea of [rallegretti/PlanCraft](https://github.com/rallegretti/PlanCraft). This is an independent Python implementation; **no Rust source code or README text was copied**.

Part of the [mcp-plugins](../README.md) collection. · [中文说明](README.zh-CN.md)

## Features

- Local SQLite with three tables: `projects`, `tasks`, `task_deps` (many-to-many dependencies, a DAG).
- Task fields: `id`, `project_id`, `title`, `status` (`todo` / `doing` / `done` / `blocked`), `priority` 1–5 (default 3), `due_date` (`YYYY-MM-DD`), `estimate_minutes`, `tags`, `created_at`, `updated_at`, `completed_at`.
- MCP tools (9): `add_project`, `list_projects`, `add_task`, `update_task`, `delete_task`, `list_tasks`, `ready_tasks`, `schedule`, `stats`.
- `ready_tasks`: only `todo` tasks whose dependencies are all `done`, sorted by due date (no due last) → priority high→low → id.
- `schedule`: **readable Markdown schedule**. Topological order (Kahn) + due/priority + daily minute budget; missing `estimate_minutes` defaults to 30 minutes; tasks are never scheduled before their dependencies; cycles are detected and reported without crashing.
- `stats`: total, per-status counts, overdue count, completion rate (both 0–1 and percent).
- `delete_task`: **hard delete**; also deletes every dependency edge referencing the task (as task or as dependency), removing that dependency from other tasks.
- Injectable current date: `--today YYYY-MM-DD` or `AGENT_PLANCRAFT_DATE` (defaults to the host system date) for fixed overdue checks and the default schedule start (does not affect `list_tasks` `due_before` comparison).
- MCP stdio (newline-delimited JSON-RPC 2.0): `initialize`, `notifications/initialized`, `tools/list`, `tools/call`, `ping`; stdout carries JSON-RPC only; tool errors return `isError: true`.
- CLI: `serve` / `add-project` / `add-task` / `list-projects` / `list` / `update` / `ready` / `schedule` / `stats`.

## Files

| File | Description |
| --- | --- |
| `plancraft_lite.py` | Entire implementation (storage, DAG, ready tasks, scheduling, stats, MCP server, CLI) |
| `tests/test_plancraft.py` | 14 `unittest` cases (MCP subprocess and CLI end-to-end, fully offline) |
| `README.md` | English README (this file) |
| `README.zh-CN.md` | Chinese README |
| `LICENSE` | MIT |
| `.gitignore` | Ignores caches and local databases |
| `pyproject.toml` | Python packaging metadata (console script `plancraft-lite`) |
| `Dockerfile` | Minimal stdio container image with the MCP registry OCI ownership label |
| `server.json` | MCP Registry manifest (published as `io.github.zzhjjd100-dot/plancraft-lite` via the GHCR OCI image) |

## Requirements

- Python 3.9+ (standard library only: `sqlite3`, `json`, `argparse`, `heapq`, `datetime`, etc.).
- Local development environment: Python 3.15.2. CI tests Python 3.9, 3.12, and 3.13.

## Install

No `pip install` required:

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/plancraft-lite
python3 plancraft_lite.py --help
```

(Optional) `chmod +x plancraft_lite.py`.

Optional isolated install:

```bash
python3 -m pip install .
plancraft-lite --help
```

Published on the official MCP Registry as `io.github.zzhjjd100-dot/plancraft-lite` (OCI image `ghcr.io/zzhjjd100-dot/plancraft-lite:0.1.0`).

### Default paths and date injection

| Setting | Resolution order |
| --- | --- |
| SQLite database | `--db PATH` → env `AGENT_PLANCRAFT_DB` → `./.plancraft/plancraft.sqlite3` (relative to cwd; directory created automatically) |
| Report date | `--today YYYY-MM-DD` → env `AGENT_PLANCRAFT_DATE` → host date `date.today()` |

- `--db` / `--today` may appear before or after the subcommand (the one after wins).
- `--today` accepts only a date (`YYYY-MM-DD`); invalid dates fail at startup (CLI exit code 2; MCP startup failure writes stderr).
- `--today` / `AGENT_PLANCRAFT_DATE` only affect: `stats` overdue determination (`overdue` and returned `today`), `schedule`'s default `start_date`, the "(today: …)" line and `⚠ overdue` markers in output. `list_tasks(due_before=...)` is independent of `--today`: it normalizes only the supplied `due_before` and compares with `due_date` using strict `<`. `created_at` / `updated_at` / `completed_at` are always real UTC times, unaffected by `--today`.

## MCP configuration

```json
{
  "mcpServers": {
    "plancraft": {
      "command": "python3",
      "args": [
        "/path/to/plancraft-lite/plancraft_lite.py",
        "--db", "/path/to/plancraft-lite/.plancraft/plancraft.sqlite3",
        "serve"
      ]
    }
  }
}
```

- To fix "today", add `"--today", "2026-12-24"` to `args`, or set `AGENT_PLANCRAFT_DATE` / `AGENT_PLANCRAFT_DB` in `env`.
- Prefer absolute paths for `python3`, the script, and `--db`.
- Local stdio; no listening port or network/authentication; whether tools run automatically is decided by the MCP host.

## Data model

### projects

`id`, `name`, `description`, `created_at`. `add_project(name, description?)` returns the project object:

```json
{"id": 1, "name": "Thesis", "description": "Undergraduate thesis", "created_at": "2026-12-24T09:00:00Z"}
```

`list_projects()` returns `{"projects": [...], "count": n}` (sorted by `id`).

### tasks

```json
{
  "id": 1,
  "project_id": 1,
  "title": "Literature review",
  "status": "todo",
  "priority": 4,
  "due_date": "2026-12-26",
  "estimate_minutes": 90,
  "tags": ["thesis", "reading"],
  "depends_on": [],
  "created_at": "2026-12-24T09:00:00Z",
  "updated_at": "2026-12-24T09:00:00Z",
  "completed_at": null
}
```

- `status`: `todo` / `doing` / `done` / `blocked`; new tasks always start as `todo`.
- `priority`: integer 1–5, higher is more important, default 3.
- `due_date`: optional, stored as `YYYY-MM-DD`. Input accepts a date or ISO-8601 datetime: timezone-aware datetimes convert to UTC then take the date; naive datetimes take the literal date part; empty string / `null` means no due date.
- `estimate_minutes`: optional integer 1–43200 (30 days); `null` / empty string means unestimated (scheduling uses 30 minutes).
- `tags`: string array; a comma-separated string is also accepted. Deduplicated, emptied removed, order preserved; max 40 chars each and max 20 tags.
- `depends_on`: dependent task IDs (same project; multiple allowed). Accepts an integer, an integer array, or a `"1,2"` string; deduplicated; nonexistent or cross-project tasks error; new tasks can only depend on existing tasks, and the public API cannot create self-dependencies (the DB constraint also forbids `task_id = depends_on_id`).
- `completed_at`: set when `status` becomes `done` (kept if already `done`); cleared when leaving `done`.
- `delete_task` is a **hard delete**: the task row is removed (irrecoverable), and all `task_deps` edges with `task_id` or `depends_on_id` equal to it are deleted; returns `{"deleted", "title", "hard_deleted": true, "removed_dependency_edges"}`. Other tasks that depended on it lose that dependency.

> Since `add_task` can only add dependencies from a **new task** to existing tasks and validates existence and same-project, graphs created through the public API are always DAGs; `schedule`'s cycle detection defends against abnormal data such as externally edited databases.

## Tools

`tools/call` returns `content: [{"type": "text", "text": "..."}]`; `schedule` returns Markdown, everything else indented JSON (Chinese not escaped). Tool execution errors return `isError: true` with text starting with `Error:`.

### `add_task(project_id, title, due_date?, priority?=3, estimate_minutes?, depends_on?, tags?)`

Creates a task under the given project and returns the full task object. Validates: project exists; `title` non-empty; `priority` 1–5; `estimate_minutes` 1–43200 (or omitted/`null`); `due_date` valid (or omitted/empty); all `depends_on` tasks exist and belong to the same project.

### `update_task(id, title?, status?, due_date?, priority?, estimate_minutes?)`

- At least one field is required, otherwise an error; missing task errors.
- Editable: `title`, `status`, `due_date`, `priority`, `estimate_minutes`.
- **Clearing fields**: `due_date: null` (or `""`) clears the due date; `estimate_minutes: null` (or `""`) clears the estimate; CLI accepts `--due-date ""` / `--estimate-minutes ""`.
- When `status` becomes `done`, `completed_at` is written; leaving `done` clears it; setting `done` again does not reset `completed_at`.
- Every successful call refreshes `updated_at`.
- Returns the updated task object.

### `delete_task(id)`

Hard-deletes the task and all its dependency edges (see above). Missing task errors; deleting twice errors.

### `list_tasks(project_id?, status?, due_before?, limit?=100)`

- Filters: `project_id` (must exist), `status` (must be valid), `due_before` (keep only tasks with **`due_date < due_before`**; only the supplied value is normalized, date or ISO datetime; `null`/empty means no filter; independent of `--today`/`AGENT_PLANCRAFT_DATE`).
- Ordering: `due_date` ascending (no due last) → `priority` descending → `id` ascending.
- `limit` default 100, range 1–1000.
- Returns `{"tasks": [...], "count": items on this page, "total": total after filters}`. Includes tasks of all statuses (hard delete; no soft-delete records).

### `ready_tasks(project_id?, limit?=20)`

- Returns tasks with **`status = 'todo'` and all dependencies `done`** (`blocked` / `doing` / `done` are not ready; `todo` with no dependencies is ready).
- Ordering: `due_date` ascending (no due last) → `priority` descending → `id` ascending.
- `limit` default 20, range 1–500. Returns `{"tasks": [...], "count": n}`.

### `schedule(project_id?, start_date?, days?=7, minutes_per_day?=120)`

- Scope: omit `project_id` to schedule all projects; only **unfinished** tasks (`todo` / `doing` / `blocked`; `done` excluded); a dependency that is already `done` counts as satisfied.
- `start_date` defaults to today (`--today`/`AGENT_PLANCRAFT_DATE` or system date); `days` 1–60; `minutes_per_day` 1–1440.
- Returns a Markdown string (writes nothing; does not change task dates; recomputed from the current DB on every call).

Rules (heuristic, not optimal):

1. **Topological order**: consider dependency edges among unfinished tasks; Kahn's algorithm with ready-queue key `(due_date or 9999-12-31, -priority, id)` — earlier due first; higher priority first within the same due date; then id ascending.
2. **Cycle detection**: if tasks remain after topological sorting, run Tarjan SCC on the remainder; components of size > 1 (or self-loops) are reported as cycles; tasks in cycles and tasks depending on them (directly or indirectly) are not scheduled and are explained under "dependency problems / unscheduled tasks". No exception is raised.
3. **Daily budget**: place tasks in topological order as whole blocks on the earliest day they fit: starting from "today", find the first day with `remaining minutes >= estimate`; missing estimate = 30 minutes and marked `(default)`. Tasks are not split across days and earlier gaps are not back-filled (no reordering).
4. **Task larger than a day's budget**: if estimate > `minutes_per_day`, it gets its own empty day and exceeds that day's budget (marked `⚠ over daily budget`); once that day is full, subsequent tasks move to the next day; if the current day is still empty it goes there, otherwise the next day.
5. **Does not fit in `days` days**: listed as unscheduled (`exceeds N days × M minute budget`); tasks depending on it are also unscheduled (`prerequisite unscheduled: #…`), so no task is ever scheduled before an unfinished dependency.
6. **Dependency order**: topological order guarantees prerequisites are scheduled earlier or earlier the same day; listed in order within a day, prerequisites first. Each scheduled task lists its dependencies (completed ones marked `(done)`).
7. Scheduled tasks with `due_date < today` are marked `⚠ overdue`.

Markdown structure (example):

```markdown
# Schedule Plan · Thesis · 3 days from 2026-12-24 (120 min/day)

4 scheduled · estimated 330 minutes · 0 unscheduled
(today: 2026-12-24; heuristic schedule: topological order + due/priority + daily minute budget, not optimal)

## 2026-12-24 (Thu) · 90/120 minutes
- 1. **Literature review** (#1 · P4 · 90 min · due 2026-12-26 · tags: thesis, reading)

## 2026-12-25 (Fri) · 90/120 minutes
- 2. **Write outline** (#2 · P3 · 60 min · no due date)
  - depends on: #1 "Literature review"
- 3. **Proposal report** (#3 · P5 · 30 min (default) · no due date)
  - depends on: #1 "Literature review", #2 "Write outline"

## 2026-12-26 (Sat) · 150/120 minutes · ⚠ over budget
- 4. **Data analysis** (#4 · P3 · 150 min · no due date · ⚠ over daily budget)
```

- Every day is listed (even with no tasks: `- (no tasks)`); an empty project prints "no unfinished tasks to schedule."
- With cycles, `## Dependency problems` is printed first and `## Unscheduled tasks` last (with reason, estimate/P/due/tags).
- All calendar days are schedulable (weekends/holidays are not skipped); leading `1.` etc. are global topological sequence numbers.

### `stats(project_id?)`

```json
{
  "project_id": 1,
  "total": 7,
  "by_status": {"todo": 3, "doing": 1, "done": 2, "blocked": 1},
  "overdue": 2,
  "completion_rate": 0.2857,
  "completion_percent": 28.6,
  "today": "2026-12-24"
}
```

- `by_status` always includes all four status keys; `total` is the task count.
- `overdue`: `status != 'done'` and `due_date IS NOT NULL` and **`due_date < today`** (due today is not overdue; completed tasks are not overdue even if past due).
- `completion_rate = done / total` (0–1, rounded to 4 decimals; 0.0 when `total=0`); `completion_percent` is 0–100 (1 decimal).
- Omitting `project_id` counts all projects and returns `project_id: null`; an unknown project errors.

## MCP protocol behavior

- Transport: one JSON-RPC 2.0 message per line (newline-delimited, not `Content-Length` framed).
- Supported: `initialize`, `notifications/initialized` (no response), `tools/list`, `tools/call`, `ping`.
- Notifications (no `id`) are never answered; `initialize` echoes the client `protocolVersion` (default `2024-11-05`), sets `serverInfo.name = "plancraft-lite"`, and declares `tools.listChanged=false`.
- JSON parse failure `-32700` (`id: null`); unknown method `-32601`; malformed `tools/call` `params`/`arguments` `-32602`.
- Unknown tools, missing arguments, invalid types/ranges, missing tasks/projects, invalid dependencies: **tool execution errors** with `isError: true`. Cycles are not tool errors; `schedule` reports them in Markdown.
- Single-threaded line-by-line processing; no JSON-RPC batch, resources, prompts, sampling, or progress/cancel notifications.

## CLI usage

```bash
# Projects (JSON output)
python3 plancraft_lite.py --db ./tasks.sqlite3 add-project "Thesis" --description "Undergraduate thesis"
python3 plancraft_lite.py --db ./tasks.sqlite3 list-projects

# Tasks (JSON output); --depends-on is comma-separated IDs, --tags comma-separated labels
python3 plancraft_lite.py --db ./tasks.sqlite3 add-task 1 "Literature review" \
  --due-date 2026-12-26 --priority 4 --estimate-minutes 90 --tags "thesis,reading"
python3 plancraft_lite.py --db ./tasks.sqlite3 add-task 1 "Write outline" \
  --estimate-minutes 60 --depends-on 1

# List / update / ready (JSON output)
python3 plancraft_lite.py --db ./tasks.sqlite3 list --project-id 1 --status todo --due-before 2026-12-27
python3 plancraft_lite.py --db ./tasks.sqlite3 update 1 --status done
python3 plancraft_lite.py --db ./tasks.sqlite3 update 1 --due-date "" --estimate-minutes ""
python3 plancraft_lite.py --db ./tasks.sqlite3 ready --project-id 1

# Schedule (Markdown output); fix "today" with --today
python3 plancraft_lite.py --db ./tasks.sqlite3 --today 2026-12-24 schedule \
  --project-id 1 --start-date 2026-12-24 --days 7 --minutes-per-day 120

# Stats (JSON output)
python3 plancraft_lite.py --db ./tasks.sqlite3 --today 2026-12-24 stats --project-id 1

# Start the MCP stdio server (AGENT_PLANCRAFT_DB / AGENT_PLANCRAFT_DATE can replace options)
python3 plancraft_lite.py --db ./tasks.sqlite3 serve
```

- Subcommands: `serve` / `add-project` / `add-task` / `list-projects` / `list` / `update` / `ready` / `schedule` / `stats` (`list-projects` is a small CLI convenience; the MCP equivalent is `list_projects`).
- Except for `schedule` (Markdown), successful subcommands print JSON.
- Argument/validation/config errors write `Error: ...` to stderr (argparse usage errors use its own format), exit code 2, empty stdout.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Current local result: **14 tests, OK** (0 failures; also passes under `-W error::ResourceWarning`). Coverage:

- Project create/list/validation
- Task CRUD: defaults, field normalization (timezone due_date, empty-string clearing, tags/depends_on string input), all validation errors, `update_task` `completed_at` lifecycle (set on done / kept / cleared / reset), hard delete and dependency-edge cleanup
- List filters/sorting/limit/due_before (strict less-than, timezone normalization) and page count/total
- Dependencies and cycles: `ready_tasks` requires all dependencies done, status filtering, due/priority/id ordering, limit, project filter; after injecting a cycle externally `schedule` reports the cycle without crashing, affected tasks are not scheduled, deleting a task breaks the cycle
- `schedule`: topological order (dependencies never later), due/priority queue order, daily budget bin packing, across days, over-budget task on its own day marked over budget, insufficient budget and dependency cascade unscheduled, default 30 minutes, empty project, done excluded / blocked included, overdue markers, cross-project scheduling
- `stats`: total/per-status/overdue (due today not overdue, done not overdue)/completion rate/percent/empty project/project filter/date injection changing overdue boundary
- Real subprocess MCP: `initialize → notifications/initialized → tools/list → add_project → add_task → ready_tasks → schedule → update_task → list_tasks → stats → delete_task → error isError → ping`, including unknown tools, unknown methods, bad JSON, invalid params then still usable, empty stderr; env default paths + bad `--today` startup failure
- CLI: 9 subcommands, `--db`/`--today` before and after, `AGENT_PLANCRAFT_DB` / `AGENT_PLANCRAFT_DATE`, `--today` overriding env date, default `.plancraft` paths, Markdown schedule, error exit code 2 with empty stdout

## Known limitations and risks

- **No calendar integration**: does not write iCalendar/CalDAV or read external calendars (another plugin's job); no Web UI, no pomodoro/timer/notifications, no automatic rescheduling or background recalculation; schedule results are not persisted.
- **Scheduling is heuristic** (not optimal or proof of feasibility): topological + single-queue priority (due/priority/id) + sequential first-fit daily minute budget. Tasks are not split (one task lands on one day), earlier gaps are not back-filled, no backtracking/load balancing; all calendar days are schedulable (weekends/holidays not skipped); ignores task parallelism, personal availability, buffers, or external deadline feasibility (only order, no guarantee of finishing before due); priority is only compared among "currently available tasks"; a task over one day's budget gets its own day and may exceed the budget; tasks that do not fit in `days` and their dependents go to the unscheduled list; the default 30 minutes is only a placeholder estimate.
- **Dependency model**: `depends_on` can only be set when creating a task; there is no API to change dependencies afterwards; dependencies must be in the same project; `ready_tasks` only treats `todo` as ready (`blocked` does not appear even if all dependencies are done — update it to `todo` first); `schedule` includes `blocked` tasks; the public API never creates cycles, cycle detection targets externally edited databases; tasks in cycles and their dependents are not scheduled; no cross-project dependencies.
- **Delete is hard delete**: irreversible, no recycle bin/audit history; deleting removes all related dependency edges (tasks depending on it stop waiting); no API to delete/modify projects, move tasks to another project, or edit/append tags; no task search or custom sorting.
- **Dates and time**: `due_date` is date-only (no time of day); timezone-aware datetimes convert to a UTC date (may differ by one day from local date); default "today" is the host system date (server timezone) — pass `--today` explicitly across timezones; `--today` only affects `stats` overdue and `schedule` default start/overdue markers (not `list_tasks` `due_before`), and does not affect `created_at`/`updated_at`/`completed_at` (real UTC second precision, may be equal within the same second); overdue is strictly `due_date < today`.
- **Scale and concurrency**: SQLite WAL is not enabled, only 5s `busy_timeout`; MCP is single-threaded; no pagination cursor (`list_tasks` has only limit + total); scheduling recomputes all unfinished tasks in memory each time (O(V+E) topo + cycle detection; Tarjan is recursive, extremely large DAGs may hit Python recursion limits); plaintext database storage.
- **MCP scope**: only tools and `ping`; newline-delimited framing, no batch requests, `initialize` echoes the client version; `schedule` returns text without structured pagination; no resources/prompts.
- **Platform support**: verified locally on Python 3.15.2; Python 3.9+ is declared and exercised in CI (3.9, 3.12, 3.13). Other versions/platforms were not tested locally.

## Credits

- Inspiration: [rallegretti/PlanCraft](https://github.com/rallegretti/PlanCraft) (project planning and scheduling + MCP). Independent Python implementation; no Rust source code or README text copied.
- License: [MIT](LICENSE)
