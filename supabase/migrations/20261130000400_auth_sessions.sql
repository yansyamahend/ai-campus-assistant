begin;

-- Set the runtime password out of band before enabling LOGIN.
create role campus_session_app nologin noinherit nosuperuser nocreatedb nocreaterole noreplication nobypassrls;
create role campus_session_owner nologin noinherit nosuperuser nocreatedb nocreaterole noreplication nobypassrls;
grant campus_session_owner to current_user;

grant usage on schema campus_private to campus_session_app, campus_session_owner;
grant create on schema campus_private to campus_session_owner;

create table campus_private.login_attempts (
    window_start timestamptz not null,
    bucket text not null check (bucket = 'global' or bucket ~ '^[0-9a-f]{64}$'),
    attempts integer not null check (attempts between 1 and 300),
    primary key (window_start, bucket)
);
alter table campus_private.login_attempts enable row level security;

revoke all on campus_private.server_sessions, campus_private.login_attempts
    from public, anon, authenticated, service_role, campus_session_app;
grant select, insert, delete, update (session_data) on campus_private.server_sessions to campus_session_owner;
grant select, insert, delete, update (attempts) on campus_private.login_attempts to campus_session_owner;
create policy session_operations on campus_private.server_sessions for all to campus_session_owner
    using (true) with check (true);
create policy login_attempt_operations on campus_private.login_attempts for all to campus_session_owner
    using (true) with check (true);

create function campus_private.rotate_server_session(
    old_hash text, new_hash text, profile_id uuid, ciphertext text, ttl_seconds integer
) returns void
language plpgsql security definer
set search_path = ''
as $$
begin
    if profile_id is null or new_hash is null or new_hash !~ '^[0-9a-f]{64}$'
        or new_hash is not distinct from old_hash or ttl_seconds is null
        or ttl_seconds not between 60 and 86400
        or ciphertext is null or length(ciphertext) not between 1 and 32768 then
        raise exception 'Invalid session parameters';
    end if;

    delete from campus_private.server_sessions where session_token_hash = old_hash;
    insert into campus_private.server_sessions (session_token_hash, user_id, session_data, expires_at)
    values (new_hash, profile_id, jsonb_build_object('ciphertext', ciphertext),
            clock_timestamp() + make_interval(secs => ttl_seconds));
end;
$$;

create function campus_private.lock_server_session(token_hash text)
returns table (user_id uuid, ciphertext text, expiry_epoch double precision)
language sql security definer
set search_path = ''
as $$
    select s.user_id, s.session_data ->> 'ciphertext', extract(epoch from s.expires_at)::double precision
    from campus_private.server_sessions s
    where s.session_token_hash = token_hash and s.expires_at > clock_timestamp()
        and s.user_id is not null
    for update of s;
$$;

create function campus_private.replace_server_session_tokens(token_hash text, ciphertext text)
returns boolean
language sql security definer
set search_path = ''
as $$
    with replaced as (
        update campus_private.server_sessions
        set session_data = jsonb_build_object('ciphertext', ciphertext)
        where session_token_hash = token_hash and expires_at > clock_timestamp()
            and length(ciphertext) between 1 and 32768
        returning 1
    )
    select exists (select 1 from replaced);
$$;

create function campus_private.revoke_server_session(token_hash text)
returns void
language sql security definer
set search_path = ''
as $$
    delete from campus_private.server_sessions where session_token_hash = token_hash;
$$;

create function campus_private.cleanup_server_sessions()
returns void
language sql security definer
set search_path = ''
as $$
    with expired as (
        select id from campus_private.server_sessions
        where expires_at <= statement_timestamp()
        order by expires_at limit 100 for update skip locked
    )
    delete from campus_private.server_sessions s using expired where s.id = expired.id;
$$;

create function campus_private.consume_login_attempt(address_hash text)
returns boolean
language plpgsql security definer
set search_path = ''
as $$
declare
    current_window timestamptz := date_bin(
        interval '15 minutes', statement_timestamp(), timestamptz '2000-01-01 00:00:00+00'
    );
begin
    if address_hash is null or address_hash !~ '^[0-9a-f]{64}$' then
        return false;
    end if;

    with expired as (
        select window_start, bucket from campus_private.login_attempts
        where window_start < current_window - interval '1 hour'
        order by window_start, bucket limit 100 for update skip locked
    )
    delete from campus_private.login_attempts as a using expired
    where a.window_start = expired.window_start and a.bucket = expired.bucket;

    -- Charge the global allowance first to bound per-window key creation.
    insert into campus_private.login_attempts as a (window_start, bucket, attempts)
    values (current_window, 'global', 1)
    on conflict (window_start, bucket) do update set attempts = a.attempts + 1
        where a.attempts < 300;
    if not found then
        return false;
    end if;

    insert into campus_private.login_attempts as a (window_start, bucket, attempts)
    values (current_window, address_hash, 1)
    on conflict (window_start, bucket) do update set attempts = a.attempts + 1
        where a.attempts < 10;
    return found;
end;
$$;

revoke all on function campus_private.rotate_server_session(text, text, uuid, text, integer),
    campus_private.lock_server_session(text), campus_private.replace_server_session_tokens(text, text),
    campus_private.revoke_server_session(text), campus_private.cleanup_server_sessions(),
    campus_private.consume_login_attempt(text) from public, anon, authenticated, service_role;
grant execute on function campus_private.rotate_server_session(text, text, uuid, text, integer),
    campus_private.lock_server_session(text), campus_private.replace_server_session_tokens(text, text),
    campus_private.revoke_server_session(text), campus_private.cleanup_server_sessions(),
    campus_private.consume_login_attempt(text) to campus_session_app;

alter function campus_private.rotate_server_session(text, text, uuid, text, integer) owner to campus_session_owner;
alter function campus_private.lock_server_session(text) owner to campus_session_owner;
alter function campus_private.replace_server_session_tokens(text, text) owner to campus_session_owner;
alter function campus_private.revoke_server_session(text) owner to campus_session_owner;
alter function campus_private.cleanup_server_sessions() owner to campus_session_owner;
alter function campus_private.consume_login_attempt(text) owner to campus_session_owner;

revoke create on schema campus_private from campus_session_owner;
revoke campus_session_owner from current_user;

commit;
