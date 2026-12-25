# agent-memory-lite

[![CI](https://github.com/zzhjjd100-dot/agent-memory-lite/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/agent-memory-lite/actions/workflows/ci.yml)

**解决什么问题：** 让 Agent 拥有可管理的长期记忆——本地 SQLite 保存事实，支持过期、替代与软删除，中文友好词法召回。无需 embedding、不上云、零第三方依赖。

**快速开始：** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/agent-memory-lite && python3 agent_memory_lite.py --help`

一个极简的 **agent 长期记忆 MCP 插件**：本地 SQLite 存储，带时间化字段（创建、更新、过期、被替代、软删除），支持中文的纯词法召回，MCP stdio 服务与命令行（CLI）两种用法。**只用 Python 3 标准库，零第三方依赖。**

> 灵感来源：[Astrivya/memnoth](https://github.com/Astrivya/memnoth) 的 temporal memory + MCP 组合思路。本项目为独立从零实现，**没有复制其源代码**，只保留最小可用的记忆存取、时间化过期/替代与 MCP 接口。

属于 [mcp-plugins](../README.md) 合集。· [English README](README.md)

## 功能

- 本地 SQLite 单文件数据库；`--db` 参数、`AGENT_MEMORY_DB` 环境变量或默认 `./.agent-memory/memory.sqlite3`。
- 时间化字段：`created_at`、`updated_at`、`valid_until`、`superseded_by`、`deleted_at`。
- 过期记忆默认不召回；`include_expired=true` 可查看。
- `replaces` 替代旧记忆：旧记忆标记过期并写入 `superseded_by`。
- `forget` 软删除（只写 `deleted_at`，不物理删除）。
- 纯词法召回（无 embedding）：英文按词、中文按单字 + 相邻二元组，支持 `tags` 过滤；按相关度 / `importance` / 时间排序。
- `context` 输出可注入的紧凑 Markdown，并有硬字符上限。
- MCP stdio（newline-delimited JSON-RPC 2.0）：`initialize`、`notifications/initialized`、`tools/list`、`tools/call`、`ping`。
- CLI 子命令：`serve` / `remember` / `recall` / `forget` / `context` / `stats`。
- 18 个 `unittest` 用例，含真实子进程的 MCP 全流程。

## 文件

| 文件 | 说明 |
| --- | --- |
| `agent_memory_lite.py` | 全部实现（存储、词法召回、MCP 服务、CLI） |
| `tests/test_memory.py` | unittest 测试（含真实子进程 MCP 全流程） |
| `demo/demo.sh` | 可复现的 CLI 演示脚本（真实命令输出，用于生成演示图） |
| `demo/demo.svg` | 用真实演示输出渲染的终端风格演示图 |
| `README.md` | 英文 README |
| `README.zh-CN.md` | 中文 README（本文件） |
| `LICENSE` | MIT |
| `.gitignore` | 忽略缓存与本地数据库 |
| `pyproject.toml` | Python 打包元数据（控制台命令 `agent-memory-lite`） |
| `Dockerfile` | 最小 stdio 容器镜像 |
| `server.json` | MCP Registry 清单（已发布：`io.github.zzhjjd100-dot/agent-memory-lite`，通过 GHCR OCI 镜像） |

## 环境要求

- Python 3.9+（只依赖标准库；使用内置 `sqlite3`、`json`、`argparse`）。
- 本地开发验证环境：Python 3.15.2；Python 3.9+ 同时由 CI 工作流覆盖（见 `Known limitations` 中说明）。

## 安装

无需 `pip install` 即可从仓库直接运行：

```bash
git clone https://github.com/zzhjjd100-dot/agent-memory-lite.git
cd agent-memory-lite
python3 agent_memory_lite.py --help
```

（可选）加执行权限：

```bash
chmod +x agent_memory_lite.py
./agent_memory_lite.py --help
```

（可选）从本地目录安装为命令：

```bash
python3 -m pip install .
agent-memory-lite --help
```

已发布到官方 MCP Registry：`io.github.zzhjjd100-dot/agent-memory-lite`（OCI 镜像 `ghcr.io/zzhjjd100-dot/agent-memory-lite:0.1.0`）。

### 数据库路径解析顺序

1. `--db PATH`（可写在子命令前或后，子命令后的优先）
2. 环境变量 `AGENT_MEMORY_DB`
3. 默认 `./.agent-memory/memory.sqlite3`（相对当前工作目录，目录不存在会自动创建）

## 演示

![CLI 演示](demo/demo.svg)

自己跑一遍：

```bash
bash demo/demo.sh
```

## MCP 配置示例

通用 MCP 客户端（`mcpServers` 格式）。把 `/path/to/agent-memory-lite` 换成你本地仓库的绝对路径：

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

几点说明：

- `command` 建议用 `python3` 的绝对路径（`which python3` 查看），`args` 里脚本路径也建议写绝对路径。
- 也可以不用 `env`，改为在 `args` 里传 `--db`：`["/path/to/agent-memory-lite/agent_memory_lite.py", "--db", "/path/to/memory.sqlite3", "serve"]`。
- 服务是**本地 stdio**，不监听端口、不需要网络或鉴权；只会在 stderr 输出错误，stdout 只输出 JSON-RPC。
- 客户端权限/是否自动调用工具由宿主决定，本项目不绕过宿主权限。

## MCP 工具表

`tools/call` 统一返回 `content:[{"type":"text","text":"..."}]`；工具执行错误（参数不合法、未知工具、ID 不存在等）返回 `isError: true` 并在文本里以 `Error:` 开头。除 `context` 返回 Markdown 外，其余工具返回带缩进的 JSON 文本。

| 工具 | 参数 | 返回 |
| --- | --- | --- |
| `remember` | `text`（必填，非空）；`tags?`（字符串数组）；`topic?`；`importance` 1–5 默认 3；`source?`；`valid_until?`（ISO-8601）；`replaces?`（旧记忆 ID） | 新建记忆的 JSON 对象；若带 `replaces` 会附带 `"replaces": 旧ID` |
| `recall` | `query?`；`tags?`（AND 过滤）；`limit` 默认 5（1–100）；`include_expired` 默认 `false` | 记忆对象 JSON 数组，每项多一个 `score`（无 query 时为 0） |
| `forget` | `id`（必填） | `{"forgotten": id, "status": "deleted" \| "already_deleted", "deleted_at": "..."}` |
| `context` | `query?`；`limit` 默认 8（1–100）；`max_chars` 默认 1500 | 紧凑 Markdown 字符串（不超过 `max_chars` 个字符） |
| `stats` | 无 | `{total, active, expired, superseded, deleted, as_of}` |

记忆对象的字段：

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

`stats` 计数口径：`total` 为全部行（含软删除）；`active` 为未删除且未过期；`expired` 为未删除且 `valid_until <= now`；`superseded` 为未删除且 `superseded_by` 非空（与 `expired` 可能重叠）；`deleted` 为已软删除。`as_of` 是计算时使用的 UTC 时间。

### MCP 协议行为

- 传输：每行一条 JSON-RPC 2.0 消息（newline-delimited，非 `Content-Length` 分帧）。
- 支持：`initialize`、`notifications/initialized`（无响应）、`tools/list`、`tools/call`、`ping`。
- 通知（无 `id`）一律不回复；`initialize` 回显客户端的 `protocolVersion`（缺省 `2024-11-05`）。
- JSON 解析失败返回 `-32700`（`id: null`）；未知方法返回 `-32601`；`tools/call` 的 `params`/`arguments` 结构错误返回 `-32602`。
- 不支持的 MCP 能力（resources、prompts、sampling 等）不在声明内。
- 设计决定：未知工具名按**工具执行错误**处理（`isError: true`），而不是 JSON-RPC `-32602`。

## 时间语义

- 所有时间以 UTC 存储，格式 `YYYY-MM-DDTHH:MM:SSZ`（秒精度；JSON 取整后丢弃微秒）。
- `valid_until` 输入接受 ISO-8601：带 `Z`、带偏移（如 `+08:00`）、无时区（按 UTC 处理）、仅日期（按当天 00:00:00 UTC）。输出统一归一化为 UTC `Z`；空字符串/空白视为无过期。
- 过期判定：`valid_until IS NOT NULL AND valid_until <= now`。默认 `recall` 和 `context` 不返回过期记忆；`recall(include_expired=true)` 可查看（会带 `superseded_by` 等字段）。`context` 没有 `include_expired` 参数，永远只取活跃记忆。
- `replaces`：在一个事务里新建记忆并把旧记忆的 `valid_until` 设为 `min(旧 valid_until, now)`、`superseded_by` 设为新 ID、更新 `updated_at`；**不会延长**旧记忆原本更早的过期时间，也不物理删除旧记录。`replaces` 指向不存在或已软删除的 ID 会报错，且不会新建记忆。
- `forget`：只写 `deleted_at` 与 `updated_at`；已删除记忆不再被 `recall` / `context` 返回（即使 `include_expired=true`）。重复 `forget` 幂等，返回 `already_deleted`；不存在的 ID 报错。
- 没有"恢复删除 / 取消过期 / 物理清理"接口。

## 召回与排序（纯词法）

对 `query` 做小写归一后抽取词元：

- ASCII 字母/数字/下划线连续串（`[a-z0-9_]+`）：权重 2；
- 连续汉字串（CJK 统一表意文字范围）：每个单字权重 1，每个相邻二元组权重 2。

对每条候选记忆，把 `text`、`topic`、`tags` 的词元合并为文档词元集合；`score` 等于"在文档中出现的 query 词元权重之和"。`query` 为空或缺失时不过滤，`score = 0`。

排序：`score` 降序 → `importance` 降序 → `created_at` 降序 → `id` 降序。`limit` 默认 `recall=5`、`context=8`，上限 100。`tags` 过滤为 **AND**（记忆必须包含全部指定标签），标签统一 `strip` 并转小写、去重（逗号分隔字符串也可用）。

> 例：query「喜欢喝什么茶」会抽出单字 `喜/欢/喝/什/么/茶` 与二元组 `喜欢/欢喝/喝什/什么/么茶`，能与「用户喜欢喝绿茶，尤其是龙井」中的 `喜欢`、`欢`、`喝` 等词元命中。

## context 输出格式

```markdown
## Memory

- 用户喜欢喝绿茶，尤其是龙井 (#1; tags: 偏好, 饮食)
- 周五下午有项目周会 (#2)
```

- 头固定为 `## Memory` + 空行，每条记忆一行；正文中的换行/连续空白压成单个空格。
- 每条格式：`- {text} (#{id}; tags: {tag1}, {tag2})`；没有 tags 时省略 `; tags: ...` 部分。
- `max_chars` 是**字符数**硬上限（不是 UTF-8 字节数，也不是 token 数）。按排序依次放入完整条目；放不下时保留能放下的前缀并把最后一条截断、末尾加 `…` 后停止。
- 没有任何内容、或 `max_chars` 连标题加一行都容不下时返回空字符串（CLI 无输出）。

## CLI 用法

```bash
# 存储（输出 JSON）
python3 agent_memory_lite.py --db ./my.sqlite3 remember "用户喜欢喝绿茶，尤其是龙井" \
  --tags 偏好,饮食 --topic 饮食 --importance 4 --source 对话

# 按中文问题召回（输出 JSON 数组）
python3 agent_memory_lite.py --db ./my.sqlite3 recall "喜欢喝什么茶" --tags 偏好 --limit 5

# 查看过期/被替代的记忆
python3 agent_memory_lite.py --db ./my.sqlite3 recall "旧地址" --include-expired

# 软删除
python3 agent_memory_lite.py --db ./my.sqlite3 forget 1

# 生成可注入上下文（输出 Markdown）
python3 agent_memory_lite.py --db ./my.sqlite3 context "绿茶" --limit 8 --max-chars 1500

# 统计（输出 JSON）
python3 agent_memory_lite.py --db ./my.sqlite3 stats

# 通过环境变量指定数据库并启动 MCP stdio 服务
AGENT_MEMORY_DB=./my.sqlite3 python3 agent_memory_lite.py serve
```

- `--db` 可放在子命令前或后（写在子命令后时优先）。
- `remember` 的 `--replaces ID` 用于替代旧记忆；`--valid-until ISO` 设置过期时间。
- `recall` / `context` 的查询词可省略（列出全部活跃记忆）。
- `context` 输出 Markdown，没有内容时不输出；其余子命令输出 JSON。
- 参数/校验错误把 `Error: ...` 写到 stderr，退出码 2，stdout 不输出。

## 测试

```bash
cd agent-memory-lite
python3 -m unittest discover -s tests -v
```

当前本地结果：**18 tests, OK**（0 失败）。覆盖：

- 中文 `remember` + `recall`（含英文词元、空查询、无关查询）
- `tags` 过滤（AND、小写归一）、`importance`、相关度与时间排序
- `valid_until` 过期/`include_expired`、时区归一化、日期/naive 时间
- `replaces` 替代与 `superseded_by`、不延长更早过期、非法替代
- `forget` 软删除、幂等、已删除永不被召回
- `context` 格式、`limit`、空结果、`max_chars` 硬上限与截断
- 参数校验错误
- 真实子进程：`initialize` → `notifications/initialized` → `tools/list` → `tools/call(remember)` → `tools/call(recall)` → `context` → 错误 `isError` → `stats` → `forget` → `ping`，并验证 JSON 解析错误、未知方法、非法参数后服务仍可用、stderr 为空
- CLI 各子命令、环境变量、默认数据库路径、`--db` 覆盖

## 已知限制与风险

- **纯词法**：没有 embedding、语义相似、同义词、拼音、繁简转换或停用词；换一种说法可能召回不到。中文单字权重会带来误召回（如查「旧」可能命中含「旧」的其它记忆）。
- **查询词边界**：只含标点/空白等不会被切词的 query 等价于空查询，会按 importance/时间返回全部活跃记忆。
- **分词范围**：只对 ASCII 字母数字和 CJK 汉字做词元切分；其它文字（日文假名、韩文、西里尔字母等）基本不会被检索到；无 query 时仍能按 importance/时间列出。
- **标签边界**：逗号分隔字符串形式的 tags 会被按逗号拆开，字符串数组里含逗号的标签也会被拆开，因此标签本身不能包含逗号。
- **纯文本明文存储**：SQLite 文件未加密，不要写入密码、密钥等敏感信息；数据库路径与文件权限由使用者自行管理。
- **并发**：未启用 WAL，仅设置 `busy_timeout=5000ms`；多个进程高频并发写可能遇到 `database is locked`（尤其网络盘）。MCP 服务本身单线程、逐行处理，不支持批量 JSON-RPC 或并行请求。
- **无分页**：`limit` 上限 100，没有 offset/cursor；大量记忆时无法翻页。
- **无更新/恢复接口**：修改只能 `replaces` 新建记录；`forget` 不可撤销；没有物理清理命令（数据文件会保留软删除行，需手动 `VACUUM`/删库）。
- **时间精度与时钟**：秒精度、依赖系统 UTC 时间；`valid_until` 恰好等于当前秒即视为过期；无时区输入按 UTC 解释，可能与用户本地预期差若干小时。
- **context 截断**：按字符数截断，可能截断在词/标签中间；不保证 token 数不超模型限制，`max_chars` 需按模型自行留余量；被截断的条目没有完整元数据。
- **MCP 范围**：只实现 tools 相关方法与 `ping`，不支持 resources/prompts/sampling/roots、进度通知、取消和 JSON-RPC 批量请求；只使用换行分隔帧（不是 `Content-Length` 帧）；`initialize` 直接回显客户端版本号，不做版本协商校验。
- **安全边界**：仅本地 stdio，无网络监听与鉴权；工具调用是否被允许由 MCP 宿主决定。
- **Python 版本**：本地在 Python 3.15.2 上实测；声明支持 Python 3.9+，并由 CI 工作流测试，Python 3.9 本地未实测，其它版本/平台未逐一验证。
