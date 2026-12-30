"""Finding previews, with made-up Deezer answers."""
import unittest
from unittest import mock

from syncmytunes import preview
from syncmytunes.services import SyncError, make_track

SONG = make_track("1", "Poem", ["The Motans"], 220, "ISRC1")


def result(id, title, artist, duration=220):
    return {"id": id, "title": title, "artist": {"name": artist}, "duration": duration, "preview": f"p{id}", "link": "l"}


class PreviewTests(unittest.TestCase):
    def find(self, track, answers):
        self.asked = []

        def request(url, **_):
            self.asked.append(url)
            return 200, answers.pop(0)
        with mock.patch.object(preview, "request", request):
            return preview.find(track)

    def test_by_isrc(self):
        self.assertEqual(self.find(SONG, [{"preview": "x", "link": "l"}]), {"url": "x", "link": "l"})
        self.assertTrue(self.asked[0].endswith("/track/isrc:ISRC1"))

    def test_by_text_only_the_same_song(self):
        wrong, right = result(1, "Poem", "Someone Else"), result(2, "Poem (feat. X)", "The Motans")
        self.assertEqual(self.find(SONG, [{"error": {}}, {"data": [wrong, right]}])["url"], "p2")
        self.assertIsNone(self.find(SONG, [{"preview": ""}, {"data": [wrong]}]))

    def test_download_only_from_deezer(self):
        for url in ("http://cdnt-preview.dzcdn.net/x.mp3", "https://example.com/x.mp3", "https://dzcdn.net.example.com/x", "file:///x"):
            with self.assertRaises(SyncError):
                preview.download(url)


if __name__ == "__main__":
    unittest.main()
