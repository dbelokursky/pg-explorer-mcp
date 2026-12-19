"""install.py import: previews, writing, the service file, DBeaver and the JetBrains IDEs, what an agent is told."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

import install
from pg_explorer_mcp import i18n, imports, passwords
from tests.helpers import ROOT, Memory
from tests.imports_helpers import (
    data_source,
    datagrip_files,
    dbeaver_workspace,
    postgres,
    ssh_configs,
    ssh_properties,
    tls_handler,
)
from tests.install_helpers import (
    dbeaver_folder,
    read,
    use_env,
)


def test_import_previews_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    monkeypatch.setenv("PGPASSFILE", str(tmp_path / "pgpass"))
    assert install.main(["import", "dbeaver", "--workspace", str(dbeaver_folder(tmp_path)), "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert "2 connections go into" in out
    assert "[dev7.orders.billing]  dev7-db.example:5432" in out
    assert "This was a preview, nothing was written." in out
    assert "s3cret" not in out
    assert "pw" not in out.replace("pg-explorer-mcp", "")
    assert not (tmp_path / "stands.conf").exists()
    assert not (tmp_path / "pgpass").exists()


def test_import_write_registers_pg_stands_next_to_pg(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    own_password_store: Memory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    monkeypatch.setenv("PGPASSFILE", str(tmp_path / "pgpass"))
    offers: list[dict[str, object]] = []
    monkeypatch.setattr(install, "offer_export", lambda **kwargs: offers.append(kwargs))
    assert install.main(["--client", "qwen"]) == 1  # the plain entry: its database is unreachable
    argv = [
        "import",
        "dbeaver",
        "--workspace",
        str(dbeaver_folder(tmp_path)),
        "--write",
        "--client",
        "qwen",
        "--lang",
        "en",
    ]
    assert install.main(argv) == 0  # the stands are found, which is all the check asks of a stands entry
    out = capsys.readouterr().out
    assert "stands: 2 (dev7, ift2), connections in the registry: 2" in out
    assert "2 passwords are in the password store (the memory of the tests)" in out
    assert "s3cret" not in out
    assert own_password_store.text.splitlines() == [
        "dev7-db.example:5432:orders:billing:s3cret",
        "ift2-db.example:5432:shop:shop:pw",
    ]
    assert not (tmp_path / "pgpass").exists()  # the import writes no file of passwords (ADR 0012)
    settings = read(tmp_path / ".qwen" / "settings.json")
    assert isinstance(settings, dict)
    servers = settings["mcpServers"]
    assert set(servers) == {"pg", "pg-stands"}
    assert servers["pg-stands"]["env"]["PG_EXPLORER_MCP_STANDS"] == "*"
    assert "PG_EXPLORER_MCP_STANDS" not in servers["pg"]["env"]
    assert offers == [{}, {"besides": "dbeaver"}]  # the stands are in DBeaver already


def test_import_write_refuses_to_lose_the_passwords_where_there_is_no_store(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    own_password_store: Memory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    monkeypatch.setattr(install, "offer_export", lambda **_kwargs: None)
    passwords.use(None)
    argv = ["import", "dbeaver", "--workspace", str(dbeaver_folder(tmp_path)), "--write", "--lang", "en"]
    assert install.main(argv) == 1
    assert "the passwords of the import would go nowhere: nothing was written" in capsys.readouterr().out
    assert not (tmp_path / "stands.conf").exists()
    assert own_password_store.text == ""


@pytest.mark.usefixtures("own_password_store")
def test_import_write_prints_the_entry_of_the_stands_and_registers_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    argv = [
        "import",
        "dbeaver",
        "--workspace",
        str(dbeaver_folder(tmp_path)),
        "--write",
        "--client",
        "cursor",
        "--print",
        "--lang",
        "en",
    ]
    assert install.main(argv) == 0
    out = capsys.readouterr().out
    head, _, body = out.partition(f"for Cursor, add this to {tmp_path / '.cursor' / 'mcp.json'}:\n")
    assert head  # the preview of the import comes first
    assert json.loads(body)["mcpServers"]["pg-stands"]["env"]["PG_EXPLORER_MCP_STANDS"] == "*"
    assert (tmp_path / "stands.conf").exists()  # the registry is written: --print is about the entry only
    assert not (tmp_path / ".cursor").exists()


@pytest.mark.usefixtures("own_password_store")
def test_import_write_answers_1_when_the_entry_of_the_stands_could_not_be_registered(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    settings = tmp_path / ".cursor" / "mcp.json"
    settings.parent.mkdir(parents=True)
    settings.write_text("{\n  // the agent allows comments, json does not\n}\n", encoding="utf-8")
    monkeypatch.setattr(install, "check", lambda _entry: pytest.fail("nothing is registered to check"))
    argv = [
        "import",
        "dbeaver",
        "--workspace",
        str(dbeaver_folder(tmp_path)),
        "--write",
        "--client",
        "cursor",
        "--lang",
        "en",
    ]
    assert (
        install.main(argv) == 1
    )  # the registry is written, the entry for the stands is not: said, as the plain registration says it
    assert "is not plain JSON" in capsys.readouterr().out
    assert (tmp_path / "stands.conf").exists()
    assert settings.read_text(encoding="utf-8").startswith("{\n  //")


def test_import_pg_service_needs_a_file_and_dbeaver_a_workspace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    assert install.main(["import", "pg-service", "--lang", "en"]) == 2
    assert "pg-service needs the file" in capsys.readouterr().out
    assert install.main(["import", "dbeaver", "--lang", "en"]) == 2  # HOME is empty here
    assert "were not found on this machine" in capsys.readouterr().out
    assert install.main(["import", "dbeaver", "--workspace", str(tmp_path), "--lang", "en"]) == 1
    assert "cannot read" in capsys.readouterr().out
    assert (
        install.main(
            ["import", "dbeaver", "--workspace", str(dbeaver_folder(tmp_path)), "--stand-pattern", "(x", "--lang", "en"]
        )
        == 1
    )
    assert "not a regular expression" in capsys.readouterr().out


def test_import_pg_service_previews_the_sections_of_the_file_and_print_shows_the_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """`install.py import pg-service <file>`: the file named is read, and --print shows the entry of the stands
    instead of registering it, in a preview too."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    file = tmp_path / "service.conf"
    file.write_text(
        "[dev7-orders]\nhost=dev7-db\nport=6432\ndbname=orders\nuser=billing\npassword=pw\nsslmode=require\n",
        encoding="utf-8",
    )
    argv = ["import", "pg-service", str(file), "--print", "--client", "cursor", "--lang", "en"]
    assert install.main(argv) == 0
    out = capsys.readouterr().out
    assert f"reading {file}" in out
    assert "[dev7.orders.billing]  dev7-db:6432" in out
    assert "This was a preview, nothing was written." in out
    assert f"for Cursor, add this to {tmp_path / '.cursor' / 'mcp.json'}:" in out
    assert '"PG_EXPLORER_MCP_STANDS": "*"' in out
    assert not (tmp_path / "stands.conf").exists()
    assert not (tmp_path / ".cursor").exists()


def test_import_honors_the_options_given_before_the_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """`--print --client cursor` given before `import` reach it the same as after: the subcommand's
    defaults no longer replace them, and the preview names Cursor, not GigaCode."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    file = tmp_path / "service.conf"
    file.write_text(
        "[dev7-orders]\nhost=dev7-db\nport=6432\ndbname=orders\nuser=billing\npassword=pw\nsslmode=require\n",
        encoding="utf-8",
    )
    argv = ["--print", "--client", "cursor", "--lang", "en", "import", "pg-service", str(file)]
    assert install.main(argv) == 0
    out = capsys.readouterr().out
    assert "This was a preview, nothing was written." in out
    assert f"for Cursor, add this to {tmp_path / '.cursor' / 'mcp.json'}:" in out
    assert "GigaCode" not in out
    assert not (tmp_path / "stands.conf").exists()


def test_import_dbeaver_brings_the_tls_along_and_leaves_out_a_client_certificate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    own_password_store: Memory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A connection that verified the certificate of the server landed in the registry with libpq's prefer, and
    one that logs in with a client certificate came without it: the preview said nothing of either."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    monkeypatch.setattr(install, "offer_export", lambda **_kwargs: None)
    verified = postgres(
        "orders on dev9",
        "dev9-db.example",
        "orders",
        user="billing",
        handlers={"postgre_ssl": tls_handler({"sslMode": "verify-full", "ssl.ca.cert": "/etc/my certs/ca.pem"})},
    )
    certificate = postgres(
        "crm on dev8",
        "dev8-db.example",
        "crm",
        user="crm",
        handlers={
            "postgre_ssl": tls_handler(
                {"sslMode": "require", "ssl.client.cert": "~/c.pem", "ssl.client.key": "~/c.key"}
            )
        },
    )
    folder = dbeaver_workspace(
        tmp_path / ".dbeaver",
        {"pg-1": verified, "pg-2": certificate},
        {"pg-1": {"user": "billing", "password": "s3cret"}, "pg-2": {"user": "crm", "password": "pw"}},
    )
    argv = ["import", "dbeaver", "--workspace", str(folder), "--write", "--client", "qwen", "--lang", "en"]
    assert install.main(argv) == 0
    out = capsys.readouterr().out
    assert "  [dev9.orders.billing]  dev9-db.example:5432" in out
    reason = "  DBeaver: crm on dev8  TLS with a client certificate or key, which the registry does not carry"
    assert reason in out
    lines = (tmp_path / "stands.conf").read_text(encoding="utf-8").splitlines()
    assert "sslmode=verify-full" in lines
    assert "sslrootcert=/etc/my certs/ca.pem" in lines
    assert "dev8" not in "\n".join(lines)
    assert own_password_store.text.splitlines() == ["dev9-db.example:5432:orders:billing:s3cret"]  # none of crm


def test_import_pg_service_leaves_out_what_the_registry_reads_and_names_the_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    unreachable_env: dict[str, str],
    own_password_store: Memory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The documented command on the file the registry reads itself. A section with a login per schema was copied
    under another name next to the original, and the registry held the stand twice."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    stands = tmp_path / "stands.conf"
    stands.write_text("[ift2.orders.billing]\nhost=ift2-db.example\n", encoding="utf-8")
    service = tmp_path / ".pg_service.conf"
    service.write_text(
        "[dev7.orders.hr]\nhost=dev7-db.example\ndbname=demo\nuser=hr_reader\npassword=pw\n\n"
        "[dev7-orders]\nhost=dev7-db.example\ndbname=orders\nuser=billing\npassword=pw\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(stands))
    # The registry's own service file, wherever the system keeps it (~/.pg_service.conf, on Windows
    # %APPDATA%\postgresql): named here, as the Windows job needs it.
    monkeypatch.setenv("PGSERVICEFILE", str(service))
    monkeypatch.setattr(install, "offer_export", lambda **_kwargs: None)
    argv = ["import", "pg-service", str(service), "--write", "--client", "qwen", "--lang", "en"]
    assert install.main(argv) == 0
    out = capsys.readouterr().out
    assert "  [dev7.orders.billing]  dev7-db.example:5432" in out
    reason = f"  pg_service.conf: dev7.orders.hr  in the registry already: it reads this section from {service}"
    assert reason in out
    assert "connections in the registry: 3" in out  # hr and billing of the service file, ift2 of stands.conf
    text = stands.read_text(encoding="utf-8")
    assert "[dev7.orders.billing]" in text
    assert "[ift2.orders.billing]" in text
    assert "hr_reader" not in text  # the section stays where the registry reads it, once
    assert own_password_store.text.splitlines() == ["dev7-db.example:5432:orders:billing:pw"]


def test_an_import_that_would_bring_nothing_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Every section of the file was left out (no database, no user): the preview names them and nothing is written."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    file = tmp_path / "service.conf"
    file.write_text("[reports]\nhost=db\n", encoding="utf-8")
    assert install.main(["import", "pg-service", str(file), "--lang", "en"]) == 1
    out = capsys.readouterr().out
    assert "nothing to import" in out
    assert "no database" in out
    assert not (tmp_path / "stands.conf").exists()


def test_import_datagrip_reads_the_ides_their_projects_and_the_project_named(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")  # the settings of the IDEs: ~/Library/Application Support
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    monkeypatch.setenv("PGPASSFILE", str(tmp_path / "pgpass"))
    assert install.main(["import", "datagrip", "--lang", "en"]) == 2  # HOME is empty here
    assert "pass --project with the folder of the project" in capsys.readouterr().out
    options = tmp_path / "Library" / "Application Support" / "JetBrains" / "IntelliJIdea2026.2" / "options"
    orders = data_source("orders on dev7", "jdbc:postgresql://dev7-db.example/orders", uuid="u1", user="billing")
    datagrip_files(options, [orders], application=True)
    shop = tmp_path / "IdeaProjects" / "shop"
    tunnelled = data_source(
        "IFT3", "jdbc:postgresql://localhost/shop", uuid="u3", user="shop", ssh=ssh_properties("c1")
    )  # its SSH configuration is one the IDE shares between projects
    datagrip_files(
        shop / ".idea", [data_source("IFT2", "jdbc:postgresql://ift2-db:6432/shop", uuid="u2", user="shop"), tunnelled]
    )
    ssh_configs(options, {"c1": "bastion.example:22"}, application=True)
    broken = tmp_path / "DataGripProjects" / "old" / ".idea"
    broken.mkdir(parents=True)
    (broken / "dataSources.xml").write_text("<project", encoding="utf-8")
    assert install.main(["import", "datagrip", "--project", str(shop), "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert f"reading {shop / '.idea'}\nreading {broken}\ncannot read {broken / 'dataSources.xml'}" in out
    assert f"reading {options}\n2 connections go into" in out  # the broken project leaves the others to read
    assert (
        "  [ift2.shop.shop]  ift2-db:6432  no saved password: put it in with "
        "`python3 install.py password --stand ift2 --schema shop`"
    ) in out
    assert "  [dev7.orders.billing]  dev7-db.example:5432  no saved password" in out
    assert "  DataGrip: IFT3  through an SSH tunnel via bastion.example:22: pg-explorer-mcp opens no tunnels" in out
    assert "This was a preview, nothing was written." in out
    assert not (tmp_path / "stands.conf").exists()


def test_a_terminal_user_is_offered_the_dbeaver_preview(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    monkeypatch.setenv("PGPASSFILE", str(tmp_path / "pgpass"))
    folder = dbeaver_folder(tmp_path)
    monkeypatch.setattr(imports, "dbeaver_workspace", lambda env, home=None: folder)  # noqa: ARG005
    monkeypatch.setattr(imports, "datagrip_folders", lambda env, home, project=None: [])  # noqa: ARG005
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["y", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt: (sys.stdout.write(prompt), next(answers))[1])
    install.offer_import("en")
    out = capsys.readouterr().out
    assert "Show what an import would bring into pg-explorer-mcp?" in out
    assert "2 connections go into" in out
    assert "To import them, run:" in out
    assert "--write" in out
    assert not (tmp_path / "stands.conf").exists()
    install.offer_import("en")
    out = capsys.readouterr().out
    assert "2 connections go into" not in out
    assert "To import them, run:" in out


def test_a_closed_terminal_ends_the_offer_of_an_import(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The question was asked and the terminal went away: no preview is run, nothing is written, no traceback."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    monkeypatch.setenv("PGPASSFILE", str(tmp_path / "pgpass"))
    folder = dbeaver_folder(tmp_path)
    monkeypatch.setattr(imports, "dbeaver_workspace", lambda env, home=None: folder)  # noqa: ARG005
    monkeypatch.setattr(imports, "datagrip_folders", lambda env, home, project=None: [])  # noqa: ARG005
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def closed(prompt: str) -> str:
        raise EOFError(prompt)

    monkeypatch.setattr("builtins.input", closed)
    install.offer_import("en")
    assert capsys.readouterr().out == ""
    assert not (tmp_path / "stands.conf").exists()


def test_an_agent_is_told_the_command_that_shows_the_dbeaver_preview(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """/pg:setup runs install.py with no terminal to answer the question; the output used to say nothing of DBeaver."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    folder = dbeaver_folder(tmp_path)
    monkeypatch.setattr(imports, "dbeaver_workspace", lambda env, home=None: folder)  # noqa: ARG005
    monkeypatch.setattr(imports, "datagrip_folders", lambda env, home, project=None: [])  # noqa: ARG005
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail(f"asked {prompt!r} with no terminal"))
    install.offer_import("en")
    assert capsys.readouterr().out == (
        f"DBeaver connections found in {folder}. To see what an import would bring into pg-explorer-mcp: "
        f"{sys.executable} {install.ROOT / 'install.py'} import dbeaver --lang en\n"
    )
    monkeypatch.setattr(imports, "dbeaver_workspace", lambda env, home=None: None)  # noqa: ARG005
    install.offer_import("en")
    assert capsys.readouterr().out == ""


def test_a_terminal_user_is_asked_once_about_dbeaver_and_the_jetbrains_ides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Both found make one question, not two in a row, and a yes shows what each import would bring."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    monkeypatch.setenv("PG_EXPLORER_MCP_STANDS_FILE", str(tmp_path / "stands.conf"))
    monkeypatch.setenv("PGPASSFILE", str(tmp_path / "pgpass"))
    folder = dbeaver_folder(tmp_path)
    options = tmp_path / "JetBrains" / "IntelliJIdea2026.2" / "options"
    shop = data_source("IFT3", "jdbc:postgresql://ift3-db:6432/shop", uuid="u3", user="shop")
    datagrip_files(options, [shop], application=True)
    monkeypatch.setattr(imports, "dbeaver_workspace", lambda env, home=None: folder)  # noqa: ARG005
    monkeypatch.setattr(imports, "datagrip_folders", lambda env, home, project=None: [options])  # noqa: ARG005
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["y", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt: (sys.stdout.write(prompt), next(answers))[1])
    install.offer_import("en")
    out = capsys.readouterr().out
    assert out.startswith(
        f"DBeaver connections found in {folder}. Data sources of DataGrip or another JetBrains IDE found in "
        f"{options}. Show what an import would bring into pg-explorer-mcp? [y/N] \n"
    )
    assert out.count("[y/N]") == 1
    assert out.index("[dev7.orders.billing]  dev7-db.example:5432") < out.index(f"reading {options}")
    assert "  [ift3.shop.shop]  ift3-db:6432  no saved password" in out
    command = f"{sys.executable} {install.ROOT / 'install.py'} import"
    assert out.endswith(
        f"To import them, run:\n  {command} dbeaver --write --lang en\n  {command} datagrip --write --lang en\n"
    )
    assert not (tmp_path / "stands.conf").exists()
    monkeypatch.setattr(imports, "dbeaver_workspace", lambda env, home=None: None)  # noqa: ARG005
    install.offer_import("en")
    assert capsys.readouterr().out == (
        f"Data sources of DataGrip or another JetBrains IDE found in {options}. Show what an import would bring "
        f"into pg-explorer-mcp? [y/N] To import them, run:\n  {command} datagrip --write --lang en\n"
    )


def test_an_agent_is_told_the_command_that_shows_the_jetbrains_preview(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, unreachable_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A user of DataGrip or IntelliJ IDEA hears of the import too; with DBeaver as well, each tool gets its line."""
    use_env(monkeypatch, unreachable_env, tmp_path)
    folders = [
        tmp_path / "DataGripProjects" / "stands" / ".idea",
        tmp_path / "JetBrains" / "DataGrip2026.2" / "options",
    ]
    monkeypatch.setattr(imports, "dbeaver_workspace", lambda env, home=None: None)  # noqa: ARG005
    monkeypatch.setattr(imports, "datagrip_folders", lambda env, home, project=None: folders)  # noqa: ARG005
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail(f"asked {prompt!r} with no terminal"))
    install.offer_import("en")
    command = f"{sys.executable} {install.ROOT / 'install.py'} import"
    jetbrains = (
        f"Data sources of DataGrip or another JetBrains IDE found in {folders[0]}, {folders[1]}. "
        f"To see what an import would bring into pg-explorer-mcp: {command} datagrip --lang en\n"
    )
    assert capsys.readouterr().out == jetbrains
    folder = tmp_path / ".dbeaver"
    monkeypatch.setattr(imports, "dbeaver_workspace", lambda env, home=None: folder)  # noqa: ARG005
    install.offer_import("en")
    assert capsys.readouterr().out == (
        f"DBeaver connections found in {folder}. To see what an import would bring into pg-explorer-mcp: "
        f"{command} dbeaver --lang en\n{jetbrains}"
    )


@pytest.mark.parametrize("language", i18n.LANGUAGES)
def test_setup_knows_every_line_that_names_an_import_preview(
    language: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Step 5 of /pg:setup offers /pg:import when the output has one of the phrases it quotes."""
    step = (ROOT / "commands" / "pg" / "setup.md").read_text(encoding="utf-8").split("\n5. ")[1].split("\n6. ")[0]
    phrases = [" ".join(quoted.split()) for quoted in re.findall(r'"([^"]+)"', step)]
    monkeypatch.setattr(imports, "dbeaver_workspace", lambda env, home=None: tmp_path)  # noqa: ARG005
    monkeypatch.setattr(imports, "datagrip_folders", lambda env, home, project=None: [tmp_path])  # noqa: ARG005
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with i18n.speaking(language):
        install.offer_import(language)
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert [line for line in lines if not any(phrase in line for phrase in phrases)] == []
