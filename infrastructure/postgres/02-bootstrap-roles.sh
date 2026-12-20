#!/usr/bin/env bash
set -euo pipefail

DB_NAME="${POSTGRES_DB:-nexora_wallet}"
ADMIN_USER="${POSTGRES_USER:-nexora}"
MIGRATOR_PASS="${POSTGRES_MIGRATOR_PASSWORD:-nexora_migrator_dev_pass}"
APP_PASS="${POSTGRES_APP_PASSWORD:-nexora_app_dev_pass}"
RO_PASS="${POSTGRES_READONLY_PASSWORD:-nexora_ro_dev_pass}"

psql -v ON_ERROR_STOP=1 --username "$ADMIN_USER" --dbname "$DB_NAME" \
  -v mig_pass="$MIGRATOR_PASS" \
  -v app_pass="$APP_PASS" \
  -v ro_pass="$RO_PASS" <<'EOSQL'
ALTER ROLE nexora_migrator WITH LOGIN PASSWORD :'mig_pass';
ALTER ROLE nexora_app WITH LOGIN PASSWORD :'app_pass';
ALTER ROLE nexora_readonly WITH LOGIN PASSWORD :'ro_pass';

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT ALL ON SCHEMA public TO CURRENT_USER, nexora_migrator;
GRANT USAGE ON SCHEMA public TO nexora_app, nexora_readonly;

REVOKE CREATE ON SCHEMA public FROM PUBLIC, nexora_app, nexora_readonly;

-- Allow nexora_app / nexora_readonly to connect
EOSQL

psql -v ON_ERROR_STOP=1 --username "$ADMIN_USER" --dbname "$DB_NAME" <<EOSQL
GRANT CONNECT ON DATABASE "${DB_NAME}" TO nexora_migrator, nexora_app, nexora_readonly;

-- Default privileges for tables/sequences created by the admin/migrator user
ALTER DEFAULT PRIVILEGES FOR ROLE "${ADMIN_USER}" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO nexora_app;
ALTER DEFAULT PRIVILEGES FOR ROLE "${ADMIN_USER}" IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO nexora_app;
ALTER DEFAULT PRIVILEGES FOR ROLE "${ADMIN_USER}" IN SCHEMA public
  GRANT SELECT ON TABLES TO nexora_readonly;

ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO nexora_app;
ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrator IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO nexora_app;
ALTER DEFAULT PRIVILEGES FOR ROLE nexora_migrator IN SCHEMA public
  GRANT SELECT ON TABLES TO nexora_readonly;
EOSQL
