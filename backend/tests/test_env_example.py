"""The .env.example must list only settings the code really reads, and leaving its empty rows empty must be harmless."""
import glob, os, re, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
ROOT = os.path.dirname(BACKEND)
sys.path.insert(0, BACKEND)
import envfile, ice, voice  # noqa: E402

SKIP_CHECK = {"PYTHON_VERSION", "PORT"}          # read by Render / the process, not by name in our code


class EnvExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = open(os.path.join(ROOT, ".env.example"), encoding="utf-8").read()
        cls.text = text
        cls.values = envfile.parse(text)
        cls.commented = set(re.findall(r"^#\s*([A-Z][A-Z0-9_]{3,})=", text, re.M))
        cls.source = "\n".join(open(p, encoding="utf-8").read() for p in glob.glob(os.path.join(BACKEND, "*.py"))) + \
                     "\n".join(open(p, encoding="utf-8").read() for p in glob.glob(os.path.join(ROOT, "frontend", "assets", "js", "*.js")))

    def test_every_name_is_really_used(self):
        for name in sorted(set(self.values) | self.commented):
            if name in SKIP_CHECK:
                continue
            self.assertIn(f'"{name}"', self.source, f"{name} is in .env.example but nothing reads it")

    def test_secrets_are_not_filled_in(self):
        for name in ("LIVEKIT_API_SECRET", "SPOTIFY_CLIENT_SECRET", "CLOUDFLARE_TURN_API_TOKEN", "TORRENT_KEY", "TURN_SECRET"):
            self.assertEqual(self.values.get(name, ""), "", name)

    def test_empty_rows_change_nothing(self):
        env = dict(self.values)
        cfg = voice.config(env)
        self.assertEqual(cfg["engine"], "mesh")
        self.assertIsNone(cfg["problem"])
        servers = ice.ice_servers(env, fetch=lambda *a, **k: self.fail("no provider is configured, so nothing may be fetched"))
        self.assertTrue(servers)


if __name__ == "__main__":
    unittest.main()
