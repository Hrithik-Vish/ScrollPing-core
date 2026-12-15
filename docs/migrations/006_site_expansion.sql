-- =====================================================================================
-- 006: site expansion (link tiers and the sustained-fallback health rule)
--
-- WHAT IT ADDS
--   * pending_notifications.link_tier   1 = direct chapter link, 2 = the title's page, 3 = the site's home URL.
--                                       The scraper decides it per row; the messenger will word the message by it.
--                                       Existing rows become 1 (they were all chapter links).
--   * site_health.fallback_runs         how many runs in a row a site's whole listing had to fall below its starting
--                                       link tier. It only counts runs that report the flag (see below).
--   * claim_due_notifications(int)      now also returns link_tier (the return type changed, so it is dropped and
--                                       recreated; the body is otherwise identical to 001).
--   * record_site_result(...)           gets a fourth parameter p_fallback boolean DEFAULT NULL and returns
--                                       o_fallback_runs as well:
--                                         true   one more run in a row that fell back
--                                         false  the streak is over, back to 0
--                                         NULL   leave the counter alone (fetch failed, or a site without link tiers)
--                                       When a run reports p_fallback = true and the streak reaches 3 (v_limit below,
--                                       the same N the code uses for failures), a status of 'ok' is stored as 'degraded'
--                                       with the text 'link fallback sustained' (appended when the status already was
--                                       'degraded'). 'failed' is never changed. The streak is counted inside the same
--                                       statement that stores it, so two overlapping runs cannot miscount.
--
-- ORDER: run 005 first, then this file, then grant_test.sql (an empty result means pass), then
--        006_site_expansion_tests.sql on a throwaway project.
--
-- DEPLOY ORDER: apply this migration BEFORE the code that sends p_fallback / link_tier. It is safe for the old code:
--   * old code calls record_site_result with three arguments: the new function accepts that (p_fallback defaults);
--   * old code inserts queue rows without link_tier: the column defaults to 1;
--   * old code reads claimed rows as dictionaries: the extra link_tier column is ignored.
--
-- ONE TRANSACTION: the claim function is dropped and recreated, so run the whole file at once (the SQL editor does)
-- and preferably between scraper runs (they start at minutes 5 and 35). Safe to run more than once.
-- =====================================================================================

BEGIN;

-- 1. columns -----------------------------------------------------------------------
ALTER TABLE public.pending_notifications ADD COLUMN IF NOT EXISTS link_tier smallint NOT NULL DEFAULT 1;
ALTER TABLE public.site_health           ADD COLUMN IF NOT EXISTS fallback_runs integer NOT NULL DEFAULT 0;

DO $$ BEGIN
    ALTER TABLE public.pending_notifications
        ADD CONSTRAINT pending_notifications_link_tier_ck CHECK (link_tier BETWEEN 1 AND 3);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    ALTER TABLE public.site_health
        ADD CONSTRAINT site_health_fallback_runs_ck CHECK (fallback_runs >= 0);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- 2. claim_due_notifications: the same as 001 plus link_tier -----------------------------
DROP FUNCTION IF EXISTS public.claim_due_notifications(int);

CREATE FUNCTION public.claim_due_notifications(batch_limit int DEFAULT 500)
RETURNS TABLE (
    notification_id uuid, user_id uuid, telegram_user_id bigint, novel_id uuid,
    novel_name text, web_domain_name text, chapter numeric(7,2), chapter_url text,
    link_tier smallint,
    display_title text, access_state public.access_state, unlock_at timestamptz,
    due_at timestamptz, attempts int
)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
#variable_conflict use_column
BEGIN
    RETURN QUERY
    WITH picked AS (
        SELECT p.id
          FROM public.pending_notifications p
          JOIN public.user_subscriptions s
            ON s.user_id = p.user_id AND s.novel_id = p.novel_id AND s.reading_status = 'reading'
          JOIN public.users u
            ON u.id = p.user_id AND u.status = 'active'
         WHERE p.status = 'pending' AND p.due_at <= now()
         ORDER BY p.due_at, p.id
         LIMIT batch_limit
         FOR UPDATE OF p SKIP LOCKED
    ), claimed AS (
        UPDATE public.pending_notifications AS p
           SET status = 'sending', last_attempt_at = now(), attempts = p.attempts + 1
          FROM picked
         WHERE p.id = picked.id
        RETURNING p.id AS pid, p.user_id AS puser, p.novel_id AS pnovel, p.chapter AS pchap,
                  p.chapter_url AS purl, p.link_tier AS ptier, p.access_state AS pstate, p.unlock_at AS punlock,
                  p.due_at AS pdue, p.attempts AS pattempts
    )
    SELECT c.pid, c.puser, u.telegram_user_id, c.pnovel, n.novel_name, w.web_domain_name,
           c.pchap, c.purl, c.ptier, n.display_title, c.pstate, c.punlock, c.pdue, c.pattempts
      FROM claimed c
      JOIN public.users    u ON u.id = c.puser
      JOIN public.novels   n ON n.id = c.pnovel
      JOIN public.websites w ON w.id = n.web_id
     ORDER BY c.pdue, c.pid;
END;
$$;

REVOKE ALL ON FUNCTION public.claim_due_notifications(int) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.claim_due_notifications(int) TO service_role;

-- 3. record_site_result: the same as 001 plus the fallback streak ----------------------
DROP FUNCTION IF EXISTS public.record_site_result(uuid, text, text);
DROP FUNCTION IF EXISTS public.record_site_result(uuid, text, text, boolean);

CREATE FUNCTION public.record_site_result(
    p_web_id uuid, p_status text, p_error text DEFAULT NULL, p_fallback boolean DEFAULT NULL)
RETURNS TABLE (o_consecutive_failures int, o_failure_alerted boolean, o_fallback_runs int)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    v_limit constant int := 3;      -- runs in a row that fell back before the site shows as degraded (as ALERT_FAILURE_THRESHOLD in code)
BEGIN
    IF p_status NOT IN ('ok','degraded','failed') THEN
        RAISE EXCEPTION 'invalid site status: %', p_status;
    END IF;

    INSERT INTO public.site_health AS h
           (web_id, last_status, consecutive_failures, failing_since, last_failed_at, last_ok_at, last_error,
            fallback_runs, updated_at)
    VALUES (p_web_id, p_status,
            CASE WHEN p_status = 'failed' THEN 1 ELSE 0 END,
            CASE WHEN p_status = 'failed' THEN now() END,
            CASE WHEN p_status = 'failed' THEN now() END,
            CASE WHEN p_status <> 'failed' THEN now() END,
            left(p_error, 500),
            CASE WHEN p_fallback IS TRUE THEN 1 ELSE 0 END,
            now())
    ON CONFLICT (web_id) DO UPDATE SET
        consecutive_failures = CASE WHEN p_status = 'failed' THEN h.consecutive_failures + 1 ELSE 0 END,
        failing_since        = CASE WHEN p_status = 'failed' THEN COALESCE(h.failing_since, now()) ELSE NULL END,
        last_failed_at       = CASE WHEN p_status = 'failed' THEN now() ELSE h.last_failed_at END,
        last_resolved_at     = CASE WHEN p_status <> 'failed' AND h.last_status = 'failed' THEN now() ELSE h.last_resolved_at END,
        last_ok_at           = CASE WHEN p_status <> 'failed' THEN now() ELSE h.last_ok_at END,
        failure_alerted      = CASE WHEN p_status = 'failed' THEN h.failure_alerted ELSE false END,
        last_error           = COALESCE(left(p_error, 500), h.last_error),
        last_status          = p_status,
        fallback_runs        = CASE WHEN p_fallback IS TRUE  THEN h.fallback_runs + 1
                                    WHEN p_fallback IS FALSE THEN 0
                                    ELSE h.fallback_runs END,
        updated_at           = now();

    -- The streak has just been stored (and the row is locked by this transaction), so it is read back here.
    -- Only a run that itself reported a fallback can trigger it, so a stale streak on a site that stopped using
    -- link tiers can never keep it degraded.
    UPDATE public.site_health AS h
       SET last_status = 'degraded',
           last_error  = CASE WHEN p_status = 'degraded' AND p_error IS NOT NULL
                              THEN left(p_error, 450) || '; link fallback sustained'
                              ELSE 'link fallback sustained' END
     WHERE h.web_id = p_web_id
       AND p_fallback IS TRUE AND p_status <> 'failed'
       AND h.fallback_runs >= v_limit;

    RETURN QUERY SELECT s.consecutive_failures, s.failure_alerted, s.fallback_runs
                   FROM public.site_health s WHERE s.web_id = p_web_id;
END;
$$;

REVOKE ALL ON FUNCTION public.record_site_result(uuid, text, text, boolean) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.record_site_result(uuid, text, text, boolean) TO service_role;

COMMIT;

NOTIFY pgrst, 'reload schema';
