from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import re
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from postgrest.exceptions import APIError

from .admin_resources import CATALOG, PUBLICATION_FILTERS, RESOURCES
from .ai_knowledge import _verified_campus, safe_source_url
from .auth_service import AuthUnavailable, log_database_failure
from .session_service import PostgresSessionStore


PAGE_SIZE = 20
MAX_OFFSET = 10_000
OPTION_LIMIT = 25
DEMO_CODE = "DEMO-*"
DEMO_NIM = "DEMO-NIM-*"
WIB = timezone(timedelta(hours=7))

SCOPE_EMBEDS = {
    "students.nim": "students!inner(nim)",
    "enrollments.students.nim": "enrollments!inner(students!inner(nim))",
    "courses.study_programs.campuses.code": "courses!inner(code,study_programs!inner(campuses!inner(code)))",
    "campuses.code": "campuses!inner(code)",
    "study_programs.campuses.code": "study_programs!inner(campuses!inner(code))",
    "buildings.campuses.code": "buildings!inner(campuses!inner(code))",
}
CATALOG_SCOPES = {
    "study_programs": "campuses.code",
    "courses": "study_programs.campuses.code",
    "classrooms": "buildings.campuses.code",
}
OPTION_CAMPUS = {"buildings": "campuses.code", **CATALOG_SCOPES}
OPTION_COLUMNS = {
    "campuses": "code,name",
    "buildings": "code,name",
    "study_programs": "code,name",
    "classrooms": "room_code,name",
    "courses": "code,name",
    "students": "nim,class_name",
    "academic_terms": "year,term",
    "enrollments": "class_name,courses(code),academic_terms(year,term)",
    "assignments": "title,class_name,academic_terms(year,term)",
}
CONSTRAINT_ERRORS = {
    "23502": (400, "A required field is missing."),
    "23503": (409, "A related record changed or still depends on this record."),
    "23505": (409, "A record already uses these unique values."),
    "23514": (400, "The values do not meet the database constraints."),
    "22003": (400, "A number is outside the supported range."),
    "42501": (403, "Access was denied by the database."),
}


class AdminError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def identifier(value):
    if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", value):
        return str(UUID(value))
    raise AdminError("Choose a valid record identifier.")


def _datetime(value):
    return datetime.fromisoformat(value)


def local_time(value):
    try:
        return _datetime(value).astimezone(WIB).replace(tzinfo=None).isoformat()
    except (ValueError, OverflowError, TypeError):
        raise AuthUnavailable() from None


def _source_url(value):
    return safe_source_url(value) if "#" not in value else None


def _validated(field, value):
    label = field.label
    if field.kind == "confirm":
        if value not in (None, "yes"):
            raise AdminError("Use the displayed review confirmation.")
        return value == "yes"
    if value is None or not value.strip():
        if field.optional:
            return [] if field.kind == "keywords" else None
        raise AdminError(f"Enter {label.lower()}.")
    value = value.strip()
    if (len(value) > field.maximum and field.kind not in ("integer", "number")
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]", value)
            or (field.kind != "textarea" and re.search(r"[\r\n\t]", value))):
        raise AdminError(f"{label} contains unsupported characters or is too long.")
    try:
        if field.kind == "reference":
            return identifier(value)
        if field.kind == "integer":
            if re.fullmatch(r"[0-9]{1,10}", value) and field.minimum <= int(value) <= field.maximum:
                return int(value)
        elif field.kind == "number":
            if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,8})?", value):
                number = Decimal(value)
                if field.minimum <= number <= field.maximum:
                    return float(number)
        elif field.kind == "datetime":
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?", value):
                return _datetime(value).replace(tzinfo=WIB).astimezone(timezone.utc).isoformat()
        elif field.kind == "date":
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                return date.fromisoformat(value).isoformat()
        elif field.kind == "language":
            if value in ("id", "en"):
                return value
        elif field.kind == "classification":
            if value in ("synthetic", "factual"):
                return value == "synthetic"
        elif field.kind == "url":
            if _source_url(value):
                return value
        elif field.kind == "keywords":
            words = list(dict.fromkeys(word.strip() for word in value.split(",") if word.strip()))
            if len(words) <= 20 and all(len(word) <= 40 for word in words):
                return words
        elif field.kind == "code":
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
                return value
        elif field.kind == "nim":
            if re.fullmatch(r"DEMO-NIM-[A-Z0-9][A-Z0-9-]*", value):
                return value
        else:
            return value
    except (ValueError, OverflowError):
        pass
    if field.kind == "url":
        raise AdminError("Enter a canonical HTTPS source URL without credentials or a fragment.")
    if field.kind == "nim":
        raise AdminError("Use a synthetic NIM beginning with DEMO-NIM-.")
    if field.kind in ("number", "integer"):
        raise AdminError(f"{label} must be between {field.minimum} and {field.maximum}.")
    raise AdminError(f"Enter a valid {label.lower()}.")


def validated_fields(fields, raw):
    if not set(raw) <= {field.name for field in fields}:
        raise AdminError("The form contains fields this operation does not accept.")
    return {field.name: _validated(field, raw.get(field.name)) for field in fields}


def _run(query, operation):
    try:
        response = query.execute()
    except APIError as error:
        log_database_failure(operation, error.code)
        if error.code in CONSTRAINT_ERRORS:
            status, message = CONSTRAINT_ERRORS[error.code]
            raise AdminError(message, status) from None
        raise AuthUnavailable() from None
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        log_database_failure(operation)
        raise AuthUnavailable() from None
    if not isinstance(response.data, list) or any(not isinstance(row, dict) for row in response.data):
        log_database_failure(operation)
        raise AuthUnavailable()
    return response


def _one(rows, *, changed=False):
    if not rows:
        if changed:
            raise AdminError("This record changed. Reload it and try again.", 409)
        raise AdminError("Record not found.", 404)
    if len(rows) != 1:
        raise AuthUnavailable()
    return rows[0]


def search_term(value):
    value = value.strip()
    if not re.fullmatch(r"[^\W_]*(?:[ .-][^\W_]*)*", value) or len(value) > 80:
        raise AdminError("Search with up to 80 letters, numbers, spaces, dots or hyphens.")
    return value


def _search(query, column, value):
    if not value:
        return query
    if column == "year":
        if not re.fullmatch(r"[0-9]{1,10}", value) or int(value) > 2147483647:
            raise AdminError("Search academic terms by year.")
        return query.eq(column, int(value))
    return query.ilike(column, f"*{value}*")


def _scope_value(row, scope):
    value = row
    for key in scope.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _has_scope(row, scope):
    value = _scope_value(row, scope)
    prefix = "DEMO-NIM-" if scope.endswith("nim") else "DEMO-"
    return isinstance(value, str) and value.upper().startswith(prefix)


class AdminStore:
    def __init__(self, client):
        self.client = client

    def _read(self, resource, columns, *, simulation=False, count=False):
        scope = resource.scope or (CATALOG_SCOPES.get(resource.table) if simulation else None)
        if scope in SCOPE_EMBEDS:
            columns += "," + SCOPE_EMBEDS[scope]
        kwargs = {"head": True, "count": "exact"} if count else {}
        query = self.client.table(resource.table).select(columns, **kwargs)
        if scope:
            query = query.ilike(scope, DEMO_NIM if scope.endswith("nim") else DEMO_CODE)
        return query, scope

    def _rows(self, query, scope, operation):
        rows = _run(query, operation).data
        if scope and any(not _has_scope(row, scope) for row in rows):
            raise AuthUnavailable()
        return rows

    @staticmethod
    def _publication_filter(query, state):
        for name, value in PUBLICATION_FILTERS.get(state, {}).items():
            query = query.eq(name, value)
        return query

    def count(self, resource, state):
        query, _ = self._read(resource, "id", count=True)
        count = _run(self._publication_filter(query, state).limit(1), "admin.count." + resource.table).count
        if type(count) is not int or count < 0:
            raise AuthUnavailable()
        return count

    def list(self, resource, offset, term, state):
        columns = tuple(column for column in resource.columns if column not in ("content", "keywords"))
        query, scope = self._read(resource, "id," + ",".join(columns))
        query = self._publication_filter(_search(query, resource.search, term), state)
        rows = self._rows(query.order(resource.search).order("id").range(offset, offset + PAGE_SIZE), scope,
                          "admin.list." + resource.table)
        if len(rows) > PAGE_SIZE + 1:
            raise AuthUnavailable()
        return rows[:PAGE_SIZE], len(rows) > PAGE_SIZE and offset + PAGE_SIZE <= MAX_OFFSET

    def get(self, resource, record_id, *, simulation=False):
        query, scope = self._read(resource, "id," + ",".join(resource.columns), simulation=simulation)
        row = _one(self._rows(query.eq("id", record_id).limit(2), scope, "admin.read." + resource.table))
        if row.get("id") != record_id:
            raise AuthUnavailable()
        return row

    def catalog_labels(self, resource, rows):
        if resource.group != CATALOG or not rows:
            return {}
        campuses = rows
        if resource.table != "campuses":
            ids = sorted({identifier(row["campus_id"]) for row in rows})
            campuses = _run(self.client.table("campuses").select("id,code").in_("id", ids).limit(len(ids)),
                            "admin.catalog_labels").data
        by_id = {row["id"]: not _verified_campus(row["code"]) for row in campuses}
        return {row["id"]: by_id.get(row.get("campus_id", row["id"])) for row in rows}

    def _accounts(self):
        return self.client.table("campus_synthetic_accounts").select("id,full_name")

    def options(self, field, term="", selected=None, offset=0):
        target = field.target
        if target == "accounts":
            query, column, scope = self._accounts(), "full_name", None
        else:
            resource = RESOURCES[target]
            columns = "id," + OPTION_COLUMNS[target]
            if target in OPTION_CAMPUS and not field.simulation:
                columns += "," + SCOPE_EMBEDS[OPTION_CAMPUS[target]]
            query, scope = self._read(resource, columns, simulation=field.simulation)
            column = resource.search
        if selected:
            query = query.eq("id", selected)
        rows = self._rows(_search(query, column, term).order(column).order("id").range(offset, offset + OPTION_LIMIT),
                          scope, "admin.options." + target)
        if len(rows) > OPTION_LIMIT + 1:
            raise AuthUnavailable()
        options = [{"id": identifier(row["id"]), "label": _option_label(target, row)} for row in rows[:OPTION_LIMIT]]
        next_offset = offset + OPTION_LIMIT if len(rows) > OPTION_LIMIT and offset + OPTION_LIMIT <= MAX_OFFSET else None
        return options, next_offset

    def _reference(self, field, record_id):
        try:
            if field.target == "accounts":
                row = _one(_run(self._accounts().eq("id", record_id).limit(2), "admin.account_choice").data)
                if row.get("id") != record_id:
                    raise AuthUnavailable()
                return row
            return self.get(RESOURCES[field.target], record_id, simulation=field.simulation)
        except AdminError as error:
            if error.status != 404:
                raise
            raise AdminError(f"Choose an available {field.label.lower()}.") from None

    def _catalog_values(self, resource, values, previous, links):
        reviewed = values.pop("reviewed_catalog")
        table = resource.table
        if table == "campuses":
            code = values["code"]
            synthetic = not _verified_campus(code)
            if synthetic and not code.upper().startswith("DEMO-"):
                raise AdminError("Use a DEMO- campus code for synthetic catalog records.")
            if previous and synthetic != (not _verified_campus(previous["code"])):
                raise AdminError("A campus cannot change between synthetic and factual classification.")
        else:
            if not previous:
                if table == "classrooms":
                    values["campus_id"] = links["building_id"]["campus_id"]
                elif table == "courses":
                    values["campus_id"] = links["program_id"]["campus_id"]
            campus_id = (previous or values)["campus_id"]
            campus = links.get("campus_id") or self.get(RESOURCES["campuses"], campus_id)
            synthetic = not _verified_campus(campus["code"])
        if synthetic != values["name"].casefold().startswith("synthetic "):
            raise AdminError("Use a name beginning with Synthetic for a synthetic campus or catalog entry.")
        if not synthetic and (not reviewed or not _verified_campus(values.get("code", values.get("room_code")))):
            raise AdminError("Use a factual code and confirm review against a public campus source.")

    def _academic_values(self, table, values, previous, links):
        if table == "students" and not previous:
            values["campus_id"] = links["program_id"]["campus_id"]
        if table == "enrollments":
            if (values["final_letter"] is None) != (values["final_grade_points"] is None):
                raise AdminError("Enter both the final letter and grade points, or leave both blank.")
            if not previous:
                campus = links["student_id"]["campus_id"]
                if links["course_id"]["campus_id"] != campus:
                    raise AdminError("The student and course must belong to the same campus.")
                values["campus_id"] = campus
        if table in ("assignments", "class_schedules", "exams") and not previous:
            enrollment = links["section_enrollment_id"]
            values.pop("section_enrollment_id")
            values.update({key: enrollment[key] for key in ("course_id", "term_id", "class_name")})
            if table != "assignments":
                values["campus_id"] = enrollment["campus_id"]
            course = self.get(RESOURCES["courses"], values["course_id"], simulation=True)
            if course["campus_id"] != enrollment["campus_id"]:
                raise AdminError("The selected enrollment must use a course at its own simulation campus.")
        if table == "student_assignments" and not previous:
            assignment = links["assignment_id"]
            section = {key: assignment[key] for key in ("course_id", "term_id", "class_name")}
            query = self.client.table("enrollments").select("id").eq("student_id", values["student_id"])
            for key, value in section.items():
                query = query.eq(key, value)
            if not _run(query.limit(1), "admin.assignment_section").data:
                raise AdminError("The student must be enrolled in the assignment’s course, term and section.")
            values.update(section)
        if table in ("academic_terms", "class_schedules", "exams"):
            start, end = _datetime(values["starts_at"]), _datetime(values["ends_at"])
            if end <= start:
                raise AdminError("The end must be after the start.")
            if table != "academic_terms":
                if links["classroom_id"]["campus_id"] != (previous or values)["campus_id"]:
                    raise AdminError("The classroom and course must belong to the same campus.")
                term = self.get(RESOURCES["academic_terms"], (previous or values)["term_id"])
                if start < _datetime(term["starts_at"]) or end > _datetime(term["ends_at"]):
                    raise AdminError("The event must fit within its academic term.")
            elif previous:
                for target in ("class_schedules", "exams"):
                    query = (self.client.table(target).select("id").eq("term_id", previous["id"])
                             .or_(f"starts_at.lt.{values['starts_at']},ends_at.gt.{values['ends_at']}"))
                    if _run(query.limit(1), "admin.term_bounds").data:
                        raise AdminError("The new term dates would exclude an existing class or exam.", 409)

    def save(self, resource, raw, previous=None):
        fields = resource.edit if previous else resource.create
        values = validated_fields(fields, raw)
        links = {field.name: self._reference(field, values[field.name]) for field in fields
                 if field.target and values[field.name] is not None}
        if resource.group == CATALOG:
            self._catalog_values(resource, values, previous, links)
        elif resource.table == "knowledge_base":
            synthetic = previous["is_synthetic"] if previous else values["is_synthetic"]
            if not synthetic and "campus_id" in links and not _verified_campus(links["campus_id"]["code"]):
                raise AdminError("A factual article must use a factual campus or global scope.")
        else:
            self._academic_values(resource.table, values, previous, links)
        table = self.client.table(resource.table)
        if previous:
            if resource.table == "knowledge_base":
                PostgresSessionStore().require_knowledge_draft_guard()
            query = table.update(values).eq("id", previous["id"])
            if resource.table == "knowledge_base":
                query = query.eq("updated_at", previous["updated_at"]).eq("is_published", previous["is_published"])
        else:
            query = table.insert(values)
        row = _one(_run(query.select("id"), "admin.save." + resource.table).data, changed=True)
        return identifier(row["id"])

    def delete(self, resource, row):
        if not resource.deletable:
            raise AdminError("Deletion is disabled for this resource.", 405)
        query = self.client.table(resource.table).delete().eq("id", row["id"])
        if resource.table == "knowledge_base":
            if row["is_published"]:
                raise AdminError("Unpublish the article before deleting it.", 409)
            query = query.eq("is_published", False).eq("updated_at", row["updated_at"])
        _one(_run(query.select("id"), "admin.delete." + resource.table).data, changed=True)

    def publish(self, row, publish, actor_id, session_digest):
        if row["is_published"] is publish:
            raise AdminError("This article already has that publication status.", 409)
        if publish:
            if row["is_synthetic"]:
                raise AdminError("Synthetic articles cannot be published through the dashboard.")
            if row["campus_id"]:
                campus = self.get(RESOURCES["campuses"], row["campus_id"])
                if not _verified_campus(campus["code"]):
                    raise AdminError("Choose a factual campus or global scope before publishing.")
            if (not isinstance(row["source_name"], str) or not row["source_name"].strip()
                    or not isinstance(row["source_url"], str) or not _source_url(row["source_url"])):
                raise AdminError("Provide a source name and canonical HTTPS URL before publishing.")
            editable = RESOURCES["knowledge_base"].edit
            reviewed = {field.name: row[field.name] for field in editable}
            if not isinstance(reviewed["keywords"], list) or not all(isinstance(word, str) for word in reviewed["keywords"]):
                raise AdminError("Replace the stored keywords before publishing.")
            reviewed["keywords"] = ", ".join(reviewed["keywords"])
            validated_fields(editable, reviewed)
        try:
            revision = _datetime(row["updated_at"])
            if revision.tzinfo is None:
                raise ValueError()
        except (KeyError, ValueError, TypeError):
            raise AuthUnavailable() from None
        result = PostgresSessionStore().publish_knowledge(
            session_digest, actor_id, UUID(row["id"]), revision, publish,
        )
        if result == "denied":
            raise AdminError("The administrator session is no longer authorized.", 403)
        if result == "conflict":
            raise AdminError("The review is no longer current. Open a fresh review.", 409)


def _option_label(target, row):
    if target == "accounts":
        if not isinstance(row.get("full_name"), str) or not row["full_name"].strip():
            raise AuthUnavailable()
        return row["full_name"]
    term = row if target == "academic_terms" else row.get("academic_terms")
    period = f'{term["year"]} / term {term["term"]}' if term else ""
    if target in ("enrollments", "assignments"):
        parts = (row.get("title"), (row.get("students") or {}).get("nim"), (row.get("courses") or {}).get("code"),
                 period, row["class_name"])
        return " · ".join(part for part in parts if part)
    if target == "academic_terms":
        return period
    if target == "students":
        return f'{row["nim"]} · {row["class_name"]}'
    if target in OPTION_CAMPUS:
        campus = _scope_value(row, OPTION_CAMPUS[target])
        if not isinstance(campus, str):
            raise AuthUnavailable()
        return f'{row.get("code", row.get("room_code"))} · {row["name"]} · {campus}'
    return f'{row.get("code", row.get("room_code"))} · {row["name"]}'
