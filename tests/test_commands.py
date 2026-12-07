"""The extension's slash commands: what their descriptions tell the model they are for, and what they tell it to run."""

from __future__ import annotations

import re

from pg_explorer_mcp import clients
from tests.helpers import ROOT

QWEN_SETTINGS = "`~/.qwen/settings.json`"
GIGACODE_SETTINGS = "`~/.gigacode/settings.json`"  # where install.py registers the server when --client is not given


def text(command: str) -> str:
    return (ROOT / "commands" / "pg" / f"{command}.md").read_text(encoding="utf-8")


def description(command: str) -> str:
    front = text(command).split("---")[1]
    return front.split("description:", 1)[1].strip()


def step(command: str, number: int) -> str:
    """One numbered step of a command's body, without the steps around it, its wrapped lines joined."""
    body = text(command).split("---", 2)[2]
    return " ".join(body.split(f"\n{number}. ", 1)[1].split(f"\n{number + 1}. ", 1)[0].split())


def test_setup_leaves_checking_the_connection_to_status() -> None:
    """Told that /pg:setup checks the connection, a model asked to check it ran no tool at all."""
    assert description("setup") == (
        "Install or repair pg-explorer-mcp when its tools are missing or status reports the database unavailable; "
        "to check the connection, call the status tool instead"
    )


def test_setup_names_the_agent_it_registers_the_server_in() -> None:
    """Without --client install.py registers the server in GigaCode CLI. The step promised "the agent's settings
    file" and pointed at Qwen Code's, so a model following it in Qwen Code registered the server where its own
    client never looks."""
    third = step("setup", 3)
    assert "`<python> <pg-explorer-mcp folder>/install.py --client qwen`" in third
    assert f"registers the server in {QWEN_SETTINGS}" in third
    assert f"GigaCode CLI ({GIGACODE_SETTINGS})" in third
    assert "the agent's settings file" not in third


def test_setup_offers_every_client_install_py_knows_and_no_other() -> None:
    """A client missing from the list is one the model cannot offer; one install.py refuses is a command that fails."""
    named = re.search(r"`--client <name>` \(([^)]*)\)", step("setup", 3))
    assert named is not None
    assert sorted(named.group(1).split(", ")) == sorted(clients.CLIENTS)


def test_import_names_the_agent_the_entry_of_the_stands_goes_to() -> None:
    """The import registers pg-stands with the agent of --client: in Qwen Code the step without it wrote the file
    of GigaCode CLI."""
    second, fourth = step("import", 2), step("import", 4)
    assert "`<python> <pg-explorer-mcp folder>/install.py import dbeaver --client qwen`" in second
    assert "`--client` names the agent" in second
    assert "in the agent named by `--client`" in fourth
    assert QWEN_SETTINGS in fourth
    assert GIGACODE_SETTINGS in fourth
    assert "the agent's settings file" not in fourth
