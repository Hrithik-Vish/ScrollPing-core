"""comix.li (json_in_html mode, starts at link tier 2, chapter-jump guard 100), checked against the real data.

tests/fixtures/comix_latest.html is the real initial-data of the saved page: the first eight items of the "hot" list
(the one that lists the latest chapter updates) plus two decoy lists (trending, and newest series). Long text fields were
removed. The full 31-item page was checked by hand when the site was added. Generic behaviour of the mode is tested in
test_json_in_html.py.
"""

import json
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

import main
from src import novel_links, parsing

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "comix_latest.html"
URL = "https://comix.li/"
BASE = "https://comix.li"
ALL_RULES = json.loads((ROOT / "site_parse_rules.json").read_text(encoding="utf-8"))
RULES = ALL_RULES[URL]


def html():
    return FIXTURE.read_text(encoding="utf-8")


def page_with(modify):
    """The fixture page with its JSON changed by `modify(data)`."""
    data = json.loads(BeautifulSoup(html(), "lxml").select_one("script#initial-data").string)
    modify(data)
    return f'<html><body><script id="initial-data" type="application/json">{json.dumps(data)}</script></body></html>'


def hot_key(data):
    return next(k for k in data["queries"] if '"scope":"hot"' in k)


# ------------------------------------------------------------------ the rule

def test_the_shipped_rule_is_valid_starts_at_tier_two_and_guards_jumps():
    assert parsing.validate_rules(ALL_RULES) == []
    assert RULES["mode"] == "json_in_html" and RULES["link_tier"] == 2 and RULES["max_chapter_jump"] == 100
    assert RULES["display_name"] == "Comix" and RULES["json_source"]["title_url_field"] == "url"
    assert "chapter_url_template" not in RULES["json_source"]               # tier 1 does not exist for this site


def test_it_sits_after_flamecomics():
    keys = list(ALL_RULES)
    assert keys.index(URL) == keys.index("https://flamecomics.xyz/") + 1


# ------------------------------------------------------------------ the real data

def test_the_real_items_become_items_with_titles_numbers_and_a_window():
    result = parsing.parse_page(html(), RULES)
    assert [(i["slug"], i["chapter"]) for i in result["items"]] == [
        ("e35qr", 127.0), ("e92yr", 151.0), ("nn7g3", 305.0), ("5qzm", 133.0), ("w0jxg", 962.0), ("vkrwz", 151.0),
        ("wk2n", 161.0), ("qqwrm", 175.0)]
    assert result["diagnostics"] == {"items": 8, "titles": 8, "lock": "n/a", "json": "ok", "link_items": 8,
                                     "link_fallbacks": 0, "window_minutes": 120}
    assert result["titles"]["e92yr"] == "The King and Me"
    assert result["titles"]["e35qr"].startswith("The Final-Boss Prince is Somehow Obsessed")
    assert all(i["locked"] is False and i["unlock_at"] is None for i in result["items"])


def test_every_item_links_to_its_own_title_page_at_tier_two():
    for item in parsing.parse_page(html(), RULES)["items"]:
        assert item["link_tier"] == 2
        assert item["chapter_url"].startswith(f"{BASE}/title/{item['slug']}-")


def test_the_decoy_lists_are_never_read():
    slugs = {i["slug"] for i in parsing.parse_page(html(), RULES)["items"]}
    data = json.loads(BeautifulSoup(html(), "lxml").select_one("script#initial-data").string)
    for key, value in data["queries"].items():
        if '"scope":"hot"' in key:
            continue
        decoys = value["items"] if isinstance(value, dict) else value
        assert slugs.isdisjoint({d["hid"] for d in decoys})


def test_the_hot_list_is_still_found_when_the_other_lists_come_first_or_change():
    def reorder(data):
        key = hot_key(data)
        hot = data["queries"].pop(key)
        data["queries"] = {**{"[\"x\"]": []}, **data["queries"], key: hot}
    assert len(parsing.parse_page(page_with(reorder), RULES)["items"]) == 8


def test_decimals_from_the_site_are_kept():
    def decimals(data):
        data["queries"][hot_key(data)]["items"][0]["latestChapter"] = 638.6
    item = parsing.parse_page(page_with(decimals), RULES)["items"][0]
    assert (item["chapter"], item["chapter_text"]) == (638.6, "638.6")


# ------------------------------------------------------------------ the list moving or vanishing fails loudly

def test_a_changed_list_key_fails_the_site_instead_of_reading_another_list():
    def change_scope(data):
        data["queries"] = {k.replace('"scope":"hot"', '"scope":"new"'): v for k, v in data["queries"].items()}
    result = parsing.parse_page(page_with(change_scope), RULES)
    assert result["items"] == [] and result["diagnostics"]["json"] == "missing"
    assert parsing.classify_site(result["diagnostics"], True, None) == "failed"


@pytest.mark.parametrize("needle", ['"chapter_updated_at":"desc"', '"page":1'])
def test_losing_any_part_of_the_key_fails_the_site(needle):
    def change(data):
        data["queries"] = {k.replace(needle, needle.replace("desc", "asc").replace('"page":1', '"page":2')): v
                           for k, v in data["queries"].items() if '"scope":"hot"' in k}
    assert parsing.parse_page(page_with(change), RULES)["diagnostics"]["json"] == "missing"


def test_a_missing_script_fails_the_site():
    assert parsing.parse_page("<html><body>maintenance</body></html>", RULES)["diagnostics"]["json"] == "missing"


# ------------------------------------------------------------------ /add and the scraper agree

def test_scraper_slugs_equal_the_slugs_the_bot_stores_for_a_pasted_link():
    for item in parsing.parse_page(html(), RULES)["items"]:
        assert novel_links.parse_novel_link(item["chapter_url"], ALL_RULES) == {"ok": True, "site_key": URL, "slug": item["slug"]}


@pytest.mark.parametrize("link, slug", [
    (f"{BASE}/title/emrmx-lookism", "emrmx"),
    (f"{BASE}/title/emrmx-lookism/", "emrmx"),
    (f"{BASE}/title/emrmx-lookism/11988673-chapter-638", "emrmx"),
    (f"{BASE}/title/emrmx", "emrmx"),
    (f"{BASE}/title/EMRMX-Lookism", "emrmx"),
    (f"{BASE}/title/5qzm-from-goblin-to-goblin-god", "5qzm"),
    (f"{BASE}/title/e35qr-the-final-boss-prince?x=1", "e35qr"),
])
def test_pasted_links_for_this_site_resolve_to_the_part_before_the_first_hyphen(link, slug):
    assert novel_links.parse_novel_link(link, ALL_RULES) == {"ok": True, "site_key": URL, "slug": slug}


@pytest.mark.parametrize("link", [f"{BASE}/title/", f"{BASE}/title/-lookism", f"{BASE}/browse", f"{BASE}/", "https://comix.example/title/emrmx-x"])
def test_other_links_are_not_accepted(link):
    assert novel_links.parse_novel_link(link, ALL_RULES)["ok"] is False


# ------------------------------------------------------------------ compile, the jump guard and process_website

def tracked(slug, latest, novel_id=1):
    return {"id": novel_id, "novel_name": slug, "latest_chap": latest, "chapter_url": "old", "web_id": "w-comix"}


@pytest.fixture
def site(monkeypatch):
    state = {"html": html(), "novels": []}
    monkeypatch.setattr(main.fetching, "fetch_html", lambda url: state["html"])
    monkeypatch.setattr(main.database, "fetch_novels", lambda site_id: state["novels"])
    return state


def test_a_new_chapter_makes_a_row_with_the_title_link_and_tier_two():
    items = parsing.parse_page(html(), RULES)["items"]
    novels = {"e92yr": {"id": 1, "latest_chap": 150, "chapter_url": "old", "web_id": "w"}}
    rows, skipped = main.compilation_fnct(items, novels, RULES)
    assert rows == [{"id": 1, "novel_name": "e92yr", "latest_chap": 151.0, "chapter_url": f"{BASE}/title/e92yr-the-king-and-me",
                     "link_tier": 2, "display_title": "The King and Me", "access_state": "free", "unlock_at": None, "web_id": "w"}]
    assert len(skipped) == 7


@pytest.mark.parametrize("stored, expected_rows, expected_held", [
    (27, 1, 0),        # exactly 100 below the scraped 127: passes
    (26, 0, 1),        # 101 below: held
    (126, 1, 0),       # a normal step
    (0, 0, 1),         # a stored 0 is guarded too
    (-1, 1, 0),        # not scraped yet: exempt
])
def test_the_jump_guard_boundaries_for_this_site(stored, expected_rows, expected_held):
    items = parsing.parse_page(html(), RULES)["items"]
    held = []
    rows, _ = main.compilation_fnct(items, {"e35qr": {"id": 1, "latest_chap": stored, "chapter_url": "old", "web_id": "w"}}, RULES, held=held)
    assert (len(rows), len(held)) == (expected_rows, expected_held)


def test_process_website_runs_the_whole_pipeline_on_the_real_data(site, capsys):
    site["novels"] = [tracked("e92yr", 150, 1), tracked("e35qr", 127, 2)]
    result = main.process_website("w-comix", URL, ALL_RULES)
    assert result["status"] == "ok" and result["error"] is None and result["fallback_run"] is False
    assert [(r["novel_name"], r["latest_chap"], r["link_tier"]) for r in result["rows"]] == [("e92yr", 151.0, 2)]
    assert "this listing reaches back about 2h 00m" in capsys.readouterr().out


def test_a_typed_in_chapter_number_is_held_back_and_the_site_shows_degraded(site):
    def typo(data):
        data["queries"][hot_key(data)]["items"][1]["latestChapter"] = 1510          # 151 typed as 1510
    site["html"] = page_with(typo)
    site["novels"] = [tracked("e92yr", 150, 1), tracked("e35qr", 126, 2)]
    result = main.process_website("w-comix", URL, ALL_RULES)
    assert result["status"] == "degraded" and result["error"] == "1 chapter jump(s) held back" and result["held_chapters"] == 1
    assert [r["novel_name"] for r in result["rows"]] == ["e35qr"]                 # the other novel still alerts


def test_the_hold_disappears_when_the_site_fixes_the_number(site):
    site["novels"] = [tracked("e92yr", 150, 1)]
    result = main.process_website("w-comix", URL, ALL_RULES)                       # the real, correct number
    assert result["status"] == "ok" and [r["latest_chap"] for r in result["rows"]] == [151.0]


def test_process_website_fails_with_a_clear_reason_when_the_list_is_gone(site):
    site["html"] = page_with(lambda data: data["queries"].clear())
    site["novels"] = [tracked("e92yr", 150, 1)]
    result = main.process_website("w-comix", URL, ALL_RULES)
    assert result["status"] == "failed" and result["error"] == "page data not found (script, block or entries missing)"
