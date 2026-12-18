"""Lyrics matching and parsing, entirely offline (a fake LRCLIB / library replaces the network)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import lyrics as L  # noqa: E402

SYNCED = "[00:12.00]First line\n[00:17.50]Second line\n[00:22.00]Third line\n[00:30.00]Fourth line\n"


def cand(i, track, artist, dur, synced=SYNCED, plain="First line\nSecond line", instrumental=False):
    return {"id": i, "trackName": track, "artistName": artist, "duration": dur, "syncedLyrics": synced,
            "plainLyrics": plain, "instrumental": instrumental}


class FakeLrclib:
    def __init__(self, get=None, search=None, fail=False):
        self.get, self.search, self.fail, self.calls = get, search or [], fail, []

    def __call__(self, url):
        self.calls.append(url)
        if self.fail:
            raise OSError("network down")
        if "/api/get" in url:
            if self.get is None:
                raise OSError("404")
            return self.get
        return self.search


class Cleaning(unittest.TestCase):
    def test_title_decoration_removed(self):
        self.assertEqual(L.clean_title("Never Gonna Give You Up (Official Music Video) [4K Remaster]"), "Never Gonna Give You Up")
        self.assertEqual(L.clean_title("Shape of You (feat. Someone) | Divide"), "Shape of You")

    def test_artist_from_channel(self):
        self.assertEqual(L.clean_artist("The Weeknd - Topic"), "The Weeknd")
        self.assertEqual(L.clean_artist("RickAstleyVEVO"), "Rick Astley")

    def test_artist_dash_title_split(self):
        g = L.guesses("Rick Astley - Never Gonna Give You Up (Official Video)", "RickAstleyVEVO")
        self.assertEqual(g[0], ("Rick Astley", "Never Gonna Give You Up"))

    def test_unknown_channel_tries_both_orders(self):
        g = L.guesses("Kesariya - Brahmastra", "T-Series")
        self.assertIn(("Kesariya", "Brahmastra"), g)
        self.assertIn(("Brahmastra", "Kesariya"), g)


class Parsing(unittest.TestCase):
    def test_multiple_stamps_offset_and_word_times(self):
        lines = L.parse_lrc("[offset:500]\n[ar:x]\n[00:01.50]<00:01.50>Hello <00:02.00>world\n[00:05.00][00:10.5]Again")
        self.assertEqual([(x["t"], x["text"]) for x in lines], [(1.0, "Hello world"), (4.5, "Again"), (10.0, "Again")])

    def test_plain_lines_trimmed(self):
        self.assertEqual(L.plain_lines("\n\nA\n\nB\n\n"), ["A", "", "B"])

    def test_synced_detection(self):
        self.assertTrue(L.looks_synced(SYNCED))
        self.assertFalse(L.looks_synced("just words\nmore words"))


class Scoring(unittest.TestCase):
    def test_duration_scoring(self):
        self.assertEqual(L.duration_score(200, 201), 1.0)
        self.assertEqual(L.duration_score(200, 260), 0.0)
        self.assertIsNone(L.duration_score(None, 200))

    def test_right_song_beats_wrong_song_by_same_artist(self):
        g = L.guesses("Rick Astley - Never Gonna Give You Up", "RickAstleyVEVO")
        good = L.score_candidate(cand(1, "Never Gonna Give You Up", "Rick Astley", 213), "Never Gonna Give You Up", "Rick Astley", 213, g)
        bad = L.score_candidate(cand(2, "Together Forever", "Rick Astley", 205), "Never Gonna Give You Up", "Rick Astley", 213, g)
        self.assertGreater(good, 0.9)
        self.assertLess(bad, L.MIN_SCORE)


class Finder(unittest.TestCase):
    def make(self, **kw):
        return L.Lyrics(fetch=kw.pop("fetch"), library=kw.pop("library", lambda term: None), cache=L.TTLCache())

    def test_exact_lookup_wins(self):
        fake = FakeLrclib(get=cand(7, "Never Gonna Give You Up", "Rick Astley", 213))
        res = self.make(fetch=fake).find("Rick Astley - Never Gonna Give You Up (Official Video)", "RickAstleyVEVO", duration=212)
        self.assertTrue(res["found"] and res["synced"])
        self.assertEqual(res["source"], "lrclib")
        self.assertEqual(res["lines"][0], {"t": 12.0, "text": "First line"})
        self.assertIn("duration=212", fake.calls[0])

    def test_search_picks_best_duration(self):
        fake = FakeLrclib(search=[cand(1, "Blinding Lights", "The Weeknd", 321, synced=""), cand(2, "Blinding Lights", "The Weeknd", 200)])
        res = self.make(fetch=fake).find("Blinding Lights", "The Weeknd - Topic", duration=200)
        self.assertTrue(res["synced"])
        self.assertEqual(res["duration"], 200)

    def test_plain_only_result(self):
        fake = FakeLrclib(search=[cand(1, "Song", "Artist", 180, synced="", plain="Line A\nLine B")])
        res = self.make(fetch=fake).find("Song", "Artist", duration=180)
        self.assertTrue(res["found"])
        self.assertFalse(res["synced"])
        self.assertEqual(res["plain"], ["Line A", "Line B"])

    def test_wrong_songs_are_rejected_then_library_used(self):
        fake = FakeLrclib(search=[cand(1, "Completely Different", "Someone Else", 90)])
        res = self.make(fetch=fake, library=lambda term: SYNCED).find("Blinding Lights", "The Weeknd", duration=200)
        self.assertEqual(res["source"], "syncedlyrics")
        self.assertTrue(res["synced"])

    def test_nothing_found(self):
        res = self.make(fetch=FakeLrclib(fail=True)).find("Nope", "Nobody")
        self.assertFalse(res["found"])
        self.assertEqual(res["lines"], [])

    def test_library_failure_is_not_fatal(self):
        def boom(term):
            raise RuntimeError("blocked")
        res = self.make(fetch=FakeLrclib(), library=boom).find("Nope", "Nobody")
        self.assertFalse(res["found"])

    def test_instrumental_flag(self):
        fake = FakeLrclib(search=[cand(1, "Theme", "Composer", 120, synced="", plain="", instrumental=True)])
        res = self.make(fetch=fake).find("Theme", "Composer", duration=120)
        self.assertTrue(res["found"] and res["instrumental"])

    def test_results_are_cached(self):
        fake = FakeLrclib(get=cand(7, "Song", "Artist", 180))
        lyr = self.make(fetch=fake)
        lyr.find("Song", "Artist", duration=180)
        n = len(fake.calls)
        lyr.find("Song", "Artist", duration=181)
        self.assertEqual(len(fake.calls), n)

    def test_title_required(self):
        with self.assertRaises(L.LyricsError):
            self.make(fetch=FakeLrclib()).find("  ")


if __name__ == "__main__":
    unittest.main()
