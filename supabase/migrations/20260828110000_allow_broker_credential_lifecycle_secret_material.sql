create or replace function public.get_broker_credential_mutation_secret_material(
  p_supabase_user_id uuid,
  p_platform_account_id uuid,
  p_broker_credential_id uuid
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
  secondary_secret text,
  display_metadata jsonb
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
    secondary_secret.decrypted_secret as secondary_secret,
    connected_broker_accounts.display_metadata
  from public.broker_credentials
  join public.connected_broker_accounts
    on connected_broker_accounts.id = broker_credentials.connected_broker_account_id
   and connected_broker_accounts.supabase_user_id = broker_credentials.supabase_user_id
   and connected_broker_accounts.platform_account_id = broker_credentials.platform_account_id
  join vault.decrypted_secrets as primary_secret
    on primary_secret.id = broker_credentials.api_key_secret_ref
  join vault.decrypted_secrets as secondary_secret
    on secondary_secret.id = broker_credentials.api_secret_secret_ref
  where broker_credentials.supabase_user_id = p_supabase_user_id
    and broker_credentials.platform_account_id = p_platform_account_id
    and broker_credentials.id = p_broker_credential_id
    and broker_credentials.credential_source = 'user_supplied'
    and broker_credentials.status in ('pending_validation', 'active', 'invalid')
  limit 1;
$$;

revoke all on function public.get_broker_credential_mutation_secret_material(
  uuid,
  uuid,
  uuid
) from public, anon, authenticated;

grant execute on function public.get_broker_credential_mutation_secret_material(
  uuid,
  uuid,
  uuid
) to service_role;

notify pgrst, 'reload schema';
