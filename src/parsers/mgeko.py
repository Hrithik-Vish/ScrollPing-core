"""mgeko.py - Mgeko (mgeko.cc): one chapter per <li class=novel-item> block.

Its rules are in sites/mgeko.json. This file is the place for anything this site needs that the shared engine
does not do: if the site changes its page, adjust here (or in the JSON) without touching any other site.
"""

from src.parsers.engines import li_block


def run(soup, html, rules, stats, now, diagnostics):
    return li_block.run(soup, html, rules, stats, now, diagnostics)
