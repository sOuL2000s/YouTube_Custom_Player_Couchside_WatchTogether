import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import recommend as rec  # noqa: E402

NOW = 1_800_000_000
DAY = 86400
CH_A, CH_B = "UC" + "a" * 22, "UC" + "b" * 22
vid = lambda n: ("v%010d" % n)


def cand(n, title, channel="Chan", cid=None, age_days=3, views=1000, dur=300, **kw):
    return {"kind": "video", "id": vid(n), "title": title, "channel": channel, "channel_id": cid, "timestamp": NOW - age_days * DAY,
            "view_count": views, "duration": dur, **kw}


class CleanTests(unittest.TestCase):
    def test_garbage_in_nothing_breaks(self):
        for raw in (None, 5, "x", [], {"channels": "x", "terms": [1, None], "seeds": [{"id": 5}], "seen": [1, "bad"], "plays": "NaN"}):
            p = rec.clean_profile(raw)
            self.assertEqual(p["channels"], [])
            self.assertEqual(p["seen"], [])
        self.assertTrue(rec.is_cold(rec.clean_profile(None)))

    def test_limits_and_ordering(self):
        raw = {"channels": [{"id": CH_A, "name": "A", "w": 2}, {"id": "bad", "name": "B", "w": 9}, {"name": "", "w": 5}, {"id": CH_B, "w": -1}],
               "terms": [{"t": "Rust", "w": 3}, {"t": "go", "w": 4}] + [{"t": f"t{i}", "w": 1} for i in range(100)],
               "seeds": [{"id": vid(i), "title": "t"} for i in range(20)], "seen": [vid(i) for i in range(1000)]}
        p = rec.clean_profile(raw)
        self.assertEqual([c["name"] for c in p["channels"]], ["B", "A"])
        self.assertIsNone(p["channels"][0]["id"])                     # an invalid id is dropped, the name stays
        self.assertEqual(p["terms"][0], {"t": "go", "w": 4})
        self.assertEqual(len(p["terms"]), 102)                          # no cap on how many terms a profile keeps
        self.assertEqual(len(p["seeds"]), 20)
        self.assertEqual(len(p["seen"]), 1000)
        self.assertFalse(rec.is_cold(p))

    def test_key_ignores_seen_and_small_weight_noise(self):
        a = rec.clean_profile({"channels": [{"id": CH_A, "name": "A", "w": 5.2}], "seen": [vid(1)]})
        b = rec.clean_profile({"channels": [{"id": CH_A, "name": "A", "w": 5.4}], "seen": [vid(2)]})
        self.assertEqual(rec.profile_key(a), rec.profile_key(b))
        c = rec.clean_profile({"channels": [{"id": CH_B, "name": "B", "w": 5}]})
        self.assertNotEqual(rec.profile_key(a), rec.profile_key(c))

    def test_tokens(self):
        self.assertEqual(rec.tokens("The Official Rust Tutorial (Part 2) 4K"), {"rust", "tutorial"})


class RankTests(unittest.TestCase):
    prof = staticmethod(lambda **kw: rec.clean_profile({
        "channels": [{"id": CH_A, "name": "Alpha", "w": 10}], "terms": [{"t": "rust", "w": 6}], **kw}))

    def test_favourite_channel_and_topic_win(self):
        p = self.prof()
        pools = [("search", "x", [cand(1, "Cooking pasta", "Chef", age_days=1, views=10**7)]),
                 ("channel", None, [cand(2, "Weekly update", "Alpha", CH_A, age_days=2)]),
                 ("search", "rust", [cand(3, "Learning Rust fast", "Other", age_days=30)])]
        out = rec.rank(p, pools, NOW)
        self.assertEqual([i["id"] for i in out][:2], [vid(2), vid(3)])
        self.assertTrue(out[0]["reason"].startswith("New from Alpha"))
        self.assertIn("rust", out[1]["reason"])

    def test_seen_dismissed_and_blocked_are_kept_out(self):
        p = self.prof(seen=[vid(1)], dismissed=[vid(2)], blocked_channels=["Spammer"])
        pools = [("channel", None, [cand(1, "seen", "Alpha", CH_A), cand(2, "dismissed", "Alpha", CH_A),
                                    cand(3, "blocked", "Spammer"), cand(4, "good", "Alpha", CH_A)])]
        ids = [i["id"] for i in rec.rank(p, pools, NOW)]
        self.assertNotIn(vid(2), ids)
        self.assertNotIn(vid(3), ids)
        self.assertEqual(ids[0], vid(4))

    def test_duplicates_keep_the_best_score(self):
        p = self.prof()
        a = cand(1, "Rust news", "Alpha", CH_A)
        out = rec.rank(p, [("trending", None, [dict(a)]), ("related", "seed", [dict(a)])], NOW)
        self.assertEqual(len(out), 1)

    def test_no_channel_floods_the_feed(self):
        p = self.prof()
        flood = [cand(i, f"Rust part {i}", "Alpha", CH_A) for i in range(1, 15)]
        others = [cand(100 + i, f"Something {i}", f"Other{i}") for i in range(10)]
        out = rec.rank(p, [("channel", None, flood), ("search", "x", others)], NOW, limit=20)
        head = out[:12]
        self.assertLessEqual(sum(1 for i in head if i["channel"] == "Alpha"), 4 + 1)
        for a, b, c in zip(out, out[1:], out[2:]):
            self.assertFalse(a["channel"] == b["channel"] == c["channel"])

    def test_exploration_slot(self):
        p = self.prof()
        mine = [cand(i, f"Rust topic {i}", f"Alpha", CH_A) for i in range(1, 40)]
        mine += [cand(50 + i, f"Rust talk {i}", f"Known{i}") for i in range(10)]
        wild = [cand(200, "Volcano documentary", "Nature", age_days=400, views=5)]
        out = rec.rank(p, [("channel", None, mine), ("trending", None, wild)], NOW, limit=14)
        self.assertIn(vid(200), [i["id"] for i in out])
        self.assertEqual(out[6]["id"], vid(200))
        self.assertEqual(out[6]["reason"], "Something different")

    def test_cold_profile_still_gives_a_feed(self):
        p = rec.clean_profile(None)
        out = rec.rank(p, [("trending", None, [cand(i, f"T{i}", f"C{i}") for i in range(5)])], NOW)
        self.assertEqual(len(out), 5)
        self.assertEqual(out[0]["reason"], "Popular right now")

    def test_only_videos_with_valid_ids(self):
        p = self.prof()
        junk = [{"kind": "playlist", "id": "PL123"}, {"kind": "video", "id": "short"}, "x", None, cand(1, "ok")]
        self.assertEqual([i["id"] for i in rec.rank(p, [("search", "q", junk)], NOW)], [vid(1)])

    def test_small_pool_may_repeat_what_was_seen(self):
        p = self.prof(seen=[vid(1), vid(2)])
        out = rec.rank(p, [("channel", None, [cand(1, "a", "Alpha", CH_A), cand(2, "b", "Alpha", CH_A)])], NOW)
        self.assertEqual(len(out), 2)


if __name__ == "__main__":
    unittest.main()
