# signal-brief-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

一个给 AI agent 用的**个人信息早报 MCP 插件**（精简版）：本地抓取 RSS 2.0 / Atom 订阅源 → 去重入库 → 生成 Markdown 早报。**只用 Python 3 标准库，零第三方依赖；不调用任何 LLM API、不抓全文正文、不提供 Web UI。**

> 灵感来源：[ChengTang1205/signal-brief](https://github.com/ChengTang1205/signal-brief) 的"RSS 聚合 + 去重 + 简报 + MCP"思路。本项目是独立的 Python 实现，**未复制其源代码或 README 文字**。

属于 [mcp-plugins](../README.md) 合集。· [English README](README.md)

## 功能

- 订阅源：`feeds.json`（列表或 `{"feeds": [...]}`）或 OPML；也可通过 `add_feed` 写入 SQLite。配置在启动和每次 `refresh` 时同步进数据库。
- 抓取：`urllib` + 超时（默认 15s）+ 自定义 User-Agent + 响应大小上限（2 MB，压缩前后都限）；支持 gzip/deflate 响应。**单源失败不影响其它源**，错误写入 `feeds.last_error` 和 `fetch_log`。
- 解析：RSS 2.0、Atom（另兼容 RSS 1.0/RDF 的条目结构）；清洗 HTML 摘要、截断到 600 字符。
- 去重：规范化链接、标题归一化 SHA-256（同一 UTC 日内）、以及中英文 bigram/词 token 的 Jaccard 近似去重（阈值 0.70，同日、两边各 ≥3 token）；同一天跨源重复尽量合并并记录多来源。
- 存储：SQLite 表 `feeds` / `items` / `fetch_log`；条目字段含 `guid`、`link`、`title`、`source`、`published_at`、`summary`、`category`、`fetched_at`、`dedup_key` 等。
- MCP 工具（7 个）：`add_feed`、`list_feeds`、`refresh`、`list_items`、`search_items`、`build_brief`、`stats`。
- 早报：`build_brief` 输出 Markdown（标题 / 来源 / 时间 / 链接 / 去重后摘要），按分类分组；**只使用订阅源自带的描述作为摘要，不调用 LLM**——需要 AI 摘要/改写由宿主 Agent 负责。
- CLI：`serve` / `add-feed` / `list-feeds` / `refresh` / `list` / `search` / `brief` / `stats`。
- MCP stdio（换行分隔 JSON-RPC 2.0）：`initialize`、`notifications/initialized`、`tools/list`、`tools/call`、`ping`；stdout 只输出 JSON-RPC；工具错误 `isError: true`。

## 文件

| 文件 | 说明 |
| --- | --- |
| `signal_brief_lite.py` | 全部实现（解析、去重、SQLite、早报、MCP 服务、CLI） |
| `tests/test_signal_brief.py` | 22 个 unittest（本地 `ThreadingHTTPServer` 夹具，不依赖外网） |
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

已发布到官方 MCP Registry：`io.github.zzhjjd100-dot/signal-brief-lite`（OCI 镜像 `ghcr.io/zzhjjd100-dot/signal-brief-lite:0.1.0`）。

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
- 第一次使用建议调用顺序：`add_feed`（可选）→ `refresh` → `build_brief` / `list_items`；`build_brief` 本身**不会**自动联网刷新。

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

# 启动 MCP stdio 服务（可用 AGENT_SIGNAL_DB 代替 --db）
python3 signal_brief_lite.py --db ./signals.sqlite3 serve
```

如果要用文件管理订阅源，先按上面的 `feeds.json` 或 OPML 格式创建一个**真实存在**的文件（例如 `./signal-feeds.json`），再用 `--feeds` 指定；显式 `--feeds` 路径不存在会报错：

```bash
# 可选：文件订阅源（先创建 ./signal-feeds.json，示例 URL 请换成真实源）
python3 signal_brief_lite.py --db ./signals.sqlite3 --feeds ./signal-feeds.json list-feeds
python3 signal_brief_lite.py --db ./signals.sqlite3 --feeds ./signal-feeds.json refresh
```

- 子命令：`serve` / `add-feed` / `list-feeds` / `refresh` / `list` / `search` / `brief` / `stats`。
- 除 `brief` 输出 Markdown 外，其余子命令成功时输出 JSON（`list` / `search` 的条目在 `items` 字段里）。
- 参数/校验/配置错误：stderr 输出 `Error: ...`（argparse 用法错误除外），退出码 2，stdout 为空。

## 测试

```bash
cd signal-brief-lite
python3 -m unittest discover -s tests -v
```

当前结果：**22 tests, OK**（0 失败；`-W error::ResourceWarning` 下同样通过）。测试全部使用本地 `127.0.0.1` 临时端口上的 `ThreadingHTTPServer` 夹具和可注入时钟，**不访问外网**。覆盖：

- RSS 2.0 / Atom 解析：HTML 清洗、实体解码、相对链接、`published`/`updated`/`pubDate`、缺失日期、长摘要截断、空条目过滤、格式错误与非法 XML
- 链接规范化、标题归一化/hash、token 与 Jaccard 阈值边界（中文与英文的合并/不合并样例）、`since` 解析
- `feeds.json`（列表 / `{"feeds": [...]}` / 字符串条目）与 OPML（嵌套分组继承分类）加载、错误输入、配置同步覆盖与显式缺失报错
- 抓取刷新：RSS + Atom 入库字段与排序、`list_items` 的 `since`/`category`/`limit`、单源 500/坏 XML 不影响其它源且记录错误、重复刷新幂等合并
- 去重：同日跨源标题合并、中英文 Jaccard 合并/不合并、链接参数规范化合并、跨日同名不合并、`sources` 合并
- `add_feed` 新建/更新/校验、OPML 源、改写 feeds.json 后刷新同步
- 超时（慢源快速失败）、响应大小上限（patch 上限）、gzip 响应解压
- `build_brief`：24h 窗口、分类过滤、limit 截断、1h 窗口、空结果提示、字段与分组格式；`search_items` 中文/英文/大小写/limit/空结果/校验
- 真实子进程 MCP：`initialize → notifications/initialized → tools/list → add_feed/list_feeds/refresh/list_items/search_items/build_brief/stats → 错误 isError → ping`，含未知工具、未知方法、坏 JSON、非法 params 后服务继续可用、stderr 为空；默认路径 + `AGENT_SIGNAL_DB`；坏 feeds / 缺失 feeds 启动失败
- CLI：全部 8 个子命令、`--db`/`--feeds` 前置与后置、`AGENT_SIGNAL_DB` / `AGENT_SIGNAL_FEEDS`、默认 `.signal-brief` 路径、Markdown 早报、错误退出码 2 且 stdout 为空

## 已知限制与风险

- **不做 AI 摘要 / 翻译 / 改写**：`build_brief` 里的「摘要」只是订阅源自带描述（去 HTML、压空白、≤600 字符、超长加 `…`）；没有全文正文抓取，没有行情图表，没有 Web UI。早报里的标题/摘要未做 Markdown 转义（含 `**` 等字符可能影响显示），链接为原始 URL。
- **订阅源格式**：只支持 RSS 2.0、Atom 与基础 RSS 1.0（RDF）条目；不支持 JSON Feed、播客/媒体扩展语义、登录/付费墙/Cookie/JS 渲染页面；很多站点返回的是 HTML 拦截页：若页面是合法 XML（根元素为 `<html>`），该源会被记为 `unsupported feed format <html> (expected RSS 2.0 or Atom)`；若不是合法 XML，则记为 `invalid feed XML: ...`，都只影响该源。不做条件请求（没有 ETag/Last-Modified 缓存），每次 `refresh` 都重新下载所有源；不重试；串行抓取（慢源会占用最多 `timeout` 秒再轮到下一个源）。
- **网络与安全**：只允许 `http`/`https` 源的 URL；`add_feed` 不验证可达性，`refresh` 才抓取；抓取使用 `urllib`（遵循环境代理变量）；**未做 SSRF 防护**（可订阅内网地址）；订阅源内容不可信，`xml.etree.ElementTree` 解析前只做了响应大小限制，未做专门的 XML 实体攻击审计；摘要按纯文本处理，不执行其中 HTML/脚本。
- **去重是启发式**：只在同一 UTC 日内按标题 hash / Jaccard（≥0.70，两边 ≥3 token）合并；短标题（<3 token）只靠精确 hash 或链接；阈值可能漏合并改写较大的标题，也可能误合并高度相似但不同的标题（如只差一个尾词的英文标题 4/5=0.8 会被合并）；不同 URL 短链、canonical 不同、跨日重复不合并（链接/guid 匹配除外）；合并不做语义聚类，也**不会合并多来源摘要**（保留首次摘要），不同源对同一事件的不同标题可能各自保留；分类在首次入库后不随合并更新。
- **时间**：「同一天」按 UTC 日历日；没有发布时间的条目按抓取时间算 `effective_at`/`pub_day`（所以每次刷新不会重新按当天归日）；RSS 日期解析失败当作缺失；不支持本地时区展示（早报时间统一 UTC）；同一秒内排序靠 `id` 打破平局。
- **并发与规模**：SQLite 未启用 WAL，只设 5s `busy_timeout`；MCP 单线程；`search_items` 每次全表扫描并在内存里打分；`list_items` 上限 500、无 offset/游标分页；`fetch_log` 只增不清理；没有删除/归档/保留期功能；数据库明文存储。
- **抓取上限**：单源超时默认 15s（上限 120s）；响应原始与解压后都不超过 2 MB（超过即该源失败）；`feeds.json`/OPML 上限 1 MB；大源会被跳过并记错；不支持限速/并发/重试/增量。
- **配置同步**：`feeds.json`/OPML 只增改不删除数据库里的源；`add_feed` 只写 SQLite 不写回文件；默认 feeds 文件缺失静默忽略，显式 `--feeds`/`AGENT_SIGNAL_FEEDS` 缺失报错。
- **MCP 范围**：只有 tools 与 ping；换行分隔帧、无批量请求、`initialize` 直接回显客户端版本；`refresh` 会阻塞到所有源抓完或超时；`build_brief` 不自动刷新。
- **Python 版本与平台**：本地在 Python 3.15.2 上实测；声明支持 Python 3.9+，CI 覆盖 3.9、3.12、3.13；其它版本和平台未逐一验证。
