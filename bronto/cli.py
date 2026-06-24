"""Root entry point for the ``bronto`` CLI."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import typer

from bronto import __version__
from bronto.client import BrontoAPIError, BrontoClient
from bronto.commands import (
    context as context_cmd,
    exports as exports_cmd,
    keys as keys_cmd,
    logs as logs_cmd,
    monitors as monitors_cmd,
    search as search_cmd,
    top_keys as top_keys_cmd,
    traces as traces_cmd,
    usage as usage_cmd,
)
from bronto.config import load_config
from bronto.output import (
    OutputFormat,
    console,
    print_error,
    print_info,
    print_json,
)


app = typer.Typer(
    name="bronto",
    help=(
        "Command-line client for the Bronto observability data platform.\n\n"
        "Reads credentials from $BRONTO_API_KEY, the nearest .env file, "
        "or ~/.config/bronto/config.toml."
    ),
    no_args_is_help=True,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"bronto {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Optional[bool] = typer.Option(
        None,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Show version and exit.",
    ),
) -> None:
    """Top-level options. Subcommands live below."""
    return None


# ---------------------------------------------------------------------------
# Sub-apps
# ---------------------------------------------------------------------------

app.add_typer(search_cmd.app, name="search")
app.add_typer(traces_cmd.app, name="traces")
app.add_typer(logs_cmd.app, name="logs")
app.add_typer(keys_cmd.app, name="keys")
app.add_typer(monitors_cmd.app, name="monitors")
app.add_typer(exports_cmd.app, name="exports")
app.add_typer(top_keys_cmd.app, name="top-keys")
app.add_typer(context_cmd.app, name="context")
app.add_typer(usage_cmd.app, name="usage")


# ---------------------------------------------------------------------------
# Top-level convenience commands
# ---------------------------------------------------------------------------


@app.command("config")
def show_config(
    output: OutputFormat = typer.Option(OutputFormat.table, "--output", "-o"),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Print the resolved configuration along with the source of each value."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    masked = (cfg.api_key[:6] + "…" + cfg.api_key[-4:]) if len(cfg.api_key) > 12 else "***"

    info = {
        "api_key": masked,
        "base_url": cfg.base_url,
        "default_from_expr": cfg.default_from_expr,
        "timeout_seconds": cfg.timeout,
        "dotenv_path": str(cfg.dotenv_path) if cfg.dotenv_path else None,
        "cwd": str(Path.cwd()),
        "sources": cfg.sources,
    }

    if output is OutputFormat.json:
        print_json(info)
        return

    from rich.table import Table

    table = Table(title="Resolved config", header_style="bold cyan", show_lines=False)
    table.add_column("setting", style="bold")
    table.add_column("value")
    table.add_column("source", style="dim")
    rows = [
        ("api_key", masked, cfg.sources.get("api_key", "")),
        ("base_url", cfg.base_url, cfg.sources.get("base_url", "")),
        (
            "default_from_expr",
            str(cfg.default_from_expr) if cfg.default_from_expr else "(unset)",
            cfg.sources.get("default_from_expr", ""),
        ),
        ("timeout_seconds", str(cfg.timeout), cfg.sources.get("timeout", "")),
    ]
    for row in rows:
        table.add_row(*row)
    console.print(table)

    dotenv_str = str(cfg.dotenv_path) if cfg.dotenv_path else "(none found)"
    console.print(f"[dim].env loaded from:[/] {dotenv_str}")
    console.print(f"[dim]cwd:[/] {Path.cwd()}")


@app.command("ping")
def ping(
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="BRONTO_API_KEY"),
    base_url: Optional[str] = typer.Option(None, "--base-url", envvar="BRONTO_API_BASE"),
    region: Optional[str] = typer.Option(None, "--region"),
) -> None:
    """Verify credentials. Tries /logs first, then a cheap /search as a fallback."""
    cfg = load_config(api_key=api_key, base_url=base_url, region=region)
    with BrontoClient(cfg) as client:
        try:
            payload = client.get("/logs")
        except BrontoAPIError as exc:
            if exc.status_code == 403:
                print_info(
                    "API key cannot list /logs (403). Falling back to /search explain_only…"
                )
                search_body: dict = {
                    "time_range": "Last 1 minute",
                    "explain_only": True,
                    "select": ["@time"],
                    "limit": 1,
                }
                if cfg.default_from_expr:
                    search_body["from_expr"] = cfg.default_from_expr
                else:
                    search_body["from_expr"] = "log_id != ''"
                payload = client.post("/search", json=search_body)
                console.print(
                    f"[green]OK[/] — connected to {cfg.base_url}; /search reachable."
                )
                if isinstance(payload, dict) and payload.get("explain"):
                    console.print(payload["explain"])
                return
            raise

    if isinstance(payload, dict):
        count = len(payload.get("logs") or payload.get("data") or [])
    elif isinstance(payload, list):
        count = len(payload)
    else:
        count = 0
    console.print(
        f"[green]OK[/] — connected to {cfg.base_url}, {count} log(s) visible."
    )


# ---------------------------------------------------------------------------
# Global error handling
# ---------------------------------------------------------------------------


def _run() -> None:  # pragma: no cover - thin wrapper for error messaging
    try:
        app()
    except BrontoAPIError as exc:
        print_error(str(exc))
        sys.exit(1)
    except RuntimeError as exc:
        print_error(str(exc))
        sys.exit(2)


if __name__ == "__main__":  # pragma: no cover
    _run()
