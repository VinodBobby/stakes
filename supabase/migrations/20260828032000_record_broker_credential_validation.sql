create or replace function public.record_broker_credential_validation(
  p_supabase_user_id uuid,
  p_platform_account_id uuid,
  p_connected_broker_account_id uuid,
  p_broker_credential_id uuid,
  p_provider text,
  p_environment text,
  p_outcome text,
  p_provider_account_id text default null,
  p_provider_status text default null,
  p_provider_status_code integer default null,
  p_error_category text default null,
  p_request_metadata jsonb default '{}'::jsonb,
  p_validated_at timestamptz default null
)
returns public.broker_credential_validations
language plpgsql
set search_path = public
as $$
declare
  v_validation public.broker_credential_validations;
begin
  if p_outcome not in ('validated', 'failed') then
    raise exception 'Unsupported broker credential validation outcome';
  end if;

  if not exists (
    select 1
    from public.broker_credentials
    where id = p_broker_credential_id
      and connected_broker_account_id = p_connected_broker_account_id
      and supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id
      and provider = p_provider
      and environment = p_environment
  ) then
    raise exception 'Broker credential not found for validation';
  end if;

  if p_outcome = 'validated' then
    update public.broker_credentials
      set status = 'active',
          provider_account_id = coalesce(p_provider_account_id, provider_account_id),
          last_validated_at = p_validated_at,
          updated_by = p_supabase_user_id
    where id = p_broker_credential_id
      and connected_broker_account_id = p_connected_broker_account_id
      and supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id;

    update public.connected_broker_accounts
      set status = 'active',
          provider_account_id = coalesce(p_provider_account_id, provider_account_id)
    where id = p_connected_broker_account_id
      and supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id;
  else
    update public.broker_credentials
      set status = 'pending_validation',
          updated_by = p_supabase_user_id
    where id = p_broker_credential_id
      and connected_broker_account_id = p_connected_broker_account_id
      and supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id;

    update public.connected_broker_accounts
      set status = 'pending_validation'
    where id = p_connected_broker_account_id
      and supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id;
  end if;

  insert into public.broker_credential_validations (
    supabase_user_id,
    platform_account_id,
    connected_broker_account_id,
    broker_credential_id,
    provider,
    environment,
    outcome,
    provider_account_id,
    provider_status,
    provider_status_code,
    error_category,
    request_metadata
  )
  values (
    p_supabase_user_id,
    p_platform_account_id,
    p_connected_broker_account_id,
    p_broker_credential_id,
    p_provider,
    p_environment,
    p_outcome,
    p_provider_account_id,
    p_provider_status,
    p_provider_status_code,
    p_error_category,
    coalesce(p_request_metadata, '{}'::jsonb)
  )
  returning * into v_validation;

  return v_validation;
end;
$$;

revoke all on function public.record_broker_credential_validation(
  uuid,
  uuid,
  uuid,
  uuid,
  text,
  text,
  text,
  text,
  text,
  integer,
  text,
  jsonb,
  timestamptz
) from public, anon, authenticated;

grant execute on function public.record_broker_credential_validation(
  uuid,
  uuid,
  uuid,
  uuid,
  text,
  text,
  text,
  text,
  text,
  integer,
  text,
  jsonb,
  timestamptz
) to service_role;

notify pgrst, 'reload schema';
