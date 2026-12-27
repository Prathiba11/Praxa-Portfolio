"""Each account's CVs: uploaded in any format, searched only for that account (W27).

The shared library stays in the Chroma index; CVs are rows owned by an account,
searched by `rag.personal` and fused into the same ranking. These tests pin the
parts a leak or a silent wrong answer would come from: which CV a tool reads,
whose passages a search can return, and whether the shared index can still put
a CV in front of an account.
"""

from __future__ import annotations

import base64
import io

import pytest
from docx import Document

from career_copilot.core.config import get_settings
from career_copilot.core.errors import ToolError
from career_copilot.core.types import Profile
from career_copilot.documents.extract import ExtractionError, extract_cv_text
from career_copilot.rag import personal, retrieve
from career_copilot.rag.translate import QueryPlan
from career_copilot.storage import resumes as resumes_repo
from career_copilot.storage.db import init_db
from career_copilot.storage.owner import acting_as
from career_copilot.tools._shared import load_resume, uses_general_cv

ADA = "11111111-aaaa-4aaa-8aaa-111111111111"
GRACE = "22222222-bbbb-4bbb-8bbb-222222222222"

_ADA_CV = (
    "# Ada Lovelace\n\n## Summary\n\nAnalytical engine programmer with a decade of work on "
    "the Bernoulli numbers and on difference engines for the Royal Society.\n\n"
    "## Experience\n\n### Analyst, Babbage Works\n\nWrote the first published algorithm "
    "for the analytical engine, and the notes that explained it to engineers.\n"
)
_GRACE_CV = (
    "# Grace Hopper\n\n## Summary\n\nCompiler engineer who built the A-0 system and led the "
    "work that became COBOL, with a career in naval computing.\n\n"
    "## Experience\n\n### Engineer, Harvard Mark I\n\nProgrammed the Mark I and found the "
    "first actual bug, a moth, in a relay of the Mark II.\n"
)


@pytest.fixture()
def database(isolated_settings, fake_embedder):
    init_db()
    return fake_embedder


def _store(owner: str, text: str, profile: Profile = Profile.DEVOPS) -> None:
    with acting_as(owner):
        resume = resumes_repo.save(
            profile=profile, text=text, filename="cv.md", label=resumes_repo.label_for(text, "cv")
        )
        personal.index_resume(resume)


def _search(query: str) -> list[retrieve.Retrieved]:
    return retrieve.hybrid_search(QueryPlan(original=query), use_bm25=True)


# ---------------------------------------------------------------- whose CV


def test_a_search_returns_only_your_own_cv(database):
    _store(ADA, _ADA_CV)
    _store(GRACE, _GRACE_CV)

    with acting_as(GRACE):
        sources = {text for _, text, _ in personal.load_corpus().docs}
        assert all("Ada" not in text and "Bernoulli" not in text for text in sources)
        assert personal.load_corpus().lexical("Bernoulli analytical engine", k=5) == []
        found = personal.load_corpus().lexical("moth relay Mark", k=5)
        assert found and "moth" in found[0][1]


def test_dense_search_ranks_the_closest_passage_first(database):
    _store(ADA, _ADA_CV)
    with acting_as(ADA):
        hits = personal.load_corpus().dense("published algorithm for the analytical engine", k=3)
    assert "first published algorithm" in hits[0][1]


def test_a_profile_filter_reaches_the_personal_passages(database):
    _store(ADA, _ADA_CV, Profile.DEVOPS)
    with acting_as(ADA):
        corpus = personal.load_corpus()
        assert corpus.lexical("Bernoulli", k=5, where={"profile": "devops"})
        assert corpus.lexical("Bernoulli", k=5, where={"profile": "ai_eng"}) == []


def test_tools_read_your_cv_and_refuse_when_you_have_none(database, monkeypatch):
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    get_settings.cache_clear()
    _store(ADA, _ADA_CV)

    with acting_as(ADA):
        assert load_resume(Profile.DEVOPS).startswith("# Ada Lovelace")
    with acting_as(GRACE), pytest.raises(ToolError, match="no devops CV uploaded"):
        load_resume(Profile.DEVOPS)


def test_a_track_with_no_cv_of_its_own_uses_your_general_cv(database, monkeypatch):
    """Still your own CV - never a sample, never someone else's."""
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    get_settings.cache_clear()
    _store(ADA, _ADA_CV, Profile.GENERAL)

    with acting_as(ADA):
        assert load_resume(Profile.DEVOPS).startswith("# Ada Lovelace")
        assert uses_general_cv(Profile.DEVOPS) is True
        assert uses_general_cv(Profile.GENERAL) is False
    with acting_as(GRACE):
        assert uses_general_cv(Profile.DEVOPS) is False
        with pytest.raises(ToolError, match="no devops CV uploaded"):
            load_resume(Profile.DEVOPS)


def test_a_tracks_own_cv_wins_over_the_general_one(database, monkeypatch):
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    get_settings.cache_clear()
    _store(ADA, _GRACE_CV, Profile.GENERAL)
    _store(ADA, _ADA_CV, Profile.DEVOPS)

    with acting_as(ADA):
        assert load_resume(Profile.DEVOPS).startswith("# Ada Lovelace")
        assert uses_general_cv(Profile.DEVOPS) is False


def test_the_newest_general_cv_is_the_one_in_use(database):
    with acting_as(ADA):
        resumes_repo.save(profile=Profile.GENERAL, text=_ADA_CV, filename="a.md", label="Ada")
        resumes_repo.save(profile=Profile.GENERAL, text=_GRACE_CV, filename="b.md", label="Grace")
        assert load_resume(Profile.GENERAL).startswith("# Grace Hopper")


def test_a_cv_embedded_by_another_model_is_rebuilt(database):
    _store(ADA, _ADA_CV)
    database.model_name = "test/a-newer-model"
    with acting_as(ADA):
        assert personal.load_corpus()
        models = {chunk.embedding_model for chunk, _ in resumes_repo.all_chunks()}
    assert models == {"test/a-newer-model"}


# ------------------------------------------------- the shared index and CVs


class _SharedIndexWithACv:
    """A shared index that still holds a CV, as a pre-accounts one would."""

    def search(self, query, *, k=10, where=None):
        from career_copilot.rag.store import SearchHit

        return [
            SearchHit(
                doc_id="devops.md:0",
                text="Somebody else's CV passage about Bernoulli numbers.",
                metadata={"doc_type": "resume", "source": "devops.md", "profile": "devops"},
                score=0.9,
            ),
            SearchHit(
                doc_id="ats_guide.md:0",
                text="Guide passage about Bernoulli numbers and ATS keywords.",
                metadata={"doc_type": "guide", "source": "ats_guide.md"},
                score=0.8,
            ),
        ][:k]


def test_with_accounts_a_cv_in_the_shared_index_is_never_returned(database, monkeypatch):
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    get_settings.cache_clear()
    monkeypatch.setattr(retrieve, "VectorStore", _SharedIndexWithACv)

    with acting_as(GRACE):
        hits = retrieve.hybrid_search(QueryPlan(original="Bernoulli"), use_bm25=False)

    assert [hit.metadata["source"] for hit in hits] == ["ats_guide.md"]


def test_without_accounts_the_shared_index_still_serves_local_cvs(database, monkeypatch):
    """Sign-in off, no uploaded CV: the single-user behaviour is unchanged."""
    monkeypatch.setattr(retrieve, "VectorStore", _SharedIndexWithACv)

    hits = retrieve.hybrid_search(QueryPlan(original="Bernoulli"), use_bm25=False)

    assert {hit.metadata["source"] for hit in hits} == {"devops.md", "ats_guide.md"}


def test_once_you_upload_a_cv_the_shared_index_cvs_step_aside(database, monkeypatch):
    monkeypatch.setattr(retrieve, "VectorStore", _SharedIndexWithACv)
    _store("local", _ADA_CV)

    hits = retrieve.hybrid_search(QueryPlan(original="Bernoulli"), use_bm25=False)

    assert "devops.md:0" not in {hit.doc_id for hit in hits}
    assert any(hit.doc_id.startswith("cv:") for hit in hits)


# --------------------------------------------------------------- formats


def _docx(text_lines: list[tuple[str, str]]) -> bytes:
    document = Document()
    for style, text in text_lines:
        if style == "title":
            document.add_heading(text, level=0)
        elif style.startswith("h"):
            document.add_heading(text, level=int(style[1]))
        elif style == "bullet":
            document.add_paragraph(text, style="List Bullet")
        else:
            document.add_paragraph(text)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _pdf(lines: list[str]) -> bytes:
    """A minimal one-page PDF with real text in it, written by hand."""
    stream = (
        "BT /F1 11 Tf 50 780 Td 14 TL "
        + " ".join(f"({line.replace('(', '').replace(')', '')}) Tj T*" for line in lines)
        + " ET"
    )
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out


_BODY = (
    "Engineer with nine years across test automation, measurement systems and supplier "
    "quality, owning specifications end to end."
)


def test_a_word_cv_keeps_its_headings_and_bullets():
    content = _docx(
        [
            ("title", "Ines Faller"),
            ("h1", "Experience"),
            ("h2", "Test lead, Bosch"),
            ("bullet", "Built the end-of-line test bench for 40 product variants"),
            ("p", _BODY),
            ("h1", "Skills"),
            ("p", "Python, statistical process control, root-cause analysis."),
        ]
    )
    text = extract_cv_text("cv.docx", content)

    assert text.startswith("# Ines Faller")
    assert "## Experience" in text and "### Test lead, Bosch" in text
    assert "- Built the end-of-line test bench" in text


def test_a_pdf_cv_gets_its_section_headings_back():
    text = extract_cv_text(
        "cv.pdf",
        _pdf(
            ["Ines Faller", "EXPERIENCE", _BODY[:60], _BODY[60:], "Skills", _BODY[:60], _BODY[60:]]
        ),
    )

    assert "Ines Faller" in text
    assert "## Experience" in text and "## Skills" in text


def test_a_pdf_with_no_text_is_refused_with_a_reason():
    with pytest.raises(ExtractionError, match="scanned"):
        extract_cv_text("scan.pdf", _pdf([]))


def test_an_unsupported_file_type_is_refused():
    with pytest.raises(ExtractionError, match="unsupported"):
        extract_cv_text("cv.pages", b"whatever")


def test_a_word_cv_uploads_through_the_api(client, fake_embedder):
    content = _docx([("title", "Ines Faller"), ("h1", "Summary"), ("p", _BODY), ("p", _BODY)])
    response = client.post(
        "/api/resumes",
        json={
            "profile": "devops",
            "filename": "Ines Faller CV.docx",
            "contentBase64": base64.b64encode(content).decode(),
        },
    )
    assert response.status_code == 201, response.text

    rows = client.get("/api/resumes").json()
    devops = next(row for row in rows if row["profile"] == "devops")
    assert devops["isYours"] and devops["label"] == "Ines Faller"


def test_a_broken_upload_is_a_clear_400(client, fake_embedder):
    response = client.post(
        "/api/resumes",
        json={"profile": "devops", "filename": "cv.pdf", "contentBase64": "not base64!"},
    )
    assert response.status_code == 400
