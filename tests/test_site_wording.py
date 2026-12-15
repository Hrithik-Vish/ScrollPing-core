"""Per-site wording in the bot (message pass, phase M1): the message profiles, site-aware chapter labels, the /list
page and a novel's page for sites worded differently, what /add adds for them, and the /help notes. No network, no
database: bot.database is replaced where a function needs it."""

import copy

import pytest

from src import bot, parsing

RULES = bot.load_rules()
ASURA = "https://asurascans.com/"
HIVE = "https://hivetoons.org/"
MANHUA = "https://manhuaplus.top/"
COMIX = "https://comix.li/"
TAPPY = "https://www.tappytoon.com/"


def item(site, chap, title="Lookism", status="reading", rid="s1", web_id="w1"):
    return {"id": rid, "reading_status": status, "novel_name": title.lower().replace(" ", "-"), "latest_chap": chap,
            "web_domain_name": site, "display_title": title, "alert_timing": None, "web_id": web_id}


def one_site(rows, rules=RULES):
    return bot.group_by_site(rows, rules)[0]


# ---------------------------------------------------------------- the profiles

def test_the_profile_lists_of_the_bot_and_the_parser_are_the_same():
    assert bot.MESSAGE_PROFILES == parsing.MESSAGE_PROFILES


@pytest.mark.parametrize("profile", bot.MESSAGE_PROFILES)
def test_every_profile_has_every_piece_of_wording_it_needs(profile):
    for key in ("unseen_label", "unseen_footer", "waiting_note", "add_tail", "help_note"):
        assert f"{key}_{profile}" in bot.MESSAGES, (profile, key)
        bot.MESSAGES[f"{key}_{profile}"].format(site="S")


def test_the_rules_use_only_known_profiles():
    for domain, site in RULES.items():
        assert site.get("message_profile") in (None, *bot.MESSAGE_PROFILES), domain


def test_profile_text_is_none_without_a_known_profile():
    assert bot.profile_text(None, "unseen_label") is None
    assert bot.profile_text({}, "unseen_label") is None
    assert bot.profile_text({"message_profile": "loud"}, "unseen_label") is None
    assert bot.profile_text({"message_profile": "recent_list"}, "no_such_key") is None


def test_profile_text_fills_in_the_site_name_and_does_not_escape_it():
    site = {"message_profile": "recent_list"}
    assert bot.profile_text(site, "add_tail", "A&B").startswith("A&B lists only its newest updates")
    assert bot.profile_text(site, "add_tail").startswith("This site lists only")


# ---------------------------------------------------------------- chapter labels

@pytest.mark.parametrize("site, value, label, text", [
    (None, -1, bot.NOT_SEEN_LABEL, bot.NOT_SEEN_LABEL),
    ({}, 157, "Ch. 157", "chapter 157"),
    (RULES[HIVE], -1, bot.NOT_SEEN_LABEL, bot.NOT_SEEN_LABEL),
    (RULES[HIVE], 26.3, "Ch. 26.3", "chapter 26.3"),
    (RULES[COMIX], -1, "not in the latest updates yet", "not in the latest updates yet"),
    (RULES[COMIX], 631, "Ch. 631", "chapter 631"),
    (RULES[TAPPY], -1, "waiting for its next release", "waiting for its next release"),
    (RULES[TAPPY], 37, "tracking", "Tracking new chapters"),
])
def test_chapter_label_and_text_follow_the_site(site, value, label, text):
    assert bot.chapter_label(value, site) == label
    assert bot.chapter_text(value, site) == text


def test_a_count_is_never_shown_as_a_chapter_for_a_site_without_numbers():
    for value in (1, 37, 500.0):
        assert str(int(value)) not in bot.chapter_label(value, RULES[TAPPY])
        assert str(int(value)) not in bot.chapter_text(value, RULES[TAPPY])


def test_junk_values_are_unseen_for_every_site():
    for site in (None, RULES[COMIX], RULES[TAPPY]):
        assert bot.chapter_label("junk", site) == bot.unseen_label(site)
        assert bot.chapter_label(None, site) == bot.unseen_label(site)


# ---------------------------------------------------------------- the /list page of a site

def test_the_tappytoon_page_has_a_note_and_a_line_per_comic():
    rows = [item(TAPPY, 37, "Tower of God", rid="a"), item(TAPPY, -1, "Some Comic", rid="b")]
    text, markup = bot.site_view(one_site(rows), RULES)
    assert text == (
        "<b>Tappytoon</b>\n"
        "2 novels. Pick one to change it:\n"
        "\u2139\ufe0f This site shows no chapter numbers. You'll get a \"new chapter\" alert.\n"
        "\n"
        "\u2022 Some Comic \u2014 waiting for its next release\n"
        "\u2022 Tower of God \u2014 tracking\n"
        "\n"
        "Comics marked \"waiting for its next release\" have not shown a release yet. I'll message you when one does."
    )
    assert [b[0].text for b in markup.inline_keyboard[:2]] == ["Some Comic", "Tower of God"]


def test_the_tappytoon_page_without_unseen_comics_has_the_note_but_no_footer():
    text, _ = bot.site_view(one_site([item(TAPPY, 37, "Tower of God")]), RULES)
    assert "no chapter numbers" in text and "waiting for" not in text and text.endswith("Tower of God \u2014 tracking")


def test_the_comix_page_words_the_unseen_novels_and_explains_why():
    rows = [item(COMIX, 631, "Lookism", rid="a"), item(COMIX, -1, "New One", rid="b")]
    text, _ = bot.site_view(one_site(rows), RULES)
    assert "\u2022 Lookism \u2014 Ch. 631" in text
    assert "\u2022 New One \u2014 not in the latest updates yet" in text
    assert text.endswith("Comix lists only its newest updates, so a novel appears here once it gets a new chapter.")
    assert "\u2139" not in text                                        # comix has no header note


def test_a_comix_page_with_only_seen_novels_has_no_footer():
    text, _ = bot.site_view(one_site([item(COMIX, 631)]), RULES)
    assert "newest updates" not in text and text.endswith("\u2022 Lookism \u2014 Ch. 631")


def test_other_sites_pages_are_worded_as_before():
    rows = [item(HIVE, -1, "Alpha", rid="a"), item(HIVE, 5, "Beta", rid="b")]
    with_rules, _ = bot.site_view(one_site(rows), RULES)
    without_rules, _ = bot.site_view(one_site(rows))
    assert with_rules == without_rules
    assert f"\u2022 Alpha \u2014 {bot.NOT_SEEN_LABEL}" in with_rules and with_rules.endswith(bot.MESSAGES["unseen_footer"])


def test_a_site_name_in_a_profile_footer_is_escaped_exactly_once():
    rules = copy.deepcopy(RULES)
    rules[COMIX]["display_name"] = "A&B <c>"
    text, _ = bot.site_view(one_site([item(COMIX, -1)], rules), rules)
    assert "A&amp;B &lt;c&gt; lists only its newest updates" in text and "&amp;amp;" not in text and "<c>" not in text


# ---------------------------------------------------------------- a novel's page

def novel_text(site, chap, rules=RULES, title="Lookism"):
    row = item(site, chap, title)
    return bot.novel_view(row, rules)[0]


@pytest.mark.parametrize("site, line", [
    (ASURA, "Alerts open: the chapter page"),
    (HIVE, "Alerts open: the chapter page"),
    (MANHUA, "Alerts open: the chapter page"),
    (COMIX, "Alerts open: the title page"),
    (TAPPY, "Alerts open: the title page"),
])
def test_a_novels_page_says_what_its_alerts_open(site, line):
    assert novel_text(site, 12).splitlines()[-1] == line


def test_a_site_whose_usual_link_is_the_home_page_says_so():
    rules = copy.deepcopy(RULES)
    rules[MANHUA]["link_tier"] = 3
    assert novel_text(MANHUA, 12, rules).splitlines()[-1] == "Alerts open: the site's home page"


def test_a_plain_novels_page_keeps_its_layout_and_gains_one_line():
    assert novel_text(HIVE, 157) == "<b>Lookism</b>\nHive Toons\nStatus: reading\nCh. 157\nAlerts open: the chapter page"
    assert novel_text(HIVE, -1).splitlines()[3] == f"{bot.NOT_SEEN_LABEL}. {bot.MESSAGES['waiting_note']}"


def test_a_tappytoon_page_shows_tracking_never_the_count():
    text = novel_text(TAPPY, 37)
    assert text == "<b>Lookism</b>\nTappytoon\nStatus: reading\nTracking new chapters\nAlerts open: the title page"
    assert "37" not in text


def test_an_unseen_tappytoon_comic_says_it_is_waiting_for_a_release():
    lines = novel_text(TAPPY, -1).splitlines()
    assert lines[3] == "waiting for its next release. I'll message you when its next chapter is released."


def test_an_unseen_comix_novel_explains_the_short_window():
    lines = novel_text(COMIX, -1).splitlines()
    assert lines[3] == ("not in the latest updates yet. Comix lists only its newest updates, so I'll see this novel "
                        "once it gets a new chapter.")
    assert lines[4] == "Alerts open: the title page"


def test_a_seen_comix_novel_shows_its_chapter():
    assert novel_text(COMIX, 631).splitlines()[3] == "Ch. 631"


def test_a_novel_page_without_rules_for_its_site_is_worded_plainly():
    text = bot.novel_view(item("https://unknown.example/", 5), {})[0]
    assert text.splitlines()[-2:] == ["Ch. 5", "Alerts open: the chapter page"]


def test_a_site_name_in_a_novel_page_is_escaped_exactly_once():
    rules = copy.deepcopy(RULES)
    rules[COMIX]["display_name"] = "A&B"
    text = bot.novel_view(item(COMIX, -1), rules)[0]
    assert text.count("A&amp;B") == 2 and "&amp;amp;" not in text          # the site line and the profile note


# ---------------------------------------------------------------- what /add says

@pytest.fixture
def added(monkeypatch):
    """process_add against a database that accepts every follow."""
    state = {"result": "added", "tier": "standard"}
    monkeypatch.setattr(bot.database, "subscribe_user_to_novel", lambda user, site, slug: state["result"])
    monkeypatch.setattr(bot.database, "get_novel_summary", lambda site, slug: {"web_id": "w1", "display_title": "Lookism"})
    monkeypatch.setattr(bot.database, "get_user_tier", lambda user, web: state["tier"])
    return state


COMIX_LINK = "https://comix.li/title/abc123-lookism"
TAPPY_LINK = "https://www.tappytoon.com/en/book/tower-of-god"
HIVE_LINK = "https://hivetoons.org/series/lookism"
MANHUA_LINK = "https://manhuaplus.top/manga/lookism"


def test_adding_a_comix_novel_explains_the_window_and_the_link(added):
    outcome = bot.process_add("u", COMIX_LINK, RULES)
    assert outcome.done and outcome.text == (
        "Done! You are now following <b>Lookism</b> (Comix). I will message you when a new chapter appears.\n\n"
        "Comix lists only its newest updates, so it may show as not seen until it gets a new chapter. "
        "Alerts open the title page."
    )


def test_adding_a_tappytoon_comic_explains_the_missing_number_and_the_link(added):
    outcome = bot.process_add("u", TAPPY_LINK, RULES)
    assert outcome.text == (
        "Done! You are now following <b>Lookism</b> (Tappytoon). I will message you when a new chapter appears.\n\n"
        "I'll tell you when a new chapter is out (no chapter number on this site). Alerts open the title page."
    )


@pytest.mark.parametrize("link", [HIVE_LINK, MANHUA_LINK])
def test_adding_from_a_plain_site_adds_nothing(added, link):
    outcome = bot.process_add("u", link, RULES)
    assert outcome.text.count("\n") == 0 and outcome.text.endswith("I will message you when a new chapter appears.")


def test_a_site_whose_usual_link_is_the_home_page_adds_that_sentence(added):
    rules = copy.deepcopy(RULES)
    rules[MANHUA]["link_tier"] = 3
    outcome = bot.process_add("u", MANHUA_LINK, rules)
    assert outcome.text.endswith("\n\nAlerts open the site's home page.")


def test_the_tail_comes_before_the_early_access_question(added):
    added["tier"] = None
    outcome = bot.process_add("u", "https://asurascans.com/comics/killer-pietro-1a2b3c4d", RULES)
    assert outcome.tier_web_id == "w1" and outcome.text.endswith("\n\n" + bot.MESSAGES["tier_question"])
    assert bot.without_question(outcome.text).endswith("I will message you when a new chapter appears.")


def test_the_tail_survives_removing_the_tier_question_on_a_site_with_a_tail(added, monkeypatch):
    rules = copy.deepcopy(RULES)
    rules[COMIX]["lock_detection"] = {"type": "x"}                           # pretend comix also has early access
    added["tier"] = None
    outcome = bot.process_add("u", COMIX_LINK, rules)
    stripped = bot.without_question(outcome.text)
    assert stripped.endswith("Alerts open the title page.") and bot.MESSAGES["tier_question"] not in stripped


def test_following_a_novel_twice_adds_no_tail(added):
    added["result"] = "already_subscribed"
    assert bot.process_add("u", COMIX_LINK, RULES).text == "You are already following <b>Lookism</b>."


def test_a_site_name_in_the_tail_is_escaped_once(added):
    rules = copy.deepcopy(RULES)
    rules[COMIX]["display_name"] = "A&B"
    text = bot.process_add("u", COMIX_LINK, rules).text
    assert "(A&amp;B)" in text and "A&amp;B lists only" in text and "&amp;amp;" not in text


def test_add_tail_alone():
    assert bot.add_tail({}, "X") == "" and bot.add_tail(None, "X") == ""
    assert bot.add_tail({"link_tier": 2}, "X") == "Alerts open the title page."
    assert bot.add_tail({"link_tier": 1}, "X") == ""
    assert bot.add_tail({"link_tier": 2, "message_profile": "release_only"}, "X").endswith(" Alerts open the title page.")


# ---------------------------------------------------------------- /help and /add: the supported sites

def test_the_sites_list_notes_only_the_sites_worded_differently():
    lines = bot.sites_text(RULES).splitlines()
    assert lines[0] == bot.MESSAGES["sites_header"]
    assert "- comix.li \u2014 newest updates only; alerts open the title page" in lines
    assert "- tappytoon.com \u2014 new-chapter alerts only (no chapter numbers)" in lines
    for plain in ("- asurascans.com", "- hivetoons.org", "- kunmanga.online", "- vortexscans.org", "- mgeko.cc", "- manhuaplus.top", "- flamecomics.xyz"):
        assert plain in lines, plain


def test_the_sites_list_is_unchanged_for_rules_without_profiles():
    plain = {key: {k: v for k, v in site.items() if k != "message_profile"} for key, site in RULES.items()}
    assert all(" \u2014 " not in line for line in bot.sites_text(plain).splitlines())
