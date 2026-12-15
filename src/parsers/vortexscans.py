"""vortexscans.py - Vortex Scans (vortexscans.org): plain chapter links, lock badge from the row class.

Its rules are in sites/vortexscans.json. This file is the place for anything this site needs that the shared engine
does not do: if the site changes its page, adjust here (or in the JSON) without touching any other site.
"""

from src.parsers.engines import html_links


def run(soup, html, rules, stats, now, diagnostics):
    return html_links.run(soup, html, rules, stats, now, diagnostics)
