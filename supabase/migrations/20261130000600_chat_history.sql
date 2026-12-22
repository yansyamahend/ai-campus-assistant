begin;

drop policy append_own_messages on public.messages;
revoke insert (conversation_id, role, content, metadata) on public.messages from authenticated;
revoke all on public.messages from public, anon, authenticated, service_role;
revoke update (updated_at) on public.conversations from authenticated;

-- Legacy rows keep their original values. Only the restricted writer can set kind and turn_id.
alter table public.messages
    add column turn_id uuid,
    add column kind text,
    add column display_references jsonb,
    add constraint message_turn_shape check (
        (turn_id is null and kind is null and display_references is null) or
        (turn_id is not null and kind is not null and kind in ('public', 'academic') and
         display_references is not null and jsonb_typeof(display_references) = 'array')
    );

grant select (id, conversation_id, role, content, created_at, kind, display_references)
    on public.messages to authenticated;
create unique index messages_turn_role_idx on public.messages (conversation_id, turn_id, role)
    where turn_id is not null;
create index messages_history_page_idx on public.messages (conversation_id, created_at desc, id desc);
create index messages_public_context_idx on public.messages (
    conversation_id, (metadata->>'campus_key'), created_at desc, turn_id desc
) where kind = 'public' and role = 'user';

alter policy own_conversation on public.conversations
    using ((select campus_private.is_active_user()) and not (select campus_private.is_admin())
           and user_id = (select auth.uid()))
    with check ((select campus_private.is_active_user()) and not (select campus_private.is_admin())
                and user_id = (select auth.uid()));

create role campus_chat_app nologin noinherit nosuperuser nocreatedb nocreaterole noreplication nobypassrls;
create role campus_chat_owner nologin noinherit nosuperuser nocreatedb nocreaterole noreplication nobypassrls;
grant campus_chat_owner to current_user;
grant usage on schema campus_private to campus_chat_app, campus_chat_owner;
grant usage on schema public to campus_chat_owner;
grant create on schema campus_private to campus_chat_owner;

grant select (id, role, is_active) on public.profiles to campus_chat_owner;
grant select (id, user_id, updated_at), update (updated_at) on public.conversations to campus_chat_owner;
grant select (conversation_id, role, content, metadata, created_at, turn_id, kind, display_references),
    insert (conversation_id, role, content, metadata, created_at, turn_id, kind, display_references)
    on public.messages to campus_chat_owner;

create policy chat_writer_profile on public.profiles for select to campus_chat_owner
    using (id = nullif(current_setting('campus.history_student', true), '')::uuid
           and is_active and role = 'student');
create policy chat_writer_conversation_read on public.conversations for select to campus_chat_owner
    using (user_id = nullif(current_setting('campus.history_student', true), '')::uuid);
create policy chat_writer_conversation_update on public.conversations for update to campus_chat_owner
    using (user_id = nullif(current_setting('campus.history_student', true), '')::uuid)
    with check (user_id = nullif(current_setting('campus.history_student', true), '')::uuid);
create policy chat_writer_message_read on public.messages for select to campus_chat_owner
    using (kind is not null and exists (
        select 1 from public.conversations c where c.id = messages.conversation_id
    ));
create policy chat_writer_message_insert on public.messages for insert to campus_chat_owner
    with check (kind is not null and exists (
        select 1 from public.conversations c where c.id = messages.conversation_id
    ));

-- Only the function owner can invoke this helper. API users never set the writer's identity.
create function campus_private.chat_turn_owned(p_student uuid, p_conversation uuid)
returns boolean language plpgsql
set search_path = ''
as $$
begin
    perform pg_catalog.set_config('campus.history_student', coalesce(p_student::text, ''), true);
    return exists (select 1 from public.profiles p where p.id = p_student and p.is_active and p.role = 'student')
        and exists (select 1 from public.conversations c where c.id = p_conversation and c.user_id = p_student);
end;
$$;

create function campus_private.begin_chat_turn(
    p_student uuid, p_conversation uuid, p_request uuid, p_fingerprint text, p_campus_key text
) returns jsonb
language plpgsql security definer
set search_path = ''
as $$
declare
    saved record;
    prior_turns jsonb := '[]'::jsonb;
begin
    if p_request is null or p_fingerprint is null or p_fingerprint !~ '^[0-9a-f]{64}$'
        or (p_campus_key is not null and p_campus_key !~ '^[0-9a-f]{64}$') then
        raise exception 'Invalid chat turn' using errcode = '22023';
    end if;
    if not campus_private.chat_turn_owned(p_student, p_conversation) then
        return '{"status":"missing"}'::jsonb;
    end if;
    if not pg_catalog.pg_try_advisory_xact_lock(pg_catalog.hashtextextended(p_conversation::text, 671404)) then
        return '{"status":"busy"}'::jsonb;
    end if;

    select u.metadata->>'fingerprint' as fingerprint, a.kind, a.content, a.display_references into saved
    from public.messages u join public.messages a
      on a.conversation_id = u.conversation_id and a.turn_id = u.turn_id and a.role = 'assistant' and a.kind = u.kind
    where u.conversation_id = p_conversation and u.turn_id = p_request and u.role = 'user';
    if found then
        if saved.fingerprint is distinct from p_fingerprint then
            return '{"status":"conflict"}'::jsonb;
        end if;
        return jsonb_build_object('status', 'saved', 'kind', saved.kind, 'answer', saved.content,
                                  'references', saved.display_references);
    end if;

    if p_campus_key is not null then
        select coalesce(jsonb_agg(jsonb_build_array(recent.question, recent.answer)
                                  order by recent.created_at, recent.turn_id), '[]'::jsonb)
        into prior_turns
        from (
            select u.content as question, a.content as answer, u.created_at, u.turn_id
            from public.messages u join public.messages a
              on a.conversation_id = u.conversation_id and a.turn_id = u.turn_id
              and a.role = 'assistant' and a.kind = 'public'
            where u.conversation_id = p_conversation and u.role = 'user' and u.kind = 'public'
              and u.metadata->>'campus_key' = p_campus_key
            order by u.created_at desc, u.turn_id desc limit 4
        ) recent;
    end if;
    return jsonb_build_object('status', 'ready', 'turns', prior_turns);
end;
$$;

create function campus_private.append_chat_turn(
    p_student uuid, p_conversation uuid, p_request uuid, p_fingerprint text, p_campus_key text,
    p_question text, p_answer text, p_references jsonb
) returns boolean
language plpgsql security definer
set search_path = ''
as $$
declare
    turn_kind text := case when p_campus_key is null then 'academic' else 'public' end;
    written_at timestamptz := clock_timestamp();
begin
    if not campus_private.chat_turn_owned(p_student, p_conversation) then
        return false;
    end if;
    if not pg_catalog.pg_try_advisory_xact_lock(pg_catalog.hashtextextended(p_conversation::text, 671404)) then
        return false;
    end if;
    if p_request is null or p_fingerprint is null or p_fingerprint !~ '^[0-9a-f]{64}$'
        or p_references is null or jsonb_typeof(p_references) <> 'array' then
        raise exception 'Invalid chat turn' using errcode = '22023';
    end if;
    if turn_kind = 'academic' then
        if p_question is not null or p_answer is not null or p_references <> '[]'::jsonb then
            raise exception 'Invalid academic marker' using errcode = '22023';
        end if;
        p_question := 'Academic lookup';
        p_answer := 'Use My academic records for a fresh lookup.';
    elsif p_campus_key !~ '^[0-9a-f]{64}$'
        or p_question is null or length(btrim(p_question)) not between 1 and 2000
        or p_answer is null or length(btrim(p_answer)) not between 1 and 4000
        or jsonb_array_length(p_references) > 6 or octet_length(p_references::text) > 8192 then
        raise exception 'Invalid public turn' using errcode = '22023';
    end if;

    -- The update takes the row lock late. A concurrent deletion wins before this point,
    -- or waits for the pair to commit and then cascades to both messages.
    update public.conversations c set updated_at = greatest(written_at, c.updated_at)
    where c.id = p_conversation and c.user_id = p_student;
    if not found then
        return false;
    end if;

    insert into public.messages (
        conversation_id, role, content, metadata, created_at, turn_id, kind, display_references
    ) values
        (p_conversation, 'user', p_question,
         jsonb_build_object('fingerprint', p_fingerprint, 'campus_key', p_campus_key),
         written_at, p_request, turn_kind, '[]'::jsonb),
        (p_conversation, 'assistant', p_answer, '{}'::jsonb,
         written_at + interval '1 microsecond', p_request, turn_kind, p_references);
    return true;
end;
$$;

revoke all on function campus_private.chat_turn_owned(uuid, uuid),
    campus_private.begin_chat_turn(uuid, uuid, uuid, text, text),
    campus_private.append_chat_turn(uuid, uuid, uuid, text, text, text, text, jsonb)
    from public, anon, authenticated, service_role, campus_session_app, campus_ai_app, campus_chat_app;
grant execute on function campus_private.begin_chat_turn(uuid, uuid, uuid, text, text),
    campus_private.append_chat_turn(uuid, uuid, uuid, text, text, text, text, jsonb)
    to campus_chat_app;
alter function campus_private.chat_turn_owned(uuid, uuid) owner to campus_chat_owner;
alter function campus_private.begin_chat_turn(uuid, uuid, uuid, text, text) owner to campus_chat_owner;
alter function campus_private.append_chat_turn(uuid, uuid, uuid, text, text, text, text, jsonb)
    owner to campus_chat_owner;
revoke create on schema campus_private from campus_chat_owner;
revoke campus_chat_owner from current_user;

commit;
