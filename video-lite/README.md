# video-lite

[![video-lite on Glama](https://glama.ai/mcp/servers/zzhjjd100-dot/video-lite/badges/score.svg)](https://glama.ai/mcp/servers/zzhjjd100-dot/video-lite)

**解决什么问题：** 把手机视频处理交给 Agent——读取信息、裁剪、拼接、竖屏裁切、抽帧拼图、压缩、抽换音轨；本地 ffmpeg，7 个工具，不联网、不调 LLM。

**快速开始：** `git clone https://github.com/zzhjjd100-dot/mcp-plugins.git && cd mcp-plugins/video-lite && node video_lite.js --help`

视频处理 MCP 精简版（v0.1.0，**Node.js 单文件版**）：**7 个工具，MCP 与 CLI 同名**，只用 Node.js 内置模块（零第三方依赖），不联网、不调 LLM，只调用本机 `ffmpeg` / `ffprobe`（`child_process.spawnSync` 的 argv 数组、不经过 shell、不接收用户自定义 filter）。

> **灵感来源**：[kajisho5/ffmpeg-skill](https://github.com/kajisho5/ffmpeg-skill)。只借用了它的设计思路——先 probe、执行前校验、绝不覆盖、执行后验证、核心工具精简（MVP 没有单独的 dry-run 参数，所有可预检的错误都在真正运行 ffmpeg 前拦下）。本项目是独立的 Node.js 实现，未复制其代码、文案或美术资产。

属于 [mcp-plugins](../README.md) 合集。

---

## 目录

- [文件清单](#文件清单)
- [环境要求与平台说明](#环境要求与平台说明)
- [快速开始：生成示例输入](#快速开始生成示例输入)
- [MCP 配置](#mcp-配置)
- [CLI 用法与示例](#cli-用法与示例)
- [工具参考（7 个）](#工具参考7-个)
- [输出安全与限制](#输出安全与限制)
- [环境变量](#环境变量)
- [测试与实跑结果](#测试与实跑结果)
- [已知限制 / 非目标](#已知限制--非目标)
- [License](#license)

---

## 文件清单

| 文件 | 说明 |
| --- | --- |
| `video_lite.js` | 单文件实现（CommonJS）：7 个工具、MCP stdio 服务器、CLI、安全输出与验证 |
| `tests/video_lite.test.js` | Node 测试脚本（27 项，全部在本机用**真实 ffmpeg** 跑，不 skip；`node tests/video_lite.test.js` 直接运行） |
| `README.md` | 本文件 |
| `LICENSE` | MIT |
| `.gitignore` | 忽略缓存、`video_out/` 等 |

运行时零第三方依赖：只 `require` Node.js 内置模块（`fs`、`path`、`os`、`crypto`、`readline`、`child_process`）。无需 `npm install`。

---

## 环境要求与平台说明

- **Node.js 24**（本机实测 v24.24.0；单文件 CommonJS，未使用第三方包）。
- **`ffmpeg` / `ffprobe` 必须能被 Node 的 `child_process` 启动**：
  - 默认使用 `/usr/bin/ffmpeg`、`/usr/bin/ffprobe`（若在文件系统中可见），否则退回 `PATH` 中的 `ffmpeg` / `ffprobe`；也可用 `--ffmpeg PATH` / `--ffprobe PATH` 显式指定。
  - 本机（iPhone iOS App 的 Node 环境）文件系统里看不到 `/usr/bin/ffmpeg`，但 **Node 的 `child_process` 能直接启动内置的 `ffmpeg` / `ffprobe` 9.0.2**（`spawnSync('ffmpeg', …)` 成功）；默认解析会自动使用 `PATH` 里的 `ffmpeg` / `ffprobe`，真实测试全部通过（见[测试与实跑结果](#测试与实跑结果)）。
  - 如果某台机器的 Node 无法启动 ffmpeg，工具会报清晰错误（如 `ffmpeg not found: … (install ffmpeg or pass --ffmpeg)`）。
- 视频编码器自动探测（运行一次 `ffmpeg -hide_banner -encoders` 并缓存）：
  - 视频：`h264_videotoolbox` → `libx264` → `mpeg4`
  - 音频：`aac`
  - 三者都没有视频编码器、或没有 `aac` 时，报清晰错误。`hevc_videotoolbox` 不选用（输出 MP4 走 H.264/MPEG-4，兼容性优先）。
  - 本机壳层 ffmpeg 9.0.2 有 `h264_videotoolbox`、`hevc_videotoolbox`、`mpeg4`、`aac`，**没有** `libx264`/`libx265`/`libvpx`/`libmp3lame`；本机自动选中 `h264_videotoolbox + aac`，没有 libx264 时质量靠码率控制。
- 只用到这些 ffmpeg 能力：`scale` / `crop` / `pad` / `fps` / `tile` 滤镜，`concat` demuxer，`-c copy`、AAC 编码、`+faststart`；测试素材用 `rawvideo` / `s16le` 文件 + `ffmpeg` 生成。**不依赖** `drawtext` / `subtitles` / `ass` / `lavfi` 输入源 / 网络协议。
- 不联网、不调 LLM、不写 out-dir 之外的输出文件。

---

## 快速开始：生成示例输入

没有 lavfi 输入源，下面用 **rawvideo + raw PCM 文件** 生成一个 2 秒、640×360、30 fps、带 AAC 音频的 `demo.mp4`（下方代码块已在本机用 Node v24.24.0 + ffmpeg 9.0.2 实跑；路径固定为 `/tmp/video_lite_demo`，可按需替换）：

```bash
mkdir -p /tmp/video_lite_demo && cd /tmp/video_lite_demo

# 1) Node 写原始帧与 PCM（640x360, 30fps, 2s, 440Hz 立体声）
node - <<'NODE'
const fs = require("fs");
const w = 640, h = 360, fps = 30, seconds = 2;
const row = Buffer.alloc(w * 3);
const fd = fs.openSync("video.raw", "w");
for (let n = 0; n < fps * seconds; n++) {
  for (let x = 0; x < w; x++) { row[x*3] = (40 + n*3) % 255; row[x*3+1] = 70; row[x*3+2] = 200 - (n % 100); }
  const frame = Buffer.alloc(w * h * 3);
  for (let y = 0; y < h; y++) row.copy(frame, y * w * 3);
  fs.writeSync(fd, frame);
}
fs.closeSync(fd);
const sr = 44100, samples = sr * seconds, audio = Buffer.alloc(samples * 4);
for (let i = 0; i < samples; i++) {
  const s = Math.trunc(8000 * Math.sin(2 * Math.PI * 440 * i / sr));
  audio.writeInt16LE(s, i*4); audio.writeInt16LE(s, i*4+2);
}
fs.writeFileSync("audio.raw", audio);
NODE

# 2) 选本机可用编码器（优先 h264_videotoolbox，其次 libx264，否则 mpeg4；音频 aac）
ENC=mpeg4
ffmpeg -hide_banner -encoders 2>/dev/null | grep -q "libx264" && ENC=libx264
ffmpeg -hide_banner -encoders 2>/dev/null | grep -q "h264_videotoolbox" && ENC=h264_videotoolbox

ffmpeg -y -hide_banner -loglevel error -f rawvideo -pix_fmt rgb24 -s 640x360 -r 30 -i video.raw \
  -f s16le -ar 44100 -ac 2 -i audio.raw \
  -c:v "$ENC" -b:v 2M -pix_fmt yuv420p -c:a aac -b:a 128k -shortest -movflags +faststart demo.mp4
rm -f video.raw audio.raw
```

本机实测：`ENC=h264_videotoolbox`，得到 `demo.mp4`（640×360、30 fps、2.000 s、h264 + aac 立体声 44100 Hz、45,589 字节）。换用 `libx264`/`mpeg4` 时字节数等会不同。

---

## MCP 配置

服务器走 **stdio**、换行分隔的 JSON-RPC 2.0，只暴露 `tools` 能力（`initialize`、`notifications/initialized`、`ping`、`tools/list`、`tools/call`）。`serverInfo` 为 `{"name": "video-lite", "version": "0.1.0"}`，`initialize` 回显客户端请求的 `protocolVersion`（缺省 `2024-11-05`）。

在 MCP 客户端配置里加入（路径换成你机器上的绝对路径）：

```json
{
  "mcpServers": {
    "video-lite": {
      "command": "node",
      "args": [
        "/absolute/path/to/video-lite/video_lite.js",
        "--out-dir", "/absolute/path/to/video_out",
        "serve"
      ]
    }
  }
}
```

说明：

- `command` 用 `node`（若 MCP 客户端的 `PATH` 里没有 node，改成 `node` 的绝对路径）；`args` 第一个参数是 `video_lite.js` 的绝对路径（也可用相对路径）。
- `--out-dir` 建议用绝对路径（相对路径按服务器进程的工作目录解析）；也可以省略，改用环境变量 `AGENT_VIDEO_OUT`，例如 `"env": {"AGENT_VIDEO_OUT": "/absolute/path/to/video_out"}`。
- 可选：`--ffmpeg /path/to/ffmpeg`、`--ffprobe /path/to/ffprobe`（默认 `/usr/bin/…`，再退回 `PATH`）。
- 7 个工具：`probe`、`trim`、`concat`、`fit`、`frames`、`export`、`audio`。工具参数见[工具参考](#工具参考7-个)。
- 工具成功时返回 `{"content": [{"type": "text", "text": "<JSON 字符串>"}]}`；校验/执行失败时返回 `{"content": [...], "isError": true}`，错误文本以 `Error: ` 开头（例如 `Error: output already exists (refusing to overwrite): …`）。
- 协议错误：未知方法 `-32601`、坏 JSON `-32700`、非对象请求 `-32600`、`params.name` 缺失或 `arguments` 非对象 `-32602`；工具自身的错误（未知工具名、缺参数、文件不存在、越界路径等）作为 `isError: true` 的文本返回。通知（无 `id`）不回复。
- 建议流程：先 `probe` 看编码/分辨率/帧率/音频，再选工具；每个输出文件必须是新的路径（不可覆盖），失败后没有半成品残留。

---

## CLI 用法与示例

通用选项（可放在子命令前或后）：`--out-dir DIR`、`--ffmpeg PATH`、`--ffprobe PATH`；`--version` 打印 `video_lite.js 0.1.0`；`-h/--help`。输出类子命令用 `--output OUT` / `-o OUT`。成功打印格式化 JSON 到 stdout；失败打印 `Error: …` 到 stderr、退出码 2、stdout 为空；用法错误（缺参数、非法 choice、未知选项）退出码 2。`serve` 在 stdin/stdout 上跑 MCP 服务器，不打印 JSON。

> 下面命令**已在本机 Node v24.24.0 + ffmpeg 9.0.2 上逐条实跑通过**（当前目录为仓库根目录；示例输入是上一步生成的 `/tmp/video_lite_demo/demo.mp4`）。

```bash
# 查看素材信息（probe 不受输入大小/时长限制，也不写任何文件）
node video_lite.js probe /tmp/video_lite_demo/demo.mp4

# 精确裁剪（默认 mode=precise：重编码，帧准确）与快速裁剪（keyframe 吸附的流拷贝）
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  trim /tmp/video_lite_demo/demo.mp4 0.5 1 --output cut.mp4 --mode precise
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  trim /tmp/video_lite_demo/demo.mp4 0.5 1 --output cut_fast.mp4 --mode fast

# 适配比例：居中裁切 / 补黑边；max-width 限制宽度（高度等比）
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  fit /tmp/video_lite_demo/demo.mp4 --aspect 9:16 --mode crop --output portrait.mp4 --max-width 360
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  fit /tmp/video_lite_demo/demo.mp4 --aspect 1:1 --mode pad --output square.mp4

# 抽帧拼图（每 0.5s 一帧，默认 3x3、每格宽 320）
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  frames /tmp/video_lite_demo/demo.mp4 --output sheet.jpg --every 0.5

# 统一导出 MP4（H.264/MPEG-4 + AAC + faststart，可设高度）
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  export /tmp/video_lite_demo/demo.mp4 --output web.mp4 --video-bitrate 2M --max-height 240

# 音频：抽出为 M4A / 静音 / 替换为新音轨（这里用刚抽出的 2 秒 sound.m4a 换回原视频）
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  audio /tmp/video_lite_demo/demo.mp4 --output sound.m4a --action extract
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  audio /tmp/video_lite_demo/demo.mp4 --output muted.mp4 --action mute
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  audio /tmp/video_lite_demo/demo.mp4 --output replaced.mp4 --action replace \
  --audio-path /tmp/video_lite_demo/out/sound.m4a

# 拼接：先裁出两段规格一致的片段，再无损拼接（不兼容会直接报错）
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  trim /tmp/video_lite_demo/demo.mp4 0 1 --output part1.mp4 --mode precise
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  trim /tmp/video_lite_demo/demo.mp4 1 1 --output part2.mp4 --mode precise
node video_lite.js --out-dir /tmp/video_lite_demo/out \
  concat /tmp/video_lite_demo/out/part1.mp4 /tmp/video_lite_demo/out/part2.mp4 --output joined.mp4

# 读取已有输出做 probe（不受 out-dir 限制）
node video_lite.js probe /tmp/video_lite_demo/out/cut.mp4

# 启动 MCP stdio 服务器（给 MCP 客户端用）
node video_lite.js --out-dir /tmp/video_lite_demo/out serve
```

本机逐条实跑的结果（640×360 demo、h264_videotoolbox）：

| 命令输出 | 实测结果 |
| --- | --- |
| `cut.mp4` | 640×360 h264 + aac，**1.000 s**，23,580 B |
| `cut_fast.mp4` | 流拷贝，**1.115 s**（关键帧吸附；`note` 提示实际时长可能偏离请求） |
| `portrait.mp4` | **360×640** h264 + aac，2.000 s（`--max-width 360` 未小于目标宽） |
| `square.mp4` | **360×360** h264 + aac，2.000 s（左右补黑边） |
| `sheet.jpg` | mjpeg **960×540**，时间戳 `[0, 0.5, 1, 1.5]`（4 帧，3×3 网格其余 5 格黑） |
| `web.mp4` | **426×240** h264 + aac，2.000 s |
| `sound.m4a` | 仅 AAC 音频，2.000 s（无视频流） |
| `muted.mp4` | 640×360 h264，2.000 s，无音频 |
| `replaced.mp4` | 640×360 h264 + aac，2.000 s（视频流拷贝，音轨重编码 AAC） |
| `part1.mp4` / `part2.mp4` | 1.022 s / 1.000 s（均 h264 + aac） |
| `joined.mp4` | 2.022 s，h264 + aac，2 段拼接 |
| `probe out/cut.mp4` | `640x360 \| h264 \| 30 fps \| 1.000s \| 23.0 KB \| audio aac 2ch 44100Hz` |
| 重跑 `trim … --output cut.mp4` | 退出码 2，stderr：`Error: output already exists (refusing to overwrite): cut.mp4` |

### `probe` 输出示例（本机实测）

```json
{
  "path": "/tmp/video_lite_demo/demo.mp4",
  "format": "mov,mp4,m4a,3gp,3g2,mj2",
  "size_bytes": 45589,
  "duration": 2,
  "bitrate": 182356,
  "has_video": true,
  "video_codec": "h264",
  "width": 640,
  "height": 360,
  "fps": 30,
  "pixel_format": "yuv420p",
  "rotation": 0,
  "has_audio": true,
  "audio_codec": "aac",
  "audio_channels": 2,
  "audio_sample_rate": 44100,
  "summary": "640x360 | h264 | 30 fps | 2.000s | 44.5 KB | audio aac 2ch 44100Hz"
}
```

（数值随素材与编码器变化；`probe` 不信任文件名/扩展名，按内容解析。）

写操作的结果形状（示意，`output_probe` 是完整的 probe 对象，此处省略其字段）：

```json
{
  "ok": true,
  "tool": "trim",
  "output": "/tmp/video_lite_demo/out/cut.mp4",
  "summary": "640x360 | h264 | 30 fps | 1.000s | 23.0 KB | audio aac 2ch 44100Hz",
  "output_probe": { "path": "/tmp/video_lite_demo/out/cut.mp4", "…": "probe 字段" },
  "mode": "precise",
  "start": 0.5,
  "duration": 1,
  "input_duration": 2,
  "video_encoder": "h264_videotoolbox"
}
```

---

## 工具参考（7 个）

所有写操作共用的结果字段：`ok`（true）、`tool`（工具名）、`output`（最终绝对路径）、`summary`（输出 probe 的摘要）、`output_probe`（对最终输出的完整 probe）、以及各工具自己的字段。`probe` 直接返回 probe 对象。

### 1. `probe`

```
probe(input)
```

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `input` | 是 | 本地媒体文件路径 |

- 用 `ffprobe -v error -print_format json -show_format -show_streams <abs path>` 解析；**不信任扩展名**；跳过 `attached_pic` 封面流。
- 返回字段：`path`、`format`、`size_bytes`、`duration`（秒，保留 3 位）、`bitrate`（bps）、`has_video`、`video_codec`、`width`、`height`、`fps`、`pixel_format`、`rotation`（0–359，取 side_data 或 tags.rotate）、`has_audio`、`audio_codec`、`audio_channels`、`audio_sample_rate`、`summary`。
- `fps` 优先 `avg_frame_rate`、再 `r_frame_rate`；`duration` 格式头缺失时取各流最大 duration；`bitrate` 缺失时尝试累加流码率，否则 0。
- **豁免**输入大小/时长上限，不创建输出目录、不写文件。

### 2. `trim`

```
trim(input, start, duration, output, mode="precise")
```

| 参数 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `input` | 是 | | 输入视频路径 |
| `start` | 是 | | 起始秒，≥ 0，必须小于输入时长 |
| `duration` | 是 | | 时长秒，> 0；`start + duration` 不能超过输入时长（容差 0.05 s） |
| `output` | 是 | | 相对 out-dir 的新文件路径，必须以 `.mp4` 结尾 |
| `mode` | 否 | `precise` | `fast` 或 `precise`（大小写/首尾空格忽略） |

- `fast` = **流拷贝**：`-ss S -i in -t D -c copy -avoid_negative_ts make_zero -movflags +faststart`。起点会吸附到最近的关键帧，实际时长可能偏离请求值；结果里带 `note` 说明。
- `precise` = **重编码**（帧准确）：`-ss S -i in -t D -c:v <encoder> -b:v 4M -pix_fmt yuv420p`，有音轨时 `-c:a aac -b:a 128k`，无音轨 `-an`，再加 `-movflags +faststart`。
- 结果额外字段：`mode`、`start`、`duration`、`input_duration`；`precise` 还有 `video_encoder`，`fast` 有 `note`。

### 3. `concat`

```
concat(inputs, output)
```

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `inputs` | 是 | 至少 2 个输入视频路径（数组，按顺序） |
| `output` | 是 | 相对 out-dir 的新 `.mp4` 路径 |

- 逐个 probe，比较兼容性键：`video_codec`、`width`、`height`、`fps`、`pixel_format`、`rotation`、`has_audio`、`audio_codec`、`audio_channels`、`audio_sample_rate`。任何一项不同 → 报错，列出差异，并建议先用 `export` / `fit` 统一规格后再拼（不静默重编码、不乱拼）。
- 兼容时用 `concat` demuxer + `-c copy`：临时目录中写入列表文件（`file '<绝对路径>'`，单引号按 `'\''` 转义；含换行/CR 的路径拒绝），`ffmpeg -y -hide_banner -loglevel error -f concat -safe 0 -i list -c copy -movflags +faststart temp`；临时目录结束自动清理（`fs.rmSync`）。
- 结果额外字段：`inputs`（绝对路径数组）、`input_count`、`note`。
- 注意：每个输入都必须通过默认 2 GiB / 30 分钟限制；严格兼容意味着音频有无/编码不同也会拒绝（先用 `export` 统一；`export` 对无音轨输入输出无音轨、对有音轨输入输出 AAC，二者仍需先统一才能拼）。

### 4. `fit`

```
fit(input, aspect, output, mode="crop", max_width=null)
```

| 参数 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `input` | 是 | | 输入视频路径 |
| `aspect` | 是 | | `9:16`、`1:1`、`16:9` 或任意 `W:H`（正整数，每边 1–10000；内部约分） |
| `output` | 是 | | 相对 out-dir 的新 `.mp4` 路径 |
| `mode` | 否 | `crop` | `crop`（居中裁切）或 `pad`（补黑边，黑色固定为 `black`） |
| `max_width` | 否 | | 16–7680 的整数；向下取偶；限制输出宽度、高度等比缩放 |

**目标尺寸规则**：目标比例的短边先取输入的短边。`short = min(输入宽, 输入高)`；`aspect >= 1` 时 `H = short, W = short × ratio`；`aspect < 1` 时 `W = short, H = short / ratio`；再应用 `max_width` 上限，宽高各自四舍五入到偶数；若任一边 > 8192 则报错（请给 `max_width` 或换比例）。例：640×360 输入，9:16 → 360×640；1:1 → 360×360；16:9 → 640×360；9:16 加 `max_width=180` → 180×320。

- `crop` 滤镜：`scale=W:H:force_original_aspect_ratio=increase,crop=W:H`。
- `pad` 滤镜：`scale=W:H:force_original_aspect_ratio=decrease,pad=W:H:(ow-iw)/2:(oh-ih)/2:black`。
- 视频用选中的编码器、`-b:v 4M -pix_fmt yuv420p`；有音轨时 `-c:a aac -b:a 128k`，无音轨 `-an`；`-movflags +faststart`。
- **没有 AI 人脸追踪，裁切始终居中**；`pad` 默认黑边，不支持自定义颜色。
- 结果额外字段：`aspect`（约分后）、`mode`、`width`、`height`、`input_width`、`input_height`、`max_width`（生效值或 null）、`video_encoder`、`crop_or_pad`。

### 5. `frames`

```
frames(input, output, every, cols=3, rows=3, width=320, start=null, duration=null)
```

| 参数 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `input` | 是 | | 输入视频路径 |
| `output` | 是 | | 相对 out-dir 的新 `.jpg` / `.jpeg` 路径 |
| `every` | 是 | | 抽帧间隔秒，0.01–86400 |
| `cols` / `rows` | 否 | 3 / 3 | 各 1–6，`cols × rows ≤ 36` |
| `width` | 否 | 320 | 每格宽度（16–3840，向下取偶；高度按比例并取偶） |
| `start` | 否 | 0 | 窗口起点秒，≥ 0，必须小于输入时长 |
| `duration` | 否 | | 窗口长度秒，> 0；`start + duration` 不超输入时长（容差 0.05 s） |

- 窗口：`duration` 未给时 `window = min(输入时长 - start, every × cols × rows)`；显式给出时若 `window > every × slots` 则报错（提示减小 duration、增大 every 或扩大网格，最大 36 帧），不会让多余帧被悄悄丢掉。
- 采样数：`expected = min(slots, floor((window - 1e-9) / every) + 1)`（与 ffmpeg `fps` 滤镜在实测中的取帧数一致，如 2 s / every=0.5 → 4 帧；1 s / every=1 → 1 帧；1 s / every=0.5 → 2 帧）。
- 命令：`ffmpeg -y -hide_banner -loglevel error -ss START -t WINDOW -i INPUT -vf "fps=1/EVERY,scale=WIDTH:-2,tile=COLSxROWS" -frames:v 1 -update 1 -q:v 3 TEMP.jpg`；输出一张 JPEG 拼图，按行优先填充，空余格保持黑；没有文字/时间码叠加。
- 结果额外字段：`timestamps`（名义采样时间 `start + k × every`，k=0…expected-1，保留 3 位小数）、`frames_expected`、`slots`、`cols`、`rows`、`every`、`width`、`start`、`duration`（实际窗口）、`note`。
- 输出 probe 是 JPEG 图像（`mjpeg`）；`has_video` 为 true，`duration` 为图像序列时长（通常 0.04 s）。

### 6. `export`

```
export(input, output, video_bitrate="4M", audio_bitrate="128k", max_height=null)
```

| 参数 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `input` | 是 | | 输入视频路径（必须含视频流） |
| `output` | 是 | | 相对 out-dir 的新 `.mp4` 路径 |
| `video_bitrate` | 否 | `4M` | `^\d+(\.\d+)?[kKmM]?$` 且数值 > 0（如 `4M`、`3500k`、`800000`） |
| `audio_bitrate` | 否 | `128k` | 同上；输入无音轨时忽略并加 `-an` |
| `max_height` | 否 | | 16–4320 整数，向下取偶；用 `-vf scale=-2:MAX_HEIGHT` 把输出高度设为该值（输入更小时也会缩放），宽度自动取偶 |

- 命令：`-i input [-vf scale=-2:MAX_HEIGHT] -c:v <encoder> -b:v VB -pix_fmt yuv420p`，有音轨时 `-c:a aac -b:a AB`，无音轨 `-an`，最后 `-movflags +faststart`。
- 编码器按 `h264_videotoolbox` → `libx264` → `mpeg4` 自动选择。用 `mpeg4` 或 `h264_videotoolbox` 时质量只能靠码率控制（结果 `note` 会提示）；没有 `libx264` 时同样靠调整 `video_bitrate`。
- 结果额外字段：`video_encoder`、`audio_encoder`（无音轨 null）、`video_bitrate`、`audio_bitrate`（无音轨 null）、`max_height`（生效值或 null）、`input_has_audio`；按编码器可能带 `note`。

### 7. `audio`

```
audio(input, output, action, audio_path=null)
```

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `input` | 是 | 输入文件（extract 时也可是纯音频；replace/mute 需要视频流） |
| `output` | 是 | 相对 out-dir 的新路径：`extract` 必须 `.m4a`；`replace`/`mute` 必须 `.mp4` |
| `action` | 是 | `extract` / `replace` / `mute` |
| `audio_path` | replace 必填 | 新音频文件；必须存在且有音频流，同样受大小/时长上限约束 |

- `extract`：输入必须有音轨，否则报错。命令 `-i input -vn -c:a aac -b:a 192k -movflags +faststart temp.m4a`。结果额外：`action`、`audio_bitrate`（`"192k"`）。
- `mute`：输入必须有视频流；**无音轨输入也允许**（幂等去掉音频）。命令 `-i input -map 0:v:0 -an -c:v copy -movflags +faststart temp.mp4`。结果额外：`action`、`input_had_audio`。
- `replace`：输入必须有视频流，`audio_path` 必须有音轨。命令 `-i input -i audio -map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 192k -shortest -movflags +faststart temp.mp4`（视频流直接拷贝；新音频重编码为 AAC 192k；时长取两者较短）。结果额外：`action`、`audio_input`、`audio_input_duration`、`audio_bitrate`、`note`。

---

## 输出安全与限制

- **只写 `out_dir`**：`--out-dir` / `AGENT_VIDEO_OUT` / `./video_out`。`output` 只接受相对路径：拒绝绝对路径、盘符、`~`、反斜杠、空路径段、`.`、`..`、首尾空白、NUL、扩展名不符、空文件名；父目录按需创建，但逐段 `lstat`/`realpath` 检查符号链接，逃出 out_dir 立即报错，且不会通过越界符号链接在 out_dir 外创建目录；最后用 `path.relative` 再次确认最终父目录在 out_dir 内。
- **绝不覆盖**：输出路径已存在（包括坏符号链接 `lstat`）→ 拒绝；输出与任一输入是同一 `realpath` → 拒绝；ffmpeg 完成后再检查一次目标是否存在才 `fs.renameSync`（同目录原子改名）。
- **临时文件 + 原子改名 + 执行后验证**：ffmpeg 写入同目录的 `.video-lite-tmp-<32位hex>.<ext>`；成功后 `fs.renameSync` 到最终名，再 `ffprobe` 最终文件；需要视频/音频流的工具会验证流存在。任何环节失败（ffmpeg 非零、超时、未产出文件、验证失败）都会删除临时文件；若最终文件已生成但验证失败也会删掉。临时文件在 `finally` 清理。
- **参数校验先于执行**：`concat` 兼容性、`fit` 尺寸、`frames` 窗口上限、输出路径等都在启动 ffmpeg 前检查。
- **不拼 shell、不接收用户 filter**：所有子进程都是 `child_process.spawnSync(file, argvArray, { timeout, killSignal: "SIGKILL", encoding: "utf8", maxBuffer: 16 MiB, stdio: ["ignore","pipe","pipe"] })`；滤镜字符串只由固定模板 + 经校验的数字组成。
- **超时**：默认 120 s（`AGENT_VIDEO_TIMEOUT`，1–600）；`spawnSync` 超时会向子进程发 `SIGKILL`，错误类似 `ffmpeg timed out after 120s and was killed[: stderr 尾部]`。
- **错误只回 stderr 尾部**：最多最后 600 字符（`tail`）；ffprobe/ffmpeg 非零退出、无效 JSON、可执行文件找不到、启动失败都转换成 `VideoLiteError`（CLI 退出码 2、stderr `Error: …`；MCP 为 `isError: true`）。
- **输入限制**：每个输入（包括 `audio replace` 的 `audio_path`、`concat` 的每一段）默认 > 2 GiB 或 > 30 分钟拒绝；`probe` 豁免。可用 `AGENT_VIDEO_MAX_BYTES` / `AGENT_VIDEO_MAX_DURATION` 调整。
- **临时 list 目录**：`concat` 用 `fs.mkdtempSync(path.join(os.tmpdir(), "video-lite-"))`，`finally` 中 `fs.rmSync(..., {recursive: true, force: true})` 清理。
- 无网络访问、无遥测、无第三方依赖。

---

## 环境变量

| 变量 | 默认 | 范围/说明 |
| --- | --- | --- |
| `AGENT_VIDEO_OUT` | `./video_out` | 未给 `--out-dir` 时的输出目录 |
| `AGENT_VIDEO_MAX_BYTES` | `2147483648`（2 GiB） | 单个输入大小上限（字节），最小 1024，最大 `Number.MAX_SAFE_INTEGER`（9007199254740991）；`probe` 不检查 |
| `AGENT_VIDEO_MAX_DURATION` | `1800`（30 分钟） | 单个输入时长上限（秒），0.1–86400；`probe` 不检查 |
| `AGENT_VIDEO_TIMEOUT` | `120` | 每次 ffmpeg/ffprobe 调用的超时秒数，1–600 |

环境变量在创建 `VideoLite` 实例时读取；非法值会报清晰错误（CLI 退出码 2）。命令行参数优先于环境变量。

---

## 测试与实跑结果

### 运行方式

```bash
node tests/video_lite.test.js
```

（本机没有用 `node --test`；测试文件自带运行器，直接执行即可。）

### 本机实跑输出尾部（Node v24.24.0 + 真实 ffmpeg/ffprobe 9.0.2，iPhone）

```text
# node v24.24.0
# ffmpeg version 9.0.2 Copyright (c) 2000-2026 the FFmpeg developers
# ffprobe version 9.0.2 Copyright (c) 2007-2026 the FFmpeg developers
# encoder: h264_videotoolbox + aac (probe codec h264)
...
ok 24 - real CLI: probe and all seven tools end-to-end (2970ms)
ok 25 - real CLI: help/version, error exits, env limits and missing binaries (2756ms)
ok 26 - real MCP: handshake, notifications, tools/list, ping, malformed JSON and protocol errors (138ms)
ok 27 - real MCP: all seven tools end-to-end and tool errors are isError (645ms)

1..27
# tests 27
# pass 27
# fail 0
# duration_ms 9224

ALL TESTS PASSED
```

**27 项全部通过，0 skip**（不是 mock 替代真实 ffmpeg：真实媒体用例如下全部在本机执行）。测试夹具在运行时用 rawvideo（`rgb24` 文件，640×360 / 320×180）与 raw PCM（`s16le`、44100 Hz、立体声文件）经本机 ffmpeg 生成到临时目录，结束清理；不探测/不依赖 lavfi 与网络。

覆盖内容：

- **纯逻辑/模拟（14 项）**：数值/格式/码率/aspect/mode/fit 尺寸辅助；相对路径安全、临时文件与 concat 转义；绝对/`..`/反斜杠/盘符/坏扩展名拒绝；已有文件、坏符号链接、同输入、符号链接目录逃逸、父路径为文件；mock ffprobe 解析（按内容而非 `.txt` 扩展名、fps 比例、rotation、attached_pic 跳过、音频/图像/纯音频、流 duration 回退）；probe 错误/tail ≤600；参数先校验；配置/上限/流要求；编码器优先级与失败（stub `spawnSync`）；7 工具命令数组/滤镜常量构造、时间戳与窗口上限、concat 列表文件、不兼容差异、失败清理、拒绝覆盖、输出安全；**真实子进程**超时杀进程（假 ffmpeg Node 脚本，1s 超时实测）、stderr 尾部截断、二进制缺失；MCP 工具表/握手/ping/协议错误/isError 单测。
- **真实 ffmpeg 媒体（8 项）**：
  - `probe` 字段与内容探测（含改名 `.bin`、纯音频 `.m4a`、无音轨 320×180）；
  - `trim` fast / precise、时长、输入 SHA-256 未变、拒绝覆盖、越界报错；
  - `fit` 9:16 crop（`max_width=180` → 180×320；完整 360×640）、1:1 pad → 360×360、音频保留；
  - `frames` 默认 3×3（4 帧、960×540 mjpeg、时间戳 [0,0.5,1,1.5]）与窗口（320×180、[0.5,1]），以及覆盖帧数上限报错；
  - `export` `max_height=240` → 高 240 偶数宽、保留 AAC；无音轨输入导出（`-an`）；
  - `audio` extract（仅 AAC M4A）、mute（无音频视频、无音轨输入也可 mute）、replace（2 s 视频 + 1 s 新音轨 → 约 1 s，视频流拷贝），以及无音轨 extract、replace 缺 `audio_path`、`audio_path` 无音轨等错误；
  - `concat` 兼容拼接（base + other，约 3.5 s，视频+音频）、不兼容报错并建议 export/fit、不产出坏文件、拒绝覆盖；
  - 输出安全（越界/绝对/坏扩展名/同输入拒绝、嵌套子目录输出、probe 读取输出、无临时文件残留）。
- **真实 CLI 子进程（2 项）**：`--version`/`--help`/子命令帮助；`probe`/`trim`/`concat`/`fit`/`frames`/`export`/`audio`（extract/mute/replace）全部经 Node 子进程 + 真实 ffmpeg 跑通并校验 JSON 与输出文件；错误退出码 2、stdout 为空；选项放在子命令前后均可、`-o` 别名；`AGENT_VIDEO_OUT`、`AGENT_VIDEO_MAX_BYTES` 限制与 probe 豁免、非法环境变量、缺失 ffmpeg 路径报错。
- **真实 MCP stdio 子进程（2 项）**：
  - 握手：`initialize`（协议版本候选/回显、serverInfo、capabilities、instructions）、`notifications/initialized` 不回复、`tools/list` 7 工具、`ping`、坏 JSON → `-32700`、未知方法 → `-32601`、空 params/坏 arguments/空 name → `-32602`、非对象请求 → `-32600`，服务器随后仍可用；
  - 全部 7 工具经真实 MCP 调用跑通（probe、trim×2、concat、fit、frames、export、audio extract/mute/replace），工具错误以 `isError: true` + `Error: …` 返回（缺文件、覆盖、路径穿越、未知工具、缺参数、replace 缺 audio_path、不兼容 concat），退出码 0、stderr 为空、无临时残留。

### README 示例实跑

`快速开始` 里的 Node rawvideo 生成块与 7 条 ffmpeg 编码命令已在本机实跑，得到 45,589 字节 `demo.mp4`；`CLI 用法与示例` 里的 14 条普通工具命令已逐条实跑并得到上表结果；`serve` 由测试中的真实 MCP stdio 子进程覆盖；重复输出被拒绝（`Error: output already exists (refusing to overwrite): cut.mp4`，退出码 2）。

---

## 已知限制 / 非目标

- **运行环境**：Node.js 24（本机 v24.24.0）+ Node 能启动的 `ffmpeg`/`ffprobe`。在 Node 文件系统看不到 `/usr/bin/ffmpeg` 的环境里（如本机），默认会退回 `PATH` 中的 `ffmpeg`/`ffprobe`；也可显式 `--ffmpeg`/`--ffprobe`。没有在更老 Node 版本上验证。
- **同步阻塞**：每次 ffmpeg/ffprobe 调用是 `spawnSync`，CLI/MCP 在单个工具执行期间阻塞（MCP 一次处理一个请求）；没有进度回调、任务队列、并发或取消。超时默认 120 s，超时发 `SIGKILL` 并清理临时输出。
- **编码器**：本机 ffmpeg 9.0.2 只有 `h264_videotoolbox`/`hevc_videotoolbox`/`mpeg4`/`aac`（没有 `libx264`/`libx265`/`libvpx`/`libmp3lame`）。本机自动选 `h264_videotoolbox`；`trim`/`fit` 固定 4M/128k，`export` 可调码率；用 VideoToolbox 或 mpeg4 时质量只能靠码率控制；不选 HEVC；所有重编码音频统一 AAC（`replace` 也把新音轨重编码为 AAC 192k）。
- **不做字幕/叠加**：无 `drawtext`/`subtitles`/`ass`，不烧字幕、不加时间码/水印/文字。
- **不做 lavfi 输入源 / 网络协议**：不接 URL、不用 testsrc；测试素材用 rawvideo/s16le 文件。
- **fit 居中裁切/黑边**：没有 AI 人脸追踪，不能指定裁切偏移或 pad 颜色。
- **trim fast**：流拷贝受关键帧限制，时长/起点可能与请求不同；要帧准确用默认 `precise`（重编码、固定码率）。
- **concat 严格兼容**：不自动缩放/转码/补音轨；不兼容直接报错。需要先 `export`/`fit` 统一（注意：`export` 对无音轨输入输出无音轨、对有音轨输入输出 AAC，二者不能直接混拼）。列表文件不支持含换行/CR 的路径。
- **frames**：最多 36 帧；`every` 0.01–86400 s；cols/rows 各 1–6；输出单张 JPEG（无 PNG/WebP/文字标签）；显式窗口超过 `every × 格数` 直接报错；返回的时间戳是名义窗口起点 + k×every（与 fps 滤镜实测取帧数一致，但极端边界帧由 ffmpeg 决定）。
- **输出限制**：写操作输出只能是 out-dir 内的新相对路径并强制扩展名（视频 `.mp4`、拼图 `.jpg/.jpeg`、音频提取 `.m4a`）；不支持覆盖、追加、批量、模板、断点续传；`probe` 不限输入，也不要求输入在 out-dir 内。
- **时间/大小**：所有非 probe 工具受 2 GiB / 30 分钟默认限制；错误只保留 stderr 末尾 600 字符；输出目录创建失败、越界、同输入都有明确 `Error: …`。
- **路径**：输入路径按当前工作目录解析（支持 `~`）；输出路径不允许 `..`/绝对路径（只能相对 out-dir）；`output` 不能有首尾空白或反斜杠。
- **MCP 范围**：只实现 tools 能力（无 resources/prompts、无进度通知/取消）；stdio 换行 JSON-RPC；`protocolVersion` 原样回显请求值（缺省 `2024-11-05`）；工具错误以 `isError: true` 文本返回，不是 JSON-RPC error（协议级参数错误才是 `-32602`）。
- **测试**：依赖本机真实 ffmpeg/ffprobe；未提供 CI workflow 文件（在 CI 里装好 ffmpeg 后运行 `node tests/video_lite.test.js` 即可）；测试会在系统临时目录短暂生成几十 MB 的 raw 素材，结束自动清理。
- **示例输入生成**：快速开始用外部 `ffmpeg` 命令（不是 `video_lite.js`）生成 demo 素材；需要本机 `ffmpeg` 在 shell 的 PATH 中可用。

---

## License

MIT，见 [LICENSE](LICENSE)。灵感来源：[kajisho5/ffmpeg-skill](https://github.com/kajisho5/ffmpeg-skill)（仅设计思路）。
