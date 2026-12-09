"""The stands the tests of the export start from, the registry that lists them, and a reader for the XML the
tools keep."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from pg_explorer_mcp.exports import Connection

BILLING = Connection("dev7", "orders", "billing", "dev7-db.example", 5432, "orders", "billing", None)
SHIPPING = Connection("dev7", "orders", "shipping", "dev7-db.example", 5432, "orders", "shipping_ro", "require")
IFT = Connection("ift2", "orders", "billing", "ift2-db.example", 6432, "orders_ift", "billing", None)
ITEMS = [BILLING, SHIPPING, IFT]
VERIFIED = Connection(
    "dev9", "orders", "billing", "h", 5432, "orders", "billing", "verify-full", "/etc/my certs/ca.pem"
)
# Stands with two hosts: each with a port of its own, and both on one port.
TWO = Connection("ift1", "orders", "billing", "h1", 6544, "orders", "billing", None, more_hosts=(("h2", 6545),))
SAME = Connection("ift2", "orders", "billing", "h1", 6544, "orders", "billing", None, more_hosts=(("h2", 6544),))
# Several hosts on the default port: the one case of several hosts that goes to DBeaver as host fields.
STD = Connection("ift3", "orders", "billing", "h1", 5432, "orders", "billing", None, more_hosts=(("h2", 5432),))
# A port per host, behind TLS whose CA is named: what a URL connection carries whole.
CLUSTER = Connection(
    "dev9",
    "orders",
    "billing",
    "h1",
    6544,
    "orders",
    "billing",
    "verify-full",
    "/etc/my certs/ca.pem",
    more_hosts=(("h2", 6545),),
)


def registry(tmp_path: Path, text: str, service: str | None = None) -> dict[str, str]:
    """PG_EXPLORER_MCP_STANDS_FILE with this text and PGSERVICEFILE with the other, if any."""
    path = tmp_path / "stands.conf"
    path.write_text(text, encoding="utf-8")
    service_path = tmp_path / "service.conf"
    if service is not None:
        service_path.write_text(service, encoding="utf-8")
    return {"PG_EXPLORER_MCP_STANDS_FILE": str(path), "PGSERVICEFILE": str(service_path)}


def parse(text: str) -> ET.Element:
    return ET.fromstring(text)  # noqa: S314  (the text of the test itself)
