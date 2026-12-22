"""Deterministic display of applicable public source excerpts."""

from collections import defaultdict
from datetime import datetime
import re
from zoneinfo import ZoneInfo

from .ai_knowledge import QUERY_FACETS, subject_tokens
from .public_boundaries import policy_topics, requested_details, source_document, source_summary, supports_detail


_NUMERIC_MARKER = r"\[\s*\d+(?:\s*[,;–-]\s*\d+)*\s*\]"
_REFERENCE_MARKER = re.compile(r"(?<!\w)" + _NUMERIC_MARKER)
_PLAIN_LINK = re.compile(r"\b(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>()\[\]]+", re.I)
_YEAR = re.compile(r"\b(?:19|20|21)\d{2}\b")
_CURRENT = re.compile(r"\b(?:this year|current|latest|tahun ini|terkini|terbaru)\b", re.I)
_GENERIC = QUERY_FACETS | frozenset("""
    a an of it its that does did time dates closed closes location directions address
    fee fees cost costs price prices charge charges biaya tarif tuition kontak contact contacts
    lokasi alamat tanggal waktu berapa fictional fictionalized imaginary synthetic example
    fiktif contoh rekaan intake information summarize summarise summary ringkas ringkaskan
    rangkum rangkuman isi say says announce announced reviewed current latest year
""".split())
_BROAD_SUBJECTS = frozenset("""
    workshop workshops lokakarya orientation orientasi library perpustakaan shuttle bus
    program programme course courses certificate class classes kelas event events kegiatan
    help desk service services layanan student students mahasiswa equipment loan
""".split())
_SUBJECT_DOMAINS = (
    {"library", "perpustakaan"}, {"workshop", "workshops", "lokakarya"},
    {"orientation", "orientasi"}, {"shuttle", "bus"},
)


def safe_evidence_text(text):
    """Display links and reference labels only through server-owned metadata."""
    return _PLAIN_LINK.sub("", re.sub(_NUMERIC_MARKER, "", text)).strip()


def reference_markers(text):
    plain = re.sub(r"`[^`]*`", "", text)
    return set(_REFERENCE_MARKER.findall(plain))


def applicable_evidence(question, evidence, campus, *, policy=False):
    topics = policy_topics(question)
    years = set(_YEAR.findall(question))
    if not years and _CURRENT.search(question):
        years.add(str(datetime.now(ZoneInfo("Asia/Jakarta")).year))
    subject_text = re.sub(r"\bsign[ -]up\b", "registration", question, flags=re.I)
    terms = {word for word in subject_tokens(subject_text, campus) if not _YEAR.fullmatch(word)} - _GENERIC
    domains = [domain for domain in _SUBJECT_DOMAINS if terms & domain]
    anchors = terms - _BROAD_SUBJECTS or terms.union(*domains)
    details = requested_details(question)
    document = source_summary(question)
    groups = defaultdict(list)
    for item in evidence:
        text = f"{item.title} {item.category} {item.content}"
        if item.key[0] == "article":
            subject = set(subject_tokens(f"{item.title} {item.content}", campus))
            if not anchors & subject and not (policy and topics and not terms):
                continue
            if domains and not any(domain & subject for domain in domains):
                continue
            if document and not source_document(item.title):
                continue
            if details and not supports_detail(item.content, details):
                continue
        if policy:
            item_topics = policy_topics(text)
            subject = topics - {"eligibility"}
            if (not item.source_url or not (subject or topics)
                    or not (subject or topics) <= item_topics
                    or campus and item.campus != campus.name):
                continue
        if years and not years <= set(_YEAR.findall(text)):
            continue
        if safe_evidence_text(item.content):
            title = " ".join(re.findall(r"[^\W_]+", item.title.casefold()))
            groups[item.campus, title].append(item)
    if campus:
        for scope, title in list(groups):
            if scope == campus.name:
                groups.pop((None, title), None)
    # Divergent versions with the same normalized title and scope need review.
    # Update timestamps describe editing and do not establish which rule applies.
    conflict = any(len({item.content for item in group}) > 1 for group in groups.values())
    return [group[0] for group in groups.values()
            if len({item.content for item in group}) == 1], conflict


def evidence_notice(language, *, policy=False, conflict=False, partial=False):
    if conflict:
        return ("Sumber yang telah ditinjau berbeda. Saya belum bisa memastikan versi yang berlaku."
                if language == "id" else
                "The reviewed sources differ. I can’t verify which version applies.")
    if partial:
        return ("Sumber yang telah ditinjau memuat kutipan berikut. Rincian lain belum bisa saya verifikasi."
                if language == "id" else
                "The reviewed sources provide these excerpts. I can’t verify further details.")
    if policy:
        return ("Saya belum bisa memverifikasi aturan kampus tersebut dari sumber yang telah ditinjau."
                if language == "id" else "I can’t verify that campus rule from the reviewed sources.")
    return ("Saya belum bisa memverifikasi informasi itu dari sumber kampus yang telah ditinjau."
            if language == "id" else "I can’t verify that information from the reviewed campus sources.")


def model_links(text):
    text = re.sub(r"`[^`]*`", "", text)
    return bool(_PLAIN_LINK.search(text) or re.search(r"\]\s*\(", text))
