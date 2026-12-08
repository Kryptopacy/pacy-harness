-- ============================================================================
-- Pacy Labs TOWIU (Pacy Harness) — Supabase Auth & Database Schema
-- ============================================================================
-- Run this migration in your Pacy Labs Supabase SQL Editor (or via Supabase CLI).
-- Security posture:
--   * RLS enabled on every table in public schema.
--   * Policies strictly use (select auth.uid()) = user_id (never user_metadata).
--   * Explicit GRANT to authenticated role only (never anon).
--   * Daemon forwards the user's own Supabase JWT — no service_role key needed.
-- ============================================================================

-- 1. Operator Sessions (mirrors local JSONL session metadata across devices)
create table if not exists public.towiu_sessions (
    id text primary key,
    user_id uuid not null references auth.users(id) on delete cascade,
    title text not null default 'Untitled Session',
    branch text,
    workspace_root text,
    policy text not null default 'safe_coding',
    status text not null default 'active',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists idx_towiu_sessions_user_updated
    on public.towiu_sessions (user_id, updated_at desc);

alter table public.towiu_sessions enable row level security;

create policy "Users can view own sessions"
    on public.towiu_sessions for select
    to authenticated
    using ((select auth.uid()) = user_id);

create policy "Users can insert own sessions"
    on public.towiu_sessions for insert
    to authenticated
    with check ((select auth.uid()) = user_id);

create policy "Users can update own sessions"
    on public.towiu_sessions for update
    to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

create policy "Users can delete own sessions"
    on public.towiu_sessions for delete
    to authenticated
    using ((select auth.uid()) = user_id);

grant select, insert, update, delete on public.towiu_sessions to authenticated;


-- 2. Benchmark & Conformance Evaluation Runs
create table if not exists public.towiu_eval_runs (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    suite text not null,
    total integer not null default 0,
    passed integer not null default 0,
    pass_rate double precision not null default 0,
    elapsed_seconds double precision not null default 0,
    results jsonb not null default '[]'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists idx_towiu_eval_runs_user_created
    on public.towiu_eval_runs (user_id, created_at desc);

alter table public.towiu_eval_runs enable row level security;

create policy "Users can view own eval runs"
    on public.towiu_eval_runs for select
    to authenticated
    using ((select auth.uid()) = user_id);

create policy "Users can insert own eval runs"
    on public.towiu_eval_runs for insert
    to authenticated
    with check ((select auth.uid()) = user_id);

create policy "Users can delete own eval runs"
    on public.towiu_eval_runs for delete
    to authenticated
    using ((select auth.uid()) = user_id);

grant select, insert, delete on public.towiu_eval_runs to authenticated;


-- 3. Non-Secret Operator Preferences (BYOK API keys stay browser-local / daemon-env)
create table if not exists public.towiu_user_settings (
    user_id uuid primary key references auth.users(id) on delete cascade,
    default_policy text not null default 'full_access',
    preferred_model_name text,
    preferred_base_url text,
    updated_at timestamptz not null default now()
);

alter table public.towiu_user_settings enable row level security;

create policy "Users can view own settings"
    on public.towiu_user_settings for select
    to authenticated
    using ((select auth.uid()) = user_id);

create policy "Users can insert own settings"
    on public.towiu_user_settings for insert
    to authenticated
    with check ((select auth.uid()) = user_id);

create policy "Users can update own settings"
    on public.towiu_user_settings for update
    to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

grant select, insert, update on public.towiu_user_settings to authenticated;
