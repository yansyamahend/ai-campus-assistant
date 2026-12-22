begin;

create table public.reminders (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null default auth.uid() references public.profiles on delete cascade,
    title text not null check (btrim(title) <> ''),
    category text not null check (btrim(category) <> ''),
    source_reference text,
    due_at timestamptz not null,
    remind_at timestamptz not null,
    status text not null default 'pending' check (status in ('pending', 'cancelled')),
    check (remind_at <= due_at)
);
create index reminders_user_idx on public.reminders (user_id);
create index reminders_pending_idx on public.reminders (remind_at) where status = 'pending';

create table public.push_subscriptions (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null default auth.uid() references public.profiles on delete cascade,
    endpoint text not null unique check (endpoint like 'https://_%'),
    p256dh text not null check (btrim(p256dh) <> ''),
    auth text not null check (btrim(auth) <> ''),
    is_active boolean not null default true,
    created_at timestamptz not null default now()
);
create index push_subscriptions_user_idx on public.push_subscriptions (user_id);

create table campus_private.notification_logs (
    id uuid primary key default gen_random_uuid(),
    reminder_id uuid not null references public.reminders on delete cascade,
    delivery_key uuid not null unique,
    channel text not null check (channel = 'web_push'),
    status text not null default 'pending' check (status in ('pending', 'claimed', 'sent', 'failed')),
    claim_token uuid,
    lease_expires_at timestamptz,
    sent_at timestamptz,
    error_message text check (char_length(error_message) <= 200),
    check ((status = 'sent') = (sent_at is not null)),
    check ((claim_token is null) = (lease_expires_at is null)),
    check ((status = 'claimed') = (claim_token is not null))
);
create index notification_logs_reminder_idx on campus_private.notification_logs (reminder_id);

alter table public.reminders enable row level security;
alter table public.push_subscriptions enable row level security;
alter table campus_private.notification_logs enable row level security;
revoke all on public.reminders, public.push_subscriptions, campus_private.notification_logs
    from public, anon, authenticated, service_role;

grant select, delete on public.reminders, public.push_subscriptions to authenticated;
grant insert (title, category, source_reference, due_at, remind_at),
    update (title, category, due_at, remind_at, status) on public.reminders to authenticated;
grant insert (endpoint, p256dh, auth), update (p256dh, auth, is_active)
    on public.push_subscriptions to authenticated;

create policy own_reminders on public.reminders for all to authenticated
    using ((select campus_private.is_active_user()) and user_id = (select auth.uid()))
    with check ((select campus_private.is_active_user()) and user_id = (select auth.uid()));
create policy own_push_subscriptions on public.push_subscriptions for all to authenticated
    using ((select campus_private.is_active_user()) and user_id = (select auth.uid()))
    with check ((select campus_private.is_active_user()) and user_id = (select auth.uid()));

commit;
