"""parsers - turns a site's listing page into chapter items.

    _common.py          helpers every parser shares (chapter validation, slugs, link tiers)
    engines/            the shared machinery, one module per page mode (html_links, li_block, json_in_html)
    <site>.py           one file per site: picks an engine, holds that site's quirks (asura.py holds a real parser)
    _registry.py        finds the site files and picks the parser for a site's rules
    _validate.py        validate_rules

The old module name src.parsing still works: it re-exports everything from here.
"""

from bs4 import BeautifulSoup

from src.parsers._common import *                                         # noqa: F401,F403
from src.parsers._common import (MAX_CHAPTER, LINK_TIERS, MAX_LINK_URL_LEN, _chapter_text, _item_link,  # noqa: F401
                                 _normalise_slug, _parse_iso, _site_path, _slug_from_link, _usable_link,
                                 fallback_run, resolve_link, same_site_url, valid_chapter)
from src.parsers._registry import SITE_PARSERS, parser_for, site_parser_names     # noqa: F401
from src.parsers._validate import KNOWN_MODES, MESSAGE_PROFILES, TIERS, validate_rules   # noqa: F401
from src.parsers.asura import DEFAULT_FALLBACK_WINDOW_HOURS, parse_astro_island, unwrap_astro   # noqa: F401
from src.parsers.engines.html_links import parse_html          # noqa: F401  (kept for the existing tests; not used by the scraper)
from src.parsers.engines.json_in_html import (MAX_JSON_ITEMS, MAX_JSON_STEPS, WEEKDAY_KEYS, _age_minutes,   # noqa: F401
                                              _walk_json_path, merge_pages, pages_to_fetch)
from src.parsers.engines.li_block import parse_html_li_block   # noqa: F401  (kept for the existing tests; not used by the scraper)

# parse_page: one entry point that returns everything the compile step needs (spec section 7).
# Pure: html text + site rules in, plain data out. No network, no database.
#
#   {"items":  [{"href", "chapter_text", "locked", "title", "slug", "chapter", "unlock_at"}, ...],
#    "titles": {slug: title},
#    "diagnostics": {"items": int, "titles": int, "lock": "ok" | "missing" | "n/a", ...counts only}}
#
# item["locked"] is True/False when lock state is known and None when it is not (asura island
# missing). Sites without locks report False.


def parse_page(html, rules, now=None):
    soup = BeautifulSoup(html, "lxml")
    diagnostics = {"items": 0, "titles": 0, "lock": "n/a"}
    stats = {"invalid_chapters": 0, "offsite_urls": 0}

    items, titles = parser_for(rules).run(soup, html, rules, stats, now, diagnostics)

    for item in items:
        if item.get("title") is None:
            item["title"] = titles.get(item["slug"])
    diagnostics["items"] = len(items)
    diagnostics["titles"] = len(titles)
    if stats["invalid_chapters"]:
        diagnostics["invalid_chapters"] = stats["invalid_chapters"]       # only present when there were some
    if stats["offsite_urls"]:
        diagnostics["offsite_urls"] = stats["offsite_urls"]
    if "link_items" in stats:                      # only for a site that declares link_tier
        diagnostics["link_items"] = stats["link_items"]
        diagnostics["link_fallbacks"] = stats["link_fallbacks"]
    if "window_minutes" in stats:                  # only for a site whose rule names an age text field
        diagnostics["window_minutes"] = stats["window_minutes"]
    return {"items": items, "titles": titles, "diagnostics": diagnostics}


def classify_site(diagnostics, fetched_ok, exception):
    """Pure site status: "failed", "degraded" or "ok" (spec 7.8). "skipped" is decided by the caller,
    before any fetch, and is never recorded in site_health."""
    if exception is not None or not fetched_ok or not diagnostics:
        return "failed"
    if diagnostics.get("items", 0) == 0:
        return "failed"
    if diagnostics.get("titles", 0) == 0 or diagnostics.get("lock") == "missing" \
            or diagnostics.get("invalid_chapters", 0) > 0 or diagnostics.get("offsite_urls", 0) > 0:
        return "degraded"
    return "ok"
