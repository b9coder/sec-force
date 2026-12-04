-- Runs once when the Postgres container initialises an empty data directory.
-- Read-only role used for every analytical query (SELECT on the secdata schema is granted by the seed step).
CREATE ROLE secforce_reader LOGIN PASSWORD 'secforce_reader';
GRANT CONNECT ON DATABASE secforce TO secforce_reader;
