#!/usr/bin/env python3
"""Render demo/demo.svg from a real transcript of demo/demo.sh.

Usage:
    bash demo/demo.sh > demo/transcript.txt
    python3 demo/render_svg.py demo/transcript.txt

No synthetic content: every line of text comes from the transcript file.
"""

import sys
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
DEFAULT_IN = HERE / "transcript.txt"
OUT = HERE / "demo.svg"


def main() -> int:
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_IN
    text = src.read_text(encoding="utf-8").rstrip("\n")
    lines = text.split("\n")

    font_size = 14
    line_height = 21
    pad_x = 22
    pad_y = 22
    title_bar = 34
    width = 900
    height = title_bar + pad_y * 2 + line_height * len(lines)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Terminal demo of agent-memory-lite CLI">',
        "<style>",
        "text { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, 'Noto Sans Mono CJK SC', 'DejaVu Sans Mono', monospace; "
        f"font-size: {font_size}px; fill: #e6edf3; white-space: pre; }}",
        "</style>",
        f'<rect width="{width}" height="{height}" rx="12" fill="#0d1117"/>',
        f'<rect width="{width}" height="{title_bar}" rx="12" fill="#161b22"/>',
        f'<rect y="{title_bar - 12}" width="{width}" height="12" fill="#161b22"/>',
        f'<circle cx="22" cy="{title_bar / 2}" r="6" fill="#ff5f56"/>',
        f'<circle cx="42" cy="{title_bar / 2}" r="6" fill="#ffbd2e"/>',
        f'<circle cx="62" cy="{title_bar / 2}" r="6" fill="#27c93f"/>',
        f'<text x="{width / 2}" y="{title_bar / 2 + 4}" text-anchor="middle" '
        f'font-size="12" fill="#8b949e">agent-memory-lite — python3 agent_memory_lite.py</text>',
    ]

    y = title_bar + pad_y
    for line in lines:
        if line.startswith("$ "):
            color = "#7ee787"
        elif line.startswith("## "):
            color = "#79c0ff"
        elif line.startswith("- "):
            color = "#d2a8ff"
        else:
            color = "#e6edf3"
        parts.append(
            f'<text x="{pad_x}" y="{y}" fill="{color}" xml:space="preserve">{escape(line) or " "}</text>'
        )
        y += line_height

    parts.append("</svg>")
    OUT.write_text("\n".join(parts) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(lines)} lines, {width}x{height})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
