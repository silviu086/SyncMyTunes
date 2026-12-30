"""Keeps one playlist the same on all services. Only adds; never removes.

Every song belongs to a group: the same song on each service. Groups are
remembered, so a track added by the program is not mistaken for a new one,
and a track the user removed is not put back.
"""
from .matching import MISSING, SURE, choose, compare, search_text
from .services import UNAVAILABLE, ReconnectNeeded, SyncError
from .storage import APPROVED, PENDING, REJECTED

EXISTS, DJ_SET = "exists", "dj set"
DJ_SET_LENGTH = 900  # seconds


def format_duration(seconds):
    return "?" if seconds is None else f"{seconds // 60}:{seconds % 60:02}"


def describe(track):
    artists = "" if track["channel"] is not None else (", ".join(track["artists"]) or "?") + " - "
    channel = f" / channel {track['channel']}" if track["channel"] else ""
    return f"{artists}{track['title']}  [{format_duration(track['duration'])}]{channel}"


def find_playlist(service, name):
    found = [p for p in service.playlists() if p["name"].strip().casefold() == name.strip().casefold()]
    if not found:
        raise SyncError(f"there is no playlist named {name}")
    if len(found) > 1:
        raise SyncError(f"there are {len(found)} playlists named {name}; keep only one")
    return found[0]


def find_candidates(service, storage, config, track):
    """Search by ISRC first, then by text. Results are remembered."""
    def cached(query, run):
        results = storage.cached_search(service.name, query)
        if results is None:
            if service.name == "youtube":
                if storage.searches_today() >= config["youtube_searches_per_day"]:
                    raise SyncError("today's search limit is reached; the rest waits until tomorrow")
                storage.count_search()
            results = run()
            storage.save_search(service.name, query, results)
        return results

    if track["isrc"] and service.name != "youtube":
        results = cached("isrc:" + track["isrc"], lambda: service.search_isrc(track["isrc"]))
        if results:
            return results
    text, short = search_text(track), search_text(track, short=True)
    results = cached(text, lambda: service.search(text))
    if short != text and choose(track, results)["verdict"] == MISSING:  # second, simpler try
        results = results + cached(short, lambda: service.search(short))
    return results


class Engine:
    def __init__(self, config, services, storage, write=print):
        self.config, self.services, self.storage, self.write = config, services, storage, write
        self.problems = 0

    def _try(self, service, action):
        """A problem with one service must not stop the others."""
        try:
            return action()
        except ReconnectNeeded as error:
            self.write(f"{service.label}: {error} Run: python sync.py connect {service.name}")
        except SyncError as error:
            self.write(f"{service.label}: {error}")
        self.problems += 1
        return None

    def read(self, name):
        """{service: (playlist id, {track id: track})} for the services that answer"""
        result = {}
        for service in self.services.values():
            def load():
                playlist_id = find_playlist(service, name)["id"]
                return playlist_id, {t["id"]: t for t in service.tracks(playlist_id)
                                     if t["id"] and t["title"] not in UNAVAILABLE}
            loaded = self._try(service, load)
            if loaded:
                result[service.name] = loaded
        return result

    def link(self, name, lists):
        """Put every track of the playlists into a group."""
        for service, (_, tracks) in lists.items():
            for track in tracks.values():
                if self.storage.find_group(name, service, track["id"]):
                    continue
                chosen = None
                for group, members in self.storage.groups(name).items():
                    if service in members and members[service]["id"] in tracks:
                        continue  # this group already has a track present here
                    if any(compare(member, track)[0] == SURE for member in members.values()):
                        chosen = group
                        break
                self.storage.set_member(name, chosen or self.storage.new_group(name), service, track)

    def run(self, name, add):
        """Returns True when everything worked. Writes to the accounts only when add is True."""
        lists = self.read(name)
        if len(lists) < 2:
            self.write("Nothing to compare: fewer than two services answered.")
            return False
        self.link(name, lists)
        to_add, pending, missing, removed, added = {}, 0, 0, 0, 0
        for group, members in self.storage.groups(name).items():
            present = [m for s, m in members.items() if s in lists and m["id"] in lists[s][1]]
            if not present:
                continue
            source = max(present, key=lambda m: bool(m["isrc"]))
            for target, (_, tracks) in lists.items():
                service = self.services[target]
                if target in members:
                    if members[target]["id"] not in tracks:
                        removed += 1
                        self.write(f"  Removed from {service.label}, left as is: {describe(members[target])}")
                    continue
                match = self._try(service, lambda: self._find(service, group, source, tracks))
                if match is None:
                    continue
                if match["verdict"] == EXISTS:
                    self.storage.set_member(name, group, target, match["track"])
                elif match["verdict"] == SURE:
                    queue = to_add.setdefault(target, [])
                    if match["track"]["id"] not in [t["id"] for _, t in queue]:
                        queue.append((group, match["track"]))
                elif match["verdict"] == MISSING:
                    missing += 1
                    self.write(f"  Not found on {service.label}: {describe(source)}")
                elif match["verdict"] != DJ_SET:
                    pending += 1
                    self.storage.propose(name, group, target, match["track"], ", ".join(match["reasons"]))
        limit = self.config["max_adds_per_run"]
        for target, queue in to_add.items():
            service = self.services[target]
            if len(queue) > limit:
                self.write(f"{service.label}: {len(queue)} tracks to add; {limit} now, the rest next time")
            for group, track in queue[:limit]:
                if not add:
                    self.write(f"  WOULD ADD to {service.label}: {describe(track)}")
                elif not self._try(service, lambda: self._add(service, name, lists[target][0], group, track)):
                    break  # leave this service until the next run
                added += 1
        if add and added:
            self._verify(name, lists, to_add)
        self.write(f"\n{name}: {added} {'added' if add else 'to add'}, {pending} to approve, {missing} not found, "
                   f"{removed} removed by you." + ("" if add else " Nothing was added."))
        return not self.problems

    def _find(self, service, group, source, tracks):
        match = choose(source, tracks.values())
        if match["verdict"] == SURE:
            return {**match, "verdict": EXISTS}
        if (source["duration"] or 0) > DJ_SET_LENGTH:
            return {"verdict": DJ_SET}
        rejected = self.storage.rejected_ids(group, service.name)
        candidates = find_candidates(service, self.storage, self.config, source)
        match = choose(source, [c for c in candidates if c["id"] not in rejected])
        if match["verdict"] == SURE and match["track"]["id"] in tracks:
            match["verdict"] = EXISTS
        return match

    def _add(self, service, name, playlist_id, group, track):
        service.add(playlist_id, track["id"])
        self.storage.set_member(name, group, service.name, track)
        self.storage.log_added(name, service.name, track)
        self.write(f"  ADDED to {service.label}: {describe(track)}")
        return True

    def _verify(self, name, lists, to_add):
        """Read the playlists again and report any added track that does not show up."""
        logged = {(row["service"], row["track_id"]) for row in self.storage.added(name)}
        for target, queue in to_add.items():
            service = self.services[target]
            now = self._try(service, lambda: {t["id"] for t in service.tracks(lists[target][0])})
            for _, track in queue:
                if now is not None and (target, track["id"]) in logged and track["id"] not in now:
                    self.write(f"  WARNING, not visible yet on {service.label}: {describe(track)}")

    def answer(self, number, accept):
        """The user's answer to an unsure match."""
        item = self.storage.approval(number)
        if not item or item["status"] != PENDING:
            raise SyncError(f"there is nothing to approve with number {number}")
        if item["playlist"] not in self.config["playlists"]:
            raise SyncError(f"{item['playlist']} is not listed in config.json")
        service, name, track = self.services[item["service"]], item["playlist"], item["track"]
        if accept:
            playlist_id = find_playlist(service, name)["id"]
            if track["id"] in {t["id"] for t in service.tracks(playlist_id)}:
                self.storage.set_member(name, item["group_id"], service.name, track)
                self.write("  It was already in the playlist.")
            else:
                self._add(service, name, playlist_id, item["group_id"], track)
        else:
            self.write(f"  Rejected, will not ask again: {describe(track)}")
        self.storage.answer(number, APPROVED if accept else REJECTED)
