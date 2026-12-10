"""feedback.py - the logic behind /feedback and its own, separate database (docs/feedback.md).

The feedback tables live in a second Supabase project, so this module has its own client and never touches
database.py. Every call here either returns a plain value or raises FeedbackError; the bot decides what to tell the
person. Nothing in this module sends a Telegram message, and none of the helpers needs a database.

Environment variables (the same names are set on Render for the bot):
    FEEDBACK_SUPABASE_URL          the feedback project's URL
    FEEDBACK_SUPABASE_SECRET_KEY   its secret (service) key: server-side only
    FEEDBACK_HASH_SALT             a long random secret (16+ characters); the bot needs it, the scraper does not
Any of them missing switches /feedback off (ready() is False) and nothing else: the bot still starts.

Privacy: the real Telegram id is sent to the feedback database only for the daily cap and is removed from the row
again at 00:00 UTC. The website-request guard stores keyed_hash(id), never the id itself, and the salt never leaves
this process.

The scraper also imports this module, for the daily digest: it needs FEEDBACK_SUPABASE_URL and FEEDBACK_SUPABASE_SECRET_KEY
only (fetch_digest), never the salt.

Failure reasons from process_submit:
    empty, too_long, no_link, bad_link, already_supported, limit_reached, save_failed, unavailable, saved
"""

import hashlib
import hmac
import ipaddress
import os
import re
import time
from typing import NamedTuple, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv
from supabase import Client, create_client

from src.safelog import safe_error

load_dotenv()

URL_ENV = "FEEDBACK_SUPABASE_URL"
KEY_ENV = "FEEDBACK_SUPABASE_SECRET_KEY"
SALT_ENV = "FEEDBACK_HASH_SALT"

MIN_SALT_LEN = 16
MAX_FEEDBACK_LEN = 1000        # the database enforces the same number (feedback_message_length); change both together
DAILY_CAP = 3                  # feedbacks per person per UTC day, all categories together
WAIT_SECONDS = 600             # how long the bot waits for the text after a category is picked

# button code -> stored category. The order here is the order of the buttons (callback data is "fb:<code>").
CATEGORY_CODES = {"b": "bug", "i": "idea", "w": "request_website", "o": "other"}
CATEGORIES = tuple(CATEGORY_CODES.values())

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_HOST_RE = re.compile(r"^[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+$")
_TLD_RE = re.compile(r"^(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$")
_TRAILING_PUNCTUATION = ".,;:!?)]}>"


class FeedbackError(Exception):
    """The feedback database could not be reached or answered something unexpected."""


class Outcome(NamedTuple):
    done: bool          # True: the waiting state ends. False: keep waiting, the person can send the text again
    reason: str         # one of the failure reasons in the module docstring
    values: dict        # extra numbers or words for the message (length, limit, domain, ...)


# ---------------------------------------------------------------- configuration and the client

def database_configured():
    """True when the feedback project's URL and key are set (all the scraper needs, to read the digest)."""
    return bool(os.getenv(URL_ENV, "").strip() and os.getenv(KEY_ENV, "").strip())


def salt():
    """The hashing salt, or None when it is missing or too short to be worth anything."""
    value = os.getenv(SALT_ENV, "").strip()
    return value if len(value) >= MIN_SALT_LEN else None


def ready():
    """True when /feedback can work: the database is configured and the salt is usable."""
    return database_configured() and salt() is not None


_client: Optional[Client] = None


def get_client():
    """The feedback project's client, created on first use. Raises FeedbackError when it is not configured."""
    global _client
    if _client is None:
        if not database_configured():
            raise FeedbackError("the feedback database is not configured")
        try:
            _client = create_client(os.environ[URL_ENV].strip(), os.environ[KEY_ENV].strip())
        except Exception as error:
            raise FeedbackError(f"could not create the feedback client: {safe_error(error)}") from None
    return _client


def clock():
    """Monotonic seconds. A function of its own so tests can move time."""
    return time.monotonic()


# ---------------------------------------------------------------- the waiting state (lives in the person's user_data)

def start_wait(category, now=None):
    """The waiting state for one person: which category they picked and when the bot stops waiting."""
    now = clock() if now is None else now
    return {"category": category, "expires": now + WAIT_SECONDS}


def wait_expired(state, now=None):
    now = clock() if now is None else now
    return now >= state["expires"]


# ---------------------------------------------------------------- pure helpers

def keyed_hash(telegram_id, secret=None):
    """HMAC-SHA256 of the Telegram id under the salt, as hex. The same id always gives the same value; without the
    salt the value cannot be turned back into an id. Raises FeedbackError when there is no usable salt: never hash
    with an empty one."""
    secret = secret if secret is not None else salt()
    if not secret:
        raise FeedbackError("the hashing salt is missing or too short")
    return hmac.new(secret.encode("utf-8"), str(int(telegram_id)).encode("utf-8"), hashlib.sha256).hexdigest()


def clean_text(text):
    """The message as it will be stored: surrounding whitespace removed. None becomes an empty string."""
    return (text or "").strip()


def check_text(text):
    """None when the text can be stored, else \"empty\" or \"too_long\". Runs before anything touches the database."""
    cleaned = clean_text(text)
    if not cleaned:
        return "empty"
    if len(cleaned) > MAX_FEEDBACK_LEN:
        return "too_long"
    return None


def extract_first_url(text):
    """The first http(s) link in the text, without the punctuation that usually trails a link in a sentence, or None."""
    match = _URL_RE.search(text or "")
    if match is None:
        return None
    url = match.group(0).rstrip(_TRAILING_PUNCTUATION)
    return url or None


def normalize_domain(url):
    """The lower-case domain of a link without \"www.\", a port or a trailing dot, or None when it is not a real
    website address (no host, no dot, an IP address, localhost, characters a domain cannot hold)."""
    try:
        host = urlparse(url).hostname
    except ValueError:
        return None
    if not host:
        return None
    host = host.lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if host == "localhost" or len(host) > 253:
        return None
    try:
        ipaddress.ip_address(host)
        return None                                  # a bare IP address is not a website to request
    except ValueError:
        pass
    if not _HOST_RE.match(host):
        return None
    if not _TLD_RE.match(host.rsplit(".", 1)[1]):
        return None
    return host


def supported_domains(rules):
    """Every website the bot already follows, as normalized domains, read from the parse rules (a site counts when it
    has a base_url and novel link patterns; the MangaDex API entry has neither)."""
    domains = set()
    for rule in (rules or {}).values():
        if isinstance(rule, dict) and rule.get("base_url") and rule.get("novel_link_patterns"):
            domain = normalize_domain(rule["base_url"])
            if domain:
                domains.add(domain)
    return domains


def check_website_request(text, rules):
    """(reason, values) for a website request: (\"ok\", {\"domain\", \"url\"}) or (\"no_link\" | \"bad_link\" |
    \"already_supported\", {...}). Nothing is fetched: a link is only read, never opened."""
    url = extract_first_url(text)
    if url is None:
        return "no_link", {}
    domain = normalize_domain(url)
    if domain is None:
        return "bad_link", {}
    if domain in supported_domains(rules):
        return "already_supported", {"domain": domain}
    return "ok", {"domain": domain, "url": url}


# ---------------------------------------------------------------- database calls (all of them can raise FeedbackError)

def _rpc(name, params, attempts=1):
    """One database function call. Reads may try twice; a write is never repeated, because a repeat after a timeout
    could store the same message twice."""
    last = None
    for attempt in range(1, attempts + 1):
        try:
            return get_client().rpc(name, params).execute().data
        except FeedbackError:
            raise
        except Exception as error:
            last = error
            if attempt < attempts:
                time.sleep(1)
    raise FeedbackError(f"{name} failed: {safe_error(last)}") from None


def used_today(telegram_id):
    """How many feedbacks this person has sent since 00:00 UTC today."""
    data = _rpc("feedback_used_today", {"p_telegram_id": int(telegram_id)}, attempts=2)
    try:
        return int(data)
    except (TypeError, ValueError):
        raise FeedbackError("feedback_used_today returned something unexpected") from None


def submit(telegram_id, category, message, domain=None, url=None):
    """Store one feedback in a single database transaction. Returns \"saved\" or \"limit_reached\"."""
    data = _rpc("submit_feedback", {
        "p_telegram_id": int(telegram_id),
        "p_user_hash": keyed_hash(telegram_id),
        "p_category": category,
        "p_message": message,
        "p_website_domain": domain,
        "p_website_url": url,
        "p_daily_cap": DAILY_CAP,
    })
    if data not in ("saved", "limit_reached"):
        raise FeedbackError("submit_feedback returned something unexpected")
    return data


def anonymize(telegram_id):
    """Remove this person's Telegram id from their feedback rows (called when they delete their account)."""
    data = _rpc("anonymize_user_feedback", {"p_telegram_id": int(telegram_id)}, attempts=2)
    try:
        return int(data)
    except (TypeError, ValueError):
        raise FeedbackError("anonymize_user_feedback returned something unexpected") from None


def fetch_digest(since=None):
    """The feedback numbers for the daily admin digest (called from the scraper, which needs the URL and the key but not
    the salt). Returns None when the feedback database is not configured (the digest then has no feedback section),
    {"unreachable": True} when it is configured but cannot answer, else the database function's dict. Never raises: a
    problem here must not stop the digest. The read also counts as activity for a free Supabase project, which pauses
    after a week without any.
    since: the time of the last digest (a datetime) or None, meaning the last 24 hours."""
    if not database_configured():
        return None
    params = {"p_since": since.isoformat()} if since is not None else {}
    try:
        data = _rpc("feedback_digest", params, attempts=2)
    except FeedbackError as error:
        print(f"feedback: the digest numbers are unavailable: {safe_error(error)}")
        return {"unreachable": True}
    if not isinstance(data, dict) or not isinstance(data.get("categories"), dict):
        print("feedback: feedback_digest returned something unexpected")
        return {"unreachable": True}
    return data


# ---------------------------------------------------------------- the whole submission

def process_submit(telegram_id, category, text, rules):
    """Everything between \"the text arrived\" and \"it is stored\", in this order, cheapest first:
        1 empty / too long          (no database)
        2 website request: a usable link, not an already supported site   (no database)
        3 the database call: the daily cap is checked again inside it, with the insert, in one transaction
    Returns an Outcome; the bot turns its reason into a message. Blocking (runs in a thread, like process_add)."""
    problem = check_text(text)
    if problem == "too_long":
        return Outcome(False, "too_long", {"length": len(clean_text(text)), "limit": MAX_FEEDBACK_LEN})
    if problem:
        return Outcome(False, problem, {})

    message = clean_text(text)
    domain = url = None
    if category == "request_website":
        reason, values = check_website_request(message, rules)
        if reason != "ok":
            return Outcome(False, reason, values)
        domain, url = values["domain"], values["url"]

    if not ready():
        return Outcome(True, "unavailable", {})
    try:
        result = submit(telegram_id, category, message, domain, url)
    except FeedbackError as error:
        print(f"feedback: could not save a submission: {safe_error(error)}")
        return Outcome(False, "save_failed", {})
    if result == "limit_reached":
        return Outcome(True, "limit_reached", {"cap": DAILY_CAP})
    return Outcome(True, "saved", {})
