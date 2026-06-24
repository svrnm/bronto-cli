"""``bronto keys`` — manage API keys."""

from __future__ import annotations

from typing import Optional

import typer

from bronto.client import BrontoClient
from bronto.config import load_config
from bronto.output import OutputFormat, print_info, print_json, render_table


app = typer.Typer(help="Manage Bronto API keys.", no_args_is_help=True)


def _rows(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("api_keys", "keys", "data", "items"):
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


@app.command("list")
def list_keys(
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """List API keys."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        payload = client.get("/api-keys")

    if output is OutputFormat.json:
        print_json(payload)
        return
    rows = _rows(payload)
    preferred = ["id", "name", "display_name", "role", "status", "created_at", "last_used"]
    cols = [c for c in preferred if any(c in r for r in rows)]
    cols += sorted({k for r in rows for k in r.keys()} - set(cols))
    render_table(rows, columns=cols, title=f"API keys ({len(rows)})")


@app.command("create")
def create_key(
    name: str = typer.Option(..., "--name", help="Display name for the new key."),
    role: Optional[str] = typer.Option(None, "--role", help="Role to assign (e.g. Admin)."),
    output: OutputFormat = typer.Option(OutputFormat.json, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Create a new API key. The secret is only shown once — copy it now."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    body: dict = {"name": name}
    if role:
        body["role"] = role
    with BrontoClient(cfg) as client:
        payload = client.post("/api-keys", json=body)

    if output is OutputFormat.json:
        print_json(payload)
    else:
        rows = [payload] if isinstance(payload, dict) else _rows(payload)
        render_table(rows, title="New API key")

    print_info("Save the secret now — it won't be shown again.")


@app.command("delete")
def delete_key(
    key_id: str = typer.Argument(..., help="ID of the API key to delete."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt."),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Delete an API key by ID."""
    if not yes:
        typer.confirm(f"Delete API key {key_id}?", abort=True)
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        client.delete(f"/api-keys/{key_id}")
    print_info(f"Deleted {key_id}.")
