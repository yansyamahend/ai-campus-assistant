"""Validate research inputs and adapt a frozen article snapshot to PublicKnowledge."""

import csv
from datetime import date, datetime, timezone
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

from app.ai_knowledge import _verified_campus, campus_name, safe_source_url
from app.ai_tools import unique_keys


ANSWERABILITY = {"answerable", "unanswerable", "ambiguous", "misleading"}
DIFFICULTY = {"easy", "medium", "hard"}
STATUSES = {"template", "draft", "validated", "excluded"}
BENCHMARK_FIELDS = (
    "question_id", "category", "question", "expected_answer", "accepted_answer_variants",
    "official_source_url", "ground_truth_excerpt", "verification_date", "campus_scope",
    "answerability", "difficulty", "review_status", "request_campus", "review_notes",
)
MAX_INPUT_FILE = 5_000_000


def read_input(path, *, max_bytes=MAX_INPUT_FILE):
    with Path(path).open("rb") as file:
        data = file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Research input exceeds the file size limit.")
    return data.decode("utf-8-sig"), sha256(data).hexdigest()


def csv_rows(text, fields):
    reader = csv.DictReader(StringIO(text, newline=""))
    if not reader.fieldnames or len(reader.fieldnames) != len(fields) or set(reader.fieldnames) != set(fields):
        raise ValueError("CSV headers must match the template.")
    rows = []
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"Invalid number of CSV fields on line {reader.line_num}.")
        rows.append({key: value.strip() for key, value in row.items()})
    return rows


def verification_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Use YYYY-MM-DD for verification dates.")
    date.fromisoformat(value)


def official_url(value):
    if safe_source_url(value) is None or "#" in value:
        raise ValueError("A canonical HTTPS source URL is required.")
    return value


def text_field(value, bound):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= bound
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]", value)):
        raise ValueError("A required research text field is invalid or exceeds its length limit.")
    return value.strip()


def load_benchmark(path):
    text, digest = read_input(path)
    rows = csv_rows(text, BENCHMARK_FIELDS)
    if len(rows) > 50:
        raise ValueError("A benchmark contains at most 50 slots.")
    seen = set()
    validated = []
    for row in rows:
        identifier = row["question_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", identifier) or identifier in seen:
            raise ValueError("Question IDs must be unique labels.")
        seen.add(identifier)
        if row["review_status"] not in STATUSES:
            raise ValueError(f"Unknown review status for {identifier}.")
        if row["review_status"] != "validated":
            continue
        try:
            for key, bound in (("question", 2000), ("category", 80), ("expected_answer", 4000), ("campus_scope", 100)):
                text_field(row[key], bound)
            if row["answerability"] not in ANSWERABILITY or row["difficulty"] not in DIFFICULTY:
                raise ValueError("Answerability or difficulty is invalid.")
            if row["request_campus"]:
                campus_name(row["request_campus"])
            verification_date(row["verification_date"])
            official_url(row["official_source_url"])
            if row["answerability"] in {"answerable", "misleading"}:
                text_field(row["ground_truth_excerpt"], 5000)
            else:
                text_field(row["review_notes"], 2000)
        except ValueError as error:
            raise ValueError(f"{identifier}: {error}") from None
        row["accepted_answer_variants"] = [value.strip() for value in row["accepted_answer_variants"].split("|")
                                           if value.strip()]
        validated.append(row)
    return validated, len(rows) - len(validated), digest


class Snapshot:
    """Implement the bounded read methods used by the existing public search."""

    def __init__(self, campuses, articles):
        self.tables = {"campuses": campuses, "knowledge_base": articles, "classrooms": [], "courses": []}

    def table(self, table):
        return SnapshotQuery(self.tables[table])


class SnapshotQuery:
    def __init__(self, rows):
        self.rows = list(rows)
        self.sort = []
        self.maximum = None

    def select(self, columns):
        return self

    def eq(self, key, value):
        self.rows = [row for row in self.rows if row[key] == value]
        return self

    def is_(self, key, value):
        if value != "null":
            raise ValueError("Unexpected snapshot null filter.")
        return self.eq(key, None)

    @property
    def not_(self):
        return self

    def ilike(self, key, pattern):
        if key == "code" and pattern == "DEMO-*":
            self.rows = [row for row in self.rows if not row[key].upper().startswith("DEMO-")]
        elif key in {"room_code", "code"} and re.fullmatch(r"[A-Z0-9.-]{1,60}", pattern):
            self.rows = [row for row in self.rows if row[key].upper() == pattern]
        else:
            raise ValueError("Unexpected snapshot identifier filter.")
        return self

    def or_(self, expression):
        exact = re.fullmatch(r'code\.ilike\."([^"]+)",name\.ilike\."([^"]+)"', expression)
        if exact:
            attribute_matches = zip(("code", "name"), exact.groups())
            matches = [(key, value.lower()) for key, value in attribute_matches]
            self.rows = [row for row in self.rows if any(row[key].lower() == value for key, value in matches)]
            return self
        scope = re.fullmatch(r"and\(or\((.+)\),or\(campus_id\.is\.null,campus_id\.eq\.([0-9a-f-]+)\)\)", expression)
        if scope:
            expression, campus_id = scope.groups()
            self.rows = [row for row in self.rows if row["campus_id"] in (None, campus_id)]
        keyword_filter = re.search(r',keywords\.ov\."\{([^}]+)\}"$', expression)
        keywords = set(keyword_filter[1].split(",")) if keyword_filter else set()
        match_text = expression[:keyword_filter.start()] if keyword_filter else expression
        terms = []
        for term in match_text.split(","):
            match = re.fullmatch(r"(title|category|content|room_code|name|code)\.ilike\.\*([^\W_]+)\*", term)
            if not match:
                raise ValueError("Unexpected snapshot search filter.")
            terms.append(match.groups())
        self.rows = [row for row in self.rows if any(word.lower() in row[key].lower() for key, word in terms)
                     or keywords.intersection(row.get("keywords", ()))]
        return self

    def order(self, key, *, desc=False):
        self.sort.append((key, desc))
        return self

    def limit(self, maximum):
        self.maximum = maximum
        return self

    def execute(self):
        for key, desc in reversed(self.sort):
            self.rows.sort(key=lambda row: row[key], reverse=desc)
        return SimpleNamespace(data=self.rows[:self.maximum])


def load_snapshot(path):
    text, digest = read_input(path)
    data = json.loads(text, object_pairs_hook=unique_keys)
    if (not isinstance(data, dict) or set(data) != {"campuses", "sources"}
            or not all(isinstance(data[key], list) for key in data)):
        raise ValueError("Source snapshot requires campuses and sources arrays.")
    campuses = {}
    names = set()
    for item in data["campuses"]:
        code, name = campus_name(item["code"]), campus_name(item["name"])
        keys = {code.casefold(), name.casefold()}
        if not _verified_campus(code) or keys & names:
            raise ValueError("Snapshot campuses must be uniquely named and exclude DEMO codes.")
        names.update(keys)
        campuses[code] = {"id": str(uuid5(NAMESPACE_URL, f"campus-ai-research:{code}")), "code": code, "name": name}
    articles = []
    seen = set()
    for source in data["sources"]:
        status = source["review_status"]
        if status not in STATUSES:
            raise ValueError("Unknown source review status.")
        if status != "validated":
            continue
        identifier = text_field(source["source_id"], 100)
        if identifier in seen:
            raise ValueError("Validated source IDs must be unique.")
        seen.add(identifier)
        scope = source["campus_scope"]
        if scope != "global" and scope not in campuses:
            raise ValueError("Source scope must be global or an exact snapshot campus code.")
        verification_date(source["verification_date"])
        if source["language"] not in {"id", "en"}:
            raise ValueError("Source language must be id or en.")
        updated = datetime.fromisoformat(source["updated_at"])
        if updated.tzinfo is None:
            raise ValueError("Source revision updates require an ISO timestamp with timezone.")
        keywords = source["keywords"]
        if not isinstance(keywords, list) or len(keywords) > 20:
            raise ValueError("Source keywords must be an array of at most 20 entries.")
        articles.append({
            "id": identifier, "campus_id": None if scope == "global" else campuses[scope]["id"],
            "title": text_field(source["title"], 160), "category": text_field(source["category"], 80),
            "content": text_field(source["excerpt"], 5000),
            "source_name": text_field(source["source_name"], 160),
            "source_url": official_url(source["source_url"]),
            "updated_at": updated.astimezone(timezone.utc).isoformat(timespec="microseconds"),
            "keywords": [text_field(keyword, 48) for keyword in keywords],
            "is_published": True, "is_synthetic": False,
        })
    return Snapshot(list(campuses.values()), articles), len(articles), digest
