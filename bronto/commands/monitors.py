"""``bronto monitors`` — list, inspect, and delete monitors."""

from __future__ import annotations

from typing import Optional

import typer

from bronto.client import BrontoClient
from bronto.config import load_config
from bronto.output import OutputFormat, print_info, print_json, render_table


app = typer.Typer(help="Inspect and manage monitors.", no_args_is_help=True)


def _rows(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("monitors", "data", "items", "results"):
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


@app.command("list")
def list_monitors(
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """List all monitors."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        payload = client.get("/monitors")
    if output is OutputFormat.json:
        print_json(payload)
        return
    rows = _rows(payload)
    preferred = ["id", "name", "type", "status", "severity", "enabled", "created_at"]
    cols = [c for c in preferred if any(c in r for r in rows)]
    cols += sorted({k for r in rows for k in r.keys()} - set(cols))
    render_table(rows, columns=cols, title=f"Monitors ({len(rows)})")


@app.command("get")
def get_monitor(
    monitor_id: str = typer.Argument(...),
    output: OutputFormat = typer.Option(OutputFormat.json, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Retrieve a single monitor by ID."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        payload = client.get(f"/monitors/{monitor_id}")
    if output is OutputFormat.json:
        print_json(payload)
    else:
        rows = [payload] if isinstance(payload, dict) else [{"value": payload}]
        render_table(rows)


@app.command("delete")
def delete_monitor(
    monitor_id: str = typer.Argument(...),
    yes: bool = typer.Option(False, "--yes", "-y"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Delete a monitor."""
    if not yes:
        typer.confirm(f"Delete monitor {monitor_id}?", abort=True)
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        client.delete(f"/monitors/{monitor_id}")
    print_info(f"Deleted monitor {monitor_id}.")
