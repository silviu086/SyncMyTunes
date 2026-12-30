"""What the desktop app does in the background, without any window code.

run() performs one job and returns the state shown in the window.
"""
import socket
import threading
import time
from datetime import datetime, timedelta

from . import settings
from .engine import Engine, pick_playlist
from .importer import Imports, with_playlist
from .services import SERVICES, SyncError, TokenStore
from .storage import Storage

RETRY_SECONDS = 3600  # after a sync with problems
READY, SETUP, DISCONNECTED = "ready", "setup", "disconnected"


def single_run(config):
    """Prevents two syncs at once; the lock goes away by itself when the program ends."""
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", config["port"] + 1))
    except OSError:
        lock.close()
        raise SyncError("another sync is already running")
    return lock


def open_storage():
    folder = settings.home() / "data"
    folder.mkdir(parents=True, exist_ok=True)
    return Storage(folder / "sync.db")


def make_services(config):
    tokens = TokenStore(config["secrets_dir"])
    return {name: service(config, tokens) for name, service in SERVICES.items()}


# ---------------------------------------------------------------- schedule

def last_planned(now, sync_time):
    """The latest moment a daily sync should have run"""
    hour, minute = (int(x) for x in sync_time.split(":"))
    planned = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return planned if planned <= now else planned - timedelta(days=1)


def next_sync(now, config, last_sync):
    planned = last_planned(now, config["sync_time"])
    return now if last_sync and last_sync < planned.timestamp() else planned + timedelta(days=1)


def due(now, config, last_sync, last_try, last_check, queue=False):
    """Which job should run now: "sync", "check" or None. Times are timestamps or None.

    queue: songs wait for YouTube and its daily limit has started again.
    """
    stamp = now.timestamp()
    if config["automatic_sync"] and last_sync is not None:
        missed = last_sync < last_planned(now, config["sync_time"]).timestamp()
        if (missed or queue) and stamp - (last_try or 0) >= RETRY_SECONDS:
            return "sync"
    if config["check_minutes"] and stamp - (last_check or 0) >= config["check_minutes"] * 60:
        return "check"
    return None


def folders_due(now, config, last_scan):
    """Is it time to look for new files in the watched folders?"""
    return bool(config["folder_minutes"]) and now.timestamp() - (last_scan or 0) >= config["folder_minutes"] * 60


# ---------------------------------------------------------------- jobs

class Jobs:
    def __init__(self, write=lambda line: None):
        self.write = write
        self.cancel = threading.Event()  # stops waiting for a sign-in
        self.remote_playlists = None     # {service: {name: count}}, read only when asked

    def run(self, job, *args):
        """Returns {"job", "error", "changes", "added", ...state}"""
        config = settings.load_config(create=True)
        result = {"job": job, "error": None, "changes": [], "added": 0, "problems": 0}
        storage = open_storage()
        try:
            storage.forget_old()
            if storage.get_state("first_start") is None:  # do not catch up on days before that
                storage.set_state("first_start", time.time())
            services = make_services(config)
            engine = Engine(config, services, storage, self.write)
            newest = max((e["id"] for e in storage.events(limit=1)), default=0)
            try:
                if job != "refresh":
                    with single_run(config):
                        getattr(self, "_" + job)(engine, result, *args)
            except SyncError as error:
                result["error"] = str(error)
            for name in engine.disconnected:
                storage.set_state("disconnected:" + name, True)
            result["problems"] = engine.problems
            result["added"] = sum(e["id"] > newest and e["who"] != "you" and e["kind"] == "added"
                                  for e in storage.events(days=1, limit=1000))
            saved = settings.load_config(create=True)
            if saved != config:  # the job changed the settings
                engine = Engine(saved, make_services(saved), storage, self.write)
            result.update(self.state(saved, storage, engine))
            return result
        finally:
            storage.close()

    def state(self, config, storage, engine):
        now, last, overview = datetime.now(), storage.get_state("last_sync"), engine.overview()
        queued = any(r["service"] == "youtube" and r["waiting"] and not r["paused_until"] for r in overview)
        planned_from = last or storage.get_state("first_start")
        searches, units = storage.usage_today()
        return {"config": config, "accounts": self.accounts(config, storage),
                "signed_in": list(TokenStore(config["secrets_dir"]).load()), "overview": overview,
                "queue": queued and storage.get_state("youtube_day") not in (None, storage.quota_day()),
                "pending": self._pending(storage), "removals": engine.removals(), "events": storage.events(days=30),
                "searches": searches, "units": units, "requests": storage.requests_today(),
                "paused": {name: storage.paused_until(name) for name in SERVICES}, "last_sync": last, "last_try": storage.get_state("last_try"),
                "last_check": storage.get_state("last_check"),
                "last_folders": storage.get_state("last_folders"),
                "imports": Imports(engine).recent(), "next_sync": next_sync(now, config, planned_from).timestamp(),
                "planned_from": planned_from,
                "remote_playlists": self.remote_playlists}

    @staticmethod
    def accounts(config, storage):
        """{service: ready | setup | disconnected}"""
        tokens, result = TokenStore(config["secrets_dir"]).load(), {}
        for name, service in SERVICES.items():
            if name == "youtube":
                configured = settings.read_google_client(settings.secrets_dir(config) / config["google_client_file"])
            else:
                configured = config[f"{name}_client_id"]
            token = tokens.get(name) or {}
            if not configured:
                result[name] = SETUP
            elif token.get("scopes") != service.scopes or storage.get_state("disconnected:" + name):
                result[name] = DISCONNECTED
            else:
                result[name] = READY
        return result

    @staticmethod
    def _pending(storage):
        items, groups = storage.pending(), {}
        for item in items:
            name = item["playlist"]
            if name not in groups:
                groups[name] = storage.groups(name)
            item["yours_service"], item["yours"] = next(iter(groups[name].get(item["group_id"], {}).items()), (None, None))
        return [item for item in items if item["yours"]]

    # Each job below receives the engine and the result it may add to.

    def _check(self, engine, result):
        if engine.playlists:
            result["changes"] = engine.check()[1]
        engine.storage.set_state("last_check", time.time())

    def _sync(self, engine, result):
        engine.storage.set_state("last_try", time.time())
        engine.storage.set_state("youtube_day", engine.storage.quota_day())
        if engine.playlists and engine.sync(add=True):
            engine.storage.set_state("last_sync", time.time())
        elif not engine.playlists:
            result["error"] = "choose at least one playlist first"
        engine.storage.set_state("last_check", time.time())

    def _approve(self, engine, result, number):
        engine.answer(number, True)

    def _reject(self, engine, result, number):
        engine.answer(number, False)

    def _remove(self, engine, result, group):
        engine.remove_everywhere(group)

    def _keep(self, engine, result, group):
        engine.keep_elsewhere(group)

    def _fill(self, engine, result, name):
        engine.storage.allow_fill(name)

    def _connect(self, engine, result, name):
        self.cancel.clear()
        service = engine.services[name]
        service.cancelled = self.cancel.is_set
        service.connect()
        service.playlists()  # proves that the connection works
        engine.storage.set_state("disconnected:" + name, None)

    def _disconnect(self, engine, result, name):
        """Deletes the sign-in and everything remembered about that service"""
        TokenStore(engine.config["secrets_dir"]).remove(name)
        engine.storage.forget_service(name)
        (self.remote_playlists or {}).pop(name, None)

    def _playlists(self, engine, result):
        found = {}
        for name, state in self.accounts(engine.config, engine.storage).items():
            if state == READY:
                listing = engine._try(engine.services[name], engine.services[name].playlists)
                if listing is not None:
                    found[name] = {p["name"]: p["count"] for p in listing}
        self.remote_playlists = found

    def _songs(self, engine, result, name):
        """The songs of one playlist: from memory when it is synced, otherwise read from the services."""
        wanted = name.strip().casefold()
        synced = next((n for n in engine.playlists if n.strip().casefold() == wanted), None)
        if synced:
            result["songs"] = engine.songs(synced)
            if result["songs"]:
                return
        result["songs"] = []
        for service_name, state in self.accounts(engine.config, engine.storage).items():
            service = engine.services[service_name]
            if state == READY and any(n.strip().casefold() == wanted
                                      for n in (self.remote_playlists or {}).get(service_name, [name])):
                tracks = engine._try(service, lambda: service.tracks(pick_playlist(service.playlists(), name)["id"]))
                result["songs"] += [(track, {service_name: "here"}) for track in tracks or []]

    def _import_open(self, engine, result, path, services):
        imports = Imports(engine)
        result["import"] = imports.get(imports.open(path, services))

    def _import_show(self, engine, result, number):
        result["import"] = Imports(engine).get(number)

    def _import_match(self, engine, result, number):
        self.cancel.clear()
        imports = Imports(engine, self.cancel.is_set)
        result["stopped"] = not imports.match(
            number, lambda done, total: self.write(f"Looking up songs: {done} of {total}"))
        result["import"] = imports.get(number)

    def _import_pick(self, engine, result, number, positions, chosen):
        Imports(engine).pick(number, positions, chosen)

    def _import_publish(self, engine, result, number):
        imports = Imports(engine)
        try:
            result["published"] = imports.publish(number)
        finally:
            result["import"] = imports.get(number)

    def _import_watch(self, engine, result, number, on):
        Imports(engine).watch(number, on)

    def _folders(self, engine, result):
        """Looks for new music in every watched folder and adds it to its playlist"""
        self.cancel.clear()
        engine.storage.set_state("last_folders", time.time())
        imports, result["published"] = Imports(engine, self.cancel.is_set), 0
        for number in imports.watched():
            name = imports.get(number)["name"]
            result["published"] += imports.update(
                number, lambda done, total: self.write(f"{name}: looking up songs, {done} of {total}"))

    def _import_forget(self, engine, result, number):
        Imports(engine).forget(number)

    def _import_create(self, engine, result, number, name):
        imports = Imports(engine)
        try:
            result["created"] = imports.create(number, name)
            result["public"] = imports.public
        finally:
            result["import"] = imports.get(number)
        data = result["import"]
        engine.storage.allow_fill(data["name"])
        config = settings.load_config(create=True)
        config["playlists"] = with_playlist(config, data["name"], data["services"])
        settings.save_config(config)

    def _add_service(self, engine, result, name, service_name):
        """Extends a synced playlist to one more service, making the playlist there when needed"""
        service, wanted = engine.services[service_name], name.strip().casefold()
        if not any(p["name"].strip().casefold() == wanted for p in service.playlists()):
            number = service.create(name)
            if not engine._try(service, lambda: service.ensure_private(number)):
                result["public"] = [service.label]
            Imports(engine)._wait_until_listed({service_name: service}, {service_name: number})
        engine.storage.allow_fill(name)
        config = settings.load_config(create=True)
        services = [s for s in SERVICES if s in engine.playlists.get(name, []) or s == service_name]
        config["playlists"] = with_playlist(config, name, services)
        settings.save_config(config)

    def _configure(self, engine, result, values):
        config = settings.load_config(create=True)
        config.update(values)
        settings.save_config(config)

    def _google_file(self, engine, result, path=None):
        path = path or settings.find_google_client()
        if not path:
            raise SyncError("no Google client file was found in Downloads")
        settings.install_google_client(engine.config, path)
