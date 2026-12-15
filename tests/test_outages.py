"""The one-time outage notice to a site's followers (message pass, phase M3): the pure rules in src/outages.py, and
main.run_outage_notices with the database and Telegram faked."""

import json
from datetime import datetime, timezone

import pytest

import main
from src import outages

pytestmark = pytest.mark.live_admin_state       # these tests replace the database functions themselves (see conftest)

NOW = datetime(2026, 11, 10, 18, 5, 20, tzinfo=timezone.utc)
RULES = {"https://mgeko.cc/": {"display_name": "Mgeko"}, "https://comix.li/": {"display_name": "Comix"}}
MGEKO, COMIX = "https://mgeko.cc/", "https://comix.li/"


def result(site, status="failed", **fields):
    data = {"site_id": f"w-{site}", "web_url": site, "status": status, "error": None}
    data.update(fields)
    return data


def answer(streak):
    return {"consecutive_failures": streak, "failure_alerted": streak >= 3, "fallback_runs": 0}


# ---------------------------------------------------------------- the state

@pytest.mark.parametrize("raw, expected", [
    (None, {}), ("", {}), ("   ", {}), ("not json", {}), ("[1, 2]", {}), ("42", {}), ('"text"', {}), ("null", {}),
    ('{"w1": "2026-11-10T10:00:00+00:00"}', {"w1": "2026-11-10T10:00:00+00:00"}),
    ('{"w1": 5, "w2": null}', {"w1": "5", "w2": "None"}),
])
def test_the_saved_state_is_read_tolerantly(raw, expected):
    assert outages.parse_state(raw) == expected


def test_the_state_round_trips_and_is_stable_text():
    flags = {"w2": "b", "w1": "a"}
    assert outages.dump_state(flags) == '{"w1":"a","w2":"b"}'
    assert outages.parse_state(outages.dump_state(flags)) == flags
    assert outages.dump_state({}) == "{}"


# ---------------------------------------------------------------- what is planned

@pytest.mark.parametrize("streak, planned", [(0, 0), (1, 0), (3, 0), (5, 0), (6, 1), (7, 1), (38, 1)])
def test_a_site_is_announced_only_after_enough_failed_runs_in_a_row(streak, planned):
    actions = outages.plan([result(MGEKO)], {f"w-{MGEKO}": answer(streak)}, {})
    assert len(actions) == planned
    if planned:
        assert actions == [{"kind": "delayed", "web_id": f"w-{MGEKO}", "web_domain_name": MGEKO}]


def test_the_threshold_is_six_runs():
    assert outages.OUTAGE_NOTICE_AT == 6


def test_a_site_already_announced_is_not_announced_again_while_it_keeps_failing():
    assert outages.plan([result(MGEKO)], {f"w-{MGEKO}": answer(40)}, {f"w-{MGEKO}": "2026-11-09T10:00:00+00:00"}) == []


@pytest.mark.parametrize("status", ["ok", "degraded"])
def test_an_announced_site_that_works_again_is_told_so(status):
    actions = outages.plan([result(MGEKO, status)], {f"w-{MGEKO}": answer(0)}, {f"w-{MGEKO}": "x"})
    assert actions == [{"kind": "back", "web_id": f"w-{MGEKO}", "web_domain_name": MGEKO}]


def test_a_site_that_was_never_announced_gets_no_back_notice():
    assert outages.plan([result(MGEKO, "ok")], {f"w-{MGEKO}": answer(0)}, {}) == []


def test_a_skipped_site_is_left_alone_in_both_directions():
    flags = {f"w-{MGEKO}": "x"}
    assert outages.plan([result(MGEKO, "skipped")], {f"w-{MGEKO}": answer(50)}, flags) == []
    assert outages.plan([result(MGEKO, "skipped")], {f"w-{MGEKO}": answer(50)}, {}) == []


@pytest.mark.parametrize("recorded", [{}, {f"w-{MGEKO}": None}, {f"w-{MGEKO}": {}}, {f"w-{MGEKO}": {"consecutive_failures": None}},
                                      {f"w-{MGEKO}": {"consecutive_failures": "9"}}, {f"w-{MGEKO}": {"consecutive_failures": True}}])
def test_a_site_whose_failure_count_is_unknown_is_not_announced(recorded):
    assert outages.plan([result(MGEKO)], recorded, {}) == []


def test_a_back_notice_does_not_need_the_failure_count():
    assert len(outages.plan([result(MGEKO, "ok")], {}, {f"w-{MGEKO}": "x"})) == 1


def test_several_sites_each_get_their_own_notice_in_the_order_of_the_results():
    results = [result(COMIX), result(MGEKO, "ok")]
    recorded = {f"w-{COMIX}": answer(7), f"w-{MGEKO}": answer(0)}
    actions = outages.plan(results, recorded, {f"w-{MGEKO}": "x"})
    assert [(a["kind"], a["web_domain_name"]) for a in actions] == [("delayed", COMIX), ("back", MGEKO)]


def test_junk_input_is_tolerated():
    assert outages.plan(None, None, None) == []
    assert outages.plan([{}, {"status": "failed"}, {"site_id": "w"}], {}, {}) == []


# ---------------------------------------------------------------- the words

def test_the_delayed_notice():
    text = outages.build_notice({"kind": "delayed", "web_domain_name": MGEKO}, RULES)
    assert text == (
        "\u26A0\uFE0F <b>Mgeko updates are delayed</b>\n"
        "I can't read Mgeko right now, so alerts for the novels you follow there may be late or missed until it works again. "
        "Other sites are not affected. You don't need to do anything."
    )


def test_the_back_notice():
    assert outages.build_notice({"kind": "back", "web_domain_name": MGEKO}, RULES) == (
        "\u2705 <b>Mgeko</b> is working again. Alerts for it are back to normal.")


def test_the_site_name_is_escaped_and_falls_back_to_the_host():
    rules = {MGEKO: {"display_name": "A&B <c>"}}
    text = outages.build_notice({"kind": "delayed", "web_domain_name": MGEKO}, rules)
    assert text.count("A&amp;B &lt;c&gt;") == 2 and "<c>" not in text
    assert "<b>new-site.example updates are delayed</b>" in outages.build_notice(
        {"kind": "delayed", "web_domain_name": "https://www.new-site.example/"}, None)


def test_an_unknown_kind_has_no_text():
    assert outages.build_notice({"kind": "mystery", "web_domain_name": MGEKO}, RULES) is None
    assert outages.build_notice({}, RULES) is None


# ---------------------------------------------------------------- main.run_outage_notices

@pytest.fixture
def world(monkeypatch):
    state = {"paused": False, "stored": None, "read_error": False, "followers": {}, "sent": [], "saved": [], "save_ok": True,
             "deliver": lambda ids, text: {"delivered": len(ids), "failed": 0}}

    def get_app_state(key):
        assert key == outages.STATE_KEY
        if state["read_error"]:
            raise RuntimeError("db down")
        return state["stored"]

    def set_app_state(key, value):
        assert key == outages.STATE_KEY
        state["saved"].append(value)
        if state["save_ok"]:
            state["stored"] = value
        return state["save_ok"]

    def send_text(ids, text):
        state["sent"].append((list(ids), text))
        return state["deliver"](ids, text)

    monkeypatch.setattr(main.database, "sending_paused_state", lambda: state["paused"])
    monkeypatch.setattr(main.database, "get_app_state", get_app_state)
    monkeypatch.setattr(main.database, "set_app_state", set_app_state)
    monkeypatch.setattr(main.database, "site_follower_chat_ids", lambda web_id: state["followers"].get(web_id, []))
    monkeypatch.setattr(main.telegramMessenger, "send_text", send_text)
    return state


def run(world, results, recorded):
    main.run_outage_notices(results, recorded, RULES, NOW)


def test_followers_are_told_once_and_the_site_is_remembered(world, capsys):
    world["followers"] = {f"w-{MGEKO}": [11, 22]}
    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(6)})
    assert world["sent"] == [([11, 22], outages.build_notice({"kind": "delayed", "web_domain_name": MGEKO}, RULES))]
    assert json.loads(world["stored"]) == {f"w-{MGEKO}": NOW.isoformat()}
    assert "delayed, 2 of 2 follower(s) reached" in capsys.readouterr().out

    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(7)})            # still down an hour later: nothing more
    assert len(world["sent"]) == 1


def test_the_back_notice_goes_out_once_and_the_site_is_forgotten(world):
    world["followers"] = {f"w-{MGEKO}": [11]}
    world["stored"] = outages.dump_state({f"w-{MGEKO}": "x"})
    run(world, [result(MGEKO, "ok")], {f"w-{MGEKO}": answer(0)})
    assert world["sent"] == [([11], outages.build_notice({"kind": "back", "web_domain_name": MGEKO}, RULES))]
    assert outages.parse_state(world["stored"]) == {}
    run(world, [result(MGEKO, "ok")], {f"w-{MGEKO}": answer(0)})
    assert len(world["sent"]) == 1


def test_a_second_outage_after_recovery_is_announced_again(world):
    world["followers"] = {f"w-{MGEKO}": [11]}
    for streak, status in ((6, "failed"), (0, "ok"), (6, "failed")):
        run(world, [result(MGEKO, status)], {f"w-{MGEKO}": answer(streak)})
    kinds = ["delayed" if "delayed" in text else "back" for _, text in world["sent"]]
    assert kinds == ["delayed", "back", "delayed"]


def test_a_site_with_no_followers_is_marked_without_sending_anything(world):
    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(9)})
    assert world["sent"] == [] and f"w-{MGEKO}" in outages.parse_state(world["stored"])


def test_nothing_is_sent_while_sending_is_paused_or_the_flag_cannot_be_read(world):
    world["followers"] = {f"w-{MGEKO}": [11]}
    for flag in (True, None):
        world["paused"] = flag
        run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(9)})
    assert world["sent"] == [] and world["saved"] == []
    world["paused"] = False
    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(9)})                # sending is back on: the notice goes out now
    assert len(world["sent"]) == 1


def test_when_the_saved_state_cannot_be_read_nothing_is_sent(world, capsys):
    world["followers"] = {f"w-{MGEKO}": [11]}
    world["read_error"] = True
    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(9)})
    assert world["sent"] == [] and "the saved state could not be read" in capsys.readouterr().out


def test_when_the_followers_cannot_be_read_it_tries_again_next_run(world, monkeypatch, capsys):
    monkeypatch.setattr(main.database, "site_follower_chat_ids", lambda web_id: None)
    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(9)})
    assert world["sent"] == [] and world["saved"] == [] and "followers of one site could not be read (delayed)" in capsys.readouterr().out


def test_when_nobody_is_reached_it_tries_again_next_run(world):
    world["followers"] = {f"w-{MGEKO}": [11, 22]}
    world["deliver"] = lambda ids, text: {"delivered": 0, "failed": len(ids)}
    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(9)})
    assert world["saved"] == []
    world["deliver"] = lambda ids, text: {"delivered": 1, "failed": 1}      # one reached is enough to count as told
    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(10)})
    assert f"w-{MGEKO}" in outages.parse_state(world["stored"])


def test_a_failed_save_is_reported_and_does_not_stop_the_run(world, capsys):
    world["followers"] = {f"w-{MGEKO}": [11]}
    world["save_ok"] = False
    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(9)})
    assert "the state could not be saved" in capsys.readouterr().out


def test_every_site_is_handled_and_the_state_is_saved_after_each(world):
    world["followers"] = {f"w-{MGEKO}": [11], f"w-{COMIX}": [22]}
    run(world, [result(MGEKO), result(COMIX)], {f"w-{MGEKO}": answer(6), f"w-{COMIX}": answer(8)})
    assert [ids for ids, _ in world["sent"]] == [[11], [22]]
    assert len(world["saved"]) == 2 and set(outages.parse_state(world["stored"])) == {f"w-{MGEKO}", f"w-{COMIX}"}


def test_other_flagged_sites_are_kept_when_one_is_forgotten(world):
    world["followers"] = {f"w-{MGEKO}": [11]}
    world["stored"] = outages.dump_state({f"w-{MGEKO}": "x", "w-other": "y"})
    run(world, [result(MGEKO, "ok")], {f"w-{MGEKO}": answer(0)})
    assert outages.parse_state(world["stored"]) == {"w-other": "y"}


def test_no_actions_means_no_followers_lookup_and_no_save(world, monkeypatch):
    monkeypatch.setattr(main.database, "site_follower_chat_ids", lambda web_id: pytest.fail("not needed"))
    run(world, [result(MGEKO, "ok")], {f"w-{MGEKO}": answer(0)})
    assert world["sent"] == [] and world["saved"] == []


def test_a_problem_anywhere_never_leaks_into_the_run_or_prints_its_message(world, monkeypatch, capsys):
    world["followers"] = {f"w-{MGEKO}": [11]}

    def boom(ids, text):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(main.telegramMessenger, "send_text", boom)
    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(9)})
    out = capsys.readouterr().out
    assert "outage notices: step failed (RuntimeError), continuing" in out and "secret detail" not in out
    assert world["saved"] == []


def test_the_text_sent_names_no_user_and_the_log_has_counts_only(world, capsys):
    world["followers"] = {f"w-{MGEKO}": [1234567, 7654321]}
    run(world, [result(MGEKO)], {f"w-{MGEKO}": answer(9)})
    out = capsys.readouterr().out
    assert "1234567" not in out and "7654321" not in out and "Mgeko" not in out
