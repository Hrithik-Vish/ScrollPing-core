"""engines/json_in_html.py - mode "json_in_html": the data sits in JSON inside a <script> tag (flamecomics, comix, tappytoon)."""

import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote


from src.novel_links import clean_title

from src.parsers._common import _chapter_text, _item_link, _normalise_slug, valid_chapter


# ============================================================================================
# json_in_html: the data sits in JSON inside a <script> tag (flamecomics, comix, tappytoon). The rule names
#   json_source.script_selector   which <script> holds the JSON
#   json_source.list_path         steps from the JSON root to the list of items. A step is a text (a key of an
#                                 object) or {"where": {"title": "Latest"}} (the first object of a list whose fields
#                                 equal those values). A block is found by what it SAYS, never by its position, and
#                                 a block that is not there fails the run loudly instead of reading another one.
#   json_source.slug_field / title_field / chapter_field
#                                 {"key_where": {"startswith": "...", "contains": ["...", "..."]}} (the value of the
#                                 first key of an object that starts and contains those texts: how comix names its lists)
#   json_source.chapter_list_field  optional: the item holds a list of chapters; the highest one counts
#   json_source.title_url_field   optional: the item's own link to its title page (tier 2, preferred to title_url_template)
#   json_source.age_text_field    optional: text like "6h ago"; the oldest one is reported as window_minutes
#   json_source.chapter_token_field + chapter_url_template ("/series/{slug}/{token}")  the tier 1 link
# plus the usual link_tier / title_url_template. Everything read from the JSON is untrusted: numbers go through
# valid_chapter, links through resolve_link (same host, sane length) and every value put in a URL is quoted.
# ============================================================================================

MAX_JSON_ITEMS = 2000        # entries read from one list; a latest-updates list is a few dozen
MAX_JSON_STEPS = 12          # longest list_path a rule may have


def _read_json_script(soup, selector):
    """The parsed JSON of the first element matching `selector`, or None (no such element, not JSON, too deep)."""
    try:
        tag = soup.select_one(selector)
    except Exception:
        return None
    if tag is None:
        return None
    text = tag.string if tag.string is not None else tag.get_text()
    try:
        return json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None


def _same_json_value(found, wanted):
    return type(found) is type(wanted) and found == wanted


def _walk_json_path(data, steps):
    """(found, value) after following the rule's steps. Anything that does not fit gives (False, None)."""
    current = data
    for step in steps:
        if isinstance(step, str):
            if not isinstance(current, dict) or step not in current:
                return False, None
            current = current[step]
        elif isinstance(step, dict) and set(step) == {"where"} and isinstance(step["where"], dict) and step["where"]:
            if not isinstance(current, list):
                return False, None
            wanted = step["where"]
            for element in current:
                if isinstance(element, dict) and all(k in element and _same_json_value(element[k], v) for k, v in wanted.items()):
                    current = element
                    break
            else:
                return False, None
        elif isinstance(step, dict) and step == {"values": True}:
            if not isinstance(current, dict):
                return False, None
            current = list(current.values())                  # an object keyed by id becomes the list of its entries
        elif isinstance(step, dict) and set(step) == {"key_where"} and isinstance(step["key_where"], dict):
            if not isinstance(current, dict):
                return False, None
            wanted = step["key_where"]
            prefix = wanted.get("startswith") or ""
            needles = wanted.get("contains") or []
            needles = [needles] if isinstance(needles, str) else needles
            for key, value in current.items():
                if isinstance(key, str) and key.startswith(prefix) and all(n in key for n in needles):
                    current = value
                    break
            else:
                return False, None
        else:
            return False, None
    return True, current


_AGE_RE = re.compile(r"^\s*(\d{1,4})\s*(mo|min|m|h|hr|d|w|y|sec|s)[a-z]*\s+ago\s*$", re.IGNORECASE)
_AGE_UNIT_MINUTES = {"s": 1 / 60, "sec": 1 / 60, "m": 1, "min": 1, "h": 60, "hr": 60, "d": 1440, "w": 10080,
                     "mo": 43200, "y": 525600}


def _age_minutes(text):
    """Minutes in a text like '21m ago' or '6h ago'; None for anything else."""
    match = _AGE_RE.match(text) if isinstance(text, str) else None
    if match is None:
        return None
    return round(int(match.group(1)) * _AGE_UNIT_MINUTES[match.group(2).lower()])


def _json_number(value):
    """("ok", float) for a usable chapter number, ("invalid", None) for a number the database cannot hold,
    ("skip", None) for something that is not a number at all."""
    if isinstance(value, bool) or value is None:
        return "skip", None
    try:
        float(value)
    except (TypeError, ValueError):
        return "skip", None
    chapter = valid_chapter(value)
    return ("ok", chapter) if chapter is not None else ("invalid", None)


def _best_json_chapter(entry, source):
    """(kind, chapter, raw_number, token) for one entry: the highest usable chapter, from the entry's chapter list
    when the rule has one, else from the entry itself."""
    list_field = source.get("chapter_list_field")
    if list_field:
        candidates = entry.get(list_field)
        if not isinstance(candidates, list):
            return "skip", None, None, None
    else:
        candidates = [entry]
    best, saw_invalid = None, False
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        raw = candidate.get(source["chapter_field"])
        kind, chapter = _json_number(raw)
        if kind == "invalid":
            saw_invalid = True
        elif kind == "ok" and (best is None or chapter > best[0]):
            best = (chapter, raw, candidate.get(source.get("chapter_token_field")) if source.get("chapter_token_field") else None)
    if best is not None:
        return "ok", best[0], best[1], best[2]
    return ("invalid" if saw_invalid else "skip"), None, None, None


def _utc_time(text):
    """A timezone-aware UTC datetime from ISO text like '2026-12-11T05:00:00Z', or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone(timezone.utc) if moment.tzinfo is not None else None


WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def pages_to_fetch(rules, now):
    """The URLs to fetch this run for a site with `fetch_pages`: the page of today's weekday (UTC) and of each of the
    `days_back` days before it, today's first, without repeats. A site without fetch_pages is just [its own URL]."""
    config = rules.get("fetch_pages")
    if not config:
        return None
    now = now.astimezone(timezone.utc)
    urls = []
    for back in range(config["days_back"] + 1):
        url = config["by_weekday"][WEEKDAY_KEYS[(now - timedelta(days=back)).weekday()]]
        if url not in urls:
            urls.append(url)
    return urls


def _merge_rank(item):
    """Lower is better: an item with a release signal first, then the higher chapter."""
    return (bool(item.get("quiet")), -(item.get("chapter") or 0))


def merge_pages(pages):
    """One page result out of several (see parse_page): items deduplicated by slug (a release signal beats none,
    then the higher chapter, then the first seen), titles joined, counts added up. Pure."""
    merged_items, order, titles = {}, [], {}
    diagnostics = {"json": "ok"}
    for page in pages:
        for item in page["items"]:
            slug = item.get("slug") or id(item)
            best = merged_items.get(slug)
            if best is None:
                merged_items[slug] = item
                order.append(slug)
            elif _merge_rank(best) > _merge_rank(item):
                merged_items[slug] = item
        for slug, title in page["titles"].items():
            titles.setdefault(slug, title)
        for key, value in page["diagnostics"].items():
            if key in ("invalid_chapters", "offsite_urls", "skipped_entries", "link_items", "link_fallbacks"):
                diagnostics[key] = diagnostics.get(key, 0) + value
            elif key == "window_minutes":
                diagnostics[key] = max(diagnostics.get(key, 0), value)
    items = [merged_items[slug] for slug in order]
    diagnostics.update({"items": len(items), "titles": len(titles), "lock": "n/a"})
    return {"items": items, "titles": titles, "diagnostics": diagnostics}


def _parse_json_page(soup, rules, stats, now):
    """(items, titles, ok, skipped). ok is False when the script, the JSON or the named block is not there, or when
    most entries are unusable: the run then fails and says so, there is no fallback to reading other data."""
    source = rules["json_source"]
    data = _read_json_script(soup, source["script_selector"])
    if data is None:
        return [], {}, False, 0
    found, entries = _walk_json_path(data, source["list_path"])
    if not found or not isinstance(entries, list):
        return [], {}, False, 0
    entries = entries[:MAX_JSON_ITEMS]

    items, titles = [], {}
    skipped = invalid = link_items = link_fallbacks = 0
    oldest_minutes = None
    token_template = source.get("chapter_url_template")
    for entry in entries:
        if not isinstance(entry, dict):
            skipped += 1
            continue
        raw_slug = entry.get(source["slug_field"])
        if isinstance(raw_slug, bool) or not isinstance(raw_slug, (str, int)):
            skipped += 1
            continue
        slug_raw = str(raw_slug).strip()
        slug = _normalise_slug(slug_raw, rules)
        if not slug:
            skipped += 1
            continue
        quiet = False
        if source.get("released_flag_field") or source.get("released_time_field"):
            # a chapter counts as released only when the site's own flag says so AND its time has come: an entry
            # without a readable flag/time is unusable (counts toward the 'most entries unusable' failure), one
            # that is simply not released yet stays in the list as a title with no release signal ("quiet")
            flag_field, time_field = source.get("released_flag_field"), source.get("released_time_field")
            flag = entry.get(flag_field) if flag_field else True
            moment = _utc_time(entry.get(time_field)) if time_field else now
            if not isinstance(flag, bool) or moment is None:
                skipped += 1
                continue
            quiet = not flag or moment > now
        kind, chapter, raw_number, token = _best_json_chapter(entry, source)
        if kind == "invalid":
            invalid += 1
            continue
        if kind != "ok":
            skipped += 1
            continue

        tier1 = None
        if token_template and isinstance(token, (str, int)) and not isinstance(token, bool) and str(token).strip():
            tier1 = token_template.format(slug=quote(slug_raw, safe="-_.~!':"), token=quote(str(token).strip(), safe=""))
        own_title_url = entry.get(source["title_url_field"]) if source.get("title_url_field") else None
        url, tier = _item_link(slug_raw, tier1, rules, own_title_url)
        link_items += 1
        link_fallbacks += tier > rules["link_tier"]
        if source.get("age_text_field"):
            age = _age_minutes(entry.get(source["age_text_field"]))
            if age is not None and (oldest_minutes is None or age > oldest_minutes):
                oldest_minutes = age

        title = clean_title(entry.get(source["title_field"]))
        if title:
            titles.setdefault(slug, title)
        items.append({
            "href": url, "chapter_text": _chapter_text(raw_number), "locked": False, "title": title,
            "slug": slug, "chapter": chapter, "unlock_at": None, "chapter_url": url, "link_tier": tier,
            **({"quiet": True} if quiet else {}),
        })

    stats["invalid_chapters"] = stats.get("invalid_chapters", 0) + invalid
    stats["link_items"], stats["link_fallbacks"] = link_items, link_fallbacks
    if oldest_minutes is not None:
        stats["window_minutes"] = oldest_minutes          # how far back this listing reaches (age of its oldest item)
    if skipped * 2 > len(entries):
        return [], {}, False, skipped
    return items, titles, True, skipped


def run(soup, html, rules, stats, now, diagnostics):
    """(items, titles) for a site whose data is JSON in a script tag; fills diagnostics["json"]."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    items, titles, json_ok, json_skipped = _parse_json_page(soup, rules, stats, now)
    diagnostics["json"] = "ok" if json_ok else "missing"
    if json_skipped:
        diagnostics["skipped_entries"] = json_skipped
    return items, titles
