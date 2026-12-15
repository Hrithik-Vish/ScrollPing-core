-- =====================================================================================
-- Rollback of 007. Drops site_follower_chat_ids. Nothing else changed.
--
-- Notes:
--   * Roll the code back first, or leave it: code that cannot call the function prints one line and sends no
--     outage notice; nothing else depends on it.
--   * app_state keeps its outage_notices row (harmless text; the next 007 run and the code simply read it again).
-- =====================================================================================

BEGIN;
DROP FUNCTION IF EXISTS public.site_follower_chat_ids(uuid);
COMMIT;

NOTIFY pgrst, 'reload schema';
