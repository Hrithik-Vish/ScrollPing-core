"""The admin side of the message pass (phase M2): degraded reasons in plain words, the digest's "needs attention" block,
the immediate alerts (sustained fallback, held jumps), the all-clear after a failure alert, and which events a run
produces (admin.site_events). Pure text and logic, plus main.send_site_events / run_admin_tasks with Telegram faked."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import main
from src import admin

NOW = datetime(2026, 11, 10, 18, 5, 20, tzinfo=timezone.utc)          # 23:35 IST
RULES = json.loads((Path(__file__).resolve().parent.parent / "site_parse_rules.json").read_text(encoding="utf-8"))
ASURA, HIVE, VORTEX = "https://asurascans.com/", "https://hivetoons.org/", "https://vortexscans.org/"
MANHUA, COMIX, TAPPY = "https://manhuaplus.top/", "https://comix.li/", "https://www.tappytoon.com/"


def health(domain, **fields):
    row = {"web_id": f"w-{domain}", "web_domain_name": domain, "last_status": "ok", "consecutive_failures": 0,
           "failing_since": None, "failure_alerted": False, "last_failed_at": None, "last_resolved_at": None, "last_error": None}
    row.update(fields)
    return row


# ---------------------------------------------------------------- reasons in plain words

@pytest.mark.parametrize("stored, shown", [
    ("link fallback sustained", "Links degraded \u00B7 link fallback sustained"),
    ("1 chapter jump(s) held back", "1 chapter jump held"),
    ("2 chapter jump(s) held back", "2 chapter jumps held"),
    ("1 of 3 pages could not be read", "Pages partly unreadable \u00B7 1 of 3 pages could not be read"),
    ("no titles found", "No titles found"),
    ("lock detection missing", "Lock detection missing"),
    ("4 chapter number(s) out of range", "Odd chapter numbers \u00B7 4 chapter number(s) out of range"),
    ("2 chapter link(s) pointing off-site", "Off-site links \u00B7 2 chapter link(s) pointing off-site"),
    ("could not read the tracked novels", "Tracked novels unreadable"),
    # several reasons in one text
    ("1 of 3 pages could not be read; 2 chapter jump(s) held back",
     "Pages partly unreadable \u00B7 1 of 3 pages could not be read; 2 chapter jumps held"),
    ("2 chapter jump(s) held back; link fallback sustained", "2 chapter jumps held; Links degraded \u00B7 link fallback sustained"),
    # a part it does not know is kept as stored next to the ones it knows
    ("something new; link fallback sustained", "something new; Links degraded \u00B7 link fallback sustained"),
])
def test_a_degraded_reason_is_shown_in_plain_words(stored, shown):
    assert admin.friendly_reason(stored) == shown


@pytest.mark.parametrize("stored", ["something odd", "page layout changed", "x"])
def test_a_reason_it_does_not_know_keeps_the_old_wording(stored):
    assert admin.friendly_reason(stored) == f"Degraded \u00B7 {stored}"


@pytest.mark.parametrize("stored", [None, "", "   "])
def test_a_missing_reason_reads_unknown(stored):
    assert admin.friendly_reason(stored) == "Degraded \u00B7 unknown"


def test_a_long_reason_is_cut_and_whitespace_is_tidied():
    assert admin.friendly_reason("a\n  b") == "Degraded \u00B7 a b"
    assert len(admin.friendly_reason("x" * 1000)) <= admin.MAX_ERROR_SHOWN + len("Degraded \u00B7 ")


def test_a_semicolon_inside_parentheses_does_not_split_a_reason():
    assert admin._split_reasons("no chapter items found (1 a; 2 b); extra") == ["no chapter items found (1 a; 2 b)", "extra"]
    assert admin._split_reasons("single") == ["single"]
    assert admin._split_reasons("open (never closed; x") == ["open (never closed; x"]


# ---------------------------------------------------------------- the digest: needs attention

def digest(rows, rules=RULES):
    return admin.build_digest(rows, None, NOW, rules)


def attention_block(text):
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if "Needs attention" in line)
    end = next(i for i in range(start, len(lines)) if lines[i] == "")
    return lines[start:end]


def test_the_attention_block_lists_failing_then_degraded_then_resolved_and_counts_the_healthy():
    rows = [
        health(HIVE),
        health(ASURA, last_failed_at="2026-11-10T03:05:00+00:00", last_resolved_at="2026-11-10T04:05:00+00:00"),
        health(TAPPY, last_status="degraded", last_error="1 of 3 pages could not be read"),
        health(VORTEX),
        health(MANHUA, last_status="degraded", last_error="link fallback sustained"),
        health(COMIX, last_status="failed", consecutive_failures=5, failing_since="2026-11-10T14:05:00+00:00", last_error="fetch failed"),
    ]
    assert attention_block(digest(rows)) == [
        "\u26A0\uFE0F <b>Needs attention (4)</b>",
        "\u2022 <b>Comix</b> \u2014 \u274C Currently failing since 07:35 PM (5 runs) \u00B7 fetch failed",
        "\u2022 <b>Manhuaplus</b> \u2014 \U0001F7E1 Links degraded \u00B7 link fallback sustained",
        "\u2022 <b>Tappytoon</b> \u2014 \U0001F7E1 Pages partly unreadable \u00B7 1 of 3 pages could not be read",
        "\u2022 <b>Asura Scans</b> \u2014 \u26A0\uFE0F Issue resolved \u00B7 failed 08:35 AM, resolved 09:35 AM",
        "\u2705 2 other sites healthy",
    ]


def test_the_order_does_not_depend_on_the_order_of_the_rows():
    rows = [health(TAPPY, last_status="degraded", last_error="x"), health(MANHUA, last_status="degraded", last_error="x"),
            health(COMIX, last_status="degraded", last_error="x")]
    forward = attention_block(digest(rows))
    assert forward == attention_block(digest(list(reversed(rows))))
    assert [line.split("</b>")[0].split("<b>")[-1] for line in forward[1:4]] == ["Comix", "Manhuaplus", "Tappytoon"]


def test_one_healthy_site_is_counted_in_the_singular_and_none_leaves_no_line():
    one = attention_block(digest([health(HIVE), health(COMIX, last_status="degraded", last_error="x")]))
    assert one[-1] == "\u2705 1 other site healthy"
    none = attention_block(digest([health(COMIX, last_status="degraded", last_error="x")]))
    assert none == ["\u26A0\uFE0F <b>Needs attention (1)</b>", "\u2022 <b>Comix</b> \u2014 \U0001F7E1 Degraded \u00B7 x"]


def test_healthy_sites_are_not_listed_by_name():
    text = digest([health(HIVE), health(VORTEX), health(COMIX, last_status="failed", consecutive_failures=3,
                                                         failing_since="2026-11-10T14:05:00+00:00", last_error="e")])
    assert "Hive Toons" not in text and "Vortex Scans" not in text and "Healthy" not in text


def test_all_healthy_and_no_rows_read_as_before():
    assert "\u2705 All 2 sites healthy" in digest([health(HIVE), health(VORTEX)])
    assert "\u2705 1 site healthy" in digest([health(HIVE)])
    assert "No site health recorded yet." in digest([])
    assert "Needs attention" not in digest([health(HIVE)])


def test_a_reason_is_escaped_in_the_digest():
    text = digest([health(COMIX, last_status="degraded", last_error="<b>odd</b> & more")])
    assert "Degraded \u00B7 &lt;b&gt;odd&lt;/b&gt; &amp; more" in text


def test_every_site_failing_at_once_still_fits_in_one_message():
    rules = {f"https://s{i}.example/": {"display_name": f"Site number {i}"} for i in range(8)}
    rows = [health(domain, last_status="failed", consecutive_failures=9, failing_since="2026-11-10T14:05:00+00:00", last_error="e" * 250)
            for domain in rules]
    assert len(admin.build_digest(rows, None, NOW, rules)) <= admin.MAX_DIGEST_LEN


# ---------------------------------------------------------------- the alerts

def test_the_fallback_alert_for_a_site_that_usually_gives_chapter_links():
    event = {"kind": "fallback", "web_domain_name": MANHUA, "runs": 3}
    assert admin.build_fallback_alert(event, RULES) == (
        "\U0001F7E1 <b>ScrollPing alert</b>\n"
        "<b>Manhuaplus</b>: no direct chapter links for 3 runs in a row.\n"
        "Alerts now open the title page instead. The site's markup has probably changed."
    )


def test_the_fallback_alert_for_a_site_that_usually_gives_the_title_page():
    event = {"kind": "fallback", "web_domain_name": COMIX, "runs": 3}
    assert "Alerts now open the site's home page instead." in admin.build_fallback_alert(event, RULES)


def test_the_fallback_alert_without_rules_still_reads_well():
    text = admin.build_fallback_alert({"web_domain_name": "https://www.new-site.example/"}, None)
    assert "<b>new-site.example</b>: no direct chapter links for 3 runs in a row." in text and "the title page" in text


def held(count, examples):
    return {"kind": "held", "web_domain_name": COMIX, "count": count, "examples": examples, "limit": 100}


def test_the_held_alert_lists_the_examples():
    examples = [{"title": "Lookism", "stored": 631.0, "new": 1120.0}, {"title": "Tower of God", "stored": 88.0, "new": 410.5}]
    assert admin.build_held_alert(held(2, examples), RULES) == (
        "\U0001F7E1 <b>ScrollPing alert</b>\n"
        "<b>Comix</b>: 2 chapter jumps held back (limit 100).\n"
        "\u2022 Lookism 631 \u2192 1120\n"
        "\u2022 Tower of God 88 \u2192 410.5\n"
        "Nothing was stored or sent for them."
    )


def test_one_held_jump_is_worded_in_the_singular():
    text = admin.build_held_alert(held(1, [{"title": "Lookism", "stored": 1.0, "new": 900.0}]), RULES)
    assert "1 chapter jump held back (limit 100)." in text and text.endswith("Nothing was stored or sent for it.")


def test_the_held_alert_counts_what_it_does_not_list():
    examples = [{"title": f"T{i}", "stored": 1.0, "new": 999.0} for i in range(3)]
    text = admin.build_held_alert(held(5, examples), RULES)
    assert text.count("\u2022 T") == 3 and "\u2022 and 2 more" in text


def test_the_held_alert_lists_at_most_three_examples():
    examples = [{"title": f"T{i}", "stored": 1.0, "new": 999.0} for i in range(7)]
    text = admin.build_held_alert(held(7, examples), RULES)
    assert text.count("\u2022 T") == 3 and "\u2022 and 4 more" in text


def test_the_held_alert_escapes_and_shortens_titles_and_tolerates_missing_parts():
    long_title = "A" * 100
    examples = [{"title": "<i>Tom & Jerry</i>", "stored": 1.0, "new": 500.0}, {"title": long_title, "stored": None, "new": "x"},
                {"stored": 2.0, "new": 700.0}]
    text = admin.build_held_alert(held(3, examples), RULES)
    assert "\u2022 &lt;i&gt;Tom &amp; Jerry&lt;/i&gt; 1 \u2192 500" in text
    assert "\u2022 " + "A" * 59 + "\u2026 ? \u2192 ?" in text and "\u2022 ? 2 \u2192 700" in text


def test_the_held_alert_without_a_limit_or_examples():
    event = {"kind": "held", "web_domain_name": COMIX, "count": 2, "examples": [], "limit": None}
    text = admin.build_held_alert(event, RULES)
    assert text.splitlines()[1] == "<b>Comix</b>: 2 chapter jumps held back." and "and" not in text.split("\n", 2)[2]


def test_the_all_clear_says_when_it_failed_and_when_it_came_back():
    event = {"kind": "recovered", "web_domain_name": COMIX, "failing_since": "2026-11-10T14:05:00+00:00"}
    assert admin.build_recovery_notice(event, NOW, RULES) == (
        "\u2705 <b>Comix</b> is back\nFailed since 07:35 PM IST, working again from 11:35 PM IST."
    )


def test_the_all_clear_shows_the_date_of_an_earlier_day_and_copes_without_a_start():
    event = {"kind": "recovered", "web_domain_name": COMIX, "failing_since": "2026-11-08T14:05:00+00:00"}
    assert "Failed since 8 Nov, 07:35 PM IST" in admin.build_recovery_notice(event, NOW, RULES)
    assert admin.build_recovery_notice({"web_domain_name": COMIX}, NOW, RULES) == "\u2705 <b>Comix</b> is back\nIt is working again."
    assert "?" in admin.build_recovery_notice({"web_domain_name": COMIX, "failing_since": "junk"}, NOW, RULES)


def test_a_site_name_is_escaped_in_every_message():
    rules = {COMIX: {"display_name": "A&B <c>"}}
    for text in (admin.build_fallback_alert({"web_domain_name": COMIX}, rules), admin.build_held_alert(held(1, []), rules),
                 admin.build_recovery_notice({"web_domain_name": COMIX}, NOW, rules)):
        assert "A&amp;B &lt;c&gt;" in text and "<c>" not in text


def test_build_event_message_picks_the_builder_by_kind():
    assert "no direct chapter links" in admin.build_event_message({"kind": "fallback", "web_domain_name": COMIX}, NOW, RULES)
    assert "held back" in admin.build_event_message(held(1, []), NOW, RULES)
    assert "is back" in admin.build_event_message({"kind": "recovered", "web_domain_name": COMIX}, NOW, RULES)
    assert admin.build_event_message({"kind": "unknown"}, NOW, RULES) is None
    assert admin.build_event_message({}, NOW, RULES) is None


# ---------------------------------------------------------------- which events a run produces

def result(site, status="ok", **fields):
    data = {"site_id": f"w-{site}", "web_url": site, "status": status, "error": None, "fallback_run": None,
            "held_chapters": 0, "held_examples": []}
    data.update(fields)
    return data


def answer(runs=0):
    return {"consecutive_failures": 0, "failure_alerted": False, "fallback_runs": runs}


def kinds(events):
    return [event["kind"] for event in events]


@pytest.mark.parametrize("runs, fires", [(0, False), (1, False), (2, False), (3, True), (4, False), (50, False)])
def test_a_sustained_fallback_fires_exactly_when_the_streak_reaches_three(runs, fires):
    results = [result(MANHUA, "degraded", fallback_run=True, error="link fallback sustained")]
    events = admin.site_events(results, {f"w-{MANHUA}": answer(runs)}, {}, RULES)
    assert kinds(events) == (["fallback"] if fires else [])
    if fires:
        assert events[0] == {"kind": "fallback", "web_id": f"w-{MANHUA}", "web_domain_name": MANHUA, "runs": 3}


def test_a_run_without_a_fallback_never_fires_it_even_with_a_stale_streak():
    for flag in (None, False):
        assert admin.site_events([result(MANHUA, fallback_run=flag)], {f"w-{MANHUA}": answer(3)}, {}, RULES) == []


def test_a_failed_run_does_not_fire_the_fallback_event():
    assert admin.site_events([result(MANHUA, "failed", fallback_run=True)], {f"w-{MANHUA}": answer(3)}, {}, RULES) == []


def test_the_fallback_event_needs_no_history():
    results = [result(MANHUA, "degraded", fallback_run=True)]
    assert kinds(admin.site_events(results, {f"w-{MANHUA}": answer(3)}, {}, RULES, known=False)) == ["fallback"]


def test_held_jumps_fire_on_the_first_run_of_an_episode_and_carry_their_examples_and_the_limit():
    examples = [{"title": "Lookism", "stored": 631.0, "new": 1120.0}]
    results = [result(COMIX, "degraded", held_chapters=1, held_examples=examples, error="1 chapter jump(s) held back")]
    events = admin.site_events(results, {f"w-{COMIX}": answer()}, {f"w-{COMIX}": health(COMIX)}, RULES)
    assert events == [{"kind": "held", "web_id": f"w-{COMIX}", "web_domain_name": COMIX, "count": 1, "examples": examples, "limit": 100}]


@pytest.mark.parametrize("previous", [
    health(COMIX, last_status="degraded", last_error="1 chapter jump(s) held back"),
    health(COMIX, last_status="degraded", last_error="1 of 3 pages could not be read; 4 chapter jump(s) held back"),
])
def test_held_jumps_do_not_fire_again_while_the_episode_goes_on(previous):
    results = [result(COMIX, "degraded", held_chapters=2)]
    assert admin.site_events(results, {f"w-{COMIX}": answer()}, {f"w-{COMIX}": previous}, RULES) == []


@pytest.mark.parametrize("previous", [
    None,                                                                     # a site with no health row yet
    health(COMIX, last_status="ok"),
    health(COMIX, last_status="ok", last_error="3 chapter jump(s) held back"),   # the text is kept after recovery: status decides
    health(COMIX, last_status="failed", last_error="3 chapter jump(s) held back"),
    health(COMIX, last_status="degraded", last_error="link fallback sustained"),
])
def test_held_jumps_fire_when_the_previous_run_was_not_holding(previous):
    results = [result(COMIX, "degraded", held_chapters=2)]
    prior = {f"w-{COMIX}": previous} if previous else {}
    assert kinds(admin.site_events(results, {f"w-{COMIX}": answer()}, prior, RULES)) == ["held"]


def test_held_jumps_are_not_reported_when_the_history_could_not_be_read():
    results = [result(COMIX, "degraded", held_chapters=2)]
    assert admin.site_events(results, {f"w-{COMIX}": answer()}, {}, RULES, known=False) == []


def test_the_limit_is_left_out_when_the_site_has_none():
    results = [result(HIVE, "degraded", held_chapters=1)]
    events = admin.site_events(results, {f"w-{HIVE}": answer()}, {}, {HIVE: {}})
    assert events[0]["limit"] is None


def test_a_reported_failure_that_is_over_fires_the_all_clear():
    before = health(COMIX, last_status="failed", consecutive_failures=5, failure_alerted=True, failing_since="2026-11-10T14:05:00+00:00")
    for status in ("ok", "degraded"):
        events = admin.site_events([result(COMIX, status)], {f"w-{COMIX}": answer()}, {f"w-{COMIX}": before}, RULES)
        assert events == [{"kind": "recovered", "web_id": f"w-{COMIX}", "web_domain_name": COMIX,
                           "failing_since": "2026-11-10T14:05:00+00:00"}]


@pytest.mark.parametrize("before, status", [
    (health(COMIX, last_status="failed", failure_alerted=False), "ok"),       # never reported: nothing to clear
    (health(COMIX, last_status="failed", failure_alerted=True), "failed"),    # still failing
    (health(COMIX, last_status="ok", failure_alerted=True), "ok"),            # was not failing
    (health(COMIX, last_status="degraded", failure_alerted=True), "ok"),
    (None, "ok"),
])
def test_no_all_clear_unless_a_reported_failure_has_ended(before, status):
    prior = {f"w-{COMIX}": before} if before else {}
    assert admin.site_events([result(COMIX, status)], {f"w-{COMIX}": answer()}, prior, RULES) == []


def test_the_all_clear_needs_the_history():
    before = health(COMIX, last_status="failed", failure_alerted=True)
    assert admin.site_events([result(COMIX)], {f"w-{COMIX}": answer()}, {f"w-{COMIX}": before}, RULES, known=False) == []


def test_a_site_whose_health_was_not_recorded_or_that_was_skipped_produces_nothing():
    before = {f"w-{COMIX}": health(COMIX, last_status="failed", failure_alerted=True)}
    results = [result(COMIX, held_chapters=2, fallback_run=True)]
    assert admin.site_events(results, {}, before, RULES) == []
    assert admin.site_events(results, {f"w-{COMIX}": None}, before, RULES) == []
    assert admin.site_events([result(COMIX, "skipped", held_chapters=2)], {f"w-{COMIX}": answer(3)}, before, RULES) == []
    assert admin.site_events([{"site_id": "w", "web_url": COMIX}], {"w": answer(3)}, {}, RULES) == []


def test_one_site_can_produce_several_events_and_each_site_its_own():
    before = {f"w-{COMIX}": health(COMIX, last_status="failed", failure_alerted=True, failing_since="2026-11-10T14:05:00+00:00")}
    results = [result(COMIX, "degraded", held_chapters=1), result(MANHUA, "degraded", fallback_run=True), result(HIVE)]
    recorded = {f"w-{COMIX}": answer(), f"w-{MANHUA}": answer(3), f"w-{HIVE}": answer()}
    events = admin.site_events(results, recorded, before, RULES)
    assert [(e["kind"], e["web_domain_name"]) for e in events] == [("held", COMIX), ("recovered", COMIX), ("fallback", MANHUA)]


def test_junk_input_is_tolerated():
    assert admin.site_events(None, None, None) == []
    assert admin.site_events([], {}, {}) == []
    assert admin.site_events([{"status": None}], {}, {}) == []


# ---------------------------------------------------------------- sending them (step 11)

@pytest.fixture
def world(monkeypatch):
    state = {"sent": [], "deliver": lambda ids, text: {"delivered": len(ids), "failed": 0}, "log": []}

    def send_admin(ids, text):
        state["log"].append("send")
        state["sent"].append((list(ids), text))
        return state["deliver"](ids, text)

    monkeypatch.setenv("ADMIN_TELEGRAM_USER_IDS", "111, 222")
    monkeypatch.setattr(main.database, "fetch_site_alerts", lambda: state["alerts"] if "alerts" in state else [])
    monkeypatch.setattr(main.database, "ack_site_alerts", lambda ids: len(ids))
    monkeypatch.setattr(main.database, "get_app_state", lambda key: "2026-11-10T18:05:10+00:00")     # the digest is already sent
    monkeypatch.setattr(main.database, "fetch_site_health_rows", lambda: [])
    monkeypatch.setattr(main.telegramMessenger, "send_admin", send_admin)
    return state


EVENTS = [
    {"kind": "held", "web_domain_name": COMIX, "count": 1, "examples": [{"title": "Lookism", "stored": 1.0, "new": 900.0}], "limit": 100},
    {"kind": "fallback", "web_domain_name": MANHUA, "runs": 3},
    {"kind": "recovered", "web_domain_name": TAPPY, "failing_since": "2026-11-10T14:05:00+00:00"},
]


def test_every_event_is_sent_to_every_admin_in_order(world):
    main.run_admin_tasks(RULES, NOW, events=EVENTS)
    assert [ids for ids, _ in world["sent"]] == [[111, 222]] * 3
    texts = [text for _, text in world["sent"]]
    assert "<b>Comix</b>: 1 chapter jump held back" in texts[0]
    assert "<b>Manhuaplus</b>: no direct chapter links" in texts[1]
    assert texts[2].startswith("\u2705 <b>Tappytoon</b> is back")


def test_the_events_come_after_the_failure_alerts(world):
    world["alerts"] = [{"web_id": "w-asura", "web_domain_name": ASURA, "consecutive_failures": 3,
                        "failing_since": "2026-11-10T14:05:00+00:00", "last_error": "fetch failed"}]
    main.run_admin_tasks(RULES, NOW, events=EVENTS[:1])
    assert "has failed 3 runs in a row" in world["sent"][0][1] and "held back" in world["sent"][1][1]


def test_no_events_means_nothing_extra_is_sent(world, capsys):
    main.run_admin_tasks(RULES, NOW)
    main.run_admin_tasks(RULES, NOW, events=[])
    main.run_admin_tasks(RULES, NOW, events=None)
    assert world["sent"] == [] and "site event" not in capsys.readouterr().out


def test_without_admin_ids_the_events_are_skipped_too(world, monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_USER_IDS", "")
    main.run_admin_tasks(RULES, NOW, events=EVENTS)
    assert world["sent"] == []


def test_an_undelivered_event_is_not_retried_and_does_not_stop_the_others(world, capsys):
    world["deliver"] = lambda ids, text: {"delivered": 0 if "held back" in text else 1, "failed": 1}
    main.run_admin_tasks(RULES, NOW, events=EVENTS)
    assert len(world["sent"]) == 3
    assert "3 site event(s), 2 delivered" in capsys.readouterr().out


def test_an_event_that_breaks_never_stops_the_rest_and_never_leaks_its_error(world, capsys):
    calls = []

    def deliver(ids, text):
        calls.append(text)
        if len(calls) == 1:
            raise RuntimeError("secret detail")
        return {"delivered": len(ids), "failed": 0}

    world["deliver"] = deliver
    main.run_admin_tasks(RULES, NOW, events=EVENTS)
    out = capsys.readouterr().out
    assert len(calls) == 3 and "secret detail" not in out and "an event message could not be sent (RuntimeError)" in out
    assert "3 site event(s), 2 delivered" in out


def test_an_event_of_an_unknown_kind_is_skipped_quietly(world):
    main.send_site_events([111], [{"kind": "mystery"}, EVENTS[1]], NOW, RULES)
    assert len(world["sent"]) == 1
