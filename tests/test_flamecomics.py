"""flamecomics.xyz (json_in_html mode, link tier 1 from the chapter token), checked against the real data.

tests/fixtures/flamecomics_latest.html is the real __NEXT_DATA__ of the saved page with the first seven series of the
"Latest" block plus the one series that has only two chapters. The full 24-series page was checked by hand when the
site was added. Generic behaviour of the mode is tested in test_json_in_html.py.
"""

import json
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

import main
from src import novel_links, parsing

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "flamecomics_latest.html"
URL = "https://flamecomics.xyz/"
BASE = "https://flamecomics.xyz"
ALL_RULES = json.loads((ROOT / "site_parse_rules.json").read_text(encoding="utf-8"))
RULES = ALL_RULES[URL]


def html():
    return FIXTURE.read_text(encoding="utf-8")


def data():
    return json.loads(BeautifulSoup(html(), "lxml").select_one("script#__NEXT_DATA__").string)


def page_with(modify):
    """The fixture page with its JSON changed by `modify(data)`."""
    d = data()
    modify(d)
    return f'<html><body><script id="__NEXT_DATA__" type="application/json">{json.dumps(d)}</script></body></html>'


# ------------------------------------------------------------------ the rule

def test_the_shipped_rule_is_valid_and_starts_at_tier_one():
    assert parsing.validate_rules(ALL_RULES) == []
    assert RULES["mode"] == "json_in_html" and RULES["link_tier"] == 1 and RULES["display_name"] == "Flame Comics"
    assert RULES["json_source"]["list_path"][-2:] == [{"where": {"title": "Latest"}}, "series"]
    assert "max_chapter_jump" not in RULES                 # comix only, for now


def test_it_sits_after_mgeko_and_manhuaplus():
    keys = list(ALL_RULES)
    assert keys.index(URL) == keys.index("https://manhuaplus.top/") + 1 > keys.index("https://www.mgeko.cc/jumbo/manga/")


# ------------------------------------------------------------------ the real data

def test_the_real_series_become_items_with_titles_and_numbers():
    result = parsing.parse_page(html(), RULES)
    assert [(i["slug"], i["chapter"]) for i in result["items"]] == [
        ("153", 238.0), ("157", 85.0), ("143", 76.0), ("140", 114.0), ("24", 226.0), ("164", 21.0), ("51", 204.0), ("168", 2.0)]
    assert result["diagnostics"] == {"items": 8, "titles": 8, "lock": "n/a", "json": "ok", "link_items": 8, "link_fallbacks": 0}
    assert result["titles"]["157"] == "The Third Prince of the Fallen Kingdom has Regressed"
    assert result["titles"]["143"] == "Solo Leveling: Ragnarok"
    assert all(i["locked"] is False and i["unlock_at"] is None for i in result["items"])


def test_every_series_gets_the_chapter_link_with_the_token_of_its_highest_chapter():
    by_slug = {i["slug"]: i for i in parsing.parse_page(html(), RULES)["items"]}
    assert by_slug["157"]["chapter_url"] == f"{BASE}/series/157/14cac4d2b6138b3b" and by_slug["157"]["link_tier"] == 1
    assert by_slug["153"]["chapter_url"] == f"{BASE}/series/153/6ec6855aabb806ab"
    assert all(i["link_tier"] == 1 and i["chapter_url"].startswith(f"{BASE}/series/{i['slug']}/") for i in by_slug.values())


def test_the_series_with_only_two_chapters_is_read_like_the_others():
    item = next(i for i in parsing.parse_page(html(), RULES)["items"] if i["slug"] == "168")
    assert item["chapter"] == 2.0 and item["chapter_url"] == f"{BASE}/series/168/7605ab6078270e62"


def test_the_highest_chapter_wins_even_when_the_list_is_in_another_order():
    def shuffle(d):
        for s in d["props"]["pageProps"]["latestEntries"]["blocks"][0]["series"]:
            s["chapters"].reverse()
    items = parsing.parse_page(page_with(shuffle), RULES)["items"]
    assert [(i["slug"], i["chapter"]) for i in items][:2] == [("153", 238.0), ("157", 85.0)]
    assert items[0]["chapter_url"].endswith("/series/153/6ec6855aabb806ab")


# ------------------------------------------------------------------ the block lookup

def test_a_new_block_in_front_does_not_change_what_is_read():
    def add_block(d):
        d["props"]["pageProps"]["latestEntries"]["blocks"].insert(
            0, {"title": "Popular", "series": [{"series_id": 999, "title": "Decoy", "chapters": [{"chapter": "999.00", "token": "x"}]}]})
    items = parsing.parse_page(page_with(add_block), RULES)["items"]
    assert "999" not in {i["slug"] for i in items} and len(items) == 8


def test_a_renamed_latest_block_fails_the_site_loudly():
    def rename(d):
        d["props"]["pageProps"]["latestEntries"]["blocks"][0]["title"] = "Newest"
    result = parsing.parse_page(page_with(rename), RULES)
    assert result["items"] == [] and parsing.classify_site(result["diagnostics"], True, None) == "failed"
    assert result["diagnostics"]["json"] == "missing"


def test_a_missing_data_script_fails_the_site():
    result = parsing.parse_page("<html><body>maintenance</body></html>", RULES)
    assert result["items"] == [] and result["diagnostics"]["json"] == "missing"


# ------------------------------------------------------------------ /add and the scraper agree

def test_scraper_slugs_equal_the_slugs_the_bot_stores_for_a_pasted_link():
    for item in parsing.parse_page(html(), RULES)["items"]:
        assert novel_links.parse_novel_link(item["chapter_url"], ALL_RULES) == {"ok": True, "site_key": URL, "slug": item["slug"]}
        assert novel_links.parse_novel_link(f"{BASE}/series/{item['slug']}", ALL_RULES) == {"ok": True, "site_key": URL, "slug": item["slug"]}


@pytest.mark.parametrize("link, slug", [
    (f"{BASE}/series/157", "157"),
    (f"{BASE}/series/157/", "157"),
    (f"{BASE}/series/157/14cac4d2b6138b3b", "157"),
    (f"{BASE}/series/157?foo=1", "157"),
])
def test_pasted_links_for_this_site_resolve(link, slug):
    assert novel_links.parse_novel_link(link, ALL_RULES) == {"ok": True, "site_key": URL, "slug": slug}


@pytest.mark.parametrize("link", [f"{BASE}/series/abc", f"{BASE}/series/", f"{BASE}/browse", f"{BASE}/series/157x", "https://flamecomics.example/series/157"])
def test_other_links_are_not_accepted(link):
    assert novel_links.parse_novel_link(link, ALL_RULES)["ok"] is False


# ------------------------------------------------------------------ compile and process_website

@pytest.fixture
def novels():
    return {"157": {"id": 1, "latest_chap": 84, "chapter_url": "old", "web_id": "w"},
            "153": {"id": 2, "latest_chap": 238, "chapter_url": "old", "web_id": "w"},
            "168": {"id": 3, "latest_chap": 1, "chapter_url": "old", "web_id": "w"}}


def test_new_chapters_make_rows_with_the_token_links(novels):
    items = parsing.parse_page(html(), RULES)["items"]
    rows, skipped = main.compilation_fnct(items, novels, RULES)
    assert [(r["novel_name"], r["latest_chap"], r["chapter_url"], r["link_tier"]) for r in rows] == [
        ("157", 85.0, f"{BASE}/series/157/14cac4d2b6138b3b", 1), ("168", 2.0, f"{BASE}/series/168/7605ab6078270e62", 1)]
    assert rows[0]["display_title"] == "The Third Prince of the Fallen Kingdom has Regressed"
    assert len(skipped) == 5                                                # five series nobody tracks here


@pytest.fixture
def site(monkeypatch):
    state = {"html": html(), "novels": []}
    monkeypatch.setattr(main.fetching, "fetch_html", lambda url: state["html"])
    monkeypatch.setattr(main.database, "fetch_novels", lambda site_id: state["novels"])
    return state


def tracked(slug, latest, novel_id):
    return {"id": novel_id, "novel_name": slug, "latest_chap": latest, "chapter_url": "old", "web_id": "w-flame"}


def test_process_website_runs_the_whole_pipeline_on_the_real_data(site):
    site["novels"] = [tracked("157", 84, 1), tracked("153", 238, 2)]
    result = main.process_website("w-flame", URL, ALL_RULES)
    assert result["status"] == "ok" and result["error"] is None and result["fallback_run"] is False
    assert [(r["novel_name"], r["latest_chap"], r["link_tier"]) for r in result["rows"]] == [("157", 85.0, 1)]
    assert result["rows"][0]["chapter_url"] == f"{BASE}/series/157/14cac4d2b6138b3b"


def test_process_website_flags_a_run_where_no_token_is_usable(site):
    def drop_tokens(d):
        for s in d["props"]["pageProps"]["latestEntries"]["blocks"][0]["series"]:
            for c in s["chapters"]:
                del c["token"]
    site["html"] = page_with(drop_tokens)
    site["novels"] = [tracked("157", 84, 1)]
    result = main.process_website("w-flame", URL, ALL_RULES)
    assert result["status"] == "ok" and result["fallback_run"] is True
    assert (result["rows"][0]["chapter_url"], result["rows"][0]["link_tier"]) == (f"{BASE}/series/157", 2)


def test_process_website_fails_with_a_clear_reason_when_the_block_is_renamed(site):
    def rename(d):
        d["props"]["pageProps"]["latestEntries"]["blocks"][0]["title"] = "Newest"
    site["html"] = page_with(rename)
    site["novels"] = [tracked("157", 84, 1)]
    result = main.process_website("w-flame", URL, ALL_RULES)
    assert result["status"] == "failed" and result["error"] == "page data not found (script, block or entries missing)"
