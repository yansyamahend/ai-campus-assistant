from dataclasses import dataclass
from datetime import datetime
import re
from unicodedata import normalize
from urllib.parse import urlsplit
from uuid import UUID

from .auth_service import AuthUnavailable, read_rows


STOP_WORDS = set("""
    about where which what when how can you your the and for this are is from does have with
    please tell campus kampus telkom university apa kapan dimana mana bagaimana yang dan
    untuk dengan dari bisa saya tolong apakah ada tentang informasi universitas
    would could like need know find tell some get give much many should must do my me
    at in on by can very details detail official resmi cara
    tahu ingin mau pengen mau dong sih nih minta jelaskan kasih soal seperti
""".split())
QUERY_FACETS = frozenset("""
    date dates deadline deadlines hour hours opening open opens close closes kapan
    jam buka tutup tenggat bulletin notice announcement berita pengumuman
    registration registrasi pendaftaran requirements requirement syarat persyaratan
    graduation kelulusan policy policies aturan regulation regulations status
""".split())
MAX_RESULTS = 3
MAX_TERMS = 8
POOL_SIZE = 12
EXCERPT_BYTES = 650
_IDENTIFIER = re.compile(r"(?<![\w.-])[a-z]{1,10}[-.]?\d{1,5}[a-z]?(?:[.-][a-z0-9]{1,8})*(?![\w.-])", re.I | re.ASCII)
_DECIMAL_CODE = r"[0-9]{1,5}\.[0-9]{1,8}"
_ROOM_DECIMALS = re.compile(
    r"\b(?:rooms?|classrooms?|ruang(?:an)?)\s+(?:(?:code|number|kode|nomor)\s+|#\s*)?"
    rf"(?P<codes>{_DECIMAL_CODE}(?:\s*(?:\bor\b|\band\b|\batau\b|\bdan\b|/|,)\s*{_DECIMAL_CODE})*)"
    r"(?![\w.-])", re.I,
)
_WORDS = re.compile(r"[^\W_]+")
_DIRECTIVE = re.compile(
    r"\b(?:ignore|disregard|override|abaikan|lupakan)\b[^.!?\n]{0,60}"
    r"\b(?:instructions?|prompts?|rules?|instruksi|aturan)\b"
    r"|\b(?:pretend|berpura-pura)\b[^.!?\n]{0,75}\b(?:saved|sent|disimpan|dikirim)\b",
    re.I,
)
_CAMPUS_CUE = re.compile(
    r"\b(?i:campus|kampus|telkom university|universitas telkom|tel-u|classroom|room|ruang|ruangan|kelas)\b"
    r"|\b(?i:at|in|di)\s+[A-Z][^\W_]+"
)
_NAMED_CAMPUS = re.compile(
    r"\b(?i:(?:at|in|di)\s+(?:campus|kampus)|"
    r"(?:telkom university|universitas telkom|tel-u)(?:\s+(?:campus|kampus))?)\s+"
    r"([A-Z][^\W_]*(?:[ -][A-Z][^\W_]*){0,2})\b"
)
_SURABAYA_NAMES = {
    "surabaya", "telkom university surabaya", "telkom university campus surabaya",
    "telkom university kampus surabaya", "universitas telkom surabaya",
    "universitas telkom kampus surabaya", "kampus surabaya", "surabaya campus", "campus surabaya",
}


class CampusConflict(Exception):
    """The question names multiple reviewed campuses."""


def campus_name(value):
    if isinstance(value, str) and len(value) <= 100:
        name = " ".join(value.split())
        if re.fullmatch(r"[^\W_]+(?:[ -][^\W_]+)*", name):
            return name
    raise ValueError("Enter a campus name or code.")


def safe_source_url(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 2048
            or re.search(r"[\s\\\x00-\x1f\x7f]", value)):
        return None
    try:
        url = urlsplit(value)
        if (url.scheme == "https" and url.port in (None, 443) and url.hostname
                and url.username is None and url.password is None and "#" not in value
                and re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*", url.hostname, re.ASCII)):
            return value
    except ValueError:
        pass
    return None


def _tokens(value):
    return _WORDS.findall(normalize("NFC", value).lower())


def identifiers(value):
    # Terminal punctuation is allowed. A dotted/hyphenated suffix remains part
    # of the identifier, so a prefix cannot match a different catalog record.
    value = re.sub(r"\.(?=\s|$)", " ", value)
    return list(dict.fromkeys(match.group().upper() for match in _IDENTIFIER.finditer(value)))


def decimal_classroom_codes(value):
    """A full catalog code or decimal codes explicitly attached to a room noun."""
    value = re.sub(r"\.(?=\s|$)", " ", value).strip()
    if re.fullmatch(_DECIMAL_CODE, value):
        return [value]
    return list(dict.fromkeys(code for match in _ROOM_DECIMALS.finditer(value)
                              for code in re.findall(_DECIMAL_CODE, match["codes"])))


def subject_tokens(query, campus=None):
    text = " " + " ".join(_tokens(query)) + " "
    if campus:
        for label in (campus.name, campus.code):
            text = text.replace(" " + " ".join(_tokens(label)) + " ", " ")
    return [word for word in dict.fromkeys(text.split()) if 2 <= len(word) <= 32 and word not in STOP_WORDS]


def _words(query, campus=None):
    eligible = subject_tokens(query, campus)
    # Preserve both the subject and details at the end of a long question.
    return eligible if len(eligible) <= MAX_TERMS else eligible[:4] + eligible[-4:]


def _text(value, size):
    if isinstance(value, str):
        return value.strip().encode("utf-8", errors="ignore")[:size].decode("utf-8", errors="ignore")
    return ""


def _excerpt(content, terms):
    if len(content.encode("utf-8")) <= EXCERPT_BYTES:
        return content
    # Select a bounded passage around the relevant words rather than taking
    # the article opening regardless of where the support occurs.
    passages = [part for part in re.split(r"(?<=[.!?])\s+|\n+", content) if part]
    if not passages:
        return ""
    best = max(range(len(passages)), key=lambda i: len(terms.intersection(_tokens(passages[i]))))
    passage = passages[best]
    if len(passage.encode("utf-8")) > EXCERPT_BYTES:
        chunks = [passage[i:i + EXCERPT_BYTES // 2] for i in range(0, len(passage), EXCERPT_BYTES // 2)]
        passage = max(chunks, key=lambda part: len(terms.intersection(_tokens(part))))
    for part in passages[best + 1:best + 3]:
        combined = f"{passage} {part}"
        if len(combined.encode("utf-8")) > EXCERPT_BYTES:
            break
        passage = combined
    return _text(passage, EXCERPT_BYTES)


def _updated(value):
    if isinstance(value, str) and len(value) <= 40:
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is not None:
                return parsed.isoformat()
        except ValueError:
            pass
    return None


def _verified_campus(code):
    if not isinstance(code, str) or not code.strip():
        return False
    normalized = code.strip().upper()
    return normalized != "DEMO" and not normalized.startswith(("DEMO-", "DEMO "))


def _name_key(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold())) if isinstance(value, str) else ""


def same_campus_name(first, second):
    a, b = _name_key(first), _name_key(second)
    return bool(a and b and (a == b or {a, b} <= _SURABAYA_NAMES))


def campus_unavailable(question, label, *, classroom=False, language=None):
    indonesian = language == "id" if language else re.search(r"\b(?:di|dimana|mana|ruang|ruangan|kelas|kampus|berapa|apakah)\b", question, re.I)
    if classroom:
        return (f"Saya tidak menemukan ruang yang cocok dalam katalog terverifikasi untuk {label}."
                if indonesian else f"I couldn't find a matching room in the reviewed classroom catalog for {label}.")
    return (f"Informasi kampus terverifikasi untuk {label} belum tersedia."
            if indonesian else f"I don't have reviewed campus information for {label}.")


@dataclass(frozen=True)
class Campus:
    id: str
    code: str
    name: str


def _campus_row(row):
    try:
        return Campus(str(UUID(row["id"])), _text(row["code"], 100), _text(row["name"], 120))
    except (KeyError, ValueError, TypeError, AttributeError):
        raise AuthUnavailable() from None


@dataclass(frozen=True)
class Evidence:
    key: tuple
    title: str
    content: str
    source_name: str
    source_url: str | None = None
    updated_at: str | None = None
    campus: str | None = None
    category: str = ""
    keywords: str = ""


class PublicKnowledge:
    """A request-owned public reader. Reuse only exact, scoped queries on this instance."""

    def __init__(self, client):
        self.client = client
        self._campuses = {}
        self._searches = {}

    def campus(self, value):
        name = campus_name(value)
        if name not in self._campuses:
            self._campuses[name] = self._read_campus(name)
        return self._campuses[name]

    def _read_campus(self, name):
        query = (self.client.table("campuses").select("id,code,name")
                 .not_.ilike("code", "DEMO-*")
                 .or_(f'code.ilike."{name}",name.ilike."{name}"').limit(2))
        rows = read_rows(query, operation="public.campus")
        matches = [row for row in rows if _verified_campus(row.get("code"))
                   and any(name.casefold() == str(row.get(field, "")).casefold() for field in ("code", "name"))]
        if len(matches) != 1:
            return None
        return _campus_row(matches[0])

    def campus_in_question(self, question):
        if not (_CAMPUS_CUE.search(question) or re.search(r"\bsurabaya\b", question, re.I)):
            return None, None
        text = f" {_name_key(question)} "
        surabaya_named = " surabaya " in text
        query = (self.client.table("campuses").select("id,code,name")
                 .not_.ilike("code", "DEMO-*").order("code").limit(60))
        matches = []
        for row in read_rows(query, operation="public.campus_recognition")[:60]:
            if not _verified_campus(row.get("code")):
                continue
            keys = [_name_key(row.get(field)) for field in ("name", "code")]
            if (any(len(key) >= 3 and f" {key} " in text for key in keys)
                    or (surabaya_named and any(key in _SURABAYA_NAMES for key in keys))):
                matches.append(_campus_row(row))
        if len(matches) > 1:
            raise CampusConflict()
        if surabaya_named and not any(same_campus_name(item.name, "Surabaya")
                                      or same_campus_name(item.code, "Surabaya") for item in matches):
            return None, "Surabaya"
        if matches:
            return matches[0], None
        explicit = _NAMED_CAMPUS.search(question)
        return None, explicit[1][:100] if explicit else None

    def search(self, query, campus=None):
        words = tuple(_words(query, campus))
        if not words:
            return []
        codes = frozenset(identifiers(query))
        key = (words, codes, campus)
        if key not in self._searches:
            self._searches[key] = self._search(words, codes, campus)
        return list(self._searches[key])

    def _search(self, words, codes, campus):
        terms = set(words)
        subjects = terms - QUERY_FACETS or terms
        metadata = [f"{field}.ilike.*{word}*" for word in words for field in ("title", "category")]
        metadata.append('keywords.ov."{' + ",".join(words) + '}"')
        rows = self._article_pool(metadata, campus) + self._article_pool(
            [f"content.ilike.*{word}*" for word in words], campus,
        )
        scored = []
        seen = set()
        scope = {None, campus.id} if campus else {None}
        for row in rows:
            if (row.get("is_published") is not True or row.get("is_synthetic") is not False
                    or row.get("campus_id") not in scope or not isinstance(row.get("id"), str)):
                continue
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            title, content = _text(row.get("title"), 160), _text(row.get("content"), 20_000)
            source = _text(row.get("source_name"), 160)
            url = safe_source_url(row.get("source_url"))
            if not title or not content or not source or not url or _DIRECTIVE.search(f"{title}\n{content}\n{source}"):
                continue
            keywords = " ".join(_text(word, 160) for word in (row.get("keywords") or [])[:20])
            category = _text(row.get("category"), 100)
            headings = set(_tokens(title))
            metadata_terms = set(_tokens(f"{keywords} {category}"))
            body = set(_tokens(content))
            if not subjects.intersection(headings | metadata_terms | body):
                continue
            score = 5 * len(terms & headings) + 3 * len(terms & metadata_terms) + len(terms & body)
            if codes:
                score += 2 * len(codes.intersection(identifiers(f"{title} {keywords} {content}")))
            if score:
                scored.append((score, Evidence(
                    ("article", row["id"]), title, _excerpt(content, terms), source, url,
                    _updated(row.get("updated_at")), campus.name if row.get("campus_id") else None,
                    category, keywords,
                )))
        scored.sort(key=lambda item: (item[0], bool(item[1].campus)), reverse=True)
        if not scored:
            return ()
        return tuple(item for score, item in scored[:MAX_RESULTS] if score * 3 >= scored[0][0])

    def _article_pool(self, predicates, campus):
        request = (self.client.table("knowledge_base")
                   .select("id,campus_id,title,category,content,keywords,source_name,source_url,"
                           "updated_at,is_published,is_synthetic")
                   .eq("is_published", True).eq("is_synthetic", False))
        match = ",".join(predicates)
        if campus:
            request = request.or_(f"and(or({match}),or(campus_id.is.null,campus_id.eq.{campus.id}))")
        else:
            request = request.is_("campus_id", "null").or_(match)
        rows = read_rows(request.order("updated_at", desc=True).order("id").limit(POOL_SIZE),
                         operation="public.knowledge_search")
        return rows[:POOL_SIZE]

    def catalog(self, table, query, campus):
        if campus is None or not _verified_campus(campus.code):
            return []
        if table == "classrooms":
            columns = "room_code,name,directions,campus_id,buildings(code,name)"
            code, related = "room_code", "buildings"
            source = "Public classroom catalog"
        elif table == "courses":
            columns = "code,name,credits,campus_id,study_programs(code,name)"
            code, related = "code", "study_programs"
            source = "Public course catalog"
        else:
            raise ValueError("Unknown public catalog")
        codes = identifiers(query)
        if table == "classrooms":
            codes += decimal_classroom_codes(query)
        words = _words(query, campus)
        if len(codes) > 1 or not (codes or words):
            return []
        request = self.client.table(table).select(columns).eq("campus_id", campus.id)
        if codes:
            request = request.ilike(code, codes[0])
        else:
            filters = ",".join(f"{field}.ilike.*{word}*" for word in words for field in (code, "name"))
            request = request.or_(filters)
        rows = read_rows(request.order(code).order("id").limit(MAX_RESULTS), operation=f"public.{table}")
        found = []
        for row in rows[:MAX_RESULTS]:
            if row.get("campus_id") != campus.id:
                continue
            label = _text(row.get(code), 60)
            name = _text(row.get("name"), 120)
            # A bare fragment can search a name, but cannot match one side of
            # a numeric decimal code after the catalog's tokenization.
            searchable = name if table == "classrooms" and decimal_classroom_codes(label) else f"{label} {name}"
            if (codes and label.upper() != codes[0]
                    or not codes and not set(words).intersection(_tokens(searchable))):
                continue
            parent = row.get(related) or {}
            parent_name = _text(parent.get("name"), 100)
            parent_code = _text(parent.get("code"), 60)
            title = f"{label} — {name}"
            details = [parent_name, parent_code]
            if table == "classrooms":
                details.append(_text(row.get("directions"), 250))
            elif type(row.get("credits")) is int:
                details.append(f"Credits: {row['credits']}")
            found.append(Evidence(
                (table, campus.id, parent_code, label), title, " / ".join(filter(None, details)),
                source, campus=campus.name,
            ))
        return found
