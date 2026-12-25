# plancraft-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

**解决什么问题：** 给 Agent 一个本地项目/任务排期器——SQLite 存项目、任务和依赖 DAG；查就绪任务、生成启发式 Markdown 排期、看逾期与完成率统计。

**快速开始：** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/plancraft-lite && python3 plancraft_lite.py --help`

一个给 AI agent 用的**本地任务与排期 MCP 插件**（精简版）：SQLite 存项目、任务、多依赖 DAG；提供就绪任务查询、依赖感知的启发式排期（输出可读 Markdown）、逾期/完成率统计；同时带 CLI。**只用 Python 3 标准库，零第三方依赖。**

> 灵感来源：[rallegretti/PlanCraft](https://github.com/rallegretti/PlanCraft) 的"项目规划与排期 + MCP"思路。本项目是独立的 Python 实现，**未复制其 Rust 源代码或 README 文字**。

属于 [mcp-plugins](../README.md) 合集。· [English README](README.md)

## 功能

- 本地 SQLite 三张表：`projects`、`tasks`、`task_deps`（多对多依赖，DAG）。
- 任务字段：`id`、`project_id`、`title`、`status`（`todo` / `doing` / `done` / `blocked`）、`priority` 1–5（默认 3）、`due_date`（`YYYY-MM-DD`）、`estimate_minutes`、`tags`、`created_at`、`updated_at`、`completed_at`。
- MCP 工具（9 个）：`add_project`、`list_projects`、`add_task`、`update_task`、`delete_task`、`list_tasks`、`ready_tasks`、`schedule`、`stats`。
- `ready_tasks`：只返回 `todo` 且所有依赖都已 `done` 的任务，按截止日（无截止排最后）→ 优先级高→低 → id 排序。
- `schedule`：**可读 Markdown 排期**。拓扑顺序（Kahn）+ 截止/优先级 + 每日分钟预算；无 `estimate_minutes` 默认 30 分钟；依赖未完成的任务不会排在依赖前；循环依赖会被检测并报告，不崩溃。
- `stats`：总数、各状态数、逾期数、完成率（同时给 0–1 与百分比）。
- `delete_task`：**硬删除**，同时删除所有引用该任务的依赖边（作为任务或作为依赖），其它任务的对应依赖随之解除。
- 当前日期可注入：`--today YYYY-MM-DD` 或 `AGENT_PLANCRAFT_DATE`（默认取本机系统日期），用于固定逾期判定和排期的默认起点（不影响 `list_tasks` 的 `due_before` 比较）。
- MCP stdio（换行分隔 JSON-RPC 2.0）：`initialize`、`notifications/initialized`、`tools/list`、`tools/call`、`ping`；stdout 只输出 JSON-RPC；工具错误 `isError: true`。
- CLI：`serve` / `add-project` / `add-task` / `list-projects` / `list` / `update` / `ready` / `schedule` / `stats`。

## 文件

| 文件 | 说明 |
| --- | --- |
| `plancraft_lite.py` | 全部实现（存储、DAG、就绪任务、排期、统计、MCP 服务、CLI） |
| `tests/test_plancraft.py` | 14 个 unittest（含 MCP 子进程与 CLI 全流程，全部离线） |
| `README.md` | 英文 README |
| `README.zh-CN.md` | 中文 README（本文件） |
| `LICENSE` | MIT |
| `.gitignore` | 忽略缓存与本地数据库 |
| `pyproject.toml` | Python 打包元数据（控制台命令 `plancraft-lite`） |
| `Dockerfile` | 最小 stdio 容器镜像（带 MCP Registry OCI 归属标签） |
| `server.json` | MCP Registry 清单（已发布：`io.github.zzhjjd100-dot/plancraft-lite`，通过 GHCR OCI 镜像） |

## 环境要求

- Python 3.9+（仅标准库：`sqlite3`、`json`、`argparse`、`heapq`、`datetime` 等）。
- 本地验证环境：Python 3.15.2；CI 测试 Python 3.9、3.12、3.13。

## 安装

无需 `pip install` 即可从仓库运行：

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/plancraft-lite
python3 plancraft_lite.py --help
```

（可选）`chmod +x plancraft_lite.py`。

（可选）从本地目录安装为命令：

```bash
python3 -m pip install .
plancraft-lite --help
```

已发布到官方 MCP Registry：`io.github.zzhjjd100-dot/plancraft-lite`（OCI 镜像 `ghcr.io/zzhjjd100-dot/plancraft-lite:0.1.0`）。

### 默认路径与日期注入

| 配置 | 解析顺序 |
| --- | --- |
| SQLite 数据库 | `--db PATH` → 环境变量 `AGENT_PLANCRAFT_DB` → `./.plancraft/plancraft.sqlite3`（相对当前工作目录，目录不存在会自动创建） |
| 报告日期 | `--today YYYY-MM-DD` → 环境变量 `AGENT_PLANCRAFT_DATE` → 本机系统日期 `date.today()` |

- `--db` / `--today` 可写在子命令前或后（写在子命令后时优先）。
- `--today` 只接受日期（`YYYY-MM-DD`）；非法日期在启动时报错（CLI 退出码 2，MCP 启动失败写 stderr）。
- `--today` / `AGENT_PLANCRAFT_DATE` 只影响：`stats` 的逾期判定（`overdue` 与返回的 `today`）、`schedule` 的默认 `start_date` 以及输出里的「（今日：…）」与 `⚠ 已逾期` 标记。`list_tasks(due_before=...)` 与 `--today` 无关：它只对传入的 `due_before` 自身做日期归一化，再与任务的 `due_date` 做严格 `<` 比较。`created_at` / `updated_at` / `completed_at` 始终是真实 UTC 时间，不受 `--today` 影响。

## MCP 配置示例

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

- 需要固定"今天"时可在 `args` 中加 `"--today", "2026-12-24"`，或用 `env` 设置 `AGENT_PLANCRAFT_DATE` / `AGENT_PLANCRAFT_DB`。
- `command` 建议写 `python3` 的绝对路径；脚本与 `--db` 也建议绝对路径。
- 本地 stdio，不监听端口、不需要网络/鉴权；工具是否自动调用由 MCP 宿主决定。

## 数据模型

### projects

`id`、`name`、`description`、`created_at`。`add_project(name, description?)` 返回项目对象：

```json
{"id": 1, "name": "毕业论文", "description": "本科毕业论文", "created_at": "2026-12-24T09:00:00Z"}
```

`list_projects()` 返回 `{"projects": [...], "count": n}`（按 `id` 排序）。

### tasks

```json
{
  "id": 1,
  "project_id": 1,
  "title": "文献综述",
  "status": "todo",
  "priority": 4,
  "due_date": "2026-12-26",
  "estimate_minutes": 90,
  "tags": ["论文", "阅读"],
  "depends_on": [],
  "created_at": "2026-12-24T09:00:00Z",
  "updated_at": "2026-12-24T09:00:00Z",
  "completed_at": null
}
```

- `status`：`todo` / `doing` / `done` / `blocked`；新任务固定从 `todo` 开始。
- `priority`：1–5 的整数，越大越重要，默认 3。
- `due_date`：可选，统一存为 `YYYY-MM-DD`。输入支持日期或 ISO-8601 日期时间：带时区的日期时间先换算到 UTC 再取日期，无时区取字面日期部分；空字符串 / `null` 视为无截止。
- `estimate_minutes`：可选整数，范围 1–43200（30 天）；`null` / 空字符串表示未估算（排期时按默认 30 分钟）。
- `tags`：字符串数组；也接受逗号分隔字符串。自动去重、去空、保留顺序；每个标签最多 40 字符、最多 20 个。
- `depends_on`：依赖的任务 ID 列表（同一个项目内；可以多个）。输入接受整数、整数数组或 `"1,2"` 形式的字符串；自动去重；不存在的任务、跨项目任务会报错；新任务只能依赖已有任务，公开 API 无法自依赖（数据库约束也禁止 `task_id = depends_on_id`）。
- `completed_at`：`status` 变为 `done` 时填入（若已是 `done` 则保留原值）；从 `done` 改为其它状态时清空。
- `delete_task` 是**硬删除**：任务行被删除（不可恢复），`task_deps` 中 `task_id` 或 `depends_on_id` 等于它的边全部删除，返回 `{"deleted", "title", "hard_deleted": true, "removed_dependency_edges"}`。依赖它的其它任务因此解除该依赖。

> 由于 `add_task` 只能给**新任务**添加指向已有任务的依赖，且会校验存在性与同项目，公开 API 生成的依赖图始终是 DAG；`schedule` 的循环检测用于防御外部直接改库等异常数据。

## 工具表

`tools/call` 返回 `content: [{"type": "text", "text": "..."}]`；`schedule` 的文本是 Markdown，其余是带缩进的 JSON（中文不转义）。工具执行错误返回 `isError: true`，文本以 `Error:` 开头。

### `add_task(project_id, title, due_date?, priority?=3, estimate_minutes?, depends_on?, tags?)`

在指定项目下创建任务，返回完整任务对象。校验：项目存在；`title` 非空；`priority` 1–5；`estimate_minutes` 1–43200（或省略/`null`）；`due_date` 合法（或省略/空）；`depends_on` 里的任务都存在且属于同一项目。

### `update_task(id, title?, status?, due_date?, priority?, estimate_minutes?)`

- 至少提供一个字段，否则报错；任务不存在报错。
- 可改：`title`、`status`、`due_date`、`priority`、`estimate_minutes`。
- **清空字段**：`due_date: null`（或 `""`）清空截止日；`estimate_minutes: null`（或 `""`）清空估算；CLI 可传 `--due-date ""` / `--estimate-minutes ""`。
- `status` 变 `done` 时写 `completed_at`；离开 `done` 清空；重复设为 `done` 不重置 `completed_at`。
- 每次成功调用都会刷新 `updated_at`。
- 返回更新后的任务对象。

### `delete_task(id)`

硬删除任务及其全部依赖边（见上）。任务不存在报错，重复删除报错。

### `list_tasks(project_id?, status?, due_before?, limit?=100)`

- 过滤：`project_id`（必须存在）、`status`（必须是合法状态）、`due_before`（只保留 **`due_date < due_before`** 的任务；只对传入值自身做日期归一化，日期或 ISO 日期时间均可；`null`/空表示不过滤；与 `--today`/`AGENT_PLANCRAFT_DATE` 无关）。
- 排序：`due_date` 升序（无截止排最后）→ `priority` 降序 → `id` 升序。
- `limit` 默认 100，范围 1–1000。
- 返回 `{"tasks": [...], "count": 本页条数, "total": 过滤后总数}`。包含所有状态的任务（`delete_task` 是硬删除，没有软删记录）。

### `ready_tasks(project_id?, limit?=20)`

- 返回 **`status = 'todo'` 且所有依赖任务都是 `done`** 的任务（`blocked` / `doing` / `done` 不算可做；无依赖的 `todo` 也算）。
- 排序：`due_date` 升序（无截止最后）→ `priority` 降序 → `id` 升序。
- `limit` 默认 20，范围 1–500。返回 `{"tasks": [...], "count": n}`。

### `schedule(project_id?, start_date?, days?=7, minutes_per_day?=120)`

- 范围：`project_id` 省略时排全部项目；只排**未完成**任务（`todo` / `doing` / `blocked`，`done` 不参与）；依赖若已 `done` 视为满足。
- `start_date` 默认今天（`--today`/`AGENT_PLANCRAFT_DATE` 或系统日期）；`days` 1–60；`minutes_per_day` 1–1440。
- 返回 Markdown 字符串（不写库、不改任务日期；每次调用按当前库重算）。

规则（启发式，不是最优解）：

1. **拓扑顺序**：只考虑未完成任务之间的依赖边；用 Kahn 算法，就绪队列的优先级键为 `(due_date 或 9999-12-31, -priority, id)`——截止越早越先；同一截止日优先级越高越先；再按 id 升序。
2. **循环依赖**：拓扑排序后仍有剩余任务时，对剩余子图做 Tarjan 强连通分量；大小 > 1（或自环）的分量作为循环依赖报告；循环中的任务、以及依赖它们（直接或间接）的任务都不排期，在「依赖问题 / 未排入的任务」中说明。不会抛异常。
3. **分配每日预算**：按拓扑顺序逐个任务**整块**放入最早能放下的日期：从"当前日期"起找第一个 `剩余分钟 >= 估算` 的天；估算缺失按 30 分钟并在输出标 `（默认）`。任务不拆分到多天，也不回填前面日期的空隙（不重排）。
4. **超过单日预算的任务**：若估算 > `minutes_per_day`，会单独放到一个空的一天并超出当天预算（输出标 `⚠ 超出当日预算`，该天用满后后续任务去下一天）；若当前天还空着就放在当前天，否则移到下一天。
5. **排不进 `days` 天预算**：列为未排入（`超出 N 天 × M 分钟预算`）；依赖它的后续任务也不会被排入（`前置任务未排入：#…`），不会出现"依赖未完成却排在依赖前"。
6. **依赖顺序**：拓扑顺序保证前置任务总是更早或同日更早被安排；同一天内按序号列出，前置在前。每个已排任务下面会列出依赖（已完成的标 `（已完成）`）。
7. `due_date < today` 的已排任务标 `⚠ 已逾期`。

Markdown 结构（示例）：

```markdown
# 排期计划 · 毕业论文 · 2026-12-24 起 3 天（每日 120 分钟）

排入 4 项 · 预计 330 分钟 · 未排入 0 项
（今日：2026-12-24；启发式排期：拓扑顺序 + 截止/优先级 + 每日分钟预算，不是最优解）

## 2026-12-24（周四） · 90/120 分钟
- 1. **文献综述**（#1 · P4 · 90 分钟 · 截止 2026-12-26 · 标签：论文、阅读）

## 2026-12-25（周五） · 90/120 分钟
- 2. **写提纲**（#2 · P3 · 60 分钟 · 无截止）
  - 依赖：#1《文献综述》
- 3. **开题报告**（#3 · P5 · 30 分钟（默认） · 无截止）
  - 依赖：#1《文献综述》、#2《写提纲》

## 2026-12-26（周六） · 150/120 分钟 · ⚠ 超出预算
- 4. **数据分析**（#4 · P3 · 150 分钟 · 无截止 · ⚠ 超出当日预算）
```

- 每天都会列出（即使无任务显示 `- （无任务）`）；空项目输出"没有未完成的任务可排期。"。
- 有循环依赖时先输出 `## 依赖问题`，末尾输出 `## 未排入的任务`（含原因与估算/P/截止/标签）。
- 所有日历日都可排期（不跳过周末/节假日）；行首 `1.` 等是全局拓扑序号。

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

- `by_status` 始终包含四个状态键；`total` 为任务总数。
- `overdue`：`status != 'done'` 且 `due_date IS NOT NULL` 且 **`due_date < today`**（今天到期不算逾期；已完成任务即使过去到期也不算）。
- `completion_rate = done / total`（0–1，四舍五入 4 位；`total=0` 时为 0.0）；`completion_percent` 为 0–100（1 位小数）。
- `project_id` 省略时统计全部项目，返回的 `project_id` 为 `null`；指定不存在的项目报错。

## MCP 协议行为

- 传输：每行一条 JSON-RPC 2.0 消息（newline-delimited，不是 `Content-Length` 分帧）。
- 支持：`initialize`、`notifications/initialized`（无响应）、`tools/list`、`tools/call`、`ping`。
- 通知（无 `id`）一律不回复；`initialize` 回显客户端 `protocolVersion`（缺省 `2024-11-05`），`serverInfo.name = "plancraft-lite"`，声明 `tools.listChanged=false`。
- JSON 解析失败 `-32700`（`id: null`）；未知方法 `-32601`；`tools/call` 的 `params`/`arguments` 结构错误 `-32602`。
- 未知工具、缺参、类型/范围不合法、任务/项目不存在、依赖非法：作为**工具执行错误**返回 `isError: true`。循环依赖不算工具错误，`schedule` 会在 Markdown 中报告。
- 单线程逐行处理；不支持 JSON-RPC 批量、resources、prompts、sampling、进度/取消通知。

## CLI 用法

```bash
# 项目（输出 JSON）
python3 plancraft_lite.py --db ./tasks.sqlite3 add-project "毕业论文" --description "本科毕业论文"
python3 plancraft_lite.py --db ./tasks.sqlite3 list-projects

# 任务（输出 JSON）；--depends-on 为逗号分隔 ID，--tags 为逗号分隔标签
python3 plancraft_lite.py --db ./tasks.sqlite3 add-task 1 "文献综述" \
  --due-date 2026-12-26 --priority 4 --estimate-minutes 90 --tags "论文,阅读"
python3 plancraft_lite.py --db ./tasks.sqlite3 add-task 1 "写提纲" \
  --estimate-minutes 60 --depends-on 1

# 列表 / 更新 / 就绪（输出 JSON）
python3 plancraft_lite.py --db ./tasks.sqlite3 list --project-id 1 --status todo --due-before 2026-12-27
python3 plancraft_lite.py --db ./tasks.sqlite3 update 1 --status done
python3 plancraft_lite.py --db ./tasks.sqlite3 update 1 --due-date "" --estimate-minutes ""
python3 plancraft_lite.py --db ./tasks.sqlite3 ready --project-id 1

# 排期（输出 Markdown）；用 --today 固定"今天"
python3 plancraft_lite.py --db ./tasks.sqlite3 --today 2026-12-24 schedule \
  --project-id 1 --start-date 2026-12-24 --days 7 --minutes-per-day 120

# 统计（输出 JSON）
python3 plancraft_lite.py --db ./tasks.sqlite3 --today 2026-12-24 stats --project-id 1

# 启动 MCP stdio 服务（可用 AGENT_PLANCRAFT_DB / AGENT_PLANCRAFT_DATE 代替参数）
python3 plancraft_lite.py --db ./tasks.sqlite3 serve
```

- 子命令：`serve` / `add-project` / `add-task` / `list-projects` / `list` / `update` / `ready` / `schedule` / `stats`（`list-projects` 是方便 CLI 查看项目而加的小命令，MCP 对应 `list_projects`）。
- 除 `schedule` 输出 Markdown 外，其余子命令成功时输出 JSON。
- 参数/校验/配置错误：stderr 输出 `Error: ...`（argparse 用法错误由其自身格式输出），退出码 2，stdout 为空。

## 测试

```bash
cd plancraft-lite
python3 -m unittest discover -s tests -v
```

当前结果：**14 tests, OK**（0 失败；`-W error::ResourceWarning` 下同样通过）。覆盖：

- 项目新增/列表/参数校验
- 任务 CRUD：默认值、字段归一化（时区 due_date、空字符串清空、tags/depends_on 字符串输入）、全部校验错误、`update_task` 的 `completed_at` 生命周期（done 设置/保留/清除/重设）、硬删除与依赖边清理
- 列表过滤/排序/limit/due_before（严格小于、时区归一化）与分页式 count/total
- 依赖与循环：ready_tasks 只认全部依赖 done、状态过滤、due/priority/id 排序、limit、项目过滤；外部注入循环依赖后 schedule 报告循环且不崩、受循环影响任务不排期、删除任务后环解除
- schedule：拓扑顺序（依赖永不排在后面）、截止/优先级入队顺序、每日预算装箱、跨天、超单日预算任务单独一天并标超支、预算不足与依赖级联未排入、默认 30 分钟、空项目、done 排除 / blocked 包含、逾期标记、跨项目排期
- stats：总数/各状态/逾期（今天到期不算、done 不算）/完成率/完成百分比/空项目/项目过滤/日期注入改变逾期边界
- 真实子进程 MCP：`initialize → notifications/initialized → tools/list → add_project → add_task → ready_tasks → schedule → update_task → list_tasks → stats → delete_task → 错误 isError → ping`，含未知工具、未知方法、坏 JSON、非法 params 后继续可用、stderr 为空；环境变量默认路径 + 坏 `--today` 启动失败
- CLI：9 个子命令、`--db`/`--today` 前置与后置、`AGENT_PLANCRAFT_DB` / `AGENT_PLANCRAFT_DATE`、`--today` 覆盖环境日期、默认 `.plancraft` 路径、Markdown 排期、错误退出码 2 且 stdout 为空

## 已知限制与风险

- **不接日历**：不写 iCalendar/CalDAV、不读外部日历（那是另一个插件的职责）；没有 Web UI、没有番茄钟/计时器/通知提醒、不会自动重新排期或后台定时重算；排期结果不落库。
- **排期是启发式**（不是最优或可行解证明）：拓扑 + 单队列优先级（due/priority/id）+ 顺序首次适配的每日分钟预算。任务不拆分（一个任务只能落在一天）、不回填前面日期的空隙、不做回溯/负载均衡；所有日历日都可排期（不跳周末/节假日）；不考虑任务间并行、个人可用时段、buffer 或外部截止可行性检查（只看顺序，不保证截止前完成）；优先级只在"当前可做任务"之间比较；超过单日预算的任务独占一天并可能超出预算；排不进 `days` 天的任务及其后续任务进入未排入列表；默认 30 分钟只是占位估算。
- **依赖模型**：只有创建任务时可设置 `depends_on`，之后没有修改依赖的接口；依赖必须同项目；`ready_tasks` 只把 `todo` 视为可做（`blocked` 即使依赖都完成也不会出现，需要先 `update_task` 改回 `todo`）；`schedule` 包含 `blocked` 任务；公开 API 不会生成循环，循环检测针对外部直接改库；环中的任务及依赖它们的任务都不排期；没有跨项目依赖。
- **删除是硬删除**：不可恢复、没有回收站/审计历史；删除会移除所有相关依赖边（依赖它的任务会因此解除等待）；没有删除项目、修改项目、移动任务到其它项目、修改/追加标签的接口；没有任务搜索或排序自定义。
- **日期与时间**：`due_date` 只有日期粒度（没有具体时刻）；带时区的时间会被换算成 UTC 日期（可能与用户本地日期差一天）；默认"今天"取本机系统日期（服务器时区决定），跨时区使用请显式传 `--today`；`--today` 只影响 `stats` 的逾期判定和 `schedule` 的默认起点/逾期标记（不影响 `list_tasks` 的 `due_before` 比较），也不影响 `created_at`/`updated_at`/`completed_at`（真实 UTC 秒级时间，可能在同一秒内相等）；逾期严格按 `due_date < today`。
- **规模与并发**：SQLite 未启用 WAL，只设置 5s `busy_timeout`；MCP 单线程；没有分页游标（`list_tasks` 只有 limit + total）；排期每次在内存里重算全部未完成任务（O(V+E) 拓扑 + 循环检测；Tarjan 用递归，极端超大 DAG 可能受 Python 递归深度限制）；数据库明文存储。
- **MCP 范围**：只有 tools 与 ping；换行分隔帧、无批量请求、`initialize` 直接回显客户端版本；`schedule` 返回文本不能结构化分页；没有 resources/prompts。
- **Python 版本与平台**：本地在 Python 3.15.2 上实测；声明支持 Python 3.9+，CI 覆盖 3.9、3.12、3.13；其它版本和平台未逐一验证。
