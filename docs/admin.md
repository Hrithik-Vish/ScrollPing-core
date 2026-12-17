# admin.py

## Purpose
The pure helpers for the admin side of the scraper: who the admins are, when the daily digest is due, and the text of the alerts and the digest. No network, no database, no clock (`now` is passed in). [[main]]'s `run_admin_tasks` does the reading, sending and acknowledging; [[telegramMessenger]].`send_admin` does the sending.

All times shown to an admin are **Indian Standard Time** (UTC+05:30), written like `09:35 AM`, with the date added when it is not today (`10 Nov, 09:35 AM`). All text is Telegram HTML and every value that is not literal text is escaped.

## Admin ids
`get_admin_chat_ids(env=None)` reads `ADMIN_TELEGRAM_USER_IDS` (`123,456`). Anything that is not a whole number is ignored and duplicates are dropped; unset or empty gives `[]`, and then alerts and the digest are skipped with one printed line. A strict pattern is used because `"--5".lstrip("-").isdigit()` is true but `int("--5")` raises. Negative ids (group chats) are fine. `tests/conftest.py` forces the variable to empty during tests, so a real id in a developer's `.env` can never make a test send an admin message.

## Immediate alerts
A site that has failed **three or more runs in a row** and has not been reported yet triggers `build_alert`:
```
🚨 ScrollPing alert
Asura Scans has failed 4 runs in a row.
Since: 10 Nov, 07:35 PM IST
Error: fetch failed
```
(the error is in a monospaced box and cut to 300 characters). The alert goes to every admin; the site is marked reported only if **at least one admin received it**, so an undelivered alert is retried on the next run. When the site recovers, its counters reset and a later failure streak alerts again.

The one-time notice to the *followers* of a site that has been down for hours is a separate step, described in [[outages]].

## More immediate messages (message pass, phase M2)
Three more messages go to every admin, each **once and never retried** (the digest still shows the state). `site_events(results, recorded, previous, rules, known)` decides which of them a run produced; it is pure, and [[main]]`.send_site_events` sends them.

| Event | When it fires | Message |
|---|---|---|
| `fallback` | the site's link-fallback streak **reaches exactly 3** this run (the database counts; the streak keeps growing, so it fires once per episode) | `🟡 ScrollPing alert` / `Manhuaplus: no direct chapter links for 3 runs in a row.` / `Alerts now open the title page instead. The site's markup has probably changed.` (the home page for a site whose usual link is the title page) |
| `held` | this run held chapter jumps and the **previous** run did not (status `degraded` with `chapter jump(s) held back` in its text); an episode that goes on is not repeated every hour, and a run without held jumps ends it | `Comix: 2 chapter jumps held back (limit 100).`, up to three lines `• Lookism 631 → 1120`, `• and N more`, `Nothing was stored or sent for them.` |
| `recovered` | the previous row was `failed` **and already reported** (`failure_alerted`) and this run is not failed | `✅ Comix is back` / `Failed since 07:35 PM IST, working again from 11:35 PM IST.` |

- **History.** `main.run()` reads every site's health row **before** recording the run: a recovery wipes `failure_alerted`, so the fact that an alert was sent would otherwise be lost. This is one query per run and needs no database change. If that read fails (it returns `[]`), the `held` and `recovered` events are skipped for that run rather than guessed; the `fallback` event needs no history.
- **Failed alerts** (`build_alert`) are unchanged. A failure that recovers before the third run was never reported, so it gets no all-clear.
- Titles in a held alert reach Telegram only; the Actions log keeps its counts-only lines.

## The daily digest
- **When.** Once per day, after **23:35 IST**. `latest_digest_target(now)` is the most recent 23:35 IST that is not in the future; `digest_due(now, last_sent)` is true when nothing has been sent since that target. A run that starts late (after midnight) still sends that day's digest, a failed send leaves the marker alone so the next run retries, and an unreadable marker counts as "never sent". The marker is `app_state.last_digest_sent_at`, written only after at least one admin received the digest.
- **Content.** A header with the IST time. If every site is healthy, one line (`✅ All 9 sites healthy`). Otherwise a **needs attention** block, and the healthy sites are only counted:
  ```
  ⚠️ Needs attention (4)
  • Comix — ❌ Currently failing since 07:35 PM (5 runs) · fetch failed
  • Manhuaplus — 🟡 Links degraded · link fallback sustained
  • Tappytoon — 🟡 Pages partly unreadable · 1 of 3 pages could not be read
  • Asura Scans — ⚠️ Issue resolved · failed 08:35 AM, resolved 09:35 AM
  ✅ 2 other sites healthy
  ```
  Each site is classified by the first matching case: (1) currently failing, (2) failed within the last 24 hours and now ok or degraded (`Issue resolved`), (3) degraded, (4) healthy. The block lists failing sites first, then degraded, then resolved, each by name.
- **Degraded reasons in plain words.** `friendly_reason(error)` turns the stored text into a short label, keeping the stored text after it when that adds something: `link fallback sustained` → `Links degraded · link fallback sustained`; `N chapter jump(s) held back` → `N chapter jumps held`; `N of M pages could not be read` → `Pages partly unreadable · …`; `no titles found`, `lock detection missing`, `N chapter number(s) out of range` (`Odd chapter numbers`), `N chapter link(s) pointing off-site` (`Off-site links`) and `could not read the tracked novels`. A text of several reasons (`a; b`, split outside parentheses) is mapped part by part; a reason it does not know is shown as stored, and a text with no known reason at all reads `Degraded · <text>`, as before.
  Then the queue numbers: delivered, retried, dead and cancelled in the last 24 hours, and how many are waiting or in flight. If the numbers cannot be read, a line says so.
- **Left out on purpose:** an outage *duration*. After a recovery the database keeps only the last failure time and the resolve time, so a figure would understate long outages; the two timestamps are shown instead. Keeping the outage start until recovery is a small SQL change, listed on the roadmap.

**Order of the digest.** The header with the IST time; the `Sending is PAUSED` line when sending is paused; the site block (all healthy, or *needs attention*); the queue numbers; the users line; the novel ceiling warnings; the feedback section last.

### Users line and the pause banner
`build_digest` takes an optional `user_counts` (from [[database]].`get_user_counts`). When given, the digest ends with one line: total users (active and paused), the user limit, the registration mode and the number of banned ids. If sending is paused, a `Sending is PAUSED` line is the first thing under the title. Without `user_counts` the digest is exactly as before. Counts only, nothing about individual users.

### Novel ceiling warning
`build_digest` also takes an optional `novel_counts` (from [[database]].`novel_counts_by_site`: one light count per site, once a day). A site at or above 80% of `NOVEL_CEILING_PER_SITE` (5,000 novel rows) gets one warning line with the numbers (`... tracks 4,300 of 5,000 novels (86%), close to the limit`; `over the limit` from 100%). Nothing is printed when every site is comfortably below, and the digest is unchanged without the argument. This is a tripwire: the never-seen follows are already bounded by the user limit times the per-user never-seen limit, and every read of the novel table is paged, so growth cannot hide real novels.

### Feedback section
`build_digest` takes an optional `feedback` (from [[feedback]].`fetch_digest`) and renders the feedback section **last**: a bold category name with three bullet lines each (open to review, closed, received today; the open count is bold when above zero), the categories in the owner's reading order (bugs, website requests, ideas, other), then up to three requested websites. `None` (feedback not configured) adds nothing and leaves the digest exactly as before; `{"unreachable": True}` adds one warning line; nothing open and nothing received collapses to one line. Missing or malformed numbers count as 0, domains are escaped and cut to 60 characters, and if the whole digest would pass 4000 characters (Telegram's limit is 4096 and `send_admin` sends one message) the section shrinks to a one-line total. See [[feedback]].

## Testing
`tests/test_admin_events.py` covers the plain-words reasons, the attention block, every alert text, which events a run produces (every case of the three events) and sending them. `tests/test_admin_feedback.py` covers the feedback section (layout, bold rule, collapse, unreachable, malformed data, escaping, the length fallback). `tests/test_admin.py` (pure): id parsing cases, the schedule including a **simulated week** with cron runs at :05 and :35 of every hour (exactly one digest per day, at the first run after 23:35 IST), IST formatting edge cases (12 AM, 12 PM), every digest case and precedence, escaping, and length limits. `tests/test_admin_step.py` covers `run_admin_tasks` with the database and Telegram faked: alerts are acknowledged only when delivered, the digest marker is written only when delivered, an unreadable marker skips the digest, and alerts still go out first. `tests/test_run.py` checks step 11's position and that a problem in it never fails a run.

## Related notes
[[main]] · [[telegramMessenger]] · [[database]] · [[schema]] · [[scheduling]] · [[deployment]]
