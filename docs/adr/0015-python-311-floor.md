# ADR 0015. Python 3.11 as the minimum

Status: accepted, 2026-12-20. Supersedes ADR 0013.

## Context

- Python 3.9 has had no security release since October 2025 — a year and a half at the moment of the decision.
- The price of keeping it was named by ADR 0003 and kept growing: the vendored scramp held at 1.4.6, 12 hardening releases behind upstream (1.4.7+ needs Python ≥3.10, 1.5.0 ≥3.11, and 1.5.0 is exactly what pg8000 pins); mypy below 2, pytest below 9, hypothesis and pytest-randomly on their last 3.9 versions; uv.lock carried a 3.9 branch for their sake, and the weekly audit ignored PYSEC-2026-1845 — a hole in pytest 8.4.2 with no fix on 3.9.
- The trigger of ADR 0013 (the 1.0.0 release, or new Command Line Tools) had not come. The owner decided not to wait: the freeze costs something every quarter, and its reasons are the installation circumstances of a minority of users.

## Decision

- `requires-python = ">=3.11"`. 3.10 was not considered: it is itself without security support since October 2026.
- scramp is 1.5.0, the version pg8000 pins; mypy 2, pytest 9 and the other development tools are current; the audit's ignore list is empty, and the 3.9 branch of uv.lock went with the floor.
- Every compromise tagged `# 3.9: ADR 0013` is resolved: ADR 0013 closes with this decision.

## Alternatives considered

- **3.10.** A half-measure: itself EOL, and scramp 1.5.0 still out of reach.
- **Wait for 1.0.0 by ADR 0013.** The date is known to nobody; the frozen tools and the audit hole would accompany every day of the waiting.
- **Stay on 3.9.** The price grows, and so does the list of ignored holes.

## Consequences

- A user without Python 3.11 — macOS with Command Line Tools alone, an old Linux — has to install Python before the first `python3 install.py`: the step ADR 0001 existed to spare them. The README's first installation step says so.
- Releases before this ADR work on 3.9 as they did; the first release with ADR 0015 does not. The release's CHANGELOG entry says so.
- The code may use what 3.11 has: `X | Y` at runtime, `match`, `dataclass(slots=True)`.
