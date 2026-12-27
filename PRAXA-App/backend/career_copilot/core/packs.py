"""What each expert pack is called and what it covers - one place for every page.

The interface used to keep four copies of these labels, one per page. A new
pack would have meant finding all of them; now the API serves this table
(`GET /api/roles`) and the pages read it.
"""

from __future__ import annotations

from dataclasses import dataclass

from career_copilot.core.types import Profile

__all__ = ["PACKS", "Pack", "pack"]


@dataclass(frozen=True)
class Pack:
    profile: Profile
    label: str
    tagline: str
    skills: tuple[str, ...]


PACKS: tuple[Pack, ...] = (
    Pack(
        Profile.AUTOMOTIVE_CYBER,
        "Automotive cybersecurity",
        "Vehicle security · standards · testing",
        ("ISO 21434", "UNECE R155", "TARA", "ECU testing"),
    ),
    Pack(
        Profile.DEVOPS,
        "DevOps",
        "Platform · delivery · reliability",
        ("Kubernetes", "CI/CD", "GitOps", "DORA"),
    ),
    Pack(
        Profile.AI_ENG,
        "AI engineering",
        "Retrieval · pipelines · model safety",
        ("RAG", "MLOps", "LLMOps", "Evaluation"),
    ),
    Pack(
        Profile.SOFTWARE_ENG,
        "Software engineering",
        "Backend · full-stack · system design",
        ("APIs", "System design", "Testing", "Code review"),
    ),
    Pack(
        Profile.DATA_ENG,
        "Data engineering & analytics",
        "Pipelines · warehousing · data quality",
        ("SQL", "dbt", "Spark", "Data quality"),
    ),
    Pack(
        Profile.EMBEDDED,
        "Embedded software",
        "C/C++ · real-time · safety-critical",
        ("C/C++", "RTOS", "AUTOSAR", "MISRA"),
    ),
    Pack(
        Profile.QA_TEST,
        "QA & test automation",
        "Test strategy · automation · quality",
        ("ISTQB", "Playwright", "Test pyramid", "CI testing"),
    ),
    Pack(
        Profile.GENERAL,
        "General",
        "Any other role · your CV and the career guides",
        ("CV", "Applications", "Interviews", "Career change"),
    ),
)

_BY_PROFILE = {item.profile: item for item in PACKS}


def pack(profile: Profile) -> Pack:
    return _BY_PROFILE[profile]
