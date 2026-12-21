import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import archive, links  # noqa: E402


FILES = [
    {"name": "film.mp4", "format": "h.264", "size": "50000000", "length": "5400.5"},
    {"name": "film_512kb.mp4", "format": "512Kb MPEG4", "size": "1000"},
    {"name": "film.ogv", "format": "Ogg Video", "size": "40000000"},
    {"name": "film_thumb.jpg", "format": "Thumbnail"},
    {"name": "dir/evil.mp4", "format": "h.264"},
]
META = {"metadata": {"title": "A Film", "creator": ["Someone"], "mediatype": "movies"}, "files": FILES}


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        archive._cache.clear()

    def test_parse_url(self):
        self.assertEqual(archive.parse_url("https://archive.org/details/night_of_the_living_dead"), "night_of_the_living_dead")
        self.assertEqual(archive.parse_url("https://www.archive.org/embed/abc-1"), "abc-1")
        self.assertIsNone(archive.parse_url("https://evil.example/details/abc"))
        self.assertIsNone(archive.parse_url("https://archive.org.evil.example/details/abc"))
        self.assertIsNone(archive.parse_url("https://archive.org/details/../../x"))
        self.assertIsNone(archive.parse_url("javascript:alert(1)"))

    def test_movie_picks_one_h264_file(self):
        got = archive.resolve("film", getter=lambda u: META)
        self.assertEqual([m["name"] for m in got["media"]], ["film.mp4"])
        self.assertEqual(got["media"][0]["url"], "https://archive.org/download/film/film.mp4")
        self.assertEqual(got["media"][0]["length"], 5400)
        self.assertEqual(got["creator"], "Someone")

    def test_audio_keeps_track_order_one_format(self):
        files = [{"name": "b.mp3", "format": "VBR MP3", "track": "2"}, {"name": "a.mp3", "format": "VBR MP3", "track": "1"},
                 {"name": "a.ogg", "format": "Ogg Vorbis", "track": "1"}]
        got = archive.resolve("album", getter=lambda u: {"metadata": {"title": "Album", "mediatype": "audio"}, "files": files})
        self.assertEqual([m["name"] for m in got["media"]], ["a.mp3", "b.mp3"])

    def test_restricted_and_missing(self):
        with self.assertRaises(archive.ArchiveError) as c:
            archive.resolve("x", getter=lambda u: {"metadata": {"access-restricted-item": "true", "mediatype": "movies"}, "files": []})
        self.assertEqual(c.exception.code, "restricted")
        with self.assertRaises(archive.ArchiveError) as c:
            archive.resolve("y", getter=lambda u: {})
        self.assertEqual(c.exception.status, 404)
        with self.assertRaises(archive.ArchiveError):
            archive.resolve("../etc/passwd")

    def test_unreachable_is_a_clean_error(self):
        def boom(_u): raise OSError("down")
        with self.assertRaises(archive.ArchiveError) as c:
            archive.resolve("film", getter=boom)
        self.assertEqual(c.exception.status, 502)

    def test_search_builds_safe_query(self):
        seen = {}
        def getter(url):
            seen["url"] = url
            return {"response": {"docs": [{"identifier": "ok-1", "title": "T", "creator": ["C"], "year": 1950}, {"identifier": "../bad"}]}}
        out = archive.search("dracula'; DROP) OR (", "movies", getter=getter)
        self.assertEqual([i["id"] for i in out["items"]], ["ok-1"])
        self.assertNotIn("DROP%29", seen["url"])
        self.assertIn("mediatype%3Amovies", seen["url"])
        with self.assertRaises(archive.ArchiveError):
            archive.search("x", "pirate")

    def test_links_resolve_turns_a_details_page_into_a_playable_file(self):
        orig = archive._get_json
        archive._get_json = lambda url, **k: META
        try:
            links._cache.clear()
            r = links.resolve("https://archive.org/details/film")
        finally:
            archive._get_json = orig
        self.assertEqual(r["provider"], "media")
        self.assertTrue(r["url"].endswith("/film/film.mp4"))
        self.assertEqual(r["title"], "A Film")
        self.assertTrue(links.safe_thumb(r["thumbnail"]))
        item = links.sanitize_link_item({"link": {"url": r["url"]}, "title": r["title"], "thumbnail": r["thumbnail"]})
        self.assertEqual(item["link"]["provider"], "media")


if __name__ == "__main__":
    unittest.main()
