"""``bronto usage`` — inspect ingestion / search usage."""

from __future__ import annotations

from typing import Optional

import typer

from bronto.client import BrontoClient
from bronto.config import load_config
from bronto.output import OutputFormat, print_json, render_table


app = typer.Typer(
    help="Retrieve Bronto usage metrics.",
    invoke_without_command=True,
    no_args_is_help=False,
)


@app.callback(invoke_without_command=True)
def usage(
    log_id: Optional[str] = typer.Option(
        None, "--log-id", help="Restrict to a single log/dataset UUID."
    ),
    time_range: str = typer.Option("Last 1 day", "--time-range", "-t"),
    num_of_slices: Optional[int] = typer.Option(None, "--slices"),
    compare_to_previous: bool = typer.Option(
        False, "--compare", help="Include previous-period comparison."
    ),
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Show ingestion / search volume for the configured org."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    params: list[tuple[str, object]] = [("time_range", time_range)]
    if num_of_slices is not None:
        params.append(("num_of_slices", num_of_slices))
    if compare_to_previous:
        params.append(("compare_to_previous", "true"))

    path = f"/usage/{log_id}" if log_id else "/usage"
    with BrontoClient(cfg) as client:
        payload = client.get(path, params=params)

    if output is OutputFormat.json:
        print_json(payload)
        return

    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        for k in ("usage", "data", "slices", "items"):
            if isinstance(payload.get(k), list):
                rows = payload[k]
                break
        else:
            rows = [payload]
    else:
        rows = [{"value": payload}]

    render_table(rows, title=f"Usage ({len(rows)})")
