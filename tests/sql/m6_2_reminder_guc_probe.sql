-- Reproduce the rejected function option before applying the corrected migration.
do $$
begin
    if session_user <> 'campus_m62_migrator' or current_user <> session_user
        or not exists (select 1 from pg_roles where rolname = current_user
                       and rolcreaterole and not rolsuper and not rolbypassrls) then
        raise exception 'Expected the restricted reminder migration role';
    end if;
    begin
        execute $probe$create function campus_private.m62_guc_probe()
            returns integer language sql set campus.reminder_actor = ''
            as 'select 1'$probe$;
        raise exception 'Expected function-level custom parameter to be denied';
    exception when insufficient_privilege then
        if sqlerrm <> 'permission denied to set parameter "campus.reminder_actor"' then
            raise;
        end if;
    end;
end;
$$;
