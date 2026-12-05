from app.db.session import get_cursor


def ensure_tables() -> None:
    with get_cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS downloaded_songs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL,
                title TEXT NOT NULL,
                time_length REAL,
                size_mb REAL,
                downloaded_date TEXT,
                url TEXT
            );
            """
        )
        cur.execute("CREATE INDEX IF NOT EXISTS idx_ds_url ON downloaded_songs (url);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_ds_date ON downloaded_songs (downloaded_date);")

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS spotify_downloads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playlist_title TEXT,
                source_type TEXT,
                track_title TEXT,
                artist TEXT,
                query TEXT,
                filepath TEXT,
                status TEXT,
                error TEXT,
                downloaded_date TEXT
            );
            """
        )
        cur.execute("CREATE INDEX IF NOT EXISTS idx_sd_date ON spotify_downloads (downloaded_date);")

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                job_type TEXT,
                phase TEXT,
                message TEXT,
                total INTEGER,
                completed INTEGER,
                playlist_title TEXT,
                error TEXT,
                started_at TEXT,
                updated_at TEXT
            );
            """
        )

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS download_archive (
                archive_key TEXT PRIMARY KEY,
                source TEXT,
                playlist_key TEXT,
                title TEXT,
                filepath TEXT,
                downloaded_date TEXT
            );
            """
        )
        cur.execute("CREATE INDEX IF NOT EXISTS idx_da_playlist ON download_archive (playlist_key);")
