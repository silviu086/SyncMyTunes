"""Reading local songs and turning them into a playlist."""
import os
import struct
import tempfile
import time
import unittest
from pathlib import Path

from syncmytunes import library
from syncmytunes.engine import Engine
from syncmytunes.importer import Imports, with_playlist
from syncmytunes.services import SyncError
from syncmytunes.storage import Storage
from tests.test_engine import FakeService, song


def mp3(artist, title, isrc=None):
    def frame(key, text):
        data = b"\x03" + text.encode()
        return key + struct.pack(">I", len(data)) + b"\0\0" + data
    body = frame(b"TPE1", artist) + frame(b"TIT2", title) + (frame(b"TSRC", isrc) if isrc else b"")
    n = len(body)
    return b"ID3\x03\0\0" + bytes([n >> 21 & 127, n >> 14 & 127, n >> 7 & 127, n & 127]) + body


class LocalFiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def put(self, name, data=b""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_folder(self):
        self.put("b/02 - Album Song.mp3", mp3("Tag Artist", "Tag Title", "ro-abc-12-34567"))
        self.put("a/Holograf - Dincolo.mp3", mp3("www.adverts.com", "x"))
        self.put("a/03 - Santana - Primavera.mp3", mp3("www.adverts.com", "x"))
        self.put("a/cover.jpg")
        name, songs = library.collect(self.root / "a")
        self.assertEqual((name, [(s["artists"], s["title"]) for s in songs]),
                         ("a", [(["Santana"], "Primavera"), (["Holograf"], "Dincolo")]))
        found, = library.collect(self.root / "b")[1]
        self.assertEqual((found["artists"], found["title"], found["isrc"]), (["Tag Artist"], "Tag Title", "ROABC1234567"))

    def test_playlist_file(self):
        self.put("music/x.mp3", mp3("A", "B"))
        up = ".." + "\\"
        lines = ["\ufeff#EXTM3U", "#EXTINF:211,Ștefan - Cântec", up + "music\\x.mp3", "#EXTINF:-1,Gone - Song", "missing.flac", ""]
        self.put("lists/Mine.m3u8", "\r\n".join(lines).encode())
        name, songs = library.collect(self.root / "lists" / "Mine.m3u8")
        self.assertEqual(name, "Mine")
        self.assertEqual([(s["artists"], s["title"], s["duration"]) for s in songs],
                         [(["Ștefan"], "Cântec", 211), (["Gone"], "Song", None)])

    def test_video_words_at_the_end_are_dropped(self):
        names = {"AMI - Ador, Ador  Official Music Video": "Ador, Ador", "Andia - Inimi  Official Video": "Inimi",
                 "Andra - Acasa (Official Video)": "Acasa", "X - Y [Videoclip Oficial]": "Y",
                 "X - Video Killed the Radio Star": "Video Killed the Radio Star", "X - Official": "Official"}
        for name in names:
            self.put(f"v/{name}.mp3")
        self.assertEqual({s["title"] for s in library.collect(self.root / "v")[1]}, set(names.values()))

    def test_nothing_to_import(self):
        self.put("empty/readme.txt")
        for path in ("empty", "empty/readme.txt", "nowhere"):
            with self.assertRaises(SyncError):
                library.collect(self.root / path)

    def test_damaged_files_do_not_stop_it(self):
        self.put("bad/X - a.mp3", b"ID3\x03\0\0\x7f\x7f\x7f\x7f")
        self.put("bad/X - b.flac", b"fLaC\x84\xff\xff\xffzz")
        self.put("bad/X - c.m4a", b"\0\0\0\x10moovmvhd")
        self.assertEqual(len(library.collect(self.root / "bad")[1]), 3)


class ImportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.storage = Storage(self.root / "sync.db")
        self.addCleanup(self.storage.close)
        self.sp = FakeService("spotify", [song("s", n) for n in (1, 2, 4)], 1, 100)
        self.ti = FakeService("tidal", [song("t", n) for n in (1, 2, 3, 4)], 20, 50)
        self.sp.by_id["s4"]["title"] = "Song 4 (Live)"
        self.ti.by_id["t4"]["title"] = "Song 4 (Live)"
        self.config = {"playlists": ["Mix"], "youtube_searches_per_day": 90, "youtube_units_per_day": 9000,
                       "max_adds_per_run": 20}
        for service in (self.sp, self.ti):
            service.made = []
            service.create = lambda name, s=service: s.made.append(name) or "P2"
            service.playlists = lambda s=service: [
                {"id": f"P{i + 2}", "name": n, "count": len(s.pl), "marker": str(s.version)} for i, n in enumerate(s.made)]
        (self.root / "Local.m3u8").write_text(
            "".join(f"#EXTINF:200,Band {n} - Song {n}\nx{n}.mp3\n" for n in (1, 2, 3, 4, 9)))
        self.imports = self.make()

    def make(self, cancelled=lambda: False):
        self.engine = Engine(self.config, {"spotify": self.sp, "tidal": self.ti}, self.storage, lambda line: None)
        return Imports(self.engine, cancelled)

    def matched(self):
        number = self.imports.open(self.root / "Local.m3u8", ["spotify", "tidal"])
        self.assertTrue(self.imports.match(number))
        return number

    def test_match_uses_tidal_only_when_needed(self):
        data = self.imports.get(self.matched())
        self.assertEqual([(i["status"], i["service"], i["chosen"]) for i in data["items"]],
                         [("sure", "spotify", 1), ("sure", "spotify", 1), ("sure", "tidal", 1), ("unsure", "spotify", 0),
                          ("missing", None, 0)])
        self.assertEqual((self.sp.made, self.sp.writes, self.ti.writes), ([], [], []))

    def test_stop_and_continue(self):
        number = self.imports.open(self.root / "Local.m3u8", ["spotify"])
        answers = iter([False, False, True])
        self.assertFalse(self.make(lambda: next(answers)).match(number))
        self.assertEqual(sum(i["status"] == "waiting" for i in self.imports.get(number)["items"]), 3)
        self.assertTrue(self.make().match(number))

    def test_create_then_sync(self):
        number = self.matched()
        self.imports.pick(number, [3], True)
        self.imports.pick(number, [4], True)  # not found: cannot be chosen
        self.assertEqual(self.imports.create(number, " Party "), 4)
        self.assertEqual((self.sp.made, self.sp.writes, self.ti.writes), (["Party"], ["s1", "s2", "s4"], ["t3"]))
        with self.assertRaises(SyncError):
            self.imports.create(number, "Party")
        self.assertEqual({e["who"] for e in self.storage.events()}, {"folder"})
        self.config["playlists"] = [{"name": "Party", "services": ["spotify", "tidal"]}]
        self.make().engine.sync(add=True)
        self.assertEqual(sorted(self.ti.writes), ["t1", "t2", "t3", "t4"])

    def test_create_continues_after_a_problem(self):
        number, add = self.matched(), self.ti.add

        def fail(pid, ids):
            raise SyncError("no internet")
        self.ti.add = fail
        with self.assertRaises(SyncError):
            self.imports.create(number, "Party")
        self.ti.add = add
        self.imports.create(number, "Party")
        self.assertEqual((self.sp.made, self.ti.made, self.sp.writes, self.ti.writes),
                         (["Party"], ["Party"], ["s1", "s2"], ["t3"]))

    def test_watched_folder(self):
        folder = self.root / "New music"
        folder.mkdir()

        def put(name, age=300):
            (folder / name).write_bytes(b"")
            os.utime(folder / name, (time.time() - age,) * 2)
        put("Band 1 - Song 1.mp3")
        number = self.imports.open(folder, ["spotify", "tidal"])
        self.imports.match(number)
        with self.assertRaises(SyncError):
            self.imports.watch(number, True)
        self.imports.create(number, "Party")
        self.imports.watch(number, True)
        self.assertEqual((self.imports.watched(), self.imports.update(number)), ([number], 0))
        put("Band 2 - Song 2.mp3")
        put("Band 3 - Song 3.mp3")
        put("Band 4 - Song 4.mp3")
        put("Band 9 - Song 9.mp3", age=5)  # still downloading
        self.assertEqual(self.imports.update(number), 2)
        self.assertEqual((self.sp.writes, self.ti.writes), (["s1", "s2"], ["t3"]))
        searches = len(self.sp.requests)
        (folder / "Band 1 - Song 1.mp3").unlink()
        self.assertEqual(self.imports.update(number), 0)
        self.assertEqual(len(self.sp.requests), searches)
        info, = self.imports.recent()
        self.assertEqual((info["added"], info["unsure"], info["gone"], info["folder"]), (3, 1, 1, True))
        self.imports.pick(number, [3], True)  # the unsure one, approved later
        self.assertEqual(self.imports.publish(number), 1)
        folder.rename(self.root / "Unplugged")
        self.assertEqual(self.imports.update(number), 0)
        info, = self.imports.recent()
        self.assertIn("not available", info["problem"])
        self.assertEqual(info["gone"], 1)

    def test_reports_a_playlist_that_stays_public(self):
        self.sp.ensure_private = lambda pid: False
        self.imports.create(self.matched(), "Party")
        self.assertEqual((self.imports.public, self.sp.writes), (["spotify"], ["s1", "s2"]))

    def test_disconnecting_keeps_local_songs(self):
        waiting, finished = self.matched(), self.matched()
        self.imports.create(finished, "Party")
        self.storage.forget_service("spotify")
        self.assertEqual([i["id"] for i in self.imports.recent()], [waiting])
        items = self.imports.get(waiting)["items"]
        self.assertEqual([i["status"] for i in items], ["waiting", "waiting", "sure", "waiting", "missing"])

    def test_name_already_used(self):
        self.sp.made = ["party"]
        with self.assertRaisesRegex(SyncError, "already has"):
            self.imports.create(self.matched(), "Party")
        self.assertEqual(self.ti.made, [])

    def test_settings(self):
        self.assertEqual(with_playlist(self.config, "New", ["spotify", "tidal"]),
                         ["Mix", {"name": "New", "services": ["spotify", "tidal"]}])
        self.assertEqual(with_playlist(self.config, "New", ["spotify"]), ["Mix"])


if __name__ == "__main__":
    unittest.main()
