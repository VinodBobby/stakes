alter table public.connected_broker_accounts
  drop constraint if exists connected_broker_accounts_provider_check;

alter table public.connected_broker_accounts
  add constraint connected_broker_accounts_provider_check
  check (provider in ('alpaca', 'schwab', 'robinhood'));

alter table public.broker_credentials
  drop constraint if exists broker_credentials_provider_check;

alter table public.broker_credentials
  add constraint broker_credentials_provider_check
  check (provider in ('alpaca', 'schwab', 'robinhood'));

alter table public.credential_audit_events
  drop constraint if exists credential_audit_events_provider_check;

alter table public.credential_audit_events
  add constraint credential_audit_events_provider_check
  check (provider in ('alpaca', 'schwab', 'robinhood'));

alter table public.broker_credential_validations
  drop constraint if exists broker_credential_validations_provider_check;

alter table public.broker_credential_validations
  add constraint broker_credential_validations_provider_check
  check (provider in ('alpaca', 'schwab', 'robinhood'));

create or replace function public.create_broker_credential(
  p_supabase_user_id uuid,
  p_platform_account_id uuid,
  p_provider text,
  p_environment text,
  p_nickname text,
  p_primary_key text,
  p_secondary_secret text,
  p_is_default boolean default true,
  p_provider_account_id text default null,
  p_status text default 'pending_validation',
  p_display_metadata jsonb default '{}'::jsonb
)
returns public.broker_credentials
language plpgsql
set search_path = public, vault
as $$
declare
  v_profile_id uuid;
  v_connected_broker_account_id uuid;
  v_primary_secret_ref uuid;
  v_secondary_secret_ref uuid;
  v_credential public.broker_credentials;
begin
  if p_provider not in ('alpaca', 'schwab', 'robinhood') then
    raise exception 'Unsupported broker provider';
  end if;

  if p_provider = 'alpaca' and p_environment not in ('paper', 'live') then
    raise exception 'Unsupported broker credential environment';
  end if;

  if p_provider in ('schwab', 'robinhood') and p_environment <> 'live' then
    raise exception 'Production broker credentials must use live environment';
  end if;

  if p_status not in ('pending_validation', 'active') then
    raise exception 'Unsupported broker credential status';
  end if;

  select id
    into v_profile_id
  from public.app_user_profiles
  where supabase_user_id = p_supabase_user_id;

  if v_profile_id is null then
    raise exception 'Stakes profile not found for Supabase user';
  end if;

  v_primary_secret_ref := vault.create_secret(
    p_primary_key,
    'stakes/' || p_provider || '/' || p_supabase_user_id || '/' || gen_random_uuid(),
    'Stakes ' || p_provider || ' primary credential',
    null
  );
  v_secondary_secret_ref := vault.create_secret(
    p_secondary_secret,
    'stakes/' || p_provider || '/' || p_supabase_user_id || '/' || gen_random_uuid(),
    'Stakes ' || p_provider || ' secondary credential',
    null
  );

  if p_is_default then
    update public.connected_broker_accounts
      set is_default = false
    where supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id
      and provider = p_provider
      and environment = p_environment;

    update public.broker_credentials
      set is_default = false,
          updated_by = p_supabase_user_id
    where supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id
      and provider = p_provider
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
    is_default,
    display_metadata
  )
  values (
    p_supabase_user_id,
    v_profile_id,
    p_platform_account_id,
    p_provider,
    p_environment,
    p_nickname,
    p_provider_account_id,
    p_status,
    p_is_default,
    coalesce(p_display_metadata, '{}'::jsonb)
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
    p_provider,
    p_environment,
    'user_supplied',
    v_primary_secret_ref,
    v_secondary_secret_ref,
    right(p_primary_key, 4),
    p_provider_account_id,
    p_status,
    p_is_default,
    null,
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
    p_provider,
    p_environment,
    jsonb_build_object(
      'credential_source', 'user_supplied',
      'secret_last4', right(p_primary_key, 4),
      'is_default', p_is_default,
      'status', p_status,
      'provider_account_id', p_provider_account_id
    )
  );

  return v_credential;
end;
$$;

revoke all on function public.create_broker_credential(
  uuid,
  uuid,
  text,
  text,
  text,
  text,
  text,
  boolean,
  text,
  text,
  jsonb
) from public, anon, authenticated;

grant execute on function public.create_broker_credential(
  uuid,
  uuid,
  text,
  text,
  text,
  text,
  text,
  boolean,
  text,
  text,
  jsonb
) to service_role;

notify pgrst, 'reload schema';
