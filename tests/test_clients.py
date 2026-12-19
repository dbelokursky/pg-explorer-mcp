"""MCP clients: where each keeps its servers, how it wraps the entry, and writing into its file."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from pg_explorer_mcp import clients, user_files
from pg_explorer_mcp.clients import CLIENTS, ClientConfigError

ENTRY = {
    "command": "/usr/bin/python3",
    "args": ["-I", "/opt/pg-explorer-mcp/run.py"],
    "timeout": 30000,
    "env": {
        "PGHOST": "db.example",
        "PG_EXPLORER_MCP_NAME": "pg",
        "PG_EXPLORER_MCP_LANG": "ru",
        "PGAPPNAME": 'quote " and кириллица',
    },
}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(sys, "platform", "darwin")
    return tmp_path


class TestPlaces:
    @pytest.mark.parametrize(
        ("platform", "env", "expected"),
        [
            ("win32", {"APPDATA": "/roaming"}, Path("/roaming")),
            ("win32", {}, Path("/home/me/AppData/Roaming")),
            ("darwin", {}, Path("/home/me/Library/Application Support")),
            ("linux", {"XDG_CONFIG_HOME": "/xdg"}, Path("/xdg")),
            ("linux", {}, Path("/home/me/.config")),
        ],
    )
    def test_app_data_follows_the_system(
        self, monkeypatch: pytest.MonkeyPatch, platform: str, env: dict[str, str], expected: Path
    ) -> None:
        monkeypatch.setattr(sys, "platform", platform)
        assert clients.app_data(env, Path("/home/me")) == expected

    def test_every_client_knows_its_file(self, home: Path) -> None:
        support = home / "Library" / "Application Support"
        places = {key: client.path({}, home, "pg") for key, client in CLIENTS.items()}
        assert places == {
            "gigacode": home / ".gigacode" / "settings.json",
            "qwen": home / ".qwen" / "settings.json",
            "vscode": support / "Code" / "User" / "mcp.json",
            "cursor": home / ".cursor" / "mcp.json",
            "windsurf": home / ".config" / "devin" / "mcp_config.json",
            "cline": home / ".cline" / "data" / "settings" / "cline_mcp_settings.json",
            "roo": support / "Code/User/globalStorage/rooveterinaryinc.roo-cline/settings/mcp_settings.json",
            "continue": home / ".continue" / "mcpServers" / "pg.yaml",
            "lmstudio": home / ".lmstudio" / "mcp.json",
            "claude-desktop": support / "Claude" / "claude_desktop_config.json",
            "junie": home / ".junie" / "mcp" / "mcp.json",
            "jetbrains": None,
        }

    def test_windsurf_writes_where_its_file_already_is(self, home: Path) -> None:
        windsurf = CLIENTS["windsurf"]
        legacy = home / ".codeium" / "windsurf" / "mcp_config.json"
        legacy.parent.mkdir(parents=True)
        assert windsurf.path({}, home, "pg") == legacy  # only the old folder: the old file
        newest = home / ".config" / "devin" / "mcp_config.json"
        newest.parent.mkdir(parents=True)
        assert windsurf.path({}, home, "pg") == newest  # the new folder wins over the old one
        legacy.write_text("{}", encoding="utf-8")
        assert windsurf.path({}, home, "pg") == legacy  # but a file in use wins over a folder

    def test_cline_is_found_by_its_new_folder_or_the_old_extension_storage(self, home: Path) -> None:
        cline = CLIENTS["cline"]
        assert not cline.present({}, home)
        (home / "Library/Application Support/Code/User/globalStorage/saoudrizwan.claude-dev").mkdir(parents=True)
        assert cline.present({}, home)
        assert cline.path({}, home, "pg") == home / ".cline" / "data" / "settings" / "cline_mcp_settings.json"

    def test_installed_clients_are_told_by_their_folders(self, home: Path) -> None:
        assert clients.installed({}, home) == []
        (home / ".cursor").mkdir()
        (home / "Library" / "Application Support" / "Claude").mkdir(parents=True)
        (home / ".qwen").mkdir()
        assert [client.key for client in clients.installed({}, home)] == ["qwen", "cursor", "claude-desktop"]
        assert [client.key for client in clients.installed({}, home, besides="qwen")] == ["cursor", "claude-desktop"]


class TestEntry:
    def test_only_the_clients_that_read_milliseconds_get_the_timeout(self) -> None:
        assert clients.server(CLIENTS["gigacode"], ENTRY)["timeout"] == 30000
        assert clients.server(CLIENTS["junie"], ENTRY)["timeout"] == 30000
        assert "timeout" not in clients.server(CLIENTS["cline"], ENTRY)  # Cline counts seconds
        assert "timeout" not in clients.server(CLIENTS["cursor"], ENTRY)

    def test_an_entry_without_env_stays_without_one(self) -> None:
        """Nothing to pass on: the file holds exactly the entry, and a Continue block has no env section."""
        bare = {"command": "/usr/bin/python3", "args": ["-I", "run.py"]}
        assert clients.server(CLIENTS["gigacode"], bare) == bare
        assert clients.server(CLIENTS["vscode"], bare) == {"type": "stdio", **bare}
        assert "env" not in clients.snippet(CLIENTS["continue"], "pg", bare)

    def test_gigacode_and_qwen_read_the_same_entry(self) -> None:
        """Two files, one format: install.register writes both through CLIENTS["gigacode"]."""
        assert clients.server(CLIENTS["qwen"], ENTRY) == clients.server(CLIENTS["gigacode"], ENTRY) == ENTRY

    def test_vscode_wants_a_type_and_cline_and_roo_an_enabled_flag(self) -> None:
        assert list(clients.server(CLIENTS["vscode"], ENTRY))[:2] == ["type", "command"]
        assert clients.server(CLIENTS["vscode"], ENTRY)["type"] == "stdio"
        assert clients.server(CLIENTS["cline"], ENTRY)["disabled"] is False
        assert clients.server(CLIENTS["roo"], ENTRY)["disabled"] is False

    def test_snippets_wrap_the_entry_as_each_client_does(self) -> None:
        lmstudio = json.loads(clients.snippet(CLIENTS["lmstudio"], "pg", ENTRY))
        assert lmstudio == {"mcpServers": {"pg": {key: ENTRY[key] for key in ("command", "args", "env")}}}
        assert json.loads(clients.snippet(CLIENTS["cursor"], "pg", ENTRY))["mcpServers"]["pg"]["type"] == "stdio"
        vscode = json.loads(clients.snippet(CLIENTS["vscode"], "pg-stands", ENTRY))
        assert vscode["servers"]["pg-stands"]["type"] == "stdio"

    def test_the_continue_block_is_yaml_with_json_strings(self) -> None:
        assert clients.snippet(CLIENTS["continue"], "pg", ENTRY) == (
            'name: "pg"\n'
            "version: 0.0.1\n"
            "schema: v1\n"
            "mcpServers:\n"
            '  - name: "pg"\n'
            "    type: stdio\n"
            '    command: "/usr/bin/python3"\n'
            "    args:\n"
            '      - "-I"\n'
            '      - "/opt/pg-explorer-mcp/run.py"\n'
            "    env:\n"
            '      "PGHOST": "db.example"\n'
            '      "PG_EXPLORER_MCP_NAME": "pg"\n'
            '      "PG_EXPLORER_MCP_LANG": "ru"\n'
            '      "PGAPPNAME": "quote \\" and кириллица"\n'
        )


class TestWrite:
    def test_a_new_file_is_made_with_its_folders(self, home: Path) -> None:
        client = CLIENTS["claude-desktop"]
        path = client.path({}, home, "pg")
        assert path is not None
        assert clients.write(client, path, "pg", ENTRY) is None
        assert json.loads(path.read_text(encoding="utf-8")) == {"mcpServers": {"pg": clients.server(client, ENTRY)}}

    def test_other_servers_and_settings_stay_and_a_copy_is_kept(self, tmp_path: Path) -> None:
        path = tmp_path / "mcp.json"
        path.write_text(json.dumps({"theme": "dark", "servers": {"other": {"command": "x"}}}), encoding="utf-8")
        backup = clients.write(CLIENTS["vscode"], path, "pg", ENTRY)
        assert backup is not None
        assert json.loads(backup.read_text(encoding="utf-8"))["servers"] == {"other": {"command": "x"}}
        settings = json.loads(path.read_text(encoding="utf-8"))
        assert settings["theme"] == "dark"
        assert set(settings["servers"]) == {"other", "pg"}

    def test_an_empty_file_is_as_good_as_none(self, tmp_path: Path) -> None:
        path = tmp_path / "mcp.json"
        path.write_text("  \n", encoding="utf-8")
        clients.write(CLIENTS["cursor"], path, "pg", ENTRY)
        assert set(json.loads(path.read_text(encoding="utf-8"))["mcpServers"]) == {"pg"}

    @pytest.mark.parametrize(
        "text",
        ['{\n  // comments are fine for the client, not for json\n  "servers": {}\n}', '{"servers": []}', "[]"],
    )
    def test_a_file_it_cannot_merge_into_is_left_alone(self, tmp_path: Path, text: str) -> None:
        path = tmp_path / "mcp.json"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(ClientConfigError) as caught:
            clients.write(CLIENTS["vscode"], path, "pg", ENTRY)
        assert json.loads(str(caught.value))["servers"]["pg"]["type"] == "stdio"
        assert path.read_text(encoding="utf-8") == text
        assert list(tmp_path.glob("*.bak-*")) == []

    def test_a_file_that_cannot_be_read_is_left_alone_the_same_way(self, tmp_path: Path) -> None:
        """UTF-16, what PowerShell's > writes, was a UnicodeDecodeError traceback; a folder, an OSError one."""
        path = tmp_path / "settings.json"
        utf16 = '{\n  "mcpServers": {}\n}\n'.encode("utf-16")
        path.write_bytes(utf16)
        with pytest.raises(ClientConfigError) as caught:
            clients.write(CLIENTS["gigacode"], path, "pg", ENTRY)
        assert json.loads(str(caught.value)) == {"mcpServers": {"pg": ENTRY}}
        assert path.read_bytes() == utf16
        with pytest.raises(ClientConfigError) as caught:
            clients.write(CLIENTS["gigacode"], tmp_path, "pg", ENTRY)  # a folder where the file should be
        assert json.loads(str(caught.value))["mcpServers"]["pg"]["command"] == ENTRY["command"]
        assert list(tmp_path.iterdir()) == [path]

    def test_a_file_saved_with_a_bom_is_read_as_the_json_it_is(self, tmp_path: Path) -> None:
        """PowerShell and half the editors of Windows write UTF-8 with a BOM: plain JSON all the same."""
        path = tmp_path / "settings.json"
        path.write_bytes('{"mcpServers": {}}\n'.encode("utf-8-sig"))
        backup = clients.write(CLIENTS["gigacode"], path, "pg", ENTRY)
        assert backup is not None
        assert json.loads(path.read_text(encoding="utf-8-sig"))["mcpServers"]["pg"] == ENTRY

    def test_a_continue_block_replaces_the_old_one(self, home: Path) -> None:
        client = CLIENTS["continue"]
        path = client.path({}, home, "pg")
        assert path is not None
        clients.write(client, path, "pg", ENTRY)
        backup = clients.write(client, path, "pg", {**ENTRY, "args": ["-I", "/new/run.py"]})
        assert backup is not None
        assert '      - "/new/run.py"\n' in path.read_text(encoding="utf-8")
        assert '      - "/opt/pg-explorer-mcp/run.py"\n' in backup.read_text(encoding="utf-8")

    def test_two_writings_within_a_second_keep_both_copies(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both copies used to take the name of the second they were made in: the second wrote over the first."""
        monkeypatch.setattr(user_files, "_now", lambda: "20261126-120000")
        path = tmp_path / "mcp.json"
        path.write_text('{"servers": {"old": {"command": "x"}}}\n', encoding="utf-8")
        clients.write(CLIENTS["vscode"], path, "pg", ENTRY)
        clients.write(CLIENTS["vscode"], path, "other", ENTRY)
        assert sorted(child.name for child in tmp_path.iterdir()) == [
            "mcp.json",
            "mcp.json.bak-20261126-120000",
            "mcp.json.bak-20261126-120000-2",
        ]
        first, second = (
            json.loads((tmp_path / name).read_text(encoding="utf-8"))
            for name in ("mcp.json.bak-20261126-120000", "mcp.json.bak-20261126-120000-2")
        )
        assert (set(first["servers"]), set(second["servers"])) == ({"old"}, {"old", "pg"})

    def test_the_new_text_waits_in_a_file_of_its_own_and_nothing_is_left_behind(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every text used to wait in one file, <name>.tmp: two commands wrote into it one after the other."""
        waiting: list[str] = []
        place = user_files.place

        def keeping(staged: tuple[Path, Path, Path]) -> Path | None:
            waiting.append(staged[2].name)
            return place(staged)

        monkeypatch.setattr("pg_explorer_mcp.clients.place", keeping)
        path = tmp_path / "mcp.json"
        clients.write(CLIENTS["vscode"], path, "pg", ENTRY)
        clients.write(CLIENTS["vscode"], path, "other", ENTRY)
        assert len(set(waiting)) == 2
        assert all(name.startswith("mcp.json.pg-explorer-mcp-new-") for name in waiting)
        assert not [child for child in tmp_path.iterdir() if child.name.endswith(".tmp")]


class TestServerEntry:
    """The entry itself, before a client wraps it: the interpreter, run.py and the settings passed on."""

    def test_the_entry_names_itself_and_passes_the_settings_on_but_never_the_password(self) -> None:
        entry = clients.server_entry(
            {"PGHOST": "db.example", "PGPASSWORD": "a secret", "PGUSER": "app"}, "/opt/run.py", "analyst", "ru", "sales"
        )
        assert entry == {
            "command": sys.executable,
            "args": ["-I", "/opt/run.py"],
            "timeout": 30000,
            "env": {
                "PGHOST": "db.example",
                "PGUSER": "app",
                "PG_EXPLORER_MCP_NAME": "pg-sales",
                "PG_EXPLORER_MCP_PROFILE": "analyst",
                "PG_EXPLORER_MCP_LANG": "ru",
            },
        }

    def test_the_entry_is_pg_or_pg_name_for_a_further_database(self) -> None:
        assert (clients.server_name(), clients.server_name("sales")) == ("pg", "pg-sales")
        assert clients.server_entry({}, "/opt/run.py")["env"] == {"PG_EXPLORER_MCP_NAME": "pg"}

    def test_the_folder_of_the_old_extension_sits_next_to_the_settings_file(self, home: Path) -> None:
        assert clients.old_extension("gigacode", {}, home) is None
        old = home / ".gigacode" / "extensions" / "pg-mcp"
        old.mkdir(parents=True)
        assert clients.old_extension("gigacode", {}, home) == old
        assert clients.old_extension("jetbrains", {}, home) is None  # no settings file: no extension link
