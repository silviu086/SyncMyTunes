"""What the program remembers (SQLite): searches, YouTube usage, track groups, approvals, journal."""
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone

PENDING, APPROVED, REJECTED, SUPERSEDED = "pending", "approved", "rejected", "superseded"


def dump(value):
    return json.dumps(value, ensure_ascii=False)


class Storage:
    SEARCH_DAYS = 7  # how long the same search is not repeated

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            create table if not exists searches(service text, query text, at integer, results text,
                                                primary key(service, query));
            create table if not exists usage(day text primary key, searches integer);
            create table if not exists track_groups(id integer primary key autoincrement, playlist text);
            create table if not exists members(playlist text, group_id integer, service text, track_id text,
                                               track text, primary key(group_id, service));
            create table if not exists approvals(id integer primary key autoincrement, playlist text,
                                                 group_id integer, service text, track_id text, track text,
                                                 reasons text, status text, unique(group_id, service, track_id));
            create table if not exists journal(at text, playlist text, service text, track_id text, track text);""")

    def close(self):
        self.db.close()

    # --- searches and the YouTube daily limit
    def cached_search(self, service, query):
        row = self.db.execute("select results from searches where service=? and query=? and at>?",
                              (service, query, time.time() - self.SEARCH_DAYS * 86400)).fetchone()
        return json.loads(row[0]) if row else None

    def save_search(self, service, query, tracks):
        with self.db:
            self.db.execute("insert or replace into searches values(?,?,?,?)",
                            (service, query, int(time.time()), dump(tracks)))

    @staticmethod
    def quota_day():  # Google resets the limit at midnight on the US west coast
        return datetime.now(timezone(timedelta(hours=-8))).date().isoformat()

    def searches_today(self):
        row = self.db.execute("select searches from usage where day=?", (self.quota_day(),)).fetchone()
        return row[0] if row else 0

    def count_search(self):
        with self.db:
            self.db.execute("insert into usage values(?,1) on conflict(day) do update set searches=searches+1",
                            (self.quota_day(),))

    # --- groups: the same song on several services
    def new_group(self, playlist):
        with self.db:
            return self.db.execute("insert into track_groups(playlist) values(?)", (playlist,)).lastrowid

    def set_member(self, playlist, group, service, track):
        with self.db:
            self.db.execute("insert or replace into members values(?,?,?,?,?)",
                            (playlist, group, service, track["id"], dump(track)))
            self.db.execute("update approvals set status=? where group_id=? and service=? and status=?",
                            (SUPERSEDED, group, service, PENDING))

    def find_group(self, playlist, service, track_id):
        row = self.db.execute("select group_id from members where playlist=? and service=? and track_id=?",
                              (playlist, service, track_id)).fetchone()
        return row[0] if row else None

    def groups(self, playlist):
        """{group: {service: track}}"""
        result = {}
        for row in self.db.execute("select * from members where playlist=? order by group_id", (playlist,)):
            result.setdefault(row["group_id"], {})[row["service"]] = json.loads(row["track"])
        return result

    # --- unsure matches
    def propose(self, playlist, group, service, track, reasons):
        with self.db:  # only one pending proposal per song and service
            self.db.execute("update approvals set status=? where group_id=? and service=? and track_id<>? and status=?",
                            (SUPERSEDED, group, service, track["id"], PENDING))
            self.db.execute("insert into approvals(playlist,group_id,service,track_id,track,reasons,status) "
                            "values(?,?,?,?,?,?,?) on conflict do update set status=excluded.status "
                            "where status='superseded'",
                            (playlist, group, service, track["id"], dump(track), reasons, PENDING))

    def _approvals(self, where, values):
        return [{**dict(row), "track": json.loads(row["track"])}
                for row in self.db.execute(f"select * from approvals where {where} order by id", values)]

    def pending(self):
        return self._approvals("status=?", (PENDING,))

    def approval(self, number):
        return next(iter(self._approvals("id=?", (number,))), None)

    def answer(self, number, status):
        with self.db:
            self.db.execute("update approvals set status=? where id=?", (status, number))

    def rejected_ids(self, group, service):
        return {a["track_id"] for a in self._approvals("group_id=? and service=? and status=?",
                                                       (group, service, REJECTED))}

    # --- what the program has added
    def log_added(self, playlist, service, track):
        with self.db:
            self.db.execute("insert into journal values(?,?,?,?,?)",
                            (datetime.now().isoformat(" ", "seconds"), playlist, service, track["id"], dump(track)))

    def added(self, playlist):
        return [dict(row) for row in self.db.execute("select * from journal where playlist=?", (playlist,))]
