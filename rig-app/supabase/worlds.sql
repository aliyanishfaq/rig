-- Accounts are managed by Supabase Auth. Source clips never enter the public feed.
create table public.rig_worlds (
  id text primary key check (id ~ '^[a-f0-9]{32}$'),
  owner_id uuid not null references auth.users(id) on delete cascade,
  title text not null check (char_length(title) between 1 and 120),
  creator_name text not null default 'Rig creator' check (char_length(creator_name) between 1 and 60),
  published boolean not null default false,
  created_at timestamptz not null default now(),
  published_at timestamptz
);
alter table public.rig_worlds enable row level security;
create index rig_worlds_owner on public.rig_worlds(owner_id, created_at desc);
create index rig_worlds_feed on public.rig_worlds(published_at desc, id) where published;
revoke all on public.rig_worlds from anon, authenticated;
grant select on public.rig_worlds to anon, authenticated;
grant insert (id, owner_id, title, creator_name, created_at) on public.rig_worlds to authenticated;
grant update (title, creator_name, published, published_at) on public.rig_worlds to authenticated;
grant delete on public.rig_worlds to authenticated;
create policy "Published worlds are readable" on public.rig_worlds for select to anon, authenticated using (published);
create policy "Owners read private worlds" on public.rig_worlds for select to authenticated using ((select auth.uid()) = owner_id);
create policy "Owners create private worlds" on public.rig_worlds for insert to authenticated with check ((select auth.uid()) = owner_id and not published);
create policy "Owners manage their worlds" on public.rig_worlds for update to authenticated using ((select auth.uid()) = owner_id) with check ((select auth.uid()) = owner_id);
create policy "Owners remove their worlds" on public.rig_worlds for delete to authenticated using ((select auth.uid()) = owner_id);
