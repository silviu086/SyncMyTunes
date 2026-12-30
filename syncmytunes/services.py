"""Spotify, TIDAL and YouTube clients: sign in, read playlists, search, add and remove tracks.

Adding and removing playlist tracks are the only changes this module can make.
Removing is used only when the user asks for it.
"""
import base64
import hashlib
import json
import math
import os
import re
import secrets
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from . import __version__


class SyncError(Exception):
    """A problem described in words the user can act on."""
    refused = False  # True when the service rejected this particular request


class QuotaExceeded(SyncError):
    """The service wants no more requests for a while."""

    def __init__(self, wait):
        super().__init__(f"limit reached, try again in {math.ceil(wait / 60)} minutes")
        self.wait = wait


class ReconnectNeeded(SyncError):
    """The account has to be connected again."""


# ---------------------------------------------------------------- HTTP

def _certificates():
    """Python on macOS does not know the system's certificates; certifi brings its own."""
    try:
        import certifi
    except ImportError:
        return None
    return ssl.create_default_context(cafile=certifi.where())


CERTIFICATES = _certificates()


def request(url, form=None, headers=None, attempts=4, body=None, method=None):
    """GET, or POST when there is form data or a body (bytes). Returns (status, json)."""
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
    for attempt in range(attempts):
        req = urllib.request.Request(url, data=body, headers=dict(headers or {}), method=method)
        req.add_header("Accept", "application/json, application/vnd.api+json")
        req.add_header("User-Agent", f"SyncMyTunes/{__version__}")
        wait = 2 ** attempt
        try:
            with urllib.request.urlopen(req, timeout=30, context=CERTIFICATES) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            with error:
                text = error.read()
            try:
                data = json.loads(text)
            except ValueError:
                data = {}
            try:
                wait = int(error.headers.get("Retry-After") or wait)
            except ValueError:
                pass
            last = attempt == attempts - 1
            if error.code == 429 and (last or wait > 60 or b"QUOTA_EXCEEDED" in text):
                raise QuotaExceeded(max(wait, 60))
            if (error.code == 429 or error.code >= 500) and not last:
                time.sleep(min(wait, 60))
                continue
            return error.code, data
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            if attempt == attempts - 1:
                raise SyncError(f"cannot reach {urllib.parse.urlsplit(url).netloc}: "
                                f"{getattr(error, 'reason', error)}")
            time.sleep(wait)


def error_message(data):
    """The explanation inside any service's error response."""
    if not isinstance(data, dict):
        return ""
    error = data.get("error") or data.get("errors")
    if isinstance(error, list) and error and isinstance(error[0], dict):
        return str(error[0].get("detail") or error[0].get("title") or error[0].get("code") or "")
    if isinstance(error, dict):
        return str(error.get("message") or "")
    return " ".join(str(x) for x in (error, data.get("error_description")) if x)


def parse_duration(iso):
    """'PT1H2M58S' -> 3778"""
    match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)(?:\.\d+)?S)?)?", iso or "")
    if not match or not any(match.groups()):
        return None
    days, hours, minutes, seconds = (int(x or 0) for x in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


# ---------------------------------------------------------------- tokens

class TokenStore:
    """Access tokens, in a local file inside the secrets folder."""

    def __init__(self, folder):
        self.path = Path(folder).expanduser() / "tokens.json"

    def load(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except ValueError:
            raise SyncError(f"{self.path} is damaged. Delete it and connect the accounts again.")

    def remove(self, service):
        tokens = self.load()
        if tokens.pop(service, None):
            self._write(tokens)

    def save(self, service, token):
        self._write({**self.load(), service: token})

    def _write(self, tokens):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(tokens, file, indent=1)
        os.replace(temporary, self.path)


# ---------------------------------------------------------------- sign in

def wait_for_code(port, state, open_page, limit=300, cancelled=lambda: False):
    """Run a local server, open the sign-in page and return the authorization code."""
    result = {}

    class Callback(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if query.get("state", [""])[0] != state or not ("code" in query or "error" in query):
                status, text = 404, "Unknown page."
            else:
                result.update({k: v[0] for k, v in query.items()})
                status = 200
                text = "Done. You can close this page." if "code" in query else "Access was refused."
            page = f"<!doctype html><meta charset=utf-8><p style='font:20px sans-serif'>{text}".encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args):  # the address contains the code: never print it
            pass

    try:
        server = HTTPServer(("127.0.0.1", port), Callback)
    except OSError:
        raise SyncError(f"port {port} is used by another program; close it and try again")
    try:
        server.timeout = 1
        open_page()
        deadline = time.monotonic() + limit
        while not result and not cancelled() and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if not result and cancelled():
        raise SyncError("sign-in was cancelled")
    if not result:
        raise SyncError("no answer within 5 minutes; run the command again")
    if "error" in result:
        raise SyncError(f"sign-in failed: {result['error']} {result.get('error_description', '')}".strip())
    return result["code"]


class Service:
    name = label = authorize_url = token_url = api = scopes = ""
    callback_path = "/callback"
    authorize_extra = {}
    isrc_batch = 0  # how many ISRCs fit in one request; 0: no ISRC search
    add_batch = 1   # how many tracks can be added in one request
    counted = staticmethod(lambda: None)  # called for every API request
    cancelled = staticmethod(lambda: False)  # lets the app stop waiting for a sign-in
    meter = staticmethod(lambda searches=0, units=0: None)  # told about the use of limited services

    def __init__(self, config, tokens):
        self.config, self.tokens = config, tokens

    def client(self):
        """(client id, extra fields for token requests)"""
        return self.config[f"{self.name}_client_id"], {}

    def connect(self):
        client_id, extra = self.client()
        redirect = f"http://127.0.0.1:{self.config['port']}{self.callback_path}"
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(24)
        url = self.authorize_url + "?" + urllib.parse.urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": redirect,
            "scope": self.scopes, "state": state, "code_challenge_method": "S256",
            "code_challenge": challenge, **self.authorize_extra}, quote_via=urllib.parse.quote)

        def open_page():
            print(f"Opening the {self.label} page in your browser. If it does not appear, copy this address:\n{url}\n")
            webbrowser.open(url)

        code = wait_for_code(self.config["port"], state, open_page, cancelled=self.cancelled)
        self._fetch_token({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect,
                           "client_id": client_id, "code_verifier": verifier, **extra},
                          {"connected": int(time.time()), "scopes": self.scopes})

    def _fetch_token(self, form, previous):
        status, data = request(self.token_url, form)
        if status != 200 or "access_token" not in data:
            detail = error_message(data) or f"status {status}"
            if status in (400, 401):
                raise ReconnectNeeded(f"sign-in was not accepted ({detail}).")
            raise SyncError(detail)
        token = {**previous, "access": data["access_token"],
                 "expires": int(time.time()) + int(data.get("expires_in", 3600))}
        if data.get("refresh_token"):
            token["refresh"] = data["refresh_token"]
        self.tokens.save(self.name, token)
        return token

    def access_token(self, force_refresh=False):
        token = self.tokens.load().get(self.name)
        if not token:
            raise ReconnectNeeded("the account is not connected.")
        if force_refresh or token["expires"] < time.time() + 60:
            if not token.get("refresh"):
                raise ReconnectNeeded("the connection has expired.")
            client_id, extra = self.client()
            token = self._fetch_token({"grant_type": "refresh_token", "refresh_token": token["refresh"],
                                       "client_id": client_id, **extra}, token)
        return token["access"]

    def get(self, path, **params):
        """Authenticated GET, only ever to this service's API address."""
        url = path if path.startswith(self.api + "/") else self.api + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        for force_refresh in (False, True):
            self.counted()
            status, data = request(url, headers={"Authorization": "Bearer " + self.access_token(force_refresh)})
            if status != 401:
                break
        if status == 401:
            raise ReconnectNeeded("the connection is no longer accepted.")
        if status != 200:
            self._check_quota(status, data)
            raise SyncError(f"{error_message(data) or 'error'} (status {status})")
        return data

    def ensure_private(self, playlist_id):
        """Makes a new playlist private when the service did not; False when that is not possible"""
        return True

    def _check_quota(self, status, data):
        """Hook for services that report a spent quota in their own way."""

    def send(self, method, path, payload=None, content_type="application/json", headers=None, **params):
        """Authenticated change. Never retried: a retry could add a track twice."""
        if (self.tokens.load().get(self.name) or {}).get("scopes") != self.scopes:
            raise ReconnectNeeded("connect again to allow changing playlists.")
        url = self.api + path + ("?" + urllib.parse.urlencode(params) if params else "")
        body = None if payload is None else json.dumps(payload).encode()
        self.counted()
        status, data = request(url, body=body, attempts=1, method=method, headers={
            "Authorization": "Bearer " + self.access_token(), "Content-Type": content_type, **(headers or {})})
        if status == 401:
            raise ReconnectNeeded("the connection is no longer accepted.")
        if status not in (200, 201, 204):
            self._check_quota(status, data)
            error = SyncError(f"the change was not accepted: {error_message(data) or 'error'} (status {status})")
            error.refused = status in (400, 404, 409, 422)
            raise error
        return data


def make_track(id, title, artists, duration, isrc=None, added=None, channel=None):
    """channel: the YouTube channel name; None on the other services"""
    return {"id": id, "title": title, "artists": artists, "duration": duration,
            "isrc": isrc, "added": added, "channel": channel}


DAY = 86400
UNAVAILABLE = ("Private video", "Deleted video", "(unavailable)")


# ---------------------------------------------------------------- services

class Spotify(Service):
    name, label = "spotify", "Spotify"
    authorize_url = "https://accounts.spotify.com/authorize"
    token_url = "https://accounts.spotify.com/api/token"
    api = "https://api.spotify.com/v1"
    scopes = "playlist-read-private playlist-read-collaborative playlist-modify-private playlist-modify-public"
    isrc_batch, add_batch = 1, 100

    def _items(self, path, **params):
        page = self.get(path, **params)
        while True:
            yield from page.get("items") or []
            if not page.get("next"):
                return
            page = self.get(page["next"])

    def playlists(self):
        return [{"id": p["id"], "name": p["name"], "count": (p.get("items") or p.get("tracks") or {}).get("total"),
                 "marker": p.get("snapshot_id")}
                for p in self._items("/me/playlists", limit=50) if p]

    def tracks(self, playlist_id, known_durations=None):
        result = []
        for entry in self._items(f"/playlists/{playlist_id}/items", limit=100):
            track = entry.get("item") or entry.get("track")
            if isinstance(track, dict) and track.get("type", "track") == "track":
                result.append(self._track(track, entry.get("added_at")))
        return result

    @staticmethod
    def _track(t, added=None):
        return make_track(t.get("id"), t["name"], [a["name"] for a in t.get("artists") or []],
                          round((t.get("duration_ms") or 0) / 1000) or None,
                          (t.get("external_ids") or {}).get("isrc"), added)

    def search(self, text):
        data = self.get("/search", q=text, type="track", limit=10)
        return [self._track(t) for t in (data.get("tracks") or {}).get("items") or [] if t]

    def search_isrcs(self, codes):
        """{isrc: [tracks]}"""
        return {code: [t for t in self.search("isrc:" + code) if t["isrc"] == code] for code in codes}

    def add(self, playlist_id, track_ids):
        self.send("POST", f"/playlists/{playlist_id}/items", {"uris": [f"spotify:track:{i}" for i in track_ids]})

    def create(self, name):
        """Makes a private playlist and returns its id"""
        return self.send("POST", "/me/playlists", {
            "name": name, "public": False, "description": "Made with SyncMyTunes"})["id"]

    def ensure_private(self, playlist_id):
        """Spotify may make a playlist public even when a private one was asked for"""
        if self.get(f"/playlists/{playlist_id}").get("public"):
            self.send("PUT", f"/playlists/{playlist_id}", {"public": False})
            return not self.get(f"/playlists/{playlist_id}").get("public")
        return True

    def remove(self, playlist_id, track_ids):
        self.send("DELETE", f"/playlists/{playlist_id}/items",
                  {"items": [{"uri": f"spotify:track:{i}"} for i in track_ids]})


class Tidal(Service):
    name, label = "tidal", "Tidal"
    authorize_url = "https://login.tidal.com/authorize"
    token_url = "https://auth.tidal.com/v1/oauth2/token"
    api = "https://openapi.tidal.com/v2"
    scopes = "playlists.read playlists.write search.read"
    isrc_batch, add_batch = 20, 50

    def _pages(self, path, **params):
        page = self.get(path, countryCode=self.config["country"], **params)
        while True:
            yield page
            following = (page.get("links") or {}).get("next")
            if not following:
                return
            page = self.get(following[3:] if following.startswith("/v2/") else following)

    @staticmethod
    def _included(page):
        return {(x["type"], x["id"]): x for x in page.get("included") or []}

    def playlists(self):
        return [{"id": p["id"], "name": p["attributes"]["name"], "count": p["attributes"].get("numberOfItems"),
                 "marker": p["attributes"].get("lastModifiedAt")}
                for page in self._pages("/playlists", **{"filter[owners.id]": "me"}) for p in page.get("data") or []]

    def tracks(self, playlist_id, known_durations=None):
        result = []
        for page in self._pages(f"/playlists/{playlist_id}/relationships/items", include="items,items.artists"):
            included = self._included(page)
            result += [self._track(x, included, (x.get("meta") or {}).get("addedAt")) for x in page.get("data") or []]
        return result

    @staticmethod
    def _track(ref, included, added=None):
        resource = included.get((ref["type"], ref["id"])) or ref
        attributes = resource.get("attributes") or {}
        title = attributes.get("title") or "(unavailable)"
        if attributes.get("version"):
            title += f" ({attributes['version']})"
        links = ((resource.get("relationships") or {}).get("artists") or {}).get("data") or []
        artists = [((included.get((a["type"], a["id"])) or {}).get("attributes") or {}).get("name") for a in links]
        return make_track(ref["id"], title, [a for a in artists if a], parse_duration(attributes.get("duration")),
                          attributes.get("isrc"), added)

    def search(self, text):
        page = self.get("/searchResults", **{"filter[query]": text, "include": "tracks,tracks.artists",
                                             "countryCode": self.config["country"]})
        included = self._included(page)
        data = page.get("data") or {}
        if isinstance(data, list):
            data = data[0]
        links = ((data.get("relationships") or {}).get("tracks") or {}).get("data") or []
        return [self._track(x, included) for x in links[:10] if (x["type"], x["id"]) in included]

    def search_isrcs(self, codes):
        """{isrc: [tracks]}"""
        page = self.get("/tracks", **{"filter[isrc]": ",".join(codes), "include": "artists",
                                      "countryCode": self.config["country"]})
        included, result = self._included(page), {}
        for resource in page.get("data") or []:
            track = self._track(resource, included)
            result.setdefault(track["isrc"], []).append(track)
        return result

    def add(self, playlist_id, track_ids):
        self.send("POST", f"/playlists/{playlist_id}/relationships/items",
                  {"data": [{"id": i, "type": "tracks"} for i in track_ids], "meta": {"onDuplicates": "SKIP"}},
                  content_type="application/vnd.api+json", headers={"Idempotency-Key": secrets.token_hex(16)})

    def create(self, name):
        """Makes a playlist that only people with the link can see and returns its id"""
        return self.send("POST", "/playlists", {"data": {"type": "playlists", "attributes": {
            "name": name, "accessType": "UNLISTED"}}}, content_type="application/vnd.api+json",
            headers={"Idempotency-Key": secrets.token_hex(16)})["data"]["id"]

    def remove(self, playlist_id, track_ids):
        path = f"/playlists/{playlist_id}/relationships/items"
        entries = [{"id": x["id"], "type": x["type"], "meta": {"itemId": x["meta"]["itemId"]}}
                   for page in self._pages(path) for x in page.get("data") or [] if x["id"] in track_ids]
        for start in range(0, len(entries), 50):
            self.send("DELETE", path, {"data": entries[start:start + 50]}, content_type="application/vnd.api+json",
                      headers={"Idempotency-Key": secrets.token_hex(16)})


class YouTube(Service):
    name, label = "youtube", "YouTube"
    authorize_url = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url = "https://oauth2.googleapis.com/token"
    api = "https://www.googleapis.com/youtube/v3"
    scopes = "https://www.googleapis.com/auth/youtube"
    callback_path = ""
    authorize_extra = {"access_type": "offline", "prompt": "consent"}

    def client(self):
        path = Path(self.config["secrets_dir"]).expanduser() / self.config["google_client_file"]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))["installed"]
            return data["client_id"], {"client_secret": data["client_secret"]}
        except FileNotFoundError:
            raise SyncError(f"the Google client file is missing: {path}")
        except (ValueError, KeyError):
            raise SyncError(f"{path} is not the file of a Google desktop app")

    def get(self, path, **params):
        self.meter(searches=1) if path == "/search" else self.meter(units=1)
        return super().get(path, **params)

    def _check_quota(self, status, data):
        reasons = {e.get("reason") for e in ((data.get("error") or {}).get("errors") or [])}
        if status == 403 and reasons & {"quotaExceeded", "dailyLimitExceeded"}:
            now = datetime.now(timezone(timedelta(hours=-8)))  # the limit resets at midnight, US west coast
            raise QuotaExceeded(DAY - (now.hour * 3600 + now.minute * 60 + now.second) + 60)

    def _items(self, path, **params):
        while True:
            page = self.get(path, maxResults=50, **params)
            yield from page.get("items") or []
            if not page.get("nextPageToken"):
                return
            params["pageToken"] = page["nextPageToken"]

    def playlists(self):
        return [{"id": p["id"], "name": p["snippet"]["title"], "count": (p.get("contentDetails") or {}).get("itemCount"),
                 "marker": f"{p.get('etag')}:{(p.get('contentDetails') or {}).get('itemCount')}"}
                for p in self._items("/playlists", part="snippet,contentDetails", mine="true")]

    def tracks(self, playlist_id, known_durations=None):
        entries = list(self._items("/playlistItems", part="snippet,contentDetails", playlistId=playlist_id))
        ids = [e["contentDetails"]["videoId"] for e in entries]
        durations = dict(known_durations or {})
        unknown = [i for i in dict.fromkeys(ids) if i not in durations]
        for start in range(0, len(unknown), 50):
            for video in self.get("/videos", part="contentDetails", id=",".join(unknown[start:start + 50])).get("items") or []:
                durations[video["id"]] = parse_duration((video.get("contentDetails") or {}).get("duration"))
        result = []
        for entry, video_id in zip(entries, ids):
            snippet = entry["snippet"]
            channel = snippet.get("videoOwnerChannelTitle") or ""
            artist = re.sub(r" - Topic$", "", channel)
            result.append(make_track(video_id, snippet["title"], [artist] if artist else [], durations.get(video_id),
                                     None, snippet.get("publishedAt"), channel))
        return result

    def search(self, text):
        data = self.get("/search", part="id", q=text, type="video", maxResults=10, regionCode=self.config["country"])
        ids = [x["id"]["videoId"] for x in data.get("items") or []]
        if not ids:
            return []
        videos = {v["id"]: v for v in
                  self.get("/videos", part="snippet,contentDetails", id=",".join(ids)).get("items") or []}
        return [make_track(i, v["snippet"]["title"], [], parse_duration(v["contentDetails"].get("duration")),
                           channel=v["snippet"].get("channelTitle") or "")
                for i in ids if (v := videos.get(i))]

    def add(self, playlist_id, track_ids):
        for track_id in track_ids:
            self.meter(units=50)
            self.send("POST", "/playlistItems", {"snippet": {"playlistId": playlist_id, "resourceId": {
                "kind": "youtube#video", "videoId": track_id}}}, part="snippet")

    def create(self, name):
        """Makes a private playlist and returns its id"""
        self.meter(units=50)
        return self.send("POST", "/playlists", {"snippet": {"title": name}, "status": {"privacyStatus": "private"}},
                         part="snippet,status")["id"]

    def remove(self, playlist_id, track_ids):
        entries = [e["id"] for e in self._items("/playlistItems", part="id,contentDetails", playlistId=playlist_id)
                   if e["contentDetails"]["videoId"] in track_ids]
        for entry_id in entries:
            self.meter(units=50)
            self.send("DELETE", "/playlistItems", id=entry_id)


SERVICES = {c.name: c for c in (Spotify, Tidal, YouTube)}
