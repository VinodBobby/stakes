create table if not exists public.broker_credential_validations (
  id uuid primary key default gen_random_uuid(),
  supabase_user_id uuid not null references auth.users(id) on delete cascade,
  profile_id uuid null references public.app_user_profiles(id) on delete set null,
  platform_account_id uuid not null,
  connected_broker_account_id uuid null
    references public.connected_broker_accounts(id) on delete set null,
  broker_credential_id uuid null
    references public.broker_credentials(id) on delete set null,
  provider text not null default 'alpaca' check (provider in ('alpaca')),
  environment text not null check (environment in ('paper', 'live')),
  outcome text not null check (outcome in ('validated', 'failed')),
  provider_account_id text null,
  provider_status text null,
  provider_status_code integer null,
  error_category text null,
  request_metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists broker_credential_validations_owner_idx
  on public.broker_credential_validations (
    supabase_user_id,
    platform_account_id,
    created_at
  );

alter table public.broker_credential_validations enable row level security;

revoke all on public.broker_credential_validations from anon, authenticated;

grant select on public.broker_credential_validations to authenticated;
grant select, insert on public.broker_credential_validations to service_role;

drop policy if exists "Users can read their own broker credential validations"
  on public.broker_credential_validations;

create policy "Users can read their own broker credential validations"
on public.broker_credential_validations
for select
to authenticated
using (auth.uid() = supabase_user_id);

drop function if exists public.create_alpaca_broker_credential(
  uuid,
  uuid,
  text,
  text,
  text,
  text,
  boolean
);

drop function if exists public.create_alpaca_broker_credential(
  uuid,
  uuid,
  text,
  text,
  text,
  text,
  boolean,
  text,
  text,
  timestamptz
);

create or replace function public.create_alpaca_broker_credential(
  p_supabase_user_id uuid,
  p_platform_account_id uuid,
  p_environment text,
  p_nickname text,
  p_api_key text,
  p_api_secret text,
  p_is_default boolean default true,
  p_provider_account_id text default null,
  p_status text default 'pending_validation',
  p_last_validated_at timestamptz default null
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

  if p_status not in ('pending_validation', 'active') then
    raise exception 'Unsupported Alpaca credential status';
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
    provider_account_id,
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
    p_provider_account_id,
    p_status,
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
    provider_account_id,
    status,
    is_default,
    last_validated_at,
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
    p_provider_account_id,
    p_status,
    p_is_default,
    p_last_validated_at,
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
      'is_default', p_is_default,
      'status', p_status,
      'provider_account_id', p_provider_account_id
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
  boolean,
  text,
  text,
  timestamptz
) from public, anon, authenticated;

grant execute on function public.create_alpaca_broker_credential(
  uuid,
  uuid,
  text,
  text,
  text,
  text,
  boolean,
  text,
  text,
  timestamptz
) to service_role;

notify pgrst, 'reload schema';
