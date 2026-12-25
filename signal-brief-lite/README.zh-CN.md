# signal-brief-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

[![signal-brief-lite on Glama](https://glama.ai/mcp/servers/zzhjjd100-dot/signal-brief-lite/badges/score.svg)](https://glama.ai/mcp/servers/zzhjjd100-dot/signal-brief-lite)

**解决什么问题：** 把 RSS/Atom 订阅变成每天一份可读早报——抓取入库、跨源去重、生成 Markdown 早报，还能看每日热点榜、追踪关注话题；不调用 LLM API。

**快速开始：** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/signal-brief-lite && python3 signal_brief_lite.py --help`

一个给 AI agent 用的**个人信息早报 MCP 插件**（精简版）：本地抓取 RSS 2.0 / Atom 订阅源 → 去重入库 → 生成 Markdown 早报、**每日热点榜**和**话题追踪**报告。**只用 Python 3 标准库，零第三方依赖；不调用任何 LLM API、不抓全文正文、不提供 Web UI。**

> 灵感来源：[ChengTang1205/signal-brief](https://github.com/ChengTang1205/signal-brief) 的"RSS 聚合 + 去重 + 简报 + MCP"思路。本项目是独立的 Python 实现，**未复制其源代码或 README 文字**。

属于 [mcp-plugins](../README.md) 合集。· [English README](README.md)

## 功能

- 订阅源：`feeds.json`（列表或 `{"feeds": [...]}`）或 OPML；也可通过 `add_feed` 写入 SQLite。配置在启动和每次 `refresh` 时同步进数据库。
- 抓取：`urllib` + 超时（默认 15s）+ 自定义 User-Agent + 响应大小上限（2 MB，压缩前后都限）；支持 gzip/deflate 响应。**单源失败不影响其它源**，错误写入 `feeds.last_error` 和 `fetch_log`。
- 解析：RSS 2.0、Atom（另兼容 RSS 1.0/RDF 的条目结构）；清洗 HTML 摘要、截断到 600 字符。
- 去重：规范化链接、标题归一化 SHA-256（同一 UTC 日内）、以及中英文 bigram/词 token 的 Jaccard 近似去重（阈值 0.70，同日、两边各 ≥3 token）；同一天跨源重复尽量合并并记录多来源。
- 存储：SQLite 表 `feeds` / `items` / `fetch_log` / `topics`；条目字段含 `guid`、`link`、`title`、`source`、`published_at`、`summary`、`category`、`fetched_at`、`dedup_key` 等；`topics` 保存关注的话题（`keyword`、`keyword_norm`、`created_at`）。旧版（0.1.0）数据库打开时通过 `CREATE TABLE IF NOT EXISTS` 自动补建 `topics` 表。
- MCP 工具（9 个）：`add_feed`、`list_feeds`、`refresh`、`list_items`、`search_items`、`build_brief`、`stats`、`hot_topics`、`track_topic`。
- 早报：`build_brief` 输出 Markdown（标题 / 来源 / 时间 / 链接 / 去重后摘要），按分类分组；**只使用订阅源自带的描述作为摘要，不调用 LLM**——需要 AI 摘要/改写由宿主 Agent 负责。
- 每日热点榜：`hot_topics` 从时间窗口（默认最近 24 小时；可传 `hours` 或 `since`）内已入库条目的**标题**中找出反复出现的话题，默认 Top 10。英文按词/相邻双词，中文按 2–4 字 n-gram 并用停用词、虚词切段；同一标题分组去重、合并来源计数；按出现次数、来源多样性、新鲜度打分；每个话题输出出现次数、来源数、来源分布、分数/新鲜度与 1–2 条代表条目（标题/来源/时间/链接）。
- 话题追踪：`track_topic` 管理关注关键词（SQLite `topics` 表，含 `created_at`）并查询单个话题（关注与否都行）或全部关注话题：窗口内命中条目数、来源分布、代表标题、按天分组和时间线。匹配为 AND 语义（英文词 + 中文相邻二元组），在标题/摘要/来源/分类上查；不调 LLM、不联网。
- CLI：`serve` / `add-feed` / `list-feeds` / `refresh` / `list` / `search` / `brief` / `stats` / `hot-topics` / `add-topic` / `remove-topic` / `list-topics` / `track-topic`。
- MCP stdio（换行分隔 JSON-RPC 2.0）：`initialize`、`notifications/initialized`、`tools/list`、`tools/call`、`ping`；stdout 只输出 JSON-RPC；工具错误 `isError: true`。

## 文件

| 文件 | 说明 |
| --- | --- |
| `signal_brief_lite.py` | 全部实现（解析、去重、SQLite、早报、MCP 服务、CLI） |
| `tests/test_signal_brief.py` | 33 个 unittest（本地 `ThreadingHTTPServer` 夹具 + 固定时钟，不依赖外网；覆盖热点榜、话题追踪、新 MCP/CLI 命令） |
| `README.md` | 英文 README |
| `README.zh-CN.md` | 中文 README（本文件） |
| `LICENSE` | MIT |
| `.gitignore` | 忽略缓存与本地数据 |
| `pyproject.toml` | Python 打包元数据（控制台命令 `signal-brief-lite`） |
| `Dockerfile` | 最小 stdio 容器镜像（带 MCP Registry OCI 归属标签） |
| `server.json` | MCP Registry 清单（已发布：`io.github.zzhjjd100-dot/signal-brief-lite`，通过 GHCR OCI 镜像） |

## 环境要求

- Python 3.9+（仅标准库：`urllib`、`sqlite3`、`xml.etree.ElementTree`、`json`、`html.parser`、`zlib` 等）。
- 本地验证环境：Python 3.15.2；CI 测试 Python 3.9、3.12、3.13。

## 安装

无需 `pip install` 即可从仓库运行：

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/signal-brief-lite
python3 signal_brief_lite.py --help
```

（可选）`chmod +x signal_brief_lite.py`。

（可选）从本地目录安装为命令：

```bash
python3 -m pip install .
signal-brief-lite --help
```

已发布到官方 MCP Registry：`io.github.zzhjjd100-dot/signal-brief-lite`（OCI 镜像 `ghcr.io/zzhjjd100-dot/signal-brief-lite:0.2.0`）。

### 默认路径与配置

| 配置 | 解析顺序 |
| --- | --- |
| SQLite 数据库 | `--db PATH` → 环境变量 `AGENT_SIGNAL_DB` → `./.signal-brief/signals.sqlite3`（相对当前工作目录，目录不存在会自动创建） |
| 订阅源文件 | `--feeds PATH` → 环境变量 `AGENT_SIGNAL_FEEDS` → `./.signal-brief/feeds.json` |
| 抓取超时 | `--timeout SECONDS` → 环境变量 `AGENT_SIGNAL_TIMEOUT` → 15 秒（范围 0–120，不含 0） |

`--db` / `--feeds` 可写在子命令前或后（写在子命令后时优先）。默认的 `feeds.json` 不存在时视为没有文件订阅（不报错）；**显式**指定的 `--feeds` 或 `AGENT_SIGNAL_FEEDS` 不存在、格式错误时直接报错（CLI 退出码 2，MCP 启动失败写 stderr）。`--timeout` 是全局参数，只能写在子命令前。

未传 `--feeds` 时，默认路径 `./.signal-brief/feeds.json` 相对**服务进程的当前工作目录**（不一定是本目录）；在 MCP 宿主里若想稳定使用文件订阅源，请显式传绝对路径 `--feeds` 或设置 `AGENT_SIGNAL_FEEDS`。订阅源也可以完全不用文件，直接用 `add_feed` 写入 SQLite。

### feeds.json 格式

```json
[
  {"url": "https://example.com/tech.xml", "name": "科技日报", "category": "科技"},
  {"url": "https://example.com/world.atom", "name": "World", "category": "国际"},
  "https://example.com/plain.xml"
]
```

- 顶层也可以是 `{"feeds": [...]}`；条目可以是字符串（仅 URL）或对象；`name` 缺失时可用 `title`；`name`/`category` 可省略。
- 只接受 `http` / `https` URL；不允许空白字符。
- 文件以 `.json` 结尾按 JSON 解析；以 `.opml`/`.xml` 结尾或以 `<` 开头按 OPML 解析；空文件视为没有订阅。
- 每次 `refresh` 会重新读取订阅文件并合并进数据库：文件里的 `name`/`category` 非空时覆盖数据库同 URL 的值；**从文件删掉某源不会自动从数据库删除**（用 `add_feed` 手动加的源也不会写回文件）。
- 文件大小上限 1 MB。

### OPML 格式

```xml
<opml version="2.0">
  <body>
    <outline text="科技">
      <outline type="rss" text="科技日报" xmlUrl="https://example.com/tech.xml"/>
    </outline>
    <outline type="rss" text="Atom 示例" xmlUrl="https://example.com/atom.xml" category="科学"/>
  </body>
</opml>
```

- 读取所有带 `xmlUrl` 的 `<outline>`；名称取 `title` 或 `text`；分类优先取条目自身的 `category` 属性，否则继承最近一层分组 outline 的 `text`/`title`，再否则为空。
- 非法 XML 或非法 URL 报错。

## MCP 配置示例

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

- 这段配置**照抄即可启动**：不需要预先创建 `feeds.json` 或 `.signal-brief/` 目录（数据库父目录会自动创建；默认 `.signal-brief/feeds.json` 缺失时按"无文件订阅"启动，不报错）。示例里故意不传 `--feeds`。
- `command` 建议写 `python3` 的绝对路径；脚本、`--db` 也建议绝对路径。也可把 `--db` 换成 `env` 里的 `AGENT_SIGNAL_DB`。
- 订阅源有两种添加方式：
  1. 启动后用 MCP 工具 `add_feed` 登记（写入 SQLite，之后 `refresh` 抓取）；
  2. 用文件：按上面的 `feeds.json` 或 OPML 格式创建一个真实存在的文件（例如 `/path/to/signal-brief-lite/feeds.json`），在 `args` 的 `"serve"` 前加 `"--feeds", "/path/to/signal-brief-lite/feeds.json"`，或设置 `env` 里的 `AGENT_SIGNAL_FEEDS`。**显式指定的 feeds 文件必须已存在**，否则启动失败；不传时默认路径相对服务进程工作目录，不保证指向本目录。
- 本地 stdio，不监听端口、不需要鉴权；是否需要联网取决于环境（抓取订阅源需要访问对应 URL）。工具是否自动调用由 MCP 宿主决定。
- 第一次使用建议调用顺序：`add_feed`（可选）→ `refresh` → `build_brief` / `list_items` / `hot_topics`；用 `track_topic(action="add")` 加关注词，再用 `track_topic(action="report")` 查命中。`build_brief`、`hot_topics`、`track_topic` 都**不会**自动联网刷新。

## 工具表

`tools/call` 返回 `content: [{"type": "text", "text": "..."}]`；除 `build_brief` 返回 Markdown 外，其余 `text` 都是带缩进的 JSON（中文不转义）。工具执行错误返回 `isError: true`，文本以 `Error:` 开头。

### `add_feed(url, name?, category?)`

登记订阅源到 SQLite（**不立即抓取**，也不写回 feeds.json）。返回：

```json
{"created": true, "updated": false, "feed": {"id": 1, "url": "...", "name": "手动源", "category": "科技", "created_at": "...", "last_fetched_at": null, "last_error": null, "last_item_count": 0}}
```

- 同 URL 再次登记：`created: false`；只有提供的 `name`/`category` 非空时才更新对应字段（`updated` 表示是否有字段变化）。
- URL 必须是 http/https 且无空白；`name` 上限 120 字符，`category` 上限 60 字符；非字符串报错。

### `list_feeds()`

返回 `{"feeds": [...], "count": n}`，每项字段：`id`、`url`、`name`、`category`、`created_at`、`last_fetched_at`、`last_error`、`last_item_count`（按 `id` 排序）。

### `refresh()`

同步订阅文件 → 依次抓取所有已登记源 → 解析/去重/入库。**单个源失败不会抛出工具错误**，而是记录在结果和数据库中。返回：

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
    {"url": "https://.../tech.xml", "name": "科技日报", "ok": true, "fetched": 4, "new": 4, "merged": 0, "error": null}
  ]
}
```

- `fetched` 是本次解析出的条目总数；`new_items` 是新入库条目数；`merged_items` 是被合并进已有条目的重复数。
- 每个源的抓取结果写入 `fetch_log` 并更新 `feeds.last_fetched_at` / `feeds.last_error` / `feeds.last_item_count`。
- 没有订阅源时正常返回全 0 结果。
- 订阅源没有配置 `name` 时，首次成功抓取会用 feed 标题（再退回到主机名）作为来源名并回填 `feeds.name`。

### `list_items(since?, category?, limit?)`

- `since`：相对时长（`24h` / `7d` / `2w`，支持 h/d/w）或 ISO-8601 时间戳（无时区按 UTC，仅日期按当天 00:00 UTC）；对 `effective_at` 做 `>=` 过滤。
- `category`：按分类过滤（ASCII 大小写不敏感）。
- `limit`：默认 50，范围 1–500。
- 返回 `{"items": [...], "count": 本页条数, "total": 过滤后总数, "since": 归一化后的 since 或 null, "category": ...}`，按 `effective_at` 降序、`id` 降序。

条目字段：

```json
{
  "id": 1,
  "guid": "tech-openai-gpt5",
  "link": "https://example.com/gpt5?utm_source=rss&id=1#frag",
  "title": "OpenAI 发布 GPT-5 模型",
  "source": "科技日报",
  "sources": ["科技日报", "创投观察"],
  "summary": "OpenAI 发布了 GPT-5 模型 & 新功能。",
  "category": "科技",
  "published_at": "2026-12-24T10:00:00Z",
  "effective_at": "2026-12-24T10:00:00Z",
  "fetched_at": "2026-12-24T12:00:00Z",
  "dedup_key": "title:2026-12-24:9c1e..."
}
```

- `source` 是首次入库的来源；`sources` = 首次来源 + 合并进来的其它来源（`merged_sources` 列）。
- `published_at` 缺失时为 `null`；`effective_at` = `published_at` 或 `fetched_at`（过滤、排序、早报窗口都用它）。

### `search_items(query, limit?)`

对已入库条目的 `title` / `summary` / `source` / `category` 做词法搜索，返回 `{"query": ..., "items": [...每条多一个 "score"...], "count": n}`。

- 查询词元：ASCII 字母数字词（权重 2）；连续中文：单字查询按单字（权重 1），多字中文按相邻二元组（权重 2，不再拆单字，避免「芯片」因「照片」的「片」误命中）。
- 文档词元：ASCII 词、中文单字与相邻二元组（覆盖标题/摘要/来源/分类）。`score` = 覆盖到的查询词元权重和 + 标题命中额外加一次同权重（标题优先），按 `score`、`effective_at`、`id` 降序。
- `query` 必须是非空字符串；`limit` 默认 20，范围 1–200；纯标点查询返回空结果。
- 每次线性扫描全部条目（无索引/FTS）。

### `build_brief(hours=24, limit=10, category?)`

从数据库生成 Markdown 早报（**不联网刷新、不调用 LLM**）。`hours` 默认 24（范围 1–8760），`limit` 默认 10（范围 1–100），`category` 可选。格式：

```markdown
# 信息早报 · 2026-12-24（最近 24 小时）

窗口内共 6 条（跨源去重后），展示最近 6 条。

## 科学

- **量子计算新进展**
  - 来源：Atom 示例 · 2026-12-24 08:00 UTC
  - 摘要：研究人员展示了新的量子纠错方案。
  - 链接：https://atom.example.com/quantum

## 科技

- **OpenAI 发布 GPT-5 模型**
  - 来源：科技日报 / 创投观察 · 2026-12-24 10:00 UTC
  - 摘要：OpenAI 发布了 GPT-5 模型 & 新功能。
  - 链接：https://example.com/gpt5?utm_source=rss&id=1#frag
```

- 过滤：`effective_at >= now - hours`（可选 `category`）；`total` 是窗口内去重后的总条数，`limit` 取最近 N 条（按 `effective_at` 降序）。
- 分类按名称（Unicode）排序，分类内按时间降序；标题空显示「（无标题）」，摘要空显示「（无摘要）」，链接空显示「（无链接）」。
- 时间显示为 UTC（`YYYY-MM-DD HH:MM UTC`）；无条目时仍输出标题和提示「最近 N 小时内没有符合条件的条目。」
- 摘要 = 订阅源自带描述（去 HTML、压缩空白、截断到 600 字符），**不是 AI 摘要**；需要 AI 提炼/翻译由宿主 Agent 在拿到早报后完成。
- 返回文本以换行结尾。

### `stats()`

```json
{
  "feeds": 2,
  "items": 7,
  "categories": {"科技": 4, "科学": 3},
  "sources": {"科技日报": 4, "Atom 示例": 3},
  "last_item_at": "2026-12-24T12:00:00Z",
  "last_refresh_at": "2026-12-24T12:00:00Z",
  "feeds_with_errors": 0,
  "errors": []
}
```

`errors` 列出最近一次抓取失败的源：`{"url", "name", "error", "last_fetched_at"}`。`sources` 按条目的首次来源计数。

### `hot_topics(hours?, since?, limit?, min_count?, min_sources?)`

从时间窗口内已入库条目的**标题**中找出被反复提到的话题/关键词并排序。纯标准库启发式，不调 LLM、不联网。

- **时间窗口**：默认最近 24 小时；`hours`（1–8760）与 `since`（`24h` / `7d` / `2w` 或 ISO-8601）二选一，同时传会报错；过滤 `effective_at >= cutoff`。
- **数量与阈值**：`limit` 默认 10（1–50）；`min_count` 默认 2（1–1000）= 至少被多少个不同（分组后）标题提到；`min_sources` 默认 2（1–500）= 至少多少个不同来源。单源爆发可传 `min_sources=1`，想放宽到出现一次可传 `min_count=1`。
- **标题分组**：窗口内条目先按归一化标题分组（无标题时退回规范化链接/行 id）；同一标题只计一次，来源取并集。入库时已合并的跨源重复条目会贡献它的全部 `sources`；来源计数按标题组去重，不重复计。
- **候选词**：
  - 英文：字母数字词（≥2 字符，`GPT-5` 这类连字符复合词保持为一个 token；排除纯数字、英文停用词）以及相邻两个合格词组成的双词短语（中间隔着停用词就不组成短语）。
  - 中文：连续汉字串内的 2–4 字 n-gram。先屏蔽多字停用词（`公司`、`发布`、`报告`…）和单字虚词（`的`、`了`、`与`…）覆盖的位置，只在长度 ≥2 的干净片段里取 n-gram（例如「苹果发布新品手机」会得到「苹果」「新品」「手机」「新品手机」，以及「品手」「新品手」「品手机」等重叠 2–3 字 n-gram；不会出现「果发」）。
  - 通用新闻词（`AI`、`company`/`公司`、`launch`/`发布`、`report`/`报告`、`today`/`今日` 等）、纯数字、单个汉字、单个拉丁字母都不会成为话题。
- **排序公式**：每个词 `count` = 含它的分组标题数，`source_count` = 不同来源数，`freshness` = 这些标题的 `1 / (1 + age_hours / 24)` 均值，`score = count * (1 + 0.5 * (source_count - 1)) * (0.7 + 0.6 * freshness)`。按 score、count、source_count、词更长、freshness、词本身排序；已选话题会压制相同、中文包含关系、英文 token 子集/超集的候选（例如「芯片」会压掉「国产芯片」；「OpenAI GPT-5」排第一时会压掉「OpenAI」和「GPT-5」）。
- **代表条目**：最新 1–2 条；第二条优先选不同首次来源的条目。字段：`title`、`source`、`sources`、`published_at`、`effective_at`、`link`。
- **返回**：`generated_at`、`window`、`cutoff`、`limit`、`min_count`、`min_sources`、`raw_items_in_window`（库内行数）、`items_in_window`（分组后标题数）、`topics`、`count`（返回话题数）。
- 每个话题：`rank`、`topic`（最常用的大小写/写法，如 `OpenAI`、`GPT-5`）、`count`、`source_count`、`sources`（`[{source, count}]`，按次数降序、名称升序）、`freshness`、`score`、`latest_at`、`representative_items`。
- 空库/空窗口返回 `topics: []`、`count: 0`。只处理英文与中文（汉字）：不做词干/词形还原、同义词、语义聚类；纯标点标题不产生候选。

示例（本 README 演示库的实跑结果；下面是一条实际返回的话题对象，完整一次运行还有 3 个话题）：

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

同一次运行：`window: {"hours": 24}`、`cutoff: "2026-12-23T06:26:06Z"`、`limit: 10`、`min_count: 2`、`min_sources: 2`、`raw_items_in_window: 11`、`items_in_window: 11`、`count: 4`，话题依次为 `芯片`（4 次 / 3 来源）、`OpenAI`（3/3）、`GPT-5`（3/3）、`量子计算`（2/2）。演示库混合了 3 个来源的中文芯片新闻、3 个来源的英文 GPT-5 新闻、2 个来源的量子新闻，以及「AI 公司发布…」这类被过滤掉的泛词噪音。

### `track_topic(action, topic?, hours?, since?)`

一个 MCP 工具同时管关注列表和话题报告；CLI 的 `add-topic` / `remove-topic` / `list-topics` / `track-topic` 走同一套逻辑。

| `action` | 必填 | 行为 |
| --- | --- | --- |
| `add` | `topic` | 添加关注关键词（中英文均可）。同关键词（忽略大小写/全半角/首尾与多余空白）再次添加返回 `created: false`；写法不同则更新显示 `keyword` 并返回 `updated: true`。 |
| `remove` | `topic` | 删除关注关键词 → `{"removed": true|false, "topic": ...}`（幂等，不存在不报错）。 |
| `list` | — | `{"topics": [{"id", "keyword", "created_at"}...], "count": n}`，按 id 排序。 |
| `report` | — | 查 `topic`（关注与否都行，`watched` 标明）或省略 `topic` 查全部关注话题。 |

- **关键词规则**：NFKC + 压缩空白，1–80 字符，至少含一个字母/数字/汉字。存 SQLite `topics` 表（`keyword`、`keyword_norm` UNIQUE、`created_at` UTC）。`add`/`remove` 返回 `{"created", "updated", "topic"}` / `{"removed", "topic"}`。
- **匹配**：话题的所有词法项都必须在条目 token 集合里（AND）——英文按小写词，多字中文用全部相邻二元组（单字中文用该字）；条目 token 来自 `title` + `summary` + `source` + `category`（与 `search_items` 同一分词）。因此 `量子计算` 需要同时有 `量子`、`子计`、`计算`（只含「量子」和「计算」但不连在一起的标题不命中）；`OpenAI` / `GPT-5` 不区分大小写；纯标点话题会报错。
- **时间窗口**：默认最近 24 小时；`hours`（1–8760）或 `since`，同时传报错。
- **报告字段**（每个话题）：`keyword`、`watched`、`created_at`（未关注为 null）、`count`（窗口内命中的入库条目数）、`source_count`、`sources`（`[{source, count}]`：含该来源的命中条目数，合并来源也计入）、`first_seen_at`、`last_seen_at`、`representative_items`（最新最多 3 条；第 2 条优先不同首次来源，第 3 条按时间补齐）、`by_day`（UTC 日期升序：`date`、`count`、`source_count`、`sources`）、`timeline_total`、`timeline`（按时间升序的最近 ≤50 条命中：`date`、`effective_at`、`title`、`source`、`sources`、`link`）。无命中时字段结构不变，次数为 0、列表为空、时间为 null。
- 顶层：`generated_at`、`window`、`cutoff`、`topics`、`count`（话题报告数）。没有关注话题且未传 `topic` 时返回 `topics: []`、`count: 0`。

示例（演示库实跑；下面只摘出第一个话题报告的部分字段，`representative_items`（3 条）与 `timeline`（5 条）为简洁省略，完整响应中包含）：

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

同一次演示中，关注 `芯片` 和 `OpenAI` 后不带 `topic` 调用 `track_topic` 返回两个关注话题报告：`芯片` 命中 5 条 / 3 来源，`OpenAI` 命中 3 条 / 3 来源，`watched` 均为 true。注意热点榜只统计**标题**（`芯片` 4 次），话题追踪还会查摘要（「苹果发布新品手机」的摘要是「搭载新芯片」，所以 `芯片` 命中 5 条）。

## 去重规则（详细）

按以下顺序判断一条新解析出的条目是否为重复：

1. **规范化链接相同**：`normalize_link` 小写 scheme/host、去掉 `www.`、默认端口、fragment、结尾 `/`，去掉跟踪参数（`utm_*` 及 `fbclid`、`gclid`、`msclkid`、`mc_cid`、`mc_eid`、`igshid`、`yclid`、`mkt_tok`、`spm`、`scm`、`ref_src`、`ref_url` 等），剩余查询参数排序；**保留路径大小写**。链接匹配**不按天限制**（同一篇文章隔天转载仍合并）。
2. **同源同 guid**：`guid` 非空且 `source` 相同（同一订阅源重复抓取）。
3. **标题归一化 hash 相同且同一 UTC 日**：`normalize_title` = NFKC + 小写 + 只保留字母/数字/汉字；`title_hash` = SHA-256；`pub_day` = `effective_at` 的 UTC 日期。
4. **近似标题（Jaccard）且同一 UTC 日**：标题 token = ASCII 词 + 连续中文的相邻二元组（原始标题经 NFKC + 小写）；两边 token 数都 ≥ 3 且 `Jaccard = |A∩B| / |A∪B| ≥ 0.70`。
   - 例：「OpenAI launches GPT-5 model」vs「OpenAI officially launches GPT-5 model」= 5/6 ≈ 0.833 → 合并；vs「OpenAI launches GPT-5 pricing」= 4/6 ≈ 0.667 → 不合并。
   - 例：「国产芯片突破」vs「国产芯片突破（快讯）」= 5/6 ≈ 0.833 → 合并；「苹果发布新品手机」vs「苹果发布新品平板」= 5/9 ≈ 0.556 → 不合并。

**合并行为**：不新增行；保留首次入库条目的标题、链接、摘要、来源、分类；把新来源追加到 `sources`；补齐原先为空的摘要/链接/guid/`published_at`（补齐 `published_at` 时同步更新 `effective_at` 与 `pub_day`）。所以早报里一条重复新闻只出现一次，来源显示为「A / B」。

`dedup_key` 记录该条目的去重身份：有标题时 `title:<pub_day>:<title_hash>`；否则有链接时 `link:<sha256(normalized_link)>`；否则 `guid:<sha256(source|guid)>`；否则 `raw:<sha256(标题|链接|guid|发布时间)>`。

## 时间与存储

- 所有时间以 UTC 存储：`YYYY-MM-DDTHH:MM:SSZ`（秒精度）。RSS 的 RFC 822 时间与 Atom 的 ISO-8601 时间都归一化到 UTC；无时区按 UTC；只认 `published`（RSS 为 `pubDate`，另兼容 `dc:date`），Atom 无 `published` 时退回 `updated`。解析失败视为无发布时间。
- 同一天 = UTC 日历日（`pub_day`），不是本地时区。
- `fetch_log` 记录每次每个源的抓取结果（`feed_url`、`fetched_at`、`ok`、`items_fetched`、`items_new`、`items_merged`、`error`）。
- `topics` 保存关注关键词（`id`、`keyword`、`keyword_norm` UNIQUE、`created_at`），用 `CREATE TABLE IF NOT EXISTS` 创建，所以 0.1.0 的数据库可直接打开并自动补表。热点榜和话题报告按需从 `items` 计算，不额外持久化。

## MCP 协议行为

- 传输：每行一条 JSON-RPC 2.0 消息（newline-delimited，不是 `Content-Length` 分帧）。
- 支持：`initialize`、`notifications/initialized`（无响应）、`tools/list`、`tools/call`、`ping`。
- 通知（无 `id`）一律不回复；`initialize` 回显客户端的 `protocolVersion`（缺省 `2024-11-05`），`serverInfo.name = "signal-brief-lite"`，声明 `tools.listChanged=false`。
- JSON 解析失败 `-32700`（`id: null`）；未知方法 `-32601`；`tools/call` 的 `params`/`arguments` 结构错误 `-32602`。
- 未知工具、缺参、类型/范围不合法、URL 非法、订阅文件损坏等作为**工具执行错误**（`result` 带 `isError: true`）；`refresh` 中单个源抓取失败不算工具错误，记在返回值与数据库里。
- 启动时订阅文件损坏或 `--db`/`--feeds`/超时非法：CLI 退出码 2、stderr `Error: ...`、stdout 为空。
- 单线程逐行处理，不支持 JSON-RPC 批量、resources、prompts、sampling、进度/取消通知。

## CLI 用法

以下示例在仓库目录内执行，**不需要预先准备 `feeds.json`**（不传 `--feeds` 时默认 `.signal-brief/feeds.json` 缺失不会报错；数据库和目录会自动创建）。示例 URL `https://example.com/feed.xml` 只是占位地址，请换成真实 RSS/Atom 地址；用占位地址执行 `refresh` 会把它记为单源抓取失败，但命令仍正常返回、不影响其它源。

```bash
# 登记订阅源（写入 SQLite，不立即抓取；输出 JSON）
python3 signal_brief_lite.py --db ./signals.sqlite3 add-feed "https://example.com/feed.xml" --name "示例源" --category "科技"
python3 signal_brief_lite.py --db ./signals.sqlite3 list-feeds

# 抓取（输出 JSON；单源失败不中断）
python3 signal_brief_lite.py --db ./signals.sqlite3 refresh

# 查看 / 搜索（输出 JSON）
python3 signal_brief_lite.py --db ./signals.sqlite3 list --since 24h --category 科技 --limit 20
python3 signal_brief_lite.py --db ./signals.sqlite3 search "芯片" --limit 10

# 早报（Markdown 输出到 stdout）
python3 signal_brief_lite.py --db ./signals.sqlite3 brief --hours 24 --limit 10
python3 signal_brief_lite.py --db ./signals.sqlite3 brief --hours 48 --category 科技

# 统计（JSON）
python3 signal_brief_lite.py --db ./signals.sqlite3 stats

# 每日热点榜（JSON；默认最近 24h、Top 10、至少 2 个标题、2 个来源）
python3 signal_brief_lite.py --db ./signals.sqlite3 hot-topics
python3 signal_brief_lite.py --db ./signals.sqlite3 hot-topics --hours 48 --limit 5 --min-count 2 --min-sources 2
python3 signal_brief_lite.py --db ./signals.sqlite3 hot-topics --since 7d --min-sources 1

# 关注话题：添加 / 列表 / 查询 / 删除（JSON）
python3 signal_brief_lite.py --db ./signals.sqlite3 add-topic "芯片"
python3 signal_brief_lite.py --db ./signals.sqlite3 add-topic "OpenAI"
python3 signal_brief_lite.py --db ./signals.sqlite3 list-topics
python3 signal_brief_lite.py --db ./signals.sqlite3 track-topic "芯片" --hours 24
python3 signal_brief_lite.py --db ./signals.sqlite3 track-topic          # 全部关注话题
python3 signal_brief_lite.py --db ./signals.sqlite3 track-topic "OpenAI" --since 48h
python3 signal_brief_lite.py --db ./signals.sqlite3 remove-topic "芯片"

# 启动 MCP stdio 服务（可用 AGENT_SIGNAL_DB 代替 --db）
python3 signal_brief_lite.py --db ./signals.sqlite3 serve
```

如果要用文件管理订阅源，先按上面的 `feeds.json` 或 OPML 格式创建一个**真实存在**的文件（例如 `./signal-feeds.json`），再用 `--feeds` 指定；显式 `--feeds` 路径不存在会报错：

```bash
# 可选：文件订阅源（先创建 ./signal-feeds.json，示例 URL 请换成真实源）
python3 signal_brief_lite.py --db ./signals.sqlite3 --feeds ./signal-feeds.json list-feeds
python3 signal_brief_lite.py --db ./signals.sqlite3 --feeds ./signal-feeds.json refresh
```

- 子命令：`serve` / `add-feed` / `list-feeds` / `refresh` / `list` / `search` / `brief` / `stats` / `hot-topics` / `add-topic` / `remove-topic` / `list-topics` / `track-topic`。
- 除 `brief` 输出 Markdown 外，其余子命令成功时输出 JSON（`list` / `search` 的条目在 `items` 字段里；`hot-topics` / `track-topic` 的话题对象在 `topics` 字段里）。
- 参数/校验/配置错误：stderr 输出 `Error: ...`（argparse 用法错误除外），退出码 2，stdout 为空。

## 测试

```bash
cd signal-brief-lite
python3 -m unittest discover -s tests -v
```

当前结果：**33 tests, OK**（0 失败；`-W error::ResourceWarning` 下同样通过）。测试全部使用本地 `127.0.0.1` 临时端口上的 `ThreadingHTTPServer` 夹具和可注入/固定时钟，**不访问外网**。覆盖：

- RSS 2.0 / Atom 解析：HTML 清洗、实体解码、相对链接、`published`/`updated`/`pubDate`、缺失日期、长摘要截断、空条目过滤、格式错误与非法 XML
- 链接规范化、标题归一化/hash、token 与 Jaccard 阈值边界（中文与英文的合并/不合并样例）、`since` 解析
- `feeds.json`（列表 / `{"feeds": [...]}` / 字符串条目）与 OPML（嵌套分组继承分类）加载、错误输入、配置同步覆盖与显式缺失报错
- 抓取刷新：RSS + Atom 入库字段与排序、`list_items` 的 `since`/`category`/`limit`、单源 500/坏 XML 不影响其它源且记录错误、重复刷新幂等合并
- 去重：同日跨源标题合并、中英文 Jaccard 合并/不合并、链接参数规范化合并、跨日同名不合并、`sources` 合并
- `add_feed` 新建/更新/校验、OPML 源、改写 feeds.json 后刷新同步
- 超时（慢源快速失败）、响应大小上限（patch 上限）、gzip 响应解压
- `build_brief`：24h 窗口、分类过滤、limit 截断、1h 窗口、空结果提示、字段与分组格式；`search_items` 中文/英文/大小写/limit/空结果/校验
- 热点榜（固定数据/时钟）：中英文多来源排序、标题/来源计数、大小写显示、代表条目与来源多样性、合并来源计数、时间窗口（`hours` / `since`）、新鲜度排序、`limit` / `min_count` / `min_sources`、跨日同名标题分组、停用词/单字过滤（全是泛词标题时无话题）、空库与参数校验
- 热点分词/匹配单元测试（英文词/双词与停用词阻断、中文停用词/虚词切段、中文短语 AND 语义）
- 话题追踪：添加 / 列出 / 删除、重复关键词（大小写/空白）处理、created_at、参数校验；中英文话题报告（窗口命中数、来源分布、代表条目、按天分组、时间线、空结果、关注/未关注、全部关注）；非法参数
- 旧库升级：在已有数据库上删掉 `topics` 表再重新打开会自动补建，条目与热点榜仍可用
- 真实子进程 MCP：`initialize → notifications/initialized → tools/list → add_feed/list_feeds/refresh/list_items/search_items/build_brief/stats → 错误 isError → ping`，含未知工具、未知方法、坏 JSON、非法 params 后服务继续可用、stderr 为空；默认路径 + `AGENT_SIGNAL_DB`；坏 feeds / 缺失 feeds 启动失败；新增 `hot_topics` 与 `track_topic`（add/list/report/remove 与错误处理）
- CLI：全部 13 个子命令、`--db`/`--feeds` 前置与后置、`AGENT_SIGNAL_DB` / `AGENT_SIGNAL_FEEDS`、默认 `.signal-brief` 路径、Markdown 早报、`--version` 0.2.0、新增热点榜/关注话题命令（JSON、`--hours`/`--since`、add/list/track/remove）、错误退出码 2 且 stdout 为空

## 已知限制与风险

- **热点榜 / 话题追踪是词法启发式，不是语义聚类**：英文按小写词 + 相邻双词；中文按停用词/虚词切段后的 2–4 字 n-gram。没有词干/词形还原、同义词扩展、实体识别或跨语言匹配（`AI` 与「人工智能」互不关联，`OpenAI` 只匹配 `openai` 这个 token 或含它的相邻双词）；停用词表可能过滤掉个别用户关心的话题；小数据上中文 n-gram 可能冒出重叠碎片（默认 `min_count=2`、`min_sources=2` 通常能压住；传 `min_count=1`/`min_sources=1` 放宽时更明显）。热点榜只统计**标题**，话题追踪统计标题 + 摘要 + 来源 + 分类。话题匹配是 AND（所有英文词/中文二元组都要出现）、不区分大小写，不做模糊匹配、正则、布尔语法、作者/来源/分类过滤或别名。标题按归一化后的完全相同文本来分组（入库时已有同日 Jaccard/标题/链接去重）；跨日的近似标题只要归一化标题不同就仍是不同的组。来源多样性按不同来源名计数（合并来源计入）；一条合并了多来源的条目按一个标题组只计 `count: 1`，但来源数会大于 1。热点榜/话题报告每次调用都会扫描窗口内全部条目（内存计算、无索引/FTS）；报告时间线只保留最近 50 条。排序公式（`count`、`source_count`、`freshness`、候选压制规则）固定，除 `limit` / `min_count` / `min_sources` / 窗口外不可调。
- **不做 AI 摘要 / 翻译 / 改写**：`build_brief` 里的「摘要」只是订阅源自带描述（去 HTML、压空白、≤600 字符、超长加 `…`）；没有全文正文抓取，没有行情图表，没有 Web UI。早报里的标题/摘要未做 Markdown 转义（含 `**` 等字符可能影响显示），链接为原始 URL。
- **订阅源格式**：只支持 RSS 2.0、Atom 与基础 RSS 1.0（RDF）条目；不支持 JSON Feed、播客/媒体扩展语义、登录/付费墙/Cookie/JS 渲染页面；很多站点返回的是 HTML 拦截页：若页面是合法 XML（根元素为 `<html>`），该源会被记为 `unsupported feed format <html> (expected RSS 2.0 or Atom)`；若不是合法 XML，则记为 `invalid feed XML: ...`，都只影响该源。不做条件请求（没有 ETag/Last-Modified 缓存），每次 `refresh` 都重新下载所有源；不重试；串行抓取（慢源会占用最多 `timeout` 秒再轮到下一个源）。
- **网络与安全**：只允许 `http`/`https` 源的 URL；`add_feed` 不验证可达性，`refresh` 才抓取；抓取使用 `urllib`（遵循环境代理变量）；**未做 SSRF 防护**（可订阅内网地址）；订阅源内容不可信，`xml.etree.ElementTree` 解析前只做了响应大小限制，未做专门的 XML 实体攻击审计；摘要按纯文本处理，不执行其中 HTML/脚本。
- **去重是启发式**：只在同一 UTC 日内按标题 hash / Jaccard（≥0.70，两边 ≥3 token）合并；短标题（<3 token）只靠精确 hash 或链接；阈值可能漏合并改写较大的标题，也可能误合并高度相似但不同的标题（如只差一个尾词的英文标题 4/5=0.8 会被合并）；不同 URL 短链、canonical 不同、跨日重复不合并（链接/guid 匹配除外）；合并不做语义聚类，也**不会合并多来源摘要**（保留首次摘要），不同源对同一事件的不同标题可能各自保留；分类在首次入库后不随合并更新。
- **时间**：「同一天」按 UTC 日历日；没有发布时间的条目按抓取时间算 `effective_at`/`pub_day`（所以每次刷新不会重新按当天归日）；RSS 日期解析失败当作缺失；不支持本地时区展示（早报时间统一 UTC）；同一秒内排序靠 `id` 打破平局。
- **并发与规模**：SQLite 未启用 WAL，只设 5s `busy_timeout`；MCP 单线程；`search_items` 每次全表扫描并在内存里打分；`list_items` 上限 500、无 offset/游标分页；`fetch_log` 只增不清理；没有删除/归档/保留期功能；数据库明文存储。
- **抓取上限**：单源超时默认 15s（上限 120s）；响应原始与解压后都不超过 2 MB（超过即该源失败）；`feeds.json`/OPML 上限 1 MB；大源会被跳过并记错；不支持限速/并发/重试/增量。
- **配置同步**：`feeds.json`/OPML 只增改不删除数据库里的源；`add_feed` 只写 SQLite 不写回文件；默认 feeds 文件缺失静默忽略，显式 `--feeds`/`AGENT_SIGNAL_FEEDS` 缺失报错。
- **MCP 范围**：只有 tools 与 ping；换行分隔帧、无批量请求、`initialize` 直接回显客户端版本；`refresh` 会阻塞到所有源抓完或超时；`build_brief`、`hot_topics`、`track_topic` 都不自动刷新；关注词管理与报告合并成一个带 `action` 的 `track_topic` 工具，工具总数保持 9 个。
- **Python 版本与平台**：本地在 Python 3.15.2 上实测；声明支持 Python 3.9+，CI 覆盖 3.9、3.12、3.13；其它版本和平台未逐一验证。
