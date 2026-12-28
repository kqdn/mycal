-- The API checks at startup that the database has exactly the migrations its code has (store.check_schema),
-- and it connects as mycal_app, which has no owner rights (migrations run from `uv run mycal-migrate`).
GRANT SELECT ON schema_migrations TO mycal_app;
