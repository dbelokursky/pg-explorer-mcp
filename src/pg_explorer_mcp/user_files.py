"""Putting a new text in place of a user's file: the stands registry, the password file, a tool's settings.

The new text goes next to the file first, in a waiting file of its own, so a folder that cannot be
written changes nothing, and two commands writing one file do not write into one waiting file. The
old file is kept as a dated copy, and the new one takes its place in one rename: a reader finds the
file there at every moment, and when the new one cannot be put in place the old one never moved.
The files may hold passwords (a .pgpass, a pg_service.conf), so a new text is readable by its owner
only while it waits. What it is afterwards is the caller's choice: the permissions of the old file,
or the owner's alone, for the files install.py keeps for itself.

What a command reads, merges and writes is one cycle: two commands making it at once over one file
would each write from what they read before the other wrote, and one change would be lost. So the
commands of install.py hold, over it, the lock of exclusive(): one at a time, over processes.

A command killed between stage() and place() never comes back to its waiting text, which stays next to
the file for good. The next text staged for the same file removes such a one once it is an hour old
(sweep): younger ones may belong to a command running at that moment, and are left alone.
"""

from __future__ import annotations

import contextlib
import datetime
import errno
import os
import shutil
import stat
import sys
import tempfile
import time
from collections.abc import Iterator, Sequence
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

# The path as the caller names it, the file it is (a link resolved) and the new text next to that file.
Staged = tuple[Path, Path, Path]
NEW = ".pg-explorer-mcp-new-"  # the waiting text, <name>.pg-explorer-mcp-new-<of its own>.tmp, next to the file
_OWNER_ONLY = 0o600

LOCK = "lock"  # the file a command holds while it reads, merges and writes the user's files
LOCK_TIMEOUT_S = 10  # how long the next command waits for the one before it
# A waiting text this old is of a command that is over: a live one places its text in a moment.
LEFTOVER_AGE_S = 60 * 60


class StillLockedError(Exception):
    """Another command held the lock for the whole time allowed; nothing of the block ran."""


def stage(path: Path, text: str | bytes) -> Staged:
    """Write the new text, or bytes, next to the file the path is: readable by its owner only, flushed to disk.

    The waiting file is this text's alone: a second text for the same file waits in another. What a killed
    command left waiting next to the file goes first, when it is an hour old or more (sweep).
    """
    real = path.resolve()  # a link (into a dotfiles repository, say) stays a link to the changed file
    real.parent.mkdir(parents=True, exist_ok=True)
    sweep(real)
    try:
        descriptor, waiting = tempfile.mkstemp(prefix=f"{real.name}{NEW}", suffix=".tmp", dir=real.parent)
    except OSError as exc:
        raise OSError(exc.errno, exc.strerror, real) from exc
    temporary = Path(waiting)
    try:
        if isinstance(text, bytes):
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
        else:
            # Text goes as text, with the line ends of the system, as it always went.
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
    except OSError:
        discard([(path, real, temporary)])
        raise
    return path, real, temporary


def sweep(real: Path) -> None:
    """Remove the waiting texts of this file that a command killed between stage() and place() left next to it.

    Such a text (SIGKILL, a crash) stayed there for good, readable by its owner only but holding the file's new
    text, a password perhaps. Only what is named the way stage() names a waiting text of this very file is looked
    at, and only when it is older than LEFTOVER_AGE_S: a younger one may belong to a command running at that moment
    (3.9 next to 3.14 on one machine). Nothing else in the folder is touched, the file itself least of all. What
    cannot be removed is left for the next time: that is not worth stopping a command for.
    """
    due = time.time() - LEFTOVER_AGE_S
    with contextlib.suppress(OSError), os.scandir(real.parent) as entries:  # not even listed: nothing to remove
        for entry in entries:
            if not _waiting(entry.name, real.name):
                continue
            try:
                stale = entry.is_file() and entry.stat().st_mtime < due
            except OSError:  # gone since the folder was listed
                continue
            if stale:
                with contextlib.suppress(OSError):
                    Path(entry.path).unlink()


def _waiting(name: str, target: str) -> bool:
    """Whether `name` is that of a waiting text of `target`.

    <name>.pg-explorer-mcp-new-<of its own>.tmp, and no other file of the folder.
    """
    head = f"{target}{NEW}"
    return name.startswith(head) and name.endswith(".tmp") and len(name) > len(head) + len(".tmp")


def place(staged: Staged, *, owner_only: bool = False) -> Path | None:
    """Put a staged text in place of its file; the old one is kept as a dated copy.

    The dated copy, or None when the file is new. The new text takes the file's place in one rename:
    a reader finds the file there at every moment. When it cannot be put in place, the dated copy
    goes and the error is raised: the file is as it was. The new file takes the old one's permissions,
    or with owner_only the owner's alone, for a file that may hold passwords; its dated copy is then
    no more open than that either.
    """
    _, real, temporary = staged
    if not real.exists():
        temporary.replace(real)
        return None
    backup = backup_name(real)
    if owner_only:
        if sys.platform != "win32" and stat.S_IMODE(real.stat().st_mode) & 0o077:
            real.chmod(_OWNER_ONLY)  # while nothing has been written: nothing changed if this fails
    else:
        shutil.copymode(real, temporary)
    shutil.copy2(real, backup)
    try:
        temporary.replace(real)
    except OSError:
        with contextlib.suppress(OSError):
            backup.unlink()  # nothing was replaced: there is no old file to keep a copy of
        raise
    return backup


def backup_name(path: Path) -> Path:
    """A dated name for the old file that no earlier copy has: two writes within a second keep both copies."""
    stamp = f"{path.name}.bak-{_now()}"
    backup, number = path.with_name(stamp), 1
    while backup.exists():
        number += 1
        backup = path.with_name(f"{stamp}-{number}")
    return backup


def _now() -> str:
    return f"{datetime.datetime.now():%Y%m%d-%H%M%S}"


def unplace(staged: Staged, backup: Path | None) -> None:
    """Take a placed text back, when a later step failed: the dated copy is the file again, or the new file goes.

    What cannot be undone is left as it is: the dated copy is the user's way back.
    """
    _, real, _ = staged
    with contextlib.suppress(OSError):
        if backup is None:
            real.unlink()
        else:
            backup.replace(real)


def discard(staged: Sequence[Staged]) -> None:
    """Remove the new texts that wait next to their files, the ones not placed yet."""
    for _, _, temporary in staged:
        with contextlib.suppress(OSError):  # not there, or not even its folder
            temporary.unlink()


class Placements:
    """What a command placed, in order, to take back in the reverse order when a later step fails."""

    def __init__(self) -> None:
        self.placed: list[tuple[Staged, Path | None]] = []

    def place(self, staged: Staged, *, owner_only: bool = False) -> Path | None:
        """Put a staged text in place of its file, and remember it: the dated copy, or None when the file is new."""
        backup = place(staged, owner_only=owner_only)
        self.placed.append((staged, backup))
        return backup

    def take_back(self) -> None:
        """Undo every placement, the last first: what cannot be undone is left, the dated copy is the way back."""
        for staged, backup in reversed(self.placed):
            unplace(staged, backup)
        self.placed.clear()


@contextlib.contextmanager
def staged_write() -> Iterator[Placements]:
    """Several files changed as one: when the block fails, every file it placed is taken back, the last first.

    A command that writes a registry and then a password store, or the files of one tool one after
    another, keeps its promise of "nothing was written" with this alone: what the block placed through
    the Placements goes back when the block raises, whatever it raises. What the block staged and did
    not place is its own to discard, as before.
    """
    placements = Placements()
    try:
        yield placements
    except BaseException:
        placements.take_back()
        raise


# --- one command at a time ----------------------------------------------------------------------------


@contextlib.contextmanager
def exclusive(folder: Path, timeout: float = LOCK_TIMEOUT_S) -> Iterator[None]:
    """Hold, over processes, the lock of this folder while the block reads, merges and writes the user's files.

    The next command waits for the one before it, no longer than timeout seconds; StillLockedError says it
    did not get in, and nothing of the block ran. Where no lock can be made the work goes on without
    one: where no lock file can be made, and where the system refuses to lock the one there is (a FIFO
    named `lock`; a network folder without a lock manager). The files are still replaced whole, only a
    change made at that moment by another command can then be lost. A command that dies lets its lock
    go with it: the system closes the file.
    """
    try:
        folder.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(folder / LOCK, os.O_RDWR | os.O_CREAT, _OWNER_ONLY)
    except OSError:
        yield
        return
    try:
        _wait_for(descriptor, timeout)
        yield
    finally:
        os.close(descriptor)


def _wait_for(descriptor: int, timeout: float) -> None:
    """Take the lock, trying again until the time allowed is over; without one where the system has none.

    Nothing is taken when the lock cannot be had for a reason that is no other command: the system refuses to
    lock this file at all (a FIFO named `lock`; a folder on NFS or SMB without a lock manager). The caller goes
    on as where no lock file can be made. Such a refusal used to come out of exclusive() as a raw OSError from
    every writing command, though the files themselves could be written.
    """
    due = time.monotonic() + timeout
    while (failure := _taking(descriptor)) is not None:
        if not _held(failure):
            return  # not another command: no lock is to be had here
        if time.monotonic() >= due:
            raise StillLockedError(f"another command holds {LOCK!r}") from failure
        time.sleep(0.05)


def _taking(descriptor: int) -> OSError | None:
    """Take the lock; the error when it was not taken, for whichever reason."""
    try:
        _lock(descriptor)
    except OSError as exc:
        return exc
    return None


def _lock(descriptor: int) -> None:
    if sys.platform == "win32":
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _held(error: OSError) -> bool:
    """Whether the error says that another command holds the lock."""
    if sys.platform == "win32":
        return error.errno == errno.EACCES  # what _locking answers to a region another command holds
    return isinstance(error, BlockingIOError)
