"""What the tests of the password store share: a login to ask about, and a store that can neither be read nor
written."""

from __future__ import annotations

from pg_explorer_mcp.passwords import (
    PasswordStoreError,
)

LOGIN = ("db.example", "5432", "orders", "billing")


class Locked:
    """A store that can neither be read nor written, as a keychain that nobody unlocked."""

    label = "locked"

    def __init__(self) -> None:
        self.tried = 0

    def read(self) -> str:
        self.tried += 1
        raise PasswordStoreError("locked")

    def write(self, _text: str) -> None:
        raise PasswordStoreError("locked")
