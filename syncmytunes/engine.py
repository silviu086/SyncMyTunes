"""Keeps playlists the same on all services. Adds by itself; removes only when asked.

check()  notices what changed in the playlists; it never searches or adds.
sync()   checks, then searches for the missing songs and adds the sure matches.

Every song belongs to a group: the same song on each service. Groups are
remembered, so a track added by the program is not mistaken for a new one,
and a track the user removed is not put back. removals() lists those, and the
user decides whether to remove them from the other services too.
"""
import math
import time
from functools import partial

from .matching import MISSING, SURE, choose, compare, parse, search_text
from .services import UNAVAILABLE, QuotaExceeded, ReconnectNeeded, SyncError
from .storage import ADDED, APP, APPROVED, PENDING, REJECTED, REMOVED

DJ_SET_LENGTH = 900  # seconds
CHUNK = 100          # songs looked up before the found ones are added
SEARCH_RESERVE = 10  # YouTube searches kept each day for newly added songs
PRINT_LIMIT = 30     # tracks listed one by one; larger numbers are only counted


class LimitReached(Exception):
    """Our own daily limit; the rest continues another day."""


def format_duration(seconds):
    return "?" if seconds is None else f"{seconds // 60}:{seconds % 60:02}"


def describe(track):
    artists = "" if track["channel"] is not None else (", ".join(track["artists"]) or "?") + " - "
    channel = f" / channel {track['channel']}" if track["channel"] else ""
    return f"{artists}{track['title']}  [{format_duration(track['duration'])}]{channel}"


def playlist_settings(config):
    """{playlist name: [services]}; an entry is a name or {"name": ..., "services": [...]}"""
    result = {}
    for entry in config["playlists"]:
        if isinstance(entry, str):
            entry = {"name": entry}
        result[entry["name"]] = entry.get("services") or ["spotify", "tidal", "youtube"]
    return result


def pick_playlist(playlists, name):
    found = [p for p in playlists if p["name"].strip().casefold() == name.strip().casefold()]
    if not found:
        raise SyncError(f"there is no playlist named {name}")
    if len(found) > 1:
        raise SyncError(f"there are {len(found)} playlists named {name}; keep only one")
    return found[0]


class TrackIndex:
    """Finds sure matches without comparing every track with every other one.

    A sure match has the same ISRC, or an equal title (with or without the
    text in brackets), so only those tracks need a full comparison.
    """

    def __init__(self):
        self.by_isrc, self.by_title = {}, {}

    @staticmethod
    def _titles(track):
        parsed = parse(track)
        return {parsed["title"], parsed["base"]}

    def add(self, track, value=None):
        if track["isrc"]:
            self.by_isrc.setdefault(track["isrc"], []).append((track, value))
        for title in self._titles(track):
            self.by_title.setdefault(title, []).append((track, value))

    def matches(self, track):
        """[(track, value)] of the sure matches, without duplicates"""
        near = list(self.by_isrc.get(track["isrc"], ())) if track["isrc"] else []
        for title in self._titles(track):
            near += self.by_title.get(title, ())
        seen, result = set(), []
        for other, value in near:
            if id(other) not in seen:
                seen.add(id(other))
                if compare(track, other)[0] == SURE:
                    result.append((other, value))
        return result


class Engine:
    def __init__(self, config, services, storage, write=print):
        self.config, self.services, self.storage, self.write = config, services, storage, write
        self.playlists = playlist_settings(config)
        self.problems = 0
        self.known = {}  # {(group, service): track} found earlier in another playlist
        self.disconnected = set()  # services that need a new sign-in
        self.stopped = set()  # services left alone for the rest of this run
        for service in services.values():
            service.meter = storage.spend
            service.counted = partial(storage.count_request, service.name)

    def _try(self, service, action):
        """A problem with one service must not stop the others. Returns None on failure."""
        try:
            return action()
        except LimitReached as limit:
            self.write(f"{service.label}: {limit}")
            self.stopped.add(service.name)
            return None
        except QuotaExceeded as error:
            self.storage.pause(service.name, error.wait)
            self.write(f"{service.label}: the service's limit is reached; continuing after "
                       f"{time.strftime('%d.%m %H:%M', time.localtime(time.time() + error.wait))}")
            self.stopped.add(service.name)
            return None
        except ReconnectNeeded as error:
            self.write(f"{service.label}: {error} Run: python sync.py connect {service.name}")
            self.stopped.add(service.name)
            self.disconnected.add(service.name)
        except SyncError as error:
            self.write(f"{service.label}: {error}")
        self.problems += 1
        return None

    def _usable(self, service):
        if service.name in self.stopped:
            return False
        until = self.storage.paused_until(service.name)
        if until:
            self.write(f"{service.label}: paused by the service's limit until "
                       f"{time.strftime('%d.%m %H:%M', time.localtime(until))}")
            self.stopped.add(service.name)
        return not until

    # ------------------------------------------------------------ what changed

    def check(self, thorough=False):
        """Reads only the playlists that changed. Returns ({playlist: {service: playlist id}}, changes).

        thorough: read YouTube playlists even when they look unchanged.
        """
        self.stopped.clear()
        ready, changes = {name: {} for name in self.playlists}, []
        for service in self.services.values():
            names = [name for name, services in self.playlists.items() if service.name in services]
            if not names or not self._usable(service):
                continue
            listing = self._try(service, service.playlists)
            if listing is None:
                continue
            for name in names:
                def load():
                    return self._load(service, name, pick_playlist(listing, name),
                                      thorough and service.name == "youtube")
                loaded = self._try(service, load)
                if service.name in self.stopped:
                    break
                if loaded:
                    ready[name][service.name], (added, removed) = loaded
                    changes += [(name, service.name, "added", t) for t in added]
                    changes += [(name, service.name, "removed", t) for t in removed]
        return ready, changes

    def _load(self, service, name, playlist, force):
        known = self.storage.snapshot(name, service.name)
        if known and not force and (known["playlist_id"], known["marker"]) == (playlist["id"], playlist["marker"]):
            self.storage.mark_checked(name, service.name)
            return playlist["id"], ([], [])
        durations = {i: t["duration"] for i, t in self.storage.contents(name, service.name).items() if t["duration"]}
        tracks = [t for t in service.tracks(playlist["id"], durations) if t["id"] and t["title"] not in UNAVAILABLE]
        return playlist["id"], self.storage.save_contents(name, service.name, playlist["id"], playlist["marker"], tracks)

    def overview(self):
        """The state of every playlist from local memory only: no requests."""
        result = []
        for name, services in self.playlists.items():
            contents = {s: self.storage.contents(name, s) for s in services}
            groups, lookups = self.storage.groups(name), self.storage.lookups(name)
            present = {g: m for g, m in groups.items() if any(t["id"] in contents.get(s, ()) for s, t in m.items())}
            for service in services:
                absent = [lookups.get((g, service), ("waiting",))[0] for g, m in present.items() if service not in m]
                snapshot = self.storage.snapshot(name, service)
                result.append({"playlist": name, "service": service, "count": len(contents[service]),
                               "checked": snapshot and snapshot["checked"], "waiting": absent.count("waiting"),
                               "unsure": absent.count("unsure"), "missing": absent.count("missing"),
                               "other": absent.count("long") + absent.count("failed"),
                               "removed": sum(service in m and m[service]["id"] not in contents[service]
                                              and lookups.get((g, service), ("",))[0] != "kept"
                                              for g, m in present.items()),
                               "paused_until": self.storage.paused_until(service)})
        return result

    def songs(self, name):
        """[(track, {service: here | removed | waiting | why it is not there})], newest first"""
        services = self.playlists[name]
        contents = {s: self.storage.contents(name, s) for s in services}
        lookups, result = self.storage.lookups(name), []
        for group, members in self.storage.groups(name).items():
            states = {}
            for service in services:
                status = lookups.get((group, service), (None,))[0]
                if service in members:
                    states[service] = "here" if members[service]["id"] in contents[service] else "removed"
                else:
                    states[service] = status or "waiting"
            if "here" in states.values():
                shown = next(members[s] for s in services if states[s] == "here")
                result.append((shown, states))
        return result[::-1]

    def days_left(self, waiting):
        """How many days YouTube's search limit needs for this many songs"""
        return math.ceil(waiting / max(1, self.config["youtube_searches_per_day"] - SEARCH_RESERVE))

    # ------------------------------------------------------------ sync

    def sync(self, add=False, fill=False):
        """Returns True when everything worked. Writes to the accounts only when add is True."""
        ready, changes = self.check(thorough=True)
        for name, service, kind, track in changes[:PRINT_LIMIT]:
            self.write(f"  You {kind} on {self.services[service].label}: {describe(track)}")
        if len(changes) > PRINT_LIMIT:
            self.write(f"  ... and {len(changes) - PRINT_LIMIT} more changes")
        for name in self.playlists:
            if len(ready[name]) < 2:
                self.write(f"{name}: nothing to compare, fewer than two services answered.")
                self.problems += 1
                continue
            self._sync_playlist(name, ready[name], add, fill)
        return not self.problems

    def _sync_playlist(self, name, ready, add, fill):
        contents = {s: self.storage.contents(name, s) for s in ready}
        with self.storage.transaction():
            self._link(name, contents)
        if fill and add:
            self.storage.allow_fill(name)
        unlimited = fill or self.storage.fill_allowed(name)
        for target, playlist_id in ready.items():
            service = self.services[target]
            with self.storage.transaction():
                tasks = self._tasks(name, target, contents)
            done = self._process(service, name, playlist_id, tasks, add, None if unlimited else
                                 self.config["max_adds_per_run"]) if tasks and service.name not in self.stopped else 0
            left = len(tasks) - done
            if left > 0:
                note = f"{service.label}: {left} songs of {name} are left for later runs"
                if target == "youtube":
                    note += f", about {self.days_left(left)} days"
                self.write(note + ("" if unlimited or service.name in self.stopped else ". To copy them all: python sync.py sync --add --fill"))
        self._summary(name, ready, add)

    def _link(self, name, contents):
        """Puts every track of the playlists into a group."""
        groups, index = self.storage.groups(name), TrackIndex()
        first_time = not groups
        for group, members in groups.items():
            for track in members.values():
                index.add(track, group)
        for service, tracks in contents.items():
            linked = self.storage.linked_ids(name, service)
            for track in tracks.values():
                if track["id"] in linked:
                    continue
                group = min((g for _, g in index.matches(track)
                             if service not in groups[g] or groups[g][service]["id"] not in tracks), default=None)
                if group is None:
                    group = self.storage.new_group(name, backfill=first_time)
                    groups[group] = {}
                groups[group][service] = track
                self.storage.set_member(name, group, service, track)
                index.add(track, group)

    def _tasks(self, name, target, contents):
        """[(is old collection, group, source track)] still to be found on target; new songs come first.

        Answers already known, from this or another playlist, are used without searching.
        """
        index = TrackIndex()
        for track in contents[target].values():
            index.add(track)
        lookups, backfill, tasks = self.storage.lookups(name), self.storage.backfill_groups(name), []
        for group, members in self.storage.groups(name).items():
            present = {s: t for s, t in members.items() if t["id"] in contents.get(s, ())}
            if target in members or not present:
                continue
            source = max(present.values(), key=lambda t: bool(t["isrc"]))
            existing = index.matches(source)
            if existing:
                self.storage.set_member(name, group, target, existing[0][0])
                continue
            status, next_at = lookups.get((group, target), (None, None))
            if status and (next_at is None or next_at > time.time()):
                continue
            if (source["duration"] or 0) > DJ_SET_LENGTH:
                self.storage.set_lookup(group, target, "long")
                continue
            for service, track in present.items():
                known = self.storage.known_match(service, track["id"], target)
                if known and known["id"] not in self.storage.rejected_ids(group, target):
                    self.known[group, target] = known
                    break
            tasks.append((group in backfill, group, source))
        return sorted(tasks, key=lambda task: task[:2])

    def _process(self, service, name, playlist_id, tasks, add, limit):
        """Looks songs up and adds the sure ones, chunk by chunk. Returns how many tasks were finished.

        limit: how many songs of the old collection to add; newly added songs are never limited.
        """
        done, found_total, found_old = 0, 0, 0
        size = CHUNK if limit is None else min(CHUNK, max(20, limit))
        for start in range(0, len(tasks), size):
            chunk, found = tasks[start:start + size], []
            if self._try(service, lambda: self._prefetch(service, chunk) or True) is None:
                break
            for old, group, source in chunk:
                if old and limit is not None and found_old >= limit:
                    break
                match = self._try(service, lambda: self._find(service, group, source, old))
                if match is None:
                    self.stopped.add(service.name)
                    break
                if match["verdict"] == SURE:
                    found.append((group, match["track"]))
                    found_total += 1
                    found_old += old
                    continue
                done += 1
                if match["verdict"] == MISSING:
                    self.storage.set_lookup(group, service.name, "missing", retry=True)
                    if found_total + done <= PRINT_LIMIT:
                        self.write(f"  Not found on {service.label}: {describe(source)}")
                else:
                    self.storage.propose(name, group, service.name, match["track"], ", ".join(match["reasons"]))
            if add:
                for position in range(0, len(found), service.add_batch):
                    batch = found[position:position + service.add_batch]
                    if self._try(service, lambda: self._add(service, name, playlist_id, batch)) is None:
                        self.stopped.add(service.name)
                        break
                    done += len(batch)
            else:
                for _, track in found[:PRINT_LIMIT]:
                    self.write(f"  WOULD ADD to {service.label}: {describe(track)}")
                done += len(found)
            if service.name in self.stopped or (limit is not None and found_old >= limit):
                break
        if add and found_total:
            self._verify(service, name, playlist_id)
        return done

    def _prefetch(self, service, chunk):
        """Looks up many ISRCs in one request where the service allows it."""
        if service.isrc_batch < 2:
            return
        codes = list(dict.fromkeys(s["isrc"] for _, g, s in chunk if s["isrc"] and (g, service.name) not in self.known))
        codes = [c for c in codes if self.storage.cached_search(service.name, "isrc:" + c) is None]
        for start in range(0, len(codes), service.isrc_batch):
            batch = codes[start:start + service.isrc_batch]
            found = service.search_isrcs(batch)
            with self.storage.transaction():
                for code in batch:
                    self.storage.save_search(service.name, "isrc:" + code, found.get(code, []))

    def _find(self, service, group, source, old):
        if (group, service.name) in self.known:
            return {"verdict": SURE, "track": self.known[group, service.name], "reasons": ["matched before"]}
        rejected = self.storage.rejected_ids(group, service.name)
        candidates = self._candidates(service, source, old, self.storage.lookup_tries(group, service.name))
        return choose(source, [c for c in candidates if c["id"] not in rejected])

    def _candidates(self, service, track, old=False, tries=0):
        """Search by ISRC first, then by text. Results are remembered.

        On YouTube an old song gets one search at a time: the simpler one waits for the next try.
        """
        def cached(query, run):
            results = self.storage.cached_search(service.name, query)
            if results is None:
                if service.name == "youtube":
                    allowed = self.config["youtube_searches_per_day"] - (SEARCH_RESERVE if old else 0)
                    if self.storage.usage_today()[0] >= allowed:
                        raise LimitReached("today's search limit is reached; the rest continues tomorrow")
                results = run()
                self.storage.save_search(service.name, query, results)
            return results

        if track["isrc"] and service.isrc_batch:
            results = cached("isrc:" + track["isrc"], lambda: service.search_isrcs([track["isrc"]]).get(track["isrc"], []))
            if results:
                return results
        text, short = search_text(track), search_text(track, short=True)
        if old and service.name == "youtube":
            query = short if tries else text
            return cached(query, lambda: service.search(query))
        results = cached(text, lambda: service.search(text))
        if short != text and choose(track, results)["verdict"] == MISSING:  # second, simpler try
            results = results + cached(short, lambda: service.search(short))
        return results

    def _add(self, service, name, playlist_id, batch):
        """batch: [(group, track)]. A track refused by the service does not block the others."""
        if service.name == "youtube" and self.storage.usage_today()[1] + 50 > self.config["youtube_units_per_day"]:
            raise LimitReached("today's limit for adding is reached; the rest continues tomorrow")
        ids = list(dict.fromkeys(track["id"] for _, track in batch))
        present = self.storage.contents(name, service.name)
        ids = [i for i in ids if i not in present]
        try:
            if ids:
                service.add(playlist_id, ids)
        except SyncError as error:
            if not error.refused:
                raise
            if len(batch) > 1:
                middle = len(batch) // 2
                return (self._add(service, name, playlist_id, batch[:middle])
                        and self._add(service, name, playlist_id, batch[middle:]))
            self.write(f"  {service.label} refused {describe(batch[0][1])}: {error}")
            self.storage.set_lookup(batch[0][0], service.name, "failed")
            return True
        with self.storage.transaction():
            for group, track in batch:
                self.storage.set_member(name, group, service.name, track)
                if track["id"] in ids:
                    ids.remove(track["id"])
                    self.storage.add_content(name, service.name, track)
                    self.storage.log(name, service.name, ADDED, APP, track)
        if len(batch) <= PRINT_LIMIT:
            for _, track in batch:
                self.write(f"  ADDED to {service.label}: {describe(track)}")
        else:
            self.write(f"  ADDED to {service.label}: {len(batch)} tracks")
        return True

    def _verify(self, service, name, playlist_id):
        """Reads the playlist again and reports added tracks that do not show up yet."""
        known = self.storage.contents(name, service.name)
        durations = {i: t["duration"] for i, t in known.items()}
        now = self._try(service, lambda: {t["id"] for t in service.tracks(playlist_id, durations)})
        if now is not None:
            absent = [t for i, t in known.items() if i not in now]
            for track in absent[:PRINT_LIMIT]:
                self.write(f"  WARNING, not visible yet on {service.label}: {describe(track)}")

    def _summary(self, name, ready, add):
        self.write(f"\n{name}" + ("" if add else "  (dry run, nothing was added)"))
        for row in self.overview():
            if row["playlist"] == name and row["service"] in ready:
                self.write("  " + format_row(row, self.services[row["service"]].label))

    # ------------------------------------------------------------ removing, on request

    def removals(self):
        """Songs the user removed from one service that are still on others.

        [{group, playlist, gone: {service: track}, left: {service: track}}]
        """
        result = []
        for name, services in self.playlists.items():
            contents = {s: self.storage.contents(name, s) for s in services if self.storage.snapshot(name, s)}
            lookups = self.storage.lookups(name)
            for group, members in self.storage.groups(name).items():
                members = {s: t for s, t in members.items() if s in contents}
                left = {s: t for s, t in members.items() if t["id"] in contents[s]}
                gone = {s: t for s, t in members.items()
                        if s not in left and lookups.get((group, s), ("",))[0] != "kept"}
                if gone and left:
                    result.append({"group": group, "playlist": name, "gone": gone, "left": left})
        return result

    def _removal(self, group):
        found = [item for item in self.removals() if item["group"] == group]
        if not found:
            raise SyncError(f"there is no removed song with number {group}")
        return found[0]

    def remove_everywhere(self, group):
        """Removes the song from the services that still have it. Call only after the user confirmed."""
        item, complete = self._removal(group), True
        for target, track in item["left"].items():
            service = self.services[target]

            def remove():
                service.remove(pick_playlist(service.playlists(), item["playlist"])["id"], [track["id"]])
                with self.storage.transaction():
                    self.storage.remove_content(item["playlist"], target, track)
                    self.storage.log(item["playlist"], target, REMOVED, APP, track)
                self.write(f"  REMOVED from {service.label}: {describe(track)}")
                return True
            complete &= bool(self._try(service, remove))
        if complete:  # forget the song, so adding it again later works as for a new one
            self.storage.delete_group(group)
        return complete

    def keep_elsewhere(self, group):
        """The song stays on the other services and is not asked about again."""
        for service in self._removal(group)["gone"]:
            self.storage.set_lookup(group, service, "kept")

    # ------------------------------------------------------------ answers

    def answer(self, number, accept):
        """The user's answer to an unsure match."""
        item = self.storage.approval(number)
        if not item or item["status"] != PENDING:
            raise SyncError(f"there is nothing to approve with number {number}")
        name, service, track = item["playlist"], self.services[item["service"]], item["track"]
        if name not in self.playlists:
            raise SyncError(f"{name} is not listed in config.json")
        if accept:
            playlist_id = pick_playlist(service.playlists(), name)["id"]
            if track["id"] in {t["id"] for t in service.tracks(playlist_id, {})}:
                self.storage.set_member(name, item["group_id"], service.name, track)
                self.write("  It was already in the playlist.")
            else:
                try:
                    self._add(service, name, playlist_id, [(item["group_id"], track)])
                except LimitReached as limit:
                    raise SyncError(str(limit))
        else:
            self.write(f"  Rejected, will not ask again: {describe(track)}")
        self.storage.answer(item, APPROVED if accept else REJECTED)


def format_row(row, label):
    parts = [f"{row['count']} tracks"]
    for key, text in (("waiting", "waiting"), ("unsure", "to approve"), ("missing", "not found"), ("other", "skipped"),
                      ("removed", "removed by you")):
        if row[key]:
            parts.append(f"{row[key]} {text}")
    if row["paused_until"]:
        parts.append(f"paused until {time.strftime('%d.%m %H:%M', time.localtime(row['paused_until']))}")
    return f"{label + ':':<9} " + ", ".join(parts)

