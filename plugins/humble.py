"""Humble Bundle plugin.

Fetches a Humble Bundle books page and extracts the list of books it
advertises. Humble renders bundles with Next.js: the full product data
lives in the React Server Components "flight" payload embedded in the
page as `self.__next_f.push([1, "..."])` string chunks. Each bundle item
record carries the book title, the authors ("developers"), and — for
many O'Reilly titles — a `developers[].url` pointing straight at the
learning.oreilly.com library view, which contains the numeric book id.

Books are then matched against the O'Reilly search index (the hint id
when present, otherwise a title/author similarity search).

Note: Humble pages are fetched with a fresh connection on purpose — the
shared HttpClient replays the user's O'Reilly/Akamai cookies on every
request and those must never leak to humblebundle.com.
"""

import difflib
import html as html_lib
import json
import re
import urllib.parse

from curl_cffi import requests as curl_requests

from .base import Plugin
import config

# ---------------------------------------------------------------------------
# Parsing (pure functions — unit-testable without network)
# ---------------------------------------------------------------------------

_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,\s*(".*?")\]\)', re.S)
# Bundle item records in the flight stream: a UUID id immediately followed
# (within the leading scalar fields) by a product "key". Requiring the key
# distinguishes bundle items from unrelated UUID objects (jsonml doc nodes).
# Whitespace-tolerant: real payloads are compact JSON, but be forgiving.
_RECORD_RE = re.compile(
    r'\{\s*"id"\s*:\s*"[0-9a-f]{8}-[0-9a-f-]{27,}"\s*,[^{}]{0,600}?"key"\s*:'
)
_TITLE_RE = re.compile(r'"title"\s*:\s*"((?:[^"\\]|\\.)*)"')
_DEVELOPERS_RE = re.compile(r'"developers"\s*:\s*\[(.*?)\]')
_NAME_RE = re.compile(r'"name"\s*:\s*"((?:[^"\\]|\\.)*)"')
# e.g. https://learning.oreilly.com/library/view/-/9781098140243/
_OREILLY_ID_RE = re.compile(r'oreilly\.com/(?:[A-Za-z0-9._~-]+/)*?([0-9]{9,13})/')
_OG_TITLE_RE = re.compile(r'property="og:title" content="([^"]*)"')

# Edition noise stripped from titles before comparison ("2nd Edition",
# "Early Release", "Cover images for Kindle"...).
_EDITION_NOISE_RE = re.compile(
    r"\b(?:\d{1,2}(?:st|nd|rd|th)\s+edition|early release|second edition|"
    r"third edition|fourth edition|fifth edition|cover images for kindle)\b",
    re.IGNORECASE,
)


def _decode_json_string(raw: str) -> str:
    """Decode a JSON string body (without surrounding quotes)."""
    try:
        return json.loads(f'"{raw}"')
    except (json.JSONDecodeError, ValueError):
        return raw


def _flight_stream(page_html: str) -> str:
    """Concatenate the decoded React-Server-Components flight payloads."""
    chunks = []
    for literal in _PUSH_RE.findall(page_html):
        try:
            chunks.append(json.loads(literal))
        except (json.JSONDecodeError, ValueError):
            continue
    return "".join(chunks)


def normalize_title(title: str) -> str:
    """Lower-case, de-punctuate, and strip edition noise for comparison."""
    t = (title or "").lower().replace("&", " and ")
    t = _EDITION_NOISE_RE.sub(" ", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _authors_of(record: str) -> list[str]:
    """Author names from a record's "developers" array.

    Humble stores all authors as one comma-joined "name" string per
    developer entry, so split on commas to recover individual authors.
    """
    authors: list[str] = []
    dev_match = _DEVELOPERS_RE.search(record)
    if not dev_match:
        return authors
    for name_raw in _NAME_RE.findall(dev_match.group(1)):
        name = _decode_json_string(name_raw).strip()
        authors.extend(part.strip() for part in name.split(",") if part.strip())
    return authors


def _oreilly_hint_id(record: str) -> str | None:
    """Numeric O'Reilly book id embedded in a developers[].url, if any."""
    match = _OREILLY_ID_RE.search(record)
    return match.group(1) if match else None


def parse_bundle(page_html: str) -> dict:
    """Extract {bundle_title, items:[{title, authors, oreilly_id}]} from HTML."""
    og = _OG_TITLE_RE.search(page_html)
    bundle_title = html_lib.unescape(og.group(1)) if og else ""
    bundle_title = re.sub(r"\s*\|\s*Humble Bundle\s*$", "", bundle_title).strip()

    stream = _flight_stream(page_html)
    starts = [m.start() for m in _RECORD_RE.finditer(stream)]

    items: list[dict] = []
    seen: set[str] = set()
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else min(start + 8000, len(stream))
        record = stream[start:end]
        # Book bundles tag items with bundleType "books"; keep records that
        # either match or carry no tag at all (older page formats).
        if re.search(r'"bundleType"\s*:', record) and \
           not re.search(r'"bundleType"\s*:\s*"books"', record):
            continue
        # Real bundle items always ship product fields; skip residual noise.
        if '"thumbnailImageUrl"' not in record and '"msrp"' not in record:
            continue
        title_match = _TITLE_RE.search(record)
        if not title_match:
            continue
        title = _decode_json_string(title_match.group(1)).strip()
        if not title:
            continue
        key = normalize_title(title)
        if not key or key in seen:
            continue
        seen.add(key)
        items.append(
            {
                "title": title,
                "authors": _authors_of(record),
                "oreilly_id": _oreilly_hint_id(record),
            }
        )
    return {"bundle_title": bundle_title or "Humble Bundle", "items": items}


def score_match(bundle_item: dict, oreilly_book: dict) -> float:
    """Similarity in [0, 1] between a bundle item and a search result."""
    a = normalize_title(bundle_item.get("title", ""))
    b = normalize_title(oreilly_book.get("title", ""))
    if not a or not b:
        return 0.0
    score = difflib.SequenceMatcher(None, a, b).ratio()
    # Containment boost: "Linux Pocket Guide" ⊂ "Linux Pocket Guide, 3rd Edition"
    if a in b or b in a:
        score = max(score, 0.9)
    # Author agreement as a tie-breaker.
    bundle_authors = {normalize_title(x) for x in bundle_item.get("authors", [])}
    result_authors = " ".join(oreilly_book.get("authors", []) or [])
    norm_result = normalize_title(result_authors)
    if bundle_authors and any(x in norm_result for x in bundle_authors if len(x) > 2):
        score += 0.1
    return min(score, 1.0)


class HumblePlugin(Plugin):
    # Minimum title/author similarity to call a bundle item "found" on O'Reilly.
    MATCH_THRESHOLD = 0.6

    _URL_RE = re.compile(r"humblebundle\.com/books/([A-Za-z0-9-]+)")
    _UA = (
        "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) "
        "Gecko/20100101 Firefox/130.0"
    )

    def fetch_page(self, url: str) -> str:
        """Fetch a humblebundle.com/books page (no O'Reilly cookies sent)."""
        if "humblebundle.com" not in url:
            raise ValueError("Not a Humble Bundle URL — expected humblebundle.com")
        response = curl_requests.get(
            url,
            headers={"User-Agent": self._UA},
            timeout=config.REQUEST_TIMEOUT,
            allow_redirects=True,
            impersonate="firefox",
        )
        response.raise_for_status()
        return response.text

    def fetch_items(self, url: str) -> dict:
        """Parse the bundle page into {bundle_title, items}."""
        parsed = parse_bundle(self.fetch_page(url))
        if not parsed["items"]:
            raise RuntimeError(
                "No books found on that Humble page — is it a /books/ bundle URL?"
            )
        return parsed

    def resolve(self, url: str) -> dict:
        """Parse the bundle and match each item against O'Reilly search.

        Returns {bundle_title, items:[...,{match}], search_error?} —
        `search_error` is set (instead of failing the request) when the
        O'Reilly search index is unavailable, e.g. expired session JWT;
        the items list is still returned so the user sees the bundle.
        """
        bundle = self.fetch_items(url)
        book_plugin = self.kernel["book"]

        jwt_status = self.http.get_jwt_status()
        if jwt_status is not None and not jwt_status["valid"]:
            bundle["search_error"] = (
                "O'Reilly session token expired — matching needs fresh cookies."
            )
            for item in bundle["items"]:
                item["match"] = None
            return bundle

        errors = 0
        for item in bundle["items"]:
            try:
                item["match"] = self._match(item, book_plugin)
            except Exception as e:
                errors += 1
                # A repeated auth-style failure means every later item would
                # fail the same way — stop probing and tell the user once.
                if errors >= 3:
                    bundle["search_error"] = f"O'Reilly search failing: {e}"
                    for rest in bundle["items"]:
                        rest.setdefault("match", None)
                    break
                item["match"] = None
        return bundle

    def _match(self, item: dict, book_plugin) -> dict | None:
        """Best O'Reilly result for one bundle item, or None."""
        hint = item.get("oreilly_id")
        if hint:
            results = book_plugin.search(hint, limit=5)
            for book in results:
                if str(book.get("id")) == str(hint):
                    return self._as_match(book, method="id", confidence=1.0)
            if results:
                # Index returned something for the id query — trust the top hit.
                return self._as_match(results[0], method="id", confidence=0.9)

        results = book_plugin.search(item["title"], limit=5)
        best, best_score = None, 0.0
        for book in results:
            score = score_match(item, book)
            if score > best_score:
                best, best_score = book, score
        if best is not None and best_score >= self.MATCH_THRESHOLD:
            return self._as_match(best, method="title", confidence=round(best_score, 2))
        return None

    @staticmethod
    def _as_match(book: dict, method: str, confidence: float) -> dict:
        return {
            "id": book.get("id"),
            "title": book.get("title"),
            "authors": book.get("authors", []),
            "cover_url": book.get("cover_url", ""),
            "language": book.get("language", "en"),
            "publishers": book.get("publishers", []),
            "match_method": method,
            "confidence": confidence,
        }
