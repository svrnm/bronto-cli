"""Configuration loading for the Bronto CLI.

Precedence for the API key (first non-empty wins):

1. ``--api-key`` CLI flag
2. ``BRONTO_CLI_API_KEY`` — explicitly scoped to the CLI (preferred so an
   ingestion ``BRONTO_API_KEY`` in a project ``.env`` does not collide).
3. ``api_key`` in ``~/.config/bronto/config.toml``
4. ``BRONTO_API_KEY`` environment variable (fallback)

A ``.env`` file in the **current working directory** (no parent walking) is
loaded into the process environment *before* the env-var lookups above, so
anything in that ``.env`` behaves as an env var.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]


REGION_BASES = {
    "eu": "https://api.eu.bronto.io",
    "us": "https://api.us.bronto.io",
}
DEFAULT_BASE_URL = REGION_BASES["eu"]
TOML_PATH = Path.home() / ".config" / "bronto" / "config.toml"


def _find_dotenv(start: Optional[Path] = None) -> Optional[Path]:
    """Look for a .env file in *start* (cwd by default). No parent walking."""
    candidate = ((start or Path.cwd()).resolve()) / ".env"
    return candidate if candidate.is_file() else None


def _load_toml_config() -> dict:
    if not TOML_PATH.is_file():
        return {}
    try:
        with TOML_PATH.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise RuntimeError(
            f"Failed to parse {TOML_PATH}: {exc}. "
            f"Remember that TOML strings must be quoted, e.g.\n"
            f'  api_key = "your-key-here"'
        ) from exc
    except OSError as exc:
        raise RuntimeError(f"Could not read {TOML_PATH}: {exc}") from exc
    return data.get("default", {}) if isinstance(data, dict) else {}


@dataclass
class Config:
    api_key: str
    base_url: str
    default_from_expr: Optional[str] = None
    timeout: float = 60.0
    sources: dict[str, str] = field(default_factory=dict)
    dotenv_path: Optional[Path] = None

    @property
    def headers(self) -> dict[str, str]:
        return {
            "X-BRONTO-API-KEY": self.api_key,
            "Accept": "application/json",
            "User-Agent": "bronto-cli/0.1.0",
        }


def _env_origin(var: str, dotenv_keys: set[str]) -> str:
    """Guess whether an env var came from the shell or the .env file we loaded."""
    if var in dotenv_keys:
        return f"env (.env: {var})"
    return f"env ({var})"


def _read_dotenv_keys(path: Optional[Path]) -> set[str]:
    """Return the top-level variable names defined in *path* (no value eval)."""
    if path is None:
        return set()
    keys: set[str] = set()
    try:
        for raw_line in path.read_text().splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export ") :].lstrip()
            head, sep, _ = line.partition("=")
            if not sep:
                continue
            name = head.strip()
            if name.isidentifier():
                keys.add(name)
    except OSError:
        return set()
    return keys


def load_config(
    *,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    region: Optional[str] = None,
    timeout: Optional[float] = None,
) -> Config:
    """Build a :class:`Config`, tracking the origin of every value."""
    # Capture which env vars existed *before* we load .env, so we can tell apart
    # shell-exported values from .env-loaded values.
    preexisting_env = set(os.environ.keys())

    dotenv_path = _find_dotenv()
    if dotenv_path is not None:
        load_dotenv(dotenv_path, override=False)

    # A key may appear in .env but also be set by the shell — if so, the shell
    # wins (override=False). Only attribute to .env when it wasn't in the shell.
    dotenv_keys = _read_dotenv_keys(dotenv_path) - preexisting_env

    toml_cfg = _load_toml_config()

    sources: dict[str, str] = {}

    # ---- api_key ----
    if api_key:
        resolved_key = api_key
        sources["api_key"] = "flag (--api-key)"
    elif os.environ.get("BRONTO_CLI_API_KEY"):
        resolved_key = os.environ["BRONTO_CLI_API_KEY"]
        sources["api_key"] = _env_origin("BRONTO_CLI_API_KEY", dotenv_keys)
    elif toml_cfg.get("api_key"):
        resolved_key = toml_cfg["api_key"]
        sources["api_key"] = f"toml ({TOML_PATH})"
    elif os.environ.get("BRONTO_API_KEY"):
        resolved_key = os.environ["BRONTO_API_KEY"]
        sources["api_key"] = _env_origin("BRONTO_API_KEY", dotenv_keys)
    else:
        raise RuntimeError(
            "No Bronto API key found. Set BRONTO_CLI_API_KEY (preferred) or "
            "BRONTO_API_KEY in your environment, a .env file, or "
            f"{TOML_PATH}, or pass --api-key."
        )

    # ---- base_url / region ----
    if region and not base_url:
        if region not in REGION_BASES:
            raise ValueError(
                f"Unknown region '{region}'. Expected one of: {', '.join(REGION_BASES)}"
            )
        base_url = REGION_BASES[region]
        sources["base_url"] = f"flag (--region {region})"

    if base_url:
        if "base_url" not in sources:
            sources["base_url"] = "flag (--base-url)"
        resolved_base = base_url.rstrip("/")
    elif os.environ.get("BRONTO_API_BASE"):
        resolved_base = os.environ["BRONTO_API_BASE"].rstrip("/")
        sources["base_url"] = _env_origin("BRONTO_API_BASE", dotenv_keys)
    elif toml_cfg.get("base_url"):
        resolved_base = str(toml_cfg["base_url"]).rstrip("/")
        sources["base_url"] = f"toml ({TOML_PATH})"
    else:
        resolved_base = DEFAULT_BASE_URL
        sources["base_url"] = "default"

    # ---- timeout ----
    if timeout is not None:
        resolved_timeout = timeout
        sources["timeout"] = "flag"
    elif os.environ.get("BRONTO_TIMEOUT"):
        resolved_timeout = float(os.environ["BRONTO_TIMEOUT"])
        sources["timeout"] = _env_origin("BRONTO_TIMEOUT", dotenv_keys)
    elif toml_cfg.get("timeout") is not None:
        resolved_timeout = float(toml_cfg["timeout"])
        sources["timeout"] = f"toml ({TOML_PATH})"
    else:
        resolved_timeout = 60.0
        sources["timeout"] = "default"

    # ---- default_from_expr ----
    if os.environ.get("BRONTO_FROM_EXPR"):
        resolved_from_expr = os.environ["BRONTO_FROM_EXPR"]
        sources["default_from_expr"] = _env_origin("BRONTO_FROM_EXPR", dotenv_keys)
    elif toml_cfg.get("default_from_expr"):
        resolved_from_expr = toml_cfg["default_from_expr"]
        sources["default_from_expr"] = f"toml ({TOML_PATH})"
    else:
        resolved_from_expr = None
        sources["default_from_expr"] = "unset"

    return Config(
        api_key=resolved_key,
        base_url=resolved_base,
        default_from_expr=resolved_from_expr,
        timeout=resolved_timeout,
        sources=sources,
        dotenv_path=dotenv_path,
    )
