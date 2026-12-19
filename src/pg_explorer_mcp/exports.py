"""Export of the stand connections to database tools: DBeaver, JetBrains, pgAdmin, libpq, VS Code extensions.

The reverse of imports.py: the stands registry (ADR 0006) becomes connections in the tools people
use next to the agent. No password is copied anywhere: the connections log in with the libpq
password file, which DBeaver, DataGrip, pgAdmin, psql and SQLTools all read; only the PostgreSQL
extension of VS Code cannot, and asks once. Each tool gets a file of its own where it allows one,
and an export replaces only the connections it brings: what the user made in a tool stays, and so
do the connections an earlier export brought for other stands.
"""

from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr

from .clients import app_data
from .db import join_hosts, quote_ident
from .i18n import plural, t
from .imports import ImportRefusedError, dbeaver_workspace, read_dbeaver
from .passwords import pgpass_path
from .stands import (
    EXPORT_MARKS,
    EXPORTED,
    Target,
    export_uuid,
    load_registry,
    registry_files,
    section_label,
    section_name,
    summarize,
)
from .user_files import Staged, discard, stage, staged_write

# This file and the ids of the connections keep the name pg-mcp: DBeaver and VS Code tie a user's own
# settings of a connection to them, and a new name would make the next export start over (ADR 0007).
DBEAVER_FILE = "data-sources-pg-mcp.json"  # DBeaver loads every data-sources*.json of a project


class ExportRefusedError(Exception):
    """The export cannot be done; the message says why. Nothing was written."""


@dataclass(frozen=True)
class Connection:
    """One stand connection with everything a tool needs spelled out: no defaults left to the reader."""

    stand: str
    database: str  # the registry's name for it, which the label shows
    schema: str
    host: str
    port: int
    dbname: str
    user: str
    sslmode: str | None
    sslrootcert: str | None = None  # the CA certificate file, for a stand whose server certificate is checked
    source: str = field(default="", compare=False)  # the registry file the connection comes from
    more_hosts: tuple[tuple[str, int], ...] = ()  # the further hosts of a stand with several, each with its port

    @property
    def hosts(self) -> tuple[tuple[str, int], ...]:
        """Every host with its port, in the order the server tries them."""
        return ((self.host, self.port), *self.more_hosts)

    @property
    def label(self) -> str:
        """Stand / database / schema, as exports name the section."""
        return section_label(self.stand, self.database, self.schema)

    @property
    def key(self) -> str:
        """The registry's name of the section: stand.database.schema."""
        return section_name(self.stand, self.database, self.schema)

    def uid(self) -> str:
        """The stable id of this connection in every exported tool."""
        return export_uuid(self.key)


def connections(env: Mapping[str, str], patterns: Sequence[str] = ("*",)) -> tuple[list[Connection], list[str]]:
    """The registry's connections of the stands the patterns name, in the registry's order, and its warnings."""
    wanted = [pattern.strip().lower() for pattern in patterns if pattern.strip()] or ["*"]
    registry = load_registry(env, patterns=wanted)
    if registry is not None and registry.targets:
        return [connection(target) for target in registry.targets], registry.warnings
    everything = load_registry(env, patterns=["*"])
    if everything is not None and everything.targets:
        stands = summarize(everything.stands())
        raise ExportRefusedError(t("export.no_match", patterns=", ".join(wanted), stands=stands))
    raise ExportRefusedError(t("export.no_stands"))


def connection(target: Target) -> Connection:
    """One registry section as a connection for the exported tools."""
    options = target.options
    (host, port), *more = target.endpoints()
    return Connection(
        stand=target.stand,
        database=target.database,
        schema=target.schema,
        host=host,
        port=port,
        dbname=options.get("dbname", target.database),
        user=options.get("user", target.schema),
        sslmode=options.get("sslmode") or None,
        sslrootcert=options.get("sslrootcert") or None,
        source=target.source,
        more_hosts=tuple(more),
    )


def host_list(item: Connection) -> str:
    """The hosts separated by commas, as libpq takes them in host= and PGHOST."""
    return join_hosts(item.hosts)[0]


def port_list(item: Connection) -> str:
    """One port when every host has the same, else one per host, as libpq takes them in port= and PGPORT."""
    return join_hosts(item.hosts)[1]


def one_port(item: Connection) -> tuple[str, int]:
    """The hosts for a tool whose port field takes one number: all of them when they share the port, else the first."""
    if len({port for _, port in item.hosts}) == 1:
        return host_list(item), item.port
    return item.host, item.port


def dbeaver_fields(item: Connection) -> tuple[str, int, str]:
    """The host field, the port field and the configuration type of a DBeaver connection.

    MANUAL is the type whose URL DBeaver builds from the fields. That is right in every generation of
    DBeaver for one host, and for several only when they all sit on 5432: they go bare with that port,
    "h1,h2" and 5432, and the URL is jdbc:postgresql://h1:5432,h2:5432/db. Since DBeaver 26.2.5 a host with
    a colon of its own is wrapped in brackets as an IPv6 address ("[h1:6544]") and does not resolve, while
    every bare host is given the port field; before 26.2.5 only the last host got that port and the others
    took pgjdbc's 5432. Several hosts on another port, one shared or a port each, therefore go as type URL
    ("Connect by: URL" in DBeaver's dialog): DBeaver takes that URL as it is in every generation, and it
    names every host with its port. The fields are filled in as DBeaver fills them itself in that mode,
    although it reads the URL alone there. The import reads every host of either type.
    """
    if len(item.hosts) == 1 or all(port == 5432 for _, port in item.hosts):
        return host_list(item), item.port, "MANUAL"
    return host_list(item), item.port, "URL"


def address_key(pairs: Sequence[tuple[str, object]]) -> str:
    """host:port of every host, the names in lower case, for telling the same connection in two places."""
    return ",".join(f"{str(host).lower()}:{port}" for host, port in pairs)


def tls_settings(item: Connection) -> dict[str, str]:
    """Sslmode and sslrootcert where the registry sets them: libpq and pgjdbc both take these names."""
    settings = {"sslmode": item.sslmode, "sslrootcert": item.sslrootcert}
    return {key: value for key, value in settings.items() if value}


def jdbc_url(item: Connection, *, current_schema: bool = False, tls: bool = True) -> str:
    """The pgjdbc URL; with current_schema, the schema comes first on the search path, as on the server.

    pgjdbc decodes the database name and every value of the parameters as x-www-form-urlencoded (a + is a
    space), so each is encoded in that form: a database named a+b reads back as a+b when the URL is imported.
    pgjdbc passes currentSchema to the server as search_path verbatim, so the schema is quoted inside the
    value when PostgreSQL would fold it to lower case. Without tls the URL leaves the TLS settings to the
    driver properties.
    """
    parameters = []
    if current_schema:
        parameters.append(f"currentSchema={quote(_schema_as_sql(item.schema), safe='')},public")
    if tls:  # pgjdbc decodes the values: a path may hold spaces or backslashes
        parameters.extend(f"{key}={quote(value, safe='/:')}" for key, value in tls_settings(item).items())
    query = "?" + "&".join(parameters) if parameters else ""
    authority = ",".join(f"{host}:{port}" for host, port in item.hosts)  # pgjdbc tries them in turn too
    return f"jdbc:postgresql://{authority}/{quote(item.dbname, safe='')}{query}"


# --- libpq: psql, pgcli and every other tool on libpq read ~/.pg_service.conf ------------------------

# A schema PostgreSQL reads as it is, without quotes: lower-case letters, digits and _, from a letter or an underscore.
_PLAIN_SCHEMA = re.compile(r"[a-z_][a-z0-9_]*")
# What the server reads specially inside an options value: whitespace separates options, a backslash escapes.
_ESCAPED = re.compile(r"[\s\\]")


def _schema_as_sql(schema: str) -> str:
    """The schema as the server writes it into search_path: bare when PostgreSQL keeps its case, else in double quotes.

    Unquoted, PostgreSQL folds Billing to billing and splits at what is not a letter, a digit or _.
    """
    return schema if _PLAIN_SCHEMA.fullmatch(schema) else quote_ident(schema)


def search_path_option(schema: str) -> str:
    """`search_path=<schema>,public` for an options setting (libpq, Npgsql): the schema first, as on the server.

    The schema is quoted when it needs it, as the server's own SET search_path quotes it. Inside an options
    value the server separates options at whitespace and reads a backslash as an escape, so both are escaped.
    """
    return "search_path=" + _ESCAPED.sub(r"\\\g<0>", _schema_as_sql(schema)) + ",public"


def pg_service(items: Sequence[Connection], existing: str) -> str:
    """The service file with these sections, each under the EXPORTED line; everything else stays as it was.

    A section an earlier export wrote for one of these stands is replaced; a section the user wrote is
    never touched, and prepare() leaves its stand out. A comment after the last setting of a replaced
    section belongs to what follows it, so it stays.
    """
    wanted = {item.key for item in items}
    lines = existing.splitlines()
    headers = [number for number, line in enumerate(lines) if _section(line) is not None]
    drop: set[int] = set()
    for position, start in enumerate(headers):
        if _section(lines[start]) in wanted and _exported(lines, start):
            end = headers[position + 1] if position + 1 < len(headers) else len(lines)
            last = max((number for number in range(start + 1, end) if _setting(lines[number])), default=start)
            first = start - 1  # the EXPORTED line, and the empty lines above it
            while first > 0 and not lines[first - 1].strip():
                first -= 1
            drop.update(range(first, last + 1))
    out = [line for number, line in enumerate(lines) if number not in drop]
    while out and not out[-1].strip():
        out.pop()
    for item in items:
        out.extend(["", EXPORTED, f"[{item.key}]", f"host={host_list(item)}", f"port={port_list(item)}"])
        out.extend([f"dbname={item.dbname}", f"user={item.user}"])
        out.extend(f"{key}={value}" for key, value in tls_settings(item).items())
        out.append(f"options=-c {search_path_option(item.schema)}")  # as the server does: the schema first
    return "\n".join(out).lstrip("\n") + "\n"


def service_sections(text: str) -> dict[str, bool]:
    """The sections of a service file, each with whether an export wrote it; a name the user wrote is theirs."""
    lines = text.splitlines()
    found: dict[str, bool] = {}
    for number, line in enumerate(lines):
        name = _section(line)
        if name is not None:
            found[name] = found.get(name, True) and _exported(lines, number)
    return found


def _section(line: str) -> str | None:
    """The section a line opens, its stand in lower case as the registry has it; None for any other line."""
    stripped = line.strip()
    if not (stripped.startswith("[") and stripped.endswith("]")):
        return None
    parts = stripped[1:-1].strip().split(".")
    if len(parts) == 3:  # stand.database.schema
        parts[0] = parts[0].lower()
    return ".".join(parts)


def _exported(lines: Sequence[str], header: int) -> bool:
    return header > 0 and lines[header - 1].strip().startswith(EXPORT_MARKS)


def _setting(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


# --- DBeaver ------------------------------------------------------------------------------------------


def dbeaver(items: Sequence[Connection], previous: Mapping[str, Any] | None = None) -> str:
    """pg-explorer-mcp's own data-sources file: a folder per stand, PgPass authentication, the schema as default.

    previous is the file as an earlier export left it: its connections stay unless these replace them.
    """
    old = previous or {}
    folders: dict[str, Any] = dict(old["folders"]) if isinstance(old.get("folders"), dict) else {}
    data_sources: dict[str, Any] = dict(old["connections"]) if isinstance(old.get("connections"), dict) else {}
    for item in items:
        folders.setdefault(item.stand, {})
        # DBeaver builds the URL of a MANUAL connection from the fields and takes the URL of one of type
        # URL as it is (PostgreDataSourceProvider.getConnectionURL); dbeaver_fields says which stand goes
        # which way, so that no host is lost in any generation of DBeaver.
        host, port, kind = dbeaver_fields(item)
        configuration: dict[str, Any] = {
            "host": host,
            "port": str(port),
            "database": item.dbname,
            "url": jdbc_url(item, tls=False),  # the URL of a URL connection; of a MANUAL one DBeaver builds its own
            "configurationType": kind,
            "type": "dev",
            "auth-model": "postgres_pgpass",
            "user": item.user,
            "bootstrap": {"defaultSchema": item.schema},
            "provider-properties": {"@dbeaver-show-non-default-db@": "false"},
        }
        if tls_settings(item):
            configuration["properties"] = tls_settings(item)  # driver properties: pgjdbc gets them as they are
        data_sources[f"postgres-jdbc-pg-mcp-{item.uid()}"] = {
            "provider": "postgresql",
            "driver": "postgres-jdbc",
            "name": item.label,
            "folder": item.stand,
            "save-password": False,
            "configuration": configuration,
        }
    data = {**old, "folders": folders, "connections": data_sources}
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def in_dbeaver(folder: Path) -> set[tuple[str, str, str]]:
    """Hosts with ports, database and user of the connections DBeaver has of its own; "" where the user is unknown.

    The user is unknown when DBeaver keeps the logins in its secure storage.
    """
    try:
        existing = read_dbeaver(folder)
    except ImportRefusedError:
        return set()
    return {(address_key(item.endpoints), item.database, item.user) for item in existing}


def not_in_dbeaver(items: Sequence[Connection], present: set[tuple[str, str, str]]) -> list[Connection]:
    """The connections DBeaver does not have of its own.

    A connection of DBeaver whose user is unknown stands for a login of the registry only where the
    registry has a single login to that database: with several, there is no telling which it is.
    """
    logins = Counter((address_key(item.hosts), item.dbname) for item in items)

    def known(item: Connection) -> bool:
        address = (address_key(item.hosts), item.dbname)
        return (*address, item.user) in present or ((*address, "") in present and logins[address] == 1)

    return [item for item in items if not known(item)]


# --- DataGrip and the IDEs of JetBrains with database tools -----------------------------------------


def datagrip(items: Sequence[Connection]) -> tuple[str, str]:
    """A project's .idea/dataSources.xml and .idea/dataSources.local.xml for these connections.

    The shared file holds the driver and URL; the local one the user name, pgpass authentication
    and the schema to introspect.
    """
    shared = ['<?xml version="1.0" encoding="UTF-8"?>', '<project version="4">']
    shared.append('  <component name="DataSourceManagerImpl" format="xml" multifile-model="true">')
    local = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<project version="4">',
        '  <component name="dataSourceStorageLocal">',
    ]
    for item in items:
        head = (
            f'<data-source source="LOCAL" name={quoteattr(item.label)} group={quoteattr(item.stand)}'
            f" uuid={quoteattr(item.uid())}>"
        )
        shared += [
            f"    {head}",
            "      <driver-ref>postgresql</driver-ref>",
            "      <synchronize>true</synchronize>",
            "      <jdbc-driver>org.postgresql.Driver</jdbc-driver>",
            f"      <jdbc-url>{escape(jdbc_url(item, current_schema=True))}</jdbc-url>",
            "      <working-dir>$ProjectFileDir$</working-dir>",
            "    </data-source>",
        ]
        local += [
            f"    <data-source name={quoteattr(item.label)} uuid={quoteattr(item.uid())}>",
            "      <auth-provider>pgpass</auth-provider>",
            f"      <user-name>{escape(item.user)}</user-name>",
            "      <schema-mapping>",
            "        <introspection-scope>",
            '          <node kind="database" qname="@">',
            f'            <node kind="schema" qname={quoteattr(item.schema)} />',
            "          </node>",
            "        </introspection-scope>",
            "      </schema-mapping>",
            "    </data-source>",
        ]
    closing = ["  </component>", "</project>", ""]
    return "\n".join(shared + closing), "\n".join(local + closing)


def merge_xml(path: Path, ours: str) -> str:
    """A JetBrains data sources file with ours put in by uuid; the project's other data sources stay."""
    if not path.exists():
        return ours
    try:
        # The user's own project file. Expat in the standard library expands no external entities
        # and, since 2.4.1, refuses entity bombs; defusedxml would be a dependency.
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))  # noqa: S314
        root = ET.fromstring(path.read_text(encoding="utf-8"), parser=parser)  # noqa: S314
    except (ET.ParseError, OSError, UnicodeDecodeError) as exc:
        raise ExportRefusedError(t("export.unreadable", path=path, error=exc)) from exc
    fresh = ET.fromstring(ours).find("component")  # noqa: S314  (our own text)
    if fresh is None:  # pragma: no cover - datagrip() always writes one
        return ours
    component = root.find(f"component[@name='{fresh.get('name')}']")
    if component is None:
        root.append(fresh)
    else:
        replaced = {source.get("uuid") for source in fresh.findall("data-source")}
        for source in component.findall("data-source"):
            if source.get("uuid") in replaced:
                component.remove(source)
        component.extend(fresh.findall("data-source"))
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


# --- pgAdmin 4 ----------------------------------------------------------------------------------------


def pgadmin(items: Sequence[Connection], passfile: str) -> str:
    """servers.json for Tools | Import/Export Servers: a group per stand, the database only, the password file.

    pgAdmin has no default schema; PostConnectionSQL puts the schema first on the search path instead.
    """
    servers = {}
    for number, item in enumerate(items, start=1):
        parameters: dict[str, Any] = {"sslmode": item.sslmode or "prefer", "connect_timeout": 10, "passfile": passfile}
        if item.sslrootcert:
            parameters["sslrootcert"] = item.sslrootcert
        host, port = one_port(item)  # libpq under pgAdmin takes a host list, the Port field one number
        servers[str(number)] = {
            "Name": item.label,
            "Group": item.stand,
            "Host": host,
            "Port": port,
            "MaintenanceDB": item.dbname,
            "Username": item.user,
            "DBRestriction": item.dbname,
            "DBRestrictionType": "databases",
            "PostConnectionSQL": f"SET search_path TO {quote_ident(item.schema)}, public",
            "ConnectionParameters": parameters,
        }
    return json.dumps({"Servers": servers}, indent=2, ensure_ascii=False) + "\n"


# --- VS Code extensions: PostgreSQL by Microsoft and SQLTools ------------------------------------------

OURS = "pg-mcp-"  # the prefix of the ids an export gives to the PostgreSQL extension's groups and connections


def vscode_pgsql(items: Sequence[Connection], settings: dict[str, Any]) -> dict[str, Any]:
    """The settings with the PostgreSQL extension's groups and connections of these stands, by id.

    The extension cannot read the password file yet: it asks for a password once and keeps it in the keychain.
    """
    stands = list(dict.fromkeys(item.stand for item in items))
    group_ids = {f"{OURS}{stand}" for stand in stands}
    ids = {f"{OURS}{item.uid()}" for item in items}
    groups = [group for group in _items(settings, "pgsql.serverGroups") if group.get("id") not in group_ids]
    saved = [entry for entry in _items(settings, "pgsql.connections") if entry.get("id") not in ids]
    groups.extend({"id": f"{OURS}{stand}", "name": stand} for stand in stands)
    for item in items:
        host, port = one_port(item)  # the extension takes a host list with one port, as Npgsql does
        entry: dict[str, Any] = {
            "id": f"{OURS}{item.uid()}",
            "profileName": item.label,
            "groupId": f"{OURS}{item.stand}",
            "server": host,
            "port": str(port),
            "database": item.dbname,
            "user": item.user,
            "authenticationType": "SqlLogin",
            "options": f"-c {search_path_option(item.schema)}",
            **tls_settings(item),
        }
        saved.append(entry)
    return {**settings, "pgsql.serverGroups": groups, "pgsql.connections": saved}


def sqltools(items: Sequence[Connection], settings: dict[str, Any]) -> dict[str, Any]:
    """The settings with SQLTools connections of these stands; same-named connections are replaced.

    The empty password leaves node-postgres to find the password in the password file. node-postgres
    connects to one host, so a stand with several gets the first.
    """
    labels = {item.label for item in items}
    saved = [entry for entry in _items(settings, "sqltools.connections") if entry.get("name") not in labels]
    for item in items:
        entry: dict[str, Any] = {
            "name": item.label,
            "group": item.stand,
            "driver": "PostgreSQL",
            "server": item.host,
            "port": item.port,
            "database": item.dbname,
            "username": item.user,
            "password": "",
            "connectionTimeout": 15,
            "previewLimit": 50,
        }
        if item.sslmode in ("require", "prefer", "allow"):
            entry["pgOptions"] = {"ssl": {"rejectUnauthorized": False}}  # TLS without checking the certificate
        elif item.sslmode in ("verify-ca", "verify-full"):
            # SQLTools reads the CA file itself and gives node-postgres its text
            ssl = {"rejectUnauthorized": True, "ca": item.sslrootcert} if item.sslrootcert else True
            entry["pgOptions"] = {"ssl": ssl}
        saved.append(entry)
    return {**settings, "sqltools.connections": saved}


def _items(settings: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    value = settings.get(key, [])
    if not isinstance(value, list):
        raise ExportRefusedError(t("export.not_a_list", setting=key))
    return [entry for entry in value if isinstance(entry, dict)]


def read_settings(path: Path) -> dict[str, Any] | None:
    """A JSON settings file as an object; {} when there is none, None when it is not plain JSON."""
    if not path.exists():
        return {}
    try:
        # utf-8-sig, not utf-8: a file an editor of Windows saved with a BOM is plain JSON all the same.
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ExportRefusedError(t("export.unreadable", path=path, error=exc)) from exc
    if not text.strip():
        return {}
    try:
        settings = json.loads(text)
    except ValueError:
        return None
    return settings if isinstance(settings, dict) else None


# --- the tools, where each one's files go, and what to do next ----------------------------------------

TOOLS = {
    "dbeaver": "DBeaver",
    "datagrip": "DataGrip / JetBrains",
    "pgadmin": "pgAdmin 4",
    "pg-service": "psql, pgcli (pg_service.conf)",
    "vscode-pgsql": "VS Code: PostgreSQL",
    "sqltools": "VS Code: SQLTools",
}
NEXT = {
    "dbeaver": "export.next_dbeaver",
    "datagrip": "export.next_datagrip",
    "pgadmin": "export.next_pgadmin",
    "pg-service": "export.next_pg_service",
    "vscode-pgsql": "export.next_vscode_pgsql",
    "sqltools": "export.next_sqltools",
}
EDITORS = {"vscode": ("Code",), "cursor": ("Cursor",), "windsurf": ("Windsurf", "Devin")}  # their settings folders
EXTENSIONS = {"vscode-pgsql": "ms-ossdata.vscode-pgsql-", "sqltools": "mtxr.sqltools-"}
EXTENSION_FOLDERS = {"vscode": ".vscode", "cursor": ".cursor", "windsurf": ".windsurf"}
# The IDEs of JetBrains with the database tools; their settings folders start with these names.
JETBRAINS_DATABASE_IDES = ("DataGrip", "IntelliJIdea", "PyCharm", "GoLand", "PhpStorm", "RubyMine", "Rider", "CLion")


@dataclass(frozen=True)
class Export:
    """What an export would write: the connections, the files with their new text, and what to do next."""

    tool: str
    items: list[Connection]  # what goes in: the connections the tool does not have of its own
    files: list[tuple[Path, str]]  # empty when the tool has every connection already
    next_step: str
    notes: list[str] = field(default_factory=list)  # what was left out, and why


def default_project(env: Mapping[str, str]) -> Path:
    """The folder to open as a DataGrip project when no other is named: next to the stands registry."""
    return registry_files(env)[0].parent / "datagrip"


def prepare(
    tool: str,
    items: Sequence[Connection],
    env: Mapping[str, str],
    home: Path,
    *,
    workspace: Path | None = None,
    project: Path | None = None,
    editor: str = "vscode",
) -> Export:
    """The files a tool gets for these connections; nothing is written yet."""
    if tool == "dbeaver":
        return _dbeaver_export(items, env, home, workspace)
    if tool == "datagrip":
        target = project or default_project(env)
        idea = target / ".idea"
        shared, local = datagrip(items)
        files = [
            (idea / name, merge_xml(idea / name, text))
            for name, text in (("dataSources.xml", shared), ("dataSources.local.xml", local))
        ]
        return Export(tool, list(items), files, t(NEXT[tool], path=target))
    if tool == "pgadmin":
        passfile = str(Path(pgpass_path(env)).expanduser().resolve())
        servers = registry_files(env)[0].parent / "pgadmin-servers.json"
        next_step = t(NEXT[tool], path=servers, passfile=passfile)
        return Export(tool, list(items), [(servers, pgadmin(items, passfile))], next_step, _one_port_notes(items))
    if tool == "pg-service":
        return _service_export(items, env)
    return _editor_export(tool, items, env, home, editor)


def _dbeaver_export(items: Sequence[Connection], env: Mapping[str, str], home: Path, workspace: Path | None) -> Export:
    """Into pg-explorer-mcp's own file of the DBeaver workspace, leaving out what DBeaver has of its own.

    The stands most often come from DBeaver in the first place (install.py import dbeaver).
    """
    if workspace is not None and not workspace.is_dir():
        raise ExportRefusedError(t("export.not_a_folder", path=workspace))
    folder = workspace or dbeaver_workspace(env, home)
    if folder is None:
        raise ExportRefusedError(t("export.no_dbeaver"))
    fresh = not_in_dbeaver(items, in_dbeaver(folder))
    notes = [t("export.present_dbeaver", count=len(items) - len(fresh))] if len(fresh) < len(items) else []
    path = folder / DBEAVER_FILE
    settings = read_settings(path)
    if settings is None:
        # The file is ours to rewrite, but one that cannot be read is not ours to judge: as the settings of
        # an editor, it is left alone rather than replaced by a fresh one without what it held.
        raise ExportRefusedError(t("export.ours_not_json", path=path))
    files = [(path, dbeaver(fresh, settings))] if fresh else []
    return Export("dbeaver", fresh, files, t(NEXT["dbeaver"]), notes)


def _service_export(items: Sequence[Connection], env: Mapping[str, str]) -> Export:
    """Into the user's pg_service.conf, leaving out the stands that have a section the user wrote there.

    That includes the stands the registry reads from this very file.
    """
    service = registry_files(env)[1]
    try:
        existing = service.read_text(encoding="utf-8") if service.exists() else ""
    except (OSError, UnicodeDecodeError) as exc:
        raise ExportRefusedError(t("export.unreadable", path=service, error=exc)) from exc
    sections = service_sections(existing)
    fresh = [item for item in items if sections.get(item.key, True)]  # no section yet, or one an export wrote
    notes = (
        [t("export.present_service", path=service, count=len(items) - len(fresh))] if len(fresh) < len(items) else []
    )
    if not fresh:
        return Export("pg-service", [], [], "", notes)
    next_step = t(NEXT["pg-service"], service=fresh[0].key)
    return Export("pg-service", fresh, [(service, pg_service(fresh, existing))], next_step, notes)


def _editor_export(tool: str, items: Sequence[Connection], env: Mapping[str, str], home: Path, editor: str) -> Export:
    """Into the user settings of VS Code or a fork of it; a file with comments gets the text to add instead."""
    path = editor_settings(env, home, editor)
    if not path.parent.is_dir():
        raise ExportRefusedError(t("export.no_editor", editor=editor, path=path.parent))
    change = vscode_pgsql if tool == "vscode-pgsql" else sqltools
    settings = read_settings(path)
    if settings is None:
        snippet = json.dumps(change(items, {}), indent=4, ensure_ascii=False)
        raise ExportRefusedError(t("export.not_json", path=path, snippet=snippet))
    text = json.dumps(change(items, settings), indent=4, ensure_ascii=False) + "\n"
    notes = _sqltools_notes(items) if tool == "sqltools" else _one_port_notes(items)
    return Export(tool, list(items), [(path, text)], t(NEXT[tool]), notes)


def _one_port_notes(items: Sequence[Connection]) -> list[str]:
    """What one_port could not keep whole, for the preview: the tool's Port field takes one number."""
    lost = [item for item in items if len({port for _, port in item.hosts}) > 1]
    return [t("export.one_port_lost", count=len(lost))] if lost else []


def _sqltools_notes(items: Sequence[Connection]) -> list[str]:
    """What SQLTools cannot take along, for the preview: node-postgres has one host and no sslmode."""
    notes = []
    many = [item for item in items if len(item.hosts) > 1]
    if many:
        notes.append(t("export.sqltools_first_host", count=len(many)))
    plain = [item for item in items if not item.sslmode]
    if plain:
        notes.append(t("export.sqltools_no_tls", count=len(plain)))
    return notes


def editor_settings(env: Mapping[str, str], home: Path, editor: str) -> Path:
    """The user settings.json of VS Code or a fork of it; the first of its folder names that exists."""
    folders = [app_data(env, home) / name / "User" for name in EDITORS[editor]]
    return next((folder for folder in folders if folder.is_dir()), folders[0]) / "settings.json"


def preview(export: Export) -> list[str]:
    """What the export would do, for the screen: the connections, the files, what is left out."""
    lines = []
    if export.items:
        stands = summarize(list(dict.fromkeys(item.stand for item in export.items)))
        lines.append(plural("export.preview", len(export.items), tool=TOOLS[export.tool], stands=stands))
        lines.extend(f"  {path}" for path, _ in export.files)
    lines.extend(export.notes)
    if not export.files:
        lines.append(t("export.nothing_new", tool=TOOLS[export.tool]))
    return lines


def write(export: Export) -> list[str]:
    """Write the files, each with a dated copy of the old one; the lines that say what was done.

    Every new text goes into a file next to its place first, so a folder that cannot be written
    changes nothing. The files are the user's own (a pg_service.conf may hold passwords of other
    services): a new text is readable by its owner only until it takes the old file's permissions.
    """
    staged: list[Staged] = []  # the path as named, the file it is, the new text next to that file
    try:
        for path, text in export.files:
            staged.append(stage(path, text))
    except OSError as exc:
        discard(staged)
        raise ExportRefusedError(t("import.cannot_write", path=path, error=exc)) from exc
    lines: list[str] = []
    with staged_write() as files:
        for number, one in enumerate(staged):
            try:
                backup = files.place(one)
            except OSError as exc:
                discard(staged[number:])
                said = [t("export.cannot_place", path=one[0], error=exc)]
                if number:  # the files placed before it were taken back by the block: as the promise says
                    said.append(t("export.taken_back"))
                raise ExportRefusedError("\n".join(said)) from exc
            path = one[0]
            lines.append(
                t("import.written", path=path)
                if backup is None
                else t("import.written_backup", path=path, backup=backup)
            )
    return [*lines, export.next_step]


def _children(folder: Path) -> list[Path]:
    """The folder's children, none when the folder cannot be walked: a locked folder is as good as absent.

    A corporate profile or a folder a sync tool holds can deny the listing; the tool behind it is
    simply not offered, rather than a traceback ending the command.
    """
    try:
        return list(folder.iterdir())
    except OSError:
        return []


def installed(env: Mapping[str, str], home: Path) -> list[tuple[str, str]]:
    """The tools that seem to be here, as (tool, editor); the editor is set for the VS Code extensions only."""
    found: list[tuple[str, str]] = []
    if dbeaver_workspace(env, home) is not None:
        found.append(("dbeaver", ""))
    jetbrains = app_data(env, home) / "JetBrains"
    if any(child.name.startswith(JETBRAINS_DATABASE_IDES) for child in _children(jetbrains)):
        found.append(("datagrip", ""))
    if (home / ".pgadmin").is_dir() or (app_data(env, home) / "pgadmin").is_dir():
        found.append(("pgadmin", ""))
    if shutil.which("psql") or shutil.which("pgcli"):
        found.append(("pg-service", ""))
    for tool, prefix in EXTENSIONS.items():
        for editor, folder in EXTENSION_FOLDERS.items():
            extensions = home / folder / "extensions"
            if any(child.name.startswith(prefix) for child in _children(extensions)):
                found.append((tool, editor))
                break
    return found
