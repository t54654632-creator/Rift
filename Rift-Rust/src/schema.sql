CREATE TABLE IF NOT EXISTS tracks (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'ytm',
    title TEXT NOT NULL,
    artist TEXT NOT NULL,
    album TEXT DEFAULT '',
    duration INTEGER DEFAULT 0,
    cover TEXT DEFAULT '',
    webpage_url TEXT DEFAULT '',
    artist_id TEXT DEFAULT '',
    album_id TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS likes (
    track_id TEXT PRIMARY KEY,
    added_at REAL NOT NULL,
    FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS dislikes (
    track_id TEXT PRIMARY KEY,
    added_at REAL NOT NULL,
    FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS playlist_tracks (
    playlist_id INTEGER NOT NULL,
    track_id TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    added_at REAL NOT NULL,
    PRIMARY KEY (playlist_id, track_id),
    FOREIGN KEY (playlist_id) REFERENCES playlists(id) ON DELETE CASCADE,
    FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id TEXT NOT NULL,
    played_at REAL NOT NULL,
    FOREIGN KEY (track_id) REFERENCES tracks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_history_played_at ON history(played_at DESC);

CREATE TABLE IF NOT EXISTS taste_signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id TEXT NOT NULL,
    artist_norm TEXT NOT NULL,
    artist_display TEXT NOT NULL,
    title TEXT DEFAULT '',
    source TEXT DEFAULT 'ytm',
    score REAL NOT NULL,
    event_type TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS taste_pairs (
    artist_a TEXT NOT NULL,
    artist_b TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (artist_a, artist_b)
);

CREATE INDEX IF NOT EXISTS idx_taste_created ON taste_signals(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_taste_artist ON taste_signals(artist_norm);
CREATE TABLE IF NOT EXISTS offline_downloads (
    track_id TEXT PRIMARY KEY,
    file_name TEXT NOT NULL,
    cover_file TEXT DEFAULT '',
    content_type TEXT DEFAULT 'audio/mpeg',
    size_bytes INTEGER DEFAULT 0,
    downloaded_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS liked_albums (
    id TEXT PRIMARY KEY,
    source TEXT DEFAULT 'ytm',
    title TEXT NOT NULL,
    artist TEXT DEFAULT '',
    year TEXT DEFAULT '',
    cover TEXT DEFAULT '',
    track_count INTEGER DEFAULT 0,
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS custom_covers (
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    cover_url TEXT NOT NULL,
    file_name TEXT DEFAULT '',
    updated_at REAL NOT NULL,
    PRIMARY KEY (entity_type, entity_id)
);
