"""Filling the setup form from the user's own documents."""
import base64
import time

import pytest

from job_hunter import agents, first_run, server
from job_hunter.utils import store_utils as store
from tests.test_setup import client, fresh_clone  # noqa: F401  (fixtures)

DRAFT = {"city": "Dublin", "country": "Ireland", "experience": "Ward nursing since 2016.",
         "search": "ward manager", "must_have": "", "wants": "Day shifts\nA small team", "avoids": ""}


def pdf(text: str) -> bytes:
    """A one-page PDF showing `text`; without text it is like a scan."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    table = b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"xref\n0 6\n0000000000 65535 f \n%strailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (table, len(out))


def upload(client, *files: tuple[str, bytes], form: dict | None = None):
    return client.post("/api/setup/draft", json={"files": [{"name": n, "content": base64.b64encode(c).decode()} for n, c in files], "form": form or {}})


@pytest.fixture(autouse=True)
def no_uploads_yet():
    server.setup_documents.clear()
    server.setup_drafts.clear()


def finished(client) -> dict:
    for _ in range(100):
        state = client.get("/api/setup/draft").json()
        if state["status"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("the draft never finished")


@pytest.fixture
def prompts(monkeypatch):
    seen = []

    async def ask(text, schema=None, **kw):
        seen.append(text)
        return DRAFT, 0.0

    monkeypatch.setattr(agents, "ask", ask)
    return seen


def test_documents_become_a_draft_that_is_not_saved(fresh_clone, client, prompts):  # noqa: F811
    assert client.get("/api/setup/draft").json()["status"] == "none"
    started = upload(client, ("resume.pdf", pdf("Staff nurse at Globex")), ("letter.txt", "I want day shifts, José".encode()))
    assert started.status_code == 200
    state = finished(client)
    assert state["status"] == "done"
    assert state["draft"] == {"city": "Dublin", "country": "Ireland", "experience": "Ward nursing since 2016.",
                              "preferences": {"Search": "ward manager", "Must have": "", "Wants": "Day shifts\nA small team", "Avoids": ""}}
    for part in ("resume.pdf", "Staff nurse at Globex", "letter.txt", "I want day shifts, José"):
        assert part in prompts[0]
    assert "{{" not in prompts[0]
    assert not store.BASE.exists() and not store.PREFERENCES.exists() and not store.LOCATION.exists()


@pytest.mark.parametrize("name, content, said", [
    ("scan.pdf", pdf(""), "no text"),
    ("broken.pdf", b"%PDF-1.4 nonsense", "could not be read"),
    ("resume.docx", b"PK\x03\x04\x00\x00\xff\xfe", "PDF or a text file"),
    ("empty.txt", b"  \n", "no text"),
    ("huge.txt", b"a" * 100_001, "too long"),
])
def test_an_unreadable_document_is_refused(client, prompts, name, content, said):  # noqa: F811
    refused = upload(client, ("ok.txt", b"Nurse."), (name, content))
    assert refused.status_code == 422
    assert said in refused.json()["detail"] and name in refused.json()["detail"]
    assert not prompts


def test_every_draft_is_based_on_all_files_so_far_and_the_form(client, prompts):  # noqa: F811
    upload(client, ("resume.txt", b"Staff nurse."))
    finished(client)
    upload(client, ("letter.txt", b"Day shifts please."), form={"experience": "Typed by hand.", "preferences": {"Wants": "A small team"}})
    assert finished(client)["files"] == ["resume.txt", "letter.txt"]
    for part in ("Staff nurse.", "Day shifts please.", "Typed by hand.", "A small team"):
        assert part in prompts[1]


def test_a_file_uploaded_again_replaces_its_earlier_text(client, prompts):  # noqa: F811
    upload(client, ("resume.txt", b"Old version."))
    finished(client)
    upload(client, ("resume.txt", b"New version."))
    assert finished(client)["files"] == ["resume.txt"]
    assert "New version." in prompts[1] and "Old version." not in prompts[1]


@pytest.mark.parametrize("content", [b"  ", b"a" * 99_999])
def test_a_refused_upload_keeps_the_earlier_files(client, prompts, content):  # noqa: F811
    upload(client, ("resume.txt", b"Nurse."))
    finished(client)
    assert upload(client, ("more.txt", content)).status_code == 422
    assert client.get("/api/setup/draft").json()["files"] == ["resume.txt"]


def test_saving_the_setup_forgets_the_uploads(client, prompts):  # noqa: F811
    upload(client, ("resume.txt", b"Nurse."))
    finished(client)
    client.post("/api/setup", json={})
    assert client.get("/api/setup/draft").json() == {"status": "none", "files": []}


def test_no_files_is_refused(client, prompts):  # noqa: F811
    assert upload(client).status_code == 422


def test_a_failing_agent_is_reported(client, monkeypatch):  # noqa: F811
    async def ask(text, schema=None, **kw):
        raise RuntimeError("agent failed: out of budget")

    monkeypatch.setattr(agents, "ask", ask)
    upload(client, ("cv.txt", b"Nurse."))
    state = finished(client)
    assert state["status"] == "failed" and "out of budget" in state["error"]


def test_drafting_needs_claude(client, prompts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(first_run, "claude_signed_in", lambda: False)
    assert upload(client, ("cv.txt", b"Nurse.")).status_code == 409
