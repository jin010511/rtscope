"""Terminal output helpers: colour, tables, bars.

Deliberately dependency-free. Colour is disabled when the output is not a TTY,
when ``NO_COLOR`` is set, or with ``--no-color``.
"""

from __future__ import annotations

import os
import sys

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CODES = {
    "cyan": "\033[36m",
    "green": "\033[32m",
    "amber": "\033[33m",
    "red": "\033[31m",
    "magenta": "\033[35m",
    "blue": "\033[34m",
    "grey": "\033[90m",
    "white": "\033[97m",
}


def colour_enabled(stream=None, no_color: bool = False) -> bool:
    stream = stream if stream is not None else sys.stdout
    if no_color or os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM", "") == "dumb":
        return False
    try:
        return bool(stream.isatty())
    except Exception:  # pragma: no cover - exotic streams
        return False


def paint(text: str, colour: str | None, enabled: bool = True, *, bold: bool = False) -> str:
    if not enabled:
        return text
    prefix = ""
    if bold:
        prefix += BOLD
    if colour:
        prefix += CODES.get(colour, "")
    return f"{prefix}{text}{RESET}" if prefix else text


def width(text: str) -> int:
    """Display width, counting East Asian wide characters as two columns."""
    import unicodedata

    total = 0
    for char in text:
        total += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return total


def visible(text: str) -> str:
    """Drop SGR escape sequences so widths are measured on what is printed."""
    import re

    return re.sub(r"\033\[[0-9;]*m", "", text)


def pad(text: str, size: int, align: str = "l") -> str:
    gap = max(0, size - width(visible(text)))
    if align == "r":
        return " " * gap + text
    if align == "c":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


def table(
    headers: list[str],
    rows: list[list[str]],
    *,
    aligns: str | None = None,
    enabled: bool = True,
    header_colour: str = "grey",
) -> str:
    """Render a box-drawn table; ``aligns`` is one of l/r/c per column."""
    if not rows:
        return ""
    aligns = aligns or ("l" + "r" * (len(headers) - 1))
    assert len(aligns) == len(headers), "one alignment per column"
    widths = [width(h) for h in headers]
    for row in rows:
        assert len(row) == len(headers), f"row width {len(row)} != {len(headers)}"
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], width(visible(cell)))

    def rule(left: str, mid: str, right: str) -> str:
        return left + mid.join("─" * (w + 2) for w in widths) + right

    out = [rule("┌", "┬", "┐")]
    out.append(
        "│"
        + "│".join(
            " " + pad(paint(h, header_colour, enabled, bold=True), widths[i], aligns[i]) + " "
            for i, h in enumerate(headers)
        )
        + "│"
    )
    out.append(rule("├", "┼", "┤"))
    for row in rows:
        out.append(
            "│"
            + "│".join(
                " " + pad(cell, widths[i], aligns[i]) + " " for i, cell in enumerate(row)
            )
            + "│"
        )
    out.append(rule("└", "┴", "┘"))
    return "\n".join(out)


def bar(fraction: float, size: int = 22, enabled: bool = True, colour: str = "cyan") -> str:
    clamped = max(0.0, min(1.0, fraction))
    filled = int(round(clamped * size))
    body = paint("█" * filled, colour, enabled) + paint("░" * (size - filled), "grey", enabled)
    label = f"{fraction * 100:5.1f}%"
    if fraction > 1.0:
        label = paint(label, "red", enabled, bold=True)
    return f"{body} {label}"


def rule(title: str = "", enabled: bool = True, size: int = 78) -> str:
    if not title:
        return paint("─" * size, "grey", enabled)
    line = f" {title} "
    left = 3
    right = max(0, size - left - width(line))
    return (
        paint("─" * left, "grey", enabled)
        + paint(line, "white", enabled, bold=True)
        + paint("─" * right, "grey", enabled)
    )


def badge(text: str, level: str, enabled: bool = True) -> str:
    colour = {"ok": "green", "over": "amber", "miss": "red"}.get(level, "cyan")
    return paint(f" {text} ", colour, enabled, bold=True)
