"""_common.py - helpers every parser shares: chapter validation, slug normalisation, same-site check, link tiers.
No site names in here."""

import math
import re
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urljoin, urlparse


from src.novel_links import has_unsafe_chars, normalize_host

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
# A site declares its STARTING tier in the site files in sites/ ("link_tier"). Per item, if that tier's URL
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
