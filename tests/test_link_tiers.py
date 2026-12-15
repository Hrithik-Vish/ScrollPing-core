"""Site expansion, phase 1: link tiers, the run-level fallback flag, the chapter-jump guard and their rule validation.

  * parsing.resolve_link         one pure function: start at the declared tier, fall back one tier at a time
  * parsing.parse_page           html_li_block sites that declare link_tier get chapter_url + link_tier on every item
  * parsing.fallback_run         True only when the whole listing fell below the starting tier (None: no tiers)
  * main.compilation_fnct*       the max_chapter_jump guard holds a suspicious jump instead of alerting on it
  * main.process_website         held rows make the site 'degraded' with a count-only reason
  * parsing.validate_rules       the new keys: link_tier, chapter_url_from, title_url_template, max_chapter_jump

Inline HTML only: the real saved pages arrive as fixtures with the manhuaplus.top phase.
"""

import copy

import pytest

import main
from src import parsing, telegramMessenger

BASE = "https://manhuaplus.top"
SITE = "https://manhuaplus.top/"

# manhuaplus.top style: "Last update" cards, newest chapter first, the chapter anchor carries the real link
RULES = {
    "mode": "html_li_block",
    "display_name": "Manhuaplus",
    "item_selector": ".center-side .item",
    "identity_selector": "h3 a.jtip",
    "identity_attr": "href",
    "chapter_text_selector": "ul.comic-item li.chapter a",
    "chapter_regex": r"Chapter\s+(\d+(?:\.\d+)?)",
    "chapter_url_from": "chapter_anchor",
    "title_url_template": "/manga/{slug}",
    "link_tier": 1,
    "base_url": BASE,
    "novel_link_patterns": [r"^/manga/(?P<slug>[^/]+)(?:/.*)?$"],
    "title_selector": "h3 a.jtip",
}


def card(slug, chapter_text, chapter_href, title="Some Title"):
    anchor_href = f' href="{chapter_href}"' if chapter_href is not None else ""
    return (
        f'<div class="item"><h3><a class="jtip" href="/manga/{slug}">{title}</a></h3>'
        f'<ul class="comic-item"><li class="chapter"><a{anchor_href}>{chapter_text}</a></li>'
        f'<li class="chapter"><a href="/manga/{slug}/chapter-1">Chapter 1</a></li></ul></div>'
    )


def page(*cards):
    return f'<html><body><div class="center-side">{"".join(cards)}</div></body></html>'


def items_of(*cards, rules=RULES):
    return parsing.parse_page(page(*cards), rules)["items"]


def rules_with(**changes):
    rules = copy.deepcopy(RULES)
    rules.update(changes)
    return rules


# ------------------------------------------------------------------ resolve_link

def test_resolve_link_uses_the_starting_tier_when_it_is_usable():
    urls = {1: f"{BASE}/manga/a/chapter-5", 2: f"{BASE}/manga/a"}
    assert parsing.resolve_link(1, urls, BASE) == (f"{BASE}/manga/a/chapter-5", 1)


def test_resolve_link_falls_back_one_tier_at_a_time():
    assert parsing.resolve_link(1, {1: None, 2: f"{BASE}/manga/a"}, BASE) == (f"{BASE}/manga/a", 2)
    assert parsing.resolve_link(1, {2: f"{BASE}/manga/a"}, BASE) == (f"{BASE}/manga/a", 2)
    assert parsing.resolve_link(1, {}, BASE) == (SITE, 3)
    assert parsing.resolve_link(2, {2: None}, BASE) == (SITE, 3)


def test_resolve_link_never_looks_above_the_starting_tier():
    urls = {1: f"{BASE}/manga/a/chapter-5", 2: f"{BASE}/manga/a"}
    assert parsing.resolve_link(2, urls, BASE) == (f"{BASE}/manga/a", 2)
    assert parsing.resolve_link(3, urls, BASE) == (SITE, 3)


@pytest.mark.parametrize("bad", [
    "https://evil.example/manga/a/chapter-5",          # another host
    "https://evil.com\\@manhuaplus.top/x",             # backslash trick (SA-009)
    "javascript:alert(1)",
    "ftp://manhuaplus.top/x",
    "https://manhuaplus.top/a b",                      # whitespace
    "https://manhuaplus.top/" + "a" * 1000,            # over the length limit
    "", "   ", None, 42,
], ids=["offsite", "backslash", "javascript", "ftp", "space", "too-long", "empty", "blank", "none", "number"])
def test_resolve_link_refuses_an_unusable_candidate(bad):
    assert parsing.resolve_link(1, {1: bad, 2: f"{BASE}/manga/a"}, BASE) == (f"{BASE}/manga/a", 2)


def test_resolve_link_strips_surrounding_whitespace():
    assert parsing.resolve_link(1, {1: f"  {BASE}/manga/a/chapter-5\n"}, BASE) == (f"{BASE}/manga/a/chapter-5", 1)


def test_resolve_link_tier_three_is_the_home_url_even_when_base_has_no_slash():
    assert parsing.resolve_link(1, {}, "https://manhuaplus.top") == ("https://manhuaplus.top/", 3)


def test_the_length_limit_is_the_one_the_messenger_uses():
    assert parsing.MAX_LINK_URL_LEN == telegramMessenger.MAX_URL_LEN


# ------------------------------------------------------------------ parse_page: tiers on html_li_block items

def test_tier_one_link_is_the_chapter_anchors_own_href():
    [item] = items_of(card("tales-of-demons-and-gods001", "Chapter 541.1", "/manga/tales-of-demons-and-gods001/chapter-541-1"))
    assert item["chapter"] == 541.1                                   # the number comes from the text, not the href
    assert item["chapter_url"] == f"{BASE}/manga/tales-of-demons-and-gods001/chapter-541-1"
    assert item["link_tier"] == 1
    assert item["slug"] == "tales-of-demons-and-gods001"


def test_an_absolute_same_site_anchor_href_is_kept():
    [item] = items_of(card("a", "Chapter 7", f"{BASE}/manga/a/chapter-7"))
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/manga/a/chapter-7", 1)


@pytest.mark.parametrize("href", [None, "", "https://other.example/manga/a/chapter-7", "javascript:void(0)"],
                         ids=["no-href", "empty-href", "offsite", "javascript"])
def test_a_chapter_link_that_cannot_be_used_falls_back_to_the_title_page(href):
    [item] = items_of(card("a", "Chapter 7", href))
    assert item["chapter"] == 7.0                                     # the chapter number is never lost
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/manga/a", 2)


def test_starting_at_tier_two_ignores_the_chapter_anchor():
    [item] = items_of(card("a", "Chapter 7", "/manga/a/chapter-7"), rules=rules_with(link_tier=2))
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/manga/a", 2)


def test_starting_at_tier_three_gives_the_home_url():
    [item] = items_of(card("a", "Chapter 7", "/manga/a/chapter-7"), rules=rules_with(link_tier=3))
    assert (item["chapter_url"], item["link_tier"]) == (SITE, 3)


def test_without_a_title_template_the_fallback_goes_straight_to_the_home_url():
    rules = rules_with()
    del rules["title_url_template"]
    [item] = items_of(card("a", "Chapter 7", None), rules=rules)
    assert (item["chapter_url"], item["link_tier"]) == (SITE, 3)


def test_the_slug_is_url_encoded_in_the_title_link():
    [item] = items_of(card("caf\u00e9", "Chapter 7", None))
    assert item["chapter_url"] == f"{BASE}/manga/caf%C3%A9" and item["link_tier"] == 2


def test_an_item_without_a_readable_number_gets_no_link_and_is_not_scored():
    parsed = parsing.parse_page(page(card("a", "Prologue", "/manga/a/chapter-0")), RULES)
    [item] = parsed["items"]
    assert item["chapter"] is None and "chapter_url" not in item and "link_tier" not in item
    assert parsed["diagnostics"]["link_items"] == 0


def test_a_site_without_link_tier_gets_no_tier_fields_and_no_tier_diagnostics():
    rules = rules_with()
    del rules["link_tier"]
    parsed = parsing.parse_page(page(card("a", "Chapter 7", "/manga/a/chapter-7")), rules)
    assert "chapter_url" not in parsed["items"][0] and "link_tier" not in parsed["items"][0]
    assert "link_items" not in parsed["diagnostics"] and "link_fallbacks" not in parsed["diagnostics"]
    assert parsing.fallback_run(parsed["diagnostics"]) is None


@pytest.mark.parametrize("bad", [0, 4, "1", 1.0, True, None], ids=["zero", "four", "text", "float", "bool", "none"])
def test_a_broken_link_tier_value_means_no_tiers_instead_of_a_crash(bad):
    parsed = parsing.parse_page(page(card("a", "Chapter 7", "/manga/a/chapter-7")), rules_with(link_tier=bad))
    assert "chapter_url" not in parsed["items"][0]
    assert "link_items" not in parsed["diagnostics"]


# ------------------------------------------------------------------ the run-level fallback flag

def diagnostics_of(*cards):
    return parsing.parse_page(page(*cards), RULES)["diagnostics"]


def test_scored_counts_cover_every_item_with_a_number():
    d = diagnostics_of(card("a", "Chapter 1", "/manga/a/chapter-1"), card("b", "Chapter 2", None), card("c", "Prologue", None))
    assert (d["link_items"], d["link_fallbacks"]) == (2, 1)


def test_the_flag_is_false_when_at_least_one_item_kept_the_starting_tier():
    d = diagnostics_of(card("a", "Chapter 1", "/manga/a/chapter-1"), card("b", "Chapter 2", None))
    assert parsing.fallback_run(d) is False


def test_the_flag_is_true_when_every_item_fell_back():
    d = diagnostics_of(card("a", "Chapter 1", None), card("b", "Chapter 2", None), card("c", "Chapter 3", ""))
    assert parsing.fallback_run(d) is True


def test_the_flag_is_none_when_nothing_was_scored():
    assert parsing.fallback_run({"link_items": 0, "link_fallbacks": 0}) is None      # no evidence: the streak is left alone


def test_the_flag_is_none_for_missing_diagnostics():
    assert parsing.fallback_run({"items": 3}) is None
    assert parsing.fallback_run(None) is None


# ------------------------------------------------------------------ compile: rows carry the resolved link and tier

@pytest.fixture
def novels():
    return {
        "a": {"id": 1, "latest_chap": 5, "chapter_url": "old", "web_id": "w"},
        "b": {"id": 2, "latest_chap": 10, "chapter_url": "old", "web_id": "w"},
    }


def test_tiered_rows_use_the_resolved_link_and_report_their_tier(novels):
    items = items_of(card("a", "Chapter 6", "/manga/a/chapter-6"), card("b", "Chapter 11", None))
    rows, skipped = main.compilation_fnct_li_block(items, novels, RULES)
    assert skipped == []
    assert [(r["novel_name"], r["chapter_url"], r["link_tier"]) for r in rows] == [
        ("a", f"{BASE}/manga/a/chapter-6", 1),
        ("b", f"{BASE}/manga/b", 2),
    ]


def test_tiered_compile_needs_no_chapter_url_template(novels):
    assert "chapter_url_template" not in RULES
    rows, _ = main.compilation_fnct_li_block(items_of(card("a", "Chapter 6", "/manga/a/chapter-6")), novels, RULES)
    assert len(rows) == 1


def test_a_sub_chapter_keeps_the_sites_own_hyphen_in_the_link(novels):
    rows, _ = main.compilation_fnct_li_block(items_of(card("a", "Chapter 541.1", "/manga/a/chapter-541-1")), novels, RULES)
    assert rows[0]["latest_chap"] == 541.1 and rows[0]["chapter_url"].endswith("/chapter-541-1")


# ------------------------------------------------------------------ the chapter-jump guard

def jump_rules(limit=100):
    return rules_with(max_chapter_jump=limit)


def run_guard(stored, new, limit=100, compile_fnct=main.compilation_fnct_li_block):
    novels = {"a": {"id": 1, "latest_chap": stored, "chapter_url": "old", "web_id": "w"}}
    held = []
    rows, _ = compile_fnct(items_of(card("a", f"Chapter {new}", "/manga/a/x", title="Lookism")), novels, jump_rules(limit), held=held)
    return rows, held


def test_exactly_the_limit_above_passes():
    rows, held = run_guard(stored=50, new=150)
    assert [r["latest_chap"] for r in rows] == [150.0] and held == []


def test_one_more_than_the_limit_is_held_and_nothing_is_queued():
    rows, held = run_guard(stored=50, new=151)
    assert rows == []
    assert held == [{"novel_name": "a", "title": "Lookism", "stored": 50.0, "new": 151.0}]


def test_a_decimal_just_over_the_limit_is_held():
    rows, held = run_guard(stored=50, new=150.5)
    assert rows == [] and len(held) == 1


def test_a_stored_zero_is_guarded_too():
    rows, held = run_guard(stored=0, new=150)
    assert rows == [] and len(held) == 1


def test_a_stored_minus_one_means_not_scraped_yet_and_is_exempt():
    rows, held = run_guard(stored=-1, new=900)
    assert [r["latest_chap"] for r in rows] == [900.0] and held == []


def test_a_normal_small_step_is_not_held():
    rows, held = run_guard(stored=50, new=51)
    assert len(rows) == 1 and held == []


def test_the_guard_is_off_without_max_chapter_jump(novels):
    items = items_of(card("a", "Chapter 5000", "/manga/a/x"))
    held = []
    rows, _ = main.compilation_fnct_li_block(items, novels, RULES, held=held)
    assert len(rows) == 1 and held == []


def test_a_held_row_does_not_stop_the_other_novels(novels):
    items = items_of(card("a", "Chapter 900", "/manga/a/x"), card("b", "Chapter 11", "/manga/b/x"))
    held = []
    rows, _ = main.compilation_fnct_li_block(items, novels, jump_rules(), held=held)
    assert [r["novel_name"] for r in rows] == ["b"] and [h["novel_name"] for h in held] == ["a"]


def test_the_guard_works_without_a_held_list_too(novels):
    rows, _ = main.compilation_fnct_li_block(items_of(card("a", "Chapter 900", "/manga/a/x")), novels, jump_rules())
    assert rows == []


def test_the_guard_also_covers_plain_html_sites():
    rules = {"mode": "html", "segment_count": 3, "chapter_regex": r"chapter[/-](\d+(\.\d+)?)",
             "base_url": "https://hivetoons.org", "max_chapter_jump": 100}
    items = parsing.parse_page('<a href="/series/solo/chapter-900">x</a>', rules)["items"]
    novels = {"solo": {"id": 1, "latest_chap": 10, "chapter_url": "old", "web_id": "w"}}
    held = []
    rows, _ = main.compilation_fnct(items, novels, rules, held=held)
    assert rows == [] and len(held) == 1


def test_the_guard_keeps_no_state_so_a_fixed_number_alerts_normally_next_run():
    novels = {"a": {"id": 1, "latest_chap": 50, "chapter_url": "old", "web_id": "w"}}
    rules = jump_rules()
    rows, _ = main.compilation_fnct_li_block(items_of(card("a", "Chapter 9999", "/manga/a/x")), novels, rules)
    assert rows == []
    rows, _ = main.compilation_fnct_li_block(items_of(card("a", "Chapter 51", "/manga/a/x")), novels, rules)
    assert [r["latest_chap"] for r in rows] == [51.0]


# ------------------------------------------------------------------ process_website

@pytest.fixture
def site(monkeypatch):
    state = {"html": "", "novels": []}
    monkeypatch.setattr(main.fetching, "fetch_html", lambda url: state["html"])
    monkeypatch.setattr(main.database, "fetch_novels", lambda site_id: state["novels"])
    return state


def tracked(slug, latest, novel_id=1):
    return {"id": novel_id, "novel_name": slug, "latest_chap": latest, "chapter_url": "old", "web_id": "w-mhp"}


def test_process_website_reports_the_fallback_flag_and_tiered_rows(site):
    site["html"] = page(card("a", "Chapter 6", "/manga/a/chapter-6"), card("b", "Chapter 3", None))
    site["novels"] = [tracked("a", 5)]
    result = main.process_website("w-mhp", SITE, {SITE: RULES})
    assert result["status"] == "ok" and result["error"] is None
    assert result["fallback_run"] is False and result["held_chapters"] == 0
    assert [(r["chapter_url"], r["link_tier"]) for r in result["rows"]] == [(f"{BASE}/manga/a/chapter-6", 1)]


def test_process_website_flags_a_run_where_every_item_fell_back_but_stays_ok(site):
    site["html"] = page(card("a", "Chapter 6", None), card("b", "Chapter 3", None))
    site["novels"] = [tracked("a", 5)]
    result = main.process_website("w-mhp", SITE, {SITE: RULES})
    assert result["fallback_run"] is True
    assert result["status"] == "ok"              # the 3-runs-in-a-row rule is the database's job (phase 2)
    assert result["rows"][0]["link_tier"] == 2


def test_process_website_has_no_flag_for_a_site_without_tiers(site):
    rules = rules_with()
    del rules["link_tier"]
    rules["chapter_url_template"] = "/manga/{slug}/chapter-{chapter}"
    site["html"] = page(card("a", "Chapter 6", None))
    site["novels"] = [tracked("a", 5)]
    result = main.process_website("w-mhp", SITE, {SITE: rules})
    assert result["fallback_run"] is None


def test_process_website_has_no_flag_when_the_fetch_failed(site):
    site["html"] = ""
    result = main.process_website("w-mhp", SITE, {SITE: RULES})
    assert result["status"] == "failed" and result["fallback_run"] is None


def test_held_jumps_make_the_site_degraded_with_a_count_only_reason(site, capsys):
    site["html"] = page(card("a", "Chapter 900", "/manga/a/x", title="Secret Title"), card("b", "Chapter 11", "/manga/b/x"))
    site["novels"] = [tracked("a", 5, 1), tracked("b", 10, 2)]
    result = main.process_website("w-mhp", SITE, {SITE: jump_rules()})
    assert result["status"] == "degraded" and result["held_chapters"] == 1
    assert result["error"] == "1 chapter jump(s) held back"
    assert "Secret Title" not in result["error"]
    assert [r["novel_name"] for r in result["rows"]] == ["b"]
    printed = capsys.readouterr().out
    assert "held back: Secret Title (stored 5, scraped 900)" in printed      # examples go to the log only


def test_held_jumps_add_to_an_existing_degraded_reason(site):
    # a title selector that matches nothing -> "no titles found", then a held jump on top
    rules = rules_with(max_chapter_jump=100, title_selector=".nothing")
    site["html"] = page(card("a", "Chapter 900", "/manga/a/x"))
    site["novels"] = [tracked("a", 5)]
    result = main.process_website("w-mhp", SITE, {SITE: rules})
    assert result["status"] == "degraded"
    assert result["error"] == "no titles found; 1 chapter jump(s) held back"


def test_only_a_few_held_examples_are_printed(site, capsys):
    cards = [card(f"n{i}", "Chapter 900", "/manga/x/y") for i in range(5)]
    site["html"] = page(*cards)
    site["novels"] = [tracked(f"n{i}", 5, i + 1) for i in range(5)]
    result = main.process_website("w-mhp", SITE, {SITE: jump_rules()})
    assert result["held_chapters"] == 5 and result["error"] == "5 chapter jump(s) held back"
    assert capsys.readouterr().out.count("held back:") == main.MAX_PRINTED_HELD


def test_no_held_jumps_leaves_the_status_alone(site):
    site["html"] = page(card("a", "Chapter 6", "/manga/a/x"))
    site["novels"] = [tracked("a", 5)]
    result = main.process_website("w-mhp", SITE, {SITE: jump_rules()})
    assert result["status"] == "ok" and result["error"] is None and result["held_chapters"] == 0


# ------------------------------------------------------------------ validate_rules

def problems_for(rules):
    return parsing.validate_rules({SITE: rules})


def test_the_tiered_li_block_rule_is_valid():
    assert problems_for(copy.deepcopy(RULES)) == []


def test_chapter_url_from_replaces_the_chapter_url_template():
    assert "chapter_url_template" not in RULES and problems_for(copy.deepcopy(RULES)) == []


def test_without_chapter_url_from_the_template_is_still_required():
    rules = rules_with()
    del rules["chapter_url_from"], rules["link_tier"], rules["title_url_template"]
    assert any("chapter_url_template" in p for p in problems_for(rules))


def test_a_present_but_wrong_chapter_url_template_is_still_reported():
    rules = rules_with(chapter_url_template="/reader/{slug}")
    assert any("chapter_url_template" in p for p in problems_for(rules))


@pytest.mark.parametrize("bad", [0, 4, -1, "1", 1.0, True, None], ids=["zero", "four", "neg", "text", "float", "bool", "none"])
def test_link_tier_must_be_1_2_or_3(bad):
    assert any("link_tier must be 1, 2 or 3" in p for p in problems_for(rules_with(link_tier=bad)))


@pytest.mark.parametrize("tier", [1, 2, 3])
def test_every_link_tier_value_is_accepted(tier):
    assert problems_for(rules_with(link_tier=tier)) == []


def test_link_tier_is_not_supported_for_plain_html_sites_yet():
    rules = {"mode": "html", "display_name": "Hive", "segment_count": 3, "chapter_regex": r"chapter[/-](\d+)",
             "base_url": "https://hivetoons.org", "novel_link_patterns": [r"^/series/(?P<slug>[^/]+)$"],
             "title_selector": "a", "link_tier": 3}
    assert any("not supported for this mode" in p for p in parsing.validate_rules({"https://hivetoons.org/": rules}))


def test_tier_one_needs_chapter_url_from():
    rules = rules_with()
    del rules["chapter_url_from"]
    rules["chapter_url_template"] = "/manga/{slug}/chapter-{chapter}"
    assert any("link_tier 1 needs chapter_url_from" in p for p in problems_for(rules))


@pytest.mark.parametrize("tier", [1, 2])
def test_tiers_one_and_two_need_a_title_url_template(tier):
    rules = rules_with(link_tier=tier)
    del rules["title_url_template"]
    assert any("needs title_url_template" in p for p in problems_for(rules))


def test_tier_three_needs_neither_source():
    rules = rules_with(link_tier=3)
    del rules["title_url_template"], rules["chapter_url_from"]
    rules["chapter_url_template"] = "/manga/{slug}/chapter-{chapter}"
    assert problems_for(rules) == []


@pytest.mark.parametrize("bad", ["/manga/", "/manga/{}", "/manga/{slug}/{chapter}", "/manga/{slug", "", None, 5],
                         ids=["no-field", "positional", "other-field", "unclosed", "empty", "none", "number"])
def test_title_url_template_must_hold_slug_and_nothing_else(bad):
    assert any("title_url_template" in p for p in problems_for(rules_with(title_url_template=bad)))


def test_chapter_url_from_only_knows_chapter_anchor():
    assert any("chapter_url_from" in p for p in problems_for(rules_with(chapter_url_from="chapter_text")))


@pytest.mark.parametrize("bad", [0, -5, 1.5, "100", True, None], ids=["zero", "neg", "float", "text", "bool", "none"])
def test_max_chapter_jump_must_be_a_positive_whole_number(bad):
    assert any("max_chapter_jump" in p for p in problems_for(rules_with(max_chapter_jump=bad)))


def test_max_chapter_jump_is_valid_on_html_and_li_block_sites():
    assert problems_for(rules_with(max_chapter_jump=100)) == []
    hive = {"mode": "html", "display_name": "Hive", "segment_count": 3, "chapter_regex": r"chapter[/-](\d+)",
            "base_url": "https://hivetoons.org", "novel_link_patterns": [r"^/series/(?P<slug>[^/]+)$"],
            "title_selector": "a", "max_chapter_jump": 100}
    assert parsing.validate_rules({"https://hivetoons.org/": hive}) == []


def test_the_shipped_rules_file_still_validates():
    import json
    from pathlib import Path
    rules = json.loads((Path(__file__).resolve().parent.parent / "site_parse_rules.json").read_text(encoding="utf-8"))
    assert parsing.validate_rules(rules) == []
