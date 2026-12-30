"""Keep playlists the same on Spotify, Tidal and YouTube.

Adds by itself; removes a song only when you ask for it.

  python sync.py connect spotify|tidal|youtube   sign in to an account
  python sync.py accounts                        which accounts are connected
  python sync.py playlists [service]             list your playlists
  python sync.py show [playlist]                 tracks of a playlist on every service
  python sync.py check                           what you added or removed; no searches
  python sync.py status                          state of every playlist, from memory
  python sync.py history [days]                  what was added or removed, and by whom
  python sync.py sync                            dry run: what would be added
  python sync.py sync --add                      add the sure matches
  python sync.py sync --add --fill               the same, and copy whole existing playlists
  python sync.py approvals                       unsure matches, numbered
  python sync.py approve N | reject N            answer one of them
  python sync.py removals                        songs you removed from one service only
  python sync.py remove N [--yes]                remove it from the other services too
  python sync.py keep N                          keep it on the other services
"""
import sys
import time

from . import settings
from .engine import Engine, describe, format_row, pick_playlist, playlist_settings
from .jobs import make_services, open_storage, single_run
from .services import ReconnectNeeded, SyncError


def load():
    config = settings.load_config()
    return config, make_services(config)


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


def print_account(service):
    count = len(service.playlists())
    days = int((time.time() - service.tokens.load()[service.name]["connected"]) // 86400)
    print(f"{service.label}: connected, {count} playlists, signed in {days} days ago")


def print_playlists(service):
    playlists = service.playlists()
    print(f"\n{service.label}: {len(playlists)} playlists")
    for playlist in sorted(playlists, key=lambda p: p["name"].casefold()):
        print(f"  {playlist['name']}  ({'?' if playlist['count'] is None else playlist['count']} tracks)")


def print_tracks(service, name):
    playlist = pick_playlist(service.playlists(), name)
    tracks = service.tracks(playlist["id"])
    print(f"\n{service.label} / {playlist['name']}: {len(tracks)} tracks")
    for track in tracks:
        print(f"  {describe(track)}" + (f"  {track['isrc']}" if track["isrc"] else ""))


def print_check(engine):
    _, changes = engine.check()
    for name, service, kind, track in changes:
        print(f"  {name}, {engine.services[service].label}: {kind} {describe(track)}")
    print(f"{len(changes)} changes since the last check.")
    return not engine.problems


def print_overview(engine):
    name = None
    for row in engine.overview():
        if row["playlist"] != name:
            name = row["playlist"]
            print(f"\n{name}")
        line = format_row(row, engine.services[row["service"]].label)
        when = time.strftime("%d.%m %H:%M", time.localtime(row["checked"])) if row["checked"] else "never"
        if row["service"] == "youtube" and row["waiting"]:
            line += f" (about {engine.days_left(row['waiting'])} days)"
        print(f"  {line}; checked {when}")
    searches, units = engine.storage.usage_today()
    print(f"\nYouTube today: {searches} of {engine.config['youtube_searches_per_day']} searches, "
          f"{units} of {engine.config['youtube_units_per_day']} units.")


def print_history(engine, days):
    events = engine.storage.events(days)
    for event in reversed(events):
        print(f"  {event['at'][:16]}  {event['playlist']}, {engine.services[event['service']].label}: "
              f"{event['kind']} by {event['who']}: {describe(event['track'])}")
    print(f"{len(events)} changes in the last {days} days.")


def print_removals(engine, group=None):
    items = [i for i in engine.removals() if group in (None, i["group"])]
    for item in items:
        gone, left = (", ".join(engine.services[s].label for s in item[k]) for k in ("gone", "left"))
        print(f"\n{item['group']}. {item['playlist']}: {describe(next(iter(item['left'].values())))}"
              f"\n   removed from: {gone}\n   still on:     {left}")
    print(f"\n{len(items)} songs.")
    return bool(items)


def print_approvals(services, storage):
    items = storage.pending()
    for item in items:
        yours = next(iter(storage.groups(item["playlist"])[item["group_id"]].values()))
        print(f"\n{item['id']}. {item['playlist']}, on {services[item['service']].label} ({item['reasons']})"
              f"\n   yours: {describe(yours)}\n   found: {describe(item['track'])}")
    print(f"\n{len(items)} to approve.")


def with_engine(config, services, action):
    with single_run(config):
        storage = open_storage()
        try:
            return action(Engine(config, services, storage))
        finally:
            storage.close()


def run(args):
    command, rest = (args[0] if args else ""), args[1:]
    if command not in ("connect", "accounts", "playlists", "show", "check", "status", "history", "sync",
                       "approvals", "approve", "reject", "removals", "remove", "keep"):
        print(__doc__)
        return False
    config, services = load()
    if command == "connect" and len(rest) == 1 and rest[0] in services:
        service = services[rest[0]]
        return attempt(service, service.connect) and attempt(service, lambda: print_account(service))
    if command == "accounts" and not rest:
        return all([attempt(s, lambda: print_account(s)) for s in services.values()])
    if command == "check" and not rest:
        return with_engine(config, services, print_check)
    if command == "status" and not rest:
        with_engine(config, services, print_overview)
        return True
    if command == "history" and (not rest or (len(rest) == 1 and rest[0].isdigit())):
        with_engine(config, services, lambda engine: print_history(engine, int(rest[0]) if rest else 7))
        return True
    if command == "playlists" and (not rest or rest[0] in services):
        chosen = [services[rest[0]]] if rest else services.values()
        return all([attempt(s, lambda: print_playlists(s)) for s in chosen])
    if command == "show":
        names = [" ".join(rest)] if rest else list(playlist_settings(config))
        return all([attempt(s, lambda: print_tracks(s, name)) for name in names for s in services.values()])
    if command == "sync" and rest in ([], ["--add"], ["--add", "--fill"]):
        def sync(engine):
            fine = engine.sync(add="--add" in rest, fill="--fill" in rest)
            if fine and "--add" in rest:
                engine.storage.set_state("last_sync", time.time())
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
    if command == "removals" and not rest:
        with_engine(config, services, print_removals)
        return True
    if command == "keep" and len(rest) == 1 and rest[0].isdigit():
        with_engine(config, services, lambda engine: engine.keep_elsewhere(int(rest[0])))
        return True
    if command == "remove" and rest and rest[0].isdigit() and rest[1:] in ([], ["--yes"]):
        def remove(engine):
            if rest[1:]:
                return engine.remove_everywhere(int(rest[0]))
            if print_removals(engine, int(rest[0])):
                print(f"Nothing was removed. To confirm: python sync.py remove {rest[0]} --yes")
            return True
        return with_engine(config, services, remove)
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
