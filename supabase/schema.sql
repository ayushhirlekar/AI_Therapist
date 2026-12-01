-- =============================================================================
-- NEO — Supabase schema and Row Level Security
--
-- Run this once in your project's SQL Editor (Dashboard → SQL Editor → New
-- query → paste → Run). It is idempotent, so re-running is safe.
--
-- Ownership is enforced by RLS at the database, not by application code. Even
-- if a query in the app forgets to filter by user, Postgres will not return
-- another person's rows.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- Tables
-- -----------------------------------------------------------------------------

create table if not exists public.sessions (
    id              uuid primary key default gen_random_uuid(),
    user_id         uuid not null references auth.users (id) on delete cascade,
    started_at      timestamptz not null default now(),
    ended_at        timestamptz,
    session_summary text,
    emotion_summary jsonb            -- [{label, score}, …]
);

comment on table public.sessions is 'One therapy conversation, owned by a single user.';

create table if not exists public.turns (
    id             bigint generated always as identity primary key,
    session_id     uuid not null references public.sessions (id) on delete cascade,
    -- user_id is denormalised onto turns deliberately: it lets the RLS policy
    -- below be a plain column comparison instead of a join on every row.
    user_id        uuid not null references auth.users (id) on delete cascade,
    role           text not null check (role in ('user', 'assistant')),
    content        text not null,
    audio_path     text,
    emotion_labels jsonb,
    created_at     timestamptz not null default now()
);

comment on table public.turns is 'A single message within a session.';

-- -----------------------------------------------------------------------------
-- Indexes
-- -----------------------------------------------------------------------------

-- Transcript reads are always scoped to one session, in order.
create index if not exists idx_turns_session on public.turns (session_id, id);

-- History and Insights list a user's sessions by recency.
create index if not exists idx_sessions_user_recent
    on public.sessions (user_id, coalesce(ended_at, started_at) desc);

create index if not exists idx_turns_user on public.turns (user_id);

-- -----------------------------------------------------------------------------
-- Row Level Security
--
-- Without `enable row level security` the anon key can read every row in the
-- table. These tables hold mental-health transcripts, so this is the single
-- most important statement in this file.
-- -----------------------------------------------------------------------------

alter table public.sessions enable row level security;
alter table public.turns    enable row level security;

-- `with check` covers inserts and updates; `using` covers select and delete.
-- Both are required — `using` alone would let a user insert a row owned by
-- somebody else.

drop policy if exists "Users read their own sessions" on public.sessions;
create policy "Users read their own sessions"
    on public.sessions for select
    using (auth.uid() = user_id);

drop policy if exists "Users create their own sessions" on public.sessions;
create policy "Users create their own sessions"
    on public.sessions for insert
    with check (auth.uid() = user_id);

drop policy if exists "Users update their own sessions" on public.sessions;
create policy "Users update their own sessions"
    on public.sessions for update
    using (auth.uid() = user_id)
    with check (auth.uid() = user_id);

drop policy if exists "Users delete their own sessions" on public.sessions;
create policy "Users delete their own sessions"
    on public.sessions for delete
    using (auth.uid() = user_id);

drop policy if exists "Users read their own turns" on public.turns;
create policy "Users read their own turns"
    on public.turns for select
    using (auth.uid() = user_id);

drop policy if exists "Users create their own turns" on public.turns;
create policy "Users create their own turns"
    on public.turns for insert
    with check (auth.uid() = user_id);

drop policy if exists "Users delete their own turns" on public.turns;
create policy "Users delete their own turns"
    on public.turns for delete
    using (auth.uid() = user_id);

-- -----------------------------------------------------------------------------
-- Convenience view for the History and Insights pages
--
-- Returns one row per session with its message count. It is not SECURITY
-- DEFINER, so it runs as the caller and the policies above still apply.
-- -----------------------------------------------------------------------------

create or replace view public.session_overview as
select
    s.id,
    s.user_id,
    s.started_at,
    s.ended_at,
    s.session_summary,
    s.emotion_summary,
    count(t.id)        as message_count,
    max(t.created_at)  as last_message_at
from public.sessions s
join public.turns t on t.session_id = s.id
group by s.id;

-- Views do not inherit RLS from their base tables in every Postgres version;
-- this makes the caller's permissions apply rather than the view owner's.
alter view public.session_overview set (security_invoker = on);

-- -----------------------------------------------------------------------------
-- Account deletion
--
-- `on delete cascade` above means removing a user from auth.users removes all
-- of their sessions and turns. Health data should not outlive the account.
-- -----------------------------------------------------------------------------
