"""_registry.py - finds the per-site parser files in this folder and picks the parser for a site's rules.

A site's parser is any module here that defines run(soup, html, rules, stats, now, diagnostics) -> (items, titles);
adding a site means adding its file (and its sites/<name>.json), nothing is listed anywhere else.
Rules choose it with "parser": "<module name>". Rules without that key (ad-hoc rules, older rules) get the shared
engine of their mode, exactly as before.
"""

import importlib
import pkgutil
from pathlib import Path

from src.parsers.engines import html_links, json_in_html, li_block

_SKIP = {"engines"}


def _discover():
    found = {}
    for info in pkgutil.iter_modules([str(Path(__file__).parent)]):
        if info.name.startswith("_") or info.name in _SKIP:
            continue
        module = importlib.import_module(f"src.parsers.{info.name}")
        if callable(getattr(module, "run", None)):
            found[info.name] = module
    return found


SITE_PARSERS = _discover()


def site_parser_names():
    return sorted(SITE_PARSERS)


def parser_for(rules):
    """The parser module for one site's rules."""
    name = rules.get("parser")
    if name in SITE_PARSERS:
        return SITE_PARSERS[name]
    mode = rules.get("mode")
    if mode == "html_li_block":
        return li_block
    if mode == "json_in_html":
        return json_in_html
    if rules.get("lock_detection"):
        return SITE_PARSERS["asura"]                 # older rules: an astro-island lock block selects the asura parser
    return html_links
