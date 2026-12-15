"""manhuaplus.top (html_li_block mode, link tier 1 from the chapter anchor), checked against the real markup:

  * parsing.parse_page          10 real "Last update" cards (a trimmed copy of the saved page) -> items, titles, tiers
  * the stale carousel          different markup, outside .center-side, never an update item
  * main.compilation_fnct_li_block   rows carry the anchor's own link and link_tier
  * process_website             the whole pipeline for this site

The fixture tests/fixtures/manhuaplus_top_latest.html keeps the real markup of ten cards (including the one with
"Chapter 541.1", whose href says chapter-541-1, and the one slug the site writes with capitals) plus two carousel
items. The full 36-card page was checked by hand when the site was added.
"""

import json
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

import main
from src import novel_links, parsing

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "manhuaplus_top_latest.html"
URL = "https://manhuaplus.top/"
BASE = "https://manhuaplus.top"
ALL_RULES = json.loads((ROOT / "site_parse_rules.json").read_text(encoding="utf-8"))
RULES = ALL_RULES[URL]


def html():
    return FIXTURE.read_text(encoding="utf-8")


def card(slug, chapter_text, chapter_href="auto", title="Some Title", extra_chapters=True):
    if chapter_href == "auto":
        chapter_href = f"/manga/{slug}/chapter-1"
    href_attr = f' href="{chapter_href}"' if chapter_href is not None else ""
    older = f'<li class="chapter clearfix"><a href="/manga/{slug}/chapter-0">Chapter 0</a></li>' if extra_chapters else ""
    return (
        f'<div class="item"><figure><div class="image"><a href="/manga/{slug}"></a></div>'
        f'<figcaption><h3><a class="jtip" href="/manga/{slug}">{title}</a></h3>'
        f'<ul class="comic-item"><li class="chapter clearfix"><a{href_attr}>{chapter_text}</a></li>{older}</ul>'
        f'</figcaption></figure></div>'
    )


def page(*cards):
    return f'<html><body><div class="center-side">{"".join(cards)}</div></body></html>'


def items_of(*cards):
    return parsing.parse_page(page(*cards), RULES)["items"]


@pytest.fixture
def novels():
    return {
        "the-extra-s-academy-survival-guide": {"id": 1, "latest_chap": 135, "chapter_url": "old", "web_id": "w"},
        "tales-of-demons-and-gods001": {"id": 2, "latest_chap": 541, "chapter_url": "old", "web_id": "w"},
        "disastrous-necromancer": {"id": 3, "latest_chap": 328, "chapter_url": "old", "web_id": "w"},
    }


# ------------------------------------------------------------------ the rule itself

def test_the_shipped_rule_is_valid_and_starts_at_tier_one():
    assert parsing.validate_rules(ALL_RULES) == []
    assert RULES["mode"] == "html_li_block" and RULES["link_tier"] == 1
    assert RULES["chapter_url_from"] == "chapter_anchor" and RULES["title_url_template"] == "/manga/{slug}"
    assert "max_chapter_jump" not in RULES                 # comix only, for now


def test_manhuaplus_is_a_supported_mode_and_sits_next_to_mgeko_not_instead_of_it():
    assert RULES["mode"] in main.SUPPORTED_MODES
    keys = list(ALL_RULES)
    assert "https://www.mgeko.cc/jumbo/manga/" in ALL_RULES                      # mgeko stays supported
    assert keys.index(URL) == keys.index("https://www.mgeko.cc/jumbo/manga/") + 1  # new sites are appended after it


# ------------------------------------------------------------------ the real markup

def test_the_real_cards_become_items_with_titles_and_numbers():
    result = parsing.parse_page(html(), RULES)
    assert [(i["slug"], i["chapter"]) for i in result["items"]] == [
        ("the-extra-s-academy-survival-guide", 136.0),
        ("demon-magic-emperor", 946.0),
        ("a-regressor-s-tale-of-cultivation", 42.0),
        ("after-rebirth-i-used-mirror-reversal-for-vengeance", 78.0),
        ("supreme-zerg-lord", 145.0),
        ("tales-of-demons-and-gods001", 541.1),
        ("nano-machine056541", 342.0),
        ("omniscient-reader-s-viewpoint0jhki4001", 319.0),
        ("the-regressed-mercenary-has-a-plan", 117.0),
        ("disastrous-necromancer", 329.0),
    ]
    assert result["diagnostics"] == {"items": 10, "titles": 10, "lock": "n/a", "link_items": 10, "link_fallbacks": 0}
    assert result["titles"]["the-extra-s-academy-survival-guide"] == "The Extra's Academy Survival Guide"
    assert all(i["locked"] is False and i["unlock_at"] is None for i in result["items"])


def test_the_decimal_comes_from_the_text_and_the_link_keeps_the_sites_own_hyphen():
    item = next(i for i in parsing.parse_page(html(), RULES)["items"] if i["slug"] == "tales-of-demons-and-gods001")
    assert item["chapter_text"] == "Chapter 541.1" and item["chapter"] == 541.1
    assert item["chapter_url"] == f"{BASE}/manga/tales-of-demons-and-gods001/chapter-541-1" and item["link_tier"] == 1


def test_every_real_card_gets_the_chapter_anchors_own_link_at_tier_one():
    for item in parsing.parse_page(html(), RULES)["items"]:
        assert item["link_tier"] == 1
        assert item["chapter_url"].startswith(f"{BASE}/manga/") and "/chapter-" in item["chapter_url"]


def test_the_slug_the_site_writes_with_capitals_matches_in_lowercase_and_keeps_its_case_in_the_link():
    item = next(i for i in parsing.parse_page(html(), RULES)["items"] if i["chapter"] == 329.0)
    assert item["slug"] == "disastrous-necromancer"                                    # the match key, as /add stores it
    assert item["chapter_url"] == f"{BASE}/manga/Disastrous-Necromancer/chapter-329"   # the site's own link


def test_the_stale_carousel_is_not_an_update_source():
    soup = BeautifulSoup(html(), "lxml")
    assert len(soup.select(".item")) == 12 and len(soup.select(".center-side .item")) == 10
    carousel_slugs = {"apotheosis", "yuan-zun001"}
    assert carousel_slugs.isdisjoint({i["slug"] for i in parsing.parse_page(html(), RULES)["items"]})


def test_scraper_slugs_equal_the_slugs_the_bot_stores_for_a_pasted_link():
    for item in parsing.parse_page(html(), RULES)["items"]:
        link = f"{BASE}{item['href']}"
        assert novel_links.parse_novel_link(link, ALL_RULES) == {"ok": True, "site_key": URL, "slug": item["slug"]}


@pytest.mark.parametrize("link, slug", [
    (f"{BASE}/manga/supreme-zerg-lord", "supreme-zerg-lord"),
    (f"{BASE}/manga/supreme-zerg-lord/", "supreme-zerg-lord"),
    (f"{BASE}/manga/supreme-zerg-lord/chapter-0", "supreme-zerg-lord"),
    (f"{BASE}/manga/tales-of-demons-and-gods001/chapter-541-1", "tales-of-demons-and-gods001"),
    (f"{BASE}/manga/Disastrous-Necromancer", "disastrous-necromancer"),
])
def test_pasted_links_for_this_site_resolve(link, slug):
    assert novel_links.parse_novel_link(link, ALL_RULES) == {"ok": True, "site_key": URL, "slug": slug}


# ------------------------------------------------------------------ links, tiers and edge cases

def test_a_card_without_a_usable_chapter_link_falls_back_to_the_title_page_keeping_the_number():
    item, = items_of(card("some-novel", "Chapter 12", chapter_href=None))
    assert item["chapter"] == 12.0
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/manga/some-novel", 2)


def test_the_title_page_link_keeps_the_sites_capitals():
    item, = items_of(card("Mixed-Case", "Chapter 12", chapter_href=None))
    assert item["slug"] == "mixed-case"
    assert item["chapter_url"] == f"{BASE}/manga/Mixed-Case"


def test_an_offsite_chapter_link_is_not_followed():
    item, = items_of(card("some-novel", "Chapter 12", chapter_href="https://other.example/x/chapter-12"))
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/manga/some-novel", 2)


def test_every_card_falling_back_sets_the_run_flag():
    diagnostics = parsing.parse_page(page(card("a", "Chapter 1", None), card("b", "Chapter 2", None)), RULES)["diagnostics"]
    assert parsing.fallback_run(diagnostics) is True


def test_one_card_keeping_tier_one_clears_the_run_flag():
    diagnostics = parsing.parse_page(page(card("a", "Chapter 1", None), card("b", "Chapter 2")), RULES)["diagnostics"]
    assert parsing.fallback_run(diagnostics) is False


@pytest.mark.parametrize("text", ["Prologue", "Chapter", "", "Chapter x"])
def test_text_without_a_number_gives_no_chapter_and_no_link(text):
    parsed = parsing.parse_page(page(card("some-novel", text or " ")), RULES)
    assert parsed["items"] == [] or parsed["items"][0]["chapter"] is None


def test_a_number_the_database_cannot_hold_is_dropped_and_counted():
    parsed = parsing.parse_page(page(card("good", "Chapter 74.5"), card("bad-one", "Chapter 99999999")), RULES)
    assert [(i["slug"], i["chapter"]) for i in parsed["items"]] == [("good", 74.5)]
    assert parsed["diagnostics"]["invalid_chapters"] == 1


def test_this_sites_number_regex_stops_at_a_hyphen():
    parsed = parsing.parse_page(page(card("x-novel", "Chapter 74-5")), RULES)
    assert parsed["items"][0]["chapter"] == 74.0          # only dot decimals are read for this site (mgeko's rule differs)


# ------------------------------------------------------------------ compile

def test_a_new_chapter_makes_a_row_with_the_anchors_link_and_tier(novels):
    cards = [card("the-extra-s-academy-survival-guide", "Chapter 136", "/manga/the-extra-s-academy-survival-guide/chapter-136",
                  "The Extra's Academy Survival Guide")]
    rows, skipped = main.compilation_fnct_li_block(items_of(*cards), novels, RULES)
    assert skipped == []
    assert rows == [{
        "id": 1, "novel_name": "the-extra-s-academy-survival-guide", "latest_chap": 136.0,
        "chapter_url": f"{BASE}/manga/the-extra-s-academy-survival-guide/chapter-136", "link_tier": 1,
        "display_title": "The Extra's Academy Survival Guide", "access_state": "free", "unlock_at": None, "web_id": "w",
    }]


def test_a_sub_chapter_is_stored_as_the_decimal_and_linked_with_the_sites_hyphen(novels):
    rows, _ = main.compilation_fnct_li_block(
        items_of(card("tales-of-demons-and-gods001", "Chapter 541.1", "/manga/tales-of-demons-and-gods001/chapter-541-1")), novels, RULES)
    assert rows[0]["latest_chap"] == 541.1 and rows[0]["chapter_url"].endswith("/chapter-541-1")


def test_a_fallback_row_reports_tier_two(novels):
    rows, _ = main.compilation_fnct_li_block(items_of(card("the-extra-s-academy-survival-guide", "Chapter 136", None)), novels, RULES)
    assert (rows[0]["chapter_url"], rows[0]["link_tier"]) == (f"{BASE}/manga/the-extra-s-academy-survival-guide", 2)


def test_the_mixed_case_novel_is_matched_and_linked(novels):
    rows, _ = main.compilation_fnct_li_block(
        items_of(card("Disastrous-Necromancer", "Chapter 329", "/manga/Disastrous-Necromancer/chapter-329")), novels, RULES)
    assert rows[0]["novel_name"] == "disastrous-necromancer" and rows[0]["chapter_url"].endswith("/Disastrous-Necromancer/chapter-329")


def test_no_update_when_the_chapter_is_not_newer(novels):
    rows, skipped = main.compilation_fnct_li_block(items_of(card("the-extra-s-academy-survival-guide", "Chapter 135")), novels, RULES)
    assert rows == [] and skipped == []


def test_the_highest_chapter_wins_when_a_novel_appears_twice(novels):
    rows, _ = main.compilation_fnct_li_block(
        items_of(card("the-extra-s-academy-survival-guide", "Chapter 137"), card("the-extra-s-academy-survival-guide", "Chapter 136")),
        novels, RULES)
    assert [r["latest_chap"] for r in rows] == [137.0]


def test_untracked_novels_are_skipped_not_updated(novels):
    rows, skipped = main.compilation_fnct_li_block(items_of(card("someone-elses-novel", "Chapter 40")), novels, RULES)
    assert rows == [] and len(skipped) == 1 and "someone-elses-novel" in skipped[0]


def test_empty_input_returns_nothing(novels):
    assert main.compilation_fnct_li_block([], novels, RULES) == ([], [])


# ------------------------------------------------------------------ process_website

@pytest.fixture
def site(monkeypatch):
    state = {"html": html(), "novels": []}
    monkeypatch.setattr(main.fetching, "fetch_html", lambda url: state["html"])
    monkeypatch.setattr(main.database, "fetch_novels", lambda site_id: state["novels"])
    return state


def tracked(slug, latest, novel_id):
    return {"id": novel_id, "novel_name": slug, "latest_chap": latest, "chapter_url": "old", "web_id": "w-mhp"}


def test_process_website_runs_the_whole_pipeline_on_the_real_markup(site):
    site["novels"] = [tracked("the-extra-s-academy-survival-guide", 135, 1), tracked("tales-of-demons-and-gods001", 541, 2),
                      tracked("disastrous-necromancer", 329, 3)]
    result = main.process_website("w-mhp", URL, ALL_RULES)
    assert result["status"] == "ok" and result["error"] is None
    assert result["fallback_run"] is False and result["held_chapters"] == 0
    assert [(r["novel_name"], r["latest_chap"], r["link_tier"]) for r in result["rows"]] == [
        ("the-extra-s-academy-survival-guide", 136.0, 1), ("tales-of-demons-and-gods001", 541.1, 1)]   # 329 is not newer
    assert result["rows"][1]["chapter_url"] == f"{BASE}/manga/tales-of-demons-and-gods001/chapter-541-1"
    assert result["rows"][0]["display_title"] == "The Extra's Academy Survival Guide"
    assert len(result["skipped"]) == 7                                       # the seven cards nobody tracks here


def test_a_page_with_no_cards_is_failed(site):
    site["html"] = "<html></html>"
    result = main.process_website("w-mhp", URL, ALL_RULES)
    assert result["status"] == "failed" and result["rows"] == [] and result["fallback_run"] is None


def test_a_page_whose_markup_changed_is_failed_not_silent(site):
    site["html"] = html().replace("comic-item", "comic-list")                 # every chapter anchor stops matching
    site["novels"] = [tracked("the-extra-s-academy-survival-guide", 135, 1)]
    assert main.process_website("w-mhp", URL, ALL_RULES)["status"] == "failed"
