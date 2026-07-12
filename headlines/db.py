"""SQLite storage for headlines, dedupe hashes, country pulses, scrape log.

Token saving works through the `seen` table: every candidate text ever
scraped is hashed and recorded, so a candidate is sent to the LLM at most
once in the system's lifetime — re-scrapes of an unchanged homepage cost
zero LLM tokens.
"""

import hashlib
import json
import re
import sqlite3
import datetime
import threading

from .config import PROJECT_ROOT

DB_FILE = PROJECT_ROOT / "data" / "headlines.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS headlines (
  id INTEGER PRIMARY KEY,
  hash TEXT UNIQUE NOT NULL,
  code TEXT NOT NULL,
  country TEXT NOT NULL,
  outlet TEXT NOT NULL,
  source_url TEXT,
  original TEXT NOT NULL,
  language TEXT,
  english TEXT,
  category TEXT,
  tone TEXT,                -- positive | neutral | negative
  scope TEXT,               -- domestic | foreign | both
  frame TEXT,               -- e.g. "national pride & achievement"
  countries_mentioned TEXT, -- JSON array of ISO codes
  entities TEXT,            -- JSON array of {name, type, identity}
  llm TEXT,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_headlines_code ON headlines(code);
CREATE INDEX IF NOT EXISTS idx_headlines_first_seen ON headlines(first_seen);

CREATE TABLE IF NOT EXISTS seen (
  hash TEXT PRIMARY KEY,
  first_seen TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  email TEXT UNIQUE NOT NULL,
  created TEXT NOT NULL,
  stripe_customer_id TEXT,
  subscription_status TEXT,        -- e.g. active | canceled | past_due (set by the Stripe webhook)
  current_period_end TEXT,         -- ISO; access valid until (informational for now)
  is_subscribed INTEGER DEFAULT 0  -- denormalized flag for fast paywall checks
);

CREATE TABLE IF NOT EXISTS country_pulse (
  code TEXT PRIMARY KEY,
  country TEXT NOT NULL,
  summary TEXT,
  themes TEXT,              -- JSON array of short theme strings
  updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  title TEXT UNIQUE NOT NULL,
  description TEXT,
  created TEXT NOT NULL,
  updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pulse_history (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL,
  country TEXT NOT NULL,
  summary TEXT,
  themes TEXT,
  values_json TEXT,
  worldview TEXT,
  updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pulse_history ON pulse_history(code, updated);

CREATE TABLE IF NOT EXISTS scrape_log (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  outlet TEXT NOT NULL,
  code TEXT NOT NULL,
  candidates INTEGER,
  new_candidates INTEGER,
  accepted INTEGER,
  error TEXT
);

-- One row per relay check-in (see ingest.py /api/ingest/heartbeat). Absence
-- of fresh rows is the alarm signal: the residential relay is the ONLY way
-- IP-blocked outlets' headlines reach this server.
CREATE TABLE IF NOT EXISTS relay_heartbeat (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  outlets INTEGER,
  sent INTEGER,
  accepted INTEGER,
  errors TEXT
);

-- Small key/value state (e.g. when the last relay-staleness alert was sent).
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);
"""

_lock = threading.Lock()
_local = threading.local()


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_day_to_utc(day: str, end: bool = False) -> str:
    """Convert a local-time calendar day (YYYY-MM-DD) to the UTC timestamp
    of its start (or end). Stored timestamps are UTC; users think local."""
    t = datetime.datetime.fromisoformat(day + ("T23:59:59" if end else "T00:00:00"))
    return t.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        DB_FILE.parent.mkdir(exist_ok=True)
        conn = sqlite3.connect(DB_FILE, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(_SCHEMA)
        # Schema migrations: serialize across threads. uvicorn's worker pool can
        # call connect() concurrently on first boot; two threads racing the same
        # ALTER would throw "duplicate column". Holding _lock and re-reading
        # PRAGMA inside it means the second thread sees the committed column.
        with _lock:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(country_pulse)")}
            if "values_json" not in cols:
                conn.execute("ALTER TABLE country_pulse ADD COLUMN values_json TEXT")
                conn.execute("ALTER TABLE country_pulse ADD COLUMN worldview TEXT")
                conn.commit()
            hcols = {r[1] for r in conn.execute("PRAGMA table_info(headlines)")}
            if "event_id" not in hcols:
                # NULL = not yet clustered; 0 = clustered as local one-off (no event)
                conn.execute("ALTER TABLE headlines ADD COLUMN event_id INTEGER")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_headlines_event ON headlines(event_id)")
                conn.commit()
            ecols = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
            if "centroid" not in ecols:
                # centroid: float32 embedding bytes, the mean of member headlines
                conn.execute("ALTER TABLE events ADD COLUMN centroid BLOB")
                conn.execute("ALTER TABLE events ADD COLUMN n_members INTEGER DEFAULT 0")
                conn.commit()
            ucols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
            if "password_hash" not in ucols:
                # optional password login (magic link stays the default + recovery)
                conn.execute("ALTER TABLE users ADD COLUMN password_hash TEXT")
                conn.commit()
            if "preferred_lang" not in ucols:
                # ISO code; content language the user wants (default English)
                conn.execute("ALTER TABLE users ADD COLUMN preferred_lang TEXT")
                conn.commit()
            if "trend_scopes" not in ucols:
                # JSON array of the user's saved Trends comparison scopes, in
                # display order ('' = whole world, else 2-letter country code)
                conn.execute("ALTER TABLE users ADD COLUMN trend_scopes TEXT")
                conn.commit()
            if "favorite_countries" not in ucols:
                # JSON array of the user's favourited country codes (pinned to
                # the front of the countries grid)
                conn.execute("ALTER TABLE users ADD COLUMN favorite_countries TEXT")
                conn.commit()
            if "fingerprint" not in ucols:
                # browser/device fingerprint captured at signup; used to cap
                # verified-account creation per device (see email_verified)
                conn.execute("ALTER TABLE users ADD COLUMN fingerprint TEXT")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_users_fingerprint ON users(fingerprint)")
                conn.commit()
            if "email_verified" not in ucols:
                # flipped to 1 the first time a magic link for this row is
                # clicked; only verified rows count against the fingerprint cap
                conn.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER DEFAULT 0")
                conn.commit()
        _local.conn = conn
    return conn


def candidate_hash(outlet: str, text: str) -> str:
    normalized = re.sub(r"\W+", "", text.lower())
    return hashlib.sha1(f"{outlet}|{normalized}".encode()).hexdigest()


def filter_unseen(outlet: str, candidates: list) -> list:
    """Return only candidates whose hash has never been seen before."""
    conn = connect()
    fresh = []
    for text in candidates:
        h = candidate_hash(outlet, text)
        if not conn.execute("SELECT 1 FROM seen WHERE hash = ?", (h,)).fetchone():
            fresh.append(text)
    return fresh


def mark_seen(outlet: str, candidates: list):
    conn = connect()
    ts = now()
    with _lock:
        conn.executemany(
            "INSERT OR IGNORE INTO seen (hash, first_seen) VALUES (?, ?)",
            [(candidate_hash(outlet, t), ts) for t in candidates],
        )
        conn.commit()


def insert_headline(item: dict) -> bool:
    """Insert an analyzed headline. Returns False if already stored."""
    conn = connect()
    ts = now()
    h = candidate_hash(item["outlet"], item["original"])
    with _lock:
        cur = conn.execute(
            """INSERT INTO headlines
               (hash, code, country, outlet, source_url, original, language,
                english, category, tone, scope, frame, countries_mentioned,
                entities, llm, first_seen, last_seen)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(hash) DO UPDATE SET last_seen = excluded.last_seen""",
            (h, item["code"], item["country"], item["outlet"], item.get("url"),
             item["original"], item.get("language"), item.get("english"),
             item.get("category"), item.get("tone"), item.get("scope"),
             item.get("frame"), json.dumps(item.get("countries_mentioned", [])),
             json.dumps(item.get("entities", []), ensure_ascii=False),
             item.get("llm"), ts, ts),
        )
        conn.commit()
    return cur.lastrowid is not None


def log_scrape(outlet, code, candidates=0, new_candidates=0, accepted=0, error=None):
    conn = connect()
    with _lock:
        conn.execute(
            "INSERT INTO scrape_log (ts, outlet, code, candidates, new_candidates, accepted, error)"
            " VALUES (?,?,?,?,?,?,?)",
            (now(), outlet, code, candidates, new_candidates, accepted, error),
        )
        conn.commit()


def record_heartbeat(outlets=0, sent=0, accepted=0, errors=None):
    conn = connect()
    with _lock:
        conn.execute(
            "INSERT INTO relay_heartbeat (ts, outlets, sent, accepted, errors)"
            " VALUES (?,?,?,?,?)",
            (now(), outlets, sent, accepted,
             json.dumps(errors or [], ensure_ascii=False)[:2000]),
        )
        # keep a bounded history (~4 weeks at a 20-min cadence)
        conn.execute("""DELETE FROM relay_heartbeat WHERE id <=
                        (SELECT MAX(id) FROM relay_heartbeat) - 2000""")
        conn.commit()


def last_heartbeat():
    return connect().execute(
        "SELECT * FROM relay_heartbeat ORDER BY id DESC LIMIT 1").fetchone()


def get_meta(key: str):
    row = connect().execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(key: str, value: str):
    conn = connect()
    with _lock:
        conn.execute("INSERT INTO meta (key, value) VALUES (?,?)"
                     " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (key, value))
        conn.commit()


def save_pulse(code, country, summary, themes, values=None, worldview=None):
    conn = connect()
    with _lock:
        conn.execute(
            """INSERT INTO country_pulse
               (code, country, summary, themes, values_json, worldview, updated)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(code) DO UPDATE SET
                 summary = excluded.summary, themes = excluded.themes,
                 values_json = excluded.values_json, worldview = excluded.worldview,
                 updated = excluded.updated""",
            (code, country, summary, json.dumps(themes, ensure_ascii=False),
             json.dumps(values or {}), worldview, now()),
        )
        conn.execute(
            """INSERT INTO pulse_history
               (code, country, summary, themes, values_json, worldview, updated)
               VALUES (?,?,?,?,?,?,?)""",
            (code, country, summary, json.dumps(themes, ensure_ascii=False),
             json.dumps(values or {}), worldview, now()),
        )
        conn.commit()


def get_or_create_user(email: str, fingerprint: str | None = None) -> dict:
    email = email.strip().lower()
    conn = connect()
    with _lock:
        conn.execute(
            "INSERT OR IGNORE INTO users (email, created, fingerprint) VALUES (?, ?, ?)",
            (email, now(), fingerprint),
        )
        conn.commit()
    return get_user_by_email(email)


def get_user(uid: int) -> dict | None:
    conn = connect()
    r = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    return dict(r) if r else None


def get_user_by_email(email: str) -> dict | None:
    conn = connect()
    r = conn.execute("SELECT * FROM users WHERE email = ?",
                     (email.strip().lower(),)).fetchone()
    return dict(r) if r else None


def get_user_by_stripe_customer(customer_id: str) -> dict | None:
    conn = connect()
    r = conn.execute("SELECT * FROM users WHERE stripe_customer_id = ?",
                     (customer_id,)).fetchone()
    return dict(r) if r else None


def list_users() -> list:
    """Every account, for the admin overview. Selects columns explicitly so
    secrets can't leak by default: password presence is exposed as a 0/1
    flag, never the hash itself; fingerprints stay out entirely."""
    rows = connect().execute(
        """SELECT id, email, created, email_verified, is_subscribed,
                  preferred_lang, favorite_countries, trend_scopes,
                  password_hash IS NOT NULL AS has_password
           FROM users ORDER BY id"""
    ).fetchall()
    return [dict(r) for r in rows]


def set_subscription(uid: int, *, status=None, current_period_end=None,
                     is_subscribed=None, stripe_customer_id=None):
    """Update subscription fields. Driven by the Stripe webhook (billing.py);
    the CLI `headlines sub` remains as the manual override / repair path."""
    fields, params = [], []
    if status is not None:
        fields.append("subscription_status = ?"); params.append(status)
    if current_period_end is not None:
        fields.append("current_period_end = ?"); params.append(current_period_end)
    if is_subscribed is not None:
        fields.append("is_subscribed = ?"); params.append(1 if is_subscribed else 0)
    if stripe_customer_id is not None:
        fields.append("stripe_customer_id = ?"); params.append(stripe_customer_id)
    if not fields:
        return
    conn = connect()
    with _lock:
        conn.execute(f"UPDATE users SET {', '.join(fields)} WHERE id = ?",
                     params + [uid])
        conn.commit()


def set_password_hash(uid: int, password_hash: str):
    conn = connect()
    with _lock:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                     (password_hash, uid))
        conn.commit()


def set_preferred_lang(uid: int, lang: str):
    conn = connect()
    with _lock:
        conn.execute("UPDATE users SET preferred_lang = ? WHERE id = ?",
                     (lang, uid))
        conn.commit()


def set_trend_scopes(uid: int, scopes_json: str):
    conn = connect()
    with _lock:
        conn.execute("UPDATE users SET trend_scopes = ? WHERE id = ?",
                     (scopes_json, uid))
        conn.commit()


def set_favorite_countries(uid: int, favorites_json: str):
    conn = connect()
    with _lock:
        conn.execute("UPDATE users SET favorite_countries = ? WHERE id = ?",
                     (favorites_json, uid))
        conn.commit()


def count_verified_by_fingerprint(fingerprint: str, exclude_uid: int | None = None) -> int:
    """How many *verified* accounts already share this fingerprint. Used to
    enforce the per-device signup cap. `exclude_uid` omits the row being
    verified itself (relevant when re-checking at verify time)."""
    conn = connect()
    if exclude_uid is not None:
        row = conn.execute(
            "SELECT COUNT(*) FROM users WHERE fingerprint = ? AND email_verified = 1 AND id != ?",
            (fingerprint, exclude_uid),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) FROM users WHERE fingerprint = ? AND email_verified = 1",
            (fingerprint,),
        ).fetchone()
    return row[0]


def mark_email_verified(uid: int):
    conn = connect()
    with _lock:
        conn.execute("UPDATE users SET email_verified = 1 WHERE id = ?", (uid,))
        conn.commit()


def try_mark_verified_under_cap(uid: int, fingerprint: str | None, cap: int) -> bool:
    """Atomically check-and-mark verified under one held lock, closing the
    race where concurrent verify requests on the same fingerprint could each
    read a stale pre-mark count and all pass. Returns False (uid left
    unverified) only when `fingerprint` is present and marking would put its
    OTHER-verified count at or past `cap`; a missing fingerprint is never
    capped (nothing to count against) and always succeeds."""
    conn = connect()
    with _lock:
        if fingerprint:
            row = conn.execute(
                "SELECT COUNT(*) FROM users WHERE fingerprint = ? AND email_verified = 1 AND id != ?",
                (fingerprint, uid),
            ).fetchone()
            if row[0] >= cap:
                return False
        conn.execute("UPDATE users SET email_verified = 1 WHERE id = ?", (uid,))
        conn.commit()
        return True


def recent_headlines(code: str, limit: int = 40) -> list:
    conn = connect()
    rows = conn.execute(
        "SELECT * FROM headlines WHERE code = ? ORDER BY first_seen DESC, id DESC LIMIT ?",
        (code, limit),
    ).fetchall()
    return [dict(r) for r in rows]
