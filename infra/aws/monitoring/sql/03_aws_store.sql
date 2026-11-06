-- Run as owner in a SEPARATE earthgrep_monitoring database, never an application database.
\set ON_ERROR_STOP on
\getenv monitor_password MONITOR_DB_PASSWORD
\getenv collector_password MONITOR_COLLECTOR_PASSWORD
BEGIN;
SET LOCAL lock_timeout = '1s';
SET LOCAL statement_timeout = '15s';
DO $$ BEGIN
  IF current_database() IN ('earthgrep_app', 'earthgrep_dev', 'osm', 'postgres') THEN
    RAISE EXCEPTION 'Use a dedicated monitoring database';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'earthgrep_monitor') THEN
    CREATE ROLE earthgrep_monitor LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION CONNECTION LIMIT 6;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'earthgrep_monitor_writer') THEN
    CREATE ROLE earthgrep_monitor_writer LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION CONNECTION LIMIT 2;
  END IF;
END $$;
ALTER ROLE earthgrep_monitor PASSWORD :'monitor_password';
ALTER ROLE earthgrep_monitor CONNECTION LIMIT 6;
ALTER ROLE earthgrep_monitor_writer PASSWORD :'collector_password';
ALTER ROLE earthgrep_monitor SET statement_timeout = '2s';
ALTER ROLE earthgrep_monitor SET default_transaction_read_only = 'on';
ALTER ROLE earthgrep_monitor_writer SET statement_timeout = '5s';
ALTER ROLE earthgrep_monitor_writer SET lock_timeout = '500ms';
SELECT format('GRANT CONNECT ON DATABASE %I TO earthgrep_monitor, earthgrep_monitor_writer', current_database()) \gexec
CREATE SCHEMA IF NOT EXISTS monitoring;
REVOKE ALL ON SCHEMA monitoring FROM PUBLIC;
GRANT USAGE ON SCHEMA monitoring TO earthgrep_monitor, earthgrep_monitor_writer;
CREATE TABLE IF NOT EXISTS monitoring.collection_status (
  source text PRIMARY KEY CHECK (source IN ('cost', 'guardduty', 'cloudtrail', 'fleet')),
  status text NOT NULL CHECK (status IN ('ok', 'error', 'disabled')),
  attempted_at timestamptz NOT NULL, succeeded_at timestamptz, error_code text
);
-- Re-runnable upgrade of installs made before the fleet source existed (6 Nov 2026).
ALTER TABLE monitoring.collection_status DROP CONSTRAINT IF EXISTS collection_status_source_check;
ALTER TABLE monitoring.collection_status ADD CONSTRAINT collection_status_source_check
  CHECK (source IN ('cost', 'guardduty', 'cloudtrail', 'fleet'));
CREATE TABLE IF NOT EXISTS monitoring.aws_cost (
  date date PRIMARY KEY, amount_usd numeric(18,6) NOT NULL, estimated boolean NOT NULL,
  collected_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS monitoring.security_counts (
  severity text PRIMARY KEY CHECK (severity IN ('critical', 'high', 'medium', 'low', 'informational')),
  finding_count integer NOT NULL CHECK (finding_count >= 0), collected_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS monitoring.audit_counts (
  event_source text NOT NULL, event_name text NOT NULL,
  event_count integer NOT NULL CHECK (event_count >= 0), period_start timestamptz NOT NULL,
  collected_at timestamptz NOT NULL, PRIMARY KEY (event_source, event_name)
);
-- Fleet: every VM tagged Project=earthgrep (latest snapshot), its CPU/RAM/disk samples (14 days), bucket sizes.
CREATE TABLE IF NOT EXISTS monitoring.fleet_instances (
  instance_id text PRIMARY KEY, name text NOT NULL, instance_type text NOT NULL,
  state text NOT NULL CHECK (state IN ('pending', 'running', 'stopping', 'stopped')),
  vcpus integer, memory_mib integer, launched_at timestamptz, collected_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS monitoring.fleet_samples (
  sampled_at timestamptz NOT NULL, instance_id text NOT NULL, name text NOT NULL,
  metric text NOT NULL CHECK (metric IN ('cpu_percent', 'mem_used_percent', 'disk_used_percent', 'disk_total_bytes')),
  path text NOT NULL DEFAULT '', value double precision NOT NULL,
  PRIMARY KEY (instance_id, metric, path, sampled_at)
);
CREATE INDEX IF NOT EXISTS fleet_samples_time ON monitoring.fleet_samples (sampled_at);
CREATE TABLE IF NOT EXISTS monitoring.bucket_sizes (
  bucket text NOT NULL, storage_type text NOT NULL, size_bytes double precision, object_count double precision,
  measured_at timestamptz, collected_at timestamptz NOT NULL, PRIMARY KEY (bucket, storage_type)
);
GRANT SELECT ON ALL TABLES IN SCHEMA monitoring TO earthgrep_monitor;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA monitoring TO earthgrep_monitor_writer;
DO $$ DECLARE name text; BEGIN
  FOREACH name IN ARRAY ARRAY['earthgrep_monitor', 'earthgrep_monitor_writer'] LOOP
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = name
               AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolinherit))
       OR EXISTS (SELECT FROM pg_auth_members WHERE member = name::regrole) THEN
      RAISE EXCEPTION 'Monitoring roles must be restricted and have no memberships';
    END IF;
    IF has_schema_privilege(name, 'public', 'CREATE')
       OR has_schema_privilege(name, 'monitoring', 'CREATE')
       OR has_database_privilege(name, current_database(), 'CREATE') THEN
      RAISE EXCEPTION 'Monitoring roles must not own or create permanent objects';
    END IF;
  END LOOP;
END $$;
COMMIT;
