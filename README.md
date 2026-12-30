# SyncMyTunes: sync playlists between Spotify, Tidal and YouTube

[![License: GPL v3](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](LICENSE)
![Windows and macOS](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-lightgrey.svg)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)

A free, open source desktop app that keeps your playlists the same on **Spotify**,
**Tidal** and **YouTube**. Add a song on one of them and it appears in the playlist with
the same name on the others: Spotify to Tidal, Tidal to YouTube, YouTube to Spotify, in any
direction. It also turns the music on your computer, or an M3U playlist, into a streaming
playlist.

It runs on your own computer, with your own accounts. There is no server, no subscription
and no limit on how many playlists you sync.

**[Download for Windows](https://github.com/silviu086/SyncMyTunes/releases/latest)**: an installer with everything
included. On macOS, [run it from source](#install) for now.

**Contents:** [Features](#features) · [What you need](#what-you-need) · [Install](#install) ·
[Connect your accounts](#connect-your-accounts) · [First steps](#first-steps) ·
[Good to know](#good-to-know) · [Problems](#problems) · [Your data](#your-data) ·
[For developers](#for-developers)

![The Home page: accounts, watched folders, the YouTube queue and recent changes](docs/home.png)

## Features

### Sync the playlists you choose

See the playlists of all your accounts side by side, and switch **Sync** on for the ones to
keep the same. They sync once a day, or when you press the button.

![Playlists of Spotify, Tidal and YouTube in one list, with a sync switch for each](docs/playlists.png)

### See where every song is

Open a playlist to see which songs are on which service, and what is still waiting. The
play button opens a song in the service that has it.

To bring a synced playlist to one more service, open it and switch that service on. When there
is no playlist with that name, the app offers to make a private one and copies the songs.

Songs are matched by recording code (ISRC), or by artist, title and length. Remixes, live
and acoustic versions count as different songs, and a karaoke or cover version never
replaces the original.

![The songs of a playlist, with a tick for each service that has them](docs/songs.png)

### Decide when the app is not sure

Unsure matches wait for your answer. So do songs you removed from one service: the app
**never removes a song by itself**, and you choose whether it goes from the others too.

![Two possible matches and one removed song waiting for an answer](docs/review.png)

### Turn local music into a playlist

Choose a folder or a playlist file (`.m3u`, `.m3u8`). You see what was found and tick the
songs you want before anything is created. Your files are only read, never changed or
uploaded.

![Songs from a local folder and what was found for each](docs/import.png)

Switch on **Watch** for a folder, and new files in it are looked up and added to its
playlist by themselves.

![Local folders with their playlists, one of them watched](docs/local-music.png)

### Know what changed

Every song added or removed in the last 30 days, and whether it was you, the sync or your
local music.

![A list of added and removed songs, grouped by day](docs/activity.png)

### Connect accounts step by step

The app shows the steps for each account, opens the right pages and gives you buttons to
copy what is needed.

![The setup steps for Spotify](docs/accounts.png)

### And also

- Copies large collections in the background, day by day, within the services' limits.
- Lives in the system tray, with a light and a dark look.
- Has a [command line](#command-line) for everything about syncing.

## What you need

- Windows 10 or 11, or macOS 14 or newer. *So far it has only been tested on Windows.*
- [Python](https://www.python.org/downloads/) 3.10 or newer, only when you run it from source.
- Accounts on at least two of the services. **Spotify needs Premium**, because Spotify
  asks for it from anyone who makes a developer app.
- About 15 minutes for the first setup.


## Install

### Windows installer

1. Download `SyncMyTunes-…-setup.exe` from the
   [latest release](https://github.com/silviu086/SyncMyTunes/releases/latest) and open it. It
   installs for your user only and needs no administrator password.
2. The app is not signed yet, so Windows shows "Windows protected your PC". Choose
   **More info > Run anyway**. An antivirus may warn too. Do not switch it off: if it blocks
   the app, run it from source instead and please open an issue.
3. Open **SyncMyTunes** from the Start menu and go on with
   [Connect your accounts](#connect-your-accounts).

### From source

Get the project with `git clone`, or with **Code > Download ZIP** and unpack it. Then open
a terminal in the project folder.

**Windows (PowerShell)**

```powershell
py -m venv "$HOME\syncmytunes-env"
& "$HOME\syncmytunes-env\Scripts\python.exe" -m pip install -r requirements-app.txt
& "$HOME\syncmytunes-env\Scripts\pythonw.exe" app.pyw
```

Keep the environment in a short path like the one above. In very long paths Windows
cannot load Qt.

**macOS**

```sh
python3 -m venv ~/syncmytunes-env
~/syncmytunes-env/bin/pip install -r requirements-app.txt
~/syncmytunes-env/bin/python app.pyw
```

Next time only the last line is needed. To have the app start with the computer, switch
that on in **Settings**.

## Connect your accounts

The services limit how much each developer app may do, so everyone uses their own free
one. You make it once for each service. Open **Accounts** in the app: it shows these same
steps, opens the right pages and gives you buttons to copy the values.

> Only a **Client ID** is ever pasted into the app. Never share a Client Secret, the
> Google file or a password with anyone.

### Spotify

1. Open the [Spotify dashboard](https://developer.spotify.com/dashboard) and press
   **Create app**.
2. App name: `SyncMyTunes`. The description can be anything.
3. Redirect URI: `http://127.0.0.1:8000/callback`, then press **Add**.
   `localhost` does not work here.
4. Tick **Web API**, accept the terms and save.
5. Copy the **Client ID** into the app and press **Save and sign in**.

### Tidal

1. Open the [Tidal developer dashboard](https://developer.tidal.com/dashboard), sign in
   and create an app.
2. Redirect URI: `http://127.0.0.1:8000/callback`
3. Scopes: `playlists.read`, `playlists.write` and `search.read`. Save.
4. Copy the **Client ID** into the app and press **Save and sign in**.

### YouTube

Use the Google account that has your playlists.

1. [Create a project](https://console.cloud.google.com/projectcreate) in Google Cloud.
2. Turn on the
   [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com).
3. Set up the [consent screen](https://console.cloud.google.com/auth/audience): choose
   **External**, then add your own address under **Test users**.
4. [Create a client](https://console.cloud.google.com/auth/clients/create) of type
   **Desktop app** and download its JSON file.
5. In the app press **Find it and sign in**. It looks for the file in your Downloads
   folder; **Choose file** lets you pick it yourself.
6. Google warns that the app is not verified. That is expected, as it is your own app:
   choose **Advanced** and continue.

## First steps

1. Check in **Settings** that **Country** is yours. Songs are looked up in that catalogue.
2. Make an empty playlist, for example `New music`, on every service you connected.
3. Open **Playlists**, press **Refresh list** and switch **Sync** on for it. A playlist
   can be synced when at least two services have one with that name.
4. Add a song to it on any service and press **Sync now**.
5. Look in **To review** for songs the app was not sure about.

For the music on your computer, open **Local music**, choose a folder, check the result
and press **Create playlist**. Then switch on **Watch** to keep it up to date. Start with a
small folder.

## Good to know

- **YouTube is the slow one.** Google allows about 100 searches a day, and each song copied
  *to* YouTube needs one. The rest waits in a queue and continues every day. Songs you add
  *on* YouTube reach the others without using it, so new music is best added there first.
- **Existing playlists** are copied a few songs at a time. Open the playlist and press
  **Copy everything** to allow the whole of it.
- **A new playlist may not show up at once.** Reopen the Tidal or Spotify app to see it.
- **Closing the window** leaves the app running next to the clock. Use **Quit** in the
  menu of its icon to stop it.

## Problems

| What you see | What to do |
|---|---|
| Google: `Error 403: access_denied` | Add your address under **Test users**, wait a minute and sign in again. |
| `INVALID_CLIENT` or a redirect error | The Redirect URI must be exactly `http://127.0.0.1:8000/callback`. |
| "port 8000 is used by another program" | Close that program. Or change `port` in `config.json` and the Redirect URI at Spotify and Tidal. |
| "no Qt platform plugin could be initialized" | The environment is in a path that is too long. Create it in a short one, as shown above. |
| "sign in needed" | Open **Accounts** and press **Sign in**. Spotify asks for this every six months; Google may ask weekly while your project is in *Testing*. |
| A song is "not found" | It may be missing there, or have another title. Files need a name like `Artist - Title`, or artist and title tags. |

## Your data

Everything stays on your computer:

| What | Where |
|---|---|
| Settings | `config.json` |
| History, matches and what is waiting | `data/` |
| Sign-ins and the Google file | `.syncmytunes` in your user folder (`secrets_dir` in the settings) |

Git ignores the first two. Never share any of them. **Disconnect** in Accounts deletes a
service's sign-in and everything remembered about it. [PRIVACY.md](PRIVACY.md) has the
details.

## Command line

The app is all you need, but every sync task also works from a terminal, without Qt.
Copy `config.example.json` to `config.json` and fill it in first, then:

```
python sync.py connect spotify    sign in (or tidal, youtube)
python sync.py sync               show what would be added
python sync.py sync --add         add it
python sync.py                    list every command
```

## Build a stand-alone app

This makes an app with Python and Qt inside, for people who do not want to install
anything else. Build on the system the app is for: Windows on Windows, macOS on a Mac.
Use the environment from [Install](#install):

```
python -m pip install -r requirements-app.txt -r packaging/requirements-build.txt
python packaging/build.py
```

The result is in `build/`:

- **Windows:** an installer when [Inno Setup 6](https://jrsoftware.org/isinfo.php) is
  installed, otherwise a `.zip`. It installs for the current user, without an
  administrator password.
- **macOS:** a `.dmg`. Drag the app to Applications.

If Windows complains about long paths, set `SYNCMYTUNES_BUILD` to a short folder first,
such as `C:\smt-build`. The apps are not signed yet, so the first start shows a warning.
On Windows choose **More info > Run anyway**. On macOS allow the app in **System Settings >
Privacy & Security**.

The stand-alone app keeps its settings and history in `%APPDATA%\SyncMyTunes` on Windows
and in `~/Library/Application Support/SyncMyTunes` on macOS. To bring those of a copy you
already use, close that copy and start the new app once with `--copy-from <its folder>`.

## For developers

```
python -m unittest discover -s tests -t .
```

The tests use simulated services and never touch your accounts. The window tests are
skipped when Qt is not installed.

| File in `syncmytunes/` | What it does |
|---|---|
| `matching.py` | decides whether two songs are the same |
| `services.py` | talks to Spotify, Tidal and YouTube |
| `engine.py` | finds changes and syncs playlists |
| `importer.py`, `library.py` | read local music and make playlists from it |
| `storage.py` | remembers everything, in SQLite |
| `jobs.py`, `settings.py` | background work, schedule and settings |
| `desktop.py`, `theme.py`, `listen.py` | the window, its look and opening songs |

Ideas and fixes are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). What changed in each
version is in [CHANGELOG.md](CHANGELOG.md).

## License

[GNU General Public License, version 3](LICENSE). You may use, study, share and change it.
If you share a changed version, share its source under the same license.

SyncMyTunes is an independent project, not made, endorsed or sponsored by Spotify, Tidal,
YouTube or Google. Their names are trademarks of their owners and are used only to say what
the app works with. The app uses YouTube API Services: see the
[YouTube Terms of Service](https://www.youtube.com/t/terms) and the
[Google Privacy Policy](https://policies.google.com/privacy).
