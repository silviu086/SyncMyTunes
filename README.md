# SyncMyTunes

Add a song to a playlist on Spotify, Tidal or YouTube, and it appears in the
playlist with the same name on the other two.

**Status:** early version. Ready-made installers will come later.

## What it does

- Finds the same song by ISRC (Spotify and Tidal) or by artist and title.
- Adds sure matches by itself and asks you about unsure ones.
- Never swaps a song for a karaoke, cover or instrumental version. Remixes, live
  and acoustic versions are treated as different songs.
- Accepts another length of the same song, preferring the closest one.
- **Never removes anything by itself.** If you remove a song from one service, it is
  not put back there and stays on the others. You can then choose to remove it
  everywhere (`removals`, `remove`) or keep it (`keep`).
- Shows what changed since the last check, without using up search limits.
- Only touches the playlists listed in `config.json`.

It does not download or upload music.

## Requirements

- Python 3.10 or newer on Windows or macOS.
- The desktop app needs Qt: `pip install -r requirements-app.txt`. The command line needs nothing else.
- Your own developer app on each service (see below).

## Desktop app

```
python app.pyw
```

It lives in the system tray (the menu bar on macOS), looks for changes every 30
minutes and syncs once a day. **Accounts** walks you through the setup below, step by
step. On Windows, keep the Qt environment in a short path: very long folder names stop
Qt from starting.

### Music on this computer

**Local music** makes a playlist from a folder or a `.m3u`/`.m3u8` file. Songs are looked
up on Spotify first, then on Tidal, and you see the result before anything is created.
Turn on **Watch** for a folder and its new files are added to the playlist by
themselves. Deleting a file changes nothing online. Files are only read: the artist,
title, length and ISRC are used, and the music itself is never uploaded.

## Setup from the command line

1. Copy `config.example.json` to `config.json` and list your playlists. Each one
   must already exist, with the same name, on all three services.
2. **Spotify:** create an app at <https://developer.spotify.com/dashboard> with the
   redirect URI `http://127.0.0.1:8000/callback` and the Web API. Put its Client ID
   in `config.json`.
3. **Tidal:** create an app at <https://developer.tidal.com> with the same redirect
   URI and the scopes `playlists.read`, `playlists.write` and `search.read`. Put its
   Client ID in `config.json`.
4. **YouTube:** in <https://console.cloud.google.com> create a project, enable
   *YouTube Data API v3*, add yourself as a test user, and create an OAuth client of
   type *Desktop app*. Save its JSON file as `google.json` in the secrets folder
   (`secrets_dir`, by default `~/.syncmytunes`).
5. Sign in to each account:

   ```
   python sync.py connect spotify
   python sync.py connect tidal
   python sync.py connect youtube
   ```

## Use

```
python sync.py sync             # dry run: shows what would be added
python sync.py sync --add       # adds the sure matches
python sync.py approvals        # lists the unsure matches
python sync.py approve 3        # or: reject 3
python sync.py check            # what you added or removed since the last check
python sync.py status           # state of every playlist, from memory
```

## Large collections

Songs you add after a playlist is set up are all copied. From what was already in it, a
normal run copies at most `max_adds_per_run` songs to each service. To copy whole
existing playlists, allow it once with `python sync.py sync --add --fill`. Later
runs continue where the last one stopped, and new songs always go first.

YouTube allows about 100 searches a day, so 10,000 songs take months. The queue goes on
by itself every day. Searches are used only for copying *to* YouTube: songs you add on
YouTube reach the others without them. You can leave
YouTube out of a playlist in `config.json`:

```json
"playlists": ["New music", {"name": "Everything", "services": ["spotify", "tidal"]}]
```

Run `python sync.py` to see every command.

## Privacy

When you press play on a song, its ISRC or its artist and title are sent to Deezer to
find a 30 second preview. Everything else stays between your computer and your own
accounts. Tokens are kept in the secrets folder and the
history in `data/`. Never share or commit either of them, or `config.json`.

## Limits

- YouTube allows a limited number of searches a day. Songs over the limit wait until
  the next day (`youtube_searches_per_day`).
- Spotify asks you to sign in again every six months.

## Tests

```
python -m unittest discover -s tests -t .
```
