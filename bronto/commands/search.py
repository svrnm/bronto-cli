"""``bronto search`` — execute queries against the Bronto search API."""

from __future__ import annotations

import time
from typing import List, Optional

import typer

from bronto.client import BrontoClient
from bronto.config import load_config
from bronto.output import (
    OutputFormat,
    console,
    flatten_event,
    print_error,
    print_info,
    print_json,
    print_ndjson,
    render_table,
)


app = typer.Typer(
    help="Execute queries against the Bronto /search endpoint.",
    no_args_is_help=True,
)


def _build_search_body(
    *,
    from_ids: List[str],
    from_expr: Optional[str],
    time_range: Optional[str],
    from_ts: Optional[int],
    to_ts: Optional[int],
    where: Optional[str],
    select: List[str],
    groups: List[str],
    limit: Optional[int],
    num_of_slices: Optional[int],
    most_recent_first: Optional[bool],
    order_by: Optional[str],
    explain_only: Optional[bool],
    async_enabled: Optional[bool],
) -> dict:
    body: dict = {}
    if from_ids:
        body["from"] = from_ids
    if from_expr:
        body["from_expr"] = from_expr
    if time_range:
        body["time_range"] = time_range
    if from_ts is not None:
        body["from_ts"] = from_ts
    if to_ts is not None:
        body["to_ts"] = to_ts
    if where:
        body["where"] = where
    if select:
        body["select"] = select
    if groups:
        body["groups"] = groups
    if limit is not None:
        body["limit"] = limit
    if num_of_slices is not None:
        body["num_of_slices"] = num_of_slices
    if most_recent_first is not None:
        body["most_recent_first"] = most_recent_first
    if order_by:
        body["order_by"] = order_by
    if explain_only:
        body["explain_only"] = True
    if async_enabled:
        body["async_enabled"] = True
    return body


def _render_search(payload: dict, output: OutputFormat) -> None:
    if output is OutputFormat.json:
        print_json(payload)
        return

    explain = payload.get("explain") or {}
    exec_ms = explain.get("Execution time (millis)") if isinstance(explain, dict) else None
    if exec_ms:
        print_info(f"Execution time: {exec_ms} ms")

    if payload.get("groups"):
        groups = payload["groups"]
        rows = []
        for g in groups:
            row = {}
            if isinstance(g.get("group"), dict):
                row.update(g["group"])
            elif "group" in g:
                row["group"] = g["group"]
            for k, v in g.items():
                if k != "group":
                    row[k] = v
            rows.append(row)
        if output is OutputFormat.ndjson:
            print_ndjson(rows)
        else:
            render_table(rows, title="Groups")
        return

    totals = payload.get("totals")
    if totals and not payload.get("events") and not payload.get("result"):
        if output is OutputFormat.ndjson:
            print_ndjson([totals] if isinstance(totals, dict) else list(totals))
        else:
            if isinstance(totals, dict):
                render_table([totals], title="Aggregate")
            else:
                print_json(totals)
        return

    events = payload.get("events") or payload.get("result") or []
    if not events:
        print_info("No events returned.")
        return

    flattened = [flatten_event(e) for e in events]

    if output is OutputFormat.ndjson:
        print_ndjson(flattened)
        return

    if output is OutputFormat.raw:
        for ev in flattened:
            raw = ev.get("@raw")
            if raw is None:
                raw = ev
            console.print(raw)
        return

    priority = ["@time", "@status", "@raw"]
    seen: List[str] = []
    for ev in flattened:
        for k in ev.keys():
            if k not in seen:
                seen.append(k)
    columns = [c for c in priority if c in seen] + [c for c in seen if c not in priority]
    columns = columns[:8]
    render_table(flattened, columns=columns, title=f"Events ({len(flattened)})")


@app.command("run")
def run(
    where: Optional[str] = typer.Option(
        None,
        "--where",
        "-w",
        help="Query filter expression, e.g. \"http.response.status_code='500'\".",
    ),
    from_id: List[str] = typer.Option(
        [],
        "--from-id",
        help="Log/dataset UUID to search. Repeat for multiple.",
    ),
    from_expr: Optional[str] = typer.Option(
        None,
        "--from-expr",
        help="Log selector expression, e.g. \"log_id = '<uuid>'\". Defaults to $BRONTO_FROM_EXPR.",
    ),
    time_range: Optional[str] = typer.Option(
        "Last 15 minutes",
        "--time-range",
        "-t",
        help="Relative time range, e.g. 'Last 1 hour' or 'Last 10 seconds'.",
    ),
    from_ts: Optional[int] = typer.Option(
        None, "--from-ts", help="Absolute start time (unix ms). Use with --to-ts."
    ),
    to_ts: Optional[int] = typer.Option(
        None, "--to-ts", help="Absolute end time (unix ms). Use with --from-ts."
    ),
    select: List[str] = typer.Option(
        [],
        "--select",
        "-s",
        help="Field to select (repeatable). Defaults to @time and @raw for event queries.",
    ),
    groups: List[str] = typer.Option(
        [],
        "--group-by",
        "-g",
        help="Group-by key (repeatable). Enables group-by aggregation.",
    ),
    limit: int = typer.Option(100, "--limit", "-n", min=1, max=10000),
    num_of_slices: Optional[int] = typer.Option(
        None, "--slices", help="Time-series buckets for aggregate queries."
    ),
    most_recent_first: bool = typer.Option(
        True, "--most-recent-first/--oldest-first"
    ),
    order_by: Optional[str] = typer.Option(
        None,
        "--order-by",
        help="SQL-style ORDER BY, e.g. 'duration_ms DESC'. Event queries only.",
    ),
    explain_only: bool = typer.Option(
        False,
        "--explain-only",
        help="Return only the explain block (cost estimate, no rows).",
    ),
    output: OutputFormat = typer.Option(
        OutputFormat.table, "--output", "-o", help="Output format."
    ),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(
        None, "--region", help="Shortcut for --base-url: 'eu' or 'us'."
    ),
) -> None:
    """Execute a one-shot search query (POST /search)."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)

    resolved_from_expr = from_expr or (None if from_id else cfg.default_from_expr)
    if not from_id and not resolved_from_expr:
        print_error(
            "You must provide --from-id or --from-expr (or set BRONTO_FROM_EXPR)."
        )
        raise typer.Exit(code=2)

    effective_select = list(select)
    if not effective_select and not groups and not explain_only:
        effective_select = ["@time", "@raw"]

    body = _build_search_body(
        from_ids=list(from_id),
        from_expr=resolved_from_expr,
        time_range=None if (from_ts is not None and to_ts is not None) else time_range,
        from_ts=from_ts,
        to_ts=to_ts,
        where=where,
        select=effective_select,
        groups=list(groups),
        limit=limit,
        num_of_slices=num_of_slices,
        most_recent_first=most_recent_first,
        order_by=order_by,
        explain_only=explain_only,
        async_enabled=False,
    )

    with BrontoClient(cfg) as client:
        payload = client.post("/search", json=body)

    _render_search(payload, output)


@app.command("tail")
def tail(
    where: Optional[str] = typer.Option(None, "--where", "-w"),
    from_id: List[str] = typer.Option([], "--from-id"),
    from_expr: Optional[str] = typer.Option(None, "--from-expr"),
    interval: float = typer.Option(
        3.0, "--interval", "-i", min=1.0, help="Polling interval in seconds."
    ),
    window: str = typer.Option(
        "Last 10 seconds",
        "--window",
        help="Relative window fetched on each poll.",
    ),
    limit: int = typer.Option(200, "--limit", "-n", min=1, max=10000),
    select: List[str] = typer.Option([], "--select", "-s"),
    output: OutputFormat = typer.Option(OutputFormat.raw, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Follow new events by polling /search on a fixed interval (Ctrl-C to quit)."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    resolved_from_expr = from_expr or (None if from_id else cfg.default_from_expr)
    if not from_id and not resolved_from_expr:
        print_error("You must provide --from-id or --from-expr (or set BRONTO_FROM_EXPR).")
        raise typer.Exit(code=2)

    effective_select = list(select) or ["@time", "@raw", "@sequence"]
    seen: set[str] = set()

    print_info(
        f"Tailing every {interval:.1f}s (window={window!r}). Press Ctrl-C to exit."
    )
    try:
        with BrontoClient(cfg) as client:
            while True:
                body = _build_search_body(
                    from_ids=list(from_id),
                    from_expr=resolved_from_expr,
                    time_range=window,
                    from_ts=None,
                    to_ts=None,
                    where=where,
                    select=effective_select,
                    groups=[],
                    limit=limit,
                    num_of_slices=None,
                    most_recent_first=False,
                    order_by=None,
                    explain_only=False,
                    async_enabled=False,
                )
                payload = client.post("/search", json=body)
                events = payload.get("events") or payload.get("result") or []
                new_events = []
                for ev in events:
                    flat = flatten_event(ev)
                    key = str(
                        flat.get("@sequence")
                        or flat.get("sequence")
                        or (flat.get("@time"), flat.get("@raw"))
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    new_events.append(flat)

                if new_events:
                    if output is OutputFormat.raw:
                        for ev in new_events:
                            console.print(ev.get("@raw") or ev)
                    elif output is OutputFormat.ndjson:
                        print_ndjson(new_events)
                    elif output is OutputFormat.json:
                        print_json(new_events)
                    else:
                        render_table(new_events, title=None)

                if len(seen) > 20000:
                    seen = set(list(seen)[-10000:])

                time.sleep(interval)
    except KeyboardInterrupt:
        print_info("Stopped.")
