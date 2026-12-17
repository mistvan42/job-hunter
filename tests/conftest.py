import os
import shutil
import tempfile
from pathlib import Path

import pytest

ROOT = Path(tempfile.mkdtemp(prefix="job-hunter-test-"))
os.environ["JOB_HUNTER_ROOT"] = str(ROOT)  # before any job_hunter import: store_utils reads it once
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
def clean_root():
    shutil.rmtree(ROOT / "data", ignore_errors=True)
    (ROOT / "private").mkdir(exist_ok=True)
    (ROOT / "private" / "preferences.md").write_text(PREFERENCES)
    (ROOT / "private" / "base.md").write_text("Built an agent evaluation benchmark.\n")
    yield


@pytest.fixture
def fixture_html():
    return lambda name: (FIXTURES / name).read_text()
