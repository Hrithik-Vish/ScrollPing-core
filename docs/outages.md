# outages.py

## Purpose
The one-time notice to a site's followers when the site has been unreachable for hours, and once more when it works again (message pass, phase M3). Without it a site that is down simply produces no alerts and no explanation; the admins already hear after three failed runs ([[admin]]), the followers now hear after six, once.

**Status:** Working: tested offline (`tests/test_outages.py`, 51 tests) and the SQL it depends on was run on a local PostgreSQL 16 (see below). Pure logic and wording only; [[main]]`.run_outage_notices` does the reading, sending and saving. Covered by [[pytest]].

## The rules (`plan(results, recorded, flags)`)
| Notice | When it is planned |
|---|---|
| `delayed` | this run failed, the database's count of failed runs in a row is at least **`OUTAGE_NOTICE_AT` (6)**, and the site is not in the saved state yet |
| `back` | the site is in the saved state and this run is not failed (`ok` or `degraded`: its data flows again) |

A skipped site is left alone. A site whose failure count could not be recorded is never announced (the count must be a real integer). Both notices are sent at most once per outage: the saved state is what makes that true.

## The state
One `app_state` row, key `outages.STATE_KEY` (`outage_notices`), holding a JSON object `{site id: when the delayed notice was sent}`. A site in it has had its delayed notice and is owed a back notice. It holds no user data. `parse_state` reads anything stored tolerantly (nothing, junk or a non-object is an empty state); `dump_state` writes it sorted and compact. One small read per run, no table change.

## The words
```
⚠️ Mgeko updates are delayed
I can't read Mgeko right now, so alerts for the novels you follow there may be late or missed until it works again. Other sites are not affected. You don't need to do anything.
```
```
✅ Mgeko is working again. Alerts for it are back to normal.
```
"Late or missed" is deliberate: the scraper compares only a site's latest listing, so a chapter that came and went off that listing during the outage never gets an alert. The site name is the rules' `display_name` (else the host) and is escaped.

## Sending (`main.run_outage_notices`, step 11b)
1. Nothing is sent while sending is paused (`/admin`), or when that flag cannot be read.
2. The saved state is read; if that fails, nothing is sent (one printed line).
3. For each planned notice, `database.site_follower_chat_ids(site id)` (migration 007: active users reading at least one novel of the site, one row per person) gives the recipients. `None` (could not be read, or 007 not applied) means skip and try again next run.
4. `telegramMessenger.send_text(ids, text)` sends it with the usual pacing and retries. If recipients exist and **nobody** was reached, nothing is saved and the next run tries again; one reached is enough. A site with no followers is marked as handled at once, so it is not looked up every hour.
5. The state is saved after each notice. If the save fails the notice may be sent once more next run; that is printed.
6. The step never raises into `run()`; it prints counts only (no ids, no site names) and only the exception type on a failure.

## The first run after deploying
A site that is **already** failing for six or more runs in a row when this code first runs is announced on that run, and its followers get the delayed notice then (this is what the notice is for, but expect it once if a site is down at deploy time). If you would rather not, mark that site's id in the `outage_notices` row by hand before deploying: `{"<site id>": "manual"}`.

## SQL
[[schema]]: `site_follower_chat_ids(p_web_id uuid)` returns `chat_id bigint`, `STABLE`, `SECURITY DEFINER`, executable only by `service_role`; migration `007_site_followers.sql`, rollback `007_site_followers_rollback.sql`, tests `007_site_followers_tests.sql`. The migration, its test blocks and its rollback were run on a local PostgreSQL 16 against stub tables (follower rules: active and reading only, one row per person, an unknown or NULL site gives no rows), including a wrong version of the function that the blocks catch. It still needs one run on a throwaway Supabase project before production.

## Related notes
[[admin]] · [[main]] · [[schema]] · [[site_expansion]]
