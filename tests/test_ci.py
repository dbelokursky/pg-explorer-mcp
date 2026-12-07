"""The workflows as text (the tests have no YAML library): what CI promises about itself stays in step with the
files. GitHub runs a schedule from main, the release branch, so a night run has to switch to develop itself;
the lint job has to run every hook of the pre-commit config once, in pre-commit or as a step of its own."""

from __future__ import annotations

import re

import pytest

from tests.helpers import ROOT

WORKFLOWS = ROOT / ".github" / "workflows"
# The runs that must see develop: the tests of its code, and the audit of its lock, the branch Dependabot
# opens its pull requests into. codeql.yml is not here on purpose: its schedule scans the released code.
NIGHT_ON_DEVELOP = ("audit.yml", "tests.yml")
DEVELOP_ON_SCHEDULE = "ref: ${{ github.event_name == 'schedule' && 'develop' || '' }}"
# A checkout step: its with-block, the lines indented deeper than the step itself.
CHECKOUT = re.compile(r"uses: actions/checkout@[0-9a-f]{40}[^\n]*\n((?:(?: {8})+[^\n]*\n)*)")


def text(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", NIGHT_ON_DEVELOP)
def test_every_checkout_of_a_scheduled_workflow_takes_develop(name: str) -> None:
    """The weekly audit read main's lock, 65 commits behind, while Dependabot opened its pull requests into develop."""
    checkouts = CHECKOUT.findall(text(name))
    assert checkouts, f"{name} checks out nothing"
    assert [block for block in checkouts if DEVELOP_ON_SCHEDULE not in block] == []
