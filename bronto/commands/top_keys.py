"""``bronto top-keys`` — retrieve most frequent keys for a log."""

from __future__ import annotations

from typing import Optional

import typer

from bronto.client import BrontoClient
from bronto.config import load_config
from bronto.output import OutputFormat, print_json, render_table


app = typer.Typer(
    help="Retrieve most frequently occurring keys for one or all logs.",
    invoke_without_command=True,
    no_args_is_help=False,
)


@app.callback(invoke_without_command=True)
def top_keys(
    log_id: Optional[str] = typer.Option(
        None,
        "--log-id",
        help="Restrict to a specific log/dataset UUID. Omit to query all logs.",
    ),
    time_range: str = typer.Option("Last 1 hour", "--time-range", "-t"),
    limit: Optional[int] = typer.Option(None, "--limit", "-n"),
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Return the top keys (field names) seen in a log over a time range."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    params: list[tuple[str, object]] = [("time_range", time_range)]
    if log_id:
        params.append(("log_id", log_id))
    if limit is not None:
        params.append(("limit", limit))

    with BrontoClient(cfg) as client:
        payload = client.get("/top-keys", params=params)

    if output is OutputFormat.json:
        print_json(payload)
        return

    if isinstance(payload, dict):
        if isinstance(payload.get("top_keys"), list):
            rows = payload["top_keys"]
        elif isinstance(payload.get("keys"), list):
            rows = payload["keys"]
        elif isinstance(payload.get("data"), list):
            rows = payload["data"]
        else:
            rows = [
                {"key": k, "count": v}
                for k, v in payload.items()
                if isinstance(v, (int, float))
            ] or [payload]
    elif isinstance(payload, list):
        rows = payload
    else:
        rows = [{"value": payload}]

    normalized = [r if isinstance(r, dict) else {"value": r} for r in rows]
    render_table(normalized, title=f"Top keys ({len(normalized)})")
