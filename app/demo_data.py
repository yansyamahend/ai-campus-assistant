"""Immutable academic fixtures for the public interactive demo."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import NamedTuple


# Asia/Jakarta is UTC+07:00 throughout this fixture's fixed calendar.
WIB = timezone(timedelta(hours=7), "WIB")
REFERENCE_TIME = datetime(2026, 11, 30, 9, tzinfo=WIB)
SECTION = "REKAAN-2"
PROFILE = ("Ari Rekaan", "FICTION-001", "Fictional Meridian Campus",
           "Digital Systems Design", SECTION, 2026, 2, "active")


class Course(NamedTuple):
    code: str
    name: str
    term: tuple[int, int]
    credits: int
    final_points: Decimal | None


COURSES = FOUNDATIONS, PROTOTYPES, METHODS, VISUALIZATION, STUDIO = (
    Course("REK-101", "Systems Foundations", (2026, 1), 3, Decimal("4.00")),
    Course("REK-201", "Interface Prototyping", (2026, 2), 4, Decimal("3.50")),
    Course("REK-202", "Research Methods", (2026, 2), 2, Decimal("4.00")),
    Course("REK-203", "Data Visualization", (2026, 2), 3, None),
    Course("REK-204", "Design Studio", (2026, 2), 2, None),
)

GRADES = (
    (PROTOTYPES, "UAS", "Prototype portfolio", 86),
    (METHODS, "UAS", "Research summary", 95),
    (VISUALIZATION, "assignment", "Chart critique", 89),
    (STUDIO, "UTS", "Design review", 91),
    (FOUNDATIONS, "UTS", "Systems concepts", 93),
    (FOUNDATIONS, "UAS", "Systems project", 96),
)


def _at(days, hour):
    return (REFERENCE_TIME + timedelta(days=days)).replace(hour=hour)


ASSIGNMENTS = (
    (VISUALIZATION, "Chart critique", _at(-1, 14), "graded"),
    (STUDIO, "Sketch log", _at(0, 8), "submitted"),
    (VISUALIZATION, "Dashboard sketch", _at(0, 16), "pending"),
    (STUDIO, "Prototype notes", _at(1, 17), "pending"),
    (VISUALIZATION, "Storyboarding exercise", _at(2, 15), "pending"),
)

ACHIEVEMENTS = (
    ("Fictional Poster Showcase", "competition", "2026-10-22", None, 8),
    ("Fictional Design Workshop", "workshop", "2026-09-18", None, 4),
)

CLASS_EVENTS = (
    (STUDIO, _at(0, 7), _at(0, 8), "R-204 · Meridian Studio", None),
    (VISUALIZATION, _at(0, 10), _at(0, 12), "R-101 · Meridian Lab", None),
    (STUDIO, _at(1, 9), _at(1, 11), "R-204 · Meridian Studio", None),
    (VISUALIZATION, _at(3, 13), _at(3, 15), "R-101 · Meridian Lab", None),
)

EXAMS = (
    (VISUALIZATION, _at(0, 13), _at(0, 14), "R-101 · Meridian Lab", "midterm"),
    (STUDIO, _at(1, 13), _at(1, 15), "R-204 · Meridian Studio", "final"),
    (VISUALIZATION, _at(16, 13), _at(16, 15), "R-101 · Meridian Lab", "final"),
)
