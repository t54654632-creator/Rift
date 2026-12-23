use super::*;
use rusqlite::{Connection as Db, Params, params, types::ValueRef};

pub fn open(dir: &Path) -> Result<Db> {
    let db = Db::open(dir.join("rift_library.db"))?;
    db.execute_batch("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;")?;
    db.execute_batch(include_str!("schema.sql"))?;
    Ok(db)
}
pub fn rows(db: &Db, sql: &str, args: impl Params) -> Result<Vec<V>> {
    let mut stmt = db.prepare(sql)?;
    let mut out = vec![];
    let mut iter = stmt.query(args)?;
    while let Some(row) = iter.next()? {
        let mut j = json!({});
        for (i, key) in row.as_ref().column_names().iter().enumerate() {
            j[*key] = match row.get_ref(i)? {
                ValueRef::Integer(n) => json!(n),
                ValueRef::Real(n) => json!(n),
                ValueRef::Text(s) => json!(String::from_utf8_lossy(s)),
                _ => json!(""),
            };
        }
        out.push(j)
    }
    Ok(out)
}
pub fn upsert(db: &Db, t: &V) -> Result<()> {
    let id = s(t, "id");
    ensure!(!id.is_empty() && id.len() < 256, "Некорректный трек");
    db.execute("INSERT INTO tracks(id,source,title,artist,album,duration,cover,webpage_url,artist_id,album_id)
 VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,artist=excluded.artist,album=excluded.album,
 duration=max(tracks.duration,excluded.duration),cover=excluded.cover,webpage_url=excluded.webpage_url,
 artist_id=excluded.artist_id,album_id=excluded.album_id",
 params![id,t["source"].as_str().unwrap_or("ytm"),s(t,"title"),s(t,"artist"),s(t,"album"),num(t,"duration"),s(t,"cover"),s(t,"webpage_url"),s(t,"artist_id"),s(t,"album_id")])?;
    Ok(())
}
fn album(db: &Db, t: &V) -> Result<()> {
    ensure!(!s(t, "id").is_empty(), "Не указан альбом");
    db.execute("INSERT OR IGNORE INTO liked_albums(id,source,title,artist,year,cover,track_count,added_at) VALUES(?,?,?,?,?,?,?,?)",params![s(t,"id"),s(t,"source"),s(t,"title"),s(t,"artist"),val(&t["year"]),s(t,"cover"),num(t,"track_count"),now()])?;
    Ok(())
}
fn add(db: &Db, pid: i64, t: &V) -> Result<()> {
    upsert(db, t)?;
    db.execute("INSERT OR IGNORE INTO playlist_tracks(playlist_id,track_id,position,added_at) SELECT ?,?,coalesce(max(position),-1)+1,? FROM playlist_tracks WHERE playlist_id=?",params![pid,s(t,"id"),now(),pid])?;
    Ok(())
}
fn create(db: &Db, p: &V) -> Result<i64> {
    let name = s(p, "name").trim();
    ensure!(!name.is_empty(), "Введите название плейлиста");
    db.execute(
        "INSERT INTO playlists(name,description,created_at) VALUES(?,?,?)",
        params![name, s(p, "description"), now()],
    )?;
    let id = db.last_insert_rowid();
    for t in arr(&p["tracks"]) {
        add(db, id, t)?
    }
    Ok(id)
}
fn playlist(db: &Db, pid: i64) -> Result<V> {
    let mut p = rows(db, "SELECT * FROM playlists WHERE id=?", [pid])?
        .pop()
        .context("Плейлист не найден")?;
    let tracks = rows(
        db,
        "SELECT t.* FROM playlist_tracks p JOIN tracks t ON t.id=p.track_id WHERE playlist_id=? ORDER BY position",
        [pid],
    )?;
    p["cover"] = json!(
        tracks
            .iter()
            .map(|t| s(t, "cover"))
            .find(|x| !x.is_empty())
            .unwrap_or("")
    );
    p["track_count"] = json!(tracks.len());
    p["track_ids"] = json!(tracks.iter().map(|t| &t["id"]).collect::<Vec<_>>());
    p["tracks"] = V::Array(tracks);
    Ok(p)
}
fn signal(db: &Db, t: &V, event: &str) -> Result<()> {
    let score = match event {
        "like" => 5,
        "dislike" => -10,
        "skip" => -2,
        "complete" => 3,
        "engaged" => 2,
        _ => 1,
    };
    db.execute("INSERT INTO taste_signals(track_id,artist_norm,artist_display,title,source,score,event_type,created_at) VALUES(?,?,?,?,?,?,?,?)",params![s(t,"id"),s(t,"artist").to_lowercase(),s(t,"artist"),s(t,"title"),s(t,"source"),score,event,now()])?;
    Ok(())
}
pub fn library(db: &Db, dir: &Path, export: bool) -> Result<V> {
    let mut playlists = vec![];
    for p in rows(db, "SELECT id FROM playlists ORDER BY created_at DESC", [])? {
        let mut pl = playlist(db, num(&p, "id"))?;
        if !export {
            pl.as_object_mut().unwrap().remove("tracks");
        }
        playlists.push(pl);
    }
    let mut covers = json!({});
    for c in rows(db, "SELECT * FROM custom_covers", [])? {
        covers[format!("{}:{}", s(&c, "entity_type"), s(&c, "entity_id"))] = c["cover_url"].clone();
    }
    let likes = rows(
        db,
        "SELECT t.* FROM tracks t JOIN likes l ON t.id=l.track_id ORDER BY l.added_at DESC",
        [],
    )?;
    let history = rows(
        db,
        "SELECT t.* FROM history h JOIN tracks t ON t.id=h.track_id GROUP BY t.id ORDER BY max(played_at) DESC LIMIT ?",
        [if export { 500 } else { 24 }],
    )?;
    let albums = rows(db, "SELECT * FROM liked_albums ORDER BY added_at DESC", [])?;
    let dislikes = rows(db, "SELECT track_id FROM dislikes", [])?
        .into_iter()
        .map(|v| v["track_id"].clone())
        .collect::<Vec<_>>();
    Ok(
        json!({"app":"Rift","version":1,"likes":likes,"dislikes":dislikes,"history":history,"playlists":playlists,"liked_albums":albums,"custom_covers":covers,"offline_ids":media::scan(db,dir)?["ids"]}),
    )
}
pub fn api(db: &mut Db, dir: &Path, m: &str, p: &[&str], b: &V) -> Result<V> {
    let tx = db.transaction()?;
    let db = &*tx;
    let t = b.get("track").unwrap_or(b);
    let id = s(t, "id");
    let result = match p {
        ["library"] => library(db, dir, false)?,
        ["library", "export"] => library(db, dir, true)?,
        ["library", "import"] => {
            let mut n = 0;
            let mut count = 0;
            for t in arr(&b["likes"]).iter().rev() {
                upsert(db, t)?;
                n += db.execute(
                    "INSERT OR IGNORE INTO likes VALUES(?,?)",
                    params![s(t, "id"), now()],
                )?;
                db.execute("DELETE FROM dislikes WHERE track_id=?", [s(t, "id")])?;
            }
            for t in arr(&b["history"]).iter().rev() {
                upsert(db, t)?;
                db.execute(
                    "INSERT INTO history(track_id,played_at) VALUES(?,?)",
                    params![s(t, "id"), now()],
                )?;
            }
            for a in arr(&b["liked_albums"]) {
                album(db, a)?
            }
            for pl in arr(&b["playlists"]) {
                create(db, pl)?;
                count += 1;
            }
            if b["tracks"].is_array() {
                create(db, b)?;
                count += 1;
            }
            json!({"ok":true,"imported_likes":n,"imported_playlists":count})
        }
        ["likes" | "dislikes", "toggle"] => {
            upsert(db, t)?;
            let like = p[0] == "likes";
            let (table, other, key, event) = if like {
                ("likes", "dislikes", "liked", "like")
            } else {
                ("dislikes", "likes", "disliked", "dislike")
            };
            let enabled = db.execute(&format!("DELETE FROM {table} WHERE track_id=?"), [id])? == 0;
            if enabled {
                db.execute(&format!("DELETE FROM {other} WHERE track_id=?"), [id])?;
                db.execute(
                    &format!("INSERT INTO {table}(track_id,added_at) VALUES(?,?)"),
                    params![id, now()],
                )?;
                signal(db, t, event)?;
            }
            json!({"ok":true,(key):enabled,"track_id":id})
        }
        ["history"] => {
            upsert(db, t)?;
            db.execute(
                "INSERT INTO history(track_id,played_at) VALUES(?,?)",
                params![id, now()],
            )?;
            json!({"ok":true})
        }
        ["taste", "signal"] => {
            upsert(db, t)?;
            signal(db, t, s(b, "event"))?;
            json!({"ok":true})
        }
        ["track", "duration"] => {
            db.execute(
                "UPDATE tracks SET duration=? WHERE id=?",
                params![
                    num(b, "duration"),
                    b.get("track_id").unwrap_or(&b["id"]).as_str().unwrap_or("")
                ],
            )?;
            json!({"ok":true})
        }
        ["playlists"] => {
            let pid = create(db, b)?;
            playlist(db, pid)?
        }
        ["playlists", pid] if m == "DELETE" => {
            db.execute("DELETE FROM playlists WHERE id=?", [pid])?;
            json!({"ok":true})
        }
        ["playlists", pid] => playlist(db, pid.parse()?)?,
        ["playlists", pid, "tracks"] if m == "DELETE" => {
            db.execute(
                "DELETE FROM playlist_tracks WHERE playlist_id=? AND track_id=?",
                params![pid, s(b, "track_id")],
            )?;
            json!({"removed":true})
        }
        ["playlists", pid, "tracks"] => {
            add(db, pid.parse()?, t)?;
            json!({"added":true})
        }
        ["albums", "like", "toggle"] => {
            let a = &b["album"];
            let liked = db.execute("DELETE FROM liked_albums WHERE id=?", [s(a, "id")])? == 0;
            if liked {
                album(db, a)?
            }
            json!({"ok":true,"liked":liked})
        }
        ["covers", "custom"] => {
            let (k, id, u) = (s(b, "entity_type"), s(b, "entity_id"), s(b, "cover_url"));
            if m == "DELETE" {
                db.execute(
                    "DELETE FROM custom_covers WHERE entity_type=? AND entity_id=?",
                    params![k, id],
                )?;
            } else if m == "POST" {
                db.execute("INSERT OR REPLACE INTO custom_covers(entity_type,entity_id,cover_url,updated_at) VALUES(?,?,?,?)",params![k,id,u,now()])?;
            } else {
                return Ok(library(db, dir, false)?["custom_covers"].clone());
            }
            json!({"ok":true,"key":format!("{k}:{id}"),"cover_url":u})
        }
        _ => bail!("Неизвестный запрос"),
    };
    tx.commit()?;
    Ok(result)
}
