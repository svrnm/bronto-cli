"""``bronto logs`` — list logs/datasets and inspect their structure."""

from __future__ import annotations

from typing import Optional

import typer

from bronto.client import BrontoClient
from bronto.config import load_config
from bronto.output import OutputFormat, print_json, render_table


app = typer.Typer(help="Manage logs / datasets.", no_args_is_help=True)


def _rows_from(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("logs", "data", "items", "results"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


@app.command("list")
def list_logs(
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """List all logs (datasets) accessible to the current API key."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        payload = client.get("/logs")

    if output is OutputFormat.json:
        print_json(payload)
        return

    rows = _rows_from(payload)
    preferred = ["id", "log_id", "name", "display_name", "dataset", "environment", "retention"]
    cols = [c for c in preferred if any(c in r for r in rows)]
    cols += sorted({k for r in rows for k in r.keys()} - set(cols))
    render_table(rows, columns=cols, title=f"Logs ({len(rows)})")


@app.command("datasets")
def list_datasets(
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """List datasets via the /datasets endpoint."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        payload = client.get("/datasets")

    if output is OutputFormat.json:
        print_json(payload)
        return
    rows = _rows_from(payload)
    render_table(rows, title=f"Datasets ({len(rows)})")


@app.command("collections")
def list_collections(
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """List collections."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        payload = client.get("/collections")
    if output is OutputFormat.json:
        print_json(payload)
        return
    rows = _rows_from(payload)
    render_table(rows, title=f"Collections ({len(rows)})")
