"""src/feedback.py (pure helpers, the database calls with a fake client, process_submit) and the /feedback handlers in
src/bot.py. No network: the feedback database is a small fake, and Telegram objects are fakes too, except the last
test, which pushes real Update objects through a real Application to check the handler groups and the timing."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from src import bot, feedback
from tests.test_bot import FakeDB, RULES, make_context, make_update, run

SALT = "x" * 32


@pytest.fixture(autouse=True)
def feedback_env(monkeypatch):
    """Every test starts with the feedback feature fully configured and no client created."""
    monkeypatch.setenv(feedback.URL_ENV, "https://feedback-project.supabase.co")
    monkeypatch.setenv(feedback.KEY_ENV, "dummy-feedback-key")
    monkeypatch.setenv(feedback.SALT_ENV, SALT)
    monkeypatch.setattr(feedback, "_client", None)


class FakeRpc:
    def __init__(self, data=None, error=None):
        self.data, self.error = data, error

    def execute(self):
        if self.error:
            raise self.error
        return SimpleNamespace(data=self.data)


class FakeFeedbackClient:
    """Stands in for the second Supabase client. answers: function name -> data (or an Exception to raise)."""

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.calls = []

    def rpc(self, name, params):
        self.calls.append((name, params))
        answer = self.answers.get(name)
        if isinstance(answer, Exception):
            return FakeRpc(error=answer)
        return FakeRpc(data=answer)


@pytest.fixture
def client(monkeypatch):
    fake = FakeFeedbackClient({"feedback_used_today": 0, "submit_feedback": "saved", "anonymize_user_feedback": 2})
    monkeypatch.setattr(feedback, "get_client", lambda: fake)
    return fake


# ------------------------------------------------------------------ configuration

def test_ready_needs_the_url_the_key_and_a_long_enough_salt(monkeypatch):
    assert feedback.ready() is True
    monkeypatch.setenv(feedback.SALT_ENV, "short")
    assert feedback.ready() is False and feedback.database_configured() is True
    monkeypatch.setenv(feedback.SALT_ENV, SALT)
    monkeypatch.setenv(feedback.URL_ENV, "  ")
    assert feedback.ready() is False and feedback.database_configured() is False


def test_a_missing_configuration_raises_a_feedback_error_not_a_crash(monkeypatch):
    monkeypatch.delenv(feedback.URL_ENV)
    with pytest.raises(feedback.FeedbackError):
        feedback.get_client()


# ------------------------------------------------------------------ the keyed hash

def test_the_hash_is_stable_per_id_and_differs_between_ids_and_salts():
    assert feedback.keyed_hash(7) == feedback.keyed_hash(7)
    assert feedback.keyed_hash(7) != feedback.keyed_hash(8)
    assert feedback.keyed_hash(7) != feedback.keyed_hash(7, secret="y" * 32)
    assert len(feedback.keyed_hash(7)) == 64


def test_the_hash_never_contains_the_id_and_never_uses_an_empty_salt(monkeypatch):
    assert "123456789" not in feedback.keyed_hash(123456789)
    monkeypatch.delenv(feedback.SALT_ENV)
    with pytest.raises(feedback.FeedbackError):
        feedback.keyed_hash(7)
    monkeypatch.setenv(feedback.SALT_ENV, "too short")
    with pytest.raises(feedback.FeedbackError):
        feedback.keyed_hash(7)


# ------------------------------------------------------------------ text checks

@pytest.mark.parametrize("text, expected", [
    (None, "empty"), ("", "empty"), ("   \n ", "empty"),
    ("a", None), ("x" * 1000, None), ("  " + "x" * 1000 + "  ", None), ("x" * 1001, "too_long"),
])
def test_check_text(text, expected):
    assert feedback.check_text(text) == expected


def test_the_stored_text_is_stripped():
    assert feedback.clean_text("  hello \n") == "hello"


# ------------------------------------------------------------------ links and domains

@pytest.mark.parametrize("text, expected", [
    ("please add https://example.com/x", "https://example.com/x"),
    ("see (https://example.com/page).", "https://example.com/page"),
    ("two links http://a.example/1 and https://b.example/2", "http://a.example/1"),
    ("HTTPS://Example.COM", "HTTPS://Example.COM"),
    ("no link here, only example.com", None),
    ("ftp://example.com", None),
    ("", None), (None, None),
])
def test_extract_first_url(text, expected):
    assert feedback.extract_first_url(text) == expected


@pytest.mark.parametrize("url, expected", [
    ("https://www.Example.com/path?q=1", "example.com"),
    ("http://example.com:8080/", "example.com"),
    ("https://example.com./", "example.com"),
    ("https://user:pw@sub.example.co.uk/x", "sub.example.co.uk"),
    ("https://xn--bcher-kva.example/", "xn--bcher-kva.example"),
    ("https://localhost/", None),
    ("https://127.0.0.1/", None),
    ("https://[::1]/", None),
    ("https://nodot/", None),
    ("https://exa mple.com/", None),
    ("https://example.c/", None),
    ("https://example.123/", None),
    ("https:///path", None),
    ("https://" + "a" * 64 + ".example/", None),
])
def test_normalize_domain(url, expected):
    assert feedback.normalize_domain(url) == expected


def test_a_port_that_is_out_of_range_does_not_raise():
    assert feedback.normalize_domain("https://example.com:99999999/") in (None, "example.com")


def test_supported_domains_come_from_the_parse_rules_without_www():
    domains = feedback.supported_domains(RULES)
    assert {"asurascans.com", "hivetoons.org", "vortexscans.org", "kunmanga.online", "mgeko.cc"} <= domains
    assert not any(d.startswith("www.") for d in domains)
    assert "api.mangadex.org" not in domains                 # the MangaDex entry has no base_url or link patterns


def test_check_website_request_outcomes():
    ok = feedback.check_website_request("Please add https://newsite.example/series", RULES)
    assert ok == ("ok", {"domain": "newsite.example", "url": "https://newsite.example/series"})
    assert feedback.check_website_request("add this site please", RULES) == ("no_link", {})
    assert feedback.check_website_request("https://localhost/x", RULES) == ("bad_link", {})
    assert feedback.check_website_request("https://www.asurascans.com/x", RULES) == (
        "already_supported", {"domain": "asurascans.com"})


# ------------------------------------------------------------------ the waiting state

def test_the_waiting_state_expires_after_ten_minutes():
    state = feedback.start_wait("bug", now=1000.0)
    assert state == {"category": "bug", "expires": 1000.0 + 600}
    assert feedback.wait_expired(state, now=1599.9) is False
    assert feedback.wait_expired(state, now=1600.0) is True


def test_every_button_code_maps_to_a_category_and_every_category_has_a_prompt_and_a_label():
    assert set(feedback.CATEGORY_CODES.values()) == {"bug", "idea", "request_website", "other"}
    for category in feedback.CATEGORIES:
        assert f"feedback_prompt_{category}" in bot.MESSAGES
        assert category in bot.FEEDBACK_LABELS


# ------------------------------------------------------------------ the database calls

def test_used_today_returns_a_number_and_retries_a_read_once(monkeypatch, client):
    client.answers["feedback_used_today"] = 2
    assert feedback.used_today(7) == 2
    assert client.calls == [("feedback_used_today", {"p_telegram_id": 7})]

    monkeypatch.setattr(feedback.time, "sleep", lambda seconds: None)
    outcomes = iter([RuntimeError("blip"), 1])

    class Flaky(FakeFeedbackClient):
        def rpc(self, name, params):
            result = next(outcomes)
            return FakeRpc(error=result) if isinstance(result, Exception) else FakeRpc(data=result)

    monkeypatch.setattr(feedback, "get_client", lambda: Flaky())
    assert feedback.used_today(7) == 1


def test_a_failing_read_raises_a_feedback_error(monkeypatch, client):
    monkeypatch.setattr(feedback.time, "sleep", lambda seconds: None)
    client.answers["feedback_used_today"] = RuntimeError("boom")
    with pytest.raises(feedback.FeedbackError):
        feedback.used_today(7)
    assert len(client.calls) == 2                            # tried twice


def test_an_unexpected_answer_raises_a_feedback_error(client):
    client.answers["feedback_used_today"] = "lots"
    with pytest.raises(feedback.FeedbackError):
        feedback.used_today(7)
    client.answers["submit_feedback"] = "banana"
    with pytest.raises(feedback.FeedbackError):
        feedback.submit(7, "bug", "text")


def test_submit_sends_the_hash_and_the_cap_but_never_repeats_a_write(client):
    client.answers["submit_feedback"] = RuntimeError("timeout")
    with pytest.raises(feedback.FeedbackError):
        feedback.submit(7, "bug", "it broke")
    assert [name for name, _ in client.calls] == ["submit_feedback"]          # one attempt only

    client.answers["submit_feedback"] = "saved"
    client.calls.clear()
    assert feedback.submit(7, "request_website", "https://new.example", "new.example", "https://new.example") == "saved"
    name, params = client.calls[0]
    assert params == {
        "p_telegram_id": 7, "p_user_hash": feedback.keyed_hash(7), "p_category": "request_website",
        "p_message": "https://new.example", "p_website_domain": "new.example",
        "p_website_url": "https://new.example", "p_daily_cap": 3,
    }
    assert len(params["p_user_hash"]) == 64


def test_anonymize_returns_the_row_count(client):
    assert feedback.anonymize(7) == 2
    assert client.calls == [("anonymize_user_feedback", {"p_telegram_id": 7})]


# ------------------------------------------------------------------ the digest read (used by the scraper)

DIGEST = {"categories": {"bug": {"open": 1, "closed": 0, "received": 1}}, "top_websites": []}


def test_fetch_digest_is_none_when_the_feedback_database_is_not_configured(client, monkeypatch):
    monkeypatch.setenv(feedback.URL_ENV, "")
    assert feedback.fetch_digest() is None
    assert client.calls == []


def test_fetch_digest_asks_for_the_time_since_the_last_digest(client):
    client.answers["feedback_digest"] = DIGEST
    since = datetime(2026, 12, 9, 18, 5, tzinfo=timezone.utc)
    assert feedback.fetch_digest(since) == DIGEST
    assert client.calls == [("feedback_digest", {"p_since": "2026-12-09T18:05:00+00:00"})]


def test_fetch_digest_without_a_time_lets_the_database_use_its_default_window(client):
    client.answers["feedback_digest"] = DIGEST
    feedback.fetch_digest(None)
    assert client.calls == [("feedback_digest", {})]


def test_fetch_digest_works_without_the_salt_because_the_scraper_never_has_it(client, monkeypatch):
    monkeypatch.delenv(feedback.SALT_ENV)
    client.answers["feedback_digest"] = DIGEST
    assert feedback.fetch_digest() == DIGEST


def test_fetch_digest_reports_unreachable_instead_of_raising_and_tries_twice(client, monkeypatch, capsys):
    monkeypatch.setattr(feedback.time, "sleep", lambda seconds: None)
    client.answers["feedback_digest"] = RuntimeError("paused project")
    assert feedback.fetch_digest() == {"unreachable": True}
    assert len(client.calls) == 2
    assert "digest numbers are unavailable" in capsys.readouterr().out


@pytest.mark.parametrize("answer", [None, "text", [], {"categories": None}, {"top_websites": []}])
def test_fetch_digest_treats_an_unexpected_answer_as_unreachable(client, answer):
    client.answers["feedback_digest"] = answer
    assert feedback.fetch_digest() == {"unreachable": True}


# ------------------------------------------------------------------ process_submit

def test_process_submit_checks_the_text_before_touching_the_database(client):
    assert feedback.process_submit(7, "bug", "   ", RULES) == feedback.Outcome(False, "empty", {})
    long = feedback.process_submit(7, "bug", "x" * 1240, RULES)
    assert long == feedback.Outcome(False, "too_long", {"length": 1240, "limit": 1000})
    assert client.calls == []


def test_process_submit_checks_the_website_before_touching_the_database(client):
    assert feedback.process_submit(7, "request_website", "add a site", RULES).reason == "no_link"
    assert feedback.process_submit(7, "request_website", "https://127.0.0.1", RULES).reason == "bad_link"
    outcome = feedback.process_submit(7, "request_website", "https://asurascans.com/x", RULES)
    assert outcome.reason == "already_supported" and outcome.values == {"domain": "asurascans.com"} and not outcome.done
    assert client.calls == []


def test_a_bug_with_a_link_in_it_is_stored_without_website_fields(client):
    outcome = feedback.process_submit(7, "bug", "crash on https://example.com/page", RULES)
    assert outcome == feedback.Outcome(True, "saved", {})
    params = client.calls[0][1]
    assert params["p_website_domain"] is None and params["p_website_url"] is None


def test_a_website_request_sends_the_normalized_domain_and_the_first_link(client):
    outcome = feedback.process_submit(7, "request_website", "  please add https://www.NewSite.example/a/b, thanks  ", RULES)
    assert outcome.reason == "saved"
    params = client.calls[0][1]
    assert params["p_website_domain"] == "newsite.example"
    assert params["p_website_url"] == "https://www.NewSite.example/a/b"
    assert params["p_message"] == "please add https://www.NewSite.example/a/b, thanks"


def test_process_submit_reports_the_cap_a_failed_save_and_a_missing_configuration(client, monkeypatch):
    client.answers["submit_feedback"] = "limit_reached"
    assert feedback.process_submit(7, "idea", "hi", RULES) == feedback.Outcome(True, "limit_reached", {"cap": 3})

    client.answers["submit_feedback"] = RuntimeError("down")
    outcome = feedback.process_submit(7, "idea", "hi", RULES)
    assert outcome == feedback.Outcome(False, "save_failed", {})                  # the person may send it again

    monkeypatch.delenv(feedback.SALT_ENV)
    assert feedback.process_submit(7, "idea", "hi", RULES) == feedback.Outcome(True, "unavailable", {})


# ------------------------------------------------------------------ the bot handlers

@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(bot, "database", fake)
    return fake


@pytest.fixture
def clock(monkeypatch):
    """A clock the test moves by hand."""
    now = {"t": 1000.0}
    monkeypatch.setattr(feedback, "clock", lambda: now["t"])
    return now


def texts(message):
    return [text for text, _ in message.replies]


def button_data(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def test_the_menu_lists_the_categories_in_the_agreed_order_then_cancel(db, client):
    update = make_update()
    run(bot.cmd_feedback(update, make_context()))
    text, markup = update.effective_message.replies[0]
    assert "3 a day" in text and "00:00 UTC" in text
    assert button_data(markup) == ["fb:b", "fb:i", "fb:w", "fb:o", "fb:x"]
    labels = [button.text for row in markup.inline_keyboard for button in row]
    assert labels == ["Bug", "Idea", "Request a website", "Other", "Cancel"]


def test_feedback_needs_an_account_first(db, client):
    db.user = None
    update = make_update()
    run(bot.cmd_feedback(update, make_context()))
    assert texts(update.effective_message) == [bot.MESSAGES["need_start"]]
    assert client.calls == []


def test_feedback_says_so_when_it_is_not_configured_or_the_database_is_down(db, client, monkeypatch):
    client.answers["feedback_used_today"] = RuntimeError("down")
    monkeypatch.setattr(feedback.time, "sleep", lambda seconds: None)
    update = make_update()
    run(bot.cmd_feedback(update, make_context()))
    assert texts(update.effective_message) == [bot.MESSAGES["feedback_unavailable"]]

    monkeypatch.delenv(feedback.SALT_ENV)
    update = make_update()
    run(bot.cmd_feedback(update, make_context()))
    assert texts(update.effective_message) == [bot.MESSAGES["feedback_unavailable"]]


def test_a_person_at_the_cap_is_told_and_gets_no_menu(db, client):
    client.answers["feedback_used_today"] = 3
    update = make_update()
    run(bot.cmd_feedback(update, make_context()))
    text, markup = update.effective_message.replies[0]
    assert "3 feedbacks today" in text and "00:00 UTC" in text and markup is None


def test_opening_feedback_drops_a_half_finished_add(db, client):
    context = make_context(user_data={"awaiting_link": True})
    run(bot.cmd_feedback(make_update(), context))
    assert "awaiting_link" not in context.user_data


def test_picking_a_category_starts_the_wait_and_prompts(db, client, clock):
    context = make_context(user_data={"awaiting_link": True})
    update = make_update(callback_data="fb:b")
    run(bot.on_callback(update, context))
    assert context.user_data["awaiting_feedback"] == {"category": "bug", "expires": 1600.0}
    assert "awaiting_link" not in context.user_data
    text, markup = update.callback_query.edits[0]
    assert "Describe the bug" in text and "1000" in text
    assert button_data(markup) == ["fb:x"]


def test_the_website_prompt_asks_for_the_link(db, client, clock):
    update = make_update(callback_data="fb:w")
    run(bot.on_callback(update, make_context()))
    assert "https://" in update.callback_query.edits[0][0]


def test_the_cap_is_checked_again_when_a_category_is_tapped(db, client, clock):
    client.answers["feedback_used_today"] = 3
    context = make_context()
    update = make_update(callback_data="fb:i")
    run(bot.on_callback(update, context))
    assert "awaiting_feedback" not in context.user_data
    assert "3 feedbacks today" in update.callback_query.edits[0][0]


def test_an_unknown_button_code_and_the_cancel_button(db, client, clock):
    context = make_context(user_data={"awaiting_feedback": feedback.start_wait("bug")})
    update = make_update(callback_data="fb:zzz")
    run(bot.on_callback(update, context))
    assert update.callback_query.edits[0][0] == bot.MESSAGES["not_found"]

    update = make_update(callback_data="fb:x")
    run(bot.on_callback(update, context))
    assert "awaiting_feedback" not in context.user_data
    assert update.callback_query.edits[0][0] == bot.MESSAGES["cancelled"]


def test_text_while_waiting_is_stored_and_ends_the_wait(db, client, clock):
    context = make_context(user_data={"awaiting_feedback": feedback.start_wait("idea")})
    update = make_update("please add dark mode")
    run(bot.on_text(update, context))
    assert texts(update.effective_message) == [bot.MESSAGES["feedback_saved"]]
    assert "awaiting_feedback" not in context.user_data
    assert client.calls[-1][1]["p_category"] == "idea"
    assert client.calls[-1][1]["p_message"] == "please add dark mode"


def test_an_empty_or_too_long_text_keeps_the_wait_and_restarts_the_ten_minutes(db, client, clock):
    context = make_context(user_data={"awaiting_feedback": feedback.start_wait("bug")})
    clock["t"] = 1500.0
    update = make_update("x" * 1240)
    run(bot.on_text(update, context))
    assert "1240 characters" in texts(update.effective_message)[0] and "1000" in texts(update.effective_message)[0]
    assert context.user_data["awaiting_feedback"] == {"category": "bug", "expires": 2100.0}    # restarted at 1500
    assert client.calls == []                                                              # nothing stored


def test_a_failed_save_keeps_the_wait_so_the_person_can_resend(db, client, clock):
    client.answers["submit_feedback"] = RuntimeError("down")
    context = make_context(user_data={"awaiting_feedback": feedback.start_wait("bug")})
    update = make_update("it broke")
    run(bot.on_text(update, context))
    assert texts(update.effective_message) == [bot.MESSAGES["feedback_save_failed"]]
    assert context.user_data["awaiting_feedback"]["category"] == "bug"


def test_the_cap_reached_during_the_wait_ends_it(db, client, clock):
    client.answers["submit_feedback"] = "limit_reached"
    context = make_context(user_data={"awaiting_feedback": feedback.start_wait("bug")})
    update = make_update("one more")
    run(bot.on_text(update, context))
    assert "3 feedbacks today" in texts(update.effective_message)[0]
    assert "awaiting_feedback" not in context.user_data


def test_a_website_request_without_a_link_keeps_waiting(db, client, clock):
    context = make_context(user_data={"awaiting_feedback": feedback.start_wait("request_website")})
    update = make_update("please add that big site")
    run(bot.on_text(update, context))
    assert texts(update.effective_message) == [bot.MESSAGES["feedback_no_link"]]
    assert "awaiting_feedback" in context.user_data and client.calls == []


def test_an_already_supported_site_is_not_stored(db, client, clock):
    context = make_context(user_data={"awaiting_feedback": feedback.start_wait("request_website")})
    update = make_update("https://www.hivetoons.org/series/x")
    run(bot.on_text(update, context))
    assert "hivetoons.org is already supported" in texts(update.effective_message)[0]
    assert client.calls == [] and "awaiting_feedback" in context.user_data


def test_text_after_the_ten_minutes_is_not_stored(db, client, clock):
    context = make_context(user_data={"awaiting_feedback": feedback.start_wait("bug")})
    clock["t"] = 1000.0 + 601
    update = make_update("too late")
    run(bot.on_text(update, context))
    assert texts(update.effective_message) == [bot.MESSAGES["feedback_expired"]]
    assert "awaiting_feedback" not in context.user_data and client.calls == []


def test_text_from_a_person_whose_account_is_gone_is_not_stored(db, client, clock):
    db.user = None
    context = make_context(user_data={"awaiting_feedback": feedback.start_wait("bug")})
    update = make_update("hello")
    run(bot.on_text(update, context))
    assert texts(update.effective_message) == [bot.MESSAGES["need_start"]]
    assert "awaiting_feedback" not in context.user_data and client.calls == []


def test_plain_text_with_no_wait_still_gets_the_add_hint(db, client):
    update = make_update("hello")
    run(bot.on_text(update, make_context()))
    assert texts(update.effective_message) == [bot.MESSAGES["add_usage_hint"]]


def test_cancel_ends_a_feedback_in_progress(db, client, clock):
    context = make_context(user_data={"awaiting_feedback": feedback.start_wait("bug")})
    update = make_update()
    run(bot.cmd_cancel(update, context))
    assert texts(update.effective_message) == [bot.MESSAGES["cancelled"]]
    assert "awaiting_feedback" not in context.user_data


def test_cancel_with_nothing_pending_is_unchanged(db, client):
    update = make_update()
    run(bot.cmd_cancel(update, make_context()))
    assert texts(update.effective_message) == [bot.MESSAGES["nothing_to_cancel"]]


def test_deleting_an_account_removes_the_telegram_id_from_feedback(db, client):
    query_update = make_update(callback_data="stop:deleteyes")
    run(bot.on_callback(query_update, make_context()))
    assert ("delete_user_account", ("user-1",)) in db.calls
    assert ("anonymize_user_feedback", {"p_telegram_id": 7}) in client.calls
    assert query_update.callback_query.edits[0][0] == bot.MESSAGES["stop_deleted"]


def test_a_failing_anonymize_never_blocks_the_deletion_message(db, client, monkeypatch):
    monkeypatch.setattr(feedback.time, "sleep", lambda seconds: None)
    client.answers["anonymize_user_feedback"] = RuntimeError("down")
    query_update = make_update(callback_data="stop:deleteyes")
    run(bot.on_callback(query_update, make_context()))
    assert query_update.callback_query.edits[0][0] == bot.MESSAGES["stop_deleted"]


def test_deleting_an_account_without_feedback_configured_skips_it(db, client, monkeypatch):
    monkeypatch.delenv(feedback.URL_ENV)
    query_update = make_update(callback_data="stop:deleteyes")
    run(bot.on_callback(query_update, make_context()))
    assert client.calls == []
    assert query_update.callback_query.edits[0][0] == bot.MESSAGES["stop_deleted"]


def test_the_menu_and_help_and_privacy_note_mention_feedback():
    assert "feedback" in {name for name, _ in bot.BOT_COMMANDS}
    assert bot.BOT_COMMANDS[-1][0] == "cancel"
    assert "/feedback" in bot.MESSAGES["help"]
    note = bot.privacy_note()
    assert "/feedback" in note and "not your Telegram id" in note and "00:00 UTC" in note
    assert "do not store your name" in note and len(note) < 1000


# ------------------------------------------------------------------ real updates through a real Application

def test_real_updates_end_a_feedback_wait_on_any_command_and_leave_no_entry_behind(monkeypatch, db, client, clock):
    """Handler groups and ordering with real telegram.Update objects: /feedback keeps its own wait, any other command
    ends it, /add still sets its own state afterwards, and a person who is not waiting gets no user_data entry."""
    from telegram import Message, Update, User

    replies = []

    async def fake_reply(self, text, *args, **kwargs):
        replies.append(text)

    monkeypatch.setattr(Message, "reply_text", fake_reply)
    application = bot.build_application("123:ABCdef", RULES)
    # initialize() would call Telegram (getMe); the handlers do not need it
    monkeypatch.setattr(type(application), "_check_initialized", lambda self: None)
    application.bot_data["admin_ids"] = frozenset()
    application.bot_data["banned"] = None                          # no banned-id cache: the fake database has none
    tg_bot = application.bot
    tg_bot._bot_user = User(id=123, first_name="ScrollPing", is_bot=True, username="ScrollPingBot")   # what getMe returns
    counter = iter(range(1, 1000))

    def update_for(text):
        n = next(counter)
        entities = []
        if text.startswith("/"):
            entities = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
        return Update.de_json({
            "update_id": n,
            "message": {"message_id": n, "date": 1700000000 + n, "text": text, "entities": entities,
                        "chat": {"id": 7, "type": "private"}, "from": {"id": 7, "is_bot": False, "first_name": "H"}},
        }, tg_bot)

    async def scenario():
        # the wait is set the way a category button would set it
        application.user_data[7]["awaiting_feedback"] = feedback.start_wait("bug")
        await application.process_update(update_for("/list"))          # any command ends the wait
        assert "awaiting_feedback" not in application.user_data.get(7, {})

        application.user_data[7]["awaiting_feedback"] = feedback.start_wait("bug")
        await application.process_update(update_for("/feedback"))      # /feedback starts over: menu, no wait yet
        assert "awaiting_feedback" not in application.user_data.get(7, {})
        assert replies[-1].startswith("\U0001F4AC")

        application.user_data[7]["awaiting_feedback"] = feedback.start_wait("idea")
        await application.process_update(update_for("/add"))           # /add sets its own wait and keeps it
        assert application.user_data[7].get("awaiting_link") is True
        assert "awaiting_feedback" not in application.user_data[7]

        application.user_data[7].clear()
        application.user_data[7]["awaiting_feedback"] = feedback.start_wait("idea")
        await application.process_update(update_for("hello feedback text"))     # plain text while waiting is stored
        assert replies[-1] == bot.MESSAGES["feedback_saved"]
        assert client.calls[-1][1]["p_category"] == "idea"

        await application.process_update(update_for("/list"))
        assert 7 not in application.user_data or not application.user_data[7]   # nothing left behind for this person

        await application.process_update(update_for("/list"))          # someone who never waited: no entry created
        stranger = Update.de_json({
            "update_id": 9999, "message": {
                "message_id": 9999, "date": 1700009999, "text": "/list",
                "entities": [{"type": "bot_command", "offset": 0, "length": 5}],
                "chat": {"id": 8, "type": "private"}, "from": {"id": 8, "is_bot": False, "first_name": "S"}}}, tg_bot)
        await application.process_update(stranger)
        assert 8 not in application.user_data or not application.user_data[8]

    asyncio.run(scenario())
