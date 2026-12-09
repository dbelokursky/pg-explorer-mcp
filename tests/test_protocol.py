from __future__ import annotations

import contextlib
import json
from typing import Any

import pytest

from pg_explorer_mcp import protocol
from pg_explorer_mcp.budget import DEFAULT_BUDGET
from pg_explorer_mcp.protocol import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    LIST_TTL_MS,
    MAX_MESSAGE_BYTES,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    SUPPORTED_PROTOCOL_VERSIONS,
    UNENCODABLE_REPLY,
    UNSUPPORTED_PROTOCOL_VERSION,
    InvalidParamsError,
    Server,
    _encode,
    _error,
    negotiate_protocol_version,
)
from pg_explorer_mcp.tools import Tool, ToolError
from tests.helpers import (
    BACK,
    MODERN_META,
    ONE_LINE,
    REFUSED,
    echoed,
    how_answered,
    least_depth_that,
    nested_json,
    request_with_id,
    rpc,
    sized_ping,
    strict_json,
)


def _fail(args: dict[str, Any]) -> str:  # noqa: ARG001
    raise ToolError('relation "order" does not exist; did you mean "orders"?')


def _crash(args: dict[str, Any]) -> str:  # noqa: ARG001
    raise RuntimeError("bug")


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    """A server with fake tools; version negotiation and the response budget are out of the way."""
    monkeypatch.setattr(protocol, "negotiate_protocol_version", lambda requested: "2025-06-18")  # noqa: ARG005
    monkeypatch.setattr("pg_explorer_mcp.tools.fit_to_budget", lambda lines, budget: lines)  # noqa: ARG005
    return Server(
        [
            Tool(
                "echo",
                "Echo",
                "Echo the text back",
                {"text": {"type": "string"}},
                lambda args: "echo: " + args.get("text", ""),
            ),
            Tool("fail", "Fail", "Always fails", {}, _fail),
            Tool(
                "need", "Need", "Needs x", {"x": {"type": "string"}}, lambda args: ["got " + args["x"]], required=("x",)
            ),
            Tool("crash", "Crash", "Has a bug", {}, _crash),
        ]
    )


def roundtrip(server: Server, message: Any) -> Any:
    reply = server.handle_line(json.dumps(message, ensure_ascii=False).encode("utf-8"))
    assert reply is not None
    return json.loads(reply)


def call(server: Server, method: str, params: dict[str, Any] | None = None) -> Any:
    return roundtrip(server, rpc(1, method, params))


class TestLegacyProtocol:
    """Revisions 2024-11-05 to 2025-11-25: initialize first, then tools."""

    def test_initialize_announces_tools_and_instructions(self, server: Server) -> None:
        result = call(server, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})["result"]
        assert result["protocolVersion"] == "2025-06-18"
        assert result["capabilities"] == {"tools": {"listChanged": False}}
        assert result["serverInfo"]["name"] == "pg-explorer-mcp"
        assert "status" in result["instructions"]

    def test_tools_list_keeps_registration_order_and_marks_tools_read_only(self, server: Server) -> None:
        tools = call(server, "tools/list")["result"]["tools"]
        assert [tool["name"] for tool in tools] == ["echo", "fail", "need", "crash"]
        assert all(tool["annotations"]["readOnlyHint"] for tool in tools)
        # Only what a client acts on: the other hints mean something for tools that write, and the title
        # sits where clients of every protocol version find it.
        assert {key for tool in tools for key in tool} == {"name", "description", "inputSchema", "annotations"}
        assert {key for tool in tools for key in tool["annotations"]} == {"title", "readOnlyHint", "openWorldHint"}
        assert all(tool["inputSchema"]["additionalProperties"] is False for tool in tools)
        assert tools[2]["inputSchema"]["required"] == ["x"]
        assert "required" not in tools[0]["inputSchema"]

    def test_tools_call_returns_text_content(self, server: Server) -> None:
        result = call(server, "tools/call", {"name": "echo", "arguments": {"text": "привет"}})["result"]
        assert result == {"content": [{"type": "text", "text": "echo: привет"}], "isError": False}

    @pytest.mark.parametrize(
        ("arguments", "fragment"),
        [
            ({"txt": "x"}, "Allowed: text"),
            ("not an object", "arguments must be a JSON object"),
        ],
    )
    def test_bad_arguments_reach_the_model_as_is_error_results(
        self, server: Server, arguments: Any, fragment: str
    ) -> None:
        result = call(server, "tools/call", {"name": "echo", "arguments": arguments})["result"]
        assert result["isError"] is True
        assert fragment in result["content"][0]["text"]

    def test_missing_required_argument_is_a_tool_error(self, server: Server) -> None:
        result = call(server, "tools/call", {"name": "need", "arguments": {}})["result"]
        assert result["isError"] is True
        assert "Missing argument(s): x" in result["content"][0]["text"]

    def test_tool_failure_reaches_the_model_as_is_error_result(self, server: Server) -> None:
        result = call(server, "tools/call", {"name": "fail", "arguments": {}})["result"]
        assert result["isError"] is True
        assert 'did you mean "orders"' in result["content"][0]["text"]

    def test_bug_in_a_tool_is_an_internal_error_without_details(self, server: Server) -> None:
        error = call(server, "tools/call", {"name": "crash", "arguments": {}})["error"]
        assert error == {
            "code": INTERNAL_ERROR,
            "message": "Internal error in tools/call; details are in the server log",
        }

    def test_unknown_tool_is_invalid_params(self, server: Server) -> None:
        error = call(server, "tools/call", {"name": "drop_table", "arguments": {}})["error"]
        assert error["code"] == INVALID_PARAMS
        assert "echo, fail, need, crash" in error["message"]

    def test_unknown_method_is_method_not_found(self, server: Server) -> None:
        assert call(server, "resources/list")["error"]["code"] == METHOD_NOT_FOUND

    def test_ping_returns_an_empty_result(self, server: Server) -> None:
        assert call(server, "ping")["result"] == {}

    @pytest.mark.parametrize(
        ("message", "code"),
        [
            ([1, 2], INVALID_REQUEST),
            ({"id": 1, "method": "ping"}, INVALID_REQUEST),
            ({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": [1]}, INVALID_PARAMS),
        ],
        ids=["not-an-object", "no-jsonrpc", "params-not-an-object"],
    )
    def test_malformed_requests_get_json_rpc_errors(self, server: Server, message: Any, code: int) -> None:
        reply = roundtrip(server, message)
        errors = reply if isinstance(reply, list) else [reply]
        assert {error["error"]["code"] for error in errors} == {code}

    def test_garbage_is_a_parse_error(self, server: Server) -> None:
        reply = server.handle_line(b"{not json")
        assert reply is not None
        assert json.loads(reply)["error"]["code"] == PARSE_ERROR

    def test_a_line_nested_deeper_than_the_scanner_goes_is_a_parse_error_and_the_server_goes_on(
        self, server: Server
    ) -> None:
        """json.loads of a deeply nested line raises RecursionError, not ValueError: main() died on it, and the agent
        lost its server. A thousand is enough on Python 3.9; the C recursion limit of the scanner on 3.14 is past
        50 000, so a million, still 2 MB."""
        deep = b"[" * 1_000_000 + b"]" * 1_000_000
        with pytest.raises(RecursionError):
            json.loads(deep)  # the premise
        reply = server.handle_line(deep)
        assert reply is not None
        assert json.loads(reply)["error"] == {"code": PARSE_ERROR, "message": "Parse error: the line is not valid JSON"}
        assert [tool["name"] for tool in call(server, "tools/list")["result"]["tools"]] == [
            "echo",
            "fail",
            "need",
            "crash",
        ]

    @pytest.mark.parametrize(
        "message",
        [
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 9, "result": {}},
            [{"jsonrpc": "2.0", "method": "notifications/cancelled"}],
        ],
        ids=["notification", "response", "batch-of-notifications"],
    )
    def test_messages_that_need_no_reply_get_none(self, server: Server, message: Any) -> None:
        assert server.handle_line(json.dumps(message).encode()) is None

    def test_batch_gets_a_batch_reply(self, server: Server) -> None:
        replies = roundtrip(server, [rpc(1, "ping"), rpc(2, "tools/list")])
        assert [reply["id"] for reply in replies] == [1, 2]

    def test_an_empty_batch_is_answered_with_one_invalid_request(self, server: Server) -> None:
        # JSON-RPC 2.0: an empty batch is not a silence case, it is one Invalid Request object.
        reply = server.handle_line(b"[]")
        assert reply is not None
        assert json.loads(reply) == {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": INVALID_REQUEST, "message": "Invalid request: the batch is empty"},
        }

    @pytest.mark.parametrize("line", [b'{"jsonrpc": "2.0", "id": NaN, "method": "ping"}', b"[Infinity]"])
    def test_nan_and_infinity_are_parse_errors_not_replies_that_echo_them(self, server: Server, line: bytes) -> None:
        # json.loads accepts them, but they are not JSON: a reply echoing one would be a line no
        # strict client can read back.
        reply = server.handle_line(line)
        assert reply is not None
        assert json.loads(reply)["error"]["code"] == PARSE_ERROR

    def test_a_message_beyond_the_size_limit_gets_one_error_line(self, server: Server) -> None:
        line = b'{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"x": "' + b"a" * (MAX_MESSAGE_BYTES) + b'"}}'
        reply = server.handle_line(line)
        assert reply is not None
        assert json.loads(reply)["error"]["code"] == PARSE_ERROR
        assert "exceeds" in json.loads(reply)["error"]["message"]

    @pytest.mark.parametrize("ending", [b"", b"\n"], ids=["the-last-line-without-a-newline", "newline-terminated"])
    def test_a_message_of_exactly_the_limit_is_taken_and_one_byte_more_is_not(
        self, server: Server, ending: bytes
    ) -> None:
        """The limit is on the message, not on its line. The newline that ends the line was counted in it: a message of
        exactly MAX_MESSAGE_BYTES bytes arrives from the transport with its newline, one byte more than the limit, and
        was refused as exceeding it. One byte under the limit and the limit itself are answered; one byte more is the
        parse error every longer message gets."""
        for size in (MAX_MESSAGE_BYTES - 1, MAX_MESSAGE_BYTES):
            assert server.handle_line(sized_ping(size) + ending) == b'{"jsonrpc":"2.0","id":1,"result":{}}'
        refused = server.handle_line(sized_ping(MAX_MESSAGE_BYTES + 1) + ending)
        assert refused is not None
        assert json.loads(refused)["error"]["code"] == PARSE_ERROR
        assert "exceeds" in json.loads(refused)["error"]["message"]

    def test_reply_is_one_ascii_line_whatever_the_tool_returns(self, server: Server) -> None:
        message = rpc(7, "tools/call", {"name": "echo", "arguments": {"text": "таблица\nзаказы"}})
        reply = server.handle_line(json.dumps(message).encode("utf-8"))
        assert reply is not None
        assert reply.isascii()
        assert b"\n" not in reply
        assert json.loads(reply)["result"]["content"][0]["text"] == "echo: таблица\nзаказы"


class TestModernProtocol:
    """Revision 2026-07-28: no handshake, the protocol version rides on every request."""

    def modern(self, server: Server, method: str, **params: Any) -> Any:
        return call(server, method, dict(MODERN_META, **params))

    def test_discover_names_the_modern_revision_and_the_server(self, server: Server) -> None:
        result = self.modern(server, "server/discover")["result"]
        assert result["resultType"] == "complete"
        assert result["supportedVersions"] == ["2026-07-28"]
        assert result["capabilities"] == {"tools": {"listChanged": False}}
        assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "pg-explorer-mcp"
        assert "status" in result["instructions"]
        assert (result["ttlMs"], result["cacheScope"]) == (LIST_TTL_MS, "private")

    def test_tools_work_without_initialize(self, server: Server) -> None:
        listing = self.modern(server, "tools/list")["result"]
        assert listing["resultType"] == "complete"
        assert [tool["name"] for tool in listing["tools"]] == ["echo", "fail", "need", "crash"]
        assert (listing["ttlMs"], listing["cacheScope"]) == (LIST_TTL_MS, "private")
        called = self.modern(server, "tools/call", name="echo", arguments={"text": "hi"})["result"]
        assert called["resultType"] == "complete"
        assert called["content"] == [{"type": "text", "text": "echo: hi"}]
        assert "ttlMs" not in called

    def test_unsupported_revision_lists_the_supported_ones(self, server: Server) -> None:
        error = call(server, "tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}})[
            "error"
        ]
        assert error["code"] == UNSUPPORTED_PROTOCOL_VERSION
        assert error["data"] == {"supported": ["2026-07-28"], "requested": "1900-01-01"}

    def test_ping_is_gone_in_the_modern_revision(self, server: Server) -> None:
        assert self.modern(server, "ping")["error"]["code"] == METHOD_NOT_FOUND

    def test_legacy_requests_keep_their_old_shape(self, server: Server) -> None:
        listing = call(server, "tools/list")["result"]
        assert "resultType" not in listing
        assert "ttlMs" not in listing

    def test_discover_without_meta_is_still_answered(self, server: Server) -> None:
        assert call(server, "server/discover")["result"]["supportedVersions"] == ["2026-07-28"]


class TestTheOutputSeam:
    """A reply the encoder cannot take is answered by the one line that always encodes, and the server goes on.

    json's decoder and encoder have limits of their own, one just above the other: an id nested one level short
    of the decoder's limit is taken in, and its echo is past the encoder's. handle_line caught the decoder
    alone, so the encoder's RecursionError went out of main(): in the real process every request after went
    unanswered. The depths are never written down here: the limits move with the Python (about 990 on 3.9,
    from 58 000 upwards on 3.14) and, on 3.9, with every frame on the stack. So each test asks the server
    through one chain of frames, always the same, and reads the answers as bytes."""

    @pytest.fixture
    def near_the_decoder_limit(self, server: Server) -> int:
        """About the least depth of a nested id the decoder refuses, from this fixture's own frames.

        A test's calls sit a few frames elsewhere, which on 3.9 is a few levels: the tests look around this
        number for the window between the limits instead of trusting it to the level."""

        def decodes(depth: int) -> bool:
            reply = server.handle_line(request_with_id(nested_json(depth, "dict")))
            assert reply is not None
            return b'"code":-32700' not in reply

        return least_depth_that(decodes)

    def test_an_id_from_the_window_between_the_limits_is_answered_and_the_server_goes_on(
        self, server: Server, near_the_decoder_limit: int
    ) -> None:
        """The window: json.loads takes the line, json.dumps of its echo raises RecursionError. Dicts, where the
        encoder's limit is far below the decoder's on 3.14 too, so the window is there on every Python."""

        def ask(line: bytes) -> bytes | None:
            return server.handle_line(line)

        def outcome(line: bytes, echo: bytes) -> int:
            """How the line was answered; every line of this test goes through these same two frames."""
            reply = ask(line)
            assert reply is not None
            return how_answered(reply, echo)

        window: list[int] = []
        for depth in range(near_the_decoder_limit - 20, near_the_decoder_limit + 21):
            nested = nested_json(depth, "dict")
            if outcome(request_with_id(nested), echoed(nested)) == ONE_LINE:
                window.append(depth)
        assert window  # the window is real on this Python: taken in, and its echo refused
        top = window[-1]
        assert outcome(request_with_id(nested_json(top + 1, "dict")), b"") == REFUSED  # above it the decoder stops
        assert strict_json(UNENCODABLE_REPLY) == _error(
            None, INTERNAL_ERROR, "Internal error: the reply cannot be encoded"
        )
        # The batch is one level around the request, params and _meta two around the version asked for.
        assert outcome(b"[" + request_with_id(nested_json(top - 1, "dict")) + b"]", b"") == ONE_LINE
        assert (
            outcome(
                b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{"_meta":{'
                b'"io.modelcontextprotocol/protocolVersion":' + nested_json(top - 2, "dict") + b"}}}",
                b"",
            )
            == ONE_LINE
        )
        assert [tool["name"] for tool in call(server, "tools/list")["result"]["tools"]] == [
            "echo",
            "fail",
            "need",
            "crash",
        ]

    @pytest.mark.parametrize("kind", ["list", "dict"])
    def test_every_depth_around_the_limits_is_answered_with_json_and_the_server_goes_on(
        self, server: Server, kind: str
    ) -> None:
        """A sweep over both kinds of nesting: below both limits the id comes back, between them comes the one
        error line, past the decoder's a parse error — in that order, never an exception, never a line that is
        not JSON. The limit is asked for each kind apart: on Windows with 3.14 the two are not the same."""

        def ask(line: bytes) -> bytes | None:
            return server.handle_line(line)

        def outcome(line: bytes, echo: bytes) -> int:
            """How the line was answered; every line of this test goes through these same two frames."""
            reply = ask(line)
            assert reply is not None
            return how_answered(reply, echo)

        def decodes(depth: int) -> bool:
            nested = nested_json(depth, kind)
            return outcome(request_with_id(nested), echoed(nested)) != REFUSED

        near = least_depth_that(decodes)  # asked three frames deeper than the sweep goes: a few levels lower on 3.9
        outcomes = []
        for depth in range(near - 24, near + 25):
            nested = nested_json(depth, kind)
            outcomes.append(outcome(request_with_id(nested), echoed(nested)))
        assert outcomes == sorted(outcomes)  # echoed, then the one line, then the parse error
        assert outcomes[-1] == REFUSED
        if kind == "dict":  # with lists the window is one level, where a platform's frames may leave none
            assert ONE_LINE in outcomes
        far_below = max(1, near // 4)  # a quarter of the decoder's limit: under the encoder's on every platform
        nested = nested_json(far_below, kind)
        assert outcome(request_with_id(nested), echoed(nested)) == BACK
        assert call(server, "ping")["result"] == {}

    @pytest.mark.parametrize("number", [b"1e400", b"-1e400", b"1e309", b"999e999"])
    def test_an_id_past_every_number_is_an_invalid_request(self, server: Server, number: bytes) -> None:
        """1e400 on the wire is a float that is infinite: echoed back it was written as Infinity, which is not JSON."""
        reply = server.handle_line(b'{"jsonrpc":"2.0","id":' + number + b',"method":"ping"}')
        assert reply is not None
        assert strict_json(reply) == {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": INVALID_REQUEST, "message": "Invalid request: id must be a finite number"},
        }

    def test_a_long_whole_number_is_still_an_id(self, server: Server) -> None:
        reply = server.handle_line(b'{"jsonrpc":"2.0","id":123456789012345678901234567890,"method":"ping"}')
        assert reply is not None
        assert strict_json(reply)["id"] == 123456789012345678901234567890

    def test_a_non_finite_id_in_a_batch_is_refused_in_its_place(self, server: Server) -> None:
        reply = server.handle_line(b'[{"jsonrpc":"2.0","id":1e400,"method":"ping"},' + request_with_id(b"7") + b"]")
        assert reply is not None
        assert [answer["id"] for answer in strict_json(reply)] == [None, 7]

    def test_a_non_finite_number_elsewhere_gets_the_line_that_always_encodes(self, server: Server) -> None:
        """The version asked for is echoed in data.requested; it is not written as Infinity."""
        reply = server.handle_line(
            b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{"_meta":{'
            b'"io.modelcontextprotocol/protocolVersion":1e400}}}'
        )
        assert reply == UNENCODABLE_REPLY


def test_encode_answers_the_one_line_for_what_json_cannot_take() -> None:
    """Every way json.dumps refuses a payload: a type, a number that is not JSON, a depth."""
    assert _encode({"x": b"bytes"}) == UNENCODABLE_REPLY
    assert _encode({"x": float("inf")}) == UNENCODABLE_REPLY
    assert _encode({"x": float("-inf")}) == UNENCODABLE_REPLY
    assert _encode({"x": float("nan")}) == UNENCODABLE_REPLY
    assert _encode({"x": 1.5}) == b'{"x":1.5}'
    assert UNENCODABLE_REPLY.isascii()
    assert b"\n" not in UNENCODABLE_REPLY

    def nested(depth: int) -> Any:
        value: Any = 0
        for _ in range(depth):
            value = [value]
        return value

    limit = least_depth_that(lambda depth: _encode(nested(depth)) != UNENCODABLE_REPLY)
    assert limit > 64
    whole = b"[" * (limit - 1) + b"0" + b"]" * (limit - 1)
    assert _encode(nested(limit - 1)) == whole  # one level short of it the payload goes out whole


def test_every_tool_answer_goes_through_the_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[list[str], int]] = []

    def fake_budget(lines: list[str], budget: int) -> list[str]:
        seen.append((lines, budget))
        return ["… cut"]

    monkeypatch.setattr("pg_explorer_mcp.tools.fit_to_budget", fake_budget)
    tool = Tool("echo", "Echo", "Echo", {"text": {"type": "string"}}, lambda args: "echo: " + args["text"])
    assert tool.call({"text": "hi"}) == "… cut"
    assert seen == [(["echo: hi"], DEFAULT_BUDGET)]


class TestNegotiation:
    """The real negotiate_protocol_version, per the MCP lifecycle rules."""

    @pytest.mark.parametrize("version", SUPPORTED_PROTOCOL_VERSIONS)
    def test_supported_revision_is_echoed(self, version: str) -> None:
        assert negotiate_protocol_version(version) == version

    @pytest.mark.parametrize("version", ["2099-01-01", "2024-01-01", "", "2026-07-28"])
    def test_unknown_revision_gets_the_latest_supported(self, version: str) -> None:
        assert negotiate_protocol_version(version) == SUPPORTED_PROTOCOL_VERSIONS[0]

    @pytest.mark.parametrize("value", [None, 20250618, ["2025-06-18"]])
    def test_value_that_is_not_a_revision_is_answered(self, value: object) -> None:
        with contextlib.suppress(InvalidParamsError):  # rejecting would also follow the rules
            assert negotiate_protocol_version(value) in SUPPORTED_PROTOCOL_VERSIONS
