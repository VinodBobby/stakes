alter table public.credential_audit_events
  drop constraint if exists credential_audit_events_event_type_check;

alter table public.credential_audit_events
  add constraint credential_audit_events_event_type_check
  check (event_type in (
    'credential_created',
    'credential_rotated',
    'credential_updated',
    'credential_update_blocked',
    'credential_update_failed',
    'credential_revoked',
    'credential_revoke_blocked',
    'credential_revoke_failed',
    'default_changed',
    'failed_validation',
    'fallback_used'
  ));

alter table public.credential_audit_events
  alter column provider drop not null,
  alter column environment drop not null;

-- vault.update_secret takes 4 arguments on newer Vault releases and 5 (with
-- new_key_id) on older ones, so grant whichever signature this project has.
do $$
declare
  v_signature regprocedure;
begin
  for v_signature in
    select p.oid::regprocedure
    from pg_proc as p
    join pg_namespace as n on n.oid = p.pronamespace
    where n.nspname = 'vault'
      and p.proname = 'update_secret'
  loop
    execute format('grant execute on function %s to service_role', v_signature);
  end loop;
end
$$;

create or replace function public.update_broker_credential(
  p_supabase_user_id uuid,
  p_platform_account_id uuid,
  p_broker_credential_id uuid,
  p_primary_key text default null,
  p_secondary_secret text default null,
  p_is_default boolean default null,
  p_display_metadata jsonb default null
)
returns public.broker_credentials
language plpgsql
set search_path = public, vault
as $$
declare
  v_profile_id uuid;
  v_credential public.broker_credentials;
  v_was_default boolean;
  v_secret_changed boolean;
  v_replacement_id uuid;
  v_replacement_connected_id uuid;
  v_event_type text;
begin
  select * into v_credential
  from public.broker_credentials
  where id = p_broker_credential_id
    and supabase_user_id = p_supabase_user_id
    and platform_account_id = p_platform_account_id
    and credential_source = 'user_supplied'
  for update;

  v_profile_id := v_credential.profile_id;

  if v_credential.id is null then
    raise exception 'Broker credential not found';
  end if;

  if v_credential.status in ('revoked', 'rotated') then
    raise exception 'Broker credential lifecycle update blocked';
  end if;

  if p_is_default is true
    and v_credential.status not in ('pending_validation', 'active') then
    raise exception 'Broker credential is not eligible to become default';
  end if;

  v_was_default := v_credential.is_default;
  v_secret_changed := p_primary_key is not null or p_secondary_secret is not null;

  if p_primary_key is not null then
    perform vault.update_secret(
      v_credential.api_key_secret_ref,
      p_primary_key,
      null,
      null
    );
  end if;

  if p_secondary_secret is not null then
    perform vault.update_secret(
      v_credential.api_secret_secret_ref,
      p_secondary_secret,
      null,
      null
    );
  end if;

  if p_is_default is true then
    update public.connected_broker_accounts
      set is_default = false
    where supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id
      and provider = v_credential.provider
      and environment = v_credential.environment
      and id <> v_credential.connected_broker_account_id;

    update public.broker_credentials
      set is_default = false,
          updated_by = p_supabase_user_id
    where supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id
      and provider = v_credential.provider
      and environment = v_credential.environment
      and id <> v_credential.id;
  end if;

  update public.broker_credentials
    set secret_last4 = case
          when p_primary_key is not null then right(p_primary_key, 4)
          else secret_last4
        end,
        status = case
          when v_secret_changed then 'pending_validation'
          else status
        end,
        is_default = coalesce(p_is_default, is_default),
        last_validated_at = case
          when v_secret_changed then null
          else last_validated_at
        end,
        updated_by = p_supabase_user_id
  where id = v_credential.id;

  update public.connected_broker_accounts
    set status = case
          when v_secret_changed then 'pending_validation'
          else status
        end,
        is_default = coalesce(p_is_default, is_default),
        display_metadata = coalesce(display_metadata, '{}'::jsonb)
          || coalesce(p_display_metadata, '{}'::jsonb)
  where id = v_credential.connected_broker_account_id
    and supabase_user_id = p_supabase_user_id
    and platform_account_id = p_platform_account_id;

  if p_is_default is false and v_was_default then
    select broker_credentials.id, broker_credentials.connected_broker_account_id
      into v_replacement_id, v_replacement_connected_id
    from public.broker_credentials
    where supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id
      and provider = v_credential.provider
      and environment = v_credential.environment
      and id <> v_credential.id
      and status in ('pending_validation', 'active')
    order by created_at desc
    limit 1;

    if v_replacement_id is not null then
      update public.connected_broker_accounts
        set is_default = false
      where supabase_user_id = p_supabase_user_id
        and platform_account_id = p_platform_account_id
        and provider = v_credential.provider
        and environment = v_credential.environment
        and id <> v_credential.connected_broker_account_id;

      update public.broker_credentials
        set is_default = false,
            updated_by = p_supabase_user_id
      where supabase_user_id = p_supabase_user_id
        and platform_account_id = p_platform_account_id
        and provider = v_credential.provider
        and environment = v_credential.environment
        and id <> v_credential.id;

      update public.broker_credentials
        set is_default = true,
            updated_by = p_supabase_user_id
      where id = v_replacement_id;

      update public.connected_broker_accounts
        set is_default = true
      where id = v_replacement_connected_id;
    end if;
  end if;

  if v_secret_changed then
    v_event_type := 'credential_rotated';
  elsif p_is_default is distinct from v_was_default then
    v_event_type := 'default_changed';
  else
    v_event_type := 'credential_updated';
  end if;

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
    v_credential.connected_broker_account_id,
    v_credential.id,
    v_event_type,
    v_credential.provider,
    v_credential.environment,
    jsonb_build_object(
      'outcome', 'succeeded',
      'secret_changed', v_secret_changed,
      'is_default', coalesce(p_is_default, v_was_default),
      'promoted_credential_id', v_replacement_id
    )
  );

  select * into v_credential
  from public.broker_credentials
  where id = p_broker_credential_id;
  return v_credential;
end;
$$;

revoke all on function public.update_broker_credential(
  uuid, uuid, uuid, text, text, boolean, jsonb
) from public, anon, authenticated;

grant execute on function public.update_broker_credential(
  uuid, uuid, uuid, text, text, boolean, jsonb
) to service_role;

create or replace function public.revoke_broker_credential(
  p_supabase_user_id uuid,
  p_platform_account_id uuid,
  p_broker_credential_id uuid
)
returns public.broker_credentials
language plpgsql
set search_path = public
as $$
declare
  v_profile_id uuid;
  v_credential public.broker_credentials;
  v_replacement public.broker_credentials;
begin
  select * into v_credential
  from public.broker_credentials
  where id = p_broker_credential_id
    and supabase_user_id = p_supabase_user_id
    and platform_account_id = p_platform_account_id
    and credential_source = 'user_supplied'
  for update;

  v_profile_id := v_credential.profile_id;

  if v_credential.id is null then
    raise exception 'Broker credential not found';
  end if;

  if v_credential.status in ('revoked', 'rotated') then
    raise exception 'Broker credential lifecycle revoke blocked';
  end if;

  update public.broker_credentials
    set status = 'revoked',
        is_default = false,
        updated_by = p_supabase_user_id
  where id = v_credential.id;

  update public.connected_broker_accounts
    set status = 'revoked',
        is_default = false
  where id = v_credential.connected_broker_account_id
    and supabase_user_id = p_supabase_user_id
    and platform_account_id = p_platform_account_id;

  if v_credential.is_default then
    select * into v_replacement
    from public.broker_credentials
    where supabase_user_id = p_supabase_user_id
      and platform_account_id = p_platform_account_id
      and provider = v_credential.provider
      and environment = v_credential.environment
      and id <> v_credential.id
      and status in ('pending_validation', 'active')
    order by created_at desc
    limit 1;

    if v_replacement.id is not null then
      update public.connected_broker_accounts
        set is_default = false
      where supabase_user_id = p_supabase_user_id
        and platform_account_id = p_platform_account_id
        and provider = v_credential.provider
        and environment = v_credential.environment
        and id <> v_credential.connected_broker_account_id;

      update public.broker_credentials
        set is_default = false,
            updated_by = p_supabase_user_id
      where supabase_user_id = p_supabase_user_id
        and platform_account_id = p_platform_account_id
        and provider = v_credential.provider
        and environment = v_credential.environment
        and id <> v_credential.id;

      update public.broker_credentials
        set is_default = true,
            updated_by = p_supabase_user_id
      where id = v_replacement.id;

      update public.connected_broker_accounts
        set is_default = true
      where id = v_replacement.connected_broker_account_id;
    end if;
  end if;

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
    v_credential.connected_broker_account_id,
    v_credential.id,
    'credential_revoked',
    v_credential.provider,
    v_credential.environment,
    jsonb_build_object(
      'outcome', 'succeeded',
      'promoted_credential_id', v_replacement.id
    )
  );

  select * into v_credential
  from public.broker_credentials
  where id = p_broker_credential_id;
  return v_credential;
end;
$$;

revoke all on function public.revoke_broker_credential(uuid, uuid, uuid)
  from public, anon, authenticated;

grant execute on function public.revoke_broker_credential(uuid, uuid, uuid)
  to service_role;

create or replace function public.record_broker_credential_lifecycle(
  p_supabase_user_id uuid,
  p_platform_account_id uuid,
  p_connected_broker_account_id uuid default null,
  p_broker_credential_id uuid default null,
  p_event_type text default null,
  p_provider text default null,
  p_environment text default null,
  p_metadata jsonb default '{}'::jsonb
)
returns void
language plpgsql
set search_path = public
as $$
declare
  v_profile_id uuid;
begin
  if p_event_type not in (
    'credential_update_blocked',
    'credential_update_failed',
    'credential_revoke_blocked',
    'credential_revoke_failed'
  ) then
    raise exception 'Unsupported broker credential lifecycle event';
  end if;

  select id into v_profile_id
  from public.app_user_profiles
  where supabase_user_id = p_supabase_user_id;

  if v_profile_id is null then
    raise exception 'Stakes profile not found for Supabase user';
  end if;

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
    p_connected_broker_account_id,
    p_broker_credential_id,
    p_event_type,
    p_provider,
    p_environment,
    coalesce(p_metadata, '{}'::jsonb)
  );
end;
$$;

revoke all on function public.record_broker_credential_lifecycle(
  uuid, uuid, uuid, uuid, text, text, text, jsonb
) from public, anon, authenticated;

grant execute on function public.record_broker_credential_lifecycle(
  uuid, uuid, uuid, uuid, text, text, text, jsonb
) to service_role;

notify pgrst, 'reload schema';
