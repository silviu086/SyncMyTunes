"""Opens a song where it can be heard: in the service that has it, or the local file.

Nothing is played or copied by this program.
"""
import os
import sys

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

WEB = {"spotify": "https://open.spotify.com/track/{}", "tidal": "https://tidal.com/track/{}?play=true",
       "youtube": "https://www.youtube.com/watch?v={}"}
APPS = {"spotify": "spotify:track:{}", "tidal": "tidal://track/{}"}


def app_installed(scheme):
    """Windows offers the Store for unknown links, so it is asked first. Elsewhere trying is harmless."""
    if sys.platform != "win32":
        return True
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, scheme))
        return True
    except OSError:
        return False


def open_song(service, track_id):
    """In the service's own app when it is installed, otherwise in the browser"""
    link = APPS.get(service)
    if link and app_installed(link.split(":")[0]) and QDesktopServices.openUrl(QUrl(link.format(track_id))):
        return True
    return QDesktopServices.openUrl(QUrl(WEB[service].format(track_id)))


def open_file(path):
    """With the computer's usual player; False when there is no such file"""
    return os.path.isfile(path) and QDesktopServices.openUrl(QUrl.fromLocalFile(path.replace("\\\\?\\", "")))

