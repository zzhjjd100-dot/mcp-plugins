# MCP Plugins

A collection of small, dependency-free MCP plugins for personal assistant agents.

## Plugins

| Plugin | What it does | Version |
| --- | --- | --- |
| [agent-memory-lite](agent-memory-lite/) · [mirror](https://github.com/zzhjjd100-dot/agent-memory-lite) | Minimal temporal long-term memory MCP server: local SQLite, expiry / supersession / soft delete, Chinese-friendly lexical recall, MCP stdio + CLI. Python standard library only. | v0.1.0 |
| [spanpaw-lite](spanpaw-lite/) · [mirror](https://github.com/zzhjjd100-dot/spanpaw-lite) | Read-only local file MCP server: jailed directory listing, character-budgeted paged reading, literal search and outlines across text / docx / xlsx / pptx / zip, MCP stdio + CLI. Python standard library only. | v0.1.0 |

Both plugins are published on the official MCP Registry:

- `io.github.zzhjjd100-dot/agent-memory-lite` — OCI image `ghcr.io/zzhjjd100-dot/agent-memory-lite:0.1.0`
- `io.github.zzhjjd100-dot/spanpaw-lite` — OCI image `ghcr.io/zzhjjd100-dot/spanpaw-lite:0.1.0`

Single-plugin mirror repositories are synced from the subdirectories for directory listings (Glama, awesome-mcp-servers); the subdirectories here are the canonical source.

Each plugin lives in its own subdirectory with its own README, tests, and license. This collection will grow as more plugins are ready.

## Quick start

Every plugin is self-contained. Start with the plugin's own README for details; for example:

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git

# agent-memory-lite
cd mcp-plugins/agent-memory-lite
python3 agent_memory_lite.py --help
python3 -m unittest discover -s tests -v

# spanpaw-lite
cd ../spanpaw-lite
python3 spanpaw_lite.py --help
python3 -m unittest discover -s tests -v
```

## Structure

```text
mcp-plugins/
├── agent-memory-lite/   # minimal long-term memory MCP server
│   ├── agent_memory_lite.py
│   ├── tests/
│   ├── demo/
│   └── README.md
└── spanpaw-lite/        # read-only local file MCP server
    ├── spanpaw_lite.py
    ├── tests/
    ├── demo/
    └── README.md
```

## Credits and inspiration

- [agent-memory-lite](agent-memory-lite/README.md) is inspired by [Astrivya/memnoth](https://github.com/Astrivya/memnoth) (temporal memory + MCP). It is an independent implementation; no source code was copied.
- [spanpaw-lite](spanpaw-lite/README.md) is inspired by [yiguoyi1/SpanPaw](https://github.com/yiguoyi1/SpanPaw) (focused local-file tools for agents). It is an independent Python implementation; no Rust source code or README text was copied.

## License

MIT. See [LICENSE](LICENSE) at the repository root and each plugin's `LICENSE` file.
