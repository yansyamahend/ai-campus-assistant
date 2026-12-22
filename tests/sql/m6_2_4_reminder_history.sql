-- Run in the disposable migration compatibility fixture.
begin;
set local plpgsql.check_asserts = on;

do $$
begin
    if inet_server_addr() is not null or current_database() <> 'campus_m51_disposable' then
        raise exception 'Use the disposable history fixture';
    end if;
    assert (select relrowsecurity from pg_class where oid = 'public.messages'::regclass);
    assert not has_any_column_privilege('authenticated', 'public.messages', 'INSERT, UPDATE');
    assert not has_any_column_privilege('campus_chat_app', 'public.messages', 'INSERT, UPDATE, SELECT');
    assert (select prosecdef and proconfig = array['search_path=""']
                   and proowner = 'campus_chat_owner'::regrole
            from pg_proc where oid =
            'campus_private.append_reminder_turn(uuid,uuid,uuid,text,text,text)'::regprocedure);
    assert has_function_privilege('campus_chat_app',
        'campus_private.append_reminder_turn(uuid,uuid,uuid,text,text,text)', 'EXECUTE');
    assert not has_function_privilege('authenticated',
        'campus_private.append_reminder_turn(uuid,uuid,uuid,text,text,text)', 'EXECUTE');
    assert not has_function_privilege('campus_session_app',
        'campus_private.append_reminder_turn(uuid,uuid,uuid,text,text,text)', 'EXECUTE');
end;
$$;

insert into public.conversations (id,user_id,title)
values ('88888888-8888-4888-8888-888888888888','11111111-1111-4111-8111-111111111111','History fixture');

set local role campus_chat_app;
do $$
declare
    student constant uuid := '11111111-1111-4111-8111-111111111111';
    other_student constant uuid := '22222222-2222-4222-8222-222222222222';
    chat constant uuid := '88888888-8888-4888-8888-888888888888';
    public_id constant uuid := gen_random_uuid();
    reminder_id constant uuid := gen_random_uuid();
    reply jsonb;
begin
    assert campus_private.begin_chat_turn(student,chat,public_id,repeat('a',64),repeat('c',64))->>'status' = 'ready';
    assert campus_private.append_chat_turn(
        student,chat,public_id,repeat('a',64),repeat('c',64),'Public question','Public reply','[]');
    assert campus_private.begin_chat_turn(student,chat,reminder_id,repeat('b',64),null)->'turns' = '[]';
    assert campus_private.append_reminder_turn(
        student,chat,reminder_id,repeat('b',64),'Private request','Historical preview');
    reply := campus_private.begin_chat_turn(student,chat,reminder_id,repeat('b',64),null);
    assert reply->>'kind' = 'reminder' and reply->>'status' = 'saved';
    assert campus_private.begin_chat_turn(student,chat,reminder_id,repeat('d',64),null)->>'status' = 'conflict';
    assert campus_private.begin_chat_turn(student,chat,gen_random_uuid(),repeat('a',64),repeat('c',64))->'turns'
           = '[["Public question","Public reply"]]'::jsonb;
    assert campus_private.begin_chat_turn(other_student,chat,gen_random_uuid(),repeat('a',64),null)->>'status'
           = 'missing';
    assert not campus_private.append_reminder_turn(other_student,chat,gen_random_uuid(),repeat('a',64),'Denied','Denied');
    begin
        perform campus_private.append_reminder_turn(student,chat,reminder_id,repeat('b',64),'Duplicate','Duplicate');
        raise exception 'Expected shared turn index to reject the duplicate';
    exception when unique_violation then
        null;
    end;
end;
$$;

reset role;
do $$
begin
    assert (select count(*) from public.messages where conversation_id = '88888888-8888-4888-8888-888888888888') = 4;
    delete from public.conversations where id = '88888888-8888-4888-8888-888888888888';
    assert not exists (select from public.messages where conversation_id = '88888888-8888-4888-8888-888888888888');
end;
$$;
rollback;
select 'm624_history_pass';
