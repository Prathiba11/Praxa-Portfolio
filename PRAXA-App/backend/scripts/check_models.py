"""Prove that every configured model actually answers.

    python scripts/check_models.py --email you@example.com   # on Supabase
    python scripts/check_models.py                            # local database
    python scripts/check_models.py --try google/gemini-2.5-flash ...   # any id

The problem this solves: a model id that the provider does not serve fails with
a 404, and several places in this application are built to **fail open** when a
model call fails. That is right - a broken grader must not stop an answer being
given - but it means a wrong model id is invisible. The feature does not break;
it quietly stops existing, and the only evidence is one WARNING line in a log
nobody is reading.

That is exactly what happened here: `CC_GRADER_MODEL` pointed at a model the
account could not reach, so the retrieval grader and the memory extractor both
404'd on every single turn, for days, while the application went on answering
questions perfectly well without them.

Each configured model gets one tiny request, and so does every model the
Settings page offers - the economy model is chosen from those. The whole run
costs a fraction of a cent and tells you which of them are real.

**It runs as an account.** Since accounts exist, every model call is counted
for one, and a script with nobody signed in was refused before it reached the
provider - this script then reported every model as broken ("no signed-in
user"), which said nothing about the models. On Supabase it now needs
`--email`, like every other script, and it runs as an operator run
(`allowance.operator_run`): it is not refused by the daily allowance, and no
model is swapped for another, so the model named is the model tested.
"""

from __future__ import annotations

import argparse
import sys
import time

from career_copilot.api.routes.settings import MODEL_IDS
from career_copilot.core.config import get_settings
from career_copilot.core.errors import ConfigError, CopilotError
from career_copilot.core.llm import chat
from career_copilot.core.logging import configure_logging
from career_copilot.core.roles import RoleName, model_for
from career_copilot.core.usage import new_session_id
from career_copilot.storage import allowance
from career_copilot.storage.accounts import owner_for_script
from career_copilot.storage.owner import acting_as

#: A few tokens, no tools, nothing to parse. We are asking "does this id
#: resolve", not "is this model any good". Sixteen rather than one: a provider
#: may refuse a one-token limit, and that would read as a broken model.
_PROMPT = [{"role": "user", "content": "ping"}]
_MAX_TOKENS = 16


def _say(text: str = "") -> None:
    """Print, flushed.

    The application logs to stderr and this script prints to stdout. Those are
    two streams with different buffering, so without an explicit flush the
    result lines arrive out of order with the log lines they belong to - or,
    on a fast run, not until the process exits. A diagnostic whose output
    cannot be trusted to be in order is not much of a diagnostic.
    """
    print(text, flush=True)


def _check(label: str, model: str, session_id: str) -> bool:
    """One model, one call. Returns whether it answered."""
    _say(f"  {label:<10} {model}")
    started = time.perf_counter()
    try:
        chat(
            _PROMPT,
            session_id=session_id,
            operation="check_models",
            model=model,
            max_tokens=_MAX_TOKENS,
        )
    except CopilotError as exc:
        elapsed = (time.perf_counter() - started) * 1000
        _say(f"  {'':<10} FAILED after {elapsed:.0f} ms - {exc.detail}")
        if "404" in exc.detail:
            # By far the commonest cause, and the one whose message is least
            # helpful: the request was fine, the id is not served.
            _say(f"  {'':<10} -> the provider does not serve this model id for this account")
        return False

    elapsed = (time.perf_counter() - started) * 1000
    _say(f"  {'':<10} ok, {elapsed:.0f} ms")
    return True


def _targets() -> list[tuple[str, str, str]]:
    """Every model this application can reach for, and what stops working
    when it does not resolve."""
    settings = get_settings()
    targets: list[tuple[str, str, str]] = [
        ("chat", settings.chat_model, "every answer"),
        ("grader", settings.grader_model, "retrieval grading and memory extraction"),
    ]
    # Each role with a model of its own (`core/roles.py`). A role that uses the
    # answer model is already covered by the line above.
    consequences: dict[RoleName, str] = {
        "writer": "tailored CVs and cover letters",
        "critic": "the second-model review (it falls back to the writer's model, weaker)",
        "scorer": "job fit scores, including the daily agent's",
        "interviewer": "interview questions, scores and summaries",
    }
    for role, consequence in consequences.items():
        model = model_for(role, settings)
        if model != settings.chat_model:
            targets.append((role, model, consequence))
    if settings.fallback_model.strip():
        targets.append(("fallback", settings.fallback_model, "answers when the chat model fails"))
    if settings.economy_model.strip():
        targets.append(
            (
                "economy",
                settings.economy_model,
                f"answers once {settings.economy_at_percent}% of a day is used",
            )
        )
    # The rest of the list the Settings page offers, so a choice there is
    # known to work before anyone makes it.
    named = {model for _label, model, _consequence in targets}
    targets.extend(
        ("offered", model, "choosing it on the Settings page")
        for model in MODEL_IDS
        if model not in named
    )
    return targets


def main() -> int:
    parser = argparse.ArgumentParser(description="Check that every model answers.")
    parser.add_argument(
        "--email", default=None, help="which account to run as (needed with Supabase)"
    )
    parser.add_argument(
        "--try",
        dest="candidates",
        nargs="+",
        default=None,
        metavar="MODEL_ID",
        help="check these ids instead of the configured ones - before putting one in .env",
    )
    args = parser.parse_args()
    configure_logging()
    session_id = new_session_id()

    try:
        owner = owner_for_script(args.email)
    except ConfigError as exc:
        _say(f"\n{exc.detail}\n\n  python scripts\\check_models.py --email you@example.com\n")
        return 2

    _say("\nChecking every model. A few tokens each.\n")
    broken: list[tuple[str, str]] = []
    with acting_as(owner), allowance.operator_run():
        targets = (
            [
                ("candidate", model, "nothing yet - it is not configured")
                for model in args.candidates
            ]
            if args.candidates
            else _targets()
        )
        for label, model, consequence in targets:
            if not _check(label, model, session_id):
                broken.append((label, consequence))
            _say()

    if not broken:
        _say("All models answered.\n")
        return 0

    _say("Not working:\n")
    for label, consequence in broken:
        _say(f"  {label:<10} - this silently disables: {consequence}")
    _say(
        "\nFix the id in .env and run this again. Model ids are listed at "
        "https://openrouter.ai/models - the id is the string under the model "
        "name, such as 'openai/gpt-4o-mini'.\n"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
