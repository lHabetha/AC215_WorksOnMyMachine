-- Explicit administrator operation, never part of the application's startup migrations.
-- Requires current application migrations 0001..0006 (including users/chats/ledger).
-- Password comes from a protected environment, not a command argument or checked-in file.
\set ON_ERROR_STOP on
\getenv monitor_password MONITOR_DB_PASSWORD
BEGIN;
SET LOCAL lock_timeout = '1s';
SET LOCAL statement_timeout = '15s';
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'earthgrep_monitor') THEN
    CREATE ROLE earthgrep_monitor LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION CONNECTION LIMIT 6;
  END IF;
END $$;
ALTER ROLE earthgrep_monitor PASSWORD :'monitor_password';
ALTER ROLE earthgrep_monitor CONNECTION LIMIT 6;
ALTER ROLE earthgrep_monitor SET statement_timeout = '2s';
ALTER ROLE earthgrep_monitor SET lock_timeout = '500ms';
ALTER ROLE earthgrep_monitor SET idle_in_transaction_session_timeout = '5s';
ALTER ROLE earthgrep_monitor SET default_transaction_read_only = 'on';
SELECT format('GRANT CONNECT ON DATABASE %I TO earthgrep_monitor', current_database()) \gexec
CREATE SCHEMA IF NOT EXISTS monitoring;
REVOKE ALL ON SCHEMA monitoring FROM PUBLIC;
GRANT USAGE ON SCHEMA monitoring TO earthgrep_monitor;

-- A job is not necessarily a search: follow-up agent replies also count as jobs.
-- V2 can log a fallback query_runs row through the sweeper. Prefer its message and count once.
-- V1 exists only after completion; its lack of active rows does NOT mean its queue is empty.
CREATE OR REPLACE VIEW monitoring.jobs WITH (security_barrier = true) AS
WITH v2 AS (
  SELECT DISTINCT ON (m.job_id)
    m.job_id, m.created_at, m.finished_at, m.status, 'v2'::text AS harness,
    md5(c.user_id) AS user_key,
    CASE WHEN m.finished_at >= m.created_at
      THEN extract(epoch FROM (m.finished_at - m.created_at)) * 1000 END AS duration_ms,
    (SELECT sum(l.usd) FROM public.llm_calls l WHERE l.job_id = m.job_id) AS cost_usd,
    EXISTS (SELECT 1 FROM public.llm_calls l WHERE l.job_id = m.job_id) AS cost_known
  FROM public.messages m JOIN public.chats c ON c.id = m.chat_id
  WHERE m.role = 'agent' AND m.job_id IS NOT NULL AND m.created_at >= now() - interval '31 days'
  ORDER BY m.job_id, m.created_at DESC, m.id DESC
)
SELECT * FROM v2
UNION ALL
SELECT q.job_id, q.created_at, q.finished_at, q.status, 'v1'::text,
       md5(coalesce(q.user_id, 'unknown')),
       CASE WHEN q.finished_at >= q.created_at
         THEN extract(epoch FROM (q.finished_at - q.created_at)) * 1000 END,
       q.cost_usd, q.cost_usd IS NOT NULL
FROM public.query_runs q
WHERE q.created_at >= now() - interval '31 days'
  AND NOT EXISTS (SELECT 1 FROM public.messages m WHERE m.job_id = q.job_id AND m.role = 'agent')
  AND NOT EXISTS (SELECT 1 FROM public.llm_calls l WHERE l.job_id = q.job_id);

-- Authoritative cost stream: ledger survives deleted chats and late-arriving costs.
-- Do NOT sum messages.cost_usd plus llm_calls.usd: that would book the same spend twice.
CREATE OR REPLACE VIEW monitoring.cost_events WITH (security_barrier = true) AS
SELECT l.created_at, md5(l.user_id) AS user_key, 'v2'::text AS harness,
       l.purpose, l.model, l.usd AS cost_usd
FROM public.llm_calls l WHERE l.created_at >= now() - interval '93 days'
UNION ALL
SELECT q.created_at, md5(coalesce(q.user_id, 'unknown')), 'v1'::text, 'legacy_job'::text,
       'mixed/legacy'::text, q.cost_usd
FROM public.query_runs q
WHERE q.created_at >= now() - interval '93 days'
  AND NOT EXISTS (SELECT 1 FROM public.messages m WHERE m.job_id = q.job_id AND m.role = 'agent')
  AND NOT EXISTS (SELECT 1 FROM public.llm_calls l WHERE l.job_id = q.job_id);

GRANT SELECT ON monitoring.jobs, monitoring.cost_events TO earthgrep_monitor;
-- Reject inherited/direct accidental privileges rather than altering other application roles.
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'earthgrep_monitor'
             AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolinherit)) THEN
    RAISE EXCEPTION 'earthgrep_monitor must be a dedicated restricted role';
  END IF;
  IF EXISTS (SELECT FROM pg_auth_members WHERE member = 'earthgrep_monitor'::regrole) THEN
    RAISE EXCEPTION 'earthgrep_monitor must have no other role memberships';
  END IF;
  IF EXISTS (
    SELECT FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r','p','v','m','f')
      AND (has_any_column_privilege('earthgrep_monitor',c.oid,'INSERT,UPDATE')
           OR has_table_privilege('earthgrep_monitor',c.oid,'DELETE,TRUNCATE')
           OR (has_any_column_privilege('earthgrep_monitor',c.oid,'SELECT')
             -- PostGIS grants PUBLIC SELECT on its reference/metadata objects by default.
             -- Names alone are insufficient: require actual extension ownership as well.
             AND NOT (c.relname IN ('spatial_ref_sys','geography_columns','geometry_columns')
               AND EXISTS (SELECT FROM pg_depend d JOIN pg_extension e ON e.oid=d.refobjid
                 WHERE d.classid='pg_class'::regclass AND d.objid=c.oid
                   AND d.refclassid='pg_extension'::regclass AND d.deptype='e' AND e.extname='postgis'))))
  ) THEN
    RAISE EXCEPTION 'monitor role unexpectedly has raw application access; review grants';
  END IF;
  IF has_schema_privilege('earthgrep_monitor', 'public', 'CREATE')
     OR has_schema_privilege('earthgrep_monitor', 'monitoring', 'CREATE')
     OR has_database_privilege('earthgrep_monitor', current_database(), 'CREATE') THEN
    RAISE EXCEPTION 'monitor role unexpectedly can create permanent objects';
  END IF;
END $$;
COMMIT;

