-- Fixture only. Model a non-superuser owner of the messages table and
-- the private schema who can administer the existing writer role.
do $$
begin
    if inet_server_addr() is not null or current_database() <> 'campus_m51_disposable' then
        raise exception 'Use the disposable history fixture';
    end if;
end;
$$;
alter table public.messages owner to campus_m62_migrator;
grant campus_chat_owner to campus_m62_migrator with admin true, inherit false, set false;
