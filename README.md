<p align="center">
  <img src="images/pokoapp.ico" alt="PokoDler 1990 icon" width="96" height="96" />
</p>

<h1 align="center">PokoDler 1990</h1>

<p align="center">
  Local FastAPI + vanilla JS downloader for YouTube singles, YouTube playlists, and Spotify-to-YouTube mirroring.
</p>

<p align="center">
  <img alt="Backend" src="https://img.shields.io/badge/backend-FastAPI-0f172a?style=flat-square">
  <img alt="Frontend" src="https://img.shields.io/badge/frontend-Vanilla%20JS-0f172a?style=flat-square">
  <img alt="Database" src="https://img.shields.io/badge/database-SQLite-0f172a?style=flat-square">
  <img alt="Desktop" src="https://img.shields.io/badge/desktop-Ubuntu%20%7C%20Windows-0f172a?style=flat-square">
  <img alt="Downloader" src="https://img.shields.io/badge/downloader-yt--dlp-0f172a?style=flat-square">
</p>

---

## What This Project Is

PokoDler 1990 is a local desktop-style media utility built with FastAPI and a static dashboard UI.

It is designed to:

- download a single YouTube URL as audio or video
- download full YouTube playlists into organized folders
- mirror Spotify playlists, albums, or artists by searching matching audio on YouTube
- track active jobs in real time
- browse local library files and download history
- show storage stats, output folders, queue snapshots, and recent activity

The frontend is intentionally simple:

- no npm
- no build step
- no framework runtime
- static HTML/CSS/JS served directly by FastAPI

---

## Quick Start (Ubuntu & Windows)

Requirements:

- Python 3.11+ (FFmpeg is bundled automatically via `imageio-ffmpeg`; SQLite is built into Python)

Install:

```bash
pip install -r requirements.txt
```

Launch as a native desktop app:

```bash
python3 launcher.py
```

Optional flags:

- `python3 launcher.py --browser` — open in your default web browser instead of a native `pywebview` window
- `python3 launcher.py --headless` — run the local server only

Build standalone executables:

- **Ubuntu / Linux:** `bash packaging/build_linux.sh` → `dist/PokoDler/PokoDler`
- **Windows (PowerShell):** `powershell -File packaging\build_windows.ps1` → `dist\PokoDler\PokoDler.exe`

Migrating legacy PostgreSQL history to SQLite:

```bash
python3 scripts/migrate_pg_to_sqlite.py
```

---

## Ubuntu Desktop Launcher

You can add PokoDler to your Ubuntu app menu using the included `PokoDler.desktop.example` template.

1. Make sure `run.sh` is executable:

```bash
chmod +x run.sh
```

2. Copy the example desktop entry into your user applications directory:

```bash
cp PokoDler.desktop.example ~/.local/share/applications/PokoDler.desktop
```

3. Edit `~/.local/share/applications/PokoDler.desktop` and replace `/path/to/ytdler` in both `Exec=` and `Icon=` with the actual path to your repository folder (you can check it by running `pwd` inside the project).

4. Make the launcher executable and refresh the desktop menu cache:

```bash
chmod +x ~/.local/share/applications/PokoDler.desktop
update-desktop-database ~/.local/share/applications
```

> If you ever move the project folder to a new location, update the `Exec=` and `Icon=` paths in `~/.local/share/applications/PokoDler.desktop`.
>
> The launcher sets `Terminal=false` and `StartupWMClass=PokoDler` so it opens as a standalone app window under the PokoDler dock icon (without a visible terminal), and closing the app window automatically stops the local server.

---

## Configuration

Copy `.env.example` to `.env` and fill in the values you need.

Available keys:

```env
POKODLER_APP_NAME=
POKODLER_LOG_LEVEL=
POKODLER_DOWNLOAD_DIR=
POKODLER_DB_HOST=
POKODLER_DB_PORT=
POKODLER_DB_NAME=
POKODLER_DB_USER=
POKODLER_DB_PASSWORD=
POKODLER_DB_SSLMODE=
POKODLER_SPOTIFY_CLIENT_ID=
POKODLER_SPOTIFY_CLIENT_SECRET=
POKODLER_SPOTIFY_REDIRECT_URI=
POKODLER_SPOTIFY_SP_DC=
POKODLER_MAX_CONCURRENT_DOWNLOADS=
POKODLER_CLEANUP_DAYS=
```

---

## Architecture At A Glance

| Layer | Responsibility | Main Files |
|---|---|---|
| App bootstrap | FastAPI setup, logging, static mounts, startup hooks | `app/main.py` |
| Config | Environment-backed settings and DB DSN creation | `app/core/config.py` |
| API routes | HTTP endpoints for downloads, files, Spotify, stats | `app/api/routes/*` |
| Services | Download orchestration, Spotify logic, DB access | `app/services/*` |
| Database | PostgreSQL connection handling and schema creation | `app/db/*` |
| Frontend | Static dashboard UI | `app/web/static/*` |

Current stack:

- Backend: FastAPI
- Frontend: static HTML, CSS, JavaScript
- Persistence: PostgreSQL
- Downloader: `yt-dlp`
- Audio tagging: `mutagen`
- Spotify access: `requests`

---

## Repository Structure

```text
.
├── app/
│   ├── api/routes/
│   │   ├── downloads.py
│   │   ├── files.py
│   │   ├── spotify.py
│   │   └── stats.py
│   ├── core/
│   │   └── config.py
│   ├── db/
│   │   ├── init_db.py
│   │   └── session.py
│   ├── services/
│   │   ├── db_manager.py
│   │   ├── downloads.py
│   │   └── spotify.py
│   ├── web/static/
│   │   ├── index.html
│   │   ├── styles.css
│   │   ├── main.js
│   │   └── assets/
│   ├── main.py
│   └── models.py
├── images/
├── PokoDler.desktop.example
├── run.sh
├── setup_db.sh
├── requirements.txt
└── .env.example
```

---

## Backend Breakdown

### `app/main.py`

Bootstraps the FastAPI app and wires the project together.

Responsibilities:

- configure logging
- initialize database connectivity
- run startup cleanup
- mount frontend static assets
- serve the main dashboard

### `app/core/config.py`

Defines the `Settings` object used across the app.

Key concerns:

- `.env` loading
- app name and logging config
- download directory
- PostgreSQL settings
- Spotify credentials
- concurrency and cleanup settings

### `app/models.py`

Contains Pydantic request and response models for:

- single downloads
- playlist downloads
- Spotify previews
- Spotify mirror results
- history responses
- progress snapshots
- stats responses

---

## API Endpoints

### Downloads

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/v1/downloads/` | Create single YouTube download |
| `POST` | `/api/v1/downloads/playlist` | Create YouTube playlist download |
| `GET` | `/api/v1/downloads/progress/{job_id}` | Poll live job progress |
| `GET` | `/api/v1/downloads/history` | Fetch download history |

### Spotify

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/v1/spotify/auth/login` | Start Spotify OAuth |
| `GET` | `/api/v1/spotify/auth/callback` | Complete Spotify OAuth |
| `GET` | `/api/v1/spotify/auth/status` | Report auth status |
| `POST` | `/api/v1/spotify/playlist` | Fetch Spotify metadata |
| `GET` | `/api/v1/spotify/history` | Fetch Spotify mirror history |
| `POST` | `/api/v1/spotify/mirror` | Mirror Spotify collection to YouTube downloads |

### Files / Stats

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/v1/files` | List local media files |
| `GET` | `/api/v1/files/root` | Show configured output root |
| `GET` | `/api/v1/files/stream/{filepath}` | Stream local file |
| `DELETE` | `/api/v1/files/{filepath}` | Delete local file |
| `GET` | `/api/v1/stats` | Basic totals |
| `GET` | `/api/v1/stats/breakdown` | Breakdown by type/storage |
| `GET` | `/api/v1/healthz` | Health check |

---

## Service Layer

### `app/services/downloads.py`

Handles all YouTube download workflows:

- single audio download
- single video download
- playlist download
- progress tracking
- semaphore-based concurrency limiting
- playlist folder naming and sanitization
- ID3 tagging for audio outputs
- old-file cleanup

Output layout:

- singles: `downloads/singledls/`
- playlists: `downloads/playlists/<sanitized_playlist>_<timestamp>/`

### `app/services/spotify.py`

Handles Spotify-specific logic:

- OAuth authorization URL creation
- OAuth callback token exchange
- persisted user token load/save
- client-credentials token flow
- optional `sp_dc` cookie flow
- playlist, album, and artist metadata fetch
- restricted playlist fallback through YouTube Music lookup when Spotify blocks server-side access
- Spotify-to-YouTube mirror workflow

Spotify mirror flow:

1. parse Spotify URL or URI
2. fetch playlist/album/artist metadata
3. create a local output folder
4. search YouTube per track
5. download best audio and convert to MP3
6. validate file output
7. write history and tags

### `app/services/db_manager.py`

Database-facing helper layer for:

- download history inserts
- Spotify mirror history inserts
- job progress upserts
- total size and total item stats
- history reads
- filesystem storage summaries

---

## Database Layer

### `app/db/session.py`

Provides PostgreSQL access using `psycopg2`.

- builds connections from env config
- exposes `get_cursor()` as a transactional context manager

### `app/db/init_db.py`

Creates the core tables if they do not exist:

- `downloaded_songs`
- `spotify_downloads`
- `jobs`

---

## Frontend Dashboard

Frontend files:

- `app/web/static/index.html`
- `app/web/static/styles.css`
- `app/web/static/main.js`

Main dashboard sections:

1. Hero/header with branding, context, status, and settings
2. Main action row
   - Single Download
   - Playlist Download
   - Spotify Retriever
3. Full-width Live Activity row
4. Result summary row
5. Utility/support row
   - Insights
   - Output
   - Queue / History Snapshot
6. Workspace row
   - Library
   - History

Frontend responsibilities:

- send API requests
- poll progress state
- render stats and queue summaries
- render output folder information
- render the local library and history views
- keep lightweight UI preferences in `localStorage`

---

## Output And Runtime Files

Under the configured download directory:

- `singledls/`
- `playlists/`
- `spotify_playlists/`

Other local runtime files:

- PostgreSQL stores history and job metadata
- logs are written to `logs/app.log`
- Spotify OAuth token state may be persisted locally by the Spotify service

---

## Database Setup Helper

If you want the helper script to create/update the PostgreSQL role and database, set the DB environment values first and run:

```bash
sudo bash setup_db.sh
```

The script reads:

- `POKODLER_DB_HOST`
- `POKODLER_DB_PORT`
- `POKODLER_DB_NAME`
- `POKODLER_DB_USER`
- `POKODLER_DB_PASSWORD`

---

## Local Notes

- This project is designed for local use.
- Spotify mirroring depends on YouTube search quality and may not always match perfectly.
- Some Spotify playlists are blocked by Spotify for app-level API access; the app now falls back to YouTube Music lookup for those restricted cases when possible.
- Large playlists can generate many files quickly.
- The codebase currently keeps backend orchestration, provider integration, and desktop-style behavior in one app, so future modularization would help.

---

## Suggested Future Improvements

- move Spotify token storage outside the repository tree
- add stricter server-side validation for supported URLs and input types
- split provider-specific logic from downloader orchestration
- add CI and a cleaner automated test workflow
- add release-safe local-data handling and privacy controls

---

## License

MIT
