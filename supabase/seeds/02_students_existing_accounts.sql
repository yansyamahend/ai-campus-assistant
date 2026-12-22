begin;

-- Fill these UUIDs only after M1.3 provisions two dedicated synthetic users
-- with active student profiles. The seed aborts if the prerequisites are absent.
do $$
declare
    student_a_user_id uuid := null;
    student_b_user_id uuid := null;
    north_campus constant uuid := '10000000-0000-4000-8000-000000000001';
    north_room constant uuid := '30000000-0000-4000-8000-000000000001';
    north_program constant uuid := '40000000-0000-4000-8000-000000000001';
    north_course constant uuid := '50000000-0000-4000-8000-000000000001';
    demo_term constant uuid := '70000000-0000-4000-8000-000000000001';
    fixture record;
begin
    if student_a_user_id is null or student_b_user_id is null or student_a_user_id = student_b_user_id then
        raise exception 'Supply two distinct synthetic student profile UUIDs';
    end if;

    if (select count(*) from public.profiles
        where id in (student_a_user_id, student_b_user_id) and role = 'student' and is_active) <> 2 then
        raise exception 'Both accounts must already have active student profiles';
    end if;

    insert into public.academic_terms (id, year, term, starts_at, ends_at)
    values (demo_term, 2099, 1, '2099-01-01 00:00+00', '2099-06-01 00:00+00')
    on conflict (id) do nothing;

    for fixture in select * from (values
        (student_a_user_id, 'DEMO-NIM-A', 'DEMO-A',
         '71000000-0000-4000-8000-000000000001'::uuid, '72000000-0000-4000-8000-000000000001'::uuid,
         '73000000-0000-4000-8000-000000000001'::uuid, '74000000-0000-4000-8000-000000000001'::uuid,
         '75000000-0000-4000-8000-000000000001'::uuid, '76000000-0000-4000-8000-000000000001'::uuid,
         'A', 4, 92, '2099-04-03 01:00+00'::timestamptz),
        (student_b_user_id, 'DEMO-NIM-B', 'DEMO-B',
         '71000000-0000-4000-8000-000000000002'::uuid, '72000000-0000-4000-8000-000000000002'::uuid,
         '73000000-0000-4000-8000-000000000002'::uuid, '74000000-0000-4000-8000-000000000002'::uuid,
         '75000000-0000-4000-8000-000000000002'::uuid, '76000000-0000-4000-8000-000000000002'::uuid,
         'B', 3, 81, '2099-04-04 01:00+00'::timestamptz)
    ) as fixtures (user_id, nim, section, student_id, enrollment_id, assignment_id, achievement_id,
                   schedule_id, exam_id, letter, points, score, starts_at)
    loop
        insert into public.students
            (id, user_id, nim, campus_id, program_id, class_name, enrollment_year, semester, academic_status)
        values (fixture.student_id, fixture.user_id, fixture.nim, north_campus, north_program, fixture.section,
                2099, 1, 'active')
        on conflict (id) do nothing;

        if not exists (select 1 from public.students
                       where id = fixture.student_id and user_id = fixture.user_id and nim = fixture.nim) then
            raise exception 'Existing student seed belongs to a different account or NIM';
        end if;

        insert into public.enrollments
            (id, student_id, course_id, campus_id, term_id, class_name, final_letter, final_grade_points)
        values (fixture.enrollment_id, fixture.student_id, north_course, north_campus, demo_term, fixture.section,
                fixture.letter, fixture.points)
        on conflict (id) do nothing;

        insert into public.grades (enrollment_id, assessment_type, assessment_name, score)
        values (fixture.enrollment_id, 'exam', 'Synthetic assessment', fixture.score)
        on conflict (enrollment_id, assessment_type, assessment_name) do nothing;

        insert into public.assignments (id, course_id, term_id, class_name, title, due_at)
        values (fixture.assignment_id, north_course, demo_term, fixture.section, 'Synthetic assignment', fixture.starts_at)
        on conflict (id) do nothing;

        insert into public.student_assignments (assignment_id, student_id, course_id, term_id, class_name, status)
        values (fixture.assignment_id, fixture.student_id, north_course, demo_term, fixture.section, 'pending')
        on conflict (assignment_id, student_id) do nothing;

        insert into public.achievements (id, student_id, title, date, tak_points, category)
        values (fixture.achievement_id, fixture.student_id, 'Synthetic achievement', date '2099-03-01', 5, 'workshop')
        on conflict (id) do nothing;

        insert into public.class_schedules (id, course_id, campus_id, term_id, class_name, classroom_id, starts_at, ends_at)
        values (fixture.schedule_id, north_course, north_campus, demo_term, fixture.section, north_room,
                fixture.starts_at, fixture.starts_at + interval '1 hour')
        on conflict (id) do nothing;

        insert into public.exams
            (id, course_id, campus_id, term_id, class_name, classroom_id, starts_at, ends_at, exam_type)
        values (fixture.exam_id, north_course, north_campus, demo_term, fixture.section, north_room,
                fixture.starts_at + interval '7 days', fixture.starts_at + interval '7 days 1 hour', 'final')
        on conflict (id) do nothing;
    end loop;
end;
$$;

commit;
