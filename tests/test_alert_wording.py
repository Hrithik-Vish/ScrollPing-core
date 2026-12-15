"""Alert wording by link kind and site (message pass, phase M1): the tag a line carries when its link fell below the
site's usual kind, "new chapter" for a site without chapter numbers, the order of number, lock badge and tag, the
plain-text fallback built from the same pieces, sorting, and the real rules file. No network."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from telegram.error import BadRequest

from src import parsing
from src import telegramMessenger as tm

NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
RULES = json.loads((Path(__file__).resolve().parent.parent / "site_parse_rules.json").read_text(encoding="utf-8"))
ASURA = "https://asurascans.com/"
MANHUA = "https://manhuaplus.top/"
COMIX = "https://comix.li/"
TAPPY = "https://www.tappytoon.com/"
PLAIN = "https://plain.example/"


@pytest.fixture(autouse=True)
def instant(monkeypatch):
    async def fake_sleep(seconds):
        return None

    monkeypatch.setattr(tm.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(tm, "_now", lambda: 0.0)


def row(i, domain, title, chapter, tier=None, url=None, **extra):
    data = {
        "notification_id": f"q{i}", "novel_name": f"novel-{i}", "display_title": title, "web_domain_name": domain,
        "chapter": float(chapter), "chapter_url": url or f"https://example.com/{i}", "access_state": "free",
        "unlock_at": None,
    }
    if tier is not None:
        data["link_tier"] = tier
    data.update(extra)
    return data


def rules_with(tier=None):
    site = {"display_name": "Plain Site"}
    if tier is not None:
        site["link_tier"] = tier
    return {PLAIN: site}


# ---------------------------------------------------------------- the tag

@pytest.mark.parametrize("site_tier, row_tier, tag", [
    (None, None, ""),                     # a plain site, a row from before link tiers
    (None, 1, ""),
    (None, 2, " \u00B7 title page"),
    (None, 3, " \u00B7 site home"),
    (1, 1, ""),
    (1, 2, " \u00B7 title page"),
    (1, 3, " \u00B7 site home"),
    (2, 1, ""),                           # a better link than usual needs no tag
    (2, 2, ""),                           # the usual kind needs no tag (the /add message explains it once)
    (2, 3, " \u00B7 site home"),
    (3, 1, ""),
    (3, 2, ""),
    (3, 3, ""),
])
def test_a_line_is_tagged_only_when_its_link_is_below_the_sites_usual_kind(site_tier, row_tier, tag):
    line = tm._format_line(row(1, PLAIN, "Solo Farming", 88, tier=row_tier), NOW, rules_with(site_tier))
    assert line.endswith(f"Ch. 88{tag}")
    assert tm._plain_text(row(1, PLAIN, "Solo Farming", 88, tier=row_tier), NOW, rules_with(site_tier)).split("\n")[0].endswith(f"Ch. 88{tag}")


@pytest.mark.parametrize("bad", ["2", 2.0, True, 0, 4, -1, None, [2]])
def test_an_unreadable_row_tier_counts_as_the_direct_link_and_adds_no_tag(bad):
    r = row(1, PLAIN, "T", 5)
    r["link_tier"] = bad
    assert tm._format_line(r, NOW, rules_with(None)).endswith("Ch. 5")


@pytest.mark.parametrize("bad", ["2", 2.0, True, 0, 4, None])
def test_an_unreadable_site_tier_counts_as_1(bad):
    rules = {PLAIN: {"display_name": "P", "link_tier": bad}}
    assert tm._format_line(row(1, PLAIN, "T", 5, tier=2), NOW, rules).endswith("Ch. 5 \u00B7 title page")


def test_a_site_missing_from_the_rules_is_worded_like_a_plain_site():
    assert tm._format_line(row(1, "https://unknown.example/", "T", 5, tier=2), NOW, {}).endswith("Ch. 5 \u00B7 title page")
    assert tm._format_line(row(1, "https://unknown.example/", "T", 5), NOW, None).endswith("Ch. 5")


def test_the_lock_badge_comes_before_the_tag():
    locked = row(1, PLAIN, "T", 5, tier=2, access_state="locked", unlock_at=(NOW + timedelta(hours=5)).isoformat())
    assert tm._format_line(locked, NOW, rules_with(None)).endswith("Ch. 5 \U0001F512 free in ~5h \u00B7 title page")
    assert tm._plain_text(locked, NOW, rules_with(None)).startswith("T \u2014 Ch. 5 \U0001F512 free in ~5h \u00B7 title page\n")


# ---------------------------------------------------------------- a site without chapter numbers

def test_a_site_without_chapter_numbers_says_new_chapter_and_never_shows_its_count():
    r = row(1, TAPPY, "Tower of God", 37, tier=2)
    line = tm._format_line(r, NOW, RULES)
    assert line.endswith("\u2014 new chapter") and "37" not in line and "Ch." not in line
    plain = tm._plain_text(r, NOW, RULES)
    assert plain == "Tower of God \u2014 new chapter\nhttps://example.com/1"


def test_show_chapter_number_true_or_missing_keeps_the_number():
    for flag in (True, None):
        site = {"display_name": "S"} if flag is None else {"display_name": "S", "show_chapter_number": flag}
        assert tm._format_line(row(1, PLAIN, "T", 9), NOW, {PLAIN: site}).endswith("Ch. 9")


def test_the_lock_badge_still_follows_the_new_chapter_label():
    locked = row(1, TAPPY, "T", 3, access_state="locked", unlock_at=None)
    assert tm._format_line(locked, NOW, RULES).endswith("\u2014 new chapter \U0001F512 early access")


# ---------------------------------------------------------------- the html line and the plain line say the same

@pytest.mark.parametrize("r, rules", [
    (row(1, ASURA, "Killer Pietro", 156, tier=1), RULES),
    (row(2, MANHUA, "Solo Farming", 88, tier=2), RULES),
    (row(3, COMIX, "Lookism", 631, tier=2), RULES),
    (row(4, TAPPY, "Tom & <Jerry> \"Special\"", 12, tier=2), RULES),
    (row(5, PLAIN, "Odd \u00E9 title", 12.5, tier=3), rules_with(None)),
    (row(6, ASURA, "Locked", 7, tier=2, access_state="locked", unlock_at=(NOW + timedelta(hours=30)).isoformat()), RULES),
])
def test_the_plain_text_fallback_says_exactly_what_the_html_line_says(r, rules):
    html_line = tm._strip_tags(tm._format_line(r, NOW, rules))
    plain_first_line = tm._plain_text(r, NOW, rules).split("\n")[0]
    assert html_line == "\u2022 " + plain_first_line


def test_a_row_refused_as_html_falls_back_to_plain_text_with_the_tag_and_the_label(monkeypatch):
    class FakeBot:
        def __init__(self, script):
            self.script, self.calls = list(script), []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get_me(self):
            return None

        async def send_message(self, **kwargs):
            self.calls.append(kwargs)
            outcome = self.script.pop(0) if self.script else None
            if isinstance(outcome, Exception):
                raise outcome

    class Delivery:
        def __init__(self):
            self.acked, self.dead = [], []

        def ack_sent(self, ids):
            self.acked.append(list(ids))

        def mark_dead(self, ids, text):
            self.dead.append(list(ids))

        def release(self, ids, text):
            raise AssertionError("nothing should be released")

        def blocked(self, chat_id, ids):
            raise AssertionError("nobody blocked")

    monkeypatch.setattr(tm, "load_dotenv", lambda: None)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:fake")
    # the chunk is refused; row 1 is refused as HTML and sent as plain text; row 2 is refused as HTML and sent as plain text
    bot = FakeBot([BadRequest("x"), BadRequest("x"), None, BadRequest("x"), None])
    monkeypatch.setattr(tm, "Bot", lambda token: bot)
    rows = [row(1, MANHUA, "Solo Farming", 88, tier=2, url="https://manhuaplus.top/manga/solo-farming"),
            row(2, TAPPY, "Tower of God", 37, tier=2, url="https://www.tappytoon.com/en/book/tog")]
    delivery = Delivery()
    summary = tm.send_all({111: rows}, delivery, rules=RULES, now=NOW)
    plain = [c for c in bot.calls if "parse_mode" not in c]
    assert [c["text"] for c in plain] == [
        "Solo Farming \u2014 Ch. 88 \u00B7 title page\nhttps://manhuaplus.top/manga/solo-farming",
        "Tower of God \u2014 new chapter\nhttps://www.tappytoon.com/en/book/tog",
    ]
    assert summary["sent"] == 2 and delivery.dead == []


# ---------------------------------------------------------------- the whole message (the approved layout)

def test_the_approved_layout_with_every_kind_of_line():
    unlock = (NOW + timedelta(hours=5)).isoformat()
    rows = [
        row(1, ASURA, "Killer Pietro", 156, tier=1, url="https://asurascans.com/comics/killer-pietro/chapter/156",
            access_state="locked", unlock_at=unlock),
        row(2, MANHUA, "Omniscient Reader", 541.1, tier=1, url="https://manhuaplus.top/manga/or/chapter-541-1"),
        row(3, MANHUA, "Solo Farming", 88, tier=2, url="https://manhuaplus.top/manga/solo-farming"),
        row(4, COMIX, "Lookism", 631, tier=2, url="https://comix.li/title/abc-lookism"),
        row(5, TAPPY, "Tower of God", 37, tier=2, url="https://www.tappytoon.com/en/book/tog"),
    ]
    [chunk] = tm.build_message(rows, RULES, NOW)
    assert chunk["text"] == (
        "<b>\U0001F514 New chapters</b>\n"
        "\n"
        "<b>Asura Scans</b>\n"
        '\u2022 <a href="https://asurascans.com/comics/killer-pietro/chapter/156">Killer Pietro</a> \u2014 Ch. 156 \U0001F512 free in ~5h\n'
        "\n"
        "<b>Comix</b>\n"
        '\u2022 <a href="https://comix.li/title/abc-lookism">Lookism</a> \u2014 Ch. 631\n'
        "\n"
        "<b>Manhuaplus</b>\n"
        '\u2022 <a href="https://manhuaplus.top/manga/or/chapter-541-1">Omniscient Reader</a> \u2014 Ch. 541.1\n'
        '\u2022 <a href="https://manhuaplus.top/manga/solo-farming">Solo Farming</a> \u2014 Ch. 88 \u00B7 title page\n'
        "\n"
        "<b>Tappytoon</b>\n"
        '\u2022 <a href="https://www.tappytoon.com/en/book/tog">Tower of God</a> \u2014 new chapter'
    )
    assert chunk["row_ids"] == ["q1", "q4", "q2", "q3", "q5"]


def test_the_header_uses_the_bell():
    assert tm.HEADER == "\U0001F514 New chapters"


# ---------------------------------------------------------------- sorting

def test_a_site_with_numbers_sorts_by_title_then_chapter():
    rows = [row(1, PLAIN, "B", 2), row(2, PLAIN, "A", 9), row(3, PLAIN, "A", 3)]
    ordered = sorted(rows, key=lambda r: tm._sort_key(r, rules_with(None)))
    assert [(r["display_title"], r["chapter"]) for r in ordered] == [("A", 3.0), ("A", 9.0), ("B", 2.0)]


def test_a_site_without_numbers_sorts_on_the_title_alone():
    rules = {PLAIN: {"display_name": "P", "show_chapter_number": False}}
    rows = [row(1, PLAIN, "A", 90), row(2, PLAIN, "B", 1), row(3, PLAIN, "A", 5)]
    ordered = sorted(rows, key=lambda r: tm._sort_key(r, rules))
    assert [r["notification_id"] for r in ordered] == ["q1", "q3", "q2"]       # the two A rows keep their order
    assert tm._sort_key(rows[0], rules) == ("a", 0.0)


def test_the_sort_key_still_works_without_rules_and_with_a_junk_chapter():
    r = row(1, PLAIN, "A", 1)
    r["chapter"] = "junk"
    assert tm._sort_key(r) == ("a", 0.0)


# ---------------------------------------------------------------- the real rules file

def test_the_rules_file_gives_each_new_site_its_wording_flags():
    assert RULES[COMIX]["link_tier"] == 2 and RULES[COMIX]["message_profile"] == "recent_list"
    assert RULES[TAPPY]["link_tier"] == 2 and RULES[TAPPY]["message_profile"] == "release_only"
    assert RULES[TAPPY]["show_chapter_number"] is False
    assert RULES[MANHUA]["link_tier"] == 1 and "message_profile" not in RULES[MANHUA]
    assert parsing.validate_rules(RULES) == []


def test_the_docs_copy_of_the_rules_is_identical():
    docs = json.loads((Path(__file__).resolve().parent.parent / "docs" / "site_parse_rules.json").read_text(encoding="utf-8"))
    assert docs == RULES


def test_an_unknown_message_profile_is_a_rules_problem():
    broken = json.loads(json.dumps(RULES))
    broken[COMIX]["message_profile"] = "loud"
    problems = parsing.validate_rules(broken)
    assert any("message_profile" in problem for problem in problems)
    broken[COMIX]["message_profile"] = 5
    assert any("message_profile" in problem for problem in parsing.validate_rules(broken))


def test_the_usual_tier_helper():
    assert tm.usual_tier({"link_tier": 3}) == 3
    assert tm.usual_tier({}) == 1 and tm.usual_tier(None) == 1 and tm.usual_tier({"link_tier": True}) == 1
