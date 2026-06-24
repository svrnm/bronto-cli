"""Output rendering helpers. Everything human-facing goes through here."""

from __future__ import annotations

import json
import sys
from enum import Enum
from typing import Any, Iterable, Optional, Sequence

from rich.console import Console
from rich.json import JSON as RichJSON
from rich.table import Table

console = Console()
err_console = Console(stderr=True)


class OutputFormat(str, Enum):
    """How a command should render its result."""

    table = "table"
    json = "json"
    raw = "raw"
    ndjson = "ndjson"


# ---------------------------------------------------------------------------
# Low-level renderers
# ---------------------------------------------------------------------------


def print_json(data: Any) -> None:
    """Pretty-print JSON to stdout, respecting piped output."""
    if sys.stdout.isatty():
        console.print(RichJSON.from_data(data))
    else:
        sys.stdout.write(json.dumps(data, indent=2, default=str))
        sys.stdout.write("\n")


def print_ndjson(items: Iterable[Any]) -> None:
    for item in items:
        sys.stdout.write(json.dumps(item, default=str))
        sys.stdout.write("\n")


def print_error(message: str) -> None:
    err_console.print(f"[bold red]error:[/] {message}")


def print_info(message: str) -> None:
    err_console.print(f"[dim]{message}[/]")


# ---------------------------------------------------------------------------
# Table helpers
# ---------------------------------------------------------------------------


def _stringify(value: Any, *, max_len: int = 120) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        text = json.dumps(value, default=str, ensure_ascii=False)
    else:
        text = str(value)
    text = text.replace("\n", " ").replace("\r", " ")
    if max_len and len(text) > max_len:
        return text[: max_len - 1] + "…"
    return text


def render_table(
    rows: Sequence[dict],
    columns: Optional[Sequence[str]] = None,
    *,
    title: Optional[str] = None,
    max_col_len: int = 120,
) -> None:
    """Render a list of dicts as a rich table."""
    if not rows:
        print_info("(no rows)")
        return

    if columns is None:
        seen: list[str] = []
        for row in rows:
            for key in row.keys():
                if key not in seen:
                    seen.append(key)
        columns = seen

    table = Table(title=title, show_lines=False, header_style="bold cyan")
    for col in columns:
        table.add_column(col, overflow="fold")
    for row in rows:
        table.add_row(*(_stringify(row.get(col), max_len=max_col_len) for col in columns))
    console.print(table)


# ---------------------------------------------------------------------------
# Event / result flatteners (shared by search & context)
# ---------------------------------------------------------------------------


def flatten_event(event: dict) -> dict:
    """Best-effort flattening of a Bronto event into a single-level dict.

    Handles both ``events`` (POST search) and ``result`` (GET search) shapes.
    """
    out: dict[str, Any] = {}
    for key in ("@time", "@raw", "@status", "@origin", "@sequence", "@context"):
        if key in event:
            out[key] = event[key]

    meta = event.get("metadata")
    if isinstance(meta, dict):
        for mk in ("timestamp", "sequence", "logId", "service_id", "origin"):
            if mk in meta and mk not in out:
                out[mk] = meta[mk]
        selected = meta.get("selectedKeys")
        if isinstance(selected, dict):
            for k, v in selected.items():
                out.setdefault(k, v)

    kvs = event.get("message_kvs")
    if isinstance(kvs, dict):
        for k, v in kvs.items():
            out.setdefault(k, v)

    attrs = event.get("attributes")
    if isinstance(attrs, dict):
        for k, v in attrs.items():
            out.setdefault(k, v)

    for k, v in event.items():
        if k in ("metadata", "message_kvs", "attributes", "links"):
            continue
        out.setdefault(k, v)

    return out
