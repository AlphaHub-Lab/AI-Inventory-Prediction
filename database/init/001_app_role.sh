#!/bin/sh
set -eu

psql --set=ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set=app_password="$APP_DATABASE_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE inventory_app LOGIN PASSWORD %L CREATEDB', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'inventory_app')
\gexec

ALTER ROLE inventory_app LOGIN PASSWORD :'app_password' CREATEDB NOSUPERUSER NOBYPASSRLS;
ALTER DATABASE inventory OWNER TO inventory_app;
GRANT CONNECT ON DATABASE inventory TO inventory_app;
SQL
