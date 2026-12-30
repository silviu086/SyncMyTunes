"""Decides whether two tracks are the same song. Makes no network requests."""
import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

SURE, UNSURE, MISSING = "sure", "unsure", "missing"

# Words that do not change which song it is (English and Romanian).
NOISE = re.compile(
    r"\b(official|oficial|video ?clip|videoclip|music video|lyrics? video|video|audio|lyrics?|versuri|"
    r"visuali[sz]er|hd|hq|4k|uhd|explicit|clean|remaster(ed)?|original (mix|version)|"
    r"radio (edit|mix|version)|album version|single version|full song|out now|new|hit|(19[5-9]|20[0-3])\d)\b")
# Versions that must not silently replace one another.
VARIANTS = [(name, re.compile(r"\b(" + words + r")\b")) for name, words in (
    ("karaoke", "karaoke|negativ"), ("cover", "cover|tribute"), ("instrumental", "instrumental"),
    ("sped up", "sped up|speed up|nightcore"), ("slowed", "slowed|slow version|reverb|8d"),
    ("live", "live|unplugged"), ("acoustic", "acustic|acoustic|acustico|acoustique|akustik"),
    ("mixed", "mixed"), ("extended", "extended|club version"), ("reaction", "reaction|tutorial|teaser|trailer"),
    ("remix", "remix|rmx|bootleg|mashup|mash up|flip|rework|vip|mix|edit"))]
NEVER_REPLACE = {"karaoke", "cover", "instrumental", "reaction"}
TOO_SHORT, TOO_LONG = 60, 900  # seconds
# Record labels and channels that publish officially. Other third-party channels need approval.
LABELS = ("globalrecords", "catmusic", "mediapromusic", "rotonmusic", "hahahaproduction", "bigman", "nekmusic",
          "spinninrecords", "armadamusic", "ultrarecords", "ultramusic", "warnermusic", "sonymusic", "universalmusic")
FEAT = r"\b(?:feat|ft|featuring)\b\.?"
DASHES = re.compile(r"[‐-―−]")
BRACKETS = re.compile(r"[(\[]([^()\[\]]*)[)\]]")


def simplify(text):
    """Lower case without accents or punctuation: 'Ștefan & Co.' -> 'stefan co'"""
    t = re.sub(r"(?<=\w)!(?=\w)", "i", text or "")          # P!nk
    t = re.sub(r"\$(?=[\w$])|(?<=\w)\$", "s", t)              # A$AP, Ca$$a
    t = unicodedata.normalize("NFKD", t.replace("’", "").replace("'", "")).casefold()
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.sub(r"[\W_]+", " ", t).split())


def compact(text):
    return simplify(text).replace(" ", "")


def split_artists(text):
    parts = re.split(rf"\s*(?:,|;|&|\+|/|✘|×|{FEAT}|\b(?:vs|x|si|și|and|with)\b\.?(?=\s))\s*",
                     text.replace("@", ""), flags=re.I)
    return [p.strip(" -.") for p in parts if p.strip(" -.")]


def split_title(title):
    """'Artist - Title' or 'Artist- Title' -> (artist, title); without a dash -> ('', title)"""
    parts = re.split(r"\s+-\s*|\s*-\s+", title, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[0].strip(), parts[1].strip()
    return "", title


def _version_info(segment):
    """What a piece of a title says: (variants, remixer words, is it only version info?)"""
    text = simplify(segment)
    cleaned = " ".join(NOISE.sub(" ", text).split())
    variants = {name for name, pattern in VARIANTS if pattern.search(cleaned)}
    if variants & {"extended", "live", "acoustic"} and not re.search(r"\b(remix|rmx|bootleg|mashup)\b", cleaned):
        variants.discard("remix")
    words = set()
    if "remix" in variants:
        words = set(cleaned.split()) - {"remix", "rmx", "mix", "edit", "the", "by", "extended", "version", "trap", "festival"}
    return variants, words, bool(variants) or cleaned != text


def parse(track):
    """Track -> artists, clean title, title without brackets, variants, remixer words. Do not modify."""
    return _parse(track["title"], tuple(track.get("artists") or ()), track.get("channel"))


@lru_cache(maxsize=100_000)
def _parse(title, artists, channel):
    title, artists = DASHES.sub("-", title), list(artists)
    variants, remixers = set(), set()

    def note(found):
        variants.update(found[0])
        remixers.update(found[1])
        return found[2]

    if channel is not None:  # YouTube: the artist is usually in the title
        if channel.endswith(" - Topic"):
            artists = [channel[:-8]]
        else:
            title, *rest = [part.strip() for part in title.split("|")]
            for part in rest:
                note(_version_info(part))
            artist, title = split_title(title)
            artists = [artist or re.sub(r"(VEVO| Official)$", "", channel)]

    def bracket(match):  # guest artists, version info, or part of the title
        guest = re.match(rf"\s*(?:{FEAT}|with\b)\s*(.+)", match.group(1), re.I)
        if guest:
            artists.append(guest.group(1))
            return " "
        return " " if note(_version_info(match.group(1))) else match.group(0)

    title = BRACKETS.sub(bracket, title)
    head, dash, tail = title.rpartition(" - ")
    if dash and note(_version_info(tail)):
        title = head
    parts = re.split(FEAT, title, maxsplit=1, flags=re.I)
    if len(parts) == 2 and parts[0].strip():
        title = parts[0]
        artists.append(parts[1])
    base = BRACKETS.sub(" ", title)
    if channel is not None:
        cleaned = " ".join(NOISE.sub(" ", simplify(title)).split())
        if re.search(r"\b(karaoke|cover|remix|live|instrumental|sped up|slowed)$", cleaned):
            variants |= _version_info(title)[0] & {
                "karaoke", "cover", "remix", "live", "instrumental", "sped up", "slowed"}
        title = cleaned or title
    names = [name for artist in artists for name in [artist] + split_artists(artist)]
    return {"artists": list(dict.fromkeys(filter(None, map(compact, names)))),
            "title": simplify(title), "base": simplify(base) or simplify(title),
            "variants": variants, "remixers": remixers}


def search_text(track, short=False):
    """The text typed into another service's search. short: first artist and title without brackets."""
    parsed, channel = parse(track), track.get("channel")
    count = 1 if short else 2
    if channel is None:
        artists = " ".join(track["artists"][:count])
    else:
        artist, _ = split_title(DASHES.sub("-", track["title"]).split("|")[0])
        if artist and not channel.endswith(" - Topic"):
            artists = " ".join(split_artists(artist)[:count])
        else:
            artists = re.sub(r"( - Topic|VEVO| Official)$", "", channel)
        if "cover" in parsed["variants"] and channel:
            artists = channel
    extra = [] if short else sorted(parsed["remixers"]) + sorted(parsed["variants"])
    title = parsed["base"] if short or len(parsed["title"]) > 40 else parsed["title"]
    return " ".join([simplify(artists), title, *extra]).strip()[:200]


def _duration_ok(source, target):
    a, b = source["duration"], target["duration"]
    if not a or not b:
        return None
    # A YouTube clip may have an intro: allow up to 20 extra seconds on that side.
    shorter = 20 if source.get("channel") is not None else 5
    longer = 20 if target.get("channel") is not None else 5
    return -shorter <= b - a <= longer


def compare(source, target):
    """(verdict, score 0-100, reasons)"""
    if source.get("isrc") and source["isrc"] == target.get("isrc"):
        return SURE, 100, ["same ISRC"]
    a, b = parse(source), parse(target)
    similarity = SequenceMatcher(None, a["title"], b["title"], autojunk=False).ratio()
    ta, tb = f" {a['title']} ", f" {b['title']} "
    contains = min(len(ta), len(tb)) > 6 and (ta in tb or tb in ta)
    if not a["title"] or not b["title"] or (similarity < 0.8 and not contains):
        return MISSING, 0, ["different title"]
    changed = a["variants"] ^ b["variants"]
    if changed & NEVER_REPLACE:
        return MISSING, 0, ["karaoke, cover or instrumental"]
    if a["remixers"] and b["remixers"] and not a["remixers"] & b["remixers"]:
        return MISSING, 0, ["remix by someone else"]
    if "cover" in a["variants"]:  # the same cover means the same performer
        performer = compact(source.get("channel") or " ".join(source["artists"]))
        others = map(compact, [target["channel"]] if target.get("channel") else target["artists"])
        if not any(len(x) > 2 and (x in performer or performer in x) for x in others):
            return MISSING, 0, ["cover by another performer"]
    common = set(a["artists"]) & set(b["artists"])
    if not common:
        raw = compact(target["title"] + " " + (target.get("channel") or ""))
        if not any(len(x) > 3 and x in raw for x in a["artists"]):
            return MISSING, 0, ["different artist"]

    def only_in(x, y):
        return [i for i in x if not any(i in j or j in i for j in y)]

    doubts, notes, score = [], [], 100
    duration = _duration_ok(source, target)
    if not common:
        doubts.append("artist unclear")
        score -= 25
    elif only_in(a["artists"], b["artists"]) and only_in(b["artists"], a["artists"]):
        doubts.append("different guests")
        score -= 15
    if a["title"] != b["title"]:
        # 'Title (Subtitle)' and 'Title' are the same song when the length agrees
        one_plain = a["title"] == a["base"] or b["title"] == b["base"]
        if a["base"] == b["base"] and one_plain and duration:
            score -= 5
        else:
            doubts.append("title slightly different")
            score -= 20
    # Another length or an extended mix is still the same song. It only lowers
    # the score, so the closest version wins when there are several.
    if changed - {"extended"} or a["remixers"] != b["remixers"]:
        doubts.append("different version")
        score -= 30
    if not TOO_SHORT <= (target["duration"] or 200) <= TOO_LONG:
        doubts.append("snippet or long mix")
        score -= 30
    if changed == {"extended"}:
        notes.append("different length")
        score -= 10
    if duration is None:
        notes.append("unknown duration")
        score -= 5
    elif not duration:
        notes.append(f"duration differs by {abs(source['duration'] - target['duration'])} s")
        score -= 5
    if doubts:
        return UNSURE, score, doubts + notes
    return SURE, score, ["artist and title"] + (notes or ["duration"])


def is_official(track):
    """On YouTube: the artist's or label's own channel rather than a re-upload."""
    channel = track.get("channel")
    if channel is None:
        return True
    name = compact(channel)
    return (channel.endswith((" - Topic", "VEVO")) or any(label in name for label in LABELS)
            or bool(re.search(r"\boffi?cial\b", simplify(track["title"])))
            or any(len(artist) > 2 and artist in name for artist in parse(track)["artists"]))


def choose(source, candidates):
    """The best candidate: {verdict, score, reasons, track}"""
    best = None
    for position, track in enumerate(candidates):
        verdict, score, reasons = compare(source, track)
        if verdict == MISSING:
            continue
        if not is_official(track):
            reasons = (reasons if verdict == UNSURE else []) + ["unofficial channel"]
            verdict, score = UNSURE, score - 10
        gap = abs((source["duration"] or 0) - (track["duration"] or 0))
        # The closest length wins on catalogues; on YouTube keep its own order unless lengths differ.
        by_length = track.get("channel") is None or _duration_ok(source, track) is False
        key = (verdict == SURE, score, -gap if by_length else 0, -position)
        if best is None or key > best[0]:
            best = key, {"verdict": verdict, "score": score, "reasons": reasons, "track": track}
    return best[1] if best else {"verdict": MISSING, "score": 0, "reasons": ["not found"], "track": None}
