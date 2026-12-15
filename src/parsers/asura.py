"""asura.py - Asura Scans: chapter data and lock state read from the <astro-island> props of the page.
This is the one parser that is really specific to a single site; it is selected by "parser": "asura"
(or, for older rules, by a lock_detection block in an html-mode site)."""

import json
from datetime import timedelta
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from src.novel_links import clean_title

from src.parsers.engines.html_links import _href_items
from src.parsers._common import _chapter_text, _normalise_slug, _parse_iso, same_site_url, valid_chapter


DEFAULT_FALLBACK_WINDOW_HOURS = 6


def unwrap_astro(value):
    """Astro props are [0, plain_or_object] or [1, [wrapped, ...]]."""
    if isinstance(value, list) and len(value) == 2 and value[0] in (0, 1):
        kind, payload = value
        if kind == 1:
            return [unwrap_astro(v) for v in payload] if isinstance(payload, list) else payload
        if isinstance(payload, dict):
            return {k: unwrap_astro(v) for k, v in payload.items()}
        return payload
    return value  # unknown shape: returned as is, the validation in parse_astro_island catches it


def parse_astro_island(html, rules, soup=None):
    """Read asura-style chapter data out of an <astro-island> props attribute.
    Returns {"items", "titles", "skipped", "slug_mismatches", "invalid_chapters", "offsite_urls"} or None when the island is missing or
    malformed (more than half the entries unusable). Needs the whole site rules: base_url and
    slug_hash_strip_regex are used as well as lock_detection."""
    lock_rules = rules.get("lock_detection") or {}
    fields = lock_rules.get("fields") or {}
    list_key = lock_rules.get("list_key", "chapters")
    if soup is None:
        soup = BeautifulSoup(html, "lxml")

    islands = soup.find_all("astro-island")
    component = lock_rules.get("component")
    matching = [i for i in islands if component and component in (i.get("component-url") or "")]
    candidates = matching + [i for i in islands if i not in matching] if matching else islands

    entries = None
    for island in candidates:
        try:
            props = json.loads(island.get("props") or "")
        except (ValueError, TypeError):
            continue
        if not isinstance(props, dict):
            continue
        unwrapped = {k: unwrap_astro(v) for k, v in props.items()}
        found = unwrapped.get(list_key)
        if isinstance(found, list) and found and all(isinstance(e, dict) for e in found):
            entries = found
            break
    if entries is None:
        return None

    f_url, f_slug, f_chapter = fields.get("public_url"), fields.get("slug"), fields.get("chapter")
    f_title, f_locked = fields.get("title"), fields.get("is_locked")
    f_published, f_unlock = fields.get("published_at"), fields.get("unlock_at")
    window = timedelta(hours=lock_rules.get("fallback_window_hours", DEFAULT_FALLBACK_WINDOW_HOURS))
    base_url = rules.get("base_url", "")

    items, titles, skipped, mismatches, invalid, offsite = [], {}, 0, 0, 0, 0
    for entry in entries:
        public_url = entry.get(f_url) if f_url else None
        slug_field = entry.get(f_slug) if f_slug else None
        number = entry.get(f_chapter) if f_chapter else None
        if f_locked not in entry or number is None or not (public_url or slug_field):
            skipped += 1
            continue
        try:
            float(number)
        except (TypeError, ValueError):
            skipped += 1
            continue
        chapter = valid_chapter(number)
        if chapter is None:
            # a number, but not one the database can hold (huge, infinite, NaN, negative): counted apart from
            # `skipped` so a few hostile entries cannot make a healthy island look malformed (SA-005)
            invalid += 1
            continue
        chapter_text = _chapter_text(number)

        derived = None
        if isinstance(public_url, str) and public_url.strip():
            derived = _normalise_slug(public_url.strip("/").split("/")[-1], rules) or None
        slug = derived or _normalise_slug(slug_field if isinstance(slug_field, str) else "", rules)
        if not slug:
            skipped += 1
            continue
        if derived and isinstance(slug_field, str) and slug_field.strip() \
                and _normalise_slug(slug_field, rules) != derived:
            mismatches += 1

        if isinstance(public_url, str) and public_url.strip():
            url = urljoin(base_url, f"{public_url.rstrip('/')}/chapter/{chapter_text}")
        else:
            url = urljoin(base_url, f"/comics/{slug}/chapter/{chapter_text}")

        if not same_site_url(url, base_url):
            offsite += 1               # the page data points the chapter at another host: never stored or sent (SA-009)
            continue

        locked = bool(entry.get(f_locked))
        unlock = _parse_iso(entry.get(f_unlock)) if f_unlock else None
        if unlock is None and locked:
            published = _parse_iso(entry.get(f_published)) if f_published else None
            unlock = published + window if published else None

        title = clean_title(entry.get(f_title)) if f_title else None
        if title:
            titles.setdefault(slug, title)

        items.append({
            "href": url,
            "chapter_text": None,
            "locked": locked,
            "title": title,
            "slug": slug,
            "chapter": chapter,
            "unlock_at": unlock.isoformat() if unlock else None,
        })

    if skipped * 2 > len(entries) or not items:
        return None
    return {"items": items, "titles": titles, "skipped": skipped, "slug_mismatches": mismatches,
            "invalid_chapters": invalid, "offsite_urls": offsite}


def run(soup, html, rules, stats, now, diagnostics):
    """(items, titles) read from the astro island; plain links (no lock state) when the island is missing."""
    island = parse_astro_island(html, rules, soup=soup)
    if island is not None:
        diagnostics["lock"] = "ok"
        diagnostics["skipped_entries"] = island["skipped"]
        diagnostics["slug_mismatches"] = island["slug_mismatches"]
        stats["invalid_chapters"] += island["invalid_chapters"]
        stats["offsite_urls"] += island["offsite_urls"]
        return island["items"], island["titles"]
    # Island missing or malformed: alerts must still work, so fall back to plain links.
    items = _href_items(soup, rules, None, stats)
    for item in items:
        item["locked"] = None
    diagnostics["lock"] = "missing"
    return items, {}
