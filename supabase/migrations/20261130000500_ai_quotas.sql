begin;

create role campus_ai_app nologin noinherit nosuperuser nocreatedb nocreaterole noreplication nobypassrls;
create role campus_ai_owner nologin noinherit nosuperuser nocreatedb nocreaterole noreplication nobypassrls;
grant campus_ai_owner to current_user;
grant usage on schema campus_private to campus_ai_app, campus_ai_owner;
grant create on schema campus_private to campus_ai_owner;

alter table campus_private.ai_usage_counters
    drop constraint ai_usage_counters_scope_check,
    add constraint ai_usage_counters_scope_check
        check (scope in ('guest_session', 'guest_ip', 'student', 'global', 'admin', 'provider')),
    add column reserved_tokens bigint not null default 0 check (reserved_tokens >= 0);

revoke all on campus_private.ai_usage_counters
    from public, anon, authenticated, service_role, campus_session_app, campus_ai_app;
grant select, insert, delete, update (request_count, reserved_tokens)
    on campus_private.ai_usage_counters to campus_ai_owner;
create policy ai_counter_operations on campus_private.ai_usage_counters
    for all to campus_ai_owner using (true) with check (true);

create function campus_private.consume_ai_chat(
    actor text, subject_hash text, peer_hash text, subject_limit integer,
    peer_limit integer, global_limit integer
) returns integer
language plpgsql security definer
set search_path = ''
as $$
declare
    day_start timestamptz := date_bin(
        interval '24 hours', statement_timestamp(), timestamptz '2000-01-01 00:00:00+00'
    );
    bucket record;
begin
    if actor is null or actor not in ('guest', 'student', 'admin')
        or subject_hash is null or subject_hash !~ '^[0-9a-f]{64}$'
        or (actor = 'guest' and (peer_hash is null or peer_hash !~ '^[0-9a-f]{64}$'))
        or (actor <> 'guest' and peer_hash is not null)
        or subject_limit is null or subject_limit not between 1 and 1000000
        or peer_limit is null or peer_limit not between 1 and 1000000
        or global_limit is null or global_limit not between 1 and 1000000 then
        raise exception 'Invalid AI chat quota parameters';
    end if;

    begin
        -- Every chat locks the global row first. Denial rolls back all bucket changes.
        for bucket in
            select * from (values
                (1, 'global', 'global', global_limit),
                (2, 'guest_ip', peer_hash, peer_limit),
                (3, case when actor = 'guest' then 'guest_session' else actor end, subject_hash, subject_limit)
            ) as buckets(position, scope, subject, allowance)
            where buckets.subject is not null
            order by buckets.position
        loop
            insert into campus_private.ai_usage_counters as counter (scope, subject_key, window_start, request_count)
            values (bucket.scope, bucket.subject, day_start, 1)
            on conflict (scope, subject_key, window_start) do update
                set request_count = counter.request_count + 1
                where counter.request_count < bucket.allowance;
            if not found then
                raise sqlstate 'P2101';
            end if;
        end loop;
    exception when sqlstate 'P2101' then
        return greatest(1, ceil(extract(epoch from day_start + interval '24 hours' - clock_timestamp()))::integer);
    end;

    with expired as (
        select id from campus_private.ai_usage_counters
        where window_start < day_start - interval '168 hours'
        order by window_start, id limit 100 for update skip locked
    )
    delete from campus_private.ai_usage_counters as counter using expired where counter.id = expired.id;
    return 0;
end;
$$;

create function campus_private.reserve_ai_completion(
    planned_tokens integer, request_limit integer, token_limit integer
) returns integer
language plpgsql security definer
set search_path = ''
as $$
declare
    day_start timestamptz := date_bin(
        interval '24 hours', statement_timestamp(), timestamptz '2000-01-01 00:00:00+00'
    );
begin
    if planned_tokens is null or planned_tokens not between 1 and 100000
        or request_limit is null or request_limit not between 1 and 1000000
        or token_limit is null or token_limit not between 1 and 1000000000 then
        raise exception 'Invalid AI provider quota parameters';
    end if;

    if planned_tokens <= token_limit then
        insert into campus_private.ai_usage_counters as counter (
            scope, subject_key, window_start, request_count, reserved_tokens
        )
        values ('provider', 'global', day_start, 1, planned_tokens)
        on conflict (scope, subject_key, window_start) do update set
            request_count = counter.request_count + 1,
            reserved_tokens = counter.reserved_tokens + planned_tokens
        where counter.request_count < request_limit
            and counter.reserved_tokens + planned_tokens <= token_limit;
        if found then
            return 0;
        end if;
    end if;
    return greatest(1, ceil(extract(epoch from day_start + interval '24 hours' - clock_timestamp()))::integer);
end;
$$;

revoke all on function campus_private.consume_ai_chat(text, text, text, integer, integer, integer),
    campus_private.reserve_ai_completion(integer, integer, integer)
    from public, anon, authenticated, service_role, campus_session_app;
grant execute on function campus_private.consume_ai_chat(text, text, text, integer, integer, integer),
    campus_private.reserve_ai_completion(integer, integer, integer) to campus_ai_app;
alter function campus_private.consume_ai_chat(text, text, text, integer, integer, integer) owner to campus_ai_owner;
alter function campus_private.reserve_ai_completion(integer, integer, integer) owner to campus_ai_owner;

revoke create on schema campus_private from campus_ai_owner;
revoke campus_ai_owner from current_user;

commit;
