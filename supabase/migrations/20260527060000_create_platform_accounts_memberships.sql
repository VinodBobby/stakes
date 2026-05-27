create table if not exists public.platform_accounts (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  status text not null default 'active'
    check (status in ('active', 'suspended', 'archived', 'disabled')),
  default_currency text not null default 'USD' check (char_length(default_currency) = 3),
  allowed_asset_classes text[] not null default '{}'::text[],
  feature_flags text[] not null default '{}'::text[],
  risk_limits jsonb not null default '{}'::jsonb,
  kill_switch text not null default 'inactive' check (kill_switch in ('inactive', 'armed')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.account_memberships (
  id uuid primary key default gen_random_uuid(),
  supabase_user_id uuid not null references auth.users(id) on delete cascade,
  profile_id uuid not null references public.app_user_profiles(id) on delete cascade,
  platform_account_id uuid not null references public.platform_accounts(id) on delete cascade,
  role text not null check (role in (
    'admin',
    'strategy_author',
    'reviewer',
    'operator',
    'trader_approver',
    'auditor'
  )),
  status text not null default 'active'
    check (status in ('active', 'invited', 'disabled', 'archived')),
  created_by uuid null references auth.users(id) on delete set null,
  updated_by uuid null references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (supabase_user_id, platform_account_id, role)
);

create index if not exists account_memberships_user_idx
  on public.account_memberships (supabase_user_id, status);

create index if not exists account_memberships_account_idx
  on public.account_memberships (platform_account_id, status);

create index if not exists account_memberships_profile_idx
  on public.account_memberships (profile_id);

create index if not exists account_memberships_created_by_idx
  on public.account_memberships (created_by);

create index if not exists account_memberships_updated_by_idx
  on public.account_memberships (updated_by);

create or replace function public.set_identity_mapping_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists set_platform_accounts_updated_at
  on public.platform_accounts;

create trigger set_platform_accounts_updated_at
before update on public.platform_accounts
for each row
execute function public.set_identity_mapping_updated_at();

drop trigger if exists set_account_memberships_updated_at
  on public.account_memberships;

create trigger set_account_memberships_updated_at
before update on public.account_memberships
for each row
execute function public.set_identity_mapping_updated_at();

insert into public.platform_accounts (
  id,
  name,
  status,
  default_currency,
  allowed_asset_classes,
  feature_flags,
  risk_limits,
  kill_switch
)
values
  (
    '6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1',
    'Internal Strategy Lab',
    'active',
    'USD',
    array['US equities', 'ETFs', 'cash'],
    array['AI proposals', 'Backtesting', 'Paper deployment'],
    jsonb_build_object(
      'maxStrategyAllocation', '25%',
      'maxSinglePosition', '10%',
      'minCashBuffer', '5%'
    ),
    'inactive'
  ),
  (
    '7e15af42-8e5c-471f-bb25-8ef38cdd6887',
    'ETF Rotation Desk',
    'active',
    'USD',
    array['ETFs', 'treasury ETFs', 'cash'],
    array['AI proposals', 'Backtesting'],
    jsonb_build_object(
      'maxStrategyAllocation', '20%',
      'maxSinglePosition', '15%',
      'minCashBuffer', '8%'
    ),
    'armed'
  )
on conflict (id) do update
set name = excluded.name,
    status = excluded.status,
    default_currency = excluded.default_currency,
    allowed_asset_classes = excluded.allowed_asset_classes,
    feature_flags = excluded.feature_flags,
    risk_limits = excluded.risk_limits,
    kill_switch = excluded.kill_switch;

alter table public.platform_accounts enable row level security;
alter table public.account_memberships enable row level security;

revoke all on public.platform_accounts from anon, authenticated;
revoke all on public.account_memberships from anon, authenticated;

grant select on public.platform_accounts to authenticated;
grant select on public.account_memberships to authenticated;

grant select, insert, update on public.platform_accounts to service_role;
grant select, insert, update on public.account_memberships to service_role;

drop policy if exists "Users can read accounts they belong to"
  on public.platform_accounts;

create policy "Users can read accounts they belong to"
on public.platform_accounts
for select
to authenticated
using (
  exists (
    select 1
    from public.account_memberships memberships
    where memberships.platform_account_id = platform_accounts.id
      and memberships.supabase_user_id = (select auth.uid())
      and memberships.status = 'active'
  )
);

drop policy if exists "Users can read their own memberships"
  on public.account_memberships;

create policy "Users can read their own memberships"
on public.account_memberships
for select
to authenticated
using ((select auth.uid()) = supabase_user_id);

notify pgrst, 'reload schema';
