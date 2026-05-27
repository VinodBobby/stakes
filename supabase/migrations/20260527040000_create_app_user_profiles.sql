create table if not exists public.app_user_profiles (
  id uuid primary key default gen_random_uuid(),
  supabase_user_id uuid not null unique references auth.users(id) on delete cascade,
  email text not null,
  display_name text not null,
  profile_type text not null default 'regular_user'
    check (profile_type in ('admin', 'regular_user')),
  status text not null default 'active'
    check (status in ('active', 'invited', 'disabled', 'archived')),
  onboarding_state text not null default 'PROFILE_CREATED',
  assigned_platform_account_id uuid null,
  default_broker_environment text not null default 'paper'
    check (default_broker_environment in ('paper', 'live')),
  display_settings jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists app_user_profiles_assigned_platform_account_id_idx
  on public.app_user_profiles (assigned_platform_account_id);

create or replace function public.set_app_user_profiles_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists set_app_user_profiles_updated_at
  on public.app_user_profiles;

create trigger set_app_user_profiles_updated_at
before update on public.app_user_profiles
for each row
execute function public.set_app_user_profiles_updated_at();

alter table public.app_user_profiles enable row level security;

grant select on public.app_user_profiles to authenticated;

drop policy if exists "Users can read their own app profile"
  on public.app_user_profiles;

create policy "Users can read their own app profile"
on public.app_user_profiles
for select
to authenticated
using (auth.uid() = supabase_user_id);
