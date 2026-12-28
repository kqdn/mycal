-- Push subscriptions (Milestone 11e): one row per device that turned check-in notifications on.
--
-- The endpoint is the key, so a device belongs to one account at a time: saving it as another
-- user moves it. Row-level security can't allow that move (the row isn't the caller's yet), so
-- every write goes through save_push_subscription, a SECURITY DEFINER function owned by the
-- tables' owner. Row-level security is enabled but not forced on this table only: the owner (and
-- so the function) skips the policies, while mycal_app is bound by them and has no INSERT or
-- UPDATE grant. Only migrations and the scripts in solver/scripts connect as the owner.

CREATE TABLE push_subscriptions (
    endpoint text PRIMARY KEY,
    user_id uuid NOT NULL,
    p256dh text NOT NULL,
    auth text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX push_subscriptions_user ON push_subscriptions (user_id);

ALTER TABLE push_subscriptions ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_rows ON push_subscriptions USING (user_id = app_user());

GRANT SELECT, DELETE ON push_subscriptions TO mycal_app;

-- Save this device's subscription for the signed-in user (app.user_id), taking the endpoint over
-- from whichever user had it. It writes only the caller's id and returns nothing about the old row.
CREATE FUNCTION save_push_subscription(p_endpoint text, p_p256dh text, p_auth text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    caller uuid := public.app_user();
BEGIN
    IF caller IS NULL THEN
        RAISE EXCEPTION 'no signed-in user' USING ERRCODE = 'insufficient_privilege';
    END IF;
    INSERT INTO public.push_subscriptions (endpoint, user_id, p256dh, auth)
    VALUES (p_endpoint, caller, p_p256dh, p_auth)
    ON CONFLICT (endpoint) DO UPDATE
        SET user_id = caller, p256dh = excluded.p256dh, auth = excluded.auth, updated_at = pg_catalog.now();
END
$$;

REVOKE ALL ON FUNCTION save_push_subscription(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION save_push_subscription(text, text, text) TO mycal_app;
