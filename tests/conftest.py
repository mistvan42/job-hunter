import os
import shutil
import tempfile
from pathlib import Path

import pytest

ROOT = Path(tempfile.mkdtemp(prefix="job-hunter-test-"))
os.environ["JOB_HUNTER_ROOT"] = str(ROOT)  # before any job_hunter import: store_utils reads it once
from job_hunter import first_run  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
PROJECT = Path(__file__).parents[1]

PREFERENCES = """# Preferences

Intro text.

## Search

- [P1] LinkedIn: "LLM Engineer" in Budapest _(from: user)_

## Wants

- [P2] Some research _(from: user)_
- [P3] Evaluation work _(from: li-1)_

## Avoids

- [P4] Pure data engineering _(from: ph-2, li-3)_
"""


@pytest.fixture(autouse=True)
def clean_root(monkeypatch):
    shutil.rmtree(ROOT / "data", ignore_errors=True)
    (ROOT / "private").mkdir(exist_ok=True)
    (ROOT / "private" / "preferences.md").write_text(PREFERENCES)
    (ROOT / "private" / "base.md").write_text("Built an agent evaluation benchmark.\n")
    (ROOT / "private" / "location.json").write_text('{"city": "Budapest", "country": "Hungary"}')
    monkeypatch.setattr(first_run, "claude_signed_in", lambda: True)  # the machine's own tools don't matter to the tests
    monkeypatch.setattr(first_run, "chrome_installed", lambda: True)
    yield


@pytest.fixture
def fixture_html():
    return lambda name: (FIXTURES / name).read_text()
