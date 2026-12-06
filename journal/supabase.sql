-- Dán toàn bộ đoạn này vào Supabase -> SQL Editor -> Run (chỉ chạy một lần)
create table if not exists public.kv (
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  key text not null,
  value jsonb not null,
  updated_at timestamptz not null default now(),
  primary key (user_id, key)
);
alter table public.kv enable row level security;
drop policy if exists "chi chu so huu" on public.kv;
create policy "chi chu so huu" on public.kv
  for all to authenticated
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

-- Cho phép tài khoản đã đăng nhập dùng bảng qua API (Supabase mới không tự cấp quyền này)
grant usage on schema public to authenticated;
grant select, insert, update, delete on public.kv to authenticated;
