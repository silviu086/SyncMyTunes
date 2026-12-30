"""The desktop app: a window and an icon in the system tray (menu bar on macOS)."""
import sys
import threading
import time
import traceback
import webbrowser
from datetime import datetime

from PySide6.QtCore import QLocale, QObject, Qt, QThread, QTime, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QColor, QCursor, QGuiApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLineEdit, QMainWindow, QMenu,
    QMessageBox, QProgressBar, QScrollArea, QStackedWidget, QSystemTrayIcon, QTableWidget, QTableWidgetItem, QTimeEdit,
    QVBoxLayout, QWidget)

from . import __version__, jobs, preview, settings, theme
from .engine import format_duration, playlist_settings
from .services import SERVICES, SyncError
from .theme import (
    Combo, Switch, Tile, app_icon, button, clear, colours, column, group, icon, label, restyle, row, service_tile)

NAMES = list(SERVICES)
LABELS = {name: service.label for name, service in SERVICES.items()}
LINKS = {"spotify": "https://open.spotify.com/track/", "tidal": "https://tidal.com/track/",
         "youtube": "https://www.youtube.com/watch?v="}
PLAYLIST_LINKS = {"spotify": "https://open.spotify.com/playlist/", "tidal": "https://listen.tidal.com/playlist/",
                  "youtube": "https://www.youtube.com/playlist?list="}
REDIRECT = "http://127.0.0.1:{port}/callback"
SONG_STATES = {"waiting": "Waiting", "unsure": "To review", "missing": "Not found", "long": "Skipped: DJ set",
               "failed": "Refused", "removed": "Removed by you", "kept": "Removed by you"}
ACCOUNT_STATES = {"ready": ("Connected", "good"), "setup": ("Not set up", "warn"),
                  "disconnected": ("Sign in needed", "bad")}


# ---------------------------------------------------------------- texts

def song(track):
    """'Artist - Title', without the length"""
    if track["channel"] is not None or not track["artists"]:
        return track["title"]
    return f"{', '.join(track['artists'])} - {track['title']}"


def day_name(moment):
    days = (moment.date() - datetime.now().date()).days
    return {0: "Today", 1: "Tomorrow", -1: "Yesterday"}.get(days, moment.strftime("%d %B %Y"))


def when(stamp):
    if not stamp:
        return "never"
    moment = datetime.fromtimestamp(stamp)
    return f"{day_name(moment).lower() if abs((moment.date() - datetime.now().date()).days) < 2 else moment.strftime('%d %b')} at {moment:%H:%M}"


def count(number, one, many=None):
    return f"{number} {one if number == 1 else many or one + 's'}"


# ---------------------------------------------------------------- tables

def table(headers, stretch=0, height=34):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.verticalHeader().hide()
    widget.verticalHeader().setDefaultSectionSize(height)
    widget.setShowGrid(False)
    widget.setAlternatingRowColors(True)
    widget.setEditTriggers(QTableWidget.NoEditTriggers)
    widget.setSelectionBehavior(QTableWidget.SelectRows)
    widget.setSelectionMode(QTableWidget.SingleSelection)
    widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    header = widget.horizontalHeader()
    header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    header.setHighlightSections(False)
    header.setMinimumSectionSize(34)
    for x in range(len(headers)):
        header.setSectionResizeMode(x, QHeaderView.Stretch if x == stretch else QHeaderView.ResizeToContents)
    return widget


def fix_width(widget, x, width):
    widget.horizontalHeader().setSectionResizeMode(x, QHeaderView.Fixed)
    widget.setColumnWidth(x, width)


def fill_table(widget, rows):
    """rows: lists of text; a cell may also be (text, colour name, tooltip)"""
    widget.setUpdatesEnabled(False)
    widget.setRowCount(len(rows))
    for y, cells in enumerate(rows):
        for x, cell in enumerate(cells):
            text, colour, tip = cell if isinstance(cell, tuple) else (cell, None, cell)
            item = QTableWidgetItem(text)
            item.setToolTip(tip)
            item.setData(Qt.AccessibleTextRole, tip)
            if colour:
                item.setForeground(QColor(colours[colour]))
            widget.setItem(y, x, item)
    widget.setUpdatesEnabled(True)


def mark_rows(player, widget, tracks):
    """Shows play or stop in the first column of a table of songs"""
    for y, track in enumerate(tracks):
        item, on = widget.item(y, 0), player.playing(track)
        if item and item.data(Qt.UserRole) != on:
            item.setData(Qt.UserRole, on)
            item.setIcon(icon("stop" if on else "play", "accent", 16))
            item.setToolTip("Stop the preview" if on else "Play a preview")
            item.setData(Qt.AccessibleTextRole, item.toolTip())


# ---------------------------------------------------------------- background work

class Worker(QObject):
    finished = Signal(object)
    message = Signal(str)

    def __init__(self):
        super().__init__()
        self.jobs = jobs.Jobs(self.message.emit)

    @Slot(str, object)
    def run(self, job, args):
        try:
            result = self.jobs.run(job, *args)
        except Exception:  # keep the app alive and show what happened
            traceback.print_exc()
            result = {"job": job, "error": traceback.format_exc(limit=1).strip().splitlines()[-1], "failed": True}
        self.finished.emit(result)


class PreviewBar(QFrame):
    """The strip at the bottom that plays 30 seconds of a song"""
    loaded = Signal(int, object, object)  # request number, {"path", "link"} or None, error text
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("player")
        self.player, self.track, self.link, self.number, self.started = preview.Player(), None, None, 0, None
        self.title, self.note = label("", "strong"), label("", "small")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, preview.LENGTH * 10)
        self.progress.setFixedWidth(180)
        self.open_link = button("Open in Deezer", lambda: webbrowser.open(self.link), "link")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 8, 20, 8)
        self.stop_button = button("", self.stop, "round", "Stop the preview", "stop")
        self.stop_button.setFixedSize(28, 28)
        layout.addLayout(row(self.stop_button, column(self.title, self.note), self.progress, self.open_link))
        self.clock = QTimer(self)
        self.clock.setInterval(100)
        self.clock.timeout.connect(self.tick)
        self.loaded.connect(self.ready)
        self.hide()

    def playing(self, track):
        return self.track is not None and self.track["id"] == track["id"]

    def toggle(self, track):
        if self.playing(track):
            return self.stop()
        self.stop()
        self.number += 1
        self.track = track
        self.title.setText(song(track))
        self.note.setText("Loading the preview...")
        self.progress.setValue(0)
        self.open_link.hide()
        self.show()
        self.changed.emit()
        threading.Thread(target=self.fetch, args=(self.number, track), daemon=True).start()

    def fetch(self, number, track):
        try:
            found = preview.find(track)
            self.loaded.emit(number, found and {"path": preview.download(found["url"]), "link": found["link"]}, None)
        except Exception as error:  # a preview is never worth a crash
            self.loaded.emit(number, None, str(error))

    def ready(self, number, found, error):
        if number != self.number or self.track is None:  # the user has moved on
            if found:
                preview.remove(found["path"])
            return
        if not found:
            return self.fail(error or "There is no preview for this song.")
        try:
            self.player.play(found["path"])
        except SyncError as problem:
            return self.fail(str(problem))
        self.link, self.started = found["link"], time.monotonic()
        self.note.setText("30 second preview from Deezer")
        self.open_link.setVisible(bool(self.link))
        self.clock.start()

    def fail(self, text):
        self.player.stop()
        self.track = None
        self.note.setText(text[0].upper() + text[1:])
        self.changed.emit()

    def tick(self):
        passed = time.monotonic() - self.started
        self.progress.setValue(int(passed * 10))
        if passed >= preview.LENGTH:
            self.stop()

    def stop(self):
        self.clock.stop()
        self.player.stop()
        self.track = None
        self.hide()
        self.changed.emit()


# ---------------------------------------------------------------- pages

class Page(QWidget):
    title = subtitle = ""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setObjectName("page")
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(24, 18, 24, 18)
        self.outer.setSpacing(12)
        if self.subtitle:
            self.outer.addWidget(label(self.subtitle, "soft", True))
        self.build()

    def scroll(self):
        """A scrolling column that follows the width of the window"""
        area, inside = QScrollArea(), QWidget()
        inside.setObjectName("scroll")
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(inside)
        layout = QVBoxLayout(inside)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignTop)
        self.outer.addWidget(area, 1)
        return layout

    @staticmethod
    def section(layout, text):
        if layout.count():
            layout.addSpacing(10)
        layout.addWidget(label(text, "heading"))

    def build(self):
        pass

    def show_state(self, state):
        pass


class HomePage(Page):
    title = "Home"
    TWO_COLUMNS = 960  # page width from which the recent changes sit beside the rest

    def build(self):
        body = self.scroll()
        self.top = QVBoxLayout()
        body.addLayout(self.top)
        body.addSpacing(10)
        self.columns = QBoxLayout(QBoxLayout.TopToBottom)
        self.columns.setSpacing(18)
        body.addLayout(self.columns)
        self.body, self.side = QVBoxLayout(), QVBoxLayout()
        for part, stretch in ((self.body, 3), (self.side, 2)):
            part.setSpacing(8)
            part.setAlignment(Qt.AlignTop)
            self.columns.addLayout(part, stretch)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.columns.setDirection(QBoxLayout.LeftToRight if self.width() >= self.TWO_COLUMNS else QBoxLayout.TopToBottom)

    def show_state(self, state):
        headline, detail, status = self.app.summary()
        for part in (self.top, self.body, self.side):
            clear(part)
        glyph, colour = {"good": ("check", "#1F9D55"), "warn": ("alert", "#D98200"), "bad": ("alert", "#D93025")}[status]
        self.top.addLayout(row(Tile(colour, glyph=glyph, size=46),
                                column(label(headline, "big"), label(detail, "soft", True)), spacing=14))
        self.section(self.body, "Accounts")
        rows = []
        for name in NAMES:
            mine = [r for r in state["overview"] if r["service"] == name]
            text, kind = ACCOUNT_STATES[state["accounts"][name]]
            paused = next((r["paused_until"] for r in mine if r["paused_until"]), None)
            if kind == "good" and paused:
                text, kind = f"Limit reached, continues {when(paused)}", "warn"
            waiting = sum(r["waiting"] for r in mine)
            detail = f"{count(sum(r['count'] for r in mine), 'song')} in synced playlists"
            detail += f", {waiting} waiting" if waiting else ""
            items = [service_tile(name), column(label(LABELS[name], "strong"), label(detail, "small"), spacing=0),
                     label(text, kind)]
            if state["accounts"][name] != "ready":
                items.append(button("Set up" if state["accounts"][name] == "setup" else "Sign in",
                                    lambda: self.app.open_page("Accounts")))
            rows.append(row(*items))
        self.body.addWidget(group(*rows, padding=9))
        self.section(self.body, "Music on this computer")
        folders = [i for i in state["imports"] if i["watch"]]
        unsure = sum(i["unsure"] for i in folders)
        if folders:
            text = f"{count(len(folders), 'watched folder')}, {sum(i['added'] for i in folders)} songs in playlists"
            broken = [i["name"] for i in folders if i["problem"]]
            note = f"Not available: {', '.join(broken)}" if broken else \
                f"Last scan {when(max(i['scanned'] or 0 for i in folders))}" + (f", {unsure} not sure" if unsure else "")
        else:
            text, note = "No watched folders", "Make a playlist from a folder and keep it up to date"
        self.body.addWidget(group(row(Tile("#5B6B7F", glyph="Local music"), column(label(text, "strong"), label(note, "small"), spacing=0),
                                      None, button("Open", lambda: self.app.open_page("Local music")))))
        self.section(self.body, "Copying to YouTube")
        self.body.addWidget(youtube_limit(state))
        self.section(self.side, "Recent changes")
        if state["events"]:
            self.side.addWidget(group(*(event_row(e, day=True) for e in state["events"][:10]), padding=7))
        else:
            self.side.addWidget(group(label("Songs you add or remove will show up here.", "soft")))


def youtube_limit(state):
    """What is left of today's YouTube searches and, above all, when they are used"""
    per_day = state["config"]["youtube_searches_per_day"]
    left = max(0, per_day - state["searches"])
    bar = QProgressBar()
    bar.setTextVisible(False)
    bar.setRange(0, per_day)
    bar.setValue(min(per_day, state["searches"]))
    bar.setAccessibleName("YouTube searches used today")
    rows = [column(row(label(f"{count(left, 'search', 'searches')} left today" if left else
                             "No searches left today, it continues tomorrow", "strong"), None,
                       label(f"{state['searches']} of {per_day} used", "small")), bar, spacing=8)]
    waiting = sum(r["waiting"] for r in state["overview"] if r["service"] == "youtube")
    if waiting:
        days = -(-waiting // max(1, per_day - 10))
        rows.append(column(
            label(f"{count(waiting, 'song')} in the queue, about {count(days, 'day')}", "strong"),
            label("The queue continues by itself every day when the limit starts again. New songs always go first.",
                  "small", True)))
    rows.append(column(
        row(label("Spotify or Tidal \u2192 YouTube", "strong"), None, label("uses searches", "warn")),
        row(label("YouTube \u2192 Spotify and Tidal", "strong"), None, label("uses none", "good")),
        label("Tip: add new music on YouTube first and it reaches the others without this limit. "
              "Matching then goes by title, so a few more songs may need your review.", "small", True), spacing=5))
    return group(*rows)


def event_row(event, day=False):
    added = event["kind"] == "added"
    moment = datetime.fromisoformat(event["at"])
    place = f"{LABELS[event['service']]}, {event['playlist']}"
    where = {"you": f"You {event['kind']} it on {place}", "folder": f"From this computer to {place}"}.get(
        event["who"], f"Sync {event['kind']} it on {place}")
    return row(Tile("#1F9D55" if added else "#8E8E93", glyph="plus" if added else "minus", size=20),
               column(label(song(event["track"]), wrap=True), label(where, "small"), spacing=0),
               label(f"{day_name(moment)}, {moment:%H:%M}" if day else f"{moment:%H:%M}", "small"))


class PlaylistsPage(Page):
    title = "Playlists"

    def build(self):
        self.names, self.state, self.current, self.songs, self.shown = [], None, None, [], []
        self.list_view, self.song_view = QWidget(), QWidget()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.list_view)
        self.stack.addWidget(self.song_view)
        self.outer.addWidget(self.stack, 1)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(260)
        self.search.addAction(icon("search", "soft"), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(lambda: self.show_list())
        self.which = Combo()
        self.which.addItems(["All playlists", "Synced", "Not synced"])
        self.which.currentIndexChanged.connect(lambda: self.show_list())
        self.table = table(["Playlist", *LABELS.values(), "Sync", ""])
        fix_width(self.table, len(NAMES) + 1, 58)
        fix_width(self.table, len(NAMES) + 2, 70)
        self.table.cellDoubleClicked.connect(lambda y, x: self.open(self.names[y]))
        self.empty = label("", "soft", True)
        layout = QVBoxLayout(self.list_view)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addLayout(row(self.search, self.which, None, button("Refresh list", lambda: self.app.start("playlists"))))
        layout.addWidget(self.table, 1)
        layout.addWidget(self.empty)

        self.song_title = label("", "title")
        self.toggle = Switch("Sync")
        self.toggle.clicked.connect(lambda: self.switch(self.current))
        self.fill = button("Copy everything", self.copy_all, tip="Copies the whole playlist, not only the first songs")
        self.song_search = QLineEdit()
        self.song_search.setPlaceholderText("Search songs")
        self.song_search.setClearButtonEnabled(True)
        self.song_search.setMaximumWidth(220)
        self.song_search.addAction(icon("search", "soft"), QLineEdit.LeadingPosition)
        self.song_search.textChanged.connect(lambda: self.show_songs())
        self.filter = Combo()
        self.filter.addItems(["All songs", "Waiting", "To review", "Not found", "Removed by you"])
        self.filter.currentIndexChanged.connect(lambda: self.show_songs())
        self.services_row = QHBoxLayout()
        self.services_row.setSpacing(16)
        self.song_table = table(["", "Song", "Length", *LABELS.values()], 1)
        fix_width(self.song_table, 0, 38)
        self.song_table.cellClicked.connect(lambda y, x: self.play(y) if x == 0 else None)
        self.song_table.cellActivated.connect(lambda y, x: self.play(y))
        self.song_note = label("", "small")
        back = button("", self.back, "round", "Back to all playlists", "back")
        back.setFixedSize(28, 28)
        layout = QVBoxLayout(self.song_view)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addLayout(row(back, self.song_title, None, self.fill, self.toggle))
        layout.addLayout(row(self.song_search, self.filter, None, self.services_row))
        layout.addWidget(self.song_table, 1)
        layout.addWidget(self.song_note)
        self.app.player.changed.connect(self.mark_playing)

    @staticmethod
    def key(name):
        return name.strip().casefold()

    def synced(self):
        return {self.key(n): (n, s) for n, s in playlist_settings(self.state["config"]).items()} if self.state else {}

    def everywhere(self):
        """{key: (name, {service: count})} from the services and from memory"""
        found = {}
        for service, playlists in (self.state["remote_playlists"] or {}).items():
            for name, size in playlists.items():
                found.setdefault(self.key(name), (name, {}))[1][service] = size
        for r in self.state["overview"]:
            if r["checked"]:
                found.setdefault(self.key(r["playlist"]), (r["playlist"], {}))[1].setdefault(r["service"], r["count"])
        for key, (name, _) in self.synced().items():
            found.setdefault(key, (name, {}))
        return found

    def show_state(self, state):
        self.state = state
        self.show_list()
        if state["job"] == "songs" and not state["error"]:
            self.songs = state["songs"]
        if self.current:
            self.show_detail()

    def show_list(self):
        if not self.state:
            return
        found, synced = self.everywhere(), self.synced()
        wanted, which = self.key(self.search.text()), self.which.currentIndex()
        keys = sorted((k for k in found if wanted in k and (which == 0 or (k in synced) == (which == 1))),
                      key=lambda k: (k not in synced, k))
        self.names = [found[k][0] for k in keys]
        rows = []
        for key in keys:
            counts = found[key][1]
            rows.append([found[key][0].strip() or "(no name)",
                         *(("\u2013", "soft", "Not on this service") if s not in counts else str(counts[s] or 0)
                           for s in NAMES), "", ""])
        fill_table(self.table, rows)
        for y, key in enumerate(keys):
            name, counts = found[key]
            box = Switch()
            box.setChecked(key in synced)
            box.setAccessibleName(f"Sync {name}")
            box.setEnabled(key in synced or len(counts) > 1)
            box.setToolTip("Keep this playlist the same on every service that has it" if box.isEnabled() else
                           "Create a playlist with this name on another service first")
            box.clicked.connect(lambda _, n=name: self.switch(n))
            holder = QWidget()
            inner = QHBoxLayout(holder)
            inner.setContentsMargins(6, 0, 0, 0)
            inner.addWidget(box)
            self.table.setCellWidget(y, len(NAMES) + 1, holder)
            self.table.setCellWidget(y, len(NAMES) + 2, button("Open", lambda n=name: self.open(n), "link"))
        loaded = self.state["remote_playlists"] is not None
        self.empty.setVisible(not rows or not loaded)
        self.empty.setText("No playlist matches." if not rows and loaded else
                           "Press Refresh list to load every playlist from your accounts." if not loaded else "")

    def save(self, chosen):
        """chosen: {name: [services]}"""
        entries = [n if len(s) == len(NAMES) else {"name": n, "services": s} for n, s in chosen.items()]
        self.app.start("configure", {"playlists": entries})

    def switch(self, name):
        chosen, key = playlist_settings(self.state["config"]), self.key(name)
        synced = self.synced()
        if key in synced:
            del chosen[synced[key][0]]
        else:
            chosen[name] = [s for s in NAMES if s in self.everywhere()[key][1]]
        self.save(chosen)

    def open(self, name):
        self.current, self.songs = name, None
        self.song_search.clear()
        self.filter.setCurrentIndex(0)
        self.stack.setCurrentWidget(self.song_view)
        self.show_detail()
        self.app.start("songs", name)

    def back(self):
        self.current = None
        self.stack.setCurrentWidget(self.list_view)

    def show_detail(self):
        synced = self.synced().get(self.key(self.current))
        found = self.everywhere().get(self.key(self.current), (self.current, {}))[1]
        self.song_title.setText(self.current.strip() or "(no name)")
        self.toggle.setChecked(bool(synced))
        self.toggle.setEnabled(bool(synced) or len(found) > 1)
        rows = [r for r in self.state["overview"] if synced and r["playlist"] == synced[0]]
        self.fill.setVisible(sum(r["waiting"] for r in rows) > 0)
        clear(self.services_row)
        if synced:
            for service in NAMES:
                box = Switch(LABELS[service])
                box.setChecked(service in synced[1])
                box.setEnabled(service in found or service in synced[1])
                box.clicked.connect(lambda on, s=service: self.switch_service(s, on))
                self.services_row.addWidget(box)
        self.show_songs()

    def switch_service(self, service, on):
        name, services = self.synced()[self.key(self.current)]
        services = [s for s in NAMES if (s in services or s == service) and (s != service or on)]
        if len(services) < 2:
            QMessageBox.information(self, settings.APP_NAME, "A playlist needs at least two services to stay in sync.")
            return self.show_detail()
        self.save({**playlist_settings(self.state["config"]), name: services})

    def copy_all(self):
        name = self.synced()[self.key(self.current)][0]
        rows = [r for r in self.state["overview"] if r["playlist"] == name and r["waiting"]]
        text = "\n".join(f"{LABELS[r['service']]}: {count(r['waiting'], 'song')}" for r in rows)
        if QMessageBox.question(self, settings.APP_NAME, f"Copy every song of {name}?\n\n{text}\n\nThis continues in "
                                "the following days when a service reaches its daily limit.") == QMessageBox.Yes:
            self.app.start("fill", name, then="sync")

    def show_songs(self):
        rows, wanted, text, self.shown = [], self.filter.currentText(), self.key(self.song_search.text()), []
        for track, states in self.songs or []:
            cells = []
            for service in NAMES:
                state = states.get(service)
                if state is None:
                    cells.append(("\u2013", "soft", "Not on this service"))
                elif state == "here":
                    cells.append(("\u2713", "good", "In the playlist"))
                else:
                    name = SONG_STATES.get(state, state)
                    cells.append((name, "warn", name))
            if (wanted == "All songs" or wanted in [c[0] for c in cells]) and text in self.key(song(track)):
                self.shown.append(track)
                rows.append(["", song(track), (format_duration(track["duration"]), "soft", ""), *cells])
        fill_table(self.song_table, rows)
        self.mark_playing()
        self.song_note.setText("Loading songs..." if self.songs is None else
                               f"{count(len(rows), 'song')}. Press play for a 30 second preview.")

    def play(self, y):
        self.app.player.toggle(self.shown[y])

    def mark_playing(self):
        mark_rows(self.app.player, self.song_table, self.shown)


class ImportPage(Page):
    title = "Local music"
    LOCAL = "Your files are only read here. They are never changed or uploaded."
    RESULTS = {"sure": ("Found", "good"), "unsure": ("Not sure", "warn"), "missing": ("Not found", "soft"),
               "waiting": ("Waiting", "soft")}

    def build(self):
        self.data, self.state, self.shown, self.linked = None, None, [], {}
        self.setAcceptDrops(True)
        self.stack = QStackedWidget()
        self.start_view, self.result_view = QWidget(), QWidget()
        self.stack.addWidget(self.start_view)
        self.stack.addWidget(self.result_view)
        self.outer.addWidget(self.stack, 1)

        area = QVBoxLayout(self.start_view)
        area.setContentsMargins(0, 0, 0, 0)
        outer, self.outer = self.outer, area
        layout = self.scroll()
        self.outer = outer
        layout.addWidget(label("Playlists made from the music on this computer. " + self.LOCAL, "soft", True))
        self.recent = QVBoxLayout()
        self.recent.setSpacing(8)
        layout.addLayout(self.recent)
        self.section(layout, "New playlist from a folder or a playlist file")
        self.targets = {}
        rows = []
        for name, note in (("spotify", "Songs are looked up here first: it is the fastest"),
                           ("tidal", "Also used for songs that Spotify does not have"),
                           ("youtube", "Uses one search for each song, about 80 a day")):
            box = Switch()
            box.setAccessibleName(LABELS[name])
            box.setChecked(name != "youtube")
            box.clicked.connect(lambda: self.set_buttons())
            self.targets[name] = box
            rows.append(row(service_tile(name), column(label(LABELS[name], "strong"), label(note, "small"), spacing=0), box))
        layout.addWidget(group(*rows, padding=9))
        self.folder_button = button("Choose folder", self.choose_folder, "main")
        self.file_button = button("Choose playlist file", self.choose_file)
        layout.addSpacing(6)
        layout.addLayout(row(self.folder_button, self.file_button, label("or drop it here", "small"), None))

        self.name = QLineEdit()
        self.name.setAccessibleName("Playlist name")
        self.name.setMinimumWidth(240)
        self.name.textChanged.connect(lambda: self.set_buttons())
        self.create_button = button("Create playlist", self.create, "main")
        self.continue_button = button("Continue", self.match)
        self.filter = Combo()
        self.filter.addItems(["All songs", *(text for text, _ in self.RESULTS.values()), "Left out"])
        self.filter.currentIndexChanged.connect(lambda: self.show_items())
        self.summary = label("", "soft")
        self.table = table(["", "Your song", "Found", "Result", "Include"], 1)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        fix_width(self.table, 0, 38)
        fix_width(self.table, 4, 76)
        self.table.cellClicked.connect(self.clicked)
        self.table.cellActivated.connect(self.clicked)
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.sectionClicked.connect(lambda x: self.include_all() if x == 4 else None)
        self.table.horizontalHeaderItem(4).setToolTip("Click to tick or untick every song in the list below")
        back = button("", self.back, "round", "Back to Local music", "back")
        back.setFixedSize(28, 28)
        layout = QVBoxLayout(self.result_view)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addLayout(row(back, self.name, None, self.continue_button, self.create_button))
        self.links = QHBoxLayout()
        layout.addLayout(row(self.filter, self.summary, None, self.links))
        layout.addWidget(self.table, 1)
        layout.addWidget(label("Tick the songs you want, or click Include to tick the whole list. Nothing is created "
                               "until you press Create playlist.", "small", True))
        self.app.player.changed.connect(self.mark_playing)

    # --- choosing
    def chosen(self):
        return [n for n, box in self.targets.items() if box.isChecked() and box.isEnabled()]

    def choose_folder(self):
        self.open(QFileDialog.getExistingDirectory(self, "Choose a folder with music"))

    def choose_file(self):
        self.open(QFileDialog.getOpenFileName(self, "Choose a playlist file", "", "Playlists (*.m3u8 *.m3u)")[0])

    def open(self, path):
        if path:
            self.app.start("import_open", path, tuple(self.chosen()))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and self.folder_button.isEnabled() and self.stack.currentWidget() is self.start_view:
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.open(paths[0])

    def watch(self, number, on):
        self.app.start("import_watch", number, bool(on))
        if on:
            self.app.start("folders", then_sync=True)

    # --- the current import
    def match(self):
        self.app.start("import_match", self.data["id"])

    def back(self):
        self.data = None
        self.stack.setCurrentWidget(self.start_view)

    def left(self):
        """Chosen songs that are not in the playlist yet"""
        return sum(bool(i["chosen"] and i["match"] and not i["added"]) for i in self.data["items"])

    def create(self):
        if self.data["done"]:
            return self.app.start("import_publish", self.data["id"], then="sync")
        name, services = self.name.text().strip(), [LABELS[s] for s in self.data["services"]]
        number = sum(i["chosen"] for i in self.data["items"])
        if QMessageBox.question(self, settings.APP_NAME, f"Create {name} on {', '.join(services)} with "
                                f"{count(number, 'song')}?") == QMessageBox.Yes:
            self.app.start("import_create", self.data["id"], name, then="sync")

    def clicked(self, y, x):
        item = self.shown[y]
        if x == 0:
            self.app.player.toggle(item["match"] or item["song"])
        elif x == 4 and item["match"] and not item["added"]:
            self.include([item], not item["chosen"])

    def include_all(self):
        """Ticks every listed song, or unticks them when all are ticked already"""
        items = [i for i in self.shown if i["match"] and not i["added"]]
        if items:
            self.include(items, not all(i["chosen"] for i in items))

    def include(self, items, on):
        for item in items:
            item["chosen"] = int(on)
        self.show_ticks()
        self.set_buttons()
        self.app.start("import_pick", self.data["id"], tuple(i["position"] for i in items), on)

    def show_state(self, state):
        self.state = state
        for name, box in self.targets.items():
            box.setEnabled(state["accounts"][name] == "ready")
        clear(self.recent)
        if state["imports"]:
            rows = []
            for item in state["imports"]:
                number = item["id"]
                if item["problem"]:
                    text, kind = item["problem"][0].upper() + item["problem"][1:], "bad"
                elif not item["done"]:
                    text, kind = (f"{item['waiting']} still to look up" if item["waiting"] else "Ready to create"), "warn"
                else:
                    text, kind = f"{item['added']} of {count(item['total'], 'song')} in the playlist", "small"
                    text += f", {item['unsure']} not sure" if item["unsure"] else ""
                    text += f", {item['missing']} not found" if item["missing"] else ""
                    text += f", {item['gone']} no longer in the folder" if item["gone"] else ""
                    text += f". Last scan {when(item['scanned'])}" if item["watch"] and item["scanned"] else ""
                source = item["source"].replace("\\\\?\\", "")
                place = label(source if len(source) < 70 else "..." + source[-67:], "small")
                place.setToolTip(source)
                items = [Tile("#5B6B7F", glyph="Local music"),
                         column(label(item["name"], "strong"), place, label(text, kind, True), spacing=0)]
                if item["done"] and item["folder"]:
                    box = Switch("Watch")
                    box.setToolTip("Look for new files in this folder and add them to the playlist")
                    box.setAccessibleName(f"Watch {item['name']}")
                    box.setChecked(bool(item["watch"]))
                    box.clicked.connect(lambda on, n=number: self.watch(n, on))
                    items.append(box)
                items += [button("Open", lambda n=number: self.app.start("import_show", n)),
                          button("Forget", lambda n=number: self.app.start("import_forget", n), "link",
                                 "Takes it off this list. The playlist and your files stay as they are.")]
                rows.append(row(*items))
            self.section(self.recent, "Your folders and files")
            self.recent.addWidget(group(*rows, padding=9))
        if state.get("import"):
            fresh = not self.data or self.data["id"] != state["import"]["id"]
            self.data = state["import"]
            if fresh:
                self.name.setText(self.data["name"])
                self.filter.setCurrentIndex(0)
            self.stack.setCurrentWidget(self.result_view)
            self.show_items()
            if state["job"] == "import_open" and not state["error"]:
                QTimer.singleShot(0, self.match)
        self.set_buttons()

    def set_buttons(self):
        busy = str(self.app.busy).startswith("import_") and self.app.busy != "import_pick"
        able = not busy and bool({"spotify", "tidal"} & set(self.chosen()))
        self.folder_button.setEnabled(able)
        self.file_button.setEnabled(able)
        if self.data:
            waiting = any(i["status"] == "waiting" for i in self.data["items"])
            self.continue_button.setVisible(waiting and not busy)
            self.name.setEnabled(not self.data["done"] and not self.data["created"])
            left = self.left()
            if self.data["created"] != self.linked:
                self.linked = dict(self.data["created"])
                clear(self.links)
                for service, number in self.linked.items():
                    self.links.addWidget(button(f"Open in {LABELS[service]}", lambda u=PLAYLIST_LINKS[service] + number:
                                                webbrowser.open(u), "link"))
            self.create_button.setText(f"Add {count(left, 'song')}" if self.data["done"] and left else
                                       "Created" if self.data["done"] else "Create playlist")
            self.create_button.setEnabled(not busy and left > 0 and bool(self.name.text().strip())
                                          and (bool(self.data["done"]) or not waiting))

    def show_items(self):
        if not self.data:
            return
        wanted, rows, self.shown = self.filter.currentText(), [], []
        for item in self.data["items"]:
            text, colour = self.RESULTS[item["status"]]
            if wanted not in ("All songs", text) and not (wanted == "Left out" and item["match"] and not item["chosen"]):
                continue
            match = item["match"]
            self.shown.append(item)
            tip = f"{text}: {item['reasons']}" if item["reasons"] else text
            rows.append(["", song(item["song"]), song(match) if match else ("\u2013", "soft", "Nothing found"),
                         (f"{text}, {LABELS[item['service']]}" if match else text, colour, tip), ""])
        fill_table(self.table, rows)
        self.mark_playing()
        self.show_ticks()

    def show_ticks(self):
        for y, item in enumerate(self.shown):
            if not item["match"]:
                continue
            cell, on = self.table.item(y, 4), bool(item["chosen"] or item["added"])
            cell.setCheckState(Qt.Checked if on else Qt.Unchecked)
            cell.setFlags(Qt.ItemIsSelectable | (Qt.NoItemFlags if item["added"] else Qt.ItemIsEnabled))
            tip = "Already in the playlist" if item["added"] else "Included" if on else "Left out"
            cell.setToolTip(tip)
            cell.setData(Qt.AccessibleTextRole, tip)
        items = self.data["items"]
        number = lambda status: sum(i["status"] == status for i in items)
        self.summary.setText(f"{sum(i['chosen'] for i in items)} of {len(items)} included. {number('unsure')} not sure, "
                             f"{number('missing')} not found" + (f", {number('waiting')} waiting" if number("waiting") else ""))

    def mark_playing(self):
        mark_rows(self.app.player, self.table, [i["match"] or i["song"] for i in self.shown])


class ReviewPage(Page):
    title = "To review"
    subtitle = "The app is not sure about these, so nothing happens until you answer."

    def build(self):
        self.body = self.scroll()

    def track_row(self, caption, track, service=None):
        detail = f"{caption}, {format_duration(track['duration'])}"
        detail += f", from {track['channel']}" if track["channel"] else ""
        play = button("", lambda: self.app.player.toggle(track), "round", "Play a preview", "play")
        play.setFixedSize(28, 28)
        items = [play, column(label(song(track), wrap=True), label(detail, "small"), spacing=0)]
        if service:
            items.append(button(f"Open in {LABELS[service]}", lambda: webbrowser.open(LINKS[service] + track["id"]), "link"))
        return row(*items)

    def show_state(self, state):
        clear(self.body)
        pending, removals = state["pending"], state["removals"]
        if not pending and not removals:
            self.body.addWidget(group(row(Tile("#1F9D55", glyph="check"), column(
                label("Nothing to review", "strong"),
                label("Uncertain matches and songs you removed from one place appear here.", "small", True), spacing=0))))
        if pending:
            self.section(self.body, f"Is it the same song? ({len(pending)})")
        for item in pending[:100]:
            service = item["service"]
            self.body.addWidget(group(
                self.track_row("Yours", item["yours"]),
                self.track_row(f"Found on {LABELS[service]}", item["track"], service),
                row(label(f"{item['playlist']}: {item['reasons']}", "small", True),
                    button("Skip", lambda n=item["id"]: self.app.start("reject", n)),
                    button("Add this one", lambda n=item["id"]: self.app.start("approve", n), "main")), padding=9))
        if removals:
            self.section(self.body, f"You removed these from one service ({len(removals)})")
        for item in removals[:100]:
            track = next(iter(item["left"].values()))
            gone, left = (", ".join(LABELS[s] for s in item[k]) for k in ("gone", "left"))
            self.body.addWidget(group(row(
                column(label(song(track), "strong", True),
                       label(f"{item['playlist']}: removed from {gone}, still on {left}", "small", True)),
                button(f"Keep on {left}", lambda g=item["group"]: self.app.start("keep", g)),
                button(f"Remove from {left} too", lambda i=item, s=left: self.remove(i, s), "danger"))))

    def remove(self, item, left):
        track = next(iter(item["left"].values()))
        answer = QMessageBox.warning(self, settings.APP_NAME, f"Remove {song(track)} from {item['playlist']} on {left}?",
                                     QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer == QMessageBox.Yes:
            self.app.start("remove", item["group"])


class ActivityPage(Page):
    title = "Activity"

    def build(self):
        self.events = []
        self.filter = Combo()
        self.filter.addItems(["Everything", "By you", "By sync", "From this computer", "Added", "Removed"])
        self.filter.currentIndexChanged.connect(lambda: self.show_events())
        self.outer.addLayout(row(self.filter, label("The last 30 days", "soft"), None))
        self.body = self.scroll()

    def show_state(self, state):
        if state["events"] != self.events or not self.body.count():
            self.events = state["events"]
            self.show_events()

    def show_events(self):
        clear(self.body)
        keep = {"By you": ("who", "you"), "By sync": ("who", "app"), "From this computer": ("who", "folder"), "Added": ("kind", "added"),
                "Removed": ("kind", "removed")}.get(self.filter.currentText())
        days = {}
        for event in self.events:
            if not keep or event[keep[0]] == keep[1]:
                days.setdefault(event["at"][:10], []).append(event)
        for day, events in days.items():
            self.section(self.body, day_name(datetime.fromisoformat(day)))
            self.body.addWidget(group(*map(event_row, events), padding=7))
        if not days:
            self.body.addWidget(group(label("Nothing here yet.", "soft")))


class AccountsPage(Page):
    title = "Accounts"
    subtitle = "Each account uses your own free developer app, set up once. After that, signing in is one click."

    def build(self):
        self.body, self.opened = self.scroll(), set()

    def show_state(self, state):
        self.state = state
        clear(self.body)
        for name in NAMES:
            status = state["accounts"][name]
            text, kind = ACCOUNT_STATES[status]
            top = [service_tile(name), column(label(LABELS[name], "strong"), label(text, kind), spacing=0)]
            if status != "setup":
                top.append(button("Hide setup" if name in self.opened else "Show setup", lambda n=name: self.flip(n)))
                top.append(button("Sign in again" if status == "ready" else "Sign in",
                                  lambda n=name: self.app.connect(n), None if status == "ready" else "main"))
            rows = [row(*top)]
            if status == "setup" or name in self.opened:
                rows += getattr(self, name)(state["config"])
            self.body.addWidget(group(*rows))
            self.body.addSpacing(4)

    def flip(self, name):
        self.opened ^= {name}
        self.show_state(self.state)

    def step(self, number, text, *widgets):
        return row(label(f"{number}.", "soft"), label(text, wrap=True), *widgets)

    def copy(self, text):
        shown = label(text, "soft")
        shown.setTextInteractionFlags(Qt.TextSelectableByMouse)
        copier = button("Copy", lambda: (QGuiApplication.clipboard().setText(text), copier.setText("Copied")))
        return shown, copier

    def client_id(self, config, name):
        field = QLineEdit(config[f"{name}_client_id"])
        field.setPlaceholderText("Client ID")
        field.setAccessibleName(f"{LABELS[name]} Client ID")
        field.setMinimumWidth(240)

        def save():
            value = field.text().strip()
            if not value.isalnum() or not 10 <= len(value) <= 64:
                return self.app.notice("This does not look like a Client ID. Copy it again from the app's page.", "bad")
            self.app.start("configure", {f"{name}_client_id": value}, then_connect=name)
        field.returnPressed.connect(save)
        return field, button("Save and sign in", save, "main")

    def spotify(self, config):
        return [self.step(1, "Open the developer page and press Create app. Spotify Premium is needed.",
                          button("Open Spotify page", lambda: webbrowser.open("https://developer.spotify.com/dashboard"))),
                self.step(2, "App name", *self.copy(settings.APP_NAME)),
                self.step(3, "Redirect URI", *self.copy(REDIRECT.format(port=config["port"]))),
                self.step(4, "Tick Web API, accept the terms and save."),
                self.step(5, "Paste the Client ID, never the Client Secret.", *self.client_id(config, "spotify"))]

    def tidal(self, config):
        return [self.step(1, "Open the developer page, sign in and create an app.",
                          button("Open Tidal page", lambda: webbrowser.open("https://developer.tidal.com/dashboard"))),
                self.step(2, "Redirect URI", *self.copy(REDIRECT.format(port=config["port"]))),
                self.step(3, "Choose the scopes playlists.read, playlists.write and search.read, then save."),
                self.step(4, "Paste the Client ID, never the Client Secret.", *self.client_id(config, "tidal"))]

    def youtube(self, config):
        def link(text, address):
            return button(text, lambda: webbrowser.open("https://console.cloud.google.com/" + address))

        def choose():
            path, _ = QFileDialog.getOpenFileName(self, "Google client file", "", "JSON (*.json)")
            if path:
                self.app.start("google_file", path, then_connect="youtube")
        return [self.step(1, "Create a project, with the Google account that has your playlists.",
                          link("New project", "projectcreate")),
                self.step(2, "Turn on YouTube Data API v3.", link("Open API page", "apis/library/youtube.googleapis.com")),
                self.step(3, "Set up the consent screen: External, then add your own address under Test users.",
                          link("Open audience page", "auth/audience")),
                self.step(4, "Create a client of type Desktop app and download its JSON file.",
                          link("Create client", "auth/clients/create")),
                self.step(5, "The app can find the downloaded file by itself.", button("Choose file", choose),
                          button("Find it and sign in", lambda: self.app.start("google_file", then_connect="youtube"), "main"))]


class SettingsPage(Page):
    title = "Settings"

    def build(self):
        body = self.scroll()
        self.automatic, self.login = Switch(), Switch()
        self.automatic.setAccessibleName("Sync once a day")
        self.login.setAccessibleName("Start with the computer")
        self.time = QTimeEdit()
        self.time.setButtonSymbols(QTimeEdit.NoButtons)
        self.time.setDisplayFormat("HH:mm")
        self.time.setAccessibleName("Time of the daily sync")
        self.automatic.clicked.connect(self.save)
        self.time.editingFinished.connect(self.save)
        self.check, self.folders = Combo(), Combo()
        self.check.setAccessibleName("How often to look for changes on the services")
        self.folders.setAccessibleName("How often to scan the watched folders")
        for box in (self.check, self.folders):
            for minutes, text in ((0, "Never"), (15, "Every 15 minutes"), (30, "Every 30 minutes"), (60, "Every hour"),
                                  (180, "Every 3 hours")):
                box.addItem(text, minutes)
            box.activated.connect(self.save)
        self.login.clicked.connect(self.save_login)
        self.country = QLineEdit()
        self.country.setAccessibleName("Country, as a two letter code")
        self.country.setMaxLength(2)
        self.country.setFixedWidth(56)
        self.country.setAlignment(Qt.AlignCenter)
        self.country.editingFinished.connect(self.save)
        self.limits = QVBoxLayout()

        def setting(text, note, *widgets):
            return row(column(label(text), label(note, "small", True), spacing=0), *widgets)
        self.section(body, "Streaming")
        body.addWidget(group(
            setting("Sync once a day", "Copies the sure matches between the services. A missed sync runs when the computer is on again.",
                    self.automatic),
            setting("Time", "When the daily sync starts", self.time),
            setting("Look for changes", "Only tells you what you added or removed on the services. Uses almost none of the limits.", self.check),
            setting("Country", "Two letters, for example US or RO. Songs are looked up in this country's catalogue.", self.country)))
        self.section(body, "This computer")
        body.addWidget(group(setting("Scan watched folders", "Finds new files and adds the sure matches to their playlists. "
                                     "Also done before the daily sync.", self.folders), setting("Start with the computer", "Opens in the background, next to the clock", self.login)))
        self.section(body, "Service limits today")
        body.addLayout(self.limits)
        body.addWidget(label("YouTube searches are used only when songs are copied from Spotify or Tidal to YouTube. "
                             "They start again in the morning in Europe. Spotify and Tidal do not publish their limits.",
                             "small", True))
        body.addSpacing(10)
        body.addWidget(label(f"{settings.APP_NAME} {__version__}", "small"))

    def show_state(self, state):
        config = state["config"]
        self.automatic.setChecked(config["automatic_sync"])
        self.time.setEnabled(config["automatic_sync"])
        if not self.time.hasFocus():
            self.time.setTime(QTime.fromString(config["sync_time"], "HH:mm"))
        for box, minutes in ((self.check, config["check_minutes"]), (self.folders, config["folder_minutes"])):
            if box.findData(minutes) < 0:
                box.addItem(f"Every {minutes} minutes", minutes)
            box.setCurrentIndex(box.findData(minutes))
        if not self.country.hasFocus():
            self.country.setText(config["country"])
        self.login.setChecked(settings.starts_with_computer())
        clear(self.limits)
        rows = []
        for name in NAMES:
            until = state["paused"].get(name)
            if name == "youtube":
                text = (f"{state['searches']} of {config['youtube_searches_per_day']} searches, "
                        f"{state['units']} of {config['youtube_units_per_day']} units")
            else:
                text = f"{count(state['requests'].get(name, 0), 'request')}, no published limit"
            rows.append(row(service_tile(name, 22), label(LABELS[name]), None,
                            label(f"Paused until {when(until)}" if until else text, "warn" if until else "soft")))
        self.limits.addWidget(group(*rows, padding=8))
        self.saved = self.values()

    def values(self):
        code = self.country.text().strip().upper()
        if not (len(code) == 2 and code.isascii() and code.isalpha()):
            code = self.app.state["config"]["country"]
            self.country.setText(code)
        return {"country": code, "automatic_sync": self.automatic.isChecked(), "sync_time": self.time.time().toString("HH:mm"),
                "check_minutes": self.check.currentData(), "folder_minutes": self.folders.currentData()}

    def save(self, *_):
        if self.values() != self.saved:
            self.saved = self.values()
            self.app.start("configure", self.saved)

    def save_login(self, on):
        try:
            settings.set_start_with_computer(on)
        except OSError as error:
            self.app.notice(f"Could not change this: {error}", "bad")
        self.login.setChecked(settings.starts_with_computer())


class MenuGuard(QObject):
    """Opens the tray menu on Windows and makes sure that it closes again.

    Windows only tells a menu about clicks elsewhere when its program is in the
    foreground, which is not always granted. So the mouse is watched while it is open.
    """

    def __init__(self, menu):
        super().__init__(menu)
        self.menu, self.was_in_front = menu, False
        self.clock = QTimer(self)
        self.clock.setInterval(40)
        self.clock.timeout.connect(self.look)
        menu.aboutToHide.connect(self.clock.stop)

    def open(self):
        import ctypes
        self.menu.popup(QCursor.pos())
        ctypes.windll.user32.SetForegroundWindow(int(self.menu.winId()))
        self.was_in_front = False
        self.clock.start()

    def look(self):
        import ctypes
        user32, owner = ctypes.windll.user32, ctypes.c_ulong()
        pressed = any(user32.GetAsyncKeyState(key) & 0x8000 for key in (1, 2, 4))  # left, right, middle button
        user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(owner))
        self.judge(pressed, QCursor.pos(), owner.value == QApplication.applicationPid())

    def judge(self, pressed, position, in_front):
        """Closes the menu after a click outside it or when another program came to the front"""
        left = self.was_in_front and not in_front
        self.was_in_front |= in_front
        if left or (pressed and not self.menu.geometry().contains(position)):
            self.menu.close()


# ---------------------------------------------------------------- the window

class Window(QMainWindow):
    request = Signal(str, object)
    JOBS = {"sync": "Syncing...", "check": "Looking for changes...", "connect": "Waiting for you in the browser...",
            "playlists": "Loading your playlists...", "songs": "Loading songs...", "remove": "Removing...",
            "approve": "Adding...", "import_open": "Reading your files...", "import_match": "Looking up songs...",
            "import_create": "Creating the playlist...", "folders": "Scanning your folders...",
            "import_publish": "Adding songs..."}

    def __init__(self, tray=True):
        super().__init__()
        self.state, self.queue, self.busy, self.follow, self.quitting = None, [], None, [], False
        self.sync_after = set()
        self.setWindowTitle(settings.APP_NAME)
        self.setWindowIcon(app_icon())
        self.setMinimumSize(860, 560)
        self.resize(1040, 700)
        hints = QGuiApplication.styleHints()
        theme.set_dark(hints.colorScheme() == Qt.ColorScheme.Dark)
        QApplication.instance().setStyleSheet(theme.style())
        self.player = PreviewBar()
        self.build()
        self.build_tray(tray)
        hints.colorSchemeChanged.connect(lambda: self.apply_style())
        self.open_page("Home")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()

        self.thread = QThread()
        self.worker = Worker()
        self.worker.moveToThread(self.thread)
        self.request.connect(self.worker.run)
        self.worker.finished.connect(self.done)
        self.worker.message.connect(self.heard)
        self.thread.start()
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.tick)
        self.clock.start(60_000)

    def build(self):
        side = QFrame()
        side.setObjectName("side")
        side.setFixedWidth(196)
        menu = QVBoxLayout(side)
        menu.setContentsMargins(10, 16, 10, 12)
        menu.setSpacing(2)
        brand = label("", None)
        brand.setPixmap(app_icon().pixmap(22, 22))
        menu.addLayout(row(brand, label(settings.APP_NAME, "brand"), None, spacing=8))
        menu.addSpacing(12)
        self.stack, self.pages, self.links = QStackedWidget(), {}, QButtonGroup(self)
        captions = {PlaylistsPage: "Streaming", ImportPage: "This computer", ActivityPage: "App"}
        for kind in (HomePage, PlaylistsPage, ReviewPage, ImportPage, ActivityPage, AccountsPage, SettingsPage):
            page, name = kind(self), kind.title
            if kind in captions:
                menu.addSpacing(10)
                caption = label(captions[kind], "caption")
                caption.setContentsMargins(9, 0, 0, 2)
                menu.addWidget(caption)
            self.stack.addWidget(page)
            link = button(name, lambda n=name: self.open_page(n), "nav")
            link.setIcon(icon(name, "accent"))
            link.setCheckable(True)
            link.setFocusPolicy(Qt.TabFocus)  # the focus ring is only for the keyboard
            self.links.addButton(link)
            menu.addWidget(link)
            self.pages[name] = page, link
        self.badge = label("", "badge")
        self.badge.setFixedHeight(18)
        self.badge.setAlignment(Qt.AlignCenter)
        holder = QHBoxLayout(self.pages["To review"][1])
        holder.setContentsMargins(0, 0, 8, 0)
        holder.addStretch(1)
        holder.addWidget(self.badge)
        self.badge.hide()
        menu.addStretch(1)

        self.page_title, self.progress = label("", "title"), label("", "soft")
        self.cancel = button("Cancel", self.cancel_sign_in)
        self.check_button = button("Check", lambda: self.start("check"),
                                   tip="Shows what you added or removed. It does not search or add anything.")
        self.sync_button = button(" Sync now", self.sync_now, "main", glyph="sync")
        self.scan_button = button(" Scan folders", lambda: self.start("folders", then_sync=True), "main", glyph="sync",
                                  tip="Looks for new music in the folders you watch and adds it to their playlists")
        toolbar = QFrame()
        toolbar.setObjectName("toolbar")
        inside = QHBoxLayout(toolbar)
        inside.setContentsMargins(24, 10, 24, 10)
        self.progress.setMinimumWidth(10)
        self.progress.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        inside.addWidget(self.page_title)
        inside.addWidget(self.progress, 1)
        inside.addLayout(row(self.cancel, self.check_button, self.sync_button, self.scan_button, spacing=8))
        self.cancel.hide()

        content = QWidget()
        content.setObjectName("page")
        right = QVBoxLayout(content)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right.addWidget(toolbar)
        right.addWidget(self.stack, 1)
        right.addWidget(self.player)
        center = QWidget()
        layout = QHBoxLayout(center)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(side)
        layout.addWidget(content, 1)
        self.setCentralWidget(center)

    def build_tray(self, wanted):
        self.tray = None
        if not wanted or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon("busy"), self)
        self.tray_menu = QMenu()
        self.tray_status = QAction("Starting...", self.tray_menu)
        self.tray_status.setEnabled(False)
        self.tray_menu.addAction(self.tray_status)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Open SyncMyTunes", self.bring_up)
        self.tray_sync = self.tray_menu.addAction("Sync now", lambda: self.sync_now(everything=True))
        self.tray_menu.addAction("Check for changes", lambda: self.start("check"))
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Quit", self.quit)
        if sys.platform == "win32":
            self.menu_guard = MenuGuard(self.tray_menu)
        else:
            self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.tray_clicked)
        self.tray.messageClicked.connect(self.bring_up)
        self.tray.show()

    def tray_clicked(self, why):
        if why == QSystemTrayIcon.Context and sys.platform == "win32":
            self.menu_guard.open()
        elif why in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) and sys.platform != "darwin":
            self.bring_up()

    # --- looks
    def apply_style(self):
        theme.set_dark(QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark)
        QApplication.instance().setStyleSheet(theme.style())
        for name, (_, link) in self.pages.items():
            link.setIcon(icon(name, "accent"))
        for each in (self.sync_button, self.scan_button):
            each.setIcon(icon("sync", "on_accent", 16))
        if self.state:
            self.show_state()

    def open_page(self, name):
        page, link = self.pages[name]
        self.stack.setCurrentWidget(page)
        self.page_title.setText(name)
        link.setChecked(True)
        # The buttons above belong to the page: everything on Home, streaming or folders on their own pages.
        streaming = name in ("Home", "Playlists", "To review")
        self.check_button.setVisible(streaming)
        self.sync_button.setVisible(streaming)
        self.scan_button.setVisible(name == "Local music")
        self.sync_button.setToolTip("Scans your folders and syncs your playlists" if name == "Home" else
                                    "Syncs your playlists between the services")
        if name == "Playlists" and self.state and self.state["remote_playlists"] is None \
                and "ready" in self.state["accounts"].values():
            self.start("playlists")

    def notice(self, text, kind="soft"):
        self.progress.setText(text)
        self.progress.setToolTip(text)
        restyle(self.progress, kind)
        self.cancel.setVisible(self.busy in ("connect", "import_match", "folders"))
        self.cancel.setText("Cancel" if self.busy == "connect" else "Stop")

    # --- jobs
    def start(self, job, *args, then=None, then_connect=None, then_sync=False):
        """Runs a job in the background; jobs wait for one another.

        then_sync: sync afterwards, but only when the job added something from this computer
        """
        self.sync_after |= {job} if then_sync else set()
        follow = [("connect", (then_connect,))] if then_connect else [(then, ())] if then else []
        if (job, args) not in [(j, a) for j, a, _ in self.queue] and (job != self.busy or args):
            self.queue.append((job, args, follow))
        self.next()

    def watching(self):
        return bool(self.state) and any(i["watch"] for i in self.state["imports"])

    def sync_now(self, everything=None):
        """On Home and in the tray: folders and playlists. On the streaming pages: only playlists."""
        if everything is None:
            everything = self.page_title.text() == "Home"
        if everything and self.watching():
            self.start("folders")
        self.start("sync")

    def connect(self, name):
        self.start("connect", name)

    def next(self):
        if self.busy or not self.queue:
            return
        self.busy, args, self.follow = self.queue.pop(0)
        if self.busy in self.JOBS:
            self.notice(self.JOBS[self.busy])
        self.set_buttons()
        self.show_tray()
        self.request.emit(self.busy, args)

    def cancel_sign_in(self):
        self.worker.jobs.cancel.set()

    def heard(self, line):
        line = line.strip()
        if line and self.busy in ("sync", "import_match", "folders"):
            self.progress.setText(line.splitlines()[0][:80])

    def done(self, result):
        job, self.busy = self.busy, None
        before = self.state
        if not result.get("failed"):
            self.state = result
            self.show_state()
        if result["error"]:
            self.notice(result["error"][0].upper() + result["error"][1:], "bad")
            follow = []
        else:
            follow = self.follow
            self.notice(self.outcome(job, result), "bad" if result.get("problems") else "soft")
        if job in self.sync_after:
            self.sync_after.discard(job)
            follow = [*follow, *([("sync", ())] if result.get("published") else [])]
        self.queue[:0] = [(j, a, []) for j, a in follow]
        self.tell(job, result, before)
        self.set_buttons()
        self.show_tray()
        self.next()

    def outcome(self, job, result):
        if job == "sync":
            text = f"Sync finished: {count(result['added'], 'song')} added."
            return text + (" Some services had problems; see Accounts." if result["problems"] else "")
        if job == "check":
            return f"{count(len(result['changes']), 'change')} since the last check."
        if job == "import_match":
            return "Stopped. Press Continue to look up the rest." if result.get("stopped") else "All songs were looked up."
        if job in ("folders", "import_publish"):
            return f"{count(result['published'], 'song')} added from this computer."
        if job == "import_create":
            return (f"Playlist created with {count(result['created'], 'song')}. "
                    "If a service does not show it yet, reopen that app.")
        return {"connect": "Connected.", "remove": "Removed.", "approve": "Added."}.get(job, "")

    def tell(self, job, result, before):
        """A tray notification, only when something needs to be known and the window is hidden"""
        if not self.tray or self.isVisible() or result.get("failed"):
            return
        lines = []
        added = [c for c in result["changes"] if c[2] == "added"]
        removed = [c for c in result["changes"] if c[2] == "removed"]
        for items, verb in ((added, "new"), (removed, "removed")):
            if items:
                lines.append(f"{count(len(items), 'song')} {verb} in {', '.join(sorted({c[0] for c in items}))}")
        if job == "folders" and result.get("published"):
            lines.append(f"{count(result['published'], 'song')} added from this computer")
        if job == "sync" and result["added"]:
            lines.append(f"{count(result['added'], 'song')} added")
        if before and len(result["pending"]) > len(before["pending"]):
            lines.append(f"{count(len(result['pending']), 'song')} to review")
        for name in NAMES:
            if before and result["accounts"][name] == "disconnected" and before["accounts"][name] == "ready":
                lines.append(f"{LABELS[name]} needs you to sign in again")
        if lines:
            self.tray.showMessage(settings.APP_NAME, "\n".join(lines), app_icon())

    def tick(self):
        if self.state and not self.busy and "ready" in self.state["accounts"].values():
            job = jobs.due(datetime.now(), self.state["config"], self.state["planned_from"], self.state["last_try"],
                           self.state["last_check"], self.state["queue"])
            scan = jobs.folders_due(datetime.now(), self.state["config"], self.state["last_folders"])
            if self.watching() and (scan or job == "sync"):
                self.start("folders", then_sync=job != "sync" and self.state["config"]["automatic_sync"])
            if job and playlist_settings(self.state["config"]):
                self.start(job)

    # --- state
    def summary(self):
        """(headline, detail, status)"""
        state = self.state
        broken = [LABELS[n] for n in NAMES if state["accounts"][n] == "disconnected"]
        ready = [n for n in NAMES if state["accounts"][n] == "ready"]
        planned = f"Last sync {when(state['last_sync'])}." if state["last_sync"] else "Not synced from this app yet."
        planned += f" Next one {when(state['next_sync'])}." if state["config"]["automatic_sync"] else ""
        if broken:
            return f"{', '.join(broken)}: sign in needed", "Open Accounts and press Sign in.", "bad"
        if len(ready) < 2:
            return "Welcome to SyncMyTunes", "Connect at least two accounts to begin.", "warn"
        if not state["config"]["playlists"]:
            return "Choose your playlists", "Open Playlists and switch on the ones to keep the same everywhere.", "warn"
        review = len(state["pending"])
        if review:
            return f"{count(review, 'song')} to review", planned, "warn"
        waiting = sum(r["waiting"] for r in state["overview"])
        if waiting:
            return f"{count(waiting, 'copy', 'copies')} waiting", planned, "good"
        return "Everything is in sync", planned, "good"

    def show_state(self):
        for page, _ in self.pages.values():
            page.show_state(self.state)
        review = len(self.state["pending"]) + len(self.state["removals"])
        self.badge.setText(str(review))
        self.badge.setVisible(review > 0)
        self.pages["To review"][1].setAccessibleName(f"To review, {review}" if review else "To review")
        self.set_buttons()

    def set_buttons(self):
        free = self.busy not in ("sync", "check") and bool(self.state and self.state["config"]["playlists"])
        self.sync_button.setEnabled(free)
        self.check_button.setEnabled(free)
        self.scan_button.setEnabled(self.watching() and self.busy != "folders")
        self.pages["Local music"][0].set_buttons()
        if self.tray:
            self.tray_sync.setEnabled(free)

    def show_tray(self):
        if not self.tray:
            return
        if self.busy in ("sync", "check"):
            text, status = self.JOBS[self.busy], "busy"
        elif self.state:
            text, _, status = self.summary()
        else:
            text, status = "Starting...", "busy"
        self.tray.setIcon(app_icon(status))
        self.tray.setToolTip(f"{settings.APP_NAME}: {text}")
        self.tray_status.setText(text)

    # --- window
    def bring_up(self):
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        self.player.stop()
        if self.tray and not self.quitting:
            event.ignore()
            self.hide()
            if not getattr(self, "told", False):
                self.told = True
                self.tray.showMessage(settings.APP_NAME, "Still running here. Use Quit in this menu to stop it.", app_icon())
        else:
            self.stop()
            event.accept()

    def stop(self):
        self.player.stop()
        self.clock.stop()
        self.cancel_sign_in()
        self.thread.quit()
        self.thread.wait(60_000)

    def quit(self):
        self.quitting = True
        if self.tray:
            self.tray.hide()
        self.stop()
        QApplication.quit()


def main():
    hidden = "--hidden" in sys.argv
    if sys.platform == "win32":
        import ctypes  # gives the app its own icon in the taskbar
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SyncMyTunes.App")
    app = QApplication(sys.argv)
    app.setApplicationName(settings.APP_NAME)
    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)

    channel = "SyncMyTunes-window"
    running = QLocalSocket()
    running.connectToServer(channel)
    if running.waitForConnected(500):  # already open: show that window instead
        running.write(b"show")
        running.waitForBytesWritten(500)
        return 0
    QLocalServer.removeServer(channel)
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    server.listen(channel)

    if "--copy-from" in sys.argv[:-1]:  # used once, when moving from another copy of the app
        try:
            settings.copy_from(sys.argv[sys.argv.index("--copy-from") + 1])
        except (SyncError, OSError) as error:
            QMessageBox.warning(None, settings.APP_NAME, str(error))
    territory = QLocale.territoryToCode(QLocale.system().territory())
    settings.set_default_country(territory)
    window = Window()
    server.newConnection.connect(lambda: (server.nextPendingConnection(), window.bring_up()))
    if not window.tray:
        app.setQuitOnLastWindowClosed(True)
    if not hidden or not window.tray:
        window.show()
    window.start("refresh")
    QTimer.singleShot(3000, window.tick)
    return app.exec()
