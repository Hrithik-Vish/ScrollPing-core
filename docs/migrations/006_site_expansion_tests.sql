-- =====================================================================================
-- ScrollPing 006 (link tiers, sustained-fallback health rule) - SQL tests
--
-- !!! THROWAWAY SUPABASE PROJECT ONLY. NEVER RUN THIS ON PRODUCTION. !!!
-- Block 4 claims every notification that is due in the queue, not only its own test rows.
-- It uses one website, one active user and one novel that the user is 'reading' (block 1 finds candidates).
-- Every row it creates is put back or deleted by the blocks themselves: the queue rows it inserts use chapter
-- numbers >= 90000, and the website's site_health row is saved first and restored at the end of block 3.
--
-- HOW TO RUN: paste ONE block at a time into the Supabase SQL editor and press Run. Blocks are separated by
-- lines of "=====". The editor shows only the result of the LAST statement, so every block ends with a SELECT
-- you can read. Every row must say ok = true before you move on.
--
-- BEFORE BLOCK 1: apply migrations 001 to 006.
-- =====================================================================================


-- =====================================================================================
-- BLOCK 1 - FIND IDS. Run it, pick ONE row, copy its three ids into block 2.
-- (needs an ACTIVE user who is 'reading' that novel; the user can be your own test account)
-- =====================================================================================
select s.user_id, s.novel_id, n.web_id, n.novel_name, w.web_domain_name
  from public.user_subscriptions s
  join public.users    u on u.id = s.user_id
  join public.novels   n on n.id = s.novel_id
  join public.websites w on w.id = n.web_id
 where s.reading_status = 'reading' and u.status = 'active'
 order by n.updated_at desc
 limit 10;


-- =====================================================================================
-- BLOCK 2 - SETUP AND STRUCTURE. Replace the three <...> values (keep the quotes), then Run.
-- Every row must say ok = true.
-- =====================================================================================
create table if not exists public._t006_results (n bigserial primary key, step text, ok boolean, detail text);
create table if not exists public._t006_params  (k text primary key, v text);
alter table public._t006_results enable row level security;
alter table public._t006_params  enable row level security;
revoke all on public._t006_results, public._t006_params from anon, authenticated;
truncate public._t006_results, public._t006_params;

insert into public._t006_params(k, v) values
  ('novel_id', '<NOVEL_ID>'),
  ('user_id',  '<USER_ID>'),
  ('web_id',   '<WEB_ID>');

create or replace function public._t006_p(p_key text) returns uuid
language sql stable as $$ select v::uuid from public._t006_params where k = p_key $$;

create or replace function public._t006_rec(p_step text, p_ok boolean, p_detail text default null) returns void
language sql as $$ insert into public._t006_results(step, ok, detail) values (p_step, coalesce(p_ok, false), p_detail) $$;

select 'novel exists and belongs to that website' as step,
       exists (select 1 from public.novels where id = public._t006_p('novel_id') and web_id = public._t006_p('web_id')) as ok
union all
select 'user is active and reading that novel',
       exists (select 1 from public.users u join public.user_subscriptions s on s.user_id = u.id
                where u.id = public._t006_p('user_id') and u.status = 'active'
                  and s.novel_id = public._t006_p('novel_id') and s.reading_status = 'reading')
union all
select 'pending_notifications.link_tier: smallint, not null, default 1',
       exists (select 1 from information_schema.columns
                where table_schema = 'public' and table_name = 'pending_notifications' and column_name = 'link_tier'
                  and data_type = 'smallint' and is_nullable = 'NO' and column_default = '1')
union all
select 'site_health.fallback_runs: integer, not null, default 0',
       exists (select 1 from information_schema.columns
                where table_schema = 'public' and table_name = 'site_health' and column_name = 'fallback_runs'
                  and data_type = 'integer' and is_nullable = 'NO' and column_default = '0')
union all
select 'both check constraints exist',
       (select count(*) from pg_constraint where conname in ('pending_notifications_link_tier_ck', 'site_health_fallback_runs_ck')) = 2
union all
select 'record_site_result has exactly one version, with four parameters',
       (select count(*) from pg_proc where proname = 'record_site_result' and pronamespace = 'public'::regnamespace) = 1
       and to_regprocedure('public.record_site_result(uuid, text, text, boolean)') is not null
union all
select 'claim_due_notifications returns link_tier',
       exists (select 1 from pg_proc p where p.proname = 'claim_due_notifications' and pronamespace = 'public'::regnamespace
                  and pg_get_function_result(p.oid) like '%link_tier smallint%');


-- =====================================================================================
-- BLOCK 3 - THE FALLBACK STREAK (record_site_result). Saves the website's site_health row first and puts it back.
-- =====================================================================================
truncate public._t006_results;

do $$
declare
  v_web uuid := public._t006_p('web_id');
  v_saved public.site_health%rowtype;
  v_had boolean;
  r record;
  v_err text;
begin
  select * into v_saved from public.site_health where web_id = v_web;
  v_had := found;
  delete from public.site_health where web_id = v_web;

  -- a new row: true counts 1
  select * into r from public.record_site_result(v_web, 'ok', null, true);
  perform public._t006_rec('first true: streak 1, status ok', r.o_fallback_runs = 1
          and (select last_status from public.site_health where web_id = v_web) = 'ok', r.o_fallback_runs::text);
  select * into r from public.record_site_result(v_web, 'ok', null, true);
  perform public._t006_rec('second true: streak 2, still ok', r.o_fallback_runs = 2
          and (select last_status from public.site_health where web_id = v_web) = 'ok', r.o_fallback_runs::text);

  -- the third true in a row turns ok into degraded, with the text
  select * into r from public.record_site_result(v_web, 'ok', null, true);
  perform public._t006_rec('third true: streak 3, stored as degraded', r.o_fallback_runs = 3
          and (select last_status from public.site_health where web_id = v_web) = 'degraded'
          and (select last_error from public.site_health where web_id = v_web) = 'link fallback sustained', r.o_fallback_runs::text);
  perform public._t006_rec('degraded still counts as a working run (last_ok_at set, no failure streak)',
          (select last_ok_at is not null and consecutive_failures = 0 from public.site_health where web_id = v_web), null);
  select * into r from public.record_site_result(v_web, 'ok', null, true);
  perform public._t006_rec('fourth true: still degraded', r.o_fallback_runs = 4
          and (select last_status from public.site_health where web_id = v_web) = 'degraded', r.o_fallback_runs::text);

  -- NULL leaves the counter alone and cannot degrade (a fetch failure or a site without tiers)
  select * into r from public.record_site_result(v_web, 'ok', null, null);
  perform public._t006_rec('null: streak untouched (4) and status ok', r.o_fallback_runs = 4
          and (select last_status from public.site_health where web_id = v_web) = 'ok', r.o_fallback_runs::text);
  select * into r from public.record_site_result(v_web, 'failed', 'boom', null);
  perform public._t006_rec('failed with null: streak untouched, failure counted', r.o_fallback_runs = 4 and r.o_consecutive_failures = 1, r.o_fallback_runs::text);

  -- false ends the streak
  select * into r from public.record_site_result(v_web, 'ok', null, false);
  perform public._t006_rec('false: streak back to 0', r.o_fallback_runs = 0
          and (select last_status from public.site_health where web_id = v_web) = 'ok', r.o_fallback_runs::text);

  -- failed is never rewritten, even with a long streak
  perform public.record_site_result(v_web, 'ok', null, true);
  perform public.record_site_result(v_web, 'ok', null, true);
  perform public.record_site_result(v_web, 'ok', null, true);
  select * into r from public.record_site_result(v_web, 'failed', 'timeout', true);
  perform public._t006_rec('failed + true at streak >= 3 stays failed', r.o_consecutive_failures = 1
          and (select last_status from public.site_health where web_id = v_web) = 'failed'
          and (select last_error from public.site_health where web_id = v_web) = 'timeout', r.o_fallback_runs::text);

  -- an existing degraded reason gets the text appended
  select * into r from public.record_site_result(v_web, 'degraded', '1 chapter jump(s) held back', true);
  perform public._t006_rec('degraded + sustained: text appended',
          (select last_status from public.site_health where web_id = v_web) = 'degraded'
          and (select last_error from public.site_health where web_id = v_web) = '1 chapter jump(s) held back; link fallback sustained', null);

  -- the old three-argument call still works and does not touch the streak
  select * into r from public.record_site_result(v_web, 'ok', 'old style call');
  perform public._t006_rec('three-argument call works, streak untouched, status ok',
          r.o_fallback_runs = (select fallback_runs from public.site_health where web_id = v_web)
          and (select last_status from public.site_health where web_id = v_web) = 'ok', r.o_fallback_runs::text);

  -- a streak left over on a site that no longer reports the flag cannot keep it degraded
  select * into r from public.record_site_result(v_web, 'ok', null, null);
  perform public._t006_rec('null with a stored streak >= 3 stays ok',
          (select last_status from public.site_health where web_id = v_web) = 'ok', null);

  -- an unknown status is still refused
  begin
    perform public.record_site_result(v_web, 'bogus', null, true);
    perform public._t006_rec('unknown status refused', false, 'no error raised');
  exception when others then
    get stacked diagnostics v_err = message_text;
    perform public._t006_rec('unknown status refused', v_err like 'invalid site status%', v_err);
  end;

  -- put the row back
  delete from public.site_health where web_id = v_web;
  if v_had then
    insert into public.site_health select (v_saved).*;
  end if;
  perform public._t006_rec('site_health row restored', (select count(*) from public.site_health where web_id = v_web) = (case when v_had then 1 else 0 end), null);
end $$;

select step, ok, detail from public._t006_results order by n;


-- =====================================================================================
-- BLOCK 4 - THE QUEUE COLUMN AND THE CLAIM FUNCTION. Test rows use chapters >= 90000 and are deleted at the end.
-- =====================================================================================
truncate public._t006_results;

do $$
declare
  v_user uuid := public._t006_p('user_id');
  v_novel uuid := public._t006_p('novel_id');
  r record;
  v_n int;
  v_tier2 smallint;
  v_tier1 smallint;
begin
  delete from public.pending_notifications where novel_id = v_novel and user_id = v_user and chapter >= 90000;

  insert into public.pending_notifications (user_id, novel_id, chapter, chapter_url, link_tier, due_at)
       values (v_user, v_novel, 90001, 'https://t006.invalid/tier2', 2, now() - interval '1 minute');
  insert into public.pending_notifications (user_id, novel_id, chapter, chapter_url, due_at)
       values (v_user, v_novel, 90002, 'https://t006.invalid/default', now() - interval '1 minute');
  perform public._t006_rec('a row inserted without link_tier gets 1',
          (select link_tier from public.pending_notifications where user_id = v_user and novel_id = v_novel and chapter = 90002) = 1, null);

  begin
    insert into public.pending_notifications (user_id, novel_id, chapter, chapter_url, link_tier)
         values (v_user, v_novel, 90003, 'https://t006.invalid/bad', 4);
    perform public._t006_rec('link_tier 4 refused', false, 'no error raised');
  exception when check_violation then
    perform public._t006_rec('link_tier 4 refused', true, null);
  end;

  with c as (select * from public.claim_due_notifications(1000))
  select count(*) filter (where c.novel_id = v_novel and c.user_id = v_user and c.chapter in (90001, 90002)),
         max(c.link_tier) filter (where c.novel_id = v_novel and c.user_id = v_user and c.chapter = 90001),
         max(c.link_tier) filter (where c.novel_id = v_novel and c.user_id = v_user and c.chapter = 90002)
    into v_n, v_tier2, v_tier1
    from c;
  perform public._t006_rec('claim returned both test rows', v_n = 2, v_n::text);
  perform public._t006_rec('claim returned link_tier per row (2 and the default 1)', v_tier2 = 2 and v_tier1 = 1,
          coalesce(v_tier2::text, 'null') || ' / ' || coalesce(v_tier1::text, 'null'));

  delete from public.pending_notifications where novel_id = v_novel and user_id = v_user and chapter >= 90000;
  perform public._t006_rec('test queue rows deleted', not exists
          (select 1 from public.pending_notifications where novel_id = v_novel and user_id = v_user and chapter >= 90000), null);
end $$;

select step, ok, detail from public._t006_results order by n;


-- =====================================================================================
-- BLOCK 5 - GRANTS. Then run grant_test.sql too (an empty result means pass).
-- =====================================================================================
truncate public._t006_results;
select public._t006_rec('record_site_result: service_role may run it',
       has_function_privilege('service_role', 'public.record_site_result(uuid, text, text, boolean)', 'execute'), null);
select public._t006_rec('record_site_result: anon and authenticated may not',
       not has_function_privilege('anon', 'public.record_site_result(uuid, text, text, boolean)', 'execute')
       and not has_function_privilege('authenticated', 'public.record_site_result(uuid, text, text, boolean)', 'execute'), null);
select public._t006_rec('claim_due_notifications: service_role may run it',
       has_function_privilege('service_role', 'public.claim_due_notifications(int)', 'execute'), null);
select public._t006_rec('claim_due_notifications: anon and authenticated may not',
       not has_function_privilege('anon', 'public.claim_due_notifications(int)', 'execute')
       and not has_function_privilege('authenticated', 'public.claim_due_notifications(int)', 'execute'), null);
select public._t006_rec('claim_due_notifications: PUBLIC may not',
       not has_function_privilege('public', 'public.claim_due_notifications(int)', 'execute'), null);

select step, ok, detail from public._t006_results order by n;


-- =====================================================================================
-- BLOCK 6 - CLEAN UP the scratch tables and helpers.
-- =====================================================================================
drop function if exists public._t006_p(text);
drop function if exists public._t006_rec(text, boolean, text);
drop table if exists public._t006_results;
drop table if exists public._t006_params;
select 'cleaned up' as step, true as ok;
