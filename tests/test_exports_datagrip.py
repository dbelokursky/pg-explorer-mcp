"""Export to DataGrip: the project files, with the data sources of the project and the comments kept."""

from __future__ import annotations

from pathlib import Path

import pytest

from pg_explorer_mcp import exports
from pg_explorer_mcp.exports import Connection, ExportRefusedError
from tests.exports_helpers import BILLING, SHIPPING, parse, registry


class TestDataGrip:
    def test_the_project_files_carry_the_group_pgpass_and_the_schema(self) -> None:
        shared, local = exports.datagrip([SHIPPING])
        source = parse(shared).find("component/data-source")
        assert source is not None
        assert (source.get("name"), source.get("group"), source.get("uuid")) == (
            "dev7 / orders / shipping",
            "dev7",
            SHIPPING.uid(),
        )
        assert source.findtext("driver-ref") == "postgresql"
        assert source.findtext("jdbc-url") == exports.jdbc_url(SHIPPING, current_schema=True)
        login = parse(local).find("component/data-source")
        assert login is not None
        assert login.get("uuid") == SHIPPING.uid()
        assert (login.findtext("auth-provider"), login.findtext("user-name")) == ("pgpass", "shipping_ro")
        scope = login.find("schema-mapping/introspection-scope/node")
        assert scope is not None
        assert scope.get("qname") == "@"
        assert [node.get("qname") for node in scope] == ["shipping"]

    def test_names_are_escaped_for_xml(self) -> None:
        odd = Connection("dev7", "orders", "billing", "h", 5432, "a&b", "u<1>", None)
        shared, local = exports.datagrip([odd])
        url = parse(shared).findtext("component/data-source/jdbc-url")
        assert url == "jdbc:postgresql://h:5432/a%26b?currentSchema=billing,public"  # the import reads a&b back
        assert parse(local).findtext("component/data-source/user-name") == "u<1>"

    def test_a_project_keeps_its_other_data_sources_and_comments(self, tmp_path: Path) -> None:
        idea = tmp_path / ".idea"
        idea.mkdir()
        (idea / "dataSources.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<project version="4">\n'
            '  <component name="DataSourceManagerImpl" format="xml" multifile-model="true">\n'
            "    <!-- the team database -->\n"
            '    <data-source source="LOCAL" name="team" uuid="1111">\n'
            "      <driver-ref>postgresql</driver-ref>\n"
            "    </data-source>\n"
            f'    <data-source source="LOCAL" name="old" uuid="{BILLING.uid()}">\n'
            "      <jdbc-url>old</jdbc-url>\n"
            "    </data-source>\n"
            "  </component>\n</project>\n",
            encoding="utf-8",
        )
        export = exports.prepare("datagrip", [BILLING], {}, tmp_path, project=tmp_path)
        (shared_path, shared), (local_path, local) = export.files
        assert (shared_path, local_path) == (idea / "dataSources.xml", idea / "dataSources.local.xml")
        assert "<!-- the team database -->" in shared
        sources = parse(shared).findall("component/data-source")
        assert [source.get("name") for source in sources] == ["team", "dev7 / orders / billing"]
        assert "old" not in shared
        assert local == exports.datagrip([BILLING])[1]  # no local file yet: ours as it is
        assert export.next_step.startswith(f"Open the folder {tmp_path} as a project")

    def test_a_file_without_our_component_gets_it(self, tmp_path: Path) -> None:
        path = tmp_path / "dataSources.local.xml"
        path.write_text('<project version="4"><component name="Other" /></project>', encoding="utf-8")
        merged = parse(exports.merge_xml(path, exports.datagrip([BILLING])[1]))
        assert [component.get("name") for component in merged] == ["Other", "dataSourceStorageLocal"]

    def test_a_broken_project_file_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "dataSources.xml"
        path.write_text("<project", encoding="utf-8")
        with pytest.raises(ExportRefusedError, match="cannot read"):
            exports.merge_xml(path, exports.datagrip([BILLING])[0])

    def test_the_default_project_is_next_to_the_registry(self, tmp_path: Path) -> None:
        env = registry(tmp_path, "")
        export = exports.prepare("datagrip", [BILLING], env, tmp_path)
        assert export.files[0][0] == tmp_path / "datagrip" / ".idea" / "dataSources.xml"
