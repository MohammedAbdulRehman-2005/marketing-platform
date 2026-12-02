-- Create least-privilege runtime role subject to PostgreSQL Row-Level Security (NOBYPASSRLS)
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'fliphq_app') THEN
        CREATE ROLE fliphq_app WITH LOGIN PASSWORD 'fliphq_app_dev' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$$;

GRANT CONNECT ON DATABASE fliphq TO fliphq_app;
GRANT USAGE ON SCHEMA public TO fliphq_app;
ALTER DEFAULT PRIVILEGES FOR ROLE fliphq_admin IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO fliphq_app;
ALTER DEFAULT PRIVILEGES FOR ROLE fliphq_admin IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO fliphq_app;
