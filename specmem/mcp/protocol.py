"""JSON-RPC 2.0 / MCP protocol layer for the SpecMem MCP server.

Implements a dual-era server:

- Modern (MCP 2026-07-28): stateless. Every request may carry its protocol
  version in ``params._meta``; ``server/discover`` advertises versions,
  capabilities and identity; list/read results carry ``resultType``,
  ``ttlMs`` and ``cacheScope``. No session or ``initialize`` state is needed.
- Legacy (2025-11-25 and earlier): ``initialize`` is still answered, and
  ``notifications/initialized`` and ``ping`` are accepted. No per-connection
  state is kept, so the legacy handshake changes nothing about later results.

Skills over MCP (SEP-2640) is not implemented; see docs/advanced/mcp-protocol.md.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any


if TYPE_CHECKING:
    from specmem.mcp.server import SpecMemMCPServer


logger = logging.getLogger(__name__)

MODERN_VERSION = "2026-07-28"
LEGACY_VERSION = "2025-11-25"
SUPPORTED_VERSIONS = [MODERN_VERSION, LEGACY_VERSION]

META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"

# JSON-RPC and MCP error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602  # also "resource not found" since 2026-07-28
UNSUPPORTED_PROTOCOL_VERSION = -32022

TLDR_URI = "specmem://tldr"
TOOLS_TTL_MS = 3_600_000
TLDR_TTL_MS = 60_000


def _server_info() -> dict[str, str]:
    try:
        from importlib.metadata import version

        ver = version("specmem")
    except Exception:
        ver = "unknown"
    return {"name": "specmem", "version": ver}


def error_response(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": error}


def _result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    result.setdefault("resultType", "complete")
    meta = result.setdefault("_meta", {})
    meta[META_SERVER_INFO] = _server_info()
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _capabilities() -> dict[str, Any]:
    return {"tools": {}, "resources": {}}


async def handle_message(server: SpecMemMCPServer, message: Any) -> dict[str, Any] | None:
    """Handle one decoded JSON-RPC message.

    Returns the response object, or None for notifications (no ``id``).
    """
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        req_id = message.get("id") if isinstance(message, dict) else None
        return error_response(req_id, INVALID_REQUEST, "Invalid JSON-RPC 2.0 request")

    method = message.get("method")
    if not isinstance(method, str):
        return error_response(message.get("id"), INVALID_REQUEST, "Missing method")

    is_notification = "id" not in message
    req_id = message.get("id")
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return (
            None
            if is_notification
            else error_response(req_id, INVALID_PARAMS, "params must be an object")
        )

    if is_notification:
        # notifications/initialized, notifications/cancelled, ...: nothing to do
        return None

    # Per-request protocol version (modern clients)
    meta = params.get("_meta")
    requested = meta.get(META_VERSION) if isinstance(meta, dict) else None
    if requested is not None and requested not in SUPPORTED_VERSIONS:
        return error_response(
            req_id,
            UNSUPPORTED_PROTOCOL_VERSION,
            "Unsupported protocol version",
            {"supported": SUPPORTED_VERSIONS, "requested": requested},
        )

    try:
        return await _dispatch(server, req_id, method, params)
    except Exception as e:  # pragma: no cover - defensive
        logger.error(f"Unhandled error in {method}: {e}")
        return error_response(req_id, -32603, f"Internal error: {e}")


async def _dispatch(
    server: SpecMemMCPServer, req_id: Any, method: str, params: dict[str, Any]
) -> dict[str, Any]:
    if method == "initialize":
        # Legacy handshake. Negotiate down to a version we know.
        client_version = params.get("protocolVersion")
        version = client_version if client_version in SUPPORTED_VERSIONS else LEGACY_VERSION
        await server.initialize()
        return _result(
            req_id,
            {
                "protocolVersion": version,
                "capabilities": _capabilities(),
                "serverInfo": _server_info(),
            },
        )

    if method == "ping":  # removed in 2026-07-28, still answered for legacy clients
        return _result(req_id, {})

    if method == "server/discover":
        return _result(
            req_id,
            {
                "supportedVersions": SUPPORTED_VERSIONS,
                "capabilities": _capabilities(),
                "instructions": (
                    "SpecMem spec memory. Prefer specmem_cues or specmem_context with "
                    "file paths; read specmem://tldr for pinned specs."
                ),
                "ttlMs": TOOLS_TTL_MS,
                "cacheScope": "public",
            },
        )

    if method == "tools/list":
        return _result(
            req_id,
            {"tools": server.get_tools(), "ttlMs": TOOLS_TTL_MS, "cacheScope": "public"},
        )

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not name:
            return error_response(req_id, INVALID_PARAMS, "tools/call requires a tool name")
        if not isinstance(arguments, dict):
            return error_response(req_id, INVALID_PARAMS, "arguments must be an object")
        if name not in server.get_tool_names():
            return error_response(
                req_id,
                INVALID_PARAMS,
                f"Unknown tool: {name}",
                {"available_tools": server.get_tool_names()},
            )
        payload = await server.handle_tool_call(name, arguments)
        is_error = isinstance(payload, dict) and "error" in payload
        return _result(
            req_id,
            {
                "content": [{"type": "text", "text": json.dumps(payload, default=str)}],
                "structuredContent": payload,
                "isError": is_error,
            },
        )

    if method == "resources/list":
        return _result(
            req_id,
            {
                "resources": [
                    {
                        "uri": TLDR_URI,
                        "name": "tldr",
                        "description": "TL;DR of pinned and key specifications",
                        "mimeType": "text/markdown",
                    }
                ],
                "ttlMs": TLDR_TTL_MS,
                "cacheScope": "private",
            },
        )

    if method == "resources/templates/list":
        return _result(
            req_id, {"resourceTemplates": [], "ttlMs": TOOLS_TTL_MS, "cacheScope": "public"}
        )

    if method == "resources/read":
        uri = params.get("uri")
        if uri != TLDR_URI:
            return error_response(
                req_id, INVALID_PARAMS, f"Resource not found: {uri}", {"uri": uri}
            )
        payload = await server.handle_tool_call("specmem_tldr", {})
        if "error" in payload:
            return error_response(req_id, -32603, payload.get("message", "TL;DR failed"))
        return _result(
            req_id,
            {
                "contents": [
                    {
                        "uri": TLDR_URI,
                        "mimeType": "text/markdown",
                        "text": str(payload.get("summary", "")),
                    }
                ],
                "ttlMs": TLDR_TTL_MS,
                "cacheScope": "private",
            },
        )

    return error_response(req_id, METHOD_NOT_FOUND, f"Method not found: {method}")


async def handle_line(server: SpecMemMCPServer, line: str) -> dict[str, Any] | None:
    """Decode one stdio line and handle it (parse errors yield a -32700 response)."""
    try:
        message = json.loads(line)
    except json.JSONDecodeError as e:
        return error_response(None, PARSE_ERROR, f"Parse error: {e}")
    return await handle_message(server, message)
