"""flamecomics.py - Flame Comics (flamecomics.xyz): JSON in script#__NEXT_DATA__, the "Latest" block.

Its rules are in sites/flamecomics.json. This file is the place for anything this site needs that the shared engine
does not do: if the site changes its page, adjust here (or in the JSON) without touching any other site.
"""

from src.parsers.engines import json_in_html


def run(soup, html, rules, stats, now, diagnostics):
    return json_in_html.run(soup, html, rules, stats, now, diagnostics)
