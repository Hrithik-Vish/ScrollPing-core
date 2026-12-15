"""parsing.py - the old module name. The code now lives in the src/parsers package (one file per site, shared
engines); this file only re-exports it, so `from src import parsing` and `parsing.parse_page(...)` keep working.
New code should import from src.parsers."""

from src.parsers import *                                          # noqa: F401,F403
from src.parsers import (DEFAULT_FALLBACK_WINDOW_HOURS, KNOWN_MODES, LINK_TIERS, MAX_CHAPTER, MAX_JSON_ITEMS,   # noqa: F401
                         MAX_JSON_STEPS, MAX_LINK_URL_LEN, MESSAGE_PROFILES, TIERS, WEEKDAY_KEYS, _age_minutes,
                         _chapter_text, _normalise_slug, _parse_iso, _walk_json_path, classify_site, fallback_run,
                         merge_pages, pages_to_fetch, parse_astro_island, parse_html, parse_html_li_block,
                         parse_page, resolve_link, same_site_url, unwrap_astro, valid_chapter, validate_rules)
