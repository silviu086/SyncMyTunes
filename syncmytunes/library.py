"""Reads songs from local files: a folder or a playlist file (.m3u, .m3u8).

Files are only read, never changed or uploaded. Only the artist, title, length
and ISRC are used.
"""
import os
import re
import struct
import sys
from pathlib import Path

from .matching import split_title
from .services import SyncError, make_track

AUDIO = {".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".wma", ".aif", ".aiff", ".ape", ".dsf"}
PLAYLISTS = {".m3u", ".m3u8"}
MAX_SONGS = 5000
# What video sites leave at the end of a title: 'Song Official Music Video', 'Song (Videoclip Oficial)'
VIDEO = re.compile(r"\s+[(\[]?\s*(official\s+(music\s+|lyrics?\s+)?(video|audio|visuali[sz]er)|(lyrics?|music)\s+video|"
                   r"video\s*clip(\s+oficial)?|(clip|video)\s+oficial|oficial\s+video)\b\W*$", re.I)
ADVERT = re.compile(r"www\.|https?:|\.(com|net|org|ro|info)\b", re.I)


# ---------------------------------------------------------------- tags

def _syncsafe(b):
    return (b[0] & 127) << 21 | (b[1] & 127) << 14 | (b[2] & 127) << 7 | (b[3] & 127)


def _id3_text(data):
    if not data:
        return ""
    codec = {0: "cp1252", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(data[0], "cp1252")
    return " / ".join(part.strip() for part in data[1:].decode(codec, "replace").split("\0") if part.strip())


ID3 = {"TPE1": "artist", "TIT2": "title", "TSRC": "isrc", "TLEN": "ms", "TP1": "artist", "TT2": "title", "TRC": "isrc"}


def _mp3(file, size):
    tags, start, end = {}, 0, size
    head = file.read(10)
    if head[:3] == b"ID3":
        length, version = _syncsafe(head[6:10]), head[3]
        start = 10 + length + (10 if head[5] & 16 else 0)
        data, position, header = file.read(min(length, 4_000_000)), 0, 6 if version == 2 else 10
        while position + header <= len(data) and data[position]:
            if version == 2:
                key, frame = data[position:position + 3], int.from_bytes(data[position + 3:position + 6], "big")
            else:
                raw = data[position + 4:position + 8]
                key, frame = data[position:position + 4], _syncsafe(raw) if version == 4 else int.from_bytes(raw, "big")
            if frame <= 0:
                break
            name = ID3.get(key.decode("latin1"))
            if name:
                tags.setdefault(name, _id3_text(data[position + header:position + header + frame]))
            position += header + frame
    if size > 128:
        file.seek(size - 128)
        old = file.read(128)
        if old[:3] == b"TAG":
            end = size - 128
            for name, a, b in (("title", 3, 33), ("artist", 33, 63)):
                if not tags.get(name):
                    tags[name] = old[a:b].split(b"\0")[0].decode("cp1252", "replace").strip()
    tags["duration"] = _mp3_length(file, start, end)
    if not tags["duration"] and tags.get("ms", "").isdigit():
        tags["duration"] = round(int(tags["ms"]) / 1000)
    return tags


BITRATES = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]


def _mp3_length(file, start, end):
    file.seek(start)
    data = file.read(65536)
    for i in range(len(data) - 200):
        if data[i] != 255 or data[i + 1] not in (0xFB, 0xFA):
            continue
        bitrate, rate = BITRATES[data[i + 2] >> 4], (44100, 48000, 32000, 0)[(data[i + 2] >> 2) & 3]
        if not bitrate or not rate:
            continue
        after = i + 144000 * bitrate // rate + ((data[i + 2] >> 1) & 1)
        if after + 1 < len(data) and not (data[after] == 255 and data[after + 1] in (0xFB, 0xFA)):
            continue
        for mark in (b"Xing", b"Info"):
            j = data.find(mark, i, i + 200)
            if j > 0 and data[j + 7] & 1:
                frames = int.from_bytes(data[j + 8:j + 12], "big")
                if frames:
                    return round(frames * 1152 / rate)
        return round((end - start) * 8 / (bitrate * 1000))
    return None


def _flac(file, size):
    tags, base = {}, 0
    head = file.read(10)
    if head[:3] == b"ID3":
        base = 10 + _syncsafe(head[6:10])
    file.seek(base)
    if file.read(4) != b"fLaC":
        return tags
    last = False
    while not last:
        head = file.read(4)
        if len(head) < 4:
            break
        last, kind, length = bool(head[0] >> 7), head[0] & 127, int.from_bytes(head[1:], "big")
        if kind == 0:
            info = int.from_bytes(file.read(length)[10:18], "big")
            if info >> 44:
                tags["duration"] = round((info & ((1 << 36) - 1)) / (info >> 44))
        elif kind == 4:
            data = file.read(length)
            position = 4 + struct.unpack("<I", data[:4])[0]
            number, position = struct.unpack("<I", data[position:position + 4])[0], position + 4
            for _ in range(number):
                n = struct.unpack("<I", data[position:position + 4])[0]
                key, _, value = data[position + 4:position + 4 + n].decode("utf-8", "replace").partition("=")
                position += 4 + n
                if key.lower() in ("artist", "title", "isrc"):
                    tags.setdefault(key.lower(), value.strip())
        else:
            file.seek(length, 1)
    return tags


def _m4a(file, size):
    tags, position = {}, 0
    while position + 8 <= size:
        file.seek(position)
        head = file.read(16)
        length = int.from_bytes(head[:4], "big")
        if length == 1:
            length = int.from_bytes(head[8:16], "big")
        if length < 8:
            break
        if head[4:8] == b"moov":
            file.seek(position)
            data = file.read(min(length, 12_000_000))
            j = data.find(b"mvhd")
            if j > 0 and data[j + 4] == 0:
                scale, units = struct.unpack(">II", data[j + 16:j + 24])
                tags["duration"] = round(units / scale) if scale else None
            for mark, name in ((b"\xa9ART", "artist"), (b"\xa9nam", "title")):
                j = data.find(mark)
                if j > 0 and data[j + 8:j + 12] == b"data":
                    n = int.from_bytes(data[j + 4:j + 8], "big")
                    tags[name] = data[j + 20:j + 4 + n].decode("utf-8", "replace").strip()
            break
        position += length
    return tags


def long_path(path):
    """Windows needs a prefix for paths over 260 characters"""
    text = os.path.abspath(path)
    return "\\\\?\\" + text if sys.platform == "win32" and not text.startswith("\\\\") else text


def read_tags(path):
    """{artist, title, duration, isrc}; what cannot be read is left out"""
    reader = {".mp3": _mp3, ".flac": _flac, ".m4a": _m4a}.get(Path(path).suffix.lower())
    if not reader:
        return {}
    try:
        with open(long_path(path), "rb") as file:
            tags = reader(file, os.fstat(file.fileno()).st_size)
    except (OSError, ValueError, IndexError, struct.error):
        return {}
    code = re.sub(r"[^A-Z0-9]", "", tags.get("isrc", "").upper())
    return {**tags, "isrc": code if len(code) == 12 else None}


# ---------------------------------------------------------------- songs

def _song(key, text, path=None):
    """text: 'Artist - Title', from a playlist or a file name. Falls back to the tags."""
    tags = read_tags(path) if path else {}
    artist, title = split_title(text.strip())
    numbered = re.fullmatch(r"(cd ?\d+ *)?\d{1,3}[.)]?", artist, re.I)  # '12 - Title' is a track number
    if not artist or numbered:
        tag_artist, tag_title = (("" if ADVERT.search(tags.get(k, "")) else tags.get(k, "")) for k in ("artist", "title"))
        if tag_artist and tag_title:
            artist, title = tag_artist, tag_title
        elif numbered:  # '12 - Artist - Title'
            artist, title = split_title(title)
    title = VIDEO.sub("", title.strip()) or title
    return make_track(key, title.strip(), [artist.strip()] if artist else [], tags.get("duration"), tags.get("isrc"))


def list_files(folder):
    """The audio files of a folder and its subfolders, in a steady order"""
    if not os.path.isdir(long_path(folder)):
        raise SyncError(f"the folder is not available: {folder}")
    files = []
    for place, folders, names in os.walk(long_path(folder)):
        folders.sort(key=str.casefold)
        for name in sorted(names, key=str.casefold):
            if Path(name).suffix.lower() in AUDIO and not name.startswith("._"):
                files.append(os.path.join(place, name))
        if len(files) > MAX_SONGS:
            raise SyncError(f"this folder has more than {MAX_SONGS} songs; choose a smaller one")
    return files


def from_files(files):
    return [_song(path, Path(path).stem, path) for path in files]


def from_playlist(path):
    data = Path(long_path(path)).read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")
    songs, info = [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF:"):
            length, _, name = line[8:].partition(",")
            info = length.split(" ")[0], name.strip()
        elif line and not line.startswith("#"):
            place = line.replace("\\", "/")
            file = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(path)), place))
            song = _song(line, info[1] if info and info[1] else Path(place).stem, file)
            if info and not song["duration"] and info[0].isdigit() and int(info[0]) > 0:
                song["duration"] = int(info[0])
            songs.append(song)
            info = None
    if len(songs) > MAX_SONGS:
        raise SyncError(f"this playlist has more than {MAX_SONGS} songs")
    return songs


def collect(path):
    """(suggested name, songs) of a folder or playlist file"""
    source = Path(path)
    try:
        if source.is_dir():
            songs = from_files(list_files(path))
        elif source.suffix.lower() in PLAYLISTS:
            songs = from_playlist(path)
        else:
            raise SyncError("choose a folder or a playlist file (.m3u or .m3u8)")
    except OSError as error:
        raise SyncError(f"cannot read it: {error}")
    songs = [s for s in songs if s["title"]]
    if not songs:
        raise SyncError("no songs were found there")
    return (source.name if source.is_dir() else source.stem) or "Imported", songs
