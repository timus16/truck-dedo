"""FastMCP server wiring: registers the 5 Truck Dede tools.

The engine is obtained via a module-level getter set by the app
(``set_engine``) so tests can inject a sqlite engine without touching
settings or the database.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine

from mcp_server import tools

_mcp: Any = None
_engine: Engine | None = None


def set_engine(engine: Engine) -> None:
    """Inject the Engine used by all tools (called by the app at startup)."""
    global _engine
    _engine = engine


def get_engine() -> Engine:
    """Return the injected engine or raise if none was set."""
    if _engine is None:
        raise RuntimeError("mcp_server engine not set; call set_engine(engine) first")
    return _engine


def build_mcp() -> Any:
    """Create and return the FastMCP instance with all 5 tools registered."""
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("truck-dede")

    @mcp.tool()
    def get_vehicle_info(vehicle_id: str | None = None, query: str | None = None) -> dict[str, Any]:
        """Look up a single vehicle by exact id or by keyword query.

        Pass vehicle_id for an exact UUID match, or query for a
        case-insensitive keyword match on make/model/description
        (available vehicles are preferred). Returns {"vehicle": {...}}
        or {"error": "vehicle not found"}.
        """
        return tools.get_vehicle_info(get_engine(), vehicle_id=vehicle_id, query=query)

    @mcp.tool()
    def get_vehicle_photos(vehicle_id: str, limit: int = 5) -> dict[str, Any]:
        """List up to `limit` photos for a vehicle (primary photo first).

        Returns {"vehicle_id", "images": [{"url", "caption", "price_usd"}]}
        or {"error": ...} when the vehicle is missing.
        """
        return tools.get_vehicle_photos(get_engine(), vehicle_id=vehicle_id, limit=limit)

    @mcp.tool()
    def submit_seller_request(
        phone_whatsapp: str,
        name: str,
        vehicle_details: str,
        location: str | None = None,
        notes: str | None = None,
        photos: list[str] | None = None,
    ) -> dict[str, Any]:
        """Record an inbound "I want to sell my vehicle" request.

        Returns {"request_id": str, "status": "new"}.
        """
        return tools.submit_seller_request(
            get_engine(),
            phone_whatsapp=phone_whatsapp,
            name=name,
            vehicle_details=vehicle_details,
            location=location,
            notes=notes,
            photos=photos,
        )

    @mcp.tool()
    def join_transport_group(
        phone_whatsapp: str,
        name: str,
        location: str | None = None,
    ) -> dict[str, Any]:
        """Join (or rejoin) the transport group; idempotent per phone number.

        Returns {"member_id": str, "status": "joined", "phone_whatsapp": str}.
        """
        return tools.join_transport_group(
            get_engine(),
            phone_whatsapp=phone_whatsapp,
            name=name,
            location=location,
        )

    @mcp.tool()
    def get_location(
        phone_whatsapp: str | None = None,
        vehicle_id: str | None = None,
    ) -> dict[str, Any]:
        """Get locations: most recent for a phone, or a vehicle's location.

        Provide phone_whatsapp or vehicle_id. Returns {"error": ...} when
        neither is given.
        """
        return tools.get_location(
            get_engine(), phone_whatsapp=phone_whatsapp, vehicle_id=vehicle_id
        )

    global _mcp
    _mcp = mcp
    return mcp


def get_mcp() -> Any:
    """Return the shared FastMCP instance, building it on first use."""
    if _mcp is None:
        build_mcp()
    return _mcp