"""The window, drawn off screen with made-up data."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QPushButton
except ImportError:
    raise unittest.SkipTest("PySide6 is not installed")

from syncmytunes import desktop, settings
from syncmytunes.theme import Switch


def track(n, channel=None):
    return {"id": f"t{n}", "title": f"Song <b>{n}</b>", "artists": [] if channel else [f"Band {n}"], "duration": 200,
            "isrc": None, "added": None, "channel": channel}


def state(**changes):
    rows = [{"playlist": "New music", "service": s, "count": 6, "checked": time.time(), "waiting": w, "unsure": 0,
             "missing": 0, "other": 0, "removed": 0, "paused_until": None} for s, w in zip(desktop.NAMES, (0, 0, 120))]
    events = [{"at": "2026-05-01 10:00:00", "playlist": "New music", "service": "tidal", "kind": k, "who": w,
               "track": track(n)} for n, (k, w) in enumerate([("added", "you"), ("added", "app"), ("removed", "you")])]
    return {"job": "refresh", "error": None, "changes": [], "added": 0, "problems": 0,
            "config": {**settings.DEFAULTS, "playlists": ["New music"]}, "accounts": dict.fromkeys(desktop.NAMES, "ready"), "signed_in": desktop.NAMES,
            "overview": rows, "events": events, "searches": 3, "units": 40, "queue": False, "requests": {"spotify": 41, "tidal": 1}, "paused": {}, "last_sync": time.time(), "last_try": None, "last_folders": time.time(), "imports": [], "planned_from": time.time(),
            "last_check": time.time(), "next_sync": time.time() + 9999,
            "pending": [{"id": 7, "playlist": "New music", "service": "youtube", "track": track(1, "Someone"),
                         "reasons": "unofficial channel", "yours": track(1), "yours_service": "spotify"}],
            "removals": [{"group": 4, "playlist": "New music", "gone": {"tidal": track(2)}, "left": {"spotify": track(2)}}],
            "remote_playlists": {"spotify": {"New music": 6, "Only here": 3, "Both": 2}, "tidal": {"new music ": 6, "Both": None},
                                 "youtube": {"New music": 6}}, **changes}


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(settings, "home", lambda: Path(folder.name))
        patch.start()
        self.addCleanup(patch.stop)
        self.window = desktop.Window(tray=False)
        self.addCleanup(self.window.stop)
        self.sent = []
        self.window.request.disconnect()
        self.window.request.connect(lambda job, args: self.sent.append((job, *args)))
        self.window.show()

    def give(self, job="refresh", **changes):
        self.window.start(job)
        self.window.done(state(job=job, **changes))
        self.sent.clear()

    def click(self, page, text):
        found = [b for b in self.window.pages[page][0].findChildren(QPushButton) if b.text() == text and not b.isHidden()]
        self.assertTrue(found, f"no button {text}")
        found[0].click()

    def test_every_state_can_be_shown(self):
        for changes in ({}, {"pending": [], "removals": [], "events": [], "remote_playlists": None},
                        {"accounts": dict.fromkeys(desktop.NAMES, "setup"), "overview": [], "last_sync": None},
                        {"accounts": dict.fromkeys(desktop.NAMES, "disconnected")}):
            self.give(**changes)
            for page in self.window.pages:
                self.window.open_page(page)
                self.qt.processEvents()

    def test_home_buttons(self):
        self.give()
        self.window.sync_button.click()
        self.assertEqual(self.sent, [("sync",)])
        self.assertFalse(self.window.sync_button.isEnabled())
        self.window.done(state(job="sync", added=2))
        self.assertIn("2 songs added", self.window.progress.text())

    def test_buttons_belong_to_the_page(self):
        folder = {"id": 3, "name": "Local", "source": "C:/Music", "folder": True, "done": 1, "watch": 1, "scanned": None,
                  "problem": None, "total": 3, "waiting": 0, "chosen": 1, "added": 1, "gone": 0, "unsure": 0, "missing": 0}
        self.give(imports=[folder])
        w = self.window
        shown = {}
        for page in w.pages:
            w.open_page(page)
            shown[page] = [not b.isHidden() for b in (w.check_button, w.sync_button, w.scan_button)]
        streaming, local, none = [True, True, False], [False, False, True], [False] * 3
        self.assertEqual(shown, {"Home": streaming, "Playlists": streaming, "To review": streaming, "Local music": local,
                                 "Activity": none, "Accounts": none, "Settings": none})
        w.open_page("Playlists")
        w.sync_button.click()
        self.assertEqual(self.sent, [("sync",)])
        w.done(state(job="sync", imports=[folder]))
        w.open_page("Home")
        w.sync_button.click()
        self.assertEqual(self.sent[-1], ("folders",))
        w.done(state(job="folders", published=0, imports=[folder]))
        self.assertEqual(self.sent[-1], ("sync",))

    def test_folders_are_scanned_on_their_own_schedule(self):
        folder = {"id": 3, "name": "Local", "source": "C:/Music", "folder": True, "done": 1, "watch": 1, "scanned": None,
                  "problem": None, "total": 3, "waiting": 0, "chosen": 1, "added": 1, "gone": 0, "unsure": 0, "missing": 0}
        hour_ago, now = time.time() - 3600, time.time()
        for last, watch, config, expected in ((hour_ago, 1, {}, [("folders",)]), (now, 1, {}, []), (hour_ago, 0, {}, []),
                                              (hour_ago, 1, {"folder_minutes": 0}, [])):
            changed = state(last_folders=last, imports=[{**folder, "watch": watch}])
            changed["config"].update(config, automatic_sync=False)
            self.give(**{k: changed[k] for k in ("last_folders", "imports", "config")})
            self.window.tick()
            self.assertEqual(self.sent, expected)
            if self.sent:
                self.window.done({**changed, "published": 0})

    def test_home_uses_a_wide_window(self):
        self.give()
        home = self.window.pages["Home"][0]
        for width, side_by_side in ((900, False), (1600, True)):
            self.window.resize(width, 700)
            self.qt.processEvents()
            left, right = home.body.geometry(), home.side.geometry()
            self.assertEqual(right.left() > left.right(), side_by_side)
            self.assertGreater(right.right(), home.width() - 60)

    def test_review(self):
        self.give()
        self.click("To review", "Add this one")
        self.assertEqual(self.sent, [("approve", 7)])
        self.window.done(state(job="approve"))
        self.sent.clear()
        with mock.patch.object(QMessageBox, "warning", return_value=QMessageBox.Cancel):
            self.click("To review", "Remove from Spotify too")
        self.assertEqual(self.sent, [])
        with mock.patch.object(QMessageBox, "warning", return_value=QMessageBox.Yes):
            self.click("To review", "Remove from Spotify too")
        self.assertEqual(self.sent, [("remove", 4)])

    def test_playlists(self):
        self.give()
        page = self.window.pages["Playlists"][0]
        self.assertEqual(page.names, ["New music", "Both", "Only here"])
        boxes = [page.table.cellWidget(y, 4).findChild(Switch) for y in range(3)]
        self.assertEqual([(b.isChecked(), b.isEnabled()) for b in boxes], [(True, True), (False, True), (False, False)])
        boxes[1].click()
        self.assertEqual(self.sent[0], ("configure", {"playlists": ["New music", {"name": "Both", "services": ["spotify", "tidal"]}]}))
        self.window.done(state(job="configure"))
        page.open("New music")
        self.window.done(state(job="songs", songs=[(track(1), {"spotify": "here", "tidal": "here", "youtube": "waiting"})]))
        self.assertEqual(page.song_table.rowCount(), 1)
        self.assertEqual(page.song_table.item(0, 1).text(), "Band 1 - Song <b>1</b>")
        page.filter.setCurrentText("Not found")
        self.assertEqual(page.song_table.rowCount(), 0)
        page.filter.setCurrentText("All songs")
        page.song_search.setText("band 1")
        self.assertEqual(page.song_table.rowCount(), 1)

    def wait(self, condition):
        end = time.time() + 5
        while not condition() and time.time() < end:
            self.qt.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def test_listen(self):
        self.give()
        page = self.window.pages["Playlists"][0]
        page.open("New music")
        self.window.done(state(job="songs", songs=[(track(1), {"spotify": "removed", "tidal": "here", "youtube": "waiting"})]))
        with mock.patch.object(desktop.listen, "open_song") as opened:
            page.play(0)
        opened.assert_called_once_with("tidal", "t1")
        opened = mock.Mock(return_value=True)
        with mock.patch.object(desktop.listen.QDesktopServices, "openUrl", opened):
            for installed, expected in ((True, "spotify:track:x"), (False, "https://open.spotify.com/track/x")):
                with mock.patch.object(desktop.listen, "app_installed", return_value=installed):
                    desktop.listen.open_song("spotify", "x")
                self.assertEqual(opened.call_args[0][0].toString(), expected)
            self.assertFalse(desktop.listen.open_file("C:/nothing.mp3"))

    def test_disconnect_asks_first(self):
        self.give()
        with mock.patch.object(desktop.webbrowser, "open") as opened:
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
                self.click("Accounts", "Disconnect")
            self.assertEqual((self.sent, opened.called), ([], False))
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                self.click("Accounts", "Disconnect")
        self.assertEqual(self.sent, [("disconnect", "spotify")])

    def test_import(self):
        items = [{"position": n, "song": track(n), "status": s, "service": "spotify" if n < 2 else None,
                  "match": track(n) if n < 2 else None, "reasons": "", "chosen": int(n == 0), "added": 0}
                 for n, s in enumerate(["sure", "unsure", "missing"])]
        data = {"id": 3, "name": "Local", "services": ["spotify", "tidal"], "created": {}, "done": 0, "items": items}
        listed = [{"id": 3, "name": "Local", "source": "C:/Music", "folder": True, "done": 0, "watch": 0, "scanned": None,
                   "problem": None, "total": 3, "waiting": 0, "chosen": 1, "added": 0, "gone": 0, "unsure": 1, "missing": 1}]
        self.give(imports=listed)
        page = self.window.pages["Local music"][0]
        page.open("folder")
        self.assertEqual(self.sent, [("import_open", "folder", ("spotify", "tidal"))])
        self.window.done(state(job="import_open", imports=listed, **{"import": data}))
        self.wait(lambda: len(self.sent) > 1)
        self.assertEqual(self.sent[-1], ("import_match", 3))
        self.assertFalse(page.create_button.isEnabled())
        self.window.done(state(job="import_match", imports=listed, **{"import": data}))
        self.assertTrue(page.create_button.isEnabled())
        page.clicked(2, 4)  # nothing was found: cannot be included
        page.clicked(1, 4)
        self.assertEqual(self.sent[-1], ("import_pick", 3, (1,), True))
        self.window.done(state(job="import_pick", imports=listed, **{"import": data}))
        ticks = lambda: [page.table.item(y, 4).data(Qt.CheckStateRole) for y in range(3)]
        self.assertEqual([t and Qt.CheckState(t) for t in ticks()], [Qt.Checked, Qt.Checked, None])
        page.include_all()  # all are ticked: unticks them
        self.assertEqual(self.sent[-1], ("import_pick", 3, (0, 1), False))
        self.window.done(state(job="import_pick", imports=listed))
        self.assertFalse(page.create_button.isEnabled())
        page.include_all()
        self.window.done(state(job="import_pick", imports=listed))
        self.assertTrue(page.create_button.isEnabled())
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            page.create()
        self.assertEqual(self.sent[-1][0], "import_pick")
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            page.create()
        self.assertEqual(self.sent[-1], ("import_create", 3, "Local"))
        self.window.done(state(job="import_create", created=2, imports=listed, **{"import": {**data, "done": 1}}))
        self.assertEqual(self.sent[-1], ("sync",))
        page.data["created"] = {"tidal": "abc"}
        page.set_buttons()
        with mock.patch.object(desktop.webbrowser, "open") as opened:
            self.click("Local music", "Open in Tidal")
        opened.assert_called_once_with("https://listen.tidal.com/playlist/abc")
        self.window.done(state(job="sync", imports=[{**listed[0], "done": 1}]))
        switch = next(b for b in page.start_view.findChildren(Switch) if b.text() == "Watch" and not b.isHidden())
        switch.click()
        self.assertEqual(self.sent[-1], ("import_watch", 3, True))
        self.window.done(state(job="import_watch", imports=[{**listed[0], "done": 1, "watch": 1}]))
        self.assertEqual(self.sent[-1], ("folders",))
        self.window.done(state(job="folders", published=2, imports=listed))
        self.assertEqual(self.sent[-1], ("sync",))

    def test_open_list_shows_every_option(self):
        self.give()
        self.window.open_page("Playlists")
        box = self.window.pages["Playlists"][0].which
        box.showPopup()
        self.qt.processEvents()
        view = box.view()
        last = view.visualRect(box.model().index(box.count() - 1, 0))
        self.assertTrue(view.viewport().rect().contains(last))
        box.hidePopup()

    def test_tray_menu_closes(self):
        menu = QMenu()
        menu.addAction("One")
        guard = desktop.MenuGuard(menu)
        inside = QPoint(105, 105)
        for steps, open_after in (([(True, inside, True)], True), ([(True, QPoint(700, 500), False)], False),
                                  ([(False, inside, False)], True), ([(False, inside, True), (False, inside, False)], False)):
            menu.popup(QPoint(100, 100))
            guard.was_in_front = False
            for step in steps:
                guard.judge(*step)
            self.assertEqual(menu.isVisible(), open_after)
            menu.close()

    def test_start_with_computer_explains_a_refusal(self):
        self.give()
        page = self.window.pages["Settings"][0]
        for change, blocked, text in ((None, True, "Task Manager"), (PermissionError(5, "x"), False, "antivirus"), (None, False, "")):
            self.window.notice("")
            with mock.patch.object(settings, "set_start_with_computer", side_effect=change), \
                    mock.patch.object(settings, "disabled_in_task_manager", return_value=blocked), \
                    mock.patch.object(settings, "starts_with_computer", return_value=not text):
                page.save_login(True)
            self.assertIn(text, self.window.progress.text())
            self.assertEqual(page.login.isChecked(), not text)
            self.assertEqual(bool(self.window.progress.text()), bool(text))

    def test_switch_on_a_service_without_the_playlist(self):
        config = {**settings.DEFAULTS, "playlists": [{"name": "Local", "services": ["spotify", "tidal"]}]}
        row = state()["overview"][0]
        shown = dict(config=config, overview=[{**row, "playlist": "Local", "service": s, "count": 16} for s in ("spotify", "tidal")],
                     remote_playlists={"spotify": {"Local": 16}, "tidal": {"Local": 16}, "youtube": {}})
        self.give(**shown)
        page = self.window.pages["Playlists"][0]
        page.open("Local")
        self.window.done(state(job="songs", songs=[], **shown))
        self.sent.clear()
        find = lambda: next(b for b in page.song_view.findChildren(Switch) if b.text() == "YouTube" and not b.isHidden())
        self.assertEqual((find().isEnabled(), find().isChecked()), (True, False))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as asked:
            find().click()
        self.assertIn("16 songs", asked.call_args[0][2])
        self.assertEqual((self.sent, find().isChecked()), ([], False))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            find().click()
        self.assertEqual(self.sent, [("add_service", "Local", "youtube")])
        self.window.done(state(job="add_service", **shown))
        self.assertEqual(self.sent[-1], ("sync",))
        self.window.done(state(job="sync", **shown, accounts={"spotify": "ready", "tidal": "ready", "youtube": "setup"}))
        self.assertFalse(find().isEnabled())

    def test_country(self):
        self.give()
        page = self.window.pages["Settings"][0]
        for typed, expected in (("ro", "RO"), ("1x", None)):
            page.country.setText(typed)
            page.country.editingFinished.emit()
            if expected:
                self.assertEqual((self.sent[-1][0], self.sent[-1][1]["country"]), ("configure", expected))
                self.sent.clear()
            else:
                self.assertEqual(page.country.text(), "US")

    def test_client_id_is_checked_then_signs_in(self):
        self.give(accounts={"spotify": "setup", "tidal": "ready", "youtube": "ready"})
        page = self.window.pages["Accounts"][0]
        field = next(f for f in page.findChildren(desktop.QLineEdit) if not f.isHidden())
        field.setText("not an id!")
        self.click("Accounts", "Save and sign in")
        self.assertEqual(self.sent, [])
        field.setText("a" * 32)
        self.click("Accounts", "Save and sign in")
        self.assertEqual(self.sent, [("configure", {"spotify_client_id": "a" * 32})])
        self.window.done(state(job="configure"))
        self.assertEqual(self.sent[-1], ("connect", "spotify"))

    def test_error_is_shown_and_stops_what_follows(self):
        self.give()
        self.window.start("google_file", then_connect="youtube")
        self.window.done(state(job="google_file", error="no file"))
        self.assertEqual(self.window.progress.text(), "No file")
        self.assertEqual(self.sent, [("google_file",)])


if __name__ == "__main__":
    unittest.main()
