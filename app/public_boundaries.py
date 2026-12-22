"""Conservative, local paths for public interpretations of sensitive-looking text."""
import re

from .ai_knowledge import _CAMPUS_CUE, decimal_classroom_codes, identifiers


_GPA = re.compile(r"\b(?:gpa|cgpa|grade point average|ipk|ips|indeks prestasi)\b", re.I)
_EXPLANATION = re.compile(
    r"\b(?:explain|meaning|means?|difference|define|concept|definition|compare|versus|works?|"
    r"perbedaan|beda|arti|maksud|jelaskan|pengertian|apa itu|apakah|walk me through)\b"
    r"|^what\s+(?:is|are)\b", re.I,
)
_CALCULATION = re.compile(r"\b(?:calculat\w*|formula|comput\w*|rumus|hitung|menghitung)\b", re.I)
_OWN_RECORD = re.compile(
    r"\b(?:my|mine|saya|aku|gua|gue|gw|ku|own|another student|student [a-z0-9]+|"
    r"(?:gpa|ipk|ips|nilai)[ -]?ku)\b", re.I,
)
_POLICY_TOPICS = {
    "graduation": re.compile(r"\b(?:graduat\w*|(?:finish|complet\w*) (?:my |a |the )?degree|kelulusan|lulus|wisuda|yudisium)\b", re.I),
    "regulations": re.compile(r"\b(?:regulations?|polic(?:y|ies)|peraturan|ketentuan|kebijakan|tata tertib)\b", re.I),
    "eligibility": re.compile(
        r"\b(?:requirements?|eligib\w*|thresholds?|minimum|prerequisites?|syarat|persyaratan|minimal)\b", re.I,
    ),
}
_OFFICIAL = re.compile(
    r"\b(?:official|required|minimum|criteria|threshold|eligible|resmi|minimal|ketentuan|syarat)\b", re.I,
)
_ADVICE = re.compile(r"\b(?:advice|tips?|plan\w*|prepar\w*|strateg\w*|saran|persiapan|siap\w*)\b", re.I)
_NAVIGATION = re.compile(r"\b(?:where|directions?|locat\w*|get to|find|ke mana|dimana|di mana|letak|lokasi|arah|menuju)\b", re.I)
_ROOM = re.compile(r"\b(?:rooms?|classrooms?|ruang(?:an)?)\b", re.I)
_CAMPUS_POLICY = re.compile(r"\b(?:telkom(?: university)?|tel-u|kampus|campus|universit(?:y|as))\b", re.I)
_FACTUAL_QUESTION = re.compile(
    r"\b(?:where|when|how much|how many|deadline|location|address|fee[s]?|hours|open(?:ing)?|"
    r"closed|contacts?|registrat\w*|dimana|di mana|kapan|berapa|biaya|alamat|lokasi|"
    r"jam|buka|tutup|kontak|tenggat|pendaftaran)\b", re.I,
)
_SOURCE_DOCUMENT = re.compile(r"\b(?:bulletins?|notices?|announcements?|pengumuman|edaran)\b", re.I)
_SUMMARY_REQUEST = re.compile(
    r"\b(?:summari[sz]e|summary|ringkas\w*|rangkuman|isi)\b"
    r"|\bwhat (?:does|did)\b.{0,100}\b(?:say|announce)\b", re.I,
)
_FEE = r"(?:fees?|costs?|tuition|prices?|charges?|biaya|tarif|uang kuliah|ukt)"
_TIME = r"(?:hours?|dates?|deadlines?|opens?|opening|clos(?:e[sd]?|ing)|tenggat|tanggal|jam|buka|tutup)"
_CONTACT = r"(?:contacts?|e-?mail|phone|kontak|telepon|surel)"
_MONTH = (
    r"(?:jan(?:uary|uari)?|feb(?:ruary|ruari)?|mar(?:ch|et)?|apr(?:il)?|may|mei|"
    r"jun(?:e|i)?|jul(?:y|i)?|aug(?:ust)?|agu(?:stus)?|sep(?:tember)?|oct(?:ober)?|"
    r"okt(?:ober)?|nov(?:ember)?|dec(?:ember)?|des(?:ember)?)"
)
_REQUESTED_DETAILS = {
    "fee": re.compile(rf"\b{_FEE}\b", re.I),
    "time": re.compile(rf"\b(?:when|kapan|{_TIME})\b(?!\s+{_FEE}\b)", re.I),
    "location": re.compile(r"\b(?:where|address|location|directions?|di mana|dimana|alamat|lokasi|letak)\b", re.I),
    "contact": re.compile(rf"\b{_CONTACT}\b", re.I),
}
_SUPPORTED_DETAILS = {
    "fee": re.compile(
        rf"\b{_FEE}\b[^.!?\n]{{0,70}}(?:\b(?:free|gratis|tanpa biaya)\b|\b\d+(?:[.,]\d+)*\s*"
        r"(?:rupiah|idr|usd|tokens?\b)|(?:\bRp\.?\s*|[$€£]\s*)\d|\b(?:is|are|sebesar)\s+\d)|"
        r"\b(?:free of charge|no fee|no cost|tanpa biaya|gratis)\b", re.I,
    ),
    "time": re.compile(
        rf"\b(?:{_TIME}|starts?|ends?|leaves?|begins?|runs?|berangkat|mulai|selesai)\b"
        r"[^.!?\n]{0,80}(?:\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}\s*(?:am|pm|WIB)\b|"
        r"\b(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|"
        r"senin|selasa|rabu|kamis|jumat|sabtu|minggu)\b|"
        rf"\b(?:{_MONTH}\s+\d{{1,2}}|\d{{1,2}}\s+{_MONTH})\b|"
        r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\b)", re.I,
    ),
    "location": re.compile(
        r"\b(?:(?i:located (?:at|in|on)|(?:is|are) (?:beside|next to|opposite)|berlokasi di|terletak di|"
        r"stored in|pickups?[^.!?]{0,20}\bfrom)|"
        r"(?i:room|building|floor|window|cabinet|hall|desk|ruang|gedung|lantai|loket)\s+[A-Z0-9][\w.-]*)\b",
    ),
    "contact": re.compile(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|(?:\+?\d[\d() -]{6,}\d)", re.I),
}


def source_summary(question):
    return bool(source_document(question) and _SUMMARY_REQUEST.search(question))


def source_document(text):
    return bool(_SOURCE_DOCUMENT.search(text))


def requested_details(question):
    return {kind for kind, pattern in _REQUESTED_DETAILS.items() if pattern.search(question)}


def supports_detail(content, details):
    return any(_SUPPORTED_DETAILS[kind].search(content) for kind in details)


def normalize_question_particles(question):
    return re.sub(r"\b([^\W_]{3,})-?kah\b", r"\1", question, flags=re.I)


def academic_concept(question):
    question = normalize_question_particles(question)
    how_calculated = _CALCULATION.search(question) and re.search(r"\b(?:how|bagaimana|cara|rumus)\b", question, re.I)
    if not (_GPA.search(question) and (_EXPLANATION.search(question) or how_calculated)):
        return None
    if _OWN_RECORD.search(question) and not _CALCULATION.search(question):
        return None
    return "gpa"


EDUCATIONAL_ANSWERS = {
    "gpa": (
        "Semester GPA is the credit-weighted average of your grades for one term. Cumulative GPA covers "
        "the courses counted across all terms. In general, multiply each grade point value by the course "
        "credits, sum those products, and divide by the total credits. Local rules can vary.",
        "IPS adalah rata-rata nilai berbobot SKS dalam satu semester. IPK adalah rata-rata kumulatif "
        "dari mata kuliah yang diperhitungkan hingga saat ini. Secara umum, kalikan bobot nilai tiap mata "
        "kuliah dengan SKS-nya, jumlahkan, lalu bagi dengan total SKS. Aturan setempat bisa berbeda.",
    ),
    "study_planning": (
        "Start with your deadlines and the topics you find hardest. Break the work into short sessions, "
        "practice recalling what you learned without your notes, and leave time to review mistakes.",
        "Mulai dari tenggat dan materi yang paling sulit. Bagi pekerjaan menjadi sesi singkat, "
        "latih mengingat materi tanpa melihat catatan, lalu sisakan waktu untuk meninjau kesalahan.",
    ),
    "graduation_planning": (
        "Start by comparing the courses and credits you have completed with your program's current curriculum. "
        "Make a checklist of remaining courses, the final project and administrative deadlines. Ask your academic "
        "advisor to confirm your plan and check the latest official requirements for your program.",
        "Bandingkan mata kuliah dan SKS yang sudah kamu selesaikan dengan kurikulum prodi terbaru. Buat daftar "
        "mata kuliah tersisa, tugas akhir dan tenggat administrasi. Minta dosen wali meninjau rencanamu dan "
        "periksa persyaratan resmi terbaru untuk prodimu.",
    ),
}


def educational_answer(concept, language):
    """Render only fixed content, without interpolation from the proposal or user."""
    return EDUCATIONAL_ANSWERS[concept][language == "id"]


def local_graduation_advice(question):
    return "graduation" in policy_topics(question) and bool(_ADVICE.search(question))


def policy_topics(text):
    return {topic for topic, pattern in _POLICY_TOPICS.items() if pattern.search(text)}


def campus_policy(question, campus_selected=False):
    topics = policy_topics(question)
    institution = campus_selected or bool(_CAMPUS_POLICY.search(question) or _CAMPUS_CUE.search(question))
    graduation_rule = "graduation" in topics and bool(_OFFICIAL.search(question))
    return bool(graduation_rule or institution and (
        "regulations" in topics or "eligibility" in topics
        or "graduation" in topics and re.search(r"\b(?:must|harus|berapa)\b", question, re.I)
    ))


def navigation_request(question):
    return bool(_NAVIGATION.search(question) and _ROOM.search(question))


def navigation_codes(question):
    return identifiers(question) + decimal_classroom_codes(question) if navigation_request(question) else []


def navigation_code(question):
    codes = navigation_codes(question)
    return codes[0] if len(codes) == 1 else None


def campus_facts(question):
    return bool(_CAMPUS_POLICY.search(question) and _FACTUAL_QUESTION.search(question))


def programming_explanation(question):
    subject = re.search(r"\b(?:programming|pemrograman|python|javascript|algorithms?|algoritma|"
                        r"data structures?|struktur data)\b", question, re.I)
    explanation = _EXPLANATION.search(question) or re.search(r"\b(?:how|why|kenapa|mengapa|kapan)\b", question, re.I)
    institution = re.search(r"\b(?:campus|kampus|universit(?:y|as)|telkom|courses?|mata kuliah|"
                            r"lecturers?|dosen|classrooms?|ruang(?:an)?|catalog|katalog|"
                            r"registration|pendaftaran)\b", question, re.I)
    return bool(subject and explanation and not institution and not requested_details(question) - {"time"}
                and not source_document(question))


def catalog_grounded(question, arguments, *, classroom=False):
    from .reminder_service import source_span

    text = " ".join(question.split())
    if classroom and (codes := decimal_classroom_codes(arguments["query"])):
        if codes != navigation_codes(text):
            return False
    return all(source_span(text, value) is not None for value in arguments.values())


def campus_policy_claim(answer, campus_selected):
    return campus_policy(answer, campus_selected) and bool(campus_selected or _CAMPUS_POLICY.search(answer))
