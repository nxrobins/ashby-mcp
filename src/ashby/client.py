"""HTTP transport. Only explicitly identified reads may be replayed."""

import asyncio
import os
import random
import re
from contextvars import ContextVar
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from async_timeout import timeout

API_VERSION = "2026-01-01"
# Scoped to the calling task. For a multi-page read this describes its final response.
response_diagnostics: ContextVar[str] = ContextVar("response_diagnostics", default="")
RETRYABLE = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4
REQUEST_BUDGET = 30
# Never echo upstream free text, request bodies, filenames or arbitrary error strings.
SAFE_CODES = {
    "bad_input",
    "invalid_input",
    "not_found",
    "forbidden",
    "invalid_cursor",
    "service_unavailable",
    "candidate_not_found",
    "application_not_found",
    "invalid_api_key",
    "unauthorized",
    "rate_limit_exceeded",
    "insufficient_permissions",
    "job_not_found",
    "invalid_sync_token",
    "duplicate_candidate",
    "invalid_request",
}


def _request_id(value: object) -> str:
    if isinstance(value, str) and re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}|[0-9a-fA-F-]{36}", value):
        return value
    return "unknown"


def _version_info(headers: httpx.Headers) -> str:
    version = headers.get("Ashby-Version", "")
    status = headers.get("Ashby-Version-Status", "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", version):
        version = "unknown"
    if status not in {"current", "supported", "deprecated", "unsupported", "active", "latest"}:
        status = "unknown"
    return f"version={version} version_status={status}"


class AshbyAPIError(Exception):
    """Only sanitized diagnostic fields survive the transport boundary."""

    def __init__(self, status: int, body: object, attempts: int = 1):
        payload = body if isinstance(body, dict) else {}
        info = payload.get("errorInfo")
        info = info if isinstance(info, dict) else {}
        errors = payload.get("errors")
        code = info.get("code")
        if not isinstance(code, str) or code not in SAFE_CODES:
            code = errors[0] if isinstance(errors, list) and errors else None
        self.code = code if isinstance(code, str) and code in SAFE_CODES else "upstream_error"
        self.request_id = _request_id(info.get("requestId"))
        self.status_code = status
        super().__init__(
            f"HTTP {status} code={self.code} request_id={self.request_id} attempts={attempts}"
        )


def _delay(header: str | None, attempt: int) -> float:
    delay = random.uniform(0, 2 ** (attempt - 1))
    if header:
        try:
            seconds = int(header)
        except ValueError:
            try:
                seconds = (
                    parsedate_to_datetime(header) - datetime.now(timezone.utc)
                ).total_seconds()
            except (TypeError, ValueError, OverflowError):
                return delay
        return max(delay, seconds)
    return delay


class AshbyClient:
    def __init__(self) -> None:
        self.api_key: str | None = None
        self.base_url = "https://api.ashbyhq.com"
        self._http_client: httpx.AsyncClient | None = None

    def connect(self) -> bool:
        self.api_key = os.getenv("ASHBY_API_KEY", "").strip()
        return bool(self.api_key)

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5))
        return self._http_client

    async def aclose(self) -> None:
        if self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None

    async def _post(self, endpoint: str, *, read_only: bool = False, **kwargs) -> dict:
        if not self.api_key and not self.connect():
            raise RuntimeError("ASHBY_API_KEY is not configured")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + REQUEST_BUDGET
        attempts = MAX_ATTEMPTS if read_only else 1
        async with timeout(REQUEST_BUDGET):
            for attempt in range(1, attempts + 1):
                response = await self._client().post(
                    self.base_url + endpoint,
                    auth=(self.api_key, ""),
                    headers={"Ashby-Version": API_VERSION},
                    **kwargs,
                )
                response_diagnostics.set(_version_info(response.headers))
                if response.status_code in RETRYABLE and attempt < attempts:
                    delay = _delay(response.headers.get("Retry-After"), attempt)
                    if loop.time() + delay < deadline:
                        await asyncio.sleep(delay)
                        continue
                try:
                    body = response.json()
                except ValueError:
                    body = None
                if (
                    not response.is_success
                    or not isinstance(body, dict)
                    or body.get("success") is not True
                ):
                    raise AshbyAPIError(response.status_code, body, attempt)
                request_id = _request_id(
                    body.get("requestId") or response.headers.get("X-Request-Id")
                )
                response_diagnostics.set(
                    f"status={response.status_code} attempts={attempt} request_id={request_id} "
                    f"{response_diagnostics.get()}"
                )
                return body
        raise AssertionError("unreachable")

    async def _make_request(self, endpoint: str, data: dict, *, read_only: bool = False) -> dict:
        return await self._post(endpoint, json=data, read_only=read_only)

    async def _make_multipart_request(self, endpoint: str, data: dict, files: dict) -> dict:
        return await self._post(endpoint, data=data, files=files)


ashby_client = AshbyClient()
