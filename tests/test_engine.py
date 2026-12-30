"""The sync engine with in-memory services."""
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from syncmytunes.engine import Engine
from syncmytunes.services import QuotaExceeded, SyncError, make_track
from syncmytunes.storage import Storage


class FakeService:
    def __init__(self, name, catalogue, isrc_batch=0, add_batch=1):
        self.name = self.label = name
        self.isrc_batch, self.add_batch = isrc_batch, add_batch
        self.by_id = {t["id"]: t for t in catalogue}
        self.pl, self.writes, self.requests, self.version = [], [], [], 0
        self.down, self.refused, self.hidden, self.searches_left = False, set(), set(), None

    def put(self, *ids):  # the user adds
        self.pl += [self.by_id[i] for i in ids]
        self.version += 1

    def take(self, *ids):  # the user removes
        self.pl = [t for t in self.pl if t["id"] not in ids]
        self.version += 1

    def playlists(self):
        if self.down:
            raise SyncError("no answer")
        self.requests.append("list")
        return [{"id": "P", "name": "Mix", "count": len(self.pl), "marker": str(self.version)}]

    def tracks(self, pid, known_durations=None):
        self.requests.append("tracks")
        return [dict(t) for t in self.pl if t["id"] not in self.hidden]

    def _spend(self):
        if self.searches_left is not None:
            if not self.searches_left:
                raise QuotaExceeded(3600)
            self.searches_left -= 1

    def search(self, text):
        self._spend()
        self.requests.append("search")
        if self.name == "youtube":
            self.meter(searches=1)
        number = text.split()[-1]
        return [dict(t) for i, t in self.by_id.items() if i[1:] == number]

    def search_isrcs(self, codes):
        self._spend()
        self.requests.append("isrc")
        assert len(codes) <= self.isrc_batch
        return {c: [dict(self.by_id[self.name[0] + c[1:]])] for c in codes if self.name[0] + c[1:] in self.by_id}

    def add(self, pid, ids):
        assert len(ids) <= self.add_batch
        if self.refused & set(ids):
            error = SyncError("bad track")
            error.refused = True
            raise error
        self.writes += ids
        self.put(*ids)
        if self.name == "youtube":
            self.meter(units=50 * len(ids))

    def ensure_private(self, pid):
        return True

    def remove(self, pid, ids):
        self.writes += ["-" + i for i in ids]
        self.take(*ids)


def song(prefix, n, youtube=False):
    if youtube:
        return make_track(f"{prefix}{n}", f"Band {n} - Song {n} (Official Video)", [], 200, channel=f"Band {n}")
    return make_track(f"{prefix}{n}", f"Song {n}", [f"Band {n}"], 200, f"I{n}")


class EngineTests(unittest.TestCase):
    size = 9

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sync.db"
        self.storage = Storage(self.path)
        self.addCleanup(lambda: self.storage.close())
        numbers = range(1, self.size + 1)
        self.sp = FakeService("spotify", [song("s", n) for n in numbers], 1, 100)
        self.ti = FakeService("tidal", [song("t", n) for n in numbers], 20, 50)
        self.yt = FakeService("youtube", [song("y", n, True) for n in numbers])
        self.config = {"youtube_searches_per_day": 100, "youtube_units_per_day": 9000, "max_adds_per_run": 20,
                       "playlists": ["Mix"]}
        self.sp.put("s1")
        self.ti.put("t2")
        self.yt.put("y3")

    def sync(self, add=True, fill=False):
        self.output = []
        self.engine = Engine(self.config, {s.name: s for s in (self.sp, self.ti, self.yt)}, self.storage,
                             self.output.append)
        return self.engine.sync(add, fill)

    def writes(self):
        return [sorted(s.writes) for s in (self.sp, self.ti, self.yt)]

    def later(self):
        """Pretends that some time has passed since the last changes."""
        self.storage.db.execute("update events set at=datetime('now', 'localtime', '-1 hour')")

    def rows(self):
        return {row["service"]: row for row in self.engine.overview()}

    EVERYTHING = [["s2", "s3"], ["t1", "t3"], ["y1", "y2"]]

    # --- basics
    def test_dry_run_writes_nothing(self):
        self.assertTrue(self.sync(add=False))
        self.assertEqual(self.writes(), [[], [], []])
        self.assertEqual(sum("WOULD ADD" in line for line in self.output), 6)

    def test_everything_arrives_once(self):
        self.sync(add=False)
        for _ in range(3):
            self.assertTrue(self.sync())
        self.assertEqual(self.writes(), self.EVERYTHING)
        self.assertEqual([r["waiting"] for r in self.rows().values()], [0, 0, 0])

    def test_new_track_later(self):
        self.sync()
        self.ti.put("t5")
        self.sync()
        self.assertEqual((self.sp.writes[-1], self.yt.writes[-1], len(self.ti.writes)), ("s5", "y5", 2))

    def test_same_song_added_by_hand_on_two(self):
        self.ti.put("t1")
        self.sync()
        self.assertEqual(self.writes(), [["s2", "s3"], ["t3"], ["y1", "y2"]])

    def test_service_down_then_catches_up(self):
        self.yt.down = True
        self.assertFalse(self.sync())
        self.assertEqual(self.writes(), [["s2"], ["t1"], []])
        self.yt.down = False
        self.assertTrue(self.sync())
        self.assertEqual(self.writes(), self.EVERYTHING)

    def test_crash_after_add_does_not_duplicate(self):
        original, self.ti.add = self.ti.add, None

        def add_then_crash(pid, ids):
            original(pid, ids)
            raise RuntimeError("power cut")
        self.ti.add = add_then_crash
        with self.assertRaises(RuntimeError):
            self.sync()
        self.ti.add = original
        self.sync()
        self.assertEqual(self.writes(), self.EVERYTHING)

    def test_playlist_without_youtube(self):
        self.config["playlists"] = [{"name": "Mix", "services": ["spotify", "tidal"]}]
        self.sync()
        self.assertEqual((self.writes(), self.yt.requests), ([["s2"], ["t1"], []], []))

    # --- what changed
    def test_check_reports_only_changes_and_never_searches(self):
        self.sync()
        before = [s.requests.count("tracks") for s in (self.sp, self.ti, self.yt)]
        searches = self.storage.usage_today()[0]
        self.assertEqual(self.engine.check()[1], [])
        # one more read after our own additions, then nothing but the list
        self.engine.check()
        self.assertEqual([s.requests.count("tracks") - b for s, b in zip((self.sp, self.ti, self.yt), before)], [1, 1, 1])
        self.sp.put("s7")
        self.ti.take("t2")
        changes = [(n, s, k, t["id"]) for n, s, k, t in self.engine.check()[1]]
        self.assertEqual(changes, [("Mix", "spotify", "added", "s7"), ("Mix", "tidal", "removed", "t2")])
        self.assertEqual(self.storage.usage_today()[0], searches)
        self.assertEqual(self.writes(), self.EVERYTHING)
        latest = self.storage.events()[:2]
        self.assertEqual({(e["kind"], e["who"]) for e in latest}, {("added", "you"), ("removed", "you")})
        self.assertEqual(sum(e["who"] == "app" for e in self.storage.events()), 6)

    def test_slow_service_is_not_mistaken_for_a_removal(self):
        self.sync()
        self.yt.hidden = {"y1"}
        self.yt.version += 1
        self.assertEqual(self.engine.check()[1], [])
        self.assertEqual(self.rows()["youtube"]["count"], 3)
        self.later()  # still absent: now it is a real removal
        self.assertEqual([c[2] for c in self.engine.check()[1]], ["removed"])

    def test_removed_track_is_not_put_back(self):
        self.sync()
        self.later()
        self.ti.take("t1")
        self.sync()
        self.assertEqual(self.writes(), self.EVERYTHING)
        self.assertTrue(any("You removed on tidal" in line for line in self.output))

    # --- removing on request
    def test_remove_everywhere_only_when_asked(self):
        self.sync()
        self.later()
        self.ti.take("t1")
        self.sync()
        item, = self.engine.removals()
        self.assertEqual(sorted(item["left"]), ["spotify", "youtube"])
        self.assertNotIn("-s1", self.sp.writes)
        self.engine.remove_everywhere(item["group"])
        self.assertEqual((self.sp.writes[-1], self.yt.writes[-1]), ("-s1", "-y1"))
        self.assertEqual(self.engine.removals(), [])
        self.assertEqual(self.storage.events()[0]["who"], "app")
        self.sync()
        self.assertNotIn("s1", [t["id"] for t in self.sp.pl])
        self.ti.put("t1")  # the user changes their mind: it is a new song again
        self.sync()
        self.assertIn("s1", [t["id"] for t in self.sp.pl])

    def test_keep_removed_song_elsewhere(self):
        self.sync()
        self.later()
        self.ti.take("t1")
        self.sync()
        self.engine.keep_elsewhere(self.engine.removals()[0]["group"])
        self.assertEqual(self.engine.removals(), [])
        self.sync()
        self.assertEqual(self.writes(), self.EVERYTHING)
        with self.assertRaises(SyncError):
            self.engine.remove_everywhere(12345)

    # --- limits and errors
    def test_bad_track_does_not_block_the_others(self):
        self.sp.put(*[f"s{n}" for n in range(4, 9)])
        self.ti.refused = {"t6"}
        self.assertTrue(self.sync())
        self.assertEqual(sorted(self.ti.writes), ["t1", "t3", "t4", "t5", "t7", "t8"])
        self.sync()
        self.assertEqual(self.rows()["tidal"]["other"], 1)

    def test_add_error_stops_only_that_service(self):
        def refuse(pid, ids):
            raise SyncError("not allowed")
        self.ti.add = refuse
        self.assertFalse(self.sync())
        self.assertEqual([len(w) for w in self.writes()], [2, 0, 2])

    def test_quota_pauses_the_service(self):
        self.yt.searches_left = 1
        self.sync()
        self.assertEqual(len(self.yt.writes), 1)
        self.assertEqual(len(self.sp.writes), 2)
        requests = len(self.yt.requests)
        self.sync()
        self.assertEqual(len(self.yt.requests), requests)
        self.storage.pause("youtube", -1)
        self.yt.searches_left = None
        self.sync()
        self.assertEqual(self.writes(), self.EVERYTHING)

    def test_daily_search_limit_keeps_a_reserve_for_new_songs(self):
        self.config["youtube_searches_per_day"] = 11  # 10 are reserved for new songs
        self.assertTrue(self.sync())
        self.assertEqual(len(self.yt.writes), 1)
        self.sp.put("s7")
        self.sync()
        self.assertEqual(self.yt.writes[-1], "y7")
        self.assertEqual(self.rows()["youtube"]["waiting"], 1)

    def test_limit_per_run(self):
        self.config["max_adds_per_run"] = 1
        self.sync()
        self.assertEqual([len(w) for w in self.writes()], [1, 1, 1])
        self.sync()
        self.assertEqual(self.writes(), self.EVERYTHING)

    def test_new_songs_are_not_limited(self):
        self.config["max_adds_per_run"] = 1
        self.sync()
        self.sp.put("s5", "s6", "s7", "s8")
        self.sync()
        self.assertLessEqual({"t5", "t6", "t7", "t8"}, set(self.ti.writes))
        self.assertLessEqual({"y5", "y6", "y7", "y8"}, set(self.yt.writes))

    def test_missing_song_is_not_searched_every_day(self):
        del self.yt.by_id["y1"]
        self.sync()
        searches = self.storage.usage_today()[0]
        self.sync()
        self.assertEqual(self.storage.usage_today()[0], searches)
        self.assertEqual(self.rows()["youtube"]["missing"], 1)
        self.storage.db.execute("update lookups set next_at=1")
        self.storage.db.execute("delete from searches")
        self.sync()
        self.assertGreater(self.storage.usage_today()[0], searches)

    def test_dj_set_is_not_searched(self):
        self.yt.by_id["yy"] = make_track("yy", "Miss Monique - Live Set", [], 5000, channel="Miss Monique")
        self.sync()
        searches = self.storage.usage_today()[0]
        self.yt.put("yy")
        self.sync()
        self.assertEqual((self.storage.usage_today()[0], self.storage.pending()), (searches, []))

    def test_song_known_from_another_playlist_is_not_searched(self):
        self.sync()
        group = self.storage.new_group("Other")
        for name, track in (("spotify", self.sp.by_id["s5"]), ("youtube", self.yt.by_id["y5"])):
            self.storage.set_member("Other", group, name, track)
        searches = self.storage.usage_today()[0]
        self.sp.put("s5")
        self.sync()
        self.assertEqual((self.yt.writes[-1], self.ti.writes[-1]), ("y5", "t5"))
        self.assertEqual(self.storage.usage_today()[0], searches)

    def test_old_song_takes_one_youtube_search_at_a_time(self):
        track = {**song("s", 8), "title": "Song 8 (Something Else)"}
        self.sync(add=False)
        self.yt.search = lambda text: asked.append(text) or []
        asked = []
        self.engine._candidates(self.yt, track, old=True)
        self.engine._candidates(self.yt, track, old=True, tries=1)
        self.assertEqual(asked, ["band 8 song 8 something else", "band 8 song 8"])

    # --- unsure matches
    def test_approve_and_reject(self):
        for service in (self.sp, self.ti):
            service.by_id[service.name[0] + "4"]["title"] = "Song 4 (Live)"
        self.yt.put("y4")
        self.sync()
        self.assertEqual(self.writes(), self.EVERYTHING)
        first, second = self.storage.pending()
        self.engine.answer(first["id"], True)
        self.engine.answer(second["id"], False)
        self.sync()
        self.assertEqual(self.writes(), [["s2", "s3", "s4"], ["t1", "t3"], ["y1", "y2"]])
        self.assertEqual(self.storage.pending(), [])
        with self.assertRaises(SyncError):
            self.engine.answer(first["id"], True)

    def test_approval_only_for_configured_playlists(self):
        self.sync()
        self.storage.propose("Other", 1, "tidal", self.ti.by_id["t5"], "x")
        with self.assertRaisesRegex(SyncError, "config"):
            self.engine.answer(self.storage.pending()[0]["id"], True)

    def test_upgrade_from_first_version(self):
        path = self.path.with_name("old.db")
        db = sqlite3.connect(path)
        db.executescript("""
            create table usage(day text primary key, searches integer); insert into usage values('2026-01-01', 5);
            create table track_groups(id integer primary key autoincrement, playlist text);
            create table journal(at text, playlist text, service text, track_id text, track text);
            insert into journal values('2999-01-01 00:00:00', 'Mix', 'tidal', 't1', '{}');""")
        db.close()
        for _ in range(2):
            storage = Storage(path)
            self.assertEqual([(e["who"], e["track_id"]) for e in storage.events()], [("app", "t1")])
            storage.close()


class LargeCollection(EngineTests):
    size = 3000

    def setUp(self):
        super().setUp()
        self.sp.put(*[f"s{n}" for n in range(4, self.size + 1)])

    # the inherited tests are already covered by the small collection
    locals().update({name: None for name in dir(EngineTests) if name.startswith("test_")})

    def test_fill_resumes_day_by_day(self):
        self.config["youtube_searches_per_day"] = 110
        started = time.perf_counter()
        self.sync()  # without permission only a few are copied
        self.assertEqual([len(w) for w in self.writes()], [2, 20, 20])
        self.assertTrue(any("--fill" in line for line in self.output))
        self.assertTrue(self.sync(fill=True))
        self.assertEqual(len(self.ti.writes), self.size - 1)
        self.assertEqual(len(self.yt.writes), 100)
        self.assertLess(self.ti.requests.count("isrc"), self.size / 20 + 10)
        self.assertEqual(self.rows()["youtube"]["waiting"], self.size - 1 - 100)
        self.sp.by_id["s9999"], self.yt.by_id["y9999"] = song("s", 9999), song("y", 9999, True)
        self.sp.put("s9999")
        self.sync()  # today's limit is spent, but a new song still gets through
        self.assertEqual(self.yt.writes[-1], "y9999")
        self.assertEqual(len(self.yt.writes), 101)
        self.storage.db.execute("delete from usage")  # the next day
        self.sync()
        self.assertEqual(len(self.yt.writes), 201)
        self.assertEqual(len(set(self.yt.writes)), 201)
        self.assertLess(time.perf_counter() - started, 60)

    def test_quiet_check_is_cheap(self):
        self.sync(fill=True)
        self.engine.check()
        before = [len(s.requests) for s in (self.sp, self.ti, self.yt)]
        self.engine.check()
        self.assertEqual([len(s.requests) - b for s, b in zip((self.sp, self.ti, self.yt), before)], [1, 1, 1])


if __name__ == "__main__":
    unittest.main()
