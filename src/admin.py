"""Pure helpers for the admin side of the scraper (spec section 12): who the admins are, when the
daily digest is due, and the text of the alerts and the digest.

Nothing here touches the network, the database or the clock: `now` is always passed in, and main.py
(the impure shell) does the reading, sending and acknowledging.

All times shown to the admin are Indian Standard Time (IST, UTC+05:30), formatted like "09:35 AM".
All text is Telegram HTML; every value that is not literal text is escaped.
"""

import html
import os
import re
from datetime import timedelta, timezone

from src.novel_links import normalize_host
from src.scheduling import parse_utc

IST = timezone(timedelta(hours=5, minutes=30))

DIGEST_HOUR = 23
DIGEST_MINUTE = 35
DIGEST_STATE_KEY = "last_digest_sent_at"
RECENT_ISSUE_WINDOW = timedelta(hours=24)
MAX_ERROR_SHOWN = 300           # characters of an error text shown to the admin
FALLBACK_ALERT_AT = 3           # runs in a row below the site's usual link kind before the admin is told (the same N as
                                # v_limit in migration 006; the database counts, this only recognises the moment)
MAX_HELD_SHOWN = 3              # held chapter jumps listed in the alert (the rest are only counted)
MAX_TITLE_SHOWN = 60
HELD_MARK = "chapter jump(s) held back"     # what a held jump writes into the site's health text (see main.process_website)

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def esc(value):
    return html.escape(str(value), quote=False)


# ---------------------------------------------------------------- who the admins are

def get_admin_chat_ids(env=None):
    """Telegram ids from ADMIN_TELEGRAM_USER_IDS ("123, 456"). Anything that is not a whole number is
    ignored; duplicates are dropped. An unset or empty variable gives [] (alerts and digest are skipped)."""
    environment = os.environ if env is None else env
    raw = environment.get("ADMIN_TELEGRAM_USER_IDS", "") or ""
    # A strict pattern: "--5" would pass a lstrip("-").isdigit() check and then crash int().
    ids = [int(t) for t in (p.strip() for p in raw.split(",")) if re.fullmatch(r"-?[0-9]+", t)]
    return list(dict.fromkeys(ids))


# ---------------------------------------------------------------- the digest schedule

def latest_digest_target(now_utc):
    """The most recent 23:35 IST that is not in the future: the moment today's digest is due.
    Always the latest one, so a run that starts late (after midnight) still sends yesterday's."""
    now_ist = parse_utc(now_utc).astimezone(IST)
    target = now_ist.replace(hour=DIGEST_HOUR, minute=DIGEST_MINUTE, second=0, microsecond=0)
    return target if now_ist >= target else target - timedelta(days=1)


def digest_due(now_utc, last_sent_iso):
    """True when no digest has been sent since the latest 23:35 IST. A missing or unreadable marker
    counts as never sent (the next successful send overwrites it)."""
    last_sent = parse_utc(last_sent_iso)
    if last_sent is None:
        return True
    return last_sent.astimezone(IST) < latest_digest_target(now_utc)


# ---------------------------------------------------------------- formatting

def format_ist(value, now=None):
    """'09:35 AM' for today (in IST) and '10 Nov, 09:35 AM' for any other day. '?' if unreadable."""
    moment = parse_utc(value)
    if moment is None:
        return "?"
    moment = moment.astimezone(IST)
    clock = f"{moment.hour % 12 or 12:02d}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"
    if now is not None and moment.date() == parse_utc(now).astimezone(IST).date():
        return clock
    return f"{moment.day} {MONTHS[moment.month - 1]}, {clock}"


def site_label(domain, rules):
    name = ((rules or {}).get(domain) or {}).get("display_name")
    if name and str(name).strip():
        return str(name).strip()
    return normalize_host(domain.split("//")[-1].split("/")[0]) if domain else "Unknown site"


def short_error(text):
    text = " ".join(str(text or "").split())
    return (text[: MAX_ERROR_SHOWN - 1] + "\u2026") if len(text) > MAX_ERROR_SHOWN else (text or "unknown")


# ---------------------------------------------------------------- the immediate alert (12.2)

def build_alert(site, rules=None):
    """The message for a site that has failed three or more runs in a row.
    site: a fetch_site_alerts() row (web_domain_name, consecutive_failures, failing_since, last_error)."""
    name = site_label(site.get("web_domain_name"), rules)
    since = f"{format_ist(site['failing_since'])} IST" if site.get("failing_since") else "unknown"
    return (
        "\U0001F6A8 <b>ScrollPing alert</b>\n"
        f"<b>{esc(name)}</b> has failed {esc(site.get('consecutive_failures'))} runs in a row.\n"
        f"Since: {esc(since)}\n"
        f"Error: <code>{esc(short_error(site.get('last_error')))}</code>"
    )


# ---------------------------------------------------------------- degraded reasons in plain words

def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


# (pattern of one stored reason, its short label, whether the stored text still follows the label)
_REASONS = (
    (re.compile(r"^link fallback sustained$"), lambda m: "Links degraded", True),
    (re.compile(r"^(\d+) chapter jump\(s\) held back$"), lambda m: _plural(int(m.group(1)), "chapter jump") + " held", False),
    (re.compile(r"^\d+ of \d+ pages could not be read$"), lambda m: "Pages partly unreadable", True),
    (re.compile(r"^no titles found$"), lambda m: "No titles found", False),
    (re.compile(r"^lock detection missing$"), lambda m: "Lock detection missing", False),
    (re.compile(r"^\d+ chapter number\(s\) out of range$"), lambda m: "Odd chapter numbers", True),
    (re.compile(r"^\d+ chapter link\(s\) pointing off-site$"), lambda m: "Off-site links", True),
    (re.compile(r"^could not read the tracked novels$"), lambda m: "Tracked novels unreadable", False),
)


def _split_reasons(text):
    """The reasons of one health text ('a; b'), split on '; ' but never inside parentheses."""
    parts, depth, current = [], 0, ""
    chunks = text.split("; ")
    for chunk in chunks:
        current = f"{current}; {chunk}" if current else chunk
        depth += chunk.count("(") - chunk.count(")")
        if depth <= 0:
            parts.append(current)
            current, depth = "", 0
    if current:
        parts.append(current)
    return parts


def friendly_reason(error):
    """A degraded site's stored reason in plain words: 'Links degraded \u00B7 link fallback sustained'. A reason it does not
    know is shown as stored; a text with no known reason at all reads 'Degraded \u00B7 <text>'."""
    text = " ".join(str(error or "").split())
    if not text:
        return "Degraded \u00B7 unknown"
    shown, known = [], False
    for part in _split_reasons(text):
        for pattern, label, show_stored in _REASONS:
            match = pattern.match(part)
            if match:
                shown.append(label(match) + (f" \u00B7 {part}" if show_stored else ""))
                known = True
                break
        else:
            shown.append(part)
    return short_error("; ".join(shown)) if known else f"Degraded \u00B7 {short_error(text)}"


# ---------------------------------------------------------------- immediate alerts for a sustained fallback, a held jump
# and the all-clear after a failure alert

_FALLBACK_TARGET = {1: "the title page", 2: "the site's home page"}      # where alerts go once the usual kind is lost


def _usual_tier(rules, domain):
    tier = ((rules or {}).get(domain) or {}).get("link_tier")
    return tier if type(tier) is int and tier in (1, 2, 3) else 1


def build_fallback_alert(event, rules=None):
    """A site whose links have been below its usual kind for FALLBACK_ALERT_AT runs in a row (sent once, at that run)."""
    domain = event.get("web_domain_name")
    name = site_label(domain, rules)
    target = _FALLBACK_TARGET.get(_usual_tier(rules, domain), "a simpler link")
    return (
        "\U0001F7E1 <b>ScrollPing alert</b>\n"
        f"<b>{esc(name)}</b>: no direct chapter links for {esc(event.get('runs', FALLBACK_ALERT_AT))} runs in a row.\n"
        f"Alerts now open {target} instead. The site's markup has probably changed."
    )


def _chapter(value):
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return "?"


def build_held_alert(event, rules=None):
    """The first run of an episode in which the chapter-jump guard held jumps back (the episode ends with a run that holds none)."""
    name = site_label(event.get("web_domain_name"), rules)
    count = event.get("count") if isinstance(event.get("count"), int) else 0
    limit = event.get("limit")
    head = f"<b>{esc(name)}</b>: {_plural(count, 'chapter jump')} held back"
    if isinstance(limit, int) and not isinstance(limit, bool):
        head += f" (limit {limit})"
    lines = ["\U0001F7E1 <b>ScrollPing alert</b>", head + "."]
    examples = [e for e in (event.get("examples") or []) if isinstance(e, dict)][:MAX_HELD_SHOWN]
    for example in examples:
        title = " ".join(str(example.get("title") or "?").split())
        if len(title) > MAX_TITLE_SHOWN:
            title = title[:MAX_TITLE_SHOWN - 1] + "\u2026"
        lines.append(f"\u2022 {esc(title)} {_chapter(example.get('stored'))} \u2192 {_chapter(example.get('new'))}")
    if count > len(examples) and examples:
        lines.append(f"\u2022 and {count - len(examples)} more")
    lines.append("Nothing was stored or sent for it." if count == 1 else "Nothing was stored or sent for them.")
    return "\n".join(lines)


def build_recovery_notice(event, now, rules=None):
    """A site that failed long enough to be reported is working again."""
    name = site_label(event.get("web_domain_name"), rules)
    if event.get("failing_since"):
        return (f"\u2705 <b>{esc(name)}</b> is back\n"
                f"Failed since {esc(format_ist(event['failing_since'], now))} IST, working again from {esc(format_ist(now, now))} IST.")
    return f"\u2705 <b>{esc(name)}</b> is back\nIt is working again."


def _was_holding(previous):
    """True when the stored health row says the previous run was already degraded by held jumps."""
    return bool(previous) and previous.get("last_status") == "degraded" and HELD_MARK in str(previous.get("last_error") or "")


def site_events(results, recorded, previous, rules=None, known=True):
    """What this run produced that the admin should hear about at once, as a list of dicts (kind: fallback, held,
    recovered). Pure: results are main's site results, recorded maps site id -> record_site_result()'s answer (a site whose
    health could not be written is left out), previous maps site id -> its health row as it was BEFORE this run was
    recorded, and known says that row set could be read at all (when it could not, only the fallback event, which needs no
    history, is produced).
      fallback   the streak reached FALLBACK_ALERT_AT exactly this run, so it fires once per episode
      held       this run held jumps and the previous run did not (an episode that goes on is not repeated every hour)
      recovered  the site was failed and already reported, and this run is not failed"""
    events = []
    for result in results or []:
        status = result.get("status")
        if status in (None, "skipped"):
            continue
        web_id, domain = result.get("site_id"), result.get("web_url")
        answer = (recorded or {}).get(web_id)
        if not isinstance(answer, dict):
            continue
        before = (previous or {}).get(web_id)
        if result.get("fallback_run") is True and status != "failed" and answer.get("fallback_runs") == FALLBACK_ALERT_AT:
            events.append({"kind": "fallback", "web_id": web_id, "web_domain_name": domain, "runs": FALLBACK_ALERT_AT})
        if known and result.get("held_chapters") and not _was_holding(before):
            limit = ((rules or {}).get(domain) or {}).get("max_chapter_jump")
            events.append({"kind": "held", "web_id": web_id, "web_domain_name": domain, "count": result["held_chapters"],
                           "examples": list(result.get("held_examples") or []), "limit": limit})
        if known and status != "failed" and before and before.get("last_status") == "failed" \
                and before.get("failure_alerted") is True:
            events.append({"kind": "recovered", "web_id": web_id, "web_domain_name": domain,
                           "failing_since": before.get("failing_since")})
    return events


def build_event_message(event, now, rules=None):
    """The text of one event from site_events (None for a kind this does not know)."""
    kind = event.get("kind")
    if kind == "fallback":
        return build_fallback_alert(event, rules)
    if kind == "held":
        return build_held_alert(event, rules)
    if kind == "recovered":
        return build_recovery_notice(event, now, rules)
    return None


# ---------------------------------------------------------------- the daily digest (12.5)

def _site_line(row, now):
    """(kind, text) for one site; the first matching case wins."""
    error = esc(short_error(row.get("last_error")))
    status = row.get("last_status")
    if status == "failed":
        return "failed", (f"\u274C Currently failing since {esc(format_ist(row.get('failing_since'), now))} "
                          f"({esc(row.get('consecutive_failures'))} runs) \u00B7 {error}")
    failed_at = parse_utc(row.get("last_failed_at"))
    if failed_at is not None and parse_utc(now) - failed_at <= RECENT_ISSUE_WINDOW:
        text = f"\u26A0\uFE0F Issue resolved \u00B7 failed {esc(format_ist(failed_at, now))}"
        if row.get("last_resolved_at"):
            text += f", resolved {esc(format_ist(row['last_resolved_at'], now))}"
        return "resolved", text
    if status == "degraded":
        return "degraded", f"\U0001F7E1 {esc(friendly_reason(row.get('last_error')))}"
    return "healthy", "\u2705 Healthy"


ATTENTION_ORDER = {"failed": 0, "degraded": 1, "resolved": 2}      # the digest's "needs attention" block

# How many novel rows one site may hold before the digest warns (SA-001). The never-seen follows are already bounded by
# max_users x the per-user never-seen limit, so this is a tripwire for something unexpected, not the only guard.
NOVEL_CEILING_PER_SITE = 5000
NOVEL_WARN_FRACTION = 0.8


def novel_ceiling_lines(novel_counts, rules=None):
    """Digest lines for sites at or over NOVEL_WARN_FRACTION of NOVEL_CEILING_PER_SITE. Nothing when all are fine."""
    lines = []
    for item in sorted(novel_counts or [], key=lambda i: site_label(i.get("web_domain_name"), rules).casefold()):
        count = item.get("count")
        if not isinstance(count, int) or count < NOVEL_CEILING_PER_SITE * NOVEL_WARN_FRACTION:
            continue
        percent = round(100 * count / NOVEL_CEILING_PER_SITE)
        label = esc(site_label(item.get("web_domain_name"), rules))
        verdict = "over the limit" if count >= NOVEL_CEILING_PER_SITE else "close to the limit"
        lines.append(f"\u26A0\uFE0F <b>{label}</b> tracks {count:,} of {NOVEL_CEILING_PER_SITE:,} novels ({percent}%), {verdict}")
    return lines


# The feedback section (docs/feedback.md): the four categories in the order the owner reads them, with a small picture each.
FEEDBACK_CATEGORIES = (
    ("bug", "\U0001F41E", "Bugs"),
    ("request_website", "\U0001F310", "Website requests"),
    ("idea", "\U0001F4A1", "Ideas"),
    ("other", "\U0001F4DD", "Other"),
)
FEEDBACK_TOP_WEBSITES = 3
MAX_DOMAIN_SHOWN = 60
MAX_DIGEST_LEN = 4000                  # Telegram's hard limit is 4096 and send_admin sends one message, never several


def _whole(value):
    """A count as a whole number, or 0 when it is missing or not a number."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _feedback_numbers(feedback):
    """{category: (open, closed, received)} from feedback_digest()'s dict; anything missing or malformed counts as 0."""
    categories = feedback.get("categories") if isinstance(feedback.get("categories"), dict) else {}
    numbers = {}
    for key, _, _ in FEEDBACK_CATEGORIES:
        row = categories.get(key) if isinstance(categories.get(key), dict) else {}
        numbers[key] = (_whole(row.get("open")), _whole(row.get("closed")), _whole(row.get("received")))
    return numbers


def feedback_short_lines(feedback):
    """The one-line form of the feedback section, for the rare digest that would otherwise be too long for one Telegram
    message (many failing sites at once). Same rules as feedback_lines for the not-configured and unreachable cases."""
    if not feedback or feedback.get("unreachable"):
        return feedback_lines(feedback)
    numbers = _feedback_numbers(feedback)
    opened = sum(values[0] for values in numbers.values())
    received = sum(values[2] for values in numbers.values())
    if opened == 0 and received == 0:
        return ["", "\U0001F4AC <b>Feedback</b>: nothing new, nothing open"]
    return ["", f"\U0001F4AC <b>Feedback</b>: {opened} open to review, {received} received today (details in the feedback database)"]


def feedback_lines(feedback):
    """The digest lines for the feedback section, starting with the blank line that separates it from what comes before.
    feedback: None when the feedback database is not configured (nothing is shown), {"unreachable": True} when it could
    not be read (one clear line, so the owner knows what to look at first), else feedback_digest()'s dict:
    {"categories": {name: {"open", "closed", "received"}}, "top_websites": [{"domain", "count"}]}.
    Nothing new and nothing open collapses to one line; the open count is bold when there is something to review."""
    if not feedback:
        return []
    title = "\U0001F4AC <b>Feedback</b>"
    if feedback.get("unreachable"):
        return ["", title,
                "\u26A0\uFE0F The feedback database is unreachable (check the feedback Supabase project: a free project "
                "pauses after a week without activity)"]

    numbers = _feedback_numbers(feedback)
    if all(opened == 0 and received == 0 for opened, _, received in numbers.values()):
        return ["", f"{title}: nothing new, nothing open"]

    lines = ["", title]
    for key, picture, label in FEEDBACK_CATEGORIES:
        opened, closed, received = numbers[key]
        lines += ["", f"{picture} <b>{esc(label)}</b>",
                  f"\u2022 {f'<b>{opened}</b>' if opened else '0'} open to review",
                  f"\u2022 {closed} closed",
                  f"\u2022 {received} received today"]

    sites = []
    for item in feedback.get("top_websites") if isinstance(feedback.get("top_websites"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("domain"), str) and item["domain"].strip():
            sites.append((item["domain"].strip(), _whole(item.get("count"))))
    if sites:
        lines += ["", "\U0001F525 <b>Top requested websites</b>"]
        for number, (domain, count) in enumerate(sites[:FEEDBACK_TOP_WEBSITES], start=1):
            shown = domain if len(domain) <= MAX_DOMAIN_SHOWN else domain[:MAX_DOMAIN_SHOWN - 1] + "\u2026"
            lines.append(f"{number}. {esc(shown)} \u00B7 {count} {'request' if count == 1 else 'requests'}")
    return lines


def build_digest(site_rows, queue_stats, now, rules=None, user_counts=None, novel_counts=None, feedback=None):
    """The daily digest text. site_rows: fetch_site_health_rows() rows; queue_stats: queue_stats() or None;
    user_counts: get_user_counts() or None (no users line then); novel_counts: novel_counts_by_site() or None (a warning
    line only for a site close to NOVEL_CEILING_PER_SITE); feedback: see feedback_lines (the last section, nothing without
    it). A paused sending switch is shown at the top."""
    lines = [f"\U0001F4CA <b>ScrollPing daily digest</b> \u00B7 {esc(format_ist(now))} IST", ""]
    if user_counts and user_counts.get("sending_paused"):
        lines.append("\u23F8 <b>Sending is PAUSED</b>: alerts are queueing but not being sent (/admin resume to start again)")
        lines.append("")

    rows = sorted(site_rows or [], key=lambda r: site_label(r.get("web_domain_name"), rules).casefold())
    classified = [(row, *_site_line(row, now)) for row in rows]
    if not classified:
        lines.append("No site health recorded yet.")
    elif all(kind == "healthy" for _, kind, _ in classified):
        count = len(classified)
        lines.append(f"\u2705 All {count} sites healthy" if count != 1 else "\u2705 1 site healthy")
    else:
        # a site that needs a look first (failing, then degraded, then recently resolved), each by name; the healthy
        # ones are only counted
        attention = [item for item in classified if item[1] != "healthy"]
        attention.sort(key=lambda item: (ATTENTION_ORDER[item[1]], site_label(item[0].get("web_domain_name"), rules).casefold()))
        lines.append(f"\u26A0\uFE0F <b>Needs attention ({len(attention)})</b>")
        for row, _, text in attention:
            lines.append(f"\u2022 <b>{esc(site_label(row.get('web_domain_name'), rules))}</b> \u2014 {text}")
        healthy = len(classified) - len(attention)
        if healthy:
            lines.append(f"\u2705 {healthy} other site{'s' if healthy != 1 else ''} healthy")

    lines.append("")
    if queue_stats:
        lines.append(
            f"\U0001F4EC Last 24h: delivered {esc(queue_stats.get('sent_24h', 0))} \u00B7 "
            f"retried {esc(queue_stats.get('retried_24h', 0))} \u00B7 dead {esc(queue_stats.get('dead_24h', 0))} \u00B7 "
            f"cancelled {esc(queue_stats.get('cancelled_24h', 0))}"
        )
        lines.append(f"Waiting now: {esc(queue_stats.get('pending_now', 0))} \u00B7 in flight: {esc(queue_stats.get('sending_now', 0))}")
    else:
        lines.append("\U0001F4EC Queue numbers are unavailable right now.")
    if user_counts:
        lines.append(
            f"\U0001F465 Users: {esc(user_counts.get('total_users', 0))} "
            f"({esc(user_counts.get('active_users', 0))} active, {esc(user_counts.get('paused_users', 0))} paused) \u00B7 "
            f"limit {esc(user_counts.get('max_users', '?'))} \u00B7 registration {esc(user_counts.get('registration_mode', '?'))} \u00B7 "
            f"banned ids {esc(user_counts.get('banned_ids', 0))}"
        )
    lines.extend(novel_ceiling_lines(novel_counts, rules))
    text = "\n".join(lines + feedback_lines(feedback))
    if len(text) > MAX_DIGEST_LEN:
        text = "\n".join(lines + feedback_short_lines(feedback))     # never let this section push the digest past one message
    return text
