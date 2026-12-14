"""Torrents survive a server restart: the engine writes its list to disk and re-adds it from the stored .torrent."""
import json, os, shutil, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
try:
    import libtorrent as lt
    import torrent_engine as te
except Exception:  # pragma: no cover
    lt = None


@unittest.skipIf(lt is None, "libtorrent not installed")
class RestartTests(unittest.TestCase):
    def test_state_file_and_restore(self):
        work = tempfile.mkdtemp()
        try:
            pack = os.path.join(work, "pack"); os.makedirs(pack)
            with open(os.path.join(pack, "a.bin"), "wb") as f: f.write(os.urandom(70000))
            fs = lt.file_storage(); lt.add_files(fs, pack)
            ct = lt.create_torrent(fs, piece_size=32768); lt.set_piece_hashes(ct, work)
            raw = lt.bencode(ct.generate())
            ti = lt.torrent_info(lt.bdecode(raw)); ih = str(ti.info_hashes().v1)
            save = os.path.join(work, "dl"); os.makedirs(save)
            e1 = te.TorrentEngine(save_dir=save)
            e1.add(f"magnet:?xt=urn:btih:{ih}", keep=True)
            e = e1.get(ih)
            self.assertTrue(e.keep)
            e1._save_state()
            st = os.path.join(save, ".couchside-state.json")
            self.assertTrue(os.path.exists(st))
            data = json.load(open(st))
            self.assertIn(ih, json.dumps(data))
            e2 = te.TorrentEngine(save_dir=save)
            e2._session()
            self.assertTrue(e2.get(ih).keep, "a kept torrent is back after a restart")
        finally:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
