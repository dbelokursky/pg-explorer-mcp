"""What builds the files of the desktop tools for the tests: a DBeaver workspace, the data sources and the SSH
configurations of a JetBrains IDE, a connection as a source hands it over, the pattern that finds the stand in a
name, and a password store for one call. The tests of the import (test_imports*.py) and of the export
(test_exports*.py) ask for them, and tests/install_helpers.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from pg_explorer_mcp import imports
from pg_explorer_mcp.aes import encrypt_cbc
from pg_explorer_mcp.imports import (
    Connection,
    compile_pattern,
)
from pg_explorer_mcp.passwords import Passwords
from tests.helpers import Memory

PATTERN = compile_pattern(imports.DEFAULT_STAND_PATTERN)


def connection(**overrides: object) -> Connection:
    fields: dict[str, object] = {
        "source": "test",
        "name": "orders on dev7",
        "folder": "",
        "host": "db.example",
        "port": "5432",
        "database": "orders",
        "user": "billing",
        "password": "s3cret",
    }
    fields.update(overrides)
    return Connection(**fields)  # type: ignore[arg-type]


def dbeaver_workspace(
    folder: Path, connections: dict[str, dict[str, object]], credentials: dict[str, dict[str, str]]
) -> Path:
    """A DBeaver folder: data-sources.json and credentials-config.json encrypted the way DBeaver does."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "data-sources.json").write_text(json.dumps({"folders": {}, "connections": connections}), encoding="utf-8")
    iv = os.urandom(16)
    body = json.dumps({identifier: {"#connection": saved} for identifier, saved in credentials.items()}).encode()
    (folder / "credentials-config.json").write_bytes(iv + encrypt_cbc(imports.DBEAVER_KEY, iv, body))
    return folder


def postgres(
    name: str,
    host: str,
    database: str,
    *,
    folder: str = "",
    user: str | None = None,
    port: str = "5432",
    handlers: dict[str, object] | None = None,
) -> dict[str, object]:
    configuration: dict[str, object] = {
        "host": host,
        "port": port,
        "database": database,
        "url": f"jdbc:postgresql://{host}:{port}/{database}",
    }
    if user:
        configuration["user"] = user
    if handlers:
        configuration["handlers"] = handlers
    entry: dict[str, object] = {
        "provider": "postgresql",
        "driver": "postgres-jdbc",
        "name": name,
        "configuration": configuration,
    }
    if folder:
        entry["folder"] = folder
    return entry


def ssh_tunnel(host: str = "bastion.example", port: object = 22, **changes: object) -> dict[str, object]:
    """DBeaver's SSH tunnel among the network handlers of a connection, as DBeaver writes it with the sshj client."""
    handler: dict[str, object] = {
        "type": "TUNNEL",
        "enabled": True,
        "save-password": True,
        "properties": {
            "host": host,
            "port": port,
            "authType": "PUBLIC_KEY",
            "keyPath": "~/.ssh/id_ed25519",
            "implementation": "sshj",
            "bypassHostVerification": False,
            "localHost": "",
            "remoteHost": "",
        },
    }
    handler.update(changes)
    return handler


def tls_handler(properties: dict[str, object], *, enabled: bool = True) -> dict[str, object]:
    """DBeaver's SSL handler among the network handlers of a connection, as its SSL tab writes it."""
    return {"type": "CONFIG", "enabled": enabled, "save-password": False, "properties": properties}


def ssh_properties(config: str, *, enabled: bool = True, local_port: str = "") -> str:
    """ssh-properties of a data source in dataSources.local.xml the way the IDEs write it now, PyCharm 2021.2 and
    DataGrip 2025.3 alike: the SSH configuration by its id, and the local port of the tunnel when one is fixed."""
    port = f"        <local-port>{local_port}</local-port>\n" if local_port else ""
    return (
        "      <ssh-properties>\n"
        f"        <enabled>{str(enabled).lower()}</enabled>\n"
        f"        <ssh-config-id>{config}</ssh-config-id>\n"
        f"{port}"
        "      </ssh-properties>\n"
    )


OLD_SSH_PROPERTIES = (  # an IDE before SSH configurations wrote the server in place
    "      <ssh-properties>\n"
    "        <enabled>true</enabled>\n"
    "        <proxy-host>old-bastion.example</proxy-host>\n"
    "        <proxy-port>2222</proxy-port>\n"
    "        <local-port>5432</local-port>\n"
    "        <secret-storage>session</secret-storage>\n"
    "        <user>deploy</user>\n"
    "        <use-password>true</use-password>\n"
    "        <auth-type>PASSWORD</auth-type>\n"
    "      </ssh-properties>\n"
)


def ssh_configs(folder: Path, configs: dict[str, str], *, application: bool = False) -> Path:
    """sshConfigs.xml with an SSH configuration per id and its server, host:port or a host without a port.

    A project keeps there the configurations only it sees, an IDE in its options folder those it shares
    between projects (application), under another root.
    """
    entries = ""
    for identifier, server in configs.items():
        host, _, port = server.partition(":")
        port_attribute = f' port="{port}"' if port else ""
        entries += (
            f'      <sshConfig authType="OPEN_SSH" host="{host}" id="{identifier}"{port_attribute} '
            'nameFormat="DESCRIPTIVE" username="deploy" useOpenSSHConfig="true" />\n'
        )
    head, root = ("<application>", "application") if application else ('<project version="4">', "project")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "sshConfigs.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n{head}\n  <component name="SshConfigs">\n    <configs>\n'
        f"{entries}    </configs>\n  </component>\n</{root}>\n",
        encoding="utf-8",
    )
    return folder / "sshConfigs.xml"


def data_source(
    name: str,
    url: str,
    *,
    uuid: str,
    group: str = "",
    driver: str = "postgresql",
    user: str | None = None,
    ssh: str = "",
) -> tuple[str, str]:
    """One data source the way a JetBrains IDE writes it: its part of dataSources.xml and of dataSources.local.xml.

    The local part keeps the password in the IDE's store, as every data source does (secret-storage), and
    has a user-name only when the data source has a user, and the ssh-properties given, as the IDE puts them last.
    """
    group_attribute = f" group={quoteattr(group)}" if group else ""
    shared = (
        f'    <data-source source="LOCAL" name={quoteattr(name)}{group_attribute} uuid={quoteattr(uuid)}>\n'
        f"      <driver-ref>{driver}</driver-ref>\n"
        "      <synchronize>true</synchronize>\n"
        f"      <jdbc-url>{escape(url)}</jdbc-url>\n"
        "      <working-dir>$ProjectFileDir$</working-dir>\n"
        "    </data-source>\n"
    )
    user_name = f"      <user-name>{escape(user)}</user-name>\n" if user is not None else ""
    local = (
        f"    <data-source name={quoteattr(name)} uuid={quoteattr(uuid)}>\n"
        '      <database-info product="PostgreSQL" version="16.4" dbms="POSTGRES" />\n'
        "      <secret-storage>master_key</secret-storage>\n"
        f"{user_name}"
        f"{ssh}"
        "    </data-source>\n"
    )
    return shared, local


def datagrip_files(folder: Path, sources: list[tuple[str, str]], *, application: bool = False) -> Path:
    """dataSources.xml and dataSources.local.xml in a folder: a project's .idea, or an IDE's options folder.

    An IDE keeps its global data sources (application) under another root and component than a project does.
    """
    root, component = ("application", "dataSourceStorage") if application else ("project", "DataSourceManagerImpl")
    head = '<?xml version="1.0" encoding="UTF-8"?>\n' + ("<application>" if application else '<project version="4">')
    folder.mkdir(parents=True, exist_ok=True)
    for name, opening, part in (
        ("dataSources.xml", f'<component name="{component}" format="xml" multifile-model="true">', 0),
        ("dataSources.local.xml", '<component name="dataSourceStorageLocal">', 1),
    ):
        body = "".join(source[part] for source in sources)
        (folder / name).write_text(f"{head}\n  {opening}\n{body}  </component>\n</{root}>\n", encoding="utf-8")
    return folder


def store() -> Passwords:
    """A password store for one call: in memory, and saying so where it is named."""
    return Passwords(Memory())
