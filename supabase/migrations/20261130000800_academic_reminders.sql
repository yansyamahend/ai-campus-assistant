begin;

-- Optional migration 003 defines an incompatible reminders table. Fail closed.
do $$
begin
    if to_regclass('public.reminders') is not null
        or to_regclass('public.push_subscriptions') is not null
        or to_regclass('campus_private.notification_logs') is not null then
        raise exception 'Optional reminder migration 003 is incompatible with migration 008';
    end if;
end;
$$;

create table public.reminders (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references public.profiles on delete cascade,
    slot smallint not null check (slot between 1 and 50),
    title text not null check (char_length(title) between 1 and 120
        and title ~ '[^[:space:]]' and title !~ '[[:cntrl:]]'),
    category text not null check (category in ('study', 'assignment', 'exam', 'other')),
    due_at timestamptz not null,
    remind_at timestamptz not null,
    status text not null default 'pending' check (status in ('pending', 'cancelled')),
    check (isfinite(remind_at) and isfinite(due_at)
        and remind_at >= timestamptz '2000-01-01 00:00+00'
        and due_at < timestamptz '2101-01-01 00:00+00'
        and remind_at <= due_at),
    unique (user_id, slot)
);

-- Retain only opaque replay receipts, including after a reminder is deleted.
create table campus_private.reminder_receipts (
    user_id uuid not null references public.profiles on delete cascade,
    request_id uuid not null,
    slot smallint not null check (slot between 1 and 100),
    expires_at timestamptz not null,
    primary key (user_id, request_id),
    unique (user_id, slot)
);

alter table public.reminders enable row level security;
alter table campus_private.reminder_receipts enable row level security;
revoke all on public.reminders, campus_private.reminder_receipts
    from public, anon, authenticated, service_role, campus_ai_app, campus_chat_app, campus_session_app;

grant select (id,user_id,title,category,due_at,remind_at,status), delete on public.reminders to authenticated;
grant update (title,category,due_at,remind_at,status) on public.reminders to authenticated;
create policy own_reminders on public.reminders for all to authenticated
    using (user_id = (select auth.uid()) and (select campus_private.is_active_user())
        and not (select campus_private.is_admin()))
    with check (user_id = (select auth.uid()) and (select campus_private.is_active_user())
        and not (select campus_private.is_admin()));

create role campus_reminder_writer nologin noinherit nosuperuser nocreatedb nocreaterole noreplication nobypassrls;
grant campus_reminder_writer to current_user;
grant usage on schema public, campus_private to campus_reminder_writer;
grant create on schema campus_private to campus_reminder_writer;
grant select (session_token_hash,user_id,expires_at) on campus_private.server_sessions to campus_reminder_writer;
grant select (id,role,is_active) on public.profiles to campus_reminder_writer;
create policy reminder_writer_session on campus_private.server_sessions for select to campus_reminder_writer
    using (expires_at > statement_timestamp());
create policy reminder_writer_profile on public.profiles for select to campus_reminder_writer
    using (is_active and role = 'student');
grant select (id,user_id,slot), insert (user_id,slot,title,category,due_at,remind_at)
    on public.reminders to campus_reminder_writer;
grant select, insert, delete on campus_private.reminder_receipts to campus_reminder_writer;
-- Only this NOLOGIN owner has these grants. The function below sets
-- the local owner from a live server session before touching either table.
create policy reminder_writer_select on public.reminders for select to campus_reminder_writer
    using (user_id::text = current_setting('campus.reminder_actor', true));
create policy reminder_writer_insert on public.reminders for insert to campus_reminder_writer
    with check (user_id::text = current_setting('campus.reminder_actor', true));
create policy receipt_writer on campus_private.reminder_receipts for all to campus_reminder_writer
    using (user_id::text = current_setting('campus.reminder_actor', true))
    with check (user_id::text = current_setting('campus.reminder_actor', true));

create function campus_private.create_personal_reminder(
    p_session_hash text, p_request uuid, p_title text, p_category text,
    p_remind_at timestamptz, p_due_at timestamptz
) returns table(id uuid)
language plpgsql security definer set search_path = ''
as $$
declare
    actor uuid;
    reminder_slot smallint;
    receipt_slot smallint;
begin
    select s.user_id into actor
    from campus_private.server_sessions s join public.profiles p on p.id = s.user_id
    where p_session_hash ~ '^[0-9a-f]{64}$' and s.session_token_hash = p_session_hash
        and s.expires_at > statement_timestamp() and p.is_active and p.role = 'student';
    if actor is null then
        raise sqlstate 'PT403' using message = 'An active student session is required';
    end if;
    if p_request is null then
        raise sqlstate 'PT400' using message = 'A request ID is required';
    end if;

    -- Bind the RLS setting to the verified session, overwriting any caller value.
    perform pg_catalog.set_config('campus.reminder_actor', actor::text, true);
    perform pg_catalog.pg_advisory_xact_lock(862008, pg_catalog.hashtext(actor::text));
    delete from campus_private.reminder_receipts r
    where r.user_id = actor and r.expires_at <= statement_timestamp();
    if exists (select 1 from campus_private.reminder_receipts r
               where r.user_id = actor and r.request_id = p_request) then
        raise sqlstate 'PT409' using message = 'Reminder request already consumed';
    end if;

    select s.n into reminder_slot from pg_catalog.generate_series(1,50) s(n)
    where not exists (select 1 from public.reminders r where r.user_id = actor and r.slot = s.n)
    order by s.n limit 1;
    if reminder_slot is null then
        raise sqlstate 'PT409' using message = 'Reminder storage limit reached';
    end if;
    select s.n into receipt_slot from pg_catalog.generate_series(1,100) s(n)
    where not exists (select 1 from campus_private.reminder_receipts r where r.user_id = actor and r.slot = s.n)
    order by s.n limit 1;
    if receipt_slot is null then
        raise sqlstate 'PT429' using message = 'Reminder creation rate limit reached';
    end if;

    insert into campus_private.reminder_receipts (user_id,request_id,slot,expires_at)
    values (actor,p_request,receipt_slot,statement_timestamp() + interval '10 minutes');
    return query
    insert into public.reminders as r (user_id,slot,title,category,remind_at,due_at)
    values (actor,reminder_slot,p_title,p_category,p_remind_at,p_due_at)
    returning r.id;

    -- RETURN QUERY queues the result and execution continues here. On error,
    -- transaction or savepoint rollback discards the local actor and writes.
    perform pg_catalog.set_config('campus.reminder_actor', '', true);
end;
$$;

revoke all on function campus_private.create_personal_reminder(text,uuid,text,text,timestamptz,timestamptz)
    from public, anon, authenticated, service_role, campus_ai_app, campus_chat_app, campus_session_app;
grant execute on function campus_private.create_personal_reminder(text,uuid,text,text,timestamptz,timestamptz) to campus_session_app;
alter function campus_private.create_personal_reminder(text,uuid,text,text,timestamptz,timestamptz) owner to campus_reminder_writer;
revoke create on schema campus_private from campus_reminder_writer;
revoke campus_reminder_writer from current_user;

commit;
