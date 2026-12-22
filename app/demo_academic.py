from types import MappingProxyType

from . import demo_data
from .academic_service import EXAM_TYPES, calculate_gpa, date_window, display_time, unfinished_status


def get_profile():
    return demo_data.PROFILE


def get_grades(assessment_type=None):
    rows = [
        (*course.term, course.code, course.name, kind, assessment, score)
        for course, kind, assessment, score in demo_data.GRADES
        if assessment_type is None or kind == assessment_type
    ]
    return rows, False


def get_gpa(scope="cumulative", year=None, term=None):
    courses = [(course.term, course.credits, course.final_points) for course in demo_data.COURSES]
    return calculate_gpa(courses, scope, year, term)


def _within(value, start, end):
    return (start is None or value >= start) and (end is None or value < end)


def _course_label(course):
    return f"{course.code} · {course.name} · {demo_data.SECTION}"


def get_assignments(period="all", status=None):
    start, end = date_window(period, demo_data.REFERENCE_TIME)
    rows = [
        (title, _course_label(course), display_time(due, demo_data.WIB), submission)
        for course, title, due, submission in demo_data.ASSIGNMENTS
        if _within(due, start, end) and (status is None or unfinished_status(submission))
    ]
    return rows, False


def get_achievements():
    return demo_data.ACHIEVEMENTS, False, sum(row[-1] for row in demo_data.ACHIEVEMENTS)


def _events(events, period, kinds=None):
    start, end = date_window(period, demo_data.REFERENCE_TIME)
    rows = [
        (_course_label(course), starts.weekday(), display_time(starts, demo_data.WIB),
         display_time(ends, demo_data.WIB), room, kind, *course.term)
        for course, starts, ends, room, kind in events
        if _within(starts, start, end) and (kinds is None or kind in kinds)
    ]
    return rows, False


def get_schedule(period="all"):
    return _events(demo_data.CLASS_EVENTS, period)


def get_exams(period="upcoming", assessment_type=None):
    return _events(demo_data.EXAMS, period, EXAM_TYPES.get(assessment_type))


DEMO_TOOLS = MappingProxyType({
    "get_my_profile": get_profile,
    "get_my_grades": get_grades,
    "get_my_gpa": get_gpa,
    "get_my_assignments": get_assignments,
    "get_my_achievements": get_achievements,
    "get_my_schedule": get_schedule,
    "get_my_exams": get_exams,
})
