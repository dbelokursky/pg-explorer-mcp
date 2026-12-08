"""A container through the Docker CLI: what the tests ask of one, and nothing more.

tests/conftest.py starts PostgreSQL with it, tests/test_pooler.py a pgbouncer beside it. The CLI took
the place of testcontainers, a development dependency that brought docker, requests, urllib3 and
python-dotenv into uv.lock — ten of its 33 packages, and the subject of seven of the eight known
vulnerabilities of its Python 3.9 branch. Every machine that can run a container has the CLI, and it
speaks to the same daemon.

Every container carries the label LABEL with this run's value. A run that crashed cannot stop its own,
so the next one removes what it finds by the label — by the label only, nothing else is touched.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Mapping, Sequence
from secrets import token_hex
from time import monotonic, sleep

LABEL = "pg-explorer-mcp.test"
RUN = token_hex(6)  # this run's value of the label
HOST = "127.0.0.1"  # the ports go to the loopback of the machine that runs the tests, and nowhere else
START_TIMEOUT = 600.0  # `docker run` pulls a missing image first: minutes on a cold runner
READY_TIMEOUT = 300.0  # a server that is not up by then is not coming
CALL_TIMEOUT = 60.0  # every other call: a daemon that takes longer is not there
POLL_INTERVAL = 0.5


class DockerError(RuntimeError):
    """The CLI refused or failed; what it said is the message."""


def available() -> bool:
    """Whether the CLI is on PATH. Whether the daemon answers is the next call's to say."""
    return shutil.which("docker") is not None


def remove_leftovers() -> None:
    """The containers a previous run of these tests left by crashing before it could stop them.

    Only the ones with the label are listed, so only those are removed; a removal that fails is not
    worth stopping for — the next call to the daemon tells whether it is there at all.
    """
    ids = _docker(["ps", "-aq", "--filter", f"label={LABEL}"]).stdout.split()
    if ids:
        _docker(["rm", "-f", "-v", *(one.decode("ascii", "replace") for one in ids)], check=False)


def _tail(data: bytes, limit: int = 2000) -> str:
    """The end of what a process wrote, as text whatever its encoding."""
    return data.decode("utf-8", "replace").strip()[-limit:]


def _docker(
    args: Sequence[str], *, stdin: bytes | None = None, timeout: float = CALL_TIMEOUT, check: bool = True
) -> subprocess.CompletedProcess[bytes]:
    """The CLI, its output kept as bytes: what a server logs is not necessarily UTF-8.

    A failing call is a DockerError with what the CLI said, unless `check` is False — the exit code of
    a command inside the container is the caller's to read.
    """
    try:
        done = subprocess.run(["docker", *args], input=stdin, capture_output=True, check=False, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise DockerError(f"docker {' '.join(args)} did not answer in {timeout:.0f} s") from exc
    except OSError as exc:  # the binary is there and cannot be run
        raise DockerError(f"docker {' '.join(args)}: {exc}") from exc
    if check and done.returncode != 0:
        raise DockerError(f"docker {' '.join(args)} failed ({done.returncode}): {_tail(done.stderr)}")
    return done


def run_args(image: str, env: Mapping[str, str], ports: Sequence[int]) -> list[str]:
    """What `docker run` is told: detached, removed by Docker when the container exits, labelled as this
    run's, every port published on the loopback to a port of the host's own choosing."""
    args = ["run", "-d", "--rm", "--label", f"{LABEL}={RUN}"]
    for port in ports:
        args += ["-p", f"{HOST}::{port}"]
    for name, value in env.items():
        args += ["-e", f"{name}={value}"]
    return [*args, image]


def published_port(output: str, container_port: int) -> int:
    """The port of the host out of `docker port`'s output.

    One address per binding: `127.0.0.1:49153`, `0.0.0.0:49153`, `:::49153`, `::1:49153` or
    `[::1]:49153` by platform and setup. The port is the same in each; the first line has it.
    """
    for line in output.splitlines():
        address = line.strip()
        _host, _colon, port = address.rpartition(":")
        if port.isdigit():
            return int(port)
    raise DockerError(f"nothing is published for port {container_port} of the container: {output.strip()!r}")


class Container:
    """A container once start() ran: every other call goes by its id."""

    def __init__(self, image: str, *, env: Mapping[str, str] | None = None, ports: Sequence[int] = ()) -> None:
        self.image = image
        self.env = dict(env or {})
        self.ports = list(ports)
        self.id: str | None = None

    def start(self) -> None:
        """`docker run -d`, and the id it answers with. The image is pulled first when it is missing,
        which is what the long timeout is for."""
        done = _docker(run_args(self.image, self.env, self.ports), timeout=START_TIMEOUT)
        self.id = done.stdout.decode("ascii", "replace").strip()
        if not self.id:
            raise DockerError(f"docker run {self.image} printed no container id")

    def _id(self) -> str:
        if self.id is None:
            raise DockerError(f"the {self.image} container is not started")
        return self.id

    def port(self, container_port: int) -> int:
        """The port of the host that reaches the container's port."""
        output = _docker(["port", self._id(), f"{container_port}/tcp"]).stdout.decode("ascii", "replace")
        return published_port(output, container_port)

    def address(self) -> str:
        """The container's address on its Docker network: what another container reaches it by, port to
        port — the way the pooler sits in front of the database."""
        listed = _docker(["inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", self._id()])
        for address in listed.stdout.decode("ascii", "replace").split():
            if address:
                return address
        raise DockerError(f"the {self.image} container is on no network")

    def exec(
        self, args: Sequence[str], *, stdin: bytes | None = None, environment: Mapping[str, str] | None = None
    ) -> tuple[int, bytes, bytes]:
        """A command inside the container: its exit code, its output and its errors.

        The environment is added to the container's own, as Docker does. `-i` goes with stdin: the
        command reads what the caller gives it, to the last byte.
        """
        command = ["exec"]
        if stdin is not None:
            command.append("-i")
        for name, value in (environment or {}).items():
            command += ["-e", f"{name}={value}"]
        done = _docker([*command, self._id(), *args], stdin=stdin, check=False)
        return done.returncode, done.stdout, done.stderr

    def status(self) -> str | None:
        """The container's state as Docker tells it; None when there is no container any more."""
        done = _docker(["inspect", "-f", "{{.State.Status}}", self._id()], check=False)
        return done.stdout.decode("ascii", "replace").strip() if done.returncode == 0 else None

    def logs(self) -> str:
        """What the container wrote, output and errors together."""
        done = _docker(["logs", self._id()], check=False)
        return (done.stdout + done.stderr).decode("utf-8", "replace")

    def wait_until(self, probe: Sequence[str], timeout: float | None = None) -> None:
        """A command inside the container until it exits 0.

        Raises DockerError when the container is gone (Docker removed it as it exited) or the time is
        up — READY_TIMEOUT unless given — with what its logs still say: a server that never came up
        is a broken Docker, not a test to skip.
        """
        if timeout is None:
            timeout = READY_TIMEOUT
        deadline = monotonic() + timeout
        while True:
            code, _out, err = self.exec(probe)
            if code == 0:
                return
            state = self.status()
            if state != "running":
                raise DockerError(
                    f"the {self.image} container is {state or 'gone'} before {' '.join(probe)} succeeded; its logs:\n"
                    f"{self.logs()[-2000:]}"
                )
            if monotonic() >= deadline:
                last = _tail(err)
                why = f": {last}" if last else ""
                raise DockerError(
                    f"the {self.image} container did not become ready in {timeout:.0f} s "
                    f"({' '.join(probe)}{why}); its logs:\n{self.logs()[-2000:]}"
                )
            sleep(POLL_INTERVAL)

    def stop(self) -> None:
        """`docker rm -f -v`: stopped and removed at once, its anonymous volumes with it (a database
        image keeps its data in one). One that is gone already is left alone."""
        if self.id is not None:
            _docker(["rm", "-f", "-v", self.id], check=False)
            self.id = None
