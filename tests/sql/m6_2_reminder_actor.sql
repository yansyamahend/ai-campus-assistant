-- Run against the disposable compatibility fixture only. All changes roll back.
begin;
set local plpgsql.check_asserts = on;
do $$
begin
    if inet_server_addr() is not null or current_database() <> 'campus_m51_disposable' then
        raise exception 'Use the fresh disposable reminder fixture';
    end if;
end;
$$;

insert into campus_private.server_sessions (user_id, session_token_hash, created_at, expires_at)
values ('11111111-1111-4111-8111-111111111111', repeat('f',64), now(), now() + interval '1 hour'),
       ('22222222-2222-4222-8222-222222222222', repeat('e',64), now(), now() + interval '1 hour'),
       ('11111111-1111-4111-8111-111111111111', repeat('d',64), now() - interval '2 hours', now() - interval '1 hour');

set local role campus_session_app;
do $$
declare
    request_a constant uuid := 'cccccccc-cccc-4ccc-8ccc-ccccccccccca';
    spoof constant text := '22222222-2222-4222-8222-222222222222';
begin
    perform set_config('campus.reminder_actor', spoof, true);
    -- Fail after setting the verified actor and inserting the receipt.
    begin
        perform campus_private.create_personal_reminder(
            repeat('f',64), request_a, 'Constraint failure', 'study', now(), 'infinity');
        raise exception 'Expected invalid deadline rejection';
    exception when check_violation then
        assert current_setting('campus.reminder_actor', true) = spoof, 'Failed call must roll back the verified actor';
    end;
    begin
        perform campus_private.create_personal_reminder(
            repeat('d',64), gen_random_uuid(), 'Expired session', 'study', now(), now());
        raise exception 'Expected expired-session rejection despite spoofed context';
    exception when sqlstate 'PT403' then
        assert current_setting('campus.reminder_actor', true) = spoof;
    end;
    -- Retrying the same request also proves the failed receipt insert rolled back.
    perform campus_private.create_personal_reminder(
        repeat('f',64), request_a, 'Actor fixture A', 'study', now(), now());
    assert found;
    assert current_setting('campus.reminder_actor', true) = '', 'Successful call must clear the local actor';
    begin
        perform campus_private.create_personal_reminder(
            repeat('f',64), request_a, 'Replay', 'study', now(), now());
        raise exception 'Expected replay rejection';
    exception when sqlstate 'PT409' then
        assert current_setting('campus.reminder_actor', true) = '', 'Replay must roll back the actor';
    end;
    perform campus_private.create_personal_reminder(
        repeat('e',64), request_a, 'Actor fixture B', 'study', now(), now());
    assert found;
    assert current_setting('campus.reminder_actor', true) = '', 'Second actor must also be cleared';
end;
$$;

reset role;
do $$
begin
    assert (select user_id from public.reminders where title = 'Actor fixture A')
        = '11111111-1111-4111-8111-111111111111'::uuid, 'Spoofed value must not become owner';
    assert (select user_id from public.reminders where title = 'Actor fixture B')
        = '22222222-2222-4222-8222-222222222222'::uuid, 'Second call must use its own session';
    assert (select count(*) from campus_private.reminder_receipts
        where request_id = 'cccccccc-cccc-4ccc-8ccc-ccccccccccca') = 2;
end;
$$;
update public.profiles set is_active = false where id = '22222222-2222-4222-8222-222222222222';

set local role campus_session_app;
do $$
begin
    perform set_config('campus.reminder_actor', '11111111-1111-4111-8111-111111111111', true);
    begin
        perform campus_private.create_personal_reminder(
            repeat('e',64), gen_random_uuid(), 'Inactive student', 'study', now(), now());
        raise exception 'Expected inactive-session rejection despite spoofed context';
    exception when sqlstate 'PT403' then
        assert current_setting('campus.reminder_actor', true) = '11111111-1111-4111-8111-111111111111';
    end;
end;
$$;
rollback;
do $$
begin
    assert coalesce(current_setting('campus.reminder_actor', true), '') = '',
        'Local actor must disappear at transaction end';
end;
$$;
select 'm62_actor_pass';
