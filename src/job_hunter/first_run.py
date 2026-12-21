"""What a new user still has to provide before the first run, drafting it from their documents, and saving what they type."""
import json
import shutil
import subprocess
from dataclasses import dataclass

from job_hunter import agents, crawler
from job_hunter.utils import profile_utils as profile
from job_hunter.utils import store_utils as store
from job_hunter.utils.location_utils import Location


@dataclass(frozen=True)
class Missing:
    key: str
    label: str
    fix: str


def claude_signed_in() -> bool:
    if not (cli := agents.claude_cli()):
        return False
    status = subprocess.run([cli, "auth", "status"], capture_output=True, text=True, timeout=30)
    return status.returncode == 0 and json.loads(status.stdout)["loggedIn"]


def chrome_installed() -> bool:
    return shutil.which(crawler.CHROME) is not None


def missing_setup() -> tuple[Missing, ...]:
    checks = (
        (claude_signed_in(), Missing("claude", "Claude is not signed in", "Install Claude Code, run `claude` once and sign in.")),
        (chrome_installed(), Missing("chrome", "Google Chrome is not installed", "Run `uv run playwright install --with-deps chrome`.")),
        (store.load_location(), Missing("location", "No location", "Say where you are looking for work.")),
        (store.BASE.exists(), Missing("experience", "No experience", "Describe what you have done.")),
        (store.PREFERENCES.exists(), Missing("preferences", "No preferences", "Say what you want next.")),
    )
    return tuple(item for done, item in checks if not done)


async def draft_setup(documents: str, form: dict) -> dict:
    """The setup view's fields, merged from all documents and what the form holds. Nothing is saved."""
    draft, _ = await agents.draft_setup(documents, json.dumps(form, ensure_ascii=False, indent=1))
    boxes = {"Search": "search", "Must have": "must_have", "Wants": "wants", "Avoids": "avoids"}
    return {key: draft[key] for key in ("city", "country", "experience")} | {
        "preferences": {section: draft[field] for section, field in boxes.items()}}


def save_setup(location: Location | None, experience: str, preferences: dict[str, str]) -> None:
    """Save what was typed. An existing experience or preferences file is the user's and is never overwritten."""
    if location:
        store.save_location(location)
    if experience.strip() and not store.BASE.exists():
        store.write_text(store.BASE, experience.strip() + "\n")
    if any(text.strip() for text in preferences.values()) and not store.PREFERENCES.exists():
        store.write_text(store.PREFERENCES, profile.from_lines(preferences))
