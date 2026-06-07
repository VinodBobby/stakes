grant usage on schema vault to service_role;
grant select on vault.decrypted_secrets to service_role;

create or replace function public.get_broker_credential_secret_material(
  p_supabase_user_id uuid,
  p_platform_account_id uuid,
  p_broker_credential_id uuid default null,
  p_connected_broker_account_id uuid default null,
  p_provider text default null,
  p_environment text default null
)
returns table (
  broker_credential_id uuid,
  connected_broker_account_id uuid,
  provider text,
  environment text,
  provider_account_id text,
  status text,
  is_default boolean,
  primary_key text,
  secondary_secret text
)
language sql
set search_path = public, vault
as $$
  select
    broker_credentials.id as broker_credential_id,
    broker_credentials.connected_broker_account_id,
    broker_credentials.provider,
    broker_credentials.environment,
    broker_credentials.provider_account_id,
    broker_credentials.status,
    broker_credentials.is_default,
    primary_secret.decrypted_secret as primary_key,
    secondary_secret.decrypted_secret as secondary_secret
  from public.broker_credentials
  join vault.decrypted_secrets as primary_secret
    on primary_secret.id = broker_credentials.api_key_secret_ref
  join vault.decrypted_secrets as secondary_secret
    on secondary_secret.id = broker_credentials.api_secret_secret_ref
  where broker_credentials.supabase_user_id = p_supabase_user_id
    and broker_credentials.platform_account_id = p_platform_account_id
    and broker_credentials.credential_source = 'user_supplied'
    and broker_credentials.status in ('pending_validation', 'active')
    and (
      p_broker_credential_id is null
      or broker_credentials.id = p_broker_credential_id
    )
    and (
      p_connected_broker_account_id is null
      or broker_credentials.connected_broker_account_id = p_connected_broker_account_id
    )
    and (
      p_provider is null
      or broker_credentials.provider = p_provider
    )
    and (
      p_environment is null
      or broker_credentials.environment = p_environment
    )
  order by broker_credentials.is_default desc, broker_credentials.created_at desc
  limit 1;
$$;

revoke all on function public.get_broker_credential_secret_material(
  uuid,
  uuid,
  uuid,
  uuid,
  text,
  text
) from public, anon, authenticated;

grant execute on function public.get_broker_credential_secret_material(
  uuid,
  uuid,
  uuid,
  uuid,
  text,
  text
) to service_role;

notify pgrst, 'reload schema';
