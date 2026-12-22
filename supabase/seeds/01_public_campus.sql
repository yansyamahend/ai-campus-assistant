begin;

insert into public.campuses (id, code, name, address) values
    ('10000000-0000-4000-8000-000000000001', 'DEMO-N', 'Synthetic North Campus', '1 Fictional Way'),
    ('10000000-0000-4000-8000-000000000002', 'DEMO-S', 'Synthetic South Campus', '2 Fictional Way')
on conflict (id) do nothing;

insert into public.buildings (id, campus_id, code, name) values
    ('20000000-0000-4000-8000-000000000001', '10000000-0000-4000-8000-000000000001', 'LAB', 'Synthetic North Lab'),
    ('20000000-0000-4000-8000-000000000002', '10000000-0000-4000-8000-000000000002', 'LAB', 'Synthetic South Lab')
on conflict (id) do nothing;

-- Both synthetic rooms intentionally have no floor-plan image.
insert into public.classrooms (id, building_id, campus_id, room_code, name, directions) values
    ('30000000-0000-4000-8000-000000000001', '20000000-0000-4000-8000-000000000001',
     '10000000-0000-4000-8000-000000000001', 'L101', 'Synthetic Lab 101', 'Ground floor, past reception.'),
    ('30000000-0000-4000-8000-000000000002', '20000000-0000-4000-8000-000000000002',
     '10000000-0000-4000-8000-000000000002', 'L101', 'Synthetic Lab 101', 'Ground floor, beside reception.')
on conflict (id) do nothing;

insert into public.study_programs (id, campus_id, code, name) values
    ('40000000-0000-4000-8000-000000000001', '10000000-0000-4000-8000-000000000001', 'DEMO-CS', 'Synthetic Computing'),
    ('40000000-0000-4000-8000-000000000002', '10000000-0000-4000-8000-000000000002', 'DEMO-CS', 'Synthetic Computing')
on conflict (id) do nothing;

insert into public.courses (id, program_id, campus_id, code, name, credits) values
    ('50000000-0000-4000-8000-000000000001', '40000000-0000-4000-8000-000000000001',
     '10000000-0000-4000-8000-000000000001', 'DEMO-101', 'Synthetic Computing Basics', 3),
    ('50000000-0000-4000-8000-000000000002', '40000000-0000-4000-8000-000000000002',
     '10000000-0000-4000-8000-000000000002', 'DEMO-101', 'Synthetic Computing Basics', 3)
on conflict (id) do nothing;

insert into public.knowledge_base
    (id, campus_id, title, category, content, keywords, source_name, language, is_published, is_synthetic)
values
    ('60000000-0000-4000-8000-000000000001', null, 'Synthetic help desk', 'services',
     'The fictional help desk opens at 09:00 on weekdays.', array['help desk', 'hours'], 'Synthetic fixture', 'en', true, true),
    ('60000000-0000-4000-8000-000000000002', '10000000-0000-4000-8000-000000000001',
     'Synthetic draft', 'services', 'This fictional draft is private until published.',
     array['draft'], 'Synthetic fixture', 'en', false, true)
on conflict (id) do nothing;

commit;
