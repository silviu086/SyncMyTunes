"""Short song previews: 30 seconds from Deezer's public catalogue, no account needed.

Only the song asked for is looked up, by ISRC or by artist and title.
"""
import os
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

from .matching import SURE, choose, search_text
from .services import CERTIFICATES, SyncError, make_track, request

API = "https://api.deezer.com"
LENGTH = 30  # seconds
MAX_BYTES = 3_000_000


def _get(path):
    status, data = request(API + path, attempts=2)
    if status != 200 or not isinstance(data, dict) or data.get("error"):
        return {}
    return data


def find(track):
    """{"url", "link"} of the same song's preview, or None"""
    if track["isrc"]:
        found = _get("/track/isrc:" + urllib.parse.quote(track["isrc"], safe=""))
        if found.get("preview"):
            return {"url": found["preview"], "link": found.get("link")}
    results = [r for r in _get("/search?limit=10&q=" + urllib.parse.quote(search_text(track))).get("data") or []
               if r.get("preview")]
    candidates = [make_track(r["id"], r["title"], [r["artist"]["name"]], r.get("duration")) for r in results]
    best = choose(track, candidates)
    if best["verdict"] != SURE:
        return None
    match = next(r for r in results if r["id"] == best["track"]["id"])
    return {"url": match["preview"], "link": match.get("link")}


def download(url):
    """Saves the preview in a temporary file and returns its path"""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or not host.endswith((".dzcdn.net", ".deezer.com")):
        raise SyncError("the preview has an unexpected address")
    try:
        with urllib.request.urlopen(url, timeout=20, context=CERTIFICATES) as response:
            data = response.read(MAX_BYTES + 1)
    except OSError as error:
        raise SyncError(f"the preview could not be loaded: {error}")
    if len(data) > MAX_BYTES:
        raise SyncError("the preview is too large")
    fd, path = tempfile.mkstemp(".mp3", "syncmytunes-")
    with os.fdopen(fd, "wb") as file:
        file.write(data)
    return path


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


class Player:
    """Plays one file with what the system already has: MCI on Windows, afplay on macOS."""

    def __init__(self):
        self.path = self.process = None

    @staticmethod
    def _mci(command):
        import ctypes
        if ctypes.windll.winmm.mciSendStringW(command, None, 0, None):
            raise SyncError("this computer cannot play the preview")

    def play(self, path):
        self.stop()
        self.path = path
        if sys.platform == "win32":
            self._mci(f'open "{path}" type mpegvideo alias syncmytunes')
            self._mci("play syncmytunes")
        elif sys.platform == "darwin":
            self.process = subprocess.Popen(["afplay", path])
        else:
            raise SyncError("previews work on Windows and macOS")

    def stop(self):
        if self.path is None:
            return
        if self.process:
            self.process.terminate()
            self.process.wait()
            self.process = None
        elif sys.platform == "win32":
            try:
                self._mci("close syncmytunes")
            except SyncError:
                pass  # it was never opened
        remove(self.path)
        self.path = None
