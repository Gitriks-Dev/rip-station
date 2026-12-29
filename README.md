# Rip Station

A disc-ripping station that runs in Docker on a NAS (built on a UGREEN NAS, works on any Linux box with Docker). Put a disc in the USB Blu-ray drive plugged into the NAS. Rip Station reads it, picks the right titles, rips them with MakeMKV, names everything for Jellyfin, files it into the right share and ejects the disc. Ripping only reads the disc and never changes it.

You control it from a web page on port 8765 (home network only). Every button asks for a PIN first. Phone alerts are sent through [ntfy](https://ntfy.sh).

## What it handles

- **Movies:** filed as `Movies/Name (Year)/Name (Year).mkv`. The year is looked up on Wikipedia so Jellyfin matches the right film. `(Extended)`, `(Director's Cut)` and similar in a disc name become part of the file name, which Jellyfin shows as the edition (`Name (Year) - Extended Edition.mkv`).
- **TV discs:** filed into `TV Shows` by season and episode.
- **Two-disc movies:** an optional switch for films split across two discs, such as the Lord of the Rings extended editions. The two halves are joined with mkvmerge (no re-encode), and the tracks and total length are checked.
- **Family discs:** home-recorded DVDs, DVD-recorder discs, Video CDs, data discs (sorted into Videos / Photos / Music) and music CDs (FLAC, with MusicBrainz names) all go to `Home Stuff`. Self-recorded DVDs are spotted by their lack of CSS copy protection.
- **Careful reading:** a title that fails is retried at full speed, then 9 MB/s, then 6 MB/s. Slow reading uses MakeMKV speed settings, CDROM_SELECT_SPEED and SCSI SET STREAMING. A disc that fails is remembered and read slowly from the start next time.
- **Cool-down:** after a rip longer than 20 minutes, the next disc waits (10, 20 or 30 min, or off) so the drive can cool down. A hot drive misreads 4K discs.
- **Watchdog:** a read or rip stuck at the same progress is stopped and the disc is ejected (10 min while reading, 20 min while ripping).
- **Duplicates tab:** scans `Home Stuff` for extra copies. Nothing is deleted: extras move to `Home Stuff/_Duplicates` with a put-back list.
- **Jellyfin:** once connected (Settings, then Connect to Jellyfin, which shows a Quick Connect code to approve in Swiftfin or the Jellyfin web page as an administrator), Rip Station asks Jellyfin to scan its libraries right after anything is filed. The Jellyfin login is kept in `data/jellyfin.json`.
- **Upscaler (Pokémon DVDs to 1080p):** Pokémon TV episodes ripped from a DVD are filed as `... - 480p DVD.mkv` and put in the Upscaler queue. The Pokémon Upscaler on a Windows gaming PC with an NVIDIA card (`pc-upscaler/`) asks for the next one, deinterlaces it with ffmpeg, upscales it 2x with Real-ESRGAN (Video2X, on the graphics card) to 1440x1080 (4:3) or 1920x1080 (16:9), copies the DVD's sound, subtitles and chapters back in and writes it to `TV Shows/.upscale`. Rip Station checks it, files it as `... - 1080p Upscale.mkv` next to the DVD episode and asks Jellyfin to merge the two into one episode with two versions (Jellyfin picks the higher resolution by default). The queue is kept in `data/upscale.json`. The Upscaler button is only on the page while there's something to upscale.
- **Apple TV version (`dv-convert`):** converts a 4K Dolby Vision profile 7 movie to profile 8.1 with dovi_tool. The picture is copied bit for bit and saved next to the original. It's built in but currently unused.

## Files

| File | What it is |
|---|---|
| `ripstation.py` | The whole app: disc watcher, MakeMKV driver, filing, web server and API (Python 3, standard library only) |
| `ui.html` | The web page: one file with the font and icons inlined. It's read on every page load |
| `logos/` | Your own format logos (see Logos below). Not included in the public repo |
| `start.sh` | Container entrypoint: installs Python and the extra tools (cdparanoia, flac, 7zip, ffmpeg, mkvtoolnix, dovi_tool), then starts the app |
| `docker-compose.yaml` | The Docker project. Your PIN and ntfy topic go in `.env` (see `.env.example`) |
| `tests/smoke_test.py` | Starts the app with no drive and checks the page, the API and the PIN |
| `pc-upscaler/` | The Pokémon Upscaler for the gaming PC (PowerShell): `Pokemon Upscaler.ps1`, `config.json`, `Install.cmd` / `Uninstall.cmd` (Startup shortcut), `Self test.cmd`. It also needs Video2X 6.4.0 and FFmpeg in `tools\` (not in the repo) |
| `CHANGELOG.md` | Patch notes for every version |
| `scripts/release_notes.py` | Reads the version from `ripstation.py` and its patch notes from the changelog (used by the release workflow) |
| `LICENSE` | MIT |

The app writes its runtime state to `data/` next to itself: history, settings, caches, logs, posters and the last MakeMKV output. That folder isn't in the repo.

## Getting started

You need:
- A NAS or Linux computer with Docker, and a USB Blu-ray drive. For 4K discs the drive must work with MakeMKV's LibreDrive mode.
- A MakeMKV key: a purchased key, or the free beta key from the MakeMKV forum. Put it in `.env` as `RS_MAKEMKV_KEY`.
- Optional: Jellyfin (Rip Station asks it to scan after filing) and the ntfy app for phone alerts.

Steps:
1. Copy this repo to a folder on the NAS, for example `docker/ripstation`.
2. Copy `.env.example` to `.env` and fill in your PIN (and ntfy topic and MakeMKV key if you use them).
3. Change the share paths under `volumes:` in `docker-compose.yaml` to your Movies, TV Shows and home-video folders.
4. Optional: put your own logos in `logos/` (see Logos below).
5. Start it (`docker compose up -d`, or create a Project from the compose file in your NAS's Docker app) and open `http://<your-nas>:8765`.

The first start takes a few minutes while the container installs Python and the extra tools.

## Running on the NAS

The container uses the `jlesage/makemkv` image with a custom entrypoint, and it runs privileged for raw drive access. The NAS folder `docker/ripstation` is mounted at `/app`.

Shares:

| NAS folder | In the container |
|---|---|
| `Movies` | `/media/movies` |
| `TV Shows` | `/media/tv` |
| `Home Stuff` | `/media/home` |

### Deploying a change

1. Make sure the drive is idle (no disc reading or ripping).
2. Copy the changed files into `docker/ripstation` on the NAS (and any new logos into `docker/ripstation/logos`). Use a mapped drive on the PC, or the NAS Files app with Upload, then Overwrite.
3. If `ripstation.py` or `start.sh` changed, go to NAS Docker, then Project, then `ripstation`, and choose **Restart**. A change to `ui.html` alone needs no restart.
4. Open the page and check that the footer of the settings panel shows the new version.

Never overwrite `data/` or your own copy of `docker-compose.yaml` / `.env` (that's where your PIN lives).

## Settings (environment)

| Variable | Default | Purpose |
|---|---|---|
| `RS_PIN` | empty (no PIN) | PIN for every button (`X-RS-Pin` header on `/api/cmd`) |
| `RS_NTFY` | empty | ntfy.sh topic for phone alerts |
| `RS_DRIVE` | `/dev/sr0` | Optical drive device |
| `RS_MOVIES` / `RS_TV` / `RS_HOME` | `/media/movies` / `/media/tv` / `/media/home` | Library shares |
| `RS_DATA` | `<app>/data` | Runtime state folder |
| `RS_LOGOS` | `<app>/logos` | Logos folder |
| `RS_PORT` | `8765` | Web port |
| `RS_MAKEMKV`, `RS_MAKEMKV_KEY`, `RS_MAKEMKV_ONLINE` | | MakeMKV binary path, registration key, online updates |
| `RS_JELLYFIN_URL` | the NAS on port 8096 (the container's gateway) | Where Jellyfin is |
| `RS_PUID` / `RS_PGID` | `1000` / `10` | Owner given to filed files |
| `RS_PROG_STALL_INFO`, `RS_COOL_MIN_RIP`, `RS_COOL_UNIT` | | Watchdog and cool-down timings |
| `RS_FAKE_*` | | Test hooks (fake disc label, ISO, mount, drive status, TOC, profile, CSS, year) |

## API

- `GET /`: the page.
- `GET /logo/<name>`: a logo from `logos/` (404 when it isn't there).
- `GET /api/state`: everything the page shows (rip, copy queue, history, settings, events, tools, version).
- `GET /api/dupes`: the duplicates report.
- `GET /api/upscale`: the Upscaler queue (summary and episodes).
- `POST /api/upscale/hello|next|progress|done|fail`: used by the Pokémon Upscaler on the PC, with its own key in the `X-RS-Worker` header (given when the PC is let in on the page), not the PIN.
- `POST /api/cmd` with JSON `{"name": "...", "arg": "..."}` and header `X-RS-Pin`. The commands are:
  - **Disc control:** `start`, `pause`, `cancel`, `eject`, `force`, `decide-yes`, `decide-no`, `retry-review`, `cancel-copy`.
  - **Filing:** `move-home <folder>`, `dv-convert <movie folder>`.
  - **Settings:** `notify all|important|off`, `homevideo on|off`, `twodisc on|off`, `twodisc-release`, `readspeed auto|careful`, `cooldown 0|10|20|30`.
  - **Duplicates:** `dupes-scan`, `dupes-apply`, `dupes-all`, `dupes-pair a|b`, `dupes-one <path>`, `dupes-undo`, `dupes-cancel`.
  - **Jellyfin:** `jellyfin-link`, `jellyfin-unlink`.
  - **Upscaler:** `up-pause`, `up-resume`, `up-retry <id|failed>`, `up-remove <id>`, `up-allow <code>`, `up-deny <code>`, `up-forget-pc`, `up-scan`.
  - **Recovery:** `restart-workers`.

## Versions and releases

Versions are `MAJOR.MINOR.PATCH`, set by `VERSION` at the top of `ripstation.py`:
- **MAJOR:** a big change to how it works or looks, or one that needs the Docker setup changed.
- **MINOR:** a new feature or setting.
- **PATCH:** a bug fix, a wording change or a small tweak.

Every version has patch notes in `CHANGELOG.md`. When a new version is pushed to `main`, GitHub Actions runs the checks, then creates tag `vX.Y.Z` and a GitHub release with those notes. The running version is shown at the bottom of the settings panel on the page.

## Testing

```
python3 tests/smoke_test.py
python3 scripts/release_notes.py notes   # patch notes exist for the current version
```

GitHub Actions runs both on every push.

## Logos

The format logos (4K Ultra HD, Ultra HD Blu-ray, Blu-ray, DVD, Dolby Vision, Dolby Atmos, HDR10+, HDR10, DTS, DTS:X, DTS-HD Master Audio) and the Poké Ball are trademarks of their owners, so none come with Rip Station. Without them the page shows plain text badges instead, and everything else works the same.

To get the logos, put your own picture files in `logos/` next to `ripstation.py`. Each name below can be `.svg`, `.png`, `.webp` or `.jpg`:

| Name | Shown for | Kind |
|---|---|---|
| `uhd` | 4K Ultra HD (also next to the "Rip Station" title) | colour |
| `uhdbd`, `bd`, `dvd` | the disc type (Ultra HD Blu-ray, Blu-ray, DVD) | one colour, transparent background |
| `dv`, `atmos` | Dolby Vision, Dolby Atmos | one colour, transparent background |
| `hdr10p`, `hdr10` | HDR10+, HDR10 | colour |
| `dts`, `dtsx`, `dtshd` | DTS, DTS:X, DTS-HD Master Audio | colour |
| `pokeball` | Pokémon discs and the Upscaler | colour |
| `favicon`, `apple-touch` | the browser tab and phone home-screen icon | colour |

One-colour logos are used as masks, so they take the page's text colour. A colour logo can have a second version for the light theme named with `-light` (for example `dts-light.png`); without one, the normal version is used. The page picks up new logos on the next reload, with no restart.

## License

MIT, see `LICENSE`. MakeMKV, FFmpeg, Video2X, dovi_tool and the Docker image are separate projects with their own licenses.
