"""Structured Markdown-to-GTK4 renderer (prose, code blocks, and tables)."""

from __future__ import annotations

import html
import re

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_BOLD_SPAN_RE = re.compile(r"\*\*([^\n*]+)\*\*")
_HEADING_RE = re.compile(r"^#{1,4}\s+(.+)$")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.+)$")


def _format_inline(text: str, *, allow_bold: bool) -> str:
    """Escape text, isolate `code` spans, and apply **bold** only outside code."""
    escaped = html.escape(text, quote=False)
    parts = _CODE_SPAN_RE.split(escaped)
    out: list[str] = []
    for i, part in enumerate(parts):
        if i % 2 == 1:
            out.append(f"<tt>{part}</tt>")
        elif allow_bold:
            out.append(_BOLD_SPAN_RE.sub(r"<b>\1</b>", part))
        else:
            out.append(_BOLD_SPAN_RE.sub(r"\1", part))
    return "".join(out)


def _to_safe_pango(text: str) -> str:
    """Convert markdown prose (headings, bullets, **bold**, `code`) to escaped Pango."""
    lines_out: list[str] = []
    for raw_line in text.splitlines():
        h_match = _HEADING_RE.match(raw_line)
        if h_match:
            inner = _format_inline(h_match.group(1), allow_bold=False)
            lines_out.append(f"<b>{inner}</b>")
            continue
        b_match = _BULLET_RE.match(raw_line)
        prefix = "  •  " if b_match else ""
        content = b_match.group(1) if b_match else raw_line
        lines_out.append(f"{prefix}{_format_inline(content, allow_bold=True)}")
    return "\n".join(lines_out)


def _set_safe_markup(label: Gtk.Label, raw_text: str) -> None:
    """Apply Pango markup to label, falling back to plain text on GLib.Error."""
    try:
        label.set_markup(_to_safe_pango(raw_text))
    except GLib.Error:
        label.set_text(raw_text)


def _is_table_sep(line: str) -> bool:
    stripped = line.strip()
    if "|" not in stripped:
        return False
    cleaned = stripped.strip("|").replace("|", "").replace("-", "").replace(":", "").strip()
    return cleaned == "" and "-" in stripped


def _parse_table_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _populate_structured_body(container: Gtk.Box, text: str) -> None:
    """Render prose, fenced code blocks, and markdown tables as structured GTK4 widgets."""
    lines = text.splitlines()
    idx = 0
    prose_buf: list[str] = []

    def _flush_prose() -> None:
        if not prose_buf:
            return
        chunk = "\n".join(prose_buf).strip("\n")
        prose_buf.clear()
        if not chunk:
            return
        lbl = Gtk.Label(xalign=0)
        lbl.set_wrap(True)
        lbl.set_wrap_mode(2)
        lbl.set_selectable(True)
        lbl.set_max_width_chars(52)
        _set_safe_markup(lbl, chunk)
        container.append(lbl)

    while idx < len(lines):
        line = lines[idx]
        if line.strip().startswith("```"):
            _flush_prose()
            idx += 1
            code_lines: list[str] = []
            while idx < len(lines) and not lines[idx].strip().startswith("```"):
                code_lines.append(lines[idx])
                idx += 1
            if idx < len(lines):
                idx += 1
            code_lbl = Gtk.Label(label="\n".join(code_lines), xalign=0)
            code_lbl.set_wrap(True)
            code_lbl.set_wrap_mode(2)
            code_lbl.set_selectable(True)
            code_lbl.set_max_width_chars(52)
            code_lbl.add_css_class("mini-ai-code-block")
            container.append(code_lbl)
            continue

        if "|" in line and idx + 1 < len(lines) and _is_table_sep(lines[idx + 1]):
            _flush_prose()
            headers = _parse_table_row(line)
            idx += 2
            rows: list[list[str]] = []
            while idx < len(lines) and "|" in lines[idx] and lines[idx].strip():
                rows.append(_parse_table_row(lines[idx]))
                idx += 1

            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            card.add_css_class("mini-ai-table-card")
            grid = Gtk.Grid(column_spacing=12, row_spacing=6)
            for col_i, h_text in enumerate(headers):
                hlbl = Gtk.Label(xalign=0)
                hlbl.set_wrap(True)
                hlbl.set_wrap_mode(2)
                hlbl.set_selectable(True)
                hlbl.set_max_width_chars(18)
                hlbl.add_css_class("mini-ai-table-header")
                _set_safe_markup(hlbl, h_text)
                grid.attach(hlbl, col_i, 0, 1, 1)
            for row_i, row_cells in enumerate(rows, start=1):
                for col_i in range(len(headers)):
                    cell_text = row_cells[col_i] if col_i < len(row_cells) else ""
                    clbl = Gtk.Label(xalign=0, yalign=0)
                    clbl.set_wrap(True)
                    clbl.set_wrap_mode(2)
                    clbl.set_selectable(True)
                    clbl.set_max_width_chars(24)
                    clbl.add_css_class("mini-ai-table-cell")
                    _set_safe_markup(clbl, cell_text)
                    grid.attach(clbl, col_i, row_i, 1, 1)
            card.append(grid)
            container.append(card)
            continue

        prose_buf.append(line)
        idx += 1

    _flush_prose()
