-- Apply only inside a fresh disposable local PostgreSQL cluster.
\set ON_ERROR_STOP on
do $$
begin
    if inet_server_addr() is not null or current_database() <> 'campus_m51_disposable'
        or to_regclass('public.profiles') is not null then
        raise exception 'Use a fresh local campus_m51_disposable database over a Unix socket';
    end if;
end;
$$;

create role anon nologin;
create role authenticated nologin;
create role service_role nologin bypassrls;
create schema auth;
create table auth.users (id uuid primary key, email text, raw_app_meta_data jsonb not null default '{}');
create function auth.uid() returns uuid language sql stable set search_path = ''
as $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
grant usage on schema auth to anon, authenticated, service_role;

\ir ../../supabase/migrations/20261130000100_core_schema.sql
\ir ../../supabase/migrations/20261130000200_core_access.sql
\ir ../../supabase/migrations/20261130000400_auth_sessions.sql
\ir ../../supabase/migrations/20261130000500_ai_quotas.sql
\ir ../../supabase/migrations/20261130000600_chat_history.sql
\ir ../../supabase/seeds/01_public_campus.sql

insert into auth.users (id,email,raw_app_meta_data) values
    ('11111111-1111-4111-8111-111111111111', 'student01@campus.example',
        '{"campus_ai_synthetic_m13":"student01@campus.example"}'),
    ('22222222-2222-4222-8222-222222222222', 'student02@campus.example', '{}'),
    ('33333333-3333-4333-8333-333333333333', 'operator-test@fixture.example', '{}');
insert into public.profiles (id,full_name,role,is_active) values
    ('11111111-1111-4111-8111-111111111111', 'Renamed marked student', 'student', true),
    ('22222222-2222-4222-8222-222222222222', 'Synthetic Student 02', 'student', true),
    ('33333333-3333-4333-8333-333333333333', 'Disposable admin', 'admin', true);
insert into campus_private.server_sessions (user_id,session_token_hash,expires_at)
values ('33333333-3333-4333-8333-333333333333', repeat('a',64), now() + interval '1 hour');
insert into public.conversations (id,user_id,title)
values ('44444444-4444-4444-8444-444444444444', '11111111-1111-4111-8111-111111111111', repeat('legacy ', 30));
insert into public.conversations (user_id,title)
select '22222222-2222-4222-8222-222222222222', 'Pre-existing conversation ' || n
from generate_series(1,100) n;

\ir ../../supabase/migrations/20261130000700_security_hardening.sql

begin;
set local plpgsql.check_asserts = on;

set local role authenticated;
select set_config('request.jwt.claim.sub','33333333-3333-4333-8333-333333333333',true);
do $$
declare
    article uuid := '55555555-5555-4555-8555-555555555555';
begin
    assert (select array_agg(full_name) from public.campus_synthetic_accounts) = array['Renamed marked student'];
    assert not has_column_privilege(current_user,'public.profiles','is_active','UPDATE');
    assert not has_table_privilege(current_user,'public.students','DELETE');
    assert not has_table_privilege(current_user,'public.assignments','DELETE');
    assert not has_table_privilege(current_user,'public.enrollments','DELETE');
    assert not has_table_privilege(current_user,'public.academic_terms','DELETE');
    assert not has_column_privilege(current_user,'public.grades','enrollment_id','UPDATE');
    assert has_column_privilege(current_user,'public.grades','score','UPDATE');
    assert not has_column_privilege(current_user,'public.knowledge_base','is_published','UPDATE, INSERT');
    assert not has_column_privilege(current_user,'public.knowledge_base','updated_at','UPDATE, INSERT');
    assert not has_column_privilege(current_user,'public.messages','metadata','SELECT');
    assert not has_any_column_privilege(current_user,'public.messages','INSERT');
    insert into public.knowledge_base (id,title,category,content,language,source_name,source_url,is_synthetic)
    values (article,'Local control','test','No institutional information','en',
            'Fictional fixture','https://fixture.example/control',false);
    assert (select not is_published from public.knowledge_base where id = article);
    perform set_config('campus.m51.revision',
        (select updated_at::text from public.knowledge_base where id = article), true);
    insert into public.students (user_id,nim,campus_id,program_id,class_name,enrollment_year,semester,academic_status)
    values ('11111111-1111-4111-8111-111111111111','DEMO-NIM-LOCAL','10000000-0000-4000-8000-000000000001',
            '40000000-0000-4000-8000-000000000001','DEMO-LOCAL',2099,1,'active');
    begin
        insert into public.students (user_id,nim,campus_id,program_id,class_name,enrollment_year,semester,academic_status)
        values ('22222222-2222-4222-8222-222222222222','DEMO-NIM-UNMARKED','10000000-0000-4000-8000-000000000001',
                '40000000-0000-4000-8000-000000000001','DEMO-LOCAL',2099,1,'active');
        raise exception 'Expected marked student requirement';
    exception when insufficient_privilege then null;
    end;
end;
$$;

set local role campus_session_app;
do $$
declare
    actor uuid := '33333333-3333-4333-8333-333333333333';
    article uuid := '55555555-5555-4555-8555-555555555555';
    revision timestamptz := current_setting('campus.m51.revision')::timestamptz;
begin
    assert campus_private.set_knowledge_publication(repeat('b',64),actor,article,revision,true) = 'denied';
    assert campus_private.set_knowledge_publication(repeat('a',64),actor,article,revision,true) = 'changed';
    assert campus_private.set_knowledge_publication(repeat('a',64),actor,article,revision,false) = 'conflict';
end;
$$;

set local role anon;
do $$
begin
    assert (select count(*) from public.knowledge_base
             where id = '55555555-5555-4555-8555-555555555555') = 1;
    assert (select count(*) from public.knowledge_base
             where id = '60000000-0000-4000-8000-000000000001') = 0;
end;
$$;

set local role authenticated;
delete from public.knowledge_base where id = '55555555-5555-4555-8555-555555555555';
update public.knowledge_base set title = 'Edited draft' where id = '55555555-5555-4555-8555-555555555555';
do $$
begin
    assert (select not is_published from public.knowledge_base
             where id = '55555555-5555-4555-8555-555555555555');
end;
$$;

select set_config('request.jwt.claim.sub','11111111-1111-4111-8111-111111111111',true);
do $$
declare
    created uuid;
begin
    assert (select count(*) from public.campus_synthetic_accounts) = 0;
    assert (select length(title) > 120 from public.conversations
            where id = '44444444-4444-4444-8444-444444444444');
    update public.conversations set title = 'Valid legacy rename'
    where id = '44444444-4444-4444-8444-444444444444';
    for i in 1..30 loop
        insert into public.conversations (title) values ('Disposable chat') returning id into created;
        delete from public.conversations where id = created;
    end loop;
    begin
        insert into public.conversations (title) values ('UTC window denial control');
        raise exception 'Expected conversation creation denial';
    exception when sqlstate 'PT429' then null;
    end;
end;
$$;

select set_config('request.jwt.claim.sub','22222222-2222-4222-8222-222222222222',true);
do $$
begin
    begin
        insert into public.conversations (title) values ('Storage limit control');
        raise exception 'Expected saved conversation limit';
    exception when sqlstate 'PT409' then null;
    end;
end;
$$;

reset role;
update public.profiles set is_active = false where id = '33333333-3333-4333-8333-333333333333';
set local role campus_session_app;
do $$
begin
    assert campus_private.set_knowledge_publication(
        repeat('a',64), '33333333-3333-4333-8333-333333333333', '55555555-5555-4555-8555-555555555555',
        current_setting('campus.m51.revision')::timestamptz, true
    ) = 'denied';
end;
$$;

rollback;
