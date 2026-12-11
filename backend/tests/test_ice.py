"""TURN provider credentials (Cloudflare / Metered), coturn secret and static logins - no network."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import ice  # noqa: E402


class IceTests(unittest.TestCase):
    def setUp(self):
        ice._cache.clear()
        ice._warned.clear()

    def test_stun_only_by_default(self):
        r = ice.ice_servers(env={})
        self.assertFalse(r["relay"])
        self.assertEqual(len(r["iceServers"]), 1)
        self.assertTrue(all(u.startswith("stun:") for u in r["iceServers"][0]["urls"]))

    def test_cloudflare_credentials_are_minted_and_cached(self):
        calls = []

        def fetch(url, method="GET", headers=None, body=None, timeout=6):
            calls.append((url, method, headers, body))
            return {"iceServers": {"urls": ["stun:stun.cloudflare.com:3478", "turn:turn.cloudflare.com:3478?transport=udp",
                                            "turns:turn.cloudflare.com:443?transport=tcp"], "username": "u1", "credential": "c1"}}

        env = {"CLOUDFLARE_TURN_KEY_ID": "KEY", "CLOUDFLARE_TURN_API_TOKEN": "TOK"}
        r = ice.ice_servers(env=env, now=1000, fetch=fetch)
        self.assertTrue(r["relay"])
        turn = [s for s in r["iceServers"] if "username" in s][0]
        self.assertEqual((turn["username"], turn["credential"]), ("u1", "c1"))
        self.assertTrue(all(u.startswith(("turn:", "turns:")) for u in turn["urls"]))     # the provider's stun entry is not a relay
        self.assertEqual(calls[0][1], "POST")
        self.assertIn("/turn/keys/KEY/credentials/generate", calls[0][0])
        self.assertEqual(calls[0][2]["Authorization"], "Bearer TOK")
        ice.ice_servers(env=env, now=2000, fetch=fetch)
        self.assertEqual(len(calls), 1, "second request inside the lifetime must use the cache")
        ice.ice_servers(env=env, now=1000 + ice.PROVIDER_TTL, fetch=fetch)
        self.assertEqual(len(calls), 2, "re-minted after expiry")

    def test_metered_list_answer(self):
        def fetch(url, **_k):
            self.assertIn("myapp.metered.live/api/v1/turn/credentials?apiKey=K", url)
            return [{"urls": "stun:stun.relay.metered.ca:80"},
                    {"urls": "turn:global.relay.metered.ca:80", "username": "a", "credential": "b"},
                    {"urls": "turns:global.relay.metered.ca:443?transport=tcp", "username": "a", "credential": "b"}]

        r = ice.ice_servers(env={"METERED_DOMAIN": "myapp.metered.live", "METERED_API_KEY": "K"}, now=5, fetch=fetch)
        self.assertTrue(r["relay"])
        self.assertEqual(len([s for s in r["iceServers"] if "username" in s]), 2)

    def test_a_failing_provider_degrades_to_stun_and_is_not_hammered(self):
        calls = []

        def fetch(*_a, **_k):
            calls.append(1)
            raise OSError("down")

        env = {"CLOUDFLARE_TURN_KEY_ID": "K", "CLOUDFLARE_TURN_API_TOKEN": "T"}
        r = ice.ice_servers(env=env, now=10, fetch=fetch)
        self.assertFalse(r["relay"])
        ice.ice_servers(env=env, now=20, fetch=fetch)
        self.assertEqual(len(calls), 1)

    def test_provider_junk_is_ignored(self):
        fetch = lambda *a, **k: {"iceServers": {"urls": ["javascript:alert(1)", "turn:ok.example:3478"], "username": "u", "credential": "c"}}
        r = ice.ice_servers(env={"CLOUDFLARE_TURN_KEY_ID": "K", "CLOUDFLARE_TURN_API_TOKEN": "T"}, now=1, fetch=fetch)
        self.assertEqual([s["urls"] for s in r["iceServers"] if "username" in s], [["turn:ok.example:3478"]])

    def test_coturn_secret_and_static(self):
        r = ice.ice_servers(env={"TURN_URLS": "turn:t.example:3478,bad", "TURN_SECRET": "s3cret", "TURN_TTL": "100"}, now=1000)
        turn = [s for s in r["iceServers"] if "username" in s][0]
        self.assertEqual(turn["username"], "1100")
        self.assertEqual(turn["urls"], ["turn:t.example:3478"])
        r = ice.ice_servers(env={"TURN_URLS": "turns:t.example:5349?transport=tcp", "TURN_USERNAME": "a", "TURN_CREDENTIAL": "b"})
        self.assertTrue(r["relay"])
        # a provider wins over hand-written settings, so a half-configured server never mixes the two
        r = ice.ice_servers(env={"TURN_URLS": "turn:t.example:3478", "TURN_SECRET": "x", "METERED_DOMAIN": "a.metered.live", "METERED_API_KEY": "k"},
                            now=1, fetch=lambda *a, **k: [{"urls": "turn:g.example:80", "username": "u", "credential": "c"}])
        self.assertEqual([s["urls"] for s in r["iceServers"] if "username" in s], [["turn:g.example:80"]])


if __name__ == "__main__":
    unittest.main()
