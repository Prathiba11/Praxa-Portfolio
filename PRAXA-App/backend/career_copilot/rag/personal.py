"""Search over the signed-in user's own CVs.

The knowledge base has two halves since accounts arrived:

- **The shared library** - career guides and domain notes, the same for
  everyone - stays in the Chroma index (`rag.store`), built once by
  `scripts/ingest.py`.
- **Each account's CVs** live in the database (`storage.resumes`), as whole
  documents and as passages with their vectors, owned by that account like
  every other row - filtered by the session, and by row-level security on
  Supabase.

`hybrid_search` asks both and fuses the answers. This module is the second
half: it reads the current account's passages, ranks them by meaning (cosine
against the query vector) and by words (BM25), and hands back the same shape
the shared index does.

**Why exact search in memory.** One person's CVs are tens of passages. Scoring
all of them against a query is a few microseconds of arithmetic; an
approximate-nearest-neighbour index is the right tool at millions of rows and
pure overhead at forty. It also means the vectors need no database extension,
so SQLite (local work, the tests) and Supabase run identical code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from rank_bm25 import BM25Plus

from career_copilot.core.logging import get_logger
from career_copilot.core.types import DocType, Profile
from career_copilot.rag import store as store_module
from career_copilot.rag.chunkers import chunk_document
from career_copilot.rag.loaders import RawDocument
from career_copilot.storage import resumes as resumes_repo
from career_copilot.storage.models import Resume

__all__ = ["PersonalCorpus", "index_resume", "load_corpus", "source_name"]

log = get_logger(__name__)

Hit = tuple[str, str, dict[str, Any]]


def source_name(resume: Resume) -> str:
    """What a citation calls this CV: `devops.md`, or the shelf slug for General."""
    return f"{resume.slug}.md"


def _pack(vector: Any) -> bytes:
    return np.asarray(vector, dtype=np.float32).tobytes()


def index_resume(resume: Resume) -> int:
    """Chunk and embed one CV, replacing its previous passages. Returns the count."""
    document = RawDocument(
        text=resume.text,
        doc_type=DocType.RESUME,
        profile=Profile(resume.profile),
        source=source_name(resume),
        source_path=f"account:{resume.id}",
    )
    chunks = chunk_document(document)
    embedder = store_module.get_embedder()
    vectors = embedder.embed_documents([chunk.text for chunk in chunks]) if chunks else []
    rows = [
        (chunk.chunk_index, chunk.text, chunk.section, _pack(vector), embedder.model_name)
        for chunk, vector in zip(chunks, vectors, strict=True)
    ]
    stored = resumes_repo.replace_chunks(resume.id, rows)
    log.info("cv indexed", extra={"resume_id": resume.id, "passages": stored})
    return stored


def _matches(metadata: dict[str, Any], where: dict[str, Any] | None) -> bool:
    """The same Chroma-style filter the shared index applies."""
    from career_copilot.rag.retrieve import _matches as shared_matches

    return shared_matches(metadata, where)


@dataclass
class PersonalCorpus:
    """The current account's CV passages, loaded once per search."""

    docs: list[Hit] = field(default_factory=list)
    vectors: np.ndarray | None = None
    _bm25: BM25Plus | None = None
    _tokens: list[set[str]] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.docs)

    def _allowed(self, where: dict[str, Any] | None) -> list[int]:
        return [i for i, (_, _, meta) in enumerate(self.docs) if _matches(meta, where)]

    def dense(self, query: str, *, k: int, where: dict[str, Any] | None = None) -> list[Hit]:
        """Passages closest in meaning to `query`, best first."""
        allowed = self._allowed(where)
        if not allowed or self.vectors is None:
            return []
        query_vector = np.asarray(store_module.get_embedder().embed_query(query), dtype=np.float32)
        candidates = self.vectors[allowed]
        norms = np.linalg.norm(candidates, axis=1) * (np.linalg.norm(query_vector) or 1.0)
        scores = candidates @ query_vector / np.where(norms == 0, 1.0, norms)
        order = np.argsort(-scores)[:k]
        return [self.docs[allowed[int(i)]] for i in order]

    def lexical(self, query: str, *, k: int, where: dict[str, Any] | None = None) -> list[Hit]:
        """Passages sharing the most words with `query`, best first; none if no word matches.

        BM25+ rather than the shared index's BM25 Okapi. Okapi's word weight
        is log((N - n + 0.5) / (n + 0.5)), which on a corpus this small is zero
        or less for a word in half the passages - with two passages, a word in
        one of them counts for nothing. BM25+ keeps every weight positive. It
        also scores passages with no matching word above zero, so a passage
        must contain at least one of the query's words to be returned at all.
        """
        from career_copilot.rag.retrieve import tokenize

        allowed = self._allowed(where)
        if not allowed:
            return []
        if self._bm25 is None:
            corpus = [tokenize(text) for _, text, _ in self.docs]
            self._bm25 = BM25Plus(corpus)
            self._tokens = [set(tokens) for tokens in corpus]
        words = tokenize(query)
        scores = self._bm25.get_scores(words)
        matching = [i for i in allowed if self._tokens[i].intersection(words)]
        ranked = sorted(matching, key=lambda i: -float(scores[i]))
        return [self.docs[i] for i in ranked[:k]]


def load_corpus() -> PersonalCorpus:
    """The current account's passages and vectors.

    A passage embedded by a different model than the one configured now is
    not comparable with today's query vectors, so its CV is re-embedded first
    - once, after a model change, and then never again.
    """
    rows = resumes_repo.all_chunks()
    if not rows:
        # No CVs: nothing to compare, and no reason to load the embedder.
        return PersonalCorpus()
    model = store_module.get_embedder().model_name
    stale = {resume.id: resume for chunk, resume in rows if chunk.embedding_model != model}
    if stale:
        log.info("re-embedding CVs made by another model", extra={"cvs": len(stale)})
        for resume in stale.values():
            index_resume(resume)
        rows = resumes_repo.all_chunks()

    docs: list[Hit] = []
    vectors: list[np.ndarray] = []
    for chunk, resume in rows:
        metadata: dict[str, Any] = {
            "doc_type": str(DocType.RESUME),
            "source": source_name(resume),
            "chunk_index": chunk.chunk_index,
            "profile": resume.profile,
        }
        if chunk.section:
            metadata["section"] = chunk.section
        docs.append((f"cv:{resume.id}:{chunk.chunk_index}", chunk.text, metadata))
        vectors.append(np.frombuffer(chunk.embedding, dtype=np.float32))
    return PersonalCorpus(docs=docs, vectors=np.vstack(vectors) if vectors else None)
