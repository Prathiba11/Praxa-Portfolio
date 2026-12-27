"""The documentation may not quote a number the code no longer produces.

`docs/README.md` says that when a document and the code disagree, the code
wins. This is what makes that rule cost something to break: a document that
states a count, or an index that lists the documents, is read against the
repository on every push. A number that drifts fails here, with the file and
the expected value named, instead of being found by a reviewer.

Only numbers that are the same on every machine are checked. The size of the
index with the owner's real CVs in it is not - CI never sees a real CV - so the
documents quote it as a dated measurement rather than as a fact this test could
hold them to.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from career_copilot.core.types import DocType
from career_copilot.rag.chunkers import chunk_documents
from career_copilot.rag.loaders import load_all

BACKEND = Path(__file__).resolve().parents[2]
REPO = BACKEND.parent
DOCS = REPO / "docs"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_shared_library_is_the_size_the_register_says(tmp_path):
    """W11 quotes the guides and domain notes: identical on every clone."""
    documents = [
        doc
        for doc in load_all(kb_dir=BACKEND / "kb", resume_dir=tmp_path)
        if doc.doc_type is not DocType.RESUME
    ]
    chunks = chunk_documents(documents)

    register = _read(DOCS / "weaknesses.md")

    assert f"{len(documents)} shared documents" in register, (
        f"docs/weaknesses.md (W11) should say {len(documents)} shared documents"
    )
    assert f"{len(chunks)} chunks" in register, (
        f"docs/weaknesses.md (W11) should say {len(chunks)} chunks"
    )


def test_the_evaluation_names_the_size_of_its_golden_set():
    golden = json.loads(_read(BACKEND / "tests" / "eval" / "golden_set.json"))
    count = len(golden["questions"])

    assert f"{count} questions" in _read(DOCS / "evaluation.md"), (
        f"docs/evaluation.md should say the golden set has {count} questions"
    )


def test_the_brief_counts_the_knowledge_base_files():
    count = len(list((BACKEND / "kb").rglob("*.md")))

    assert f"{count} Markdown files in `kb/`" in _read(REPO / "CLAUDE.md"), (
        f"CLAUDE.md should say {count} Markdown files in `kb/`"
    )


_LINK = re.compile(r"\]\(([^)#\s]+)\)")


def test_every_document_is_in_the_index():
    """A document nobody can find from the index is a document nobody reads."""
    index = _read(DOCS / "README.md")
    linked = set(_LINK.findall(index))

    documents = {path.name for path in DOCS.iterdir() if path.is_file()} - {"README.md"}
    missing = sorted(documents - linked)
    assert not missing, f"in docs/ but not linked from docs/README.md: {missing}"


def test_every_link_in_the_index_points_at_a_file():
    index = _read(DOCS / "README.md")

    dead = sorted(target for target in _LINK.findall(index) if not (DOCS / target).exists())
    assert not dead, f"docs/README.md links to files that do not exist: {dead}"


def test_every_authority_in_the_precedence_table_exists():
    """The table that says which file wins is no use if it names a file that
    has been moved or deleted."""
    index = _read(DOCS / "README.md")
    section = index.split("## When a document and the code disagree", 1)[1].split("\n## ", 1)[0]
    paths = re.findall(r"`((?:backend|frontend|\.github)/[^`]+)`", section)

    assert paths, "the precedence table names no files - has it been renamed?"
    gone = sorted(path for path in paths if not (REPO / path).exists())
    assert not gone, f"docs/README.md names authorities that do not exist: {gone}"


_TEST_REFERENCE = re.compile(r"tests/([A-Za-z0-9_/]+\.py)(?:::([A-Za-z0-9_]+))?")


def test_every_test_a_document_cites_exists():
    """The defect register and the threat table name the test that proves each
    claim. A renamed test leaves the claim pointing at nothing - which is how
    `security.md` came to cite a memory test that had been renamed a week
    earlier."""
    cited = {
        match.groups()
        for path in [REPO / "README.md", REPO / "CLAUDE.md", *sorted(DOCS.glob("*.md"))]
        for match in _TEST_REFERENCE.finditer(_read(path))
    }

    broken = []
    for file_name, test_name in sorted(cited, key=lambda pair: (pair[0], pair[1] or "")):
        test_file = BACKEND / "tests" / file_name
        if not test_file.exists():
            broken.append(f"tests/{file_name}")
        elif test_name and not re.search(rf"def {test_name}\b", _read(test_file)):
            broken.append(f"tests/{file_name}::{test_name}")
    assert not broken, f"documents cite tests that do not exist: {broken}"


def test_the_client_names_every_expert_pack_as_the_server_does():
    """`frontend/src/lib/packs.ts` mirrors `core/packs.py`; a new pack must reach both."""
    from career_copilot.core.packs import PACKS

    client = _read(REPO / "frontend" / "src" / "lib" / "packs.ts")
    missing = [
        f"{item.profile}: {item.label!r}"
        for item in PACKS
        if f'{item.profile}: "{item.label}"' not in client
    ]
    assert not missing, f"frontend/src/lib/packs.ts disagrees with core/packs.py: {missing}"


def test_every_expert_pack_has_its_notes_and_its_vocabulary():
    """A pack is notes in kb/domain, words to sort postings by, and interview topics."""
    from career_copilot.core.types import Profile
    from career_copilot.interview.questions import _PROFILE_TOPICS
    from career_copilot.jobs.base import _PROFILE_TERMS

    for profile in Profile:
        if profile is Profile.GENERAL:
            continue
        notes = list((BACKEND / "kb" / "domain" / str(profile)).glob("*.md"))
        assert len(notes) >= 4, f"{profile} has {len(notes)} notes in kb/domain"
        assert _PROFILE_TERMS.get(profile), f"{profile} has no job-sorting vocabulary"
        assert _PROFILE_TOPICS.get(profile), f"{profile} has no interview topics"
