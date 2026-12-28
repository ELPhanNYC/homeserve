# HomeServe

---

A collection of tools to be hosted on a local Raspberry Pi or Desktop.

## Features

- **Audio Converter** — Convert a single YouTube URL, or bulk-convert a list of URLs from a `.txt` file, to MP3.
- **Image Formatter** — Upload one or more images and batch-convert them to a chosen format (PNG, JPG, WEBP, BMP, HEIC).
- **Files** — Store and retrieve files on the server from any device on your network.
- **Cameras** — Live view of RTSP/RTSPS cameras (e.g. UniFi Protect) in the browser, no plugins or app needed.

## Requirements

- Python 3.11+
- ffmpeg
- Deno (JS runtime required by yt-dlp)

**NOTE**: Be sure to install ffmpeg on project init.

```Shell
brew install ffmpeg
```

```Shell
sudo apt install ffmpeg
```

```PowerShell
winget install ffmpeg
```

**NOTE**: Ensure that Deno JS runtime is installed on project init.

```Shell
curl -fsSL https://deno.land/install.sh | sh
```

```PowerShell
irm https://deno.land/install.ps1 | iex
```

```PowerShell
winget install --id=DenoLand.Deno
```

## Project Layout

```
HomeServe/
├── main.py                     # Flask app entry point / route definitions
├── manage_users.py             # Adds and removes accounts (run on the server)
├── requirements.txt            # Python dependencies
├── .env.example                # Template for camera settings (copy to .env)
├── deploy/
│   └── drive-health/           # Root-owned timer that reads drive health (Linux)
├── services/
│   ├── auth.py                 # Accounts, logins and the login limit
│   ├── db.py                   # The SQLite file and its tables
│   ├── uploads.py              # Remembers who uploaded each file
│   ├── mirror.py               # Copies the shared folder to a second drive (rsync)
│   ├── audio_converter.py      # YouTube -> MP3 conversion logic (yt-dlp)
│   ├── image_formatter.py      # Image format conversion logic
│   ├── drive_health.py         # Judges the saved drive health data
│   ├── file_preview.py         # What can be previewed, and HEIC/TIFF conversion
│   ├── file_share.py           # Shared folder: listing, uploads, path checks
│   ├── rtsp_config.py          # Builds camera URLs from RTSP_* env vars
│   └── camera_stream.py        # RTSP -> MJPEG relay (one ffmpeg per camera)
├── templates/
│   ├── index.html              # Home page / tool directory
│   ├── login.html              # Login page
│   ├── audio-converter.html    # Audio converter page
│   ├── format-image.html       # Image formatter page
│   └── cameras.html            # Camera grid page
├── static/
│   ├── css/
│   │   ├── style.css           # Shared stylesheet, the "modern" style and color themes
│   │   └── styles.css          # The other UI styles (retro, terminal, pixel, brutalist)
│   └── js/
│       ├── index.js
│       ├── theme.js            # Applies the saved style and color theme
│       ├── audio-converter.js
│       ├── format-image.js
│       └── cameras.js          # Stream reconnect / fullscreen / tab-hidden handling
└── README.md
```

## Setup

1. Clone the repo:
   ```Shell
   git clone <repo-url>
   cd HomeServe
   ```

2. Create and activate a virtual environment:
   ```Shell
   python -m venv venv
   source venv/bin/activate       # macOS/Linux
   venv\Scripts\activate          # Windows
   ```

3. Install dependencies:
   ```Shell
   pip install -r requirements.txt
   ```

4. Install ffmpeg and Deno (see **Requirements** above).

5. (Optional, for cameras) Copy `.env.example` to `.env` and fill in your camera details — see **Cameras** below.

6. Create your account (it asks for a password) — see **Accounts** below:
   ```Shell
   python manage_users.py add yourname
   ```

7. To exit the Virtual Environment, use:
	```Shell
	deactivate
	```

## Running the App

```Shell
python main.py
```

By default this binds to `0.0.0.0:5001`, so it's reachable from other devices on your local network at `http://<your-ip>:5001`.

## Usage

| Route | Description |
|---|---|
| `/` | Home page listing available tools |
| `/login` | Login page; everything else needs an account |
| `/audio-converter` | Convert a single YouTube URL or bulk-upload a `.txt` file of URLs to MP3 |
| `/format-image` | Upload and batch-convert images to a chosen format |
| `/files` | Browse, upload and download shared files |
| `/cameras` | Live grid of configured cameras |
| `/cameras/<name>/stream` | Raw MJPEG stream for a single camera |

## Accounts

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

## Putting it on the internet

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

## Temperatures

The home page shows CPU temperature and every other sensor the machine reports. Readings come from the Linux kernel (`/sys/class/hwmon`) through psutil, so they need Linux; Windows and macOS show "No sensors found".

Nothing extra needs installing: Ubuntu normally loads the CPU sensor driver at boot. If the CPU is missing, load the driver by hand and refresh the page:

```Shell
sudo modprobe coretemp    # Intel
sudo modprobe k10temp     # AMD
```

To load it on every boot, add its name to a file in `/etc/modules-load.d/`, e.g. `echo coretemp | sudo tee /etc/modules-load.d/coretemp.conf`. For motherboard sensors that still don't appear, the optional `lm-sensors` package can find their driver (`sudo sensors-detect`).

NVMe drives appear on their own. SATA drives need `sudo modprobe drivetemp`, but regular temperature reads can keep some hard drives from spinning down.

## Drive health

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

## Styles and themes

Pick a style (Modern, Retro desktop, Terminal, Pixel or Brutalist) and a color theme from the menus at the top right of the home page. They apply to every page and are remembered per browser. Any style works with any theme: each one starts with a matching theme, and remembers its own if you change it.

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
- **Under gunicorn, use threads.** The default worker cuts off any transfer longer than 30 seconds:
  ```Shell
  gunicorn --worker-class gthread --workers 1 --threads 32 --bind 0.0.0.0:5001 main:app
  ```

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

### Configuration

| Variable | Default | Description |
|---|---|---|
| `RTSP_CAMERA_<NAME>` | — | One per camera: `host:port/path` or a full `rtsps://…` URL |
| `RTSP_USERNAME` / `RTSP_PASSWORD` | empty | Credentials added to camera URLs that don't include their own |
| `RTSP_SCHEME` | `rtsps` | Scheme used when an entry has no `://` |
| `RTSP_TLS_VERIFY` | `0` | Set to `1` only if your cameras have trusted certs (most are self-signed) |
| `FFMPEG_LOCATION` | `ffmpeg` on PATH | Path to ffmpeg or its `bin` folder — needed under NSSM, which doesn't inherit the user PATH |

Cameras are loaded once at startup, so **restart the app after editing `.env`**.

### Security

- Camera URLs (which contain the password) never leave the server: the page only receives camera names, and ffmpeg error output is scrubbed of the URL before logging.
- `.env` is gitignored — keep real credentials there, not in `.env.example`.
- Watching needs a login, like every other page.

## Notes

- yt-dlp is kept up to date manually (`pip install -U yt-dlp`) since YouTube frequently changes extraction requirements.
- Each camera stream holds a server thread open for as long as it's being watched; the Flask dev server is threaded, so this is fine for a handful of viewers.
- Deno is required for reliable YouTube format extraction — without it, some downloads may fail or be missing formats.
