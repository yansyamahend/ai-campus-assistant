"""The planner's allowlist. Authorization and execution remain with the existing services."""
from dataclasses import dataclass

from .academic_tools import (
    ARGUMENTS, ASSESSMENTS, ASSIGNMENT_STATUS_FILTERS, GPA_SCOPES, GPA_TERM_RANGE, GPA_YEAR_RANGE, PERIODS,
)
from .ai_tools import PUBLIC_TOOLS
from .reminder_service import CATEGORIES
from .public_boundaries import EDUCATIONAL_ANSWERS


@dataclass(frozen=True)
class Capability:
    parameters: frozenset
    access: str
    required: frozenset = frozenset()


CAPABILITIES = {
    name: Capability(frozenset(parameters), "student")
    for name, parameters in ARGUMENTS.items()
} | {
    name: Capability(frozenset({"query", "campus"}), "public", frozenset({"query"}))
    for name in PUBLIC_TOOLS
} | {
    "get_my_reminders": Capability(frozenset({"category"}), "student"),
    "create_my_reminder": Capability(frozenset({"title", "date", "time", "category", "date_source", "time_source"}),
                                      "student",
                                      frozenset({"title", "category"})),
}


@dataclass(frozen=True)
class Parameter:
    length: int = 32
    choices: tuple[str, ...] = ()
    bounds: tuple[int, int] | None = None


AMBIGUITIES = ("activity", "date", "time", "conflicting", "multiple", "other", "filter", "campus", "record", "schedule")
PARAMETERS = {
    "concept": Parameter(choices=tuple(EDUCATIONAL_ANSWERS)),
    "schedule_choice": Parameter(choices=("classes", "study")),
    "period": Parameter(choices=tuple(sorted(PERIODS))),
    "assessment_type": Parameter(choices=tuple(sorted(ASSESSMENTS))),
    "scope": Parameter(choices=GPA_SCOPES),
    "year": Parameter(bounds=GPA_YEAR_RANGE),
    "term": Parameter(bounds=GPA_TERM_RANGE),
    "title": Parameter(length=120),
    "category": Parameter(choices=CATEGORIES),
    "date": Parameter(length=64),
    "time": Parameter(length=64),
    "date_source": Parameter(length=64),
    "time_source": Parameter(length=64),
    "status": Parameter(choices=ASSIGNMENT_STATUS_FILTERS),
    "query": Parameter(length=160),
    "campus": Parameter(length=100),
    "ambiguity": Parameter(choices=AMBIGUITIES),
    "evidence": Parameter(length=160),
}

CONTROLS = {
    name: Capability(frozenset(), "none")
    for name in ("public", "no_reminder_change", "unauthorized", "unsupported")
}
CONTROLS["clarify"] = Capability(frozenset({"ambiguity"}), "none", frozenset({"ambiguity"}))
CONTROLS.update({
    "explain": Capability(frozenset({"concept"}), "none", frozenset({"concept"})),
    "campus_policy": Capability(frozenset(), "none"),
    "choose_schedule": Capability(frozenset({"schedule_choice"}), "none", frozenset({"schedule_choice"})),
    "continue_academic": Capability(frozenset({"assessment_type", "period", "year", "term"}), "none"),
})
CONTRACTS = CAPABILITIES | CONTROLS


def describe_capabilities():
    # The schema supplies operation names and allowed fields. Describe only
    # distinctions that affect selection and cannot be inferred from those fields.
    return (
        "Grades: no course/year filter. GPA: IPK or IPS, with year and term for a specific semester.\n"
        "Schedules: classes, not study reminders. Achievements: recorded TAK, not a verified total.\n"
        "Public lookups: reviewed articles, rooms or courses. List only upcoming personal reminders.\n"
        "One-time reminder previews require confirmation to save. No recurrence or delivery."
    )
