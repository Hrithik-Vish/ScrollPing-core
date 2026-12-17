# feedback.py — /feedback and its own database

**Status:** built (Dec 2026): `src/feedback.py`, the `/feedback` handlers in [[bot]], the second Supabase project that holds the data (created by hand, see *The separate database*), and the feedback section of the daily admin digest ([[admin]], [[main]]). Covered by `tests/test_feedback.py`, `tests/test_admin_feedback.py` and the feedback cases in `tests/test_admin_step.py`.

## Purpose
Let people send a bug report, an idea, a website request or any other message, and keep it somewhere the owner can read it, without cluttering the main database and without keeping the sender's Telegram id.

## For the person using it
1. `/feedback` shows five buttons: **Bug**, **Idea**, **Request a website**, **Other**, **Cancel**. It also says the limit: **3 a day**, counted from **00:00 UTC** (the bot does not know anyone's country, so every time it quotes is UTC).
2. After a category the bot asks for the text and waits **10 minutes**. Text only, up to **1000 characters**. For a website request the message must contain the site's link, starting with `https://`.
3. The next message is stored and the bot says thank you. An empty or too long message (the bot says how long it was) or a website request without a usable link keeps the person waiting, and the 10 minutes start again.
4. `/cancel`, the Cancel button or **any other command** ends the wait. After 10 minutes the text is no longer taken as feedback.
5. At the cap, `/feedback` says so and shows no menu.

Only registered people can use it (like `/add`); a paused account may still send feedback.

## Order of checks when the text arrives
`feedback.process_submit` runs, cheapest first, and the first failing check answers:
1. empty, or longer than 1000 characters (no database call);
2. website request: the first `http(s)` link in the message, its domain normalized (lower case, no `www.`, no port), rejected when it is a bare IP address, `localhost` or has no real domain ending; a domain that is already one of the supported sites is answered with "already supported" and **nothing is stored** (the links are only read, never opened);
3. one database call, `submit_feedback`, which checks the cap again and stores everything in a single transaction.

The cap is also checked when `/feedback` is opened and again when a category button is tapped, so nobody types a long message only to hear they are at the limit. If the database call fails, the person stays in the waiting state and is asked to send the message again; a write is never retried automatically, so one message cannot be stored twice.

## The separate database
The feedback tables live in a **second Supabase project**, so a problem or a full table there cannot touch the scraper or the bot's main data, and `src/feedback.py` has its own lazily created client and never imports `database.py`. **The setup SQL is not in the repository.** The project was created by hand in the Supabase SQL editor and the script was not saved, so there is no `migrations/feedback/` folder. The live database is the source of truth: if the feedback project ever has to be rebuilt, generate the SQL from it first (for example with `supabase db dump`, or by copying the table, function, grant and policy definitions from the dashboard) and then save that script in the repository. The objects below are what such a script has to recreate, and `pg_cron` must be enabled in that project for the nightly job.

| Object | What it is |
|---|---|
| `feedback` | One row per message: `category` (`bug`, `request_website`, `idea`, `other`), `message` (checked to be 1 to 1000 characters), `status` (`open` / `closed`), `closed_at`, `website_domain`, `website_url`, and `telegram_id`, which is only there for the day's cap |
| `website_requests` | One row per requested site (normalized domain) with `request_count` |
| `website_request_users` | One row per (domain, hashed id): the counter goes up only for a person who has not requested that site before. Deleting a `website_requests` row removes its rows here too |
| `submit_feedback(...)` | The whole submission in one transaction, with a per-person lock so two quick messages cannot both pass the cap. Returns `saved` or `limit_reached` |
| `feedback_used_today(id)` | The count behind the cap, since 00:00 UTC |
| `anonymize_user_feedback(id)` | Called when someone deletes their account |
| `null_old_feedback_ids()` | The nightly job (`pg_cron`, 00:00 UTC): removes the id from every row older than today |
| `feedback_digest(since)` | Per category: open, closed and received since the given time; plus the three most requested websites. For the digest step |

Row Level Security is on for all three tables with no policies, nothing is granted to `anon` or `authenticated`, and the functions can be run only by the secret key (`service_role`).

## Privacy
- The real Telegram id is stored in `feedback` only until **00:00 UTC** after the day the message was sent; then the nightly job removes it. When someone deletes their account with `/stop`, the bot also asks the feedback database to remove the id from their rows straight away (best effort: if that call fails the nightly job still does it).
- The website-request guard never stores the id: it stores an **HMAC-SHA256** of the id under a secret salt (`FEEDBACK_HASH_SALT`, 16+ characters, kept in the bot's environment and never in a database). The same person always gives the same value, so "one person, one count per site" works, but the value cannot be turned back into an id without the salt. Never change the salt once people have requested sites: every stored value would stop matching.
- The text people send is stored as typed. The privacy note in `/start` and `/help` ([[privacy]]) says so.

## Environment variables
| Name | Needed by | What |
|---|---|---|
| `FEEDBACK_SUPABASE_URL` | bot and scraper (the daily digest) | the feedback project's URL |
| `FEEDBACK_SUPABASE_SECRET_KEY` | bot and scraper (the daily digest) | its secret key; server-side only |
| `FEEDBACK_HASH_SALT` | bot only | the salt |

Any of the three missing switches `/feedback` off: it answers "not available right now" and the rest of the bot is unaffected. A salt shorter than 16 characters counts as missing; the bot never hashes with an empty salt. The scraper reads only the first two, as GitHub secrets of the `production` environment (the salt is deliberately not one of them); without them the digest simply has no feedback section.

## In the daily digest
The scraper's digest ([[admin]]) ends with a feedback section, read from `feedback_digest(since)` where *since* is the time of the previous digest, so "received today" means since the last digest (about 24 hours). Per category (bugs, website requests, ideas, other, in that order): how many are open to review (bold when above zero), how many are closed and how many were received; then the three most requested websites, left out when none was requested. If nothing is open and nothing was received the whole section is one line, "nothing new, nothing open". If the feedback database cannot be read, the section says so in one line, naming the feedback Supabase project as the first place to look, and the rest of the digest is sent as usual. If the variables are not set the section is not shown at all. In the rare digest that would be too long for one Telegram message (ten sites failing at once) the section shrinks to one line with the totals.

This daily read is also what keeps a free Supabase project from pausing after a week without activity. If it does pause anyway, Supabase emails the owner and the digest shows the "unreachable" line; restart the project from the dashboard.

## Closing feedback and website requests (by hand, in the Supabase SQL editor)
```sql
update feedback set status = 'closed', closed_at = now() where id = '<uuid>';
update feedback set status = 'closed', closed_at = now() where category = 'bug' and status = 'open';
delete from website_requests where domain = 'example.com';   -- after the site is built; its guard rows go too
```
Closing feedback never lowers a website's request count. There is no automatic cleanup of closed rows.

## Decisions
- **Separate project, not extra tables.** Keeps the main database and its limits free of anything that is not about following novels.
- **Cap and counter inside one database function.** The Python stays thin and two quick messages cannot slip past the cap.
- **Count distinct people, not requests,** for website requests: three requests from one person are one vote.
- **A rejected message does not count toward the cap,** because it never reaches the database call.
- **Priority is not stored.** Categories are plain values; the owner reads the counts per category and decides the order himself.
- **No per-message notification to the owner.** Everything is stored; the daily digest carries the counts.
- **Analytics are deliberately left out** until there are real users to measure.

## Not built yet
- A `/admin` command to close feedback (done by SQL for now).
- Analytics (a daily snapshot, an event log): deliberately left for after the release.

## Known limitations
- The waiting state lives in the bot's memory: a redeploy or restart ends it, and the person simply starts again with `/feedback`.
- A free Supabase project pauses after a week without activity. The digest's daily read is meant to keep it awake; if it pauses anyway, `/feedback` answers "not available" until the project is restarted.
- Restoring a deleted account's feedback is not possible: the text stays, the link to the person does not.

## Related notes
[[bot]] · [[privacy]] · [[admin]] · [[main]] · [[deployment]] · [[pytest]]
