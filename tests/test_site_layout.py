"""The layout of sites/ and src/parsers/: every site has its JSON file, its order entry and its parser file, and
a broken layout fails loudly instead of dropping a site."""

import json
import re

import pytest

from src import sites
from src.parsers import SITE_PARSERS, parser_for


def write_site(folder, name, url="https://a.example/", **extra):
    (folder / f"{name}.json").write_text(json.dumps({"url": url, **extra}), encoding="utf-8")


def write_order(folder, names):
    (folder / "_order.json").write_text(json.dumps(names), encoding="utf-8")


def test_every_site_file_is_listed_in_order_and_every_listed_file_exists():
    listed = json.loads((sites.SITES_DIR / "_order.json").read_text(encoding="utf-8"))
    on_disk = sorted(p.stem for p in sites.SITES_DIR.glob("*.json") if p.name != "_order.json")
    assert sorted(listed) == on_disk
    assert len(sites.load_rules()) == len(listed)


def test_every_site_parser_has_a_file_and_every_parser_file_belongs_to_a_site():
    rules = sites.load_rules()
    named = {r["parser"] for r in rules.values() if "parser" in r}
    assert named == set(SITE_PARSERS)
    for site in rules.values():
        if "parser" in site:
            assert re.fullmatch(r"[a-z0-9]+", site["parser"])
            assert parser_for(site) is SITE_PARSERS[site["parser"]]


def test_a_missing_unlisted_or_repeated_site_stops_the_load(tmp_path):
    write_site(tmp_path, "a")
    write_order(tmp_path, ["a", "b"])
    with pytest.raises(ValueError, match="disagree"):
        sites.load_rules(tmp_path)                       # listed but no file
    write_order(tmp_path, [])
    with pytest.raises(ValueError, match="disagree"):
        sites.load_rules(tmp_path)                       # a file that is not listed
    write_site(tmp_path, "b")                            # same url as "a"
    write_order(tmp_path, ["a", "b"])
    with pytest.raises(ValueError, match="repeats the url"):
        sites.load_rules(tmp_path)


def test_a_site_file_without_a_url_or_with_bad_json_stops_the_load(tmp_path):
    (tmp_path / "a.json").write_text("{}", encoding="utf-8")
    write_order(tmp_path, ["a"])
    with pytest.raises(ValueError, match="needs a"):
        sites.load_rules(tmp_path)
    (tmp_path / "a.json").write_text("{nope", encoding="utf-8")
    with pytest.raises(ValueError, match="could not be read"):
        sites.load_rules(tmp_path)


def test_a_rule_naming_a_parser_that_has_no_file_is_reported():
    from src import parsing
    rules = sites.load_rules()
    first = next(iter(rules))
    rules[first] = {**rules[first], "parser": "nosuchsite"}
    assert any("nosuchsite" in problem for problem in parsing.validate_rules(rules))
