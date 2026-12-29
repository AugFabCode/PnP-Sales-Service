\set ON_ERROR_STOP on
\getenv app_password PNP_APP_DB_PASSWORD
-- Dedicated application role; the application needs CREATEDB, not SUPERUSER.
SELECT 'CREATE ROLE pnp_app LOGIN CREATEDB NOSUPERUSER NOCREATEROLE NOREPLICATION'
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='pnp_app') \gexec
ALTER ROLE pnp_app WITH LOGIN CREATEDB NOSUPERUSER NOCREATEROLE NOREPLICATION PASSWORD :'app_password';
ALTER DATABASE sales OWNER TO pnp_app;
ALTER SCHEMA public OWNER TO pnp_app;
-- Upgrade existing v1 control tables without changing their contents.
SELECT format('ALTER TABLE %I.%I OWNER TO pnp_app',schemaname,tablename)
 FROM pg_tables WHERE schemaname='public' AND tableowner <> 'pnp_app' \gexec
