# MCP Plugins

A collection of small, dependency-free MCP plugins for personal assistant agents.

## Plugins

| Plugin | What it does | Version |
| --- | --- | --- |
| [agent-memory-lite](agent-memory-lite/) | Minimal temporal long-term memory MCP server: local SQLite, expiry / supersession / soft delete, Chinese-friendly lexical recall, MCP stdio + CLI. Python standard library only. | v0.1.0 |

Each plugin lives in its own subdirectory with its own README, tests, and license. This collection will grow as more plugins are ready.

## Quick start

Every plugin is self-contained. Start with the plugin's own README for details; for example:

```bash
git clone https://github.com/zzhjjd100-dot/mcp-plugins.git
cd mcp-plugins/agent-memory-lite
python3 agent_memory_lite.py --help
python3 -m unittest discover -s tests -v
```

## Structure

```text
mcp-plugins/
└── agent-memory-lite/   # minimal long-term memory MCP server
    ├── agent_memory_lite.py
    ├── tests/
    ├── demo/
    └── README.md
```

## Credits and inspiration

- [agent-memory-lite](agent-memory-lite/README.md) is inspired by [Astrivya/memnoth](https://github.com/Astrivya/memnoth) (temporal memory + MCP). It is an independent implementation; no source code was copied.

## License

MIT. See [LICENSE](LICENSE) at the repository root and each plugin's `LICENSE` file.
