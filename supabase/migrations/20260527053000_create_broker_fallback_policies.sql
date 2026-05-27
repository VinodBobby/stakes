create table if not exists public.broker_fallback_policies (
  id uuid primary key default gen_random_uuid(),
  platform_account_id uuid not null,
  provider text not null default 'alpaca' check (provider in ('alpaca')),
  environment text not null check (environment in ('paper', 'live')),
  fallback_source text not null default 'env_paper_fallback'
    check (fallback_source in ('env_paper_fallback')),
  fallback_allowed boolean not null default true,
  status text not null default 'active' check (status in ('active', 'disabled')),
  reason text null,
  last_used_at timestamptz null,
  created_by uuid null references auth.users(id) on delete set null,
  updated_by uuid null references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (environment = 'paper' or fallback_allowed = false),
  unique (platform_account_id, provider, environment, fallback_source)
);

create index if not exists broker_fallback_policies_account_idx
  on public.broker_fallback_policies (platform_account_id, provider, environment);

create or replace function public.set_broker_fallback_policies_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists set_broker_fallback_policies_updated_at
  on public.broker_fallback_policies;

create trigger set_broker_fallback_policies_updated_at
before update on public.broker_fallback_policies
for each row
execute function public.set_broker_fallback_policies_updated_at();

alter table public.broker_fallback_policies enable row level security;

revoke all on public.broker_fallback_policies from anon, authenticated;

grant select, insert, update on public.broker_fallback_policies to service_role;

notify pgrst, 'reload schema';
