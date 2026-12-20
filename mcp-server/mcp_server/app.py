"""FastAPI app: MCP streamable-HTTP endpoint + plain-REST tool mirror.

Rasa custom actions call the REST mirror (POST /tools/{tool_name}); real
MCP clients connect to /mcp. If the `mcp` package is not installed, the
REST mirror still works and a warning is logged.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from truckde_shared.config import get_settings
from truckde_shared.db import make_engine
from truckde_shared.observability import add_observability

from mcp_server import server, tools

logger = logging.getLogger(__name__)

TOOL_NAMES = (
    "get_vehicle_info",
    "get_vehicle_photos",
    "submit_seller_request",
    "join_transport_group",
    "get_location",
)

_engine: Engine | None = None

app = FastAPI(title="truck-dede mcp-server", version="1.0.0")
add_observability(app, "mcp-server")


def set_engine(engine: Engine) -> None:
    """Inject an Engine for both the REST mirror and the MCP tools."""
    global _engine
    _engine = engine
    server.set_engine(engine)


def get_engine() -> Engine:
    """Lazily build the engine from settings; tests inject via set_engine."""
    global _engine
    if _engine is None:
        _engine = make_engine(get_settings().database_url)
        server.set_engine(_engine)
    return _engine


# Mount the MCP streamable-HTTP app if the mcp package is available.
try:
    app.mount("/mcp", server.get_mcp().streamable_http_app())
    logger.info("MCP streamable-HTTP endpoint mounted at /mcp")
except ImportError:
    logger.warning(
        "mcp package not installed; serving REST mirror only "
        "(POST /tools/{tool_name}). Install with: pip install 'mcp>=1.2,<2'"
    )
except Exception:
    logger.exception("Failed to mount MCP endpoint; serving REST mirror only")


@app.post("/tools/{tool_name}")
async def call_tool(tool_name: str, request: Request) -> JSONResponse:
    """REST mirror: JSON body of tool args -> {"ok": true, "result": {...}}."""
    if tool_name not in TOOL_NAMES:
        return JSONResponse(status_code=404, content={"ok": False, "error": "unknown tool"})
    try:
        args: dict[str, Any] = await request.json()
    except (ValueError, TypeError):
        return JSONResponse(status_code=400, content={"ok": False, "error": "invalid JSON body"})
    if not isinstance(args, dict):
        return JSONResponse(
            status_code=400, content={"ok": False, "error": "body must be a JSON object"}
        )
    try:
        fn = getattr(tools, tool_name)
        result = fn(get_engine(), **args)
    except TypeError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
    except Exception as exc:
        logger.exception("Tool %s failed", tool_name)
        return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})
    return JSONResponse(content={"ok": True, "result": result})