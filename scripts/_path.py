"""The checkout's package and its vendored driver on sys.path, for the scripts a plain python3 runs.

Import it first. demo.py used to do this as a side effect of being imported, and agent_eval.py relied on
the order of its own imports to get it: a contract that neither ruff nor mypy could see.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "pg_explorer_mcp" / "_vendor"))  # the driver ships with the server
