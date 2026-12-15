import json
import math
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote, urldefrag, urljoin, urlparse

import soupsieve
from bs4 import BeautifulSoup

from src.novel_links import clean_title, has_unsafe_chars, normalize_host

# The chapter columns (novels.latest_chap and pending_notifications.chapter) are numeric(7,2), so the database
# cannot hold more than 99,999.99. A bigger number on a listing page is a date or id in a link, a typo, or
# a hostile value (SA-005): it is never stored or queued.
MAX_CHAPTER = 99999


def valid_chapter(value):
    """The chapter as a float when it is a real, finite number from 0 to MAX_CHAPTER, else None.
    Accepts numbers and numeric text; rejects booleans, NaN, infinity (also what '1e999' turns into),
    negatives and anything above MAX_CHAPTER."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0 or number > MAX_CHAPTER:
        return None
    return number

def parse_html(file):
    soup = BeautifulSoup(file,"lxml")

    html_content = soup.find_all("a", href = re.compile(r"[/-]?(chapters?|chs?|episodes?|eps?|comics?|titles?|series|mangas?)[/-]?(\d+(\.\d+)?)"))
    #re.compile needs working with edge cases re.compile(r"[/-]?(chapters?|chs?|episodes?|eps?|titles?)[/-]?(\d+(\.\d+)?)"
    
    html_data = []

    for links in html_content:
        html_url = links.get("href")
        if html_url:
            html_data.append(html_url)
    
    return html_data


def parse_html_li_block(file, rules):
    soup = BeautifulSoup(file, "lxml")

    blocks = []

    for item in soup.select(rules["item_selector"]):
        identity_tag = item.select_one(rules["identity_selector"])
        chapter_tag = item.select_one(rules["chapter_text_selector"])

        if identity_tag is None or chapter_tag is None:
            continue

        identity = identity_tag.get(rules["identity_attr"])
        chapter_text = chapter_tag.get_text(strip=True)

        if identity and chapter_text:
            blocks.append({"identity": identity, "chapter_text": chapter_text})

    return blocks

# ============================================================================================
# parse_page: one entry point that returns everything the compile step needs (spec section 7).
# Pure: html text + site rules in, plain data out. No network, no database.
#
#   {"items":  [{"href", "chapter_text", "locked", "title", "slug", "chapter", "unlock_at"}, ...],
#    "titles": {slug: title},
#    "diagnostics": {"items": int, "titles": int, "lock": "ok" | "missing" | "n/a", ...counts only}}
#
# item["locked"] is True/False when lock state is known and None when it is not (asura island
# missing). Sites without locks report False.
# ============================================================================================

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


def _parse_iso(value):
    """ISO 8601 text (trailing Z accepted) -> aware UTC datetime, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _chapter_text(number):
    """Chapter number as the site writes it in its own links: 156 not 156.0, 12.5 stays 12.5."""
    if isinstance(number, str):
        text = number.strip()
        value = float(text)
    else:
        value = float(number)
        text = repr(number) if isinstance(number, float) else str(number)
    if value.is_integer():
        return str(int(value))
    return text


def _normalise_slug(raw, rules):
    """unquote, lowercase, strip the site's hash suffix. The same normalisation novel_links applies
    to a pasted link, so the slug the scraper finds equals the slug stored for a user."""
    slug = unquote(raw or "").strip().lower()
    if has_unsafe_chars(slug):
        return ""                      # a control character or whitespace INSIDE the slug: not a usable slug (SA-008)
    strip_regex = rules.get("slug_hash_strip_regex")
    if strip_regex:
        slug = re.sub(strip_regex, "", slug)
    return slug


def same_site_url(url, base_url):
    """True only for a plain http(s) URL whose host is the site's own host (www-insensitive). Anything odd is refused:
    user info (user@host), backslashes, whitespace or control characters, a port other than 80/443 or the site's own. Python and
    browsers disagree about such URLs ('https://evil.com\\@site.com'), so they are not allowed to pass (SA-009)."""
    try:
        if not isinstance(url, str) or "\\" in url or has_unsafe_chars(url):
            return False
        parsed, base = urlparse(url), urlparse(base_url)
        if parsed.scheme not in ("http", "https") or parsed.username is not None or parsed.password is not None:
            return False
        if parsed.port not in (None, 80, 443, base.port):          # the site's own port is fine, any other is not
            return False
        host = normalize_host(parsed.hostname)
        return bool(host) and host == normalize_host(base.hostname)
    except ValueError:
        return False


# ============================================================================================
# Link tiers (site expansion): every notification row carries ONE url, chosen by tier.
#   1  direct link to the latest chapter
#   2  the title's own page (the chapter number is still shown in the message)
#   3  the site's home URL
# A site declares its STARTING tier in site_parse_rules.json ("link_tier"). Per item, if that tier's URL
# cannot be formed (missing, off-site, odd characters, too long) the next tier down is tried, so the chapter
# number is never lost. A site without "link_tier" does not use any of this and behaves exactly as before.
# ============================================================================================

LINK_TIERS = (1, 2, 3)
MAX_LINK_URL_LEN = 1000      # the same limit telegramMessenger.MAX_URL_LEN applies when it builds the link


def _usable_link(url, base_url):
    """True for a link the messenger will accept as is: plain http(s), this site's own host, sane length."""
    if not isinstance(url, str):
        return False
    url = url.strip()
    return bool(url) and len(url) <= MAX_LINK_URL_LEN and same_site_url(url, base_url)


def resolve_link(start_tier, tier_urls, base_url):
    """(url, tier_used) for one item. tier_urls is {1: url_or_None, 2: url_or_None}; tier 3 is always the site's
    home URL. Starts at start_tier and falls back one tier at a time, so it always returns something."""
    for tier in range(start_tier, 3):
        candidate = (tier_urls or {}).get(tier)
        if _usable_link(candidate, base_url):
            return candidate.strip(), tier
    return urljoin(base_url, "/"), 3


def fallback_run(diagnostics):
    """Whether this run's whole listing fell below the site's starting tier: True when every scored item did,
    False when at least one item kept the starting tier, None when there is no evidence either way (a site that does
    not use link tiers, or a page where nothing could be scored, which is a failed run, not a clean one). One run's
    answer only: the 'sustained for N runs' rule is applied by the database, and None leaves its streak alone."""
    scored = (diagnostics or {}).get("link_items")
    if not scored:
        return None
    return diagnostics.get("link_fallbacks", 0) == scored


def _site_path(href, rules):
    """Path of a link if it is relative or points at this site, else None (external links ignored)."""
    parsed = urlparse(href or "")
    if parsed.netloc:
        base_host = normalize_host(urlparse(rules.get("base_url", "")).hostname)
        if not base_host or normalize_host(parsed.hostname) != base_host:
            return None
    return unquote(parsed.path)


def _slug_from_link(href, rules):
    """Slug of a novel's own link (title anchors, series cards) via the site's novel_link_patterns."""
    path = _site_path(href, rules)
    if path is None:
        return None
    for pattern in rules.get("novel_link_patterns") or []:
        match = re.match(pattern, path)
        if match:
            slug = _normalise_slug(match.group("slug"), rules)
            return slug or None
    return None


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


def _chapter_from_href(href, rules):
    """(slug, chapter) for a chapter link, using the same segment_count / chapter_regex logic the
    compile step has always used; None when the link is not a chapter link of this site.
    The chapter is None when the link is a chapter link whose number the database cannot hold (SA-005)."""
    path = _site_path(href, rules)
    if path is None:
        return None
    segments = path.strip("/").split("/")
    if len(segments) != rules.get("segment_count") or len(segments) < 2:
        return None
    match = re.compile(rules["chapter_regex"]).search("/".join(segments[-2:]))
    if not match:
        return None
    slug = _normalise_slug(segments[1], rules)
    if not slug:
        return None
    return slug, valid_chapter(match.group(1))


def _href_items(soup, rules, badge_rules, stats=None):
    """Chapter items from plain <a href> links. Fragments are dropped first (hive/vortex also link
    '/series/x/chapter-5#comment-123' to a chapter's comments, which must never become the chapter URL).
    Duplicate links (a chapter shown in several page sections) are merged; a chapter counts as locked
    if any copy of its link carries the lock class. A link whose chapter number the database cannot hold is
    dropped; when `stats` is given, the number of such links is added to stats["invalid_chapters"]."""
    locked_class = (badge_rules or {}).get("locked_class")
    by_href = {}
    invalid = set()
    for anchor in soup.find_all("a", href=True):
        href = urldefrag(anchor["href"])[0]
        found = _chapter_from_href(href, rules)
        if found is None:
            continue
        slug, chapter = found
        if chapter is None:
            invalid.add(href)
            continue
        locked = (locked_class in (anchor.get("class") or [])) if locked_class else False
        if href in by_href:
            by_href[href]["locked"] = by_href[href]["locked"] or locked
            continue
        by_href[href] = {
            "href": href, "chapter_text": None, "locked": locked, "title": None,
            "slug": slug, "chapter": chapter, "unlock_at": None,
        }
    if stats is not None:
        stats["invalid_chapters"] = stats.get("invalid_chapters", 0) + len(invalid)
    return list(by_href.values())


def _selector_titles(soup, rules):
    """{slug: title} from every element matching title_selector (slug from the element's own href)."""
    selector = rules.get("title_selector")
    if not selector:
        return {}
    attr = rules.get("title_attr")
    titles = {}
    for element in soup.select(selector):
        slug = _slug_from_link(element.get("href"), rules)
        if not slug:
            continue
        title = clean_title(element.get(attr) if attr else element.get_text())
        if title:
            titles.setdefault(slug, title)
    return titles


def _badge_lock_diagnostic(soup, badge_rules):
    """"ok" when the lock icon and the lock class are both absent (a quiet moment) or the class is
    present; "missing" when the icon is on the page but no element has the class (site renamed it)."""
    icons = len(soup.select(badge_rules["marker_selector"])) if badge_rules.get("marker_selector") else 0
    classed = len(soup.find_all(class_=badge_rules["locked_class"])) if badge_rules.get("locked_class") else 0
    return "missing" if icons > 0 and classed == 0 else "ok"


def _item_link(slug, tier1_candidate, rules, tier2_candidate=None):
    """(url, tier) for one item of a site that declares link_tier. `slug` is the slug exactly as the site writes it
    (case kept: manhuaplus.top has a mixed-case one), because it goes into the title page URL. `tier1_candidate` is
    the site's own chapter link (relative or absolute) or None when the page gives none; `tier2_candidate` is the
    site's own link to the title's page when the data carries one (comix), which is preferred to the template."""
    base_url = rules.get("base_url", "")
    tier_urls = {}
    if tier1_candidate and str(tier1_candidate).strip():
        tier_urls[1] = urljoin(base_url, str(tier1_candidate).strip())
    template = rules.get("title_url_template")
    if isinstance(tier2_candidate, str) and tier2_candidate.strip():
        tier_urls[2] = urljoin(base_url, tier2_candidate.strip())
    elif template and slug:
        tier_urls[2] = urljoin(base_url, template.format(slug=quote(slug, safe="-_.~!':")))
    return resolve_link(rules["link_tier"], tier_urls, base_url)


def _li_block_link(slug, chapter_href, rules):
    """(url, tier) for one li_block item: tier 1 is the chapter anchor's own href when the rule says so."""
    anchor = chapter_href if rules.get("chapter_url_from") == "chapter_anchor" else None
    return _item_link(slug, anchor, rules)


def _parse_li_block_page(soup, rules, stats=None):
    items, titles = [], {}
    invalid = 0
    chapter_re = re.compile(rules["chapter_regex"])
    tiered = type(rules.get("link_tier")) is int and rules["link_tier"] in LINK_TIERS     # a bad value means no tiers
    link_items = link_fallbacks = 0
    for block in soup.select(rules["item_selector"]):
        identity_tag = block.select_one(rules["identity_selector"])
        identity = identity_tag.get(rules["identity_attr"]) if identity_tag is not None else None
        slug = slug_raw = None
        if identity:
            parts = urlparse(identity).path.strip("/").split("/")
            slug_raw = unquote(parts[-1]) if parts and parts[-1] else None
            slug = slug_raw.lower() if slug_raw else None      # the match key is lowercase, as /add stores it

        title_tag = block.select_one(rules["title_selector"]) if rules.get("title_selector") else None
        title = clean_title(title_tag.get_text()) if title_tag is not None else None
        if slug and title:
            titles.setdefault(slug, title)

        chapter_tag = block.select_one(rules["chapter_text_selector"])
        chapter_text = chapter_tag.get_text(strip=True) if chapter_tag is not None else None
        if not identity or not chapter_text:
            continue
        match = chapter_re.search(chapter_text)
        chapter = None
        if match:
            chapter = valid_chapter(match.group(1).replace("-", "."))
            if chapter is None:
                invalid += 1                     # e.g. 'Chapter 99999999' or '1-2-3' (SA-005)
                continue
        item = {
            "href": identity, "chapter_text": chapter_text, "locked": False, "title": title,
            "slug": slug, "chapter": chapter, "unlock_at": None,
        }
        if tiered and chapter is not None:
            # every item with a readable number is scored, not only the tracked ones, so a markup change shows up
            # even on a day without a new chapter (the run-level flag is read from these counts)
            url, tier = _li_block_link(slug_raw, chapter_tag.get("href"), rules)
            item["chapter_url"], item["link_tier"] = url, tier
            link_items += 1
            link_fallbacks += tier > rules["link_tier"]
        items.append(item)
    if stats is not None:
        stats["invalid_chapters"] = stats.get("invalid_chapters", 0) + invalid
        if tiered:
            stats["link_items"], stats["link_fallbacks"] = link_items, link_fallbacks
    return items, titles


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


def parse_page(html, rules, now=None):
    soup = BeautifulSoup(html, "lxml")
    diagnostics = {"items": 0, "titles": 0, "lock": "n/a"}
    stats = {"invalid_chapters": 0, "offsite_urls": 0}

    if rules.get("mode") == "html_li_block":
        items, titles = _parse_li_block_page(soup, rules, stats)
    elif rules.get("mode") == "json_in_html":
        items, titles, json_ok, json_skipped = _parse_json_page(soup, rules, stats, (now or datetime.now(timezone.utc)).astimezone(timezone.utc))
        diagnostics["json"] = "ok" if json_ok else "missing"
        if json_skipped:
            diagnostics["skipped_entries"] = json_skipped
    elif rules.get("lock_detection"):
        island = parse_astro_island(html, rules, soup=soup)
        if island is not None:
            items, titles = island["items"], island["titles"]
            diagnostics["lock"] = "ok"
            diagnostics["skipped_entries"] = island["skipped"]
            diagnostics["slug_mismatches"] = island["slug_mismatches"]
            stats["invalid_chapters"] += island["invalid_chapters"]
            stats["offsite_urls"] += island["offsite_urls"]
        else:
            # Island missing or malformed: alerts must still work, so fall back to plain links.
            items = _href_items(soup, rules, None, stats)
            for item in items:
                item["locked"] = None
            titles = {}
            diagnostics["lock"] = "missing"
    else:
        badge_rules = rules.get("lock_badge")
        items = _href_items(soup, rules, badge_rules, stats)
        titles = _selector_titles(soup, rules)
        if badge_rules:
            diagnostics["lock"] = _badge_lock_diagnostic(soup, badge_rules)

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


# ============================================================================================
# validate_rules: sanity-check site_parse_rules.json. Returns a list of problems (empty = fine).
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



# this is for testing the function
# with open("html_txt.txt", "r", encoding="utf-8") as file:
#     html_file = file.read()

# url_list = parse_html(html_file)

# if url_list:
#     with open("a_tags.txt", "w", encoding = "utf-8") as file:
#         for links in url_list:
#             file.write(f"{links}\n")
#     print("Done writing all href's")



# -------------------------------------------------------------------------------------------------------------
# Sites on which parsing is working perfectly:
# SITES_WORKING = [
#     {"site_name": "asurascans", "url": "https://asurascans.com/", "priority": "core", "mode": "html"},
#     {"site_name": "hivetoons", "url": "https://hivetoons.org/", "priority": "core", "mode": "html"},
#     {"site_name": "kunmanga", "url": "https://www.kunmanga.online/", "priority": "core", "mode": "html"},
#     {"site_name": "vortexscans", "url": "https://vortexscans.org/", "priority": "secondary", "mode": "html"},
# ]


# Sites on which parsing is not working (mainly whose output is different from pure HTML type):
# SITES_NOT_WORKING = [
#     {"site_name": "mgeko", "url": "https://www.mgeko.cc/jumbo/manga/", "priority": "secondary", "mode": "html_li_block"},
#     {
#         "site_name": "mangadex",
#         "url": "https://api.mangadex.org/chapter?includes[]=manga&order[publishAt]=desc&limit=32&offset=0",
#         "priority": "secondary",
#         "mode": "json",
#     }
# ]
# -------------------------------------------------------------------------------------------------------------