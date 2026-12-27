"""The labelling script carries on where it stopped, and never overwrites your answers."""

from __future__ import annotations

import contextlib
import csv
import json
import sys
from types import SimpleNamespace

import pytest

from career_copilot.core.errors import AllowanceExceededError
from career_copilot.jobs.base import JobPosting
from scripts import build_classifier_data as script


def _posting(n: int) -> JobPosting:
    return JobPosting(
        source="arbeitnow",
        title=f"Job {n}",
        company="ACME",
        location="Stuttgart",
        url=f"https://example.com/{n}",
        description=f"Posting number {n}. " * 20,
    )


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run main() in tmp_path with fake boards and a fake labeller."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(script, "acting_as", lambda owner: contextlib.nullcontext())
    monkeypatch.setattr(script, "owner_for_script", lambda email: "owner")
    monkeypatch.setattr(script, "use_session", lambda session: contextlib.nullcontext())
    monkeypatch.setattr(script, "session_totals", lambda session: SimpleNamespace(cost_usd=0.0))
    monkeypatch.setattr(script, "configure_logging", lambda **kwargs: None)

    def go(postings, allow, *flags):
        calls = {"n": 0}

        def label(posting, model):
            calls["n"] += 1
            if calls["n"] > allow:
                raise AllowanceExceededError("allowance used up in the test")
            return "devops"

        monkeypatch.setattr(script, "_collect", lambda limit: postings)
        monkeypatch.setattr(script, "_label", label)
        monkeypatch.setattr(sys, "argv", ["build_classifier_data.py", *flags])
        assert script.main() == 0
        rows = [json.loads(line) for line in script.LABELLED.read_text("utf-8").splitlines()]
        return rows, calls["n"]

    return go


def test_a_second_run_labels_only_what_the_first_did_not(run):
    postings = [_posting(n) for n in range(5)]
    first, _ = run(postings, allow=3)
    assert [row["id"] for row in first] == ["p0001", "p0002", "p0003"]

    # The boards return them in another order the next day; nothing is relabelled.
    second, calls = run(list(reversed(postings)), allow=99)
    assert calls == 2
    assert len(second) == 5
    assert len({row["id"] for row in second}) == 5
    assert len({row["title"] for row in second}) == 5


def test_fresh_starts_over(run):
    postings = [_posting(n) for n in range(3)]
    run(postings, allow=99)
    rows, calls = run(postings, 99, "--fresh")
    assert calls == 3
    assert [row["id"] for row in rows] == ["p0001", "p0002", "p0003"]


def test_your_spot_check_answers_are_never_overwritten(run):
    postings = [_posting(n) for n in range(4)]
    run(postings[:2], allow=99)
    with script.SPOTCHECK.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    rows[1][4] = "embedded"
    with script.SPOTCHECK.open("w", encoding="utf-8-sig", newline="") as handle:
        csv.writer(handle).writerows(rows)
    before = script.SPOTCHECK.read_bytes()

    run(postings, allow=99)
    assert script.SPOTCHECK.read_bytes() == before


def test_an_untouched_spot_check_is_redrawn_from_all_the_labels(run):
    postings = [_posting(n) for n in range(3)]
    run(postings[:1], allow=99)
    run(postings, allow=99)
    with script.SPOTCHECK.open(encoding="utf-8-sig", newline="") as handle:
        assert len(list(csv.DictReader(handle))) == 3
