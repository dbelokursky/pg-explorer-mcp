"""JSON-RPC 2.0 and both MCP eras for a server that only offers tools.

Legacy revisions 2024-11-05 to 2025-11-25 open with an initialize handshake;
this server answers it and then serves ping, tools/list and tools/call.
Revision 2026-07-28 has no handshake: every request names its protocol
version in params._meta, and server/discover tells a client what this server
speaks. Each request picks its era by itself, so both kinds of clients work.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from typing import Any, NoReturn

from . import __version__
from .i18n import t
from .tools import Tool, ToolError

log = logging.getLogger(__name__)

# A message longer than any real MCP message: answering one error line is better than buffering it all.
MAX_MESSAGE_BYTES = 8 * 1024 * 1024

# Legacy protocol revisions, agreed through initialize, newest first.
SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
# Modern revisions, named by every request in params._meta.
MODERN_PROTOCOL_VERSIONS = ("2026-07-28",)

META_PROTOCOL_VERSION = "io.modelcontextprotocol/protocolVersion"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"
LIST_TTL_MS = 3_600_000  # the tool list never changes while the process runs

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
UNSUPPORTED_PROTOCOL_VERSION = -32022

Handler = Callable[[dict[str, Any]], dict[str, Any]]


class InvalidParamsError(Exception):
    """The request's params are unusable; answered with JSON-RPC error -32602."""


def negotiate_protocol_version(requested: Any) -> str:
    """Choose the protocol revision to put in the initialize reply.

    `requested` is the raw params.protocolVersion from the client. It comes over
    the wire, so it can be a revision listed in SUPPORTED_PROTOCOL_VERSIONS, one
    this server has never heard of (newer or older), or not a string at all.

    MCP lifecycle rules: if the server supports the requested revision it MUST
    answer with the same one; otherwise it MUST answer with another revision it
    supports, which SHOULD be its latest. The client then decides whether it can
    work with that answer or disconnects.
    """
    if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    # Unknown, missing or malformed: offer our latest and let the client decide.
    # Rejecting would lock out a sloppy client that may well speak our revision.
    return SUPPORTED_PROTOCOL_VERSIONS[0]


class Server:
    """Turns one incoming JSON-RPC line into at most one reply line."""

    def __init__(
        self,
        tools: list[Tool],
        name: str = "pg-explorer-mcp",
        version: str = __version__,
        instructions: str | None = None,
    ) -> None:
        self._instructions = instructions
        self._tools = {tool.name: tool for tool in tools}
        self._order = [tool.name for tool in tools]
        self._info = {"name": name, "version": version}
        self._legacy: dict[str, Handler] = {
            "initialize": self._initialize,
            "ping": lambda _params: {},
            "server/discover": self._discover,
            "tools/list": self._tools_list,
            "tools/call": self._tools_call,
        }
        # Revision 2026-07-28 removed ping and the handshake.
        self._modern: dict[str, Handler] = {
            "server/discover": self._discover,
            "tools/list": self._tools_list,
            "tools/call": self._tools_call,
        }

    def handle_line(self, line: bytes) -> bytes | None:
        """One line in, at most one reply line out."""
        # The limit is on the message: the newline that ends its line is not part of it. A message of exactly
        # MAX_MESSAGE_BYTES comes out of the transport with its newline, one byte more, and is taken.
        size = len(line) - 1 if line.endswith(b"\n") else len(line)
        if size > MAX_MESSAGE_BYTES:
            return _encode(_error(None, PARSE_ERROR, f"Parse error: the message exceeds {MAX_MESSAGE_BYTES} bytes"))
        try:
            message = json.loads(line, parse_constant=_reject_constant)
        except (ValueError, RecursionError):  # nested deeper than the scanner goes, a line raises RecursionError
            return _encode(_error(None, PARSE_ERROR, "Parse error: the line is not valid JSON"))
        if isinstance(message, list):
            # Batches exist only in revision 2025-03-26; answering them costs nothing. An empty
            # batch is answered with one Invalid Request object, as JSON-RPC 2.0 prescribes.
            if not message:
                return _encode(_error(None, INVALID_REQUEST, "Invalid request: the batch is empty"))
            replies = [reply for reply in map(self.handle, message) if reply is not None]
            return _encode(replies) if replies else None
        reply = self.handle(message)
        return None if reply is None else _encode(reply)

    def handle(self, message: Any) -> dict[str, Any] | None:
        """One message: the era's handler answers it, or None needs no reply."""
        if not isinstance(message, dict):
            return _error(None, INVALID_REQUEST, "Invalid request: expected a JSON object")
        method = message.get("method")
        if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
            if "result" in message or "error" in message:
                return None  # a response, but this server never sends requests
            return _error(message.get("id"), INVALID_REQUEST, "Invalid request: expected JSON-RPC 2.0 with a method")
        if "id" not in message:
            return None  # notifications (initialized, cancelled, ...) need no reply
        msg_id = message["id"]
        if isinstance(msg_id, float) and not math.isfinite(msg_id):
            # 1e400 on the wire is a float past every number there is: echoed back, it is not JSON.
            return _error(None, INVALID_REQUEST, "Invalid request: id must be a finite number")
        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error(msg_id, INVALID_PARAMS, "params must be an object")

        raw_meta = params.get("_meta")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        version = meta.get(META_PROTOCOL_VERSION)
        modern = version is not None and method != "initialize"
        if modern and version not in MODERN_PROTOCOL_VERSIONS:
            data = {"supported": list(MODERN_PROTOCOL_VERSIONS), "requested": version}
            return _error(msg_id, UNSUPPORTED_PROTOCOL_VERSION, "Unsupported protocol version", data)
        handler = (self._modern if modern else self._legacy).get(method)
        if handler is None:
            return _error(msg_id, METHOD_NOT_FOUND, f"Method not found: {method}")
        try:
            result = handler(params)
        except InvalidParamsError as exc:
            return _error(msg_id, INVALID_PARAMS, str(exc))
        except Exception:
            log.exception("%s failed", method)
            return _error(msg_id, INTERNAL_ERROR, f"Internal error in {method}; details are in the server log")
        if modern or method == "server/discover":
            result = self._modern_result(method, result)
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def _modern_result(self, method: str, result: dict[str, Any]) -> dict[str, Any]:
        """Revision 2026-07-28 wants resultType, the server's identity and cache hints for lists."""
        decorated = dict(result, resultType="complete", _meta={META_SERVER_INFO: self._info})
        if method in ("server/discover", "tools/list"):
            decorated.update(ttlMs=LIST_TTL_MS, cacheScope="private")
        return decorated

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        version = negotiate_protocol_version(requested)
        client = params.get("clientInfo")
        client_name = client.get("name") if isinstance(client, dict) else None
        log.info(
            "initialize from %s: asked for %s, answering %s",
            client_name or "unknown client",
            requested,
            version,
        )
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": self._info,
            "instructions": self._instructions or t("server.instructions"),
        }

    def _discover(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "supportedVersions": list(MODERN_PROTOCOL_VERSIONS),
            "capabilities": {"tools": {"listChanged": False}},
            "instructions": self._instructions or t("server.instructions"),
        }

    def _tools_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"tools": [self._tools[name].describe() for name in self._order]}

    def _tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        tool = self._tools.get(name) if isinstance(name, str) else None
        if tool is None:
            raise InvalidParamsError(f"Unknown tool: {name!r}. Available tools: {', '.join(self._order)}")
        try:
            text, is_error = tool.call(params.get("arguments")), False
        except ToolError as exc:
            text, is_error = str(exc), True
        return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _reject_constant(name: str) -> NoReturn:
    """json.loads accepts NaN and Infinity, which are not JSON.

    Echoing one back would produce a line that is not valid JSON for a strict client, so a
    message holding one is a parse error.
    """
    raise ValueError(f"{name} is not valid JSON")


def _error(msg_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": error}


# What answers a reply that cannot be encoded: an id or a protocol version nested past where the encoder goes
# (the decoder goes deeper), or a number that is not JSON. Flat and ASCII, so it encodes whatever happened,
# and it is one object even for a batch: there is no telling which request's reply was lost.
UNENCODABLE_REPLY = json.dumps(
    _error(None, INTERNAL_ERROR, "Internal error: the reply cannot be encoded"),
    ensure_ascii=True,
    separators=(",", ":"),
).encode("ascii")


def _encode(payload: Any) -> bytes:
    """The payload as one ASCII line; a payload json cannot take is answered by UNENCODABLE_REPLY.

    ensure_ascii escapes everything beyond ASCII and json never emits raw
    newlines, so one reply is always exactly one ASCII line.

    Total, because the output seam is where the server is the most exposed: a line the decoder takes
    (an id nested just short of its limit) can be one the encoder refuses, and handle_line catches
    the decoder alone. Raised from here, the error went out of main() and the process died with it,
    and every request after went unanswered.
    """
    try:
        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    except (RecursionError, TypeError, ValueError) as exc:
        log.error("the reply cannot be encoded (%s: %s); answering an internal error", type(exc).__name__, exc)
        return UNENCODABLE_REPLY
