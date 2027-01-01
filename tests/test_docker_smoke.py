"""scripts/docker_smoke.py: the container is started the way a client that runs servers in containers does, an image
that is not there is named before any container starts, and a container that does not answer is reported, not passed."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import docker_smoke
import pytest

from pg_explorer_mcp.protocol import SUPPORTED_PROTOCOL_VERSIONS
from tests.helpers import write

WINDOWS = pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for docker")
VERSION = "0.0.0"  # the version the image has to say: the one of the checkout it was built from
IMAGE = "pg-explorer-mcp:ci"


def fake_docker(folder: Path, body: str, *, known: bool = True) -> str:
    """A docker of its own that knows every image, or none, and on `run` does what the body says; its path."""
    tool = write(folder / "docker", f'#!/bin/sh\nif [ "$1" = image ]; then exit {[0, 1][not known]}; fi\n{body}\n')
    tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    return str(tool)


def answers(version: str = VERSION) -> str:
    """A container's stdout for the handshake of package_smoke: initialize as the server, then a tool list."""
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "protocolVersion": SUPPORTED_PROTOCOL_VERSIONS[0],
            "serverInfo": {"name": "pg-explorer-mcp", "version": version},
        },
    }
    tools = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "status"}, {"name": "list_tables"}]}}
    lines = "".join(json.dumps(message) + "\n" for message in (initialize, tools))
    return f"printf '%s' '{lines}'"


def test_the_container_is_started_with_its_stdin_and_stdout_open() -> None:
    """Without -i the handshake never reaches the server; without --rm every check leaves a container behind."""
    assert docker_smoke.command("/usr/bin/docker", IMAGE) == ["/usr/bin/docker", "run", "-i", "--rm", IMAGE]


@WINDOWS
def test_an_image_that_is_not_there_is_named_and_nothing_is_started(tmp_path: Path) -> None:
    """The build failed, or was never run: the image is asked for before any container starts."""
    started = tmp_path / "started"
    docker = fake_docker(tmp_path, f'touch "{started}"', known=False)
    assert docker_smoke.problems(IMAGE, VERSION, docker=docker) == [
        f"the image {IMAGE} is not there: build it first (docker build -t {IMAGE} .)"
    ]
    assert not started.exists()


@WINDOWS
def test_a_container_that_answers_the_handshake_passes(tmp_path: Path) -> None:
    assert docker_smoke.problems(IMAGE, VERSION, docker=fake_docker(tmp_path, answers())) == []


@WINDOWS
def test_a_container_that_does_not_answer_is_reported_not_passed(tmp_path: Path) -> None:
    docker = fake_docker(tmp_path, "exit 1")
    assert docker_smoke.problems(IMAGE, VERSION, docker=docker) == [
        f"{docker} run -i --rm {IMAGE} did not answer initialize: "
    ]


@WINDOWS
def test_a_container_that_names_another_version_is_reported(tmp_path: Path) -> None:
    """The image was built from another tree than the one the check runs in."""
    docker = fake_docker(tmp_path, answers(version="0.0.1"))
    said = {"name": "pg-explorer-mcp", "version": "0.0.1"}
    assert docker_smoke.problems(IMAGE, VERSION, docker=docker) == [
        f"{docker} run -i --rm {IMAGE} says it is {said}, not pg-explorer-mcp {VERSION}"
    ]
