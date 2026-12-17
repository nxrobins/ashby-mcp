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
SAFE_CODES = frozenset(
    """
    bad_input invalid_input not_found forbidden invalid_cursor service_unavailable
    candidate_not_found application_not_found invalid_api_key unauthorized rate_limit_exceeded
    insufficient_permissions job_not_found invalid_sync_token duplicate_candidate invalid_request
""".split()
)


def _request_id(value: object) -> str:
    pattern = r"[0-9A-HJKMNP-TV-Z]{26}|[0-9a-fA-F-]{36}"
    return value if isinstance(value, str) and re.fullmatch(pattern, value) else "unknown"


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
    try:
        return max(delay, int(header or 0))
    except ValueError:
        pass
    try:
        date = parsedate_to_datetime(header)
        return max(delay, (date - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return delay


class AshbyClient:
    def __init__(self) -> None:
        self.api_key: str | None = None
        self.base_url = "https://api.ashbyhq.com"
        self._http_client: httpx.AsyncClient | None = None

    def connect(self) -> bool:
        self.api_key = os.getenv("ASHBY_API_KEY", "").strip()
        return bool(self.api_key)

    async def aclose(self) -> None:
        if self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None

    async def _post(self, endpoint: str, *, read_only: bool = False, **kwargs) -> dict:
        if not self.api_key and not self.connect():
            raise RuntimeError("ASHBY_API_KEY is not configured")
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5))
        now = asyncio.get_running_loop().time
        deadline = now() + REQUEST_BUDGET
        attempt = 1
        async with timeout(REQUEST_BUDGET):
            while True:
                response = await self._http_client.post(
                    self.base_url + endpoint,
                    auth=(self.api_key, ""),
                    headers={"Ashby-Version": API_VERSION},
                    **kwargs,
                )
                headers, status = response.headers, response.status_code
                version = _version_info(headers)
                response_diagnostics.set(version)
                if not read_only or status not in RETRYABLE or attempt >= MAX_ATTEMPTS:
                    break
                delay = _delay(headers.get("Retry-After"), attempt)
                if now() + delay >= deadline:
                    break
                await asyncio.sleep(delay)
                attempt += 1
            try:
                body = response.json()
            except ValueError:
                body = None
            success = isinstance(body, dict) and body.get("success") is True
            if not response.is_success or not success:
                raise AshbyAPIError(status, body, attempt)
            request_id = _request_id(body.get("requestId") or headers.get("X-Request-Id"))
            response_diagnostics.set(
                f"status={status} attempts={attempt} request_id={request_id} {version}"
            )
            return body

    async def _make_request(self, endpoint: str, data: dict, *, read_only: bool = False) -> dict:
        return await self._post(endpoint, json=data, read_only=read_only)

    async def _make_multipart_request(self, endpoint: str, data: dict, files: dict) -> dict:
        return await self._post(endpoint, data=data, files=files)


ashby_client = AshbyClient()
