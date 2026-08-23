alter table public.app_user_profiles
  add column if not exists active_platform_account_id uuid null;

create schema if not exists private;

revoke all on schema private from public, anon, authenticated;
grant usage on schema private to service_role;

create index if not exists app_user_profiles_active_platform_account_id_idx
  on public.app_user_profiles (active_platform_account_id);

create table if not exists public.account_context_audit_events (
  id uuid primary key default gen_random_uuid(),
  supabase_user_id uuid not null references auth.users(id) on delete cascade,
  profile_id uuid not null references public.app_user_profiles(id) on delete cascade,
  platform_account_id uuid not null references public.platform_accounts(id) on delete cascade,
  event_type text not null check (event_type = 'active_account_selected'),
  created_at timestamptz not null default now()
);

create index if not exists account_context_audit_events_user_idx
  on public.account_context_audit_events (supabase_user_id, created_at);

alter table public.account_context_audit_events enable row level security;

revoke all on public.account_context_audit_events from anon, authenticated;
grant select on public.account_context_audit_events to authenticated;
grant select, insert on public.account_context_audit_events to service_role;

drop policy if exists "Users can read their own account context audit events"
  on public.account_context_audit_events;

create policy "Users can read their own account context audit events"
on public.account_context_audit_events
for select
to authenticated
using ((select auth.uid()) = supabase_user_id);

create or replace function private.set_active_platform_account(
  p_supabase_user_id uuid,
  p_platform_account_id uuid
)
returns table(active_platform_account_id uuid)
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_profile_id uuid;
  v_platform_account_status text;
begin
  select id
    into v_profile_id
  from public.app_user_profiles
  where supabase_user_id = p_supabase_user_id
  for update;

  if v_profile_id is null then
    raise exception 'PROFILE_NOT_FOUND';
  end if;

  perform 1
    from public.account_memberships
    where supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id
      and status = 'active'
    order by id
    for update;

  if not found then
    raise exception 'PLATFORM_ACCOUNT_NOT_ALLOWED';
  end if;

  select status
    into v_platform_account_status
    from public.platform_accounts
    where id = p_platform_account_id
    for update;

  if not found then
    raise exception 'PLATFORM_ACCOUNT_NOT_FOUND';
  end if;

  if v_platform_account_status <> 'active' then
    raise exception 'PLATFORM_ACCOUNT_UNAVAILABLE';
  end if;

  update public.app_user_profiles
    set active_platform_account_id = p_platform_account_id
  where id = v_profile_id;

  insert into public.account_context_audit_events (
    supabase_user_id,
    profile_id,
    platform_account_id,
    event_type
  )
  values (
    p_supabase_user_id,
    v_profile_id,
    p_platform_account_id,
    'active_account_selected'
  );

  return query select p_platform_account_id;
end;
$$;

create or replace function public.set_active_platform_account(
  p_supabase_user_id uuid,
  p_platform_account_id uuid
)
returns table(active_platform_account_id uuid)
language sql
security invoker
set search_path = ''
as $$
  select *
  from private.set_active_platform_account($1, $2);
$$;

revoke all on function private.set_active_platform_account(uuid, uuid)
  from public, anon, authenticated;
grant execute on function private.set_active_platform_account(uuid, uuid)
  to service_role;

revoke all on function public.set_active_platform_account(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.set_active_platform_account(uuid, uuid)
  to service_role;

notify pgrst, 'reload schema';
