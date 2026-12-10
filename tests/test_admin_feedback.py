"""admin.feedback_lines and build_digest(feedback=...): the feedback section of the daily digest (docs/feedback.md).
Pure: plain dicts in, text out. The wiring in main.run_admin_tasks is in test_admin_step.py."""

from datetime import datetime, timezone

import pytest

from src import admin, feedback

NOW = datetime(2026, 12, 10, 18, 5, tzinfo=timezone.utc)                 # 23:35 IST
STATS = {"sent_24h": 148, "retried_24h": 3, "dead_24h": 0, "cancelled_24h": 2, "pending_now": 0, "sending_now": 0}
USERS = {"total_users": 37, "active_users": 33, "paused_users": 4, "max_users": 100, "registration_mode": "open",
         "banned_ids": 1}
HEALTHY = [{"web_domain_name": "https://hivetoons.org/", "last_status": "ok", "consecutive_failures": 0,
            "failing_since": None, "last_failed_at": None, "last_resolved_at": None, "last_error": None}]


def numbers(bug=(0, 0, 0), website=(0, 0, 0), idea=(0, 0, 0), other=(0, 0, 0), top=()):
    """(open, closed, received) per category, like feedback_digest() returns them."""
    def one(values):
        return {"open": values[0], "closed": values[1], "received": values[2]}
    return {"categories": {"bug": one(bug), "request_website": one(website), "idea": one(idea), "other": one(other)},
            "top_websites": [{"domain": domain, "count": count} for domain, count in top]}


BUSY = numbers(bug=(4, 5, 0), website=(6, 1, 2), idea=(3, 0, 1), other=(2, 4, 0),
               top=[("newsite.example", 7), ("another.example", 4), ("third.example", 1)])


def section(feedback_data):
    return "\n".join(admin.feedback_lines(feedback_data))


def digest(feedback_data, rows=HEALTHY):
    return admin.build_digest(rows, STATS, NOW, {}, user_counts=USERS, feedback=feedback_data)


# ------------------------------------------------------------------ the agreed layout

def test_a_busy_day_renders_the_agreed_vertical_layout():
    assert section(BUSY) == (
        "\n"
        "\U0001F4AC <b>Feedback</b>\n"
        "\n"
        "\U0001F41E <b>Bugs</b>\n"
        "\u2022 <b>4</b> open to review\n"
        "\u2022 5 closed\n"
        "\u2022 0 received today\n"
        "\n"
        "\U0001F310 <b>Website requests</b>\n"
        "\u2022 <b>6</b> open to review\n"
        "\u2022 1 closed\n"
        "\u2022 2 received today\n"
        "\n"
        "\U0001F4A1 <b>Ideas</b>\n"
        "\u2022 <b>3</b> open to review\n"
        "\u2022 0 closed\n"
        "\u2022 1 received today\n"
        "\n"
        "\U0001F4DD <b>Other</b>\n"
        "\u2022 <b>2</b> open to review\n"
        "\u2022 4 closed\n"
        "\u2022 0 received today\n"
        "\n"
        "\U0001F525 <b>Top requested websites</b>\n"
        "1. newsite.example \u00B7 7 requests\n"
        "2. another.example \u00B7 4 requests\n"
        "3. third.example \u00B7 1 request"
    )


def test_the_categories_come_in_the_owners_priority_order():
    text = section(BUSY)
    assert text.index("Bugs") < text.index("Website requests") < text.index("Ideas") < text.index("Other")


def test_the_open_count_is_bold_only_when_there_is_something_to_review():
    text = section(numbers(bug=(0, 2, 1), idea=(5, 0, 0)))
    assert "\u2022 0 open to review" in text and "\u2022 <b>5</b> open to review" in text
    assert text.count("<b>0</b>") == 0


def test_the_section_is_the_last_thing_in_the_digest():
    text = digest(BUSY)
    assert text.index("Users: 37") < text.index("Feedback") and text.endswith("3. third.example \u00B7 1 request")
    assert text.index("\n\n\U0001F4AC") > 0                                     # a blank line separates it


# ------------------------------------------------------------------ quiet days, missing and broken data

def test_nothing_new_and_nothing_open_collapses_to_one_line():
    assert admin.feedback_lines(numbers(bug=(0, 9, 0), top=[("old.example", 3)])) == [
        "", "\U0001F4AC <b>Feedback</b>: nothing new, nothing open"]


@pytest.mark.parametrize("data", [numbers(bug=(1, 0, 0)), numbers(other=(0, 0, 1))])
def test_one_open_or_one_received_is_enough_to_show_everything(data):
    text = section(data)
    assert "nothing new" not in text and "Bugs" in text and "Other" in text


def test_the_top_websites_block_is_left_out_when_no_site_was_requested():
    text = section(numbers(bug=(1, 0, 1)))
    assert "Top requested websites" not in text and text.endswith("\u2022 0 received today")


def test_at_most_three_websites_are_shown_and_one_request_is_singular():
    top = [(f"site{i}.example", 5 - i) for i in range(5)] + [("late.example", 1)]
    text = section(numbers(bug=(1, 0, 1), top=top))
    assert "site0.example" in text and "site2.example" in text and "site3.example" not in text
    assert "site4.example \u00B7 1 request" not in text                       # it is the fifth: not shown


def test_without_feedback_data_the_digest_is_exactly_as_before():
    assert admin.feedback_lines(None) == [] and admin.feedback_lines({}) == []
    assert digest(None) == admin.build_digest(HEALTHY, STATS, NOW, {}, user_counts=USERS)
    assert "Feedback" not in digest(None)


def test_an_unreachable_feedback_database_is_one_clear_line_and_the_rest_is_untouched():
    text = digest({"unreachable": True})
    assert text.startswith(digest(None))
    assert text.endswith("(check the feedback Supabase project: a free project pauses after a week without activity)")
    assert "\u26A0\uFE0F The feedback database is unreachable" in text


@pytest.mark.parametrize("data", [
    {"categories": None}, {"categories": []}, {"categories": {"bug": "x"}}, {"categories": {"bug": {"open": "3"}}},
    {"categories": {"bug": {"open": -2, "closed": True, "received": 1.5}}}, {"categories": {}, "top_websites": "x"},
    {"categories": {}, "top_websites": [None, 3, {"domain": 5}, {"domain": "  "}, {"count": 2}]},
])
def test_malformed_numbers_never_crash_and_count_as_zero(data):
    assert admin.feedback_lines(data) == ["", "\U0001F4AC <b>Feedback</b>: nothing new, nothing open"]


def test_unknown_categories_are_ignored():
    data = numbers(bug=(1, 0, 1))
    data["categories"]["spam"] = {"open": 99, "closed": 0, "received": 99}
    assert "spam" not in section(data).lower() and "99" not in section(data)


# ------------------------------------------------------------------ hostile and oversized values

def test_a_hostile_domain_is_escaped_and_a_long_one_is_shortened():
    text = section(numbers(bug=(1, 0, 1), top=[("<b>&evil</b>.example", 2), ("a" * 200 + ".example", 1)]))
    assert "<b>&evil" not in text and "&lt;b&gt;&amp;evil&lt;/b&gt;.example" in text
    assert "a" * 61 not in text and "\u2026" in text


MANY_FAILING = [{"web_domain_name": f"https://site{i}.example/", "last_status": "failed", "consecutive_failures": 9,
                 "failing_since": NOW.isoformat(), "last_error": "e" * 1000, "last_failed_at": None,
                 "last_resolved_at": None} for i in range(10)]
BIGGEST = numbers(bug=(999, 999, 999), website=(999, 999, 999), idea=(999, 999, 999), other=(999, 999, 999),
                  top=[("a" * 253, 999999)] * 3)


def test_the_biggest_feedback_section_alone_is_well_under_one_message():
    assert len(section(BIGGEST)) < 700


def test_a_digest_that_would_be_too_long_for_one_message_gets_the_one_line_feedback_form():
    """Ten sites failing at once already fill the digest; the feedback section then shrinks instead of the digest
    growing past Telegram's limit (send_admin sends one message, and a message that is too long is never delivered)."""
    text = digest(BIGGEST, MANY_FAILING)
    assert len(text) < 4096
    assert text.endswith("3996 open to review, 3996 received today (details in the feedback database)")
    assert "Top requested websites" not in text


def test_the_one_line_form_in_its_other_cases():
    assert admin.feedback_short_lines(None) == []
    assert admin.feedback_short_lines({"unreachable": True}) == admin.feedback_lines({"unreachable": True})
    assert admin.feedback_short_lines(numbers(bug=(0, 5, 0))) == ["", "\U0001F4AC <b>Feedback</b>: nothing new, nothing open"]


def test_the_short_form_is_not_used_when_the_digest_fits():
    assert "Top requested websites" in digest(BUSY)


def test_feedback_lines_do_not_mutate_their_input():
    data = numbers(bug=(1, 2, 3), top=[("x.example", 1)])
    snapshot = {"categories": {k: dict(v) for k, v in data["categories"].items()},
                "top_websites": [dict(t) for t in data["top_websites"]]}
    admin.feedback_lines(data)
    assert data == snapshot


# ------------------------------------------------------------------ the test environment

def test_the_feedback_database_is_switched_off_in_tests_unless_a_test_turns_it_on():
    """tests/conftest.py empties the variables, so a developer's real .env cannot make a test reach the real project."""
    assert feedback.database_configured() is False and feedback.ready() is False
    assert feedback.fetch_digest() is None
