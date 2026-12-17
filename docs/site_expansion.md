# Site expansion (Dec 2026): four new sites, link tiers, and what is still to do

## Why
On Dec 10 2026 mgeko.cc went behind a Cloudflare check and the scraper lost it for about 38 hours (10:44 PM Dec 10 to 12:35 PM Dec 12, IST, from the scraper log). It came back, so it stays supported; four more sites were added anyway so that one site's outage costs less. The sites were probed from GitHub Actions runners first (the saved pages are the fixtures), then built in phases that each left the suite green. mgeko was not touched.

## The sites

| Site | Mode | Match key | Alert | Link | Worth knowing |
|---|---|---|---|---|---|
| manhuaplus.top | `html_li_block` | slug from the title link (as written, compared in lower case) | a higher chapter number than stored | the chapter anchor's own `href` (tier 1), title page as fallback | sub-chapters: text `541.1`, link `chapter-541-1`; one real slug has capitals |
| flamecomics.xyz | `json_in_html` | numeric series id | a higher chapter number than stored | `/series/<id>/<token of the highest chapter>` (tier 1), title page as fallback | the "Latest" block is found by its title, not its position |
| comix.li | `json_in_html` | `hid`, the short id | a higher chapter number than stored; a jump of more than 100 is held back | the title's own `url` (tier 2) | the first page covers only a few hours; the run log prints how many |
| tappytoon.com | `json_in_html`, three pages per run | slug | a comic the site shows as released (flag on **and** time not in the future) whose chapter count rose | the title page (tier 2) | notification only: no chapter number is shown; the stored number is a count |

Details of every rule key are in [[parsing]]; what the run does with several pages is in [[main]].

## How a link is chosen
Every notification carries one link and says which kind it is (`link_tier` on the queue row): 1 is a direct link to the chapter, 2 the title's page, 3 the site's home. A site names its starting tier; an item that cannot get that kind (no link, off-site, odd characters) gets the next one down, and the chapter number is never lost. If a site's **whole** listing falls below its starting tier for three runs in a row it shows as `degraded` with `link fallback sustained` (the streak lives in `site_health.fallback_runs`, migration 006). One odd item is normal; a whole listing without direct links means the markup changed.

## What makes a site `degraded` or `failed` now
| Status | Reason text | Meaning |
|---|---|---|
| `failed` | `page data not found (script, block or entries missing)` | a `json_in_html` site's script, JSON or named block is gone, or most entries are unusable |
| `failed` | `fetch failed` | nothing could be downloaded (for tappytoon: none of its pages) |
| `degraded` | `N of M pages could not be read` | tappytoon: some pages missing; only what was read is compared |
| `degraded` | `N chapter jump(s) held back` | the chapter-jump guard held a number more than `max_chapter_jump` above the stored one; nothing was stored or queued for it |
| `degraded` | `link fallback sustained` | see above |
| `degraded` | `no titles found`, `N chapter number(s) out of range` | as before |

Only three consecutive `failed` runs raise an admin alert; `degraded` shows in the daily digest.

## Adding another site of each kind
1. Save the real page (from a runner, not your own machine) as a trimmed fixture under `tests/fixtures/` and add `sites/<name>.json` (with `url` and `"parser": "<name>"`) and `src/parsers/<name>.py` (copy the file of a site of the same mode), and list the name in `sites/_order.json`. New sites go at the end: the order is the order shown to users.
2. Pick the mode: list blocks in the HTML (`html_li_block`), JSON in a script tag (`json_in_html`), plain chapter links (`html`).
3. Give `novel_link_patterns` that match the site's link shapes; `tests/test_parse_page.py` checks that the scraper and `/add` produce the same slug for every fixture item.
4. Decide the starting link tier and what each fallback tier is; decide whether a jump guard makes sense.
5. Copy the shape of `tests/test_manhuaplus.py` (li-block) or `tests/test_flamecomics.py` / `tests/test_comix.py` (JSON). The generic mode behaviour is already covered by `tests/test_json_in_html.py`.
6. Update the site-count test in `test_site_isolation.py` and the host list in `test_novel_links.py`.

## Deploy order
1. Rehearse migration 006 and its test script on a throwaway project, apply it to the real database **before** the code, then deploy the code. The steps and the rollback are in [[deployment]].
2. The first run after deploying fetches the four new sites; novels of those sites appear as users paste links.

## Messages: the wording pass
The site-expansion phases deliberately left the wording alone. The message pass (Dec 2026) does it in phases; the design was agreed before any code.

**Phase M1 (user-facing messages) is done:**

| # | Where | What changed |
|---|---|---|
| 1 | `telegramMessenger._format_line` | one line builder: `Title — Ch. N`, the lock badge, then a tag (`· title page`, `· site home`) only when the row's link is of a lower kind than the site's usual one; `new chapter` instead of the number when the rule says `show_chapter_number: false`; the header is `🔔 New chapters` |
| 2 | `telegramMessenger._plain_text` | built from the same pieces, so it cannot drift from the HTML line |
| 3 | `bot.chapter_label` / `bot.chapter_text` | site-aware: `tracking` / `Tracking new chapters` for tappytoon, the site's own unseen label for comix and tappytoon |
| 4 | `bot.site_view` (the `/list` page) | takes the rules: header note, labels and footer per site |
| 5 | `bot.novel_view` (a novel's page) | the same, plus `Alerts open: ...` from the site's usual link kind |
| 6 | `telegramMessenger._sort_key` | a site without numbers sorts on the title alone |
| 7 | `bot.process_add`, `bot.sites_text` | `/add` adds the site's note and what the alerts open; `/help` notes the two sites worded differently |

New rule key `message_profile` (`recent_list` for comix, `release_only` for tappytoon), validated by `parsing.validate_rules`; see [[parsing]] and [[bot]]. Tests: `tests/test_alert_wording.py`, `tests/test_site_wording.py`.

**Phase M2 (admin) is done:** the digest has a `Needs attention` block with the degraded reasons in plain words and the healthy sites only counted; an immediate alert when a site's link fallback reaches 3 runs; an immediate alert on the first run of held chapter jumps (not repeated while the episode lasts); and an all-clear (`✅ Comix is back`) after a reported failure ends. No database change: `main.run()` reads the health rows before recording the run. See [[admin]] and [[main]]. Tests: `tests/test_admin_events.py`.

**Phase M3 (user notice) is done:** a one-time notice to a site's followers when it has failed six runs in a row, and one when it works again (see [[outages]]); it needs migration 007 (`site_follower_chat_ids`), applied before the code. The docs and tests of each phase shipped with it, so the message pass is complete.

## Open decision: followed comics that are not released yet (tappytoon)
A tappytoon comic only gets a stored count when it is released. Until then a followed comic keeps `latest_chap = -1` and shows as "not seen on the site's updates yet", and **every such comic counts toward the limit of novels not yet seen (10 by default)**. A user following more than ten tappytoon comics that have not released since they were added is refused a new one. The wording is done (such a comic shows as "waiting for its next release"). Still open, to revisit when needed: leave it; or store the current count silently the first time a followed comic is seen not released (no alert, so the next release alerts normally) — a small change in the compile step and the queue builder. The count of a comic that is not released could in principle include a chapter that is not open yet, which is the reason it is not stored today; that has not been observed on the pages of today and the days before, which are the only ones fetched.

## Numbers
The suite went from 1,750 tests (before this work) to 2,285 (9 manual smoke tests skipped), to 2,384 with phase M1 of the message pass to 2,472 with phase M2 and to 2,531 with phase M3 (10 manual smoke tests skipped: the admin messages and the follower notices have one each), and it stands at 2,535 passed with the same 10 skipped. The SQL of migration 006 was run on a local PostgreSQL 16 against migration 001 on stub tables, including a hash check that the rollback restores the original functions exactly; it still needs one run on a throwaway Supabase project before production.
