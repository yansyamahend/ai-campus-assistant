-- Bootstrap setup for the disposable cluster only.
do $$
begin
    if inet_server_addr() is not null or current_database() <> 'campus_m51_disposable'
       or to_regclass('public.reminders') is not null then
        raise exception 'Use the fresh disposable reminder fixture';
    end if;
end;
$$;

create role campus_m62_migrator login createrole nosuperuser nobypassrls noinherit;
grant usage on schema auth to campus_m62_migrator;
alter schema public owner to campus_m62_migrator;
alter schema campus_private owner to campus_m62_migrator;
alter table public.profiles owner to campus_m62_migrator;
alter table campus_private.server_sessions owner to campus_m62_migrator;
