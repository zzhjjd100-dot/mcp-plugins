# spanpaw-lite

[![CI](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/zzhjjd100-dot/mcp-plugins/actions/workflows/ci.yml)

**解决什么问题：** 让 Agent 读本地文件，又不会把整个文件塞进上下文——分段读取、字面搜索与结构概要，支持文本 / DOCX / XLSX / PPTX / ZIP；只读且限制在根目录内。

**快速开始：** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/spanpaw-lite && python3 spanpaw_lite.py --help`

一个给 AI agent 用的**只读本地文件读取/搜索 MCP 插件**：把根目录限制在 `--root`（默认当前目录）内，提供列目录、按字符预算分段读文件、跨格式搜索、结构概要和 zip 条目列表；支持纯文本与 `.docx` / `.xlsx` / `.pptx` / `.zip`（文本成员）。**只用 Python 3 标准库，零第三方依赖；不写、不删、不改任何文件。**

> 灵感来源：[yiguoyi1/SpanPaw](https://github.com/yiguoyi1/SpanPaw) 的"给 agent 一组聚焦的本地文件工具（看结构、按需读、再搜索），而不是把整个文件倒进上下文"的思路。本项目为独立的 Python 实现，**未复制其 Rust 源码或 README 文字**。

属于 [mcp-plugins](../README.md) 合集。· [English README](README.md)

## 演示

![CLI 演示](demo/demo.svg)

`demo/sample/` 是录制时使用的两个小文件；运行 `bash demo/demo.sh` 可复现同样的输出。搜索、结构概要和分段读取三个工具在这张 44 行终端截图里演示。

## 功能

- `list_files`：列出文件路径、大小、检测类型；支持子目录、`glob`、深度与数量限制，跳过 `.git`、`node_modules`、`__pycache__`、`venv` 等目录。
- `read_file`：按**字符**预算分段读取（`offset_chars` / `max_chars` → `content`、`next_offset`、`total_chars`、`eof`）。支持纯文本、`.docx`、`.xlsx`、`.pptx`；`.zip` 可列条目或读取文本成员。
- `search_files`：在根目录内跨纯文本 / docx / xlsx / pptx 做**大小写不敏感的字面搜索**，返回 `path` + 定位（行号 / 段落 / `sheet 名称!单元格` / 幻灯片段落）+ `snippet`；跳过噪声目录与符号链接，限制扫描文件数与结果数。
- `outline_file`：不读全文就给结构：md/txt 标题行；docx 段落数/标题；xlsx sheet 名与行列数；pptx 页数与标题；zip 条目。
- `archive_list`：列出 zip 条目（名称 / 解压后大小），不解压、不落盘。
- 安全围栏：所有路径用 `os.path.realpath` 解析后必须仍在 `--root` 内，`..`、外部绝对路径、指向外部的符号链接都会被拒绝。
- MCP stdio（换行分隔 JSON-RPC 2.0）：`initialize`、`notifications/initialized`、`tools/list`、`tools/call`、`ping`；stdout 只输出 JSON-RPC；工具执行错误返回 `isError: true`。
- CLI 子命令：`serve` / `list` / `read` / `search` / `outline` / `archive`。

## 文件

| 文件 | 说明 |
| --- | --- |
| `spanpaw_lite.py` | 全部实现（围栏路径、各格式解析、搜索、MCP 服务、CLI） |
| `tests/test_spanpaw.py` | 25 个 unittest（含最小 docx/xlsx/pptx/zip 样例、损坏 deflate 流、越界测试、只读校验、MCP 子进程全流程） |
| `demo/demo.sh` | 可复现的 CLI 演示脚本（真实命令输出，用于生成演示图） |
| `demo/demo.svg` | 用真实演示输出渲染的终端风格演示图 |
| `demo/sample/` | 演示用的两个小样例文件 |
| `README.md` | 英文 README |
| `README.zh-CN.md` | 中文 README（本文件） |
| `LICENSE` | MIT |
| `.gitignore` | 忽略缓存等 |
| `pyproject.toml` | Python 打包元数据（控制台命令 `spanpaw-lite`） |
| `Dockerfile` | 最小 stdio 容器镜像（带 MCP Registry OCI 归属标签） |
| `server.json` | MCP Registry 清单（已发布：`io.github.zzhjjd100-dot/spanpaw-lite`，通过 GHCR OCI 镜像） |

## 环境要求

- Python 3.9+（只用标准库：`zipfile`、`xml.etree.ElementTree`、`json`、`argparse`、`fnmatch` 等）。
- 本地验证环境：Python 3.15.2；CI 测试 Python 3.9、3.12、3.13。

## 安装

无需 `pip install` 即可从仓库运行：

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/spanpaw-lite
python3 spanpaw_lite.py --help
python3 spanpaw_lite.py --root . list --glob "*.md"
```

（可选）`chmod +x spanpaw_lite.py` 后可直接 `./spanpaw_lite.py ...`。

（可选）从本地目录安装为命令：

```bash
python3 -m pip install .
spanpaw-lite --help
```

已发布到官方 MCP Registry：`io.github.zzhjjd100-dot/spanpaw-lite`（OCI 镜像 `ghcr.io/zzhjjd100-dot/spanpaw-lite:0.1.0`）。

## MCP 配置示例

通用 MCP 客户端（`mcpServers` 格式）。把 `/path/to/...` 换成你本地的绝对路径：

```json
{
  "mcpServers": {
    "spanpaw": {
      "command": "python3",
      "args": [
        "/path/to/spanpaw-lite/spanpaw_lite.py",
        "--root",
        "/path/to/workspace",
        "serve"
      ]
    }
  }
}
```

说明：

- `command` 建议写 `python3` 的绝对路径（`which python3` 查看）；脚本路径与 `--root` 也建议绝对路径。
- `--root` 是**唯一允许访问的根目录**；不传时默认是服务进程的当前工作目录（MCP 宿主可能把 cwd 设成别处，建议显式传 `--root`）。
- 本地 stdio，不监听端口、不需要网络/鉴权；stderr 只用于启动错误，stdout 只输出 JSON-RPC。
- 工具调用是否自动执行由 MCP 宿主决定，本项目不绕过宿主权限。

## 工具表

`tools/call` 统一返回 `content: [{"type": "text", "text": "..."}]`，`text` 是带缩进的 JSON（中文不转义）；工具执行错误（参数不合法、路径越界、文件不存在、格式不支持等）返回 `isError: true`，文本以 `Error:` 开头。

### `list_files(root?, glob?, max_depth=3, limit=200)`

- `root`：相对 jail root 的子目录（或 jail 内的绝对目录），默认 `.`。
- `glob`：`fnmatch` 模式，对 **jail 根相对路径** 或 **文件名** 匹配；如 `*.py`、`src/*.md`、`app.py`。
- `max_depth`：相对 `root` 的深度，**直接位于 root 下的文件深度为 1**；`0` 表示不列文件；默认 3，上限 50。
- `limit`：默认 200，上限 1000；内容扫描文件数上限 20000。
- 返回：

```json
{
  "root": ".",
  "files": [
    {"path": "docs/readme.md", "size": 123, "type": "text", "ext": ".md"}
  ],
  "count": 1,
  "truncated": false
}
```

- `type` 取值：`text` / `docx` / `xlsx` / `pptx` / `zip` / `pdf` / `binary`。未列文件按路径排序（深度优先、目录名有序，结果整体按路径升序）。
- 跳过目录：`.git`、`.hg`、`.svn`、`node_modules`、`__pycache__`、`.venv`、`venv`、`env`、`.tox`、`.mypy_cache`、`.pytest_cache`、`.ruff_cache`、`.idea`；遍历时**不跟随符号链接**（符号链接文件/目录直接略过）。
- `truncated: true` 表示因为 `limit` 或扫描上限被截断。

### `read_file(path, offset_chars=0, max_chars=6000, member?)`

- `path`：相对 jail root 的文件路径（或 jail 内的绝对路径）。
- `offset_chars`：起始字符偏移，默认 0；`max_chars`：本次最多返回字符数，默认 6000，上限 100000。**字符 = Python Unicode 码点**，不是字节。
- `member`：仅对 `.zip` 有效；省略时返回 zip 条目列表的文本（每行 `名称<TAB>解压后大小`）；传入则按文本读取该成员。`.docx/.xlsx/.pptx` 是专门解析，不按普通 zip 读。
- 返回：

```json
{
  "path": "docs/readme.md",
  "type": "text",
  "offset_chars": 0,
  "max_chars": 6000,
  "total_chars": 1234,
  "next_offset": 6000,
  "eof": false,
  "content": "..."
}
```

- 续读：把 `next_offset` 作为下一次的 `offset_chars`；`eof` 为 `true` 时结束。`offset_chars >= total_chars` 时返回 `content: ""`、`next_offset: total_chars`、`eof: true`。
- `member` 生效时额外返回 `"member": "..."`。
- 文本解码：UTF-8（自动去 BOM）与带 BOM 的 UTF-16；其它字节按替换字符处理（不做 GBK/Big5 自动识别）。
- **zip 文本成员采用严格 UTF-8 判定**：成员字节必须不含 `\x00` 且能严格按 UTF-8（可带 BOM）解码，否则按二进制成员报错（错误信息包含成员名与 `UTF-8` 或 `binary` 字样），不会用替换字符糊过去；空成员按空文本处理。纯文本文件的宽松解码规则不变。
- 未知扩展名会嗅探：前 4096 字节不含 `\x00` 且可按 UTF-8 解码 → 当纯文本；否则拒绝为二进制。
- 文件大小上限：纯文本 10 MB、Office 文件 50 MB（单个 XML 成员 20 MB）、zip 成员 5 MB；超出报错。
- **PDF 在 v0.1 不支持**：`read_file` / `outline_file` 对 `.pdf` 返回明确错误；`list_files` 仍会把它标为 `pdf`，`search_files` 跳过它。没有预留伪成功接口。
- 其它二进制 / 目录 / 不存在 / 损坏的 Office 文件均报错。
- **损坏的 deflate/zip 数据流**：读成员时 `zlib.error`、`BadZipFile`、`EOFError`、加密/不支持的压缩方式等统一转换为 `SpanPawError`。`read_file` / `outline_file` 返回清晰错误（CLI 输出 `Error: ...` 且退出码 2，不打印 traceback；MCP 返回 `isError: true`）；`search_files` 不整体失败，而是跳过该文件并计入 `skipped_files`。只列条目（zip 省略 `member`、`archive_list`）不解压，因此损坏成员不影响列目录。

#### 各格式的"扁平文本"形态

- **docx**：按文档顺序抽取非空段落（含表格单元格内的段落），用换行连接；文本片段拼接，`w:tab` → `\t`、`w:br` → 换行。
- **xlsx**：按工作簿顺序，每个 sheet 先输出 `## Sheet: <名称>`，再输出每个非空行（该行非空单元格按列顺序用 `\t` 连接，空列不补占位）；数值取缓存值。
- **pptx**：按 `ppt/slides/slideN.xml` 的数字顺序，每页先输出 `## Slide <N>`，再按顺序输出非空段落。
- **zip（省略 member）**：每行 `名称<TAB>大小`。

### `search_files(query, root?, glob?, max_results=20, context_chars=80)`

- `query`：必填，非空白字符串；**字面量**、大小写不敏感（统一转小写比较）。不支持正则、通配、模糊或布尔表达式。
- `root` / `glob`：同 `list_files`（搜索总是递归，无 `max_depth`）。
- `max_results`：默认 20，上限 200；`context_chars`：匹配点周围保留的上下文字符总数，默认 80，范围 0–1000。
- 返回：

```json
{
  "query": "预算",
  "root": ".",
  "results": [
    {"path": "report.docx", "locator": "paragraph 2", "snippet": "…说明季度预算安排。"}
  ],
  "count": 1,
  "truncated": false,
  "scanned_files": 12,
  "skipped_files": 3
}
```

- 搜索单元与 `locator`：
  - 纯文本：每行一个单元，`line N`（1 起始）。
  - docx：每个非空段落，`paragraph N`。
  - xlsx：每个非空单元格，`sheet <sheet名>!<单元格引用>`（如 `sheet 预算!B1`）。
  - pptx：每页每个非空段落，`slide N, paragraph M`。
- 每个匹配单元只产出一条结果（取首次出现位置）；`snippet` 取匹配前后各约一半的 `context_chars` 字符，换行/制表符压成空格并 `strip`，被截断一侧加 `…`；`context_chars=0` 时只返回匹配本身（保留原文大小写）。
- 跳过目录同上，并跳过符号链接、不支持的格式（zip/pdf/binary 等）、大于 5 MB 的文件；读取/解析失败的文件（例如压缩数据损坏的 docx/xlsx/pptx、无法解码的 XML 等）不会中断搜索，而是计入 `skipped_files`。
- 限制：最多扫描 500 个候选文件（`scanned_files`），最多返回 200 条结果；触限时 `truncated: true`。
- 不搜索 zip 内部成员，不搜索 docx 页眉页脚/批注、pptx 备注等未抽取内容。

### `outline_file(path)`

| 文件类别 | 返回字段 |
| --- | --- |
| md / txt / 模板文本 | `type`（`markdown` 或 `text`）、`path`、`lines`、`chars`、`headings: [{line, level, text}]`。md 识别 ATX `#` 标题与 setext（`===`/`---`）标题，跳过围栏代码块；txt 只识别 ATX 标题 |
| docx | `type: "docx"`、`paragraphs`（非空段落数）、`tables`、`headings: [{paragraph, level, text, style}]`（`Heading1..9`、`Title`、或样式 id 为 `1..6`） |
| xlsx | `type: "xlsx"`、`sheet_count`、`sheets: [{name, rows, cols}]`（有 `<dimension>` 用其包围盒，否则按非空单元格最大行列；空表为 0/0） |
| pptx | `type: "pptx"`、`slide_count`、`slides: [{index, title}]`（标题取 `title`/`ctrTitle` 占位符，找不到时退回首段非空文本） |
| zip | `type: "zip"`、`count`、`entries: [{name, size}]` |

- PDF / 二进制 / 不存在的文件 / 目录：报错。
- 对 `.csv`、`.json` 等纯文本按 `type: "text"` 处理（只给标题行与行数，不解析表格结构）。

### `archive_list(path)`

- 返回 `{"path": "bundle.zip", "count": 3, "entries": [{"name": "notes/a.txt", "size": 120}]}`；保持 zip 中央目录顺序，`size` 为解压后大小。
- 只读 zip 目录，不解压、不落盘；不是 zip 或不存在则报错。Office 文件本身是 zip，也能列其内部成员。

## 安全模型（只读）

- 启动时把 `--root` 规范化为 `realpath`；每次访问把目标 `realpath` 化后检查仍在 root 内（含同前缀兄弟目录陷阱，如 root 为 `/x/root`、目标为 `/x/root-evil/...` 会被拒绝）。
- 拒绝：`..` 越界、root 外绝对路径、文件或目录符号链接指向外部、含 NUL 的路径。
- 目录遍历（`list_files` / `search_files`）不跟随符号链接；显式传入的符号链接路径按 realpath 判定，只有仍落在 root 内才可读。
- 全程只读：不写、不删、不改名、不解压到磁盘，也不创建临时文件；测试里对整棵目录树做了操作前后的路径/大小/mtime 快照对比。
- 这是**路径围栏**，不是 OS 级沙箱：硬链接、挂载点、以及宿主机进程本身的文件权限仍由系统决定。XML/zip 解析设置了大小上限，但不保证抵御所有恶意构造文件；不要用它打开不可信来源的大文件。

## MCP 协议行为

- 传输：每行一条 JSON-RPC 2.0 消息（newline-delimited，不是 `Content-Length` 分帧）。
- 支持：`initialize`、`notifications/initialized`（无响应）、`tools/list`、`tools/call`、`ping`。
- 通知（无 `id`）一律不回复；`initialize` 回显客户端的 `protocolVersion`（缺省 `2024-11-05`），声明 `tools.listChanged=false`，`serverInfo.name = "spanpaw-lite"`。
- JSON 解析失败 `-32700`（`id: null`）；未知方法 `-32601`；`tools/call` 的 `params`/`arguments` 结构错误 `-32602`。
- 未知工具名、缺少必填参数、类型/范围不合法、越界、文件不存在、格式不支持：都作为**工具执行错误**放在 `result` 里，`isError: true`。
- 多条请求按行顺序串行处理，不支持 JSON-RPC 批量数组、resources、prompts、sampling、roots、进度/取消通知。

## CLI 用法

```bash
# 列出文件（JSON）
python3 spanpaw_lite.py --root ./workspace list --glob "*.md" --max-depth 2 --limit 50
python3 spanpaw_lite.py --root ./workspace list docs

# 分段读文件（JSON）；继续读时把 next_offset 传给 --offset-chars
python3 spanpaw_lite.py --root ./workspace read docs/readme.md --offset-chars 0 --max-chars 6000

# 读 zip 文本成员；不加 --member 则输出条目列表文本
python3 spanpaw_lite.py --root ./workspace read bundle.zip --member notes/a.txt

# 搜索（JSON）；查询词后的可选位置参数是子目录
python3 spanpaw_lite.py --root ./workspace search "预算" --glob "*.docx" --max-results 10 --context-chars 80
python3 spanpaw_lite.py --root ./workspace search "budget" docs

# 结构概要 / zip 条目（JSON）
python3 spanpaw_lite.py --root ./workspace outline report.docx
python3 spanpaw_lite.py --root ./workspace archive bundle.zip

# 启动 MCP stdio 服务
python3 spanpaw_lite.py --root ./workspace serve
```

- `--root` 可写在子命令前或后（子命令后的优先）；不传时默认当前工作目录。
- 所有子命令成功时向 stdout 输出 JSON（`read` 的 `content` 在 JSON 字段里）。
- 参数/校验/越界错误：stderr 输出 `Error: ...`，退出码 2，stdout 不输出；`--root` 不存在或不是目录也在启动时同样报错。

## 测试

```bash
cd spanpaw-lite
python3 -m unittest discover -s tests -v
```

当前结果：**25 tests, OK**（0 失败）。覆盖：

- `list_files`：默认值/类型/大小、跳过噪声目录与符号链接、`max_depth`、`glob`（路径与文件名）、子目录、`limit` + `truncated`、参数校验
- `read_file`：按字符分段循环续读并还原全文（中文/标点/逐字符）、EOF 与越界 offset、BOM/空文件/未知扩展名嗅探、docx/xlsx/pptx 用 `zipfile` 构造的最小样例解析与分段、zip 列表/成员读取、非 UTF-8 无 NUL 成员与含 NUL 成员按二进制拒绝（`b"\xff\xfe\xfd\xfc\xfb"`）、合法 UTF-8/BOM 成员可读、PDF/二进制/目录/损坏文件报错
- 损坏 deflate 流回归：校验夹具确实触发 `zlib.error`；`read_file` / `outline_file` 转为 `SpanPawError`，zip 同包其它完好成员仍可读、只列条目不受影响
- `search_files`：跨 txt/md/py/json/docx/xlsx/pptx 大小写不敏感搜索、定位（行号/段落/`sheet!cell`/幻灯片）、snippet 与 `context_chars`、`root`/`glob`、`max_results` + `truncated`、跳过目录与越界链接、损坏 deflate 的 docx/xlsx 被跳过并计入 `skipped_files`
- `outline_file`：md（ATX + setext + 代码块忽略）、txt、docx、xlsx、pptx、zip
- `archive_list`：名称/大小/顺序、非 zip 报错、Office 容器可列成员
- 越界拒绝：`..`、外部绝对路径、同前缀兄弟目录、符号链接逃逸、非法子目录 root
- 只读：对整棵目录树做操作前后快照对比一致
- 真实子进程 MCP：`initialize → notifications/initialized → tools/list → tools/call(list_files/read_file(分段)/search_files/outline_file/archive_list) → 错误 isError → ping`，含未知工具、缺参、越界、未知方法、JSON 解析错误后继续可用、stderr 为空；默认 root 为 cwd；坏 root 启动失败
- MCP 损坏 deflate / 非 UTF-8 成员回归：`read_file` / `outline_file` 返回 `isError: true` 而无 traceback；`search_files` 不整体报错，仍返回正常命中并把损坏的 docx/xlsx 计入 `skipped_files`；服务随后仍可 `ping`
- CLI 全部子命令、`--root` 前置/后置、默认 root、错误退出码与 stdout 为空、只读快照
- CLI 损坏 deflate 回归：`read` / `outline` 输出 `Error:` + 退出码 2 且无 traceback；`search` 退出码 0 并跳过损坏文件

## 已知限制与风险

- **PDF 不支持**（v0.1）：`.pdf` 在 `list_files` 中标为 `pdf`，但 `read_file` / `outline_file` 报错、`search_files` 跳过；没有 OCR、扫描件或旧版 `.doc/.xls/.ppt` 支持。
- **Office 解析是纯文本近似**：
  - docx：只读 `word/document.xml`，按非空段落输出；不保留样式/图片/表格结构（表格文字并入段落），不读页眉页脚、脚注、批注、文本框去重不保证，不处理修订历史语义（只取当前 `w:t`），不评估域代码。
  - xlsx：不计算公式（只取缓存值 `<v>`），日期/百分比等按原始序列值显示（不应用数字格式），不处理合并单元格，`rows/cols` 用 `<dimension>` 包围盒可能包含空白行列；不读图表、批注、隐藏表语义。
  - pptx：按 `ppt/slides/slideN.xml` 文件名的数字顺序（不读 `presentation.xml` 的 `sldIdLst`，自定义放映顺序可能不同）；不读备注、母版/版式页文字、图表数据；标题取 `title`/`ctrTitle` 占位符，否则退回首段文字。
  - 加密/受密码保护的 Office 文件、结构异常或压缩数据损坏的文件：`read_file` / `outline_file` 报错；`search_files` 跳过并计入 `skipped_files`；文件超过 50 MB 或 XML 成员超过 20 MB 同样处理。
- **文本编码**：仅 UTF-8（含/不含 BOM）与带 BOM 的 UTF-16；GBK/GB18030/Big5 等会被替换成 `�`（因此搜索中文可能漏）；未知扩展名的文本识别是启发式（NUL + UTF-8 试解码），可能把一些二进制误判/漏判。
- **搜索**：纯字面量大小写不敏感，无正则/模糊/词干/全半角归一；按行/段/单元格切分，**跨行或跨单元格的查询匹配不到**；xlsx 每个单元格一个单元；同一单元多次出现只报一条；`snippet` 是字符窗口，可能截断词；结果顺序取决于目录遍历顺序（确定但非相关度排序）；不搜 zip 内部、页眉页脚、备注等；不建索引，每次都现场扫描。
- **搜索限制**：最多扫描 500 个候选文件（`scanned_files`），单文件 5 MB、结果默认 20 上限 200；`truncated` 表示可能还有未返回内容。大型仓库可能搜不全，需要缩小 `root`/`glob` 或分批。
- **zip**：`archive_list` 无条数上限（超大压缩包输出可能很长）；成员仅在内存读取、上限 5 MB；文本成员严格要求合法 UTF-8（可带 BOM，不含 NUL），非 UTF-8 / 含 NUL 的成员按二进制报错，加密或压缩数据损坏的成员也报错（`search_files` 跳过损坏的 Office，zip 本身不参与搜索）；`archive_list` 与省略 `member` 的 `read_file` 只读中央目录，不解压；不搜索 zip 内容，不递归嵌套 zip，不解压到磁盘。
- **读取**：纯文本一次性读入内存（上限 10 MB），Office 一次性解析（上限 50 MB 文件），超大文件直接报错而不是流式；分段偏移按 Python 字符计数，与 UTF-8 字节数/模型 token 数不同。
- **围栏是路径级而非 OS 级**：依赖 `realpath` + `commonpath`，不防硬链接/绑定挂载/TOCTOU（检查后文件被替换）以及宿主进程本身的权限；符号链接目录在遍历时被跳过，显式路径才解析。不要把它当沙箱去隔离恶意文件。
- **MCP 范围**：只有 tools 与 ping；换行分隔帧、单线程串行、无批量请求、无分页游标（只有 `read_file` 的 `offset_chars`）、`initialize` 直接回显客户端版本不做版本协商校验；`list_files` / `search_files` 的 `root` 只能是目录。
- **Python 版本与平台**：本地在 Python 3.15.2 上实测；声明支持 Python 3.9+，CI 覆盖 3.9、3.12、3.13；其它版本和平台未逐一验证。
