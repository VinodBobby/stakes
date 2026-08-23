alter table public.app_user_profiles
  add column if not exists active_platform_account_id uuid null;

create index if not exists app_user_profiles_active_platform_account_id_idx
  on public.app_user_profiles (active_platform_account_id);

notify pgrst, 'reload schema';
