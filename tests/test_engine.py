"""The sync engine with in-memory services."""
import tempfile
import unittest
from pathlib import Path

from playlist_sync.engine import Engine
from playlist_sync.services import SyncError, make_track
from playlist_sync.storage import Storage


class FakeService:
    def __init__(self, name, catalogue):
        self.name = self.label = name
        self.catalogue, self.pl, self.writes, self.down = catalogue, [], [], False

    def playlists(self):
        return [{"id": "P", "name": "Noutati", "count": len(self.pl)}]

    def tracks(self, pid):
        if self.down:
            raise SyncError("no answer")
        return [dict(p) for p in self.pl]

    def search(self, text):
        return [dict(p) for p in self.catalogue]

    def search_isrc(self, isrc):
        return [dict(p) for p in self.catalogue if p["isrc"] == isrc]

    def add(self, pid, id):
        self.writes.append(id)
        self.pl.append(next(p for p in self.catalogue if p["id"] == id))


def catalogue(x, yt=False):
    def p(n, art, title, duration, isrc):
        if yt:
            return make_track(x + n, f"{art} - {title} (Official Video)", [], duration, channel=art)
        return make_track(x + n, title, [art], duration, isrc)
    return [p("1", "Ana", "Prima", 200, "I1"), p("2", "Bob", "Doua", 210, "I2"), p("3", "Cici", "Trei", 220, "I3"),
            p("4", "Dan", "Patru (Live)" if not yt else "Patru", 300 if not yt else 200, "I4")]


class EngineTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.storage = Storage(Path(t.name) / "m.db")
        self.addCleanup(self.storage.close)
        self.s = {"spotify": FakeService("spotify", catalogue("s")), "tidal": FakeService("tidal", catalogue("t")),
                  "youtube": FakeService("youtube", catalogue("y", True))}
        self.sp, self.ti, self.yt = self.s.values()
        self.sp.pl, self.ti.pl, self.yt.pl = [self.sp.catalogue[0]], [self.ti.catalogue[1]], [self.yt.catalogue[2]]
        self.cfg = {"youtube_searches_per_day": 90, "max_adds_per_run": 20,
                    "playlists": ["Noutati"]}

    def sync(self, add=True):
        self.output = []
        self.engine = Engine(self.cfg, self.s, self.storage, self.output.append)
        return self.engine.run("Noutati", add)

    def writes(self):
        return [sorted(s.writes) for s in self.s.values()]

    def test_dry_run_writes_nothing(self):
        self.assertTrue(self.sync(add=False))
        self.assertEqual(self.writes(), [[], [], []])
        self.assertIn("6 to add", self.output[-1])

    def test_everything_arrives_once(self):
        self.sync(add=False)
        self.assertTrue(self.sync())
        expected = [["s2", "s3"], ["t1", "t3"], ["y1", "y2"]]
        self.assertEqual(self.writes(), expected)
        for _ in range(2):
            self.sync()
        self.assertEqual(self.writes(), expected)

    def test_new_track_later(self):
        self.sync()
        self.sp.catalogue.append(make_track("s5", "Cinci", ["Eva"], 180, "I5"))
        self.ti.catalogue.append(make_track("t5", "Cinci", ["Eva"], 180, "I5"))
        self.ti.pl.append(self.ti.catalogue[-1])
        self.sync()
        self.assertEqual(self.sp.writes[-1], "s5")
        self.assertEqual(len(self.ti.writes), 2)

    def test_removed_track_is_not_put_back(self):
        self.sync()
        self.ti.pl = [p for p in self.ti.pl if p["id"] != "t1"]
        before = self.writes()
        self.sync()
        self.assertEqual(self.writes(), before)
        self.assertTrue(any("Removed from tidal" in x for x in self.output))

    def test_service_down_then_catches_up(self):
        self.yt.down = True
        self.assertFalse(self.sync())
        self.assertEqual(self.writes(), [["s2"], ["t1"], []])
        self.yt.down = False
        self.assertTrue(self.sync())
        self.assertEqual(self.writes(), [["s2", "s3"], ["t1", "t3"], ["y1", "y2"]])

    def test_crash_after_add_does_not_duplicate(self):
        original = self.storage.set_member

        def down(name, g, serv, p):  # the program dies between adding and remembering
            if p["id"] == "t1" and self.ti.writes:
                raise RuntimeError("power cut")
            original(name, g, serv, p)
        self.storage.set_member = down
        with self.assertRaises(RuntimeError):
            self.sync()
        self.storage.set_member = original
        self.sync()
        self.assertEqual(self.ti.writes.count("t1"), 1)

    def test_add_error_stops_only_that_service(self):
        def refuse(pid, id):
            raise SyncError("not allowed")
        self.ti.add = refuse
        self.assertFalse(self.sync())
        self.assertEqual([len(x) for x in self.writes()], [2, 0, 2])

    def test_approve_and_reject(self):
        self.yt.pl = [self.yt.catalogue[3]]
        self.sp.pl = []
        self.ti.pl = []
        self.sync()
        self.assertEqual(self.writes(), [[], [], []])
        a, b = self.storage.pending()
        self.engine.answer(a["id"], True)
        self.engine.answer(b["id"], False)
        self.assertEqual(self.writes(), [["s4"], [], []])
        self.sync()
        self.assertEqual(self.writes(), [["s4"], [], []])
        self.assertEqual(self.storage.pending(), [])
        with self.assertRaises(SyncError):
            self.engine.answer(a["id"], True)

    def test_limit_per_run(self):
        self.cfg["max_adds_per_run"] = 1
        self.sync()
        self.assertEqual([len(x) for x in self.writes()], [1, 1, 1])
        self.sync()
        self.assertEqual([len(x) for x in self.writes()], [2, 2, 2])

    def test_same_song_added_by_hand_on_two(self):
        self.ti.pl.append(self.ti.catalogue[0])
        self.sync()
        self.assertEqual(self.writes(), [["s2", "s3"], ["t3"], ["y1", "y2"]])

    def test_dj_set_is_not_searched(self):
        self.sp.pl, self.ti.pl = [], []
        self.yt.pl = [make_track("yy", "Miss Monique - Live Set", [], 5000, channel="Miss Monique")]
        self.sync()
        self.assertEqual((self.writes(), self.storage.pending()), ([[], [], []], []))

    def test_approval_only_for_configured_playlists(self):
        self.sync()
        self.storage.propose("Reggae", 1, "tidal", self.ti.catalogue[0], "x")
        with self.assertRaisesRegex(SyncError, "config"):
            self.engine.answer(self.storage.pending()[0]["id"], True)


if __name__ == "__main__":
    unittest.main()
