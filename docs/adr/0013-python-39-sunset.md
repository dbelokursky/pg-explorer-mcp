# ADR 0013. Python 3.9: how long

Status: superseded by ADR 0015, 2026-12-20: the trigger had not come; the owner made the call.

## Context

The server runs on bare Python 3.9+ because that is what a user's machine has without installing anything
(ADR 0001): macOS Command Line Tools ship 3.9.6 as their `python3`, Linux distributions ship it as the
system Python, and Windows users have it from python.org. Python 3.9 itself has had no security release
since October 2025.

The price of staying is paid by the development tools, not by the server (ADR 0003): mypy is pinned below
2, pytest below 9, hypothesis and pytest-randomly on their last 3.9 versions; eight known vulnerabilities in
development packages are ignored by ID in the weekly audit; the code goes without `X | Y` at runtime, without
`match`, without `dataclass(slots=True)`. Every one of those limits is written as a fact with no end date, so
every new tool version re-opens the same question.

## Decision

Python 3.9 stays supported until one of these happens, whichever comes first:

1. **The release 1.0.0.** A major version is where a user expects to be told to install a newer Python;
   a minor one is not. 1.0.0 requires Python 3.10+, and the README's first step says so.
2. **macOS Command Line Tools stop shipping Python 3.9 as `python3`.** The reason for 3.9 was that a
   user without Python gets it from the Command Line Tools; once they bring a newer one, the reason is
   gone, and the minimum moves to what they bring, whatever the version number.

Until then:

- A compromise that exists only for 3.9 names this ADR where it is made (`# 3.9: ADR 0013`): a comment in
  the dependabot ignore, a pin in `pyproject.toml`, a `Union` in place of `|` at runtime. When the day
  comes, `grep -rn "ADR 0013"` finds every one of them.
- The ignores in `.github/workflows/audit.yml` are re-read at every release: one whose fix has reached
  a 3.9-compatible version goes; a new one is added only with its ID and the package it is in.
- The code may use what 3.9 has (`dict | dict` merging is not among it; `zoneinfo` and `str.removeprefix`
  are), and nothing more.

## Alternatives considered

- **Drop 3.9 now.** A user on a Mac with Command Line Tools alone, or on an old Linux, would have to
  install Python before the first `python3 install.py`; that is the step ADR 0001 exists to spare them.
- **Keep 3.9 for good.** The tools would stay frozen and the audit's ignore list would only grow; a
  decision without an end is not one.
- **A date.** A date would come and go regardless of what Apple ships or where the project is; a
  trigger follows the facts that made the decision.

## Consequences

- Nothing changes for users of 0.x; `python3 install.py` keeps working on 3.9.
- On the trigger, one release does it all: `requires-python = ">=3.10"`, the pins and ignores go, the
  `# 3.9: ADR 0013` comments are resolved one by one, mypy 2 and pytest 9 are let in, and this ADR is
  marked superseded by the release's entry in the CHANGELOG.
- The audit's ignored vulnerabilities are known to be time-limited, and the next 1.0.0 discussion has
  its cost written down.
