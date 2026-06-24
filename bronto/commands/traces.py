"""``bronto traces`` — CLI-native trace explorer backed by ``/search``.

Spans live in the ``.traces`` logset (one dataset per service). We use the
existing search endpoint with ``from_expr = "logset = '.traces'"`` and the
standard OTel span attributes (``$span.trace_id`` etc.).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import mean
from typing import Any, Dict, List, Optional, Tuple

import typer

from bronto.client import BrontoClient
from bronto.config import load_config
from rich.table import Table

from bronto.output import (
    OutputFormat,
    console,
    print_error,
    print_info,
    print_json,
    render_table,
)


app = typer.Typer(
    help="Explore OpenTelemetry traces stored in the .traces logset.",
    no_args_is_help=True,
)

DEFAULT_TRACES_FROM_EXPR = "logset = '.traces'"

# Columns we want on every span query.
SPAN_FIELDS = [
    "$span.trace_id",
    "$span.span_id",
    "$span.parent_span_id",
    "$span.name",
    "$span.kind",
    "$span.duration_nano",
    "$span.start_time_unix_nano",
    "$span.end_time_unix_nano",
    "$span.status_code",
    "$service.name",
    "$service.namespace",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@dataclass
class Span:
    trace_id: str
    span_id: str
    parent_span_id: str
    name: str
    kind: str
    service: str
    start_ns: int
    end_ns: int
    duration_ns: int
    status: str

    @property
    def duration_ms(self) -> float:
        return self.duration_ns / 1_000_000.0

    @property
    def is_error(self) -> bool:
        return self.status.upper().endswith("ERROR")


def _int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _parse_group(raw: Any) -> tuple[str, ...]:
    """Normalise Bronto's group key (list or bracketed string) into a tuple."""
    if isinstance(raw, list):
        return tuple(str(x) for x in raw)
    if isinstance(raw, dict):
        return tuple(str(v) for v in raw.values())
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("[") and s.endswith("]"):
            s = s[1:-1]
        parts = [p.strip() for p in s.split(",")] if s else []
        return tuple(parts)
    return (str(raw),)


def _group_rows(payload: dict) -> list[dict]:
    """Pull group rows out of a Bronto aggregate response."""
    for key in ("result", "groups", "data"):
        val = payload.get(key)
        if isinstance(val, list) and val:
            return val
    return []


def _group_aggregate(
    client: BrontoClient,
    *,
    aggregate: str,
    groups: list[str],
    where: Optional[str],
    time_range: str,
    limit: int,
    from_expr: str = DEFAULT_TRACES_FROM_EXPR,
) -> dict[tuple[str, ...], float]:
    """Run ``select=<aggregate> groups=<keys>`` and return ``{group_tuple: value}``."""
    payload = _run_search(
        client,
        where=where,
        select=[aggregate],
        groups=groups,
        time_range=time_range,
        limit=limit,
        most_recent_first=False,
        from_expr=from_expr,
    )
    result: dict[tuple[str, ...], float] = {}
    for row in _group_rows(payload):
        key = _parse_group(row.get("group"))
        value = row.get(aggregate)
        try:
            result[key] = float(value) if value is not None else 0.0
        except (TypeError, ValueError):
            result[key] = 0.0
    return result


def _row_to_span(row: Dict[str, Any]) -> Span:
    start_ns = _int(row.get("$span.start_time_unix_nano"))
    end_ns = _int(row.get("$span.end_time_unix_nano"))
    duration_ns = _int(row.get("$span.duration_nano"))
    if duration_ns == 0 and end_ns > start_ns > 0:
        duration_ns = end_ns - start_ns
    if end_ns == 0 and start_ns > 0 and duration_ns > 0:
        end_ns = start_ns + duration_ns
    return Span(
        trace_id=row.get("$span.trace_id", "") or "",
        span_id=row.get("$span.span_id", "") or "",
        parent_span_id=row.get("$span.parent_span_id", "") or "",
        name=row.get("$span.name", "") or "",
        kind=(row.get("$span.kind", "") or "").replace("SPAN_KIND_", ""),
        service=row.get("$service.name", "") or "",
        start_ns=start_ns,
        end_ns=end_ns,
        duration_ns=duration_ns,
        status=row.get("$span.status_code", "") or "",
    )


def _fmt_duration_ns(ns: int) -> str:
    if ns <= 0:
        return "—"
    ms = ns / 1_000_000.0
    if ms < 1:
        return f"{ns / 1_000:.1f}µs"
    if ms < 1000:
        return f"{ms:.2f}ms"
    return f"{ms / 1000:.2f}s"


def _render_bar(
    span: Span,
    trace_start_ns: int,
    trace_end_ns: int,
    width: int = 40,
) -> str:
    total = max(trace_end_ns - trace_start_ns, 1)
    offset = max(span.start_ns - trace_start_ns, 0) if span.start_ns else 0
    length = max(span.duration_ns, 1)
    left_pad = int(offset * width / total)
    bar_len = max(1, int(length * width / total))
    right_pad = max(0, width - left_pad - bar_len)
    colour = "red" if span.is_error else "green"
    return (
        "[dim]" + "·" * left_pad + "[/]"
        + f"[{colour}]" + "█" * bar_len + f"[/{colour}]"
        + "[dim]" + "·" * right_pad + "[/]"
    )


def _run_search(
    client: BrontoClient,
    *,
    where: Optional[str],
    select: List[str],
    groups: Optional[List[str]] = None,
    time_range: str = "Last 15 minutes",
    limit: int = 500,
    most_recent_first: bool = True,
    from_expr: str = DEFAULT_TRACES_FROM_EXPR,
) -> dict:
    body: Dict[str, Any] = {
        "from_expr": from_expr,
        "time_range": time_range,
        "select": select,
        "limit": limit,
        "most_recent_first": most_recent_first,
    }
    if where:
        body["where"] = where
    if groups:
        body["groups"] = groups
    return client.post("/search", json=body)


# ---------------------------------------------------------------------------
# bronto traces services
# ---------------------------------------------------------------------------


@app.command("services")
def services(
    time_range: str = typer.Option("Last 15 minutes", "--time-range", "-t"),
    errors_only: bool = typer.Option(False, "--errors", help="Only count error spans."),
    limit: int = typer.Option(50, "--limit", "-n"),
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Aggregate spans by service and show volume + latency."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    where = "$span.status_code = 'STATUS_CODE_ERROR'" if errors_only else None

    group_keys = ["$service.name"]
    with BrontoClient(cfg) as client:
        counts = _group_aggregate(
            client,
            aggregate="count(*)",
            groups=group_keys,
            where=where,
            time_range=time_range,
            limit=limit,
        )
        avgs = _group_aggregate(
            client,
            aggregate="avg($span.duration_nano)",
            groups=group_keys,
            where=where,
            time_range=time_range,
            limit=limit,
        )
        maxes = _group_aggregate(
            client,
            aggregate="max($span.duration_nano)",
            groups=group_keys,
            where=where,
            time_range=time_range,
            limit=limit,
        )

    all_keys = set(counts) | set(avgs) | set(maxes)
    table_rows = []
    for key in all_keys:
        svc = key[0] if key else ""
        table_rows.append(
            {
                "service": svc,
                "spans": int(counts.get(key, 0)),
                "avg": _fmt_duration_ns(int(avgs.get(key, 0))),
                "max": _fmt_duration_ns(int(maxes.get(key, 0))),
            }
        )
    table_rows.sort(key=lambda r: r["spans"], reverse=True)

    if output is OutputFormat.json:
        print_json(table_rows)
        return

    title = f"Services — {time_range}" + (" (errors only)" if errors_only else "")
    render_table(
        table_rows,
        columns=["service", "spans", "avg", "max"],
        title=title,
    )


# ---------------------------------------------------------------------------
# bronto traces operations
# ---------------------------------------------------------------------------


@app.command("operations")
def operations(
    service: Optional[str] = typer.Option(
        None, "--service", "-s", help="Limit to one service (by $service.name)."
    ),
    time_range: str = typer.Option("Last 15 minutes", "--time-range", "-t"),
    errors_only: bool = typer.Option(False, "--errors"),
    limit: int = typer.Option(25, "--limit", "-n"),
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Top operations (span names) by volume, with avg/max latency."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    clauses: List[str] = []
    if service:
        clauses.append(f"$service.name = '{service}'")
    if errors_only:
        clauses.append("$span.status_code = 'STATUS_CODE_ERROR'")
    where = " AND ".join(clauses) if clauses else None

    group_keys = ["$service.name", "$span.name"]
    with BrontoClient(cfg) as client:
        counts = _group_aggregate(
            client, aggregate="count(*)", groups=group_keys, where=where,
            time_range=time_range, limit=limit,
        )
        avgs = _group_aggregate(
            client, aggregate="avg($span.duration_nano)", groups=group_keys,
            where=where, time_range=time_range, limit=limit,
        )
        maxes = _group_aggregate(
            client, aggregate="max($span.duration_nano)", groups=group_keys,
            where=where, time_range=time_range, limit=limit,
        )

    rows = []
    for key in set(counts) | set(avgs) | set(maxes):
        svc = key[0] if len(key) >= 1 else ""
        op = key[1] if len(key) >= 2 else ""
        rows.append(
            {
                "service": svc,
                "operation": op,
                "spans": int(counts.get(key, 0)),
                "avg": _fmt_duration_ns(int(avgs.get(key, 0))),
                "max": _fmt_duration_ns(int(maxes.get(key, 0))),
            }
        )
    rows.sort(key=lambda r: r["spans"], reverse=True)

    if output is OutputFormat.json:
        print_json(rows)
        return

    title = f"Operations — {time_range}" + (f" (service={service})" if service else "")
    if errors_only:
        title += " (errors only)"
    render_table(rows, columns=["service", "operation", "spans", "avg", "max"], title=title)


# ---------------------------------------------------------------------------
# bronto traces aggregate  --by <attr>  (root-span attribute breakdown)
# ---------------------------------------------------------------------------


ROOT_ONLY_CLAUSE = "NOT EXISTS $span.parent_span_id"


def _normalise_attr(attr: str) -> str:
    """Accept ``http.route`` or ``$http.route`` — return the ``$`` form."""
    attr = attr.strip()
    if not attr:
        raise typer.BadParameter("empty --by attribute")
    return attr if attr.startswith("$") else f"${attr}"


def _label_group_value(v: str) -> str:
    return v if v not in ("", "null", "None") else "<missing>"


@app.command("aggregate")
def aggregate(
    by: List[str] = typer.Option(
        ...,
        "--by",
        "-b",
        help=(
            "Attribute to group by (repeat for multiple). Use OTel keys like "
            "'$http.route', '$http.target', '$http.method', '$http.status_code'. "
            "Leading '$' is optional."
        ),
    ),
    root_only: bool = typer.Option(
        True,
        "--root-only/--all-spans",
        help=(
            "Only aggregate root spans (spans with no parent). Default on — "
            "this matches 'aggregate root-span attribute X'. Use --all-spans "
            "to aggregate every span, e.g. for client-side HTTP calls."
        ),
    ),
    service: Optional[str] = typer.Option(
        None, "--service", "-s", help="Filter by $service.name."
    ),
    kind: Optional[str] = typer.Option(
        None,
        "--kind",
        "-k",
        help="Filter by $span.kind (SERVER, CLIENT, INTERNAL, PRODUCER, CONSUMER).",
    ),
    errors_only: bool = typer.Option(False, "--errors"),
    where: Optional[str] = typer.Option(
        None, "--where", "-w", help="Extra raw WHERE clause AND'd with the rest."
    ),
    time_range: str = typer.Option("Last 15 minutes", "--time-range", "-t"),
    limit: int = typer.Option(50, "--limit", "-n"),
    include_empty: bool = typer.Option(
        False,
        "--include-empty/--hide-empty",
        help="Include rows where the group attribute is missing on the span.",
    ),
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Aggregate traces by one or more span attributes (typically of the root span).

    Examples:

    \b
      bronto traces aggregate --by '$http.route'
      bronto traces aggregate --by http.target --service frontend-proxy
      bronto traces aggregate --by http.method --by http.target
      bronto traces aggregate --by http.status_code --errors --time-range "Last 1 hour"
      bronto traces aggregate --by rpc.method --all-spans --kind SERVER
    """
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)

    group_keys = [_normalise_attr(a) for a in by]

    clauses: List[str] = []
    if root_only:
        clauses.append(ROOT_ONLY_CLAUSE)
    if service:
        clauses.append(f"$service.name = '{service}'")
    if kind:
        k = kind.strip().upper()
        if not k.startswith("SPAN_KIND_"):
            k = f"SPAN_KIND_{k}"
        clauses.append(f"$span.kind = '{k}'")
    if errors_only:
        clauses.append("$span.status_code = 'STATUS_CODE_ERROR'")
    if where:
        clauses.append(f"({where})")
    full_where = " AND ".join(clauses) if clauses else None

    # Bronto returns one aggregate per query and each query has its own top-N
    # ordering, so we deliberately over-fetch here and trim after merging.
    fetch_limit = max(limit * 5, 200)
    with BrontoClient(cfg) as client:
        counts = _group_aggregate(
            client, aggregate="count(*)", groups=group_keys,
            where=full_where, time_range=time_range, limit=fetch_limit,
        )
        avgs = _group_aggregate(
            client, aggregate="avg($span.duration_nano)", groups=group_keys,
            where=full_where, time_range=time_range, limit=fetch_limit,
        )
        maxes = _group_aggregate(
            client, aggregate="max($span.duration_nano)", groups=group_keys,
            where=full_where, time_range=time_range, limit=fetch_limit,
        )
        errors: dict[tuple[str, ...], float] = {}
        if not errors_only:
            err_where = " AND ".join(
                clauses + ["$span.status_code = 'STATUS_CODE_ERROR'"]
            )
            errors = _group_aggregate(
                client, aggregate="count(*)", groups=group_keys,
                where=err_where, time_range=time_range, limit=fetch_limit,
            )

    # Counts is the ranking ground truth; iterate it only.
    rows = []
    dropped_empty = 0
    for key, count_val in counts.items():
        values = list(key) + [""] * max(0, len(group_keys) - len(key))
        has_missing = any(v in ("", "null", "None") for v in values[: len(group_keys)])
        if has_missing and not include_empty:
            dropped_empty += 1
            continue
        row: Dict[str, Any] = {}
        for attr, val in zip(group_keys, values[: len(group_keys)]):
            row[attr.lstrip("$")] = _label_group_value(val)
        n = int(count_val)
        err_n = int(errors.get(key, 0)) if errors else 0
        row["spans"] = n
        row["errors"] = err_n
        row["err%"] = f"{(err_n / n * 100):.1f}" if n > 0 and errors else ""
        row["avg"] = _fmt_duration_ns(int(avgs.get(key, 0)))
        row["max"] = _fmt_duration_ns(int(maxes.get(key, 0)))
        rows.append(row)
    rows.sort(key=lambda r: r["spans"], reverse=True)
    rows = rows[:limit]

    if output is OutputFormat.json:
        print_json(rows)
        return

    scope = "root spans" if root_only else "all spans"
    bits = [f"{scope}", time_range]
    if service:
        bits.append(f"service={service}")
    if kind:
        bits.append(f"kind={kind}")
    if errors_only:
        bits.append("errors only")
    title = f"Traces by {', '.join(a.lstrip('$') for a in group_keys)} — " + " · ".join(bits)

    cols = [a.lstrip("$") for a in group_keys] + ["spans", "errors", "err%", "avg", "max"]
    if errors_only or not errors:
        cols = [c for c in cols if c not in ("errors", "err%")]
    render_table(rows, columns=cols, title=title)

    if not rows and root_only and dropped_empty > 0:
        print_info(
            f"All {dropped_empty} root-span groups had empty value(s) for "
            f"{', '.join(group_keys)}. Root spans often live on ingress/proxy "
            "services that don't carry app-level attributes. Try: "
            "[bold]--all-spans --kind server --service <name>[/] "
            "for a per-endpoint view of a specific service."
        )


# ---------------------------------------------------------------------------
# bronto traces list
# ---------------------------------------------------------------------------


@app.command("list")
def list_traces(
    service: Optional[str] = typer.Option(None, "--service", "-s"),
    operation: Optional[str] = typer.Option(None, "--operation", help="Filter by $span.name."),
    min_duration_ms: Optional[float] = typer.Option(
        None, "--min-duration-ms", help="Only spans longer than this."
    ),
    errors_only: bool = typer.Option(False, "--errors"),
    time_range: str = typer.Option("Last 15 minutes", "--time-range", "-t"),
    limit: int = typer.Option(50, "--limit", "-n"),
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """List recent spans. Useful for finding a trace_id to drill into with ``show``."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    clauses: List[str] = []
    if service:
        clauses.append(f"$service.name = '{service}'")
    if operation:
        clauses.append(f"$span.name = '{operation}'")
    if min_duration_ms is not None:
        clauses.append(f"$span.duration_nano > {int(min_duration_ms * 1_000_000)}")
    if errors_only:
        clauses.append("$span.status_code = 'STATUS_CODE_ERROR'")
    where = " AND ".join(clauses) if clauses else None

    with BrontoClient(cfg) as client:
        payload = _run_search(
            client,
            where=where,
            select=["@time", *SPAN_FIELDS],
            time_range=time_range,
            limit=limit,
            most_recent_first=True,
        )

    if output is OutputFormat.json:
        print_json(payload)
        return

    rows_raw = payload.get("result") or payload.get("events") or []
    rows = []
    for r in rows_raw:
        span = _row_to_span(r)
        rows.append(
            {
                "@time": r.get("@time", ""),
                "service": span.service,
                "operation": span.name,
                "duration": _fmt_duration_ns(span.duration_ns),
                "status": span.status.replace("STATUS_CODE_", ""),
                "trace_id": span.trace_id,
                "span_id": span.span_id,
            }
        )
    render_table(
        rows,
        columns=["@time", "service", "operation", "duration", "status", "trace_id"],
        title=f"Spans ({len(rows)}) — {time_range}",
    )


# ---------------------------------------------------------------------------
# bronto traces show <trace_id>
# ---------------------------------------------------------------------------


@app.command("show")
def show_trace(
    trace_id: str = typer.Argument(..., help="The $span.trace_id to reconstruct."),
    time_range: str = typer.Option("Last 1 hour", "--time-range", "-t"),
    limit: int = typer.Option(500, "--limit", "-n"),
    width: int = typer.Option(40, "--bar-width", help="Width of the waterfall bars."),
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Reconstruct a full trace and render a terminal waterfall."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)

    with BrontoClient(cfg) as client:
        payload = _run_search(
            client,
            where=f"$span.trace_id = '{trace_id}'",
            select=["@time", *SPAN_FIELDS],
            time_range=time_range,
            limit=limit,
            most_recent_first=False,
        )

    if output is OutputFormat.json:
        print_json(payload)
        return

    rows = payload.get("result") or payload.get("events") or []
    spans = [_row_to_span(r) for r in rows]
    if not spans:
        print_error(
            f"No spans found for trace_id={trace_id} within {time_range!r}. "
            "Try a wider --time-range."
        )
        raise typer.Exit(code=1)

    # Build parent→children map.
    children: Dict[str, List[Span]] = {}
    by_id: Dict[str, Span] = {s.span_id: s for s in spans if s.span_id}
    for s in spans:
        children.setdefault(s.parent_span_id, []).append(s)
    for group in children.values():
        group.sort(key=lambda x: (x.start_ns, x.duration_ns))

    # Roots: spans whose parent is missing from this batch.
    roots = [s for s in spans if s.parent_span_id not in by_id]
    if not roots:
        roots = [min(spans, key=lambda s: s.start_ns)]

    trace_start = min((s.start_ns for s in spans if s.start_ns), default=0)
    trace_end = max((s.end_ns for s in spans if s.end_ns), default=trace_start)
    total_ns = max(trace_end - trace_start, max((s.duration_ns for s in spans), default=1))

    console.rule(f"[bold]trace {trace_id}[/]")
    print_info(
        f"{len(spans)} span(s) across {len({s.service for s in spans})} service(s), "
        f"total {_fmt_duration_ns(total_ns)}"
    )
    console.print()

    # Iterative DFS so deep traces don't hit recursion limits.
    stack: List[tuple[Span, int, bool]] = []
    for root in reversed(roots):
        stack.append((root, 0, True))

    max_name_len = max(len(s.service) + len(s.name) for s in spans) + 4
    name_col_width = min(max_name_len, 70)

    while stack:
        span, depth, _is_last = stack.pop()
        indent = "  " * depth
        label = f"{span.service}[dim]/[/]{span.name}"
        label_plain = f"{span.service}/{span.name}"
        pad = max(1, name_col_width - len(indent) - len(label_plain))
        bar = _render_bar(span, trace_start, trace_end, width=width)
        status_part = ""
        if span.is_error:
            status_part = " [red]ERROR[/]"
        elif span.status and not span.status.endswith("UNSET"):
            status_part = f" [dim]{span.status.replace('STATUS_CODE_', '')}[/]"
        console.print(
            f"{indent}{label}{' ' * pad}{bar} "
            f"[bold]{_fmt_duration_ns(span.duration_ns)}[/]"
            f"{status_part}"
        )
        # push children (reverse so first child comes off stack first)
        kids = children.get(span.span_id, [])
        for child in reversed(kids):
            stack.append((child, depth + 1, False))

    console.print()


# ---------------------------------------------------------------------------
# bronto traces shape  — aggregated waterfall across many similar traces
# ---------------------------------------------------------------------------


# Identity of a node in the aggregated trace tree.
# Tuple of (service, span.name) pairs walking up from the span to the root.
Identity = Tuple[Tuple[str, str], ...]


@dataclass
class ShapeBucket:
    """Aggregated stats for all spans sharing the same identity (path from root)."""

    identity: Identity
    parent: Optional[Identity]
    service: str
    name: str
    offsets_ns: List[int] = field(default_factory=list)
    durations_ns: List[int] = field(default_factory=list)
    trace_ids: set = field(default_factory=set)
    errors: int = 0

    def add(self, trace_id: str, offset_ns: int, duration_ns: int, is_error: bool) -> None:
        self.offsets_ns.append(max(offset_ns, 0))
        self.durations_ns.append(max(duration_ns, 0))
        self.trace_ids.add(trace_id)
        if is_error:
            self.errors += 1

    @property
    def n_samples(self) -> int:
        return len(self.offsets_ns)

    @property
    def n_traces(self) -> int:
        return len(self.trace_ids)

    @property
    def avg_offset(self) -> int:
        return int(mean(self.offsets_ns)) if self.offsets_ns else 0

    @property
    def avg_duration(self) -> int:
        return int(mean(self.durations_ns)) if self.durations_ns else 0

    @property
    def min_offset(self) -> int:
        return min(self.offsets_ns) if self.offsets_ns else 0

    @property
    def max_end(self) -> int:
        if not self.offsets_ns:
            return 0
        return max(o + d for o, d in zip(self.offsets_ns, self.durations_ns))


def _span_identity(
    span: Span, by_id: Dict[str, Span], *, cache: Dict[str, Identity]
) -> Identity:
    """Build the (service, name) path from root down to *span* in this trace."""
    if span.span_id in cache:
        return cache[span.span_id]
    parent = by_id.get(span.parent_span_id)
    if parent is None or parent.span_id == span.span_id:
        ident: Identity = ((span.service, span.name),)
    else:
        parent_ident = _span_identity(parent, by_id, cache=cache)
        ident = parent_ident + ((span.service, span.name),)
    cache[span.span_id] = ident
    return ident


def _find_sample_trace_ids(
    client: BrontoClient,
    *,
    service: Optional[str],
    operation: Optional[str],
    where: Optional[str],
    errors_only: bool,
    min_duration_ms: Optional[float],
    entry_only: bool,
    time_range: str,
    sample: int,
) -> List[str]:
    """Query for matching entry/root spans; return deduplicated trace_ids."""
    clauses: List[str] = []
    if entry_only:
        # SERVER-kind spans are the entry point of a service — matches the
        # natural "APM endpoint" mental model better than strict roots.
        clauses.append("$span.kind = 'SPAN_KIND_SERVER'")
    if service:
        clauses.append(f"$service.name = '{service}'")
    if operation:
        clauses.append(f"$span.name = '{operation}'")
    if errors_only:
        clauses.append("$span.status_code = 'STATUS_CODE_ERROR'")
    if min_duration_ms is not None:
        clauses.append(f"$span.duration_nano > {int(min_duration_ms * 1_000_000)}")
    if where:
        clauses.append(f"({where})")
    full_where = " AND ".join(clauses) if clauses else None

    payload = _run_search(
        client,
        where=full_where,
        select=["$span.trace_id"],
        time_range=time_range,
        limit=max(sample * 3, 30),
        most_recent_first=True,
    )
    seen: set = set()
    result: List[str] = []
    for row in payload.get("result") or []:
        tid = row.get("$span.trace_id") or ""
        if tid and tid not in seen:
            seen.add(tid)
            result.append(tid)
        if len(result) >= sample:
            break
    return result


def _fetch_spans_for_traces(
    client: BrontoClient,
    trace_ids: List[str],
    *,
    time_range: str,
    batch_size: int = 15,
) -> List[Span]:
    """Batch-fetch all spans for a list of trace_ids using OR-chained queries.

    Bronto doesn't accept ``IN (...)`` on the search endpoint (returns 500), so
    we chain a few OR terms per request.
    """
    all_spans: List[Span] = []
    for i in range(0, len(trace_ids), batch_size):
        batch = trace_ids[i : i + batch_size]
        where = " OR ".join(f"$span.trace_id = '{t}'" for t in batch)
        payload = _run_search(
            client,
            where=where,
            select=SPAN_FIELDS,
            time_range=time_range,
            limit=5000,
            most_recent_first=False,
        )
        for row in payload.get("result") or []:
            all_spans.append(_row_to_span(row))
    return all_spans


def _render_shape_bar(
    bucket: ShapeBucket,
    trace_span_ns: int,
    width: int,
) -> str:
    """Render an aggregated bar: min-max offset band + avg bar."""
    if trace_span_ns <= 0:
        trace_span_ns = 1
    avg_offset = bucket.avg_offset
    avg_dur = bucket.avg_duration

    min_off = bucket.min_offset
    max_end = bucket.max_end
    min_off = max(min_off, 0)
    max_end = max(max_end, min_off + 1)

    avg_left = int(avg_offset * width / trace_span_ns)
    avg_len = max(1, int(avg_dur * width / trace_span_ns))
    avg_right = avg_left + avg_len

    band_left = int(min_off * width / trace_span_ns)
    band_right = max(band_left + 1, int(max_end * width / trace_span_ns))
    band_left = min(band_left, width - 1)
    band_right = min(band_right, width)

    colour = "red" if bucket.errors > 0 else "green"
    cells: List[str] = []
    for i in range(width):
        in_avg = avg_left <= i < avg_right
        in_band = band_left <= i < band_right
        if in_avg:
            cells.append(f"[{colour}]█[/{colour}]")
        elif in_band:
            cells.append("[dim cyan]▒[/]")
        else:
            cells.append("[dim]·[/]")
    return "".join(cells)


@app.command("shape")
def shape(
    service: Optional[str] = typer.Option(
        None, "--service", "-s", help="Filter entry span by $service.name."
    ),
    operation: Optional[str] = typer.Option(
        None, "--operation", help="Filter entry span by $span.name."
    ),
    where: Optional[str] = typer.Option(
        None, "--where", "-w", help="Extra raw WHERE clause on the entry span."
    ),
    errors_only: bool = typer.Option(False, "--errors", help="Only traces whose entry span is an error."),
    min_duration_ms: Optional[float] = typer.Option(
        None, "--min-duration-ms", help="Only entry spans longer than this."
    ),
    entry_only: bool = typer.Option(
        True,
        "--entry/--any-span",
        help=(
            "When picking trace_ids, restrict the matching span to SERVER-kind "
            "entry spans (default). Use --any-span to match any span kind."
        ),
    ),
    sample: int = typer.Option(
        30, "--sample", "-N", help="How many traces to aggregate. Higher = more accurate, slower."
    ),
    time_range: str = typer.Option("Last 1 hour", "--time-range", "-t"),
    width: int = typer.Option(50, "--bar-width", help="Width of the waterfall bars."),
    min_traces: int = typer.Option(
        1, "--min-traces", help="Hide nodes that appear in fewer than N sampled traces."
    ),
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Aggregated waterfall — the "typical shape" of matching traces.

    Picks a sample of traces that match your filter (by default: SERVER-kind
    entry spans of one service/operation), fetches every span across all of
    them, aligns each trace at its root's start time, then groups spans by
    their (service, span.name) path and renders a single waterfall showing
    the *average* position/duration with a cyan band for the min/max spread
    across samples.

    Examples:

    \b
      bronto traces shape --service frontend --operation "GET /api/checkout"
      bronto traces shape --service product-catalog \\
          --operation "oteldemo.ProductCatalogService/GetProduct" --sample 50
      bronto traces shape --service cart --errors --sample 20
    """
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)

    with BrontoClient(cfg) as client:
        console.print("[dim]finding matching traces…[/]")
        trace_ids = _find_sample_trace_ids(
            client,
            service=service,
            operation=operation,
            where=where,
            errors_only=errors_only,
            min_duration_ms=min_duration_ms,
            entry_only=entry_only,
            time_range=time_range,
            sample=sample,
        )
        if not trace_ids:
            print_error(
                "No matching traces found. Try a wider --time-range, a different "
                "--service/--operation, or --any-span."
            )
            raise typer.Exit(code=1)

        console.print(f"[dim]fetching spans for {len(trace_ids)} traces…[/]")
        all_spans = _fetch_spans_for_traces(client, trace_ids, time_range=time_range)

    if not all_spans:
        print_error("Matched traces had no spans in the time window. Widen --time-range.")
        raise typer.Exit(code=1)

    # Group spans by trace, then aggregate into ShapeBuckets keyed by identity.
    by_trace: Dict[str, List[Span]] = {}
    for s in all_spans:
        by_trace.setdefault(s.trace_id, []).append(s)

    # Re-root per trace at the *matched entry span* (not the true trace root).
    # That way the aggregated waterfall shows the subtree under, e.g., the
    # matched HTTP route — not everything upstream of it.
    def _matches_entry(sp: Span) -> bool:
        if entry_only and sp.kind != "SERVER":
            return False
        if service and sp.service != service:
            return False
        if operation and sp.name != operation:
            return False
        if errors_only and not sp.is_error:
            return False
        if min_duration_ms is not None and sp.duration_ns < int(min_duration_ms * 1_000_000):
            return False
        return True

    any_filter_active = bool(service or operation or errors_only or (min_duration_ms is not None) or entry_only)

    buckets: Dict[Identity, ShapeBucket] = {}

    for trace_id, spans in by_trace.items():
        by_id: Dict[str, Span] = {s.span_id: s for s in spans if s.span_id}

        # Pick the re-root anchor: earliest span in this trace that matches the
        # filter; fall back to true trace root if no match (or no filter).
        anchor: Optional[Span] = None
        if any_filter_active:
            matches = [s for s in spans if _matches_entry(s)]
            if matches:
                anchor = min(matches, key=lambda x: x.start_ns)
        if anchor is None:
            roots = [s for s in spans if s.parent_span_id not in by_id]
            anchor = min(roots or spans, key=lambda x: x.start_ns)

        # Collect the subtree rooted at `anchor` (BFS over by_id).
        subtree: List[Span] = []
        queue: List[Span] = [anchor]
        seen_ids: set = set()
        while queue:
            cur = queue.pop()
            if cur.span_id in seen_ids:
                continue
            seen_ids.add(cur.span_id)
            subtree.append(cur)
            for child in spans:
                if child.parent_span_id == cur.span_id:
                    queue.append(child)

        t0 = anchor.start_ns

        cache: Dict[str, Identity] = {}
        # Build identities *relative to anchor*: the anchor becomes the root
        # identity (parent=None); identities walk down from it.
        local_by_id = {s.span_id: s for s in subtree}
        # Temporarily blank out anchor's parent lookup so identity tuples start at anchor.
        original_parent = anchor.parent_span_id
        anchor.parent_span_id = ""
        try:
            for s in subtree:
                ident = _span_identity(s, local_by_id, cache=cache)
                parent_ident: Optional[Identity] = ident[:-1] if len(ident) > 1 else None
                bucket = buckets.get(ident)
                if bucket is None:
                    bucket = ShapeBucket(
                        identity=ident,
                        parent=parent_ident,
                        service=s.service,
                        name=s.name,
                    )
                    buckets[ident] = bucket
                offset = s.start_ns - t0 if s.start_ns else 0
                bucket.add(trace_id, offset, s.duration_ns, s.is_error)
        finally:
            anchor.parent_span_id = original_parent

    # Drop buckets that appear in too few sampled traces.
    visible: Dict[Identity, ShapeBucket] = {
        ident: b for ident, b in buckets.items() if b.n_traces >= min_traces
    }

    if output is OutputFormat.json:
        print_json(
            [
                {
                    "service": b.service,
                    "name": b.name,
                    "depth": len(b.identity) - 1,
                    "parent": list(b.parent[-1]) if b.parent else None,
                    "samples": b.n_samples,
                    "traces": b.n_traces,
                    "avg_offset_ns": b.avg_offset,
                    "avg_duration_ns": b.avg_duration,
                    "min_offset_ns": b.min_offset,
                    "max_end_ns": b.max_end,
                    "errors": b.errors,
                }
                for b in sorted(visible.values(), key=lambda x: (len(x.identity), x.avg_offset))
            ]
        )
        return

    if not visible:
        print_error(
            f"All aggregated nodes appeared in fewer than {min_traces} traces. "
            "Try --min-traces 1 or a bigger --sample."
        )
        raise typer.Exit(code=1)

    # Build children index keyed by identity; sort siblings by avg offset.
    children: Dict[Optional[Identity], List[ShapeBucket]] = {}
    for b in visible.values():
        children.setdefault(b.parent, []).append(b)
    for group in children.values():
        group.sort(key=lambda x: (x.avg_offset, -x.avg_duration))

    # Time axis: max avg end across all visible buckets (sensible default).
    axis_end = max((b.avg_offset + b.avg_duration for b in visible.values()), default=1)
    axis_end = max(axis_end, max((b.max_end for b in visible.values()), default=1))
    axis_end = max(axis_end, 1)

    total_samples = len(all_spans)
    n_traces_used = len(by_trace)

    filters: List[str] = [time_range, f"sample={n_traces_used}"]
    if service:
        filters.append(f"service={service}")
    if operation:
        filters.append(f"op={operation}")
    if errors_only:
        filters.append("errors only")
    console.rule("[bold]aggregated waterfall[/]")
    print_info(
        f"{n_traces_used} trace(s), {total_samples} span(s) · "
        f"axis 0 → {_fmt_duration_ns(axis_end)} · "
        + " · ".join(filters)
    )
    console.print(
        "[dim]legend:[/] [green]█[/] avg position · "
        "[dim cyan]▒[/] min/max spread · [dim]·[/] before/after"
    )

    roots_list = children.get(None, [])
    if not roots_list:
        min_depth = min(len(b.identity) for b in visible.values())
        roots_list = [b for b in visible.values() if len(b.identity) == min_depth]
        roots_list.sort(key=lambda x: x.avg_offset)

    # Build flat display rows via DFS (depth-prefix so siblings stay ordered).
    display_rows: List[tuple[ShapeBucket, int]] = []
    stack: List[tuple[ShapeBucket, int]] = [(b, 0) for b in reversed(roots_list)]
    while stack:
        bucket, depth = stack.pop()
        display_rows.append((bucket, depth))
        kids = children.get(bucket.identity, [])
        for k in reversed(kids):
            stack.append((k, depth + 1))

    any_errors = any(b.errors for b in visible.values())
    # Reserved: bar + avg(9) + @offset(9) + n(7) [+ err(4)] + paddings
    reserved = width + 9 + 9 + 7 + (4 if any_errors else 0) + 10
    name_col_width = max(16, min(60, console.width - reserved))

    table = Table(
        show_header=True,
        header_style="bold",
        box=None,
        padding=(0, 1),
        pad_edge=False,
        expand=False,
    )
    table.add_column("span", no_wrap=True, overflow="ellipsis", width=name_col_width)
    table.add_column("waterfall", no_wrap=True, width=width)
    table.add_column("avg", justify="right", no_wrap=True, width=9)
    table.add_column("@offset", justify="right", no_wrap=True, width=9, style="dim")
    table.add_column("n", justify="right", no_wrap=True, width=7, style="dim")
    if any_errors:
        table.add_column("err", justify="right", no_wrap=True, width=4)

    for bucket, depth in display_rows:
        indent = "  " * depth
        label = f"{indent}{bucket.service}[dim]/[/]{bucket.name}"
        bar = _render_shape_bar(bucket, axis_end, width)
        presence = (
            f"{bucket.n_traces}/{n_traces_used}"
            if bucket.n_traces < n_traces_used
            else f"{bucket.n_traces}"
        )
        cells: List[Any] = [
            label,
            bar,
            f"[bold]{_fmt_duration_ns(bucket.avg_duration)}[/]",
            _fmt_duration_ns(bucket.avg_offset),
            presence,
        ]
        if any_errors:
            cells.append(f"[red]{bucket.errors}[/]" if bucket.errors else "")
        table.add_row(*cells)

    console.print(table)
