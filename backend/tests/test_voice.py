"""LiveKit engine selection and access tokens (no network)."""
import base64
import hashlib
import hmac
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import voice  # noqa: E402
import rooms  # noqa: E402

ENV = {"LIVEKIT_URL": "wss://demo.livekit.cloud", "LIVEKIT_API_KEY": "APIkey123", "LIVEKIT_API_SECRET": "s3cret-value-that-is-long-enough"}


def b64d(part):
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


class VoiceTests(unittest.TestCase):
    def test_mesh_by_default(self):
        c = voice.config({})
        self.assertEqual(c["engine"], "mesh")
        self.assertIsNone(c["problem"])
        self.assertIsNone(voice.make_token("ABC234", "m1", "Ann", env={}))

    def test_livekit_when_configured(self):
        c = voice.config(ENV)
        self.assertEqual(c["engine"], "livekit")
        self.assertEqual(c["url"], "wss://demo.livekit.cloud")
        self.assertNotIn("secret", json.dumps(c).lower())

    def test_https_url_is_turned_into_wss(self):
        self.assertEqual(voice.config({**ENV, "LIVEKIT_URL": "https://demo.livekit.cloud/"})["url"], "wss://demo.livekit.cloud")
        self.assertEqual(voice.config({**ENV, "LIVEKIT_URL": "http://localhost:7880"})["url"], "ws://localhost:7880")

    def test_forced_mesh_wins(self):
        self.assertEqual(voice.config({**ENV, "VOICE_ENGINE": "mesh"})["engine"], "mesh")

    def test_partial_setup_is_reported_not_used(self):
        c = voice.config({"LIVEKIT_URL": "wss://demo.livekit.cloud"})
        self.assertEqual(c["engine"], "mesh")
        self.assertIn("partly", c["problem"])
        c = voice.config({"VOICE_ENGINE": "livekit"})
        self.assertEqual(c["engine"], "mesh")
        self.assertIn("VOICE_ENGINE=livekit", c["problem"])

    def test_bad_url_is_rejected(self):
        c = voice.config({**ENV, "LIVEKIT_URL": "javascript:alert(1)"})
        self.assertEqual(c["engine"], "mesh")
        self.assertTrue(c["problem"])

    def test_token_is_a_valid_hs256_jwt_with_the_right_grants(self):
        t = voice.make_token("ABC234", "0123456789", "Ann", env=ENV, now=1_000_000)
        head, body, sig = t["token"].split(".")
        self.assertEqual(json.loads(b64d(head)), {"alg": "HS256", "typ": "JWT"})
        want = hmac.new(ENV["LIVEKIT_API_SECRET"].encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
        self.assertTrue(hmac.compare_digest(b64d(sig), want))
        claims = json.loads(b64d(body))
        self.assertEqual(claims["iss"], "APIkey123")
        self.assertEqual(claims["sub"], "0123456789")                    # identity == Couchside member id
        self.assertEqual(claims["video"]["room"], "couchside-ABC234")
        self.assertTrue(claims["video"]["roomJoin"] and claims["video"]["canPublish"] and claims["video"]["canSubscribe"])
        self.assertFalse(claims["video"]["canPublishData"])
        self.assertGreater(claims["exp"], 1_000_000 + 3600)
        self.assertEqual(t["url"], "wss://demo.livekit.cloud")

    def test_pyjwt_accepts_the_token(self):
        try:
            import jwt
        except ImportError:                                               # pragma: no cover
            self.skipTest("PyJWT not installed")
        t = voice.make_token("ABC234", "m1", "Ann", env=ENV)
        claims = jwt.decode(t["token"], ENV["LIVEKIT_API_SECRET"], algorithms=["HS256"], options={"verify_aud": False})
        self.assertEqual(claims["iss"], "APIkey123")

    def test_room_endpoint_needs_membership(self):
        mgr = rooms.RoomManager(start_janitor=False)
        snap = mgr.create({"token": "a" * 24, "name": "Ann"})
        os.environ.update(ENV)
        try:
            r = mgr.voice({"code": snap["code"], "token": "a" * 24})
            self.assertEqual(r["engine"], "livekit")
            self.assertEqual(r["identity"], snap["you"])
            with self.assertRaises(rooms.RoomError):
                mgr.voice({"code": snap["code"], "token": "b" * 24})
        finally:
            for k in ENV:
                os.environ.pop(k, None)
        self.assertEqual(mgr.voice({"code": snap["code"], "token": "a" * 24}), {"engine": "mesh"})


if __name__ == "__main__":
    unittest.main()
