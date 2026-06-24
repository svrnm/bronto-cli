"""``bronto exports`` — create and manage exports."""

from __future__ import annotations

import time
from typing import List, Optional

import typer

from bronto.client import BrontoClient
from bronto.config import load_config
from bronto.output import OutputFormat, print_error, print_info, print_json, render_table


app = typer.Typer(help="Manage bulk exports of log data.", no_args_is_help=True)


def _rows(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("exports", "data", "items"):
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


@app.command("list")
def list_exports(
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """List all export tasks."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        payload = client.get("/exports")
    if output is OutputFormat.json:
        print_json(payload)
        return
    rows = _rows(payload)
    render_table(rows, title=f"Exports ({len(rows)})")


@app.command("get")
def get_export(
    export_id: str = typer.Argument(...),
    output: OutputFormat = typer.Option(OutputFormat.json, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Fetch status of an export by ID."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        payload = client.get(f"/exports/{export_id}")
    if output is OutputFormat.json:
        print_json(payload)
    else:
        rows = [payload] if isinstance(payload, dict) else [{"value": payload}]
        render_table(rows)


@app.command("create")
def create_export(
    where: Optional[str] = typer.Option(None, "--where", "-w"),
    from_id: List[str] = typer.Option([], "--from-id"),
    from_expr: Optional[str] = typer.Option(None, "--from-expr"),
    time_range: Optional[str] = typer.Option("Last 1 hour", "--time-range", "-t"),
    from_ts: Optional[int] = typer.Option(None, "--from-ts"),
    to_ts: Optional[int] = typer.Option(None, "--to-ts"),
    select: List[str] = typer.Option([], "--select", "-s"),
    wait: bool = typer.Option(
        False, "--wait", help="Poll until the export is COMPLETE, then print download URL."
    ),
    poll_interval: float = typer.Option(5.0, "--poll-interval"),
    output: OutputFormat = typer.Option(OutputFormat.json, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Create a new export task."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    resolved_from_expr = from_expr or (None if from_id else cfg.default_from_expr)
    if not from_id and not resolved_from_expr:
        print_error("You must provide --from-id or --from-expr.")
        raise typer.Exit(code=2)

    search_details: dict = {}
    if from_id:
        search_details["from"] = list(from_id)
    if resolved_from_expr:
        search_details["from_expr"] = resolved_from_expr
    if from_ts is not None and to_ts is not None:
        search_details["from_ts"] = from_ts
        search_details["to_ts"] = to_ts
    elif time_range:
        search_details["time_range"] = time_range
    if where:
        search_details["where"] = where
    if select:
        search_details["select"] = select

    body = {"search_details": search_details}

    with BrontoClient(cfg) as client:
        payload = client.post("/exports", json=body)

        export_id = (
            payload.get("export_id")
            if isinstance(payload, dict)
            else None
        ) or (payload.get("id") if isinstance(payload, dict) else None)

        if wait and export_id:
            print_info(f"Export {export_id} created — polling every {poll_interval:.1f}s…")
            while True:
                status_payload = client.get(f"/exports/{export_id}")
                status = (
                    status_payload.get("status")
                    if isinstance(status_payload, dict)
                    else None
                )
                progress = (
                    status_payload.get("progress")
                    if isinstance(status_payload, dict)
                    else None
                )
                print_info(f"  status={status} progress={progress}")
                if status in ("COMPLETE", "FAILED", "CANCELLED"):
                    payload = status_payload
                    break
                time.sleep(poll_interval)

    if output is OutputFormat.json:
        print_json(payload)
    else:
        rows = [payload] if isinstance(payload, dict) else [{"value": payload}]
        render_table(rows)


@app.command("delete")
def delete_export(
    export_id: str = typer.Argument(...),
    yes: bool = typer.Option(False, "--yes", "-y"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Delete an export task."""
    if not yes:
        typer.confirm(f"Delete export {export_id}?", abort=True)
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        client.delete(f"/exports/{export_id}")
    print_info(f"Deleted export {export_id}.")
