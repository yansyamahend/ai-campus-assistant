begin;

-- Run both core migrations as the same trusted owner. These functions read
-- profiles as their owner to avoid re-entering the profiles policies.
create function campus_private.is_active_user()
returns boolean
language sql stable security definer
set search_path = ''
as $$
    select exists (
        select 1 from public.profiles
        where id = (select auth.uid()) and is_active
    );
$$;

create function campus_private.is_admin()
returns boolean
language sql stable security definer
set search_path = ''
as $$
    select exists (
        select 1 from public.profiles
        where id = (select auth.uid()) and is_active and role = 'admin'
    );
$$;

revoke all on function campus_private.is_active_user(), campus_private.is_admin()
    from public, anon, authenticated, service_role;
grant usage on schema campus_private to authenticated;
grant execute on function campus_private.is_active_user(), campus_private.is_admin() to authenticated;

grant usage on schema public to anon, authenticated, service_role;
grant select on public.profiles to authenticated;
grant update (full_name, is_active) on public.profiles to authenticated;
-- Server-only account provisioning. This role bypasses RLS and is trusted.
grant select, insert on public.profiles to service_role;
grant update (full_name, role, is_active) on public.profiles to service_role;

create policy own_profile on public.profiles for select to authenticated
    using ((select campus_private.is_active_user()) and id = (select auth.uid()));
create policy admin_read_profiles on public.profiles for select to authenticated
    using ((select campus_private.is_admin()));
create policy admin_update_profiles on public.profiles for update to authenticated
    using ((select campus_private.is_admin())) with check ((select campus_private.is_admin()));

do $$
declare
    table_name text;
begin
    foreach table_name in array array[
        'campuses', 'buildings', 'floor_plans', 'classrooms', 'study_programs', 'courses'
    ] loop
        execute format('grant select on public.%I to anon, authenticated', table_name);
        execute format(
            'create policy public_catalog on public.%I for select to anon, authenticated using (true)',
            table_name
        );
    end loop;

    foreach table_name in array array[
        'campuses', 'buildings', 'floor_plans', 'classrooms', 'study_programs', 'courses',
        'students', 'academic_terms', 'enrollments', 'grades', 'assignments',
        'student_assignments', 'achievements', 'class_schedules', 'exams', 'knowledge_base'
    ] loop
        execute format('grant select, insert, update, delete on public.%I to authenticated', table_name);
        execute format(
            'create policy admin_manage on public.%I for all to authenticated
                using ((select campus_private.is_admin()))
                with check ((select campus_private.is_admin()))',
            table_name
        );
    end loop;
end;
$$;

grant select on public.knowledge_base to anon;
create policy published_knowledge on public.knowledge_base for select to anon, authenticated
    using (is_published and not is_synthetic);

-- Lower-level policies follow foreign keys in one direction: child -> owner.
create policy own_student on public.students for select to authenticated
    using ((select campus_private.is_active_user()) and user_id = (select auth.uid()));

create policy own_enrollment on public.enrollments for select to authenticated
    using (exists (select 1 from public.students s where s.id = enrollments.student_id));

create policy enrolled_term on public.academic_terms for select to authenticated
    using (exists (select 1 from public.enrollments e where e.term_id = academic_terms.id));

create policy own_grade on public.grades for select to authenticated
    using (exists (select 1 from public.enrollments e where e.id = grades.enrollment_id));

create policy own_achievement on public.achievements for select to authenticated
    using (exists (select 1 from public.students s where s.id = achievements.student_id));

create policy own_assignment_status on public.student_assignments for select to authenticated
    using (exists (select 1 from public.students s where s.id = student_assignments.student_id));

create policy enrolled_assignment on public.assignments for select to authenticated
    using (exists (
        select 1 from public.enrollments e
        where e.course_id = assignments.course_id and e.term_id = assignments.term_id
            and e.class_name = assignments.class_name
    ));

create policy enrolled_schedule on public.class_schedules for select to authenticated
    using (exists (
        select 1 from public.enrollments e
        join public.students s on s.id = e.student_id
        where e.course_id = class_schedules.course_id and e.term_id = class_schedules.term_id
            and e.class_name = class_schedules.class_name and s.campus_id = class_schedules.campus_id
    ));

create policy enrolled_exam on public.exams for select to authenticated
    using (exists (
        select 1 from public.enrollments e
        join public.students s on s.id = e.student_id
        where e.course_id = exams.course_id and e.term_id = exams.term_id
            and e.class_name = exams.class_name and s.campus_id = exams.campus_id
    ));

grant select, delete on public.conversations to authenticated;
grant insert (title), update (title, updated_at) on public.conversations to authenticated;
create policy own_conversation on public.conversations for all to authenticated
    using ((select campus_private.is_active_user()) and user_id = (select auth.uid()))
    with check ((select campus_private.is_active_user()) and user_id = (select auth.uid()));

grant select on public.messages to authenticated;
grant insert (conversation_id, role, content, metadata) on public.messages to authenticated;
create policy own_messages on public.messages for select to authenticated
    using (exists (select 1 from public.conversations c where c.id = messages.conversation_id));
create policy append_own_messages on public.messages for insert to authenticated
    with check (exists (select 1 from public.conversations c where c.id = messages.conversation_id));

grant select, delete on public.notification_preferences to authenticated;
grant insert (push_enabled, lead_minutes), update (push_enabled, lead_minutes)
    on public.notification_preferences to authenticated;
create policy own_notification_preferences on public.notification_preferences for all to authenticated
    using ((select campus_private.is_active_user()) and user_id = (select auth.uid()))
    with check ((select campus_private.is_active_user()) and user_id = (select auth.uid()));

commit;
