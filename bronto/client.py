"""Thin HTTP client wrapper around :mod:`httpx` for the Bronto API."""

from __future__ import annotations

from typing import Any, Iterable, Optional, Tuple, Union

import httpx

from bronto.config import Config


JSONType = Union[dict, list, str, int, float, bool, None]
QueryParams = Iterable[Tuple[str, Any]]


class BrontoAPIError(RuntimeError):
    """Raised when the Bronto API returns a non-success response."""

    def __init__(self, status_code: int, body: Any, message: Optional[str] = None):
        self.status_code = status_code
        self.body = body
        pretty = message or self._extract_message(body) or body
        super().__init__(f"Bronto API error {status_code}: {pretty}")

    @staticmethod
    def _extract_message(body: Any) -> Optional[str]:
        if isinstance(body, dict):
            for key in ("message", "error", "detail", "error_message"):
                val = body.get(key)
                if isinstance(val, str) and val:
                    return val
        return None


class BrontoClient:
    """Minimal convenience wrapper. Every public method returns parsed JSON."""

    def __init__(self, config: Config):
        self.config = config
        self._client = httpx.Client(
            base_url=config.base_url,
            headers=config.headers,
            timeout=config.timeout,
            follow_redirects=True,
        )

    def __enter__(self) -> "BrontoClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[QueryParams] = None,
        json: Optional[JSONType] = None,
    ) -> Any:
        response = self._client.request(method, path, params=params, json=json)
        return self._parse(response)

    def get(self, path: str, *, params: Optional[QueryParams] = None) -> Any:
        return self.request("GET", path, params=params)

    def post(
        self,
        path: str,
        *,
        json: Optional[JSONType] = None,
        params: Optional[QueryParams] = None,
    ) -> Any:
        return self.request("POST", path, params=params, json=json)

    def delete(self, path: str, *, params: Optional[QueryParams] = None) -> Any:
        return self.request("DELETE", path, params=params)

    def _parse(self, response: httpx.Response) -> Any:
        try:
            body: Any = response.json()
        except ValueError:
            body = response.text
        if response.status_code >= 400:
            raise BrontoAPIError(response.status_code, body)
        return body
