-- =====================================================================================
-- ScrollPing 007 (site_follower_chat_ids) - SQL tests
--
-- !!! THROWAWAY SUPABASE PROJECT ONLY. NEVER RUN THIS ON PRODUCTION. !!!
-- It only reads (no table is changed), but it is written for a project that has some users, novels and follows.
--
-- HOW TO RUN: paste ONE block at a time into the Supabase SQL editor and press Run. Blocks are separated by lines of
-- "=====". Every row must say ok = true. An empty "per website" block means the project has no websites yet.
--
-- BEFORE BLOCK 1: apply migrations 001 to 007.
-- =====================================================================================


-- =====================================================================================
-- BLOCK 1 - STRUCTURE AND PERMISSIONS
-- =====================================================================================
select 'function exists' as step,
       to_regprocedure('public.site_follower_chat_ids(uuid)') is not null as ok
union all
select 'is SECURITY DEFINER with a fixed search_path',
       coalesce((select p.prosecdef and exists (select 1 from unnest(p.proconfig) c where c like 'search_path=%')
                   from pg_proc p where p.oid = to_regprocedure('public.site_follower_chat_ids(uuid)')), false)
union all
select 'is STABLE (read-only)',
       coalesce((select p.provolatile = 's' from pg_proc p where p.oid = to_regprocedure('public.site_follower_chat_ids(uuid)')), false)
union all
select 'anon cannot run it',          not has_function_privilege('anon', 'public.site_follower_chat_ids(uuid)', 'execute')
union all
select 'authenticated cannot run it', not has_function_privilege('authenticated', 'public.site_follower_chat_ids(uuid)', 'execute')
union all
select 'service_role may run it',     has_function_privilege('service_role', 'public.site_follower_chat_ids(uuid)', 'execute');


-- =====================================================================================
-- BLOCK 2 - THE ANSWER EQUALS AN INDEPENDENT QUERY, FOR EVERY WEBSITE
-- (reading + active + has a chat id; one row per person even if they follow several novels of the site)
-- =====================================================================================
select w.web_domain_name,
       (select count(*) from public.site_follower_chat_ids(w.id)) as followers,
       (select array_agg(f.chat_id order by f.chat_id) from public.site_follower_chat_ids(w.id) f)
         is not distinct from
       (select array_agg(t.chat order by t.chat)
          from (select distinct u.telegram_user_id as chat
                  from public.user_subscriptions s
                  join public.novels n on n.id = s.novel_id
                  join public.users  u on u.id = s.user_id
                 where n.web_id = w.id and s.reading_status = 'reading' and u.status = 'active') t) as ok
  from public.websites w
 order by w.web_domain_name;


-- =====================================================================================
-- BLOCK 3 - NOBODY WHO IS PAUSED, AND NO REPEATS, AND AN UNKNOWN WEBSITE HAS NO FOLLOWERS
-- =====================================================================================
select 'no paused user is returned' as step,
       not exists (select 1 from public.websites w
                     cross join lateral public.site_follower_chat_ids(w.id) f
                     join public.users u on u.telegram_user_id = f.chat_id
                    where u.status <> 'active') as ok
union all
select 'no chat id is returned twice for one website',
       not exists (select 1 from public.websites w
                     cross join lateral public.site_follower_chat_ids(w.id) f
                    group by w.id, f.chat_id having count(*) > 1)
union all
select 'an unknown website has no followers',
       (select count(*) from public.site_follower_chat_ids('00000000-0000-0000-0000-000000000000')) = 0
union all
select 'a NULL website has no followers',
       (select count(*) from public.site_follower_chat_ids(null)) = 0;
