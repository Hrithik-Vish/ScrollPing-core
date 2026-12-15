"""engines/html_links.py - mode "html": chapter items from plain <a href> links, titles from a CSS selector,
optional lock badge (hivetoons, vortexscans, kunmanga)."""

import re
from urllib.parse import urldefrag

from bs4 import BeautifulSoup

from src.novel_links import clean_title

from src.parsers._common import _normalise_slug, _site_path, _slug_from_link, valid_chapter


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


def run(soup, html, rules, stats, now, diagnostics):
    """(items, titles) for a plain-links site; fills diagnostics["lock"] when the rule has a lock_badge."""
    badge_rules = rules.get("lock_badge")
    items = _href_items(soup, rules, badge_rules, stats)
    titles = _selector_titles(soup, rules)
    if badge_rules:
        diagnostics["lock"] = _badge_lock_diagnostic(soup, badge_rules)
    return items, titles
