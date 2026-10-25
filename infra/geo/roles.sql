-- Roles of the Geo database `osm` (run by infra/gcp/vm/deploy-vm.sh at every deploy; idempotent).
--   osm_admin  superuser and owner of everything (created by the postgis image); pg_hba.conf admits it only from the VM.
--   osm_reader SELECT only, read-only transactions, 60 s statement timeout; used by earthgrep_tools on the App VMs.
-- The password comes from the environment variable OSM_READER_PASSWORD (psql \getenv), never from argv or a log.
\getenv reader_pw OSM_READER_PASSWORD
SELECT :'reader_pw' <> '' AS has_pw \gset
\if :has_pw
\else
  \echo 'roles.sql: OSM_READER_PASSWORD is empty'
  \quit
\endif

SELECT 'CREATE ROLE osm_reader LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'osm_reader') \gexec
-- ALTER ROLE ... PASSWORD is not logged (log_statement stays 'none').
SELECT format('ALTER ROLE osm_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD %L', :'reader_pw') \gexec
ALTER ROLE osm_reader SET default_transaction_read_only = on;
ALTER ROLE osm_reader SET statement_timeout = '60s';
ALTER ROLE osm_reader CONNECTION LIMIT 40;

REVOKE ALL ON DATABASE osm FROM PUBLIC;
GRANT CONNECT ON DATABASE osm TO osm_reader;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO osm_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO osm_reader;
-- osm2pgsql (re)creates its tables as osm_admin: those get SELECT for osm_reader automatically.
ALTER DEFAULT PRIVILEGES FOR ROLE osm_admin IN SCHEMA public GRANT SELECT ON TABLES TO osm_reader;
