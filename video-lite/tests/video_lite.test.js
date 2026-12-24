#!/usr/bin/env node
"use strict";

/*
 * Tests for video_lite.js.
 *
 * Run directly (node --test is not used on this machine):
 *     node tests/video_lite.test.js
 *
 * The real-media tests are NOT skipped: they generate fixtures with rawvideo
 * and raw PCM files via the local ffmpeg (no lavfi, no network), then run each
 * tool, plus the CLI and the MCP stdio server as real child processes.
 */

const assert = require("assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const crypto = require("crypto");
const cp = require("child_process");
const readline = require("readline");

const ROOT = path.resolve(__dirname, "..");
const SCRIPT = path.join(ROOT, "video_lite.js");
const vl = require(SCRIPT);

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

let TMP_ROOT = null;
let OUT_COUNTER = 0;
const media = {};
let videoEncoder = null;
let audioEncoder = null;
let expectedVideoCodec = null;

const ENV_KEYS = [
  "AGENT_VIDEO_OUT",
  "AGENT_VIDEO_TIMEOUT",
  "AGENT_VIDEO_MAX_BYTES",
  "AGENT_VIDEO_MAX_DURATION",
];

const BASE_INFO = {
  path: "/tmp/placeholder.mp4",
  format: "mov,mp4,m4a,3gp,3g2,mj2",
  size_bytes: 39907,
  duration: 2,
  bitrate: 159628,
  has_video: true,
  video_codec: "h264",
  width: 320,
  height: 180,
  fps: 30,
  pixel_format: "yuv420p",
  rotation: 0,
  has_audio: true,
  audio_codec: "aac",
  audio_channels: 2,
  audio_sample_rate: 44100,
  summary: "320x180 | h264 | 30 fps | 2.000s | 39.0 KB | audio aac 2ch 44100Hz",
};

function baseInfo(overrides = {}) {
  return Object.assign({}, BASE_INFO, overrides);
}

function cleanEnv(extra) {
  const env = Object.assign({}, process.env);
  for (const key of ENV_KEYS) delete env[key];
  if (extra) Object.assign(env, extra);
  return env;
}

function runProcess(cmd, args, options = {}) {
  return cp.spawnSync(cmd, args, Object.assign(
    { encoding: "utf8", timeout: 120000, maxBuffer: 64 * 1024 * 1024 },
    options
  ));
}

function runNode(args, options = {}) {
  return runProcess(process.execPath, [SCRIPT, ...args], Object.assign(
    { cwd: ROOT, env: cleanEnv() },
    options
  ));
}

function assertCliOk(proc, label) {
  assert.strictEqual(proc.stderr, "", `${label}: stderr should be empty, got: ${proc.stderr}`);
  assert.strictEqual(proc.status, 0, `${label}: exit ${proc.status}; stderr=${proc.stderr}`);
  return JSON.parse(proc.stdout);
}

function assertCliError(proc, label, pattern) {
  assert.strictEqual(proc.status, 2, `${label}: expected exit 2, got ${proc.status}`);
  assert.strictEqual(proc.stdout, "", `${label}: stdout should be empty`);
  assert.ok(proc.stderr.trim().length > 0, `${label}: stderr should not be empty`);
  if (pattern) assert.match(proc.stderr, pattern, `${label}: stderr=${proc.stderr}`);
}

function sha256(file) {
  return crypto.createHash("sha256").update(fs.readFileSync(file)).digest("hex");
}

function approx(actual, low, high, label) {
  assert.ok(
    typeof actual === "number" && actual >= low && actual <= high,
    `${label || "value"} ${actual} is not within [${low}, ${high}]`
  );
}

function makeOutDir(prefix = "out") {
  OUT_COUNTER += 1;
  return fs.mkdtempSync(path.join(TMP_ROOT, `${prefix}-${OUT_COUNTER}-`));
}

function dummyFile(relative, data = "fake-media-bytes") {
  const target = path.join(TMP_ROOT, relative);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, data);
  return target;
}

function listFilesRecursive(dir) {
  if (!fs.existsSync(dir)) return [];
  const found = [];
  const walk = (current) => {
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) walk(full);
      else found.push(full);
    }
  };
  walk(dir);
  return found;
}

function relativeFiles(dir) {
  return listFilesRecursive(dir)
    .map((file) => path.relative(dir, file).split(path.sep).join("/"))
    .sort();
}

function indexOfArg(argv, flag) {
  const index = argv.indexOf(flag);
  assert.notStrictEqual(index, -1, `missing ${flag} in ${argv.join(" ")}`);
  return index;
}

function argAfter(argv, flag) {
  return argv[indexOfArg(argv, flag) + 1];
}

// ---------------------------------------------------------------------------
// Fixture generation (real ffmpeg, rawvideo / s16le files)
// ---------------------------------------------------------------------------

function writeRawVideo(file, width, height, fps, seconds, phase) {
  const frames = Math.round(fps * seconds);
  const row = Buffer.alloc(width * 3);
  const fd = fs.openSync(file, "w");
  try {
    for (let n = 0; n < frames; n += 1) {
      const r = (40 + n * 3 + phase) % 255;
      const g = (60 + phase * 7) % 255;
      const b = (200 - (n % 100)) % 255;
      for (let x = 0; x < width; x += 1) {
        row[x * 3] = r;
        row[x * 3 + 1] = g;
        row[x * 3 + 2] = b;
      }
      const frame = Buffer.alloc(width * height * 3);
      for (let y = 0; y < height; y += 1) row.copy(frame, y * width * 3);
      fs.writeSync(fd, frame);
    }
  } finally {
    fs.closeSync(fd);
  }
}

function writeRawAudio(file, seconds, freq) {
  const sampleRate = 44100;
  const samples = Math.round(sampleRate * seconds);
  const buffer = Buffer.alloc(samples * 4);
  for (let i = 0; i < samples; i += 1) {
    const value = Math.trunc(8000 * Math.sin((2 * Math.PI * freq * i) / sampleRate));
    buffer.writeInt16LE(value, i * 4);
    buffer.writeInt16LE(value, i * 4 + 2);
  }
  fs.writeFileSync(file, buffer);
}

function ffmpegCheck(args, label) {
  const proc = cp.spawnSync("ffmpeg", args, {
    encoding: "utf8",
    timeout: 120000,
    maxBuffer: 16 * 1024 * 1024,
  });
  if (proc.error || proc.status !== 0) {
    throw new Error(
      `${label} failed: ${proc.error ? proc.error.message : ""} status=${proc.status} stderr=${proc.stderr}`
    );
  }
}

function buildFixtures() {
  if (!fs.existsSync(SCRIPT)) throw new Error(`missing ${SCRIPT}`);
  const ffmpegVersion = cp.spawnSync("ffmpeg", ["-version"], { encoding: "utf8", timeout: 15000 });
  const ffprobeVersion = cp.spawnSync("ffprobe", ["-version"], { encoding: "utf8", timeout: 15000 });
  if (ffmpegVersion.error || ffmpegVersion.status !== 0) {
    throw new Error(`ffmpeg is not runnable from Node: ${ffmpegVersion.error ? ffmpegVersion.error.message : ffmpegVersion.stderr}`);
  }
  if (ffprobeVersion.error || ffprobeVersion.status !== 0) {
    throw new Error(`ffprobe is not runnable from Node: ${ffprobeVersion.error ? ffprobeVersion.error.message : ffprobeVersion.stderr}`);
  }
  process.stdout.write(`# node ${process.version}\n`);
  process.stdout.write(`# ${ffmpegVersion.stdout.split(/\r?\n/)[0]}\n`);
  process.stdout.write(`# ${ffprobeVersion.stdout.split(/\r?\n/)[0]}\n`);

  const detectOut = path.join(TMP_ROOT, "detect-out");
  const detectApp = new vl.VideoLite({ outDir: detectOut });
  const encoders = detectApp._encoders();
  videoEncoder = encoders.video;
  audioEncoder = encoders.audio;
  expectedVideoCodec = videoEncoder === "mpeg4" ? "mpeg4" : "h264";
  process.stdout.write(`# encoder: ${videoEncoder} + ${audioEncoder} (probe codec ${expectedVideoCodec})\n`);

  const mediaDir = path.join(TMP_ROOT, "media");
  fs.mkdirSync(mediaDir, { recursive: true });
  const rawVideo = path.join(TMP_ROOT, "raw-video.raw");
  const rawAudio = path.join(TMP_ROOT, "raw-audio.raw");

  function makeVideo(name, width, height, fps, seconds, phase, freq) {
    writeRawVideo(rawVideo, width, height, fps, seconds, phase);
    const args = [
      "-y", "-hide_banner", "-loglevel", "error",
      "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", `${width}x${height}`, "-r", String(fps),
      "-i", rawVideo,
    ];
    if (freq !== null) {
      writeRawAudio(rawAudio, seconds, freq);
      args.push("-f", "s16le", "-ar", "44100", "-ac", "2", "-i", rawAudio);
    }
    args.push("-c:v", videoEncoder, "-b:v", "2M", "-pix_fmt", "yuv420p");
    if (freq !== null) args.push("-c:a", audioEncoder, "-b:a", "128k", "-shortest");
    else args.push("-an");
    const output = path.join(mediaDir, name);
    args.push("-movflags", "+faststart", output);
    ffmpegCheck(args, `fixture ${name}`);
    fs.rmSync(rawVideo, { force: true });
    fs.rmSync(rawAudio, { force: true });
    return output;
  }

  media.base = makeVideo("base.mp4", 640, 360, 30, 2.0, 0, 440);
  media.other = makeVideo("other.mp4", 640, 360, 30, 1.5, 25, 550);
  media.incompat = makeVideo("incompat.mp4", 320, 180, 30, 1.0, 45, null);

  writeRawAudio(rawAudio, 1.0, 660);
  const newAudio = path.join(mediaDir, "newaudio.m4a");
  ffmpegCheck(
    [
      "-y", "-hide_banner", "-loglevel", "error",
      "-f", "s16le", "-ar", "44100", "-ac", "2", "-i", rawAudio,
      "-c:a", audioEncoder, "-b:a", "128k", "-t", "1", newAudio,
    ],
    "fixture newaudio.m4a"
  );
  fs.rmSync(rawAudio, { force: true });
  media.newAudio = newAudio;

  for (const key of ["base", "other", "incompat", "newAudio"]) {
    if (!fs.existsSync(media[key]) || fs.statSync(media[key]).size <= 0) {
      throw new Error(`fixture missing or empty: ${media[key]}`);
    }
  }
}

// ---------------------------------------------------------------------------
// Fake-runner harness (unit tests: command construction, cleanup, safety)
// ---------------------------------------------------------------------------

class Harness {
  constructor(outDir, options = {}) {
    this.app = new vl.VideoLite(Object.assign({ outDir }, options));
    this.calls = [];
    this.concatLists = [];
    this.probePaths = [];
    this.runMode = "ok";
    this.runStderr = "ffmpeg failed hard";
    this.probeErrorFor = null;
    this.probeOverrides = options.probeOverrides || {};
    this.base = Object.assign({}, BASE_INFO, options.baseInfo || {});
    this.encoders = Object.assign({ video: "h264_videotoolbox", audio: "aac" }, options.encoders || {});
    this.app._probeFile = (target) => {
      this.probePaths.push(target);
      if (this.probeErrorFor && this.probeErrorFor(target)) {
        throw new vl.VideoLiteError("probe exploded after render");
      }
      return this.fakeProbe(target);
    };
    this.app._encoders = () => Object.assign({}, this.encoders);
    this.app._runCommand = (cmd, label, timeout) => this.fakeRun(cmd, label, timeout);
  }

  fakeProbe(target) {
    const info = Object.assign({}, this.base);
    const ext = path.extname(target).toLowerCase();
    const name = path.basename(target);
    if (ext === ".jpg" || ext === ".jpeg") {
      Object.assign(info, {
        has_video: true, video_codec: "mjpeg", width: 960, height: 540, fps: 25,
        pixel_format: "yuvj420p", rotation: 0, duration: 0.04, has_audio: false,
        audio_codec: null, audio_channels: null, audio_sample_rate: null,
        summary: "960x540 | mjpeg | 25 fps | 0.040s | 1.0 KB | no audio",
      });
    } else if (ext === ".m4a") {
      Object.assign(info, {
        has_video: false, video_codec: null, width: null, height: null, fps: null,
        pixel_format: null, rotation: 0, duration: 1, has_audio: true,
        audio_codec: "aac", audio_channels: 2, audio_sample_rate: 44100,
        summary: "1.000s | 10.0 KB | audio aac 2ch 44100Hz",
      });
    }
    if (Object.prototype.hasOwnProperty.call(this.probeOverrides, name)) {
      Object.assign(info, this.probeOverrides[name]);
    }
    info.path = target;
    return info;
  }

  fakeRun(cmd, label) {
    const argv = Array.from(cmd).map(String);
    this.calls.push({ label, cmd: argv });
    if (label === "ffmpeg") {
      const fIndex = argv.indexOf("-f");
      if (fIndex !== -1 && argv[fIndex + 1] === "concat") {
        const iIndex = argv.indexOf("-i");
        if (iIndex !== -1) this.concatLists.push(fs.readFileSync(argv[iIndex + 1], "utf8"));
      }
      if (this.runMode === "fail") {
        return { status: 1, signal: null, stdout: "", stderr: this.runStderr };
      }
      if (this.runMode === "empty") {
        return { status: 0, signal: null, stdout: "", stderr: "" };
      }
      const output = argv[argv.length - 1];
      fs.mkdirSync(path.dirname(output), { recursive: true });
      fs.writeFileSync(output, "FAKE-MEDIA");
    }
    return { status: 0, signal: null, stdout: "", stderr: "" };
  }

  lastFfmpeg() {
    for (let i = this.calls.length - 1; i >= 0; i -= 1) {
      if (this.calls[i].label === "ffmpeg") return this.calls[i].cmd;
    }
    return null;
  }

  outFiles() {
    return relativeFiles(this.app.outDir);
  }
}

function ffprobePayload(options = {}) {
  const streams = [];
  if (options.includeVideo !== false) {
    streams.push(Object.assign(
      {
        codec_type: "video", codec_name: "h264", width: 1920, height: 1080,
        avg_frame_rate: "30000/1001", r_frame_rate: "30000/1001",
        pix_fmt: "yuv420p", duration: "12.345",
      },
      options.video || {}
    ));
  }
  if (options.includeAudio !== false) {
    streams.push(Object.assign(
      { codec_type: "audio", codec_name: "aac", channels: 2, sample_rate: "48000", duration: "12.345" },
      options.audio || {}
    ));
  }
  const format = Object.assign(
    { format_name: "mov,mp4,m4a,3gp,3g2,mj2", duration: "12.3456", size: "0", bit_rate: "1234567" },
    options.format || {}
  );
  for (const key of Object.keys(format)) {
    if (format[key] === null) delete format[key];
  }
  return { format, streams };
}

// ---------------------------------------------------------------------------
// MCP stdio client (real subprocess)
// ---------------------------------------------------------------------------

class McpClient {
  constructor(args, env) {
    this.proc = cp.spawn(process.execPath, [SCRIPT, ...args], {
      cwd: ROOT,
      env: cleanEnv(env),
      stdio: ["pipe", "pipe", "pipe"],
    });
    this.lines = [];
    this.waiters = [];
    this.stderr = "";
    this.nextId = 0;
    this.closed = false;
    this.spawnError = null;
    this.proc.on("error", (err) => {
      this.spawnError = err;
      while (this.waiters.length) this.waiters.shift().reject(err);
    });
    this.proc.stderr.setEncoding("utf8");
    this.proc.stderr.on("data", (chunk) => {
      this.stderr += chunk;
    });
    this.rl = readline.createInterface({ input: this.proc.stdout, crlfDelay: Infinity });
    this.rl.on("line", (line) => {
      if (this.waiters.length) this.waiters.shift().resolve(line);
      else this.lines.push(line);
    });
    this.exitPromise = new Promise((resolve) => {
      this.proc.on("close", (code, signal) => resolve({ code, signal }));
    });
  }

  writeLine(text) {
    this.proc.stdin.write(`${text}\n`);
  }

  async readLine(timeoutMs = 60000) {
    if (this.lines.length) return this.lines.shift();
    if (this.spawnError) throw this.spawnError;
    return await new Promise((resolve, reject) => {
      const entry = {
        resolve: (line) => {
          clearTimeout(timer);
          resolve(line);
        },
        reject: (err) => {
          clearTimeout(timer);
          reject(err);
        },
      };
      const timer = setTimeout(() => {
        const index = this.waiters.indexOf(entry);
        if (index !== -1) this.waiters.splice(index, 1);
        reject(new Error(`MCP response timeout; stderr=${this.stderr}`));
      }, timeoutMs);
      this.waiters.push(entry);
    });
  }

  async request(method, params, requestId) {
    const id = requestId === undefined ? (this.nextId += 1) : requestId;
    const payload = { jsonrpc: "2.0", id, method };
    if (params !== undefined) payload.params = params;
    this.writeLine(JSON.stringify(payload));
    const line = await this.readLine();
    const response = JSON.parse(line);
    assert.strictEqual(response.id, id, `unexpected MCP response id: ${line}`);
    return response;
  }

  async notify(method, params) {
    const payload = { jsonrpc: "2.0", method };
    if (params !== undefined) payload.params = params;
    this.writeLine(JSON.stringify(payload));
  }

  async callTool(name, args, requestId) {
    const response = await this.request("tools/call", { name, arguments: args || {} }, requestId);
    return response.result;
  }

  async close() {
    if (this.closed) {
      return { code: null, signal: null, stderr: this.stderr, leftover: this.lines.slice() };
    }
    this.closed = true;
    try {
      this.proc.stdin.end();
    } catch (err) {
      // ignore
    }
    let killer = null;
    const timeout = new Promise((resolve) => {
      killer = setTimeout(() => {
        try {
          this.proc.kill("SIGKILL");
        } catch (err) {
          // ignore
        }
        resolve({ code: null, signal: "SIGKILL" });
      }, 20000);
    });
    const exit = await Promise.race([this.exitPromise, timeout]);
    if (killer) clearTimeout(killer);
    await new Promise((resolve) => setTimeout(resolve, 25));
    try {
      this.rl.close();
    } catch (err) {
      // ignore
    }
    return { code: exit.code, signal: exit.signal, stderr: this.stderr, leftover: this.lines.slice() };
  }
}

// ===========================================================================
// Unit tests (no real ffmpeg required, except where noted)
// ===========================================================================

test("helpers: formatting, numbers, bitrate, aspect, modes, dimensions", () => {
  assert.strictEqual(vl.fmtNum(1), "1");
  assert.strictEqual(vl.fmtNum(0.5), "0.5");
  assert.strictEqual(vl.fmtNum(1.25), "1.25");
  assert.strictEqual(vl.fmtNum(0.33333333), "0.333333");
  assert.strictEqual(vl.fmtNum(-0), "0");
  assert.strictEqual(vl.humanSize(0), "0 B");
  assert.strictEqual(vl.humanSize(1024), "1.0 KB");
  assert.strictEqual(vl.humanSize(2 * 1024 * 1024), "2.0 MB");
  assert.strictEqual(vl.evenFloor(17), 16);
  assert.strictEqual(vl.evenFloor(3), 2);
  assert.strictEqual(vl.evenRound(213.33), 214);
  assert.strictEqual(vl.evenRound(1.2), 2);

  assert.strictEqual(vl.asNumber("2.5", "x"), 2.5);
  assert.strictEqual(vl.asNumber(2, "x"), 2);
  for (const bad of [true, false, null, undefined, "", "abc", "nan", "inf", NaN, Infinity]) {
    assert.throws(() => vl.asNumber(bad, "x"), vl.VideoLiteError);
  }
  assert.strictEqual(vl.asInt(3, "x"), 3);
  assert.strictEqual(vl.asInt(3.0, "x"), 3);
  assert.strictEqual(vl.asInt("3", "x"), 3);
  for (const bad of [true, 3.5, "3.0", "abc", null, undefined]) {
    assert.throws(() => vl.asInt(bad, "x"), vl.VideoLiteError);
  }
  assert.strictEqual(vl.numberInRange("3", "x", 1, 5), 3);
  assert.throws(() => vl.numberInRange(6, "x", 1, 5), /between 1 and 5/);
  assert.strictEqual(vl.intInRange("3", "x", 1, 5), 3);
  assert.throws(() => vl.intInRange(0, "x", 1, 5), vl.VideoLiteError);

  for (const good of ["4M", "128k", "3500k", "800000", "4.5M", " 4M "]) {
    assert.strictEqual(vl.validateBitrate(good, "video_bitrate"), good.trim());
  }
  for (const bad of ["", " ", "4MB", "-4M", "M", "4.5.6M", 123, null, "0", "0k", "4 M"]) {
    assert.throws(() => vl.validateBitrate(bad, "video_bitrate"), vl.VideoLiteError);
  }

  assert.deepStrictEqual(vl.parseAspect("9:16"), [9, 16]);
  assert.deepStrictEqual(vl.parseAspect(" 18:32 "), [9, 16]);
  assert.deepStrictEqual(vl.parseAspect("16:9"), [16, 9]);
  assert.deepStrictEqual(vl.parseAspect("1:1"), [1, 1]);
  for (const bad of ["", "16x9", "9:16:1", "0:1", "1:0", "-9:16", "9 : 16", null, 123]) {
    assert.throws(() => vl.parseAspect(bad), vl.VideoLiteError);
  }

  assert.strictEqual(vl.parseMode(" FAST ", ["fast", "precise"], "precise", "mode"), "fast");
  assert.strictEqual(vl.parseMode(null, ["fast", "precise"], "precise", "mode"), "precise");
  assert.throws(() => vl.parseMode("copy", ["fast", "precise"], "precise", "mode"), /mode must be one of/);
  assert.throws(() => vl.parseMode(null, ["extract", "replace", "mute"], null, "action"), /action is required/);

  const longTail = vl.tail("HEAD" + "E".repeat(800) + "TAILMARK");
  assert.strictEqual(longTail.length, 600);
  assert.ok(longTail.endsWith("TAILMARK"));
  assert.ok(!longTail.includes("HEAD"));
  assert.ok((longTail.match(/E/g) || []).length <= 600);
  assert.strictEqual(vl.tail(null), "");
  assert.strictEqual(vl.tail("short"), "short");

  assert.deepStrictEqual(vl.fitDimensions(640, 360, 9, 16, null), [360, 640]);
  assert.deepStrictEqual(vl.fitDimensions(640, 360, 9, 16, 180), [180, 320]);
  assert.deepStrictEqual(vl.fitDimensions(640, 360, 9, 16, 118), [118, 210]);
  assert.deepStrictEqual(vl.fitDimensions(640, 360, 16, 9, null), [640, 360]);
  assert.deepStrictEqual(vl.fitDimensions(640, 360, 1, 1, null), [360, 360]);
  assert.deepStrictEqual(vl.fitDimensions(640, 360, 4, 3, null), [480, 360]);
  assert.deepStrictEqual(vl.fitDimensions(320, 180, 3, 4, null), [180, 240]);
  assert.deepStrictEqual(vl.fitDimensions(1920, 1080, 9, 16, 720), [720, 1280]);
  assert.deepStrictEqual(vl.fitDimensions(1080, 1920, 16, 9, 1280), [1280, 720]);
  const odd = vl.fitDimensions(321, 181, 1, 1, null);
  assert.strictEqual(odd[0] % 2, 0);
  assert.strictEqual(odd[1] % 2, 0);
  assert.throws(() => vl.fitDimensions(0, 180, 9, 16, null), /input video dimensions/);
  assert.throws(() => vl.fitDimensions(640, 360, 1, 100, null), /too large/);
  assert.deepStrictEqual(vl.fitDimensions(640, 360, 1, 100, 80), [80, 8000]);
});

test("path safety: safe relative outputs, directory creation, temp and concat helpers", () => {
  const outDir = path.join(TMP_ROOT, "path-safe-out");
  const root = () => fs.realpathSync(outDir);
  const first = vl.resolveOutputPath(outDir, "clip.mp4", vl.VIDEO_EXTENSIONS);
  assert.strictEqual(first, path.join(root(), "clip.mp4"));
  const nested = vl.resolveOutputPath(outDir, "clips/day/clip.MP4", vl.VIDEO_EXTENSIONS);
  assert.strictEqual(nested, path.join(root(), "clips", "day", "clip.MP4"));
  assert.ok(fs.statSync(path.dirname(nested)).isDirectory());
  assert.ok(!fs.existsSync(nested));
  assert.ok(vl.resolveOutputPath(outDir, "sheet.jpeg", vl.IMAGE_EXTENSIONS).endsWith("sheet.jpeg"));
  assert.ok(vl.resolveOutputPath(outDir, "sound.m4a", vl.AUDIO_EXTENSIONS).endsWith("sound.m4a"));
  const fresh = path.join(TMP_ROOT, "path-fresh", "deeper");
  const resolved = vl.resolveOutputPath(fresh, "x.mp4", vl.VIDEO_EXTENSIONS);
  assert.ok(fs.existsSync(fresh));
  assert.strictEqual(resolved, path.join(fs.realpathSync(fresh), "x.mp4"));

  const tp = vl.tempOutputPath(path.join(root(), "clip.mp4"));
  assert.strictEqual(path.dirname(tp), root());
  const tpBase = path.basename(tp);
  assert.ok(tpBase.startsWith(".video-lite-tmp-"));
  assert.ok(tpBase.endsWith(".mp4"));
  assert.notStrictEqual(tpBase, "clip.mp4");

  assert.strictEqual(vl.concatFileEntry("/plain/clip.mp4"), "file '/plain/clip.mp4'");
  assert.strictEqual(vl.concatFileEntry("/a b/it's.mp4"), "file '/a b/it'\\''s.mp4'");
  assert.throws(() => vl.concatFileEntry("/bad\npath.mp4"), /newlines/);
  assert.throws(() => vl.concatFileEntry("/bad\rpath.mp4"), vl.VideoLiteError);
});

test("path safety: unsafe outputs are rejected with clear errors", () => {
  const outDir = path.join(TMP_ROOT, "path-bad-out");
  const badOutputs = [
    "", "   ", " clip.mp4", "clip.mp4 ", "/tmp/clip.mp4", "../clip.mp4",
    "a/../clip.mp4", "a/./clip.mp4", "a//clip.mp4", "./clip.mp4", "a\\clip.mp4",
    "C:clip.mp4", "C:/clip.mp4", "~clip.mp4", "~/clip.mp4", "clip.mov", "clip.avi",
    ".mp4", "clip", null, undefined, 123, "clip.mp4\0.mp4", "sub/",
  ];
  for (const output of badOutputs) {
    assert.throws(
      () => vl.resolveOutputPath(outDir, output, vl.VIDEO_EXTENSIONS),
      vl.VideoLiteError,
      `expected rejection for ${JSON.stringify(output)}`
    );
  }
  assert.throws(() => vl.resolveOutputPath(outDir, "clip.mov", vl.VIDEO_EXTENSIONS), /extension/);
  assert.throws(() => vl.resolveOutputPath(outDir, "clip.mp4", vl.IMAGE_EXTENSIONS), /extension/);
  assert.throws(() => vl.resolveOutputPath(outDir, " clip.mp4", vl.VIDEO_EXTENSIONS), /whitespace/);
  assert.throws(() => vl.resolveOutputPath(outDir, "/tmp/clip.mp4", vl.VIDEO_EXTENSIONS), /relative path/);
  assert.throws(() => vl.resolveOutputPath(outDir, "a\\clip.mp4", vl.VIDEO_EXTENSIONS), /forward slashes/);
  assert.throws(() => vl.resolveOutputPath(outDir, "../clip.mp4", vl.VIDEO_EXTENSIONS), /path segments/);
});

test("path safety: existing files, symlinks, same-as-input and escaping parents", () => {
  const outDir = path.join(TMP_ROOT, "path-existing-out");
  fs.mkdirSync(outDir, { recursive: true });
  const root = fs.realpathSync(outDir);
  const existing = path.join(root, "exists.mp4");
  fs.writeFileSync(existing, "old");
  assert.throws(() => vl.resolveOutputPath(outDir, "exists.mp4", vl.VIDEO_EXTENSIONS), /already exists/);

  const broken = path.join(root, "broken.mp4");
  fs.symlinkSync(path.join(TMP_ROOT, "no-such-target.mp4"), broken);
  assert.throws(() => vl.resolveOutputPath(outDir, "broken.mp4", vl.VIDEO_EXTENSIONS), /already exists/);

  assert.throws(
    () => vl.resolveOutputPath(outDir, "exists.mp4", vl.VIDEO_EXTENSIONS, [existing]),
    /same file as an input/
  );

  const outside = path.join(TMP_ROOT, "path-outside-dir");
  fs.mkdirSync(outside, { recursive: true });
  fs.symlinkSync(outside, path.join(root, "escape"));
  assert.throws(
    () => vl.resolveOutputPath(outDir, "escape/clip.mp4", vl.VIDEO_EXTENSIONS),
    /escapes out-dir/
  );
  assert.deepStrictEqual(fs.readdirSync(outside), [], "must not create files outside out-dir");

  const blocker = path.join(root, "blocker");
  fs.writeFileSync(blocker, "file");
  assert.throws(
    () => vl.resolveOutputPath(outDir, "blocker/clip.mp4", vl.VIDEO_EXTENSIONS),
    /could not create output directory/
  );
});

test("probe parsing (fake runner): content-based fields, rotation, fps, attached_pic, fallbacks", () => {
  const input = dummyFile("probe-unit/notes.txt", "definitely not an mp4");
  const app = new vl.VideoLite({ outDir: path.join(TMP_ROOT, "probe-unit-out") });
  let captured = null;
  let next = null;
  app._runCommand = (cmd, label, timeout) => {
    captured = { cmd: Array.from(cmd), label, timeout };
    return next;
  };

  const payload = ffprobePayload({
    video: {
      side_data_list: [{ rotation: -90 }],
      duration: "12.345",
    },
  });
  next = { status: 0, signal: null, stdout: JSON.stringify(payload), stderr: "" };
  const info = app.probe(input);
  assert.strictEqual(info.path, path.resolve(input));
  assert.strictEqual(info.format, "mov,mp4,m4a,3gp,3g2,mj2");
  assert.strictEqual(info.size_bytes, fs.statSync(input).size);
  assert.strictEqual(info.duration, 12.346);
  assert.strictEqual(info.bitrate, 1234567);
  assert.strictEqual(info.has_video, true);
  assert.strictEqual(info.video_codec, "h264");
  assert.strictEqual(info.width, 1920);
  assert.strictEqual(info.height, 1080);
  assert.strictEqual(info.fps, 29.97);
  assert.strictEqual(info.pixel_format, "yuv420p");
  assert.strictEqual(info.rotation, 270);
  assert.strictEqual(info.has_audio, true);
  assert.strictEqual(info.audio_codec, "aac");
  assert.strictEqual(info.audio_channels, 2);
  assert.strictEqual(info.audio_sample_rate, 48000);
  for (const fragment of ["1920x1080", "h264", "29.97 fps", "rotation 270°", "12.346s", "audio aac 2ch 48000Hz"]) {
    assert.ok(info.summary.includes(fragment), `summary missing ${fragment}: ${info.summary}`);
  }
  assert.strictEqual(captured.label, "ffprobe");
  assert.ok(captured.cmd.includes("-print_format"));
  assert.ok(captured.cmd.includes("-show_format"));
  assert.ok(captured.cmd.includes("-show_streams"));
  assert.strictEqual(captured.cmd[captured.cmd.length - 1], path.resolve(input));

  // audio-only with a different extension
  const audioOnly = dummyFile("probe-unit/audio.bin", "audio-only");
  next = {
    status: 0, signal: null, stderr: "",
    stdout: JSON.stringify({
      format: { format_name: "mov,mp4,m4a,3gp,3g2,mj2", duration: "3.5", bit_rate: "128000" },
      streams: [{ codec_type: "audio", codec_name: "aac", channels: 1, sample_rate: "16000" }],
    }),
  };
  const audioInfo = app.probe(audioOnly);
  assert.strictEqual(audioInfo.has_video, false);
  assert.strictEqual(audioInfo.video_codec, null);
  assert.strictEqual(audioInfo.width, null);
  assert.strictEqual(audioInfo.fps, null);
  assert.strictEqual(audioInfo.rotation, 0);
  assert.strictEqual(audioInfo.has_audio, true);
  assert.strictEqual(audioInfo.audio_channels, 1);
  assert.strictEqual(audioInfo.audio_sample_rate, 16000);
  assert.ok(audioInfo.summary.includes("audio aac 1ch 16000Hz"));
  assert.ok(!audioInfo.summary.includes("no audio"));

  // image output: no audio, duration from format, fps from avg_frame_rate
  next = {
    status: 0, signal: null, stderr: "",
    stdout: JSON.stringify({
      format: { format_name: "image2", duration: "0.040000" },
      streams: [{ codec_type: "video", codec_name: "mjpeg", width: 960, height: 540, avg_frame_rate: "25/1", pix_fmt: "yuvj420p" }],
    }),
  };
  const imageInfo = app.probe(input);
  assert.strictEqual(imageInfo.has_video, true);
  assert.strictEqual(imageInfo.video_codec, "mjpeg");
  assert.strictEqual(imageInfo.width, 960);
  assert.strictEqual(imageInfo.height, 540);
  assert.strictEqual(imageInfo.fps, 25);
  assert.strictEqual(imageInfo.has_audio, false);
  assert.strictEqual(imageInfo.duration, 0.04);
  assert.strictEqual(imageInfo.bitrate, 0);
  assert.ok(imageInfo.summary.includes("mjpeg"));
  assert.ok(imageInfo.summary.includes("no audio"));

  // attached_pic skipped; r_frame_rate and tags.rotate fallbacks; stream duration fallback
  next = {
    status: 0, signal: null, stderr: "",
    stdout: JSON.stringify({
      format: { format_name: "mov,mp4,m4a,3gp,3g2,mj2", bit_rate: "1234567" },
      streams: [
        { codec_type: "video", codec_name: "mjpeg", width: 200, height: 200, disposition: { attached_pic: 1 } },
        { codec_type: "audio", codec_name: "aac", channels: 2, sample_rate: "48000" },
        { codec_type: "video", codec_name: "h264", width: 640, height: 360, avg_frame_rate: "0/0", r_frame_rate: "25/1", tags: { rotate: "90" }, duration: "4.5" },
      ],
    }),
  };
  const attachedInfo = app.probe(input);
  assert.strictEqual(attachedInfo.video_codec, "h264");
  assert.strictEqual(attachedInfo.width, 640);
  assert.strictEqual(attachedInfo.height, 360);
  assert.strictEqual(attachedInfo.fps, 25);
  assert.strictEqual(attachedInfo.rotation, 90);
  assert.strictEqual(attachedInfo.duration, 4.5);
  assert.strictEqual(attachedInfo.bitrate, 1234567);
});

test("probe errors: exit codes, invalid JSON, stderr tail <= 600 (fake runner)", () => {
  const input = dummyFile("probe-err/input.mp4", "x");
  const app = new vl.VideoLite({ outDir: path.join(TMP_ROOT, "probe-err-out") });
  let next = null;
  app._runCommand = () => next;

  next = { status: 1, signal: null, stdout: "", stderr: "HEAD" + "E".repeat(800) + "TAILMARK" };
  assert.throws(
    () => app.probe(input),
    (err) => {
      assert.ok(err instanceof vl.VideoLiteError);
      assert.ok(err.message.startsWith("ffprobe failed (exit 1):"));
      assert.ok(err.message.endsWith("TAILMARK"));
      assert.ok(!err.message.includes("HEAD"));
      assert.ok((err.message.match(/E/g) || []).length <= 600);
      return true;
    }
  );
  next = { status: 0, signal: null, stdout: "{not-json", stderr: "" };
  assert.throws(() => app.probe(input), /invalid JSON/);
  next = { status: 2, signal: null, stdout: "", stderr: "" };
  assert.throws(() => app.probe(input), /no stderr output/);

  const real = new vl.VideoLite({ outDir: path.join(TMP_ROOT, "probe-err-out2") });
  assert.throws(() => real.probe(""), /non-empty path/);
  assert.throws(() => real.probe(null), /non-empty path/);
  assert.throws(() => real.probe(path.join(TMP_ROOT, "probe-err", "missing.mp4")), /not found/);
  assert.throws(() => real.probe(path.dirname(input)), /not a regular file/);
});

test("validation: bad parameters are rejected before media work", () => {
  const app = new vl.VideoLite({ outDir: path.join(TMP_ROOT, "validation-out") });
  let spawned = 0;
  app._runCommand = () => {
    spawned += 1;
    throw new Error("should not run ffmpeg for invalid parameters");
  };
  app._encoders = () => {
    spawned += 1;
    throw new Error("should not detect encoders for invalid parameters");
  };
  const input = dummyFile("validation/input.mp4", "x");

  const badTrims = [
    { start: -1, duration: 1, mode: "precise" },
    { start: 0, duration: 0, mode: "precise" },
    { start: 0, duration: -1, mode: "precise" },
    { start: "abc", duration: 1, mode: "precise" },
    { start: 0, duration: 1, mode: "copy" },
    { start: true, duration: 1, mode: "precise" },
    { start: NaN, duration: 1, mode: "precise" },
  ];
  for (const args of badTrims) {
    assert.throws(() => app.trim(input, args.start, args.duration, "x.mp4", args.mode), vl.VideoLiteError, JSON.stringify(args));
  }
  const badExports = [
    ["4MB", "128k", null], ["4M", "128kbps", null], ["0M", "128k", null],
    ["4M", "128k", 15], ["4M", "128k", 5000], ["4M", "128k", "tall"],
  ];
  for (const [vbr, abr, maxH] of badExports) {
    assert.throws(() => app.export(input, "x.mp4", vbr, abr, maxH), vl.VideoLiteError, `${vbr}/${abr}/${maxH}`);
  }
  const badFrames = [
    { every: 0 }, { every: -1 }, { every: 0.001 }, { every: 100000 }, { every: "abc" },
    { every: 1, cols: 0 }, { every: 1, cols: 7 }, { every: 1, rows: 0 }, { every: 1, rows: 7 },
    { every: 1, width: 15 }, { every: 1, width: 4000 }, { every: 1, start: -1 }, { every: 1, duration: 0 },
  ];
  for (const args of badFrames) {
    assert.throws(
      () => app.frames(input, "x.jpg", args.every, args.cols === undefined ? 3 : args.cols, args.rows === undefined ? 3 : args.rows, args.width === undefined ? 320 : args.width, args.start === undefined ? null : args.start, args.duration === undefined ? null : args.duration),
      vl.VideoLiteError,
      JSON.stringify(args)
    );
  }
  const badFits = [
    ["bad", "crop", null], ["9:16", "stretch", null], ["9:16", "crop", 8], ["9:16", "crop", 9000],
  ];
  for (const [aspect, mode, maxWidth] of badFits) {
    assert.throws(() => app.fit(input, aspect, "x.mp4", mode, maxWidth), vl.VideoLiteError, `${aspect}/${mode}/${maxWidth}`);
  }
  assert.throws(() => app.audio(input, "x.m4a", "copy"), vl.VideoLiteError);
  assert.throws(() => app.audio(input, "x.m4a", null), /action is required/);
  assert.strictEqual(spawned, 0, "no ffmpeg/encoder work should happen for invalid parameters");
});

test("config, limits and stream requirements (fake probe)", () => {
  const outDir = path.join(TMP_ROOT, "limits-out");
  for (const options of [{ timeout: 0 }, { timeout: 1000 }, { maxBytes: 10 }, { maxDuration: 0 }]) {
    assert.throws(() => new vl.VideoLite(Object.assign({ outDir }, options)), vl.VideoLiteError, JSON.stringify(options));
  }
  const saved = {};
  for (const key of ENV_KEYS) saved[key] = process.env[key];
  try {
    process.env.AGENT_VIDEO_TIMEOUT = "abc";
    assert.throws(() => new vl.VideoLite({ outDir }), /AGENT_VIDEO_TIMEOUT must be a number/);
    process.env.AGENT_VIDEO_TIMEOUT = "0";
    assert.throws(() => new vl.VideoLite({ outDir }), /AGENT_VIDEO_TIMEOUT must be between/);
    delete process.env.AGENT_VIDEO_TIMEOUT;
    process.env.AGENT_VIDEO_MAX_DURATION = "-5";
    assert.throws(() => new vl.VideoLite({ outDir }), /AGENT_VIDEO_MAX_DURATION must be between/);
    delete process.env.AGENT_VIDEO_MAX_DURATION;
    process.env.AGENT_VIDEO_MAX_BYTES = "abc";
    assert.throws(() => new vl.VideoLite({ outDir }), /AGENT_VIDEO_MAX_BYTES must be an integer/);
    delete process.env.AGENT_VIDEO_MAX_BYTES;
    process.env.AGENT_VIDEO_MAX_BYTES = "10";
    assert.throws(() => new vl.VideoLite({ outDir }), /AGENT_VIDEO_MAX_BYTES must be between/);
    delete process.env.AGENT_VIDEO_MAX_BYTES;
  } finally {
    for (const key of ENV_KEYS) {
      if (saved[key] === undefined) delete process.env[key];
      else process.env[key] = saved[key];
    }
  }

  const app = new vl.VideoLite({ outDir, maxBytes: 1024, maxDuration: 1.0 });
  app._probeFile = (target) => baseInfo({ path: target });
  const big = dummyFile("limits/big.mp4", Buffer.alloc(2048));
  const small = dummyFile("limits/small.mp4", "small");
  assert.throws(() => app._loadInput(big, "input"), /too large/);
  assert.throws(() => app._loadInput(small, "input"), /too long/);

  const probeApp = new vl.VideoLite({ outDir, maxBytes: 1024, maxDuration: 1.0 });
  probeApp._runCommand = () => ({
    status: 0, signal: null, stderr: "",
    stdout: JSON.stringify(ffprobePayload({ format: { duration: "9999" }, streams: [] })),
  });
  assert.strictEqual(probeApp.probe(big).duration, 9999);

  const silent = dummyFile("limits/silent.mp4", "silent");
  const audioOnly = dummyFile("limits/audioonly.m4a", "audio");
  const dummy = dummyFile("limits/audio.mp4", "dummy");
  const streamApp = new vl.VideoLite({ outDir: path.join(TMP_ROOT, "limits-stream-out") });
  streamApp._probeFile = (target) => {
    if (target.endsWith("silent.mp4")) {
      return baseInfo({ path: target, has_audio: false, audio_codec: null, audio_channels: null, audio_sample_rate: null });
    }
    if (target.endsWith("audioonly.m4a")) {
      return baseInfo({ path: target, has_video: false, video_codec: null, width: null, height: null, fps: null, pixel_format: null });
    }
    return baseInfo({ path: target });
  };
  streamApp._runCommand = () => { throw new Error("should not run ffmpeg"); };
  assert.throws(() => streamApp._loadInput(silent, "input", { needAudio: true }), /no audio stream/);
  assert.throws(() => streamApp._loadInput(audioOnly, "input", { needVideo: true }), /no video stream/);
  assert.throws(() => streamApp.audio(silent, "out.m4a", "extract"), /no audio stream to extract/);
  assert.throws(() => streamApp.audio(audioOnly, "out.mp4", "mute"), /no video stream for replace\/mute/);
  assert.throws(() => streamApp.audio(audioOnly, "out.mp4", "replace"), /no video stream for replace\/mute/);
  assert.throws(() => streamApp.audio(silent, "out.mp4", "replace"), /audio_path is required/);
  assert.throws(() => streamApp.audio(dummy, "out.mp4", "replace", path.join(TMP_ROOT, "limits", "missing.m4a")), /not found/);
});

test("encoder detection: preference order, caching and clear failures (stubbed spawnSync)", () => {
  const outDir = path.join(TMP_ROOT, "encoder-out");
  const originalSpawnSync = cp.spawnSync;
  const listing = (names, status = 0) => ({
    status,
    signal: null,
    stdout: status === 0
      ? ["Encoders:", ...names.map((name) => ` V....D ${name.padEnd(20)} fake encoder`)].join("\n")
      : "",
    stderr: status === 0 ? "" : "boom listing encoders",
  });
  try {
    for (const [names, expected] of [
      [["mpeg4", "aac"], "mpeg4"],
      [["libx264", "mpeg4", "aac"], "libx264"],
      [["h264_videotoolbox", "libx264", "mpeg4", "aac"], "h264_videotoolbox"],
    ]) {
      cp.spawnSync = () => listing(names);
      const app = new vl.VideoLite({ outDir });
      const encoders = app._encoders();
      assert.strictEqual(encoders.video, expected);
      assert.strictEqual(encoders.audio, "aac");
    }

    let calls = 0;
    cp.spawnSync = () => {
      calls += 1;
      return listing(["mpeg4", "aac"]);
    };
    const cachedApp = new vl.VideoLite({ outDir });
    cachedApp._encoders();
    cachedApp._encoders();
    assert.strictEqual(calls, 1, "_encoders result should be cached");

    for (const [names, pattern] of [
      [["mpeg4"], /no usable audio encoder/],
      [["aac"], /no usable video encoder/],
      [["libx264"], /no usable audio encoder/],
    ]) {
      cp.spawnSync = () => listing(names);
      const app = new vl.VideoLite({ outDir });
      assert.throws(() => app._encoders(), pattern);
    }
    cp.spawnSync = () => listing([], 1);
    assert.throws(() => new vl.VideoLite({ outDir })._encoders(), /could not list ffmpeg encoders/);
  } finally {
    cp.spawnSync = originalSpawnSync;
  }
});

// ===========================================================================
// Command construction / cleanup unit tests (fake runner)
// ===========================================================================

test("commands: trim (fast/precise/default), fit (crop/pad/even/silent)", () => {
  const h = new Harness(makeOutDir("cmd-trim"));
  const input = dummyFile("cmd-trim-in/input.mp4", "fake input");

  const fast = h.app.trim(input, 0.5, 1.0, "fast.mp4", "fast");
  let cmd = h.lastFfmpeg();
  assert.strictEqual(cmd[0], "ffmpeg");
  assert.ok(cmd.includes("-hide_banner"));
  assert.ok(cmd.includes("error"));
  assert.strictEqual(argAfter(cmd, "-ss"), "0.5");
  assert.strictEqual(argAfter(cmd, "-i"), path.resolve(input));
  assert.strictEqual(argAfter(cmd, "-t"), "1");
  assert.strictEqual(argAfter(cmd, "-c"), "copy");
  assert.ok(cmd.includes("-avoid_negative_ts"));
  assert.strictEqual(argAfter(cmd, "-movflags"), "+faststart");
  assert.strictEqual(fast.mode, "fast");
  assert.strictEqual(fast.start, 0.5);
  assert.strictEqual(fast.duration, 1);
  assert.ok(fast.note.includes("keyframe"));
  assert.strictEqual(fast.ok, true);
  assert.strictEqual(fast.output_probe.path, fast.output);
  assert.ok(fs.existsSync(fast.output));

  const precise = h.app.trim(input, 0.25, 0.75, "precise.mp4", "precise");
  cmd = h.lastFfmpeg();
  assert.strictEqual(argAfter(cmd, "-c:v"), "h264_videotoolbox");
  assert.strictEqual(argAfter(cmd, "-b:v"), "4M");
  assert.strictEqual(argAfter(cmd, "-pix_fmt"), "yuv420p");
  assert.strictEqual(argAfter(cmd, "-c:a"), "aac");
  assert.strictEqual(argAfter(cmd, "-b:a"), "128k");
  assert.ok(cmd.includes("-movflags"));
  assert.strictEqual(precise.mode, "precise");
  assert.strictEqual(precise.video_encoder, "h264_videotoolbox");

  const whole = h.app.trim(input, 0, 2.0, "whole.mp4");
  assert.strictEqual(whole.mode, "precise");
  assert.throws(() => h.app.trim(input, 1.5, 1.0, "too-long.mp4"), /exceeds input duration/);
  assert.throws(() => h.app.trim(input, 2.0, 0.5, "out-of-range.mp4"), /must be within the input duration/);
  assert.ok(!fs.existsSync(path.join(h.app.outDir, "too-long.mp4")));

  const crop = h.app.fit(input, "9:16", "portrait.mp4", "crop");
  cmd = h.lastFfmpeg();
  assert.strictEqual(
    argAfter(cmd, "-vf"),
    "scale=180:320:force_original_aspect_ratio=increase,crop=180:320"
  );
  assert.strictEqual(crop.width, 180);
  assert.strictEqual(crop.height, 320);
  assert.strictEqual(crop.aspect, "9:16");
  assert.strictEqual(crop.mode, "crop");
  assert.ok(crop.crop_or_pad.includes("no face tracking"));
  assert.strictEqual(argAfter(cmd, "-c:v"), "h264_videotoolbox");
  assert.strictEqual(argAfter(cmd, "-c:a"), "aac");

  const pad = h.app.fit(input, "18:32", "portrait_pad.mp4", "pad", 101);
  cmd = h.lastFfmpeg();
  assert.strictEqual(
    argAfter(cmd, "-vf"),
    "scale=100:178:force_original_aspect_ratio=decrease,pad=100:178:(ow-iw)/2:(oh-ih)/2:black"
  );
  assert.strictEqual(pad.aspect, "9:16");
  assert.strictEqual(pad.max_width, 100);
  assert.strictEqual(pad.width, 100);
  assert.strictEqual(pad.height, 178);
  assert.ok(pad.crop_or_pad.includes("black bars"));

  const silent = dummyFile("cmd-trim-in/silent.mp4", "silent");
  const hs = new Harness(makeOutDir("cmd-fit-silent"), {
    probeOverrides: { "silent.mp4": { has_audio: false, audio_codec: null, audio_channels: null, audio_sample_rate: null } },
  });
  const square = hs.app.fit(silent, "1:1", "square.mp4", "pad");
  cmd = hs.lastFfmpeg();
  assert.ok(cmd.includes("-an"));
  assert.ok(!cmd.includes("-c:a"));
  assert.ok(argAfter(cmd, "-vf").includes("pad=180:180:"));
  assert.strictEqual(square.width, 180);
  assert.strictEqual(square.height, 180);

  const files = h.outFiles();
  assert.ok(!files.some((name) => path.basename(name).startsWith(".video-lite-tmp-")));
  for (const expected of ["fast.mp4", "precise.mp4", "whole.mp4", "portrait.mp4", "portrait_pad.mp4"]) {
    assert.ok(files.includes(expected), `missing ${expected} in ${files.join(",")}`);
  }
});

test("commands: frames (grid, window, cap, timestamps) and export", () => {
  const input = dummyFile("cmd-frames-in/input.mp4", "fake input");
  let h = new Harness(makeOutDir("cmd-frames"));

  const sheet = h.app.frames(input, "sheet.jpg", 0.5, 3, 3, 320);
  let cmd = h.lastFfmpeg();
  assert.strictEqual(argAfter(cmd, "-vf"), "fps=1/0.5,scale=320:-2,tile=3x3");
  assert.strictEqual(argAfter(cmd, "-ss"), "0");
  assert.strictEqual(argAfter(cmd, "-t"), "2");
  assert.strictEqual(argAfter(cmd, "-frames:v"), "1");
  assert.strictEqual(argAfter(cmd, "-update"), "1");
  assert.deepStrictEqual(sheet.timestamps, [0, 0.5, 1, 1.5]);
  assert.strictEqual(sheet.frames_expected, 4);
  assert.strictEqual(sheet.slots, 9);
  assert.strictEqual(sheet.duration, 2);
  assert.ok(sheet.output.endsWith("sheet.jpg"));
  assert.strictEqual(sheet.output_probe.video_codec, "mjpeg");

  h = new Harness(makeOutDir("cmd-frames-window"));
  const windowed = h.app.frames(input, "window.jpg", 0.5, 2, 2, 161, 0.5, 1.0);
  cmd = h.lastFfmpeg();
  assert.strictEqual(argAfter(cmd, "-ss"), "0.5");
  assert.strictEqual(argAfter(cmd, "-t"), "1");
  assert.ok(argAfter(cmd, "-vf").includes("fps=1/0.5,scale=160:-2,tile=2x2"));
  assert.deepStrictEqual(windowed.timestamps, [0.5, 1]);
  assert.strictEqual(windowed.frames_expected, 2);
  assert.strictEqual(windowed.width, 160);

  h = new Harness(makeOutDir("cmd-frames-long"), { baseInfo: { duration: 100 } });
  const long = h.app.frames(input, "long.jpg", 2, 2, 2);
  cmd = h.lastFfmpeg();
  assert.strictEqual(argAfter(cmd, "-t"), "8");
  assert.deepStrictEqual(long.timestamps, [0, 2, 4, 6]);
  assert.strictEqual(long.frames_expected, 4);
  assert.strictEqual(long.duration, 8);

  const before = h.calls.length;
  assert.throws(() => h.app.frames(input, "too-many.jpg", 2, 2, 2, 320, null, 9), /covers more than 4 frames/);
  assert.throws(() => h.app.frames(input, "too-many2.jpg", 2, 2, 2, 320, null, 9), /reduce duration/);
  assert.strictEqual(h.calls.length, before);
  assert.throws(() => h.app.frames(input, "beyond.jpg", 2, 2, 2, 320, 100.5, 1), /must be within the input duration/);

  const hShort = new Harness(makeOutDir("cmd-frames-short"));
  assert.throws(() => hShort.app.frames(input, "beyond2.jpg", 2, 2, 2, 320, 1, 1.2), /exceeds input duration/);
  const grid36 = hShort.app.frames(input, "grid36.jpg", 0.05, 6, 6, 64, 0, 1.8);
  assert.strictEqual(grid36.slots, 36);
  assert.ok(grid36.frames_expected <= 36);

  h = new Harness(makeOutDir("cmd-export"));
  const exported = h.app.export(input, "out.mp4", "3M", "96k", 121);
  cmd = h.lastFfmpeg();
  assert.strictEqual(argAfter(cmd, "-vf"), "scale=-2:120");
  assert.strictEqual(argAfter(cmd, "-c:v"), "h264_videotoolbox");
  assert.strictEqual(argAfter(cmd, "-b:v"), "3M");
  assert.strictEqual(argAfter(cmd, "-c:a"), "aac");
  assert.strictEqual(argAfter(cmd, "-b:a"), "96k");
  assert.strictEqual(argAfter(cmd, "-movflags"), "+faststart");
  assert.strictEqual(exported.video_encoder, "h264_videotoolbox");
  assert.strictEqual(exported.max_height, 120);
  assert.strictEqual(exported.video_bitrate, "3M");
  assert.strictEqual(exported.audio_bitrate, "96k");
  assert.ok(exported.note.includes("video_bitrate"));

  const hm = new Harness(makeOutDir("cmd-export-mpeg4"), { encoders: { video: "mpeg4", audio: "aac" } });
  const mpeg4 = hm.app.export(input, "mpeg4.mp4");
  cmd = hm.lastFfmpeg();
  assert.strictEqual(argAfter(cmd, "-c:v"), "mpeg4");
  assert.ok(!cmd.includes("-vf"));
  assert.strictEqual(mpeg4.max_height, null);
  assert.ok(mpeg4.note.includes("MPEG-4"));
  assert.ok(mpeg4.note.includes("bitrate"));

  const silent = dummyFile("cmd-frames-in/silent.mp4", "silent");
  const hs = new Harness(makeOutDir("cmd-export-silent"), {
    probeOverrides: { "silent.mp4": { has_audio: false, audio_codec: null, audio_channels: null, audio_sample_rate: null } },
  });
  const silentOut = hs.app.export(silent, "silent_out.mp4");
  cmd = hs.lastFfmpeg();
  assert.ok(cmd.includes("-an"));
  assert.ok(!cmd.includes("-c:a"));
  assert.strictEqual(silentOut.audio_encoder, null);
  assert.strictEqual(silentOut.audio_bitrate, null);
  assert.strictEqual(silentOut.input_has_audio, false);
});

test("commands: audio (extract/mute/replace) and concat (compatibility, list, errors)", () => {
  const input = dummyFile("cmd-audio-in/input.mp4", "fake input");
  const voice = dummyFile("cmd-audio-in/voice.m4a", "new audio");
  const h = new Harness(makeOutDir("cmd-audio"));

  const extract = h.app.audio(input, "sound.m4a", "extract");
  let cmd = h.lastFfmpeg();
  assert.ok(cmd.includes("-vn"));
  assert.strictEqual(argAfter(cmd, "-c:a"), "aac");
  assert.strictEqual(argAfter(cmd, "-b:a"), "192k");
  assert.strictEqual(argAfter(cmd, "-movflags"), "+faststart");
  assert.strictEqual(extract.action, "extract");
  assert.strictEqual(extract.output_probe.has_video, false);
  assert.strictEqual(extract.output_probe.has_audio, true);

  const mute = h.app.audio(input, "muted.mp4", "mute");
  cmd = h.lastFfmpeg();
  assert.strictEqual(argAfter(cmd, "-map"), "0:v:0");
  assert.ok(cmd.includes("-an"));
  assert.strictEqual(argAfter(cmd, "-c:v"), "copy");
  assert.strictEqual(mute.input_had_audio, true);

  const silent = dummyFile("cmd-audio-in/silent.mp4", "silent");
  const hs = new Harness(makeOutDir("cmd-audio-silent"), {
    probeOverrides: { "silent.mp4": { has_audio: false, audio_codec: null, audio_channels: null, audio_sample_rate: null } },
  });
  const mutedSilent = hs.app.audio(silent, "muted_silent.mp4", "mute");
  assert.strictEqual(mutedSilent.input_had_audio, false);
  assert.ok(hs.lastFfmpeg().includes("-an"));

  const replaced = h.app.audio(input, "replaced.mp4", "replace", voice);
  cmd = h.lastFfmpeg();
  assert.strictEqual(cmd.filter((part) => part === "-i").length, 2);
  assert.strictEqual(argAfter(cmd, "-i"), path.resolve(input));
  assert.strictEqual(cmd[cmd.indexOf("-i", cmd.indexOf("-i") + 1) + 1], path.resolve(voice));
  assert.strictEqual(argAfter(cmd, "-map"), "0:v:0");
  assert.strictEqual(cmd[cmd.indexOf("-map", cmd.indexOf("-map") + 1) + 1], "1:a:0");
  assert.strictEqual(argAfter(cmd, "-c:v"), "copy");
  assert.strictEqual(argAfter(cmd, "-c:a"), "aac");
  assert.strictEqual(argAfter(cmd, "-b:a"), "192k");
  assert.ok(cmd.includes("-shortest"));
  assert.strictEqual(replaced.action, "replace");
  assert.strictEqual(replaced.audio_input, path.resolve(voice));
  assert.strictEqual(replaced.audio_input_duration, 1);
  assert.ok(replaced.note.includes("stream-copied"));

  const h2 = new Harness(makeOutDir("cmd-audio-err"), {
    probeOverrides: {
      "noaudio.m4a": { has_audio: false, audio_codec: null, audio_channels: null, audio_sample_rate: null },
    },
  });
  const noAudio = dummyFile("cmd-audio-in/noaudio.m4a", "no audio");
  assert.throws(() => h2.app.audio(voice, "out.mp4", "replace", voice), /no video stream for replace\/mute/);
  assert.throws(() => h2.app.audio(input, "out.mp4", "replace"), /audio_path is required/);
  assert.throws(() => h2.app.audio(input, "out.mp4", "replace", noAudio), /audio_path has no audio stream/);
  assert.strictEqual(h2.calls.length, 0);

  // concat
  const other = dummyFile("cmd-concat-in/other.mp4", "other media");
  const hc = new Harness(makeOutDir("cmd-concat"));
  const joined = hc.app.concat([input, other], "joined.mp4");
  cmd = hc.lastFfmpeg();
  assert.strictEqual(argAfter(cmd, "-f"), "concat");
  assert.strictEqual(argAfter(cmd, "-safe"), "0");
  assert.strictEqual(argAfter(cmd, "-c"), "copy");
  assert.strictEqual(argAfter(cmd, "-movflags"), "+faststart");
  assert.strictEqual(hc.concatLists.length, 1);
  assert.strictEqual(
    hc.concatLists[0],
    `file '${path.resolve(input)}'\nfile '${path.resolve(other)}'\n`
  );
  assert.strictEqual(joined.input_count, 2);
  assert.deepStrictEqual(joined.inputs, [path.resolve(input), path.resolve(other)]);
  assert.deepStrictEqual(hc.outFiles(), ["joined.mp4"]);

  const incompat = dummyFile("cmd-concat-in/incompat.mp4", "incompat");
  const hi = new Harness(makeOutDir("cmd-concat-bad"), {
    probeOverrides: {
      "incompat.mp4": { height: 360, has_audio: false, audio_codec: null, audio_channels: null, audio_sample_rate: null },
    },
  });
  assert.throws(
    () => hi.app.concat([input, incompat], "bad.mp4"),
    (err) => {
      assert.ok(err instanceof vl.VideoLiteError);
      for (const fragment of ["not concat-compatible", "height", "has_audio", "export", "fit"]) {
        assert.ok(err.message.includes(fragment), `missing ${fragment}: ${err.message}`);
      }
      return true;
    }
  );
  assert.strictEqual(hi.calls.length, 0);
  assert.ok(!fs.existsSync(path.join(hi.app.outDir, "bad.mp4")));

  for (const badInputs of ["not-a-list", [input], [], null]) {
    assert.throws(() => hi.app.concat(badInputs, "x.mp4"), /at least 2 input paths/);
  }
  assert.throws(() => hc.app.concat([input, path.join(TMP_ROOT, "cmd-concat-in", "missing.mp4")], "missing.mp4"), /not found/);
  assert.deepStrictEqual(hc.outFiles(), ["joined.mp4"]);
});

test("failure cleanup, overwrite refusal, stderr tail and output safety (fake runner)", () => {
  const input = dummyFile("cmd-fail-in/input.mp4", "fake input");
  const h = new Harness(makeOutDir("cmd-fail"));
  h.runMode = "fail";
  h.runStderr = "BEFORE" + "E".repeat(900) + "FAILTAIL";
  assert.throws(
    () => h.app.trim(input, 0, 1.0, "fail.mp4", "precise"),
    (err) => {
      assert.ok(err.message.startsWith("ffmpeg failed (exit 1):"));
      assert.ok(err.message.endsWith("FAILTAIL"));
      assert.ok(!err.message.includes("BEFORE"));
      assert.ok((err.message.match(/E/g) || []).length <= 600);
      return true;
    }
  );
  assert.deepStrictEqual(h.outFiles(), []);
  assert.ok(!fs.existsSync(path.join(h.app.outDir, "fail.mp4")));

  h.runMode = "empty";
  assert.throws(() => h.app.trim(input, 0, 1.0, "empty.mp4", "precise"), /produced no output file/);
  assert.deepStrictEqual(h.outFiles(), []);

  const hVerify = new Harness(makeOutDir("cmd-verify-fail"));
  hVerify.probeErrorFor = (target) => target.endsWith("verify_fail.mp4");
  assert.throws(() => hVerify.app.export(input, "verify_fail.mp4"), /probe exploded after render/);
  assert.ok(!fs.existsSync(path.join(hVerify.app.outDir, "verify_fail.mp4")));
  assert.deepStrictEqual(hVerify.outFiles(), []);

  const hOk = new Harness(makeOutDir("cmd-ok"));
  const finalResult = hOk.app.export(input, "final.mp4");
  assert.strictEqual(finalResult.ok, true);
  assert.strictEqual(finalResult.tool, "export");
  assert.ok(path.isAbsolute(finalResult.output));
  assert.ok(fs.existsSync(finalResult.output));
  assert.strictEqual(finalResult.output_probe.path, finalResult.output);
  assert.strictEqual(finalResult.summary, finalResult.output_probe.summary);
  assert.strictEqual(hOk.probePaths[hOk.probePaths.length - 1], finalResult.output);
  assert.deepStrictEqual(hOk.outFiles(), ["final.mp4"]);
  assert.throws(() => hOk.app.export(input, "final.mp4"), /already exists/);
  assert.strictEqual(fs.readFileSync(finalResult.output, "utf8"), "FAKE-MEDIA");

  const hSafe = new Harness(makeOutDir("cmd-safe"));
  const outDir = hSafe.app.outDir;
  const existing = path.join(outDir, "exists.mp4");
  fs.mkdirSync(path.dirname(existing), { recursive: true });
  fs.writeFileSync(existing, "keep me");
  const before = hSafe.calls.length;
  for (const output of ["exists.mp4", "/tmp/absolute.mp4", "../escape.mp4", "sub/../../escape.mp4", "movie.mov", "sub\\movie.mp4"]) {
    assert.throws(() => hSafe.app.export(input, output), vl.VideoLiteError, output);
    assert.strictEqual(hSafe.calls.length, before, `ffmpeg should not run for ${output}`);
  }
  assert.strictEqual(fs.readFileSync(existing, "utf8"), "keep me");
  const inOut = path.join(outDir, "source.mp4");
  fs.writeFileSync(inOut, "source");
  assert.throws(() => hSafe.app.export(inOut, "source.mp4"), /same file as an input/);
  assert.strictEqual(hSafe.calls.length, before);
});

test("real child process: timeout kill, stderr tail truncation, missing binaries", () => {
  const timeoutScript = path.join(TMP_ROOT, "fake-timeout-ffmpeg.js");
  fs.writeFileSync(
    timeoutScript,
    [
      "#!/usr/bin/env node",
      'const args = process.argv.slice(2);',
      'if (args.includes("-encoders")) {',
      '  process.stdout.write(" V....D mpeg4\\n A....D aac\\n");',
      "  process.exit(0);",
      "}",
      "setTimeout(() => process.exit(0), 10000);",
      "",
    ].join("\n")
  );
  fs.chmodSync(timeoutScript, 0o755);
  const outDir = makeOutDir("real-timeout");
  const app = new vl.VideoLite({ outDir, ffmpeg: timeoutScript, timeout: 1 });
  const started = Date.now();
  assert.throws(
    () => app.export(media.base, "timeout.mp4"),
    (err) => {
      assert.ok(err instanceof vl.VideoLiteError);
      assert.ok(err.message.includes("ffmpeg timed out after 1s and was killed"), err.message);
      return true;
    }
  );
  const elapsed = Date.now() - started;
  assert.ok(elapsed >= 700 && elapsed <= 8000, `timeout kill elapsed ${elapsed}ms`);
  assert.deepStrictEqual(relativeFiles(outDir), []);

  const failScript = path.join(TMP_ROOT, "fake-fail-ffmpeg.js");
  fs.writeFileSync(
    failScript,
    [
      "#!/usr/bin/env node",
      'process.stderr.write("FAKE_FAIL_" + "E".repeat(800) + "TAILMARK\\n");',
      "process.exit(1);",
      "",
    ].join("\n")
  );
  fs.chmodSync(failScript, 0o755);
  const failDir = makeOutDir("real-fail");
  const failApp = new vl.VideoLite({ outDir: failDir, ffmpeg: failScript });
  assert.throws(
    () => failApp.trim(media.base, 0, 1.0, "fail-real.mp4", "fast"),
    (err) => {
      assert.ok(err.message.startsWith("ffmpeg failed (exit 1):"), err.message);
      assert.ok(err.message.endsWith("TAILMARK"), err.message);
      assert.ok(!err.message.includes("FAKE_FAIL_"), err.message);
      assert.ok((err.message.match(/E/g) || []).length <= 600);
      return true;
    }
  );
  assert.deepStrictEqual(relativeFiles(failDir), []);

  const missingDir = makeOutDir("missing-bin");
  const noFfmpeg = new vl.VideoLite({ outDir: missingDir, ffmpeg: path.join(TMP_ROOT, "no-such-ffmpeg") });
  assert.throws(() => noFfmpeg.trim(media.base, 0, 1, "x.mp4", "fast"), /ffmpeg not found/);
  assert.deepStrictEqual(relativeFiles(missingDir), []);
  const noFfprobe = new vl.VideoLite({ outDir: missingDir, ffprobe: path.join(TMP_ROOT, "no-such-ffprobe") });
  assert.throws(() => noFfprobe.probe(media.base), /ffprobe not found/);
});

test("MCP protocol unit tests: tool table, handshake, ping, errors, tools/call isError", () => {
  const names = vl.TOOLS.map((tool) => tool.name);
  assert.deepStrictEqual(names, ["probe", "trim", "concat", "fit", "frames", "export", "audio"]);
  const expectedRequired = {
    probe: ["input"],
    trim: ["input", "start", "duration", "output"],
    concat: ["inputs", "output"],
    fit: ["input", "aspect", "output"],
    frames: ["input", "output", "every"],
    export: ["input", "output"],
    audio: ["input", "output", "action"],
  };
  const byName = Object.fromEntries(vl.TOOLS.map((tool) => [tool.name, tool]));
  for (const [name, required] of Object.entries(expectedRequired)) {
    const tool = byName[name];
    assert.strictEqual(tool.inputSchema.type, "object");
    assert.ok(tool.title);
    assert.ok(tool.description);
    assert.deepStrictEqual(tool.inputSchema.required, required);
  }
  assert.deepStrictEqual(byName.trim.inputSchema.properties.mode.enum, ["fast", "precise"]);
  assert.deepStrictEqual(byName.fit.inputSchema.properties.mode.enum, ["crop", "pad"]);
  assert.deepStrictEqual(byName.audio.inputSchema.properties.action.enum, ["extract", "replace", "mute"]);
  assert.strictEqual(byName.concat.inputSchema.properties.inputs.minItems, 2);
  assert.strictEqual(byName.frames.inputSchema.properties.cols.default, 3);
  assert.ok(byName.export.inputSchema.properties.output.description.includes("out-dir"));

  const app = new vl.VideoLite({ outDir: makeOutDir("mcp-unit") });
  const server = new vl.McpServer(app);

  const init = server.handleMessage({
    jsonrpc: "2.0", id: 1, method: "initialize",
    params: { protocolVersion: "2025-03-26", capabilities: {}, clientInfo: { name: "unit", version: "1" } },
  });
  assert.strictEqual(init.result.protocolVersion, "2025-03-26");
  assert.deepStrictEqual(init.result.serverInfo, { name: "video-lite", version: "0.1.0" });
  assert.deepStrictEqual(init.result.capabilities, { tools: { listChanged: false } });
  for (const fragment of ["probe", "trim", "concat", "fit", "frames", "export", "audio", "out_dir"]) {
    assert.ok(init.result.instructions.includes(fragment), `instructions missing ${fragment}`);
  }
  const initDefault = server.handleMessage({ jsonrpc: "2.0", id: 2, method: "initialize" });
  assert.strictEqual(initDefault.result.protocolVersion, "2024-11-05");
  assert.strictEqual(server.handleMessage({ jsonrpc: "2.0", method: "notifications/initialized" }), null);
  assert.deepStrictEqual(server.handleMessage({ jsonrpc: "2.0", id: 3, method: "ping" }), {
    jsonrpc: "2.0", id: 3, result: {},
  });
  const listed = server.handleMessage({ jsonrpc: "2.0", id: 4, method: "tools/list" });
  assert.strictEqual(listed.result.tools.length, 7);

  const unknownMethod = server.handleMessage({ jsonrpc: "2.0", id: 5, method: "resources/list" });
  assert.strictEqual(unknownMethod.error.code, -32601);
  const badRequest = server.handleMessage([]);
  assert.strictEqual(badRequest.error.code, -32600);
  assert.strictEqual(badRequest.id, null);
  const noMethod = server.handleMessage({ jsonrpc: "2.0", id: 6 });
  assert.strictEqual(noMethod.error.code, -32600);

  const missingName = server.handleMessage({ jsonrpc: "2.0", id: 7, method: "tools/call", params: {} });
  assert.strictEqual(missingName.error.code, -32602);
  const badArguments = server.handleMessage({
    jsonrpc: "2.0", id: 8, method: "tools/call", params: { name: "probe", arguments: [] },
  });
  assert.strictEqual(badArguments.error.code, -32602);

  const unknownTool = server.handleMessage({
    jsonrpc: "2.0", id: 9, method: "tools/call", params: { name: "nope", arguments: {} },
  });
  assert.strictEqual(unknownTool.result.isError, true);
  assert.ok(unknownTool.result.content[0].text.startsWith("Error: unknown tool"));

  const missingArg = server.handleMessage({
    jsonrpc: "2.0", id: 10, method: "tools/call", params: { name: "probe", arguments: {} },
  });
  assert.strictEqual(missingArg.result.isError, true);
  assert.ok(missingArg.result.content[0].text.includes("missing required argument: input"));

  const missingFile = server.handleMessage({
    jsonrpc: "2.0", id: 11, method: "tools/call",
    params: { name: "probe", arguments: { input: path.join(TMP_ROOT, "mcp-unit", "missing.mp4") } },
  });
  assert.strictEqual(missingFile.result.isError, true);
  assert.ok(missingFile.result.content[0].text.includes("not found"));
  assert.strictEqual(server.handleMessage("ping").error.code, -32600);
});

// ===========================================================================
// Real ffmpeg tool tests (NOT skipped)
// ===========================================================================

test("real: probe fields and extension independence", () => {
  const app = new vl.VideoLite({ outDir: makeOutDir("real-probe") });
  const info = app.probe(media.base);
  assert.strictEqual(info.has_video, true);
  assert.strictEqual(info.width, 640);
  assert.strictEqual(info.height, 360);
  approx(info.fps, 29.8, 30.2, "fps");
  approx(info.duration, 1.8, 2.2, "duration");
  assert.strictEqual(info.has_audio, true);
  assert.strictEqual(info.audio_codec, "aac");
  assert.strictEqual(info.audio_channels, 2);
  assert.strictEqual(info.audio_sample_rate, 44100);
  assert.strictEqual(info.video_codec, expectedVideoCodec);
  assert.strictEqual(info.rotation, 0);
  assert.ok(info.bitrate > 0);
  assert.strictEqual(info.size_bytes, fs.statSync(media.base).size);
  assert.ok(info.summary.includes("640x360"));
  assert.ok(info.summary.includes("audio aac 2ch 44100Hz"));

  const renamed = path.join(TMP_ROOT, "renamed.bin");
  fs.copyFileSync(media.base, renamed);
  const renamedInfo = app.probe(renamed);
  assert.strictEqual(renamedInfo.width, 640);
  assert.strictEqual(renamedInfo.height, 360);
  assert.strictEqual(renamedInfo.video_codec, info.video_codec);
  assert.strictEqual(renamedInfo.has_audio, true);
  assert.strictEqual(renamedInfo.duration, info.duration);

  const audioOnly = app.probe(media.newAudio);
  assert.strictEqual(audioOnly.has_video, false);
  assert.strictEqual(audioOnly.has_audio, true);
  assert.strictEqual(audioOnly.audio_codec, "aac");
  approx(audioOnly.duration, 0.8, 1.2, "newaudio duration");

  const silent = app.probe(media.incompat);
  assert.strictEqual(silent.width, 320);
  assert.strictEqual(silent.height, 180);
  assert.strictEqual(silent.has_audio, false);
  assert.ok(silent.summary.includes("no audio"));
});

test("real: trim fast, precise, input untouched, no overwrite", () => {
  const app = new vl.VideoLite({ outDir: makeOutDir("real-trim") });
  const before = sha256(media.base);
  const fast = app.trim(media.base, 0.5, 1.0, "fast.mp4", "fast");
  assert.strictEqual(fast.mode, "fast");
  assert.ok(fast.output.startsWith(fs.realpathSync(app.outDir) + path.sep));
  assert.ok(fs.existsSync(fast.output));
  let info = app.probe(fast.output);
  assert.strictEqual(info.has_video, true);
  approx(info.duration, 0.2, 2.2, "fast trim duration");
  assert.ok(fast.note.includes("keyframe"));

  const precise = app.trim(media.base, 0.5, 1.0, "precise.mp4", "precise");
  assert.strictEqual(precise.mode, "precise");
  assert.strictEqual(precise.video_encoder, videoEncoder);
  info = app.probe(precise.output);
  approx(info.duration, 0.8, 1.2, "precise trim duration");
  assert.strictEqual(info.has_video, true);
  assert.strictEqual(info.has_audio, true);
  assert.strictEqual(info.width, 640);
  assert.strictEqual(sha256(media.base), before, "input file must not be modified");
  assert.deepStrictEqual(relativeFiles(app.outDir), ["fast.mp4", "precise.mp4"]);
  assert.throws(() => app.trim(media.base, 0.5, 1.0, "precise.mp4", "precise"), /already exists/);
  assert.throws(() => app.trim(media.base, 1.5, 1.0, "too-long.mp4"), /exceeds input duration/);
  assert.throws(() => app.trim(media.base, 2.0, 0.5, "out-of-range.mp4"), /must be within the input duration/);
});

test("real: fit 9:16 crop (max_width) and 1:1 pad, audio kept", () => {
  const app = new vl.VideoLite({ outDir: makeOutDir("real-fit") });
  const crop = app.fit(media.base, "9:16", "crop.mp4", "crop", 180);
  assert.strictEqual(crop.width, 180);
  assert.strictEqual(crop.height, 320);
  assert.strictEqual(crop.aspect, "9:16");
  assert.strictEqual(crop.mode, "crop");
  let info = app.probe(crop.output);
  assert.strictEqual(info.width, 180);
  assert.strictEqual(info.height, 320);
  assert.strictEqual(info.has_video, true);
  assert.strictEqual(info.has_audio, true);
  approx(info.duration, 1.8, 2.2, "fit crop duration");

  const cropFull = app.fit(media.base, "9:16", "crop_full.mp4", "crop");
  assert.strictEqual(cropFull.width, 360);
  assert.strictEqual(cropFull.height, 640);

  const pad = app.fit(media.base, "1:1", "pad.mp4", "pad");
  assert.strictEqual(pad.width, 360);
  assert.strictEqual(pad.height, 360);
  info = app.probe(pad.output);
  assert.strictEqual(info.width, 360);
  assert.strictEqual(info.height, 360);
  assert.strictEqual(info.has_audio, true);
  assert.strictEqual(pad.output_probe.width, 360);
  assert.deepStrictEqual(relativeFiles(app.outDir), ["crop.mp4", "crop_full.mp4", "pad.mp4"]);
});

test("real: frames contact sheet (default grid and windowed, timestamps, cap)", () => {
  const app = new vl.VideoLite({ outDir: makeOutDir("real-frames") });
  const sheet = app.frames(media.base, "sheet.jpg", 0.5, 3, 3, 320);
  assert.deepStrictEqual(sheet.timestamps, [0, 0.5, 1, 1.5]);
  assert.strictEqual(sheet.frames_expected, 4);
  assert.strictEqual(sheet.slots, 9);
  assert.strictEqual(sheet.duration, 2);
  let info = app.probe(sheet.output);
  assert.strictEqual(info.has_video, true);
  assert.strictEqual(info.video_codec, "mjpeg");
  assert.strictEqual(info.width, 960);
  assert.strictEqual(info.height, 540);
  assert.ok(info.size_bytes > 0);

  const sheet2 = app.frames(media.base, "window.jpg", 0.5, 2, 2, 160, 0.5, 1.0);
  assert.deepStrictEqual(sheet2.timestamps, [0.5, 1]);
  assert.strictEqual(sheet2.frames_expected, 2);
  info = app.probe(sheet2.output);
  assert.strictEqual(info.video_codec, "mjpeg");
  assert.strictEqual(info.width, 320);
  assert.strictEqual(info.height, 180);

  assert.throws(() => app.frames(media.base, "too-many.jpg", 0.25, 2, 2, 320, 0, 1.5), /covers more than 4 frames/);
  assert.throws(() => app.frames(media.base, "too-many2.jpg", 0.25, 2, 2, 320, 0, 1.5), /covers more than 4 frames/);
  assert.throws(() => app.frames(media.base, "too-many3.jpg", 0.25, 2, 2, 320, 0, 1.5), /reduce duration/);
  assert.throws(() => app.frames(media.base, "beyond.jpg", 0.5, 3, 3, 320, 1.5, 1.0), /exceeds input duration/);
  assert.deepStrictEqual(relativeFiles(app.outDir), ["sheet.jpg", "window.jpg"]);
});

test("real: export (max_height, bitrates, silent input)", () => {
  const app = new vl.VideoLite({ outDir: makeOutDir("real-export") });
  const exported = app.export(media.base, "export.mp4", "1M", "96k", 240);
  assert.strictEqual(exported.video_encoder, videoEncoder);
  assert.strictEqual(exported.audio_encoder, "aac");
  assert.strictEqual(exported.max_height, 240);
  assert.strictEqual(exported.video_bitrate, "1M");
  assert.strictEqual(exported.audio_bitrate, "96k");
  assert.strictEqual(exported.input_has_audio, true);
  let info = app.probe(exported.output);
  assert.strictEqual(info.height, 240);
  assert.strictEqual(info.width % 2, 0);
  assert.ok(info.width > 0);
  assert.strictEqual(info.has_audio, true);
  assert.strictEqual(info.video_codec, expectedVideoCodec);
  approx(info.duration, 1.8, 2.2, "export duration");

  const silent = app.export(media.incompat, "export_silent.mp4");
  assert.strictEqual(silent.input_has_audio, false);
  assert.strictEqual(silent.audio_encoder, null);
  assert.strictEqual(silent.audio_bitrate, null);
  info = app.probe(silent.output);
  assert.strictEqual(info.has_video, true);
  assert.strictEqual(info.has_audio, false);
  assert.strictEqual(info.width, 320);
  assert.strictEqual(silent.output_probe.width, 320);
  assert.deepStrictEqual(relativeFiles(app.outDir), ["export.mp4", "export_silent.mp4"]);
});

test("real: audio extract, mute, replace and their errors", () => {
  const app = new vl.VideoLite({ outDir: makeOutDir("real-audio") });
  const extracted = app.audio(media.base, "sound.m4a", "extract");
  assert.strictEqual(extracted.action, "extract");
  let info = app.probe(extracted.output);
  assert.strictEqual(info.has_audio, true);
  assert.strictEqual(info.has_video, false);
  assert.strictEqual(info.audio_codec, "aac");
  approx(info.duration, 1.8, 2.2, "extract duration");

  const muted = app.audio(media.base, "muted.mp4", "mute");
  assert.strictEqual(muted.action, "mute");
  assert.strictEqual(muted.input_had_audio, true);
  info = app.probe(muted.output);
  assert.strictEqual(info.has_video, true);
  assert.strictEqual(info.has_audio, false);
  approx(info.duration, 1.8, 2.2, "mute duration");

  const replaced = app.audio(media.base, "replaced.mp4", "replace", media.newAudio);
  assert.strictEqual(replaced.action, "replace");
  assert.strictEqual(replaced.audio_input, path.resolve(media.newAudio));
  assert.ok(replaced.note.includes("stream-copied"));
  info = app.probe(replaced.output);
  assert.strictEqual(info.has_video, true);
  assert.strictEqual(info.has_audio, true);
  approx(info.duration, 0.8, 1.2, "replace duration (-shortest)");

  const silentMute = app.audio(media.incompat, "silent_muted.mp4", "mute");
  assert.strictEqual(silentMute.input_had_audio, false);
  info = app.probe(silentMute.output);
  assert.strictEqual(info.has_video, true);
  assert.strictEqual(info.has_audio, false);

  assert.throws(() => app.audio(media.incompat, "noaudio.m4a", "extract"), /no audio stream to extract/);
  assert.throws(() => app.audio(media.base, "missing.mp4", "replace"), /audio_path is required/);
  assert.throws(() => app.audio(media.base, "badreplace.mp4", "replace", media.incompat), /audio_path has no audio stream/);
  assert.deepStrictEqual(relativeFiles(app.outDir).sort(), [
    "muted.mp4", "replaced.mp4", "silent_muted.mp4", "sound.m4a",
  ]);
});

test("real: concat compatible clips and incompatible error", () => {
  const app = new vl.VideoLite({ outDir: makeOutDir("real-concat") });
  const joined = app.concat([media.base, media.other], "joined.mp4");
  assert.strictEqual(joined.input_count, 2);
  assert.deepStrictEqual(joined.inputs, [path.resolve(media.base), path.resolve(media.other)]);
  const info = app.probe(joined.output);
  assert.strictEqual(info.has_video, true);
  assert.strictEqual(info.has_audio, true);
  approx(info.duration, 3.1, 4.4, "concat duration");
  assert.ok(fs.existsSync(joined.output));

  assert.throws(
    () => app.concat([media.base, media.incompat], "bad.mp4"),
    (err) => {
      assert.ok(err instanceof vl.VideoLiteError);
      assert.ok(err.message.includes("not concat-compatible"), err.message);
      for (const fragment of ["height", "has_audio", "export", "fit"]) {
        assert.ok(err.message.includes(fragment), `missing ${fragment}: ${err.message}`);
      }
      return true;
    }
  );
  assert.ok(!fs.existsSync(path.join(app.outDir, "bad.mp4")));
  assert.throws(() => app.concat([media.base, media.other], "joined.mp4"), /already exists/);
  assert.throws(() => app.concat([media.base], "one.mp4"), /at least 2 input paths/);
  assert.throws(() => app.concat([media.base, path.join(TMP_ROOT, "media", "missing.mp4")], "m.mp4"), /not found/);
  assert.deepStrictEqual(relativeFiles(app.outDir), ["joined.mp4"]);
});

test("real: output safety, nested output, probe reading, temp cleanup", () => {
  const outDir = makeOutDir("real-safety");
  const app = new vl.VideoLite({ outDir });
  const safe = app.export(media.base, "safe.mp4", "1M", "96k", 240);
  assert.ok(fs.existsSync(safe.output));
  assert.deepStrictEqual(relativeFiles(outDir), ["safe.mp4"]);
  assert.throws(() => app.export(media.base, "safe.mp4"), /already exists/);
  assert.throws(() => app.trim(media.base, 0, 0.5, "/tmp/absolute.mp4", "fast"), /relative path/);
  assert.throws(() => app.trim(media.base, 0, 0.5, "../escape.mp4", "fast"), /path segments/);
  assert.ok(!fs.existsSync(path.join(TMP_ROOT, "escape.mp4")));
  assert.throws(() => app.trim(media.base, 0, 0.5, "safe.mov", "fast"), /extension/);
  const nested = app.trim(media.base, 0, 0.5, "nested/dir/clip.mp4", "fast");
  assert.ok(fs.existsSync(nested.output));
  assert.strictEqual(app.probe(nested.output).has_video, true);
  const localInput = path.join(fs.realpathSync(outDir), "source.mp4");
  fs.copyFileSync(media.base, localInput);
  assert.throws(() => app.export(localInput, "source.mp4"), /same file as an input/);
  const files = relativeFiles(outDir);
  assert.ok(files.includes("safe.mp4"));
  assert.ok(files.includes("nested/dir/clip.mp4"));
  assert.ok(files.includes("source.mp4"));
  assert.ok(!files.some((name) => path.basename(name).startsWith(".video-lite-tmp-")));
});

// ===========================================================================
// Real CLI subprocess tests (node child processes, real ffmpeg)
// ===========================================================================

test("real CLI: probe and all seven tools end-to-end", () => {
  const cliOut = makeOutDir("cli-tools");
  const absOut = (name) => path.join(cliOut, name);

  // common options also work after the subcommand
  const probe = runNode(["probe", media.base, "--out-dir", cliOut]);
  const probeInfo = assertCliOk(probe, "cli probe");
  assert.strictEqual(probeInfo.width, 640);
  assert.strictEqual(probeInfo.height, 360);
  assert.strictEqual(probeInfo.duration, 2);
  assert.strictEqual(probeInfo.has_audio, true);

  const trim = runNode([
    "--out-dir", cliOut, "trim", media.base, "0.5", "1",
    "-o", "cli_trim.mp4", "--mode", "precise",
  ]);
  const trimInfo = assertCliOk(trim, "cli trim");
  assert.strictEqual(trimInfo.tool, "trim");
  assert.strictEqual(trimInfo.mode, "precise");
  assert.strictEqual(trimInfo.output, absOut("cli_trim.mp4"));
  approx(trimInfo.output_probe.duration, 0.8, 1.2, "cli trim duration");
  assert.ok(fs.existsSync(trimInfo.output));

  for (const [start, name] of [["0", "cli_p1.mp4"], ["1", "cli_p2.mp4"]]) {
    const part = runNode(["--out-dir", cliOut, "trim", media.base, start, "1", "--output", name, "--mode", "precise"]);
    const partInfo = assertCliOk(part, `cli trim part ${name}`);
    approx(partInfo.output_probe.duration, 0.8, 1.2, `cli part ${name} duration`);
  }
  const concat = runNode([
    "--out-dir", cliOut, "concat", absOut("cli_p1.mp4"), absOut("cli_p2.mp4"),
    "--output", "cli_joined.mp4",
  ]);
  const concatInfo = assertCliOk(concat, "cli concat");
  assert.strictEqual(concatInfo.tool, "concat");
  assert.strictEqual(concatInfo.input_count, 2);
  assert.strictEqual(concatInfo.output, absOut("cli_joined.mp4"));
  approx(concatInfo.output_probe.duration, 1.8, 2.3, "cli concat duration");

  const fit = runNode([
    "fit", media.base, "--aspect", "9:16", "--mode", "crop",
    "--max-width", "180", "--output", "cli_fit.mp4", "--out-dir", cliOut,
  ]);
  const fitInfo = assertCliOk(fit, "cli fit");
  assert.strictEqual(fitInfo.tool, "fit");
  assert.strictEqual(fitInfo.width, 180);
  assert.strictEqual(fitInfo.height, 320);
  assert.strictEqual(fitInfo.output_probe.width, 180);
  assert.strictEqual(fitInfo.output_probe.height, 320);
  assert.ok(fs.existsSync(fitInfo.output));

  const frames = runNode([
    "--out-dir", cliOut, "frames", media.base, "--output", "cli_sheet.jpg", "--every", "0.5",
  ]);
  const framesInfo = assertCliOk(frames, "cli frames");
  assert.deepStrictEqual(framesInfo.timestamps, [0, 0.5, 1, 1.5]);
  assert.strictEqual(framesInfo.frames_expected, 4);
  assert.strictEqual(framesInfo.output_probe.video_codec, "mjpeg");
  assert.strictEqual(framesInfo.output_probe.width, 960);
  assert.strictEqual(framesInfo.output_probe.height, 540);
  assert.ok(fs.existsSync(framesInfo.output));

  const exported = runNode([
    "--out-dir", cliOut, "export", media.base, "--output", "cli_export.mp4",
    "--video-bitrate", "1M", "--audio-bitrate", "96k", "--max-height", "240",
  ]);
  const exportInfo = assertCliOk(exported, "cli export");
  assert.strictEqual(exportInfo.tool, "export");
  assert.strictEqual(exportInfo.video_encoder, videoEncoder);
  assert.strictEqual(exportInfo.max_height, 240);
  assert.strictEqual(exportInfo.output_probe.height, 240);
  assert.strictEqual(exportInfo.output_probe.has_audio, true);
  assert.ok(fs.existsSync(exportInfo.output));

  const extract = runNode([
    "--out-dir", cliOut, "audio", media.base, "--output", "cli_sound.m4a", "--action", "extract",
  ]);
  const extractInfo = assertCliOk(extract, "cli audio extract");
  assert.strictEqual(extractInfo.action, "extract");
  assert.strictEqual(extractInfo.output_probe.has_audio, true);
  assert.strictEqual(extractInfo.output_probe.has_video, false);

  const mute = runNode([
    "--out-dir", cliOut, "audio", media.base, "--output", "cli_muted.mp4", "--action", "mute",
  ]);
  const muteInfo = assertCliOk(mute, "cli audio mute");
  assert.strictEqual(muteInfo.action, "mute");
  assert.strictEqual(muteInfo.output_probe.has_video, true);
  assert.strictEqual(muteInfo.output_probe.has_audio, false);

  const replace = runNode([
    "--out-dir", cliOut, "audio", media.base, "--output", "cli_replaced.mp4",
    "--action", "replace", "--audio-path", media.newAudio,
  ]);
  const replaceInfo = assertCliOk(replace, "cli audio replace");
  assert.strictEqual(replaceInfo.action, "replace");
  assert.strictEqual(replaceInfo.output_probe.has_video, true);
  assert.strictEqual(replaceInfo.output_probe.has_audio, true);
  approx(replaceInfo.output_probe.duration, 0.8, 1.2, "cli replace duration");

  const files = relativeFiles(cliOut);
  for (const name of [
    "cli_trim.mp4", "cli_p1.mp4", "cli_p2.mp4", "cli_joined.mp4", "cli_fit.mp4",
    "cli_sheet.jpg", "cli_export.mp4", "cli_sound.m4a", "cli_muted.mp4", "cli_replaced.mp4",
  ]) {
    assert.ok(files.includes(name), `missing CLI output ${name} in ${files.join(",")}`);
  }
  assert.ok(!files.some((name) => path.basename(name).startsWith(".video-lite-tmp-")));
});

test("real CLI: help/version, error exits, env limits and missing binaries", () => {
  const version = runNode(["--version"]);
  assert.strictEqual(version.status, 0);
  assert.strictEqual(version.stderr, "");
  assert.strictEqual(version.stdout.trim(), "video_lite.js 0.1.0");

  const help = runNode(["--help"]);
  assert.strictEqual(help.status, 0);
  for (const name of ["serve", "probe", "trim", "concat", "fit", "frames", "export", "audio"]) {
    assert.ok(help.stdout.includes(name), `help missing ${name}`);
  }
  for (const flag of ["--out-dir", "--ffmpeg", "--ffprobe", "--version"]) {
    assert.ok(help.stdout.includes(flag), `help missing ${flag}`);
  }
  const trimHelp = runNode(["trim", "--help"]);
  assert.strictEqual(trimHelp.status, 0);
  for (const flag of ["--mode", "--output", "--out-dir"]) {
    assert.ok(trimHelp.stdout.includes(flag), `trim help missing ${flag}`);
  }

  for (const args of [[], ["convert"], ["trim", media.base, "0", "1"], ["trim", media.base, "0", "1", "--output", "x.mp4", "--mode", "copy"]]) {
    assertCliError(runNode(args), `cli bad usage ${args.join(" ")}`);
  }
  assertCliError(runNode(["probe", path.join(TMP_ROOT, "missing.mp4")]), "cli missing input", /Error: .*not found/);

  const errOut = makeOutDir("cli-errors");
  const first = runNode(["--out-dir", errOut, "trim", media.base, "0", "1", "--output", "dup.mp4", "--mode", "fast"]);
  assertCliOk(first, "cli first trim");
  assertCliError(
    runNode(["--out-dir", errOut, "trim", media.base, "0", "1", "--output", "dup.mp4", "--mode", "fast"]),
    "cli overwrite", /already exists/
  );
  assertCliError(
    runNode(["--out-dir", errOut, "trim", media.base, "0", "1", "--output", "/tmp/evil-video-lite.mp4", "--mode", "fast"]),
    "cli absolute output", /relative path/
  );
  assertCliError(
    runNode(["--out-dir", errOut, "export", media.base, "--output", "bad.mp4", "--video-bitrate", "4MB"]),
    "cli bad bitrate", /video_bitrate/
  );

  const envOut = makeOutDir("cli-env-out");
  const envTrim = runNode(
    ["trim", media.base, "0", "1", "--output", "env.mp4", "--mode", "fast"],
    { env: cleanEnv({ AGENT_VIDEO_OUT: envOut }) }
  );
  const envInfo = assertCliOk(envTrim, "cli env out");
  assert.strictEqual(envInfo.output, path.join(fs.realpathSync(envOut), "env.mp4"));
  assert.ok(fs.existsSync(envInfo.output));

  const envMax = runNode(
    ["--out-dir", errOut, "trim", media.base, "0", "1", "--output", "too-big.mp4", "--mode", "fast"],
    { env: cleanEnv({ AGENT_VIDEO_MAX_BYTES: "1024" }) }
  );
  assertCliError(envMax, "cli env max bytes", /too large/);
  const envProbe = runNode(
    ["probe", media.base],
    { env: cleanEnv({ AGENT_VIDEO_MAX_BYTES: "1024" }) }
  );
  assertCliOk(envProbe, "cli probe exempt from size limit");

  const badEnv = runNode(
    ["--out-dir", errOut, "probe", media.base],
    { env: cleanEnv({ AGENT_VIDEO_TIMEOUT: "abc" }) }
  );
  assertCliError(badEnv, "cli bad env timeout", /AGENT_VIDEO_TIMEOUT/);
  const badEnv2 = runNode(
    ["--out-dir", errOut, "probe", media.base],
    { env: cleanEnv({ AGENT_VIDEO_MAX_BYTES: "abc" }) }
  );
  assertCliError(badEnv2, "cli bad env bytes", /AGENT_VIDEO_MAX_BYTES/);

  const missingFfmpegDir = makeOutDir("cli-missing-ffmpeg");
  assertCliError(
    runNode([
      "--out-dir", missingFfmpegDir, "--ffmpeg", path.join(TMP_ROOT, "no-such-ffmpeg-cli"),
      "trim", media.base, "0", "1", "--output", "x.mp4", "--mode", "fast",
    ]),
    "cli missing ffmpeg", /ffmpeg not found/
  );
  assert.deepStrictEqual(relativeFiles(missingFfmpegDir), []);
});

// ===========================================================================
// Real MCP stdio subprocess tests (real ffmpeg)
// ===========================================================================

test("real MCP: handshake, notifications, tools/list, ping, malformed JSON and protocol errors", async () => {
  const mcpOut = makeOutDir("mcp-protocol");
  const client = new McpClient(["--out-dir", mcpOut, "serve"]);
  let closed = false;
  try {
    const init = await client.request("initialize", {
      protocolVersion: "2025-03-26",
      capabilities: {},
      clientInfo: { name: "video-lite-tests", version: "1.0" },
    });
    assert.strictEqual(init.result.protocolVersion, "2025-03-26");
    assert.strictEqual(init.result.serverInfo.name, "video-lite");
    assert.strictEqual(init.result.serverInfo.version, "0.1.0");
    assert.deepStrictEqual(init.result.capabilities, { tools: { listChanged: false } });
    assert.ok(init.result.instructions.includes("probe"));

    await client.notify("notifications/initialized");
    const listed = await client.request("tools/list");
    assert.deepStrictEqual(
      listed.result.tools.map((tool) => tool.name),
      ["probe", "trim", "concat", "fit", "frames", "export", "audio"]
    );
    assert.deepStrictEqual((await client.request("ping")).result, {});

    // Malformed JSON receives a parse error with id null, then the server keeps working.
    client.writeLine("{oops");
    const parseError = JSON.parse(await client.readLine());
    assert.strictEqual(parseError.id, null);
    assert.strictEqual(parseError.error.code, -32700);
    assert.deepStrictEqual((await client.request("ping")).result, {});

    const unknownMethod = await client.request("resources/list");
    assert.strictEqual(unknownMethod.error.code, -32601);
    const emptyParams = await client.request("tools/call", {});
    assert.strictEqual(emptyParams.error.code, -32602);
    const badArgs = await client.request("tools/call", { name: "probe", arguments: [] });
    assert.strictEqual(badArgs.error.code, -32602);
    const badName = await client.request("tools/call", { name: "", arguments: {} });
    assert.strictEqual(badName.error.code, -32602);

    client.writeLine("[]");
    const invalidRequest = JSON.parse(await client.readLine());
    assert.strictEqual(invalidRequest.id, null);
    assert.strictEqual(invalidRequest.error.code, -32600);
    assert.deepStrictEqual((await client.request("ping")).result, {});

    const result = await client.close();
    closed = true;
    assert.strictEqual(result.code, 0, `MCP server exit code ${result.code}, stderr=${result.stderr}`);
    assert.strictEqual(result.signal, null);
    assert.strictEqual(result.stderr, "");
    assert.deepStrictEqual(result.leftover, []);
  } finally {
    if (!closed) await client.close();
  }
  assert.deepStrictEqual(relativeFiles(mcpOut), []);
});

test("real MCP: all seven tools end-to-end and tool errors are isError", async () => {
  const mcpOut = makeOutDir("mcp-tools");
  const absOut = (name) => path.join(fs.realpathSync(mcpOut), name);
  const client = new McpClient(["--out-dir", mcpOut, "serve"]);
  let closed = false;
  const toolJson = (result, label) => {
    assert.ok(!result.isError, `${label} unexpectedly failed: ${result && result.content && result.content[0] && result.content[0].text}`);
    return JSON.parse(result.content[0].text);
  };
  try {
    const init = await client.request("initialize", { protocolVersion: "2024-11-05" });
    assert.strictEqual(init.result.protocolVersion, "2024-11-05");
    await client.notify("notifications/initialized");

    const probe = toolJson(await client.callTool("probe", { input: media.base }), "mcp probe");
    assert.strictEqual(probe.width, 640);
    assert.strictEqual(probe.height, 360);
    assert.strictEqual(probe.video_codec, expectedVideoCodec);
    assert.strictEqual(probe.has_audio, true);

    const trim1 = toolJson(await client.callTool("trim", {
      input: media.base, start: 0, duration: 1, output: "mcp_p1.mp4", mode: "precise",
    }), "mcp trim 1");
    assert.strictEqual(trim1.tool, "trim");
    assert.strictEqual(trim1.mode, "precise");
    assert.strictEqual(trim1.output, absOut("mcp_p1.mp4"));
    approx(trim1.output_probe.duration, 0.8, 1.2, "mcp trim1 duration");
    const trim2 = toolJson(await client.callTool("trim", {
      input: media.base, start: 1, duration: 1, output: "mcp_p2.mp4", mode: "fast",
    }), "mcp trim 2");
    assert.strictEqual(trim2.mode, "fast");
    assert.ok(fs.existsSync(trim2.output));

    const concat = toolJson(await client.callTool("concat", {
      inputs: [absOut("mcp_p1.mp4"), absOut("mcp_p2.mp4")], output: "mcp_joined.mp4",
    }), "mcp concat");
    assert.strictEqual(concat.input_count, 2);
    assert.strictEqual(concat.output, absOut("mcp_joined.mp4"));
    assert.strictEqual(concat.output_probe.has_video, true);
    assert.strictEqual(concat.output_probe.has_audio, true);

    const fit = toolJson(await client.callTool("fit", {
      input: media.base, aspect: "9:16", mode: "crop", max_width: 180, output: "mcp_fit.mp4",
    }), "mcp fit");
    assert.strictEqual(fit.width, 180);
    assert.strictEqual(fit.height, 320);
    assert.strictEqual(fit.output_probe.width, 180);
    assert.strictEqual(fit.output_probe.height, 320);

    const frames = toolJson(await client.callTool("frames", {
      input: media.base, output: "mcp_sheet.jpg", every: 0.5,
    }), "mcp frames");
    assert.deepStrictEqual(frames.timestamps, [0, 0.5, 1, 1.5]);
    assert.strictEqual(frames.frames_expected, 4);
    assert.strictEqual(frames.output_probe.video_codec, "mjpeg");
    assert.strictEqual(frames.output_probe.width, 960);
    assert.strictEqual(frames.output_probe.height, 540);

    const exported = toolJson(await client.callTool("export", {
      input: media.base, output: "mcp_export.mp4", video_bitrate: "1M", audio_bitrate: "96k", max_height: 240,
    }), "mcp export");
    assert.strictEqual(exported.video_encoder, videoEncoder);
    assert.strictEqual(exported.max_height, 240);
    assert.strictEqual(exported.output_probe.height, 240);
    assert.strictEqual(exported.output_probe.has_audio, true);

    const extract = toolJson(await client.callTool("audio", {
      input: media.base, output: "mcp_sound.m4a", action: "extract",
    }), "mcp audio extract");
    assert.strictEqual(extract.action, "extract");
    assert.strictEqual(extract.output_probe.has_audio, true);
    assert.strictEqual(extract.output_probe.has_video, false);
    const mute = toolJson(await client.callTool("audio", {
      input: media.base, output: "mcp_muted.mp4", action: "mute",
    }), "mcp audio mute");
    assert.strictEqual(mute.action, "mute");
    assert.strictEqual(mute.output_probe.has_video, true);
    assert.strictEqual(mute.output_probe.has_audio, false);
    const replace = toolJson(await client.callTool("audio", {
      input: media.base, output: "mcp_replaced.mp4", action: "replace", audio_path: media.newAudio,
    }), "mcp audio replace");
    assert.strictEqual(replace.action, "replace");
    assert.strictEqual(replace.output_probe.has_video, true);
    assert.strictEqual(replace.output_probe.has_audio, true);
    approx(replace.output_probe.duration, 0.8, 1.2, "mcp replace duration");

    // Tool errors are JSON-RPC results with isError: true and an "Error: " text.
    const assertIsError = async (name, args, fragment, label) => {
      const result = await client.callTool(name, args);
      assert.strictEqual(result.isError, true, `${label}: expected isError`);
      assert.ok(result.content && result.content[0] && result.content[0].type === "text");
      assert.ok(result.content[0].text.startsWith("Error:"), `${label}: ${result.content[0].text}`);
      if (fragment) assert.ok(result.content[0].text.includes(fragment), `${label}: ${result.content[0].text}`);
    };
    await assertIsError("probe", { input: path.join(TMP_ROOT, "mcp-tools-missing.mp4") }, "not found", "missing input");
    await assertIsError("trim", {
      input: media.base, start: 0, duration: 1, output: "mcp_p1.mp4", mode: "precise",
    }, "already exists", "overwrite");
    await assertIsError("trim", {
      input: media.base, start: 0, duration: 1, output: "../escape.mp4", mode: "fast",
    }, "path segments", "path traversal");
    await assertIsError("nope", {}, "unknown tool", "unknown tool");
    await assertIsError("trim", { input: media.base, start: 0, duration: 1 }, "missing required argument: output", "missing arg");
    await assertIsError("audio", {
      input: media.base, output: "mcp_missing_audio.mp4", action: "replace",
    }, "audio_path is required", "replace without audio_path");
    await assertIsError("concat", {
      inputs: [media.base, media.incompat], output: "mcp_bad_concat.mp4",
    }, "not concat-compatible", "incompatible concat");

    assert.deepStrictEqual((await client.request("ping")).result, {});
    const result = await client.close();
    closed = true;
    assert.strictEqual(result.code, 0, `MCP server exit code ${result.code}, stderr=${result.stderr}`);
    assert.strictEqual(result.stderr, "");
    assert.deepStrictEqual(result.leftover, []);
  } finally {
    if (!closed) await client.close();
  }

  const files = relativeFiles(mcpOut);
  for (const name of [
    "mcp_p1.mp4", "mcp_p2.mp4", "mcp_joined.mp4", "mcp_fit.mp4", "mcp_sheet.jpg",
    "mcp_export.mp4", "mcp_sound.m4a", "mcp_muted.mp4", "mcp_replaced.mp4",
  ]) {
    assert.ok(files.includes(name), `missing MCP output ${name} in ${files.join(",")}`);
  }
  assert.ok(!files.includes("mcp_bad_concat.mp4"));
  assert.ok(!files.some((name) => path.basename(name).startsWith(".video-lite-tmp-")));
  assert.ok(!fs.existsSync(path.join(TMP_ROOT, "escape.mp4")));
});

// ---------------------------------------------------------------------------
// Runner
// ---------------------------------------------------------------------------

async function run() {
  const started = Date.now();
  let passed = 0;
  let failed = 0;
  const failures = [];
  TMP_ROOT = fs.mkdtempSync(path.join(os.tmpdir(), "video-lite-test-"));
  process.on("exit", () => {
    if (TMP_ROOT) {
      try {
        fs.rmSync(TMP_ROOT, { recursive: true, force: true });
      } catch (err) {
        // best effort
      }
    }
  });
  try {
    await buildFixtures();
    for (let index = 0; index < tests.length; index += 1) {
      const item = tests[index];
      const testStarted = Date.now();
      try {
        await item.fn();
        passed += 1;
        process.stdout.write(`ok ${index + 1} - ${item.name} (${Date.now() - testStarted}ms)\n`);
      } catch (err) {
        failed += 1;
        failures.push({ name: item.name, err });
        process.stdout.write(`not ok ${index + 1} - ${item.name} (${Date.now() - testStarted}ms)\n`);
        process.stdout.write(`  ${String((err && err.stack) || err).split("\n").join("\n  ")}\n`);
      }
    }
  } catch (err) {
    failed += 1;
    failures.push({ name: "fixtures/setup", err });
    process.stdout.write(`not ok - fixtures/setup\n`);
    process.stdout.write(`  ${String((err && err.stack) || err).split("\n").join("\n  ")}\n`);
  } finally {
    try {
      fs.rmSync(TMP_ROOT, { recursive: true, force: true });
    } catch (err) {
      // best effort
    }
    TMP_ROOT = null;
  }
  const durationMs = Date.now() - started;
  process.stdout.write(`\n1..${tests.length}\n`);
  process.stdout.write(`# tests ${tests.length}\n`);
  process.stdout.write(`# pass ${passed}\n`);
  process.stdout.write(`# fail ${failed}\n`);
  process.stdout.write(`# duration_ms ${durationMs}\n`);
  if (failed === 0) {
    process.stdout.write("\nALL TESTS PASSED\n");
  } else {
    process.stdout.write(`\nTESTS FAILED (${failed})\n`);
    process.exitCode = 1;
  }
}

run().catch((err) => {
  process.stderr.write(`fatal: ${(err && err.stack) || err}\n`);
  process.exitCode = 1;
});
