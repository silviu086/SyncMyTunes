"""Service clients against a simulated server."""
import contextlib
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from syncmytunes import cli, services


class Fake(BaseHTTPRequestHandler):
    requests, tokens, posted, statuses = [], [], [], {}

    def log_message(self, *a):
        pass

    def reply(self, status, j, **headers):
        body = json.dumps(j).encode()
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self.path.startswith("/token"):
            u = urllib.parse.urlsplit(self.path)
            self.posted.append((u.path, u.query, self.headers["Content-Type"],
                                json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            code = self.statuses.get("POST", [])
            return self.reply(code.pop(0) if code else 201, {})
        d = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        self.tokens.append(d)
        if d.get("refresh_token") == "dead":
            return self.reply(400, {"error": "invalid_grant"})
        r = {"access_token": f"A{len(self.tokens)}", "expires_in": 3600}
        if d["grant_type"] == "authorization_code":
            r["refresh_token"] = "R1"
        self.reply(200, r)

    def do_DELETE(self):
        u = urllib.parse.urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        self.posted.append(("DELETE " + u.path, u.query, json.loads(self.rfile.read(length) or b"null")))
        self.reply(200, {})

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        self.requests.append((u.path, q, self.headers.get("Authorization")))
        code = self.statuses.get(u.path, [])
        if code:
            return self.reply(code.pop(0), {"error": {"message": "x"}}, Retry_After="0")
        base = f"http://127.0.0.1:{self.server.server_port}"
        if u.path == "/sp/me/playlists":
            if "offset" in q:
                return self.reply(200, {"items": [{"id": "p2", "name": "Other", "items": {"total": 1}}], "next": None})
            return self.reply(200, {"items": [{"id": "p1", "name": "New music", "items": {"total": 2}}],
                                      "next": base + "/sp/me/playlists?offset=50"})
        if u.path == "/sp/playlists/p1/items":
            return self.reply(200, {"next": None, "items": [
                {"added_at": "z", "item": {"type": "track", "id": "t1", "name": "Dragoste", "duration_ms": 200400,
                 "artists": [{"name": "Ștefan"}, {"name": "B"}], "external_ids": {"isrc": "ROX1"}}},
                {"item": None}, {"item": {"type": "episode", "id": "e", "name": "podcast"}}]})
        if u.path == "/ti/playlists":
            return self.reply(200, {"data": [{"id": "x", "type": "playlists",
                                "attributes": {"name": "new music ", "numberOfItems": 2}}], "links": {}})
        if u.path == "/ti/playlists/x/relationships/items":
            if "page[cursor]" in q:
                return self.reply(200, {"data": [{"id": "9", "type": "tracks"}], "links": {}})
            return self.reply(200, {
                "data": [{"id": "7", "type": "tracks", "meta": {"addedAt": "z", "itemId": "i7"}}],
                "included": [
                    {"id": "7", "type": "tracks", "attributes": {"title": "T", "version": "Remix",
                     "duration": "PT2M58S", "isrc": "US1"},
                     "relationships": {"artists": {"data": [{"id": "3", "type": "artists"}]}}},
                    {"id": "3", "type": "artists", "attributes": {"name": "Art"}}],
                "links": {"next": "/playlists/x/relationships/items?page%5Bcursor%5D=c"}})
        if u.path == "/yt/playlists":
            return self.reply(200, {"items": [{"id": "y", "snippet": {"title": "New music"},
                                                 "contentDetails": {"itemCount": 51}}]})
        if u.path == "/yt/playlistItems":
            r = range(50) if "pageToken" not in q else range(50, 51)
            j = {"items": [{"snippet": {"title": f"V{i}", "videoOwnerChannelTitle": "Channel - Topic"},
                            "id": f"e{i}", "contentDetails": {"videoId": f"v{i}"}} for i in r]}
            if "pageToken" not in q:
                j["nextPageToken"] = "n"
            return self.reply(200, j)
        if u.path == "/yt/videos":
            return self.reply(200, {"items": [{"id": i, "contentDetails": {"duration": "PT1H1S"}}
                                                for i in q["id"].split(",") if i != "v50"]})
        self.reply(404, {"error": {"message": "missing " + u.path}})


class ServiceTests(unittest.TestCase):
    def setUp(self):
        Fake.requests, Fake.tokens, Fake.posted, Fake.statuses = [], [], [], {}
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.srv.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        (self.folder / "google.json").write_text(json.dumps(
            {"installed": {"client_id": "gid", "client_secret": "gsec"}}))
        with ThreadingHTTPServer(("127.0.0.1", 0), Fake) as free:
            port = free.server_port
        self.cfg = {"playlists": ["New music"], "secrets_dir": tmp.name, "google_client_file": "google.json",
                    "port": port, "country": "RO", "spotify_client_id": "sid", "tidal_client_id": "tid"}
        self.j = services.TokenStore(tmp.name)
        b = f"http://127.0.0.1:{self.srv.server_port}"
        self.s = {}
        for n, c in services.SERVICES.items():
            o = self.s[n] = c(self.cfg, self.j)
            o.api, o.token_url = f"{b}/{n[0]}{'p' if n == 'spotify' else 'i' if n == 'tidal' else 't'}", b + "/token"
            self.j.save(n, {"access": "A0", "refresh": "R0", "expires": time.time() + 999, "connected": 1,
                            "scopes": o.scopes})

    def browser(self, **answer):
        """Simulated browser: a forged callback first, then the real one."""
        def open_page(url):
            self.q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))

            def f():
                r = self.q["redirect_uri"]
                for p in ({"code": "forged", "state": "wrong"}, {"state": self.q["state"], **answer}):
                    try:
                        urllib.request.urlopen(r + "?" + urllib.parse.urlencode(p), timeout=5).read()
                    except urllib.error.HTTPError as e:
                        e.close()
            threading.Thread(target=f, daemon=True).start()
        return mock.patch("webbrowser.open", open_page)

    def test_connect(self):
        for n, s in self.s.items():
            with self.subTest(n), self.browser(code="C"), contextlib.redirect_stdout(io.StringIO()):
                s.connect()
                d = Fake.tokens[-1]
                self.assertEqual(d["code"], "C")
                self.assertEqual(d["redirect_uri"], self.q["redirect_uri"])
                import base64, hashlib
                self.assertEqual(self.q["code_challenge"], base64.urlsafe_b64encode(
                    hashlib.sha256(d["code_verifier"].encode()).digest()).decode().rstrip("="))
                self.assertEqual("client_secret" in d, n == "youtube")
                self.assertEqual(self.j.load()[n]["refresh"], "R1")

    def test_refused(self):
        with self.browser(error="access_denied"), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(services.SyncError, "access_denied"):
                self.s["spotify"].connect()
        self.assertEqual(Fake.tokens, [])

    def test_add(self):
        for s in self.s.values():
            s.add("P", ["X"])
        sp, ti, yt = Fake.posted
        self.assertEqual((sp[0], sp[3]), ("/sp/playlists/P/items", {"uris": ["spotify:track:X"]}))
        self.assertEqual((ti[0], ti[2], ti[3]), ("/ti/playlists/P/relationships/items", "application/vnd.api+json",
                         {"data": [{"id": "X", "type": "tracks"}], "meta": {"onDuplicates": "SKIP"}}))
        self.assertEqual((yt[0], yt[1], yt[3]["snippet"]["resourceId"]["videoId"]), ("/yt/playlistItems", "part=snippet", "X"))

    def test_remove(self):
        self.s["spotify"].remove("p1", ["t1"])
        self.s["tidal"].remove("x", ["7"])
        self.s["youtube"].remove("y", ["v50"])
        self.assertEqual(Fake.posted, [
            ("DELETE /sp/playlists/p1/items", "", {"items": [{"uri": "spotify:track:t1"}]}),
            ("DELETE /ti/playlists/x/relationships/items", "",
             {"data": [{"id": "7", "type": "tracks", "meta": {"itemId": "i7"}}]}),
            ("DELETE /yt/playlistItems", "id=e50", None)])

    def test_new_spotify_playlist_is_made_private(self):
        spotify = self.s["spotify"]
        for answers, private, changes in (([True, False], True, 1), ([False], True, 0), ([True, True], False, 1)):
            replies = [{"public": a} for a in answers]
            with mock.patch.object(spotify, "get", side_effect=replies), mock.patch.object(spotify, "send") as send:
                self.assertEqual(spotify.ensure_private("P"), private)
            self.assertEqual(send.call_args_list, [mock.call("PUT", "/playlists/P", {"public": False})] * changes)

    def test_quota_errors(self):
        body = {"error": {"reason": "QUOTA_EXCEEDED", "message": "x"}}
        self.assertEqual(self.quota("spotify", 429, body, {"Retry-After": "7200"}), 7200)
        body = {"error": {"errors": [{"reason": "quotaExceeded"}], "message": "x"}}
        self.assertTrue(0 < self.quota("youtube", 403, body, {}) <= 86460)

    def quota(self, name, status, body, headers):
        error = urllib.error.HTTPError("u", status, "x", headers, io.BytesIO(json.dumps(body).encode()))
        with mock.patch("urllib.request.urlopen", side_effect=error), self.assertRaises(services.QuotaExceeded) as caught:
            self.s[name].playlists()
        return caught.exception.wait

    def test_add_is_never_retried(self):
        for code in (500, 403, 429):
            Fake.posted, Fake.statuses = [], {"POST": [code]}
            with self.assertRaises(services.SyncError):
                self.s["spotify"].add("P", ["X"])
            self.assertEqual(len(Fake.posted), 1)

    def test_missing_scope_asks_to_reconnect(self):
        self.j.save("spotify", {"access": "A0", "expires": time.time() + 999, "connected": 1})
        with self.assertRaisesRegex(services.ReconnectNeeded, "allow changing"):
            self.s["spotify"].add("P", ["X"])
        self.assertEqual(Fake.posted, [])

    def test_spotify(self):
        self.assertEqual([p["name"] for p in self.s["spotify"].playlists()], ["New music", "Other"])
        p, = self.s["spotify"].tracks("p1")
        self.assertEqual((p["title"], p["artists"], p["duration"], p["isrc"]), ("Dragoste", ["Ștefan", "B"], 200, "ROX1"))

    def test_tidal(self):
        a, b = self.s["tidal"].tracks("x")
        self.assertEqual((a["title"], a["artists"], a["duration"], a["isrc"]), ("T (Remix)", ["Art"], 178, "US1"))
        self.assertEqual(b["title"], "(unavailable)")

    def test_youtube(self):
        p = self.s["youtube"].tracks("y")
        self.assertEqual((len(p), p[0]["artists"], p[0]["duration"], p[50]["duration"]), (51, ["Channel"], 3601, None))

    def test_reinnoire(self):
        self.j.save("spotify", {"access": "A0", "refresh": "R0", "expires": 0, "connected": 1})
        self.s["spotify"].playlists()
        self.assertEqual(Fake.tokens[0]["refresh_token"], "R0")
        t = self.j.load()["spotify"]
        self.assertEqual((t["access"], t["refresh"], t["connected"]), ("A1", "R0", 1))

    def test_401_then_works(self):
        Fake.statuses["/sp/me/playlists"] = [401]
        self.s["spotify"].playlists()
        self.assertEqual(Fake.requests[1][2], "Bearer A1")

    def test_429_then_works(self):
        Fake.statuses["/sp/me/playlists"] = [429, 503]
        with mock.patch("time.sleep"):
            self.assertEqual(len(self.s["spotify"].playlists()), 2)

    def test_reconnect(self):
        self.j.save("tidal", {"access": "A0", "refresh": "dead", "expires": 0, "connected": 1})
        with self.assertRaises(services.ReconnectNeeded):
            self.s["tidal"].playlists()

    def test_show_continues_after_error(self):
        Fake.statuses["/sp/me/playlists"] = [403]
        output = io.StringIO()
        with mock.patch.object(cli, "load", lambda: (self.cfg, self.s)), contextlib.redirect_stdout(output):
            self.assertFalse(cli.run(["show"]))
        t = output.getvalue()
        self.assertIn("(status 403)", t)
        self.assertIn("Tidal / new music : 2 tracks", t)
        self.assertIn("YouTube / New music: 51 tracks", t)
        for secret in ("A0", "R0", "gsec"):
            self.assertNotIn(secret, t)

    def test_durations(self):
        for iso, s in (("PT2M58S", 178), ("PT1H", 3600), ("P1DT1S", 86401), ("", None), (None, None), ("PT30.5S", 30)):
            self.assertEqual(services.parse_duration(iso), s)


if __name__ == "__main__":
    unittest.main()
