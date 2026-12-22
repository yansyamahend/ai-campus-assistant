from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    kind: str = "text"
    maximum: int = 120
    minimum: int = 0
    optional: bool = False
    target: str | None = None
    simulation: bool = False


@dataclass(frozen=True)
class Resource:
    table: str
    label: str
    group: str
    columns: tuple
    search: str
    edit: tuple
    create_only: tuple = ()
    scope: str | None = None
    deletable: bool = False

    @property
    def create(self):
        return self.create_only + self.edit


def ref(name, label, resource, *, optional=False, simulation=False):
    return Field(name, label, "reference", optional=optional, target=resource, simulation=simulation)


def integer(name, label, minimum=1):
    return Field(name, label, "integer", 2147483647, minimum)


CODE = Field("code", "Code", "code", 40)
NAME = Field("name", "Name")
TITLE = Field("title", "Title", maximum=160)
SECTION = Field("class_name", "Section", maximum=60)
CAMPUS = ref("campus_id", "Campus", "campuses")
PROGRAM = ref("program_id", "Study program", "study_programs")
STUDENT = ref("student_id", "Synthetic student", "students")
COURSE = ref("course_id", "Course", "courses", simulation=True)
TERM = ref("term_id", "Academic term", "academic_terms")
SECTION_ENROLLMENT = ref("section_enrollment_id", "Enrollment defining the course, term and section", "enrollments")
ROOM = ref("classroom_id", "Classroom", "classrooms", simulation=True)
START = Field("starts_at", "Starts (WIB)", "datetime")
END = Field("ends_at", "Ends (WIB)", "datetime")
REVIEWED = Field("reviewed_catalog", "I checked this factual catalog entry against a public campus source.",
                 "confirm", optional=True)

CATALOG = "Campus directory"
ACADEMIC = "Academic simulation"
KNOWLEDGE = "Knowledge base"

RESOURCES = {
    "campuses": Resource(
        "campuses", "Campuses", CATALOG, ("code", "name", "address"), "name",
        (CODE, NAME, Field("address", "Address", "textarea", 350), REVIEWED), deletable=True,
    ),
    "buildings": Resource(
        "buildings", "Buildings", CATALOG, ("code", "name", "campus_id"), "name",
        (CODE, NAME, REVIEWED), (CAMPUS,), deletable=True,
    ),
    "classrooms": Resource(
        "classrooms", "Classrooms", CATALOG, ("room_code", "name", "building_id", "campus_id", "directions"), "name",
        (Field("room_code", "Room code", "code", 40), NAME, Field("directions", "Directions", "textarea", 500),
         REVIEWED),
        (ref("building_id", "Building", "buildings"),), deletable=True,
    ),
    "study_programs": Resource(
        "study_programs", "Study programs", CATALOG, ("code", "name", "campus_id"), "name",
        (CODE, NAME, REVIEWED), (CAMPUS,), deletable=True,
    ),
    "courses": Resource(
        "courses", "Courses", CATALOG, ("code", "name", "program_id", "campus_id", "credits"), "name",
        (CODE, NAME, integer("credits", "Credits"), REVIEWED), (PROGRAM,), deletable=True,
    ),
    "students": Resource(
        "students", "Student records", ACADEMIC, ("nim", "program_id", "campus_id", "class_name",
                                                "enrollment_year", "semester", "academic_status"), "nim",
        (Field("nim", "Synthetic NIM", "nim", 60), SECTION, integer("enrollment_year", "Enrollment year", 1900),
         integer("semester", "Semester"), Field("academic_status", "Academic status", maximum=60)),
        (ref("user_id", "Existing synthetic account", "accounts"),
         ref("program_id", "Synthetic study program", "study_programs", simulation=True)),
        scope="nim",
    ),
    "academic_terms": Resource(
        "academic_terms", "Academic terms", ACADEMIC, ("year", "term", "starts_at", "ends_at"), "year",
        (integer("year", "Year", 1900), integer("term", "Term"), START, END),
    ),
    "enrollments": Resource(
        "enrollments", "Enrollments", ACADEMIC, ("student_id", "course_id", "term_id", "class_name",
                                               "campus_id", "final_letter", "final_grade_points"), "class_name",
        (Field("final_letter", "Final letter", maximum=16, optional=True),
         Field("final_grade_points", "Final grade points", "number", 4, optional=True)),
        (STUDENT, COURSE, TERM, SECTION), scope="students.nim",
    ),
    "grades": Resource(
        "grades", "Grades", ACADEMIC, ("enrollment_id", "assessment_type", "assessment_name", "score"),
        "assessment_name",
        (Field("assessment_type", "Assessment type", maximum=60), Field("assessment_name", "Assessment name"),
         Field("score", "Score", "number", 100)),
        (ref("enrollment_id", "Enrollment", "enrollments"),), scope="enrollments.students.nim", deletable=True,
    ),
    "assignments": Resource(
        "assignments", "Assignments", ACADEMIC, ("title", "course_id", "term_id", "class_name", "due_at"), "title",
        (TITLE, Field("due_at", "Deadline (WIB)", "datetime")), (SECTION_ENROLLMENT,),
        scope="courses.study_programs.campuses.code",
    ),
    "student_assignments": Resource(
        "student_assignments", "Student assignments", ACADEMIC,
        ("assignment_id", "student_id", "course_id", "term_id", "class_name", "status"), "status",
        (Field("status", "Submission status", maximum=60),),
        (ref("assignment_id", "Assignment", "assignments"), STUDENT),
        scope="enrollments.students.nim", deletable=True,
    ),
    "achievements": Resource(
        "achievements", "Achievements and TAK", ACADEMIC, ("student_id", "title", "date", "tak_points", "category"),
        "title",
        (TITLE, Field("date", "Date", "date"), integer("tak_points", "Recorded TAK points", 0),
         Field("category", "Category", maximum=80)),
        (STUDENT,), scope="students.nim", deletable=True,
    ),
    "class_schedules": Resource(
        "class_schedules", "Class schedules", ACADEMIC,
        ("course_id", "term_id", "class_name", "classroom_id", "campus_id", "starts_at", "ends_at"), "class_name",
        (ROOM, START, END), (SECTION_ENROLLMENT,), scope="courses.study_programs.campuses.code", deletable=True,
    ),
    "exams": Resource(
        "exams", "Exam schedules", ACADEMIC,
        ("course_id", "term_id", "class_name", "classroom_id", "campus_id", "starts_at", "ends_at", "exam_type"),
        "class_name", (ROOM, START, END, Field("exam_type", "Exam type", maximum=60)),
        (SECTION_ENROLLMENT,), scope="courses.study_programs.campuses.code", deletable=True,
    ),
    "knowledge_base": Resource(
        "knowledge_base", "Articles", KNOWLEDGE,
        ("title", "category", "language", "campus_id", "source_name", "source_url", "content", "keywords",
         "is_synthetic", "is_published", "updated_at"),
        "title",
        (TITLE, Field("category", "Category", maximum=80),
         Field("language", "Language", "language"), Field("content", "Article text", "textarea", 5000),
         Field("keywords", "Keywords, separated by commas", "keywords", 400, optional=True),
         Field("source_name", "Source name", maximum=160, optional=True),
         Field("source_url", "Canonical HTTPS source URL", "url", 2048, optional=True),
         ref("campus_id", "Campus scope (blank for global)", "campuses", optional=True)),
        (Field("is_synthetic", "Article classification", "classification"),), deletable=True,
    ),
}

OVERVIEW = (
    ("Simulation student records", "students", None),
    ("Study programs", "study_programs", None),
    ("Courses", "courses", None),
    ("Academic terms", "academic_terms", None),
    ("Simulation assignments", "assignments", None),
    ("Simulation class schedules", "class_schedules", None),
    ("Simulation exams", "exams", None),
    ("Published factual articles", "knowledge_base", "published"),
    ("Draft articles", "knowledge_base", "draft"),
    ("Excluded published synthetic articles", "knowledge_base", "synthetic-published"),
)

PUBLICATION_FILTERS = {
    "published": {"is_published": True, "is_synthetic": False},
    "draft": {"is_published": False},
    "synthetic-published": {"is_published": True, "is_synthetic": True},
}
