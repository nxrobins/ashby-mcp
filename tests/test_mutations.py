"""An isolated copy must fail the relevant assertion for each plausible regression."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

ROOT = Path(__file__).resolve().parents[1]
RECORD = "eval_fixtures.py::test_record_values"
PRIVACY = "reporting.py::test_privacy_markers_and_outreach_context[json]"
FUNNEL = "reporting.py::test_funnel_deduplicates_reentry_and_traverses_every_page"
EXPIRY = "write_safety.py::test_receipts_bound_to_actor_target_tool_and_expiry"

MUTATIONS = [
    ("catalog.yaml", "resumeFileHandle.name", "resumeFileHandle.id", RECORD + "[candidate]"),
    ("catalog.yaml", "opened: openedAt", "opened: createdAt", RECORD + "[job]"),
    ("handlers.py", "m.get('role')", "m.get('userId')", RECORD + "[application]"),
    (
        "reporting.py",
        'row.get("isPrivate") is False',
        'row.get("isPrivate") is not True',
        PRIVACY,
    ),
    ("reporting.py", "+= stage not in stages", "+= 1", FUNNEL),
    ("approvals.py", "time.time() + 300", "time.time() + 600", EXPIRY),
]


def _run(directory, targets):
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    report = directory / "result.xml"
    run = subprocess.run(
        [*cmd, f"--junitxml={report}", *(f"tests/test_{t}" for t in targets)],
        cwd=ROOT,
        env=dict(os.environ, PYTHONPATH=str(directory), PYTEST_ADDOPTS=""),
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert run.returncode in (0, 1), run.stdout + run.stderr
    cases = list(ElementTree.parse(report).iter("testcase"))
    assert len(cases) == len(targets), run.stdout
    assert all(c.find("error") is None and c.find("skipped") is None for c in cases), run.stdout
    failures = [f.get("message", "") for case in cases if (f := case.find("failure")) is not None]
    assert run.returncode == int(bool(failures)), run.stdout
    return failures


@pytest.fixture(scope="module")
def baseline(tmp_path_factory):
    directory = tmp_path_factory.mktemp("control")
    shutil.copytree(
        ROOT / "src/ashby", directory / "ashby", ignore=shutil.ignore_patterns("__pycache__")
    )
    assert not _run(directory, [case[-1] for case in MUTATIONS])
    return directory / "ashby"


@pytest.mark.parametrize(
    "module,original,mutant,target",
    MUTATIONS,
    ids=["resume", "opened", "role", "private", "reentry", "expiry"],
)
def test_regression_is_detected(baseline, tmp_path, module, original, mutant, target):
    package = tmp_path / "ashby"
    shutil.copytree(baseline, package, ignore=shutil.ignore_patterns("__pycache__"))
    path = package / module
    source = path.read_text()
    assert source.count(original) == 1, f"Refresh mutation target in {module}"
    path.write_text(source.replace(original, mutant))
    failures = _run(tmp_path, [target])
    assert failures, f"{target} missed replacement of {original} with {mutant}"
    assert "assert " in failures[0], failures
