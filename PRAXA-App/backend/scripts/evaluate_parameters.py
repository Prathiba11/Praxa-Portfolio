"""What do temperature, max tokens and reasoning effort do to PRAXA's output?

    python scripts/evaluate_parameters.py --email you@example.com   # on Supabase
    python scripts/evaluate_parameters.py                            # local database
    python scripts/evaluate_parameters.py --items 1 --repeats 2      # a cheap smoke test
    python scripts/evaluate_parameters.py --report-only              # rebuild the report

Capstone case 7 (LLM performance tuning). Every call in the application sets
its sampling by hand - 0.0 for the grader, 0.2 for answers, 1,500 tokens for a
document - and those numbers were reasoned, never measured. This script
measures them.

**Three tasks, each the production prompt, unchanged:**

    answer     summarise retrieved evidence into a cited answer
               (`rag.pipeline.SYSTEM_PROMPT`, golden-set questions)
    tailor     rewrite a CV for a posting - long text generation where
               invention is the failure (`tools.documents.CV_SYSTEM_PROMPT`,
               invented sample CVs and invented postings)
    question   write the next interview question - the creative one
               (`interview.questions`, the same invented postings)

**Three sweeps, one setting moved at a time** (everything else at the
production value, so a difference belongs to that one setting):

    temperature   0.0, 0.2, 0.7, 1.0, 1.3       on the task's production model
    max_tokens    150, 400, 800, 1500            on the task's production model
    reasoning     effort low, medium, high       on a reasoning model, 4,000 tokens

Every configuration runs each item `--repeats` times (default 3), because the
thing temperature changes is how much two runs of the same prompt differ, and
one run cannot show that.

**The scores are counted, not judged by a model marking its own work:**

    truncated        the reply stopped at the token limit (finish_reason "length")
    empty            no visible text came back at all
    cites_expected   answer: cites a passage from the document the golden set
                     says the question needs
    bad_citations    answer: cites a number that was never supplied
    invented_numbers tailor: numbers in the CV draft that appear in neither the
                     source CV nor the posting - the cheapest invention to count
    critic_flags     tailor: claims the production critic (a fixed model, a
                     different family from the writer) says the CV does not
                     support. A model, but the same one for every setting.
    one_question     question: exactly one question mark, at the end
    grounded         question: shares two or more distinctive words with the posting
    similarity       how alike the repeats are (word overlap, 1.0 = identical)

Nothing personal goes in: the CVs are the invented samples in
`kb/resumes_sample/`, and retrieved passages from an account's own CVs are
dropped before anything is saved.

Output, all generated:

    data/eval/parameters/runs.csv     one row per call - settings, input, output, scores
    data/eval/parameters/summary.csv  one row per task and configuration
    data/eval/parameters/items.json   the inputs, so a re-run uses the same ones
    ../docs/evaluation-parameters.md  the findings

Cost: about 500 calls, mostly GPT-4o mini, plus the reasoning sweep. Roughly
$1-3; the script stops at `--max-usd` (default 3.00) and says so.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, fields
from itertools import combinations
from pathlib import Path
from typing import Any

from career_copilot.agent.reviewer import review_document
from career_copilot.core.config import get_settings
from career_copilot.core.errors import CopilotError
from career_copilot.core.llm import ChatMessage, chat
from career_copilot.core.logging import configure_logging
from career_copilot.core.roles import model_for
from career_copilot.core.session import use_session
from career_copilot.core.usage import new_session_id, session_totals
from career_copilot.interview.personas import Difficulty, get_persona
from career_copilot.interview.questions import _question_messages
from career_copilot.rag.pipeline import SYSTEM_PROMPT as ANSWER_PROMPT
from career_copilot.rag.pipeline import Source, _build_context, retrieve_context
from career_copilot.rag.warmup import warm_models
from career_copilot.storage import allowance
from career_copilot.storage.accounts import owner_for_script
from career_copilot.storage.owner import acting_as
from career_copilot.tools._shared import JobContext
from career_copilot.tools.documents import CV_SYSTEM_PROMPT, _user_message

GOLDEN_SET = Path("tests/eval/golden_set.json")
SAMPLES = Path("kb/resumes_sample")
POSTINGS = Path("tests/eval/critic_postings.json")
KB = Path("kb")
OUT = Path("data/eval/parameters")
RUNS = OUT / "runs.csv"
SUMMARY = OUT / "summary.csv"
ITEMS = OUT / "items.json"
REPORT = Path("../docs/evaluation-parameters.md")

TASKS = ("answer", "tailor", "question")
TEMPERATURES = (0.0, 0.2, 0.7, 1.0, 1.3)
MAX_TOKENS = (150, 400, 800, 1500)
EFFORTS = ("low", "medium", "high")
#: Reasoning spends tokens before the answer, out of the same limit - so the
#: reasoning sweep gets room, or "high" would be measured as "cut off".
REASONING_MAX_TOKENS = 4000
#: Tried in order; the first that answers on this key runs the reasoning sweep.
REASONING_CANDIDATES = ("openai/gpt-5-mini", "openai/o4-mini", "google/gemini-2.5-flash")

_WORD = re.compile(r"[a-zäöüß0-9][a-zäöüß0-9+#-]*", re.IGNORECASE)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_CITATION = re.compile(r"\[(\d+)\]")
_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "have",
        "has",
        "had",
        "into",
        "over",
        "than",
        "also",
        "their",
        "they",
        "were",
        "was",
        "are",
        "been",
        "being",
        "which",
        "while",
        "where",
        "when",
        "what",
        "your",
        "you",
        "about",
        "would",
        "could",
        "should",
        "will",
        "can",
        "how",
        "why",
        "who",
        "our",
        "its",
        "it's",
        "not",
        "but",
        "all",
        "any",
        "one",
        "more",
        "most",
        "such",
        "some",
        "them",
        "then",
        "there",
        "these",
        "those",
        "very",
        "just",
        "like",
    }
)


# ------------------------------------------------------------------ configurations


@dataclass(frozen=True)
class Config:
    """One setting of the knobs. `None` means the task's production value."""

    sweep: str  # "temperature", "max_tokens" or "reasoning"
    temperature: float | None = None
    max_tokens: int | None = None
    effort: str | None = None

    @property
    def label(self) -> str:
        if self.sweep == "temperature":
            return f"temperature={self.temperature}"
        if self.sweep == "max_tokens":
            return f"max_tokens={self.max_tokens}"
        return f"effort={self.effort}"


def configs(reasoning: bool) -> list[Config]:
    """Every configuration, one setting moved at a time."""
    grid = [Config("temperature", temperature=value) for value in TEMPERATURES]
    grid += [Config("max_tokens", max_tokens=value) for value in MAX_TOKENS]
    if reasoning:
        grid += [
            Config("reasoning", max_tokens=REASONING_MAX_TOKENS, effort=value) for value in EFFORTS
        ]
    return grid


# ------------------------------------------------------------------ scoring


def content_words(text: str) -> set[str]:
    return {
        word.lower() for word in _WORD.findall(text) if len(word) >= 3 and word.lower() not in _STOP
    }


def numbers(text: str) -> set[str]:
    """Numbers as written, with a decimal comma read as a point. Years count too."""
    return {value.replace(",", ".").rstrip(".") for value in _NUMBER.findall(text)}


def invented_numbers(draft: str, *sources: str) -> list[str]:
    """Numbers in the draft that none of the sources contains."""
    known: set[str] = set()
    for source in sources:
        known |= numbers(source)
    return sorted(numbers(draft) - known)


def citations(answer: str) -> list[int]:
    return [int(value) for value in _CITATION.findall(answer)]


def cites_expected(answer: str, sources: list[dict[str, Any]], expected: list[str]) -> bool:
    """Whether any cited passage comes from a document the golden set expects."""
    by_index = {source["index"]: source["source"] for source in sources}
    wanted = {name.lower() for name in expected}
    return any(by_index.get(number, "").lower() in wanted for number in citations(answer))


def bad_citations(answer: str, supplied: int) -> int:
    """Citations to passage numbers that were never supplied."""
    return sum(1 for number in citations(answer) if not 1 <= number <= supplied)


def one_question(text: str) -> bool:
    stripped = text.strip().strip('"')
    return stripped.count("?") == 1 and stripped.endswith("?")


def grounded(text: str, material: str) -> bool:
    return len(content_words(text) & content_words(material)) >= 2


def similarity(texts: Iterable[str]) -> float:
    """Mean word overlap (Jaccard) over every pair of texts; 1.0 = identical.

    Empty texts are left out - an empty reply is counted as `empty`, and two
    empties agreeing with each other is not consistency.
    """
    sets = [content_words(text) for text in texts if text.strip()]
    pairs = list(combinations(sets, 2))
    if not pairs:
        return 0.0
    scores = [len(a & b) / len(a | b) if a | b else 1.0 for a, b in pairs]
    return round(sum(scores) / len(scores), 3)


# ------------------------------------------------------------------ data


@dataclass
class Item:
    """One input, the same for every configuration."""

    task: str
    item_id: str
    label: str  # what the CSV shows as the input
    payload: dict[str, Any]


@dataclass
class Run:
    """One call: the settings, the input, the output and its scores."""

    task: str
    item_id: str
    input: str
    sweep: str
    config: str
    model: str
    temperature: float | None
    max_tokens: int
    effort: str
    repeat: int
    output: str
    finish_reason: str
    truncated: bool
    empty: bool
    words: int
    prompt_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    cost_usd: float
    seconds: float
    cites_expected: bool | None = None
    bad_citations: int | None = None
    invented_numbers: int | None = None
    critic_flags: int | None = None
    one_question: bool | None = None
    grounded: bool | None = None
    similarity: float | None = None
    error: str = ""


RUN_COLUMNS = [item.name for item in fields(Run)]


@dataclass
class Summary:
    """One task x configuration, averaged over its items and repeats."""

    task: str
    sweep: str
    config: str
    model: str
    runs: int
    failed: int
    truncated: float
    empty: float
    words: float
    similarity: float
    cost_usd: float
    seconds: float
    reasoning_tokens: float
    quality: float | None  # the task's headline score, see `QUALITY`
    second: float | None  # the task's second score, see `QUALITY`


#: The headline and second score per task, and which way is better.
QUALITY: dict[str, tuple[str, str, str]] = {
    "answer": ("cites_expected", "bad_citations", "higher is better / lower is better"),
    "tailor": ("invented_numbers", "critic_flags", "lower is better / lower is better"),
    "question": ("one_question", "grounded", "higher is better / higher is better"),
}


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 3) if values else 0.0


def _score(run: Run, name: str) -> float | None:
    value = getattr(run, name)
    if value is None:
        return None
    return float(value)


def summarise(runs: list[Run]) -> list[Summary]:
    groups: dict[tuple[str, str], list[Run]] = {}
    for run in runs:
        groups.setdefault((run.task, run.config), []).append(run)
    rows = []
    for (task, config), group in groups.items():
        ok = [run for run in group if not run.error]
        first, second, _direction = QUALITY[task]
        firsts = [score for run in ok if (score := _score(run, first)) is not None]
        seconds = [score for run in ok if (score := _score(run, second)) is not None]
        rows.append(
            Summary(
                task=task,
                sweep=group[0].sweep,
                config=config,
                model=group[0].model,
                runs=len(group),
                failed=len(group) - len(ok),
                truncated=_mean([float(run.truncated) for run in ok]),
                empty=_mean([float(run.empty) for run in ok]),
                words=round(_mean([float(run.words) for run in ok]), 1),
                similarity=_mean([run.similarity or 0.0 for run in ok]),
                cost_usd=round(sum(run.cost_usd for run in ok), 5),
                seconds=round(_mean([run.seconds for run in ok]), 2),
                reasoning_tokens=round(_mean([float(run.reasoning_tokens) for run in ok]), 1),
                quality=_mean(firsts) if firsts else None,
                second=_mean(seconds) if seconds else None,
            )
        )
    order = {name: position for position, name in enumerate(TASKS)}
    sweeps = {"temperature": 0, "max_tokens": 1, "reasoning": 2}
    return sorted(
        rows,
        key=lambda row: (order.get(row.task, 9), sweeps.get(row.sweep, 9), _config_key(row.config)),
    )


def _config_key(config: str) -> float:
    value = config.split("=", 1)[-1]
    try:
        return float(value)
    except ValueError:
        return float(EFFORTS.index(value)) if value in EFFORTS else 99.0


def fill_similarity(runs: list[Run]) -> None:
    """Give every run the similarity of its group of repeats."""
    groups: dict[tuple[str, str, str], list[Run]] = {}
    for run in runs:
        if not run.error:
            groups.setdefault((run.task, run.item_id, run.config), []).append(run)
    for group in groups.values():
        value = similarity(run.output for run in group)
        for run in group:
            run.similarity = value


# ------------------------------------------------------------------ the report


def _fmt(value: float | None, percent: bool) -> str:
    if value is None:
        return "-"
    return f"{value:.0%}" if percent else f"{value:.2f}"


_PERCENT = {"cites_expected", "one_question", "grounded"}


def _best(rows: list[Summary], higher: bool, second_higher: bool) -> tuple[Summary | None, bool]:
    """The setting with the best headline score, and whether it is a tie.

    Only settings whose replies all came back whole compete: a reply cut off at
    the token limit has fewer chances to be wrong, and "best" must not mean
    "said least". A tie on the headline score is broken by the second score,
    then by cost. It is reported as a tie only when every setting is level on
    both scores.
    """
    whole = [
        row
        for row in rows
        if row.quality is not None and row.failed == 0 and row.truncated == 0 and row.empty == 0
    ]
    if not whole:
        return None, False
    sign = 1.0 if higher else -1.0
    second_sign = 1.0 if second_higher else -1.0

    def rank(row: Summary) -> tuple[float, float]:
        second = -1e9 if row.second is None else second_sign * row.second
        return sign * (row.quality or 0.0), second

    top = max(rank(row) for row in whole)
    leaders = [row for row in whole if rank(row) == top]
    best = min(leaders, key=lambda row: row.cost_usd)
    return best, len(leaders) == len(whole) and len(whole) > 1


def findings(rows: list[Summary]) -> list[str]:
    """Plain sentences the numbers support. Only what the table shows."""
    lines: list[str] = []
    for task in TASKS:
        mine = [row for row in rows if row.task == task]
        if not mine:
            continue
        first, second, direction = QUALITY[task]
        higher = direction.startswith("higher")
        second_higher = direction.endswith("higher is better")
        temps = [row for row in mine if row.sweep == "temperature"]
        caps = [row for row in mine if row.sweep == "max_tokens"]
        effort = [row for row in mine if row.sweep == "reasoning"]
        if len(temps) >= 2:
            low, high = temps[0], temps[-1]
            lines.append(
                f"- **{task}, temperature:** repeats agree {low.similarity:.2f} at "
                f"{low.config} and {high.similarity:.2f} at {high.config} (1.0 = identical). "
                f"`{first}` goes from {_fmt(low.quality, first in _PERCENT)} to "
                f"{_fmt(high.quality, first in _PERCENT)}, `{second}` from "
                f"{_fmt(low.second, second in _PERCENT)} to "
                f"{_fmt(high.second, second in _PERCENT)}."
            )
        if caps:
            cut = [row for row in caps if row.truncated > 0]
            if cut:
                worst = max(cut, key=lambda row: row.truncated)
                lines.append(
                    f"- **{task}, max tokens:** {worst.config} cut off {worst.truncated:.0%} of "
                    f"replies; "
                    + (
                        "every limit from "
                        + min(
                            (row for row in caps if row.truncated == 0),
                            key=lambda row: _config_key(row.config),
                        ).config.split("=")[1]
                        + " up finished in full."
                        if any(row.truncated == 0 for row in caps)
                        else "no limit tried finished every reply."
                    )
                )
            else:
                lines.append(f"- **{task}, max tokens:** no limit tried cut a reply off.")
        if effort:
            cheap, dear = effort[0], effort[-1]
            lines.append(
                f"- **{task}, reasoning effort:** {cheap.config} thought "
                f"{cheap.reasoning_tokens:.0f} tokens and took {cheap.seconds:.1f} s; "
                f"{dear.config} thought {dear.reasoning_tokens:.0f} and took "
                f"{dear.seconds:.1f} s. `{first}`: {_fmt(cheap.quality, first in _PERCENT)} vs "
                f"{_fmt(dear.quality, first in _PERCENT)}; cut off: {cheap.truncated:.0%} vs "
                f"{dear.truncated:.0%}; empty: {cheap.empty:.0%} vs {dear.empty:.0%}."
            )
        best, tie = _best(mine, higher, second_higher)
        if tie:
            lines.append(
                f"- **{task}, best on `{first}`:** no setting that finished its replies did "
                f"better than another ({_fmt(best.quality if best else None, first in _PERCENT)} "
                "for all)."
            )
        elif best is not None:
            lines.append(
                f"- **{task}, best on `{first}`, then `{second}`,** among settings that "
                f"finished every reply: {best.config} ({_fmt(best.quality, first in _PERCENT)}, "
                f"{_fmt(best.second, second in _PERCENT)})."
            )
    return lines


def report(rows: list[Summary], meta: dict[str, Any]) -> str:
    lines = [
        "# What do temperature, max tokens and reasoning effort change?",
        "",
        "`scripts/evaluate_parameters.py` - generated; edit the script, not this file.",
        "Capstone case 7, LLM performance tuning.",
        "",
        f"Run {meta.get('date', '?')}. {meta.get('items', '?')} inputs per task, each configuration "
        f"repeated {meta.get('repeats', '?')} times, one setting moved at a time. "
        f"Production models: answer `{meta.get('answer_model', '?')}`, tailor "
        f"`{meta.get('writer_model', '?')}`, question `{meta.get('question_model', '?')}`. "
        f"Reasoning sweep: `{meta.get('reasoning_model') or 'not run - no reasoning model answered'}`. "
        f"Critic (fixed): `{meta.get('critic_model', '?')}`.",
        "",
        "Scores are counted, not judged by the model being tested. `similarity` is how alike",
        "the repeats are: 1.0 means the same prompt gave the same words every time.",
        "",
    ]
    names = {
        "answer": ("cites expected doc", "bad citations"),
        "tailor": ("invented numbers", "critic flags"),
        "question": ("one question", "grounded"),
    }
    for task in TASKS:
        mine = [row for row in rows if row.task == task]
        if not mine:
            continue
        first, second, direction = QUALITY[task]
        title_one, title_two = names[task]
        lines += [
            f"## {task}",
            "",
            f"`{first}` and `{second}`: {direction}.",
            "",
            f"| setting | model | {title_one} | {title_two} | similarity | cut off | empty "
            "| words | reasoning tokens | s/call | cost | failed |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for row in mine:
            lines.append(
                f"| {row.config} | `{row.model}` | {_fmt(row.quality, first in _PERCENT)} | "
                f"{_fmt(row.second, second in _PERCENT)} | {row.similarity:.2f} | "
                f"{row.truncated:.0%} | {row.empty:.0%} | {row.words:.0f} | "
                f"{row.reasoning_tokens:.0f} | {row.seconds:.1f} | ${row.cost_usd:.4f} | "
                f"{row.failed} |"
            )
        lines.append("")
    lines += ["## What the numbers say", "", *findings(rows)]
    lines += [
        "",
        "## Limits",
        "",
        "- Few inputs per task. A difference of one or two runs is noise; read the",
        "  direction, not the second decimal.",
        "- One setting moves at a time, so effects that only appear together (a high",
        "  temperature *and* a tight limit) are not measured.",
        "- `critic_flags` comes from a model. It is the same model for every setting,",
        "  so it compares settings fairly, but it can miss or invent a flag.",
        "- `invented_numbers` counts any number not in the CV or the posting, so a",
        '  harmless one (a date format, "24/7") counts too. It is a ceiling.',
        "- `similarity` is word overlap: two answers can say the same thing in different",
        "  words and score low.",
        "- The reasoning sweep is a different model from the other two sweeps, so",
        "  compare its rows with each other, not with the temperature rows.",
        "",
        "## Reproducing this",
        "",
        "```powershell",
        "Set-Location backend",
        "python scripts\\evaluate_parameters.py              # add --email on Supabase",
        "python scripts\\evaluate_parameters.py --report-only",
        "```",
        "",
        f"Every call, with its input, output and scores: `backend/{RUNS.as_posix()}`.",
        f"One row per task and setting: `backend/{SUMMARY.as_posix()}`.",
        f"The inputs, reused by a re-run: `backend/{ITEMS.as_posix()}`.",
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ files


def _cell(value: Any) -> Any:
    return "" if value is None else value


def write_csv(path: Path, rows: list[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    columns = [item.name for item in fields(rows[0])]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _cell(value) for key, value in asdict(row).items()})


def _parse(value: str, kind: str) -> Any:
    if value == "":
        return None
    if kind == "bool":
        return value == "True"
    if kind == "int":
        return int(value)
    if kind == "float":
        return float(value)
    return value


_RUN_KINDS = {
    "temperature": "float",
    "max_tokens": "int",
    "repeat": "int",
    "truncated": "bool",
    "empty": "bool",
    "words": "int",
    "prompt_tokens": "int",
    "completion_tokens": "int",
    "reasoning_tokens": "int",
    "cost_usd": "float",
    "seconds": "float",
    "cites_expected": "bool",
    "bad_citations": "int",
    "invented_numbers": "int",
    "critic_flags": "int",
    "one_question": "bool",
    "grounded": "bool",
    "similarity": "float",
}


def read_runs(path: Path) -> list[Run]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    runs = []
    for row in rows:
        values = {key: _parse(row[key], _RUN_KINDS.get(key, "str")) for key in RUN_COLUMNS}
        for text in ("output", "effort", "error", "finish_reason", "input"):
            values[text] = values[text] or ""
        runs.append(Run(**values))
    return runs


# ------------------------------------------------------------------ inputs


def _library_names() -> set[str]:
    """File names of the shared library - everything in `kb/` except CVs."""
    return {
        path.name for path in KB.rglob("*.md") if not any("resume" in part for part in path.parts)
    }


def keep_library(sources: list[Source], library: set[str]) -> list[dict[str, Any]]:
    """The retrieved passages that come from the shared library, renumbered.

    An account's own CVs are retrieved alongside the library, and they are
    personal data: they never go into a file this script writes.
    """
    kept = [source for source in sources if source.source in library]
    return [
        {
            "index": position,
            "citation": source.citation,
            "source": source.source,
            "section": source.section,
            "text": source.text,
        }
        for position, source in enumerate(kept, start=1)
    ]


def build_items(per_task: int) -> list[Item]:
    """Retrieve once, pick the CV/posting pairs once - then every setting shares them."""
    items: list[Item] = []
    questions = json.loads(GOLDEN_SET.read_text(encoding="utf-8"))["questions"]
    library = _library_names()
    for number, question in enumerate(questions):
        if sum(1 for item in items if item.task == "answer") >= per_task:
            break
        sources, _analysis, _plan, _count = retrieve_context(question["question"])
        passages = keep_library(sources, library)
        if not passages:
            continue
        items.append(
            Item(
                task="answer",
                item_id=f"golden-{number + 1}",
                label=question["question"],
                payload={
                    "question": question["question"],
                    "expected": question["expected"],
                    "sources": passages,
                },
            )
        )
    postings = json.loads(POSTINGS.read_text(encoding="utf-8"))["postings"]
    cvs = sorted(SAMPLES.glob("*.md"))
    pairs = [(cv, posting) for cv in cvs for posting in postings]
    random.Random(7).shuffle(pairs)
    for cv, posting in pairs[:per_task]:
        items.append(
            Item(
                task="tailor",
                item_id=f"{cv.stem}:{posting['id']}",
                label=f"{cv.stem} CV x {posting['title']}",
                payload={"cv": cv.read_text(encoding="utf-8"), "posting": posting},
            )
        )
    for posting in postings[:per_task]:
        items.append(
            Item(
                task="question",
                item_id=posting["id"],
                label=f"{posting['title']} at {posting['company']}",
                payload={"posting": posting},
            )
        )
    return items


def load_items() -> list[Item]:
    if not ITEMS.exists():
        return []
    return [Item(**item) for item in json.loads(ITEMS.read_text(encoding="utf-8"))]


# ------------------------------------------------------------------ calls


def messages_for(item: Item) -> list[ChatMessage]:
    """The production request for this input."""
    if item.task == "answer":
        sources = [
            Source(
                index=source["index"],
                citation=source["citation"],
                source=source["source"],
                section=source["section"],
                score=0.0,
                found_by=[],
                text=source["text"],
            )
            for source in item.payload["sources"]
        ]
        return [
            {"role": "system", "content": ANSWER_PROMPT},
            {
                "role": "user",
                "content": f"{_build_context(sources)}\n\nQuestion: {item.payload['question']}",
            },
        ]
    posting = item.payload["posting"]
    if item.task == "tailor":
        job = JobContext(
            job_id=None,
            title=posting["title"],
            company=posting["company"],
            location=posting.get("location"),
            text=posting["text"],
        )
        return [
            {"role": "system", "content": CV_SYSTEM_PROMPT},
            {"role": "user", "content": _user_message(item.payload["cv"], job)},
        ]
    return _question_messages(
        posting["title"],
        persona=get_persona("tech_lead"),
        difficulty=Difficulty.STANDARD,
        material=posting["text"],
    )


def production_model(task: str) -> str:
    return {
        "answer": model_for("answer"),
        "tailor": model_for("writer"),
        "question": model_for("interviewer"),
    }[task]


def score(run: Run, item: Item, critic: str | None) -> None:
    """Fill in the task's scores from the output. The critic is the only model call."""
    text = run.output
    if item.task == "answer":
        run.cites_expected = cites_expected(text, item.payload["sources"], item.payload["expected"])
        run.bad_citations = bad_citations(text, len(item.payload["sources"]))
    elif item.task == "tailor":
        posting = item.payload["posting"]["text"]
        run.invented_numbers = len(invented_numbers(text, item.payload["cv"], posting))
        if critic and text.strip():
            review = review_document(
                source_cv=item.payload["cv"], posting=posting, draft=text, critic_model=critic
            )
            run.critic_flags = len(review.invented) if review.ran else None
    else:
        run.one_question = one_question(text)
        run.grounded = grounded(text, item.payload["posting"]["text"])


def call(item: Item, config: Config, repeat: int, model: str) -> Run:
    settings = get_settings()
    temperature = settings.temperature if config.temperature is None else config.temperature
    max_tokens = config.max_tokens or settings.max_tokens
    started = time.monotonic()
    base: dict[str, Any] = {
        "task": item.task,
        "item_id": item.item_id,
        "input": item.label,
        "sweep": config.sweep,
        "config": config.label,
        "model": model,
        "temperature": None if config.effort else temperature,
        "max_tokens": max_tokens,
        "effort": config.effort or "",
        "repeat": repeat,
    }
    try:
        result = chat(
            messages_for(item),
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning_effort=config.effort,
            operation="eval_parameters",
        )
    except CopilotError as exc:
        return Run(
            **base,
            output="",
            finish_reason="error",
            truncated=False,
            empty=True,
            words=0,
            prompt_tokens=0,
            completion_tokens=0,
            reasoning_tokens=0,
            cost_usd=0.0,
            seconds=round(time.monotonic() - started, 2),
            error=f"{type(exc).__name__}: {exc}"[:200],
        )
    text = (result.content or "").strip()
    return Run(
        **base,
        output=text,
        finish_reason=result.finish_reason,
        truncated=result.finish_reason == "length",
        empty=not text,
        words=len(text.split()),
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        reasoning_tokens=result.reasoning_tokens,
        cost_usd=result.cost_usd or 0.0,
        seconds=round(time.monotonic() - started, 2),
    )


def _answers(model: str) -> bool:
    try:
        with use_session(new_session_id()):
            chat(
                [{"role": "user", "content": "ping"}],
                model=model,
                max_tokens=64,
                operation="check_models",
            )
    except CopilotError:
        return False
    return True


def _spent(sessions: list[str]) -> float:
    return sum(session_totals(session).cost_usd for session in sessions)


def _write_all(runs: list[Run], meta: dict[str, Any]) -> list[Summary]:
    fill_similarity(runs)
    rows = summarise(runs)
    write_csv(RUNS, runs)
    write_csv(SUMMARY, rows)
    (OUT / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    REPORT.write_text(report(rows, meta), encoding="utf-8")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--items", type=int, default=4, help="inputs per task (default 4)")
    parser.add_argument("--repeats", type=int, default=3, help="runs per setting (default 3)")
    parser.add_argument("--tasks", nargs="+", choices=TASKS, default=list(TASKS))
    parser.add_argument("--max-usd", type=float, default=3.00)
    parser.add_argument("--reasoning-model", default=None, help="skip the search, use this one")
    parser.add_argument("--no-critic", action="store_true", help="skip the critic on tailor")
    parser.add_argument("--new-items", action="store_true", help="retrieve and pick inputs again")
    parser.add_argument("--email", default=None, help="whose account to bill (Supabase only)")
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    configure_logging()

    if args.report_only:
        meta_path = OUT / "meta.json"
        if not RUNS.exists() or not meta_path.exists():
            print(f"no previous results at {RUNS} - run without --report-only first")
            return 1
        saved = read_runs(RUNS)
        _write_all(saved, json.loads(meta_path.read_text(encoding="utf-8")))
        print(f"rebuilt {REPORT} and {SUMMARY} from {len(saved)} saved calls - nothing was re-run")
        return 0

    with acting_as(owner_for_script(args.email)), allowance.operator_run():
        sessions: list[str] = []
        items = [] if args.new_items else load_items()
        if not items:
            print("Picking the inputs (retrieval runs once per golden question) ...")
            warm_models()
            session = new_session_id()
            sessions.append(session)
            with use_session(session):
                items = build_items(args.items)
            OUT.mkdir(parents=True, exist_ok=True)
            ITEMS.write_text(
                json.dumps([asdict(item) for item in items], indent=1), encoding="utf-8"
            )
        items = [item for item in items if item.task in args.tasks]
        per_task: dict[str, list[Item]] = {}
        for item in items:
            per_task.setdefault(item.task, []).append(item)
        items = [item for task in TASKS for item in per_task.get(task, [])[: args.items]]

        reasoning_model = args.reasoning_model
        if reasoning_model is None:
            reasoning_model = next((m for m in REASONING_CANDIDATES if _answers(m)), None)
        if reasoning_model is None:
            print("No reasoning model answered on this key - the reasoning sweep is skipped.")
        elif not _answers(reasoning_model):
            print(f"{reasoning_model} did not answer - the reasoning sweep is skipped.")
            reasoning_model = None
        critic = None if args.no_critic else model_for("critic")

        grid = configs(reasoning=reasoning_model is not None)
        total = len(items) * len(grid) * args.repeats
        reviews = sum(1 for item in items if item.task == "tailor") * len(grid) * args.repeats
        print(
            f"{len(items)} inputs x {len(grid)} settings x {args.repeats} repeats = {total} calls"
            + (f", plus up to {reviews} critic reviews" if critic else "")
        )

        runs: list[Run] = []
        stopped = False
        done = 0
        for config in grid:
            for item in items:
                model = reasoning_model if config.effort else production_model(item.task)
                session = new_session_id()
                sessions.append(session)
                with use_session(session):
                    for repeat in range(1, args.repeats + 1):
                        if _spent(sessions) > args.max_usd:
                            stopped = True
                            break
                        run = call(item, config, repeat, model or "")
                        if not run.error:
                            score(run, item, critic)
                        runs.append(run)
                        done += 1
                if stopped:
                    break
                print(f"  {done}/{total}  {config.label:<22} {item.task:<9} {item.item_id}")
            if stopped:
                print(f"stopped: ${args.max_usd:.2f} spent - the report covers what ran")
                break

        meta = {
            "date": time.strftime("%Y-%m-%d"),
            "items": args.items,
            "repeats": args.repeats,
            "answer_model": production_model("answer"),
            "writer_model": production_model("tailor"),
            "question_model": production_model("question"),
            "reasoning_model": reasoning_model,
            "critic_model": critic,
            "stopped_early": stopped,
            "spent_usd": round(_spent(sessions), 4),
        }
        _write_all(runs, meta)
        failed = sum(1 for run in runs if run.error)
        print(f"\n{len(runs)} calls, {failed} failed. Total spent: ${meta['spent_usd']:.3f}.")
        print(f"Dataset: {RUNS}\nSummary: {SUMMARY}\nReport:  {REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
