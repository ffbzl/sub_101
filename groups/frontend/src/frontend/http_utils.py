"""JSON/HTTP error types and loopback request helpers."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

_OPENER = build_opener(ProxyHandler({}))


class GatewayError(Exception):
    """Error returned by the public gateway API."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message


class HostCallError(Exception):
    """Transport or business failure while calling an internal host process."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_type: str = "HostCallError",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_type = error_type


def internal_json_request(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    token: str | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Call a token-protected loopback JSON endpoint without proxies."""

    body: bytes | None = None
    headers = {"Accept": "application/json"}
    if token:
        headers["X-Internal-Token"] = token
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            raw = response.read()
            status = response.status
    except HTTPError as exc:
        raw = exc.read()
        try:
            decoded_error = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            decoded_error = {}
        detail = decoded_error.get("error") if isinstance(decoded_error, dict) else None
        if isinstance(detail, dict):
            message = str(detail.get("message") or f"HTTP {exc.code}")
            error_type = str(detail.get("type") or "HostHTTPError")
        else:
            message = f"HTTP {exc.code}: {exc.reason}"
            error_type = "HostHTTPError"
        raise HostCallError(message, status_code=exc.code, error_type=error_type) from exc
    except (URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise HostCallError(f"loopback service unavailable: {exc}") from exc
    try:
        decoded = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise HostCallError("loopback service returned non-JSON content") from exc
    if not isinstance(decoded, dict):
        raise HostCallError("loopback service returned a non-object response")
    if decoded.get("ok") is not True:
        detail = decoded.get("error")
        if isinstance(detail, dict):
            raise HostCallError(
                str(detail.get("message") or "loopback service rejected the request"),
                status_code=status,
                error_type=str(detail.get("type") or "HostBusinessError"),
            )
        raise HostCallError("loopback service rejected the request without detail", status_code=status)
    return decoded
