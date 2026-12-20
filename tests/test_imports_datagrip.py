"""Import of stand connections from DataGrip and the other JetBrains IDEs: the projects, the global data sources
of the IDE, the SSH configurations they name."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pg_explorer_mcp import exports, i18n, imports
from pg_explorer_mcp.imports import (
    ImportRefusedError,
    plan,
    preview,
    read_datagrip,
)
from tests.imports_helpers import (
    OLD_SSH_PROPERTIES,
    PATTERN,
    data_source,
    datagrip_files,
    ssh_configs,
    ssh_properties,
    store,
)


class TestDataGrip:
    def test_reads_postgres_data_sources_with_the_users_of_this_machine(self, tmp_path: Path) -> None:
        project = tmp_path / "project"
        datagrip_files(
            project / ".idea",
            [
                data_source(
                    "orders",
                    "jdbc:postgresql://dev7-db.example:5432/orders",
                    uuid="u1",
                    group="Stands/dev7",
                    user="billing",
                ),
                data_source("IFT2 shop", "jdbc:postgresql://ift2-db.example:6432/shop", uuid="u2", user="shop_ro"),
                data_source(
                    "legacy", "jdbc:oracle:thin:@ora.example:1521:XE", uuid="u3", driver="oracle.19", user="scott"
                ),
                data_source("nobody on dev8", "jdbc:postgresql://dev8-db.example:5432/orders", uuid="u4"),
            ],
        )
        found = {c.name: c for c in read_datagrip(project)}
        assert set(found) == {"orders", "IFT2 shop", "nobody on dev8"}  # Oracle is not PostgreSQL
        orders = found["orders"]
        assert (orders.source, orders.folder, orders.host, orders.port, orders.database, orders.user) == (
            "DataGrip", "Stands/dev7", "dev7-db.example", "5432", "orders", "billing"
        )  # fmt: skip
        assert (found["IFT2 shop"].port, found["IFT2 shop"].user, found["IFT2 shop"].folder) == ("6432", "shop_ro", "")
        assert found["nobody on dev8"].user == ""  # dataSources.local.xml names no user for it
        assert all(c.password is None for c in found.values())  # the IDE keeps them in the keychain or KeePass
        result = plan(found.values(), PATTERN)
        assert [target.name for target in result.targets] == ["dev7.orders.billing", "ift2.shop.shop_ro"]
        assert result.passwords == {}
        assert [(c.name, reason) for c, reason in result.skipped] == [
            ("nobody on dev8", "no user: pg-explorer-mcp reads a schema with the login of the same name")
        ]
        lines = preview(result, tmp_path / "stands.conf", store())
        assert lines[1] == (
            "  [dev7.orders.billing]  dev7-db.example:5432  no saved password: put it in with "
            "`python3 install.py password --stand dev7 --schema billing`"
        )

    def test_several_hosts_in_the_url_keep_their_ports(self, tmp_path: Path) -> None:
        """pgjdbc takes h1:6544,h2:6545, and a host without a port of its own connects to 5432."""
        datagrip_files(
            tmp_path,
            [
                data_source("IFT-Caldera", "jdbc:postgresql://h1:6544,h2:6544/caldera_ift1", uuid="u1", user="testers"),
                data_source(
                    "mixed", "jdbc:postgresql://h5:6544,h6:6545/orders?targetServerType=primary", uuid="u2", user="bi"
                ),
                data_source("no port on dev9", "jdbc:postgresql://h7,h8:6544/orders", uuid="u3", user="bi"),
                data_source("ipv6 on dev3", "jdbc:postgresql://[::1]:5433,[2001:db8::2]/orders", uuid="u4", user="bi"),
            ],
        )
        found = {c.name: c for c in read_datagrip(tmp_path)}
        assert (found["IFT-Caldera"].host, found["IFT-Caldera"].port) == ("h1,h2", "6544")
        assert (found["mixed"].host, found["mixed"].port, found["mixed"].database) == ("h5,h6", "6544,6545", "orders")
        assert (found["no port on dev9"].host, found["no port on dev9"].port) == ("h7,h8", "5432,6544")
        assert (found["ipv6 on dev3"].host, found["ipv6 on dev3"].port) == ("::1,2001:db8::2", "5433,5432")
        result = plan(found.values(), PATTERN)
        assert [target.address for target in result.targets] == [
            "h1:6544,h2:6544",
            "h5:6544,h6:6545",
            "h7:5432,h8:6544",
            "::1:5433,2001:db8::2:5432",
        ]
        assert result.skipped == []

    def test_the_url_may_hold_the_user_the_password_and_the_tls_settings(self, tmp_path: Path) -> None:
        """A data source made by URL keeps the URL in plain text; pgjdbc lets its parameters override the fields."""
        url = (
            "jdbc:postgresql://dev3-db.example:5432/sales%5Fdb?user=reporter&password=p%3Aw+x"
            "&sslmode=verify-full&sslrootcert=/etc/pg/ca.pem&currentSchema=sales"
        )
        datagrip_files(tmp_path, [data_source("by url", url, uuid="u1", user="field_user")])
        (found,) = read_datagrip(tmp_path)
        assert (found.database, found.user, found.password) == ("sales_db", "reporter", "p:w x")
        assert found.options == {"sslmode": "verify-full", "sslrootcert": "/etc/pg/ca.pem"}
        result = plan([found], PATTERN)
        assert result.targets[0].options == {
            "host": "dev3-db.example",
            "sslmode": "verify-full",
            "sslrootcert": "/etc/pg/ca.pem",
        }
        assert result.passwords == {("dev3-db.example", "5432", "sales_db", "reporter"): "p:w x"}
        assert "p:w x" not in "\n".join(preview(result, tmp_path / "stands.conf", store()))

    def test_a_url_without_a_host_or_a_database_is_left_out(self, tmp_path: Path) -> None:
        datagrip_files(
            tmp_path,
            [
                data_source("server on dev5", "jdbc:postgresql://dev5-db.example:5432/", uuid="u1", user="bi"),
                data_source("bare on dev6", "jdbc:postgresql:orders", uuid="u2", user="bi"),
            ],
        )
        result = plan(read_datagrip(tmp_path), PATTERN)
        assert [(c.name, reason) for c, reason in result.skipped] == [
            ("server on dev5", "no database"),
            ("bare on dev6", "no host"),
        ]

    def test_the_data_sources_an_export_wrote_are_not_brought_back(self, tmp_path: Path) -> None:
        item = exports.Connection("dev7", "orders", "billing", "dev7-db.example", 5432, "orders", "billing", None)
        idea = tmp_path / ".idea"
        idea.mkdir()
        for name, text in zip(("dataSources.xml", "dataSources.local.xml"), exports.datagrip([item]), strict=True):
            (idea / name).write_text(text, encoding="utf-8")
        assert read_datagrip(tmp_path) == []
        own = datagrip_files(
            tmp_path / "own",
            [data_source("dev7 / orders / billing", "jdbc:postgresql://db/orders", uuid="u1", user="billing")],
        )
        for name in ("dataSources.xml", "dataSources.local.xml"):  # the user's own of the same name, next to ours
            merged = exports.merge_xml(idea / name, (own / name).read_text(encoding="utf-8"))
            (idea / name).write_text(merged, encoding="utf-8")
        assert [(c.name, c.host) for c in read_datagrip(tmp_path)] == [("dev7 / orders / billing", "db")]

    def test_a_data_source_through_an_ssh_tunnel_is_left_out_naming_its_ssh_server(self, tmp_path: Path) -> None:
        """A newer IDE names an SSH configuration: one only the project sees, in its .idea/sshConfigs.xml, or one
        the IDE shares between projects; an older IDE wrote the server in place. A tunnel switched off counts
        for nothing."""
        idea = datagrip_files(
            tmp_path / "project" / ".idea",
            [
                data_source(
                    "orders on dev7", "jdbc:postgresql://localhost:5432/orders", uuid="u1", user="billing",
                    ssh=ssh_properties("c1"),
                ),
                data_source(
                    "shop on dev7", "jdbc:postgresql://10.0.0.5:5432/shop", uuid="u2", user="shop",
                    ssh=ssh_properties("c2", local_port="15432"),
                ),
                data_source(
                    "crm on dev7", "jdbc:postgresql://10.0.0.6/crm", uuid="u3", user="crm", ssh=ssh_properties("c3")
                ),
                data_source(
                    "billing on dev8", "jdbc:postgresql://localhost/billing", uuid="u4", user="billing",
                    ssh=OLD_SSH_PROPERTIES,
                ),
                data_source(
                    "reports on dev9", "jdbc:postgresql://dev9-db.example/reports", uuid="u5", user="bi",
                    ssh=ssh_properties("c1", enabled=False),
                ),
            ],
        )  # fmt: skip
        ssh_configs(idea, {"c1": "bastion.example:22"})
        found = {c.name: c for c in read_datagrip(idea.parent, {"c2": "jump.example:2222"})}
        assert {name: c.tunnel for name, c in found.items()} == {
            "orders on dev7": "bastion.example:22",
            "shop on dev7": "jump.example:2222",
            "crm on dev7": "",  # a configuration neither has: the tunnel is known, its server is not
            "billing on dev8": "old-bastion.example:2222",
            "reports on dev9": None,
        }
        result = plan(found.values(), PATTERN)
        assert [target.name for target in result.targets] == ["dev9.reports.bi"]
        assert [(c.name, reason) for c, reason in result.skipped] == [
            ("orders on dev7", "through an SSH tunnel via bastion.example:22: pg-explorer-mcp opens no tunnels"),
            ("shop on dev7", "through an SSH tunnel via jump.example:2222: pg-explorer-mcp opens no tunnels"),
            ("crm on dev7", "through an SSH tunnel: pg-explorer-mcp opens no tunnels"),
            ("billing on dev8", "through an SSH tunnel via old-bastion.example:2222: pg-explorer-mcp opens no tunnels"),
        ]
        (idea / "sshConfigs.xml").write_text("<project", encoding="utf-8")  # a broken file costs a name, not the import
        assert [c.tunnel for c in read_datagrip(idea)][:2] == ["", ""]

    def test_the_global_data_sources_of_an_ide(self, tmp_path: Path) -> None:
        options = datagrip_files(
            tmp_path / "IntelliJIdea2026.2" / "options",
            [
                data_source("ift1 orders", "jdbc:postgresql://ift1-db:5432/orders", uuid="u1", user="billing"),
                data_source(
                    "ift2 orders", "jdbc:postgresql://localhost/orders", uuid="u2", user="billing",
                    ssh=ssh_properties("c1"),
                ),
            ],
            application=True,
        )  # fmt: skip
        ssh_configs(options, {"c1": "bastion.example:22"}, application=True)  # the IDE's own, next to its data sources
        assert [(c.name, c.user, c.tunnel) for c in read_datagrip(options)] == [
            ("ift1 orders", "billing", None),
            ("ift2 orders", "billing", "bastion.example:22"),
        ]

    def test_the_ssh_configurations_the_ides_share_between_projects(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "platform", "linux")  # app_data: ~/.config, or XDG_CONFIG_HOME
        env = {"XDG_CONFIG_HOME": str(tmp_path / "config")}
        assert imports.jetbrains_ssh_configs(env, tmp_path) == {}
        jetbrains = tmp_path / "config" / "JetBrains"
        ssh_configs(
            jetbrains / "DataGrip2025.3" / "options",
            {"c1": "old.example:22", "c2": "jump.example:22"},
            application=True,
        )
        ssh_configs(jetbrains / "DataGrip2026.2" / "options", {"c1": "bastion.example:2222"}, application=True)
        ssh_configs(jetbrains / "PyCharm2026.2" / "options", {"c3": "pycharm.example"}, application=True)
        broken = jetbrains / "IntelliJIdea2026.2" / "options"
        broken.mkdir(parents=True)
        (broken / "sshConfigs.xml").write_text("<application", encoding="utf-8")
        ssh_configs(jetbrains / "Toolbox" / "options", {"c4": "toolbox.example:22"}, application=True)  # not an IDE
        assert imports.jetbrains_ssh_configs(env, tmp_path) == {
            "c1": "bastion.example:2222",  # the newest version's
            "c2": "jump.example:22",  # kept by an older version only, it still names the server
            "c3": "pycharm.example",  # no port written
        }

    def test_the_project_or_its_idea_folder_and_no_local_file(self, tmp_path: Path) -> None:
        idea = datagrip_files(
            tmp_path / ".idea", [data_source("orders", "jdbc:postgresql://db/orders", uuid="u1", user="billing")]
        )
        assert read_datagrip(tmp_path) == read_datagrip(idea)
        (idea / "dataSources.local.xml").unlink()  # the users are this machine's: a fresh clone has none yet
        assert [(c.name, c.user) for c in read_datagrip(tmp_path)] == [("orders", "")]

    def test_the_folders_are_the_project_named_datagrips_projects_and_the_newest_global_ones(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "platform", "linux")  # app_data: ~/.config, or XDG_CONFIG_HOME
        env = {"XDG_CONFIG_HOME": str(tmp_path / "config")}
        assert imports.datagrip_folders(env, tmp_path) == []
        orders = [data_source("orders", "jdbc:postgresql://db/orders", uuid="u1", user="billing")]
        jetbrains = tmp_path / "config" / "JetBrains"
        for version in ("DataGrip2025.3", "DataGrip2026.2", "IntelliJIdea2026.1", "PyCharm2026.2"):
            datagrip_files(jetbrains / version / "options", orders, application=True)
        (jetbrains / "DataGrip2026.3" / "options").mkdir(parents=True)  # a new version without global data sources
        (jetbrains / "PyCharm2026.2" / "options" / "dataSources.xml").unlink()
        datagrip_files(tmp_path / "DataGripProjects" / "work" / ".idea", orders)
        (tmp_path / "DataGripProjects" / "scratch").mkdir()  # no data sources of its own
        assert imports.datagrip_folders(env, tmp_path) == [
            tmp_path / "DataGripProjects" / "work" / ".idea",
            jetbrains / "DataGrip2026.2" / "options",
            jetbrains / "IntelliJIdea2026.1" / "options",
        ]
        code = tmp_path / "IdeaProjects" / "shop"
        datagrip_files(code / ".idea", orders)
        assert imports.datagrip_folders(env, tmp_path, code)[0] == code / ".idea"
        named = imports.datagrip_folders(env, tmp_path, tmp_path / "DataGripProjects" / "work")
        assert named[0] == tmp_path / "DataGripProjects" / "work" / ".idea"
        assert len(named) == 3  # a project of DataGrip named again is read once
        assert imports.datagrip_folders(env, tmp_path, tmp_path / "absent")[0] == tmp_path / "absent" / ".idea"

    @pytest.mark.skipif(sys.platform == "win32", reason="permission bits are a POSIX thing")
    def test_folders_that_cannot_be_walked_are_as_good_as_absent(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A corporate profile or a folder a sync tool holds can deny the listing: the import reads what it
        can, and no traceback ends the command."""
        monkeypatch.setattr(sys, "platform", "linux")  # app_data: ~/.config, or XDG_CONFIG_HOME
        env = {"XDG_CONFIG_HOME": str(tmp_path / "config")}
        jetbrains = tmp_path / "config" / "JetBrains"
        orders = [data_source("orders", "jdbc:postgresql://db/orders", uuid="u1", user="billing")]
        datagrip_files(jetbrains / "DataGrip2026.2" / "options", orders, application=True)
        datagrip_files(tmp_path / "DataGripProjects" / "work" / ".idea", orders)
        projects = tmp_path / "DataGripProjects"
        jetbrains.chmod(0o000)
        projects.chmod(0o000)
        try:
            assert imports.datagrip_folders(env, tmp_path) == []
            assert imports.jetbrains_ssh_configs(env, tmp_path) == {}
        finally:
            # Given back, or pytest's own garbage collector cannot remove the tree: the next run
            # starts by failing to, and collects nothing.
            jetbrains.chmod(0o755)
            projects.chmod(0o755)

    def test_a_folder_without_data_sources_or_a_broken_file_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ImportRefusedError, match=r"cannot read .*dataSources\.xml"):
            read_datagrip(tmp_path)
        idea = datagrip_files(tmp_path / ".idea", [])
        (idea / "dataSources.local.xml").write_text("<project", encoding="utf-8")
        with pytest.raises(ImportRefusedError, match=r"cannot read .*dataSources\.local\.xml"):
            read_datagrip(tmp_path)

    def test_every_folder_found_is_read_and_a_broken_one_is_named_and_left_out(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One call reads the JetBrains side of the import: the lines come back for install.py to print, in order."""
        monkeypatch.setattr(sys, "platform", "linux")
        env = {"XDG_CONFIG_HOME": str(tmp_path / "config")}
        assert imports.read_jetbrains(env, tmp_path) == (None, [i18n.t("import.no_datagrip")])
        orders = [data_source("orders", "jdbc:postgresql://db/orders", uuid="u1", user="billing")]
        shop = datagrip_files(tmp_path / "DataGripProjects" / "shop" / ".idea", orders)
        broken = tmp_path / "DataGripProjects" / "old" / ".idea"
        broken.mkdir(parents=True)
        (broken / "dataSources.xml").write_text("<project", encoding="utf-8")
        connections, lines = imports.read_jetbrains(env, tmp_path)
        assert [connection.name for connection in connections or []] == ["orders"]
        assert lines[0] == f"reading {broken}"  # the projects in the order of their folders
        assert lines[1].startswith(f"cannot read {broken / 'dataSources.xml'}")
        assert lines[2:] == [f"reading {shop}"]
