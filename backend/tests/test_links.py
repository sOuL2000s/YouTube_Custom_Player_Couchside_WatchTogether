"""Link classification, room-safe items, metadata parsing and network safety (no real network)."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import links  # noqa: E402

SP = "4uLU6hMCjMI75M1A2tKUQC"


class ClassifyTests(unittest.TestCase):
    def c(self, text):
        return links.classify(text)

    def test_spotify_variants(self):
        for t in (f"https://open.spotify.com/track/{SP}?si=abc", f"open.spotify.com/intl-de/track/{SP}", f"spotify:track:{SP}"):
            r = self.c(t)
            self.assertEqual((r["provider"], r["ref"]), ("spotify", f"track/{SP}"), t)
        self.assertEqual(self.c(f"https://open.spotify.com/playlist/{SP}")["ref"], f"playlist/{SP}")
        self.assertEqual(self.c(f"https://open.spotify.com/episode/{SP}")["ref"], f"episode/{SP}")

    def test_soundcloud(self):
        r = self.c("https://soundcloud.com/artist-name/track-name?utm_source=x&si=1")
        self.assertEqual(r["provider"], "soundcloud")
        self.assertEqual(r["url"], "https://soundcloud.com/artist-name/track-name")
        self.assertEqual(self.c("https://soundcloud.com/artist-name/sets/my-set")["provider"], "soundcloud")
        self.assertEqual(self.c("https://soundcloud.com/discover")["provider"], "web")       # not a track

    def test_vimeo(self):
        self.assertEqual(self.c("https://vimeo.com/76979871")["ref"], "76979871")
        self.assertEqual(self.c("https://player.vimeo.com/video/76979871?h=abcdef1234")["ref"], "76979871/abcdef1234")
        self.assertEqual(self.c("https://vimeo.com/76979871/abcdef1234")["ref"], "76979871/abcdef1234")
        self.assertEqual(self.c("https://vimeo.com/staffpicks")["provider"], "web")

    def test_twitch(self):
        self.assertEqual(self.c("https://www.twitch.tv/SomeChannel")["ref"], "channel:somechannel")
        self.assertEqual(self.c("https://www.twitch.tv/videos/123456789")["ref"], "video:123456789")
        self.assertEqual(self.c("https://clips.twitch.tv/FunnyClipSlug-abc")["ref"], "clip:FunnyClipSlug-abc")
        self.assertEqual(self.c("https://www.twitch.tv/somechannel/clip/Slug123")["ref"], "clip:Slug123")
        self.assertEqual(self.c("https://www.twitch.tv/directory")["provider"], "web")

    def test_media_files(self):
        self.assertEqual(self.c("https://example.com/a/b/song.mp3")["kind"], "audio")
        self.assertEqual(self.c("https://example.com/movie.MP4?token=1")["provider"], "media")
        self.assertEqual(self.c("https://example.com/live/stream.m3u8")["provider"], "media")
        self.assertEqual(self.c("https://example.com/readme.txt")["provider"], "web")

    def test_plain_page_and_bare_host(self):
        r = self.c("example.com/some/page?utm_campaign=x&q=1")
        self.assertEqual((r["provider"], r["url"]), ("web", "https://example.com/some/page?q=1"))

    def test_rejects_junk_and_dangerous_schemes(self):
        for t in ("", "hello world", "javascript:alert(1)", "data:text/html,<b>x</b>", "file:///etc/passwd", "ftp://example.com/a.mp3",
                  "https://user:pw@example.com/", "https://exa mple.com", "x" * 700):
            self.assertIsNone(self.c(t), t)

    def test_ids_are_stable_and_provider_specific(self):
        a = self.c(f"https://open.spotify.com/track/{SP}?si=1")
        b = self.c(f"spotify:track:{SP}")
        self.assertEqual(links.item_id(a), links.item_id(b))
        self.assertRegex(links.item_id(a), links.ITEM_ID_RE)


class SanitizeTests(unittest.TestCase):
    def test_provider_is_recomputed_not_trusted(self):
        raw = {"title": "  Hi\x00 there ", "link": {"provider": "spotify", "url": "https://evil.example/x"}, "thumbnail": "https://evil.example/i.png"}
        it = links.sanitize_link_item(raw)
        self.assertEqual(it["link"]["provider"], "web")
        self.assertIsNone(it["thumbnail"])                      # only the providers' own image hosts
        self.assertEqual(it["title"], "Hi there")

    def test_good_item(self):
        it = links.sanitize_link_item({"title": "Song", "link": {"url": f"https://open.spotify.com/track/{SP}"}, "thumbnail": "https://i.scdn.co/image/abc", "duration": "215"})
        self.assertEqual(it["kind"], "link")
        self.assertEqual(it["duration"], 215)
        self.assertEqual(it["thumbnail"], "https://i.scdn.co/image/abc")
        self.assertEqual(it["link"]["url"], f"https://open.spotify.com/track/{SP}")

    def test_garbage(self):
        for raw in (None, 5, {}, {"link": {"url": "javascript:1"}}, {"link": "x"}):
            self.assertIsNone(links.sanitize_link_item(raw))

    def test_twitch_channel_is_live(self):
        it = links.sanitize_link_item({"link": {"url": "https://twitch.tv/abc"}})
        self.assertEqual(it["live_status"], "is_live")


class NetworkSafetyTests(unittest.TestCase):
    def test_private_addresses_are_refused(self):
        for host in ("127.0.0.1", "localhost", "10.0.0.5", "192.168.1.1", "169.254.169.254", "[::1]"):
            with self.assertRaises(links.LinkError, msg=host):
                links._public_ip(host.strip("[]"), 80)

    def test_fetch_rejects_private_before_connecting(self):
        with self.assertRaises(links.LinkError):
            links.fetch("http://127.0.0.1:8000/")
        with self.assertRaises(links.LinkError):
            links.fetch("http://169.254.169.254/latest/meta-data/")

    def test_frame_policy(self):
        self.assertTrue(links.frame_policy({}))
        self.assertFalse(links.frame_policy({"x-frame-options": "DENY"}))
        self.assertFalse(links.frame_policy({"x-frame-options": "SAMEORIGIN"}))
        self.assertFalse(links.frame_policy({"content-security-policy": "default-src 'self'; frame-ancestors 'self'"}))
        self.assertFalse(links.frame_policy({"content-security-policy": "frame-ancestors 'none'"}))
        self.assertTrue(links.frame_policy({"content-security-policy": "frame-ancestors *"}))
        self.assertTrue(links.frame_policy({"content-security-policy": "default-src 'self'"}))


class ResolveTests(unittest.TestCase):
    def setUp(self):
        links._cache.clear()

    def test_web_page_title_and_frame_check(self):
        page = b'<html><head><title>Fallback</title><meta property="og:title" content="A &amp; B"><meta property="og:image" content="/i.png"></head></html>'
        fetcher = lambda url, method="GET", **kw: (200, {"content-type": "text/html", "x-frame-options": "DENY"}, page)  # noqa: E731
        r = links.resolve("https://example.com/page", fetcher=fetcher)
        self.assertEqual(r["title"], "A & B")
        self.assertIs(r["embeddable"], False)
        self.assertEqual(r["preview_image"], "https://example.com/i.png")

    def test_page_that_is_really_a_media_file(self):
        fetcher = lambda url, method="GET", **kw: (200, {"content-type": "audio/mpeg"}, b"")  # noqa: E731
        r = links.resolve("https://example.com/stream/1234", fetcher=fetcher)
        self.assertEqual((r["provider"], r["kind"]), ("media", "audio"))
        self.assertEqual(links.classify(r["url"])["provider"], "web")       # classification stays pure; resolve upgrades it

    def test_oembed_providers(self):
        getter = lambda url: {"title": "Nice song", "author_name": "Someone", "thumbnail_url": "https://i.scdn.co/image/zzz", "duration": 200}  # noqa: E731
        r = links.resolve(f"https://open.spotify.com/track/{SP}", getter=getter)
        self.assertEqual((r["title"], r["channel"], r["duration"]), ("Nice song", "Someone", 200))
        self.assertEqual(r["thumbnail"], "https://i.scdn.co/image/zzz")

    def test_metadata_failure_is_not_fatal(self):
        def boom(url):
            raise OSError("down")
        r = links.resolve(f"https://open.spotify.com/track/{SP}", getter=boom)
        self.assertEqual(r["provider"], "spotify")
        self.assertEqual(r["title"], "")

    def test_bad_link(self):
        with self.assertRaises(links.LinkError):
            links.resolve("not a link")

    def test_rate_limit(self):
        ok = [links.rate_ok("9.9.9.9", per_minute=3) for _ in range(5)]
        self.assertEqual(ok, [True, True, True, False, False])


class LichessTests(unittest.TestCase):
    def test_open_challenge(self):
        sent = {}

        def post(url, form):
            sent.update(form, url=url)
            return {"challenge": {"id": "ovdODEHx", "url": "https://lichess.org/ovdODEHx"}, "urlWhite": "https://lichess.org/ovdODEHx?color=white",
                    "urlBlack": "https://lichess.org/ovdODEHx?color=black"}
        r = links.lichess_challenge(5, 3, post=post)
        self.assertEqual((r["clock"], r["white"], r["black"]), ("5+3", "https://lichess.org/ovdODEHx?color=white", "https://lichess.org/ovdODEHx?color=black"))
        self.assertEqual((sent["clock.limit"], sent["clock.increment"], sent["rated"]), ("300", "3", "false"))

    def test_foreign_urls_in_the_answer_are_rejected(self):
        def post(url, form):
            return {"challenge": {"id": "x", "url": "https://evil.example/abcdefgh"}, "urlWhite": "https://evil.example/a", "urlBlack": "https://evil.example/b"}
        with self.assertRaises(links.LinkError):
            links.lichess_challenge(post=post)

    def test_answer_shapes_are_all_understood(self):
        # bare id only, id + colour-suffixed links, and links with a /white path: all become the same canonical links
        shapes = [
            {"challenge": {"id": "ovdODEHx"}, "urlWhite": "https://lichess.org/ovdODEHx/white", "urlBlack": "https://lichess.org/ovdODEHx/black"},
            {"challenge": {"url": "https://lichess.org/ovdODEHx"}},
            {"id": "ovdODEHx", "urlWhite": "https://lichess.org/ovdODEHx?color=white"},
            {"challenge": {"id": "ovdODEHx", "url": "https://lichess.org/ovdODEHx?foo=1"}},
        ]
        for data in shapes:
            with self.subTest(data=data):
                r = links.lichess_challenge(10, 0, post=lambda url, form, d=data: d)
                self.assertEqual((r["id"], r["url"], r["white"], r["black"]),
                                 ("ovdODEHx", "https://lichess.org/ovdODEHx", "https://lichess.org/ovdODEHx?color=white",
                                  "https://lichess.org/ovdODEHx?color=black"))

    def test_answer_without_any_game_id_is_still_rejected(self):
        with self.assertRaises(links.LinkError) as cm:
            links.lichess_challenge(post=lambda url, form: {"challenge": {"url": "https://lichess.org/abc"}})
        self.assertEqual(cm.exception.code, "lichess_bad_answer")

    def test_unreachable(self):
        def post(url, form):
            raise OSError("no network")
        with self.assertRaises(links.LinkError) as cm:
            links.lichess_challenge(post=post)
        self.assertEqual(cm.exception.code, "lichess_unreachable")


if __name__ == "__main__":
    unittest.main()
