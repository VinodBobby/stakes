-- Page active account members for system-notification fan-out.
-- The worker calls this only with the Supabase service-role key.
grant select on public.app_user_profiles to service_role;

create or replace function public.list_notification_audience(
  p_platform_account_id uuid,
  p_after uuid default null,
  p_limit integer default 500
)
returns table(
  supabase_user_id uuid,
  email text,
  display_name text
)
language sql
stable
security invoker
set search_path = ''
as $$
  select
    profiles.supabase_user_id,
    profiles.email,
    profiles.display_name
  from public.app_user_profiles profiles
  where profiles.status = 'active'
    and (p_after is null or profiles.supabase_user_id > p_after)
    and exists (
      select 1
      from public.account_memberships memberships
      join public.platform_accounts accounts
        on accounts.id = memberships.platform_account_id
      where memberships.supabase_user_id = profiles.supabase_user_id
        and memberships.platform_account_id = p_platform_account_id
        and memberships.status = 'active'
        and accounts.status = 'active'
    )
  order by profiles.supabase_user_id
  limit greatest(1, least(coalesce(p_limit, 500), 500));
$$;

revoke all on function public.list_notification_audience(uuid, uuid, integer)
  from public, anon, authenticated;
grant execute on function public.list_notification_audience(uuid, uuid, integer)
  to service_role;

notify pgrst, 'reload schema';
