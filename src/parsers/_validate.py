"""_validate.py - validate_rules: sanity-check the site rules. Returns a list of problems (empty = fine)."""

import re
from urllib.parse import urlparse

import soupsieve


from src.parsers._common import LINK_TIERS, same_site_url
from src.parsers.engines.json_in_html import MAX_JSON_STEPS, WEEKDAY_KEYS


# ============================================================================================
# validate_rules: sanity-check the site files in sites/. Returns a list of problems (empty = fine).
# ============================================================================================

KNOWN_MODES = ("html", "html_li_block", "json_in_html", "json")
# How a site's wording differs for the user (bot.py holds the words): recent_list = the site lists only its newest
# updates (comix), release_only = notification only, a comic is "waiting" until it releases (tappytoon).
MESSAGE_PROFILES = ("recent_list", "release_only")
TIERS = ("standard", "member")


def _bad_regex(pattern):
    try:
        re.compile(pattern)
        return None
    except (re.error, TypeError):
        return f"not a valid regex: {pattern!r}"


def _bad_selector(selector):
    try:
        soupsieve.compile(selector)
        return None
    except Exception:
        return f"not a valid CSS selector: {selector!r}"


def _validate_link_rules(site, mode, bad):
    """link_tier, chapter_url_from and title_url_template (see 'Link tiers' above)."""
    tier = site.get("link_tier")
    if "chapter_url_from" in site and site["chapter_url_from"] != "chapter_anchor":
        bad("chapter_url_from must be 'chapter_anchor'")
    if "title_url_template" in site:
        template = site["title_url_template"]
        try:
            valid_template = isinstance(template, str) and "{slug}" in template and bool(template.format(slug="x"))
        except (KeyError, IndexError, ValueError):
            valid_template = False
        if not valid_template:
            bad("title_url_template must be text containing {slug} and no other {} fields")
    if "link_tier" not in site:
        return
    if type(tier) is not int or tier not in LINK_TIERS:
        bad("link_tier must be 1, 2 or 3")
        return
    if mode not in ("html_li_block", "json_in_html"):
        bad("link_tier is not supported for this mode yet")
        return
    if tier == 1 and mode == "html_li_block" and site.get("chapter_url_from") != "chapter_anchor":
        bad("link_tier 1 needs chapter_url_from")
    source = site.get("json_source")
    if tier == 1 and mode == "json_in_html" and not (
            isinstance(source, dict) and source.get("chapter_url_template") and source.get("chapter_token_field")):
        bad("link_tier 1 needs json_source.chapter_url_template and json_source.chapter_token_field")
    own_title_url = mode == "json_in_html" and isinstance(source, dict) and bool(source.get("title_url_field"))
    if tier <= 2 and "title_url_template" not in site and not own_title_url:
        bad("link_tier 1 or 2 needs title_url_template (or json_source.title_url_field)")


def _validate_fetch_pages(site, bad):
    """fetch_pages: which pages to fetch for one run, by weekday (UTC): today's and the `days_back` days before."""
    if "fetch_pages" not in site:
        return
    config = site["fetch_pages"]
    if not isinstance(config, dict) or set(config) != {"by_weekday", "days_back"}:
        bad("fetch_pages must have by_weekday and days_back")
        return
    days_back = config["days_back"]
    if isinstance(days_back, bool) or not isinstance(days_back, int) or not 0 <= days_back <= 6:
        bad("fetch_pages.days_back must be a whole number from 0 to 6")
    by_weekday = config["by_weekday"]
    if not isinstance(by_weekday, dict) or set(by_weekday) != set(WEEKDAY_KEYS):
        bad("fetch_pages.by_weekday needs exactly mon, tue, wed, thu, fri, sat, sun")
        return
    base_url = site.get("base_url", "")
    for day, url in by_weekday.items():
        if not isinstance(url, str) or not same_site_url(url, base_url):
            bad(f"fetch_pages.by_weekday.{day} must be a plain http(s) URL on this site")


def _validate_json_source(site, bad):
    """The json_source block of a json_in_html site (see 'json_in_html' above)."""
    source = site.get("json_source")
    if not isinstance(source, dict):
        bad("json_source is missing")
        return
    selector = source.get("script_selector")
    if not isinstance(selector, str) or not selector.strip():
        bad("json_source.script_selector is missing")
    elif problem := _bad_selector(selector):
        bad(f"json_source.script_selector: {problem}")

    steps = source.get("list_path")
    if not isinstance(steps, list) or not steps or len(steps) > MAX_JSON_STEPS:
        bad(f"json_source.list_path must be a list of 1 to {MAX_JSON_STEPS} steps")
    else:
        for step in steps:
            if isinstance(step, str) and step:
                continue
            if step == {"values": True}:
                continue
            where = step.get("where") if isinstance(step, dict) and set(step) == {"where"} else None
            if isinstance(where, dict) and where and all(
                    isinstance(k, str) and k and (v is None or isinstance(v, (str, int, float, bool))) for k, v in where.items()):
                continue
            key_where = step.get("key_where") if isinstance(step, dict) and set(step) == {"key_where"} else None
            if isinstance(key_where, dict) and set(key_where) <= {"startswith", "contains"} and key_where:
                prefix, needles = key_where.get("startswith", ""), key_where.get("contains", [])
                needles = [needles] if isinstance(needles, str) else needles
                if isinstance(prefix, str) and (prefix or needles) and isinstance(needles, list) and len(needles) <= 8 \
                        and all(isinstance(n, str) and n for n in needles):
                    continue
            bad("json_source.list_path steps must be a key, {\"values\": true}, {\"where\": {field: value}} or {\"key_where\": {startswith, contains}}")
            break

    for field in ("slug_field", "title_field", "chapter_field"):
        if not isinstance(source.get(field), str) or not source[field]:
            bad(f"json_source.{field} is missing")
    for field in ("chapter_list_field", "chapter_token_field", "title_url_field", "age_text_field",
                  "released_flag_field", "released_time_field"):
        if field in source and (not isinstance(source[field], str) or not source[field]):
            bad(f"json_source.{field} must be a field name")
    if "chapter_url_template" in source:
        template = source["chapter_url_template"]
        try:
            valid_template = isinstance(template, str) and "{slug}" in template and "{token}" in template \
                and bool(template.format(slug="x", token="y"))
        except (KeyError, IndexError, ValueError):
            valid_template = False
        if not valid_template:
            bad("json_source.chapter_url_template must be text containing {slug} and {token} and no other {} fields")
        if not source.get("chapter_token_field"):
            bad("json_source.chapter_url_template needs json_source.chapter_token_field")


def validate_rules(rules):
    problems = []
    if not isinstance(rules, dict) or not rules:
        return ["rules must be a non-empty object"]

    for key, site in rules.items():
        def bad(message, key=key):
            problems.append(f"{key}: {message}")

        if not isinstance(site, dict):
            bad("site rules must be an object")
            continue
        mode = site.get("mode")
        if mode not in KNOWN_MODES:
            bad(f"unknown mode {mode!r}")
            continue
        if mode == "json":
            continue  # mangadex: not implemented yet, nothing further to check
        if "parser" in site:
            from src.parsers._registry import site_parser_names      # here, not at the top: the registry imports the parsers
            if site["parser"] not in site_parser_names():
                bad(f"parser {site['parser']!r} has no file in src/parsers (known: {', '.join(site_parser_names())})")

        if not isinstance(site.get("display_name"), str) or not site["display_name"].strip():
            bad("display_name is missing")
        base_url = site.get("base_url")
        if not isinstance(base_url, str) or urlparse(base_url).scheme not in ("http", "https") \
                or not urlparse(base_url).hostname:
            bad("base_url must be an http(s) URL")

        for pattern_key in ("chapter_regex", "slug_hash_strip_regex"):
            if pattern_key in site and (problem := _bad_regex(site[pattern_key])):
                bad(f"{pattern_key}: {problem}")
        if mode == "json_in_html":
            pass                                   # numbers come from named JSON fields, not from a regex
        elif "chapter_regex" not in site:
            bad("chapter_regex is missing")
        elif _bad_regex(site["chapter_regex"]) is None and re.compile(site["chapter_regex"]).groups < 1:
            bad("chapter_regex needs a capture group for the chapter number")

        patterns = site.get("novel_link_patterns")
        if not isinstance(patterns, list) or not patterns:
            bad("novel_link_patterns is missing")
        else:
            for pattern in patterns:
                if problem := _bad_regex(pattern):
                    bad(f"novel_link_patterns: {problem}")
                elif "slug" not in re.compile(pattern).groupindex:
                    bad(f"novel_link_patterns: pattern has no named group 'slug': {pattern!r}")

        lock_detection, lock_badge = site.get("lock_detection"), site.get("lock_badge")
        if lock_detection and lock_badge:
            bad("lock_detection and lock_badge must not both be set")
        if mode == "json_in_html" and (lock_detection or lock_badge):
            bad("lock_detection and lock_badge are not supported for json_in_html")

        if mode == "html":
            if not isinstance(site.get("segment_count"), int) or site["segment_count"] < 2:
                bad("segment_count must be an integer of at least 2")
        elif mode == "json_in_html":
            _validate_json_source(site, bad)
            if "link_tier" not in site:
                bad("a json_in_html site needs link_tier")
        else:  # html_li_block
            for field in ("item_selector", "identity_selector", "identity_attr", "chapter_text_selector"):
                if not site.get(field):
                    bad(f"{field} is missing")
                elif field.endswith("_selector") and (problem := _bad_selector(site[field])):
                    bad(f"{field}: {problem}")
            template = site.get("chapter_url_template")
            if template is None and site.get("chapter_url_from"):
                pass                               # the chapter link comes from the page's own anchor instead
            elif not isinstance(template, str) or "{slug}" not in template or "{chapter}" not in template:
                bad("chapter_url_template must contain {slug} and {chapter}")

        _validate_link_rules(site, mode, bad)
        _validate_fetch_pages(site, bad)
        if "show_chapter_number" in site and not isinstance(site["show_chapter_number"], bool):
            bad("show_chapter_number must be true or false")
        if "message_profile" in site and site["message_profile"] not in MESSAGE_PROFILES:
            bad("message_profile must be one of: " + ", ".join(MESSAGE_PROFILES))
        if "max_chapter_jump" in site:
            jump = site["max_chapter_jump"]
            if isinstance(jump, bool) or not isinstance(jump, int) or jump < 1:
                bad("max_chapter_jump must be a whole number of at least 1")

        # A title source is required on every site.
        island_title = isinstance(lock_detection, dict) and (lock_detection.get("fields") or {}).get("title")
        json_title = mode == "json_in_html" and isinstance(site.get("json_source"), dict) \
            and site["json_source"].get("title_field")
        if not (site.get("title_selector") or site.get("title_field") or island_title or json_title):
            bad("no title source (title_selector, title_field or lock_detection.fields.title)")
        if site.get("title_selector") and (problem := _bad_selector(site["title_selector"])):
            bad(f"title_selector: {problem}")

        if lock_detection:
            if not isinstance(lock_detection, dict):
                bad("lock_detection must be an object")
            else:
                if lock_detection.get("type") != "astro_island":
                    bad("lock_detection.type must be 'astro_island'")
                if not lock_detection.get("list_key"):
                    bad("lock_detection.list_key is missing")
                fields = lock_detection.get("fields") or {}
                for needed in ("chapter", "is_locked"):
                    if not fields.get(needed):
                        bad(f"lock_detection.fields.{needed} is missing")
                if not (fields.get("public_url") or fields.get("slug")):
                    bad("lock_detection.fields needs public_url or slug")
            labels = site.get("tier_labels")
            if not isinstance(labels, dict) or any(not labels.get(t) for t in TIERS):
                bad("a lock_detection site needs tier_labels for 'standard' and 'member'")

        if lock_badge:
            if not isinstance(lock_badge, dict):
                bad("lock_badge must be an object")
            else:
                if not lock_badge.get("locked_class"):
                    bad("lock_badge.locked_class is missing")
                marker = lock_badge.get("marker_selector")
                if not marker:
                    bad("lock_badge.marker_selector is missing")
                elif problem := _bad_selector(marker):
                    bad(f"lock_badge.marker_selector: {problem}")

    return problems
