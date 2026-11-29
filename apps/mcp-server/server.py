"""FlowMind MCP server entry point.

Tool registration happens via @mcp.tool() decorators on each module
in apps/mcp-server/tools/. Importing the module is enough to register.
"""
import argparse
import logging
import os

from app import mcp
from shared.logging import configure_logging

configure_logging("flowmind-mcp-server", level=os.getenv("LOG_LEVEL", "INFO"))

# Side-effect imports: each module registers its tool via @mcp.tool()
# or resource via @mcp.resource()
from resources import inventory  # noqa: E402, F401
from tools import (  # noqa: E402, F401
    anomaly_summary,
    compare_windows,
    device_state,
    explain_hot_link,
    fabric_imbalance,
    link_utilization,
    protocol_mix,
    rdma_health,
    recent_anomalies,
    top_talkers,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the FlowMind MCP server.")
    parser.add_argument(
        "--transport",
        choices=("stdio", "sse", "streamable-http"),
        default="stdio",
        help="MCP transport to run. Use stdio for local MCP clients.",
    )
    args = parser.parse_args()
    token = os.getenv("MCP_AUTH_TOKEN", "").strip()
    if args.transport == "streamable-http" and token:
        # Hosted: require "Authorization: Bearer <MCP_AUTH_TOKEN>" so only trusted clients can query network data.
        import hmac

        import uvicorn
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.responses import JSONResponse

        class BearerAuth(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                if request.url.path in ("/health", "/healthz"):
                    return JSONResponse({"status": "ok"})
                got = request.headers.get("authorization", "")
                if not hmac.compare_digest(got, f"Bearer {token}"):
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                from client import REQUEST_KEY
                tok = REQUEST_KEY.set(request.headers.get("x-flowmind-key") or None)
                try:
                    return await call_next(request)
                finally:
                    REQUEST_KEY.reset(tok)

        mcp.settings.stateless_http = True        # each request carries its own tenant key
        app = mcp.streamable_http_app()
        app.add_middleware(BearerAuth)
        uvicorn.run(app, host=os.getenv("MCP_HOST", "0.0.0.0"), port=int(os.getenv("PORT") or os.getenv("MCP_PORT", "8090")))
        return
    mcp.run(args.transport)


if __name__ == "__main__":
    main()
