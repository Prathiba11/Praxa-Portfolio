"""Every chat answer is asked for in the same readable layout.

The chat renders Markdown, and answers used to arrive as plain paragraphs
because nothing asked for anything else. The layout rule lives in one place
(`core.prompting.ANSWER_LAYOUT`); these pin that both answer paths - the agent
loop in every mode, and the retrieval pipeline - actually send it.
"""

from __future__ import annotations

import pytest

from career_copilot.agent.loop import AgentMode, _system_prompt
from career_copilot.core.prompting import ANSWER_LAYOUT
from career_copilot.rag.pipeline import SYSTEM_PROMPT


@pytest.mark.parametrize("mode", list(AgentMode))
def test_every_agent_mode_asks_for_the_layout(mode):
    assert ANSWER_LAYOUT in _system_prompt(mode)


def test_the_retrieval_pipeline_asks_for_the_layout():
    assert ANSWER_LAYOUT in SYSTEM_PROMPT


def test_the_layout_comes_after_the_safety_rules():
    """Formatting is the last thing said, so it never reads as overriding a rule."""
    for mode in AgentMode:
        assert _system_prompt(mode).endswith(ANSWER_LAYOUT)
    assert SYSTEM_PROMPT.endswith(ANSWER_LAYOUT)


def test_the_layout_asks_for_bullets_and_keeps_citations():
    assert "bullet points" in ANSWER_LAYOUT
    assert "citation [n]" in ANSWER_LAYOUT
    # Headings in an answer stay small: the chat styles # and ## as page titles.
    assert "Never # or ##" in ANSWER_LAYOUT
