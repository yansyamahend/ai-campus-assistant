begin;

alter table public.messages drop constraint message_turn_shape,
    add constraint message_turn_shape check (
        (turn_id is null and kind is null and display_references is null) or
        (turn_id is not null and kind is not null and kind in ('public', 'academic', 'reminder')
         and display_references is not null and jsonb_typeof(display_references) = 'array'
         and (kind <> 'reminder' or display_references = '[]'::jsonb))
    );

-- The existing begin function recognizes completed pairs of any kind, but
-- selects only public pairs for model context. This writer shares its lock and
-- the unique conversation/turn/role index with both existing kinds.
create function campus_private.append_reminder_turn(
    p_student uuid, p_conversation uuid, p_request uuid, p_fingerprint text,
    p_question text, p_display text
) returns boolean
language plpgsql security definer
set search_path = ''
as $$
declare
    written_at timestamptz := pg_catalog.clock_timestamp();
begin
    if not campus_private.chat_turn_owned(p_student, p_conversation) then
        return false;
    end if;
    if not pg_catalog.pg_try_advisory_xact_lock(pg_catalog.hashtextextended(p_conversation::text, 671404)) then
        return false;
    end if;
    if p_request is null or p_fingerprint is null or p_fingerprint !~ '^[0-9a-f]{64}$'
        or p_question is null or length(btrim(p_question)) not between 1 and 2000
        or p_display is null or length(btrim(p_display)) not between 1 and 1000 then
        raise exception 'Invalid private reminder turn' using errcode = '22023';
    end if;

    update public.conversations c set updated_at = greatest(written_at, c.updated_at)
    where c.id = p_conversation and c.user_id = p_student;
    if not found then
        return false;
    end if;

    insert into public.messages (
        conversation_id, role, content, metadata, created_at, turn_id, kind, display_references
    ) values
        (p_conversation, 'user', p_question, jsonb_build_object('fingerprint', p_fingerprint),
         written_at, p_request, 'reminder', '[]'::jsonb),
        (p_conversation, 'assistant', p_display, '{}'::jsonb,
         written_at + interval '1 microsecond', p_request, 'reminder', '[]'::jsonb);
    return true;
end;
$$;

revoke all on function campus_private.append_reminder_turn(uuid, uuid, uuid, text, text, text)
    from public, anon, authenticated, service_role, campus_session_app, campus_ai_app, campus_chat_app;
grant execute on function campus_private.append_reminder_turn(uuid, uuid, uuid, text, text, text)
    to campus_chat_app;
grant campus_chat_owner to current_user;
grant create on schema campus_private to campus_chat_owner;
alter function campus_private.append_reminder_turn(uuid, uuid, uuid, text, text, text)
    owner to campus_chat_owner;
revoke create on schema campus_private from campus_chat_owner;
revoke campus_chat_owner from current_user;

commit;
