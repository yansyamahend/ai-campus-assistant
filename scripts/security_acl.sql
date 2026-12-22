-- Read-only review. Run with the development database operator after source review.
begin read only;

select current_database() as database_name, current_setting('server_version') as server_version;

-- Expect three ordinary, non-inheriting login roles with no memberships or schema creation.
select a.rolname, a.rolcanlogin, a.rolinherit, a.rolsuper, a.rolbypassrls,
       a.rolcreatedb, a.rolcreaterole, a.rolreplication,
       has_schema_privilege(a.oid, 'campus_private', 'USAGE') as private_usage,
       has_schema_privilege(a.oid, 'campus_private', 'CREATE') as private_create,
       has_schema_privilege(a.oid, 'public', 'CREATE') as public_create,
       array(select r.rolname from pg_roles r
             where r.oid <> a.oid and pg_has_role(a.oid, r.oid, 'MEMBER') order by r.rolname) as memberships
from pg_roles a
where a.rolname in ('campus_session_app', 'campus_ai_app', 'campus_chat_app')
order by a.rolname;

-- Expect zero rows. This checks effective table and column access, including inherited privileges.
select a.rolname, n.nspname, c.relname
from pg_roles a cross join pg_class c join pg_namespace n on n.oid = c.relnamespace
where a.rolname in ('campus_session_app', 'campus_ai_app', 'campus_chat_app')
  and n.nspname in ('public', 'campus_private') and c.relkind in ('r','p','v','m','f','S')
  and case when c.relkind = 'S' then has_sequence_privilege(a.oid, c.oid, 'USAGE, SELECT, UPDATE')
       else has_any_column_privilege(a.oid, c.oid, 'SELECT, INSERT, UPDATE, REFERENCES')
          or has_table_privilege(a.oid, c.oid, 'DELETE, TRUNCATE, TRIGGER, MAINTAIN') end
order by a.rolname, n.nspname, c.relname;

-- Expect 7 session functions after 007 (8 after 008 adds reminder creation),
-- plus 2 quota functions and 2 chat functions (3 after 009 adds private reminder history).
select a.rolname, p.oid::regprocedure as callable, p.prosecdef, p.proconfig,
       o.rolname as owner, o.rolcanlogin as owner_login, o.rolsuper as owner_super,
       o.rolbypassrls as owner_bypass_rls
from pg_roles a cross join pg_proc p join pg_namespace n on n.oid = p.pronamespace
join pg_roles o on o.oid = p.proowner
where a.rolname in ('campus_session_app', 'campus_ai_app', 'campus_chat_app')
  and n.nspname = 'campus_private' and has_function_privilege(a.oid, p.oid, 'EXECUTE')
order by a.rolname, p.oid::regprocedure::text;

-- Expect only is_active_user() and is_admin() for authenticated in the private schema.
select a.rolname, p.oid::regprocedure as callable
from pg_roles a cross join pg_proc p join pg_namespace n on n.oid = p.pronamespace
where a.rolname in ('anon', 'authenticated', 'service_role')
  and n.nspname = 'campus_private' and has_function_privilege(a.oid, p.oid, 'EXECUTE')
order by a.rolname, p.oid::regprocedure::text;

select c.oid::regclass as relation, c.relrowsecurity,
       (select array_agg(pol.polname order by pol.polname) from pg_policy pol
        where pol.polrelid = c.oid) as policies
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where n.nspname in ('public', 'campus_private') and c.relkind in ('r', 'p')
order by n.nspname, c.relname;

-- Expect false across all property-write and destructive-grant checks.
select a.rolname,
       has_column_privilege(a.oid, 'public.profiles', 'role', 'UPDATE') as role_update,
       has_column_privilege(a.oid, 'public.profiles', 'is_active', 'UPDATE') as status_update,
       has_column_privilege(a.oid, 'public.students', 'user_id', 'UPDATE') as owner_update,
       has_column_privilege(a.oid, 'public.knowledge_base', 'is_published', 'INSERT, UPDATE') as flag_write,
       has_column_privilege(a.oid, 'public.knowledge_base', 'updated_at', 'INSERT, UPDATE') as revision_write,
       has_any_column_privilege(a.oid, 'public.messages', 'INSERT, UPDATE') as message_write,
       has_column_privilege(a.oid, 'public.messages', 'metadata', 'SELECT') as message_metadata
from pg_roles a where a.rolname in ('anon', 'authenticated')
order by a.rolname;

select c.oid::regclass as academic_parent,
       has_table_privilege('authenticated', c.oid, 'DELETE, TRUNCATE') as destructive_grant
from pg_class c where c.oid in ('public.students'::regclass, 'public.enrollments'::regclass,
    'public.academic_terms'::regclass, 'public.assignments'::regclass)
order by c.relname;

rollback;
