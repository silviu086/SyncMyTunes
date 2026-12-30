"""Turns local songs into a playlist on the services.

open()    reads the files and remembers them; nothing leaves the computer
match()   looks the songs up; can be stopped and continued
create()  makes the playlist and adds the chosen songs, only when the user asks

Songs are looked up on Spotify first and on Tidal when Spotify does not have
them. The normal sync then copies the playlist to the other services, which is
cheap because the ISRC is known by then. YouTube is never searched here.

A folder can be watched afterwards: scan() finds its new files, and the sure
matches are added to the playlist. A deleted file changes nothing online.
"""
import json
import os
import time

from . import library
from .engine import playlist_settings
from .matching import MISSING, SURE, UNSURE, choose
from .services import SyncError
from .storage import ADDED, FOLDER, dump

SOURCES = ("spotify", "tidal")
WAITING = "waiting"
QUIET_SECONDS = 60  # a file changed more recently may still be downloading


class Imports:
    def __init__(self, engine, cancelled=lambda: False):
        self.engine, self.storage, self.db = engine, engine.storage, engine.storage.db
        self.cancelled = cancelled
        self.public = []  # services where a new playlist could not be made private
        for statement in (
                "create table if not exists imports(id integer primary key autoincrement, name text, source text, "
                "services text, created text not null default '{}', done integer not null default 0)",
                "create table if not exists import_items(import_id integer, position integer, song text, status text, "
                "service text, match text, reasons text, chosen integer not null default 0, "
                "added integer not null default 0, primary key(import_id, position))"):
            self.db.execute(statement)
        if "watch" not in [row["name"] for row in self.db.execute("pragma table_info(imports)")]:
            with self.storage.transaction():
                for column in ("watch integer not null default 0", "scanned integer", "problem text"):
                    self.db.execute("alter table imports add column " + column)
                self.db.execute("alter table import_items add column gone integer not null default 0")

    # --- reading
    def recent(self):
        """[{id, name, done, watch, counts...}], watched folders first, then the newest"""
        return [{**dict(row), "folder": not row["source"].lower().endswith(tuple(library.PLAYLISTS))}
                for row in self.db.execute(
            "select i.id, i.name, i.source, i.done, i.watch, i.scanned, i.problem, count(*) as total, "
            "sum(x.status='waiting') as waiting, sum(x.chosen) as chosen, sum(x.added) as added, sum(x.gone) as gone, "
            "sum(x.status='unsure' and not x.chosen) as unsure, sum(x.status='missing') as missing "
            "from imports i join import_items x on x.import_id=i.id "
            "group by i.id order by i.watch desc, i.id desc limit 50")]

    def get(self, number):
        row = self.db.execute("select * from imports where id=?", (number,)).fetchone()
        if not row:
            raise SyncError("this import no longer exists")
        items = [{**dict(r), "song": json.loads(r["song"]), "match": json.loads(r["match"]) if r["match"] else None}
                 for r in self.db.execute("select * from import_items where import_id=? order by position", (number,))]
        return {**dict(row), "services": json.loads(row["services"]), "created": json.loads(row["created"]), "items": items}

    # --- steps
    def open(self, path, services):
        if not set(services) & set(SOURCES):
            raise SyncError("choose Spotify or Tidal: songs are looked up there")
        name, songs = library.collect(path)
        with self.storage.transaction():
            number = self.db.execute("insert into imports(name,source,services) values(?,?,?)",
                                     (name, str(path), dump(services))).lastrowid
            self.db.executemany("insert into import_items(import_id,position,song,status) values(?,?,?,?)",
                                [(number, i, dump(song), WAITING) for i, song in enumerate(songs)])
        return number

    def match(self, number, progress=lambda done, total: None):
        """Returns True when every song has an answer."""
        data = self.get(number)
        services = [self.engine.services[s] for s in SOURCES if s in data["services"]]
        total, done = len(data["items"]), sum(i["status"] != WAITING for i in data["items"])
        for item in data["items"]:
            if item["status"] != WAITING:
                continue
            if self.cancelled():
                return False
            best = None
            for service in services:
                if not self.engine._usable(service):
                    continue
                found = self.engine._try(service, lambda: choose(item["song"], self.engine._candidates(service, item["song"])))
                if found is None:
                    self.engine.stopped.add(service.name)
                    continue
                rank = (SURE, UNSURE, MISSING).index(found["verdict"])
                if best is None or rank < best[0]:
                    best = rank, service.name, found
                if rank == 0:
                    break
            if best is None:  # no service can answer now; the rest waits
                return False
            _, service_name, found = best
            self.db.execute("update import_items set status=?, service=?, match=?, reasons=?, chosen=? "
                            "where import_id=? and position=?",
                            (found["verdict"], service_name if found["track"] else None,
                             dump(found["track"]) if found["track"] else None, ", ".join(found["reasons"]),
                             int(found["verdict"] == SURE), number, item["position"]))
            done += 1
            progress(done, total)
        return True

    def pick(self, number, positions, chosen):
        with self.storage.transaction():
            self.db.executemany("update import_items set chosen=? where import_id=? and position=? "
                                "and match is not null and added=0", [(int(chosen), number, p) for p in positions])

    def watch(self, number, on):
        data = self.get(number)
        if on and not data["done"]:
            raise SyncError("create the playlist first")
        self.db.execute("update imports set watch=?, problem=null where id=?", (int(on), number))

    def watched(self):
        return [row[0] for row in self.db.execute("select id from imports where watch=1 order by id")]

    def scan(self, number):
        """Remembers the folder's new files and returns how many there are. Uses no requests."""
        data = self.get(number)
        try:
            files = library.list_files(data["source"])
        except SyncError as error:  # for example a disk that is not connected
            self.db.execute("update imports set problem=? where id=?", (str(error), number))
            return 0
        known, now = {i["song"]["id"]: i for i in data["items"]}, time.time()
        fresh = [f for f in files if f not in known and self._settled(f, now)]
        position, present = max((i["position"] for i in data["items"]), default=-1) + 1, set(files)
        songs = [s for s in library.from_files(fresh) if s["title"]]
        with self.storage.transaction():
            self.db.executemany("insert into import_items(import_id,position,song,status) values(?,?,?,?)",
                                [(number, position + i, dump(song), WAITING) for i, song in enumerate(songs)])
            for path, item in known.items():
                if item["gone"] != (path not in present):
                    self.db.execute("update import_items set gone=? where import_id=? and position=?",
                                    (int(path not in present), number, item["position"]))
            self.db.execute("update imports set scanned=?, problem=null where id=?", (int(now), number))
        return len(songs)

    @staticmethod
    def _settled(path, now):
        try:
            return now - os.path.getmtime(path) >= QUIET_SECONDS
        except OSError:
            return False

    def update(self, number, progress=lambda done, total: None):
        """Scans a watched folder and adds its new sure matches. Returns how many were added."""
        self.scan(number)
        self.match(number, progress)
        return self.publish(number)

    def publish(self, number):
        """Adds the chosen songs that are not in the finished playlist yet"""
        data = self.get(number)
        chosen = [i for i in data["items"] if i["chosen"] and i["match"] and not i["added"]]
        for key, playlist_id in data["created"].items():
            service = self.engine.services[key]
            mine = [i for i in chosen if i["service"] == key]
            for start in range(0, len(mine), service.add_batch):
                self._add(service, data["name"], number, playlist_id, mine[start:start + service.add_batch])
        return len(chosen)

    def forget(self, number):
        """Removes the import from the list. Playlists already made stay as they are."""
        with self.storage.transaction():
            self.db.execute("delete from import_items where import_id=?", (number,))
            self.db.execute("delete from imports where id=?", (number,))

    def create(self, number, name):
        """Makes the playlist on every service and adds the chosen songs. Safe to repeat after a problem."""
        data, name = self.get(number), name.strip()
        chosen = [i for i in data["items"] if i["chosen"] and i["match"]]
        if data["done"]:
            raise SyncError("this playlist was already created")
        if not name:
            raise SyncError("give the playlist a name")
        if not chosen:
            raise SyncError("no songs are chosen")
        services = {s: self.engine.services[s] for s in data["services"]}
        listings = {s: service.playlists() for s, service in services.items()}
        for key, service in services.items():
            taken = [p for p in listings[key] if p["name"].strip().casefold() == name.casefold()]
            if taken and data["created"].get(key) not in [p["id"] for p in taken]:
                raise SyncError(f"{service.label} already has a playlist named {name}; choose another name")
        for key, service in services.items():
            if key not in data["created"]:
                data["created"][key] = service.create(name)
                self.db.execute("update imports set created=?, name=? where id=?", (dump(data["created"]), name, number))
                if not self.engine._try(service, lambda: service.ensure_private(data["created"][key])):
                    self.public.append(service.label)
        for key, service in services.items():
            mine = [i for i in chosen if i["service"] == key and not i["added"]]
            for start in range(0, len(mine), service.add_batch):
                self._add(service, name, number, data["created"][key], mine[start:start + service.add_batch])
        self._wait_until_listed(services, data["created"])
        self.db.execute("update imports set done=1, name=? where id=?", (name, number))
        return len({(i["service"], i["match"]["id"]) for i in chosen})

    def _add(self, service, name, number, playlist_id, batch):
        ids = list(dict.fromkeys(i["match"]["id"] for i in batch))
        already = {r[0] for r in self.db.execute(
            "select json_extract(match, '$.id') from import_items where import_id=? and service=? and added=1",
            (number, service.name))}
        new = [i for i in ids if i not in already]
        if new:
            service.add(playlist_id, new)
        with self.storage.transaction():
            for item in batch:
                self.db.execute("update import_items set added=1 where import_id=? and position=?",
                                (number, item["position"]))
                if item["match"]["id"] in new:
                    new.remove(item["match"]["id"])
                    self.storage.add_content(name, service.name, item["match"])
                    self.storage.log(name, service.name, ADDED, FOLDER, item["match"])

    def _wait_until_listed(self, services, created, tries=6):
        """A new playlist may take a few seconds to show up in the list used by the sync."""
        for key, service in services.items():
            for attempt in range(tries):
                if any(p["id"] == created[key] for p in service.playlists()):
                    break
                time.sleep(attempt)


def with_playlist(config, name, services):
    """The playlists setting, with the new playlist added when there is something to keep in sync"""
    entries = playlist_settings(config)
    if len(services) > 1:
        entries[name] = list(services)
    return [n if len(s) == 3 else {"name": n, "services": s} for n, s in entries.items()]
