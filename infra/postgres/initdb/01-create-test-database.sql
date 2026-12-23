-- Creates the database used by the host integration tests (TEST_DATABASE_URL).
-- The official postgres image runs this only when the data volume is empty (first start).
-- For an existing volume, create it manually:
--   docker compose exec postgres createdb -U futverso -E UTF8 futverso_test
CREATE DATABASE futverso_test;
