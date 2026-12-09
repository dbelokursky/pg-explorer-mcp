"""What the tests of scripts/agent_eval.py share: its scenarios by name, a line of the query log and what Qwen Code
prints — for the file that reads them (tests/test_agent_eval.py) and the one that runs a question against stand-ins
(tests/test_agent_eval_run.py)."""

from __future__ import annotations

import json
from typing import Any

import agent_eval

BY_NAME = {scenario.name: scenario for scenario in (*agent_eval.SCENARIOS, *agent_eval.STAND_SCENARIOS)}
BASE_URL = "http://box:11434/v1"
PASSWORD = r"de:m\o"  # noqa: S105 (a colon and a backslash, which the password file escapes)
MODELS: list[dict[str, Any]] = [
    {"name": "qwen3-embedding:latest", "capabilities": ["tools", "embedding"]},
    {"name": "qwen3:8b", "capabilities": ["tools", "thinking"]},
    {"name": "gemma3:latest"},
]


def line(tool: str, arguments: dict[str, Any], outcome: str = "ok", **more: Any) -> str:
    entry = {
        "time": "2026-10-23T08:00:00.000Z",
        "os_user": "dima",
        "pid": 4242,
        "role": "mcp_demo_agent",
        "database": "pg_mcp_demo",
        "tool": tool,
        "arguments": arguments,
        "outcome": outcome,
        **more,
        "duration_ms": 3.5,
    }
    return json.dumps(entry, ensure_ascii=False)


def qwen_json(answer: str, *, with_result: bool = True) -> str:
    """What `qwen --output-format json` prints: an array with the session, the assistant message and the result."""
    messages: list[dict[str, Any]] = [
        {"type": "system", "subtype": "session_start", "session_id": "s1", "model": "qwen3:8b"},
        {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": answer}]},
        },
    ]
    if with_result:
        messages.append({"type": "result", "subtype": "success", "is_error": False, "result": answer})
    return json.dumps(messages, ensure_ascii=False)
