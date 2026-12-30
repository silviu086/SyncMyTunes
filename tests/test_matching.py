"""Matching rules."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from syncmytunes.engine import Engine, LimitReached
from syncmytunes.matching import MISSING, SURE, UNSURE, choose, compare, search_text
from syncmytunes.storage import Storage


def m(artists, title, duration=200, isrc=None):  # Spotify or Tidal
    return {"id": title, "title": title, "artists": artists, "duration": duration, "isrc": isrc, "channel": None}


def y(title, channel, duration=200):
    return {"id": title, "title": title, "artists": [], "duration": duration, "isrc": None, "channel": channel}


POEM = m(["The Motans", "Irina Rimes"], "Poem", 220)


class Rules(unittest.TestCase):
    def check(self, expected, a, b):
        verdict, score, reasons = compare(a, b)
        self.assertEqual(verdict, expected, (a["title"], b["title"], score, reasons))

    def test_sure(self):
        for a, b in [
            (m(["A"], "X", 1, "I1"), m(["B"], "Y", 999, "I1")),
            (m(["Peter Tosh", "John Benitez"], "Johnny B. Goode - 2002 Remaster"), m(["Peter Tosh"], "Johnny B. Goode (2002 Remaster)")),
            (m(["Rafaga"], "Mentirosa", 195), m(["Ráfaga"], "Mentirosa", 192)),
            (m(["Ștefan Bănică"], "Fata"), m(["Stefan Banica"], "Fată")),
            (POEM, y("The Motans feat. Irina Rimes - POEM | Official Video", "Global Records", 232)),
            (POEM, y("Poem (feat. Irina Rimes)", "THE MOTANS - Topic", 221)),
            (y("Guess Who ✘ @Smiley - Totul Pe Nimic | Official Video", "Guess Who"), m(["Guess Who", "Smiley"], "Totul Pe Nimic")),
            (y("Lion Fiah & Kybba - CON TO ft. Fernandez (Official Video)", "Basshall Movement", 136), m(["Kybba", "Lion Fiah", "Fernandez"], "Con To", 135)),
            (m(["AWOLNATION"], "Sail (Unlimited Gravity Remix)"), m(["AWOLNATION", "Unlimited Gravity"], "Sail - Unlimited Gravity Remix")),
        ]:
            self.check(SURE, a, b)

    def test_other_versions_are_not_sure(self):
        for t in ("Poem (Remix)", "Poem (Live)", "Poem - Acoustic", "Poem (Sped Up)", "Poem (Slowed + Reverb)"):
            self.check(UNSURE, POEM, m(["The Motans"], t, 220))
        self.check(MISSING, m(["A"], "Sail (Unlimited Gravity Remix)"), m(["A"], "Sail (Alt Remix)"))
        self.check(SURE, m(["A"], "Song (Grandtheft & Diplo Trap Remix)"), m(["A"], "Song - Diplo + Grandtheft Remix"))
        self.check(UNSURE, POEM, y("The Motans feat. Irina Rimes - POEM (Live la Radio ZU)", "Radio ZU", 220))

    def test_real_world_cases(self):
        self.check(SURE, y("El Nino Feat. Irma- Trebuie să lupt (Videoclip Oficial)", "El Nino"), m(["El Nino", "Irma"], "Trebuie Sa Lupt"))
        self.check(MISSING, y("El Nino Feat. Irma- Trebuie să lupt (Videoclip Oficial)", "El Nino"), m(["Bulova"], "El Niño"))
        self.check(SURE, m(["Pink"], "What About Us"), m(["P!nk"], "What About Us"))
        self.check(SURE, y("Cristi Dules - Sper sa fii tu (Dansul Mirilor)", "Cristi Dules"), m(["Cristi Dules"], "Sper Sa Fii Tu"))
        self.check(UNSURE, m(["A"], "Long Title (Part One)"), m(["A"], "Long Title (Part Two)"))
        self.check(UNSURE, m(["A"], "Long Title (Part One)", 200), m(["A"], "Long Title", 260))
        self.check(SURE, m(["Oliver Heldens"], "Riverside 2099", 235), y("Oliver Heldens & Sidney Samson - Riverside 2099 (Official Music Video)", "Spinnin' Records", 212))
        self.check(UNSURE, m(["Oliver Heldens"], "Riverside 2099"), y("Riverside 2099 (Mixed)", "Oliver Heldens - Topic"))
        cover = y("Eminem - Love The Way You Lie ft. Rihanna ( cover by J.Fla )", "JFlaMusic")
        self.check(MISSING, cover, m(["Helenamaria"], "Love the Way You Lie (Eminem Feat. Rihanna Cover)"))
        self.assertEqual(search_text(m(["Den-Isa", "B"], "X (Y)"), short=True), "den isa x")
        self.assertEqual(choose(m(["Robert Toma"], "Voi Fi Acolo"), [y("Robert Toma - Voi Fi Acolo | Videoclip Oficial", "Global Records")])["verdict"], SURE)

    def test_rejected(self):
        self.check(MISSING, POEM, y("The Motans feat. Irina Rimes - POEM | Karaoke", "Karaoke Songs", 220))
        self.check(MISSING, m(["Bruno Mars"], "Just The Way You Are"), y("Bruno Mars - Just The Way You Are ( cover by J.Fla )", "JFlaMusic"))
        self.check(MISSING, POEM, m(["Alt Artist"], "Poem", 220))
        self.check(MISSING, POEM, m(["The Motans"], "Weekend", 220))

    def test_duration(self):
        self.check(SURE, POEM, m(["The Motans"], "Poem", 400))
        self.check(SURE, POEM, m(["The Motans"], "Poem", None))
        self.check(SURE, y("HUGEL - Stay Sexy (Extended Mix)", "4Ü Music Art", 349), m(["HUGEL", "LaBritney"], "Stay Sexy", 126))
        self.check(UNSURE, POEM, y("The Motans - Poem", "The Motans", 3600))
        self.check(UNSURE, POEM, y("The Motans - Poem", "The Motans", 30))
        self.check(UNSURE, POEM, m(["The Motans"], "Poem (Remix)", 220))

    def test_closest_version_wins(self):
        found = [m(["HUGEL"], "Stay Sexy", 126), m(["HUGEL"], "Stay Sexy - Extended", 349), m(["HUGEL"], "Stay Sexy", 180)]
        self.assertEqual(choose(m(["HUGEL"], "Stay Sexy (Extended Mix)", 349), found)["track"]["duration"], 349)
        self.assertEqual(choose(m(["HUGEL"], "Stay Sexy", 170), found)["track"]["duration"], 180)

    def test_different_guests(self):
        self.check(UNSURE, m(["B.U.G. Mafia", "Nico"], "Cine E Cu Noi"), m(["B.U.G. Mafia"], "Cine E Cu Noi (feat. Jasmine)"))

    def test_unofficial_channel(self):
        self.assertEqual(choose(POEM, [y("The Motans - Poem (LYRICS)", "Alexandru Balan", 220)])["verdict"], UNSURE)
        r = choose(POEM, [y("The Motans - Poem (versuri)", "X", 220), y("Poem", "The Motans - Topic", 221)])
        self.assertEqual((r["verdict"], r["track"]["channel"]), (SURE, "The Motans - Topic"))

    def test_no_candidates(self):
        self.assertEqual(choose(POEM, [])["verdict"], MISSING)

    def test_text_cautare(self):
        self.assertEqual(search_text(POEM), "the motans irina rimes poem")
        self.assertEqual(search_text(y("Guess Who ✘ @Smiley - Totul Pe Nimic | Official Video", "Guess Who")),
                         "guess who smiley totul pe nimic")
        self.assertEqual(search_text(y("HUGEL - Stay Sexy (Extended Mix)", "4Ü Music Art")), "hugel stay sexy extended")


class Limits(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.storage = Storage(Path(t.name) / "m.db")
        self.addCleanup(self.storage.close)

    def test_search_is_remembered_and_limited(self):
        s = mock.Mock(isrc_batch=0)
        s.name = "youtube"

        def search(text):
            s.meter(searches=1)
            return [y("Poem", "The Motans - Topic")]
        s.search.side_effect = search
        engine = Engine({"youtube_searches_per_day": 1, "playlists": []}, {"youtube": s}, self.storage)
        for _ in range(2):
            self.assertEqual(len(engine._candidates(s, POEM)), 1)
        self.assertEqual((s.search.call_count, self.storage.usage_today()[0]), (1, 1))
        with self.assertRaises(LimitReached):
            engine._candidates(s, m(["A"], "Other"))


if __name__ == "__main__":
    unittest.main()
