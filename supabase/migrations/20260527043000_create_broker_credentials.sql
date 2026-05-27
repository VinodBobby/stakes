create table if not exists public.connected_broker_accounts (
  id uuid primary key default gen_random_uuid(),
  supabase_user_id uuid not null references auth.users(id) on delete cascade,
  profile_id uuid not null references public.app_user_profiles(id) on delete cascade,
  platform_account_id uuid not null,
  provider text not null default 'alpaca' check (provider in ('alpaca')),
  environment text not null check (environment in ('paper', 'live')),
  nickname text not null,
  provider_account_id text null,
  status text not null default 'pending_validation'
    check (status in ('pending_validation', 'active', 'invalid', 'revoked')),
  is_default boolean not null default false,
  is_fallback boolean not null default false,
  display_metadata jsonb not null default '{}'::jsonb,
  last_synced_at timestamptz null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists connected_broker_accounts_owner_idx
  on public.connected_broker_accounts (supabase_user_id, platform_account_id);

create unique index if not exists connected_broker_accounts_default_idx
  on public.connected_broker_accounts (
    supabase_user_id,
    platform_account_id,
    provider,
    environment
  )
  where is_default and status in ('pending_validation', 'active');

create table if not exists public.broker_credentials (
  id uuid primary key default gen_random_uuid(),
  supabase_user_id uuid not null references auth.users(id) on delete cascade,
  profile_id uuid not null references public.app_user_profiles(id) on delete cascade,
  platform_account_id uuid not null,
  connected_broker_account_id uuid not null
    references public.connected_broker_accounts(id) on delete cascade,
  provider text not null default 'alpaca' check (provider in ('alpaca')),
  environment text not null check (environment in ('paper', 'live')),
  credential_source text not null default 'user_supplied'
    check (credential_source in ('user_supplied')),
  api_key_secret_ref uuid not null,
  api_secret_secret_ref uuid not null,
  secret_last4 text not null check (length(secret_last4) <= 4),
  provider_account_id text null,
  status text not null default 'pending_validation'
    check (status in (
      'pending_validation',
      'active',
      'invalid',
      'revoked',
      'rotated'
    )),
  version integer not null default 1 check (version > 0),
  is_default boolean not null default false,
  last_validated_at timestamptz null,
  last_used_at timestamptz null,
  created_by uuid not null references auth.users(id),
  updated_by uuid not null references auth.users(id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists broker_credentials_owner_idx
  on public.broker_credentials (supabase_user_id, platform_account_id);

create unique index if not exists broker_credentials_default_idx
  on public.broker_credentials (
    supabase_user_id,
    platform_account_id,
    provider,
    environment
  )
  where is_default and status in ('pending_validation', 'active');

create table if not exists public.credential_audit_events (
  id uuid primary key default gen_random_uuid(),
  supabase_user_id uuid not null references auth.users(id) on delete cascade,
  profile_id uuid not null references public.app_user_profiles(id) on delete cascade,
  platform_account_id uuid not null,
  connected_broker_account_id uuid null
    references public.connected_broker_accounts(id) on delete set null,
  broker_credential_id uuid null
    references public.broker_credentials(id) on delete set null,
  event_type text not null check (event_type in (
    'credential_created',
    'credential_rotated',
    'credential_revoked',
    'default_changed',
    'failed_validation',
    'fallback_used'
  )),
  provider text not null default 'alpaca' check (provider in ('alpaca')),
  environment text not null check (environment in ('paper', 'live')),
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists credential_audit_events_owner_idx
  on public.credential_audit_events (supabase_user_id, platform_account_id, created_at);

create or replace function public.set_broker_credentials_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists set_connected_broker_accounts_updated_at
  on public.connected_broker_accounts;

create trigger set_connected_broker_accounts_updated_at
before update on public.connected_broker_accounts
for each row
execute function public.set_broker_credentials_updated_at();

drop trigger if exists set_broker_credentials_updated_at
  on public.broker_credentials;

create trigger set_broker_credentials_updated_at
before update on public.broker_credentials
for each row
execute function public.set_broker_credentials_updated_at();

alter table public.connected_broker_accounts enable row level security;
alter table public.broker_credentials enable row level security;
alter table public.credential_audit_events enable row level security;

revoke all on public.connected_broker_accounts from anon, authenticated;
revoke all on public.broker_credentials from anon, authenticated;
revoke all on public.credential_audit_events from anon, authenticated;

grant select on public.connected_broker_accounts to authenticated;
grant select on public.credential_audit_events to authenticated;

grant select, insert, update on public.connected_broker_accounts to service_role;
grant select, insert, update on public.broker_credentials to service_role;
grant select, insert on public.credential_audit_events to service_role;

drop policy if exists "Users can read their own connected broker accounts"
  on public.connected_broker_accounts;

create policy "Users can read their own connected broker accounts"
on public.connected_broker_accounts
for select
to authenticated
using (auth.uid() = supabase_user_id);

drop policy if exists "Users can read their own credential audit events"
  on public.credential_audit_events;

create policy "Users can read their own credential audit events"
on public.credential_audit_events
for select
to authenticated
using (auth.uid() = supabase_user_id);

grant usage on schema vault to service_role;
grant execute on function vault.create_secret(text, text, text, uuid) to service_role;

create or replace function public.create_alpaca_broker_credential(
  p_supabase_user_id uuid,
  p_platform_account_id uuid,
  p_environment text,
  p_nickname text,
  p_api_key text,
  p_api_secret text,
  p_is_default boolean default true
)
returns public.broker_credentials
language plpgsql
set search_path = public, vault
as $$
declare
  v_profile_id uuid;
  v_connected_broker_account_id uuid;
  v_api_key_secret_ref uuid;
  v_api_secret_secret_ref uuid;
  v_credential public.broker_credentials;
begin
  if p_environment not in ('paper', 'live') then
    raise exception 'Unsupported Alpaca credential environment';
  end if;

  select id
    into v_profile_id
  from public.app_user_profiles
  where supabase_user_id = p_supabase_user_id;

  if v_profile_id is null then
    raise exception 'Stakes profile not found for Supabase user';
  end if;

  v_api_key_secret_ref := vault.create_secret(
    p_api_key,
    'stakes/alpaca/' || p_supabase_user_id || '/' || gen_random_uuid(),
    'Stakes Alpaca API key',
    null
  );
  v_api_secret_secret_ref := vault.create_secret(
    p_api_secret,
    'stakes/alpaca/' || p_supabase_user_id || '/' || gen_random_uuid(),
    'Stakes Alpaca API secret',
    null
  );

  if p_is_default then
    update public.connected_broker_accounts
      set is_default = false
    where supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id
      and provider = 'alpaca'
      and environment = p_environment;

    update public.broker_credentials
      set is_default = false,
          updated_by = p_supabase_user_id
    where supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id
      and provider = 'alpaca'
      and environment = p_environment;
  end if;

  insert into public.connected_broker_accounts (
    supabase_user_id,
    profile_id,
    platform_account_id,
    provider,
    environment,
    nickname,
    status,
    is_default
  )
  values (
    p_supabase_user_id,
    v_profile_id,
    p_platform_account_id,
    'alpaca',
    p_environment,
    p_nickname,
    'pending_validation',
    p_is_default
  )
  returning id into v_connected_broker_account_id;

  insert into public.broker_credentials (
    supabase_user_id,
    profile_id,
    platform_account_id,
    connected_broker_account_id,
    provider,
    environment,
    credential_source,
    api_key_secret_ref,
    api_secret_secret_ref,
    secret_last4,
    status,
    is_default,
    created_by,
    updated_by
  )
  values (
    p_supabase_user_id,
    v_profile_id,
    p_platform_account_id,
    v_connected_broker_account_id,
    'alpaca',
    p_environment,
    'user_supplied',
    v_api_key_secret_ref,
    v_api_secret_secret_ref,
    right(p_api_key, 4),
    'pending_validation',
    p_is_default,
    p_supabase_user_id,
    p_supabase_user_id
  )
  returning * into v_credential;

  insert into public.credential_audit_events (
    supabase_user_id,
    profile_id,
    platform_account_id,
    connected_broker_account_id,
    broker_credential_id,
    event_type,
    provider,
    environment,
    metadata
  )
  values (
    p_supabase_user_id,
    v_profile_id,
    p_platform_account_id,
    v_connected_broker_account_id,
    v_credential.id,
    'credential_created',
    'alpaca',
    p_environment,
    jsonb_build_object(
      'credential_source', 'user_supplied',
      'secret_last4', right(p_api_key, 4),
      'is_default', p_is_default
    )
  );

  return v_credential;
end;
$$;

revoke all on function public.create_alpaca_broker_credential(
  uuid,
  uuid,
  text,
  text,
  text,
  text,
  boolean
) from public, anon, authenticated;

grant execute on function public.create_alpaca_broker_credential(
  uuid,
  uuid,
  text,
  text,
  text,
  text,
  boolean
) to service_role;
