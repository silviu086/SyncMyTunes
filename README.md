# playlist-sync

Add a song to a playlist on Spotify, Tidal or YouTube, and it appears in the
playlist with the same name on the other two.

**Status:** early version, used from the command line.

## What it does

- Finds the same song by ISRC (Spotify and Tidal) or by artist and title.
- Adds sure matches by itself and asks you about unsure ones.
- Never swaps a song for a karaoke, cover or instrumental version. Remixes, live
  and acoustic versions are treated as different songs.
- Accepts another length of the same song, preferring the closest one.
- **Never removes anything.** If you remove a song from one service, it is not put
  back there and stays on the others.
- Only touches the playlists listed in `config.json`.

It does not download music.

## Requirements

- Python 3.9 or newer on Windows or macOS. No other packages.
- Your own developer app on each service (see below).

## Setup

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
   (`secrets_dir`, by default `~/.playlist-sync`).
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
```

Run `python sync.py` to see every command.

## Privacy

Everything stays on your computer. Tokens are kept in the secrets folder and the
history in `data/`. Never share or commit either of them, or `config.json`.

## Limits

- YouTube allows a limited number of searches a day. Songs over the limit wait until
  the next day (`youtube_searches_per_day`).
- Spotify asks you to sign in again every six months.

## Tests

```
python -m unittest discover -s tests -t .
```
