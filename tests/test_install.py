"""install.py: the server entry, the registration in a client, the check, the print; the other commands
have a file each: test_install_import, test_install_export, test_install_password, test_install_lock."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import install
from pg_explorer_mcp import clients
from pg_explorer_mcp.protocol import SUPPORTED_PROTOCOL_VERSIONS
from pg_explorer_mcp.stands import registry_files
from tests.helpers import ROOT
from tests.install_helpers import (
    ENTRY,
    isolated,
    read,
    use_env,
)


def test_creates_the_settings_file_when_there_is_none(settings_path: Path) -> None:
    install.register(str(settings_path), ENTRY)
    assert read(settings_path) == {"mcpServers": {"pg": ENTRY}}


def test_keeps_other_settings_and_servers_and_backs_up_the_old_file(settings_path: Path) -> None:
    settings_path.parent.mkdir()
    settings_path.write_text(
        json.dumps({"theme": "dark", "mcpServers": {"playwright": {"command": "npx"}}}), encoding="utf-8"
    )
    install.register(str(settings_path), ENTRY)
    settings = read(settings_path)
    assert isinstance(settings, dict)
    assert settings["theme"] == "dark"
    assert set(settings["mcpServers"]) == {"playwright", "pg"}
    assert len(list(settings_path.parent.glob("settings.json.bak-*"))) == 1


def test_refuses_to_rewrite_settings_it_cannot_parse(settings_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    settings_path.parent.mkdir()
    original = '{\n  // comments are allowed by the agent, not by json\n  "theme": "dark"\n}\n'
    settings_path.write_text(original, encoding="utf-8")
    assert install.register(str(settings_path), ENTRY) is False
    out = capsys.readouterr().out
    assert f"{settings_path} is not plain JSON" in out
    assert json.loads(out.partition("\n")[2]) == {"mcpServers": {"pg": ENTRY}}  # the text to add by hand
    assert settings_path.read_text(encoding="utf-8") == original
    assert [child.name for child in settings_path.parent.iterdir()] == ["settings.json"]  # no dated copy


def test_a_settings_file_in_utf16_is_left_alone_with_the_text_to_add_not_a_traceback(
    settings_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """What PowerShell's > writes. Both roads died on it: register with a UnicodeDecodeError traceback."""
    utf16 = '{\n  "mcpServers": {}\n}\n'.encode("utf-16")
    settings_path.parent.mkdir()
    settings_path.write_bytes(utf16)
    assert install.register(str(settings_path), ENTRY) is False
    out = capsys.readouterr().out
    assert f"{settings_path} is not plain JSON" in out
    assert json.loads(out.partition("\n")[2]) == {"mcpServers": {"pg": ENTRY}}
    assert settings_path.read_bytes() == utf16
    isolated(monkeypatch, tmp_path, unreachable_env)
    for client, where in (("gigacode", ".gigacode"), ("qwen", ".qwen"), ("cursor", ".cursor")):
        path = tmp_path / where / ("mcp.json" if client == "cursor" else "settings.json")
        path.parent.mkdir(parents=True, exist_ok=True)  # the fixture's .gigacode is there already
        path.write_bytes(utf16)
        assert install.install_into(client, "pg", install.server_entry()) is False
        out = capsys.readouterr().out
        assert f"{path} is not plain JSON" in out
        assert json.loads(out.partition("\n")[2])["mcpServers"]["pg"]["args"] == ["-I", install.RUN_PY]
        assert path.read_bytes() == utf16
        assert [child.name for child in path.parent.iterdir()] == [path.name]


@pytest.mark.parametrize(
    "entry",
    [
        ENTRY,
        {**ENTRY, "env": {"PGHOST": "db.example"}},
        {**ENTRY, "env": {"PGHOST": "db.example"}, "timeout": 30000},  # what server_entry() gives
    ],
    ids=["without env", "with env", "with env and timeout"],
)
def test_the_file_holds_the_entry_exactly_as_it_is(settings_path: Path, entry: dict[str, object]) -> None:
    assert install.register(str(settings_path), entry) is True
    assert read(settings_path) == {"mcpServers": {"pg": entry}}


def test_the_other_clients_are_registered_past_one_whose_settings_are_broken(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A broken ~/.qwen/settings.json ended the whole run with SystemExit before Cursor was registered."""
    isolated(monkeypatch, tmp_path, unreachable_env)
    (tmp_path / ".qwen").mkdir()
    (tmp_path / ".qwen" / "settings.json").write_text("{ /* commented */ }", encoding="utf-8")
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".cursor" / "mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: (sys.stdout.write(prompt), "y")[1])
    install.offer_clients("pg", install.server_entry(), besides="gigacode")
    out = capsys.readouterr().out
    assert f"{tmp_path / '.qwen' / 'settings.json'} is not plain JSON" in out
    assert (tmp_path / ".qwen" / "settings.json").read_text(encoding="utf-8") == "{ /* commented */ }"
    assert set(json.loads((tmp_path / ".cursor" / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]) == {"pg"}


def test_entry_runs_this_interpreter_isolated_and_never_copies_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PGPASSWORD", "secret")
    monkeypatch.setenv("PGHOST", "db.example")
    entry = install.server_entry()
    assert entry["command"] == sys.executable
    assert entry["args"] == ["-I", install.RUN_PY]
    assert entry["env"]["PGHOST"] == "db.example"
    assert "PGPASSWORD" not in entry["env"]


def test_query_log_setting_is_copied_into_the_entry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PG_EXPLORER_MCP_QUERY_LOG", str(tmp_path / "queries.jsonl"))
    assert install.server_entry()["env"]["PG_EXPLORER_MCP_QUERY_LOG"] == str(tmp_path / "queries.jsonl")


def test_profile_option_goes_into_the_server_env() -> None:
    assert install.server_entry("analyst")["env"]["PG_EXPLORER_MCP_PROFILE"] == "analyst"


def test_old_setting_names_of_the_shell_go_into_the_entry_under_the_new_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PG_MCP_STATEMENT_TIMEOUT_MS", "5000")
    monkeypatch.delenv("PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS", raising=False)
    env = install.server_entry("analyst", "ru")["env"]
    assert env["PG_EXPLORER_MCP_STATEMENT_TIMEOUT_MS"] == "5000"
    assert env["PG_EXPLORER_MCP_PROFILE"] == "analyst"
    assert [name for name in env if name.startswith("PG_MCP_")] == []


def test_check_starts_the_server_and_reports_an_unreachable_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    assert install.main(["--check"]) == 1
    output = capsys.readouterr().out
    assert f"protocol {SUPPORTED_PROTOCOL_VERSIONS[0]}" in output
    assert "database: unavailable" in output
    assert not (tmp_path / ".gigacode").exists()


def test_register_writes_the_entry_then_checks_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    assert install.main(["--client", "qwen", "--profile", "schema"]) == 1
    entry = read(tmp_path / ".qwen" / "settings.json")
    assert isinstance(entry, dict)
    assert entry["mcpServers"]["pg"]["env"]["PG_EXPLORER_MCP_PROFILE"] == "schema"
    output = capsys.readouterr().out
    assert "qwen extensions link" in output
    assert "linked as pg-mcp" not in output


def test_an_extension_linked_as_pg_mcp_is_pointed_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    old = tmp_path / ".qwen" / "extensions" / "pg-mcp"
    old.mkdir(parents=True)
    install.main(["--client", "qwen"])
    assert f"{old} still holds the extension linked as pg-mcp before 0.8.0" in capsys.readouterr().out
    assert old.is_dir()  # the client's own folder: install.py only says what to delete


def test_check_reports_a_server_that_does_not_start(capsys: pytest.CaptureFixture[str]) -> None:
    assert install.check({"command": sys.executable, "args": ["-c", "import sys; sys.exit(3)"]}) is False
    assert "did not answer" in capsys.readouterr().out
    assert install.check({"command": "/no/such/python", "args": []}) is False
    assert "did not run" in capsys.readouterr().out


def test_language_goes_into_the_server_env() -> None:
    assert install.server_entry(language="ru")["env"]["PG_EXPLORER_MCP_LANG"] == "ru"


def test_check_speaks_russian_when_asked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    assert install.main(["--check", "--lang", "ru"]) == 1
    output = capsys.readouterr().out
    assert f"протокол {SUPPORTED_PROTOCOL_VERSIONS[0]}" in output
    assert "база: недоступна" in output


def test_language_comes_from_the_locale_and_is_written_into_the_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    for name in ("PG_EXPLORER_MCP_LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANG", "ru_RU.UTF-8")
    assert install.main(["--client", "qwen"]) == 1
    settings = read(tmp_path / ".qwen" / "settings.json")
    assert isinstance(settings, dict)
    assert settings["mcpServers"]["pg"]["env"]["PG_EXPLORER_MCP_LANG"] == "ru"
    output = capsys.readouterr().out
    assert "MCP-сервер 'pg' зарегистрирован" in output
    assert "дальше: qwen extensions link" in output


@pytest.mark.parametrize(
    "line",
    [
        "database: connected to shop as agent, PostgreSQL 16.4",
        "база: подключено к shop под ролью agent, PostgreSQL 16.4",
    ],
)
def test_a_connection_is_recognised_in_either_language(line: str) -> None:
    assert install.ready(f"pg-explorer-mcp 0.3.0 on Python 3.9.6\n{line}\nlimits: read only = on")


def test_an_unavailable_database_is_not_a_connection() -> None:
    assert not install.ready("database: unavailable. Nothing accepts connections at db:5432.")


@pytest.mark.parametrize(
    "line",
    [
        "stands: 53 (dev1–dev50, ift1–ift3), connections in the registry: 2100",
        "стенды: 2 (dev1–dev2), подключений в реестре: 3",
    ],
)
def test_an_entry_for_stands_is_ready_once_it_finds_them(line: str) -> None:
    assert install.ready(f"pg-explorer-mcp 0.3.0 on Python 3.9.6\nserver name: pg-stands\n{line}")


@pytest.mark.parametrize("codepage", ["cp1252", "cp866"])
def test_a_code_page_without_cyrillic_or_dashes_does_not_crash_the_output(
    codepage: str, unreachable_env: dict[str, str]
) -> None:
    # An agent reads install.py through a pipe, where Python uses the system code page: cp1252 on
    # English Windows has no Cyrillic, and cp866 has no dash, which the profile warning contains.
    env = dict(unreachable_env, PYTHONIOENCODING=codepage, PG_EXPLORER_MCP_PROFILE="admin")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "install.py"), "--check", "--lang", "ru"],
        capture_output=True,
        env=env,
        timeout=60,
        check=False,
    )
    output = proc.stdout.decode(codepage) + proc.stderr.decode(codepage, "replace")
    assert "Traceback" not in output
    assert proc.returncode == 1  # the database is unreachable, and the script says so
    assert "PG_EXPLORER_MCP_PROFILE='admin'" in output


def test_old_python_is_refused_in_the_chosen_language(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "version_info", (3, 8, 18))
    with pytest.raises(SystemExit, match=r"pg-explorer-mcp нужен Python 3\.9 или новее"):
        install.main(["--lang", "ru", "--check"])


def test_the_entry_names_the_server() -> None:
    assert install.server_entry()["env"]["PG_EXPLORER_MCP_NAME"] == "pg"
    assert install.server_entry(name="sales")["env"]["PG_EXPLORER_MCP_NAME"] == "pg-sales"


def test_a_further_database_registers_next_to_pg(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    assert install.main(["--client", "qwen"]) == 1
    monkeypatch.setenv("PGDATABASE", "sales")
    assert install.main(["--client", "qwen", "--name", "sales"]) == 1
    settings = read(tmp_path / ".qwen" / "settings.json")
    assert isinstance(settings, dict)
    servers = settings["mcpServers"]
    assert set(servers) == {"pg", "pg-sales"}
    assert (servers["pg"]["env"]["PGDATABASE"], servers["pg"]["env"]["PG_EXPLORER_MCP_NAME"]) == ("pg_mcp_test", "pg")
    assert (servers["pg-sales"]["env"]["PGDATABASE"], servers["pg-sales"]["env"]["PG_EXPLORER_MCP_NAME"]) == (
        "sales",
        "pg-sales",
    )
    assert "registered MCP server 'pg-sales'" in capsys.readouterr().out


def test_an_entry_for_many_stands_is_ready_without_reaching_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    stands = tmp_path / "stands.conf"
    stands.write_text(f"[dev1.orders.billing]\nhost=127.0.0.1\nport={unreachable_env['PGPORT']}\n", encoding="utf-8")
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS", "*")
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(stands))
    monkeypatch.setenv("PGSERVICEFILE", str(tmp_path / "absent.conf"))
    assert install.main(["--client", "qwen", "--name", "stands"]) == 0
    settings = read(tmp_path / ".qwen" / "settings.json")
    assert isinstance(settings, dict)
    env = settings["mcpServers"]["pg-stands"]["env"]
    assert (env["PG_EXPLORER_MCP_STANDS"], env["PG_EXPLORER_MCP_STANDS_FILE"], env["PG_EXPLORER_MCP_NAME"]) == (
        "*",
        str(stands),
        "pg-stands",
    )
    assert "stands: 1 (dev1), connections in the registry: 1" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["Sales", "sales_db", "-sales", "", "x" * 31])
def test_names_that_would_not_make_a_clean_entry_are_refused(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        install.main(["--check", "--lang", "en", f"--name={name}"])  # = keeps "-sales" from looking like an option
    assert "cannot be a server name" in capsys.readouterr().err


def test_print_shows_the_entry_for_cursor_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    isolated(monkeypatch, tmp_path, unreachable_env)
    assert install.main(["--client", "cursor", "--print", "--lang", "en"]) == 0
    out = capsys.readouterr().out
    first, _, body = out.partition("\n")
    assert first == f"for Cursor, add this to {tmp_path / '.cursor' / 'mcp.json'}:"
    entry = json.loads(body)["mcpServers"]["pg"]
    assert entry["args"] == ["-I", install.RUN_PY]
    assert "timeout" not in entry
    assert not (tmp_path / ".cursor").exists()


def test_print_for_jetbrains_says_where_to_paste(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    isolated(monkeypatch, tmp_path, unreachable_env)
    assert install.main(["--client", "jetbrains", "--print", "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("JetBrains AI Assistant keeps its servers in the IDE: Settings | Tools | AI Assistant")
    assert '"mcpServers"' in out


def test_registering_with_vscode_writes_its_own_format(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    isolated(monkeypatch, tmp_path, unreachable_env)
    assert install.main(["--client", "vscode", "--lang", "en"]) == 1  # registered; the database is unreachable
    path = clients.CLIENTS["vscode"].path(os.environ, Path.home(), "pg")
    assert path is not None
    assert path.is_relative_to(tmp_path)
    server = json.loads(path.read_text(encoding="utf-8"))["servers"]["pg"]
    assert (server["type"], server["command"]) == ("stdio", sys.executable)
    out = capsys.readouterr().out
    assert f"registered MCP server 'pg' in {path}" in out
    assert "extensions link" not in out  # only GigaCode and Qwen Code link the extension


def test_a_client_file_with_comments_gets_the_snippet_instead(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    isolated(monkeypatch, tmp_path, unreachable_env)
    settings = tmp_path / ".cursor" / "mcp.json"
    settings.parent.mkdir()
    settings.write_text('{\n  // mine\n  "mcpServers": {}\n}\n', encoding="utf-8")
    assert not install.install_into("cursor", "pg", install.server_entry())
    out = capsys.readouterr().out
    assert f"{settings} is not plain JSON" in out
    assert '"mcpServers"' in out
    assert settings.read_text(encoding="utf-8") == '{\n  // mine\n  "mcpServers": {}\n}\n'


def test_the_other_installed_clients_are_offered_at_a_terminal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    isolated(monkeypatch, tmp_path, unreachable_env)
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".lmstudio").mkdir()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["n", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt: (sys.stdout.write(prompt), next(answers))[1])
    entry = install.server_entry()
    install.offer_clients("pg", entry, besides="gigacode")
    out = capsys.readouterr().out
    assert "Also found Cursor, LM Studio. Register pg there too? [y/N]" in out
    assert "--client cursor|lmstudio" in out
    assert not (tmp_path / ".cursor" / "mcp.json").exists()
    install.offer_clients("pg", entry, besides="gigacode")
    for path in (tmp_path / ".cursor" / "mcp.json", tmp_path / ".lmstudio" / "mcp.json"):
        assert set(json.loads(path.read_text(encoding="utf-8"))["mcpServers"]) == {"pg"}
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    capsys.readouterr()
    install.offer_clients("pg", entry, besides="gigacode")
    assert capsys.readouterr().out == ""


def test_a_line_that_is_not_json_on_the_server_s_stdout_does_not_hide_the_replies(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """stdout is the protocol's, but a stray print of a broken build must not end the check before the replies."""
    replies = [
        "not json",
        json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-11-25"}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"text": "database: connected to shop"}]}}),
    ]
    lines = [f"sys.stdout.write({line!r} + chr(10))" for line in replies]
    entry = {"command": sys.executable, "args": ["-c", "import sys; " + "; ".join(lines)]}
    assert install.check(entry) is True
    out = capsys.readouterr().out
    assert "protocol 2025-11-25" in out
    assert "database: connected to shop" in out


def test_an_answer_without_text_is_not_a_ready_server(capsys: pytest.CaptureFixture[str]) -> None:
    """`status` came back with nothing to read in it: the check ends with its message, not a traceback."""
    replies = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": []}}),
    ]
    lines = [f"sys.stdout.write({line!r} + chr(10))" for line in replies]
    entry = {"command": sys.executable, "args": ["-c", "import sys; " + "; ".join(lines)]}
    assert install.check(entry) is False
    out = capsys.readouterr().out
    assert "protocol ?" in out  # even a version the reply did not name does not end the check
    assert "did not answer as expected" in out


def test_a_path_with_a_space_is_quoted_as_the_platforms_shell_needs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The printed commands are pasted back: a word the shell would split has to arrive quoted."""
    monkeypatch.setattr(os, "name", "posix")  # the os of install is this very module
    assert install.shell_word("/opt/my app/install.py") == "'/opt/my app/install.py'"
    assert install.shell_word("/opt/plain/install.py") == "/opt/plain/install.py"
    monkeypatch.setattr(os, "name", "nt")
    assert install.shell_word("C:\\Program Files\\install.py") == '"C:\\Program Files\\install.py"'
    assert install.shell_word("C:\\plain\\install.py") == "C:\\plain\\install.py"


def test_a_stream_that_cannot_be_reconfigured_is_left_as_it_is(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str]
) -> None:
    """Through a pipe Python writes in the system code page, which may lack Cyrillic: the streams are switched to
    replacing what they cannot write, except the ones that have no reconfigure at all."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    assert install.main(["--client", "cursor", "--print", "--lang", "en"]) == 0
    assert "for Cursor, add this to" in out.getvalue()


def test_a_client_that_keeps_no_file_gets_the_entry_printed_and_counts_as_registered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """JetBrains AI Assistant keeps its servers in its settings window: nothing can be written, and that is no
    failure."""
    isolated(monkeypatch, tmp_path, unreachable_env)
    assert install.install_into("jetbrains", "pg", install.server_entry()) is True
    out = capsys.readouterr().out
    assert "JetBrains AI Assistant keeps its servers in the IDE" in out
    assert '"mcpServers"' in out
    ours = registry_files(install.shell_env())[0].parent  # the lock lives next to the registry: AppData on Windows
    written = {child.relative_to(tmp_path).parts[0] for child in tmp_path.iterdir()}
    assert written == {ours.relative_to(tmp_path).parts[0]}


def test_a_closed_terminal_ends_the_offer_of_the_other_clients(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A terminal that went away while the question waited: no answer is not a yes, and not a traceback."""
    isolated(monkeypatch, tmp_path, unreachable_env)
    (tmp_path / ".cursor").mkdir()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def closed(prompt: str) -> str:
        raise EOFError(prompt)

    monkeypatch.setattr("builtins.input", closed)
    install.offer_clients("pg", install.server_entry(), besides="gigacode")
    assert capsys.readouterr().out == ""  # neither the hint nor a traceback: the terminal is gone
    assert not (tmp_path / ".cursor" / "mcp.json").exists()


def test_an_option_given_before_the_subcommand_survives_it() -> None:
    """A subparser parses into a fresh namespace whose keys are copied over the parent's, defaults
    included: without SUPPRESS, `--client qwen import …` would come out as the subcommand's own
    `gigacode`, and the command would write where the user did not ask it to."""
    args = install.build_parser().parse_args(
        ["--client", "qwen", "--profile", "analyst", "--print", "import", "dbeaver"]
    )
    assert args.client == "qwen"
    assert args.profile == "analyst"
    assert args.print is True


def test_the_same_option_after_the_subcommand_wins_over_the_one_before_it() -> None:
    args = install.build_parser().parse_args(["--client", "qwen", "import", "dbeaver", "--client", "cursor"])
    assert args.client == "cursor"


def test_the_command_line_defaults_survive_the_subcommand() -> None:
    args = install.build_parser().parse_args(["import", "dbeaver"])
    assert (args.client, args.profile, args.print) == ("gigacode", None, False)


def test_lang_given_before_the_export_and_password_commands_survives_them() -> None:
    """`--lang` of export and password brings no default of its own either: what the command line
    parsed before the command is what the command sees."""
    export = install.build_parser().parse_args(["--lang", "en", "export", "pg-service"])
    password = install.build_parser().parse_args(["--lang", "ru", "password", "--move"])
    assert (export.lang, password.lang) == ("en", "ru")
