"""The Docker CLI wrapper (tests/docker_container.py) against a CLI of its own that answers from a script:
the command lines it builds, the `docker port` output of every platform, and the ways conftest.py starts
the database — a daemon that is not there, one that is, one whose container never comes up. The real
daemon is CI's to exercise: the Mac the tests are written on has none."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

import pytest

from tests import conftest, docker_container
from tests.docker_container import Container, DockerError, Leftovers, created_at, leftovers, published_port, run_args

ID = "0123456789abcdef"  # what the fake CLI answers `docker run` with
LOGS = "PostgreSQL init process complete; ready for start up."
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def created(minutes_ago: int, now: datetime, zone: str = "+0000 UTC") -> str:
    """A CreatedAt as Go's Time.String prints it: `2026-12-08 10:00:00 +0000 UTC`, so many minutes before now."""
    moment = now - timedelta(minutes=minutes_ago)
    return f"{moment:%Y-%m-%d %H:%M:%S} {zone}"


class FakeCli:
    """Answers the calls of docker_container._docker by their first word, and remembers every call."""

    def __init__(self, *, daemon: bool = True, ready_after: int = 0, state: str | None = "running") -> None:
        self.daemon = daemon
        self.ready_after = ready_after  # the probe succeeds from this call on
        self.state = state  # what docker inspect says; None: the container is gone
        self.exec_code = 0  # the exit of every command that is not the probe
        self.probes = 0
        self.calls: list[tuple[tuple[str, ...], bytes | None]] = []
        # What `docker ps -a --filter label=…` says: a container's id, its age in minutes, its state, the
        # token of its run; two leftovers of a crashed run, two hours old, unless a test says otherwise.
        self.now = datetime.now(timezone.utc)  # the clock the ages are read against
        self.listed: list[tuple[str, int, str, str]] = [
            ("leftover1", 120, "exited", "aaa"),
            ("leftover2", 120, "running", "bbb"),
        ]
        self.listed_raw: list[str] = []  # lines the daemon prints as they are, shape or not

    def __call__(  # the signature is the real one's: the options are the caller's business
        self,
        args: Sequence[str],
        *,
        stdin: bytes | None = None,
        timeout: float = 60.0,  # noqa: ARG002
        check: bool = True,
    ) -> subprocess.CompletedProcess[bytes]:
        """What the real one does, too: a failing call raises when `check` is set."""
        self.calls.append((tuple(args), stdin))
        command = list(args)
        done = self._answer(command)
        if check and done.returncode != 0:
            raise DockerError(f"docker {' '.join(args)} failed ({done.returncode}): {done.stderr.decode()}")
        return done

    def _answer(self, command: list[str]) -> subprocess.CompletedProcess[bytes]:
        if not self.daemon:
            return subprocess.CompletedProcess(command, 1, b"", b"Cannot connect to the Docker daemon\n")
        if command[0] == "ps":
            lines = [
                *(
                    f"{cid}\t{created(minutes_ago, self.now)}\t{status}\t{token}"
                    for cid, minutes_ago, status, token in self.listed
                ),
                *self.listed_raw,
            ]
            return subprocess.CompletedProcess(command, 0, ("\n".join(lines) + "\n").encode(), b"")
        if command[0] == "rm":
            return subprocess.CompletedProcess(command, 0, b"", b"")
        if command[0] == "run":
            return subprocess.CompletedProcess(command, 0, f"{ID}\n".encode(), b"")
        if command[0] == "port":
            return subprocess.CompletedProcess(command, 0, b"127.0.0.1:49153\n", b"")
        if command[0] == "inspect":
            if self.state is None:
                return subprocess.CompletedProcess(command, 1, b"", f"Error: No such object: {ID}\n".encode())
            out = f"{self.state}\n" if "State.Status" in command[2] else "172.17.0.3 \n"
            return subprocess.CompletedProcess(command, 0, out.encode(), b"")
        if command[0] == "logs":
            return subprocess.CompletedProcess(command, 0, f"{LOGS}\n".encode(), b"")
        if command[0] == "exec" and "pg_isready" in command:
            self.probes += 1
            ready = self.probes > self.ready_after
            return subprocess.CompletedProcess(
                command, 0 if ready else 1, b"", b"" if ready else b"pg_isready: no response\n"
            )
        if command[0] == "exec":  # any other command: psql, say — it ran, and exited as told
            return subprocess.CompletedProcess(command, self.exec_code, b"", b"psql:: ERROR: the error\n")
        raise AssertionError(f"the fake CLI knows no {command[0]}")

    def said(self, first: str) -> list[tuple[str, ...]]:
        """The calls that start with a word, without their stdin."""
        return [call for call, _stdin in self.calls if call[0] == first]


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch) -> FakeCli:
    fake = FakeCli()
    monkeypatch.setattr(docker_container, "_docker", fake)
    return fake


class TestCommandLine:
    def test_run_is_detached_removed_by_docker_labelled_on_the_loopback_and_ends_with_the_image(self) -> None:
        args = run_args("postgres:16", {"POSTGRES_USER": "postgres", "POSTGRES_PASSWORD": "postgres"}, [5432])
        assert args[:5] == ["run", "-d", "--rm", "--label", f"{docker_container.LABEL}={docker_container.RUN}"]
        assert args[5:7] == ["-p", "127.0.0.1::5432"]
        assert args[7:11] == ["-e", "POSTGRES_USER=postgres", "-e", "POSTGRES_PASSWORD=postgres"]
        assert args[-1] == "postgres:16"  # after the options: a command would follow the image

    def test_the_command_follows_the_image_as_the_entrypoints_arguments(self) -> None:
        args = run_args("postgres:16", {}, [], ["postgres", "-c", "shared_preload_libraries=pg_stat_statements"])
        assert args[-4:] == [
            "postgres:16",
            "postgres",
            "-c",
            "shared_preload_libraries=pg_stat_statements",
        ]

    @pytest.mark.parametrize(
        ("output", "port"),
        [
            ("127.0.0.1:49153\n", 49153),  # Linux, published on the loopback
            ("0.0.0.0:49153\n", 49153),
            (":::49153\n", 49153),  # IPv6 wildcard
            ("::1:49153\n", 49153),  # the loopback of Docker Desktop, bare
            ("[::1]:49153\n", 49153),  # the same in brackets
            ("127.0.0.1:49153\n::1:49153\n", 49153),  # both families: the first line has the port
            ("\n\n127.0.0.1:49153\n", 49153),
        ],
    )
    def test_the_port_out_of_every_form_docker_port_prints(self, output: str, port: int) -> None:
        assert published_port(output, 5432) == port

    def test_nothing_published_is_an_error_that_names_the_port(self) -> None:
        with pytest.raises(DockerError, match="nothing is published for port 5432"):
            published_port("\n", 5432)


class TestContainer:
    def test_start_port_and_stop_go_by_the_id_docker_run_answered_with(self, cli: FakeCli) -> None:
        container = Container("postgres:16", ports=[5432])
        container.start()
        assert container.id == ID
        label = f"{docker_container.LABEL}={docker_container.RUN}"
        assert cli.said("run") == [("run", "-d", "--rm", "--label", label, "-p", "127.0.0.1::5432", "postgres:16")]
        assert container.port(5432) == 49153
        assert cli.said("port") == [("port", ID, "5432/tcp")]
        assert container.address() == "172.17.0.3"
        container.stop()
        assert cli.said("rm") == [("rm", "-f", "-v", ID)]
        container.stop()  # gone already: nothing is asked of the daemon
        assert cli.said("rm") == [("rm", "-f", "-v", ID)]

    def test_exec_puts_stdin_and_the_environment_before_the_id_and_keeps_the_exit_code(self, cli: FakeCli) -> None:
        cli.exec_code = 3
        container = Container("postgres:16")
        container.start()
        code, _out, _err = container.exec(
            ["psql", "-X", "-q", "-f", "-"], stdin=b"SELECT 1;\n", environment={"PGUSER": "postgres"}
        )
        assert (code, _err) == (3, b"psql:: ERROR: the error\n")  # the command's own exit, not an error of the CLI
        call, stdin = cli.calls[-1]
        assert call == ("exec", "-i", "-e", "PGUSER=postgres", ID, "psql", "-X", "-q", "-f", "-")
        assert stdin == b"SELECT 1;\n"

    def test_a_container_that_is_not_started_refuses_the_calls_by_id(self, cli: FakeCli) -> None:
        with pytest.raises(DockerError, match="not started"):
            Container("postgres:16").port(5432)
        assert cli.calls == []

    def test_the_probe_is_polled_until_it_succeeds(self, cli: FakeCli, monkeypatch: pytest.MonkeyPatch) -> None:
        sleeps: list[float] = []
        monkeypatch.setattr(docker_container, "sleep", sleeps.append)
        cli.ready_after = 2
        container = Container("postgres:16")
        container.start()
        container.wait_until(["pg_isready", "-h", "127.0.0.1", "-U", "postgres"])
        assert cli.probes == 3
        assert sleeps == [docker_container.POLL_INTERVAL, docker_container.POLL_INTERVAL]
        probe = ("exec", ID, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
        assert cli.said("exec") == [probe] * 3

    def test_a_container_that_went_meanwhile_ends_the_wait_with_its_logs(self, cli: FakeCli) -> None:
        cli.ready_after = 10**9
        cli.state = None  # --rm: Docker removed it as it exited
        container = Container("postgres:16")
        container.start()
        with pytest.raises(DockerError, match=rf"(?s)is gone before pg_isready.*{LOGS}"):
            container.wait_until(["pg_isready"], timeout=600)
        assert cli.probes == 1  # not a wait to the end of the deadline: it is not coming back
        cli.state = "exited"
        second = Container("postgres:16")
        second.start()
        with pytest.raises(DockerError, match=rf"(?s)is exited before.*{LOGS}"):
            second.wait_until(["pg_isready"])

    def test_the_deadline_ends_the_wait_with_what_the_probe_said_and_the_logs(self, cli: FakeCli) -> None:
        cli.ready_after = 10**9
        container = Container("postgres:16")
        container.start()
        not_ready = rf"(?s)did not become ready in 0 s.*pg_isready.*no response.*{LOGS}"
        with pytest.raises(DockerError, match=not_ready):
            container.wait_until(["pg_isready"], timeout=0)


class TestCreatedAt:
    """`docker ps`'s CreatedAt as Go's Time.String prints it: the offset is read, the zone's name is dropped."""

    @pytest.mark.parametrize(
        ("text", "moment"),
        [
            ("2026-12-08 10:00:00 +0000 UTC", NOW - timedelta(hours=2)),
            (
                "2026-12-08 13:00:00 +0300 MSK",
                NOW - timedelta(hours=2),
            ),  # another offset, another name: the same moment
            ("2026-12-08 10:00:00.5 +0000 UTC", NOW - timedelta(hours=2) + timedelta(milliseconds=500)),
        ],
    )
    def test_the_offset_stays_and_the_zone_name_goes(self, text: str, moment: datetime) -> None:
        assert created_at(text) == moment

    @pytest.mark.parametrize("text", ["", "2026-12-08 10:00:00", "2 hours ago", "2026-12-08T10:00:00Z"])
    def test_another_shape_is_nobodys_guess(self, text: str) -> None:
        assert created_at(text) is None


class TestLeftovers:
    """remove_leftovers(): a crashed run's containers by the label and their age; another run's, going on
    right now on the same machine (3.9 and 3.14 side by side), are kept and said of once."""

    def test_the_labelled_ones_are_listed_with_time_state_and_token_and_the_old_ones_removed(
        self, cli: FakeCli, capsys: pytest.CaptureFixture[str]
    ) -> None:
        docker_container.remove_leftovers()
        assert cli.said("ps") == [
            ("ps", "-a", "--filter", "label=pg-explorer-mcp.test", "--format", docker_container.LISTED)
        ]
        assert "\t" not in docker_container.LISTED  # the two characters `\t`: it is the CLI that makes a tab of them
        assert docker_container.LISTED == '{{.ID}}\\t{{.CreatedAt}}\\t{{.State}}\\t{{.Label "pg-explorer-mcp.test"}}'
        assert cli.said("rm") == [("rm", "-f", "-v", "leftover1", "leftover2")]
        assert capsys.readouterr().err == ""  # nothing young: nothing said

    def test_a_container_of_another_run_still_going_is_kept_and_said_of_in_one_line(
        self, cli: FakeCli, capsys: pytest.CaptureFixture[str]
    ) -> None:
        cli.listed = [
            ("crashed", 120, "exited", "aaa"),  # two hours old: of a run that is over
            ("theirs1", 5, "running", "ccc"),  # another run's, five minutes old: going on right now
            ("theirs2", 30, "running", "ccc"),
            ("theirs3", 59, "created", "ddd"),
            ("mine", 120, "running", docker_container.RUN),  # this run's token, whatever the age
        ]
        docker_container.remove_leftovers()
        assert cli.said("rm") == [("rm", "-f", "-v", "crashed")]
        said = capsys.readouterr().err
        assert said.count("\n") == 1  # one line, nothing more
        assert "3 container(s) of another run of these tests" in said
        assert "(2 running)" in said
        assert "docker ps --filter label=pg-explorer-mcp.test" in said
        assert "docker rm -f -v <id>" in said

    def test_an_unparseable_line_is_left_alone(self, cli: FakeCli, capsys: pytest.CaptureFixture[str]) -> None:
        cli.listed = []
        cli.listed_raw = [
            "weird\t2026-12-08 08:00:00\trunning\tfff",  # no offset, no zone: old, maybe — nobody's guess
            "just-an-id",
            "a\tb\tc\td\te",
        ]
        docker_container.remove_leftovers()
        assert cli.said("rm") == []
        assert capsys.readouterr().err == ""

    def test_the_age_is_read_against_now_and_this_runs_token_is_never_touched(self, cli: FakeCli) -> None:
        cli.now = NOW
        cli.listed = [
            ("old", 61, "running", "x"),
            ("edge", 60, "running", "x"),
            ("new", 1, "exited", "x"),
            ("mine", 1, "running", docker_container.RUN),
        ]
        cli.listed_raw = [f"moscow\t{created(120, NOW, zone='+0300 MSK')}\trunning\tx"]
        assert leftovers(NOW) == Leftovers(old=["old", "moscow"], young=["edge", "new"], running=1)

    def test_nothing_to_remove_is_no_removal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def none(args: Sequence[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess(list(args), 0, b"", b"")

        monkeypatch.setattr(docker_container, "_docker", none)
        docker_container.remove_leftovers()  # no `rm` could be built: nothing raised


class TestTheDatabaseOfTheRun:
    """conftest._start_postgres against the fake CLI: the PG* variables it sets, and what it does without a daemon."""

    PG = ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE")

    def test_without_the_cli_it_says_no_and_touches_nothing(
        self, cli: FakeCli, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(docker_container, "available", lambda: False)
        # The session may have started a container of its own before this test: that one is not this test's.
        monkeypatch.setattr(conftest, "_started", None)
        monkeypatch.setenv("PGHOST", "kept")
        assert conftest._start_postgres() is False
        assert conftest._started is None
        assert cli.calls == []  # nothing is asked of a CLI that is not there
        assert os.environ["PGHOST"] == "kept"

    def test_a_daemon_that_does_not_answer_is_a_skip_and_the_variables_stay(
        self, cli: FakeCli, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cli.daemon = False
        monkeypatch.setattr(docker_container, "available", lambda: True)
        monkeypatch.setattr(conftest, "_started", None)
        for name in self.PG:
            monkeypatch.setenv(name, "kept")
        assert conftest._start_postgres() is False
        assert conftest._started is None
        assert [os.environ[name] for name in self.PG] == ["kept"] * 5
        assert cli.said("run") == []  # the leftovers were asked for first, and the daemon refused

    def test_a_ready_container_points_the_variables_at_the_loopback_port(
        self, cli: FakeCli, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(docker_container, "available", lambda: True)
        monkeypatch.setattr(conftest, "_started", None)
        for name in self.PG:
            monkeypatch.setenv(name, "before")
        monkeypatch.setenv("PG_EXPLORER_MCP_IT_IMAGE", "postgres:13")
        assert conftest._start_postgres() is True
        assert (os.environ["PGHOST"], os.environ["PGPORT"], os.environ["PGUSER"]) == ("127.0.0.1", "49153", "postgres")
        assert conftest._started is not None
        label = f"{docker_container.LABEL}={docker_container.RUN}"
        assert cli.said("run") == [
            (
                "run",
                "-d",
                "--rm",
                "--label",
                label,
                "-p",
                "127.0.0.1::5432",
                "-e",
                "POSTGRES_USER=postgres",
                "-e",
                "POSTGRES_PASSWORD=postgres",
                "-e",
                "POSTGRES_DB=postgres",
                "postgres:13",
                # the preload pg_stat_statements needs (ADR 0014); the rest of the tests never learn of it
                "postgres",
                "-c",
                "shared_preload_libraries=pg_stat_statements",
            )
        ]
        assert cli.said("exec") == [("exec", ID, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")]
        conftest.pytest_unconfigure(None)  # type: ignore[arg-type]
        assert cli.said("rm") == [
            ("rm", "-f", "-v", "leftover1", "leftover2"),  # the safety net
            ("rm", "-f", "-v", ID),  # the container of this run
        ]

    def test_a_container_that_never_comes_up_ends_the_run_and_is_removed(
        self, cli: FakeCli, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cli.ready_after = 10**9
        monkeypatch.setattr(docker_container, "available", lambda: True)
        monkeypatch.setattr(conftest, "_started", None)
        for name in self.PG:
            monkeypatch.setenv(name, "kept")
        monkeypatch.setattr(docker_container, "READY_TIMEOUT", 0.0)
        with pytest.raises(
            pytest.UsageError, match=r"(?s)PostgreSQL for the integration tests: .*did not become ready"
        ):
            conftest._start_postgres()
        assert conftest._started is None
        assert [os.environ[name] for name in self.PG] == ["kept"] * 5
        assert cli.said("rm")[-1] == ("rm", "-f", "-v", ID)
