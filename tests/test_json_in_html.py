"""Site expansion, phase 4: the json_in_html mode (data in JSON inside a <script> tag).

Generic behaviour of the mode, with small inline JSON; the real flamecomics page is in test_flamecomics.py:
  * finding the list by what a block says (never by position) and failing loudly when it is not there
  * reading the highest chapter of each entry, with hostile or odd values (SA-005 / SA-008 / SA-009 style)
  * link tiers built from the JSON (token -> tier 1, title page -> tier 2, home -> tier 3)
  * the compile step, the jump guard and process_website for this mode
  * validate_rules for the json_source block
"""

import copy
import json

import pytest

import main
from src import parsing

BASE = "https://example.test"

RULES = {
    "mode": "json_in_html",
    "display_name": "Example",
    "base_url": BASE,
    "novel_link_patterns": [r"^/series/(?P<slug>\d+)(?:/.*)?$"],
    "link_tier": 1,
    "title_url_template": "/series/{slug}",
    "json_source": {
        "script_selector": "script#__NEXT_DATA__",
        "list_path": ["props", "blocks", {"where": {"title": "Latest"}}, "series"],
        "slug_field": "series_id",
        "title_field": "title",
        "chapter_list_field": "chapters",
        "chapter_field": "chapter",
        "chapter_token_field": "token",
        "chapter_url_template": "/series/{slug}/{token}",
    },
}


def rules_with(**changes):
    rules = copy.deepcopy(RULES)
    rules.update(changes)
    return rules


def series(series_id, chapters=("5.00",), title="A Title", **extra):
    entry = {"series_id": series_id, "title": title,
             "chapters": [{"chapter": c, "token": f"tok{i}"} for i, c in enumerate(chapters)]}
    entry.update(extra)
    return entry


def page_of(entries, block_title="Latest", before=()):
    """A page whose JSON holds `before` blocks (decoys) and then the block with these entries."""
    blocks = list(before) + [{"title": block_title, "series": entries}]
    return page_json({"props": {"blocks": blocks}})


def page_json(data, script_id="__NEXT_DATA__"):
    text = json.dumps(data) if not isinstance(data, str) else data
    return f'<html><head><script id="{script_id}" type="application/json">{text}</script></head><body></body></html>'


def parse(html, rules=RULES):
    return parsing.parse_page(html, rules)


# ------------------------------------------------------------------ finding the list

def test_the_block_is_found_by_its_title_not_by_its_position():
    decoy = {"title": "Popular", "series": [series(999, ("1.00",), "Decoy")]}
    result = parse(page_of([series(157, ("85.00",))], before=[decoy]))
    assert [(i["slug"], i["chapter"]) for i in result["items"]] == [("157", 85.0)]
    assert result["diagnostics"]["json"] == "ok"


def test_a_renamed_block_fails_loudly_instead_of_reading_another_one():
    decoy = {"title": "Popular", "series": [series(999, ("1.00",))]}
    result = parse(page_of([series(157)], block_title="Newest", before=[decoy]))
    assert result["items"] == [] and result["diagnostics"]["json"] == "missing"
    assert parsing.classify_site(result["diagnostics"], True, None) == "failed"
    assert main._status_error("failed", result["diagnostics"]) == "page data not found (script, block or entries missing)"


@pytest.mark.parametrize("html", [
    "<html><body>no script at all</body></html>",
    page_json({"props": {}}, script_id="other"),                      # the named script is not there
    page_json("{not json"),                                             # not JSON
    page_json("[1, 2, 3]"),                                             # JSON, but not the expected shape
    page_json({"props": {"blocks": "text"}}),                           # a step lands on the wrong type
    page_json({"props": {"blocks": [{"title": "Latest", "series": "text"}]}}),   # the list is not a list
    page_json({"props": {"blocks": [{"title": "Latest"}]}}),            # the list key is missing
    page_json({"props": {"blocks": []}}),                               # no block at all
    page_json("null"),
], ids=["no-script", "other-script", "bad-json", "wrong-shape", "wrong-type", "list-not-list", "no-list-key", "no-block", "null"])
def test_missing_or_unexpected_data_is_missing_not_a_crash(html):
    result = parse(html)
    assert result["items"] == [] and result["diagnostics"]["json"] == "missing"


def test_very_deeply_nested_json_is_missing_not_a_crash():
    result = parse(page_json("[" * 200000))
    assert result["items"] == [] and result["diagnostics"]["json"] == "missing"


def test_an_empty_list_is_ok_json_but_has_no_items():
    result = parse(page_of([]))
    assert result["items"] == [] and result["diagnostics"]["json"] == "ok"
    assert parsing.classify_site(result["diagnostics"], True, None) == "failed"
    assert main._status_error("failed", result["diagnostics"]) == "no chapter items found"


def test_the_first_matching_block_wins_when_a_title_appears_twice():
    blocks = [{"title": "Latest", "series": [series(1, ("2.00",))]}, {"title": "Latest", "series": [series(2, ("3.00",))]}]
    assert [i["slug"] for i in parse(page_json({"props": {"blocks": blocks}}))["items"]] == ["1"]


def test_where_matches_on_type_too():
    blocks = [{"title": 1, "series": [series(1)]}]
    rules = rules_with(json_source={**RULES["json_source"], "list_path": ["props", "blocks", {"where": {"title": True}}, "series"]})
    assert parse(page_json({"props": {"blocks": blocks}}), rules)["diagnostics"]["json"] == "missing"     # 1 is not True


# ------------------------------------------------------------------ chapters

def test_the_highest_chapter_counts_wherever_it_is_in_the_list():
    item, = parse(page_of([series(7, ("10.00", "12.00", "11.00"))]))["items"]
    assert item["chapter"] == 12.0 and item["chapter_text"] == "12"
    assert item["chapter_url"] == f"{BASE}/series/7/tok1"          # the token of the highest chapter, not the first


def test_the_decimals_and_the_text_come_from_the_number_as_written():
    item, = parse(page_of([series(7, ("12.50", "11.00"))]))["items"]
    assert (item["chapter"], item["chapter_text"]) == (12.5, "12.50")      # text kept as the site wrote it


def test_numbers_may_be_json_numbers_too():
    entry = {"series_id": 7, "title": "T", "chapters": [{"chapter": 12, "token": "a"}, {"chapter": 12.5, "token": "b"}]}
    item, = parse(page_of([entry]))["items"]
    assert (item["chapter"], item["chapter_text"]) == (12.5, "12.5") and item["chapter_url"].endswith("/7/b")


@pytest.mark.parametrize("bad", ["99999999", "-1", "NaN", "inf", "1e999", 10 ** 12])
def test_a_number_the_database_cannot_hold_is_dropped_and_counted(bad):
    result = parse(page_of([series(7, (bad,)), series(8, ("5.00",))]))
    assert [i["slug"] for i in result["items"]] == ["8"]
    assert result["diagnostics"]["invalid_chapters"] == 1
    assert parsing.classify_site(result["diagnostics"], True, None) == "degraded"


@pytest.mark.parametrize("bad", ["abc", "", None, True, [], {}, "ten"])
def test_something_that_is_not_a_number_is_skipped_not_counted_as_invalid(bad):
    result = parse(page_of([series(7, (bad,)), series(8, ("5.00",)), series(9, ("6.00",))]))
    assert [i["slug"] for i in result["items"]] == ["8", "9"]
    assert "invalid_chapters" not in result["diagnostics"] and result["diagnostics"]["skipped_entries"] == 1


def test_a_valid_chapter_next_to_an_invalid_one_still_counts():
    item, = parse(page_of([series(7, ("99999999", "5.00"))]))["items"]
    assert item["chapter"] == 5.0


def test_an_entry_with_no_chapter_list_is_skipped():
    entries = [{"series_id": 7, "title": "T"}, {"series_id": 8, "title": "T", "chapters": "x"}, series(9)]
    result = parse(page_of(entries + [series(10), series(11)]))
    assert [i["slug"] for i in result["items"]] == ["9", "10", "11"]


def test_a_chapter_that_is_not_an_object_is_ignored():
    entry = {"series_id": 7, "title": "T", "chapters": [5, None, {"chapter": "6.00", "token": "t"}]}
    item, = parse(page_of([entry]))["items"]
    assert item["chapter"] == 6.0


# ------------------------------------------------------------------ slugs

@pytest.mark.parametrize("raw, slug", [(157, "157"), ("157", "157"), (" 157 ", "157"), ("ABC", "abc")])
def test_usable_slugs_become_the_lowercase_text(raw, slug):
    item, = parse(page_of([series(raw)]))["items"]
    assert item["slug"] == slug


@pytest.mark.parametrize("raw", [True, None, 1.5, [], {}, "", "   ", "1 5", "a\nb"])
def test_unusable_slugs_are_skipped(raw):
    result = parse(page_of([series(raw), series(8), series(9)]))
    assert [i["slug"] for i in result["items"]] == ["8", "9"]


def test_an_entry_that_is_not_an_object_is_skipped():
    result = parse(page_of([1, "x", None, series(8), series(9), series(10)]))
    assert [i["slug"] for i in result["items"]] == ["8", "9", "10"]


def test_most_entries_unusable_means_the_data_is_missing():
    result = parse(page_of([series(None), series(None), series(8)]))
    assert result["items"] == [] and result["diagnostics"]["json"] == "missing"


def test_exactly_half_unusable_is_still_accepted():
    result = parse(page_of([series(None), series(8)]))
    assert [i["slug"] for i in result["items"]] == ["8"] and result["diagnostics"]["json"] == "ok"


def test_only_the_first_entries_are_read():
    entries = [series(n) for n in range(1, parsing.MAX_JSON_ITEMS + 501)]
    assert len(parse(page_of(entries))["items"]) == parsing.MAX_JSON_ITEMS


# ------------------------------------------------------------------ titles

def test_titles_are_cleaned_and_collected():
    result = parse(page_of([series(7, title="  Spaced \n  Out  Title ")]))
    assert result["titles"] == {"7": "Spaced Out Title"} and result["items"][0]["title"] == "Spaced Out Title"
    assert result["diagnostics"]["titles"] == 1


def test_no_titles_at_all_is_degraded_not_failed():
    result = parse(page_of([series(7, title=""), series(8, title=None)]))
    assert result["titles"] == {} and parsing.classify_site(result["diagnostics"], True, None) == "degraded"


# ------------------------------------------------------------------ links and tiers

def test_tier_one_is_the_template_with_the_token_of_the_highest_chapter():
    item, = parse(page_of([series(157, ("85.00",))]))["items"]
    assert (item["chapter_url"], item["link_tier"], item["href"]) == (f"{BASE}/series/157/tok0",) * 1 + (1, f"{BASE}/series/157/tok0")


@pytest.mark.parametrize("token", [None, "", "   ", True, [], {}])
def test_a_missing_token_falls_back_to_the_title_page_and_keeps_the_number(token):
    entry = {"series_id": 157, "title": "T", "chapters": [{"chapter": "85.00", "token": token}]}
    item, = parse(page_of([entry]))["items"]
    assert (item["chapter"], item["chapter_url"], item["link_tier"]) == (85.0, f"{BASE}/series/157", 2)


def test_a_token_is_quoted_so_it_cannot_change_the_link():
    entry = {"series_id": 157, "title": "T", "chapters": [{"chapter": "1.00", "token": "../../x?y=1#z/ @evil"}]}
    item, = parse(page_of([entry]))["items"]
    assert item["link_tier"] == 1
    path = item["chapter_url"][len(BASE):]
    assert path.startswith("/series/157/") and "?" not in path and "#" not in path and " " not in path and "@" not in path
    assert path.count("/") == 3                                         # the token's own slashes are encoded


def test_a_slug_is_quoted_in_the_links():
    item, = parse(page_of([series("a/b?c", ("1.00",))]))["items"]
    assert "?" not in item["chapter_url"] and item["chapter_url"].startswith(f"{BASE}/series/a%2Fb%3Fc/")


def test_a_template_that_points_off_site_is_refused_and_the_next_tier_is_used():
    source = {**RULES["json_source"], "chapter_url_template": "https://evil.example/{slug}/{token}"}
    item, = parse(page_of([series(157)]), rules_with(json_source=source))["items"]
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/series/157", 2)


def test_starting_at_tier_two_ignores_the_token():
    item, = parse(page_of([series(157)]), rules_with(link_tier=2))["items"]
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/series/157", 2)


def test_starting_at_tier_three_gives_the_home_url():
    item, = parse(page_of([series(157)]), rules_with(link_tier=3))["items"]
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/", 3)


def test_a_site_with_no_chapter_list_reads_the_number_from_the_entry_itself():
    source = {"script_selector": "script#initial-data", "list_path": ["items"], "slug_field": "hid",
              "title_field": "title", "chapter_field": "latestChapter"}
    rules = rules_with(link_tier=2, title_url_template="/title/{slug}", json_source=source)
    html = page_json({"items": [{"hid": "e35qr", "title": "T", "latestChapter": 638.6}]}, script_id="initial-data")
    item, = parse(html, rules)["items"]
    assert (item["slug"], item["chapter"], item["chapter_text"]) == ("e35qr", 638.6, "638.6")
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/title/e35qr", 2)


def test_the_run_flag_follows_the_tiers():
    ok = parse(page_of([series(1), series(2)]))["diagnostics"]
    assert parsing.fallback_run(ok) is False
    entry = {"series_id": 3, "title": "T", "chapters": [{"chapter": "1.00"}]}
    fell = parse(page_of([entry, dict(entry, series_id=4)]))["diagnostics"]
    assert parsing.fallback_run(fell) is True


# ------------------------------------------------------------------ compile and process_website

@pytest.fixture
def novels():
    return {"157": {"id": 1, "latest_chap": 84, "chapter_url": "old", "web_id": "w"},
            "8": {"id": 2, "latest_chap": 5, "chapter_url": "old", "web_id": "w"}}


def test_a_new_chapter_makes_a_row_with_the_resolved_link_and_tier(novels):
    items = parse(page_of([series(157, ("85.00",), "Third Prince"), series(8, ("5.00",))]))["items"]
    rows, skipped = main.compilation_fnct(items, novels, RULES)
    assert skipped == []
    assert rows == [{"id": 1, "novel_name": "157", "latest_chap": 85.0, "chapter_url": f"{BASE}/series/157/tok0", "link_tier": 1,
                     "display_title": "Third Prince", "access_state": "free", "unlock_at": None, "web_id": "w"}]


def test_the_highest_duplicate_wins(novels):
    items = parse(page_of([series(157, ("85.00",)), series(157, ("86.00",))]))["items"]
    rows, _ = main.compilation_fnct(items, novels, RULES)
    assert [r["latest_chap"] for r in rows] == [86.0]


def test_the_jump_guard_applies_to_this_mode_too(novels):
    items = parse(page_of([series(157, ("900.00",))]))["items"]
    held = []
    rows, _ = main.compilation_fnct(items, novels, rules_with(max_chapter_jump=100), held=held)
    assert rows == [] and [h["novel_name"] for h in held] == ["157"]


@pytest.fixture
def site(monkeypatch):
    state = {"html": "", "novels": []}
    monkeypatch.setattr(main.fetching, "fetch_html", lambda url: state["html"])
    monkeypatch.setattr(main.database, "fetch_novels", lambda site_id: state["novels"])
    return state


URL = "https://example.test/"


def tracked(slug, latest, novel_id=1):
    return {"id": novel_id, "novel_name": slug, "latest_chap": latest, "chapter_url": "old", "web_id": "w-x"}


def test_json_in_html_is_a_supported_mode():
    assert "json_in_html" in main.SUPPORTED_MODES and "json_in_html" in parsing.KNOWN_MODES


def test_process_website_runs_the_whole_pipeline(site):
    site["html"] = page_of([series(157, ("85.00",)), series(8, ("5.00",))])
    site["novels"] = [tracked("157", 84), tracked("8", 5, 2)]
    result = main.process_website("w-x", URL, {URL: RULES})
    assert result["status"] == "ok" and result["error"] is None and result["fallback_run"] is False
    assert [(r["novel_name"], r["latest_chap"], r["link_tier"]) for r in result["rows"]] == [("157", 85.0, 1)]


def test_process_website_fails_with_a_clear_reason_when_the_block_is_gone(site):
    site["html"] = page_of([series(157)], block_title="Newest")
    site["novels"] = [tracked("157", 1)]
    result = main.process_website("w-x", URL, {URL: RULES})
    assert result["status"] == "failed" and result["error"] == "page data not found (script, block or entries missing)"
    assert result["rows"] == [] and result["fallback_run"] is None


def test_process_website_degrades_when_titles_vanish(site):
    site["html"] = page_of([series(157, ("85.00",), title=None)])
    site["novels"] = [tracked("157", 84)]
    result = main.process_website("w-x", URL, {URL: RULES})
    assert result["status"] == "degraded" and result["error"] == "no titles found" and len(result["rows"]) == 1


def test_process_website_flags_a_run_where_every_link_fell_back(site):
    entry = {"series_id": 157, "title": "T", "chapters": [{"chapter": "85.00"}]}
    site["html"] = page_of([entry])
    site["novels"] = [tracked("157", 84)]
    result = main.process_website("w-x", URL, {URL: RULES})
    assert result["fallback_run"] is True and result["status"] == "ok" and result["rows"][0]["link_tier"] == 2


def test_held_jumps_degrade_a_json_site(site):
    site["html"] = page_of([series(157, ("900.00",))])
    site["novels"] = [tracked("157", 84)]
    result = main.process_website("w-x", URL, {URL: rules_with(max_chapter_jump=100)})
    assert result["status"] == "degraded" and result["held_chapters"] == 1 and result["rows"] == []


# ------------------------------------------------------------------ validate_rules

def problems(rules):
    return parsing.validate_rules({URL: rules})


def test_a_complete_json_rule_is_valid():
    assert problems(copy.deepcopy(RULES)) == []


def test_no_chapter_regex_is_needed_for_this_mode():
    assert "chapter_regex" not in RULES and problems(copy.deepcopy(RULES)) == []


def test_a_json_site_needs_link_tier():
    rules = copy.deepcopy(RULES)
    del rules["link_tier"]
    assert any("needs link_tier" in p for p in problems(rules))


def test_json_source_is_required():
    rules = copy.deepcopy(RULES)
    del rules["json_source"]
    assert any("json_source is missing" in p for p in problems(rules))


@pytest.mark.parametrize("field", ["script_selector", "list_path", "slug_field", "title_field", "chapter_field"])
def test_each_required_json_source_field_is_checked(field):
    source = {k: v for k, v in RULES["json_source"].items() if k != field}
    assert any(field in p for p in problems(rules_with(json_source=source)))


@pytest.mark.parametrize("selector", ["", "   ", "script[", None, 5])
def test_the_script_selector_must_be_a_valid_selector(selector):
    assert any("script_selector" in p for p in problems(rules_with(json_source={**RULES["json_source"], "script_selector": selector})))


@pytest.mark.parametrize("steps", [[], "props", None, ["a"] * (parsing.MAX_JSON_STEPS + 1), [""], [5], [{}], [{"where": {}}],
                                   [{"where": "x"}], [{"where": {"t": [1]}}], [{"where": {"t": 1}, "extra": 1}], [{"key": "x"}]])
def test_list_path_steps_must_be_keys_or_where_objects(steps):
    assert any("list_path" in p for p in problems(rules_with(json_source={**RULES["json_source"], "list_path": steps})))


def test_where_values_may_be_text_numbers_booleans_or_null():
    steps = ["a", {"where": {"t": "x", "n": 1, "f": 1.5, "b": True, "z": None}}, "series"]
    assert problems(rules_with(json_source={**RULES["json_source"], "list_path": steps})) == []


@pytest.mark.parametrize("template", ["/series/{slug}", "/series/{token}", "/series/{slug}/{token}/{other}", "/s/{slug}/{}", "", None, 5])
def test_chapter_url_template_needs_slug_and_token_only(template):
    if template == "/series/{slug}/{token}":
        pytest.skip("that is the valid one")
    assert any("chapter_url_template" in p for p in problems(rules_with(json_source={**RULES["json_source"], "chapter_url_template": template})))


def test_a_token_template_needs_the_token_field():
    source = {k: v for k, v in RULES["json_source"].items() if k != "chapter_token_field"}
    assert any("chapter_token_field" in p for p in problems(rules_with(json_source=source)))


def test_tier_one_needs_the_token_template_and_field():
    source = {k: v for k, v in RULES["json_source"].items() if k not in ("chapter_url_template", "chapter_token_field")}
    assert any("link_tier 1 needs json_source" in p for p in problems(rules_with(json_source=source)))
    assert problems(rules_with(json_source=source, link_tier=2)) == []


def test_tiers_one_and_two_need_a_title_template():
    rules = copy.deepcopy(RULES)
    del rules["title_url_template"]
    assert any("needs title_url_template" in p for p in problems(rules))


def test_lock_settings_are_not_supported_for_this_mode():
    assert any("not supported for json_in_html" in p for p in problems(rules_with(lock_badge={"locked_class": "x", "marker_selector": "a"})))


def test_a_json_site_still_needs_its_add_patterns_and_names():
    rules = copy.deepcopy(RULES)
    del rules["novel_link_patterns"], rules["display_name"]
    found = problems(rules)
    assert any("novel_link_patterns" in p for p in found) and any("display_name" in p for p in found)


def test_the_mangadex_placeholder_mode_is_still_skipped():
    assert parsing.validate_rules({"https://x/": {"mode": "json"}}) == []


# ------------------------------------------------------------------ key_where: a list found by its key's text (comix)

KEYED_SOURCE = {
    "script_selector": "script#initial-data",
    "list_path": ["queries", {"key_where": {"startswith": '["list",', "contains": ['"scope":"hot"', '"page":1']}}, "items"],
    "slug_field": "hid", "title_field": "title", "chapter_field": "latestChapter",
    "title_url_field": "url", "age_text_field": "ago",
}
KEYED_RULES = {**{k: v for k, v in RULES.items() if k != "title_url_template"}, "link_tier": 2, "json_source": KEYED_SOURCE}
HOT_KEY = '["list",{"scope":"hot","order":{"chapter_updated_at":"desc"},"page":1,"limit":31}]'


_DEFAULT = object()


def comix_item(hid, chapter=5, ago="1h ago", url=_DEFAULT, title="T"):
    return {"hid": hid, "title": title, "latestChapter": chapter, "ago": ago, "url": f"/title/{hid}-slug" if url is _DEFAULT else url}


def keyed_page(queries):
    return page_json({"queries": queries}, script_id="initial-data")


def keyed(queries, rules=KEYED_RULES):
    return parse(keyed_page(queries), rules)


def test_the_list_is_found_by_the_text_of_its_key_not_by_its_position():
    queries = {
        '["list",{"scope":"new","page":1}]': {"items": [comix_item("zzzz")]},
        HOT_KEY: {"items": [comix_item("e35qr", 127)]},
    }
    assert [(i["slug"], i["chapter"]) for i in keyed(queries)["items"]] == [("e35qr", 127.0)]


def test_every_needle_must_be_in_the_key():
    queries = {'["list",{"scope":"hot","page":2}]': {"items": [comix_item("e35qr")]}}        # page 2: no '"page":1'
    result = keyed(queries)
    assert result["items"] == [] and result["diagnostics"]["json"] == "missing"


def test_the_prefix_must_match_the_start_of_the_key():
    queries = {'["other",{"scope":"hot","page":1}]': {"items": [comix_item("e35qr")]}}
    assert keyed(queries)["diagnostics"]["json"] == "missing"


def test_a_key_where_step_on_a_list_is_missing_not_a_crash():
    assert parse(page_json({"queries": [1, 2]}, script_id="initial-data"), KEYED_RULES)["diagnostics"]["json"] == "missing"


def test_contains_may_be_a_single_text():
    source = {**KEYED_SOURCE, "list_path": ["queries", {"key_where": {"contains": "hot"}}, "items"]}
    assert len(keyed({HOT_KEY: {"items": [comix_item("e35qr")]}}, {**KEYED_RULES, "json_source": source})["items"]) == 1


def test_a_non_text_key_cannot_be_matched_and_is_ignored():
    # JSON object keys are always text; this guards the walker itself
    assert parsing._walk_json_path({1: "x"}, [{"key_where": {"contains": "1"}}]) == (False, None)


# ------------------------------------------------------------------ the title's own link (tier 2)

def test_tier_two_is_the_items_own_url_field():
    item, = keyed({HOT_KEY: {"items": [comix_item("e35qr", url="/title/e35qr-the-long-name")]}})["items"]
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/title/e35qr-the-long-name", 2)


@pytest.mark.parametrize("url", [None, "", "   ", 5, "https://evil.example/title/e35qr", "//evil.example/x", "/title/a b", "javascript:alert(1)"])
def test_an_unusable_own_url_falls_back_to_the_home_url(url):
    item, = keyed({HOT_KEY: {"items": [comix_item("e35qr", url=url)]}})["items"]
    assert item["chapter"] == 5.0 and (item["chapter_url"], item["link_tier"]) == (f"{BASE}/", 3)


def test_a_title_template_still_serves_when_the_item_has_no_url():
    rules = {**KEYED_RULES, "title_url_template": "/title/{slug}"}
    item, = keyed({HOT_KEY: {"items": [{"hid": "e35qr", "title": "T", "latestChapter": 5}]}}, rules)["items"]
    assert (item["chapter_url"], item["link_tier"]) == (f"{BASE}/title/e35qr", 2)


def test_the_items_own_url_wins_over_the_template():
    rules = {**KEYED_RULES, "title_url_template": "/title/{slug}"}
    item, = keyed({HOT_KEY: {"items": [comix_item("e35qr", url="/title/e35qr-own")]}}, rules)["items"]
    assert item["chapter_url"] == f"{BASE}/title/e35qr-own"


def test_the_numbers_are_taken_as_given():
    items = keyed({HOT_KEY: {"items": [comix_item("a", 78), comix_item("b", 638.6), comix_item("c", "12.5")]}})["items"]
    assert [(i["chapter"], i["chapter_text"]) for i in items] == [(78.0, "78"), (638.6, "638.6"), (12.5, "12.5")]


# ------------------------------------------------------------------ the window diagnostic ("how far back does this list reach")

@pytest.mark.parametrize("text, minutes", [
    ("1m ago", 1), ("21m ago", 21), ("6h ago", 360), ("1 hour ago", 60), ("2 hours ago", 120), ("3d ago", 4320),
    ("2w ago", 20160), ("1mo ago", 43200), ("1 month ago", 43200), ("45s ago", 1), ("5 min ago", 5), ("1y ago", 525600), ("  7H AGO ", 420),
])
def test_age_text_is_turned_into_minutes(text, minutes):
    assert parsing._age_minutes(text) == minutes


@pytest.mark.parametrize("text", ["", "ago", "just now", "6h", "ago 6h", "-5m ago", "6x ago", "12345m ago", None, 5, []])
def test_other_text_is_not_an_age(text):
    assert parsing._age_minutes(text) is None


def test_the_window_is_the_age_of_the_oldest_item():
    items = [comix_item("a", ago="1m ago"), comix_item("b", ago="6h ago"), comix_item("c", ago="45m ago"), comix_item("d", ago="nonsense")]
    assert keyed({HOT_KEY: {"items": items}})["diagnostics"]["window_minutes"] == 360


def test_no_window_is_reported_when_no_age_can_be_read():
    assert "window_minutes" not in keyed({HOT_KEY: {"items": [comix_item("a", ago="?")]}})["diagnostics"]


def test_a_site_without_an_age_field_reports_no_window():
    assert "window_minutes" not in parse(page_of([series(7)]))["diagnostics"]


def test_process_website_logs_the_window(site, capsys):
    site["html"] = keyed_page({HOT_KEY: {"items": [comix_item("a", 10, "1m ago"), comix_item("b", 10, "6h ago")]}})
    site["novels"] = [tracked("a", 9)]
    main.process_website("w-x", URL, {URL: KEYED_RULES})
    assert "this listing reaches back about 6h 00m" in capsys.readouterr().out


def test_process_website_logs_nothing_about_a_window_for_other_sites(site, capsys):
    site["html"] = page_of([series(157)])
    site["novels"] = [tracked("157", 1)]
    main.process_website("w-x", URL, {URL: RULES})
    assert "reaches back" not in capsys.readouterr().out


# ------------------------------------------------------------------ validate_rules: the new options

def test_the_keyed_rule_is_valid():
    assert problems(copy.deepcopy(KEYED_RULES)) == []


@pytest.mark.parametrize("step", [
    {"key_where": {}}, {"key_where": {"startswith": ""}}, {"key_where": {"contains": []}}, {"key_where": {"contains": [""]}},
    {"key_where": {"contains": [5]}}, {"key_where": {"startswith": 5}}, {"key_where": {"other": "x"}}, {"key_where": "x"},
    {"key_where": {"contains": ["a"] * 9}}, {"key_where": {"contains": "a"}, "where": {"t": 1}},
])
def test_a_bad_key_where_step_is_reported(step):
    source = {**KEYED_SOURCE, "list_path": ["queries", step, "items"]}
    assert any("list_path" in p for p in problems({**KEYED_RULES, "json_source": source}))


@pytest.mark.parametrize("step", [{"key_where": {"startswith": "x"}}, {"key_where": {"contains": "x"}},
                                  {"key_where": {"startswith": "x", "contains": ["a", "b"]}}])
def test_good_key_where_steps_are_accepted(step):
    assert problems({**KEYED_RULES, "json_source": {**KEYED_SOURCE, "list_path": ["queries", step, "items"]}}) == []


def test_tier_two_may_come_from_the_items_own_url_field_instead_of_a_template():
    rules = copy.deepcopy(KEYED_RULES)
    assert "title_url_template" not in rules and problems(rules) == []
    del rules["json_source"]["title_url_field"]
    assert any("needs title_url_template" in p for p in problems(rules))


@pytest.mark.parametrize("field", ["title_url_field", "age_text_field"])
@pytest.mark.parametrize("value", ["", 5, None, []])
def test_the_optional_field_names_must_be_text(field, value):
    assert any(field in p for p in problems({**KEYED_RULES, "json_source": {**KEYED_SOURCE, field: value}}))


# ------------------------------------------------------------------ a list kept as an object keyed by id: {"values": true}

from datetime import datetime, timedelta, timezone  # noqa: E402

NOW = datetime(2026, 12, 11, 20, 25, 33, tzinfo=timezone.utc)       # a Friday evening, UTC

SIGNAL_SOURCE = {
    "script_selector": "script#__NEXT_DATA__",
    "list_path": ["state", "comics", {"values": True}],
    "slug_field": "slug", "title_field": "title", "chapter_field": "count",
    "released_flag_field": "up", "released_time_field": "at",
}
SIGNAL_RULES = {
    "mode": "json_in_html", "display_name": "Signal", "base_url": BASE,
    "novel_link_patterns": [r"^/book/(?P<slug>[^/]+)(?:/.*)?$"],
    "link_tier": 2, "title_url_template": "/book/{slug}", "show_chapter_number": False,
    "json_source": SIGNAL_SOURCE,
}


def comic(slug, count=10, up=True, at="2026-12-11T05:00:00Z", title="T", **extra):
    entry = {"slug": slug, "title": title, "count": count, "up": up, "at": at}
    entry.update(extra)
    return entry


def signal_page(*comics):
    return page_json({"state": {"comics": {str(n): c for n, c in enumerate(comics, 1)}}})


def signal(*comics, rules=SIGNAL_RULES, now=NOW):
    return parsing.parse_page(signal_page(*comics), rules, now=now)


def test_an_object_keyed_by_id_is_read_as_the_list_of_its_entries():
    result = signal(comic("a", 5), comic("b", 6))
    assert [(i["slug"], i["chapter"]) for i in result["items"]] == [("a", 5.0), ("b", 6.0)]


def test_values_on_a_list_is_missing_not_a_crash():
    html = page_json({"state": {"comics": [comic("a")]}})
    assert parsing.parse_page(html, SIGNAL_RULES, now=NOW)["diagnostics"]["json"] == "missing"


def test_an_empty_object_is_ok_json_with_no_items():
    result = signal()
    assert result["items"] == [] and result["diagnostics"]["json"] == "ok"


# ------------------------------------------------------------------ the release signal: flag AND time

def quiet_of(*comics, **kw):
    return {i["slug"]: bool(i.get("quiet")) for i in signal(*comics, **kw)["items"]}


def test_a_flagged_comic_whose_time_has_come_is_a_release_signal():
    assert quiet_of(comic("a")) == {"a": False}


def test_a_comic_that_is_not_flagged_is_listed_but_quiet():
    assert quiet_of(comic("a", up=False)) == {"a": True}


def test_a_flagged_comic_whose_time_is_still_to_come_is_quiet():
    future = (NOW + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert quiet_of(comic("a", at=future)) == {"a": True}


def test_a_time_exactly_now_counts_as_released():
    assert quiet_of(comic("a", at="2026-12-11T20:25:33Z")) == {"a": False}


def test_times_are_compared_in_utc_whatever_offset_they_are_written_in():
    assert quiet_of(comic("a", at="2026-12-12T01:55:00+05:30")) == {"a": False}        # 20:25:00 UTC
    assert quiet_of(comic("b", at="2026-12-12T02:00:00+05:30")) == {"b": True}         # 20:30:00 UTC, still to come


def test_without_a_given_now_the_real_clock_is_used():
    html = signal_page(comic("past", at="2020-01-01T00:00:00Z"), comic("future", at="2999-01-01T00:00:00Z"))
    assert {i["slug"]: bool(i.get("quiet")) for i in parsing.parse_page(html, SIGNAL_RULES)["items"]} == {"past": False, "future": True}


@pytest.mark.parametrize("bad", ["", "yesterday", "2026-12-11", "2026-12-11T05:00:00", None, 5, [], True])
def test_an_unreadable_time_makes_the_entry_unusable(bad):
    result = signal(comic("a", at=bad), comic("b"), comic("c"))
    assert [i["slug"] for i in result["items"]] == ["b", "c"] and result["diagnostics"]["skipped_entries"] == 1


@pytest.mark.parametrize("bad", ["true", 1, 0, None, [], "yes"])
def test_a_flag_that_is_not_a_boolean_makes_the_entry_unusable(bad):
    result = signal(comic("a", up=bad), comic("b"), comic("c"))
    assert [i["slug"] for i in result["items"]] == ["b", "c"] and result["diagnostics"]["skipped_entries"] == 1


def test_an_entry_without_the_flag_or_the_time_field_is_unusable():
    no_flag = {"slug": "a", "title": "T", "count": 5, "at": "2026-12-11T05:00:00Z"}
    no_time = {"slug": "b", "title": "T", "count": 5, "up": True}
    result = signal(no_flag, no_time, comic("c"), comic("d"), comic("e"))
    assert [i["slug"] for i in result["items"]] == ["c", "d", "e"]


def test_most_flags_or_times_unreadable_means_the_data_is_missing_so_the_site_fails_loudly():
    result = signal(comic("a", at="?"), comic("b", at="?"), comic("c"))
    assert result["items"] == [] and result["diagnostics"]["json"] == "missing"


def test_a_page_where_nothing_is_released_is_a_healthy_quiet_page_not_a_failure():
    result = signal(comic("a", up=False), comic("b", up=False))
    assert [bool(i.get("quiet")) for i in result["items"]] == [True, True]
    assert result["diagnostics"]["items"] == 2 and result["titles"] == {"a": "T", "b": "T"}
    assert parsing.classify_site(result["diagnostics"], True, None) == "ok"


def test_quiet_items_still_carry_their_number_title_and_link():
    item, = signal(comic("a", 77, up=False, title="Dark One"))["items"]
    assert (item["chapter"], item["title"], item["chapter_url"], item["link_tier"]) == (77.0, "Dark One", f"{BASE}/book/a", 2)


def test_only_a_flag_is_enough_when_no_time_field_is_named():
    source = {k: v for k, v in SIGNAL_SOURCE.items() if k != "released_time_field"}
    result = signal(comic("a", at="garbage"), comic("b", up=False), rules={**SIGNAL_RULES, "json_source": source})
    assert {i["slug"]: bool(i.get("quiet")) for i in result["items"]} == {"a": False, "b": True}


def test_only_a_time_is_enough_when_no_flag_field_is_named():
    source = {k: v for k, v in SIGNAL_SOURCE.items() if k != "released_flag_field"}
    result = signal(comic("a", up="whatever"), comic("b", at="2999-01-01T00:00:00Z"), rules={**SIGNAL_RULES, "json_source": source})
    assert {i["slug"]: bool(i.get("quiet")) for i in result["items"]} == {"a": False, "b": True}


def test_a_site_without_release_fields_has_no_quiet_items():
    assert all("quiet" not in i for i in parse(page_of([series(1), series(2)]))["items"])


# ------------------------------------------------------------------ what a quiet item can and cannot do

@pytest.fixture
def tracked_novels():
    return {slug: {"id": n, "latest_chap": 9, "chapter_url": "old", "web_id": "w"} for n, slug in enumerate(["lit", "dark", "same"], 1)}


def test_a_quiet_item_never_wins_and_is_not_reported_as_untracked(tracked_novels):
    items = signal(comic("lit", 10), comic("dark", 99, up=False), comic("other", 5, up=False))["items"]
    winners, skipped = main._pick_winners(items, tracked_novels)
    assert list(winners) == ["lit"] and skipped == []


def test_only_a_released_comic_whose_count_rose_makes_a_row(tracked_novels):
    items = signal(comic("lit", 10), comic("dark", 10, up=False), comic("same", 9))["items"]
    rows, _ = main.compilation_fnct(items, tracked_novels, SIGNAL_RULES)
    assert [(r["novel_name"], r["latest_chap"], r["link_tier"], r["chapter_url"]) for r in rows] == [("lit", 10.0, 2, f"{BASE}/book/lit")]


def test_a_comic_never_seen_before_alerts_only_when_it_is_released():
    novels = {"lit": {"id": 1, "latest_chap": -1, "chapter_url": "old", "web_id": "w"},
              "dark": {"id": 2, "latest_chap": -1, "chapter_url": "old", "web_id": "w"}}
    items = signal(comic("lit", 10), comic("dark", 10, up=False))["items"]
    rows, _ = main.compilation_fnct(items, novels, SIGNAL_RULES)
    assert [r["novel_name"] for r in rows] == ["lit"]


def test_a_stale_stored_count_alerts_once_for_the_newest_chapter_when_the_comic_next_releases():
    novels = {"lit": {"id": 1, "latest_chap": 5, "chapter_url": "old", "web_id": "w"}}      # missed chapters 6 to 9
    rows, _ = main.compilation_fnct(signal(comic("lit", 10))["items"], novels, SIGNAL_RULES)
    assert [(r["latest_chap"]) for r in rows] == [10.0]


# ------------------------------------------------------------------ which pages to fetch

DAYS = {d: f"{BASE}/daily/{d}" for d in parsing.WEEKDAY_KEYS}


def paged(days_back=2):
    return {**SIGNAL_RULES, "fetch_pages": {"by_weekday": DAYS, "days_back": days_back}}


@pytest.mark.parametrize("weekday, expected", [
    ("2026-12-07", ["mon", "sun", "sat"]), ("2026-12-08", ["tue", "mon", "sun"]), ("2026-12-09", ["wed", "tue", "mon"]),
    ("2026-12-10", ["thu", "wed", "tue"]), ("2026-12-11", ["fri", "thu", "wed"]), ("2026-12-12", ["sat", "fri", "thu"]),
    ("2026-12-13", ["sun", "sat", "fri"]),
])
def test_today_and_the_two_days_before_it_are_fetched_in_that_order(weekday, expected):
    now = datetime.fromisoformat(weekday).replace(hour=3, minute=0, tzinfo=timezone.utc)
    assert parsing.pages_to_fetch(paged(), now) == [DAYS[d] for d in expected]


def test_the_day_is_the_utc_day_whatever_zone_the_clock_is_in():
    ist = timezone(timedelta(hours=5, minutes=30))
    assert parsing.pages_to_fetch(paged(0), datetime(2026, 12, 12, 1, 55, tzinfo=ist)) == [DAYS["fri"]]       # 20:25 UTC, still Friday
    assert parsing.pages_to_fetch(paged(0), datetime(2026, 12, 12, 5, 31, tzinfo=ist)) == [DAYS["sat"]]       # 00:01 UTC, Saturday


@pytest.mark.parametrize("days_back, count", [(0, 1), (1, 2), (2, 3), (6, 7)])
def test_days_back_sets_how_many_extra_pages(days_back, count):
    assert len(parsing.pages_to_fetch(paged(days_back), NOW)) == count


def test_two_weekdays_with_the_same_page_are_fetched_once():
    shared = {**DAYS, "thu": DAYS["fri"]}
    rules = {**SIGNAL_RULES, "fetch_pages": {"by_weekday": shared, "days_back": 2}}
    assert parsing.pages_to_fetch(rules, NOW) == [DAYS["fri"], DAYS["wed"]]


def test_a_site_without_fetch_pages_has_no_page_plan():
    assert parsing.pages_to_fetch(SIGNAL_RULES, NOW) is None


# ------------------------------------------------------------------ merging the pages of one run

def page_result(*comics):
    return signal(*comics)


def test_merged_pages_have_one_item_per_comic_and_added_up_counts():
    first = page_result(comic("a", 5), comic("b", 6, up=False))
    second = page_result(comic("b", 6, up=False), comic("c", 7))
    merged = parsing.merge_pages([first, second])
    assert [i["slug"] for i in merged["items"]] == ["a", "b", "c"]
    assert merged["diagnostics"]["items"] == 3 and merged["diagnostics"]["titles"] == 3 and merged["diagnostics"]["json"] == "ok"
    assert merged["diagnostics"]["link_items"] == 4 and merged["diagnostics"]["link_fallbacks"] == 0


def test_a_release_signal_beats_a_quiet_copy_of_the_same_comic():
    quiet_first = page_result(comic("a", 5, up=False))
    loud_second = page_result(comic("a", 5))
    for pages in ([quiet_first, loud_second], [loud_second, quiet_first]):
        item, = parsing.merge_pages(pages)["items"]
        assert not item.get("quiet")


def test_the_higher_chapter_wins_between_two_copies_with_the_same_signal():
    item, = parsing.merge_pages([page_result(comic("a", 5)), page_result(comic("a", 6))])["items"]
    assert item["chapter"] == 6.0


def test_the_first_copy_wins_a_complete_tie():
    first, second = page_result(comic("a", 5, title="First")), page_result(comic("a", 5, title="Second"))
    merged = parsing.merge_pages([first, second])
    assert merged["items"][0]["title"] == "First" and merged["titles"] == {"a": "First"}


def test_merging_adds_the_problem_counts_together():
    bad = page_result(comic("a", "99999999"), comic("b"), comic("c"))
    merged = parsing.merge_pages([bad, bad])
    assert merged["diagnostics"]["invalid_chapters"] == 2


def test_merging_nothing_gives_an_empty_page():
    merged = parsing.merge_pages([])
    assert merged["items"] == [] and merged["diagnostics"]["items"] == 0


# ------------------------------------------------------------------ process_website across several pages

PAGES_SITE = "https://example.test/"


@pytest.fixture
def multi(monkeypatch):
    state = {"pages": {}, "fetched": [], "novels": []}

    def fake_fetch(url):
        state["fetched"].append(url)
        return state["pages"].get(url, "")
    monkeypatch.setattr(main.fetching, "fetch_html", fake_fetch)
    monkeypatch.setattr(main.database, "fetch_novels", lambda site_id: state["novels"])
    monkeypatch.setattr(main, "utc_now", lambda: NOW)
    return state


def run_multi(state, rules=None):
    return main.process_website("w-m", PAGES_SITE, {PAGES_SITE: rules or paged()})


def tracked_row(slug, latest, novel_id=1):
    return {"id": novel_id, "novel_name": slug, "latest_chap": latest, "chapter_url": "old", "web_id": "w-m"}


def test_the_site_fetches_exactly_the_pages_of_the_run_in_order(multi):
    for url in (DAYS["fri"], DAYS["thu"], DAYS["wed"]):
        multi["pages"][url] = signal_page(comic("a", 5, title=url[-3:]))
    run_multi(multi)
    assert multi["fetched"] == [DAYS["fri"], DAYS["thu"], DAYS["wed"]]


def test_comics_from_all_pages_are_compared_and_a_duplicate_alerts_once(multi):
    multi["pages"][DAYS["fri"]] = signal_page(comic("a", 10), comic("both", 10))
    multi["pages"][DAYS["thu"]] = signal_page(comic("both", 10), comic("b", 20))
    multi["pages"][DAYS["wed"]] = signal_page(comic("c", 30, up=False))
    multi["novels"] = [tracked_row(s, 9, n) for n, s in enumerate(["a", "both", "b", "c"], 1)]
    result = run_multi(multi)
    assert result["status"] == "ok" and result["error"] is None
    assert sorted((r["novel_name"], r["latest_chap"]) for r in result["rows"]) == [("a", 10.0), ("b", 20.0), ("both", 10.0)]
    assert len(result["rows"]) == 3                                     # "both" is on two pages and alerts once


def test_a_page_that_cannot_be_fetched_makes_the_site_degraded_but_the_rest_still_works(multi):
    multi["pages"][DAYS["fri"]] = signal_page(comic("a", 10))
    multi["pages"][DAYS["wed"]] = signal_page(comic("c", 30))              # Thursday is missing: fetch returns ""
    multi["novels"] = [tracked_row("a", 9, 1), tracked_row("c", 29, 2)]
    result = run_multi(multi)
    assert result["status"] == "degraded" and result["error"] == "1 of 3 pages could not be read"
    assert sorted(r["novel_name"] for r in result["rows"]) == ["a", "c"]


def test_a_page_that_downloads_but_holds_no_data_also_counts_as_not_read(multi):
    multi["pages"][DAYS["fri"]] = signal_page(comic("a", 10))
    multi["pages"][DAYS["thu"]] = "<html><body>maintenance</body></html>"
    multi["pages"][DAYS["wed"]] = signal_page(comic("c", 30))
    multi["novels"] = [tracked_row("a", 9, 1)]
    result = run_multi(multi)
    assert result["status"] == "degraded" and result["error"] == "1 of 3 pages could not be read" and len(result["rows"]) == 1


def test_a_comic_only_on_an_unread_page_cannot_alert(multi):
    multi["pages"][DAYS["fri"]] = signal_page(comic("a", 10))
    multi["novels"] = [tracked_row("a", 9, 1), tracked_row("only-on-thursday", 1, 2)]
    result = run_multi(multi)
    assert [r["novel_name"] for r in result["rows"]] == ["a"]


def test_no_page_fetched_at_all_fails_the_site_with_fetch_failed(multi):
    multi["novels"] = [tracked_row("a", 9, 1)]
    result = run_multi(multi)
    assert result["status"] == "failed" and result["error"] == "fetch failed" and result["rows"] == [] and result["fallback_run"] is None
    assert len(multi["fetched"]) == 3


def test_every_page_downloaded_but_without_data_fails_the_site_with_a_clear_reason(multi):
    for url in (DAYS["fri"], DAYS["thu"], DAYS["wed"]):
        multi["pages"][url] = "<html></html>"
    result = run_multi(multi)
    assert result["status"] == "failed" and result["error"] == "page data not found (script, block or entries missing)"


def test_a_partly_unread_run_does_not_hide_other_problems(multi):
    multi["pages"][DAYS["fri"]] = signal_page(comic("a", 10, title=None))      # no titles at all: its own degraded reason
    multi["novels"] = [tracked_row("a", 9, 1)]
    result = run_multi(multi)
    assert result["status"] == "degraded" and result["error"] == "no titles found; 2 of 3 pages could not be read"


def test_no_tracked_novels_means_nothing_to_compare_but_the_pages_are_still_judged(multi):
    for url in (DAYS["fri"], DAYS["thu"], DAYS["wed"]):
        multi["pages"][url] = signal_page(comic("a", 10))
    result = run_multi(multi)
    assert result["status"] == "ok" and result["rows"] == []


def test_the_run_flag_is_computed_over_the_merged_pages(multi):
    for url in (DAYS["fri"], DAYS["thu"], DAYS["wed"]):
        multi["pages"][url] = signal_page(comic("a", 10))
    multi["novels"] = [tracked_row("a", 9, 1)]
    assert run_multi(multi)["fallback_run"] is False


def test_the_clock_is_read_once_so_every_page_of_a_run_is_judged_at_the_same_moment(multi, monkeypatch):
    ticks = iter([NOW, NOW + timedelta(days=5)])
    monkeypatch.setattr(main, "utc_now", lambda: next(ticks))
    multi["pages"][DAYS["fri"]] = signal_page(comic("a", 10, at="2026-12-11T05:00:00Z"))
    multi["novels"] = [tracked_row("a", 9, 1)]
    assert len(run_multi(multi)["rows"]) == 1


# ------------------------------------------------------------------ validate_rules: fetch_pages and the release fields

def test_the_multi_page_signal_rule_is_valid():
    assert parsing.validate_rules({PAGES_SITE: paged()}) == []


@pytest.mark.parametrize("config", [
    None, [], "x", {}, {"by_weekday": DAYS}, {"days_back": 2}, {"by_weekday": DAYS, "days_back": 2, "extra": 1},
    {"by_weekday": DAYS, "days_back": -1}, {"by_weekday": DAYS, "days_back": 7}, {"by_weekday": DAYS, "days_back": True},
    {"by_weekday": DAYS, "days_back": "2"}, {"by_weekday": DAYS, "days_back": 1.5},
    {"by_weekday": {k: v for k, v in DAYS.items() if k != "sun"}, "days_back": 2},
    {"by_weekday": {**DAYS, "xyz": f"{BASE}/x"}, "days_back": 2}, {"by_weekday": "x", "days_back": 2},
    {"by_weekday": {**DAYS, "mon": "https://evil.example/mon"}, "days_back": 2},
    {"by_weekday": {**DAYS, "mon": "ftp://example.test/mon"}, "days_back": 2},
    {"by_weekday": {**DAYS, "mon": 5}, "days_back": 2},
    {"by_weekday": {**DAYS, "mon": "https://example.test/a b"}, "days_back": 2},
])
def test_a_bad_fetch_pages_setting_is_reported(config):
    assert any("fetch_pages" in p for p in parsing.validate_rules({PAGES_SITE: {**SIGNAL_RULES, "fetch_pages": config}}))


@pytest.mark.parametrize("value", ["no", 0, 1, None, []])
def test_show_chapter_number_must_be_true_or_false(value):
    assert any("show_chapter_number" in p for p in parsing.validate_rules({PAGES_SITE: {**SIGNAL_RULES, "show_chapter_number": value}}))


@pytest.mark.parametrize("value", [True, False])
def test_show_chapter_number_accepts_a_boolean(value):
    assert parsing.validate_rules({PAGES_SITE: {**SIGNAL_RULES, "show_chapter_number": value}}) == []


@pytest.mark.parametrize("field", ["released_flag_field", "released_time_field"])
@pytest.mark.parametrize("value", ["", 5, None, []])
def test_the_release_field_names_must_be_text(field, value):
    assert any(field in p for p in parsing.validate_rules({PAGES_SITE: {**SIGNAL_RULES, "json_source": {**SIGNAL_SOURCE, field: value}}}))


def test_the_values_step_is_accepted_in_a_path_and_other_shapes_of_it_are_not():
    ok = {**SIGNAL_RULES, "json_source": {**SIGNAL_SOURCE, "list_path": ["state", {"values": True}]}}
    assert parsing.validate_rules({PAGES_SITE: ok}) == []
    for step in ({"values": False}, {"values": "yes"}, {"values": True, "x": 1}):
        bad = {**SIGNAL_RULES, "json_source": {**SIGNAL_SOURCE, "list_path": ["state", step]}}
        assert any("list_path" in p for p in parsing.validate_rules({PAGES_SITE: bad}))
