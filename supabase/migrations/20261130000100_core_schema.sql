begin;

create schema campus_private;
revoke all on schema campus_private from public, anon, authenticated, service_role;

create table public.profiles (
    id uuid primary key references auth.users(id) on delete cascade,
    full_name text not null check (btrim(full_name) <> ''),
    role text not null default 'student' check (role in ('student', 'admin')),
    is_active boolean not null default false,
    created_at timestamptz not null default now()
);

-- Physical locations and the course catalog contain only public information.
create table public.campuses (
    id uuid primary key default gen_random_uuid(),
    code text not null unique,
    name text not null,
    address text not null
);

create table public.buildings (
    id uuid primary key default gen_random_uuid(),
    campus_id uuid not null references public.campuses on delete restrict,
    code text not null,
    name text not null,
    unique (campus_id, code),
    unique (id, campus_id)
);

create table public.floor_plans (
    id uuid primary key default gen_random_uuid(),
    building_id uuid not null references public.buildings on delete restrict,
    floor_number integer not null,
    image_path text not null check (btrim(image_path) <> ''),
    unique (building_id, floor_number),
    unique (id, building_id)
);

create table public.classrooms (
    id uuid primary key default gen_random_uuid(),
    building_id uuid not null,
    campus_id uuid not null,
    floor_plan_id uuid,
    room_code text not null,
    name text not null,
    directions text not null,
    marker_x numeric,
    marker_y numeric,
    foreign key (building_id, campus_id) references public.buildings (id, campus_id) on delete restrict,
    foreign key (floor_plan_id, building_id) references public.floor_plans (id, building_id) on delete restrict,
    unique (building_id, room_code),
    unique (id, campus_id),
    check (
        (marker_x is null and marker_y is null)
        or (floor_plan_id is not null and marker_x is not null and marker_y is not null
            and marker_x between 0 and 1 and marker_y between 0 and 1)
    )
);
create index classrooms_floor_plan_idx on public.classrooms (floor_plan_id, building_id);

create table public.study_programs (
    id uuid primary key default gen_random_uuid(),
    campus_id uuid not null references public.campuses on delete restrict,
    code text not null,
    name text not null,
    unique (campus_id, code),
    unique (id, campus_id)
);

create table public.students (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null unique references public.profiles on delete cascade,
    nim text not null unique,
    campus_id uuid not null,
    program_id uuid not null,
    class_name text not null check (btrim(class_name) <> ''),
    enrollment_year integer not null check (enrollment_year >= 1900),
    semester integer not null check (semester > 0),
    academic_status text not null check (btrim(academic_status) <> ''),
    unique (id, campus_id),
    foreign key (program_id, campus_id) references public.study_programs (id, campus_id) on delete restrict
);
create index students_program_campus_idx on public.students (program_id, campus_id);

create table public.courses (
    id uuid primary key default gen_random_uuid(),
    program_id uuid not null,
    campus_id uuid not null,
    code text not null,
    name text not null,
    credits integer not null check (credits > 0),
    foreign key (program_id, campus_id) references public.study_programs (id, campus_id) on delete restrict,
    unique (program_id, code),
    unique (id, campus_id)
);

create table public.academic_terms (
    id uuid primary key default gen_random_uuid(),
    year integer not null check (year >= 1900),
    term integer not null check (term > 0),
    starts_at timestamptz not null,
    ends_at timestamptz not null,
    unique (year, term),
    check (ends_at > starts_at)
);

create table public.enrollments (
    id uuid primary key default gen_random_uuid(),
    student_id uuid not null,
    course_id uuid not null,
    campus_id uuid not null,
    term_id uuid not null references public.academic_terms on delete restrict,
    class_name text not null check (btrim(class_name) <> ''),
    final_letter text check (btrim(final_letter) <> ''),
    final_grade_points numeric check (final_grade_points between 0 and 4),
    constraint enrollments_student_campus_fk
        foreign key (student_id, campus_id) references public.students (id, campus_id) on delete cascade,
    constraint enrollments_course_campus_fk
        foreign key (course_id, campus_id) references public.courses (id, campus_id) on delete restrict,
    constraint enrollments_one_section_per_term unique (student_id, course_id, term_id),
    -- Keep the section in the key referenced by student_assignments.
    unique (student_id, course_id, term_id, class_name),
    check ((final_letter is null) = (final_grade_points is null))
);
create index enrollments_course_idx on public.enrollments (course_id);
create index enrollments_term_idx on public.enrollments (term_id);

create table public.grades (
    id uuid primary key default gen_random_uuid(),
    enrollment_id uuid not null references public.enrollments on delete cascade,
    assessment_type text not null check (btrim(assessment_type) <> ''),
    assessment_name text not null check (btrim(assessment_name) <> ''),
    score numeric not null check (score between 0 and 100),
    unique (enrollment_id, assessment_type, assessment_name)
);

create table public.assignments (
    id uuid primary key default gen_random_uuid(),
    course_id uuid not null references public.courses on delete restrict,
    term_id uuid not null references public.academic_terms on delete restrict,
    class_name text not null check (btrim(class_name) <> ''),
    title text not null,
    due_at timestamptz not null,
    unique (id, course_id, term_id, class_name)
);
create index assignments_course_idx on public.assignments (course_id);
create index assignments_term_idx on public.assignments (term_id);

create table public.student_assignments (
    id uuid primary key default gen_random_uuid(),
    assignment_id uuid not null,
    student_id uuid not null,
    course_id uuid not null,
    term_id uuid not null,
    class_name text not null,
    status text not null check (btrim(status) <> ''),
    unique (assignment_id, student_id),
    foreign key (assignment_id, course_id, term_id, class_name)
        references public.assignments (id, course_id, term_id, class_name) on delete cascade,
    foreign key (student_id, course_id, term_id, class_name)
        references public.enrollments (student_id, course_id, term_id, class_name) on delete cascade
);
create index student_assignments_enrollment_idx
    on public.student_assignments (student_id, course_id, term_id, class_name);

create table public.achievements (
    id uuid primary key default gen_random_uuid(),
    student_id uuid not null references public.students on delete cascade,
    title text not null,
    date date not null,
    tak_points integer not null check (tak_points >= 0),
    category text not null
);
create index achievements_student_idx on public.achievements (student_id);

create table public.class_schedules (
    id uuid primary key default gen_random_uuid(),
    course_id uuid not null,
    campus_id uuid not null,
    term_id uuid not null references public.academic_terms on delete restrict,
    class_name text not null check (btrim(class_name) <> ''),
    classroom_id uuid not null,
    starts_at timestamptz not null,
    ends_at timestamptz not null,
    check (ends_at > starts_at),
    foreign key (course_id, campus_id) references public.courses (id, campus_id) on delete restrict,
    foreign key (classroom_id, campus_id) references public.classrooms (id, campus_id) on delete restrict
);
create index class_schedules_class_idx on public.class_schedules (course_id, term_id, class_name);
create index class_schedules_term_idx on public.class_schedules (term_id);
create index class_schedules_room_idx on public.class_schedules (classroom_id, campus_id);

create table public.exams (
    id uuid primary key default gen_random_uuid(),
    course_id uuid not null,
    campus_id uuid not null,
    term_id uuid not null references public.academic_terms on delete restrict,
    class_name text not null check (btrim(class_name) <> ''),
    classroom_id uuid not null,
    starts_at timestamptz not null,
    ends_at timestamptz not null,
    exam_type text not null check (btrim(exam_type) <> ''),
    check (ends_at > starts_at),
    foreign key (course_id, campus_id) references public.courses (id, campus_id) on delete restrict,
    foreign key (classroom_id, campus_id) references public.classrooms (id, campus_id) on delete restrict
);
create index exams_class_idx on public.exams (course_id, term_id, class_name);
create index exams_term_idx on public.exams (term_id);
create index exams_room_idx on public.exams (classroom_id, campus_id);

create table public.knowledge_base (
    id uuid primary key default gen_random_uuid(),
    campus_id uuid references public.campuses on delete restrict,
    title text not null,
    category text not null,
    content text not null,
    keywords text[] not null default '{}',
    source_url text,
    source_name text,
    language text not null check (language in ('id', 'en')),
    is_published boolean not null default false,
    is_synthetic boolean not null default true,
    updated_at timestamptz not null default now()
);
create index knowledge_base_campus_idx on public.knowledge_base (campus_id);

create table public.conversations (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null default auth.uid() references public.profiles on delete cascade,
    title text not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
create index conversations_owner_idx on public.conversations (user_id, updated_at desc);

create table public.messages (
    id uuid primary key default gen_random_uuid(),
    conversation_id uuid not null references public.conversations on delete cascade,
    role text not null check (role in ('user', 'assistant')),
    content text not null check (btrim(content) <> ''),
    metadata jsonb not null default '{}' check (jsonb_typeof(metadata) = 'object'),
    created_at timestamptz not null default now()
);
create index messages_conversation_idx on public.messages (conversation_id, created_at);

create table public.notification_preferences (
    user_id uuid primary key default auth.uid() references public.profiles on delete cascade,
    push_enabled boolean not null default false,
    lead_minutes integer not null default 1440 check (lead_minutes >= 0)
);

create table campus_private.server_sessions (
    id uuid primary key default gen_random_uuid(),
    session_token_hash text not null unique,
    user_id uuid references public.profiles on delete cascade,
    session_data jsonb not null default '{}' check (jsonb_typeof(session_data) = 'object'),
    created_at timestamptz not null default now(),
    expires_at timestamptz not null,
    check (expires_at > created_at)
);
create index server_sessions_expiry_idx on campus_private.server_sessions (expires_at);
create index server_sessions_user_idx on campus_private.server_sessions (user_id);

create table campus_private.ai_usage_counters (
    id uuid primary key default gen_random_uuid(),
    scope text not null check (scope in ('guest_session', 'guest_ip', 'student', 'global')),
    subject_key text not null check (btrim(subject_key) <> ''),
    window_start timestamptz not null,
    request_count bigint not null default 0 check (request_count >= 0),
    unique (scope, subject_key, window_start)
);
create index ai_usage_counters_window_idx on campus_private.ai_usage_counters (window_start);

alter table campus_private.server_sessions enable row level security;
alter table campus_private.ai_usage_counters enable row level security;
revoke all on all tables in schema campus_private from public, anon, authenticated, service_role;

-- Fail closed even between the schema and policy migrations.
do $$
declare
    table_name text;
begin
    foreach table_name in array array[
        'profiles', 'campuses', 'buildings', 'floor_plans', 'classrooms',
        'study_programs', 'students', 'courses', 'academic_terms', 'enrollments',
        'grades', 'assignments', 'student_assignments', 'achievements',
        'class_schedules', 'exams', 'knowledge_base', 'conversations', 'messages',
        'notification_preferences'
    ] loop
        execute format('alter table public.%I enable row level security', table_name);
        execute format(
            'revoke all on public.%I from public, anon, authenticated, service_role', table_name
        );
    end loop;
end;
$$;

commit;
