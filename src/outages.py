"""One-time notices to users when a site has been unreachable for hours (message pass, phase M3).

WHY: when a site is down, the scraper simply finds nothing, and its followers get no alerts and no explanation. The admin
already hears after 3 failed runs; the followers hear once after OUTAGE_NOTICE_AT failed runs in a row (about 6 hours at one
run an hour), and once more when the site works again.

WHAT IS HERE: only pure logic and wording, so it can be tested without a database or Telegram. main.run_outage_notices does
the reading, sending and saving.

THE STATE: one app_state row, STATE_KEY, holding a JSON object {site id: when the "delayed" notice was sent}. A site in it
has had its "delayed" notice and is owed a "back" notice. One small read per run, no table change.

THE RULES (plan):
  delayed  the run failed, the site has now failed OUTAGE_NOTICE_AT runs in a row (the database's count), and it is not in
           the state yet
  back     the site is in the state and this run is not failed (ok or degraded: its data flows again)
A site that was skipped this run is left alone. A notice that reaches nobody is tried again next run; a site with no
followers is marked as handled at once, so it is not looked up every hour.
"""

import json

from src.admin import esc, site_label

OUTAGE_NOTICE_AT = 6        # failed runs in a row before the followers are told (admins hear at 3)
STATE_KEY = "outage_notices"

DELAYED_TEXT = (
    "\u26A0\uFE0F <b>{site} updates are delayed</b>\n"
    "I can't read {site} right now, so alerts for the novels you follow there may be late or missed until it works again. "
    "Other sites are not affected. You don't need to do anything."
)
BACK_TEXT = "\u2705 <b>{site}</b> is working again. Alerts for it are back to normal."


def parse_state(raw):
    """The stored state as {site id: text}. Nothing stored, or text that is not a JSON object, is an empty state."""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): str(value) for key, value in data.items()}


def dump_state(flags):
    return json.dumps(flags, sort_keys=True, separators=(",", ":"))


def plan(results, recorded, flags):
    """What to send this run, as a list of {"kind": "delayed" | "back", "web_id", "web_domain_name"} in the order of
    `results`. results are main's site results, recorded maps site id -> record_site_result()'s answer (a site whose health
    could not be written is left out), flags is parse_state()'s dict."""
    actions = []
    for result in results or []:
        status = result.get("status")
        web_id = result.get("site_id")
        if status in (None, "skipped") or not web_id:
            continue
        domain = result.get("web_url")
        if status == "failed":
            answer = (recorded or {}).get(web_id)
            streak = answer.get("consecutive_failures") if isinstance(answer, dict) else None
            if type(streak) is int and streak >= OUTAGE_NOTICE_AT and web_id not in (flags or {}):
                actions.append({"kind": "delayed", "web_id": web_id, "web_domain_name": domain})
        elif web_id in (flags or {}):
            actions.append({"kind": "back", "web_id": web_id, "web_domain_name": domain})
    return actions


def build_notice(action, rules=None):
    """The text of one planned notice (None for a kind this does not know)."""
    name = esc(site_label(action.get("web_domain_name"), rules))
    if action.get("kind") == "delayed":
        return DELAYED_TEXT.format(site=name)
    if action.get("kind") == "back":
        return BACK_TEXT.format(site=name)
    return None
