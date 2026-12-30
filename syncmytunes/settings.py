"""Where the settings and data live, and starting with the computer."""
import json
import os
import plistlib
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from .services import SyncError

APP_NAME = "SyncMyTunes"
DEFAULTS = {
    "playlists": [],
    "secrets_dir": "~/.syncmytunes",
    "google_client_file": "google.json",
    "port": 8000,
    "country": "US",
    "youtube_searches_per_day": 90,
    "youtube_units_per_day": 9000,
    "max_adds_per_run": 20,
    "spotify_client_id": "",
    "tidal_client_id": "",
    "automatic_sync": True,
    "sync_time": "05:00",
    "check_minutes": 30,
    "folder_minutes": 30,
}


def home():
    """The project folder when run from source; a personal folder for the packaged app."""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[1]
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return Path.home() / ".config" / APP_NAME


def config_path():
    return home() / "config.json"


def load_config(create=False):
    path = config_path()
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if not create:
            raise SyncError("config.json is missing: copy config.example.json and fill it in")
        saved = {}
    except ValueError as error:
        raise SyncError(f"config.json is not valid JSON: {error}")
    return {**DEFAULTS, **saved}


def set_default_country(code):
    """Used until the user chooses one: the country of the computer's language settings"""
    if len(code) == 2 and code.isalpha():
        DEFAULTS["country"] = code.upper()


def save_config(config):
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def copy_from(folder):
    """Brings the settings and history of another copy of the app, only when this one has none"""
    source, target = Path(folder), home()
    if not (source / "config.json").is_file():
        raise SyncError(f"there are no settings in {folder}")
    if config_path().exists():
        raise SyncError("this copy of the app already has its own settings")
    if (source / "data" / "sync.db").is_file():
        (target / "data").mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(source / "data" / "sync.db")) as old, \
                closing(sqlite3.connect(target / "data" / "sync.db")) as new:
            old.backup(new)
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / "config.json", config_path())


def secrets_dir(config):
    return Path(config["secrets_dir"]).expanduser()


# ---------------------------------------------------------------- Google client file

def read_google_client(path):
    """The client id inside a Google desktop client file, or None when it is something else."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))["installed"]
        return data["client_id"] if data["client_secret"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def find_google_client(folder=None):
    """The newest Google client file in Downloads, or None"""
    folder = Path(folder or Path.home() / "Downloads")
    files = sorted(folder.glob("client_secret*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    return next((f for f in files if read_google_client(f)), None)


def install_google_client(config, source):
    if not read_google_client(source):
        raise SyncError("this is not the file of a Google desktop app")
    target = secrets_dir(config) / config["google_client_file"]
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(Path(source).read_bytes())


# ---------------------------------------------------------------- start with the computer

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
AGENT = Path.home() / "Library" / "LaunchAgents" / "com.syncmytunes.app.plist"


def start_command():
    if getattr(sys, "frozen", False):
        return [sys.executable, "--hidden"]
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    return [str(windowless if windowless.exists() else python), str(home() / "app.pyw"), "--hidden"]


def disabled_in_task_manager():
    """Windows remembers there that the user switched an app off, whatever the app itself asks for."""
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY) as key:
            value = winreg.QueryValueEx(key, APP_NAME)[0]
    except OSError:
        return False
    return isinstance(value, bytes) and bool(value) and value[0] % 2 == 1


def starts_with_computer():
    if sys.platform == "win32":
        import winreg
        if disabled_in_task_manager():
            return False
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, APP_NAME)
            return True
        except OSError:
            return False
    return sys.platform == "darwin" and AGENT.exists()


def set_start_with_computer(enabled):
    if sys.platform == "win32":
        import subprocess
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(start_command()))
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
    elif sys.platform == "darwin":
        if enabled:
            AGENT.parent.mkdir(parents=True, exist_ok=True)
            AGENT.write_bytes(plistlib.dumps({"Label": "com.syncmytunes.app", "ProgramArguments": start_command(),
                                              "RunAtLoad": True}))
        else:
            AGENT.unlink(missing_ok=True)
