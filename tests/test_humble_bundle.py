"""Tests for the Humble Bundle plugin (offline — no network required)."""

import json
import unittest

from plugins.humble import (
    HumblePlugin,
    normalize_title,
    parse_bundle,
    score_match,
)


def _flight_record(title, authors=None, oreilly_url=None, bundle_type="books"):
    """One bundle-item record as it appears in the decoded flight stream."""
    item = {
        "id": "0dd9ba60-8464-4065-82b3-1fc4ca7da1bb",
        "key": f"{title}_key",
        "title": title,
        "thumbnailImageUrl": "https://hb-prd.imgix.net/product-media/x.png",
    }
    devs = []
    if authors:
        dev = {"name": ", ".join(authors)}
        if oreilly_url:
            dev["url"] = oreilly_url
        devs.append(dev)
    item["developers"] = devs
    item["publishers"] = [{"name": "O'Reilly"}]
    item["bundleType"] = bundle_type
    return json.dumps(item, ensure_ascii=False, separators=(",", ":"))


def _page(records, bundle_title="Humble Tech Book Bundle: Test by O'Reilly", extra_raw=""):
    """Wrap flight records in a minimal Next.js page shell."""
    items = ",".join(([extra_raw] if extra_raw else []) + records)
    stream = f'x:[{{"tiers":[{{"bundleItems":[{items}]}}]}}]'
    literal = json.dumps(stream)  # JS string literal for __next_f.push
    return (
        '<html><head>'
        f'<meta property="og:title" content="{bundle_title} | Humble Bundle">'
        '</head><body>'
        f'<script>self.__next_f.push([1,{literal}])</script>'
        '</body></html>'
    )


class ParseBundleTests(unittest.TestCase):
    def test_extracts_titles_authors_and_hint_ids(self):
        page = _page([
            _flight_record(
                "Causal Inference in Python",
                ["Matheus Facure"],
                "https://learning.oreilly.com/library/view/-/9781098140243/",
            ),
            _flight_record("Fluent Python"),
        ])
        bundle = parse_bundle(page)
        self.assertEqual(
            bundle["bundle_title"],
            "Humble Tech Book Bundle: Test by O'Reilly",
        )
        self.assertEqual(len(bundle["items"]), 2)

        first = bundle["items"][0]
        self.assertEqual(first["title"], "Causal Inference in Python")
        self.assertEqual(first["authors"], ["Matheus Facure"])
        self.assertEqual(first["oreilly_id"], "9781098140243")

        second = bundle["items"][1]
        self.assertEqual(second["title"], "Fluent Python")
        self.assertEqual(second["authors"], [])
        self.assertIsNone(second["oreilly_id"])

    def test_multi_authors_split(self):
        page = _page([_flight_record("Some Book", ["Alex Martelli, Anna Ravenscroft"])])
        item = parse_bundle(page)["items"][0]
        self.assertEqual(item["authors"], ["Alex Martelli", "Anna Ravenscroft"])

    def test_dedupes_repeated_titles(self):
        page = _page([_flight_record("Same Book"), _flight_record("Same Book")])
        self.assertEqual(len(parse_bundle(page)["items"]), 1)

    def test_skips_non_book_bundle_items(self):
        page = _page([
            _flight_record("A Real Book"),
            _flight_record("Game Stuff", bundle_type="games"),
        ])
        titles = [i["title"] for i in parse_bundle(page)["items"]]
        self.assertEqual(titles, ["A Real Book"])

    def test_skips_unrelated_uuid_objects(self):
        # jsonml-style doc nodes carry a UUID id but no product key/fields.
        noise = json.dumps({
            "id": "4ea8c14c-c06b-4c54-a000-495c1e2778a5",
            "header": {"root": {"type": "root"}},
            "title": "Bundles",
        }, separators=(",", ":"))
        page = _page([_flight_record("A Real Book")], extra_raw=noise)
        titles = [i["title"] for i in parse_bundle(page)["items"]]
        self.assertEqual(titles, ["A Real Book"])

    def test_empty_page(self):
        bundle = parse_bundle("<html><body>nothing</body></html>")
        self.assertEqual(bundle["items"], [])


class NormalizeTitleTests(unittest.TestCase):
    def test_edition_noise_and_punctuation(self):
        a = normalize_title("Designing Distributed Systems, 2nd Edition")
        b = normalize_title("Designing distributed systems")
        self.assertEqual(a, b)

    def test_ampersand(self):
        self.assertEqual(normalize_title("C & C++"), "c and c")


class ScoreMatchTests(unittest.TestCase):
    def test_exact_title_high_score(self):
        item = {"title": "Fluent Python", "authors": ["Luciano Ramalho"]}
        book = {"title": "Fluent Python, 2nd Edition", "authors": ["Luciano Ramalho"]}
        self.assertGreaterEqual(score_match(item, book), 0.9)

    def test_unrelated_low_score(self):
        item = {"title": "Fluent Python", "authors": []}
        book = {"title": "Digital Signal Processing", "authors": []}
        self.assertLess(score_match(item, book), 0.6)

    def test_author_bonus_breaks_tie(self):
        item = {"title": "Python Basics", "authors": ["Ada Lovelace"]}
        right = {"title": "Python Basics", "authors": ["Ada Lovelace"]}
        wrong = {"title": "Python Basic", "authors": ["Someone Else"]}
        self.assertGreater(score_match(item, right), score_match(item, wrong))


class _FakeBookPlugin:
    def __init__(self, results_by_query):
        self.results_by_query = results_by_query

    def search(self, query, limit=10, language=None):
        return self.results_by_query.get(query, [])


class _FakeKernel(dict):
    http = None


class ResolveMatchTests(unittest.TestCase):
    def _plugin(self, book_plugin):
        plugin = HumblePlugin()
        kernel = _FakeKernel(book=book_plugin)
        plugin.kernel = kernel
        return plugin

    def test_hint_id_takes_precedence(self):
        hits = [{
            "id": "9781098140243", "title": "Causal Inference in Python",
            "authors": ["Matheus Facure"], "cover_url": "", "language": "en",
            "publishers": [],
        }]
        book = _FakeBookPlugin({"9781098140243": hits})
        plugin = self._plugin(book)
        item = {"title": "Causal Inference in Python", "authors": ["Matheus Facure"],
                "oreilly_id": "9781098140243"}
        match = plugin._match(item, book)
        self.assertEqual(match["id"], "9781098140243")
        self.assertEqual(match["match_method"], "id")

    def test_title_fallback_and_threshold(self):
        book = _FakeBookPlugin({
            "Powerful Python": [
                {"id": "1", "title": "Unrelated Cookbook", "authors": []},
                {"id": "2", "title": "Powerful Python", "authors": ["Brian Okken"]},
            ],
            "Nonexistent Book": [],
        })
        plugin = self._plugin(book)
        match = plugin._match(
            {"title": "Powerful Python", "authors": [], "oreilly_id": None}, book)
        self.assertEqual(match["id"], "2")
        self.assertEqual(match["match_method"], "title")

        miss = plugin._match(
            {"title": "Nonexistent Book", "authors": [], "oreilly_id": None}, book)
        self.assertIsNone(miss)


if __name__ == "__main__":
    unittest.main()
