begin;

-- The dashboard has no account editing feature. Account operations remain with the operator.
revoke update on public.profiles from authenticated;
revoke update (full_name, is_active) on public.profiles from authenticated;
drop policy admin_update_profiles on public.profiles;

revoke delete, truncate on public.students, public.enrollments, public.academic_terms, public.assignments
    from public, anon, authenticated, service_role;
revoke update on public.students, public.enrollments, public.grades, public.assignments,
    public.student_assignments, public.achievements, public.class_schedules, public.exams from authenticated;
grant update (nim, class_name, enrollment_year, semester, academic_status) on public.students to authenticated;
grant update (final_letter, final_grade_points) on public.enrollments to authenticated;
grant update (assessment_type, assessment_name, score) on public.grades to authenticated;
grant update (title, due_at) on public.assignments to authenticated;
grant update (status) on public.student_assignments to authenticated;
grant update (title, date, tak_points, category) on public.achievements to authenticated;
grant update (classroom_id, starts_at, ends_at) on public.class_schedules to authenticated;
grant update (classroom_id, starts_at, ends_at, exam_type) on public.exams to authenticated;

-- Owned by the trusted migration operator. Expose only an active, marked student's ID and label.
create view public.campus_synthetic_accounts with (security_barrier = true) as
select p.id, p.full_name
from public.profiles p join auth.users u on u.id = p.id
where (select campus_private.is_admin()) and p.is_active and p.role = 'student'
    and lower(u.email) in ('student01@campus.example', 'student02@campus.example')
    and u.raw_app_meta_data->>'campus_ai_synthetic_m13' = lower(u.email);

revoke all on public.campus_synthetic_accounts from public, anon, authenticated, service_role;
grant select on public.campus_synthetic_accounts to authenticated;

create function campus_private.require_marked_student()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    if not exists (select 1 from public.campus_synthetic_accounts a where a.id = new.user_id) then
        raise sqlstate '42501' using message = 'An active marked synthetic student is required';
    end if;
    return new;
end;
$$;

create trigger require_marked_student
    before insert on public.students for each row when (current_user = 'authenticated')
    execute function campus_private.require_marked_student();
revoke all on function campus_private.require_marked_student() from public, anon, authenticated, service_role;

-- Direct API writers can save drafts and delete draft rows. The database owns revision timestamps.
revoke insert, update on public.knowledge_base from authenticated;
grant insert (id, campus_id, title, category, content, keywords, source_url, source_name, language, is_synthetic)
    on public.knowledge_base to authenticated;
grant update (campus_id, title, category, content, keywords, source_url, source_name, language)
    on public.knowledge_base to authenticated;
create policy delete_draft_only on public.knowledge_base as restrictive
    for delete to authenticated using (not is_published);

create function campus_private.save_knowledge_draft()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    new.is_published := false;
    new.updated_at := clock_timestamp();
    if tg_op = 'UPDATE' and isfinite(old.updated_at) then
        new.updated_at := greatest(new.updated_at, old.updated_at + interval '1 microsecond');
    end if;
    return new;
end;
$$;

create trigger save_knowledge_draft
    before insert or update on public.knowledge_base for each row when (current_user = 'authenticated')
    execute function campus_private.save_knowledge_draft();
revoke all on function campus_private.save_knowledge_draft() from public, anon, authenticated, service_role;

-- Only the existing Flask session runtime can invoke this specific transition.
create role campus_publish_owner nologin noinherit nosuperuser nocreatedb nocreaterole noreplication nobypassrls;
grant campus_publish_owner to current_user;
grant usage on schema campus_private, public to campus_publish_owner;
grant create on schema campus_private to campus_publish_owner;
grant select (session_token_hash, user_id, expires_at)
    on campus_private.server_sessions to campus_publish_owner;
grant select (id, role, is_active) on public.profiles to campus_publish_owner;
grant select (id, code) on public.campuses to campus_publish_owner;
grant select (id, updated_at, is_published, is_synthetic, campus_id, source_name, source_url),
    update (is_published, updated_at) on public.knowledge_base to campus_publish_owner;
create policy publication_session_read on campus_private.server_sessions for select to campus_publish_owner
    using (expires_at > statement_timestamp());
create policy publication_admin_read on public.profiles for select to campus_publish_owner
    using (is_active and role = 'admin');
create policy publication_campus_read on public.campuses for select to campus_publish_owner using (true);
create policy publication_article_read on public.knowledge_base for select to campus_publish_owner using (true);
create policy publication_article_update on public.knowledge_base for update to campus_publish_owner
    using (true) with check (true);

create function campus_private.set_knowledge_publication(
    p_session_hash text, p_actor uuid, p_article uuid, p_revision timestamptz, p_publish boolean
) returns text
language sql security definer
set search_path = ''
as $$
    with authorized as materialized (
        select 1 from campus_private.server_sessions s join public.profiles p on p.id = s.user_id
        where p_session_hash ~ '^[0-9a-f]{64}$' and s.session_token_hash = p_session_hash
            and p.id = p_actor and s.expires_at > statement_timestamp() and p.is_active and p.role = 'admin'
    ), changed as (
        update public.knowledge_base k
        set is_published = p_publish,
            updated_at = greatest(clock_timestamp(), k.updated_at + interval '1 microsecond')
        where exists (select 1 from authorized)
            and k.id = p_article and k.updated_at = p_revision and k.is_published <> p_publish
            and (not p_publish or (
                not k.is_synthetic and k.source_name ~ '[^[:space:]]'
                and char_length(k.source_url) <= 2048
                and k.source_url ~* '^https://([a-z0-9-]+[.])+[a-z][a-z0-9-]*(:443)?([/?].*)?$'
                and k.source_url !~ '[[:space:][:cntrl:]#]' and strpos(k.source_url, chr(92)) = 0
                and (k.campus_id is null or exists (
                    select 1 from public.campuses c where c.id = k.campus_id
                        and c.code ~ '[^[:space:]]' and c.code !~* '^[[:space:]]*demo($|[-[:space:]])'
                ))
            ))
        returning 1
    )
    select case when exists (select 1 from changed) then 'changed'
        when exists (select 1 from authorized) then 'conflict'
        else 'denied' end;
$$;

revoke all on function campus_private.set_knowledge_publication(text,uuid,uuid,timestamptz,boolean)
    from public, anon, authenticated, service_role, campus_ai_app, campus_chat_app;
grant execute on function campus_private.set_knowledge_publication(text,uuid,uuid,timestamptz,boolean)
    to campus_session_app;
alter function campus_private.set_knowledge_publication(text,uuid,uuid,timestamptz,boolean)
    owner to campus_publish_owner;
revoke create on schema campus_private from campus_publish_owner;
revoke campus_publish_owner from current_user;

-- One row per account serializes creation, survives deletion/restart, and expires by UTC day.
create table campus_private.conversation_creation_windows (
    user_id uuid primary key references public.profiles on delete cascade,
    window_day date not null,
    creations integer not null check (creations between 1 and 30)
);
alter table campus_private.conversation_creation_windows enable row level security;
revoke all on campus_private.conversation_creation_windows from public, anon, authenticated, service_role,
    campus_session_app, campus_ai_app, campus_chat_app;

create function campus_private.check_conversation_title()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    if new.title !~ '[^[:space:]]' or new.title ~ '[[:cntrl:]]' or char_length(new.title) > 120 then
        raise check_violation using message = 'Invalid conversation title';
    end if;
    return new;
end;
$$;

create trigger check_conversation_title before insert or update of title on public.conversations
    for each row execute function campus_private.check_conversation_title();
revoke all on function campus_private.check_conversation_title() from public, anon, authenticated, service_role;

-- Owned by the same trusted core operator as the counter table. No runtime can execute it directly.
create function campus_private.limit_conversation_creation()
returns trigger
language plpgsql security definer
set search_path = ''
as $$
declare
    today date := (statement_timestamp() at time zone 'UTC')::date;
begin
    if new.user_id is distinct from auth.uid() or not exists (
        select 1 from public.profiles p where p.id = new.user_id and p.is_active and p.role = 'student'
    ) then
        raise sqlstate '42501' using message = 'An active student is required';
    end if;

    insert into campus_private.conversation_creation_windows as quota (user_id, window_day, creations)
    values (new.user_id, today, 1)
    on conflict (user_id) do update
        set window_day = excluded.window_day,
            creations = case when quota.window_day = excluded.window_day then quota.creations + 1 else 1 end
        where quota.window_day < excluded.window_day
            or (quota.window_day = excluded.window_day and quota.creations < 30);
    if not found then
        raise sqlstate 'PT429' using message = 'Daily conversation creation limit reached';
    end if;

    if (select count(*) from (
        select 1 from public.conversations c where c.user_id = new.user_id limit 100
    ) saved) >= 100 then
        raise sqlstate 'PT409' using message = 'Saved conversation limit reached';
    end if;
    return new;
end;
$$;

create trigger limit_conversation_creation before insert on public.conversations
    for each row when (current_user = 'authenticated') execute function campus_private.limit_conversation_creation();
revoke all on function campus_private.limit_conversation_creation()
    from public, anon, authenticated, service_role, campus_session_app, campus_ai_app, campus_chat_app;

commit;
