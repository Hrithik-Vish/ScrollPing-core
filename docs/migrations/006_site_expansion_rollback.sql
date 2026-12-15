-- =====================================================================================
-- Rollback of 006. Restores claim_due_notifications and record_site_result exactly as 001 defined them, then
-- drops the two columns and their check constraints.
--
-- Notes:
--   * ROLL THE CODE BACK FIRST. Code that sends p_fallback to record_site_result, or reads link_tier from claimed
--     rows, fails against the 001 functions (the scraper treats a failed health call as "not recorded" and carries
--     on, but the link tier is lost). The code from before site expansion needs none of 006.
--   * Dropping the columns loses every stored link_tier and every fallback streak. Queue rows keep their chapter
--     link and send as before; sites simply start counting from zero if 006 is applied again.
--   * One transaction, like 006: run it between scraper runs.
-- =====================================================================================

BEGIN;

-- 1. claim_due_notifications as in 001 (no link_tier)
DROP FUNCTION IF EXISTS public.claim_due_notifications(int);

CREATE FUNCTION public.claim_due_notifications(batch_limit int DEFAULT 500)
RETURNS TABLE (
    notification_id uuid, user_id uuid, telegram_user_id bigint, novel_id uuid,
    novel_name text, web_domain_name text, chapter numeric(7,2), chapter_url text,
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
                  p.chapter_url AS purl, p.access_state AS pstate, p.unlock_at AS punlock,
                  p.due_at AS pdue, p.attempts AS pattempts
    )
    SELECT c.pid, c.puser, u.telegram_user_id, c.pnovel, n.novel_name, w.web_domain_name,
           c.pchap, c.purl, n.display_title, c.pstate, c.punlock, c.pdue, c.pattempts
      FROM claimed c
      JOIN public.users    u ON u.id = c.puser
      JOIN public.novels   n ON n.id = c.pnovel
      JOIN public.websites w ON w.id = n.web_id
     ORDER BY c.pdue, c.pid;
END;
$$;

REVOKE ALL ON FUNCTION public.claim_due_notifications(int) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.claim_due_notifications(int) TO service_role;

-- 2. record_site_result as in 001 (three parameters, no streak)
DROP FUNCTION IF EXISTS public.record_site_result(uuid, text, text, boolean);
DROP FUNCTION IF EXISTS public.record_site_result(uuid, text, text);

CREATE FUNCTION public.record_site_result(p_web_id uuid, p_status text, p_error text DEFAULT NULL)
RETURNS TABLE (o_consecutive_failures int, o_failure_alerted boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
#variable_conflict use_column
BEGIN
    IF p_status NOT IN ('ok','degraded','failed') THEN
        RAISE EXCEPTION 'invalid site status: %', p_status;
    END IF;

    INSERT INTO public.site_health AS h
           (web_id, last_status, consecutive_failures, failing_since, last_failed_at, last_ok_at, last_error, updated_at)
    VALUES (p_web_id, p_status,
            CASE WHEN p_status = 'failed' THEN 1 ELSE 0 END,
            CASE WHEN p_status = 'failed' THEN now() END,
            CASE WHEN p_status = 'failed' THEN now() END,
            CASE WHEN p_status <> 'failed' THEN now() END,
            left(p_error, 500), now())
    ON CONFLICT (web_id) DO UPDATE SET
        consecutive_failures = CASE WHEN p_status = 'failed' THEN h.consecutive_failures + 1 ELSE 0 END,
        failing_since        = CASE WHEN p_status = 'failed' THEN COALESCE(h.failing_since, now()) ELSE NULL END,
        last_failed_at       = CASE WHEN p_status = 'failed' THEN now() ELSE h.last_failed_at END,
        last_resolved_at     = CASE WHEN p_status <> 'failed' AND h.last_status = 'failed' THEN now() ELSE h.last_resolved_at END,
        last_ok_at           = CASE WHEN p_status <> 'failed' THEN now() ELSE h.last_ok_at END,
        failure_alerted      = CASE WHEN p_status = 'failed' THEN h.failure_alerted ELSE false END,
        last_error           = COALESCE(left(p_error, 500), h.last_error),
        last_status          = p_status,
        updated_at           = now();

    RETURN QUERY SELECT s.consecutive_failures, s.failure_alerted
                   FROM public.site_health s WHERE s.web_id = p_web_id;
END;
$$;

REVOKE ALL ON FUNCTION public.record_site_result(uuid, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.record_site_result(uuid, text, text) TO service_role;

-- 3. constraints and columns
ALTER TABLE public.pending_notifications DROP CONSTRAINT IF EXISTS pending_notifications_link_tier_ck;
ALTER TABLE public.site_health           DROP CONSTRAINT IF EXISTS site_health_fallback_runs_ck;
ALTER TABLE public.pending_notifications DROP COLUMN IF EXISTS link_tier;
ALTER TABLE public.site_health           DROP COLUMN IF EXISTS fallback_runs;

COMMIT;

NOTIFY pgrst, 'reload schema';
