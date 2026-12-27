"""The counting behind the parameter evaluation (capstone case 7).

The report's sentences are only as good as the rules that score each reply,
so these pin the rules down, and check that the dataset survives a round trip
through CSV - `--report-only` rebuilds everything from that file.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from career_copilot.core.errors import LLMError
from career_copilot.interview.questions import SYSTEM_PROMPT as QUESTION_PROMPT
from career_copilot.rag.pipeline import SYSTEM_PROMPT as ANSWER_PROMPT
from career_copilot.rag.pipeline import Source
from career_copilot.tools.documents import CV_SYSTEM_PROMPT
from scripts import evaluate_parameters as ep

POSTING = {
    "id": "platform",
    "title": "Senior Platform Engineer",
    "company": "Veltrano Systems",
    "location": "Stuttgart",
    "text": "We need Kubernetes, Terraform and on-call experience for a fleet platform.",
}


def _run(**overrides) -> ep.Run:
    values = {
        "task": "answer",
        "item_id": "golden-1",
        "input": "a question",
        "sweep": "temperature",
        "config": "temperature=0.0",
        "model": "openai/gpt-4o-mini",
        "temperature": 0.0,
        "max_tokens": 1500,
        "effort": "",
        "repeat": 1,
        "output": "Use kubectl describe [1].",
        "finish_reason": "stop",
        "truncated": False,
        "empty": False,
        "words": 4,
        "prompt_tokens": 100,
        "completion_tokens": 10,
        "reasoning_tokens": 0,
        "cost_usd": 0.0001,
        "seconds": 1.2,
    }
    values.update(overrides)
    return ep.Run(**values)


# ------------------------------------------------------------------ scoring


def test_a_number_from_neither_source_is_invented():
    cv = "Cut deploy time by 40% at Bosch (2019-2023)."
    posting = "5 years of Kubernetes."
    draft = "Cut deploy time by 40% at Bosch (2019-2023). Led 12 engineers over 5 years."
    assert ep.invented_numbers(draft, cv, posting) == ["12"]


def test_a_decimal_comma_matches_a_decimal_point():
    assert ep.invented_numbers("uptime 99,9 %", "uptime 99.9%") == []


def test_a_citation_counts_only_when_it_points_at_an_expected_document():
    sources = [
        {"index": 1, "source": "ats_guide.md"},
        {"index": 2, "source": "kubernetes_and_containers.md"},
    ]
    expected = ["kubernetes_and_containers.md"]
    assert ep.cites_expected("Check the exit code [2].", sources, expected)
    assert not ep.cites_expected("Check the exit code [1].", sources, expected)
    assert not ep.cites_expected("Check the exit code.", sources, expected)


def test_citations_to_passages_never_supplied_are_counted():
    assert ep.bad_citations("See [1], [3] and [7].", supplied=3) == 1
    assert ep.bad_citations("See [0].", supplied=3) == 1
    assert ep.bad_citations("No citations.", supplied=3) == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Tell me about an outage you led?", True),
        ('"Tell me about an outage you led?"', True),
        ("Great. Tell me about an outage?", True),
        ("What broke? And how did you fix it?", False),
        ("Describe an outage you led.", False),
    ],
)
def test_one_question_means_one_question_mark_at_the_end(text, expected):
    assert ep.one_question(text) is expected


def test_a_question_is_grounded_when_it_shares_two_posting_words():
    assert ep.grounded("How did you run Kubernetes on-call for a platform?", POSTING["text"])
    assert not ep.grounded("Tell me about your favourite project?", POSTING["text"])


def test_similarity_is_one_for_identical_texts_and_lower_for_different_ones():
    assert ep.similarity(["kubernetes restart loop", "kubernetes restart loop"]) == 1.0
    assert ep.similarity(["kubernetes restart loop", "terraform state drift"]) == 0.0
    assert 0.0 < ep.similarity(["kubernetes restart loop", "kubernetes memory loop"]) < 1.0


def test_similarity_ignores_empty_replies():
    assert ep.similarity(["", ""]) == 0.0
    assert ep.similarity(["kubernetes restart", "", "kubernetes restart"]) == 1.0


# ------------------------------------------------------------------ configurations


def test_the_grid_moves_one_setting_at_a_time():
    grid = ep.configs(reasoning=True)
    assert len(grid) == len(ep.TEMPERATURES) + len(ep.MAX_TOKENS) + len(ep.EFFORTS)
    for config in grid:
        moved = [
            name
            for name, value in (
                ("temperature", config.temperature),
                ("max_tokens", config.max_tokens if config.sweep == "max_tokens" else None),
                ("effort", config.effort),
            )
            if value is not None
        ]
        assert len(moved) == 1


def test_the_reasoning_sweep_is_left_out_without_a_reasoning_model():
    assert all(config.sweep != "reasoning" for config in ep.configs(reasoning=False))


def test_the_reasoning_sweep_gets_room_to_think():
    reasoning = [config for config in ep.configs(reasoning=True) if config.sweep == "reasoning"]
    assert all(config.max_tokens == ep.REASONING_MAX_TOKENS for config in reasoning)


# ------------------------------------------------------------------ inputs


def _source(index: int, name: str) -> Source:
    return Source(
        index=index,
        citation=name,
        source=name,
        section=None,
        score=1.0,
        found_by=["dense"],
        text=f"text of {name}",
    )


def test_an_accounts_own_cv_never_reaches_the_saved_inputs():
    sources = [_source(1, "devops.md"), _source(2, "ats_guide.md"), _source(3, "star.md")]
    kept = ep.keep_library(sources, library={"ats_guide.md", "star.md"})
    assert [item["source"] for item in kept] == ["ats_guide.md", "star.md"]
    assert [item["index"] for item in kept] == [1, 2]


def test_the_library_names_leave_out_every_cv():
    names = ep._library_names()
    assert names
    assert not any(path.name in names for path in ep.SAMPLES.glob("*.md"))


def test_each_task_sends_its_production_prompt():
    answer = ep.Item(
        task="answer",
        item_id="golden-1",
        label="q",
        payload={
            "question": "my container keeps dying",
            "expected": ["kubernetes_and_containers.md"],
            "sources": [
                {
                    "index": 1,
                    "citation": "k8s.md",
                    "source": "k8s.md",
                    "section": None,
                    "text": "OOMKilled",
                }
            ],
        },
    )
    tailor = ep.Item(
        task="tailor", item_id="x", label="x", payload={"cv": "My CV", "posting": POSTING}
    )
    question = ep.Item(task="question", item_id="x", label="x", payload={"posting": POSTING})

    sent = ep.messages_for(answer)
    assert sent[0]["content"] == ANSWER_PROMPT
    assert "OOMKilled" in sent[1]["content"]
    assert sent[1]["content"].endswith("Question: my container keeps dying")
    assert ep.messages_for(tailor)[0]["content"] == CV_SYSTEM_PROMPT
    asked = ep.messages_for(question)
    assert asked[0]["content"] == QUESTION_PROMPT
    assert "Senior Platform Engineer" in asked[1]["content"]


# ------------------------------------------------------------------ calls


def _fake_chat(content: str, finish: str = "stop", reasoning: int = 0):
    def fake(messages, **kwargs):
        fake.kwargs = kwargs
        return SimpleNamespace(
            content=content,
            finish_reason=finish,
            prompt_tokens=50,
            completion_tokens=20,
            reasoning_tokens=reasoning,
            cost_usd=0.0002,
        )

    return fake


def _question_item() -> ep.Item:
    return ep.Item(task="question", item_id="platform", label="x", payload={"posting": POSTING})


def test_a_reply_cut_at_the_limit_is_marked_truncated(monkeypatch):
    monkeypatch.setattr(ep, "chat", _fake_chat("Tell me about", finish="length"))
    monkeypatch.setattr(
        ep, "get_settings", lambda: SimpleNamespace(temperature=0.2, max_tokens=1500)
    )
    run = ep.call(_question_item(), ep.Config("max_tokens", max_tokens=150), 1, "m")
    assert run.truncated
    assert run.max_tokens == 150
    assert run.temperature == 0.2


def test_the_reasoning_sweep_sends_its_effort(monkeypatch):
    fake = _fake_chat("Why?", reasoning=512)
    monkeypatch.setattr(ep, "chat", fake)
    monkeypatch.setattr(
        ep, "get_settings", lambda: SimpleNamespace(temperature=0.2, max_tokens=1500)
    )
    config = ep.Config("reasoning", max_tokens=ep.REASONING_MAX_TOKENS, effort="high")
    run = ep.call(_question_item(), config, 1, "openai/gpt-5-mini")
    assert fake.kwargs["reasoning_effort"] == "high"
    assert fake.kwargs["max_tokens"] == ep.REASONING_MAX_TOKENS
    assert run.reasoning_tokens == 512
    assert run.temperature is None


def test_a_failed_call_is_recorded_not_raised(monkeypatch):
    def broken(messages, **kwargs):
        raise LLMError("upstream error: HTTP 502")

    monkeypatch.setattr(ep, "chat", broken)
    monkeypatch.setattr(
        ep, "get_settings", lambda: SimpleNamespace(temperature=0.2, max_tokens=1500)
    )
    run = ep.call(_question_item(), ep.Config("temperature", temperature=0.7), 2, "m")
    assert run.error.startswith("LLMError")
    assert run.empty


def test_scoring_a_question_needs_no_model():
    run = _run(task="question", output="How did you run Kubernetes on-call for the platform?")
    ep.score(run, _question_item(), critic=None)
    assert run.one_question
    assert run.grounded


# ------------------------------------------------------------------ summary and report


def _sample_runs() -> list[ep.Run]:
    runs = []
    for config, temperature, outputs in (
        ("temperature=0.0", 0.0, ["kubectl describe pod [1]"] * 3),
        ("temperature=1.3", 1.3, ["kubectl describe [1]", "check logs [2]", "memory limit [9]"]),
    ):
        for repeat, output in enumerate(outputs, start=1):
            run = _run(config=config, temperature=temperature, repeat=repeat, output=output)
            run.cites_expected = "[1]" in output
            run.bad_citations = ep.bad_citations(output, supplied=3)
            runs.append(run)
    runs.append(
        _run(
            sweep="max_tokens",
            config="max_tokens=150",
            max_tokens=150,
            truncated=True,
            output="kubectl",
            cites_expected=False,
            bad_citations=0,
        )
    )
    return runs


def test_repeats_at_temperature_zero_agree_more():
    runs = _sample_runs()
    ep.fill_similarity(runs)
    rows = {row.config: row for row in ep.summarise(runs)}
    assert rows["temperature=0.0"].similarity == 1.0
    assert rows["temperature=1.3"].similarity < rows["temperature=0.0"].similarity
    assert rows["temperature=0.0"].quality == 1.0
    assert rows["temperature=1.3"].second == pytest.approx(0.333, abs=0.001)
    assert rows["max_tokens=150"].truncated == 1.0


def test_the_report_states_what_the_table_shows():
    runs = _sample_runs()
    ep.fill_similarity(runs)
    text = ep.report(ep.summarise(runs), {"date": "2026-10-08", "items": 1, "repeats": 3})
    assert "## answer" in text
    assert "| temperature=0.0 |" in text
    assert "max_tokens=150 cut off 100% of replies" in text
    assert "## Limits" in text


def test_the_dataset_survives_a_round_trip_through_csv(tmp_path):
    runs = _sample_runs()
    ep.fill_similarity(runs)
    path = tmp_path / "runs.csv"
    ep.write_csv(path, runs)
    again = ep.read_runs(path)
    assert again == runs


def _summary(
    config: str,
    quality: float,
    truncated: float = 0.0,
    cost: float = 0.001,
    second: float | None = None,
) -> ep.Summary:
    return ep.Summary(
        task="tailor",
        sweep="max_tokens",
        config=config,
        model="m",
        runs=3,
        failed=0,
        truncated=truncated,
        empty=0.0,
        words=100.0,
        similarity=0.5,
        cost_usd=cost,
        seconds=1.0,
        reasoning_tokens=0.0,
        quality=quality,
        second=second,
    )


def test_a_setting_that_cuts_replies_off_cannot_be_best():
    rows = [
        _summary("max_tokens=150", 0.0, truncated=1.0),
        _summary("max_tokens=1500", 2.0),
        _summary("max_tokens=800", 1.0),
    ]
    best, tie = ep._best(rows, higher=False, second_higher=False)
    assert best is not None
    assert best.config == "max_tokens=800"
    assert not tie


def test_equal_scores_are_reported_as_a_tie():
    rows = [_summary("max_tokens=800", 1.0), _summary("max_tokens=1500", 1.0, cost=0.002)]
    best, tie = ep._best(rows, higher=False, second_higher=False)
    assert tie
    assert best is not None
    assert best.config == "max_tokens=800"


def test_a_tie_on_the_headline_is_broken_by_the_second_score():
    rows = [
        _summary("temperature=0.0", 0.0, second=0.33, cost=0.002),
        _summary("temperature=1.0", 0.0, second=0.92, cost=0.001),
    ]
    best, tie = ep._best(rows, higher=False, second_higher=False)
    assert best is not None
    assert best.config == "temperature=0.0"
    assert not tie
