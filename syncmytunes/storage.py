"""What the program remembers (SQLite).

contents    the last known tracks of every playlist, used to find what changed
events      what was added or removed, and by whom
members     groups: the same song on several services
lookups     songs that could not be added, and when to try again
approvals   unsure matches waiting for the user
searches    recent search results; usage and pauses: service limits
"""
import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

PENDING, APPROVED, REJECTED, SUPERSEDED = "pending", "approved", "rejected", "superseded"
ADDED, REMOVED = "added", "removed"
USER, APP, FOLDER = "you", "app", "folder"  # folder: added by the app from local music
DAY = 86400


def dump(value):
    return json.dumps(value, ensure_ascii=False)


def now_text():
    return datetime.now().isoformat(" ", "seconds")


class Storage:
    SEARCH_DAYS = 7      # how long the same search is not repeated
    MISSING_TRIES = 4    # a song that was not found is tried weekly, this many times
    YOUTUBE_RETRY = 30, 2  # days between tries and their number: searches there are scarce
    SETTLE_SECONDS = 600  # a track just added may take a while to show up

    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self._depth = 0
        self.db.executescript("""
            create table if not exists searches(service text, query text, at integer, results text,
                                                primary key(service, query));
            create table if not exists usage(day text primary key, searches integer);
            create table if not exists track_groups(id integer primary key autoincrement, playlist text);
            create table if not exists members(playlist text, group_id integer, service text, track_id text,
                                               track text, primary key(group_id, service));
            create table if not exists approvals(id integer primary key autoincrement, playlist text,
                                                 group_id integer, service text, track_id text, track text,
                                                 reasons text, status text, unique(group_id, service, track_id));""")
        if self.db.execute("pragma user_version").fetchone()[0] < 2:
            self._upgrade_to_2()
        self.db.execute("create table if not exists state(key text primary key, value text)")
        self.db.execute("create table if not exists requests(day text, service text, number integer, "
                        "primary key(day, service))")

    def _upgrade_to_2(self):
        with self.transaction():
            for statement in (
                    "alter table usage add column units integer not null default 0",
                    "alter table track_groups add column backfill integer not null default 0",
                    "create index members_by_track on members(playlist, service, track_id)",
                    "create table snapshots(playlist text, service text, playlist_id text, marker text, "
                    "checked integer, primary key(playlist, service))",
                    "create table contents(playlist text, service text, track_id text, track text, "
                    "primary key(playlist, service, track_id))",
                    "create table events(id integer primary key autoincrement, at text, playlist text, service text, "
                    "kind text, who text, track_id text, track text)",
                    "create table lookups(group_id integer, service text, status text, tries integer, next_at integer, "
                    "primary key(group_id, service))",
                    "create table pauses(service text primary key, until integer)",
                    "create index members_by_id on members(service, track_id)",
                    "create table fills(playlist text primary key)"):
                self.db.execute(statement)
            if self.db.execute("select 1 from sqlite_master where name='journal'").fetchone():
                self.db.execute("insert into events(at,playlist,service,kind,who,track_id,track) "
                                "select at,playlist,service,'added','app',track_id,track from journal")
                self.db.execute("drop table journal")
            self.db.execute("pragma user_version=2")

    def get_state(self, key):
        row = self.db.execute("select value from state where key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def set_state(self, key, value):
        self.db.execute("insert or replace into state values(?,?)", (key, dump(value)))

    def forget_old(self, days=30):
        """The services allow their data to be kept only for a limited time"""
        since = time.time() - days * DAY
        self.db.execute("delete from searches where at<?", (int(since),))
        self.db.execute("delete from events where at<?", (datetime.fromtimestamp(since).isoformat(" ", "seconds"),))
        self.db.execute("delete from approvals where status in (?,?)", (APPROVED, SUPERSEDED))

    def forget_service(self, service):
        with self.transaction():
            for table in ("searches", "contents", "snapshots", "members", "lookups", "approvals", "events", "pauses",
                          "requests"):
                self.db.execute(f"delete from {table} where service=?", (service,))
            self.db.execute("delete from track_groups where id not in (select group_id from members)")
            self.db.execute("delete from state where key=?", ("disconnected:" + service,))
            if self.db.execute("select 1 from sqlite_master where name='import_items'").fetchone():
                # finished imports are forgotten; the others look their songs up again
                used = [row[0] for row in self.db.execute("select id from imports where done=1 and services like ?",
                                                          (f'%"{service}"%',))]
                for number in used:
                    self.db.execute("delete from import_items where import_id=?", (number,))
                    self.db.execute("delete from imports where id=?", (number,))
                self.db.execute("update import_items set status='waiting', service=null, match=null, reasons=null, chosen=0 "
                                "where service=? and added=0", (service,))

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        """Groups many changes into one; may be nested."""
        if self._depth == 0:
            self.db.execute("begin immediate")
        self._depth += 1
        try:
            yield
        except BaseException:
            self._depth -= 1
            if self._depth == 0:
                self.db.execute("rollback")
            raise
        self._depth -= 1
        if self._depth == 0:
            self.db.execute("commit")

    # --- searches
    def cached_search(self, service, query):
        row = self.db.execute("select results from searches where service=? and query=? and at>?",
                              (service, query, time.time() - self.SEARCH_DAYS * DAY)).fetchone()
        return json.loads(row[0]) if row else None

    def save_search(self, service, query, tracks):
        self.db.execute("insert or replace into searches values(?,?,?,?)",
                        (service, query, int(time.time()), dump(tracks)))

    # --- service limits
    @staticmethod
    def quota_day():  # Google resets the limit at midnight on the US west coast
        return datetime.now(timezone(timedelta(hours=-8))).date().isoformat()

    def usage_today(self):
        """(searches, units) used on YouTube today"""
        row = self.db.execute("select searches, units from usage where day=?", (self.quota_day(),)).fetchone()
        return tuple(row) if row else (0, 0)

    def spend(self, searches=0, units=0):
        self.db.execute("insert into usage(day,searches,units) values(?,?,?) on conflict(day) do update set "
                        "searches=searches+excluded.searches, units=units+excluded.units",
                        (self.quota_day(), searches, units))

    def count_request(self, service):
        self.db.execute("insert into requests values(date('now', 'localtime'),?,1) "
                        "on conflict do update set number=number+1", (service,))

    def requests_today(self):
        """{service: number of requests}"""
        return dict(tuple(r) for r in self.db.execute(
            "select service, number from requests where day=date('now', 'localtime')"))

    def pause(self, service, seconds):
        self.db.execute("insert or replace into pauses values(?,?)", (service, int(time.time() + seconds)))

    def paused_until(self, service):
        row = self.db.execute("select until from pauses where service=? and until>?", (service, time.time())).fetchone()
        return row[0] if row else None

    # --- playlist contents and what changed
    def snapshot(self, playlist, service):
        row = self.db.execute("select * from snapshots where playlist=? and service=?", (playlist, service)).fetchone()
        return dict(row) if row else None

    def contents(self, playlist, service):
        """{track id: track}, in playlist order"""
        return {row[0]: json.loads(row[1]) for row in self.db.execute(
            "select track_id, track from contents where playlist=? and service=? order by rowid", (playlist, service))}

    def save_contents(self, playlist, service, playlist_id, marker, tracks):
        """Stores the tracks and returns (added, removed) since the last time."""
        previous = self.snapshot(playlist, service)
        first = previous is None or previous["playlist_id"] != playlist_id
        old = {} if first else self.contents(playlist, service)
        new = {t["id"]: t for t in tracks}
        added = [] if first else [t for i, t in new.items() if i not in old]
        removed = [t for i, t in old.items() if i not in new]
        if removed:
            since = (datetime.now() - timedelta(seconds=self.SETTLE_SECONDS)).isoformat(" ", "seconds")
            fresh = {row[0] for row in self.db.execute(
                "select track_id from events where playlist=? and service=? and who<>? and kind=? and at>?",
                (playlist, service, USER, ADDED, since))}
            for track in removed:
                if track["id"] in fresh:
                    new[track["id"]] = track
                    marker = None  # not certain yet: read the playlist again next time
            removed = [t for t in removed if t["id"] not in fresh]
        with self.transaction():
            if first:
                self.db.execute("delete from contents where playlist=? and service=?", (playlist, service))
            self.db.executemany("delete from contents where playlist=? and service=? and track_id=?",
                                [(playlist, service, i) for i in old if i not in new])
            self.db.executemany("insert or ignore into contents values(?,?,?,?)",
                                [(playlist, service, i, dump(t)) for i, t in new.items() if i not in old])
            self.db.execute("insert or replace into snapshots values(?,?,?,?,?)",
                            (playlist, service, playlist_id, marker, int(time.time())))
            for kind, changed in ((ADDED, added), (REMOVED, removed)):
                for track in changed:
                    self.log(playlist, service, kind, USER, track)
        return added, removed

    def add_content(self, playlist, service, track):
        self.db.execute("insert or ignore into contents values(?,?,?,?)", (playlist, service, track["id"], dump(track)))

    def remove_content(self, playlist, service, track):
        self.db.execute("delete from contents where playlist=? and service=? and track_id=?",
                        (playlist, service, track["id"]))

    def mark_checked(self, playlist, service):
        self.db.execute("update snapshots set checked=? where playlist=? and service=?",
                        (int(time.time()), playlist, service))

    def log(self, playlist, service, kind, who, track):
        self.db.execute("insert into events(at,playlist,service,kind,who,track_id,track) values(?,?,?,?,?,?,?)",
                        (now_text(), playlist, service, kind, who, track["id"], dump(track)))

    def events(self, days=7, limit=200):
        since = (datetime.now() - timedelta(days=days)).isoformat(" ", "seconds")
        return [{**dict(row), "track": json.loads(row["track"])} for row in self.db.execute(
            "select * from events where at>=? order by id desc limit ?", (since, limit))]

    # --- groups: the same song on several services
    def new_group(self, playlist, backfill=False):
        return self.db.execute("insert into track_groups(playlist,backfill) values(?,?)",
                               (playlist, int(backfill))).lastrowid

    def set_member(self, playlist, group, service, track):
        with self.transaction():
            self.db.execute("insert or replace into members values(?,?,?,?,?)",
                            (playlist, group, service, track["id"], dump(track)))
            self.db.execute("update approvals set status=? where group_id=? and service=? and status=?",
                            (SUPERSEDED, group, service, PENDING))
            self.db.execute("delete from lookups where group_id=? and service=?", (group, service))

    def delete_group(self, group):
        with self.transaction():
            for table in ("members", "lookups"):
                self.db.execute(f"delete from {table} where group_id=?", (group,))
            self.db.execute("update approvals set status=? where group_id=? and status=?", (SUPERSEDED, group, PENDING))
            self.db.execute("delete from track_groups where id=?", (group,))

    def linked_ids(self, playlist, service):
        return {row[0] for row in self.db.execute(
            "select track_id from members where playlist=? and service=?", (playlist, service))}

    def groups(self, playlist):
        """{group: {service: track}}"""
        result = {}
        for row in self.db.execute("select * from members where playlist=? order by group_id", (playlist,)):
            result.setdefault(row["group_id"], {})[row["service"]] = json.loads(row["track"])
        return result

    def known_match(self, service, track_id, target):
        """The same song on another service, when any playlist already has that answer"""
        row = self.db.execute("select b.track from members a join members b on a.group_id=b.group_id "
                              "where a.service=? and a.track_id=? and b.service=? order by b.group_id desc limit 1",
                              (service, track_id, target)).fetchone()
        return json.loads(row[0]) if row else None

    def lookup_tries(self, group, service):
        row = self.db.execute("select tries from lookups where group_id=? and service=?", (group, service)).fetchone()
        return row[0] if row else 0

    def backfill_groups(self, playlist):
        return {row[0] for row in self.db.execute(
            "select id from track_groups where playlist=? and backfill=1", (playlist,))}

    # --- songs that could not be added yet
    def lookups(self, playlist):
        """{(group, service): (status, next try)}"""
        return {(r["group_id"], r["service"]): (r["status"], r["next_at"]) for r in self.db.execute(
            "select l.* from lookups l join track_groups g on g.id=l.group_id where g.playlist=?", (playlist,))}

    def set_lookup(self, group, service, status, retry=False):
        row = self.db.execute("select tries from lookups where group_id=? and service=? and status=?",
                              (group, service, status)).fetchone()
        tries = (row[0] if row else 0) + 1
        days, most = self.YOUTUBE_RETRY if service == "youtube" else (self.SEARCH_DAYS, self.MISSING_TRIES)
        next_at = int(time.time() + days * DAY) if retry and tries < most else None
        self.db.execute("insert or replace into lookups values(?,?,?,?,?)", (group, service, status, tries, next_at))

    # --- permission to copy a whole existing collection
    def allow_fill(self, playlist):
        self.db.execute("insert or ignore into fills values(?)", (playlist,))

    def fill_allowed(self, playlist):
        return bool(self.db.execute("select 1 from fills where playlist=?", (playlist,)).fetchone())

    # --- unsure matches
    def propose(self, playlist, group, service, track, reasons):
        with self.transaction():  # only one pending proposal per song and service
            self.db.execute("update approvals set status=? where group_id=? and service=? and track_id<>? and status=?",
                            (SUPERSEDED, group, service, track["id"], PENDING))
            self.db.execute("insert into approvals(playlist,group_id,service,track_id,track,reasons,status) "
                            "values(?,?,?,?,?,?,?) on conflict do update set status=excluded.status "
                            "where status='superseded'",
                            (playlist, group, service, track["id"], dump(track), reasons, PENDING))
            self.set_lookup(group, service, "unsure")

    def _approvals(self, where, values):
        return [{**dict(row), "track": json.loads(row["track"])}
                for row in self.db.execute(f"select * from approvals where {where} order by id", values)]

    def pending(self):
        return self._approvals("status=?", (PENDING,))

    def approval(self, number):
        return next(iter(self._approvals("id=?", (number,))), None)

    def answer(self, item, status):
        with self.transaction():
            self.db.execute("update approvals set status=? where id=?", (status, item["id"]))
            if status == REJECTED:  # look for another match next time
                self.db.execute("delete from lookups where group_id=? and service=?",
                                (item["group_id"], item["service"]))

    def rejected_ids(self, group, service):
        return {a["track_id"] for a in self._approvals("group_id=? and service=? and status=?",
                                                       (group, service, REJECTED))}
