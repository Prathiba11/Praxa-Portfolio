"""The Dockerfile's Python build stage installs from a folder of its own (W30).

`pip install .` in `/` makes setuptools treat the whole filesystem as the
project, and the build hangs at "Getting requirements to build wheel" - it did,
for an hour on the first Cloud Build. A Docker build is too slow to run in the
test suite, so this checks the file itself: every `pip install .` in a stage
comes after a WORKDIR in that stage that is not `/`.
"""

from __future__ import annotations

import re
from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parents[3] / "Dockerfile"

_INSTALLS_THE_FOLDER = re.compile(r"pip install(?: --no-deps)? \.(?:\s|$)")


def _stages() -> list[list[str]]:
    """The Dockerfile's instructions, one list per FROM, continuation lines joined."""
    text = re.sub(r"\\\n", " ", DOCKERFILE.read_text(encoding="utf-8"))
    stages: list[list[str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.upper().startswith("FROM "):
            stages.append([])
        if stages:
            stages[-1].append(line)
    return stages


def test_the_dockerfile_has_a_python_build_stage_that_installs_the_folder() -> None:
    installs = [line for stage in _stages() for line in stage if _INSTALLS_THE_FOLDER.search(line)]
    assert installs, "no `pip install .` found - the check below would prove nothing"


def test_every_pip_install_of_the_folder_runs_in_a_folder_other_than_root() -> None:
    for stage in _stages():
        workdir = "/"
        for line in stage:
            if line.upper().startswith("WORKDIR "):
                workdir = line.split(None, 1)[1].strip()
            if _INSTALLS_THE_FOLDER.search(line):
                assert workdir.rstrip("/") != "", (
                    f"`{stage[0]}` runs `pip install .` in `/` - setuptools then tries to "
                    "package the whole filesystem and the build never finishes (W30)"
                )
