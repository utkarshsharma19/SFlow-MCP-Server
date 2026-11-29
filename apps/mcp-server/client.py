"""Shared httpx client used by every MCP tool to hit the telemetry API."""
import logging
import os
from typing import Optional

import httpx

log = logging.getLogger(__name__)

import contextvars

TELEMETRY_API_URL = os.getenv("TELEMETRY_API_URL", "http://localhost:8080")
# Multi-tenant: a trusted caller may send "X-FlowMind-Key: <tenant key>"; tools then read only that tenant.
REQUEST_KEY: contextvars.ContextVar[str | None] = contextvars.ContextVar("flowmind_request_key", default=None)
TELEMETRY_API_KEY = os.getenv("TELEMETRY_API_KEY", "dev-insecure-key")

_client: Optional[httpx.AsyncClient] = None


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            base_url=TELEMETRY_API_URL,
            timeout=15,
            headers={"X-API-Key": TELEMETRY_API_KEY},
        )
    return _client


async def get_telemetry(path: str, params: dict | None = None) -> dict:
    client = get_client()
    key = REQUEST_KEY.get()
    try:
        resp = await client.get(path, params=params or {}, headers={"X-API-Key": key} if key else None)
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPStatusError as e:
        log.error(f"Telemetry API error {e.response.status_code}: {path}")
        return {
            "error": f"Telemetry API returned {e.response.status_code}",
            "path": path,
        }
    except httpx.RequestError as e:
        log.error(f"Telemetry API unreachable: {e}")
        return {"error": "Telemetry API unreachable", "detail": str(e)}
