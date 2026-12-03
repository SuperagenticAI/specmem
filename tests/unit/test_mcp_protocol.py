"""Unit tests for the MCP 2026-07-28 / JSON-RPC 2.0 protocol layer."""

import json
from typing import Any

import pytest

from specmem.mcp import protocol
from specmem.mcp.protocol import handle_line, handle_message


class FakeServer:
    def __init__(self) -> None:
        self.initialized = False

    async def initialize(self) -> dict[str, Any]:
        self.initialized = True
        return {"status": "initialized"}

    def get_tools(self) -> list[dict[str, Any]]:
        return [{"name": "specmem_tldr", "description": "d", "inputSchema": {"type": "object"}}]

    def get_tool_names(self) -> list[str]:
        return ["specmem_tldr", "specmem_query"]

    async def handle_tool_call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "specmem_query":
            return {"error": "tool_error", "message": "boom"}
        return {"summary": "pinned specs"}


MODERN_META = {"_meta": {protocol.META_VERSION: "2026-07-28"}}


def req(method: str, params: dict[str, Any] | None = None, id_: Any = 1) -> dict[str, Any]:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


@pytest.fixture
def server() -> FakeServer:
    return FakeServer()


async def test_discover_modern(server: FakeServer) -> None:
    resp = await handle_message(server, req("server/discover", dict(MODERN_META)))
    result = resp["result"]
    assert resp["jsonrpc"] == "2.0" and resp["id"] == 1
    assert result["resultType"] == "complete"
    assert "2026-07-28" in result["supportedVersions"]
    assert result["ttlMs"] > 0 and result["cacheScope"] in {"public", "private"}
    assert "io.modelcontextprotocol/serverInfo" in result["_meta"]
    assert not server.initialized  # stateless: no initialize needed


async def test_discover_without_meta(server: FakeServer) -> None:
    resp = await handle_message(server, req("server/discover"))
    assert "result" in resp


async def test_unsupported_version_error(server: FakeServer) -> None:
    params = {"_meta": {protocol.META_VERSION: "1900-01-01"}}
    resp = await handle_message(server, req("tools/list", params))
    assert resp["error"]["code"] == -32022
    assert resp["error"]["data"]["requested"] == "1900-01-01"
    assert "2026-07-28" in resp["error"]["data"]["supported"]


async def test_tools_list_cache_hints_without_session(server: FakeServer) -> None:
    resp = await handle_message(server, req("tools/list", dict(MODERN_META)))
    result = resp["result"]
    assert result["tools"][0]["name"] == "specmem_tldr"
    assert result["ttlMs"] == protocol.TOOLS_TTL_MS
    assert result["cacheScope"] == "public"
    assert result["resultType"] == "complete"
    assert not server.initialized


async def test_tools_call_content_array(server: FakeServer) -> None:
    params = {"name": "specmem_tldr", "arguments": {}, **MODERN_META}
    result = (await handle_message(server, req("tools/call", params)))["result"]
    assert result["isError"] is False
    assert result["content"][0]["type"] == "text"
    assert json.loads(result["content"][0]["text"]) == {"summary": "pinned specs"}
    assert result["structuredContent"] == {"summary": "pinned specs"}


async def test_tools_call_tool_failure_sets_is_error(server: FakeServer) -> None:
    params = {"name": "specmem_query", "arguments": {"query": "x"}}
    result = (await handle_message(server, req("tools/call", params)))["result"]
    assert result["isError"] is True


async def test_tools_call_unknown_tool_is_invalid_params(server: FakeServer) -> None:
    resp = await handle_message(server, req("tools/call", {"name": "nope"}))
    assert resp["error"]["code"] == -32602


async def test_tools_call_missing_name(server: FakeServer) -> None:
    resp = await handle_message(server, req("tools/call", {}))
    assert resp["error"]["code"] == -32602


async def test_initialize_legacy_still_works(server: FakeServer) -> None:
    params = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "c"}}
    result = (await handle_message(server, req("initialize", params)))["result"]
    assert result["protocolVersion"] == "2025-11-25"
    assert "tools" in result["capabilities"]
    assert result["serverInfo"]["name"] == "specmem"
    assert server.initialized


async def test_initialize_unknown_version_negotiates_down(server: FakeServer) -> None:
    result = (await handle_message(server, req("initialize", {"protocolVersion": "2024-01-01"})))[
        "result"
    ]
    assert result["protocolVersion"] in protocol.SUPPORTED_VERSIONS


async def test_notification_gets_no_response(server: FakeServer) -> None:
    msg = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert await handle_message(server, msg) is None


async def test_ping_legacy(server: FakeServer) -> None:
    assert (await handle_message(server, req("ping")))["result"]["resultType"] == "complete"


async def test_method_not_found(server: FakeServer) -> None:
    assert (await handle_message(server, req("bogus/method")))["error"]["code"] == -32601


async def test_resources_list_and_read(server: FakeServer) -> None:
    listed = (await handle_message(server, req("resources/list", dict(MODERN_META))))["result"]
    assert listed["resources"][0]["uri"] == protocol.TLDR_URI
    assert "ttlMs" in listed and "cacheScope" in listed
    read = (await handle_message(server, req("resources/read", {"uri": protocol.TLDR_URI})))[
        "result"
    ]
    assert read["contents"][0]["text"] == "pinned specs"
    assert read["cacheScope"] == "private"


async def test_resource_not_found_is_invalid_params(server: FakeServer) -> None:
    resp = await handle_message(server, req("resources/read", {"uri": "specmem://missing"}))
    assert resp["error"]["code"] == -32602


async def test_invalid_request_shape(server: FakeServer) -> None:
    assert (await handle_message(server, {"id": 3, "method": "tools/list"}))["error"][
        "code"
    ] == -32600
    assert (await handle_message(server, [1, 2]))["error"]["code"] == -32600


async def test_parse_error_line(server: FakeServer) -> None:
    resp = await handle_line(server, "{not json")
    assert resp["error"]["code"] == -32700 and resp["id"] is None


async def test_string_ids_round_trip(server: FakeServer) -> None:
    resp = await handle_message(server, req("tools/list", None, id_="abc"))
    assert resp["id"] == "abc"
