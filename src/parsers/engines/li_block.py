"""engines/li_block.py - mode "html_li_block": one chapter per list block (mgeko, manhuaplus)."""

import re
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup

from src.novel_links import clean_title

from src.parsers._common import LINK_TIERS, _item_link, valid_chapter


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


def run(soup, html, rules, stats, now, diagnostics):
    """(items, titles) for a list-block site."""
    return _parse_li_block_page(soup, rules, stats)
