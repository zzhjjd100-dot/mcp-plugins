# garmin-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

**解决什么问题：** 让 Agent 离线回答你的 Garmin 健康数据——读取本地睡眠、HRV、静息心率、步数、Body Battery 与活动 CSV/JSON；不需要账号、API 或联网。

**快速开始：** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/garmin-lite && python3 garmin_lite.py --help`

一个给 AI agent 用的**本地健康数据只读 MCP 插件**（精简版）：从本地目录读取你自己整理的 Garmin 睡眠 / HRV / 静息心率 / 步数 / Body Battery / 活动等 CSV/JSON 文件，提供按天查询、区间摘要与数据质量统计；同时带 CLI。**只用 Python 3 标准库，零第三方依赖；不联网、不读 API key、不存账号凭据、不直连 Garmin。**

> 灵感来源：[Mason-Levyy/garmin-personal-mcp](https://github.com/Mason-Levyy/garmin-personal-mcp) 的"把 Garmin 睡眠/HRV/静息心率/活动数据交给 AI"思路。本项目是独立的 Python 实现，**未复制其源代码或 README 文字**；定位也不同：只读本地数据文件，不连接 Garmin API。

属于 [mcp-plugins](../README.md) 合集。· [English README](README.md)

## 定位与隐私

- **只读本地文件**：只读取 `--data-dir` 指定目录下的 CSV/JSON；不发起任何网络请求、不读取环境变量里的 API key/token、不保存或上传任何数据、不写文件。
- **不直连 Garmin**：不调用 Garmin Connect / Health API，不解析 Garmin 原始导出全量格式（不会读取 FIT 文件、Garmin 导出压缩包、Apple Health XML 等）；只认下文列出的扁平 CSV/JSON 结构。
- **不提供医疗建议/诊断**：输出只是对本地文件数值的汇总；缺数据时如实给 `null` / `n: 0`，不做推断或补值，不判断健康好坏。请勿用于医疗诊断。

## 功能

- 读取 `daily*.csv` / `daily*.json` 与 `activities*.csv` / `activities*.json`（支持多文件按日期合并）。
- 每日指标：`date`、`sleep_minutes`、`sleep_score`、`hrv_ms`、`resting_hr`、`steps`、`body_battery_max`、`body_battery_min`、`stress_avg`、`resp_rate`、`spo2`、`weight_kg`；缺失或空值按 `null`。
- 活动：`start_time` 或 `date`、`type`、`name`、`duration_min`、`distance_km`、`avg_hr`、`max_hr`、`calories`；同一天允许多条。
- JSON 支持纯数组或 `{"daily": [...], "activities": [...]}`；CSV 表头大小写、空格、连字符、camelCase 容忍。
- 坏行 / 缺日期行跳过并记录 warning；数值非法置 `null` 并记录 warning；坏文件跳过并记录 warning，不崩溃。
- MCP 工具（5 个）：`list_days`、`get_day`、`list_activities`、`summarize`、`stats`。
- 日期范围默认**最近 7 天（含今天）**，半开区间 `[start, end)`；今天可用 `--today` / `AGENT_GARMIN_DATE` 注入。
- MCP stdio（换行分隔 JSON-RPC 2.0）：`initialize`、`notifications/initialized`、`tools/list`、`tools/call`、`ping`；stdout 只输出 JSON-RPC；工具错误 `isError: true`。
- CLI：`serve` / `days` / `day <date>` / `activities` / `summarize` / `stats`。

## 文件

| 文件 | 说明 |
| --- | --- |
| `garmin_lite.py` | 全部实现（文件发现、CSV/JSON 解析、归一化、合并、查询、MCP 服务、CLI） |
| `tests/test_garmin.py` | 16 个 unittest（临时 data-dir 造 CSV/JSON 样例，MCP 子进程与 CLI 全流程，不联网） |
| `example-data/` | 可直接运行的示例数据（`daily.csv` 7 天 + `activities.csv` 4 条，2026-12-24 附近） |
| `README.md` | 英文 README |
| `README.zh-CN.md` | 中文 README（本文件） |
| `LICENSE` | MIT |
| `pyproject.toml` | Python 打包元数据（控制台命令 `garmin-lite`） |
| `Dockerfile` | 最小 stdio 容器镜像（带 MCP Registry OCI 归属标签） |
| `server.json` | MCP Registry 清单（已发布：`io.github.zzhjjd100-dot/garmin-lite`，通过 GHCR OCI 镜像） |
| `.gitignore` | 忽略缓存与本地数据目录 |

## 环境要求

- Python 3.9+（仅标准库：`csv`、`json`、`datetime`、`argparse` 等）。
- 本地验证环境：Python 3.15.2；CI 测试 Python 3.9、3.12、3.13。

## 安装

无需 `pip install` 即可从仓库运行：

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/garmin-lite
python3 garmin_lite.py --help
```

（可选）`chmod +x garmin_lite.py`。

（可选）从本地目录安装为命令：

```bash
python3 -m pip install .
garmin-lite --help
```

已发布到官方 MCP Registry：`io.github.zzhjjd100-dot/garmin-lite`（OCI 镜像 `ghcr.io/zzhjjd100-dot/garmin-lite:0.1.0`）。

## 数据目录与日期注入

| 配置 | 解析顺序 |
| --- | --- |
| 数据目录 | `--data-dir DIR` → 环境变量 `AGENT_GARMIN_DIR` → `./.garmin/health-data`（相对当前工作目录，取绝对路径） |
| 报告日期（今天） | `--today YYYY-MM-DD` → 环境变量 `AGENT_GARMIN_DATE` → 本机系统日期 `date.today()` |

- `--data-dir` / `--today` 可写在子命令前或后（写在子命令后时优先）。
- 数据目录**必须存在**，否则启动报错（CLI 退出码 2，MCP 启动失败写 stderr）；目录存在但没有任何 `daily*`/`activities*` 文件时不算错误，`stats()` 会给出 warning（数据为空）。
- `--today` 只接受 `YYYY-MM-DD`，非法日期在启动时报错。它只影响**默认日期范围的终点/起点**和结果里的 `today` 字段；显式传入的 `start`/`end` 以及数据里的日期不受影响。
- 数据目录里允许没有凭据/配置文件；插件不读取其它环境变量。

## 文件与字段格式

### 文件发现规则

- 只扫描数据目录**顶层**（不递归子目录）的文件；文件名（不区分大小写）以 `daily` 或 `activities` 开头、且扩展名为 `.csv` 或 `.json` 才会被读取。其它文件忽略。
- 两类文件都按**文件名排序**依次读取（例如 `daily.csv`、`daily2.json`、`activities.csv`、`activities2.json`）。
- 所有文件必须是 UTF-8（允许 UTF-8 BOM）；否则该文件跳过并记录 warning。
- 单个文件上限 10 MB，超过则跳过并记录 warning。
- 每次工具调用/CLI 命令都会重新扫描并读取文件（无缓存），所以修改文件后无需重启 MCP 服务即可看到新数据（下一次调用生效）。

### `daily*.csv` / `daily*.json`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `date` | 字符串，必需 | `YYYY-MM-DD`；缺失或非法 → 该行跳过并 warning |
| `sleep_minutes` | 数字 | 睡眠时长（分钟），按原值输出 |
| `sleep_score` | 数字 | 睡眠评分 |
| `hrv_ms` | 数字 | HRV（毫秒） |
| `resting_hr` | 数字 | 静息心率 |
| `steps` | 数字 | 步数 |
| `body_battery_max` | 数字 | Body Battery 最高值 |
| `body_battery_min` | 数字 | Body Battery 最低值 |
| `stress_avg` | 数字 | 平均压力 |
| `resp_rate` | 数字 | 呼吸频率 |
| `spo2` | 数字 | 血氧 |
| `weight_kg` | 数字 | 体重（kg） |

示例 `daily.csv`：

```csv
date,sleep_minutes,sleep_score,hrv_ms,resting_hr,steps,body_battery_max,body_battery_min,stress_avg,resp_rate,spo2,weight_kg
2026-12-23,500,90,65,54,11000,98,35,22,14.6,99,71.5
2026-12-24,460,86,58,56,9500,92,28,27,14.3,98,71.9
```

示例 `daily.json`（纯数组，或带 `daily`/`activities` 键的对象）：

```json
{"daily": [
  {"date": "2026-12-24", "sleep_minutes": 460, "sleep_score": 86, "hrv_ms": 58, "steps": 9500}
]}
```

- 空值（空字符串、仅空格、JSON `null`、列缺失）→ 该指标为 `null`（不产生 warning）。
- 非数字/`NaN`/`Infinity`/布尔值 → 该指标置 `null` 并记录 warning，行的其它字段仍保留。
- 数值若为整数（含 `"460"`、`460.0`）输出整数，否则输出小数；**不做单位换算、不做范围/医学合理性校验**（文件里写什么单位就是什么单位）。
- 未知列/未知键忽略（不产生 warning）。

### `activities*.csv` / `activities*.json`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `start_time` 或 `date` | 字符串，至少一个 | 活动日期锚点（见下） |
| `type` | 字符串 | 活动类型（按原文保留；过滤时大小写不敏感） |
| `name` | 字符串 | 活动名称 |
| `duration_min` | 数字 | 时长（分钟） |
| `distance_km` | 数字 | 距离（km） |
| `avg_hr` | 数字 | 平均心率 |
| `max_hr` | 数字 | 最大心率 |
| `calories` | 数字 | 卡路里 |

示例 `activities.csv`：

```csv
start_time,type,name,duration_min,distance_km,avg_hr,max_hr,calories
2026-12-24T07:30:00+08:00,running,晨跑,32.5,5.2,145,168,320
2026-12-24T18:00:00+08:00,strength,力量训练,45,,110,150,250
```

示例 `activities.json`：

```json
[
  {"date": "2026-12-24", "type": "running", "name": "夜跑", "duration_min": 20, "distance_km": 3.0, "avg_hr": 150, "max_hr": 170, "calories": 210}
]
```

日期锚点规则：

- `start_time` 接受 `YYYY-MM-DD`、`YYYY-MM-DDTHH:MM[:SS]`、`YYYY-MM-DD HH:MM[:SS]`、带 `Z` 或 `±HH:MM` 偏移的 ISO-8601 时间。输出 `start_time` 规范化为 ISO 形式（保留原偏移；UTC 输出为 `Z`；无时区则不带偏移；去掉微秒）；`YYYY-MM-DD` 形式保持为日期字符串。
- 活动 `date` 取 `date` 字段（若提供且合法）；否则取 `start_time` 的**字面日期部分**（**不做时区换算**，例如 `2026-12-24T07:30:00+08:00` 的 `date` 是 `2026-12-24`）。范围/类型过滤按该 `date` 进行。
- 只提供 `date` 时 `start_time` 为 `null`；只提供 `start_time` 时自动派生 `date`。
- 若 `date` 缺失/非法但 `start_time` 合法：使用 `start_time` 的日期（`date` 非法时加 warning）；若 `date` 合法但 `start_time` 非法：保留该行、`start_time` 置 `null` 并 warning；两者都不可用：跳过该行并 warning。
- 同一天多条活动全部保留（不合并、不去重）；同一天内按 `start_time` 倒序展示，`null` 排最后；`start_time` 相同（含都为 `null`）的活动保持原读取顺序。

### JSON 结构

- 纯数组：按文件名前缀归类（`daily*` → 每日指标，`activities*` → 活动）。数组元素必须是对象，否则该条跳过并 warning。
- 对象：可含 `daily` 和/或 `activities` 数组（键名同样容忍大小写/空格/camelCase）；**同一文件里的两个键都会读取**（例如 `activities2.json` 里既可放活动也可放每日指标）。含其它键或两个键都没有 → 该文件跳过并 warning；某个键不是数组 → 该键跳过并 warning。
- 顶层不是数组/对象（如字符串、数字）→ 文件跳过并 warning。

### 列名 / 键名归一化

CSV 表头与 JSON 对象的键都按同一规则归一化：camelCase 拆成下划线 → 小写 → 非字母数字替换为 `_` 并去首尾 `_`。例如：

- `Date` / `DATE` → `date`
- ` Sleep Minutes ` / `sleep_minutes` / `sleepMinutes` → `sleep_minutes`
- `HRV MS` / `HRV (ms)` → `hrv_ms`
- `Start Time` / `start_time` / `startTime` → `start_time`
- `bodyBatteryMax` → `body_battery_max`；`avgHR` → `avg_hr`；`spO2` → `spo2`

### 多文件合并规则

- 所有候选文件按文件名排序依次读取。
- **每日指标按 `date` 合并**：同一日期先在哪个文件出现就建记录；后续文件中同一日期的**非空**字段覆盖已有值，**空值/缺失字段不覆盖**已有值（例如先读 `daily.csv` 的 `steps=9000`，后读 `daily2.json` 的 `steps=null` 时保留 9000；若后读 `steps=9500` 则覆盖为 9500。
- **活动追加**：所有合法活动依读取顺序追加，不按日期合并、不去重。
- 同一文件里同一日期出现多行时也按上述"非空覆盖"规则合并。

### 坏行 / 坏文件与 warnings

- 缺失/非法日期行、无法确定日期的活动行：整行跳过并记录 warning（含文件名与 CSV 物理行号 / JSON 数组下标，下标从 1 开始）。
- 非日期数值非法（非数字、`NaN`、`Infinity`、布尔）：该字段置 `null` 并记录 warning，行保留。
- 文件级问题（空文件、空 CSV、空 JSON、非法 JSON、缺少必需列、缺少 `date`/`start_time` 列、表头不匹配、非 UTF-8、文件过大）→ 跳过该文件并记录 warning，不影响其它文件。
- warning 列表在**所有工具/命令结果**里都会返回（`warnings` 字段），`stats()` 同样包含；最多保留 200 条，超出时末尾追加一条 `… additional warnings truncated (max 200)`，不会无限膨胀。
- CSV 以标准 `csv` 模块解析（支持引号与字段内逗号）；全空行忽略；多余列忽略；缺列按空值处理。

## 日期范围与边界（重要）

- 所有范围参数（`start`、`end`）都是**日历日期**：`YYYY-MM-DD`；也接受 ISO-8601 日期时间并换算为 UTC 日期（`2026-12-24T09:00:00+08:00` → `2026-12-24`）。推荐只用 `YYYY-MM-DD`。
- 范围是**半开区间 `[start, end)`**：`start <= date < end`。例如 `start=2026-12-24, end=2026-12-27` 包含 24、25、26 三天，不包含 27 号。
- 默认范围（不传 `start` 和 `end`）：**最近 7 天，含今天** → `[today-6, today+1)`。以 `--today 2026-12-24` 为例：`start=2026-12-18`、`end=2026-12-25`（包含 18–24 号共 7 天）。
- 只传 `start`：`[start, start+7)`；只传 `end`：`[end-7, end)`；两者都传：`[start, end)`。
- `end <= start` 报错；非法日期报错。范围过滤按每日记录的 `date` / 活动的 `date` 字符串比较（`YYYY-MM-DD` 字典序即日期序）。
- `--today` / `AGENT_GARMIN_DATE` 只影响默认范围和输出的 `today`；不影响显式 `start`/`end`、`get_day(date)`，也不改变数据本身。

## 工具表

`tools/call` 返回 `content: [{"type": "text", "text": "<JSON>"}]`（带缩进、中文不转义）。工具执行错误（参数非法/缺失、未知工具等）返回 `isError: true`，文本以 `Error:` 开头。所有结果都带 `warnings` 列表。

### `list_days(start?, end?, limit?)`

按日期列出每日摘要，**最新日期在前**。默认范围见上。`limit` 默认 100，范围 1–1000。返回：

```json
{
  "days": [
    {
      "date": "2026-12-24",
      "sleep_minutes": 460,
      "sleep_score": 86,
      "hrv_ms": 58,
      "resting_hr": 56,
      "steps": 9500,
      "body_battery_max": 92,
      "body_battery_min": 28,
      "stress_avg": 27,
      "resp_rate": 14.3,
      "spo2": 98,
      "weight_kg": 71.9
    }
  ],
  "count": 1,
  "total": 7,
  "truncated": true,
  "start": "2026-12-18",
  "end": "2026-12-25",
  "today": "2026-12-24",
  "warnings": []
}
```

- 每个日期对象的字段固定包含上表 12 项（缺失的为 `null`）。
- 只返回范围内有每日记录（`daily`）的日期；`total` 是截断前的数量，`truncated = total > count`。

### `get_day(date)`

返回某一天的全部每日指标 + 当天活动。`date` 必填（`YYYY-MM-DD`，也容忍 ISO 日期时间 → UTC 日期；非法报错）。返回：

```json
{
  "date": "2026-12-24",
  "daily": {"date": "2026-12-24", "sleep_minutes": 460, "...": "..."},
  "activities": [
    {
      "date": "2026-12-24",
      "start_time": "2026-12-24T07:30:00+08:00",
      "type": "running",
      "name": "晨跑",
      "duration_min": 32.5,
      "distance_km": 5.2,
      "avg_hr": 145,
      "max_hr": 168,
      "calories": 320
    }
  ],
  "warnings": []
}
```

- 当天没有每日记录时 `daily` 为 `null`（不是错误）；没有活动时 `activities` 为 `[]`。
- 当天活动按 `start_time` 倒序（`null` 排最后）；`start_time` 相同（含都为 `null`）时保持原读取顺序。

### `list_activities(start?, end?, type?, limit?)`

列出范围内活动，**最新在前**（先按 `date` 降序，再按 `start_time` 降序，`null` 排最后；`date` 与 `start_time` 都相同（含都为 `null`）的活动保持原读取顺序，使用稳定排序）。默认范围同上；`limit` 默认 100，范围 1–1000。

- `type`：可选，大小写不敏感的**精确匹配**（`running` 匹配 `Running` / `running`，不匹配 `trail_running`）；空字符串/`null` 不过滤。
- 返回：`{"activities": [...], "count": 本页条数, "total": 过滤后总数, "truncated": bool, "start": "...", "end": "...", "type": 传入的过滤值或 null, "today": "...", "warnings": [...]}`。
- 活动对象字段固定为：`date`、`start_time`、`type`、`name`、`duration_min`、`distance_km`、`avg_hr`、`max_hr`、`calories`；缺失为 `null`。

### `summarize(start?, end?)`

聚合区间内每日指标与活动。默认范围同上。返回：

```json
{
  "start": "2026-12-18",
  "end": "2026-12-25",
  "today": "2026-12-24",
  "days": {
    "records": 7,
    "sleep_minutes": {"avg": 450.0, "median": 455.0, "n": 6},
    "hrv_ms": {"avg": 54.9, "median": 55.0, "n": 7},
    "resting_hr": {"avg": 56.7, "median": 56.5, "n": 6},
    "steps": {"avg": 8966.7, "median": 9300.0, "n": 6}
  },
  "activities": {
    "count": 7,
    "by_type": {"cycling": 1, "running": 2, "strength": 1, "walk": 1, "walking": 1, "yoga": 1},
    "duration_min": {"total": 187.5, "avg": 37.5, "n": 5},
    "distance_km": {"total": 33.8, "avg": 5.63, "n": 6},
    "calories": {"total": 1550.0, "avg": 258.3, "n": 6}
  },
  "warnings": []
}
```

- `days.records`：区间内每日记录数（`date` 条数）。
- 每项指标：`n` 是非空样本数；`avg` = 平均值；`median` = 中位数（偶数个取中间两数平均）；`avg`/`median` 四舍五入到 **1 位小数**（真正的四舍五入 / ROUND_HALF_UP，不是 Python 内置 `round` 的银行家舍入；例如 10.25 → 10.3，10,10,10,11 的均值 10.25 → 10.3）；无样本时 `{"avg": null, "median": null, "n": 0}`（如实 `N/A`，**跳过空值不参与计算**）。
- 活动：`count` 是区间内活动总数；`by_type` 按小写类型计数（缺失类型记为 `"unknown"`）；`duration_min` / `distance_km` / `calories` 各自给 `total`、`avg`、`n`（只统计该字段非空的样本；无样本时 `total: 0.0`、`avg: null`、`n: 0`）。`distance_km` 保留 **2 位小数**，`duration_min` / `calories` 保留 **1 位小数**；`total`/`avg` 同样使用 ROUND_HALF_UP 四舍五入（如距离 0.125,0.125,0.005 → 总计 0.26、均值 0.09）。
- 空区间（无任何数据）正常返回：`records: 0`，各指标 `avg/median: null, n: 0`，活动 `count: 0`、`by_type: {}`、各 `total: 0.0`、`n: 0`；不报错。

### `stats()`

```json
{
  "data_dir": "/abs/path/to/health-data",
  "today": "2026-12-24",
  "daily": {"count": 10, "start": "2026-12-18", "end": "2026-12-29", "files": ["activities2.json", "daily.csv", "daily2.json"]},
  "activities": {"count": 9, "start": "2026-12-21", "end": "2026-12-27", "files": ["activities.csv", "activities2.json"]},
  "warnings": []
}
```

- `daily` / `activities` 的 `count` 分别是合并后的日期条数与活动条数；`start`/`end` 是数据中出现的最早/最晚日期（没有数据时为 `null`）；`files` 是实际贡献了对应类型数据的文件名（字典序/读取顺序；一个 JSON 文件可同时出现在两个列表里）。
- `warnings` 见上文；空目录会有一条 `no daily*/activities* CSV/JSON data files found in ...`。

## MCP 配置示例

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

- 这段配置**照抄即可启动**：`example-data/` 已随仓库提供（2026-12-24 附近 7 天每日数据 + 4 条活动，无凭据、不联网）。`--today 2026-12-24` 让默认 7 天窗口与示例数据对齐。
- 正式使用：把 `--data-dir` 换成你自己的健康数据目录（或删掉 `--data-dir` 并在启动目录放 `.garmin/health-data/`，或设 `env` 的 `AGENT_GARMIN_DIR`），并删掉 `--today`（默认用系统日期）或保留为你想固定的日期。
- `command` 建议写 `python3` 的绝对路径；脚本与 `--data-dir` 也建议绝对路径。
- 本地 stdio，不监听端口、不需要网络/鉴权；只读取本地文件；工具是否自动调用由 MCP 宿主决定。

## MCP 协议行为

- 传输：每行一条 JSON-RPC 2.0 消息（newline-delimited，不是 `Content-Length` 分帧）。
- 支持：`initialize`、`notifications/initialized`（无响应）、`tools/list`、`tools/call`、`ping`。
- 通知（无 `id`）一律不回复；`initialize` 回显客户端 `protocolVersion`（缺省 `2024-11-05`），`serverInfo.name = "garmin-lite"`，声明 `tools.listChanged=false`。
- JSON 解析失败 `-32700`（`id: null`）；未知方法 `-32601`；`tools/call` 的 `params`/`arguments` 结构错误 `-32602`。
- 未知工具、缺参、参数类型/范围非法、非法日期、`end <= start`、数据目录缺失（启动时）：作为**工具执行错误**返回 `isError: true`（启动期错误则退出码 2 / stderr `Error: ...`）。文件/坏行问题不会让工具报错，只进入 `warnings`。
- 单线程逐行处理；不支持 JSON-RPC 批量、resources、prompts、sampling、进度/取消通知。

## CLI 用法

```bash
# 以下示例使用仓库自带 example-data，可直接运行
python3 garmin_lite.py --data-dir ./example-data --today 2026-12-24 days
python3 garmin_lite.py --data-dir ./example-data days --start 2026-12-22 --end 2026-12-25 --limit 10
python3 garmin_lite.py --data-dir ./example-data day 2026-12-24
python3 garmin_lite.py --data-dir ./example-data --today 2026-12-24 activities
python3 garmin_lite.py --data-dir ./example-data activities --start 2026-12-22 --end 2026-12-25 --type RUNNING
python3 garmin_lite.py --data-dir ./example-data --today 2026-12-24 summarize
python3 garmin_lite.py --data-dir ./example-data --today 2026-12-24 stats

# 用环境变量指定数据目录（默认数据目录是 ./.garmin/health-data，不存在会报错）
AGENT_GARMIN_DIR=./example-data AGENT_GARMIN_DATE=2026-12-24 python3 garmin_lite.py days

# 显式范围不需要 --today；--data-dir 也可写在子命令后
python3 garmin_lite.py summarize --start 2026-12-18 --end 2026-12-25 --data-dir ./example-data

# 启动 MCP stdio 服务
python3 garmin_lite.py --data-dir ./example-data --today 2026-12-24 serve
```

- 子命令：`serve` / `days` / `day <date>` / `activities` / `summarize` / `stats`。
- 除 `serve` 外成功时输出 JSON（带缩进）；`warnings` 在 JSON 的 `warnings` 字段里，命令仍退出 0。
- `--data-dir` / `--today` 可写在子命令前或后（写在子命令后时优先）。
- 参数/校验/配置错误：stderr 输出 `Error: ...`（argparse 用法错误除外），退出码 2，stdout 为空。

## 测试

```bash
cd garmin-lite
python3 -m unittest discover -s tests -v
```

当前结果：**16 tests, OK**（0 失败；`-W error::ResourceWarning` 下同样通过）。测试全部使用临时 data-dir 与本地进程，**不访问外网**。覆盖：

- `list_days`：默认 7 天窗口（`--today` 注入）、显式范围、只给 start/只给 end、limit/total/truncated、最新在前、多文件按日期合并非空覆盖/空值不覆盖、缺失/非法数值为 `null`、全部字段齐全
- `get_day`：合并后的每日指标 + 当天多条活动排序、`start_time` 归一化（含偏移/无时区/`Z`/仅日期）、无数据日期返回 `daily: null` + 活动 `[]`、只有活动没有每日指标、坏日期报错
- `list_activities`：默认窗口、显式范围、类型大小写不敏感精确过滤、按日期/`start_time` 倒序、同 `start_time`/`null` 保持原读取顺序、limit/total/truncated、缺少 duration/calories 时的 `null`
- `summarize`：平均/中位数/步数/样本数计算、活动次数/类型计数/总时长/总距离/总热量、显式子区间、空区间如实返回 null 与 n=0、ROUND_HALF_UP 边界（10,10,10,11 → 均值 10.3；距离 0.125,0.125,0.005 → 总计 0.26 / 均值 0.09）
- `stats`：数据目录、每日/活动条数、各自日期范围、文件列表、9 条坏行 warning 的精确内容
- 健壮性：坏 JSON、缺列 CSV、空文件、非 UTF-8 文件、JSON 非对象行、无效 start_time、`NaN` 数值、camelCase 键（`sleepMinutes`、`restingHR`、`bodyBatteryMax`）、`spO2` 映射、空目录、缺失目录、warning 上限截断
- 日期/归一化辅助：默认窗口计算规则、只给 start/end、`end <= start` 报错、`YYYY-MM-DD` 校验、`AGENT_GARMIN_DATE` 注入与非法值
- 真实子进程 MCP：`initialize → notifications/initialized → tools/list → list_days/get_day/list_activities/summarize/stats → isError → ping`，含未知工具、坏日期、缺参、limit 0、`end <= start`、未知方法、坏 JSON、非法 params 后继续可用、stderr 为空；环境变量 `AGENT_GARMIN_DIR` / `AGENT_GARMIN_DATE`；缺失数据目录 / 坏 `--today` 启动失败
- CLI：`days`/`day`/`activities`/`summarize`/`stats`、`--data-dir`/`--today` 前置与后置、环境变量、`--today` 覆盖环境日期、默认 `.garmin/health-data` 路径、所有错误退出码 2 且 stdout 为空

## 已知限制与风险

- **仅限本地文件**：不直连 Garmin API、不自动同步、不解析 Garmin 原始导出全量格式（FIT、Connect 导出包、GPX 等）、不解析 Apple Health XML、不支持网络 URL 或云盘；数据需要你自己导出/整理成上述字段的 CSV/JSON。没有任何网络代码，也不读取 API key/凭据。
- **字段与单位**：只识别表中的字段（+ `start_time`/`date`）；未知列/键静默忽略；不做单位换算（`sleep_minutes` 按分钟、`weight_kg` 按 kg、`distance_km` 按 km、`duration_min` 按分钟、`hrv_ms` 按 ms 等，文件里是什么值就按什么值汇总）；不做合理范围/异常值校验或清洗（除 `NaN`/`Infinity`/非数字置 `null`）；不做重复活动去重；不做跨日/跨时区归并。
- **日期/时区**：每日指标只能按 `YYYY-MM-DD` 归档（不支持一天多条分时数据）；活动 `date` 取 `start_time` 的字面日期部分（不做时区换算，跨时区旅行时可能与你实际所在地日期不一致）；范围与 `--today` 都是日历日期、半开区间；默认"今天"取本机系统日期（服务器时区决定），跨时区请显式传 `--today` 或日期范围。
- **文件发现**：只扫描数据目录顶层、文件名以 `daily`/`activities` 开头且扩展名为 `.csv`/`.json` 的文件；不递归子目录；其它命名（如 `health.csv`、`sleep.json`）不会读取；只支持 UTF-8（含 BOM）；单文件 >10 MB 跳过；CSV 不适配非逗号分隔符/非 UTF-8 编码（如 GBK 导出会跳过并 warning）。
- **合并**：每日指标按文件名顺序合并非空字段（后读覆盖先读），文件名顺序决定优先级（例如 `daily2.json` 在 `daily.csv` 之后读取）；同一文件内重复日期也按非空覆盖合并；活动不去重、不排序合并；不支持通过配置指定文件顺序或合并策略。
- **坏数据**：坏行/坏文件只通过 `warnings` 报告（最多 200 条 + 截断提示），不阻止其它数据加载；错误定位是 CSV 物理行号或 JSON 数组 1-based 下标；超过上限的 warning 被丢弃（只保留截断标记）；不校验数据真伪/来源。
- **性能/规模**：每次调用重新读取并解析全部匹配文件（无缓存/索引）；数据量很大时每次调用都会变慢；MCP 单线程；结果只有 `limit`/`truncated`，没有游标分页；`summarize` 一次性内存聚合。
- **医疗/隐私**：输出仅为本地文件数值的统计，**不构成医疗建议、诊断或健康评估**；缺失值显示为 `null`/`n: 0`，不做推断；数据始终留在本机（stdio 本地进程），但请自行保护数据目录与机器访问权限；`.gitignore` 已忽略 `.garmin/` 与本地数据库，`example-data/` 是虚构示例，不含真实健康数据。
- **MCP 范围**：只有 tools 与 ping；换行分隔帧、无批量请求、`initialize` 直接回显客户端版本；没有 resources/prompts；`data-dir` 缺失在启动时直接失败（不会静默空数据）。
- **Python 版本与平台**：本地在 Python 3.15.2 上实测；声明支持 Python 3.9+，CI 覆盖 3.9、3.12、3.13；其它版本和平台未逐一验证。
