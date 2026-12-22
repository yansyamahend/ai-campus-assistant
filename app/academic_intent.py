import re

from .academic_tools import ARGUMENTS, AcademicRequest, academic_arguments
from .ai_tools import InvalidToolCall


_TOPICS = {
    "get_my_profile": r"\b(?:academic profile|profile|profil(?: akademik)?|nim|student number)\b",
    "get_my_grades": r"\b(?:nilai|grades?|scores?)\b",
    "get_my_gpa": r"\b(?:ips|ipk|gpa|indeks prestasi(?: semester| kumulatif)?)\b",
    "get_my_assignments": r"\b(?:tugas|assignments?|homework|deadlines?)\b",
    "get_my_achievements": r"\b(?:prestasi|achievements?|tak(?! (?:tahu|mau|ingin|bisa|ada|paham|dapat)\b))\b",
    "get_my_schedule": r"\b(?:jadwal|(?:class|lecture) schedule|schedule|timetable|kelas)\b",
    "get_my_exams": r"\b(?:ujian|exams?|examinations?)\b",
}
_KIND_WORDS = {
    "UTS": r"\b(?:uts|midterms?|ujian tengah semester)\b",
    "UAS": r"\b(?:uas|finals|final exams?|ujian akhir semester)\b",
}
_DATE_WORDS = {
    "today": r"\b(?:hari ini|today)\b",
    "tomorrow": r"\b(?:besok|tomorrow)\b",
    "this_week": r"\b(?:minggu ini|pekan ini|this week)\b",
    "upcoming": r"\b(?:mendatang|akan datang|berikutnya|upcoming|next)\b",
    "all": r"\b(?:semua|seluruh|all)\b",
}
_OWNER = re.compile(r"\b(?:my|mine|saya|aku|gua|gue|gw)\b")
_INDONESIAN = re.compile(
    r"\b(?:saya|aku|gua|gue|gw|cek|lihat|tampilkan|berapa|kapan|besok|minggu ini|hari ini|"
    r"nilai|jadwal|ujian|tugas|prestasi|profil|ipk|ips|tak|tahun)\b"
)
_DIRECT = re.compile(
    r"^(?:(?:please|tolong|can you|could you) )?"
    r"(?:cek|lihat|tampilkan|berapa|kapan|minta|cari|show|list|check|view|display|get|when|what are)\b"
)
_TASK_QUESTION = re.compile(r"ada tugas(?: apa(?: aja| saja)?)? (?:hari ini|besok|(?:minggu|pekan) ini)[?!.]*")
_CLASS_START_QUESTION = re.compile(
    r"(?:(?:hari ini|besok) (?:masuk jam berapa|jam berapa masuk)"
    r"|(?:masuk jam berapa|jam berapa masuk) (?:hari ini|besok))[?!.]*"
)
_PUBLIC = re.compile(
    r"\b(?:apa itu|what is|how (?:to|do)|cara|tips|contoh|explain|"
    r"kampus|university|universitas|public|publik|academic calendar|kalender akademik)\b"
)
_OTHER_OWNER = re.compile(r"\b(?:(?:other|another) student|(?:orang|mahasiswa) lain|student [a-z0-9]+(?:'s)?)\b")
_UNSUPPORTED_DATE = re.compile(
    r"\b(?:next week|last week|last month|this month|minggu depan|pekan depan|minggu lalu|"
    r"bulan ini|bulan depan|yesterday|kemarin|lusa|day after tomorrow|tomorrow night)\b"
    r"|\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b"
)
_YEAR = re.compile(r"(?<![0-9])([0-9]{4})(?![0-9])")
_TERM = re.compile(r"\b(?:semester|term)\s+(?:ke[- ]?)?([0-9]{1,10})\b")
_CURRENT_TERM = re.compile(r"\b(?:this|current|last|next) (?:term|semester)\b|\bsemester (?:ini|lalu|depan)\b")
_GPA_SCOPES = {
    "semester": r"\b(?:ips|semester gpa|term gpa|gpa (?:for|in) (?:term|semester)|indeks prestasi semester)\b",
    "cumulative": r"\b(?:ipk|cumulative gpa|overall gpa|indeks prestasi kumulatif)\b",
}


def _topics(text, kinds):
    topic_text = re.sub(r"\b(?:midterms?|final|uts|uas|exam)(?: exam)? (grades?|scores?)\b", r"\1", text)
    topic_text = re.sub(r"\bnilai (?:ujian(?: (?:tengah|akhir) semester)?|uts|uas)\b", "nilai", topic_text)
    topic_text = re.sub(
        r"\b(?:jadwal (?:ujian|uts|uas)|(?:exams?|uts|uas|midterms?|finals) (?:schedule|timetable)"
        r"|(?:schedule|timetable) (?:for|of) (?:my )?(?:exams?|uts|uas|midterms?|finals))\b",
        "exam", topic_text,
    )
    topic_text = re.sub(r"\b(?:jadwal tugas|assignment schedule|schedule (?:for|of) (?:my )?assignments)\b",
                        "assignment", topic_text)
    tools = {tool for tool, pattern in _TOPICS.items() if re.search(pattern, topic_text)}
    if kinds and not tools & {"get_my_grades", "get_my_exams"}:
        if not re.search(r"\b(?:class schedule|jadwal kuliah|jadwal kelas|timetable)\b", text):
            tools.discard("get_my_schedule")
        tools.add("get_my_exams")
    return tools


def academic_intent(message):
    text = " ".join(message.casefold().split())
    text = re.sub(r"\b(profil|nilai|tugas|prestasi|jadwal|kelas|ujian|ips|ipk|nim|tak)-?ku\b", r"\1 aku", text)
    kinds = [kind for kind, pattern in _KIND_WORDS.items() if re.search(pattern, text)]
    tools = _topics(text, kinds)
    class_start = _CLASS_START_QUESTION.fullmatch(text)
    if class_start:
        tools.add("get_my_schedule")
    owner = _OWNER.search(text)
    if not tools and not (owner and re.search(r"\b(?:academic records|catatan akademik|data akademik)\b", text)):
        return None
    periods = [period for period, pattern in _DATE_WORDS.items() if re.search(pattern, text)]
    public = _PUBLIC.search(text)
    bare = len(re.findall(r"\b[\w]+\b", text)) <= 3 and not public
    direct = _DIRECT.search(text) or bare or class_start or _TASK_QUESTION.fullmatch(text)
    if not owner and (public or not direct):
        return None
    language = "id" if _INDONESIAN.search(text) else "en"
    clarify = AcademicRequest(None, language=language)
    if len(tools) != 1 or len(kinds) > 1 or len(periods) > 1 or _UNSUPPORTED_DATE.search(text):
        return clarify
    if not owner and _OTHER_OWNER.search(text):
        return clarify
    if public and owner and re.search(r"\b(?:how (?:to|do)|cara|contoh|tips|explain)\b", text):
        return clarify

    tool, = tools
    args = {}
    if kinds:
        args["assessment_type"] = kinds[0]
    if periods and (periods[0] != "all" or "period" in ARGUMENTS[tool]):
        args["period"] = periods[0]
    if tool == "get_my_gpa":
        scopes = [scope for scope, pattern in _GPA_SCOPES.items() if re.search(pattern, text)]
        years, terms = set(_YEAR.findall(text)), set(_TERM.findall(text))
        if len(scopes) > 1 or len(years) > 1 or len(terms) > 1 or _CURRENT_TERM.search(text):
            return clarify
        if scopes:
            args["scope"] = scopes[0]
        if years or terms:
            if not years or not terms:
                return clarify
            args.update(year=int(next(iter(years))), term=int(next(iter(terms))))
    elif _TERM.search(text) or re.search(r"\b(?:tahun|year) [0-9]{4}\b", text) or _CURRENT_TERM.search(text):
        return clarify
    try:
        return AcademicRequest(tool, academic_arguments(tool, args), language)
    except InvalidToolCall:
        return clarify
