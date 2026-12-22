from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .auth_service import AuthUnavailable, read_row_response, read_rows


MAX_GRADES = 50
MAX_ACADEMIC_ROWS = 50
MAX_ENROLLMENTS = 200
MAX_ACHIEVEMENT_TOTAL_ROWS = 1000
GRADE_COLUMNS = (
    "assessment_type,assessment_name,score,"
    "enrollments!inner(student_id,courses!inner(code,name),academic_terms!inner(year,term))"
)
ENROLLMENT_COLUMNS = "student_id,course_id,campus_id,term_id,class_name"
GPA_COLUMNS = (
    f"{ENROLLMENT_COLUMNS},final_letter,final_grade_points,"
    "courses(id,campus_id,credits),academic_terms!inner(id,year,term)"
)
ASSIGNMENT_COLUMNS = (
    "id,course_id,term_id,class_name,title,due_at,courses(id,campus_id,code,name),"
    "student_assignments(student_id,assignment_id,course_id,term_id,class_name,status)"
)
EVENT_COLUMNS = (
    "id,course_id,campus_id,term_id,class_name,classroom_id,starts_at,ends_at,"
    "courses(id,campus_id,code,name),classrooms(id,campus_id,room_code,name),"
    "academic_terms(id,year,term,starts_at,ends_at)"
)
UNFINISHED_STATUSES = ("pending", "assigned", "not started", "in progress", "missing", "overdue", "reopened")
_UNFINISHED_VALUES = set(UNFINISHED_STATUSES) | {status.replace(" ", "_") for status in UNFINISHED_STATUSES}


def unfinished_status(value):
    return value is not None and value.casefold() in _UNFINISHED_VALUES


EXAM_TYPES = {"UTS": ("UTS", "midterm"), "UAS": ("UAS", "final")}


class EnrollmentLimit(Exception):
    """The enrollment list exceeds the limit for a complete result."""


def _label(value):
    if not isinstance(value, str) or not value.strip():
        raise AuthUnavailable()
    try:
        return value.strip().encode("utf-8")[:240].decode("utf-8", errors="ignore")
    except UnicodeError:
        raise AuthUnavailable() from None


def _number(value, minimum):
    if type(value) is not int or value < minimum:
        raise AuthUnavailable()
    return value


def _student(client, profile, columns, *, operation):
    rows = read_rows(client.table("students").select(columns)
                     .eq("user_id", str(profile.id)).limit(2), operation=operation)
    if not rows:
        return None
    try:
        row, = rows
        if row["user_id"] != str(profile.id):
            raise AuthUnavailable()
        row["id"] = str(UUID(row["id"]))
        return row
    except (KeyError, ValueError, TypeError, AttributeError):
        raise AuthUnavailable() from None


def get_profile(client, profile):
    row = _student(
        client, profile, "id,user_id,nim,class_name,enrollment_year,semester,academic_status,"
        "study_programs(name,campuses(name))", operation="academic.profile",
    )
    if row is None:
        return None
    try:
        program = row["study_programs"]
        return (
            _label(profile.full_name), _label(row["nim"]), _label(program["campuses"]["name"]),
            _label(program["name"]), _label(row["class_name"]),
            _number(row["enrollment_year"], 1900), _number(row["semester"], 1),
            _label(row["academic_status"]),
        )
    except (KeyError, TypeError):
        raise AuthUnavailable() from None


def get_grades(client, profile, assessment_type=None):
    student = _student(client, profile, "id,user_id", operation="academic.grade_student")
    if student is None:
        return None, False
    query = (client.table("grades").select(GRADE_COLUMNS)
             .eq("enrollments.student_id", student["id"]).order("id").limit(MAX_GRADES + 1))
    if assessment_type:
        # The existing schema stores assessment_type as text. Match the allowlisted value
        # case-insensitively without wildcards or mappings from generic exam rows.
        query = query.ilike("assessment_type", assessment_type)
    rows = read_rows(query, operation="academic.grades")
    if len(rows) > MAX_GRADES + 1:
        raise AuthUnavailable()
    grades = []
    try:
        for row in rows:
            enrollment = row["enrollments"]
            kind, score = row["assessment_type"], row["score"]
            if (enrollment["student_id"] != student["id"]
                    or type(score) not in {int, float} or not 0 <= score <= 100
                    or (assessment_type and _label(kind).upper() != assessment_type)):
                raise AuthUnavailable()
            course, period = enrollment["courses"], enrollment["academic_terms"]
            grades.append((
                _number(period["year"], 1900), _number(period["term"], 1),
                _label(course["code"]), _label(course["name"]),
                _label(kind), _label(row["assessment_name"]), score,
            ))
    except (KeyError, TypeError):
        raise AuthUnavailable() from None
    grades.sort(key=lambda row: (-row[0], -row[1], *row[2:]))
    return grades[:MAX_GRADES], len(rows) > MAX_GRADES


def _academic_student(client, profile):
    student = _student(client, profile, "id,user_id,campus_id", operation="academic.student")
    if student is not None:
        try:
            student["campus_id"] = str(UUID(student["campus_id"]))
        except (KeyError, ValueError, TypeError, AttributeError):
            raise AuthUnavailable() from None
    return student


def _section(row):
    # Keep the full section string for the equality check, even if the UI truncates its display.
    section = row["class_name"]
    _label(section)
    return str(UUID(row["course_id"])), str(UUID(row["term_id"])), section


def _enrollment_rows(client, student, *, year=None, term=None, gpa=False):
    query = (client.table("enrollments").select(GPA_COLUMNS if gpa else ENROLLMENT_COLUMNS)
             .eq("student_id", student["id"]))
    if year is not None:
        query = query.eq("academic_terms.year", year).eq("academic_terms.term", term)
    rows = read_rows(query.order("id").limit(MAX_ENROLLMENTS + 1),
                     operation="academic.gpa" if gpa else "academic.enrollments")
    if len(rows) == MAX_ENROLLMENTS + 1:
        raise EnrollmentLimit()
    if len(rows) > MAX_ENROLLMENTS:
        raise AuthUnavailable()
    return rows


def _owned_sections(rows, student):
    sections = set()
    courses_in_terms = set()
    try:
        for row in rows:
            key = _section(row)
            if (row["student_id"] != student["id"] or row["campus_id"] != student["campus_id"]
                    or key[:2] in courses_in_terms):
                raise AuthUnavailable()
            courses_in_terms.add(key[:2])
            sections.add(key)
    except (KeyError, ValueError, TypeError, AttributeError):
        raise AuthUnavailable() from None
    return sections


def _term(row):
    term = row["academic_terms"]
    if term["id"] != row["term_id"]:
        raise AuthUnavailable()
    return _number(term["year"], 1900), _number(term["term"], 1)


def _course(row, campus):
    course = row["courses"]
    if course["id"] != row["course_id"] or course["campus_id"] != campus:
        raise AuthUnavailable()
    return course


def get_gpa(client, profile, scope="cumulative", year=None, term=None):
    student = _academic_student(client, profile)
    if student is None:
        return None
    rows = _enrollment_rows(client, student, year=year, term=term, gpa=True)
    _owned_sections(rows, student)
    enrollments = []
    try:
        for row in rows:
            period = _term(row)
            if year is not None and period != (year, term):
                raise AuthUnavailable()
            credits = _number(_course(row, student["campus_id"])["credits"], 1)
            letter, points = row["final_letter"], row["final_grade_points"]
            if letter is not None or points is not None:
                _label(letter)
                if type(points) not in {int, float} or not 0 <= points <= 4:
                    raise AuthUnavailable()
                points = Decimal(str(points))
            enrollments.append((period, credits, points))
    except (KeyError, ValueError, TypeError, AttributeError):
        raise AuthUnavailable() from None

    return calculate_gpa(enrollments, scope, year, term)


def calculate_gpa(enrollments, scope, year=None, term=None):
    selected = None
    if scope == "semester":
        selected = (year, term) if year is not None else max((entry[0] for entry in enrollments), default=None)
        enrollments = [entry for entry in enrollments if entry[0] == selected]
    finalized = [(credits, points) for _, credits, points in enrollments if points is not None]
    total_credits = sum(credits for credits, _ in finalized)
    gpa = None
    if total_credits:
        weighted = sum(credits * points for credits, points in finalized) / total_credits
        gpa = str(weighted.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return selected, gpa, total_credits, len(enrollments) - len(finalized)


def _campus_now():
    try:
        return datetime.now(ZoneInfo("Asia/Jakarta"))
    except ZoneInfoNotFoundError:
        raise AuthUnavailable() from None


ASSIGNMENT_DEFAULT_PERIOD = "all"
SCHEDULE_DEFAULT_PERIOD = "all"
EXAM_DEFAULT_PERIOD = "upcoming"


def date_window(period, now):
    if period == "all":
        return None, None
    if period == "upcoming":
        return now, None
    start_date = now.date()
    days = 1
    if period == "tomorrow":
        start_date += timedelta(days=1)
    elif period == "this_week":
        start_date -= timedelta(days=start_date.weekday())
        days = 7
    return (datetime.combine(start_date, time.min, now.tzinfo),
            datetime.combine(start_date + timedelta(days=days), time.min, now.tzinfo))


def _dated_query(query, column, start, end):
    if start is not None:
        query = query.gte(column, start.isoformat())
    if end is not None:
        query = query.lt(column, end.isoformat())
    return query.order(column).order("id")


def _timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise AuthUnavailable()
    return parsed


def _date_match(value, start, end):
    if (start is not None and value < start) or (end is not None and value >= end):
        raise AuthUnavailable()
    return value


def display_time(value, zone):
    return value.astimezone(zone).isoformat(sep=" ", timespec="minutes")


def _limited_rows(query, operation):
    rows = read_rows(query.limit(MAX_ACADEMIC_ROWS + 1), operation=operation)
    if len(rows) > MAX_ACADEMIC_ROWS + 1:
        raise AuthUnavailable()
    return rows


def _owned_course(row, student, sections):
    if _section(row) not in sections:
        raise AuthUnavailable()
    course = _course(row, student["campus_id"])
    return f'{_label(course["code"])} · {_label(course["name"])} · {_label(row["class_name"])}'


def _assignment_status(row, student):
    statuses = row["student_assignments"]
    if not isinstance(statuses, list) or len(statuses) > 1:
        raise AuthUnavailable()
    if not statuses:
        return None
    status = statuses[0]
    if (status["student_id"] != student["id"] or status["assignment_id"] != row["id"]
            or _section(status) != _section(row)):
        raise AuthUnavailable()
    return _label(status["status"])


def get_assignments(client, profile, period=ASSIGNMENT_DEFAULT_PERIOD, status=None):
    student = _academic_student(client, profile)
    if student is None:
        return None, False
    sections = _owned_sections(_enrollment_rows(client, student), student)
    if not sections:
        return [], False
    now = _campus_now()
    start, end = date_window(period, now)
    # The left embed retains assignments without a submission status row.
    columns = ASSIGNMENT_COLUMNS
    if status == "unfinished":
        columns = columns.replace("student_assignments(", "student_assignments!inner(")
    query = (client.table("assignments").select(columns)
             .eq("student_assignments.student_id", student["id"]))
    if status == "unfinished":
        # The inner embed removes nonmatching parent rows before the page limit.
        conditions = ",".join(
            f'status.eq."{value}"' if "_" in value else f'status.ilike."{value}"'
            for value in sorted(_UNFINISHED_VALUES)
        )
        query = query.or_(conditions, reference_table="student_assignments")
    rows = _limited_rows(_dated_query(query, "due_at", start, end), "academic.assignments")
    assignments = []
    try:
        for row in rows:
            course = _owned_course(row, student, sections)
            due = _date_match(_timestamp(row["due_at"]), start, end)
            submission = _assignment_status(row, student)
            if status == "unfinished" and not unfinished_status(submission):
                raise AuthUnavailable()
            assignments.append((_label(row["title"]), course, display_time(due, now.tzinfo), submission))
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        raise AuthUnavailable() from None
    return assignments[:MAX_ACADEMIC_ROWS], len(rows) > MAX_ACADEMIC_ROWS


def get_achievements(client, profile):
    student = _academic_student(client, profile)
    if student is None:
        return None, False, None
    query = (client.table("achievements").select("student_id,title,date,category,tak_points", count="exact")
             .eq("student_id", student["id"]).order("date", desc=True).order("id").limit(MAX_ACHIEVEMENT_TOTAL_ROWS))
    response = read_row_response(query, operation="academic.achievements")
    rows, count = response.data, response.count
    if len(rows) > MAX_ACHIEVEMENT_TOTAL_ROWS or (count is not None and count < len(rows)):
        raise AuthUnavailable()
    achievements = []
    try:
        for row in rows:
            if row["student_id"] != student["id"]:
                raise AuthUnavailable()
            achievements.append((_label(row["title"]), _label(row["category"]),
                                 date.fromisoformat(row["date"]).isoformat(), None, _number(row["tak_points"], 0)))
    except (KeyError, ValueError, TypeError):
        raise AuthUnavailable() from None
    # The exact count describes the same filtered query, including rows omitted by a server row cap.
    total = sum(row[-1] for row in achievements) if count == len(rows) else None
    truncated = len(rows) > MAX_ACADEMIC_ROWS or (count is not None and count > len(rows))
    return achievements[:MAX_ACADEMIC_ROWS], truncated, total


def _get_events(client, profile, table, period, assessment_type=None):
    student = _academic_student(client, profile)
    if student is None:
        return None, False
    sections = _owned_sections(_enrollment_rows(client, student), student)
    if not sections:
        return [], False
    now = _campus_now()
    start, end = date_window(period, now)
    exams = table == "exams"
    query = (client.table(table).select(EVENT_COLUMNS + (",exam_type" if exams else ""))
             .eq("campus_id", student["campus_id"]))
    kinds = EXAM_TYPES.get(assessment_type)
    if kinds:
        query = query.or_(",".join(f"exam_type.ilike.{kind}" for kind in kinds))
    rows = _limited_rows(_dated_query(query, "starts_at", start, end), f"academic.{table}")
    events = []
    try:
        for row in rows:
            course = _owned_course(row, student, sections)
            room = row["classrooms"]
            if (row["campus_id"] != student["campus_id"] or room["id"] != row["classroom_id"]
                    or room["campus_id"] != student["campus_id"]):
                raise AuthUnavailable()
            year, term = _term(row)
            academic_term = row["academic_terms"]
            starts, ends = _date_match(_timestamp(row["starts_at"]), start, end), _timestamp(row["ends_at"])
            term_start, term_end = _timestamp(academic_term["starts_at"]), _timestamp(academic_term["ends_at"])
            if starts >= ends or term_start >= term_end:
                raise AuthUnavailable()
            kind = _label(row["exam_type"]) if exams else None
            if kinds and kind.casefold() not in {value.casefold() for value in kinds}:
                raise AuthUnavailable()
            if term_start <= starts < ends <= term_end:
                events.append((course, starts.astimezone(now.tzinfo).weekday(), display_time(starts, now.tzinfo),
                               display_time(ends, now.tzinfo), f'{_label(room["room_code"])} · {_label(room["name"])}',
                               kind, year, term))
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        raise AuthUnavailable() from None
    return events[:MAX_ACADEMIC_ROWS], len(rows) > MAX_ACADEMIC_ROWS


def get_schedule(client, profile, period=SCHEDULE_DEFAULT_PERIOD):
    return _get_events(client, profile, "class_schedules", period)


def get_exams(client, profile, period=EXAM_DEFAULT_PERIOD, assessment_type=None):
    return _get_events(client, profile, "exams", period, assessment_type)
