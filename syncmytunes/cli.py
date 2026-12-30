"""Keep playlists the same on Spotify, Tidal and YouTube. Only adds, never removes.

  python sync.py connect spotify|tidal|youtube   sign in to an account
  python sync.py status                          which accounts are connected
  python sync.py playlists [service]             list your playlists
  python sync.py show [playlist]                 tracks of a playlist on every service
  python sync.py sync                            dry run: what would be added
  python sync.py sync --add                      add the sure matches
  python sync.py approvals                       unsure matches, numbered
  python sync.py approve N | reject N            answer one of them
"""
import json
import socket
import sys
import time
from pathlib import Path

from .engine import Engine, describe, find_playlist
from .services import SERVICES, ReconnectNeeded, SyncError, TokenStore
from .storage import Storage

ROOT = Path(__file__).resolve().parents[1]


def load():
    path = ROOT / "config.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SyncError("config.json is missing: copy config.example.json and fill it in")
    except ValueError as error:
        raise SyncError(f"config.json is not valid JSON: {error}")
    tokens = TokenStore(config["secrets_dir"])
    return config, {name: service(config, tokens) for name, service in SERVICES.items()}


def attempt(service, action):
    """Run action; a problem with one service does not stop the others."""
    try:
        action()
        return True
    except ReconnectNeeded as error:
        print(f"{service.label}: {error} Run: python sync.py connect {service.name}")
    except SyncError as error:
        print(f"{service.label}: {error}")
    return False


def print_status(service):
    count = len(service.playlists())
    days = int((time.time() - service.tokens.load()[service.name]["connected"]) // 86400)
    print(f"{service.label}: connected, {count} playlists, signed in {days} days ago")


def print_playlists(service):
    playlists = service.playlists()
    print(f"\n{service.label}: {len(playlists)} playlists")
    for playlist in sorted(playlists, key=lambda p: p["name"].casefold()):
        print(f"  {playlist['name']}  ({'?' if playlist['count'] is None else playlist['count']} tracks)")


def print_tracks(service, name):
    playlist = find_playlist(service, name)
    tracks = service.tracks(playlist["id"])
    print(f"\n{service.label} / {playlist['name']}: {len(tracks)} tracks")
    for track in tracks:
        print(f"  {describe(track)}" + (f"  {track['isrc']}" if track["isrc"] else ""))


def print_approvals(services, storage):
    items = storage.pending()
    for item in items:
        yours = next(iter(storage.groups(item["playlist"])[item["group_id"]].values()))
        print(f"\n{item['id']}. {item['playlist']}, on {services[item['service']].label} ({item['reasons']})"
              f"\n   yours: {describe(yours)}\n   found: {describe(item['track'])}")
    print(f"\n{len(items)} to approve.")


def single_instance(config):
    """Prevents two runs at once; the lock goes away by itself when the program ends."""
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", config["port"] + 1))
    except OSError:
        lock.close()
        raise SyncError("another sync is already running")
    return lock


def with_engine(config, services, action):
    folder = ROOT / "data"
    folder.mkdir(exist_ok=True)
    with single_instance(config):
        storage = Storage(folder / "sync.db")
        try:
            return action(Engine(config, services, storage))
        finally:
            storage.close()


def run(args):
    command, rest = (args[0] if args else ""), args[1:]
    if command not in ("connect", "status", "playlists", "show", "sync", "approvals", "approve", "reject"):
        print(__doc__)
        return False
    config, services = load()
    if command == "connect" and len(rest) == 1 and rest[0] in services:
        service = services[rest[0]]
        return attempt(service, service.connect) and attempt(service, lambda: print_status(service))
    if command == "status" and not rest:
        return all([attempt(s, lambda: print_status(s)) for s in services.values()])
    if command == "playlists" and (not rest or rest[0] in services):
        chosen = [services[rest[0]]] if rest else services.values()
        return all([attempt(s, lambda: print_playlists(s)) for s in chosen])
    if command == "show":
        names = [" ".join(rest)] if rest else config["playlists"]
        return all([attempt(s, lambda: print_tracks(s, name)) for name in names for s in services.values()])
    if command == "sync" and rest in ([], ["--add"]):
        def sync(engine):
            fine = all([engine.run(name, add=bool(rest)) for name in config["playlists"]])
            if engine.storage.pending():
                print("See the unsure matches with: python sync.py approvals")
            return fine
        return with_engine(config, services, sync)
    if command == "approvals" and not rest:
        with_engine(config, services, lambda engine: print_approvals(services, engine.storage))
        return True
    if command in ("approve", "reject") and len(rest) == 1 and rest[0].isdigit():
        with_engine(config, services, lambda engine: engine.answer(int(rest[0]), command == "approve"))
        return True
    print(__doc__)
    return False


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        sys.exit(0 if run(sys.argv[1:]) else 1)
    except KeyboardInterrupt:
        sys.exit("Stopped.")
    except SyncError as error:
        sys.exit(f"Error: {error}")
