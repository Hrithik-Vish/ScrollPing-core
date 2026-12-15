# parsing (the `src/parsers/` package)

## Layout
```
src/parsers/
  __init__.py      parse_page(), classify_site(), and re-exports
  _common.py       helpers every parser shares: chapter validation, slugs, same-site check, link tiers
  _registry.py     finds the per-site files below; parser_for(rules) picks one
  _validate.py     validate_rules()
  engines/         the shared machinery, one module per mode: html_links, li_block, json_in_html
  asura.py hivetoons.py kunmanga.py vortexscans.py mgeko.py manhuaplus.py flamecomics.py comix.py tappytoon.py
sites/             one JSON file per site: "url" + its rules; _order.json is the order users see
src/sites.py       load_rules() -> {url: rules}
src/parsing.py     old module name, only re-exports src.parsers
```
A site's rules choose its parser with `"parser": "<file name>"`. Each site file has `run(soup, html, rules, stats, now, diagnostics) -> (items, titles)`; most just call their engine, and that file is where a site's own quirks go when its front end changes. `asura.py` holds a real parser (the astro island). Rules without a `parser` key (ad-hoc rules in tests) get the engine of their `mode`, as before.
Adding a site = `sites/<name>.json` + `src/parsers/<name>.py` + one line in `sites/_order.json`. Removing one = delete the two files and the order line. `tests/test_site_layout.py` checks that the files, the order list and the parsers agree.

## Purpose
Turns a site's raw HTML into **what the pipeline needs to know**: which chapters are on the page, which novel each belongs to, what the novel is called, and whether the chapter is locked (and until when). Everything here is pure: HTML text and a rules dict in, plain data out. No network and no database; the only time input is the `now` argument of `parse_page` (used for the release check of `json_in_html` sites; tests pass a fixed one).

The entry point is `parse_page(html, rules, now=None)`. The older `parse_html` and `parse_html_li_block` are kept (and tested) but `main.py` no longer calls them; `parse_page` replaces both.

## `parse_page(html, rules, now=None)` → `{"items", "titles", "diagnostics"}`
```
items        [{"href", "chapter_text", "locked", "title", "slug", "chapter", "unlock_at"}, ...]
             sites with link_tier add "chapter_url" and "link_tier"; a json_in_html comic that is not released yet adds "quiet": true
titles       {slug: title}
diagnostics  {"items": n, "titles": n, "lock": "ok" | "missing" | "n/a", ...counts only}
```
- `slug` is normalised exactly like a pasted link is in [[novel_links]]: percent-decoded, lower-cased, and with the site's hash suffix stripped (`slug_hash_strip_regex`). If the scraper and the bot ever disagreed on a slug, a followed novel would silently never match; a test pins that they agree for every item of every fixture.
- `chapter` is a float (`12.5`), or `None` when a chapter text has no number.
- `locked` is `True` / `False`, or **`None` when the site's lock data could not be read** (asura without its page island). Sites without locks report `False`.
- `unlock_at` is an ISO 8601 UTC string or `None`.
- Which of three strategies runs depends on the site's rules:

| Rules contain | Strategy | Sites |
|---|---|---|
| `lock_detection` | read the page's `<astro-island>` data (below) | asurascans |
| `mode: html_li_block` | selector-based blocks | mgeko, manhuaplus.top |
| `mode: json_in_html` | JSON inside a `<script>` tag (below) | flamecomics, comix, tappytoon |
| otherwise | chapter links (`<a href>`), optional `lock_badge`, titles via `title_selector` | hivetoons, vortexscans, kunmanga |

### Link-based sites (hive, vortex, kunmanga)
- An `<a href>` is a chapter item when its path has `segment_count` segments and `chapter_regex` matches its last two segments. Links to other hosts are ignored; same-site absolute links count.
- **Fragments are dropped** before anything else. Hive and vortex also link `/series/x/chapter-425#comment-18624` (to the chapter's comments); without this, a comment link could become the chapter URL a user is sent to. After dropping the fragment it merges with the plain link.
- Duplicate links (a chapter shown in several page sections) are merged into one item; if any copy carries the lock class, the chapter counts as locked.
- **Titles** come from every element matching `title_selector` (its own `href` gives the slug via `novel_link_patterns`; its text, or the attribute named by `title_attr`, is the title; the first title seen for a slug wins). Hive and vortex use `a.line-clamp-2` with `title_attr: title`. Kunmanga renders titles in three different layouts; the real capture showed `.post-title h4 a` alone found only 16 of 45 novels, so the rule is the union `.post-title a, h5.widget-title a`. A series that has no title anchor on the page simply has no title (the bot and messenger fall back to a guess from the slug).
- **Lock badge** (`lock_badge`): a chapter is locked when its `<a>` has the class `locked_class` (`paid-chapter-row`). Careful: on the real pages almost every chapter row also has the class `newly-free-chapter-row`, so the match is an exact class-list check, never a substring like "free". Lock *state* only: these sites give no unlock time.
- `diagnostics.lock` is `missing` when the lock icon (`marker_selector`, `svg.lucide-lock`) is on the page but no element has the lock class (the site renamed it); otherwise `ok`. A quiet moment with no locked chapters is normal and not flagged.

### asurascans: the page island
Asura renders its latest updates from an `<astro-island>` element whose `props` attribute is JSON in Astro's wrapped format (`[0, value]`, `[1, [wrapped...]]`). `unwrap_astro` unwraps it; `parse_astro_island(html, rules)` finds the list named by `lock_detection.list_key` (`chapters`), preferring the island whose `component-url` contains `lock_detection.component` (`LatestUpdates`) but not depending on it.
- Each entry has the comic's public URL, slug, name, chapter number, `is_premium`, `published_at` and `early_access_until`. `locked = is_premium`; `unlock_at` is `early_access_until` converted to UTC. (Free chapters also carry an `early_access_until`, in the past; it is parsed but means nothing there.) In every sample the unlock time was exactly `published_at` plus 6 hours; if a locked entry has no usable unlock time, `published_at + fallback_window_hours` (6) is used.
- The chapter URL is built from the entry (`<public_url>/chapter/<n>`, written the way the site writes it: `156` not `156.0`, `12.5` as is). A test (spec check A) asserts that every URL built this way equals the URL of the matching `<a>` in the same page.
- The island holds more chapters than the page renders as links (300 against 60 in the capture), and is grouped by comic rather than sorted by time. That is fine: only the highest chapter per slug matters, and the island is the more complete source.
- If more than half of the entries are unusable, or no island is found, the island counts as missing: items fall back to the plain links with `locked = None`, titles are empty, and `diagnostics.lock` is `missing` (the site is `degraded`; alerts still flow).

### mgeko (`html_li_block`)
Per `li.novel-item` block: slug from the novel link (`a.list-body`), chapter text from `h5.chapter-title` (`Chapter 26-3-eng-li` → `26-3` → `26.3`), title from `h4.novel-title` (`title_selector`). Blocks without a chapter row (other sections of the page) contribute titles but no items. Edge case accepted for V1: `26-10` becomes `26.1`.

### manhuaplus.top (`html_li_block` with link tiers)
Per `.center-side .item` card (the page also has a stale carousel of `.item` elements outside `.center-side`, which the selector never reaches): slug from the title link (`h3 a.jtip`), chapter number from the text of the newest chapter anchor (`ul.comic-item li.chapter a`, first match = newest; `Chapter 541.1`), title from the same title link. The link a user is sent to is the chapter anchor's own `href` (`chapter_url_from: "chapter_anchor"`): the site writes sub-chapters with a hyphen (`chapter-541-1`) while the text says `541.1`, so the link is never rebuilt from the number. The slug is matched in lower case (as `/add` stores it) but the title page link keeps it as the site wrote it (`Disastrous-Necromancer` is a real mixed-case slug). Only dot decimals are read from the text: mgeko's `26-3` conversion belongs to mgeko's own regex.

### `json_in_html` sites (flamecomics, comix, tappytoon)
Some sites hold their data as JSON inside a `<script>` tag. The rule's `json_source` names it: `script_selector`, a `list_path` of steps from the JSON root to the list of items, and the field names (`slug_field`, `title_field`, `chapter_field`, optionally `chapter_list_field`, `chapter_token_field` + `chapter_url_template`, `title_url_field`, `age_text_field`, `released_flag_field`, `released_time_field`). A step is a key, `{"where": {"title": "Latest"}}` (the first object of a list whose fields equal those values), `{"key_where": {"startswith": "...", "contains": [...]}}` (the value of the first key of an object that starts and contains those texts) or `{"values": true}` (an object keyed by id becomes the list of its entries). **A block is found by what it says, never by its position**, and a block that is not there fails the run loudly instead of reading another list.
- If the script is missing, is not JSON (or is nested absurdly deep), the path does not lead to a list, or more than half of the entries are unusable, `diagnostics.json` is `missing`, no item is returned and the site is `failed` (`page data not found (script, block or entries missing)`). An empty list is fine JSON but has no items, so it is `failed` too (`no chapter items found`).
- Per entry: the slug must be text or a whole number (normalised like a pasted link); the chapter comes from the highest usable chapter of `chapter_list_field`, or from `chapter_field` on the entry itself (numbers or text like `"85.00"`; through `valid_chapter`, so out-of-range numbers are dropped and counted in `invalid_chapters`, and non-numbers are skipped). At most `MAX_JSON_ITEMS = 2000` entries are read.
- **Links** are built per the tiers below. Everything taken from the JSON that goes into a URL is percent-encoded, and the result must pass `same_site_url`.
- **Release signal** (`released_flag_field` / `released_time_field`, tappytoon): a comic counts as released only when the site's own flag is `true` **and** its newest-chapter time (ISO, any offset, compared in UTC) is not in the future. Otherwise it stays in the list as a title with `"quiet": true`: it refreshes display titles but never wins a chapter comparison and is never reported as an untracked link. An entry whose flag is not a boolean or whose time cannot be read is unusable (and counts toward the "more than half unusable" failure), so a changed format fails loudly instead of silently never alerting. A page where nothing is released is healthy, not failed.
- **Window** (`age_text_field`, comix): the oldest age among the listed items ("6h ago", `_age_minutes`) is reported as `diagnostics.window_minutes` and printed in the run log (`this listing reaches back about 6h 00m`). It is only recorded: it tells you how long an outage the first page can bridge.

## Link tiers
A notification carries one link, chosen per item. Tier 1 is a direct link to the chapter, tier 2 the title's own page (the chapter number is still known), tier 3 the site's home URL. Link tiers exist for `html_li_block` and `json_in_html` sites only (`validate_rules` refuses `link_tier` on any other mode). A site that has `link_tier` in its rules names its **starting tier**; if that tier's URL cannot be formed for an item (missing, off-site, odd characters, over 1000 characters: `resolve_link`) the next tier down is used, so the number is never lost. A site without `link_tier` does not use any of this and behaves exactly as before.
- Rule keys: `link_tier` (1 to 3), `chapter_url_from: "chapter_anchor"` (html_li_block: the chapter anchor's `href` is tier 1), `title_url_template` (`/manga/{slug}`: tier 2) or `json_source.title_url_field` (the item's own title link), and for JSON sites `json_source.chapter_url_template` with `{slug}` and `{token}` (tier 1).
- Every queue row carries `link_tier` (1 for sites without tiers), stored in `pending_notifications.link_tier`.
- `fallback_run(diagnostics)` says whether **this run's whole listing** fell below the starting tier: `True` when every scored item did, `False` when at least one kept it, `None` when nothing could be scored (a failed page is no evidence) or the site has no tiers. The count of such runs in a row lives in the database ([[schema]], `site_health.fallback_runs`): at 3 the site shows as `degraded` with `link fallback sustained`. One odd item is normal; a whole listing without direct links means the markup changed.

## The chapter-jump guard
Rule `max_chapter_jump` (a whole number, comix: 100). When a scraped number is more than that above the stored `latest_chap` (stored 0 or more; a stored `-1` is exempt) the row is **held**: nothing is queued or stored, so one mistyped number on a site cannot poison `latest_chap`. Exactly the limit passes. The site shows as `degraded` (`N chapter jump(s) held back`, counts only; a few examples go to the Actions log). The guard keeps no state: when the site corrects the number the next run alerts normally.

## Several pages per run (`fetch_pages`)
A site that needs more than one page names them in `fetch_pages`: `by_weekday` (all seven of `mon` to `sun`, each a plain URL on the site) and `days_back` (0 to 6). `pages_to_fetch(rules, now)` returns the page of today's weekday **in UTC** and of each of the `days_back` days before it (tappytoon: today and the two days before), without repeats. `merge_pages` turns the parsed pages into one result: one item per comic (a release signal beats none, then the higher chapter, then the first seen), titles joined, counts added. The fetching and the degraded/failed rules for missing pages are in [[main]].

## Chapter number validation (`valid_chapter`, `MAX_CHAPTER = 99999`)
The chapter columns are `numeric(7,2)`, so the database cannot hold a number above 99,999.99. Every parser (link sites, list blocks, the asura island, JSON lists) passes the chapter through `valid_chapter`: it must be a real, finite number from 0 to 99,999 (booleans, NaN, infinity, `1e999`, negatives and anything bigger are rejected). An item that fails is **dropped and counted**, never stored or queued, and `diagnostics.invalid_chapters` holds the count (the key only appears when it is above zero). The site then shows as `degraded` (`N chapter number(s) out of range`), unless nothing else was found, in which case it is `failed`. For the asura island these entries are counted apart from "unusable" entries, so a few hostile values cannot make a healthy island look malformed. Text with no number at all (mgeko `Prologue`) is unchanged: a `None` chapter the compile step skips.

## Slugs and links are checked, not trusted
- **Slug characters.** After percent-decoding, a slug with any whitespace or control character inside is refused (`novel_links.has_unsafe_chars`: newline, tab, NUL, NBSP, U+2028...). The slug regexes end in `\Z`, not `$`, because `$` also matches before a final newline. The page side trims whitespace at the edges as before but refuses a slug with one inside.
- **Same-site chapter links.** An asura chapter URL built from page data must pass `parsing.same_site_url`: plain http(s), the site's own host (`www.` ignored), no user info (`user@host`), no backslashes, no whitespace or control characters, no port except 80, 443 or the site's own. Otherwise the entry is dropped and counted in `diagnostics.offsite_urls` (only present when above zero), the site shows `degraded` (`N chapter link(s) pointing off-site`), or `failed` if nothing else was found. Such entries are counted apart from unusable ones, so a few of them cannot make a healthy island look malformed. `fetching` uses the same check for redirects.

## `classify_site(diagnostics, fetched_ok, exception)` → `"ok" | "degraded" | "failed"`
`failed`: an exception, a failed fetch, no diagnostics, or zero items. `degraded`: items found but zero titles, or `lock == "missing"`, or `invalid_chapters > 0`, or `offsite_urls > 0`. Otherwise `ok`. (`skipped` is decided by the caller before any fetch and never recorded in site health.)

## `validate_rules(rules)` → list of problem strings (empty = fine)
Checked at the start of every run (problems are printed, not fatal) and by a test against the real file: mode known; `display_name`; `base_url` an http(s) URL; every regex compiles and `chapter_regex` has a capture group; `novel_link_patterns` have a named group `slug`; every CSS selector compiles (with `soupsieve`); a title source exists (`title_selector`, `title_field` or `lock_detection.fields.title`); `lock_detection` and `lock_badge` are not both set; `lock_detection` needs `type`, `list_key`, the `chapter` and `is_locked` fields, a public URL or slug field, and `tier_labels` for `standard` and `member`; `lock_badge` needs `locked_class` and `marker_selector`; li-block sites need their selectors and either a template with `{slug}` and `{chapter}` or `chapter_url_from`; `json_in_html` sites need a complete `json_source` (selector that compiles, 1 to 12 valid `list_path` steps, the field names, a token template with only `{slug}` and `{token}`) and `link_tier`, and may not use `lock_detection` or `lock_badge`; `link_tier` must be 1, 2 or 3 and needs the matching source for tiers 1 and 2; `title_url_template` holds `{slug}` and no other field; `max_chapter_jump` a whole number of at least 1; `fetch_pages` a complete weekday map on the site's own host and a `days_back` from 0 to 6; `show_chapter_number` a boolean; `message_profile` one of `recent_list`, `release_only`. MangaDex (`json`) is accepted as a placeholder.

## Site rules (`sites/<name>.json`) — field reference
One file per site; its `url` is the **exact** `websites.web_domain_name` string (copy-pasted from the browser, never hand-typed) and the key everything else uses. `sites/_order.json` lists the files in the order sites are shown to users. `parser` (optional) names the file in `src/parsers/` that reads the page.

| Field | Used by | Meaning |
|---|---|---|
| `mode` | `process_website` | `html`, `html_li_block` and `json_in_html` today; `json` planned |
| `display_name` | messenger, bot, digest | the site's name shown to people |
| `segment_count` | `parse_page` | number of path segments in a real chapter link (4 for asura, 3 for the others) |
| `chapter_regex` | `parse_page`, compile | applied to the last two segments (or the li-block chapter text); group 1 is the chapter number |
| `slug_hash_strip_regex` | `parse_page`, [[novel_links]] | asurascans only: removes the `-ab39de10` suffix from slugs |
| `base_url` | compile, [[novel_links]] | scheme + host only; joined with a link to build the absolute `chapter_url` |
| `title_selector`, `title_attr` | `parse_page` | where the title is; `title_attr` reads an attribute instead of the text |
| `title_field`, `lock_detection` | `parse_astro_island` | asura: the island's component, list key and field names (`public_url`, `slug`, `chapter`, `title`, `is_locked`, `published_at`, `unlock_at`), `fallback_window_hours` |
| `lock_badge` | `parse_page` | hive and vortex: `locked_class` and `marker_selector` |
| `tier_labels` | bot | the words for the two account types, e.g. `Free reader` / `Asura+ member` (only on sites with `lock_detection`) |
| `item_selector`, `identity_selector`, `identity_attr`, `chapter_text_selector` | li-block parsing | mgeko: which blocks to read, where the novel link is, where the chapter text is |
| `chapter_url_template` | `compilation_fnct_li_block` | mgeko: path template for the reader URL; placeholders `{slug}` and `{chapter}` |
| `chapter_url_from` | `parse_page` | manhuaplus.top: `"chapter_anchor"` = the chapter anchor's own `href` is the tier 1 link |
| `link_tier`, `title_url_template` | `parse_page` | starting link tier (1 to 3) and the path template of the title page (`{slug}`); see Link tiers |
| `max_chapter_jump` | compile | holds back a number this far above the stored one (comix: 100) |
| `json_source` | `parse_page` | `json_in_html` sites: script, list path and field names (above) |
| `fetch_pages` | `process_website` | tappytoon: pages by weekday and `days_back` |
| `show_chapter_number` | messenger, bot | `false` when the site's number is a count the user should not be shown (tappytoon): alerts say `new chapter`, `/list` says `tracking` |
| `message_profile` | bot | `recent_list` (comix: the site lists only its newest updates) or `release_only` (tappytoon: a comic waits for a release); picks the site's own wording, see [[bot]] |
| `novel_link_patterns` | [[novel_links]], `parse_page` | regexes with a named group `slug`, matched against the path of a link (a pasted one, or a series card's own link) |
| `language_filter` | planned `json` | MangaDex: English only for now |

## The old functions (still present)
They live in the engines (`engines/html_links.py`, `engines/li_block.py`) and are re-exported by `src.parsers`.
- **`parse_html(file)`** returns the hrefs matching a loose keyword-plus-number regex. Known quirk: on asurascans it also matches promo links like `/comics/30-years-since-the-prologue-05c7df14`; those never become items because their segment count is wrong.
- **`parse_html_li_block(file, rules)`** returns `{"identity", "chapter_text"}` pairs for mgeko blocks.

## MangaDex (`json`): notes for later
- Not HTML at all: chapter number is `data[i].attributes.chapter`; manga name from the `relationships` entry of type `manga`, `attributes.title["ja-ro"]` (most lack `en`).
- The reader URL is built from the chapter **id**, `https://mangadex.org/chapter/<id>`; `base_url` will be `https://mangadex.org`.
- The same manga can appear under several `translatedLanguage` values; English only for now. Bracket parameters must be URL-encoded via a dict, and the User-Agent must be descriptive.

## Fixtures
`tests/fixtures/*_latest.html` are trimmed copies (3 to 12 KB each) of captures taken on a GitHub Actions runner, so the real markup, including the traps above (comment links, `newly-free-chapter-row`, the `%3A` slug on vortex, the three kunmanga layouts), is what the tests run against. `real_links.json` keeps the older captured hrefs.

## Future work
- Per-site class-based selectors for sites that do not put "chapter" in their URLs at all.
- Unlock times for hive and vortex, if those sites ever expose them.
- The hash-suffix workaround assumes sites keep accepting hashless URLs; if asurascans stops, `slug_hash_strip_regex` should only be used for matching (the compile step already uses the page's own link, hash included).

## Related notes
[[main]] · [[novel_links]] · [[fetching]] · [[scheduling]] · [[pytest]]
