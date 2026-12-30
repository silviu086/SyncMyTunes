"""Settings, schedule and background jobs, without a window."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from syncmytunes import jobs, settings
from syncmytunes.services import SERVICES, ReconnectNeeded, SyncError

HOME = settings.home  # the tests below replace it


def at(day, hour, minute=0):
    return datetime(2026, 5, day, hour, minute)


class Schedule(unittest.TestCase):
    config = {**settings.DEFAULTS, "sync_time": "05:00", "check_minutes": 30}

    def due(self, now, last_sync, last_try=None, last_check=None, **changes):
        stamp = lambda t: t and t.timestamp()
        return jobs.due(now, {**self.config, **changes}, stamp(last_sync), stamp(last_try), stamp(last_check))

    def test_daily_sync(self):
        self.assertIsNone(self.due(at(2, 4, 59), at(1, 5), last_check=at(2, 4, 58)))
        self.assertEqual(self.due(at(2, 5), at(1, 5)), "sync")
        self.assertEqual(self.due(at(4, 12), at(1, 5)), "sync")  # the computer was off
        self.assertEqual(self.due(at(2, 5), at(1, 5), automatic_sync=False), "check")

    def test_failed_sync_is_retried_after_an_hour(self):
        self.assertIsNone(self.due(at(2, 5, 20), at(1, 5), at(2, 5), at(2, 5)))
        self.assertEqual(self.due(at(2, 6), at(1, 5), at(2, 5), at(2, 5, 50)), "sync")

    def test_queue_continues_when_the_limit_starts_again(self):
        now, last = at(2, 10, 5).timestamp(), at(2, 5).timestamp()
        self.assertEqual(jobs.due(at(2, 10, 5), self.config, last, last, now, queue=True), "sync")
        self.assertIsNone(jobs.due(at(2, 10, 5), self.config, last, now - 60, now, queue=True))
        self.assertIsNone(jobs.due(at(2, 10, 5), {**self.config, "automatic_sync": False}, last, last, now, queue=True))

    def test_checks(self):
        self.assertEqual(self.due(at(2, 8, 30), at(2, 5), last_check=at(2, 8)), "check")
        self.assertIsNone(self.due(at(2, 8, 29), at(2, 5), last_check=at(2, 8)))
        self.assertIsNone(self.due(at(2, 9), at(2, 5), last_check=at(2, 8), check_minutes=0))

    def test_next_sync(self):
        for now, last, expected in ((at(2, 4), at(1, 5), at(2, 5)), (at(2, 6), at(2, 5), at(3, 5)), (at(2, 6), at(1, 5), at(2, 6))):
            self.assertEqual(jobs.next_sync(now, self.config, last.timestamp()), expected)


class Background(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        patch = mock.patch.object(settings, "home", lambda: self.home)
        patch.start()
        self.addCleanup(patch.stop)
        settings.save_config({**settings.DEFAULTS, "secrets_dir": str(self.home), "port": 18345})
        self.jobs = jobs.Jobs()

    def connect(self, *names):
        tokens = {n: {"access": "a", "expires": 9e9, "connected": 1, "scopes": SERVICES[n].scopes} for n in names}
        (self.home / "tokens.json").write_text(json.dumps(tokens))

    def test_first_start(self):
        state = self.jobs.run("refresh")
        self.assertEqual(set(state["accounts"].values()), {"setup"})
        self.assertIsNone(state["last_sync"])
        self.assertIsNotNone(state["planned_from"])
        self.assertIn("choose", self.jobs.run("sync")["error"])

    def test_configure_and_connected_accounts(self):
        self.connect("spotify")
        state = self.jobs.run("configure", {"spotify_client_id": "a", "tidal_client_id": "b", "playlists": ["Mix"]})
        self.assertEqual(state["accounts"], {"spotify": "ready", "tidal": "disconnected", "youtube": "setup"})
        self.assertEqual({r["playlist"] for r in state["overview"]}, {"Mix"})

    def test_lost_connection_is_remembered(self):
        self.connect("spotify")
        self.jobs.run("configure", {"spotify_client_id": "a"})
        with mock.patch.object(SERVICES["spotify"], "playlists", side_effect=ReconnectNeeded("x")):
            state = self.jobs.run("playlists")
        self.assertEqual(state["accounts"]["spotify"], "disconnected")
        with mock.patch.object(SERVICES["spotify"], "playlists", return_value=[]), \
                mock.patch.object(SERVICES["spotify"], "connect"):
            state = self.jobs.run("connect", "spotify")
        self.assertEqual((state["accounts"]["spotify"], state["error"]), ("ready", None))

    def test_disconnect_deletes_what_is_known_about_the_service(self):
        self.connect("spotify", "tidal")
        self.jobs.run("configure", {"spotify_client_id": "a", "tidal_client_id": "b", "playlists": ["Mix"]})
        song = {"id": "1", "title": "T", "artists": ["A"], "duration": 1, "isrc": None, "added": None, "channel": None}
        storage = jobs.open_storage()
        for name in ("spotify", "tidal"):
            storage.save_contents("Mix", name, "P", "m", [song])
            storage.set_member("Mix", storage.new_group("Mix"), name, song)
            storage.save_search(name, "q", [song])
            storage.log("Mix", name, "added", "you", song)
        storage.close()
        state = self.jobs.run("disconnect", "spotify")
        self.assertEqual((state["signed_in"], state["accounts"]["spotify"]), (["tidal"], "disconnected"))
        self.assertEqual({e["service"] for e in state["events"]}, {"tidal"})
        self.assertEqual({r["service"]: r["count"] for r in state["overview"]}, {"spotify": 0, "tidal": 1, "youtube": 0})
        storage = jobs.open_storage()
        self.assertIsNone(storage.cached_search("spotify", "q"))
        self.assertIsNotNone(storage.cached_search("tidal", "q"))
        storage.db.execute("update events set at='2020-01-01 00:00:00'")
        storage.db.execute("update searches set at=1")
        storage.forget_old()
        self.assertEqual([storage.db.execute(f"select count(*) from {t}").fetchone()[0] for t in ("events", "searches")], [0, 0])
        storage.close()

    def test_extend_a_playlist_to_another_service(self):
        self.connect("spotify", "tidal", "youtube")
        self.jobs.run("configure", {"playlists": ["Other", {"name": "Mix", "services": ["spotify", "tidal"]}]})
        youtube, made = SERVICES["youtube"], []
        listing = lambda self: [{"id": "P", "name": n, "count": 0, "marker": "1"} for n in made]
        with mock.patch.object(youtube, "playlists", listing), \
                mock.patch.object(youtube, "create", lambda self, name: made.append(name) or "P"):
            for _ in range(2):  # the second time the playlist is already there
                state = self.jobs.run("add_service", "Mix", "youtube")
                self.assertEqual((state["error"], made, state["config"]["playlists"]), (None, ["Mix"], ["Other", "Mix"]))
        with mock.patch.object(youtube, "playlists", side_effect=SyncError("no internet")):
            self.jobs.run("configure", {"playlists": [{"name": "Mix", "services": ["spotify", "tidal"]}]})
            state = self.jobs.run("add_service", "Mix", "youtube")
        self.assertEqual((state["error"], state["config"]["playlists"]),
                         ("no internet", [{"name": "Mix", "services": ["spotify", "tidal"]}]))

    def test_google_client_file(self):
        downloads = self.home / "Downloads"
        downloads.mkdir()
        (downloads / "client_secret_1.json").write_text('{"web": {}}')
        self.assertIsNone(settings.find_google_client(downloads))
        good = downloads / "client_secret_2.json"
        good.write_text('{"installed": {"client_id": "id", "client_secret": "s"}}')
        self.assertEqual(settings.find_google_client(downloads), good)
        self.assertEqual(self.jobs.run("google_file", good)["accounts"]["youtube"], "disconnected")
        with self.assertRaises(SyncError):
            settings.install_google_client(settings.load_config(), downloads / "client_secret_1.json")

    def test_copy_from_another_copy(self):
        self.jobs.run("configure", {"country": "RO"})
        new = self.home / "new"
        with mock.patch.object(settings, "home", lambda: new):
            settings.copy_from(self.home)
            self.assertEqual(settings.load_config()["country"], "RO")
            self.assertTrue((new / "data" / "sync.db").exists())
            for folder in (self.home, self.home / "nothing"):  # never overwrites; needs settings to copy
                with self.assertRaises(SyncError):
                    settings.copy_from(folder)

    def test_packaged_app_keeps_its_data_in_a_personal_folder(self):
        with mock.patch.object(settings.sys, "frozen", True, create=True), \
                mock.patch.object(settings.sys, "platform", "win32"), mock.patch.dict("os.environ", {"APPDATA": "C:/Roaming"}):
            self.assertEqual(HOME(), Path("C:/Roaming/SyncMyTunes"))
            self.assertEqual(settings.start_command()[1:], ["--hidden"])

    @unittest.skipUnless(settings.sys.platform == "win32", "Windows only")
    def test_switched_off_in_task_manager(self):
        import winreg
        for value, off in ((b"\x03" + bytes(11), True), (b"\x02" + bytes(11), False), (b"", False)):
            with mock.patch.object(winreg, "OpenKey"), mock.patch.object(winreg, "QueryValueEx", return_value=(value, 3)):
                self.assertEqual(settings.disabled_in_task_manager(), off)
                self.assertEqual(settings.starts_with_computer(), not off)

    def test_only_one_run_at_a_time(self):
        with jobs.single_run(settings.load_config()):
            self.assertIn("already running", self.jobs.run("check")["error"])


if __name__ == "__main__":
    unittest.main()
