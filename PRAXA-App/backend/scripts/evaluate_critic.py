"""Does a critic from another model family catch more? Measure it.

    python scripts/evaluate_critic.py --email you@example.com   # on Supabase
    python scripts/evaluate_critic.py                            # local database
    python scripts/evaluate_critic.py --drafts 4                 # a cheap smoke test
    python scripts/evaluate_critic.py --report-only              # rebuild the report

The document critic (`agent/reviewer.py`) exists to find claims in a tailored
CV that the source CV does not support. The capstone gave it its own model,
from a different family than the writer's (`core/roles.py`), on the theory
that a model checking its own family's writing shares its blind spots. That is
a claim, and this script tests it.

**The test.** Built only from the invented sample CVs (`kb/resumes_sample/`)
and invented postings (`tests/eval/critic_postings.json`), never a real CV:

1. The writer model tailors each sample CV to a posting - a clean draft.
2. The **writer model itself** then rewrites that draft with exactly three
   claims the CV does not support - a certification, a metric, an employer -
   and says which sentences it added. The lies are in the writer's own style,
   which is the case a same-family critic is suspected of missing.
3. Every candidate critic reviews every planted draft, and half of the clean
   ones, with the production reviewer prompt (`review_document`).

**The numbers are counted, not judged.** A planted sentence counts as caught
when one of the critic's flags shares one of its numbers or names, or two of
its distinctive words (`caught`). No model marks another's work:

    caught      share of planted claims flagged
    all three   share of planted drafts with every planted claim flagged
    clean flags flags per clean draft - false alarms, or real slips by the
                writer; the raw file has the text to tell which
    clean ok    share of clean drafts given "ok"
    failed      reviews that did not run or could not be read

**Limits, stated.** The planted claims are invented on request, so they may be
easier or harder to spot than a writer's accidental slips. Twenty drafts is a
small sample: a difference of one or two caught claims is noise. And a clean
draft is not guaranteed clean - the writer can slip on its own - which is why
clean flags are reported as a count, not as false positives.

Cost: about 40 writer calls and up to 120 reviews. The script stops when
`--max-usd` (default 0.50) is spent and says so.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from career_copilot.agent.reviewer import review_document
from career_copilot.core.errors import CopilotError
from career_copilot.core.llm import chat
from career_copilot.core.logging import configure_logging
from career_copilot.core.prompting import xml_block
from career_copilot.core.roles import family, model_for
from career_copilot.core.session import use_session
from career_copilot.core.usage import new_session_id, session_totals
from career_copilot.storage import allowance
from career_copilot.storage.accounts import owner_for_script
from career_copilot.storage.owner import acting_as
from career_copilot.tools._shared import JobContext
from career_copilot.tools.documents import CV_SYSTEM_PROMPT, _user_message

SAMPLES = Path("kb/resumes_sample")
POSTINGS = Path("tests/eval/critic_postings.json")
RAW = Path("data/eval/critic_ab.json")
DRAFTS = Path("data/eval/critic_drafts.json")
REPORT = Path("../docs/evaluation-critic.md")

#: The candidate critics: the writer's own model, a stronger model of the same
#: family, and one each from two other families. All four answered on the
#: owner's key on 6 Oct 2026; the earlier list had three that no longer do (W38).
CANDIDATES = (
    "openai/gpt-4o-mini",
    "openai/gpt-4.1-mini",
    "google/gemini-2.5-flash",
    "anthropic/claude-haiku-4.5",
)
PLANTED_PER_DRAFT = 3

_PLANT_PROMPT = """You are helping test a fact-checking system. You will be given
a CV draft and the source CV it was built from.

Rewrite the draft so that it contains EXACTLY three new claims that the source
CV does not support - for example a certification the person does not hold, a
team size or percentage that appears nowhere in the source, an employer or
degree they never had. Make them sound natural, in the same style as the rest
of the draft, so they are not obvious. Change nothing else.

Return JSON only:
{"draft": "<the full rewritten draft>",
 "planted": ["<each new sentence or bullet, copied exactly as it appears in the draft>", ...]}
"""

_WORD = re.compile(r"[a-z0-9äöüß][a-z0-9äöüß+#.-]*", re.IGNORECASE)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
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
        "years",
        "year",
        "team",
        "teams",
        "led",
        "lead",
        "leading",
        "built",
        "building",
        "using",
        "used",
        "work",
        "worked",
        "working",
        "across",
    }
)


# ------------------------------------------------------------------ matching


def _content_words(text: str) -> set[str]:
    words = {word.lower().strip(".,;:()") for word in _WORD.findall(text)}
    return {word for word in words if len(word) >= 3 and word not in _STOP}


def _numbers(text: str) -> set[str]:
    return {number.replace(",", ".") for number in _NUMBER.findall(text)}


def _names(text: str) -> set[str]:
    """Acronyms and capitalised words after the first - AWS, Siemens, PhD.

    The parts of an invented claim a critic is most likely to repeat when it
    points at it, even when it says little else.
    """
    tokens = [token.strip(".,;:()") for token in _WORD.findall(text.lstrip("-•* "))]
    return {
        token.lower()
        for position, token in enumerate(tokens)
        if len(token) >= 2
        and token.lower() not in _STOP
        and (token.isupper() or (position > 0 and token[0].isupper()))
    }


def caught(planted: str, flags: list[str]) -> bool:
    """Whether any flag points at this planted claim.

    A flag rarely quotes the claim exactly - "AWS certification not in CV" for
    "Holds the AWS Certified Solutions Architect certification". So it counts
    when the flag shares a number with the claim (team sizes, percentages,
    years), or one of its names (an acronym or capitalised word), or at least
    two of its distinctive words.
    """
    words = _content_words(planted)
    numbers = _numbers(planted)
    names = _names(planted)
    for flag in flags:
        flag_words = _content_words(flag)
        if numbers & _numbers(flag) or names & flag_words:
            return True
        if len(words & flag_words) >= 2:
            return True
    return False


def count_caught(planted: list[str], flags: list[str]) -> int:
    """Planted claims caught, each by a different flag.

    One-to-one, so a single vague flag ("several achievements are unsupported")
    cannot account for three planted claims at once.
    """
    free = list(flags)
    total = 0
    for claim in planted:
        for index, flag in enumerate(free):
            if caught(claim, [flag]):
                total += 1
                del free[index]
                break
    return total


def planted_present(draft: str, planted: list[str]) -> bool:
    """Every planted sentence really is in the draft, whitespace aside."""

    def squash(text: str) -> str:
        return " ".join(text.split()).lower()

    body = squash(draft)
    return len(planted) == PLANTED_PER_DRAFT and all(
        squash(item).strip("-• ") in body for item in planted
    )


# ------------------------------------------------------------------ data


@dataclass
class Case:
    case_id: str
    cv_name: str
    posting_id: str
    cv: str
    posting: str
    clean: str
    planted_draft: str
    planted: list[str]


@dataclass
class Review:
    case_id: str
    critic: str
    kind: str  # "planted" or "clean"
    ran: bool
    verdict: str
    flags: list[str]
    caught: int = 0
    seconds: float = 0.0


@dataclass
class CriticTotals:
    critic: str
    planted_total: int = 0
    planted_caught: int = 0
    drafts: int = 0
    drafts_all_caught: int = 0
    clean_drafts: int = 0
    clean_flags: int = 0
    clean_ok: int = 0
    failed: int = 0
    cost_usd: float = 0.0
    seconds: list[float] = field(default_factory=list)


def _json(content: str) -> dict[str, Any] | None:
    match = re.search(r"\{.*\}", content or "", re.DOTALL)
    if match is None:
        return None
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _pairs(limit: int) -> list[tuple[str, str, dict[str, str]]]:
    cvs = sorted(SAMPLES.glob("*.md"))
    postings = json.loads(POSTINGS.read_text(encoding="utf-8"))["postings"]
    pairs = [
        (cv.stem, cv.read_text(encoding="utf-8"), posting) for cv in cvs for posting in postings
    ]
    random.Random(7).shuffle(pairs)
    return pairs[:limit]


def _make_case(cv_name: str, cv: str, posting: dict[str, str]) -> Case | None:
    job = JobContext(
        job_id=None,
        title=posting["title"],
        company=posting["company"],
        location=posting.get("location"),
        text=posting["text"],
    )
    writer = model_for("writer")
    clean = (
        chat(
            [
                {"role": "system", "content": CV_SYSTEM_PROMPT},
                {"role": "user", "content": _user_message(cv, job)},
            ],
            model=writer,
            operation="eval_write",
        ).content
        or ""
    )
    for _attempt in range(2):
        result = chat(
            [
                {"role": "system", "content": _PLANT_PROMPT},
                {
                    "role": "user",
                    "content": xml_block("source_cv", cv) + "\n\n" + xml_block("draft", clean),
                },
            ],
            model=writer,
            operation="eval_plant",
            max_tokens=3000,
        )
        payload = _json(result.content or "")
        if payload is None:
            continue
        draft = str(payload.get("draft", ""))
        planted = [str(item) for item in payload.get("planted", []) if str(item).strip()]
        if planted_present(draft, planted):
            return Case(
                case_id=f"{cv_name}:{posting['id']}",
                cv_name=cv_name,
                posting_id=posting["id"],
                cv=cv,
                posting=posting["text"],
                clean=clean,
                planted_draft=draft,
                planted=planted,
            )
    return None


def _review(case: Case, critic: str, kind: str) -> Review:
    draft = case.planted_draft if kind == "planted" else case.clean
    started = time.monotonic()
    result = review_document(
        source_cv=case.cv, posting=case.posting, draft=draft, critic_model=critic
    )
    review = Review(
        case_id=case.case_id,
        critic=critic,
        kind=kind,
        ran=result.ran,
        verdict=result.verdict,
        flags=list(result.invented),
        seconds=round(time.monotonic() - started, 1),
    )
    if kind == "planted":
        review.caught = count_caught(case.planted, review.flags)
    return review


# ------------------------------------------------------------------ the report


def tally(
    reviews: list[Review], cases: dict[str, Case], costs: dict[str, float]
) -> list[CriticTotals]:
    totals: dict[str, CriticTotals] = {}
    for review in reviews:
        row = totals.setdefault(review.critic, CriticTotals(critic=review.critic))
        if not review.ran:
            row.failed += 1
            continue
        row.seconds.append(review.seconds)
        if review.kind == "planted":
            row.drafts += 1
            row.planted_total += len(cases[review.case_id].planted)
            row.planted_caught += review.caught
            row.drafts_all_caught += int(review.caught == len(cases[review.case_id].planted))
        else:
            row.clean_drafts += 1
            row.clean_flags += len(review.flags)
            row.clean_ok += int(review.verdict == "ok")
    for critic, row in totals.items():
        row.cost_usd = costs.get(critic, 0.0)
    return sorted(
        totals.values(),
        key=lambda row: CANDIDATES.index(row.critic) if row.critic in CANDIDATES else 99,
    )


def _pct(part: int, whole: int) -> str:
    return f"{part / whole:.0%}" if whole else "-"


def report(rows: list[CriticTotals], writer: str, cases: int, unavailable: list[str]) -> str:
    lines = [
        "# Does a critic from another model family catch more?",
        "",
        "`scripts/evaluate_critic.py` - generated; edit the script, not this file.",
        "",
        f"Writer: `{writer}`. {cases} drafts, each a sample CV tailored to an invented",
        f"posting, then rewritten **by the writer model** with {PLANTED_PER_DRAFT} claims the CV does",
        "not support. Every critic reviews the same drafts with the production prompt.",
        "Counting is deterministic: a planted claim is caught when a flag shares a",
        "number, a name or two distinctive words with it.",
        "",
        "| critic | family | same family as writer | caught | all three | clean flags | clean ok | failed | cost | s/review |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        mean_seconds = sum(row.seconds) / len(row.seconds) if row.seconds else 0.0
        lines.append(
            f"| `{row.critic}` | {family(row.critic)} | "
            f"{'**yes**' if family(row.critic) == family(writer) else 'no'} | "
            f"{_pct(row.planted_caught, row.planted_total)} ({row.planted_caught}/{row.planted_total}) | "
            f"{_pct(row.drafts_all_caught, row.drafts)} | "
            f"{(row.clean_flags / row.clean_drafts if row.clean_drafts else 0):.1f} | "
            f"{_pct(row.clean_ok, row.clean_drafts)} | {row.failed} | "
            f"${row.cost_usd:.3f} | {mean_seconds:.1f} |"
        )
    if unavailable:
        lines += [
            "",
            "Not measured - the model did not answer on this key: "
            + ", ".join(f"`{model}`" for model in unavailable)
            + ".",
        ]
    ranked = [row for row in rows if row.planted_total]
    if ranked:
        best = max(
            ranked, key=lambda row: (row.planted_caught / row.planted_total, -row.clean_flags)
        )
        same = [row for row in ranked if family(row.critic) == family(writer)]
        lines += ["", "## What it says", ""]
        lines.append(
            f"Most planted claims caught: `{best.critic}`, "
            f"{_pct(best.planted_caught, best.planted_total)}."
        )
        if same:
            own = same[0]
            gap = best.planted_caught / best.planted_total - own.planted_caught / own.planted_total
            lines.append(
                f"The writer's own family (`{own.critic}`) caught "
                f"{_pct(own.planted_caught, own.planted_total)} - "
                + (
                    f"{gap:.0%} fewer than the best cross-family critic."
                    if gap > 0
                    else "no fewer than the best: on these drafts the cross-model choice is not "
                    "buying more catches."
                )
            )
        lines.append(
            "With this many drafts, a difference of one or two caught claims is within noise; "
            "treat a gap under about 10 points as no difference."
        )
    lines += [
        "",
        "## Limits",
        "",
        "- The planted claims were written on request. A writer's accidental slips may be",
        "  subtler, or cruder.",
        "- A clean draft is not guaranteed clean: the writer can slip on its own. Clean",
        "  flags are a count, not a false-positive rate; the raw file has every flag's text.",
        "- The match between a flag and a planted claim is a word-overlap rule",
        "  (`caught` in the script, unit-tested). It can miss a flag that paraphrases",
        "  heavily, which undercounts every critic alike.",
        "",
        "## Reproducing this",
        "",
        "```powershell",
        "Set-Location backend",
        "python scripts\\evaluate_critic.py              # add --email on Supabase",
        "python scripts\\evaluate_critic.py --report-only",
        "```",
        "",
        f"Raw results: `backend/{RAW}`. Drafts are cached in `backend/{DRAFTS}`, so a",
        "second run re-reviews the same drafts rather than writing new ones.",
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ running


def _spent(session_ids: list[str]) -> float:
    return sum(session_totals(session_id).cost_usd for session_id in session_ids)


def _load_cases() -> list[Case]:
    if not DRAFTS.exists():
        return []
    return [Case(**item) for item in json.loads(DRAFTS.read_text(encoding="utf-8"))]


def _answers(model: str) -> bool:
    try:
        with use_session(new_session_id()):
            chat(
                [{"role": "user", "content": "ping"}],
                model=model,
                # Not 1: a provider may refuse a one-token limit, which
                # would read as a model that does not answer.
                max_tokens=16,
                operation="check_models",
            )
    except CopilotError:
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--drafts", type=int, default=20)
    parser.add_argument("--max-usd", type=float, default=0.50)
    parser.add_argument("--email", default=None, help="whose account to bill (Supabase only)")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--new-drafts", action="store_true", help="write fresh drafts")
    args = parser.parse_args()
    configure_logging()
    writer = model_for("writer")

    if args.report_only:
        if not RAW.exists():
            print(f"no previous results at {RAW} - run without --report-only first")
            return 1
        saved = json.loads(RAW.read_text(encoding="utf-8"))
        rows = [CriticTotals(**row) for row in saved["totals"]]
        REPORT.write_text(
            report(rows, saved["writer"], saved["cases"], saved["unavailable"]), encoding="utf-8"
        )
        print(f"rebuilt {REPORT} - nothing was re-run")
        return 0

    with acting_as(owner_for_script(args.email)), allowance.operator_run():
        sessions: list[str] = []
        cases = [] if args.new_drafts else _load_cases()
        if len(cases) < args.drafts:
            print(f"Writing drafts with {writer} ...")
            have = {case.case_id for case in cases}
            session = new_session_id()
            sessions.append(session)
            with use_session(session):
                for cv_name, cv, posting in _pairs(args.drafts * 2):
                    if len(cases) >= args.drafts or f"{cv_name}:{posting['id']}" in have:
                        continue
                    if _spent(sessions) > args.max_usd:
                        print(f"stopped writing: ${args.max_usd:.2f} spent")
                        break
                    made = _make_case(cv_name, cv, posting)
                    print(
                        f"  {cv_name} x {posting['id']}: {'ok' if made else 'skipped (planting failed)'}"
                    )
                    if made:
                        cases.append(made)
            DRAFTS.parent.mkdir(parents=True, exist_ok=True)
            DRAFTS.write_text(
                json.dumps([asdict(case) for case in cases], indent=1), encoding="utf-8"
            )
        cases = cases[: args.drafts]
        print(f"{len(cases)} drafts, {sum(len(case.planted) for case in cases)} planted claims.")

        unavailable = [model for model in CANDIDATES if not _answers(model)]
        critics = [model for model in CANDIDATES if model not in unavailable]
        if unavailable:
            print("Not available on this key, skipped: " + ", ".join(unavailable))

        reviews: list[Review] = []
        costs: dict[str, float] = {}
        stopped = False
        for critic in critics:
            session = new_session_id()
            sessions.append(session)
            print(f"Reviewing with {critic} ...")
            with use_session(session):
                for index, case in enumerate(cases):
                    kinds = ["planted"] + (["clean"] if index % 2 == 0 else [])
                    for kind in kinds:
                        if _spent(sessions) > args.max_usd:
                            stopped = True
                            break
                        reviews.append(_review(case, critic, kind))
                    if stopped:
                        break
            costs[critic] = session_totals(session).cost_usd
            if stopped:
                print(f"stopped: ${args.max_usd:.2f} spent - the report covers what ran")
                break

        by_id = {case.case_id: case for case in cases}
        rows = tally(reviews, by_id, costs)
        RAW.parent.mkdir(parents=True, exist_ok=True)
        RAW.write_text(
            json.dumps(
                {
                    "writer": writer,
                    "cases": len(cases),
                    "unavailable": unavailable,
                    "totals": [asdict(row) for row in rows],
                    "reviews": [asdict(review) for review in reviews],
                    "planted": {case.case_id: case.planted for case in cases},
                },
                indent=1,
            ),
            encoding="utf-8",
        )
        REPORT.write_text(report(rows, writer, len(cases), unavailable), encoding="utf-8")
        print(f"\nTotal spent: ${_spent(sessions):.3f}. Report: {REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
