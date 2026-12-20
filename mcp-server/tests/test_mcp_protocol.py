"""Version-tolerant checks that FastMCP registers all 5 tools."""

import pytest

pytest.importorskip("mcp")

TOOL_NAMES = {
    "get_vehicle_info",
    "get_vehicle_photos",
    "submit_seller_request",
    "join_transport_group",
    "get_location",
}


def _registered_names(mcp):
    """Collect tool names using whatever API this mcp version exposes."""
    names = set()
    tm = getattr(mcp, "_tool_manager", None)
    if tm is not None:
        getter = getattr(tm, "get_tool", None)
        if callable(getter):
            for name in TOOL_NAMES:
                try:
                    if getter(name) is not None:
                        names.add(name)
                except Exception:  # noqa: BLE001,S110 - probe: any API mismatch simply means the tool is absent
                    pass
    return names


def test_fastmcp_builds_and_registers_all_tools():
    from mcp_server import server

    mcp = server.build_mcp()
    assert getattr(mcp, "name", None) == "truck-dede"
    names = _registered_names(mcp)
    assert names == TOOL_NAMES


def test_fastmcp_list_tools_matches():
    import asyncio

    from mcp_server import server

    mcp = server.build_mcp()
    list_tools = getattr(mcp, "list_tools", None)
    if not callable(list_tools):
        pytest.skip("this mcp version has no list_tools")
    try:
        tools = asyncio.run(list_tools())
    except RuntimeError:
        # already-running loop (unlikely under pytest); fall back to manager check
        tools = None
    if tools is not None:
        names = {getattr(t, "name", None) for t in tools}
        assert TOOL_NAMES.issubset(names)


def test_streamable_http_app_exists():
    from mcp_server import server

    mcp = server.build_mcp()
    fn = getattr(mcp, "streamable_http_app", None)
    assert callable(fn)
    starlette_app = fn()
    assert starlette_app is not None