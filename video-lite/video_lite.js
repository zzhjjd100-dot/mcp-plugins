#!/usr/bin/env node
"use strict";

/**
 * Video Lite: a small local video-processing MCP plugin (Node.js edition).
 *
 * Zero third-party dependencies (Node.js built-ins only). All media work is
 * delegated to local `ffprobe` / `ffmpeg` binaries via child_process.spawnSync
 * with argv arrays (never a shell). No network access is performed.
 *
 * Tools (MCP + CLI share the same seven names)
 * --------------------------------------------
 *   probe  - inspect a local media file by content (JSON fields + summary).
 *   trim   - cut a clip: stream copy (fast, keyframe-snapped) or re-encode.
 *   concat - join compatible clips with the concat demuxer (copy) or refuse.
 *   fit    - crop/pad to an aspect ratio (center crop / black padding).
 *   frames - sample frames into one contact-sheet JPEG.
 *   export - transcode to MP4 using the best locally available encoder.
 *   audio  - extract / replace / mute audio tracks.
 *
 * Design ideas borrowed (no code or text copied) from the ffmpeg-skill project
 * (https://github.com/kajisho5/ffmpeg-skill): probe first, validate before
 * running, never overwrite, verify the output after execution, and keep the
 * core tool set small. This is an independent Node.js implementation.
 *
 * Safety model
 * ------------
 *   - Outputs are only written inside --out-dir (default ./video_out or
 *     $AGENT_VIDEO_OUT) using safe relative paths: absolute paths, "..",
 *     existing files and paths equal to an input are rejected.
 *   - ffmpeg writes to a temporary file next to the target; the file is
 *     verified with ffprobe and only then atomically renamed into place.
 *     Partial outputs are removed on failure.
 *   - Inputs over 2 GiB or 30 minutes are rejected (probe is exempt); limits
 *     can be changed with $AGENT_VIDEO_MAX_BYTES / $AGENT_VIDEO_MAX_DURATION.
 *     Every child process has a timeout (default 120 s, $AGENT_VIDEO_TIMEOUT)
 *     and is killed on timeout.
 */

const fs = require("fs");
const path = require("path");
const os = require("os");
const crypto = require("crypto");
const readline = require("readline");
const cp = require("child_process");

const VERSION = "0.1.0";
const SERVER_NAME = "video-lite";
const DEFAULT_PROTOCOL_VERSION = "2024-11-05";

const DEFAULT_FFMPEG = "/usr/bin/ffmpeg";
const DEFAULT_FFPROBE = "/usr/bin/ffprobe";
const DEFAULT_OUT_DIR = "./video_out";

const DEFAULT_TIMEOUT = 120;
const MAX_TIMEOUT = 600;
const DEFAULT_MAX_BYTES = 2 * 1024 * 1024 * 1024; // 2 GiB
const DEFAULT_MAX_DURATION = 30 * 60; // 30 minutes
const MAX_STDERR_TAIL = 600;

const VIDEO_ENCODER_PREFERENCES = ["h264_videotoolbox", "libx264", "mpeg4"];
const AUDIO_ENCODER_PREFERENCES = ["aac"];
const DEFAULT_VIDEO_BITRATE = "4M";
const DEFAULT_AUDIO_BITRATE = "128k";
const DEFAULT_AUDIO_TOOL_BITRATE = "192k";
const DEFAULT_FRAMES_COLS = 3;
const DEFAULT_FRAMES_ROWS = 3;
const DEFAULT_FRAMES_WIDTH = 320;
const MAX_FRAMES_TOTAL = 36;
const MAX_GRID_DIMENSION = 6;
const MAX_FIT_WIDTH = 7680;
const MAX_EXPORT_HEIGHT = 4320;
const MAX_FRAMES_WIDTH = 3840;
const MIN_EVERY = 0.01;
const MAX_EVERY = 86400;
const MAX_ASPECT_SIDE = 10000;
const MAX_OUTPUT_DIMENSION = 8192;
const MAX_BUFFER_BYTES = 16 * 1024 * 1024;

const BITRATE_RE = /^\d+(?:\.\d+)?[kKmM]?$/;
const ASPECT_RE = /^(\d+):(\d+)$/;
const DECIMAL_RE = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;
const INT_RE = /^[+-]?\d+$/;

const VIDEO_EXTENSIONS = [".mp4"];
const IMAGE_EXTENSIONS = [".jpg", ".jpeg"];
const AUDIO_EXTENSIONS = [".m4a"];

// Stream properties that must match for a lossless concat-demuxer join.
const CONCAT_COMPAT_KEYS = [
  "video_codec",
  "width",
  "height",
  "fps",
  "pixel_format",
  "rotation",
  "has_audio",
  "audio_codec",
  "audio_channels",
  "audio_sample_rate",
];

class VideoLiteError extends Error {
  constructor(message) {
    super(message);
    this.name = "VideoLiteError";
  }
}

class CliUsageError extends Error {
  constructor(message) {
    super(message);
    this.name = "CliUsageError";
  }
}

class RpcError extends Error {
  constructor(code, message, data = null) {
    super(message);
    this.name = "RpcError";
    this.code = code;
    this.message = message;
    this.data = data;
  }
}

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------

function isPlainObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function tail(value, limit = MAX_STDERR_TAIL) {
  if (value === null || value === undefined) return "";
  const text = String(value).trim();
  if (text.length <= limit) return text;
  return text.slice(text.length - limit);
}

function prettyJson(value) {
  return JSON.stringify(value, null, 2);
}

function round3(value) {
  return Math.round(Number(value) * 1000) / 1000;
}

function fmtNum(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  let text = n.toFixed(6).replace(/\.?0+$/, "");
  if (text === "" || text === "-0") text = "0";
  return text;
}

function humanSize(numBytes) {
  let size = Number(numBytes);
  if (size < 1024) return `${Math.trunc(size)} B`;
  for (const unit of ["KB", "MB", "GB", "TB"]) {
    size /= 1024;
    if (size < 1024 || unit === "TB") return `${size.toFixed(1)} ${unit}`;
  }
  return `${size.toFixed(1)} TB`;
}

function evenRound(value) {
  return Math.max(2, Math.round(Number(value) / 2) * 2);
}

function evenFloor(value) {
  return Math.max(2, Math.floor(Number(value) / 2) * 2);
}

function expandHome(value) {
  const text = String(value);
  if (text === "~") return os.homedir();
  if (text.startsWith("~/")) return path.join(os.homedir(), text.slice(2));
  return text;
}

function lexists(target) {
  try {
    fs.lstatSync(target);
    return true;
  } catch (err) {
    return false;
  }
}

function toFloat(value) {
  if (value === null || value === undefined || typeof value === "boolean") return null;
  if (typeof value === "string" && value.trim() === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function toInt(value) {
  const number = toFloat(value);
  return number === null ? null : Math.trunc(number);
}

function parseRatio(value) {
  if (typeof value === "number") {
    return Number.isFinite(value) && value > 0 ? value : null;
  }
  if (typeof value !== "string" || !value.trim()) return null;
  const text = value.trim();
  try {
    if (text.includes("/")) {
      const [numerator, denominator] = text.split("/", 2);
      const den = Number(denominator);
      if (den === 0) return null;
      const ratio = Number(numerator) / den;
      return Number.isFinite(ratio) && ratio > 0 ? ratio : null;
    }
    const ratio = Number(text);
    return Number.isFinite(ratio) && ratio > 0 ? ratio : null;
  } catch (err) {
    return null;
  }
}

function asNumber(value, field) {
  if (typeof value === "boolean" || value === null || value === undefined) {
    throw new VideoLiteError(`${field} must be a number`);
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new VideoLiteError(`${field} must be a finite number`);
    return value;
  }
  if (typeof value === "string") {
    const text = value.trim();
    if (!text || !DECIMAL_RE.test(text)) throw new VideoLiteError(`${field} must be a number`);
    const number = Number(text);
    if (!Number.isFinite(number)) throw new VideoLiteError(`${field} must be a finite number`);
    return number;
  }
  throw new VideoLiteError(`${field} must be a number`);
}

function asInt(value, field) {
  if (typeof value === "boolean" || value === null || value === undefined) {
    throw new VideoLiteError(`${field} must be an integer`);
  }
  if (typeof value === "number") {
    if (Number.isFinite(value) && Number.isInteger(value)) return value;
    throw new VideoLiteError(`${field} must be an integer`);
  }
  if (typeof value === "string") {
    const text = value.trim();
    if (INT_RE.test(text)) {
      const number = Number(text);
      if (Number.isSafeInteger(number)) return number;
    }
  }
  throw new VideoLiteError(`${field} must be an integer`);
}

function numberInRange(value, field, minimum, maximum) {
  const number = asNumber(value, field);
  if (number < minimum || number > maximum) {
    throw new VideoLiteError(
      `${field} must be between ${fmtNum(minimum)} and ${fmtNum(maximum)}`
    );
  }
  return number;
}

function intInRange(value, field, minimum, maximum) {
  const number = asInt(value, field);
  if (number < minimum || number > maximum) {
    throw new VideoLiteError(`${field} must be between ${minimum} and ${maximum}`);
  }
  return number;
}

function validateBitrate(value, field) {
  if (typeof value !== "string" || !value.trim()) {
    throw new VideoLiteError(`${field} must be a bitrate string such as 4M or 128k`);
  }
  const text = value.trim();
  if (!BITRATE_RE.test(text)) {
    throw new VideoLiteError(
      `${field} must look like 4M, 128k or a plain bitrate in bits/s`
    );
  }
  const match = text.match(/\d+(?:\.\d+)?/);
  const number = match ? Number(match[0]) : 0;
  if (!(number > 0)) throw new VideoLiteError(`${field} must be greater than zero`);
  return text;
}

function parseAspect(value) {
  if (typeof value !== "string") {
    throw new VideoLiteError("aspect must be a string like 9:16, 1:1, 16:9 or W:H");
  }
  const match = ASPECT_RE.exec(value.trim());
  if (!match) {
    throw new VideoLiteError("aspect must look like 9:16, 1:1, 16:9 or W:H");
  }
  const width = Number(match[1]);
  const height = Number(match[2]);
  if (
    !(width >= 1 && width <= MAX_ASPECT_SIDE) ||
    !(height >= 1 && height <= MAX_ASPECT_SIDE)
  ) {
    throw new VideoLiteError(`aspect sides must be between 1 and ${MAX_ASPECT_SIDE}`);
  }
  const common = gcd(width, height);
  return [width / common, height / common];
}

function gcd(a, b) {
  let x = Math.abs(Math.trunc(a));
  let y = Math.abs(Math.trunc(b));
  while (y !== 0) {
    const t = x % y;
    x = y;
    y = t;
  }
  return x || 1;
}

function parseMode(value, allowed, defaultValue, field) {
  if (value === null || value === undefined) {
    if (defaultValue === null || defaultValue === undefined) {
      throw new VideoLiteError(`${field} is required`);
    }
    return defaultValue;
  }
  if (typeof value !== "string") {
    throw new VideoLiteError(`${field} must be one of: ${allowed.join(", ")}`);
  }
  const text = value.trim().toLowerCase();
  if (!allowed.includes(text)) {
    throw new VideoLiteError(`${field} must be one of: ${allowed.join(", ")}`);
  }
  return text;
}

function normalizeMod(value, modulus) {
  return ((value % modulus) + modulus) % modulus;
}

function fitDimensions(inputWidth, inputHeight, aspectW, aspectH, maxWidth) {
  if (inputWidth <= 0 || inputHeight <= 0) {
    throw new VideoLiteError("could not determine input video dimensions");
  }
  const shortSide = Math.min(inputWidth, inputHeight);
  const ratio = aspectW / aspectH;
  let width;
  let height;
  if (ratio >= 1.0) {
    width = shortSide * ratio;
    height = shortSide;
  } else {
    width = shortSide;
    height = shortSide / ratio;
  }
  if (maxWidth !== null && maxWidth !== undefined && width > maxWidth) {
    height = height * (maxWidth / width);
    width = maxWidth;
  }
  const outWidth = evenRound(width);
  const outHeight = evenRound(height);
  if (outWidth < 2 || outHeight < 2) {
    throw new VideoLiteError("computed output dimensions are invalid");
  }
  if (outWidth > MAX_OUTPUT_DIMENSION || outHeight > MAX_OUTPUT_DIMENSION) {
    throw new VideoLiteError(
      `computed output size ${outWidth}x${outHeight} is too large; ` +
        "use a less extreme aspect ratio or pass max_width"
    );
  }
  return [outWidth, outHeight];
}

// ---------------------------------------------------------------------------
// Configuration resolution (options -> env -> defaults)
// ---------------------------------------------------------------------------

function envFloat(name, defaultValue, minimum, maximum) {
  const raw = String(process.env[name] || "").trim();
  if (!raw) return defaultValue;
  if (!DECIMAL_RE.test(raw)) throw new VideoLiteError(`${name} must be a number`);
  const number = Number(raw);
  if (!Number.isFinite(number) || number < minimum || number > maximum) {
    throw new VideoLiteError(
      `${name} must be between ${fmtNum(minimum)} and ${fmtNum(maximum)}`
    );
  }
  return number;
}

function envInt(name, defaultValue, minimum, maximum, unitWord) {
  const raw = String(process.env[name] || "").trim();
  if (!raw) return defaultValue;
  if (!INT_RE.test(raw)) {
    throw new VideoLiteError(`${name} must be an integer number of ${unitWord}`);
  }
  const number = Number(raw);
  if (!Number.isSafeInteger(number) || number < minimum || number > maximum) {
    throw new VideoLiteError(`${name} must be between ${minimum} and ${maximum}`);
  }
  return number;
}

function resolveOutDir(value) {
  let raw = value || process.env.AGENT_VIDEO_OUT || "";
  if (!raw || !String(raw).trim()) raw = DEFAULT_OUT_DIR;
  return path.resolve(expandHome(String(raw).trim()));
}

// ---------------------------------------------------------------------------
// Path safety
// ---------------------------------------------------------------------------

function normalizeInputPath(value, field = "input") {
  if (typeof value !== "string" || !value.trim()) {
    throw new VideoLiteError(`${field} must be a non-empty path string`);
  }
  const resolved = path.resolve(expandHome(value.trim()));
  if (!fs.existsSync(resolved)) throw new VideoLiteError(`${field} not found: ${value}`);
  let stat;
  try {
    stat = fs.statSync(resolved);
  } catch (err) {
    throw new VideoLiteError(`${field} not found: ${value}`);
  }
  if (!stat.isFile()) throw new VideoLiteError(`${field} is not a regular file: ${value}`);
  return resolved;
}

function isInside(root, candidate) {
  const rel = path.relative(root, candidate);
  return rel === "" || (rel !== ".." && !rel.startsWith(`..${path.sep}`) && !path.isAbsolute(rel));
}

function resolveOutputPath(outDir, output, allowedExts, inputPaths = []) {
  if (typeof output !== "string" || !output.trim()) {
    throw new VideoLiteError("output must be a non-empty relative path");
  }
  if (output !== output.trim()) {
    throw new VideoLiteError("output must not have leading or trailing whitespace");
  }
  if (output.includes("\0")) throw new VideoLiteError("output must not contain NUL bytes");
  if (output.includes("\\")) {
    throw new VideoLiteError("output must use forward slashes, not backslashes");
  }
  if (output.startsWith("~") || path.isAbsolute(output) || /^[A-Za-z]:/.test(output)) {
    throw new VideoLiteError("output must be a relative path inside out-dir");
  }
  const parts = output.split("/");
  for (const part of parts) {
    if (part === "" || part === "." || part === "..") {
      throw new VideoLiteError(
        "output must not contain empty, '.' or '..' path segments"
      );
    }
  }
  const last = parts[parts.length - 1];
  const extension = path.extname(last).toLowerCase();
  if (!allowedExts.includes(extension)) {
    throw new VideoLiteError(`output extension must be one of: ${allowedExts.join(", ")}`);
  }
  if (!last.slice(0, last.length - extension.length)) {
    throw new VideoLiteError("output file name must not be empty");
  }

  let root = path.resolve(outDir);
  try {
    fs.mkdirSync(root, { recursive: true });
    root = fs.realpathSync(root);
  } catch (err) {
    throw new VideoLiteError(`could not create output directory: ${err.message}`);
  }
  let current = root;
  for (const segment of parts.slice(0, -1)) {
    const next = path.join(current, segment);
    if (lexists(next)) {
      let realNext;
      try {
        realNext = fs.realpathSync(next);
      } catch (err) {
        throw new VideoLiteError(`could not create output directory: ${err.message}`);
      }
      if (!isInside(root, realNext)) {
        throw new VideoLiteError("output path escapes out-dir");
      }
      let stat;
      try {
        stat = fs.statSync(realNext);
      } catch (err) {
        throw new VideoLiteError(`could not create output directory: ${err.message}`);
      }
      if (!stat.isDirectory()) {
        throw new VideoLiteError(
          `could not create output directory: ${next} is not a directory`
        );
      }
      current = realNext;
    } else {
      try {
        fs.mkdirSync(next);
      } catch (err) {
        throw new VideoLiteError(`could not create output directory: ${err.message}`);
      }
      const realNext = fs.realpathSync(next);
      if (!isInside(root, realNext)) {
        throw new VideoLiteError("output path escapes out-dir");
      }
      current = realNext;
    }
  }
  const finalPath = path.join(current, last);

  let finalReal = finalPath;
  try {
    finalReal = fs.realpathSync(finalPath);
  } catch (err) {
    // Output does not exist yet (normal case).
  }
  for (const inputPath of inputPaths) {
    if (!inputPath || !fs.existsSync(inputPath)) continue;
    let inputReal;
    try {
      inputReal = fs.realpathSync(inputPath);
    } catch (err) {
      inputReal = path.resolve(inputPath);
    }
    if (inputReal === finalReal) {
      throw new VideoLiteError("output must not be the same file as an input");
    }
  }
  if (lexists(finalPath)) {
    throw new VideoLiteError(`output already exists (refusing to overwrite): ${output}`);
  }
  return finalPath;
}

function tempOutputPath(finalPath) {
  const parent = path.dirname(finalPath);
  const extension = path.extname(finalPath);
  for (let i = 0; i < 10; i += 1) {
    const candidate = path.join(
      parent,
      `.video-lite-tmp-${crypto.randomBytes(16).toString("hex")}${extension}`
    );
    if (!lexists(candidate)) return candidate;
  }
  throw new VideoLiteError("could not allocate a temporary output file name");
}

function concatFileEntry(filePath) {
  if (filePath.includes("\n") || filePath.includes("\r")) {
    throw new VideoLiteError(
      "input paths containing newlines cannot be used with the concat demuxer"
    );
  }
  const escaped = filePath.replace(/'/g, "'\\''");
  return `file '${escaped}'`;
}

// ---------------------------------------------------------------------------
// VideoLite application
// ---------------------------------------------------------------------------

class VideoLite {
  constructor(options = {}) {
    const opts = options || {};
    this.outDir = resolveOutDir(opts.outDir);
    this._ffmpegConfig = opts.ffmpeg;
    this._ffprobeConfig = opts.ffprobe;
    let timeout;
    if (opts.timeout === undefined || opts.timeout === null) {
      timeout = envFloat("AGENT_VIDEO_TIMEOUT", DEFAULT_TIMEOUT, 1, MAX_TIMEOUT);
    } else {
      timeout = asNumber(opts.timeout, "timeout");
      if (timeout < 1 || timeout > MAX_TIMEOUT) {
        throw new VideoLiteError(
          `timeout must be between 1 and ${fmtNum(MAX_TIMEOUT)} seconds`
        );
      }
    }
    this.timeout = timeout;
    let maxBytes;
    if (opts.maxBytes === undefined || opts.maxBytes === null) {
      maxBytes = envInt(
        "AGENT_VIDEO_MAX_BYTES",
        DEFAULT_MAX_BYTES,
        1024,
        Number.MAX_SAFE_INTEGER,
        "bytes"
      );
    } else {
      maxBytes = asInt(opts.maxBytes, "max_bytes");
      if (maxBytes < 1024) throw new VideoLiteError("max_bytes must be at least 1024");
    }
    this.maxBytes = maxBytes;
    let maxDuration;
    if (opts.maxDuration === undefined || opts.maxDuration === null) {
      maxDuration = envFloat(
        "AGENT_VIDEO_MAX_DURATION",
        DEFAULT_MAX_DURATION,
        0.1,
        24 * 3600
      );
    } else {
      maxDuration = asNumber(opts.maxDuration, "max_duration");
      if (!(maxDuration > 0)) {
        throw new VideoLiteError("max_duration must be greater than zero");
      }
    }
    this.maxDuration = maxDuration;
    this._encoderCache = null;
  }

  // -- binaries ---------------------------------------------------------

  _resolveConfigured(configured, name) {
    const text = expandHome(String(configured));
    if (text.includes("/") || text.includes("\\") || fs.existsSync(text)) {
      return path.resolve(text);
    }
    return text;
  }

  _ffmpegPath() {
    if (this._ffmpegConfig) return this._resolveConfigured(this._ffmpegConfig, "ffmpeg");
    return fs.existsSync(DEFAULT_FFMPEG) ? DEFAULT_FFMPEG : "ffmpeg";
  }

  _ffprobePath() {
    if (this._ffprobeConfig) return this._resolveConfigured(this._ffprobeConfig, "ffprobe");
    return fs.existsSync(DEFAULT_FFPROBE) ? DEFAULT_FFPROBE : "ffprobe";
  }

  // -- subprocess wrapper (argv only, never a shell) --------------------

  _runCommand(cmd, label, timeoutSeconds) {
    const limitSeconds =
      timeoutSeconds === undefined || timeoutSeconds === null
        ? this.timeout
        : timeoutSeconds;
    const argv = Array.from(cmd).map(String);
    let result;
    try {
      result = cp.spawnSync(argv[0], argv.slice(1), {
        encoding: "utf8",
        timeout: Math.max(1, Math.round(limitSeconds * 1000)),
        killSignal: "SIGKILL",
        maxBuffer: MAX_BUFFER_BYTES,
        stdio: ["ignore", "pipe", "pipe"],
        windowsHide: true,
      });
    } catch (err) {
      throw new VideoLiteError(`failed to run ${label}: ${err.message}`);
    }
    if (result.error) {
      const code = result.error.code;
      if (code === "ETIMEDOUT") {
        let message = `${label} timed out after ${fmtNum(limitSeconds)}s and was killed`;
        const stderrTail = tail(result.stderr);
        if (stderrTail) message += `: ${stderrTail}`;
        throw new VideoLiteError(message);
      }
      if (code === "ENOENT") {
        throw new VideoLiteError(
          `${label} not found: ${argv[0]} (install ffmpeg or pass --${label})`
        );
      }
      throw new VideoLiteError(`failed to run ${label}: ${result.error.message}`);
    }
    return {
      status: result.status,
      signal: result.signal,
      stdout: result.stdout || "",
      stderr: result.stderr || "",
    };
  }

  // -- probing ----------------------------------------------------------

  _probeFile(absPath) {
    const proc = this._runCommand(
      [
        this._ffprobePath(),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        absPath,
      ],
      "ffprobe"
    );
    if (proc.status !== 0) {
      throw new VideoLiteError(
        `ffprobe failed (exit ${proc.status}): ${tail(proc.stderr) || "no stderr output"}`
      );
    }
    let data;
    try {
      data = JSON.parse(proc.stdout || "{}");
    } catch (err) {
      throw new VideoLiteError(
        `ffprobe returned invalid JSON: ${tail(proc.stderr) || tail(proc.stdout)}`
      );
    }
    if (!isPlainObject(data)) {
      throw new VideoLiteError("ffprobe returned an unexpected JSON structure");
    }
    const streams = Array.isArray(data.streams) ? data.streams : [];
    const fmt = isPlainObject(data.format) ? data.format : {};

    let videoStream = null;
    let audioStream = null;
    for (const stream of streams) {
      if (!isPlainObject(stream)) continue;
      if (stream.codec_type === "video" && videoStream === null) {
        const disposition = isPlainObject(stream.disposition) ? stream.disposition : {};
        if (Number(disposition.attached_pic) === 1) continue;
        videoStream = stream;
      } else if (stream.codec_type === "audio" && audioStream === null) {
        audioStream = stream;
      }
    }

    let duration = toFloat(fmt.duration);
    if (duration === null || duration <= 0) {
      const candidates = [];
      for (const stream of streams) {
        if (!isPlainObject(stream)) continue;
        const value = toFloat(stream.duration);
        if (value !== null && value > 0) candidates.push(value);
      }
      duration = candidates.length ? Math.max(...candidates) : 0;
    }

    let bitrate = toInt(fmt.bit_rate);
    if (bitrate === null || bitrate <= 0) {
      let streamBits = 0;
      for (const stream of streams) {
        if (!isPlainObject(stream)) continue;
        const value = toInt(stream.bit_rate);
        if (value !== null && value > 0) streamBits += value;
      }
      bitrate = streamBits;
    }

    let fps = null;
    let width = null;
    let height = null;
    let videoCodec = null;
    let pixelFormat = null;
    let rotation = 0;
    if (videoStream !== null) {
      videoCodec = videoStream.codec_name === undefined ? null : videoStream.codec_name;
      width = toInt(videoStream.width);
      height = toInt(videoStream.height);
      pixelFormat = videoStream.pix_fmt === undefined ? null : videoStream.pix_fmt;
      let ratio = parseRatio(videoStream.avg_frame_rate);
      if (ratio === null) ratio = parseRatio(videoStream.r_frame_rate);
      fps = ratio !== null ? round3(ratio) : null;
      const sideData = Array.isArray(videoStream.side_data_list)
        ? videoStream.side_data_list
        : [];
      for (const item of sideData) {
        if (isPlainObject(item) && item.rotation !== undefined && item.rotation !== null) {
          const rot = toInt(item.rotation);
          if (rot !== null) rotation = rot;
        }
      }
      const tags = isPlainObject(videoStream.tags) ? videoStream.tags : {};
      if (rotation === 0 && tags.rotate !== undefined && tags.rotate !== null) {
        const rot = toInt(tags.rotate);
        if (rot !== null) rotation = rot;
      }
      rotation = normalizeMod(rotation, 360);
    }

    let audioCodec = null;
    let audioChannels = null;
    let audioSampleRate = null;
    if (audioStream !== null) {
      audioCodec = audioStream.codec_name === undefined ? null : audioStream.codec_name;
      audioChannels = toInt(audioStream.channels);
      audioSampleRate = toInt(audioStream.sample_rate);
    }

    let sizeBytes = 0;
    try {
      sizeBytes = fs.statSync(absPath).size;
    } catch (err) {
      sizeBytes = 0;
    }

    const info = {
      path: absPath,
      format: fmt.format_name || "",
      size_bytes: sizeBytes,
      duration: round3(duration),
      bitrate: bitrate && bitrate > 0 ? Math.trunc(bitrate) : 0,
      has_video: videoStream !== null,
      video_codec: videoCodec,
      width,
      height,
      fps,
      pixel_format: pixelFormat,
      rotation,
      has_audio: audioStream !== null,
      audio_codec: audioCodec,
      audio_channels: audioChannels,
      audio_sample_rate: audioSampleRate,
    };
    info.summary = summarizeProbe(info);
    return info;
  }

  probe(input) {
    const inputPath = normalizeInputPath(input, "input");
    return this._probeFile(inputPath);
  }

  _loadInput(value, field = "input", options = {}) {
    const needVideo = options.needVideo === true;
    const needAudio = options.needAudio === true;
    const inputPath = normalizeInputPath(value, field);
    const size = fs.statSync(inputPath).size;
    if (size > this.maxBytes) {
      throw new VideoLiteError(
        `${field} is too large: ${size} bytes exceeds the ${this.maxBytes}-byte limit ` +
          "(raise AGENT_VIDEO_MAX_BYTES or trim the file first)"
      );
    }
    const info = this._probeFile(inputPath);
    if (info.duration > this.maxDuration + 1e-6) {
      throw new VideoLiteError(
        `${field} is too long: ${info.duration.toFixed(3)}s exceeds the ` +
          `${fmtNum(this.maxDuration)}s limit (raise AGENT_VIDEO_MAX_DURATION)`
      );
    }
    if (needVideo && !info.has_video) throw new VideoLiteError(`${field} has no video stream`);
    if (needAudio && !info.has_audio) throw new VideoLiteError(`${field} has no audio stream`);
    return { path: inputPath, info };
  }

  // -- encoders ---------------------------------------------------------

  _encoders() {
    if (this._encoderCache !== null) return this._encoderCache;
    const proc = this._runCommand([this._ffmpegPath(), "-hide_banner", "-encoders"], "ffmpeg");
    if (proc.status !== 0) {
      throw new VideoLiteError(
        `could not list ffmpeg encoders (exit ${proc.status}): ` +
          `${tail(proc.stderr) || "no stderr output"}`
      );
    }
    const available = new Set();
    for (const line of (proc.stdout || "").split(/\r?\n/)) {
      const match = /^\s*[VAS][A-Z.]*\s+(\S+)/.exec(line);
      if (match) available.add(match[1]);
    }
    const video = VIDEO_ENCODER_PREFERENCES.find((name) => available.has(name)) || null;
    const audio = AUDIO_ENCODER_PREFERENCES.find((name) => available.has(name)) || null;
    if (video === null) {
      throw new VideoLiteError(
        "no usable video encoder found; need one of: " +
          VIDEO_ENCODER_PREFERENCES.join(", ")
      );
    }
    if (audio === null) {
      throw new VideoLiteError(
        "no usable audio encoder found; need one of: " +
          AUDIO_ENCODER_PREFERENCES.join(", ")
      );
    }
    this._encoderCache = { video, audio };
    return this._encoderCache;
  }

  // -- ffmpeg execution + post-verification ------------------------------

  _ffmpegBase() {
    return [this._ffmpegPath(), "-y", "-hide_banner", "-loglevel", "error"];
  }

  _runFfmpeg(tool, args, tempPath, finalPath, extra = {}, options = {}) {
    const needVideo = options.needVideo === undefined ? true : options.needVideo === true;
    const needAudio = options.needAudio === true;
    const cmd = this._ffmpegBase().concat(args);
    let createdFinal = false;
    try {
      const proc = this._runCommand(cmd, "ffmpeg");
      if (proc.status !== 0) {
        throw new VideoLiteError(
          `ffmpeg failed (exit ${proc.status}): ${tail(proc.stderr) || "no stderr output"}`
        );
      }
      let produced = false;
      try {
        const stat = fs.statSync(tempPath);
        produced = stat.isFile() && stat.size > 0;
      } catch (err) {
        produced = false;
      }
      if (!produced) {
        throw new VideoLiteError("ffmpeg reported success but produced no output file");
      }
      if (lexists(finalPath)) {
        throw new VideoLiteError(
          `output already exists (refusing to overwrite): ${finalPath}`
        );
      }
      fs.renameSync(tempPath, finalPath);
      createdFinal = true;
      const info = this._probeFile(finalPath);
      if (needVideo && !info.has_video) {
        throw new VideoLiteError("output verification failed: no video stream");
      }
      if (needAudio && !info.has_audio) {
        throw new VideoLiteError("output verification failed: no audio stream");
      }
      return Object.assign(
        {
          ok: true,
          tool,
          output: finalPath,
          summary: info.summary,
          output_probe: info,
        },
        extra || {}
      );
    } catch (err) {
      if (createdFinal && lexists(finalPath)) {
        try {
          fs.unlinkSync(finalPath);
        } catch (cleanupErr) {
          // best effort cleanup
        }
      }
      throw err;
    } finally {
      if (lexists(tempPath)) {
        try {
          fs.unlinkSync(tempPath);
        } catch (cleanupErr) {
          // best effort cleanup
        }
      }
    }
  }

  // -- tools ------------------------------------------------------------

  trim(input, start, duration, output, mode = "precise") {
    const modeValue = parseMode(mode, ["fast", "precise"], "precise", "mode");
    const startValue = asNumber(start, "start");
    if (startValue < 0) throw new VideoLiteError("start must be greater than or equal to 0");
    const durationValue = asNumber(duration, "duration");
    if (!(durationValue > 0)) throw new VideoLiteError("duration must be greater than 0");
    const loaded = this._loadInput(input, "input", { needVideo: true });
    const inPath = loaded.path;
    const info = loaded.info;
    if (!(info.duration > 0)) throw new VideoLiteError("could not determine input duration");
    if (startValue >= info.duration - 1e-6) {
      throw new VideoLiteError(
        `start (${fmtNum(startValue)}s) must be within the input duration ` +
          `(${info.duration.toFixed(3)}s)`
      );
    }
    if (startValue + durationValue > info.duration + 0.05) {
      throw new VideoLiteError(
        `start + duration (${fmtNum(startValue + durationValue)}s) exceeds ` +
          `input duration (${info.duration.toFixed(3)}s)`
      );
    }
    const finalPath = resolveOutputPath(this.outDir, output, VIDEO_EXTENSIONS, [inPath]);
    const tempPath = tempOutputPath(finalPath);
    const startText = fmtNum(startValue);
    const durationText = fmtNum(durationValue);
    let args;
    let extra;
    if (modeValue === "fast") {
      args = [
        "-ss",
        startText,
        "-i",
        inPath,
        "-t",
        durationText,
        "-c",
        "copy",
        "-avoid_negative_ts",
        "make_zero",
        "-movflags",
        "+faststart",
        tempPath,
      ];
      extra = {
        mode: "fast",
        start: round3(startValue),
        duration: round3(durationValue),
        input_duration: info.duration,
        note: "stream copy starts at the nearest keyframe; actual duration may differ from the request",
      };
    } else {
      const encoders = this._encoders();
      args = [
        "-ss",
        startText,
        "-i",
        inPath,
        "-t",
        durationText,
        "-c:v",
        encoders.video,
        "-b:v",
        DEFAULT_VIDEO_BITRATE,
        "-pix_fmt",
        "yuv420p",
      ];
      if (info.has_audio) {
        args.push("-c:a", encoders.audio, "-b:a", DEFAULT_AUDIO_BITRATE);
      } else {
        args.push("-an");
      }
      args.push("-movflags", "+faststart", tempPath);
      extra = {
        mode: "precise",
        start: round3(startValue),
        duration: round3(durationValue),
        input_duration: info.duration,
        video_encoder: encoders.video,
      };
    }
    return this._runFfmpeg("trim", args, tempPath, finalPath, extra);
  }

  concat(inputs, output) {
    if (!Array.isArray(inputs) || inputs.length < 2) {
      throw new VideoLiteError("inputs must be a list of at least 2 input paths");
    }
    const loaded = [];
    for (let i = 0; i < inputs.length; i += 1) {
      loaded.push(this._loadInput(inputs[i], `inputs[${i}]`, { needVideo: true }));
    }
    const baseInfo = loaded[0].info;
    for (let i = 1; i < loaded.length; i += 1) {
      const info = loaded[i].info;
      const differences = [];
      for (const key of CONCAT_COMPAT_KEYS) {
        const left = baseInfo[key] === undefined ? null : baseInfo[key];
        const right = info[key] === undefined ? null : info[key];
        if (left !== right) {
          differences.push(
            `${key} ${JSON.stringify(left)} != ${JSON.stringify(right)}`
          );
        }
      }
      if (differences.length) {
        throw new VideoLiteError(
          `inputs[${i}] is not concat-compatible with inputs[0]: ` +
            differences.join("; ") +
            ". Export all inputs with the same codec/resolution/fps/audio first " +
            "(e.g. use export or fit), then concat again."
        );
      }
    }
    const allInputs = loaded.map((item) => item.path);
    const finalPath = resolveOutputPath(this.outDir, output, VIDEO_EXTENSIONS, allInputs);
    const tempPath = tempOutputPath(finalPath);
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "video-lite-"));
    try {
      const listPath = path.join(tmpDir, "concat.txt");
      const lines = allInputs.map((p) => concatFileEntry(p)).join("\n") + "\n";
      fs.writeFileSync(listPath, lines, "utf8");
      const args = [
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        listPath,
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        tempPath,
      ];
      const extra = {
        inputs: allInputs,
        input_count: allInputs.length,
        note: "lossless stream-copy concat; all inputs share codec/resolution/fps/audio",
      };
      return this._runFfmpeg("concat", args, tempPath, finalPath, extra);
    } finally {
      try {
        fs.rmSync(tmpDir, { recursive: true, force: true });
      } catch (cleanupErr) {
        // best effort cleanup
      }
    }
  }

  fit(input, aspect, output, mode = "crop", maxWidth = null) {
    const modeValue = parseMode(mode, ["crop", "pad"], "crop", "mode");
    const [aspectW, aspectH] = parseAspect(aspect);
    let maxWidthValue = null;
    if (maxWidth !== null && maxWidth !== undefined) {
      maxWidthValue = evenFloor(intInRange(maxWidth, "max_width", 16, MAX_FIT_WIDTH));
    }
    const loaded = this._loadInput(input, "input", { needVideo: true });
    const inPath = loaded.path;
    const info = loaded.info;
    const [width, height] = fitDimensions(
      info.width || 0,
      info.height || 0,
      aspectW,
      aspectH,
      maxWidthValue
    );
    const finalPath = resolveOutputPath(this.outDir, output, VIDEO_EXTENSIONS, [inPath]);
    const tempPath = tempOutputPath(finalPath);
    const encoders = this._encoders();
    let videoFilter;
    if (modeValue === "crop") {
      videoFilter =
        `scale=${width}:${height}:force_original_aspect_ratio=increase,` +
        `crop=${width}:${height}`;
    } else {
      videoFilter =
        `scale=${width}:${height}:force_original_aspect_ratio=decrease,` +
        `pad=${width}:${height}:(ow-iw)/2:(oh-ih)/2:black`;
    }
    const args = [
      "-i",
      inPath,
      "-vf",
      videoFilter,
      "-c:v",
      encoders.video,
      "-b:v",
      DEFAULT_VIDEO_BITRATE,
      "-pix_fmt",
      "yuv420p",
    ];
    if (info.has_audio) {
      args.push("-c:a", encoders.audio, "-b:a", DEFAULT_AUDIO_BITRATE);
    } else {
      args.push("-an");
    }
    args.push("-movflags", "+faststart", tempPath);
    const extra = {
      aspect: `${aspectW}:${aspectH}`,
      mode: modeValue,
      width,
      height,
      input_width: info.width,
      input_height: info.height,
      max_width: maxWidthValue,
      video_encoder: encoders.video,
      crop_or_pad:
        modeValue === "crop"
          ? "center crop (no face tracking)"
          : "center pad, black bars",
    };
    return this._runFfmpeg("fit", args, tempPath, finalPath, extra);
  }

  frames(
    input,
    output,
    every,
    cols = DEFAULT_FRAMES_COLS,
    rows = DEFAULT_FRAMES_ROWS,
    width = DEFAULT_FRAMES_WIDTH,
    start = null,
    duration = null
  ) {
    const everyValue = numberInRange(every, "every", MIN_EVERY, MAX_EVERY);
    const colsValue = intInRange(cols, "cols", 1, MAX_GRID_DIMENSION);
    const rowsValue = intInRange(rows, "rows", 1, MAX_GRID_DIMENSION);
    const slots = colsValue * rowsValue;
    if (slots > MAX_FRAMES_TOTAL) {
      throw new VideoLiteError(`cols * rows must be at most ${MAX_FRAMES_TOTAL} frames`);
    }
    const widthValue = evenFloor(intInRange(width, "width", 16, MAX_FRAMES_WIDTH));
    const startValue = start === null || start === undefined ? 0 : asNumber(start, "start");
    if (startValue < 0) throw new VideoLiteError("start must be greater than or equal to 0");
    const durationValue =
      duration === null || duration === undefined ? null : asNumber(duration, "duration");
    if (durationValue !== null && !(durationValue > 0)) {
      throw new VideoLiteError("duration must be greater than 0");
    }
    const loaded = this._loadInput(input, "input", { needVideo: true });
    const inPath = loaded.path;
    const info = loaded.info;
    if (!(info.duration > 0)) throw new VideoLiteError("could not determine input duration");
    if (startValue >= info.duration - 1e-6) {
      throw new VideoLiteError(
        `start (${fmtNum(startValue)}s) must be within the input duration ` +
          `(${info.duration.toFixed(3)}s)`
      );
    }
    const maxCover = everyValue * slots;
    let window;
    if (durationValue === null) {
      window = Math.min(info.duration - startValue, maxCover);
    } else {
      if (startValue + durationValue > info.duration + 0.05) {
        throw new VideoLiteError(
          `start + duration (${fmtNum(startValue + durationValue)}s) exceeds ` +
            `input duration (${info.duration.toFixed(3)}s)`
        );
      }
      window = Math.min(durationValue, info.duration - startValue);
      if (window > maxCover + 1e-6) {
        throw new VideoLiteError(
          `window (${fmtNum(window)}s) covers more than ${slots} frames at ` +
            `every=${fmtNum(everyValue)}s; reduce duration to <= ${fmtNum(maxCover)}s, ` +
            "increase every, or enlarge cols/rows (max 36 frames)"
        );
      }
    }
    let expected = Math.min(slots, Math.floor((window - 1e-9) / everyValue) + 1);
    expected = Math.max(1, expected);
    const timestamps = [];
    for (let i = 0; i < expected; i += 1) {
      timestamps.push(round3(startValue + i * everyValue));
    }
    const finalPath = resolveOutputPath(this.outDir, output, IMAGE_EXTENSIONS, [inPath]);
    const tempPath = tempOutputPath(finalPath);
    const videoFilter =
      `fps=1/${fmtNum(everyValue)},scale=${widthValue}:-2,` +
      `tile=${colsValue}x${rowsValue}`;
    const args = [
      "-ss",
      fmtNum(startValue),
      "-t",
      fmtNum(window),
      "-i",
      inPath,
      "-vf",
      videoFilter,
      "-frames:v",
      "1",
      "-update",
      "1",
      "-q:v",
      "3",
      tempPath,
    ];
    const extra = {
      timestamps,
      frames_expected: expected,
      slots,
      cols: colsValue,
      rows: rowsValue,
      every: round3(everyValue),
      width: widthValue,
      start: round3(startValue),
      duration: round3(window),
      note:
        "grid positions fill row-major; unused slots stay black; timestamps are nominal sample times from window start",
    };
    return this._runFfmpeg("frames", args, tempPath, finalPath, extra, {
      needVideo: true,
      needAudio: false,
    });
  }

  export(
    input,
    output,
    videoBitrate = DEFAULT_VIDEO_BITRATE,
    audioBitrate = DEFAULT_AUDIO_BITRATE,
    maxHeight = null
  ) {
    const videoBitrateValue = validateBitrate(videoBitrate, "video_bitrate");
    const audioBitrateValue = validateBitrate(audioBitrate, "audio_bitrate");
    let maxHeightValue = null;
    if (maxHeight !== null && maxHeight !== undefined) {
      maxHeightValue = evenFloor(intInRange(maxHeight, "max_height", 16, MAX_EXPORT_HEIGHT));
    }
    const loaded = this._loadInput(input, "input", { needVideo: true });
    const inPath = loaded.path;
    const info = loaded.info;
    const finalPath = resolveOutputPath(this.outDir, output, VIDEO_EXTENSIONS, [inPath]);
    const tempPath = tempOutputPath(finalPath);
    const encoders = this._encoders();
    const args = ["-i", inPath];
    if (maxHeightValue !== null) args.push("-vf", `scale=-2:${maxHeightValue}`);
    args.push(
      "-c:v",
      encoders.video,
      "-b:v",
      videoBitrateValue,
      "-pix_fmt",
      "yuv420p"
    );
    if (info.has_audio) {
      args.push("-c:a", encoders.audio, "-b:a", audioBitrateValue);
    } else {
      args.push("-an");
    }
    args.push("-movflags", "+faststart", tempPath);
    const extra = {
      video_encoder: encoders.video,
      audio_encoder: info.has_audio ? encoders.audio : null,
      video_bitrate: videoBitrateValue,
      audio_bitrate: info.has_audio ? audioBitrateValue : null,
      max_height: maxHeightValue,
      input_has_audio: info.has_audio,
    };
    if (encoders.video === "mpeg4") {
      extra.note =
        "no h264_videotoolbox/libx264 available; MPEG-4 Part 2 quality is " +
        "controlled by video_bitrate (raise it for better quality)";
    } else if (encoders.video === "h264_videotoolbox") {
      extra.note = "hardware H.264 encoder; quality is controlled by video_bitrate";
    }
    return this._runFfmpeg("export", args, tempPath, finalPath, extra);
  }

  audio(input, output, action, audioPath = null) {
    const actionValue = parseMode(
      action,
      ["extract", "replace", "mute"],
      null,
      "action"
    );
    const loaded = this._loadInput(input, "input", { needVideo: false });
    const inPath = loaded.path;
    const info = loaded.info;
    if (actionValue === "extract") {
      if (!info.has_audio) {
        throw new VideoLiteError("input has no audio stream to extract");
      }
      const finalPath = resolveOutputPath(this.outDir, output, AUDIO_EXTENSIONS, [inPath]);
      const tempPath = tempOutputPath(finalPath);
      const encoders = this._encoders();
      const args = [
        "-i",
        inPath,
        "-vn",
        "-c:a",
        encoders.audio,
        "-b:a",
        DEFAULT_AUDIO_TOOL_BITRATE,
        "-movflags",
        "+faststart",
        tempPath,
      ];
      const extra = { action: "extract", audio_bitrate: DEFAULT_AUDIO_TOOL_BITRATE };
      return this._runFfmpeg("audio", args, tempPath, finalPath, extra, {
        needVideo: false,
        needAudio: true,
      });
    }
    if (!info.has_video) {
      throw new VideoLiteError("input has no video stream for replace/mute");
    }
    if (actionValue === "mute") {
      const finalPath = resolveOutputPath(this.outDir, output, VIDEO_EXTENSIONS, [inPath]);
      const tempPath = tempOutputPath(finalPath);
      const args = [
        "-i",
        inPath,
        "-map",
        "0:v:0",
        "-an",
        "-c:v",
        "copy",
        "-movflags",
        "+faststart",
        tempPath,
      ];
      const extra = { action: "mute", input_had_audio: info.has_audio };
      return this._runFfmpeg("audio", args, tempPath, finalPath, extra, {
        needVideo: true,
        needAudio: false,
      });
    }
    if (audioPath === null || audioPath === undefined) {
      throw new VideoLiteError("audio_path is required when action is 'replace'");
    }
    const audioLoaded = this._loadInput(audioPath, "audio_path", { needAudio: true });
    const audioIn = audioLoaded.path;
    const audioInfo = audioLoaded.info;
    const finalPath = resolveOutputPath(this.outDir, output, VIDEO_EXTENSIONS, [
      inPath,
      audioIn,
    ]);
    const tempPath = tempOutputPath(finalPath);
    const encoders = this._encoders();
    const args = [
      "-i",
      inPath,
      "-i",
      audioIn,
      "-map",
      "0:v:0",
      "-map",
      "1:a:0",
      "-c:v",
      "copy",
      "-c:a",
      encoders.audio,
      "-b:a",
      DEFAULT_AUDIO_TOOL_BITRATE,
      "-shortest",
      "-movflags",
      "+faststart",
      tempPath,
    ];
    const extra = {
      action: "replace",
      audio_input: audioIn,
      audio_input_duration: audioInfo.duration,
      audio_bitrate: DEFAULT_AUDIO_TOOL_BITRATE,
      note: "video is stream-copied; output duration follows the shorter of video/audio (-shortest)",
    };
    return this._runFfmpeg("audio", args, tempPath, finalPath, extra, {
      needVideo: true,
      needAudio: true,
    });
  }
}

function summarizeProbe(info) {
  const parts = [];
  if (info.has_video) {
    const width = info.width;
    const height = info.height;
    parts.push(width && height ? `${width}x${height}` : "video");
    if (info.video_codec) parts.push(String(info.video_codec));
    if (info.fps) parts.push(`${Number(info.fps)} fps`);
    if (info.rotation) parts.push(`rotation ${info.rotation}°`);
  }
  const duration = Number(info.duration || 0);
  if (duration > 0) parts.push(`${duration.toFixed(3)}s`);
  parts.push(humanSize(Number(info.size_bytes || 0)));
  if (info.has_audio) {
    let audio = "audio";
    if (info.audio_codec) audio += ` ${info.audio_codec}`;
    if (info.audio_channels) audio += ` ${info.audio_channels}ch`;
    if (info.audio_sample_rate) audio += ` ${info.audio_sample_rate}Hz`;
    parts.push(audio);
  } else if (info.has_video) {
    parts.push("no audio");
  }
  return parts.join(" | ");
}

// ---------------------------------------------------------------------------
// MCP tool definitions and dispatch
// ---------------------------------------------------------------------------

function makeTool(name, title, description, properties, required = []) {
  const schema = { type: "object", properties };
  if (required.length) schema.required = required;
  return { name, title, description, inputSchema: schema };
}

const OUTPUT_DESC =
  "Output path relative to the out-dir (forward slashes, subfolders allowed). " +
  "Absolute paths, '..', existing files and paths equal to an input are rejected.";

const TOOLS = [
  makeTool(
    "probe",
    "Probe media",
    "Inspect a local audio/video file by content with ffprobe (never trusts the " +
      "extension): duration, resolution, frame rate, video codec, audio presence/codec, " +
      "bitrate, rotation, file size and a short summary. Exempt from input size/duration limits.",
    {
      input: { type: "string", description: "Path to a local media file." },
    },
    ["input"]
  ),
  makeTool(
    "trim",
    "Trim clip",
    "Cut [start, start+duration) from a video and write a new MP4. mode='fast' uses " +
      "stream copy (-ss -i -t -c copy) and snaps to keyframes; mode='precise' re-encodes " +
      "video/audio for accurate cuts. Never overwrites; input limits apply.",
    {
      input: { type: "string", description: "Input video path." },
      start: { type: "number", minimum: 0, description: "Start time in seconds." },
      duration: { type: "number", exclusiveMinimum: 0, description: "Clip length in seconds." },
      output: { type: "string", description: `${OUTPUT_DESC} Must end with .mp4.` },
      mode: {
        type: "string",
        enum: ["fast", "precise"],
        default: "precise",
        description: "fast = keyframe-snapped stream copy; precise = re-encode.",
      },
    },
    ["input", "start", "duration", "output"]
  ),
  makeTool(
    "concat",
    "Concat clips",
    "Join two or more clips with the concat demuxer and stream copy (-c copy). Inputs " +
      "are probed first; codec, resolution, frame rate, pixel format, rotation and audio " +
      "format must match, otherwise the tool errors and asks you to export/fit inputs to " +
      "a common format first. No silent re-encoding or sloppy joins.",
    {
      inputs: {
        type: "array",
        items: { type: "string" },
        minItems: 2,
        description: "At least two input video paths, in order.",
      },
      output: { type: "string", description: `${OUTPUT_DESC} Must end with .mp4.` },
    },
    ["inputs", "output"]
  ),
  makeTool(
    "fit",
    "Fit aspect ratio",
    "Make the video match an aspect ratio (9:16, 1:1, 16:9 or any W:H) by center " +
      "cropping (mode='crop') or padding with black bars (mode='pad'). Target size uses " +
      "the input's shorter side for the target's shorter side and can be capped with " +
      "max_width; dimensions are rounded to even numbers. Re-encodes to MP4 with the " +
      "best local encoder. No face tracking: crop is always centered.",
    {
      input: { type: "string", description: "Input video path." },
      aspect: { type: "string", description: "Target aspect ratio: 9:16, 1:1, 16:9 or W:H." },
      mode: {
        type: "string",
        enum: ["crop", "pad"],
        default: "crop",
        description: "crop = center crop; pad = letterbox/pillarbox with black bars.",
      },
      output: { type: "string", description: `${OUTPUT_DESC} Must end with .mp4.` },
      max_width: {
        type: "integer",
        minimum: 16,
        maximum: MAX_FIT_WIDTH,
        description: "Optional maximum output width in pixels (rounded down to even).",
      },
    },
    ["input", "aspect", "output"]
  ),
  makeTool(
    "frames",
    "Contact sheet",
    "Sample one frame every `every` seconds and tile them row-major into a single " +
      "JPEG contact sheet (fps=1/every, scale=width:-2, tile=cols x rows). At most " +
      "cols*rows <= 36 frames. The window defaults to min(remaining duration, " +
      "every*cols*rows); an explicit duration may not cover more than cols*rows frames. " +
      "Returns the nominal timestamps included. The optional start/duration pair is " +
      "validated against the input duration. No subtitles or text overlays.",
    {
      input: { type: "string", description: "Input video path." },
      output: { type: "string", description: `${OUTPUT_DESC} Must end with .jpg or .jpeg.` },
      every: {
        type: "number",
        minimum: MIN_EVERY,
        maximum: MAX_EVERY,
        description: "Seconds between sampled frames (>= 0.01).",
      },
      cols: {
        type: "integer",
        minimum: 1,
        maximum: MAX_GRID_DIMENSION,
        default: DEFAULT_FRAMES_COLS,
      },
      rows: {
        type: "integer",
        minimum: 1,
        maximum: MAX_GRID_DIMENSION,
        default: DEFAULT_FRAMES_ROWS,
      },
      width: {
        type: "integer",
        minimum: 16,
        maximum: MAX_FRAMES_WIDTH,
        default: DEFAULT_FRAMES_WIDTH,
        description: "Width of each tile in pixels (rounded down to even).",
      },
      start: {
        type: "number",
        minimum: 0,
        description: "Optional window start in seconds (default 0).",
      },
      duration: {
        type: "number",
        exclusiveMinimum: 0,
        description: "Optional window length in seconds.",
      },
    },
    ["input", "output", "every"]
  ),
  makeTool(
    "export",
    "Export MP4",
    "Transcode a video to MP4 with AAC audio and +faststart. The video encoder is " +
      "auto-detected in this order: h264_videotoolbox, libx264, mpeg4. Use video_bitrate " +
      "(default 4M) and audio_bitrate (default 128k) to control quality; optional " +
      "max_height scales with an even width (scale=-2:max_height). If only mpeg4 is " +
      "available, quality is controlled by the bitrate alone.",
    {
      input: { type: "string", description: "Input video path." },
      output: { type: "string", description: `${OUTPUT_DESC} Must end with .mp4.` },
      video_bitrate: {
        type: "string",
        default: DEFAULT_VIDEO_BITRATE,
        description: "Video bitrate such as 4M, 3500k or bits/s.",
      },
      audio_bitrate: {
        type: "string",
        default: DEFAULT_AUDIO_BITRATE,
        description: "Audio bitrate such as 128k or 192k.",
      },
      max_height: {
        type: "integer",
        minimum: 16,
        maximum: MAX_EXPORT_HEIGHT,
        description: "Optional maximum output height (rounded down to even).",
      },
    },
    ["input", "output"]
  ),
  makeTool(
    "audio",
    "Audio tracks",
    "Handle the audio track of a video. action='extract' writes the audio as AAC M4A " +
      "(-vn -c:a aac -b:a 192k); action='replace' stream-copies the video and replaces " +
      "the audio with audio_path (AAC 192k, -shortest); action='mute' stream-copies the " +
      "video without audio (-an). extract/replace require audio (replace needs a video " +
      "input and an audio_path); mute also works on silent videos.",
    {
      input: { type: "string", description: "Input video (or audio for extract)." },
      output: {
        type: "string",
        description: `${OUTPUT_DESC} extract: .m4a; replace/mute: .mp4.`,
      },
      action: {
        type: "string",
        enum: ["extract", "replace", "mute"],
        description: "extract = audio only M4A; replace = swap audio track; mute = remove audio.",
      },
      audio_path: {
        type: "string",
        description: "New audio file; required when action='replace'.",
      },
    },
    ["input", "output", "action"]
  ),
];

const TOOL_NAMES = new Set(TOOLS.map((tool) => tool.name));

function requireArg(args, key) {
  if (
    !Object.prototype.hasOwnProperty.call(args, key) ||
    args[key] === null ||
    args[key] === undefined
  ) {
    throw new VideoLiteError(`missing required argument: ${key}`);
  }
  return args[key];
}

function optionalArg(args, key, defaultValue) {
  const value = Object.prototype.hasOwnProperty.call(args, key) ? args[key] : defaultValue;
  return value === null || value === undefined ? defaultValue : value;
}

function executeTool(app, name, rawArguments) {
  if (typeof name !== "string" || !name.trim()) {
    throw new VideoLiteError("tool name must be a non-empty string");
  }
  const toolName = name.trim();
  if (!TOOL_NAMES.has(toolName)) throw new VideoLiteError(`unknown tool: ${toolName}`);
  let args;
  if (rawArguments === null || rawArguments === undefined) {
    args = {};
  } else if (isPlainObject(rawArguments)) {
    args = rawArguments;
  } else {
    throw new VideoLiteError("arguments must be an object");
  }

  let result;
  switch (toolName) {
    case "probe":
      result = app.probe(requireArg(args, "input"));
      break;
    case "trim":
      result = app.trim(
        requireArg(args, "input"),
        requireArg(args, "start"),
        requireArg(args, "duration"),
        requireArg(args, "output"),
        optionalArg(args, "mode", "precise")
      );
      break;
    case "concat":
      result = app.concat(requireArg(args, "inputs"), requireArg(args, "output"));
      break;
    case "fit":
      result = app.fit(
        requireArg(args, "input"),
        requireArg(args, "aspect"),
        requireArg(args, "output"),
        optionalArg(args, "mode", "crop"),
        optionalArg(args, "max_width", null)
      );
      break;
    case "frames":
      result = app.frames(
        requireArg(args, "input"),
        requireArg(args, "output"),
        requireArg(args, "every"),
        optionalArg(args, "cols", DEFAULT_FRAMES_COLS),
        optionalArg(args, "rows", DEFAULT_FRAMES_ROWS),
        optionalArg(args, "width", DEFAULT_FRAMES_WIDTH),
        optionalArg(args, "start", null),
        optionalArg(args, "duration", null)
      );
      break;
    case "export":
      result = app.export(
        requireArg(args, "input"),
        requireArg(args, "output"),
        optionalArg(args, "video_bitrate", DEFAULT_VIDEO_BITRATE),
        optionalArg(args, "audio_bitrate", DEFAULT_AUDIO_BITRATE),
        optionalArg(args, "max_height", null)
      );
      break;
    case "audio":
      result = app.audio(
        requireArg(args, "input"),
        requireArg(args, "output"),
        requireArg(args, "action"),
        optionalArg(args, "audio_path", null)
      );
      break;
    default:
      throw new VideoLiteError(`unknown tool: ${toolName}`);
  }
  return prettyJson(result);
}

// ---------------------------------------------------------------------------
// MCP stdio server (newline-delimited JSON-RPC 2.0)
// ---------------------------------------------------------------------------

function rpcError(requestId, code, message, data = null) {
  const error = { code, message };
  if (data !== null && data !== undefined) error.data = data;
  return { jsonrpc: "2.0", id: requestId, error };
}

function rpcResult(requestId, result) {
  return { jsonrpc: "2.0", id: requestId, result };
}

class McpServer {
  constructor(app) {
    this.app = app;
  }

  _dispatch(method, params) {
    if (method === "initialize") {
      let p = params;
      if (p === undefined || p === null) p = {};
      if (!isPlainObject(p)) {
        throw new RpcError(-32602, "Invalid params: 'params' must be an object");
      }
      const requested = p.protocolVersion;
      const protocol =
        typeof requested === "string" && requested.trim()
          ? requested
          : DEFAULT_PROTOCOL_VERSION;
      return {
        protocolVersion: protocol,
        capabilities: { tools: { listChanged: false } },
        serverInfo: { name: SERVER_NAME, version: VERSION },
        instructions:
          "Local video toolkit with seven tools: probe, trim, concat, fit, frames, " +
          "export, audio. Probe first, then run one tool per new output file inside " +
          "out_dir; existing files are never overwritten. Outputs are verified with " +
          "ffprobe. No network access, no subtitle burning, no lavfi inputs.",
      };
    }
    if (method === "ping") return {};
    if (method === "tools/list") return { tools: TOOLS };
    if (method === "tools/call") {
      if (!isPlainObject(params)) {
        throw new RpcError(-32602, "Invalid params: 'params' must be an object");
      }
      const name = params.name;
      if (typeof name !== "string" || !name.trim()) {
        throw new RpcError(-32602, "Invalid params: 'name' must be a non-empty string");
      }
      let rawArguments = params.arguments;
      if (rawArguments === undefined || rawArguments === null) rawArguments = {};
      if (!isPlainObject(rawArguments)) {
        throw new RpcError(-32602, "Invalid params: 'arguments' must be an object");
      }
      try {
        const text = executeTool(this.app, name, rawArguments);
        return { content: [{ type: "text", text }] };
      } catch (err) {
        return {
          content: [
            { type: "text", text: `Error: ${err && err.message ? err.message : String(err)}` },
          ],
          isError: true,
        };
      }
    }
    throw new RpcError(-32601, `Method not found: ${method}`);
  }

  handleMessage(message) {
    if (!isPlainObject(message)) return rpcError(null, -32600, "Invalid Request");
    if (!Object.prototype.hasOwnProperty.call(message, "id")) {
      // Notifications (including notifications/initialized) get no reply.
      return null;
    }
    const requestId = message.id;
    const method = message.method;
    if (typeof method !== "string" || !method) {
      return rpcError(requestId, -32600, "Invalid Request: method must be a string");
    }
    try {
      const result = this._dispatch(method, message.params);
      return rpcResult(requestId, result);
    } catch (err) {
      if (err instanceof RpcError) {
        return rpcError(requestId, err.code, err.message, err.data);
      }
      return rpcError(
        requestId,
        -32603,
        `Internal error: ${err && err.message ? err.message : String(err)}`
      );
    }
  }
}

function serveStdio(app, input = process.stdin, output = process.stdout) {
  const server = new McpServer(app);
  return new Promise((resolve) => {
    const rl = readline.createInterface({ input, crlfDelay: Infinity });
    rl.on("line", (line) => {
      const text = String(line).trim();
      if (!text) return;
      let message;
      try {
        message = JSON.parse(text);
      } catch (err) {
        output.write(JSON.stringify(rpcError(null, -32700, "Parse error")) + "\n");
        return;
      }
      const response = server.handleMessage(message);
      if (response !== null && response !== undefined) {
        output.write(JSON.stringify(response) + "\n");
      }
    });
    rl.on("close", () => resolve());
    if (input && typeof input.resume === "function") input.resume();
  });
}

// ---------------------------------------------------------------------------
// CLI
// ---------------------------------------------------------------------------

const CLI_PROG = "video_lite.js";
const CLI_COMMANDS = ["serve", "probe", "trim", "concat", "fit", "frames", "export", "audio"];
const TOP_USAGE =
  "usage: video_lite.js [-h] [--out-dir DIR] [--ffmpeg PATH] [--ffprobe PATH] [--version] COMMAND ...";

const OPTION_SPECS = [
  { name: "--out-dir", key: "outDir", takesValue: true, global: true, usage: "--out-dir DIR", help: "Output directory (default: $AGENT_VIDEO_OUT or ./video_out)" },
  { name: "--ffmpeg", key: "ffmpeg", takesValue: true, global: true, usage: "--ffmpeg PATH", help: "ffmpeg binary (default: /usr/bin/ffmpeg, then PATH)" },
  { name: "--ffprobe", key: "ffprobe", takesValue: true, global: true, usage: "--ffprobe PATH", help: "ffprobe binary (default: /usr/bin/ffprobe, then PATH)" },
  { name: "--output", aliases: ["-o"], key: "output", takesValue: true, usage: "--output OUT, -o OUT", help: "Output path relative to out-dir" },
  { name: "--mode", key: "mode", takesValue: true, usage: "--mode MODE", help: "fast|precise for trim; crop|pad for fit" },
  { name: "--aspect", key: "aspect", takesValue: true, usage: "--aspect ASPECT", help: "Target aspect ratio (9:16, 1:1, 16:9 or W:H)" },
  { name: "--max-width", key: "maxWidth", takesValue: true, usage: "--max-width N", help: "Optional maximum output width (fit)" },
  { name: "--cols", key: "cols", takesValue: true, usage: "--cols N", help: "Grid columns for frames (default: 3)" },
  { name: "--rows", key: "rows", takesValue: true, usage: "--rows N", help: "Grid rows for frames (default: 3)" },
  { name: "--width", key: "width", takesValue: true, usage: "--width N", help: "Tile width for frames (default: 320)" },
  { name: "--every", key: "every", takesValue: true, usage: "--every SECONDS", help: "Seconds between sampled frames" },
  { name: "--start", key: "start", takesValue: true, usage: "--start SECONDS", help: "Optional frames window start in seconds" },
  { name: "--duration", key: "duration", takesValue: true, usage: "--duration SECONDS", help: "Optional frames window length in seconds" },
  { name: "--video-bitrate", key: "videoBitrate", takesValue: true, usage: "--video-bitrate BITRATE", help: "Video bitrate for export (default: 4M)" },
  { name: "--audio-bitrate", key: "audioBitrate", takesValue: true, usage: "--audio-bitrate BITRATE", help: "Audio bitrate for export (default: 128k)" },
  { name: "--max-height", key: "maxHeight", takesValue: true, usage: "--max-height N", help: "Optional maximum output height (export)" },
  { name: "--action", key: "action", takesValue: true, usage: "--action ACTION", help: "extract|replace|mute" },
  { name: "--audio-path", key: "audioPath", takesValue: true, usage: "--audio-path PATH", help: "New audio file for --action replace" },
  { name: "--help", aliases: ["-h"], key: "help", flag: true, global: true, usage: "-h, --help", help: "Show this help message and exit" },
  { name: "--version", key: "version", flag: true, global: true, usage: "--version", help: "Show program's version number and exit" },
];

const OPTION_BY_FLAG = new Map();
for (const spec of OPTION_SPECS) {
  OPTION_BY_FLAG.set(spec.name, spec);
  for (const alias of spec.aliases || []) OPTION_BY_FLAG.set(alias, spec);
}

const COMMAND_OPTIONS = {
  serve: [],
  probe: [],
  trim: ["--output", "--mode"],
  concat: ["--output"],
  fit: ["--output", "--mode", "--aspect", "--max-width"],
  frames: ["--output", "--every", "--cols", "--rows", "--width", "--start", "--duration"],
  export: ["--output", "--video-bitrate", "--audio-bitrate", "--max-height"],
  audio: ["--output", "--action", "--audio-path"],
};

const COMMAND_HELP = {
  serve: {
    usage: "video_lite.js serve [options]",
    description: "Run the MCP stdio server (newline-delimited JSON-RPC 2.0).",
  },
  probe: {
    usage: "video_lite.js probe [options] input",
    description: "Inspect a media file (JSON).",
  },
  trim: {
    usage: "video_lite.js trim [options] input start duration --output OUT",
    description: "Cut a clip to a new MP4 (JSON).",
  },
  concat: {
    usage: "video_lite.js concat [options] inputs... --output OUT",
    description: "Join compatible clips (stream copy, JSON).",
  },
  fit: {
    usage: "video_lite.js fit [options] input --aspect ASPECT --output OUT",
    description: "Fit an aspect ratio by center crop or black pad (JSON).",
  },
  frames: {
    usage: "video_lite.js frames [options] input --output OUT --every SECONDS",
    description: "Build a JPEG contact sheet from sampled frames (JSON).",
  },
  export: {
    usage: "video_lite.js export [options] input --output OUT",
    description: "Transcode to MP4 using the best local encoder (JSON).",
  },
  audio: {
    usage: "video_lite.js audio [options] input --output OUT --action ACTION",
    description: "Extract, replace or mute a video's audio track (JSON).",
  },
};

const REQUIRED_OPTIONS = {
  serve: [],
  probe: [],
  trim: ["--output"],
  concat: ["--output"],
  fit: ["--aspect", "--output"],
  frames: ["--every", "--output"],
  export: ["--output"],
  audio: ["--output", "--action"],
};

const POSITIONAL_RULES = {
  serve: { min: 0, max: 0, labels: [] },
  probe: { min: 1, max: 1, labels: ["input"] },
  trim: { min: 3, max: 3, labels: ["input", "start", "duration"] },
  concat: { min: 1, max: Infinity, labels: ["inputs"] },
  fit: { min: 1, max: 1, labels: ["input"] },
  frames: { min: 1, max: 1, labels: ["input"] },
  export: { min: 1, max: 1, labels: ["input"] },
  audio: { min: 1, max: 1, labels: ["input"] },
};

function optionLine(spec) {
  return `  ${spec.usage.padEnd(28)} ${spec.help}`;
}

function topLevelHelp() {
  const lines = [
    TOP_USAGE,
    "",
    "Video Lite: local video-processing MCP plugin (probe / trim / concat / fit / " +
      "frames / export / audio). Outputs are written only inside --out-dir " +
      "(default: $AGENT_VIDEO_OUT or ./video_out) and never overwrite existing files.",
    "",
    "commands:",
  ];
  for (const command of CLI_COMMANDS) {
    lines.push(`  ${command.padEnd(8)} ${COMMAND_HELP[command].description}`);
  }
  lines.push("", "options:");
  for (const spec of OPTION_SPECS.filter((s) => s.global)) lines.push(optionLine(spec));
  return lines.join("\n");
}

function commandHelp(command) {
  const info = COMMAND_HELP[command];
  const lines = [`usage: ${info.usage}`, "", info.description, "", "options:"];
  for (const spec of OPTION_SPECS) {
    if (spec.global || (COMMAND_OPTIONS[command] || []).includes(spec.name)) {
      lines.push(optionLine(spec));
    }
  }
  return lines.join("\n");
}

function parseCli(argv) {
  const tokens = Array.from(argv || []).map(String);
  const values = {};
  const used = new Map();
  const positionals = [];
  let command = null;
  let help = false;
  let version = false;

  const addPositional = (token) => {
    if (command === null) {
      if (!CLI_COMMANDS.includes(token)) {
        throw new CliUsageError(
          `invalid choice: '${token}' (choose from ${CLI_COMMANDS.map((c) => `'${c}'`).join(", ")})`
        );
      }
      command = token;
    } else {
      positionals.push(token);
    }
  };

  const negativeNumberRe = /^-(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;
  let i = 0;
  while (i < tokens.length) {
    const token = tokens[i];
    i += 1;
    if (token === "--") {
      while (i < tokens.length) {
        addPositional(tokens[i]);
        i += 1;
      }
      break;
    }
    let spec = OPTION_BY_FLAG.get(token);
    let inlineValue;
    if (!spec && token.startsWith("--")) {
      const eq = token.indexOf("=");
      if (eq !== -1) {
        const maybe = OPTION_BY_FLAG.get(token.slice(0, eq));
        if (maybe) {
          spec = maybe;
          inlineValue = token.slice(eq + 1);
        }
      }
    } else if (!spec && token.startsWith("-o=")) {
      spec = OPTION_BY_FLAG.get("-o");
      inlineValue = token.slice(3);
    }
    if (spec) {
      if (spec.flag) {
        if (inlineValue !== undefined) {
          throw new CliUsageError(`argument ${spec.name}: ignored explicit argument '${inlineValue}'`);
        }
        if (spec.key === "help") help = true;
        else if (spec.key === "version") version = true;
        continue;
      }
      used.set(spec.name, spec);
      let value = inlineValue;
      if (value === undefined) {
        if (i >= tokens.length) {
          throw new CliUsageError(`argument ${spec.name}: expected one argument`);
        }
        value = tokens[i];
        i += 1;
      }
      values[spec.key] = value;
      continue;
    }
    if (token.startsWith("-") && token !== "-" && !negativeNumberRe.test(token)) {
      throw new CliUsageError(`unrecognized arguments: ${token}`);
    }
    addPositional(token);
  }

  if (help) {
    return { help: true, helpText: command ? commandHelp(command) : topLevelHelp() };
  }
  if (version) return { version: true };
  if (command === null) {
    throw new CliUsageError("the following arguments are required: COMMAND");
  }

  const allowed = new Set(COMMAND_OPTIONS[command] || []);
  for (const spec of used.values()) {
    if (spec.global) continue;
    if (!allowed.has(spec.name)) {
      throw new CliUsageError(`unrecognized arguments: ${spec.name}`);
    }
  }

  const missingOptions = [];
  for (const flag of REQUIRED_OPTIONS[command] || []) {
    const spec = OPTION_BY_FLAG.get(flag);
    if (!Object.prototype.hasOwnProperty.call(values, spec.key)) missingOptions.push(flag);
  }
  if (missingOptions.length) {
    throw new CliUsageError(`the following arguments are required: ${missingOptions.join(", ")}`);
  }

  if (values.mode !== undefined) {
    const modeChoices = command === "trim" ? ["fast", "precise"] : command === "fit" ? ["crop", "pad"] : null;
    if (modeChoices && !modeChoices.includes(values.mode)) {
      throw new CliUsageError(
        `argument --mode: invalid choice: '${values.mode}' (choose from ${modeChoices.map((v) => `'${v}'`).join(", ")})`
      );
    }
  }
  if (values.action !== undefined) {
    const actionChoices = ["extract", "replace", "mute"];
    if (!actionChoices.includes(values.action)) {
      throw new CliUsageError(
        `argument --action: invalid choice: '${values.action}' (choose from ${actionChoices.map((v) => `'${v}'`).join(", ")})`
      );
    }
  }

  const rule = POSITIONAL_RULES[command];
  if (positionals.length < rule.min) {
    const missingPositionals = rule.labels.slice(positionals.length);
    throw new CliUsageError(
      `the following arguments are required: ${missingPositionals.join(", ")}`
    );
  }
  if (positionals.length > rule.max) {
    throw new CliUsageError(
      `unrecognized arguments: ${positionals.slice(rule.max).join(" ")}`
    );
  }
  return { command, values, positionals };
}

function main(argv) {
  let parsed;
  try {
    parsed = parseCli(argv);
  } catch (err) {
    if (err instanceof CliUsageError) {
      process.stderr.write(`${TOP_USAGE}\n${CLI_PROG}: error: ${err.message}\n`);
      return 2;
    }
    throw err;
  }
  if (parsed.help) {
    process.stdout.write(`${parsed.helpText}\n`);
    return 0;
  }
  if (parsed.version) {
    process.stdout.write(`${CLI_PROG} ${VERSION}\n`);
    return 0;
  }
  try {
    const v = parsed.values;
    const p = parsed.positionals;
    const app = new VideoLite({
      outDir: v.outDir,
      ffmpeg: v.ffmpeg,
      ffprobe: v.ffprobe,
    });
    const command = parsed.command;
    if (command === "serve") {
      serveStdio(app);
      return 0;
    }
    let result;
    if (command === "probe") {
      result = app.probe(p[0]);
    } else if (command === "trim") {
      result = app.trim(p[0], p[1], p[2], v.output, v.mode === undefined ? "precise" : v.mode);
    } else if (command === "concat") {
      result = app.concat(p, v.output);
    } else if (command === "fit") {
      result = app.fit(
        p[0],
        v.aspect,
        v.output,
        v.mode === undefined ? "crop" : v.mode,
        v.maxWidth === undefined ? null : v.maxWidth
      );
    } else if (command === "frames") {
      result = app.frames(
        p[0],
        v.output,
        v.every,
        v.cols === undefined ? DEFAULT_FRAMES_COLS : v.cols,
        v.rows === undefined ? DEFAULT_FRAMES_ROWS : v.rows,
        v.width === undefined ? DEFAULT_FRAMES_WIDTH : v.width,
        v.start === undefined ? null : v.start,
        v.duration === undefined ? null : v.duration
      );
    } else if (command === "export") {
      result = app.export(
        p[0],
        v.output,
        v.videoBitrate === undefined ? DEFAULT_VIDEO_BITRATE : v.videoBitrate,
        v.audioBitrate === undefined ? DEFAULT_AUDIO_BITRATE : v.audioBitrate,
        v.maxHeight === undefined ? null : v.maxHeight
      );
    } else if (command === "audio") {
      result = app.audio(
        p[0],
        v.output,
        v.action,
        v.audioPath === undefined ? null : v.audioPath
      );
    } else {
      process.stderr.write(`${TOP_USAGE}\n${CLI_PROG}: error: unknown command: ${command}\n`);
      return 2;
    }
    process.stdout.write(`${prettyJson(result)}\n`);
    return 0;
  } catch (err) {
    process.stderr.write(`Error: ${err && err.message ? err.message : String(err)}\n`);
    return 2;
  }
}

module.exports = {
  VERSION,
  SERVER_NAME,
  DEFAULT_PROTOCOL_VERSION,
  DEFAULT_FFMPEG,
  DEFAULT_FFPROBE,
  DEFAULT_OUT_DIR,
  DEFAULT_TIMEOUT,
  DEFAULT_MAX_BYTES,
  DEFAULT_MAX_DURATION,
  MAX_STDERR_TAIL,
  VIDEO_EXTENSIONS,
  IMAGE_EXTENSIONS,
  AUDIO_EXTENSIONS,
  TOOLS,
  TOOL_NAMES,
  VideoLiteError,
  CliUsageError,
  RpcError,
  VideoLite,
  executeTool,
  McpServer,
  serveStdio,
  main,
  // exported helpers for unit tests
  tail,
  fmtNum,
  humanSize,
  evenRound,
  evenFloor,
  asNumber,
  asInt,
  numberInRange,
  intInRange,
  validateBitrate,
  parseAspect,
  parseMode,
  fitDimensions,
  resolveOutputPath,
  tempOutputPath,
  concatFileEntry,
  normalizeInputPath,
  summarizeProbe,
};

if (require.main === module) {
  const code = main(process.argv.slice(2));
  if (typeof code === "number") process.exitCode = code;
}
