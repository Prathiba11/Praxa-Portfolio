"""The trained job classifier inside the app: loading it, and who decides.

A tiny hand-built network stands in for a trained one, so these check the
mechanics - the saved file, the switch-off cases, and the policy "network
first when sure, keyword rule otherwise" - without the transformer.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from career_copilot.core.config import get_settings
from career_copilot.core.types import Profile
from career_copilot.jobs import network
from career_copilot.jobs.base import classify_by_rules, classify_profile
from career_copilot.jobs.network import NONE, Guess, decide

CLASSES = ("devops", "embedded", NONE)


def _save(path: Path, *, enabled: bool = True, embed_model: str | None = None) -> Path:
    # Two inputs, two hidden units, three classes: input [1, 0] -> devops,
    # input [0, 1] -> embedded, input [0, 0] -> evenly unsure.
    np.savez(
        path,
        w1=np.eye(2, dtype=np.float32) * 4,
        b1=np.zeros(2, dtype=np.float32),
        w2=np.asarray([[3, 0, 0], [0, 3, 0]], dtype=np.float32),
        b2=np.zeros(3, dtype=np.float32),
        classes=np.asarray(CLASSES),
        threshold=np.float32(0.8),
        embed_model=np.asarray(embed_model or get_settings().embed_model),
        enabled=np.asarray(enabled),
        trained_at=np.asarray("2026-10-05T00:00:00+00:00"),
    )
    return path


@pytest.fixture(autouse=True)
def _fresh(isolated_settings):
    network.load.cache_clear()
    yield
    network.load.cache_clear()


def test_a_saved_network_loads_and_guesses(tmp_path):
    net = network.load(_save(tmp_path / "net.npz"))
    assert net is not None

    sure = net.guess(np.asarray([1, 0], dtype=np.float32))
    unsure = net.guess(np.asarray([0, 0], dtype=np.float32))

    assert (sure.label, sure.confident) == ("devops", True)
    assert unsure.confident is False


@pytest.mark.parametrize(
    "case",
    ["missing", "switched off", "other embedding model"],
)
def test_there_is_no_network_to_use_in_these_cases(tmp_path, case):
    path = tmp_path / "net.npz"
    if case == "switched off":
        _save(path, enabled=False)
    elif case == "other embedding model":
        _save(path, embed_model="some/other-model")
    assert network.load(path) is None


def test_an_unreadable_file_means_no_network_not_a_crash(tmp_path):
    path = tmp_path / "net.npz"
    path.write_bytes(b"not a numpy file")
    assert network.load(path) is None


@pytest.mark.parametrize(
    ("rule", "guess", "expected"),
    [
        ("devops", None, "devops"),  # no network: the rule decides
        (None, Guess("embedded", 0.9, True), "embedded"),  # sure network beats an unsure rule
        ("devops", Guess("embedded", 0.9, True), "embedded"),  # sure network beats the rule
        ("devops", Guess("embedded", 0.5, False), "devops"),  # unsure network: the rule decides
        ("devops", Guess(NONE, 0.95, True), None),  # sure "none" means no pack
        (None, Guess(NONE, 0.4, False), None),
    ],
)
def test_network_first_when_sure_rule_otherwise(rule, guess, expected):
    assert decide(rule, guess) == expected


def test_the_app_uses_the_network_when_switched_on(monkeypatch):
    monkeypatch.setenv("CC_JOB_CLASSIFIER", "network")
    get_settings.cache_clear()
    title, body = "Platform engineer", "Kubernetes and Terraform, on-call."
    assert classify_by_rules(title, body) is not Profile.EMBEDDED

    with patch.object(network, "predict", return_value=Guess("embedded", 0.99, True)):
        assert classify_profile(title, body) is Profile.EMBEDDED
    with patch.object(network, "predict", return_value=Guess("embedded", 0.3, False)):
        assert classify_profile(title, body) == classify_by_rules(title, body)
    with patch.object(network, "predict", return_value=None):
        assert classify_profile(title, body) == classify_by_rules(title, body)


def test_with_the_rules_setting_the_network_is_never_asked(monkeypatch):
    monkeypatch.setenv("CC_JOB_CLASSIFIER", "rules")
    get_settings.cache_clear()
    with patch.object(network, "predict", side_effect=AssertionError("asked")):
        classify_profile("DevOps engineer", "Kubernetes.")


def test_a_network_label_that_is_not_a_pack_falls_back_to_the_rule(monkeypatch):
    monkeypatch.setenv("CC_JOB_CLASSIFIER", "network")
    get_settings.cache_clear()
    with patch.object(network, "predict", return_value=Guess("astronaut", 0.99, True)):
        assert classify_profile(
            "DevOps engineer", "Kubernetes and Terraform."
        ) == classify_by_rules("DevOps engineer", "Kubernetes and Terraform.")


def test_html_escaped_twice_still_becomes_plain_text():
    # Seen in a real posting while labelling: "&lt;p&gt;" arrived as "<p>" in the text.
    from career_copilot.jobs.base import html_to_text

    text = html_to_text(
        "&lt;p&gt;Associate Director&lt;/p&gt; &lt;p&gt;&lt;strong&gt;About&lt;/strong&gt;&lt;/p&gt;"
    )
    assert "<" not in text
    assert "Associate Director" in text
    assert "About" in text


def test_a_less_than_sign_in_plain_text_is_kept():
    from career_copilot.jobs.base import html_to_text

    assert "salary < 60k" in html_to_text("<p>salary &lt; 60k</p>")
