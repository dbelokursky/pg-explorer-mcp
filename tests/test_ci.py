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


def job(name: str, workflow: str = "tests.yml") -> str:
    """The text of one job, up to the next job of the workflow."""
    return text(workflow).split(f"\n  {name}:\n", 1)[1].split("\n\n  ", 1)[0]


def local_hooks() -> dict[str, str]:
    """The hooks of the config's local repository by id: what each one runs."""
    config = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8").split("  - repo: local\n", 1)[1]
    hooks = {}
    for hook_id, block in re.findall(r"      - id: (\S+)\n((?:        \S[^\n]*\n)+)", config):
        entry = re.search(r"^        entry: (.+)$", block, re.MULTILINE)
        assert entry is not None, hook_id
        hooks[hook_id] = entry.group(1)
    assert hooks, "no local hook found: the config changed shape"
    return hooks


def test_the_lint_job_runs_each_local_hook_once_and_never_nowhere() -> None:
    """ruff and mypy ran twice in the lint job, inside pre-commit and again as steps; mypy is 15 seconds cold.

    Now pre-commit skips exactly the local hooks and the steps run their commands. A hook added to the
    config without a step would be skipped nowhere; one skipped without a step would run nowhere.
    """
    lint = job("lint")
    skipped = re.search(r"SKIP: ([\w,-]+)", lint)
    assert skipped is not None, "pre-commit runs with no SKIP: the local hooks run twice again"
    assert sorted(skipped.group(1).split(",")) == sorted(local_hooks())
    steps = re.findall(r"- run: (.+)", lint)
    for hook_id, entry in local_hooks().items():
        assert any(step.startswith(entry) for step in steps), f"{hook_id} is skipped and has no step"


def test_the_mypy_cache_is_restored_before_mypy_runs() -> None:
    """A cache saved after the step is of no use to it, and one keyed on nothing in particular restores garbage."""
    before_mypy = job("lint").split("- run: uv run mypy", 1)[0]
    cache = before_mypy.rpartition("uses: actions/cache@")[2]
    assert "path: .mypy_cache" in cache
    assert "hashFiles('uv.lock', 'pyproject.toml'" in cache


def test_the_package_job_builds_the_wheel_installs_it_and_talks_to_it() -> None:
    """The wheel was built nowhere in CI while run.py promised two ways to start an installed copy."""
    package = job("package")
    for part in ("uv lock --check", "uv build", "dist/*.whl", "package_smoke.py"):
        assert part in package, part
    assert 'python: ["3.11", "3.14"]' in package  # the oldest and the newest Python the package is for


def test_the_docker_job_builds_the_image_and_talks_to_it() -> None:
    """Glama builds the repository's Dockerfile from the default branch and mails the owner when it cannot: the
    image was built nowhere in CI, and a repository without a Dockerfile at all failed there twice."""
    docker = job("docker")
    for part in ("docker build --tag", "docker_smoke.py"):
        assert part in docker, part


def test_the_header_tells_whose_pushes_start_no_run() -> None:
    """The header promised a push run on every merge; the merges are the bot's, and GitHub starts none for them."""
    header = text("tests.yml").split("\non:", 1)[0]
    assert "github-actions[bot]" in header
    assert "A push to develop or main runs the whole set" not in header


def test_contributing_names_what_bring_the_archive_build_into_a_pull_request() -> None:
    """CONTRIBUTING said the archive is built in every pull request; the workflow builds it on paths, and the
    list drifts."""
    filters = text("release.yml").split("    paths:\n", 1)[1].split("\n  workflow_dispatch:", 1)[0]
    paths = re.findall(r"^      - (\S+)$", filters, flags=re.MULTILINE)
    assert paths, "release.yml filters its pull requests by no path: the paragraph says why it does"
    release = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8").split("\n## Release\n", 1)[1]
    assert [path for path in paths if path not in release] == []


def test_the_unit_job_leaves_the_integration_to_the_integration_job() -> None:
    """The unit legs ran the whole suite, each with a PostgreSQL container of its own, repeating the
    integration job's. Python 3.11 — the minimum, and the one no unit leg exercises any more — meets
    the base through its own leg of the integration matrix, on the 16 the coverage run takes."""
    unit = job("unit")
    assert 'pytest -m "not integration"' in unit
    integration = job("integration")
    assert '- postgres: "16"\n            python: "3.11"' in integration
    assert "python-version: ${{ matrix.python }}" in integration


@pytest.mark.parametrize("name", ["audit.yml", "codeql.yml"])
def test_a_new_run_cancels_the_one_it_supersedes(name: str) -> None:
    """A push that supersedes a CodeQL scan in flight left it running its minutes out; the weekly run
    is its own group, as tests.yml's night run is."""
    assert "cancel-in-progress: true" in text(name)
    assert "github.event_name == 'schedule' && 'night'" in text(name)


def test_a_tag_publishes_the_wheel_to_pypi_beside_the_archive() -> None:
    """The GitHub Release served users without git; pip and uvx had nothing to install. The wheel
    goes out with the same tag, by trusted publishing: no token to keep or rotate (ADR 0016)."""
    release = text("release.yml")
    job = release.split("\n  pypi:\n", 1)[1]
    assert "github.ref_type == 'tag'" in job
    assert "pypa/gh-action-pypi-publish@" in job
    assert "id-token: write" in job


def test_the_windows_leg_measures_the_coverage_of_its_own_code() -> None:
    """dpapi.py ran in no leg that measured anything: the number CI showed never saw it. The Windows
    leg now measures without a gate of its own — no single-platform leg could hold the whole project
    to 95 — and the report goes out beside the Linux one."""
    windows = job("windows-integration")
    assert "--cov --cov-report=xml --cov-fail-under=0" in windows
    assert "name: coverage-windows" in windows
