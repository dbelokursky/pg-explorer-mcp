"""scripts/agent_eval.py against stand-ins: Ollama's API, the run of a question, the report, the end of main.

No model, no Qwen Code, no database: urlopen and the run of a command are answered by functions of the tests'.
"""

from __future__ import annotations

import argparse
import email.message
import io
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import agent_eval
import pytest
from agent_eval import Call, Result, Verdict, judge

from tests.agent_eval_helpers import BASE_URL, BY_NAME, MODELS, PASSWORD, line, qwen_json
from tests.helpers import unreachable_database_env


class Reply:
    """What urlopen hands back when a stand-in answers: the context manager over the JSON text, as over a response."""

    def __init__(self, data: Any) -> None:
        self.text = json.dumps(data)

    def __enter__(self) -> io.StringIO:
        return io.StringIO(self.text)

    def __exit__(self, *exception: object) -> None:
        return None


def answered_by(monkeypatch: pytest.MonkeyPatch, data: Any) -> None:
    """Every request to the endpoint comes back with this document."""

    def answer(_url: str, **_options: object) -> Reply:
        return Reply(data)

    monkeypatch.setattr(urllib.request, "urlopen", answer)


def refused_by(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """Every request to the endpoint ends with this error."""

    def refuse(_url: str, **_options: object) -> Any:
        raise error

    monkeypatch.setattr(urllib.request, "urlopen", refuse)


QWEN = "/no/such/qwen"  # never started: what a question's run gives back is a stand-in's


class TestEndpoint:
    """Ollama's API, answered by a stand-in: what the script makes of what comes back."""

    def test_an_address_has_to_be_http(self) -> None:
        with pytest.raises(
            agent_eval.CheckError, match=r"--base-url must start with http:// or https://, not 'box:11434/api/tags'"
        ):
            agent_eval.fetch_json("box:11434/api/tags")

    def test_the_models_are_the_dictionaries_of_the_list_and_nothing_else(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for data, models in (
            ({"models": [{"name": "qwen3:8b"}, "junk", 7]}, [{"name": "qwen3:8b"}]),
            ({"models": "none"}, []),
            ([], []),
        ):
            answered_by(monkeypatch, data)
            assert agent_eval.ollama_models("http://box:11434/v1") == models

    def test_an_endpoint_that_is_not_ollama_needs_a_model_named(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Another web service answers the port: with a model named the run can go on, without one it cannot."""
        refused_by(
            monkeypatch,
            urllib.error.HTTPError("http://box:11434/v1/api/tags", 404, "Not Found", email.message.Message(), None),
        )
        assert agent_eval.choose_model("http://box:11434/v1", "qwen3:8b") == "qwen3:8b"
        with pytest.raises(
            agent_eval.CheckError,
            match=r"http://box:11434/v1 is not Ollama \(.*Not Found.*\): say which model to use with --model",
        ):
            agent_eval.choose_model("http://box:11434/v1", None)

    def test_the_first_chat_model_of_ollama_is_chosen_unless_one_is_named(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        answered_by(monkeypatch, {"models": MODELS})
        assert agent_eval.choose_model("http://box:11434/v1", None) == "qwen3:8b"
        assert agent_eval.choose_model("http://box:11434/v1", "gemma3") == "gemma3"

    def test_the_context_is_that_of_the_model_that_runs_and_unknown_when_it_cannot_be_read(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        running = {"models": [{"name": "qwen3:8b", "context_length": 4096}, {"name": "gemma3"}]}
        answered_by(monkeypatch, running)
        assert agent_eval.loaded_context("http://box:11434/v1", "qwen3:8b") == 4096
        assert agent_eval.loaded_context("http://box:11434/v1", "gemma3") is None  # it runs and says nothing
        assert agent_eval.loaded_context("http://box:11434/v1", "llama3") is None  # it does not run
        answered_by(monkeypatch, {"models": [{"name": "llama3", "context_length": "lots"}]})
        assert agent_eval.loaded_context("http://box:11434/v1", "llama3") is None  # not a number of tokens
        refused_by(monkeypatch, OSError("nothing answers"))
        assert agent_eval.loaded_context("http://box:11434/v1", "llama3") is None


class TestQuestion:
    """Around one question: the command, the journal since it began, the report, the registration."""

    @staticmethod
    def journal(tmp_path: Path) -> Path:
        """The query log of the home, holding a call written before the question began."""
        log = tmp_path / "queries.jsonl"
        log.write_text(line("list_tables", {}, "ok") + "\n", encoding="utf-8")
        return log

    def test_one_command_runs_in_its_folder_with_its_environment_and_its_input(self, tmp_path: Path) -> None:
        script = "import os, sys; print(os.environ['NOTE']); print(sys.stdin.read().strip())"
        proc = agent_eval.run([sys.executable, "-c", script], dict(os.environ, NOTE="here"), tmp_path, stdin="typed\n")
        assert (proc.returncode, proc.stdout.splitlines()) == (0, ["here", "typed"])

    def test_a_question_that_got_no_answer_in_time_is_reported_as_such(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def silent(
            command: Sequence[str], _env: dict[str, str], _cwd: Path, _stdin: str = "", *, timeout: float = 120
        ) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(command, timeout)

        monkeypatch.setattr(agent_eval, "run", silent)
        result = agent_eval.ask(BY_NAME["status"], "en", QWEN, {}, self.journal(tmp_path))
        assert result.calls == ()  # what the journal held before the question is another question's
        assert result.problem == f"no answer in {agent_eval.QUESTION_TIMEOUT_S} s"
        assert result.verdict == judge(BY_NAME["status"], (), "")  # no call, no answer

    def test_the_calls_of_a_question_are_read_from_the_journal_written_since_it_began(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = self.journal(tmp_path)

        def connected(
            command: Sequence[str], _env: dict[str, str], _cwd: Path, _stdin: str = "", **_options: object
        ) -> subprocess.CompletedProcess[str]:
            with log.open("a", encoding="utf-8") as journal:
                journal.write(line("status", {}) + "\n")
            return subprocess.CompletedProcess(command, 0, stdout=qwen_json("Подключено к pg_mcp_demo."), stderr="")

        monkeypatch.setattr(agent_eval, "run", connected)
        result = agent_eval.ask(BY_NAME["status"], "ru", QWEN, {}, tmp_path)
        assert [(call.tool, call.outcome) for call in result.calls] == [("status", "ok")]
        assert (result.answer, result.problem, result.verdict) == ("Подключено к pg_mcp_demo.", "", Verdict(True))

    def test_a_run_that_fails_names_the_exit_code_and_the_end_of_its_stderr(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The exception of a subprocess quotes the whole command: told is the end of what the client printed."""
        stderr = "x" * 400 + "too many turns"

        def failing(
            command: Sequence[str], _env: dict[str, str], _cwd: Path, _stdin: str = "", **_options: object
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(command, 53, stdout="", stderr=stderr)

        monkeypatch.setattr(agent_eval, "run", failing)
        result = agent_eval.ask(BY_NAME["status"], "en", QWEN, {}, tmp_path)
        assert result.problem == f"qwen exited with 53: {'x' * 286}too many turns"  # the last 300 characters
        assert QWEN not in result.problem

    def test_one_question_is_reported_with_its_calls_its_answer_and_its_verdict(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        good = Result(
            BY_NAME["orders"],
            "en",
            (Call("describe_table", {"table": "orders"}, "ok"),),
            "id, status\n customer_id",
            12.4,
            Verdict(True),
        )
        agent_eval.report(good, verbose=False)
        agent_eval.report(good, verbose=True)
        failed = Result(
            BY_NAME["orders"],
            "ru",
            (),
            "",
            70.0,
            Verdict(False, ("no call to describe_table",)),
            "qwen exited with 53: too many turns",
        )
        agent_eval.report(failed, verbose=False)
        assert capsys.readouterr().out == (
            "\norders (en): Describe the orders table\n"
            '  call: describe_table {"table": "orders"}\n'
            "  answer: id, status customer_id\n"
            "  ok (12 s)\n"
            "\norders (en): Describe the orders table\n"
            '  call: describe_table {"table": "orders"}\n'
            "  answer: id, status\n customer_id\n"
            "  ok (12 s)\n"
            "\norders (ru): Опиши таблицу заказов\n"
            "  answer: (no answer)\n"
            "  FAIL: no call to describe_table (70 s); qwen exited with 53: too many turns\n"
        )

    def test_a_small_context_is_warned_about_once_and_a_large_one_or_none_never(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(agent_eval, "loaded_context", lambda _base_url, _model: 4096)
        agent_eval.warn_small_context("http://box:11434/v1", "qwen3:8b")
        assert (
            "warning: Ollama runs qwen3:8b with a context of 4096 tokens, less than Qwen Code's prompt with "
            "the tools needs" in capsys.readouterr().out
        )
        monkeypatch.setattr(agent_eval, "loaded_context", lambda _base_url, _model: agent_eval.SMALL_CONTEXT)
        agent_eval.warn_small_context("http://box:11434/v1", "qwen3:8b")
        monkeypatch.setattr(agent_eval, "loaded_context", lambda _base_url, _model: None)
        agent_eval.warn_small_context("http://box:11434/v1", "qwen3:8b")
        assert capsys.readouterr().out == ""

    def test_a_server_that_cannot_be_registered_ends_the_check_with_the_output(self, tmp_path: Path) -> None:
        """install.py runs for real, against a port where nothing answers: its own words end the check."""
        args = argparse.Namespace(database="pg_mcp_demo", role="mcp_demo_agent", password=PASSWORD, base_url=BASE_URL)
        shell = dict(  # as tests/install_helpers.isolated: the folders of desktop apps under the temporary home
            unreachable_database_env(), APPDATA=str(tmp_path / "AppData"), XDG_CONFIG_HOME=str(tmp_path / ".config")
        )
        env = agent_eval.home_env(tmp_path, shell, args, "qwen3:8b")
        with pytest.raises(
            agent_eval.CheckError, match=r"install\.py could not register the server or reach the database:"
        ):
            agent_eval.register(env, tmp_path, "en")

    def test_the_stand_questions_are_asked_over_a_copy_that_is_dropped_even_when_they_fail(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[bool] = []  # whether each round was asked over the stands
        copies: list[str] = []

        def ask_all(*_arguments: object, settings: object = None) -> list[Result]:
            asked.append(settings is not None)
            if settings is not None:
                raise agent_eval.CheckError("qwen is gone")
            return []

        monkeypatch.setattr(agent_eval, "ask_all", ask_all)
        monkeypatch.setattr(agent_eval, "make_copy", lambda *_arguments: copies.append("made"))
        monkeypatch.setattr(agent_eval, "drop_copy", lambda *_arguments: copies.append("dropped"))
        args = argparse.Namespace(database="pg_mcp_demo")
        with pytest.raises(agent_eval.CheckError, match="qwen is gone"):
            agent_eval.evaluate(args, (*agent_eval.SCENARIOS, *agent_eval.STAND_SCENARIOS), "qwen3:8b")
        assert (asked, copies) == ([False, True], ["made", "dropped"])
        assert agent_eval.evaluate(args, agent_eval.SCENARIOS, "qwen3:8b") == []  # one database: no copy to make
        assert (asked, copies) == ([False, True, False], ["made", "dropped"])
        with pytest.raises(agent_eval.CheckError, match="qwen is gone"):
            agent_eval.evaluate(args, agent_eval.STAND_SCENARIOS, "qwen3:8b")  # stands alone: the copy all the same
        assert (asked, copies) == ([False, True, False, True], ["made", "dropped", "made", "dropped"])


class TestScore:
    """The end of main over results that came back: the table, the score, the exit code."""

    PASSED = Result(
        BY_NAME["status"], "ru", (Call("status", {}, "ok"),), "База подключена: pg_mcp_demo.", 12.4, Verdict(True)
    )
    FAILED = Result(
        BY_NAME["status"],
        "ru",
        (Call("status", {}, "error", "boom"),),
        "",
        70.0,
        Verdict(False, ("status ended error, not ok",)),
        "qwen exited with 53: too many turns",
    )

    def test_the_exit_code_is_1_when_a_scenario_failed_and_0_when_none_did(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(agent_eval, "choose_model", lambda _base_url, _wanted: "qwen3:8b")
        monkeypatch.setattr(agent_eval, "evaluate", lambda *_arguments: [self.PASSED, self.FAILED])
        assert agent_eval.main(["--qwen", QWEN]) == 1
        out = capsys.readouterr().out
        assert agent_eval.table([self.PASSED, self.FAILED]) in out
        assert agent_eval.summary([self.PASSED, self.FAILED]) not in out  # one run of each question
        assert out.endswith("score: 1/2 passed with qwen3:8b\n")
        monkeypatch.setattr(agent_eval, "evaluate", lambda *_arguments: [self.PASSED])
        assert agent_eval.main(["--qwen", QWEN]) == 0
        assert capsys.readouterr().out.endswith("score: 1/1 passed with qwen3:8b\n")

    def test_repeats_add_the_summary_and_the_error_answers_that_came_back_more_than_once(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(agent_eval, "choose_model", lambda _base_url, _wanted: "qwen3:8b")
        monkeypatch.setattr(agent_eval, "evaluate", lambda *_arguments: [self.FAILED, self.FAILED])
        assert agent_eval.main(["--qwen", QWEN, "--repeat", "2"]) == 1
        out = capsys.readouterr().out
        assert agent_eval.summary([self.FAILED, self.FAILED]) in out
        assert "\nerror answers the model got more than once:\n  2x status: boom\n" in out
