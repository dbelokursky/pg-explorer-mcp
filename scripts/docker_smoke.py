#!/usr/bin/env python3
"""Check the image of the Dockerfile: the server in its container answers the MCP handshake.

    python3 scripts/docker_smoke.py <image>

Glama's listing builds the Dockerfile of the default branch and starts the container to list the tools, and
mails the owner when it cannot. The image is built nowhere else, so a Dockerfile that stops building, or an
image whose container does not answer, was found by Glama alone: a repository without a Dockerfile at all
failed there twice before anyone looked. The script starts the container the way a client that runs servers in
containers does: `docker run -i --rm`, the handshake on the container's stdin and its replies on stdout, with
no PG* setting and nothing of the machine's — the image's own environment. The reply has to name the server
with the version of the checkout the image was built from, and status has to be among the tools. The messages
and the reading of the answers are those of package_smoke. No database is needed: nothing is called but the
protocol. Exit code 1 names what was wrong.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

import _path  # noqa: F401  (the package and its driver on sys.path: the scripts run by a plain python3)
from package_smoke import SERVER, TIMEOUT_S, check

from pg_explorer_mcp import __version__

DOCKER = "docker"


def command(docker: str, image: str) -> list[str]:
    """How a client that runs servers in containers starts this one: the image, its stdin and stdout kept open."""
    return [docker, "run", "-i", "--rm", image]


def problems(image: str, version: str, docker: str | None = None) -> list[str]:
    """What is wrong with the image named on the command line; empty when its container answers the handshake."""
    docker = docker if docker is not None else shutil.which(DOCKER)
    if docker is None:
        return [f"{DOCKER} is not on the PATH"]
    found = subprocess.run(
        [docker, "image", "inspect", image], capture_output=True, text=True, timeout=TIMEOUT_S, check=False
    )
    if found.returncode != 0:
        return [f"the image {image} is not there: build it first (docker build -t {image} .)"]
    # The client runs from an empty home of its own, as in package_smoke: nothing of the machine's is read.
    with tempfile.TemporaryDirectory(prefix="pg-explorer-mcp-docker-") as home:
        return check(command(docker, image), version, Path(home))


def main(argv: Sequence[str]) -> int:
    """Check the image named on the command line; 0 when its container answers, 1 with what does not."""
    parser = argparse.ArgumentParser(
        description="Check that the Docker image of pg-explorer-mcp answers the MCP handshake."
    )
    parser.add_argument("image", help="the image, built from the Dockerfile: docker build -t <image> .")
    args = parser.parse_args(argv)
    found = problems(args.image, __version__)
    for problem in found:
        print(f"FAIL: {problem}")
    if not found:
        started = " ".join(command(DOCKER, args.image))
        print(f"OK: {started} answers initialize as {SERVER} {__version__} and lists the tools")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
