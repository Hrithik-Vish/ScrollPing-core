"""sites.py - loads the per-site rules from the sites/ folder.

    sites/<name>.json   one file per site: its "url" (the key everything else uses) plus its rules
    sites/_order.json   the file names, in the order sites are shown to users

load_rules() returns {url: rules} in that order, the same shape the single rules file used to have. A file that is
not listed, a listed file that does not exist, a repeated url or a file that is not valid JSON stops the load with
a clear message instead of silently dropping a site.
"""

import json
from pathlib import Path

SITES_DIR = Path(__file__).resolve().parent.parent / "sites"
ORDER_FILE = "_order.json"


def load_rules(sites_dir=SITES_DIR):
    folder = Path(sites_dir)
    try:
        order = json.loads((folder / ORDER_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"{folder / ORDER_FILE} could not be read: {type(error).__name__}") from None
    if not isinstance(order, list) or not all(isinstance(name, str) and name for name in order) \
            or len(set(order)) != len(order):
        raise ValueError(f"{ORDER_FILE} must be a list of unique site file names")

    on_disk = {path.stem for path in folder.glob("*.json") if path.name != ORDER_FILE}
    if on_disk != set(order):
        missing, unlisted = sorted(set(order) - on_disk), sorted(on_disk - set(order))
        raise ValueError(f"sites/ and {ORDER_FILE} disagree (listed but no file: {missing}; file but not listed: {unlisted})")

    rules = {}
    for name in order:
        try:
            site = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError(f"sites/{name}.json could not be read: {type(error).__name__}") from None
        url = site.pop("url", None) if isinstance(site, dict) else None
        if not isinstance(url, str) or not url:
            raise ValueError(f"sites/{name}.json needs a \"url\"")
        if url in rules:
            raise ValueError(f"sites/{name}.json repeats the url {url}")
        rules[url] = site
    return rules
