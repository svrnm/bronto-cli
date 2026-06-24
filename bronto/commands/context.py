"""``bronto context`` — retrieve events around a specific log event."""

from __future__ import annotations

from typing import Optional

import typer

from bronto.client import BrontoClient
from bronto.config import load_config
from bronto.output import (
    OutputFormat,
    console,
    flatten_event,
    print_json,
    print_ndjson,
    render_table,
)


app = typer.Typer(invoke_without_command=True, no_args_is_help=False)


@app.callback(invoke_without_command=True)
def context(
    sequence: int = typer.Option(..., "--sequence", help="Sequence number of the anchor event."),
    from_log: str = typer.Option(..., "--from-log", help="Log UUID the event came from."),
    timestamp: int = typer.Option(..., "--timestamp", help="Unix ms timestamp of the anchor event."),
    direction: str = typer.Option(
        "both", "--direction", help="before | after | both"
    ),
    limit: int = typer.Option(50, "--limit", "-n", min=1, max=1000),
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Get events before/after a log event (useful from search @context URLs)."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    params = [
        ("sequence", sequence),
        ("from", from_log),
        ("timestamp", timestamp),
        ("direction", direction),
        ("limit", limit),
    ]
    with BrontoClient(cfg) as client:
        payload = client.get("/context", params=params)

    if output is OutputFormat.json:
        print_json(payload)
        return

    events = (
        payload.get("events")
        or payload.get("result")
        or payload.get("data")
        or (payload if isinstance(payload, list) else [])
    )
    flattened = [flatten_event(e) for e in events]

    if output is OutputFormat.ndjson:
        print_ndjson(flattened)
        return
    if output is OutputFormat.raw:
        for ev in flattened:
            console.print(ev.get("@raw") or ev)
        return

    render_table(flattened, title=f"Context ({len(flattened)})")
