-- Run manually as the application database owner, separately in earthgrep_app and earthgrep_dev.
-- CONCURRENTLY avoids blocking writes; this file must NOT be wrapped in a transaction.
\set ON_ERROR_STOP on
SET lock_timeout = '1s';
SET statement_timeout = '5min';
CREATE INDEX CONCURRENTLY IF NOT EXISTS monitoring_messages_created ON public.messages (created_at);
CREATE INDEX CONCURRENTLY IF NOT EXISTS monitoring_ledger_created ON public.llm_calls (created_at);
CREATE INDEX CONCURRENTLY IF NOT EXISTS monitoring_ledger_job ON public.llm_calls (job_id);

