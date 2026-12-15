"""Site expansion, phase 2: the database client and scheduling side of link tiers and the fallback streak.

The SQL itself (migration 006) is tested in docs/migrations/006_site_expansion_tests.sql; these tests cover what
the Python code sends to it and reads back:
  * insert_queue_records / build_queue_records   every queue record carries link_tier, 1 when nothing says otherwise
  * record_site_result                           p_fallback is sent only when the run reports a flag
"""

from datetime import datetime, timezone

import pytest

from src import database, scheduling
from tests.test_scraper_database import FakeSupabase

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(database.time, "sleep", lambda seconds: None)

    def install(*responses):
        client = FakeSupabase(responses)
        monkeypatch.setattr(database, "supabase", client)
        return client
    return install


# ------------------------------------------------------------------ queue records

def row(novel_id="n1", **extra):
    base = {"id": novel_id, "latest_chap": 7.0, "chapter_url": f"https://x/{novel_id}/7", "web_id": "w1",
            "access_state": "free", "unlock_at": None}
    base.update(extra)
    return base


def who(novel_id="n1", user_id="u1"):
    return {"novel_id": novel_id, "user_id": user_id, "alert_timing": None, "telegram_user_id": 1}


def test_a_row_without_a_tier_is_queued_as_tier_one():
    [record] = scheduling.build_queue_records([row()], [who()], {}, NOW)
    assert record["link_tier"] == 1


@pytest.mark.parametrize("tier", [1, 2, 3])
def test_the_rows_tier_is_copied_to_every_recipients_record(tier):
    records = scheduling.build_queue_records([row(link_tier=tier)], [who(user_id="u1"), who(user_id="u2")], {}, NOW)
    assert [r["link_tier"] for r in records] == [tier, tier]


def test_records_of_different_tiers_still_share_exactly_the_same_keys():
    records = scheduling.build_queue_records(
        [row("n1", link_tier=1), row("n2", link_tier=2), row("n3")], [who("n1"), who("n2"), who("n3")], {}, NOW)
    assert len({frozenset(r) for r in records}) == 1 and "link_tier" in records[0]
    assert [r["link_tier"] for r in records] == [1, 2, 1]


def test_the_database_record_keys_include_link_tier():
    assert "link_tier" in database.QUEUE_RECORD_KEYS


def test_a_queue_record_without_a_tier_is_written_as_tier_one(db):
    client = db([{"id": "p1"}])
    result = database.insert_queue_records([{"user_id": "u1", "novel_id": "n1", "chapter": 7.0, "chapter_url": "https://x/7"}])
    assert result["inserted"] == 1
    args, _ = client.calls[0].first("upsert")
    batch = args[0][0]
    assert batch["link_tier"] == 1 and set(batch) == set(database.QUEUE_RECORD_KEYS)


def test_a_queue_record_keeps_its_tier_when_written(db):
    client = db([{"id": "p1"}])
    database.insert_queue_records([{"user_id": "u1", "novel_id": "n1", "chapter": 7.0, "chapter_url": "https://x/", "link_tier": 3}])
    args, _ = client.calls[0].first("upsert")
    assert args[0][0]["link_tier"] == 3


# ------------------------------------------------------------------ record_site_result

def test_no_flag_means_the_exact_three_argument_call_as_before(db):
    client = db([{"o_consecutive_failures": 0, "o_failure_alerted": False, "o_fallback_runs": 0}])
    database.record_site_result("w1", "ok")
    assert client.calls[0].params == {"p_web_id": "w1", "p_status": "ok", "p_error": None}


@pytest.mark.parametrize("flag", [True, False])
def test_a_reported_flag_is_sent_as_p_fallback(db, flag):
    client = db([{"o_consecutive_failures": 0, "o_failure_alerted": False, "o_fallback_runs": 2}])
    database.record_site_result("w1", "ok", None, fallback=flag)
    assert client.calls[0].params == {"p_web_id": "w1", "p_status": "ok", "p_error": None, "p_fallback": flag}


def test_the_streak_comes_back_in_the_result(db):
    db([{"o_consecutive_failures": 0, "o_failure_alerted": False, "o_fallback_runs": 3}])
    assert database.record_site_result("w1", "ok", None, fallback=True) == {
        "consecutive_failures": 0, "failure_alerted": False, "fallback_runs": 3}


def test_a_database_that_has_not_got_migration_006_yet_returns_no_streak_but_does_not_break(db):
    db([{"o_consecutive_failures": 1, "o_failure_alerted": False}])
    assert database.record_site_result("w1", "failed", "x")["fallback_runs"] is None


def test_a_flag_does_not_change_status_validation(db):
    db()
    with pytest.raises(ValueError):
        database.record_site_result("w1", "bogus", None, fallback=True)


def test_a_failing_call_with_a_flag_is_still_soft(db):
    db(RuntimeError("boom"), RuntimeError("boom"))
    assert database.record_site_result("w1", "ok", None, fallback=True) is None
