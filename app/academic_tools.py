from dataclasses import dataclass, field

from .academic_service import (
    ASSIGNMENT_DEFAULT_PERIOD, EXAM_DEFAULT_PERIOD, SCHEDULE_DEFAULT_PERIOD,
    EnrollmentLimit, MAX_ACADEMIC_ROWS, MAX_GRADES, get_achievements, get_assignments, get_exams,
    get_gpa, get_grades, get_profile, get_schedule,
)
from .ai_tools import InvalidToolCall
from .auth_service import Profile
from .demo_academic import DEMO_TOOLS


DEFAULT_PERIODS = {
    "get_my_assignments": ASSIGNMENT_DEFAULT_PERIOD,
    "get_my_schedule": SCHEDULE_DEFAULT_PERIOD,
    "get_my_exams": EXAM_DEFAULT_PERIOD,
}
ASSIGNMENT_STATUS_FILTERS = ("unfinished",)
ASSESSMENTS = {"UTS", "UAS"}
GPA_SCOPES = ("semester", "cumulative")
GPA_YEAR_RANGE = (1900, 9999)
GPA_TERM_RANGE = (1, 2147483647)
PERIODS = {"all", "upcoming", "today", "tomorrow", "this_week"}
ACADEMIC_TOOLS = {
    "get_my_profile": get_profile,
    "get_my_grades": get_grades,
    "get_my_gpa": get_gpa,
    "get_my_assignments": get_assignments,
    "get_my_achievements": get_achievements,
    "get_my_schedule": get_schedule,
    "get_my_exams": get_exams,
}
ARGUMENTS = {
    "get_my_profile": set(),
    "get_my_grades": {"assessment_type"},
    "get_my_gpa": {"scope", "year", "term"},
    "get_my_assignments": {"period", "status"},
    "get_my_achievements": set(),
    "get_my_schedule": {"period"},
    "get_my_exams": {"period", "assessment_type"},
}
_PROFILE_ROWS = (
    ("Name", "Student number (NIM)", "Campus", "Study program", "Class",
     "Enrollment year", "Semester", "Academic status"),
    ("Nama", "NIM", "Kampus", "Program studi", "Kelas", "Tahun masuk", "Semester", "Status akademik"),
)
_TITLES = {
    "get_my_profile": ("My academic profile", "Profil akademik saya"),
    "get_my_grades": ("My grades", "Nilai saya"),
    "get_my_assignments": ("My assignments", "Tugas saya"),
    "get_my_achievements": ("My achievements and TAK", "Prestasi dan TAK saya"),
    "get_my_schedule": ("My class schedule", "Jadwal kuliah saya"),
    "get_my_exams": ("My exam schedule", "Jadwal ujian saya"),
}
_COLUMNS = {
    "get_my_profile": (("Field", "Value"), ("Informasi", "Data")),
    "get_my_grades": (
        ("Year", "Term", "Course code", "Course", "Type", "Assessment", "Score"),
        ("Tahun", "Periode", "Kode mata kuliah", "Mata kuliah", "Jenis", "Penilaian", "Nilai"),
    ),
    "get_my_assignments": (
        ("Assignment", "Course and section", "Deadline (WIB)", "Submission status"),
        ("Tugas", "Mata kuliah dan kelas", "Tenggat (WIB)", "Status pengumpulan"),
    ),
    "get_my_achievements": (
        ("Achievement", "Category", "Date", "Verification status", "Recorded TAK points"),
        ("Prestasi", "Kategori", "Tanggal", "Status verifikasi", "Poin TAK tercatat"),
    ),
    "get_my_schedule": (
        ("Course and section", "Day", "Starts (WIB)", "Ends (WIB)", "Room", "Lecturer", "Year", "Term"),
        ("Mata kuliah dan kelas", "Hari", "Mulai (WIB)", "Selesai (WIB)", "Ruang", "Dosen", "Tahun", "Periode"),
    ),
    "get_my_exams": (
        ("Course and section", "Day", "Starts (WIB)", "Ends (WIB)", "Location", "Exam type", "Year", "Term"),
        ("Mata kuliah dan kelas", "Hari", "Mulai (WIB)", "Selesai (WIB)", "Lokasi", "Jenis ujian", "Tahun", "Periode"),
    ),
}
_WEEKDAYS = (
    ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"),
)
_PERIOD_LABELS = {
    "upcoming": ("upcoming", "mendatang"),
    "today": ("today", "hari ini"),
    "tomorrow": ("tomorrow", "besok"),
    "this_week": ("this week", "minggu ini"),
}
_EMPTY = {
    "get_my_grades": ("No matching grades are available.", "Tidak ada nilai yang cocok."),
    "get_my_assignments": ("No matching assignments are available.", "Tidak ada tugas yang cocok."),
    "get_my_achievements": ("No achievements are recorded.", "Belum ada prestasi tercatat."),
    "get_my_schedule": ("No matching class events are scheduled.", "Tidak ada jadwal kuliah yang cocok."),
    "get_my_exams": ("No matching exam events are scheduled.", "Tidak ada jadwal ujian yang cocok."),
}
_LIMITATIONS = {
    "get_my_achievements": (
        "Verified TAK total is unavailable. The records contain stored points but no verification status.",
        "Total TAK terverifikasi tidak tersedia. Data hanya memuat poin tercatat tanpa status verifikasi.",
    ),
    "get_my_schedule": (
        "These are dated events. Lecturer, recurrence, and holiday updates are unavailable.",
        "Ini jadwal bertanggal. Data dosen, jadwal berulang, dan perubahan saat hari libur tidak tersedia.",
    ),
}
_MISSING = ("An academic profile is unavailable for this account.", "Profil akademik belum tersedia untuk akun ini.")
_UNAVAILABLE = ("Unavailable", "Tidak tersedia")


class StudentAccessRequired(Exception):
    """An authenticated, verified student is required for academic reads."""


@dataclass(frozen=True)
class AcademicRequest:
    tool: str | None
    arguments: dict = field(default_factory=dict)
    language: str = "en"


def academic_arguments(tool, args):
    if tool not in ARGUMENTS or not isinstance(args, dict) or not args.keys() <= ARGUMENTS[tool]:
        raise InvalidToolCall()
    options = dict(args)
    if "assessment_type" in options:
        kind = options["assessment_type"]
        if not isinstance(kind, str) or len(kind) != 3 or kind.upper() not in ASSESSMENTS:
            raise InvalidToolCall()
        options["assessment_type"] = kind.upper()
    if "status" in options and options["status"] not in ASSIGNMENT_STATUS_FILTERS:
        raise InvalidToolCall()
    if "period" in options:
        period = options["period"]
        if not isinstance(period, str) or period not in PERIODS:
            raise InvalidToolCall()
    if tool == "get_my_gpa":
        year, term = options.get("year"), options.get("term")
        dated = "year" in options or "term" in options
        scope = options.get("scope", "semester" if dated else "cumulative")
        if scope not in GPA_SCOPES:
            raise InvalidToolCall()
        if dated and (scope != "semester" or type(year) is not int or not GPA_YEAR_RANGE[0] <= year <= GPA_YEAR_RANGE[1]
                      or type(term) is not int or not GPA_TERM_RANGE[0] <= term <= GPA_TERM_RANGE[1]):
            raise InvalidToolCall()
        options["scope"] = scope
    return options


def validate_academic_request(value):
    if not isinstance(value, dict) or set(value) != {"tool", "arguments"}:
        raise InvalidToolCall()
    tool = value["tool"]
    if not isinstance(tool, str):
        raise InvalidToolCall()
    return AcademicRequest(tool, academic_arguments(tool, value["arguments"]))


def require_student(profile):
    if not isinstance(profile, Profile) or profile.role != "student":
        raise StudentAccessRequired()


def _gpa_result(summary, semester, locale):
    title = (("Semester GPA (IPS)", "IPS")[locale] if semester else ("Cumulative GPA (IPK)", "IPK")[locale])
    columns = ("GPA", "Finalized credits", "Incomplete courses") if locale == 0 else (
        "Indeks prestasi", "SKS dengan nilai akhir", "Mata kuliah tanpa nilai akhir")
    if semester:
        columns = (("Year", "Term") if locale == 0 else ("Tahun", "Periode")) + columns
    result = {"title": title, "columns": columns, "rows": [], "message": ""}
    if summary is None:
        result["message"] = _MISSING[locale]
        return result
    period, gpa, credits, incomplete = summary
    if gpa is None:
        result["message"] = (
            "GPA is unavailable because this selection has no finalized course grades.",
            "Indeks prestasi tidak tersedia karena belum ada nilai akhir mata kuliah pada pilihan ini.",
        )[locale]
    elif incomplete:
        result["message"] = (
            "Only courses with finalized grades contribute to this result.",
            "Perhitungan ini hanya memakai mata kuliah dengan nilai akhir.",
        )[locale]
    if gpa is not None or incomplete:
        result["rows"] = [(*(period or ()), gpa or _UNAVAILABLE[locale], credits, incomplete)]
    return result


def _list_result(tool, rows, truncated, options, locale, *, recorded_total=None):
    title = _TITLES[tool][locale]
    period = options.get("period", DEFAULT_PERIODS.get(tool, "all"))
    filters = []
    if period in _PERIOD_LABELS:
        filters.append(_PERIOD_LABELS[period][locale])
    if "assessment_type" in options:
        filters.append(options["assessment_type"])
    if filters:
        title += " (" + ", ".join(filters) + ")"
    messages = []
    if tool == "get_my_assignments" and options.get("status") == "unfinished":
        title = ("Unfinished assignments with a recorded status",
                 "Tugas belum selesai dengan status tercatat")[locale]
        messages.append(("Only assignments with a recognized unfinished status are shown. "
                         "Assignments with unknown status are excluded.",
                         "Hanya tugas dengan status belum selesai yang dikenali ditampilkan. "
                         "Tugas dengan status tidak diketahui tidak ditampilkan.")[locale])
    if rows is None:
        messages.append(_MISSING[locale])
    elif not rows:
        messages.append(_EMPTY[tool][locale])
    if truncated:
        limit = MAX_GRADES if tool == "get_my_grades" else MAX_ACADEMIC_ROWS
        messages.append(
            (f"Showing up to {limit} grades.", f"Menampilkan hingga {limit} nilai.")[locale]
            if tool == "get_my_grades" else
            (f"Showing up to {limit} records.", f"Menampilkan hingga {limit} catatan.")[locale]
        )
    if tool == "get_my_achievements" and rows is not None:
        messages.append(
            ("Total recorded TAK points are unavailable.", "Total TAK tercatat tidak tersedia.")[locale]
            if recorded_total is None else
            (f"Total recorded TAK points are {recorded_total}.", f"Total TAK tercatat adalah {recorded_total} poin.")[locale]
        )
    if tool in _LIMITATIONS:
        messages.append(_LIMITATIONS[tool][locale])
    if tool in {"get_my_schedule", "get_my_exams"}:
        rows = [(course, _WEEKDAYS[locale][day], *values) for course, day, *values in rows or []]
    display_rows = [tuple(_UNAVAILABLE[locale] if v is None else v for v in row) for row in rows or []]
    return {"title": title, "columns": _COLUMNS[tool][locale], "rows": display_rows, "message": " ".join(messages)}


def dispatch_academic(call, profile, auth):
    require_student(profile)
    return _academic_result(
        call, lambda tool, options: ACADEMIC_TOOLS[tool](auth.client, profile, **options),
        ("Simulated academic records", "Basis data akademik simulasi"),
    )


def dispatch_demo_academic(call):
    return _academic_result(
        call, lambda tool, options: DEMO_TOOLS[tool](**options),
        ("Demo Mode · Simulated academic records", "Mode Demo · Data akademik simulasi"),
    )


def _academic_result(call, read, source):
    if call.language not in ("en", "id"):
        raise InvalidToolCall()
    locale = int(call.language == "id")
    result = {
        "source": source[locale],
        "simulation": True,
        "language": call.language,
    }
    if call.tool is None and not call.arguments:
        return result | {
            "title": ("Academic lookup", "Pencarian akademik")[locale],
            "columns": [], "rows": [],
            "message": (
                "Choose one academic record and one supported filter. For a specific IPS, give both year and term.",
                "Pilih satu jenis catatan dan satu filter. Untuk IPS tertentu, sebutkan tahun dan semester.",
            )[locale],
        }

    options = academic_arguments(call.tool, call.arguments)
    try:
        value = read(call.tool, options)
    except EnrollmentLimit:
        title = _TITLES.get(call.tool, ("GPA", "Indeks prestasi"))[locale]
        return result | {
            "title": title, "columns": [], "rows": [],
            "message": (
                "This selection has too many enrollments for a complete result. For IPS, try a specific year and term.",
                "Terlalu banyak catatan kuliah untuk hasil lengkap. Untuk IPS, pilih tahun dan semester tertentu.",
            )[locale],
        }

    if call.tool == "get_my_profile":
        return result | {
            "title": _TITLES[call.tool][locale], "columns": _COLUMNS[call.tool][locale],
            "rows": list(zip(_PROFILE_ROWS[locale], value)) if value else [],
            "message": "" if value else _MISSING[locale],
        }
    if call.tool == "get_my_gpa":
        return result | _gpa_result(value, options["scope"] == "semester", locale)
    if call.tool == "get_my_achievements":
        rows, truncated, total = value
        return result | _list_result(call.tool, rows, truncated, options, locale, recorded_total=total)
    rows, truncated = value
    return result | _list_result(call.tool, rows, truncated, options, locale)
