<img src="static/assets/homeserve-logo.png" alt="" width="96">

# HomeServe

A self-hosted home server in one small web app: shared files, cameras, system monitoring and a few everyday tools, from any browser on your network.

It's a Flask app for a Raspberry Pi, an old desktop or any other computer that stays on. There's no build step and no separate database or queue to run, and everything sits behind a login. Features that need extra setup stay off until you configure them.

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Running it for real](#running-it-for-real)
- [Configuration](#configuration)
- [Design](#design)
- [Security](#security): [accounts](#accounts), [putting it on the internet](#putting-it-on-the-internet)
- Feature guides: [home page](#home-page), [files](#files), [storage mirror](#storage-mirror), [cameras](#cameras), [assistant](#assistant), [board](#board), [converters and passwords](#converters-and-passwords), [logs](#logs)
- [Maintenance](#maintenance): [updating](#updating), [backups](#backups), [troubleshooting](#troubleshooting)
- [Development](#development)

## Features

| | What it does | Needs |
|---|---|---|
| **Home page** | Live CPU, memory, disk, network and process figures, plus temperatures | Temperatures: Linux |
| **Drive health** | Health, wear and age of each drive, from its SMART data | Linux with systemd, smartmontools |
| **Files** | Shared folder with uploads, previews, photo thumbnails and a trash | `SHARE_DIR` |
| **Storage mirror** | Copies the shared folder to a second drive, and switches to it if the first one fails | Linux, rsync, a second drive |
| **Cameras** | Live view of RTSP/RTSPS cameras, such as UniFi Protect | ffmpeg |
| **Assistant** | Chat with a local AI model, summarize files and answer questions from the web | Ollama; a free Tavily account for web answers |
| **Board** | Kanban board for ideas and tasks, shared by all accounts | |
| **Audio converter** | YouTube links to tagged MP3s, one at a time or from a list | ffmpeg, Deno |
| **Image formatter** | Converts batches of images between PNG, JPG, WEBP, BMP and HEIC | |
| **Password generator** | Random characters or words, made in the browser | |
| **Log viewer** | Filter and search the app's own logs | |

Five styles and thirteen color themes apply to every page.

## Quick start

You need Python 3.11 or newer. ffmpeg is for cameras and the audio converter; [Deno](https://deno.com) is for the audio converter only.

1. Install ffmpeg and Deno:

   | System | ffmpeg | Deno |
   |---|---|---|
   | Debian, Ubuntu, Raspberry Pi OS | `sudo apt install ffmpeg` | `curl -fsSL https://deno.land/install.sh \| sh` |
   | macOS | `brew install ffmpeg` | `brew install deno` |
   | Windows | `winget install ffmpeg` | `winget install --id=DenoLand.Deno` |

2. Get the code and install its dependencies:
   ```Shell
   git clone https://github.com/ELPhanNYC/homeserve.git
   cd homeserve
   python3 -m venv venv
   source venv/bin/activate        # Windows: venv\Scripts\activate
   pip install -r requirements.txt
   ```

3. Create your account. It asks for a password of at least 12 characters:
   ```Shell
   python manage_users.py add yourname
   ```

4. Optional: copy `.env.example` to `.env` and edit it, see [Configuration](#configuration). Remove the example camera if you don't have any.

5. Start it:
   ```Shell
   python main.py
   ```

Open `http://<server-address>:5001` from any device on your network.

## Running it for real

`python main.py` uses Flask's development server, which is fine for trying things out. On Linux, use gunicorn, which is installed with the other dependencies:

```Shell
gunicorn --worker-class gthread --workers 1 --threads 32 --bind 0.0.0.0:5001 main:app
```

- **Keep `--workers 1`.** The cameras, monitoring, mirror and assistant each keep their state inside the process. A second worker would run a second copy of all of them.
- **Keep the threads.** Each open camera, running transfer and assistant reply holds one. The default worker type would also cut off any transfer longer than 30 seconds.
- **On Windows**, gunicorn doesn't run. Use `python main.py`, for example as a service through [NSSM](https://nssm.cc). A service doesn't see programs installed for your user only, so set `FFMPEG_LOCATION` and `DENO_PATH`.
- To reach it from outside your home, read [Putting it on the internet](#putting-it-on-the-internet) first.

## Configuration

Settings are read from `.env` in the HomeServe folder, or from the environment. All of them are optional. **Restart the app after changing one.**

| Variable | Default | What it's for |
|---|---|---|
| `SHARE_DIR` | off | Folder shared on the Files page. It must exist and be writable by the app's user |
| `SHARE_MIRROR_DIR` | off | Folder on a second drive that gets a copy of the shared folder |
| `RTSP_CAMERA_<NAME>` | none | One per camera: `host:port/path`, or a full `rtsps://…` URL |
| `RTSP_USERNAME`, `RTSP_PASSWORD` | empty | Added to camera URLs that don't have their own |
| `RTSP_SCHEME` | `rtsps` | Used when a camera has no `://` |
| `RTSP_TLS_VERIFY` | `0` | `1` only if your cameras have trusted certificates; most don't |
| `OLLAMA_MODEL` | off | Turns on the assistant, e.g. `qwen3:1.7b`. Several, separated by commas, can be [chosen from](#several-models) on the page |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Where Ollama runs |
| `OLLAMA_REPLY_TOKENS` | `1000` | Longest chat or web answer, 100 to 3500. 1000 is about 750 words; longer answers take longer |
| `TAVILY_API_KEY` | off | Adds web search to the assistant |
| `TRUST_PROXY` | off | `1` only behind exactly one reverse proxy |
| `AUTH_DB` | `data/homeserve.db` | The database file |
| `DRIVE_HEALTH_FILE` | `/var/lib/homeserve/drive-health.json` | Where the drive health results are read from |
| `FFMPEG_LOCATION` | found on `PATH` | ffmpeg, or the folder it's in |
| `DENO_PATH` | found on `PATH` | The Deno program |

## Design

```
                          ┌────────────── HomeServe (one Python process) ─────────────┐
browser ──HTTP(S)──> main.py ──> services/ ──┬─> shared folder ──rsync──> mirror drive
         (proxy)     login,                  ├─> data/homeserve.db (SQLite)
                     routes,                 ├─> ffmpeg ──> cameras
                     headers                 ├─> yt-dlp + ffmpeg ──> YouTube
                                             ├─> Ollama (local AI model)
                                             └─> drive-health.json <── root-owned timer
```

### Principles

- **One process, few parts.** A home server should be easy to install and to understand a year later. Background work runs in threads, and the only database is one SQLite file.
- **Files stay ordinary files.** The shared folder is a normal folder you can open, copy or back up without HomeServe. The database only holds extras, such as who uploaded what.
- **Hard to lose data.** Uploads never overwrite, deleting goes to a trash, and the mirror refuses to sync when a drive looks wrong.
- **Locked by default.** Every route needs a login unless it's on a short list in `main.py`, so a new page can't be left open by accident.
- **As few rights as possible.** The app doesn't need root. Reading SMART data does, so a separate systemd timer does only that and leaves a file for the app.
- **Limits on expensive work.** Password checks, image decoding and AI replies are capped, so a burst of requests can't swamp a small machine.
- **Plain front end.** Server-rendered HTML with plain JavaScript and CSS. No framework, no bundler, no `node_modules`.

### How it's divided

| Layer | Where | Job |
|---|---|---|
| Routes | `main.py` | Login check, input, responses, security headers |
| Services | `services/` | The actual work, one module per feature |
| Pages | `templates/`, `static/js/` | One template and usually one script per page; `common.js` is shared |
| Look | `static/css/` | `style.css` has the layout and the default style; `styles.css` has the other styles |
| Root helper | `deploy/drive-health/` | Reads SMART data on a timer |

### Where things are kept

| Path | Contents |
|---|---|
| `SHARE_DIR` | The shared files, and `.trash` with deleted ones |
| `SHARE_MIRROR_DIR` | `current/` with the copy, `deleted/` with replaced and removed files |
| `data/homeserve.db` | Accounts, logins, who uploaded what, photo dates, the board's cards |
| `data/mirror-state.json` | Which drive is in use |
| `logs/` | The last 7 days of logs |
| `.env` | Settings, including camera passwords |

`data/`, `logs/` and `.env` are ignored by git.

## Security

- **Logins:** passwords and login tokens are stored only as hashes. After 10 failed logins within 15 minutes, an address has to wait.
- **Requests from other websites** that would change something are refused.
- **Shared files** can't run as part of HomeServe. Only known types are shown in the browser; the rest can only be downloaded. Paths that lead out of the shared folder are refused, including through links.
- **Camera addresses**, which contain the password, never leave the server and are kept out of the logs.
- **YouTube links** are reduced to the video's ID, so the converter can't be pointed at devices on your network.
- **What leaves your network:** video downloads from YouTube, fonts, which your browser loads from Google Fonts, and questions asked with **Search the web** on, which go to the search service Tavily. Files, camera pictures and all other assistant conversations stay on your own machines.

### Accounts

Every page needs a login. Accounts are made on the server only; there's no sign-up page. Run these from the HomeServe folder, as the user that runs the app:

```Shell
python manage_users.py add <name>
python manage_users.py password <name>   # also logs that account out everywhere
python manage_users.py remove <name>
python manage_users.py list
```

- **Every account can do everything**: all files, cameras and logs. Only add people you trust with all of it.
- Accounts are stored in `data/homeserve.db` (SQLite, set `AUTH_DB` to move it). Passwords and logins are stored only as hashes. Don't put it inside the shared folder.
- A login lasts until 30 days without a visit. After 10 failed logins within 15 minutes, an address has to wait.
- Someone already watching a camera keeps that stream until they close it, even after their account is removed. Restart the app to cut it off.

### Putting it on the internet

Never forward port 5001 on your router: passwords would travel unencrypted. Put a reverse proxy with HTTPS in front, and let the app accept connections from the proxy only:

1. Add `TRUST_PROXY=1` to `.env`. Without it, all visitors look like one address, so anyone's failed logins would lock everybody out.
2. Run the app on `127.0.0.1`, not `0.0.0.0`, so nobody can go around the proxy:
   ```Shell
   gunicorn --worker-class gthread --workers 1 --threads 32 --bind 127.0.0.1:5001 main:app
   ```
3. Run the proxy on the same machine. With [Caddy](https://caddyserver.com), which gets the HTTPS certificate by itself, the whole `Caddyfile` is:
   ```
   files.example.com {
       reverse_proxy 127.0.0.1:5001
   }
   ```
   Then forward ports 80 and 443 to it. Cloudflare Tunnel also works and needs no open ports, but its free plan refuses uploads over 100 MB.

`TRUST_PROXY=1` expects exactly one proxy. If only you and family need access, a VPN such as Tailscale is safer still, since nothing is public.

## Home page

The home page links to every tool and shows how the server is doing. It refreshes every 5 seconds and keeps about 5 minutes of history while the app runs.

### Temperatures

The home page shows CPU temperature and every other sensor the machine reports. Readings come from the Linux kernel (`/sys/class/hwmon`) through psutil, so they need Linux; Windows and macOS show "No sensors found".

Nothing extra needs installing: Ubuntu normally loads the CPU sensor driver at boot. If the CPU is missing, load the driver by hand and refresh the page:

```Shell
sudo modprobe coretemp    # Intel
sudo modprobe k10temp     # AMD
```

To load it on every boot, add its name to a file in `/etc/modules-load.d/`, e.g. `echo coretemp | sudo tee /etc/modules-load.d/coretemp.conf`. For motherboard sensors that still don't appear, the optional `lm-sensors` package can find their driver (`sudo sensors-detect`).

NVMe drives appear on their own. SATA drives need `sudo modprobe drivetemp`, but regular temperature reads can keep some hard drives from spinning down.

### Drive health

The home page can show each drive's health, temperature, wear and age, from the drive's own SMART data. This needs Linux with systemd. On the server, from the HomeServe folder:

```Shell
sudo apt install --no-install-recommends smartmontools
sudo bash deploy/drive-health/install.sh
```

Reading SMART data needs root, so the app doesn't do it. The installer adds a systemd timer that checks the drives every 30 minutes and saves the results to `/var/lib/homeserve/drive-health.json`, which the app reads. Run the installer again if `deploy/drive-health` changes in an update.

- **Healthy means no known problems.** Drives can still fail without warning, so keep backups.
- Sleeping drives aren't woken; the card shows their last reading.
- If checks stop, healthy drives switch to "Unknown" after about an hour and a half.
- Some USB enclosures don't pass health data on, and virtual disks and SD cards don't have any. Those show as "Unknown".
- Check now: `sudo systemctl start homeserve-drive-health`. See errors: `journalctl -u homeserve-drive-health`.
- Remove it:
  ```Shell
  sudo systemctl disable --now homeserve-drive-health.timer
  sudo rm -r /etc/systemd/system/homeserve-drive-health.* /usr/local/lib/homeserve /var/lib/homeserve
  sudo systemctl daemon-reload
  ```

### Styles and themes

Pick a style (Modern, Retro desktop, Terminal, Pixel or Brutalist) and a color theme from the settings icon at the top right of the home page. They apply to every page and are remembered per browser. Any style works with any theme: each one starts with a matching theme, and remembers its own if you change it. The browser tab icon takes on the theme's colors too.

Palettes are the `[data-theme="…"]` blocks at the top of `static/css/style.css` and `static/css/styles.css`. Styles are the `[data-style="…"]` blocks in `static/css/styles.css`; the comment at the top says how to add one.

## Files

The Files page shares one folder on the server with everyone who can log in. Drop files or whole folders anywhere on the page to upload them, drag an item onto a folder or breadcrumb to move it, use its ⋮ menu (or right-click) to rename or delete it, and switch between list and grid views.

1. Create the folder, owned by the user that runs the app:
   ```Shell
   sudo mkdir -p /srv/share
   sudo chown "$USER" /srv/share
   ```
2. Add `SHARE_DIR=/srv/share` to `.env` and restart the app.

- **Previews.** Click a file to view it: photos (including iPhone HEIC), video, audio, PDFs and text. The grid view shows photo thumbnails. Photos also show when they were taken, if the camera saved it; that's the time on the camera's clock. **Modified** is when a file was uploaded. The first time you sort a big folder by date taken, every photo in it is read once, which can take minutes; after that the dates are remembered. Whether a video plays depends on the browser; there's no conversion on the server.
- **One shared space.** Everyone with an account can read, add, move, rename and delete all files. The log records who did what.
- **Uploaded by** is shown for files added through the page since this was introduced, and stays with a file when it's renamed, moved, trashed or restored. Editing a file on the server clears it. It's stored in `data/homeserve.db`, which isn't on the mirror, so back that file up too.
- **Nothing gets replaced.** Uploading a name that exists saves a copy such as `photo (1).jpg`, and moves and renames are refused if the name is taken.
- **Deleting goes to the trash.** Anyone can restore an item for 30 days (`TRASH_DAYS` in `services/file_share.py`); after that it's deleted for good. The page has no way to empty the trash early, so one person can't wipe files permanently. To free the space sooner, run `rm -rf /srv/share/.trash` on the server.
- Uploads are refused once the disk is down to its last 1 GB. Hidden files (starting with a dot) are neither shown nor reachable.

## Storage mirror

HomeServe can keep a copy of the shared folder on a second drive, using rsync. This needs Linux. The second drive should be at least as big as the first.

1. Install rsync: `sudo apt install rsync`
2. Format the second drive as ext4 if it isn't already (**this erases it**), and have `/etc/fstab` mount both drives at boot, with the `nofail` option so the server still starts without them.
3. Create an empty folder on it for the mirror, owned by the user that runs the app:
   ```Shell
   sudo mkdir /mnt/mirror/homeserve
   sudo chown "$USER" /mnt/mirror/homeserve
   ```
4. Add `SHARE_MIRROR_DIR=/mnt/mirror/homeserve` to `.env` and restart the app.

The first copy starts right away; 6 TB can take a day or more. After that, changes are copied about a minute after they're made, and an hourly sync picks up anything changed outside HomeServe. The **Storage mirror** card on the home page shows the last complete sync and any problem. There are no alerts, so look at it now and then.

- **Where things are:** `current/` in the mirror folder holds the files. `deleted/` holds files that were replaced, moved or deleted, for 30 days (`KEEP_DAYS` in `services/mirror.py`). If the drive fills up, the oldest of those go first.
- **It refuses to run if something looks wrong**, such as either drive not being mounted, rather than emptying the mirror or filling the system disk. It tries again every 5 minutes.
- Don't change files in the mirror folder yourself; the next sync undoes it.
- **A mirror in the same room isn't a full backup.** Theft, fire or a power surge can hit both drives. Keep another copy of anything you can't lose.

### If the main drive goes offline

HomeServe checks the main drive every 10 seconds. After three failed checks in a row, usually about half a minute, it stops syncing and **switches to the mirror by itself**. Files keeps working, including uploads, and the home page card says **Running from the mirror**. This needs at least one complete sync first. Uploads in progress fail, and changes from the last minute or so may not be on the mirror yet.

It then stays on the mirror, even after a restart, because the main drive's files are out of date by now. New files are on one drive only until you do this:

1. Reconnect the main drive and mount it in the same place. If it's dead, mount a new one there and create an empty folder at the `SHARE_DIR` path, owned by the app's user.
2. HomeServe notices and copies everything that changed from the mirror to the main drive, and keeps doing so. Both drives are up to date again.
3. When you're ready, press **Switch back to the main drive** on the card. Changes are refused while it does a last sync.

- Files that only existed on the main drive, such as an upload from just before it failed, are moved to the hidden folder `.homeserve-deleted` in `SHARE_DIR` and kept for 30 days.
- The trash isn't mirrored, so it looks empty while on the mirror. Recently deleted files are also in the mirror's `deleted/` folder.
- After a switch in the middle of a sync, some files that were just moved or deleted can show up in their old place again.
- **Before unplugging the main drive on purpose, stop HomeServe.** Otherwise it treats that as a failure.
- Which drive is in use is saved in `data/mirror-state.json`. If the mirror dies while it's the one in use, remove `SHARE_MIRROR_DIR` from `.env` and restart to go back to the main drive's files.
- This only covers one drive failing. HomeServe can't switch if the mirror is offline too.

## Cameras

Browsers can't play RTSP directly, so the server relays each camera as an MJPEG stream that a plain `<img>` tag can display.

### How it works

```
camera --rtsps--> ffmpeg --JPEG frames--> CameraStream --multipart/x-mixed-replace--> <img> in browser
```

1. **Config** — `services/rtsp_config.py` reads every `RTSP_CAMERA_<NAME>` variable from `.env` at startup and builds a full URL, adding `RTSP_USERNAME` / `RTSP_PASSWORD` (URL-encoded) unless the entry already has credentials. `<NAME>` is lowercased and becomes the camera's id in the URL (`RTSP_CAMERA_FRONT_DOOR` → `/cameras/front_door/stream`).
2. **Relay** — `services/camera_stream.py` keeps one `CameraStream` per camera. When the first viewer connects it starts a single ffmpeg process that pulls the stream over TCP, drops audio, downsamples to 10 fps, scales to at most 1280px wide, and writes JPEGs to stdout. A reader thread splits them into frames and hands the latest one to every connected viewer, so ten open tabs still cost one camera connection.
3. **Browser** — `/cameras/<name>/stream` returns the frames as `multipart/x-mixed-replace`, which browsers render as a continuously updating image. `static/js/cameras.js` shows a status overlay, retries every 5s if a stream drops, and toggles fullscreen on click.

### Lifecycle

- **Lazy start:** ffmpeg only runs while someone is watching.
- **Idle stop:** after the last viewer leaves, ffmpeg is killed once it's been idle for 15s. Hiding the tab also disconnects the streams so this kicks in.
- **Stall recovery:** if no frame arrives for 15s (camera rebooted, network blip), ffmpeg is restarted.
- Tunables (`FPS`, `MAX_WIDTH`, `JPEG_QUALITY`, `IDLE_TIMEOUT`, `FRAME_TIMEOUT`) are constants at the top of `camera_stream.py`.

### Setup

Add one `RTSP_CAMERA_<NAME>` line per camera to `.env`, plus `RTSP_USERNAME` and `RTSP_PASSWORD` if they share a login, then restart the app. [Configuration](#configuration) lists all camera settings.

```
RTSP_USERNAME=admin
RTSP_PASSWORD=changeme
RTSP_CAMERA_FRONT_DOOR=192.168.1.50:7441/stream1
```

## Assistant

A chat page, plus **Summarize** in the ⋮ menu of text files and PDFs on the Files page. It runs on the server through [Ollama](https://ollama.com); nothing is sent to the internet unless you use [web search](#web-search). The limits are set for a small CPU without a graphics card, such as an i3-7100 with 16 GB of memory.

1. Install Ollama with the [instructions for Linux](https://ollama.com/download/linux), then download the model (about 1.4 GB):
   ```Shell
   ollama pull qwen3:1.7b
   ```
2. Give the rest of the server priority over it. Run `sudo systemctl edit ollama.service`, add this, then run `sudo systemctl restart ollama`:
   ```
   [Service]
   Nice=10
   CPUWeight=20
   Environment="OLLAMA_NUM_PARALLEL=1"
   Environment="OLLAMA_MAX_LOADED_MODELS=1"
   ```
3. Install the new dependency from the HomeServe folder, in its virtual environment: `pip install -r requirements.txt`
4. Add `OLLAMA_MODEL=qwen3:1.7b` to `.env` and restart the app.

- **One request at a time**, for all users together. Others are asked to try again.
- **Summaries cover about the first 10 pages** and say so if there was more. Scanned PDFs have no text to read.
- **It makes mistakes.** Small models state wrong things confidently, so check anything important.
- Conversations are kept only in the open page. The log records who used it and how long it took, never the text.
- The model only gets text and gives text back. It can't open, change or delete anything.
- Keep Ollama on `127.0.0.1`, its default: it has no login. To run it on a faster computer, set `OLLAMA_URL` and use a firewall there so that only this server can reach it.

### Several models

Download each one with `ollama pull`, list them in `.env` with the default first, and restart the app. The page then has a **Model** menu:

```
OLLAMA_MODEL=qwen3:1.7b,qwen3:4b-instruct
```

- `qwen3:1.7b` is the fastest. `qwen3:4b-instruct` (about 2.5 GB) usually answers better, but slower. Avoid plain `qwen3:4b`, which always thinks first.
- The first answer after switching takes longer, because the other model has to be loaded. With the settings above, only one is in memory at a time.
- Each browser remembers its last choice. Only models listed here can be used.

### Web search

Optional. It adds a **Search the web** switch to the assistant:

1. Create an account and a key at [Tavily](https://app.tavily.com). The free plan had [1,000 searches a month](https://docs.tavily.com/documentation/api-credits) and needed no credit card in December 2026.
2. Add `TAVILY_API_KEY=<key>` to `.env` and restart the app.

- **Name a page to have it read:** "Get the top 3 articles from news.ycombinator.com". Without an address, HomeServe searches and uses the most relevant passages of three pages. Either way the local model answers from that text, and never goes online itself.
- **Links to the articles** or pages an answer mentions are listed under it. They come from the page, not the model.
- Tavily opens the pages, not your server, so addresses in your own network are refused and pages behind a login can't be read. Long pages are shortened: the beginning, plus the passages that fit the question. Reading five pages costs one search.
- **Only the question is sent**, never files or earlier messages. So each web question has to be complete: "How tall is the Eiffel Tower?", not "How tall is it?".
- The links under an answer come from the search. Check them: the model can misread a page, and pages can be wrong.
- Everyone with an account shares the key and its limits.
- To turn it off, remove `TAVILY_API_KEY` and restart. Chat and summaries keep working. To cancel the key itself, delete it on Tavily's site.

### Rolling back

**Turn it off.** Remove `OLLAMA_MODEL` from `.env` and restart the app. The page, its links and its routes are gone, and everything else works as before. This is enough for nearly any problem. To free the memory right away as well: `sudo systemctl disable --now ollama`.

**Remove the code.** Do the step above first, then on the server:

```Shell
git log --oneline -- services/chat.py    # every commit that changed it, newest first
git revert <newest> <older> …              # all of them, in that order
```

Restart the app. Nothing else needs undoing: the assistant adds no tables to the database and never writes to the shared folder.

**Remove the model:** `ollama rm qwen3:1.7b`, and the same for any others.

## Board

A Kanban board with six columns: Ideas, Backlog, Planned, In Progress, Testing and Completed. Everyone with an account shares the same board.

- **Move a card** by dragging it, or open it and pick another column, which is easier on a phone.
- **Completed cards are archived** after 3 days, which hides them from the board. Turn on **Show archived** to see them. Moving one to another column brings it back.
- Archived cards are kept until you delete them. Deleting a card can't be undone.

To change the number of days, edit `ARCHIVE_DAYS` in `services/board.py` and restart the app.

## Converters and passwords

- **Audio converter:** paste one YouTube link, or upload a `.txt` file with one link per line to get a ZIP. MP3s are 192 kbps, with title, artist and cover art. Links in a list that fail are skipped and noted in the log. Playlists aren't supported.
- **Image formatter:** converts one or more images and returns a ZIP. Photos are turned the right way up, and transparency becomes white in JPGs.
- **Password generator:** 20 random characters, or 5 words with digits. Passwords are made in your browser and never sent to the server.

Only convert videos you have the right to download.

## Logs

The Log Viewer shows the app's log with filters for level and text. A new file starts at midnight and the last 7 days are kept. Everyone with an account can read them.

## Maintenance

### Updating

On the server, from the HomeServe folder with the virtual environment active:

```Shell
git pull
pip install -r requirements.txt
```

Then restart the app. New database tables are added by themselves. If `deploy/drive-health` changed, run its installer again.

YouTube changes often. If downloads start failing, update yt-dlp first and restart: `pip install -U yt-dlp`. On Windows, `update-ytdlp.bat` does both for an NSSM service named `HomeServe`; adjust the paths at the top to your machine.

### Backups

Back up three things, ideally somewhere outside your home:

- the shared folder
- `data/homeserve.db`, which isn't on the mirror. Copy it while the app is stopped
- `.env`, which holds passwords, so keep the copy private

### Troubleshooting

| Problem | Try |
|---|---|
| Can't log in at all | `python manage_users.py list` shows the accounts; `password <name>` sets a new password |
| Everyone is locked out at once | Behind a proxy without `TRUST_PROXY=1`, all visitors count as one address |
| Files says it isn't set up, or the folder isn't available | Check `SHARE_DIR` in `.env`, and that its drive is mounted |
| Camera keeps reconnecting | Check its address and login, and that ffmpeg is installed. The reason is in the log |
| ffmpeg or Deno not found as a service | Set `FFMPEG_LOCATION` and `DENO_PATH` |
| Transfers stop after 30 seconds | Start gunicorn with `--worker-class gthread`, as [above](#running-it-for-real) |
| Assistant can't reach Ollama | `systemctl status ollama`, and check `OLLAMA_URL` |
| Web search refuses the key or reached its limit | Check `TAVILY_API_KEY`, and the account on tavily.com |
| Answers are cut off | Raise `OLLAMA_REPLY_TOKENS` |
| Answers contain the model's thinking, or take very long | The model may be one that always thinks, like `qwen3:4b`. HomeServe hides the thinking, but it still takes time. Use `qwen3:1.7b` or `qwen3:4b-instruct` |
| Answers ramble | Ask for a length, such as "in two sentences", and start a new chat when changing the subject. Answers that go in circles are stopped automatically |
| No temperatures | They need Linux, see [Temperatures](#temperatures) |

## Development

### Project layout

```
homeserve/
├── main.py                  # Flask app: login check, routes, logging
├── manage_users.py          # Adds and removes accounts (run on the server)
├── requirements.txt         # Python dependencies
├── .env.example             # Template for .env
├── update-ytdlp.bat         # Updates yt-dlp for a Windows service
├── deploy/drive-health/     # Root-owned timer that reads drive health (Linux)
├── services/
│   ├── auth.py              # Accounts, logins and the login limit
│   ├── db.py                # The SQLite file and its tables
│   ├── file_share.py        # Shared folder: listing, uploads, trash, path checks
│   ├── file_preview.py      # Previews, thumbnails and photo dates
│   ├── uploads.py           # Remembers who uploaded each file
│   ├── mirror.py            # Copies the shared folder to a second drive (rsync)
│   ├── system_metrics.py    # Figures for the home page
│   ├── drive_health.py      # Judges the saved drive health data
│   ├── camera_stream.py     # RTSP to MJPEG relay, one ffmpeg per camera
│   ├── rtsp_config.py       # Builds camera URLs from the settings
│   ├── chat.py              # Assistant: chat and summaries through Ollama
│   ├── board.py             # Kanban board: cards, their order and the archive
│   ├── pdf_text.py          # Reads a PDF's text, in its own process
│   ├── audio_converter.py   # YouTube to MP3 (yt-dlp)
│   ├── image_formatter.py   # Image conversion (Pillow)
│   └── log_reader.py        # Reads log files for the Log Viewer
├── templates/               # One HTML page per tool
└── static/                  # Styles, scripts and the logo
```

### Routes

Everything needs a login except `/login`, `/static` and `/favicon.ico`.

| Route | What it does |
|---|---|
| `/` | Home page; its figures come from `/metrics` |
| `/login`, `/logout` | Log in and out |
| `/files` | Files page; `/files/…` lists, previews, uploads and changes files |
| `/mirror/switch-back` | Goes back to the main drive after a failure |
| `/cameras` | Camera grid; `/cameras/<name>/stream` is one camera's MJPEG stream |
| `/chat` | Assistant; `/chat/message`, `/chat/summarize` and `/chat/search` stream replies as lines of JSON. Not found unless `OLLAMA_MODEL` is set |
| `/board` | Kanban board; `/board/cards…` lists, adds, changes, moves and deletes cards |
| `/audio-converter` | Page for `/audio-download` and `/audio-download-bulk` |
| `/format-image` | Image formatter |
| `/password-generator` | Password generator |
| `/logs` | Log viewer; `/logs/files/…` returns the logs |

### Adding a tool

1. Put the work in a new module in `services/`, without Flask in it.
2. Add its routes to `main.py`. They need a login automatically.
3. Copy an existing template, so the styles and themes work, and link it from `templates/index.html`.
4. A new database table goes into `_SCHEMA` in `services/db.py`. Put it last and set `_NEWEST_TABLE` to its name, or existing databases won't get it.

There's no automated test suite yet, so try changes in the browser before deploying them.
