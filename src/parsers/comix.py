"""comix.py - Comix (comix.li): JSON in script#initial-data, the hot/latest list.

Its rules are in sites/comix.json. This file is the place for anything this site needs that the shared engine
does not do: if the site changes its page, adjust here (or in the JSON) without touching any other site.
"""

from src.parsers.engines import json_in_html


def run(soup, html, rules, stats, now, diagnostics):
    return json_in_html.run(soup, html, rules, stats, now, diagnostics)
