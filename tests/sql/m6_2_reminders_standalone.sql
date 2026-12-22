-- Socket-free PostgreSQL smoke assertions. Run only via scripts.postgres_reminders.
begin;
set local plpgsql.check_asserts = on;

insert into campus_private.server_sessions (user_id,session_token_hash,expires_at)
values ('11111111-1111-4111-8111-111111111111', repeat('b',64), now() + interval '1 hour');

set local role campus_session_app;
do $$
declare new_id uuid;
begin
    select id into strict new_id from campus_private.create_personal_reminder(
        repeat('b',64), 'a1111111-1111-4111-8111-111111111111',
        'Synthetic reminder', 'study', '2099-11-30 01:00+00', '2099-11-30 02:00+00');
    assert new_id is not null;
    begin
        perform campus_private.create_personal_reminder(
            repeat('b',64),'a1111111-1111-4111-8111-111111111111','Synthetic replay','study',now(),now());
        raise exception 'Expected replay denial';
    exception when sqlstate 'PT409' then null;
    end;
    begin
        perform campus_private.create_personal_reminder(
            repeat('a',64),gen_random_uuid(),'Administrator bypass','study',now(),now());
        raise exception 'Expected administrator denial';
    exception when sqlstate 'PT403' then null;
    end;
    begin
        perform campus_private.create_personal_reminder(
            repeat('b',64),gen_random_uuid(),'Invalid deadline','study',now(),'infinity');
        raise exception 'Expected timestamp constraint';
    exception when check_violation then null;
    end;
end;
$$;

set local role authenticated;
select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
do $$
begin
    assert not exists(select id from public.reminders), 'Cross-student visibility';
    assert not has_column_privilege(current_user,'public.reminders','user_id','UPDATE');
    assert not has_function_privilege(current_user,
        'campus_private.create_personal_reminder(text,uuid,text,text,timestamptz,timestamptz)', 'EXECUTE');
end;
$$;

select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$
begin
    assert (select count(id) from public.reminders) = 1, 'Owner visibility';
    assert (select title from public.reminders) = 'Synthetic reminder';
    update public.reminders set status = 'cancelled';
    assert found;
    delete from public.reminders;
    assert found;
end;
$$;

set local role campus_session_app;
do $$
begin
    begin
        perform campus_private.create_personal_reminder(
            repeat('b',64),'a1111111-1111-4111-8111-111111111111','Synthetic replay after deletion','study',now(),now());
        raise exception 'Expected replay denial after deletion';
    exception when sqlstate 'PT409' then null;
    end;
end;
$$;

rollback;
select 'm62_smoke_pass';
