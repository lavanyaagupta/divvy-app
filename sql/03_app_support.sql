-- Run once as the database owner (divvyadmin). Replace CHANGE_ME with a letters-and-numbers password.

-- 1. Speeds up "latest snapshot" and the time-window analytics. Takes a few seconds on 1.7M rows.
CREATE INDEX IF NOT EXISTS ix_status_snapshot_ts ON status_snapshot (snapshot_ts DESC);

-- 2. A read-only login for the deployed app (least privilege; the API only ever runs SELECT).
CREATE ROLE divvy_app LOGIN PASSWORD 'CHANGE_ME';
GRANT CONNECT ON DATABASE divvy TO divvy_app;
GRANT USAGE ON SCHEMA public TO divvy_app;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO divvy_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO divvy_app;

-- 3. When the gold star schema lives in its own schema, repeat the grants for it, e.g.:
-- GRANT USAGE ON SCHEMA gold TO divvy_app;
-- GRANT SELECT ON ALL TABLES IN SCHEMA gold TO divvy_app;
-- ALTER DEFAULT PRIVILEGES IN SCHEMA gold GRANT SELECT ON TABLES TO divvy_app;
