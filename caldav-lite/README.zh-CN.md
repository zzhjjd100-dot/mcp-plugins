# caldav-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

**解决什么问题：** 让 Agent 安全地读日历和任务——只读 CalDAV / 本地 ICS 事件与 VTODO，支持简单 RRULE 展开；从不写入或修改日历数据。

**快速开始：** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/caldav-lite && python3 caldav_lite.py --help`

一个给 AI agent 用的**只读 CalDAV / 本地 ICS 日历与任务 MCP 插件**（精简版）：按配置读取 CalDAV 日历集合（`REPORT calendar-query`）或本地 `.ics` 文件，提供日历列表、事件查询（含简单 RRULE 展开）和 VTODO 任务查询；同时带 CLI。**只用 Python 3 标准库，零第三方依赖；不写、不新建、不修改、不删除任何日历数据。**

> 灵感来源：[langmail/caldav-mcp](https://github.com/langmail/caldav-mcp) 的"CalDAV 接日历/任务 + MCP"思路。本项目是独立的 Python 实现，**未复制其 TypeScript 源代码或 README 文字**。

属于 [mcp-plugins](../README.md) 合集。· [English README](README.md)

## 功能

- 配置：JSON 文件（`--config` / `AGENT_CALDAV_CONFIG`，默认 `./.caldav/config.json`），支持两类日历：
  - **CalDAV**：`{"name", "url", "username", "password" | "password_env"}`（直接配置日历集合 URL，不做自动发现）；
  - **本地 ICS**：`{"name", "ics": "/path/file.ics"}`（相对路径相对配置文件所在目录解析）。
- `list_calendars()`：列出名称、类型（`caldav`/`ics`）、脱敏 URL（或 ICS 路径）、认证模式；不返回用户名/密码/令牌。
- `list_events(calendar?, start?, end?, limit?)`：默认 `start=今天 00:00 UTC`、`end=start+7 天`（今天可用 `--today` / `AGENT_CALDAV_DATE` 注入）。CalDAV 用只读 `REPORT calendar-query`（VEVENT + `time-range`，HTTP Basic，超时与响应大小上限）；本地 ICS 直接解析。输出 `uid`、`summary`、`start`、`end`、`all_day`、`location`、`description`、`calendar`。
- 简单 RRULE 展开：`FREQ=DAILY/WEEKLY/MONTHLY` + `INTERVAL`、`COUNT`、`UNTIL`、`BYDAY`、`WKST`；其余复杂规则只保留 DTSTART 那一次（详见下文）。
- `list_tasks(calendar?, due_before?, status?, limit?)`：VTODO（`uid`、`summary`、`due`、`status`、`description`、`calendar`）；CalDAV 用 VTODO `calendar-query`；**默认只列未完成（`STATUS != COMPLETED`）**，`status="ALL"` 列全部。
- 单源失败隔离：任何一个日历读取失败（网络错误、401/404/500、超时、超大小、坏 XML、缺环境变量、ICS 文件缺失）都不会让整个调用失败，错误进入返回值的 `errors` 列表。
- MCP stdio（换行分隔 JSON-RPC 2.0）：`initialize`、`notifications/initialized`、`tools/list`、`tools/call`、`ping`；stdout 只输出 JSON-RPC；工具执行错误 `isError: true`。
- CLI：`serve` / `calendars` / `events` / `tasks`（`events`/`tasks` 支持 `--ics PATH` 直接读本地 ICS，绕过配置文件；`--today` 注入今天）。
- **严格只读**：CalDAV 只发送 `REPORT` 请求，不发送 PUT/DELETE/POST/MKCALENDAR；不打印密码或 `Authorization` 头。

## 文件

| 文件 | 说明 |
| --- | --- |
| `caldav_lite.py` | 全部实现（配置、ICS 解析、RRULE 展开、CalDAV REPORT、MCP 服务、CLI） |
| `tests/test_caldav.py` | 20 个 unittest（本地 ICS 夹具 + 本地 `127.0.0.1` 模拟 CalDAV 服务器，不访问外网） |
| `config.example.json` | 可直接运行的示例配置（指向同目录 `example.ics`） |
| `example.ics` | 示例本地日历（含 RRULE、全天事件、VEVENT 与 VTODO） |
| `README.md` | 英文 README |
| `README.zh-CN.md` | 中文 README（本文件） |
| `LICENSE` | MIT |
| `pyproject.toml` | Python 打包元数据（控制台命令 `caldav-lite`） |
| `Dockerfile` | 最小 stdio 容器镜像（带 MCP Registry OCI 归属标签） |
| `server.json` | MCP Registry 清单（已发布：`io.github.zzhjjd100-dot/caldav-lite`，通过 GHCR OCI 镜像） |
| `.gitignore` | 忽略缓存与本地配置/数据 |

## 环境要求

- Python 3.9+（仅标准库：`urllib`、`xml.etree.ElementTree`、`zoneinfo`、`json`、`base64` 等）。
- 本地验证环境：Python 3.15.2；CI 测试 Python 3.9、3.12、3.13。
- TZID 解析依赖系统 IANA 时区数据（`zoneinfo`）。若系统没有时区数据，TZID 会按"未知时区 → 浮动/UTC"降级处理（见时间精度说明）。

## 安装

无需 `pip install` 即可从仓库运行：

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/caldav-lite
python3 caldav_lite.py --help
```

（可选）`chmod +x caldav_lite.py`。

（可选）从本地目录安装为命令：

```bash
python3 -m pip install .
caldav-lite --help
```

已发布到官方 MCP Registry：`io.github.zzhjjd100-dot/caldav-lite`（OCI 镜像 `ghcr.io/zzhjjd100-dot/caldav-lite:0.1.0`）。

## 配置

配置路径解析顺序：`--config PATH` → 环境变量 `AGENT_CALDAV_CONFIG` → `./.caldav/config.json`。`--config` 可写在子命令前或后（写在子命令后时优先）。**配置文件必须存在且合法**，否则启动失败（CLI 退出码 2，MCP 启动失败写 stderr），避免静默无日历。`--today`、`--timeout` 为全局参数（`--today` 子命令后也可写）。

### JSON 示例（含两类日历）

```json
{
  "calendars": [
    {
      "name": "工作",
      "url": "https://cal.example.com/dav/calendars/me/work/",
      "username": "alice",
      "password_env": "WORK_CALDAV_PASSWORD"
    },
    {
      "name": "个人",
      "url": "https://cal.example.com/dav/calendars/me/personal/",
      "username": "alice",
      "password": "not-recommended-plaintext"
    },
    {
      "name": "本地课表",
      "ics": "timetable.ics"
    }
  ]
}
```

- 顶层也可以直接是数组 `[ {...}, {...} ]`；空数组允许（没有日历）。
- 每个条目必须有唯一的 `name`（非空字符串；重名报错），并且 **`url` 与 `ics` 必须恰好提供一个**。
- `url`：只接受 `http`/`https` 且带主机名、不含空白；应直接填**日历集合 URL**（通常以 `/` 结尾），不做 principal/home-set 自动发现。
- `username` 可选；配置了 `username` 就必须提供 `password` 或 `password_env` 之一（都没有会在配置校验时报错）；`password` 必须是非空字符串（**空字符串报配置错误，不是单源错误**）；`password_env` 必须是非空环境变量名（空白串报配置错误）；`password` 与 `password_env` 同时出现报错；没有 `username` 却给了密码字段也报错。
- `password_env`：环境变量名；**推荐用这种方式**，避免把密码写进配置文件。配置里的变量名非法（空/空白/非字符串）是配置错误；只是该环境变量未设置或为空时不会阻止启动，该日历在读取时作为单源错误返回（`password_env XXX is not set`）。
- `password`：直接写明文密码（方便本地测试，不推荐用于真实凭据）。
- `ics`：本地 ICS 路径；相对路径相对**配置文件所在目录**解析，`~` 会展开。文件不存在或读取失败是单源错误（`list_calendars` 仍能列出）。
- 配置文件上限 1 MB、必须是 UTF-8；`list_calendars` 输出的 URL 会脱敏：**仅当 URL 本身内嵌用户信息**（`scheme://user:pass@host/...`）时才把用户信息替换为 `***@`（普通 `https://host/path` 不会凭空出现 `***@`；配置里单独的 `username` 字段不会进入 URL），查询参数值替换为 `***`，去掉 fragment，保留主机、端口、路径和参数名；**不会输出用户名、密码或令牌**。

### 仓库内可直接运行的示例

`config.example.json` + `example.ics` 已随仓库提供（只含本地 ICS，无凭据、无网络）：

```bash
python3 caldav_lite.py --config ./config.example.json calendars
python3 caldav_lite.py --config ./config.example.json --today 2026-12-24 events
python3 caldav_lite.py --config ./config.example.json --today 2026-12-24 tasks
```

输出：`calendars` 1 个（本地示例）；`events` 3 条（每日站会、项目演示日、每周复盘）；`tasks` 1 条（`提交周报`；`--all` 时才包含已完成的示例任务）。正式使用时把配置复制为 `.caldav/config.json`（或任意路径）并替换成自己的日历。

## MCP 配置示例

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

- 这段配置**照抄即可启动**：`config.example.json` 已随仓库提供（指向同目录 `example.ics`，无凭据、不联网）。需要固定"今天"时可在 `"serve"` 前加 `"--today", "2026-12-24"`，或用 `env` 设置 `AGENT_CALDAV_DATE`。
- 正式使用：把你的配置放到 `./.caldav/config.json`（或改 `--config` 路径），把 CalDAV 密码放进 `env`（例如 `"WORK_CALDAV_PASSWORD": "..."`），并在配置里写 `"password_env": "WORK_CALDAV_PASSWORD"`；**不要把真实密码写进 README 或提交到仓库**。
- `command` 建议写 `python3` 的绝对路径；脚本与 `--config` 也建议绝对路径。
- 本地 stdio，不监听端口、不需要鉴权；只读取本地 ICS 与配置里的 CalDAV URL，不访问其它网络资源；工具是否自动调用由 MCP 宿主决定。

## 工具表

`tools/call` 返回 `content: [{"type": "text", "text": "<JSON>"}]`（带缩进、中文不转义）。工具执行错误（参数非法、未知日历、配置错误等）返回 `isError: true`，文本以 `Error:` 开头。单源抓取/解析失败**不是**工具错误，而是结果里的 `errors`。

### `list_calendars()`

无参数。返回：

```json
{
  "calendars": [
    {"name": "工作", "type": "caldav", "url": "https://cal.example.com/dav/calendars/me/work/", "ics": null, "auth": "basic"},
    {"name": "本地课表", "type": "ics", "url": null, "ics": "/abs/path/timetable.ics", "auth": null}
  ],
  "count": 2
}
```

- `type` 为 `caldav` 或 `ics`；`auth` 对 CalDAV 为 `basic`（配置了 username）或 `none`（匿名），ICS 为 `null`。
- 不发起网络请求（只看配置）。

### `list_events(calendar?, start?, end?, limit?)`

- `calendar`：省略 = 所有日历；否则按配置名精确匹配（大小写不敏感的回退匹配也支持）；找不到报错。
- `start`：范围起点（包含），`YYYY-MM-DD`（按 00:00:00 UTC）或 ISO-8601 日期时间（带时区先换算 UTC，无时区按 UTC）。省略 = 今天 00:00:00 UTC。
- `end`：范围终点（**不包含**，半开区间 `[start, end)`），格式同上。省略 = `start + 7 天`。`end <= start` 报错。
- `limit`：默认 100，范围 1–500。
- 返回：

```json
{
  "events": [
    {
      "uid": "work-sync",
      "summary": "Team Sync",
      "start": "2026-12-24T10:00:00Z",
      "end": "2026-12-24T11:00:00Z",
      "all_day": false,
      "location": "Room A",
      "description": "Sync notes",
      "calendar": "工作"
    }
  ],
  "count": 1,
  "total": 1,
  "truncated": false,
  "start": "2026-12-24T00:00:00Z",
  "end": "2026-12-31T00:00:00Z",
  "today": "2026-12-24",
  "errors": []
}
```

- 重叠判定：`事件开始 < end` 且 `事件结束 > start`；零时长事件在 `start <= 时间 < end` 时包含。事件实际开始时间可早于 `start`（只要与范围重叠）。
- 排序：按开始时间升序 → `calendar` → `uid` → `summary`；`total` 是截断前的总数，`truncated = total > count`。
- 单源失败示例：`{"calendar": "工作", "error": "HTTP 401 Unauthorized"}`。
- 全天事件输出 `start`/`end` 为 `YYYY-MM-DD`（`end` 为不包含的次日，遵循 RFC 5545；缺 `DTEND` 时为开始 + 1 天），`all_day: true`。
- 定时事件输出统一 UTC `YYYY-MM-DDTHH:MM:SSZ`。
- `description` 是去除 ICS 转义、折叠为单行并截断到 300 字符的摘要（不是完整正文）；`summary` ≤300、`location` ≤200，超长加 `…`。

### `list_tasks(calendar?, due_before?, status?, limit?)`

- `calendar`：同 `list_events`。
- **默认只列未完成**：不传 `status` 时排除 `STATUS == COMPLETED` 的任务（`NEEDS-ACTION` / `IN-PROCESS` / `CANCELLED` / 未写 STATUS 的都会返回；未写 STATUS 归一化为 `NEEDS-ACTION`）。
- `status`：`"ALL"` 或 `"*"` = 所有状态；其它非空字符串 = 精确过滤（大小写不敏感，如 `COMPLETED`、`IN-PROCESS`、`NEEDS-ACTION`、`CANCELLED`）。
- `due_before`：只保留 `due < due_before` 的任务（严格小于；`YYYY-MM-DD` 按 00:00:00 UTC；**此时没有 DUE 的任务会被排除**）。省略时包含无截止任务。`due` 为无时区的 DATE 时按当天 00:00 UTC 比较。
- `limit`：默认 100，范围 1–500。
- 返回：

```json
{
  "tasks": [
    {
      "uid": "todo-1",
      "summary": "提交周报",
      "due": "2026-12-25T10:00:00Z",
      "status": "NEEDS-ACTION",
      "description": "写周报",
      "calendar": "任务清单"
    }
  ],
  "count": 1,
  "total": 1,
  "truncated": false,
  "due_before": null,
  "status_filter": "NOT_COMPLETED",
  "today": "2026-12-24",
  "errors": []
}
```

- 未写 `DUE` 的任务 `due` 为 `null`；`DUE;VALUE=DATE` 任务输出 `YYYY-MM-DD`，定时任务输出 UTC `Z`。
- 排序：`due` 升序（无截止排最后）→ `calendar` → `uid` → `summary`。
- `status_filter` 为 `NOT_COMPLETED`（默认）、`ALL`，或你传入状态的大写形式（例如传入 `in-process` 输出 `IN-PROCESS`）；不知道的状态字符串不会报错，只是匹配不到任务。
- `description` 摘要规则同事件（≤300 字符）。
- VTODO 的 `RRULE` 不展开（只输出该 VTODO 本身一次）；VTODO 的 `DTSTART`、`PERCENT-COMPLETE`、`PRIORITY`、`CATEGORIES` 等忽略。

## 时间与精度

- 所有输入/输出时间以 **UTC** 表示（`start`/`end`/`due`/`due_before` 带 `Z`；全天/日期值用 `YYYY-MM-DD`）。不支持指定输出时区。
- `YYYY-MM-DD` 作为范围边界或 `due_before` 时按当天 **00:00:00 UTC**。
- `--today YYYY-MM-DD` / `AGENT_CALDAV_DATE`（默认系统日期）只影响 `list_events` 的默认 `start`（及默认 `end`）和结果里的 `today`；不影响显式传入的 `start`/`end`/`due_before`，也不影响已存储的时间。
- ICS 时间处理：
  - 带 `Z`：UTC，直接换算输出。
  - 带 `TZID`：用 `zoneinfo` 载入 IANA 时区（如 `Asia/Shanghai`），在对应日期取正确偏移（跨夏令时日期按各次发生日计算）；常见 Windows 时区名有小型内置映射（`China Standard Time` → `Asia/Shanghai`、`Eastern Standard Time` → `America/New_York` 等）。**未知 TZID 会退化为按浮动/UTC 处理**。
  - 浮动时间（无 `Z`、无 `TZID`）：**按 UTC 解释**用于筛选和输出（不做服务器本地时区换算）。
  - 这是精度限制：浮动时间和未知 TZID 可能与真实本地时间有偏差；需要精确时请使用带 `Z` 或标准 IANA `TZID` 的数据。

## RRULE 支持范围

展开发生在本地（CalDAV 返回的主事件和本地 ICS 都按同一套逻辑处理），只输出与查询范围 `[start, end)` 重叠的发生。

| 规则 | 支持情况 |
| --- | --- |
| `FREQ=DAILY` | 支持；`INTERVAL`、`COUNT`、`UNTIL`、`BYDAY`（按星期几过滤） |
| `FREQ=WEEKLY` | 支持；`INTERVAL`、`COUNT`、`UNTIL`、`BYDAY`（一周内多天，按 `WKST` 排列，默认 `MO`） |
| `FREQ=MONTHLY` | 支持；`INTERVAL`、`COUNT`、`UNTIL`、`BYDAY`（如 `2MO` 第二个周一、`-1FR` 最后一个周五；不带序号表示当月所有该星期几；无 `BYDAY` 时按 DTSTART 的日号，月份没有该日则跳过，如 31 日跳过 2 月/4 月） |
| `INTERVAL` | 正整数，默认 1 |
| `COUNT` | 正整数，包含 DTSTART 开始计数 |
| `UNTIL` | 包含边界；日期或 UTC 日期时间；范围检查用 UTC（全天事件按日期比较，定时事件若 UNTIL 为纯日期则视为当天 23:59:59 UTC） |
| `WKST` | 支持（仅影响 WEEKLY 的周起始） |
| `FREQ=YEARLY/HOURLY/MINUTELY/SECONDLY` | **不展开**：只保留 DTSTART 那一次 |
| 其它 `BY*`（`BYMONTH`、`BYMONTHDAY`、`BYSETPOS`、`BYHOUR`、`BYMINUTE`、`BYSECOND`、`BYWEEKNO`、`BYYEARDAY`）或非法参数（如 `COUNT=0`、`INTERVAL=0`、`BYDAY=0MO`、DAILY/WEEKLY 带序号的 BYDAY） | **不展开**：只保留 DTSTART 那一次 |
| `EXDATE` / `RDATE` / `RECURRENCE-ID` 覆盖 | 不支持：`RECURRENCE-ID` 组件被跳过（不覆盖主事件），`EXDATE`/`RDATE` 被忽略 |
| VTODO 的 `RRULE` | 不展开 |

- 每次展开最多迭代 20000 步（安全上限）；非常久远的无限重复规则（如 1970 年开始的每日事件查询 2026 年之后）可能因上限而不完整。
- 单次重复事件的持续时长沿用主事件：全天按天数（`DTEND` 差值，缺省 1 天）；定时事件先把 `DTSTART` 与 `DTEND` 各自换算到 UTC 再求时长差（支持 `TZID` / `Z` / 浮动时间混合），无 `DTEND` 时用 `DURATION`（都没有则零时长）；每次展开发生的结束时间 = 该次发生的 UTC 开始时间 + 该时长（不按原时区重新套墙钟时长）。

## CalDAV 请求行为

- 对配置的日历集合 URL 发送 `REPORT`，请求头：`Depth: 1`、`Content-Type: application/xml; charset=utf-8`、`User-Agent: CalDAVLite/0.1.0 ...`、`Accept: application/xml, text/xml`；配置了 `username` 时加 `Authorization: Basic ...`（HTTP Basic）。
- 事件查询体：`calendar-query`，`comp-filter VCALENDAR > VEVENT` + `time-range start="...Z" end="...Z"`（时间范围用 UTC 基本格式 `YYYYMMDDTHHMMSSZ`，取自本次 `[start, end)`）。
- 任务查询体：`calendar-query`，`comp-filter VCALENDAR > VTODO`（**不带 time-range**，取回该集合全部 VTODO 后在本地做状态/截止过滤）。
- 只发送 `REPORT`；不发送任何写方法；不做 `PROPFIND`/自动发现。
- 响应：接受 HTTP 200 或 207；解析 207 Multi-Status，遍历 `response/propstat`，跳过 status 非 200 的 propstat，读取 `calendar-data` 中的 ICS 并本地解析。同一日历多个资源/多个组件会合并；每个资源单独解析（`RECURRENCE-ID` 跳过）。
- 超时：默认 15 秒，`--timeout` 或 `AGENT_CALDAV_TIMEOUT` 可调（0–120 秒，不含 0）；按日历串行请求，慢源最多占用一次超时。
- 响应大小上限：5 MB（原始响应字节数超限 → 该日历报错 `response too large (> ... bytes)`）；本地 ICS 文件上限 10 MB。
- 错误：HTTP 状态错误（如 `HTTP 401 Unauthorized`、`HTTP 404 Not Found`、`HTTP 500 Internal Server Error`）、超时（`request timed out`）、坏 XML（`invalid CalDAV XML response: ...`）、根元素不对（`unexpected CalDAV response root <...>`）等，都作为该日历的 `errors` 项返回，不影响其它日历。

## MCP 协议行为

- 传输：每行一条 JSON-RPC 2.0 消息（newline-delimited，不是 `Content-Length` 分帧）。
- 支持：`initialize`、`notifications/initialized`（无响应）、`tools/list`、`tools/call`、`ping`。
- 通知（无 `id`）一律不回复；`initialize` 回显客户端 `protocolVersion`（缺省 `2024-11-05`），`serverInfo.name = "caldav-lite"`，声明 `tools.listChanged=false`。
- JSON 解析失败 `-32700`（`id: null`）；未知方法 `-32601`；`tools/call` 的 `params`/`arguments` 结构错误 `-32602`。
- 未知工具、缺参、参数类型/范围非法、未知日历、配置/日期非法：作为**工具执行错误**返回 `isError: true`。单源日历失败只在 `errors` 中。
- 单线程逐行处理；不支持 JSON-RPC 批量、resources、prompts、sampling、进度/取消通知。

## CLI 用法

```bash
# 列出配置里的日历（JSON；用仓库自带示例可直接运行）
python3 caldav_lite.py --config ./config.example.json calendars

# 查询事件（JSON）；--today 注入"今天"（固定默认范围 2026-12-24 ~ 2026-12-31）
python3 caldav_lite.py --config ./config.example.json --today 2026-12-24 events
python3 caldav_lite.py --config ./config.example.json events \
  --start 2026-12-24 --end 2026-12-31 --limit 50

# 查询任务（JSON）；默认不含 COMPLETED，--all 或 --status ALL 列全部
python3 caldav_lite.py --config ./config.example.json tasks
python3 caldav_lite.py --config ./config.example.json tasks --all

# 不写配置，直接读本地 ICS（日历名 = ICS 文件名；不加载 --config）
python3 caldav_lite.py events --ics ./example.ics --today 2026-12-24 --limit 20
python3 caldav_lite.py tasks --ics ./example.ics --all

# 使用真实 CalDAV 配置（密码放环境变量，不写进命令行）
WORK_CALDAV_PASSWORD=... python3 caldav_lite.py --config ./.caldav/config.json \
  --today 2026-12-24 events --calendar 工作 --start 2026-12-24 --end 2026-12-31
WORK_CALDAV_PASSWORD=... python3 caldav_lite.py --config ./.caldav/config.json \
  tasks --calendar 工作 --due-before 2026-12-26 --status NEEDS-ACTION

# 启动 MCP stdio 服务
python3 caldav_lite.py --config ./config.example.json serve
```

- 子命令：`serve` / `calendars` / `events` / `tasks`。
- 除 `serve` 外均输出 JSON（带缩进）；`events` / `tasks` 的单源错误在 JSON 的 `errors` 里，命令仍退出 0；`--ics` 指定的文件不存在也作为该日历错误返回（exit 0）。`--ics ""`、配置缺失/损坏、未知日历、非法日期/limit、`--all` 与 `--status` 同时使用等是参数错误，退出码 2。
- `--config` / `--today` 可写在子命令前或后（写在子命令后时优先）；`--timeout` 为全局参数。
- 参数/校验/配置错误：stderr 输出 `Error: ...`（argparse 用法错误除外），退出码 2，stdout 为空。
- `events --ics PATH` / `tasks --ics PATH` 会完全绕过 `--config`（即使默认配置不存在也不报错）；此时日历名为该 ICS 文件名（basename），`--calendar` 只能匹配这个名称。

## 测试

```bash
cd caldav-lite
python3 -m unittest discover -s tests -v
```

当前结果：**20 tests, OK**（0 失败；`-W error::ResourceWarning` 下同样通过）。测试全部使用本地 ICS 夹具和 `127.0.0.1` 临时端口上的模拟 CalDAV HTTP 服务器，**不访问外网**。覆盖：

- ICS 解析：折叠行（空格/制表符续行）、转义（`\n` `\,` `\;` `\\`）、UTC `Z`、浮动时间、IANA TZID（`Asia/Shanghai`）、Windows TZID、未知 TZID 退化、全天事件与 `DURATION`、零时长、范围重叠与边界（结束正好在起点排除、起点等于终点包含、终点边界排除）
- RRULE：DAILY（COUNT / INTERVAL+UNTIL）、WEEKLY（BYDAY+COUNT、INTERVAL+BYDAY）、MONTHLY（BYDAY 序号、31 日跳月）、全天重复、不支持规则只保留 DTSTART、解析器支持/不支持矩阵、VTODO 不展开
- 混合时间表示下的时长与重复：TZID→Z、Z→TZID、浮动→TZID、TZID→浮动、浮动↔Z 的 DTSTART/DTEND 先统一 UTC 求时长；TZID/Z/浮动混合的重复事件每次结束 = 该次开始 UTC + 时长；America/New_York 跨夏令时重复事件
- 配置：脱敏（URL 内嵌用户信息/查询值/密码/用户名不出现；普通 URL 不出现 `***@`）、两类日历（`{"calendars": [...]}` 与顶层数组）、相对 ICS 路径解析、全部校验错误（含空 `password`、空 `password_env`）、缺失 `password_env` 环境变量作为单源错误
- 本地 ICS 应用：`list_events` 默认窗口/`--today` 注入/显式范围/limit/total/truncated/排序/单源失败/未知日历/参数错误；`list_tasks` 默认排除 COMPLETED、`ALL`/精确状态过滤、`due_before` 严格小于与无截止排除、排序、limit、单源失败
- 本地模拟 CalDAV 服务器：`REPORT` 方法、`Depth: 1`、请求体为 `calendar-query`（VEVENT + `time-range` / VTODO）、HTTP Basic 头正确、207 Multi-Status（含 404 propstat 与 href-only 响应）、单源失败不影响其它源、401/404/500 错误码、密码错误、坏 XML、非 multistatus 根元素、超时、响应大小上限、匿名单无 Authorization 头、输出不泄露密码/Authorization
- MCP 子进程：`initialize → notifications/initialized → tools/list → list_calendars/list_events/list_tasks → isError → ping`，含未知日历、坏日期、limit 0、未知工具、未知方法、坏 JSON、非法 params 后继续可用、stderr 为空；默认配置路径 + `AGENT_CALDAV_DATE`；缺失配置/坏 `--today` 启动失败
- CLI：`calendars`/`events`/`tasks`、`--config`/`--today` 前置与后置、环境变量 `AGENT_CALDAV_CONFIG`/`AGENT_CALDAV_DATE`、`--ics` 绕过配置、`--all`、`--status`、`--due-before`、错误退出码 2 且 stdout 为空

## 已知限制与风险

- **只读**：不创建/修改/删除日历或任务，不发邀请、不回写，不实现任何写方法；没有本地缓存/数据库。
- **协议范围**：只支持直接配置日历集合 URL + HTTP Basic；不做完整 CalDAV 自动发现（principal、calendar-home-set、PROPFIND）、不支持 OAuth/Bearer、Digest/NTLM、客户端证书、自定义 CA 或显式代理配置（仅 `urllib` 默认行为，可读环境代理变量）；不支持 `sync-collection`/ETag 增量同步，每次查询都重新 `REPORT`；不支持把远程 ICS 订阅 URL 当本地 ICS 用。
- **CalDAV 查询**：事件用服务端 `time-range` + 本地二次过滤；任务查询不带 time-range，会拉取整个集合的全部 VTODO 再本地过滤（任务很多时响应可能超过 5 MB 上限而整源报错）；单日历串行请求，慢源会阻塞到超时；无重试；同一日历的多资源合并后按事件/任务排序，不做跨日历去重。
- **ICS 支持是子集**：不读 `VALARM`（无提醒/闹钟）、`ATTENDEE`/`ORGANIZER`、附件、`CATEGORIES`、`GEO`、`URL`、`CLASS`、`TRANSP`、`RRULE` 之外的大部分属性；不处理带组前缀的属性名（如 `item1.SUMMARY`）；`RECURRENCE-ID` 覆盖组件被跳过（不合并修改后的单次实例）；`EXDATE`/`RDATE` 被忽略；无 `DTSTART` 的 VEVENT 被跳过；没有 `DTEND` 且无 `DURATION` 的定时事件视为零时长；`DUE` 无效的 VTODO 视为无截止；VTODO 只按 `DUE` 过滤/排序（忽略 `DTSTART`、`COMPLETED` 时间、`PERCENT-COMPLETE` 等）；同一资源里多个 VCALENDAR/组件会合并，不保留 `VTIMEZONE` 的本地定义（TZID 走 `zoneinfo`/内置映射，未知回退 UTC）。
- **时区精度**：浮动时间与未知 TZID 一律按 UTC 解释（可能与真实本地时间不同）；Windows 时区名只映射了常见若干项；输出只有 UTC，不按用户本地时区渲染；全天的范围/截止按 UTC 00:00 边界。
- **RRULE 范围**：仅 DAILY/WEEKLY/MONTHLY + INTERVAL/COUNT/UNTIL/BYDAY/WKST；其它 FREQ 或任何额外 `BY*` 规则只保留 DTSTART 一次；不支持 `EXDATE`/`RDATE`/`RECURRENCE-ID`；每次展开最多 20000 步，超长历史无限规则可能不完整；COUNT/UNTIL 语义按常见实现近似（`UNTIL` 含边界）。
- **配置与凭据**：`password` 明文写在配置里是允许但不推荐的；推荐 `password_env`。`password_env` 指向的环境变量未设置/为空是单源错误而非启动失败；配置缺失/JSON 错/字段非法/重名/`username` 缺密码/`password` 为空字符串/`password_env` 为空/`password` 与 `password_env` 并存等导致启动失败。密码/Authorization 头不会出现在输出里，但 HTTP Basic 走明文 HTTP 时（非 https）在网络层不加密——请用 https 或仅访问本机/可信网络。配置文件与日志由使用者自行保护；不要提交 `.caldav/` 或真实凭据到仓库（`.gitignore` 已忽略 `.caldav/`）；`list_calendars` 的 URL 脱敏**仅**对 URL 内嵌用户信息替换为 `***@`、查询参数值替换为 `***`，保留主机/路径/参数名，路径本身可能含账号或日历 ID。
- **MCP 范围**：只有 tools 与 ping；换行分隔帧、无批量请求、`initialize` 直接回显客户端版本；查询结果全部在一次响应里返回，只有 `limit`/`truncated` 没有游标分页。
- **测试与示例**：`config.example.json` 只含本地示例日历，不含真实凭据；示例日期固定为 2026-12-24 附近，查询时请配合 `--today 2026-12-24` 或显式 `--start/--end`。测试使用模拟服务器，不等同真实 CalDAV 服务（不同服务端对 REPORT 的细节差异未覆盖）。
- **Python 版本与平台**：本地在 Python 3.15.2 上实测；声明支持 Python 3.9+，CI 覆盖 3.9、3.12、3.13；其它版本和平台未逐一验证。
