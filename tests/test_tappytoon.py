"""tappytoon.com (json_in_html mode, several pages per run, notification-only), checked against the real data.

tests/fixtures/tappytoon_{fri,thu,wed}.html are trimmed copies of three saved weekday pages (Friday evening, Dec 11 2026,
20:25 UTC): the real entries of 9, 4 and 4 comics with only the fields the scraper reads. They hold six comics that are
released ("light": flagged and released within the last day), two of them listed on two pages, and nine that are not
(dark, one of them on hiatus). The full seven pages (381 comics) were checked by hand when the site was added.
Generic behaviour (release signal, page planning, merging) is tested in test_json_in_html.py.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

import main
from src import novel_links, parsing

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
URL = "https://www.tappytoon.com/"
BASE = "https://www.tappytoon.com"
ALL_RULES = json.loads((ROOT / "site_parse_rules.json").read_text(encoding="utf-8"))
RULES = ALL_RULES[URL]
NOW = datetime(2026, 12, 11, 20, 25, 33, tzinfo=timezone.utc)          # the Friday the pages were saved
DAY_URL = {day: f"{BASE}/en/comics/daily/{day}" for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}

LIGHT = {"skeleton-soldier-failed-defend-dungeon": 396, "a-marriage-alliance-for-revenge": 111,
         "surviving-the-game-as-a-barbarian": 170, "the-young-emperor-is-obsessed-with-me": 94,
         "starting-over-as-a-tree": 192, "my-gently-raised-beast": 93}
DARK = {"to-my-husbands-mistress": 126, "fate-mate": 91, "i-log-in-alone": 201, "my-life-as-an-internet-novel": 295,
        "skeleton-becomes-cat-dad": 282, "cherrybaw": 194, "cherrybaws3m": 135, "my-s-class-hunters": 192,
        "heroine-of-drayfox": 266}


def html(day):
    return (FIXTURES / f"tappytoon_{day}.html").read_text(encoding="utf-8")


def page(day, now=NOW):
    return parsing.parse_page(html(day), RULES, now=now)


def merged(now=NOW):
    return parsing.merge_pages([page(day, now) for day in ("fri", "thu", "wed")])


def changed_page(day, modify):
    data = json.loads(BeautifulSoup(html(day), "lxml").select_one("script#__NEXT_DATA__").string)
    modify(list(data["props"]["initialState"]["entities"]["comics"].values()))
    return f'<html><body><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></body></html>'


# ------------------------------------------------------------------ the rule

def test_the_shipped_rule_is_valid_and_set_up_for_notifications_only():
    assert parsing.validate_rules(ALL_RULES) == []
    assert RULES["mode"] == "json_in_html" and RULES["link_tier"] == 2 and RULES["display_name"] == "Tappytoon"
    assert RULES["show_chapter_number"] is False and RULES["title_url_template"] == "/en/book/{slug}"
    assert RULES["fetch_pages"]["days_back"] == 2 and RULES["fetch_pages"]["by_weekday"] == DAY_URL
    assert "chapter_url_template" not in RULES["json_source"] and "max_chapter_jump" not in RULES


def test_it_sits_after_comix():
    keys = list(ALL_RULES)
    assert keys.index(URL) == keys.index("https://comix.li/") + 1


@pytest.mark.parametrize("now, expected", [
    (NOW, ["fri", "thu", "wed"]),
    (datetime(2026, 12, 8, 0, 0, 1, tzinfo=timezone.utc), ["tue", "mon", "sun"]),
    (datetime(2026, 12, 7, 23, 59, 59, tzinfo=timezone.utc), ["mon", "sun", "sat"]),
])
def test_the_shipped_rule_fetches_today_and_the_two_days_before_in_utc(now, expected):
    assert parsing.pages_to_fetch(RULES, now) == [DAY_URL[d] for d in expected]


# ------------------------------------------------------------------ the real pages

@pytest.mark.parametrize("day, count, released", [("fri", 9, 6), ("thu", 4, 2), ("wed", 4, 0)])
def test_each_page_lists_its_comics_and_marks_the_released_ones(day, count, released):
    result = page(day)
    assert result["diagnostics"]["items"] == count and result["diagnostics"]["json"] == "ok"
    assert sum(1 for i in result["items"] if not i.get("quiet")) == released


def test_the_merged_pages_hold_each_comic_once_with_the_right_signal():
    result = merged()
    by_slug = {i["slug"]: i for i in result["items"]}
    assert set(by_slug) == set(LIGHT) | set(DARK) and len(result["items"]) == 15
    assert {s for s, i in by_slug.items() if not i.get("quiet")} == set(LIGHT)
    assert result["diagnostics"]["items"] == 15 and result["diagnostics"]["titles"] == 15


def test_the_number_is_the_chapter_count_as_it_stands():
    by_slug = {i["slug"]: i["chapter"] for i in merged()["items"]}
    assert by_slug == {**{s: float(n) for s, n in LIGHT.items()}, **{s: float(n) for s, n in DARK.items()}}


def test_every_comic_links_to_its_title_page_at_tier_two():
    for item in merged()["items"]:
        assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/en/book/{item['slug']}", 2)


def test_titles_of_dark_comics_are_collected_too():
    titles = merged()["titles"]
    assert titles["my-life-as-an-internet-novel"] and titles["heroine-of-drayfox"] and len(titles) == 15


def test_a_hiatus_comic_is_never_a_release():
    item = next(i for i in merged()["items"] if i["slug"] == "i-log-in-alone")
    assert item["quiet"] is True


# ------------------------------------------------------------------ what alerts and what does not

def tracked(slug, latest, novel_id):
    return {"id": novel_id, "novel_name": slug, "latest_chap": latest, "chapter_url": "old", "web_id": "w-tappy"}


def rows_for(stored, now=NOW):
    items = merged(now)["items"]
    novels = {slug: {"id": n, "latest_chap": value, "chapter_url": "old", "web_id": "w"} for n, (slug, value) in enumerate(stored.items(), 1)}
    return main.compilation_fnct(items, novels, RULES)[0]


def test_a_released_comic_whose_count_rose_makes_a_row_with_the_title_link():
    rows = rows_for({"skeleton-soldier-failed-defend-dungeon": 395})
    assert [(r["novel_name"], r["latest_chap"], r["chapter_url"], r["link_tier"]) for r in rows] == [
        ("skeleton-soldier-failed-defend-dungeon", 396.0, f"{BASE}/en/book/skeleton-soldier-failed-defend-dungeon", 2)]


def test_a_released_comic_whose_count_did_not_rise_makes_no_row():
    assert rows_for({"skeleton-soldier-failed-defend-dungeon": 396}) == []


def test_a_dark_comic_never_alerts_even_when_its_count_is_higher_than_stored():
    assert rows_for({"my-life-as-an-internet-novel": 290, "cherrybaw": 100, "i-log-in-alone": 0}) == []


def test_a_comic_listed_on_two_pages_alerts_once():
    rows = rows_for({"starting-over-as-a-tree": 191, "my-gently-raised-beast": 92})
    assert sorted((r["novel_name"], r["latest_chap"]) for r in rows) == [("my-gently-raised-beast", 93.0), ("starting-over-as-a-tree", 192.0)]


def test_a_never_scraped_comic_alerts_only_when_released():
    rows = rows_for({"a-marriage-alliance-for-revenge": -1, "fate-mate": -1})
    assert [r["novel_name"] for r in rows] == ["a-marriage-alliance-for-revenge"]


def test_a_chapter_that_is_listed_but_not_open_yet_cannot_alert():
    def future(comics):                         # the site shows a light poster and a higher count, but the chapter opens later
        for comic in comics:
            if comic["slug"] == "a-marriage-alliance-for-revenge":
                comic["newestChapterAccessibleAt"] = (NOW + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
                comic["totalChaptersCount"] = 112
    changed = changed_page("fri", future)
    items = parsing.parse_page(changed, RULES, now=NOW)["items"]
    novels = {"a-marriage-alliance-for-revenge": {"id": 1, "latest_chap": 111, "chapter_url": "old", "web_id": "w"}}
    assert main.compilation_fnct(items, novels, RULES)[0] == []
    later = parsing.parse_page(changed, RULES, now=NOW + timedelta(hours=4))["items"]          # once it has opened it alerts
    assert [r["latest_chap"] for r in main.compilation_fnct(later, novels, RULES)[0]] == [112.0]


def test_the_same_page_alerts_nothing_on_the_day_before_its_releases():
    early = datetime(2026, 12, 11, 4, 59, 59, tzinfo=timezone.utc)                  # one second before 05:00 UTC
    assert not any(not i.get("quiet") for i in merged(early)["items"])
    assert rows_for({s: n - 1 for s, n in LIGHT.items()}, now=early) == []


# ------------------------------------------------------------------ /add and the scraper agree

def test_scraper_slugs_equal_the_slugs_the_bot_stores_for_a_pasted_link():
    for item in merged()["items"]:
        assert novel_links.parse_novel_link(item["chapter_url"], ALL_RULES) == {"ok": True, "site_key": URL, "slug": item["slug"]}


@pytest.mark.parametrize("link, slug", [
    (f"{BASE}/en/book/my-life-as-an-internet-novel", "my-life-as-an-internet-novel"),
    (f"{BASE}/en/book/my-life-as-an-internet-novel/", "my-life-as-an-internet-novel"),
    (f"{BASE}/en/book/My-Life-As-An-Internet-Novel", "my-life-as-an-internet-novel"),
    ("https://tappytoon.com/en/book/fate-mate", "fate-mate"),
])
def test_pasted_series_links_resolve(link, slug):
    assert novel_links.parse_novel_link(link, ALL_RULES) == {"ok": True, "site_key": URL, "slug": slug}


@pytest.mark.parametrize("link", [f"{BASE}/en/chapters/716814453", f"{BASE}/en/comics/daily/fri", f"{BASE}/en/book/", f"{BASE}/", f"{BASE}/fr/book/fate-mate"])
def test_other_links_are_not_accepted(link):
    assert novel_links.parse_novel_link(link, ALL_RULES)["ok"] is False


# ------------------------------------------------------------------ process_website on the real pages

@pytest.fixture
def world(monkeypatch):
    state = {"now": NOW, "fetched": [], "missing": set(), "novels": []}

    def fake_fetch(url):
        state["fetched"].append(url)
        if url in state["missing"]:
            return ""
        day = url.rsplit("/", 1)[-1]
        return html(day) if day in ("fri", "thu", "wed") else ""
    monkeypatch.setattr(main.fetching, "fetch_html", fake_fetch)
    monkeypatch.setattr(main.database, "fetch_novels", lambda site_id: state["novels"])
    monkeypatch.setattr(main, "utc_now", lambda: state["now"])
    return state


def test_process_website_runs_the_whole_pipeline(world):
    world["novels"] = [tracked("a-marriage-alliance-for-revenge", 110, 1), tracked("fate-mate", 90, 2), tracked("surviving-the-game-as-a-barbarian", 170, 3)]
    result = main.process_website("w-tappy", URL, ALL_RULES)
    assert world["fetched"] == [DAY_URL["fri"], DAY_URL["thu"], DAY_URL["wed"]]
    assert result["status"] == "ok" and result["error"] is None and result["fallback_run"] is False
    assert [(r["novel_name"], r["latest_chap"], r["link_tier"]) for r in result["rows"]] == [("a-marriage-alliance-for-revenge", 111.0, 2)]
    assert result["rows"][0]["display_title"]
    listed = "\n".join(result["skipped"])                       # released but untracked comics are listed, quiet ones never are
    assert len(result["skipped"]) == 4 and not any(slug in listed for slug in DARK)


def test_a_missing_day_page_degrades_the_site_but_the_other_days_still_alert(world):
    world["missing"] = {DAY_URL["thu"]}
    world["novels"] = [tracked("a-marriage-alliance-for-revenge", 110, 1)]
    result = main.process_website("w-tappy", URL, ALL_RULES)
    assert result["status"] == "degraded" and result["error"] == "1 of 3 pages could not be read" and len(result["rows"]) == 1


def test_on_saturday_the_site_reads_saturday_friday_and_thursday(world):
    world["now"] = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)
    world["novels"] = [tracked("a-marriage-alliance-for-revenge", 110, 1)]
    result = main.process_website("w-tappy", URL, ALL_RULES)
    assert world["fetched"] == [DAY_URL["sat"], DAY_URL["fri"], DAY_URL["thu"]]
    assert result["status"] == "degraded" and result["error"] == "1 of 3 pages could not be read"      # no Saturday page saved here
    assert len(result["rows"]) == 1


def test_every_page_missing_fails_the_site(world):
    world["missing"] = {DAY_URL["fri"], DAY_URL["thu"], DAY_URL["wed"]}
    result = main.process_website("w-tappy", URL, ALL_RULES)
    assert result["status"] == "failed" and result["error"] == "fetch failed"


def test_a_quiet_day_with_nothing_released_is_healthy(world):
    world["now"] = datetime(2026, 12, 11, 4, 0, tzinfo=timezone.utc)                  # before the 05:00 UTC releases
    world["novels"] = [tracked(s, n - 1, i) for i, (s, n) in enumerate(LIGHT.items(), 1)]
    result = main.process_website("w-tappy", URL, ALL_RULES)
    assert result["status"] == "ok" and result["error"] is None
    assert result["rows"] == [] and result["held_chapters"] == 0
