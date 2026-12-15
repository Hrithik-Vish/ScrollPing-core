-- =====================================================================================
-- 007: who follows a site (for the one-time "site is delayed" notice)
--
-- WHAT IT ADDS
--   * site_follower_chat_ids(p_web_id uuid)   the Telegram chat ids of every ACTIVE user who is 'reading' at least one
--                                             novel of that website, one row each (column chat_id). A paused user
--                                             (/stop, or a user who blocked the bot) and a novel marked completed, left
--                                             or on hiatus do not count: the same rule the alert recipients use.
--                                             Read-only. Used by the scraper to tell followers once that a site has been
--                                             unreachable for hours, and once more when it is back.
--
-- NO TABLE CHANGES. The notice's "already sent" flag lives in app_state (key outage_notices), which already exists.
--
-- ORDER: run 006 first, then this file, then grant_test.sql (an empty result means pass), then
--        007_site_followers_tests.sql on a throwaway project.
--
-- DEPLOY ORDER: apply this migration BEFORE the code that calls it. Old code never calls it, and new code that finds
-- the function missing prints one line, sends no notice and carries on (the scraper never fails because of it).
--
-- ONE TRANSACTION. Safe to run more than once.
-- =====================================================================================

BEGIN;

CREATE OR REPLACE FUNCTION public.site_follower_chat_ids(p_web_id uuid)
RETURNS TABLE (chat_id bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT DISTINCT u.telegram_user_id AS chat_id
      FROM public.novels n
      JOIN public.user_subscriptions s ON s.novel_id = n.id
      JOIN public.users u              ON u.id = s.user_id
     WHERE n.web_id = p_web_id
       AND s.reading_status = 'reading'
       AND u.status = 'active'
       AND u.telegram_user_id IS NOT NULL;
$$;

REVOKE ALL ON FUNCTION public.site_follower_chat_ids(uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.site_follower_chat_ids(uuid) TO service_role;

COMMIT;

NOTIFY pgrst, 'reload schema';
